"""Durable parent-owned batches. Explicit milestones, never terminal-idle inference.

A sealed membership prevents the first fast worker from releasing an unfinished launch.
SQLite commits precede side effects; PR jobs pin a validated commit and never sweep dirty
files. A restart retries only interrupted publication, using GitHub's exact-head lookup.

── Two modes, each defaulting to the original batch ──────────────────────────
`membership`: `fixed` (every lane named at create, 1–32) or `open` (grown by
`join`). `release`: `batch` (`releasable`) or `each` (`publishable`, `follow_up_due`).
A stored group without the keys reads as `fixed` / `batch`, and behaves as before.
Which caller uses which mode, and why: owned by plugins/worktree/README.md § Parent task groups — see the
note there.

── Delivered: its own PR merged, OR its branch landed ─────────────────────────
A worker's work can reach the base without its own PR: the lanes of one build can
merge through ONE combined pull request. Until 2026-11-14 every such lane read
`blocked` with no PR while the harbor said it had landed. So `delivered` is either fact.
`landing` is stamped once, by `reconcile_landing`, from the harbor's verdict
(`landing.work_landed`: a fresh branch with nothing of its own never counts), and
like a merge it is final: the worker counts 100%, is never a blocker, its report
freezes, and nothing publishes it again, so resuming a paused group cannot open a
PR for work already on the base. Final also means a tree CLEANUP removed later
cannot send its group back to `blocked`.

── Own work: what the worker committed after its `start_sha` ──────────────────
The harbor's verdict is about every commit the BASE lacks, and the base it measures
against is the checkout's local branch. A worker branch is cut from `origin/<base>`,
so when the operator merges on the host and pulls later, a branch seconds old holds
commits the local base lacks, every one of them a merged PR's: the verdict read
`{how: "commits"}` and the worker was stamped before its agent had typed a word.
Five of five workers spawned after a run's first merges, 2026-11-27; each one's
`ready` was then refused for good ("publication is already claimed").
So a stamp also needs a commit of the worker's OWN (`own_work`): the judged tip is
not its `launch_base`, and `launch_base..tip` is not empty. Zero own commits is never
landed, whatever the base; a tip nobody can read stamps nothing. The stamp keeps the
tip it proved (`oid`), which is what lets two things undo it:
- a later `ready` whose tested head is NOT that tip (`report`): the worker committed
  after the stamp, and a worker reporting real commits beats a sweep's inference. The
  stamp moves to `landing_overruled` and the worker publishes like any other.
- `repair_landing`, for the stamps made before 2026-11-28, which carry no `oid`: each
  is judged once more against the live sweep and kept (it gains its `oid`), kept as
  unverifiable (`kept`: the branch is gone, so nothing can say), or removed
  (`landing_repaired` records what was there).
"""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from pathlib import Path

from worktree.names import validate_branch, validate_existing_branch, session_name_for

STAGES = {"queued": 0, "research": 20, "implement": 50, "validate": 80, "ready": 100, "blocked": 0, "failed": 0}
SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
SESSION = re.compile(r"[A-Za-z0-9_-]{1,200}")
MEMBERSHIPS = ("fixed", "open")
RELEASES = ("batch", "each")
FIXED_MAX_WORKERS = 32
OPEN_MAX_WORKERS = 64
#: A LEAD group keeps every change branch for the run's lifetime (bridge/tldrack/lead/runs.py `step_limit`).
EACH_MAX_WORKERS = 800
#: A PR the runner no longer follows (no follow-up push, no CI read).
PR_FINISHED = ("merged", "closed")


class TaskGroupConflict(ValueError):
    """A well-formed request this group's mode refuses (the route's 409)."""


def membership_of(group: dict) -> str:
    return group.get("membership", "fixed")


def release_of(group: dict) -> str:
    return group.get("release", "batch")


def launch_base(group: dict, worker: dict) -> str:
    """The commit a worker's branch was cut from: its own when it joined later, else the group's."""
    return worker.get("start_sha") or group["start_sha"]


