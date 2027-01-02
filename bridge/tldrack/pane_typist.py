"""Typing one line into an agent's pane, only when that is safe — the bridge's own typist.

Who uses it: the LEAD's wake (lead/service.py § THE WAKE), `lead tell` from a lead to its worker, the brief
every LEAD worker gets, Claude or Codex (lead/service.py `verb_spawn` owns why the worktree plugin types
none of them), the one line a fix job's session gets (fixes/engine.py), and a message from one session to
another (session_tell.py, kind `MESSAGE_KIND`). They share ONE typist, one queue and one flush
(lead/service.py `_flush`), and tell their lines apart by `kind`. Nothing else should grow a copy of this.

One more caller puts a line in the input and STOPS (`draft_line`): a request the operator asked
for with a button (plan_ask.py). It passes every check below and presses no Enter, so the operator
reads the line and sends it themselves. It carries no rack marker, because it IS their prompt.

── WHEN IT IS SAFE ───────────────────────────────────────────────────────────
The canvas reply's rule (plugins/agent-canvas/agent_canvas/delivery.py), widened to Codex:
the row is normally `free` (the two exceptions below are specific to the message kind), the agent's input is on
screen, and nothing is drafted in it. Typing into a draft would send the operator's half-written
line; typing into a shell would run the text. Claude's box is the ruled `❯` frame; Codex's empty
composer shows its placeholder (`COMPOSER`), which disappears the moment anyone types, so the
placeholder being there IS the no-draft check. A trust prompt on screen always holds.

── A NAMED SESSION TITLES ITS BOX ────────────────────────────────────────────
A Claude session with a display name (`claude -n <name>`, and a rack LEAD whose Claude record says
`nameSource: derived`) draws that name INSIDE the box's top rule: `──────── lead run ─`, measured on
2.1.339 and 2.1.341 (2026-12-10). Read as a rule of `─` alone, that box was no box: every wake to a
titled lead held on "no Claude input box in the pane" for 11 hours, without a word (LEAD plan "Keep a
LEAD run moving overnight", step 1.1). So the top rule is read as `─+( <title> ─+)?` (`_is_top_rule`)
by `input_box`, which `claude_ready`, `claude_draft`, `prompt_drafted` and `prompt_submitted` all read:
fixed in `decide_typing` alone, the line would have gone in and then never been seen to submit. The
rule below the input is always bare. The ported copies in plugins/worktree/worktree/create.py and
plugins/agent-canvas/agent_canvas/delivery.py still read the bare rule only.

── CODEX'S COMPOSER ──────────────────────────────────────────────────────────
Measured on Codex 0.180.0 (2027-01-01), on a sealed server with a fake model:

- ITS PROMPT SIGN CHANGES. `›`, but `»` at reasoning effort `ultra`, and `!` in shell mode. The sent prompts above it keep
  `›`. A reader that knew `›` alone saw no composer at `ultra`: the line went in, was never sighted, and waited for the
  operator's Enter. In shell mode it took the last prompt sent for the input, and an Enter there runs the operator's command.
- ITS FRAME HAS TWO FORMS: a blank row above and below on a terminal with a background colour, a rule on one without.
- A PASTE OF MORE THAN 1000 CHARACTERS is drawn as `[Pasted Content <n> chars]`, and `n` is its exact length.

So our line is in the input when the WHOLE composer is our line, or the placeholder with its length (`_codex_holds`). One
word of the operator's behind it, and no Enter goes: it would send what they wrote.

A RUNNING TURN TAKES NO LINE, WHATEVER THE ROW SAYS. Codex keeps its empty composer on screen while it works, and a row can
read `free` in a turn (main.py `state_after_compaction` has the case that was seen). So its status line (`_CODEX_TURN`) holds
the keys, and the Enter too. And a turn that runs does not prove that the line left: it may be the turn that ran before. One
that was never entered counts as sent by a turn only once the composer is empty (`_turn_took_it`).

── A SUGGESTION IS NOT A DRAFT ───────────────────────────────────────────────
Claude Code fills an idle input with a prompt suggestion: `❯ Try "refactor registry.ts"` on a new
conversation, and after a turn its guess at the next prompt (`❯ run tldrack lead ready again`).
Nobody typed it, and it goes the moment a key is pressed, but as plain text it reads exactly like a
draft: a `lead tell` waited 115 minutes behind one on 2026-11-27, and its lead typed round the
typist with raw `send-keys`. What tells the two apart is how they are drawn: the suggestion is DIM
(SGR 2), typed text is not. So the pane is captured with its escape sequences (`capture-pane -e`),
every check but one reads it stripped (`plain`), and the draft reader drops what is drawn dim
(`undimmed`). The rules of the box are a grey colour, not dim, so the frame survives both.

A brief (`FIRST_BRIEF_KIND`, the first line into a worker the bridge itself
just spawned) may also go on `unknown`. A fresh Codex reports no hook before its first turn, and
its first turn IS the brief, so waiting for `free` was a deadlock (a lead run's second step, 2026-11-05: an
idle `› Ask Codex to do anything` that never got its prompt). On `unknown` the pane has to prove
what the hook would have: no turn running (`WORKING_MARKER`, which Claude's spinner and Codex's
status line both draw) on top of every check above. A wake or a tell still holds on `unknown`: those go
to an agent that has already worked, whose `unknown` means the bridge does not know, not "new".

A worker TELL or a MESSAGE (`BACKGROUND_KINDS`) may also go on `background`: the turn can be over while a
child job continues, and a LEAD is there for most of its life. Require the current composer, including its
footer, so an old prompt above a shell or dialog cannot admit one. If submission was uncertain, that same
background state proves nothing about whether the line left the composer.

── QUEUED, AND IT SURVIVES A RESTART ─────────────────────────────────────────
A line that cannot go now waits in rack.sqlite's `typed_queue`, unlike the canvas's in-memory one,
because a lead's message to its worker must not vanish with a bridge restart. A queued line is pinned
to the lineage id of the session it was meant for: a new agent wearing the name gets nothing, and
the line is dropped (`name reused`). A line queued before its agent exists (a brief: the worktree
plugin mints the worker's lineage in its create job) waits UNPINNED until its owner proves who the
worker is and calls `pin` (lead/service.py `_bind_lines`); an unpinned line is never typed. Lines
older than `MAX_AGE_SECONDS` are dropped too. Lines go in order per session: a held line holds the
ones behind it, so a tell never overtakes the brief it builds on. Why a line is held is kept in
memory (`pending()`'s `hold`), so `lead status` can name a stuck one, and in its row (`last_hold`, §
SUBMITTED), so a restart does not forget since when.

A TELL goes stale much sooner (`STALE_SECONDS`): an answer held for an hour lands on a worker that
has moved on, after instructions that replaced it, and the worker cannot tell which holds
(2026-11-27, 76 minutes late). A stale tell is dropped, never typed, and handed to its owner
(`take_dropped`), which tells the lead so it can say it again if it still holds. A line already in
the input (`UNSUBMITTED`) is never dropped for age: the worker can see it. A brief keeps the long
limit: it is the worker's whole task, and nothing replaces it. So does the answer to a worker's own
question (lead/tells.py § AN ANSWER IS KEPT). A MESSAGE waits longer than a tell, because no
one instructs its reader and a busy one is the usual case, and far shorter than a day, because it speaks of the
moment it was sent. The owner can also drop one waiting line itself (`drop`), or every one of a kind (`drop_kind`).

── A MESSAGE YIELDS, FOLLOWS AND ASKS AGAIN ──────────────────────────────────
A message between sessions (`MESSAGE_KIND`) shares a queue with lines that somebody's work waits for, so it
differs from them in three ways:

- IT YIELDS. Lines of a session go in order (§ QUEUED), and a message held at the head would hold a LEAD's wake
  behind it for as long as the message may wait. So a message stands behind every line of another kind,
  whenever each was queued (`_in_turn`). Only one whose keys are in the input stands where it was: nothing
  can be typed past it. Two things follow. Its limits are read wherever it stands, not only at the head. And a
  message typed by a bridge that stopped before it could write that down is looked for when a line in front of
  it holds on a draft: that draft may be the message. One typed, never entered, and gone from an input that now
  reads empty was cleared by hand: after `GONE_SECONDS` it is dropped (`GONE`), or it would hold the wake for a
  day. One that WAS entered must never be taken for that, so a message's `entered_at` is written before its Enter
  and not after: a stop between the two leaves it in the input, where the next flush enters it. A message that
  nobody wrote down is looked for on `background` too, where a wake in front of it waits for the agent and not for
  the draft, and once more before it goes stale: dropped with its text in the input, it would block every line
  after it for good (`_may_be_in_input`). The agent's hook settles a message wherever it stands: its marker
  carries an id of its own.
- IT FOLLOWS ITS SESSION. Its sender finds the target by names that change, so the pinned lineage is who it is
  for, and the name only where that is now. A rename moves it (`move_waiting`), and a flush moves one whose name
  is gone, or is worn by another agent, to the one live session with its lineage (`_follow`). A session can also
  take another lineage and stay who it is (`lead adopt`): its owner moves the message along (`move_lineage`), and
  a flush whose rows were read before that holds it. The other kinds
  stay: their owners look for them by name.
- IT IS ASKED FOR AGAIN. What was allowed when it was queued may not be when it goes, hours later: its switch is
  off, or its target became a session that takes none. So its owner registers a `guard`, called when the line
  is about to be typed and at no other time, which lets it go, holds it or drops it (`Ruling`). With no guard, or
  one that fails, the line is held: never typed on a question nobody answered.

── BOUND AND KEPT ────────────────────────────────────────────────────────────
A lead's review note often follows a worker's brief within seconds, before the worker exists: refused
there, it was lost until the lead tried again by hand (LEAD plan "Keep a LEAD run moving overnight", step
2.5). So a line may be queued BOUND behind another (`after`, its id): it goes only once that line is
delivered, and is dropped the moment that line is dropped (`ORPHANED`, handed to its owner like a stale
one), because a tell that followed a brief that never arrived would reach a worker that never got its
task. The binding is in the row, so a restart keeps it. A bound line waits unpinned like the brief it
follows, and is pinned with it (`pin`), by its owner, once the owner has proven the worker: a line never
reaches an agent its owner did not prove.

A line its owner asks to KEEP (`keep`) is never dropped for age, the stale limit or `MAX_AGE_SECONDS`
alike: a note that must reach a worker busy for a day still reaches it, at its next safe moment. Every
other way a line ends still ends it: its owner's drop (`drop`, `drop_pending`), a supersession, the name
reused by another agent, the line it follows dropped. Its owner drops it, too, when nobody it was meant
for can appear any more (lead/service.py `_bind_lines`), because no clock will.

Its id is the line's name for good (`T-<id>`): `lead drop` takes one by it, and lead/tells.py keys a
tell's receipt on it, so a refused tell reserves one too (`refuse`), as a row born dropped that no
flush ever lists. A drop never takes a line a flush is typing right now, and takes one already in the
input (in memory, or `typed_at` from before a restart) only for its owner, who knows the pane is gone
(`drop`'s `typed_too`): either one may yet arrive, and a line dropped as it arrives would be a receipt
that lies. So every
drop, and the claim, run under one lock (`transaction`), always taken before the database's own.

── SUBMITTED, OR IT SAYS SO ──────────────────────────────────────────────────
The three rules of create.py's `submit_prompt` (its § SUBMITTED owns the measurement): the Enter
waits until the pane SHOWS our line in the input box, it is pressed only on that screen, and an
empty box is proof only after a press that followed that sighting. An Enter sent a fixed pause
behind the keys reaches a Claude still starting up in the same read as the text, which files it
with the paste; the box then shows empty because it has not painted yet, not because the line
left. A worker's brief sat unsent behind exactly that for 55 minutes (2026-12-02), while the
typist called it delivered, and every tell after it was held: the brief had scrolled the box, so
it read as no box at all.

So `submit` looks every `SUBMIT_POLL_SECONDS` for at most `SUBMIT_LOOKS` looks, and the flush
never waits longer than that on one line. It presses only while our line is painted in the box
(`still_drafted`), scrolled or not (`input_box`), at most `SUBMIT_TRIES` times, and presses again
only after the line has stayed there `SUBMIT_REPRESS_LOOKS` looks: a TUI seconds behind its input
has not lost the Enter yet. A line typed and not yet seen is left typed for the next flush, which
presses only on a sighting. A line left in the input is never typed again (that would double it),
and until it is settled it waits as `UNSUBMITTED`. Nothing ever presses Enter on a screen that does
not show our line: there an Enter would answer an approval prompt.

Each line keeps its trail in its queue row, so a bridge restart (operators restart to pick up a fix)
neither types a line again nor forgets an Enter: `typed_at` (the keys went in; written before the
first look for the Enter), `entered_at` (an Enter followed a sighting, so an empty input now proves
it left), `last_hold` and `held_at` (why it last waited, written when the reason changes, never once
a tick), and on delivery `receipt` (`RECEIPTS`: what proved it). A restart between the keys and that
first write leaves a line typed and unrecorded: found in the input by its own TEXT, it is adopted
(`_adopt`, `ours_in_input`), never typed again, and entered on that sighting. A paste placeholder
alone is no proof whose line it is, so it stays a hold, as does any draft that is not ours.

The authoritative confirm is the agent's own: the `UserPromptSubmit` hook whose prompt starts with
the line's rack marker settles the line (`note_prompt`). The screen read decides when an Enter is
safe, and settles a line only for an agent whose hook does not come (a running turn, or the box
empty after our press). Every decision is one log line, with the session and the queue id only,
never the text (`_log`).

── MARKED, SO NOBODY MISTAKES IT FOR THE OPERATOR ─────────────────────────────
Every line this module types starts with a rack marker (`RACK_TAGS`). The ledger's prompt origin
(ledger/claude_fold.py `PEER_TAGS`) reads it as an agent's message, so attention.py keeps the
open-work loop open, and ledger/relay.py files it as machine-typed, not as a human decision.
"""

