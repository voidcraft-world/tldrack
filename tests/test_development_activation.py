"""Offline discovery experiments. A fake stream supplies observations and a temporary git repository supplies inputs."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import development_activation as activation
import development_eval as bench

ROOT = bench.ROOT

PROMPTS = [
    {"id": "hit", "skill": "chart", "expect": True, "prompt": "Plot these results."},
    {"id": "miss", "skill": "chart", "expect": True, "prompt": "Show the trend graphically."},
    {"id": "over", "skill": "chart", "expect": False, "prompt": "Spell-check the title of this graph."},
    {"id": "skip", "skill": "chart", "expect": False, "prompt": "Summarize the results in text."},
    {"id": "manual", "skill": "paint", "expect": False, "prompt": "Plot these results."},
]
GUIDE = """---
name: chart
description: 'Plot a graph.'
when_to_use: Trend reports
allowed-tools: Bash
hooks:
  Before: ignored
---
PRIVATE body with inline commands
"""
MANUAL = "---\ndescription: Draw with a brush\ndisable-model-invocation: true\n---\nPRIVATE"


def test_default_suite_has_matching_positives_and_near_misses_for_every_skill(monkeypatch):
    monkeypatch.setattr(activation, "committed", lambda repo, revision, path: (repo / path).read_text())
    probes, inventory = activation.load(ROOT, "revision", activation.DEFAULT_CASES)
    assert set(inventory) == {path.parent.name for path in (ROOT / ".claude/skills").glob("*/SKILL.md")}
    assert Counter((p.skill, p.expect) for p in probes) == {(name, expect): 2 for name in inventory for expect in (True, False)}
    assert all(not p.task.startswith("/") for p in probes)


@pytest.fixture
def suite(tmp_path, monkeypatch):
    repo = tmp_path / "synthetic"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init")
    for name, contents in [("chart", GUIDE), ("paint", MANUAL)]:
        file = repo / ".claude" / "skills" / name / "SKILL.md"
        file.parent.mkdir(parents=True)
        file.write_text(contents)
    source = repo / "probes.json"
    source.write_text(json.dumps({"format": "skill-activation/1", "cases": PROMPTS}))
    (repo / "link").symlink_to(source)
    git("add", ".")
    git("-c", "user.name=Example", "-c", "user.email=example@invalid", "-c", "commit.gpgsign=false", "commit", "-m", "suite")
    source.write_text("uncommitted")
    file.write_text("uncommitted")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return ["--activation", "--repo", str(repo), "--cases", "probes.json"]


def test_offline_committed_case_list_preview_and_native_export(suite, tmp_path, capsys):
    assert bench.main(suite) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 5 and lines[-1].split() == ["manual", "paint", "manual", "skip"]
    assert bench.main([*suite, "--preview", "hit"]) == 0
    assert capsys.readouterr().out.strip() == PROMPTS[0]["prompt"]
    target = tmp_path / "new-plugin"
    args = [*suite, "--export-plugin", str(target)]
    assert bench.main(args) == 0
    assert json.loads((target / ".claude-plugin/plugin.json").read_text())["name"] == "activation"
    assert (target / "evals/hit/prompt.md").read_text() == PROMPTS[0]["prompt"]
    yes = (target / "evals/hit/graders/invocation.md").read_text()
    assert "tool: Skill" in yes and "min: 1" in yes and "activation:)?chart" in yes
    assert "min: 0\nmax: 0\narm: both" in (target / "evals/over/graders/invocation.md").read_text()
    page = (target / "skills/chart/SKILL.md").read_text()
    assert "PRIVATE" not in page and "Bash" not in page and "hooks" not in page and "Trend reports" in page
    for options in (
        args,
        [*suite, "--run", "--max-usd", "1"],
        [*suite, "--case", "absent"],
        [*suite, "--with-skill"],
        [*suite, "--cases", "link"],
        [*suite, "--cases", "../outside"],
    ):
        with pytest.raises(SystemExit):
            bench.main(options)


def test_paired_precision_recall_manual_controls_and_private_transcripts(suite, tmp_path, capsys, monkeypatch):
    runner = tmp_path / "event stub"
    runner.write_text("""#!/usr/bin/env python3
import json, os, pathlib, sys
cwd = pathlib.Path.cwd()
assert cwd.parent == pathlib.Path.home().resolve()
assert 'TMUX' not in os.environ and 'ANTHROPIC_API_KEY' not in os.environ
assert not (cwd/'used').exists()
(cwd/'used').touch()
skills = cwd/'.claude/skills'
enabled = skills.is_dir()
if enabled:
    assert sorted(p.name for p in skills.iterdir()) == ['chart','paint']
    assert 'disable-model-invocation: true' in (skills/'paint/SKILL.md').read_text()
prompt=sys.stdin.read()
assert 'description:' not in prompt and 'invoke' not in prompt and 'PRIVATE' not in prompt
print(json.dumps(dict(type='system', subtype='init', skills=['chart','paint'] if enabled else [], tools=['Skill'] if enabled else [])))
blocks = [dict(type='text',text='PRIVATE: called chart')]
if enabled and prompt in ('Plot these results.', 'Spell-check the title of this graph.'):
    blocks += [dict(type='tool_use',name='Skill',input=dict(skill='chart',args='PRIVATE'))]*2
