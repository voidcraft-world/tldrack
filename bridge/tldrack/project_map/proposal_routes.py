"""One follow-up of a goal as a text to hand on: the ops, what answers them, and the checks of both.

THE WIRE is `schemas/src/map-proposals.ts`, which owns every shape and what a page may send: see the notes there. This is its Python twin.
`schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-proposals.json`. What may travel, what
a key is of and when an approved text still holds: owned by `proposals.py`, see the note there.

THE OPERATOR'S ALONE, TO READ TOO, as the goals are: each op needs the decision secret, and one that names a pane is a session's. A session suggests
with the ops that there are for that (`idea_routes.py`, `tldrack turn result`), and never learns here what became of it.

NO ANSWER STARTS ANYTHING. `preview_followup` and `proposals` open the runs that they rest on, as `next_questions` does, and keep nothing of their
own. `approve_text` and `decline_text` keep one event each.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.findings import FINDING_SUBMISSION_ID_RE
from tldrack.plan_doc import PLAN_ID
from tldrack.project_map import case_routes, goal_routes, proposals, wire
from tldrack.project_map.coverage import MAP_CASE_STALE, MAP_CASE_STATES
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.proposals import (
    MAP_PART_BLOCKED,
    MAP_PROPOSAL_ACTS,
    MAP_PROPOSAL_BROKEN,
    MAP_PROPOSAL_EVIDENCE_MAX,
    MAP_PROPOSAL_SIDES,
    MAP_PROPOSAL_TEXT_MAX,
    MAP_TARGETS_MAX,
    MAP_TEXT_BLOCKED,
    MAP_PROPOSAL_ID_RE,
    Proposal,
    QuestionRef,
    TargetRef,
)
from tldrack.project_map.questions import MAP_CHECK_KINDS, MAP_LEADS_TO, MAP_QUESTION_KINDS
from tldrack.wire_checks import Checks

MAP_PROPOSAL_OPS: Mapping[str, str] = MappingProxyType(
    {"preview_followup": "operator", "approve_text": "operator", "decline_text": "operator", "proposals": "operator"}
)
#: Proposals of one reply. It says how many more there are.
MAP_PROPOSALS_MAX = 50
NOT_A_SESSION = "what the operator hands on is the operator's alone: no session previews, approves or declines it"

_CHECKS = Checks(wire.MapInvalid)
_line, _maybe, _words, _count, _rev = goal_routes._line, wire._maybe, wire._words, wire._count, wire._rev
_match, _one_of, _fields, _items, _boolean = _CHECKS.match, _CHECKS.one_of, _CHECKS.fields, _CHECKS.items, _CHECKS.boolean


class PreviewRequest(TypedDict, total=False):
    op: str
    project: str
    goal: str
    question: QuestionRef
    target: TargetRef | None
    text: str


class ApproveRequest(TypedDict):
    op: str
    press: str
    project: str
    goal: str
    question: QuestionRef
    target: TargetRef | None
    key: str
    text: str


class DeclineRequest(TypedDict):
    op: str
    press: str
    project: str
    goal: str
    question: QuestionRef
    target: TargetRef | None
    if_version: int


class ProposalsRequest(TypedDict):
    op: str
    project: str


class Parts(TypedDict):
    question: proposals.Part
    check: proposals.Part
    stop: proposals.Part


class TextState(TypedDict):
    draft: str | None
    now: str | None
    blocked: str | None
    room: int


class PreviewReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    read_at: int
    proposal: str
    goal: proposals.ProposalGoal
    case: proposals.ProposalCase
    question: QuestionRef
    parts: Parts
    check: str
    outcomes: list[proposals.Outcome]
    evidence: list[proposals.Evidence]
    independent: int
    also: list[proposals.Asked]
    others: list[proposals.Other]
    targets: list[proposals.TargetOption]
    target: proposals.Target | None
    text: TextState
    key: str | None
    kept: Proposal | None


class ProposalsReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    read_at: int
    proposals: list[Proposal]
    more: int


class Receipt(TypedDict):
    ok: bool
    rev: int
    proposal: Proposal
    replayed: bool


class Current(TypedDict):
    kind: str
    proposal: str
    version: int


# ── The checks ────────────────────────────────────────────────────────────────────────────────────────────────────

_REQUESTS: Mapping[str, type] = MappingProxyType(
    {
        "preview_followup": PreviewRequest,
        "approve_text": ApproveRequest,
        "decline_text": DeclineRequest,
        "proposals": ProposalsRequest,
    }
)


def check_proposal_request(value: object) -> Mapping[str, Any]:
    at = "request"
    said = _CHECKS.mapping(at, value)
    op = _one_of(f"{at}.op", said.get("op"), tuple(MAP_PROPOSAL_OPS))
    asked = _fields(at, said, _REQUESTS[op], optional=("text",) if op == "preview_followup" else ())
    if "press" in asked:
        _match(f"{at}.press", asked["press"], FINDING_SUBMISSION_ID_RE)
    _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    if op == "proposals":
        return asked
    goal_routes._goal_id(f"{at}.goal", asked["goal"])
    _question(f"{at}.question", asked["question"])
    _maybe(f"{at}.target", asked["target"], _target_ref)
    if op == "approve_text":
        _match(f"{at}.key", asked["key"], wire.MAP_DIGEST_RE)
    if op == "decline_text":
        _count(f"{at}.if_version", asked["if_version"])
    if "text" in asked:
        _long(f"{at}.text", asked["text"])
    return asked


def _long(at: str, value: object) -> None:
    wire._text(at, value, MAP_PROPOSAL_TEXT_MAX)


def _question(at: str, value: object) -> None:
    said = _fields(at, value, QuestionRef)
    _match(f"{at}.id", said["id"], wire.MAP_RECORD_ID_RE)
    _one_of(f"{at}.kind", said["kind"], MAP_QUESTION_KINDS)
    if said["ref"] is not None:
        _match(f"{at}.ref", said["ref"], wire.MAP_RECORD_ID_RE)
    if (said["kind"] == "next_decision") != (said["ref"] is None):
        raise wire.MapInvalid(f"{at}.ref", "is the record at stake, and a card names its decision only in words")


def _step(at: str, said: Mapping[str, Any]) -> None:
    _match(f"{at}.plan", said["plan"], wire._PLAN_KEY_RE)
    _match(f"{at}.step", said["step"], PLAN_ID)


def _target_ref(at: str, value: object) -> None:
    _step(at, _fields(at, value, TargetRef))


def _digest(at: str, value: object) -> None:
    _match(at, value, wire.MAP_DIGEST_RE)


def _proposal_id(at: str, value: object) -> None:
    _match(at, value, MAP_PROPOSAL_ID_RE)


def check_preview_reply(value: object) -> PreviewReply:
    reply = _fields("reply", value, PreviewReply)
    wire.check_project(reply["project"], "reply.project")
    _count("reply.rev", reply["rev"])
    _count("reply.read_at", reply["read_at"])
    _proposal_id("reply.proposal", reply["proposal"])
    goal = _fields("reply.goal", reply["goal"], proposals.ProposalGoal)
    goal_routes._goal_id("reply.goal.id", goal["id"])
    _rev("reply.goal.rev", goal["rev"])
    _line("reply.goal.title", goal["title"])
    case = _fields("reply.case", reply["case"], proposals.ProposalCase)
    case_routes._case_id("reply.case.id", case["id"])
    _line("reply.case.title", case["title"])
    _maybe("reply.case.conditions", case["conditions"], _line)
    _one_of("reply.case.state", case["state"], MAP_CASE_STATES)
    _question("reply.question", reply["question"])
    parts = _fields("reply.parts", reply["parts"], Parts)
    for name, part in parts.items():
        _part(f"reply.parts.{name}", part)
    _one_of("reply.check", reply["check"], MAP_CHECK_KINDS)
    _outcomes("reply.outcomes", reply["outcomes"])
    evidence = [
        _evidence(at, each) for at, each in _items("reply.evidence", reply["evidence"], least=1, most=MAP_PROPOSAL_EVIDENCE_MAX)
    ]
    _CHECKS.distinct("reply.evidence", [each["ref"] for each in evidence])
    _count("reply.independent", reply["independent"])
    for at, each in _items("reply.also", reply["also"], most=wire.MAP_PAGE_MAX):
        _asked(at, each)
    for at, each in _items("reply.others", reply["others"], most=wire.MAP_PAGE_MAX):
        _other(at, each)
    for at, each in _items("reply.targets", reply["targets"], most=MAP_TARGETS_MAX):
        _option(at, _fields(at, each, proposals.TargetOption))
    _maybe("reply.target", reply["target"], _target)
    text = _fields("reply.text", reply["text"], TextState)
    for name in ("draft", "now"):
        _maybe(f"reply.text.{name}", text[name], _long)
    if text["blocked"] is not None:
        _one_of("reply.text.blocked", text["blocked"], MAP_TEXT_BLOCKED)
    _count("reply.text.room", text["room"])
    _maybe("reply.key", reply["key"], _digest)
    _maybe("reply.kept", reply["kept"], _proposal)
    _agrees(reply, evidence)
    return cast(PreviewReply, reply)


def _agrees(reply: Mapping[str, Any], evidence: list[dict[str, Any]]) -> None:
    """What the parts of a preview may not say together."""
    if reply["goal"]["rev"] > reply["rev"]:
        raise wire.MapInvalid("reply.goal.rev", "is not newer than the view")
    if reply["parts"]["question"]["text"] is None:
        raise wire.MapInvalid("reply.parts.question.text", "is what is asked")
    sides = [MAP_PROPOSAL_SIDES.index(each["side"]) for each in evidence]
    if sides != sorted(sides):
        raise wire.MapInvalid("reply.evidence", "has what is against the case first, and what only asks last")
    text = reply["text"]
    if text["now"] is None and text["blocked"] is not None:
        raise wire.MapInvalid("reply.text.blocked", "is of a text")
    backed = any(each["side"] != "asks" and each["title"] is not None for each in evidence)
    if (reply["key"] is not None) != (backed and text["now"] is not None and text["blocked"] is None):
        raise wire.MapInvalid(
            "reply.key", "is there for a text that may be approved: something that was read backs it, and nothing stops it"
        )
    if reply["kept"] is not None and reply["kept"]["proposal"] != reply["proposal"]:
        raise wire.MapInvalid("reply.kept.proposal", "is this one")


def _part(at: str, value: object) -> None:
    part = _fields(at, value, proposals.Part)
    _maybe(f"{at}.text", part["text"], _words)
    if part["blocked"] is not None:
        _one_of(f"{at}.blocked", part["blocked"], MAP_PART_BLOCKED)
        if part["text"] is None:
            raise wire.MapInvalid(f"{at}.blocked", "is of words that somebody said")


def _outcomes(at: str, value: object) -> None:
    for place, each in _items(at, value, least=2, most=2):
        outcome = _fields(place, each, proposals.Outcome)
        _one_of(f"{place}.leads_to", outcome["leads_to"], MAP_LEADS_TO)
        _maybe(f"{place}.text", outcome["text"], _words)


def _proof(at: str, proof: Mapping[str, Any]) -> None:
    """What a preview and a record both have of a piece of evidence."""
    ref = proof["ref"]
    if isinstance(ref, str) and ref.startswith(("f-", "review-")):
        case_routes._ref(f"{at}.ref", ref)
    else:
        wire._ref(f"{at}.ref", ref)
    _one_of(f"{at}.side", proof["side"], MAP_PROPOSAL_SIDES)
    _boolean(f"{at}.travels", proof["travels"])
    _maybe(f"{at}.place", proof["place"], _words)
    _maybe(f"{at}.rev", proof["rev"], _rev)
    _maybe(f"{at}.revision", proof["revision"], _line)
    _digest(f"{at}.digest", proof["digest"])
    if proof["place"] is not None and not proof["travels"]:
        raise wire.MapInvalid(f"{at}.place", "is there for what a worker may see")


def _evidence(at: str, value: object) -> dict[str, Any]:
    proof = _fields(at, value, proposals.Evidence)
    _proof(at, proof)
    _maybe(f"{at}.title", proof["title"], _line)
    _maybe(f"{at}.said", proof["said"], _words)
    _maybe(f"{at}.reason", proof["reason"], _words)
    for place, why in _items(f"{at}.stale", proof["stale"], most=len(MAP_CASE_STALE)):
        _one_of(place, why, MAP_CASE_STALE)
    _maybe(f"{at}.maker", proof["maker"], _line)
    _boolean(f"{at}.same", proof["same"])
    if (proof["reason"] is None) != (proof["side"] == "asks"):
        raise wire.MapInvalid(f"{at}.reason", "is there for what the operator read against the case")
    return proof


def _asked(at: str, value: object) -> None:
    said = _fields(at, value, proposals.Asked)
    _match(f"{at}.ref", said["ref"], wire.MAP_RECORD_ID_RE)
    _line(f"{at}.title", said["title"])
    _maybe(f"{at}.state", said["state"], _line)
    _maybe(f"{at}.maker", said["maker"], _line)
    _boolean(f"{at}.same", said["same"])


def _other(at: str, value: object) -> None:
    said = _fields(at, value, proposals.Other)
    _proposal_id(f"{at}.proposal", said["proposal"])
    _rev(f"{at}.version", said["version"])
    _one_of(f"{at}.act", said["act"], MAP_PROPOSAL_ACTS)
    _count(f"{at}.at", said["at"])
    goal_routes._goal_id(f"{at}.goal", said["goal"])
    _maybe(f"{at}.target", said["target"], _target_ref)


def _option(at: str, said: Mapping[str, Any]) -> None:
    _step(at, said)
    _line(f"{at}.plan_title", said["plan_title"])
    _line(f"{at}.title", said["title"])


def _target(at: str, value: object) -> None:
    said = _fields(at, value, proposals.Target)
    _option(at, said)
    _line(f"{at}.state", said["state"])
    _maybe(f"{at}.notes", said["notes"], _long)
    _digest(f"{at}.revision", said["revision"])


def _proposal(at: str, value: object) -> None:
    said = _fields(at, value, Proposal)
    _proposal_id(f"{at}.proposal", said["proposal"])
    for name in ("version", "rev", "goal_rev"):
        _rev(f"{at}.{name}", said[name])
    _count(f"{at}.at", said["at"])
    approved = _one_of(f"{at}.act", said["act"], MAP_PROPOSAL_ACTS) == "approve"
    goal_routes._goal_id(f"{at}.goal", said["goal"])
    _maybe(f"{at}.case", said["case"], case_routes._case_id)
    _question(f"{at}.question", said["question"])
    if said["target"] is not None:
        target = _fields(f"{at}.target", said["target"], proposals.KeptTarget)
        _step(f"{at}.target", target)
        _maybe(f"{at}.target.revision", target["revision"], _digest)
    for place, each in _items(f"{at}.evidence", said["evidence"], most=MAP_PROPOSAL_EVIDENCE_MAX):
        _proof(place, _fields(place, each, proposals.KeptEvidence))
    _maybe(f"{at}.key", said["key"], _digest)
    _maybe(f"{at}.says", said["says"], _says)
    broken = [_one_of(place, why, MAP_PROPOSAL_BROKEN) for place, why in _items(f"{at}.broken", said["broken"])]
    _CHECKS.distinct(f"{at}.broken", broken)
    _boolean(f"{at}.there", said["there"])
    for name in ("case", "key"):
        if (said[name] is not None) != approved:
            raise wire.MapInvalid(f"{at}.{name}", "is there for an approval")
    if bool(said["evidence"]) != approved:
        raise wire.MapInvalid(f"{at}.evidence", "is that of an approval")
    if broken and not approved:
        raise wire.MapInvalid(f"{at}.broken", "is of an approval")
    if (said["says"] is not None) != (approved and "purged" not in broken):
        raise wire.MapInvalid(f"{at}.says", "is there for an approval until what it was made of is removed")
    if said["there"] and (said["says"] is None or said["target"] is None):
        raise wire.MapInvalid(f"{at}.there", "is of a text that was approved for a step")


def _says(at: str, value: object) -> None:
    said = _fields(at, value, proposals.Says)
    _words(f"{at}.question", said["question"])
    _maybe(f"{at}.check", said["check"], _words)
    _outcomes(f"{at}.outcomes", said["outcomes"])
    _maybe(f"{at}.stop", said["stop"], _words)
    _long(f"{at}.text", said["text"])


def check_proposals_reply(value: object) -> ProposalsReply:
    reply = _fields("reply", value, ProposalsReply)
    wire.check_project(reply["project"], "reply.project")
    for name in ("rev", "read_at", "more"):
        _count(f"reply.{name}", reply[name])
    rows = _items("reply.proposals", reply["proposals"], most=MAP_PROPOSALS_MAX)
    for at, each in rows:
        _proposal(at, each)
    _CHECKS.distinct("reply.proposals", [each["proposal"] for _at, each in rows])
    revs = [each["rev"] for _at, each in rows]
    if revs != sorted(revs, reverse=True) or (revs and revs[0] > reply["rev"]):
        raise wire.MapInvalid("reply.proposals", "come with the newest first, and none is newer than the view")
    return cast(ProposalsReply, reply)


def check_receipt(value: object) -> Receipt:
    reply = _fields("reply", value, Receipt)
    wire._ok(reply)
    _rev("reply.rev", reply["rev"])
    _proposal("reply.proposal", reply["proposal"])
    _boolean("reply.replayed", reply["replayed"])
    return cast(Receipt, reply)


def check_proposals_error(value: object) -> wire.ErrorReply:
    return wire.check_part_refusal(value, proposals.KIND, Current, _current)


def _current(at: str, current: Mapping[str, Any]) -> None:
    _proposal_id(f"{at}.proposal", current["proposal"])
    _count(f"{at}.version", current["version"])


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _preview(call: MapCall, asked: PreviewRequest) -> PreviewReply:
    made = proposals.preview(call, asked)
    basis, view = made.basis, made.look.view
    listed = proposals.proposals_of(view.own(proposals.KIND))
    kept = [each for each in listed if each["proposal"] == made.id]
    against = made.look.evidence
    assert against is not None  # the look was at a goal
    call.check_on()
    return {
        "project": view.project,
        "rev": view.rev,
        "read_at": view.read_at,
        "proposal": made.id,
        "goal": {"id": basis.goal["id"], "rev": basis.goal["rev"], "title": basis.goal["title"]},
        "case": basis.case,
        "question": asked["question"],
        "parts": cast(Parts, dict(basis.parts)),
        "check": basis.said["check"]["kind"],
        "outcomes": basis.said["outcomes"],
        "evidence": basis.evidence,
        "independent": proposals.independent(against, basis),
        "also": proposals.also_asked(made),
        "others": proposals.others_of(listed, made),
        "targets": proposals.targets_of(call, basis.goal),
        "target": basis.target,
        "text": {"draft": made.draft, "now": made.text, "blocked": made.blocked, "room": proposals.room_of(basis.target)},
        "key": made.key,
        "kept": next(iter(proposals.recheck(call, kept)), None),
    }


def _proposals(call: MapCall, _asked: ProposalsRequest) -> ProposalsReply:
    store, project = call.rack.store, call.project.id
    listed = proposals.proposals_of(store.read_as_of(project).own(proposals.KIND))
    shown = proposals.recheck(call, listed[:MAP_PROPOSALS_MAX])
    view = store.read_as_of(project)
    return {
        "project": view.project,
        "rev": view.rev,
        "read_at": view.read_at,
        "proposals": shown,
        "more": max(len(listed) - MAP_PROPOSALS_MAX, 0),
    }


def _approve(call: MapCall, asked: ApproveRequest) -> Receipt:
    return _receipt(proposals.approve_text(call, asked))


def _decline(call: MapCall, asked: DeclineRequest) -> Receipt:
    return _receipt(proposals.decline_text(call, asked))


def _receipt(changed: proposals.Changed) -> Receipt:
    return {"ok": True, "rev": changed.rev, "proposal": changed.proposal, "replayed": changed.replayed}


_ANSWERS: Mapping[str, tuple[Callable[[MapCall, Any], object], Callable[[object], object]]] = {
    "preview_followup": (_preview, check_preview_reply),
    "approve_text": (_approve, check_receipt),
    "decline_text": (_decline, check_receipt),
    "proposals": (_proposals, check_proposals_reply),
}
OPS: Mapping[str, Op] = MappingProxyType(
    {
        name: Op(MAP_PROPOSAL_OPS[name], check_proposal_request, for_no_session(answer, NOT_A_SESSION), check)
        for name, (answer, check) in _ANSWERS.items()
    }
)
