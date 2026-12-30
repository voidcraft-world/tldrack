"""`laya-lab kev live`: the decision study's frozen Kev answers the agent turns that finished, in short batches, and writes its
answers beside Laya's.

What it is for, and the contract with the plugin that starts it: owned by `laya_bridge/kev_votes.py` (§ THE READER) — see
the note there. This is that reader. Nothing it writes reaches a mark, a cut, a label, a notification or `/decide`, so no
turn is urgent and Kev is in memory only while it answers.

WHICH TURNS WAIT. The ledger is the queue: every decision that ended since the switch went on (`votes.asks`), exactly as it was
served (`shadow.live_states`), that has no row of this Kev yet. So a restart, a lab job, a crash or a sleep loses no turn, and
none is answered twice. The reader only ever reads the ledger: a verdict neither waits for it nor knows of it.
- A turn that a blind study holds is in no count and is never asked. Nor is any while nobody can say what the study holds.
- The ledger drops its oldest text (`ledger.py`: retention). A turn that still waited is `dropped`: counted, and gone.
- The answers' file drops its oldest rows too. Once it may have (`_forgot`), a turn from before its oldest row counts as
  answered, or it would be answered again and again.
- A turn Kev gave no answer to is asked once more in a later batch, and then left out until the reader starts again (`TRIES`).

WHEN A BATCH STARTS. `BATCH_TURNS` turns wait, or the oldest has waited `BATCH_WAIT`, and the Mac has room (`no_room`). Kev
loads, answers every turn that waits, oldest first, and is stopped at once.

ROOM. The limits, from this rack's own Mac (12 cores, 36 GB), which often runs at a load of 20 to 30 with 9 of its 10 GB of
swap in use. Read every 10 seconds for 13 minutes on 2026-12-30, with other agents at work:
- *Free memory* (`machine_usage.py` owns what is free) of `NEED_GB`. Kev holds 3.4 GB at the longest texts and `PEAK_GB` for
  a moment. The kernel warned of memory pressure at 3.8 to 4.8 GB free, so 8 GB leaves the Mac just clear of that with Kev in
  it. It went from 3.8 to 16.7 GB and was at 8 or more in three looks of four: a full Mac waits, and does get its turn. The
  kernel's own "available" never read under 13.9 GB: by it no Mac is ever full.
- *Memory pressure* that is normal. It mostly was with 4 GB free as well, so it never stands in for the limit above.
- *Load* of at most `LOAD_MAX` per core, 18 here. It went from 7 to 25 and was under 18 in two looks of three, so this finds
  the gaps between two rushes. A batch costs some 7 seconds of processor time: this limit is a courtesy, and it lapses once
  the oldest turn has waited `LOAD_LAPSES`. The memory limits never lapse.
- *The disk* `kev_server.py` asks for, no lab job on the gpu, and no live verdict that is being answered or slow
  (`latency.LivePressure`).

IT GIVES WAY between two turns of a batch, and carries on later with those that are left.
- To a lab job: it holds no gpu slot. When one is taken it stops Kev, also in the middle of a load. A job waits for Kev's
  memory before it measures its own: owned by `infer.py` (KEV BESIDE LAYA) — see the note there.
- To the live rack: it asks nothing while a verdict is being answered or verdicts are slow, and past `GIVE_WAY_S` of that it
  stops Kev.
- To a Mac that runs short of memory: it stops Kev, and looks again after `SHORT_S`, since Kev may have been what was too much.

A KEV THAT DOES NOT LOAD, crashes or stops answering is tried again after each of `AGAIN_S`. One failure more with no answer in
between ends the reader with `EXIT_REFUSED`, and the status says `failed` and why. The turns keep waiting in the ledger.

KEV IS THE FROZEN ONE. Its voter, rule, cut and fingerprint come from `decision_shadow.read_finalists`, its checkpoint's
digest is checked before anything starts, and what the running server says of itself at every load. The p is
`decision_shadow.answers_of`'s. Anything else than what was frozen ends the reader with `EXIT_REFUSED`. Nothing is
downloaded (`kev_server.serve(offline=True)`), and what is missing is said at the start, not at the first batch.

IT ENDS when its stdin closes, or on SIGTERM or SIGINT: Kev is stopped first, then it exits with 0. Killed outright, it
takes Kev along (`kev_server.WATCH`). One reader runs at a time (`READER_LOCK_NAME`), so a bridge that restarts never has two.

WHAT IT WRITES: `lab_files.kev_live_row` lines and `lab_files.voter_status`, which says how many turns wait and what for. Ids,
names and numbers only, here and on stderr: never a turn's text. `dropped` is carried over a restart from the last status.

Exit 0 it was ended · 1 it could not go on · 3 what is on this machine is not what was frozen, or Kev keeps failing: starting it
again changes nothing.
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
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import FrameType
from typing import Any

from laya_lab import siblings  # noqa: F401  (puts laya_bridge on sys.path)
from laya_lab import data, decision_shadow, decisions, infer, kev_server, latency, lease, machine_usage, shadow
from laya_lab import decision_voters as voters
from laya_lab import open_work_data as source
from laya_bridge import files, kev_votes, lab_files, ledger, paths, rows, votes

FAILED = 1
BATCH_TURNS = 50
BATCH_WAIT = timedelta(hours=2)
#: The most Kev ever held here, at the longest texts the rack sends (lab/README.md § Kev beside Laya).
PEAK_GB = 4.6
#: This and the next: the module note, ROOM.
NEED_GB = PEAK_GB + 3.4
LOAD_MAX = 1.5
LOAD_LAPSES = timedelta(hours=6)
#: Seconds between two looks at the ledger and the Mac while Kev is not in memory. A turn waits for hours, so this is slow.
LOOK_S = 15.0
#: The same while Kev is in memory and something else goes first.
POLL_S = 0.5
GIVE_WAY_S = 30.0
SHORT_S = 600.0
#: The wait after each failure in a row.
AGAIN_S = (600.0, 1800.0, 7200.0)
#: How often one turn is asked by one reader.
TRIES = 2
#: An answer takes about a second. One that takes this long is given up, so that a lab job never waits long for a stuck Kev
#: (`infer.KEV_LEAVES_S`).
ANSWER_S = 20.0
#: So many failed answers in a row are Kev's failure. One is that turn's.
STRIKES = decision_shadow.STRIKES
#: More than one row of the answers' file takes.
ROW_BYTES = 2048
#: How far back a look asks whether the rack still puts the question Kev was frozen on.
RECENT = timedelta(hours=1)
READER_LOCK_NAME = "kev-live-reader.lock"
#: How long a reader waits for the one before it, which is stopping its Kev.
READER_WAIT_S = 30.0
SURFACE = decision_shadow.SURFACE

#: What the status says of the two reasons that stop a batch as well as keep one from starting.
LAB_JOB = "A lab job has the GPU"
SHORT_OF_MEMORY = "This Mac is short of memory"

Say = Callable[[str], None]


class Ended(BaseException):
    """The reader was told to end while it waited for something. No `except Exception` keeps it."""


class SlotTaken(Exception):
    """A lab job has the gpu, or is about to."""


class Refused(Exception):
    """What is here is not what was frozen, or Kev keeps failing: this reader ends for good."""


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


def target_of(base: Path, voter: decision_shadow.FrozenVoter) -> kev_server.Target:
    """What a start serves. `Refused` when a part of it would have to be downloaded."""
    try:
        target = kev_server.resolve_target(str(base / voter.entry["folder"]) if "folder" in voter.entry else voter.entry["size"])
        kev_server.require_installed(base, target)
    except kev_server.KevRefused as error:
        raise Refused(infer.why_line(error)) from None
    return target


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


def write_status(base: Path, **said: Any) -> None:
    """`said`: `lab_files.voter_status`'s own arguments, but for who says it and when."""
    found = lab_files.voter_status("kev", pid=os.getpid(), at=rows.utc_stamp(None), **said)
    path = paths.kev_live_status_path(base)
    with contextlib.suppress(OSError):  # a full disk: the next change says it
        data.make_private_dirs(path.parent)
        files.replace_whole(path, (json.dumps(found) + "\n").encode("utf-8"))


