"""One follow-up for one goal, as a text that the operator can hand on: what it would say, what it rests on, and whether it still holds.

NOTHING STARTS HERE. A preview is computed and kept nowhere. An approval keeps one version of one text: no session, pull request, review, fix
or job comes of it, and no goal, idea or plan changes. What carries a text on reads the record and asks again whether it holds.

WHAT IS PROPOSED IS A QUESTION THAT THE GOAL ALREADY ASKS, one of those that `questions.py` ranks for it, with the case that it bears on. Its words
are somebody's, mostly a session's, so nothing about them is believed:

- **A suggestion is no evidence for itself.** The evidence is what the operator read against the case, for it and against it. The record that asks is
  beside that as `asks`, with what it cites. How many ask the same is said (`also`) and counts for nothing. With no reading that can be opened
  now, there is nothing to approve.
- **`independent` counts sessions, not records**: those whose work can be read, is not stale and was read against this case, without any that is
  behind the question (`asked_by`: accepting a session's draft makes it the operator's, and it is no less that session's suggestion). Work that nobody is named for counts as none. Work that was not read against this case is not here at all, however much it agrees.

WHAT TRAVELS IS ONLY WHAT A WORKER OF THE PROJECT MAY SEE NOW (`near.load_near`). The question, its check and its stop go into the draft when a record
that a worker may see says them in these words. Else the part stays here with why (`blocked`). Evidence goes as a place that a person can open (`place`):
a step of a run, a pull request, a file. What it says is not copied. The ids of the map never go: they lead nowhere outside it.

THE OPERATOR'S OWN TEXT IS HELD TO THE SAME. It may say anything but a secret, an id of the rack, a lesson of the project (a worker that reads one is no
fair half of a comparison any more: `lessons/own_words.py`), or a quote of what a worker may not see. What the operator wrote in the first place is
the operator's to quote, field by field (`_own_texts`): the answer of a decision is the operator's, and what it was asked is not. The text is never
changed or cut here. It is refused, and says why.

A `key` IS OF ALL THAT WAS ON THE SCREEN: the goal at its revision, the question in its words, each piece of evidence as it read, the target as it was, and
the text. `approve_text` takes the key of the preview that showed that text, so what was not reviewed cannot be approved, and neither can what changed.

A RECORD IS OF ONE PROPOSAL (`proposal_id`: the goal, the question and the target) and never changes. Another approval is the next version, a decline is one
too, and the last one counts. Its words are quotes (`store.py` `_OWN_QUOTED`), so removing what one of them was made of removes them. WHETHER IT HOLDS
is asked at each read, and `broken` says what does not (`MAP_PROPOSAL_BROKEN`). `there` says that its step has the text by now: that step is
then not as it was approved, and nothing is left to do. What adds it there: owned by `handoff.py`, see the note there.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any, TypedDict, cast

from tldrack.findings import compact_json
from tldrack.lessons.own_words import copies_words, repeats_any
from tldrack.lessons.wire import Known
from tldrack.pane_typist import RACK_TAGS
from tldrack.plan_doc import MAX_NOTES, SETTLED, note_lines
from tldrack.project_map import coverage, near, question_routes, wire
from tldrack.project_map.erased import Cover
from tldrack.project_map.goals import Goal
from tldrack.project_map.ops import MapCall, _texts
from tldrack.project_map.questions import next_questions, rests_on
from tldrack.project_map.revisit import Against, Candidates, revisit_candidates
from tldrack.project_map.run_sources import cleaned, shown_line
from tldrack.project_map.store import MapMoved, MapRefused, MapView, Own, in_batches

KIND = "proposals"
MAP_PROPOSAL_ID_RE = re.compile(r"proposal-[0-9a-f]{12}")
#: Approvals and declines of one project.
MAP_PROPOSAL_CHANGES_MAX = 1000
#: Plan steps that one goal offers as a target.
MAP_TARGETS_MAX = 50
#: Evidence of one proposal: every reading of a case, and what the question rests on.
MAP_PROPOSAL_EVIDENCE_MAX = 124
#: Characters of a text that is looked at. What may be approved is shorter: `room`.
MAP_PROPOSAL_TEXT_MAX = 8000
MAP_PROPOSAL_ACTS = ("approve", "decline")
MAP_PROPOSAL_SIDES = ("against", "for", "asks")
#: Why words of somebody else do not travel.
MAP_PART_BLOCKED = ("access", "secret", "tracking", "lesson")
#: Why a text cannot be approved as it is. `there`: the target says it already.
MAP_TEXT_BLOCKED = ("secret", "tracking", "lesson", "private", "long", "there")
#: What does not hold any more of an approved text. `superseded`: there is a later version of it.
MAP_PROPOSAL_BROKEN = ("superseded", "goal", "question", "evidence", "access", "target", "lesson", "purged")

#: Ids that name a thing of this rack alone, and the marks of a line that the rack types.
_TRACKING = re.compile(
    r"\b(?:prj|src|result|decision|idea|edge|goal|case|feature|proposal|question|entry|file|audit|review|f)-[0-9a-f]{12}(?:[0-9a-f]{4})?\b"
    r"|\bsha256:[0-9a-f]{8,}|\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|\b[DLP]-[0-9a-f]{8}\b"
    rf"|(?:{'|'.join(map(re.escape, RACK_TAGS))})\b",
    re.IGNORECASE,
)
_CHECK_WORDS = {
    "test": "Check",
    "repeat": "Repeat under",
    "compare": "Compare against",
    "weakest": "Has to show",
    "proof": "Recover or repeat",
}
_OPERATOR = {"kind": "operator"}
#: Tries of one approval while somebody else writes to the project.
_TRIES = 3
NOT_ASKED = "this goal does not ask that question now: compare its next checks again"
NO_TARGET = "this goal links no such plan step that is still to run"
UNSUPPORTED = "nothing that was read against this case can be opened now, and a suggestion is no evidence for itself"
REFUSED_TEXT: Mapping[str, str] = {
    "secret": "the text has a secret or a path of this machine in it",
    "tracking": "the text has an id that means nothing outside this rack",
    "lesson": "the text repeats a lesson of this project",
    "private": "the text quotes something that no worker may see",
    "long": "the text is longer than its target has room for",
    "there": "the target says this already",
}

Row = dict[str, Any]


class QuestionRef(TypedDict):
    """Which question: `Question.name`."""

    id: str
    kind: str
    ref: str | None


class TargetRef(TypedDict):
    plan: str
    step: str


class TargetOption(TypedDict):
    plan: str
    step: str
    plan_title: str
    title: str


class Target(TypedDict):
    """The plan step that a note would be added to, as it is. `revision` is of all that the step says."""

    plan: str
    step: str
    plan_title: str
    title: str
    state: str
    notes: str | None
    revision: str


class Part(TypedDict):
    text: str | None
    blocked: str | None


class ProposalCase(TypedDict):
    id: str
    title: str
    conditions: str | None
    state: str


class ProposalGoal(TypedDict):
    id: str
    rev: int
    title: str


class Evidence(TypedDict):
    """`title` null: it cannot be read now. `reason`: the operator's reading. `same`: of the session that asks."""

    ref: str
    side: str
    title: str | None
    said: str | None
    reason: str | None
    stale: list[str]
    maker: str | None
    same: bool
    travels: bool
    place: str | None
    rev: int | None
    revision: str | None
    digest: str


