"""`laya-lab kev-train`: Kev fine-tuned on this Mac, on rows the label budget lets it have.

    laya-lab kev-train --size 0.8b --arm same-rows --rows 400 --seed 1     what Laya trains on, 400 turns of it
    laya-lab kev-train --size 4b --arm operator-only                       the operator's own labels, all that may train
    laya-lab kev-train --size 0.8b --arm same-rows --dry-run               count the rows; write and train nothing
    laya-lab kev-train --size 4b --smoke                                   20 steps on invented rows: time, memory, loss

WHICH ROWS (`choose`). The training side of Laya's own file (`open_work_data.dataset_path`, split as `train` splits it),
through Laya's own door (`train.withhold_reserve`). `same-rows` takes any label there, with the copies Laya balances its
classes by; `operator-only` takes the turns the operator labelled, once each. `--rows N` is a number of TURNS, those
that fit the temperature included, in an order of the seed's own: 100 rows of a seed are in its 200.
- A reserve, blind-study or golden turn in the file is a fault (an old file, or a wrong one) and nothing starts.
- A turn the decision study scores is no fault: a built file holds some that no Laya has trained on yet. It is left out.
- A turn whose operator label is no longer the file's is left out too.
- What is left is asked again, by key, by state and by turn (`refuse_held`), after everything that chooses.

WHICH QUESTIONS. The served one of every row. READ and NEEDS YOU (`GRADED`, in the study's own words for them) only of a
turn the operator graded four ways: nobody else's label says anything about them.

THE RECORD, `<checkpoint>.data/`, is a Laya checkpoint's (`laya_bridge.rows.record_folder`), and the study reads it:
- `train.jsonl`: the rows that moved the weights. The same file is what `kev.train --data` reads.
- `validation.jsonl`: a slice of the chosen turns that trained nothing. It fits the one temperature, on the served
  question alone, because that is the question a cut is set on.
- `report.json`: the fingerprint of the run, the digests of its keys, its loss curve, times and memory. No text, no key.
The checkpoint itself is `<laya store>/voters/kev-<size>-<arm>-n<rows>-s<seed>-<stamp>`: a study config names it as a Kev
voter's `folder`, and `laya-lab kev <folder>` serves it. Nothing here registers, promotes or serves it.

ONE CHECKPOINT. The store keeps one tuned Kev. With one there, another run is refused, because it may not be scored yet;
`--replace` takes its weights away once the new one is finished, and leaves its record.

WHAT IT STARTS. Kev's own programs from the pinned checkout (`kev_server.py` owns the pin, the environment and why a child
never outlives this process): `kev.train` from the released checkpoint, `kev.benchmark` for the logits of the
validation rows, `scripts/calibrate_checkpoint.py` for the temperature. That script calls rows from the training set
in-distribution and wants to be told so; it writes that into the checkpoint. A fit that ends at the edge of its grid
(`GRID`: few rows, all of them right) found no temperature: the checkpoint then keeps its raw logits. The gpu slot is
held throughout. Kev's bf16 autocast needs CUDA, so here only the frozen weights may be bf16 (`Recipe.weights_dtype`).

WHAT BOUNDS ITS MEMORY. PyTorch compiles a graph for every new tensor shape on this GPU, keeps it until the process ends
(`MPSGraphCache`: no limit, and torch 2.8 has no call that clears it), and `empty_cache` does not reach it. Kev runs a
pass at the length of its longest row, so nearly every pass of real turns was a new shape and the process grew to the
last step, while the tensors stayed flat. `TRAIN` therefore pads each pass to a multiple of `SHAPE_TOKENS`: a full fit
meets some twenty shapes in place of three hundred. It also has Kev lay a pass out on the CPU, because the copies that
do it are small graphs of their own, one for every true length. Kev masks its padding out of every layer, so the
training is the same but for rounding.

THE LIVE RACK COMES FIRST. While a live verdict is being answered the trainer stands still between two layers of a pass
(`Turns` looks, `TRAIN` waits), at most `PAUSE_MAX_S` a verdict. A layer waits for the GPU to finish the one before it,
or the queue would hold seconds of work that no pause can take back.

WHEN IT STOPS. Under `MIN_FREE_GB` of disk or `MIN_FREE_MEMORY_GB` of memory, at the next look (`POLL_S`), and on any
failure or an interrupt. The checkpoint and its record then go: a record without a checkpoint would claim its rows.

Exit 0 · 1 it did not finish · 3 refused · 75 the gpu slot is held.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from laya_lab import siblings  # noqa: F401  (puts laya_bridge and tldrack on sys.path)
from laya_lab import bench, decision_voters, decisions, heldout, infer, kev_server
from laya_lab import open_work_data as source
from laya_lab.data import atomic_write_text, make_private_dirs, open_private, read_jsonl, split_rows, tighten, write_jsonl
from laya_lab.golden import SUITES
from laya_lab.kev_server import KevError, KevRefused
from laya_lab.train import withhold_reserve
from laya_bridge import files, review_data, rows, turns
from laya_bridge.review_log import OperatorFold
from tldrack import open_work

Row = dict[str, Any]

SUITE = SUITES["agent-open-work"]
SAME_ROWS, OPERATOR_ONLY = "same-rows", "operator-only"
ARMS = (SAME_ROWS, OPERATOR_ONLY)
#: The served question's id, in a row and in every study.
SERVED = "q"
#: A panel question of the study → the four-way grade that answers it yes.
GRADED = {"read": "read", "blocked": "you"}

#: Of each class of the chosen turns, the part that fits the temperature, and the least of a class on either side.
VALIDATION_PERCENT = 15
VALIDATION_MIN = 3
#: Fewer turns than this, or than this of one class, is not a fine-tune.
ROWS_MIN = 20
CLASS_MIN = 2 * VALIDATION_MIN

DEVICE = "mps"
SMOKE_STEPS = 20
#: More tokens than any state has (`open_work.STATE_MAX_CHARS`), so Kev's trainer drops no row over its length.
MAX_STATE_TOKENS = 2048
CHECKPOINT_GB = 1.0
MIN_FREE_MEMORY_GB = 2.0
POLL_S = 1.0
#: Every pass is as long as a multiple of this (the module note). Kev's recurrent layers work in chunks of 64 themselves.
SHAPE_TOKENS = 64
#: Seconds between two looks for a live verdict, and the longest a trainer stands still for one: the bridge gives up on
#: a verdict after as long.
LOOK_S = 0.25
PAUSE_MAX_S = 15.0
STEP_TIMEOUT_S = 3600.0
REPORT_FILE = "report.json"
LOG_NAME = "kev-train.log"
TUNED = re.compile(rf"kev-(?:{'|'.join(map(re.escape, kev_server.SIZES))})-(?:{'|'.join(ARMS)})-n\d+-s\d+-\d{{8}}-\d{{6}}")
SMOKE_NAME = "kev-smoke"


@dataclass(frozen=True)
class Recipe:
    """How one size trains here. The rate and the eight records a step are what the released checkpoints' own follow-up
    fine-tunes used (their `head.pt`). How many of them go through at once (`batch`) is time against memory:
    a larger pass takes less time a record here and more memory, so the larger model takes two."""

    batch: int
    accum: int
    weights_dtype: str
    checkpointing: int
    #: Memory that must be available before it starts: the peak once every shape a full fit can meet has been met, and
    #: `MIN_FREE_MEMORY_GB` over it, or `short_of` would stop the fit hours in. lab/README.md has the measurements.
    memory_gb: float
    epochs: int = 2
    lr: float = 2e-5

    @property
    def step_records(self) -> int:
        return self.batch * self.accum


RECIPES = {
    "0.8b": Recipe(batch=8, accum=1, weights_dtype="fp32", checkpointing=1, memory_gb=12.0),
    "4b": Recipe(batch=2, accum=4, weights_dtype="bf16", checkpointing=1, memory_gb=17.0),
}


# ── which rows ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Held:
    """What no row may be, by why: keys and the keys of judged states."""

    reserve: frozenset[str]
    study: frozenset[str]
    golden: frozenset[str]
    #: What the decision study scores: its public sets, and the labelled turns no Laya has trained on.
    evaluation: frozenset[str]
    #: The blind study's turns, for a text it holds under a key nobody has seen.
    drawn: Any

    def why(self, row: Mapping[str, Any]) -> str | None:
        """Why `row` may not train; None when it may. The worst reason first."""
        keys = {str(row.get("key")), rows.state_key(row["state"])}
        if not keys.isdisjoint(self.study) or self.drawn.holds(turns.said_state(*self._said(row))):
            return "study"
        for name in ("reserve", "golden", "evaluation"):
            if not keys.isdisjoint(getattr(self, name)):
                return name
        return None

    @staticmethod
    def _said(row: Mapping[str, Any]) -> tuple[str, str, int]:
        return str(row.get("key")), row["state"], open_work.QUESTION_VERSION


def read_held(base: Path, fold: OperatorFold) -> Held:
    """`Held` now. A source that does not read is a refusal: read as empty, it would let its rows through."""
    _cases, public_code, _cases, private_code = review_data.golden_suites(base, SUITE.name)
    if public_code != files.OK or private_code not in (files.OK, files.MISSING):
        raise KevRefused("a golden suite does not read, so nobody can say which texts are golden")
    clean = heldout.labelled_rows(base, SUITE.name, "merged", fold=fold)
    if clean.reason is not None:
        raise KevRefused(f"{clean.reason}: nobody can say which turns the study scores")
    budget, reserve = source.reserve_held(base, fold)
    found, sides = source.texts(base, source.SURFACE), source.read_sides(base)
    public = [*bench.golden_rows(SUITE.name, SUITE), *(bench.long_rows(SUITE) or ())]
    return Held(
        reserve=reserve,
        study=source.held_out(budget.study, found, sides),
        golden=source.golden_held(base),
        evaluation=source.held_out((key for key, _open, _text in clean.rows), found, sides)
        | {rows.state_key(state) for _id, state, _open in public},
        drawn=source.require_study(base),
    )


def refuse_held(found: Iterable[Mapping[str, Any]], held: Held, reasons: Sequence[str]) -> None:
    """KevRefused when a row may not train for one of `reasons`: counts only, never a key."""
    hits = Counter(why for row in found if (why := held.why(row)) in reasons)
    if hits:
        said = ", ".join(f"{hits[name]} {name}" for name in reasons if hits[name])
        raise KevRefused(f"the training file holds rows that never train ({said}): build it again before a fine-tune")


@dataclass(frozen=True)
class Chosen:
    """The rows of one run, as Kev reads them, and what was left out (counts)."""

    train: list[Row]
    validation: list[Row]
    #: Turns, copies not counted.
    turns: int
    counts: dict[str, int]


def kev_questions(row: Mapping[str, Any], grade: str | None) -> dict[str, Row]:
    """`{id: question with its label}` of a row (the module note: WHICH QUESTIONS)."""
    known = decisions.questions("golden")
    labels = {SERVED: row["expected"][SERVED]}
    if grade is not None:
        labels |= {name: grade == yes for name, yes in GRADED.items()}
    return {name: {**known[name], "label": label, "src": name} for name, label in labels.items()}


def kev_row(row: Mapping[str, Any], grade: str | None) -> Row:
    """A training row of Laya's in the shape `kev.data.load_records` reads, still a training row for `rows.record_keys`."""
    asked = kev_questions(row, grade)
    return {
        "key": row["key"],
        "state": row["state"],
        "questions": asked,
        "expected": {name: question["label"] for name, question in asked.items()},
    }


