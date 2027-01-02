"""Combine pinned local tips in a disposable object store. No source checkout, merge hook or network.

The scratch repo borrows objects, never refs, index, remotes, config or merge drivers. Each clean merge gets a
temporary commit with both parents, preserving real merge bases for the next step. Keep unrelated work moving
past a conflict. A base conflict and a conflict with earlier work have different owners, so replay the latter
against each overlapping predecessor in isolation before attributing it. A multi-party conflict need not have
any pairwise cause. A passing trial says nothing about edits made since the pins were taken.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import click

MAX_BRANCHES = 24
TEST_TIMEOUT = 1200
CHECK_SCRIPT = "scripts/rehearsal_tests.py"
SHA = re.compile("[a-f0-9]{40}(?:[a-f0-9]{24})?")


@dataclass(frozen=True)
class Tip:
    step: str
    branch: str
    sha: str
    ref: str


@dataclass(frozen=True)
class Batch:
    root: Path
    base: Tip
    tips: tuple[Tip, ...]
    run: str | None = None


def git(cwd: Path, *args: str, codes: tuple[int, ...] = (0,)) -> tuple[int, bytes]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_NO_LAZY_FETCH="1",
        GIT_OPTIONAL_LOCKS="0",
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_REPLACE_OBJECTS="1",
        LC_ALL="C",
    )
    try:
        result = subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=" + os.devnull,
                "-c",
                "core.fsmonitor=false",
                "-c",
                "user.name=Rehearsal",
                "-c",
                "user.email=rehearsal@invalid",
                *args,
            ],
            cwd=cwd,
            env=env,
            capture_output=True,
            timeout=60,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise click.ClickException(f"Cannot run git {args[0]} ({type(exc).__name__})") from exc
    if result.returncode not in codes:
        reason = result.stderr[:320].decode(errors="replace").strip()
        raise click.ClickException(f"git {args[0]} failed ({result.returncode}) {ascii(reason)}")
    return result.returncode, result.stdout


def oid(value: bytes) -> str:
    text = value.strip().decode("ascii", "replace")
    if not SHA.fullmatch(text):
        raise click.ClickException("Missing or invalid Git object ID")
    return text


def pin(root: Path, step: str, branch: str, *, base: bool = False, require_origin: bool = False) -> Tip:
    if not isinstance(branch, str) or not 1 <= len(branch) <= 255 or branch.startswith("-") or "\0" in branch:
        raise click.ClickException("Invalid branch")
    refs = [f"refs/remotes/origin/{branch}"] if base else []
    if not require_origin:
        refs.append(f"refs/heads/{branch}")
    for ref in refs:
        if git(root, "check-ref-format", ref, codes=(0, 1))[0]:
            break
        code, out = git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}", codes=(0, 1))
        if not code:
            return Tip(step, branch, oid(out), ref)
    raise click.ClickException(f"Missing local ref for {ascii(branch)}. Refresh refs or check the branch name.")


def current(batch: Batch) -> bool:
    for tip in (batch.base, *batch.tips):
        code, out = git(batch.root, "rev-parse", "--verify", "--quiet", tip.ref, codes=(0, 1))
        if code or oid(out) != tip.sha:
            return False
    return True


def _scratch(batch: Batch, folder: Path) -> None:
    obj = git(batch.root, "rev-parse", "--path-format=absolute", "--git-path", "objects")[1].removesuffix(b"\n")
    if not os.path.isabs(obj) or b"\n" in obj or b"\r" in obj:
        raise click.ClickException("Unsupported Git object directory")
    fmt = "sha256" if len(batch.base.sha) == 64 else "sha1"
    git(folder, "init", "--quiet", "--template=", "--object-format=" + fmt)
    (folder / ".git/objects/info/alternates").write_bytes(obj + b"\n")


def _merge(folder: Path, left: str, right: str) -> tuple[str, list[str]]:
    code, output = git(folder, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", left, right, codes=(0, 1))
    tree, *names = output.split(b"\0")
    paths = [os.fsdecode(name) for name in names if name]
    if bool(code) != bool(paths):
        raise click.ClickException("Inconclusive merge-tree response. Use Git 2.38 or newer.")
    return oid(tree), paths


def _commit(folder: Path, tree: str, left: str, right: str) -> str:
    return oid(git(folder, "commit-tree", tree, "-p", left, "-p", right, "-m", "Local rehearsal")[1])


def _paths(folder: Path, left: str, right: str) -> set[str]:
    raw = git(folder, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z", left, right, "--")[1]
    return {os.fsdecode(p) for p in raw.split(b"\0") if p}


def _test(folder: Path, base: str, head: str, limit: int) -> dict:
    """Only with explicit trust. Keep output out of worker messages. A timeout ends the process group."""
    blob = git(folder, "ls-tree", head, "--", CHECK_SCRIPT)[1]
    if not blob.startswith((b"100644 blob ", b"100755 blob ")):
        return {"state": "unavailable", "detail": f"Requires {CHECK_SCRIPT} in the combined checkout"}
    git(folder, "checkout", "--quiet", "--detach", head)
    env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ}
    env.update(
        TLDRACK_REHEARSAL_ROOT=str(folder.resolve()),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
    )
    with tempfile.TemporaryFile() as log:
        try:
            with subprocess.Popen(
                [sys.executable, "-I", CHECK_SCRIPT, base],
                cwd=folder,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            ) as process:
                try:
                    status = process.wait(timeout=limit)
                except BaseException:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    raise
        except subprocess.TimeoutExpired:
            return {"state": "timeout", "detail": f"Exceeded {limit} seconds"}
        except OSError as exc:
            return {"state": "unavailable", "detail": type(exc).__name__}
        log.seek(max(0, log.tell() - 1800))
        return {
            "state": "passed" if status == 0 else "no tests" if status == 3 else "failed",
            "exit": status,
            "detail": log.read().decode(errors="replace").strip(),
        }


def rehearse(batch: Batch, *, affected: bool = False, timeout: int = TEST_TIMEOUT) -> dict:
    if not 1 <= len(batch.tips) <= MAX_BRANCHES:
        raise click.ClickException(f"Choose 1 to {MAX_BRANCHES} branches")
    if len({t.branch for t in batch.tips}) != len(batch.tips):
        raise click.ClickException("A branch occurs twice")
    base = batch.base.sha
    rows: list[dict] = []
    accepted: list[tuple[Tip, set[str]]] = []
    head = base
    with tempfile.TemporaryDirectory(prefix="rack-rehearsal-") as tmp:
        folder = Path(tmp)
        _scratch(batch, folder)
        pending = []
        for tip in batch.tips:
            row: dict = {"step": tip.step, "branch": tip.branch, "sha": tip.sha}
            rows.append(row)
            if git(folder, "merge-base", "--is-ancestor", tip.sha, base, codes=(0, 1))[0] == 0:
                row.update(state="included")
                continue
            fork = oid(git(folder, "merge-base", base, tip.sha)[1])
            paths = _paths(folder, fork, tip.sha)
            row.update(files=len(paths))
            pending.append((tip, paths, row))

        # Prefer independent, small changes. This is a reproducible order, not a promise of a maximum subset.
        def priority(item: tuple[Tip, set[str], dict]) -> tuple[int, int, str]:
            tip, touched, _ = item
            return sum(bool(touched & other) for _, other, _ in pending), len(touched), tip.branch

        for tip, paths, row in sorted(pending, key=priority):
            tree, conflicts = _merge(folder, head, tip.sha)
            if conflicts:
                base_conflicts = _merge(folder, base, tip.sha)[1] if head != base else conflicts
                peers = []
                # Compare with each earlier change on the same base, not with its pre-rebase ancestor.
                if not base_conflicts:
                    for earlier, touched in accepted:
                        if paths.isdisjoint(touched) and touched.isdisjoint(conflicts):
                            continue
                        other_tree, blocked = _merge(folder, base, earlier.sha)
                        if not blocked:
                            other = _commit(folder, other_tree, base, earlier.sha)
                            pair = _merge(folder, other, tip.sha)[1]
                            if pair:
                                peers.append({"step": earlier.step, "paths": pair})
                row.update(state="conflict", paths=conflicts, base_paths=base_conflicts, peers=peers)
                continue
            if not git(folder, "merge-base", "--is-ancestor", tip.sha, head, codes=(0, 1))[0]:
                row.update(state="included")
                continue
            head = _commit(folder, tree, head, tip.sha)
            row.update(state="clean")
            accepted.append((tip, paths))

        conflicted = any(r["state"] == "conflict" for r in rows)
        tests = {"state": "not requested"}
        whitespace = {"state": "blocked"}
        if not conflicted:
            code, out = git(folder, "diff", "--check", base, head, "--", codes=(0, 2))
            whitespace = {"state": "failed" if code else "passed", "detail": out[:1200].decode(errors="replace").strip()}
        if affected:
            if conflicted or not current(batch):
                tests = {"state": "blocked"}
            elif not accepted:
                tests = {"state": "unchanged"}
            else:
                tests = _test(folder, base, head, timeout)
        stale = not current(batch)
        ok = (
            not stale
            and not conflicted
            and whitespace["state"] == "passed"
            and tests["state"] in ("passed", "not requested", "unchanged", "no tests")
        )
        return {
            "ok": ok,
            "run": batch.run,
            "base": batch.base.ref,
            "revision": base,
            "stale": stale,
            "order": [t.step for t, _ in accepted],
            "branches": rows,
            "whitespace": whitespace,
            "tests": tests,
        }


def describe(report: dict) -> str:
    def quoted(value: str) -> str:
        return json.dumps(value, ensure_ascii=True)

    verdict = "STALE" if report["stale"] else "PASS" if report["ok"] else "BLOCKED"
    lines = [f"{verdict} · committed tips only · {quoted(report['base'])} @ {report['revision'][:10]}"]
    by_id = {r["step"]: r for r in report["branches"]}
    order = [quoted(by_id[step]["branch"]) for step in report["order"]]
    lines.append("Clean order · " + (" → ".join(order) or "none"))
    for row in report["branches"]:
        label = f"{quoted(row['step'])} {quoted(row['branch'])} @ {row['sha'][:10]}"
        if row["state"] == "conflict":
            peers = [quoted(peer["step"]) for peer in row["peers"]]
            against = "base" if row["base_paths"] else ", ".join(peers) or "combined changes"
            lines.append(f"CONFLICT · {label} with {against}")
            lines.extend("  " + quoted(path) for path in row["paths"])
        else:
            lines.append(f"{row['state']} · {label}")
    for name in ("whitespace", "tests"):
        check = report[name]
        lines.append(f"{name} · {check['state']}" + (" " + quoted(check["detail"]) if check.get("detail") else ""))
    for notice in report.get("notifications", []):
        lines.append(f"{quoted(notice['step'])} · {quoted(notice['outcome'])}")
    return "\n".join(lines)