class Asked(TypedDict):
    """Another record with the same question."""

    ref: str
    title: str
    state: str | None
    maker: str | None
    same: bool


class Other(TypedDict):
    """Another proposal of the same question."""

    proposal: str
    version: int
    act: str
    at: int
    goal: str
    target: TargetRef | None


class KeptEvidence(TypedDict):
    ref: str
    side: str
    travels: bool
    place: str | None
    rev: int | None
    revision: str | None
    digest: str


class KeptTarget(TypedDict):
    plan: str
    step: str
    revision: str | None


class Outcome(TypedDict):
    leads_to: str
    text: str | None


class Says(TypedDict):
    question: str
    check: str | None
    outcomes: list[Outcome]
    stop: str | None
    text: str


class Proposal(TypedDict):
    """One version, and what of it does not hold now. `says` is null for a decline, and once what it was made of was removed. `there`: the
    step that it was approved for has the text as a note."""

    proposal: str
    version: int
    rev: int
    at: int
    act: str
    goal: str
    goal_rev: int
    case: str | None
    question: QuestionRef
    target: KeptTarget | None
    evidence: list[KeptEvidence]
    key: str | None
    says: Says | None
    broken: list[str]
    there: bool


def proposal_id(project: str, goal: str, question: QuestionRef, target: TargetRef | None) -> str:
    named = [project, goal, *question.values(), *((target["plan"], target["step"]) if target is not None else ())]
    return f"proposal-{hashlib.sha256(compact_json(named).encode('utf-8')).hexdigest()[:12]}"


def _digest(value: object) -> str:
    return f"sha256:{hashlib.sha256(compact_json(value).encode('utf-8')).hexdigest()}"


def one_line(text: str) -> str:
    """A text as a plan's note has it."""
    return " ".join(text.split())


# ── What a worker may see ─────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Seen:
    """Everything that some records rest on (`held`), and what of that a worker may see now (`items`, with the texts of it and its links)."""

    held: Mapping[str, Row]
    items: Mapping[str, Row]
    texts: frozenset[str]


def _resting_on(view: MapView, refs: Iterable[str]) -> dict[str, Row]:
    """The sources and records of the map among `refs`, and all that they cite, by way of others too."""
    held: dict[str, Row] = {}
    asked: set[str] = set()
    waiting = set(refs)
    while waiting:
        asked |= waiting
        for part in in_batches(sorted(waiting), wire.MAP_REPLY_MAX):
            held.update(cast("dict[str, Row]", view.items(part)))
        waiting = {ref for item in held.values() for ref in near._cites(item)} - asked
    return held


