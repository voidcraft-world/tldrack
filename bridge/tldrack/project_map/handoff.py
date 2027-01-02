"""One approved text on its way to one step of one plan: what the operator is shown, what the CLI is given, and what has to hold at the write.

WHO DOES WHAT. The operator approves a text for a step (`proposals.py`). `show_note` shows it again with what speaks against it, and the page
has the command that adds it. The operator runs that command in a session that they have. The CLI asks `take_note` what the text is, and
writes it with `tldrack plan note`, the plan's only writer. Showing and taking keep nothing, start nothing and tell nobody, and the bridge
opens no plan: what it knows of one is its mirror (`plans.py`).

THE REFERENCE IS THE DIGEST OF THE APPROVAL (`proposals.py`: a `key` is of all that was on the screen). So it is of one text, for one step as
that was, and it says nothing of either. Only the operator's page is ever told it, and a session has it once the operator gave it one. It
outlives a restart, and needs no record of its own. The command has the reference and no word of anybody, so there is nothing in it to quote.

`take_note` IS A SESSION'S, and of the project that it works in: another repository's session hears that there is no such note. It gives the
text only while nothing of the approval is broken, and never says what is: one of the reasons is a lesson, and no session may learn of one
(`visibility.py`). Whether it holds is worked out on what the operator sees (`_AS_APPROVED`), findings and reviews too, because it was
approved on that. All that a session has of it is that the text is there or not. The reply always says which line it would be (`line`, a
digest), so that one that is there already can be told from one that is not.

AT THE WRITE, under the plan's lock (`add_approved`, called from `plan_cli.py`), in this order:

1. the step has the line: nothing is written. So a press that is repeated after a lost answer finds the note that is there, whatever became
   of the approval since;
2. the bridge, asked again with the lock held, gives the text;
3. the step in the FILE is the step that was approved. The mirror may be behind it: another worktree writes the same file, and a push can fail.

WHICH FILE: the one whose path has the plan's key (`approved_path`). A path comes out of the mirror, which takes any that a local caller pushed, and
the CLI's output is read by an agent. So one that could not be in a prompt (`plan_ask.py`) is never sent, and the operator names the file.

THE WIRE is `schemas/src/map-handoff.ts`, which owns the shapes. This is its Python twin, and both replay `schemas/tests/fixtures/map-handoff.json`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack import plan_doc, plan_file
from tldrack.plan_ask import PATH_MAX, path_for_prompt
from tldrack.plan_doc import PlanError
from tldrack.project_map import proposal_routes, proposals, wire
from tldrack.project_map.access import NOT_ENROLLED, Caller, own_project
from tldrack.project_map.erased import is_erased
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.run_sources import shown_line
from tldrack.project_map.store import MapRefused

MAP_HANDOFF_OPS: Mapping[str, str] = MappingProxyType({"show_note": "operator", "take_note": "session"})
NOT_A_SESSION = "what the operator hands on is the operator's alone to look at: a session takes the one that it was given"
NO_NOTE = "this session's project has no approved note with that reference"
NO_TEXT = "this project has no such approved text"
NO_STEP = "that text is for a plan that is not there yet: NEW PLAN on the PLANS page starts one"
NO_PLAN = "the rack has no such plan or step now: `tldrack plan sync --plan <file>` tells it"
NO_LONGER = "the approval of this note no longer holds, so nothing was written: the project map's ROADMAP says why"
TOO_OLD = "this bridge hands no note on yet: restart it (↻ › Restart bridge)"
MOVED = "the approval changed while this ran, so nothing was written: run it again"
NAME_IT = "the rack cannot name the plan's file here: add --plan <file>"
OTHER_PLAN = "{path} is not the plan that the note was approved for, so nothing was written"

#: Whose view an approval is compared with (module note). It is for the comparison alone, and never for what is answered.
_AS_APPROVED = Caller(not_operator=None, page=True)

_count, _digest = proposal_routes._count, proposal_routes._digest
_line, _long, _maybe = proposal_routes._line, proposal_routes._long, proposal_routes._maybe
_fields, _items, _match, _one_of = (
    proposal_routes._fields,
    proposal_routes._items,
    proposal_routes._match,
    proposal_routes._one_of,
)


class ShowRequest(TypedDict):
    op: str
    project: str
    proposal: str


class TakeRequest(TypedDict):
    op: str
    ref: str


class NoteStep(TypedDict):
    """The step as the rack has it now, in any state."""

    plan_title: str
    title: str
    state: str


class ShowReply(TypedDict):
    """`evidence` is what it rests on as that reads now, and empty when nobody can say."""

    project: wire.ProjectRef
    rev: int
    read_at: int
    proposal: proposals.Proposal
    evidence: list[proposals.Evidence]
    step: NoteStep | None


class TakeReply(TypedDict):
    """`path` null: the operator has to name the file. `line` null: the words were removed. `text` null: it may not be written."""

    project: str
    plan: str
    path: str | None
    step: str
    revision: str
    line: str | None
    text: str | None


# ── The checks ────────────────────────────────────────────────────────────────────────────────────────────────────


def check_handoff_request(value: object) -> Mapping[str, Any]:
    said = proposal_routes._CHECKS.mapping("request", value)
    op = _one_of("request.op", said.get("op"), tuple(MAP_HANDOFF_OPS))
    asked = _fields("request", said, ShowRequest if op == "show_note" else TakeRequest)
    if op == "take_note":
        _digest("request.ref", asked["ref"])
        return asked
    _match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    proposal_routes._proposal_id("request.proposal", asked["proposal"])
    return asked


def check_show_reply(value: object) -> ShowReply:
    reply = _fields("reply", value, ShowReply)
    wire.check_project(reply["project"], "reply.project")
    _count("reply.rev", reply["rev"])
    _count("reply.read_at", reply["read_at"])
    proposal_routes._proposal("reply.proposal", reply["proposal"])
    if reply["proposal"]["act"] != "approve":
        raise wire.MapInvalid("reply.proposal.act", "is an approval")
    for at, each in _items("reply.evidence", reply["evidence"], most=proposals.MAP_PROPOSAL_EVIDENCE_MAX):
        proposal_routes._evidence(at, each)
    if not reply["evidence"] and not reply["proposal"]["broken"]:
        raise wire.MapInvalid("reply.evidence", "is there while the approval holds")
    _maybe("reply.step", reply["step"], _step)
    if reply["step"] is not None and reply["proposal"]["target"] is None:
        raise wire.MapInvalid("reply.step", "is of a text that was approved for a step")
    return cast(ShowReply, reply)


def _step(at: str, value: object) -> None:
    for name, text in _fields(at, value, NoteStep).items():
        _line(f"{at}.{name}", text)


def check_take_reply(value: object) -> TakeReply:
    reply = _fields("reply", value, TakeReply)
    _match("reply.project", reply["project"], wire.MAP_PROJECT_ID_RE)
    proposal_routes._step("reply", reply)
    if reply["path"] is not None and _sendable(reply["path"]) is None:
        raise wire.MapInvalid("reply.path", "is a path that may be in a prompt")
    _digest("reply.revision", reply["revision"])
    _maybe("reply.line", reply["line"], _digest)
    _maybe("reply.text", reply["text"], _long)
    if reply["text"] is not None and reply["line"] != line_digest(reply["text"]):
        raise wire.MapInvalid("reply.line", "is that of the text")
    return cast(TakeReply, reply)


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _show(call: MapCall, asked: ShowRequest) -> ShowReply:
    store, project = call.rack.store, call.project.id
    listed = proposals.proposals_of(store.read_as_of(project).own(proposals.KIND))
    last = next((each for each in listed if each["proposal"] == asked["proposal"] and each["act"] == "approve"), None)
    if last is None:
        raise MapRefused("unknown_ref", NO_TEXT)
    ((proposal, basis),) = proposals.rechecked(call, [last])
    found, view = proposals.kept_step(call, proposal), store.read_as_of(project)
    call.check_on()
    return {
        "project": view.project,
        "rev": view.rev,
        "read_at": view.read_at,
        "proposal": proposal,
        "evidence": basis.evidence if basis is not None else [],
        "step": _step_as_it_is(call, *found) if found is not None else None,
    }


def _step_as_it_is(call: MapCall, key: str, plan: dict[str, Any], step: dict[str, Any]) -> NoteStep:
    named = proposals.option_of(call, key, plan, step)
    return {"plan_title": named["plan_title"], "title": named["title"], "state": shown_line(step["state"], "unknown")}


def _take(call: MapCall, asked: TakeRequest) -> TakeReply:
    store = call.rack.store
    own = own_project(store, call.caller)
    if own is None:
        raise MapRefused("unknown_project", NOT_ENROLLED)
    scoped = MapCall(call.rack, _AS_APPROVED, store.opened(own.id))
    changes = [each for each in store.read_as_of(own.id).own(proposals.KIND) if each.said["key"] == asked["ref"]]
    if not changes:
        raise MapRefused("unknown_ref", NO_NOTE)
    (kept,) = proposals.recheck(scoped, proposals.proposals_of(changes))
    target, says = kept["target"], kept["says"]
    if target is None:
        raise MapRefused("bad_transition", NO_STEP)
    held = call.rack.plans.get(target["plan"])
    if held is None:
        raise MapRefused("unknown_ref", NO_PLAN)
    scoped.check_on()
    return {
        "project": own.id,
        "plan": target["plan"],
        "path": _sendable(held["path"]),
        "step": target["step"],
        "revision": cast(str, target["revision"]),
        "line": line_digest(says["text"]) if says is not None else None,
        "text": says["text"] if says is not None and not kept["broken"] and not is_erased(says["text"]) else None,
    }


def _sendable(path: object) -> str | None:
    try:
        named = path_for_prompt(path, PATH_MAX, "the plan's path", absolute=True)
    except PlanError:
        return None
    return named if named == path else None


OPS: Mapping[str, Op] = MappingProxyType(
    {
        "show_note": Op("operator", check_handoff_request, for_no_session(_show, NOT_A_SESSION), check_show_reply),
        "take_note": Op("session", check_handoff_request, _take, check_take_reply, scoped=False),
    }
)


# ── The CLI's side ────────────────────────────────────────────────────────────────────────────────────────────────


def line_digest(text: str) -> str:
    """Of a text as a plan's note has it."""
    return f"sha256:{hashlib.sha256(proposals.one_line(text).encode('utf-8')).hexdigest()}"


