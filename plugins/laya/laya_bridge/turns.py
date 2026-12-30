"""THE turn identity: which stored texts are one finished turn.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

WHY A TURN HAS SEVERAL KEYS. A key is the hash of a text, and one closing message is stored as several texts: the
export's (its last 2,000 characters), and one state per question version it was judged at (the reply alone, or the
request and the reply, each cut to that version's budget). A turn can also be judged again long after it ended, when a
new version is served. A rule that knew one key let the same turn back in under another, with its verdict on it. So
whatever must hold for a TURN (the blind study's draw, its holds, the label budget, the sweep) asks here.

THE RULE. Two texts are one turn when all of these hold:
- the same conversation, when both sides know it. The export does not, nor does a row from before 2026-11-07;
- the same request, when both sides know it. Four requests in one conversation answered "Done." are four turns. A side
  that knows neither is told apart by its reply alone;
- the same whole reply. Two replies kept whole are compared letter for letter. A reply the state CUT is compared by
  everything that was kept of it: its length when both recorded one, its end, and its opening when both openings start
  at the same place. A text that was not cut is never matched by its end alone: "Done." is not the end of anything, and
  a closing paragraph every report shares does not make the reports one.
A HOLD ASKS LESS (`hold`). The bridge pairs the last reply with the newest prompt, so a turn judged again after `/model`
was typed, or any prompt not answered yet, carries that one: one reply, two requests. What is held must stay held then,
so with the conversation known and the same reply the request has no say. It holds a few turns too many, which costs
nothing. Counting turns needs the strict rule, and which message each verdict was on (laya-lab `study_draw.py`
`one_each`).

WHAT IT CANNOT TELL. Two cut replies whose openings start at different places (a version 2 to 4 state of a message past
its tail, against a 5 or 6) in one conversation, with one of them from before 2026-12-06, when a row began to record its
message's length: only their ends are left to compare, some 400 characters of them, and they are taken as one turn.

HOW A REPLY IS CUT: owned by bridge/tldrack/open_work.py (`fit_hand_off`, `fit_closing`, `join_ends`, `StateSpec`) —
see the notes there. This plugin cannot import it, so `VERSIONS` and `split` are its twin, pinned to it over every
version by lab/tests/test_turns.py.

NOT TRANSITIVE. A text that knows no conversation can match two that know different ones, and one that knows no request
two that answered different ones. So this answers pairs, never groups: a caller that wants one key per turn starts from
the texts that know most (laya-lab `study_draw.py` `one_each`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import chain
from pathlib import Path
from typing import Any

from laya_bridge import files, ledger, paths, rows
from laya_bridge.review_surfaces import REVIEW_SURFACES, ReviewSurface


@dataclass(frozen=True)
class Fit:
    """What one question version does to a turn: copy of the fields of open_work.py `StateSpec` that decide a cut."""

    chars: int
    prefixed: bool = False  # it may put a request or a facts line ahead of the reply
    opening: bool = False  # a cut reply starts as the message does, not as its last `TAIL_CHARS` do


VERSIONS = {
    2: Fit(1300),
    3: Fit(1300, prefixed=True),
    4: Fit(1300, prefixed=True),
    5: Fit(1300, prefixed=True, opening=True),
    6: Fit(2600, prefixed=True, opening=True),
}
#: What a row of an unknown version is read as, as open_work.py `state_judges` reads it.
UNKNOWN = VERSIONS[2]
#: copies of transcript.py CLOSING_TEXT_MAX_CHARS and open_work.py STATE_HEAD_CHARS, STATE_MAX_CHARS and the marks.
TAIL_CHARS = 2_000
HEAD_CHARS, HEAD_OF = 450, 1_300
ELISION = " … "
CODE_FENCE = re.compile(r"```[^\n]*\n.*?```", re.DOTALL)
CODE_PLACEHOLDER = "[code block]"
CODE_MARK = re.compile(r"```|\[code block\]")
REQUEST_LABEL, FACTS_LABEL, REPLY_LABEL, PART_BREAK = "Request: ", "Facts:", "Reply: ", "\n\n"
#: A cut state fills its budget, less the white space trimmed where it was joined: a shorter one with an ellipsis in it
#: was written that way.
TRIMMED_MAX = 80
#: How much of a text's end files it (`Index`): enough to part most turns, less than any cut keeps.
FILED_BY = 24
#: Where a text starts: with the message, with its last `TAIL_CHARS`, or with one of the two (a row from before
#: `closing_chars` does not say how long its message was).
MESSAGE, TAIL, EITHER = "message", "tail", "either"


@dataclass(frozen=True)
class View:
    """What a text shows of its message, fenced code collapsed: where it starts (`MESSAGE`, `TAIL`, `EITHER`), what is
    kept from there, what is kept to the end, and whether that is everything between."""

    start: str
    head: str
    end: str
    whole: bool


@dataclass(frozen=True)
class Said:
    """One stored text of a finished turn. `raw` is its reply letter for letter (`raw_tail`: only its last
    `TAIL_CHARS`), None when the state changed it."""

    key: str
    views: tuple[View, ...]
    raw: str | None = None
    raw_tail: bool = False
    chars: int | None = None
    conversation: str | None = None
    request: str | None = None
    decision_id: str | None = None
    subject: str | None = None
    at: str | None = None


def split(state: str, version: object) -> tuple[str | None, str]:
    """(request, reply) of a state: the twin of open_work.py `split_state`, for a row that recorded no `parts`."""
    fit = VERSIONS.get(version, UNKNOWN) if isinstance(version, int) else UNKNOWN
    cut = state.find(PART_BREAK + REPLY_LABEL)
    if not fit.prefixed or cut < 0:
        return None, state
    request, facts = None, False
    for part in state[:cut].split(PART_BREAK):
        if part.startswith(REQUEST_LABEL) and request is None and not facts:
            request = part[len(REQUEST_LABEL) :]
        elif part.startswith(FACTS_LABEL) and not facts:
            facts = True
        else:
            return None, state
    return request, state[cut + len(PART_BREAK + REPLY_LABEL) :]


def _collapsed(text: str, headless: bool = False) -> tuple[str, ...]:
    """`text` with its fenced code collapsed, as a cut state has it. A text that lost its start (`headless`) may begin
    inside a code block, which pairs every fence after it the other way round: both readings then."""
    found = [CODE_FENCE.sub(CODE_PLACEHOLDER, text).strip()]
    if headless and "```" in text:
        found.append(CODE_FENCE.sub(CODE_PLACEHOLDER, f"```\n{text}").strip())
    return tuple(dict.fromkeys(found))


def _whole_views(text: str, start: str) -> tuple[View, ...]:
    """The views of a reply nothing was cut from. One longer than the tail is also seen as its tail."""
    found = [View(start, each, each, True) for each in _collapsed(text, start == TAIL)]
    if start == MESSAGE and len(text) > TAIL_CHARS:
        found += [View(TAIL, each, each, True) for each in _collapsed(text[-TAIL_CHARS:], True)]
    return tuple(found)


def _cut_views(reply: str, budget: int, start: str) -> tuple[View, ...]:
    """Every way `reply` can be a head and an end joined by `ELISION` in `budget` characters: more than one when the
    message has an ellipsis of its own near its start."""
    head = HEAD_CHARS * budget // HEAD_OF
    tail = budget - head - len(ELISION)
    if len(reply) < budget - TRIMMED_MAX:
        return ()
    found, at = [], reply.find(ELISION)
    while 0 <= at <= head:
        end = reply[at + len(ELISION) :]
        if len(end) <= tail:
            found.append(View(start, reply[:at], end, False))
        at = reply.find(ELISION, at + 1)
    return tuple(found)


def said_state(
    key: str,
    state: str,
    version: object,
    *,
    chars: int | None = None,
    parts: tuple[str | None, str] | None = None,
    **known: Any,
) -> Said:
    """The turn a judged `state` is of. `chars` is its closing message's own length, and `parts` its request and reply
    when the row recorded where they are."""
    request, reply = parts if parts is not None else split(state, version)
    fit = VERSIONS.get(version, UNKNOWN) if isinstance(version, int) else UNKNOWN
    budget = fit.chars - (len(state) - len(reply))
    start = MESSAGE if fit.opening else EITHER if chars is None else TAIL if chars > TAIL_CHARS else MESSAGE
    reply = reply.strip()
    if chars is not None and chars <= budget:  # it fitted, so nothing was touched
        return Said(key, _whole_views(reply, MESSAGE), reply, chars=chars, request=request, **known)
    cut = _cut_views(reply, budget, start)
    if chars is None and not cut and CODE_PLACEHOLDER not in reply:
        return Said(key, _whole_views(reply, MESSAGE), reply, request=request, **known)
    return Said(key, (*cut, View(start, reply, reply, True)), chars=chars, request=request, **known)


def said_text(key: str, text: str, **known: Any) -> Said:
    """The turn an exported closing is of: the whole message, or its last `TAIL_CHARS` when it is exactly that long."""
    tail = len(text) == TAIL_CHARS
    return Said(
        key,
        _whole_views(text.strip(), TAIL if tail else MESSAGE),
        text.strip(),
        raw_tail=tail,
        chars=None if tail else len(text),
        **known,
    )


def _named(value: object, shape: re.Pattern[str]) -> str | None:
    return value if isinstance(value, str) and shape.fullmatch(value) else None


def said_decision(key: str, decision: Mapping[str, Any]) -> Said | None:
    """The turn a ledger decision judged, or None for a row that kept no text. A row is a file on disk: every field is
    checked again, and one that does not hold is unknown."""
    state = decision.get("state")
    if not isinstance(state, str) or not state.strip():
        return None
    known = {
        "conversation": _named(decision.get("conversation"), ledger.CONVERSATION),
        "subject": _named(decision.get("subject"), ledger.SUBJECT),
        "decision_id": decision["decision_id"],
        "at": decision["at"],
    }
    if decision.get("state_truncated"):  # only its end was kept
        return Said(key, tuple(View(TAIL, "", each, False) for each in _collapsed(state, True)), **known)
    parts = None
    if "parts" in decision:
        try:
            spans = ledger.clean_parts(decision["parts"], state)
            parts = (state[slice(*spans["request"])] if "request" in spans else None, state[slice(*spans["reply"])])
        except ledger.LedgerTagError:
            parts = None
    chars = decision.get("closing_chars")
    version = decision.get("question_version")
    return said_state(key, state, version, chars=chars if files.is_count(chars) else None, parts=parts, **known)


# ── the comparison ────────────────────────────────────────────────────────────


@lru_cache(maxsize=4096)
def _flat(request: str) -> str:
    return " ".join(CODE_FENCE.sub(CODE_PLACEHOLDER, request).split())


def _same_request(one: str, other: str) -> bool:
    """Two stored requests, each a flattened head of the one typed (open_work.py `fit_request`)."""
    if one == other:
        return True
    short, long = sorted((_flat(one), _flat(other)), key=len)
    return short == long or (short.endswith("…") and long.startswith(short[:-1]))


def _same_raw(one: Said, other: Said) -> bool:
    if one.raw_tail == other.raw_tail:
        return one.raw == other.raw
    whole, tail = (other, one) if one.raw_tail else (one, other)
    return str(whole.raw).endswith(str(tail.raw))


def _long(one: Said, other: Said) -> bool | None:
    """Is the message longer than its own tail, as far as either text can say? None: neither can."""
    for said in (one, other):
        if said.chars is not None:
            return said.chars > TAIL_CHARS
        if said.raw is not None:
            return said.raw_tail or len(said.raw) > TAIL_CHARS
    return None


def _fits(one: View, other: View, long: bool | None) -> bool:
    """Can both views be of one message, `long` or not (`_long`)?"""

    def start(view: View) -> str:
        return view.start if long is None or view.start == MESSAGE else TAIL if long else MESSAGE

    # Two `EITHER`s are cut by one rule (versions 2 to 4), so wherever they start it is the same place.
    together = start(one) == start(other)
    if one.whole and other.whole:
        if one.end == other.end:
            return True
        by_start = {start(view): view.end for view in (one, other)}
        return by_start.keys() == {MESSAGE, TAIL} and by_start[MESSAGE].endswith(by_start[TAIL])
    if one.whole or other.whole:
        whole, cut = (one, other) if one.whole else (other, one)
        if not whole.end.endswith(cut.end):
            return False
        # A tail does not hold the message's opening, so it has no say on one; the message holds both.
        return whole.end.startswith(cut.head) if together else start(whole) != MESSAGE or cut.head in whole.end
    ends, heads = (sorted(pair, key=len) for pair in ((one.end, other.end), (one.head, other.head)))
    return ends[1].endswith(ends[0]) and (not together or heads[1].startswith(heads[0]))


def _after_code(said: Said) -> set[str]:
    """What follows the last code block, for each view that has one."""
    return {CODE_MARK.split(view.end)[-1].strip() for view in said.views if CODE_MARK.search(view.end)}


def same(one: Said, other: Said, *, hold: bool = False) -> bool:
    """Are the two texts one turn (the module note: THE RULE; `hold`: A HOLD ASKS LESS)? Symmetric, and pure."""
    placed = bool(one.conversation and other.conversation)
    if placed and one.conversation != other.conversation:
        return False
    if not (hold and placed) and one.request and other.request and not _same_request(one.request, other.request):
        return False
    lengths = {said.chars for said in (one, other) if said.chars is not None}
    if len(lengths) > 1:
        return False
    if one.raw is not None and other.raw is not None:
        return _same_raw(one, other)
    long = _long(one, other)
    if any(_fits(a, b, long) for a in one.views for b in other.views):
        return True
    # A tail that opens inside a code block collapses its fences the other way round, and once it is cut again neither
    # reading can be rebuilt. The same conversation and the same length still name the message, with what follows the
    # last block to say so.
    return (
        one.conversation is not None
        and one.conversation == other.conversation
        and one.chars is not None
        and one.chars == other.chars
        and one.chars > TAIL_CHARS
        and not _after_code(one).isdisjoint(_after_code(other))
    )


def _filed(said: Said) -> Iterator[object]:
    """Where `said` is filed: two texts of one turn always share a place."""
    for view in said.views:
        yield view.end[-FILED_BY:]
    if said.conversation is not None and said.chars is not None and said.chars > TAIL_CHARS:
        yield said.conversation, said.chars


class Index:
    """Texts filed so that `matches` compares a handful of them, never all: by what they say (`_filed`), then by
    conversation, since many turns end in the same short sentence."""

    def __init__(self, texts: Iterable[Said] = ()) -> None:
        self.of: dict[str, list[Said]] = {}
        self._places: dict[object, dict[str | None, list[Said]]] = {}
        for said in texts:
            self.add(said)

    def add(self, said: Said) -> None:
        self.of.setdefault(said.key, []).append(said)
        for place in dict.fromkeys(_filed(said)):
            self._places.setdefault(place, {}).setdefault(said.conversation or None, []).append(said)

    def matches(self, said: Said, *, hold: bool = False) -> list[Said]:
        """Every text here that is the same turn as `said` (`same`), itself included when it is here."""
        found: dict[int, Said] = {}
        for place in dict.fromkeys(_filed(said)):
            talks = self._places.get(place, {})
            near = [talks.get(said.conversation, ()), talks.get(None, ())] if said.conversation else talks.values()
            for other in chain.from_iterable(near):
                if id(other) not in found and same(said, other, hold=hold):
                    found[id(other)] = other
        return list(found.values())


# ── the store's texts ─────────────────────────────────────────────────────────

UNLABELLED_CAP_BYTES = 16 * 1024 * 1024
_EXPORTS = files.StampedCache()
_PARSERS: dict[str, Any] = {}


def _export_parser(spec: ReviewSurface) -> Any:
    """One parser per surface (the cache keys on the function), keyed by `rows.state_key(text)`; a text the
    surface does not admit (`ReviewSurface.admits`) is not read at all."""
    parser = _PARSERS.get(spec.name)
    if parser is None:

        def parse(data: bytes) -> dict[str, str]:
            parsed, _bad = files.parse_jsonl(data)
            found: dict[str, str] = {}
            for row in parsed:
                text = row.get(spec.text_field)
                if isinstance(text, str) and text.strip() and spec.admits(text):
                    found[rows.state_key(text)] = text
            return found

        parser = _PARSERS[spec.name] = parse
    return parser


def unlabelled_texts(base: Path, spec: ReviewSurface) -> tuple[str, dict[str, str]]:
    """(source code, `{key: text}`) of laya-lab's export."""
    code, found = _EXPORTS.get(paths.data_file(base, spec.stem, "unlabelled"), UNLABELLED_CAP_BYTES, _export_parser(spec))
    return code, found or {}


