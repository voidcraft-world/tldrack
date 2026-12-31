"""The operator's pauses: the sessions set aside to come back to later.

A rack holds sessions whose work is not finished and not wanted now: a thought
to resume in a few days. Left where it is, such a row sits among the working
ones and costs reading time on every look. A pause is the operator saying "not
now": the rack draws the session in a PAUSED band of its own, after COMPLETE,
folded by default (`ui/src/agent-rack/attention-rows.ts`). The session itself
is untouched: its tmux pane, its agent and its conversation stay exactly as
they were. A pause changes where a row is drawn, nothing else.

    {"version": 1, "sessions": {"vc-7": {"paused_at": 1791500000.0, "until": 1791759200.0}}}

`~/.local/state/tldrack/session-pauses.json` (env `TLDRACK_PAUSES_PATH`).
`until` is optional: absent, the pause holds until the operator resumes it.

── HOW A PAUSE ENDS ───────────────────────────────────────────────────────────
Three ways, and only these:

- the operator presses RESUME (`POST /session-pause` with `paused: false`);
- its `until` passes: the row reads as not paused from that moment. Nothing is
  deleted on a timer (cleanup is pressed, never scheduled): the spent entry is
  only read as over, and the next write drops it;
- a HUMAN prompt reaches the session (`resume_on_prompt`). Typing into a paused
  session is resuming it: a session that is working again is not set aside, and
  leaving the mark on would drop it back into PAUSED the moment its turn ends.
  A machine-typed line (a rack wake, a task notification: `attention.py`
  `prompt_origin`) is not the operator, and leaves the pause alone. Nor is a
  prompt the session scheduled for itself (`scheduled_prompts.py`).

── A PAUSE FOLLOWS THE CONVERSATION, NOT THE NAME ─────────────────────────────
Like a star (`stars.py`): a rename moves it, a spawn under a free name forgets
whatever an earlier occupant left, and a reboot is not a close, so `POST
/restore` brings the session back still paused. Unlike a star, a close DROPS
it: reopening a closed session is wanting it now, so it reopens unpaused.

── WHAT A PAUSE NEVER HIDES ───────────────────────────────────────────────────
A NEW ask (a question, a ⚠️, an answer to read) is drawn in NEEDS YOU, and a
turn that runs is drawn where working rows go: hiding either is how work gets
lost. Which band a family lands in: `ui/src/engine/terminal/paused-sessions.ts`.

New is the word that matters. A session is usually paused right after its turn
ended with work still open, so the ask on its row is the one the operator had
in front of them when they pressed. Letting that one hold the row in place made
the press do nothing (2026-12-26). `seen` names the sessions whose ask the
press answered: the paused one and its live descendants, less any still in a
turn, whose ending nobody has read yet. A name leaves `seen` when its session
stirs (`stirs`: a turn starts, or a dialog opens), because whatever it asks
after that is new. It is kept on disk, so a restart does not bring an answered
ask back, and it is keyed by name because the rename and the forget that move
the pause move it too.

The row fields are `paused`, a boolean on EVERY row of a bridge that has this
store (so a client draws the control only where the bridge can keep its
answer), `paused_until`, epoch seconds, only on a paused row whose pause
ends by itself, and `pause_seen: true` only on a row named by a `seen`.
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TypedDict

from tldrack import paths
from tldrack.session_state_file import SessionStateFile, parse_session_map, serialize_session_map
from tldrack.snapshot import SESSION_NAME_RE

PAUSES_FILE_VERSION = 1
PAUSES_FILE = "session-pauses.json"

#: The furthest a timed pause may reach. Past this, "until I resume it" says the same thing honestly.
MAX_PAUSE_SECONDS = 366 * 24 * 3600


class Pause(TypedDict, total=False):
    paused_at: float
    until: float
    #: Sessions whose ask was on screen at the press (§ WHAT A PAUSE NEVER HIDES). Absent when none.
    seen: list[str]


def resolve_pauses_path() -> Path:
    env_path = os.environ.get("TLDRACK_PAUSES_PATH")
    return Path(env_path) if env_path else paths.state_file(PAUSES_FILE)


def clean_time(value: object) -> float | None:
    """A positive, finite number of epoch seconds, or None. Pure."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


def clean_pause(value: object) -> Pause | None:
    """A stored pause, or None for anything that is not one. An unreadable `until` is dropped
    alone: the pause then holds until resumed, the safe reading of a damaged deadline. Pure."""
    if not isinstance(value, dict):
        return None
    paused_at = clean_time(value.get("paused_at"))
    if paused_at is None:
        return None
    pause: Pause = {"paused_at": paused_at}
    until = clean_time(value.get("until"))
    if until is not None:
        pause["until"] = until
    seen = value.get("seen")
    names = {name for name in seen if isinstance(name, str) and SESSION_NAME_RE.fullmatch(name)} if isinstance(seen, list) else ()
    if names:
        pause["seen"] = sorted(names)
    return pause


