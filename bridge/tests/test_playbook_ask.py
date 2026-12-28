"""DESCRIBE IT (`tldrack/playbooks/ask.py`): the request the rack writes, a long one kept as a file, the one session that a
press starts, and each refusal, which starts none. NEW PLAN's half of the shared code is `test_plan_access.py`'s, and who
may press at all is `test_playbook_routes.py`'s. The bridge is that file's, on a stand-in tmux."""

from __future__ import annotations

import json
import shlex

import pytest

from tldrack import main as main_module
from tldrack import plan_ask
from tldrack.playbooks import ask, wire
from tldrack.playbooks.store import PlaybookStore
from tldrack.profiles import ProfileRegistry

from test_memory_routes import LINEAGES, PANE_OF
from test_plan_access import kept_file
from test_playbook_routes import MARK, bridge  # noqa: F401  (the fixture)
from test_playbook_store import agent

PLAYBOOK = "P-0000beef"
LONG = f"Every Friday I water the {MARK}s.\r\n\r\n- the fern first  \n\t- one cup\n"


@pytest.mark.parametrize("about", ["Water the fern, then the moss.", LONG], ids=["typed", "kept as a file"])
@pytest.mark.parametrize("playbook", [None, PLAYBOOK], ids=["a new one", "a change"])
def test_the_request_reads_the_guide_asks_first_proposes_and_starts_nothing(about, playbook):
    text = ask.describe_text(about, playbook)
    order = [
        *([PLAYBOOK] if playbook else []),
        "Run `tldrack playbook guide` first",
        *([f"`tldrack playbook show {PLAYBOOK}`"] if playbook else []),
        "Before you write, ask me every question that is mine",
        "wait for my answers",
        "`tldrack playbook check`",
        "`tldrack playbook propose`",
        "start nothing",
    ]
    found = [text.find(part) for part in order]
    assert -1 not in found and found == sorted(found), dict(zip(order, found, strict=True))
    assert main_module.spawn_prompt_error(text, "claude") is None and "{" not in text


@pytest.mark.parametrize("playbook", [None, PLAYBOOK])
def test_the_longest_request_still_starts_a_session(playbook):
    typed = ask.describe_text("a" * plan_ask.ABOUT_LINE_MAX, playbook)
    assert len(typed) <= main_module.SPAWN_PROMPT_MAX and not plan_ask.briefs_dir().exists()
    kept = ask.describe_text("a" * wire.PLAYBOOK_ABOUT_MAX, playbook)
    own = kept.replace(str(kept_file(kept)), "")
    assert len(own) + 200 <= main_module.SPAWN_PROMPT_MAX  # room for the path of a state directory
    assert kept_file(kept).read_text() == "a" * wire.PLAYBOOK_ABOUT_MAX + "\n"


def test_a_long_description_is_kept_word_for_word_and_the_line_names_the_file():
    text = ask.describe_text(LONG, None)
    assert kept_file(text).read_text() == f"Every Friday I water the {MARK}s.\n\n- the fern first\n\t- one cup\n"
    assert f"it begins: Every Friday I water the {MARK}s." in text and "one cup" not in text


def test_a_brace_in_the_words_is_only_a_brace():
    assert "Fill {id} and {about} in" in ask.describe_text("Fill {id} and {about} in", PLAYBOOK)


@pytest.mark.parametrize("about", ["Water the fern.", LONG], ids=["typed", "kept as a file"])
def test_a_press_starts_one_session_there_with_the_request_and_stores_nothing(bridge, about):  # noqa: F811
    tide, moss = bridge.directory("tide"), bridge.directory("moss")
    bridge.saves(tide, moss)
    before = bridge.rows()
    status, reply = bridge.act(action="describe", about=about, directory=moss, if_rev=0)
    (argv,) = bridge.tmux.spawned
    assert (status, reply) == (200, {"ok": True, "session": argv[argv.index("-s") + 1], "directory": moss})
    assert argv[argv.index("-c") + 1] == moss
    assert any(shlex.quote(ask.describe_text(about, None)) in part for part in argv)
    assert json.loads(argv[-1])["purpose"] == "describe"  # it holds no step of a run
    assert bridge.rows() == before


