"""Asking an agent for its pull request as its turn ends: the rules (`pr_ask.py`), then the hook that carries them.

The rack is `test_memory_routes.py`'s, posted to as Claude's `http` relay posts; Codex's prompt goes through its installed
shell command (`test_finding_hooks.py`). The worktree is git's own files on disk, and the worktree plugin is a stand-in that
answers `pull_request_view`: the plugin's own answer is tested beside it. No CLI and no `gh` runs. What a real Claude does
with the answer was measured once, by hand (the module's note says on which version).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tldrack import main as main_module
from tldrack.features import AUTO_PR, BRIDGE_FEATURES, DEFAULT_OFF
from tldrack.profiles import ProfileRegistry
from tldrack.pr_ask import ANSWER_BUDGET_SECONDS, ASK, HINT, PrAsks, opens_pr, turn_ended, work_words
from test_finding_hooks import by_codex, by_http
from test_memory_routes import build_rack, live_rows

CONVERSATION = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
SESSION = "rs-dev-d"
VIEW = {"branch": "feat/x", "base": "main", "commits": 2, "dirty": 1, "pr": None, "open": False}


# ── the rules ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("payload", "state", "ended"),
    [
        ({"last_assistant_message": "Done: the button opens the PR."}, "free", True),
        ({}, "free", True),
        ({}, "background", False),  # something it started still runs
        ({"stop_hook_active": True}, "free", False),  # already going on because a Stop hook asked
        ({"permission_mode": "plan"}, "free", False),
        ({"last_assistant_message": "Two ways to do it.\n\n**Which one do you want?**\n"}, "free", False),
        ({"last_assistant_message": "Why did it fail? A stale cache. Fixed."}, "free", True),
        ({"last_assistant_message": 7}, "free", True),
    ],
)
def test_only_a_turn_that_really_ended_is_asked(payload, state, ended):
    assert turn_ended(payload, state) is ended


@pytest.mark.parametrize(
    ("tool", "tool_input", "opens"),
    [
        ("Bash", {"command": "git push -u origin x && gh pr create --fill"}, True),
        ("Bash", {"command": "gh -R o/r pr create --title t"}, True),
        ("mcp__github__create_pull_request", {"title": "t"}, True),
        ("Bash", {"command": "gh pr list"}, False),
        ("Bash", {"command": "gh pr view --json url"}, False),
        ("Bash", None, False),
        (None, {"command": ["gh"]}, False),
    ],
)
def test_the_agents_own_pull_request_is_known_by_its_command(tool, tool_input, opens):
    assert opens_pr({"tool_name": tool, "tool_input": tool_input}) is opens


def test_the_work_is_said_in_what_there_is():
    assert work_words({"commits": 1, "dirty": 0}) == "1 commit"
    assert work_words({"commits": 2, "dirty": 1}) == "2 commits and 1 file not committed"
    assert work_words({"commits": 0, "dirty": 3}) == "3 files not committed"
    assert work_words({"commits": 0, "dirty": None}) == ""  # git did not answer in time


def asks(view: dict | None, **parts) -> PrAsks:
    return PrAsks(lambda _path: view, **parts)


def test_one_ask_per_conversation_and_branch_until_a_merge_changes_the_pr():
    view = dict(VIEW)
    pr = asks(view)
    assert pr.at_stop("s", "a", "/t") == ASK.format(branch="Branch `feat/x`", work="2 commits and 1 file not committed")
    assert pr.at_stop("s", "a", "/t") is None
    assert pr.at_stop("s", "b", "/t") is not None, "another conversation never read it"
    assert pr.at_stop("other", "a", "/t") is not None
    view["branch"] = "feat/y"
    assert pr.at_stop("s", "a", "/t") is not None
    view["branch"] = "feat/x"
    assert pr.at_stop("s", "a", "/t") is None, "moving between two branches asks about neither again"
    view["pr"] = 12  # its PR merged, and this is work after it
    assert pr.at_stop("s", "a", "/t") is not None
    pr.forget("s")
    assert pr.at_stop("s", "a", "/t") is not None, "a compaction dropped what was said"


def test_nothing_is_asked_where_nothing_is_owed():
    for view in (None, {**VIEW, "open": True}, {**VIEW, "commits": 0, "dirty": 0}):
        assert asks(view).at_stop("s", "a", "/t") is None
    assert asks(VIEW).at_stop("s", "a", None) is None, "it works in no worktree"


def test_a_pr_the_agent_opened_itself_counts_as_asked_before_github_lists_it():
    pr = asks(VIEW)
    pr.note_tool("s", {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}})
    assert pr.at_stop("s", "a", "/t") is None
    assert pr.at_stop("s", "a", "/t") is None, "nor at the next turn, the list being a minute old at most"


def test_an_answer_too_late_for_the_hook_is_not_given_and_not_counted():
    now = iter([0.0, ANSWER_BUDGET_SECONDS + 0.1, 5.0, 5.1])
    pr = asks(VIEW, clock=lambda: next(now))
    assert pr.at_stop("s", "a", "/t") is None
    assert pr.at_stop("s", "a", "/t") is not None


def test_a_rename_carries_what_was_said():
    pr = asks(VIEW)
    pr.at_stop("old", "a", "/t")
    pr.rename("old", "new")
    assert pr.at_stop("new", "a", "/t") is None


def test_a_branch_name_reaches_the_agent_only_in_a_names_own_letters():
    text = asks({**VIEW, "branch": "x`$(id)`"}).at_stop("s", "a", "/t")
    assert text is not None and text.startswith("This branch holds work") and "$(" not in text
    hint = asks({**VIEW, "branch": "x`y"}).at_prompt("s", "a", "/t")
    assert hint is not None and hint.startswith("You work on this branch,")


def test_the_switch_starts_off():
    assert AUTO_PR in DEFAULT_OFF
    assert next(f for f in BRIDGE_FEATURES if f.key == AUTO_PR).lite is False, "nothing for LITE to save: it is off"


# ── the hook ────────────────────────────────────────────────────────────────


class Worktrees:
    """The worktree plugin, as far as the bridge asks it here."""

    def __init__(self) -> None:
        self.view: dict | None = dict(VIEW)
        self.asked: list[str] = []

    def pull_request_view(self, path: str) -> dict | None:
        self.asked.append(path)
        return self.view

    def handle_get(self, *_args) -> tuple:
        return 404, {}


def linked(root: Path) -> Path:
    """A linked worktree as git leaves it on disk."""
    tree, private = root / "trees" / "x", root / "main" / ".git" / "worktrees" / "x"
    tree.mkdir(parents=True)
    private.mkdir(parents=True)
    (tree / ".git").write_text(f"gitdir: {private}\n")
    (private / "commondir").write_text("../..\n")
    (private / "HEAD").write_text("ref: refs/heads/feat/x\n")
    return tree


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built, httpd = build_rack(tmp_path, monkeypatch)
    built.trees = Worktrees()
    built.tree = linked(tmp_path)
    monkeypatch.setattr(built.handler, "plugins", {"worktree": built.trees}, raising=False)
    built.switches.save({"set": {AUTO_PR: True}})
    yield built
    httpd.shutdown()
    httpd.server_close()


def stop(rack, session: str = SESSION, **more) -> dict:
    body = {"session_id": CONVERSATION, "cwd": str(rack.tree), "last_assistant_message": "All done.", **more}
    return by_http(rack, "Stop", body, session)


def state_of(rack, session: str = SESSION) -> str:
    rows = json.loads(rack.call("GET", "/snapshot")[1])["sessions"]
    return next(row for row in rows if row["session"] == session)["state"]


def test_a_finished_turn_goes_on_with_the_ask_and_its_row_stays_busy(rack):
    answer = stop(rack)
    assert set(answer) == {"decision", "reason"}, "Claude drops an answer with a field it does not know"
    assert answer["decision"] == "block" and "2 commits and 1 file not committed" in answer["reason"]
    assert rack.trees.asked == [str(rack.tree)] and state_of(rack) == "busy"
    # Claude stops again, now because this hook asked: that one ends the turn.
    assert stop(rack, stop_hook_active=True) == {"ok": True}
    assert state_of(rack) == "free"
    assert stop(rack) == {"ok": True}, "asked once"


def test_it_is_silent_while_the_switch_is_off(rack):
    rack.switches.save({"set": {AUTO_PR: False}})
    assert stop(rack) == {"ok": True}
    assert rack.trees.asked == [] and state_of(rack) == "free", "off, it costs nothing"


@pytest.mark.parametrize("role", [("lead", None), ("lead", "R1221-0a0a"), ("worker", "R1221-0a0a", "S2")])
def test_a_lead_and_its_workers_are_never_asked(rack, monkeypatch, role):
    monkeypatch.setattr(rack.handler.lead, "role_of", lambda _session: role)
    assert "decision" not in stop(rack)
    assert rack.trees.asked == []


@pytest.fixture
def step(rack, tmp_path, monkeypatch):
    """SESSION as the playbook engine starts one. No run is open: a last step stops after its `done` closed the run."""
    live = live_rows(tmp_path)
    live[SESSION]["lineage"]["purpose"] = "playbook"
    monkeypatch.setattr(main_module, "read_tmux_sessions", lambda: live)
    return live


def test_a_playbook_steps_session_is_never_asked(rack, step, monkeypatch):
    assert stop(rack) == {"ok": True} and state_of(rack) == "free"
    by_http(rack, "SessionStart", {"session_id": CONVERSATION, "source": "compact"}, SESSION)
    assert stop(rack) == {"ok": True}, "nor after a compaction"
    with monkeypatch.context() as patch:
        patch.setattr(ProfileRegistry, "profile_for_path", lambda *_a, kind=None, **_k: "x" if kind == "codex" else None)
        prompt = {"prompt": "go", "session_id": CONVERSATION, "cwd": str(rack.tree)}
        assert HINT.format(branch="branch `feat/x`") not in json.dumps(by_codex(rack, "UserPromptSubmit", prompt, SESSION))
    del step[SESSION]["lineage"]["purpose"]
    assert "decision" in stop(rack), "the stamp alone kept it silent"


def test_a_tmux_that_cannot_be_read_puts_the_ask_off(rack, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(main_module, "read_tmux_sessions", lambda: None)
        assert stop(rack) == {"ok": True}
    assert "decision" in stop(rack), "it did not count as asked"


def test_a_subagent_and_a_session_on_main_are_not_asked(rack, tmp_path):
    assert "decision" not in stop(rack, agent_id="child")
    assert "decision" not in stop(rack, cwd=str(tmp_path / "main"))
    assert rack.trees.asked == []


def test_a_bridge_without_the_plugin_or_with_a_broken_one_keeps_the_hook(rack, monkeypatch):
    monkeypatch.setattr(rack.trees, "pull_request_view", lambda _path: 1 / 0)
    assert stop(rack) == {"ok": True} and state_of(rack) == "free"
    monkeypatch.setattr(rack.handler, "plugins", None, raising=False)
    assert stop(rack) == {"ok": True}


def test_the_agents_own_gh_pr_create_is_seen_through_its_hook(rack):
    call = {"session_id": CONVERSATION, "tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}
    by_http(rack, "PreToolUse", call, SESSION)
    assert stop(rack) == {"ok": True} and state_of(rack) == "free"


def test_a_new_conversation_is_asked_again(rack):
    assert "decision" in stop(rack)
    by_http(rack, "SessionStart", {"session_id": CONVERSATION, "source": "compact"}, SESSION)
    assert "decision" in stop(rack)
    assert "decision" in stop(rack, session_id=OTHER)


def test_codex_hears_the_rule_beside_its_prompt_and_claude_does_not(rack, monkeypatch):
    prompt = {"prompt": "go", "session_id": CONVERSATION, "cwd": str(rack.tree)}

    def told(client) -> str:
        return (client(rack, "UserPromptSubmit", prompt, SESSION).get("hookSpecificOutput") or {}).get("additionalContext", "")

    want = HINT.format(branch="branch `feat/x`")
    assert want not in told(by_http)
    monkeypatch.setattr(ProfileRegistry, "profile_for_path", lambda *_a, kind=None, **_k: "x" if kind == "codex" else None)
    assert want in told(by_codex)
    assert want not in told(by_codex), "once per conversation"
