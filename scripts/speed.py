"""How fast the rack answers, in milliseconds: `/snapshot` under load, `/events` fan-out, a cold start.

    python3 scripts/speed.py --machine macos-arm64-10c            # measure and print
    python3 scripts/speed.py --machine macos-arm64-10c --check    # and hold it to the baseline
    python3 scripts/speed.py --machine linux-x86_64-8c --record   # write today's numbers on purpose
    python3 scripts/speed.py --machine <label> --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case fixture

Every measure runs against a sealed rack of its own (`scripts/dev_rack.py` owns the seal), started for
it and stopped after it, so the operator's live rack is never read, loaded or timed:

- `measure_snapshot`: 50 shell sessions made with tmux on the sealed server (never through the page,
  whose `+ NEW` is not what is timed) and one hook report for each, so every row carries hook state;
  then the p50 and p95 of `GET /snapshot`, called one after another.
- `measure_events`: 16 readers of `/events`, the broker's cap (`events.MAX_SSE_CLIENTS`); the time
  from sending a `POST /hook` to the frame that shows it reaching the LAST reader, p50 and p95; and a
  17th reader must be answered 503.
- `measure_cold_start`: from running `tldrack up` to the first 200 from `/snapshot`. The page is
  never built inside the timing (`dev_rack.start` passes `--no-build`), so a build is not a start.

WHICH BRIDGE IS TIMED. The checkout's own (`bridge/.venv/bin/tldrack`) when it has one, so a change in
this tree is what is measured, and a planted break in it shows; else the `tldrack` on PATH. `--tldrack`
names another. The line each run prints first says which.

HOW A HOOK IS SEEN ON A FRAME. The events session's hooks alternate its reported `cwd` between two
directories, so the frame that first shows the new one is the hook's own effect: a frame built before
the hook landed still shows the old one. A `cwd` is used because the hook sets it as given and it costs
the bridge nothing new: both directories sit outside git, and the repo lookup is cached per directory.

THE NUMBERS. The baseline is `tests/speed-baseline.json`, held by `scripts/ratchet.py`; its keys are
`<machine>/<measure>` and only keys of the run's own machine are compared, banked or written. The
tolerance, the median rule and what a machine label is: owned by `docs/TESTING.md` § Numbers — see the
note there. A machine the baseline lacks is recorded and compares nothing.

A CASE (`--case`, off by default) is another kind of run: one question about a busy rack, asked `--runs` times on a fresh one each,
stored in a private file and paired with the run before it. It never touches the baseline above, and refuses `--check`,
`--tighten` and `--record`. It also refuses the CLI on PATH: a case times this checkout or nothing. What a case is, its result and its
store: owned by `scripts/speed_cases.py`. What the rack is filled with, and its seal: owned by `scripts/speed_fixture.py`.

    python3 scripts/speed.py --machine <label> --tldrack "…" --runs 5 --case waits --base <an older checkout>
    python3 scripts/speed.py --machine <label> --case compare

`--base` runs `waits` on two products in turn, and `compare` prints the table: owned by `scripts/speed_compare.py`.

Stdlib only, like `dev_rack.py`: it runs before any project is installed.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_rack
import speed_cases
from drift import wait_for_ports
from ratchet import add_flags, compare, load, report, save, tighten
from speed_cases import Block, Store, TrialResult, percentile

if TYPE_CHECKING:
    from speed_fixture import Product

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tests" / "speed-baseline.json"
CHECKOUT_TLDRACK = ROOT / "bridge" / ".venv" / "bin" / "tldrack"

# Milliseconds may rise this much before a rise counts: owned by docs/TESTING.md § Numbers — see the note there.
MS_TOLERANCE = 0.20

#: The broker's cap: `bridge/tldrack/events.py` `MAX_SSE_CLIENTS` owns it. Read, never imported: this
#: script runs before the bridge is installed.
SSE_CLIENTS = 16

#: The measures, each with the fields of its result the baseline holds. Every other field is context.
RATCHETED: dict[str, tuple[str, ...]] = {
    "snapshot": ("p50_ms", "p95_ms"),
    "events": ("p50_ms", "p95_ms"),
    # Five runs have no p95 worth holding: the median of the repeats is the number (TESTING.md).
    "cold_start": ("p50_ms",),
}

#: `<os>-<arch>-<cores>c`, lowercase: `linux-x86_64-8c`, `macos-arm64-10c`.
LABEL_RE = re.compile(r"[a-z0-9]+-[a-z0-9_]+-[1-9][0-9]*c")

Say = Callable[[str], None]

SESSION_PREFIX = "speed-"
WARMUP_CALLS = 20
READY_SECONDS = 15.0
FRAME_SECONDS = 10.0
COLD_START_SECONDS = 90.0
POLL_SECONDS = 0.005


class SpeedError(RuntimeError):
    """A measure could not be taken as it is defined: the number would mean something else."""


# -- arithmetic ----------------------------------------------------------------


def summary(samples_ms: Sequence[float]) -> dict[str, float]:
    """p50 and p95 of `samples_ms`, to the hundredth of a millisecond."""
    return {"p50_ms": round(percentile(samples_ms, 50), 2), "p95_ms": round(percentile(samples_ms, 95), 2)}


# -- the machine label ---------------------------------------------------------


def machine_label(system: str | None = None, machine: str | None = None, cores: int | None = None) -> str:
    """This machine's generic label, `<os>-<arch>-<cores>c`, as docs/TESTING.md § Numbers spells it."""
    os_name = (system if system is not None else platform.system()).lower()
    os_name = {"darwin": "macos"}.get(os_name, os_name)
    arch = (machine if machine is not None else platform.machine()).lower()
    count = cores if cores is not None else (os.cpu_count() or 1)
    return f"{os_name}-{arch}-{count}c"


