"""Claude instruction diagnostics. Two separate measurements.

The live inspector counts hook deliveries by conversation and reason. It never opens a hook path, stores text, or
changes session state. The local CLI reads project files only when the operator asks, on the assumption of a launch
at the supplied root. Sizes estimate exposure, never what a particular client retained. Limits and their scope:
https://code.claude.com/docs/en/memory#claude-ignores-the-end-of-my-subdirectory-claude-md
"""

from __future__ import annotations

import json
import os
import threading
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any

import click
from voidcraft_world_bridge.shape import typed

from tldrack.playbooks.skills import header

EVENT = "InstructionsLoaded"
REASONS = {
    "session_start": "Session start",
    "nested_traversal": "Subdirectory",
    "path_glob_match": "Path match",
    "include": "Import",
    "compact": "After compaction",
}
WINDOWS = {"200k": 40000, "1m": 150000, "1m-4.6": 200000}
SKIP = {
    ".git",
    ".venv",
    "node_modules",
    "dist",
    "__pycache__",
    ".cache",
    "cdk.out",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
}
MAX_FILE = 2_000_000


class Loads:
    def __init__(self) -> None:
        self.by_id: OrderedDict[str, Counter[str]] = OrderedDict()
        self.lock = threading.Lock()

    def note(self, data: dict) -> None:
        conversation = typed(data.get("session_id"), str, "")
        why = typed(data.get("load_reason"), str, "")
        if not 0 < len(conversation) <= 128 or why not in REASONS:
            return
        with self.lock:
            self.by_id.setdefault(conversation, Counter())[why] += 1
            self.by_id.move_to_end(conversation)
            if len(self.by_id) > 256:
                self.by_id.popitem(last=False)

    def read(self, conversation: object) -> list[dict]:
        with self.lock:
            counts = self.by_id.get(typed(conversation, str, ""), Counter())
            return [{"reason": label, "count": counts[key]} for key, label in REASONS.items() if counts[key]]

    def clear(self) -> None:
        with self.lock:
            self.by_id.clear()


