"""What came of a follow-up that the operator approved, beside the question that it was approved for.

NOTHING IS KEPT HERE, STARTED OR SETTLED. A trail is worked out at each look from what others keep: the approval (`proposals.py`), the note on its
step, the links of runs (`links.py`) and the operator's word on them (`hints.py`), the drafts, versions and runs of PLAYBOOKS, and the operator's
readings (`coverage.py`). Only runs that were open since the approval and that deliver its step are read again, and only for who opened the trail.

THE QUESTION HAS AN ID OF ITS OWN (`question_id`): of the project, the record that asks, its kind and what is at stake. Its words, its goal and the
step that it was handed to may change, and other approvals of the same question have the same id. A trail is of ONE approved version, with the target
at the revision that it was approved for. Its reasoning is shown as it was approved, whatever became of it since.

WHAT PROVES THAT WORK CAME OF IT, by where the text went:

- a plan step: a run step whose stored id says that it delivers that plan step, while the step has the text. A run step that only looks like it is
  `suggested` until the operator confirms it, with the same press and in the same log as any other link (`correct_link`);
- PLAYBOOKS: a step whose instruction IS the approved text, to the letter, in a draft, a version or a run. The offer behind a draft lives ten minutes
  in memory (`playbook_handoff.py`), so what the store keeps is the only lasting proof. A text that was edited there proves nothing any more, and
  neither does one that was approved for two questions. What the session of that step says came of its work is then of this trail;
- a plan that was not there yet: nothing. The operator says it by reading a result against the case.

THE ANSWER IS WHAT THE OPERATOR READ AGAINST THE CASE, later than the approval and of later work. A note, an accepted draft, a run that is over, a
ticked step and a merge are none of it, however exact the link to them is: `state` says `untested` when a merge is all that came. What is for the
case or against it is `coverage.py`'s alone. Two sessions with the same result are two (`sessions`), and one session that says it twice is one.

AN ANSWER SETTLES NOTHING. `record` is the saved idea or result as it is, and only the operator's own press on it changes that (`ideas.py`).
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any, TypedDict, cast

from tldrack.findings import compact_json
from tldrack.project_map import coverage, handoff, hints, links, proposals, question_routes, wire
from tldrack.project_map.goals import Case, Goal
from tldrack.project_map.history_sources import HistoryRecord
from tldrack.project_map.ops import MapCall
from tldrack.project_map.run_sources import record_id, run_records, shown_line
from tldrack.project_map.store import MapRefused, MapView

#: Approved versions that one look lists, and what one trail shows of each kind.
MAP_FOLLOWED_MAX = 50
MAP_TRAIL_WORK_MAX = 50
MAP_TRAIL_BOOKS_MAX = 20
MAP_TRAIL_RUNS_MAX = 20
MAP_TRAIL_RESULTS_MAX = 100
MAP_TRAIL_LEFT_MAX = 100
#: How sure it is that work came of the approved text. `exact`: a stored id, or the text itself. The operator says the last two.
MAP_TRAIL_STANDINGS = ("exact", "suggested", "confirmed", "rejected")
#: Where the approved text is in PLAYBOOKS. `superseded`: the playbook moved on without it.
MAP_BOOK_STATES = ("draft", "saved", "superseded", "archived")
#: What a result is to the question. `delivery`: it says that something is there, and nobody measured anything. `apart`: it was read since, and is of
#: work that is not known to be later.
MAP_TRAIL_ROLES = ("answer", "unread", "delivery", "elsewhere", "apart", "lost")
#: What came of the question, the first that holds. `lapsed`: every answer is stale or cannot be read now.
MAP_TRAIL_STATES = ("contested", "answered", "lapsed", "unread", "untested", "under_way", "no_result", "not_run")
#: What is still open. `link`: nobody said whether that work came of this.
MAP_TRAIL_LEFT = ("link", "unread", "contrary", "stale", "lost", "delivery")
#: The states of a LEAD run's step in which nobody started on it, and in which it is over. Then those of a playbook run's step that somebody started.
_NOT_STARTED, _OVER = ("pending",), ("closed", "abandoned", "failed")
_ASKED = ("starting", "running", "done")
_SURE = ("exact", "confirmed")
_TELLING = ("supports", "contradicts")
NO_TRAIL = "this project has no such approved text for that question"

Row = dict[str, Any]


class TrailName(TypedDict):
    """One approved version, by the question that it was for."""

    question: str
    proposal: str
    version: int


class Followed(TypedDict):
    """An approved version to follow. `asks` null: its words were removed."""

    question: str
    proposal: str
    version: int
    at: int
    asks: str | None
    goal: str
    target: proposals.TargetRef | None


class AskedRecord(TypedDict):
    """The record that asks, as it is now."""

    ref: str
    kind: str
    title: str
    state: str | None


class Before(TypedDict):
    """What the question rested on when it was approved. `title` null: it cannot be read now."""

    ref: str
    side: str
    title: str | None


class LinkToSay(TypedDict):
    """What `correct_link` takes to say whether work came of this."""

    record: str
    link: str
    event: int


class Work(TypedDict):
    """A run step that delivers the plan step, or may. `link` null: there is nothing to say about it, or not yet."""

    source: str
    run: str
    step: str
    title: str
    state: str
    standing: str
    link: LinkToSay | None


class BookRun(TypedDict):
    """A run that asked exactly the approved text. `step`: where that step of it is."""

    run: str
    rev: int
    state: str
    step: str
    at: int
    ended_at: int | None


class Book(TypedDict):
    """`rev`: the last version with the text, or what a draft was made of. `id` null: a draft of no playbook yet."""

    id: str | None
    draft: str | None
    title: str
    rev: int | None
    state: str
    standing: str
    runs: list[BookRun]


class CameBy(TypedDict):
    """The work that a result is of: the source id of a run's step, or a playbook run."""

    ref: str
    standing: str


