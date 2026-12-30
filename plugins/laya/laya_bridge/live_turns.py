"""A FINISHED TURN AS LAYA WAS ASKED IT: a ledger decision turned into what a second model can be asked, or the reason it cannot.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

Every model that answers beside Laya, on this machine or not, starts here: the @challenger's shadow and the frozen
finalists (laya-lab `shadow.py`, `decision_shadow.py`), Kev and Opus. So "the same state she was asked" has one meaning. A
decision is left out, by SKIPS reason, when it cannot be asked again exactly: its text was cut by the ledger's cap, it has
none, the question has changed since (its hash, or its version), she abstained, or it recorded no cut.

`closing` IS THE MESSAGE ALONE. From question version 3 on, a state can hold the request that opened the turn and its facts
ahead of the reply. The row says where the reply lies (`ledger.py` `clean_parts`), so `closing` is that part, cut as she read
it, and None when nobody can say. What may leave this machine is `closing`, never `state`.

A CUT CAN SPLIT A CREDENTIAL, and half of one is no longer known for what it is by the pass that takes them out. So where a
long message was cut, `closing` leaves out what the cut may have split, on both sides of it: a quotation it left open, to its
mark on that line; the lines of a key block whose first line is gone; and a word of SPLIT_MIN characters or more.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from laya_bridge import ledger, rows, turns
from laya_bridge.files import is_count, is_p

SKIPS = ("truncated", "no_text", "question_changed", "abstained", "no_cut")
#: The one version whose state is the reply and nothing else (`turns.py` `VERSIONS`).
REPLY_ALONE = 2
#: Less than this of a credential gives nothing away, and "Done." must stay.
SPLIT_MIN = 8
#: Marks a quotation can open or close with. An apostrophe inside a word is none.
QUOTE_MARKS = (re.compile(r'"'), re.compile(r"(?<!\w)'|'(?!\w)"), re.compile("`"))
KEY_BEGINS, KEY_ENDS = "-----BEGIN ", "-----END "


@dataclass(frozen=True)
class LiveState:
    """One ledger decision as it was served: the exact state, its p, and the cuts the rack drew it at."""

    decision_id: str
    key: str
    at: str
    state: str
    question_version: int
    served_model: str
    served_checkpoint: str | None
    served_p: float
    served_threshold: float
    served_done_threshold: float | None
    closing: str | None = None


def _answer(decision: Mapping[str, Any], question_hash: str) -> dict[str, Any] | None:
    for answer in decision.get("decisions") or []:
        if isinstance(answer, dict) and answer.get("q") == "q":
            return answer if answer.get("qh") == question_hash else None
    return None


def _open_marks(line: str) -> list[re.Match[str]]:
    """The marks of the kinds that do not pair up on this line."""
    kinds = (list(kind.finditer(line)) for kind in QUOTE_MARKS)
    return [mark for marks in kinds if len(marks) % 2 for mark in marks]


def _without_end(part: str) -> str:
    """`part`, which a cut ended, without what the cut may have split."""
    line = part.rfind("\n") + 1
    if marks := _open_marks(part[line:]):
        part = part[: line + max(mark.start() for mark in marks)]
    part = part.rstrip()
    words = part.rsplit(None, 1)
    return part[: -len(words[-1])] if words and len(words[-1]) >= SPLIT_MIN else part


def _without_start(part: str) -> str:
    """The same for what a cut started."""
    ends, begins = part.find(KEY_ENDS), part.find(KEY_BEGINS)
    if ends >= 0 and not 0 <= begins < ends:
        part = part[ends + len(KEY_ENDS) :].partition("\n")[2]
    if marks := _open_marks(part.partition("\n")[0]):
        part = part[min(mark.end() for mark in marks) :]
    part = part.lstrip()
    words = part.split(None, 1)
    return part[len(words[0]) :] if words and len(words[0]) >= SPLIT_MIN else part


def _whole_words(closing: str, chars: object, version: object) -> str:
    """A CUT CAN SPLIT A CREDENTIAL of the module note. `chars`: the message's own length, None when the row does not say."""
    if is_count(chars) and chars <= len(closing):
        return closing
    fit = turns.VERSIONS.get(version, turns.UNKNOWN) if isinstance(version, int) else turns.UNKNOWN
    parts = closing.split(turns.ELISION)
    # A version that reads no opening was given the message's end alone, so its start is a cut as well.
    headless = is_count(chars) and not fit.opening
    parts = [_without_start(part) if place or headless else part for place, part in enumerate(parts)]
    return turns.ELISION.join([*map(_without_end, parts[:-1]), parts[-1]])


def _closing(decision: Mapping[str, Any], state: str) -> str | None:
    parts, version = decision.get("parts"), decision.get("question_version")
    if parts is None and version != REPLY_ALONE:
        return None
    try:
        start, end = ledger.clean_parts(parts, state)["reply"] if parts is not None else (0, len(state))
    except ledger.LedgerTagError:
        return None
    return _whole_words(state[start:end], decision.get("closing_chars"), version)


def live_state(decision: Mapping[str, Any], question_hash: str, version: int | None = None) -> LiveState | str:
    """The decision as a `LiveState`, or why it is left out (SKIPS). `version`: the only question version taken, None for
    whichever the row says it was asked at."""
    state = decision.get("state")
    if decision.get("state_truncated"):
        return "truncated"
    if not isinstance(state, str) or not state.strip():
        return "no_text"
    asked_at, answer = decision.get("question_version"), _answer(decision, question_hash)
    if version is not None and asked_at is None:
        asked_at = version
    if answer is None or not is_count(asked_at) or (version is not None and asked_at != version):
        return "question_changed"
    if answer.get("abstain") or not is_p(answer.get("p")):
        return "abstained"
    threshold, done = decision.get("threshold"), decision.get("done_threshold")
    if not is_p(threshold):
        return "no_cut"
    relative = decision.get("checkpoint_path")
    return LiveState(
        decision_id=decision["decision_id"],
        key=rows.state_key(state),
        at=decision["at"],
        state=state,
        question_version=asked_at,
        served_model=decision["model"],
        served_checkpoint=Path(relative).name if isinstance(relative, str) and relative else None,
        served_p=float(answer["p"]),
        served_threshold=float(threshold),
        served_done_threshold=float(done) if is_p(done) else None,
        closing=_closing(decision, state),
    )


def live_states(
    base: Path, surface: str, question: Mapping[str, Any], version: int, since: str | None
) -> tuple[list[LiveState], Counter[str]]:
    """The ledger's decisions on `surface` since `since`, re-askable exactly, oldest first; and what was left out (by SKIPS
    reason). The newest row of a decision wins."""
    question_hash = ledger.question_hash(question)
    skipped: Counter[str] = Counter()
    out: list[LiveState] = []
    for entry in ledger.fold(ledger.iter_rows(base, surface, since=since)).values():
        decision = entry["decision"]
        if decision is None or decision.get("surface") != surface:
            continue
        found = live_state(decision, question_hash, version)
        if isinstance(found, str):
            skipped[found] += 1
        else:
            out.append(found)
    out.sort(key=lambda live: (live.at, live.decision_id))
    return out, skipped
