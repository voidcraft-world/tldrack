"""Observe Skill calls on ordinary prompts, independently of answer quality.

Project skill reminders disappear under --bare. Give Claude a disposable project and HOME instead,
with only the tested discovery metadata and an inert body. A real skill can contain hooks and inline
commands. Neither those nor any of the repository's settings should enter this experiment.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from context_budget import split_skill

NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
DEFAULT_CASES = "tests/skill-activation.json"


@dataclass(frozen=True)
class Probe:
    name: str
    skill: str
    task: str
    expect: bool


@dataclass(frozen=True)
class Skill:
    metadata: str
    manual: bool


def strict_object(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def cost_of(result: dict) -> float | None:
    cost = result.get("total_cost_usd")
    return cost if (type(cost) is float or type(cost) is int) and math.isfinite(cost) and cost >= 0 else None


def committed(repo: Path, revision: str, path: str) -> str:
    if not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", path, re.ASCII) or any(p in (".", "..") for p in path.split("/")):
        raise ValueError("choose a repository-relative case file")
    entry = subprocess.check_output(["git", "ls-tree", "-lz", revision, "--", path], cwd=repo)
    info, _, name = entry.partition(b"\t")
    if name != path.encode() + b"\0" or not info.startswith((b"100644 blob ", b"100755 blob ")):
        raise ValueError(f"expected a committed file at {path}")
    _, _, oid, size = info.split()
    if int(size) > 1_048_576:
        raise ValueError(f"{path} exceeds 1 MiB")
    return subprocess.check_output(["git", "cat-file", "blob", oid.decode()], cwd=repo).decode()


def skill(name: str, text: str) -> Skill:
    """Only simple, single-line discovery fields are portable between the project and plugin adapters."""
    fields = {}
    header, _ = split_skill(text)
    for line in header.splitlines()[1:-1]:
        key, _, value = line.partition(":")
        if key == "paths":
            raise ValueError(f"{name}: path-scoped skills need file context")
        if key not in ("name", "description", "when_to_use", "disable-model-invocation", "user-invocable"):
            continue
        value = value.strip()
        if key in fields or not value or value.startswith((">", "|")):
            raise ValueError(f"{name}: expected one single-line {key}")
        if value.startswith('"'):
            value = json.loads(value)
        elif value.startswith("'") and value.endswith("'"):
            value = value[1:-1].replace("''", "'")
        if not isinstance(value, str) or not value.strip() or "\n" in value:
            raise ValueError(f"{name}: invalid {key}")
        fields[key] = value
    if fields.get("name", name) != name or not fields.get("description"):
        raise ValueError(f"{name}: expected a matching skill and its description")
    lines = ["---", f"name: {name}"]
    for key in ("description", "when_to_use"):
        if key in fields:
            lines.append(f"{key}: {json.dumps(fields[key], ensure_ascii=False)}")
    for key in ("disable-model-invocation", "user-invocable"):
        if key in fields:
            if fields[key] not in ("true", "false"):
                raise ValueError(f"{name}: invalid {key}")
            lines.append(f"{key}: {fields[key]}")
    return Skill(
        "\n".join([*lines, "---", "Respond briefly. Do not perform any actions.", ""]),
        fields.get("disable-model-invocation") == "true",
    )


def load(repo: Path, revision: str, path: str) -> tuple[list[Probe], dict[str, Skill]]:
    data = json.loads(committed(repo, revision, path), object_pairs_hook=strict_object)
    if not isinstance(data, dict) or set(data) != {"format", "cases"} or data["format"] != "skill-activation/1":
        raise ValueError("expected a skill-activation/1 case file")
    if not isinstance(data["cases"], list) or not 1 <= len(data["cases"]) <= 200:
        raise ValueError("expected 1 to 200 activation cases")
    probes: list[Probe] = []
    catalog: dict[str, Skill] = {}
    for index, item in enumerate(data["cases"], start=1):
        if not isinstance(item, dict) or set(item) != {"id", "skill", "prompt", "expect"}:
            raise ValueError(f"case {index} needs id, skill, prompt and expect")
        probe = Probe(item["id"], item["skill"], item["prompt"], item["expect"])
        if not all(isinstance(v, str) and NAME.fullmatch(v) for v in (probe.name, probe.skill)):
            raise ValueError(f"case {index} needs simple lowercase names")
        if type(probe.expect) is not bool or not isinstance(probe.task, str) or not 1 <= len(probe.task) <= 4000:
            raise ValueError(f"case {index} needs a boolean expectation and a short prompt")
        if not probe.task.strip() or probe.task.lstrip().startswith("/") or "\0" in probe.task:
            raise ValueError(f"case {index} needs a natural prompt")
        if any(p.name == probe.name or (p.skill, p.task) == (probe.skill, probe.task) for p in probes):
            raise ValueError(f"case {index} repeats an id or target prompt")
        if probe.skill not in catalog:
            catalog[probe.skill] = skill(probe.skill, committed(repo, revision, f".claude/skills/{probe.skill}/SKILL.md"))
        if probe.expect and catalog[probe.skill].manual:
            raise ValueError(f"{probe.skill} is manual-only")
        probes.append(probe)
    return probes, catalog


def stage(directory: Path, catalog: dict[str, Skill]) -> None:
    for name, entry in catalog.items():
        path = directory / "skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(entry.metadata, encoding="utf-8")


def export(directory: Path, probes: list[Probe], catalog: dict[str, Skill]) -> None:
    """Offline equivalent for Claude's native plugin evaluator. No reports or model calls here."""
    directory.mkdir(mode=0o700)
    stage(directory, catalog)
    manifest = directory / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir()
    manifest.write_text('{"name":"activation","version":"1.0.0"}\n', encoding="utf-8")
    for probe in probes:
        case = directory / "evals" / probe.name
        (case / "graders").mkdir(parents=True)
        (case / "prompt.md").write_text(probe.task, encoding="utf-8")
        pattern = rf'"skill"\s*:\s*"(?:activation:)?{probe.skill}"'
        limit = "min: 1" if probe.expect else "min: 0\nmax: 0\narm: both"
        (case / "graders" / "invocation.md").write_text(
            f"---\ntype: tool_used\ntool: Skill\ninput_match: '{pattern}'\n{limit}\n---\n", encoding="utf-8"
        )