def validation_row(row: Row) -> Row:
    """The row with the served question alone: what the temperature is fitted on."""
    return {**row, "questions": {SERVED: row["questions"][SERVED]}, "expected": {SERVED: row["expected"][SERVED]}}


def in_order(found: Iterable[Row], seed: int) -> list[Row]:
    """The turns in the seed's own order, which no label and no length moves."""
    return sorted(found, key=lambda row: hashlib.sha256(f"kev-train:{seed}:{rows.state_key(row['state'])}".encode()).digest())


def hold_validation(chosen: Sequence[Row]) -> list[Row]:
    """The first `VALIDATION_PERCENT` of each class of `chosen`, at least `VALIDATION_MIN`."""
    out: list[Row] = []
    for is_open in (True, False):
        side = [row for row in chosen if row["expected"][SERVED] is is_open]
        if len(side) < CLASS_MIN:
            raise KevRefused(f"{len(side)} {'open' if is_open else 'done'} turns: a fine-tune needs {CLASS_MIN} of each class")
        out += side[: max(VALIDATION_MIN, round(len(side) * VALIDATION_PERCENT / 100))]
    return out


def choose(base: Path, arm: str, wanted: int | None, seed: int) -> Chosen:
    """The rows of a run (the module note: WHICH ROWS), or a KevRefused that says in counts what is wrong."""
    fold = source.require_sources(base)
    dataset = source.dataset_path(base)
    if not dataset.is_file():
        raise KevRefused(f"{dataset.name} is not built yet")
    held = read_held(base, fold)
    side = split_rows(read_jsonl(dataset))[0]
    refuse_held(side, held, ("study", "reserve", "golden"))
    side, withheld = withhold_reserve(source.SURFACE, base, side)
    if withheld:
        raise KevRefused(f"{withheld} rows of the label budget's reserve are in the training file")

    counts = Counter({"file": len(side)})
    unique: dict[str, Row] = {}
    copies: dict[str, list[Row]] = {}
    for row in side:
        own, state = row["key"], rows.state_key(row["state"])
        label = fold.labels.get(own) or fold.labels.get(state)
        if held.why(row) is not None:
            counts["scored by the study"] += 1
        elif not fold.skipped.isdisjoint((own, state)) or (label and label["open"] is not row["expected"][SERVED]):
            counts["regraded since"] += 1
        elif arm == OPERATOR_ONLY and label is None:
            counts["not the operator's"] += 1
        else:
            made = kev_row(row, review_data.grade_of(label) if label else None)
            if unique.setdefault(state, made) is not made and arm == SAME_ROWS:
                copies.setdefault(state, []).append(made)

    if wanted is not None and wanted > len(unique):
        raise KevRefused(f"--rows {wanted}: {len(unique)} turns may train in the {arm} arm")
    chosen = in_order(unique.values(), seed)[:wanted]
    if len(chosen) < ROWS_MIN:
        raise KevRefused(f"{len(chosen)} turns: a fine-tune needs {ROWS_MIN}")
    validation = hold_validation(chosen)
    kept = {rows.state_key(row["state"]) for row in validation}
    train: list[Row] = []
    for row in chosen:
        if (state := rows.state_key(row["state"])) not in kept:
            train += [row, *copies.get(state, ())]
    refuse_held([*train, *validation], held, ("study", "reserve", "golden", "evaluation"))
    counts["graded four ways"] = sum(len(row["questions"]) > 1 for row in chosen)
    return Chosen(train, [validation_row(row) for row in validation], len(chosen), dict(counts))


