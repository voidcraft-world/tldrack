"""One table, before and after: what the operator waits for, on an older checkout and on this one, taken in turn.

    python3 scripts/speed.py --machine <label> --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case waits --base <old>
    python3 scripts/speed.py --machine <label> --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case compare

`<old>` is another checkout of this repository, whole and with `npm ci --ignore-scripts` run in its `ui/`. What a case, a block and
a pair are: owned by `speed_cases.py`, see the note there.

THE CASE `waits` measures nothing in a way of its own. One trial goes through a share of three cases on one rack, each by its own driver:

1. `browser`: the rack with PLAYBOOKS behind it, the 3D view on: open, type, scroll, and watch while nobody touches it;
2. `terminals`: a switch to an agent, a new one HERE, and a new one in a new worktree, the 3D view on;
3. `freshness`: a turn's end, a plan, a LEAD's question, a playbook's step and a merged pull request, for a minute, with other agents at
   work. In that minute the bridge's CPU, memory and commands are counted too, as the `bridge` case counts them. Then turns that end
   on a quiet rack.

ONE HARNESS, TWO PRODUCTS. The scripts, the drivers, the fixture and the doubles are this checkout's on both sides. The bridge, its plugins
and the page are the product's own, built and checked from its own root (`speed_fixture.built_product`).

COMMANDS ARE HEARD, NOT SAMPLED. The third part runs with `speed_probe.py --launches`. A look at the children misses a short one, and a bridge
that starts them without a fork has shorter ones, so a count by looks would flatter it. Nothing else is patched.

IN TURN. A round is one run of each side, and the side that goes first changes every round. A run that fails is made again once with its
pair, and both are kept in `set_aside`: the table says how many and why.

THE CONTROL is the same product against itself: how far a side's number moves from one of its runs to its next, over both sides. The largest
such move is the row's NOISE. Those two runs are further apart in time than the two of a round, so it is not flattering.

THE VERDICT of a row is about the p50 of each run, paired by round:

- `better`: the median saving is above the noise, and at least 4 of 5 rounds improved. `worse`: the same the other way;
- `unchanged`: neither, and both the saving and the noise are under a tenth of the old number, or for a wait under a frame (`FRAME_MS`);
- `inconclusive`: neither. The noise is too large to say.

`Change` is the median of the rounds' own changes, and `%` the median of their own percentages, so neither is the difference of the two pooled
p50 beside it.

`p95 up` is added when the p95 rose by more than the noise and a tenth, so that a longer tail is never behind a better middle.

WHAT THE OLD PRODUCT GETS WRONG IS A RESULT. A press that opened another terminal, keys that another session read and a row that turned
back are counted on both sides and told under the table, and do not fail the run. The times of a path are those of the presses that landed.
Where fewer than 4 of 5 rounds have one on both sides, the row says `too few landed` and claims no change.

A ROW IS NEVER LEFT OUT. One whose number a run lacks is MISSING and fails the table, and so does such a wrong result
of the new product.

Stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import secrets
import shlex
import statistics
import sys
import threading
import time
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import speed
import speed_bridge
import speed_browser
import speed_cases
import speed_fixture
import speed_freshness
import speed_terminal
from speed_cases import P95_SAMPLES_MIN, Block, Case, CaseError, Metric, Store, Trial, TrialResult, percentile
from speed_fixture import PREFIX

OLD, NEW = "old", "new"

# -- what a trial does, a share of each case -----------------------------------

LAYOUT = "pair_3d"
#: `speed-browser.ts` `Config`: no trace, one layout, and what a table row needs.
BROWSER: dict[str, Any] = {
    "layouts": [["pair", "3d"]],
    "traced_layouts": [],
    "parts": ["load", "plans", "typing", "scroll", "tabs"],
    "counts": {
        **speed_browser.COUNTS,
        "cold": 3,
        "warm": 0,
        "keys": 25,
        "plans": 3,
        "turns": 20,
        "watch_ms": 4_000,
        "refreshes": 0,
        "boards": 3,
    },
}
SWITCHED = speed_terminal.TARGETS[:5]
TERMINALS = {"rounds": 1, "launches": 3, "key_ms": speed_terminal.COUNTS["key_ms"]}

#: Changes of each source in the busy minute, and turns that end after it on a quiet rack.
CHANGES = P95_SAMPLES_MIN
QUIET_TURNS = 4
#: The merges begin as the first question to GitHub is answered, a few seconds late. Within this time each is before the next one.
MERGES_S = 54.0
#: The bridge's own minute: after the first look at every tree, and as long as the watch on pull requests, so each run has one of all.
WINDOW_AFTER_S = 8.0
WINDOW_S = 60.0
#: The rows that work meanwhile. They are none of those whose turn ends: one that starts again would read as a mark that went wrong.
WORKING = tuple(f"{PREFIX}{n:02d}" for n in range(30, 46))
KINDS = speed_bridge.KINDS


class QuickField(speed_freshness.Field):
    """The five sources, on a bridge whose commands are heard from its start (module docstring § COMMANDS ARE HEARD)."""

    def restart(self) -> None:
        speed_bridge.start_probed(self.busy, launches_only=True)


def bridge_minute(trial: Trial, observer: speed_freshness.Observer) -> None:
    """The bridge's CPU, memory and commands, and what the two pages were given, over `WINDOW_S`."""
    busy = trial.busy
    probed = speed_bridge.Probed(busy.root)
    meter = speed_bridge.Meter(speed_bridge.bridge_pid(busy.rack), speed_bridge.tmux_pid(busy), look=0.25)

    def marks() -> tuple[dict[str, Any], dict[str, dict[str, float]]]:
        return probed.totals(), {page: observer.tell(page, "heard") for page in ("rack", "board")}

    noted, heard = marks()
    with meter as spent:
        time.sleep(WINDOW_S)
    noted_then, heard_then = marks()
    for who in ("bridge", "children", "tmux"):
        trial.observe(f"cpu_{who}", spent.rate(who))
    trial.observe("cpu_all", spent.total)
    trial.observe("bridge_rss", spent.bridge_rss / 1e6)
    minutes = (noted_then["at_ns"] - noted["at_ns"]) / 60e9
    by_thread = speed_bridge.between(noted, noted_then)
    trial.private_file("commands.json").write_text(json.dumps(by_thread, indent=1), encoding="utf-8")
    launched = speed_bridge.launches_by_kind(by_thread)
    trial.observe("commands", launched.total() / minutes)
    for kind in KINDS:
        trial.observe(f"commands_{kind}", launched[kind] / minutes)
    for page, then in heard_then.items():
        gained = {name: (value - heard[page][name]) / minutes for name, value in then.items()}
        trial.observe(f"{page}_reads", gained["reads"])
        trial.observe(f"{page}_kb", (gained["read_chars"] + gained["frame_chars"]) / 1024)
        if page == "rack":
            trial.observe("rack_frames", gained["frames"])


