"""Does a reply leave planned work open? Laya adds ⚠️ to the rack's reply mark, or ✅ in its place.

The rack's reply mark records an unread turn, never task completion. Some turns plan phases
A, B and C, ship A and B, and hand off with C never started. This
module asks Laya, on this Mac, whether the closing message leaves asked-for or promised work
open. No per-call cloud charge, private, sub-second, and it never spends Claude quota on a classifier's job.

── The question and its owner ──────────────────────────────────────────────
`OPEN_WORK_QUESTION` is THE wording: the bridge asks it, and `laya-lab golden agent-open-work`
scores it against the golden cases in `lab/golden/`. Edit the text, or what `decide_state`
builds → bump `QUESTION_VERSION` and re-run the golden suite; `tests/test_open_work.py` pins both.

The coordinator asks a sibling question over one hand-off LINE (`coordinator/laya_rank.py`).
Plugins cannot import the core, so the two stay separate. The served version judges the closing
message alone; version 3 (`decide_state`, measured as a challenger) also reads the request that
opened the turn, and version 4 (a challenger too) the turn's runtime facts between the two
(`fit_facts`). Versions 5 and 6 are 3 with a long closing read from its own first words, at one
and two windows (`STATE_SPECS` owns why 2 to 4 never did). None of them certifies that a research
decision is settled.

The bridge reads a finished turn ONCE, as a `TurnReading` (its closing, its request, its facts),
and builds the state when it asks: at the version the served checkpoint was trained at, which the
plugin's `/status` names (`served_version`). `QUESTION_VERSION` is what everything else is asked.

── Three bands, two cuts ────────────────────────────────────────────────────
One p, two cuts: p ≥ the OPEN cut → ⚠️ (work open); p < the DONE cut → ✅ (the work looks done);
between them the row keeps its plain reply mark 💬, because "not sure it is open" is not "done".
The bands are asymmetric on purpose. A false ✅ invites a kill with planned work still open, so
the DONE cut sits well below the OPEN one (`DONE_AT` owns the measurement); a missed ✅ only costs
a glance at the pane. The operator grades both marks on the REVIEW deck's RECENT list,
and those answers feed both cuts' sweeps.

── An answer to read ───────────────────────────────────────────────────────
A turn that ANSWERS a question is done by the question above: the agent owes nothing, so the row
draws ✅. But the operator still owes the answer a read, and ✅ alone says "nothing to look at".
So a ✅ whose turn was opened by a question carries a second, separate signal: `answer_to_read`.
The rack draws it as 📖 in the ✅'s place (`ui/src/config/terminal-status-flags.ts`), and once the
pane is opened as ☑️📖 (✅📖 on a row still reply-ready): `answer_read`. The read is the operator's
act, so the 📖 that called for it stays beside the check as a record that the turn was an answer;
until 2026-11-26 it vanished into a plain ☑️ on the click that read it.
LAYA REVIEW's list draws the same 📖 on a ✅ the operator asked for, from the joined turn's `asked`
(`ledger/reader.py` `turn_asked`), and keeps it after the read: that list records what a turn was.
The mark is not a band; Laya's question, cuts and golden set do not move. The operator's grade of it
IS a label: 📖 READ on LAYA REVIEW records DONE with `needs: read`, the four-way challenger's fourth
class (schemas/src/laya-review.ts `REVIEW_NEEDS` owns why).
  · The rule (`asks_question`): the prompt that opened the turn (`turn_request`) is a question,
    its last non-empty line ending in `?` (the `ends_on_question` rule the landing trace already
    applies to the closing). A turn a hook, a task or a child woke has no prompt: no mark.
    A Codex turn's prompt is read from its rollout (`typed_request`); until 2026-12-05 it had
    none, so a Codex ✅ could never carry the mark.
  · The rule reads punctuation, not intent. "Explain why the cache misses." asks for an answer and
    has no `?`; "Can you fix the parser?" asks for work and has one. On the operator's own grades
    (2026-12-05) it caught 1 of 5 READ turns. So Laya is asked the prompt's intent too
    (`INTENT_QUESTION`, its own ledger surface `INTENT_SURFACE`), on the BASE model (`INTENT_MODEL`
    owns why). The answer rides the verdict as `asked_p`. `INTENT_MODE` says what it decides: in `shadow` nothing
    (the rule still draws the mark), in `live` the mark (`turn_asked`), with the rule as the
    fallback when Laya gave no answer. `laya-lab intent-bench` owns the measurement that moves it.
  · Only on ✅. An open verdict's ⚠️ already asks for a look; 💬 is already an unread reply.
  · It clears like a parked ⚠️ (attention.py § 3): a busy turn voids the verdict and the mark with
    it, and the operator opening that session's pane posts `POST /open-work/read`, which stamps
    the verdict `read`. Both stamps ride the kept copy (verdicts.py), so a restart neither drops
    an unread answer nor brings back a read one.

── How a verdict reaches a row ─────────────────────────────────────────────
A `Stop` hook opens a turn token on the store and submits the turn here. One worker thread asks
Laya; per session only the LATEST turn is kept, so a burst of Stops costs one decision. The
verdict is written back compare-and-set on that token (`StatusStore.set_open_work`), so a prompt
typed while Laya was thinking voids it instead of painting a stale ⚠️ on a busy row.

Laya is reached IN PROCESS through the mounted `laya` plugin object — the same `/decide` and
`/status` handlers an HTTP caller hits, without a loopback round trip. No plugin, Laya not
installed, or a refusal → no verdict, and the row keeps its ordinary reply mark. Silence, never an error: a
operator who never enabled Laya should not read about it on every turn.

── The ledger ──────────────────────────────────────────────────────────────
Every `/decide` is tagged `agent_open_work` with the session as its `subject` and the hook's
conversation id as its `conversation`, so the plugin's decision ledger keeps the closing text for
the REVIEW deck (what `conversation` is for: owned
by schemas/src/decide.ts `LAYA_LEDGER_CONVERSATION` — see the note there). `OpenWorkReactions` then
tells it what became of each ⚠️ the rack SHOWED: `shown`, then `dismissed` (the operator said no) or
`expired` (a new turn, a kill), with `accepted` between when the operator said the work IS open.
Telemetry only: a ledger that is off, absent or refusing never costs the operator the ⚠️.

── The operator's grade ─────────────────────────────────────────────────────
The ⚠️'s menu on the rack is also a grading door: ✗ NOT OPEN (`/open-work/dismiss`) and ✓ STILL
OPEN (`/open-work/confirm`) each record the operator's answer to THAT verdict as a label, through the
plugin's in-process `rack_grade` (`grade_verdict`). A reaction counts presses; the label is what
precision, the sweeps and a retrain read. What it records and why it is a flip or an agree: owned
by plugins/laya/laya_bridge/review.py `rack` — see the note there. ⏸ NOT NOW grades nothing.
The press's own HTTP headers go with it (`rack_grader`), and the plugin decides from them whether
this caller may write a label: owned by plugins/laya/laya_bridge/plugin.py — see the note there.

── The operator's label ────────────────────────────────────────────────────
A grade given anywhere else (the LAYA REVIEW deck, its RECENT list, the phone) is the operator overruling
Laya on that turn, so the row drawing Laya's mark for it must follow. Until 2026-11-26 it did not: a ✅ the
operator flipped to OPEN on the deck stayed ✅ on the rack until the next turn end. The plugin reports every
label write, per decision (plugins/laya/laya_bridge/review.py `label_changes`; the door: `watch_labels`),
and the row still holding that `decision_id` takes the label as its verdict's `operator` (`label_change`,
`StatusStore.label_open_work`), in the kept copy too (verdicts.py), so a restart keeps the correction.
  · The label decides the band, Laya's p stays as the record: OPEN → ⚠️; DONE → ✅; DONE + `read` → 📖
    until that pane is opened (§ An answer to read). A bare DONE is the operator saying nothing is owed a
    read, so it draws ✅ even on a turn a question opened. `open_work_p` is still Laya's.
  · A label that no longer stands (an undo, a SKIP) takes the override back: Laya's own band returns.
  · A labelled ⚠️ is a graded one (`open_work_graded`): its menu stops offering ✓ STILL OPEN.
  · Only the verdict ON the row moves. A label of an older turn finds no row holding its decision; nothing
    is painted from it, and a new verdict on the same text is Laya's again.
  · Not a reaction: the ledger's ⚠️ telemetry (`OpenWorkReactions`) records what the rack showed, and the
    label is already recorded where the plugin keeps labels.

── The landing record ──────────────────────────────────────────────────────
Where a verdict LANDED is known only after `/decide` answered: its class (held, new, repeat,
retired; attention.py), the audience (`held`: background, children or free), what was still
running and the turn's trace. So it is never a tag field: main.py builds it with `landing_body`,
from the `decision_id` this module threads through the verdict, and `post_landing` sends it to the
plugin's `/landing`. Why a sidecar and what reads it: owned by
plugins/laya/laya_bridge/landing.py — see the note there.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, TypeGuard

from tldrack.codex_closing import CodexTurn
from tldrack.ledger import claude_fold
from tldrack.ledger.relay import rack_tag
from tldrack.profiles import AGENT_SESSION_ID_RE
from tldrack.transcript import Closing, _is_turn_start, closing_of, ends_on_question

#: Bump on ANY wording change to `OPEN_WORK_QUESTION` or to what `decide_state` builds; the golden
#: report records it. 2: long hand-offs fitted to Laya's window keeping their end (`fit_hand_off`).
#: 3 (built, not served): the turn's request ahead of the closing (`decide_state`).
#: 4 (built, not served): the request, then one line of the turn's runtime facts, then the closing.
#: 5 (built, not served): v3 whose long closing is fitted from the message's OWN opening (`fit_closing`).
#: 6 (built, not served): v5 at twice the window (`STATE_SPECS`).
QUESTION_VERSION = 2

OPEN_WORK_QUESTION: dict[str, Any] = {
    "type": "noul",
    # Short, positive, and over the hand-off ALONE: measured on the golden suite (base checkpoint),
    # the long version with a request field and an "answer no when…" exception list scored 0.28 —
    # anti-correlated — while this scores 0.75–0.78. The base model reads negated instructions
    # badly; the reflex exceptions are a fine-tune's job (laya-lab), not prose's.
    "instructions": ("Does this message say that some work is still not done, not started, blocked, or waiting on an answer?"),
}

#: How much worse a false ⚠️ is than a missed one: THE rule for where the cut sits (laya-lab's
#: sweep imports this constant; docs and READMEs point here). A false ⚠️ outlives the unread
#: state, so it costs about twice a missed one. The sweep picks the cut minimising
#: `FALSE_WARNING_COST·fp + fn`, ties to the higher cut. Of the three cuts measured 2026-10-16 for
#: the `FINE_TUNE_MODEL` checkpoint on held-out turn ends it picks 0.7: the lower cuts (0.6, 0.5)
#: catch a few more open turns and pay for it in false ⚠️. A RE-SWEEP over the finer grid
#: and operator labels may move it, and `/status.thresholds` then carries the result.
FALSE_WARNING_COST = 2.0

#: `noul` ≥ this → ⚠️, unless `/status.thresholds` carries a cut swept for the pinned fine-tune
#: (`open_work_cut`). Chosen by `FALSE_WARNING_COST`'s rule, and the golden suite's best cut too
#: (4 false of 16 deliberately hard done cases, 15 of 16 open). Re-sweep after every retrain
#: (laya-lab README).
OPEN_WORK_AT = 0.7

#: `noul` < this → ✅ (the work looks done), unless `/status.thresholds` carries a `done_at` swept
#: for the pinned fine-tune (`done_work_cut`). Never above the live OPEN cut. Measured 2026-10-30 on
#: the served checkpoint's golden reports (34 cases, 17 open): no OPEN case scored below 0.5, so 0.4
#: keeps a margin and still turns about a third of live turn ends into ✅. A false ✅ costs
#: `FALSE_DONE_COST` missed ones: the sweep's rule for this cut (laya-lab `heldout.py`).
DONE_AT = 0.4

#: How much worse a false ✅ (open work drawn as done) is than a missed one (done work left at 💬).
#: A false ✅ invites killing the session with its plan half-shipped; a missed one costs a glance.
FALSE_DONE_COST = 3.0

#: The laya-lab fine-tune this surface pins when one is registered (`fine_tune_name` convention,
#: owned by schemas/src/decide.ts).
FINE_TUNE_MODEL = "tldrack-agent-open-work"

#: The ledger surface every verdict is tagged with (`DECIDE_SURFACES`, schemas/src/decide.ts).
LEDGER_SURFACE = "agent_open_work"
#: Copies of `LAYA_LEDGER_SUBJECT` and `LAYA_DECISION_ID`: owned by schemas/src/decide.ts.
LEDGER_SUBJECT = re.compile(r"[A-Za-z0-9_.:#|-]{1,128}")
DECISION_ID = re.compile(r"[0-9]{8}T[0-9]{6}-[0-9a-f]{12}")
#: `model_id` is `laya-local/<name ≤64>@<version ≤64>` (decide.ts `is_laya_local_model_id`).
MAX_MODEL_ID_CHARS = 140

#: A cold Laya start is tens of seconds; past this the turn's verdict is simply skipped.
WARM_WAIT_SECONDS = 90
WARM_POLL_SECONDS = 1.0


#: The longest state, in characters, that clears Laya's 512-token window beside the question.
#: Measured 2026-10-30 on turn ends: many overflowed at full length, and Laya keeps the HEAD,
#: so the hand-off's last lines (where the unstarted work is named) were the part it never saw.
#: At 1,300 code-collapsed characters none of them still overflow.
STATE_MAX_CHARS = 1300
#: Of a long hand-off, the opening kept for context; the rest of the budget goes to its END.
STATE_HEAD_CHARS = 450
CODE_FENCE = re.compile(r"```[^\n]*\n.*?```", re.DOTALL)
CODE_PLACEHOLDER = "[code block]"
ELISION = " … "
#: v3: of `STATE_MAX_CHARS`, the most the request takes. Its HEAD is kept: a request names its ask
#: first, and what follows is usually pasted context. The closing gets the rest, so a v3 state is
#: never longer than a v2 one and clears the same window.
REQUEST_MAX_CHARS = 300
REQUEST_LABEL = "Request: "
REPLY_LABEL = "Reply: "
PART_BREAK = "\n\n"
WHITESPACE = re.compile(r"\s+")
#: The facts line's label (§ v4 below owns the line).
FACTS_LABEL = "Facts:"


@dataclass(frozen=True)
class StateSpec:
    """What one question version's state holds, and the window a checkpoint needs to be asked it."""

    #: The token window (the checkpoint's `max_len`). Laya keeps the HEAD of a state that overflows,
    #: so a version asked of a smaller window loses the end of the reply: `served_version` refuses it.
    max_len: int
    state_chars: int
    #: The most the request's head takes; 0 = the request is not read.
    request_chars: int = 0
    facts: bool = False
    #: A long closing is fitted from the message's own opening (`fit_closing`), not its tail's.
    opening: bool = False


