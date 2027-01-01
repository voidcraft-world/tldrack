"""Row shape: owned by schemas/src/laya-review.ts (operatorAnswerRowSchema) — see the note there.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

The operator's REVIEW answers: one append-only log per surface, `data/<stem>-operator.jsonl`. Never
Sonnet's labels file, never a `review/` folder. This plugin is its only writer; `fold` is THE one
fold of it, and laya-lab imports it rather than re-reading the log its own way.

An answer is never edited: UNDO appends an `undo` row naming the `answer_id`, and the fold drops
it. So the file is the history, and a relabel can never move what an earlier answer recorded.

RETEST. A blind second look at a text the operator already graded (`review_data.retest_due` owns which
and when) is its own op, never an `answer`. The fold keeps the LAST live answer per key and the stats
count every live `answer_id`, so a retest written as an answer would replace the label it re-tests and
count twice in `by_stratum`, agree/flip and every κ. A `retest` row names the answer it re-tests (`of`)
and what the operator said this time (`open`, with `needs` on its side; no `open` = could not say).
The fold holds it in `retests` only: never in `labels`, `skipped` or `live`. One reader pairs it with
its answer, the intra-rater κ (`review_data.intra_rater`). It has its own `answer_id`, so UNDO takes it
back like an answer.

STUDY. A grade of a turn drawn at random and shown without any verdict (`study.py` owns the draw) is its own op too,
for a stronger reason: every reader of an `answer` takes it as said AGAINST something (`against`), and this one was
said against nothing. A `study` row names its draw and says so (`blind: true`); `open` and `needs` are the four-way
grade, and no `open` is a SKIP. The fold holds it in `studies` only, so no κ, sweep, retrain, PROMOTE or count can
read one by accident: a reader that wants the blind grades asks for them by name.

SIGN-OFF. A `signoff` row is the operator's AGREE or FLIP of one proposed label of one invented case (`signals.py`
owns the rule). It keeps the text's key, the label it was asked about and the batch it was dealt for, because the public
file can change under it. The fold holds it in `signoffs` only, the newest last, so the one to UNDO after a reload is the
last. Both have their own `answer_id`, so UNDO takes either back. What a FLIP did to its batch is not undone with it:
`flipped` keeps the batch of every flip there ever was.

VIA. An answer given in the list where Laya, Kev and Opus disagree carries `via: "votes"` (`votes.py` owns the list). Its turns
were picked for being hard and every model's answer was in sight, so a reader that wants a fair sample must be able to leave
it out, and `stratum` cannot tell: that is the lane the deck has for the text, whichever list it was graded in. No `via` is any
other card or list, or a grade from before the key. A blind grade needs none: it is an op of its own (STUDY, RETEST).

DRAW. The record that a blind study was drawn (`study.py` owns why it is here): `draw` rows, written by
`laya-lab study draw` beside the draw file, name the draw, that file's digest and every key it drew. The keys of a
large draw take several rows (`part` of `parts`, `KEYS_PER_ROW` each), all in one append, and the draw counts from its
LAST row on: a writer killed before it left no draw (`_draws`), and drawing again under the name is a first draw. The
fold holds them in `draws`. No UNDO takes one back: a draw that could be undone could be drawn again until it looked
right.

ABANDON. `abandon` rows, written by `laya-lab study abandon` in the same parts, give a draw up: nothing is dealt from it
and nothing waits for its file any more. They name every key the draw held at that moment, and those stay held for good,
so giving up never brings a turn back. No UNDO either.

A FULL LOG is moved aside by hand, and two things live on only in rows of this file: a study, and what the sign-off said
of a batch. `CARRY_COMMAND` picks out the rows that must come along. The answers stay behind, or the new log would be as
full as the old one, but they were given beside a verdict: a draw reads them where they are, in any older log inside
`data/` (`older_logs`).

GREAT EXAMPLES. An `example` row sets a text key's `great_example` flag for future synthetic
training candidates. The last setting wins; it survives grading and label undo. It is curation,
not a label or admission to a golden evaluation suite: no counts, splits or training eligibility
change. Only the key and decision reference are saved here; the private source keeps the text.
`examples` exposes the latest setting, including removals, to downstream readers.

Writes run under `REVIEW_LOCK` (threads) plus `fcntl.flock` on `data/.<stem>-operator.lock`
(processes). The first write creates a private data directory inside the existing store.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import threading
import time
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from laya_bridge import files, ledger
from laya_bridge.envelope import Refusal
from laya_bridge.files import is_p
from laya_bridge.lab_files import BATCH_TAG, SIGNOFF_SUITES, split_golden_key
from laya_bridge.paths import DATA_DIRNAME, PRIVATE_MODE, data_file
from laya_bridge.review_surfaces import REVIEW_SURFACES

REVIEW_LOCK = threading.Lock()
#: A write that would carry the log past this size or row count is refused whole (413 `review_full`); reads allow
#: twice the bytes, so a full log is still read whole.
LOG_CAP_BYTES = 8 * 1024 * 1024
LOG_MAX_ROWS = 20_000
READ_CAP_BYTES = 2 * LOG_CAP_BYTES
ROW_MAX_BYTES = 2048
FLOCK_WAIT_S = 2.0
#: How many drawn keys one `draw` row names: well inside `ROW_MAX_BYTES`.
KEYS_PER_ROW = 64

ANSWER_ID = re.compile(r"a_[0-9a-f]{16}")
#: One press that graded a whole wave (`review_data.py` owns waves): every answer row it wrote carries the same id, so ONE
#: undo takes them all back. TS twin: schemas/src/laya-review.ts REVIEW_WAVE_ID.
WAVE_ID = re.compile(r"w_[0-9a-f]{16}")
REVIEW_KEY = re.compile(r"(?:[0-9a-f]{16}|golden:[a-z0-9][a-z0-9-]{0,63})")
ANSWERS = ("agree", "flip", "skip")
SIGNOFF_ANSWERS = ("agree", "flip")
#: The lists an answer names as its door (the module doc: VIA). TS twin: schemas/src/laya-review.ts REVIEW_VIAS.
VIAS = ("votes",)
#: A text's own key, and the names a `study` and a `signoff` row carry (`study.py` and `signals.py` own what they mean).
KEY = re.compile(r"[0-9a-f]{16}")
DRAW_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
SIGNAL = re.compile(r"[a-z][a-z0-9_]{0,63}")
DIGEST = re.compile(r"[0-9a-f]{64}")
#: Picks the rows of the blind study and the sign-off, and the undos of them, out of a log that was moved aside (the module doc: A FULL LOG).
CARRY_COMMAND = """grep -E '"op": "(abandon|draw|signoff|study|undo)"'"""
#: The longest version name an answer row's `challenger` block carries (a checkpoint folder's basename).
CHALLENGER_NAME_MAX = 120
#: copy of schemas/src/laya-review.ts REVIEW_NEEDS and REVIEW_NEEDS_OPEN — pinned by tests/test_contract.py. Why each
#: half rides beside its own `open`: owned by schemas/src/laya-review.ts REVIEW_NEEDS — see the note there.
NEEDS = ("you", "running", "read")
NEEDS_OPEN = ("you", "running")


def operator_path(base: Path, surface: str) -> Path:
    return data_file(base, REVIEW_SURFACES[surface].stem, "operator")


def _lock_path(base: Path, surface: str) -> Path:
    return base / DATA_DIRNAME / f".{REVIEW_SURFACES[surface].stem}-operator.lock"


def read_operator_source(path: Path) -> tuple[str, list[dict], int]:
    """(source code, rows, bad_lines), parsing only what was appended since the last read."""
    return files.shared_tail(path, READ_CAP_BYTES).read()


def read_operator_log(path: Path) -> tuple[list[dict], int]:
    _code, rows, bad = read_operator_source(path)
    return rows, bad


@dataclass(frozen=True)
class DrawRecord:
    """One draw as the log remembers it (the module doc: DRAW, ABANDON). `whole` is false when a row of it is missing.
    `digest` is empty for a draw the log first heard of when it was abandoned."""

    digest: str
    keys: frozenset[str]
    whole: bool
    abandoned: bool = False


@dataclass
class Answers:
    """One golden suite's answers: `golden:<id>` → its live non-skip answer row, and the ids' keys it was skipped on."""

    labels: dict[str, dict] = field(default_factory=dict)
    skipped: set[str] = field(default_factory=set)


@dataclass
class OperatorFold:
    """`labels`: key → its live non-skip answer row; `skipped`: keys whose live answer is a skip;
    `suites`: the same two for each sign-off suite, in neither of them (`lab_files.SIGNOFF_SUITES` owns why);
    `live`: answer_id → `answer` row, in log order; `undone`: answer_ids an undo removed; `retests`: answer_id → its live
    `retest` row, in log order (the module doc: RETEST)."""

    labels: dict[str, dict] = field(default_factory=dict)
    skipped: set[str] = field(default_factory=set)
    suites: dict[str, Answers] = field(default_factory=dict)
    live: dict[str, dict] = field(default_factory=dict)
    undone: set[str] = field(default_factory=set)
    retests: dict[str, dict] = field(default_factory=dict)
    examples: dict[str, dict] = field(default_factory=dict)
    #: key → its live `study` row, and (case id, signal) → its live `signoff` row, each in log order (the module doc:
    #: STUDY, SIGN-OFF).
    studies: dict[str, dict] = field(default_factory=dict)
    signoffs: dict[tuple[str, str], dict] = field(default_factory=dict)
    #: Every batch a signal's proposed label was FLIPPED in, the flip live or undone (the module doc: SIGN-OFF).
    flipped: set[str] = field(default_factory=set)
    #: draw id → what the log recorded of it (the module doc: DRAW).
    draws: dict[str, DrawRecord] = field(default_factory=dict)
    #: Every key whose card showed the operator a verdict, by the row it left, live or undone: an answer, a retest or
    #: an example. An undone answer is no label, but nobody unsees the card.
    seen: set[str] = field(default_factory=set)
    bad_lines: int = 0
    rows: int = 0

    def answered(self, key: str) -> bool:
        suite, own = split_golden_key(key)
        held = self.of_suite(suite)
        return own in held.labels or own in held.skipped

    def of_suite(self, suite: str | None) -> Answers:
        """The answers a golden suite's batch sign-off reads: a sign-off suite's own, else the surface's labels."""
        return self.suites.get(suite, Answers()) if suite in SIGNOFF_SUITES else Answers(self.labels, self.skipped)

    def live_answer(self, key: str) -> dict | None:
        found = None
        for row in self.live.values():
            if row["key"] == key:
                found = row
        return found

    def apart(self, answer_id: str) -> dict | None:
        """The live row of that id among the ops that are no label: a retest, a study grade or a sign-off."""
        if answer_id in self.retests:
            return self.retests[answer_id]
        return next((row for row in (*self.studies.values(), *self.signoffs.values()) if row["answer_id"] == answer_id), None)

    def retest_of(self, answer_id: str) -> dict | None:
        """The live retest of that answer: the last one, should the log hold two."""
        found = None
        for row in self.retests.values():
            if row["of"] == answer_id:
                found = row
        return found

    def wave_rows(self, row: Mapping[str, Any]) -> list[dict]:
        """Every live answer the press that wrote `row` wrote, in log order: just `row` when it graded one text."""
        wave = row.get("wave_id")
        if not isinstance(wave, str):
            return [dict(row)]
        return [live for live in self.live.values() if live.get("wave_id") == wave]


