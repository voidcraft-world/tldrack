"""`/wait` and `/wait-any`: the pure parts, the shared engine on a fake clock, and both routes over
real HTTP with the tmux listing faked, so no tmux runs and every shell-out is counted."""

from __future__ import annotations

import json
import socket
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest

from tldrack import main as main_module
from tldrack import wait as wait_module
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.snapshot import SESSION_NAME_RE, TMUX_FIELD_SEP
from tldrack.wait import (
    DEFAULT_TIMEOUT_MS,
    MAX_TIMEOUT_MS,
    MAX_WAIT_SESSIONS,
    MAX_WAITERS,
    WaiterSlots,
    list_session_ids,
    parse_session_ids,
    parse_session_names,
    parse_timeout_ms,
    parse_wait_states,
    peer_closed,
    pick_winner,
    wait_for_any,
    wait_outcome,
)


def _sess(name, session_id):
    return TMUX_FIELD_SEP.join((name, session_id))


def test_parse_session_ids_maps_names_to_ids():
    output = "\n".join([_sess("NOTES", "$0"), _sess("tldrack", "$1")])
    assert parse_session_ids(output) == {"NOTES": "$0", "tldrack": "$1"}


def test_parse_session_ids_skips_malformed_ids():
    # Anything not shaped like tmux's `$N` is dropped rather than pinned on —
    # a bad pin silently disables the replacement guard.
    output = "\n".join([_sess("good", "$4"), _sess("bad", "4"), _sess("worse", ""), "no separator"])
    assert parse_session_ids(output) == {"good": "$4"}


def test_parse_session_ids_no_server():
    assert parse_session_ids("") == {}


def test_parse_wait_states_single_and_multiple():
    assert parse_wait_states("free") == {"free"}
    assert parse_wait_states("free,attention") == {"free", "attention"}
    assert parse_wait_states(" free , attention ") == {"free", "attention"}


def test_parse_wait_states_rejects_unknown_words():
    # A caller waiting for a state that can never arrive would block until the
    # timeout and then look like a hung agent — 400 instead.
    assert parse_wait_states("idle") is None
    assert parse_wait_states("free,bogus") is None
    assert parse_wait_states("") is None
    assert parse_wait_states(None) is None
    assert parse_wait_states(",") is None


def test_parse_wait_states_allows_unknown_state():
    # "the bridge lost track of this session" is a legitimate thing to wait for.
    assert parse_wait_states("unknown") == {"unknown"}


def test_parse_timeout_clamps_and_defaults():
    assert parse_timeout_ms(None) == DEFAULT_TIMEOUT_MS
    assert parse_timeout_ms("nonsense") == DEFAULT_TIMEOUT_MS
    assert parse_timeout_ms("5000") == 5000
    assert parse_timeout_ms(str(MAX_TIMEOUT_MS * 10)) == MAX_TIMEOUT_MS


def test_parse_timeout_never_unbounded():
    # 0 / negative must not mean "wait forever" — one wedged agent would pin a
    # client and a server thread indefinitely.
    assert parse_timeout_ms("0") == DEFAULT_TIMEOUT_MS
    assert parse_timeout_ms("-1") == DEFAULT_TIMEOUT_MS


def test_wait_outcome_matches_wanted_state():
    assert wait_outcome("free", {"free"}, "$3", "$3") == "matched"
    assert wait_outcome("busy", {"free"}, "$3", "$3") == "waiting"
    assert wait_outcome("attention", {"free", "attention"}, "$3", "$3") == "matched"


def test_wait_outcome_replacement_beats_a_matching_state():
    # THE guard: kill a wedged session, start a fresh one under the same name,
    # and it must not report the ORIGINAL work as finished.
    assert wait_outcome("free", {"free"}, "$3", "$9") == "replaced"
    assert wait_outcome("busy", {"free"}, "$3", "$9") == "replaced"


