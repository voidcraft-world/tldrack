import json
import re
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest

import tldrack.main as main_module
from tldrack.events import (
    CHANGE_DOMAINS,
    HEARTBEAT_CHUNK,
    MAX_SSE_CLIENTS,
    ChangeHints,
    ChangeRelay,
    EventBroker,
    SnapshotPush,
    format_sse_event,
    next_chunk,
)
from tldrack.icons import SessionIconStore
from tldrack.models import SessionModelStore


# ── format_sse_event ────────────────────────────────────────────────────


def test_format_shape():
    assert format_sse_event("snapshot", {"a": 1}) == b'event: snapshot\ndata: {"a": 1}\n\n'


def test_format_newline_in_string_stays_one_data_line():
    chunk = format_sse_event("activity", {"detail": "line1\nline2"})
    # json escapes the newline, so the frame still has exactly one data line.
    assert chunk.count(b"\ndata: ") == 1
    assert b"\\n" in chunk


# ── EventBroker ─────────────────────────────────────────────────────────


def test_register_and_count():
    broker = EventBroker()
    assert broker.client_count() == 0
    handle = broker.register()
    assert handle is not None
    assert broker.client_count() == 1
    broker.unregister(handle)
    assert broker.client_count() == 0


def test_register_cap_returns_none_and_slot_frees():
    broker = EventBroker(max_clients=2)
    first = broker.register()
    broker.register()
    assert broker.register() is None
    broker.unregister(first)
    assert broker.register() is not None


def test_double_unregister_is_harmless():
    broker = EventBroker()
    handle = broker.register()
    broker.unregister(handle)
    broker.unregister(handle)
    assert broker.client_count() == 0


def test_broadcast_reaches_all_registered():
    broker = EventBroker()
    a = broker.register()
    b = broker.register()
    broker.broadcast("snapshot", {"n": 1})
    expected = format_sse_event("snapshot", {"n": 1})
    assert a.chunks.get_nowait() == expected
    assert b.chunks.get_nowait() == expected


def test_broadcast_skips_unregistered():
    broker = EventBroker()
    handle = broker.register()
    broker.unregister(handle)
    broker.broadcast("snapshot", {})
    assert handle.chunks.empty()


def test_one_stalled_client_does_not_drop_another_clients_events():
    broker = EventBroker()
    stalled, reading = broker.register(), broker.register()
    capacity = stalled.chunks.maxsize
    for i in range(capacity + 2):
        broker.broadcast("activity", {"n": i})
        assert next_chunk(reading, timeout=0) == format_sse_event("activity", {"n": i})
    assert next_chunk(stalled, timeout=0) == format_sse_event("activity", {"n": 2})


def test_broadcast_overflow_drops_oldest():
    broker = EventBroker()
    handle = broker.register()
    capacity = handle.chunks.maxsize
    for i in range(capacity):
        broker.broadcast("snapshot", {"n": i})
    broker.broadcast("snapshot", {"n": "newest"})
    drained = []
    while not handle.chunks.empty():
        drained.append(handle.chunks.get_nowait())
    assert len(drained) == capacity
    assert drained[0] == format_sse_event("snapshot", {"n": 1})  # {"n": 0} dropped
    assert drained[-1] == format_sse_event("snapshot", {"n": "newest"})


# ── next_chunk ──────────────────────────────────────────────────────────


def test_next_chunk_returns_queued_event():
    broker = EventBroker()
    handle = broker.register()
    broker.broadcast("activity", {"x": 1})
    assert next_chunk(handle, timeout=0) == format_sse_event("activity", {"x": 1})


def test_next_chunk_heartbeat_when_idle():
    broker = EventBroker()
    handle = broker.register()
    assert next_chunk(handle, timeout=0) == HEARTBEAT_CHUNK


# ── SnapshotPush ────────────────────────────────────────────────────────