def see(call: MapCall, view: MapView, refs: Iterable[str]) -> Seen:
    held = _resting_on(view, refs)
    kept = near.load_near(
        call, include=lambda item: item["id"] in held or held.keys() >= {item.get("from_id"), item.get("to_id")}
    )
    links = (edge for edge in kept.edges.values() if edge["standing"] != "suggested")
    return Seen(held, kept.items, frozenset(text for item in (*kept.items.values(), *links) for text in _texts(item)))


def _place(ref: str, seen: Seen) -> str | None:
    """Where a person finds it without the map, or None: it is only on the map, as a turn or a decision is."""
    item = seen.items[ref]
    link = (item.get("proof") or {}).get("pr")
    if link is not None:
        return cast(str, link)
    locators = [item["locator"]] if "locator" in item else [seen.items[each].get("locator", {}) for each in near._cites(item)]
    ways = {
        "report": "report of step {step}, run {run}",
        "merge": "step {step}, run {run}",
        "step": "step {step}, run {run}",
        "file": "{path}",
        "run": "run {run}",
    }
    for kind, words in ways.items():
        for locator in locators:
            if locator.get("kind") == kind:
                return words.format(**locator)
    return None


class Words:
    """The checks of a text that is to go to any worker of the project."""

    def __init__(self, call: MapCall) -> None:
        self.call = call

    @cached_property
    def _known(self) -> list[Known]:
        tried, store = self.call.rack.tried, self.call.rack.store
        keys = store.keys_of(self.call.project.id) if tried is not None else []
        return [lesson for key in keys for lesson in tried.lessons.ever_known(key)] if tried is not None else []

    def blocked(self, text: str) -> str | None:
        if cleaned(text) != text.strip():
            return "secret"
        if _TRACKING.search(text):
            return "tracking"
        return "lesson" if repeats_any(lambda: self._known, text) else None


# ── What a proposal rests on ──────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AskedBy:
    """Who wrote a record first, and every session behind it: of each version of it, and of where it was found."""

    maker: str | None
    sessions: frozenset[str]
    own: bool


def _own_texts(view: MapView, record: Row) -> set[str]:
    """What of a record the operator wrote. An idea that a session drafted stays the session's words, accepted or not."""
    if record.get("actor") != _OPERATOR:
        return set()
    if record["kind"] == "decision":
        return {text for text in (record["answer"], record["reason"]) if text is not None}
    return set(_texts(record)) if record["kind"] == "idea" and asked_by(view, record).own else set()


def asked_by(view: MapView, record: Row) -> AskedBy:
    origin = record.get("origin")
    found = [record, *view.items([origin] if origin is not None else []).values()]
    before: int | None = None
    while True:
        page, before = view.history(record["id"], limit=wire.MAP_PAGE_MAX, before=before)
        found += page
        if before is None:
            break
    actors = [each["actor"] for each in cast("list[Row]", found) if "actor" in each]
    turns = [
        each["locator"]["conversation"] for each in cast("list[Row]", found) if each.get("locator", {}).get("kind") == "turn"
    ]
    first = actors[-1] if actors else None
    return AskedBy(
        _maker(first),
        frozenset([*filter(None, map(_lineage, actors)), *turns]),
        first is not None and first["kind"] == "operator",
    )


@dataclass(frozen=True)
class Basis:
    """A question of a goal with everything that it rests on, as it is now. `private`: texts of it that no worker may see."""

    goal: Goal
    case: ProposalCase
    said: Row
    evidence: list[Evidence]
    parts: Mapping[str, Part]
    private: frozenset[str]
    public: frozenset[str]
    target: Target | None
    askers: frozenset[str]

    @property
    def supported(self) -> bool:
        return any(each["side"] != "asks" and each["title"] is not None for each in self.evidence)

    def key(self, text: str) -> str:
        proof = [[each["ref"], each["side"], each["digest"], each["travels"]] for each in self.evidence]
        revision = self.target["revision"] if self.target is not None else None
        return _digest([self.goal["id"], self.goal["rev"], self.case["id"], _asks(self.said), proof, revision, text])

    def draft(self) -> str | None:
        """The lines that would travel, or None: a worker may not read the question itself."""
        parts = {name: one_line(part["text"]) for name, part in self.parts.items() if part["text"] and part["blocked"] is None}
        if "question" not in parts:
            return None
        said = {"question": "Question", "check": _CHECK_WORDS[self.said["check"]["kind"]], "stop": "Stop when"}
        places = dict.fromkeys(each["place"] for each in self.evidence if each["place"] is not None)
        lines = [f"{words}: {parts[name]}" for name, words in said.items() if name in parts]
        return "\n".join([*lines, *([f"Sources: {'; '.join(cast('Iterable[str]', places))}"] if places else [])])