#: Every question version `decide_state` builds: the served one, and the challengers the lab measures
#: against it (laya-lab `question-challenger`). 3 puts the turn's request ahead of the closing, 4
#: adds the turn's facts between them; each is served only once it beats 2 on held-out turn ends by
#: more than the interval (lab/README.md "Question v3", "Question v4").
#: 5 is 3 with the closing's TRUE opening: versions 2 to 4 fit a long closing from the 2,000-character
#: tail the tracker used to keep alone, so past that length their "opening" starts mid-message. They
#: stay as they are, because their checkpoints were trained on exactly those bytes.
#: 6 is 5 at a 1,024-token window: twice the characters for every part. Its own version, so a stored
#: `question_version` always says which bytes a state is.
STATE_SPECS: dict[int, StateSpec] = {
    2: StateSpec(512, STATE_MAX_CHARS),
    3: StateSpec(512, STATE_MAX_CHARS, REQUEST_MAX_CHARS),
    4: StateSpec(512, STATE_MAX_CHARS, REQUEST_MAX_CHARS, facts=True),
    5: StateSpec(512, STATE_MAX_CHARS, REQUEST_MAX_CHARS, opening=True),
    6: StateSpec(1024, 2 * STATE_MAX_CHARS, 2 * REQUEST_MAX_CHARS, opening=True),
}
STATE_VERSIONS = tuple(STATE_SPECS)