class Pushes:
    """A push whose thread runs when the test says, over a clock only builds and rests move."""

    def __init__(self, build_seconds: float = 0.0, build=None) -> None:
        self.broker = EventBroker()
        self.client = self.broker.register()
        self.now, self.build_seconds, self.builds = 0.0, build_seconds, 0
        self.rests: list[float] = []
        self.threads: list = []
        self.logs: list[str] = []
        self.during = build or (lambda: None)
        self.push = SnapshotPush(
            self.broker, self.build, start=self.threads.append, sleep=self.rest, clock=lambda: self.now, log=self.logs.append
        )

    def build(self) -> dict:
        self.builds += 1
        number = self.builds
        self.during()
        self.now += self.build_seconds
        return {"build": number}

    def rest(self, seconds: float) -> None:
        self.rests.append(seconds)
        self.now += seconds

    def run(self) -> None:
        while self.threads:
            self.threads.pop(0)()

    def frames(self) -> list[bytes]:
        return [self.client.chunks.get_nowait() for _ in range(self.client.chunks.qsize())]


def test_a_push_never_builds_on_the_callers_thread():
    pushes = Pushes()
    pushes.push.push()
    assert pushes.builds == 0
    pushes.run()
    assert pushes.frames() == [format_sse_event("snapshot", {"build": 1})]


def test_a_burst_of_pushes_is_one_build():
    pushes = Pushes()
    for _ in range(20):
        pushes.push.push()
    assert len(pushes.threads) == 1
    pushes.run()
    assert pushes.builds == 1


def test_pushes_raised_during_a_build_get_one_build_after_it():
    pushes = Pushes(build=lambda: [pushes.push.push() for _ in range(5)] if pushes.builds == 1 else None)
    pushes.push.push()
    pushes.run()
    assert pushes.frames() == [format_sse_event("snapshot", {"build": number}) for number in (1, 2)]


def test_it_rests_in_proportion_to_the_build_within_bounds():
    for build_seconds, rest in ((0.001, 0.1), (0.2, 0.6), (30.0, 2.0)):
        pushes = Pushes(build_seconds)
        pushes.push.push()
        pushes.run()
        assert pushes.rests == [pytest.approx(rest)]


def test_a_failed_build_is_logged_and_the_next_push_still_goes_out():
    def fail_once():
        if pushes.builds == 1:
            raise OSError("tmux went away")

    pushes = Pushes(build=fail_once)
    pushes.push.push()
    pushes.run()
    pushes.push.push()
    pushes.run()
    assert pushes.frames() == [format_sse_event("snapshot", {"build": 2})]
    assert "tmux went away" in pushes.logs[0]


def test_a_thread_that_will_not_start_does_not_wedge_the_pushes():
    broker, started = EventBroker(), []

    def start(target):
        started.append(target)
        if len(started) == 1:
            raise RuntimeError("can't start new thread")

    push = SnapshotPush(broker, dict, start=start)
    push.push()
    push.push()
    assert len(started) == 2


def test_states_that_alternate_behind_a_blocked_build_end_on_the_last_one():
    """The page confirms a finish against what is pushed and what it polls, so the last frame is the last state. One build at a time,
    and a poll that builds meanwhile (`GET /snapshot`) waits for none of them."""
    broker = EventBroker()
    client = broker.register()
    began, release, ended = threading.Event(), threading.Event(), threading.Event()
    store = {"state": "busy"}
    building, most, builds = 0, 0, 0

    def build() -> dict:
        nonlocal building, most, builds
        building, builds = building + 1, builds + 1
        most = max(most, building)
        frame = dict(store)
        began.set()
        assert release.wait(10)
        building -= 1
        return frame

    def start(run) -> None:
        threading.Thread(target=lambda: (run(), ended.set()), daemon=True).start()

    push = SnapshotPush(broker, build, start=start, sleep=lambda _: None)
    push.push()
    assert began.wait(10)
    for state in ("free", "busy", "attention", "busy", "free", "attention") * 5:
        store["state"] = state
        push.push()  # returns while the build is held: a hook never waits
    assert dict(store) == {"state": "attention"}  # what a poll reads now
    assert client.chunks.empty()
    release.set()
    assert ended.wait(10)
    assert drain(client) == [("snapshot", {"state": "busy"}), ("snapshot", {"state": "attention"})]
    assert (most, builds) == (1, 2)


# ── ChangeHints ─────────────────────────────────────────────────────────


