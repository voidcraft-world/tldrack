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

A TELL'S WORDS are read clause by clause (`asks_of`). A clause about bringing in main, or about how a worker finishes,
asks for nothing new. One clause that asks for more makes the whole tell a correction.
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


class Outcome(NamedTuple):
    outcome: str
    reason: str
    #: The events that show it: the `ready` it is about, and what that one answers.
    events: tuple[int, ...] = ()
    #: The tells that show it (`T-…`).
    tells: tuple[str, ...] = ()


# ── A tell's words ────────────────────────────────────────────────────────────────────────────────────────────────

ASKS_CHANGE, ASKS_MAIN, ASKS_NOTHING, ASKS_UNCLEAR = "change", "main", "nothing", "unclear"

_CLAUSE = re.compile(r"[.!?;:](?:\s+|$)|\n+|,\s+|\s+[-–—]\s+|\s+\(|\)|\s+(?:and|then|but)\s+", re.IGNORECASE)
_BASE = r"(?:origin/[\w./-]+|main|master|trunk|the base(?: branch)?)(?![\w/-]|\.\w)"
_MAIN = re.compile(
    rf"\b(?:merg(?:e|es|ed|ing)|rebas(?:e|ed|ing)|bring(?:ing)?|pull(?:ing)?|sync(?:ing)?|updat(?:e|ing)|catch(?:ing)? up|"
    rf"tak(?:e|ing)|fetch)\b.{{0,60}}\b{_BASE}|\b{_BASE}.{{0,40}}\b(?:moved|advanced|into your branch|has changed)\b|"
    r"\bconflict(?:s|ed|ing)?\b|\b(?:is|are|was|now|fell) behind\b|\bup to date\b|\bout of date\b|\brebase\b",
    re.IGNORECASE,
)
_ROUTINE = re.compile(
    r"\blead ready\b|\bready again\b|\breport ready\b|\b(?:re-?)?run\b.{0,60}\b(?:tests?|suite|checks?|lint)\b|"
    r"\b(?:no|nothing|not|n't|without)\b.{0,30}\b(?:else|other|further|more|needed|to do)\b|"
    r"\b(?:looks good|lgtm|approved|well done|thank(?:s| you)|no action)\b|\bnever (?:git )?push\b|\bdo not (?:git )?push\b",
    re.IGNORECASE,
)
_CHANGE = re.compile(
    r"\b(?:fix|change|add|remove|drop|delete|rename|replace|revert|restore|move|use|make|write|cover|handle|guard|correct|"
    r"tighten|shorten|rewrite|reword|split|extract|address|update|include|stop|avoid|instead|must|should|needs? to|has to|"
    r"please|wrong|missing|bugs?|fail(?:s|ed|ing|ure)?|red|broken?|breaks|findings?|defects?|regress(?:es|ion|ions)?|"
    r"falls short|incorrect|not (?:covered|tested|handled))\b",
    re.IGNORECASE,
)


def asks_of(text: str) -> str:
    """What a tell asks of its worker: a `change`, only `main`, `nothing`, or it is `unclear`."""
    seen = {_clause_asks(clause) for clause in _CLAUSE.split(text) if re.search(r"\w", clause)}
    for asks in (ASKS_CHANGE, ASKS_MAIN, ASKS_UNCLEAR):
        if asks in seen:
            return asks
    return ASKS_NOTHING


def _clause_asks(clause: str) -> str:
    if _MAIN.search(clause):
        return ASKS_MAIN
    if _ROUTINE.search(clause):
        return ASKS_NOTHING
    return ASKS_CHANGE if _CHANGE.search(clause) else ASKS_UNCLEAR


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
    arrived = [tell for tell in tells if tell.step == step["step_id"] and tell.undelivered is None]
    between: list[Mapping[str, Any]] = []
    since: float | None = None
    found = []
    for event in _of_step(step, events):
        head = _head(event)
        if event["kind"] != "ready" or (head and head in heads):
            between.append(event)
            continue
        if since is not None:
            found.append(_answered(event, between, [tell for tell in arrived if since < tell.at <= event["at"]]))
        heads.add(head)
        between, since = [], event["at"]
    return found


def _answered(ready: Mapping[str, Any], events: list[Mapping[str, Any]], tells: list[Tell]) -> Outcome:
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
        any(event["kind"] == "asked" or _failed_check(event) for event in run.events)
        or any(tell.undelivered is None and tell.text is not None and asks_of(tell.text) == ASKS_CHANGE for tell in run.tells)
        or any(outcome.outcome == CORRECTED for outcome in run.outcomes().values())
    )
