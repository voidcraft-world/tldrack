"""A playbook that a session proposes (`tldrack playbook guide | check | show | propose`, `POST /playbook/draft`): it waits apart
from the playbooks, no route runs it, only the operator's ACCEPT makes it one, and what is wrong with it is said by its place.

The bridge is `test_playbook_routes.py`'s, with its stand-in tmux: nothing is started here, and the tests say so. The wire's
own draft scenario is replayed by `test_playbook_store.py` and `test_playbook_routes.py`.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pytest
from click.testing import CliRunner

from tldrack import playbook_cli
from tldrack.mission_cli import BridgeRefused, BridgeUnreachable
from tldrack.playbook_cli import playbook
from tldrack.playbooks import wire
from tldrack.playbooks.guide import EXAMPLE, GUIDE
from tldrack.playbooks.step_routes import NO_STORE, OFF
from tldrack.playbooks.store import PlaybookStore

from test_memory_routes import EVIL, LINEAGES, PANE_OF
from test_playbook_routes import MARK, PAGE, Bridge, bridge
from test_playbook_store import agent, body_of, rack, refusal, saved, you

__all__ = ["bridge", "rack"]  # the fixtures

A = "rs-dev-a"
AUTHOR = {"lineage": LINEAGES[A], "name": A}
TIDY = {"format": wire.PLAYBOOK_FORMAT, "title": f"{MARK} tidy"}


def written(directory: str, **more) -> dict:
    """A playbook as an agent writes it: nothing but what it has to say, and no positions."""
    first = {"id": "sort", "kind": "agent", "title": "Sort", "directory": directory, "instruction": f"{MARK}: sort it."}
    return {**TIDY, "steps": [first, {"id": "look", "kind": "you", "title": "Look", "after": ["sort"]}], **more}


def sends(bridge: Bridge, body: object, session: str | None = A, **more) -> tuple[int, dict]:
    return bridge.ask("POST", wire.PLAYBOOK_DRAFT_ROUTE, body, pane=PANE_OF.get(session or ""), **more)


def proposed(bridge: Bridge, body: dict, **change) -> str:
    status, reply = sends(bridge, {"if_rev": 0, **change, "body": body})
    assert status == 200, reply
    return reply["draft"]


def says(bridge: Bridge, *args: str, session: str | None = A, stdin: str | None = None):
    env = {"TLDRACK_STATUS_PORT": str(bridge.rack.port), "TMUX_PANE": PANE_OF[session] if session else None}
    return CliRunner().invoke(playbook, list(args), env=env, input=stdin)


def in_file(root: Path, value: object) -> str:
    path = root / "proposed.json"
    path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
    return str(path)


@pytest.fixture
def tide(bridge) -> str:
    """The one saved launch directory."""
    made = bridge.directory("tide")
    bridge.saves(made)
    return made


# ── Two commands, and the operator's press ────────────────────────────────────────────────────────────────────────


def test_an_agent_proposes_with_two_commands_and_only_accept_makes_it_a_playbook(bridge, tide, tmp_path):
    file = in_file(tmp_path, written(tide))
    checked = says(bridge, "check", file)
    assert (checked.exit_code, checked.stderr) == (0, "") and "no problems" in checked.stdout
    assert bridge.read()[1]["drafts"] == [] and bridge.told == []  # it sent nothing
    sent = says(bridge, "propose", file)
    assert sent.exit_code == 0 and "waits for the operator" in sent.stdout and MARK not in sent.output
    listed = bridge.read()[1]
    (row,) = listed["drafts"]
    assert row["id"] in sent.stdout and (row["by"], row["playbook"], row["rev"]) == (AUTHOR, None, 0)
    assert listed["playbooks"] == [] and bridge.told == [True]  # the open pages look again
    draft = bridge.read(f"draft={row['id']}")[1]["draft"]
    assert [step["position"] for step in draft["body"]["steps"]] == [{"x": 0, "y": 0}, {"x": wire.PLAYBOOK_COLUMN, "y": 0}]
    status, reply = bridge.act(action="accept", draft=row["id"], if_rev=0)
    assert status == 200 and reply["playbook"]["body"] == draft["body"]
    after = bridge.read()[1]
    assert after["drafts"] == [] and [one["id"] for one in after["playbooks"]] == [reply["playbook"]["id"]]
    assert [one["by"] for one in bridge.read(f"id={reply['playbook']['id']}")[1]["versions"]] == ["draft"]
    assert after["runs"] == [] and bridge.tmux.spawned == []  # accepted, and still nobody pressed RUN


def test_a_change_goes_from_show_to_a_new_version_marked_as_a_drafts(bridge, tide, tmp_path):
    playbook_id = bridge.saved(agent("sort", tide))
    assert says(bridge, "show").stdout == f"{playbook_id}  {MARK} tidy\n"
    shown = says(bridge, "show", playbook_id)
    change = json.loads(shown.stdout)
    assert shown.stderr == "" and change == {
        "id": playbook_id,
        "if_rev": 1,
        "body": bridge.read(f"id={playbook_id}")[1]["playbook"]["body"],
    }
    change["body"]["steps"].append({"id": "look", "kind": "you", "title": "Look", "after": ["sort"]})
    assert says(bridge, "propose", in_file(tmp_path, change)).exit_code == 0
    (row,) = bridge.read()[1]["drafts"]
    assert (row["playbook"], row["rev"]) == (playbook_id, 1)
    assert bridge.read(f"id={playbook_id}")[1]["playbook"]["rev"] == 1  # the draft changed nothing
    assert bridge.act(action="accept", draft=row["id"], if_rev=1)[0] == 200
    detail = bridge.read(f"id={playbook_id}")[1]
    assert [(one["rev"], one["by"]) for one in detail["versions"]] == [(2, "draft"), (1, "operator")]
    assert [step["id"] for step in detail["playbook"]["body"]["steps"]] == ["sort", "look"]


def test_a_draft_made_over_takes_the_place_of_the_one_it_names(bridge, tide, tmp_path):
    first = proposed(bridge, written(tide))
    file = in_file(tmp_path, {**written(tide), "title": "Tidy, made over"})
    sent = says(bridge, "propose", file, "--replaces", first)
    (row,) = bridge.read()[1]["drafts"]
    assert sent.exit_code == 0 and row["id"] != first and f"--replaces {row['id']}" in sent.stdout
    # An answer that was lost: the same command again is the draft that is there.
    assert row["id"] in says(bridge, "propose", file, "--replaces", first).stdout
    gone = says(bridge, "propose", in_file(tmp_path, written(tide)), "--replaces", first)
    assert gone.exit_code == 1 and "propose without --replaces" in gone.stderr
    assert says(bridge, "propose", file, "--replaces", "P-0000dead").exit_code == 2
    assert [one["id"] for one in bridge.read()[1]["drafts"]] == [row["id"]]


def test_show_run_says_how_each_step_of_the_open_run_stands(bridge, tide):
    playbook_id = bridge.saved(you("look"), agent("sort", tide, after=["look"]))
    none = says(bridge, "show", playbook_id, "--run")
    assert (none.exit_code, none.stdout) == (0, "") and "no run of it is open" in none.stderr
    run = bridge.act(action="run", id=playbook_id, if_rev=1)[1]["run"]
    said = says(bridge, "show", playbook_id, "--run")
    told = json.loads(said.stdout)
    assert (told["run"], told["of_rev"], told["added"]) == (run["id"], 1, [])
    assert [(one["id"], one["state"], one["after"]) for one in told["steps"]] == [
        ("look", "ready", []),
        ("sort", "waiting", ["look"]),
    ]
    assert "session" not in said.stdout and "lineage" not in said.stdout
    assert says(bridge, "show", "--run").exit_code == 2


def test_show_run_prints_what_a_draft_needs_to_build_on_a_step_that_joined(bridge, tide):
    playbook_id = bridge.saved(you("look"))
    run = bridge.act(action="run", id=playbook_id, if_rev=1)[1]["run"]
    first = body_of(you("look"), agent("sort", tide, after=["look"]))
    draft = proposed(bridge, first, id=playbook_id, if_rev=1)
    joined = bridge.act(action="join", draft=draft, run=run["id"], if_rev=run["rev"], waits=[], save=False)[1]["run"]
    told = json.loads(says(bridge, "show", playbook_id, "--run").stdout)
    shown = {one["id"]: one for one in told["steps"]}
    assert told["added"] == ["sort"] and "directory" not in shown["look"]
    # The step as it is printed, and one after it: that one alone joins.
    again = {**agent("sort", shown["sort"]["directory"], after=["look"]), "instruction": shown["sort"]["instruction"]}
    draft = proposed(bridge, body_of(you("look"), again, you("last", "sort")), id=playbook_id, if_rev=1)
    run = bridge.act(action="join", draft=draft, run=run["id"], if_rev=joined["rev"], waits=[], save=False)[1]["run"]
    assert [(step["id"], step["after"]) for step in run["body"]["steps"]] == [
        ("look", []),
        ("sort", ["look"]),
        ("last", ["sort"]),
    ]


# ── Nothing runs a draft ──────────────────────────────────────────────────────────────────────────────────────────


def test_no_route_runs_a_draft(bridge, tide):
    draft = proposed(bridge, written(tide))
    before = bridge.rows()
    presses = [
        {"action": name, field: draft, "if_rev": rev, **more}
        for name, field, more in (
            ("run", "id", {}),
            ("archive", "id", {}),
            ("undo", "id", {"to": 1}),
            ("save", "id", {"body": body_of(you("a"))}),
            ("retry", "run", {"step": "sort"}),
            ("done", "run", {"step": "sort"}),
            ("skip", "run", {"step": "sort"}),
            ("stop", "run", {}),
            ("close_sessions", "run", {}),
        )
        for rev in (1, 2)
    ]
    for press in (
        *presses,
        {"action": "run", "draft": draft, "if_rev": 0},
        {"action": "run", "id": draft.replace("DRAFT", "P"), "if_rev": 1},
    ):
        status, reply = bridge.act(**press)
        assert status in (400, 422) and reply["code"] in ("invalid", "unknown_playbook"), press
    for body in (
        {"action": "run", "id": draft, "if_rev": 1},
        {"draft": draft},
        {"if_rev": 0, "body": written(tide), "run": True},
    ):
        assert sends(bridge, body)[0] == 400, body
    verb = bridge.ask("POST", wire.PLAYBOOK_STEP_ROUTE, {"verb": "brief"}, pane=PANE_OF[A])
    assert (verb[0], verb[1]["code"]) == (403, "no_step")  # to write a step is not to hold it
    bridge.engine.advance()
    assert bridge.rows() == before and bridge.tmux.spawned == [] and bridge.store.open_runs() == []


def test_a_proposal_does_not_wake_the_engine(bridge, tide, monkeypatch):
    woken = []
    monkeypatch.setattr(type(bridge.engine), "wake", lambda _engine: woken.append(True))
    draft = proposed(bridge, written(tide))
    assert bridge.act(action="accept", draft=draft, if_rev=0)[0] == 200 and woken == []


def test_only_the_operator_accepts_or_discards(bridge, tide):
    draft = proposed(bridge, written(tide))
    before = bridge.rows()
    for headers in ({"X-VC-Pane": PANE_OF[A]}, {"Origin": PAGE, "X-VC-Pane": PANE_OF[A]}, EVIL):
        for action in ({"action": "accept", "draft": draft, "if_rev": 0}, {"action": "discard", "draft": draft}):
            assert bridge.rack.call("POST", wire.PLAYBOOKS_ACTION_ROUTE, action, headers=headers)[0].status == 403
    assert bridge.rows() == before
    assert bridge.act(action="discard", draft=draft) == (200, {"ok": True})
    assert bridge.read(f"draft={draft}")[1] == {"draft": None}


# ── A playbook that moved ─────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("edited", [False, True])
def test_moves_keep_a_waiting_draft_and_the_latest_positions(bridge, tide, edited):
    book = bridge.saved(agent("sort", tide), title="Tidy")
    proposal = body_of(you("first"), agent("sort", tide, "first"))
    draft = proposed(bridge, proposal, id=book, if_rev=1)
    for rev in (1, 2, 3):
        position = {"x": rev * 100, "y": -rev}
        moved = body_of(agent("sort", tide, position=position))
        assert bridge.act(action="save", id=book, if_rev=rev, body=moved)[0] == 200
    assert bridge.read(f"draft={draft}")[1]["draft"]["body"] == proposal
    assert bridge.act(action="accept", draft=draft, if_rev=3)[1]["code"] == "stale_rev"
    edits = {"body": {**proposal, "title": "Edited"}} if edited else {}
    status, reply = bridge.act(action="accept", draft=draft, if_rev=4, **edits)
    assert status == 200, reply
    accepted = reply["playbook"]["body"]
    assert accepted["title"] == ("Edited" if edited else "Tidy")
    assert accepted["steps"] == [proposal["steps"][0], {**proposal["steps"][1], "position": position}]
    assert bridge.read()[1]["drafts"] == [] and bridge.tmux.spawned == []


def test_a_drag_into_a_proposed_card_leaves_room_for_both(rack, monkeypatch):
    store = rack.store()
    book = saved(store, body_of(you("a")))
    proposal = body_of(you("a"), you("b", "a"))
    draft = store.propose({"id": book, "if_rev": 1, "body": proposal}, AUTHOR, [])
    position = proposal["steps"][1]["position"]
    moved = body_of({**you("a"), "position": position})
    store.save({"action": "save", "id": book, "if_rev": 1, "body": moved})
    accept = {"action": "accept", "draft": draft, "if_rev": 2}
    with monkeypatch.context() as small:
        small.setattr("tldrack.playbooks.store.PLAYBOOK_MAX_BYTES", 1)
        assert refusal(store.accept, accept).code == "full"
    a, b = store.accept(accept)["body"]["steps"]
    assert a["position"] == position and b["position"]["y"] > position["y"]


def test_an_explicit_draft_position_edit_wins_after_a_board_move(rack):
    store = rack.store()
    book = saved(store, body_of(you("a")))
    proposal = body_of(you("a"), title="New title")
    draft = store.propose({"id": book, "if_rev": 1, "body": proposal}, AUTHOR, [])
    moved = body_of({**you("a"), "position": {"x": 20, "y": 30}})
    store.save({"action": "save", "id": book, "if_rev": 1, "body": moved})
    proposal["steps"][0]["position"] = {"x": 50, "y": 60}
    assert store.accept({"action": "accept", "draft": draft, "if_rev": 2, "body": proposal})["body"] == proposal


def test_join_and_save_after_a_move_keeps_the_run_layout_separate(bridge):
    book = bridge.saved(you("a"), title="Tidy")
    run = bridge.run(book)
    draft = proposed(bridge, body_of(you("a"), you("b", "a")), id=book, if_rev=1)
    position = {"x": -300, "y": 200}
    moved = body_of({**you("a"), "position": position})
    assert bridge.act(action="save", id=book, if_rev=1, body=moved)[0] == 200
    status, reply = bridge.act(action="join", draft=draft, run=run["id"], if_rev=run["rev"], waits=[], save=True)
    assert status == 200, reply
    assert reply["run"]["body"]["steps"][0] == run["body"]["steps"][0]
    assert bridge.read(f"id={book}")[1]["playbook"]["body"]["steps"][0]["position"] == position


def test_a_move_does_not_mask_a_change_of_step_order(bridge):
    book = bridge.saved(you("a"), you("b"), title="Tidy")
    bridge.run(book)
    draft = proposed(bridge, body_of(you("a"), you("b"), you("c")), id=book, if_rev=1)
    changed = body_of(you("b"), you("a"))
    assert bridge.act(action="save", id=book, if_rev=1, body=changed)[0] == 200
    assert bridge.act(action="accept", draft=draft, if_rev=2)[1]["code"] == "stale_rev"


def test_a_proposal_for_a_playbook_edited_since_is_stale(bridge, tide, tmp_path):
    playbook_id = bridge.saved(agent("sort", tide))
    file = in_file(tmp_path, says(bridge, "show", playbook_id).stdout)
    waiting = proposed(bridge, written(tide), id=playbook_id, if_rev=1)
    edited = body_of(agent("sort", tide), you("look", "sort"), title="Tidy")
    assert bridge.act(action="save", id=playbook_id, if_rev=1, body=edited)[1]["playbook"]["rev"] == 2
    before = bridge.rows()
    refused = says(bridge, "propose", file)
    assert refused.exit_code == 1 and f"tldrack playbook show {playbook_id}" in refused.stderr and refused.stdout == ""
    status, reply = sends(bridge, {"id": playbook_id, "if_rev": 1, "body": written(tide)})
    assert (status, reply["code"], reply["playbook"]["rev"]) == (409, "stale_rev", 2)
    for rev in (1, 2):  # the one that waited is as stale, also for a page that has read the new version
        status, reply = bridge.act(action="accept", draft=waiting, if_rev=rev)
        assert (status, reply["code"]) == (409, "stale_rev")
    assert bridge.rows() == before
    # The save took the place of rev 1, the one the draft names, and it still can.
    with bridge.store.db.read() as conn:
        assert [row["rev"] for row in conn.execute("SELECT rev FROM playbook_revisions")] == [2]


def test_an_archived_playbook_takes_no_change(bridge, tide):
    playbook_id = bridge.saved(agent("sort", tide))
    waiting = proposed(bridge, written(tide), id=playbook_id, if_rev=1)
    assert bridge.act(action="archive", id=playbook_id, if_rev=1)[0] == 200
    assert "archived" in says(bridge, "show", playbook_id).stderr
    assert sends(bridge, {"id": playbook_id, "if_rev": 1, "body": body_of(you("a"))})[1]["code"] == "bad_state"
    assert bridge.act(action="accept", draft=waiting, if_rev=1)[1]["code"] == "bad_state"
    assert [row["id"] for row in bridge.read()[1]["drafts"]] == [waiting]


# ── What is wrong with a file ─────────────────────────────────────────────────────────────────────────────────────


def test_check_lists_every_problem_with_its_place_and_quotes_none(bridge, tide, tmp_path):
    body = written(tide, summary=5, learn=MARK, owner=MARK)
    body["steps"][0] |= {"title": f"{MARK}\n", "skills": [f"/{MARK}"], "instruction": None}
    result = says(bridge, "check", in_file(tmp_path, body))
    places = {line.split()[0] for line in result.stderr.splitlines()[:-1]}
    assert places == {
        "file",
        "file.summary",
        "file.learn",
        "file.steps.0.title",
        "file.steps.0.skills.0",
        "file.steps.0.instruction",
    }
    assert result.exit_code == 1 and "6 problems" in result.stderr and MARK not in result.output
    looped = written(tide)
    looped["steps"][0]["after"] = ["look"]
    assert "file.body.steps have a loop" in says(bridge, "check", "-", stdin=json.dumps({"if_rev": 0, "body": looped})).stderr
    assert bridge.read()[1]["drafts"] == []


def test_a_directory_that_is_not_saved_is_a_problem_in_check_and_a_refusal(bridge, tide, tmp_path):
    attic = bridge.directory("attic")
    body = written(tide)
    body["steps"].append({**agent("attic", attic), "title": "Sort the attic"})
    for value, place in ((body, "file.steps.2.directory"), ({"if_rev": 0, "body": body}, "file.body.steps.2.directory")):
        for command in ("check", "propose"):
            result = says(bridge, command, in_file(tmp_path, value))
            assert result.exit_code == 1 and f"{place} is not a saved launch directory" in result.stderr
            assert tide in result.stderr and attic not in result.stderr
    status, reply = sends(bridge, {"if_rev": 0, "body": body})
    assert (status, reply["code"], reply["steps"]) == (422, "unknown_directory", ["attic"])
    assert bridge.read()[1]["drafts"] == []


def test_a_step_that_says_nothing_yet_is_a_note_and_no_problem(bridge, tide, tmp_path):
    body = written(tide)
    del body["steps"][0]["instruction"]
    result = says(bridge, "check", in_file(tmp_path, body))
    assert result.exit_code == 0 and "note: step sort has no instruction" in result.stdout
    assert "there is no step" in says(bridge, "check", in_file(tmp_path, TIDY)).stdout


def test_check_takes_a_loop_and_names_each_bad_one(bridge, tide, tmp_path):
    body = written(tide)
    last = {**agent("check", tide, "look"), "again": {"from": "sort", "rounds": 4}}
    body["steps"] += [last, agent("send", tide, "check")]
    taken = says(bridge, "check", in_file(tmp_path, body))
    assert taken.exit_code == 0 and "no problems" in taken.stdout
    assert "note: step check repeats" in taken.stdout  # it can be kept, and RUN refuses it for now
    draft = bridge.read(f"draft={proposed(bridge, body)}")[1]["draft"]
    assert draft["body"]["steps"][2]["again"] == {"from": "sort", "rounds": 4}
    last["again"] = {"from": "send", "rounds": 4}
    body["steps"][0]["again"] = {"from": "attic", "rounds": 2}
    refused = says(bridge, "check", in_file(tmp_path, body))
    assert refused.exit_code == 1 and refused.stderr.splitlines()[:-1] == [
        "file.steps.0.again.from names a step of this playbook",
        "file.steps.2.again.from names this step or one that comes before it",
    ]


@pytest.mark.parametrize(
    ("raw", "said"),
    [
        (f"{{{MARK}".encode(), "not JSON"),
        (b"\xff\xfe" + MARK.encode(), "not UTF-8"),
        (b"[" * 200_000, "not JSON"),
        (b" " * (wire.PLAYBOOK_POST_MAX_BYTES + 1), "is over"),
        (json.dumps(MARK).encode(), "file is an object"),
    ],
    ids=["no JSON", "no UTF-8", "too deep", "too long", "no object"],
)
def test_a_file_that_is_no_playbook_is_said_as_that(tmp_path, raw, said):
    path = tmp_path / "proposed.json"
    path.write_bytes(raw)
    for command in ("check", "propose"):
        result = CliRunner().invoke(playbook, [command, str(path)])
        assert result.exit_code == 1 and said in result.stderr and MARK not in result.stderr


def test_the_format_is_checked_without_a_bridge_and_the_directories_are_said_to_be_unchecked(tmp_path, monkeypatch):
    def gone(*_asked, **_more):
        raise BridgeUnreachable("bridge not reachable")

    monkeypatch.setattr(playbook_cli, "call", gone)
    broken = CliRunner().invoke(playbook, ["check", in_file(tmp_path, {**TIDY, "title": ""})])
    assert broken.exit_code == 1 and "file.title is not blank" in broken.stderr
    whole = CliRunner().invoke(playbook, ["check", in_file(tmp_path, written("/srv/projects/tide"))])
    assert whole.exit_code == 1 and "the directories were not checked: bridge not reachable" in whole.stderr


# ── Who may propose, and how much ─────────────────────────────────────────────────────────────────────────────────


def test_a_draft_comes_from_a_session_of_the_rack(bridge, tide):
    body = {"if_rev": 0, "body": written(tide)}
    for more in ({"session": None}, {"session": None, "headers": {"X-VC-Pane": "%99"}}, {"session": "rs-dev-e"}):  # e: no lineage
        status, reply = sends(bridge, body, **more)
        assert (status, reply["code"]) == (403, "no_session"), more
    for headers in (EVIL, {"Host": "evil.example"}):
        response, _text = bridge.rack.call("POST", wire.PLAYBOOK_DRAFT_ROUTE, body, pane=PANE_OF[A], headers=headers)
        assert response.status == 403
    for claimed in ({"by": AUTHOR}, {"session": A}, {"lineage": AUTHOR["lineage"]}):
        assert sends(bridge, {**body, **claimed})[1]["code"] == "invalid"
    assert bridge.read()[1]["drafts"] == [] and bridge.told == []


def test_with_the_switch_off_nothing_is_read_or_kept(bridge, tide, tmp_path):
    playbook_id, file = bridge.saved(agent("sort", tide)), in_file(tmp_path, written(tide))
    before = bridge.rows()
    bridge.switch(False)
    status, reply = sends(bridge, {"if_rev": 0, "body": written(tide)})
    assert (status, reply["code"], reply["error"]) == (503, "off", OFF)
    for args in (("check", file), ("propose", file), ("show",), ("show", playbook_id)):
        result = says(bridge, *args)
        assert result.exit_code == 1 and OFF in result.stderr and MARK not in result.output
    assert bridge.rows() == before and says(bridge, "guide").stdout == GUIDE


def test_a_full_list_refuses_says_so_and_drops_none(bridge, tide, tmp_path):
    drafts = [proposed(bridge, written(tide, title=f"Tidy {n}")) for n in range(wire.PLAYBOOK_DRAFTS_MAX)]
    file = in_file(tmp_path, written(tide))
    full = says(bridge, "propose", file)
    assert full.exit_code == 1 and f"{wire.PLAYBOOK_DRAFTS_MAX} drafts wait" in full.stderr and MARK not in full.output
    assert [row["id"] for row in bridge.read()[1]["drafts"]] == drafts[::-1]
    assert proposed(bridge, written(tide, title="Tidy 3")) == drafts[3]  # one that waits is not one more
    assert bridge.act(action="discard", draft=drafts[0])[0] == 200
    assert says(bridge, "propose", file).exit_code == 0


def test_the_same_draft_again_is_the_one_that_waits_and_another_sessions_is_not(bridge, tide):
    body = written(tide)
    first = proposed(bridge, body)
    assert proposed(bridge, body) == first
    assert sends(bridge, {"if_rev": 0, "body": body}, session="rs-dev-b")[1]["draft"] != first
    assert proposed(bridge, written(tide, summary="More.")) != first
    assert len(bridge.read()[1]["drafts"]) == 3


def test_two_that_propose_at_once_do_not_pass_the_cap(rack):
    store, body = rack.store(), body_of(you("a"))
    for n in range(wire.PLAYBOOK_DRAFTS_MAX - 1):
        store.propose({"if_rev": 0, "body": {**body, "title": f"Tidy {n}"}}, AUTHOR, [])
    gate, codes = threading.Barrier(4), []

    def propose(n: int) -> None:
        gate.wait(10)
        try:
            rack.store().propose({"if_rev": 0, "body": {**body, "title": f"Late {n}"}}, AUTHOR, [])
            codes.append("kept")
        except Exception as refused:
            codes.append(getattr(refused, "code", repr(refused)))

    threads = [threading.Thread(target=propose, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(codes) == ["full", "full", "full", "kept"]


# ── The store ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_draft_is_accepted_once_and_a_refused_accept_keeps_it(rack, monkeypatch):
    store = rack.store()
    draft = store.propose({"if_rev": 0, "body": body_of(you("a"))}, AUTHOR, [])
    before = rack.rows()
    assert refusal(store.accept, {"action": "accept", "draft": draft, "if_rev": 1}).code == "invalid"
    monkeypatch.setattr("tldrack.playbooks.store.PLAYBOOKS_MAX", 0)
    assert refusal(store.accept, {"action": "accept", "draft": draft, "if_rev": 0}).code == "full"
    assert rack.rows() == before
    monkeypatch.undo()
    assert store.accept({"action": "accept", "draft": draft, "if_rev": 0})["rev"] == 1
    assert refusal(store.accept, {"action": "accept", "draft": draft, "if_rev": 0}).code == "unknown_draft"


def test_a_stored_draft_is_never_edited(rack):
    store = rack.store()
    store.propose({"if_rev": 0, "body": body_of(you("a"))}, AUTHOR, [])
    with pytest.raises(sqlite3.IntegrityError, match="never changes"), store.db.write() as conn:
        conn.execute("UPDATE playbook_drafts SET name = 'operator'")


def test_an_accepted_version_does_not_give_way_to_the_next_save(rack):
    store = rack.store()
    playbook_id = saved(store, body_of(you("a")))
    change = {"id": playbook_id, "if_rev": 1, "body": body_of(you("a"), you("b"))}
    store.accept({"action": "accept", "draft": store.propose(change, AUTHOR, []), "if_rev": 1})
    store.save({"action": "save", "id": playbook_id, "if_rev": 2, "body": body_of(you("c"))})
    assert [one["by"] for one in store.detail({"id": playbook_id})["versions"]] == ["operator", "draft", "operator"]


# ── What is said of it ────────────────────────────────────────────────────────────────────────────────────────────


def test_a_drafts_text_is_on_the_playbook_routes_alone(bridge, tide, capfd):
    draft = proposed(bridge, written(tide))
    assert MARK in json.dumps(bridge.read(f"draft={draft}")[1])
    for path in ("/snapshot", "/activity"):
        response, text = bridge.rack.call("GET", path)
        assert response.status == 200 and MARK.encode() not in text and draft.encode() not in text
    refused = (
        sends(bridge, {"if_rev": 1, "body": written(tide)}),
        sends(bridge, {"if_rev": 0, "body": written(tide, title=f"{MARK}\n")}),
        sends(bridge, {"if_rev": 0, "body": written(f"/srv/{MARK}")}),
    )
    assert all(status >= 400 and MARK not in json.dumps(reply) for status, reply in refused)
    said = capfd.readouterr()
    assert MARK not in said.out + said.err


def test_an_answer_that_was_lost_says_what_to_do(bridge, tide, tmp_path, monkeypatch):
    def fails(*_asked):
        raise sqlite3.OperationalError(f"{MARK} is locked")

    file = in_file(tmp_path, written(tide))
    with monkeypatch.context() as patch:
        patch.setattr(PlaybookStore, "propose", fails)
        result = says(bridge, "propose", file)
        assert result.exit_code == 1 and NO_STORE in result.stderr and "Run the same command again" in result.stderr
        assert MARK not in result.output
    answers = playbook_cli.call

    def lost(path, *asked, **more):
        reply = answers(path, *asked, **more)
        if path == wire.PLAYBOOK_DRAFT_ROUTE:
            raise BridgeUnreachable("timed out")
        return reply

    with monkeypatch.context() as patch:
        patch.setattr(playbook_cli, "call", lost)
        assert "not confirmed" in says(bridge, "propose", file).stderr
    assert says(bridge, "propose", file).exit_code == 0 and len(bridge.read()[1]["drafts"]) == 1


def test_show_says_what_is_not_there(bridge):
    empty = says(bridge, "show")
    assert (empty.exit_code, empty.stdout) == (0, "") and "no playbooks yet" in empty.stderr
    assert "no such playbook" in says(bridge, "show", "P-0000dead").stderr
    assert says(bridge, "show", "P-0000dead&run=RUN-0000dead").exit_code == 2


def test_a_read_that_fails_is_the_bridges_sentence(bridge, tide, tmp_path, monkeypatch):
    def fails(*_asked):
        raise sqlite3.OperationalError(f"{MARK} is locked")

    monkeypatch.setattr(PlaybookStore, "listing", fails)
    listed, checked = says(bridge, "show"), says(bridge, "check", in_file(tmp_path, written(tide)))
    assert listed.exit_code == checked.exit_code == 1 and "cannot be used right now" in listed.stderr
    assert "the directories were not checked: the playbook store" in checked.stderr
    assert MARK not in listed.output + checked.output


def test_a_refusal_that_is_no_lost_answer_is_the_bridges_sentence(monkeypatch, tmp_path):
    def answers(path, *_asked, **_more):
        if path != wire.PLAYBOOK_DRAFT_ROUTE:
            return {"directories": [{"label": "Tide", "path": "/srv/projects/tide"}]}
        raise BridgeRefused("a sentence", 422, {"code": "bad_state"})

    monkeypatch.setattr(playbook_cli, "call", answers)
    result = CliRunner().invoke(playbook, ["propose", in_file(tmp_path, written("/srv/projects/tide"))])
    assert (result.exit_code, result.stderr) == (1, "Error: a sentence\n")


# ── The guide ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_guide_names_every_field_and_command_and_its_example_holds():
    for name in {*wire.Body.__annotations__, *wire.AgentStep.__annotations__, *wire.YouStep.__annotations__}:
        assert f"\n    {name} " in GUIDE, name
    for command in ("check FILE", "propose FILE", "show ID", "show ID --run", "propose FILE --replaces DRAFT-ID"):
        assert f"tldrack playbook {command}" in GUIDE
    assert f"{wire.PLAYBOOK_ROUNDS_MIN} to {wire.PLAYBOOK_ROUNDS_MAX} }}" in GUIDE
    assert EXAMPLE in GUIDE and wire.body_problems(json.loads(EXAMPLE)) == []
    assert all(line == line.rstrip() and len(line) <= 128 for line in GUIDE.splitlines())
