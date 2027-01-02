"""Which question is worth answering next: one whose answer could change what the operator does, and at most two others.

EVERY WORD IS SOMEBODY'S. Nothing here writes a question, guesses one or calls a model. Six things that the map holds ask one (`kind`):

- `contrary`: a known link says that a result contradicts something that still holds, and the result says where it was seen;
- `criterion`: what a card was held to is not what it was (`digest.py` `worth_of`);
- `next_decision`: a card names the decision that a further check would change (the same);
- `missing_check`: the operator decided something, and nothing that it rests on can be looked at any more;
- `idea`: an idea that the operator keeps open, with the check that would answer it;
- `revisit`: a closed branch that an active goal names and that something contrary came against since. Only a caller that gives `invited`
  has it. Which branch, and why now: owned by `revisit.py`, see the note there.

WHAT IS LEFT OUT IS COUNTED, by why (`MAP_LEFT_OUT`), so that an empty list can be told from a project where nothing was ready. A reminder
that names no decision is `routine`. What is `answered` says by what. A parked idea stays parked, and only a contrary result that came
after that asks about it again. A draft of a session is no question until the operator takes it for one. One whose evidence cannot be
opened is `unavailable`: nobody could check why it was asked. An answer never settles an idea here; it only ends the recommendation.

ONE QUESTION, ONCE. Two that share the decision at stake, by its record or its words, or the step that both were asked from, are one, and
so is a card that asks an open idea in the same words: whichever ranks first stands, and the others are in `also`. Two cards that only
ask in the same words are not: a "Merge it?" can be about anything. How many ask it moves nothing. So each alternative is about another
decision. Of those about one decision a `revisit` stands first, because it says why the decision was made, and a contrary result that its
notice has, or that was dismissed with one, asks nothing beside it.

THE ORDER IS THREE FACTS, and each is shown: how near it is to what the operator opened last, what would turn out otherwise, and what the
check costs as far as anybody said. Then the newest. `ahead_of` says which of them put one before the next. A caller with no focus gives
none, and then nothing in the answer says that there is one.

WHAT CAME AFTER IS SAID, NEVER JUDGED. A question can stand first because it is near, and a later result of the same work may have
overturned it. So each one that is shown names the results of its own session or step that came after it and that it does not rest on
(`newer`), and how many there are. That is who made them and the order in which the map took them. Nothing is read out of their words, so
one about something else is named too. It moves no question, closes none and contradicts none: the reader is told, and decides. Only what
somebody says anew is later. That a card was settled since, which opening it does, is not. The worker's map has none of this.

Of more than MAP_NEWER_MAX the first ones after the question are named, and always the newest. Who asks something tends to go on with it
before turning to other work, so what answers it is more likely among the first, and the newest alone can be about anything. The newest
says where that work is now. This choice is by order and never by words, so past the bound it can miss: the count says that there are more.
What a page shows of them before a press is its own, and no reason to name fewer: one that it was not told of cannot be opened there.

THAT AN APPROVED CHECK CAME BACK is another thing: a link proves it, and it may be read by now (`came_back`). It is added to what is shown and
moves nothing either. Which results those are: owned by `followup.py` § `CheckedBack`, see the note there.

`visible_records` and `audience_projection` come before anything is counted or ranked: owned by `visibility.py`, see the note there.
This is a question of a project, never a control of a rack row: those are `tldrack/next_step.py`'s, and neither reads the other.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.project_map import coverage, digest, revisit, wire
from tldrack.project_map.access import visible_records
from tldrack.project_map.goals import Goal
from tldrack.project_map.return_point import OF_A_RUN
from tldrack.project_map.store import MapView
from tldrack.project_map.visibility import PROJECT, audience_projection, traced

MAP_QUESTIONS_MAX = 3
MAP_GOAL_CHECKS = ("conflict", "stale", "deepen", "widen")
MAP_QUESTION_KINDS = ("contrary", "criterion", "next_decision", "missing_check", "idea", "revisit")
MAP_CHECK_KINDS = ("test", "repeat", "compare", "weakest", "proof")
MAP_LEADS_TO = ("change", "replace", "reopen", "settle", "decline", "keep")
MAP_NEWER_BY = ("session", "step")
MAP_NEWER_MAX = 20
#: Results of an approved check that one question names, the newest, and readings of one result.
MAP_CAME_BACK_MAX = 20
MAP_CASE_READS_MAX = 20
MAP_LEFT_OUT = ("routine", "no_check", "no_scope", "answered", "parked", "proposed", "unavailable")
#: The facts that order questions, and the values of each, the one that comes first first.
MAP_QUESTION_ORDER: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "near": ("same", "linked", "elsewhere", "unknown"),
        "consequence": ("decided", "named", "undecided"),
        "cost": ("read", "stated", "unknown"),
    }
)

Row = dict[str, Any]


@dataclass(frozen=True)
class Focus:
    """What the operator opened last, and all that a selection of it shows."""

    ref: str
    around: Collection[str]


@dataclass(frozen=True)
class Question:
    """`said` is the question as the wire has it, without `order` and `also`. `keys`: what makes another one the same."""

    said: Row
    order: Mapping[str, str]
    keys: frozenset[tuple[str, str]]

    @property
    def name(self) -> tuple[str, str, str | None]:
        return self.said["id"], self.said["kind"], self.said["at_stake"]["ref"]

    @property
    def place(self) -> tuple[Any, ...]:
        ranks = tuple(values.index(self.order[fact]) for fact, values in MAP_QUESTION_ORDER.items())
        return *ranks, -self.said["why_now"]["since"], *(part or "" for part in self.name)


@dataclass(frozen=True)
class Invited:
    """The notices that may be asked about now, and each branch with a contrary record that needs no question of its own."""

    notices: Collection[Mapping[str, Any]] = ()
    told: Collection[tuple[str, str]] = ()


class Citation(TypedDict):
    case: str
    ref: str
    reading: coverage.Reading


class CaseRead(TypedDict):
    """What the operator made of one record against one case, and the goal that has that case now."""

    goal: str
    case: str
    reading: coverage.Reading


class CameResult(TypedDict):
    """`readings` empty: nobody read it yet."""

    ref: str
    readings: list[CaseRead]


class CameBack(TypedDict):
    """`count` is of all the results, and `results` are the newest."""

    count: int
    results: list[CameResult]


class GoalCheck(TypedDict):
    case: str
    kind: str
    basis: Citation | None
    against: Citation | None
    question: int | None


class Comparison(TypedDict):
    goal: str
    goal_rev: int
    as_of: int | None
    stop: bool
    checks: list[GoalCheck]


@dataclass
class Found:
    """`shown` are the questions as the wire has them, and `items` every source and record that this audience may see. `standing` and
    `answered` are of all questions, by `Question.name`, the first with each as the wire has it and the check that its group has. `gap`: not all that the project holds was looked at.
    `asked_as`: every name of each question that is shown, those of the others that ask the same too."""

    shown: list[Row]
    items: Mapping[str, Row]
    left_out: Mapping[str, int]
    standing: Mapping[tuple[str, str, str | None], Row]
    answered: Mapping[tuple[str, str, str | None], str]
    gap: bool
    comparison: Comparison | None = None
    asked_as: Sequence[Collection[tuple[str, str, str | None]]] = ()


@dataclass(frozen=True)
class Projected:
    """A worker's current evidence. All of it can answer a question, only those about `near` may be asked.
    No history is projected, so there is no comparison with earlier criteria (`digest.worth_of`)."""

    items: Mapping[str, Row]
    edges: Mapping[str, Row]
    near: Collection[str]


def next_questions(
    view: MapView | Projected,
    of_runs: Collection[str],
    focus: Focus | None,
    invited: Invited | None = None,
    *,
    goal: tuple[revisit.Against, Goal] | None = None,
) -> Found:
    """Rank what one view asks. `of_runs` is every source that the project's runs can have now (`RunIndex.sources_of`)."""
    held = _Held(view, of_runs, invited or Invited())
    asked = [
        replace(each, order={**each.order, "near": _near(each, focus)})
        for each in held.questions()
        if not isinstance(view, Projected) or each.said["id"] in view.near
    ]
    groups = sorted(((_as_one(group), group) for group in _one_each(sorted(asked, key=_place))), key=lambda pair: pair[0].place)
    standing = {each.name: _checked(each, group).said for _first, group in groups for each in group}
    comparison = None
    if goal is not None and isinstance(view, MapView):
        comparison, groups = _compare(*goal, groups, held.invited)
    top = [first for first, _group in groups[:MAP_QUESTIONS_MAX]]
    shown = []
    for place, (first, group) in enumerate(groups[:MAP_QUESTIONS_MAX]):
        others = [*(each.said["id"] for each in group), *held.drafts_of(group)]
        also = [ref for ref in dict.fromkeys(others) if ref != first.said["id"]]
        held.gap |= len(also) > wire.MAP_PAGE_MAX
        ahead_by = ahead_of(first, top[place + 1]) if place + 1 < len(top) else None
        order = {**first.order, "ahead_by": ahead_by}
        shown.append({**first.said, "also": also[: wire.MAP_PAGE_MAX], "order": order, **held.newer_than(first)})
    counts = {**{why: len(refs) for why, refs in held.left_out.items()}, "proposed": held.waiting_drafts(asked)}
    left_out = {why: counts[why] for why in MAP_LEFT_OUT if counts.get(why)}
    asked_as = [{each.name for each in group} for _first, group in groups[:MAP_QUESTIONS_MAX]]
    return Found(shown, held.items, left_out, standing, held.answered, held.gap, comparison, asked_as)