def _row_ok(row: Mapping[str, Any]) -> bool:
    if row.get("v") != 1 or row.get("by") != "operator" or not isinstance(row.get("answer_id"), str):
        return False
    if not ANSWER_ID.fullmatch(row["answer_id"]) or not isinstance(row.get("surface"), str):
        return False
    op = row.get("op")
    if op == "undo":
        return True
    if op in ("draw", "abandon"):
        return _draw_ok(row)
    if not (isinstance(row.get("key"), str) and REVIEW_KEY.fullmatch(row["key"]) is not None and _row_needs_ok(row)):
        return False
    if op == "example":
        return isinstance(row.get("great_example"), bool) and (
            row.get("decision_id") is None
            or (isinstance(row["decision_id"], str) and ledger.DECISION_ID.fullmatch(row["decision_id"]) is not None)
        )
    if op == "retest":
        return (
            isinstance(row.get("of"), str)
            and ANSWER_ID.fullmatch(row["of"]) is not None
            and ("open" not in row or isinstance(row["open"], bool))
        )
    if op == "study":
        return (
            KEY.fullmatch(row["key"]) is not None
            and isinstance(row.get("draw"), str)
            and DRAW_ID.fullmatch(row["draw"]) is not None
            and row.get("blind") is True
            and ("open" not in row or isinstance(row["open"], bool))
        )
    if op == "signoff":
        return (
            row["key"].startswith("golden:")
            and isinstance(row.get("signal"), str)
            and SIGNAL.fullmatch(row["signal"]) is not None
            and isinstance(row.get("proposed"), bool)
            and isinstance(row.get("text_key"), str)
            and KEY.fullmatch(row["text_key"]) is not None
            and isinstance(row.get("batch"), str)
            and BATCH_TAG.fullmatch(row["batch"]) is not None
            and row.get("answer") in SIGNOFF_ANSWERS
        )
    against = row.get("against")
    return (
        op == "answer"
        and row.get("answer") in ANSWERS
        and isinstance(against, dict)
        and isinstance(against.get("open"), bool)
        and (row["answer"] == "skip" or isinstance(row.get("open"), bool))
        and ("wave_id" not in row or (isinstance(row["wave_id"], str) and WAVE_ID.fullmatch(row["wave_id"]) is not None))
        and ("challenger" not in row or _challenger_ok(row["challenger"]))
        and ("via" not in row or row["via"] in VIAS)
    )


