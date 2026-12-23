"""The review of a chosen step: one for each revision its worker delivers, before the LEAD merges or closes it.

`reviews.py` owns whether a review may run, what it may use, and that it only advises. This file is one mode plugged into it
(`ReviewCallbacks`): when a chosen step is reviewed, what of it, how long the LEAD waits, and what the LEAD is told.

WHEN. At `lead ready` and `lead report`, once the delivery was accepted, on a thread of its own: the worker's call answers at
once. Until that thread is done nobody starts a second one for the same revision, and after it the stored row answers. So
a merge or a close asks again for the same revision (`before`), and that is how a delivery whose first try was lost (a bridge that
stopped, a run that was held) still gets its one review. A new commit is a new revision and a new review, inside the run's
calls.

WHAT. A step is more than one turn, so its evidence is not a turn's: the brief with the plan's later notes, what the plan
asks of the step (the claims), the pull request as the worker wrote it, every file from where the branch left its base to the
delivered commit, and the newest test runs of the worker's conversation. A report step's is its brief and the report as the
bridge saved it. The commit and the saved report never move, so the review starts while the worker's turn is still ending.
The target's turn is the run and the step (`R1104-abcd.S2`): it is no turn of the transcript, so a manual review of the
worker's last turn is never taken for this one, and its freshness reads `unknown`.

Its list of changed files is of the whole step (`changed_files`: owned by `review_evidence.py` — see the note there). It is
not of the whole work when a part of the branch landed before, or when an abandoned step of the run was at the same plan step.
A report step's is never complete: a report does not say what its worker changed.

THE WAIT is `before`, and nothing else waits. The service calls it only for a merge or a close that would go on: a red check,
an open question or MANUAL-MERGE refuses at once, as for any step. It ends with the review or at the approval's
`wait_seconds`, whichever comes first, counted once for the whole command even when a new commit lands meanwhile. **The
service then reads everything again from the start**: the key, the run and its hold, the claim, the worker, the pull request.
What the review said is no input to any of it. A review that cannot run (no login, no call left) ends at once and holds nobody.

ONE CHOSEN STEP, OR NONE. When another step of the run that was not abandoned delivers the same plan step, or the title opens
with the id of another one, the work is a part of a plan step or of two: it is skipped as `ambiguous_step`, and uses no call.

MERGED BY SOMEBODY ELSE. The operator's own merge waits for nothing here. The LEAD is told that the pull request was merged
outside the bridge, and at which commit when that is not the reviewed one (`review_line`).

WHAT THE LEAD HEARS is ids, counts and reasons: on the step's line in `lead status`, in the answer of its merge or close, and,
when a report has a defect or an unproven claim, in one event (`reviewed`). The report is read by its id on `/reviews?id=`.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any, Protocol

from tldrack.lead import plan_link
from tldrack.lead.merge import SHA_RE
from tldrack.lead.reviews import LeadReviews, ReviewEvent, RunEvidence, step_target
from tldrack.lead.runs import LeadRuns, plan_step_in
from tldrack.review_evidence import (
    EvidenceRefused,
    GitRunner,
    ReviewSources,
    _live_row,
    _Part,
    conversation_runs,
    delivered_change,
    one_line,
    pin_delivery,
    scrub,
    whole_branch,
)
from tldrack.review_wire import digest_of
from tldrack.transcript import normalize_transcript_path

Json = dict[str, Any]

#: What the plan asks of a step: the field, the claim's id, and its name in the evidence.
ASKED = (("change", "change", "Change"), ("test", "test", "Test"), ("done_when", "done-when", "Done when"))


@dataclass(frozen=True)
class Delivered:
    """What a step stands at now, read by the service that keeps it. `revision` is the claimed commit, the head its pull
    request merged at when there is no claim, or the saved report's digest; None: nothing was delivered."""

    revision: str | None
    #: The worker that delivered it.
    lineage: str | None
    #: A checkout that holds the commit, and the commit the branch was cut from.
    root: str | None = None
    start: str | None = None
    title: str | None = None
    report: str | None = None


class Steps(Protocol):
    """The part of the LEAD service this mode reads."""

    reviews: LeadReviews
    runs: LeadRuns

    def delivered(self, run_id: str, step_id: str) -> Delivered: ...


