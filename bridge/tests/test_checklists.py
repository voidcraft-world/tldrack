"""A session's own checklist: the Markdown parse, the store's merge, who may tick, the routes over real HTTP,
the row's `plan` chip, and `tldrack plan sync TODO.md` end to end.

No tmux runs: `live` stands in for the tmux listing and each pane maps to a session, so a session has the
lineage (and the parent) a test gives it. Every name, id and item is invented.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from click.testing import CliRunner

from tldrack import checklists, mission_cli, plan_cli, plan_page, rack_db
from tldrack import main as main_module
from tldrack.checklists import MAX_CHECKLISTS, ChecklistError, ChecklistStore
from tldrack.icons import SessionIconStore
from tldrack.lead.service import LeadService
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.plans import PlanStore
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.rack_db import RackDb
from tldrack.snapshot import PaneSessionCache

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/checklist-vectors.json").read_text(encoding="utf-8")
)
PLAN_VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/plan-vectors.json").read_text(encoding="utf-8")
)
OWNER = "11111111-1111-4111-8111-111111111111"
CHILD = "22222222-2222-4222-8222-222222222222"
GRANDCHILD = "33333333-3333-4333-8333-333333333333"
STRANGER = "44444444-4444-4444-8444-444444444444"

FIVE = """# Ship the import

Some prose first: [ ] is not an item here.

- [x] Read the old format
- [X] Write the parser
* [ ] Cover the edge cases
- [ ] Wire the CLI
1. [ ] Tell the operator