def decide_state(
    hand_off: str | Closing,
    request: str | None = None,
    *,
    facts: Mapping[str, object] | None = None,
    version: int = QUESTION_VERSION,
) -> str:
    """The state Laya judges — THE one builder, shared with the golden suite and laya-lab's training
    rows. Every caller passes the turn's request and facts when it has them, so a version change is
    this one function and the version it is asked for.

    `hand_off` is the closing message as the tracker holds it (`transcript.Closing`); a whole text is
    read through `closing_of`, so a test, a golden case and the lab take the path serving takes.

    v2: the closing message alone, fitted to Laya's window by `fit_hand_off`. v3: the request that
    opened the turn (its head, `fit_request`), then the closing fitted to what is left, keeping its
    end. A turn nobody typed (a hook, a finished task or a child woke it: `turn_request`) has no
    request, and its v3 state is its v2 state. v4: the request, then one `fit_facts` line, then the
    closing. A turn with no facts (no transcript: `turn_facts`) reads as its v3 state; one with no
    request, as its facts and then its closing. v5 and v6: v3's layout, the closing fitted by
    `fit_closing`. Every version fits in its `StateSpec.state_chars`."""
    spec = STATE_SPECS.get(version)
    if spec is None:
        raise ValueError(f"question version {version} has no state builder")
    closing = hand_off if isinstance(hand_off, Closing) else closing_of(hand_off)
    head = fit_request(request, spec.request_chars) if spec.request_chars and request else ""
    line = fit_facts(facts) if spec.facts else ""
    parts = ([REQUEST_LABEL + head] if head else []) + ([line] if line else [])
    prefix = PART_BREAK.join(parts) + PART_BREAK + REPLY_LABEL if parts else ""
    return prefix + fit_reply(closing, spec, spec.state_chars - len(prefix))


@dataclass(frozen=True)
class TurnReading:
    """A finished turn as the judge read it: its closing message, the request that opened it (None
    when nobody typed one) and its facts (None for a turn with no trace). What it reads as depends
    on the version it is asked at, so the judge carries this and the state is built once the served
    version is known (`ask_laya`)."""

    closing: Closing
    request: str | None = None
    facts: Mapping[str, object] | None = None
    codex: CodexTurn | None = None

    def state(self, version: int = QUESTION_VERSION) -> str:
        return decide_state(self.closing, self.request, facts=self.facts, version=version)

    def state_as(self, version: object) -> str | None:
        """The state at a version READ from a file or the wire; None for one no builder knows."""
        return self.state(version) if type(version) is int and version in STATE_SPECS else None


def fit_reply(closing: Closing, spec: StateSpec, max_chars: int) -> str:
    """The closing as a state of `spec` carries it, in `max_chars`."""
    return fit_closing(closing, max_chars) if spec.opening else fit_hand_off(closing.tail, max_chars)


def join_ends(opening: str, end: str, max_chars: int) -> str:
    """The start of `opening` and the end of `end` joined by `ELISION`, `max_chars` in all. The opening
    is `STATE_HEAD_CHARS` of a whole budget and shrinks with a smaller one (a request ahead of it)."""
    head = STATE_HEAD_CHARS * max_chars // STATE_MAX_CHARS
    tail = max_chars - head - len(ELISION)
    return opening[:head].rstrip() + ELISION + end[-tail:].lstrip()


def fit_hand_off(text: str, max_chars: int = STATE_MAX_CHARS) -> str:
    """`text` unchanged when it fits in `max_chars`; else its fenced code collapsed (pasted content,
    never status); else its opening and its end (`join_ends`)."""
    if len(text) <= max_chars:
        return text
    text = CODE_FENCE.sub(CODE_PLACEHOLDER, text)
    if len(text) <= max_chars:
        return text
    return join_ends(text, text, max_chars)


def fit_closing(closing: Closing, max_chars: int = STATE_MAX_CHARS) -> str:
    """A closing message fitted to `max_chars` from its OWN opening and its end: `fit_hand_off` of the
    whole message while the tracker still holds all of it, else the two ends it kept, each with its
    fenced code collapsed. Always marked with `ELISION` once the middle is gone."""
    whole = closing.whole()
    if whole is not None:
        return fit_hand_off(whole, max_chars)
    opening, end = (CODE_FENCE.sub(CODE_PLACEHOLDER, part) for part in (closing.opening, closing.tail))
    return join_ends(opening, end, max_chars)


@dataclass(frozen=True)
class StateParts:
    """A state read back into what `decide_state` built it from: THE one reader of a stored state."""

    request: str | None
    facts: str | None
    reply: str


def split_state(state: str, version: object) -> StateParts:
    """`state` as its parts. Pure. A version that reads no request, an unknown one, and a turn that
    had neither request nor facts are their reply alone. A request is one flattened line and a facts
    line is one line, so the first `Reply:` label after a blank line ends the prefix; a reply that
    itself opens with a label and holds another is the one text this misreads."""
    spec = STATE_SPECS.get(version) if isinstance(version, int) else None
    cut = state.find(PART_BREAK + REPLY_LABEL)
    if spec is None or not (spec.request_chars or spec.facts) or cut < 0:
        return StateParts(None, None, state)
    request = line = None
    for part in state[:cut].split(PART_BREAK):
        if part.startswith(REQUEST_LABEL) and request is None and line is None:
            request = part[len(REQUEST_LABEL) :]
        elif part.startswith(FACTS_LABEL) and line is None:
            line = part
        else:
            return StateParts(None, None, state)
    return StateParts(request, line, state[cut + len(PART_BREAK + REPLY_LABEL) :])


def state_spans(state: str, version: object) -> dict[str, list[int]]:
    """Where `split_state` finds each part of `state`, as `[start, end)` character offsets, request,
    facts, reply in that order and only the parts it holds: the decision row's `parts`. The laya
    plugin keeps no copy of `split_state`, so its review cards slice the stored state by these to show
    the request Laya read apart from the reply, and to look the reply up in the conversation."""
    parts = split_state(state, version)
    spans: dict[str, list[int]] = {}
    start = 0
    if parts.request is not None:
        start = len(REQUEST_LABEL)
        spans["request"] = [start, start + len(parts.request)]
        start += len(parts.request) + len(PART_BREAK)
    if parts.facts is not None:
        spans["facts"] = [start, start + len(parts.facts)]
    spans["reply"] = [len(state) - len(parts.reply), len(state)]
    return spans


def state_judges(state: str, closing: Closing, version: object) -> bool:
    """Was `state` built from `closing`? Pure. The reply is refitted to the budget the state's own
    prefix left it, so the request and the facts are never needed: what the ledger's link asks
    (`ledger/laya_links.py`). An unknown version is read as the closing alone."""
    spec = STATE_SPECS.get(version) if isinstance(version, int) else None
    spec = spec or STATE_SPECS[2]
    state = state.strip()
    reply = split_state(state, version).reply
    budget = spec.state_chars - (len(state) - len(reply))
    return bool(reply) and fit_reply(closing, spec, budget).strip() == reply


# ── v4: the turn's runtime facts ─────────────────────────────────────────────
# What the turn DID, from its transcript (transcript.py `fold_turn_trace`), stated as one short line
# between the request and the closing, so a closing that SAYS it is done is read beside what was
# actually run. The vocabulary is fixed and small, and each phrase states what happened rather than
# instructing: the base model reads negated instructions badly (the note on `OPEN_WORK_QUESTION`).
# Tests and edits always print, because "nothing was run or changed" is exactly the evidence against a
# claim of done work; a commit and a PR print only when they happened, because "no PR" on every
# research turn is wallpaper. Unknown stays unknown: a test run whose result said nothing is `tests ran`.

#: The facts a v4 state reads, as `TranscriptTracker.turn_trace` and laya-lab's facts sidecar both carry
#: them: booleans and one count, never a path or a command. `tests_passed` is None when unknown.
FACT_KEYS = ("ran_tests", "tests_passed", "edited_files", "made_commit", "opened_pr")
FACT_BREAK = ", "
#: The facts line's hard cap, taken out of the closing's budget (`decide_state`). The longest line the
#: vocabulary makes is about 60 characters; past the cap whole phrases drop from the end.
FACTS_MAX_CHARS = 80


def read_facts(found: object) -> dict[str, Any] | None:
    """A facts mapping checked at the boundary: every `FACT_KEYS` key with its type, or None. Pure. Other keys (a
    landing trace's `ended_on_question`) are dropped, so one reader takes a trace, a sidecar row and a golden case."""
    if not isinstance(found, Mapping):
        return None
    if not all(isinstance(found.get(key), bool) for key in ("ran_tests", "made_commit", "opened_pr")):
        return None
    count, passed = found.get("edited_files"), found.get("tests_passed")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        return None
    if not (passed is None or isinstance(passed, bool)) or (passed is not None and not found["ran_tests"]):
        return None
    return {key: found[key] for key in FACT_KEYS}


def turn_facts(trace: object) -> dict[str, Any] | None:
    """The facts of a turn's trace (`TranscriptTracker.turn_trace`), or None when there is none (an unbound session,
    a Codex turn). Pure."""
    return read_facts(trace)


