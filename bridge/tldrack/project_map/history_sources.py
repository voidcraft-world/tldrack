"""The local evidence of one open project, on demand. This read has no writer and never refreshes an owner.

A row keeps its own locator, even when several rows cite the same delivery. A verified run result or confirmed landing has
`proof`. A PR index says what was last seen, and a link on a finding says which change was named. Neither a
claim, a saved recommendation nor a plan's list of files proves a delivery. `paths` are from the local commit, for
a merged pull request the one that landed it (merge_scope.py), and `planned` from a mirror. No paths means unknown,
never grounds for dropping the row.

Times are seconds. `effective_at` is the time of the named event, if known. `observed_at` for a fresh read is
provisional as in run_sources.py. An owner whose records live outside the map is asked afresh, never cached in
the worker-visible project store. Only the owner can perform an action on a locator.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import os
import re
from typing import Any, Protocol

from tldrack.checkouts import checkout_root
from tldrack.decisions import MAX_READ_ROWS, SOURCE_DOC, DecisionLedger
from tldrack.findings import FindingDetailRead, compact_json
from tldrack.fixes.landed import Change, fix_change
from tldrack.fixes.wire import fix_commit, fix_is_lesson, fix_pull_request
from tldrack.lessons.evidence import select
from tldrack.plans import LIST_VERSION, directory_of
from tldrack.playbooks.store import PlaybookStore
from tldrack.project_map import merge_scope, review_sources, wire
from tldrack.project_map.links import delivery_links, exact_links
from tldrack.project_map.ops import MapCall
from tldrack.project_map.reads import LIMITED
from tldrack.project_map.review_sources import OFF
from tldrack.project_map.run_index import IndexedRun
from tldrack.project_map.run_sources import (
    COVERED,
    REMOVED,
    UNPROVEN_SCOPE,
    UNREADABLE,
    RunRead,
    area_of,
    record_id,
    shown_line,
    shown_words,
)
from tldrack.project_map.scope import Repository
from tldrack.project_map.store import MapRefused, project_of_record_in
from tldrack.project_map.visibility import Traced, audience_projection, history_audience


PATH_KINDS = ("merge", "step", "fix", "pr")


class Coordinator(Protocol):
    @property
    def enabled(self) -> bool: ...

    def handle_get(self, subpath: str, query: dict[str, list[str]]) -> tuple: ...


class PrIndex(Protocol):
    """The worktree plugin's saved index, never its /state or /branches handler."""

    def snapshot(self) -> tuple[float | None, dict[str, dict]]: ...
    def meta(self) -> dict: ...


@dataclass(frozen=True)
class HistoryOwners:
    """Optional owners outside MapRack. The two lookups return None while disabled. The index is for that exact repository."""

    index: Callable[[Repository], PrIndex | None] = lambda _: None
    books: Callable[[], PlaybookStore | None] = lambda: None
    ledger: DecisionLedger | None = None
    coordinator: Coordinator | None = None


@dataclass(frozen=True, kw_only=True)
class HistoryRecord:
    id: str
    kind: str
    repo: str
    locator: Mapping[str, str | int]
    title: str
    state: str
    effective_at: int | None
    observed_at: int
    coverage: wire.Coverage
    about: tuple[str, ...] = ()
    detail: str | None = None
    revision: str | None = None
    link: str | None = None
    standing: str = "unknown"
    proof: str | None = None
    paths: tuple[str, ...] = ()
    planned: tuple[str, ...] = ()

    @property
    def work(self) -> tuple[str, str] | None:
        """One delivery, however many steps and fix records cite it. Only proof can contribute work."""
        identity = self.revision or self.link
        return (self.repo, identity) if self.proof and identity else None


@dataclass(frozen=True)
class History:
    project: str
    read_at: int
    records: tuple[HistoryRecord, ...]
    coverage: Mapping[str, wire.Coverage]

    @property
    def unknown(self) -> tuple[HistoryRecord, ...]:
        """Activity with no observed paths. A plan's proposed files do not take it out of this group."""
        return tuple(row for row in self.records if not row.paths)


