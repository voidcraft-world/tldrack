"""No model, live files or external paths."""

import json

from click.testing import CliRunner

from tldrack.instruction_context import Loads, audit, context_command


def test_project_estimates_sizes_scopes_invocation_and_limits(tmp_path):
    def put(name, text):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    put("CLAUDE.md", "起" * 40001)
    rules = tmp_path / ".claude" / "rules"
    put(rules / "always.md", "123")
    put(rules / "app.md", "---\npaths:\n  - app/**\n---\n123")
    put("app/CLAUDE.md", "起" * 40000)
    put("app/.claude/rules/api.md", "x" * 40001)
    put("node_modules/a/CLAUDE.md", "x" * 40001)
    put(
        ".claude/settings.json",
        json.dumps({"skillOverrides": {"hide": "name-only"}, "env": {"SLASH_COMMAND_TOOL_CHAR_BUDGET": "10"}}),
    )
    for name, extra in (("foo", ""), ("hide", ""), ("ask", "disable-model-invocation: true"), ("bar", "paths: app/**")):
        put(f".claude/skills/{name}/SKILL.md", f"---\nname: {name}\ndescription: seven!!\n{extra}\n---\n")
    result = audit(tmp_path, "200k", None)
    assert result["startup_chars"] == 40004
    assert len(result["guides"]) == 5
    assert result["listing_chars"] == 14
    assert {s["name"]: s["mode"] for s in result["skills"]} == {
        "foo": "automatic",
        "hide": "name-only",
        "ask": "manual",
        "bar": "scoped",
    }
    assert len(result["issues"]) == 2
    cli = CliRunner()
    check = cli.invoke(context_command, [str(tmp_path), "--json", "--check"])
    assert check.exit_code == 1 and json.loads(check.output) == result
    assert cli.invoke(context_command, [str(tmp_path), "--window", "1m", "--budget", "20", "--check"]).exit_code == 0
    assert "Warning" in cli.invoke(context_command, [str(tmp_path)]).output


def test_bad_settings_links_and_pipes_are_never_silent(tmp_path):
    import os

    (tmp_path / "CLAUDE.md").symlink_to("somewhere")
    os.mkfifo(tmp_path / "CLAUDE.local.md")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/settings.json").write_text("{")
    assert len(audit(tmp_path, "1m", None)["issues"]) == 3


def test_loads_are_ephemeral_bounded_and_ignore_payload_text():
    loads = Loads()
    for i in range(257):
        loads.note({"session_id": str(i), "load_reason": "compact", "file_path": "private"})
    loads.note({"session_id": "1", "load_reason": []})
    loads.note({"session_id": "1", "load_reason": "compact"})
    assert loads.read("0") == loads.read(None) == []
    assert loads.read("1") == [{"reason": "After compaction", "count": 2}]
    loads.clear()
    assert not loads.read("1")


def test_project_visibility_and_listing_settings(tmp_path):
    folder = tmp_path / ".claude"
    for name in ("listed", "hidden", "manual"):
        path = folder / "skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        extra = "disable-model-invocation: true # by hand" if name == "manual" else ""
        path.write_text(f"---\ndescription: text here\n{extra}\n---")
    settings = {
        "skillOverrides": {"hidden": "user-invocable-only"},
        "skillListingBudgetFraction": 0.02,
        "skillListingMaxDescChars": 3,
    }
    (folder / "settings.json").write_text(json.dumps(settings))
    result = audit(tmp_path, "200k", None)
    assert result["budget"] == 4000
    assert result["listing_chars"] == 9
    assert audit(tmp_path, "1m", 8)["issues"]


def test_agents_fallback_at_launch_and_only_where_no_nested_claude_guide_exists(tmp_path):
    (tmp_path / "AGENTS.md").write_text("shared")
    sub = tmp_path / "src"
    sub.mkdir()
    (sub / "AGENTS.md").write_text("fallback")
    assert audit(tmp_path, "200k", None)["startup_chars"] == 6
    (sub / "CLAUDE.md").write_text("specific")
    assert {g["path"] for g in audit(tmp_path, "200k", None)["guides"]} == {"AGENTS.md", "src/CLAUDE.md"}
    (tmp_path / "CLAUDE.local.md").write_text("local")
    assert audit(tmp_path, "200k", None)["startup_chars"] == 5