# ── invented rows ─────────────────────────────────────────────────────────────

_FILLER = (
    "The settings page now reads its values from one place.",
    "I moved the retry logic into its own helper and removed the two older copies.",
    "The slow query went from four seconds to under one after the new index.",
    "Every caller of the old function was changed, and the old name is gone.",
    "The import screen shows an error when a file is empty, where it used to hang.",
    "Dates are kept in UTC and shown in the reader's own zone.",
    "The build is a little smaller, because one library is no longer bundled twice.",
    "I checked the change by hand on a narrow window and on a wide one.",
)
_ENDINGS = {
    "you": "I need your answer on the {} name before I can go on.",
    "running": "The {} page is not started yet, and I will do it next.",
    "read": "You asked why the {} was slow: it read the whole table on every visit.",
    "done": "The {} is finished, and all of its tests pass.",
}
_THINGS = ("export", "billing", "search", "login", "report", "upload", "calendar", "invoice")


def invented_rows(n: int, *, graded: bool, seed: int = 0) -> list[Row]:
    """`n` invented turn ends in the form of `choose`'s rows, each with as many characters as a state can have. Plain
    prose, so some 270 tokens each, where the longest real turns have twice that: they do not measure the most a step
    of real rows takes. `graded` ones ask all three questions."""
    out = []
    for i in range(n):
        grade = tuple(_ENDINGS)[i % len(_ENDINGS)]
        text, at = f"Change {seed}-{i}.", i
        while len(text) <= open_work.STATE_MAX_CHARS:
            text, at = f"{text} {_FILLER[(at * 5 + i // 8) % len(_FILLER)]}", at + 1
        state = open_work.decide_state(f"{text} {_ENDINGS[grade].format(_THINGS[i // 4 % len(_THINGS)])}")
        row = {"key": rows.state_key(state), "state": state, "expected": {SERVED: grade in ("you", "running")}}
        out.append(kev_row(row, grade if graded else None))
    return out


