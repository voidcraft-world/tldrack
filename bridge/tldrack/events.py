"""Server-Sent Events broker for the status listener (GET /events).

Queue-per-client so broadcasters NEVER touch sockets: a hook POST formats the
event once and drops it on every client's queue; each SSE handler thread owns
its own wfile and drains its own queue. A wedged client can therefore never
block a hook report, and no per-client write lock exists. The queue.get
timeout doubles as the heartbeat scheduler — no timer thread.

Dead clients reap themselves: the next heartbeat/event write in the client's
OWN handler thread raises (BrokenPipe/ConnectionReset/OSError) and its
`finally: unregister` runs. Worst-case zombie lifetime ≈ two heartbeats (the
first write to a dead socket can land in the OS buffer). Handler threads are
daemons (ThreadingHTTPServer.daemon_threads), so lingering SSE loops cannot
block bridge shutdown — teardown is plain process exit.
"""

from __future__ import annotations

import json
import queue
import secrets
import threading
import time
from collections.abc import Callable

HEARTBEAT_SECONDS = 15.0
MAX_SSE_CLIENTS = 16
# SSE comment line — keeps intermediaries/clients aware the stream is alive.
HEARTBEAT_CHUNK = b": ping\n\n"


def format_sse_event(event: str, data: dict) -> bytes:
    """One SSE frame: event name + a single data line. json.dumps escapes
    newlines inside strings, so the payload can never break the framing."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


class ClientHandle:
    """One connected SSE client. maxsize bounds memory if a client stalls;
    overflow drops the OLDEST chunk (see EventBroker.broadcast)."""

    def __init__(self) -> None:
        self.chunks: queue.Queue[bytes] = queue.Queue(maxsize=32)


class EventBroker:
    def __init__(self, max_clients: int = MAX_SSE_CLIENTS) -> None:
        self._lock = threading.Lock()
        self._max_clients = max_clients
        self._clients: list[ClientHandle] = []

    def register(self) -> ClientHandle | None:
        """New client handle, or None at the cap (handler answers 503)."""
        with self._lock:
            if len(self._clients) >= self._max_clients:
                return None
            handle = ClientHandle()
            self._clients.append(handle)
            return handle

    def unregister(self, handle: ClientHandle) -> None:
        with self._lock:
            try:
                self._clients.remove(handle)
            except ValueError:
                pass  # double-unregister is harmless

    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def broadcast(self, event: str, data: dict, *, evict: bool = True) -> None:
        """Format once, enqueue everywhere. On a full queue drop the oldest
        chunk first — snapshot events are full-state, so newest wins. `evict=False`
        drops this one instead: for an event its client can recover (`ChangeHints`)."""
        chunk = format_sse_event(event, data)
        with self._lock:
            clients = list(self._clients)
        for handle in clients:
            try:
                handle.chunks.put_nowait(chunk)
            except queue.Full:
                if not evict:
                    continue
                try:
                    handle.chunks.get_nowait()
                except queue.Empty:
                    pass
                try:
                    handle.chunks.put_nowait(chunk)
                except queue.Full:
                    pass  # racing producers — the client is drowning anyway


#: What a `changed` hint can be about: one word for each answer a page re-reads. Twin of `schemas/src/rack-events.ts`
#: `CHANGE_DOMAINS`, pinned by `schemas/tests/twins.test.ts`.
CHANGE_DOMAINS = ("plans", "lead", "worktree", "playbooks")


class ChangeHints:
    """The `changed` event: "what `domain` answers is not what it was, read it again".

        event: changed
        data: {"domain": "plans", "epoch": "5f0c…", "rev": 12}

    A HINT CARRIES NO CONTENT, only which answer to re-read. The read goes through its own guarded route, so nothing private
    is on the stream, and a hint is never proof that anything happened.

    IT MAY BE LOST, AND THE LOSS IS FOUND. A stalled client's queue is full, a laptop sleeps, a proxy drops the line. So each
    domain counts its changes in `rev`, and `/snapshot` carries the counts (`changes`): a client that reads a higher one
    than it knew missed a hint, and reads the domain then. That is the stream's first frame after a reconnect, every pushed
    frame, and every poll. Being recoverable, a hint gives way on a full queue: it never pushes out a `command`, which is not.

    `epoch` IS ONE LIFE OF THE BRIDGE. The counts start at 0 in each, so a rev says nothing without it, and another epoch
    means "you may have missed anything". It is random, not `/update`'s `boot_id`: that is a pid and a second, and a restart
    in place keeps the pid. Two epochs are only ever compared for being the same, since a clock can be set back.

    THE ORDER THAT MAKES IT TRUE: commit, then `changed`. A read that begins after rev N was heard sees every change up to
    N, also when two threads' hints cross on the way: the lower one's change was committed before the higher was counted.

    A REV IS NOT A ROUTE'S OWN REVISION, and the two are never compared. A route may let a page say which answer it holds
    (`?known=`): that is about content, and says whether what came is new. A rev says only WHEN to read. So a page answers a
    hint with a read that carries the revision of its last ANSWER, never the hint's rev, and "unchanged" is a whole answer
    to it. This asks one thing of the route: its revision has moved before `changed` is called. One that is worked out from
    what is stored has. A stamp kept beside it must be set first, or that read is told "unchanged" of the very change.

    ADVERTISED MEANS COMPLETE. `advertise(domain)` is called once every way that domain's answer can change calls `changed`,
    and only then is its count in `/snapshot`. A page may rest a poll on an advertised domain and on no other: with one
    silent writer left, a count that did not move would be a lie. A hint of a domain not advertised yet is still sent, and
    still worth a read."""

    def __init__(self, broker: EventBroker, *, epoch: str | None = None) -> None:
        self._broker = broker
        self._lock = threading.Lock()
        self._revs = dict.fromkeys(CHANGE_DOMAINS, 0)
        self._advertised: set[str] = set()
        self.epoch = epoch or secrets.token_hex(8)

    def advertise(self, domain: str) -> None:
        self._known(domain)
        with self._lock:
            self._advertised.add(domain)

    def changed(self, domain: str) -> None:
        """Call it AFTER the commit, and only when something changed. Never waits for a client."""
        self._known(domain)
        with self._lock:
            self._revs[domain] += 1
            rev = self._revs[domain]
        self._broker.broadcast("changed", {"domain": domain, "epoch": self.epoch, "rev": rev}, evict=False)

    def as_wire(self) -> dict:
        """`/snapshot`'s `changes`."""
        with self._lock:
            return {"epoch": self.epoch, "revs": {name: rev for name, rev in self._revs.items() if name in self._advertised}}

    @staticmethod
    def _known(domain: str) -> None:
        if domain not in CHANGE_DOMAINS:
            raise ValueError(f"no such change domain: {domain}")


