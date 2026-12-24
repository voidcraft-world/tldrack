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
    assert "purpose" not in json.loads(argv[-1])  # it holds no step of a run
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