def drain(handle) -> list[tuple[str, dict]]:
    """What a client's queue holds, as (event, data)."""
    frames = []
    while not handle.chunks.empty():
        event, data = handle.chunks.get_nowait().decode().strip().split("\n")
        frames.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return frames


def test_a_hint_says_which_domain_which_life_and_which_change_and_nothing_else():
    broker = EventBroker()
    client = broker.register()
    hints = ChangeHints(broker, epoch="0123456789abcdef")
    hints.changed("plans")
    hints.changed("lead")
    hints.changed("plans")
    assert drain(client) == [
        ("changed", {"domain": "plans", "epoch": "0123456789abcdef", "rev": 1}),
        ("changed", {"domain": "lead", "epoch": "0123456789abcdef", "rev": 1}),
        ("changed", {"domain": "plans", "epoch": "0123456789abcdef", "rev": 2}),
    ]


def test_a_domain_is_counted_from_the_start_and_shown_once_it_is_advertised():
    """A page may trust the count of an advertised domain alone, so one with a writer still missing has none."""
    hints = ChangeHints(EventBroker())
    hints.changed("plans")
    assert hints.as_wire() == {"epoch": hints.epoch, "revs": {}}
    hints.advertise("plans")
    hints.advertise("lead")
    hints.changed("plans")
    assert hints.as_wire()["revs"] == {"plans": 2, "lead": 0}


def test_two_lives_of_a_bridge_never_share_an_epoch():
    epochs = {ChangeHints(EventBroker()).epoch for _ in range(50)}
    assert len(epochs) == 50 and all(re.fullmatch(r"[0-9a-f]{16}", epoch) for epoch in epochs)


def test_a_word_that_is_no_domain_is_refused_where_it_is_written():
    hints = ChangeHints(EventBroker())
    for call in (hints.changed, hints.advertise):
        with pytest.raises(ValueError, match="tides"):
            call("tides")


def test_a_full_queue_drops_the_hint_and_the_count_still_tells_of_it():
    """The other events cannot be asked for again, so a hint never pushes one of them out."""
    broker = EventBroker()
    stalled, reading = broker.register(), broker.register()
    hints = ChangeHints(broker)
    hints.advertise("plans")
    broker.broadcast("command", {"n": 0})
    for n in range(1, stalled.chunks.maxsize):
        broker.broadcast("activity", {"n": n})
    drain(reading)
    hints.changed("plans")
    assert [event for event, _data in drain(reading)] == ["changed"]
    kept = drain(stalled)
    assert kept[0] == ("command", {"n": 0}) and len(kept) == 32
    assert "changed" not in [event for event, _data in kept]
    assert hints.as_wire()["revs"] == {"plans": 1}


def test_a_later_event_pushes_an_old_hint_out_of_a_full_queue():
    broker = EventBroker()
    client = broker.register()
    hints = ChangeHints(broker)
    for _ in range(client.chunks.maxsize):
        hints.changed("lead")
    broker.broadcast("snapshot", {"n": "newest"})
    frames = drain(client)
    assert frames[0][1]["rev"] == 2 and frames[-1] == ("snapshot", {"n": "newest"})