class StepReviews:
    """`plan_of` reads the plan mirror by key. `lead.reviews` is asked for at each use."""

    def __init__(
        self,
        lead: Steps,
        sources: ReviewSources,
        *,
        plan_of: Callable[[object], dict | None],
        log: Callable[[str], None] = print,
    ) -> None:
        self._lead, self._sources, self._plan_of, self._log = lead, sources, plan_of, log
        self._lock = threading.Lock()
        #: The reviews that are being started or waited for: (run, target, revision) → their thread.
        self._going: dict[tuple[str, str, str], threading.Thread] = {}

    def plug(self) -> None:
        self._lead.reviews.plug(ready=self._start, report=self._start, before=self.before)

    # ── When ──

    def _start(self, event: ReviewEvent) -> threading.Thread:
        """The thread that sees this revision's review to its end or to the end of its wait: the one there is, or a new one."""
        key = (event.run["id"], event.target, str(event.revision))
        with self._lock:
            going = self._going.get(key)
            if going is None:
                going = threading.Thread(target=self._go, args=(key, event), name=f"lead-review-{key[0]}", daemon=True)
                going.start()
                self._going[key] = going
        return going

    def _go(self, key: tuple[str, str, str], event: ReviewEvent) -> None:
        try:
            self.review_step(event)
        except Exception as err:  # noqa: BLE001 — a review only advises. Its fault is named by kind, never by its text
            self._log(f"lead reviews: {key[0]} went on without the review of a step ({type(err).__name__})")
        finally:
            with self._lock:
                self._going.pop(key, None)

    def before(self, event: ReviewEvent) -> None:
        """Wait for the review of what the step stands at (module note, THE WAIT)."""
        assert event.step is not None
        ends = time.monotonic() + event.run["reviews"]["choice"]["wait_seconds"]
        while True:
            self._start(event).join(max(0.0, ends - time.monotonic()))
            now = self._lead.delivered(event.run["id"], event.step["step_id"]).revision
            if now is None or now == event.revision or time.monotonic() >= ends:
                return
            event = replace(event, revision=now, said=None)

    def review_step(self, event: ReviewEvent) -> None:
        """Reserve, send and wait for the one review of this revision. Returns at once when it was had or cannot be."""
        reviews, run_id, step, revision = self._lead.reviews, event.run["id"], event.step, event.revision
        assert step is not None and revision is not None
        if self._ambiguous(event):
            reviews.skip_review(run_id, event.target, revision, "ambiguous_step")
            return
        reserved = reviews.reserve_review(run_id, event.target, revision)
        if reserved is None or not reserved.new:
            return
        reviews.send_review(reserved, lambda: self._evidence(event))
        said = reviews.wait_review(reserved)
        counts = said.get("counts")
        if counts is not None and (counts["defects"] or counts["unproven"]) and self._still_open(run_id, step["step_id"]):
            detail = {
                "review": said["review"],
                "revision": revision,
                "defects": counts["defects"],
                "unproven": counts["unproven"],
            }
            self._lead.runs.event(run_id, "reviewed", step["step_id"], detail)

    def _still_open(self, run_id: str, step_id: str) -> bool:
        """Whether the LEAD can still act on it: a closed step or an ended run wakes nobody."""
        runs = self._lead.runs
        return runs.run(run_id)["state"] == "open" and runs.step(run_id, step_id)["state"] not in ("closed", "abandoned")

    def _ambiguous(self, event: ReviewEvent) -> bool:
        """Whether this delivery is not the whole of one chosen step (module note, ONE CHOSEN STEP, OR NONE)."""
        run, step = event.run, event.step
        assert step is not None
        titled = plan_step_in({"title": step["title"]}, run.get("plan_waves") or {})
        if titled is not None and step_target(titled) != event.target:
            return True
        return any(
            other["step_id"] != step["step_id"]
            and other["state"] != "abandoned"
            and LeadReviews.chosen(run, other) == event.target
            for other in self._lead.runs.steps(run["id"])
        )

    # ── What ──

    def _evidence(self, event: ReviewEvent) -> RunEvidence:
        run, step = event.run, event.step
        assert step is not None and event.revision is not None
        run_id, step_id = run["id"], step["step_id"]
        delivered = self._lead.delivered(run_id, step_id)
        if delivered.revision != event.revision:
            raise EvidenceRefused("stale_target", "evidence_changed", "The step has delivered something else since")
        lineage = delivered.lineage or ""
        row = _live_row(list(self._sources.rows()), lineage)
        asked, tasks = self._asked(run, step)
        if step["kind"] == "report":
            scope, work, whole = "artifact", _saved_report(delivered, event.revision), False
            parts = [asked, work]
        else:
            scope, (work, whole) = "turn", self._change(run, delivered, event.revision)
            whole = whole and not self._tried_before(event)
            parts = [asked, _said(event.said, delivered.title), work, self._runs(row["session"])]
        target = {
            "lineage": lineage,
            "conversation": str(self._sources.conversation_of(row["session"]) or ""),
            "turn": f"{run_id}.{step_id}",
            "scope": scope,
            "revision": event.revision,
        }

        def moved() -> bool:
            now = self._lead.delivered(run_id, step_id)
            return (now.revision, now.lineage) != (event.revision, lineage)

        pinned = pin_delivery(target, tasks, parts, work, self._sources.clock(), whole=whole)
        return RunEvidence(pinned, row["session"], moved)

    def _tried_before(self, event: ReviewEvent) -> bool:
        """Whether an abandoned step of the run was at the same plan step: what it left behind is in no part of this one's."""
        assert event.step is not None
        return any(
            other["step_id"] != event.step["step_id"] and LeadReviews.chosen(event.run, other) == event.target
            for other in self._lead.runs.steps(event.run["id"])
        )

    def _asked(self, run: Mapping[str, Any], step: Mapping[str, Any]) -> tuple[_Part, list[tuple[str, str]]]:
        """What the step was told, and the plan's own words for it: the claims."""
        mirrored = self._plan_of(run["reviews"]["plan_key"])
        plan = mirrored["plan"] if mirrored is not None else {}
        wanted = plan_link.plan_step_of(step, plan)
        planned: Json = next((one for one in plan.get("steps") or () if one["id"] == wanted), {})
        fields = [(task, name, planned[field]) for field, task, name in ASKED if str(planned.get(field) or "").strip()]
        if not fields:
            raise EvidenceRefused("stale_target", "evidence_missing", "The plan does not say what the step is")
        part = _Part()
        notes = [f"Note added later: {note}" for note in plan_link.notes_to_add(step, step["brief"], plan)]
        part.add("request", "The step's brief", "\n".join([step["brief"], *notes]), {"from": "run", "step": step["step_id"]})
        text = "\n\n".join(f"{name}: {said}" for _task, name, said in fields)
        part.add("tasks", one_line(scrub(f"Plan step {wanted}: {planned['title']}")), text, {"from": "plan", "step": wanted})
        return part, [(task, one_line(scrub(said))) for task, _name, said in fields]

    def _change(self, run: Mapping[str, Any], delivered: Delivered, head: str) -> tuple[_Part, bool]:
        """What the branch delivered, and whether that is all it ever did."""
        git, root, tip = self._sources.git, delivered.root, f"refs/remotes/origin/{run['base']}"
        base = fork_of(git, root, tip, head, delivered.start) if root is not None else None
        if root is None or base is None:
            raise EvidenceRefused("stale_target", "evidence_missing", "No checkout says where the branch began")
        part, files = delivered_change(git, root, base, head)
        return part, whole_branch(partial(git, root), tip, base, head, files)

    def _runs(self, session: str) -> _Part:
        return conversation_runs(normalize_transcript_path(self._sources.transcripts.paths().get(session)))


