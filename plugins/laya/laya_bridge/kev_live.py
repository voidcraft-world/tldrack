"""KEV'S READER: the one process that asks the frozen Kev, started and ended by this plugin. What it is for, its command
line, its exit codes and its two files: owned by kev_votes.py — see the note there.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

WHEN IT RUNS. At mount when the setting is on, and on the switch. Never on a read: `status` starts nothing. Where it cannot
run (`missing`) nothing is started, and a page is told `unavailable`.

OFF MEANS GONE. The reader is asked first: its stdin closes, it stops Kev and ends (`GRACE_S`). Past that its group is
ended, first politely. Kev itself may lead a group of its own (laya-lab `kev_server.py`), which no signal to the reader's
group reaches, so the reader's whole family is written down before anything is asked, and off answers only once every
one of them has left. A family member is known by its pid AND its group, which it keeps when its parent dies and which a
reused pid does not have. One that stays is said (`503 still_running`), and the next press tries again.

A CRASH is any end it was not asked for but `EXIT_REFUSED`. It is started again after a growing pause (`PAUSES_S`), and one
crash more than there are pauses is the last: `failed` then says why until the operator switches it off or on again. A
reader that lasted `STEADY_S` starts the count anew.

ONE THREAD A RUN waits for the process and starts the next one; it sleeps in between. `_switching` is held for a whole
press, `_lock` only to read or swap a field, so a status never waits for a press that is waiting for Kev to end.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from laya_bridge import files, kev_votes, lab_files, lab_jobs, voters, votes
from laya_bridge.envelope import Refusal
from laya_bridge.paths import LAB_DIR, LAB_SETTINGS_FILENAME, REPO_ROOT, decision_finalists_path, kev_live_log_path

#: The pause before each new start after a crash, in seconds.
PAUSES_S = (5.0, 30.0, 120.0)
STEADY_S = 10 * 60.0
#: How long the reader gets to stop Kev by itself (`kev_server.end_group` takes up to 20 s), on a press and when the bridge
#: closes, and then how long each signal gets.
GRACE_S, CLOSE_GRACE_S, SIGNAL_S = 25.0, 10.0, 5.0
POLL_S = 0.05
PS_TIMEOUT_S = 5.0

FINALISTS_CAP_BYTES = 1024 * 1024
#: What makes a folder a Kev checkpoint (laya-lab `kev_server.py`).
CHECKPOINT_FILE = "head.pt"
_FINALISTS = files.StampedCache()

#: pid → (parent, group), for every process that is not a zombie.
Processes = Mapping[int, tuple[int, int]]


# ── can it run here ───────────────────────────────────────────────────────────


def _checkpoint_folders(data: bytes) -> list[str] | None:
    """The checkpoint folders `kev_votes.FINALIST` reads, None when the file has no such finalist. Only what is needed to
    look for them: whether they are what was frozen is the reader's to check."""
    try:
        found = files.loads(data)
    except (ValueError, RecursionError):
        return None
    finalists, voters = (found.get(key) if isinstance(found, dict) else None for key in ("finalists", "voters"))
    if not isinstance(finalists, list) or not isinstance(voters, list):
        return None
    finalist = next((each for each in finalists if isinstance(each, dict) and each.get("name") == kev_votes.FINALIST), None)
    columns = finalist.get("columns") if finalist is not None else None
    if not isinstance(columns, list):
        return None
    read = {column.partition(":")[0] for column in columns if isinstance(column, str)}
    folders = [each.get("folder") for each in voters if isinstance(each, dict) and each.get("name") in read]
    return [folder for folder in folders if isinstance(folder, str)]


def _inside(base: Path, folder: str) -> bool:
    return bool(folder) and not Path(folder).is_absolute() and ".." not in Path(folder).parts


