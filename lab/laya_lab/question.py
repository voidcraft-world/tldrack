"""`laya-lab question-challenger agent_open_work --version 3`: what a question version alone is worth.

    laya-lab question-challenger agent_open_work --version 3 --dry-run   # the rows, and how many carry a request
    laya-lab question-challenger agent_open_work --version 4 --dry-run   # … and how many carry the turn's facts
    laya-lab question-challenger agent_open_work --version 5 --dry-run   # … the closing's true opening, and token overflow
    laya-lab question-challenger agent_open_work --version 3             # fine-tune it (never registered)
    laya-lab question-challenger agent_open_work --version 2             # the control: the served rows, refitted
    laya-lab question-challenger agent_open_work --version 3 --like <checkpoint>   # another fit's record, not the served one

One fine-tune that differs from the SERVED one in the state it reads and nothing else: the served checkpoint's own
training record (its rows, their labels, its train/held-out split), each state rebuilt at `--version` from everything
the store knows of the row's turn (`open_work_data.TurnSides.raw`: the request that opened it, its runtime facts and
a long closing's own opening, from `export-open-work` and the session ledger), fitted at the version's own token window
(`open_work.StateSpec.max_len`). The same epochs and seed as `train`. A `--version` equal to the served one is the
control: it separates what the new state buys from what a refit alone does.

The result is measured, never served: it is not registered, so nothing asks it until `laya-lab bench --challenger
<checkpoint>` scores it beside the served model on the bench's rows, each asked at its own version
(`question.json` in its training record says which). Registering one is the verdict's business (lab/README.md
"Question v3").

A row of a record older than its keys (`key` absent) is found by its state: a version-1 state IS its text. A text whose
turn was never found has no request and no facts, and reads as a turn nobody typed one for, as it would be served; a
long one whose opening was never kept reads from its tail, as versions 2 to 4 always did. The dry run counts each, so a
version is never trained on rows that hold none of what it reads.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from laya_lab import siblings  # noqa: F401  (puts laya_bridge and tldrack on sys.path)
from laya_lab import train
from laya_lab.data import atomic_write_text, read_jsonl
from laya_lab.open_work_data import TurnSides, raw_state
from laya_lab.registry import resolve_model
from laya_bridge import lab_files
from laya_bridge import rows as bridge_rows
from laya_bridge.paths import CHECKPOINTS_DIRNAME
from tldrack import open_work

SURFACE = "agent_open_work"
#: Beside a checkpoint's training record: the question version its states were built at.
QUESTION_FILE = lab_files.QUESTION_FILENAME  # the plugin reads it too: owned by laya_bridge/lab_files.py
REFUSED = 3


@dataclass(frozen=True)
class Rebuilt:
    """The served record's rows, rebuilt at one version, on their own sides of its split, with counts (never text)."""

    like: str
    version: int
    train_rows: list[dict[str, Any]]
    eval_rows: list[dict[str, Any]]
    stats: dict[str, int]


def row_key(row: dict[str, Any]) -> str:
    """The label key a record row stands for: its own `key`, else its state's (a version-1 state is its text)."""
    key = row.get("key")
    return key if isinstance(key, str) else bridge_rows.state_key(row["state"])


#: What a rebuilt state can carry beside its closing's tail, each counted per side (`rebuild_record`).
CARRIED = ("requests", "facts", "openings")


def rebuild(row: dict[str, Any], texts: dict[str, str], sides: TurnSides, version: int) -> tuple[dict[str, Any], set[str]]:
    """`(row at version, which of CARRIED its state carries)`: a part is carried when dropping it changes the state.
    Pure."""
    key = row_key(row)
    text = texts.get(key, row["state"])
    raw = sides.raw(key, text)
    state = raw_state(raw, version)
    without = {
        "requests": {**raw, "request": None},
        "facts": {k: v for k, v in raw.items() if k != "facts"},
        "openings": {k: v for k, v in raw.items() if k not in ("opening", "chars")},
    }
    carried = {part for part, less in without.items() if raw_state(less, version) != state}
    row = {"key": key, "state": state, "questions": {"q": open_work.OPEN_WORK_QUESTION}, "expected": row["expected"]}
    return row, carried