#: `(launch base, tip) -> does tip hold a commit launch base lacks?`; None when git could not say.
OwnWork = Callable[[str, str], "bool | None"]


def own_work(group: dict, worker: dict, tip: object, counted: OwnWork | None = None) -> bool | None:
    """Does `tip` hold a commit this worker made (the module's note, § Own work)? False for the commit
    its branch was cut from; None when the tip is unknown or git could not count. Without `counted`
    (a caller with no repository) any other tip is taken as work."""
    if not isinstance(tip, str) or not SHA.fullmatch(tip):
        return None
    start = launch_base(group, worker)
    if tip == start:
        return False
    return counted(start, tip) if counted is not None else True


def needs_repair(worker: dict) -> bool:
    """A stamp from before stamps kept their tip, not yet re-judged (`TaskGroups.repair_landing`)."""
    stamp = worker.get("landing") or {}
    return bool(stamp) and not stamp.get("oid") and not stamp.get("kept")


def outruns_landing(group: dict, worker: dict, body: dict) -> bool:
    """Is this `ready` a tested head the worker's landing stamp did not prove? Only then does a report
    undo a stamp (§ Own work). A merged PR, a publication in flight and a stamp that keeps no tip stay final."""
    stamp = worker.get("landing") or {}
    head = body.get("head")
    return (
        body.get("stage") == "ready"
        and worker["pr_status"] != "opening"
        and worker.get("pr_state") != "merged"
        and bool(stamp.get("oid"))
        and head not in (stamp["oid"], launch_base(group, worker))
    )


def delivered(worker: dict) -> bool:
    """Its own PR merged, or its branch landed (the module's note owns why either counts)."""
    return worker.get("pr_state") == "merged" or bool(worker.get("landing"))


def summary(group: dict) -> dict:
    workers = group["workers"]
    blockers = sum(not delivered(w) and (w["stage"] in ("blocked", "failed") or bool(w.get("error"))) for w in workers)
    ready = sum(w["stage"] == "ready" for w in workers)
    opened = sum(bool(w.get("pr_url")) for w in workers)

    complete = all(delivered(w) or (w["stage"] == "ready" and w.get("pr_url")) for w in workers)
    # An open group starts empty; "all of nothing" is neither ready nor complete.
    percent = sum(100 if delivered(w) else STAGES[w["stage"]] for w in workers) // len(workers) if workers else 0
    return {
        **group,
        "percent": percent,
        "total": len(workers),
        "ready": ready,
        "opened": opened,
        "blockers": blockers,
        "phase": "working"
        if not workers
        else "blocked"
        if blockers
        else "complete"
        if complete
        else "opening"
        if any(w.get("pr_status") == "opening" for w in workers)
        else "ready"
        if all(delivered(w) or w["stage"] == "ready" for w in workers)
        else "working",
    }


def new_member(lane: object, members: list[dict]) -> dict:
    """One worker record, validated against the lanes already in its group."""
    branch = lane.get("branch") if isinstance(lane, dict) else None
    error = validate_branch(branch)
    if error:
        raise ValueError(error)
    session = session_name_for(branch)
    if any(w["session"] == session for w in members):
        raise ValueError("worker branches must have distinct session names")
    publication = lane.get("publication_branch", branch)
    approved = [w.get("approved_publication_branch", w["branch"]) for w in members]
    if validate_branch(publication) or publication in approved:
        raise ValueError("publication branches must be valid and distinct")
    if {branch, publication} & _lane_names(members):
        raise ValueError("worker and publication branches cannot overlap other lanes")
    worker = {
        "branch": branch,
        "session": session,
        "stage": "queued",
        "note": "",
        "head": None,
        "pr_url": None,
        "pr_status": "pending",
        "error": None,
        "approved_publication_branch": publication,
    }
    start = lane.get("start_sha")
    if start is not None:
        if not isinstance(start, str) or not SHA.fullmatch(start):
            raise ValueError("start_sha must be the full commit the worker branch was cut from")
        worker["start_sha"] = start
    return worker