def run_changes(trial: Trial) -> None:
    """The third part (module docstring § THE CASE)."""
    observer = speed_freshness.Observer(trial.busy.client.origin, trial.private_file("pages.jsonl"))
    failed: list[BaseException] = []

    def minute() -> None:
        try:
            time.sleep(WINDOW_AFTER_S)
            bridge_minute(trial, observer)
        except BaseException as exc:  # it is raised where the trial can fail of it
            failed.append(exc)

    try:
        observer.ready()
        field_ = QuickField(trial, observer)
        field_.prepare()
        observer.open(field_.board)
        measured = threading.Thread(target=minute, daemon=True, name="speed-minute")
        with trial.busy.bursts(names=WORKING) as traffic:
            measured.start()
            speed_freshness.time_changes(field_, CHANGES, MERGES_S)
            measured.join(WINDOW_AFTER_S + WINDOW_S + 60)
        if failed or measured.is_alive():
            raise CaseError(f"the bridge's minute was not measured: {failed[0] if failed else 'it did not end'}")
        trial.count("late_bursts", traffic.late)
        trial.count("refused_hooks", len(traffic.refused))
        speed_freshness.quiet_turns(field_, QUIET_TURNS)
        for error in observer.clock_errors():
            trial.observe("clock_error", error)
            if error > speed_freshness.CLOCK_ERROR_MAX_MS:
                trial.miss("clock_error", f"a page's clock is off by {error:.1f} ms")
        for counter in ("product_stale", "product_misdirected", "probe_failures", "unaccounted"):
            trial.count(counter, 0)
        speed_freshness.report(trial, field_, ())
        for problem in observer.problems:
            trial.count("probe_failures")
            trial.miss("clock_error", f"the probe failed: {problem}")
    finally:
        observer.close()


