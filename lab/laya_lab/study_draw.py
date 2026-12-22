"""`laya-lab study draw`: the blind study's one writer. What a draw is, and why: owned by `laya_bridge/study.py` —
see the note there.

THE POOL is every live turn end the ledger still holds with a verdict and a text, one per text, less:
- `graded`: a text the operator already answered or skipped. A second look is the retest's business, and the first
  one saw a model's answer;
- `golden`: a case of either golden suite;
- `trained`: a text any checkpoint of the fine-tune trained on. Its p is memory, not judgement;
- `agent`: a turn written for another agent (`tldrack/ledger/addressee.py`), which is not the operator's to grade;
- `drawn`: a turn an earlier draw holds.
Each is read by every key the turn goes by: a hand-off past Laya's window is graded under its export key and judged
under another (`open_work_data.judged_key`), and a rule that knew one of the two would draw a graded turn.

NOTHING ELSE LEAVES IT. No p, band, stratum, length or age is read, because a rule on any of them would make the sample
about that rule. `ordered` then takes the first `n` by hash.

ONCE. The list is written whole or not at all, and never over another: a draw taken again until it looked right would
be a choice. A second draw under the same id is refused, and `main` is every draw's id unless another is given, so the
plain command cannot quietly draw twice. The pool is read and the file written under the operator log's own lock, so no
grade lands on a turn between the two.

WHAT IT REFUSES. A source it cannot read (`require_sources`), a pool smaller than `n`, and a session ledger that
cannot say who a turn was for: the plugin then keeps every turn, which is right for a deck one can skip a card in,
and wrong for a list written once. It prints counts, the seed and the file's name; never a key or a text.
"""

from __future__ import annotations

import json
import os
import secrets
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from laya_lab import siblings  # noqa: F401  (puts tldrack and laya_bridge on sys.path)
from laya_lab import open_work_data as source
from laya_lab.data import make_private_dirs, open_private
from laya_bridge import review_data, review_log, rows, study
from laya_bridge.envelope import Refusal

SURFACE = source.SURFACE
DEFAULT_N = 200
DEFAULT_ID = "main"
#: The rules that keep a turn out of the pool, in the order a turn is counted under the first that names it.
RULES = ("graded", "golden", "trained")
REFUSED = 3


@dataclass(frozen=True)
class Pool:
    """What can be drawn: key → (its live verdict's RECENT meta, its other keys), and how many each rule left out."""

    turns: Mapping[str, tuple[Mapping[str, Any], tuple[str, ...]]]
    left_out: Mapping[str, int]
    #: Checkpoints with no training record: what they trained on is not in `trained`.
    unrecorded: tuple[str, ...]


def session_ledger() -> Callable[[], Any]:
    """The bridge's own answer to who a turn was for, read from this machine's session ledger as the bridge reads it."""
    from tldrack.lead.runs import worker_sessions
    from tldrack.ledger.addressee import AddresseeIndex
    from tldrack.ledger.store import ledger_dir
    from tldrack.rack_db import resolve_rack_db_path

    return AddresseeIndex(ledger_dir, workers=lambda: worker_sessions(resolve_rack_db_path()))


def other_keys(base: Path, live: Mapping[str, Mapping[str, Any]]) -> dict[str, tuple[str, ...]]:
    """live key → the export keys of the same message: the texts Laya judged as that very state
    (`open_work_data.judged_key`: ONE TEXT, TWO KEYS), and the ones that end as its reply does (`message_end`), which
    is how a message whose request was never recorded is still found."""
    sides = source.read_sides(base)
    by_state: dict[str, set[str]] = {}
    by_end: dict[str, set[str]] = {}
    for key, text in review_data.unlabelled_texts(base, source.SPEC)[1].items():
        by_state.setdefault(source.judged_key(text, sides.raw(key, text)), set()).add(key)
        by_end.setdefault(source.message_end(text), set()).add(key)
    found = {}
    for key, meta in live.items():
        reply = meta["read"]["reply"] if meta["read"] else meta["text"]
        found[key] = tuple(sorted((by_state.get(key, set()) | by_end.get(source.message_end(reply), set())) - {key}))
    return found