def fact_phrases(facts: Mapping[str, Any]) -> list[str]:
    """Checked facts in the fixed vocabulary, in reading order (the section note owns the wording)."""
    if not facts["ran_tests"]:
        tests = "no tests ran"
    else:
        tests = {True: "tests passed", False: "tests failed", None: "tests ran"}[facts["tests_passed"]]
    count = facts["edited_files"]
    edits = "no files edited" if count == 0 else "1 file edited" if count == 1 else f"{count} files edited"
    return [tests, edits] + ["commit made"] * facts["made_commit"] + ["PR opened"] * facts["opened_pr"]


def fit_facts(facts: object, max_chars: int = FACTS_MAX_CHARS) -> str:
    """THE facts line a v4 state carries (`Facts: tests passed, 3 files edited, commit made`), at most `max_chars`
    (whole phrases drop from the end); "" when `facts` does not read (`read_facts`). Pure: the bridge and laya-lab
    both build it here."""
    checked = read_facts(facts)
    if checked is None:
        return ""
    line = ""
    for phrase in fact_phrases(checked):
        longer = f"{line}{FACT_BREAK}{phrase}" if line else f"{FACTS_LABEL} {phrase}"
        if len(longer) > max_chars:
            break
        line = longer
    return line


def turn_request(entry: dict) -> str | None:
    """The request a turn-opening transcript entry carries: what the operator typed, or the slash
    command they ran with its arguments. None when a hook, a finished task, a child or a peer
    opened the turn: nobody asked for anything there. Who wrote a prompt is the session ledger's
    reading, so the two never disagree: a line the rack typed is known by its marker first
    (`ledger/relay.py` `rack_tag`), because Claude Code records every typed line as a person's
    (`turnOrigin: human`), and its text may quote a command; any other is `ledger/claude_fold.py`
    `origin_of`'s."""
    message = entry.get("message")
    text = claude_fold.block_text(message.get("content") if isinstance(message, dict) else None).strip()
    if not text or text.startswith((claude_fold.INTERRUPT_PREFIX, *claude_fold._LOCAL_OUTPUT)):
        return None
    if rack_tag(text) is not None:
        return None
    command = command_request(text)
    if command is not None:
        return command
    return text if claude_fold.origin_of(entry, text, "main") == "human" else None


def typed_request(text: str | None) -> str | None:
    """A Codex prompt's text read as `turn_request` reads a Claude entry: the text when a person typed
    it, None when the rack or another agent did (`claude_fold.origin_of`: one rule for both CLIs).
    What Codex injects itself never reaches here (`codex_closing.fold_codex_turn`)."""
    text = (text or "").strip()
    return text if text and claude_fold.origin_of({}, text, "main") == "human" else None


def command_request(text: str) -> str | None:
    """A slash command's prompt read as the request it carries, `name args`; None when the text is
    not a command. Pure. The session ledger keeps the raw text, so its reader asks this too."""
    command = claude_fold._COMMAND_NAME.search(text[:500])
    if not command:
        return None
    args = claude_fold._COMMAND_ARGS.search(text)
    return f"{command.group(1)} {args.group(1) if args else ''}".strip()


def fold_turn_request(prior: str | None, entries: Iterable[dict]) -> str | None:
    """The CURRENT turn's request after these entries (`turn_request` of its opening prompt). Pure.
    A turn starts where the rack's turn trace starts one (`transcript._is_turn_start`): THE one fold
    the bridge serves with and `laya-lab export-open-work` exports with."""
    for entry in entries:
        if _is_turn_start(entry):
            prior = turn_request(entry)
    return prior


def flat_request(text: str) -> str:
    """A request flattened: fenced code collapsed, every run of whitespace one space. Idempotent, so a
    stored head of it (laya-lab's export keeps one) fits to the same state as the whole request."""
    return WHITESPACE.sub(" ", CODE_FENCE.sub(CODE_PLACEHOLDER, text)).strip()


def fit_request(text: str, max_chars: int = REQUEST_MAX_CHARS) -> str:
    """The head of a turn's request as a state carries it: `flat_request`, at most `max_chars`
    (its end cut, marked `…`)."""
    flat = flat_request(text)
    if len(flat) <= max_chars:
        return flat
    return flat[: max_chars - 1].rstrip() + "…"


def state_sha(state: str) -> str:
    """The SHA-256 of a judged state: how a kept verdict proves it still describes the turn on
    screen after a bridge restart (verdicts.py owns why). Hex, so it never carries the text."""
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def is_open(p: float, at: float = OPEN_WORK_AT) -> bool:
    return p >= at


def is_done(p: float, done_at: float = DONE_AT) -> bool:
    return p < done_at


#: The verdict's row keys, filled by `verdict_row_fields` and carried onto `/snapshot` rows by
#: `snapshot.merge_snapshot`. The rack reads only the snapshot, so a key missing there is a mark
#: the rack never draws: until 2026-11-05 none of the three reached it, and no ⚠️ or ✅ ever did.
VERDICT_ROW_KEYS = ("open_work", "work_done", "open_work_p", "answer_to_read", "answer_read")


def asks_question(request: str | None) -> bool:
    """Was the turn opened by a question (§ An answer to read)? Pure. `request` is `turn_request`'s
    reading of the opening prompt; None (nobody typed one) is never a question."""
    return ends_on_question(request)


def with_request(verdict: dict, request: str | None, mode: str | None = None) -> dict:
    """The verdict stamped with whether its turn asked for an answer (`asked`, `turn_asked`), before it
    lands on the row and in the kept copy. A new dict; the judge's own copy is left alone."""
    return {**verdict, "asked": turn_asked(verdict, request, mode)}


# ── An answer to read: the intent question (module docstring § An answer to read) ──

#: The ledger surface an intent decision is tagged with (`DECIDE_SURFACES`, schemas/src/decide.ts).
INTENT_SURFACE = "agent_turn_intent"
#: Bump on ANY wording change to `INTENT_QUESTION` or to what `intent_state` builds; a report records it.
INTENT_VERSION = 1

INTENT_QUESTION: dict[str, Any] = {
    "type": "noul",
    # Chosen 2026-12-05 of nine wordings on the public suite (lab/golden/agent-turn-intent.jsonl), base model:
    # this one AUC 0.91, "does it ask for work to be done" (inverted) 0.90, "a question to answer" 0.52. On the
    # operator's own graded turns the work wording fell to 0.50 and this one held at 0.90 (5 READ, 6 DONE), so
    # it is the one asked. Positive and short, as `OPEN_WORK_QUESTION`'s note says the base model needs.
    "instructions": "Does this message ask for information, an explanation or an opinion?",
}

#: Asked of the base checkpoint, never the open-work fine-tune. The two read this question alike (AUC 0.91
#: and 0.93 on the suite, 0.90 and 0.87 on the operator's grades), but the fine-tune is retrained for its own
#: question, and nothing gates what a retrain does to one it never trained on. The base model is always
#: loaded beside it (plugins/laya/laya_bridge/runtime.py `LAYA_MODELS`), so the ask loads nothing.
INTENT_MODEL = "english"

#: `asked_p` ≥ this → the turn asked for an answer to read (in `live`). The cost rule's pick on the public
#: suite, 2026-12-05 (`laya-lab intent-bench` prints it): a false 📖 costs `FALSE_ASKED_COST` of a missed one.
#: Low because the base model's p for this question sits low: AUC is what says it reads intent, not p ≥ 0.5.
ASKED_AT = 0.15

#: How much worse a false 📖 (an order read as a question) is than a missed one. A missed 📖 is the failure
#: that started this (an answer the operator had to read, drawn as a plain ✅); a false one costs a glance.
FALSE_ASKED_COST = 0.5

#: What the intent answer decides. `off`: it is not asked. `shadow`: asked and kept as `asked_p`, while the
#: `?` rule still draws 📖. `live`: `asked_p` draws 📖, the rule only where Laya gave no answer. `live` is
#: set in the change that adds the measurement that earns it (`laya-lab intent-bench`): the question beats
#: the rule, paired, on the operator's READ and DONE grades and on the public suite.
INTENT_MODES = ("off", "shadow", "live")
INTENT_MODE = "shadow"


def intent_state(request: str) -> str:
    """The state the intent question reads: the prompt flattened (`flat_request`), its head and end
    fitted to Laya's window (`fit_hand_off`), because a pasted log ahead of the ask is the long part."""
    return fit_hand_off(flat_request(request))