from __future__ import annotations

import re
import sqlite3
import subprocess
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from functools import partial
from typing import NamedTuple

from tldrack.rack_db import RackDb
from tldrack.short_commands import read_tmux

#: A LEAD's lines, those to its worker, the lines a fix job's session gets (fixes/engine.py), and a message from another
#: session (session_tell.py). A new one goes LAST: ledger/rack_calls.py takes the first two as the LEAD's and its worker's, and
#: review_evidence.py labels them by position.
RACK_TAGS = ("<rack-wake", "<lead-message", "<rack-fix", "<session-message")
LINE_MAX = 2000
MAX_AGE_SECONDS = 24 * 3600
#: The queued kind of a message from one session to another (§ A MESSAGE YIELDS, FOLLOWS AND ASKS AGAIN).
MESSAGE_KIND = "message"
#: The kinds that may go on `background` (§ WHEN IT IS SAFE).
BACKGROUND_KINDS = frozenset({"tell", MESSAGE_KIND})
#: The age at which a waiting line of a kind is dropped as stale instead (§ QUEUED).
STALE_SECONDS = {"tell": 20 * 60, MESSAGE_KIND: 2 * 3600}
STALE = "stale"
COMPOSER = "Ask Codex to do anything"
TRUST_MARKERS = ("Do you trust", "trust the files", "Trust this")
#: What a running turn draws, lowercased: Claude's spinner `(… esc to interrupt)` and Codex's status
#: line `• Working (12s • esc to interrupt)`. Checked only where no hook vouches for the agent.
WORKING_MARKER = "esc to interrupt"
#: The queued kind that may go on `unknown` (§ WHEN IT IS SAFE).
FIRST_BRIEF_KIND = "brief"
UNKNOWN_STATES = (None, "", "unknown")
#: Why a bound line went when the line it follows was dropped (§ BOUND AND KEPT).
ORPHANED = "the line it follows was dropped"
#: Row states a hook only reports once a turn has run.
TURN_STATES = ("busy", "background", "attention")
#: Submit confirm (`submit`, § SUBMITTED): the pause between looks at the pane, the looks one line
#: gets per flush, the Enters at most, the looks our line must stay in the box before another Enter,
#: and how much of the line identifies it in the input.
SUBMIT_POLL_SECONDS = 0.5
SUBMIT_LOOKS = 8
SUBMIT_TRIES = 3
SUBMIT_REPRESS_LOOKS = 2
SUBMIT_MATCH_CHARS = 24
#: How much of a line, past its rack marker, a hook's prompt must repeat to settle a line this typist
#: did not type itself (`note_prompt`).
HOOK_MATCH_CHARS = 200
UNSUBMITTED = "typed, but not submitted: press Enter in the pane"
#: What proved a line sent (§ SUBMITTED), stored as its `receipt`: the agent's own `UserPromptSubmit` hook, the
#: input empty after our Enter, a turn running since it was typed, or an injected sender that reported it sent.
RECEIPTS = ("hook", "screen", "turn", "sent")
#: A typed line whose last look found it neither in the input nor sent: it waits for a sighting, a
#: turn or the hook, and is never typed again.
TYPED_UNSEEN = "typed, but not seen in the input box since"
#: The holds `decide_typing` gives an input that already holds text: where a line of ours may wait (`ours_in_input`).
DRAFT_HOLD = "a draft is in the input box"
NO_CODEX_COMPOSER = "no empty Codex composer in the pane"
CODEX_UPDATE_MENU = "Codex update menu is open. Choose an option in the worker pane"
DRAFT_HOLDS = (DRAFT_HOLD, NO_CODEX_COMPOSER)
KEYS_REFUSED = "tmux refused the keys"
#: Why a message went that was typed and never entered, and how long its input must have read empty of it.
GONE = "cleared from the input before it was sent"
GONE_SECONDS = 120.0
#: The hold of a message whose session took another lineage since the flush read the rows (`move_lineage`).
RELINEAGED = "its session took another lineage just now"
#: The hold of a message that another line goes before.
BEHIND = "another line for this session goes first"
#: The holds of a message whose guard is missing or failed (§ A MESSAGE YIELDS, FOLLOWS AND ASKS AGAIN).
NO_GUARD = "nothing here can say whether it may still go"
GUARD_FAILED = "whether it may still go could not be read"
TMUX_TIMEOUT = 5
_RULE_MIN = 10


def one_line(text: str) -> str:
    """`send-keys -l` sends a newline as Enter, so a typed message is ALWAYS one line, bounded."""
    flat = " ".join(text.split())
    return flat if len(flat) <= LINE_MAX else flat[: LINE_MAX - 1] + "…"