def stirs(previous: str | None, state: str) -> bool:
    """Does a write of `state` over `previous` make the session's next ask a new one? A turn runs, or
    a dialog opened (a background agent can open one with no turn). A dialog reported twice is one
    dialog. Pure."""
    return state == "busy" or (state == "attention" and previous != "attention")


def without_seen(pause: Pause, session: str) -> Pause:
    """`pause` with `session` out of its `seen`. Pure: a copy already handed out never changes."""
    kept = [name for name in pause.get("seen", []) if name != session]
    trimmed = pause.copy()
    trimmed.pop("seen", None)
    if kept:
        trimmed["seen"] = kept
    return trimmed


def is_active(pause: Pause, now: float) -> bool:
    """Does this pause still hold at `now`? Pure."""
    until = pause.get("until")
    return until is None or now < until


class SessionPauseStore(SessionStateFile[Pause]):
    """`session -> Pause`, persisted. Every method is thread-safe."""

    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time) -> None:
        super().__init__(
            path,
            parse=lambda text: parse_session_map(text, clean_pause),
            serialize=lambda entries: serialize_session_map(entries, PAUSES_FILE_VERSION),
            noun="pause",
            plural="pauses",
            file_stem="session-pauses",
        )
        self._clock = clock

    def active(self) -> dict[str, Pause]:
        """The pauses that hold now. A spent one is left out, never deleted here (§ HOW A PAUSE ENDS)."""
        now = self._clock()
        with self._lock:
            return {name: pause.copy() for name, pause in self._entries.items() if is_active(pause, now)}

    def check_until(self, until: object) -> str | None:
        """Why `until` cannot end a pause, or None when it can. None and absent mean "until resumed"."""
        if until is None:
            return None
        cleaned = clean_time(until)
        now = self._clock()
        if cleaned is None:
            return "until must be epoch seconds, or null"
        if cleaned <= now:
            return "until is already past"
        if cleaned > now + MAX_PAUSE_SECONDS:
            return "until is more than a year away"
        return None

    def set(self, session: str, paused: bool, until: float | None = None, seen: Iterable[str] = ()) -> bool:
        """Pause or resume a session; True when that changed what a row shows. Pausing a paused
        session keeps its first `paused_at` and takes the new `until` and `seen`. Spent pauses go
        here, on a write the operator made. `until` is checked by the caller (`check_until`)."""
        now = self._clock()
        with self._lock:
            before = self._entries.get(session)
            was_active = before is not None and is_active(before, now)
            spent = [name for name, pause in self._entries.items() if not is_active(pause, now)]
            for name in spent:
                del self._entries[name]
            if paused:
                entry: Pause = {"paused_at": before["paused_at"] if was_active and before else now}
                if until is not None:
                    entry["until"] = float(until)
                if names := sorted(set(seen)):
                    entry["seen"] = names
                changed = not was_active or before != entry
                self._entries[session] = entry
            else:
                changed = was_active
                self._entries.pop(session, None)
            if changed or spent:
                self._persist_locked()
            return changed

    def resume_on_prompt(self, session: str) -> bool:
        """A human prompt reached the session: its pause ends (§ HOW A PAUSE ENDS). True when one did."""
        now = self._clock()
        with self._lock:
            pause = self._entries.pop(session, None)
            if pause is None:
                return False
            self._persist_locked()
            return is_active(pause, now)

    def note_stir(self, session: str) -> bool:
        """The session stirred (`stirs`): no pause has seen what it asks next. True when one had.
        Called on every busy write, so it touches the disk only when a pause names the session."""
        with self._lock:
            if not self._unsee_locked(session):
                return False
            self._persist_locked()
            return True

    def rename(self, old: str, new: str) -> bool:
        """Move the pause, and the name inside every `seen`. An earlier `new` is gone from both."""
        with self._lock:
            stale = self._unsee_locked(new)
            holders = [name for name, pause in self._entries.items() if old in pause.get("seen", [])]
            for name in holders:
                pause = without_seen(self._entries[name], old)
                pause["seen"] = sorted([*pause.get("seen", []), new])
                self._entries[name] = pause
            entry = self._entries.pop(old, None)
            if entry is not None:
                self._entries[new] = entry
            if entry is not None or holders or stale:
                self._persist_locked()
            return entry is not None

    def forget(self, session: str) -> bool:
        """Drop the pause, and the name from every `seen`: a new session under it has shown nothing."""
        with self._lock:
            unseen = self._unsee_locked(session)
            dropped = self._entries.pop(session, None) is not None
            if dropped or unseen:
                self._persist_locked()
            return dropped

    def _unsee_locked(self, session: str) -> bool:
        holders = [name for name, pause in self._entries.items() if session in pause.get("seen", [])]
        for name in holders:
            self._entries[name] = without_seen(self._entries[name], session)
        return bool(holders)
