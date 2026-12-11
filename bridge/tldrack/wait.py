"""Blocking state rendezvous for `GET /wait` — pure parts.

Why this exists: the bridge already knows every session's state, but only ever
*reported* it. Nothing could BLOCK until a session reached a state, so a script
(or a coordinating agent) that wanted to run after an agent went idle had to
busy-poll `/status` and invent its own debounce. Both of the tools in this space
independently grew the same primitive — Orca ships
`orca terminal wait --for tui-idle --timeout-ms N --json`, herdr ships a socket
`agent.wait` over idle/working/blocked/done — which is about as strong a signal
as design convergence gets.

Two guards make the difference between a useful primitive and a footgun:

  1. **Pin the occupant.** herdr's docs are explicit that `agent.wait` "pins the
     resolved pane occupant so a replacement cannot satisfy the wait". Without it,
     killing a wedged session and starting a fresh one under the same name
     instantly satisfies every waiter — they'd conclude the ORIGINAL work
     finished. tmux's `#{session_id}` (`$3`, `$7`…) is the right pin: it is unique
     per session for the life of the server and a recreated session gets a new one,
     where the *name* is deliberately reusable.

  2. **Always bounded.** A wedged agent must not be able to hold a caller open
     forever, so an absent/garbage timeout falls back to a default rather than
     meaning "wait indefinitely".

  3. **Capped together.** Every waiter holds a request thread for up to
     MAX_TIMEOUT_MS. `GET /wait` and `GET /wait-any` share MAX_WAITERS slots
     (`WaiterSlots`): taking one never blocks, a full house answers 503 at once,
     and a slot comes back on every exit, the client's disconnect included
     (`peer_closed`), so a caller that gave up stops costing a thread within a poll.

## Waiting for any of several sessions

`GET /wait-any?sessions=a,b,c` is the same wait over up to MAX_WAIT_SESSIONS
names, and `GET /wait` is its one-name case: both run `wait_for_any`, so the two
cannot drift. One request is one thread, and each poll reads ONE tmux listing for
every name (`list_session_ids`) plus a store lookup per name.

- **Pins.** Each name is pinned to its occupant from the first poll's listing,
  before any state is read; a name with no tmux presence then is unpinned
  (store-only, as for `/wait`).
- **Replacement** of any pinned name ends the wait: the caller's premise about
  that session is gone, and waiting on would hide it.
- **Ties.** Every name is classified against the same poll. When several resolve
  at once, a match outranks a replacement, then the order the caller named them
  decides. The answer lists every name's outcome in that poll, so a simultaneous
  result is never lost, only ranked.
- **Timeout** is the poll at or past the deadline with every name still waiting:
  `timed_out`, no winner, and each name's last state.
- **A tmux listing that cannot be read** (a hung server) leaves each pinned name
  waiting for that poll: it is evidence of nothing, neither a match nor a
  replacement.
"""

from __future__ import annotations

import re
import select
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from tldrack.snapshot import TMUX_FIELD_SEP

#: States a caller may wait for. `unknown` is includable on purpose — "the bridge
#: has lost track of this session" is a legitimate thing to wait for. A turn that
#: ends with background work running reads `background`, not `free`, so
#: `for=free` waits for the work too (agent_index.py § BACKGROUND WORK).
WAITABLE_STATES = ("busy", "background", "attention", "free", "unknown")

DEFAULT_TIMEOUT_MS = 60_000
MAX_TIMEOUT_MS = 600_000
#: Store re-read interval while blocked. The StatusStore is in-memory, so this is
#: a dict lookup under a lock — cheap enough that latency, not cost, sets it.
POLL_SECONDS = 0.1
#: Waiters held at once across `/wait` and `/wait-any`. Each is a request thread
#: parked for up to MAX_TIMEOUT_MS; the 33rd is told no (503) instead of queued.
MAX_WAITERS = 32
#: Names one `/wait-any` may watch. Each costs a store lookup per poll; the tmux
#: listing is shared, so this bounds the work, not the shell-outs.
MAX_WAIT_SESSIONS = 16

