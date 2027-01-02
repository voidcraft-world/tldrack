"""What was erased from the map, known again without its words.

The operator erases a text (`erase.py`), and the map must not take it back: a run is read again at every look, an old tab still has
the words, and other parts of the rack still keep them. So each erase leaves a digest, and whatever is stored or answered later is
compared with it.

WORDS IN A ROW. A text is its words and the marks between them, and blanks do not count: one that was put on one line is the same text. An
accent that is a character of its own is the same as one that is not, and capitals do not count either. A sign that goes on a letter is of its
word in every script, and so is what joins two letters, so no marker begins or ends inside a word. Some capitals stay another text: the dotted
ones of Turkish, and those of Greek that lose their accent. What is found is that whole row, also inside a longer
text, where only the row is replaced. THE MARKS AT ITS ENDS make no other text (`Begins.core`): full stops, quotes, brackets, markup. A copy
with other ones keeps those. Only the very text has the plain marker. That of any other copy says how many words and marks it had, `#3.5`. So
two different texts never get the same marker, and the same text always does, and a comparison of two texts comes out as it did before, in
every view of the past. There is one exception: two copies that differ from each other only in capitals, and neither is the very text.

NO OTHER WORD GOES. Where a field has no room for the full markers of an erase, `␡` stands in place of each copy. That is never longer than what
it is put for. A marker of either form is one mark here (`_TOKEN`), which no later erase finds a word in.

A LINE THAT WAS CUT is another row of words, and it still tells how the text begins. Two things keep that from being told:
- THE ORDER. First the line as the map shows it, then this, then any shorter cut. What is cut before it gets here knows the whole that it was cut
  from (`Cut`), so a text that goes on behind the cut is found too.
- HOW A LONG TEXT BEGINS (`Begins`) is known by digests of its own: its first 6 words and marks, its first 12, 24 and so on. What
  starts like that and ends in an ellipsis is a cut copy, whoever cut it and where. It goes to the first ellipsis that fits, so that no word
  after it goes, and never over a marker that the text cannot have had. While the text is erased its words say where the copy ends. The steps are wide on purpose: with one for each word
  a text could be guessed a word at a time. So a line that goes another way between two of them is taken for a copy too. The preview shows it as
  the other thing that it is, to be left out. Its first line and its first sentence are known when they stand alone, as a title does that was
  made of a detail. One with fewer than 6 words, such as "All tests pass.", is only looked for while the text is erased: later it would be
  found in what has nothing to do with this (`kept`). And a text that was cut itself is known inside the longer one. A copy has a
  marker of its own, `#3.17`: how many words and marks it had. While a text is erased its words are still there (`row`), so a copy of 3 words is found in the map then. In
  another store or later it takes the 6, and the preview says that such a copy can be there.

THE DIGEST has a salt of its own project, so that it is nobody's but this map's. WHOEVER HAS THE FILE CAN TEST A GUESS with it, and
cannot read the words. Nothing that knows a text again could do better without a secret that is kept elsewhere. `opens` is 12 bits of
a digest of the first two words. Without it a long answer would be digested once for each length that an erased text has.

EVERYWHERE, OR ONLY THERE. What is erased everywhere is looked for in all that the project says from then on. That is so when the operator
left out nothing that holds the whole text, and it is no short one, such as "Not now". What was left out and only begins like it
changes nothing but this: the beginnings that it has are not kept. Otherwise the text is only looked for in the
things that it was erased from, and in what is read live from the same sources (`refs`): one erase would take "Not now" out of every answer that is
still to come. What the operator left out (`spared`) keeps its words, whatever it has in common with the others.

THE ORDER of the erases is kept: a later one may have been of a text that had the marker of an earlier one in it.
"""

from __future__ import annotations

import hashlib
import re
import sys
import time
import unicodedata
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache, cached_property
from string import ascii_lowercase, ascii_uppercase
from typing import Any, NamedTuple, TypeVar, cast

