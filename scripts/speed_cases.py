"""What a speed case is, the result it leaves, and how two results are paired: the contract every probe of `speed.py` shares.

    python3 scripts/speed.py --machine <label> --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case <name>

A CASE IS A MODULE (`REGISTRY`). Each measuring case is one file beside this one that holds `CASE`, a `Case`: its metrics, its
counters and a `run(trial)`. `speed.py` does the rest: for each run it starts a sealed rack of its own, fills it
(`speed_fixture.py`), calls `run`, stops the rack and counts what was written outside it. A name whose file is not there yet is
MISSING. It is never skipped in silence and never read as zero: `all` names it and exits 1. A file that is there and does not
load is a failure, not a missing case.

WHAT A CASE REPORTS, through its `Trial`:

- `observe(metric, value)`, once for each timed observation. A tail is told only from `P95_SAMPLES_MIN` of them in one trial;
  with fewer it is printed and marked `sparse`, with its count;
- `miss(metric, why)` for an observation that never came: a timeout, a lost key. A miss fails its trial and is counted. No
  number is made up for it;
- `count(counter, n)`, or `watch(counter, read)` for one that something else keeps: `read` is called now and when the trial
  ends, and the difference is what is stored. A counter is a promise about HOW a result came: reads of a cache, answers that were
  stale, commands that were started. A declared counter that nothing reported is stored as null, `not reported`. One in
  `must_be_zero` fails its trial when it is not zero, and also when it was not reported;
- `condition(name, value)` for what two results must agree on to be compared, such as whether a trace was recorded;
- `private_file(name)` for a raw file, such as a trace: it goes beside the result and nowhere else.

A BLOCK is one invocation: one case, `--runs` trials, one JSON file of format `FORMAT`. It holds every sample, because a
summary of summaries cannot be paired. Blocks are immutable. A reader refuses a format it does not know.

THE STORE IS PRIVATE. Raw samples, traces and failure texts can hold local paths, so they stay out of every repository:
`~/.local/state/tldrack-speed`, or `--store`, or `TLDRACK_SPEED_STORE`. All worktrees share it, which is what lets a candidate be
held to a base that another worktree measured. Directories are 0700 and files 0600:

    <store>/<case>/<UTC start>-<commit, 12 digits>-<block id>.json
    <store>/<case>/<UTC start>-<commit, 12 digits>-<block id>/<private file>

A PAIR is trial n of one block and trial n of another. Two blocks are paired only when nothing but the product may differ
(`mismatches`): the same case, machine, fixture, harness, conditions, tools and number of runs, each trial whole. For each metric
the summary has the paired differences of the trials' p50 and p95, the median of them, and how many trials got better.
Two blocks of ONE product are an A/A pair, and their largest absolute difference is the noise this machine shows. A pair
summary judges nothing: it prints counts and differences, and whether a saving is a win is decided against that noise.

Stdlib only, like `speed.py`.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import os
import re
import secrets
import statistics
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from speed_fixture import BusyRack

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent

#: The version of a block's JSON. A field that changes its meaning raises it. One that is only added does not.
FORMAT = 1
#: The fewest observations of one trial that a p95 is told from without the mark `sparse`.
P95_SAMPLES_MIN = 20

STORE_ENV = "TLDRACK_SPEED_STORE"
NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
STEM_RE = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{12}-[0-9a-f]{8}")

#: Every measuring case: the module that holds it, and what it answers. A case is added here, and its module may come later.
REGISTRY: dict[str, tuple[str, str]] = {
    "fixture": ("speed_fixture", "the busy rack itself: its counts, its seal, and how alike two replays of it are"),
    "terminals": ("speed_terminal", "a press to the first right content and the first accepted key, on each launch path"),
    "browser": ("speed_browser", "opening, typing and scrolling in Chrome"),
    "freshness": ("speed_freshness", "a change at its source to the row that shows it"),
    "audit": ("speed_audit", "paired isolations of retained chat, mirrored plans and the page return burst"),
    "waits": ("speed_compare", "what the operator waits for, short enough to hold an older checkout to this one: --base"),
    "bridge": ("speed_bridge", "the bridge's own time: its routes, its processes and its memory"),
}
#: The modes: they measure nothing of their own.
MODES = {
    "all": "every measuring case, one after another; one that is missing or fails is named and fails the run",
    "compare": "measure nothing: the before-and-after table of the newest comparison, or without one the newest pair of each case",
}

#: What decides how every case is measured. A block's `harness` is the digest of these and of its case's own files.
HARNESS_FILES = (
    "scripts/speed.py",
    "scripts/speed_cases.py",
    "scripts/speed_fixture.py",
    "scripts/dev_rack.py",
    "scripts/review_double.py",
    "ui/tests/e2e/lead_double.py",
)


class CaseError(RuntimeError):
    """A case, a block or the store is not what this file says it is."""


# -- the arithmetic ------------------------------------------------------------


def percentile(values: Sequence[float], q: float) -> float:
    """The `q`th percentile (0–100) of `values`, linear between the two nearest ranks: the
    `inclusive` method of `statistics.quantiles`, so p50 of an even count is the mean of the middle two."""
    if not values:
        raise ValueError("a percentile of no values")
    if not 0 <= q <= 100:
        raise ValueError(f"a percentile is 0 to 100, not {q}")
    ordered = sorted(values)
    rank = (len(ordered) - 1) * q / 100
    low = math.floor(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


# -- a case --------------------------------------------------------------------


@dataclass(frozen=True)
class Metric:
    """One thing a case times or measures. `primary`: a run without it is not whole."""

    name: str
    what: str
    unit: str = "ms"
    better: str = "lower"
    primary: bool = True

    def __post_init__(self) -> None:
        if not NAME_RE.fullmatch(self.name) or self.better not in ("lower", "higher"):
            raise CaseError(f"not a metric: {self.name!r}, better {self.better!r}")


@dataclass(frozen=True)
class Case:
    """What a case module holds as `CASE` (module docstring § A CASE IS A MODULE). `files`: what else decides how it
    measures, from the root of the checkout, such as a browser script. `headline`: a sentence of the case's own about a block, such
    as what it proved. It is printed after the fixture's line, and is never part of the block."""

    name: str
    run: Callable[[Trial], None]
    metrics: tuple[Metric, ...]
    counters: tuple[str, ...] = ()
    must_be_zero: tuple[str, ...] = ()
    files: tuple[str, ...] = ()
    headline: Callable[[Block], str] | None = None

    def __post_init__(self) -> None:
        names = [metric.name for metric in self.metrics]
        counters = [*self.counters, *self.must_be_zero]
        if len(set(names)) != len(names) or len(set(counters)) != len(counters):
            raise CaseError(f"case {self.name} declares a metric or a counter twice")
        bad = [name for name in (self.name, *counters) if not NAME_RE.fullmatch(name)]
        if bad:
            raise CaseError(f"case {self.name} has a name that is not one: {', '.join(map(repr, bad))}")


