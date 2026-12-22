"""THE blind study: turns drawn at random for the operator to grade with no model's answer in sight.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

WHY IT EXISTS. Almost every operator label is an AGREE or a FLIP of an answer the card showed, on a text some lane
picked because a model was unsure of it. So the labels may lean toward what was shown, and they are not a sample of
the turns the rack really judged. A study is the measurement without either: turns drawn by a hash that reads no p,
graded from their text alone. What it measures is only as good as its blindness, so blindness is built in twice:
- a drawn turn is no deck item (`review_data._build_items` leaves it out), so no lane, no RECENT row and no route has
  a card with a verdict to show for it;
- its own card is built from THE DRAW FILE, which never held a verdict: no p, no cut, no model, no Sonnet label, and
  no word on whether it would have been a sample or an uncertain one.

THE DRAW FILE, `<data>/laya/study/draw-<id>.json`, written once by `laya-lab study draw` and never edited:

    {"v": 1, "id": "…", "surface": "agent_open_work", "seed": "…", "drawn_at": "…Z", "n": 200, "pool": 1840,
     "left_out": {"graded": …, "golden": …, "trained": …, "drawn": …, "agent": …},
     "turns": [{"key", "also", "decision_id", "at", "subject", "conversation", "text", "read"}, …]}

`turns` is in deal order, which is the draw's own hash order (`ordered`), so the first k graded are themselves a
uniform sample: a study stopped at 60 is a study of 60. `pool` is how many turns it drew from, `left_out` how many
each rule kept out of it. The TEXT is kept here, not only its key, because the ledger keeps two segments and drops the
oldest: a turn drawn today and graded in a month would otherwise have lost its text, and the study a random part of
its sample. It is operator text: mode 0600, on this machine, like the ledger it was copied from.

ONE TEXT, TWO KEYS (laya-lab `open_work_data.judged_key` owns why). `also` holds the turn's other keys, so `held`
covers the same hand-off under the key the export and Sonnet's label know it by.

WHILE A STUDY IS OPEN, which is while its file is there: a drawn key is dealt by no other lane, answered by no other
door, labelled by no model (laya-lab `open_work_data.py` `label`), and held out of every retrain, sweep and PROMOTE
(`label_budget.py`). It stays held after it is graded: a drawn turn whose verdict showed up afterwards could be seen
before its neighbour in the same conversation is graded. Nothing here closes a study; that is a decision to make with
its numbers in hand.

A FILE THAT DOES NOT READ holds nothing back, because nobody can say which keys it named. The deck says so in its
`sources` line and laya-lab refuses to run (`open_work_data.require_study`).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from laya_bridge import files, ledger, paths

#: The surface whose verdicts the agent rack draws: the one `plugin.py` `study_holds` answers for.
RACK_SURFACE = "agent_open_work"
DRAW_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
SEED = re.compile(r"[A-Za-z0-9_.-]{1,64}")
KEY = re.compile(r"[0-9a-f]{16}")
AT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z")
DRAW_FILE = re.compile(r"draw-([a-z0-9][a-z0-9-]{0,31})\.json")
#: The most turns one draw may take: far past what a person grades, well under what the reader takes.
DRAW_MAX = 1_000
DRAW_CAP_BYTES = 64 * 1024 * 1024
#: Exactly what a drawn turn may hold. A file with one field more is refused, so a verdict can never ride in on it.
TURN_FIELDS = frozenset(("key", "also", "decision_id", "at", "subject", "conversation", "text", "read"))
READ_FIELDS = frozenset(("request", "facts", "reply", "closing_chars"))


@dataclass(frozen=True)
class Turn:
    """One drawn turn, as its draw file holds it: everything a blind card is built from, and nothing else."""

    draw: str
    key: str
    also: tuple[str, ...]
    decision_id: str
    at: str
    subject: str | None
    conversation: str | None
    text: str
    read: dict[str, Any] | None

    @property
    def reply(self) -> str:
        """The turn's closing message, as much of it as Laya read."""
        return self.read["reply"] if self.read is not None else self.text

    @property
    def keys(self) -> tuple[str, ...]:
        return (self.key, *self.also)


@dataclass(frozen=True)
class Study:
    """Every open draw of one surface. `code`: `missing` with no draw, `ok`, or the worst code among its files."""

    code: str = files.MISSING
    draws: tuple[str, ...] = ()
    #: key → its turn, in deal order: the oldest draw first, each in its own hash order.
    turns: Mapping[str, Turn] = field(default_factory=dict)
    #: Every key a drawn turn goes by (`Turn.keys`): what no other lane, label or fit may use.
    held: frozenset[str] = frozenset()

    def turn_of(self, key: str) -> Turn | None:
        """The drawn turn `key` names, by its own key or another of its keys."""
        if key not in self.held:
            return None
        return self.turns.get(key) or next(turn for turn in self.turns.values() if key in turn.also)


NONE = Study()
_DRAWS = files.StampedCache()


def study_dir(base: Path) -> Path:
    return base / paths.STUDY_DIRNAME


def draw_path(base: Path, draw_id: str) -> Path:
    if not DRAW_ID.fullmatch(draw_id):
        raise ValueError("a draw id is lower-case letters, digits and dashes, 32 at most")
    return study_dir(base) / f"draw-{draw_id}.json"