#: A text with fewer words and fewer characters than these is a short one (module note).
DISTINCT_WORDS = 3
DISTINCT_CHARACTERS = 12
#: The words and marks of the shortest beginning that is known, and each next one is twice as long (module note). With fewer, a guess at
#: how a long text begins would be a short list to try.
FIRST_BEGINS = 6
#: The words of the shortest first line or first sentence that is kept (module note).
KEPT_HEAD_WORDS = 6
#: What stands for a copy where the full marker has no room.
MAP_ERASED_SHORT = "␡"
#: The fields of a stored item that have words of somebody, whatever it is an item of. Any other is an id, a path, a time or a state.
TEXT_FIELDS = frozenset(
    (
        *("title", "reason", "answer", "detail", "test", "owner", "revisit", "outcome", "limits", "conditions"),
        *("how", "decision", "changes", "unless", "intent", "question", "check", "stop", "text", "name"),
    )
)
#: The fields that have none at any depth: who said it, where it is, what proves it.
_NO_WORDS = frozenset(("actor", "author", "maker", "locator", "proof", "coverage", "paths", "globs", "project", "label"))
#: The most that a field takes, as the wire has them. A text stays under the one that it was under.
_LIMITS = (200, 2000, 8000)
#: The same as `MAP_ERASED_RE` of the schema. Anybody can write one: with more digits, or those of another script, it is none of ours.
_MARKER = re.compile(rf"(?a:\[erased \d{{4}}-\d\d-\d\d \d\d:\d\d UTC #\d{{1,9}}(?:\.\d{{1,9}})?\])|{MAP_ERASED_SHORT}")
#: What is not printed and is inside of a word: a hyphen for the end of a line, and what joins two letters or keeps them apart.
_JOINERS = "\u00ad\u200c\u200d\u2060"
#: Where the signs of rare scripts are, which make the pattern slow (`_token`).
_RARE = re.compile("[\U00010000-\U0001efff\U000e0100-\U000e01ef]")
#: The same in an erase that has no `core`, which was made before there was one. Its digests are of these.
_TOKEN_BEFORE = re.compile(r"\w+|[^\w\s]")


@cache
def _token(upto: int) -> re.Pattern[str]:
    """A marker, a word with its signs, or a mark with its own. A sign belongs to the character before it: an accent, or a vowel of many scripts.
    A `_` at the end of a word is markup. `upto`: the end of the signs that it knows."""
    signs = "".join(char for char in map(chr, range(0x300, upto)) if unicodedata.category(char)[0] == "M")
    word = rf"[^\W_][{signs}]*(?:[\w{signs}{_JOINERS}]*[^\W_][{signs}]*)?"
    return re.compile(rf"{_MARKER.pattern}|{word}|(?:_|[^\w\s{signs}])[{signs}]*|[{signs}]+")


_SENTENCE = re.compile(r"[.?!…][^\w\s]*\s")
#: Marks that can stand between the last word of a cut copy and its ellipsis, or around that.
_MARKS_AT_A_CUT = 4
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
    """A text without the marks at its ends, and how a long one begins (module note). `core`: how many marks are before it, and then the row.
    None: the erase is from before there was one. `starts`: of its first words, the shortest first. `heads`: of its first line and its first
    sentence. `stem`: of all but the last word of a text that was cut itself."""

    starts: Sequence[Row] = ()
    heads: Sequence[Row] = ()
    stem: Row | None = None
    core: tuple[int, int, str] | None = None

    def without(self, had: Collection[Row]) -> Begins:
        starts, heads = (tuple(row for row in rows if row not in had) for rows in (self.starts, self.heads))
        return replace(self, starts=starts, heads=heads, stem=None if self.stem in had else self.stem)


@dataclass(frozen=True)
class Erasure:
    """One erase. `tokens`: how many words and marks the text had. Its words (`row`, with no marks at the ends), those of them that find each form
    of it (`hints`), and what of `begins` is for later (`kept`) are there only while it is being erased."""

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
    kept: Begins | None = None

    @cached_property
    def when(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.gmtime(self.at)) + " UTC"

    @cached_property
    def marker(self) -> str:
        return self.marker_of()

    def marker_of(self, tokens: int | None = None) -> str:
        """The one of a copy that was cut to so many."""
        return f"[erased {self.when} #{self.number}{'' if tokens is None else f'.{tokens}'}]"

    def reaches(self, refs: Refs) -> bool:
        """Whether it is looked for in what is said of `refs`: the thing itself first, then what that was read from."""
        if refs and refs[0] in self.spared:
            return False
        return self.everywhere or (bool(refs) and not self.refs.isdisjoint(refs))

    def of(self, taken: Iterable[str], spared: Iterable[str], said: Iterable[str]) -> Erasure:
        """This erase once it is known what it takes and what it leaves (module note). `said`: the texts of what it leaves."""
        left, had = frozenset(spared), [forms_in(text, self) for text in said]
        everywhere = self.everywhere and not any(whole for whole, _rows in had)
        kept = self.begins if self.kept is None else self.kept
        if everywhere:
            kept = kept.without({row for _whole, rows in had for row in rows})
        return replace(self, everywhere=everywhere, refs=frozenset(taken) - left, spared=left, kept=kept)

    def later(self) -> Erasure:
        """What is known of it once it is done, as the store reads it (`cover_in`)."""
        done = replace(self, begins=self.begins if self.kept is None else self.kept, hints=frozenset(), row=(), kept=None)
        return replace(done, refs=frozenset(), spared=frozenset()) if self.everywhere else done