def turn_asked(verdict: Mapping[str, object], request: str | None, mode: str | None = None) -> bool:
    """Did the turn's own prompt ask for an answer to read? Pure. Nobody typed one (`request` None):
    never. In `live` mode (`INTENT_MODE`, read at call time) Laya's `asked_p` decides when it
    answered; otherwise the `?` rule."""
    if request is None:
        return False
    p = verdict.get("asked_p")
    if (INTENT_MODE if mode is None else mode) == "live" and _is_unit(p):
        return float(p) >= ASKED_AT
    return asks_question(request)


def _is_unit(value: object) -> TypeGuard[int | float]:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and 0 <= value <= 1


def ask_intent(
    call: Caller,
    request: str | None,
    *,
    subject: str | None = None,
    conversation: object = None,
    mode: str | None = None,
) -> float | None:
    """`asked_p`, Laya's p that the prompt asks for an answer to read; None when it is not asked (mode
    `off`, `INTENT_MODE` read at call time; nobody typed a prompt) or Laya cannot answer at once. One
    `/decide`, tagged on its own surface; never a wait on a cold model, because the open-work verdict
    lands only after it."""
    if (INTENT_MODE if mode is None else mode) == "off" or request is None or not request.strip():
        return None
    body: dict[str, Any] = {
        "state": intent_state(request),
        "questions": {"q": INTENT_QUESTION},
        "model": INTENT_MODEL,
        "ledger": ledger_tag(subject, ASKED_AT, None, conversation, INTENT_VERSION, surface=INTENT_SURFACE),
    }
    status, payload = _decide(call, body)
    return _noul(payload) if status == 200 else None


def verdict_row_fields(verdict: dict | None) -> dict[str, object]:
    """The additive `/status` and `/snapshot` row fields: `open_work` (bool | None), `work_done`
    (bool | None), `open_work_p`, then the two halves of an answer (§ An answer to read), each bool |
    None: `answer_to_read`, a ✅ on a turn that answered the operator, not read yet (📖), and
    `answer_read`, the same once read (☑️📖). A verdict from before the done band (no `done_at`) is
    never ✅: the rack drew 💬. A verdict the operator labelled draws the label (§ The operator's
    label): READ is an answer, a bare DONE is not."""
    if not verdict:
        return dict.fromkeys(VERDICT_ROW_KEYS)
    p = verdict["p"]
    label = verdict.get("operator")
    if isinstance(label, dict):
        is_open_now = label["open"]
        done = is_open_now is False
        answer = done and label.get("needs") == "read"
    else:
        done_at = verdict.get("done_at")
        is_open_now = is_open(p, verdict.get("at", OPEN_WORK_AT))
        done = is_done(p, done_at) if isinstance(done_at, (int, float)) else False
        answer = done and verdict.get("asked") is True
    read = verdict.get("read") is True
    return {
        "open_work": is_open_now,
        "work_done": done,
        "open_work_p": round(p, 3),
        "answer_to_read": answer and not read,
        "answer_read": answer and read,
    }


#: The second halves a label may carry, on their own side of `open`: copies of schemas/src/laya-review.ts
#: `REVIEW_NEEDS` / `REVIEW_NEEDS_OPEN` (a bridge module may not import a plugin's or the schemas';
#: lab/tests/test_label_wire.py pins both to the plugin's).
LABEL_NEEDS_OPEN = ("you", "running")
LABEL_NEEDS_DONE = ("read",)


def clean_operator_label(value: object) -> dict | None:
    """`{"open": bool, "needs": str | None}` when `value` is a label the rack can draw, else None. `needs`
    must sit on its own side of `open`, as the plugin already demanded when it wrote the label."""
    if not isinstance(value, dict):
        return None
    is_open, needs = value.get("open"), value.get("needs")
    if not isinstance(is_open, bool):
        return None
    if needs is not None and needs not in (LABEL_NEEDS_OPEN if is_open else LABEL_NEEDS_DONE):
        return None
    return {"open": is_open, "needs": needs}


def label_change(change: object) -> tuple[str, dict | None] | None:
    """One entry of the plugin's report (§ The operator's label) as `(decision_id, label | None)`, None
    for anything this rack does not draw: another surface, a malformed id, a malformed label. `open`
    None is a label that no longer stands, so `(decision_id, None)` takes the override back."""
    if not isinstance(change, dict) or change.get("surface") != LEDGER_SURFACE:
        return None
    decision_id = change.get("decision_id")
    if not isinstance(decision_id, str) or not DECISION_ID.fullmatch(decision_id):
        return None
    if change.get("open") is None:
        return decision_id, None
    label = clean_operator_label(change)
    return (decision_id, label) if label is not None else None


def watch_operator_labels(plugin: object, listener: Callable[[list], None]) -> bool:
    """Subscribe `listener` to the plugin's label writes (`watch_labels`), never raising. False for no
    plugin, or one from before the door: its labels then repaint nothing, as before."""
    method = getattr(plugin, "watch_labels", None)
    if not callable(method):
        return False
    try:
        method(listener)
    except Exception:  # noqa: BLE001 — a plugin bug must not take the bridge's start down
        return False
    return True


def open_work_cut(thresholds: object, model: str | None) -> float:
    """The cut for this verdict: the swept `thresholds.agent_open_work.at` off `/status` when it was
    swept for the PINNED fine-tune and lies strictly inside (0, 1), else `OPEN_WORK_AT`. A cut is
    scoped to the checkpoint it was swept on, so the base model never borrows one."""
    entry = thresholds.get(LEDGER_SURFACE) if isinstance(thresholds, dict) else None
    if model is None or not isinstance(entry, dict) or entry.get("model") != model:
        return OPEN_WORK_AT
    at = entry.get("at")
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not 0 < at < 1:
        return OPEN_WORK_AT
    return float(at)


def done_work_cut(thresholds: object, model: str | None, open_at: float) -> float:
    """The ✅ cut: a swept `thresholds.agent_open_work.done_at` under the same scoping rule as
    `open_work_cut`, else `DONE_AT`; never above `open_at`, so the three bands never overlap."""
    entry = thresholds.get(LEDGER_SURFACE) if isinstance(thresholds, dict) else None
    cut = DONE_AT
    if model is not None and isinstance(entry, dict) and entry.get("model") == model:
        done_at = entry.get("done_at")
        if not isinstance(done_at, bool) and isinstance(done_at, (int, float)) and 0 < done_at < 1:
            cut = float(done_at)
    return min(cut, open_at)


def pinned_model(info: Mapping[str, object]) -> str | None:
    """The fine-tune this surface pins, when `/status` says it is served; None = the base model answers."""
    models = info.get("models")
    return FINE_TUNE_MODEL if isinstance(models, list) and FINE_TUNE_MODEL in models else None


def served_version(versions: object, model: str | None) -> int:
    """The question version to ask the PINNED fine-tune: what `/status.question_versions` says its
    served checkpoint's training record was built at, when this bridge builds that version and the
    checkpoint's token window holds it. Anything else is `QUESTION_VERSION`: the base model, a
    checkpoint with no record, a plugin older than the key, a version from a newer bridge.

    The version rides the checkpoint, never a constant alone, because a rollback is one press on
    the registry: with a constant at 6 and a 512-token checkpoint back in service, Laya would keep
    the head of a 2,600-character state and drop the end of the reply, the part the 2026-10-30
    miss was about (`STATE_MAX_CHARS`). Scoped to the model like a swept cut (`open_work_cut`)."""
    entry = versions.get(LEDGER_SURFACE) if isinstance(versions, dict) else None
    if model is None or not isinstance(entry, dict) or entry.get("model") != model:
        return QUESTION_VERSION
    version, window = entry.get("version"), entry.get("max_len")
    spec = STATE_SPECS.get(version) if type(version) is int else None
    if spec is None or type(window) is not int or window < spec.max_len:
        return QUESTION_VERSION
    return version


def status_version(info: object) -> int:
    """`served_version` of a whole `/status` answer: what a reader with no verdict in hand asks at."""
    return served_version(info.get("question_versions"), pinned_model(info)) if isinstance(info, dict) else QUESTION_VERSION


