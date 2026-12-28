"""What happened to a step after its worker first said `ready`: was it corrected, or only kept up to date?

Pure, by fixed rules: no model, no git, no clock. What the record cannot say is `unknown`, and is never counted on
either side.

A LATER COMMIT is a `ready` with a head that no earlier `ready` of the step had (a report step has no head: each save is
one). Everything between the commit before it and this one is what it may answer (`later_commits`).

WHAT A COMMIT ANSWERS, the first that holds:
  1. a tell that asks for a change, or an operator's answer that reopened the step: `corrected`;
  2. a failing check, or a review with findings, unless a tell after it only asks for main: `corrected`;
  3. a tell that only asks to bring in main: `clean`;
  4. anything else, and nothing at all: `unknown`.

A STEP is `corrected` when one of its later commits is, else `unknown` when one of them is, else `clean`. A step that
never said `ready`, or that landed with a head it never reported, was finished where the record does not look, so it is
`unknown` unless something in it was corrected. A tell that came after the last commit changed nothing.

A CHANGE TAKES LONGER THAN A MOMENT. A tell reaches a worker as its turn ends, often just before a `ready` that was
already on its way. A tell that asks for a change less than `CHANGE_TAKES_SECONDS` before a commit is answered by the
next one, unless something nearer explains that one. Two kinds are not held back: one that asks for main, because a
merge can be that quick, and one that asks for `ready` again, because the lead had read the one before.

A TELL'S WORDS (`asks_of`). Many corrections also end in "then merge main in", and leads explain a merge at length:
which side of a conflict to keep, what must still hold. So what decides is the reason. A tell about main says that main
moved, that the red check is not this step's, or that a rebased branch goes back on its published history with the same
tree. In such a tell words like `keep` or `must` are guidance, and only a change named as one (`two fixes`, `add a test`,
`should also`) makes it a correction. In any other tell each of those words does. An empty commit for a new run of the
checks changes nothing, so it counts as main.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from tldrack.lead.close import BY_HAND
from tldrack.lessons.evidence import Tell, tells_of

CLEAN, CORRECTED, UNKNOWN = OUTCOMES = ("clean", "corrected", "unknown")

#: Why, by outcome. `clean`:
FIRST_STOOD, ONLY_MAIN = "first_ready_stood", "only_main"
#: `corrected`:
LEAD_ASKED, REQUIREMENT_CHANGED = "lead_asked", "requirement_changed"
CHECK_FAILED, REVIEW_FOUND = "check_failed", "review_found"
#: `unknown`:
NEVER_READY, DELIVERED_BY_HAND, OTHER_HEAD = "never_ready", "delivered_by_hand", "other_head_landed"
NOTHING_RECORDED, UNCLEAR_WORDS, TEXT_GONE = "nothing_recorded", "unclear_words", "text_gone"


#: The least time between a tell that asks for a change and a commit that can be its answer.
CHANGE_TAKES_SECONDS = 30.0


class Outcome(NamedTuple):
    outcome: str
    reason: str
    #: The events that show it: the `ready` it is about, and what that one answers.
    events: tuple[int, ...] = ()
    #: The tells that show it (`T-…`).
    tells: tuple[str, ...] = ()


# ── A tell's words ────────────────────────────────────────────────────────────────────────────────────────────────

ASKS_CHANGE, ASKS_MAIN, ASKS_NOTHING, ASKS_UNCLEAR = "change", "main", "nothing", "unclear"

_BASE = r"(?:origin/[\w./-]+|main|master|trunk|the base(?: branch)?)(?![\w/-]|\.\w)"
_BRINGS_MAIN = re.compile(
    rf"\b(?:merge|rebase|bring|pull|sync|update|take|move|catch up)\b[^.;:]{{0,60}}\b{_BASE}|"
    rf"\bconflict(?:s|ed|ing)?\b[^.;:]{{0,40}}\b{_BASE}|\bis behind\b|\brebase\b",
    re.IGNORECASE,
)
_NOT_YOURS = r"\b(?:not|neither is|none is|none of (?:it|them) is) your(?:s|\s+(?:code|files?|change|diff))\b"
#: A branch put back on its published history, with nothing new in it.
_SAME_TREE = r"\bdiff\b[^.;]{0,60}\bempty\b|\bsame (?:final )?tree\b|\bnothing more to change\b"
#: Why a branch needs main, and nothing else: it moved, the red check there is not this step's, or a rebase was refused.
_MAIN_MOVED = re.compile(
    rf"\bconflict(?:s|ed|ing)?\b[^.;:]{{0,40}}\b{_BASE}|\b{_BASE}[^.;:]{{0,40}}\bconflicts?\b|\bis behind\b|"
    rf"\b{_BASE} (?:has )?moved\b|\b(?:has|have|just|now|all|both) (?:just |now |all |both )?(?:merged|landed)\b|"
    rf"\b(?:merged|landed) (?:a minute|ahead|first|just now|on main|since|while)\b|^\W*\w+ merged\b|{_NOT_YOURS}|"
    rf"\b(?:merged|landed) (?:in)?to {_BASE}|\bis on {_BASE}|\blands? first\b|{_SAME_TREE}|\bno (?:new )?code\b",
    re.IGNORECASE,
)
#: A commit that changes nothing, for a new run of the checks.
_EMPTY_COMMIT = re.compile(r"\bempty commit\b|--allow-empty\b", re.IGNORECASE)
#: What a tell says only to rule it out, taken away before the rest is read.
_RULED_OUT = re.compile(
    r"\bno need to (?:merge|rebase)\b[^.;]*|\b(?:merge|rebase)\b[^.;]{0,40}\bif (?:you )?need(?:ed)?\b[^.;]*|"
    r"\b(?:no|never|not|not a|do not) rebas(?:e|ing)\b",
    re.IGNORECASE,
)
_COUNT = r"(?:two|three|four|five|six|seven|eight|nine|[2-9])"
#: A change asked for in words that guidance about a merge does not use.
_NAMED_CHANGE = re.compile(
    rf"\b(?:one|{_COUNT})\s+(?:[a-z]+\s+){{0,2}}(?:fix(?:es)?|cleanups?|corrections?|defects?|findings?)\b|"
    rf"\b{_COUNT}\s+(?:[a-z]+\s+)?(?:things|changes|commits)\b.{{0,20}}\b(?:before|first)\b|\bfixes\b.{{0,20}}\bbefore\b|"
    r"(?<!the )(?<!to )\bfix (?!any|what|it\b|(?:the |all |its )?(?:merge|conflict))|\bfix(?:es)?:|\brevise\b|"
    r"\badd (?:an? |one |the |more |regression |unit )*tests?\b|\bwith (?:its|a) test\b|\btests?, each\b|"
    r"\beach (?:with a )?test\b|\btest per fix\b|\b(?:must|should) also\b|"
    r"\balso (?:add|change|drop|make|remove|rename)\b(?! any)|\breview fixes\b|"
    r"(?-i:[.!)] (?:Add|Build|Draw|Drop|Put(?! it| your)|Remove|Rename|Reuse)\b)|"
    r", and (?:add|build|draw|drop|remove|rename) (?:an?|the)\b|"
    r"\b(?:is|are) (?:wrong|broken|not handled)\b|(?-i:\bMUST:|\bREQUIRED\b|\bBUG\b)",
    re.IGNORECASE,
)
_NOTHING_OWED = re.compile(
    r"\bnothing (?:more|else|further)\b.{0,12}\b(?:owed|needed|to do|to fix)\b|\bdo nothing (?:more|else)\b|\bno action\b|"
    r"\bproceed as you (?:describe|propose|say)\b|"
    rf"{_NOT_YOURS}",
    re.IGNORECASE,
)
_CLAUSE = re.compile(r"[.!?;:](?:\s+|$)|\n+|,\s+|\s+(?:and|then|but)\s+", re.IGNORECASE)
#: How a worker finishes, and praise.
_ROUTINE = re.compile(
    r"\blead ready\b|\bready again\b|\breport ready\b|\b(?:re-?)?run\b.{0,60}\b(?:tests?|suite|checks?|lint)\b|"
    r"\b(?:looks good|lgtm|approved|accepted|well done|thank(?:s| you))\b|\b(?:do not|never) (?:git )?push\b",
    re.IGNORECASE,
)
_CHANGE = re.compile(
    r"\b(?:fix|change(?! nothing)|add|remove|drop|delete|rename|replace|revert|restore|move|use|reuse|make|build|write|cover|"
    r"handle|guard|correct|tighten|shorten|rewrite|reword|split|extract|address|switch|update|include|ensure|return|show|draw|"
    r"pin|prove|measure|test this|avoid|instead|must|should|needs? to|has to|please|wrong|missing|bugs?|fail(?:s|ed|ing|ure)?|"
    r"(?:is|are|went) red|broken?|breaks|findings?|defects?|regress(?:es|ion|ions)?|falls short|incorrect|"
    r"not (?:covered|tested|handled))\b",
    re.IGNORECASE,
)
#: Written after the lead read the `ready` before it.
_READY_AGAIN = re.compile(r"\bready again\b|\breport ready\b|\bthen\b.{0,20}\blead ready\b", re.IGNORECASE)


def asks_of(text: str) -> str:
    """What a tell asks of its worker: a `change`, only `main`, `nothing`, or it is `unclear`."""
    text = _RULED_OUT.sub("", text)
    if _NAMED_CHANGE.search(text):
        return ASKS_CHANGE
    if _EMPTY_COMMIT.search(text) or (_BRINGS_MAIN.search(text) and _MAIN_MOVED.search(text)):
        return ASKS_MAIN
    if _NOTHING_OWED.search(text):
        return ASKS_NOTHING
    clauses = [clause for clause in _CLAUSE.split(text) if re.search(r"\w", clause) and not _ROUTINE.search(clause)]
    left = [clause for clause in clauses if not _BRINGS_MAIN.search(clause)]
    if any(_CHANGE.search(clause) for clause in left):
        return ASKS_CHANGE
    if len(left) < len(clauses):
        return ASKS_MAIN
    if clauses and _READY_AGAIN.search(text):  # nobody asks for `ready` again over nothing
        return ASKS_CHANGE
    return ASKS_UNCLEAR if clauses else ASKS_NOTHING


# ── A step ────────────────────────────────────────────────────────────────────────────────────────────────────────


def step_outcome(step: Mapping[str, Any], events: Iterable[Mapping[str, Any]], tells: Iterable[Tell]) -> Outcome:
    """What became of `step` after its first `ready`. `events` and `tells` may be the whole run's."""
    own = _of_step(step, events)
    later = later_commits(step, own, tells)
    for outcome in (CORRECTED, UNKNOWN):
        said = next((commit for commit in later if commit.outcome == outcome), None)
        if said is not None:
            return said
    ready = [event for event in own if event["kind"] == "ready"]
    if (step.get("close_facts") or {}).get("delivered") == BY_HAND:
        return Outcome(UNKNOWN, DELIVERED_BY_HAND, _ids(event for event in own if event["kind"] == "closed"))
    if not ready:
        return Outcome(UNKNOWN, NEVER_READY)
    landed, reported = (step.get("merged") or {}).get("head"), [head for event in ready if (head := _head(event))]
    if landed and reported and not any(landed.startswith(head) for head in reported):
        return Outcome(UNKNOWN, OTHER_HEAD, _ids(event for event in own if event["kind"] in ("ready", "merged")))
    if later:
        return Outcome(
            CLEAN, ONLY_MAIN, sum((commit.events for commit in later), ()), sum((commit.tells for commit in later), ())
        )
    return Outcome(CLEAN, FIRST_STOOD, _ids(ready[:1]))