# ── running Kev's programs ────────────────────────────────────────────────────

#: Downloads each `repo@revision` it is given.
FETCH = f"""\
{kev_server.WATCH}
from huggingface_hub import snapshot_download
for repo, _, revision in (spec.partition("@") for spec in sys.argv[1:]):
    snapshot_download(repo, revision=revision)
"""
#: What a micro-batch's summed loss and its records are printed after.
LOSS_MARK = "laya-lab-loss "
#: What `Turns` writes to the trainer's stdin.
WAIT, GO = b"-", b"+"
#: `python -m kev.train` with three changes. It prints the loss of every micro-batch: Kev's own line is a mean over ten
#: steps, and a short run ends before the second one. It pads every pass to a multiple of its first argument, and it
#: stands still between two layers while it is told to (the module note owns both). Its stdin also does `WATCH`'s work.
TRAIN = f"""\
import os, sys, threading
go = threading.Event()
go.set()
def watch():
    while said := os.read(0, 1): go.clear() if said == {WAIT!r} else go.set()
    os._exit(0)
threading.Thread(target=watch, daemon=True).start()
multiple = int(sys.argv.pop(1))
import kev.shared_prefix as shared
import kev.train as trainer
inner, hidden, forward, step = trainer.batch_loss, shared.branch_hidden, shared._forward, shared._step
def told(model, a, batch, *rest):
    loss, terms = inner(model, a, batch, *rest)
    print("{LOSS_MARK}" + repr(float(terms["ce"])), len(batch), flush=True)
    return loss, terms
def on_cpu(lm, splits, pad_id, device):
    return hidden(lm, splits, pad_id, "cpu")
def padded(base, s_ids, s_pos, s_real, b_ids, b_pos, b_real, owner):
    left, right = (-s_ids.shape[1] % multiple, 0), (0, -b_ids.shape[1] % multiple)  # the sides Kev pads them on
    states = [shared.F.pad(part, left) for part in (s_ids, s_pos, s_real)]
    branches = [shared.F.pad(part, right) for part in (b_ids, b_pos, b_real)]
    return forward(base, *[part.to("{DEVICE}") for part in (*states, *branches, owner)])
def in_turn(*args):
    shared.torch.mps.synchronize()
    go.wait()
    return step(*args)
trainer.batch_loss, shared.branch_hidden, shared._forward, shared._step = told, on_cpu, padded, in_turn
trainer.main()
"""
MODULE = f"{kev_server.WATCH}\nrunpy.run_module(sys.argv.pop(1), run_name='__main__', alter_sys=True)\n"
SCRIPT = f"{kev_server.WATCH}\nsys.argv.pop(0)\nrunpy.run_path(sys.argv[0], run_name='__main__')\n"

