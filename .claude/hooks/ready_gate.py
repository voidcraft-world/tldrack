#!/usr/bin/env python3
"""PreToolUse(Bash): before `tldrack lead ready`, run the checks that CI's lint job runs.

A worker that hands a commit over ends its turn. CI's lint job then went red minutes later for something one local command
shows, and the step came back for another round. So the command that hands over waits for that command
(`scripts/verify.py --source`, 40 seconds), and beside it for two things no source check covers: the route table's test when
the bridge changed (`tests/test_covered.py`), and what the changed tests open in other projects (`scripts/project_reads.py`
owns why, and how long it may take).

A COMMIT IS REFUSED ONCE. The failure can be main's, or a tool this machine lacks, and neither may keep finished work
back. So the refusal says what failed, and the same commit goes through the next time. A new commit is checked again. A
commit that passed is not checked twice, so a second `ready` with a better title costs nothing.

The Node tools live in `node_modules`, which a new worktree has none of. That is its own refusal, with the command that
installs them, also once for each commit.

Nothing else is held up. A command that is not `lead ready`, a dirty tree (`ready` refuses it itself), another
repository's checkout, a run past its time and a fault in this file all let the command go: CI still judges the work.
What was decided is kept in the user cache, so nothing in the tree can forge it. Stdlib only.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "tldrack" / "ready-gate"
#: Under the hook's own timeout in `.claude/settings.json`, so that this file is what ends a slow run.
BUDGET_S = 360
KEPT_S = 30 * 86400
SHOWN = 6000
NODE_TOOLS = ("node_modules/.bin/oxlint", "schemas/node_modules", "ui/node_modules")
INSTALL = "npm ci --ignore-scripts && npm ci --prefix schemas && npm ci --prefix ui"
SOURCE = ("scripts/verify.py", "--source")
ROUTES = ("uvx", "--from", "pytest==9.2.0", "pytest", "-q", "tests/test_covered.py")
READS = ("scripts/project_reads.py", "--changed", "origin/main")
ENDS = frozenset(";&|()\n")


def hands_over(command: str) -> bool:
    """Does this shell command run `tldrack lead ready`? Its name inside a quoted text or an argument is not a run."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
    lexer.whitespace = " \t\r"
    lexer.commenters = ""
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError:  # an unclosed quote: the shell will refuse it too
        return False
    run: list[str] = []
    for word in [*words, ";"]:
        if word and set(word) <= ENDS:
            while run and re.match(r"[A-Za-z_]\w*=", run[0]):
                run.pop(0)
            if len(run) >= 3 and Path(run[0]).name == "tldrack" and run[1:3] == ["lead", "ready"] and "--help" not in run:
                return True
            run = []
        else:
            run.append(word)
    return False


def git(root: Path, *args: str) -> str | None:
    ran = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False, timeout=20)
    return ran.stdout.strip() if ran.returncode == 0 else None


def checkout(cwd: str) -> Path | None:
    """The checkout `ready` will read HEAD from, if it is one of this repository's: its scripts are what runs here."""
    top = git(Path(cwd), "rev-parse", "--show-toplevel") if os.path.isdir(cwd) else None
    if not top:
        return None
    common = [git(Path(at), "rev-parse", "--path-format=absolute", "--git-common-dir") for at in (top, str(HERE))]
    return Path(top) if common[0] and common[0] == common[1] and (Path(top) / SOURCE[0]).is_file() else None


def told(*parts: str) -> bool:
    """Was this said before? It is from now on. A cache that cannot be written says yes: never refuse for ever."""
    mark = CACHE / hashlib.sha256("\0".join(parts).encode()).hexdigest()[:32]
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        for old in CACHE.iterdir():
            if time.time() - old.stat().st_mtime > KEPT_S:
                old.unlink(missing_ok=True)
        mark.touch(exist_ok=False)
    except OSError:
        return True
    return False


def failures(root: Path, commands: list[tuple[str, ...]]) -> list[str]:
    """What each failed command printed. They run side by side, and one that is out of time has not failed."""
    began, running = time.monotonic(), []
    for command in commands:
        out = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")  # noqa: SIM115 — read after the process ends
        running.append((command, out, subprocess.Popen(command, cwd=root, stdout=out, stderr=subprocess.STDOUT)))
    failed = []
    for command, out, process in running:
        try:
            code = process.wait(max(0.0, BUDGET_S - (time.monotonic() - began)))
        except subprocess.TimeoutExpired:
            process.terminate()
            code = 0
        out.seek(0)
        if code and not (code == 2 and READS[0] in command):  # 2: it could not look, with no network to install from
            text = out.read().strip()
            # verify.py prints what failed first and its advice after it. pytest sums up at the end.
            shown = text if len(text) <= SHOWN else f"{text[:SHOWN]}\n…" if SOURCE[0] in command else f"…\n{text[-SHOWN:]}"
            failed.append(f"$ {shlex.join(['python3' if part == sys.executable else part for part in command])}\n{shown}")
        out.close()
    return failed


def judge(payload: dict) -> str | None:
    """Why this command waits, or None."""
    command, cwd = (payload.get("tool_input") or {}).get("command"), payload.get("cwd")
    if not isinstance(command, str) or not isinstance(cwd, str) or not hands_over(command):
        return None
    root = checkout(cwd)
    head = git(root, "rev-parse", "HEAD") if root else None
    if root is None or not head or git(root, "status", "--porcelain") != "":
        return None
    again = "This commit is refused once: if the failure is not your change's, run the same `ready` again."
    if not all((root / tool).exists() for tool in NODE_TOOLS):
        if told("tools", str(root), head):
            return None
        return f"not handed over: the source checks need the Node tools. In {root}: {INSTALL}\nThen `ready` again. {again}"
    if told("checked", str(root), head):
        return None
    changed = git(root, "diff", "--name-only", "origin/main...HEAD") or ""
    routes = [ROUTES] if any(name.startswith("bridge/tldrack/") for name in changed.splitlines()) else []
    # A branch from before the script had the option is left to CI.
    script = root / READS[0]
    reads = [(sys.executable, *READS)] if script.is_file() and READS[1] in script.read_text(encoding="utf-8") else []
    failed = failures(root, [(sys.executable, *SOURCE), *routes, *reads])
    if not failed:
        return None
    return "\n\n".join(
        ["not handed over: CI would fail this commit.", *failed, f"Fix what your change caused and commit. {again}"]
    )


def main() -> int:
    try:
        refusal = judge(json.load(sys.stdin))
    except Exception as error:  # noqa: BLE001 — a fault here never keeps finished work back
        print(f"ready_gate: {type(error).__name__}: {error}", file=sys.stderr)
        return 0
    if refusal is None:
        return 0
    print(refusal, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