def _draw_ok(row: Mapping[str, Any]) -> bool:
    keys, part, parts = row.get("keys"), row.get("part"), row.get("parts")
    return (
        isinstance(row.get("draw"), str)
        and DRAW_ID.fullmatch(row["draw"]) is not None
        and (row["op"] == "abandon" or (isinstance(row.get("digest"), str) and DIGEST.fullmatch(row["digest"]) is not None))
        and isinstance(keys, list)
        and 0 < len(keys) <= KEYS_PER_ROW
        and all(isinstance(key, str) and KEY.fullmatch(key) for key in keys)
        and files.is_count(part)
        and files.is_count(parts)
        and 1 <= part <= parts
    )


def _row_needs_ok(row: Mapping[str, Any]) -> bool:
    """A stored row's `needs`: absent, or a half on its own side (a null one is no row this log writes)."""
    return "needs" not in row or (row["needs"] is not None and needs_ok(row["needs"], row.get("open")))


def needs_ok(needs: Any, open_: Any) -> bool:
    """`needs` rides on its own side, on an answer and on a retest alike: `you` and `running` beside `open: true`,
    `read` beside `open: false`. Absent always does. TS twin: schemas/src/laya-review.ts `needs_side_ok`."""
    return needs is None or (needs in NEEDS and isinstance(open_, bool) and open_ == (needs in NEEDS_OPEN))


