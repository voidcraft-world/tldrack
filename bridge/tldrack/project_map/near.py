"""What the worker's map says near one path.

The path is a name, never a file to open. Exact scope comes first, then the deepest directory shared with a
file or a folded change (merge_scope.py). A hint says what matched.
A step in progress is an assignment, with no claim about what its worker has open.

Only the current project index, its run identities and saved report proofs are needed. Project the evidence
before limiting the search, then use the same projection for questions. Never open a conversation, follow an
operator's focus, or give the question ranker a way back into unfiltered history.

Reading and projecting the project is most of the cost, and is the same for every path. So `load_near` does it once and
`match_near` asks it about one path, which reads nothing. Several paths of one question share a load.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple, TypedDict

from tldrack.findings import compact_json
from tldrack.lessons.evidence import kept_bytes, spaced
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

# Frequent words tend to name whole areas of the project.
TERM_MAX_SHARE = 0.05
# In a small project even a single mention can exceed that share.
TERM_MIN_ALLOWANCE = 3

Row = dict[str, Any]


class Match(NamedTuple):
    rank: int
    why: str
    depth: int = 0
    scoped: bool = False


LINKED = Match(2, "hint, linked evidence")


class NearRow(TypedDict):
    kind: str
    ref: str
    source: str
    why: str
    text: str


def _clip(text: str, size: int) -> str:
    line = " ".join(spaced(cleaned(text)).split())
    raw = line.encode()
    return line if len(raw) <= size else raw[: size - 3].decode(errors="ignore").rstrip() + "…"


def _terms(words: str) -> set[str]:
    return {
        word
        for word in re.findall(r"[^\W_]{3,}", words.casefold())
        if word not in {"src", "lib", "test", "tests", "index", "main", "json", "html", "css", "tsx", "vue"}
    }


def _candidate_terms(items: Mapping[str, Row]) -> dict[str, set[str]]:
    """The words of each item that a path can match."""
    found: dict[str, set[str]] = {}
    for ref, item in items.items():
        if "kind" not in item and "assignment" not in item:
            continue
        paths = (item.get("scope") or {}).get("paths", [])
        detail = item.get("detail") or item.get("outcome") or item.get("answer") or ""
        found[ref] = _terms(" ".join((item["title"], *paths, detail[:512])))
    return found


def _shared_terms(path: str, candidates: Mapping[str, set[str]]) -> Iterable[tuple[str, set[str]]]:
    """Count each path word once per visible candidate, even when a stronger match will win."""
    terms = _terms(str(Path(path).with_suffix("")))
    yield from shared_terms(terms, candidates)


def shared_terms(terms: set[str], candidates: Mapping[str, set[str]]) -> Iterable[tuple[str, set[str]]]:
    """Rare words shared with each visible candidate, counted once per candidate."""
    shared = {ref: terms & words for ref, words in candidates.items()}
    counts = Counter(word for common in shared.values() for word in common)
    limit = max(TERM_MIN_ALLOWANCE, len(shared) * TERM_MAX_SHARE)
    rare = {word for word, count in counts.items() if count <= limit}
    for ref, common in shared.items():
        yield ref, common & rare


def path_match(path: str, common: set[str], item: Row) -> Match | None:
    """The strongest reason to show a record, including the actual common path or words."""
    paths = (item.get("scope") or {}).get("paths", [])
    if path in paths:
        return Match(4, "exact path", scoped=True)
    parent = max((p for p in paths if "/" in p and path.startswith(p + "/")), key=len, default="")
    directory = path.rpartition("/")[0]
    if len(directory) > len(parent) and any(p.rpartition("/")[0] == directory for p in paths):
        return Match(3, "hint, shared path " + directory + "/", directory.count("/") + 1, scoped=bool(parent))
    if parent:
        return Match(3, "hint, change under " + parent + "/", parent.count("/") + 1, scoped=True)
    # A fold to the whole top directory must not come back as a word hint.
    top = path.partition("/")[0]
    if top in paths:
        common = common - _terms(top)
    if common:
        return Match(1, "hint, shared terms " + ", ".join(sorted(common)[:3]))
    return None


def _steps(call: MapCall) -> dict[str, Row]:
    """Only this project's assignments and the bridge's own saved report locations. No briefs or branches."""
    project = call.project.id
    runs = [run.id for run in call.rack.index.runs_of(project)]
    cover = call.rack.store.cover_of(project)
    with call.rack.runs.db.read() as conn:
        rows = conn.execute(
            "SELECT run_id, step_id, title, state, worker_session, worker_lineage, report_path, report_sha256 "
            "FROM lead_steps WHERE run_id IN (SELECT value FROM json_each(?)) "
            "AND (report_path IS NOT NULL OR state IN ('working', 'spawning')) ORDER BY run_id, step_id",
            (compact_json(runs),),
        )
        steps = {
            wire.source_id(project, {"kind": "step", "run": row["run_id"], "step": row["step_id"]}): dict(row) for row in rows
        }
    return {ref: {**step, "title": cover.text(step["title"] or "", (ref,))} for ref, step in steps.items()}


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


def _matches(path: str, loaded: Loaded) -> tuple[dict[str, Match], set[str]]:
    items, edges = loaded.items, loaded.edges
    matches: dict[str, Match] = {}
    for ref, common in _shared_terms(path, loaded.terms):
        if match := path_match(path, common, items[ref]):
            matches[ref] = match
    # One hop from a scoped record. A shared run alone would bring in unrelated work.
    scoped = {ref for ref, match in matches.items() if match.scoped}
    beside = {ref for key in scoped for ref in _cites(items[key]) if items[ref].get("locator", {}).get("kind") != "run"}
    linked = scoped | beside
    for ref, item in items.items():
        if ref in beside or not linked.isdisjoint(_cites(item)):
            matches[ref] = max(matches.get(ref, LINKED), LINKED)
    contrary = set()
    for edge in edges.values():
        if edge["standing"] == "suggested":
            continue
        start, end = edge["from_id"], edge["to_id"]
        if edge["relation"] == "contradicts" and (start in matches or end in matches) and items[start].get("kind") == "result":
            contrary.add(start)
            match = matches.get(start, Match(LINKED.rank, "linked evidence"))
            matches[start] = match._replace(why="contradicts " + end + ", " + match.why)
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


@dataclass(frozen=True)
class Loaded:
    """What a worker may see of a project at revision `rev`, ready to be asked about any path. `of_runs`: every source that its
    runs can have now."""

    rev: int
    items: Mapping[str, Row]
    edges: Mapping[str, Row]
    terms: Mapping[str, set[str]]
    of_runs: set[str]


def near_path(call: MapCall, path: str) -> list[NearRow]:
    """Read a validated, checkout-relative path for this open project."""
    return match_near(load_near(call), path)


def load_near(call: MapCall, *, include: Callable[[Row], bool] | None = None) -> Loaded:
    """Read this open project once, for any number of paths."""
    project = call.project.id
    view = call.rack.store.read_as_of(project)
    of_runs, steps = call.rack.index.sources_of(project), _steps(call)
    visible = audience_projection(_evidence(view, of_runs, steps), WORKER)
    if include is not None:
        visible = audience_projection((entry for entry in visible if include(entry.item)), WORKER)
    kept = audience_projection(_window(call, visible, steps), WORKER)
    items = {entry.id: entry.item for entry in kept if "from_id" not in entry.item}
    edges = {entry.id: entry.item for entry in kept if "from_id" in entry.item}
    return Loaded(view.rev, items, edges, _candidate_terms(items), of_runs)


def match_near(loaded: Loaded, path: str) -> list[NearRow]:
    """What a loaded project says near one path. It changes nothing of `loaded`."""
    items = loaded.items
    matches, contrary = _matches(path, loaded)
    ranked = sorted(matches, key=lambda ref: (-matches[ref].rank, -matches[ref].depth, -items[ref].get("rev", 0), ref))
    rows: list[NearRow] = []

    def add(kind: str, ref: str, text: str) -> None:
        if sum(row["kind"] == kind for row in rows) >= MAP_NEAR_LIMITS[kind]:
            return
        source = _source(items[ref], items)
        said = _clip(text, MAP_NEAR_TEXT_BYTES)
        if source and said and not any(row["kind"] == kind and row["text"] == said for row in rows):
            rows.append(NearRow(kind=kind, ref=ref, source=source, why=_clip(matches[ref].why, MAP_NEAR_WHY_BYTES), text=said))

    for ref in ranked:
        summary = _summary(items[ref], ref in contrary)
        if summary:
            add(summary[0], ref, summary[1])
    if ranked:
        projected = questions.Projected(items, loaded.edges, matches)
        found = questions.next_questions(projected, loaded.of_runs, None)
        for question in found.shown:
            add("question", question["id"], _boundary(question))
            check = question["check"]
            if check["text"]:
                ref = check["ref"]
                matches.setdefault(ref, matches[question["id"]])
                add("check", ref, check["kind"] + " · " + check["text"])
    return sorted(rows, key=lambda row: list(MAP_NEAR_LIMITS).index(row["kind"]))
