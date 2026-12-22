"""Deciding whether an answer may be TYPED into an agent's pane right now (pure).

── WHY TYPING NEEDS A GATE AT ALL ─────────────────────────────────────────
A canvas answer reaches the agent the way the rack's other doors deliver a
prompt: `tmux send-keys -l`, then Enter. Typing is blind, so what decides
safety is what the pane is showing at that moment:

- a PERMISSION DIALOG or an AskUserQuestion menu: Enter confirms the
  highlighted option. "yes" typed into a "Run rm -rf?" dialog is the outcome
  worth any amount of queueing to avoid. The bridge reports that pane as
  `attention` — unless the attention is the one THIS plugin raised for a
  canvas question, which it recognises by its own message.
- a DRAFT in the input box: our keys would append to the user's half-written
  prompt and submit both. Claude Code's own prompt SUGGESTION is not one: it is
  drawn dim and goes at the first key, so the pane is captured with its escape
  sequences and the draft reader drops dim text. Owned by the bridge's
  tldrack/pane_typist.py § A SUGGESTION IS NOT A DRAFT — see the note there.
- a bare SHELL: the answer would run as a command.
- a WORKING agent: Claude Code would queue it, but "answered while it was
  still writing the question" is not an answer to that question.

Every one of those QUEUES the answer rather than dropping it; the plugin's
watcher retries until the pane is safe (`desk.py`, and `comments.py` for artifact comments).

── WHICH PROMPTS IT KNOWS ─────────────────────────────────────────────────
Claude's ruled `❯` box, also when a named session draws its name in the top rule, and Codex's empty
composer, whose placeholder goes the moment anyone types. Both, and the trust prompt that always
holds, are the bridge's rules: owned by bridge/tldrack/pane_typist.py § WHEN IT IS SAFE and § A NAMED
SESSION TITLES ITS BOX — see the notes there.

The snapshot does not say which CLI a session runs, and Codex's placeholder is an ordinary sentence
that a shell's scrollback or a transcript can hold. So it counts only on the LAST `›` line, with
nothing below but a footer known to be an agent's, in a session whose state a hook has reported. An
unfamiliar footer waits: a line typed into a shell is a command.
"""

from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser

#: The `/status` message this plugin raises `attention` with. Its prefix is
#: how a later delivery tells "our question" from a real TUI prompt.
QUESTION_MESSAGE_PREFIX = "canvas: "

#: One typed line, bounded — `send-keys -l` sends a newline as ENTER.
REPLY_MAX = 2000
QUESTION_MAX = 120

_RULE_MIN = 10
#: A named session's top rule, its name drawn inside (the module's note).
_TITLED_RULE = re.compile(r"─{%d,} \S.*? ─+" % _RULE_MIN)
#: What Codex draws in an empty composer, and the prompts that ask whether to trust a folder.
CODEX_COMPOSER = "Ask Codex to do anything"
TRUST_MARKERS = ("Do you trust", "trust the files", "Trust this")
#: What a running turn draws, lowercased: read only where no hook vouches for the agent.
WORKING_MARKER = "esc to interrupt"
KNOWN_STATES = ("free", "background", "attention")
#: What may sit below a composer. Copied from bridge/tldrack/pane_typist.py `_BACKGROUND_FOOTER` — see the note there.
_FOOTER = re.compile(
    r"(?:[0-9]+% left\b|[⏵▶]+ |\? for shortcuts|[0-9]+ (?:background |local )?(?:tasks?|shells?|agents?)\b|gpt-[\w.-]+ .* · )",
    re.IGNORECASE,
)