def open_worker_limit(release: str) -> int:
    return EACH_MAX_WORKERS if release == "each" else OPEN_MAX_WORKERS


def checked_base(base: object) -> str:
    error = validate_existing_branch(base)
    if error or not isinstance(base, str) or base != base.strip() or base == "HEAD":
        raise ValueError(error or "base must be a branch name")
    return base


def rebase_group(group: dict, base: object) -> None:
    """Move what the group's pull requests open against, while it has none. A closed, unmerged PR holds nothing. A
    publication that failed was judged against the old base, so it is tried again. Why the first PR fixes the base:
    owned by bridge/tldrack/lead/base.py — see the note there."""
    target = checked_base(base)
    if group.get("base") == target:
        return
    for worker in group["workers"]:
        if worker["pr_status"] == "opening":
            raise TaskGroupConflict(f"{worker['branch']} is being published right now")
        if delivered(worker) or (worker.get("pr_url") and worker.get("pr_state") != "closed"):
            what = worker.get("pr_url") or "work that landed"
            raise TaskGroupConflict(f"{worker['branch']} already has {what} on {group.get('base') or 'the old base'}")
    group["base"] = target
    for worker in group["workers"]:
        if first_publication_failed(worker):
            worker.update(error=None, pr_status="pending")


def first_publication_failed(worker: dict) -> bool:
    """It failed before it had a pull request, and its work is still wanted: a base move and a RETRY try it again."""
    return bool(worker.get("error")) and not worker.get("pr_url") and not worker.get("withdrawn")


def withdraw(group: dict, branch: object) -> None:
    """The caller gave this worker's work up (a LEAD step that was abandoned): nothing of it is published from now on.
    The group cannot tell by itself, since a worker that was given up looks like one whose publication failed or is
    paused. It is final. In a batch the others' release waits for every member, so one cannot be taken out of it."""
    if release_of(group) != "each":
        raise TaskGroupConflict("this task group publishes its workers together; none can be withdrawn")
    worker = next((w for w in group["workers"] if w["branch"] == branch), None)
    if worker is None:
        raise ValueError("branch is not a member of this group")
    worker["withdrawn"] = True


def new_group(body: dict, parent: dict) -> dict:
    membership = body.get("membership", "fixed")
    if membership not in MEMBERSHIPS:
        raise ValueError('membership must be "fixed" or "open"')
    release = body.get("release", "batch")
    if release not in RELEASES:
        raise ValueError('release must be "batch" or "each"')
    lanes = body.get("workers", [] if membership == "open" else None)
    if membership == "fixed" and (not isinstance(lanes, list) or not 1 <= len(lanes) <= FIXED_MAX_WORKERS):
        raise ValueError(f"workers must contain 1–{FIXED_MAX_WORKERS} fixed members")
    limit = open_worker_limit(release)
    if membership == "open" and (not isinstance(lanes, list) or len(lanes) > limit):
        raise ValueError(f"an open group starts with 0–{limit} workers")
    label = body.get("label")
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 120:
        raise ValueError("label must contain 1–120 characters")
    start = body.get("start_sha")
    if not isinstance(start, str) or not SHA.fullmatch(start):
        raise ValueError("start_sha must be the full launch commit")
    auto = body.get("auto_pr", True)
    if not isinstance(auto, bool):
        raise ValueError("auto_pr must be boolean")
    if "base" in body:
        checked_base(body["base"])
    workers: list[dict] = []
    for lane in lanes:
        workers.append(new_member(lane, workers))
    return {
        "id": str(uuid.uuid4()),
        "label": label.strip(),
        "parent_id": parent["parent_id"],
        "parent_session": parent["parent_name"],
        "start_sha": start,
        "auto_pr": auto,
        **({"base": body["base"]} if "base" in body else {}),
        "membership": membership,
        "release": release,
        "sealed": False,
        "workers": workers,
        "updated_at": time.time(),
    }