def _asks(said: Row) -> list[Any]:
    """What of a question a proposal is made of. Where it ranks and who else asks it is not."""
    return [said["id"], said["kind"], said["at_stake"], said["question"], said["check"], said["outcomes"], said["stop"]]


def _readings(against: Against, goal: Goal, case: str) -> tuple[ProposalCase, list[coverage.Found]]:
    row, found = next((row, found) for each, row, found in against.cases_of(goal) if each["id"] == case)
    told = [each for each in found if each.reading is not None and each.reading["verdict"] in ("supports", "contradicts")]
    told.sort(key=lambda each: cast(coverage.Reading, each.reading)["verdict"] != "contradicts")
    return {name: row[name] for name in ProposalCase.__annotations__}, told  # type: ignore[literal-required, return-value]


def _refs(against: Against, goal: Goal, case: str, said: Row) -> list[str]:
    return [*(each.item.ref for each in _readings(against, goal, case)[1]), *rests_on(said)]


def basis_of(
    against: Against, goal: Goal, case: str, said: Row, target: Target | None, seen: Seen, words: Words, notice: Row | None
) -> Basis:
    """`notice` is that of a closed branch: it has the words of findings and reviews, which no worker may see."""
    row, readings = _readings(against, goal, case)
    held = seen.held.get(said["id"])
    askers = asked_by(against.view, held).sessions if held is not None else frozenset()
    read = {each.item.ref for each in readings}
    evidence = [_read(each, askers, seen, against.view) for each in readings]
    evidence += [_asking(ref, askers, seen, against.view) for ref in rests_on(said) if ref not in read and ref in seen.held]
    away = {ref: item for ref, item in seen.held.items() if ref not in seen.items}
    # Whose words they are is asked of each record by itself: an idea that the operator wrote may repeat those of a finding.
    own = {ref: _own_texts(against.view, item) for ref, item in away.items()}
    hidden = {text for ref, item in away.items() for text in _texts(item) if text not in own[ref]}
    for each in evidence:
        if not each["travels"]:
            hidden.update({each["title"] or "", each["said"] or ""} - own.get(each["ref"], set()))
    hidden.update(each.item.limits or "" for each in readings if each.item.ref not in seen.items)
    facts = notice["facts"] if notice is not None else []
    hidden.update(fact[name] or "" for fact in facts if fact["ref"] not in seen.items for name in ("title", "said", "conditions"))
    fields = {text for name in ("question", "at_stake", "why_now", "check", "outcomes", "stop") for text in _texts(said[name])}
    hidden |= fields.difference(*own.values())
    hidden -= seen.texts | {""}
    told = {"question": said["question"], "check": said["check"]["text"], "stop": said["stop"]}
    parts: dict[str, Part] = {}
    for name, text in told.items():
        blocked = None if text is None else "access" if text not in seen.texts else words.blocked(text)
        parts[name] = {"text": text, "blocked": blocked}
    return Basis(goal, row, said, evidence, parts, frozenset(hidden), seen.texts, target, askers)


def _read(found: coverage.Found, askers: frozenset[str], seen: Seen, view: MapView) -> Evidence:
    """A reading of the operator, with the record as it is."""
    item, reading = found.item, cast(coverage.Reading, found.reading)
    held = seen.held.get(item.ref)
    says = coverage._says(cast(wire.Record, held)) if held is not None else item.seen
    return {
        **_named(item.ref, held, seen, view),
        "side": "against" if reading["verdict"] == "contradicts" else "for",
        "title": item.title,
        "said": item.said or item.limits,
        "reason": reading["reason"],
        "stale": reading["stale"],
        "maker": _maker(item.actor),
        "same": _lineage(item.actor) in askers,
        "digest": _digest([says, reading["rev"], reading["stale"]]),
    }


def _asking(ref: str, askers: frozenset[str], seen: Seen, view: MapView) -> Evidence:
    """The record that asks, or something that the question rests on and nobody read against the case."""
    held = seen.held[ref]
    by = asked_by(view, held) if "actor" in held else None
    if "locator" in held:
        says: object = [held["locator"], held["revision"]]
    elif held["kind"] == "result":
        says = coverage._says(cast(wire.Record, held))
    else:
        says = {name: value for name, value in held.items() if name not in ("rev", "observed_at")}
    return {
        **_named(ref, held, seen, view),
        "side": "asks",
        "title": held["title"],
        "said": held.get("outcome") or held.get("answer") or held.get("detail"),
        "reason": None,
        "stale": [],
        "maker": by.maker if by is not None else None,
        "same": by is not None and not by.sessions.isdisjoint(askers),
        "digest": _digest(says),
    }