CALIBRATE = "scripts/calibrate_checkpoint.py"
#: The ends of the grid that script fits on (`kev.metrics.fit_temperature`).
GRID = (0.25, 4.0)

#: Darwin's `RUSAGE_INFO_V4`: 16 bytes of uuid, then 64-bit counters. The 29th is the most memory the process ever had.
_RUSAGE_INFO_V4, _RUSAGE_WORDS, _RUSAGE_PEAK = 4, 64, 2 + 28


def peak_memory(pid: int) -> int | None:
    """The most memory `pid` has had so far, in bytes, GPU buffers included (Apple Silicon has one memory, and the
    process's resident size leaves them out). None when it cannot be read."""
    if sys.platform != "darwin":
        return None
    found = (ctypes.c_uint64 * _RUSAGE_WORDS)()
    try:
        failed = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage(pid, _RUSAGE_INFO_V4, ctypes.byref(found))
    except (OSError, AttributeError):
        return None
    return None if failed else int(found[_RUSAGE_PEAK]) or None


def short_of(base: Path) -> str | None:
    """What the machine has run short of; None while it has enough of both."""
    disk, memory = kev_server.free_disk_gb(base), kev_server.available_memory_gb()
    if disk < kev_server.MIN_FREE_GB:
        return f"{disk:.1f} GB of disk is free and {kev_server.MIN_FREE_GB:.0f} stay free"
    if memory is not None and memory < MIN_FREE_MEMORY_GB:
        return f"{memory:.1f} GB of memory is available and {MIN_FREE_MEMORY_GB:.0f} stay free"
    return None


class Turns:
    """Tells a trainer to stand still while a live verdict is being answered, and counts what that took. The held slot
    says when (`should_yield`). Only a verdict in flight counts: "slow" can last for minutes, and a fit has one night."""

    def __init__(self, stdin: int) -> None:
        self._stdin = stdin
        self._asked: float | None = None  # since when a verdict has been in flight
        self._paused: float | None = None  # since when the trainer stands still
        self.pauses, self.seconds = 0, 0.0

    def look(self) -> None:
        held, now = infer.HELD.get("gpu"), time.monotonic()
        reason = held.should_yield() if held is not None else None
        if reason is None or reason[0] != infer.IN_FLIGHT:
            self._asked = None
        elif self._asked is None:
            self._asked = now
        wait = self._asked is not None and now - self._asked < PAUSE_MAX_S
        if wait and self._paused is None:
            self._paused, self.pauses = now, self.pauses + 1
            self._tell(WAIT)
        elif not wait and self._paused is not None:
            self.seconds, self._paused = self.seconds + now - self._paused, None
            self._tell(GO)

    def _tell(self, word: bytes) -> None:
        with contextlib.suppress(BrokenPipeError):  # it ended just now, and its exit code says how
            os.write(self._stdin, word)


@dataclass(frozen=True)
class Ran:
    """What one program took: the most memory it had, and how often and how long it stood still for the live rack."""

    peak: int | None
    pauses: int
    paused_seconds: float


