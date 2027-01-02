"""Hand one approved text to PLAYBOOKS. The operator chooses the destination and explicitly releases a command.
Only a project pane can deliver it. The command contains neither the words nor a path. Its random handle refers
to a short-lived choice in this bridge, never to a stored copy of the approval. A restart forgets choices.

Only books whose agent steps all work in saved directories of this project qualify. The added check waits for
all existing steps to finish. It carries exactly the approved text. Further edits belong to PLAYBOOKS, as do the
decisions to accept, join or run. The pane gets a receipt or a refusal without any source text.
"""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, TypedDict

from tldrack.playbooks import wire as books
from tldrack.playbooks.routes import PlaybookRoutes
from tldrack.playbooks.step_routes import answer_draft
from tldrack.project_map import proposals, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.erased import is_erased
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.store import MapRefused
from tldrack.wire_checks import Checks

MAP_HANDOFF_RE = re.compile(r"[0-9a-f]{32}")
MAP_PLAYBOOK_OPS: Mapping[str, str] = MappingProxyType(
    {
        "playbook_choices": "operator",
        "prepare_playbook_draft": "operator",
        "playbook_receipt": "operator",
        "submit_playbook_draft": "session",
    }
)
_CHECK = Checks(wire.MapInvalid)
_MOVED = "the playbook or a saved directory changed: choose again"
_GONE = "this command is no longer available: prepare the draft again"
_PRIVATE = "only the operator may choose a playbook or release a command"


class ChoicesRequest(TypedDict):
    op: str
    project: str


class PrepareRequest(TypedDict):
    op: str
    project: str
    proposal: str
    version: int
    choice: str


class DeliveryRequest(TypedDict):
    op: str
    project: str
    handle: str


class Choice(TypedDict):
    choice: str
    book: str
    rev: int
    title: str
    directory: str


class ChoicesReply(TypedDict):
    choices: list[Choice]


class Prepared(TypedDict):
    handle: str


class Receipt(TypedDict):
    draft: str | None


def check_request(value: object) -> Mapping[str, Any]:
    said = _CHECK.mapping("request", value)
    op = _CHECK.one_of("request.op", said.get("op"), tuple(MAP_PLAYBOOK_OPS))
    shape = {"playbook_choices": ChoicesRequest, "prepare_playbook_draft": PrepareRequest}.get(op, DeliveryRequest)
    _CHECK.fields("request", said, shape)
    _CHECK.match("request.project", said["project"], wire.MAP_PROJECT_ID_RE)
    if "proposal" in said:
        _CHECK.match("request.proposal", said["proposal"], proposals.MAP_PROPOSAL_ID_RE)
        wire._rev("request.version", said["version"])
        _CHECK.match("request.choice", said["choice"], wire.MAP_DIGEST_RE)
    if "handle" in said:
        _CHECK.match("request.handle", said["handle"], MAP_HANDOFF_RE)
    return said


def _choices_reply(value: object) -> None:
    reply = _CHECK.fields("reply", value, ChoicesReply)
    for at, row in _CHECK.items("reply.choices", reply["choices"], most=books.PLAYBOOKS_MAX * books.PLAYBOOK_STEPS_MAX):
        item = _CHECK.fields(at, row, Choice)
        _CHECK.match(f"{at}.choice", item["choice"], wire.MAP_DIGEST_RE)
        _CHECK.match(f"{at}.book", item["book"], books.PLAYBOOK_ID_RE)
        wire._rev(f"{at}.rev", item["rev"])
        wire._line(f"{at}.title", item["title"], books.PLAYBOOK_TITLE_MAX)
        wire._text(f"{at}.directory", item["directory"], books.PLAYBOOK_DIRECTORY_MAX)
        _CHECK.match(f"{at}.directory", item["directory"], books.PLAYBOOK_DIRECTORY_RE)


def _prepared(value: object) -> None:
    row = _CHECK.fields("reply", value, Prepared)
    _CHECK.match("reply.handle", row["handle"], MAP_HANDOFF_RE)