_SESSION_ID_RE = re.compile(r"^\$\d+$")

TMUX_SESSION_ID_FORMAT = TMUX_FIELD_SEP.join(("#{session_name}", "#{session_id}"))


def parse_wait_states(raw: str | None) -> set[str] | None:
    """Parse `for=` into a set of target states, or None if nothing is valid.

    Comma-separated so a caller can rendezvous on "stopped doing anything"
    (`for=free,attention`) without two requests racing each other. Returns None
    rather than a default: waiting for an unparseable state is a caller bug and
    should 400, unlike a malformed preview line count.
    """
    if not raw:
        return None
    wanted = {part.strip() for part in raw.split(",") if part.strip()}
    if not wanted or not wanted.issubset(WAITABLE_STATES):
        return None
    return wanted


def parse_timeout_ms(raw: str | None) -> int:
    """Requested timeout, clamped to (0, MAX_TIMEOUT_MS]. Garbage → default.

    Never returns 0/None: an unbounded wait would let one wedged agent pin a
    client (and a server thread) forever.
    """
    if raw is None:
        return DEFAULT_TIMEOUT_MS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_MS
    if value <= 0:
        return DEFAULT_TIMEOUT_MS
    return min(MAX_TIMEOUT_MS, value)


def parse_session_ids(output: str) -> dict[str, str]:
    """Parse `tmux list-sessions -F TMUX_SESSION_ID_FORMAT` into name → id.

    Ids look like `$0`, `$7`; anything else is dropped rather than trusted.
    """
    result: dict[str, str] = {}
    for line in output.splitlines():
        fields = line.split(TMUX_FIELD_SEP, 1)
        if len(fields) != 2:
            continue
        name, session_id = fields
        if not _SESSION_ID_RE.fullmatch(session_id):
            continue
        result[name] = session_id
    return result


