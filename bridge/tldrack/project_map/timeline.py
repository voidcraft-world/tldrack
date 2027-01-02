"""The evidence of a feature at one instant. Filter before joining deliveries or placing questions.

A cutoff is inclusive, in event time. An idea is shown as it stood then, since the map has every version of
it with its time: one that was settled later is open at that stop. An undated fact belongs only in the
separate unknown group at latest. known_at additionally requires a stored observation. A fresh owner
read always has veto power, even over a report that the store once had. The browser can ask for an
opaque file id, never a path, revision, git expression or URL. Only the changed files of a verified
merge can supply bytes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
import re
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.project_map import direction_routes as history, merge_scope, wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.direction import Evidence, body_of, map_record, places_of
from tldrack.project_map.erased import Cut
from tldrack.project_map.features import MAP_FEATURES_MAX, rules_of, slots_of, version_at
from tldrack.project_map.history_sources import HistoryRecord
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.reads import select_page
from tldrack.project_map.run_sources import NOT_CHECKED, cleaned, record_id, shown_words
from tldrack.project_map.store import MapRefused, MapView
from tldrack.project_map.tree_routes import tree_reply

MAP_TIMELINE_OPS: Mapping[str, str] = MappingProxyType({"timeline_at": "operator"})
MAP_FILE_ID_RE = re.compile(r"file-[0-9a-f]{12}")


class TimelineRequest(TypedDict):
    op: str
    project: str
    feature: str | None
    cutoff: int | None
    known_at: int | None
    ref: str | None
    file: str | None


class DatedFile(TypedDict):
    id: str
    path: str
    symbol: str | None


class Moment(TypedDict):
    source: history.Cited
    observed_at: int
    recorded: bool
    record: str | None
    revision: str | None
    detail: str | None
    files: list[DatedFile]
    more: int


class TimelineReply(TypedDict):
    selection: TimelineRequest
    read_at: int
    version: int
    features: list[history.OldFeature]
    events: list[Moment]
    gaps: list[str]
    tree: wire.TreeReply | None
    excerpt: wire.Excerpt | None


def check_request(value: object) -> TimelineRequest:
    asked = wire._fields("request", value, TimelineRequest)
    wire._one_of("request.op", asked["op"], tuple(MAP_TIMELINE_OPS))
    wire._match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    wire._maybe("request.feature", asked["feature"], history._feature)
    for name in ("known_at", "cutoff"):
        wire._maybe(f"request.{name}", asked[name], wire._count)
    if asked["ref"] is not None:
        wire._match("request.ref", asked["ref"], wire.MAP_RECORD_ID_RE)
    if asked["file"] is not None:
        wire._match("request.file", asked["file"], MAP_FILE_ID_RE)
        if not asked["ref"] or not asked["ref"].startswith("result-"):
            raise wire.MapInvalid("request.ref", "a file belongs to a result")
    return cast(TimelineRequest, asked)


def check_reply(value: object) -> TimelineReply:
    reply = wire._fields("reply", value, TimelineReply)
    asked = check_request(reply["selection"])
    for name in ("read_at", "version"):
        wire._count(f"reply.{name}", reply[name])
    if max(asked["cutoff"] or 0, asked["known_at"] or 0) > reply["read_at"]:
        raise wire.MapInvalid("reply.read_at", "covers the selected dates")
    for at, feature in wire._items("reply.features", reply["features"], most=MAP_FEATURES_MAX):
        history._old_feature(at, feature)
    for at, gap in wire._items("reply.gaps", reply["gaps"], most=wire.MAP_PAGE_MAX):
        wire._line(at, gap, wire.MAP_LINE_MAX)
    for at, event in wire._items("reply.events", reply["events"], most=wire.MAP_REPLY_MAX):
        item = wire._fields(at, event, Moment)
        history._cited(f"{at}.source", item["source"])
        wire._count(f"{at}.observed_at", item["observed_at"])
        wire._bool(f"{at}.recorded", item["recorded"])
        wire._count(f"{at}.more", item["more"])
        if item["record"] is not None:
            wire._match(f"{at}.record", item["record"], wire.MAP_RECORD_ID_RE)
        wire._maybe(f"{at}.detail", item["detail"], wire._words)
        if item["revision"] is not None:
            wire._line(f"{at}.revision", item["revision"], wire.MAP_LINE_MAX)
        for where, file in wire._items(f"{at}.files", item["files"], most=wire.MAP_REPLY_MAX):
            ref = wire._fields(where, file, DatedFile)
            wire._match(f"{where}.id", ref["id"], MAP_FILE_ID_RE)
            wire._path(f"{where}.path", ref["path"])
            wire._maybe(f"{where}.symbol", ref["symbol"], wire._words)
        when = item["source"]["at"]
        if asked["cutoff"] is not None and (when is None or when > asked["cutoff"]):
            raise wire.MapInvalid(at, "is dated by the cutoff")
        if asked["known_at"] is not None and (not item["recorded"] or item["observed_at"] > asked["known_at"]):
            raise wire.MapInvalid(at, "was known then")
    if asked["feature"] and not any(f["id"] == asked["feature"] for f in reply["features"]):
        raise wire.MapInvalid("reply.features", "includes the selected feature")
    if asked["ref"] and not any(
        e["record"] == asked["ref"] and (not asked["file"] or any(f["id"] == asked["file"] for f in e["files"]))
        for e in reply["events"]
    ):
        raise wire.MapInvalid("reply.events", "includes the selected reference")
    if reply["tree"] is not None:
        page = wire.check_tree_reply(reply["tree"])["page"]
        if asked["file"] or page["selection"] != {key: asked[key] for key in ("project", "ref", "known_at")}:
            raise wire.MapInvalid("reply.tree", "belongs to this selection")
        cutoff = asked["cutoff"]
        if cutoff is not None:
            for record in page["records"]:
                if record["effective_at"] is None or record["effective_at"] > cutoff:
                    raise wire.MapInvalid("reply.tree", "has only records dated by the cutoff")
            for each in (*page["sources"], *page["edges"]):
                if each["effective_at"] is not None and each["effective_at"] > cutoff:
                    raise wire.MapInvalid("reply.tree", "has no later citations")
    if reply["excerpt"] is not None:
        excerpt = wire._fields("reply.excerpt", reply["excerpt"], wire.Excerpt)
        wire._text("reply.excerpt.text", excerpt["text"], wire.MAP_EXCERPT_MAX)
        wire._bool("reply.excerpt.cut", excerpt["cut"])
        if not asked["file"]:
            raise wire.MapInvalid("reply.excerpt", "requires a file")
    return cast(TimelineReply, reply)


def _matches(row: HistoryRecord, item: Mapping[str, Any]) -> bool:
    if row.id not in item["evidence"] or item["title"] != row.title:
        return False
    if row.effective_at is not None and item["effective_at"] != row.effective_at:
        return False
    if row.kind == "decision":
        return item.get("state") == row.state and (item.get("answer") or item.get("reason")) == row.detail
    proof = item.get("proof", {})
    return proof.get("kind") == row.state and (proof.get("commit") or proof.get("digest")) == row.revision


def _dated(evidence: Evidence, view: MapView, cutoff: int | None, gaps: set[str]) -> tuple[Evidence, set[str]]:
    """An owner's read time is provisional. Only the same stored fact can supply a date of observation."""
    rows = []
    steps = []
    recorded = set()
    known = view.items([ref for row in evidence.rows if (ref := map_record(evidence.project, row))])
    for row in evidence.rows:
        if row.kind in ("run", "plan_step"):
            continue
        if row.kind == "step":
            steps.append(row)
            continue
        if row.coverage["state"] in ("missing", "unavailable") or (row.kind == "report" and row.standing == "stale"):
            gaps.add(f"{row.kind} unavailable")
            continue
        ref = map_record(evidence.project, row)
        item: Any = known.get(ref) if ref else None
        if row.kind == "idea":
            recorded.add(row.id)
        elif item and row.id in item["evidence"]:
            if row.kind == "decision" and view.known_at is not None:
                row = replace(
                    row,
                    title=item["title"],
                    state=item["state"],
                    effective_at=item["effective_at"],
                    detail=item["answer"] or item["reason"],
                )
            if _matches(row, item):
                row = replace(row, observed_at=item["observed_at"])
                recorded.add(row.id)
        if view.known_at is not None and row.id not in recorded:
            gaps.add("Only stored observations are included")
            continue
        if row.effective_at is None and cutoff is not None:
            gaps.add("Unknown dates omitted")
            continue
        if row.effective_at is not None and row.effective_at > (view.read_at if cutoff is None else cutoff):
            continue
        rows.append(row)
    # An undated step can join a decision to a delivery without showing today's step state.
    referenced = {ref for row in rows for ref in row.about}
    rows.extend(
        replace(step, paths=(), about=(), revision=None, link=None, state="unknown", effective_at=None)
        for step in steps
        if step.id in referenced
    )
    ids = {row.id for row in rows}
    return replace(evidence, rows=[replace(row, about=tuple(ref for ref in row.about if ref in ids)) for row in rows]), recorded


