"""What the operator typed after a turn, as one of five words: only with a consent of its own, and only for turns that were drawn.

A REPLY IS A CUE TO LOOK, AND PROVES NOTHING. That somebody typed after a turn does not say that the turn was good or bad, and that nobody
did says nothing at all: a turn with no reply yet has a row with no kind, which is never counted as an answer. The kind is a guess off a
few English words (`kind_of`). It may order what a person looks at in a comparison of work that is over, and nothing else may read it.

TWO CONSENTS. A trial that is on (`trial.py`), and `allow_replies` in it. Only a turn that ended while the second held is looked at, so
nothing that was typed before it is opened. To withdraw either removes every row at once (rack_db.py V44). The consent is asked for again
before each turn is opened and once more inside each write, by a token that is new each time: what was read under one that is over is
dropped.

WHICH TURNS. Those that left a card in this project, flagged or not, for only of these does the map know whose they are. One in two is
drawn, by a digest of the card with the token: pressing again draws nobody else, and nobody can tell from a card whether it is. A turn is
drawn before its reply is looked for, so what came after has no say in it. SAMPLES_MAX is the most of a project.

WHICH REPLY: the next prompt of a human in the same conversation, in the files that hold the turn (`card_links.py` `files_of`), a resume's
copy too. A turn that a machine, the rack or another agent opened is gone over and counted (`between`), for with one in between the
human may have answered that. What was typed into the turn while it ran is no reply, and neither is anything after a turn that was cut
off. A conversation that only opens alike is another one.

ONLY ROWS THAT THE LEDGER HAS are read, and no transcript. Nothing is read while an ingest runs, or after one that broke off: until its
last pass, a prompt that an agent typed looks like the operator's (`ledger/relay.py`, which also says which ones it cannot tell).

WHAT IS KEPT: the card, the kind, how many turns were in between, and a digest of which prompt it was. Never a word of it, in the store, a
log or a reply. Each look checks that the turn and the reply are still in the ledger. When the turn is gone the row goes, and when only
the reply is, its kind does. So it is when the ledger itself was removed. A ledger that is busy or switched off removes nothing and adds
nothing. That the client cleaned up its own transcript is no removal: the ledger is there to outlive that.
"""

from __future__ import annotations

import hashlib
import math
import re
import secrets
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, cast

from tldrack.findings import compact_json
from tldrack.ledger.fold import HUMAN_ORIGINS
from tldrack.ledger.reader import LEDGER_EMPTY, LedgerBusy, ledger_ready
from tldrack.ledger.relay import prompt_body, rack_tag
from tldrack.project_map import wire
from tldrack.project_map.card_links import files_of, open_ledger
from tldrack.project_map.metrics import trial_that_is_on
from tldrack.project_map.ops import MapCall
from tldrack.project_map.run_sources import COVERED, NOT_CHECKED, UNREADABLE
from tldrack.project_map.store import MapRefused, MapStore, MapView, in_batches, switched_on_in, writing
from tldrack.project_map.trial import NO_TRIAL, expect_begun, pilot_in

KINDS = ("continuation", "doubt", "correction", "direction", "unknown")
SAMPLES_MAX = 200
#: Turns that one press may look up to find new ones to draw.
LOOK_MAX = 200
#: One turn in so many is drawn.
ONE_IN = 2
#: What `kind_of` is. Other rules take the next number.
KIND_RULES = 1
#: The characters of a prompt that are looked at. What it is about is said first.
OPENING_MAX = 400

NO_CONSENT = "nobody agreed to have later replies looked at"


@dataclass(frozen=True)
class Consent:
    token: str
    since: int


@dataclass(frozen=True)
class FollowUp:
    """A turn that was drawn, by its card. `kind` and `between` are None while nobody has typed anything."""

    card: str
    kind: str | None
    between: int | None


@dataclass(frozen=True)
class Looked:
    """What a look came to: how the ledger was, how many turns were drawn now, and how many replies were new."""

    coverage: wire.Coverage
    drawn: int
    new_replies: int


# ── The consent ───────────────────────────────────────────────────────────────────────────────────────────────────


def allow_replies(store: MapStore, project: str, *, begun: int | None = None) -> Consent:
    """The operator agrees, from now on. Said twice, it holds from the first time."""
    with writing(store.db) as conn:
        expect_begun(conn, project, begun)
        if pilot_in(conn, project) is None:
            raise MapRefused("off", NO_TRIAL)
        conn.execute(
            "INSERT OR IGNORE INTO map_trial_consents (project, token, since) VALUES (?, ?, ?)",
            (project, secrets.token_hex(16), int(store.clock())),
        )
        return cast(Consent, consent_in(conn, project))


