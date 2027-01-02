"""What was erased from the map, known again without its words.

The operator erases a text (`erase.py`), and the map must not take it back: a run is read again at every look, an old tab still has
the words, and other parts of the rack still keep them. So each erase leaves a digest, and whatever is stored or answered later is
compared with it.

WORDS IN A ROW. A text is its words and its marks, and blanks do not count: one that was put on one line is the same text. Capitals
count. What is found is that whole row, also inside a longer text, where only the row is replaced. Two different texts never get the same
marker, and the same text always does. So a comparison of two texts comes out as it did before, in every view of the past.

A LINE THAT WAS CUT is another row of words, and it still tells how the text begins. Two things keep that from being told:
- THE ORDER. First the line as the map shows it, then this, then any shorter cut. What is cut before it gets here knows the whole that it was cut
  from (`Cut`), so a text that goes on behind the cut is found too.
- HOW A LONG TEXT BEGINS (`Begins`) is known by digests of its own: its first 6 words and marks, its first 12, 24 and so on. What
  starts like that and ends in an ellipsis is a cut copy, whoever cut it and where. The steps are wide on purpose: with one for each word
  a text could be guessed a word at a time. So a line that goes another way between two of them is taken for a copy too. The preview shows it as
  the other thing that it is, to be left out. Its first line and its first sentence are known
  when they stand alone, as a title does that was made of a detail. And a text that was cut itself is known inside the longer one. A copy has a
  marker of its own, `#3.17`: how many words and marks it had. While a text is erased its words are still there (`row`), so a copy of 3 words is found in the map then. In
  another store or later it takes the 6, and the preview says that such a copy can be there.

THE DIGEST has a salt of its own project, so that it is nobody's but this map's. WHOEVER HAS THE FILE CAN TEST A GUESS with it, and
cannot read the words. Nothing that knows a text again could do better without a secret that is kept elsewhere. `opens` is 12 bits of
a digest of the first two words. Without it a long answer would be digested once for each length that an erased text has.

EVERYWHERE, OR ONLY THERE. What is erased everywhere is looked for in all that the project says from then on. That is so when the operator
left out nothing that holds the words, and the text is no short one, such as "Not now". Otherwise it is only looked for in the
things that it was erased from, and in what is read live from the same sources (`refs`): one erase would take "Not now" out of every answer that is
still to come. What the operator left out (`spared`) keeps its words, whatever it has in common with the others.

THE ORDER of the erases is kept: a later one may have been of a text that had the marker of an earlier one in it.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Any, NamedTuple, TypeVar, cast

#: A text with fewer words and fewer characters than these is a short one (module note).
DISTINCT_WORDS = 3
DISTINCT_CHARACTERS = 12
#: The words and marks of the shortest beginning that is known, and each next one is twice as long (module note). With fewer, a guess at
#: how a long text begins would be a short list to try.
FIRST_BEGINS = 6
#: The fields of a stored item that have words of somebody, whatever it is an item of. Any other is an id, a path, a time or a state.
TEXT_FIELDS = frozenset(
    (
        *("title", "reason", "answer", "detail", "test", "owner", "revisit", "outcome", "limits", "conditions"),
        *("how", "decision", "changes", "unless", "intent", "question", "check", "stop", "text", "name"),
    )
)
#: The fields that have none at any depth: who said it, where it is, what proves it.
_NO_WORDS = frozenset(("actor", "author", "maker", "locator", "proof", "coverage", "paths", "globs", "project", "label"))
#: The most that a field takes, as the wire has them. What a marker makes longer is cut to the one that it was under.
_LIMITS = (200, 2000, 8000)
_TOKEN = re.compile(r"\w+|[^\w\s]")
_SENTENCE = re.compile(r"(?<=[.?!])\s")
#: What a field that is not known to have words may hold instead: a state, an id, a path, an address.
_A_NAME = re.compile(r"[a-z]+(?:_[a-z]+)*|[a-z]+-[0-9a-f]{8,}|\S*[/:]\S*")
#: The id of a thing of the map, and where an item has its own. An answer names what a part of it is of in more ways.
_A_REF = re.compile(r"[a-z]+-[0-9a-f]{12,16}")
_ITS_OWN = ("id", "proposal")
_OF_A_PART = (*_ITS_OWN, "ref", "record", "source", "case", "feature", "goal")
#: Openings that a cover remembers the bits of.
_OPENINGS_KEPT = 50_000
_Said = TypeVar("_Said")
Refs = Sequence[str]
#: A digest, and how many words and marks it is of.
Row = tuple[int, str]


class Cut(str):
    """A text that was cut, with the `whole` that it was cut from. It is the shown text to everybody but a `Cover`. What was made for
    the map is made for it here too: no secret, and nothing that the wire refuses."""

    whole: str

    @classmethod
    def of(cls, shown: str, whole: str) -> str:
        if shown == whole:
            return shown
        cut = cls(shown)
        cut.whole = whole[: len(shown) + _LIMITS[-1]]  # no erased text is longer
        return cut


@dataclass(frozen=True)
class Begins:
    """How a long text begins (module note). `starts`: of its first words, the shortest first. `heads`: of its first line and its first
    sentence. `stem`: of all but the last word of a text that was cut itself."""

    starts: Sequence[Row] = ()
    heads: Sequence[Row] = ()
    stem: Row | None = None


@dataclass(frozen=True)
class Erasure:
    """One erase. `tokens`: how many words and marks the text had. Its words (`row`), and those of them that find each form of it (`hints`), are
    there only while it is being erased."""

    number: int
    at: int
    salt: str
    digest: str
    tokens: int
    opens: int
    everywhere: bool
    refs: frozenset[str] = frozenset()
    spared: frozenset[str] = frozenset()
    begins: Begins = Begins()
    hints: frozenset[str] = field(default=frozenset(), repr=False)
    row: Sequence[str] = field(default=(), repr=False)

    @cached_property
    def when(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.gmtime(self.at)) + " UTC"

    @cached_property
    def marker(self) -> str:
        return self.marker_of()

    def marker_of(self, tokens: int | None = None) -> str:
        """The one of a copy that was cut to so many."""
        return f"[erased {self.when} #{self.number}{'' if tokens is None else f'.{tokens}'}]"

    @cached_property
    def opening(self) -> str:
        """A word that is in each cut copy, while it is being erased."""
        return max(self.row[:DISTINCT_WORDS], key=len, default="")

    def reaches(self, refs: Refs) -> bool:
        """Whether it is looked for in what is said of `refs`: the thing itself first, then what that was read from."""
        return self.everywhere or (bool(refs) and refs[0] not in self.spared and not self.refs.isdisjoint(refs))

    def of(self, taken: Iterable[str], spared: Iterable[str]) -> Erasure:
        """This erase once it is known what it takes and what it leaves (module note)."""
        left = frozenset(spared)
        return replace(self, everywhere=self.everywhere and not left, refs=frozenset(taken) - left, spared=left)


def erasure_of(text: str, *, number: int, at: int, salt: str) -> Erasure:
    """The erase of a text. `everywhere`: it is no short one."""
    found = _tokens(text)
    begins, rows = _begins(text, found, salt)
    hints = frozenset(max(row, key=len) for row in (found, *rows) if row)
    return Erasure(
        *(number, at, salt, _digest(salt, found), len(found), _opens(salt, found[:2]), _is_distinct(text, found)),
        begins=begins,
        hints=hints,
        row=found,
    )


def _words_in(row: Sequence[str]) -> int:
    return sum(each[0].isalnum() or each[0] == "_" for each in row)


def _is_distinct(text: str, found: Sequence[str]) -> bool:
    return _words_in(found) >= DISTINCT_WORDS or len(text.strip()) >= DISTINCT_CHARACTERS


def _begins(text: str, found: list[str], salt: str) -> tuple[Begins, list[list[str]]]:
    """How a text begins, and the rows of words that this is known by."""
    dots = _dots_at_the_end(found)
    body = found[: -dots - 1] if dots else found
    sizes = [size for power in range(len(found).bit_length()) if (size := FIRST_BEGINS << power) < len(found) - dots]
    sizes = [size for size in sizes if _words_in(found[:size]) >= DISTINCT_WORDS]  # a rule or a table begins with marks alone
    line = text.strip().splitlines()[0] if text.strip() else ""
    heads = {
        tuple(row): None
        for head in (line, _SENTENCE.split(line, maxsplit=1)[0])
        if 1 < len(row := _tokens(head)) < len(found) and _is_distinct(head, row)
    }
    stem = body if dots and len(body) > 1 and _is_distinct(" ".join(body), body) else None
    rows = [found[: sizes[0]]] if sizes else []
    begins = Begins(
        tuple((size, _digest(salt, found[:size])) for size in sizes),
        tuple((len(row), _digest(salt, row)) for row in heads),
        (len(stem), _digest(salt, stem)) if stem else None,
    )
    return begins, [*rows, *map(list, heads), *([stem] if stem else [])]


def _tokens(text: str) -> list[str]:
    return [each.group() for each in _spans(text)]


def _spans(text: str) -> list[re.Match[str]]:
    """The words and marks of a text. What is not printed is a blank, as it is in a line of `near.py`."""
    return [each for each in _TOKEN.finditer(text) if each.group().isprintable()]


def _dots_at_the_end(row: Sequence[str], end: int | None = None) -> int:
    """How many marks the ellipsis has that a row ends in, or that there is before `end` of it."""
    end = len(row) if end is None else end
    if end and row[end - 1] == "…":
        return 1
    return 3 if end > 2 and row[end - 1] == row[end - 2] == row[end - 3] == "." else 0


def is_erased(text: str) -> bool:
    """Whether nothing is left of a text but one marker."""
    return re.fullmatch(r"\[erased \d{4}-\d\d-\d\d \d\d:\d\d UTC #\d+(?:\.\d+)?\]", text.strip()) is not None


def _digest(salt: str, tokens: Iterable[str]) -> str:
    return hashlib.sha256("\x1f".join((salt, *tokens)).encode("utf-8")).hexdigest()


def _opens(salt: str, first: Sequence[str]) -> int:
    return int(_digest(salt, ("opens", *first))[:3], 16)


@dataclass(frozen=True)
class Cover:
    """The erases of one project, which all have its one salt. Without one it changes nothing, and looks at nothing."""

    erasures: Sequence[Erasure] = ()

    def text(self, text: str, refs: Refs = ()) -> str:
        """`text` with a marker for each erased text in it. `refs`: what it is said of (`Erasure.reaches`)."""
        if not self.erasures:
            return text
        made = self._covered(text, refs)
        if isinstance(text, Cut) and (made == text or _dots_at_the_end(_tokens(made)) or not _dots_at_the_end(_tokens(text))):
            made = self._cut_again(text, made, refs)
        most = next((limit for limit in _LIMITS if len(text) <= limit), len(text))
        return made if len(made) <= most else made[: most - 1] + "…"

    def _covered(self, text: str, refs: Refs) -> str:
        for each in self.erasures if self._has_one(text, refs) else ():
            if each.reaches(refs):
                text = _without(text, each, len(text))[0]
        return text

    def _cut_again(self, text: Cut, made: str, refs: Refs) -> str:
        """`made` of the shown text, or what the whole comes to when an erased text goes on behind the cut. Nothing behind it is told."""
        dots = "…" if text.endswith("…") and not text.whole.startswith(text) else ""
        whole, upto = text.whole, len(text) - len(dots)
        if not self._has_one(whole, refs):
            return made
        for each in self.erasures:
            if each.reaches(refs):
                whole, upto = _without(whole, each, upto)
        return whole[:upto] + dots if whole != text.whole else made

    def line(self, text: str | None, refs: Refs = ()) -> str | None:
        return self.text(text, refs) if text is not None else None

    def item(self, item: _Said, refs: Refs = ()) -> _Said:
        """Something stored with its words covered, or itself when there is nothing to cover. A part with an id of its own is of that."""
        return cast(_Said, self._item(item, "", refs)) if self.erasures else item

    def reply(self, reply: _Said) -> _Said:
        """An answer, which has more kinds of fields than what is stored, and words of other stores. Each part is of what it names, or of
        what the part around it does."""
        return cast(_Said, self._reply(reply, "", ())) if self.erasures else reply

    def _item(self, value: Any, name: str, refs: Refs) -> Any:
        if isinstance(value, str):
            return self.text(value, refs) if name in TEXT_FIELDS else value
        if isinstance(value, Mapping):
            refs = _named(value, _ITS_OWN, refs)
            return {key: each if key in _NO_WORDS else self._item(each, key, refs) for key, each in value.items()}
        return [self._item(each, name, refs) for each in value] if isinstance(value, (list, tuple)) else value

    def _reply(self, value: Any, name: str, refs: Refs) -> Any:
        if isinstance(value, str):
            return value if name not in TEXT_FIELDS and _A_NAME.fullmatch(value) else self.text(value, refs)
        if isinstance(value, Mapping):
            refs = _named(value, _OF_A_PART, refs)
            return {key: each if key in _NO_WORDS else self._reply(each, key, refs) for key, each in value.items()}
        return [self._reply(each, name, refs) for each in value] if isinstance(value, (list, tuple)) else value

    # ── Whether there is one ──

    @cached_property
    def _openings(self) -> tuple[Mapping[int, list[Erasure]], Mapping[int, list[Erasure]]]:
        """The erases by the bits of their first two words, and those of one word by the bits of that."""
        pairs: dict[int, list[Erasure]] = {}
        alone: dict[int, list[Erasure]] = {}
        for each in self.erasures:
            (pairs if each.tokens > 1 else alone).setdefault(each.opens, []).append(each)
        return pairs, alone

    @cached_property
    def _bits(self) -> dict[tuple[str, ...], int]:
        return {}

    def _bits_of(self, first: tuple[str, ...]) -> int:
        bits = self._bits.get(first)
        if bits is None:
            if len(self._bits) >= _OPENINGS_KEPT:
                self._bits.clear()
            bits = self._bits[first] = _opens(self.erasures[0].salt, first)
        return bits

    def _has_one(self, text: str, refs: Refs) -> bool:
        """Most texts have none, and are read once here however many erases there are."""
        if not any(
            each.reaches(refs) and (not each.hints or any(hint in text for hint in (*each.hints, each.opening)))
            for each in self.erasures
        ):
            return False
        found = _tokens(text)
        pairs, alone = self._openings
        for first, at in ((alone, 1), (pairs, 2)):
            for start in range(len(found) - at + 1) if first else ():
                for each in first.get(self._bits_of(tuple(found[start : start + at])), ()):
                    if each.reaches(refs) and _taken(found, start, each) is not None:
                        return True
        return False


def _named(value: Mapping[Any, Any], ways: Sequence[str], refs: Refs) -> Refs:
    """What a part of an item or an answer is of: what it names first, or what the part around it is of."""
    if refs and value.get("id") == refs[0]:
        return refs
    for way in ways:
        named = value.get(way)
        if way == "source" and isinstance(named, Mapping):  # the answer that has a source has its words beside it
            named = named.get("id")
        if isinstance(named, str) and _A_REF.fullmatch(named):
            return (named,)
    return refs


def _without(text: str, erasure: Erasure, upto: int) -> tuple[str, int]:
    """`text` with the marker in place of each copy, and where the place `upto` is then. A copy that begins before that is not behind it."""
    spans = _spans(text)
    found = [each.group() for each in spans]
    kept, last, at, moved = [], 0, 0, upto
    while at < len(found):
        taken = _taken(found, at, erasure)
        if taken is None:
            at += 1
            continue
        (size, marker), start = taken, spans[at].start()
        end = spans[at + size - 1].end()
        if start < upto < end:  # as if it had been cut there first
            marker = erasure.marker_of(sum(each.start() < upto for each in spans[at : at + size]))
        kept += [text[last:start], marker]
        if start < upto:
            moved += len(marker) - (min(end, upto) - start)
        last, at = end, at + size
    return "".join([*kept, text[last:]]), moved


def _taken(found: Sequence[str], at: int, erasure: Erasure) -> tuple[int, str] | None:
    """How much of a row of words is a copy of the erased text that begins at `at`, and its marker (module note)."""
    left, begins = len(found) - at, erasure.begins

    def has(row: Row) -> bool:
        return row[0] <= left and _digest(erasure.salt, found[at : at + row[0]]) == row[1]

    if has((erasure.tokens, erasure.digest)):
        return erasure.tokens, erasure.marker
    if begins.stem is not None and has(begins.stem):
        size = min(begins.stem[0] + 1, left)  # the word that it was cut in
        return size, erasure.marker_of(size)
    for head in begins.heads:
        if at == 0 and head[0] == left and has(head):
            return left, erasure.marker_of(left)
    fewest = begins.starts[0][0] + 1 if begins.starts and has(begins.starts[0]) else None
    if erasure.row and found[at] == erasure.row[0]:
        fewest = DISTINCT_WORDS
    for size in range(min(left, erasure.tokens + 2), fewest or left, -1):
        dots = _dots_at_the_end(found, at + size)
        words = size - dots  # the last of them may be half a word
        if not dots or words >= erasure.tokens:
            continue
        like = [row for row in begins.starts if row[0] < words]
        if like and all(has(row) for row in like):
            return size, erasure.marker_of(words)
        if erasure.row and words >= DISTINCT_WORDS and _is_cut_from(found[at : at + words], erasure.row):
            return size, erasure.marker_of(words)
    return None


def _is_cut_from(row: Sequence[str], whole: Sequence[str]) -> bool:
    return list(row[:-1]) == list(whole[: len(row) - 1]) and whole[len(row) - 1].startswith(row[-1])


class Change(NamedTuple):
    """One field that an erase changes: the thing that it is of, as near as the item says, and the name of the field."""

    ref: str
    field: str


def changes_in(before: Any, after: Any, ref: str, name: str = "") -> Iterator[Change]:
    """Where two versions of one item differ. Both have the same shape, for only words are replaced."""
    if isinstance(before, Mapping):
        ref = _named(before, _ITS_OWN, (ref,))[0]
        for key, each in before.items():
            yield from changes_in(each, after[key], ref, key)
    elif isinstance(before, (list, tuple)):
        for one, other in zip(before, after, strict=True):
            yield from changes_in(one, other, ref, name)
    elif before != after:
        yield Change(ref, name)