def _moment(project: str, row: HistoryRecord, recorded: set[str]) -> Moment:
    paths = row.paths if row.kind == "merge" and row.work and row.revision else ()
    files = [
        DatedFile(
            id=record_id("file", project, row.id, str(row.revision), path),
            path=path,
            symbol=shown_words(row.locator.get("symbol")) if row.locator.get("path") == path else None,
        )
        for path in paths[: wire.MAP_REPLY_MAX]
    ]
    return Moment(
        source=history._shown_row(row),
        observed_at=row.observed_at,
        recorded=row.id in recorded,
        record=map_record(project, row),
        revision=row.revision,
        detail=shown_words(row.detail),
        files=files,
        more=len(paths) - len(files),
    )


def _file(call: MapCall, event: Moment, file: str) -> wire.Excerpt | None:
    path = next((item["path"] for item in event["files"] if item["id"] == file), None)
    commit, repo = event["revision"], call.project.repository
    if not path or not commit or not wire.MAP_COMMIT_RE.fullmatch(commit) or repo is None:
        raise MapRefused("unknown_ref", NO_REF)
    # Refuse deletions, directories, links and submodules. Read a blob by object id, never a working file.
    live = Path(repo.root)
    for part in path.split("/"):
        live = live / part
        if live.is_symlink():
            return None
    if not live.is_file():
        return None
    for rev in ("HEAD", commit):
        call.check_on()
        entry = merge_scope._git(repo.root, ("--literal-pathspecs", "ls-tree", "-z", rev, "--", path))
        meta, _, name = entry.partition("\t")
        if name != path + "\0" or not re.fullmatch(r"100(?:644|755) blob [0-9a-f]{40}", meta):
            return None
    call.check_on()
    raw = merge_scope._git(repo.root, ("cat-file", "blob", meta.split()[-1]))
    if not raw or not wire.MAP_TEXT_RE.fullmatch(raw) or re.search(r"[\ud800-\udfff]", raw):
        return None
    text = cleaned(raw)
    return wire.Excerpt(text=Cut.of(text[: wire.MAP_EXCERPT_MAX], text), cut=len(text) > wire.MAP_EXCERPT_MAX) if text else None