def forbid_replies(store: MapStore, project: str, *, begun: int | None = None) -> None:
    """Withdraw that, with every row that came of it. It works in a project that is off or that moved."""
    store.known(project)
    with writing(store.db) as conn:
        expect_begun(conn, project, begun)
        conn.execute("DELETE FROM map_trial_consents WHERE project = ?", (project,))


def consent_in(conn: sqlite3.Connection, project: str) -> Consent | None:
    """The consent that holds in a project, or None."""
    row = conn.execute("SELECT token, since FROM map_trial_consents WHERE project = ?", (project,)).fetchone()
    return Consent(row["token"], row["since"]) if row is not None else None


def _holds(conn: sqlite3.Connection, project: str, consent: Consent) -> None:
    if consent_in(conn, project) != consent:
        raise MapRefused("off", NO_CONSENT)


# ── The sample ────────────────────────────────────────────────────────────────────────────────────────────────────


def follow_ups_in(conn: sqlite3.Connection, project: str) -> list[FollowUp]:
    """The turns that were drawn in a project."""
    rows = conn.execute(
        "SELECT card, kind, between_turns FROM map_trial_followups WHERE project = ? ORDER BY card", (project,)
    ).fetchall()
    return [FollowUp(row["card"], row["kind"], row["between_turns"]) for row in rows]


def sample_followup(call: MapCall, begun: int) -> Looked:
    """Draw from the turns that ended since the consent, and look for the reply to each that was drawn."""
    store, project = call.rack.store, call.project.id
    with store.db.read() as conn:
        trial_that_is_on(conn, project, begun)
        consent = consent_in(conn, project)
    if consent is None:
        raise MapRefused("off", NO_CONSENT)
    look = _Look(call, consent)
    drawn = look.draw()
    new = look.again(open_prompts=True)
    return Looked(look.coverage, drawn, new)


def drop_what_is_gone(call: MapCall) -> None:
    """Remove what rested on something that the ledger no longer has. It opens no prompt."""
    with call.rack.store.db.read() as conn:
        consent = consent_in(conn, call.project.id)
    if consent is not None:
        _Look(call, consent).again(open_prompts=False)


@dataclass(frozen=True)
class _Prompt:
    """The prompt that came next, without its words. `digest` says which one it is."""

    file: int
    turn: int
    origin: str
    between: int
    digest: str


@dataclass(frozen=True)
class _Turn:
    """A turn that the ledger has. `ended_at` is None for one that runs, or that was cut off. `words` are the prompt's, when they were
    asked for."""

    ended_at: float | None
    reply: _Prompt | None
    words: str | None