def _named(ref: str, held: Row | None, seen: Seen, view: MapView) -> Evidence:
    """What both have: which version it is, and how it travels."""
    revision = None
    if held is not None:
        proof = held.get("proof") or {}
        revision = held.get("revision") or proof.get("commit") or proof.get("digest") or (held.get("scope") or {}).get("revision")
    travels = ref in seen.items
    return cast(
        Evidence,
        {
            "ref": ref,
            "travels": travels,
            "place": _place(ref, seen) if travels else None,
            "rev": None if held is None else held.get("rev") or view.version(ref),
            "revision": revision,
        },
    )


def _lineage(actor: Mapping[str, str] | None) -> str | None:
    return actor.get("lineage") if actor is not None else None


def _maker(actor: Mapping[str, str] | None) -> str | None:
    return None if actor is None or actor["kind"] == "unknown" else actor.get("name", actor["kind"])


def independent(against: Against, basis: Basis) -> int:
    """How many other sessions' work speaks to the case (module note)."""
    readings = _readings(against, basis.goal, basis.case["id"])[1]
    fresh = [each.item for each in readings if each.item.title is not None and not cast(coverage.Reading, each.reading)["stale"]]
    return len({_lineage(item.actor) for item in fresh} - basis.askers - {None})


# ── The target ────────────────────────────────────────────────────────────────────────────────────────────────────


def _open_steps(call: MapCall, goal: Goal) -> Iterable[tuple[str, Row, Row]]:
    """Each step still to run of a plan that the goal links, whole or by that step: the plan's key, the plan and the step."""
    wanted: dict[str, set[str | None]] = {}
    for link in goal["plans"]:
        wanted.setdefault(link["plan"], set()).add(link["step"])
    for key, steps in wanted.items():
        call.check_on()
        held = call.rack.plans.get(key)
        home = call.rack.store.project_at(held["directory"]) if held is not None and held.get("completed_at") is None else None
        if held is None or home is None or home.id != call.project.id:
            continue
        for step in held["plan"]["steps"]:
            if step.get("state") not in SETTLED and (None in steps or step["id"] in steps):
                yield key, held["plan"], step


def targets_of(call: MapCall, goal: Goal) -> list[TargetOption]:
    found = [option_of(call, *each) for each in _open_steps(call, goal)]
    return found[:MAP_TARGETS_MAX]


def option_of(call: MapCall, key: str, plan: Row, step: Row) -> TargetOption:
    source = wire.source_id(call.project.id, {"kind": "plan_step", "plan": key, "step": step["id"]})
    title = call.rack.store.cover_of(call.project.id).text(shown_line(step.get("title"), step["id"]), (source,))
    return {"plan": key, "step": step["id"], "plan_title": shown_line(plan.get("title"), key), "title": title}


def step_revision(key: str, step: Row) -> str:
    """Of all that a step says, as `plan_doc.canonical` has it: the mirror and the file come to the same one."""
    return _digest([key, step])


def kept_step(call: MapCall, kept: Proposal) -> tuple[str, Row, Row] | None:
    """The plan's key, the plan and the step that a text was approved for, in any state, as the rack has them."""
    target = kept["target"]
    held = call.rack.plans.get(target["plan"]) if target is not None else None
    steps = held["plan"]["steps"] if held is not None else []
    found = next((step for step in steps if target is not None and step["id"] == target["step"]), None)
    return (target["plan"], held["plan"], found) if target is not None and held is not None and found is not None else None


def target_of(call: MapCall, goal: Goal, named: TargetRef | None) -> Target | None:
    if named is None:
        return None
    for key, plan, step in _open_steps(call, goal):
        if (key, step["id"]) == (named["plan"], named["step"]):
            return {
                **option_of(call, key, plan, step),
                "state": step["state"],
                "notes": step.get("notes") or None,
                "revision": step_revision(key, step),
            }
    raise MapRefused("unknown_ref", NO_TARGET)


def room_of(target: Target | None) -> int:
    """Characters that a note may still have there. A brief for a plan that is not there yet has as many as an empty step."""
    notes = target["notes"] if target is not None else None
    return max(0, MAX_NOTES - len(notes) - 1) if notes else MAX_NOTES


# ── A preview ─────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Previewed:
    """One question of a goal as it stands now, with a text for it. `blocked`: why that cannot be approved. `key` null: nothing can."""

    look: question_routes.Look
    basis: Basis
    seen: Seen
    id: str
    draft: str | None
    text: str | None
    blocked: str | None
    key: str | None


