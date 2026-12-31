"""Going on where the operator left a project: what is asked, what answers it, and the checks of both.

THE WIRE is `schemas/src/map-return.ts`, which owns every shape and what a page may send: see the notes there. This is its Python
twin. `schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-return.json`.
How a point is kept and moved: owned by `return_point.py`, see the note there.

`return_point` is the only op that says what a point holds. It looks first at whether the project still has that, and reads its run
again as `select` does (`reads.open_run`), so that what it says of now is of now.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.findings import FINDING_ERROR_MAX
from tldrack.project_map import wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.ops import MapCall, Op
from tldrack.project_map.reads import Opened, as_it_is_now, open_run
from tldrack.project_map.return_point import Held, ReturnPoint, ReturnPoints, still_open
from tldrack.project_map.store import MapRefused, MapView
from tldrack.wire_checks import Checks

MAP_RETURN_POINTS = ("focus", "reviewed")
MAP_RETURN_CHANGES = ("same", "changed", "unknown")
MAP_RETURN_OPS: Mapping[str, str] = MappingProxyType(
    {
        "return_point": "operator",
        "remember_focus": "operator",
        "acknowledge_through": "operator",
        "undo_return": "operator",
        "clear_return": "operator",
        "forget_return": "operator",
    }
)


class ReturnRequest(TypedDict):
    op: str
    project: str


class RememberRequest(TypedDict):
    op: str
    project: str
    if_rev: int
    ref: str
    rev: int
    known_at: int | None


class AcknowledgeRequest(TypedDict):
    op: str
    project: str
    if_rev: int
    through: int


class ChangeRequest(TypedDict):
    op: str
    project: str
    point: str
    if_rev: int


class Focus(TypedDict):
    ref: str
    rev: int
    known_at: int | None
    at: int
    seen: wire.SourceRef | wire.Record
    now: wire.SourceRef | wire.Record
    changed: str


class FocusState(TypedDict):
    rev: int
    can_undo: bool
    lost: bool
    point: Focus | None


class Reviewed(TypedDict):
    through: int
    at: int


class ReviewedState(TypedDict):
    rev: int
    can_undo: bool
    point: Reviewed | None


class ReturnReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    read_at: int
    focus: FocusState
    reviewed: ReviewedState


class MovedReply(TypedDict):
    ok: bool
    point: str
    rev: int
    can_undo: bool
    replayed: bool


class Current(TypedDict):
    kind: str
    point: str
    rev: int
    can_undo: bool


_CHECKS = Checks(wire.MapInvalid)
_fields, _match, _whole, _bool, _one_of = _CHECKS.fields, _CHECKS.match, _CHECKS.whole, _CHECKS.boolean, _CHECKS.one_of


# ── A request ─────────────────────────────────────────────────────────────────────────────────────────────────────


def check_return_request(value: object) -> Mapping[str, Any]:
    at = "request"
    said = _CHECKS.mapping(at, value)
    op = _one_of(f"{at}.op", said.get("op"), tuple(MAP_RETURN_OPS))
    shapes: Mapping[str, type] = {
        "return_point": ReturnRequest,
        "remember_focus": RememberRequest,
        "acknowledge_through": AcknowledgeRequest,
    }
    asked = _fields(at, said, shapes.get(op, ChangeRequest))
    _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    if "point" in asked:
        _one_of(f"{at}.point", asked["point"], MAP_RETURN_POINTS)
    if "if_rev" in asked:
        _count(f"{at}.if_rev", asked["if_rev"])
    if op == "remember_focus":
        _ref(f"{at}.ref", asked["ref"])
        _rev(f"{at}.rev", asked["rev"])
        if asked["known_at"] is not None:
            _count(f"{at}.known_at", asked["known_at"])
    if op == "acknowledge_through":
        _rev(f"{at}.through", asked["through"])
    return asked


# ── The replies ───────────────────────────────────────────────────────────────────────────────────────────────────


def check_return_reply(value: object) -> ReturnReply:
    reply = _fields("reply", value, ReturnReply)
    project = wire.check_project(reply["project"], "reply.project")["id"]
    _count("reply.rev", reply["rev"])
    _count("reply.read_at", reply["read_at"])
    at = "reply.focus"
    focus = _standing(at, reply["focus"], FocusState)
    _bool(f"{at}.lost", focus["lost"])
    if focus["point"] is not None:
        _focus(f"{at}.point", focus["point"])
    _never(at, focus)
    if focus["lost"] and focus["point"] is not None:
        raise wire.MapInvalid(f"{at}.lost", "is said of what is not shown")
    at = "reply.reviewed"
    reviewed = _standing(at, reply["reviewed"], ReviewedState)
    if reviewed["point"] is not None:
        point = _fields(f"{at}.point", reviewed["point"], Reviewed)
        _rev(f"{at}.point.through", point["through"])
        _count(f"{at}.point.at", point["at"])
    _never(at, reviewed)
    _together(project, reply["rev"], focus["point"], reviewed["point"])
    return cast(ReturnReply, reply)


def _standing(at: str, value: object, shape: type) -> dict[str, Any]:
    state = _fields(at, value, shape)
    _count(f"{at}.rev", state["rev"])
    _bool(f"{at}.can_undo", state["can_undo"])
    return state


def _never(at: str, state: Mapping[str, Any]) -> None:
    if state["rev"] == 0 and (state["can_undo"] or state.get("lost") or state["point"] is not None):
        raise wire.MapInvalid(f"{at}.rev", "is of a point that was moved, when it holds something")


def _focus(at: str, value: object) -> None:
    focus = _fields(at, value, Focus)
    ref, rev, known_at = focus["ref"], focus["rev"], focus["known_at"]
    _ref(f"{at}.ref", ref)
    _rev(f"{at}.rev", rev)
    if known_at is not None:
        _count(f"{at}.known_at", known_at)
    _count(f"{at}.at", focus["at"])
    seen, now = (cast("Mapping[str, Any]", _item(f"{at}.{name}", focus[name])) for name in ("seen", "now"))
    _one_of(f"{at}.changed", focus["changed"], MAP_RETURN_CHANGES)
    for name, item in (("seen", seen), ("now", now)):
        if item["id"] != ref:
            raise wire.MapInvalid(f"{at}.{name}.id", "is what is in focus")
    if known_at is not None and seen["observed_at"] > known_at:
        raise wire.MapInvalid(f"{at}.seen.observed_at", "is not after the time that it is seen from")
    if "rev" not in now:  # a source, whose revision is not the project's
        return
    if seen["rev"] != rev:
        raise wire.MapInvalid(f"{at}.seen.rev", "is the revision that was looked at")
    if now["rev"] < rev:
        raise wire.MapInvalid(f"{at}.now.rev", "does not go back")
    if (now["rev"] > rev) != (focus["changed"] == "changed"):
        raise wire.MapInvalid(f"{at}.changed", "is said of a record that has a later revision")


def _item(at: str, value: object) -> wire.SourceRef | wire.Record:
    try:
        return wire.check_source(value, at) if "locator" in _CHECKS.mapping(at, value) else wire.check_record(value, at)
    except wire.MapInvalid:
        raise wire.MapInvalid(at, "is a source or a record") from None


def _together(project: str, rev: int, focus: Mapping[str, Any] | None, reviewed: Mapping[str, Any] | None) -> None:
    at = "reply.focus.point"
    if focus is not None:
        for name in ("seen", "now"):
            if focus[name]["project"] != project:
                raise wire.MapInvalid(f"{at}.{name}.project", "is the one project of the reply")
        if focus["rev"] > rev:
            raise wire.MapInvalid(f"{at}.rev", "is not newer than the project")
        if focus["now"].get("rev", 0) > rev:
            raise wire.MapInvalid(f"{at}.now.rev", "is not newer than the project")
    if reviewed is not None and reviewed["through"] > rev:
        raise wire.MapInvalid("reply.reviewed.point.through", "is not newer than the project")


def check_moved_reply(value: object) -> MovedReply:
    reply = _fields("reply", value, MovedReply)
    if reply["ok"] is not True:
        raise wire.MapInvalid("reply.ok", "is true")
    _point_now("reply", reply)
    _bool("reply.replayed", reply["replayed"])
    return cast(MovedReply, reply)


def check_return_error(value: object) -> wire.ErrorReply:
    """A refusal of these ops: as `wire.check_error_reply` has it, but for what is `current`."""
    reply = _fields("reply", value, wire.ErrorReply, optional=("current", "reason"))
    if reply["ok"] is not False:
        raise wire.MapInvalid("reply.ok", "is false")
    _one_of("reply.code", reply["code"], tuple(wire.MAP_REFUSALS))
    _CHECKS.text("reply.error", reply["error"], FINDING_ERROR_MAX)
    if "current" in reply:
        current = _fields("reply.current", reply["current"], Current)
        _one_of("reply.current.kind", current["kind"], ("return_point",))
        _point_now("reply.current", current)
    if "reason" in reply:
        _one_of("reply.reason", reply["reason"], wire.MAP_SCOPE_REASONS)
    if (reply["code"] == "stale_rev") != ("current" in reply):
        raise wire.MapInvalid("reply.current", "comes with a stale revision, and with no other refusal")
    if (reply["code"] == "unplaced") != ("reason" in reply):
        raise wire.MapInvalid("reply.reason", "comes with an unplaced project, and with no other refusal")
    return cast(wire.ErrorReply, reply)


def _point_now(at: str, said: Mapping[str, Any]) -> None:
    _one_of(f"{at}.point", said["point"], MAP_RETURN_POINTS)
    _count(f"{at}.rev", said["rev"])
    _bool(f"{at}.can_undo", said["can_undo"])


def _ref(at: str, value: object) -> None:
    if not isinstance(value, str) or not (wire.MAP_SOURCE_ID_RE.fullmatch(value) or wire.MAP_RECORD_ID_RE.fullmatch(value)):
        raise wire.MapInvalid(at, "is the id of a source or a record")


def _count(at: str, value: object) -> None:
    _whole(at, value, 0, wire.MAP_REV_MAX)


def _rev(at: str, value: object) -> None:
    _whole(at, value, 1, wire.MAP_REV_MAX)


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _return_point(call: MapCall, _asked: ReturnRequest) -> ReturnReply:
    reviewed = ReturnPoints(call.rack.store).of(call.project.id, "reviewed")
    focus, opened, view = _looked_at_again(call)
    call.check_on()
    return {
        "project": view.project,
        "rev": view.rev,
        "read_at": view.read_at,
        "focus": {
            "rev": focus.rev,
            "can_undo": focus.can_undo,
            "lost": focus.lost,
            "point": _in_focus(view, opened, focus.held) if focus.held is not None else None,
        },
        "reviewed": {
            "rev": reviewed.rev,
            "can_undo": reviewed.can_undo,
            "point": cast("Reviewed | None", reviewed.held),
        },
    }


def _looked_at_again(call: MapCall) -> tuple[ReturnPoint, Opened | None, MapView]:
    """The focus once all that it holds is still the project's, with its run as it was just read. What is not is discarded first."""
    points, project = ReturnPoints(call.rack.store), call.project.id
    while True:
        focus = points.of(project, "focus")
        opened = open_run(call, focus.held["ref"]) if focus.held is not None else None
        view = call.rack.store.read_as_of(project)  # after the point was read, so it has whatever that names
        kept = [held for held in (focus.held, focus.before) if held is not None]
        gone = next((held for held in kept if not still_open(view, call.rack.index, held["ref"])), None)
        if gone is None:
            return focus, opened, view
        points.discard(project, "focus", gone)