class Came(TypedDict):
    """One result. `title` null: it cannot be read now. `by` null: no id says that it came of this."""

    ref: str
    role: str
    title: str | None
    said: str | None
    limits: str | None
    conditions: str | None
    maker: str | None
    at: int | None
    standing: str
    coverage: wire.Coverage
    source: str | None
    link: str | None
    reading: coverage.Reading | None
    by: CameBy | None


class Answer(TypedDict):
    """`sessions`: how many different ones are behind what answers it now. Work that nobody is named for counts as none."""

    state: str
    sessions: int


class CaseThen(TypedDict):
    """`was`: what the case came to when the text was approved, null when nobody can say."""

    id: str
    title: str
    conditions: str | None
    was: str | None
    now: str


class Left(TypedDict):
    why: str
    ref: str


class NextAsk(TypedDict):
    question: proposals.QuestionRef
    text: str
    check: str | None
    stop: str | None


class NextCheck(TypedDict):
    """The first check that the goal has now. `same`: it is the question of this trail. `asks` null: no question is about that case yet."""

    case: str
    title: str
    conditions: str | None
    kind: str
    same: bool
    asks: NextAsk | None
    cites: list[str]


class TrailGoal(TypedDict):
    id: str
    rev: int
    title: str
    state: str


class Trail(TypedDict):
    """`case` null: the goal has it no more. `books` null: PLAYBOOKS is off. `nearby`: later results near the case that nobody read, and that no id
    ties to this. `stop`: every case in scope has support. `gap`: not all of the project's work could be read."""

    question: str
    approval: proposals.Proposal
    goal: TrailGoal | None
    step: handoff.NoteStep | None
    record: AskedRecord | None
    before: list[Before]
    work: list[Work]
    books: list[Book] | None
    results: list[Came]
    more: int
    nearby: int
    answer: Answer
    case: CaseThen | None
    left: list[Left]
    next: NextCheck | None
    stop: bool
    gap: bool


def question_id(project: str, question: proposals.QuestionRef) -> str:
    named = [project, "question", question["id"], question["kind"], question["ref"]]
    return f"question-{hashlib.sha256(compact_json(named).encode('utf-8')).hexdigest()[:12]}"