def say_refused(base: Path, why: str) -> None:
    """The last status of a reader that ends for good: what it counted stays as it was last said."""
    last = lab_files.read_voter_status(base, "kev") or {}
    counts = {"waiting": last.get("waiting") or 0, "dropped": last.get("dropped") or 0, "last_vote_at": last.get("last_vote_at")}
    write_status(base, state="failed", why=why, memory_bytes=0, **counts)


def save(base: Path, row: dict[str, Any]) -> None:
    """Appends one pair, dropping the oldest when the file is full. ValueError for a file its reader refuses: it is left as
    it is."""
    data.make_private_dirs(paths.kev_live_path(base).parent)
    lab_files.add_votes(base, "kev", [row])


def said_of(busy: tuple[str, str]) -> str:
    """`latency.LivePressure`'s answer as the status says it."""
    return f"The live rack goes first: {busy[1]}"


# ── the turns that wait ───────────────────────────────────────────────────────


class Waiting:
    """The turns Kev has not answered (WHICH TURNS WAIT of the module note). `look` reads them again; between two looks a turn
    leaves by `answered` or `failed`."""

    def __init__(self, base: Path, fingerprint: str) -> None:
        self.base, self.fingerprint = base, fingerprint
        #: As it last was when it was on.
        self.switch = votes.Switch()
        #: Oldest first.
        self.turns: dict[str, shadow.LiveState] = {}
        self.dropped = 0
        self.last_vote_at: str | None = None
        #: Why no turn can wait although turns end, None while they can.
        self.why: str | None = None
        self.tries: Counter[str] = Counter()
        self._votes = lab_files.votes_follower(base, "kev")
        self._done: set[str] = set()
        #: The oldest row of the answers' file.
        self._oldest: tuple[str, str] | None = None
        self._ledger = base / paths.LEDGER_DIRNAME / f"{SURFACE}.jsonl"
        self._stamp: files.Stamp | None = None
        #: Every turn with no answer, those that may not be asked among them. Oldest first.
        self._open: dict[str, shadow.LiveState] = {}
        self._asks_another = False

    # ── what it reads ──

    def _read_switch(self) -> str | None:
        """Takes the switch as it is now. Why no turn waits because of it, None when that is no reason."""
        try:
            found = votes.started(self.base, "kev")
        except (OSError, ValueError, RecursionError, files.SourceError):
            found = votes.Switch(on=True, why="It cannot be written down since when Kev is switched on")
        if found.since is None:  # what was counted stands: the switch may only not read just now
            return found.why or "Kev is switched off"
        if found.since != self.switch.since:
            self.dropped, self._stamp, self._open = self._dropped_before(found), None, {}
            self.switch = found
        return None

    def _dropped_before(self, switch: votes.Switch) -> int:
        """What an earlier reader counted since this same switch-on."""
        said = lab_files.read_voter_status(self.base, "kev")
        return (said["dropped"] or 0) if said is not None and votes.asks(switch, said["at"]) else 0

    def _read_answers(self) -> None:
        code, anew, fresh = self._votes.read()
        if code not in (files.OK, files.MISSING):
            raise Refused(f"Kev's answers cannot be kept: {paths.kev_live_path(self.base).name} is {code}")
        if anew and self._oldest is not None:  # its rows are other ones now, so a turn may be open again
            self._done, self._oldest, self._stamp = set(), None, None
        for row in filter(lab_files.kev_live_ok, fresh):
            order = votes.order_of(row)
            self._oldest = order if self._oldest is None else min(self._oldest, order)
            if row["fingerprint"] == self.fingerprint:
                self._done.add(row["decision_id"])
                self.last_vote_at = max(self.last_vote_at or "", row["scored_at"])

    def _forgot(self, live: shadow.LiveState) -> bool:
        """Whether this turn's row may have been among those the full file dropped. `lab_files.add_votes` cuts it to half its
        cap, so a file under that never dropped any."""
        if self._oldest is None or (live.at, live.decision_id) >= self._oldest:
            return False
        stamp = files.stamp_of(paths.kev_live_path(self.base))
        return stamp is not None and stamp[2] > lab_files.KEV_LIVE_CAP_BYTES // 2 - ROW_BYTES

    def _read_ledger(self) -> None:
        """Every turn since the switch that Kev has not answered, whoever holds it. Nothing is read while the ledger has not
        moved."""
        stamp = files.stamp_of(self._ledger)
        if stamp is None or stamp == self._stamp:
            return
        found, skipped = shadow.live_states(self.base, decisions.WORK, self.switch.since)
        there = {live.decision_id for live in found}
        if left := [live for turn, live in self.turns.items() if turn not in there]:
            begins = next((row["at"] for row in ledger.iter_rows(self.base, SURFACE)), None)
            if begins is None:  # it does not read just now: what waited still does
                return
            self.dropped += sum(live.at <= begins for live in left)
        self._stamp = stamp  # from before the rows: one written in between moves it again
        self._open = {
            live.decision_id: live
            for live in found
            if votes.asks(self.switch, live.at) and live.decision_id not in self._done and not self._forgot(live)
        }
        self._asks_another = bool(skipped["question_changed"]) and self._all_changed()

    def _all_changed(self) -> bool:
        recent, skipped = shadow.live_states(self.base, decisions.WORK, rows.utc_stamp(datetime.now(timezone.utc) - RECENT))
        return bool(skipped["question_changed"]) and not recent

    def _held(self) -> frozenset[str] | None:
        """The keys the blind study holds; None when nobody can say."""
        try:
            return source.require_study(self.base, SURFACE).held
        except SystemExit:
            return None

    # ── for the reader ──

    def look(self) -> None:
        """`Refused` for a file of answers that does not read: what was answered is not known then."""
        self.why = self._read_switch()
        if self.why is not None:
            self.turns = {}
            return
        self._read_answers()
        self._read_ledger()
        held = self._held()
        if held is None:
            self.why = "The blind study cannot be read, so no turn is asked"
        elif self._asks_another:
            self.why = "Laya is asked another question than Kev was frozen on"
        self.turns = {
            turn: live
            for turn, live in self._open.items()
            if held is not None and live.key not in held and turn not in self._done and self.tries[turn] < TRIES
        }

    def may_ask(self, live: shadow.LiveState) -> bool:
        """Asked again right before the turn is: a batch takes a while."""
        held = self._held()
        return held is not None and live.key not in held and votes.asks(votes.switch_of(self.base, "kev"), live.at)

    def answered(self, live: shadow.LiveState, at: str) -> None:
        self._done.add(live.decision_id)
        self.last_vote_at = at
        self._leave(live)

    def failed(self, live: shadow.LiveState) -> None:
        self.tries[live.decision_id] += 1
        if self.tries[live.decision_id] >= TRIES:
            self._leave(live)

    def _leave(self, live: shadow.LiveState) -> None:
        self._open.pop(live.decision_id, None)
        self.turns.pop(live.decision_id, None)

    def oldest_waited(self, now: datetime) -> timedelta:
        first = next(iter(self.turns.values()), None)
        return timedelta(0) if first is None else now - datetime.fromisoformat(first.at)