def ledger_tag(
    subject: str | None,
    at: float,
    done_at: float | None = None,
    conversation: object = None,
    version: int = QUESTION_VERSION,
    *,
    surface: str = LEDGER_SURFACE,
    reading: TurnReading | None = None,
    state: str | None = None,
) -> dict[str, Any]:
    """The `/decide` request's `ledger` field (`layaLedgerTagSchema`). A session name the subject
    pattern refuses is left out rather than sent, so the plugin never 400s the verdict over it.
    `done_threshold` records the ✅ cut, so the RECENT list grades the mark the rack actually drew.
    `conversation` is the hook's `session_id`: hook text, so anything but a UUID is left out too.
    `version` is the question version the state was built at (`served_version`); `surface` the
    question's own (`INTENT_SURFACE` for the intent ask).

    A turn read whole (`reading`, with the `state` built from it) also tags what the card needs to
    show it as Laya read it: `parts` (`state_spans`) and `closing_chars`, the closing message's own
    length, so a card can say a long reply was read in part even when the session index cannot find
    the message."""
    tag: dict[str, Any] = {"surface": surface, "question_version": version, "threshold": at}
    if done_at is not None:
        tag["done_threshold"] = done_at
    if isinstance(subject, str) and LEDGER_SUBJECT.fullmatch(subject):
        tag["subject"] = subject
    if isinstance(conversation, str) and AGENT_SESSION_ID_RE.fullmatch(conversation):
        tag["conversation"] = conversation
    if reading is not None and state is not None:
        tag["parts"] = state_spans(state, version)
        tag["closing_chars"] = reading.closing.chars
    return tag


Caller = Callable[[str, dict | None], tuple[int, dict]]


def plugin_caller(plugin: object, on_decide: Callable[[], None] | None = None) -> Caller:
    """`(path, body) → (status, payload)` against a mounted plugin object, never raising.

    `body is None` is a GET. A handler exception is a 500, exactly what the host would answer.
    `on_decide` runs before and after each `/decide`: production marks the resource lease with it
    (`live_marks.py`), so scheduled GPU work steps aside from a live verdict; it never takes a ticket.
    """

    def call(path: str, body: dict | None) -> tuple[int, dict]:
        if on_decide is not None and path == "/decide":
            on_decide()
            try:
                return _call(path, body)
            finally:
                on_decide()
        return _call(path, body)

    def _call(path: str, body: dict | None) -> tuple[int, dict]:
        if body is None:
            return _answer_of(lambda: plugin.handle_get(path, {}))  # type: ignore[attr-defined]
        return _answer_of(lambda: plugin.handle_post(path, {}, body))  # type: ignore[attr-defined]

    return call


def _answer_of(handler: Callable[[], tuple]) -> tuple[int, dict]:
    """One in-process plugin call as `(status, payload)`, never raising: an exception is a 500."""
    try:
        status, payload = handler()
    except Exception:  # noqa: BLE001 — a plugin bug must not take the hook path down
        return 500, {}
    return int(status), payload if isinstance(payload, dict) else {}


Grader = Callable[[dict], tuple[int, dict]]


def rack_grader(plugin: object, headers: Mapping[str, object]) -> Grader:
    """`body → (status, payload)` against the plugin's `rack_grade`, never raising, for ONE operator press.

    `headers` are those of the HTTP request that carried the press, names lowercased as the plugin host does it.
    A plugin without `rack_grade` (one from before the door) is a 500, so nothing is recorded."""
    lowered = {str(name).lower(): value for name, value in headers.items()}
    return lambda body: _answer_of(lambda: plugin.rack_grade(body, lowered))  # type: ignore[attr-defined]


def ledger_judged(plugin: object, conversation: object, state: str) -> bool | None:
    """Has Laya's ledger already judged THIS turn: a decision row of this conversation whose state hashes
    to `state`'s? True or False only when the plugin can say; None for anything it cannot, never raising.

    A MISSED TURN END. The judge runs on the `Stop` hook, and a `Stop` that lands while the bridge is
    down is gone: Claude Code reports the refused POST and never sends it again. The bridge restarts
    often (verdicts.py tells of one such day), so turns end unjudged every day, and the REVIEW page has
    nothing to show for them. One session's first turn (2026-11-11) ended into an ECONNREFUSED,
    three seconds before the bridge was back. So when Claude's index rebuilds a lost row turn-over and
    no kept verdict describes it (main.py `recover_turn_end`), the bridge judges the closing message it
    finds then, unless this says the ledger already holds that exact turn. Only a definite False judges:
    a turn judged and then dismissed has no kept verdict either, and re-judging it would raise the ⚠️ the
    operator already took down, so an unsure answer (no ledger, an older plugin) judges nothing."""
    if not isinstance(conversation, str) or not AGENT_SESSION_ID_RE.fullmatch(conversation):
        return None
    method = getattr(plugin, "judged_before", None)
    if not callable(method):
        return None
    try:
        answer = method(conversation, state_sha(state))
    except Exception:  # noqa: BLE001 — a plugin bug must not take the arbiter's thread down
        return None
    return answer if isinstance(answer, bool) else None


def study_held(plugin: object, state_shas: Iterable[object]) -> frozenset[str]:
    """Which of these judged states the operator is grading blind (the laya plugin's `study_holds`; what the study is:
    owned by plugins/laya/laya_bridge/study.py — see the note there). The plugin refuses a grade given beside a mark
    for one, so the ⚠️ menu must not offer it. A plugin without the method, or a failing one, holds none. Never raises:
    a snapshot asks."""
    method = getattr(plugin, "study_holds", None)
    asked = {sha for sha in state_shas if isinstance(sha, str)}
    if not callable(method) or not asked:
        return frozenset()
    try:
        return frozenset(asked.intersection(method(asked)))
    except Exception:  # noqa: BLE001 — a plugin bug must not take the snapshot down
        return frozenset()