def _tree(call: MapCall, asked: TimelineRequest, evidence: Evidence) -> wire.TreeReply:
    page = select_page(
        call,
        wire.SelectRequest(
            op="select", project=asked["project"], ref=asked["ref"], known_at=asked["known_at"], limit=wire.MAP_REPLY_MAX
        ),
    )
    # Only admitted records and their direct citations. Exact links have no date of their own.
    dated = {map_record(evidence.project, row): row for row in evidence.rows}
    cutoff = asked["cutoff"]
    records = []
    for item in page["records"]:
        row = dated.get(item["id"])
        if row and item["kind"] != "idea" and _matches(row, item):
            item["effective_at"] = row.effective_at
            records.append(item)
    page["records"] = records
    cited = {ref for r in page["records"] for ref in r["evidence"]}
    steps = {ref for r in page["records"] if r["kind"] == "result" for ref in r["evidence"]}
    page["sources"] = [
        s
        for s in page["sources"]
        if s["id"] in cited
        and "abandoned" not in s
        and (s["locator"]["kind"] != "step" or s["id"] in steps)
        and (s["effective_at"] is None or cutoff is None or s["effective_at"] <= cutoff)
    ]
    held = {s["id"] for s in page["sources"]} | {r["id"] for r in page["records"]}
    page["edges"] = [
        e
        for e in page["edges"]
        if e["standing"] == "exact"
        and e["from_id"] in held
        and e["to_id"] in held
        and held.issuperset(e["evidence"])
        and (cutoff is None or e["effective_at"] is None or e["effective_at"] <= cutoff)
    ]
    page["absent"] = [wire.Absent(id=ref, state="elsewhere", reason=None) for ref in sorted(cited - held)]
    page["coverage"] = [wire.Area(kind=kind, **NOT_CHECKED) for kind in wire.MAP_SOURCE_KINDS]
    page["next_before"] = None
    return tree_reply(page)


