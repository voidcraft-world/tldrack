"""Two bugs reported beside finished work outlive everything that ends that work: reading, grading, a merge, the close, a
bridge restart and another session under the old name. One temporary rack database, over real HTTP.

A LAUNCH is a bridge as a restart makes it: a new handler, a new `RackDb` on the same file, a new decision secret, and
nothing in memory from the one before. The browser's half, on a real bridge that restarts itself, is
`ui/tests/e2e/findings.e2e.ts`. One route at a time is `test_finding_routes.py`'s; the store's rules are
`test_findings.py`'s.

WHAT IS SIMULATED. The step's merge and close are the records `lead/close.py` leaves, written straight to the run: no
GitHub is asked. Laya is `test_open_work.py`'s fake. An empty review result is sent to the findings' own doors here; a real
review that comes back clean is `test_review_acceptance.py`'s.
"""

from __future__ import annotations

import copy
import json
import subprocess
from collections.abc import Callable, Iterator

import pytest
import test_memory_routes
from test_finding_routes import FOUR, PAGE, Findings, decide, report
from test_memory_routes import LINEAGES, build_rack, live_rows
from test_open_work import FakeLayaPlugin, decision_id
from voidcraft_world_bridge.policy import CallerPolicy

from tldrack import main as main_module
from tldrack.decision_secret import SECRET_HEADER, DecisionSecret
from tldrack.main import StatusStore

SOURCE, ORIGINAL = "rs-dev-a", LINEAGES["rs-dev-a"]
NAMESAKE = "e0e0e0e0-0000-4000-8000-00000000000e"
DONE = {"done": 4, "total": 4, "current": None, "title": "Ship the import"}
NONE_HELD = {"open": 0, "deferred": 0, "resolved": 0, "dismissed": 0}
LABEL_BUG, CLOCK_BUG = "Renaming a board drops its label", "The export page's clock is an hour behind"
OPERATOR = {"kind": "operator"}


class Laya(FakeLayaPlugin):
    LABEL_POLICY = CallerPolicy(allowed_origins=frozenset({PAGE}), subject="Laya")


class Launch(Findings):
    """One bridge process: the findings' doors, its own decision secret, and the state a restart loses."""

    def __init__(self, rack, live: dict[str, dict], secret: str, status: StatusStore, laya: Laya) -> None:
        super().__init__(rack, live)
        self.operator = {"Origin": PAGE, SECRET_HEADER: secret}
        self.status, self.laya, self.runs = status, laya, rack.handler.lead.runs

    def post(self, path: str, body: object = None, **kwargs) -> dict:
        response, text = self.call("POST", path, body, **kwargs)
        assert response.status == 200, (path, text)
        return json.loads(text)

    def press(self, action: str, finding: str, if_rev: int, reason: str) -> tuple[int, dict]:
        return self.act(decide(action, finding, if_rev, reason), self.operator)

    def beside(self, lineage: str) -> tuple[dict | None, dict]:
        """What the page draws for one session: its checklist, and its findings by state."""
        counted = self.counts(f"lineage={lineage}")[1]
        return self.read(f"lineage={lineage}")[1]["progress"], {state: counted[state] for state in NONE_HELD}


@pytest.fixture
def launch(tmp_path, monkeypatch) -> Iterator[Callable[[], Launch]]:
    """Each call stops the bridge that was up and starts the next one on the same files and the same tmux sessions."""
    live = live_rows(tmp_path)
    up = []

    def stop() -> None:
        while up:
            httpd = up.pop()
            httpd.shutdown()
            httpd.server_close()

    def tmux(argv, **_kwargs):
        """The tmux server `/kill-session` talks to: a killed session leaves the listing."""
        if list(argv[:2]) == ["tmux", "kill-session"]:
            live.pop(argv[argv.index("-t") + 1].removeprefix("="))
        return subprocess.CompletedProcess(argv, 0, "", "")

    def start() -> Launch:
        stop()
        start.count += 1
        secret, status, laya = f"launch-{start.count}-".ljust(43, "s"), StatusStore(), Laya()
        monkeypatch.setattr(test_memory_routes, "StatusStore", lambda: status)
        rack, httpd = build_rack(tmp_path, monkeypatch, decision_secret=DecisionSecret(secret), plugins={"laya": laya})
        up.append(httpd)
        monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(live))
        monkeypatch.setattr(main_module.subprocess, "run", tmux)
        return Launch(rack, live, secret, status, laya)

    start.count = 0
    yield start
    stop()


def report_both(bridge: Launch) -> tuple[str, str]:
    """The session's four tasks are done, and it reported two bugs that are none of them."""
    bridge.post("/checklist/sync", {"title": "Ship the import", "items": FOUR}, pane="%1")
    replies = [
        bridge.submit(report(retry_id, description=text), SOURCE)
        for retry_id, text in (("sub-label-01", LABEL_BUG), ("sub-clock-01", CLOCK_BUG))
    ]
    assert [status for status, _ in replies] == [200, 200], replies
    label, clock = (reply["id"] for _, reply in replies)
    return label, clock


def reuse_the_name(bridge: Launch) -> None:
    """A new session under the closed one's name, in the pane id tmux gives next."""
    bridge.live[SOURCE] = {**bridge.live["rs-dev-b"], "pane_id": "%1", "lineage": {"id": NAMESAKE}}