print(json.dumps(dict(type='assistant',message=dict(content=blocks))))
print(json.dumps(dict(type='result',subtype='success',is_error=False,total_cost_usd=0.02,result='PRIVATE')))
""")
    runner.chmod(0o700)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture")
    args = [*suite, "--run", "--runner", str(runner), "--runs", "1"]
    assert bench.main([*args, "--max-usd", "1"]) == 1
    output = capsys.readouterr().out
    assert "PRIVATE" not in output and "Plot" not in output and str(tmp_path) not in output
    report = json.loads(output)
    assert report["stopped"] is None and "delta" not in report
    assert [r["arm"] for r in report["trials"][:4]] == ["without", "with", "with", "without"]
    assert report["arms"]["without"]["recall"] == 0 and report["arms"]["without"]["precision"] is None
    arm = report["by_skill"]["chart"]["arms"]["with"]
    assert arm["precision"] == arm["recall"] == arm["false_positive_rate"] == 0.5
    assert arm["false_positive_cases"] == ["over"]
    assert arm["measured"] == 4 and arm["true_negatives"] == 1 and arm["false_negatives"] == 1
    manual = report["by_skill"]["paint"]["arms"]["with"]
    assert manual["recall"] is None and manual["false_positives"] == 0
    assert bench.main([*args, "--max-usd", "0.02", "--case", "hit"]) == 2
    partial = json.loads(capsys.readouterr().out)
    assert partial["stopped"] == "budget" and partial["arms"]["with"]["measured"] == 0
    assert bench.main([*args, "--max-usd", "1", "--case", "hit"]) == 0


def test_builtin_uses_only_discovery_and_observes_assistant_tool_calls(monkeypatch):
    catalog = {"chart": activation.skill("chart", GUIDE)}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture")
    args = argparse.Namespace(runner=None, model="test", timeout=16)
    probe = activation.Probe("hit", "chart", "Plot the trend.", True)

    def respond(argv, **kw):
        assert "--bare" not in argv and "--strict-mcp-config" in argv
        assert argv[argv.index("--tools") + 1] == "Skill" and argv[argv.index("--max-budget-usd") + 1] == "0.17"
        assert kw["timeout"] == 16 and kw["input"] == probe.task and kw["env"]["ANTHROPIC_API_KEY"] == "fixture"
        enabled = "--disable-slash-commands" not in argv
        assert (kw["cwd"] / ".claude/skills/chart/SKILL.md").exists() == enabled
        content = [{"type": "text", "text": "chart"}]
        if enabled:
            content += [{"type": "tool_use", "name": "Skill", "input": {"skill": "chart"}}]
        events = [
            {"type": "system", "subtype": "init", "skills": ["chart"] if enabled else [], "tools": ["Skill"] if enabled else []},
            {"type": "assistant", "message": {"content": content}},
            {"type": "result", "subtype": "success", "total_cost_usd": 0.1, "is_error": False},
        ]
        return subprocess.CompletedProcess(argv, 0, "\n".join(map(json.dumps, events)))

    monkeypatch.setattr(subprocess, "run", respond)
    for arm in bench.ARMS:
        assert activation.trial(probe, arm, 0.17, args, catalog)[:2] == ("pass", 0.1)

    def timeout(*a, **kw):
        raise subprocess.TimeoutExpired("stub", 16)

    monkeypatch.setattr(subprocess, "run", timeout)
    assert activation.trial(probe, "with", 0.17, args, catalog) == ("timeout", None, {})


@pytest.mark.parametrize(
    "change", ["no-trace", "no-inventory", "disabled-leak", "wrong-tool", "bad-cost", "two-results", "failed"]
)
def test_corrupt_or_contaminated_observations_are_not_negatives(monkeypatch, change):
    events = [
        {"type": "system", "subtype": "init", "skills": ["chart"], "tools": ["Skill"]},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "chart"}}]}},
        {"type": "result", "subtype": "success", "total_cost_usd": 0.1, "is_error": False},
    ]
    if change == "no-trace":
        events = events[-1:]
    elif change == "no-inventory":
        events[0]["skills"] = []
    elif change == "wrong-tool":
        events[1]["message"]["content"][0]["name"] = "Read"
    elif change == "bad-cost":
        events[2]["total_cost_usd"] = True
    elif change == "two-results":
        events.append(events[-1])
    elif change == "failed":
        events[2]["is_error"] = True
    response = subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, events)))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: response)
    args = argparse.Namespace(runner="stub", timeout=15)
    catalog = {"chart": activation.skill("chart", GUIDE)}
    probe = activation.Probe("hit", "chart", "Plot the trend.", True)
    arm = "without" if change == "disabled-leak" else "with"
    status, _, data = activation.trial(probe, arm, 1, args, catalog)
    assert status == "runner_error" and "called" not in data and activation.metrics([data])["measured"] == 0


@pytest.mark.parametrize(
    "change", [{"expect": 1}, {"prompt": "  /chart now"}, {"skill": "../unsafe"}, {"skill": "paint"}, {"extra": "ignored"}]
)
def test_case_validation(monkeypatch, change):
    cases = json.dumps({"format": "skill-activation/1", "cases": [{**PROMPTS[0], **change}]})
    monkeypatch.setattr(activation, "committed", lambda repo, rev, path: cases if path == "cases" else MANUAL)
    with pytest.raises(ValueError):
        activation.load(ROOT, "revision", "cases")