def approvals_of(view: MapView) -> list[proposals.Proposal]:
    """Every version that was approved, the newest first. A later decline or another version takes none away: work may have followed it."""
    approved = [each for each in view.own(proposals.KIND) if each.said["act"] == "approve"]
    return [proposals._proposal(each) for each in reversed(approved)]


def followed_of(project: str, kept: Iterable[proposals.Proposal]) -> list[Followed]:
    return [
        {
            "question": question_id(project, each["question"]),
            "proposal": each["proposal"],
            "version": each["version"],
            "at": each["at"],
            "asks": each["says"]["question"] if each["says"] is not None else None,
            "goal": each["goal"],
            "target": proposals._target_ref(each["target"]),
        }
        for each in kept
    ]


def trace_followup(call: MapCall, named: TrailName | None = None) -> tuple[MapView, list[Followed], Trail | None]:
    """The approved versions, and the trail of the one that is named or else of the newest. None was approved: there is no trail, and nothing of the
    project is opened for it."""
    view = call.rack.store.read_as_of(call.project.id)
    kept = approvals_of(view)
    listed = followed_of(call.project.id, kept)
    if named is None:
        chosen = kept[0] if kept else None
    else:
        wanted = (named["question"], named["proposal"], named["version"])
        places = [(each["question"], each["proposal"], each["version"]) for each in listed]
        if wanted not in places:
            raise MapRefused("unknown_ref", NO_TRAIL)
        chosen = kept[places.index(wanted)]
    if chosen is None:
        return view, listed, None
    found = _Trace(call, chosen, kept).trail()
    call.check_on()
    return call.rack.store.read_as_of(call.project.id), listed, found


# ── Where the text went ───────────────────────────────────────────────────────────────────────────────────────────


def _read_runs(call: MapCall, step: str, since: int) -> None:
    """Read again each run that was open since and has a step that delivers the plan step `step`, or may."""
    for run in call.rack.index.runs_of(call.project.id):
        if run.ended_at is not None and run.ended_at < since:
            continue
        call.check_on()
        read = run_records(
            call.rack.runs, call.rack.plans, project=call.project.id, repo=run.repo, run_id=run.id, clock=call.rack.store.clock
        )
        if read is not None and any(edge["to_id"] == step for edge in links.exact_links(read).edges):
            question_routes.read_again(call, run)


@dataclass(frozen=True)
class _Books:
    """Where PLAYBOOKS has a text, and each session that was asked it, with the run."""

    rows: list[Book]
    sessions: Mapping[str, CameBy]


def _books_with(call: MapCall, text: str, since: int, standing: str) -> _Books | None:
    """Each draft and playbook of this project with a step that says exactly `text`. None: PLAYBOOKS is off. A playbook with a step in another
    project is not opened."""
    store = _store_of(call)
    if store is None:
        return None
    rows: list[Book] = []
    sessions: dict[str, CameBy] = {}

    def ours(body: Mapping[str, Any]) -> bool:
        homes = [call.rack.store.project_at(step["directory"]) for step in body["steps"] if step["kind"] == "agent"]
        return bool(homes) and all(home is not None and home.id == call.project.id for home in homes)

    def saying(body: Mapping[str, Any]) -> list[str]:
        return [step["id"] for step in body["steps"] if step.get("instruction") == text] if ours(body) else []

    listing = store.listing({"show": "live"})
    for row in listing["drafts"]:
        draft = store.draft(row["id"]) if row["at"] >= since else None
        if draft is not None and saying(draft["body"]):
            head = {"id": draft.get("playbook"), "draft": draft["id"], "title": shown_line(draft["body"]["title"], "draft")}
            rows.append(cast(Book, {**head, "rev": draft.get("rev"), "state": "draft", "standing": standing, "runs": []}))
    opened = {row["playbook"]: row["id"] for row in listing["runs"]}
    for head in (*listing["playbooks"], *store.listing({"show": "archived"})["playbooks"]):
        call.check_on()
        rev = _version_with(store, head, since, saying)
        runs = []
        for run in _runs_since(store, head["id"], opened.get(head["id"]), since):
            for step in saying(run["body"]):
                at = next(each for each in run["steps"] if each["step"] == step)
                runs.append(_book_run(run, at["state"]))
                if at["lineage"] is not None:
                    sessions[at["lineage"]] = {"ref": run["id"], "standing": standing}
        if rev is None and not runs:
            continue
        state = "archived" if head["archived"] else "saved" if rev == head["rev"] else "superseded"
        said = {"id": head["id"], "draft": None, "title": shown_line(head["title"], head["id"]), "rev": rev}
        rows.append(cast(Book, {**said, "state": state, "standing": standing, "runs": runs[:MAP_TRAIL_RUNS_MAX]}))
    return _Books(rows[:MAP_TRAIL_BOOKS_MAX], sessions)


