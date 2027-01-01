"""`/findings` over real HTTP: a pane submits as itself, the operator's page decides with the decision secret and no pane,
and neither door does the other's work.

The store's own rules (one receipt per retry, one winner per rev, the caps) are `test_findings.py`'s. The rack is
`test_memory_routes.py`'s: `live` stands in for the tmux listing, the pane map is a dict, and a session's LEAD run is the
role the test hands `role_of`. Every session, id and text is invented.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import threading
from collections.abc import Iterator
from http.client import HTTPConnection
from itertools import count
from pathlib import Path
from urllib.parse import urlencode

import pytest
from test_findings import LINEAGE_A, LINEAGE_B, MISSING, NOTE, from_before_problems, producer_of
from test_memory_routes import EVIL, LINEAGES, PANE_OF, Rack, bare, build_rack, live_rows, setv  # noqa: F401 — `bare` is a fixture

from tldrack import main as main_module
from tldrack import transcript
from tldrack.decision_secret import SECRET_HEADER, DecisionSecret
from tldrack.features import SHARED_MEMORY
from tldrack.findings import FINDING_BODY_MAX_BYTES, FindingDetailRead, FindingStore, submission_request
from tldrack.fixes.landed import LandedFixes
from tldrack.rack_db import RackDb
from tldrack.session_records import SessionRecordStore

EXCHANGE = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/findings-exchange.json").read_text(encoding="utf-8")
)
PAGE = "http://127.0.0.1:7791"
SECRET = "s" * 43
OPERATOR = {"Origin": PAGE, SECRET_HEADER: SECRET}
ROLES = {"rs-dev-b": ("worker", "R1221-0a0a", "S2"), "rs-dev-c": ("lead", "R1221-0b0b"), "rs-dev-d": ("lead", None)}
CONVERSATION = "11111111-1111-4111-8111-111111111111"
READS = ("/findings", "/findings/counts")


def report(submission_id: str = "sub-label-01", **changes) -> dict:
    said = {"description": "Renaming a board drops its label", "impact": "An empty row", "next_check": "Rename one"}
    return {"submission_id": submission_id, "evidence": [{"text": "Empty after a reload"}], **said, **changes}


def decide(action: str, finding: str, if_rev: int, reason: str = "Because") -> dict:
    return {"action": action, "id": finding, "if_rev": if_rev, "reason": reason}


def claim(finding: str, submission_id: str = "fix-label-01", ref: str = "https://example.com/pull/7") -> dict:
    return {"submission_id": submission_id, "id": finding, "ref": ref}


def repeat(finding: str, if_rev: int, other: str) -> dict:
    return {"action": "link", "id": finding, "if_rev": if_rev, "link": {"kind": "repeat", "finding": other}}


class Findings:
    """The three doors, and the store behind them."""

    def __init__(self, rack: Rack, live: dict[str, dict]) -> None:
        self.rack, self.live, self.call = rack, live, rack.call
        self.store: FindingStore = rack.handler.findings.store

    def ask(self, method: str, path: str, body: object = None, **kwargs) -> tuple[int, dict]:
        response, text = self.call(method, path, body, **kwargs)
        assert response.getheader("Cache-Control") == "no-store", path
        return response.status, json.loads(text)

    def submit(self, body: object, session: str = "rs-dev-a", **kwargs) -> tuple[int, dict]:
        return self.ask("POST", "/findings", body, pane=PANE_OF[session], **kwargs)

    def fix(self, body: object, session: str | None = "rs-dev-a", **kwargs) -> tuple[int, dict]:
        return self.ask("POST", "/findings/fix", body, pane=PANE_OF[session] if session else None, **kwargs)

    def match(self, body: object, session: str | None = "rs-dev-a", **kwargs) -> tuple[int, dict]:
        return self.ask("POST", "/findings/match", body, pane=PANE_OF[session] if session else None, **kwargs)

    def act(self, body: object, headers: dict | None = None, **kwargs) -> tuple[int, dict]:
        return self.ask("POST", "/findings/action", body, headers=OPERATOR if headers is None else headers, **kwargs)

    def read(self, query: str = "", **kwargs) -> tuple[int, dict]:
        return self.ask("GET", f"/findings?{query}", **kwargs)

    def counts(self, query: str = "", **kwargs) -> tuple[int, dict]:
        return self.ask("GET", f"/findings/counts?{query}", **kwargs)

    def made(self, session: str = "rs-dev-a", submission_id: str = "sub-label-01") -> str:
        status, reply = self.submit(report(submission_id), session)
        assert status == 200, reply
        return reply["id"]

    def everything(self) -> list[tuple]:
        """Every stored row: what "nothing was stored" is checked against."""
        with self.store.db.read() as conn:
            tables = [conn.execute(f"SELECT * FROM {name}").fetchall() for name in ("findings", "finding_entries")]
        return [tuple(row) for rows in tables for row in rows]


@pytest.fixture
def build(tmp_path, monkeypatch) -> Iterator:
    servers = []

    def make(**parts) -> Findings:
        rack, httpd = build_rack(tmp_path, monkeypatch, **parts)
        servers.append(httpd)
        live = live_rows(tmp_path)
        monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(live))
        monkeypatch.setattr(rack.handler.lead, "role_of", ROLES.get)
        return Findings(rack, live)

    transcript.configure_transcript_roots([str(tmp_path / ".claude-a")])
    yield make
    transcript.configure_transcript_roots(())
    for httpd in servers:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture
def rack(build) -> Findings:
    return build()


class OnGitHub(LandedFixes):
    """What GitHub says of every fix, and which this rack serves. `asked` is what it was asked."""

    def __init__(self, state: str, served: bool) -> None:
        self.says, self.served, self.asked = state, served, []

    def serves(self, _link: str) -> bool:
        return self.served

    def state(self, link: str) -> str:
        self.asked.append(link)
        return self.says


def on_github(findings: Findings, state: str = "landed", *, served: bool = True) -> OnGitHub:
    findings.rack.handler.findings.landed = said = OnGitHub(state, served)
    return said


def start_turn(findings: Findings, tmp_path: Path, turn: str, *, conversation: str = CONVERSATION, hook: str = CONVERSATION):
    """rs-dev-a's agent is in the turn its transcript entry `turn` opened, as its hooks say."""
    path = tmp_path / ".claude-a" / f"{conversation}.jsonl"
    message = {"role": "user", "content": "rename the board"}
    path.write_text(json.dumps({"type": "user", "uuid": turn, "sessionId": conversation, "message": message}) + "\n")
    payload = {"session_id": hook, "transcript_path": str(path), "tool_name": "Bash", "tool_input": {}}
    findings.call("GET", "/snapshot")  # a session's record starts with its first snapshot pass
    assert findings.call("POST", "/hook?event=PreToolUse", payload, pane="%1")[0].status == 200


