"""Who merges a LEAD step's pull request: the operator, or the bridge on the operator's standing word.

THE FLOOR STAYS WHERE IT WAS: a lead never merges, pushes or deploys. Its shell cannot (the agent CLI
refuses the push), and no `tldrack lead` verb is a merge. Before this file that left one gap: a step with
`--after` waits for its dependency's PR to MERGE, only the operator could merge it, and nothing on the
rack said a human was needed. The lead went quiet and the run sat (2026-11-27).

── ONE POLICY, TWO VALUES ────────────────────────────────────────────────────
- `get-approval` (the default; what every run did before): the operator merges. The moment a PR waits
  only on that, the BRIDGE says so: one inbox item per PR (`merge PR #N: <title>`, with a MERGE button),
  one push, and the lead's row reads as asking a question until the last such PR merges. Pressing MERGE
  is an inbox answer (decision_secret.py), and the bridge then carries the merge out.
- `auto-merge`: the bridge merges a step's PR once its LEAD has reviewed it, which the lead says with
  `lead close`. The close runs every check it always ran, plus CI passing or none; the bridge merges,
  then closes the worker.

Either way the merge is the bridge's `gh pr merge --match-head-commit <the reviewed head>`: a PR that
moved after the review, or that does not merge cleanly, is refused by the host and never forced. The
lead is told (`merge_refused`) and has the worker rebase. Only a PR the run's own task group holds is
ever merged, and nothing else on the floor moves: no deploy, no push to the base.

── WHAT COUNTS AS THE APPROVAL ───────────────────────────────────────────────
The stored policy, and a MERGE press in the operator's inbox. Both arrive through routes that demand
the per-launch decision secret from a browser; no CLI verb sets either. A worker's words, a PR body
and a Laya ✅ are evidence, never authorization, in both modes. The record of who set the policy and
when is the standing authorization an `auto-merge` cites on every merge it makes.

── LIVE, UNLIKE THE MODEL PAIR ───────────────────────────────────────────────
The policy is read at the moment a merge is decided and never frozen into a run (lead/models.py freezes
its pair, because a model cannot change under a running session). The operator flips it mid-run, from
the chip beside a lead pane's MODE selector, and the next decision obeys it. `lead status` prints the
policy on every wake, so the lead knows which rules it is under without guessing.

`~/.local/state/tldrack/lead-merge-policy.json` (env `TLDRACK_LEAD_MERGE_POLICY_PATH`). Tolerant load: a
missing or malformed file is `get-approval`, never a refusal and never a merge. `method` (`merge`,
`squash` or `rebase`; default `merge`) is the one key set by hand: it must be a method the repository
allows.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from tldrack import paths
from tldrack.atomic_store import atomic_write
from tldrack.lead.close import delivered

PATH_ENV = "TLDRACK_LEAD_MERGE_POLICY_PATH"
FILE_NAME = "lead-merge-policy.json"
GET_APPROVAL = "get-approval"
AUTO_MERGE = "auto-merge"
POLICIES = (GET_APPROVAL, AUTO_MERGE)
DEFAULT_POLICY = GET_APPROVAL
METHODS = ("merge", "squash", "rebase")
DEFAULT_METHOD = "merge"
#: The inbox source of a merge item, and its two answers. MERGE is the only one that merges.
SOURCE = "merge"
MERGE = "MERGE"
NOT_NOW = "NOT NOW"
#: A step's CI readings under which its PR may merge with no person looking.
CI_OK = ("passing", "none")
PR_URL_RE = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/(\d+)")
SHA_RE = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
KEY_HEAD_CHARS = 12
GH_TIMEOUT = 90
GH_PROBE_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin")


def resolve_merge_policy_path() -> Path:
    env = os.environ.get(PATH_ENV)
    return Path(env) if env else paths.state_file(FILE_NAME)


class MergePolicy:
    """The standing policy. `get()` whenever a merge is decided; `set()` from the operator's chip."""

    def __init__(self, path: Path | None = None, *, clock: Callable[[], float] = time.time) -> None:
        self._path = path or resolve_merge_policy_path()
        self._clock = clock
        self._lock = threading.Lock()

    def get(self) -> dict[str, Any]:
        """`{policy, method, set_by, set_at}`. Anything unreadable is the default, set by nobody."""
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        raw = raw if isinstance(raw, Mapping) else {}
        policy = raw.get("policy") if raw.get("policy") in POLICIES else DEFAULT_POLICY
        known = policy == raw.get("policy")
        at = raw.get("set_at")
        return {
            "policy": policy,
            "method": raw.get("method") if raw.get("method") in METHODS else DEFAULT_METHOD,
            "set_by": raw.get("set_by") if known and isinstance(raw.get("set_by"), str) else None,
            "set_at": at if known and isinstance(at, (int, float)) and not isinstance(at, bool) else None,
        }

    def policy(self) -> str:
        return self.get()["policy"]

    def view(self) -> dict:
        """The `/lead/state` `merge_policy` block: the record, the default and the choices."""
        return {**self.get(), "default": DEFAULT_POLICY, "choices": list(POLICIES)}

    def set(self, policy: object, by: str | None) -> dict[str, Any]:
        """Store the policy with who set it and when. Raises ValueError for anything but the two values."""
        if policy not in POLICIES:
            raise ValueError(f"the merge policy is one of: {', '.join(POLICIES)}")
        with self._lock:
            record = {"policy": policy, "method": self.get()["method"], "set_by": by or "the operator", "set_at": self._clock()}
            atomic_write(self._path, json.dumps(record, indent=2) + "\n", "the LEAD merge policy")
        return self.get()


