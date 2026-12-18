"""A count that only goes down: the one owner of every baseline under `tests/`.

A check that cannot start at zero still starts today, held to the number it has now. Its baseline
is `tests/<name>-baseline.json`: a JSON object of key to number, one key per line, sorted, where
LOWER is better. A key whose number RISES fails the check; a key the baseline does not name must be
0, so new ground starts clean. When a number drops, `--tighten` banks it and the ground gained is
kept. `--record` writes today's numbers as they are, a rise included, and the commit that carries
it says why. No baseline is edited by hand: a hand edit is a rise nobody explained.

A number where higher is better is stored as its twin, so the direction never varies: uncovered
lines, never a coverage percent. A noisy number may rise by a `tolerance` (a fraction) or a `slack`
(in its own unit), whichever is larger, before it counts as risen: the values and why, owned by
`docs/TESTING.md` § Numbers — see the note there.

A caller owns its measurement, its flags' wiring and its last summary line; this module owns the
file, the comparison, the banking and the lines a failing run prints. `tests/test_purity.py` keeps
its own ratchet on purpose: it is stdlib-only and loads before anything else.
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Iterable, Mapping
from pathlib import Path

Counts = Mapping[str, float]


def load(path: Path) -> dict[str, float]:
    """A baseline's numbers; `{}` when it does not exist yet. A file of any other shape is an error."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict) or not all(_is_number(value) for value in data.values()):
        raise ValueError(f"{path}: a baseline is a JSON object of key to number")
    return data


def save(path: Path, counts: Counts) -> None:
    """Write a baseline: sorted keys, one per line, so a change is a one-line diff."""
    path.write_text(json.dumps(dict(sorted(counts.items())), indent=2) + "\n")


def compare(counts: Counts, baseline: Counts, tolerance: float = 0.0, slack: float = 0.0) -> tuple[list[str], list[str]]:
    """`(risen, dropped)`: the keys over `max(baseline * (1 + tolerance), baseline + slack)`, and the
    keys under their baseline.

    A key missing from `counts` is 0; a key missing from `baseline` allows 0, at any tolerance and slack.
    """
    if tolerance < 0 or slack < 0:
        raise ValueError("tolerance and slack are how far a number may rise: 0 or more")
    risen = sorted(key for key, count in counts.items() if count > _allowance(key, baseline, tolerance, slack))
    dropped = sorted(key for key, allowed in baseline.items() if counts.get(key, 0) < allowed)
    return risen, dropped


def tighten(counts: Counts, baseline: Counts) -> dict[str, float]:
    """The baseline with every drop banked. A risen key keeps what it was allowed, a key that
    reached 0 leaves, and a key the baseline never named is not added: it is a rise, not ground."""
    banked = {key: min(counts.get(key, 0), allowed) for key, allowed in baseline.items()}
    return {key: count for key, count in banked.items() if count > 0}


def settle(
    path: Path, counts: Counts, args: argparse.Namespace, *, tolerance: float = 0.0, slack: float = 0.0
) -> tuple[dict[str, float], list[str], list[str]]:
    """One run against the baseline at `path`: `(baseline, risen, dropped)`, for a caller whose counts
    are the whole baseline. `--record` writes today's counts and `--tighten` banks every drop first, so
    what comes back is judged against the file as it now is; a run that banked its drops reports none."""
    baseline = load(path)
    if args.tighten or args.record:
        baseline = dict(counts) if args.record else tighten(counts, baseline)
        save(path, baseline)
    risen, dropped = compare(counts, baseline, tolerance=tolerance, slack=slack)
    return baseline, risen, [] if args.tighten else dropped


def report(
    risen: Iterable[str],
    dropped: Iterable[str],
    counts: Counts,
    baseline: Counts,
    *,
    name: str = "ratchet",
    unit: str = "",
    keys: str = "keys",
    tolerance: float = 0.0,
    slack: float = 0.0,
    details: Mapping[str, Iterable[str]] | None = None,
) -> str:
    """The lines a run prints about its baseline: each risen key (with its `details`, indented),
    then the drops waiting for `--tighten`. Empty when there is nothing to say. Pass no `dropped`
    on a run that is banking them."""
    noun = f" {unit}" if unit else ""
    room = " or ".join(part for part, given in ((f"+{tolerance:.0%}", tolerance), (f"+{_shown(slack)}{noun}", slack)) if given)
    lines = []
    for key in risen:
        allowed = baseline.get(key, 0)
        shown_room = f" ({room})" if room and key in baseline else ""
        lines.append(f"{key}: {_shown(counts[key])}{noun}, the baseline allows {_shown(allowed)}{shown_room}")
        lines.extend(f"  {line}" for line in (details or {}).get(key, ()))
    dropped = list(dropped)
    if dropped:
        fewer = sum(baseline[key] - counts.get(key, 0) for key in dropped)
        lines.append(f"{name}: {_shown(fewer)} fewer{noun} than the baseline in {len(dropped)} {keys}; bank them with --tighten")
    return "\n".join(lines)


def markdown(
    title: str,
    key: str,
    unit: str,
    counts: Mapping[str, int],
    baseline: Counts,
    risen: Iterable[str],
    said: str,
    more: Iterable[str] = (),
) -> str:
    """A run summary in Markdown, for a count CI appends to its run summary: one row per key against
    its baseline (`new` when the baseline does not name it), then the caller's `more` lines, then
    `said`, what `report` printed, when it printed anything."""
    risen = set(risen)
    lines = [f"### {title}", "", f"| {key} | {unit} | baseline | change | |", "|---|--:|--:|--:|---|"]
    for name, count in counts.items():
        allowed = baseline.get(name)
        change = "new" if allowed is None else f"{count - allowed:+,.0f}"
        mark = "risen" if name in risen else ""
        lines.append(f"| {name} | {count:,} | {'' if allowed is None else f'{allowed:,.0f}'} | {change} | {mark} |")
    lines += more
    if said:
        lines += ["", "**Against the baseline**", "", "```", said, "```"]
    return "\n".join(lines)


def project_parser(description: str) -> argparse.ArgumentParser:
    """Common controls for baselines measured one project at a time."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--run", type=Path, metavar="DIR", help="check only the project at DIR")
    add_flags(parser)
    return parser


def add_flags(parser: argparse.ArgumentParser) -> None:
    """`--tighten` and `--record`, worded once for every caller."""
    parser.add_argument("--tighten", action="store_true", help="write every lower count into the baseline")
    parser.add_argument("--record", action="store_true", help="write today's counts into the baseline as they are")


def _allowance(key: str, baseline: Counts, tolerance: float, slack: float) -> float:
    """The most `key` may reach before it counts as risen: its baseline plus the larger allowance."""
    if key not in baseline:
        return 0
    allowed = baseline[key]
    return max(allowed * (1 + tolerance), allowed + slack)


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _shown(number: float) -> str:
    """A whole number as one (`3`, never `3.0`); any other to four significant digits."""
    return str(int(number)) if float(number).is_integer() else f"{number:.4g}"
