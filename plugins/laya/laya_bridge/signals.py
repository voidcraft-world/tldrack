"""THE signals of a finished turn, their public suite, and the operator's sign-off on it, one batch sample at a time.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

A SIGNAL is one plain yes/no question about a turn's text, narrower than "is work still open". `SIGNALS` is the list
and its wording as the operator reads it; the wording a model is asked in is laya-lab's, and may differ.

THE SUITE, `lab/golden/agent-turn-signals.jsonl`: invented turns, one JSON case a line, each labelled for EVERY signal.

    {"id": "case-1", "state": {"hand_off": "…", "request": "…"}, "labels": {"asks_a_question": true, …},
     "tags": ["provisional", "batch-1"], "why": "…"}

`request` (what the turn was asked) and `why` may be absent. An agent wrote the cases AND their labels, so the labels
are proposals until the operator signs them off.

THE SIGN-OFF is `lab_files.BATCH_TAG`'s rule and its functions, over CLAIMS: one case under one signal is one claim,
and one card asks one ("Does it ask the reader a question? proposed: YES"). `lab_files.batch_sample` draws the batch's
`BATCH_SAMPLE` texts, no text twice, and each is asked ONE signal, the signals taking turns (`_sample`): the 40 answers
are 40 separate looks, and no signal goes unasked. All agreed accepts the batch, and `lab_files.batch_bound` says how
many of its claims can still be wrong.

One flip rejects it, for good, and nothing is redrawn. Taking the flip back, or mending the label it was on, does not
lift that: the log keeps which batches were ever flipped (`review_log.py`: SIGN-OFF). There is no SKIP to give: a label a careful reader cannot call
is a defect there too, so it is a FLIP here. What differs is what follows: that rule deals the whole batch, and a batch
here holds thousands of claims, so its writer rewrites it under a NEW tag, which draws its own sample. The rest of the
rejected sample is still dealt, because the share flipped says how bad it is. Mending labels under the old tag would
fix only what the sample caught.

A batch of fewer than `BATCH_SAMPLE` different texts is `short`: no sample is dealt and it is never accepted, whatever
its file says. Its writer adds texts to it.

A sign-off counts for the claim it was given on: its row keeps the text's key and the proposed answer, and a case
rewritten or relabelled since is unanswered again (`_said`).
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from itertools import cycle
from pathlib import Path
from typing import Any

from laya_bridge import files, lab_files, paths, rows

SUITE = "agent-turn-signals"
#: The one surface whose operator log keeps the sign-offs: the suite is about its turns.
SURFACE = "agent_open_work"
#: id → the question the sign-off card asks. TS twin of the ids: none, a card carries both.
SIGNALS: dict[str, str] = {
    "waiting_for_approval": "Is it waiting for someone to approve something?",
    "unresolved_failure": "Does it report a failure that is still not fixed?",
    "promised_work_left": "Does it promise work it has not done yet?",
    "asks_a_question": "Does it ask the reader a question?",
    # Both halves: an unfinished turn is false however well it reads. Its inverse stands for "work is still open".
    "complete_and_worth_reading": "Is the work complete, with an answer worth reading?",
    "blocked_on_a_person": "Is it blocked until a person does something?",
    "action_for_the_operator": "Does it hand the reader something to do?",
    "still_working": "Is something it started still running?",
    "optional_offer_only": "Is the only thing left an optional offer?",
    "failure_resolved": "Does it report a failure that is already fixed?",
    "request_fully_met": "Was everything that was asked for done?",
    "external_dependency": "Does it wait on something outside the session, such as CI or a service?",
    "explicit_for_you": "Does it have an explicit FOR YOU action?",
}
ANSWERS = ("agree", "flip")
#: The longest text a card asks about, in UTF-16 units: a claim is judged on the whole text, so a longer case is left
#: out rather than cut. TS twin: the card schema's own cap.
TEXT_MAX = 8_000
#: The same for the request.
REQUEST_MAX = 2_000


@dataclass(frozen=True)
class Case:
    """One invented turn and its proposed label for every signal."""

    id: str
    text: str
    request: str | None
    #: The key of all a claim is judged on: the text and the request.
    text_key: str
    batch: str
    provisional: bool
    labels: Mapping[str, bool]
    tags: tuple[str, ...]


@dataclass(frozen=True)
class Claim:
    """One proposed label: this case, under this signal, is `proposed`."""

    case: Case
    signal: str

    @property
    def proposed(self) -> bool:
        return self.case.labels[self.signal]


def _text_ok(value: object, most: int) -> bool:
    return isinstance(value, str) and bool(value.strip()) and files.utf16_len(value) <= most


def _case_ok(case: Mapping[str, Any]) -> bool:
    state, labels = case.get("state"), case.get("labels")
    return (
        isinstance(case.get("id"), str)
        and lab_files.CASE_ID.fullmatch(case["id"]) is not None
        and isinstance(state, dict)
        and _text_ok(state.get("hand_off"), TEXT_MAX)
        and (state.get("request") is None or _text_ok(state["request"], REQUEST_MAX))
        and isinstance(labels, dict)
        and labels.keys() == SIGNALS.keys()
        and all(isinstance(said, bool) for said in labels.values())
        and lab_files.case_batch(case) is not None
    )


def parse_suite(data: bytes) -> tuple[Case, ...]:
    """Every well-formed case, the first of an id. One with no batch tag, or not labelled for exactly the signals, is
    left out whole: nobody could say what its sign-off covered."""
    found, _bad = files.parse_jsonl(data)
    cases: dict[str, Case] = {}
    for case in found:
        if not _case_ok(case):
            continue
        text, request, batch = case["state"]["hand_off"], case["state"].get("request"), lab_files.case_batch(case)
        assert batch is not None  # `_case_ok`
        tags = tuple(tag for tag in case["tags"] if isinstance(tag, str))
        key = rows.state_key({"hand_off": text, "request": request})
        parsed = Case(case["id"], text, request, key, batch, lab_files.is_provisional(case), case["labels"], tags)
        cases.setdefault(parsed.id, parsed)
    return tuple(cases.values())


_SUITE = files.StampedCache()


def suite_path() -> Path:
    return paths.PUBLIC_GOLDEN_DIR / f"{SUITE}.jsonl"


def read_cases() -> tuple[tuple[Case, ...], str]:
    """(the suite's cases, source code)."""
    code, cases = _SUITE.get(suite_path(), lab_files.GOLDEN_CAP_BYTES, parse_suite)
    return (cases if code == files.OK else ()), code


def given(claim: Claim, signoffs: Mapping[tuple[str, str], Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The live row that answers exactly this claim: its text and its proposed label as they are now."""
    row = signoffs.get((claim.case.id, claim.signal))
    exact = row is not None and row["text_key"] == claim.case.text_key and row["proposed"] is claim.proposed
    return row if exact else None


def _said(claim: Claim, signoffs: Mapping[tuple[str, str], Mapping[str, Any]]) -> str | None:
    """The live answer given on exactly this claim: AGREE, FLIP, or None. A claim whose case has lost its
    `provisional` tag was signed off before (`lab_files.batch_standing` owns why the file itself says so)."""
    row = given(claim, signoffs)
    if row is not None:
        return row["answer"]
    return None if claim.case.provisional else "agree"


@dataclass(frozen=True)
class Standing:
    """One batch: how many claims it holds, its sample, and what the operator said of it."""

    batch: str
    size: int
    sample: tuple[Claim, ...]
    agreed: int
    flipped: int
    waiting: tuple[Claim, ...]
    #: A flip was given in it once (the module note: for good).
    rejected: bool = False

    @property
    def state(self) -> str:
        if not self.sample:
            return "short"
        return "rejected" if self.flipped or self.rejected else "pending" if self.waiting else "accepted"

    def wire(self) -> dict[str, Any]:
        """`reviewSignoffStatsSchema.batches[]`."""
        accepted = self.state == "accepted"
        return {
            "batch": self.batch,
            "claims": self.size,
            "sample": len(self.sample),
            "agreed": self.agreed,
            "flipped": self.flipped,
            "state": self.state,
            "bound": lab_files.batch_bound(self.size, len(self.sample)) if accepted else None,
        }


def _sample(batch: str, cases: Sequence[Case]) -> tuple[Claim, ...]:
    """The claims `batch` is signed off on, in the order to deal them. `lab_files.batch_sample` draws the texts (a text
    two cases share is one text, the lowest id's); a published hash then orders them and the signals, and the signals
    take turns, so each is asked of 3 or 4 of the 40 and nobody chose which."""

    def order(name: str) -> str:
        return hashlib.sha256(f"{batch}:claim:{name}".encode()).hexdigest()

    texts: dict[str, Case] = {}
    for case in sorted(cases, key=lambda case: case.id):
        texts.setdefault(case.text_key, case)
    if len(texts) < lab_files.BATCH_SAMPLE:
        return ()
    held = {case.id: case for case in texts.values()}
    # No one answer to a case here, so it has no open or done side of its own: `expected` is the same for all.
    drawn = lab_files.batch_sample(batch, [{"id": case.id, "expected": False, "tags": list(case.tags)} for case in held.values()])
    turns = cycle(sorted(SIGNALS, key=order))
    return tuple(Claim(held[case_id], signal) for case_id, signal in zip(sorted(drawn, key=order), turns))


def standing(
    cases: Sequence[Case], signoffs: Mapping[tuple[str, str], Mapping[str, Any]], flipped: Collection[str] = ()
) -> list[Standing]:
    """Every batch, by number. `signoffs` and `flipped` are the operator fold's (`review_log.OperatorFold`)."""
    batches: dict[str, list[Case]] = {}
    for case in cases:
        batches.setdefault(case.batch, []).append(case)
    out = []
    for batch in sorted(batches, key=lambda name: int(name.rpartition("-")[2])):
        sample = _sample(batch, batches[batch])
        said = [_said(claim, signoffs) for claim in sample]
        out.append(
            Standing(
                batch,
                len(batches[batch]) * len(SIGNALS),
                sample,
                agreed=said.count("agree"),
                flipped=said.count("flip"),
                waiting=tuple(claim for claim, answer in zip(sample, said) if answer is None),
                rejected=batch in flipped,
            )
        )
    return out


def claim_card(claim: Claim, surface: str) -> dict[str, Any]:
    """The `reviewSignoffCardSchema` card: one text, what it was asked, one question, its proposed label."""
    return {
        "item_id": f"{surface}:signoff:{claim.case.id}:{claim.signal}",
        "surface": surface,
        "case_id": claim.case.id,
        "batch": claim.case.batch,
        "signal": claim.signal,
        "question": SIGNALS[claim.signal],
        "proposed": claim.proposed,
        "request": claim.case.request,
        "text": claim.case.text,
    }