def test_both_bugs_outlive_the_close_two_restarts_and_a_namesake(launch):
    before = launch()
    label, clock = report_both(before)
    before.post(f"/kill-session?session={SOURCE}")  # nobody read them first
    assert SOURCE not in before.live

    bridge = launch()
    reuse_the_name(bridge)
    assert bridge.beside(ORIGINAL) == (DONE, {**NONE_HELD, "open": 2}), "4 of 4 done · 2 findings open"
    assert bridge.beside(NAMESAKE) == (None, NONE_HELD)

    # A page opened before the restart holds that launch's secret, which decides nothing now.
    assert before.operator != bridge.operator
    assert bridge.act(decide("resolve", label, 1), before.operator)[1]["code"] == "not_operator"
    assert bridge.press("resolve", label, 1, "The rename keeps it now")[0] == 200
    assert bridge.press("defer", clock, 1, "After the release")[0] == 200
    assert bridge.press("reopen", clock, 2, "A customer saw it")[0] == 200
    settled = bridge.everything()
    # Another tab still shows the bug as it read it, at rev 2.
    status, refused = bridge.press("resolve", clock, 2, "Looks fine from here")
    assert (status, refused["code"]) == (409, "stale_rev")
    assert (refused["current"]["state"], refused["current"]["rev"]) == ("open", 3)
    assert bridge.everything() == settled, "the stale write left nothing"

    after = launch()
    assert after.everything() == settled
    assert after.beside(ORIGINAL) == (DONE, {**NONE_HELD, "open": 1, "resolved": 1})
    histories = {
        label: [("decided", OPERATOR, "open", "resolved", "The rename keeps it now")],
        clock: [
            ("decided", OPERATOR, "deferred", "open", "A customer saw it"),
            ("decided", OPERATOR, "open", "deferred", "After the release"),
        ],
    }
    for finding, text, state in ((label, LABEL_BUG, "resolved"), (clock, CLOCK_BUG, "open")):
        detail = after.read(f"id={finding}")[1]
        assert (detail["finding"]["description"], detail["finding"]["state"]) == (text, state)
        assert detail["finding"]["source"] == {"lineage": ORIGINAL, "label": SOURCE}
        *decided, first = detail["history"]
        told = [tuple(entry[key] for key in ("kind", "actor", "from", "to", "reason")) for entry in decided]
        assert told == histories[finding] and detail["next_before"] is None
        assert (first["kind"], first["actor"]["lineage"]) == ("captured", ORIGINAL)

    # The namesake's own work and report are its own, under the retry id the first session used.
    assert after.beside(NAMESAKE) == (None, NONE_HELD)
    status, own = after.submit(report("sub-label-01", description=LABEL_BUG), SOURCE)
    assert status == 200 and own["replayed"] is False and own["id"] not in (label, clock)
    assert after.beside(NAMESAKE) == (None, {**NONE_HELD, "open": 1})
    assert after.beside(ORIGINAL) == (DONE, {**NONE_HELD, "open": 1, "resolved": 1})


def test_reading_grading_finishing_merging_and_closing_the_work_decide_nothing(launch, monkeypatch, tmp_path):
    bridge = launch()
    run = bridge.runs.start(
        lead_identity=LINEAGES["rs-dev-c"],
        lead_session="rs-dev-c",
        profile=None,
        title="Ship the import",
        plan_path=None,
        plan_text="# Ship the import",
        run_dir=lambda run_id: tmp_path / "runs" / run_id,
    )["id"]
    bridge.runs.add_step(run, step_id="S1", title="Import", brief="Import the boards")
    bridge.runs.update_step(run, "S1", state="working", worker_session=SOURCE, worker_lineage=ORIGINAL)
    monkeypatch.setattr(bridge.rack.handler.lead, "role_of", {SOURCE: ("worker", run, "S1")}.get)
    label, clock = report_both(bridge)
    stored = bridge.everything()

    def untouched(after: str) -> None:
        assert bridge.everything() == stored, after
        assert bridge.beside(ORIGINAL) == (DONE, {**NONE_HELD, "open": 2}), after

    bridge.post("/hook?event=Stop", {"session_id": "a-conversation"}, pane="%1")
    untouched("the turn finished")

    token = bridge.status.begin_open_work(SOURCE)
    assert bridge.status.set_open_work(SOURCE, token, {"open_work": True, "p": 0.99, "decision_id": decision_id(1)})
    bridge.post("/open-work/read", {"session": SOURCE})
    untouched("the operator read the session")
    page = {"Origin": PAGE}
    assert bridge.post("/open-work/confirm", {"session": SOURCE}, headers=page)["graded"] is True
    assert bridge.laya.grades == [(decision_id(1), True)]
    untouched("the operator graded the session")

    merged = {"url": "https://example.com/pull/12", "number": 12, "head": "a" * 40, "by": "lead"}
    bridge.runs.update_step(run, "S1", merged=merged, event=("merged", merged))
    untouched("the change merged")
    bridge.runs.update_step(run, "S1", state="closed", closed_at=1.0)
    bridge.post(f"/kill-session?session={SOURCE}")
    assert SOURCE not in bridge.live
    untouched("the step and its session closed")

    bridge = launch()
    untouched("the bridge restarted")
    for finding in (label, clock):
        assert bridge.read(f"id={finding}")[1]["finding"]["run"] == {"id": run, "step": "S1"}


def test_an_empty_review_result_moves_no_finding(launch):
    """A review that found nothing says nothing about the bugs already held: no door reads it as "all clear"."""
    bridge = launch()
    label, clock = report_both(bridge)
    assert bridge.press("defer", clock, 1, "After the release")[0] == 200
    stored = bridge.everything()
    for empty in ({}, {"findings": []}, {"submission_id": "audit-1.none", "findings": []}):
        for status, reply in (bridge.submit(empty, SOURCE), bridge.act(empty, bridge.operator)):
            assert (status, reply["code"]) == (400, "invalid"), empty
    assert bridge.everything() == stored
    assert launch().beside(ORIGINAL) == (DONE, {**NONE_HELD, "open": 1, "deferred": 1})