def authority(record: Mapping[str, Any]) -> str:
    """The standing authorization an auto-merge cites: who set the policy, and when."""
    at = record.get("set_at")
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(at)) if isinstance(at, (int, float)) else "an unknown time"
    return f"{AUTO_MERGE}, set by {record.get('set_by') or 'the operator'} at {when}"


def policy_line(record: Mapping[str, Any]) -> str:
    """`lead status`'s line: which rules the lead is under right now."""
    if record.get("policy") == AUTO_MERGE:
        return (
            f"merges: {authority(record)}. You still never merge: `tldrack lead close <step>` makes the BRIDGE "
            "merge the step's PR (every close check, and CI passing or none), then closes the worker. A PR that "
            "does not merge cleanly is not forced: tell the worker to rebase."
        )
    return (
        f"merges: {GET_APPROVAL}. Only the operator merges, from the inbox's MERGE button. A step you closed "
        "waits there; the rack already tells the operator. Never merge, and never ask for it in a pane."
    )


# ── which PRs wait on a merge (pure) ────────────────────────────────────────────


def open_pr(worker: Mapping[str, Any] | None) -> bool:
    """A PR the run's task group holds that has neither closed nor been delivered. Delivered is close.py's
    one meaning of merged (§ DELIVERED): work the harbor landed has nothing left to merge, even while
    GitHub still calls its PR open."""
    worker = worker or {}
    return (
        bool(PR_URL_RE.fullmatch(str(worker.get("pr_url") or "")))
        and worker.get("pr_state") != "closed"
        and not delivered(worker)
    )


def reviewed_head(worker: Mapping[str, Any]) -> str | None:
    """The commit a merge may carry: the worker's claimed head, when the open PR carries exactly it."""
    head = worker.get("head")
    if not isinstance(head, str) or not SHA_RE.fullmatch(head) or worker.get("pr_head") not in (None, head):
        return None
    return head


def merge_key(run_id: str, step_id: str, head: str) -> str:
    """The inbox key of one PR at one head. A new head is a new item: an approval never follows a push."""
    return f"M-{run_id}.{step_id}.{head[:KEY_HEAD_CHARS]}"


