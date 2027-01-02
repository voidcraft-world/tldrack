"""What the bridge mounts: `GET /repos`, `GET /state`, `GET /file`, `GET /search`. Read-only.

WHICH REPOSITORIES. The ones that hold a directory the operator saved on Settings, Directories, and no
other: a request names one by the id `/repos` gave it, never by a path. The list is read on every
request, so a directory taken off Settings stops answering at once.

A scan is kept for `SCAN_TTL_S`; `?refresh=1` takes a new one. The paths the last scan found are also
what `/file` may read (paths.py).
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from code_map.paths import PathRefused, read_lines_capped, resolve_tracked
from code_map.scan import ScanError, repository_root, scan_repository

PLUGIN_NAME = "code-map"
SCAN_TTL_S = 30.0
DEFAULT_COUNT = 1000

Query = Mapping[str, list[str]]


@dataclass(frozen=True)
class Repository:
    id: str
    name: str
    root: Path


@dataclass(frozen=True)
class Scan:
    body: dict
    at: float
    tracked: frozenset[str]


class CodeMapPlugin:
    name = PLUGIN_NAME

    def __init__(self, context) -> None:
        self._start_dir = getattr(context, "start_dir", "") or ""
        self._saved = getattr(context, "saved_directories", None)
        self._lookup = getattr(context, "code_lookup", None)
        self._searching = threading.Lock()
        self._scanning = threading.Lock()
        self._scans: dict[str, Scan] = {}

    def routes(self) -> list[str]:
        return [f"/plugin/{self.name}/{route}" for route in ("repos", "state", "file", "search")]

    def repositories(self) -> list[Repository]:
        saved = self._saved() if callable(self._saved) else []
        # A host with no saved list still has the directory it started in.
        rows = saved or ([{"label": Path(self._start_dir).name, "path": self._start_dir}] if self._start_dir else [])
        found: dict[Path, Repository] = {}
        for row in rows:
            directory = Path(row["path"])
            root = repository_root(directory)
            if root is None or root in found:
                continue
            # A saved directory deep inside a repository names itself, not the whole.
            name = row["label"] if directory.resolve() == root.resolve() else root.name
            found[root] = Repository(hashlib.sha256(str(root).encode()).hexdigest()[:12], name, root)
        return list(found.values())

    def handle_get(self, subpath: str, query: Query) -> tuple:
        if subpath not in ("/repos", "/state", "/file", "/search"):
            return 404, {"error": "unknown route"}
        repositories = self.repositories()
        if subpath == "/repos":
            return 200, {"version": 1, "repos": [{"id": repo.id, "name": repo.name} for repo in repositories]}
        asked = _first(query, "repo")
        repo = next((repo for repo in repositories if repo.id == asked), None)
        if repo is None:
            return 400, {"error": "That repository is not in your saved directories"}
        try:
            if subpath == "/search":
                return self._search(repo, query)
            if subpath == "/file":
                return self._file(repo, query)
            scan = self._scan(repo, force=_first(query, "refresh") == "1")
        except ScanError as exc:
            return 500, {"error": str(exc)}
        return 200, {"version": 1, "repo": repo.id, "name": repo.name, **scan.body}

    def handle_post(self, subpath: str, query: Query, body: dict | None) -> tuple:
        return 405, {"error": "code-map is read-only"}

    def _search(self, repo: Repository, query: Query) -> tuple:
        if not callable(self._lookup):
            return 503, {"error": "This bridge does not support code search"}
        text, mode = _first(query, "q").strip(), _first(query, "mode")
        if (
            set(query) != {"repo", "q", "mode"}
            or any(len(values) != 1 for values in query.values())
            or not text
            or len(text) > 120
            or not text.isprintable()
            or mode not in ("text", "definition", "semantic")
        ):
            return 400, {"error": "Choose a search mode and enter up to 120 characters"}
        if not self._searching.acquire(blocking=False):
            return 429, {"error": "A code search is running. Try again shortly."}
        try:
            found = self._lookup(str(repo.root), text, mode == "definition", mode == "semantic")
            if repo not in self.repositories():
                return 400, {"error": "Repository no longer available"}
            tracked = self._scan(repo).tracked
            rows = []
            for row in found["rows"]:
                try:
                    resolve_tracked(repo.root, row["path"], tracked)
                except PathRefused:
                    continue
                rows.append(row)
            body = {"version": 1, "repo": repo.id, "rows": rows, "cut": found["cut"]}
            if "embedded" in found:
                body["embedded"] = found["embedded"]
            return 200, body
        except (OSError, ValueError, RuntimeError):
            return 500, {"error": "Could not search this checkout"}
        finally:
            self._searching.release()

    def _scan(self, repo: Repository, force: bool = False) -> Scan:
        with self._scanning:
            kept = self._scans.get(repo.id)
            if kept is not None and not force and time.monotonic() - kept.at < SCAN_TTL_S:
                return kept
            body = scan_repository(repo.root)
            scan = Scan(body, time.monotonic(), frozenset(row["path"] for row in body["files"]))
            self._scans[repo.id] = scan
            return scan

    def _file(self, repo: Repository, query: Query) -> tuple:
        # The page opens a file from the scan it holds, however old: only a repository never read is scanned here.
        scan = self._scans.get(repo.id) or self._scan(repo)
        try:
            resolved = resolve_tracked(repo.root, _first(query, "path"), scan.tracked)
            lines, start, total, truncated = read_lines_capped(
                resolved.absolute, _count(query, "from", 0), _count(query, "count", DEFAULT_COUNT)
            )
        except PathRefused as exc:
            return 400, {"error": str(exc)}
        except OSError as exc:
            return 500, {"error": f"could not read the file: {type(exc).__name__}"}
        return 200, {
            "version": 1,
            "path": resolved.relative,
            "from": start,
            "lines": lines,
            "total_lines": total,
            "truncated": truncated,
        }


def _first(query: Query, name: str) -> str:
    return (query.get(name) or [""])[0]


def _count(query: Query, name: str, default: int) -> int:
    try:
        return max(0, int(_first(query, name)))
    except ValueError:
        return default
