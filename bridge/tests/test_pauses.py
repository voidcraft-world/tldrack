"""pauses.py — the operator's pauses: set, timed, spent, resumed by a prompt, and read back from disk."""

import json

from tldrack.pauses import MAX_PAUSE_SECONDS, SessionPauseStore, clean_pause, is_active

NOW = 1_800_000_000.0
DAY = 86400.0


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


def test_a_pause_is_kept_with_its_time_and_survives_a_reload(tmp_path):
    path = tmp_path / "pauses.json"
    clock = Clock()
    store = SessionPauseStore(path, clock=clock)
    assert store.set("vc-3", True) is True
    clock.now += 60
    # Pausing a paused session changes nothing: the first time stands.
    assert store.set("vc-3", True) is False
    assert SessionPauseStore(path, clock=clock).active() == {"vc-3": {"paused_at": NOW}}
    assert store.set("vc-3", False) is True
    assert store.set("vc-3", False) is False
    assert SessionPauseStore(path, clock=clock).active() == {}


def test_a_new_end_on_a_paused_session_keeps_its_start(tmp_path):
    clock = Clock()
    store = SessionPauseStore(tmp_path / "pauses.json", clock=clock)
    store.set("vc-3", True)
    clock.now += 60
    assert store.set("vc-3", True, NOW + 3 * DAY) is True
    assert store.active() == {"vc-3": {"paused_at": NOW, "until": NOW + 3 * DAY}}
    # Back to "until I resume it" is a change too.
    assert store.set("vc-3", True) is True
    assert store.active() == {"vc-3": {"paused_at": NOW}}


def test_a_spent_pause_reads_over_and_only_a_write_drops_it(tmp_path):
    path = tmp_path / "pauses.json"
    clock = Clock()
    store = SessionPauseStore(path, clock=clock)
    store.set("vc-3", True, NOW + DAY)
    store.set("vc-4", True)
    clock.now += 2 * DAY
    assert list(store.active()) == ["vc-4"]
    # Reading deleted nothing: the file still holds it (cleanup is pressed, never scheduled).
    assert "vc-3" in json.loads(path.read_text())["sessions"]
    # A spent pause is not a pause: pausing it again starts afresh.
    assert store.set("vc-3", True) is True
    assert store.active()["vc-3"] == {"paused_at": clock.now}


def test_the_write_the_operator_makes_drops_every_spent_pause(tmp_path):
    path = tmp_path / "pauses.json"
    clock = Clock()
    store = SessionPauseStore(path, clock=clock)
    store.set("vc-3", True, NOW + DAY)
    clock.now += 2 * DAY
    store.set("vc-5", True)
    assert sorted(json.loads(path.read_text())["sessions"]) == ["vc-5"]


def test_a_prompt_resumes_and_says_whether_a_pause_held(tmp_path):
    clock = Clock()
    store = SessionPauseStore(tmp_path / "pauses.json", clock=clock)
    assert store.resume_on_prompt("vc-3") is False
    store.set("vc-3", True)
    assert store.resume_on_prompt("vc-3") is True
    assert store.active() == {}
    store.set("vc-4", True, NOW + DAY)
    clock.now += 2 * DAY
    assert store.resume_on_prompt("vc-4") is False


def test_a_rename_moves_the_pause_and_a_forget_drops_it(tmp_path):
    store = SessionPauseStore(tmp_path / "pauses.json", clock=Clock())
    store.set("vc-3", True)
    assert store.rename("vc-3", "kernel") is True
    assert list(store.active()) == ["kernel"]
    assert store.forget("kernel") is True
    assert store.active() == {}


def test_an_end_must_be_ahead_and_within_a_year(tmp_path):
    store = SessionPauseStore(tmp_path / "pauses.json", clock=Clock())
    assert store.check_until(None) is None
    assert store.check_until(NOW + DAY) is None
    assert store.check_until(NOW + MAX_PAUSE_SECONDS) is None
    assert store.check_until(NOW) == "until is already past"
    assert store.check_until(NOW + MAX_PAUSE_SECONDS + 1) == "until is more than a year away"
    for bad in ("friday", True, float("nan"), float("inf"), -5, {}):
        assert store.check_until(bad) == "until must be epoch seconds, or null"


def test_a_bad_entry_is_dropped_alone_and_a_bad_end_holds_until_resumed(tmp_path):
    path = tmp_path / "pauses.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "sessions": {
                    "vc-1": {"paused_at": 5.0},
                    "vc-2": {"paused_at": 5.0, "until": "soon"},
                    "vc-3": 5.0,
                    "vc-4": {"paused_at": -1},
                    "bad name": {"paused_at": 5.0},
                },
            }
        )
    )
    assert SessionPauseStore(path, clock=Clock()).active() == {"vc-1": {"paused_at": 5.0}, "vc-2": {"paused_at": 5.0}}


def test_clean_pause_and_is_active_are_pure():
    assert clean_pause({"paused_at": 5, "until": 9}) == {"paused_at": 5.0, "until": 9.0}
    assert clean_pause({"until": 9}) is None
    assert is_active({"paused_at": 5.0}, 1e12) is True
    assert is_active({"paused_at": 5.0, "until": 9.0}, 8.9) is True
    assert is_active({"paused_at": 5.0, "until": 9.0}, 9.0) is False
