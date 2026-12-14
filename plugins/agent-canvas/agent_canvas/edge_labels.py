"""A flowchart edge label Mermaid's lexer refuses, found with no page open (pure).

── WHY A PARSER'S RULES ARE COPIED HERE ────────────────────────────────────
Only a page can run Mermaid's parser (`drawn.py` owns why), and an agent that
draws as the last act of its turn, in a session nobody has on screen, has no
page: it is never told, and the operator opens the pane to DIAGRAM NOT DRAWN.
One way such a diagram fails needs no parser to see: a label written between
the halves of a link (`a -- text --> b`) that holds the link's own character.
So this module mirrors the part of the vendored lexer that reads one, and
`drawn.py` reports what it finds at write time. The page stays the judge of
everything else: a diagram this module passes may still not parse, and one it
refuses is still handed to the page.

── THE RULES MIRRORED ──────────────────────────────────────────────────────
Inside a label the lexer takes a quoted string, or the link that closes the
label, or one character of text, and the text rule of each link kind leaves out
that kind's own character (`LEXER_RULES`, as the bundle spells them):

    -- text -->    any character but `-`, or a `-` that no `-` follows
    == text ==>    any character but `=`
    -. text .->    any character but `.`

`(?!)` never matches, so a `=` or a `.` is refused outright: `-. step 1.3 .->`
does not lex. Quoted (`-. "step 1.3" .->`) the label is a string, and in pipes
(`-.->|"step 1.3"|`) it never enters these states. `tests/test_edge_labels.py`
holds the mirror to the parser's own verdicts, and fails when a vendored update
changes a rule, so this file is reread then and not trusted from memory.

── WHAT IT WILL NOT SAY ────────────────────────────────────────────────────
It reports only where the lexer must stop, so it is silent on a label the
GRAMMAR refuses (`-->|a (b)|`, `-.x.->`): quoting in pipes cures those too, and
the page reports them. Where it loses its place (a quote nobody closed, a
diagram that is not a flowchart) it reports nothing and the page decides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: The label rules as the vendored bundle spells them: the three this module mirrors.
LEXER_RULES = ("/^(?:[^-]|-(?!-)+)/", "/^(?:[^=]|=(?!))/", "/^(?:[^\\.]|\\.(?!))/")

_FLOWCHART = re.compile(r"(?:flowchart|graph)\b")
_FRONTMATTER = re.compile(r"\s*---[^\S\n]*\n.*?\n---[^\S\n]*(?:\n|$)", re.DOTALL)
LABEL_SHOWN = 40


@dataclass(frozen=True)
class _Kind:
    name: str
    opens: re.Pattern  # the half-link a label follows, where a statement is read
    link: re.Pattern  # a whole link: one with no label, or the one that ends a label
    stops: str  # what the lexer cannot take inside the label, where no link starts
    piped: str  # the same link, labelled in pipes


# The lexer's link rules also take leading spaces and one of `x`, `o`, `<`. Each of those is label
# text in every kind, so trying the bare link at every character ends a label at the same place.
_KINDS = (
    _Kind("dash", re.compile(r"--\s*"), re.compile(r"--+[-xo>]"), "--", "-->"),
    _Kind("thick", re.compile(r"==\s*"), re.compile(r"==+[=xo>]"), "=", "==>"),
    _Kind("dotted", re.compile(r"-\.\s*"), re.compile(r"-?\.+-[xo>]?"), ".", "-.->"),
)
_CLOSERS = {"[": "]", "(": ")", "{": "}", ">": "]"}


@dataclass(frozen=True)
class Refusal:
    line: int  # 1-based, in the source as written
    kind: str
    label: str
    stops: str
    piped: str

    def message(self) -> str:
        shown = self.label if len(self.label) <= LABEL_SHOWN else self.label[: LABEL_SHOWN - 1] + "…"
        quoted = shown if not set(shown) & set('"|') else "text"
        return (
            f"line {self.line}: the edge label {shown!r} holds {self.stops!r}, which Mermaid cannot read "
            f'in an unquoted {self.kind} label. Write it in pipes: {self.piped}|"{quoted}"|'
        )


def _after_string(source: str, at: int) -> int | None:
    """The index after the string opening at `at`, or None when nothing closes it."""
    end = source.find('"', at + 1)
    return None if end < 0 else end + 1


def _after_text(source: str, at: int, closer: str) -> int | None:
    """The index after the node or pipe text opening at `at`."""
    depth, index = 1, at + 1
    while index < len(source):
        char = source[index]
        if char == '"':
            after = _after_string(source, index)
            if after is None:
                return None
            index = after
            continue
        if closer == "|":
            if char == "|":
                return index + 1
        elif char in "[({":
            depth += 1
        elif char in "])}":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    return None


def _refused_in_label(source: str, start: int, kind: _Kind) -> tuple[int | None, int | None]:
    """`(where the lexer stops, where the label ends)`: one of them is None, both
    when the scan lost its place."""
    index = start
    while index < len(source):
        closing = kind.link.match(source, index)
        if closing:
            return None, closing.end()
        if source[index] == '"':
            after = _after_string(source, index)
            if after is None:
                return None, None
            index = after
        elif source.startswith(kind.stops, index):
            return index, None
        else:
            index += 1
    return None, None


def _label(source: str, start: int, stopped: int, kind: _Kind) -> str:
    """The label as the agent wrote it: up to the link that would have closed it, or the line's end."""
    end = source.find("\n", stopped)
    end = len(source) if end < 0 else end
    for index in range(stopped, end):
        if kind.link.match(source, index):
            end = index
            break
    return " ".join(source[start:end].split())


def refused_edge_label(source: str) -> Refusal | None:
    """The first inline edge label of a flowchart that the lexer cannot read, or None."""
    front = _FRONTMATTER.match(source)
    index = front.end() if front else 0
    declared = False
    while index < len(source):
        char = source[index]
        if source.startswith("%%", index):
            end = source.find("\n", index)
            index = len(source) if end < 0 else end
            continue
        if not declared:
            if char.isspace():
                index += 1
                continue
            if not _FLOWCHART.match(source, index):
                return None
            declared = True
        if char == '"':
            after = _after_string(source, index)
        elif char in _CLOSERS or char == "|":
            after = _after_text(source, index, _CLOSERS.get(char, "|"))
        else:
            after = index + 1
            for kind in _KINDS:
                whole = kind.link.match(source, index)
                if whole:
                    after = whole.end()
                    break
                opened = kind.opens.match(source, index)
                if not opened:
                    continue
                stopped, after = _refused_in_label(source, opened.end(), kind)
                if stopped is not None:
                    line = source.count("\n", 0, stopped) + 1
                    return Refusal(line, kind.name, _label(source, opened.end(), stopped, kind), kind.stops, kind.piped)
                break
        if after is None:
            return None
        index = after
    return None