def _challenger_ok(block: Any) -> bool:
    return (
        isinstance(block, dict)
        and isinstance(block.get("name"), str)
        and 0 < len(block["name"]) <= CHALLENGER_NAME_MAX
        and is_p(block.get("p"))
        and is_p(block.get("threshold"))
    )


def fold(rows: Iterable[Mapping[str, Any]], bad_lines: int = 0) -> OperatorFold:
    """Pure. Per key, the LAST live answer decides; an undo of an unknown or already-undone id is ignored.
    A `retest`, `study` or `signoff` row goes to its own table and nowhere else (the module doc)."""
    out = OperatorFold(bad_lines=bad_lines)
    apart_ids: set[str] = set()  # an example's, a draw's, an abandon's: no table of rows an UNDO takes back
    drawn: dict[tuple[str, str], dict[int, dict]] = {}
    given_up: dict[str, list[dict]] = {}
    graded: set[str] = set()  # the draws a blind grade was ever given in
    tables: dict[str, dict[str, dict]] = {"answer": out.live, "retest": out.retests, "study": {}, "signoff": {}}
    for row in rows:
        out.rows += 1
        if not _row_ok(row):
            out.bad_lines += 1
            continue
        answer_id = row["answer_id"]
        if row["op"] != "undo":
            if answer_id in out.undone or answer_id in apart_ids or any(answer_id in table for table in tables.values()):
                out.bad_lines += 1  # an id is written once; a repeat is not a second answer
                continue
            if row["op"] in ("answer", "retest", "example"):
                out.seen.add(row["key"])
            if row["op"] == "example":
                apart_ids.add(answer_id)
                out.examples[row["key"]] = dict(row)
            elif row["op"] == "draw":
                apart_ids.add(answer_id)
                drawn.setdefault((row["draw"], row["digest"]), {})[row["part"]] = dict(row)
            elif row["op"] == "abandon":
                apart_ids.add(answer_id)
                given_up.setdefault(row["draw"], []).append(dict(row))
            else:
                tables[row["op"]][answer_id] = dict(row)
                if row["op"] == "study":
                    graded.add(row["draw"])
                elif row["op"] == "signoff" and row["answer"] == "flip":
                    out.flipped.add(row["batch"])
            continue
        table = next((table for table in tables.values() if answer_id in table), None)
        if table is not None:
            del table[answer_id]
            out.undone.add(answer_id)
    # Popped first: a dict keeps a key where it first stood, and the last of each is what a reload offers to UNDO.
    for row in tables["study"].values():
        out.studies.pop(row["key"], None)
        out.studies[row["key"]] = row
    for row in tables["signoff"].values():
        claim = (row["key"].removeprefix("golden:"), row["signal"])
        out.signoffs.pop(claim, None)
        out.signoffs[claim] = row
    out.draws = _draws(drawn, given_up, graded)
    last: dict[str, dict] = {}
    for row in out.live.values():
        last[row["key"]] = row
    for key, row in last.items():
        suite, own = split_golden_key(key)
        held = out.of_suite(suite) if suite is None else out.suites.setdefault(suite, Answers())
        if row["answer"] == "skip":
            held.skipped.add(own)
        else:
            held.labels[own] = row
    return out


