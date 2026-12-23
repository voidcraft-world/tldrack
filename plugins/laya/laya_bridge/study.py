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

    {"v": 1, "id": "…", "surface": "agent_open_work", "seed": "…", "drawn_at": "…Z", "ended_before": "…Z",
     "n": 200, "pool": 1840,
     "left_out": {"graded": …, "seen": …, "golden": …, "trained": …, "agent": …, "unattributed": …, "fresh": …,
                  "doubled": …, "drawn": …},
     "turns": [{"key", "also", "decision_id", "at", "subject", "conversation", "text", "read", "version"}, …]}

`turns` is in deal order, which is the draw's own hash order (`ordered`), so the first k graded are themselves a
uniform sample: a study stopped at 60 is a study of 60. `pool` is how many turns it drew from, `left_out` how many
each rule kept out of it. The TEXT is kept here, not only its key, because the ledger keeps two segments and drops the
oldest: a turn drawn today and graded in a month would otherwise have lost its text, and the study a random part of
its sample. It is operator text: mode 0600, on this machine, like the ledger it was copied from.

WHICH TURNS IT IS ABOUT. The live turns that ended at least `MIN_AGE_HOURS` before the draw: `ended_before` is that
moment, and part of what any number from the study is a number OF. A turn of the last day may still be on the rack with
its mark, and the operator would grade it with that mark in mind. What else is left out: laya-lab `study_draw.py`.

ONE TURN, SEVERAL KEYS. What makes two texts one turn: owned by turns.py — see the note there. `also` holds the turn's
other keys as the draw found them. A turn gets new ones later: a newer question version judges it again, an export
copies it out. So `held` is worked out at every read, over every text the store has now (`_held_now`), and is never
only what the file names. It asks less than the draw did (`turns.py`: A HOLD ASKS LESS).

WHILE A STUDY IS OPEN, which is from its draw on: a drawn key is dealt by no other lane, answered by no other
door, labelled by no model (laya-lab `open_work_data.py` `label`), and held out of every retrain, sweep and PROMOTE
(`label_budget.py`). It stays held after it is graded: a drawn turn whose verdict showed up afterwards could be seen
before its neighbour in the same conversation is graded. For the same reason nothing that shows a mark (the rack's ⚠️
menu, RECENT) offers a way into the study: it says HELD and no more. Nothing here closes a study; that is a decision to
make with its numbers in hand.

GIVING ONE UP is another thing (`laya-lab study abandon`): a draw whose file cannot be put back would stop the lab for
good. Its record in the log then says so (`review_log.py`: ABANDON). It is dealt no more and is no fault, its grades
stay in the log, and every key it held stays held: a draw given up brings no turn back.

IT FAILS CLOSED. The file alone cannot say it was there: deleted, it would read as "no study", and the drawn turns
would be back in the deck with their marks and in the next training set. So the draw is also in the operator log, with
the file's digest and every key (`review_log.py`: DRAW), and a draw is open when EITHER has it. When the two do not
agree, none of its turns is dealt, its keys stay held from both, the lane says what is wrong (`faults`) and laya-lab
refuses to run (`open_work_data.require_study`). `lost`: the log has a draw whose file is gone. `changed`: the file is
not the one that was drawn, by one byte or by its order. `unrecorded`: a file the log never heard of, which is also what
a draw cut short before its record leaves. Moving the operator log aside takes the record AND the grades with it, so it
reads the same, and only its reader can tell which (laya-lab says both ways out).
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from laya_bridge import files, ledger, paths, review_log
from laya_bridge import turns as identity
from laya_bridge.review_log import DrawRecord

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
#: How long ago a turn must have ended to be drawn (the module note: WHICH TURNS IT IS ABOUT).
MIN_AGE_HOURS = 24
#: What can be wrong with a draw beside a file that does not read (the module note: IT FAILS CLOSED).
LOST, CHANGED, UNRECORDED = "lost", "changed", "unrecorded"
#: Exactly what a drawn turn may hold. A file with one field more is refused, so a verdict can never ride in on it.
TURN_FIELDS = frozenset(("key", "also", "decision_id", "at", "subject", "conversation", "text", "read", "version"))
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
    version: int | None

    @property
    def said(self) -> identity.Said:
        """The turn as the identity reads it (`turns.py`)."""
        return identity.said_state(
            self.key,
            self.text,
            self.version,
            chars=self.read["closing_chars"] if self.read else None,
            parts=(self.read["request"], self.read["reply"]) if self.read else None,
            conversation=self.conversation,
        )

    @property
    def keys(self) -> tuple[str, ...]:
        return (self.key, *self.also)