def missing(base: Path | None) -> str | None:
    """Why Kev cannot run on this machine, None when it can. A few stats: it is asked at every status."""
    if not lab_jobs.lab_ok():
        return "The lab is not installed here"
    if base is None or not files.is_real_dir(base):
        return "The laya data folder is not there"
    _code, folders = _FINALISTS.get(
        decision_finalists_path(base, kev_votes.FINALISTS_ID), FINALISTS_CAP_BYTES, _checkpoint_folders
    )
    if folders is None:
        return "There is no frozen Kev here"
    if not folders or not all(_inside(base, folder) and (base / folder / CHECKPOINT_FILE).is_file() for folder in folders):
        return "The frozen Kev's checkpoint is not here"
    return None


# ── its processes ─────────────────────────────────────────────────────────────


def processes() -> Processes:
    """Every process of this machine; {} when `ps` does not answer, and then only the reader itself is waited for."""
    try:
        done = subprocess.run(
            ["ps", "-axo", "pid=,ppid=,pgid=,stat="],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=PS_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    found = {}
    for line in done.stdout.splitlines():
        pid, parent, group, state = (*line.split(), "", "", "", "")[:4]
        if pid.isdigit() and parent.isdigit() and group.isdigit() and not state.startswith("Z"):
            found[int(pid)] = (int(parent), int(group))
    return found


def family(root: int, running: Processes) -> dict[int, int]:
    """`{pid: group}` of `root`, all it started, and all they started."""
    found, before = {root}, 0
    while len(found) != before:
        before = len(found)
        found |= {pid for pid, (parent, _group) in running.items() if parent in found}
    return {pid: running[pid][1] for pid in found if pid in running}


def _left(leader: int, known: Mapping[int, int]) -> set[int]:
    """Who of `known`, or of the group `leader` led, still runs. A `ps` that does not answer this once proves nobody gone."""
    running = processes()
    if not running:
        return set(known)
    return {pid for pid, (_parent, group) in running.items() if group == leader or known.get(pid) == group}


def end(proc: subprocess.Popen[bytes], grace: float) -> bool:
    """End the reader and everything it started (OFF MEANS GONE of the module note). True once all of it is gone."""
    known: dict[int, int] = {}
    if proc.poll() is None:
        known.update(family(proc.pid, processes()))
    if proc.stdin is not None:
        with suppress(OSError):
            proc.stdin.close()
    for sign, seconds in ((None, grace), (signal.SIGTERM, SIGNAL_S), (signal.SIGKILL, SIGNAL_S)):
        if sign is not None:
            if proc.poll() is None:
                known.update(family(proc.pid, processes()))  # and what it started since it was asked
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, sign)
            for pid in _left(proc.pid, known) - {proc.pid}:
                with suppress(ProcessLookupError, PermissionError):
                    os.kill(pid, sign)
        until = time.monotonic() + seconds
        while True:
            if proc.poll() is not None and not _left(proc.pid, known):
                return True
            if time.monotonic() >= until:
                break
            time.sleep(POLL_S)
    return False


# ── the owner ─────────────────────────────────────────────────────────────────


def reader_argv() -> list[str]:
    return [str(REPO_ROOT / lab_jobs.LAB_BIN), *kev_votes.READER_ARGS]


def said(state: str, why: str | None = None, memory_bytes: int | None = None) -> dict[str, Any]:
    """`kevLiveStatusSchema`."""
    return {"state": state, "why": None if why is None else files.clip(why, lab_files.KEV_WHY_MAX), "memory_bytes": memory_bytes}


@dataclass
class _Run:
    """One switch-on, over every process it takes."""

    asked_to_end: threading.Event = field(default_factory=threading.Event)
    proc: subprocess.Popen[bytes] | None = None
    #: What `starting` says between a crash and the next start.
    why: str | None = None
    #: Why it will not be started again.
    failed: str | None = None
    thread: threading.Thread | None = None


