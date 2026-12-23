"""Which lessons fit a step, by fixed rules: no model, no file, no database, no clock.

The same lessons and the same step always give the same pick and the same reason, so a pick can be explained on the page
and repeated in a test.

A LESSON FITS A STEP of its own repository when one of its path globs matches a path of the step, or when two of its terms
are in the step's words (one, when it has only one). A run that names no repository gets nothing.

A GLOB IS READ FROM THE REPOSITORY'S ROOT, and all of it has to match. The wire does not fix the dialect (`wire.py`), so
it is fixed here:

- `*`, `?` and `[…]` stay inside one segment, and match a hidden name too; `**` alone in a segment is any number of
  segments, none included. Upper and lower case differ.
- `{a,b}` is each of its alternatives, nested ones too. Past `ALTERNATIVES_MAX` of them the glob matches nothing.
- A segment also matches itself, so a file really named `[id].vue` is found by its own path.

WHAT A STEP IS ABOUT is read from its stored brief, which is a plan's (`plan_doc.brief_text`) or a lead's own text. Paths
are its `Files:` list; without one, whatever in the text has a slash in it. A bare `wire.py` in a sentence does not say
where it is, so only a list may name a file at the root that way. A path that starts at `/` or `~` is never one of the
repository's. Words are the title's and the change part's, or the whole text when it has no such part. The heading of a
plan's brief and the plan's rules are the same for every step, so neither is read.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any, NamedTuple, TypedDict

from tldrack.lessons.wire import LESSON_ASSIGNED_MAX, LESSON_PATH_MAX, LESSON_PATH_RE, Matched, MatchedPath, Scope
from tldrack.plan_doc import NOTES_LEAD

#: How many lessons one step is given.
PICKED_MAX = LESSON_ASSIGNED_MAX
#: Terms that make a match without a path. A lesson with fewer needs all it has.
TERMS_NEEDED = 2
#: What the braces of one glob may multiply to. More is a list, not a scope.
ALTERNATIVES_MAX = 64


class ScopedLesson(TypedDict):
    """What a match reads of a lesson. A stored one may hold more."""

    id: str
    repository: str
    #: When it was made, in seconds since the epoch: the newer of two equals goes first.
    at: int
    scope: Scope


@dataclass(frozen=True)
class StepFacts:
    repository: str | None
    paths: tuple[str, ...]
    #: The title and the change part, folded (`_folded`).
    words: str


class PathMatch(NamedTuple):
    glob: str
    path: str


@dataclass(frozen=True)
class Match:
    """Why a lesson fits: each glob that matched, with the step's path it fits best, and each term, as the lesson writes them."""

    paths: tuple[PathMatch, ...]
    terms: tuple[str, ...]
    #: The most leading segments a glob shares with its path, letter for letter: 2 for `ui/src/*.vue`.
    fixed: int


class Picked(NamedTuple):
    lesson: ScopedLesson
    match: Match


# ── The rules ─────────────────────────────────────────────────────────────────────────────────────────────────────


def step_facts(step: Mapping[str, Any], repository: str | None) -> StepFacts:
    """What a step is about, from its `title` and its `brief`. `repository` is its run's key, which no step row holds."""
    body = _body(step["brief"].replace("\r\n", "\n"))
    change = _CHANGE_RE.search(body)
    return StepFacts(
        repository=repository or None,
        paths=tuple(dict.fromkeys(_listed_paths(body) or _named_paths(body))),
        words=_folded(f"{step['title']}\n{change[1] if change else body}"),
    )


def matches(lesson: ScopedLesson, facts: StepFacts) -> Match | None:
    """What of the lesson's scope is in the step, or None when that is not enough."""
    if facts.repository is None or lesson["repository"] != facts.repository:
        return None
    paths, fixed = [], 0
    for glob in lesson["scope"]["paths"]:
        # `max` keeps the first of equals, so the same path is named every time.
        found = max(_fits(glob, facts.paths), key=lambda fit: fit[0], default=None)
        if found:
            paths.append(PathMatch(glob, found[1]))
            fixed = max(fixed, found[0])
    # Two spellings of one term are one term, named as it is written first.
    different: dict[str, str] = {}
    for term in lesson["scope"]["terms"]:
        different.setdefault(_folded(term), term)
    terms = tuple(term for folded, term in different.items() if _says(facts.words, folded))
    if paths or (terms and len(terms) >= min(TERMS_NEEDED, len(different))):
        return Match(tuple(paths), terms, fixed)
    return None


def pick(lessons: Iterable[ScopedLesson], facts: StepFacts, most: int = PICKED_MAX) -> list[Picked]:
    """The lessons that fit best, at most `most`: a path before terms alone, the longer fixed path, more terms, the newer,
    then the id."""
    fits = [Picked(lesson, match) for lesson in lessons if (match := matches(lesson, facts))]
    return sorted(fits, key=_rank)[:most]


