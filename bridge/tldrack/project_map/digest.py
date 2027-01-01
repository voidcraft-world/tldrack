"""Which cards are worth the operator's time, and how many of them are shown in a day.

THREE THINGS ARE KEPT APART, and none of them moves another. That a card's work is over is its `standing` (`card_links.py`): nothing here
reads or settles that. That it is worth reading is worked out anew from what the map holds (`worth_of`), and is stored nowhere. That it
was shown, or seen, is a receipt. None of the three is the rack's own mark of a finished turn: nothing here asks for a row, a turn or a
verdict, or changes one.

WHAT MAKES A CARD WORTH READING is a thing that somebody said or a link that somebody made, never a guess off its words:

- `assumption`: a link that is known says that it contradicts a result, a decision or an idea. A suggested one does not count;
- `criterion`: what it was held to is not what it was. The test of an idea that it cites, or the answer of a decision, has other
  words than when the card was written, or something took the place of either;
- `trade_off`: the card names the decision that a further check would change (`next.changes`).

Each has a text, which is the reason that is shown, and the time from which it held. The one that came last leads. A card with none of
them, one whose words were removed, and one that rests on a source that was removed or a question that was taken back have no claim on
anybody's day. Each is still in the list of cards and in a search, and so is all that found no slot.

ONE OUTCOME, ONCE. Two cards are of one outcome when the same thing is at stake on the same evidence: `Ground.outcome` is a digest of
the kind, of what is at stake, and of every commit and digest that the card was written on. When nothing pins that evidence, it is what
the card says it found. What settles a card is not part of it, so to open a card does not make it new, and a report that was saved
again with other bytes does.

A DAY HAS SO MANY SLOTS, for all projects together. `allocate_slots` counts, checks and takes them in one transaction, so two tabs or
two projects cannot take the same one. What the projects share is a date and a number, `map_digest_days`, and the limit. A slot that was taken
is never given back. A receipt is its project's, and no statement here reads another one's.

- A day is a local date of this machine, so one with a change of the clock is one day, however long it is.
- Nothing fills a day up. What found no slot can have one on a later day, until WAIT_SECONDS after it became worth reading.
- A lower limit holds at once: a receipt has its place in the day, and only the places within the limit are shown.

ONLY A PRESS TAKES A SLOT (`digest_routes.py`, `question_routes.py`). To look at the digest counts nothing and keeps nothing.

AN INVITATION TO RECONSIDER A BRANCH takes its slot here too (`revisit.py`), for it asks for the same attention. Its receipts have the branch in
the place of a card and its own outcomes, so the digest never shows one, and a day that gave slots to either has fewer for the other.
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast

from tldrack.findings import compact_json
from tldrack.project_map import wire
from tldrack.project_map.store import MapStore, MapView, in_batches, writing

MAP_DIGEST_DEFAULT = 3
MAP_WORTH_KINDS = ("assumption", "criterion", "trade_off")
#: How long after it became worth reading a card may still be given a slot.
WAIT_SECONDS = 7 * 24 * 60 * 60


@dataclass(frozen=True)
class Ground:
    """One thing that makes a card worth reading (module note). `ref` is the record that it is about, or None."""

    kind: str
    text: str
    ref: str | None
    since: int
    outcome: str


@dataclass(frozen=True)
class Worth:
    """A card that is worth reading. Its first ground leads, and there always is one."""

    card: wire.Result
    grounds: tuple[Ground, ...]

    @property
    def leading(self) -> Ground:
        return self.grounds[0]


@dataclass(frozen=True)
class Shown:
    """A receipt of a slot."""

    outcome: str
    card: str
    at: int
    seen_at: int | None


# ── What is worth reading ─────────────────────────────────────────────────────────────────────────────────────────


def worth_reading(view: MapView, now: int) -> list[Worth]:
    """The cards that may still be given a slot, those whose ground weighs most first, and of these the newest."""
    since = now - WAIT_SECONDS
    found = [worth for worth in worth_of(view, view.results_touched(since)) if worth.leading.since >= since]
    return sorted(found, key=lambda worth: (MAP_WORTH_KINDS.index(worth.leading.kind), -worth.leading.since, worth.card["id"]))


def worth_of(view: MapView, refs: Sequence[str]) -> list[Worth]:
    """Those of these results that are cards worth reading, in the same order, whenever they became that."""
    found: list[Worth] = []
    for part in in_batches(refs, wire.MAP_PAGE_MAX):
        held = view.items(part)
        cards = [cast(wire.Result, held[ref]) for ref in part if ref in held and wire.node_kind(ref) == "result"]
        written = {card["id"]: _as_written(view, card) for card in cards if card.get("card") is not None}
        beside = _Beside(view, written)
        for card in cards:
            grounds = beside.grounds(written[card["id"]]) if card["id"] in written else ()
            if grounds:
                found.append(Worth(card, grounds))
    return found


def _as_written(view: MapView, card: wire.Result) -> wire.Result:
    """A card as its own turn left it: what settled it since is not what it was written on."""
    if cast(wire.Card, card["card"])["standing"] != "settled":
        return card
    versions, _ = view.history(card["id"], limit=wire.MAP_PAGE_MAX)
    left = (cast(wire.Result, each) for each in versions)
    return next((each for each in left if each["card"] is not None and each["card"]["standing"] == "provisional"), card)


class _Beside:
    """What the view has beside some cards: what they cite, and the links that speak of either."""

    def __init__(self, view: MapView, cards: Mapping[str, wire.Result]) -> None:
        self.view = view
        cited = {ref for card in cards.values() for ref in card["evidence"]}
        ends = [*cards, *(ref for ref in cited if wire.node_kind(ref) in ("decision", "idea"))]
        edges = {edge["id"]: edge for part in in_batches(ends, wire.MAP_PAGE_MAX) for edge in view.edges(part)[0]}
        known = [edge for edge in edges.values() if edge["standing"] != "suggested"]
        self.edges = sorted(known, key=lambda edge: -edge["rev"])
        joined = (ref for edge in self.edges for ref in (edge["from_id"], edge["to_id"], *edge["evidence"]))
        self.items = _items(view, {*cited, *joined})

    def grounds(self, card: wire.Result) -> tuple[Ground, ...]:
        """All that makes a card worth reading, the one that leads first. `card` is as it was written."""
        if _withdrawn(self.items, card["evidence"]):
            return ()
        happened = card["effective_at"] if card["effective_at"] is not None else card["observed_at"]
        pins = self._pins(card)

        def ground(kind: str, text: str, ref: str | None, since: int, at_stake: str) -> Ground:
            named = compact_json([card["project"], kind, at_stake, pins])
            return Ground(kind, text, ref, max(since, happened), hashlib.sha256(named.encode("utf-8")).hexdigest())

        found: list[Ground] = []
        for edge in self.edges:
            other = self.items.get(edge["to_id"])
            if edge["relation"] != "contradicts" or edge["from_id"] != card["id"] or other is None or not _in_force(other):
                continue
            if not _withdrawn(self.items, edge["evidence"]):
                found.append(
                    ground("assumption", edge["reason"] or other["title"], other["id"], edge["observed_at"], other["id"])
                )
        found.extend(ground("criterion", *changed) for changed in self._criteria(card))
        after = cast(wire.Card, card["card"])["next"]
        if after is not None and after["changes"] is not None:
            found.append(ground("trade_off", after["changes"], None, happened, _plain(after["changes"])))
        return tuple(sorted(found, key=lambda each: (-each.since, MAP_WORTH_KINDS.index(each.kind))))

    def _criteria(self, card: wire.Result) -> Iterable[tuple[str, str, int, str]]:
        """What the card was held to and is not what it was: the words of now, what says them, since when, and what is at stake."""
        held_to = [ref for ref in card["evidence"] if wire.node_kind(ref) in ("decision", "idea")]
        then = replace(self.view, rev=card["rev"]).items(held_to) if held_to else {}
        for ref in held_to:
            now = self.items.get(ref)
            if now is None or not _in_force(now):
                continue
            before, after = _standard(then.get(ref)), _standard(now)
            if before is not None and after is not None and _plain(before) != _plain(after):
                yield after, ref, now["observed_at"], compact_json([ref, _plain(after)])
            for edge in self.edges:
                instead = self.items.get(edge["from_id"])
                if edge["relation"] == "replaces" and edge["to_id"] == ref and edge["rev"] > card["rev"] and instead is not None:
                    if _in_force(instead) and not _withdrawn(self.items, edge["evidence"]):
                        yield instead["title"], instead["id"], edge["observed_at"], compact_json([ref, instead["id"]])

    def _pins(self, card: wire.Result) -> list[str]:
        """Each commit and digest that a card was written on, or what it found when there is none."""
        scope = card["scope"]
        pins = {scope["revision"] if scope is not None else None}
        for item in (self.items[ref] for ref in card["evidence"] if ref in self.items):
            if "locator" in item:
                pins.add(cast(wire.SourceRef, item)["revision"])
            elif wire.node_kind(item["id"]) == "result":
                proof = cast(wire.Result, item)["proof"]
                pins.add(proof.get("digest") or proof.get("head"))
        named = sorted(pin for pin in pins if pin is not None)
        return named or ["", _plain(card["outcome"] or "")]


def _items(view: MapView, refs: Collection[str]) -> dict[str, wire.SourceRef | wire.Record]:
    held: dict[str, wire.SourceRef | wire.Record] = {}
    for part in in_batches(sorted(refs), wire.MAP_REPLY_MAX):
        held.update(view.items(part))
    return held


def _withdrawn(held: Mapping[str, wire.SourceRef | wire.Record], refs: Iterable[str]) -> bool:
    """Whether one of these is no longer there to be looked at, or was taken back."""
    for item in (held[ref] for ref in refs if ref in held):
        if "locator" in item:
            if cast(wire.SourceRef, item)["coverage"] == {"state": "missing", "reason": "removed"}:
                return True
        elif cast("dict[str, Any]", item).get("state") == "withdrawn":
            return True
    return False


def _in_force(item: wire.SourceRef | wire.Record) -> bool:
    """Whether anybody still holds to it: a question that was dropped and an idea that was declined bind nobody."""
    return cast("dict[str, Any]", item).get("state") not in ("declined", "dismissed", "withdrawn")


def _standard(item: wire.SourceRef | wire.Record | None) -> str | None:
    """What a decision or an idea holds work to, in words."""
    said = cast("dict[str, Any]", item or {})
    return said.get("test") if said.get("kind") == "idea" else said.get("answer")


def _plain(text: str) -> str:
    return " ".join(text.casefold().split())


# ── The slots of a day ────────────────────────────────────────────────────────────────────────────────────────────


def local_day(at: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(at))


class DigestSlots:
    """The receipts of each project, and the count that they share (module note). Whether a project may be read is asked before this is."""

    def __init__(self, store: MapStore) -> None:
        self.db = store.db

    def limit(self) -> int:
        with self.db.read() as conn:
            return _limit(conn)

    def set_limit(self, slots: int) -> None:
        with writing(self.db) as conn:
            conn.execute(
                "INSERT INTO map_digest_limit VALUES (1, ?) ON CONFLICT (one) DO UPDATE SET slots = excluded.slots", (slots,)
            )

    def shown(self, project: str, day: str) -> tuple[int, list[Shown]]:
        """The limit, and what of this project has a slot of the day within it, in the order that it was given one."""
        with self.db.read() as conn:
            limit = _limit(conn)
            rows = conn.execute(
                "SELECT outcome, card, at, seen_at FROM map_digest_receipts WHERE project = ? AND day = ? AND slot <= ? ORDER BY slot",
                (project, day, limit),
            ).fetchall()
        return limit, [Shown(row["outcome"], row["card"], row["at"], row["seen_at"]) for row in rows]

    def without_receipt(self, project: str, found: Sequence[Worth]) -> list[Worth]:
        """Those whose leading ground was neither shown nor seen."""
        with self.db.read() as conn:
            had = _receipts(conn, project)
        return [worth for worth in found if worth.leading.outcome not in had]

    def allocate_slots(self, project: str, day: str, at: int, found: Sequence[Worth]) -> int:
        """Give what is left of the day's slots to `found`, in its order, each outcome once. How many were given."""
        with writing(self.db) as conn:
            before = used = _used(conn, day)
            limit, had = _limit(conn), _receipts(conn, project)
            for worth in found:
                if used >= limit:
                    break
                if worth.leading.outcome in had:
                    continue
                used += 1
                for place, ground in enumerate(worth.grounds):  # the others are on the same card, so they are shown with it
                    if ground.outcome not in had:
                        had.add(ground.outcome)
                        conn.execute(
                            "INSERT INTO map_digest_receipts (project, outcome, card, day, slot, at) VALUES (?, ?, ?, ?, ?, ?)",
                            (project, ground.outcome, worth.card["id"], day, used if place == 0 else None, at),
                        )
            if used > before:
                _use(conn, day, used)
        return used - before

    def days_of(self, project: str) -> dict[str, str | None]:
        """The day on which each outcome of a project was shown, or None for one that was only seen."""
        with self.db.read() as conn:
            rows = conn.execute("SELECT outcome, day FROM map_digest_receipts WHERE project = ?", (project,)).fetchall()
        return {row["outcome"]: row["day"] for row in rows}

    def room(self, project: str, day: str) -> tuple[int, set[str]]:
        """How many slots of the day are left, and what of this project has one within the limit."""
        limit, shown = self.shown(project, day)
        with self.db.read() as conn:
            used = _used(conn, day)
        return max(limit - used, 0), {each.card for each in shown}

    def take(self, project: str, day: str, at: int, ref: str, outcomes: Sequence[str]) -> bool:
        """Give `ref` one slot of the day for all of `outcomes`, or none more when it has one. False: none was left."""
        with writing(self.db) as conn:
            held = conn.execute(
                "SELECT 1 FROM map_digest_receipts WHERE project = ? AND card = ? AND day = ? AND slot <= ?",
                (project, ref, day, _limit(conn)),
            ).fetchone()
            had = _receipts(conn, project)
            new = [outcome for outcome in outcomes if outcome not in had]
            used = _used(conn, day)
            if held is None and (not new or used >= _limit(conn)):
                return False
            slot = used + 1 if held is None else None
            for place, outcome in enumerate(new):
                conn.execute(
                    "INSERT INTO map_digest_receipts (project, outcome, card, day, slot, at) VALUES (?, ?, ?, ?, ?, ?)",
                    (project, outcome, ref, day, slot if place == 0 else None, at),
                )
            if slot is not None:
                _use(conn, day, slot)
        return True

    def mark_seen(self, project: str, worth: Worth, at: int) -> tuple[int, bool]:
        """Keep that somebody opened this card for what it is worth now: since when, and whether that was kept before."""
        with writing(self.db) as conn:
            seen = [
                conn.execute(
                    "SELECT seen_at FROM map_digest_receipts WHERE project = ? AND outcome = ?", (project, ground.outcome)
                ).fetchone()
                for ground in worth.grounds
            ]
            if all(row is not None and row["seen_at"] is not None for row in seen):
                return seen[0]["seen_at"], True
            for ground in worth.grounds:
                conn.execute(
                    "INSERT INTO map_digest_receipts (project, outcome, card, seen_at) VALUES (?, ?, ?, ?)"
                    " ON CONFLICT (project, outcome) DO UPDATE SET seen_at = COALESCE(seen_at, excluded.seen_at)",
                    (project, ground.outcome, worth.card["id"], at),
                )
            first = seen[0]["seen_at"] if seen[0] is not None else None
            return first if first is not None else at, False


def _limit(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT slots FROM map_digest_limit").fetchone()
    return row["slots"] if row is not None else MAP_DIGEST_DEFAULT


def _used(conn: sqlite3.Connection, day: str) -> int:
    row = conn.execute("SELECT used FROM map_digest_days WHERE day = ?", (day,)).fetchone()
    return row["used"] if row is not None else 0


def _use(conn: sqlite3.Connection, day: str, used: int) -> None:
    conn.execute("INSERT INTO map_digest_days VALUES (?, ?) ON CONFLICT (day) DO UPDATE SET used = excluded.used", (day, used))


def _receipts(conn: sqlite3.Connection, project: str) -> set[str]:
    return {row["outcome"] for row in conn.execute("SELECT outcome FROM map_digest_receipts WHERE project = ?", (project,))}