def load_case(name: str, registry: Mapping[str, tuple[str, str]] | None = None, scripts: Path = SCRIPTS) -> Case | None:
    """The case `name`, or None while its module is not there. A module that is there and broken raises."""
    module_name, _what = (REGISTRY if registry is None else registry)[name]
    if not (scripts / f"{module_name}.py").is_file():
        return None
    case = getattr(importlib.import_module(module_name), "CASE", None)
    if not isinstance(case, Case) or case.name != name:
        raise CaseError(f"{module_name}.py holds no CASE named {name}")
    return case


# -- a trial -------------------------------------------------------------------


class Trial:
    """One run of a case on a busy rack of its own, and what came of it."""

    def __init__(self, case: Case, number: int, busy: BusyRack, private: Path) -> None:
        self.case, self.number, self.busy = case, number, busy
        self.samples: dict[str, list[float]] = {metric.name: [] for metric in case.metrics}
        self.misses: dict[str, list[str]] = {metric.name: [] for metric in case.metrics}
        self.counters: dict[str, float | None] = dict.fromkeys((*case.counters, *case.must_be_zero))
        self.conditions: dict[str, str] = {}
        self._private = private
        self._watched: list[tuple[str, Callable[[], float], float]] = []

    def observe(self, metric: str, value: float) -> None:
        if metric not in self.samples:
            raise CaseError(f"case {self.case.name} declares no metric {metric!r}")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise CaseError(f"{metric}: {value!r} is no number")
        self.samples[metric].append(float(value))

    def miss(self, metric: str, why: str) -> None:
        if metric not in self.misses:
            raise CaseError(f"case {self.case.name} declares no metric {metric!r}")
        self.misses[metric].append(why)

    def count(self, counter: str, n: float = 1) -> None:
        if counter not in self.counters:
            raise CaseError(f"case {self.case.name} declares no counter {counter!r}")
        self.counters[counter] = (self.counters[counter] or 0) + n

    def watch(self, counter: str, read: Callable[[], float]) -> None:
        """Count by what `read` gains from now to the end of the trial."""
        self.count(counter, 0)
        self._watched.append((counter, read, read()))

    def condition(self, name: str, value: str) -> None:
        self.conditions[name] = value

    def private_file(self, name: str) -> Path:
        """Where this trial keeps the raw file `name`: `run-<n>-<name>` in the block's own private directory."""
        if not FILE_RE.fullmatch(name):
            raise CaseError(f"not a private file's name: {name!r}")
        self._private.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self._private / f"run-{self.number}-{name}"

    def settle(self) -> None:
        """Read each watched counter for the last time."""
        for counter, read, before in self._watched:
            self.count(counter, read() - before)
        self._watched.clear()

    def problems(self) -> list[str]:
        """Why this trial does not count, or nothing."""
        found = [f"{name}: {len(whys)} missed, first: {whys[0]}" for name, whys in self.misses.items() if whys]
        found += [f"{m.name}: never observed" for m in self.case.metrics if m.primary and not self.samples[m.name]]
        for name in self.case.must_be_zero:
            value = self.counters[name]
            if value != 0:
                found.append(f"{name} must be 0 and " + ("was not reported" if value is None else f"is {value:g}"))
        return found