def _cite(case: str, found: list[coverage.Found], group: str) -> Citation | None:
    """One reading to inspect in the matrix. Prefer current support over stale, then the last reading first."""
    examples = [
        Citation(case=case, ref=item.item.ref, reading=item.reading)
        for item in found
        if item.group == group and item.reading is not None
    ]
    return min(examples, key=lambda item: bool(item["reading"]["stale"]), default=None)


Group = tuple[Question, list[Question]]


def _compare(evidence: revisit.Against, goal: Goal, groups: list[Group], invited: Invited) -> tuple[Comparison, list[Group]]:
    """A contradiction can overturn the choice. Next restore lost support, then test the same claim under another
    condition before widening to a different claim. Ties keep the operator's case order. No support to extend, no
    extension. Only a question that actually cites a reading of the target case supplies a related check. Choose
    it from the same ranked groups as the return screen, before the cut, once even when it bears on two cases.
    """
    result = Comparison(goal=goal["id"], goal_rev=goal["rev"], as_of=evidence.view.known_at, stop=False, checks=[])
    if goal["state"] != "active":
        return result, []
    scoped = [(row, found) for _, row, found in evidence.cases_of(goal) if row["state"] != "excluded"]
    proven = [(row, _cite(row["id"], found, "supports")) for row, found in scoped if row["state"] == "supported"]
    result["stop"] = bool(scoped) and len(proven) == len(scoped)
    ranked: list[tuple[GoalCheck, set[str]]] = []
    for row, found in scoped:
        if row["state"] in ("supported", "unavailable"):
            continue
        target = row["id"]
        basis = _cite(target, found, "supports")
        against = _cite(target, found, "contradicts")
        if against:
            kind = "conflict"
        elif basis:
            kind = "stale"
        elif proven:
            same = [cite for other, cite in proven if other["title"] == row["title"]]
            if same and not row["conditions"]:
                continue
            kind, basis = ("deepen", same[0]) if same else ("widen", proven[0][1])
        else:
            continue
        check = GoalCheck(case=target, kind=kind, basis=basis, against=against, question=None)
        refs = {item.item.ref for item in found if item.group in ("supports", "contradicts")}
        ranked.append((check, refs))
    chosen = sorted(ranked, key=lambda pair: MAP_GOAL_CHECKS.index(pair[0]["kind"]))[:MAP_QUESTIONS_MAX]
    # A finding or review is visible only in the notice, never among the ordinary project records.
    noticed = {notice["branch"]["id"]: {fact["ref"] for fact in notice["facts"]} for notice in invited.notices}
    selected: list[Group] = []
    for group in groups:
        said = group[0].said
        refs = noticed[said["id"]] if said["kind"] == "revisit" else set(rests_on(said))
        linked = [check for check, readings in chosen if check["question"] is None and readings & refs]
        if linked:
            for check in linked:
                check["question"] = len(selected)
            selected.append(group)
    result["checks"] = [check for check, _ in chosen]
    return result, selected