def _said(said: str | None, title: str | None) -> _Part:
    """The pull request in the worker's words. Its body is known only where the worker's own call carried it."""
    part, label = _Part(), "The pull request, as the worker wrote it"
    if (said or title or "").strip():
        part.add("reply", label, said or title or "", {"from": "worker"})
    if said is None:
        part.leave_out("reply", label, "truncated" if part.items else "missing")
    return part


def _saved_report(delivered: Delivered, digest: str) -> _Part:
    try:
        data = Path(delivered.report or "").read_bytes()
    except OSError:
        raise EvidenceRefused("stale_target", "evidence_missing", "The saved report cannot be read") from None
    if digest_of(data) != digest:
        raise EvidenceRefused("stale_target", "evidence_changed", "The saved report is another one now")
    part = _Part(hides=True)
    part.add("artifact", "The report", data.decode("utf-8", "replace"), {"from": "run"}, digest)
    return part


def fork_of(git: GitRunner, root: str, base: str, head: str, start: str | None) -> str | None:
    """The commit a delivered branch left its base at, so that only the worker's own work is between the two: what it merged
    in from the base is not. `start`, the commit the branch was cut from, is what is left when the base cannot say."""

    def ask(*args: str) -> list[str]:
        return (git(root, *args) or b"").decode("ascii", "replace").split()

    fork = next(iter(ask("merge-base", base, head)), None)
    if fork == head:  # it is on the base already: ask what the base was before the merge that brought it in
        merges = ask("rev-list", "--ancestry-path", "--merges", "--topo-order", "--reverse", f"{head}..{base}")
        fork = next(iter(ask("merge-base", f"{merges[0]}^1", head)), None) if merges else None
    if fork is None or fork == head:
        fork = start
    return fork if fork != head and SHA_RE.fullmatch(fork or "") else None