def _store_of(call: MapCall) -> Any:
    """The playbooks as the project's history reads them, or None while PLAYBOOKS is off."""
    owners = call.rack.owners
    return owners().books() if owners is not None else None


def _version_with(store: Any, head: Mapping[str, Any], since: int, saying: Any) -> int | None:
    """The newest version with the text. None that is older than the approval can have it from there."""
    for rev in range(head["rev"], 0, -1):
        version = store.version({"id": head["id"], "rev": rev})["version"]
        if version is None:
            continue
        if version["at"] < since:
            return None
        if saying(version["body"]):
            return rev
    return None


def _runs_since(store: Any, book: str, opened: str | None, since: int) -> Iterator[Row]:
    """The open run and those that are over, the newest first. An open one may have been joined since, so when it started says nothing."""
    if opened is not None and (run := store.run(opened)) is not None:
        yield run
    before: dict[str, int] = {}
    while True:
        page = store.past_runs({"runs": book, "limit": MAP_TRAIL_RUNS_MAX, **before})
        for row in page["runs"]:
            if row["ended_at"] is not None and row["ended_at"] < since:
                return
            if (run := store.run(row["id"])) is not None:
                yield run
        if page["next_before"] is None:
            return
        before = {"before": page["next_before"]}


def _book_run(run: Row, step: str) -> BookRun:
    return {
        "run": run["id"],
        "rev": run["playbook_rev"],
        "state": run["state"],
        "step": step,
        "at": run["started_at"],
        "ended_at": run["ended_at"],
    }


# ── What came of it ───────────────────────────────────────────────────────────────────────────────────────────────