@dataclass(frozen=True)
class Machine:
    """Where Kev's programs run: the store, the pinned checkout, and the log each one writes over."""

    base: Path
    checkout: Path

    @property
    def log(self) -> Path:
        return self.base / kev_server.VOTERS_DIRNAME / LOG_NAME

    def run(
        self,
        what: str,
        program: str,
        *args: str,
        offline: bool = True,
        timeout: float | None = STEP_TIMEOUT_S,
        in_turn: bool = False,
    ) -> Ran:
        """One program to its end. KevError when it fails, takes longer than `timeout`, or the machine runs short under
        it. Whatever ends this call ends the program. `in_turn`: it is `TRAIN`, which knows what `Turns` tells it."""
        argv = [str(self.checkout / ".venv" / "bin" / "python"), "-c", program, *args]
        began, peak = time.monotonic(), None
        with open_private(self.log, "w") as out:
            try:
                proc = subprocess.Popen(
                    argv,
                    cwd=self.checkout,
                    env=kev_server.child_env(offline),
                    stdin=subprocess.PIPE,
                    stdout=out,
                    stderr=out,
                    start_new_session=True,
                    umask=0o077,
                )
            except OSError as error:
                raise KevError(f"{what} did not start ({type(error).__name__})") from None
        assert proc.stdin is not None  # it was asked for above
        turns, next_poll = Turns(proc.stdin.fileno()), began
        try:
            while proc.poll() is None:
                if in_turn:
                    turns.look()
                if (now := time.monotonic()) >= next_poll:
                    next_poll = now + POLL_S
                    peak = peak_memory(proc.pid) or peak
                    if (short := short_of(self.base)) is not None:
                        raise KevError(f"{what} was stopped: {short}")
                    if timeout is not None and now - began > timeout:
                        raise KevError(f"{what} took longer than {timeout:.0f} s")
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(min(LOOK_S, POLL_S) if in_turn else POLL_S)
        finally:
            kev_server.end_group(proc)
            proc.stdin.close()
        if proc.returncode != 0:
            raise KevError(f"{what} exited {proc.returncode}: {kev_server.last_words(self.log)}")
        return Ran(peak, turns.pauses, turns.seconds)


# ── one run ───────────────────────────────────────────────────────────────────


def loss_curve(passes: Sequence[tuple[float, int]], records: int, step_records: int) -> list[float]:
    """The mean loss of each optimizer step, from the summed loss and the size of each pass: a step takes
    `step_records` records, and an epoch's last one what is left of its `records`."""
    steps, total, seen, epoch = [], 0.0, 0, 0
    for loss, n in passes:
        total, seen, epoch = total + loss, seen + n, epoch + n
        if seen >= step_records or epoch >= records:
            steps.append(round(total / seen, 4))
            total, seen, epoch = 0.0, 0, epoch % records
    return steps


def read_passes(log: Path) -> list[tuple[float, int]]:
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    found = [line.removeprefix(LOSS_MARK).split() for line in lines if line.startswith(LOSS_MARK)]
    return [(float(loss), int(n)) for loss, n in found]


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def key_digest(found: Iterable[Mapping[str, Any]]) -> str:
    """The identity of a set of rows by their keys, in no order."""
    return digest(sorted({key for row in found for key in (row["key"], rows.state_key(row["state"]))}))


def released(size: kev_server.Size) -> str:
    return f"{size.repo}@{size.revision}"


def train_args(size: kev_server.Size, recipe: Recipe, seed: int, max_steps: int | None) -> list[str]:
    """`kev.train`'s arguments but for the two paths: the part of a run's identity that is no row."""
    flags = {
        "base": size.base,
        "base_revision": size.base_revision,
        "init_from": released(size),
        "epochs": recipe.epochs,
        "lr": recipe.lr,
        "batch": recipe.batch,
        "accum": recipe.accum,
        "weights_dtype": recipe.weights_dtype,
        "checkpointing": recipe.checkpointing,
        "shared_prefix": 1,
        "max_state": MAX_STATE_TOKENS,
        "max_steps": max_steps or 0,
        "device": DEVICE,
        "seed": seed,
    }
    return [word for name, value in flags.items() for word in (f"--{name}", str(value))]


def calibrate(machine: Machine, out: Path, scored: Path) -> tuple[float, bool]:
    """The temperature now in the checkpoint, and whether the rows gave it (the module note)."""

    def write(*how: str) -> float:
        machine.run("Kev's calibration", SCRIPT, CALIBRATE, "--run", str(out), "--rows", str(scored), *how)
        found = re.search(r"wrote temperature ([0-9.]+)", machine.log.read_text(encoding="utf-8", errors="replace"))
        if found is None:
            raise KevError(f"Kev's calibration wrote no temperature: {kev_server.last_words(machine.log)}")
        return float(found[1])

    temperature = write("--allow-in-distribution")
    if GRID[0] < temperature < GRID[1]:
        return temperature, True
    return write("--temperature", "1.0", "--reason", "the validation rows bound no temperature"), False