def host_names() -> set[str]:
    """Every spelling of this machine's name, lowercased: whole and up to its first dot."""
    names = {socket.gethostname(), platform.node()}
    with suppress(OSError):
        names.add(socket.getfqdn())
    found = set()
    for name in filter(None, names):
        found |= {name.lower(), name.lower().split(".")[0]}
    return found


def check_label(label: str, hosts: set[str] | None = None) -> str:
    """`label` when it is a generic machine label; raises ValueError saying why it is not. A label
    is public (it is a baseline key), so a host name, or anything with a dot in it, never is one."""
    if "." in label:
        raise ValueError(f"--machine {label!r} holds a dot: a label is generic, like {machine_label()!r}")
    if label.lower() in (host_names() if hosts is None else hosts):
        raise ValueError(f"--machine {label!r} is this machine's host name: use a generic label, like {machine_label()!r}")
    if not LABEL_RE.fullmatch(label):
        raise ValueError(f"--machine {label!r} is not <os>-<arch>-<cores>c, like {machine_label()!r}")
    return label


def baseline_key(label: str, measure: str, field_name: str) -> str:
    """`<label>/<measure>_<field>`: one machine's one number, as `tests/speed-baseline.json` holds it."""
    return f"{label}/{measure}_{field_name}"


def counts_for(label: str, results: Mapping[str, Mapping[str, float]]) -> dict[str, float]:
    """The baseline's numbers out of a run's `results`: only the `RATCHETED` fields of each measure."""
    return {
        baseline_key(label, measure, name): float(results[measure][name])
        for measure, names in RATCHETED.items()
        if measure in results
        for name in names
    }


# -- a sealed rack, per measure --------------------------------------------------


@dataclass
class RackOptions:
    """Which bridge a measure starts and on which two ports (`dev_rack` refuses the live ones). `prepare` is given the rack's
    root before the start: it makes there what the bridge must find, and answers what else the rack asks of its seal."""

    tldrack: list[str] = field(default_factory=lambda: default_tldrack())
    port: int = dev_rack.DEV_PORT
    status_port: int = dev_rack.DEV_STATUS_PORT
    prepare: Callable[[Path], dev_rack.Seal] | None = None