def typed_intact(line: str) -> bool:
    """Does `line`, rack marker and all, reach the pane exactly as written? Only when `one_line` leaves it
    as it is (no line break, no run of whitespace, at most `LINE_MAX`) and it holds nothing a terminal
    reads as a key. A message that does not is kept as a file and the line names it instead: owned by
    lead/service.py § A LONG TELL IS A FILE — see the note there."""
    return line.isprintable() and one_line(line) == line


#: One escape sequence of a `capture-pane -e` capture: an SGR (its parameters are group 1), any other
#: CSI, an OSC, or a two-byte escape.
_ESCAPE = re.compile(r"\x1b(?:\[([0-9;:]*)m|\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
#: SGR codes that take arguments: a `2` after one is a colour mode, not dim.
_SGR_COLOUR = ("38", "48", "58")


# jscpd:ignore-start
# A declared cross-package port: owned by plugins/README.md — see the note there.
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
    """`plain`, minus every character drawn dim (§ A SUGGESTION IS NOT A DRAFT). Line breaks are kept
    whatever their style, so line N here is line N of `plain`. tmux carries a style across a line
    break, so the dim state is tracked over the whole capture, never per line."""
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


def claude_ready(pane_text: str) -> bool:
    """Has Claude drawn its input box? Copied from plugins/worktree/worktree/create.py
    `looks_ready` — see the note there (plugins cannot import the core, nor the core a plugin) — and
    widened to the scrolled frame (`input_box`): a box a long draft has scrolled is still a box."""
    if not pane_text.strip():
        return False
    if any(char in pane_text for char in "│╭╰┌└") and ">" in pane_text:
        return True
    lines = pane_text.splitlines()
    for above, line in zip(lines, lines[1:]):
        rule = above.strip()
        if len(rule) >= _RULE_MIN and set(rule) == {"─"} and line.lstrip().startswith(("❯", ">")):
            return True
    return input_box(pane_text) is not None


#: The input box's top rule once a long draft has scrolled: `─── ↑ 2 more ───…`, and a named session's title after
#: it if one is drawn there (§ A NAMED SESSION TITLES ITS BOX: the scrolled and titled frame together is not measured).
_SCROLLED_RULE = re.compile(r"─+ ↑ \d+ more ─+(?: \S.*? ─+)?")
#: A named session's top rule, the session's name drawn inside it (§ A NAMED SESSION TITLES ITS BOX).
_TITLED_RULE = re.compile(r"─{%d,} \S.*? ─+" % _RULE_MIN)
#: A burst the TUI filed as a paste, as the box shows it: `[Pasted text #1 +3 lines]`.
_PASTE_PLACEHOLDER = re.compile(r"\[Pasted text[^\]]*\]")


def _is_rule(line: str) -> bool:
    stripped = line.strip()
    return len(stripped) >= _RULE_MIN and set(stripped) == {"─"}


def _is_top_rule(line: str) -> bool:
    """The rule ABOVE Claude's input: bare, or carrying the session's name (§ A NAMED SESSION TITLES ITS BOX).
    The rule below it is always bare, so only a box's top is read through this."""
    return _is_rule(line) or bool(_TITLED_RULE.fullmatch(line.strip()))


def input_box(pane_text: str) -> tuple[str, bool] | None:
    """Claude's input box as the pane shows it: `(text, scrolled)`, or None when none is drawn. The
    LAST frame in the pane wins. `text` is what was TYPED: a dim suggestion is not in it (§ A
    SUGGESTION IS NOT A DRAFT). Takes a capture with or without its escape sequences; without them
    nothing is known to be dim. Copied from plugins/worktree/worktree/create.py `input_box` — see the
    note there for the two frames; a scrolled box shows only the draft's END."""
    lines = plain(pane_text).splitlines()
    typed = undimmed(pane_text).splitlines()
    if len(typed) != len(lines):
        typed = lines
    start, scrolled = None, False
    for index, line in enumerate(lines):
        if _SCROLLED_RULE.fullmatch(line.strip()):
            start, scrolled = index + 1, True
        elif index and _is_top_rule(lines[index - 1]) and line.lstrip().startswith(("❯", ">")):
            start, scrolled = index, False
    if start is None:
        return None
    body, closed = [], False
    for index in range(start, len(lines)):
        if _is_rule(lines[index]):
            closed = True
            break
        body.append(typed[index])
    if scrolled and not closed:
        return None  # a rule-shaped line of output, not a frame
    if body and not scrolled:
        first = body[0].lstrip()
        body[0] = first[1:] if first.startswith(("❯", ">")) else first  # the caret (it may be drawn dim)
    return " ".join(" ".join(body).replace("\xa0", " ").split()), scrolled


def claude_draft(pane_text: str) -> str:
    """The text TYPED in Claude's input box, or its visible end once the box has scrolled; "" for an
    empty box or none. Copied from plugins/agent-canvas/agent_canvas/delivery.py `input_box_draft` —
    the same port — and read through `input_box`, so a scrolled draft is a draft."""
    box = input_box(pane_text)
    return box[0] if box is not None else ""


def holds_draft(pane_text: str) -> bool:
    """Is a line typed in this agent's input and not sent? A pane with no input box in it has none."""
    text = plain(pane_text)
    if claude_ready(text):
        return bool(claude_draft(pane_text))
    return _codex_input_head(text) not in (None, "", COMPOSER)


def _squash(text: str) -> str:
    """Without whitespace: the box wraps a draft wherever the pane is wide enough to."""
    return "".join(text.split())


def prompt_drafted(prompt: str, pane_text: str, *, placeholder_proves: bool = True) -> bool:
    """Is OUR line sitting in Claude's input box, unsent? The one screen an Enter is safe on.
    Copied from plugins/worktree/worktree/create.py `prompt_drafted` — see the note there — with one
    rule more: a scrolled box shows the line's END, so its last piece has to end our line.
    `placeholder_proves` False asks for enough of our TEXT even beside a paste placeholder."""
    box = input_box(pane_text)
    ours = _squash(prompt)
    if box is None or not box[0] or not ours:
        return False
    text, scrolled = box
    pieces = [piece for piece in map(_squash, _PASTE_PLACEHOLDER.split(text)) if piece]
    if any(piece not in ours for piece in pieces):
        return False
    if scrolled and _squash(_PASTE_PLACEHOLDER.split(text)[-1]) and not ours.endswith(pieces[-1]):
        return False
    if placeholder_proves and _PASTE_PLACEHOLDER.search(text):
        return True
    return sum(map(len, pieces)) >= min(SUBMIT_MATCH_CHARS, len(ours))


def prompt_submitted(pane_text: str) -> bool:
    """Has the line left Claude's input box? A turn running proves it; else the box is drawn and
    empty again. Only meaningful AFTER our Enter: an empty box before one is a line the TUI has not
    painted yet. Copied from plugins/worktree/worktree/create.py `prompt_submitted`, reading the dim
    suggestion that refills an idle box as empty, and keeping the old corner frame as drawn."""
    text = plain(pane_text)
    if WORKING_MARKER in text.lower():
        return True
    box = input_box(pane_text)
    if box is None:
        return claude_ready(text)  # the old `╭─╮ │ > │` frame, which no reader here takes apart
    return box == ("", False)


# jscpd:ignore-end


#: What Codex draws before its input (§ CODEX'S COMPOSER): normally, at effort `ultra`, and in shell mode.
_CODEX_SIGNS = ("›", "»", "!")
#: Codex's status line while a turn runs: `• Working (1m 02s • esc to interrupt)`, `◦ Compacting context (0s • …)`. At the
#: row's start and with its clock, because a transcript can quote the words.
_CODEX_TURN = re.compile(rf"^\S .*\(\d+[hms][^()]* • {WORKING_MARKER}\)", re.MULTILINE)

# A background worker can show an old composer above another interactive screen. Only recognized
# status lines may follow the input; an unfamiliar footer leaves the line queued.
_BACKGROUND_FOOTER = re.compile(
    r"(?:[0-9]+% left\b|[⏵▶]+ |\? for shortcuts|[0-9]+ (?:background |local )?(?:tasks?|shells?|agents?)\b|gpt-[\w.-]+ .* · )",
    re.IGNORECASE,
)


def _background_composer(cli: str | None, text: str) -> bool:
    lines = [line.strip() for line in text.splitlines()]
    while lines and (not lines[-1] or _BACKGROUND_FOOTER.match(lines[-1])):
        lines.pop()
    if cli == "codex":
        return bool(lines and lines[-1].startswith(_CODEX_SIGNS))
    if cli != "claude" or not lines or not _is_rule(lines[-1]):
        return False
    for i in range(len(lines) - 2, -1, -1):
        if _is_top_rule(lines[i]):
            return lines[i + 1].startswith("❯")
    return False


def decide_typing(
    cli: str | None, state: object, pane_text: object, *, first_brief: bool = False, on_background: bool = False
) -> str | None:
    """None to type now, else why it waits. Pure, so every hold is tested. `first_brief` admits
    `unknown` for a worker's first line, `on_background` a kind of `BACKGROUND_KINDS` (§ WHEN IT IS SAFE)."""
    unknown = state in UNKNOWN_STATES
    background = on_background and state == "background"
    if state != "free" and not background and not (first_brief and unknown):
        return f"the agent is {state or 'unknown'}"
    if not isinstance(pane_text, str) or not pane_text.strip():
        return "the pane could not be read"
    text = plain(pane_text)
    if any(marker in text for marker in TRUST_MARKERS):
        return "a trust prompt is on screen"
    if (unknown or background) and WORKING_MARKER in text.lower():
        return "a turn is running in the pane"
    if cli == "codex" and COMPOSER not in text and "Update available" in text and "Skip until next version" in text:
        return CODEX_UPDATE_MENU
    if background and not _background_composer(cli, text):
        return "no current composer in the pane"
    if cli == "codex" and _CODEX_TURN.search(text):
        return "a turn is running in the pane"
    if cli == "claude":
        if not claude_ready(text):
            return "no Claude input box in the pane"
        if claude_draft(pane_text):
            return DRAFT_HOLD
        return None
    if cli == "codex":
        return None if _codex_input_head(text) == COMPOSER else NO_CODEX_COMPOSER
    return "not an agent pane"


def capture_pane(session: str) -> str | None:
    """The pane's visible rows WITH their escape sequences (`-e`): the draft reader needs the styles
    (§ A SUGGESTION IS NOT A DRAFT), and every other reader strips them (`plain`)."""
    try:
        done = read_tmux("capture-pane", "-p", "-e", "-t", f"={session}:", timeout=TMUX_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _tmux(argv: list[str]) -> bool:
    try:
        return subprocess.run(argv, capture_output=True, timeout=TMUX_TIMEOUT, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _codex_composer(pane_text: str) -> list[str]:
    """The pane from Codex's input down: its LAST row that starts with a prompt sign (sent prompts sit above it)."""
    lines = pane_text.splitlines()
    at = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].startswith(_CODEX_SIGNS)), len(lines))
    return lines[at:]


