"""The run trace: what each script run did inside, call by call, as the runner reports it.

Plan step 4.2.2 shows one line per run (it started, it ended). That says a script ran, not what it did,
and the runner is an experiment the operator keeps only if they can see inside it. So the runner
(`trace.mjs`) records every rack API call the script makes and posts it here while the run goes, and the
bridge keeps it with the run in the recent-run ring (`script_runs.py`), and lets it go with the run.

WHAT AN EVENT IS. One API call: `seq` (start order), `group` and `verb` from the closed `VERBS`, a
`target` (`TARGET_FIELDS`, every one a name: a session, a memory scope and key or prefix, a mission
id, a plugin and its path, a step, tell or question id, a checklist item), `start_ms` from the run's
start, `ms`, `bytes` (UTF-8 bytes of JSON the call handed back to the script: what stayed in the script
instead of entering the agent's context), `outcome` (`CALL_OUTCOMES`; `cut` is a call still in flight
when the run ended), the RackError `code` and HTTP `status` when it failed, and `rev` for a memory
write (the revision written, or the one removed).

NEVER A VALUE. No memory value, captured line, tell body, argument value or result is ever on this
wire, and the shape makes it so rather than trusting the poster: every field is a number, a word from a
closed set, or a name held to `TOKEN` and `TARGET_MAX`. A body with any other key, or a field that is
not one of those, is refused whole. The trace is served only on its own guarded read, never in a hook
reply, the snapshot, the SSE stream or a log line.

BOUNDED. The runner keeps the first `TRACE_EVENTS_MAX` finished calls and counts the rest in `dropped`;
the totals count every call. The bridge holds the same cap whatever a poster sends, and keeps an
event once by its `seq`, so a post the runner retried lands once.

LIVE. Each post also carries the runner's state now: the call it is inside (`current`, the newest
in flight), how many are in flight, `dropped` and the totals. The view turns `current.start_ms` into
`since_at` (epoch seconds) from the runner's own start, `t0_ms`. The last post says `final` and names
`died_in`, the call the run ended inside (a thrown RackError's call, else the newest in flight). A
run that ends badly with no final post (killed past its grace, a runner that could not post) takes
the last `current` it reported as where it died.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

#: The finished calls kept per run; past it they are counted, not kept (trace.mjs `TRACE_EVENTS_MAX`).
TRACE_EVENTS_MAX = 200
#: Characters of one recorded name (trace.mjs `TARGET_MAX`).
TARGET_MAX = 128
#: Session names recorded for one `wait_any` (trace.mjs `TARGET_NAMES_MAX`); the rest are `more`.
TARGET_NAMES_MAX = 8
#: A trace post: the runner sends its events in pieces under 48 KiB (trace.mjs `POST_MAX_BYTES`).
TRACE_BODY_MAX_BYTES = 64 * 1024
GROUPS = ("session", "memory", "plan", "lead", "mission", "plugin")
#: Every verb of the rack API, version 1, by group (rack.mjs; `call` is a lead verb the API refused).
VERBS: dict[str, tuple[str, ...]] = {
    "session": ("me", "sessions", "status", "wait", "wait_any", "capture"),
    "memory": ("get", "set", "delete", "list"),
    "plan": ("step", "get"),
    "lead": ("state", "workers", "whoami", "receipt", "question", "peek", "tell", "call"),
    "mission": ("status", "note"),
    "plugin": ("get",),
}
CALL_OUTCOMES = ("ok", "refused", "error", "timeout", "cut")
#: Name-valued target fields; `scope`, `sessions` and `more` are checked on their own.
TARGET_NAMES = ("session", "key", "prefix", "mission", "plugin", "path", "step", "tell", "question", "item", "of")
TARGET_FIELDS = frozenset({*TARGET_NAMES, "scope", "sessions", "more"})
MEMORY_SCOPES = ("rack", "run", "session")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,%d}" % (TARGET_MAX - 1))
CODE = re.compile(r"[a-z][a-z0-9_]{0,31}")

BODY_KEYS = frozenset({"run", "t0_ms", "events", "current", "in_flight", "dropped", "totals", "final", "died_in"})
EVENT_KEYS = frozenset({"seq", "group", "verb", "target", "start_ms", "ms", "bytes", "outcome", "code", "status", "rev"})
CALL_KEYS = frozenset({"seq", "group", "verb", "target", "start_ms"})
TOTAL_COUNTS = ("calls", "errors", "intermediate_bytes", "sessions", "keys_read", "keys_written")
TOTAL_KEYS = frozenset({*TOTAL_COUNTS, "by_group"})

#: The longest a time in a trace may claim: script_runs.py `MAX_SECONDS`, in ms (a test holds the two together;
#: that module imports this one, so the number is written out here).
_MS_MAX = 720 * 1000
_SEQ_MAX = 2**31
_BYTES_MAX = 2**53
#: Calls in flight at once: far past anything a script can await in a run.
_IN_FLIGHT_MAX = 100_000


class Invalid(ValueError):
    """A trace post outside the contract: refused whole, nothing of it kept."""


def _count(value: object, ceiling: int, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= ceiling:
        raise Invalid(f"{what} must be a whole number from 0 to {ceiling}")
    return value


def _target(raw: object) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or not raw:
        raise Invalid("target must be an object of names, or null")
    if set(raw) - TARGET_FIELDS:
        raise Invalid(f"unknown target fields: {', '.join(sorted(set(raw) - TARGET_FIELDS))}")
    kept: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "scope":
            if value not in MEMORY_SCOPES:
                raise Invalid(f"target.scope must be one of {', '.join(MEMORY_SCOPES)}")
            kept[key] = value
        elif key == "sessions":
            if not isinstance(value, list) or not 0 < len(value) <= TARGET_NAMES_MAX:
                raise Invalid(f"target.sessions must list 1 to {TARGET_NAMES_MAX} names")
            kept[key] = [_name(name, "target.sessions") for name in value]
        elif key == "more":
            kept[key] = _count(value, _BYTES_MAX, "target.more")
        else:
            kept[key] = _name(value, f"target.{key}")
    return kept


def _name(value: object, what: str) -> str:
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise Invalid(f"{what} must be a name of at most {TARGET_MAX} characters")
    return value


def _call(raw: object, keys: frozenset[str], what: str) -> dict[str, Any]:
    """The fields every event and every call descriptor share, checked."""
    if not isinstance(raw, Mapping):
        raise Invalid(f"{what} must be an object")
    if set(raw) - keys:
        raise Invalid(f"unknown {what} fields: {', '.join(sorted(set(raw) - keys))}")
    group = raw.get("group")
    if group not in VERBS:
        raise Invalid(f"{what}.group must be one of {', '.join(GROUPS)}")
    verb = raw.get("verb")
    if verb not in VERBS[group]:
        raise Invalid(f"{what}.verb must be a {group} verb: {', '.join(VERBS[group])}")
    return {
        "seq": _count(raw.get("seq"), _SEQ_MAX, f"{what}.seq"),
        "group": group,
        "verb": verb,
        "target": _target(raw.get("target")),
        "start_ms": _count(raw.get("start_ms"), _MS_MAX, f"{what}.start_ms"),
    }


def _event(raw: object) -> dict[str, Any]:
    event = _call(raw, EVENT_KEYS, "event")
    assert isinstance(raw, Mapping)
    outcome = raw.get("outcome")
    if outcome not in CALL_OUTCOMES:
        raise Invalid(f"event.outcome must be one of {', '.join(CALL_OUTCOMES)}")
    event["ms"] = _count(raw.get("ms"), _MS_MAX, "event.ms")
    event["bytes"] = _count(raw.get("bytes"), _BYTES_MAX, "event.bytes")
    event["outcome"] = outcome
    code = raw.get("code")
    if code is not None:
        if not isinstance(code, str) or not CODE.fullmatch(code):
            raise Invalid("event.code must be a lower-case word")
        event["code"] = code
    if raw.get("status") is not None:
        event["status"] = _count(raw.get("status"), 599, "event.status")
    if raw.get("rev") is not None:
        event["rev"] = _count(raw.get("rev"), _BYTES_MAX, "event.rev")
    return event


def _totals(raw: object) -> dict[str, Any]:
    if not isinstance(raw, Mapping) or set(raw) != TOTAL_KEYS:
        raise Invalid(f"totals must hold exactly {', '.join(sorted(TOTAL_KEYS))}")
    totals: dict[str, Any] = {key: _count(raw.get(key), _BYTES_MAX, f"totals.{key}") for key in TOTAL_COUNTS}
    by_group = raw.get("by_group")
    if not isinstance(by_group, Mapping) or set(by_group) - set(GROUPS):
        raise Invalid(f"totals.by_group must count calls by group: {', '.join(GROUPS)}")
    totals["by_group"] = {
        group: _count(by_group[group], _BYTES_MAX, f"totals.by_group.{group}") for group in GROUPS if group in by_group
    }
    return totals


def empty_totals() -> dict[str, Any]:
    return {**dict.fromkeys(TOTAL_COUNTS, 0), "by_group": {}}


class RunTrace:
    """One run's trace, as the bridge holds it. Not thread-safe: the ring's lock guards it."""

    def __init__(self) -> None:
        self.t0: float | None = None
        self._events: dict[int, dict[str, Any]] = {}
        self.dropped = 0
        self.totals = empty_totals()
        self.current: dict[str, Any] | None = None
        self.in_flight = 0
        self.final = False
        self.died_in: dict[str, Any] | None = None

    def take(self, body: Mapping[str, Any]) -> None:
        """Fold one post in, or raise `Invalid` having changed nothing. `run` is the caller's to match."""
        if set(body) - BODY_KEYS:
            raise Invalid(f"unknown fields: {', '.join(sorted(set(body) - BODY_KEYS))}")
        t0_ms = body.get("t0_ms")
        if isinstance(t0_ms, bool) or not isinstance(t0_ms, (int, float)) or not 0 < t0_ms < 2**53:
            raise Invalid("t0_ms must be the runner's start, epoch milliseconds")
        raw_events = body.get("events")
        if not isinstance(raw_events, list) or len(raw_events) > TRACE_EVENTS_MAX:
            raise Invalid(f"events must be a list of at most {TRACE_EVENTS_MAX}")
        events = [_event(raw) for raw in raw_events]
        current = None if body.get("current") is None else _call(body["current"], CALL_KEYS, "current")
        in_flight = _count(body.get("in_flight"), _IN_FLIGHT_MAX, "in_flight")
        dropped = _count(body.get("dropped"), _BYTES_MAX, "dropped")
        totals = _totals(body.get("totals"))
        final = body.get("final", False)
        if not isinstance(final, bool):
            raise Invalid("final must be true or false")
        died_in = None if body.get("died_in") is None else _call(body["died_in"], CALL_KEYS, "died_in")
        if self.final:
            raise Invalid("this run's trace is closed")
        # Checked whole; now kept.
        if self.t0 is None:
            self.t0 = t0_ms / 1000
        for event in events:
            if event["seq"] in self._events:
                continue
            if len(self._events) < TRACE_EVENTS_MAX:
                self._events[event["seq"]] = event
        self.dropped, self.totals, self.current, self.in_flight = dropped, totals, current, in_flight
        if final:
            self.final, self.died_in, self.current, self.in_flight = True, died_in, None, 0

    def ended(self, outcome: str, ok: str) -> None:
        """The run ended: a run that did not end `ok` and never said where died inside its last `current`."""
        if outcome != ok and self.died_in is None:
            self.died_in = self.current
        self.current, self.in_flight = None, 0

    def _with_since(self, call: Mapping[str, Any] | None) -> dict[str, Any] | None:
        if call is None:
            return None
        since = None if self.t0 is None else round(self.t0 + call["start_ms"] / 1000, 3)
        return {**call, "since_at": since}

    def summary(self) -> dict[str, Any]:
        """What the recent-runs list carries: the live state and the totals, no events."""
        return {
            "totals": self.totals,
            "events": len(self._events),
            "dropped": self.dropped,
            "current": self._with_since(self.current),
            "in_flight": self.in_flight,
            "died_in": self._with_since(self.died_in),
            "final": self.final,
        }

    def events(self) -> list[dict[str, Any]]:
        """The kept events in start order."""
        return [self._events[seq] for seq in sorted(self._events)]
