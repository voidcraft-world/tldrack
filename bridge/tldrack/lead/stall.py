"""An overdue wake: what `lead status` says about it, the rack's COORDINATOR STALLED row, and the one push to the operator.

A wake that never lands stops a run as surely as a crash, and says nothing: the lead sits free, its events wait
in the store, and the operator's rack shows a calm row (LEAD plan "Keep a LEAD run moving overnight", step 1.5).
This module turns that silence into three things, from one fact: the run's OLDEST event the lead has not heard
(`lead_events` neither woken nor shown by `lead status`; lead/runs.py § EVENTS).

1. SHOW. `outstanding` names that event, how long it has waited and WHY its wake has not landed, from the
   first tick on, before the typist has tried anything. `lead status` prints it (computed before the status
   read marks the events shown), and `/lead/state` serves it per run as `wake`.
2. COORDINATOR STALLED. Past the threshold (`DEFAULT_STALL_SECONDS`, five minutes; `TLDRACK_LEAD_STALL_MINUTES` changes
   it) an EPISODE opens: the lead row carries `stalled` on `/snapshot` and the rack draws COORDINATOR STALLED. The clock
   runs only while the wake is deliverable (`deliverable`): a lead mid-turn (busy, background, on a prompt) hears
   its wake when the turn ends, so it restarts the clock (`free_since`), and a long turn is never a stall. So does
   a lead its background wait serves (lead/service.py § THE BACKGROUND WAIT): a wait armed, a handoff the lead has
   not acted on within the grace, or a lead with no pane whose harness is still working its turn. A run with no
   live lead and no wait counts: overnight, nobody resuming it is the stall, and a harness that never comes back
   after its handoff is that too, once the grace is over.
3. ONE PUSH. An episode pages the operator once, through the configured ntfy channel, as a pointer (a session
   name, a run id, a count, an age, and the bridge's own hold text: never an event's words). Every failed try is
   recorded on the episode:
   - transient (the transport, a raising sink, a 408/425/429): retried with backoff, `RETRY_FIRST_SECONDS`
     doubling to `RETRY_MAX_SECONDS`, and then every `RETRY_MAX_SECONDS` for as long as the episode is open. No
     give-up: an outage from 01:00 to 02:30 under a stall that opened at 01:10 must still page at 02:30, which is
     the case this step exists for. The bound is the shared daily budget, for the tries that could have reached
     the phone: notify.py `send_event` charges a publish that was sent and got no answer (a slow ntfy may deliver
     after its timeout), never one that could not be sent (a night off the network) or that ntfy refused. So a slow ntfy that does deliver pages the phone at most a
     budget's worth in a day, then the page is `held` below until the rollover;
   - permanent (`PERMANENT_REASONS`: ntfy refused the request with a 4xx): `failed` at once, logged once, never
     tried again, since no retry changes that answer;
   - off (`OFF_REASONS`: phone pushes switched off, never configured, or a topic the bridge cannot use): no try
     at all, looked at again every `OFF_RECHECK_SECONDS`, so an operator who turns pushes on or fixes the topic
     still gets the open episode paged;
   - held (`HELD_REASONS`: the day's push budget is spent): not a try, looked at again on the same schedule, so
     a stall after a busy day pages once the budget rolls over.
   A rack page on screen does NOT hold the push, unlike notify.py's property 2: the case this exists for is a run
   stalled overnight in front of a screen nobody is reading, and an episode is one push however long.

The clock is the wall clock, persisted, so time the machine spent ASLEEP would count as stall time: a Mac asleep
for ten minutes right after a wake was typed would page for a wake that lands seconds after it wakes. Sleep is
told by the two clocks disagreeing: between two ticks the wall clock moved more than `time.monotonic` did, which
does not advance while macOS sleeps, by over `GAP_SECONDS`. The first tick after such a sleep RESTARTS the clock
of every run whose episode has not opened. A tick that is merely slow moves both clocks alike and is no sleep,
and a bridge restart is not one either: the persisted clock carries on, so a bridge restarted every few minutes
still opens its stall. An episode already open stays open: it was paged for, or is being.

An episode belongs to ITS OWN wake: the oldest unheard event when it opened (`event`). It closes on CONFIRMED
handling of that event only: woken by a wake line the typist proved sent, or shown by `lead status`. A lead that
merely turns busy keeps the row stalled until it has heard. Events that arrived later and still wait do not hold
it open (their line queues behind the stalled one, pane_typist.py's order), so the stall the operator was paged
for ends when its own wake lands, and the clock restarts from that moment: a later wake that stalls in turn is a
fresh episode and a fresh push.

The episode is persisted (`StallBook`, one JSON file beside the run folders), so a bridge restart neither pages
twice for one episode nor forgets one that was mid-retry. The decisions are pure functions over plain dicts, so
every rule is a test with a fake clock (tests/test_lead_watcher.py).
"""

