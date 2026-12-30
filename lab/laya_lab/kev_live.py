"""`laya-lab kev live`: the decision study's frozen Kev reads each agent turn as it finishes, and writes its answer beside Laya's.

What it is for, and the contract with the plugin that starts it: owned by `laya_bridge/kev_votes.py` (§ THE READER) — see
the note there. This is that reader. Nothing it writes reaches a mark, a cut, a label, a notification or `/decide`.

WHICH TURNS. The ledger's decisions exactly as they were served (`shadow.live_states`), from the moment the reader started.
It only ever reads the ledger, so a verdict neither waits for it nor knows of it. A turn that ended before it started, or
while it was paused, is skipped for good. So is one that a blind study holds. At most `QUEUE_MAX` turns wait, the newest,
and one is asked at a time.

KEV IS THE FROZEN ONE. Its voter, rule, cut and fingerprint come from `decision_shadow.read_finalists`, its checkpoint's
digest is checked before anything starts, and what the running server says of itself at every load. The p is
`decision_shadow.answers_of`'s. Anything else than what was frozen ends the reader with `EXIT_REFUSED`. Nothing is
downloaded (`kev_server.serve(offline=True)`).

IT GIVES WAY.
- To the live rack: no load and no question while a verdict is being answered or verdicts are slow (`latency.LivePressure`).
- To a lab job: it holds no gpu slot. When one is taken it stops Kev, also in the middle of a load, and stays `paused` until
  the job is over. A job waits for Kev's memory before it measures its own: owned by `infer.py` (KEV BESIDE LAYA) — see the
  note there.
- After `IDLE_S` with no turn it stops Kev (`asleep`). The next turn starts it again, as after a pause.
- With too little memory or disk it stays unloaded and says so. The turns that waited are dropped and a later turn is the next
  try, so there is one try a turn at most and never a loop. A Kev that crashed or stopped answering is treated the same way.

IT ENDS when its stdin closes, or on SIGTERM or SIGINT: Kev is stopped first, then it exits with 0. Killed outright, it
takes Kev along (`kev_server.WATCH`). One reader runs at a time (`READER_LOCK_NAME`), so a bridge that restarts never has two.

WHAT IT WRITES: `lab_files.kev_live_row` lines and `lab_files.kev_live_status`. Ids, names and numbers only, here and on
stderr: never a turn's text.

Exit 0 it was ended · 1 it could not go on · 3 what is on this machine is not what was frozen: starting it again changes nothing.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import signal
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import FrameType
from typing import Any

from laya_lab import siblings  # noqa: F401  (puts laya_bridge on sys.path)
from laya_lab import data, decision_shadow, decisions, infer, kev_server, latency, lease, machine_usage, shadow
from laya_lab import decision_voters as voters
from laya_lab import open_work_data as source
from laya_bridge import files, kev_votes, lab_files, paths, rows

FAILED = 1
#: Seconds between two looks at the ledger and the gpu slot. A look at each is one system call or two.
POLL_S = 0.5
QUEUE_MAX = 4
#: As long as laya-serve waits.
IDLE_S = paths.IDLE_STOP_SECONDS
#: An answer takes about a second. One that takes this long is given up, so that a lab job never waits long for a stuck Kev
#: (`infer.KEV_LEAVES_S`).
ANSWER_S = 20.0
#: So many failed answers in a row and Kev is stopped. One is that turn's.
STRIKES = decision_shadow.STRIKES
#: A row may reach the ledger a little after one with a later time: how far back a look reads again.
OVERLAP = timedelta(seconds=60)
#: The pair file is cut to `KEEP_BYTES` when a row would take it past `WRITE_BYTES`, so it is not rewritten at every turn.
WRITE_BYTES = lab_files.KEV_LIVE_CAP_BYTES * 3 // 4
KEEP_BYTES = lab_files.KEV_LIVE_CAP_BYTES // 2
READER_LOCK_NAME = "kev-live-reader.lock"
#: How long a reader waits for the one before it, which is stopping its Kev.
READER_WAIT_S = 30.0
SURFACE = decision_shadow.SURFACE

Say = Callable[[str], None]


class Ended(BaseException):
    """The reader was told to end while it waited for something. No `except Exception` keeps it."""


class SlotTaken(Exception):
    """A lab job has the gpu, or is about to."""


class Refused(Exception):
    """What is here is not what was frozen."""


def say(line: str) -> None:
    with contextlib.suppress(OSError, ValueError):  # whoever read stderr may be gone
        print(f"[laya-lab] kev live: {line}", file=sys.stderr, flush=True)


# ── being told to end ─────────────────────────────────────────────────────────


class Ending:
    """Whether to end. A wait inside `interruptible` is cut short by `Ended`; anywhere else the main loop sees `told`, so
    stopping Kev or writing a row is never cut in half."""

    def __init__(self) -> None:
        self.told = threading.Event()
        self._cut = False

    def on_signal(self, _number: int, _frame: FrameType | None) -> None:
        self.told.set()
        if self._cut:
            self._cut = False  # once: what then cleans up is not cut short
            raise Ended

    @contextlib.contextmanager
    def interruptible(self) -> Iterator[None]:
        self._cut = True
        try:
            if self.told.is_set():
                raise Ended
            yield
        finally:
            self._cut = False

    def watch_stdin(self, fd: int = 0) -> None:
        """Ends the reader once `fd` closes. The signal goes to the main thread, because only there does it cut a wait."""
        main = threading.main_thread().ident
        assert main is not None

        def watch() -> None:
            with contextlib.suppress(OSError):
                while os.read(fd, 4096):
                    pass
            signal.pthread_kill(main, signal.SIGTERM)

        threading.Thread(target=watch, daemon=True).start()


# ── the frozen Kev ────────────────────────────────────────────────────────────


def frozen_kev(base: Path) -> tuple[decision_shadow.Finalist, decision_shadow.FrozenVoter]:
    """`kev_votes.FINALIST` and its one voter, its checkpoint checked. `Refused` when they are not here as frozen."""
    try:
        frozen = decision_shadow.read_finalists(base, kev_votes.FINALISTS_ID)
    except (OSError, ValueError) as error:
        raise Refused(infer.why_line(error)) from None
    finalist = next((each for each in frozen.finalists if each.name == kev_votes.FINALIST), None)
    if finalist is None:
        raise Refused(f"the frozen finalists have no {kev_votes.FINALIST}")
    read = [voter for voter in frozen.voters if voter.name in finalist.voters]
    if len(read) != 1 or read[0].entry["kind"] != "kev":
        raise Refused(f"{finalist.name} is not one Kev")
    if frozen.question_version != decisions.WORK.question_version:
        raise Refused(f"{finalist.name} was frozen on question version {frozen.question_version}, and the rack asks another")
    require_checkpoint(base, read[0])
    return finalist, read[0]


def require_checkpoint(base: Path, voter: decision_shadow.FrozenVoter) -> None:
    if "folder" not in voter.entry:
        return  # a released size: its commit is in the name it is served by
    try:
        found = voters.folder_digest(base / voter.entry["folder"])
    except (OSError, ValueError):
        raise Refused("Kev's checkpoint is missing or does not read") from None
    if found != voter.identity["revision"]:
        raise Refused("Kev's checkpoint is not the one that was frozen")


# ── the files ─────────────────────────────────────────────────────────────


def write_status(base: Path, state: str, why: str | None, memory_bytes: int | None) -> None:
    found = lab_files.kev_live_status(state=state, why=why, memory_bytes=memory_bytes, pid=os.getpid(), at=rows.utc_stamp(None))
    path = paths.kev_live_status_path(base)
    with contextlib.suppress(OSError):  # a full disk: the next change says it
        data.make_private_dirs(path.parent)
        files.replace_whole(path, (json.dumps(found) + "\n").encode("utf-8"))


def _order(row: dict[str, Any]) -> tuple[str, ...]:
    return row["at"], row["decision_id"]


def save(base: Path, row: dict[str, Any]) -> None:
    """Appends one pair, dropping the oldest when the file is full. ValueError for a file its reader refuses: it is left as
    it is."""
    path = paths.kev_live_path(base)
    line = data.jsonl_line(row).encode("utf-8")
    data.make_private_dirs(path.parent)
    stamp = files.stamp_of(path)
    if stamp is None or stamp[2] + len(line) <= WRITE_BYTES:
        files.append_line(path, line)
        return
    held, code = lab_files.read_kev_live(base)
    if code != files.OK:
        raise ValueError(f"{path.name} is {code}")
    shadow.write_newest(path, [*held, row], KEEP_BYTES, _order)


# ── the reader ────────────────────────────────────────────────────────────────


class Reader:
    """One `tick` is one look around and at most one answer. `run` calls it until it is told to end."""

    def __init__(self, base: Path, ending: Ending, *, clock: Callable[[], float] = time.monotonic, say: Say = say) -> None:
        self.base, self.ending, self.clock, self.say = base, ending, clock, say
        self.pressure = latency.LivePressure(base)
        self.client: voters.Kev | None = None
        self.state, self.why = "", None  # type: tuple[str, str | None]
        #: Load without a turn to ask about: once, at the start, so that a Kev that cannot run says so at once.
        self.wake = True
        self.strikes = 0
        self.last_turn = clock()
        self.queue: deque[shadow.LiveState] = deque(maxlen=QUEUE_MAX)
        self._ledger = base / paths.LEDGER_DIRNAME / f"{SURFACE}.jsonl"
        self._stamp: files.Stamp | None = None
        self._since = self._floor = datetime.now(timezone.utc)
        self._seen: set[str] = set()
        #: Why no turn can be read although turns end, None while they can.
        self._unread: str | None = None
        self.skip()  # a turn of this very second that was there already
        self.tell("starting")
        self.finalist, self.voter = frozen_kev(base)

    # ── what it says ──

    def tell(self, state: str, why: str | None = None) -> None:
        """Says what it is doing, in the status file and once on stderr."""
        why = why or (self._unread if state in ("on", "asleep") else None)
        if (state, why) != (self.state, self.why):
            self.state, self.why = state, why
            self.say(state + (f": {why}" if why else ""))
        write_status(self.base, state, why, self.memory())

    def memory(self) -> int | None:
        """What Kev holds, in bytes. None while it loads: nobody knows yet."""
        if self.client is None:
            return None if self.state == "starting" else 0
        used = machine_usage.usage_of(self.client.pids())
        return None if used is None else int(used.memory_mb * machine_usage.MB)

    # ── which turns ──

    def take_in(self) -> None:
        """Puts the turns that ended since the last look in the queue. Costs one `lstat` when the ledger has not moved."""
        stamp = files.stamp_of(self._ledger)
        if stamp == self._stamp:
            return
        self._stamp = stamp  # read before the rows: one written in between moves it again
        found, skipped = shadow.live_states(self.base, decisions.WORK, rows.utc_stamp(self._since))
        for live in found:
            if live.decision_id not in self._seen:
                self._seen.add(live.decision_id)
                self.queue.append(live)
        self._unread = "Laya is asked another question than Kev was frozen on" if skipped["question_changed"] else None
        self._since = max(self._floor, datetime.now(timezone.utc) - OVERLAP)
        since = rows.utc_stamp(self._since)
        self._seen = {live.decision_id for live in found if live.at >= since}
        if self.state in ("on", "asleep") and self.why != self._unread:
            self.tell(self.state)

    def skip(self) -> None:
        """Drops every turn that ended until now."""
        self.take_in()
        self.queue.clear()

    # ── Kev ──

    @contextlib.contextmanager
    def beside(self, _gb: float, _name: str) -> Iterator[None]:
        """What Kev holds in place of the gpu slot (the module note, IT GIVES WAY). The lock first, then the look."""
        try:
            lock = infer.FileLock.take(self.base / infer.KEV_LOCK_NAME, "Kev beside Laya", wait_s=0.0)
        except lease.LeaseRefused:  # a job that has just taken the slot is looking whether Kev is gone
            raise SlotTaken from None
        try:
            self.give_way()
            yield
        finally:
            lock.release()

    def give_way(self) -> None:
        if infer.gpu_is_taken(self.base):
            raise SlotTaken

    def load(self) -> bool:
        """Starts Kev and checks that it is the frozen one. False when that must wait for a later turn. `Refused` when it is
        another one."""
        self.wake = False
        self.tell("starting")
        try:
            with self.ending.interruptible():
                self.client = voters.Kev(
                    self.voter.entry, self.base, say=self.say, slot=self.beside, offline=True, waiting=self.give_way
                )
        except SlotTaken:
            self.pause()
            return False
        except kev_server.ShortOfMemory as error:
            self.wait_for_a_turn("short_of_memory", infer.why_line(error))
            return False
        except kev_server.ShortOfDisk as error:
            self.wait_for_a_turn("failed", infer.why_line(error))
            return False
        except kev_server.KevRefused as error:
            raise Refused(infer.why_line(error)) from None
        except (kev_server.KevError, OSError, ValueError, files.SourceError, http.client.HTTPException) as error:
            require_checkpoint(self.base, self.voter)
            self.wait_for_a_turn("failed", infer.why_line(error))
            return False
        try:
            self.voter.require_same(self.client.identity(decision_shadow.DATASET, self.voter.questions))
        except ValueError as error:
            self.unload()
            raise Refused(f"Kev: {infer.why_line(error)}") from None
        self.client.router.timeout = ANSWER_S
        self.strikes, self.last_turn = 0, self.clock()
        return True

    def unload(self) -> None:
        """Stops Kev and waits until it is gone."""
        client, self.client = self.client, None
        if client is not None:
            client.close()

    def wait_for_a_turn(self, state: str, why: str) -> None:
        """Unloaded, and the turns that waited are dropped, so that the next try is a later turn's."""
        self.unload()
        self.queue.clear()
        self.tell(state, why)

    def pause(self) -> None:
        self.unload()
        self.skip()
        self.wake = False
        if self.state != "paused":
            self.tell("paused")

    # ── one turn ──

    def held_by_study(self, live: shadow.LiveState) -> bool:
        """True too when nobody can say what the blind study holds."""
        try:
            return live.key in source.require_study(self.base, SURFACE).held
        except SystemExit:
            self.say("the blind study cannot be read, so this turn is left out")
            return True

    def answer(self, live: shadow.LiveState) -> None:
        """Asks Kev about one turn and writes the pair."""
        assert self.client is not None
        self.last_turn = self.clock()
        began = time.perf_counter()
        try:
            with self.ending.interruptible():
                said = decision_shadow.reply_of(self.client, self.voter, live)
        except (ValueError, OSError, http.client.HTTPException):  # said without its words: a reply may quote what it was sent
            self.strikes += 1
            if self.strikes >= STRIKES:
                self.wait_for_a_turn("failed", f"Kev did not answer {STRIKES} turns in a row")
            else:
                self.say("Kev did not answer one turn")
            return
        ms = round((time.perf_counter() - began) * 1000)
        self.strikes = 0
        [p] = decision_shadow.answers_of(self.finalist, {self.voter.name: {name: [value] for name, value in said.items()}})
        pair = decision_shadow.pair_of(self.finalist, live, p, rows.utc_stamp(None))
        try:
            save(self.base, lab_files.kev_live_row(ms=ms, **pair))
        except (OSError, ValueError, files.SourceError) as error:
            self.tell("failed", f"Kev's answer could not be saved: {infer.why_line(error)}")
            return
        self.tell("on")

    def tick(self) -> None:
        if infer.gpu_is_taken(self.base):
            self.pause()
            return
        if self.state == "paused":
            self.skip()
            self.tell("asleep")
            return
        if self.client is not None and self.client.server.proc.poll() is not None:
            self.wait_for_a_turn("failed", "Kev ended by itself")
        self.take_in()
        if (self.queue or self.wake) and self.pressure() is None:
            if self.client is None:
                if self.load():
                    self.tell("on")
                return  # a look around first: the load took seconds
            live = self.queue.popleft()
            if not self.held_by_study(live):
                self.answer(live)
        elif self.client is not None and self.clock() - self.last_turn >= IDLE_S:
            self.unload()
            self.tell("asleep")


def run(base: Path) -> int:
    """The reader, until it is told to end. The module note owns the exit codes."""
    ending = Ending()
    before = {number: signal.signal(number, ending.on_signal) for number in (signal.SIGTERM, signal.SIGINT)}
    ending.watch_stdin()
    reader: Reader | None = None
    lock: infer.FileLock | None = None
    try:
        with ending.interruptible():
            lock = infer.FileLock.take(base / READER_LOCK_NAME, "laya-lab kev live", wait_s=READER_WAIT_S)
            reader = Reader(base, ending)
        while not ending.told.wait(POLL_S):
            reader.tick()
        return 0
    except Ended:
        return 0
    except Refused as error:
        write_status(base, "failed", str(error), 0)  # `load` has stopped a Kev that is not the frozen one
        say(f"refused: {error}")
        return kev_votes.EXIT_REFUSED
    except (lease.LeaseRefused, OSError, files.SourceError) as error:
        say(f"stopped: {infer.why_line(error)}")
        return FAILED
    finally:
        if reader is not None:
            reader.unload()
        if lock is not None:
            lock.release()
        for number, handler in before.items():
            signal.signal(number, handler)