def run_presses(trial: Trial) -> None:
    """The second part (module docstring § THE CASE). A press that landed elsewhere is counted by the path it was on."""
    lost: Counter[str] = Counter()

    def lose(metric: str, why: str) -> None:
        lost[path_of(metric)] += 1
        with trial.private_file("presses-lost.txt").open("a", encoding="utf-8") as file:
            file.write(f"{metric}: {why}\n")

    speed_terminal.run_terminals(trial, counts=TERMINALS, targets=SWITCHED, scenes=("3d",), lost=lose)
    trial.count("presses_lost", lost.total())
    trial.observe("new_elsewhere", 100 * lost["new"] / TERMINALS["launches"])
    for metric in LANDINGS:
        if not trial.samples[metric] and not lost[path_of(metric)]:
            trial.miss(metric, "never observed, and no press of it was lost")


def run_waits(trial: Trial) -> None:
    trial.observe("machine_load", os.getloadavg()[0])
    speed_browser.run_browser(trial, BROWSER)
    run_presses(trial)
    run_changes(trial)


# -- the rows ------------------------------------------------------------------


def path_of(metric: str) -> str:
    """The path of a terminal's metric: `switch_cold` of `switch_cold_key_3d`. Pure."""
    return metric.rsplit("_", 2)[0]


@dataclass(frozen=True)
class Row:
    """One line of the table: its words, the metric it is read from, and the pull requests that were to move it."""

    what: str
    metric: str
    prs: tuple[int, ...] = ()


