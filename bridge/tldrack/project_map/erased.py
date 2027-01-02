"""What was erased from the map, known again without its words.

The operator erases a text (`erase.py`), and the map must not take it back: a run is read again at every look, an old tab still has
the words, and other parts of the rack still keep them. So each erase leaves a digest, and whatever is stored or answered later is
compared with it.

WORDS IN A ROW. A text is its words and its marks, and blanks do not count: one that was put on one line is the same text. Capitals
count. What is found is that whole row, also inside a longer text, where only the row is replaced. Two different texts never get the same
marker, and the same text always does. So a comparison of two texts comes out as it did before, in every view of the past.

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


@dataclass(frozen=True)
class Erasure:
    """One erase. `tokens`: how many words and marks the text had. `hint`, a word of it, is there only while it is being erased."""

    number: int
    at: int
    salt: str
    digest: str
    tokens: int
    opens: int
    everywhere: bool
    refs: frozenset[str] = frozenset()
    spared: frozenset[str] = frozenset()
    hint: str | None = field(default=None, repr=False)

    @cached_property
    def when(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.gmtime(self.at)) + " UTC"

    @cached_property
    def marker(self) -> str:
        return f"[erased {self.when} #{self.number}]"

    def reaches(self, refs: Refs) -> bool:
        """Whether it is looked for in what is said of `refs`: the thing itself first, then what that was read from."""
        return self.everywhere or (bool(refs) and refs[0] not in self.spared and not self.refs.isdisjoint(refs))

    def of(self, taken: Iterable[str], spared: Iterable[str]) -> Erasure:
        """This erase once it is known what it takes and what it leaves (module note)."""
        left = frozenset(spared)
        return replace(self, everywhere=self.everywhere and not left, refs=frozenset(taken) - left, spared=left)


def erasure_of(text: str, *, number: int, at: int, salt: str) -> Erasure:
    """The erase of a text. `everywhere`: it is no short one."""
    found = _TOKEN.findall(text)
    words = [each for each in found if each[0].isalnum() or each[0] == "_"]
    distinct = len(words) >= DISTINCT_WORDS or len(text.strip()) >= DISTINCT_CHARACTERS
    hint = max(found, key=len, default="")
    return Erasure(number, at, salt, _digest(salt, found), len(found), _opens(salt, found[:2]), distinct, hint=hint)


def is_erased(text: str) -> bool:
    """Whether nothing is left of a text but one marker."""
    return re.fullmatch(r"\[erased \d{4}-\d\d-\d\d \d\d:\d\d UTC #\d+\]", text.strip()) is not None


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
        if self._has_one(text, refs):
            for each in self.erasures:
                if each.reaches(refs):
                    text = _without(text, each)
        return text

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
        if not any(each.reaches(refs) and (each.hint is None or each.hint in text) for each in self.erasures):
            return False
        found = _TOKEN.findall(text)
        pairs, alone = self._openings
        for first, at in ((alone, 1), (pairs, 2)):
            for start in range(len(found) - at + 1) if first else ():
                for each in first.get(self._bits_of(tuple(found[start : start + at])), ()):
                    row = found[start : start + each.tokens]
                    if len(row) == each.tokens and each.reaches(refs) and _digest(each.salt, row) == each.digest:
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


def _without(text: str, erasure: Erasure) -> str:
    found = list(_TOKEN.finditer(text))
    size, kept, upto, at = erasure.tokens, [], 0, 0
    while at + size <= len(found):
        row = found[at : at + size]
        if _digest(erasure.salt, [each.group() for each in row]) != erasure.digest:
            at += 1
            continue
        kept += [text[upto : row[0].start()], erasure.marker]
        upto, at = row[-1].end(), at + size
    if not kept:
        return text
    made = "".join([*kept, text[upto:]])
    most = next((limit for limit in _LIMITS if len(text) <= limit), len(text))
    return made if len(made) <= most else made[: most - 1] + "…"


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