@dataclass
class TrialResult:
    """A trial as a block stores it. `failure`: why it does not count. `fixture`: the digest of what was on its rack. `counts`:
    the same, as the bridge answered them."""

    run: int
    owned: bool = False
    fixture: str | None = None
    failure: str | None = None
    seconds: float = 0.0
    counts: dict[str, int] = field(default_factory=dict)
    foreign_writes: int | None = None
    #: Files of the operator's that changed meanwhile and were too large to search (`speed_fixture.py` § WHAT A FOREIGN WRITE IS).
    unread_files: int = 0
    samples: dict[str, list[float]] = field(default_factory=dict)
    misses: dict[str, list[str]] = field(default_factory=dict)
    counters: dict[str, float | None] = field(default_factory=dict)
    conditions: dict[str, str] = field(default_factory=dict)

    @property
    def whole(self) -> bool:
        return self.owned and self.failure is None and self.foreign_writes == 0


@dataclass
class Block:
    """One invocation's result (module docstring § A BLOCK). `product`: the digest of what is measured. `commit` only names
    it for a person: one product can be under two commits, and one commit can carry two products while it is edited."""

    case: str
    machine: str
    started_at: str
    commit: str
    product: str
    harness: str
    tools: dict[str, str]
    metrics: list[dict[str, Any]]
    trials: list[TrialResult] = field(default_factory=list)
    must_be_zero: list[str] = field(default_factory=list)
    #: Of a comparison (`speed_compare.py`): the name both its blocks share, which side this is, and the runs that did not count and
    #: were made again.
    comparison: str = ""
    side: str = ""
    set_aside: list[TrialResult] = field(default_factory=list)
    id: str = field(default_factory=lambda: secrets.token_hex(4))
    format: int = FORMAT

    @property
    def stem(self) -> str:
        return f"{self.started_at}-{self.commit[:12]}-{self.id}"

    @property
    def whole(self) -> bool:
        return bool(self.trials) and all(trial.whole for trial in self.trials)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=1, sort_keys=True) + "\n"

    @classmethod
    def from_json(cls, text: str) -> Block:
        try:
            body = json.loads(text)
        except ValueError as exc:
            raise CaseError(f"not a block: {exc}") from exc
        if not isinstance(body, dict) or body.get("format") != FORMAT:
            known = body.get("format") if isinstance(body, dict) else None
            raise CaseError(f"not a block of format {FORMAT} (it says {known!r})")
        try:
            trials = [TrialResult(**trial) for trial in body.pop("trials")]
            set_aside = [TrialResult(**trial) for trial in body.pop("set_aside", [])]
            return cls(**body, trials=trials, set_aside=set_aside)
        except (KeyError, TypeError) as exc:
            raise CaseError(f"not a block of format {FORMAT}: {exc}") from exc


