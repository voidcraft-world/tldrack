"""rack_script/script_runs.py: the runner's one access door and its recent-runs ring. No Node, no HTTP."""

from __future__ import annotations

import json

import pytest

from tldrack.rack_script.script_runs import (
    BUSY,
    LOST_GRACE_SECONDS,
    NO_PANE,
    RUNNER_OFF,
    SESSION_OFF,
    ScriptRuns,
    timeout_error,
)

PANE = ("%7", "rs-dev-a")
OTHER_PANE = ("%8", "rs-dev-b")
START = {"timeout_s": 3, "source": "stdin", "script_bytes": 40}


class Clock:
    def __init__(self) -> None:
        self.now = 1_764_300_000.0

    def __call__(self) -> float:
        return self.now


class On:
    """The access a switch will give: the rack on, and every session but the ones named off."""

    def __init__(self, off: tuple[str, ...] = ()) -> None:
        self.off = off

    def rack_on(self) -> bool:
        return True

    def session_on(self, session: str) -> bool:
        return session not in self.off

    def arm(self, session: str) -> str | None:
        return None if not self.rack_on() else "on" if self.session_on(session) else "off"


def ended(run_id: str, outcome: str = "ok", **over) -> dict:
    return {
        "run": run_id,
        "outcome": outcome,
        "exit_code": 0,
        "signal": None,
        "seconds": 0.5,
        "result_bytes": 12,
        "stdout_bytes": 0,
        "stderr_bytes": 0,
        **over,
    }


def started(runs: ScriptRuns, caller=PANE) -> str:
    status, body = runs.start(caller, START)
    assert status == 201, body
    return body["run"]["id"]


def test_the_runner_is_off_unless_an_access_says_on():
    runs = ScriptRuns()
    assert runs.start(PANE, START) == (403, {"ok": False, "code": RUNNER_OFF, "error": "the script runner is off for this rack"})
    status, body = runs.recent()
    assert status == 403 and body["code"] == RUNNER_OFF
    runs.access = On()
    assert runs.recent() == (200, {"ok": True, "runs": [], "max": 50}), "the refused start recorded nothing"


def test_a_session_outside_the_trial_and_a_caller_with_no_pane_are_refused():
    runs = ScriptRuns(On(off=("rs-dev-b",)))
    status, body = runs.start(OTHER_PANE, START)
    assert status == 403 and body["code"] == SESSION_OFF and "rs-dev-b" in body["error"]
    status, body = runs.start(None, START)
    assert status == 403 and body["code"] == NO_PANE


@pytest.mark.parametrize(
    ("body", "says"),
    [
        ({**START, "timeout_s": 0}, "more than 0"),
        ({**START, "timeout_s": 600}, "under 600"),
        ({**START, "timeout_s": True}, "whole number"),
        ({**START, "timeout_s": "100"}, "whole number"),
        ({**START, "timeout_s": 2.5}, "whole number"),
        ({**START, "source": "url"}, "source"),
        ({**START, "script_bytes": 0}, "script_bytes"),
        ({**START, "script_bytes": 256 * 1024 + 1}, "script_bytes"),
        ({**START, "session": "rs-dev-b"}, "unknown fields: session"),
    ],
)
def test_a_start_outside_the_contract_is_a_400_and_records_nothing(body, says):
    runs = ScriptRuns(On())
    status, answer = runs.start(PANE, body)
    assert status == 400 and says in answer["error"]
    assert runs.recent()[1]["runs"] == []


def test_the_timeout_rule_is_one_rule():
    assert timeout_error(1) is None and timeout_error(599) is None and timeout_error(100) is None
    assert timeout_error(-1) and timeout_error(600) and timeout_error(None)


def test_a_run_is_recorded_from_start_to_end_with_metadata_only():
    clock = Clock()
    runs = ScriptRuns(On(), clock=clock)
    run_id = started(runs)
    (running,) = runs.recent()[1]["runs"]
    assert running["outcome"] is None and running["session"] == "rs-dev-a" and running["source"] == "stdin"
    assert "_pane" not in running, "the pane that may end a run is the bridge's, not the wire's"
    clock.now += 2
    status, body = runs.end(PANE, ended(run_id, "error", exit_code=1, result_bytes=None, stderr_bytes=300))
    assert status == 200 and body["run"]["outcome"] == "error" and body["run"]["ended_at"] == clock.now
    assert set(body["run"]) == {
        "id",
        "session",
        "source",
        "script_bytes",
        "timeout_s",
        "started_at",
        "ended_at",
        "outcome",
        "seconds",
        "exit_code",
        "signal",
        "result_bytes",
        "stdout_bytes",
        "stderr_bytes",
        "context_bytes",
        "script_sha256",
        "script_path",
        "elapsed_s",
        "deadline_at",
        "trace",
    }


