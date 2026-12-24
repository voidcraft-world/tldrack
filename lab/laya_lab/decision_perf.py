"""`laya-lab study perf`: how fast each system of a decision study answers on this Mac, and what it takes to keep it here.

    laya-lab study perf --run board1 --config <file>.json     # measures what is missing, prints the table
    laya-lab study perf --run board1 --config <file>.json --busy    # and once more what was timed on a busy Mac

THE CONFIG is a file at a path, because a finalist's cost depends on figures of the operator's:

    {"name": "finalists",
     "voters": [{"name": "kev-4b", "kind": "kev", "size": "4b"}, …],       # entries of a study's config, never a hosted one
     "question_sets": {"alone": ["q"], "panel": ["q", "read", …]},         # every voter is timed on each of them
     "systems": [{"name": "cascade", "asks": [["laya-served", "alone"], ["kev-4b", "alone"]], "passes_on": 0.6,
                  "win_rule": {"graded": {"misses": [2, 27], "checked": [13.5, 49]}}}, …],
     "requests": 200, "starts": 3, "arrivals": 100}

`asks` is in the order asked. `passes_on` is the share of turns that go past the first member (a cascade; left out, all do).
`win_rule` is copied into the table from the study's report, never computed here. A voter or question set that the run's own
`study.json` also names must be the same there.

WHAT IS MEASURED, each voter in a process of its own (`Unit`), so that the peak of one is never read as another's:
- *Start and stop.* From opening the voter to its first answer, `starts` times, each in a fresh process; the median. The
  weights are in the page cache from the second start on. A Kev start includes checking its checkout.
- *Unloaded*, one request at a time, waiting while the live rack is answered: `requests` new texts per question set, then
  a quarter as many repeated ones, asked right after themselves, which Kev answers from its prefix cache.
- *Together.* A system of several voters has all of them in memory: asked one after another, then all at once.
- *Loaded* (THE REPLAY). Turns arrive as they did in the decision ledger's busiest stretch, whether or not the last one is
  answered, so a time here holds the wait in line. It runs beside the live rack and pauses for nothing. It STOPS when live
  verdicts pass the GPU guard's slow line (`latency.LivePressure`), and says so: its figures are then of the part before.
- *Memory, CPU, GPU and energy*: what each figure is, and whose: owned by `machine_usage.py` — see the note there.

THE TEXTS ARE INVENTED: the public suites' states, each picked for the length of a real one. Of the ledger this reads WHEN
decisions came and HOW LONG their states were (`arrivals_of`), and nothing else of it is kept or sent. A gap longer than
`GAP_CAP_S` is cut to it, which keeps every queue and skips the idle time, so a GPU that cooled down for a minute is not seen.

A BUSY MAC. Beside every latency and start stand the load per core and the free memory it was taken at. One past `QUIET_LOAD`,
or with no load on record, is marked in the table and left out of `perf.json`. `--busy` measures those again and keeps, of a
voter's or a system's two results, the one whose busiest moment was the quieter.

TURNS. The gpu slot is taken for one voter, or one system of several, and given back for long enough that a job in line gets
it. A unit starts only when there is memory for all of its models at once (`room_for`), and otherwise says how much is missing.

COST is machine seconds and joules per decision, for 1,000 and 100,000 of them, and never a price made up for this Mac. A
hosted model's price is what the spend ledger says its requests were billed.

THE FILES are in the run's folder. `perf-report.json` has everything, written after each unit, and a second run measures only
what is missing or failed. `perf.json` is the part `decision_export.read_perf` publishes.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import math
import os
import random
import statistics
import subprocess
import sys
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple

from laya_lab import data, decision_export, decisions, infer, kev_server, latency, machine_usage
from laya_lab import decision_voters as voters
from laya_bridge import agreement, files, ledger, paths, rows

REPORT_FILE = "perf-report.json"
REPORT_CAP = 16 * 1024 * 1024
SPEND_CAP = 16 * 1024 * 1024
#: The public set the voters are told they are asked about: none of them treats two of these differently.
DATASET = "golden"
TEXT_SETS = ("golden", "matched", "long")
DEFAULTS = {"requests": 200, "starts": 3, "arrivals": 100}
MOST = {"requests": 2000, "starts": 10, "arrivals": 1000}
SEED = 17
#: Requests before the timed ones of each stage.
WARM = 3
GAP_CAP_S = 2.5
IDLE_S = 1.0
SAMPLE_S = 1.0
#: More turns than this never wait at once: the pool only has to be larger than any queue.
REPLAY_THREADS = 64
#: Load per core up to which a latency counts as taken on a quiet Mac, this command's own work included.
QUIET_LOAD = 0.5
#: Long enough for a job that waits for the slot to look again (`infer.LOCK_POLL_S`).
GIVE_WAY_S = 4 * infer.LOCK_POLL_S
DECISIONS = (1_000, 100_000)
FAILED = 1

Say = Callable[[str], None]
#: Flushed: a unit's own lines and this process's go to one terminal, in the order they happened.
aloud: Say = functools.partial(print, flush=True)
Pressure = Callable[[], tuple[str, str] | None]


# ── the config ────────────────────────────────────────────────────────────────


class System(NamedTuple):
    name: str
    #: `(voter, question set)`, in the order asked.
    asks: tuple[tuple[str, str], ...]
    #: The share of turns that go past the first member.
    passes_on: float
    win_rule: Mapping[str, Any]

    @property
    def key(self) -> str:
        """What is asked: two systems that differ only in how they read the answers cost the same."""
        return json.dumps([self.asks, self.passes_on])


def _need(ok: object, what: str) -> None:
    if not ok:
        raise ValueError(f"perf config: {what}")


def _system(raw: Any, names: Sequence[str], sets: Mapping[str, Sequence[str]], single: frozenset[str]) -> System:
    _need(isinstance(raw, dict) and {"name", "asks"} <= raw.keys(), "a system has a name and asks")
    _need(raw.keys() <= {"name", "asks", "passes_on", "win_rule"}, "a system has name, asks, passes_on and win_rule")
    name, asks, share, rule = raw["name"], raw["asks"], raw.get("passes_on", 1.0), raw.get("win_rule", {})
    _need(isinstance(name, str) and decisions.NAME.fullmatch(name), f"{name!r} cannot name a system")
    _need(
        isinstance(asks, list)
        and asks
        and all(isinstance(a, list) and len(a) == 2 and a[0] in names and a[1] in sets for a in asks),
        f"{name} asks a list of [voter, question set] pairs of this config",
    )
    _need(len({voter for voter, _ in asks}) == len(asks), f"{name} asks a voter twice")
    _need(all(list(sets[q]) == ["q"] for voter, q in asks if voter in single), f"{name} asks more than the served question")
    _need(files.is_p(share) and (len(asks) > 1 or share == 1), f"{name} passes on a share of its turns, 0 to 1")
    _need(
        isinstance(rule, dict)
        and all(
            isinstance(one, dict)
            and one.keys() == {"misses", "checked"}
            and all(isinstance(pair, list) and len(pair) == 2 and all(map(files.is_number, pair)) for pair in one.values())
            for one in rule.values()
        ),
        f"{name}'s win_rule is misses and checked by board, each [count, of]",
    )
    return System(name, tuple((voter, q) for voter, q in asks), float(share), rule)


def check_config(config: Any, study: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The config with its defaults filled in and its systems parsed, or a ValueError that says what is wrong with it."""
    _need(isinstance(config, dict), "not an object")
    config = {**DEFAULTS, **config}
    _need(
        config.keys() - {"about"} == {"name", "voters", "question_sets", "systems", *DEFAULTS},
        f"name, voters, question_sets and systems, and nothing else but about, {', '.join(DEFAULTS)}",
    )
    for key in DEFAULTS:
        _need(files.is_count(config[key]) and 1 <= config[key] <= MOST[key], f"{key} is 1 to {MOST[key]}")
    _need(isinstance(config["voters"], list) and config["voters"], "no voters")
    for entry in config["voters"]:
        decisions.check_voter(entry)
        _need(entry["kind"] != "hosted", f"{entry['name']} is hosted: its time is the network's, and asking it costs money")
    names = [entry["name"] for entry in config["voters"]]
    _need(len(set(names)) == len(names), "two voters share a name")
    sets, known = config["question_sets"], decisions.known_questions(DATASET)
    _need(isinstance(sets, dict) and sets, "no question sets")
    for name, ids in sets.items():
        _need(decisions.SET_NAME.fullmatch(name), f"{name!r} cannot name a question set")
        _need(
            isinstance(ids, list) and ids and all(isinstance(i, str) and i in known for i in ids),
            f"{name} is not a list of known questions",
        )
        _need(len(set(ids)) == len(ids), f"{name} asks a question twice")
    single = frozenset(entry["name"] for entry in config["voters"] if decisions.KINDS[entry["kind"]].one_question)
    _need(isinstance(config["systems"], list) and config["systems"], "no systems")
    found = [_system(raw, names, sets, single) for raw in config["systems"]]
    _need(len({system.name for system in found}) == len(found), "two systems share a name")
    theirs = {entry["name"]: entry for entry in study["voters"]} if study else {}
    for entry in config["voters"]:
        _need(theirs.get(entry["name"], entry) == entry, f"{entry['name']} is another voter in the run's study.json")
    for name, ids in sets.items():
        _need(not study or study["question_sets"].get(name, ids) == ids, f"{name} is another set in the run's study.json")
    return {**config, "systems": found}