def default_tldrack() -> list[str]:
    """The checkout's own CLI when it has a virtualenv, else the one on PATH (module docstring § WHICH BRIDGE)."""
    return [str(CHECKOUT_TLDRACK)] if CHECKOUT_TLDRACK.is_file() else ["tldrack"]


@contextmanager
def sealed_rack(options: RackOptions, *, say: Callable[[str], None] = print) -> Iterator[dev_rack.Rack]:
    """A sealed rack, started here and stopped on the way out. Its root goes with a clean stop, and
    stays (named) after a failure, so the failure can be read."""
    try:
        dev_rack.refuse_live_ports(options.port, options.status_port)  # first: `prepare` can take a minute
    except dev_rack.RackError as exc:
        raise SpeedError(f"the sealed rack: {exc}") from exc
    wait_for_free_ports(options, say=say)
    root = dev_rack._short_root("speed-")
    rack: dev_rack.Rack | None = None
    clean = False
    try:
        seal = dev_rack.Seal()
        if options.prepare is not None:
            seal = options.prepare(root)
            wait_for_free_ports(options, say=say)  # again: another agent's rack may have come up during a long `prepare`
        rack = dev_rack.start(root, options.port, options.status_port, tldrack=options.tldrack, seal=seal, say=say)
        require_own(rack)
        yield rack
        clean = True
    except dev_rack.RackError as exc:
        raise SpeedError(f"the sealed rack: {exc}") from exc
    finally:
        left = dev_rack.stop(rack, say=say) if rack is not None else []
        if clean and not left:
            remove_root(root, say=say)
        else:
            say(f"speed: the rack's root is kept at {root}")
        if left and clean:
            raise SpeedError("the sealed rack did not stop: " + "; ".join(left))


def remove_root(root: Path, *, say: Callable[[str], None] = print, seconds: float = 5.0) -> None:
    """Remove a stopped rack's root. A shell whose pane was just closed still writes its history on the way out, and a file
    that lands during the removal leaves the root behind: so again until it is gone, and said when it is not."""
    deadline = time.monotonic() + seconds
    while True:
        shutil.rmtree(root, ignore_errors=True)
        if not root.exists():
            return
        if time.monotonic() >= deadline:
            say(f"speed: the rack's root could not be removed: {root}")
            return
        time.sleep(0.1)


def wait_for_free_ports(options: RackOptions, *, say: Callable[[str], None] = print) -> None:
    """Wait out another agent's short run on the shared dev ports, then go on; a port still held after
    the looks refuses the measure. Looks only: never stops anything. The wait's pace and why: owned by
    `scripts/drift.py` `wait_for_ports` — see the note there."""
    taken = wait_for_ports(
        lambda: dev_rack.ports_held(options.port, options.status_port),
        say=lambda line: say(line.replace("drift:", "speed:", 1)),
    )
    if taken:
        raise SpeedError("a dev port is still held, and is not this run's to stop: " + "; ".join(taken))


def require_own(rack: dev_rack.Rack) -> None:
    """Refuse to time a bridge this run did not start: every number would be another rack's. The
    proof and its why: owned by `scripts/dev_rack.py` `require_own` — see the note there."""
    try:
        dev_rack.require_own(rack)
    except dev_rack.RackError as exc:
        raise SpeedError(f"{exc}: nothing was timed") from exc


def get_status(status_port: int, path: str, timeout: float = 10.0) -> int:
    """GET `path`, read the whole body, and return the status: the work a reader of it waits for."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{status_port}{path}", timeout=timeout) as resp:
            resp.read()
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def post_hook(rack: dev_rack.Rack, session: str, event: str, payload: Mapping[str, object]) -> int:
    """`POST /hook` for `session`, shaped as the curl relay sends it (`main.py` `hook_command`)."""
    request = urllib.request.Request(
        f"http://127.0.0.1:{rack.status_port}/hook?session={session}&event={event}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as resp:
            resp.read()
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def make_session(rack: dev_rack.Rack, name: str) -> None:
    """A real shell session on the SEALED tmux server: `rack.env()` carries its `TMUX_TMPDIR`. `/bin/sh`,
    not the login shell, so the operator's shell startup never enters a number."""
    made = dev_rack._tmux(rack.env(), "new-session", "-d", "-s", name, "-c", rack.root, "/bin/sh")
    if made.returncode != 0:
        raise SpeedError(f"tmux could not make {name} on the sealed server: {made.stderr.strip()}")


