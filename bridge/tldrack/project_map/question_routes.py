"""The questions of a project that are worth answering next: what is asked, what answers it, and the checks of both.

THE WIRE is `schemas/src/map-questions.ts`, which owns every shape and when a page sends what: see the notes there. This is its Python
twin. `schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-questions.json`. What
asks a question and what orders them: owned by `questions.py`, see the note there.

THE OPERATOR'S ALONE, because the order rests on what they opened last. So no session's pane is answered. Nothing here keeps anything of
it or moves that point, and the reply says how near a question is and not what to.

WHAT IS SHOWN WAS JUST READ. The runs that the chosen questions and their newer results rest on are opened as `select` opens one, and
then all is ranked again, until every run behind the choice was read. So an answer that came in meanwhile, or a proof that went, changes
the choice and not only what the page finds when it opens one. A run that none of these rests on is as the store has it: `changes_since`
reads them all. The runs that a shown question's approved text went to are read too, so what the reply says came back of it did (`followup.py`).

AN INVITATION TO RECONSIDER A CLOSED BRANCH comes only to a caller that asks for it with `revisits`, which a page does on the press that opens or
refreshes the recap. It is a cue, so each one that is shown takes a slot of the day, and that is all that is kept here (`revisit.py`
`Cues`). One that ranks below the questions that are shown takes none.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.project_map import case_routes, coverage, goal_routes, revisit, revisit_routes, wire
from tldrack.project_map.access import visible_records
from tldrack.project_map.goals import Goal
from tldrack.project_map.ops import MapCall, Op
from tldrack.project_map.questions import (
    MAP_CAME_BACK_MAX,
    MAP_CASE_READS_MAX,
    MAP_CHECK_KINDS,
    MAP_GOAL_CHECKS,
    MAP_LEADS_TO,
    MAP_LEFT_OUT,
    MAP_NEWER_BY,
    MAP_NEWER_MAX,
    MAP_QUESTION_KINDS,
    MAP_QUESTION_ORDER,
    MAP_QUESTIONS_MAX,
    CameBack,
    CameResult,
    CaseRead,
    Citation,
    Comparison,
    Focus,
    Found,
    GoalCheck,
    Invited,
    came_back_of,
    named_by,
    newer_of,
    next_questions,
    rests_on,
)
from tldrack.project_map.reads import read_indexed, unread_runs
from tldrack.project_map.return_point import OF_A_RUN, ReturnPoints, still_open
from tldrack.project_map.run_index import IndexedRun
from tldrack.project_map.store import MapRefused, MapView
from tldrack.project_map.visibility import audience_of

MAP_QUESTION_OPS: Mapping[str, str] = MappingProxyType({"next_questions": "operator"})
MAP_AHEAD_BY = ("near", "consequence", "cost", "newest")
NOT_A_SESSION = "what to look at next follows what the operator opened last: no session's pane is told"


class QuestionsRequest(TypedDict, total=False):
    op: str
    project: str
    since: int
    revisits: bool
    goal: str
    known_at: int


class AtStake(TypedDict):
    text: str
    ref: str | None


class WhyNow(TypedDict):
    text: str | None
    ref: str | None
    since: int


class Check(TypedDict):
    kind: str
    text: str | None
    ref: str


class Outcome(TypedDict):
    leads_to: str
    text: str | None


class Order(TypedDict):
    near: str
    consequence: str
    cost: str
    ahead_by: str | None


class NewerResult(TypedDict):
    ref: str
    by: str


class Newer(TypedDict):
    count: int
    results: list[NewerResult]


class Question(TypedDict):
    """`newer` is there only when a result came after the question, and `came_back` only when one came of a check that was approved for it."""

    id: str
    kind: str
    question: str
    at_stake: AtStake
    why_now: WhyNow
    check: Check
    outcomes: list[Outcome]
    stop: str | None
    evidence: list[str]
    also: list[str]
    order: Order
    newer: Newer
    came_back: CameBack


class LeftOut(TypedDict):
    why: str
    count: int


class Answered(TypedDict):
    question: str
    by: str


class Revisits(TypedDict):
    """`notices` are those of the questions of that kind, in their order. `more`: the others that stand."""

    notices: list[revisit.Notice]
    more: int
    dismissed: int
    unavailable: int


class QuestionsReply(TypedDict):
    """`revisits` is there when it was asked for."""

    project: wire.ProjectRef
    rev: int
    read_at: int
    questions: list[Question]
    answered: list[Answered]
    left_out: list[LeftOut]
    unread: int
    gap: bool
    sources: list[wire.SourceRef]
    records: list[wire.Record]
    revisits: Revisits
    comparison: Comparison


# ── The checks ────────────────────────────────────────────────────────────────────────────────────────────────────


def check_questions_request(value: object) -> QuestionsRequest:
    asked = wire._fields("request", value, QuestionsRequest, optional=("since", "revisits", "goal", "known_at"))
    wire._one_of("request.op", asked["op"], tuple(MAP_QUESTION_OPS))
    wire._match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    if "since" in asked:
        wire._at("request.since", asked["since"])
    if "revisits" in asked:
        wire._bool("request.revisits", asked["revisits"])
    if "goal" in asked:
        goal_routes._goal_id("request.goal", asked["goal"])
        if "since" in asked:
            raise wire.MapInvalid("request.since", "a goal compares cases at one time")
    if "known_at" in asked:
        wire._count("request.known_at", asked["known_at"])
        if "goal" not in asked or asked.get("revisits"):
            raise wire.MapInvalid("request.known_at", "only a goal without current notices can be read at a date")
    return cast(QuestionsRequest, asked)


def check_questions_reply(value: object) -> QuestionsReply:
    reply = wire._fields("reply", value, QuestionsReply, optional=("revisits", "comparison"))
    project = wire.check_project(reply["project"], "reply.project")["id"]
    for name in ("rev", "read_at", "unread"):
        wire._at(f"reply.{name}", reply[name])
    wire._bool("reply.gap", reply["gap"])
    held = _held(project, reply)
    asked = [(at, _question(at, item)) for at, item in wire._items("reply.questions", reply["questions"], most=MAP_QUESTIONS_MAX)]
    for place, (at, question) in enumerate(asked):
        if question["why_now"]["since"] > reply["read_at"]:
            raise wire.MapInvalid(f"{at}.why_now.since", "is not after the time of the view")
        if any(ref not in held for ref in named_by(question)):
            raise wire.MapInvalid(at, "names only what is in the reply")
        if question["order"]["ahead_by"] != (_ahead_by(question, asked[place + 1][1]) if place + 1 < len(asked) else None):
            raise wire.MapInvalid(f"{at}.order.ahead_by", "is the first fact that puts it before the next")
    wire._distinct("reply.questions", [repr((each["id"], each["kind"], each["at_stake"]["ref"])) for _at, each in asked])
    answered = wire._items("reply.answered", reply["answered"], most=wire.MAP_PAGE_MAX)
    for at, item in answered:
        said = wire._fields(at, item, Answered)
        for name in ("question", "by"):
            wire._match(f"{at}.{name}", said[name], wire.MAP_RECORD_ID_RE)
            if said[name] not in held:
                raise wire.MapInvalid(f"{at}.{name}", "is in the reply")
    wire._distinct("reply.answered", [item["question"] for _at, item in answered])
    left_out = wire._items("reply.left_out", reply["left_out"], most=len(MAP_LEFT_OUT))
    for at, item in left_out:
        said = wire._fields(at, item, LeftOut)
        wire._one_of(f"{at}.why", said["why"], MAP_LEFT_OUT)
        wire._rev(f"{at}.count", said["count"])
    wire._distinct("reply.left_out", [item["why"] for _at, item in left_out])
    _invited_back(reply, [question for _at, question in asked])
    if "comparison" in reply:
        _comparison(reply)
    return cast(QuestionsReply, reply)


def _comparison(reply: Mapping[str, Any]) -> None:
    at = "reply.comparison"
    data = wire._fields(at, reply["comparison"], Comparison)
    goal_routes._goal_id(f"{at}.goal", data["goal"])
    wire._rev(f"{at}.goal_rev", data["goal_rev"])
    wire._maybe(f"{at}.as_of", data["as_of"], wire._count)
    wire._bool(f"{at}.stop", data["stop"])
    until = data["as_of"]
    if data["goal_rev"] > reply["rev"] or (until is not None and (until > reply["read_at"] or "revisits" in reply)):
        raise wire.MapInvalid(at, "compares one goal at the requested time")
    cases = []
    for where, value in wire._items(f"{at}.checks", data["checks"], most=MAP_QUESTIONS_MAX):
        check = wire._fields(where, value, GoalCheck)
        case_routes._case_id(f"{where}.case", check["case"])
        cases.append(check["case"])
        wire._one_of(f"{where}.kind", check["kind"], MAP_GOAL_CHECKS)
        if check["question"] is not None:
            wire._count(f"{where}.question", check["question"])
            if check["question"] >= len(reply["questions"]):
                raise wire.MapInvalid(where, "names a question in the reply")
        for key, verdict in (("basis", "supports"), ("against", "contradicts")):
            if check[key] is None:
                continue
            path = f"{where}.{key}"
            cite = wire._fields(path, check[key], Citation)
            case_routes._case_id(f"{path}.case", cite["case"])
            case_routes._ref(f"{path}.ref", cite["ref"])
            case_routes._reading(f"{path}.reading", cite["reading"])
            read = cite["reading"]
            if read["verdict"] != verdict or read["rev"] > reply["rev"] or (until is not None and read["at"] > until):
                raise wire.MapInvalid(path, "cites a reading at the time of this view")
            extends = key == "basis" and check["kind"] in ("deepen", "widen")
            if (cite["case"] != check["case"]) != extends or (extends and read["stale"]):
                raise wire.MapInvalid(path, "only current support of another case can be extended")
        if (check["against"] is not None) != (check["kind"] == "conflict") or (not check["basis"] and not check["against"]):
            raise wire.MapInvalid(where, "has a basis or contrary evidence")
        if check["kind"] == "stale" and not check["basis"]["reading"]["stale"]:
            raise wire.MapInvalid(where, "the earlier reading is stale")
    wire._distinct(f"{at}.checks", cases)
    if cases and data["stop"]:
        raise wire.MapInvalid(at, "nothing left to check when stopping")


def _invited_back(reply: Mapping[str, Any], questions: list[Question]) -> None:
    """Each question of a branch to reconsider has its notice, and no notice is without one."""
    asked = [question["at_stake"]["ref"] for question in questions if question["kind"] == "revisit"]
    told: list[str] = []
    if "revisits" in reply:
        said = wire._fields("reply.revisits", reply["revisits"], Revisits)
        for name in ("more", "dismissed", "unavailable"):
            wire._count(f"reply.revisits.{name}", said[name])
        notices = wire._items("reply.revisits.notices", said["notices"], most=MAP_QUESTIONS_MAX)
        told = [revisit_routes.check_notice(at, notice)["branch"]["id"] for at, notice in notices]
    if told != asked:
        raise wire.MapInvalid("reply.revisits", "has the notice of each question that is one")


def _held(project: str, reply: Mapping[str, Any]) -> set[str]:
    held: list[str] = []
    for name in ("sources", "records"):
        for at, item in wire._items(f"reply.{name}", reply[name], most=wire.MAP_REPLY_MAX):
            said = cast("Mapping[str, Any]", wire.check_source(item, at) if name == "sources" else wire.check_record(item, at))
            if said["project"] != project:
                raise wire.MapInvalid(f"{at}.project", "is the one project of the reply")
            if said.get("rev", 0) > reply["rev"]:
                raise wire.MapInvalid(f"{at}.rev", "is not newer than the view")
            held.append(said["id"])
    wire._distinct("reply.records", held)
    return set(held)


def _question(at: str, value: object) -> Question:
    said = wire._fields(at, value, Question, optional=("newer", "came_back"))
    wire._match(f"{at}.id", said["id"], wire.MAP_RECORD_ID_RE)
    wire._one_of(f"{at}.kind", said["kind"], MAP_QUESTION_KINDS)
    wire._words(f"{at}.question", said["question"])
    stake = wire._fields(f"{at}.at_stake", said["at_stake"], AtStake)
    wire._words(f"{at}.at_stake.text", stake["text"])
    if stake["ref"] is not None:
        wire._match(f"{at}.at_stake.ref", stake["ref"], wire.MAP_RECORD_ID_RE)
    why = wire._fields(f"{at}.why_now", said["why_now"], WhyNow)
    wire._maybe(f"{at}.why_now.text", why["text"], wire._words)
    wire._maybe(f"{at}.why_now.ref", why["ref"], wire._ref)
    wire._at(f"{at}.why_now.since", why["since"])
    check = wire._fields(f"{at}.check", said["check"], Check)
    wire._one_of(f"{at}.check.kind", check["kind"], MAP_CHECK_KINDS)
    wire._maybe(f"{at}.check.text", check["text"], wire._words)
    wire._ref(f"{at}.check.ref", check["ref"])
    outcomes = wire._items(f"{at}.outcomes", said["outcomes"], most=2)
    for place, item in outcomes:
        outcome = wire._fields(place, item, Outcome)
        wire._one_of(f"{place}.leads_to", outcome["leads_to"], MAP_LEADS_TO)
        wire._maybe(f"{place}.text", outcome["text"], wire._words)
    wire._maybe(f"{at}.stop", said["stop"], wire._words)
    for name, most in (("evidence", wire.MAP_EVIDENCE_MAX), ("also", wire.MAP_PAGE_MAX)):
        refs = wire._items(f"{at}.{name}", said[name], most=most)
        for place, ref in refs:
            wire._ref(place, ref)
        wire._distinct(f"{at}.{name}", [cast(str, ref) for _place, ref in refs])
    order = wire._fields(f"{at}.order", said["order"], Order)
    for fact, values in MAP_QUESTION_ORDER.items():
        wire._one_of(f"{at}.order.{fact}", order[fact], values)
    if order["ahead_by"] is not None:
        wire._one_of(f"{at}.order.ahead_by", order["ahead_by"], MAP_AHEAD_BY)
    if (said["kind"] == "next_decision") != (stake["ref"] is None):
        raise wire.MapInvalid(f"{at}.at_stake.ref", "is the record at stake, and a card names its decision only in words")
    if len({item["leads_to"] for _place, item in outcomes}) != 2:
        raise wire.MapInvalid(f"{at}.outcomes", "are two that lead to different things")
    if not said["evidence"] or said["evidence"][0] != said["id"]:
        raise wire.MapInvalid(f"{at}.evidence", "starts with the record that asks")
    if (order["cost"] == "stated") != (check["kind"] in ("test", "repeat") and check["text"] is not None):
        raise wire.MapInvalid(f"{at}.order.cost", "is stated when somebody wrote the check down")
    if "newer" in said:
        newer = wire._fields(f"{at}.newer", said["newer"], Newer)
        wire._rev(f"{at}.newer.count", newer["count"])
        results = wire._items(f"{at}.newer.results", newer["results"], most=MAP_NEWER_MAX)
        for place, item in results:
            result = wire._fields(place, item, NewerResult)
            wire._record_id(f"{place}.ref", result["ref"], "result")
            wire._one_of(f"{place}.by", result["by"], MAP_NEWER_BY)
        wire._distinct(f"{at}.newer.results", newer_of(said))
        if min(newer["count"], MAP_NEWER_MAX) != len(results):
            raise wire.MapInvalid(f"{at}.newer.count", "is of all of them, and only past the bound are some not named")
        if set(newer_of(said)) & set(rests_on(said)):
            raise wire.MapInvalid(f"{at}.newer.results", "are results that the question does not rest on")
    if "came_back" in said:
        _came_back(f"{at}.came_back", said["came_back"])
        wire._distinct(f"{at}.came_back.results", came_back_of(said))
    return cast(Question, said)


def _came_back(at: str, value: object) -> None:
    back = wire._fields(at, value, CameBack)
    wire._rev(f"{at}.count", back["count"])
    results = wire._items(f"{at}.results", back["results"], most=MAP_CAME_BACK_MAX)
    for place, item in results:
        result = wire._fields(place, item, CameResult)
        wire._record_id(f"{place}.ref", result["ref"], "result")
        check_case_reads(f"{place}.readings", result["readings"])
    if min(back["count"], MAP_CAME_BACK_MAX) != len(results):
        raise wire.MapInvalid(f"{at}.count", "is of all of them, and only past the bound are some not named")


def check_case_reads(at: str, value: object) -> list[CaseRead]:
    """Readings of one record, each against another case."""
    reads = []
    for place, item in wire._items(at, value, most=MAP_CASE_READS_MAX):
        said = wire._fields(place, item, CaseRead)
        goal_routes._goal_id(f"{place}.goal", said["goal"])
        case_routes._case_id(f"{place}.case", said["case"])
        case_routes._reading(f"{place}.reading", said["reading"])
        reads.append(cast(CaseRead, said))
    wire._distinct(at, [each["case"] for each in reads])
    return reads


def _ahead_by(first: Question, after: Question) -> str | None:
    for fact, values in MAP_QUESTION_ORDER.items():
        before, then = (values.index(cast("Mapping[str, str]", each["order"])[fact]) for each in (first, after))
        if before != then:
            if before > then:
                raise wire.MapInvalid("reply.questions", "come in the order of what is said of each")
            return fact
    since, earlier = first["why_now"]["since"], after["why_now"]["since"]
    if since < earlier:
        raise wire.MapInvalid("reply.questions", "come in the order of what is said of each")
    return "newest" if since > earlier else None


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _answer(call: MapCall, asked: QuestionsRequest) -> QuestionsReply:
    if not audience_of(call.caller, lambda _: False).operator:
        raise MapRefused("not_operator", NOT_A_SESSION)
    if "since" in asked:
        call.rack.store.read_as_of(call.project.id, rev=asked["since"])  # refused here when it is ahead, before a run is opened
    opened: set[str] = set()
    cues = revisit.Cues(call) if asked.get("revisits") else None
    while True:
        seen = look(call, asked.get("goal"), asked.get("known_at"), may=cues.may_show if cues else None, opened=opened)
        view, found, candidates = seen.view, seen.found, seen.candidates
        chosen = [
            each for question in found.shown if question["kind"] == "revisit" for each in seen.may if each.ref == question["id"]
        ]
        if cues is None or cues.take(chosen):
            break
    of_runs, runs = seen.of_runs, seen.runs
    answered = _answered_since(view, of_runs, found, asked["since"]) if "since" in asked else []
    named = [ref for question in found.shown for ref in named_by(question)]
    named += [ref for each in answered for ref in (each["question"], each["by"])]
    items = [found.items[ref] for ref in dict.fromkeys(named)]
    reply: dict[str, Any] = {
        "project": view.project,
        "rev": view.rev,
        "read_at": view.read_at,
        "questions": found.shown,
        "answered": answered,
        "left_out": [{"why": why, "count": count} for why, count in found.left_out.items()],
        "unread": unread_runs(call, view, list(runs.values())),
        "gap": found.gap,
        "sources": [item for item in items if "locator" in item],
        "records": [item for item in items if "locator" not in item],
    }
    if found.comparison is not None:
        reply["comparison"] = found.comparison
    if cues is not None and candidates is not None:
        reply["revisits"] = {
            "notices": [{**each.notice, "shown_on": cues.day} for each in chosen],
            "more": len(candidates.standing) - len(chosen),
            "dismissed": len(candidates.dismissed),
            "unavailable": candidates.unavailable,
        }
    return cast(QuestionsReply, reply)


@dataclass(frozen=True)
class Look:
    """What a project asks now, every run behind it read. `goal` and its `evidence` are there when it was asked of one. `may`: the closed
    branches that may be asked about, of all `candidates`."""

    view: MapView
    found: Found
    of_runs: Collection[str]
    runs: Mapping[str, IndexedRun]
    evidence: revisit.Against | None
    goal: Goal | None
    candidates: revisit.Candidates | None
    may: list[revisit.Candidate]


def look(
    call: MapCall,
    goal: str | None,
    known_at: int | None = None,
    *,
    may: Callable[[list[revisit.Candidate]], list[revisit.Candidate]] | None = None,
    opened: set[str] | None = None,
) -> Look:
    """Read and rank until every run behind the choice was read (module note). `may` is asked which closed branches may come, and without it
    none does. `opened` has the runs that a request read already. It takes no slot of a day. At an earlier moment nothing says what came back."""
    from tldrack.project_map.followup import CheckedBack  # it rests on this module

    store, index, project = call.rack.store, call.rack.index, call.project.id
    opened = set() if opened is None else opened
    back = CheckedBack(call)
    while True:
        call.check_on()
        evidence = revisit.Against(coverage.board_of(call, known_at)) if goal is not None else None
        of = (evidence, evidence.board.goal(goal)) if evidence and goal is not None else None
        candidates = revisit.revisit_candidates(call, evidence) if may is not None else None
        standing = candidates.standing if candidates else []
        if goal is not None:
            standing = [each for each in standing if any(item["id"] == goal for item in each.notice["goals"])]
        shown = may(standing) if may is not None else []
        view = evidence.view if evidence else store.read_as_of(project)
        runs = {run.source: run for run in index.runs_of(project)}
        of_runs = index.sources_of(project)
        focus = _focus(call, view) if view.known_at is None else None
        found = next_questions(view, of_runs, focus, invited(candidates, shown), goal=of)
        behind: list[IndexedRun] = []
        if view.known_at is None:
            reached = {run.source: run for run in (*_runs_behind(call, found, runs), *back.runs(view, found))}
            behind = [run for source, run in reached.items() if source not in opened]
        if not behind:
            if view.known_at is None:
                back.add_to(view, found, evidence.board if evidence else None)
            return Look(view, found, of_runs, runs, evidence, of[1] if of else None, candidates, shown)
        for run in behind:
            opened.add(run.source)
            read_again(call, run)


def invited(candidates: revisit.Candidates | None, may: Iterable[revisit.Candidate]) -> Invited | None:
    """What `next_questions` is given of the closed branches that `may` be asked about."""
    if candidates is None:
        return None
    shown = list(may)
    told = {pair for each in shown for pair in each.pairs}
    told |= {pair for each in (*candidates.standing, *candidates.dismissed) for pair in each.known_pairs}
    return Invited([each.notice for each in shown], told)


def _focus(call: MapCall, view: MapView) -> Focus | None:
    """What the operator opened last, when the project still has it. Only read: `return_point` is who discards what is lost."""
    held = ReturnPoints(call.rack.store).of(view.project["id"], "focus").held
    if held is None or not still_open(view, call.rack.index, held["ref"]):
        return None
    seen = visible_records(view, held["ref"], limit=wire.MAP_REPLY_MAX, before=None)
    return Focus(held["ref"], {item["id"] for item in (*seen.records, *seen.sources)})


def _runs_behind(call: MapCall, found: Found, runs: Mapping[str, IndexedRun]) -> Iterable[IndexedRun]:
    """The runs that hold a source which a chosen question names, or which a newer result that one names cites."""
    by_id = {run.id: run for run in runs.values()}
    behind: dict[str, IndexedRun] = {}
    named = [ref for question in found.shown for ref in named_by(question)]
    named += [ref for question in found.shown for newer in newer_of(question) for ref in found.items[newer]["evidence"]]
    for ref in dict.fromkeys(named):
        locator = found.items[ref].get("locator", {})
        if locator.get("kind") not in OF_A_RUN:
            continue
        run = by_id.get(locator["run"]) if "run" in locator else call.rack.index.run_of(call.project.id, ref)
        if run is not None:
            behind[run.source] = run
    return behind.values()


def read_again(call: MapCall, run: IndexedRun) -> None:
    with call.rack.reading:
        opened = read_indexed(call, run)
    if opened is not None and opened.full is not None:
        raise opened.full


def _answered_since(view: MapView, of_runs: Collection[str], found: Found, since: int) -> list[Answered]:
    """The questions that stood at that revision and have an answer now, whichever of them the page showed."""
    earlier = next_questions(replace(view, rev=since), of_runs, None).standing
    by = {name[0]: ref for name, ref in found.answered.items() if name in earlier}
    newest = sorted(by, key=lambda ref: -found.items[by[ref]]["rev"])
    return [{"question": ref, "by": by[ref]} for ref in newest[: wire.MAP_PAGE_MAX]]


OPS: Mapping[str, Op] = MappingProxyType(
    {"next_questions": Op(MAP_QUESTION_OPS["next_questions"], check_questions_request, _answer, check_questions_reply)}
)