def later_commits(step: Mapping[str, Any], events: Iterable[Mapping[str, Any]], tells: Iterable[Tell]) -> list[Outcome]:
    """Each new commit after the first `ready`, in order, by what it answers."""
    heads: set[str] = set()
    arrived = [(_soonest(tell), tell) for tell in tells if tell.step == step["step_id"] and tell.undelivered is None]
    between: list[Mapping[str, Any]] = []
    since: float | None = None
    found = []
    for event in _of_step(step, events):
        head = _head(event)
        if event["kind"] != "ready" or (head and head in heads):
            between.append(event)
            continue
        if since is not None:
            told = [tell for soonest, tell in arrived if since < soonest <= event["at"]]
            found.append(_answered(event, between, [t for t in told if t.at > since], [t for t in told if t.at <= since]))
        heads.add(head)
        between, since = [], event["at"]
    return found


def _soonest(tell: Tell) -> float:
    """When the first commit that can answer `tell` may come."""
    quick = tell.text is None or _READY_AGAIN.search(tell.text) or asks_of(tell.text) != ASKS_CHANGE
    return tell.at if quick else tell.at + CHANGE_TAKES_SECONDS


def _answered(ready: Mapping[str, Any], events: list[Mapping[str, Any]], tells: list[Tell], held: list[Tell]) -> Outcome:
    """`held`: the tells that asked for a change just before the commit before this one."""
    asked = {tell.id: asks_of(tell.text) if tell.text is not None else None for tell in tells}

    def of(*asks: str | None) -> list[Tell]:
        return [tell for tell in tells if asked[tell.id] in asks]

    def outcome(said: str, reason: str, shown: Iterable[Mapping[str, Any]] = (), told: Iterable[Tell] = ()) -> Outcome:
        return Outcome(said, reason, (*_ids(shown), ready["id"]), tuple(tell.id for tell in told))

    if changes := of(ASKS_CHANGE):
        return outcome(CORRECTED, LEAD_ASKED, told=changes)
    if reopened := [event for event in events if event["kind"] == "answered"]:
        return outcome(CORRECTED, REQUIREMENT_CHANGED, reopened)
    main = of(ASKS_MAIN)
    last = max((tell.at for tell in main), default=float("-inf"))
    for reason, finds in ((CHECK_FAILED, _failed_check), (REVIEW_FOUND, _review_found)):
        if shown := [event for event in events if finds(event) and event["at"] > last]:
            return outcome(CORRECTED, reason, shown)
    if main:
        return outcome(CLEAN, ONLY_MAIN, told=main)
    if gone := of(None):
        return outcome(UNKNOWN, TEXT_GONE, told=gone)
    if unclear := of(ASKS_UNCLEAR):
        return outcome(UNKNOWN, UNCLEAR_WORDS, told=unclear)
    if held:
        return outcome(CORRECTED, LEAD_ASKED, told=held)
    return outcome(UNKNOWN, NOTHING_RECORDED, told=tells)