# ── What the LEAD hears ───────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Landed:
    """A step's merged pull request: the head it merged at, and whether the bridge merged it."""

    head: str | None
    by_bridge: bool


def _short(revision: str) -> str:
    return revision.removeprefix("sha256:")[:10]


def _count(n: int, one: str) -> str:
    return f"{n} {one}{'' if n == 1 else 's'}"


def _came_of_it(said: Mapping[str, Any]) -> str:
    state, counts = said["state"], said.get("counts")
    if state == "pending":
        return f"running: a merge or a close waits for it, until {time.strftime('%H:%M', time.localtime(said['until']))} at most"
    if state == "skipped":
        return f"not run ({said['reason']})"
    if counts is None:
        return f"Incomplete ({said['reason']}, {'sent' if said['sent'] else 'nothing was sent'})"
    found = [_count(counts["defects"], "defect")] if counts["defects"] else []
    found += [f"{counts['unproven']} of {_count(counts['tasks'], 'claim')} unproven"] if counts["unproven"] else []
    found += [_count(counts["improvements"], "improvement")] if counts["improvements"] else []
    head = "Incomplete, " if state == "incomplete" else ""
    return f"{head}{', '.join(found) or 'no defect found'} (/reviews?id={said['review']})"


def mark_replaced(summaries: Sequence[Json], standing: Mapping[str, set[str | None]]) -> list[Json]:
    """A run's summaries, with `stale` on each report whose plan step stands at something else now: the PLAN card's
    `review_line`. `standing`: per plan step, what it delivered, None in it when that is not known."""
    out = []
    for said in summaries:
        now = standing.get(said["target"].get("step") or "", {None})
        replaced = None not in now and said["revision"] not in now
        out.append({**said, "stale": True} if replaced and said.get("counts") else said)
    return out


def review_line(
    summaries: Sequence[Mapping[str, Any]], plan_step: str, revision: str | None, landed: Landed | None = None
) -> str | None:
    """What a chosen step's review came to, in one phrase; None before it delivers anything. `summaries` are the run's own
    (`LeadReviews.view`), newest first."""
    of_step = [said for said in summaries if said["target"].get("step") == plan_step]
    said = next((one for one in of_step if one["revision"] == revision), of_step[0] if of_step else None)
    if said is None:
        return None if revision is None else f"review of {_short(revision)}: none yet"
    line = f"review of {_short(said['revision'])}: {_came_of_it(said)}"
    if revision is not None and said["revision"] != revision:
        line += f"; the step now stands at {_short(revision)}, which has none"
    if landed is not None and not landed.by_bridge:
        line += "; its PR was merged outside the bridge"
        if landed.head and landed.head != said["revision"]:
            line += f", at {_short(landed.head)}, which is not what was reviewed"
    return line
