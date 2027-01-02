"""Checks on one committed revision. Only the plan CLI runs them, including during LEAD reconciliation.

A plan supplies data, never a command, a repository, an expression, a host or a revision. File checks read
regular blobs by id with no working tree, filters or symlink traversal. GitHub checks ask for one page of
latest results on the checkout's own origin. An incomplete page or a second GitHub Actions run with the
same name is inconclusive. Only the check ids go into a plan, in order, never logs or response text.

A preview is disposable. The locked tick evaluates the current list again. LEAD uses the PR head it proved
merged (CI usually ran there, not on a squash); hand ticks use the working checkout's HEAD and refuse a
concurrent move. The resulting evidence identifies a historical fact, not a promise about later commits.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from voidcraft_world_bridge.shape import typed

from tldrack import checkouts, plan_doc
from tldrack.lead.merge import run_gh
from tldrack.plan_doc import PlanError

_SHA = re.compile(r"[a-f0-9]{40}")
_ORIGIN = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w-]+/[\w.-]+?)(?:\.git)?", re.ASCII)
MAX_BLOB = 1024 * 1024


def _git(root: Path, *args: str) -> bytes:
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "--literal-pathspecs", *args],
            cwd=root,
            capture_output=True,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        raise PlanError(f"cannot verify the commit ({type(err).__name__})") from err
    if result.returncode:
        raise PlanError(f"git {args[0]} failed. Check the plan's checkout and that the commit is available locally")
    return result.stdout


def _revision(root: Path, revision: str | None) -> str:
    if revision is not None and (not isinstance(revision, str) or not _SHA.fullmatch(revision)):
        raise PlanError("verification needs a full commit id")
    actual = _git(root, "rev-parse", "--verify", (revision or "HEAD") + "^{commit}").decode("ascii", "replace").strip()
    if not _SHA.fullmatch(actual) or (revision and actual != revision):
        raise PlanError("cannot confirm the requested commit")
    return actual


def _file_error(root: Path, sha: str, check: dict) -> str | None:
    path = check["path"]
    entry = _git(root, "ls-tree", "-lz", sha, "--", path)
    data, _, name = entry.partition(b"\t")
    if name != path.encode() + b"\0" or not data.startswith((b"100644 blob ", b"100755 blob ")):
        return "expected a committed regular file"
    if check["kind"] == "contains":
        _, _, oid, size = data.split()
        if int(size) > MAX_BLOB:
            return "content check exceeds 1 MiB"
        if check["text"].encode() not in _git(root, "cat-file", "blob", oid.decode("ascii")):
            return "literal text missing"
    return None


def _actions(root: Path, sha: str) -> list[dict]:
    remote = _git(root, "config", "--local", "--get", "remote.origin.url").decode("ascii", "replace").strip()
    match = _ORIGIN.fullmatch(remote)
    if not match or match[1].split("/")[1] in (".", ".."):
        raise PlanError("a GitHub check needs a github.com origin")
    url = f"repos/{match[1]}/commits/{sha}/check-runs?filter=latest&per_page=100"
    code, body = run_gh(["gh", "api", "--hostname", "github.com", url], timeout=10)
    if code:
        raise PlanError("GitHub check runs unavailable. Check gh access and retry")
    try:
        result = typed(json.loads(body), dict, {})
    except (ValueError, RecursionError) as err:
        raise PlanError("unreadable GitHub check runs") from err
    rows = typed(result.get("check_runs"), list, None)
    if rows is None or type(result.get("total_count")) is not int or result["total_count"] != len(rows):
        raise PlanError("incomplete GitHub results. Expected all check runs in one page")
    return [typed(row, dict, {}) for row in rows]


def _passed_run(rows: list[dict], name: str, sha: str) -> str | None:
    found = [r for r in rows if r.get("name") == name and typed(r.get("app"), dict, {}).get("slug") == "github-actions"]
    if len(found) != 1:
        return None
    run = found[0]
    if run.get("head_sha") != sha or run.get("status") != "completed" or run.get("conclusion") != "success":
        return None
    number = run.get("id")
    return str(number) if type(number) is int and 0 < number < 10**20 else None


def evaluate(directory: Path, step: dict, revision: str | None = None) -> dict:
    if not step.get("checks"):
        raise PlanError(f"{step['id']} has no checks")
    checkout = checkouts.checkout_root(str(directory.resolve()))
    if checkout is None:
        raise PlanError("a checked plan must be in a git checkout")
    working = checkouts.checkout_root(str(Path.cwd()))
    if working and checkouts.repo_identity(working) == checkouts.repo_identity(checkout):
        checkout = working
    root = Path(checkout)
    sha = _revision(root, revision)
    actions = None
    unavailable = None
    results = []
    for check in step["checks"]:
        if check["kind"] == "github":
            if actions is None:
                try:
                    actions = _actions(root, sha)
                except PlanError as err:
                    actions, unavailable = [], str(err)
            run = _passed_run(actions, check["name"], sha)
            error = None if run else unavailable or "expected one successful GitHub Actions run on this commit"
        else:
            run = None
            error = _file_error(root, sha, check)
        results.append({"kind": check["kind"], "target": check.get("name") or check.get("path"), "error": error, "run": run})
    if revision is None and sha != _revision(root, None):
        raise PlanError("HEAD moved during verification. Retry at the new revision")
    previous = ((step.get("done") or {}).get("evidence") or {}).get("revision")
    return {"revision": sha, "recorded": previous, "results": results, "ok": all(r["error"] is None for r in results)}


def lines(report: dict) -> list[str]:
    return [
        f"{i}. {r['kind']} {r['target']} · {r['error'] or 'passed'}" + (f" (run {r['run']})" if r["run"] else "")
        for i, r in enumerate(report["results"], 1)
    ]


def require(directory: Path, step: dict, revision: str | None = None) -> dict:
    report = evaluate(directory, step, revision)
    if not report["ok"]:
        raise PlanError(f"checks failed at {report['revision']}: " + " · ".join(lines(report)))
    return {
        "revision": report["revision"],
        "criteria": plan_doc.criteria_digest(step),
        "runs": [r["run"] for r in report["results"] if r["run"]],
    }