def _of_step(step: Mapping[str, Any], events: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The step's events in order, with the answers that reopened it, which name no step of their own."""
    name = step["step_id"]
    own = (e for e in events if e["step_id"] == name or (e["kind"] == "answered" and name in (e["detail"].get("reopened") or ())))
    return sorted(own, key=lambda event: (event["at"], event["id"]))


def _ids(events: Iterable[Mapping[str, Any]]) -> tuple[int, ...]:
    return tuple(event["id"] for event in events)


def _head(event: Mapping[str, Any]) -> str:
    return str(event["detail"].get("head") or "")


def _failed_check(event: Mapping[str, Any]) -> bool:
    return event["kind"] == "ci" and event["detail"].get("ci") == "failing"


def _review_found(event: Mapping[str, Any]) -> bool:
    return event["kind"] == "reviewed"  # it is recorded only when the review found something (lead/step_review.py)


# ── A run ─────────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class RunRecord:
    """What this module reads of a run: rows as mappings, their JSON decoded."""

    steps: list[dict[str, Any]]
    events: list[dict[str, Any]]
    tells: list[Tell]

    @property
    def questions(self) -> int:
        return sum(event["kind"] == "asked" for event in self.events)

    @property
    def failed_checks(self) -> int:
        return sum(_failed_check(event) for event in self.events)

    def outcomes(self) -> dict[str, Outcome]:
        return {step["step_id"]: step_outcome(step, self.events, self.tells) for step in self.steps}


def read_run(conn: sqlite3.Connection, run_root: Path, run_id: str) -> RunRecord:
    """A run from a snapshot of the store (`evidence.open_snapshot`)."""
    return RunRecord(
        steps=list(_decoded(conn, "SELECT * FROM lead_steps WHERE run_id = ? ORDER BY ord", run_id, "close_facts", "merged")),
        events=list(_decoded(conn, "SELECT * FROM lead_events WHERE run_id = ? ORDER BY id", run_id, "detail")),
        tells=tells_of(conn, run_root, run_id),
    )


def _decoded(conn: sqlite3.Connection, sql: str, run_id: str, *columns: str) -> Iterator[dict[str, Any]]:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    for row in cursor.execute(sql, (run_id,)):
        yield dict(row) | {column: _object(row[column]) for column in columns}


def _object(text: str | None) -> dict[str, Any]:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def has_friction(run: RunRecord) -> bool:
    """Whether a run has anything to learn from: a question, a correction or a failing check. One without costs no call.
    A tell that asks for a change counts whenever it came, also before the first `ready` or after the last commit."""
    return (
        run.questions > 0
        or run.failed_checks > 0
        or any(tell.undelivered is None and tell.text is not None and asks_of(tell.text) == ASKS_CHANGE for tell in run.tells)
        or any(outcome.outcome == CORRECTED for outcome in run.outcomes().values())
    )