def _codex_input_head(pane_text: str) -> str | None:
    """The first row of Codex's input, or None when none is drawn. In shell mode it keeps its `!`: that is a draft."""
    first = next(iter(_codex_composer(pane_text)), None)
    return None if first is None else first if first.startswith("!") else first[1:].strip()


def _codex_input(pane_text: str) -> str | None:
    """All that stands in Codex's input, or None when that cannot be told: below the input's frame only its footer may
    follow, in one piece. More than that is a draft with an empty row in it, or another screen under an old prompt."""
    head, rows = _codex_input_head(pane_text), _codex_composer(pane_text)[1:]
    if head is None:
        return None
    ends = [not row.strip() or _is_rule(row) for row in rows]
    body = ends.index(True) if True in ends else len(rows)
    below = "".join("|" if end else "x" for end in ends[body:]).strip("|")
    return None if "|" in below else " ".join([head, *(row.strip() for row in rows[:body])])


def _codex_holds(text: str, pane_text: str) -> bool:
    """Is OUR line in Codex's input, and nothing beside it (§ CODEX'S COMPOSER)?"""
    shown = _squash(_codex_input(pane_text) or "")
    line = one_line(text)
    return bool(shown) and shown in (_squash(line), _squash(f"[Pasted Content {len(line)} chars]"))


def submitted(cli: str | None, pane_text: object, text: str = "") -> bool:
    """Has the typed line left the input? A turn running proves it; else the input is back to empty:
    Codex's placeholder (`COMPOSER`) in it, or Claude's box drawn with no draft in it. Proof only
    after our Enter (§ SUBMITTED): before one, an empty input is a line not painted yet. `text`, our line: while
    Codex's input still shows it, no turn proves anything."""
    if not isinstance(pane_text, str) or not pane_text.strip():
        return False
    screen = plain(pane_text)
    if cli == "codex":
        if text and _codex_holds(text, screen):
            return False
        return WORKING_MARKER in screen.lower() or _codex_input_head(screen) == COMPOSER
    return WORKING_MARKER in screen.lower() or prompt_submitted(pane_text)


def still_drafted(cli: str | None, text: str, pane_text: object) -> bool:
    """Is OUR line still sitting in the input, unsent, scrolled or not? Only then is an Enter safe: on
    any other screen (an approval prompt, a menu) an Enter would answer it."""
    if not isinstance(pane_text, str) or any(marker in plain(pane_text) for marker in TRUST_MARKERS):
        return False
    if cli == "codex":
        return _codex_holds(text, plain(pane_text))
    return prompt_drafted(one_line(text), pane_text)


def _turn_took_it(text: str, pane_text: object, *, pressed: bool) -> bool:
    """Did the turn that Codex runs now begin with our line (§ CODEX'S COMPOSER)? Never while the input shows the line. One
    that we entered needs no more; one that we did not is gone only from an input that reads empty."""
    if not isinstance(pane_text, str):
        return pressed
    screen = plain(pane_text)
    return not _codex_holds(text, screen) and (pressed or _codex_input_head(screen) == COMPOSER)


def ours_in_input(cli: str | None, text: str, pane_text: object) -> bool:
    """Is OUR line in the input, by its TEXT? What a typist that did not type the line itself may
    adopt (§ SUBMITTED, after a restart). A paste placeholder alone (`[Pasted text …]`, Codex's
    `[Pasted Content …]`) is no proof whose it is, so it never adopts a line."""
    if not isinstance(pane_text, str) or any(marker in plain(pane_text) for marker in TRUST_MARKERS):
        return False
    line = one_line(text)
    if cli == "codex":
        screen, ours = plain(pane_text), _squash(line)
        shown = _squash(_codex_input(screen) or _codex_input_head(screen) or "")
        return shown.startswith(ours) or (ours.startswith(shown) and len(shown) >= min(SUBMIT_MATCH_CHARS, len(ours)))
    return prompt_drafted(line, pane_text, placeholder_proves=False)


# Look, Enter only on our line, an empty box only after our Enter, bounded, then an honest False:
# owned by plugins/worktree/worktree/create.py `submit_prompt` — see the note there.
def submit(
    session: str,
    cli: str | None,
    text: str,
    *,
    capture: Callable[[str], str | None] = capture_pane,
    enter: Callable[[str], bool] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_enter: Callable[[int], None] | None = None,
    settled: Callable[[], bool] | None = None,
    before_enter: Callable[[], None] | None = None,
) -> bool:
    """Press Enter while the pane shows our line in the input, until it shows the line left it (§
    SUBMITTED). True only on that proof, or once `settled` says the hook has given it; `on_enter`
    hears each press, numbered, and `before_enter` that one is about to be made."""
    press = enter or (lambda name: _tmux(["tmux", "send-keys", "-t", f"={name}:", "Enter"]))
    pressed = 0
    stayed = 0  # looks our line has stayed in the input since the last Enter
    for _look in range(SUBMIT_LOOKS):
        sleep(SUBMIT_POLL_SECONDS)
        if settled is not None and settled():
            return True  # the agent's own word: no screen, however late, earns another Enter
        pane = capture(session)
        if pane is None:
            return False
        if pressed and submitted(cli, pane, text):
            return True
        if not still_drafted(cli, text, pane):
            continue  # not painted yet, mid-repaint, or another screen: look again, press nothing
        if cli == "codex" and _CODEX_TURN.search(plain(pane)):
            continue  # a turn began around our line: an Enter now would steer it
        if pressed:
            stayed += 1
            if stayed < SUBMIT_REPRESS_LOOKS:
                continue  # a TUI behind its input has not lost the Enter yet
        if pressed == SUBMIT_TRIES:
            return False
        if before_enter is not None:
            before_enter()
        if not press(session):
            return False
        pressed, stayed = pressed + 1, 0
        if on_enter is not None:
            on_enter(pressed)
    return False


def put_in_input(session: str, cli: str | None, text: str, run: Callable[[list[str]], bool] = _tmux) -> bool:
    """The keys, and no Enter. Claude: `send-keys -l` (the canvas and worktree path). Codex: a bracketed
    paste (the Codex launch path), which its composer takes as one paste, not keystrokes."""
    target = f"={session}:"
    if cli == "codex":
        steps = [
            ["tmux", "set-buffer", "-b", "vc-typist", "--", text],
            ["tmux", "paste-buffer", "-p", "-d", "-b", "vc-typist", "-t", target],
        ]
    else:
        steps = [["tmux", "send-keys", "-t", target, "-l", "--", text]]
    return all(run(argv) for argv in steps)


def draft_line(
    session: str,
    cli: str | None,
    state: object,
    text: str,
    *,
    run: Callable[[list[str]], bool] = _tmux,
    capture: Callable[[str], str | None] = capture_pane,
) -> str | None:
    """Put one line in an agent's input and stop: no Enter (module note). None once it is there, else
    why it is not: the same holds as a typed line (§ WHEN IT IS SAFE), so it never lands in a shell,
    on a trust prompt, in a running turn or on top of a draft."""
    hold = decide_typing(cli, state, capture(session))
    if hold is not None:
        return hold
    return None if put_in_input(session, cli, one_line(text), run) else KEYS_REFUSED