def _in_focus(view: MapView, opened: Opened | None, held: Held) -> Focus:
    ref = held["ref"]
    seen, now = replace(view, rev=held["rev"]).items([ref])[ref], view.items([ref])[ref]
    # An idea is not made of the run it was found in, so what of that could not be kept says nothing about it.
    full = opened is not None and opened.full is not None and wire.node_kind(ref) != "idea"
    if view.version(ref) != held["rev"]:
        changed = "changed"
    elif wire.node_kind(ref) == "source":
        now = as_it_is_now(cast(wire.SourceRef, now), opened)
        changed = "unknown" if full else wire.freshness(now)
    else:
        changed = "unknown" if full else "same"
    return cast(Focus, {**held, "seen": seen, "now": now, "changed": changed})


def _remember_focus(call: MapCall, asked: RememberRequest) -> MovedReply:
    store, project, ref = call.rack.store, call.project.id, asked["ref"]
    view = store.read_as_of(project, known_at=asked["known_at"], rev=asked["rev"])
    if view.rev != asked["rev"]:
        raise wire.MapInvalid("request.rev", "is of the view at that time")
    if not still_open(view, call.rack.index, ref):
        raise MapRefused("unknown_ref", NO_REF)
    held = {"ref": ref, "rev": view.version(ref), "known_at": asked["known_at"], "at": view.read_at}
    return _moved("focus", ReturnPoints(store).move(project, "focus", held, if_rev=asked["if_rev"]))