class _Trace:
    """One approved version, followed to what there is now."""

    def __init__(self, call: MapCall, kept: proposals.Proposal, others: Sequence[proposals.Proposal]) -> None:
        self.call, self.project = call, call.project.id
        ((self.kept, self.basis),) = proposals.rechecked(call, [kept])
        self.question = question_id(self.project, kept["question"])
        self.since = kept["at"]
        self.others = others
        target = kept["target"]
        locator = {"kind": "plan_step", "plan": target["plan"], "step": target["step"]} if target is not None else None
        self.plan_step = wire.source_id(self.project, locator) if locator is not None else None
        if self.plan_step is not None:
            _read_runs(call, self.plan_step, self.since)
        held = call.rack.store.read_as_of(self.project).own("goals")
        known = kept["goal"] in coverage.roadmap_of(held).goals
        self.look = question_routes.look(call, kept["goal"]) if known else None
        evidence = self.look.evidence if self.look is not None else None
        self.board = evidence.board if evidence is not None else coverage.board_of(call)

    # ── The case ──

    @cached_property
    def goal(self) -> Goal | None:
        return self.board.roadmap.goals.get(self.kept["goal"])

    @cached_property
    def case(self) -> Case | None:
        return _case_in(self.goal, self.kept["case"])

    @cached_property
    def beside(self) -> tuple[coverage.CaseRow | None, list[coverage.Found]]:
        if self.goal is None or self.case is None:
            return None, []
        return coverage.case_state(self.board, self.goal, self.case)

    def _case_then(self) -> CaseThen | None:
        row, _found = self.beside
        if row is None:
            return None
        before = coverage.board_of(self.call, self.since)
        goal = before.roadmap.goals.get(self.kept["goal"])
        case = _case_in(goal, self.kept["case"])
        was = coverage.case_state(before, goal, case)[0]["state"] if goal is not None and case is not None else None
        return {"id": row["id"], "title": row["title"], "conditions": row["conditions"], "was": was, "now": row["state"]}

    # ── Where it went ──

    @cached_property
    def work(self) -> list[Work]:
        """The run steps of the plan step, the newest first. Without the text on that step an id proves work on the step, and not that it followed this."""
        if self.plan_step is None:
            return []
        joined, _more = self.board.view.edges([self.plan_step])
        edges = [edge for edge in joined if edge["relation"] == "delivers" and edge["to_id"] == self.plan_step]
        steps = cast("dict[str, Row]", self.board.view.items([edge["from_id"] for edge in edges]))
        over = {run.id for run in self.call.rack.index.runs_of(self.project) if (run.ended_at or self.since) < self.since}
        found: list[Work] = []
        for edge in edges:
            source = steps.get(edge["from_id"])
            if source is None or source["locator"]["run"] in over:
                continue
            named, row = source["locator"], self._rows.get(source["id"])
            sure = edge["standing"] == "exact" and self.kept["there"]
            found.append(
                {
                    "source": source["id"],
                    "run": named["run"],
                    "step": named["step"],
                    "title": source["title"],
                    "state": row.state if row is not None else "unknown",
                    "standing": "exact" if sure else "suggested",
                    "link": None,
                }
            )
        found.sort(key=lambda each: (each["run"], each["step"]), reverse=True)
        unsure = {edge["from_id"] for edge in edges if edge["standing"] == "suggested"}
        return self._as_said(found[:MAP_TRAIL_WORK_MAX], unsure)

    def _as_said(self, found: list[Work], unsure: Collection[str]) -> list[Work]:
        """The same with what the operator said of each link that no id proves. It is said on a result of that work, so one with none has to wait."""
        records = {each["source"]: self._results_of(each["source"]) for each in found if each["source"] in unsure}
        asked = [ref for refs in records.values() for ref in refs]
        said = hints.deliveries(self.call, asked, cast(str, self.plan_step)) if asked else {}
        for each in found:
            record, link = said.get(each["source"], (None, None))
            if record is None or link is None:
                continue
            each["link"] = {"record": record, "link": link["link"], "event": link["event"]}
            if link["standing"] == "confirmed" and self.kept["there"]:
                each["standing"] = "confirmed"
            elif link["standing"] in ("rejected", "hidden"):
                each["standing"] = "rejected"
        return found

    @cached_property
    def _rows(self) -> Mapping[str, HistoryRecord]:
        return {row.id: row for entry in self.board.mapped.body.entries for row in entry.rows}

    def _results_of(self, source: str) -> list[str]:
        """What a run's step came to, and what its session said came of it."""
        run_step = cast(Row, self.board.view.items([source])[source])["locator"]
        own = record_id("result", self.project, run_step["run"], run_step["step"])
        return [ref for ref in self.board.items if ref == own or source in self.board.cites.get(ref, ())]

    @cached_property
    def books(self) -> _Books | None:
        text = self.kept["says"]["text"] if self.kept["says"] is not None else None
        if text is None:
            return _Books([], {}) if _store_of(self.call) is not None else None
        same = [
            each
            for each in self.others
            if each["says"] is not None
            and each["says"]["text"] == text
            and question_id(self.project, each["question"]) != self.question
        ]
        return _books_with(self.call, text, self.since, "suggested" if same else "exact")

    # ── The results ──

    @cached_property
    def came_by(self) -> Mapping[str, CameBy]:
        """The work of this that each result is of, the surest one."""
        found: dict[str, CameBy] = {}
        for each in self.work:
            if each["standing"] == "rejected":
                continue
            for ref in self._results_of(each["source"]):
                if ref not in found or found[ref]["standing"] not in _SURE:
                    found[ref] = {"ref": each["source"], "standing": each["standing"]}
        sessions = self.books.sessions if self.books is not None else {}
        for ref, item in self.board.items.items():
            lineage = proposals._lineage(item.actor)
            if lineage in sessions and ref not in found:
                found[ref] = sessions[cast(str, lineage)]
        return found

    @cached_property
    def results(self) -> list[Came]:
        """What came since, the answers first and the newest of each first. What the question rested on already is in `before`."""
        known = {each["ref"] for each in self.kept["evidence"]}
        readings = {each.item.ref: each.reading for each in self.beside[1] if each.reading is not None}
        since = {ref for ref, reading in readings.items() if reading["at"] >= self.since}
        found = []
        for ref in {*self.came_by, *since} - known:
            item, by = self.board.item(ref), self.came_by.get(ref)
            reading = readings.get(ref) if ref in since else None
            earlier = item.effective_at is not None and item.effective_at < self.since
            if reading is None and earlier:
                continue
            later = not earlier and (item.effective_at is not None or (by is not None and by["standing"] in _SURE))
            found.append(self._came(item.shown(), _role(item, reading, later), reading, by))
        found.sort(key=lambda each: (MAP_TRAIL_ROLES.index(each["role"]), -(each["at"] or 0), each["ref"]))
        return found

    @staticmethod
    def _came(item: coverage.Item, role: str, reading: coverage.Reading | None, by: CameBy | None) -> Came:
        return {
            "ref": item.ref,
            "role": role,
            "title": item.title,
            "said": item.said,
            "limits": item.limits,
            "conditions": item.scope["conditions"] if item.scope else None,
            "maker": proposals._maker(item.actor),
            "at": item.effective_at,
            "standing": item.standing,
            "coverage": item.coverage,
            "source": item.source,
            "link": item.link,
            "reading": reading,
            "by": by,
        }

    def _answer(self) -> Answer:
        fresh = [
            each for each in self.results if each["role"] == "answer" and not cast(coverage.Reading, each["reading"])["stale"]
        ]
        lineages = {proposals._lineage(self.board.item(each["ref"]).actor) for each in fresh}
        return {"state": self._state(fresh), "sessions": len(lineages - {None})}

    def _state(self, fresh: Sequence[Came]) -> str:
        verdicts = {cast(coverage.Reading, each["reading"])["verdict"] for each in fresh}
        roles = {each["role"] for each in self.results}
        if verdicts:
            return "contested" if len(verdicts) > 1 else "answered"
        told = any(
            each["reading"] is not None and each["reading"]["verdict"] in _TELLING
            for each in self.results
            if each["role"] == "lost"
        )
        if "answer" in roles or told:
            return "lapsed"
        if "unread" in roles:
            return "unread"
        if roles & {"delivery", "elsewhere"}:
            return "untested"
        started = [
            each["state"] not in _OVER for each in self.work if each["standing"] in _SURE and each["state"] not in _NOT_STARTED
        ]
        runs = [run for book in (self.books.rows if self.books is not None else []) for run in book["runs"]]
        started += [run["state"] == "open" for run in runs if run["step"] in _ASKED]
        if not started:
            return "not_run"
        return "under_way" if any(started) else "no_result"

    # ── What is left ──

    def _left(self) -> list[Left]:
        """What is still open, in the order of MAP_TRAIL_LEFT. A result against the case is that only beside one for it: alone it is the answer."""
        row, beside = self.beside
        found = [("link", each["source"]) for each in self.work if each["standing"] == "suggested"]
        found += [("unread", each["ref"]) for each in self.results if each["role"] == "unread"]
        if row is not None and row["conflicting"]:
            found += [("contrary", each.item.ref) for each in beside if each.group == "contradicts"]
        for each in self.results:
            if each["role"] == "answer" and cast(coverage.Reading, each["reading"])["stale"]:
                found.append(("stale", each["ref"]))
            elif each["role"] in ("lost", "delivery"):
                found.append((each["role"], each["ref"]))
        found.sort(key=lambda each: MAP_TRAIL_LEFT.index(each[0]))
        return [{"why": why, "ref": ref} for why, ref in found[:MAP_TRAIL_LEFT_MAX]]

    def _next(self) -> tuple[NextCheck | None, bool]:
        """The first check that the goal has now, as `next_questions` ranks it. An empty one is an answer too."""
        comparison = self.look.found.comparison if self.look is not None else None
        if self.goal is None or self.goal["state"] != "active" or comparison is None:
            return None, False
        if not comparison["checks"]:
            return None, comparison["stop"]
        check = comparison["checks"][0]
        case = cast(Case, _case_in(self.goal, check["case"]))
        said = cast("question_routes.Look", self.look).found.shown[check["question"]] if check["question"] is not None else None
        asks: NextAsk | None = None
        if said is not None:
            name = dict(zip(("id", "kind", "ref"), proposals._name(said), strict=True))
            question = cast(proposals.QuestionRef, name)
            asks = {"question": question, "text": said["question"], "check": said["check"]["text"], "stop": said["stop"]}
        found: NextCheck = {
            "case": case["id"],
            "title": case["title"],
            "conditions": case["conditions"],
            "kind": check["kind"],
            "same": asks is not None and asks["question"] == self.kept["question"],
            "asks": asks,
            "cites": [cite["ref"] for cite in (check["against"], check["basis"]) if cite is not None],
        }
        return found, False

    def _before(self) -> list[Before]:
        held = cast("dict[str, Row]", self.board.view.items([each["ref"] for each in self.kept["evidence"]]))

        def title(ref: str) -> str | None:
            kept = self.board.items.get(ref)
            if kept is not None:
                return kept.shown().title
            source = held.get(ref)
            gone = source is not None and source.get("coverage", {}).get("state") == "unavailable"
            return source["title"] if source is not None and not gone else None

        return [{"ref": each["ref"], "side": each["side"], "title": title(each["ref"])} for each in self.kept["evidence"]]

    def _record(self) -> AskedRecord | None:
        ref = self.kept["question"]["id"]
        held = cast("dict[str, Row]", self.board.view.items([ref])).get(ref)
        return (
            {"ref": ref, "kind": held["kind"], "title": held["title"], "state": held.get("state")} if held is not None else None
        )

    def _nearby(self) -> int:
        known = {each["ref"] for each in self.results}
        unread = [each.item for each in self.beside[1] if each.group == "unread" and each.item.measures]
        return sum((item.effective_at or 0) >= self.since and item.ref not in known for item in unread)

    def trail(self) -> Trail:
        place = proposals.kept_step(self.call, self.kept)
        upcoming, stop = self._next()
        goal = self.goal
        return {
            "question": self.question,
            "approval": self.kept,
            "goal": {"id": goal["id"], "rev": goal["rev"], "title": goal["title"], "state": goal["state"]}
            if goal is not None
            else None,
            "step": handoff._step_as_it_is(*place) if place is not None else None,
            "record": self._record(),
            "before": self._before(),
            "work": self.work,
            "books": self.books.rows if self.books is not None else None,
            "results": self.results[:MAP_TRAIL_RESULTS_MAX],
            "more": max(0, len(self.results) - MAP_TRAIL_RESULTS_MAX),
            "nearby": self._nearby(),
            "answer": self._answer(),
            "case": self._case_then(),
            "left": self._left(),
            "next": upcoming,
            "stop": stop,
            "gap": self.board.coverage["result"]["state"] in ("partial", "unavailable"),
        }


def _case_in(goal: Goal | None, case: str | None) -> Case | None:
    return next((each for each in goal["cases"] if each["id"] == case), None) if goal is not None else None


def _role(item: coverage.Item, reading: coverage.Reading | None, later: bool) -> str:
    """One of MAP_TRAIL_ROLES. What the operator made of it comes before what kind of record it is."""
    if item.lost:
        return "lost"
    if reading is None:
        return "unread" if item.measures else "delivery"
    if reading["verdict"] not in _TELLING:
        return "elsewhere"
    return "answer" if later else "apart"