def type_line(
    session: str,
    cli: str,
    text: str,
    *,
    run: Callable[[list[str]], bool] = _tmux,
    capture: Callable[[str], str | None] = capture_pane,
    sleep: Callable[[float], None] = time.sleep,
    on_typed: Callable[[], None] | None = None,
    on_enter: Callable[[int], None] | None = None,
    settled: Callable[[], bool] | None = None,
    keys_lock: AbstractContextManager[object] | None = None,
    before_enter: Callable[[], None] | None = None,
) -> str | None:
    """`put_in_input`, then `submit`.
    None once the line has provably left the input, or `settled` says it was sent before a key went
    in (asked under `keys_lock`, the lock its settler takes); `KEYS_REFUSED` when nothing went in
    (safe to type again); `UNSUBMITTED` once the keys went in, whatever happened after (never type it
    again)."""
    with keys_lock if keys_lock is not None else nullcontext():
        if settled is not None and settled():
            return None
        if not put_in_input(session, cli, text, run):
            return KEYS_REFUSED
    if on_typed is not None:
        on_typed()
    entered = submit(
        session,
        cli,
        text,
        capture=capture,
        sleep=sleep,
        enter=lambda name: run(["tmux", "send-keys", "-t", f"={name}:", "Enter"]),
        on_enter=on_enter,
        settled=settled,
        before_enter=before_enter,
    )
    return None if entered else UNSUBMITTED


#: A line's rack marker: the opening tag every typed line starts with (§ MARKED).
_MARKER = re.compile("^(?:" + "|".join(re.escape(tag) for tag in RACK_TAGS) + r")\b[^>]*>")


def rack_marker(text: object) -> str | None:
    """The rack marker a line or a submitted prompt starts with, or None: not one this typist types."""
    match = _MARKER.match(text.lstrip()) if isinstance(text, str) else None
    return match.group(0) if match else None


def _same_line(line: str, prompt: str) -> bool:
    """Does a submitted prompt repeat this line, as far as `HOOK_MATCH_CHARS` past its marker?"""
    ours = _squash(line)[: len(_squash(rack_marker(line) or "")) + HOOK_MATCH_CHARS]
    return bool(ours) and _squash(prompt).startswith(ours)


class Ruling(NamedTuple):
    """What a `guard` says of a line that may not be typed now: held for `reason`, or dropped for it."""

    reason: str
    drop: bool = False


#: A line about to be typed (its queue row) and the snapshot row of its session → None to type it, else the `Ruling`.
Guard = Callable[[Mapping, Mapping], Ruling | None]