# ── figures ───────────────────────────────────────────────────────────────────


def spread(ms: Sequence[float]) -> dict[str, Any]:
    """`{n, mean_ms, p50_ms, p90_ms, p99_ms, max_ms}`, each None without a time."""
    ordered = sorted(ms)
    if not ordered:
        return {"n": 0, **dict.fromkeys(("mean_ms", "p50_ms", "p90_ms", "p99_ms", "max_ms"))}
    cuts = {f"p{at}_ms": round(agreement.percentile(ordered, at / 100), 2) for at in (50, 90, 99)}
    return {"n": len(ordered), "mean_ms": round(statistics.fmean(ordered), 2), **cuts, "max_ms": round(ordered[-1], 2)}


class Every:
    """Calls `look` in a thread every `seconds` for the length of the block, the first time at once."""

    def __init__(self, seconds: float, look: Callable[[], None]) -> None:
        self._seconds, self._look, self._over = seconds, look, threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while True:
            self._look()
            if self._over.wait(self._seconds):
                return

    def __enter__(self) -> Every:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._over.set()
        self._thread.join()


class Machine:
    """Reads what a stage used (`machine_usage.py`). A test plants its own."""

    def __init__(self) -> None:
        self._energy = machine_usage.GpuEnergy()
        #: The GPU's watts with no model of this unit loaded: the screen, and whatever else runs.
        self.idle_w: float | None = None

    def usage(self, pids: Sequence[int]) -> machine_usage.Usage | None:
        return machine_usage.usage_of(pids)

    def gpu_joules(self) -> float | None:
        return self._energy.joules()

    def gpu_busy(self) -> float | None:
        return machine_usage.gpu_busy()

    def load(self) -> float | None:
        return ledger.load_per_core()

    def free_gb(self) -> float | None:
        return kev_server.available_memory_gb()

    def read_idle(self, seconds: float = IDLE_S) -> None:
        before = self.gpu_joules()
        if before is None:
            return
        time.sleep(seconds)
        after = self.gpu_joules()
        self.idle_w = None if after is None else (after - before) / seconds