def tool_hook(cwd: str, n: int) -> dict[str, object]:
    """A `PreToolUse` report of a file read, as an agent's hook sends one. Fresh text, no real session's."""
    return {"tool_name": "Read", "tool_input": {"file_path": f"{cwd}/note-{n}.txt"}, "cwd": cwd}


# -- /snapshot -----------------------------------------------------------------


def measure_snapshot(
    sessions: int = 50, calls: int = 200, *, options: RackOptions | None = None, say: Callable[[str], None] = print
) -> dict[str, float]:
    """p50 and p95 of `GET /snapshot` in ms, with `sessions` hook-reported shell rows on the rack."""
    with sealed_rack(options or RackOptions(), say=say) as rack:
        names = [f"{SESSION_PREFIX}{i:02d}" for i in range(sessions)]
        for name in names:
            make_session(rack, name)
        for n, name in enumerate(names):
            code = post_hook(rack, name, "PreToolUse", tool_hook(rack.root, n))
            if code != 200:
                raise SpeedError(f"POST /hook for {name} answered {code}")
        rows = {row.get("session"): row for row in dev_rack.snapshot(rack).get("sessions") or [] if isinstance(row, dict)}
        missing = [name for name in names if name not in rows]
        if missing:
            raise SpeedError(f"/snapshot does not list {len(missing)} of the {sessions} sessions, {missing[0]} first")
        unreported = [name for name in names if rows[name].get("state") != "busy"]
        if unreported:
            raise SpeedError(f"{len(unreported)} rows do not carry their hook's state, {unreported[0]} first")
        for _ in range(WARMUP_CALLS):
            get_status(rack.status_port, "/snapshot")
        samples = []
        for _ in range(calls):
            began = time.perf_counter()
            code = get_status(rack.status_port, "/snapshot")
            samples.append((time.perf_counter() - began) * 1000)
            if code != 200:
                raise SpeedError(f"GET /snapshot answered {code}")
    return {**summary(samples), "sessions": sessions, "calls": calls}


# -- /events -------------------------------------------------------------------


class Board:
    """Where the readers post the moment each saw the armed `cwd`. One hook is armed at a time."""

    def __init__(self, readers: int) -> None:
        self.cond = threading.Condition()
        self.readers = readers
        self.armed: tuple[int, str] | None = None
        self.arrivals: dict[int, dict[int, float]] = {}

    def arm(self, index: int, cwd: str) -> None:
        with self.cond:
            self.armed = (index, cwd)
            self.arrivals[index] = {}

    def saw(self, reader: int, cwd: object, at: float) -> None:
        with self.cond:
            if self.armed is not None and cwd == self.armed[1]:
                seen = self.arrivals[self.armed[0]]
                if reader not in seen:
                    seen[reader] = at
                    self.cond.notify_all()

    def wait_all(self, index: int, timeout: float) -> list[float]:
        with self.cond:
            if not self.cond.wait_for(lambda: len(self.arrivals[index]) == self.readers, timeout):
                got = len(self.arrivals[index])
                raise SpeedError(f"hook {index}: {got} of {self.readers} readers saw it within {timeout:.0f} s")
            return list(self.arrivals[index].values())


def open_stream(rack: dev_rack.Rack, timeout: float = READY_SECONDS) -> tuple[socket.socket, BinaryIO, int]:
    """`GET /events` on a raw socket: (socket, its reader, the status code). Raw, so another thread
    can end a blocked read by shutting the socket down."""
    sock = socket.create_connection(("127.0.0.1", rack.status_port), timeout=timeout)
    sock.sendall(f"GET /events HTTP/1.1\r\nHost: 127.0.0.1:{rack.status_port}\r\nAccept: text/event-stream\r\n\r\n".encode())
    reader = sock.makefile("rb")
    status_line = reader.readline().decode("latin-1").split()
    code = int(status_line[1]) if len(status_line) > 1 and status_line[1].isdigit() else 0
    while reader.readline() not in (b"\r\n", b"\n", b""):
        pass  # the headers
    return sock, reader, code