def now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def new_block(case: Case, machine: str, commit: str, product: str, tools: dict[str, str]) -> Block:
    """A block with no trials yet, stamped now."""
    metrics = [asdict(metric) for metric in case.metrics]
    zero = list(case.must_be_zero)
    return Block(case.name, machine, now_stamp(), commit, product, harness_digest(case), tools, metrics, must_be_zero=zero)


def digest_files(paths: Iterable[Path], root: Path = ROOT) -> str:
    """One digest of `paths`, by name and bytes, in the order of their names. A file that is not there raises."""
    found = hashlib.sha256()
    for path in sorted(paths):
        body = path.read_bytes()
        found.update(f"{path.relative_to(root)}\0{len(body)}\0".encode() + body)
    return found.hexdigest()


def harness_digest(case: Case, root: Path = ROOT) -> str:
    own = f"scripts/{REGISTRY[case.name][0]}.py" if case.name in REGISTRY else None
    names = {*HARNESS_FILES, *case.files, *([own] if own else [])}
    return digest_files([root / name for name in names], root)


# -- the store -----------------------------------------------------------------


def store_dir(given: Path | None = None) -> Path:
    """The private store (module docstring § THE STORE IS PRIVATE). One inside this checkout is refused: a raw result is
    never a `git add` away from being published."""
    named = os.environ.get(STORE_ENV)
    found = (given or (Path(named) if named else Path.home() / ".local" / "state" / "tldrack-speed")).expanduser().resolve()
    if found == ROOT or ROOT in found.parents:
        raise CaseError("the store of raw results is never inside the checkout: name another --store")
    return found


class Store:
    def __init__(self, root: Path) -> None:
        self.root = root

    def folder(self, case: str) -> Path:
        if not NAME_RE.fullmatch(case):
            raise CaseError(f"not a case's name: {case!r}")
        return self.root / case

    def private_dir(self, block: Block) -> Path:
        return self.folder(block.case) / block.stem

    def save(self, block: Block) -> Path:
        """`block` as a file of its own, whole or not at all. One that is there is never written again."""
        if not STEM_RE.fullmatch(block.stem):
            raise CaseError(f"not a block's file name: {block.stem!r}")
        folder = self.folder(block.case)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        for each in (self.root, folder):
            each.chmod(0o700)
        path, part = folder / f"{block.stem}.json", folder / f".{block.stem}.part"
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(block.to_json())
            os.link(part, path)  # never over a file that is there, as a rename would go
        except FileExistsError as exc:
            raise CaseError(f"the block {path.name} is there already") from exc
        finally:
            part.unlink(missing_ok=True)
        return path

    def blocks(self, case: str) -> tuple[list[Block], list[str]]:
        """The blocks of `case`, newest first, and a line for each file that is not one."""
        found, unread = [], []
        folder = self.folder(case)
        for path in sorted(folder.glob("*.json"), reverse=True) if folder.is_dir() else []:
            try:
                block = Block.from_json(path.read_text(encoding="utf-8"))
                if block.stem != path.stem or block.case != case:
                    raise CaseError("its name is not what it holds")
                found.append(block)
            except (OSError, UnicodeDecodeError, CaseError) as exc:
                unread.append(f"{case}/{path.name}: {exc}")
        return found, unread


# -- a pair --------------------------------------------------------------------


def mismatches(base: Block, candidate: Block) -> list[str]:
    """Why these two are no pair (module docstring § A PAIR), or nothing."""
    found = [
        f"{what} differs"
        for what in ("case", "machine", "harness", "tools", "metrics")
        if getattr(base, what) != getattr(candidate, what)
    ]
    trials = [*base.trials, *candidate.trials]
    for what in ("fixture", "conditions"):
        if any(getattr(trial, what) != getattr(trials[0], what) for trial in trials):
            found.append(f"the {what} was not the same in every run" if what == "fixture" else "the conditions differ")
    if len(base.trials) != len(candidate.trials):
        found.append(f"{len(base.trials)} runs against {len(candidate.trials)}")
    found += [f"the {side} block is not whole" for side, block in (("base", base), ("candidate", candidate)) if not block.whole]
    return found