def list_session_ids() -> dict[str, str] | None:
    """Every live tmux session's `#{session_id}`, by name: the occupant pins, in ONE `tmux` call.

    One listing serves every name a wait holds (`wait_for_any`), so watching three sessions costs
    what watching one did. `{}` is a real answer, no server running: every session is gone. `None`
    means the listing could not be read this time (no tmux binary, or a hung server), which says
    nothing about any occupant, so `wait_for_any` neither pins on it nor reads it as a replacement.

    Enumerates and matches in Python rather than asking tmux for one session,
    because `-t` here takes a *pane* target: `-t =<name>` (the session-target
    form used by kill-session) returns an EMPTY string instead of erroring, which
    would silently disable the pin and turn this guard into a no-op. Measured on
    tmux 3.7b: `display-message -p -t '=vc_dbg' '#{session_id}'` → ``,
    `-t 'vc_dbg:'` → `$8`. An exact dict lookup has no such failure mode.
    """
    try:
        result = subprocess.run(
            ["tmux", "list-sessions", "-F", TMUX_SESSION_ID_FORMAT],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return {}  # no server running
    return parse_session_ids(result.stdout)


def wait_outcome(
    state: str,
    wanted: set[str],
    pinned_id: str | None,
    current_id: str | None,
) -> str:
    """Classify one poll: 'matched', 'replaced', or 'waiting'.

    `replaced` outranks `matched`: if the pinned session is gone, a same-named
    successor sitting in the wanted state must NOT be reported as success — that
    is precisely the false positive the pin exists to prevent.

    A pin of None means the session had no tmux presence when the wait began
    (store-only), so there is nothing to invalidate and only the state matters.
    """
    if pinned_id is not None and current_id != pinned_id:
        return "replaced"
    return "matched" if state in wanted else "waiting"


def parse_session_names(raw: str | None, valid: re.Pattern[str]) -> list[str] | None:
    """`sessions=` into the names to watch, in the caller's order, or None when it is unusable.

    Comma-separated, duplicates dropped where they first repeat (the order is the
    tie-break, so it is kept). None, a 400 at the route, when it is empty, names more
    than MAX_WAIT_SESSIONS or holds one name `valid` refuses: a name that can never
    exist would only wait out the timeout and look like a hung agent.
    """
    if not raw:
        return None
    names = list(dict.fromkeys(part.strip() for part in raw.split(",")))
    if not names or len(names) > MAX_WAIT_SESSIONS:
        return None
    if not all(valid.fullmatch(name) for name in names):
        return None
    return names


@dataclass(frozen=True)
class WaitResult:
    """One wait's answer: the deciding poll, name by name in the caller's order."""

    names: tuple[str, ...]
    states: tuple[str, ...]
    #: 'matched', 'replaced' or 'waiting' for each name, all from the same poll.
    outcomes: tuple[str, ...]
    #: Index of the name that decided the wait, or None on a timeout or a disconnect.
    winner: int | None
    timed_out: bool
    #: The client hung up mid-wait: nobody is left to answer.
    gone: bool
    waited_ms: int


def pick_winner(outcomes: Sequence[str]) -> int | None:
    """The name that decides a poll: the first match in the caller's order, else the first
    replacement, else None. The tie rule: owned by the module docstring."""
    for wanted in ("matched", "replaced"):
        for index, outcome in enumerate(outcomes):
            if outcome == wanted:
                return index
    return None


def wait_for_any(
    names: Sequence[str],
    wanted: set[str],
    timeout_ms: int,
    *,
    read_state: Callable[[str], str],
    list_ids: Callable[[], dict[str, str] | None] = list_session_ids,
    client_gone: Callable[[], bool] = lambda: False,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    poll_seconds: float = POLL_SECONDS,
) -> WaitResult:
    """Block until one of `names` reaches a wanted state, is replaced, or the timeout passes.

    Every semantic (pins, replacement, ties, timeout, an unreadable listing): owned by the
    module docstring. Each poll calls `list_ids` exactly once, whatever the number of names,
    and the first poll's listing is also the pin, so a wait that matches at once costs one
    listing. `client_gone` is asked between polls; a caller that hung up ends the wait.
    """
    started = clock()
    deadline = started + timeout_ms / 1000.0
    pins: list[str | None] | None = None
    while True:
        ids = list_ids()
        if pins is None:
            pins = [ids.get(name) if ids is not None else None for name in names]
        states = tuple(read_state(name) for name in names)
        outcomes = tuple(
            "waiting" if ids is None and pin is not None else wait_outcome(state, wanted, pin, (ids or {}).get(name))
            for name, state, pin in zip(names, states, pins, strict=True)
        )
        winner = pick_winner(outcomes)
        now = clock()
        timed_out = winner is None and now >= deadline
        if winner is not None or timed_out:
            return WaitResult(tuple(names), states, outcomes, winner, timed_out, False, round((now - started) * 1000))
        if client_gone():
            return WaitResult(tuple(names), states, outcomes, None, False, True, round((now - started) * 1000))
        sleep(min(poll_seconds, max(0.0, deadline - now)))


def peer_closed(sock: socket.socket) -> bool:
    """Whether the client on `sock` has hung up, asked without consuming a byte.

    A waiting request has read its whole request, so a readable socket means either an
    orderly close (`recv` peeks b"") or a reset; anything the client sent ahead stays
    unread and means it is still there. Never blocks: `select` with a zero timeout first.
    """
    try:
        readable, _, _ = select.select([sock], [], [], 0)
        if not readable:
            return False
        return sock.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


class WaiterSlots:
    """MAX_WAITERS slots shared by `/wait` and `/wait-any`; why: the module docstring's guard 3.

    `held()` never blocks: it yields False at once when every slot is taken, and gives a taken
    slot back however the block exits (an answer, a 400, a broken pipe, an exception).
    """

    def __init__(self, limit: int = MAX_WAITERS) -> None:
        self.limit = limit
        self._lock = threading.Lock()
        self._in_use = 0

    @property
    def in_use(self) -> int:
        with self._lock:
            return self._in_use

    @contextmanager
    def held(self) -> Iterator[bool]:
        with self._lock:
            taken = self._in_use < self.limit
            if taken:
                self._in_use += 1
        try:
            yield taken
        finally:
            if taken:
                with self._lock:
                    self._in_use -= 1