def test_wait_outcome_session_disappearing_counts_as_replaced():
    assert wait_outcome("free", {"free"}, "$3", None) == "replaced"


def test_wait_outcome_store_only_session_has_nothing_to_pin():
    # No tmux presence when the wait began → only the state matters, and a
    # session APPEARING later must not read as a replacement.
    assert wait_outcome("free", {"free"}, None, None) == "matched"
    assert wait_outcome("free", {"free"}, None, "$7") == "matched"
    assert wait_outcome("busy", {"free"}, None, "$7") == "waiting"


# ── the listing ─────────────────────────────────────────────────────────────


class _Ran:
    def __init__(self, returncode, stdout=""):
        self.returncode, self.stdout = returncode, stdout


def test_list_session_ids_reads_one_listing_for_every_name(monkeypatch):
    calls = []

    def run(argv, **_kw):
        calls.append(argv)
        return _Ran(0, "\n".join([_sess("a", "$1"), _sess("b", "$2")]))

    monkeypatch.setattr(wait_module.subprocess, "run", run)
    assert list_session_ids() == {"a": "$1", "b": "$2"}
    assert len(calls) == 1 and calls[0][:2] == ["tmux", "list-sessions"]


def test_list_session_ids_no_server_is_every_session_gone(monkeypatch):
    monkeypatch.setattr(wait_module.subprocess, "run", lambda *a, **k: _Ran(1))
    assert list_session_ids() == {}


@pytest.mark.parametrize("error", [FileNotFoundError, wait_module.subprocess.TimeoutExpired("tmux", 2)])
def test_list_session_ids_unreadable_is_none_not_empty(monkeypatch, error):
    # A hung server says nothing about any occupant: None, never {} (which reads as "all gone").
    def run(*_a, **_k):
        raise error

    monkeypatch.setattr(wait_module.subprocess, "run", run)
    assert list_session_ids() is None


# ── parsing names ───────────────────────────────────────────────────────────


def test_parse_session_names_keeps_the_callers_order_without_duplicates():
    assert parse_session_names("b,a,b,c", SESSION_NAME_RE) == ["b", "a", "c"]
    assert parse_session_names(" a , b ", SESSION_NAME_RE) == ["a", "b"]


@pytest.mark.parametrize(
    "raw",
    [None, "", ",", "a,,b", "a,b c", "a,$1", "a;b", ",".join(f"s{i}" for i in range(MAX_WAIT_SESSIONS + 1))],
)
def test_parse_session_names_refuses_malformed(raw):
    assert parse_session_names(raw, SESSION_NAME_RE) is None


def test_parse_session_names_takes_exactly_the_cap():
    names = [f"s{i}" for i in range(MAX_WAIT_SESSIONS)]
    assert parse_session_names(",".join(names), SESSION_NAME_RE) == names


# ── the engine ──────────────────────────────────────────────────────────────


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Rack:
    """States and occupants that a script moves poll by poll, counting every listing."""

    def __init__(self, states, ids):
        self.states, self.ids = dict(states), None if ids is None else dict(ids)
        self.listings = 0
        self.script = {}  # listing number → callable run before that listing answers

    def list_ids(self):
        self.listings += 1
        step = self.script.get(self.listings)
        if step:
            step(self)
        return None if self.ids is None else dict(self.ids)

    def read_state(self, name):
        return self.states.get(name, "unknown")


def run(rack, names, wanted=("free",), timeout_ms=10_000, **kw):
    clock = FakeClock()
    return wait_for_any(
        names,
        set(wanted),
        timeout_ms,
        read_state=rack.read_state,
        list_ids=rack.list_ids,
        clock=clock,
        sleep=clock.sleep,
        **kw,
    )


def test_an_immediate_match_costs_one_listing():
    rack = Rack({"a": "busy", "b": "free"}, {"a": "$1", "b": "$2"})
    result = run(rack, ["a", "b"])
    assert result.winner == 1 and result.outcomes == ("waiting", "matched") and not result.timed_out
    assert rack.listings == 1 and result.waited_ms == 0