def ask_laya(
    call: Caller,
    state: str | TurnReading,
    *,
    subject: str | None = None,
    conversation: object = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict | None:
    """One judgement: `{"p", "v", "model", "at", "state_sha", "decision_id", "model_id",
    "checkpoint"}` and `asked_p` when the intent question was answered, or None when Laya cannot
    answer this turn. `subject` (the session) and `conversation` (the hook's `session_id`) tag the
    ledger rows.

    A `TurnReading` is built into its state HERE, at the version the `/status` just read says the
    served checkpoint takes (`served_version`), so the state, its tag and the verdict's `v` cannot
    disagree. A state already built (a str) is asked as it is, as `QUESTION_VERSION`. Only a
    `TurnReading` carries the prompt, so only it is asked the intent question (`ask_intent`).

    `/decide` starts a cold Laya itself and answers `503 warming`; this waits that out (the
    worker thread is the only thing waiting) and asks once more.
    """
    status, info = call("/status", None)
    if status != 200:
        return None
    model = pinned_model(info)
    at = open_work_cut(info.get("thresholds"), model)
    done_at = done_work_cut(info.get("thresholds"), model, at)
    version = served_version(info.get("question_versions"), model) if isinstance(state, TurnReading) else QUESTION_VERSION
    text = state.state(version) if isinstance(state, TurnReading) else state
    body: dict[str, Any] = {
        "state": text,
        "questions": {"q": OPEN_WORK_QUESTION},
        "ledger": ledger_tag(
            subject,
            at,
            done_at,
            conversation,
            version,
            reading=state if isinstance(state, TurnReading) else None,
            state=text,
        ),
    }
    if model:
        body["model"] = model
    status, payload = _decide(call, body, wait_until=clock() + WARM_WAIT_SECONDS, sleep=sleep, clock=clock)
    verdict = _verdict(payload, model, at, done_at, version) if status == 200 else None
    if verdict is None:
        return None
    verdict["state_sha"] = state_sha(text)
    if isinstance(state, TurnReading):
        asked_p = ask_intent(call, state.request, subject=subject, conversation=conversation)
        if asked_p is not None:
            verdict["asked_p"] = asked_p
    return verdict


def _decide(
    call: Caller,
    body: dict[str, Any],
    *,
    wait_until: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[int, dict]:
    """`/decide` once it is answered: `(status, payload)`. A tag field an older plugin refuses by name
    is dropped and the ask repeated, a refused tag likewise; `503 warming` is waited out until
    `wait_until`, and not at all when it is None."""
    while True:
        status, payload = call("/decide", body)
        if status == 200:
            return status, payload
        refused = _refused_optional_field(payload, body.get("ledger")) if status == 400 else None
        if refused is not None:
            # A plugin older than the field: keep the rest of the tag, so the row keeps its text.
            _report_refused_field(refused, payload["detail"], body["ledger"].get("surface"))
            ledger = {key: value for key, value in body["ledger"].items() if key != refused}
            body = {**body, "ledger": ledger}
            continue
        if status == 400 and "ledger" in body and _refused_tag(payload):
            # The tag is telemetry; the answer is the product. Ask again untagged.
            _report_refused_tag(payload["detail"], body["ledger"].get("surface"))
            body = {key: value for key, value in body.items() if key != "ledger"}
            continue
        if wait_until is None or status != 503 or payload.get("error") != "warming" or clock() >= wait_until:
            return status, payload
        sleep(WARM_POLL_SECONDS)


def _noul(payload: dict) -> float | None:
    """The `q` answer's noul p of a `/decide` payload, or None when it is not a probability."""
    answer = (payload.get("answers") or {}).get("q")
    value = answer.get("noul") if isinstance(answer, dict) else None
    return float(value) if _is_unit(value) else None


def _refused_tag(payload: dict) -> bool:
    """The plugin's 400 for a bad `ledger` field names it in `detail` (`ledger.<field>`)."""
    detail = payload.get("detail")
    return payload.get("error") == "bad_request" and isinstance(detail, str) and detail.startswith("ledger")


#: The tag fields the rack may DROP when a plugin refuses one by name, with the words its console line
#: uses. Every other field is the tag itself: refused, the ask goes untagged.
#:
#: A NEW decide-tag field takes four steps, all in one change, because the tag is a strict wire on
#: both sides and an older plugin refuses a whole tag over one field it does not know: its Zod line
#: in schemas/src/decide.ts `ledgerTagFields`; `ledger.py` `TAG_FIELDS` / `COPIED_TAG_FIELDS` and a
#: `clean_tag` branch whose 400 detail starts `ledger.<field>`; the enum pin in
#: plugins/laya/tests/test_contract.py; and an entry HERE, so a skewed pair costs the row that
#: field and never its tag. A fact about a verdict that only the bridge learns after `/decide` (where
#: it LANDED) is no tag field at all: it is the landing record (`landing_body`).
OPTIONAL_TAG_FIELDS: dict[str, str] = {
    "conversation": "conversation id",
    "parts": "state parts",
    "closing_chars": "closing length",
}


def _refused_optional_field(payload: dict, ledger: object) -> str | None:
    """The one `OPTIONAL_TAG_FIELDS` field a 400 refuses by name, when the tag still carries it: a
    plugin from before the field ("not a ledger field"), or one that disagrees on its shape. Dropping
    the whole tag instead would record the verdict `untagged`, hash-only, and it would vanish from
    the RECENT list. None for any other refusal."""
    if not _refused_tag(payload) or not isinstance(ledger, dict):
        return None
    for field in OPTIONAL_TAG_FIELDS:
        if field in ledger and payload["detail"].startswith(f"ledger.{field}"):
            return field
    return None


#: What this process already said the plugin refuses: the tag, or one optional field of it. Once per
#: process: a refusal repeats on every turn end, and the operator does not read the console that often.
#: Per surface: a plugin older than the intent surface refuses its tag and still takes the open-work one.
_tag_refusals_reported: set[str] = set()
_field_refusals_reported: set[tuple[str, str]] = set()
#: How a console line names each surface's ask.
SURFACE_NOUNS = {LEDGER_SURFACE: "open-work", INTENT_SURFACE: "turn-intent"}


def _report_refused_tag(detail: str, surface: object = LEDGER_SURFACE) -> None:
    """One console line the first time a surface's tag is refused. Without it a cross-lane mismatch
    (a field name, the native-caller check) turns every row hash-only and nothing says so."""
    noun = SURFACE_NOUNS.get(surface, "laya") if isinstance(surface, str) else "laya"
    if noun in _tag_refusals_reported:
        return
    _tag_refusals_reported.add(noun)
    print(f"tldrack: laya refused the {noun} ledger tag ({detail[:200]}); asking untagged")


def _report_refused_field(field: str, detail: str, surface: object = LEDGER_SURFACE) -> None:
    """`_report_refused_tag`'s line for one optional field: the rows stay tagged, but without it
    until the plugin is restarted onto a version that records it."""
    noun = SURFACE_NOUNS.get(surface, "laya") if isinstance(surface, str) else "laya"
    if (noun, field) in _field_refusals_reported:
        return
    _field_refusals_reported.add((noun, field))
    print(f"tldrack: laya refused the {noun} {OPTIONAL_TAG_FIELDS[field]} ({detail[:200]}); tagging without it")


def _verdict(
    payload: dict, model: str | None, at: float, done_at: float = DONE_AT, version: int = QUESTION_VERSION
) -> dict | None:
    value = _noul(payload)
    if value is None:
        return None
    decision_id = payload.get("decision_id")
    model_id = payload.get("model_id")
    checkpoint = payload.get("checkpoint")
    return {
        "p": value,
        "v": version,
        "model": model or "english",
        "at": at,
        "done_at": done_at,
        # The ledger's handle on this verdict, for `OpenWorkReactions`; None when the ledger is off.
        "decision_id": decision_id if isinstance(decision_id, str) and DECISION_ID.fullmatch(decision_id) else None,
        "model_id": model_id if isinstance(model_id, str) and 0 < len(model_id) <= MAX_MODEL_ID_CHARS else None,
        # A basename only (never a params path over the wire); anything path-shaped is dropped.
        "checkpoint": checkpoint if _is_basename(checkpoint) else None,
    }


def _is_basename(value: object) -> bool:
    return (
        isinstance(value, str) and 0 < len(value) <= 120 and value not in (".", "..") and "/" not in value and "\\" not in value
    )


# ── the landing record (module docstring § The landing record) ────────────────

#: The plugin route, and the body's keys in order. Copies of plugins/laya/laya_bridge/landing.py
#: (a bridge module may not import a plugin); lab/tests/test_landing_wire.py pins both sides.
LANDING_ROUTE = "/landing"
LANDING_RUNNING_KEYS = ("descendants", "agents", "workflows", "shells")
LANDING_TRACE_KEYS = ("ran_tests", "edited_files", "opened_pr", "ended_on_question")


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def landing_body(verdict: dict, landing_class: str | None, held: str | None, running: dict, trace: dict | None) -> dict | None:
    """The `/landing` body for one landed verdict, or None when it carries no `decision_id` (the
    ledger was off: there is no row to join). Counts default to 0; a trace with a missing key is
    dropped whole rather than half-told."""
    decision_id = verdict.get("decision_id")
    if not isinstance(decision_id, str) or not DECISION_ID.fullmatch(decision_id):
        return None
    if trace is not None and not all(key in trace for key in LANDING_TRACE_KEYS):
        trace = None
    return {
        "decision_id": decision_id,
        "surface": LEDGER_SURFACE,
        "class": landing_class,
        "held": held,
        "running": {key: _count(running.get(key)) for key in LANDING_RUNNING_KEYS},
        "trace": None if trace is None else {key: trace[key] for key in LANDING_TRACE_KEYS},
    }


#: `grade_verdict`'s answers. `recorded` and `kept` both mean the text now has an operator label (`kept`: it already
#: had one, which stands, whichever way it says); `none` is a verdict with no ledger id or not a ⚠️; `held` is a turn
#: the blind study drew, which takes no grade beside a mark (`study_held`); `off` is
#: everything else (no plugin, no params, no kept text, a refused caller, a refused write).
GRADE_RECORDED, GRADE_KEPT, GRADE_NONE, GRADE_HELD, GRADE_OFF = "recorded", "kept", "none", "held", "off"


def grade_verdict(grade: Grader | None, verdict: dict | None, *, is_open_now: bool) -> str:
    """Record the operator's answer to one ⚠️ as a label (module docstring § The operator's grade). Never raises.

    Only a verdict that drew a ⚠️ and carries the ledger's `decision_id` is gradable: the menu opens on a ⚠️
    alone, and without the id there is no text to label.

    `kept` is believed only when the 409 names the label that stands (`answer.open` a bool). A bare
    `already_answered`, or one whose answer is a skip, is `off`: a skip is no label, and saying "graded" over
    one told the rack a label stood where none did."""
    decision_id = (verdict or {}).get("decision_id")
    if (
        not isinstance(decision_id, str)
        or not DECISION_ID.fullmatch(decision_id)
        or not is_open(verdict["p"], verdict.get("at", OPEN_WORK_AT))
    ):
        return GRADE_NONE
    if grade is None:
        return GRADE_OFF
    status, payload = grade({"decision_id": decision_id, "open": is_open_now})
    if status == 200:
        return GRADE_RECORDED
    if status == 409 and payload.get("code") == "study_held":
        return GRADE_HELD
    standing = payload.get("answer")
    labelled = isinstance(standing, dict) and isinstance(standing.get("open"), bool)
    return GRADE_KEPT if status == 409 and payload.get("code") == "already_answered" and labelled else GRADE_OFF


def post_landing(call: Caller, body: dict) -> int:
    """Send one landing row; the plugin's status. 404 is a plugin from before the route, 409 a
    decision it does not hold, 503 the ledger off: every caller drops a failed landing (telemetry)."""
    status, _payload = call(LANDING_ROUTE, body)
    return status


#: How long after a Stop the closing text is read. The judgement re-tails the transcript then
#: rather than trusting what the hook saw: nothing documents that Claude Code flushes the final
#: message before the Stop hook runs, and judging the PREVIOUS message would be a wrong verdict.
SETTLE_SECONDS = 1.0


class OpenWorkJudge:
    """One worker thread, a latest-wins slot per session. `submit` never blocks a hook."""

    def __init__(
        self,
        laya: Callable[[], Caller | None],
        on_verdict: Callable[[str, int, dict], None],
        *,
        ask: Callable[..., dict | None] = ask_laya,
        settle_seconds: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._laya = laya
        self._on_verdict = on_verdict
        self._ask = ask
        self._settle = SETTLE_SECONDS if settle_seconds is None else settle_seconds
        self._clock = clock
        self._lock = threading.Condition()
        # session -> (token, conversation, read_state, due_at): the conversation rides beside its
        # token, so latest-wins keeps the id of the turn it actually judges
        self._pending: dict[str, tuple[int, object, Callable[[], Any], float]] = {}
        self._thread: threading.Thread | None = None

    def submit(self, session: str, token: int, read_state: Callable[[], Any], *, conversation: object = None) -> bool:
        """Queue a turn; `read_state` returns the turn to judge (a `TurnReading`, or a state
        already built), or None for "nothing to judge". `conversation` is the Stop hook's `session_id`, as it came (`ledger_tag` checks
        it). False (and nothing queued) when this bridge has no Laya."""
        if self._laya() is None:
            return False
        with self._lock:
            self._pending[session] = (token, conversation, read_state, self._clock() + self._settle)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="open-work-judge", daemon=True)
                self._thread.start()
            self._lock.notify()
        return True

    def drain(self) -> int:
        """Judge everything queued, due or not, on THIS thread; how many verdicts landed. Tests."""
        landed = 0
        while (item := self._take(block=False)) is not None:
            landed += self._judge(*item)
        return landed

    def _take(self, *, block: bool) -> tuple[str, int, Callable[[], Any], object] | None:
        with self._lock:
            while True:
                if not self._pending:
                    if not block:
                        return None
                    self._lock.wait()
                    continue
                session, (token, conversation, read_state, due) = min(self._pending.items(), key=lambda kv: kv[1][3])
                wait = due - self._clock()
                if block and wait > 0:
                    self._lock.wait(wait)  # a newer submit may replace it meanwhile
                    continue
                del self._pending[session]
                return session, token, read_state, conversation

    def _run(self) -> None:
        while True:
            item = self._take(block=True)
            if item is not None:
                try:
                    self._judge(*item)
                except Exception:  # noqa: BLE001 — one bad turn must not kill the worker
                    pass

    def _judge(self, session: str, token: int, read_state: Callable[[], Any], conversation: object = None) -> int:
        call = self._laya()
        state = read_state() if call is not None else None
        verdict = self._ask(call, state, subject=session, conversation=conversation) if state else None
        if verdict is None:
            return 0
        if "state_sha" not in verdict:  # an `ask` of a test's own: hash what the default version reads
            built = state.state() if isinstance(state, TurnReading) else state
            verdict = {**verdict, "state_sha": state_sha(built)}
        if isinstance(state, TurnReading):
            verdict = with_request(verdict, state.request)
            if state.codex and state.codex.turn_sha:
                verdict["codex_turn_sha"] = state.codex.turn_sha
        self._on_verdict(session, token, verdict)
        return 1


#: Reactions waiting for the poster thread. Past this the OLDEST are dropped: a ledger that
#: stopped answering must not grow the bridge's memory, and a lost reaction is only telemetry.
MAX_PENDING_REACTIONS = 256


class OpenWorkReactions:
    """What became of each ⚠️ the rack SHOWED, posted to the plugin's `/react` as ledger reactions.

    One outstanding decision per session: the `decision_id` of the verdict on screen. A landing
    first expires the one before it; a dismiss, a new turn or a kill resolves it once and forgets
    it. Only a verdict that drew a ⚠️ (p ≥ its own cut) and carries a `decision_id` is tracked,
    so a below-cut verdict or a bridge whose ledger is off posts nothing.

    The bookkeeping is under one lock; the POSTS go out on one FIFO daemon thread, so a hook
    never waits on the ledger and `shown` always precedes its own `expired`. Every error is
    swallowed.
    """

    def __init__(self, laya: Callable[[], Caller | None], *, worker: bool = True) -> None:
        self._laya = laya
        self._worker = worker
        self._lock = threading.Condition()
        self._shown: dict[str, str] = {}
        self._outbox: deque[tuple[str, str]] = deque(maxlen=MAX_PENDING_REACTIONS)
        self._thread: threading.Thread | None = None

    def landed(self, session: str, verdict: dict, *, live: Callable[[], bool] | None = None) -> None:
        """A verdict landed on the row. `live` (when given) re-checks, under this lock, that the
        verdict is still on the row: a prompt that voided it in between was never shown, and one
        that voids it after finds the id here and expires it. No interleaving loses either, so
        long as every clear site calls `cleared` AFTER the store's own clear (main.py does)."""
        with self._lock:
            self._resolve_locked(session, "expired")
            decision_id = verdict.get("decision_id")
            if not isinstance(decision_id, str) or not is_open(verdict["p"], verdict.get("at", OPEN_WORK_AT)):
                return
            if live is not None and not live():
                return
            self._shown[session] = decision_id
            self._post_locked(decision_id, "shown")

    def restored(self, session: str, verdict: dict) -> None:
        """A kept verdict came back after a bridge restart (verdicts.py). Its ⚠️ was already
        reported `shown` before the restart, so this re-tracks the id WITHOUT posting: a second
        `shown` would repeat a reaction the ledger already holds. Its `dismissed` / `expired` still
        reaches the ledger, which a restart used to orphan."""
        with self._lock:
            self._resolve_locked(session, "expired")
            decision_id = verdict.get("decision_id")
            if isinstance(decision_id, str) and is_open(verdict["p"], verdict.get("at", OPEN_WORK_AT)):
                self._shown[session] = decision_id

    def cleared(self, session: str, action: str) -> None:
        """The row's ⚠️ went away: `dismissed` by the operator, or `expired`. A no-op (no post)
        when nothing is outstanding, which is every busy hook of an ordinary turn."""
        with self._lock:
            self._resolve_locked(session, action)

    def accepted(self, session: str) -> None:
        """The operator said the ⚠️ is right (✓ STILL OPEN). The ⚠️ stays on the row, so its id stays
        outstanding and still expires or is dismissed later. A second press posts again; the ledger
        keeps one row per (decision, action)."""
        with self._lock:
            decision_id = self._shown.get(session)
            if decision_id is not None:
                self._post_locked(decision_id, "accepted")

    def rename(self, old: str, new: str) -> None:
        """Follow `/rename-session`. Whatever was outstanding under `new` belonged to a session
        that no longer exists, so it expires."""
        with self._lock:
            decision_id = self._shown.pop(old, None)
            self._resolve_locked(new, "expired")
            if decision_id is not None:
                self._shown[new] = decision_id

    def forget(self, session: str) -> None:
        """Drop the session's outstanding id without a reaction."""
        with self._lock:
            self._shown.pop(session, None)

    def outstanding(self, session: str) -> str | None:
        with self._lock:
            return self._shown.get(session)

    def drain(self) -> int:
        """Post everything queued on THIS thread; how many were sent. Tests (`worker=False`)."""
        sent = 0
        while True:
            with self._lock:
                if not self._outbox:
                    return sent
                decision_id, action = self._outbox.popleft()
            self._send(decision_id, action)
            sent += 1

    def _resolve_locked(self, session: str, action: str) -> None:
        decision_id = self._shown.pop(session, None)
        if decision_id is not None:
            self._post_locked(decision_id, action)

    def _post_locked(self, decision_id: str, action: str) -> None:
        self._outbox.append((decision_id, action))
        if self._worker and self._thread is None:
            self._thread = threading.Thread(target=self._run, name="open-work-reactions", daemon=True)
            self._thread.start()
        self._lock.notify()

    def _run(self) -> None:
        while True:
            with self._lock:
                while not self._outbox:
                    self._lock.wait()
                decision_id, action = self._outbox.popleft()
            self._send(decision_id, action)

    def _send(self, decision_id: str, action: str) -> None:
        try:
            call = self._laya()
            if call is not None:
                call("/react", {"decision_id": decision_id, "action": action})
        except Exception:  # noqa: BLE001 — telemetry must never take the poster thread down
            pass