def _ended(parts: Iterable[Mapping[str, Any]]) -> bool:
    """Was the last row of these written? The first ones alone are what a writer that was cut short leaves."""
    return any(row["part"] == row["parts"] for row in parts)


def _draws(
    drawn: Mapping[tuple[str, str], Mapping[int, Mapping[str, Any]]],
    given_up: Mapping[str, Collection[Mapping[str, Any]]],
    graded: Collection[str],
) -> dict[str, DrawRecord]:
    """The `draw` and `abandon` rows as one record per draw. Rows without the last are no draw, unless a blind grade
    names it and no other rows of it end: then it was whole once. Two digests under one id are a draw nobody can check:
    its keys are held from both and it is not whole, so no file matches it."""
    found: dict[str, DrawRecord] = {}
    ended = {draw_id for (draw_id, _digest), parts in drawn.items() if _ended(parts.values())}
    for (draw_id, digest), parts in drawn.items():
        if not _ended(parts.values()) and (draw_id in ended or draw_id not in graded):
            continue
        keys = frozenset(key for row in parts.values() for key in row["keys"])
        whole = {row["parts"] for row in parts.values()} == {len(parts)}
        held = found.get(draw_id)
        found[draw_id] = DrawRecord(digest, keys, whole) if held is None else DrawRecord(held.digest, held.keys | keys, False)
    for draw_id, rows in given_up.items():
        if _ended(rows):
            held = found.get(draw_id, DrawRecord("", frozenset(), False))
            keys = held.keys.union(*(row["keys"] for row in rows))
            found[draw_id] = DrawRecord(held.digest, keys, held.whole, abandoned=True)
    return found


_DRAW_RECORDS: dict[str, tuple[Any, tuple[str, dict[str, DrawRecord]]]] = {}


