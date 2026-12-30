"""HOW MANY DIFFERING TURNS WAIT for the operator, for `GET /votes` and `GET /kev`, without building the deck.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

WHY IT IS NOT THE LIST'S OWN COUNT. Every open rack page asks for it, and every finished turn writes the ledger. The
deck is built whole after such a write (`review_data.snapshot`), about half a second of Python on a full ledger, in the
process that draws the rack. So this keeps what it read and takes only the rows that are new (`ledger.Follower`,
`files.Follower`), and asks again only of the turns those rows are about. What it found out of the others stands until
one of the files, or the host's answer to who a turn was for, is another (`_Kept.refresh`).

IT IS THE SAME NUMBER as `review_data.votes_side(...).ungraded`, always: the turns that differ by `votes.py`'s own rule
(`votes.turn_of`), that no blind study holds and the operator has not answered, and whose text has a card. What gives a live
text a card is stated once more in `_has_card`, for one key: owned by `review_data._build_items` — see the note there.
tests/test_vote_count.py holds the two together over invented stores.

A whole pass is made on the first call and after a ledger or votes file was replaced. A store with no vote costs one failed
open a voter.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from laya_bridge import files, lab_files, ledger, paths, review_data, review_log, study, votes
from laya_bridge.review_surfaces import REVIEW_SURFACES, ReviewSurface
from laya_bridge.turns import decision_key, unlabelled_texts

#: Whose votes a count is over: every voter's, and Kev's alone for a page from before `/votes`.
VIEWS = (votes.VOTERS, ("kev",))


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
class _Ballot:
    """One voter's rows, read once each."""

    voter: str
    rows: files.Follower
    code: str = files.MISSING
    #: identity → key → the newest row, and the newest row of all, whose identity is the one that counts.
    newest: dict[tuple, dict[str, votes.Row]] = field(default_factory=dict)
    last: votes.Row | None = None
    last_vote_at: str | None = None

    @property
    def counted(self) -> Mapping[str, votes.Row]:
        return {} if self.last is None else self.newest[votes.identity_of(self.voter, self.last)]

    def take(self) -> set[str] | None:
        """The keys whose newest row is another now, None when any may be."""
        self.code, anew, rows = self.rows.read()
        every, touched, before = anew and bool(self.newest), set(), self.last
        if every:
            self.newest, self.last, self.last_vote_at = {}, None, None
        for row in rows:
            if not lab_files.vote_ok(self.voter, row):
                continue
            if self.last is None or votes.order_of(row) >= votes.order_of(self.last):
                self.last = row
            of_this = self.newest.setdefault(votes.identity_of(self.voter, row), {})
            held = of_this.get(row["key"])
            if held is None or votes.order_of(row) >= votes.order_of(held):
                of_this[row["key"]] = row
                touched.add(row["key"])
            self.last_vote_at = max(self.last_vote_at or "", row["scored_at"])
        if before is not None and self.last is not None:
            every = every or votes.identity_of(self.voter, before) != votes.identity_of(self.voter, self.last)
        return None if every else touched