# ── the wire's exchange ─────────────────────────────────────────────────────────────────────────────────────────


def without_note_times(reply: dict) -> dict:
    """A reply with a rack note's own `updated_at` set aside: its clock is the memory store's, not this test's."""
    reply = copy.deepcopy(reply)
    reply.pop("error", None)
    current = reply.get("current")
    if isinstance(current, dict) and "value" in current:
        current.pop("updated_at")
    for finding in [reply.get("finding"), current, *reply.get("findings", ())]:
        if isinstance(finding, dict) and finding.get("note"):
            finding["note"].pop("updated_at")
    if "record" in reply:
        reply["record"].pop("updated_at")
    return reply


@pytest.mark.parametrize(
    "steps, as_said",
    [(EXCHANGE["steps"], from_before_problems), (EXCHANGE["problems"]["steps"], dict)],
    ids=["from before problems", "problems"],
)
def test_the_exchange_replays_over_http(build, tmp_path, steps, as_said):
    """schemas/tests/fixtures/findings-exchange.json: every status and every reply. The reviewer's step has no route: it
    is stored inside the bridge, and the operator then reads it like any other. An act as a session is one from its pane,
    with no secret; a fix as the operator is one with the secret, from no pane."""
    findings = build(records=SessionRecordStore(tmp_path / "records.json"))
    store, ids = findings.store, count(1)
    store.new_id = lambda: f"f-{next(ids):012d}"
    start_turn(findings, tmp_path, EXCHANGE["producers"]["rs-dev-a"]["place"]["turn"])
    for step in steps:
        store.clock = lambda at=step["at"]: at
        want, who = step["reply"], step.get("as")
        session = who if who in PANE_OF else None
        if who == "audit-1":
            got = 200, store.capture(submission_request(step["submit"]), producer_of(EXCHANGE["producers"]["audit-1"])).wire()
        elif "submit" in step:
            got = findings.submit(step["submit"], who)
        elif "fix" in step:
            on_github(findings, {None: "landed", "not_landed": "open"}[step.get("unproven")])
            got = findings.fix(step["fix"], session, headers={} if session else OPERATOR)
        elif "act" in step:
            got = findings.act(step["act"], {} if session else None, pane=PANE_OF[session] if session else None)
        elif "memory" in step:
            got = findings.rack.post(step["memory"], who)
        elif "count" in step:
            got = findings.counts(step["count"])
        else:
            got = findings.read(step["read"])
            if "history" in want or "lineage=" in step["read"]:
                want = {**want, "progress": None}  # the route's own: no session here keeps a checklist
        assert got[0] == step["status"], (step["note"], got)
        assert as_said(without_note_times(got[1])) == without_note_times(want), step["note"]
    if steps is EXCHANGE["problems"]["steps"]:
        for each in EXCHANGE["problems"]["matches"]:
            assert findings.match(each["match"], each["as"]) == (each["status"], each["reply"]), each["note"]