def matched(match: Match) -> Matched:
    """A match as the wire says it: a longer path of the step is cut to its start."""
    paths = [MatchedPath(glob=glob, path=path[:LESSON_PATH_MAX]) for glob, path in match.paths]
    return Matched(paths=paths, terms=list(match.terms))


def breadth(lesson: ScopedLesson, steps: Sequence[StepFacts]) -> float:
    """The share of `steps` the lesson fits, from 0 to 1. A step of another repository, or of none, counts as one it does
    not fit: the caller chooses what to measure it on."""
    return sum(matches(lesson, facts) is not None for facts in steps) / len(steps) if steps else 0.0


def _rank(picked: Picked) -> tuple[bool, int, int, int, str]:
    lesson, match = picked
    return (not match.paths, -match.fixed, -len(match.terms), -lesson["at"], lesson["id"])


# ── Globs and terms ───────────────────────────────────────────────────────────────────────────────────────────────


def _fits(glob: str, paths: Sequence[str]) -> Iterator[tuple[int, str]]:
    """Each path the glob matches, after the number of leading segments they share."""
    for pattern in [alternative.split("/") for alternative in _alternatives(glob)]:
        for path in paths:
            segments = path.split("/")
            if _segments_match(pattern, segments):
                yield _shared(pattern, segments), path


def _segments_match(pattern: Sequence[str], segments: Sequence[str]) -> bool:
    """Every way through the pattern at once, so many `**` cost no more than one."""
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


def _shared(pattern: Sequence[str], segments: Sequence[str]) -> int:
    count = 0
    for ours, theirs in zip(pattern, segments):
        if ours != theirs:
            break
        count += 1
    return count


def _alternatives(text: str) -> list[str]:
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


def _folded(text: str) -> str:
    """One spelling for upper and lower case, for composed letters and for any run of white space."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _says(words: str, term: str) -> bool:
    """`term` in `words` as whole words: `ci` is not in `decide`. Both are folded."""
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", words) is not None


#: An innermost pair.
_BRACES_RE = re.compile(r"\{([^{}]*)\}")


# ── A brief ───────────────────────────────────────────────────────────────────────────────────────────────────────

#: Where the text that is the same for every step starts: the plan's rules, or the line that says where they are, or the
#: line that says how to finish. The rules hold headings of their own, so everything after this is left out.
_RULES_RE = re.compile(
    r"^(?:#+ *Rules for every step\b|The plan's rules for every step:|When the done-when line holds:)",
    re.MULTILINE | re.IGNORECASE,
)
_CHANGE_RE = re.compile(rf"^Change: (.*?)(?=\n\n(?:Test: |Done when: |{re.escape(NOTES_LEAD)})|\Z)", re.MULTILINE | re.DOTALL)
#: `Files:`, alone or with the first of them, plain or as Markdown writes a heading or bold text.
_FILES_RE = re.compile(r"^[ \t#*-]*Files:[ \t*]*", re.MULTILINE)
_ITEM_RE = re.compile(r"[ \t]+(?:[-*+] +)?|[-*+] +")

_NAME = r"(?:[\w.@+\-*?\[\]]|\{[^{}\s]*\})+"
#: The start of a word that no slash, `~`, `$` or `:` leads into: not the middle of an address or of an absolute path.
_START = r"(?<![\w/~$:.@+\-*?\[\]{}\\])"
_NAMED_RE = re.compile(rf"{_START}{_NAME}(?:/{_NAME})+")
#: In a list a file at the root counts too, when it has an ending.
_LISTED_RE = re.compile(rf"{_NAMED_RE.pattern}|{_START}[\w\-]*\.\w[\w.\-]*(?![\w/])")


def _body(brief: str) -> str:
    """A brief without what every step of its plan says too."""
    rules = _RULES_RE.search(brief)
    body = brief[: rules.start()] if rules else brief
    # The heading of a plan's brief names the plan, its file and its phase.
    return body.partition("\n\n")[2] if body.startswith("# Step ") else body


def _listed_paths(body: str) -> list[str]:
    """The paths of the brief's `Files:` list, or none when it has no list."""
    start = _FILES_RE.search(body)
    if not start:
        return []
    first, *lines = body[start.end() :].split("\n")
    found = _LISTED_RE.findall(first)
    begun = bool(first)
    for line in lines:
        item = _ITEM_RE.match(line)
        if item and line.strip():
            begun = True
            # An item that is one word is a path as it stands, whatever its name is made of.
            alone = line[item.end() :].strip().strip("`")
            found += _LISTED_RE.findall(alone) if re.search(r"[\s`]", alone) else [alone]
        elif begun or line.strip():
            break
    return _written_out(found)


def _named_paths(body: str) -> list[str]:
    return _written_out(_NAMED_RE.findall(body))


def _written_out(found: Iterable[str]) -> list[str]:
    """What was found, braces written out, as the wire writes a path: no `./` before it, no slash or full stop after it."""
    paths = (path.removeprefix("./").rstrip("/.,;") for text in found for path in _alternatives(text))
    return [path for path in paths if LESSON_PATH_RE.fullmatch(path)]