def erasure_of(text: str, *, number: int, at: int, salt: str) -> Erasure:
    """The erase of a text. `everywhere`: it is no short one."""
    spans, said = _read(text)
    found = _folded(said)
    first, last = _core(found)
    core = found[first:last]
    bare = text[spans[first].start() : spans[last - 1].end()] if core else ""
    begins, rows = _begins(bare, core, salt, dots=_has_dots(found[last:]))
    brief = [(len(row), _digest(salt, row)) for row in rows if _words_in(row) < KEPT_HEAD_WORDS]
    hints = frozenset(sought(row)[0] for row in (core, *rows) if row)
    begins = replace(begins, core=(first, len(core), _digest(salt, core)))
    return Erasure(
        *(number, at, salt, _digest(salt, said), len(said), _opens(salt, core[:2]), _is_distinct(bare, core)),
        begins=begins,
        hints=hints,
        row=core,
        kept=replace(begins, heads=tuple(head for head in begins.heads if head not in brief)),
    )


def _is_word(token: str) -> bool:
    return token[0].isalnum()


def _words_in(row: Sequence[str]) -> int:
    return sum(map(_is_word, row))


def _is_distinct(text: str, found: Sequence[str]) -> bool:
    return _words_in(found) >= DISTINCT_WORDS or len(text.strip()) >= DISTINCT_CHARACTERS


def _core(found: Sequence[str]) -> tuple[int, int]:
    """Where a text begins and ends without the marks at its ends, or all of one that has only marks. A marker stands for words."""
    held = [at for at, token in enumerate(found) if _is_word(token) or _MARKER.fullmatch(token)]
    return (held[0], held[-1] + 1) if held else (0, len(found))


def _begins(text: str, core: list[str], salt: str, *, dots: bool) -> tuple[Begins, list[list[str]]]:
    """How a text with no marks at its ends begins, and the rows of words that this is known by. `dots`: it was cut itself."""
    sizes = [size for power in range(len(core).bit_length()) if (size := FIRST_BEGINS << power) < len(core)]
    sizes = [size for size in sizes if _words_in(core[:size]) >= DISTINCT_WORDS]  # a rule or a table begins with marks alone
    line = text.splitlines()[0] if text else ""
    heads: dict[tuple[str, ...], None] = {}
    for head in (line, _SENTENCE.split(line, maxsplit=1)[0]):
        row = core_of(head)
        if 1 < len(row) < len(core) and _is_distinct(" ".join(row), row):
            heads[tuple(row)] = None
    stem = core[:-1] if dots and len(core) > 2 and _is_distinct(" ".join(core[:-1]), core[:-1]) else None
    rows = [core[: sizes[0]]] if sizes else []
    begins = Begins(
        tuple((size, _digest(salt, core[:size])) for size in sizes),
        tuple((len(row), _digest(salt, row)) for row in heads),
        (len(stem), _digest(salt, stem)) if stem else None,
    )
    return begins, [*rows, *map(list, heads), *([stem] if stem else [])]


def _tokens(text: str) -> list[str]:
    return _folded(_read(text)[1])


def core_of(text: str) -> list[str]:
    """What every copy of a text has, whatever its capitals and the marks at its ends are: two texts with the same are one."""
    found = _tokens(text)
    return found[slice(*_core(found))]


def _folded(found: Iterable[str]) -> list[str]:
    """Words as they are compared, without their case. A marker is none."""
    return [_fold(each) if _is_word(each) else each for each in found]


def _fold(word: str) -> str:
    if word.isascii():
        return word.lower()
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", word).casefold())