def has_claude_guide(folder: Path) -> bool:
    return any((folder / name).is_file() for name in ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md"))


def project_files(root: Path):
    """Skip linked trees, caches and the duplicate AGENTS.md links. The CLI reports incomplete reads."""

    def failed(error: OSError) -> None:
        raise click.ClickException(f"Cannot scan {error.filename!r}")

    agent_fallback = not has_claude_guide(root)
    for directory, folders, files in os.walk(root, onerror=failed):
        base = Path(directory)
        folders[:] = sorted(name for name in folders if name not in SKIP and not (base.name == ".claude" and name == "worktrees"))
        for name in sorted(files):
            if not name.endswith(".md") and name != "settings.json":
                continue
            path = base / name
            rel = path.relative_to(root).as_posix()
            guide_dir = base.parent if base.name == ".claude" else base
            if (
                name in ("CLAUDE.md", "CLAUDE.local.md")
                or (name == "AGENTS.md" and agent_fallback and not has_claude_guide(guide_dir))
                or (name.endswith(".md") and "/.claude/rules/" in "/" + rel)
                or (name == "SKILL.md" and base.parent == root / ".claude/skills")
                or rel == ".claude/settings.json"
            ):
                if path.is_symlink() or not path.is_file():
                    yield rel, None
                    continue
                try:
                    with path.open("rb") as stream:
                        body = stream.read(MAX_FILE + 1)
                    yield rel, body.decode() if len(body) <= MAX_FILE else None
                except (OSError, UnicodeError):
                    yield rel, None


def audit(root: Path, window: str, budget: int | None) -> dict:
    settings: dict = {}
    guides: list[dict[str, Any]] = []
    skills: list[dict[str, Any]] = []
    issues: list[str] = []
    for rel, text in project_files(root):
        if text is None:
            issues.append(f"{rel}: linked, unreadable or larger than {MAX_FILE} bytes")
            continue
        if rel == ".claude/settings.json":
            try:
                settings = typed(json.loads(text), dict, {})
            except (ValueError, RecursionError):
                issues.append(f"{rel}: invalid JSON")
            continue
        meta = header(text)
        scoped = "paths" in meta and Path(rel).name not in ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")
        if rel.endswith("/SKILL.md") and rel.startswith(".claude/skills/"):
            name = meta.get("name") or Path(rel).parent.name
            desc = " ".join((meta.get("description", ""), meta.get("when_to_use", ""))).strip()
            manual = meta.get("disable-model-invocation", "").partition(" #")[0].strip().lower()
            mode = "manual" if manual in ("true", "on", "yes", "1") else "scoped" if scoped else "automatic"
            skills.append({"name": name, "mode": mode, "description_chars": len(desc)})
            continue
        startup = rel in ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md", "AGENTS.md", ".claude/AGENTS.md") or (
            Path(rel).parts[:2] == (".claude", "rules") and not scoped
        )
        guides.append({"path": rel, "chars": len(text), "startup": startup})
        if not startup and len(text) > WINDOWS[window]:
            issues.append(f"{rel}: {len(text):,} characters exceeds the {WINDOWS[window]:,} on-demand limit")

    if budget is None:
        raw = typed(settings.get("env"), dict, {}).get("SLASH_COMMAND_TOOL_CHAR_BUDGET")
        fraction = settings.get("skillListingBudgetFraction")
        if not isinstance(fraction, (float, int)) or isinstance(fraction, bool) or not 0 < fraction <= 1:
            fraction = 0.01
        budget = int((200_000 if window == "200k" else 1_000_000) * fraction)
        if isinstance(raw, str) and raw.isascii() and raw.isdigit() and 0 < len(raw) < 10:
            budget = int(raw) or budget
    cap = typed(settings.get("skillListingMaxDescChars"), int, 1536)
    if isinstance(cap, bool) or cap < 1:
        cap = 1536
    overrides = typed(settings.get("skillOverrides"), dict, {})
    total = 0
    for skill in skills:
        override = overrides.get(skill["name"])
        if override in ("user-invocable-only", "off") or (override == "name-only" and skill["mode"] == "automatic"):
            skill["mode"] = override
        if skill["mode"] in ("automatic", "name-only"):
            total += len(skill["name"])
            if skill["mode"] == "automatic":
                total += min(skill["description_chars"], cap)
    if total > budget:
        issues.append(f"Project skill listing estimate exceeds budget by {total - budget:,} characters")
    return {
        "startup_chars": sum(g["chars"] for g in guides if g["startup"]),
        "limit": WINDOWS[window],
        "guides": sorted(guides, key=lambda g: -g["chars"]),
        "skills": sorted(skills, key=lambda item: -item["description_chars"]),
        "listing_chars": total,
        "budget": budget,
        "issues": issues,
    }


@click.command("context")
@click.argument("root", type=click.Path(exists=True, file_okay=False, path_type=Path), default=".")
@click.option("--window", type=click.Choice(list(WINDOWS)), default="200k", show_default=True)
@click.option("--budget", type=click.IntRange(min=1), help="Override the project skill listing character budget.")
@click.option("--check", is_flag=True, help="Exit 1 for a limit warning or an incomplete read.")
@click.option("--json", "as_json", is_flag=True)
def context_command(root: Path, window: str, budget: int | None, check: bool, as_json: bool) -> None:
    """Inspect Claude guides, rules and project skills for a launch in ROOT."""
    report = audit(root.resolve(), window, budget)
    if as_json:
        click.echo(json.dumps(report))
    else:
        click.echo(
            f"Project estimate · {report['startup_chars']:,} characters at launch · {report['limit']:,} per on-demand file"
        )
        for guide in report["guides"]:
            when = "launch" if guide["startup"] else "on demand"
            click.echo(f"{guide['chars']:>9,}  {when:<10}  {ascii(guide['path'])}")
        click.echo(f"Project skill listing · about {report['listing_chars']:,} / {report['budget']:,} characters")
        for skill in report["skills"]:
            click.echo(f"{skill['description_chars']:>9,}  {skill['mode']:<10}  {ascii(skill['name'])}")
        for issue in report["issues"]:
            click.echo(f"Warning · {ascii(issue)}")
    if check and report["issues"]:
        raise click.exceptions.Exit(1)