def test_a_change_names_the_playbook_by_its_id_alone(bridge):  # noqa: F811
    tide = bridge.directory("tide")
    bridge.saves(tide)
    playbook = bridge.saved(agent("t", tide), title=f"{MARK}; rm -rf")
    status, reply = bridge.act(action="describe", about="Add a step.", directory=tide, id=playbook, if_rev=1)
    assert status == 200, reply
    line = " ".join(bridge.tmux.spawned[0])
    assert f"tldrack playbook show {playbook}" in line and MARK not in line


def test_the_words_are_in_no_log_and_no_label(bridge, capsys):  # noqa: F811
    tide = bridge.directory("tide")
    bridge.saves(tide)
    status, reply = bridge.act(action="describe", about=f"Count the {MARK}s.", directory=tide, if_rev=0)
    assert status == 200
    snapshot = bridge.rack.call("GET", "/snapshot")[1].decode()
    row = next(row for row in json.loads(snapshot)["sessions"] if row["session"] == reply["session"])
    assert row["auto_name"] == "playbook-draft"
    said = capsys.readouterr()
    assert MARK not in snapshot and MARK not in said.out + said.err


def writers(bridge) -> list[dict]:  # noqa: F811
    """Without the lineage that each line has."""
    lines = bridge.read()[1]["writers"]
    assert all(line.pop("lineage") == bridge.tmux.panes[line["session"]]["id"] for line in lines)
    return lines


def hook(bridge, session: str, event: str, **payload) -> None:  # noqa: F811
    response, text = bridge.rack.call("POST", f"/hook?session={session}&event={event}", payload)
    assert response.status == 200, text


def test_the_list_says_who_writes_and_who_waits_until_the_session_is_gone(bridge):  # noqa: F811
    tide = bridge.directory("tide")
    bridge.saves(tide)
    assert writers(bridge) == []
    session = bridge.act(action="describe", about="Water the fern.", directory=tide, if_rev=0)[1]["session"]
    line = {"session": session, "label": "playbook-draft", "playbook": None, "drafted": False}
    assert writers(bridge) == [{**line, "state": "idle"}]  # it has not reported yet
    hook(bridge, session, "UserPromptSubmit", prompt="go")
    assert writers(bridge) == [{**line, "state": "writing"}]
    asked = {"tool_name": "request_user_input_async", "tool_use_id": "call_1", "tool_input": {"questions": [{"title": "Which?"}]}}
    hook(bridge, session, "PreToolUse", **asked)
    hook(bridge, session, "PreToolUse", tool_name="clocksleep")
    assert writers(bridge) == [{**line, "state": "asks"}]
    hook(bridge, session, "UserPromptSubmit", prompt="the fern")
    hook(bridge, session, "Stop", last_assistant_message="Two are yours:\n\n- [ ] Which bed is first?\n- [ ] How much water?")
    assert writers(bridge) == [{**line, "state": "asks"}]
    bridge.tmux.panes.pop(session)
    assert writers(bridge) == []


def test_the_draft_takes_the_line_away_for_good(bridge):  # noqa: F811
    tide, author = bridge.directory("tide"), "rs-dev-a"
    bridge.saves(tide)
    stamp = {"id": LINEAGES[author], "parent_id": LINEAGES["rs-dev-b"]}
    bridge.tmux.panes[author] = {**stamp, "purpose": "describe"}
    said = {"if_rev": 0, "body": {"format": wire.PLAYBOOK_FORMAT, "title": "Garden", "steps": [agent("t", tide)]}}
    assert bridge.ask("POST", wire.PLAYBOOK_DRAFT_ROUTE, {**said, "if_rev": 3}, pane=PANE_OF[author])[0] >= 400
    assert [one["session"] for one in writers(bridge)] == [author]  # a refused one is no draft
    status, reply = bridge.ask("POST", wire.PLAYBOOK_DRAFT_ROUTE, said, pane=PANE_OF[author])
    assert status == 200, reply
    assert writers(bridge) == [] and bridge.tmux.panes[author] == stamp
    assert bridge.act(action="discard", draft=reply["draft"])[0] == 200
    assert writers(bridge) == []