```
- [ ] an example inside a fence, not an item
```
"""


class Clock:
    def __init__(self) -> None:
        self.now = 1_764_300_000.0

    def __call__(self) -> float:
        self.now += 1
        return self.now


def parsed(text: str = FIVE) -> dict:
    return checklists.parse_markdown(text, "TODO")


def store_at(tmp_path: Path) -> ChecklistStore:
    return ChecklistStore(RackDb(tmp_path / "rack.sqlite"), clock=Clock())


# ── the Markdown (the CLI's side) ──────────────────────────────────────────


def test_five_items_two_checked_and_a_fenced_example_skipped():
    body = parsed()
    assert body["title"] == "Ship the import"
    assert [item["state"] for item in body["items"]] == ["done", "done", "todo", "todo", "todo"]
    assert [item["text"] for item in body["items"]][2] == "Cover the edge cases"
    assert not checklists.validate_sync(body)


def test_ids_are_stable_across_order_ticks_and_spacing_and_repeats_are_told_apart():
    first = {item["text"]: item["id"] for item in parsed()["items"]}
    moved = parsed(FIVE.replace("- [ ] Wire the CLI", "- [~]   wire the   CLI").replace("- [x] Read", "- [ ] Read"))
    assert {item["id"] for item in moved["items"]} == set(first.values())
    twice = parsed("- [ ] Same\n- [x] Same\n")["items"]
    assert twice[1]["id"] == f"{twice[0]['id']}-2"


def test_working_marks_and_the_fallback_title():
    body = checklists.parse_markdown("- [~] one\n- [/] two\n- [-] not a state we read\n", "notes")
    assert body["title"] == "notes" and [item["state"] for item in body["items"]] == ["working", "working"]


def test_a_file_with_no_items_is_refused():
    with pytest.raises(ChecklistError, match="no checklist items"):
        checklists.parse_markdown("# Just a heading\n\nprose\n", "x")


@pytest.mark.parametrize("case", VECTORS["valid"], ids=lambda case: case["name"])
def test_the_shared_vectors_that_pass(case):
    assert checklists.validate_sync(case["body"]) == []


@pytest.mark.parametrize("case", VECTORS["invalid"], ids=lambda case: case["name"])
def test_the_shared_vectors_that_fail(case):
    assert checklists.validate_sync(case["body"])


# ── the store ───────────────────────────────────────────────────────────────


def test_a_sync_reads_two_of_five_and_survives_a_restart(tmp_path):
    store = store_at(tmp_path)
    view = store.sync(OWNER, "rs-dev-a", parsed())
    assert view["progress"] == {"done": 2, "total": 5, "current": "Cover the edge cases", "title": "Ship the import"}
    again = store_at(tmp_path)
    assert again.summaries() == {OWNER: view["progress"]} and again.get(OWNER)["items"] == view["items"]


def test_a_resync_keeps_an_unchanged_working_item_and_a_tick_the_file_never_heard_of(tmp_path):
    store = store_at(tmp_path)
    store.sync(OWNER, "rs-dev-a", parsed())
    store.tick(OWNER, "3", "working", OWNER)
    store.tick(OWNER, parsed()["items"][3]["id"], "done", CHILD)
    view = store.sync(OWNER, "rs-dev-a", parsed())
    states = [item["state"] for item in view["items"]]
    assert states == ["done", "done", "working", "done", "todo"]
    assert view["progress"]["current"] == "Cover the edge cases" and view["items"][3]["updated_by"] == CHILD


def test_a_file_that_changed_wins_and_an_item_gone_from_it_goes(tmp_path):
    store = store_at(tmp_path)
    store.sync(OWNER, "rs-dev-a", parsed())
    store.tick(OWNER, "3", "working", OWNER)
    edited = FIVE.replace("* [ ] Cover the edge cases", "* [x] Cover the edge cases").replace("1. [ ] Tell the operator\n", "")
    view = store.sync(OWNER, "rs-dev-a", parsed(edited))
    assert [item["state"] for item in view["items"]] == ["done", "done", "done", "todo"]
    assert store.summaries()[OWNER]["total"] == 4


def test_a_tick_names_an_item_that_is_there(tmp_path):
    store = store_at(tmp_path)
    with pytest.raises(ChecklistError, match="no checklist to tick"):
        store.tick(OWNER, "1", "done", OWNER)
    store.sync(OWNER, "rs-dev-a", parsed())
    for item, state, why in (("9", "done", "no item 9"), ("c0", "done", "no item c0"), ("1", "doing", "state must be")):
        with pytest.raises(ChecklistError, match=why):
            store.tick(OWNER, item, state, OWNER)
    assert store.summaries()[OWNER]["done"] == 2


def test_a_session_with_no_lineage_owns_nothing(tmp_path):
    store = store_at(tmp_path)
    for owner in (None, "rs-dev-a", ""):
        with pytest.raises(ChecklistError, match="no lineage stamp"):
            store.sync(owner, "rs-dev-a", parsed())
    assert store.summaries() == {}


def test_the_table_is_capped_and_drops_the_least_recently_changed(tmp_path, monkeypatch):
    monkeypatch.setattr(checklists, "MAX_CHECKLISTS", 3)
    store = store_at(tmp_path)
    owners = [f"{n:08x}-0000-4000-8000-000000000000" for n in range(5)]
    for owner in owners:
        store.sync(owner, None, parsed())
    assert set(store.summaries()) == set(owners[2:]) and store.get(owners[0]) is None
    assert set(store_at(tmp_path).summaries()) == set(owners[2:]) and MAX_CHECKLISTS > 3


def test_a_v16_file_climbs_to_v17_in_place_and_keeps_what_it_held(tmp_path):
    """The checklist rung under `migrate`'s one-transaction climb, statement by statement (rack_db.py)."""
    path = tmp_path / "rack.sqlite"
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("BEGIN IMMEDIATE")
    for rung in rack_db.MIGRATIONS[:16]:
        for statement in rack_db._statements(rung):
            conn.execute(statement)
    conn.execute("PRAGMA user_version = 16")
    conn.execute("INSERT INTO memory_scopes (kind, scope_id, last_rev) VALUES ('rack', 'r', 1)")
    conn.execute("COMMIT")
    conn.close()
    assert rack_db.SCHEMA_VERSION >= 17
    store = ChecklistStore(RackDb(path), clock=Clock())
    assert store.sync(OWNER, "rs-dev-a", parsed())["progress"]["done"] == 2
    with RackDb(path).read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
        assert conn.execute("SELECT last_rev FROM memory_scopes WHERE scope_id = 'r'").fetchone()[0] == 1
    assert len(list(rack_db._statements(rack_db.MIGRATIONS[16]))) == 3


# ── who may tick ────────────────────────────────────────────────────────────

PARENTS = {OWNER: None, CHILD: OWNER, GRANDCHILD: CHILD, STRANGER: None}


def test_the_owner_and_its_descendants_may_and_no_one_else():
    assert checklists.authorized(OWNER, OWNER, PARENTS)
    assert checklists.authorized(CHILD, OWNER, PARENTS) and checklists.authorized(GRANDCHILD, OWNER, PARENTS)
    assert not checklists.authorized(STRANGER, OWNER, PARENTS) and not checklists.authorized(OWNER, CHILD, PARENTS)
    assert not checklists.authorized(None, OWNER, PARENTS)
    assert checklists.ancestors(OWNER, {OWNER: CHILD, CHILD: OWNER}) == [CHILD]  # a cycle ends


def test_a_verb_with_no_owner_named_means_the_nearest_checklist_up_the_chain():
    def has(lineage):
        return lineage == OWNER

    assert checklists.owner_for(GRANDCHILD, PARENTS, has) == OWNER
    assert checklists.owner_for(STRANGER, PARENTS, has) is None