def session_cwd(data: str, session: str) -> object:
    """The `cwd` of `session`'s row in one snapshot frame's data, or None."""
    try:
        body = json.loads(data)
    except ValueError:
        return None
    for row in body.get("sessions") or [] if isinstance(body, dict) else []:
        if isinstance(row, dict) and row.get("session") == session:
            return row.get("cwd")
    return None


class Reader(threading.Thread):
    """One `/events` reader: posts each snapshot frame's `cwd` for the session to the board."""

    def __init__(self, index: int, rack: dev_rack.Rack, session: str, board: Board) -> None:
        super().__init__(daemon=True, name=f"speed-reader-{index}")
        self.index, self.rack, self.session, self.board = index, rack, session, board
        self.ready = threading.Event()
        self.failure: str | None = None
        self.sock: socket.socket | None = None

    def run(self) -> None:
        try:
            self.sock, reader, code = open_stream(self.rack)
            if code != 200:
                self.failure = f"reader {self.index}: GET /events answered {code}"
                return
            self.sock.settimeout(None)
            event, data = "", []
            while True:
                line = reader.readline()
                if not line:
                    return
                text = line.decode().rstrip("\r\n")
                if text:
                    key, _, value = text.partition(":")
                    if key == "event":
                        event = value.strip()
                    elif key == "data":
                        data.append(value[1:] if value.startswith(" ") else value)
                    continue
                at = time.perf_counter()  # the frame is whole: the moment this reader has it
                if event == "snapshot" and data:
                    self.board.saw(self.index, session_cwd("\n".join(data), self.session), at)
                    self.ready.set()
                event, data = "", []
        except OSError as exc:
            if not self.ready.is_set():
                self.failure = f"reader {self.index}: {exc}"
        finally:
            self.ready.set()

    def close(self) -> None:
        if self.sock is not None:
            with suppress(OSError):
                self.sock.shutdown(socket.SHUT_RDWR)
            with suppress(OSError):
                self.sock.close()


def measure_events(
    clients: int = SSE_CLIENTS, events: int = 100, *, options: RackOptions | None = None, say: Callable[[str], None] = print
) -> dict[str, float]:
    """ms from `POST /hook` to the frame showing it at the last of `clients` readers, p50 and p95; and
    one reader past the cap must be answered 503."""
    with sealed_rack(options or RackOptions(), say=say) as rack:
        session = f"{SESSION_PREFIX}events"
        make_session(rack, session)
        places = [str(Path(rack.root) / "speed-a"), str(Path(rack.root) / "speed-b")]
        for place in places:
            Path(place).mkdir()
        if post_hook(rack, session, "PreToolUse", tool_hook(places[0], 0)) != 200:
            raise SpeedError("the first POST /hook was refused")
        board = Board(clients)
        readers = [Reader(i, rack, session, board) for i in range(clients)]
        try:
            for reader in readers:
                reader.start()
            for reader in readers:
                reader.ready.wait(READY_SECONDS)
                if reader.failure or not reader.ready.is_set():
                    raise SpeedError(reader.failure or f"reader {reader.index} saw no first frame")
            extra, _, extra_code = open_stream(rack)
            extra.close()
            if extra_code != 503:
                raise SpeedError(f"reader {clients + 1} answered {extra_code}: past the cap of {clients} streams it must be 503")
            samples = []
            for n in range(1, events + 1):
                place = places[n % 2]
                board.arm(n, place)
                began = time.perf_counter()
                if post_hook(rack, session, "PreToolUse", tool_hook(place, n)) != 200:
                    raise SpeedError(f"POST /hook {n} was refused")
                samples.append((max(board.wait_all(n, FRAME_SECONDS)) - began) * 1000)
        finally:
            for reader in readers:
                reader.close()
    return {**summary(samples), "clients": clients, "events": events, "extra_reader_status": extra_code}