# ── the reader ────────────────────────────────────────────────────────────────


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Reader:
    """One `tick` is one look around and at most one answer, and says how long to wait for the next. `run` calls it until it is
    told to end. `clock` counts seconds, `now` says how long a turn has waited, `room` reads the Mac."""

    def __init__(
        self,
        base: Path,
        ending: Ending,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = utc_now,
        room: Callable[[], machine_usage.Room] = machine_usage.room,
        say: Say = say,
    ) -> None:
        self.base, self.ending, self.clock, self.now, self.room, self.say = base, ending, clock, now, room, say
        self.pressure = latency.LivePressure(base)
        self.client: voters.Kev | None = None
        self.state, self.why = "", None  # type: tuple[str, str | None]
        self.finalist, self.voter = frozen_kev(base)
        self.target = target_of(base, self.voter)
        self.waiting = Waiting(base, self.finalist.fingerprint)
        #: A batch has started and turns of it are left. One that gave way needs no new start.
        self.batch = False
        #: The turns this load of Kev was asked about.
        self.asked: set[str] = set()
        #: Failed answers in a row, and failures of Kev itself with no answer in between.
        self.strikes = self.failures = 0
        #: When the next batch may start, by `clock`.
        self.not_before = clock()
        #: Since when Kev has been in memory and held up by the live rack.
        self.held_up: float | None = None
        self._written: dict[str, Any] | None = None

    # ── what it says ──

    def tell(self, state: str, why: str | None = None) -> None:
        """Says what it is doing, in the status file when anything of it changed, and on stderr when the state did."""
        if state != self.state:
            self.say(f"{state}, {len(self.waiting.turns)} waiting" + (f": {why}" if why else ""))
        self.state, self.why = state, why
        said = {
            "state": state,
            "why": why,
            "waiting": len(self.waiting.turns),
            "dropped": self.waiting.dropped,
            "last_vote_at": self.waiting.last_vote_at,
            "memory_bytes": self.memory(),
        }
        if said != self._written:
            self._written = said
            write_status(self.base, **said)

    def memory(self) -> int | None:
        """What Kev holds, in bytes. None while it loads: nobody knows yet."""
        if self.client is None:
            return None if self.state == "voting" else 0
        used = machine_usage.usage_of(self.client.pids())
        return None if used is None else int(used.memory_mb * machine_usage.MB)

    # ── when a batch starts ──

    def is_due(self) -> bool:
        turns = len(self.waiting.turns)
        return turns > 0 and (self.batch or turns >= BATCH_TURNS or self.waiting.oldest_waited(self.now()) >= BATCH_WAIT)

    def no_room(self) -> str | None:
        """Why the Mac has no room for Kev now, None when it has (ROOM of the module note). The live rack is asked apart."""
        if infer.gpu_is_taken(self.base):
            return LAB_JOB
        try:
            kev_server.require_disk(self.base, self.target)
        except kev_server.ShortOfDisk as error:
            return infer.why_line(error)
        found = self.room()
        if found.free_gb is None or found.pressure is None:
            return "This Mac's free memory cannot be read"
        if found.free_gb < NEED_GB:
            return f"Kev needs {NEED_GB:.1f} GB of memory and {found.free_gb:.1f} GB is free"
        if found.pressure > machine_usage.NORMAL_PRESSURE:
            return SHORT_OF_MEMORY
        lapsed = self.waiting.oldest_waited(self.now()) >= LOAD_LAPSES
        if found.load is not None and found.load > LOAD_MAX and not lapsed:
            return f"The processor is busy: a load of {found.load:.1f} per core, and Kev waits for {LOAD_MAX}"
        return None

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

    def load(self) -> None:
        """Starts Kev and checks that it is the frozen one. `Refused` when it is another one. With no Kev after it, it has said
        why."""
        self.tell("voting")
        try:
            with self.ending.interruptible():
                self.client = voters.Kev(
                    self.voter.entry, self.base, say=self.say, slot=self.beside, offline=True, waiting=self.give_way
                )
        except SlotTaken:
            return self.stop(LAB_JOB)
        except (kev_server.ShortOfMemory, kev_server.ShortOfDisk) as error:  # taken since `no_room` looked
            return self.stop(infer.why_line(error))
        except kev_server.KevRefused as error:
            raise Refused(infer.why_line(error)) from None
        except (kev_server.KevError, OSError, ValueError, files.SourceError, http.client.HTTPException) as error:
            require_checkpoint(self.base, self.voter)
            return self.fail(infer.why_line(error))
        try:
            self.voter.require_same(self.client.identity(decision_shadow.DATASET, self.voter.questions))
        except ValueError as error:
            self.unload()
            raise Refused(f"Kev: {infer.why_line(error)}") from None
        self.client.router.timeout = ANSWER_S
        self.strikes, self.held_up, self.asked = 0, None, set()
        self.tell("voting")

    def unload(self) -> None:
        """Stops Kev and waits until it is gone."""
        client, self.client = self.client, None
        if client is not None:
            client.close()

    def stop(self, why: str, wait_s: float = 0.0) -> None:
        """Gives way. The turns that are left wait for room again, and for `wait_s` at least."""
        self.unload()
        self.not_before = self.clock() + wait_s
        self.tell("waiting_for_mac", why)

    def fail(self, why: str) -> None:
        """Kev itself failed (A KEV THAT DOES NOT LOAD of the module note)."""
        self.unload()
        self.failures += 1
        if self.failures > len(AGAIN_S):
            raise Refused(f"{self.failures} times in a row: {why}")
        wait_s = AGAIN_S[self.failures - 1]
        self.stop(f"Kev is tried again in {wait_s / 60:.0f} minutes: {why}", wait_s)

    # ── a batch ──

    def answer(self, live: shadow.LiveState) -> None:
        """Asks Kev about one turn and writes the pair."""
        assert self.client is not None
        self.asked.add(live.decision_id)
        began = time.perf_counter()
        try:
            with self.ending.interruptible():
                said = decision_shadow.reply_of(self.client, self.voter, live)
        except (ValueError, OSError, http.client.HTTPException):  # said without its words: a reply may quote what it was sent
            self.say("Kev did not answer one turn")
            self.waiting.failed(live)
            self.strikes += 1
            if self.strikes >= STRIKES:
                self.fail(f"Kev did not answer {STRIKES} turns in a row")
            return
        ms = round((time.perf_counter() - began) * 1000)
        [p] = decision_shadow.answers_of(self.finalist, {self.voter.name: {name: [value] for name, value in said.items()}})
        pair = decision_shadow.pair_of(self.finalist, live, p, rows.utc_stamp(None))
        try:
            save(self.base, lab_files.kev_live_row(ms=ms, **pair))
        except (OSError, ValueError, files.SourceError) as error:
            self.fail(f"its answer could not be saved: {infer.why_line(error)}")
            return
        self.strikes = self.failures = 0
        self.waiting.answered(live, pair["scored_at"])
        self.tell("voting")

    def carry_on(self) -> float:
        """The next turn of the batch, or what goes before it, or the end of the batch."""
        assert self.client is not None
        if self.client.server.proc.poll() is not None:
            self.fail("Kev ended by itself")
            return LOOK_S
        if infer.gpu_is_taken(self.base):
            self.stop(LAB_JOB)
            return LOOK_S
        if (self.room().pressure or machine_usage.NORMAL_PRESSURE) > machine_usage.NORMAL_PRESSURE:
            self.stop(SHORT_OF_MEMORY, SHORT_S)
            return LOOK_S
        live = next((turn for turn_id, turn in self.waiting.turns.items() if turn_id not in self.asked), None)
        if live is None:
            self.finish()
            return LOOK_S
        if (busy := self.pressure()) is not None:
            self.held_up = self.clock() if self.held_up is None else self.held_up
            if self.clock() - self.held_up < GIVE_WAY_S:
                return POLL_S
            self.stop(said_of(busy))
            return LOOK_S
        self.held_up = None
        if self.waiting.may_ask(live):
            self.answer(live)
        else:
            self.waiting.look()
        return 0.0

    def finish(self) -> None:
        self.unload()
        self.batch = False
        if self.waiting.turns:  # Kev gave no answer to these: not again at once
            self.not_before = self.clock() + AGAIN_S[0]
        self.tell("waiting_for_batch", self.waiting.why)

    def tick(self) -> float:
        """Seconds until the next one is worth it."""
        if self.client is not None:
            return self.carry_on()
        self.waiting.look()
        if not self.is_due():
            self.batch = False
            self.tell("waiting_for_batch", self.waiting.why)
            return LOOK_S
        if self.clock() < self.not_before:
            self.tell(self.state, self.why)
            return LOOK_S
        why = self.no_room()
        if why is None and (busy := self.pressure()) is not None:
            if busy[0] == infer.IN_FLIGHT:  # over in a moment, so it is not said
                return POLL_S
            why = said_of(busy)
        if why is not None:
            self.tell("waiting_for_mac", why)
            return LOOK_S
        self.batch = True
        self.load()
        return LOOK_S if self.client is None else 0.0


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
        wait_s = 0.0
        while not ending.told.wait(wait_s):
            wait_s = reader.tick()
        return 0
    except Ended:
        return 0
    except Refused as error:
        if reader is not None:
            reader.unload()
        say_refused(base, str(error))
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