def named_by(said: Mapping[str, Any]) -> list[str]:
    """Every id that a question names."""
    return list(dict.fromkeys([*rests_on(said), *said["also"], *newer_of(said), *came_back_of(said)]))


def newer_of(said: Mapping[str, Any]) -> list[str]:
    """The results that a question names as newer than itself, in the order they came."""
    return [each["ref"] for each in said["newer"]["results"]] if "newer" in said else []


def came_back_of(said: Mapping[str, Any]) -> list[str]:
    """The results that came of the approved check of a question."""
    return [each["ref"] for each in said["came_back"]["results"]] if "came_back" in said else []


def rests_on(said: Mapping[str, Any]) -> list[str]:
    """What a question is made of. Another that asks the same (`also`) is not."""
    refs = (said["id"], said["at_stake"]["ref"], said["why_now"]["ref"], said["check"]["ref"], *said["evidence"])
    return list(dict.fromkeys(ref for ref in refs if ref is not None))


def ahead_of(first: Question, after: Question) -> str | None:
    """The first fact that puts a question before the one after it, or None when none does."""
    fact = next((fact for fact in MAP_QUESTION_ORDER if first.order[fact] != after.order[fact]), None)
    newer = first.said["why_now"]["since"] != after.said["why_now"]["since"]
    return fact or ("newest" if newer else None)