INVALID = EXCHANGE["invalid"] + EXCHANGE["problems"]["invalid"]


@pytest.mark.parametrize("case", INVALID, ids=lambda case: case["why"])
def test_what_the_wire_refuses_is_a_400_that_stores_nothing(rack, case):
    if "submit" in case:
        status, reply = rack.submit(case["submit"])
    elif "match" in case:
        status, reply = rack.match(case["match"])
    else:
        status, reply = rack.fix(case["fix"]) if "fix" in case else rack.act(case["act"])
    assert (status, reply["code"]) == (400, "invalid") and rack.everything() == []


# ── who submits ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_submission_is_stamped_with_the_session_of_its_pane(rack):
    for session, run in (
        ("rs-dev-a", None),
        ("rs-dev-b", {"id": "R1221-0a0a", "step": "S2"}),  # a worker
        ("rs-dev-c", {"id": "R1221-0b0b", "step": None}),  # a lead
        ("rs-dev-d", None),  # a lead between runs
    ):
        finding = rack.read(f"id={rack.made(session)}")[1]["finding"]
        assert finding["author"] == {"kind": "agent", "lineage": LINEAGES[session], "name": session}
        assert finding["source"] == {"lineage": LINEAGES[session], "label": session}
        assert (finding["run"], finding["turn"], finding["revision"], finding["state"]) == (run, None, None, "open")


@pytest.mark.parametrize("pane", [None, "", "%99", "not-a-pane", "%5"])
def test_a_submission_with_no_provable_session_is_no_writer(rack, pane):
    """No pane, one that names no live session, and `%5`, whose session has no lineage. The secret does not help."""
    named = {"X-VC-Session": "rs-dev-a", **OPERATOR}
    finding = rack.made()
    before = rack.everything()
    for path, body in (("/findings", report("sub-label-02")), ("/findings/fix", claim(finding))):
        status, reply = rack.ask("POST", path, body, pane=pane, headers=named)
        assert (status, reply["code"]) == (403, "no_writer") and rack.everything() == before


def test_a_fix_claim_is_stamped_with_the_session_of_its_pane_and_decides_nothing(rack):
    finding = rack.made()
    receipt = {"ok": True, "id": finding, "rev": 2, "replayed": False}
    assert rack.fix(claim(finding), "rs-dev-b") == (200, receipt)
    assert rack.fix(claim(finding), "rs-dev-b") == (200, {**receipt, "replayed": True})
    detail = rack.read(f"id={finding}")[1]
    entry = detail["history"][0]
    assert entry["kind"] == "claimed" and entry["actor"] == {"kind": "agent", "lineage": LINEAGE_B, "name": "rs-dev-b"}
    assert (entry["source"]["lineage"], entry["run"]) == (LINEAGE_B, {"id": "R1221-0a0a", "step": "S2"})
    assert (detail["finding"]["state"], detail["finding"]["decided_at"]) == ("open", None)
    assert rack.counts()[1]["problems"] == {"open": 0, "fix_waits": 1, "came_back": 0}


@pytest.mark.parametrize(
    "state, served, resolution, stands",
    [
        ("landed", True, "resolved", "resolved"),
        ("open", True, "not_landed", "open"),
        ("closed", True, "not_landed", "open"),
        ("unknown", True, "unproven", "open"),
        ("landed", False, "not_served", "open"),
    ],
)
def test_a_claim_with_a_proof_resolves_only_what_github_shows_has_landed_here(rack, state, served, resolution, stands):
    finding = rack.made()
    github = on_github(rack, state, served=served)
    said = rack.fix({**claim(finding), "proof": "The label is there"}, "rs-dev-b")
    assert said == (200, {"ok": True, "id": finding, "rev": 2, "replayed": False, "resolution": resolution})
    assert rack.read(f"id={finding}")[1]["finding"]["state"] == stands
    assert github.asked == (["https://example.com/pull/7"] if served else [])


def test_github_is_asked_of_no_claim_that_is_refused_or_has_no_proof(rack):
    finding, github = rack.made(), on_github(rack)
    rack.fix(claim(finding))
    assert rack.fix({**claim("f-000000000000"), "proof": "p"})[1]["code"] == "unknown_finding"
    assert rack.fix({**claim(finding), "proof": "p"}, None)[1]["code"] == "no_writer"
    assert github.asked == [] and rack.read(f"id={finding}")[1]["finding"]["state"] == "open"