def waiting_merges(run_id: str, steps: Sequence[Mapping[str, Any]], workers: Mapping[str, Mapping[str, Any]]) -> list[dict]:
    """Every PR of the run that waits ONLY on a merge, oldest step first:
    `{key, step_id, reviewed, pr_url, number, head, title, ci, blocks}`.

    Two ways in. REVIEWED: its step is `closed`, which is the lead saying it reviewed the PR. A
    DEPENDENCY: a pending step's `--after` is unmet only by steps whose PRs are open, published or
    closed, with CI passing or none. `blocks` names the pending steps that wait on it."""
    by_id = {s["step_id"]: s for s in steps}

    def worker_of(step: Mapping[str, Any]) -> Mapping[str, Any]:
        return workers.get(step.get("branch") or "") or {}

    def mergeable(step: Mapping[str, Any] | None) -> bool:
        if step is None or step["kind"] != "change" or step["state"] not in ("published", "closed"):
            return False
        worker = worker_of(step)
        return open_pr(worker) and reviewed_head(worker) is not None

    def met(dep: str) -> bool:
        other = by_id.get(dep)
        if other is None:
            return False
        if other["kind"] == "change":
            return delivered(worker_of(other))
        return other["state"] == "closed"

    blocks: dict[str, list[str]] = {}
    for step in steps:
        if step["state"] != "pending" or not step["after"]:
            continue
        unmet = [dep for dep in step["after"] if not met(dep)]
        if unmet and all(mergeable(by_id.get(dep)) and worker_of(by_id[dep]).get("ci") in CI_OK for dep in unmet):
            for dep in unmet:
                blocks.setdefault(dep, []).append(step["step_id"])
    out = []
    for step in steps:
        reviewed = step["state"] == "closed" and mergeable(step)
        if not reviewed and step["step_id"] not in blocks:
            continue
        worker = worker_of(step)
        head = reviewed_head(worker)
        match = PR_URL_RE.fullmatch(worker["pr_url"])
        assert head is not None and match is not None  # `mergeable` proved both
        out.append(
            {
                "key": merge_key(run_id, step["step_id"], head),
                "step_id": step["step_id"],
                "reviewed": reviewed,
                "pr_url": worker["pr_url"],
                "number": int(match.group(1)),
                "head": head,
                "title": str(worker.get("title") or step["title"]),
                "ci": worker.get("ci"),
                "blocks": blocks.get(step["step_id"], []),
            }
        )
    return out


# ── the merge itself ────────────────────────────────────────────────────────────

Runner = Callable[..., Any]


def find_gh() -> str | None:
    """`gh`, on PATH or where a package manager puts it (a supervisor's PATH may hold neither)."""
    found = shutil.which("gh")
    if found:
        return found
    return next((str(Path(d) / "gh") for d in GH_PROBE_DIRS if (Path(d) / "gh").is_file()), None)


def gh_merge(
    url: str, head: str, cwd: str, method: str = DEFAULT_METHOD, *, run: Runner = subprocess.run, gh: str | None = None
) -> tuple[bool, str]:
    """Merge one pull request at exactly `head`. `(True, "")`, or `(False, why)`: the host's own refusal
    (conflicts, a moved head, a required check), a missing `gh`, or a timeout. Never forced: no `--admin`,
    no `--auto`, and the branch is left for the harbor's CLEAN."""
    if not PR_URL_RE.fullmatch(url) or not SHA_RE.fullmatch(head) or method not in METHODS:
        return False, "not a pull request this bridge can merge"
    binary = gh or find_gh()
    if binary is None:
        return False, "the GitHub CLI (gh) is not installed"
    argv = [binary, "pr", "merge", url, f"--{method}", "--match-head-commit", head]
    try:
        done = run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT,
            check=False,
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        return False, f"gh pr merge did not finish ({type(err).__name__})"
    if done.returncode == 0:
        return True, ""
    return False, " ".join((done.stderr or done.stdout or "gh pr merge failed").split())[:300]