def _place(each: Question) -> tuple[Any, ...]:
    return each.place


def _near(each: Question, focus: Focus | None) -> str:
    if focus is None:
        return "unknown"
    named = {each.said["id"], each.said["at_stake"]["ref"], each.said["why_now"]["ref"], *each.said["evidence"]}
    if focus.ref in named:
        return "same"
    return "linked" if named.intersection(focus.around) else "elsewhere"


def _one_each(asked: Iterable[Question]) -> list[list[Question]]:
    """The same question once (module note), each group with the one that stands first."""
    groups: list[tuple[set[tuple[str, str]], list[Question]]] = []
    for each in asked:
        same = [group for group in groups if group[0] & each.keys]
        if not same:
            groups.append((set(each.keys), [each]))
            continue
        first = same[0]
        for other in same[1:]:  # this one joins what looked like two
            first[0].update(other[0])
            first[1].extend(other[1])
            groups.remove(other)
        first[0].update(each.keys)
        first[1].append(each)
    return [group for _keys, group in groups]


def _as_one(group: list[Question]) -> Question:
    """The one that stands first."""
    return _checked(next((each for each in group if each.said["kind"] == "revisit"), group[0]), group)


def _checked(first: Question, group: list[Question]) -> Question:
    """When nobody wrote down a check for a question, a test that somebody wrote for the same one is its check."""
    test = next((each.said["check"] for each in group if each.said["check"]["kind"] == "test"), None)
    if first.order["cost"] != "unknown" or test is None:
        return first
    return replace(first, said={**first.said, "check": test}, order={**first.order, "cost": "stated"})


def _all_words(asked: Iterable[Question]) -> set[tuple[str, str]]:
    """What is asked and what is at stake, in words."""
    return {_words(text) for each in asked for text in (each.said["question"], each.said["at_stake"]["text"])}


def _words(text: str) -> tuple[str, str]:
    return "words", digest._plain(text)