def around(machine: Machine) -> dict[str, float | None]:
    """What else the machine had to do just now."""
    free = machine.free_gb()
    return {"load_per_core": machine.load(), "free_gb": None if free is None else round(free, 1)}


def busier(before: Mapping[str, float | None], after: Mapping[str, float | None]) -> dict[str, float | None]:
    """The busier end of a measurement: its higher load, its lower free memory."""
    loads, frees = ([one[key] for one in (before, after)] for key in ("load_per_core", "free_gb"))
    known = [load for load in loads if load is not None], [free for free in frees if free is not None]
    return {"load_per_core": max(known[0], default=None), "free_gb": min(known[1], default=None)}


@contextlib.contextmanager
def metered(machine: Machine, pids: Sequence[int]) -> Iterator[dict[str, Any]]:
    """What the block used, in the dict it hands out, filled in at its end. `joules` is the CPU of `pids` and what the GPU
    took above idle; None when either is unknown."""
    found: dict[str, Any] = {}
    busy: list[float] = []

    def look() -> None:
        if (share := machine.gpu_busy()) is not None:
            busy.append(share)

    around_it = around(machine)
    before, gpu, began = machine.usage(pids), machine.gpu_joules(), time.perf_counter()
    with Every(SAMPLE_S, look):
        yield found
    after, gpu_after, wall = machine.usage(pids), machine.gpu_joules(), time.perf_counter() - began
    cpu_j = gpu_j = None
    if before and after and before.cpu_j is not None and after.cpu_j is not None:
        cpu_j = after.cpu_j - before.cpu_j
    if gpu is not None and gpu_after is not None and machine.idle_w is not None:
        gpu_j = max(0.0, gpu_after - gpu - machine.idle_w * wall)
    found |= {
        **busier(around_it, around(machine)),
        "cpu_cores": round((after.cpu_s - before.cpu_s) / wall, 3) if before and after and wall else None,
        "gpu_busy": round(statistics.fmean(busy), 3) if busy else None,
        "joules": None if cpu_j is None or gpu_j is None else round(cpu_j + gpu_j, 3),
    }


# ── the texts and the arrivals ────────────────────────────────────────────────


class Text(NamedTuple):
    state: Any
    raw: Any


class Arrival(NamedTuple):
    """One decision of the ledger: when it came, in seconds from the first, and how long its state was."""

    at_s: float
    chars: int


def public_texts() -> list[Text]:
    found = decisions.datasets(False, False, TEXT_SETS)
    return [Text(row[1], raw) for name in TEXT_SETS for row, raw in zip(found[name], decisions.raws_of(found[name]))]


def texts_like(pool: Sequence[Text], lengths: Sequence[int]) -> list[Text]:
    """An invented text for each length, the nearest one not used yet. A used-up pool starts over."""
    out: list[Text] = []
    left: list[Text] = []
    for length in lengths:
        left = left or list(pool)
        out.append(left.pop(min(range(len(left)), key=lambda at: abs(len(left[at].state) - length))))
    return out


def lengths_like(real: Sequence[int], n: int, seed: int = SEED) -> list[int]:
    """`n` lengths spread as the real ones are, in a drawn order."""
    ordered = sorted(real)
    out = [ordered[int((at + 0.5) / n * len(ordered))] for at in range(n)]
    random.Random(seed).shuffle(out)
    return out