def preview(call: MapCall, asked: Mapping[str, Any]) -> Previewed:
    """What `asked` names, worked out on what was just read. `asked["text"]` is the operator's, and without it the draft is looked at."""
    name = asked["question"]
    look = question_routes.look(call, asked["goal"], may=list if name["kind"] == "revisit" else None)
    goal, against = cast(Goal, look.goal), cast(Against, look.evidence)
    if goal["state"] != "active":
        raise MapRefused("bad_transition", "only an active goal has a next check")
    checks = look.found.comparison["checks"] if look.found.comparison is not None else []
    place = next((n for n, said in enumerate(look.found.shown) if _name(said) == tuple(name.values())), None)
    case = next((check["case"] for check in checks if place is not None and check["question"] == place), None)
    if place is None or case is None:
        raise MapRefused("unknown_ref", NOT_ASKED)
    said = look.found.shown[place]
    target, words = target_of(call, goal, asked["target"]), Words(call)
    seen = see(call, look.view, _refs(against, goal, case, said))
    notice = next((each.notice for each in look.may if each.ref == said["id"]), None)
    basis = basis_of(against, goal, case, said, target, seen, words, cast("Row | None", notice))
    draft = basis.draft()
    text = asked["text"].strip() if asked.get("text") is not None else draft
    blocked = _text_blocked(text, basis, words) if text is not None else None
    key = basis.key(text) if text is not None and blocked is None and basis.supported else None
    return Previewed(
        look, basis, seen, proposal_id(call.project.id, goal["id"], name, asked["target"]), draft, text, blocked, key
    )


def _name(said: Row) -> tuple[str, str, str | None]:
    return said["id"], said["kind"], said["at_stake"]["ref"]


def _text_blocked(text: str, basis: Basis, words: Words) -> str | None:
    why = words.blocked(text)
    if why is not None:
        return why
    if copies_words(text, basis.private, basis.public):
        return "private"
    line, notes = one_line(text), basis.target["notes"] if basis.target is not None else None
    if line in note_lines(notes):
        return "there"
    return "long" if len(line) > room_of(basis.target) or len(text) > MAP_PROPOSAL_TEXT_MAX else None


def also_asked(made: Previewed) -> list[Asked]:
    """The other records with the same question, drafts of sessions too."""
    found: list[Asked] = []
    for ref in made.basis.said["also"]:
        row = made.look.found.items[ref]
        by = asked_by(made.look.view, row)
        same = not by.sessions.isdisjoint(made.basis.askers)
        found.append({"ref": ref, "title": row["title"], "state": row.get("state"), "maker": by.maker, "same": same})
    return found


# ── What is kept ──────────────────────────────────────────────────────────────────────────────────────────────────


def proposals_of(changes: Iterable[Own]) -> list[Proposal]:
    """The last version of each proposal, the newest first. What of one holds was not asked yet."""
    held: dict[str, Own] = {}
    for change in changes:
        held[change.said["proposal"]] = change
    return [_proposal(change) for change in sorted(held.values(), key=lambda each: -each.rev)]


def _proposal(change: Own) -> Proposal:
    said = {name: value for name, value in change.said.items() if name != "cites"}
    return cast(Proposal, {**said, "rev": change.rev, "at": change.at, "broken": [], "there": False})


def others_of(kept: Iterable[Proposal], made: Previewed) -> list[Other]:
    """Proposals of the same question under another goal or target, or of another record that asks it."""
    same = {made.basis.said["id"], *made.basis.said["also"]}
    names = ("proposal", "version", "act", "at", "goal")
    return [
        cast(Other, {**{name: each[name] for name in names}, "target": _target_ref(each["target"])})  # type: ignore[literal-required]
        for each in kept
        if each["proposal"] != made.id and each["question"]["id"] in same
    ][: wire.MAP_PAGE_MAX]


def _target_ref(target: KeptTarget | None) -> TargetRef | None:
    return {"plan": target["plan"], "step": target["step"]} if target is not None else None


@dataclass(frozen=True)
class Changed:
    proposal: Proposal
    rev: int
    replayed: bool


def approve_text(call: MapCall, asked: Mapping[str, Any]) -> Changed:
    """Keep the text that was reviewed (module note). Everything is looked at again first, and a write that came between is a reason to
    look once more. The same press is answered with what it made, and with whether that still holds."""
    store, project = call.rack.store, call.project.id
    for _ in range(_TRIES):
        again = store.pressed_own(project, KIND, press=asked["press"], asked=asked)
        if again is not None:
            return _replayed(call, again, asked)
        now = preview(call, asked)
        if not now.basis.supported:
            raise MapRefused("bad_transition", UNSUPPORTED)
        if now.blocked is not None:
            raise MapRefused("invalid", REFUSED_TEXT[now.blocked])
        before = store.read_as_of(project).own(KIND)
        if now.key != asked["key"]:
            raise _stale(before, now.id)
        said = _approval(now, store.cover_of(project))

        def change(held: list[Own], said: dict[str, Any] = said) -> Mapping[str, Any] | None:
            last = _last(held, said["proposal"])
            if last is not None and last["act"] == "approve" and last["key"] == said["key"] and last["says"] is not None:
                return None
            return _next(held, said)

        call.check_on()
        try:
            kept, replayed = store.change_own(project, KIND, change, press=asked["press"], asked=asked, if_rev=now.look.view.rev)
        except MapMoved:
            continue
        return Changed(cast(Proposal, _last(kept, now.id)), kept[-1].rev, replayed)
    raise _stale(store.read_as_of(project).own(KIND), proposal_id(project, asked["goal"], asked["question"], asked["target"]))