def test_three_names_share_one_listing_per_poll():
    rack = Rack({"a": "busy", "b": "busy", "c": "busy"}, {"a": "$1", "b": "$2", "c": "$3"})
    rack.script[6] = lambda r: r.states.update(c="free")
    result = run(rack, ["a", "b", "c"])
    assert result.winner == 2 and result.states == ("busy", "busy", "free")
    assert rack.listings == 6  # six polls, six listings: never one per name
    assert result.waited_ms == 500


def test_simultaneous_matches_go_to_the_first_name_asked():
    rack = Rack({"a": "busy", "b": "busy", "c": "busy"}, {"a": "$1", "b": "$2", "c": "$3"})
    rack.script[3] = lambda r: r.states.update(b="free", c="free")
    result = run(rack, ["c", "a", "b"])
    assert result.outcomes == ("matched", "waiting", "matched") and result.winner == 0


def test_a_match_outranks_a_replacement_in_the_same_poll():
    rack = Rack({"a": "busy", "b": "busy"}, {"a": "$1", "b": "$2"})
    rack.script[2] = lambda r: (r.ids.update(a="$9"), r.states.update(b="free"))
    result = run(rack, ["a", "b"])
    assert result.outcomes == ("replaced", "matched") and result.winner == 1


def test_a_replaced_session_ends_the_wait_even_in_the_wanted_state():
    rack = Rack({"a": "busy", "b": "busy"}, {"a": "$1", "b": "$2"})
    rack.script[3] = lambda r: (r.ids.update(b="$7"), r.states.update(b="free"))
    result = run(rack, ["a", "b"])
    assert result.winner == 1 and result.outcomes[1] == "replaced" and not result.timed_out


def test_a_killed_session_is_a_replacement():
    rack = Rack({"a": "busy"}, {"a": "$1"})
    rack.script[2] = lambda r: r.ids.pop("a")
    assert run(rack, ["a"]).outcomes == ("replaced",)


def test_pins_come_from_the_first_listing_and_a_late_arrival_is_not_a_replacement():
    # `b` had no tmux presence when the wait began: store-only, so only its state counts.
    rack = Rack({"a": "busy", "b": "busy"}, {"a": "$1"})
    rack.script[2] = lambda r: r.ids.update(b="$5")
    rack.script[4] = lambda r: r.states.update(b="free")
    result = run(rack, ["a", "b"])
    assert result.winner == 1 and result.outcomes == ("waiting", "matched")


def test_an_unreadable_listing_is_neither_a_match_nor_a_replacement():
    rack = Rack({"a": "busy", "b": "busy"}, {"a": "$1", "b": "$2"})

    def hang(r):
        r.ids, r.saved = None, r.ids
        r.states.update(a="free")

    rack.script[2] = hang
    rack.script[3] = lambda r: setattr(r, "ids", r.saved)
    result = run(rack, ["a", "b"])
    assert rack.listings == 3 and result.winner == 0 and result.outcomes == ("matched", "waiting")


def test_an_unreadable_first_listing_pins_nothing():
    rack = Rack({"a": "free"}, None)
    assert run(rack, ["a"]).outcomes == ("matched",)


def test_timeout_reports_every_last_state_and_no_winner():
    rack = Rack({"a": "busy", "b": "attention"}, {"a": "$1", "b": "$2"})
    result = run(rack, ["a", "b"], timeout_ms=350)
    assert result.timed_out and result.winner is None and not result.gone
    assert result.states == ("busy", "attention") and result.outcomes == ("waiting", "waiting")
    # Polls at 0, 100, 200, 300 and the last one exactly at the deadline, never past it.
    assert rack.listings == 5 and result.waited_ms == 350