@dataclass(frozen=True)
class PairedMetric:
    """One metric's one statistic over the pairs. `savings` are base less candidate, or the reverse where higher is better: above
    0 the candidate is better. `samples` is the fewest observations that a trial of either side has."""

    metric: str
    unit: str
    stat: str
    base: tuple[float, ...]
    candidate: tuple[float, ...]
    savings: tuple[float, ...]
    samples: int

    @property
    def median_saving(self) -> float:
        return statistics.median(self.savings)

    @property
    def improved(self) -> int:
        return sum(saving > 0 for saving in self.savings)

    @property
    def largest_difference(self) -> float:
        return max(abs(saving) for saving in self.savings)

    @property
    def sparse(self) -> bool:
        return self.stat == "p95" and self.samples < P95_SAMPLES_MIN


@dataclass(frozen=True)
class PairSummary:
    base: Block
    candidate: Block
    metrics: tuple[PairedMetric, ...]
    absent: tuple[str, ...]

    @property
    def unchanged(self) -> bool:
        """An A/A pair: both sides measured one product."""
        return self.base.product == self.candidate.product

    def lines(self) -> list[str]:
        kind = "A/A, one product" if self.unchanged else "two products"
        head = f"{self.base.case}: {len(self.base.trials)} pairs, {self.base.commit[:12]} against {self.candidate.commit[:12]} ({kind})"
        out = [head]
        for each in self.metrics:
            pairs = len(each.savings)
            told = (
                f"noise at most {each.largest_difference:.2f} {each.unit}"
                if self.unchanged
                else f"{each.improved} of {pairs} better, median saving {each.median_saving:+.2f} {each.unit}"
            )
            mark = f"  sparse: {each.samples} samples a run" if each.sparse else ""
            medians = f"{statistics.median(each.base):.2f} -> {statistics.median(each.candidate):.2f} {each.unit}"
            out.append(f"  {each.metric} {each.stat}: {medians}, {told}{mark}")
        out += [f"  {name}: not observed on both sides" for name in self.absent]
        return out


def pair(base: Block, candidate: Block) -> PairSummary:
    """The paired differences of two blocks that may be compared. Any others raise, with every reason."""
    reasons = mismatches(base, candidate)
    if reasons:
        raise CaseError("not a pair: " + "; ".join(reasons))
    found, absent = [], []
    for metric in base.metrics:
        name, sign = metric["name"], 1 if metric["better"] == "lower" else -1
        sides = [[trial.samples.get(name) or [] for trial in block.trials] for block in (base, candidate)]
        if not all(samples for side in sides for samples in side):
            absent.append(name)
            continue
        fewest = min(len(samples) for side in sides for samples in side)
        for stat, q in (("p50", 50), ("p95", 95)):
            before, after = (tuple(percentile(samples, q) for samples in side) for side in sides)
            savings = tuple(sign * (a - b) for a, b in zip(before, after))
            found.append(PairedMetric(name, metric["unit"], stat, before, after, savings, fewest))
    return PairSummary(base, candidate, tuple(found), tuple(absent))


def earlier(block: Block, blocks: Iterable[Block]) -> Block | None:
    """The newest of `blocks` (newest first) that `block` may be compared with, itself left out."""
    return next((one for one in blocks if one.id != block.id and one.stem <= block.stem and not mismatches(one, block)), None)


def newest_pair(blocks: Sequence[Block]) -> tuple[Block, Block] | None:
    """The newest block that has an earlier one to be compared with, and that one: (base, candidate)."""
    for candidate in blocks:
        base = earlier(candidate, blocks)
        if base is not None:
            return base, candidate
    return None