def read_draws(base: Path, surface: str) -> tuple[str, dict[str, DrawRecord]]:
    """(the log's source code, its draws), memoised on the file's stamp: the rack asks on every snapshot."""
    path = operator_path(base, surface)
    stamp = files.stamp_of(path)
    held = _DRAW_RECORDS.get(str(path))
    if held is not None and held[0] == stamp:
        return held[1]
    code, current = read_fold(base, surface)
    _DRAW_RECORDS[str(path)] = (stamp, (code, current.draws))
    return code, current.draws


def read_fold(base: Path, surface: str) -> tuple[str, OperatorFold]:
    code, rows, bad = read_operator_source(operator_path(base, surface))
    return code, fold(rows, bad)


#: How much of a file is read to tell whether it is an operator log: a few dozen rows.
LOG_HEAD_BYTES = 64 * 1024


def older_logs(base: Path, surface: str) -> list[tuple[Path, str, OperatorFold]]:
    """Each operator log of `surface` that was moved aside inside `data/` (the module doc: A FULL LOG), its source code
    and its fold. It is known by its rows, whatever its new name; one with the log's own name in front that shows no row
    is here too, as `refused`, since it may be one that was packed."""
    current, found = operator_path(base, surface), []
    for path in sorted(current.parent.iterdir()) if files.is_real_dir(current.parent) else ():
        if path.name.startswith(".") or path == current:
            continue
        if any(_row_ok(row) and row["surface"] == surface for row in _first_rows(path)):
            code, rows, bad = read_operator_source(path)
            found.append((path, code, fold(rows, bad)))
        elif path.name.startswith(current.stem):
            found.append((path, files.REFUSED, OperatorFold()))
    return found


def _first_rows(path: Path) -> list[dict]:
    try:
        with os.fdopen(files.open_regular(path, os.O_RDONLY), "rb") as handle:
            return files.parse_jsonl(handle.read(LOG_HEAD_BYTES))[0]
    except (OSError, files.SourceError):
        return []


def answer_ref(row: Mapping[str, Any]) -> dict:
    """`answerRefSchema`: THE wire ref of one live answer row, for every route that names one (the deck's answer and
    undo results, each RECENT row's `operator`), so no route can serve a partial one. `open` is null on a skip."""
    return {
        "answer_id": row["answer_id"],
        "key": row["key"],
        "answer": row["answer"],
        "open": row.get("open"),
        "needs": row.get("needs"),
        "wave_id": row.get("wave_id"),
    }


# ── writing ───────────────────────────────────────────────────────────────────


def new_answer_id() -> str:
    return f"a_{secrets.token_hex(8)}"


def new_wave_id() -> str:
    return f"w_{secrets.token_hex(8)}"


def answer_row(
    *,
    answer_id: str,
    at: str,
    surface: str,
    key: str,
    stratum: str,
    answer: str,
    against: Mapping[str, Any],
    laya: Mapping[str, Any] | None,
    decision_id: str | None,
    held_out: bool | None,
    needs: str | None = None,
    wave_id: str | None = None,
    challenger: Mapping[str, Any] | None = None,
    via: str | None = None,
) -> dict:
    """One `op: answer` row. `open` is `against.open` on agree, its negation on flip, and ABSENT on skip.
    `needs` rides on its own side of `open` (`needs_ok`); the caller (review.py `answer`) refuses it anywhere else.
    `wave_id` names the one press that graded a wave; absent on an answer to one text.
    `challenger` (`{name, p, threshold}`) rides only on an answer to a `challenger` card: the @challenger's own
    answer the card showed, so the side the operator took reads off this row (`review_data.challenger_sides`).
    `via`: one of `VIAS`, absent for any other door (the module doc: VIA)."""
    row: dict[str, Any] = {
        "v": 1,
        "op": "answer",
        "answer_id": answer_id,
        "at": at,
        "by": "operator",
        "surface": surface,
        "key": key,
        "stratum": stratum,
        "answer": answer,
        "against": dict(against),
        "laya": dict(laya) if laya is not None else None,
        "decision_id": decision_id,
        "held_out": held_out,
    }
    if answer != "skip":
        row["open"] = against["open"] if answer == "agree" else not against["open"]
    if needs is not None:
        row["needs"] = needs
    if wave_id is not None:
        row["wave_id"] = wave_id
    if challenger is not None:
        row["challenger"] = {"name": challenger["name"], "p": challenger["p"], "threshold": challenger["threshold"]}
    if via is not None:
        row["via"] = via
    return row