def _read(text: str, *, before: bool = False) -> tuple[list[re.Match[str]], list[str]]:
    """The words and marks of a text, where each is and which, with the case that they have. What is not printed is a blank, as it is in a line
    of `near.py`. `before`: for an erase with no `core`."""
    pattern = _TOKEN_BEFORE if before else _token(0x301 if text.isascii() else 0xE01F0 if _RARE.search(text) else 0x10000)
    spans = [each for each in pattern.finditer(text) if each.group()[0].isprintable()]  # a word may have a joiner in it
    found = [each.group() for each in spans]
    return spans, found if before or text.isascii() else [unicodedata.normalize("NFC", each) for each in found]


#: As the `lower` of SQLite does it, which knows no other capitals.
_LOWER = str.maketrans(ascii_uppercase, ascii_lowercase)


@cache
def _other_ways() -> Mapping[str, Sequence[str]]:
    """What each character, or a few in a row, is the same as beside an ASCII capital."""
    ways: dict[str, list[str]] = {}
    for char in map(chr, range(sys.maxunicode + 1)):
        if not char.isascii() and _fold(char) != char:
            ways.setdefault(_fold(char), []).append(char)
    return ways


def _bare(text: str) -> str:
    """The characters of a folded text that no accent is, apart. Their order is the same in each way to write it."""
    return "".join(char for char in unicodedata.normalize("NFD", text) if not unicodedata.combining(char))


@cache
def _several() -> Collection[str]:
    """What one character comes to when that is more than one, such as the `ss` of a sharp s, and each of them may have accents."""
    return {bare for way in _other_ways() if len(bare := _bare(way)) > 1}


@cache
def _firsts() -> Mapping[str, str]:
    """The characters that a word can begin with, by what they come to."""
    firsts: dict[str, str] = {}
    for char in map(chr, range(sys.maxunicode + 1)):
        if char.isalnum():
            bare = _bare(_fold(char))
            firsts[bare] = firsts.get(bare, "") + char
    return firsts


def _begins_with(word: str) -> str:
    """A GLOB of each character that a word can begin with."""
    bare = _bare(word) if _is_word(word) else ""
    firsts = "".join(_firsts().get(bare[:size], "") for size in range(1, len(bare) + 1))
    return f"[{firsts}]*" if firsts else ""


def sought(row: Sequence[str]) -> tuple[str, str]:
    """What finds the texts that can have these words: the longest part of one that each copy has in the same characters, but for ASCII capitals, and a
    GLOB of the longest part in any case, or else of how each of them begins. They may leave no copy out. So each is empty, or matches all, where
    that cannot be told."""
    parts = [""]
    shapes: list[list[str]] = [[]]
    for token in row:
        part = ""
        shape: list[str] = []
        bare = [(char, at) for at, each in enumerate(token) for char in _bare(each)]
        letters = "".join(char for char, _at in bare)
        apart: set[int] = set()
        for way in _several():
            for start in (start for start in range(len(letters)) if letters.startswith(way, start)):
                apart.update(at for _char, at in bare[start : start + len(way)])
        for at, char in enumerate(token):
            loose = unicodedata.normalize("NFD", char) != char or "\u1100" <= char < "\u1200"  # it is composed, or composes
            ways = _other_ways().get(char, [])  # an accent is one of them for the iota of Greek
            marked = any(map(unicodedata.combining, (*token[at : at + 2], *ways)))
            steady = not (at in apart or loose or marked)
            part = part + char if steady and not ways else ""
            shape = (
                [*shape, f"[{char}{char.upper() if char.isascii() else ''}{''.join(ways)}]"] if steady and char.isalnum() else []
            )
            parts.append(part)
            shapes.append(shape)
    most = max(shapes, key=len)
    longest = "".join(most)
    return max(parts, key=len).translate(_LOWER), f"*{longest}*" if longest else "*" + "".join(map(_begins_with, row))


def _dots_at_the_end(row: Sequence[str], end: int | None = None) -> int:
    """How many marks the ellipsis has that a row ends in, or that there is before `end` of it."""
    end = len(row) if end is None else end
    if end and row[end - 1] == "…":
        return 1
    return 3 if end > 2 and row[end - 1] == row[end - 2] == row[end - 3] == "." else 0


def _has_dots(row: Sequence[str]) -> bool:
    return any(_dots_at_the_end(row, end) for end in range(1, len(row) + 1))