class KevLive:
    """Starts, watches and ends the reader (the module note). `argv`, `pauses` and `grace` are for tests."""

    def __init__(
        self,
        params_dir: Callable[[], Path | None],
        log: Callable[[str], None] = lambda _message: None,
        *,
        argv: Callable[[], list[str]] = reader_argv,
        pauses: Sequence[float] = PAUSES_S,
        grace: float = GRACE_S,
    ) -> None:
        self._params_dir, self._log, self._argv = params_dir, log, argv
        self._pauses, self._grace = pauses, grace
        self._lock = threading.Lock()
        self._switching = threading.Lock()
        self._run: _Run | None = None
        self._closed = False

    # -- reads --------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        """What Kev is doing now, for a page from before `/votes`. It starts nothing and waits for nothing."""
        state, why, found = self._now(self._params_dir(), lab_files.read_kev_status)
        return said(state, why, found["memory_bytes"] if found is not None else None)

    def voter_status(self, last_vote_at: str | None) -> dict[str, Any]:
        """The same in the words of `votes.py`. A reader that has not said anything yet answers nothing: turns wait."""
        base = self._params_dir()
        state, why, found = self._now(base, lambda store: lab_files.read_voter_status(store, "kev"))
        return votes.status(
            "kev",
            "waiting_for_batch" if state == "starting" else state,
            why,
            switch=votes.switch_of(base, "kev") if base is not None else votes.Switch(),
            said=found,
            last_vote_at=last_vote_at,
        )

    def _now(
        self, base: Path | None, read: Callable[[Path], dict[str, Any] | None]
    ) -> tuple[str, str | None, dict[str, Any] | None]:
        """`(state, why, what the reader says of itself)`: the state is the reader's own word when it is believed, else one
        of `unavailable`, `off`, `starting` and `failed`."""
        with self._lock:
            run = self._run
            proc, why, failed = (run.proc, run.why, run.failed) if run is not None else (None, None, None)
        if run is not None and failed is None:
            found = read(base) if base is not None and proc is not None else None
            if found is not None and proc is not None and found["pid"] == proc.pid:
                return found["state"], found["why"], found
            return "starting", why, None
        absent = missing(base)
        if absent is not None:
            return "unavailable", absent, None
        if failed is not None:
            return "failed", failed, None
        assert base is not None  # `missing` says so of None
        on, unread = kev_votes.switched_on(base)
        return "off", f"{LAB_SETTINGS_FILENAME} has it on, but it was not started: switch it on here" if on else unread, None

    # -- the switch ---------------------------------------------------------
    def mount(self) -> None:
        """Start it when the setting is on: how the switch outlives a bridge restart."""
        base = self._params_dir()
        if base is None or not kev_votes.switched_on(base)[0]:
            return
        absent = missing(base)
        if absent is not None:
            self._log(f"[laya] Kev is switched on and was not started: {absent}")
            return
        try:
            votes.started(base, "kev")
        except (OSError, ValueError, RecursionError, files.SourceError) as error:
            self._log(f"[laya] when Kev was switched on could not be recorded ({type(error).__name__})")
        with self._switching:
            self._start()

    def switch(self, body: object) -> None:
        """`POST /kev`: `press`, from a page from before `/votes`."""
        if not isinstance(body, dict) or set(body) != {"on"} or not isinstance(body["on"], bool):
            raise Refusal(400, "bad_body", "the body must hold exactly on, true or false")
        self.press(body["on"])

    def press(self, on: bool) -> None:
        """`voters.Voter.press`. The setting is written first, so a refused one leaves the reader as it was."""
        base = self._params_dir()
        with self._switching:
            absent = missing(base)
            if on and absent is not None:
                raise Refusal(409, "unavailable", absent)
            voters.write_switch(base, "kev", on)
            if on:
                self._start()
            elif not self._stop(self._grace):
                raise Refusal(503, "still_running", "Kev did not end: it is switched off, and off again tries once more")

    def close(self) -> None:
        """The bridge is closing: end it, and start none after this. The setting stays."""
        self._closed = True
        with self._switching:
            if not self._stop(min(self._grace, CLOSE_GRACE_S)):
                self._log("[laya] Kev's reader did not end with the bridge")

    # -- holding `_switching` -----------------------------------------------
    def _start(self) -> None:
        run = self._run
        if self._closed or (run is not None and run.failed is None and not run.asked_to_end.is_set()):
            return
        if not self._stop(self._grace):
            raise Refusal(503, "still_running", "Kev's last run has not ended yet: switch it off, then on again")
        run = _Run()
        run.thread = threading.Thread(target=self._keep, args=(run,), name="laya-kev-live", daemon=True)
        with self._lock:
            self._run = run
        run.thread.start()

    def _stop(self, grace: float) -> bool:
        run = self._run
        if run is None:
            return True
        run.asked_to_end.set()
        with self._lock:
            proc = run.proc  # `_live` starts none after the line above
        if proc is not None and not end(proc, grace):
            return False
        if run.thread is not None:
            run.thread.join(SIGNAL_S)
        with self._lock:
            self._run = None
        return True

    # -- the run's own thread -----------------------------------------------
    def _keep(self, run: _Run) -> None:
        """Start the reader, wait, and start it again (A CRASH of the module note)."""
        crashes = 0
        while True:
            began = time.monotonic()
            ended, reason, refused = self._live(run)
            if run.asked_to_end.is_set():
                return
            if refused:
                self._give_up(run, reason or "The frozen Kev is not what was frozen, so it was not started")
                return
            crashes = 1 if time.monotonic() - began >= STEADY_S else crashes + 1
            if crashes > len(self._pauses):
                times = "" if crashes == 1 else f"{crashes} times in a row "
                self._give_up(run, f"{times}Kev's reader {ended}" + (f": {reason}" if reason else ""))
                return
            pause = self._pauses[crashes - 1]
            with self._lock:
                run.why = f"Kev's reader {ended}: it starts again in {pause:.0f} s"
            self._log(f"[laya] {run.why}")
            if run.asked_to_end.wait(pause):
                return

    def _give_up(self, run: _Run, why: str) -> None:
        with self._lock:
            run.failed = why
        self._log(f"[laya] Kev is off until it is switched on again: {why}")

    def _live(self, run: _Run) -> tuple[str, str | None, bool]:
        """One process from start to end: `(how it ended, what it said was wrong, is it a refusal)`."""
        base = self._params_dir()
        try:
            with self._lock:
                if run.asked_to_end.is_set():
                    return "was not started", None, False
                proc = run.proc = self._spawn(base)
        except (OSError, files.SourceError) as error:
            return f"could not start ({type(error).__name__})", None, False
        code = proc.wait()
        if not run.asked_to_end.is_set():
            end(proc, 0.0)  # what a crash left of its group; a press that asked for the end does this itself
        last = lab_files.read_kev_status(base) if base is not None else None
        reason = last["why"] if last is not None and last["pid"] == proc.pid and last["state"] == "failed" else None
        with self._lock:
            run.proc = None
        ended = f"was ended by signal {-code}" if code < 0 else f"ended with exit {code}"
        return ended, reason, code == kev_votes.EXIT_REFUSED

    def _spawn(self, base: Path | None) -> subprocess.Popen[bytes]:
        """In a group of its own, holding its stdin. Its output goes to a private log of this start alone."""
        if base is None:
            raise FileNotFoundError("no store")
        path = kev_live_log_path(base)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        env = {name: value for name, value in os.environ.items() if name != "VIRTUAL_ENV"}
        out = files.open_regular(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
        try:
            return subprocess.Popen(
                self._argv(),
                cwd=LAB_DIR,
                env=env,
                stdin=subprocess.PIPE,
                stdout=out,
                stderr=out,
                bufsize=0,
                start_new_session=True,
            )
        finally:
            os.close(out)