GROUPS: dict[str, tuple[Row, ...]] = {
    "Agents and terminals": (
        Row("Switch to an agent, first time: its screen", "switch_cold_shown_3d", (593, 611)),
        Row("… first key it reads", "switch_cold_key_3d", (593, 611)),
        Row("Switch back to it: its screen", "switch_return_shown_3d", (593, 611)),
        Row("… first key it reads", "switch_return_key_3d", (593, 611)),
        Row("New agent HERE: its screen", "new_shown_3d", (592, 593, 611)),
        Row("… first key it reads", "new_key_3d", (592, 593, 611)),
        Row("… presses that end on another agent", "new_elsewhere", (592, 601)),
        Row("New worktree: its screen", "tree_shown_3d", (599, 593, 611)),
        Row("… first key it reads", "tree_key_3d", (599, 593, 611)),
    ),
    "The page": (
        Row("Open the rack: every row", "load_cold_pair_3d", (602,)),
        Row("… its terminal", "load_terminal_pair_3d", (602, 611)),
        Row("… the 3D view", "load_scene_pair_3d", (602,)),
        Row("Open PLANS: the whole list", "plans_list_pair_3d", (594, 596)),
        Row("Open PLAYBOOKS: its first card", "board_open_pair_3d", (608,)),
        Row("Type: a key to its character", "typing_echo_pair_3d", (584, 595, 605)),
        Row("Scroll the rows: between two frames", "scroll_gap_pair_3d", (584, 595, 605)),
        Row("Scroll a terminal: a turn to its text", "scroll_terminal_pair_3d", (584, 595, 605)),
        Row("Main thread, rack in front", "tabs_main_thread_pair_3d", (584, 595, 605)),
        Row("Main thread, PLAYBOOKS in front", "tabs_board_main_thread_pair_3d", (608,)),
        Row("GPU process, rack in front", "tabs_gpu_process_pair_3d", (584,)),
        Row("Chrome's memory", "memory_processes_pair_3d"),
    ),
    "News on the rack": (
        Row("A turn ends, busy rack", "agent_total", (597,)),
        Row("A turn ends, quiet rack", "agent_quiet_total", (597,)),
        Row("A plan changes", "plan_total", (582, 596)),
        Row("A LEAD asks", "decision_total", (603,)),
        Row("A playbook step is done", "playbook_total", (608,)),
        Row("A pull request is merged", "pr_total", (589,)),
        Row("Frames pushed to the rack", "rack_frames", (607,)),
        Row("Reads by the rack", "rack_reads", (591, 596)),
        Row("Reads by PLAYBOOKS", "board_reads", (608,)),
        Row("Data to the rack, unpacked", "rack_kb", (591, 596)),
        Row("Data to PLAYBOOKS, unpacked", "board_kb", (608,)),
    ),
    "The bridge, one busy minute": (
        Row("CPU, with its commands and tmux", "cpu_all", (588, 604, 607, 611)),
        Row("… the bridge itself", "cpu_bridge", (604, 607, 611)),
        Row("… its commands", "cpu_children", (588, 607, 611)),
        Row("… tmux", "cpu_tmux", (607,)),
        Row("Memory", "bridge_rss"),
        Row("Commands started", "commands", (588, 607)),
        Row("… git", "commands_git", (588, 604)),
        Row("… tmux", "commands_tmux", (607,)),
        Row("… ps", "commands_ps"),
        Row("… any other", "commands_other", (589,)),
    ),
}
ROWS = tuple(row for rows in GROUPS.values() for row in rows)
#: The rows a run may have no number for, when every press of that path landed elsewhere.
LANDINGS = tuple(row.metric for row in GROUPS["Agents and terminals"] if row.metric.endswith("_3d"))


def metrics() -> tuple[Metric, ...]:
    """What a trial may report. The table's rows are primary; the parts of a wait that come along are not."""
    told: dict[str, Metric] = {}
    for one in (speed_browser.CASE, speed_terminal.CASE, speed_freshness.CASE):
        for metric in one.metrics:
            if metric.name.endswith("_flat") or metric.name.startswith(("part_", "traced_")) or "_alone_" in metric.name:
                continue
            told[metric.name] = replace(metric, primary=False)
    own = (
        *(Metric(f"cpu_{who}", f"CPU of {who} in the busy minute", "ms/s") for who in ("all", "bridge", "children", "tmux")),
        Metric("bridge_rss", "the bridge's largest resident size in it", "MB"),
        Metric("commands", "commands the bridge started", "/min"),
        *(Metric(f"commands_{kind}", f"of those, {kind}", "/min") for kind in KINDS),
        Metric("rack_frames", "rack frames pushed to the rack's page", "/min"),
        *(Metric(f"{page}_reads", f"reads by the {page} page of what changes", "/min") for page in ("rack", "board")),
        *(Metric(f"{page}_kb", f"what the {page} page was given of it, unpacked", "KB/min") for page in ("rack", "board")),
        Metric("new_elsewhere", "launches HERE whose terminal did not stay on the new agent", "%"),
        Metric("machine_load", "the load average as the run began", "", primary=False),
    )
    told |= {metric.name: metric for metric in own}
    rows = {row.metric for row in ROWS}
    return tuple(replace(metric, primary=name in rows and name not in LANDINGS) for name, metric in told.items())


