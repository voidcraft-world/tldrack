"""THE signals of a finished turn, their public suite, and the operator's sign-off on it, one batch sample at a time.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

A SIGNAL is one plain yes/no question about a turn's text, narrower than "is work still open". `SIGNALS` is the list
and its wording as the operator reads it; the wording a model is asked in is laya-lab's, and may differ.

THE SUITE, `lab/golden/agent-turn-signals.jsonl`: invented turns, one JSON case a line, each labelled for every signal.

    {"id": "case-1", "state": {"hand_off": "…"}, "labels": {"asks_a_question": true, …}, "tags": ["provisional", "batch-1"]}

An agent wrote the cases AND their labels, so the labels are proposals until the operator signs them off.

THE SIGN-OFF is `lab_files.BATCH_TAG`'s zero-defect rule, counted in CLAIMS: one case under one signal is one claim,
and one card asks one of them ("Does it ask a question? proposed: YES"). `BATCH_SAMPLE` claims a batch, drawn by a
published hash and spread over every signal and both answers in proportion (`lab_files.spread_sample`), and never any
other: a batch holds thousands. All agreed accepts the batch, and `lab_files.batch_bound` says how many of its claims
can still be wrong. One flip rejects it, at once and for good. The rest of its sample is still dealt, because the
share flipped says how bad it is; the batch is then rewritten under a NEW tag, which draws a new sample. Changing its
labels under the old tag would be fixing only what the sample caught.

A sign-off counts for the claim it was given on: its row keeps the text's key and the proposed answer, and a case
rewritten or relabelled since is unanswered again (`standing`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
    "worth_reading": "Is the work complete, with an answer worth reading?",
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


@dataclass(frozen=True)
class Claim:
    """One proposed label: this case, under this signal, is `proposed`."""

    case_id: str
    signal: str
    proposed: bool
    text: str
    text_key: str
    batch: str
    provisional: bool

    @property
    def id(self) -> str:
        return f"{self.case_id}:{self.signal}"


def _case_ok(case: Mapping[str, Any]) -> bool:
    state, labels = case.get("state"), case.get("labels")
    return (
        isinstance(case.get("id"), str)
        and lab_files.CASE_ID.fullmatch(case["id"]) is not None
        and isinstance(state, dict)
        and isinstance(state.get("hand_off"), str)
        and bool(state["hand_off"].strip())
        and files.utf16_len(state["hand_off"]) <= TEXT_MAX
        and isinstance(labels, dict)
        and bool(labels)
        and all(name in SIGNALS and isinstance(said, bool) for name, said in labels.items())
        and lab_files.case_batch(case) is not None
    )


def parse_suite(data: bytes) -> tuple[Claim, ...]:
    """Every claim of every well-formed case. A case with no batch tag, or a label under a name that is no signal, is
    left out whole: nobody could say what its sign-off covered."""
    found, _bad = files.parse_jsonl(data)
    claims: dict[str, Claim] = {}
    for case in found:
        if not _case_ok(case):
            continue
        text, batch = case["state"]["hand_off"], lab_files.case_batch(case)
        assert batch is not None  # `_case_ok`
        for name, said in case["labels"].items():
            claim = Claim(case["id"], name, said, text, rows.state_key(text), batch, lab_files.is_provisional(case))
            claims.setdefault(claim.id, claim)
    return tuple(claims.values())


_SUITE = files.StampedCache()


def suite_path() -> Path:
    return paths.PUBLIC_GOLDEN_DIR / f"{SUITE}.jsonl"


def read_claims() -> tuple[tuple[Claim, ...], str]:
    """(the suite's claims, source code)."""
    code, claims = _SUITE.get(suite_path(), lab_files.GOLDEN_CAP_BYTES, parse_suite)
    return (claims if code == files.OK else ()), code


def _said(claim: Claim, signoffs: Mapping[tuple[str, str], Mapping[str, Any]]) -> str | None:
    """The live answer given on exactly this claim: AGREE, FLIP, or None. A claim whose case has lost its
    `provisional` tag was signed off before (`lab_files.batch_standing` owns why the file itself says so)."""
    row = signoffs.get((claim.case_id, claim.signal))
    if row is not None and row["text_key"] == claim.text_key and row["proposed"] is claim.proposed:
        return row["answer"]
    return None if claim.provisional else "agree"


@dataclass(frozen=True)
class Standing:
    """One batch: how many claims it holds, its sample, and what the operator said of it."""

    batch: str
    size: int
    sample: tuple[Claim, ...]
    agreed: int
    flipped: int
    waiting: tuple[Claim, ...]

    @property
    def state(self) -> str:
        return "rejected" if self.flipped else "pending" if self.waiting else "accepted"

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


def standing(claims: Sequence[Claim], signoffs: Mapping[tuple[str, str], Mapping[str, Any]]) -> list[Standing]:
    """Every batch, by number. `signoffs` is the operator fold's (`review_log.OperatorFold.signoffs`)."""
    batches: dict[str, list[Claim]] = {}
    for claim in claims:
        batches.setdefault(claim.batch, []).append(claim)
    out = []
    for batch in sorted(batches, key=lambda name: int(name.rpartition("-")[2])):
        members = {claim.id: claim for claim in batches[batch]}
        groups: dict[tuple, list[str]] = {}
        for claim in members.values():
            groups.setdefault((claim.signal, claim.proposed), []).append(claim.id)
        sample = tuple(members[each] for each in lab_files.spread_sample(batch, groups))
        said = {claim.id: _said(claim, signoffs) for claim in sample}
        out.append(
            Standing(
                batch,
                len(members),
                sample,
                agreed=sum(1 for answer in said.values() if answer == "agree"),
                flipped=sum(1 for answer in said.values() if answer == "flip"),
                waiting=tuple(claim for claim in sample if said[claim.id] is None),
            )
        )
    return out


def claim_card(claim: Claim, surface: str) -> dict[str, Any]:
    """The `reviewSignoffCardSchema` card: one text, one question, its proposed label."""
    return {
        "item_id": f"{surface}:signoff:{claim.id}",
        "surface": surface,
        "case_id": claim.case_id,
        "batch": claim.batch,
        "signal": claim.signal,
        "question": SIGNALS[claim.signal],
        "proposed": claim.proposed,
        "text": claim.text,
    }