def is_erased(text: str) -> bool:
    """Whether nothing is left of a text but a marker, and marks."""
    found = _tokens(text)
    return any(map(_MARKER.fullmatch, found)) and not any(map(_is_word, found))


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
        return made

    def _covered(self, text: str, refs: Refs) -> str:
        for each in self.erasures if self._has_one(text, refs) else ():
            if each.reaches(refs):
                text = _fitted(text, each, len(text))[0]
        return text

    def _cut_again(self, text: Cut, made: str, refs: Refs) -> str:
        """`made` of the shown text, or what the whole comes to when an erased text goes on behind the cut. Nothing behind it is told."""
        dots = "…" if text.endswith("…") and not text.whole.startswith(text) else ""
        whole, upto = text.whole, len(text) - len(dots)
        if not self._has_one(whole, refs):
            return made
        for each in self.erasures:
            if each.reaches(refs):
                whole, upto = _fitted(whole, each, upto, len(dots))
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
    def _openings(self) -> Mapping[tuple[bool, int], Mapping[int, list[Erasure]]]:
        """The erases by the bits of their first two words, and those of one word by the bits of that: first whether it is from before there was
        a `core`, and how many words."""
        openings: dict[tuple[bool, int], dict[int, list[Erasure]]] = {}
        for each in self.erasures:
            core = each.begins.core
            size = min(2, each.tokens if core is None else core[1])
            openings.setdefault((core is None, size), {}).setdefault(each.opens, []).append(each)
        return openings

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
        if not any(each.reaches(refs) for each in self.erasures):
            return False
        read = {before: _read(text, before=True)[1] if before else _tokens(text) for before, _at in self._openings}
        for (before, at), first in self._openings.items():
            found = read[before]
            for start in range(len(found) - at + 1):
                for each in first.get(self._bits_of(tuple(found[start : start + at])), ()):
                    if each.reaches(refs) and _taken(found, start, each, found) is not None:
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


def _fitted(text: str, erasure: Erasure, upto: int, more: int = 0) -> tuple[str, int]:
    """`_without`, in the form of the marker that the field has room for (module note). `more`: what is put behind `upto` again."""
    made, end = _without(text, erasure, upto)
    most = next((limit for limit in _LIMITS if upto + more <= limit), upto + more)
    return (made, end) if end + more <= most else _without(text, erasure, upto, short=True)


def _without(text: str, erasure: Erasure, upto: int, *, short: bool = False) -> tuple[str, int]:
    """`text` with the marker in place of each copy, and where the place `upto` is then. A copy that begins before that is not behind it."""
    before = erasure.begins.core is None
    spans, said = _read(text, before=before)
    found = said if before else _folded(said)
    kept, last, at, moved, since = [], 0, 0, upto, 0
    while at < len(found):
        copy = _taken(found, at, erasure, said, since)
        if copy is None:
            at += 1
            continue
        start, end, tokens = spans[copy.first].start(), spans[copy.past - 1].end(), copy.tokens
        if start < upto < end:  # as if it had been cut there first
            tokens = sum(each.start() < upto for each in spans[copy.first : copy.past])
        marker = MAP_ERASED_SHORT if short else erasure.marker_of(tokens)
        kept += [text[last:start], marker]
        if start < upto:
            moved += len(marker) - (min(end, upto) - start)
        last, at, since = end, copy.past, copy.past
    return "".join([*kept, text[last:]]), moved


class _Copy(NamedTuple):
    """Where a copy is in a row of words, and how many it says in its marker that it had. None: it is the very text."""

    first: int
    past: int
    tokens: int | None


def _has(found: Sequence[str], at: int, row: Row, salt: str) -> bool:
    return 0 <= at <= len(found) - row[0] and _digest(salt, found[at : at + row[0]]) == row[1]