def _receipt(value: object) -> None:
    row = _CHECK.fields("reply", value, Receipt)
    wire._maybe("reply.draft", row["draft"], lambda at, draft: _CHECK.match(at, draft, books.PLAYBOOK_DRAFT_RE))


@dataclass
class Offer:
    request: PrepareRequest
    reviewer: Caller
    expires: float
    lineage: str | None = None
    draft: str | None = None


@dataclass
class Handoffs:
    routes: PlaybookRoutes
    offers: dict[str, Offer] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


def _enabled(call: MapCall) -> Handoffs:
    call.check_on()
    handoffs = call.rack.handoffs
    if handoffs is None or not handoffs.routes.engine.rack.on():
        raise MapRefused("bad_transition", "PLAYBOOKS is off")
    return handoffs


def _directories(call: MapCall) -> dict[str, tuple[int, int]]:
    """A directory replaced under the same name also invalidates the choice."""
    saved = {}
    for path in _enabled(call).routes.saved_directories():
        home = call.rack.store.project_at(path)
        if home and home.id == call.project.id and os.path.isdir(path):
            info = os.stat(path)
            saved[path] = (info.st_dev, info.st_ino)
    return saved


def _choice_key(project: str, book: str, rev: int, paths: list[str], saved: Mapping[str, tuple[int, int]], path: str) -> str:
    stamp = [(name, saved.get(name)) for name in paths]
    return proposals._digest([project, book, rev, stamp, path])


def _choices(call: MapCall, _asked: ChoicesRequest) -> ChoicesReply:
    saved = _directories(call)
    choices: list[Choice] = []
    store = _enabled(call).routes.engine.store
    with store.db.read() as conn:
        conn.execute("BEGIN")
        rows = conn.execute(
            "SELECT p.id, p.rev, p.seq, json_extract(s.value, '$.directory') AS directory "
            "FROM playbooks p JOIN playbook_revisions v ON v.playbook=p.seq AND v.rev=p.rev, json_each(v.body, '$.steps') s "
            "WHERE p.archived=0 AND json_extract(s.value, '$.kind')='agent' ORDER BY p.seq DESC, s.key"
        )
        groups: dict[tuple[str, int, int], dict[str, None]] = {}
        for book, rev, seq, path in rows:
            groups.setdefault((book, rev, seq), {})[path] = None
        for (book, rev, seq), paths in groups.items():
            if not paths.keys() <= saved.keys():
                continue
            title = conn.execute(
                "SELECT json_extract(body, '$.title') FROM playbook_revisions WHERE playbook=? AND rev=?", (seq, rev)
            ).fetchone()[0]
            for path in paths:
                key = _choice_key(call.project.id, book, rev, list(paths), saved, path)
                choices.append(Choice(choice=key, book=book, rev=rev, title=title, directory=path))
    _enabled(call)
    return {"choices": choices}


def _approved(call: MapCall, asked: PrepareRequest) -> str:
    view = call.rack.store.read_as_of(call.project.id)
    kept = proposals.proposals_of(view.own(proposals.KIND))
    named = [one for one in kept if one["proposal"] == asked["proposal"] and one["version"] == asked["version"]]
    for one in proposals.recheck(call, named):
        if one["act"] == "approve" and not one["broken"] and one["says"] is not None and not is_erased(one["says"]["text"]):
            return one["says"]["text"]
    raise MapRefused("stale_rev", "the text no longer holds: review it again")


def prepare_playbook_draft(call: MapCall, asked: PrepareRequest) -> books.Propose:
    """Rebuild from both owners each time. Never take a body, a path or an instruction from the pane."""
    options = _choices(call, {"op": "playbook_choices", "project": call.project.id})
    target = next((one for one in options["choices"] if one["choice"] == asked["choice"]), None)
    if target is None:
        raise MapRefused("stale_rev", _MOVED)
    store = _enabled(call).routes.engine.store
    version = store.version({"id": target["book"], "rev": target["rev"]})["version"]
    if not version:
        raise MapRefused("stale_rev", _MOVED)
    body = version["body"]
    steps = body["steps"]
    ids = [one["id"] for one in steps]
    before = {parent for one in steps for parent in one["after"]}
    after = [name for name in ids if name not in before]
    name = next(f"check{i}" for i in range(1, len(ids) + 2) if f"check{i}" not in ids)
    text = _approved(call, asked)
    step = {
        "kind": "agent",
        "id": name,
        "title": "Check the result",
        "after": after,
        "directory": target["directory"],
        "instruction": text,
        "ask_first": True,
    }
    try:
        return books.check_propose({"id": target["book"], "if_rev": target["rev"], "body": {**body, "steps": [*steps, step]}})
    except books.PlaybookInvalid:
        raise MapRefused("invalid", "there is no room for this check in that playbook") from None


