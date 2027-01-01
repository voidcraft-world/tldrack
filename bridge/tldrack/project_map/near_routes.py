"""The pane's path lookup on POST /map. Python twin of schemas/src/map-near.ts."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import TypedDict, cast

from tldrack.checkouts import checkout_root
from tldrack.project_map import near, wire
from tldrack.project_map.access import NO_LINEAGE, NOT_ENROLLED, own_project
from tldrack.project_map.ops import MapCall, Op
from tldrack.project_map.store import MapRefused

MAP_NEAR_OPS: Mapping[str, str] = MappingProxyType({"near": "reader"})


class NearRequest(TypedDict):
    op: str
    path: str


class NearReply(TypedDict):
    project: str
    rows: list[near.NearRow]


def check_near_request(value: object) -> NearRequest:
    asked = wire._fields("request", value, NearRequest)
    wire._one_of("request.op", asked["op"], tuple(MAP_NEAR_OPS))
    wire._path("request.path", asked["path"])
    return cast(NearRequest, asked)


def check_near_reply(value: object) -> NearReply:
    reply = wire._fields("reply", value, NearReply)
    wire._match("reply.project", reply["project"], wire.MAP_PROJECT_ID_RE)
    limits = near.MAP_NEAR_LIMITS
    counts: Counter[str] = Counter()
    for at, value in wire._items("reply.rows", reply["rows"], most=sum(limits.values())):
        row = wire._fields(at, value, near.NearRow)
        wire._one_of(f"{at}.kind", row["kind"], tuple(limits))
        counts[row["kind"]] += 1
        if counts[row["kind"]] > limits[row["kind"]]:
            raise wire.MapInvalid(at, "too many rows of this kind")
        wire._ref(f"{at}.ref", row["ref"])
        wire._match(f"{at}.source", row["source"], wire.MAP_SOURCE_ID_RE)
        for key, size in (("text", near.MAP_NEAR_TEXT_BYTES), ("why", near.MAP_NEAR_WHY_BYTES)):
            wire._line(f"{at}.{key}", row[key], size)
            if len(row[key].encode()) > size:
                raise wire.MapInvalid(f"{at}.{key}", f"at most {size} bytes")
    return cast(NearReply, reply)


def _inside(directory: str, path: str) -> bool:
    """Allow a deleted file. Reject escape and nested repositories without opening the named file."""
    try:
        root = checkout_root(str(Path(directory).resolve(strict=True)))
        if root is None or ".git" in Path(path).parts:
            return False
        target = (Path(root) / path).resolve()
        return target.is_relative_to(root) and checkout_root(str(target.parent)) == root
    except (OSError, RuntimeError):
        return False


def _answer(call: MapCall, asked: NearRequest) -> NearReply:
    caller, store = call.caller, call.rack.store
    if not caller.pane or not caller.session or not wire.LINEAGE.fullmatch(caller.lineage or ""):
        raise MapRefused("no_session", NO_LINEAGE)
    project = own_project(store, caller)
    if project is None or not caller.directory:
        raise MapRefused("unknown_project", NOT_ENROLLED)
    scoped = MapCall(call.rack, caller, store.opened(project.id))
    if not _inside(caller.directory, asked["path"]):
        raise MapRefused("invalid", "the path must stay within the session's checkout")
    rows = near.near_path(scoped, asked["path"])
    scoped.check_on()
    if own_project(store, caller) != project:
        raise MapRefused("unknown_project", NOT_ENROLLED)
    return {"project": project.id, "rows": rows}


OPS: Mapping[str, Op] = MappingProxyType(
    {"near": Op(MAP_NEAR_OPS["near"], check_near_request, _answer, check_near_reply, scoped=False)}
)