def approved_path(taken: TakeReply, named: Path | None) -> Path:
    """The file to write (module note: which file). `named`: the operator's, and it has to be that one."""
    if named is None and taken["path"] is None:
        raise PlanError(NAME_IT)
    path = plan_file.main_copy(named if named is not None else Path(cast(str, taken["path"])))
    if plan_file.plan_key(path) != taken["plan"]:
        raise PlanError(OTHER_PLAN.format(path=path))
    return path


def add_approved(plan: dict, first: TakeReply, ask: Callable[[], TakeReply]) -> bool:
    """Add the note to the plan that was just read, or say with False that it is there (module note: at the write). `first` is what the file was
    found by, and `ask` asks the bridge again, with the lock held."""
    step = plan_doc.step_of(plan, first["step"])
    if first["line"] in {line_digest(line) for line in plan_doc.note_lines(step.get("notes"))}:
        return False
    again = ask()
    if {**again, "text": None} != {**first, "text": None}:
        raise PlanError(MOVED)
    if again["text"] is None:
        raise PlanError(NO_LONGER)
    as_kept = plan_doc.step_of(plan_doc.canonical(plan), first["step"])
    if proposals.step_revision(first["plan"], as_kept) != first["revision"]:
        raise PlanError(
            f"{first['step']} changed since the note was approved (it is {step['state']} now), so nothing was written"
        )
    return plan_doc.add_note(plan, first["step"], again["text"])