@dataclass
class _Kept:
    """One store's rows. Use it holding `lock`."""

    ballots: tuple[_Ballot, ...]
    ledger: ledger.Follower
    lock: threading.Lock = field(default_factory=threading.Lock)
    #: view → the keys that differ in it.
    differing: dict[tuple[str, ...], set[str]] = field(default_factory=lambda: {view: set() for view in VIEWS})
    verdicts: dict[str, _Verdict] = field(default_factory=dict)
    #: The keys asked about so far, by whether the deck has a card for them, and what that was read from beside the ledger.
    carded: set[str] = field(default_factory=set)
    cardless: set[str] = field(default_factory=set)
    cards_from: tuple = ()
    #: What the operator answered, and the log's stamp it was read at.
    answered: frozenset[str] = frozenset()
    answered_at: files.Stamp | None = None

    def take_votes(self) -> None:
        taken = [ballot.take() for ballot in self.ballots]
        counted = {ballot.voter: ballot.counted for ballot in self.ballots}
        if None in taken:
            asked = {key for rows in counted.values() for key in rows}
            for differing in self.differing.values():
                differing.clear()
        else:
            asked = {key for keys in taken if keys for key in keys}
        for key in asked:
            for view, differing in self.differing.items():
                said = {voter: counted[voter][key] for voter in view if key in counted[voter]}
                if said and votes.turn_of(said).differs:
                    differing.add(key)
                else:
                    differing.discard(key)

    def take_ledger(self, spec: ReviewSurface) -> None:
        anew, rows = self.ledger.read()
        if anew:
            self.verdicts = {}
            self.forget_cards()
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
            self.carded.discard(key)
            self.cardless.discard(key)

    def forget_cards(self) -> None:
        self.carded, self.cardless = set(), set()

    def refresh(self, base: Path, spec: ReviewSurface, waiting: set[str]) -> None:
        """Sort the keys of `waiting` that were not asked about yet into `carded` and `cardless`."""
        addressees = review_data.addressees_now()
        exports = [files.stamp_of(paths.data_file(base, spec.stem, name)) for name in ("unlabelled", "labels")]
        read_from = (*exports, addressees is None, getattr(addressees, "stamp", None))
        if read_from != self.cards_from:
            self.forget_cards()
            self.cards_from = read_from
        asked = waiting - self.carded - self.cardless
        if not asked:
            return
        exported, labels = unlabelled_texts(base, spec)[1], review_data.sonnet_labels(base, spec)[1]
        for key in asked:
            has_card = _has_card(self.verdicts.get(key), key in exported, key in labels, addressees)
            (self.carded if has_card else self.cardless).add(key)

    def take_answers(self, base: Path, spec: ReviewSurface) -> None:
        at = files.stamp_of(review_log.operator_path(base, spec.name))
        if at is None or at != self.answered_at:
            answers = review_log.read_fold(base, spec.name)[1]
            self.answered = frozenset(key for key in (*answers.labels, *answers.skipped) if answers.answered(key))
            self.answered_at = at


_KEPT: dict[str, _Kept] = {}
_KEPT_LOCK = threading.Lock()


def _kept(base: Path, surface: str) -> _Kept:
    with _KEPT_LOCK:
        found = _KEPT.get(str(base))
        if found is None:
            ballots = tuple(_Ballot(voter, lab_files.votes_follower(base, voter)) for voter in votes.VOTERS)
            found = _KEPT[str(base)] = _Kept(ballots, ledger.Follower(base, surface))
        return found


def _has_card(verdict: _Verdict | None, exported: bool, labelled: bool, addressees: Any | None) -> bool:
    """Whether the deck has a card for a text no study holds (IT IS THE SAME NUMBER of the module note)."""
    if verdict is None:
        return exported and labelled
    if not (exported or verdict.has_text) or not (labelled or verdict.answered):
        return False
    asked: Mapping[str, Any] = {"decision_id": verdict.decision_id, "subject": verdict.subject}
    return not review_data.for_agent(addressees, asked)


class Count(NamedTuple):
    #: `votesStatusResultSchema.ungraded`: None when a votes file of the view does not read.
    ungraded: int | None
    #: voter → when it last answered a turn, by its rows; None before the first.
    last_vote_at: Mapping[str, str | None]


def count(base: Path | None, view: Sequence[str] = votes.VOTERS) -> Count:
    """How many turns wait, over the votes of `view` (one of VIEWS). It builds no deck and starts no model."""
    if base is None or not files.is_real_dir(base):
        return Count(0, dict.fromkeys(votes.VOTERS))
    spec = REVIEW_SURFACES[study.RACK_SURFACE]
    kept = _kept(base, spec.name)
    with kept.lock:
        kept.take_votes()
        last = {ballot.voter: ballot.last_vote_at for ballot in kept.ballots}
        if any(ballot.voter in view and ballot.code not in (files.OK, files.MISSING) for ballot in kept.ballots):
            return Count(None, last)
        differing = kept.differing[tuple(view)]
        if not differing:
            return Count(0, last)
        kept.take_ledger(spec)
        kept.take_answers(base, spec)
        waiting = differing - study.read(base, spec.name).held - kept.answered
        kept.refresh(base, spec, waiting)
        return Count(len(waiting & kept.carded), last)