class _Look:
    """One look at the ledger for one project, under one consent."""

    def __init__(self, call: MapCall, consent: Consent) -> None:
        self.call = call
        self.consent = consent
        self.project = call.project.id
        self.coverage: wire.Coverage = COVERED
        self.view: MapView = call.rack.store.read_as_of(self.project)

    def draw(self) -> int:
        """Take the turns that are to be drawn into the sample. How many are new."""
        with self.call.rack.store.db.read() as conn:
            held = {
                row["card"] for row in conn.execute("SELECT card FROM map_trial_followups WHERE project = ?", (self.project,))
            }
        new: list[str] = []
        left = [ref for ref in self.view.results_touched(self.consent.since) if ref not in held and self._is_drawn(ref)]
        turns = self._turns_of(left[:LOOK_MAX])
        for card in (each for each in left if each in turns):
            if len(held) + len(new) >= SAMPLES_MAX or self.coverage != COVERED:
                break
            turn = self._turn(turns[card])
            if turn is not None and turn.ended_at is not None and turn.ended_at >= self.consent.since:
                new.append(card)
        with self._writing() as conn:
            kept = conn.execute("SELECT COUNT(*) FROM map_trial_followups WHERE project = ?", (self.project,)).fetchone()[0]
            before = conn.total_changes
            conn.executemany(
                "INSERT OR IGNORE INTO map_trial_followups (project, card, drawn_at) VALUES (?, ?, ?)",
                [(self.project, card, int(self.call.rack.store.clock())) for card in new[: max(0, SAMPLES_MAX - kept)]],
            )
            return conn.total_changes - before

    def again(self, *, open_prompts: bool) -> int:
        """Look at every turn of the sample once more. How many replies are new."""
        with self.call.rack.store.db.read() as conn:
            _holds(conn, self.project, self.consent)  # without it there are no rows, and that is no answer
            rows = conn.execute("SELECT card, reply FROM map_trial_followups WHERE project = ?", (self.project,)).fetchall()
        turns = self._turns_of([row["card"] for row in rows])
        found = 0
        for row in rows:
            named = turns.get(row["card"])
            turn = self._turn(named, open_prompt=open_prompts, known=row["reply"]) if named is not None else None
            if self.coverage != COVERED and not self._is_removed():
                break
            if turn is None:
                with self._writing() as conn:
                    conn.execute("DELETE FROM map_trial_followups WHERE project = ? AND card = ?", (self.project, row["card"]))
            elif (turn.reply.digest if turn.reply is not None else None) != row["reply"]:
                found += self._keep(row["card"], turn)
        return found

    def _keep(self, card: str, turn: _Turn) -> bool:
        """Say what came after a turn now, and nothing where no prompt was opened. Whether there is a reply."""
        said: tuple[object, ...] = (None, None, None, None)
        if turn.reply is not None and turn.words is not None:
            said = (kind_of(turn.words, turn.reply.origin), turn.reply.digest, turn.reply.between, KIND_RULES)
        with self._writing() as conn:
            conn.execute(
                "UPDATE map_trial_followups SET kind = ?, reply = ?, between_turns = ?, rules = ? WHERE project = ? AND card = ?",
                (*said, self.project, card),
            )
        return said[0] is not None

    @contextmanager
    def _writing(self) -> Iterator[sqlite3.Connection]:
        """A write that is refused once the consent is over, or the map or the project is off."""
        with writing(self.call.rack.store.db) as conn:
            self.call.rack.check_on()
            switched_on_in(conn, self.project)
            _holds(conn, self.project, self.consent)
            yield conn

    def _is_drawn(self, card: str) -> bool:
        said = hashlib.sha256(f"{self.consent.token} {card}".encode("ascii")).digest()
        return int.from_bytes(said[:8], "big") % ONE_IN == 0

    def _is_removed(self) -> bool:
        """Whether there was a ledger to read from, and its file is no longer there."""
        root = self.call.rack.ledger()
        return root is not None and ledger_ready(root) == LEDGER_EMPTY

    def _turns_of(self, cards: list[str]) -> dict[str, dict[str, str]]:
        """Where each card says that it is from: its first evidence. One whose words were removed is left out."""
        held: dict[str, Any] = {}
        for part in in_batches(cards, wire.MAP_REPLY_MAX):
            held.update(self.view.items(part))
        first = {ref: item["evidence"][0] for ref, item in held.items() if item.get("card") is not None}
        sources: dict[str, Any] = {}
        for part in in_batches(list(first.values()), wire.MAP_REPLY_MAX):
            sources.update(self.view.items(part))
        found = {card: sources[ref]["locator"] for card, ref in first.items() if ref in sources}
        return {card: locator for card, locator in found.items() if locator["kind"] == "turn"}

    def _turn(self, locator: Mapping[str, str], *, open_prompt: bool = False, known: str | None = None) -> _Turn | None:
        """The turn, or None: the ledger has no such one, or cannot be read (`coverage`). With `open_prompt` the words of its reply come
        with it, unless that is the `known` one."""
        with self.call.rack.store.db.read() as conn:
            _holds(conn, self.project, self.consent)
        try:
            with open_ledger(self.call) as conn:  # asks for the switches once more
                if conn is None:
                    self.coverage = NOT_CHECKED
                    return None
                if _is_being_written(conn):
                    self.coverage = UNREADABLE
                    return None
                turn = _find(conn, locator["conversation"], locator["turn"], self.consent.token)
                if not open_prompt or turn is None or turn.reply is None or turn.reply.digest == known:
                    return turn
                words = _opening(conn, turn.reply)
        except (LedgerBusy, sqlite3.Error, OSError):
            self.coverage = UNREADABLE
            return None
        # The rack signs what it types, so that is known before the ledger's last pass says so.
        return _Turn(turn.ended_at, None if rack_tag(words) is not None else turn.reply, words)


# ── The ledger ────────────────────────────────────────────────────────────────────────────────────────────────────