def timeline_at(call: MapCall, asked: TimelineRequest) -> TimelineReply:
    store, project = call.rack.store, call.project.id
    cutoff, when, feature = asked["cutoff"], asked["known_at"], asked["feature"]
    view = store.read_as_of(project, known_at=when)
    if cutoff is not None and cutoff > view.read_at:
        raise MapRefused("ahead", "the cutoff is in the future")
    rules, _ = rules_of(store, project, version_at(store, project, when) if when is not None else None)
    slots = slots_of(store, project)
    features = [history.OldFeature(id=f["id"], name=f["name"], slot=slots[f["id"]]) for f in rules.features]
    if feature is not None and not any(f["id"] == feature for f in features):
        raise MapRefused("unknown_ref", NO_REF)
    current = history.evidence_with_checks(call, view, cutoff)
    gaps = {
        f"{kind} · {area['reason']}"
        for kind, area in current.coverage.items()
        if area["state"] in ("partial", "unavailable") and area["reason"] != "off"
    }
    evidence, recorded = _dated(current, view, cutoff, gaps)
    body = body_of(evidence, view.read_at if cutoff is None else cutoff)
    places = places_of(body, rules)
    rows = [
        row
        for entry in body.entries
        if (feature in places[entry.id].features if feature else not places[entry.id].features)
        for row in entry.rows
        if row.kind != "step"
    ]
    rows.sort(key=lambda row: (row.effective_at is None, -(row.effective_at or 0), row.id))
    if len(rows) > wire.MAP_REPLY_MAX:
        gaps.add("More events available at an earlier date")
    events = [_moment(project, row, recorded) for row in rows[: wire.MAP_REPLY_MAX]]
    tree, excerpt = None, None
    ref = asked["ref"]
    if ref:
        event = next((event for event in events if event["record"] == ref), None)
        if not event:
            raise MapRefused("unknown_ref", NO_REF)
        if asked["file"]:
            excerpt = _file(call, event, asked["file"])
        elif ref.startswith("result-"):
            tree = _tree(call, asked, evidence)
    call.check_on()
    if store.opened(project).repository != call.project.repository:
        raise MapRefused("unknown_project", "the repository changed during the timeline read")
    return TimelineReply(
        selection=asked,
        read_at=current.read_at,
        version=rules.version,
        features=features,
        events=events,
        gaps=sorted(gaps),
        tree=tree,
        excerpt=excerpt,
    )


OPS = MappingProxyType(
    {
        "timeline_at": Op(
            MAP_TIMELINE_OPS["timeline_at"], check_request, for_no_session(timeline_at, history.NOT_A_SESSION), check_reply
        )
    }
)