# -- a cold start ----------------------------------------------------------------


def time_cold_start(options: RackOptions, *, say: Callable[[str], None] = print) -> float:
    """One cold start in ms: from the moment `dev_rack.start` runs `tldrack up` to the first 200 from
    `/snapshot`. `start` says the command line just before it runs it; that line is the clock's start."""
    wait_for_free_ports(options, say=say)
    root = dev_rack._short_root("speed-")
    began: list[float] = []
    outcome: dict[str, object] = {}

    def heard(line: str) -> None:
        if not began and " up --port " in line:
            began.append(time.perf_counter())
        say(line)

    def run() -> None:
        try:
            outcome["rack"] = dev_rack.start(root, options.port, options.status_port, tldrack=options.tldrack, say=heard)
        except dev_rack.RackError as exc:
            outcome["error"] = exc

    starter = threading.Thread(target=run, daemon=True, name="speed-cold-start")
    starter.start()
    answered: float | None = None
    deadline = time.monotonic() + COLD_START_SECONDS
    try:
        while answered is None and time.monotonic() < deadline:
            if not began:
                if not starter.is_alive():
                    break
                time.sleep(POLL_SECONDS)
                continue
            with suppress(OSError):
                if get_status(options.status_port, "/snapshot", timeout=1.0) == 200:
                    answered = time.perf_counter()
                    break
            if not starter.is_alive() and "error" in outcome:
                break
            time.sleep(POLL_SECONDS)
        starter.join(COLD_START_SECONDS)
        rack = outcome.get("rack")
        if isinstance(rack, dev_rack.Rack):
            require_own(rack)  # after the clock stopped: the 200 it stopped on was this rack's (`dev_rack.require_own`)
    finally:
        rack = outcome.get("rack")
        left = dev_rack.stop(rack, say=say) if isinstance(rack, dev_rack.Rack) else []
    if "error" in outcome:
        raise SpeedError(f"the sealed rack: {outcome['error']} (root kept at {root})")
    if answered is None or not began:
        raise SpeedError(f"no 200 from /snapshot within {COLD_START_SECONDS:.0f} s of `tldrack up` (root kept at {root})")
    if left:
        raise SpeedError("the sealed rack did not stop: " + "; ".join(left))
    shutil.rmtree(root, ignore_errors=True)
    return (answered - began[0]) * 1000


def measure_cold_start(
    runs: int = 5, *, options: RackOptions | None = None, say: Callable[[str], None] = print
) -> dict[str, float]:
    """ms from `tldrack up` to the first 200 from `/snapshot`, over `runs` fresh sealed racks."""
    samples = [time_cold_start(options or RackOptions(), say=say) for _ in range(runs)]
    return {**summary(samples), "max_ms": round(max(samples), 2), "runs": runs}


# -- a case ----------------------------------------------------------------------