def test_the_turn_is_the_one_the_agent_is_in(build, tmp_path):
    findings = build(records=SessionRecordStore(tmp_path / "records.json"))
    start_turn(findings, tmp_path, "turn-a-1")
    assert findings.read(f"id={findings.made()}")[1]["finding"]["turn"] == "turn-a-1"
    findings.call("POST", "/hook?event=Stop", {"session_id": CONVERSATION}, pane="%1")
    after = findings.made(submission_id="sub-label-02")
    assert findings.read(f"id={after}")[1]["finding"]["turn"] is None, "the turn is over: the last one is not this one"


@pytest.mark.parametrize("turn, hook", [("turn-a-1", "22222222-2222-4222-8222-222222222222"), ("not a stamp", CONVERSATION)])
def test_a_turn_the_bridge_cannot_name_is_null_and_blocks_nothing(build, tmp_path, turn, hook):
    """The transcript last read is another conversation's, or its entry has no plain id."""
    findings = build(records=SessionRecordStore(tmp_path / "records.json"))
    start_turn(findings, tmp_path, turn, hook=hook)
    assert findings.read(f"id={findings.made()}")[1]["finding"]["turn"] is None


def test_a_reused_name_is_another_author_and_never_gets_the_first_ones_receipt(rack):
    first = rack.made()
    rack.live["rs-dev-a"]["lineage"] = {"id": "e0e0e0e0-0000-4000-8000-00000000000e"}
    second = rack.made()
    assert first != second
    assert rack.counts(f"lineage={LINEAGE_A}")[1]["open"] == 1
    assert rack.read(f"id={first}")[1]["finding"]["author"]["lineage"] == LINEAGE_A


def test_a_retry_answers_with_the_first_receipt_and_another_body_is_a_conflict(rack):
    status, first = rack.submit(report())
    assert (status, first) == (200, {"ok": True, "id": first["id"], "rev": 1, "replayed": False})
    assert rack.submit(report()) == (200, {**first, "replayed": True})
    status, reply = rack.submit(report(impact="Something else"))
    assert (status, reply["code"], reply["id"]) == (409, "submission_conflict", first["id"])


# ── what is known already ───────────────────────────────────────────────────────────────────────────────────────

SAID = {"description": report()["description"]}


def test_a_match_takes_a_pane_or_none_stores_nothing_and_answers_with_the_problem(rack):
    finding = rack.made()
    before = rack.everything()
    known = {"id": finding, "description": SAID["description"], "state": "open", "fix": None, "strength": "strong"}
    for session in ("rs-dev-a", "rs-dev-b", None):
        assert rack.match(SAID, session) == (200, {"matches": [known]})
    assert rack.match({"description": "Exported pages have no numbers"}) == (200, {"matches": []})
    status, reply = rack.ask("POST", "/findings/match", SAID, pane="%99")
    assert (status, reply["code"]) == (403, "no_writer") and rack.everything() == before


def test_a_match_for_a_submission_is_its_senders(rack):
    """Sent before by this session: its receipt is one more send away. The same id from another session is another report."""
    rack.made()
    asked = {**SAID, "submission_id": "sub-label-01"}
    assert rack.match(asked) == (200, {"matches": []})
    assert len(rack.match(asked, "rs-dev-b")[1]["matches"]) == 1
    for pane in (None, "%5"):  # nobody, and a session with no lineage: it could not submit either
        status, reply = rack.ask("POST", "/findings/match", asked, pane=pane)
        assert (status, reply["code"]) == (403, "no_writer")


def test_a_match_is_refused_while_memory_is_off(rack):
    rack.made()
    rack.rack.switches.save({"set": {SHARED_MEMORY: False}})
    status, reply = rack.match(SAID)
    assert (status, reply["code"]) == (503, "off")


# ── who decides ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_operator_decides_with_no_pane(rack):
    finding = rack.made()
    for if_rev, (action, state) in enumerate(
        (("defer", "deferred"), ("resolve", "resolved"), ("reopen", "open"), ("dismiss", "dismissed")), start=1
    ):
        status, reply = rack.act(decide(action, finding, if_rev, f"reason {if_rev}"))
        assert status == 200 and (reply["finding"]["state"], reply["finding"]["rev"]) == (state, if_rev + 1)
    history = rack.read(f"id={finding}")[1]["history"]
    assert [entry.get("reason") for entry in history] == ["reason 4", "reason 3", "reason 2", "reason 1", None]
    assert all(entry["actor"] == {"kind": "operator"} for entry in history[:-1])