def _is_being_written(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT finished_at FROM ingest_runs ORDER BY id DESC LIMIT 1").fetchone()
    return row is not None and row["finished_at"] is None


def _find(conn: sqlite3.Connection, conversation: str, turn: str, token: str) -> _Turn | None:
    """A turn with the human prompt that came next (module note)."""
    files: dict[int, list[sqlite3.Row]] = {}
    for row in conn.execute(
        "SELECT file_id, idx, origin, prompt_ts, end_ts, interrupted, turn_id, ended FROM turns"
        " WHERE file_id IN (SELECT value FROM json_each(?)) ORDER BY file_id, idx",
        (compact_json(sorted(files_of(conn, conversation))),),
    ):
        files.setdefault(row["file_id"], []).append(row)
    ends: list[float] = []
    replies: list[tuple[float, _Prompt]] = []
    there = cut_off = False
    for file, rows in files.items():
        places = [place for place, row in enumerate(rows) if row["turn_id"] == turn]
        if not places:
            continue
        there = True
        last, after = rows[places[-1]], rows[places[-1] + 1 :]
        cut_off = cut_off or bool(last["interrupted"])
        if (last["ended"] or after) and last["end_ts"] is not None:
            ends.append(last["end_ts"])
        for between, row in enumerate(after):
            if row["origin"] in HUMAN_ORIGINS:
                named = f"{token} {row['turn_id'] or row['prompt_ts']}"
                digest = hashlib.sha256(named.encode("utf-8")).hexdigest()
                at = row["prompt_ts"] if row["prompt_ts"] is not None else math.inf
                replies.append((at, _Prompt(file, row["idx"], row["origin"], between, digest)))
                break
    if not there:
        return None
    if cut_off:
        return _Turn(None, None, None)
    return _Turn(max(ends, default=None), min(replies, key=lambda each: each[0])[1] if replies else None, None)


def _opening(conn: sqlite3.Connection, prompt: _Prompt) -> str:
    row = conn.execute(
        "SELECT substr(text, 1, ?) AS opening FROM messages WHERE file_id = ? AND turn_idx = ? AND role = 'human' ORDER BY seq LIMIT 1",
        (OPENING_MAX, prompt.file, prompt.turn),
    ).fetchone()
    return row["opening"] if row is not None else ""


# ── The kind ──────────────────────────────────────────────────────────────────────────────────────────────────────

_GO_ON = (
    r"(?:ok(?:ay)?|k|y|yes|yep|yeah|yup|sure|go|go (?:on|ahead|for it)|continue|carry on|keep going|proceed|next|do (?:it|that|so)|"
    r"please|please do|sounds good|looks good|lgtm|perfect|great|good|nice|cool|thanks|thank you|thx|ty|ship it|merge it|agreed|approved)"
)
_CONTINUES = re.compile(rf"{_GO_ON}(?:[\s,.!]+{_GO_ON})*[\s.!]*")
_CORRECTS = re.compile(
    r"(?:no|nope|wrong|undo|revert|stop)\b(?! (?:problem|worries|rush|need))"
    r"|.*\b(?:(?:that|this|it)(?:'s| is| was) (?:wrong|not right|incorrect|not what)|not what i (?:asked|meant|wanted|said)|i meant"
    r"|i (?:said|asked for)|you (?:missed|forgot|broke|ignored|should(?: not|n't)? have)|still (?:broken|fails|failing|wrong|not)"
    r"|(?:does not|doesn't|did not|didn't) work)\b",
    re.DOTALL,
)
_DOUBTS = re.compile(
    r"(?:really|hm+|why)\b"
    r"|.*\b(?:are you (?:sure|certain)|(?:did|have) you (?:actually |really )?(?:check|test|verif|run|read|look|try|tried)\w*"
    r"|how do you know|how can you|i doubt|i(?:'m| am) not (?:sure|convinced)|is (?:that|this|it) (?:right|true|correct|really)"
    r"|(?:does|doesn't|wouldn't|won't) (?:that|this|it)\b[^.!\n]*\?)",
    re.DOTALL,
)
_DIRECTS = re.compile(
    r"(?:please |now |then |next,? |also |and |ok(?:ay)?,? |great,? |thanks[,.!]? )*"
    r"(?:(?:can|could|would) you |let(?:'s| us) |i (?:want|need|would like) you to )?(?:please )?"
    r"(?:add|build|change|check|clean|close|commit|compare|create|delete|do|document|draft|drop|explain|find|fix|give|implement|investigate"
    r"|list|look|make|merge|move|open|plan|put|refactor|remove|rename|replace|review|rewrite|run|send|show|split|start|switch|test|try"
    r"|update|use|verify|write)\b"
)


def kind_of(words: str, origin: str = "human") -> str:
    """What a prompt looks like, off its opening: one of KINDS. A command says nothing of the turn before it, and neither does an opening
    that fits none of the others, or both a doubt and a correction."""
    said = " ".join(prompt_body(words).casefold().replace("\u2019", "'").split())
    if not said or origin == "command" or said.startswith("/"):
        return "unknown"
    corrects, doubts = _CORRECTS.match(said) is not None, _DOUBTS.match(said) is not None
    if corrects or doubts:
        return "unknown" if corrects and doubts else "correction" if corrects else "doubt"
    if _CONTINUES.fullmatch(said):
        return "continuation"
    return "direction" if _DIRECTS.match(said) else "unknown"