def against_earlier(block: Block, store: Store) -> list[str]:
    """`block` held to the newest block that may be compared with it, in lines, or one line that says why there is none."""
    blocks, unread = store.blocks(block.case)
    others = [one for one in blocks if one.id != block.id]
    base = earlier(block, others)
    out = [f"  not read: {line}" for line in unread]
    if base is not None:
        return [*out, *pair(base, block).lines()]
    if not others:
        return [*out, f"{block.case}: nothing to compare with yet"]
    return [*out, f"{block.case}: not compared, against the newest other block: {'; '.join(mismatches(others[0], block))}"]


def compare_store(store: Store, cases: Iterable[str]) -> tuple[list[str], int]:
    """The `compare` mode: the newest pair of each case, in lines, and 1 when a case has none."""
    out, code = [], 0
    for case in cases:
        blocks, unread = store.blocks(case)
        out += [f"  not read: {line}" for line in unread]
        found = newest_pair(blocks)
        if found is None:
            out.append(f"{case}: MISSING, {len(blocks)} blocks and no two of them can be compared")
            code = 1
        else:
            out += pair(*found).lines()
    return out, code


# -- the words -----------------------------------------------------------------


def fixture_line(block: Block) -> str:
    """What the runs of a block had under them, in one line. A count that was not the same in each run is a range, and one that
    a run never reached is `?`: neither can be read as the count asked for."""

    def said(values: list[int | None]) -> str:
        known = [value for value in values if value is not None]
        if not known or len(known) < len(values):
            return "?"
        return str(known[0]) if len(set(known)) == 1 else f"{min(known)}-{max(known)}"

    def of(name: str) -> str:
        return said([trial.counts.get(name) for trial in block.trials])

    owned = sum(trial.owned for trial in block.trials)
    foreign = [trial.foreign_writes for trial in block.trials]
    writes = "?" if any(value is None for value in foreign) or not foreign else str(sum(value or 0 for value in foreign))
    return (
        f"{block.case}: {owned} owned runs with {of('rows')} rows, {of('trees')} trees, {of('plans')} plans, "
        f"{of('leads')} open LEAD and {writes} foreign writes"
    )


def block_lines(block: Block, headline: Callable[[Block], str] | None = None) -> list[str]:
    """A block for a person: the fixture, the case's own `headline`, each metric over all its trials with its raw count, the
    counters and the failures."""
    out = [fixture_line(block), *([headline(block)] if headline else [])]
    rest = sorted({name for trial in block.trials for name in trial.counts} - {"rows", "trees", "plans", "leads"})
    if rest:
        first = next(trial for trial in block.trials if trial.counts)
        out.append("  also: " + ", ".join(f"{first.counts.get(name, '?')} {name.replace('_', ' ')}" for name in rest))
    unread = max((trial.unread_files for trial in block.trials), default=0)
    if unread:
        out.append(f"  not searched for foreign writes: {unread} changed files of the operator's, too large to read")
    # One that differs between runs says each of its values: such a block pairs with nothing.
    for name in sorted({name for trial in block.trials for name in trial.conditions}):
        values = dict.fromkeys(trial.conditions.get(name, "not said") for trial in block.trials)
        out.append(f"  with {name}: {' | '.join(values)}")
    for metric in block.metrics:
        name, unit = metric["name"], metric["unit"]
        each = [trial.samples.get(name) or [] for trial in block.trials]
        pooled = [value for samples in each for value in samples]
        missed = sum(len(trial.misses.get(name) or []) for trial in block.trials)
        if not pooled:
            out.append(f"  {name}: not observed, {missed} missed")
            continue
        fewest = min(map(len, each))
        mark = f"  p95 sparse: {fewest} samples in a run" if fewest < P95_SAMPLES_MIN else ""
        tail = f"p95 {percentile(pooled, 95):.2f}, worst {max(pooled):.2f} {unit}"
        out.append(f"  {name}: p50 {percentile(pooled, 50):.2f}, {tail}, {len(pooled)} samples, {missed} missed{mark}")
    for name in sorted({name for trial in block.trials for name in trial.counters}):
        values = [trial.counters.get(name) for trial in block.trials]
        total = "not reported" if any(value is None for value in values) else f"{sum(value or 0 for value in values):g}"
        out.append(f"  {name}: {total}" + (", must be 0" if name in block.must_be_zero else ""))
    out += [f"  run {trial.run} FAILED: {trial.failure}" for trial in block.trials if trial.failure]
    return out