def test_every_change_is_counted_once_however_many_threads_make_them():
    """And whoever hears rev N first may read at once: what was counted was committed before it."""
    committed: list[int] = []
    broker = EventBroker()
    seen_at_hint: list[tuple[int, int]] = []
    broker.broadcast = lambda _event, data, **_how: seen_at_hint.append((data["rev"], len(committed)))
    hints = ChangeHints(broker)
    hints.advertise("lead")

    def write():
        for _ in range(200):
            committed.append(1)
            hints.changed("lead")

    writers = [threading.Thread(target=write) for _ in range(8)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join()
    assert sorted(rev for rev, _ in seen_at_hint) == list(range(1, 1601))
    assert all(known >= rev for rev, known in seen_at_hint)
    assert hints.as_wire()["revs"]["lead"] == 1600


# ── GET /events, on a bridge that serves ────────────────────────────────


class Stream:
    """One reader of `/events`."""

    def __init__(self, port: int) -> None:
        self.conn = HTTPConnection("127.0.0.1", port, timeout=5)
        self.conn.request("GET", "/events")
        self.answer = self.conn.getresponse()
        self.status = self.answer.status

    def frame(self) -> tuple[str, dict]:
        event, data, end = (self.answer.readline().decode() for _ in range(3))
        assert end == "\n"
        return event.removeprefix("event: ").strip(), json.loads(data.removeprefix("data: "))

    def close(self) -> None:
        self.answer.close()
        self.conn.close()


@pytest.fixture
def plugin_changes() -> ChangeRelay:
    return ChangeRelay()


@pytest.fixture
def served(tmp_path, monkeypatch, plugin_changes):
    """(port, the broker, the hints) of a bridge with no tmux."""
    made = {}

    def keep(name, build):
        def call(*args):
            made[name] = build(*args)
            return made[name]

        return call

    monkeypatch.setattr(main_module, "EventBroker", keep("broker", EventBroker))
    monkeypatch.setattr(main_module, "ChangeHints", keep("hints", ChangeHints))
    monkeypatch.setattr(main_module, "list_tmux_sessions", dict)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    handler = main_module.build_status_handler(
        store=main_module.StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1234, "started_at": 0.0},
        control=main_module.ShutdownControl("status-only"),
        plugin_changes=plugin_changes,
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], made["broker"], made["hints"]
    server.shutdown()
    server.server_close()


def read_snapshot(port: int) -> dict:
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", "/snapshot")
    body = json.loads(conn.getresponse().read())
    conn.close()
    return body


def test_the_first_frame_the_poll_and_the_hints_tell_one_count(served):
    port, _broker, hints = served
    hints.changed("plans")
    stream = Stream(port)
    event, first = stream.frame()
    assert (event, first["changes"]) == ("snapshot", {"epoch": hints.epoch, "revs": {}})
    hints.advertise("plans")
    hints.changed("plans")
    assert stream.frame() == ("changed", {"domain": "plans", "epoch": hints.epoch, "rev": 2})
    assert read_snapshot(port)["changes"] == {"epoch": hints.epoch, "revs": {"plans": 2}}
    stream.close()
    hints.changed("plans")  # while nobody listens
    again = Stream(port)
    assert again.frame()[1]["changes"]["revs"] == {"plans": 3}
    again.close()


def test_no_domain_is_advertised_before_its_writers_all_tell(served):
    """The step that wires a domain's last writer takes its name out of here. `plans` is advertised where a bridge has the
    mirror (test_plans.py), and this one has none."""
    port, _broker, _hints = served
    assert read_snapshot(port)["changes"]["revs"] == {}
    assert set(CHANGE_DOMAINS) == {"plans", "lead", "worktree", "playbooks"}


def test_the_reader_past_the_cap_is_told_503_and_its_poll_still_counts(served):
    port, broker, hints = served
    streams = [Stream(port) for _ in range(MAX_SSE_CLIENTS)]
    for stream in streams:
        assert stream.frame()[0] == "snapshot"
    refused = Stream(port)
    assert refused.status == 503
    refused.close()
    hints.advertise("lead")
    hints.changed("lead")
    assert [stream.frame()[0] for stream in streams] == ["changed"] * MAX_SSE_CLIENTS
    assert read_snapshot(port)["changes"]["revs"] == {"lead": 1}
    broker.unregister(broker._clients[0])  # one page went away
    late = Stream(port)
    assert (late.status, late.frame()[1]["changes"]["revs"]) == (200, {"lead": 1})
    for stream in (*streams, late):
        stream.close()


def test_a_plugins_hint_reaches_the_stream_and_one_before_the_bridge_serves_is_no_error(served, plugin_changes):
    ChangeRelay()("worktree")  # the plugins are built, and may work, before any handler is
    port, _broker, hints = served
    stream = Stream(port)
    assert stream.frame()[0] == "snapshot"
    plugin_changes("worktree")
    assert stream.frame() == ("changed", {"domain": "worktree", "epoch": hints.epoch, "rev": 1})
    stream.close()
    with pytest.raises(ValueError, match="no such change domain"):
        plugin_changes("pull requests")