def run_trial(
    case: speed_cases.Case, number: int, options: RackOptions, product: Product, private: Path, say: Say
) -> TrialResult:
    """Run `number` of `case` on a busy rack of its own. A failure is the trial's result and never stops the runs after it."""
    import speed_fixture

    result = speed_cases.TrialResult(run=number)
    began = time.monotonic()
    trial: speed_cases.Trial | None = None
    watch: speed_fixture.Watch | None = None
    foreign: list[str] | None = None
    try:
        with speed_fixture.busy_rack(product, options, say=say) as (busy, watch):
            result.counts, fixture = dict(busy.counts), busy.digest
            busy.require_own()
            trial = speed_cases.Trial(case, number, busy, private)
            result.fixture = fixture
            case.run(trial)
            trial.settle()
            busy.require_own()  # and at the end: every number was this rack's
            result.owned = True
            held = watch.held_open(busy.rack)
        foreign = [*held, *watch.foreign()]
        result.unread_files = watch.unread
        problems = trial.problems() + [f"foreign write: {what}" for what in foreign]
        result.failure = "; ".join(problems) or None
    except (SpeedError, speed_cases.CaseError, OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        result.failure = f"{type(exc).__name__}: {exc}"
    if foreign is not None:
        result.foreign_writes = len(foreign)
    if trial is not None:
        result.samples, result.misses = trial.samples, trial.misses
        result.counters, result.conditions = trial.counters, trial.conditions
    result.seconds = round(time.monotonic() - began, 1)
    return result


def run_case(
    case: speed_cases.Case, label: str, runs: int, options: RackOptions, product: Product, store: Store, say: Say
) -> Block:
    """`runs` trials of `case`, stored as one block."""
    block = speed_cases.new_block(case, label, product.commit, product.digest, product.tools)
    for number in range(1, runs + 1):
        say(f"speed: {case.name}, run {number} of {runs}")
        result = run_trial(case, number, options, product, store.private_dir(block), say)
        block.trials.append(result)
        say(
            f"speed: {case.name}, run {number}: "
            + (f"FAILED: {result.failure}" if result.failure else f"whole, {result.seconds:.0f} s")
        )
    return block


def run_cases(args: argparse.Namespace, label: str, options: RackOptions, say: Say) -> int:
    """`--case`: one measuring case or `all`, each stored and paired with the block before it; or `compare`, which only pairs."""
    import speed_fixture

    store = speed_cases.Store(speed_cases.store_dir(args.store))
    names = list(speed_cases.REGISTRY) if args.case in speed_cases.MODES else [args.case]
    if args.case == "compare":
        import speed_compare

        newest = speed_compare.newest(store)
        lines, code = speed_compare.table(*newest, runs=args.runs) if newest else speed_cases.compare_store(store, names)
        print("\n".join(lines))
        return code
    dev_rack.refuse_live_ports(options.port, options.status_port)
    cases = {name: speed_cases.load_case(name) for name in names}
    if args.base is not None:
        import speed_compare

        return speed_compare.run_comparison(args, label, options, store, say)
    code = 0
    found: list[Block] = []
    if any(cases.values()):
        with speed_fixture.built_product(shlex.split(args.tldrack) if args.tldrack else None, say=say) as product:
            for case in filter(None, cases.values()):
                found.append(run_case(case, label, args.runs, options, product, store, say))
    for block in found:
        path = store.save(block)
        case = cases[block.case]
        lines = [*speed_cases.block_lines(block, case.headline if case else None), *speed_cases.against_earlier(block, store)]
        print(block.to_json() if args.json else "\n".join(lines))
        print(f"speed: kept privately as {block.case}/{path.name}", file=sys.stderr)
        code = code if block.whole else 1
    for name in (name for name, case in cases.items() if case is None):
        print(
            f"{name}: MISSING, there is no scripts/{speed_cases.REGISTRY[name][0]}.py yet",
            file=sys.stderr if args.json else sys.stdout,
        )
        code = 1
    return code


# -- the CLI ---------------------------------------------------------------------


def judge(
    label: str, counts: Mapping[str, float], baseline: Mapping[str, float], *, tighten_drops: bool, record: bool
) -> tuple[dict[str, float] | None, list[str], int]:
    """What a run does with the baseline: (the baseline to write or None, the lines to print, exit code).

    Only `label`'s keys are read and written: another machine's numbers mean nothing here."""
    prefix = f"{label}/"
    scoped = {key: value for key, value in baseline.items() if key.startswith(prefix)}
    kept = {key: value for key, value in baseline.items() if not key.startswith(prefix)}
    if record or not scoped:
        why = "recorded" if record else "is new: recorded, nothing compared"
        return {**kept, **counts}, [f"speed: {label} {why}"], 0
    risen, dropped = compare(counts, scoped, tolerance=MS_TOLERANCE)
    lines = [report(risen, [] if tighten_drops else dropped, counts, scoped, name="speed", unit="ms", tolerance=MS_TOLERANCE)]
    lines = [line for line in lines if line]
    lines.append(f"speed: {len(risen)} of {len(counts)} numbers over the baseline for {label}")
    written = {**kept, **tighten(counts, scoped)} if tighten_drops else None
    return written, lines, 1 if risen else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="How fast the rack answers: /snapshot, /events and a cold start, each on a sealed rack.",
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--machine", required=True, help=f"this machine's generic label, <os>-<arch>-<cores>c: here {machine_label()}"
    )
    parser.add_argument("--check", action="store_true", help="hold the numbers to the baseline: a rise past the tolerance fails")
    add_flags(parser)
    parser.add_argument("--json", action="store_true", help="print the results as one JSON object")
    parser.add_argument("--baseline", type=Path, default=BASELINE, help="the baseline file (default tests/speed-baseline.json)")
    parser.add_argument("--port", type=int, default=dev_rack.DEV_PORT)
    parser.add_argument("--status-port", type=int, default=dev_rack.DEV_STATUS_PORT)
    parser.add_argument("--tldrack", help="the CLI to run, split like a shell line (default: the checkout's own)")
    known = {**{name: what for name, (_module, what) in speed_cases.REGISTRY.items()}, **speed_cases.MODES}
    parser.add_argument(
        "--case", choices=known, help="one question on a busy rack: " + "; ".join(f"{n}: {w}" for n, w in known.items())
    )
    parser.add_argument("--runs", type=int, help="with --case: how many runs, each on a fresh rack (default 5)")
    parser.add_argument("--store", type=Path, help="with --case: where raw results are kept, outside the checkout")
    parser.add_argument(
        "--base", type=Path, help="with --case waits: an older checkout, whose product is timed in turn with this one's"
    )
    args = parser.parse_args(argv)
    if args.base is not None and args.case != "waits":
        parser.error("--base belongs to --case waits")
    if args.case is None and (args.runs is not None or args.store is not None):
        parser.error("--runs and --store belong to --case")
    if args.case is not None and (args.check or args.tighten or args.record):
        parser.error("a case has no baseline: --check, --tighten and --record belong to the default measures")
    if args.runs is None:
        args.runs = 5
    if args.runs < 1:
        parser.error("--runs is at least 1")
    try:
        label = check_label(args.machine)
    except ValueError as exc:
        parser.error(str(exc))
    if args.case is not None:
        try:
            return run_cases(
                args, label, RackOptions(port=args.port, status_port=args.status_port), lambda line: print(line, file=sys.stderr)
            )
        except (SpeedError, speed_cases.CaseError, dev_rack.RackError) as exc:
            print(f"speed: {exc}", file=sys.stderr)
            return 1
    options = RackOptions(
        tldrack=shlex.split(args.tldrack) if args.tldrack else default_tldrack(),
        port=args.port,
        status_port=args.status_port,
    )
    quiet = args.json

    def say(line: str) -> None:
        if not quiet:
            print(line, file=sys.stderr)

    print(f"speed: {label}, timing {shlex.join(options.tldrack)}", file=sys.stderr)
    try:
        results = {
            "snapshot": measure_snapshot(options=options, say=say),
            "events": measure_events(options=options, say=say),
            "cold_start": measure_cold_start(options=options, say=say),
        }
    except SpeedError as exc:
        print(f"speed: {exc}", file=sys.stderr)
        return 1
    counts = counts_for(label, results)
    if args.json:
        print(json.dumps({"machine": label, "results": results}, indent=2))
    else:
        for key, value in counts.items():
            print(f"{key}: {value:.2f} ms")
    if not (args.check or args.tighten or args.record):
        return 0
    written, lines, code = judge(label, counts, load(args.baseline), tighten_drops=args.tighten, record=args.record)
    if written is not None:
        save(args.baseline, written)
    for line in lines:
        print(line, file=sys.stderr if args.json else sys.stdout)
    return code


if __name__ == "__main__":
    # A case module imports `speed`. Run as a script this file is `__main__`, so without this there would be two of it, each with
    # a `SpeedError` that the other does not catch.
    sys.modules["speed"] = sys.modules["__main__"]
    sys.exit(main())
