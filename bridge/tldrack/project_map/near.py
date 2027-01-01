"""What the worker's map says near one path.

The path is a name, never a file to open. Exact scope comes first. A containing directory may stand for a
folded change (merge_scope.py), and a shared directory or words are weaker still. A hint says what matched.
A step in progress is an assignment, with no claim about what its worker has open.

Only the current project index, its run identities and saved report proofs are needed. Project the evidence
before limiting the search, then use the same projection for questions. Never open a conversation, follow an
operator's focus, or give the question ranker a way back into unfiltered history.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, TypedDict

from tldrack.findings import compact_json
from tldrack.lessons.evidence import kept_bytes
from tldrack.project_map import questions, wire
from tldrack.project_map.ops import MapCall
from tldrack.project_map.return_point import OF_A_RUN
from tldrack.project_map.run_sources import cleaned, shown_line
from tldrack.project_map.store import MapView
from tldrack.project_map.visibility import WORKER, Traced, audience_projection, traced

MAP_NEAR_LIMITS = MappingProxyType({"tried": 2, "contrary": 1, "decided": 1, "open": 1, "active": 2, "question": 1, "check": 2})
MAP_NEAR_TEXT_BYTES = 232
MAP_NEAR_WHY_BYTES = 64
MAP_NEAR_MAX_BYTES = 4096
REPORTS_MAX = 20

Row = dict[str, Any]
Match = tuple[int, str]


class NearRow(TypedDict):
    kind: str
    ref: str
    source: str
    why: str
    text: str


def _clip(text: str, size: int) -> str:
    line = " ".join("".join(c if c.isprintable() else " " for c in cleaned(text)).split())
    raw = line.encode()
    return line if len(raw) <= size else raw[: size - 3].decode(errors="ignore").rstrip() + "…"


def _terms(words: str) -> set[str]:
    return {
        word
        for word in re.findall(r"[^\W_]{3,}", words.casefold())
        if word not in {"src", "lib", "test", "tests", "index", "main", "json", "html", "css", "tsx", "vue"}
    }


def path_match(path: str, terms: set[str], item: Row) -> Match | None:
    """The strongest reason to show a record, including the actual common path or words."""
    paths = (item.get("scope") or {}).get("paths", [])
    if path in paths:
        return 5, "exact path"
    parents = [p for p in paths if path.startswith(p + "/")]
    if parents:
        return 4, "hint, change under " + max(parents, key=len) + "/"
    directory = path.rpartition("/")[0]
    if directory and any(p.rpartition("/")[0] == directory for p in paths):
        return 2, "hint, shared path " + directory + "/"
    words = " ".join((item["title"], *paths, (item.get("detail") or item.get("outcome") or item.get("answer") or "")[:512]))
    common = terms & _terms(words)
    if common:
        return 1, "hint, shared terms " + ", ".join(sorted(common)[:3])
    return None


def _steps(call: MapCall) -> dict[str, Row]:
    """Only this project's assignments and the bridge's own saved report locations. No briefs or branches."""
    project = call.project.id
    runs = [run.id for run in call.rack.index.runs_of(project)]
    with call.rack.runs.db.read() as conn:
        rows = conn.execute(
            "SELECT run_id, step_id, title, state, worker_session, worker_lineage, report_path, report_sha256 "
            "FROM lead_steps WHERE run_id IN (SELECT value FROM json_each(?)) "
            "AND (report_path IS NOT NULL OR state IN ('working', 'spawning')) ORDER BY run_id, step_id",
            (compact_json(runs),),
        )
        return {
            wire.source_id(project, {"kind": "step", "run": row["run_id"], "step": row["step_id"]}): dict(row) for row in rows
        }


def _report_held(item: Row, steps: Mapping[str, Row]) -> bool:
    step = steps.get(wire.source_id(item["project"], {**item["locator"], "kind": "step"}))
    if not step or not step["report_path"] or item["revision"] != f"sha256:{step['report_sha256']}":
        return False
    data, _ = kept_bytes(Path(step["report_path"]))
    return data is not None and hashlib.sha256(data).hexdigest() == step["report_sha256"]


def _evidence(view: MapView, of_runs: set[str], steps: Mapping[str, Row]) -> Iterable[Traced]:
    for item in view.current():
        locator = item.get("locator")
        if locator:
            if item["coverage"]["state"] != "covered" or (locator["kind"] in OF_A_RUN and item["id"] not in of_runs):
                continue
        elif item.get("state") == "withdrawn" or ("kind" in item and not _cites(item)):
            continue
        yield traced(item, item.get("kind", "source"))
    for ref, step in steps.items():
        if step["state"] in ("working", "spawning") and ref in of_runs:
            worker = step["worker_session"] if step["worker_lineage"] else None
            item = {
                "id": ref,
                "locator": {"kind": "step"},
                "title": shown_line(step["title"], step["step_id"]),
                "assignment": worker or "worker unknown",
            }
            yield traced(item, "source")


def _window(call: MapCall, entries: list[Traced], steps: Mapping[str, Row]) -> Iterable[Traced]:
    """Bound the text search as /map search does. Recheck saved reports only for this window.
    Reproject afterwards so no record can outlive evidence outside it or a withdrawn proof."""
    records = 0
    reports = 0
    needed: set[str] = set()
    for entry in entries:
        if "kind" in entry.item:
            records += 1
            if records > wire.MAP_SEARCH_LOOK_MAX:
                continue
        if "locator" not in entry.item:
            needed.update(entry.names)
            yield entry
    for entry in entries:
        if "locator" not in entry.item or (entry.id not in needed and "assignment" not in entry.item):
            continue
        if "report" in entry.origins:
            if reports >= REPORTS_MAX:
                continue
            reports += 1
            call.check_on()
            if not _report_held(entry.item, steps):
                continue
        yield entry


def _cites(item: Row) -> list[str]:
    return [*item.get("evidence", []), *([item["origin"]] if item.get("origin") else [])]


def _source(item: Row, items: Mapping[str, Row]) -> str | None:
    waiting = [item["id"]]
    seen = set()
    for ref in waiting:
        if ref in seen:
            continue
        seen.add(ref)
        if "locator" in items[ref]:
            return ref
        waiting.extend(_cites(items[ref]))
    return None


def _matches(path: str, items: Mapping[str, Row], edges: Mapping[str, Row]) -> tuple[dict[str, Match], set[str]]:
    terms = _terms(str(Path(path).with_suffix("")))
    matches: dict[str, Match] = {}
    for item in items.values():
        if ("kind" in item or "assignment" in item) and (match := path_match(path, terms, item)):
            matches[item["id"]] = match
    # One hop from a scoped record. A shared run alone would bring in unrelated work.
    scoped = {ref for ref, (score, _) in matches.items() if score >= 4}
    beside = {ref for key in scoped for ref in _cites(items[key]) if items[ref].get("locator", {}).get("kind") != "run"}
    linked = scoped | beside
    for ref, item in items.items():
        if ref in beside or not linked.isdisjoint(_cites(item)):
            matches[ref] = max(matches.get(ref, (0, "")), (3, "hint, linked evidence"))
    contrary = set()
    for edge in edges.values():
        if edge["standing"] == "suggested":
            continue
        start, end = edge["from_id"], edge["to_id"]
        if edge["relation"] == "contradicts" and (start in matches or end in matches) and items[start].get("kind") == "result":
            contrary.add(start)
            score, reason = matches.get(start, (3, "linked evidence"))
            matches[start] = score, "contradicts " + end + ", " + reason
    return matches, contrary


def _summary(item: Row, contrary: bool) -> tuple[str, str] | None:
    title, state = item["title"], item.get("state")
    if "assignment" in item:
        return "active", f"{item['assignment']} assigned, edits unknown — {title}"
    if item.get("kind") == "result":
        proof = item["proof"]["kind"]
        outcome = item["outcome"] or item["limits"]
        return ("contrary" if contrary else "tried"), f"{proof} · {_clip(title, 96)}" + (f" — {outcome}" if outcome else "")
    if state in ("answered", "settled", "declined", "dismissed"):
        reason = item.get("answer") or item["reason"]
        return "decided", f"{state} · {_clip(title, 96)}" + (f" — {reason}" if reason else "")
    if state in ("asked", "open"):
        return "open", title
    return None


def _boundary(question: Row) -> str:
    options = [out["leads_to"] + (" " + _clip(out["text"], 58) if out["text"] else "") for out in question["outcomes"]]
    return _clip(question["question"], 76) + " → " + " / ".join(options)


def near_path(call: MapCall, path: str) -> list[NearRow]:
    """Read a validated, checkout-relative path for this open project."""
    project = call.project.id
    view = call.rack.store.read_as_of(project)
    of_runs, steps = call.rack.index.sources_of(project), _steps(call)
    visible = audience_projection(_evidence(view, of_runs, steps), WORKER)
    kept = audience_projection(_window(call, visible, steps), WORKER)
    items = {entry.id: entry.item for entry in kept if "from_id" not in entry.item}
    edges = {entry.id: entry.item for entry in kept if "from_id" in entry.item}
    matches, contrary = _matches(path, items, edges)
    ranked = sorted(matches, key=lambda ref: (-matches[ref][0], -items[ref].get("rev", 0), ref))
    rows: list[NearRow] = []

    def add(kind: str, ref: str, text: str) -> None:
        if sum(row["kind"] == kind for row in rows) >= MAP_NEAR_LIMITS[kind]:
            return
        source = _source(items[ref], items)
        said = _clip(text, MAP_NEAR_TEXT_BYTES)
        if source and said and not any(row["kind"] == kind and row["text"] == said for row in rows):
            rows.append(NearRow(kind=kind, ref=ref, source=source, why=_clip(matches[ref][1], MAP_NEAR_WHY_BYTES), text=said))

    for ref in ranked:
        summary = _summary(items[ref], ref in contrary)
        if summary:
            add(summary[0], ref, summary[1])
    if ranked:
        projected = questions.Projected(items, edges, matches)
        found = questions.next_questions(projected, of_runs, None)
        for question in found.shown:
            add("question", question["id"], _boundary(question))
            check = question["check"]
            if check["text"]:
                ref = check["ref"]
                matches.setdefault(ref, matches[question["id"]])
                add("check", ref, check["kind"] + " · " + check["text"])
    return sorted(rows, key=lambda row: list(MAP_NEAR_LIMITS).index(row["kind"]))