ACTIONS = {
    "promote": {"action": "promote", "scope": "rack", "key": NOTE, "rev": 1},
    "link": {"action": "link", "id": MISSING, "if_rev": 1, "link": {"kind": "fix", "ref": "https://example.com/12"}},
    "group": repeat(MISSING, 1, "f-eeeeeeeeeeee"),
    "ungroup": {"action": "ungroup", "id": MISSING, "if_rev": 1},
    "resolve a problem": {**decide("resolve", MISSING, 1), "group": True, "members": []},
    **{action: decide(action, MISSING, 1) for action in ("defer", "resolve", "dismiss", "reopen")},
}


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": PAGE},
        {SECRET_HEADER: SECRET},
        {"Origin": PAGE, SECRET_HEADER: "t" * 43},
        {"Origin": PAGE, SECRET_HEADER: ""},
    ],
    ids=["nothing", "no secret", "no browser origin", "another launch's secret", "an empty secret"],
)
def test_an_action_without_the_operators_proof_changes_nothing(rack, action, headers):
    rack.rack.post(setv("rack", NOTE, "the list flickers"), "rs-dev-a")
    finding = rack.made()
    before = rack.everything()
    body = {**ACTIONS[action], **({"id": finding} if "id" in ACTIONS[action] else {})}
    for pane in (None, "%1"):  # being the author is no proof either
        status, reply = rack.act(body, headers, pane=pane)
        assert (status, reply["code"]) == (403, "not_operator")
    assert rack.everything() == before


def test_a_secret_from_before_a_restart_is_expired(rack, build):
    """The page keeps the first launch's secret; the next launch, on the same database, has its own."""
    finding = rack.made()
    restarted = build(decision_secret=DecisionSecret("n" * 43))
    status, reply = restarted.act(decide("resolve", finding, 1))
    assert (status, reply["code"]) == (403, "not_operator")
    fetched = {"Origin": PAGE, "Sec-Fetch-Site": "same-origin"}
    secret = json.loads(restarted.call("GET", "/decision-secret", headers=fetched)[1])["secret"]
    status, reply = restarted.act(decide("resolve", finding, 1), {"Origin": PAGE, SECRET_HEADER: secret})
    assert status == 200 and reply["finding"]["state"] == "resolved"


def test_a_decision_at_a_stale_rev_is_a_409_with_the_finding_as_it_stands(rack):
    finding = rack.made()
    assert rack.act(decide("resolve", finding, 1))[0] == 200
    status, reply = rack.act(decide("dismiss", finding, 1))
    assert (status, reply["code"], reply["current"]["state"], reply["current"]["rev"]) == (409, "stale_rev", "resolved", 2)
    assert rack.read(f"id={finding}")[1]["finding"] == reply["current"]


def test_a_memory_write_never_reaches_a_finding(rack):
    """The note a finding was promoted from is rewritten and removed, and a finding's own names are not memory keys."""
    rack.rack.post(setv("rack", NOTE, "the list flickers"), "rs-dev-a")
    promoted = rack.act({"action": "promote", "scope": "rack", "key": NOTE, "rev": 1})[1]["finding"]
    captured = rack.made()
    before = rack.everything()
    assert rack.rack.post(setv("rack", NOTE, "never mind", 1), "rs-dev-b")[0] == 200
    assert rack.rack.post({"op": "rm", "scope": "rack", "key": NOTE, "if_rev": 2}, "rs-dev-b")[0] == 200
    for scope in ("rack", "run", "session"):
        for key in (promoted["id"], captured, f"findings/{captured}", "findings"):
            rack.rack.post(setv(scope, key, {"state": "resolved"}), "rs-dev-b")
            rack.rack.post({"op": "rm", "scope": scope, "key": key, "if_rev": 1}, "rs-dev-b")
    assert rack.everything() == before
    assert rack.read(f"id={promoted['id']}")[1]["finding"] == promoted


# ── reads ───────────────────────────────────────────────────────────────────────────────────────────────────────


def test_an_id_that_is_not_there_is_never_a_404(rack):
    """A 404 is how a page knows a bridge from before the routes."""
    empty = {"finding": None, "history": [], "next_before": None, "progress": None}
    assert rack.read(f"id={MISSING}") == (200, empty)
    for status, reply in (rack.act(decide("resolve", MISSING, 1)), rack.submit(report(repeats=MISSING))):
        assert (status, reply["code"]) == (422, "unknown_finding")


def test_a_read_takes_no_pane_or_a_live_one(rack):
    rack.made()
    for path in READS:
        for pane in (None, "%2", "%5"):
            assert rack.ask("GET", path, pane=pane)[0] == 200, (path, pane)
        status, reply = rack.ask("GET", path, pane="%99")
        assert (status, reply["code"]) == (403, "no_writer") and reply.keys() == {"ok", "code", "error"}