def _approval(now: Previewed, cover: Cover) -> dict[str, Any]:
    basis, said = now.basis, now.basis.said
    target = basis.target
    says = {"question": said["question"], "check": said["check"]["text"], "outcomes": said["outcomes"], "stop": said["stop"]}
    return {
        "proposal": now.id,
        "act": "approve",
        "goal": basis.goal["id"],
        "goal_rev": basis.goal["rev"],
        "case": basis.case["id"],
        "question": dict(zip(("id", "kind", "ref"), _name(said), strict=True)),
        "target": {name: target[name] for name in KeptTarget.__annotations__} if target is not None else None,  # type: ignore[literal-required]
        "evidence": [{name: each[name] for name in KeptEvidence.__annotations__} for each in basis.evidence],  # type: ignore[literal-required]
        "key": now.key,
        "cites": sorted(now.seen.held),
        "says": {
            **cover.item(says, (now.id,)),
            "text": now.text,
        },  # the map made `says` of what is read, the operator has the text
    }


def decline_text(call: MapCall, asked: Mapping[str, Any]) -> Changed:
    """Keep that the operator does not want this handed on, or take an approval back. The idea, the goal and the question stay as they are."""
    store, project = call.rack.store, call.project.id
    again = store.pressed_own(project, KIND, press=asked["press"], asked=asked)
    if again is not None:
        return _replayed(call, again, asked)
    question, target = asked["question"], asked["target"]
    view = store.read_as_of(project)
    goal = coverage.roadmap_of(view.own("goals")).goals.get(asked["goal"])
    if goal is None or question["id"] not in view.items([question["id"]]):
        raise MapRefused("unknown_ref", "this project has no such goal or question")
    named = proposal_id(project, goal["id"], question, target)
    said = {
        "proposal": named,
        "act": "decline",
        "goal": goal["id"],
        "goal_rev": goal["rev"],
        "case": None,
        "question": question,
        "target": {**target, "revision": None} if target is not None else None,
        "evidence": [],
        "key": None,
        "cites": [],
        "says": None,
    }

    def change(held: list[Own]) -> Mapping[str, Any] | None:
        last = _last(held, named)
        if (last["version"] if last is not None else 0) != asked["if_version"]:
            raise _stale(held, named)
        return None if last is not None and last["act"] == "decline" else _next(held, said)

    call.check_on()
    kept, replayed = store.change_own(project, KIND, change, press=asked["press"], asked=asked)
    return Changed(cast(Proposal, _last(kept, named)), kept[-1].rev, replayed)


def _last(held: Sequence[Own], proposal: str) -> Proposal | None:
    return next((_proposal(each) for each in reversed(held) if each.said["proposal"] == proposal), None)


def _next(held: list[Own], said: dict[str, Any]) -> Mapping[str, Any]:
    if len(held) >= MAP_PROPOSAL_CHANGES_MAX:
        raise MapRefused("full", "this project has all the approvals and declines that it may have")
    last = _last(held, said["proposal"])
    return {**said, "version": last["version"] + 1 if last is not None else 1}


def _stale(held: Sequence[Own], proposal: str) -> MapRefused:
    last = _last(held, proposal)
    now = {"kind": KIND, "proposal": proposal, "version": last["version"] if last is not None else 0}
    return MapRefused("stale_rev", "something that this rests on changed since it was reviewed: read it again", now)


def _replayed(call: MapCall, upto: list[Own], asked: Mapping[str, Any]) -> Changed:
    """What a press made, or found there already, with what of it does not hold since."""
    made = cast(Proposal, _last(upto, proposal_id(call.project.id, asked["goal"], asked["question"], asked["target"])))
    (checked,) = recheck(call, [made])
    return Changed(checked, upto[-1].rev, True)


# ── Whether it holds ──────────────────────────────────────────────────────────────────────────────────────────────


def recheck(call: MapCall, kept: Sequence[Proposal]) -> list[Proposal]:
    return [each for each, _basis in rechecked(call, kept)]


def rechecked(call: MapCall, kept: Sequence[Proposal]) -> list[tuple[Proposal, Basis | None]]:
    """Each version with what does not hold of it now, and what it rests on now if that can still be asked. The runs behind the approved ones
    are read again first. A decline promises nothing."""
    approved = [each for each in kept if each["act"] == "approve"]
    if not approved:
        return [(each, None) for each in kept]
    _read_runs(call, [proof["ref"] for each in approved for proof in each["evidence"]])
    now = _Now(call)
    words = Words(call)
    standing = [now.question(each) for each in approved]
    refs = {
        ref
        for each, (goal, said) in zip(approved, standing, strict=True)
        if goal is not None and said is not None
        for ref in _refs(now.against, goal, cast(str, each["case"]), said)
    }
    seen = see(call, now.view, refs)
    newest = {each.said["proposal"]: each.said["version"] for each in now.view.own(KIND)}
    found = {
        each["rev"]: now.broken(each, goal, said, seen, words, newest[each["proposal"]])
        for each, (goal, said) in zip(approved, standing, strict=True)
    }
    call.check_on()
    checked: list[tuple[Proposal, Basis | None]] = []
    for each in kept:
        broken, basis = found.get(each["rev"], ([], None))
        checked.append(({**each, "broken": broken, "there": _there(call, each)}, basis))
    return checked