def _taken(found: Sequence[str], at: int, erasure: Erasure, said: Sequence[str], since: int = 0) -> _Copy | None:
    """The copy of the erased text that begins with the word at `at` of a row of words (module note). `said`: the same with their case. `since`:
    where the last one ended."""
    left, begins, old = len(found) - at, erasure.begins, erasure.begins.core is None
    before, size, digest = begins.core or (0, erasure.tokens, erasure.digest)

    def has(row: Row, start: int = at) -> bool:
        return start >= since and _has(found, start, row, erasure.salt)

    if has((size, digest)):
        first = at - before
        if first >= since and _has(said, first, (erasure.tokens, erasure.digest), erasure.salt):
            return _Copy(first, first + erasure.tokens, None)
        return _Copy(at, at + size, size)
    if begins.stem is not None and has(begins.stem):
        size = begins.stem[0]
        if (
            size < left
            and (old or _is_word(found[at + size]))
            and (not erasure.row or found[at + size].startswith(erasure.row[-1]))
        ):
            size += 1  # the word that it was cut in
        return _Copy(at, at + size, size)
    for head in begins.heads:
        if _is_alone(found, at, head, old=old) and has(head):
            return _Copy(at, at + head[0], head[0])
    fewest = begins.starts[0][0] + old if begins.starts and has(begins.starts[0]) else 0  # 0: it begins in another way
    if erasure.row and found[at] == erasure.row[0]:
        fewest = DISTINCT_WORDS
    cuts = [(words, past) for words, past in _cuts(found, at, size - old, erasure) if past - at > fewest] if fewest else []
    its_own = [cut for cut in cuts if erasure.row and _is_cut_from(found[at : at + cut[0]], erasure.row)]
    for words, past in (
        *its_own[-1:],
        *cuts,
    ):  # with digests alone, or when it goes another way, the first that fits: no other word goes
        if (words, past) in its_own or _begun(found, at, words, erasure):
            return _Copy(at, past, words)
    return None


def _cuts(found: Sequence[str], at: int, most: int, erasure: Erasure) -> Iterator[tuple[int, int]]:
    """Each ellipsis that a copy of `most` words can end in, the first one first: how many words are before it, the last of them maybe half a one, and where
    it ends. That can be the last word of the text. An erase from before looks for one word less, as it did."""
    for past in range(at + 2, min(len(found), at + most + 1 + _MARKS_AT_A_CUT + 3) + 1):
        if _never_had(found[past - 1], erasure):
            return
        dots = _dots_at_the_end(found, past)
        if dots and past - dots > at and _core(found[at : past - dots])[1] <= most:
            yield past - dots - at, past


def _never_had(token: str, erasure: Erasure) -> bool:
    """Whether a word is a marker that the erased text cannot have had: of this erase or a later one. A short one does not say whose it is."""
    if token in erasure.row or not _MARKER.fullmatch(token):
        return False
    number = re.search(r"#(\d+)", token)
    return number is None or int(number[1]) >= erasure.number


def _begun(found: Sequence[str], at: int, words: int, erasure: Erasure) -> list[Row]:
    """The known beginnings that a cut copy of so many words has, when it has all that are shorter. An erase from before knows none as long."""
    old = erasure.begins.core is None
    like = [
        row
        for row in erasure.begins.starts
        if row[0] < words or (row[0] == words and not old and _has(found, at, row, erasure.salt))
    ]
    return like if all(_has(found, at, row, erasure.salt) for row in like) else []


def _is_alone(found: Sequence[str], at: int, head: Row, *, old: bool) -> bool:
    """Whether a first line or sentence would be all that a text has, but for the marks at its ends."""
    return (at, at + head[0]) == ((0, len(found)) if old else _core(found))


def forms_in(text: str, erasure: Erasure) -> tuple[bool, set[Row]]:
    """Whether a text has the whole of one that is being erased, and each of its beginnings that it would be taken for a copy by."""
    found, begins, whole = _tokens(text), erasure.begins, False
    _before, size, digest = begins.core or (0, erasure.tokens, erasure.digest)
    had: set[Row] = set()
    for at in (at for at, token in enumerate(found) if token == erasure.row[0]):
        whole = whole or _has(found, at, (size, digest), erasure.salt)
        alone = [head for head in begins.heads if _is_alone(found, at, head, old=False)]
        stem = [begins.stem] if begins.stem is not None else []
        had.update(row for row in (*alone, *stem) if _has(found, at, row, erasure.salt))
        for words, _past in _cuts(found, at, size, erasure):
            had.update(_begun(found, at, words, erasure))
    return whole, had


def _is_cut_from(row: Sequence[str], whole: Sequence[str]) -> bool:
    """Whether a row, without the marks at its end, is the first words of `whole`, the last of them maybe half a one or without its accent."""
    *first, last = row[: _core(row)[1]]
    after, last = (unicodedata.normalize("NFD", each) for each in (whole[len(first)], last))
    return len(first) >= DISTINCT_WORDS - 1 and first == list(whole[: len(first)]) and after.startswith(last)


class Change(NamedTuple):
    """One field that an erase changes: the thing that it is of, as near as the item says, the name of the field, and its text before."""

    ref: str
    field: str
    text: str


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
        yield Change(ref, name, before)