class _Held:
    """What a view holds that this audience may see, and what each part of it asks."""

    def __init__(self, view: MapView | Projected, of_runs: Collection[str], invited: Invited) -> None:
        self.view = view
        self.invited = invited
        self.gap = False
        self.left_out: dict[str, set[str]] = defaultdict(set)
        self.answered: dict[tuple[str, str, str | None], str] = {}
        self.items: dict[str, Row] = {}
        edges: dict[str, Row] = {}
        if isinstance(view, Projected):
            self.items.update(view.items)
            edges.update(view.edges)
        else:
            self._read(view, of_runs, edges)
        records = [item for item in self.items.values() if "locator" not in item]
        self.cards = [item for item in records if item["kind"] == "result" and item.get("card") is not None]
        self.ideas = [item for item in records if item["kind"] == "idea"]
        self.decided = [
            item
            for item in records
            if (item["kind"] == "decision" and item["state"] == "answered")
            or (item["kind"] == "idea" and item["state"] == "settled")
        ]
        self.known = sorted((edge for edge in edges.values() if edge["standing"] != "suggested"), key=lambda edge: -edge["rev"])
        self.replaced = {edge["to_id"]: edge["from_id"] for edge in self.known if edge["relation"] == "replaces"}
        self.settled = {edge["to_id"]: edge["from_id"] for edge in self.known if self._settles(edge)}
        self.said: dict[str, Row] = {}
        for item in sorted(records, key=lambda item: item["rev"]):
            if item.get("state") in ("answered", "dismissed", "settled", "declined", "parked"):
                self.said[digest._plain(item["title"])] = item
        #: The newest card of a conversation on a step that says that nothing is left to decide.
        self.last_words: dict[tuple[str | None, tuple[str, ...]], Row] = {}
        for card in sorted(self.cards, key=lambda card: card["rev"]):
            if card["card"]["next"] is None and self._steps(card):
                self.last_words[self._work(card)] = card
        self.contested: set[str] = set()

    def _read(self, view: MapView, of_runs: Collection[str], edges: dict[str, Row]) -> None:
        before: int | None = None
        absent: set[str] = set()
        records = 0
        while True:
            page = visible_records(view, None, limit=wire.MAP_PAGE_DEFAULT, before=before)
            self.items.update({item["id"]: cast(Row, item) for item in (*page.records, *page.sources)})
            edges.update({edge["id"]: cast(Row, edge) for edge in page.edges})
            absent.update(item["id"] for item in page.absent)
            self.gap |= page.cut
            records += len(page.records)
            before = page.next_before
            if before is None:
                break
            if records >= wire.MAP_SEARCH_LOOK_MAX:
                self.gap = True
                break
        self.items.update(cast("dict[str, Row]", digest._items(view, absent - self.items.keys())))
        held = [*self.items.values(), *edges.values()]
        here = [item for item in held if not _of_a_run(item) or item["id"] in of_runs]
        kept = audience_projection((traced(item, item.get("kind", "source")) for item in here), PROJECT)
        self.gap |= len(kept) != len(held)
        ids = {entry.id for entry in kept}
        for part in (self.items, edges):
            for ref in part.keys() - ids:
                del part[ref]

    def _settles(self, edge: Row) -> bool:
        return edge["relation"] == "settles" and wire.can_settle(cast(wire.Record, self.items[edge["from_id"]]))

    def questions(self) -> Iterator[Question]:
        yield from self._revisits()
        yield from self._contrary()
        yield from self._of_cards()
        yield from self._missing()
        yield from self._of_ideas()

    # ── What each kind asks ───────────────────────────────────────────────────────────────────────────────────────

    def _revisits(self) -> Iterator[Question]:
        for notice in self.invited.notices:
            branch = self.items.get(notice["branch"]["id"])
            if branch is None:
                continue
            self.contested.add(branch["id"])
            fact, check, order = notice["facts"][0], notice["check"], notice["order"]
            known = [each["ref"] for each in notice["facts"] if each["ref"] in self.items]
            yield self._question(
                "revisit",
                branch,
                question=branch["title"],
                at_stake=(branch["title"], branch["id"]),
                why_now=(fact["said"] or fact["title"], fact["ref"] if fact["ref"] in self.items else None, fact["at"]),
                check=(check["kind"], check["text"], check["ref"] if check["ref"] in self.items else branch["id"]),
                outcomes=((notice["turn"], fact["said"]), ("keep", branch.get("answer") or branch["reason"])),
                evidence=known,
                order={"consequence": self._weight(branch), "cost": order["cost"]},
            )

    def _contrary(self) -> Iterator[Question]:
        for edge in self.known:
            new, old = self.items[edge["from_id"]], self.items[edge["to_id"]]
            if edge["relation"] != "contradicts" or new["kind"] != "result" or old.get("state") in ("asked", "proposed"):
                continue
            if (old["id"], new["id"]) in self.invited.told:
                continue
            if not digest._in_force(cast(wire.Record, old)):
                continue
            by = self.replaced.get(old["id"]) or self.replaced.get(new["id"])
            if by is None and old.get("state") in ("answered", "settled", "parked") and old["rev"] > edge["rev"]:
                by = old["id"]  # the operator decided it anew with this result there
            if by is not None:
                self._ended((new["id"], "contrary", old["id"]), by)
            elif new["scope"] is None:
                self.left_out["no_scope"].add(new["id"])
            elif self._shut([*new["evidence"], *edge["evidence"]]):
                self.left_out["unavailable"].add(new["id"])
            else:
                self.contested.add(old["id"])
                turn = {"parked": "reopen", "open": "decline"}.get(old.get("state", ""), "replace")
                conditions = new["scope"]["conditions"]
                yield self._question(
                    "contrary",
                    new,
                    question=edge["reason"] or new["title"],
                    at_stake=(old["title"], old["id"]),
                    why_now=(new["title"], new["id"], edge["observed_at"]),
                    check=("repeat", conditions, new["id"]),
                    outcomes=((turn, new["outcome"]), ("keep", old.get("answer") or old.get("outcome") or old["reason"])),
                    evidence=edge["evidence"],
                    order={"consequence": self._weight(old), "cost": "stated" if conditions else "unknown"},
                )

    def _of_cards(self) -> Iterator[Question]:
        cards = digest.worth_of(self.view, [card["id"] for card in self.cards]) if isinstance(self.view, MapView) else ()
        worth = {each.card["id"]: each for each in cards}
        # What a card asked went with its words (store.py), so nobody can tell whether it asked anything.
        self.left_out["unavailable"].update(
            item["id"] for item in self.items.values() if item.get("kind") == "result" and "card" in item and item["card"] is None
        )
        for card in self.cards:
            after = card["card"]["next"]
            grounds = [each for each in worth[card["id"]].grounds if each.kind != "assumption"] if card["id"] in worth else []
            changed = [each for each in grounds if each.kind == "criterion" and each.ref in self.items]
            if after is None and not changed:
                continue
            if self._shut(card["evidence"]):
                self.left_out["unavailable"].add(card["id"])
                continue
            about = self._about(card)
            by = self.replaced.get(card["id"])
            for ground in changed:
                ref = cast(str, ground.ref)
                if by is not None:
                    self._ended((card["id"], "criterion", ref), by)
                    continue
                yield self._question(
                    "criterion",
                    card,
                    question=card["title"],
                    at_stake=(self.items[ref]["title"], ref),
                    why_now=(ground.text, ref, ground.since),
                    check=("compare", ground.text, ref),
                    outcomes=(("replace", None), ("keep", card["outcome"])),
                    order={"consequence": self._weight(self.items[ref]), "cost": "read"},
                )
            if after is None:
                continue
            by = by or self._answer(card, about)
            if by is not None and self.items[by].get("state") == "parked":
                self.left_out["parked"].add(card["id"])
            elif by is not None:
                self._ended((card["id"], "next_decision", None), by)
            elif after["changes"] is None:
                self.left_out["routine"].add(card["id"])
            else:
                yield self._question(
                    "next_decision",
                    card,
                    question=after["decision"],
                    at_stake=(after["changes"], None),
                    why_now=(card["outcome"], card["id"], _happened(card)),
                    check=("weakest", card["limits"], card["id"]),
                    outcomes=(("change", after["changes"]), ("keep", after["unless"])),
                    stop=after["unless"],
                    evidence=about,
                    order={"consequence": "named", "cost": "unknown"},
                    keys=[("ref", ref) for ref in (*about, *self._steps(card), *self._open_with(after["decision"]))],
                )

    def _missing(self) -> Iterator[Question]:
        for record in self.decided:
            starts = [edge["from_id"] for edge in self.known if edge["relation"] == "settles" and edge["to_id"] == record["id"]]
            proofs = [ref for ref in dict.fromkeys([*record["evidence"], *starts]) if self._is_proof(self.items[ref])]
            lost = [self.items[ref] for ref in proofs if self._is_lost(self.items[ref])]
            if not proofs or len(lost) < len(proofs) or record["rev"] > max(self._version(item) for item in lost):
                continue  # one that is there is enough, and so is the operator, who decided it again without them
            if record["id"] in self.replaced:
                self._ended((record["id"], "missing_check", record["id"]), self.replaced[record["id"]])
            elif any(item.get("coverage", {}).get("state") == "unavailable" for item in lost):
                self.left_out["unavailable"].add(record["id"])
            else:
                newest = max(lost, key=lambda item: item["observed_at"])
                yield self._question(
                    "missing_check",
                    record,
                    question=record["title"],
                    at_stake=(record["title"], record["id"]),
                    why_now=(newest["title"], newest["id"], newest["observed_at"]),
                    check=("proof", newest["title"], newest["id"]),
                    outcomes=(("reopen", None), ("keep", record.get("answer") or record["reason"])),
                    evidence=[item["id"] for item in lost],
                    order={"consequence": "decided", "cost": "unknown"},
                )

    def _of_ideas(self) -> Iterator[Question]:
        for idea in self.ideas:
            if idea["state"] == "parked" and idea["id"] not in self.contested:
                self.left_out["parked"].add(idea["id"])
            if idea["state"] in (
                "settled",
                "declined",
            ):  # of an open one that was shown before. They are no question, so none is counted
                self.answered[idea["id"], "idea", idea["id"]] = idea["id"]
            if idea["state"] != "open":
                continue
            by = self.replaced.get(idea["id"]) or self.settled.get(idea["id"]) or self._same_words(idea["title"])
            found_in = [ref for ref in (idea["origin"], *idea["evidence"]) if ref is not None]
            if by is not None and self.items[by].get("state") == "parked":
                self.left_out["parked"].add(idea["id"])
            elif by is not None:
                self._ended((idea["id"], "idea", idea["id"]), by)
            elif self._shut(found_in):
                self.left_out["unavailable"].add(idea["id"])
            elif idea["test"] is None:
                self.left_out["no_check"].add(idea["id"])
            else:
                yield self._question(
                    "idea",
                    idea,
                    question=idea["title"],
                    at_stake=(idea["title"], idea["id"]),
                    why_now=(idea["detail"], idea["origin"], idea["observed_at"]),
                    check=("test", idea["test"], idea["id"]),
                    outcomes=(("settle", None), ("decline", None)),
                    evidence=found_in,
                    order={"consequence": "undecided", "cost": "stated"},
                )

    def _question(
        self,
        kind: str,
        record: Row,
        *,
        question: str,
        at_stake: tuple[str, str | None],
        why_now: tuple[str | None, str | None, int],
        check: tuple[str, str | None, str],
        outcomes: tuple[tuple[str, str | None], tuple[str, str | None]],
        order: Mapping[str, str],
        stop: str | None = None,
        evidence: Iterable[str] = (),
        keys: Iterable[tuple[str, str]] = (),
    ) -> Question:
        text, ref = at_stake
        shown = [record["id"], *([ref] if ref is not None else []), *evidence, *record["evidence"]]
        said = {
            "id": record["id"],
            "kind": kind,
            "question": question,
            "at_stake": {"text": text, "ref": ref},
            "why_now": dict(zip(("text", "ref", "since"), why_now, strict=True)),
            "check": dict(zip(("kind", "text", "ref"), check, strict=True)),
            "outcomes": [{"leads_to": leads_to, "text": words} for leads_to, words in outcomes],
            "stop": stop,
            "evidence": list(dict.fromkeys(shown))[: wire.MAP_EVIDENCE_MAX],
        }
        same = {_words(text), *keys, *([("ref", ref)] if ref is not None else [])}
        return Question(said, order, frozenset(same))

    # ── What is known of a thing ──────────────────────────────────────────────────────────────────────────────────

    def _ended(self, name: tuple[str, str, str | None], by: str) -> None:
        self.answered[name] = by
        self.left_out["answered"].add(name[0])

    def _answer(self, card: Row, about: list[str]) -> str | None:
        """What answered the question of a card: the record it was kept as, one with the same words, or the last word of its own
        conversation on the same step, that nothing is left to decide."""
        for ref in about:
            by = self.settled.get(ref) or (
                ref if self.items[ref]["state"] not in ("asked", "open", "proposed", "withdrawn") else None
            )
            if by is not None:
                return by
        after = card["card"]["next"]
        by = self._same_words(after["decision"]) or self._same_words(after["changes"] or "")
        if by is not None:
            return by
        last = self.last_words.get(self._work(card))
        return last["id"] if last is not None and last["rev"] > card["rev"] else None

    def _same_words(self, text: str) -> str | None:
        """A record that the operator decided about, whose question has the same words. Never one that is only like it."""
        held = self.said.get(digest._plain(text))
        return held["id"] if held is not None else None

    def _open_with(self, text: str) -> list[str]:
        return [idea["id"] for idea in self.ideas if idea["state"] == "open" and _words(idea["title"]) == _words(text)]

    def _about(self, card: Row) -> list[str]:
        """The questions that a card was kept as, and the open ideas that it worked on."""
        raised = [edge["to_id"] for edge in self.known if edge["relation"] == "raises" and edge["from_id"] == card["id"]]
        ideas = [ref for ref in card["evidence"] if wire.node_kind(ref) == "idea" and self.items[ref]["state"] == "open"]
        return list(dict.fromkeys([*raised, *ideas]))

    def _steps(self, card: Row) -> list[str]:
        return [ref for ref in card["evidence"] if self.items[ref].get("locator", {}).get("kind") == "step"]

    def _work(self, card: Row) -> tuple[str | None, tuple[str, ...]]:
        places = (self.items[ref].get("locator", {}) for ref in card["evidence"])
        conversation = next((place["conversation"] for place in places if place.get("kind") == "turn"), None)
        return conversation, tuple(self._steps(card))

    def _shut(self, refs: Iterable[str]) -> bool:
        """Whether a source among these cannot be opened."""
        states = (self.items[ref].get("coverage", {}).get("state") for ref in refs)
        return any(state in ("missing", "unavailable") for state in states)

    @staticmethod
    def _is_proof(item: Row) -> bool:
        return item.get("kind") == "result" or item.get("locator", {}).get("kind") in ("report", "merge", "file")

    def _is_lost(self, item: Row) -> bool:
        """Whether a proof is not there to be looked at: a source that is gone, or a step's result that no longer has one. What a card
        claims was never more than that, so it lost nothing."""
        if "locator" in item:
            return self._shut([item["id"]])
        return item.get("card") is None and item["proof"]["kind"] == "claim"

    def _version(self, item: Row) -> int:
        return cast(int, item.get("rev") or (self.view.version(item["id"]) if isinstance(self.view, MapView) else 0))

    @staticmethod
    def _weight(item: Row) -> str:
        """What it would be to lose this: something the operator decided, something that was found, or an idea that is still open."""
        if item["kind"] == "idea" and item["state"] != "settled":
            return "undecided"
        return "decided" if item["kind"] in ("decision", "idea") else "named"

    # ── What came after ───────────────────────────────────────────────────────────────────────────────────────────

    def newer_than(self, question: Question) -> Row:
        """The field `newer` of a question that is shown, or nothing when no result came after it (module note)."""
        if not isinstance(self.view, MapView):
            return {}
        asks = self.items[question.said["id"]]
        known = {*rests_on(question.said), *asks["evidence"]}
        asked_at, session, steps = self._said_at(asks), _session(asks), self._steps_of(asks)
        found: list[tuple[int, str, str]] = []
        for item in self.items.values():
            # What was last said after the question has a later revision, so only these are worth a look at their history.
            if item.get("kind") != "result" or item["id"] in known or item["rev"] <= asked_at or self._taken_back(item):
                continue
            by = "session" if session is not None and _session(item) == session else "step"
            if by == "step" and not steps & self._steps_of(item):
                continue
            said_at = self._said_at(item)
            if said_at > asked_at:
                found.append((said_at, item["id"], by))
        if not found:
            return {}
        found.sort()
        named = found if len(found) <= MAP_NEWER_MAX else [*found[: MAP_NEWER_MAX - 1], found[-1]]
        return {"newer": {"count": len(found), "results": [{"ref": ref, "by": by} for _said_at, ref, by in named]}}

    def _said_at(self, item: Row) -> int:
        """The revision at which the map took a record as its maker last said it. A card that was settled since has a later one."""
        if item.get("card") is not None:
            item = cast(Row, digest._as_written(cast(MapView, self.view), cast(wire.Result, item)))
        return cast(int, item["rev"])

    def _steps_of(self, item: Row) -> set[str]:
        """The steps that a record is of, or that an idea was found in."""
        origin = item.get("origin")
        found_in = origin is not None and self.items[origin].get("locator", {}).get("kind") == "step"
        return {*self._steps(item), *([cast(str, origin)] if found_in else [])}

    def _taken_back(self, result: Row) -> bool:
        """Whether a result is not there to be read: the words of its card were removed, or something that it cites was."""
        purged = "card" in result and result["card"] is None
        return purged or digest._withdrawn(cast("Mapping[str, wire.SourceRef | wire.Record]", self.items), result["evidence"])

    # ── Drafts ────────────────────────────────────────────────────────────────────────────────────────────────────

    def drafts_of(self, group: list[Question]) -> list[str]:
        """What sessions proposed in the words of a question that is there without them."""
        keys = _all_words(group)
        return [idea["id"] for idea in self.ideas if idea["state"] == "proposed" and _words(idea["title"]) in keys]

    def waiting_drafts(self, asked: Iterable[Question]) -> int:
        """How many questions only sessions propose, each once however many of them do."""
        drafts = {_words(idea["title"]) for idea in self.ideas if idea["state"] == "proposed"}
        return len(drafts - _all_words(asked))


def _of_a_run(item: Row) -> bool:
    return item.get("locator", {}).get("kind") in OF_A_RUN


def _session(record: Row) -> str | None:
    """The session that made a record, by its lineage: a name is used again."""
    return cast("str | None", record["actor"].get("lineage"))


def _happened(card: Row) -> int:
    return cast(int, card["observed_at"] if card["effective_at"] is None else card["effective_at"])
