"""What a card rests on, once somebody opens it: whether its work is over, and the conversation that it is of.

ONLY A PRESS LEADS HERE. No timer, hook or end of a run asks for a card to be settled. The `session` op does, for the one card that
is opened, and what it finds is kept.

WHAT SETTLES A CARD is what the bridge can check by itself, and never what the session says of its own work:

- a card of a LEAD step settles on that step: on its saved report, while the bytes are the recorded ones, or on its verified merge
  (`run_sources.py` § WHAT IS A RESULT). A step that closed with its pull request open, whose merge was of another commit, or that was
  abandoned, settles nothing. Neither does a merge of another commit than the one that the card says it is about;
- any other card settles when its own turn is over, as the session ledger has it. So does one whose step has another worker by now.

SETTLED SAYS THAT THE WORK ENDED, and no more. The card stays the claim it was, with its words as they are and what settled it as its
last evidence. Of a card that its turn settled, the turn's source has when it ended, which is how the two are told apart.

A SETTLED CARD STAYS SETTLED. A report that is changed later, or gone, is a `doubt` that each look says anew. The card is not written
again for it, and its history has every version.

WHICH TURN. The ledger is asked for the turn's own id (`ledger/fold.py` § WHICH TURN), in the files of its conversation. What a turn
said is never compared: two turns can end with the same words. A resume copies a conversation into a new file, ids too, so the files of
one thread are read together (`laya_links.py` `thread_files`), and another conversation that only opens alike is none of them. A turn
that the ledger does not have yet, or folded before it kept ids, is `unindexed`. Nothing here reads a transcript.

THE OTHER CARDS of the conversation are found by the ids that its turns would have in this project (`cards.card_id`), so a card of
another project is not found, and not hinted at. Of a turn that left no card nothing is said but that it was there.

WHAT WAS SAID in a turn is the operator's to read (`words_of`), is cleaned like all other text, and is kept nowhere.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, cast

from tldrack.findings import compact_json
from tldrack.ledger.laya_links import thread_files
from tldrack.ledger.reader import LedgerBusy, ledger_read, ledger_ready
from tldrack.project_map import cards, wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.erased import Cut
from tldrack.project_map.ops import MapCall
from tldrack.project_map.reads import Opened, open_run
from tldrack.project_map.run_sources import (
    COVERED,
    NONE_RECORDED,
    NOT_CHECKED,
    OPEN_PR,
    OTHER_HEAD,
    UNREADABLE,
    cleaned,
    record_id,
    turn_source,
)
from tldrack.project_map.store import MapEvent, MapRefused, in_batches, what_was_read
from tldrack.turn_witness import RunningTurn

_CLAIM_WAITS = {OPEN_PR: "open_pr", OTHER_HEAD: "other_commit"}
_BRIDGE = {"kind": "bridge"}
NOT_A_SESSION = "what was said in a turn is the operator's to read: no session's pane is told"


# ── The ledger ────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Thread:
    """A turn in its conversation. `turns` has, oldest first, the names that each turn has: one for each conversation id that a resume
    gave it, and none for a turn that was folded without its id. `place` counts from 1. `file` is where the turn is fullest, and
    `rows` are its places there."""

    turns: Sequence[tuple[RunningTurn, ...]]
    place: int
    files: int
    asked_at: int | None
    ended_at: int | None
    over: bool
    file: int
    rows: tuple[int, ...]


@contextmanager
def open_ledger(call: MapCall) -> Iterator[sqlite3.Connection | None]:
    """The ledger to read, or None when there is none that knows which turn is which."""
    call.check_on()
    root = call.rack.ledger()
    if root is None or ledger_ready(root) is not None:
        yield None
        return
    with ledger_read(root) as conn:
        held = {row["name"] for row in conn.execute("PRAGMA table_info(turns)")}
        yield conn if {"turn_id", "ended"} <= held else None


def find_thread(call: MapCall, locator: Mapping[str, str]) -> tuple[Thread | None, wire.Coverage]:
    """The turn that `locator` names, and how the look went."""
    try:
        with open_ledger(call) as conn:
            if conn is None:
                return None, NOT_CHECKED
            found = _thread(conn, locator["conversation"], locator["turn"])
    except (LedgerBusy, sqlite3.Error, OSError):
        return None, UNREADABLE
    return found, COVERED if found is not None else NONE_RECORDED


def files_of(conn: sqlite3.Connection, conversation: str) -> dict[int, str]:
    """The files of a conversation and of every resume of it, each with the conversation id that it has."""
    named: dict[int, str] = {}
    for row in conn.execute("SELECT file_id FROM sessions WHERE session_id = ? AND kind = 'main'", (conversation,)).fetchall():
        if row["file_id"] not in named:
            named.update((file["file_id"], file["session_id"]) for file in thread_files(conn, row["file_id"]))
    return named


def _thread(conn: sqlite3.Connection, conversation: str, turn: str) -> Thread | None:
    named = files_of(conn, conversation)
    rows = conn.execute(
        "SELECT file_id, idx, prompt_ts, end_ts, interrupted, turn_id, ended FROM turns"
        " WHERE file_id IN (SELECT value FROM json_each(?)) ORDER BY prompt_ts IS NULL, prompt_ts, file_id, idx",
        (compact_json(sorted(named)),),
    ).fetchall()
    own = [row for row in rows if row["turn_id"] == turn]
    if not own:
        return None
    # A copied turn whose older file was folded before ids were kept is the same turn: it was asked at the same time.
    dated = {row["prompt_ts"] for row in rows if row["turn_id"] is not None}
    turns: dict[object, dict[RunningTurn, None]] = {}
    for row in rows:
        if row["turn_id"] is not None:
            turns.setdefault(row["turn_id"], {})[RunningTurn(named[row["file_id"]], row["turn_id"])] = None
        elif row["prompt_ts"] is None:
            turns.setdefault((row["file_id"], row["idx"]), {})
        elif row["prompt_ts"] not in dated:
            turns.setdefault(row["prompt_ts"], {})
    last = {file: max(row["idx"] for row in own if row["file_id"] == file) for file in {row["file_id"] for row in own}}
    # Nothing starts in a conversation before what ran in it is over.
    followed = any(row["file_id"] in last and row["idx"] > last[row["file_id"]] for row in rows)
    over = followed or any((row["ended"] or row["interrupted"]) and row["idx"] == last[row["file_id"]] for row in own)
    asked = [row["prompt_ts"] for row in own if row["prompt_ts"] is not None]
    ended = [row["end_ts"] for row in own if row["end_ts"] is not None]
    fullest = max(own, key=lambda row: (row["end_ts"] or 0, row["file_id"]))["file_id"]
    return Thread(
        turns=[tuple(names) for names in turns.values()],
        place=list(turns).index(turn) + 1,
        files=len(named),
        asked_at=max(0, int(min(asked))) if asked else None,
        ended_at=max(0, int(max(ended))) if over and ended else None,
        over=over,
        file=fullest,
        rows=tuple(row["idx"] for row in own if row["file_id"] == fullest),
    )


# ── A card is settled ─────────────────────────────────────────────────────────────────────────────────────────────


def settle_card(call: MapCall, card: wire.Result, thread: Thread | None, coverage: wire.Coverage) -> cards.CardEnding:
    """Settle a card that is provisional, if it can be, and say how it stands (module note). `thread` is where its turn is."""
    if cast(wire.Card, card["card"])["standing"] == "settled":
        return _settled(call, card, thread)
    step = _step_of(call, card)
    if step is not None:
        opened = open_run(call, step["id"])
        row = next((row for row in opened.read.steps if row["step_id"] == step["locator"]["step"]), None) if opened else None
        if opened is None or row is None:
            return _waits("unread")
        if row["worker_lineage"] == card["actor"].get("lineage"):
            return _by_step(call, card, opened, row)
    if thread is None:
        return _waits("unindexed" if coverage == NONE_RECORDED else "ledger")
    if not thread.over:
        return _waits("turn")
    ended_at = thread.ended_at if thread.ended_at is not None else card["effective_at"]
    locator = _sources(call, card)[card["evidence"][0]]["locator"]
    now = int(call.rack.store.clock())
    ended_at = min(ended_at if ended_at is not None else now, now)
    source = turn_source(call.project.id, locator["conversation"], locator["turn"], now, ended_at)
    return _keep(call, card, "turn", source, ended_at)


def _by_step(call: MapCall, card: wire.Result, opened: Opened, row: Mapping[str, Any]) -> cards.CardEnding:
    named = record_id("result", call.project.id, opened.read.run_id, row["step_id"])
    result = next((cast(wire.Result, record) for record in opened.read.records if record["id"] == named), None)
    if result is None:
        return _waits("abandoned" if row["state"] == "abandoned" else "step")
    proof = cast("dict[str, Any]", result["proof"])
    if proof["kind"] == "claim":
        return _waits(_CLAIM_WAITS.get(result["limits"] or "", "unproven"))
    about = card["scope"]["revision"] if card["scope"] is not None else None
    if proof["kind"] == "merge" and about is not None and about not in (proof["head"], proof["commit"]):
        return _waits("other_commit")
    return _keep(call, card, proof["kind"], opened.read.sources[result["evidence"][0]], card["effective_at"])


def _keep(call: MapCall, card: wire.Result, by: str, source: wire.SourceRef, effective_at: int | None) -> cards.CardEnding:
    """Store that `source` settled the card. One that its turn wrote again meanwhile is left as it is: that was not looked at."""
    evidence = card["evidence"] if by == "turn" else [*(ref for ref in card["evidence"] if ref != source["id"]), source["id"]]
    if len(evidence) > wire.MAP_EVIDENCE_MAX:
        return _waits("full")

    def settled(current: Mapping[str, Any]) -> Mapping[str, Any]:
        if current["rev"] != card["rev"] or current["card"] is None:
            return current
        ended = {**current["card"], "standing": "settled"}
        return {**current, "card": ended, "evidence": evidence, "effective_at": effective_at}

    event = MapEvent("result", cast(Any, settled), _BRIDGE, subject=card["id"])
    call.check_on()
    try:
        kept = call.rack.store.append_events(call.project.id, [what_was_read(source), event])[-1]
    except MapRefused as refused:
        if refused.code != "full":
            raise
        return _waits("full")
    now = cast(wire.Result, kept.item)["card"]
    if now is None or now["standing"] != "settled":
        return _waits("turn")
    return {"standing": "settled", "by": by, "source": source["id"], "wait": None, "doubt": None}


def _settled(call: MapCall, card: wire.Result, thread: Thread | None) -> cards.CardEnding:
    """What settled a card, and whether that still holds."""
    then = _sources(call, card, rev=card["rev"])
    turn, last = then[card["evidence"][0]], then.get(card["evidence"][-1])
    if turn["effective_at"] is not None or last is None:
        reopened = thread is not None and not thread.over
        return {
            "standing": "settled",
            "by": "turn",
            "source": turn["id"],
            "wait": None,
            "doubt": "changed" if reopened else None,
        }
    opened = open_run(call, last["id"])
    now = opened.read.sources.get(last["id"]) if opened is not None else None
    return {
        "standing": "settled",
        "by": last["locator"]["kind"],
        "source": last["id"],
        "wait": None,
        "doubt": _doubt(last, now, readable=opened is not None and opened.read.run is not None),
    }


def _doubt(then: wire.SourceRef, now: wire.SourceRef | None, *, readable: bool) -> str | None:
    if not readable or (now is not None and now["coverage"]["state"] == "unavailable"):
        return "unreadable"
    if now is None or now["coverage"]["state"] == "missing":
        return "removed"
    return "changed" if now["revision"] != then["revision"] or now["latest"] not in (None, now["revision"]) else None


def _waits(why: str) -> cards.CardEnding:
    return {"standing": "provisional", "by": None, "source": None, "wait": why, "doubt": None}


def _sources(call: MapCall, card: wire.Result, *, rev: int | None = None) -> dict[str, wire.SourceRef]:
    named = [ref for ref in card["evidence"] if wire.node_kind(ref) == "source"]
    return cast("dict[str, wire.SourceRef]", call.rack.store.read_as_of(call.project.id, rev=rev).items(named))


def _step_of(call: MapCall, card: wire.Result) -> wire.SourceRef | None:
    """The step that a card can be for: the second thing it cites. A writer may have cited one there that is not its own, so whose step
    it is is asked of the run."""
    second = _sources(call, card).get(card["evidence"][1]) if len(card["evidence"]) > 1 else None
    return second if second is not None and second["locator"]["kind"] == "step" else None


# ── The conversation of a card ────────────────────────────────────────────────────────────────────────────────────


def session_path(call: MapCall, card: str, thread: Thread | None) -> tuple[list[cards.CardRow], bool]:
    """The cards of this project that the conversation left, in the order of its turns, and whether there are more. The one that was
    asked about is always there, with those around it."""
    view = call.rack.store.read_as_of(call.project.id)
    ids = [cards.card_id(call.project.id, name) for names in (thread.turns if thread is not None else ()) for name in names]
    held: dict[str, Any] = view.items([card])
    for part in in_batches(ids, wire.MAP_REPLY_MAX):
        held.update(view.items(part))
    found = [ref for ref in dict.fromkeys(ids) if ref in held]
    if card not in found:
        found.append(card)
    most = wire.MAP_PAGE_MAX
    start = max(0, min(found.index(card) - most // 2, len(found) - most))
    return [card_row(held[ref]) for ref in found[start : start + most]], len(found) > most


def card_row(card: wire.Result) -> cards.CardRow:
    said = card["card"]
    return {
        "id": card["id"],
        "rev": card["rev"],
        "title": card["title"],
        "standing": said["standing"] if said is not None else None,
        "effective_at": card["effective_at"],
        "observed_at": card["observed_at"],
    }


def session_of(call: MapCall, asked: cards.SessionRequest) -> cards.SessionReply:
    view = call.rack.store.read_as_of(call.project.id)
    card = cast("wire.Result | None", view.items([asked["card"]]).get(asked["card"]))
    if card is None or "card" not in card:
        raise MapRefused("unknown_ref", NO_REF)
    turn = _sources(call, card)[card["evidence"][0]]
    thread, coverage = find_thread(call, turn["locator"])
    ending = settle_card(call, card, thread, coverage) if card["card"] is not None else None
    rows, cut = session_path(call, card["id"], thread)
    view = call.rack.store.read_as_of(call.project.id)
    return {
        "project": view.project,
        "card": card["id"],
        "source": cast(wire.SourceRef, view.items([turn["id"]])[turn["id"]]),
        "ending": ending,
        "coverage": coverage,
        "turns": len(thread.turns) if thread is not None else 0,
        "place": thread.place if thread is not None else None,
        "resumed": thread.files - 1 if thread is not None else 0,
        "asked_at": thread.asked_at if thread is not None else None,
        "ended_at": thread.ended_at if thread is not None else None,
        "cards": rows,
        "cut": cut,
    }


# ── What was said ─────────────────────────────────────────────────────────────────────────────────────────────────


def words_of(call: MapCall, asked: cards.WordsRequest) -> cards.WordsReply:
    """The last messages of a turn that left a card. Only a turn that this project's store has can be asked for."""
    if call.caller.pane:  # a session's, whatever else it carries: owned by visibility.py, see the note there
        raise MapRefused("not_operator", NOT_A_SESSION)
    view = call.rack.store.read_as_of(call.project.id)
    source = cast("wire.SourceRef | None", view.items([asked["source"]]).get(asked["source"]))
    if source is None or source["locator"]["kind"] != "turn":
        raise MapRefused("unknown_ref", NO_REF)
    most = cards.MAP_TURN_MESSAGES_MAX
    rows: list[sqlite3.Row] = []
    thread, coverage = find_thread(call, source["locator"])
    if thread is not None:
        try:
            with open_ledger(call) as conn:
                if conn is not None:
                    rows = conn.execute(
                        "SELECT seq, ts, role, text FROM messages WHERE file_id = ? AND role IN (SELECT value FROM json_each(?))"
                        " AND turn_idx IN (SELECT value FROM json_each(?)) ORDER BY seq DESC LIMIT ?",
                        (thread.file, compact_json(cards.MAP_TURN_ROLES), compact_json(thread.rows), most + 1),
                    ).fetchall()
        except (LedgerBusy, sqlite3.Error, OSError):
            coverage = UNREADABLE
    shown = [_message(row) for row in reversed(rows[:most])]
    return {
        "project": view.project,
        "source": source,
        "coverage": coverage,
        "messages": [message for message in shown if message["text"]],
        "cut": len(rows) > most,
    }


def _message(row: sqlite3.Row) -> cards.TurnMessage:
    text, most = cleaned(row["text"]), wire.MAP_TEXT_MAX
    return {
        "seq": row["seq"],
        "role": row["role"],
        "at": max(0, int(row["ts"])) if row["ts"] is not None else None,
        "text": Cut.of(text[:most].strip(), text),
        "cut": len(text) > most,
    }