CASE = Case(
    name="waits",
    run=run_waits,
    metrics=metrics(),
    counters=tuple(
        dict.fromkeys(
            (
                *speed_browser.CASE.counters,
                *speed_terminal.CASE.counters,
                *speed_freshness.CASE.counters,
                "traces_unreadable",
                "keys_wrong_pane",
                "presses_lost",
            )
        )
    ),
    must_be_zero=("missing_journeys", "refused_hooks", "unaccounted", "probe_failures"),
    files=tuple(
        dict.fromkeys(
            (
                *(f"scripts/speed_{name}.py" for name in ("browser", "terminal", "freshness", "bridge", "probe")),
                *speed_browser.CASE.files,
                *speed_terminal.CASE.files,
                *speed_freshness.CASE.files,
            )
        )
    ),
)


# -- the runs, in turn -----------------------------------------------------------


def order(round_: int) -> tuple[str, str]:
    """Which side goes first in a round. Pure."""
    return (OLD, NEW) if round_ % 2 else (NEW, OLD)


def run_round(blocks: Mapping[str, Block], round_: int, once: Any, say: speed.Say) -> None:
    """One run of each side, `once(side, round)`, added to its block. A pair with a failure is set aside and made again, once."""
    for attempt in (1, 2):
        made: dict[str, TrialResult] = {}
        for side in order(round_):
            say(f"speed: round {round_}, {side}")
            made[side] = once(side, round_)
            say(f"speed: round {round_}, {side}: {made[side].failure or f'whole, {made[side].seconds:.0f} s'}")
        if all(result.whole for result in made.values()) or attempt == 2:
            for side, result in made.items():
                blocks[side].trials.append(result)
            return
        for side, result in made.items():
            blocks[side].set_aside.append(result)


def keep_apart(private: Path, round_: int) -> None:
    """Name the raw files of a run that is made again `aside-…`, so that those of the run that counts hold nothing else."""
    for file in private.glob(f"run-{round_}-*"):
        file.replace(file.with_name(f"aside-{file.name}"))


@contextlib.contextmanager
def two_products(args: argparse.Namespace, say: speed.Say) -> Iterator[dict[str, speed_fixture.Product]]:
    base = args.base.expanduser().resolve()
    if base == speed.ROOT:
        raise CaseError("--base is this checkout: name an older one")
    if speed.ROOT in base.parents:
        raise CaseError("--base is inside this checkout, and would be part of what is timed")
    old = ["uv", "run", "--project", str(base / "bridge"), "tldrack"]
    new = shlex.split(args.tldrack) if args.tldrack else None
    with speed_fixture.built_product(old, root=base, say=say) as before, speed_fixture.built_product(new, say=say) as after:
        if before.digest == after.digest:
            raise CaseError("--base holds the same product as this checkout")
        yield {OLD: before, NEW: after}


def run_comparison(args: argparse.Namespace, label: str, options: speed.RackOptions, store: Store, say: speed.Say) -> int:
    """`--case waits --base`: `--runs` rounds, two blocks, and their table."""
    shared = secrets.token_hex(4)
    with two_products(args, say) as products:
        blocks = {
            side: replace(
                speed_cases.new_block(CASE, label, product.commit, product.digest, product.tools), comparison=shared, side=side
            )
            for side, product in products.items()
        }

        def once(side: str, round_: int) -> TrialResult:
            private = store.private_dir(blocks[side])
            keep_apart(private, round_)
            return speed.run_trial(CASE, round_, options, products[side], private, say)

        try:
            for round_ in range(1, args.runs + 1):
                run_round(blocks, round_, once, say)
        finally:
            for block in blocks.values():
                if block.trials:
                    print(f"speed: kept privately as {block.case}/{store.save(block).name}", file=sys.stderr)
    lines, code = table(blocks[OLD], blocks[NEW], runs=args.runs)
    print("\n".join(lines))
    return code


def newest(store: Store) -> tuple[Block, Block] | None:
    """The two blocks of the newest comparison in `store`, or None when it holds none."""
    blocks, _unread = store.blocks(CASE.name)
    for one in blocks:
        if one.comparison:
            sides = {block.side: block for block in blocks if block.comparison == one.comparison}
            if set(sides) != {OLD, NEW}:
                raise CaseError(f"the newest comparison has only its {', '.join(sides)} side")
            return sides[OLD], sides[NEW]
    return None