def arrivals_of(base: Path, now: datetime | None = None) -> list[Arrival]:
    """When each open-work decision of the last days came, oldest first, and the length of its state. Times and lengths
    only: `latency.read_decisions` keeps no text. A row is stamped, to the second, when it was answered."""
    since = rows.utc_stamp((now or datetime.now(timezone.utc)) - timedelta(days=latency.DEFAULT_DAYS))
    found = []
    for row in latency.read_decisions(base, decisions.WORK, since):
        answered = datetime.strptime(row.at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
        if row.chars is not None:
            found.append(Arrival(answered - row.ms / 1000, row.chars))
    return sorted(found)


def busiest(found: Sequence[Arrival], n: int, cap_s: float = GAP_CAP_S) -> list[Arrival]:
    """The `n` arrivals in a row that came in the shortest time, from 0, with no gap longer than `cap_s`."""
    if not found:
        return []
    n = min(n, len(found))
    start = min(range(len(found) - n + 1), key=lambda at: found[at + n - 1].at_s - found[at].at_s)
    chosen, out, clock = found[start : start + n], [], 0.0
    for before, one in zip([chosen[0], *chosen], chosen):
        clock += min(cap_s, one.at_s - before.at_s)
        out.append(Arrival(round(clock, 3), one.chars))
    return out


# ── asking ────────────────────────────────────────────────────────────────────


class Member:
    """An open voter. One in this process answers one request at a time, as laya-serve does; a server queues its own."""

    def __init__(self, voter: voters.Voter) -> None:
        self.voter = voter
        self._turn: Any = contextlib.nullcontext() if isinstance(voter, voters.Routed) else threading.Lock()

    def ask(self, text: Text, asked: Mapping[str, Any]) -> None:
        with self._turn:
            reply = self.voter.predict(DATASET, text.state, asked, text.raw)
        decisions.unpack(reply, asked)


Asks = Sequence[tuple[Member, Mapping[str, Any]]]


def ask_in_turn(asks: Asks, text: Text, whole: bool = True) -> None:
    """Each member after the last one. Not `whole`: a turn the first member settles."""
    for member, asked in asks if whole else asks[:1]:
        member.ask(text, asked)


def asking(asks: Asks, whole: Sequence[bool] | None = None) -> Callable[[int, Text], None]:
    """`ask_in_turn` as a stage calls it, by the turn's place. `whole` says which turns go past the first member."""

    def ask(at: int, text: Text) -> None:
        ask_in_turn(asks, text, whole is None or whole[at])

    return ask


def ask_at_once(pool: ThreadPoolExecutor, asks: Asks, text: Text) -> None:
    for waiting in [pool.submit(member.ask, text, asked) for member, asked in asks]:
        waiting.result()


def passing(n: int, share: float) -> list[bool]:
    """Which of `n` turns go past the first member: the share itself, in a drawn order."""
    out = [at < round(n * share) for at in range(n)]
    random.Random(SEED).shuffle(out)
    return out


def ms_of(ask: Callable[[], None]) -> float:
    began = time.perf_counter()
    ask()
    return (time.perf_counter() - began) * 1000


def unloaded(ask: Callable[[int, Text], None], texts: Sequence[Text], machine: Machine, pids: Sequence[int]) -> dict[str, Any]:
    """`ask(place, text)` for each text, one at a time, each timed on its own and none while a live verdict is in flight."""
    for text in texts[-WARM:]:
        ask(0, text)
    ms = []
    with metered(machine, pids) as used:
        for at, text in enumerate(texts):
            infer.yield_point()
            ms.append(ms_of(functools.partial(ask, at, text)))
    joules = used.pop("joules")
    return {**spread(ms), **used, "joules_each": None if joules is None else round(joules / len(ms), 4)}


def repeated(ask: Callable[[int, Text], None], texts: Sequence[Text]) -> dict[str, Any]:
    ms = []
    for at, text in enumerate(texts):
        infer.yield_point()
        ask(at, text)
        ms.append(ms_of(functools.partial(ask, at, text)))
    return spread(ms)


# ── the replay ────────────────────────────────────────────────────────────────


def replay(
    ask: Callable[[int, Text], None],
    arrivals: Sequence[Arrival],
    texts: Sequence[Text],
    pressure: Pressure,
    poll_s: float = SAMPLE_S,
) -> dict[str, Any]:
    """THE REPLAY of the module note. Each time runs from when the turn was due to its answer. `stopped` is why it ended
    early, None when it did not."""
    ms: list[float] = []
    reason: list[str] = []

    def look() -> None:
        found = pressure()
        # A live verdict in flight is the rack at work beside this, not the rack in trouble.
        if found is not None and found[0] != infer.IN_FLIGHT:
            reason.append(found[1])

    def one(at: int, text: Text, due: float) -> None:
        ask(at, text)
        ms.append((time.perf_counter() - due) * 1000)

    waiting = []
    with Every(poll_s, look), ThreadPoolExecutor(REPLAY_THREADS) as pool:
        began = time.perf_counter()
        for at, (arrival, text) in enumerate(zip(arrivals, texts, strict=True)):
            due = began + arrival.at_s
            while not reason and (left := due - time.perf_counter()) > 0:
                time.sleep(min(left, poll_s))
            if reason:
                break
            waiting.append(pool.submit(one, at, text, due))
        for task in waiting:
            task.result()
    return {**spread(ms), "of": len(arrivals), "stopped": reason[0] if reason else None}


def live_since(base: Path, since: datetime) -> dict[str, Any]:
    """How the live rack's own verdicts did meanwhile: `{n, p50, p90}`."""
    surface = decisions.WORK.surface
    found = latency.read_decisions(base, decisions.WORK, rows.utc_stamp(since)) if surface in ledger.surfaces(base) else []
    return latency.spread([row.ms for row in found if row.cold is not True])


# ── a unit: one process ───────────────────────────────────────────────────────


class Unit(NamedTuple):
    """What one process measures. Everything in it is plain JSON: it crosses to the process as one line."""

    voters: list[dict[str, Any]]
    #: `{name: [question id, …]}`, each timed on a lone voter. None for a start alone.
    sets: dict[str, list[str]] | None = None
    #: `[[[voter, question ids], …], passes_on]` by `System.key`.
    systems: dict[str, list[Any]] = {}
    lengths: list[int] = []
    arrivals: list[list[float]] = []

    @property
    def digest(self) -> str:
        return decisions.digest(self._asdict())[:16]


def opened(
    entry: Mapping[str, Any], base: Path, device: str, text: Text, asked: Mapping[str, Any], machine: Machine
) -> tuple[Member, dict[str, Any]]:
    """The voter, and how long it took: `load_ms` to where it could answer, `cold_start_ms` to its first answer."""
    if entry["kind"] == "kev":  # its environment is built once, and never inside a start
        kev_server.ensure_checkout(base)
    before = around(machine)
    began = time.perf_counter()
    voter = voters.voter_of(entry, device=device, base=base)
    try:
        identity = voter.identity(DATASET, asked)
        load = (time.perf_counter() - began) * 1000
        member = Member(voter)
        member.ask(text, asked)
        cold = (time.perf_counter() - began) * 1000
    except BaseException:
        voter.close()
        raise
    return member, {
        "identity": identity,
        "load_ms": round(load, 1),
        "cold_start_ms": round(cold, 1),
        **busier(before, around(machine)),
    }


def memory_of(machine: Machine, pids: Sequence[int]) -> dict[str, Any]:
    used = machine.usage(pids) if pids else None
    return {} if used is None else {"resident_mb": round(used.memory_mb, 1), "peak_mb": round(used.peak_mb, 1)}


def room_for(unit: Unit) -> float:
    """The memory all of the unit's models need at once, in GB. Loading them one by one would find out too late."""
    laya = sum(entry["kind"] == "laya" for entry in unit.voters)
    kevs = [entry for entry in unit.voters if entry["kind"] == "kev"]
    sizes = [kev_server.SIZES[entry["size"]] if "size" in entry else kev_server.SIZES["4b"] for entry in kevs]
    return sum(size.memory_gb for size in sizes) + (infer.lease_seam.router_gb(laya) if laya else 0.0)


def measure(unit: Unit, base: Path, device: str, *, machine: Machine, pressure: Pressure, say: Say) -> dict[str, Any]:
    """Everything of one unit. A voter that cannot start raises, and what was open is closed."""
    if (needs := room_for(unit)) > 0:
        kev_server.require_memory(" and ".join(entry["name"] for entry in unit.voters), needs)
    known = decisions.known_questions(DATASET)
    pool = public_texts()
    texts = texts_like(pool, unit.lengths)
    if unit.sets is not None or unit.systems:
        machine.read_idle()
    found: dict[str, Any] = {"voters": {}, "sets": {}, "systems": {}}
    members: dict[str, Member] = {}
    first = next(iter(unit.sets.values())) if unit.sets else ["q"]
    try:
        for entry in unit.voters:
            member, started = opened(entry, base, device, pool[0], {name: known[name] for name in first}, machine)
            members[entry["name"]], found["voters"][entry["name"]] = member, started
            say(f"{entry['name']}: first answer after {started['cold_start_ms']:,.0f} ms")
        pids = [pid for member in members.values() for pid in member.voter.pids()]
        if not all(member.voter.pids() for member in members.values()):
            pids = []  # a sum without one of them would read as the whole
        loaded = memory_of(machine, pids)
        for name, ids in (unit.sets or {}).items():
            asks = [(member, {q: known[q] for q in ids}) for member in members.values()]
            found["sets"][name] = {
                "new": unloaded(asking(asks), texts, machine, pids),
                "repeated": repeated(asking(asks), texts[: -(-len(texts) // 4)]),
            }
            say(f"{unit.voters[0]['name']} {name}: p50 {found['sets'][name]['new']['p50_ms']:,.0f} ms")
        for key, (plan, share) in unit.systems.items():
            asks = [(members[voter], {q: known[q] for q in ids}) for voter, ids in plan]
            found["systems"][key] = measure_system(asks, share, unit, pool, texts, base, machine, pressure, pids, say)
        # The most any of it held, the start included. The rest is read at the end, with every cache full.
        found["memory"] = {**memory_of(machine, pids), **({"loaded_mb": loaded["resident_mb"]} if loaded else {})}
    finally:
        for name, member in members.items():
            took = ms_of(member.voter.close)
            found["voters"][name]["unload_ms"] = round(took, 1)
    return found


def measure_system(
    asks: Asks,
    share: float,
    unit: Unit,
    pool: Sequence[Text],
    texts: Sequence[Text],
    base: Path,
    machine: Machine,
    pressure: Pressure,
    pids: Sequence[int],
    say: Say,
) -> dict[str, Any]:
    found: dict[str, Any] = {}
    arrivals = [Arrival(at, int(chars)) for at, chars in unit.arrivals]
    whole = passing(len(texts), share)
    if len(asks) > 1:
        found["in_turn"] = unloaded(asking(asks, whole), texts, machine, pids)
        with ThreadPoolExecutor(len(asks)) as workers:
            found["at_once"] = unloaded(lambda _at, text: ask_at_once(workers, asks, text), texts, machine, pids)
        say(f"together: p50 {found['in_turn']['p50_ms']:,.0f} ms in turn, {found['at_once']['p50_ms']:,.0f} ms at once")
    if arrivals:
        infer.yield_point()  # a rack that is slow already would stop the replay before it said anything
        began, onward = datetime.now(timezone.utc), passing(len(arrivals), share)
        with metered(machine, pids) as used:
            loaded = replay(
                asking(asks, onward),
                arrivals,
                texts_like(pool, [arrival.chars for arrival in arrivals]),
                pressure,
            )
        used.pop("joules")  # the live rack's work is in it
        found["loaded"] = {**loaded, **used, "live": live_since(base, began)}
        say(f"loaded: {loaded['n']} of {loaded['of']} turns{', stopped: ' + loaded['stopped'] if loaded['stopped'] else ''}")
    return found


def _child(argv: Sequence[str]) -> int:
    """The other side of `run_unit`: reads the unit from stdin, writes what it found to the result pipe. It ends when the
    process that started it does, by the pipe that is its stdin, and Kev's server ends with it the same way."""
    lock_fd, out_fd, device = int(argv[0]), int(argv[1]), argv[2]
    unit = Unit(**json.loads(sys.stdin.buffer.readline()))

    def watch() -> None:
        # Not through sys.stdin: a thread that waits inside its buffer aborts the interpreter as it ends.
        while os.read(0, 1):
            pass
        os._exit(FAILED)

    threading.Thread(target=watch, daemon=True).start()
    base = paths.laya_dir()
    if lock_fd >= 0:
        infer.GpuGuard.adopt(lock_fd)
    try:
        found = measure(
            unit,
            base,
            device,
            machine=Machine(),
            pressure=latency.LivePressure(base),
            say=lambda line: aloud(f"  {line}"),
        )
    except (kev_server.KevError, ValueError, OSError, RuntimeError, files.SourceError, SystemExit) as error:
        found = {"failed": infer.why_line(error)}
    with os.fdopen(out_fd, "w", encoding="utf-8") as out:
        json.dump(found, out, allow_nan=False)
    return 0


def run_unit(unit: Unit, device: str) -> dict[str, Any]:
    """`measure` in a fresh process: `{"failed": why}` when it could not. It inherits the gpu slot this process holds."""
    held = infer.HELD.get("gpu")
    lock_fd = held.lock.fileno() if isinstance(held, infer.GpuGuard) else -1
    out, into = os.pipe()
    argv = [sys.executable, "-m", "laya_lab.decision_perf", str(lock_fd), str(into), device]
    fds = [fd for fd in (lock_fd, into) if fd >= 0]
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, pass_fds=fds)
    except OSError:
        os.close(out)
        raise
    finally:
        os.close(into)
    assert proc.stdin is not None
    try:
        with os.fdopen(out, encoding="utf-8") as said:
            with contextlib.suppress(BrokenPipeError):  # it ended before it read: its code says so below
                proc.stdin.write(json.dumps(unit._asdict()).encode() + b"\n")
                proc.stdin.flush()
            raw = said.read()
        code = proc.wait()
    finally:
        with contextlib.suppress(BrokenPipeError):
            proc.stdin.close()
        proc.wait()
    return files.loads(raw) if code == 0 and raw else {"failed": f"its process ended with {code}"}


# ── the whole study ───────────────────────────────────────────────────────────


def units_of(config: Mapping[str, Any], lengths: list[int], arrivals: list[list[float]]) -> dict[str, Unit]:
    """Every process to run, by name, in order: each voter's starts, the voter alone, then the systems of several."""
    entries = {entry["name"]: entry for entry in config["voters"]}
    sets = config["question_sets"]

    def plans(systems: Sequence[System]) -> dict[str, list[Any]]:
        return {one.key: [[[voter, sets[q]] for voter, q in one.asks], one.passes_on] for one in systems}

    out: dict[str, Unit] = {}
    for name, entry in entries.items():
        single = decisions.KINDS[entry["kind"]].one_question
        mine = {q: ids for q, ids in sets.items() if not single or ids == ["q"]} or {decisions.ONE: ["q"]}
        for again in range(1, config["starts"]):
            out[f"{name} · start {again}"] = Unit([entry], lengths=[], arrivals=[])
        alone = [system for system in config["systems"] if [voter for voter, _ in system.asks] == [name]]
        out[name] = Unit([entry], mine, plans(alone), lengths, arrivals)
    for system in config["systems"]:
        if len(system.asks) > 1:
            members = [entries[voter] for voter, _ in system.asks]
            out[f"system {system.key}"] = Unit(members, None, plans([system]), lengths, arrivals)
    return out


def hosted_prices(base: Path) -> dict[str, dict[str, Any]]:
    """What each hosted model's requests were billed, from the spend ledger. A line still held at its most is not a price."""
    raw = files.read_capped(voters.spend_path(base), SPEND_CAP) or b""
    billed = defaultdict(list)
    for line in raw.splitlines():
        row = files.loads(line)
        if isinstance(row, dict) and row.get("billed") is True and files.is_number(row.get("usd")):
            billed[str(row.get("model"))].append(row["usd"])
    return {
        model: {"requests": len(usd), **{f"usd_{n}": round(statistics.fmean(usd) * n, 4) for n in DECISIONS}}
        for model, usd in sorted(billed.items())
    }


def cost_of(timed: Mapping[str, Any]) -> dict[str, Any]:
    """Machine time and energy for each of `DECISIONS`, asked one after another."""
    joules = timed.get("joules_each")
    return {
        str(n): {
            "machine_s": round(timed["mean_ms"] * n / 1000, 1),
            "kwh": None if joules is None else round(joules * n / 3.6e6, 5),
        }
        for n in DECISIONS
    }


def summary_of(config: Mapping[str, Any], units: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """One entry per system: what its row of the table says, or `failed` with why."""
    out = {}
    for system in config["systems"]:
        single = len(system.asks) == 1
        unit = units.get(system.asks[0][0] if single else f"system {system.key}", {})
        if "systems" not in unit:
            out[system.name] = {"win_rule": system.win_rule, "failed": unit.get("failed", "not measured")}
            continue
        found = unit["systems"][system.key]
        timed = unit["sets"][system.asks[0][1]]["new"] if single else found["in_turn"]
        starts = [cold_start(voter, units) for voter, _ in system.asks]
        out[system.name] = {
            "win_rule": system.win_rule,
            "unloaded": timed,
            "at_once": found.get("at_once"),
            "loaded": found.get("loaded"),
            "memory": unit.get("memory", {}),
            "cold_start": {
                "ms": round(sum(start["ms"] for start in starts), 1),
                "load_per_core": None if any(is_busy(start) for start in starts) else max(s["load_per_core"] for s in starts),
            }
            if all(starts)
            else None,
            "per_second": round(1000 / timed["mean_ms"], 2) if timed["mean_ms"] else None,
            "cost": cost_of(timed),
        }
    return out


def is_busy(timed: Mapping[str, Any]) -> bool:
    """Whether a figure was taken on a busy Mac. With no load on record nobody can say it was quiet."""
    load = timed.get("load_per_core")
    return load is None or load > QUIET_LOAD


def cold_start(voter: str, units: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The median of the voter's starts in a process of its own, of the quiet ones when there are any: `{ms, load_per_core}`,
    `{}` without a start."""
    alone = [unit for name, unit in units.items() if voter_of_unit(name) == voter and "voters" in unit]
    starts = [unit["voters"][voter] for unit in alone]
    quiet = [start for start in starts if not is_busy(start)]
    if not starts:
        return {}
    ms = round(statistics.median(start["cold_start_ms"] for start in quiet or starts), 1)
    return {"ms": ms, "load_per_core": max((start["load_per_core"] for start in quiet), default=None)}


def public_part(config: Mapping[str, Any], units: Mapping[str, Mapping[str, Any]], hardware: str) -> dict[str, Any]:
    """`perf.json`: owned by `decision_export.read_perf` — see the note there."""
    out = {}
    for name in [entry["name"] for entry in config["voters"]]:
        unit = units.get(name, {})
        if "sets" not in unit:
            continue
        keys = ("mean_ms", "p50_ms", "p90_ms", "p99_ms")
        start = cold_start(name, units)
        out[name] = {
            **{key: unit["memory"][key] for key in ("resident_mb", "peak_mb") if key in unit["memory"]},
            **({"cold_start_ms": start["ms"]} if start and not is_busy(start) else {}),
            "latency": {q: {key: one["new"][key] for key in keys} for q, one in unit["sets"].items() if not is_busy(one["new"])},
        }
    return {"hardware": hardware, "voters": out}


# ── the table ─────────────────────────────────────────────────────────────────


def _marked(timed: Mapping[str, Any], *keys: str, form: str = ",.0f", per: float = 1) -> str:
    """The figures of one measurement, with a mark when they are of a busy Mac. A dash without one."""
    if not timed:
        return "–"
    return ", ".join(format(timed[key] / per, form) for key in keys) + (" *" if is_busy(timed) else "")


def _cell(value: Any, form: str = ",.0f") -> str:
    return "–" if value is None else format(value, form)


def table_lines(systems: Mapping[str, Mapping[str, Any]], prices: Mapping[str, Mapping[str, Any]]) -> list[str]:
    boards = list(dict.fromkeys(board for one in systems.values() for board in one["win_rule"]))
    head = ["System", *(f"{board}: misses, checked" for board in boards)]
    head += [
        "p50 ms",
        "p99 ms",
        "load a core, free GB",
        "all at once p50, p99",
        "loaded p50, p99",
        "memory MB",
        "peak MB",
        "cold start s",
    ]
    head += ["1,000: s, Wh", "100,000: h, kWh"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    notes = []
    for name, one in systems.items():
        rule = [one["win_rule"].get(board) for board in boards]
        cells = [name, *("–" if r is None else "{:g}/{:g}, {:g}/{:g}".format(*r["misses"], *r["checked"]) for r in rule)]
        if "failed" in one:
            lines.append(
                "| " + " | ".join([*cells, f"not measured: {one['failed']}", *[""] * (len(head) - len(cells) - 1)]) + " |"
            )
            continue
        timed, at_once, loaded, memory, cost = (one[key] or {} for key in ("unloaded", "at_once", "loaded", "memory", "cost"))
        pairs = [_marked(p if p.get("n") else {}, "p50_ms", "p99_ms") for p in (at_once, loaded)]
        small, large = (cost[str(n)] for n in DECISIONS)
        cells += [_marked(timed, key, form=",.1f") for key in ("p50_ms", "p99_ms")]
        cells += [f"{_cell(timed['load_per_core'], '.2f')}, {_cell(timed['free_gb'], ',.1f')}", *pairs]
        cells += [
            _cell(memory.get("resident_mb")),
            _cell(memory.get("peak_mb")),
            _marked(one["cold_start"] or {}, "ms", form=",.1f", per=1000),
        ]
        cells.append(f"{small['machine_s']:,.0f}, {_cell(small['kwh'] and small['kwh'] * 1000, ',.2f')}")
        cells.append(f"{large['machine_s'] / 3600:,.1f}, {_cell(large['kwh'], ',.2f')}")
        lines.append("| " + " | ".join(cells) + " |")
        if loaded.get("stopped"):
            notes.append(f"{name}: the replay stopped after {loaded['n']} of {loaded['of']} turns: {loaded['stopped']}")
    if any(line.count(" *") for line in lines):
        notes.append(f"* taken on a busy Mac, past {QUIET_LOAD} of load a core: `--busy` measures it again")
    if prices:
        lines += ["", "Hosted, as billed per request (the spend ledger):"]
        lines += [
            f"- {model}: {one['usd_1000']:.4f} USD per 1,000, {one['usd_100000']:.2f} USD per 100,000 ({one['requests']} requests)"
            for model, one in prices.items()
        ]
    return [*lines, *([""] if notes else []), *notes]


# ── the command ───────────────────────────────────────────────────────────────


def read_config(path: Path, folder: Path) -> dict[str, Any]:
    raw = files.read_capped(path, decisions.CONFIG_CAP)
    if raw is None:
        raise ValueError(f"no perf config at {path.name}")
    kept = files.read_capped(folder / "study.json", decisions.CONFIG_CAP)
    return check_config(files.loads(raw), decisions.run_config(folder) if kept is not None else None)


def read_report(path: Path) -> dict[str, Any]:
    raw = files.read_capped(path, REPORT_CAP)
    found = files.loads(raw) if raw is not None else {}
    if not isinstance(found, dict) or (found and not isinstance(found.get("units"), dict)):
        raise ValueError(f"{path.name} does not read: move it aside")
    return found


def load_of(found: Mapping[str, Any]) -> float:
    """The busiest load anything in the unit was timed at, past every number when one has none on record."""
    timed = [*found["voters"].values(), *(one["new"] for one in found.get("sets", {}).values())]
    timed += [part for one in found.get("systems", {}).values() for part in one.values()]
    loads = [one.get("load_per_core") for one in timed]
    return max((math.inf if load is None else load for load in loads), default=0.0)


def is_better(new: Mapping[str, Any], old: Mapping[str, Any] | None) -> bool:
    """Whether `new` takes the place of `old`: a failure never does, and of two results the quieter stays."""
    if old is None or "failed" in old:
        return True
    return "failed" not in new and load_of(new) <= load_of(old)


def voter_of_unit(name: str) -> str:
    """A voter's starts and its own unit are one turn at the GPU."""
    return name.partition(" · start ")[0]


def take_turn(unit: Unit, device: str) -> None:
    """The gpu slot, when the unit needs it and this process does not hold it yet. A configured lease cannot be handed to
    another process: there each unit takes its own."""
    kinds = {entry["kind"] for entry in unit.voters}
    if infer.lease_module() is infer.lease_seam and ("kev" in kinds or ("laya" in kinds and device != "cpu")):
        infer.hold_slot("gpu", "mps", infer.lease_module().router_gb(1))


def give_way(more: bool) -> None:
    """Gives the slot back, and leaves it alone for a moment when this process will ask for it again."""
    held = "gpu" in infer.HELD
    infer.release_slots()
    if held and more:
        time.sleep(GIVE_WAY_S)


def perf(config: Mapping[str, Any], folder: Path, base: Path, device: str, *, busy: bool = False, say: Say = aloud) -> int:
    """Measures every unit that has no result yet, and with `busy` those of a busy Mac. 0 when all have one, else `FAILED`."""
    path, hardware = folder / REPORT_FILE, decision_export.machine_label()
    kept = read_report(path)
    if kept and kept.get("hardware") != hardware:
        raise ValueError(f"{path.name} was measured on {kept.get('hardware')!r}, and this machine is {hardware!r}")
    n = config["arrivals"]
    if not kept or str(n) not in kept["arrivals"]:
        # Kept, so that a run taken up again tomorrow goes on with the lengths and arrivals it began with.
        real = arrivals_of(base)
        lengths = [arrival.chars for arrival in real] or [len(text.state) for text in public_texts()]
        kept = kept or {"hardware": hardware, "lengths": lengths_like(lengths, MOST["requests"]), "arrivals": {}, "units": {}}
        kept["arrivals"][str(n)] = [list(arrival) for arrival in busiest(real, n)]
    todo = units_of(config, lengths_like(kept["lengths"], config["requests"]), kept["arrivals"][str(n)])
    done = {name: one for name, one in kept["units"].items() if name in todo and one.get("digest") == todo[name].digest}
    missing = [
        name
        for name in todo
        if name not in done or "failed" in done[name]["found"] or (busy and load_of(done[name]["found"]) > QUIET_LOAD)
    ]
    units: dict[str, Any] = {}
    for name, unit in todo.items():
        if name in missing:
            say(f"[laya-lab] perf: {name}")
            take_turn(unit, device)
            found = {"digest": unit.digest, "at": rows.utc_stamp(), "found": run_unit(unit, device)}
            after = missing[missing.index(name) + 1 :]
            if not after or voter_of_unit(after[0]) != voter_of_unit(name):
                give_way(bool(after))
            if "failed" in found["found"]:
                say(f"  not measured: {found['found']['failed']}")
            if is_better(found["found"], done[name]["found"] if name in done else None):
                done[name] = found
        units = {name: one["found"] for name, one in done.items()}
        kept |= {"units": done, "systems": summary_of(config, units), "hosted": hosted_prices(base)}
        data.atomic_write_text(path, json.dumps(kept, indent=1, allow_nan=False) + "\n")
        data.atomic_write_text(
            folder / decision_export.PERF_FILE, json.dumps(public_part(config, units, hardware), indent=1) + "\n"
        )
    say("\n".join(["", *table_lines(kept["systems"], kept["hosted"])]))
    return FAILED if any("failed" in unit for unit in units.values()) else 0


def command(args: argparse.Namespace) -> int:
    """`laya-lab study perf`. 0 every system measured · 1 refused, or a unit could not be measured · 75 the gpu slot is held."""
    try:
        folder = decisions.run_folder(args.run)
        return perf(read_config(Path(args.config), folder), folder, paths.laya_dir(), args.device, busy=args.busy)
    except (ValueError, OSError, files.SourceError) as error:
        print(f"[laya-lab] study perf: {infer.why_line(error)}")
        return FAILED


if __name__ == "__main__":
    raise SystemExit(_child(sys.argv[1:]))