#: One escape sequence of a `capture-pane -e` capture: an SGR (its parameters are group 1), any other
#: CSI, an OSC, or a two-byte escape.
_ESCAPE = re.compile(r"\x1b(?:\[([0-9;:]*)m|\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
#: SGR codes that take arguments: a `2` after one is a colour mode, not dim.
_SGR_COLOUR = ("38", "48", "58")


# jscpd:ignore-start
# A declared cross-package port: owned by plugins/README.md — see the note there.
# `plain`, `_dim_after` and `undimmed` are copied from the bridge's tldrack/pane_typist.py.
def plain(pane_text: str) -> str:
    """A capture with its escape sequences removed: what `capture-pane -p` alone prints."""
    return _ESCAPE.sub("", pane_text)


def _dim_after(params: str, dim: bool) -> bool:
    codes = params.split(";")
    index = 0
    while index < len(codes):
        code = codes[index]
        if code.split(":")[0] in _SGR_COLOUR:
            mode = codes[index + 1] if ":" not in code and index + 1 < len(codes) else ""
            index += {"5": 3, "2": 5}.get(mode, 1)
            continue
        if code == "2":
            dim = True
        elif code in ("", "0", "22"):
            dim = False
        index += 1
    return dim


def undimmed(pane_text: str) -> str:
    """`plain`, minus every character drawn dim. Line breaks are kept whatever their style, so line N
    here is line N of `plain`; the dim state is tracked over the whole capture, never per line."""
    out: list[str] = []
    dim = False
    at = 0
    for match in _ESCAPE.finditer(pane_text):
        chunk = pane_text[at : match.start()]
        out.append("\n" * chunk.count("\n") if dim else chunk)
        at = match.end()
        if match.group(1) is not None:
            dim = _dim_after(match.group(1), dim)
    chunk = pane_text[at:]
    out.append("\n" * chunk.count("\n") if dim else chunk)
    return "".join(out)


def looks_ready(pane_text: object) -> bool:
    """Has Claude drawn its input box? Copied from
    plugins/worktree/worktree/create.py `looks_ready` — see the note
    there (plugins cannot import each other; plugins/README.md)."""
    if not isinstance(pane_text, str) or not pane_text.strip():
        return False
    pane_text = plain(pane_text)
    if any(char in pane_text for char in "│╭╰┌└") and ">" in pane_text:
        return True
    lines = pane_text.splitlines()
    return any(_is_top_rule(above) and line.lstrip().startswith(("❯", ">")) for above, line in zip(lines, lines[1:]))


# jscpd:ignore-end


def _is_rule(line: str) -> bool:
    stripped = line.strip()
    return len(stripped) >= _RULE_MIN and set(stripped) == {"─"}


def _is_top_rule(line: str) -> bool:
    """The rule ABOVE the input: bare, or carrying the session's name. The one below is always bare."""
    return _is_rule(line) or bool(_TITLED_RULE.fullmatch(line.strip()))


def input_box_draft(pane_text: object) -> str:
    """The text TYPED in Claude's input box, `""` when it is empty or holds only
    a dim suggestion (the module's note).

    The box is the LAST caret line directly under a rule, running down to the
    next rule — a multi-line draft continues on the lines below the caret.
    Whitespace includes the NBSP Claude pads an empty caret line with. A capture
    without its escape sequences is read as before: nothing in it is known dim.
    """
    if not isinstance(pane_text, str):
        return ""
    lines = plain(pane_text).splitlines()
    typed = undimmed(pane_text).splitlines()
    if len(typed) != len(lines):
        typed = lines
    start = None
    for index in range(1, len(lines)):
        if _is_top_rule(lines[index - 1]) and lines[index].lstrip().startswith(("❯", ">")):
            start = index
    if start is None:
        return ""
    first = typed[start].lstrip()
    body = [first[1:] if first.startswith(("❯", ">")) else first]
    for index in range(start + 1, len(lines)):
        if _is_rule(lines[index]):
            break
        body.append(typed[index])
    return " ".join(" ".join(body).replace(" ", " ").split())


def codex_composer_empty(text: str) -> bool:
    """Is the pane's last live line Codex's empty composer (§ WHICH PROMPTS IT KNOWS)?"""
    lines = [line.strip() for line in text.splitlines()]
    while lines and (not lines[-1] or _FOOTER.match(lines[-1])):
        lines.pop()
    return bool(lines) and lines[-1].startswith("›") and lines[-1][1:].strip() == CODEX_COMPOSER


def decide_delivery(state: object, message: object, pane_text: object, *, vouched: bool = False) -> tuple[str, str | None]:
    """`("send", None)` or `("queue", why)`. Pure, so every refusal is tested. `vouched` also asks that a hook
    has reported this session's state, for a line that may have waited long after its agent was last seen.

    `state` / `message` are the bridge's row for the session; `pane_text` is
    `tmux capture-pane -p` of it right now.
    """
    if state == "busy":
        return "queue", "agent is working"
    if state == "attention" and not (isinstance(message, str) and message.startswith(QUESTION_MESSAGE_PREFIX)):
        return "queue", "agent is asking something in the terminal"
    text = plain(pane_text) if isinstance(pane_text, str) else ""
    if any(marker in text for marker in TRUST_MARKERS):
        return "queue", "a trust prompt is on screen"
    if state not in KNOWN_STATES and WORKING_MARKER in text.lower():
        return "queue", "agent is working"
    if vouched and state not in KNOWN_STATES:
        return "queue", "no agent has reported from this session"
    if state in KNOWN_STATES and codex_composer_empty(text):
        return "send", None
    if not looks_ready(pane_text):
        return "queue", "no empty agent prompt in the pane"
    if input_box_draft(pane_text):
        return "queue", "a draft is in the input box"
    return "send", None


def one_line(text: object, limit: int) -> str:
    """One typed line with no control characters. The text is an agent's (a question, an option) or the
    page's, and `send-keys -l` types it as KEYS: an ESC in it would reach the agent's input box as a
    keypress (`ESC [ Z` is Shift+Tab), not as text."""
    if not isinstance(text, str):
        return ""
    spaced = " ".join(text.split())
    return "".join(ch for ch in spaced if unicodedata.category(ch) != "Cc")[:limit].strip()


def format_reply(question: object, answer: object) -> str:
    """What gets typed: `canvas › <question> → <answer>`, one line.

    The question rides along so the answer reads on its own in the transcript
    — "yes" alone, three turns later, answers nothing.
    """
    reply = one_line(answer, REPLY_MAX)
    if not reply:
        return ""
    asked = one_line(question, QUESTION_MAX)
    line = f"canvas › {asked} → {reply}" if asked else f"canvas → {reply}"
    return line[:REPLY_MAX]


class _ChoiceFinder(HTMLParser):
    """Finds the first `.choice` holding a `data-reply` button, and its question:
    the `data-q` attribute, else the choice's first run of text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0  # >0 while inside a .choice
        self.question: str | None = None
        self.text: list[str] = []
        self.has_reply = False
        self.done = False

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        values = dict(attrs)
        if self.depth == 0:
            classes = (values.get("class") or "").split()
            if "choice" in classes:
                self.depth = 1
                self.question = values.get("data-q") or None
                self.text, self.has_reply = [], False
            return
        if tag not in _VOID_TAGS:
            self.depth += 1
        if "data-reply" in values:
            self.has_reply = True

    def handle_endtag(self, tag):
        if self.done or self.depth == 0:
            return
        self.depth -= 1
        if self.depth == 0:
            if self.has_reply:
                self.done = True
            else:
                self.question = None

    def handle_data(self, data):
        if self.depth > 0 and not self.done and not self.has_reply:
            self.text.append(data)


_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"})


def pending_question(fragment: object) -> str | None:
    """The question a canvas is asking, or None when it asks nothing.

    A canvas "asks" when it holds a `.choice` with at least one `data-reply`
    button. The question is that choice's `data-q`, else its leading text.
    """
    if not isinstance(fragment, str) or "data-reply" not in fragment:
        return None
    finder = _ChoiceFinder()
    try:
        finder.feed(fragment)
        finder.close()
    except Exception:  # noqa: BLE001 — html.parser is lenient; never let a fragment 500
        return None
    if not (finder.done or (finder.depth > 0 and finder.has_reply)):
        return None
    asked = one_line(finder.question or " ".join(finder.text), QUESTION_MAX)
    return asked or "question"