def fine_tune(machine: Machine, out: Path, chosen: Chosen, args: Sequence[str], step_records: int) -> dict[str, Any]:
    """`out` trained on `chosen` and calibrated, with its record beside it, and what was measured on the way."""
    work = rows.record_folder(out)
    write_jsonl(work / rows.TRAIN_FILE, chosen.train)
    write_jsonl(work / "validation.jsonl", chosen.validation)
    began = time.monotonic()
    data = ("--data", str(work / rows.TRAIN_FILE), "--out", str(out))
    ran = machine.run("kev.train", TRAIN, str(SHAPE_TOKENS), *data, *args, timeout=None, in_turn=True)
    wall = time.monotonic() - began
    said = files.loads((out / "training_metrics.json").read_bytes())
    passes = read_passes(machine.log)
    if said["requested_records"] % len(chosen.train) or not passes:
        raise KevError("kev.train did not train on every row it was given: its record would be wrong")
    seconds = [float(step) for step in said["step_seconds"]]
    scored = work / "calibration"
    machine.run(
        "kev.benchmark", MODULE, "kev.benchmark", "--run", str(out), "--data", str(work / "validation.jsonl"),
        "--out", str(scored), "--device", DEVICE,
    )  # fmt: skip
    temperature, was_fitted = calibrate(machine, out, scored / "rows.json")
    return {
        "steps": len(seconds),
        "seconds_per_step": round(statistics.median(seconds), 2),
        "step_seconds": seconds,
        "wall_seconds": round(wall, 1),
        "peak_memory_gb": None if ran.peak is None else round(ran.peak / kev_server.GB, 2),
        "pauses": ran.pauses,
        "paused_seconds": round(ran.paused_seconds, 1),
        "loss": loss_curve(passes, len(chosen.train), step_records),
        "temperature": temperature,
        "temperature_fitted": was_fitted,
    }


def ends(loss: Sequence[float]) -> tuple[float, float]:
    """The mean loss of the first and of the last quarter of the steps."""
    n = math.ceil(len(loss) / 4)
    return statistics.fmean(loss[:n]), statistics.fmean(loss[-n:])


def told(name: str, measured: Mapping[str, Any]) -> str:
    first, last = ends(measured["loss"])
    peak = measured["peak_memory_gb"]
    return (
        f"[laya-lab] kev-train: {name} · {measured['steps']} steps · {measured['seconds_per_step']:.2f} s per step (median) · "
        f"peak memory {'unknown' if peak is None else f'{peak:.1f} GB'} · "
        f"paused {measured['pauses']}× for the live rack ({measured['paused_seconds']:.0f} s) · loss {first:.3f} → {last:.3f} "
        f"({'falls' if last < first else 'does not fall'}) · temperature {measured['temperature']:.2f}"
        + ("" if measured["temperature_fitted"] else " (raw logits: the validation rows bound none)")
    )


def training_report(folder: Path) -> dict[str, Any] | None:
    """The report lives beside the weights so it survives their replacement."""
    try:
        raw = files.read_capped(rows.record_folder(folder) / REPORT_FILE, 1024 * 1024)
        report = files.loads(raw) if raw is not None else None
    except (files.SourceError, ValueError, RecursionError):
        return None
    return report if isinstance(report, dict) else None


def tuned(base: Path) -> list[Path]:
    """The tuned Kev checkpoints of the store: by name, so neither the checkout nor another voter is ever one."""
    folder = base / kev_server.VOTERS_DIRNAME
    found = sorted(folder.iterdir()) if files.is_real_dir(folder) else []
    return [path for path in found if TUNED.fullmatch(path.name) and files.is_real_dir(path)]


def remove(*folders: Path) -> None:
    for folder in folders:
        if files.is_real_dir(folder):
            shutil.rmtree(folder)


def require_room(base: Path, target: kev_server.Target) -> None:
    kev_server.require_disk(base, target)
    free, need = kev_server.free_disk_gb(base), kev_server.MIN_FREE_GB + CHECKPOINT_GB
    if free < need:
        raise KevRefused(f"a checkpoint needs {need:.1f} GB of free disk and {free:.1f} is free: {need - free:.1f} GB short")


def train(base: Path, size: str, out: Path, chosen: Chosen, args: Sequence[str], recipe: Recipe) -> dict[str, Any]:
    """`fine_tune` with all it needs in place and the gpu slot held. A run that does not finish leaves nothing."""
    target = kev_server.resolve_target(size)
    if out.exists() or rows.record_folder(out).exists():
        raise KevRefused(f"{out.name} is in the store already")  # before anything here may be taken back
    require_room(base, target)
    machine = Machine(base, kev_server.ensure_checkout(base))
    make_private_dirs(out.parent)
    if not kev_server.weights_cached(target):
        specs = (released(target.size), f"{target.size.base}@{target.size.base_revision}")
        machine.run("the download", FETCH, *specs, offline=False, timeout=kev_server.DOWNLOAD_TIMEOUT_S)
    with kev_server.gpu_slot(recipe.memory_gb, out.name):
        require_room(base, target)  # again: the wait for the slot may have been long
        kev_server.require_memory(f"fine-tuning {target.name}", recipe.memory_gb)
        try:
            return fine_tune(machine, out, chosen, args, recipe.step_records)
        except BaseException:
            remove(out, rows.record_folder(out))
            raise


