"""Is this bug known already? Compares the words of a new report with those of the findings the rack holds.

A PURE FUNCTION. No model, no dependency, no clock and no store: `closest` takes the text that is about to be filed and the
texts already held, and says which are alike and how much. The store reads the texts (`findings.py` `FindingStore.match`).

WHAT IT COMPARES. A report is a set of terms of three kinds. A WORD is a plain one, cut to its stem ("drops", "dropped"),
without the words that a report of any bug may have. A NAME is code: a function, a test, a flag, a class. A PLACE is a file,
known by its last part, because one agent writes the whole path and the next only the file. The parts of a NAME or a PLACE
are words too: "csv_writer.py" is also about "csv". Two reports are as alike as the share of their terms that both have (the
cosine of their weights).

A RARE TERM COUNTS MORE. A term's weight falls with the number of problems that use it, so "board" says little in a rack
about boards. A problem with many findings counts once, or its own repeats would make its words common. PRIOR problems are
assumed before the first is held: in a new store every shared term would be a common one otherwise.

STRONG IS CUT FOR PRECISION. A strong match stops a report, and a wrong one costs a bug that nobody files again; a missed one
costs the operator one press to group. So a strong match needs more than a high score:
- WORDS OF ITS OWN. Two bugs in one file share the file, its functions and their parts, so what is alike in no more than
  those is never strong. A test's name is the exception: it says what should hold, so its parts count.
- MORE THAN A FEW. Two short reports share two words by chance.
- NO CONTRADICTION. Reports that each name a test, and not one in common, are about two tests.
Only the same words, all of them, are strong without these. The cuts were chosen on one set of invented reports and checked
on another (`tests/finding_match_reports.py`; `tests/test_finding_match.py` measures both).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache

#: How alike two reports are, 0 to 1, from which a match is strong, and from which it is worth a look.
STRONG = 0.40
WEAK = 0.22
#: Fewer terms in common than this is no match at all: any two reports may share a word.
SHARED = 2
#: What a strong match also needs of the plain words alone: this score, and this many in common.
STRONG_WORDS = 0.30
STRONG_SHARED = 3
#: Problems assumed to be held before the first one is, none of them using the term.
PRIOR = 20
#: What a PLACE weighs beside a WORD as rare: which file it is says less than what is wrong there.
PLACE_WEIGHT = 0.5
#: How many characters of a text are read. What is wrong is said first; a log pasted after it is noise.
TEXT_MAX = 1500
#: Texts whose terms are kept, so that a store is read into terms once: more than findings.py FINDING_STORE_MAX, because a
#: cache that is too small for one pass over the store holds nothing for the next.
_KEPT = 12_000

#: A run of what a path, a flag or a name is written in, and whether it is called. Each pattern reads a text once: a pasted
#: blob is as cheap as prose.
_CHUNK = re.compile(r"([\w./@~:-]+)(\(?)")
_ENDING = re.compile(r"[a-z][a-z0-9]{0,4}")
_CODE = re.compile(r"--[a-z][\w-]+|\w+")
_PART = re.compile(r"[A-Z]+(?![^\W\dA-Z_])|[A-Z]?[^\W\dA-Z_]+|\d+")
_CAMEL = re.compile(r"[a-z0-9][A-Z]")

#: Words that a report of any bug may have. "not", "never" and "no" are among them: a report says what does not work.
_COMMON_WORDS = """
    a an the this that these those it its he she they them their there here and or but nor so if then than as at by for from in
    into of off on onto out over to up with without within is are was were be been being am do does did done doing has have had
    having can could may might must shall should will would not no never none nothing cannot don doesn isn won t s only just
    also too very even still yet again already always sometimes often ever each every any all some one two other another same
    such own when while where which who whose what why how because since until before after during once about between through
    under instead rather whenever whatever now both more most less least many much few
    bug error fail failure issue problem wrong broken break happen cause make get give go take say see seem show use set run
    work thing way time line file code test case function method call"""


@lru_cache(maxsize=_KEPT)
def _stem(word: str) -> str:
    """A word without its ending, so that "drops", "dropped" and "dropping" are one. It need not be a word itself."""
    for ending, keep in (("ies", "y"), ("ing", ""), ("ion", ""), ("ed", ""), ("es", ""), ("ly", ""), ("s", "")):
        if word.endswith(ending) and len(word) - len(ending) >= 3 and not (ending == "s" and word.endswith("ss")):
            word = word[: -len(ending)] + keep
            break
    if len(word) > 3 and word.endswith("e"):
        word = word[:-1]
    return word[:-1] if len(word) > 3 and word[-1] == word[-2] else word


COMMON = frozenset(_stem(word) for word in _COMMON_WORDS.split())


def _words(parts: Iterable[str]) -> frozenset[str]:
    return frozenset(_stem(part.lower()) for part in parts) - COMMON


@dataclass(frozen=True)
class Terms:
    """What a report is about. `code` holds its places and names, each with the words it is made of."""

    words: frozenset[str]
    places: frozenset[str]
    names: frozenset[str]
    code: Mapping[str, frozenset[str]]

    def tests(self) -> frozenset[str]:
        return frozenset(name for name in self.names if name.startswith("test_"))


@lru_cache(maxsize=_KEPT)
def terms_of(text: str) -> Terms:
    """The terms of a text that `closest` has cut to TEXT_MAX."""
    places: dict[str, frozenset[str]] = {}
    names: dict[str, frozenset[str]] = {}
    words: set[str] = set()
    for chunk, called in _CHUNK.findall(text):
        for piece in chunk.split("::"):
            path = piece.split(":")[0].rstrip(".")  # without its line and the sentence's full stop
            name = path.rpartition("/")[2]
            base, _, ending = name.rpartition(".")
            if len(base) > 1 and base[-1] != "." and not called and _ENDING.fullmatch(ending):
                places[name.lower()] = _words(_PART.findall(base))
                continue
            for said in _CODE.findall(piece):
                parts = _words(_PART.findall(said))
                if said.startswith("--") or "_" in said.strip("_") or _CAMEL.search(said):
                    names[said.lower()] = parts
                words |= parts
    code = {**places, **names}
    return Terms(frozenset(words.union(*code.values())), frozenset(places), frozenset(names), code)


@dataclass(frozen=True)
class Alike:
    """A known problem and how alike its closest finding is."""

    problem: str
    score: float
    strong: bool


def closest(text: str, known: Sequence[tuple[str, str]], most: int) -> list[Alike]:
    """The problems of `known` (each finding's problem, and its text) that are alike `text`: strong before weak, the closest
    first, each problem once."""
    asked = terms_of(text[:TEXT_MAX])
    held = [(problem, words, terms_of(words[:TEXT_MAX])) for problem, words in known]
    by_problem: dict[str, set[str]] = {}
    for problem, _, terms in held:
        by_problem.setdefault(problem, set()).update(terms.words, terms.code)
    used = Counter(term for terms in by_problem.values() for term in terms)
    problems = len(by_problem) + PRIOR + 1

    def weight(term: str, places: frozenset[str]) -> float:
        rare = math.log(problems / (used[term] + 1))
        return (rare * PLACE_WEIGHT if term in places else rare) ** 2

    def cosine(ours: frozenset[str], theirs: frozenset[str], places: frozenset[str]) -> float:
        both, one, other = (sum(weight(term, places) for term in terms) for terms in (ours & theirs, ours, theirs))
        return both / math.sqrt(one * other) if both else 0.0

    def compare(problem: str, terms: Terms) -> Alike:
        places = asked.places | terms.places
        score = cosine(asked.words | asked.code.keys(), terms.words | terms.code.keys(), places)
        shared = asked.code.keys() & terms.code.keys() - asked.tests()
        named = frozenset().union(*(asked.code[term] for term in shared))
        ours, theirs = asked.words - named, terms.words - named
        strong = (
            score >= STRONG
            and len(ours & theirs) >= STRONG_SHARED
            and cosine(ours, theirs, places) >= STRONG_WORDS
            and not (asked.tests() and terms.tests() and not asked.tests() & terms.tests())
        )
        return Alike(problem, score, strong)

    same = text.split()
    best: dict[str, Alike] = {}
    for problem, words, terms in held:
        if words.split() == same:
            found = Alike(problem, 1.0, strong=True)
        elif len(asked.words & terms.words) >= SHARED:
            found = compare(problem, terms)
        else:
            continue
        before = best.get(problem)
        if found.score >= WEAK and (before is None or (found.strong, found.score) > (before.strong, before.score)):
            best[problem] = found
    return sorted(best.values(), key=lambda found: (not found.strong, -found.score))[:most]
