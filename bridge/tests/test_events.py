import pytest

from tldrack.events import (
    HEARTBEAT_CHUNK,
    EventBroker,
    SnapshotPush,
    format_sse_event,
    next_chunk,
)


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