def smoke(base: Path, size: str, arm: str) -> int:
    """`SMOKE_STEPS` steps on invented rows, and what they took. Its checkpoint goes at once."""
    recipe = RECIPES[size]
    made = invented_rows(SMOKE_STEPS * recipe.step_records + 20, graded=arm == OPERATOR_ONLY)
    chosen = Chosen(made[20:], [validation_row(row) for row in made[:20]], len(made), {})
    out = base / kev_server.VOTERS_DIRNAME / SMOKE_NAME
    remove(out, rows.record_folder(out))  # what a killed smoke test left
    measured = train(base, size, out, chosen, train_args(kev_server.SIZES[size], recipe, 0, SMOKE_STEPS), recipe)
    remove(out, rows.record_folder(out))
    print(told(f"kev-{size} · smoke test, invented rows, {len(made[0]['questions'])} question(s) each", measured))
    return 0


def report_of(name: str, size: str, arm: str, seed: int, chosen: Chosen, args: Sequence[str], out: Path) -> dict[str, Any]:
    """Who this checkpoint is: what made it, and of which rows. No text and no key."""
    made_of = {
        "kev": kev_server.KEV_COMMIT,
        "from": released(kev_server.SIZES[size]),
        "args": list(args),
        "arm": arm,
        "seed": seed,
        "question_version": open_work.QUESTION_VERSION,
        "rows": {
            part: {"rows": len(found), "keys": key_digest(found), "content": digest(found)}
            for part, found in (("train", chosen.train), ("validation", chosen.validation))
        },
    }
    return {
        "checkpoint": name,
        "at": rows.utc_stamp(),
        "fingerprint": digest(made_of),
        **made_of,
        "turns": chosen.turns,
        "counts": chosen.counts,
        "recipe": asdict(RECIPES[size]),
        "revision": decision_voters.folder_digest(out),
    }


def fit(base: Path, size: str, arm: str, wanted: int | None, seed: int, *, dry_run: bool, replace: bool) -> int:
    before = tuned(base)
    if before and not (replace or dry_run):
        raise KevRefused(f"{before[-1].name} is in the store, which keeps one: score it, then --replace takes its weights away")
    chosen = choose(base, arm, wanted, seed)
    left = " · ".join(f"{n} {name}" for name, n in chosen.counts.items())
    questions = sum(len(row["questions"]) for row in chosen.train)
    print(
        f"[laya-lab] kev-train: {arm} · {chosen.turns} turns: {len(chosen.train)} training rows ({questions} questions), "
        f"{len(chosen.validation)} for the temperature · {left}"
    )
    if dry_run:
        print("[laya-lab] kev-train: dry run, nothing was written")
        return 0
    recipe = RECIPES[size]
    name = f"kev-{size}-{arm}-n{chosen.turns}-s{seed}-{datetime.now():%Y%m%d-%H%M%S}"
    out = base / kev_server.VOTERS_DIRNAME / name
    args = train_args(kev_server.SIZES[size], recipe, seed, None)
    measured = train(base, size, out, chosen, args, recipe)
    report = {**report_of(name, size, arm, seed, chosen, args, out), "measured": measured}
    atomic_write_text(rows.record_folder(out) / REPORT_FILE, json.dumps(report, indent=2, allow_nan=False) + "\n")
    tighten(base)
    for old in before:
        remove(old)
        print(f"[laya-lab] kev-train: took away the weights of {old.name}; its record stays")
    print(told(name, measured))
    print(f"[laya-lab] kev-train: a study config names it as a Kev voter's folder: {kev_server.VOTERS_DIRNAME}/{name}")
    return 0


def run(
    base: Path,
    size: str,
    arm: str,
    *,
    wanted: int | None = None,
    seed: int = 0,
    dry_run: bool = False,
    replace: bool = False,
    smoke_test: bool = False,
) -> int:
    """`laya-lab kev-train`: the exit code of the module note."""
    try:
        if smoke_test:
            return smoke(base, size, arm)
        return fit(base, size, arm, wanted, seed, dry_run=dry_run, replace=replace)
    except KevError as error:
        print(f"[laya-lab] kev-train: {error}", file=sys.stderr)
        return error.code