class ChangeRelay:
    """`ChangeHints.changed` for the plugins, which are built before the handler that owns the hints (`plugin_context.py`
    `changed`). Unbound it drops the hint: no page is connected yet, and each one's first read sees the change."""

    def __init__(self) -> None:
        self._changed: Callable[[str], None] | None = None

    def bind(self, changed: Callable[[str], None]) -> None:
        self._changed = changed

    def __call__(self, domain: str) -> None:
        if self._changed is not None:
            self._changed(domain)


#: After a build the pusher rests this many times as long as the build took, so pushing holds a quarter of a core at most
#: however many sessions report. The bounds keep an idle machine's rack live and a swamped one's at two seconds.
REST_PER_BUILD = 3.0
REST_MIN_SECONDS = 0.1
REST_MAX_SECONDS = 2.0


def rest_after(build_seconds: float) -> float:
    return min(REST_MAX_SECONDS, max(REST_MIN_SECONDS, build_seconds * REST_PER_BUILD))


def _start_daemon(target: Callable[[], None]) -> None:
    threading.Thread(target=target, name="snapshot-push", daemon=True).start()


class SnapshotPush:
    """Build a full-state frame and broadcast it, one build at a time on a thread of its own. A push only asks: the caller
    answers its request at once, and every push raised during a build or the rest after it is met by the one build that
    follows, which reads everything each of them was raised for. Each caller used to build a frame itself, so twenty
    sessions reporting together were twenty builds side by side, each slowing the others and the answers behind them."""

    def __init__(
        self,
        broker: EventBroker,
        build: Callable[[], dict],
        *,
        start: Callable[[Callable[[], None]], None] = _start_daemon,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self._broker = broker
        self._build = build
        self._start = start
        self._sleep = sleep
        self._clock = clock
        self._log = log
        self._lock = threading.Lock()
        self._wanted = False
        self._running = False

    def push(self) -> None:
        """Ask for a frame holding everything written before this call. Never waits for it."""
        with self._lock:
            self._wanted = True
            if self._running:
                return
            self._running = True
        try:
            self._start(self._run)
        except RuntimeError as error:  # no thread to be had: the next push tries again
            with self._lock:
                self._running = False
            self._say(error)

    def _claim(self) -> bool:
        with self._lock:
            self._running, self._wanted = self._wanted, False
            return self._running

    def _run(self) -> None:
        while self._claim():
            began = self._clock()
            try:
                self._broker.broadcast("snapshot", self._build())
            except Exception as error:  # noqa: BLE001 — one failed frame must not end the pushes after it
                self._say(error)
            self._sleep(rest_after(self._clock() - began))

    def _say(self, error: Exception) -> None:
        if self._log is not None:
            self._log(f"  snapshot push failed: {type(error).__name__}: {error}")


def next_chunk(handle: ClientHandle, timeout: float = HEARTBEAT_SECONDS) -> bytes:
    """Next bytes for the client's socket: a queued event, or a heartbeat
    after `timeout` idle seconds. The handler loop is just
    write(next_chunk(...)) — everything above this line is socket-free."""
    try:
        return handle.chunks.get(timeout=timeout)
    except queue.Empty:
        return HEARTBEAT_CHUNK