def retest_row(*, answer_id: str, at: str, surface: str, key: str, of: str, said: bool | None, needs: str | None = None) -> dict:
    """One `op: retest` row (the module doc: RETEST). `of` is the answer it re-tests. `said` is the second look's
    verdict, written as `open`, and ABSENT when the operator could not say (None); `needs` rides on its own side of
    `open` (`needs_ok`; review.py `retest` refuses it anywhere else)."""
    row: dict[str, Any] = {
        "v": 1,
        "op": "retest",
        "answer_id": answer_id,
        "at": at,
        "by": "operator",
        "surface": surface,
        "key": key,
        "of": of,
    }
    if said is not None:
        row["open"] = said
    if needs is not None:
        row["needs"] = needs
    return row


def retest_ref(row: Mapping[str, Any]) -> dict:
    """`retestRefSchema`: the wire ref of one live retest row. `open` is null when the operator could not say."""
    return {"answer_id": row["answer_id"], "key": row["key"], "of": row["of"], "open": row.get("open"), "needs": row.get("needs")}


def study_row(
    *,
    answer_id: str,
    at: str,
    surface: str,
    key: str,
    draw: str,
    decision_id: str,
    said: bool | None,
    needs: str | None = None,
) -> dict:
    """One `op: study` row (the module doc: STUDY). `said` None is a SKIP, written as no `open`."""
    row: dict[str, Any] = {
        "v": 1,
        "op": "study",
        "answer_id": answer_id,
        "at": at,
        "by": "operator",
        "surface": surface,
        "key": key,
        "draw": draw,
        "decision_id": decision_id,
        "blind": True,
    }
    if said is not None:
        row["open"] = said
    if needs is not None:
        row["needs"] = needs
    return row


def study_ref(row: Mapping[str, Any]) -> dict:
    """`reviewStudyRefSchema`: the wire ref of one live study row. `open` is null on a SKIP."""
    return {
        "answer_id": row["answer_id"],
        "key": row["key"],
        "draw": row["draw"],
        "open": row.get("open"),
        "needs": row.get("needs"),
    }


def signoff_row(
    *, answer_id: str, at: str, surface: str, case_id: str, batch: str, signal: str, proposed: bool, text_key: str, answer: str
) -> dict:
    """One `op: signoff` row (the module doc: SIGN-OFF)."""
    return {
        "v": 1,
        "op": "signoff",
        "answer_id": answer_id,
        "at": at,
        "by": "operator",
        "surface": surface,
        "key": f"golden:{case_id}",
        "batch": batch,
        "signal": signal,
        "proposed": proposed,
        "text_key": text_key,
        "answer": answer,
    }


def signoff_ref(row: Mapping[str, Any]) -> dict:
    """`reviewSignoffRefSchema`: the wire ref of one live sign-off."""
    return {
        "answer_id": row["answer_id"],
        "case_id": row["key"].removeprefix("golden:"),
        "signal": row["signal"],
        "proposed": row["proposed"],
        "answer": row["answer"],
    }


def draw_rows(*, at: str, surface: str, draw: str, digest: str, keys: Iterable[str]) -> list[dict]:
    """The `op: draw` rows of one draw (the module doc: DRAW), for one `append_many`."""
    return [{**row, "op": "draw", "digest": digest} for row in abandon_rows(at=at, surface=surface, draw=draw, keys=keys)]


def abandon_rows(*, at: str, surface: str, draw: str, keys: Iterable[str]) -> list[dict]:
    """The `op: abandon` rows that give one draw up (the module doc: ABANDON), for one `append_many`."""
    named = sorted(set(keys))
    chunks = [named[at_key : at_key + KEYS_PER_ROW] for at_key in range(0, len(named), KEYS_PER_ROW)]
    return [
        {
            "v": 1,
            "op": "abandon",
            "answer_id": new_answer_id(),
            "at": at,
            "by": "operator",
            "surface": surface,
            "draw": draw,
            "part": part,
            "parts": len(chunks),
            "keys": chunk,
        }
        for part, chunk in enumerate(chunks, 1)
    ]