@dataclass(frozen=True)
class Study:
    """Every open draw of one surface. `code`: `missing` with no draw, `ok`, or what is wrong with one of them."""

    code: str = files.MISSING
    draws: tuple[str, ...] = ()
    #: key → its turn, in deal order: the oldest draw first, each in its own hash order. Only draws nothing is wrong with.
    turns: Mapping[str, Turn] = field(default_factory=dict)
    #: Every key a drawn turn goes by, in any draw (the module note: ONE TURN, SEVERAL KEYS): what no other lane, label
    #: or fit may use.
    held: frozenset[str] = frozenset()
    #: (draw id, code) of each draw that cannot be dealt.
    faults: tuple[tuple[str, str], ...] = ()
    #: The drawn turns, to compare a text that is in no file yet with (`holds`).
    seeds: identity.Index = field(default_factory=identity.Index, compare=False, repr=False)

    def holds(self, said: identity.Said) -> bool:
        """Is this text a drawn turn's?"""
        return said.key in self.held or bool(self.seeds.matches(said, hold=True))


NONE = Study()
_DRAWS = files.StampedCache()
_LOCK = threading.Lock()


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


def ended_before(drawn_at: datetime) -> str:
    """The moment a turn must have ended before to be in a draw made at `drawn_at`."""
    return f"{drawn_at - timedelta(hours=MIN_AGE_HOURS):%Y-%m-%dT%H:%M:%SZ}"


def drawn_turn(key: str, live: Mapping[str, Any], also: Iterable[str] = ()) -> dict[str, Any]:
    """One `turns` entry from a live verdict's RECENT meta (`review_data.Items.recent`): its fields by name, so the p,
    the cuts and the model beside them stay where they are."""
    return {
        "key": key,
        "also": sorted(set(also) - {key}),
        **{name: live[name] for name in ("decision_id", "at", "subject", "conversation", "text", "read", "version")},
    }