def test_a_hang_up_ends_the_wait():
    rack = Rack({"a": "busy"}, {"a": "$1"})
    asked = []
    result = run(rack, ["a"], client_gone=lambda: (asked.append(1), len(asked) >= 3)[1])
    assert result.gone and result.winner is None and not result.timed_out and rack.listings == 3


def test_pick_winner_ranks_matches_then_replacements_then_order():
    assert pick_winner(["waiting", "replaced", "matched", "matched"]) == 2
    assert pick_winner(["waiting", "replaced", "replaced"]) == 1
    assert pick_winner(["waiting", "waiting"]) is None


# ── slots and the hang-up probe ─────────────────────────────────────────────


def test_slots_never_block_and_come_back_on_every_exit():
    slots = WaiterSlots(2)
    with slots.held() as one, slots.held() as two, slots.held() as three:
        assert (one, two, three) == (True, True, False) and slots.in_use == 2
    assert slots.in_use == 0
    with pytest.raises(RuntimeError), slots.held() as taken:
        assert taken
        raise RuntimeError("a broken pipe mid-answer")
    assert slots.in_use == 0


def test_peer_closed_tells_a_hang_up_from_a_quiet_client():
    left, right = socket.socketpair()
    try:
        assert not peer_closed(left)
        right.send(b"x")
        assert not peer_closed(left)  # bytes ahead are a client still there, and stay unread
        assert left.recv(1) == b"x"
        right.close()
        assert peer_closed(left)
    finally:
        left.close()


# ── the routes over real HTTP ───────────────────────────────────────────────