def command(model: str, allowance: float, enabled: bool) -> list[str]:
    return [
        "claude",
        "-p",
        "--model",
        model,
        "--tools",
        "Skill",
        "--allowedTools",
        "Skill",
        "--permission-mode",
        "dontAsk",
        "--setting-sources",
        "project",
        "--settings",
        '{"disableAllHooks":true,"disableBundledSkills":true}',
        "--strict-mcp-config",
        "--no-session-persistence",
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-budget-usd",
        str(allowance),
        *([] if enabled else ["--disable-slash-commands"]),
    ]


def observed(stream: str, catalog: dict[str, Skill], enabled: bool) -> tuple[set[str], float | None]:
    """A Skill tool_use is an invocation attempt. Mentions, result text and tool output never count."""
    events = [json.loads(line, object_pairs_hook=strict_object) for line in stream.splitlines() if line.strip()]
    if not events or any(not isinstance(e, dict) for e in events):
        raise ValueError("missing events")
    init, assistant = False, False
    calls: set[str] = set()
    for event in events[:-1]:
        kind = event.get("type")
        if kind == "result":
            raise ValueError("multiple results")
        if kind == "system" and event.get("subtype") == "init":
            loaded = event.get("skills")
            if init or not isinstance(loaded, list) or not all(isinstance(s, str) for s in loaded):
                raise ValueError("missing skill inventory")
            if enabled and (event.get("tools") != ["Skill"] or not set(catalog).issubset(loaded)):
                raise ValueError("the requested skills did not load")
            if not enabled and (loaded or event.get("tools") != []):
                raise ValueError("the control exposed skills")
            init = True
        if kind != "assistant":
            continue
        message = event.get("message")
        if not init or not isinstance(message, dict) or not isinstance(message.get("content"), list):
            raise ValueError("missing assistant event")
        for block in message["content"]:
            if not isinstance(block, dict) or not isinstance(block.get("type"), str):
                raise ValueError("invalid content")
            assistant = True
            if block.get("type") != "tool_use":
                continue
            details = block.get("input")
            if (
                not enabled
                or block.get("name") != "Skill"
                or not isinstance(details, dict)
                or not isinstance(details.get("skill"), str)
            ):
                raise ValueError("unexpected tool invocation")
            if details["skill"] in catalog:
                calls.add(details["skill"])
    final = events[-1]
    if not assistant or final.get("type") != "result" or final.get("subtype") != "success" or final.get("is_error") is not False:
        raise ValueError("missing success")
    return calls, cost_of(final)


def trial(
    probe: Probe, arm: str, remaining: float, args: argparse.Namespace, catalog: dict[str, Skill]
) -> tuple[str, float | None, dict]:
    enabled = arm == "with"
    argv = [args.runner] if args.runner else command(args.model, remaining, enabled)
    cost = None
    try:
        with tempfile.TemporaryDirectory(prefix="activation-") as home:
            project = Path(home) / "project"
            project.mkdir()
            (project / ".git").mkdir()
            if enabled:
                stage(project / ".claude", catalog)
            env = {
                "PATH": os.environ.get("PATH", os.defpath),
                "HOME": home,
                "CLAUDE_CONFIG_DIR": str(Path(home) / ".claude"),
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                "DISABLE_AUTOUPDATER": "1",
            }
            if not args.runner:
                env["ANTHROPIC_API_KEY"] = os.environ["ANTHROPIC_API_KEY"]
            result = subprocess.run(
                argv, input=probe.task, cwd=project, env=env, text=True, capture_output=True, timeout=args.timeout, check=False
            )
        calls, cost = observed(result.stdout, catalog, enabled)
        if result.returncode or cost is None:
            return "runner_error", cost, {}
        matched = (probe.skill in calls) == (enabled and probe.expect)
        return ("pass" if matched else "fail"), cost, {"expect": probe.expect, "called": sorted(calls)}
    except subprocess.TimeoutExpired:
        return "timeout", None, {}
    except (OSError, ValueError, RecursionError, OverflowError):
        return "runner_error", cost, {}


def metrics(rows: list[dict]) -> dict:
    """Use only the target a case explicitly labels. Another skill can also fit that prompt."""
    measured = [r for r in rows if "called" in r]
    positives = [r for r in measured if r["expect"]]
    negatives = [r for r in measured if not r["expect"]]
    tp = sum(r["skill"] in r["called"] for r in positives)
    fp = sum(r["skill"] in r["called"] for r in negatives)
    return {
        "measured": len(measured),
        "true_positives": tp,
        "false_positives": fp,
        "true_negatives": len(negatives) - fp,
        "false_negatives": len(positives) - tp,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / len(positives) if positives else None,
        "false_positive_rate": fp / len(negatives) if negatives else None,
        "false_positive_cases": sorted({r["case"] for r in negatives if r["skill"] in r["called"]}),
    }
