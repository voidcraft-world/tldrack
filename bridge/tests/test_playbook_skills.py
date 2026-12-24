"""The skills of a saved directory (`tldrack/playbooks/skills.py`) and what RUN says of one that is not there: read from
invented projects and accounts on disk, then over real HTTP. The replies' shapes are the wire's (`test_playbook_routes.py`)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import urlencode

import pytest

from tldrack.playbooks import skills, wire
from tldrack.playbooks.skills import Accounts, header, skills_of

from test_playbook_routes import EVIL, MARK, OPERATOR, bridge  # noqa: F401 (a fixture)
from test_playbook_store import agent, you


def write_skill(place: Path, folder_name: str, about: str | None = None, /, **said: str) -> Path:
    """`<place>/<folder_name>/SKILL.md`, as an author writes one."""
    folder = place / folder_name
    folder.mkdir(parents=True, exist_ok=True)
    lines = [f"{key}: {value}" for key, value in {**said, **({"description": about} if about else {})}.items()]
    (folder / "SKILL.md").write_text("\n".join(["---", *lines, "---", f"# {folder_name}", ""]))
    return folder


def write_plugins(account: Path, **plugins: dict) -> None:
    """Installed plugins of an account, each with one skill, `help`. What is given is said in its record."""
    (account / "plugins").mkdir(parents=True, exist_ok=True)
    records = {}
    for name, more in plugins.items():
        path = account / "plugins" / "cache" / name / "1.0"
        write_skill(path / "skills", "help")
        records[f"{name}@market"] = [{"scope": "user", "installPath": str(path), **more}]
    (account / "plugins" / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": records}))


@pytest.fixture
def tide(tmp_path) -> Path:
    write_skill(tmp_path / "tide/.claude/skills", "read-tides", "Read the table.")
    return tmp_path / "tide"


@pytest.fixture
def garden(tmp_path) -> Path:
    write_skill(tmp_path / "garden/.claude/skills", "water-beds", "Water them.")
    return tmp_path / "garden"


def names(directory: Path, *launch: Path, known: tuple[Path, ...] = (), saved: tuple[Path, ...] = ()) -> list[str]:
    accounts = Accounts([str(one) for one in launch], [str(one) for one in (*launch, *known)])
    return [row["name"] for row in skills_of(str(directory), accounts, map(str, saved)).rows]


# ── Where they come from ──────────────────────────────────────────────────────────────────────────────────────────


def test_a_directory_offers_its_own_and_not_another_ones(tide, garden):
    assert skills_of(str(tide), Accounts()).rows == [
        {"name": "read-tides", "about": "Read the table.", "from": "directory", "partial": False}
    ]
    assert names(garden) == ["water-beds"]
    assert names(tide.parent) == []


def test_an_accounts_come_after_and_one_that_only_some_have_is_marked(tide, tmp_path):
    one, two = tmp_path / "one", tmp_path / "two"
    for account in (one, two):
        write_skill(account / "skills", "tidy", "Tidy up.")
        write_skill(account / "skills", "read-tides", "Another.")
    write_skill(one / "skills", "Bake")
    rows = skills_of(str(tide), Accounts([str(one), str(two), str(one)])).rows
    assert [(row["name"], row["from"], row["partial"], row["about"]) for row in rows] == [
        ("read-tides", "directory", False, "Read the table."),
        ("Bake", "account", True, None),
        ("tidy", "account", False, "Tidy up."),
    ]
    assert names(tide, two) == ["read-tides", "tidy"]
    # `one` cannot launch, so nothing of it is offered and nothing is marked for it.
    assert names(tide, two, known=(one,)) == ["read-tides", "tidy"]


def test_an_accounts_synced_skills_and_plugins_have_their_prefix(tide, garden, tmp_path):
    account = tmp_path / "one"
    write_skill(account / "skills/synced/bucket", "pdf")
    write_skill(account / "skills", "anthropic-skills", name="anthropic-skills:mine")  # Claude Code keeps that name
    write_plugins(account, kit={}, off={}, here={"projectPath": str(tide)}, away={"projectPath": str(garden)})
    (account / "settings.json").write_text(json.dumps({"enabledPlugins": {"off@market": False, "kit@market": True}}))
    assert names(tide, account) == ["read-tides", "anthropic-skills:pdf", "here:help", "kit:help"]
    (tide / ".claude/settings.local.json").write_text(json.dumps({"enabledPlugins": {"kit@market": False}}))
    assert names(tide, account) == ["read-tides", "anthropic-skills:pdf", "here:help"]


def test_one_reply_reads_a_place_of_an_account_once(tide, garden, tmp_path, monkeypatch):
    one, two = tmp_path / "one", tmp_path / "two"
    write_skill(one / "skills", "tidy")
    two.mkdir()
    (two / "skills").symlink_to(one / "skills")
    opened, head = [], skills._head
    monkeypatch.setattr(skills, "_head", lambda path, *more: (opened.append(path.parent.name), head(path, *more))[1])
    accounts = Accounts([str(one), str(two)])
    for directory in (tide, garden):
        assert [(row["name"], row["partial"]) for row in skills_of(str(directory), accounts).rows][1:] == [("tidy", False)]
    assert opened.count("tidy") == 1


# ── Links ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_link_that_leaves_the_directory_is_left_out(tide, garden, tmp_path):
    own = tide / ".claude/skills"
    inside = write_skill(tide / "tools", "inside")
    outside = write_skill(tmp_path / "attic", "outside", MARK)
    (own / "inside").symlink_to(inside)
    (own / "outside").symlink_to(outside)
    (own / "neighbour").symlink_to(garden / ".claude/skills/water-beds")
    (own / "file").mkdir()
    (own / "file/SKILL.md").symlink_to(outside / "SKILL.md")
    (own / "loop").symlink_to(own / "loop")
    (own / "nowhere").symlink_to(tmp_path / "nowhere")
    # A saved neighbour, too: a project says nothing of another one.
    assert names(tide, saved=(tide, garden)) == ["inside", "read-tides"]


def test_a_skills_folder_that_is_itself_a_link_out_is_left_out(tmp_path, garden):
    (tmp_path / "bare/.claude").mkdir(parents=True)
    (tmp_path / "bare/.claude/skills").symlink_to(garden / ".claude/skills")
    assert names(tmp_path / "bare") == []


def test_an_accounts_link_may_lead_to_another_account_or_a_saved_directory(tide, garden, tmp_path):
    one, two, attic = tmp_path / "one", tmp_path / "two", tmp_path / "attic"
    (one / "skills").mkdir(parents=True)
    (one / "skills/shared").symlink_to(write_skill(two / "skills", "shared"))
    (one / "skills/beds").symlink_to(garden / ".claude/skills/water-beds")
    (one / "skills/outside").symlink_to(write_skill(attic, "outside"))
    assert names(tide, one, known=(two,), saved=(tide, garden)) == ["read-tides", "beds", "shared"]
    assert names(tide, one) == ["read-tides"]


def test_a_plugin_installed_somewhere_else_is_left_out(tide, tmp_path):
    account = tmp_path / "one"
    write_skill(tmp_path / "attic/skills", "help")
    write_plugins(
        account,
        kit={},
        far={"installPath": str(tmp_path / "attic")},
        odd={"installPath": 7},
        nul={"installPath": "/a\0b"},
        no={"projectPath": "\0"},
    )
    assert names(tide, account) == ["read-tides", "kit:help"]


# ── Files that are not as they should be ──────────────────────────────────────────────────────────────────────────


def test_a_broken_file_keeps_its_folders_name_and_an_unreadable_one_is_left_out(tide):
    own = tide / ".claude/skills"
    for folder in ("no-header", "no-end", "bytes", "bad name", "folder", "pipe", "nothing"):
        (own / folder).mkdir()
    (own / "no-header/SKILL.md").write_text("Just do it.")
    (own / "no-end/SKILL.md").write_text("---\nname: other\ndescription: It never ends")
    (own / "bytes/SKILL.md").write_bytes(b"\xff\xfe\x00---")
    (own / "bad name/SKILL.md").write_text("---\nname: also bad\n---\n")
    (own / "folder/SKILL.md").mkdir()
    os.mkfifo(own / "pipe/SKILL.md")  # nobody writes to it: opening it must not wait
    (own / "a-file").write_text("no folder")
    rows = skills_of(str(tide), Accounts()).rows
    assert [(row["name"], row["about"]) for row in rows] == [
        ("bytes", None),
        ("no-end", None),
        ("no-header", None),
        ("read-tides", "Read the table."),
    ]


@pytest.mark.parametrize("text", ["{broken", "[]", '{"plugins": 3}', '{"plugins": {"kit@m": [3, {}]}}', "[" * 100_000])
def test_broken_account_files_cost_only_the_plugins(tide, tmp_path, text):
    account = tmp_path / "one"
    write_skill(account / "skills", "tidy")
    write_plugins(account)
    for file in ("plugins/installed_plugins.json", "settings.json"):
        (account / file).write_text(text)
    assert names(tide, account, tmp_path / "no-such-account") == ["read-tides", "tidy"]


def test_what_a_skill_says_of_itself_is_one_bounded_line(tide):
    write_skill(tide / ".claude/skills", "loud", f"\x1b[31mred {'x' * 900}")
    about = skills_of(str(tide), Accounts()).rows[0]["about"]
    assert about.startswith("[31mred x") and len(about) == wire.PLAYBOOK_LINE_MAX


def test_the_list_is_bounded_and_a_name_past_it_still_counts(tide, monkeypatch):
    monkeypatch.setattr(skills, "PLAYBOOK_SKILLS_SHOWN", 2)
    for name in ("a", "b", "z"):
        write_skill(tide / ".claude/skills", name)
    found = skills_of(str(tide), Accounts())
    assert [row["name"] for row in found.rows] == ["a", "b"] and "z" in found.names


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("---\nname: a\ndescription: One: two\n---\n", {"name": "a", "description": "One: two"}),
        ("\ufeff\r\n---\r\nname: 'a'\r\ndescription: \"b\"\r\n---\r\n", {"name": "a", "description": "b"}),
        ("---\ndescription: >-\n  one\n\n  two\nmetadata:\n  name: no\n---", {"description": "one two"}),
        ("---\ndescription: |\n  one\n  two\n...\nname: no", {"description": "one two"}),
        ("---\ndescription: one\n  two\nallowed-tools: x\n---", {"description": "one two"}),
        ("---\ndescription:\n---", {"description": ""}),
        ("", {}),
        ("---", {}),
        ("# name: a\n---\n---", {}),
    ],
)
def test_reads_a_header(text, said):
    assert header(text) == said


# ── The route, and RUN ────────────────────────────────────────────────────────────────────────────────────────────


def ask(rack, directory: object, **more) -> tuple[int, dict]:
    return rack.ask("GET", f"{wire.PLAYBOOKS_SKILLS_ROUTE}?{urlencode({'directory': directory})}", **more)


def test_the_route_reads_a_saved_directory_and_no_other(bridge, tide, garden):  # noqa: F811
    write_skill(bridge.root / ".claude-a/skills", "tidy")
    bridge.saves(str(tide))
    status, reply = ask(bridge, tide)
    assert (status, reply["directory"]) == (200, str(tide))
    assert [(row["name"], row["from"]) for row in reply["skills"]] == [("read-tides", "directory"), ("tidy", "account")]
    for other in (garden, tide.parent, tide / ".claude", "/"):
        status, reply = ask(bridge, other)
        assert (status, reply["code"]) == (422, "unknown_directory") and "water-beds" not in json.dumps(reply)
    for wrong in ("tide", "", "/a\nb"):
        assert ask(bridge, wrong)[1]["code"] == "invalid"
    bridge.saves(str(tide), str(garden))
    assert [row["name"] for row in ask(bridge, garden)[1]["skills"]] == ["water-beds", "tidy"]


def test_a_paused_account_offers_nothing(bridge, tide):  # noqa: F811
    write_skill(bridge.root / ".claude-a/skills", "tidy")
    bridge.saves(str(tide))
    response, text = bridge.rack.call("POST", "/profile-availability", {"profile": "a", "paused": True}, headers=OPERATOR)
    assert response.status == 200, text
    assert [row["name"] for row in ask(bridge, tide)[1]["skills"]] == ["read-tides"]


def test_the_route_is_off_with_the_switch_and_closed_to_another_site(bridge, tide):  # noqa: F811
    bridge.saves(str(tide))
    path = f"{wire.PLAYBOOKS_SKILLS_ROUTE}?{urlencode({'directory': str(tide)})}"
    for headers in (EVIL, {"Sec-Fetch-Site": "cross-site"}, {"Host": "evil.example"}):
        response, text = bridge.rack.call("GET", path, headers=headers)
        assert response.status == 403 and b"read-tides" not in text
    bridge.switch(False)
    status, reply = ask(bridge, tide)
    assert (status, reply["code"], reply["feature"]) == (503, "off", "playbooks")


def test_run_names_the_skills_a_directory_lacks_and_starts_all_the_same(bridge, tide, garden):  # noqa: F811
    write_skill(bridge.root / ".claude-a/skills", "tidy")
    write_skill(garden / ".claude/skills", "by-folder", name="by-name")
    bridge.saves(str(tide), str(garden))
    playbook = bridge.saved(
        agent("t", str(tide), skills=["read-tides", "tidy"]),
        agent("g", str(garden), skills=["by-folder", "by-name", "read-tides", "gone"]),
        agent("w", str(tide), "t"),
        you("look"),
    )
    status, reply = bridge.act(action="run", id=playbook, if_rev=1)
    missing = [{"step": "g", "skill": "read-tides"}, {"step": "g", "skill": "gone"}]
    assert (status, reply["missing"], reply["run"]["state"]) == (200, missing, "open")
    bridge.engine.advance()
    assert len(bridge.tmux.spawned) == 2
    # The same press again says it again, and what is no longer saved is not read.
    bridge.saves(str(tide))
    status, reply = bridge.act(action="run", id=playbook, if_rev=1)
    assert (status, reply["replayed"], reply["missing"]) == (200, True, [])
