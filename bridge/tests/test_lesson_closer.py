"""The session of a reflection goes once its answer was taken (`lessons/closer.py`). What keeps any session whose work is done:
`test_playbook_engine.py` § A step that is done gives its session back, which runs the same `DoneSessions`."""

from __future__ import annotations

import pytest
from test_memory_routes import A, build_rack
from test_session_routes import _record_tmux

from tldrack import main as main_module
from tldrack.lessons.closer import ReflectionCloser
from tldrack.lessons.session import SessionReader
from tldrack.session_engine import CLOSE_AFTER_SECONDS, DoneSessions, LiveSession

ANSWERED_AT = 1000.0


class World:
    """One reflection on a rack that this test speaks for."""

    def __init__(self) -> None:
        self.now, self.asked = ANSWERED_AT, 0
        self.live = {A: LiveSession("vc-3", "free", prompted=True, began=ANSWERED_AT - 90)}
        self.held: set[str] = set()
        self.closed: list[str] = []
        done = DoneSessions(self.sessions, self.close, lambda name: name in self.held, lambda: self.now)
        self.closer = ReflectionCloser(done, log=lambda _line: None, clock=lambda: self.now)

    def sessions(self) -> dict[str, LiveSession]:
        self.asked += 1
        return dict(self.live)

    def close(self, name: str, still) -> tuple[int, dict]:
        if not still():
            return 409, {}
        self.closed.append(name)
        self.live.clear()
        return 200, {"ok": True, "killed": True}

    def turns(self, **more) -> None:
        self.live[A] = self.live[A]._replace(**more)

    def after_a_minute(self) -> list[str]:
        self.closer.advance()
        self.now += CLOSE_AFTER_SECONDS
        self.closer.advance()
        return self.closed


@pytest.fixture
def world() -> World:
    return World()


def test_one_that_answered_is_closed_a_minute_after_its_turn_and_then_tmux_is_left_alone(world):
    assert world.after_a_minute() == [] and world.asked == 0, "it has not answered"
    world.turns(state="busy")  # the turn that sent the answer
    world.closer.answered(A)
    assert world.after_a_minute() == []
    world.turns(state="free")
    world.closer.advance()
    assert world.closed == [], "the minute begins with the end of its turn"
    assert world.after_a_minute() == ["vc-3"]
    asked = world.asked
    world.closer.advance()
    assert world.asked == asked and not world.closer._open


@pytest.mark.parametrize("session", [{"kept": True}, {"state": "attention"}, {"state": "unknown"}])
def test_one_that_is_wanted_asks_or_cannot_be_told_stays_until_that_is_over(world, session):
    world.turns(**session)
    world.closer.answered(A)
    assert world.after_a_minute() == [] and world.closer._open
    world.turns(state="free", kept=False)
    assert world.after_a_minute() == ["vc-3"]


def test_a_line_that_was_not_sent_keeps_it(world):
    world.held = {"vc-3"}
    world.closer.answered(A)
    assert world.after_a_minute() == [] and world.closer._open


def test_one_that_was_written_to_since_is_the_operators(world):
    world.closer.answered(A)
    world.turns(began=ANSWERED_AT + 5)
    assert world.after_a_minute() == [] and not world.closer._open


# ── On the bridge ─────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("row", "closes"), [({"open_work": True}, True), ({"asking": {"by": "closing"}}, False), ({}, True)])
def test_the_bridge_closes_what_its_reader_says_has_answered(tmp_path, monkeypatch, row, closes):
    """Laya can take "a draft waits for you" for work that needs the operator. It is not: the draft is on the findings page."""
    made = []
    rack, httpd = build_rack(tmp_path, monkeypatch, lesson_reader=lambda one: made.append(one) or SessionReader(one, tmp_path))
    try:
        calls = _record_tmux(monkeypatch)
        monkeypatch.setattr(main_module, "read_tmux_sessions", lambda: {"vc-3": {"lineage": {"id": A}}, "vc-4": {}})
        monkeypatch.setattr(main_module, "capture_pane", lambda _session: "")
        monkeypatch.setattr(main_module.asks, "turn_rows", lambda _rows: [{"session": "vc-3", "state": "free", **row}])
        closer = rack.handler.reflections
        monkeypatch.setattr("tldrack.session_engine.CLOSE_AFTER_SECONDS", -1.0)  # at the first look
        closer.clock = lambda: main_module.time.time() + 60  # after the store's own start
        closer.advance()
        assert not [call for call in calls if "kill-session" in call]
        made[0].answered(A)
        closer.advance()
        killed = [call[-1] for call in calls if "kill-session" in call]
        assert killed == (["=vc-3"] if closes else [])
    finally:
        httpd.shutdown()
        httpd.server_close()
