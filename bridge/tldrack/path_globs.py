"""Path globs, by one fixed dialect: no file is opened and no directory is listed, a path is only a name.

A GLOB IS READ FROM THE REPOSITORY'S ROOT, and all of it has to match:

- `*`, `?` and `[…]` stay inside one segment, and match a hidden name too; `**` alone in a segment is any number of
  segments, none included. Upper and lower case differ.
- `{a,b}` is each of its alternatives, nested ones too. Past `ALTERNATIVES_MAX` of them it has none, so it matches nothing.
- A segment also matches itself, so a file really named `[id].vue` is found by its own path.

WHAT IT COSTS IS BOUNDED. A path is read once from left to right with every way through the pattern at once, so many `**` cost no more
than one. `segments_match` asks one pattern. `GlobSet` asks many at once, and a path then costs what those that begin like it cost.

Who uses it: a lesson's scope (`lessons/match.py`) and the features of a project (`project_map/features.py`). The same alternatives in
the browser: `schemas/src/map-features.ts` `map_glob_patterns`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from fnmatch import fnmatchcase, translate

#: What the braces of one glob may multiply to. More is a list, not a scope.
ALTERNATIVES_MAX = 64

#: An innermost pair.
_BRACES_RE = re.compile(r"\{([^{}]*)\}")
_WILD_RE = re.compile(r"[*?\[]")


def alternatives(text: str) -> list[str]:
    """`text` with its braces written out, or nothing when that is more than `ALTERNATIVES_MAX`. Braces with no comma are
    part of a name."""
    done: dict[str, None] = {}
    left = [text]
    while left:
        one = left.pop(0)
        inner = next((found for found in _BRACES_RE.finditer(one) if "," in found[1]), None)
        if inner is None:
            done[one] = None
        else:
            left += [one[: inner.start()] + choice + one[inner.end() :] for choice in inner[1].split(",")]
        if len(done) + len(left) > ALTERNATIVES_MAX:
            return []
    return list(done)


def segments_match(pattern: Sequence[str], segments: Sequence[str]) -> bool:
    """Whether one pattern, with no braces left, is all of a path. Both are cut at each slash."""
    at = _past_any(pattern, {0})
    for segment in segments:
        after = set()
        for place in at:
            if place == len(pattern):
                continue
            if pattern[place] == "**":
                after.add(place)
            elif pattern[place] == segment or fnmatchcase(segment, pattern[place]):
                after.add(place + 1)
        at = _past_any(pattern, after)
    return len(pattern) in at


def _past_any(pattern: Sequence[str], places: set[int]) -> set[int]:
    """`places`, and each one after a `**` that stands for no segment."""
    out = set()
    for start in places:
        place = start
        out.add(place)
        while place < len(pattern) and pattern[place] == "**":
            place += 1
            out.add(place)
    return out


class _Place:
    """Where the patterns that begin alike have got to."""

    def __init__(self, *, stays: bool = False) -> None:
        #: After a `**`: any segment leaves it where it is.
        self.stays = stays
        self.names: dict[str, _Place] = {}
        self.shapes: dict[str, tuple[re.Pattern[str], _Place]] = {}
        self.any: _Place | None = None
        self.owners: set[int] = set()
        self._shaped: dict[str, list[_Place]] = {}

    def add(self, segment: str) -> _Place:
        if segment == "**":
            self.any = self.any or _Place(stays=True)
            return self.any
        if not _WILD_RE.search(segment):
            return self.names.setdefault(segment, _Place())
        if segment not in self.shapes:
            self.shapes[segment] = (re.compile(translate(segment)), _Place())
        return self.shapes[segment][1]

    def after(self, segment: str) -> list[_Place]:
        found = [self] if self.stays else []
        if segment in self.names:
            found.append(self.names[segment])
        if self.shapes:
            if segment not in self._shaped:  # directories come back in path after path
                self._shaped[segment] = [
                    place for text, (shape, place) in self.shapes.items() if text == segment or shape.match(segment)
                ]
            found += self._shaped[segment]
        return found


class GlobSet:
    """Many globs, each with the number of its owner, asked about one path after another."""

    def __init__(self) -> None:
        self._root = _Place()

    def add(self, glob: str, owner: int) -> None:
        for pattern in alternatives(glob):
            place = self._root
            for segment in pattern.split("/"):
                place = place.add(segment)
            place.owners.add(owner)

    def owners(self, path: str) -> set[int]:
        """Whose globs match all of `path`."""
        at = _with_any([self._root])
        for segment in path.split("/"):
            at = _with_any([after for place in at for after in place.after(segment)])
        return {owner for place in at for owner in place.owners}


def _with_any(places: list[_Place]) -> list[_Place]:
    """`places` once each, and those after a `**` that stands for no segment."""
    out = dict.fromkeys(places)
    left = list(out)
    while left:
        place = left.pop().any
        if place is not None and place not in out:
            out[place] = None
            left.append(place)
    return list(out)