def decision_key(decision: Mapping[str, Any] | None, surface: str) -> str | None:
    """A ledger decision's text key (`state_hash[:16]`, `rows.state_key`'s), or None for a row of another surface or
    without a whole hash."""
    if decision is None or decision.get("surface") != surface:
        return None
    digest = decision.get("state_hash")
    return digest[:16] if isinstance(digest, str) and len(digest) == 64 else None


@dataclass
class Store:
    """Every text of one surface as a turn, read once each: a ledger only grows, so the next read takes what is new.
    `seen` is what was read, by decision id and by export key, `placed` the keys judged in a known conversation."""

    base: Path
    surface: str
    seen: set[str] = field(default_factory=set)
    placed: set[str] = field(default_factory=set)
    #: None before the first pass, and after one that was not finished: the next then reads every row again.
    rows: ledger.Follower | None = None

    def fresh(self) -> Iterator[Said]:
        """The turns of the texts no earlier call gave, every ledger decision's and then the export's.

        An exported text knows no conversation. One whose key the ledger judged in a known conversation is that
        decision's text and adds nothing: read as "any conversation", a graded "Done." would be every "Done."."""
        follower, self.rows = self.rows or ledger.Follower(self.base, self.surface), None
        anew, found = follower.read()
        if anew:
            self.placed = set()
        for row in found:
            key = decision_key(row, self.surface) if row["kind"] == "decision" else None
            if key is None:
                continue
            if isinstance(row.get("state"), str) and _named(row.get("conversation"), ledger.CONVERSATION):
                self.placed.add(key)
            if row["decision_id"] not in self.seen:
                self.seen.add(row["decision_id"])
                said = said_decision(key, row)
                if said is not None:
                    yield said
        for key, text in unlabelled_texts(self.base, REVIEW_SURFACES[self.surface])[1].items():
            if key not in self.seen and key not in self.placed:
                self.seen.add(key)
                yield said_text(key, text)
        self.rows = follower


def stamps(base: Path, surface: str) -> tuple:
    """What `Store.fresh` depends on, for a memo: the export, the ledger's folder and its active file."""
    folder = base / paths.LEDGER_DIRNAME
    watched = (paths.data_file(base, REVIEW_SURFACES[surface].stem, "unlabelled"), folder, folder / f"{surface}.jsonl")
    return tuple(files.stamp_of(path) for path in watched)