def undo_row(*, answer_id: str, at: str, surface: str) -> dict:
    return {"v": 1, "op": "undo", "answer_id": answer_id, "at": at, "by": "operator", "surface": surface}


@contextmanager
def writing(base: Path, surface: str) -> Iterator[None]:
    """Hold REVIEW_LOCK and the flock for one read-check-append. Raises `envelope.Refusal`."""
    if not files.is_real_dir(base):
        raise Refusal(503, "params_unavailable", "The Laya store is unavailable")
    folder = base / DATA_DIRNAME
    try:
        folder.mkdir(mode=PRIVATE_MODE, exist_ok=True)
    except OSError:
        raise Refusal(503, "review_unwritable", "The review data folder cannot be created") from None
    if not files.is_real_dir(folder):
        raise Refusal(503, "source_refused", "The review data folder must be a real directory")
    with REVIEW_LOCK:
        try:
            fd = files.open_regular(_lock_path(base, surface), os.O_RDWR | os.O_CREAT)
        except files.SourceError:
            raise Refusal(
                503, "source_refused", "The review lock file is a link or not a regular file: refusing to write"
            ) from None
        except OSError:
            raise Refusal(503, "review_unwritable", "The review lock file cannot be opened") from None
        try:
            deadline = time.monotonic() + FLOCK_WAIT_S
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise Refusal(503, "review_unwritable", "Another process holds the review log: try again") from None
                    time.sleep(0.05)
                except OSError:
                    raise Refusal(503, "review_unwritable", "The review lock file cannot be locked") from None
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _torn(path: Path) -> bool:
    """Does the log end inside a line? A writer killed there; the next row would join that line and be lost with it."""
    try:
        fd = files.open_regular(path, os.O_RDONLY)
    except (OSError, files.SourceError):
        return False
    with os.fdopen(fd, "rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        if not size:
            return False
        handle.seek(size - 1)
        return handle.read(1) != b"\n"


def append(base: Path, surface: str, row: Mapping[str, Any], current: OperatorFold) -> None:
    """Append one row (call inside `writing`): `append_many` of one."""
    append_many(base, surface, (row,), current)


def append_many(base: Path, surface: str, written: Sequence[Mapping[str, Any]], current: OperatorFold) -> None:
    """Append every row of one press, or none (call inside `writing`). fsync'd once, before it returns.

    Every check runs before the first byte: each row's size (500), and the log's bytes and rows after ALL of them
    (413 `review_full`), so a wave press or a wave undo is never half recorded. Checked row by row, a cap crossed at
    row k refused the press after rows 1..k-1 were already on disk under its `wave_id`, and the row cap, read off a
    fold that never moved inside the loop, let a wave write past it. The lines go down in one write."""
    lines = [(json.dumps(row, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8") for row in written]
    if not lines:
        return
    if any(len(line) > ROW_MAX_BYTES for line in lines):
        raise Refusal(500, "review_unwritable", "An answer row is over its size limit: nothing was recorded")
    path = operator_path(base, surface)
    stamp = files.stamp_of(path)
    size = stamp[2] if stamp is not None else 0
    if size + sum(map(len, lines)) > LOG_CAP_BYTES or current.rows + len(lines) > LOG_MAX_ROWS:
        carry = (
            f", then {CARRY_COMMAND} <moved> > data/{path.name}" if current.draws or current.signoffs or current.flipped else ""
        )
        way_out = f"once laya-lab has read data/{path.name}, rename it inside data/{carry}"  # whole under envelope.HINT_MAX
        raise Refusal(413, "review_full", "The review log is full", way_out)
    try:
        files.append_line(path, (b"\n" if _torn(path) else b"") + b"".join(lines), fsync=True)
    except files.SourceError:
        raise Refusal(503, "source_refused", "The review log is a link or not a regular file") from None
    except OSError:
        raise Refusal(503, "review_unwritable", "The review log cannot be written") from None