@pytest.mark.parametrize("path", ["/findings?state=closed", "/findings?id=f-1", "/findings/counts?state=open"])
def test_a_read_that_does_not_parse_is_a_400(rack, path):
    status, reply = rack.ask("GET", path)
    assert (status, reply["code"]) == (400, "invalid")


def test_a_folded_count_opens_no_finding(build, tmp_path):
    """Every column SQLite reads to answer `/findings/counts` is seen: no report is."""
    columns: set[tuple[str, str]] = set()

    class Watched(RackDb):
        def _open(self):
            conn = super()._open()

            def allow(action, table, column, *_):
                if action == sqlite3.SQLITE_READ and table in ("findings", "finding_entries", "memory_records"):
                    columns.add((table, column))
                return sqlite3.SQLITE_OK

            conn.set_authorizer(allow)
            return conn

    findings = build(db=Watched(tmp_path / "rack.sqlite"))
    findings.made()
    columns.clear()
    waits = {"open": 1, "fix_waits": 0, "came_back": 0}
    assert findings.counts() == (200, {"open": 1, "deferred": 0, "resolved": 0, "dismissed": 0, "problems": waits})
    assert findings.counts(f"lineage={LINEAGE_B}")[1]["open"] == 0
    assert ("findings", "made") not in columns and {table for table, _ in columns} == {"findings", "finding_entries"}


# ── the source session's progress ───────────────────────────────────────────────────────────────────────────────

FOUR = [{"id": f"item-{n}", "text": f"Part {n}", "state": "done"} for n in range(4)]


def test_a_finding_is_read_beside_the_progress_of_the_session_it_was_seen_in(rack):
    synced = rack.call("POST", "/checklist/sync", {"title": "Ship the import", "items": FOUR}, pane="%1")[0]
    assert synced.status == 200
    mine, others = rack.made(), rack.made("rs-dev-b")
    done = {"done": 4, "total": 4, "current": None, "title": "Ship the import"}
    assert rack.read(f"id={mine}")[1]["progress"] == done, "an open finding takes nothing off the count"
    assert rack.read(f"id={others}")[1]["progress"] is None, "a session with no checklist: unknown, not zero"
    # The name closes and is used again: the finding keeps its own session's count, and the namesake gets neither.
    rack.live["rs-dev-a"]["lineage"] = {"id": "e0e0e0e0-0000-4000-8000-00000000000e"}
    assert rack.read(f"id={mine}")[1]["progress"] == done
    assert rack.read(f"id={rack.made()}")[1]["progress"] is None
    del rack.live["rs-dev-a"]
    assert rack.read(f"id={mine}")[1]["progress"] == done


def test_a_page_of_one_session_says_that_sessions_progress_even_after_it_closed(rack):
    assert rack.call("POST", "/checklist/sync", {"title": "Ship the import", "items": FOUR}, pane="%1")[0].status == 200
    rack.made(), rack.made(submission_id="sub-label-02"), rack.made("rs-dev-b")
    done = {"done": 4, "total": 4, "current": None, "title": "Ship the import"}
    for closed in (False, True):
        if closed:
            del rack.live["rs-dev-a"]
        for more, held in (("", 2), ("&state=open&limit=1", 1), ("&state=resolved", 0)):
            page = rack.read(f"lineage={LINEAGE_A}{more}")[1]
            assert (len(page["findings"]), page["progress"]) == (held, done), (closed, more)
        waits = {"open": 2, "fix_waits": 0, "came_back": 0}
        none = {"deferred": 0, "resolved": 0, "dismissed": 0}
        assert rack.counts(f"lineage={LINEAGE_A}")[1] == {"open": 2, **none, "problems": waits}
    page = rack.read(f"lineage={LINEAGE_B}")[1]
    assert len(page["findings"]) == 1 and page["progress"] is None, "a session with no checklist: unknown, not zero"
    for query in ("", "state=open"):
        page = rack.read(query)[1]
        assert len(page["findings"]) == 3 and page.keys() == {"findings", "next_before"}, "about no one session"


def test_a_checklist_that_cannot_be_read_leaves_the_finding_readable(rack, monkeypatch):
    finding = rack.made()

    def broken():
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(rack.rack.handler.findings, "_summaries", broken)
    status, reply = rack.read(f"id={finding}")
    assert status == 200 and reply["finding"]["id"] == finding and reply["progress"] is None
    status, reply = rack.read(f"lineage={LINEAGE_A}")
    assert status == 200 and [each["id"] for each in reply["findings"]] == [finding] and reply["progress"] is None