def _prepare(call: MapCall, asked: PrepareRequest) -> Prepared:
    prepare_playbook_draft(call, asked)
    handoffs = _enabled(call)
    with handoffs.lock:
        now = time.monotonic()
        handoffs.offers = {key: value for key, value in handoffs.offers.items() if value.expires > now}
        if len(handoffs.offers) >= 100:
            raise MapRefused("full", "too many commands are waiting: try again in ten minutes")
        handle = secrets.token_hex(16)
        handoffs.offers[handle] = Offer(asked, call.caller, now + 600)
    return {"handle": handle}


def _offer(handoffs: Handoffs, asked: DeliveryRequest) -> Offer:
    offer = handoffs.offers.get(asked["handle"])
    if offer is None or offer.request["project"] != asked["project"] or offer.expires <= time.monotonic():
        raise MapRefused("unknown_ref", _GONE)
    return offer


def _status(call: MapCall, asked: DeliveryRequest) -> Receipt:
    handoffs = _enabled(call)
    with handoffs.lock:
        return {"draft": _offer(handoffs, asked).draft}


def _submit(call: MapCall, asked: DeliveryRequest) -> Receipt:
    actor = call.caller.actor()
    if not call.caller.pane:
        raise MapRefused("no_session", "submit from a rack pane")
    handoffs = _enabled(call)
    with handoffs.lock:
        offer = _offer(handoffs, asked)
        if offer.lineage is not None and offer.lineage != actor["lineage"]:
            raise MapRefused("unknown_ref", _GONE)
        if offer.draft is None:
            # Only the operator who released this command can assess its private evidence. Never return that view to the pane.
            review = MapCall(call.rack, offer.reviewer, call.project)
            draft = prepare_playbook_draft(review, offer.request)
            author = books.DraftAuthor(lineage=actor["lineage"], name=actor["name"])

            def still_saved() -> list[str]:
                saved = _directories(call)
                steps = draft["body"]["steps"]
                paths = list(dict.fromkeys(step["directory"] for step in steps if step["kind"] == "agent"))
                key = _choice_key(call.project.id, draft["id"], draft["if_rev"], paths, saved, steps[-1]["directory"])
                if key != offer.request["choice"]:
                    raise MapRefused("stale_rev", _MOVED)
                if _approved(review, offer.request) != steps[-1]["instruction"]:
                    raise MapRefused("stale_rev", "the reviewed text changed")
                _enabled(call)
                return list(saved)

            offer.lineage = author["lineage"]
            status, reply = answer_draft(handoffs.routes.engine, draft, lambda: author, still_saved)
            if status == 500:
                raise ValueError("draft not confirmed")
            if status != 200:
                raise MapRefused("bad_transition", "PLAYBOOKS refused this draft: check the book and directories again")
            offer.draft = reply["draft"]
        return {"draft": offer.draft}


OPS: Mapping[str, Op] = MappingProxyType(
    {
        name: Op(
            MAP_PLAYBOOK_OPS[name],
            check_request,
            answer if name == "submit_playbook_draft" else for_no_session(answer, _PRIVATE),
            check,
        )
        for name, (answer, check) in {
            "playbook_choices": (_choices, _choices_reply),
            "prepare_playbook_draft": (_prepare, _prepared),
            "playbook_receipt": (_status, _receipt),
            "submit_playbook_draft": (_submit, _receipt),
        }.items()
    }
)
