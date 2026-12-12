"""rack_script/run_trace.py and the ring's trace and source reads (script_runs.py). No Node, no HTTP.

The runner's half, under real Node: test_script_trace.py.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import pytest

from tldrack.rack_script import run_trace, script_runs
from tldrack.rack_script.run_trace import TRACE_EVENTS_MAX
from tldrack.rack_script.script_runs import RUNNER_OFF, SOURCE_CHANGED, SOURCE_GONE, SOURCE_MAX_BYTES, ScriptRuns

PANE = ("%7", "rs-dev-a")
OTHER_PANE = ("%8", "rs-dev-b")
SCRIPT = b"return await rack.status('rs-dev-a');\n"
TRACE_MJS = Path(run_trace.__file__).with_name("trace.mjs").read_text(encoding="utf-8")


class Clock:
    def __init__(self) -> None:
        self.now = 1_764_300_000.0

    def __call__(self) -> float:
        return self.now


class Switch:
    def __init__(self, on: bool = True) -> None:
        self.on = on

    def rack_on(self) -> bool:
        return self.on

    def session_on(self, session: str) -> bool:
        return self.on

    def arm(self, session: str) -> str | None:
        return None if not self.rack_on() else "on" if self.session_on(session) else "off"


def totals(calls: int = 0, **over) -> dict:
    return {
        "calls": calls,
        "errors": 0,
        "intermediate_bytes": 0,
        "sessions": 0,
        "keys_read": 0,
        "keys_written": 0,
        "by_group": {"session": calls} if calls else {},
        **over,
    }


def event(seq: int, **over) -> dict:
    return {
        "seq": seq,
        "group": "session",
        "verb": "status",
        "target": {"session": "rs-dev-a"},
        "start_ms": seq * 10,
        "ms": 3,
        "bytes": 70,
        "outcome": "ok",
        **over,
    }


def post(run_id: str, events=(), **over) -> dict:
    return {
        "run": run_id,
        "t0_ms": 1_764_300_000_000,
        "events": list(events),
        "current": None,
        "in_flight": 0,
        "dropped": 0,
        "totals": totals(len(events)),
        **over,
    }


@pytest.fixture
def ring(tmp_path):
    clock = Clock()
    switch = Switch()
    runs = ScriptRuns(switch, clock=clock, root=lambda: tmp_path / "script-runs")
    return runs, clock, switch, tmp_path / "script-runs"


def start(runs: ScriptRuns, source: bytes = SCRIPT, *, path: str | None = None) -> str:
    body = {
        "timeout_s": 10,
        "source": "file" if path else "stdin",
        "script_bytes": len(source),
        "script_sha256": hashlib.sha256(source).hexdigest(),
        "script_path": path,
    }
    status, answer = runs.start(PANE, body)
    assert status == 201, answer
    return answer["run"]["id"]


def end(runs: ScriptRuns, run_id: str, outcome: str = "ok", **over) -> dict:
    body = {
        "run": run_id,
        "outcome": outcome,
        "exit_code": 0 if outcome == "ok" else 1,
        "signal": None,
        "seconds": 1.5,
        "result_bytes": None,
        "stdout_bytes": 0,
        "stderr_bytes": 0,
        **over,
    }
    status, answer = runs.end(PANE, body)
    assert status == 200, answer
    return answer["run"]


def copy(root: Path, run_id: str, text: bytes = SCRIPT) -> Path:
    directory = root / run_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "script.mjs").write_bytes(text)
    return directory / "script.mjs"


# ── the trace a run carries ─────────────────────────────────────────────────


def test_a_run_carries_its_live_state_and_its_totals_never_its_events_in_the_list(ring):
    runs, clock, _, _ = ring
    run_id = start(runs)
    clock.now += 2
    current = {
        "seq": 2,
        "group": "session",
        "verb": "wait_any",
        "target": {"sessions": ["rs-dev-a", "rs-dev-b"]},
        "start_ms": 1500,
    }
    assert runs.trace_post(PANE, post(run_id, [event(1)], current=current, in_flight=1, totals=totals(2, sessions=2)))[0] == 200
    (row,) = runs.recent()[1]["runs"]
    assert row["outcome"] is None and row["elapsed_s"] == 2 and row["deadline_at"] == row["started_at"] + 10
    trace = row["trace"]
    assert trace["current"]["verb"] == "wait_any" and trace["current"]["since_at"] == 1_764_300_000 + 1.5
    assert trace["in_flight"] == 1 and trace["totals"]["calls"] == 2
    assert trace["events"] == 1 and not any(isinstance(value, list) for value in trace.values()), "a count, never the events"
    clock.now += 1
    assert runs.recent()[1]["runs"][0]["elapsed_s"] == 3, "elapsed moves while it runs"
    status, read = runs.trace(run_id)
    assert status == 200 and read["events"] == [event(1)] and read["run"]["trace"]["current"]["seq"] == 2


def test_events_land_once_by_seq_in_start_order_and_are_capped_whatever_a_poster_sends(ring):
    runs, _, _, _ = ring
    run_id = start(runs)
    assert runs.trace_post(PANE, post(run_id, [event(3), event(1)]))[0] == 200
    assert runs.trace_post(PANE, post(run_id, [event(1), event(2)]))[0] == 200, "a retried post lands once"
    assert [e["seq"] for e in runs.trace(run_id)[1]["events"]] == [1, 2, 3]
    for first in range(4, 400, TRACE_EVENTS_MAX):
        batch = [event(seq) for seq in range(first, min(first + TRACE_EVENTS_MAX, 400))]
        assert runs.trace_post(PANE, post(run_id, batch, dropped=196, totals=totals(399)))[0] == 200
    read = runs.trace(run_id)[1]
    assert len(read["events"]) == TRACE_EVENTS_MAX and read["run"]["trace"]["dropped"] == 196
    assert read["run"]["trace"]["totals"]["calls"] == 399


def test_a_final_post_names_where_it_died_and_closes_the_trace(ring):
    runs, _, _, _ = ring
    run_id = start(runs)
    died = {"seq": 1, "group": "lead", "verb": "state", "target": None, "start_ms": 4}
    failed = event(1, group="lead", verb="state", target=None, outcome="refused", code="not_lead")
    assert runs.trace_post(PANE, post(run_id, [failed], final=True, died_in=died))[0] == 200
    status, answer = runs.trace_post(PANE, post(run_id, [event(2)]))
    assert status == 400 and "closed" in answer["error"]
    row = end(runs, run_id, "error")
    assert row["trace"]["died_in"]["verb"] == "state" and row["trace"]["final"] is True and row["trace"]["current"] is None


def test_a_run_killed_with_no_final_post_died_inside_its_last_current_call(ring):
    runs, _, _, _ = ring
    run_id = start(runs)
    current = {"seq": 1, "group": "session", "verb": "sessions", "target": None, "start_ms": 30}
    runs.trace_post(PANE, post(run_id, current=current, in_flight=1, totals=totals(1)))
    row = end(runs, run_id, "timeout", signal="SIGKILL", exit_code=None)
    assert row["trace"]["died_in"]["verb"] == "sessions" and row["trace"]["current"] is None
    assert runs.trace_post(PANE, post(run_id))[0] == 409, "an ended run takes no more trace"


def test_a_run_that_ends_ok_died_nowhere(ring):
    runs, _, _, _ = ring
    run_id = start(runs)
    runs.trace_post(PANE, post(run_id, current={"seq": 1, "group": "memory", "verb": "get", "target": None, "start_ms": 1}))
    assert end(runs, run_id)["trace"]["died_in"] is None


def test_only_the_starting_pane_traces_its_run(ring):
    runs, _, _, _ = ring
    run_id = start(runs)
    assert runs.trace_post(OTHER_PANE, post(run_id))[0] == 404
    assert runs.trace_post(None, post(run_id))[0] == 403
    assert runs.trace_post(PANE, post("sr-000000000000"))[0] == 404
    assert runs.trace(run_id)[1]["run"]["trace"] is None


CANARY = "canary-7f3a9c-never-leaves-this-machine"


@pytest.mark.parametrize(
    ("change", "says"),
    [
        (lambda b: b.update(value=CANARY), "unknown fields"),
        (lambda b: b["events"][0].update(value=CANARY), "unknown event fields"),
        (lambda b: b["events"][0].update(result=CANARY), "unknown event fields"),
        (lambda b: b["events"][0]["target"].update(text=CANARY), "unknown target fields"),
        (lambda b: b["events"][0]["target"].update(session=f"{CANARY} with words"), "target.session"),
        (lambda b: b["events"][0]["target"].update(key="k" * 129), "target.key"),
        (lambda b: b["events"][0]["target"].update(sessions=["a"] * 9), "target.sessions"),
        (lambda b: b["events"][0].update(verb="spawn"), "event.verb"),
        (lambda b: b["events"][0].update(group="shell"), "event.group"),
        (lambda b: b["events"][0].update(outcome="fine"), "event.outcome"),
        (lambda b: b["events"][0].update(code="Not A Word"), "event.code"),
        (lambda b: b["events"][0].update(bytes=-1), "event.bytes"),
        (lambda b: b["events"][0].update(ms=True), "event.ms"),
        (lambda b: b["totals"].update(note=CANARY), "totals must hold"),
        (lambda b: b["totals"]["by_group"].update(shell=1), "by_group"),
        (
            lambda b: b.update(
                current={"seq": 1, "group": "session", "verb": "status", "target": None, "start_ms": 0, "value": 1}
            ),
            "current",
        ),
        (lambda b: b.update(events=[event(i) for i in range(TRACE_EVENTS_MAX + 1)]), "at most"),
        (lambda b: b.update(t0_ms="now"), "t0_ms"),
        (lambda b: b.update(final="yes"), "final"),
    ],
)
def test_a_post_with_anything_but_names_sizes_and_times_is_refused_whole(ring, change, says):
    runs, _, _, _ = ring
    run_id = start(runs)
    body = post(run_id, [event(1)])
    change(body)
    status, answer = runs.trace_post(PANE, body)
    assert status == 400 and says in answer["error"], answer
    assert runs.trace(run_id)[1]["run"]["trace"] is None, "nothing of a refused post is kept"
    assert CANARY not in json.dumps(runs.recent()[1])


def test_with_the_runner_off_no_trace_is_kept_and_every_read_refuses(ring):
    runs, _, switch, root = ring
    run_id = start(runs)
    copy(root, run_id)
    switch.on = False
    status, answer = runs.trace_post(PANE, post(run_id, [event(1)]))
    assert status == 403 and answer["code"] == RUNNER_OFF
    for read in (runs.trace, runs.source):
        status, answer = read(run_id)
        assert status == 403 and answer["code"] == RUNNER_OFF
    switch.on = True
    assert runs.trace(run_id)[1]["run"]["trace"] is None


def test_a_trace_leaves_with_its_run(tmp_path):
    runs = ScriptRuns(Switch(), clock=Clock(), recent_max=2, root=lambda: tmp_path)
    first = start(runs)
    runs.trace_post(PANE, post(first, [event(1)]))
    end(runs, first)
    end(runs, start(runs))
    start(runs)
    assert runs.trace(first)[0] == 404


# ── the script a run ran ────────────────────────────────────────────────────


def test_the_source_read_returns_exactly_what_ran(ring):
    runs, _, _, root = ring
    run_id = start(runs, path="/srv/rack/scripts/poll.mjs")
    copy(root, run_id)
    status, answer = runs.source(run_id)
    assert status == 200 and answer["text"] == SCRIPT.decode() and answer["truncated"] is False
    assert answer["bytes"] == len(SCRIPT) and answer["script_path"] == "/srv/rack/scripts/poll.mjs" and answer["source"] == "file"
    (row,) = runs.recent()[1]["runs"]
    assert "text" not in row and SCRIPT.decode() not in json.dumps(row), "the list never carries the source"


def test_a_big_script_is_cut_at_64_kib_and_says_so(ring):
    runs, _, _, root = ring
    big = ("// é\n" * 20_000).encode()
    run_id = start(runs, big)
    copy(root, run_id, big)
    answer = runs.source(run_id)[1]
    assert answer["truncated"] is True and answer["bytes"] == len(big)
    assert len(answer["text"].encode()) <= SOURCE_MAX_BYTES and big.decode().startswith(answer["text"])


def test_a_changed_gone_or_linked_copy_is_refused(ring, tmp_path):
    runs, _, _, root = ring
    gone = start(runs)
    assert runs.source(gone)[1]["code"] == SOURCE_GONE
    changed = start(runs)
    copy(root, changed, b"return 'edited after the run';\n")
    assert runs.source(changed)[1]["code"] == SOURCE_CHANGED
    linked = start(runs)
    elsewhere = tmp_path / "elsewhere.mjs"
    elsewhere.write_bytes(SCRIPT)
    (root / linked).mkdir(parents=True)
    os.symlink(elsewhere, root / linked / "script.mjs")
    assert runs.source(linked)[1]["code"] == SOURCE_GONE, "a link is never followed, even to the same bytes"
    folder = start(runs)
    (root / folder / "script.mjs").mkdir(parents=True)
    assert runs.source(folder)[1]["code"] == SOURCE_GONE


def test_a_start_from_an_older_cli_has_no_hash_and_its_source_is_never_served(ring):
    runs, _, _, root = ring
    status, answer = runs.start(PANE, {"timeout_s": 5, "source": "stdin", "script_bytes": len(SCRIPT)})
    assert status == 201
    copy(root, answer["run"]["id"])
    assert runs.source(answer["run"]["id"])[1]["code"] == SOURCE_CHANGED


@pytest.mark.parametrize(
    ("over", "says"),
    [
        ({"script_sha256": "ABC"}, "script_sha256"),
        ({"script_path": "relative/x.mjs", "source": "file"}, "script_path"),
        ({"script_path": "/x\n.mjs", "source": "file"}, "script_path"),
        ({"script_path": "/" + "a" * 1100, "source": "file"}, "script_path"),
        ({"script_path": "/x.mjs"}, "stdin names none"),
        ({"source": "file"}, "a file names its script_path"),
    ],
)
def test_a_start_holds_the_scripts_identity_to_shape(ring, over, says):
    runs, _, _, _ = ring
    body = {"timeout_s": 5, "source": "stdin", "script_bytes": 4, "script_sha256": "0" * 64, "script_path": None, **over}
    status, answer = runs.start(PANE, body)
    assert status == 400 and says in answer["error"]


@pytest.mark.parametrize("bad", ["", "sr-xyz", "../../etc", None, 7])
def test_a_read_names_a_run_id_or_nothing(ring, bad):
    runs, _, _, _ = ring
    for read in (runs.trace, runs.source):
        assert read(bad)[0] == 400


# ── the twins ───────────────────────────────────────────────────────────────


def mjs_number(name: str) -> int:
    found = re.search(rf"^export const {name} = ([0-9_ *]+);", TRACE_MJS, re.MULTILINE)
    assert found, f"trace.mjs has no {name}"
    value = 1
    for part in found.group(1).split("*"):
        value *= int(part.strip().replace("_", ""))
    return value


def test_the_runner_and_the_bridge_hold_one_set_of_caps():
    assert mjs_number("TRACE_EVENTS_MAX") == run_trace.TRACE_EVENTS_MAX
    assert mjs_number("TARGET_MAX") == run_trace.TARGET_MAX
    assert mjs_number("TARGET_NAMES_MAX") == run_trace.TARGET_NAMES_MAX
    assert mjs_number("POST_MAX_BYTES") < run_trace.TRACE_BODY_MAX_BYTES
    assert run_trace._MS_MAX == script_runs.MAX_SECONDS * 1000
    assert "/^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$/" in TRACE_MJS and run_trace.TOKEN.pattern.startswith(
        "[A-Za-z0-9][A-Za-z0-9._:/@+-]"
    )
    assert json.dumps(sorted(run_trace.CALL_OUTCOMES)) == json.dumps(sorted(["ok", "refused", "error", "timeout", "cut"]))