def _there(call: MapCall, kept: Proposal) -> bool:
    """Whether the plan step has the text as a note. A text that was erased from the map is still in the plan, and is the same one."""
    found = kept_step(call, kept) if kept["says"] is not None else None
    if found is None or kept["says"] is None:
        return False
    cover = call.rack.store.cover_of(call.project.id)
    text = one_line(kept["says"]["text"])
    return any(cover.text(line, (kept["proposal"],)) == text for line in note_lines(found[2].get("notes")))


def _read_runs(call: MapCall, refs: Collection[str]) -> None:
    view = call.rack.store.read_as_of(call.project.id)
    named = {row["locator"].get("run") for row in _resting_on(view, refs).values() if "locator" in row}
    for run in call.rack.index.runs_of(call.project.id):
        if run.id in named:
            call.check_on()
            question_routes.read_again(call, run)


class _Now:
    """A project as it is, for proposals that were approved before. Where a question ranks now is no reason for or against one."""

    def __init__(self, call: MapCall) -> None:
        self.call = call
        self.against = Against(coverage.board_of(call))
        self.view = self.against.view
        self.of_runs = call.rack.index.sources_of(call.project.id)

    @cached_property
    def _asked(self) -> Mapping[Any, Row]:
        return next_questions(self.view, self.of_runs, None).standing

    @cached_property
    def _closed(self) -> Candidates:
        return revisit_candidates(self.call, self.against)

    @cached_property
    def _reopened(self) -> Mapping[Any, Row]:
        invited = question_routes.invited(self._closed, self._closed.standing)
        return next_questions(self.view, self.of_runs, None, invited).standing

    def _notice(self, kept: Proposal) -> Row | None:
        closed = self._closed.standing if kept["question"]["kind"] == "revisit" else []
        return cast("Row | None", next((each.notice for each in closed if each.ref == kept["question"]["id"]), None))

    def question(self, kept: Proposal) -> tuple[Goal | None, Row | None]:
        """The goal when it is as it was approved, and the question when it still stands."""
        goal = self.against.board.roadmap.goals.get(kept["goal"])
        if goal is None or goal["rev"] != kept["goal_rev"] or goal["state"] != "active":
            goal = None
        standing = self._reopened if kept["question"]["kind"] == "revisit" else self._asked
        return goal, standing.get(tuple(kept["question"].values()))

    def broken(
        self, kept: Proposal, goal: Goal | None, said: Row | None, seen: Seen, words: Words, newest: int
    ) -> tuple[list[str], Basis | None]:
        says, target, basis = kept["says"], None, None
        found: set[str] = set()
        if kept["version"] != newest:
            found.add("superseded")
        if goal is None:
            found.add("goal")
        if says is None:
            found.add("purged")
        elif words.blocked(says["text"]) is not None:
            found.add("lesson")
        if goal is not None and kept["target"] is not None:
            try:
                target = target_of(self.call, goal, _target_ref(kept["target"]))
            except MapRefused as refused:
                if refused.code != "unknown_ref":
                    raise
            if target is None or target["revision"] != kept["target"]["revision"]:
                found.add("target")
        if said is None:
            found.add("question")
        elif goal is not None:
            basis = basis_of(self.against, goal, cast(str, kept["case"]), said, target, seen, words, self._notice(kept))
            found.update(self._moved(kept, basis))
        return [why for why in MAP_PROPOSAL_BROKEN if why in found], basis

    @staticmethod
    def _moved(kept: Proposal, basis: Basis) -> Iterable[str]:
        says = kept["says"]
        if says is not None:
            asked = [says["question"], says["check"], says["outcomes"], says["stop"]]
            if asked != [basis.said["question"], basis.said["check"]["text"], basis.said["outcomes"], basis.said["stop"]]:
                yield "question"
            if copies_words(says["text"], basis.private, basis.public):
                yield "access"
        if [(each["ref"], each["side"], each["digest"]) for each in kept["evidence"]] != [
            (each["ref"], each["side"], each["digest"]) for each in basis.evidence
        ]:
            yield "evidence"
        travel = {each["ref"] for each in basis.evidence if each["travels"]}
        if any(each["travels"] and each["ref"] not in travel for each in kept["evidence"]):
            yield "access"