# -- the table -------------------------------------------------------------------

#: A wait that moves by less than one frame of a 60 Hz display is not seen to move.
FRAME_MS = 1000 / 60


@dataclass(frozen=True)
class Reading:
    """One row, read. `saving` is the median over the rounds of old less new, so above 0 is better. No number: no press landed, or in
    too few rounds on both sides to hold one to the other."""

    row: Row
    unit: str
    before: tuple[float, float] | None
    after: tuple[float, float] | None
    saving: float | None
    noise: float | None
    improved: int
    rounds: int
    samples: int
    verdict: str
    share: str = ""


def noise_of(*sides: Sequence[float]) -> float:
    """The largest move of one product's number from a run to its next (module docstring § THE CONTROL). Pure."""
    return max((abs(b - a) for side in sides for a, b in zip(side, side[1:])), default=float("inf"))


def verdict_of(savings: Sequence[float], noise: float, before: float, unit: str) -> str:
    """Module docstring § THE VERDICT. Pure."""
    saving, most = statistics.median(savings), 0.8 * len(savings)
    for word, sign in (("better", 1), ("worse", -1)):
        if sign * saving > noise and sum(sign * one > 0 for one in savings) >= most:
            return word
    small = max(abs(before) / 10, FRAME_MS if unit == "ms" else 0)
    return "unchanged" if abs(saving) <= small and noise <= small else "inconclusive"


def share(pairs: Sequence[tuple[float, float]]) -> str:
    """The change in percent: the median over the rounds, each against its own old number. `n/a`: a round has nothing to hold it to. Pure."""
    if not all(before for before, _after in pairs):
        return "n/a"
    return f"{100 * statistics.median((after - before) / before for before, after in pairs) + 0.0:+.0f} %"


def read_row(row: Row, old: Block, new: Block) -> Reading | None:
    """`row` out of the raw samples of both sides, or None when a run of either lacks it and no lost press says why."""
    sides = [[trial.samples.get(row.metric) or [] for trial in block.trials] for block in (old, new)]
    if not all(sides) or len(sides[0]) != len(sides[1]):
        return None
    lost = [bool(trial.counters.get("presses_lost")) for block in (old, new) for trial in block.trials]
    if any(not samples and not (gone and row.metric in LANDINGS) for samples, gone in zip([*sides[0], *sides[1]], lost)):
        return None
    unit = next(metric["unit"] for metric in old.metrics if metric["name"] == row.metric)
    pooled = [[value for samples in side for value in samples] for side in sides]
    both = [pair for pair in zip(*sides) if all(pair)]
    if len(both) < 0.8 * len(sides[0]):
        ends = ((percentile(values, 50), percentile(values, 95)) if values else None for values in pooled)
        return Reading(row, unit, *ends, None, None, 0, len(both), min(map(len, pooled)), "too few landed")
    medians = [[percentile(samples, 50) for samples in side] for side in zip(*both)]
    pairs = list(zip(*medians))
    savings = [a - b for a, b in pairs]
    before, after = ((percentile(values, 50), percentile(values, 95)) for values in pooled)
    noise = noise_of(*medians)
    verdict = verdict_of(savings, noise, before[0], unit)
    if verdict != "worse" and after[1] - before[1] > max(noise, before[1] / 10, FRAME_MS if unit == "ms" else 0):
        verdict += ", p95 up"
    improved = sum(saving > 0 for saving in savings)
    fewest = min(map(len, pooled))
    return Reading(
        row, unit, before, after, statistics.median(savings), noise, improved, len(savings), fewest, verdict, share(pairs)
    )


def number(value: float) -> str:
    size = abs(value)
    return f"{value:,.0f}" if size >= 100 else f"{value:.1f}" if size >= 1 or not size else f"{value:.2f}"


