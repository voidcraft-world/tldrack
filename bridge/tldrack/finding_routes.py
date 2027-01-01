"""What `/findings` answers: the store (findings.py) with what only this bridge can say about a request.

THREE DOORS. A submission, or a fix claim, comes from a session's pane and is stamped with that session: the caller hands over the author
it resolved, and a request that says who or where is refused by its parser. A claim with a proof resolves its problem too, once GitHub
shows that the fix is on the default branch of a repository this rack serves. An action is the operator's: the caller
checks the decision secret first (decision_secret.py) and no pane is asked for. A read is the operator's page, or a pane,
as a read of the rack's notes is; so is a match, which asks what is known before a report is filed. The guards that need the request itself (Host, Origin, the switch, the pane, the
secret) are `main.py` § Findings.

A REVIEWER HAS NO DOOR HERE. Every submission through this file is an agent's own. An audit stores its report inside the
bridge, with `FindingStore.capture`.

WHAT THE BRIDGE CANNOT TELL IS NULL. A session in no LEAD run has no run, and a turn the bridge has not read has no turn.
No commit is stamped on a pane's submission: the bridge cannot know what the agent looked at. Neither blocks the save.

PROGRESS IS READ, NEVER STORED. One finding is served beside the checklist of the session it was seen in, and a page of
one session's findings beside that session's, joined by lineage: a rename or a close keeps it, and a new session under the old name has its own. Null is unknown (no checklist,
or one that could not be read), never zero. Nothing here writes a checklist, and a finding moves no count.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from typing import Any

from tldrack.findings import (
    FINDING_STAMP_RE,
    FindingDetailRead,
    FindingLink,
    FindingObserver,
    FindingProducer,
    FindingPromotion,
    FindingStore,
    FindingUngroup,
    action_request,
    claim_request,
    counts_request,
    match_request,
    read_request,
    submission_request,
)
from tldrack.fixes.landed import LandedFixes
from tldrack.shared_memory import MemoryAuthor


class FindingRoutes:
    """Each method answers a 200's body, or raises FindingRefused having stored nothing."""

    def __init__(
        self,
        store: FindingStore,
        *,
        role_of: Callable[[str], tuple | None],
        turn_of: Callable[[str], object],
        summaries: Callable[[], Mapping[str, Mapping[str, Any]]],
        landed: LandedFixes,
        decided: Callable[[str, str], None] = lambda _finding, _decision: None,
    ) -> None:
        """`role_of` is a session's place in a LEAD run (lead/service.py), `turn_of` the id of the turn it is in, and
        `summaries` each checklist's progress by lineage (checklists.py). `landed` asks GitHub (fixes/landed.py).
        `decided` is told of each finding and the decision about it, once that is stored (fixes/service.py)."""
        self.store = store
        self._role_of = role_of
        self._turn_of = turn_of
        self._summaries = summaries
        self.landed = landed
        self._decided = decided

    def submit(self, author: MemoryAuthor, body: object) -> dict[str, Any]:
        """`POST /findings`: a receipt. `author` is the session the caller's pane resolved to."""
        return self.store.capture(submission_request(body), self._producer(author)).wire()

    def claim(self, author: MemoryAuthor, body: object) -> dict[str, Any]:
        """`POST /findings/fix`: a receipt, stamped as a submission is. Without a proof it moves no state. With one it says what
        came of the problem, and the claim is stored either way."""
        claim, producer = claim_request(body), self._producer(author)
        if claim.proof is None:
            return self.store.claim(claim, producer).wire()
        read = self.store.problem_revs(claim.id)
        receipt, resolution = self.store.claim_landed(claim, producer, read, self._unproven(claim.ref))
        return {**receipt.wire(), "resolution": resolution}

    def _unproven(self, ref: str) -> str | None:
        """Why GitHub does not show that this fix has landed here, or None when it does."""
        if not self.landed.serves(ref):
            return "not_served"
        state = self.landed.state(ref)
        if state == "landed":
            return None
        return "unproven" if state == "unknown" else "not_landed"

    def match(self, author: MemoryAuthor | None, body: object) -> dict[str, Any]:
        """`POST /findings/match`: the known problems that a description looks like. It stores nothing. `author` is the session
        that is about to send the submission it names, None when it names none."""
        found = self.store.match(match_request(body), author.lineage if author is not None else None)
        return {"matches": [each.wire() for each in found]}

    def act(self, body: object) -> dict[str, Any]:
        """`POST /findings/action`, once the caller has checked the decision secret."""
        action = action_request(body)
        if isinstance(action, FindingPromotion):
            finding = self.store.promote(action)
        elif isinstance(action, FindingLink):
            finding = self.store.link(action)
        elif isinstance(action, FindingUngroup):
            finding = self.store.ungroup(action)
        elif action.members is not None:
            finding, *members = self.store.decide_problem(action)
            self._decided(action.id, action.decision)
            return {"ok": True, "finding": finding.wire(), "members": [member.wire() for member in members]}
        else:
            finding = self.store.transition(action)
            self._decided(action.id, action.decision)
        return {"ok": True, "finding": finding.wire()}

    def read(self, query: str) -> dict[str, Any]:
        """`GET /findings`: a page, or one finding with its history. Either says the progress of the one session it is
        about; a page of every session's findings is about none, and has no such field."""
        read = read_request(query)
        if not isinstance(read, FindingDetailRead):
            page = self.store.page(read).wire()
            return page if read.lineage is None else {**page, "progress": self._progress(read.lineage)}
        detail = self.store.detail(read)
        source = detail.finding.made["source"]["lineage"] if detail.finding is not None else None
        return {**detail.wire(), "progress": self._progress(source) if source is not None else None}

    def counts(self, query: str) -> dict[str, Any]:
        """`GET /findings/counts`: numbers only, and no report is opened to say them."""
        return self.store.counts(counts_request(query))

    def _producer(self, author: MemoryAuthor) -> FindingProducer:
        role = self._role_of(author.name)  # ("lead", run or None) or ("worker", run, step)
        run_id = role[1] if role is not None else None
        turn = self._turn_of(author.name)
        return FindingProducer(
            FindingObserver("agent", author.lineage, author.name),
            source_lineage=author.lineage,
            source_label=author.name,
            run_id=run_id,
            run_step=role[2] if role is not None and run_id is not None and role[0] == "worker" else None,
            turn=turn if isinstance(turn, str) and FINDING_STAMP_RE.fullmatch(turn) else None,
        )

    def _progress(self, lineage: str) -> dict[str, Any] | None:
        try:
            found = self._summaries().get(lineage)
        except sqlite3.Error:
            return None  # the findings are still worth reading without it
        return dict(found) if found is not None else None