def read_pool(base: Path, addressees: Callable[[], Any]) -> Pool:
    """The pool now (the module note), from what the deck itself would call a live turn."""
    fold = source.require_sources(base)
    if addressees() is None:
        raise Refusal(503, "no_ledger", "the session ledger cannot say who each turn was for: run `tldrack ledger ingest` first")
    review_data.use_addressees(addressees)
    try:
        items = review_data.snapshot(base, SURFACE).items
    finally:
        review_data.use_addressees(None)
    trained, unrecorded = rows.trained_keys(base, source.SPEC.fine_tune)
    rules = {"graded": fold.labels.keys() | fold.skipped, "golden": source.golden_held(base), "trained": trained}
    live = dict(items.recent)
    others = other_keys(base, live)
    # A turn judged once whole and once fitted is in the ledger under both keys: one turn, drawn under the fitted one.
    doubled = {other for key in live for other in others[key]}
    left_out = dict.fromkeys((*RULES, "drawn", "agent"), 0)
    left_out["drawn"], left_out["agent"] = len(items.study.turns), items.agent_turns
    turns = {}
    for key, meta in live.items():
        if key in doubled:
            continue
        also = others[key]
        rule = next((name for name in RULES if not rules[name].isdisjoint((key, *also))), None)
        if rule is not None:
            left_out[rule] += 1
        else:
            turns[key] = (meta, also)
    return Pool(turns, left_out, unrecorded)


def write_once(path: Path, payload: Mapping[str, Any]) -> None:
    """The whole file, 0600, or nothing: written beside its name and linked to it, and a link never replaces a file."""
    make_private_dirs(path.parent)
    scratch = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    try:
        with open_private(scratch, "w") as handle:
            json.dump(payload, handle, ensure_ascii=False, allow_nan=False, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        if study.parse_draw(scratch.read_bytes()) is None:
            raise Refusal(500, "bad_draw", "the draw would not read back: nothing was written")
        os.link(scratch, path)
    except FileExistsError:
        raise Refusal(409, "drawn_already", f"{path.name} exists: a draw is made once (--id names another)") from None
    finally:
        scratch.unlink(missing_ok=True)


def counted(left_out: Mapping[str, int]) -> str:
    return ", ".join(f"{count} {name}" for name, count in left_out.items())


def draw(
    base: Path,
    *,
    n: int = DEFAULT_N,
    draw_id: str = DEFAULT_ID,
    seed: str | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
    addressees: Callable[[], Any] | None = None,
    say: Callable[[str], None] = print,
) -> int:
    """`laya-lab study draw`: 0 once written (or counted, with `dry_run`), 3 refused."""
    if not 1 <= n <= study.DRAW_MAX:
        say(f"[laya-lab] study draw: --n is 1 to {study.DRAW_MAX}")
        return REFUSED
    seed = secrets.token_hex(8) if seed is None else seed
    if not study.DRAW_ID.fullmatch(draw_id) or not study.SEED.fullmatch(seed):
        say("[laya-lab] study draw: an id is lower-case letters, digits and dashes; a seed letters, digits, dots and dashes")
        return REFUSED
    path = study.draw_path(base, draw_id)
    try:
        with review_log.writing(base, SURFACE):
            if os.path.lexists(path) and not dry_run:
                raise Refusal(409, "drawn_already", f"{path.name} exists: a draw is made once (--id names another)")
            pool = read_pool(base, addressees or session_ledger())
            for name in pool.unrecorded:
                say(f"[laya-lab] study draw: {name} has no training record: a turn it trained on may be drawn")
            say(f"[laya-lab] study draw: {len(pool.turns)} live turns to draw from · left out: {counted(pool.left_out)}")
            if len(pool.turns) < n:
                raise Refusal(409, "small_pool", f"the pool is smaller than --n {n}: nothing was written")
            if dry_run:
                say(f"[laya-lab] study draw: dry run, nothing was written (--n {n} fits)")
                return 0
            write_once(path, payload_of(pool, n, draw_id, seed, rows.utc_stamp(now)))
    except Refusal as refusal:
        say(f"[laya-lab] study draw: refusing: {refusal}")
        return REFUSED
    say(f"[laya-lab] study draw: {n} turns → {study.study_dir(base).name}/{path.name} · seed {seed}")
    say("[laya-lab] study draw: they left every lane, label, fit and sweep; grade them at LAYA REVIEW › BLIND STUDY")
    return 0


def payload_of(pool: Pool, n: int, draw_id: str, seed: str, drawn_at: str) -> dict[str, Any]:
    """The draw file over `pool`: the first `n` by hash, in that order. Pure."""
    taken: Iterable[str] = study.ordered(pool.turns, seed)[:n]
    turns = [study.drawn_turn(key, *pool.turns[key]) for key in taken]
    return study.draw_payload(draw_id, SURFACE, seed, drawn_at, len(pool.turns), pool.left_out, turns)