# ── the guards ──────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("wrong", [EVIL, {"Host": "rebound.example"}, {"Origin": "http://127.0.0.1:9999"}])
def test_another_site_reaches_no_route(rack, wrong):
    finding = rack.made()
    before = rack.everything()
    for method, path, body in (
        ("GET", "/findings", None),
        ("GET", f"/findings?id={finding}", None),
        ("GET", "/findings/counts", None),
        ("POST", "/findings", report("sub-label-02")),
        ("POST", "/findings/fix", claim(finding)),
        ("POST", "/findings/match", SAID),
        ("POST", "/findings/action", decide("resolve", finding, 1)),
    ):
        status, reply = rack.ask(method, path, body, pane="%1", headers={**OPERATOR, **wrong})
        assert status == 403 and "board" not in json.dumps(reply), (method, path)
    assert rack.everything() == before


def test_only_the_action_routes_preflight_allows_the_secret(rack):
    def allowed(path: str, origin: str) -> tuple[int, str | None]:
        asked = {"Origin": origin, "Access-Control-Request-Method": "POST"}
        response, _ = rack.call("OPTIONS", path, headers=asked)
        return response.status, response.getheader("Access-Control-Allow-Headers")

    assert allowed("/findings/action", PAGE) == (204, f"Content-Type, {SECRET_HEADER}")
    for path in (*READS, "/findings/fix", "/findings/match", "/findings/action/x"):
        assert allowed(path, PAGE) == (204, "Content-Type"), path
    assert allowed("/findings/action", EVIL["Origin"]) == (403, None)


def test_a_body_past_the_cap_or_that_is_no_object_is_refused(rack):
    """Refused by the core before any parser of ours, so with no `code` (the wire allows it)."""
    huge = json.dumps(report()) + " " * FINDING_BODY_MAX_BYTES
    for raw in (huge, "{nope", "[]", '"open"'):
        doors = (("/findings", {"pane": "%1"}), ("/findings/fix", {"pane": "%1"}), ("/findings/action", {"headers": OPERATOR}))
        for path, sent in doors:
            status, reply = rack.ask("POST", path, raw=raw, **sent)
            assert status == 400 and reply["error"], (path, raw[:8])
    assert rack.everything() == []


def every_door(rack: Findings, finding: str = MISSING) -> list[tuple[int, dict]]:
    return [
        rack.submit(report("sub-label-09")),
        rack.fix(claim(finding)),
        rack.act(decide("resolve", finding, 1)),
        rack.read(),
        rack.read(f"id={finding}"),
        rack.counts(),
    ]


def test_off_every_door_says_so_and_what_was_stored_waits(rack):
    finding = rack.made()
    before = rack.everything()
    rack.rack.switches.save({"set": {SHARED_MEMORY: False}})
    for status, reply in every_door(rack, finding):
        assert status == 503 and (reply["code"], reply["feature"]) == ("off", SHARED_MEMORY)
        assert reply.keys() == {"ok", "code", "error", "feature"}
    assert rack.everything() == before
    rack.rack.switches.save({"set": {SHARED_MEMORY: True}})
    assert rack.read(f"id={finding}")[1]["finding"]["state"] == "open"


def test_off_is_the_default(build):
    assert {reply["code"] for _, reply in every_door(build(on=False))} == {"off"}


def test_a_bridge_with_no_rack_database_answers_503(bare):
    assert bare.handler.findings is None
    for method, path in (
        ("GET", "/findings"),
        ("GET", "/findings/counts"),
        ("POST", "/findings"),
        ("POST", "/findings/fix"),
        ("POST", "/findings/action"),
    ):
        response, text = bare.call(method, path, {} if method == "POST" else None)
        assert response.status == 503 and "code" not in json.loads(text), (method, path)


def test_a_full_store_refuses_the_agent_and_still_takes_the_decision(rack, monkeypatch):
    finding = rack.made()
    monkeypatch.setattr("tldrack.findings.FINDING_STORE_MAX", 1)
    status, reply = rack.submit(report("sub-label-02"))
    assert (status, reply["code"]) == (507, "full") and len(rack.everything()) == 2
    monkeypatch.setattr("tldrack.findings.FINDING_CLAIMS_MAX", 0)
    assert rack.fix(claim(finding))[1]["code"] == "full"
    assert rack.act(decide("resolve", finding, 1))[0] == 200


# ── a finding's text stays on its routes ────────────────────────────────────────────────────────────────────────


def listen(port: int, heard: list[bytes], ready: threading.Event, until: bytes) -> None:
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", "/events")
    response = conn.getresponse()
    while until not in b"".join(heard):
        heard.append(response.readline())
        ready.set()
    conn.close()