def rebuild_record(base: Path, version: int, checkpoint: str = "served") -> Rebuilt:
    """The record of `checkpoint` (the served one by default) rebuilt at `version`."""
    from laya_lab.open_work_data import read_sides, texts

    name, folder = resolve_model(base, SURFACE, checkpoint)
    if folder is None:
        raise SystemExit(f"[laya-lab] {name} is a built-in model: it has no training record to rebuild")
    record = folder.with_name(folder.name + ".data")
    sides = [read_jsonl(record / "train.jsonl"), read_jsonl(record / "eval.jsonl")]
    if not sides[0] or not sides[1]:
        raise SystemExit(f"[laya-lab] {folder.name} has no training record (train.jsonl and eval.jsonl) to rebuild")
    found, turns = texts(base, SURFACE), read_sides(base)
    out: list[list[dict[str, Any]]] = [[], []]
    stats = {"train": len(sides[0]), "eval": len(sides[1])}
    stats |= {f"{side}_{part}": 0 for side in ("train", "eval") for part in CARRIED}
    for index, side in enumerate(("train", "eval")):
        for row in sides[index]:
            rebuilt, carried = rebuild(row, found, turns, version)
            out[index].append(rebuilt)
            for part in carried:
                stats[f"{side}_{part}"] += 1
    return Rebuilt(folder.name, version, out[0], out[1], stats)


def carried_line(stats: dict[str, int], spec: open_work.StateSpec) -> str:
    """The dry run's counts: rows per side, and how many carry each part the version reads. Pure."""
    reads = [part for part, read in (("requests", spec.request_chars), ("facts", spec.facts), ("openings", spec.opening)) if read]
    nouns = {"requests": "with a request", "facts": "with facts", "openings": "with the closing's true opening"}

    def side(name: str, label: str) -> str:
        parts = ", ".join(f"{stats[f'{name}_{part}']} {nouns[part]}" for part in reads)
        return f"{stats[name]} {label}" + (f" ({parts})" if parts else "")

    return f"{side('train', 'train')} / {side('eval', 'held-out')}"


def overflow_line(base: Path, built: Rebuilt, window: int) -> str:
    """How many rebuilt states overflow `window` tokens on the served checkpoint's tokenizer (laya keeps a state's HEAD,
    so an overflow loses the end of the reply), or why that cannot be counted here. Loads a tokenizer, never weights."""
    from laya_lab import latency
    from laya_lab.golden import SUITES

    try:
        meter, _found = latency.open_meter(base, SUITES["agent-open-work"], window=window)
    except (LookupError, OSError, ValueError, ImportError) as error:
        return f"not counted ({type(error).__name__})"
    states = [row["state"] for row in (*built.train_rows, *built.eval_rows)]
    over = sum(1 for state in states if meter(state)[1] > 0)
    return f"{over} of {len(states)} states overflow the {window}-token window"


def write_record(work: Path, version: int, **facts: Any) -> None:
    """Beside a training record: the question version its states were built at, and counts (never text). Two writers:
    `run` (a rebuild of another checkpoint's rows: `like` names it) and `train.prepare` (a retrain on its own rows and
    split: `retrain` is true), which `bench` names apart."""
    atomic_write_text(work / QUESTION_FILE, json.dumps({"question_version": version, **facts}) + "\n")


def read_record(base: Path, checkpoint: str) -> dict[str, Any] | None:
    """A checkpoint's question record, None when it has none or it says no version a state builder knows."""
    try:
        found = json.loads((base / CHECKPOINTS_DIRNAME / f"{checkpoint}.data" / QUESTION_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    version = found.get("question_version") if isinstance(found, dict) else None
    return found if type(version) is int and version in open_work.STATE_VERSIONS else None


def read_question(base: Path, checkpoint: str) -> int | None:
    """The question version a checkpoint was built at (`QUESTION_FILE`), None when its record does not say."""
    found = read_record(base, checkpoint)
    return None if found is None else found["question_version"]


def run(base: Path, version: int, *, epochs: int, device: str, dry_run: bool = False, like: str = "served") -> int:
    if version not in open_work.STATE_VERSIONS:
        print(f"[laya-lab] refused: question version {version} has no state builder ({open_work.STATE_VERSIONS})")
        return REFUSED
    built = rebuild_record(base, version, like)
    spec = open_work.STATE_SPECS[version]
    print(f"[laya-lab] question v{version} like {built.like}: {carried_line(built.stats, spec)}")
    if dry_run:
        print(f"  tokens: {overflow_line(base, built, spec.max_len)}")
        print("  dry run: nothing trained, nothing written")
        return 0
    plan = train.prepare(
        SURFACE,
        base,
        None,
        epochs=epochs,
        device=device,
        split=(built.train_rows, built.eval_rows),
        max_len=spec.max_len,
    )
    if plan.reserved:
        trained_held = len(built.train_rows) - plan.train_rows
        print(
            f"[laya-lab] the label budget's reserve held back {trained_held} train and {plan.reserved - trained_held} "
            "held-out row(s)" + ("" if trained_held else ": the train rows are still the served ones")
        )
    write_record(plan.work, version, like=built.like, **built.stats)
    report = train.fit(base, plan)
    after = report.get("after") or {}
    print(
        f"[laya-lab] {plan.out.name}: held-out accuracy {after.get('accuracy')} · loss {after.get('loss')} "
        f"(NOT registered; score it: laya-lab bench --challenger {plan.out.name})"
    )
    return 0