def draw_payload(
    draw_id: str,
    surface: str,
    seed: str,
    drawn_at: str,
    ended: str,
    pool: int,
    left_out: Mapping[str, int],
    drawn: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """The whole draw file. `drawn` in deal order; `ended` is `ended_before`."""
    listed = [dict(turn) for turn in drawn]
    return {
        "v": 1,
        "id": draw_id,
        "surface": surface,
        "seed": seed,
        "drawn_at": drawn_at,
        "ended_before": ended,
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
        and (turn["version"] is None or files.is_count(turn["version"]))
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
    drawn, draw_id = payload.get("turns"), payload.get("id")
    if (
        not isinstance(draw_id, str)
        or not DRAW_ID.fullmatch(draw_id)
        or not isinstance(payload.get("surface"), str)
        or not isinstance(payload.get("seed"), str)
        or not SEED.fullmatch(payload["seed"])
        or not all(isinstance(payload.get(name), str) and AT.fullmatch(payload[name]) for name in ("drawn_at", "ended_before"))
        or not files.is_count(payload.get("pool"))
        or not isinstance(drawn, list)
        or payload.get("n") != len(drawn)
        or not 1 <= len(drawn) <= min(DRAW_MAX, payload["pool"])
        or not all(_turn_ok(turn) and turn["at"][:19] <= payload["ended_before"][:19] for turn in drawn)
    ):
        return None
    # One turn is dealt once. Two turns that ended on the same words may share an export key in `also`.
    keys = {turn["key"] for turn in drawn}
    return payload if len(keys) == len(drawn) and not any(keys & set(turn["also"]) for turn in drawn) else None


def digest_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parsed(data: bytes) -> tuple[dict[str, Any] | None, str]:
    return parse_draw(data), digest_of(data)


@dataclass
class _Files:
    """The draw files of one surface against the log's records: what to deal, what to hold and what is wrong."""

    dealt: list[dict[str, Any]] = field(default_factory=list)
    #: Payloads that read and are not dealt: their turns are held like any other.
    kept: list[dict[str, Any]] = field(default_factory=list)
    faults: list[tuple[str, str]] = field(default_factory=list)


def _draw_names(folder: Path) -> tuple[str, list[str]]:
    """(source code, the draw files' names). A folder that is a link is refused, like every folder of the store."""
    if not files.is_real_dir(folder):
        return (files.REFUSED if os.path.lexists(folder) else files.MISSING), []
    try:
        return files.OK, sorted(entry.name for entry in folder.iterdir() if DRAW_FILE.fullmatch(entry.name))
    except OSError:
        return files.REFUSED, []


def _read_files(folder: Path, names: Iterable[str], surface: str, records: Mapping[str, DrawRecord]) -> _Files:
    out, missing = _Files(), {draw_id for draw_id, record in records.items() if not record.abandoned}
    for name in names:
        draw_id = name.removeprefix("draw-").removesuffix(".json")
        missing.discard(draw_id)
        code, found = _DRAWS.get(folder / name, DRAW_CAP_BYTES, _parsed)
        payload, digest = found if code == files.OK else (None, "")
        if payload is not None and payload["surface"] != surface and draw_id not in records:
            continue
        record = records.get(draw_id)
        if record is not None and record.abandoned:
            out.kept += [payload] if payload is not None else []
            continue
        if code == files.OK and record is None:
            code = UNRECORDED if payload is not None else files.REFUSED
        elif code == files.OK and record is not None:
            matches = digest == record.digest and record.whole
            code = files.OK if matches and payload is not None and payload["id"] == draw_id else CHANGED
        if code != files.OK:
            out.faults.append((draw_id, code))
        if payload is not None:
            (out.dealt if code == files.OK else out.kept).append(payload)
    out.faults += [(draw_id, LOST) for draw_id in sorted(missing)]
    return out


def _turns_of(payloads: Iterable[Mapping[str, Any]]) -> dict[str, Turn]:
    found: dict[str, Turn] = {}
    for payload in sorted(payloads, key=lambda each: (each["drawn_at"], each["id"])):
        for each in payload["turns"]:
            found.setdefault(each["key"], Turn(**{**each, "draw": payload["id"], "also": tuple(each["also"])}))
    return found


@dataclass
class _Holds:
    """What the store's texts add to the keys a draw named, kept between reads: a text is compared once."""

    drawn: tuple
    store: identity.Store
    seeds: identity.Index
    keys: set[str]
    texts: tuple | None = None


_HOLDS: dict[tuple[str, str], _Holds] = {}
_STUDIES: dict[tuple[str, str], tuple[tuple, Study]] = {}


def _seeds(base: Path, surface: str, found: Iterable[Turn], named: Iterable[str]) -> identity.Index:
    """The drawn turns, to compare a text with. A draw whose file is gone left only its keys (`named`): the ledger still
    knows what most of them said."""
    seeds = identity.Index(turn.said for turn in found)
    bare = set(named) - seeds.of.keys()
    if bare:
        for said in identity.Store(base, surface).fresh():
            if said.key in bare:
                seeds.add(said)
    return seeds


def keys_of_draw(base: Path, surface: str, draw_id: str) -> frozenset[str]:
    """Every key one draw holds now, whatever is wrong with it: what its file and its record name, and each text of the
    store that is one of those turns. Empty for a draw neither has, or whose file no longer says which turns it is."""
    code, found = _DRAWS.get(draw_path(base, draw_id), DRAW_CAP_BYTES, _parsed)
    payload = found[0] if code == files.OK and found is not None and files.is_real_dir(study_dir(base)) else None
    drawn = _turns_of([payload]) if payload is not None and payload["surface"] == surface else {}
    record = review_log.read_draws(base, surface)[1].get(draw_id)
    named = {key for turn in drawn.values() for key in turn.keys} | (record.keys if record is not None else frozenset())
    if not named:
        return frozenset()
    seeds = _seeds(base, surface, drawn.values(), named)
    return frozenset(named | {said.key for said in identity.Store(base, surface).fresh() if seeds.matches(said, hold=True)})


def _held_now(base: Path, surface: str, drawn: tuple, found: Iterable[Turn], named: Iterable[str]) -> _Holds:
    """Every key the drawn turns go by now: `named`, and each text of the store that is one of them (`turns.same`).
    `drawn` stamps the draws. Call under `_LOCK`."""
    holds, texts = _HOLDS.get((str(base), surface)), identity.stamps(base, surface)
    if holds is None or holds.drawn != drawn:
        holds = _Holds(drawn, identity.Store(base, surface), _seeds(base, surface, found, named), set(named))
        _HOLDS[(str(base), surface)] = holds
    if holds.texts != texts:
        holds.keys |= {said.key for said in holds.store.fresh() if holds.seeds.matches(said, hold=True)}
        holds.texts = texts
    return holds


def read(base: Path, surface: str) -> Study:
    """The surface's open draws. Never raises; what is wrong with one shows in `code` and `faults` (the module note)."""
    log_code, records = review_log.read_draws(base, surface)
    code, names = _draw_names(study_dir(base))
    if not names and not records and code == files.MISSING and log_code in (files.OK, files.MISSING):
        return NONE
    drawn = stamps(base, surface)
    asked = (drawn, identity.stamps(base, surface))
    with _LOCK:
        known = _STUDIES.get((str(base), surface))
        if known is not None and known[0] == asked:
            return known[1]
        found = _read_files(study_dir(base), names, surface, records)
        dealt, every = _turns_of(found.dealt), _turns_of((*found.dealt, *found.kept))
        named = {key for turn in every.values() for key in turn.keys} | {key for held in records.values() for key in held.keys}
        worst = next((each for _draw, each in found.faults), None) or (log_code if log_code != files.MISSING else files.OK)
        if worst == files.OK and code == files.REFUSED:
            worst = code
        if not named and worst == files.OK:
            return NONE
        holds = _held_now(base, surface, drawn, every.values(), named)
        out = Study(
            worst,
            tuple(payload["id"] for payload in found.dealt),
            dealt,
            frozenset(holds.keys),
            tuple(found.faults),
            holds.seeds,
        )
        _STUDIES[(str(base), surface)] = (asked, out)
        return out


def stamps(base: Path, surface: str) -> tuple:
    """What the draws themselves depend on, for a memo: the folder, each draw file in it, and the log's records."""
    folder = study_dir(base)
    log_code, records = review_log.read_draws(base, surface)
    return (
        files.stamp_of(folder),
        *(files.stamp_of(folder / name) for name in _draw_names(folder)[1]),
        log_code,
        *((draw_id, held.digest, held.whole, held.abandoned, len(held.keys)) for draw_id, held in sorted(records.items())),
    )