def _acknowledge_through(call: MapCall, asked: AcknowledgeRequest) -> MovedReply:
    store, project, through = call.rack.store, call.project.id, asked["through"]
    held = {"through": through, "at": store.read_as_of(project, rev=through).read_at}
    return _moved("reviewed", ReturnPoints(store).move(project, "reviewed", held, if_rev=asked["if_rev"], forward="through"))


def _undo(call: MapCall, asked: ChangeRequest) -> MovedReply:
    points = ReturnPoints(call.rack.store)
    return _moved(asked["point"], points.undo(asked["project"], asked["point"], if_rev=asked["if_rev"]))


def _clear(call: MapCall, asked: ChangeRequest) -> MovedReply:
    points = ReturnPoints(call.rack.store)
    return _moved(asked["point"], points.clear(asked["project"], asked["point"], if_rev=asked["if_rev"]))


def _forget(call: MapCall, asked: ChangeRequest) -> MovedReply:
    """To remove where somebody looked waits for nothing, so the project may be off or may have moved."""
    points = ReturnPoints(call.rack.store)
    project = call.rack.store.known(asked["project"]).id
    return _moved(asked["point"], points.forget(project, asked["point"], if_rev=asked["if_rev"]))


def _moved(point: str, done: tuple[ReturnPoint, bool]) -> MovedReply:
    now, replayed = done
    return {"ok": True, "point": point, "rev": now.rev, "can_undo": now.can_undo, "replayed": replayed}


_ANSWERS: Mapping[str, Callable[[MapCall, Any], object]] = MappingProxyType(
    {
        "return_point": _return_point,
        "remember_focus": _remember_focus,
        "acknowledge_through": _acknowledge_through,
        "undo_return": _undo,
        "clear_return": _clear,
        "forget_return": _forget,
    }
)
OPS: Mapping[str, Op] = MappingProxyType(
    {
        name: Op(
            MAP_RETURN_OPS[name],
            check_return_request,
            answer,
            check_return_reply if name == "return_point" else check_moved_reply,
            scoped=name != "forget_return",
        )
        for name, answer in _ANSWERS.items()
    }
)