def _time(value: object) -> int | None:
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else ""))
            if stamp.tzinfo is None:
                if len(value) != 10:
                    return None
                stamp = stamp.replace(tzinfo=timezone.utc)
            value = stamp.timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    return int(value) if isinstance(value, (float, int)) and not isinstance(value, bool) and 0 <= value < 2**53 else None


def _pr_time(row: Mapping[str, Any]) -> int | None:
    return _time(row.get("merged_at" if row.get("state") == "merged" else "updated_at"))


def _commit(value: object) -> str | None:
    return value if isinstance(value, str) and wire.MAP_COMMIT_RE.fullmatch(value) else None


def _pull(value: object) -> str | None:
    return fix_pull_request(value) if isinstance(value, str) else None


def history_records(call: MapCall, owners: HistoryOwners = HistoryOwners()) -> History:
    """The latest project evidence. Recheck the project, operator and source switches before any join or total."""
    call.check_on()
    project = call.rack.store.opened(call.project.id)
    if not project.repository or project.repository != call.project.repository:
        raise MapRefused("unknown_project", "the project's repository changed")
    reader = _Reader(call, owners, project.repository)
    reader.read()
    return reader.finish()


class _Reader:
    def __init__(self, call: MapCall, owners: HistoryOwners, repository: Repository):
        self.call, self.rack, self.owners = call, call.rack, owners
        self.project, self.repository = call.project.id, repository
        self.now = int(self.rack.store.clock())
        self.cover = self.rack.store.cover_of(self.project)
        self.rows: dict[str, Traced] = {}
        self.gaps: dict[str, wire.Coverage] = {}
        self.audience = history_audience(call.caller, self.on)
        self.plans: set[str] = set()
        self.sources: dict[str, wire.SourceRef] = {}
        self.repos: dict[str, str] = {}
        self.merged: dict[str, merge_scope.Landing | None] = {}

    def on(self, kind: str) -> bool:
        self.call.check_on()
        if kind == "pr":
            return self.owners.index(self.repository) is not None
        if kind == "playbook":
            return self.owners.books() is not None
        if kind == "ledger":
            return self.owners.ledger is not None and self.owners.ledger.enabled
        if kind == "coordinator":
            return self.owners.coordinator is not None and self.owners.coordinator.enabled
        if kind == "plan":
            return True
        return self.rack.tried is not None and self.rack.tried.on(kind)

    def own(self, directory: object, at: int | None = None) -> bool:
        if not isinstance(directory, str) or not os.path.isabs(directory) or "\0" in directory:
            return False
        project = self.rack.store.project_at(directory)
        return bool(
            project
            and project.id == self.project
            and (at is None or self.rack.store.project_of_record(self.repository.key, at) == self.project)
        )

    def add(
        self,
        kind: str,
        locator: Mapping[str, str | int],
        title: object,
        state: str,
        at: int | None,
        *,
        ref: str | None = None,
        repo: str | None = None,
        coverage: wire.Coverage = COVERED,
        origin: str | None = None,
        **more: Any,
    ) -> str:
        key = repo or self.repository.key
        ref = ref or record_id(kind, self.project, key, compact_json(locator))
        refs = (ref, *more.get("about", ()))
        more["detail"] = self.cover.line(more.get("detail"), refs)
        row = HistoryRecord(
            id=ref,
            kind=kind,
            repo=key,
            locator=locator,
            title=self.cover.text(shown_line(title, kind), refs),
            state=state,
            effective_at=at,
            observed_at=self.now,
            coverage=coverage,
            **more,
        )
        self.rows[ref] = Traced(ref, frozenset({origin or kind}), frozenset(row.about), row)
        return ref

    def read(self) -> None:
        for run in self.rack.index.runs_of(self.project):
            self.call.check_on()
            read = self.rack.read_run(self.project, run.repo, run.id)
            if read is None or read.run is None:
                self.gaps["run"] = REMOVED
                continue
            self.run(run, read)
        if self.audience.operator:
            if self.rack.tried and self.sources:
                self.tried()
            for kind, read_owner in (
                ("plan", self.mirrors),
                ("pr", self.pulls),
                ("finding", self.fixes),
                ("ledger", self.ledger),
                ("playbook", self.books),
                ("coordinator", self.coordinator),
            ):
                if kind in self.audience.kinds and (kind in ("pr", "playbook") or self.on(kind)):
                    self.call.check_on()
                    read_owner()

    def run(self, run: IndexedRun, read: RunRead) -> None:
        self.sources.update(read.sources)
        self.repos.update(dict.fromkeys(read.sources, run.repo))
        # A run can name a plan kept outside a checkout. An import from that path in another repository
        # does not confer access to its mirror, or make any remaining candidate an exact match.
        for plan in read.plans:
            directory = directory_of(plan["path"])
            direct = read.run is not None and plan["path"] == read.run["plan_path"]
            if not (direct and checkout_root(directory) is None) and not self.own(directory, run.started_at):
                self.gaps["plan_step"] = UNPROVEN_SCOPE
                read = replace(read, plans=())
                break
        links = exact_links(read)
        parents: dict[str, list[str]] = defaultdict(list)
        for edge in links.edges:
            if edge["standing"] == "exact":
                parents[edge["from_id"]].append(edge["to_id"])
        for plan in read.plans:
            if self.audience.operator and plan["key"] not in self.plans:
                self.plan(plan, run.repo)
        for ref, source in links.sources.items():
            if ref not in self.rows:
                self.add(
                    "plan_step",
                    source["locator"],
                    source["title"],
                    "unknown",
                    None,
                    repo=run.repo,
                    ref=ref,
                    coverage=source["coverage"],
                )
        records: dict[str, Any] = {item["evidence"][0]: item for item in read.records}
        steps = {step["step_id"]: step for step in read.steps}
        for ref, source in read.sources.items():
            loc = source["locator"]
            kind = loc["kind"]
            row = records.get(ref, {})
            proof = row.get("proof", {})
            step = steps.get(loc.get("step", ""), {})
            state = step.get("state", "ended" if run.ended_at is not None else "open")
            revision, link = source["revision"], _pull(proof.get("pr"))
            at = source["effective_at"]
            if kind == "decision":
                state, at = row["state"], row["effective_at"]
            elif kind == "step" and step["kind"] == "change" and self.audience.operator:
                facts, seen = step["close_facts"] or {}, step["observed"]
                revision = _commit(facts.get("claim")) or _commit(seen.get("head"))
                link = _pull(facts.get("pr")) or _pull(seen.get("pr_url"))
                at = _time(step["closed_at"])
                if at is None and revision:
                    ready = self.rack.runs.last_event(run.id, loc["step"], "ready")
                    at = _time(ready["at"]) if ready else None
            elif kind in ("report", "merge"):
                state = proof.get("kind", "reported")
                if kind == "merge":
                    revision = proof.get("commit")
                if state == "claim":
                    at = row["effective_at"]
            if kind == "step" and not self.audience.operator:
                state = "unknown"
            self.add(
                kind,
                loc,
                source["title"],
                state,
                at,
                repo=run.repo,
                ref=ref,
                coverage=source["coverage"],
                revision=revision,
                link=link,
                proof=state if state in ("merge", "report") else None,
                standing={"same": "current", "changed": "stale"}.get(wire.freshness(source), "unknown"),
                detail=row.get("answer") or row.get("reason") or row.get("limits"),
                about=tuple(parents[ref]),
            )

    def plan(self, plan: Mapping[str, Any], repo: str) -> None:
        key = plan["key"]
        self.plans.add(key)
        for step in plan["plan"]["steps"]:
            loc = {"kind": "plan_step", "plan": key, "step": step["id"]}
            ref = wire.source_id(self.project, loc)
            planned = tuple(path for path in step.get("files", []) if merge_scope._can_be_said(path))
            self.add(
                "plan_step",
                loc,
                step["title"],
                step["state"],
                _time((step.get("done") or {}).get("at")),
                repo=repo,
                ref=ref,
                planned=planned,
                origin="plan",
            )

    def mirrors(self) -> None:
        for summary in self.rack.plans.answer(version=LIST_VERSION)["plans"]:
            key = summary["key"]
            if key in self.plans or not self.own(summary["directory"], _time(summary["synced_at"])):
                continue
            self.call.check_on()
            plan = self.rack.plans.get(key)
            if plan is None:
                self.gaps["plan_step"] = REMOVED
            elif plan["directory"] == summary["directory"]:
                self.plan(plan, self.repository.key)

    def tried(self) -> None:
        """Take the operator tree's traced evidence before its display limit. One project selection avoids
        looking up every run in the project anew for each run. No imported row bypasses a cited source's gate."""
        stores = self.rack.tried
        assert stores is not None
        page = wire.SelectReply(
            project=self.call.project.wire(),
            rev=0,
            read_at=self.now,
            selection={"project": self.project, "ref": None, "known_at": None},
            sources=list(self.sources.values()),
            records=[],
            edges=[],
            absent=[],
            coverage=[],
            next_before=None,
        )
        runs, foreign = review_sources._runs(self.call, page)
        found = review_sources._Reader(self.call, stores, page, None).read(runs)
        self.gaps.update(dict.fromkeys(found.unproven, UNPROVEN_SCOPE))
        self.gaps.update(dict.fromkeys(found.cut, LIMITED))
        if foreign:
            self.gaps["run"] = UNPROVEN_SCOPE
        for trace in audience_projection(found.traced, self.audience):
            for place, row in enumerate(trace.item or ()):
                kind, key = row["kind"], row["id"]
                ref = key if kind == "finding" else record_id(kind, self.project, key, str(place))
                self.add(
                    kind,
                    {kind: key},
                    row["what"],
                    row["verdict"],
                    row["at"],
                    repo=self.repos[row["about"]],
                    ref=ref,
                    revision=row["revision"],
                    standing=row["standing"],
                    detail=row["reason"],
                    about=(row["about"],),
                )

    def pulls(self) -> None:
        index = self.owners.index(self.repository)
        if index is None:
            return
        fetched, rows = index.snapshot()
        meta = index.meta()
        if fetched is None or meta.get("error"):
            self.gaps["pr"] = UNREADABLE
        elif meta.get("truncated"):
            self.gaps["pr"] = LIMITED
        with self.rack.store.db.read() as conn:
            for row in rows.values():
                number, state = row.get("number"), row.get("state")
                if type(number) is not int or number <= 0 or state not in ("open", "merged", "closed"):
                    self.gaps["pr"] = UNREADABLE
                    continue
                at = _pr_time(row)
                if at is not None and project_of_record_in(conn, self.repository.key, at) != self.project:
                    continue
                url = _pull(row.get("url"))
                if url and url.rsplit("/", 1)[1] != str(number):
                    url = None
                head, base = _commit(row.get("head_oid")), row.get("base_ref")
                ref = self.add(
                    "pr",
                    {"number": number},
                    f"Pull request {number}",
                    state,
                    at,
                    link=url,
                    revision=head,
                    coverage=COVERED if url else UNREADABLE,
                )
                if state == "merged":
                    self.merged[ref] = None
                    if head is not None and isinstance(base, str) and at is not None:
                        self.merged[ref] = merge_scope.Landing(number, head, base, at)

    def fixes(self) -> None:
        """A job has its own repository. A hand-attached fix has only the finding that named it.
        Keep history entries on that finding alone, never a group's newest fix from another project."""
        stores = self.rack.tried
        assert stores is not None
        lessons = "lesson" in self.audience.kinds and self.on("lesson")
        with self.rack.runs.db.read() as conn:
            jobs = select(
                conn,
                "SELECT j.id, j.repository, j.subject, j.at, j.settled_at, j.pr, j.proof, f.merged_at, "
                "CASE WHEN f.merged_at IS NOT NULL AND f.waits IS NULL THEN f.over_at END AS resolved_at "
                "FROM fix_jobs j LEFT JOIN fix_finishes f ON f.job = j.seq "
                "WHERE j.repository IN (SELECT value FROM json_each(?)) AND j.pr IS NOT NULL "
                "AND (? OR j.subject LIKE 'f-%') ORDER BY j.seq",
                compact_json(self.rack.store.keys_of(self.project)),
                lessons,
            )
        for job in jobs:
            repo, subject = job["repository"], job["subject"]
            if self.rack.store.project_of_record(repo, job["at"]) != self.project:
                continue
            lesson = fix_is_lesson(subject)
            if lesson:
                held = stores.lessons.detail({"id": subject})["lesson"] if self.on("lesson") else None
                if not held or held["state"] == "dropped" or held["repository"] != repo:
                    continue
            # ready_with_commit verifies the landing. What that fixes stays a claim until the owner resolves it.
            landed = job["merged_at"] is not None or (job["proof"] is not None and fix_commit(job["pr"]) is not None)
            self.fix(
                repo,
                {"job": job["id"], "subject": subject},
                job["pr"],
                job["resolved_at"] or job["merged_at"] or job["settled_at"],
                "resolved" if job["resolved_at"] else "landed" if landed else "claimed",
                "lesson" if lesson else "finding",
                shown_words(job["proof"]),
            )
        for found in list(self.rows.values()):
            row = found.item
            if row.kind != "finding":
                continue
            before = None
            while self.on("finding"):
                page = stores.findings.detail(FindingDetailRead(row.id, before))
                for entry in page.history:
                    link = entry.get("link", {})
                    ref = entry.get("ref") if entry["kind"] == "claimed" else link.get("ref")
                    if not ref or self.is_job(entry):
                        continue
                    self.fix(
                        row.repo, {"finding": row.id, "rev": entry["rev"]}, ref, int(entry["at"]), entry["kind"], "finding", None
                    )
                before = page.next_before
                if before is None:
                    break

    def is_job(self, entry: Mapping[str, Any]) -> bool:
        """A job's own claim has already been read in the project's jobs, or belongs to another project."""
        job = entry.get("submission_id")
        if not job:
            return False
        with self.rack.runs.db.read() as conn:
            return bool(select(conn, "SELECT 1 FROM fix_jobs WHERE id = ? AND lineage = ?", job, entry["actor"]["lineage"]))

    def fix(
        self, repo: str, locator: dict[str, str | int], ref: str, at: int, state: str, origin: str, detail: str | None
    ) -> None:
        change = fix_change(ref)
        commit = _commit(change.which) if isinstance(change, Change) and change.kind == "commit" else None
        link = _pull(ref) or fix_commit(ref)
        subject = str(locator.get("subject") or locator["finding"])
        self.add(
            "fix",
            locator,
            "Fix for " + subject,
            state,
            at,
            repo=repo,
            revision=commit,
            link=link,
            detail=detail,
            proof="landed" if state in ("landed", "resolved") else None,
            origin=origin,
            about=(subject,) if subject in self.rows else (),
        )

    def ledger(self) -> None:
        ledger = self.owners.ledger
        assert ledger is not None
        rows = ledger.read()
        if len(rows) == MAX_READ_ROWS:
            self.gaps["ledger"] = LIMITED
        for row in rows:
            # Inbox copies are already represented by the run's decision, including later corrections.
            # A hook's cwd is a basename. Neither it nor a session label establishes a repository.
            path, question, answer = row.get("doc"), row.get("question"), row.get("answer")
            if row.get("source") != SOURCE_DOC or not isinstance(path, str) or "\0" in path or not os.path.isabs(path):
                continue
            at = _time(row.get("date"))
            if (
                not self.own(os.path.dirname(os.path.realpath(path)), at)
                or not isinstance(question, str)
                or not isinstance(answer, str)
            ):
                continue
            key = record_id("ledger", self.project, path, question)
            self.add("ledger", {"entry": key}, question, "answered", at, ref=key, detail=shown_words(answer))

    def books(self) -> None:
        books = self.owners.books()
        if books is None:
            return
        # Read only the directories first. A mixed book cannot be opened as a source of one project.
        with books.db.read() as conn:
            dirs = select(
                conn,
                "SELECT r.id, r.started_at, json_extract(s.value, '$.directory') AS directory "
                "FROM playbook_runs r, json_each(r.body, '$.steps') s WHERE json_extract(s.value, '$.kind') = 'agent'",
            )
        owned: dict[str, list[bool]] = defaultdict(list)
        for row in dirs:
            owned[row["id"]].append(self.own(row["directory"], row["started_at"]))
        for key, matches in owned.items():
            if not all(matches) or not self.on("playbook"):
                continue
            run = books.run(key)
            if run is None:
                self.gaps["playbook"] = REMOVED
                continue
            book, rev = run["playbook"], run["playbook_rev"]
            if not self.on("playbook"):
                return
            version = books.version({"id": book, "rev": rev})["version"]
            self.add(
                "playbook",
                {"run": key, "id": book, "rev": rev},
                version["body"]["title"] if version else run["body"]["title"],
                run["state"],
                run["ended_at"] or run["started_at"],
                coverage=COVERED if version else REMOVED,
            )

    def coordinator(self) -> None:
        plugin = self.owners.coordinator
        assert plugin is not None
        code, state = plugin.handle_get("/state", {})
        if code != 200 or not isinstance(state, dict) or not isinstance(state.get("findings"), list) or state.get("error"):
            self.gaps["coordinator"] = UNREADABLE
            return
        for row in state["findings"]:
            if not isinstance(row, dict) or row.get("dismissed"):
                continue
            key, at = row.get("key"), _time(row.get("last_active"))
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}:[a-z][a-z-]{0,39}", key):
                continue
            if self.own(row.get("cwd"), at):
                headline = row.get("headline")
                self.add("coordinator", {"key": key}, headline if isinstance(headline, str) else None, "suggestion", at)

    def finish(self) -> History:
        audience = history_audience(self.call.caller, self.on)
        if audience != self.audience:
            raise MapRefused("off", "the available sources changed during the read")
        visible = [each.item for each in audience_projection(self.rows.values(), audience)]
        links = delivery_links(visible)
        paths = self.paths(visible)
        records = tuple(
            replace(
                row,
                paths=paths.get(row.id, ()),
                about=links.get(row.id, row.about),
            )
            for row in sorted(visible, key=lambda item: item.id)
        )
        kinds = {"run", "step", "merge", "report", "decision", "plan_step"}
        if audience.operator:
            kinds.update(("pr", "finding", "review", "lesson", "fix", "ledger", "playbook", "coordinator"))
        areas = {}
        for kind in sorted(kinds):
            gate = "finding" if kind == "fix" else kind
            if gate not in audience.kinds:
                areas[kind] = OFF
                continue
            areas[kind] = self.gaps.get(kind) or area_of(row.coverage for row in records if row.kind == kind)
        self.call.check_on()
        if (
            self.rack.store.opened(self.project).repository != self.repository
            or history_audience(self.call.caller, self.on) != audience
        ):
            raise MapRefused("off", "the available sources changed during the read")
        return History(self.project, self.now, records, areas)

    def paths(self, rows: list[HistoryRecord]) -> dict[str, tuple[str, ...]]:
        """What the commit of each row changed, by the id of the row."""
        root = self.repository.root
        here = [row for row in rows if row.repo == self.repository.key and row.kind in PATH_KINDS]
        merged = [landing for row in here if (landing := self.merged.get(row.id)) is not None]
        self.call.check_on()
        landed = merge_scope.landing_commits(root, merged)
        commits = {
            row.id: landed.get(int(row.locator["number"])) if row.id in self.merged else _commit(row.revision) for row in here
        }
        asked = {commit for commit in commits.values() if commit is not None}
        if not asked:
            return {}
        changed = {
            commit: tuple(sorted({path for path in paths if merge_scope._can_be_said(path)}))
            for commit, paths in merge_scope.changed_paths(root, asked).items()
        }
        return {ref: changed[commit] for ref, commit in commits.items() if commit in changed}