from __future__ import annotations

import json
import math
import os
import threading
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from tldrack.atomic_store import atomic_write

DEFAULT_STALL_SECONDS = 5 * 60.0
#: The operator's knob for the threshold, in minutes (a fraction is fine: `0.5`).
STALL_ENV = "TLDRACK_LEAD_STALL_MINUTES"
RETRY_FIRST_SECONDS = 30.0
RETRY_MAX_SECONDS = 15 * 60.0
OFF_RECHECK_SECONDS = 10 * 60.0
#: notify.py `NotifyDaemon.send_event` reasons that mean nobody is configured to hear, or the topic cannot be used
#: (`no-sink`): no try is made, and they are looked at again, since the operator may fix them.
OFF_REASONS = ("unconfigured", "disabled", "no-sink")
#: The day's push budget is spent: no try is made, looked at again until it rolls over.
HELD_REASONS = ("budget",)
#: Reasons no retry changes: ntfy refused the request (notify.py `REFUSED`), or a door that does not exist.
PERMANENT_REASONS = ("rejected", "bad-door")
#: Wall-clock time this long that `time.monotonic` did not see between two ticks is the machine asleep, and the
#: clocks restart after it (24 ticks of lead/watcher.py `TICK_SECONDS`).
GAP_SECONDS = 120.0
#: Every state a page record may hold (`paged`), for the book's check on load.
PAGE_STATES = ("due", "sent", "retrying", "off", "held", "failed")


def slept(wall_delta: float, monotonic_delta: float) -> bool:
    """Did the machine sleep between two ticks? The wall clock moved; `time.monotonic` does not while macOS sleeps."""
    return wall_delta - monotonic_delta > GAP_SECONDS


#: The push's title, and the words the rack's row says.
STALLED = "COORDINATOR STALLED"

# Why a wake has not landed, when the typist's own hold does not say (pane_typist.py § SUBMITTED owns the holds).
NO_LEAD = "no live session leads this run"
MID_TURN = "the coordinator will receive the update when its turn ends"
NOT_QUEUED = "no wake line is queued yet"
NOT_TRIED = "queued, not tried yet"
AWAITING_RECEIPT = "typed and entered, waiting for its receipt"
WAIT_HOLDS = "the coordinator's background wait is handling the update"
#: A held run's wakes wait for its resume, and it never stalls (lead/runs.py § A HELD RUN).
HELD = "the run is held: its wakes wait until the operator lifts the hold"