# ── the routes and the row ──────────────────────────────────────────────────

PANES = {"%1": "rs-dev-a", "%2": "rs-dev-b", "%3": "stranger", "%4": "plain", "%5": "a-lead"}


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    """A real handler on a real port: an owner, its child, a stranger, an unstamped session and a lead."""

    def row(lineage: dict | None) -> dict:
        out = {"title": None, "attached": False, "cwd": str(tmp_path), "profile": None}
        return {**out, "lineage": lineage} if lineage else out

    live = {
        "rs-dev-a": row({"id": OWNER}),
        "rs-dev-b": row({"id": CHILD, "parent_id": OWNER, "parent_name": "rs-dev-a"}),
        "stranger": row({"id": STRANGER}),
        "plain": row(None),
        "a-lead": row({"id": GRANDCHILD}),
    }
    # Nothing here reads this Mac's real tmux: an unstubbed `list-clients` ran on every /snapshot, against the
    # operator's server and with no timeout, and a busy rack failed the snapshot polls below.
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(live))
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    (tmp_path / ".claude-a").mkdir()
    registry = ProfileRegistry(
        [Profile("claude-a", "A", "claude", str(tmp_path / ".claude-a"), True)],
        "claude-a",
        home=tmp_path,
        source="file",
        which=lambda name: f"/usr/bin/{name}",
    )
    handler = build_status_handler(
        profiles=registry,
        rack_db=RackDb(tmp_path / "rack.sqlite"),
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        pane_sessions=PaneSessionCache(read=lambda: dict(PANES)),
        plans=PlanStore(tmp_path / "plans"),
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    bridge_port = httpd.server_address[1]
    bridge_port_and_lead[bridge_port] = handler.lead
    yield bridge_port
    httpd.shutdown()
    httpd.server_close()


#: Each fixture bridge's own LeadService (`StatusHandler.lead`), by port, for the test that runs a real LEAD.
bridge_port_and_lead: dict[int, LeadService] = {}


def call(port, path, body=None, pane=None, origin=None):
    headers = {"Content-Type": "application/json"}
    if pane:
        headers["X-VC-Pane"] = pane
    if origin:
        headers["Origin"] = origin
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(
        "POST" if body is not None else "GET", path, body=json.dumps(body) if body is not None else None, headers=headers
    )
    response = conn.getresponse()
    answer = json.loads(response.read())
    conn.close()
    return response.status, answer


def rows(port) -> dict:
    return {row["session"]: row for row in call(port, "/snapshot")[1]["sessions"]}


def test_a_plain_session_reads_two_of_five_after_its_sync(bridge):
    status, answer = call(bridge, "/checklist/sync", parsed(), pane="%1")
    assert status == 200 and answer["checklist"]["session"] == "rs-dev-a"
    snapshot = rows(bridge)
    assert snapshot["rs-dev-a"]["plan"] == {"done": 2, "total": 5, "current": "Cover the edge cases", "title": "Ship the import"}
    assert "plan" not in snapshot["rs-dev-b"] and "plan" not in snapshot["stranger"]


def test_a_child_ticks_its_parents_list_and_a_stranger_is_refused(bridge):
    call(bridge, "/checklist/sync", parsed(), pane="%1")
    status, answer = call(bridge, "/checklist/tick", {"item": "3"}, pane="%2")
    assert (
        status == 200 and answer["checklist"]["progress"]["done"] == 3 and answer["checklist"]["items"][2]["updated_by"] == CHILD
    )
    status, answer = call(bridge, "/checklist/tick", {"item": "4", "of": "rs-dev-a"}, pane="%3")
    assert status == 403 and "another session's" in answer["error"]
    status, answer = call(bridge, "/checklist/tick", {"item": "4"}, pane="%3")
    assert status == 404 and "no checklist here or above" in answer["error"]
    assert rows(bridge)["rs-dev-a"]["plan"]["done"] == 3


def test_a_name_in_the_body_is_never_who_asks(bridge):
    call(bridge, "/checklist/sync", parsed(), pane="%1")
    for body in ({"item": "4", "session": "rs-dev-a"}, {"item": "4", "session": "rs-dev-b", "of": "rs-dev-a"}):
        status, answer = call(bridge, "/checklist/tick", body)
        assert status == 409 and "cannot tell which session asks" in answer["error"]
    status, _ = call(bridge, "/checklist/sync", parsed(), pane="%4")
    assert status == 409
    assert call(bridge, "/checklist/tick", {"item": "4"}, pane="%1", origin="https://evil.example")[0] == 403
    assert rows(bridge)["rs-dev-a"]["plan"]["done"] == 2


def test_a_resync_over_http_keeps_the_working_item(bridge):
    call(bridge, "/checklist/sync", parsed(), pane="%1")
    call(bridge, "/checklist/tick", {"item": "4", "state": "working"}, pane="%1")
    status, answer = call(bridge, "/checklist/sync", parsed(), pane="%1")
    assert status == 200 and answer["checklist"]["progress"]["current"] == "Wire the CLI"
    assert rows(bridge)["rs-dev-a"]["plan"]["current"] == "Wire the CLI"


def test_a_bad_sync_is_a_400_and_mine_lists_the_ids(bridge):
    status, answer = call(bridge, "/checklist/sync", {"title": "t", "items": []}, pane="%1")
    assert status == 400 and "not a checklist" in answer["error"]
    call(bridge, "/checklist/sync", parsed(), pane="%1")
    status, answer = call(bridge, "/checklist/mine", {}, pane="%2")
    assert status == 200 and [item["id"] for item in answer["checklist"]["items"]] == [item["id"] for item in parsed()["items"]]


def test_an_active_lead_progress_wins_over_its_own_checklist(bridge, tmp_path):
    """A real run in the handler's own rack.sqlite, folded by its own LeadService (`plan_progress`, step 1.2.1)."""
    status, _ = call(bridge, "/checklist/sync", parsed(), pane="%5")
    assert status == 200 and rows(bridge)["a-lead"]["plan"]["title"] == "Ship the import", "no run yet: its checklist"
    lead = bridge_port_and_lead[bridge]
    lead.runs.note_lead(GRANDCHILD, "a-lead", None)
    run = lead.runs.start(
        lead_identity=GRANDCHILD,
        lead_session="a-lead",
        profile=None,
        title="A planned feature",
        plan_path=None,
        plan_text="S1 to S4, one change each",
        run_dir=lambda run_id: tmp_path / "runs" / run_id,
    )
    for number in range(1, 5):
        lead.runs.add_step(run["id"], step_id=f"S{number}", title=f"step S{number}", brief="do it")
    lead.runs.update_step(run["id"], "S1", state="closed")
    lead.tick()
    assert rows(bridge)["a-lead"]["plan"] == {"done": 1, "total": 4, "current": "step S2", "title": "A planned feature"}
    assert rows(bridge)["rs-dev-a"].get("plan") is None, "nobody else's row moved"


def test_a_bridge_with_no_rack_db_answers_503(tmp_path):
    handler = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        assert call(httpd.server_address[1], "/checklist/sync", parsed(), pane="%1")[0] == 503
    finally:
        httpd.shutdown()
        httpd.server_close()


# ── the CLI against the handler ─────────────────────────────────────────────


def test_sync_a_markdown_file_tick_it_and_keep_html_sync(bridge, tmp_path, monkeypatch):
    monkeypatch.setenv("TLDRACK_STATUS_PORT", str(bridge))
    monkeypatch.setattr(mission_cli, "own_session", lambda: "rs-dev-a")
    monkeypatch.setattr(plan_cli, "own_session", lambda: "rs-dev-a")
    todo = tmp_path / "TODO.md"
    todo.write_text(FIVE, encoding="utf-8")

    def run(*args: str, pane: str = "%1"):
        monkeypatch.setenv("TMUX_PANE", pane)
        return CliRunner().invoke(plan_cli.plan, list(args), catch_exceptions=False)

    result = run("sync", str(todo))
    assert result.exit_code == 0 and "this session's row reads 2/5" in result.output and "[~]" not in result.output
    assert todo.read_text(encoding="utf-8") == FIVE  # the file is never written
    result = run("tick", "3", "--working", pane="%2")
    assert result.exit_code == 0 and "working" in result.output and "2/5 done" in result.output
    assert "[~]" in run("checklist", pane="%2").output
    assert run("sync", str(todo)).exit_code == 0 and rows(bridge)["rs-dev-a"]["plan"]["current"] == "Cover the edge cases"
    refused = CliRunner().invoke(plan_cli.plan, ["tick", "1", "--of", "rs-dev-a"], env={"TMUX_PANE": "%3"})
    assert refused.exit_code == 1 and "another session's" in refused.output

    plan = tmp_path / "plan.html"
    plan.write_text(plan_page.new_page(PLAN_VECTORS["base"]), encoding="utf-8")
    assert run("sync", str(plan)).output.startswith(f"synced {plan}")
    assert run("sync", "--plan", str(plan)).exit_code == 0