def ordered(keys: Iterable[str], seed: str) -> list[str]:
    """`keys` in the draw's order: by `sha256(seed:key)`. Pure, and the whole of the randomness: the same seed over the
    same pool draws the same turns in the same order, and no p, label or time has a say in it."""
    return sorted(set(keys), key=lambda key: (hashlib.sha256(f"{seed}:{key}".encode()).hexdigest(), key))


def drawn_turn(key: str, live: Mapping[str, Any], also: Iterable[str] = ()) -> dict[str, Any]:
    """One `turns` entry from a live verdict's RECENT meta (`review_data.Items.recent`): its fields by name, so the p,
    the cuts and the model beside them stay where they are."""
    return {
        "key": key,
        "also": sorted(set(also) - {key}),
        **{name: live[name] for name in ("decision_id", "at", "subject", "conversation", "text", "read")},
    }


def draw_payload(
    draw_id: str,
    surface: str,
    seed: str,
    drawn_at: str,
    pool: int,
    left_out: Mapping[str, int],
    turns: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """The whole draw file. `turns` in deal order."""
    listed = [dict(turn) for turn in turns]
    return {
        "v": 1,
        "id": draw_id,
        "surface": surface,
        "seed": seed,
        "drawn_at": drawn_at,
        "n": len(listed),
        "pool": pool,
        "left_out": dict(left_out),
        "turns": listed,
    }


def _optional(value: object, shape: re.Pattern[str]) -> bool:
    return value is None or (isinstance(value, str) and shape.fullmatch(value) is not None)


def _read_ok(read: object) -> bool:
    if read is None:
        return True
    return (
        isinstance(read, dict)
        and set(read) == READ_FIELDS
        and isinstance(read["reply"], str)
        and all(read[name] is None or isinstance(read[name], str) for name in ("request", "facts"))
        and (read["closing_chars"] is None or files.is_count(read["closing_chars"]))
    )


def _turn_ok(turn: object) -> bool:
    return (
        isinstance(turn, dict)
        and set(turn) == TURN_FIELDS
        and isinstance(turn["key"], str)
        and KEY.fullmatch(turn["key"]) is not None
        and isinstance(turn["also"], list)
        and all(isinstance(key, str) and KEY.fullmatch(key) for key in turn["also"])
        and isinstance(turn["decision_id"], str)
        and ledger.DECISION_ID.fullmatch(turn["decision_id"]) is not None
        and isinstance(turn["at"], str)
        and AT.fullmatch(turn["at"]) is not None
        and _optional(turn["subject"], ledger.SUBJECT)
        and _optional(turn["conversation"], ledger.CONVERSATION)
        and isinstance(turn["text"], str)
        and bool(turn["text"].strip())
        and _read_ok(turn["read"])
    )


def parse_draw(data: bytes) -> dict[str, Any] | None:
    """The draw file's payload, or None when it is not one: all of it or none, since a turn dropped in silence is a
    hole in the sample and a key left undefended."""
    try:
        payload = files.loads(data)
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, dict) or payload.get("v") != 1:
        return None
    turns, draw_id = payload.get("turns"), payload.get("id")
    if (
        not isinstance(draw_id, str)
        or not DRAW_ID.fullmatch(draw_id)
        or not isinstance(payload.get("surface"), str)
        or not isinstance(payload.get("seed"), str)
        or not SEED.fullmatch(payload["seed"])
        or not isinstance(payload.get("drawn_at"), str)
        or not AT.fullmatch(payload["drawn_at"])
        or not files.is_count(payload.get("pool"))
        or not isinstance(turns, list)
        or payload.get("n") != len(turns)
        or not 1 <= len(turns) <= min(DRAW_MAX, payload["pool"])
        or not all(_turn_ok(turn) for turn in turns)
    ):
        return None
    # One turn is dealt once. Two turns that ended on the same words may share an export key in `also`.
    keys = {turn["key"] for turn in turns}
    return payload if len(keys) == len(turns) and not any(keys & set(turn["also"]) for turn in turns) else None


def read(base: Path, surface: str) -> Study:
    """The surface's open draws. Never raises; a file it cannot read shows in `code` (the module note)."""
    folder = study_dir(base)
    if not files.is_real_dir(folder):
        return NONE
    try:
        names = sorted(entry.name for entry in folder.iterdir())
    except OSError:
        return Study(files.REFUSED)
    worst, found = files.OK, []
    for name in names:
        match = DRAW_FILE.fullmatch(name)
        if match is None:
            continue
        code, payload = _DRAWS.get(folder / name, DRAW_CAP_BYTES, parse_draw)
        if code == files.OK and (payload is None or payload["id"] != match[1]):
            code = files.REFUSED
        if code != files.OK:
            worst = code
        elif payload["surface"] == surface:
            found.append(payload)
    turns: dict[str, Turn] = {}
    for payload in sorted(found, key=lambda each: (each["drawn_at"], each["id"])):
        for each in payload["turns"]:
            turns.setdefault(each["key"], Turn(**{**each, "draw": payload["id"], "also": tuple(each["also"])}))
    if not turns and worst == files.OK:
        return NONE
    return Study(worst, tuple(p["id"] for p in found), turns, frozenset(key for turn in turns.values() for key in turn.keys))


def stamps(base: Path) -> tuple:
    """What `read` depends on, for a memo: the folder, and each draw file in it."""
    folder = study_dir(base)
    try:
        names = sorted(entry.name for entry in folder.iterdir() if DRAW_FILE.fullmatch(entry.name))
    except OSError:
        names = []
    return (files.stamp_of(folder), *(files.stamp_of(folder / name) for name in names))