def _lane_names(workers: list[dict]) -> set[str]:
    return {name for w in workers for name in (w["branch"], w.get("approved_publication_branch", w["branch"]))}


#: What the page of a LEAD draws of a worker's record, or works out from it: the bridge joins these onto `/lead/state`
#: (its `lead/runs.py` overlays, `lead/service.py` `state_view`).
LED_FIELDS = ("branch", "stage", "head", "pr_url", "pr_state", "pr_head", "ci", "ci_head")


def led_view(group: dict) -> list[tuple]:
    return [tuple(worker.get(field) for field in LED_FIELDS) for worker in group["workers"]]


class TaskGroups:
    """`led`: called after the commit of a change that moved a `LED_FIELDS` value, with no lock of the database held."""

    def __init__(self, path: Path, led: Callable[[], None] = lambda: None):
        self.path = path
        self.lock = threading.RLock()
        self._led = led

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("CREATE TABLE IF NOT EXISTS groups (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
        return db

    def list(self) -> list[dict]:
        with self.lock, closing(self._connect()) as db, db:
            return [summary(json.loads(row[0])) for row in db.execute("SELECT body FROM groups ORDER BY rowid")]

    def views(self) -> list[dict]:
        # PR prose is stored for publication, not resent with every rack poll.
        return [{**g, "workers": [{k: v for k, v in w.items() if k != "body"} for w in g["workers"]]} for g in self.list()]

    def reconcile_prs(self, prs: dict, base: str, fetched_at: float | None = None):
        """Reuse the harbor's GitHub index, including manual publication and merges.

        Match only an explicit publication branch or the worker's reserved namespace.
        A merge completes delivery, not an invented visual-validation report. Missing,
        ambiguous, closed, wrong-base or mismatched-head records never imply completion.

        A worker the runner's own PR read saw CLOSED is not revived by an index older
        than that read (`fetched_at`, wall clock): the stale `open` row would flip it
        back every tick until the index refreshed. A newer index that shows it reopened does.
        """
        for group in self.list():

            def update(current):
                for worker in current["workers"]:
                    if worker.get("pr_state") == "merged" or worker["pr_status"] == "opening":
                        continue
                    if (
                        worker.get("pr_state") == "closed"
                        and worker.get("closed_seen_at")
                        and (fetched_at is None or fetched_at <= worker["closed_seen_at"])
                    ):
                        continue
                    explicit = worker.get("publication_branch")
                    if explicit == worker["branch"] and not worker.get("pr_url"):
                        explicit = None
                    approved = worker.get("approved_publication_branch", worker["branch"])
                    prefix = f"pr/{current['id'][:8]}/{worker['session']}/"
                    candidates = [
                        (branch, row)
                        for branch, row in prs.items()
                        if (branch == explicit if explicit else branch == approved or branch.startswith(prefix))
                        and row.get("base_ref") == current.get("base", base)
                        and row.get("state") in ("open", "merged")
                        and not row.get("draft")
                        and row.get("url")
                        and SHA.fullmatch(str(row.get("head_oid", "")))
                    ]
                    if len(candidates) != 1:
                        continue
                    branch, row = candidates[0]
                    if worker.get("head") and worker["head"] != row["head_oid"]:
                        continue
                    worker.update(
                        publication_branch=branch,
                        pr_url=row["url"],
                        pr_status="open",
                        pr_state=row["state"],
                        pr_head=row["head_oid"],
                    )
                    if row["state"] == "merged":
                        worker["error"] = None

            self.change(group["id"], update, only_if_changed=True)

    def awaiting_delivery(self) -> bool:
        """Is any worker of any group still undelivered, or its stamp still to re-judge? The plugin asks
        before it pays for a landing sweep."""
        return any(not delivered(w) or needs_repair(w) for g in self.list() for w in g["workers"])

    def reconcile_landing(
        self,
        landings: dict[str, dict],
        base: str = "main",
        default_base: str = "main",
        *,
        counted: OwnWork | None = None,
    ):
        """Stamp `landing` on every undelivered worker whose branch, or the
        publication branch it prepared, is in `landings`: `{branch: {how, pr, oid}}`
        for each branch the harbor proved on the base (`landing.work_landed`),
        `oid` the tip it judged. A worker is stamped only for a commit of its OWN
        (`own_work`; `counted` asks git). Final once stamped, but for the two ways
        the module's note names. A publication in flight is left to finish; the
        next pass stamps it."""
        if not landings:
            return
        for group in self.list():
            if group.get("base", default_base) != base or all(delivered(w) for w in group["workers"]):
                continue

            def update(current):
                for worker in current["workers"]:
                    if delivered(worker) or worker["pr_status"] == "opening":
                        continue
                    names = (worker["branch"], worker.get("publication_branch"), worker.get("approved_publication_branch"))
                    found = next((name for name in names if name and landings.get(name)), None)
                    if found is None:
                        continue
                    landing = landings[found]
                    if not own_work(current, worker, landing.get("oid"), counted):
                        continue
                    worker.update(
                        landing={"how": landing.get("how"), "pr": landing.get("pr"), "branch": found, "oid": landing["oid"]},
                        error=None,
                    )

            self.change(group["id"], update, only_if_changed=True)

    def repair_landing(
        self,
        landings: dict[str, dict],
        verdicts: dict[str, bool | None],
        base: str = "main",
        default_base: str = "main",
        *,
        counted: OwnWork | None = None,
        clock: Callable[[], float] = time.time,
    ) -> Iterable[str]:
        """Re-judge, once, every stamp that keeps no tip (`needs_repair`; the module's note, § Own work).
        `verdicts` is the sweep's `landed` for every branch it was asked about (True, False, or None for
        "cannot say yet", which waits); `landings` as `reconcile_landing` takes them. Returns the
        branches whose stamp was removed."""
        removed: set[str] = set()
        for group in self.list():
            if group.get("base", default_base) != base or not any(needs_repair(w) for w in group["workers"]):
                continue

            def update(current):
                for worker in current["workers"]:
                    if not needs_repair(worker):
                        continue
                    stamp = worker["landing"]
                    name = stamp.get("branch") or worker["branch"]
                    if name not in verdicts:
                        stamp["kept"] = "branch gone"
                        continue
                    if verdicts[name] is None:
                        continue
                    landing = landings.get(name)
                    earned = own_work(current, worker, landing.get("oid"), counted) if landing else False
                    if earned is None:
                        continue
                    if earned:
                        stamp["oid"] = landing["oid"]
                        continue
                    del worker["landing"]
                    worker["landing_repaired"] = {"how": stamp.get("how"), "pr": stamp.get("pr"), "at": clock()}
                    removed.add(worker["branch"])

            self.change(group["id"], update, only_if_changed=True)
        return sorted(removed)

    def get(self, group_id: str) -> dict:
        with self.lock, closing(self._connect()) as db, db:
            return self._read(db, group_id)

    @staticmethod
    def _read(db, group_id):
        row = db.execute("SELECT body FROM groups WHERE id = ?", (group_id,)).fetchone()
        if row is None:
            raise ValueError("unknown task group")
        return json.loads(row[0])

    def create(self, group: dict) -> dict:
        with self.lock, closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._refuse_claimed(db, _lane_names(group["workers"]))
            db.execute("INSERT INTO groups VALUES (?, ?)", (group["id"], json.dumps(group)))
        return summary(group)

    @staticmethod
    def _refuse_claimed(db, branches: set[str], own_group: str | None = None):
        """A branch belongs to one group at most, or two runners could publish it."""
        for row in db.execute("SELECT body FROM groups"):
            previous = json.loads(row[0])
            if previous["id"] != own_group and branches & _lane_names(previous["workers"]):
                raise ValueError(f"worker branch already belongs to task group {previous['id']}; resume that group")

    def join(self, group_id: str, lane: dict) -> dict:
        """Add one worker to an OPEN group. An exact repeat is a no-op, so a caller
        that crashed between the join and its own record can simply ask again."""
        with self.lock, closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            group = self._read(db, group_id)
            if membership_of(group) != "open":
                raise TaskGroupConflict("task group membership is fixed; only an open group takes new workers")
            branch = lane.get("branch") if isinstance(lane, dict) else None
            member = next((w for w in group["workers"] if w["branch"] == branch), None)
            if member is not None:
                same = lane.get("publication_branch", branch) == member.get("approved_publication_branch", branch) and lane.get(
                    "start_sha", member.get("start_sha")
                ) == member.get("start_sha")
                if not same:
                    raise TaskGroupConflict("branch already joined this group with a different publication branch or start")
                return summary(group)
            if group["sealed"]:
                raise TaskGroupConflict("task group membership is sealed")
            limit = open_worker_limit(release_of(group))
            if len(group["workers"]) >= limit:
                raise TaskGroupConflict(f"an open group holds at most {limit} workers")
            worker = new_member(lane, group["workers"])
            self._refuse_claimed(db, _lane_names([worker]), own_group=group_id)
            group["workers"].append(worker)
            group["updated_at"] = time.time()
            db.execute("UPDATE groups SET body = ? WHERE id = ?", (json.dumps(group), group_id))
        return summary(group)

    def change(self, group_id: str, mutate, *, only_if_changed=False) -> dict:
        with self.lock, closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            group = self._read(db, group_id)
            before = json.dumps(group) if only_if_changed else None
            led = led_view(group)
            mutate(group)
            if only_if_changed and json.dumps(group) == before:
                return summary(group)
            group["updated_at"] = time.time()
            db.execute("UPDATE groups SET body = ? WHERE id = ?", (json.dumps(group), group_id))
        if led_view(group) != led:
            self._led()
        return summary(group)

    def report(self, group_id: str, body: dict) -> dict:
        stage = body.get("stage")
        if not isinstance(stage, str) or stage not in STAGES:
            raise ValueError("unknown worker milestone")
        note = body.get("note", "")
        if not isinstance(note, str) or len(note) > 1000:
            raise ValueError("note must be at most 1000 characters")
        if stage in ("blocked", "failed") and not note.strip():
            raise ValueError("a blocker needs an explanation")
        if stage == "ready":
            if body.get("validated") is not True or not SHA.fullmatch(str(body.get("head", ""))):
                raise ValueError("ready requires validated=true and a full tested commit")
            for field, limit in (("title", 200), ("body", 12000)):
                if not isinstance(body.get(field), str) or not 1 <= len(body[field].strip()) <= limit:
                    raise ValueError(f"ready requires a nonempty PR {field} (max {limit})")

        def update(group):
            worker = next((w for w in group["workers"] if w["branch"] == body.get("branch")), None)
            if worker is None:
                raise ValueError("branch is not a member of this group")
            if (worker["pr_status"] == "opening" or delivered(worker)) and not outruns_landing(group, worker, body):
                raise ValueError("publication is already claimed; worker report is frozen")
            if worker.get("landing"):
                worker["landing_overruled"] = {**worker.pop("landing"), "by": body["head"], "at": time.time()}
            publication = body.get(
                "publication_branch",
                worker.get("publication_branch", worker.get("approved_publication_branch", worker["branch"])),
            )
            # A snapshot worker may prepare its own clean, task-specific publication branch.
            prefix = f"pr/{group['id'][:8]}/{worker['session']}/"
            if validate_branch(publication) or (
                publication != worker.get("approved_publication_branch", worker["branch"]) and not publication.startswith(prefix)
            ):
                raise ValueError(f"publication branch must be the worker branch or start with {prefix}")
            if worker.get("pr_url") and publication != worker.get("publication_branch"):
                raise ValueError("published worker cannot switch publication branches")
            worker.update(
                stage=stage,
                note=note,
                error=None,
                pr_status="open" if worker.get("pr_url") else "pending",
                publication_branch=publication,
            )
            if stage == "ready":
                worker.update(head=body["head"], title=body["title"], body=body["body"], publication_branch=publication)

        return self.change(group_id, update)

    def control(self, group_id: str, action: str, base: object = None, *, branch: object = None) -> dict:
        def update(group):
            if action == "base":
                rebase_group(group, base)
            elif action == "withdraw":
                withdraw(group, branch)
            elif action == "seal":
                group["sealed"] = True
            elif action in ("pause", "resume"):
                group["auto_pr"] = action == "resume"
            elif action == "retry":
                for worker in group["workers"]:
                    if first_publication_failed(worker):
                        worker.update(error=None, pr_status="pending")
                    elif worker.get("error") and follows_open_pr(group, worker):
                        worker.update(error=None, pr_status="open")
            else:
                raise ValueError("unknown task-group action")

        return self.change(group_id, update)

    def worker_result(self, group_id: str, branch: str, **values):
        return self.change(group_id, lambda g: next(w for w in g["workers"] if w["branch"] == branch).update(values))

    def recover(self):
        for group in self.list():
            for worker in group["workers"]:
                if worker["pr_status"] == "opening":
                    # An interrupted follow-up still has its PR; only a first publication is pending.
                    self.worker_result(group["id"], worker["branch"], pr_status="open" if worker.get("pr_url") else "pending")


def releasable(group: dict) -> bool:
    """release "batch": the whole sealed group, at once. A delivered worker waits on nothing and is never published."""
    return bool(
        group["sealed"]
        and group["auto_pr"]
        and all(delivered(w) or (w["stage"] == "ready" and not w.get("error")) for w in group["workers"])
    )


def batch_due(worker: dict) -> bool:
    """release "batch": this worker still needs its PR opened."""
    return not worker["pr_url"] and not delivered(worker)


def follows_open_pr(group: dict, worker: dict) -> bool:
    """release "each" keeps following a worker's PR until it merges or closes, or its branch lands without it."""
    return (
        release_of(group) == "each"
        and bool(worker.get("pr_url"))
        and worker.get("pr_state") not in PR_FINISHED
        and not worker.get("landing")
    )


def _settled_ready(group: dict, worker: dict) -> bool:
    return (
        release_of(group) == "each"
        and group["auto_pr"]
        and worker["stage"] == "ready"
        and not worker.get("error")
        and not worker.get("withdrawn")
        and worker["pr_status"] != "opening"
    )


def publishable(group: dict, worker: dict) -> bool:
    """release "each": this worker's first PR is due. Siblings and the seal do not hold it."""
    return _settled_ready(group, worker) and not worker.get("pr_url") and not delivered(worker)


def text_mark(title: object, body: object) -> str:
    """One PR text as a short mark: GitHub's line endings and outer blank space are not a change of text."""
    said = [str(part or "").replace("\r\n", "\n").strip() for part in (title, body)]
    return hashlib.sha256(json.dumps(said).encode()).hexdigest()


def follow_up_due(group: dict, worker: dict) -> bool:
    """release "each": the worker re-reported a tested head, or a PR text, its open PR has not been given yet.

    `pr_text` marks the last report whose text was settled on the PR. A worker without one (its PR was opened
    before the mark existed, or found in the harbor index) is due by its head alone."""
    if not (_settled_ready(group, worker) and follows_open_pr(group, worker)):
        return False
    if worker.get("head") != worker.get("pr_head"):
        return True
    return bool(worker.get("pr_text")) and worker["pr_text"] != text_mark(worker.get("title"), worker.get("body"))