def test_only_the_starting_pane_ends_a_run_and_only_once():
    runs = ScriptRuns(On())
    run_id = started(runs)
    assert runs.end(OTHER_PANE, ended(run_id))[0] == 404
    assert runs.end(None, ended(run_id))[0] == 403
    assert runs.end(PANE, ended("sr-000000000000"))[0] == 404
    assert runs.end(PANE, ended(run_id))[0] == 200
    status, body = runs.end(PANE, ended(run_id, "timeout"))
    assert status == 409 and body["run"]["outcome"] == "ok"


def test_a_renamed_session_keeps_its_run_because_the_pane_does():
    runs = ScriptRuns(On())
    run_id = started(runs)
    assert runs.end(("%7", "rs-dev-a-renamed"), ended(run_id))[0] == 200


@pytest.mark.parametrize(
    "over",
    [
        {"outcome": "lost"},
        {"outcome": "fine"},
        {"run": "../../etc"},
        {"exit_code": "1"},
        {"exit_code": 999},
        {"signal": "kill -9"},
        {"seconds": -1},
        {"seconds": 10_000},
        {"stdout_bytes": None},
        {"result_bytes": -4},
        {"stdout": "a log line"},
        {"result_path": "/somewhere"},
    ],
)
def test_an_end_outside_the_contract_is_a_400(over):
    runs = ScriptRuns(On())
    run_id = started(runs)
    status, _body = runs.end(PANE, {**ended(run_id), **over})
    assert status == 400
    assert runs.recent()[1]["runs"][0]["outcome"] is None


def test_an_end_is_taken_after_the_switch_went_off_but_no_start_is():
    runs = ScriptRuns(On())
    run_id = started(runs)
    from tldrack.rack_script.script_runs import RunnerOff

    runs.access = RunnerOff()
    assert runs.end(PANE, ended(run_id))[0] == 200
    assert runs.start(PANE, START)[0] == 403


def test_a_run_nobody_ended_reads_lost_after_its_deadline_and_a_late_end_still_lands():
    clock = Clock()
    runs = ScriptRuns(On(), clock=clock)
    run_id = started(runs)
    clock.now += START["timeout_s"] + LOST_GRACE_SECONDS
    assert runs.recent()[1]["runs"][0]["outcome"] is None, "still inside the grace"
    clock.now += 1
    assert runs.recent()[1]["runs"][0]["outcome"] == "lost"
    assert runs.end(PANE, ended(run_id, "killed"))[0] == 200
    assert runs.recent()[1]["runs"][0]["outcome"] == "killed"


def test_runs_held_at_once_are_capped_and_a_lost_one_stops_counting():
    clock = Clock()
    runs = ScriptRuns(On(), clock=clock, max_running=2)
    first = started(runs)
    started(runs)
    status, body = runs.start(PANE, START)
    assert status == 429 and body["code"] == BUSY
    runs.end(PANE, ended(first))
    third = started(runs)
    status, _ = runs.start(PANE, START)
    assert status == 429
    clock.now += START["timeout_s"] + LOST_GRACE_SECONDS + 1
    assert started(runs) and third


def test_the_ring_drops_the_oldest_finished_run_and_never_a_running_one():
    runs = ScriptRuns(On(), recent_max=3)
    keep_running = started(runs)
    finished = [started(runs) for _ in range(2)]
    for run_id in finished:
        runs.end(PANE, ended(run_id))
    newest = started(runs)
    ids = [run["id"] for run in runs.recent()[1]["runs"]]
    assert ids == [newest, finished[1], keep_running]
    assert runs.end(PANE, ended(keep_running))[0] == 200


def test_recent_is_newest_first_and_takes_a_limit():
    runs = ScriptRuns(On())
    ids = [started(runs) for _ in range(3)]
    assert [run["id"] for run in runs.recent(2)[1]["runs"]] == ids[:0:-1]
    assert runs.recent(0)[0] == 400 and runs.recent(51)[0] == 400 and runs.recent("2")[0] == 400


# ── the envelope's ceiling (rack_script/cli.py `bounded`) ─────────────────────


def test_an_envelope_that_escaping_would_swell_is_trimmed_under_its_ceiling_in_order():
    from tldrack.rack_script.cli import ENVELOPE_MAX, bounded

    swollen = "\x01" * 1024  # each byte prints as \u0001: six times its size
    answer = {
        "run": "sr-000000000001",
        "outcome": "error",
        "error": {"name": "Error", "message": swollen, "stack": swollen * 2},
        "stderr_tail": swollen,
        "logs": {"dir": "/x", "stdout_bytes": 0, "stderr_bytes": 1024},
    }
    text = bounded(answer)
    assert len(text.encode()) <= ENVELOPE_MAX
    printed = json.loads(text)
    assert printed["trimmed"] == ["stderr_tail", "error.stack"] and printed["error"]["message"] == swollen


def test_a_small_envelope_is_printed_whole():
    from tldrack.rack_script.cli import bounded

    answer = {"run": "sr-000000000001", "outcome": "ok", "result": [1, 2], "result_bytes": 5}
    assert json.loads(bounded(dict(answer))) == answer