def row_line(reading: Reading) -> str:
    few = "*" if reading.samples < P95_SAMPLES_MIN else ""
    ends = (reading.before, reading.after)
    before, after = (f"{number(end[0])} / {number(end[1])}{few}" if end else "none landed" for end in ends)
    prs = ", ".join(f"#{pr}" for pr in reading.row.prs) or "none"
    what = f"{reading.row.what}, {reading.unit}"
    if reading.saving is None or reading.noise is None or reading.before is None:
        return f"| {what} | {before} | {after} | | | | | {reading.verdict} | {prs} |"
    change = f"{number(-reading.saving) if reading.saving else '0'} | {reading.share}"
    cells = (what, before, after, change, number(reading.noise))
    return f"| {' | '.join(cells)} | {reading.improved} of {reading.rounds} | {reading.verdict} | {prs} |"


def wrong(block: Block) -> dict[str, float]:
    """The results of `block` that were stale, on another row or in another pane, and the presses that reached no right terminal. A
    counter that a run lacks is not zero."""
    names = {
        "stale": "product_stale",
        "misdirected": "product_misdirected",
        "wrong-pane": "keys_wrong_pane",
        "lost press": "presses_lost",
    }
    told = {what: [trial.counters.get(name) for trial in block.trials] for what, name in names.items()}
    return {what: float("inf") if None in values else sum(value or 0 for value in values) for what, values in told.items()}


def table(old: Block, new: Block, *, runs: int = 5) -> tuple[list[str], int]:
    """The table in Markdown, and 1 when it lacks a row or a round, or when the new product showed something wrong."""
    reasons = speed_cases.mismatches(old, new)
    if len(old.trials) != runs:
        reasons.append(f"{len(old.trials)} rounds and not {runs}")
    out = [
        f"Before: `{old.commit[:12]}`. After: `{new.commit[:12]}`. {old.machine}, {len(old.trials)} rounds in turn, "
        f"{old.started_at}. Tabs: the rack in front with PLAYBOOKS behind it, 3D view on.",
        "",
        "| What is waited for | Before p50 / p95 | After p50 / p95 | Change | % | Noise | Better in | Verdict | PR |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    verdicts: list[str] = []
    missing = 0
    for group, rows in GROUPS.items():
        out.append(f"| **{group}** | | | | | | | | |")
        for row in rows:
            reading = read_row(row, old, new)
            if reading is None:
                missing += 1
                out.append(f"| {row.what} | MISSING | MISSING | | | | | not measured | {', '.join(f'#{pr}' for pr in row.prs)} |")
                continue
            verdicts.append(reading.verdict)
            out.append(row_line(reading))
    out += ["", f"`*` fewer than {P95_SAMPLES_MIN} samples a side: read the p95 as the worst of a few."]
    loads = [
        f"{block.side} {min(values):.0f} to {max(values):.0f}"
        for block in (old, new)
        if (values := [value for trial in block.trials for value in trial.samples.get("machine_load") or []])
    ]
    out.append(f"Load average as a run began: {', '.join(loads) or 'not noted'}.")
    aside = [trial.failure for block in (old, new) for trial in block.set_aside if trial.failure]
    out.append(
        f"Rounds made again: {max(len(old.set_aside), len(new.set_aside))}" + (f" ({'; '.join(aside)})." if aside else ".")
    )
    results = {block.side: wrong(block) for block in (old, new)}
    for side, counts in results.items():
        told = ", ".join(f"{'?' if n == float('inf') else f'{n:g}'} {what}" for what, n in counts.items())
        out.append(f"Wrong results, {side}: {told}.")
    unresolved = sum(results[NEW].values())
    out += [f"NOT A COMPARISON: {reason}." for reason in reasons]
    said = ", ".join(f"{verdicts.count(word)} {word}" for word in dict.fromkeys(verdicts))
    out += [
        "",
        f"1 table, {len(GROUPS)} groups, {len(old.trials)} paired runs, {len(ROWS)} rows ({said}), {missing} missing rows, "
        f"{'?' if unresolved == float('inf') else f'{unresolved:g}'} unresolved stale results",
    ]
    return out, int(bool(missing or reasons or unresolved))