def test_a_session_asked_about_a_playbook_stays_on_the_list_after_its_draft(bridge):  # noqa: F811
    tide = bridge.directory("tide")
    bridge.saves(tide)
    body = {"format": wire.PLAYBOOK_FORMAT, "title": "Garden", "steps": [agent("t", tide)]}
    playbook = bridge.act(action="save", if_rev=0, body=body)[1]["playbook"]["id"]
    session = bridge.act(action="describe", about="Water it twice.", directory=tide, id=playbook, if_rev=1)[1]["session"]
    stamp = json.loads(bridge.tmux.spawned[-1][-1])
    assert (stamp["purpose"], stamp["playbook"]) == ("describe", playbook)
    (line,) = writers(bridge)
    assert line == {"session": session, "label": "playbook-request", "state": "idle", "playbook": playbook, "drafted": False}
    author = "rs-dev-a"
    bridge.tmux.panes[author] = {**stamp, "id": LINEAGES[author]}
    changed = {**body, "title": "Garden, twice"}
    said = {"id": playbook, "if_rev": 1, "body": changed}
    assert bridge.ask("POST", wire.PLAYBOOK_DRAFT_ROUTE, said, pane=PANE_OF[author])[0] == 200
    assert {one["session"]: one["drafted"] for one in writers(bridge)} == {session: False, author: True}
    assert bridge.tmux.panes[author] == {"id": LINEAGES[author], "playbook": playbook}


def refused(bridge, **more):  # noqa: F811
    asked = {"about": LONG, "directory": bridge.directory("tide"), "if_rev": 0, **more}
    before = bridge.rows()
    status, reply = bridge.act(action="describe", **asked)
    assert bridge.tmux.spawned == [] and bridge.rows() == before and MARK not in reply["error"]
    return status, reply


def test_each_refusal_starts_nothing_and_says_why(bridge, monkeypatch):  # noqa: F811
    tide = bridge.directory("tide")
    bridge.saves(tide)
    playbook = bridge.saved(agent("t", tide))
    status, reply = refused(bridge, id=playbook, if_rev=2)
    assert (status, reply["code"], reply["playbook"]["rev"]) == (409, "stale_rev", 1)
    assert refused(bridge, id="P-0000dead", if_rev=1)[1]["code"] == "unknown_playbook"
    status, reply = refused(bridge, directory=bridge.directory("elsewhere"))
    assert (status, reply["code"]) == (422, "unknown_directory")
    assert not plan_ask.briefs_dir().exists()

    monkeypatch.setattr(ProfileRegistry, "pick_launch", lambda self, *_asked, **_kinds: None)
    status, reply = refused(bridge)
    assert (status, reply["code"]) == (503, "cannot_start") and "no account" in reply["error"]
    monkeypatch.setattr(plan_ask, "briefs_dir", lambda: bridge.root / "it's $(here)")
    status, reply = refused(bridge)
    assert (status, reply["code"]) == (503, "cannot_start") and "keep" in reply["error"]


def test_an_archived_playbook_is_not_described(bridge):  # noqa: F811
    tide = bridge.directory("tide")
    bridge.saves(tide)
    playbook = bridge.saved(agent("t", tide))
    assert bridge.act(action="archive", id=playbook, if_rev=1)[0] == 200
    assert refused(bridge, id=playbook, if_rev=1)[1]["code"] == "bad_state"


def test_an_accepted_draft_is_byte_for_byte_what_was_shown(bridge):  # noqa: F811
    """What `?draft=` served is what the playbook then holds, for a new one and for a change."""
    tide = bridge.directory("tide")
    bridge.saves(tide)
    store: PlaybookStore = bridge.store
    author = {"lineage": "a0a0a0a0-0000-4000-8000-000000000001", "name": "vc-1"}
    playbook, rev = None, 0
    for words in ("Mist the moss — twice.\n\tThen wait…  ", "Ein Töpfchen 🪴 “more”.\n"):
        body = {"format": wire.PLAYBOOK_FORMAT, "title": "Garden", "steps": [agent("t", tide, instruction=words)]}
        said = {"if_rev": rev, "body": body, **({"id": playbook} if playbook else {})}
        draft = store.propose(wire.check_propose(said), author, [tide])
        shown = bridge.read(f"draft={draft}")[1]["draft"]["body"]
        status, reply = bridge.act(action="accept", draft=draft, if_rev=rev)
        assert status == 200, reply
        playbook, rev = reply["playbook"]["id"], reply["playbook"]["rev"]
        kept = bridge.read(f"id={playbook}")[1]["playbook"]["body"]
        assert json.dumps(kept).encode() == json.dumps(shown).encode() and kept["steps"][0]["instruction"] == words