def stall_seconds(environ: Mapping[str, str]) -> tuple[float, str | None]:
    """The threshold, and a warning when the operator's value could not be used (the default stands then)."""
    raw = environ.get(STALL_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_STALL_SECONDS, None
    try:
        minutes = float(raw)
    except ValueError:
        minutes = -1.0
    if not 0 < minutes <= 24 * 60:
        return DEFAULT_STALL_SECONDS, f"{STALL_ENV}={raw!r} is not a number of minutes in (0, 1440]: using 5"
    return minutes * 60.0, None


def deliverable(lead: Mapping[str, Any] | None, waiting: bool, turn_states: Iterable[str]) -> bool:
    """Whether the run's oldest unheard wake could land now, so its stall clock runs (2. above). Pure. Not while
    the lead is mid-turn, nor while `waiting`: its background wait holds that event (lead/service.py
    `_wait_serves`). A run with no live lead and no wait is deliverable: nobody will hear it, and that is the stall."""
    if waiting:
        return False
    return lead is None or lead.get("state") not in tuple(turn_states)


def why_unheard(
    line: Mapping[str, Any] | None, lead: Mapping[str, Any] | None, turn_states: Iterable[str], waiting: bool = False
) -> str:
    """Why the wake carrying the oldest unheard event has not landed. Pure. `line` is its typist row (with the
    flush's in-memory `hold` when it is still pending), None when no line carries it. `waiting`: as `deliverable`."""
    if waiting:
        return WAIT_HOLDS
    if lead is None:
        return NO_LEAD
    if line is not None:
        hold = line.get("hold") or line.get("last_hold")
        if hold:
            return str(hold)
        if line.get("typed_at"):
            return AWAITING_RECEIPT
    if lead.get("state") in tuple(turn_states):
        return MID_TURN
    return NOT_QUEUED if line is None else NOT_TRIED


def outstanding(unheard: Sequence[Mapping[str, Any]], *, reason: str, tried: bool, now: float) -> dict | None:
    """The run's oldest unheard event, how long it has waited and why: None when the lead has heard everything."""
    if not unheard:
        return None
    oldest = min(unheard, key=lambda e: (e["at"], e["id"]))
    return {
        "event": oldest["id"],
        "kind": oldest["kind"],
        "step_id": oldest.get("step_id"),
        "events": len(unheard),
        "since": oldest["at"],
        "age": max(0.0, now - oldest["at"]),
        "reason": reason,
        "tried": tried,
    }


def advance(
    record: Mapping[str, Any] | None,
    wake: Mapping[str, Any] | None,
    *,
    unheard: Collection[int],
    deliverable: bool,
    now: float,
    threshold: float,
    after_gap: bool = False,
) -> tuple[dict | None, str | None]:
    """One tick of a run's episode: (the new record, `opened` | `closed` | None). Pure.

    `record` is `{free_since, episode}` as the book holds it; `wake` is `outstanding`'s answer and `unheard` the ids
    of every event the lead has not heard; `deliverable` is `deliverable`'s answer; `after_gap` says the machine slept
    since the last tick (`slept`), so a clock not yet an episode restarts now. The episode closes when its own event is no
    longer unheard, whatever came after it. A record with nothing in it is None, so a quiet run costs the book
    nothing."""
    record = dict(record or {})
    episode = record.get("episode")
    free_since = record.get("free_since")
    if after_gap and episode is None:
        free_since = now
    edge = None
    if episode is not None and episode.get("event") not in unheard:
        # Its own wake was handled: the stall is over, and a later wake's clock starts now.
        episode, edge, free_since = None, "closed", now
    if wake is None:
        return None, edge
    free_since = None if not deliverable else (now if free_since is None else free_since)
    if episode is None and edge is None and free_since is not None:
        clock = max(float(wake["since"]), float(free_since))
        if now - clock >= threshold:
            episode = {
                "opened_at": now,
                "since": clock,
                "event": wake["event"],
                "page": {"state": "due", "attempts": 0, "next_try": now, "sent_at": None, "error": None},
            }
            return {"free_since": free_since, "episode": episode}, "opened"
    if free_since is None and episode is None:
        return None, edge
    return {"free_since": free_since, "episode": episode}, edge


def page_due(episode: Mapping[str, Any] | None, now: float) -> bool:
    """Is this episode's push owed now: neither sent nor given up, and its next try has come?"""
    if not episode:
        return False
    page = episode.get("page") or {}
    return page.get("state") not in ("sent", "failed") and now >= float(page.get("next_try") or 0.0)


def paged(page: Mapping[str, Any], sent: bool, reason: str, now: float) -> dict:
    """The page record after one look. Pure: a send; an `off` channel or a `held` budget, neither a try; a
    permanent refusal; or a transient failure and its backoff, with no cap."""
    attempts = int(page.get("attempts") or 0)
    if sent:
        return {"state": "sent", "attempts": attempts + 1, "next_try": None, "sent_at": now, "error": None}
    if reason in OFF_REASONS or reason in HELD_REASONS:
        state = "off" if reason in OFF_REASONS else "held"
        return {**page, "state": state, "next_try": now + OFF_RECHECK_SECONDS, "error": reason}
    attempts += 1
    if reason in PERMANENT_REASONS:
        return {"state": "failed", "attempts": attempts, "next_try": None, "sent_at": None, "error": reason}
    # min() before the power: past the cap the exponent only grows, and a float power overflows near 2 ** 1024.
    wait = RETRY_MAX_SECONDS if attempts > 16 else min(RETRY_FIRST_SECONDS * 2 ** (attempts - 1), RETRY_MAX_SECONDS)
    return {"state": "retrying", "attempts": attempts, "next_try": now + wait, "sent_at": None, "error": reason}


def push_text(session: str | None, run_id: str, wake: Mapping[str, Any], now: float) -> tuple[str, str]:
    """The push: pointers only (notify.py § WHAT MAY GO IN A MESSAGE). The reason is the bridge's own words."""
    minutes = int((now - float(wake["since"])) // 60)
    n = wake["events"]
    who = session or "no coordinator session"
    return STALLED, f"{who} ({run_id}): {n} event{'s' if n != 1 else ''} unheard {minutes}m: {wake['reason']}"


def row_view(episode: Mapping[str, Any] | None, wake: Mapping[str, Any] | None) -> dict | None:
    """The `/snapshot` lead row's `stalled` and `/lead/state`'s: None while no episode is open."""
    if not episode or wake is None:
        return None
    page = episode.get("page") or {}
    return {
        "since": episode["since"],
        "opened_at": episode["opened_at"],
        "events": wake["events"],
        "reason": wake["reason"],
        "paged": page.get("state") or "due",
        "page_error": page.get("error"),
    }


def _number(value: object) -> bool:
    """A time or a count as this module writes one: a real, finite, non-negative number. NaN and Infinity parse as
    JSON numbers here, and `next_try: Infinity` would never page; a negative count would retry every tick."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def record_problem(record: object) -> str | None:
    """Why a stored record is not one `advance` and `paged` can read, or None. What the book holds is only what
    this module wrote, but the file is on disk, and one record the watcher cannot read would raise on every tick."""
    if not isinstance(record, dict):
        return "not an object"
    if record.get("free_since") is not None and not _number(record["free_since"]):
        return "free_since is not a time"
    episode = record.get("episode")
    if episode is None:
        return None
    if not isinstance(episode, dict):
        return "episode is not an object"
    for key in ("opened_at", "since"):
        if not _number(episode.get(key)):
            return f"episode {key} is not a time"
    event = episode.get("event")
    if not isinstance(event, int) or isinstance(event, bool) or event < 0:
        return "episode event is not an event id"
    page = episode.get("page")
    if not isinstance(page, dict) or page.get("state") not in PAGE_STATES:
        return "episode page has no known state"
    attempts = page.get("attempts")
    if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 0:
        return "episode page attempts is not a count"
    for key in ("next_try", "sent_at"):
        if page.get(key) is not None and not _number(page[key]):
            return f"episode page {key} is not a time"
    if page.get("error") is not None and not isinstance(page["error"], str):
        return "episode page error is not text"
    return None


class StallBook:
    """Each open run's episode record, persisted so a restart neither pages twice nor forgets a retry.

    `path` None keeps it in memory only. A file that cannot be read starts empty: the worst that costs is one
    repeated push for an episode that was open, never a missed one."""

    def __init__(self, path: Path | None, *, log: Callable[[str], None] = print) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._records: dict[str, dict] = {}
        if path is not None and path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                runs = loaded.get("runs") if isinstance(loaded, dict) else None
                for run_id, record in (runs if isinstance(runs, dict) else {}).items():
                    why = record_problem(record)
                    if why is None:
                        self._records[str(run_id)] = record
                    else:  # one bad record costs its run one repeated page at worst, never the other runs' ticks
                        log(f"lead stall: dropped {run_id}'s record from {path.name}: {why}")
            except (OSError, ValueError) as err:
                log(f"lead stall: {path.name} unreadable ({err}): starting empty")

    def get(self, run_id: str) -> dict | None:
        with self._lock:
            record = self._records.get(run_id)
            return json.loads(json.dumps(record)) if record is not None else None

    def put(self, run_id: str, record: Mapping[str, Any] | None) -> None:
        with self._lock:
            before = self._records.get(run_id)
            if record is None:
                self._records.pop(run_id, None)
            else:
                self._records[run_id] = dict(record)
            if self._records.get(run_id) != before:
                self._persist_locked()

    def keep_only(self, run_ids: Iterable[str]) -> None:
        """Forget every run not named: an ended run's episode ends with it."""
        keep = set(run_ids)
        with self._lock:
            gone = [k for k in self._records if k not in keep]
            for key in gone:
                del self._records[key]
            if gone:
                self._persist_locked()

    def _persist_locked(self) -> None:
        if self._path is None:
            return
        text = json.dumps({"version": 1, "runs": self._records}, indent=1, sort_keys=True)
        atomic_write(self._path, text, "the LEAD stall episodes")


def environ_threshold(log: Callable[[str], None] = print) -> float:
    """`stall_seconds` of this process's environment, its warning logged once."""
    seconds, warning = stall_seconds(os.environ)
    if warning:
        log(f"lead stall: {warning}")
    return seconds