def test_a_sentinel_is_served_by_the_findings_routes_and_by_nothing_else(rack, capsys):
    canary = "canary-5d1e0b"
    heard: list[bytes] = []
    ready = threading.Event()
    listener = threading.Thread(target=listen, args=(rack.rack.port, heard, ready, b"the-end-of-it"), daemon=True)
    listener.start()
    assert ready.wait(5)

    said = {name: f"{canary} {name}" for name in ("description", "impact", "next_check")}
    finding = rack.submit(report(**said, evidence=[{"text": f"{canary} seen", "link": f"https://example.com/{canary}"}]))[1]["id"]
    rack.submit(report("sub-label-02", **said, repeats=finding), "rs-dev-b")
    other = rack.submit(report("sub-label-04", **said))[1]["id"]
    ref = f"https://example.com/{canary}/7"
    assert rack.fix(claim(other, ref=ref), "rs-dev-b")[0] == rack.act(repeat(other, 2, finding))[0] == 200
    refused = [
        rack.fix(claim(other, ref=f"{ref}1"), "rs-dev-b"),  # a conflict, and one that does not parse
        rack.fix({**claim(other, "fix-label-02"), "note": canary}),
        rack.act({**decide("resolve", finding, 2, canary), "group": True, "members": [{"id": canary, "if_rev": 1}]}),
        rack.act({**decide("reopen", finding, 2, canary), "group": True, "members": [{"id": other, "if_rev": 3}]}),
        rack.submit(report(impact=canary)),  # a conflict
        rack.submit(report("sub-label-03", description=canary, author=canary)),
        rack.act({**decide("resolve", finding, 2, canary), "state": canary}),
        rack.act({"action": canary}),
        rack.read(urlencode({"state": canary})),
        rack.counts(urlencode({canary: "1"})),
    ]
    assert all(status >= 400 and canary not in json.dumps(reply) for status, reply in refused)
    both = {"group": True, "members": [{"id": other, "if_rev": 3}]}
    assert rack.act({**decide("defer", finding, 2, f"{canary} reason"), **both})[0] == 200
    assert ref in json.dumps(rack.read(f"id={other}")[1])
    detail = json.dumps(rack.read(f"id={finding}")[1])
    assert all(f"{canary} {part}" in detail for part in ("description", "impact", "next_check", "seen", "reason"))
    assert canary not in json.dumps(rack.counts()[1])

    for event, more in (
        ("SessionStart", {"source": "startup"}),
        ("UserPromptSubmit", {"prompt": "what is open?"}),
        ("PreToolUse", {"tool_name": "Bash", "tool_input": {}}),
        ("Stop", {}),
    ):
        for pane in ("%1", "%2", "%3"):  # the author, a worker, a lead
            response, text = rack.call("POST", f"/hook?event={event}", {"session_id": CONVERSATION, **more}, pane=pane)
            assert response.status == 200 and canary.encode() not in text and finding.encode() not in text, (event, pane)
    for path in ("/snapshot", "/activity", "/features", "/lead/state", "/inbox", "/memory?scope=rack"):
        text = rack.call("GET", path)[1]
        assert canary.encode() not in text and finding.encode() not in text, path

    rack.live["the-end-of-it"] = {**rack.live["rs-dev-a"], "pane_id": "%9", "lineage": {"id": LINEAGE_B}}
    rack.call("POST", "/hook?event=UserPromptSubmit", {"session_id": CONVERSATION}, pane="%4")
    listener.join(5)
    streamed = b"".join(heard)
    assert b"the-end-of-it" in streamed and canary.encode() not in streamed and finding.encode() not in streamed
    printed = capsys.readouterr()
    assert canary not in printed.out + printed.err


def test_an_audit_is_stored_inside_the_bridge_and_no_request_can_be_one(rack):
    audit = producer_of(EXCHANGE["producers"]["audit-1"])
    stored = rack.store.capture(submission_request(report("audit-1.concern-1")), audit)
    assert rack.read(f"id={stored.id}")[1]["finding"]["author"]["kind"] == "reviewer"
    before = rack.everything()
    observer = EXCHANGE["producers"]["audit-1"]["observer"]
    for claim in ({"observer": observer}, {"author": observer}, {"audit_id": "audit-1"}, {"kind": "reviewer"}):
        assert rack.submit(report("sub-label-05", **claim))[0] == 400
    assert rack.everything() == before
    # The same retry id from a pane is that session's own, never the audit's receipt.
    status, reply = rack.submit(report("audit-1.concern-1"))
    assert status == 200 and reply["id"] != stored.id and reply["replayed"] is False
    found = rack.store.detail(FindingDetailRead(reply["id"])).finding
    assert found is not None and found.made["author"]["kind"] == "agent"