class FakeTmux:
    def __init__(self, ids):
        self.ids = dict(ids)
        self.calls = 0
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            self.calls += 1
            return dict(self.ids)


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    tmux = FakeTmux({"rs-dev-a": "$1", "rs-dev-b": "$2", "rs-dev-c": "$3"})
    monkeypatch.setattr(main_module, "list_session_ids", tmux)
    store = StatusStore()
    handler = build_status_handler(
        store=store,
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    yield httpd.server_address[1], store, tmux, handler.WAIT_SLOTS
    httpd.shutdown()
    httpd.server_close()


def get(port, path, headers=None, timeout=5):
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    conn.request("GET", path, headers=headers or {})
    response = conn.getresponse()
    body = json.loads(response.read() or b"null")
    conn.close()
    return response.status, body


def until(predicate, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def set_state(store, session, state):
    store.set(session, state, None)


def test_wait_any_answers_the_session_that_matched_with_every_outcome(bridge):
    port, store, tmux, slots = bridge
    for name in ("rs-dev-a", "rs-dev-b", "rs-dev-c"):
        set_state(store, name, "busy")
    threading.Timer(0.25, set_state, (store, "rs-dev-b", "free")).start()
    status, body = get(port, "/wait-any?sessions=rs-dev-a,rs-dev-b,rs-dev-c&for=free&timeout_ms=5000")
    assert status == 200
    assert body["session"] == "rs-dev-b" and body["state"] == "free" and body["matched"] and not body["replaced"]
    assert [row["outcome"] for row in body["sessions"]] == ["waiting", "matched", "waiting"]
    assert [row["session"] for row in body["sessions"]] == ["rs-dev-a", "rs-dev-b", "rs-dev-c"]
    polls = body["waited_ms"] // 100 + 1
    # One listing per poll for all three names (a poll or two of scheduling slack, never three per poll).
    assert polls <= tmux.calls <= polls + 2
    assert until(lambda: slots.in_use == 0)


def test_wait_any_reports_a_replacement(bridge):
    port, store, tmux, _slots = bridge
    set_state(store, "rs-dev-a", "busy")
    set_state(store, "rs-dev-b", "busy")
    threading.Timer(0.2, lambda: tmux.ids.update({"rs-dev-a": "$8"})).start()
    status, body = get(port, "/wait-any?sessions=rs-dev-a,rs-dev-b&for=free&timeout_ms=5000")
    assert status == 200 and body["session"] == "rs-dev-a" and body["replaced"] and not body["matched"]


def test_wait_any_timeout_names_no_session(bridge):
    port, store, _tmux, _slots = bridge
    set_state(store, "rs-dev-a", "busy")
    status, body = get(port, "/wait-any?sessions=rs-dev-a,rs-dev-b&for=free&timeout_ms=150")
    assert status == 200 and body["timed_out"] and body["session"] is None and body["state"] is None
    assert [row["state"] for row in body["sessions"]] == ["busy", "unknown"]


def test_wait_keeps_its_answer_shape(bridge):
    port, store, _tmux, _slots = bridge
    set_state(store, "rs-dev-a", "free")
    status, body = get(port, "/wait?session=rs-dev-a&for=free&timeout_ms=1000")
    assert status == 200
    assert body == {
        "session": "rs-dev-a",
        "state": "free",
        "matched": True,
        "replaced": False,
        "timed_out": False,
        "waited_ms": body["waited_ms"],
    }


@pytest.mark.parametrize(
    "path",
    [
        "/wait-any?for=free",
        "/wait-any?sessions=&for=free",
        "/wait-any?sessions=a,b%20c&for=free",
        "/wait-any?sessions=rs-dev-a&for=idle",
        "/wait-any?sessions=" + ",".join(f"s{i}" for i in range(MAX_WAIT_SESSIONS + 1)) + "&for=free",
        "/wait?session=a%3Bb&for=free",
        "/wait?session=rs-dev-a&for=",
    ],
)
def test_malformed_requests_are_400_and_take_no_slot(bridge, path):
    port, _store, tmux, slots = bridge
    status, _body = get(port, path)
    assert status == 400 and tmux.calls == 0 and slots.in_use == 0


@pytest.mark.parametrize("path", ["/wait?session=rs-dev-a&for=free", "/wait-any?sessions=rs-dev-a&for=free"])
def test_both_waits_refuse_a_no_cors_browser_get(bridge, path):
    port, _store, tmux, _slots = bridge
    status, _body = get(port, path, {"Sec-Fetch-Site": "cross-site"})
    assert status == 403 and tmux.calls == 0


def _hold(port, path):
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    sock.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
    return sock


def test_both_routes_share_the_cap_and_recover_it_on_hang_up(bridge):
    port, store, _tmux, slots = bridge
    set_state(store, "rs-dev-a", "busy")
    held = [
        _hold(port, "/wait?session=rs-dev-a&for=free&timeout_ms=60000")
        if i % 2
        else _hold(port, "/wait-any?sessions=rs-dev-a,rs-dev-b&for=free&timeout_ms=60000")
        for i in range(MAX_WAITERS)
    ]
    try:
        assert until(lambda: slots.in_use == MAX_WAITERS)
        for path in ("/wait?session=rs-dev-a&for=free", "/wait-any?sessions=rs-dev-a&for=free"):
            status, body = get(port, path + "&timeout_ms=60000")
            assert status == 503 and body["limit"] == MAX_WAITERS
        assert slots.in_use == MAX_WAITERS
    finally:
        for sock in held:
            sock.close()
    # Every hung-up waiter gives its slot back within a poll, long before its 60 s timeout.
    assert until(lambda: slots.in_use == 0, seconds=3)
    set_state(store, "rs-dev-a", "free")
    assert get(port, "/wait-any?sessions=rs-dev-a&for=free&timeout_ms=1000")[0] == 200


def test_slots_come_back_after_answers_and_timeouts(bridge):
    port, store, _tmux, slots = bridge
    set_state(store, "rs-dev-a", "busy")
    threads = [
        threading.Thread(target=get, args=(port, "/wait?session=rs-dev-a&for=free&timeout_ms=100")) for _ in range(MAX_WAITERS)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert slots.in_use == 0
