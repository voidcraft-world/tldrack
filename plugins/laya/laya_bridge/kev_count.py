"""HOW MANY DIFFERING TURNS WAIT for the operator: `GET /kev`'s `ungraded`, without building the deck.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

WHY IT IS NOT THE LIST'S OWN COUNT. Every open rack page asks for it, and every finished turn writes the ledger. The
deck is built whole after such a write (`review_data.snapshot`), about half a second of Python on a full ledger, in the
process that draws the rack. So this keeps what it read and takes only the rows that are new (`ledger.Follower`,
`files.Follower`).

IT IS THE SAME NUMBER as `review_data.kev_side(...).ungraded`, always: the newest pair of a text, of the newest pair's
Kev, where the two differ, that no blind study holds and the operator has not answered, and whose text has a card. What
gives a live text a card is stated once more in `_has_card`, for one key: owned by `review_data._build_items` — see the
note there. tests/test_kev_count.py holds the two together over invented stores.

A whole pass is made on the first call and after a ledger file was rotated. A store with no pair costs one failed open.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from laya_bridge import files, kev_votes, lab_files, ledger, review_data, review_log, study
from laya_bridge.review_surfaces import REVIEW_SURFACES, ReviewSurface
from laya_bridge.turns import decision_key, unlabelled_texts


class _Verdict(NamedTuple):
    """The newest ledger decision on one text, as far as a card depends on it."""

    at: str
    decision_id: str
    subject: Any
    #: Its text is kept, and the surface takes it.
    has_text: bool
    #: It answered: no abstain.
    answered: bool


@dataclass
class _Kept:
    """One store's rows, read once each. Use it holding `lock`."""

    pairs: files.Follower
    ledger: ledger.Follower
    lock: threading.Lock = field(default_factory=threading.Lock)
    #: fingerprint → key → (order, whether the two differ), and the newest pair's (order, fingerprint).
    newest: dict[str, dict[str, tuple[tuple[str, str], bool]]] = field(default_factory=dict)
    last: tuple[tuple[str, str], str] | None = None
    verdicts: dict[str, _Verdict] = field(default_factory=dict)

    def take_pairs(self) -> str:
        code, anew, rows = self.pairs.read()
        if anew:
            self.newest, self.last = {}, None
        for pair in filter(lab_files.kev_live_ok, rows):
            order, fingerprint = kev_votes.order_of(pair), pair["fingerprint"]
            if self.last is None or order >= self.last[0]:
                self.last = (order, fingerprint)
            of_this = self.newest.setdefault(fingerprint, {})
            held = of_this.get(pair["key"])
            if held is None or order >= held[0]:
                of_this[pair["key"]] = (order, kev_votes.differs(pair))
        return code

    def take_ledger(self, spec: ReviewSurface) -> None:
        anew, rows = self.ledger.read()
        if anew:
            self.verdicts = {}
        for row in rows:
            key = decision_key(row, spec.name) if row["kind"] == "decision" else None
            if key is None or ((held := self.verdicts.get(key)) is not None and row["at"] < held.at):
                continue
            text = row.get("state")
            self.verdicts[key] = _Verdict(
                row["at"],
                row["decision_id"],
                row.get("subject"),
                isinstance(text, str) and bool(text) and spec.admits(text),
                review_data.has_verdict(row, spec),
            )


_KEPT: dict[str, _Kept] = {}
_KEPT_LOCK = threading.Lock()


def _kept(base: Path, surface: str) -> _Kept:
    with _KEPT_LOCK:
        found = _KEPT.get(str(base))
        if found is None:
            found = _KEPT[str(base)] = _Kept(lab_files.kev_live_follower(base), ledger.Follower(base, surface))
        return found


def _has_card(verdict: _Verdict | None, exported: bool, labelled: bool, addressees: Any | None) -> bool:
    """Whether the deck has a card for a text no study holds (IT IS THE SAME NUMBER of the module note)."""
    if verdict is None:
        return exported and labelled
    if not (exported or verdict.has_text) or not (labelled or verdict.answered):
        return False
    asked: Mapping[str, Any] = {"decision_id": verdict.decision_id, "subject": verdict.subject}
    return not review_data.for_agent(addressees, asked)


def ungraded(base: Path | None) -> int | None:
    """`kevStatusResultSchema.ungraded`; None when the pairs do not read. It builds no deck and starts no model."""
    if base is None or not files.is_real_dir(base):
        return 0
    spec = REVIEW_SURFACES[study.RACK_SURFACE]
    kept = _kept(base, spec.name)
    with kept.lock:
        code = kept.take_pairs()
        if code not in (files.OK, files.MISSING):
            return None
        if kept.last is None:
            return 0
        differing = [key for key, (_order, differs) in kept.newest[kept.last[1]].items() if differs]
        kept.take_ledger(spec)
        verdicts = {key: kept.verdicts.get(key) for key in differing}
    held, answers = study.read(base, spec.name).held, review_log.read_fold(base, spec.name)[1]
    waiting = [key for key in differing if key not in held and not answers.answered(key)]
    if not waiting:
        return 0
    exported, labels = unlabelled_texts(base, spec)[1], review_data.sonnet_labels(base, spec)[1]
    addressees = review_data.addressees_now()
    return sum(_has_card(verdicts[key], key in exported, key in labels, addressees) for key in waiting)
