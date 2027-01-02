"""The pane's path lookup on POST /map. Python twin of schemas/src/map-near.ts."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import MappingProxyType
from typing import Any, TypedDict, cast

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


def pane_reply(value: object, shape: type, count: str | None = None, *, optional: tuple[str, ...] = ()) -> dict[str, Any]:
    reply = wire._fields("reply", value, shape, optional=optional)
    wire._match("reply.project", reply["project"], wire.MAP_PROJECT_ID_RE)
    if count:
        wire._whole(f"reply.{count}", reply[count], 0, wire.MAP_SEARCH_LOOK_MAX)
    return reply


def check_near_reply(value: object) -> NearReply:
    reply = pane_reply(value, NearReply)
    for at, row in cited_rows(reply["rows"], near.NearRow, near.MAP_NEAR_LIMITS):
        wire._ref(f"{at}.ref", row["ref"])
        _line(f"{at}.why", row["why"], near.MAP_NEAR_WHY_BYTES)
    return cast(NearReply, reply)


def _line(at: str, value: Any, size: int) -> None:
    wire._line(at, value, size)
    if len(value.encode()) > size:
        raise wire.MapInvalid(at, f"at most {size} bytes")


def cited_rows(rows: object, shape: type, limits: Mapping[str, int]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Both pane reads carry short, cited lines with a separate allowance per kind."""
    counts: Counter[str] = Counter()
    for at, value in wire._items("reply.rows", rows, most=sum(limits.values())):
        row = wire._fields(at, value, shape)
        wire._one_of(f"{at}.kind", row["kind"], tuple(limits))
        counts[row["kind"]] += 1
        if counts[row["kind"]] > limits[row["kind"]]:
            raise wire.MapInvalid(at, "too many rows of this kind")
        wire._match(f"{at}.source", row["source"], wire.MAP_SOURCE_ID_RE)
        _line(f"{at}.text", row["text"], near.MAP_NEAR_TEXT_BYTES)
        yield at, row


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


@contextmanager
def pane_project(call: MapCall) -> Iterator[MapCall]:
    """A pane chooses the project for both worker reads. Check its placement again before returning."""
    caller, store = call.caller, call.rack.store
    if not caller.pane or not caller.session or not wire.LINEAGE.fullmatch(caller.lineage or ""):
        raise MapRefused("no_session", NO_LINEAGE)
    project = own_project(store, caller)
    if project is None or not caller.directory:
        raise MapRefused("unknown_project", NOT_ENROLLED)
    scoped = MapCall(call.rack, caller, store.opened(project.id))
    yield scoped
    scoped.check_on()
    if own_project(store, caller) != project:
        raise MapRefused("unknown_project", NOT_ENROLLED)


def _answer(call: MapCall, asked: NearRequest) -> NearReply:
    with pane_project(call) as scoped:
        if not _inside(call.caller.directory or "", asked["path"]):
            raise MapRefused("invalid", "the path must stay within the session's checkout")
        return {"project": scoped.project.id, "rows": near.near_path(scoped, asked["path"])}


OPS: Mapping[str, Op] = MappingProxyType(
    {"near": Op(MAP_NEAR_OPS["near"], check_near_request, _answer, check_near_reply, scoped=False)}
)