class PaneTypist:
    def __init__(
        self,
        db: RackDb,
        *,
        capture: Callable[[str], str | None] = capture_pane,
        send: Callable[[str, str, str], str | None] | None = None,
        clock: Callable[[], float] = time.time,
        resubmit: Callable[[str, str | None, str], bool] | None = None,
        run: Callable[[list[str]], bool] = _tmux,
        sleep: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] | None = None,
    ) -> None:
        """`send` and `resubmit` replace the typist's own typing and its retry wholesale (a test's
        fake): those report no Enter, so a line they typed settles on the hook, a turn, or a resubmit
        that says so. `run`, `capture` and `sleep` are the tmux the typist's own path drives."""
        self.db = db
        self._capture = capture
        self._send = send
        self._clock = clock
        self._resubmit = resubmit
        self._run = run
        self._sleep = sleep
        self._log_line = log or (lambda _message: None)
        self._holds: dict[int, str] = {}  # queued id → why the last flush held it (in memory)
        self._unsubmitted: set[int] = set()  # typed into the input, never settled: never retyped
        self._typing: set[int] = set()  # being typed or submitted by a flush right now
        self._pressed: set[int] = set()  # an Enter followed a sighting: an empty input now counts (§ SUBMITTED)
        self._hook_settled: set[int] = set()  # settled by the hook while a flush was still submitting it
        self._dropped: list[dict] = []  # stale lines the owner has not taken yet (`take_dropped`)
        self._on_commit: list[Callable[[], None]] = []  # run when the open `transaction` commits (§ QUEUED)
        self._receipts: dict[int, str] = {}  # what proved a line sent, until `flush` settles it (`RECEIPTS`)
        self._was: dict[str, str] = {}  # lineage → the one its session had before (`move_lineage`)
        self._guards: dict[str, Guard] = {}  # kind → who says whether a line of it may still go (`guard`)
        self._holds_lock = threading.Lock()
        #: Held across a flush's claim of a line and the hook's settle of one, so a line the hook settles
        #: is never typed after, and one a flush is typing tells the flush it was settled.
        self._claim_lock = threading.Lock()

    def guard(self, kind: str, check: Guard) -> None:
        """Have `check` say whether a line of `kind` may still go, each time one is about to be typed (§ A MESSAGE
        YIELDS, FOLLOWS AND ASKS AGAIN). It runs in the flush, under the flush's own lock: it reads, and never calls back
        into a flush or a drop. It answers on facts it reads itself, because the row may be as old as the watcher's tick."""
        self._guards[kind] = check

    def _ruling(self, item: Mapping, row: Mapping) -> Ruling | None:
        check = self._guards.get(item["kind"])
        if check is None:
            return Ruling(NO_GUARD) if item["kind"] == MESSAGE_KIND else None
        try:
            return check(item, row)
        except Exception as err:  # one owner's fault may never cost another owner's line its flush
            self._log(item["session"], item["id"], f"guard failed ({type(err).__name__})")
            return Ruling(GUARD_FAILED)

    def _log(self, session: str, item_id: int | None, decision: str) -> None:
        """One line per decision (§ SUBMITTED): the session and the queue id, never the text."""
        self._log_line(f"typist: {session} {f'T-{item_id}' if item_id is not None else 'wake'} {decision}")

    def _confirmed(self, session: str, item_id: int | None, how: str, detail: str = "") -> None:
        """A line proved sent by `how` (`RECEIPTS`), kept for `flush` to store as its receipt."""
        if item_id is not None:
            with self._holds_lock:
                self._receipts[item_id] = how
        self._log(session, item_id, f"confirmed by {'a ' if how == 'turn' else ''}{how}{detail}")

    def _mark(self, item_id: int | None, column: str) -> None:
        """Write one step of a line's trail (§ SUBMITTED): `typed_at` once, `entered_at` at every Enter, a message's
        before the Enter too (§ A MESSAGE YIELDS, FOLLOWS AND ASKS AGAIN)."""
        if item_id is None:
            return
        keep = " AND typed_at IS NULL" if column == "typed_at" else ""
        with self.db.write() as conn:
            conn.execute(f"UPDATE typed_queue SET {column} = ? WHERE id = ?{keep}", (self._clock(), item_id))

    def _type(self, session: str, cli: str, text: str, item_id: int | None, *, message: bool = False) -> str | None:
        """Type and submit one line: the injected `send`, else this typist's own tmux, logging the keys
        and each Enter and remembering that an Enter followed a sighting."""
        if self._send is not None:
            with self._claim_lock:
                if self._settled_by_hook(item_id):
                    return None  # the hook settled it after the claim: no key goes in
            result = self._send(session, cli, text)
            if result is None and item_id is not None:
                with self._holds_lock:
                    self._receipts.setdefault(item_id, "sent")
            return result

        def typed() -> None:
            self._mark(item_id, "typed_at")
            self._log(session, item_id, "typed")

        def pressed(count: int) -> None:
            if item_id is not None:
                with self._holds_lock:
                    self._pressed.add(item_id)
                self._mark(item_id, "entered_at")
            self._log(session, item_id, f"Enter {count}")

        return type_line(
            session,
            cli,
            text,
            run=self._run,
            capture=self._capture,
            sleep=self._sleep,
            on_typed=typed,
            on_enter=pressed,
            settled=lambda: self._settled_by_hook(item_id),
            keys_lock=self._claim_lock,
            before_enter=partial(self._mark, item_id, "entered_at") if message else None,
        )

    def _submit_again(self, session: str, cli: str | None, text: str, item_id: int, *, message: bool) -> bool:
        if self._resubmit is not None:
            return self._resubmit(session, cli, text)

        def pressed(count: int) -> None:
            with self._holds_lock:
                self._pressed.add(item_id)
            self._mark(item_id, "entered_at")
            self._log(session, item_id, f"Enter {count}")

        return submit(
            session,
            cli,
            text,
            capture=self._capture,
            enter=lambda name: self._run(["tmux", "send-keys", "-t", f"={name}:", "Enter"]),
            sleep=self._sleep,
            on_enter=pressed,
            settled=lambda: self._settled_by_hook(item_id),
            before_enter=partial(self._mark, item_id, "entered_at") if message else None,
        )

    def _settled_by_hook(self, item_id: int | None) -> bool:
        with self._holds_lock:
            return item_id is not None and item_id in self._hook_settled

    def try_now(
        self,
        session: str,
        cli: str | None,
        state: object,
        text: str,
        *,
        first_brief: bool = False,
        on_background: bool = False,
        item_id: int | None = None,
    ) -> str | None:
        """Type it now if safe. None on success, else why it waited (nothing is queued); `UNSUBMITTED`
        means the keys went in, so the caller must never type the line again."""
        return self._try_on(
            self._capture(session),
            session,
            cli,
            state,
            text,
            first_brief=first_brief,
            on_background=on_background,
            item_id=item_id,
        )

    def _try_on(
        self,
        pane: str | None,
        session: str,
        cli: str | None,
        state: object,
        text: str,
        *,
        first_brief: bool,
        on_background: bool,
        item_id: int | None,
        message: bool = False,
    ) -> str | None:
        """`try_now` on a pane already captured."""
        hold = decide_typing(cli, state, pane, first_brief=first_brief, on_background=on_background)
        if hold is not None:
            return hold
        result = self._type(session, cli or "claude", one_line(text), item_id, message=message)
        if result is None and not self._settled_by_hook(item_id) and (item_id is None or self._send is None):
            self._confirmed(session, item_id, "screen")
        elif result == KEYS_REFUSED:
            self._log(session, item_id, "keys refused")
        return result

    def _retry_submit(
        self, session: str, cli: str | None, state: object, text: str, *, on_background: bool, item_id: int, message: bool
    ) -> str | None:
        """A line already typed and left in the input: never type it again. Done once a turn has run
        since (nobody can send past our line without sending it; Codex goes on by itself, so there the
        input is asked too: § CODEX'S COMPOSER), or the input is clear after our Enter; one more
        bounded submit while it still sits there, on a sighting only (§ SUBMITTED)."""
        background = on_background and state == "background"
        with self._holds_lock:
            pressed = item_id in self._pressed
        pane = self._capture(session) if background or state not in TURN_STATES or cli == "codex" else None
        if state in TURN_STATES and not background:
            if cli == "codex" and not _turn_took_it(text, pane, pressed=pressed):
                return UNSUBMITTED
            self._confirmed(session, item_id, "turn", f" ({state})")
            return None
        if background:
            screen = plain(pane or "")
            if WORKING_MARKER in screen.lower() or not _background_composer(cli, screen):
                return UNSUBMITTED
        if pressed and submitted(cli, pane, text):
            self._confirmed(session, item_id, "screen")
            return None
        if still_drafted(cli, text, pane):
            if self._submit_again(session, cli, text, item_id, message=message):
                if not self._settled_by_hook(item_id):
                    self._confirmed(session, item_id, "screen" if self._resubmit is None else "sent")
                return None
            return UNSUBMITTED
        return UNSUBMITTED if pressed else TYPED_UNSEEN

    def note_prompt(self, session: str, prompt: object) -> int | None:
        """The `UserPromptSubmit` hook's prompt (§ SUBMITTED): a prompt that starts with the rack marker
        of the oldest line waiting for `session`, and repeats that line, settles it as delivered. Only
        that line can be in the input, because a held line holds the ones behind it. The text is
        checked too, because every tell to one step carries the same marker: a late hook for the line
        before must not settle the one being typed now. A message is known wherever it stands (§ A MESSAGE
        YIELDS, FOLLOWS AND ASKS AGAIN), and through the wrapper that Claude Code puts round a long paste. A line
        someone else typed settles the same way, so it is never typed again. The id settled, or None."""
        from tldrack.ledger.relay import prompt_body  # here: relay.py reads this module's tags as it loads

        said = prompt if isinstance(prompt, str) else ""
        wrapped = rack_marker(said) is None
        said = prompt_body(said) if wrapped else said
        marker = rack_marker(said)
        if marker is None:
            return None
        known = (
            i
            for at, i in enumerate(self._in_turn(self.pending(session)))
            if i["kind"] == MESSAGE_KIND or (at == 0 and not wrapped)
        )
        item = next((i for i in known if rack_marker(i["text"]) == marker and _same_line(i["text"], said)), None)
        if item is None:
            return None
        with self._claim_lock:
            with self._holds_lock:
                typing = item["id"] in self._typing
            if not self._settle(item["id"], "delivered_at", self._clock(), receipt="hook"):
                return None
            if typing:
                with self._holds_lock:
                    self._hook_settled.add(item["id"])
        self._log(session, item["id"], "confirmed by hook")
        return int(item["id"])

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """One write transaction no flush claim, hook settle or drop interleaves with (§ QUEUED): the
        claim lock, then the database's. A caller that queues, drops and records in one step (lead/tells.py)
        passes its connection to the `conn=` of each call here."""
        with self._claim_lock:
            self._on_commit = []
            try:
                with self.db.write() as conn:
                    yield conn
                for forget in self._on_commit:  # memory follows the database only once it committed
                    forget()
            finally:
                self._on_commit = []

    def _forget(self, ids: list[int]) -> None:
        """What this typist remembers of lines just dropped: their holds and their place in the input."""
        with self._holds_lock:
            for i in ids:
                self._holds.pop(i, None)
                self._unsubmitted.discard(i)
                self._pressed.discard(i)
                self._receipts.pop(i, None)

    def _insert(
        self,
        conn: sqlite3.Connection,
        session: str,
        lineage: str | None,
        kind: str,
        text: str,
        dropped: str | None,
        *,
        after: int | None = None,
        keep: bool = False,
    ) -> int:
        cur = conn.execute(
            "INSERT INTO typed_queue (session, lineage, kind, text, queued_at, dropped, after, keep) VALUES (?,?,?,?,?,?,?,?)",
            (session, lineage, kind, one_line(text), self._clock(), dropped, after, int(keep)),
        )
        return int(cur.lastrowid)

    def queue(
        self,
        session: str,
        lineage: str | None,
        kind: str,
        text: str,
        *,
        after: int | None = None,
        keep: bool = False,
        conn: sqlite3.Connection | None = None,
    ) -> int:
        """`lineage` None queues the line unpinned: it waits for `pin` (§ QUEUED). `after` binds it behind that
        line, and `keep` exempts it from every age limit (§ BOUND AND KEPT). A message takes none of the three: its
        target is proven when it is sent, and an unpinned or kept line is a LEAD's to bind (lead/service.py `_bind_lines`)."""
        if kind == MESSAGE_KIND and (not lineage or after is not None or keep):
            raise ValueError("a message is pinned to its target, and neither bound nor kept")
        if conn is not None:
            return self._insert(conn, session, lineage, kind, text, None, after=after, keep=keep)
        with self.db.write() as own:
            return self._insert(own, session, lineage, kind, text, None, after=after, keep=keep)

    def refuse(self, session: str, kind: str, text: str, reason: str, *, conn: sqlite3.Connection | None = None) -> int:
        """An id for a line refused before it was queued (§ QUEUED): a row born dropped, never listed."""
        if conn is not None:
            return self._insert(conn, session, None, kind, text, reason)
        with self.db.write() as own:
            return self._insert(own, session, None, kind, text, reason)

    def line(self, item_id: int, *, conn: sqlite3.Connection | None = None) -> dict | None:
        """One line by its id, waiting or settled, with the `hold` the last flush gave it."""
        if conn is not None:
            row = conn.execute("SELECT * FROM typed_queue WHERE id = ?", (item_id,)).fetchone()
        else:
            with self.db.read() as own:
                row = own.execute("SELECT * FROM typed_queue WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            return None
        with self._holds_lock:
            return {**dict(row), "hold": self._holds.get(item_id)}

    def pin(self, session: str, lineage: str, *, conn: sqlite3.Connection | None = None) -> int:
        """Pin every waiting unpinned line for `session` to the agent its owner has proven is the one. `conn`: the
        owner's transaction, in which it read that proof, so no new spawn lands between the proof and the pin."""
        if conn is None:
            with self.db.write() as own:
                return self.pin(session, lineage, conn=own)
        cur = conn.execute(
            "UPDATE typed_queue SET lineage = ? WHERE session = ? AND lineage IS NULL AND delivered_at IS NULL AND dropped IS NULL",
            (lineage, session),
        )
        return int(cur.rowcount)

    def last_line(self, session: str, kind: str, *, conn: sqlite3.Connection | None = None) -> dict | None:
        """The newest line of `kind` ever queued for `session`, whatever became of it: a spawn's brief, which a line
        bound to that spawn follows (§ BOUND AND KEPT)."""
        sql = "SELECT * FROM typed_queue WHERE session = ? AND kind = ? ORDER BY id DESC LIMIT 1"
        if conn is not None:
            row = conn.execute(sql, (session, kind)).fetchone()
        else:
            with self.db.read() as own:
                row = own.execute(sql, (session, kind)).fetchone()
        return dict(row) if row is not None else None

    def drop_pending(
        self,
        session: str,
        reason: str,
        *,
        kinds: Collection[str] | None = None,
        unpinned_only: bool = False,
        typed_too: bool = False,
        conn: sqlite3.Connection | None = None,
    ) -> int:
        """Drop the waiting lines for `session` (of these `kinds`, or only the unpinned ones), except one a
        flush is typing or one in the input, this bridge's or one before a restart (`typed_at`, § QUEUED).
        `typed_too`, as `drop`'s: the owner knows the pane is gone, so a typed line goes too. `conn` is a
        `transaction`'s; what this typist remembers of the dropped lines goes only once it commits. How many went."""
        return len(self.drop_waiting(session, reason, kinds=kinds, unpinned_only=unpinned_only, typed_too=typed_too, conn=conn))

    def drop_waiting(
        self,
        session: str,
        reason: str,
        *,
        kinds: Collection[str] | None = None,
        unpinned_only: bool = False,
        typed_too: bool = False,
        conn: sqlite3.Connection | None = None,
    ) -> list[int]:
        """`drop_pending`, answering the ids it dropped, so their owner can say which ones went."""
        where, args = "session = ?", [session]
        if kinds is not None:
            where += f" AND kind IN ({','.join('?' * len(kinds))})"
            args += kinds
        if unpinned_only:
            where += " AND lineage IS NULL"
        return self._drop_where(where, args, reason, typed_too=typed_too, conn=conn)

    def drop_kind(
        self, kind: str, reason: str, *, lineage: str | None = None, conn: sqlite3.Connection | None = None
    ) -> list[int]:
        """Drop every waiting line of `kind`, in any session or only those for the one with this `lineage`, and answer the
        ids: its owner takes the kind back (its switch went off). Never one being typed or in an input (§ QUEUED)."""
        where, args = "kind = ?", [kind]
        if lineage is not None:
            where += " AND lineage = ?"
            args.append(lineage)
        return self._drop_where(where, args, reason, typed_too=False, conn=conn)

    def _drop_where(
        self, where: str, args: list[str], reason: str, *, typed_too: bool, conn: sqlite3.Connection | None
    ) -> list[int]:
        """The waiting lines that `where` (this module's own words, never a caller's) finds, dropped."""
        if conn is None:
            with self.transaction() as own:
                return self._drop_where(where, args, reason, typed_too=typed_too, conn=own)
        sql = f"SELECT id FROM typed_queue WHERE {where} AND delivered_at IS NULL AND dropped IS NULL"
        if not typed_too:
            sql += " AND typed_at IS NULL"
        with self._holds_lock:
            busy = set(self._typing) if typed_too else self._typing | self._unsubmitted
        ids = [row["id"] for row in conn.execute(sql, args) if row["id"] not in busy]
        conn.executemany("UPDATE typed_queue SET dropped = ? WHERE id = ?", [(reason, i) for i in ids])
        self._on_commit.append(lambda: self._forget(ids))
        return ids

    def drop(
        self,
        item_id: int,
        reason: str,
        *,
        sessions: Collection[str] | None = None,
        kinds: Collection[str] | None = None,
        typed_too: bool = False,
    ) -> dict | None:
        """Drop ONE waiting line by its id, when it is for one of `sessions` and of one of `kinds` (None: any), so no
        owner takes back another's. The line, or None when no such line waits. A line already in the input is left:
        dropping it here would leave its text sitting in the worker's box with nobody pressing Enter or clearing it.
        Only its owner, knowing the pane it was typed into is gone, drops one of those (`typed_too`). A line a flush
        is typing right now is never dropped, `typed_too` or not: it may be arriving as this runs (§ QUEUED)."""
        with self.transaction() as conn:
            with self._holds_lock:
                busy = self._typing if typed_too else self._typing | self._unsubmitted
            if item_id in busy:
                return None
            row = conn.execute(
                "SELECT * FROM typed_queue WHERE id = ? AND delivered_at IS NULL AND dropped IS NULL", (item_id,)
            ).fetchone()
            if row is None or (sessions is not None and row["session"] not in sessions):
                return None
            if kinds is not None and row["kind"] not in kinds:
                return None
            if row["typed_at"] is not None and not typed_too:
                return None
            conn.execute("UPDATE typed_queue SET dropped = ? WHERE id = ?", (reason, item_id))
            self._on_commit.append(lambda: self._forget([item_id]))
        return dict(row)

    def move_waiting(
        self, old: str, new: str, lineage: str, *, kinds: Collection[str], conn: sqlite3.Connection | None = None
    ) -> list[int]:
        """The session with this `lineage` is called `new` now: its waiting lines of `kinds` move there, typed ones too,
        because the input went with the pane. A line for another agent that wore `old` stays. The ids moved."""
        if conn is None:
            with self.transaction() as own:
                return self.move_waiting(old, new, lineage, kinds=kinds, conn=own)
        found = conn.execute(
            f"SELECT id FROM typed_queue WHERE session = ? AND lineage = ? AND kind IN ({','.join('?' * len(kinds))}) "
            "AND delivered_at IS NULL AND dropped IS NULL",
            (old, lineage, *kinds),
        )
        ids = [int(row["id"]) for row in found]
        conn.executemany("UPDATE typed_queue SET session = ? WHERE id = ?", [(new, i) for i in ids])
        return ids

    def move_lineage(self, old: str, new: str, *, kinds: Collection[str], conn: sqlite3.Connection) -> None:
        """The session that wore `old` wears `new` now and is the same one: its waiting lines of `kinds` are for `new`.
        `conn` is a `transaction`'s, and the caller lets no flush run from the change of the stamp to this, or one would
        drop them as another agent's. A flush may still hold rows from before: `_was` tells it so."""
        conn.execute(
            f"UPDATE typed_queue SET lineage = ? WHERE lineage = ? AND kind IN ({','.join('?' * len(kinds))}) "
            "AND delivered_at IS NULL AND dropped IS NULL",
            (new, old, *kinds),
        )
        self._on_commit.append(lambda: self._was.update({new: old}))

    def erase(self, ids: Iterable[int], *, kind: str, conn: sqlite3.Connection) -> None:
        """Delete these settled lines of `kind`, whose owner keeps nothing of them any more: the text a line typed would
        otherwise stay here for good. A waiting one stays. An id is never given out again. `conn` is a `transaction`'s."""
        conn.executemany(
            "DELETE FROM typed_queue WHERE id = ? AND kind = ? AND (delivered_at IS NOT NULL OR dropped IS NOT NULL)",
            [(i, kind) for i in ids],
        )

    def typed(self, item: Mapping) -> bool:
        """Did keys of this waiting line go into the input (§ SUBMITTED)? Then it is never typed again, and
        never replaced: only its own Enter, or its owner's knowledge that the pane is gone, ends it."""
        with self._holds_lock:
            return item["id"] in self._unsubmitted or item["id"] in self._typing or item.get("typed_at") is not None

    def lines(self, ids: Iterable[int]) -> dict[int, dict]:
        """These queued lines by id, settled or not, each with its whole trail (§ SUBMITTED)."""
        wanted = sorted({int(i) for i in ids})
        if not wanted:
            return {}
        with self.db.read() as conn:
            rows = conn.execute(f"SELECT * FROM typed_queue WHERE id IN ({','.join('?' * len(wanted))})", wanted)
            return {int(r["id"]): dict(r) for r in rows}

    def take_dropped(self) -> list[dict]:
        """The lines `flush` dropped as stale or orphaned since the last call, each with the `hold` that kept it
        waiting and the `reason` it went. Handed over once: the owner tells whoever queued them."""
        with self._holds_lock:
            taken, self._dropped = self._dropped, []
        return taken

    def pending(self, session: str | None = None, *, kinds: Collection[str] | None = None) -> list[dict]:
        """Waiting lines (of these `kinds`), oldest first, which is not always the order they go in (`_in_turn`); each
        carries `hold`, why the last flush held it (None: not tried since this bridge started)."""
        sql = "SELECT * FROM typed_queue WHERE delivered_at IS NULL AND dropped IS NULL"
        args: list[str] = []
        if session is not None:
            sql += " AND session = ?"
            args.append(session)
        if kinds is not None:
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            args += kinds
        with self.db.read() as conn:
            rows = [dict(r) for r in conn.execute(sql + " ORDER BY id", args)]
        with self._holds_lock:
            for row in rows:
                row["hold"] = self._holds.get(row["id"])
        return rows

    def _settle(self, item_id: int, column: str, value: object, *, receipt: str | None = None) -> bool:
        """Deliver (with what proved it, `RECEIPTS`) or drop one waiting line. False when it was settled
        already: the hook and a flush may both prove the same line, and the first one wins."""
        with self.db.write() as conn:
            changed = conn.execute(
                f"UPDATE typed_queue SET {column} = ?, receipt = ? WHERE id = ? AND delivered_at IS NULL AND dropped IS NULL",
                (value, receipt, item_id),
            ).rowcount
        with self._holds_lock:
            self._holds.pop(item_id, None)
            self._unsubmitted.discard(item_id)
            self._pressed.discard(item_id)
            self._receipts.pop(item_id, None)
        return bool(changed)

    def _adopt(
        self,
        session: str,
        cli: str | None,
        state: object,
        item: Mapping,
        pane: str | None,
        first_brief: bool,
        on_background: bool,
    ) -> bool:
        """A waiting line this typist never typed, already in the input by its own text: a bridge
        before a restart typed it, and nothing in memory says so. Adopted, it is never typed again and
        takes the retry, which enters it on that sighting. Only where a line could be typed at all
        (`decide_typing` holds for the draft alone), and only on a text match (`ours_in_input`)."""
        if decide_typing(cli, state, pane, first_brief=first_brief, on_background=on_background) not in DRAFT_HOLDS:
            return False
        if not ours_in_input(cli, item["text"], pane):
            return False
        with self._holds_lock:
            self._unsubmitted.add(item["id"])
        self._log(session, item["id"], "adopted from the input box")
        return True

    def _may_be_in_input(self, session: str, cli: str | None, text: str) -> bool:
        """Is this message, which no bridge wrote down as typed, in the input all the same? Yes where the pane cannot be read."""
        pane = self._capture(session)
        return pane is None or ours_in_input(cli, text, pane)

    def _claim(self, item_id: int) -> bool:
        """Mark one line as being typed by this flush, if it is still waiting."""
        with self._claim_lock:
            with self.db.read() as conn:
                row = conn.execute(
                    "SELECT 1 FROM typed_queue WHERE id = ? AND delivered_at IS NULL AND dropped IS NULL", (item_id,)
                ).fetchone()
            if row is None:
                return False
            with self._holds_lock:
                self._typing.add(item_id)
            return True

    def _held(self, session: str, item_id: int, reason: str) -> None:
        with self._holds_lock:
            before = self._holds.get(item_id)
            self._holds[item_id] = reason
        if reason != before:  # a hold is a decision once, not once a tick
            self._log(session, item_id, f"held: {reason}")
            with self.db.write() as conn:  # the trail (§ SUBMITTED): since when it waits for THIS reason
                conn.execute(
                    "UPDATE typed_queue SET last_hold = ?, held_at = CASE WHEN last_hold IS ? THEN held_at ELSE ? END "
                    "WHERE id = ?",
                    (reason, reason, self._clock(), item_id),
                )

    def _in_turn(self, waiting: Iterable[dict]) -> list[dict]:
        """The order lines go in: oldest first, each message behind every other owner's line unless its keys are in the
        input (§ A MESSAGE YIELDS, FOLLOWS AND ASKS AGAIN)."""
        return sorted(waiting, key=lambda item: (item["kind"] == MESSAGE_KIND and not self.typed(item), item["id"]))

    def _follow(self, waiting: list[dict], rows: Mapping[str, Mapping]) -> list[dict]:
        """`waiting`, each message that is not at home moved to the one live session that wears its lineage. With none, or
        two (a copied stamp names nobody), it stays, and waits or is dropped as its name says."""
        homes: dict[str, list[str]] = {}
        for session, row in rows.items():
            lineage = (row.get("lineage") or {}).get("id")
            if row.get("live") and lineage:
                homes.setdefault(lineage, []).append(session)
        for item in waiting:
            at = homes.get(item["lineage"] or "", [])
            if item["kind"] != MESSAGE_KIND or len(at) != 1 or item["session"] == at[0]:
                continue
            if self.move_waiting(item["session"], at[0], item["lineage"], kinds=(MESSAGE_KIND,)):
                self._log(at[0], item["id"], f"followed its session from {item['session']}")
            item["session"] = at[0]  # moved here, or with another line of the same target just now
        return waiting

    def flush(
        self, rows: Mapping[str, Mapping], cli_of: Callable[[Mapping], str | None], *, only: str | None = None
    ) -> list[dict]:
        """Deliver what is safe now: at most ONE line per session per call, in their turn (`_in_turn`), and never past
        a held one. `rows` maps a session name to its live snapshot row. `only`: the lines of that session and no other.
        Returns the lines typed."""
        now = self._clock()
        typed: list[dict] = []
        done_sessions: set[str] = set()  # typed to, or held, this pass
        drafted: set[str] = set()  # held this pass where the input may hold a message that yielded
        waiting = self._in_turn(self._follow(self.pending(), rows))
        if only is not None:
            waiting = [item for item in waiting if item["session"] == only]
        follows = self.lines(item["after"] for item in waiting if item["after"] is not None)  # § BOUND AND KEPT
        for item in waiting:
            session = item["session"]
            message = item["kind"] == MESSAGE_KIND
            behind = session in done_sessions
            if behind and not message:
                continue
            row = rows.get(session)
            drop = None
            overdue = False  # a message too old to be typed, and maybe in the input already
            age = now - item["queued_at"]
            with self._holds_lock:
                if item["typed_at"] is not None:  # typed before a restart (§ SUBMITTED): never typed again
                    self._unsubmitted.add(item["id"])
                if item["entered_at"] is not None:
                    self._pressed.add(item["id"])
                in_input = item["id"] in self._unsubmitted
                last_hold = self._holds.get(item["id"])
            first = follows.get(item["after"]) if item["after"] is not None else None
            if item["after"] is not None and (first is None or first["dropped"] is not None):
                drop = f"{ORPHANED} (T-{item['after']}: {(first or {}).get('dropped') or 'gone'})"
            elif item["keep"]:
                pass  # kept until delivered: no age limit ends it (§ BOUND AND KEPT)
            elif age > MAX_AGE_SECONDS:
                drop = "expired"
            elif age > STALE_SECONDS.get(item["kind"], MAX_AGE_SECONDS) and not in_input:
                drop = STALE
            wears = (row.get("lineage") or {}).get("id") if row is not None else None
            before = message and wears is not None and self._was.get(item["lineage"]) == wears
            if drop in (None, STALE) and row is not None and item["lineage"] and wears != item["lineage"] and not before:
                drop = drop or "name reused"
            elif drop == STALE and message and row is not None and row.get("live"):
                overdue = self._may_be_in_input(session, cli_of(row), item["text"])
                drop = None if overdue else STALE
            if drop is not None:
                settled = self._settle(item["id"], "dropped", drop)
                if settled:
                    self._log(session, item["id"], f"dropped: {drop}")
                if (drop == STALE and not message) or (settled and drop.startswith(ORPHANED)):
                    with self._holds_lock:
                        self._dropped.append({**item, "hold": last_hold, "age": age, "reason": drop})
                continue
            if behind and session not in drafted:
                self._held(session, item["id"], BEHIND)
                continue
            done_sessions.add(session)
            if before:
                self._held(session, item["id"], RELINEAGED)
                continue
            if not item["lineage"]:
                self._held(session, item["id"], "the worker is not proven yet")
                continue
            if first is not None and first["delivered_at"] is None:
                self._held(session, item["id"], f"it follows T-{item['after']}, which has not arrived")
                continue
            if row is None or not row.get("live"):
                self._held(session, item["id"], "the session is not live")
                continue
            if not self._claim(item["id"]):
                continue  # the hook settled it since this pass listed it
            try:
                arrived = self._deliver(session, row, item, cli_of, now, adopt_only=behind, overdue=overdue)
                if arrived:
                    typed.append(item)
                elif arrived is None and not behind:
                    done_sessions.discard(session)  # it is gone and typed nothing: the next line has its turn
            finally:
                # Claimed until it is settled or held, never between: a drop in that gap would take a line
                # that just arrived (§ QUEUED).
                with self._holds_lock:
                    self._typing.discard(item["id"])
                    self._hook_settled.discard(item["id"])
                    if self._holds.get(item["id"]) in DRAFT_HOLDS or row.get("state") == "background":
                        drafted.add(session)
        return typed

    def _deliver(
        self,
        session: str,
        row: Mapping,
        item: Mapping,
        cli_of: Callable[[Mapping], str | None],
        now: float,
        *,
        adopt_only: bool = False,
        overdue: bool = False,
    ) -> bool | None:
        """`flush`'s turn at one claimed line: True when it arrived (typed, or settled by the hook while
        this was still submitting it), False when it is held with why, None when it was dropped. `adopt_only`: a
        message behind a line that waits while the input may hold the message, which goes only if it does. `overdue`: the
        same of one that is stale, which is dropped once its input reads empty."""
        with self._holds_lock:
            typed_before = item["id"] in self._unsubmitted
        cli, state, text = cli_of(row), row.get("state"), item["text"]
        first_brief, on_background = item["kind"] == FIRST_BRIEF_KIND, item["kind"] in BACKGROUND_KINDS
        message = item["kind"] == MESSAGE_KIND
        pane = None if typed_before else self._capture(session)
        if not typed_before and self._adopt(session, cli, state, item, pane, first_brief, on_background):
            typed_before = True
        if typed_before:
            hold = self._retry_submit(session, cli, state, text, on_background=on_background, item_id=item["id"], message=message)
        elif adopt_only:
            hold = BEHIND
        else:
            hold = decide_typing(cli, state, pane, first_brief=first_brief, on_background=on_background)
            if hold is None and overdue:
                return self._dropped_in_flush(item, STALE)
            ruling = self._ruling(item, row) if hold is None else None
            if ruling is not None and ruling.drop:
                return self._dropped_in_flush(item, ruling.reason)
            if ruling is not None:
                hold = ruling.reason
            elif hold is None:
                if item["kind"] in self._guards:  # it took a moment to ask: somebody may have begun to type since
                    pane = self._capture(session)
                hold = self._try_on(
                    pane,
                    session,
                    cli,
                    state,
                    text,
                    first_brief=first_brief,
                    on_background=on_background,
                    item_id=item["id"],
                    message=message,
                )
        if self._settled_by_hook(item["id"]):
            return True  # the hook settled it while this flush was still submitting it
        if hold is not None:
            if hold == TYPED_UNSEEN and self._gone(session, cli, state, item, now):
                return self._dropped_in_flush(item, GONE)
            if hold in (UNSUBMITTED, TYPED_UNSEEN):
                with self._holds_lock:
                    self._unsubmitted.add(item["id"])
                self._mark(item["id"], "typed_at")
            self._held(session, item["id"], hold)
            return False
        with self._holds_lock:
            receipt = self._receipts.get(item["id"], "screen")
        self._settle(item["id"], "delivered_at", now, receipt=receipt)
        return True

    def _dropped_in_flush(self, item: Mapping, reason: str) -> bool | None:
        """Drop the line this flush has claimed: None, as `_deliver` says it, or True when its hook settled it first."""
        if not self._settle(item["id"], "dropped", reason):
            return True
        self._log(item["session"], item["id"], f"dropped: {reason}")
        return None

    def _gone(self, session: str, cli: str | None, state: object, item: Mapping, now: float) -> bool:
        """Was this message typed, never entered, and is the input empty of it since (§ A MESSAGE YIELDS, FOLLOWS AND ASKS
        AGAIN)? `decide_typing` lets a line go only into an input that reads empty."""
        if item["kind"] != MESSAGE_KIND or item["typed_at"] is None or now - item["typed_at"] < GONE_SECONDS:
            return False
        return decide_typing(cli, state, self._capture(session), on_background=True) is None
