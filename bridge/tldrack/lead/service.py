"""The LEAD routes' logic and the watcher's loop, wired to the bridge by main.py through `Bridge`.

main.py stays thin: every `/lead/*` and `/inbox/*` route hands its body here and sends back the
`(status, body)` it gets. The service never reaches into the HTTP layer and the bridge's stores
reach it only through the `Bridge` callables, so a test builds one with fakes and drives a whole
run — spawn, ready, close, an answer that reopens, a lead killed and resumed — with no tmux, git or
network (tests/test_lead_*.py).

Who may call what (`Caller`: the session the CLI's pane names, resolved by main.py, and the lead key it sent):
- a LEAD verb must carry the current key of the run's lead identity, wherever the lead's conversation runs; a
  pane name alone is no lead's authority (lead/keys.py owns why, and how a key is issued, rotated and revoked);
- a WORKER verb must come from the live session recorded as that step's worker (name and lineage);
- the operator's verbs (`launch`, `models`, `merge-mode`, `ceiling`, `rekey`) refuse any call that carries a lead key, and the
  operator's answers are inbox.py's, behind decision_secret.py.
An agent shell runs as the same user (decision_secret.py owns that caveat). The guard that matters is that
every verb is re-checked against the stored state.

── A LONG TELL IS A FILE ─────────────────────────────────────────────────────
A tell is typed as ONE line (pane_typist.py `one_line`): its line breaks become spaces, and past
`LINE_MAX` it is cut with `…`. A review note is paragraphs, a list, a code block, often thousands of
characters, so typed it arrived flattened and without its end, and nothing said so (LEAD plan "Keep a
LEAD run moving overnight", step 2.4). So a tell is measured as the worker would read it, the WHOLE
marked line, marker and `from=` included (brief.py `tell_line`): one that reaches the pane exactly as
written (`pane_typist.typed_intact`) is typed; any other, by one character too, goes as a file.

That file holds the lead's text byte for byte as UTF-8, nothing added, under the run's own private
folder, `<run_root>/<run>/tells/<sha256[:16]>.md` (`plan_ask.keep_exact`: a folder only this account
enters, a file only it reads, replaced atomically and read back). The typed line is `brief.NOTE_TELL`:
the size, the path single-quoted and held to the prompt allow-list (`plan_ask.path_for_prompt`), the
digest, and the text's first words. The line is what is queued, so a restart types it like any other,
and the file is on disk before the line exists. A text that cannot be kept, or a folder a prompt
cannot name, refuses the tell with its receipt; it never falls back to typing a cut copy. The tell's
answer and its receipt carry `note` {path, sha256} (`brief.note_of`), so both say how it went.
The files stay with the run's other records and go only with them (CLAUDE.md: cleanup is pressed, never scheduled).

── A TELL WHILE ITS WORKER SPAWNS ────────────────────────────────────────────
A lead spawns a worker and has its first review note ready seconds later. The worker did not exist yet,
so the tell was refused (`no live worker`) and the note lived only in the lead's turn, to be sent again
by hand once the worker showed up, which overnight nobody does (LEAD plan "Keep a LEAD run moving
overnight", step 2.5). So a tell to a step that is `spawning` is queued, BOUND to that spawn attempt:
behind the attempt's brief (`after`, pane_typist.py § BOUND AND KEPT), unpinned like it, and pinned with
it only once the watcher has proven the worker, a live row whose parent is the run's lead (`_bind_lines`).

- The attempt is the brief this spawn queued: the newest brief of the worker's session, queued since the
  step's `spawned_at` (`_spawn_brief`), read off the step's own record and never a bounded scan of a long
  run's events. A spawn and a tell to the SAME step never interleave (`_spawns`, one lock per step), so a
  tell never lands between a spawn's start and its brief, where it would bind to the last attempt's; a tell
  to any other step never waits. The wait is bounded (`TELL_WAIT_SECONDS`) inside the CLI's timeout, so a
  tell the CLI reported failed is never queued after all, and the caller's key is checked again under the
  lock, so a key revoked during the wait is refused.
- The pin reads its proof in the transaction that pins (`_bind_lines`): a new spawn clears the step's
  `worker_lineage` first, so its brief and tells can never be pinned to the worker it replaced.
- Every way an attempt ends records why its tells never arrived, on their receipts: a new spawn of the step
  drops the earlier ones (`REPLACED`), a failed spawn drops the attempt's brief and tells (`SPAWN_FAILED`),
  and `lead end` drops whatever still waits for the run's workers (`RUN_ENDED`). A brief dropped for any
  other reason takes the tells bound to it (pane_typist.py `ORPHANED`). The lead hears each but its own
  spawn and end as `undelivered`, at its next wake.
- `lead tell --keep-until-delivered` keeps a tell past the 20-minute stale limit and the day-long age
  limit: a review note for a worker busy all night still reaches it at its first safe moment. It is still
  dropped, superseded or taken back like any tell, and never reaches another agent wearing the name; and a
  kept tell whose step closes is dropped then (`STEP_ENDED`), because no clock will. Since nothing clears
  them by itself, a step holds at most `KEPT_MAX` waiting kept tells (lead/tells.py); one more is refused
  with its own receipt, and `--supersede` or `lead drop` makes room.

── READY WITH A TELL UNREAD ──────────────────────────────────────────────────
A tell is typed once its worker's turn ends, and a worker ends its turn with `ready`. So what the lead said during
that turn arrived after the work was reported, and was fixed in another round. The bridge knows what still waits, so
`ready` and `report` refuse while a tell does, and the refusal is the tell itself, word for word.

Each tell refuses once (`_unread`). The worker has read it then, and a pane that cannot be typed into (a draft in its
input box) must not keep finished work back. The line stays queued and is typed later like any other: what a worker was
shown in an error is no proof for a receipt.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import math
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tldrack import routing
from tldrack.attention import running_descendants
from tldrack import plan_ask
from tldrack.plan_doc import PlanError
from tldrack.inbox import MAX_REASON, Inbox, InboxError, flat
from tldrack.lead import advance, brief, plan_link
from tldrack.lead.base import DEFAULT_BASE, is_branch_name, stray
from tldrack.lead.keys import BIND_VERB, LEAD_VERBS as KEYED_VERBS, NO_KEY, OPERATOR_VERBS, KeyHeldError, KeyWriteError
from tldrack.lead.keys import ADOPTED, LeadKeys
from tldrack.lead.keys import conversation_ok, new_conversation
from tldrack.lead.close import (
    MERGED,
    PROOF_FIELDS,
    CloseFacts,
    Dirty,
    decide_close,
    delivery,
    dirty_paths,
    dirty_text,
    head_is,
    merge_proof,
    open_pr_used,
    publication,
    read_pr,
    tree_clean,
    verify_merge,
)
from tldrack.lead.merge import (
    GH_NO_TIME,
    MERGE_BUDGET,
    MERGE_DEADLINE,
    MergedHistory,
    MergeFacts,
    Retries,
    decide_merge,
    gh_fits,
    merge_argv,
    merge_fits,
    read_checked,
    read_pull,
    repo_of,
    retry_reason,
    retry_wait,
    retryable,
    transient,
)
from tldrack.lead.models import LeadModels, pair_error, renamed
from tldrack.lead.names import lead_name
from tldrack.lead.final_review import end_words
from tldrack.lead.review_choice import ChoiceRefused, choice_issue, choice_words, clean_choice, end_wait_words
from tldrack.lead.reviews import LeadReviews
from tldrack.lead.shadow import LeadShadow
from tldrack.lead.step_review import Delivered, Landed, mark_replaced, review_line
from tldrack.lead.state_reuse import Once
from tldrack.lead.runs import (
    AUTO_MERGE,
    CI_NOT_STARTED,
    FINAL,
    NO_MORE_STEPS,
    MAX_PARALLEL,
    QUESTION_SHOWN,
    SPAWNABLE,
    STATES,
    LeadError,
    LeadRuns,
    branch_for,
    ci_overlay,
    deps_met,
    hold_view,
    held_refusal,
    hold_words,
    merged_overlay,
    next_actions,
    outside_steps,
    plan_step_in,
    plan_waves_of,
    SCOPE_SOURCE,
    scope_label,
    scope_options,
    scope_refusal,
    stage_overlay,
    step_limit,
)
from tldrack.lead import stall
from tldrack.lead.subscription import SubscriptionGate
from tldrack.lead.tells import (
    DELIVERED,
    QUEUED,
    REFUSED,
    TELL_KIND,
    Tells,
    TellRefused,
    receipt_text,
    refused_body,
    tell_id,
)
from tldrack.launch_pick import AGENT_KINDS
from tldrack.review_service import UNAVAILABLE
from tldrack.lead.watcher import (
    ANSWER_EVENTS,
    NEVER_STARTED_SECONDS,
    TICK_SECONDS,
    TURN_STATES,
    brief_typed,
    observe,
    worker_facts,
)
from tldrack.origin_tip import fetched_tip
from tldrack.pane_typist import (
    FIRST_BRIEF_KIND,
    MESSAGE_KIND,
    STALE,
    UNSUBMITTED,
    WORKING_MARKER,
    PaneTypist,
    capture_pane,
    one_line,
    ours_in_input,
    plain,
    still_drafted,
    submit,
    typed_intact,
)

BODY_MAX = 600 * 1024
#: Step states that have no pull request a LEAD could merge.
NO_PR_STATES = ("pending", "spawning", "failed", "abandoned")
#: The longest a tell waits for its step's spawn to queue the brief it follows, well inside the CLI's own timeout.
TELL_WAIT_SECONDS = 20.0
#: Why a waiting line never reached its worker, when the worker's spawn attempt ended (§ A TELL WHILE ITS WORKER SPAWNS).
REPLACED = "its worker was replaced by a new spawn"
SPAWN_FAILED = "its worker's spawn failed"
RUN_ENDED = "the run ended"
STEP_ENDED = "its step is"
#: The longest tell, in characters: the route's body cap, at the six bytes JSON may spend on one (§ A LONG TELL).
TELL_MAX = 100_000
#: How much of a refused tell its receipt's row keeps: its start, then its length (`refused_copy`).
REFUSED_COPY_CHARS = 500


def refused_copy(text: str) -> str:
    """What a refused tell's queue row keeps of its text: a refused tell was never sent, so the row is a record of
    what was refused, never a second copy of a note up to the body cap. Its start, and its length when cut."""
    return text if len(text) <= REFUSED_COPY_CHARS else f"{text[:REFUSED_COPY_CHARS]}… ({len(text)} characters)"


#: How long a read of a repository's merged PRs (lead/merge.py `MergedHistory`) serves `lead status` and the watcher.
#: `lead merge` always reads afresh (lead/merge.py § CHECKS THAT NEVER STARTED).
HISTORY_SECONDS = 600.0
#: How soon a closed change step with no merge proof is asked of GitHub again when the task group's record cannot
#: say it merged (`_settle_merges`; lead/close.py § MERGE EVIDENCE). Its record saying merged asks at once.
SETTLE_RETRY_SECONDS = 300.0
#: Every `POST /lead/<verb>`; each is a `verb_<name>` method below. `launch` is the operator's (the rack's
#: LEAD fork and RESUME), the rest are the CLI's.
LEAD_VERBS = (
    "launch",
    "models",
    "status",
    "advance",
    "shadow",
    "whoami",
    "wait",
    "bind",
    "rekey",
    "start",
    "step",
    "spawn",
    "tell",
    "receipt",
    "drop",
    "question",
    "escalate",
    "close",
    "merge",
    "merge-mode",
    "ceiling",
    "peek",
    "abandon",
    "nudge",
    "end",
    "adopt",
    "cap",
    "base",
    "brief",
    "ask",
    "progress",
    "ready",
    "report",
    "lesson",
    "scope",
    "hold",
    "resume",
)
MAX_PLAN_BYTES = 256 * 1024
EDIT_TOOLS = frozenset({"Edit", "Write", "NotebookEdit", "MultiEdit", "apply_patch"})
#: The tool that starts a subagent (`Task` is its older name), and the one type that always runs on
#: its parent's model. Why a capped lead may not use it: owned by lead/models.py — see the note there.
AGENT_TOOLS = frozenset({"Agent", "Task"})
FORK_TYPE = "fork"
NO_PAIR = {"model": None, "worker_model": None}
WORKER_STAGES = ("research", "implement", "validate", "blocked", "failed")
SHA_RE = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,200}")
GIT_TIMEOUT = 30
#: Workers, playbook steps and a lead starting a picked plan use the CLI's automatic-approval mode.
#: What it means per CLI: owned by `tldrack/profiles.py`
#: `PERMISSION_ARGS` — see the note there.
WORKER_PERMISSION_MODE = "auto"
#: A queued line held this long shows on its step's `lead status` line (a flush is every 5 s).
WAITING_SHOWN_SECONDS = 60.0
#: The typist's queue kind of a lead's wake line (§ THE WAKE).
WAKE_KIND = "wake"
#: The kinds of line a LEAD run puts in the typist's queue, which it shares (pane_typist.py). A verb that lists or drops by a
#: session's name takes these alone: another session's message is no run's to read or take back.
LEAD_KINDS = (FIRST_BRIEF_KIND, TELL_KIND, WAKE_KIND)
#: Why an untyped wake line is taken back from a held run (§ THE WAKE, 0).
HELD_WAKE = "the run is held"
QUEUED_ID_RE = re.compile(r"T-(\d{1,12})")
#: The background wait (§ THE BACKGROUND WAIT): the longest one request blocks (the CLI asks again at once, so a
#: dead client holds a thread no longer than this), how often a blocked request reads the store again whatever it
#: was told, and how long after its last request a waiter still counts as armed.
WAIT_SLICE_MAX = 30.0
WAIT_POLL_SECONDS = 1.0
WAIT_ARMED_SECONDS = WAIT_SLICE_MAX + 15.0
WAITER_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
#: One event, one wake (§ THE BACKGROUND WAIT, 7): how long the pane path leaves an event to the background wait
#: that has it, or is about to, counted from the later of the handoff and the lead's last turn.
WAIT_GRACE_SECONDS = 90.0
#: How many superseded waiters per run are remembered, so each is told it was replaced and none takes the run back.
SUPERSEDED_KEPT = 16


#: Why a lead's key was revoked at `lead end` (lead/keys.py § WHEN IT CHANGES).
ENDED = "the run ended"
#: How long after a lead's pane was last refused for want of a key its pane shows REKEY.
REKEY_SHOWN_SECONDS = 3600.0
#: How long the operator's REKEY lets that pane bind with no evidence, or a CLI from before keys act from it.
#: Short, because an old CLI never binds: the grant, not a bind, has to end its pane-name authority.
REKEY_GRANT_SECONDS = 900.0
#: How many conversations a pane's relay named are kept per pane: the evidence a rebind reads (`note_heard`).
HEARD_MAX = 8
#: Where every refusal a rebind cannot fix points the lead (lead/keys.py § WHEN IT CHANGES, the operator's REKEY).
REKEY_HINT = (
    "the operator presses REKEY on this lead's pane (top left, beside the merge setting), then any `tldrack lead` call binds"
)
#: What a rebind with no pane needs, in a refusal's words (lead/keys.py § A PARKED LEAD).
PARK_PROOF = (
    "the shell names its conversation in $CLAUDE_CODE_SESSION_ID, and Claude's session index shows the lead's live "
    "pane parked that conversation"
)


@dataclass(frozen=True)
class Caller:
    """Who a `POST /lead/<verb>` came from (main.py reads every field off the request):
    - `session`: the session it names, its pane first and the body's `session` second: a hint for a lead, a
      worker's whole identity (as before keys);
    - `key`: the lead key it presented, a lead's whole authority (lead/keys.py owns why);
    - `pane`, `pane_id`: the session its `X-VC-Pane` resolved to, and that pane, and nothing else: what a
      rebind and an operator's grant read, never the body's word."""

    session: str | None = None
    key: str | None = None
    pane: str | None = None
    pane_id: str | None = None
    #: The CLI says it binds a key when asked (`binds: true` in the body): an operator's grant then asks it to
    #: bind rather than letting its pane act, which is only for a CLI from before keys (`_granted`).
    binds: bool = False


class KeylessError(LeadError):
    """A LEAD verb with no current key: a 403 whose `code` (`NO_KEY`) tells the CLI a rebind may fix it."""

    code = NO_KEY

    def __init__(self, message: str) -> None:
        super().__init__(message, 403)


@dataclass
class Bridge:
    """Everything the service needs from the running bridge, as plain callables."""

    rows: Callable[[], list[dict]]  # /snapshot session rows
    summaries: Callable[[], list[dict]]  # /snapshot `profiles`
    ranked: Callable[[], list[str]]  # launch_pick's order (best first)
    kind_of: Callable[[str], str | None]
    prepare_lineage: Callable[[], dict]
    # name, profile, prompt, lineage; `model=` / `subagent_model=` only when the launch names one
    spawn: Callable[..., tuple[int, dict]]
    kill: Callable[[str], tuple[int, dict]]
    restamp: Callable[[str, dict], bool]  # set a live session's lineage stamp
    worktree: Callable[[], Any]  # the mounted worktree plugin, or None
    closing: Callable[[str], str | None]  # a session's last assistant message
    notify: Callable[[str, str], None]  # one pointer push
    git: Callable[[list[str]], tuple[int, str]]
    start_dir: str | None
    accounts: Callable[[], list[str]] = list
    # Latest confirmed worker turn end (StatusStore.latest_turn), or None without a witness.
    worker_turn_end: Callable[[str], float | None] = lambda session: None
    last_tool_denied: Callable[[str, float], bool] = lambda session, ended: False
    # A lead's rack label from its run's title (session_names.py `title`); the label, or None.
    label_lead: Callable[[str, str], str | None] = lambda session, title: None
    label_worker: Callable[[str, str], None] = lambda session, prompt: None
    # A worker's rack label as the page shows it (session_names.py), or None: brief.step_line prints it.
    worker_label: Callable[[str], str | None] = lambda session: None
    #: The name a phone push may print for a session, or None for its tmux name: owned by `main.py` `push_labels`.
    push_name: Callable[[str], str | None] = lambda session: None
    on_change: Callable[[], None] = lambda: None
    #: `(old, new)`: a live session stays who it is under another lineage (`verb_adopt`). Called under `_typing`, so it starts no
    #: flush. session_tell.py § WHEN A SESSION TAKES ANOTHER LINEAGE.
    relineaged: Callable[[str, str], None] = lambda old, new: None
    #: `/lead/state` answers something new that no write of rack.sqlite says: owned by lead/shown.py — see the note there.
    on_shown: Callable[[], None] = lambda: None
    log: Callable[[str], None] = print
    # profiles.ProfileRegistry.model_refusal: why a profile cannot launch on a model pair, or None.
    model_refusal: Callable[..., str | None] = lambda profile, model=None, subagent_model=None: None
    hook_refusal: Callable[[str], str | None] = lambda _profile: None
    permission_refusal: Callable[[str, str], str | None] = lambda _profile, _mode: None
    # One `gh` call (lead/merge.py `run_gh`): (exit code, stdout, or the error). Only `lead merge` uses it, and
    # main.py wires the real one: a bridge built without it (a test) never reaches GitHub.
    gh: Callable[[list[str]], tuple[int, str]] = lambda argv: (127, "this bridge has no gh runner")
    # The pane, for `lead nudge` and the never-ran checks (§ A WORKER THAT NEVER RAN A TURN): a capture, an Enter
    # (None: pane_typist `submit`'s own tmux) and the pause between looks. A test's fakes replace all three.
    capture: Callable[[str], str | None] = capture_pane
    press_enter: Callable[[str], bool] | None = None
    sleep: Callable[[float], None] = time.sleep
    # The operator's page for an overdue wake (lead/stall.py): notify.py `NotifyDaemon.send_event`'s `(sent, reason)`.
    # A bridge built without it (a test) has no channel: every try reads as `unconfigured`.
    page: Callable[[str, str], tuple[bool, str]] = lambda title, body: (False, "unconfigured")
    # The plan mirror's `plan_for_path` (plans.py): the plan a run follows as last pushed, or None. `lead brief`
    # reads a step's later notes from it (lead/plan_link.py `notes_to_add`). A bridge with no mirror has none.
    plan_for_path: Callable[[object], dict | None] = lambda path: None
    # `(run, step)` → the lessons that step's brief shows, `{id, cue, lesson}` (lessons/assign.py `shown`). For the worker's
    # brief alone: that module owns why no lead may hear of them. A bridge with no lesson store has none.
    lessons_for: Callable[[str, str], list] = lambda run, step: []
    # Only the worker's own pane, on demand. project_map/brief.py owns the lookup and its receipt.
    shown_context: Callable[[Mapping, Mapping, int], str] | None = None
    result_hint: Callable[[Mapping, str], str | None] = lambda run, kind: None
    # `(session, pane id)` of the pane whose Claude parked this conversation into its background host, or None
    # (agent_index.py § A PARKED CONVERSATION). A bridge built without it (a test) knows no park.
    parked_pane: Callable[[str], tuple[str, str] | None] = lambda conversation: None
    # A worker's report that a lesson is wrong (lessons/service.py `wrong`), as `(status, body)`: what it sent, and its
    # (run, step), or None when no worker's pane sent it. A bridge built without it (a test) keeps no lessons.
    lesson_wrong: Callable[[Mapping[str, Any], tuple[str, str] | None], tuple[int, dict]] = lambda said, worker: (
        503,
        {"ok": False, "error": "this bridge keeps no lessons"},
    )


class LeadService:
    def __init__(
        self,
        *,
        runs: LeadRuns,
        inbox: Inbox,
        typist: PaneTypist,
        gate: SubscriptionGate,
        bridge: Bridge,
        run_root: Path,
        routing_table: Callable[[], dict] = routing.load_routing,
        clock: Callable[[], float] = time.time,
        models: LeadModels | None = None,
        keys: LeadKeys,
        stall_seconds: float = stall.DEFAULT_STALL_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
        reviews: LeadReviews | None = None,
    ) -> None:
        # A service built without them (a test) has no reviewer: no launch may name reviews, and none is ever sent.
        self.reviews = reviews if reviews is not None else LeadReviews(runs, clock=clock)
        self.runs, self.inbox, self.typist, self.gate, self.bridge = runs, inbox, typist, gate, bridge
        self.keys = keys
        self._tells: Tells | None = None
        self.run_root = run_root
        self._routing = routing_table
        self._clock = clock
        self.shadow = LeadShadow(runs, monotonic)
        # None (a test-built service): no pair, so a launch names no model, as before lead/models.py.
        self.models = models
        self._roles: dict[str, tuple] = {}
        self._lead_ids: dict[str, str] = {}  # live lead session → its identity, which keys its merge setting
        self._met: frozenset[tuple[str, str | None]] | None = None  # the sessions `meet` last read the roles for
        self._meeting = threading.Lock()  # held by `meet` across its look and its read, so no older one lands last
        self._last_runs: dict[str, str] = {}  # identity of a live lead with no open run → the run it ended last
        # (session, pane id) → the conversations that pane's own relay named, newest last: a rebind's evidence.
        self._heard: dict[tuple[str, str], list[str]] = {}
        self._grants: dict[str, tuple[str, float]] = {}  # lead identity → (the session REKEY granted, when)
        self._refused: dict[str, float] = {}  # lead identity → when its pane was last refused for want of a key
        self._capped: set[str] = set()  # live leads launched with a forced subagent model
        # Open run id → its `/snapshot` `plan` chip, or None with no eligible step: `plan_progress`, folded once a
        # refresh from the steps `_refresh_roles` already reads, so a snapshot poll never queries a step.
        self._progress: dict[str, dict | None] = {}
        self._history = MergedHistory(self._gh, clock)
        # (run, step) → when `_settle_merges` last asked GitHub about that closed step's PR, and what it saw merged.
        self._settled: dict[tuple[str, str], tuple[float, bool]] = {}
        self._lock = threading.Lock()
        # (run, step) of each `lead merge` running now: a second one of the same step waits its turn (verb_merge).
        self._merging: set[tuple[str, str]] = set()
        self._merging_lock = threading.Lock()
        self._gh_end = threading.local()  # `.at`: the end of the `lead merge` this thread runs, else None (`_gh`)
        # Held by every flush of the typist and by what must not race one (§ A WORKER THAT NEVER RAN A TURN).
        self._typing = threading.Lock()
        # (run, step) → the lock a spawn of that step holds from its claim to its brief, and a tell to it takes:
        # neither lands inside the other (§ A TELL WHILE ITS WORKER SPAWNS). Taken before `_typing`, never after it.
        self._spawns: dict[tuple[str, str], threading.Lock] = {}
        #: The tells each step's worker was shown by a refusal (§ READY WITH A TELL UNREAD). A restart shows one again.
        self._unread: dict[tuple[str, str], set[int]] = {}
        self._group_locks: dict[str, threading.Lock] = {}
        # run → its spawns in flight, and the runs whose base is moving: never both (`_base_settled`, `_base_moving`).
        self._spawning: dict[str, int] = {}
        self._rebasing: set[str] = set()
        # run → (the armed waiter's token, when it last asked), and the tokens it replaced (§ THE BACKGROUND WAIT).
        self._waiters: dict[str, tuple[str, float]] = {}
        self._superseded: dict[str, list[str]] = {}
        # run → (the newest event a wait answered with, when, and the waiter it went to): § THE BACKGROUND WAIT, 5
        self._handed: dict[str, tuple[int, float, str]] = {}
        self._turn_seen: dict[str, float] = {}  # run → when its lead was last seen mid-turn (§ THE BACKGROUND WAIT, 7)
        self._harness_seen: dict[str, float] = {}  # run → when its lead last acted by key (§ THE BACKGROUND WAIT, 8)
        # An overdue wake's episodes, beside the run folders so a restart keeps them (lead/stall.py), and each open
        # episode's row view, which `/snapshot` reads on every build without touching the store.
        self.stall_seconds = stall_seconds
        self.stalls = stall.StallBook(run_root / "stalls.json", log=bridge.log)
        self._stalled: dict[str, dict] = {}
        self._seen_live: frozenset[tuple[str, str | None]] | None = None  # `note_live`; None before the first snapshot
        # Each held run's `hold_view`, refreshed on every tick and at `lead hold` / `lead resume`: `/snapshot` reads it on
        # every build without touching the store (runs.py § A HELD RUN).
        self._held: dict[str, dict] = {}
        # When the watcher last ticked, on the wall clock and on `monotonic`: their two deltas tell the machine's
        # sleep from a slow tick (lead/stall.py `slept`). None until this bridge's first tick, which is no sleep:
        # a restart keeps the persisted clocks.
        self._monotonic = monotonic
        self._last_tick: tuple[float, float] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        inbox.add_listener(runs.on_decision)

    # ── identity ──────────────────────────────────────────────────────────────

    @property
    def tells(self) -> Tells:
        """The tell receipts (lead/tells.py), over whichever typist this service types through now."""
        if self._tells is None or self._tells.typist is not self.typist:
            self._tells = Tells(self.typist, self._clock)
        return self._tells

    def _live(self) -> dict[str, dict]:
        return {r["session"]: r for r in self.bridge.rows() if r.get("live") and isinstance(r.get("session"), str)}

    @staticmethod
    def _identity(row: Mapping | None) -> str | None:
        return ((row or {}).get("lineage") or {}).get("id")

    def _caller(self, caller: str | None, live: Mapping[str, dict]) -> dict:
        if not caller or not NAME_RE.fullmatch(caller):
            raise LeadError("run this from your rack session (no tmux pane was named)", 403)
        row = live.get(caller)
        if row is None or self._identity(row) is None:
            raise LeadError(f"'{caller}' is not a live rack session with a lineage stamp", 403)
        return row

    def key_identity(self, key: object) -> str | None:
        """The lead identity a presented key speaks for, or None. main.py asks it for `/plan/mine`."""
        return self.keys.identity_for(key)

    def _key_identity(self, caller: Caller, live: Mapping[str, dict]) -> str:
        """The lead identity a LEAD verb acts for: the caller's key, never its pane (lead/keys.py owns why). The
        one exception is the operator's: a pane its REKEY granted, while it waits for a key (`_granted`)."""
        identity = self.keys.identity_for(caller.key)
        if identity is not None and self._ended_since_issued(identity):
            self.keys.revoke(identity, ENDED)  # `verb_end` stopped between the end and the revoke
            identity = None
        if identity is None:
            granted = self._granted(caller, live)
            if granted is not None:
                return granted
            pane_identity = self._identity(live.get(caller.pane or ""))
            if pane_identity in self.runs.lead_identities():
                self._refused[str(pane_identity)] = self._clock()
            raise KeylessError(self._keyless(caller, live))
        # Redundant on purpose: a key presented from the pane of ANOTHER agent of the rack (a worker, another
        # lead) is a leaked key, whatever it verifies as. A pane of no role (a host the conversation moved to,
        # a plain shell) is fine: that is the move the key exists for.
        row = live.get(caller.session or "")
        other = self._identity(row)
        if other is not None and other != identity and (other in self.runs.lead_identities() or self._worker_lineage(other)):
            if self._unfinished_adoption(identity, other):
                raise KeylessError(f"'{caller.session}' never finished adopting that run: its CLI binds this lead's own key back")
            raise LeadError(f"'{caller.session}' is another agent of the rack: a lead's key speaks only for its own lead", 403)
        return identity

    def _unfinished_adoption(self, key_identity: str, pane_identity: str) -> bool:
        """The key an adoption issued to this pane's conversation, while the pane still wears the identity it was
        adopted FROM: the restamp after the issue never happened (`verb_adopt`)."""
        conversation = (self.keys.record(key_identity) or {}).get("conversation")
        return self.keys.taken_over_from(conversation) == pane_identity

    def _keyless(self, caller: Caller, live: Mapping[str, dict]) -> str:
        if caller.key is not None:
            return (
                "this lead key is not current: the run was resumed or adopted by another session, or the run ended. "
                f"From the lead's own rack pane the CLI binds a current one by itself; if that is refused, {REKEY_HINT}"
            )
        if self._identity(live.get(caller.pane or "")) in self.runs.lead_identities():
            return (
                f"'{caller.pane}' is a lead with no key for this conversation: the CLI binds one by itself from its "
                f"pane. When it cannot (the CLI names no conversation, the hooks never named it, a CLI from before "
                f"lead keys), {REKEY_HINT}"
            )
        needs = (
            "a LEAD verb needs the lead's key, which `tldrack lead` reads for the lead's own conversation: "
            "a session or pane name alone is no lead's authority. "
        )
        if caller.pane is None:
            return needs + (
                "This shell is in no rack pane. A lead that Claude moved to its background host gets a key by "
                f"itself, from the park Claude recorded ({PARK_PROOF}). Any other lead locked out of its run runs "
                f"its call in its own pane: {REKEY_HINT}"
            )
        return needs + f"A lead locked out of its run: {REKEY_HINT}"

    def _ended_since_issued(self, identity: str) -> bool:
        """Did this identity's run end after its key was issued, with no run open since? Then the key is dead."""
        if self.runs.run_for_lead(identity) is not None:
            return False
        issued = (self.keys.record(identity) or {}).get("issued_at")
        return issued is not None and any(
            r["lead_identity"] == identity and r["state"] != "open" and (r.get("ended_at") or 0) > issued
            for r in self.runs.runs(open_only=False)
        )

    def _granted(self, caller: Caller, live: Mapping[str, dict]) -> str | None:
        """The identity the operator's REKEY granted to the caller's PANE (never a body's session), while that
        pane still wears it (lead/keys.py § WHEN IT CHANGES)."""
        if caller.pane is None or caller.binds:
            return None
        identity = self._identity(live.get(caller.pane))
        return identity if identity is not None and self._grant(identity) == caller.pane else None

    def _grant(self, identity: str) -> str | None:
        """The session the operator's REKEY granted this identity, while the grant lasts (`REKEY_GRANT_SECONDS`)."""
        with self._lock:
            grant = self._grants.get(identity)
            if grant is not None and self._clock() - grant[1] >= REKEY_GRANT_SECONDS:
                del self._grants[identity]
                grant = None
        return grant[0] if grant is not None else None

    def _forget_heard(self, conversation: object) -> None:
        """A conversation rotated away from a key is no pane's evidence any more (`note_heard`)."""
        if not conversation_ok(conversation):
            return
        named = str(conversation).lower()
        with self._lock:
            for heard in self._heard.values():
                if named in heard:
                    heard.remove(named)

    def _forget_gone(self, live: Mapping[str, dict]) -> None:
        """A killed pane's relay is no evidence for the next agent to wear its name (`note_heard`)."""
        with self._lock:
            for key in [key for key in self._heard if key[0] not in live]:
                del self._heard[key]

    def _issue(self, identity: str, conversation: str | None, why: str, **kwargs: Any) -> tuple[int, str]:
        """`LeadKeys.issue`, and the conversation it rotated away stops being any pane's evidence."""
        before = (self.keys.record(identity) or {}).get("conversation")
        issued = self.keys.issue(identity, conversation, why, **kwargs)
        if before and before != (conversation or "").lower():
            self._forget_heard(before)
        return issued

    def note_heard(self, session: str, pane_id: str, conversation: object) -> None:
        """A hook whose session was resolved from its pane named this conversation (main.py `/hook`). Only that
        path calls this: it is a rebind's evidence, and a `?session=` hook is anyone's word."""
        if not conversation_ok(conversation) or not pane_id or len(pane_id) > 64:
            return
        named = str(conversation).lower()
        with self._lock:
            heard = self._heard.setdefault((session, pane_id), [])
            if heard and heard[-1] == named:
                return
            if named in heard:
                heard.remove(named)
            heard.append(named)
            del heard[:-HEARD_MAX]

    def _parked(self, conversation: object) -> tuple[str, str] | None:
        """`(session, pane id)` of the pane whose Claude parked this conversation into its background host, or
        None: the bridge's own reading of Claude's index, never the caller's word (lead/keys.py § A PARKED LEAD)."""
        return self.bridge.parked_pane(str(conversation).lower()) if conversation_ok(conversation) else None

    def _parked_lead(self, conversation: object) -> str | None:
        """The lead whose live pane parked this conversation, or None."""
        found = self._parked(conversation)
        identity = self._identity(self._live().get(found[0])) if found is not None else None
        return identity if identity is not None and identity in self.runs.lead_identities() else None

    def _worker_lineage(self, identity: str) -> bool:
        return any(
            s.get("worker_lineage") == identity and s["state"] not in FINAL
            for run in self.runs.runs()
            for s in self.runs.steps(run["id"])
        )

    def _lead(self, caller: Caller, live: Mapping[str, dict]) -> tuple[dict | None, dict]:
        """The lead's live row (None while its conversation runs outside the rack) and its open run."""
        identity = self._key_identity(caller, live)
        run = self.runs.run_for_lead(identity)
        if run is None:
            raise LeadError("this lead leads no open run (`tldrack lead start` or `adopt`)", 409)
        return self._seen_lead(run, live), self.runs.run(run["id"])

    def _seen_lead(self, run: Mapping, live: Mapping[str, dict]) -> dict | None:
        """The run's lead row, found by its identity: `lead_session` follows it when the lead's session changed."""
        row = self._lead_row(run, live)
        if row is not None and run["lead_session"] != row["session"]:
            self.runs.set_run(run["id"], lead_session=row["session"])
        return row

    def _worker(self, caller: Caller, live: Mapping[str, dict]) -> tuple[dict, dict, dict]:
        row = self._caller(caller.session, live)
        step = self.runs.worker_step(caller.session, self._identity(row))
        if step is None:
            raise LeadError(f"'{caller.session}' is not a worker on an open LEAD run", 403)
        return row, self.runs.run(step["run_id"]), step

    def _identity_row(self, identity: str, live: Mapping[str, dict]) -> dict | None:
        return next((r for r in live.values() if self._identity(r) == identity), None)

    def _lead_row(self, run: Mapping, live: Mapping[str, dict]) -> dict | None:
        return self._identity_row(run["lead_identity"], live)

    # ── the worktree plugin ───────────────────────────────────────────────────

    def _wt(self, method: str, path: str, body: dict | None = None, *, repo: str | None = None) -> tuple[int, dict]:
        """One worktree-plugin call. `repo` is the run's repository key: it rides in the query (GET) or the
        body (POST), the two places the plugin's router reads it. None sends none, so the plugin's first
        repository answers, as it did for every run before runs named one."""
        plugin = self.bridge.worktree()
        if plugin is None:
            return 503, {"error": "the worktree plugin is not mounted"}
        try:
            if method == "POST":
                result = plugin.handle_post(path, {}, {**(body or {}), **({"repo": repo} if repo else {})})
            else:
                result = plugin.handle_get(path, {"repo": [repo]} if repo else {})
        except Exception as err:  # a plugin fault is a refusal here, never a bridge crash
            return 500, {"error": f"worktree plugin: {type(err).__name__}: {err}"[:300]}
        status, payload = result[0], result[1]
        return status, payload if isinstance(payload, dict) else {}

    def _groups(self, repo: str | None = None) -> dict[str, dict]:
        status, payload = self._wt("GET", "/groups", repo=repo)
        groups = payload.get("groups") if status == 200 else None
        return {g["id"]: g for g in groups if isinstance(g, dict) and "id" in g} if isinstance(groups, list) else {}

    def _workers(
        self, run: Mapping, groups: Mapping[str, dict] | None = None, steps: Sequence[Mapping] | None = None
    ) -> dict[str, dict]:
        """Branch → the task group's worker record, with every merge the bridge made laid over it (runs.py
        `merged_overlay`), so each reader (NEXT, spawn, close, the watcher) sees such a merge at once, and every
        report step's stage (`stage_overlay`). `groups`, `steps`: the run's, when already read."""
        group = (groups if groups is not None else self._groups(run.get("repo"))).get(run.get("group_id") or "")
        plain = {w["branch"]: w for w in (group or {}).get("workers", []) if isinstance(w, dict)}
        steps = self.runs.steps(run["id"]) if steps is None else steps
        merged = stage_overlay(steps, merged_overlay(steps, plain))
        return ci_overlay(merged, lambda url: self._repo_checks(url, run["base"], max_age=HISTORY_SECONDS))

    def _repo_checks(self, pr_url: str, base: str, *, max_age: float) -> bool | None:
        """Do the repository's recent merged PRs into `base` carry checks? None when gh cannot say (lead/merge.py
        § CHECKS THAT NEVER STARTED)."""
        where = repo_of(pr_url)
        return self._history.checks(where[0], base, max_age=max_age) if where else None

    def _trees(self, repo: str | None = None) -> dict[str, dict]:
        status, payload = self._wt("GET", "/state", repo=repo)
        rows = payload.get("worktrees") if status == 200 else None
        return {r["branch"]: r for r in rows if isinstance(r, dict) and r.get("branch")} if isinstance(rows, list) else {}

    def served_repositories(self) -> list[dict] | None:
        """The repositories that the worktree plugin serves, for the project map (project_map/scope.py)."""
        return self._repos()

    def _repos(self) -> list[dict] | None:
        """The plugin's `/repos` rows (key, label, `~`-collapsed path and worktree root, default), or None
        when no plugin that names repositories is mounted (none at all, or one from before `/repos`)."""
        status, payload = self._wt("GET", "/repos")
        rows = payload.get("repos") if status == 200 else None
        if not isinstance(rows, list):
            return None
        return [r for r in rows if isinstance(r, dict) and isinstance(r.get("key"), str) and isinstance(r.get("path"), str)]

    @staticmethod
    def _default_repo(repos: list[dict]) -> dict | None:
        return next((r for r in repos if r.get("default")), repos[0] if repos else None)

    def _repo_of_path(self, value: str, repos: list[dict]) -> dict | None:
        """The served repository `value` is inside: its main checkout, its worktree root, or (asked of git)
        any worktree of it. None for anything else, a relative path included."""
        target = _absolute(value)
        if target is None:
            return None
        bases = [(r, [b for b in (_absolute(r["path"]), _absolute(r.get("worktree_root"))) if b]) for r in repos]
        # A served checkout can itself contain another served checkout.
        matches = ((row, base) for row, roots in bases for base in roots if target == base or base in target.parents)
        closest = max(matches, key=lambda pair: len(pair[1].parts), default=None)
        if closest is not None:
            return closest[0]
        code, common = self.bridge.git(["git", "-C", str(target), "rev-parse", "--path-format=absolute", "--git-common-dir"])
        main = _absolute(common.strip()) if code == 0 and common.strip() else None
        if main is None:
            return None
        return next((row for row, _roots in bases if main.parent == _absolute(row["path"])), None)

    def _resolve_repo(self, wanted: object, row: Mapping) -> str | None:
        """The repository a new run leads, as the plugin's key. `--repo` (a key or a path) wins; else the
        repository the lead's working directory is in, when the plugin serves it; else the plugin's first.

        Stored on the run (rack_db.py V4) and sent on every plugin call the run makes, so the run stays on
        its repository if the operator reorders `plugins.worktree.repos` later. None only when no plugin
        names repositories: the run then sends none, which is exactly what runs did before this."""
        if wanted is not None and (not isinstance(wanted, str) or not wanted.strip() or len(wanted) > 4096):
            raise LeadError("--repo is a repository key or a path")
        repos = self._repos()
        if not repos:
            if wanted is not None:
                raise LeadError(
                    "the worktree plugin names no repositories (not mounted, or too old): restart the bridge, "
                    "or start without --repo",
                    503,
                )
            return None
        if wanted is not None:
            found = next((r for r in repos if r["key"] == wanted), None) or self._repo_of_path(wanted, repos)
            if found is None:
                served = ", ".join(f"{r['key']} ({r.get('path')})" for r in repos)
                raise LeadError(
                    f"the worktree plugin does not serve {wanted!r}. It serves: {served}. A repository is added "
                    "to `plugins.worktree.repos` in the operator's settings.json, then the bridge restarted",
                )
            return found["key"]
        cwd = row.get("cwd")
        found = self._repo_of_path(cwd, repos) if isinstance(cwd, str) else None
        return (found or self._default_repo(repos) or {}).get("key")

    def repository_root(self, key: str) -> str | None:
        """The main checkout of the repository with this key, or None when the worktree plugin serves none."""
        row = next((r for r in self._repos() or [] if r["key"] == key), None)
        root = _absolute(row["path"]) if row is not None else None
        return str(root) if root is not None else None

    def repository_keys(self) -> list[str]:
        """The key of every repository the worktree plugin serves."""
        return [r["key"] for r in self._repos() or []]

    def _repo_root(self, run: Mapping) -> str:
        """The main checkout of the run's repository: where its workers branch from. A run with no repo
        (started before V4, or on a plugin without `/repos`) reads as the plugin's first repository."""
        key = run.get("repo")
        repos = self._repos()
        if repos:
            row = next((r for r in repos if r["key"] == key), None) if key else self._default_repo(repos)
            if row is None:
                raise LeadError(
                    f"{run['id']} leads {key}, which the worktree plugin no longer serves (`plugins.worktree.repos`)",
                    409,
                )
            root = _absolute(row["path"])
            if root is not None:
                return str(root)
        if key:
            raise LeadError(f"{run['id']} leads {key}, but the worktree plugin names no repositories", 503)
        if not self.bridge.start_dir:
            raise LeadError("the bridge has no start dir to branch from", 503)
        return self.bridge.start_dir

    def _repo_line(self, run: Mapping) -> str:
        """`lead status`'s repository: the label and key, or what a run with none reads as."""
        repos = self._repos() or []
        key = run.get("repo")
        row = next((r for r in repos if r["key"] == key), None) if key else self._default_repo(repos)
        if row is None:
            return f"{key} (not served by the worktree plugin)" if key else "the worktree plugin's first repository"
        name = f"{row.get('label') or row['key']} ({row['key']}) · {row.get('path')}"
        return name if key else f"{name} (the first repository: this run names none)"

    def _origin_base(self, run: Mapping, *, spawning: bool = False) -> str:
        base = run["base"]
        root = self._repo_root(run)
        sha = fetched_tip(self.bridge.git, root, base)
        if sha is None:
            if spawning:
                # Only a successful remote lookup with no matching ref proves absence. A transport failure proves nothing.
                code, _ = self.bridge.git(
                    ["git", "-C", root, "ls-remote", "--exit-code", "--heads", "origin", f"refs/heads/{base}"]
                )
                if code == 2:
                    raise LeadError(
                        f"origin/{base} is missing. If a merge deleted the plan branch, ask the operator to restore it "
                        "at that pull request's verified merge commit before retrying the spawn.",
                        409,
                    )
            raise LeadError(f"could not fetch origin/{base}", 503)
        return sha

    def checkout_of(self, run: Mapping, fetch: bool) -> str | None:
        """Where the run's commits are, its base fetched first when asked, or None. For the final review, which reads git
        and refuses nothing: a base that could not be fetched is read as it was fetched last."""
        try:
            if fetch:
                with contextlib.suppress(LeadError):
                    self._origin_base(run)
            return self._repo_root(run)
        except LeadError:
            return None

    # ── dispatch ──────────────────────────────────────────────────────────────

    def handle(
        self,
        verb: str,
        payload: Mapping[str, Any],
        caller: str | None,
        key: str | None = None,
        pane: tuple[str, str] | None = None,
    ) -> tuple[int, dict]:
        """One verb. `caller` is the session the request names (its pane first, the body second), `key` the lead
        key it carried, `pane` its `(X-VC-Pane, the session that pane resolved to)` or None. main.py reads all
        three off the request (`Caller` owns what each may decide; lead/keys.py which verbs a key reaches)."""
        handler = getattr(self, f"verb_{verb.replace('-', '_')}", None)
        if handler is None:
            return 404, {"ok": False, "error": f"no lead verb '{verb}'"}
        try:
            if key is not None and verb not in KEYED_VERBS:
                whose = "the operator's" if verb in OPERATOR_VERBS else "a worker's" if verb != BIND_VERB else "the pane's"
                raise LeadError(f"'{verb}' is {whose} verb: a lead's key never reaches it", 403)
            who = Caller(caller, key, pane[1] if pane else None, pane[0] if pane else None, payload.get("binds") is True)
            # A background rehearsal must not acknowledge a wake, even if it left an advisory.
            if verb == "whoami" and payload.get("rehearsal") is True:
                return handler(payload, who)
            if verb == "tell" and "rehearsal" in payload:
                answer = handler(payload, who)
                self.bridge.on_change()
                return answer
            status, body = handler(payload, who)
            if verb == "shadow" or (verb == "advance" and "apply" not in payload):
                return status, body  # measurement and previews never acknowledge a wake
            if verb in KEYED_VERBS and verb != "wait" and status < 400:
                self._lead_acted(who, verb, payload)
        except InboxError as err:
            code = getattr(err, "code", None)
            return err.status, {"ok": False, "error": str(err), **({"code": code} if isinstance(code, str) else {})}
        if verb != "wait" or body.get("acked") is not None:
            self.bridge.on_change()  # a wait's re-ask every half minute changes nothing a page shows
        return status, body

    # ── the operator's door: launch / resume ───────────────────────────────────

    def _pair(self) -> dict:
        return self.models.pair() if self.models is not None else dict(NO_PAIR)

    def verb_models(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`POST /lead/models {model?, worker_model?}` — the operator's standing pair (lead/models.py).
        Refused from a rack pane: an agent does not pick its own worker's model. A label, like every
        caller check here (see the module docstring)."""
        if caller.session is not None:
            raise LeadError("the LEAD model pair is the operator's: set it from the rack UI's LEAD row", 403)
        if self.models is None:
            raise LeadError("this bridge keeps no LEAD model pair", 503)
        try:
            pair = self.models.set(payload)
        except ValueError as err:
            raise LeadError(str(err)) from err
        self.bridge.on_shown()
        return 200, {"ok": True, **pair}

    def verb_launch(self, payload: Mapping[str, Any], _caller: Caller) -> tuple[int, dict]:
        """`POST /lead/launch {profile, resume?, model?, worker_model?, reviews?}` — a new LEAD (or a fresh one
        for a run whose lead is gone). Both agent kinds require a subscription. The Claude model pair: a
        RESUME takes its run's, a new lead the request's keys over the standing pair (lead/models.py).
        `reviews`: what this lead's run may have
        reviewed, chosen by the operator from the picked plan (lead/review_choice.py); a RESUME takes its run's."""
        payload = renamed(payload)  # a legacy `crew_model` key (lead/models.py, step 6.8)
        wanted = payload.get("profile")
        if not isinstance(wanted, str) or not wanted:
            raise LeadError('profile is required ("auto" or a Claude or Codex profile id)')
        resume = payload.get("resume")
        plan_path = payload.get("plan_path") if resume is None else None
        mode = WORKER_PERMISSION_MODE if plan_path is not None else None
        profile = self._pick_lead(payload, mode) if wanted == "auto" else wanted
        if profile is None:
            raise LeadError("no Claude or Codex account is available right now", 503)
        kind = self.bridge.kind_of(profile)
        if kind not in AGENT_KINDS:
            raise LeadError("a coordinator needs a Claude or Codex subscription")
        if why := self._lead_refusal(profile, mode):
            raise LeadError(why)
        refusal = self.gate.refusal(profile)
        if refusal:
            raise LeadError(refusal, 403)
        live = self._live()
        run = None
        if resume is not None:
            run = self.runs.run(str(resume))
            if run["state"] != "open":
                raise LeadError(f"{resume} has ended", 409)
            if self._lead_row(run, live) is not None:
                raise LeadError(f"{resume} already has a live coordinator", 409)
            lineage = {"id": run["lead_identity"]}
        else:
            lineage = self.bridge.prepare_lineage()
        if kind == "codex":
            if run is None and any(payload.get(k) is not None for k in NO_PAIR):
                raise LeadError("a Codex coordinator uses its profile's model and effort")
            pair = NO_PAIR
        elif run is not None:
            pair = {"model": run.get("lead_model"), "worker_model": run.get("worker_model")}
        else:
            pair = {**self._pair(), **{k: payload[k] for k in ("model", "worker_model") if k in payload}}
        refusal = pair_error(pair["model"], pair["worker_model"]) or self.bridge.model_refusal(
            profile, pair["model"], pair["worker_model"]
        )
        if refusal:
            raise LeadError(refusal)
        models = {key: value for key, value in (("model", pair["model"]), ("subagent_model", pair["worker_model"])) if value}
        name = lead_name(profile, self._clock(), live)
        # A plan the operator picked (the PLANS page): its path, as the handler read it from the mirror. The
        # mirror takes any path a local caller pushed, and this one is about to sit in a command a lead will
        # run, so it passes the allow-list for a path in a prompt first (plan_ask.py owns the rule and the why).
        if plan_path is not None:
            try:
                plan_path = plan_ask.path_for_prompt(plan_path, plan_ask.PATH_MAX, "that plan's path", absolute=True)
            except PlanError as err:
                raise LeadError(f"{err}. Start the coordinator without a plan and name it yourself") from err
        approval = self._launch_reviews(payload, plan_path)
        # A resumed run's boundary rides in the new lead's first line; an unrecorded one is asked for below.
        scope = brief.scope_words(run.get("scope"), self._scope_question(run)) if run is not None else None
        # A RESUME changes who leads, never the hold (runs.py § A HELD RUN): the new lead hears it in its first line.
        first = brief.launch_prompt(run["id"] if run else None, plan_path, scope, run.get("hold") if run else None)
        # The lead's key, bound to the conversation this launch names, is on disk before Claude starts, so its
        # first command finds it (lead/keys.py). A RESUME re-issues the run's identity: whatever conversation held
        # the run's key before (a lead resumed in another host) loses it here.
        conversation = new_conversation() if kind == "claude" else None
        if conversation is not None:
            try:
                self._issue(lineage["id"], conversation, "resume" if run is not None else "launch")
            except KeyWriteError as err:
                raise LeadError(f"{err}: no coordinator was started", 503) from err
        elif run is not None:
            previous = (self.keys.record(lineage["id"]) or {}).get("conversation")
            self.keys.revoke(lineage["id"], "resume")
            self._forget_heard(previous)
        status, body = self.bridge.spawn(name, profile, first, lineage, conversation=conversation, permission_mode=mode, **models)
        if status >= 400:
            self.keys.revoke(lineage["id"], "the launch failed")
            return status, {"ok": False, "error": body.get("error") or "spawn failed"}
        self.runs.note_lead(lineage["id"], name, profile, reviews=approval)
        bound = approval if run is None else run.get("reviews")
        failed: str | None = None
        if run is not None:
            self.runs.set_run(run["id"], lead_session=name, profile=profile)
            self.runs.event(run["id"], "resumed", None, {"session": name})
            self.bridge.label_lead(name, run["title"])
            if run.get("scope") is None:
                # The key reaches the lead through status; a failed ask is said, and status asks again.
                failed = self._ask_scope_after(self.runs.run(run["id"]))[1]
        self._refresh_roles(self._live())
        return 201, {
            "ok": True,
            "session": name,
            "profile": profile,
            "run": run["id"] if run else None,
            **pair,
            **({"reviews": bound["choice"]} if bound is not None else {}),
            **({"scope_ask_failed": failed} if failed else {}),
        }

    def _launch_reviews(self, payload: Mapping[str, Any], plan_path: str | None) -> dict | None:
        """The approval a launch carries, refused BEFORE any key or session exists, or None: manual only. main.py has
        checked the decision secret, and `plan_path` is the mirror's, never the request's."""
        if "reviews" not in payload:
            return None
        if payload.get("resume") is not None:
            raise LeadError("a RESUME keeps its run's reviews: it may not name any")
        try:
            choice = clean_choice(payload["reviews"])
        except ChoiceRefused as err:
            raise LeadError(f"reviews: {err}") from err
        if not self.reviews.switched_on():
            raise LeadError(UNAVAILABLE["off"], 503)
        mirrored = self.bridge.plan_for_path(plan_path) if plan_path is not None else None
        if mirrored is None:
            raise LeadError("reviews are chosen from a plan: name it")
        why = choice_issue(choice, mirrored)
        if why is not None:
            raise LeadError(f"{why}: choose the reviews again", 409)
        return {"plan_key": mirrored["key"], "choice": choice}

    def _lead_refusal(self, profile: str, mode: str | None) -> str | None:
        return self.bridge.hook_refusal(profile) or (self.bridge.permission_refusal(profile, mode) if mode else None)

    def _pick_lead(self, payload: Mapping, mode: str | None) -> str | None:
        kinds = ("claude",) if any(payload.get(k) is not None for k in NO_PAIR) else AGENT_KINDS
        candidates = [p for p in self.bridge.ranked() if self.bridge.kind_of(p) in kinds]
        # If every candidate refuses, show the operator the first one's reason.
        return next((p for p in candidates if not self._lead_refusal(p, mode)), candidates[0] if candidates else None)

    # ── the lead's verbs ──────────────────────────────────────────────────────

    def verb_status(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        live = self._live()
        identity = self._key_identity(caller, live)
        run = self.runs.run_for_lead(identity)
        if run is not None:
            self._seen_lead(run, live)
            run = self.runs.run(run["id"])
        if run is None:
            orphans = [r for r in self.runs.runs() if self._lead_row(r, live) is None]
            text = brief.status_text(
                None,
                accounts=self.bridge.accounts(),
                merge=self.runs.merge_mode(identity),
                ceiling=self.runs.ceiling(identity),
                steps=[],
                step_lines=[],
                questions=[],
                open_decisions=[],
                resolved=[],
                events=[],
                actions=[],
                orphans=orphans,
            )
            return 200, {"ok": True, "run": None, "text": text, "orphans": [o["id"] for o in orphans]}
        # The CLI reconciles this proof after status (lead/plan_link.py).
        self._settle_merges(run, self._workers(run))
        if run.get("scope") is None:  # a run with no recorded scope learns it from the operator, once
            self._ask_scope(run)
            run = self.runs.run(run["id"])
        view = self._view(run, live)
        wake = self._wake_of(run, live)  # before the read below marks the events shown
        events, shadow_choice = self.shadow.take_for_status(run, view)
        wait = self.wait_view(run["id"])
        text = brief.status_text(
            run,
            accounts=self.bridge.accounts(),
            step_limit=view["step_limit"],
            merge=view["merge"],
            ceiling=self.runs.ceiling(run["lead_identity"]),
            steps=view["steps"],
            step_lines=view["lines"],
            questions=view["questions"],
            open_decisions=view["decisions"],
            resolved=view["resolved"],
            events=events,
            actions=view["next"],
            worker_live=view["worker_live"],
            repo=self._repo_line(run),
            # A line a flush is about to type is not news; `--json` below carries every one.
            queued=[item for item in view["queued"] if item["age"] >= WAITING_SHOWN_SECONDS],
            question_shown=QUESTION_SHOWN,
            wait=wait,
            scope_asked=self._scope_question(run),
            outside=view["outside"],
            wake=wake,
            stalled=self._stalled_view(run["id"]),
            hold=run.get("hold"),
        )
        if shadow_choice and not shadow_choice.status_bytes:
            shadow_choice.status_bytes = len(text.encode())
        return 200, {
            "ok": True,
            "run": run["id"],
            "text": text,
            "next": view["next"],
            "step_limit": view["step_limit"],
            # Whole, never cut: `--json` is what a lead reads when the text above shortened one.
            "questions": [
                {key: q[key] for key in ("id", "step_id", "blocking", "assumption", "text")} for q in view["questions"]
            ],
            "queued": [{**item, "id": f"T-{item['id']}"} for item in view["queued"]],
            "repo": run.get("repo"),
            "base": run["base"],
            "merge": view["merge"],
            "wait": wait,
            "scope": run.get("scope"),
            "hold": run.get("hold"),
            "wake": wake,
        }

    def verb_shadow(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """A keyed lead opts in its current run only. The local report never identifies a run."""
        run = self.runs.run_for_lead(self._key_identity(caller, self._live()))
        run_id = run["id"] if run else None
        action = payload.get("action", "report")
        if action not in ("start", "stop", "report"):
            raise LeadError("shadow accepts start, stop or report")
        if action != "report":
            if run_id is None or run_id != payload.get("run"):
                raise LeadError("shadow needs the id of the run this lead leads", 409)
            if action == "start":
                self.shadow.start(run_id)
            else:
                self.shadow.stop(run_id)
        return 200, self.shadow.report(run_id)

    def verb_advance(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """Preview, or attempt just the first action with the same authority as an ordinary CLI call.
        The CLI refreshes and reconciles its own plan between calls. Refuse a stale choice, never
        substitute the new first action. Only the bridge supplies arguments to the two verbs."""
        live = self._live()
        run = self.runs.run_for_lead(self._key_identity(caller, live))
        if run is None:
            raise LeadError("this lead leads no open run", 409)
        preview = advance.preview(run, self._view(run, live), self.runs.unwoken(run["id"]))
        if self.shadow.active(run["id"]):
            if "apply" in payload:
                raise LeadError("stop shadow mode before advancing automatically", 409)
            preview["shadow"] = True
        if "apply" not in payload:
            return 200, preview
        if payload["apply"] != run["id"] or not preview["actions"] or payload.get("action") != preview["actions"][0]:
            raise LeadError("the run or NEXT changed: read lead status before advancing", 409)
        if preview["plan"] is not payload.get("plan_current", False):
            raise LeadError("advance needs a fresh plan", 409)
        if "waiter" in payload:
            with self._lock:
                handed = self._handed.get(run["id"])
                if not handed or handed[2] != payload["waiter"] or run["id"] in self._waiters:
                    raise LeadError("a newer wait took over: read lead status", 409)
        action = preview["actions"][0]
        request = {"step": action["step"], "advancing": run["id"], "plan_current": preview["plan"]}
        if action["verb"] == "spawn":
            return self.verb_spawn(request, caller)
        return self.verb_close(request, caller)

    def _view(self, run: Mapping, live: Mapping[str, dict]) -> dict:
        steps = self.runs.steps(run["id"])
        workers = self._workers(run)
        parked = self.inbox.parked_steps(run["id"])
        decisions = self.inbox.open_rows(run["id"])
        parked_by = {s: [d["key"] for d in decisions if d["blocking"] and s in d["steps"]] for s in parked}
        worker_rows = {s["step_id"]: self._worker_row(s, live) for s in steps}
        waiting = self._waiting()
        brief_holds = self._brief_holds()
        outside = outside_steps(run, steps)
        reviews = self.reviews.view(run)
        lines = [
            brief.step_line(
                s,
                worker_state=(worker_rows[s["step_id"]] or {}).get("state"),
                worker=workers.get(s.get("branch") or "") or {},
                parked_by=parked_by.get(s["step_id"], []),
                waiting=waiting.get(s.get("worker_session") or ""),
                brief_hold=brief_holds.get(s.get("worker_session") or ""),
                label=self.bridge.worker_label(s["worker_session"]) if s.get("worker_session") else None,
                outside_plan=outside.get(s["step_id"]),
                review=self._review_line(run, s, workers.get(s.get("branch") or "") or {}, reviews),
            )
            for s in steps
        ]
        questions = self.runs.questions(run["id"])
        merge = self.runs.merge_mode(run["lead_identity"])
        found = self.bridge.plan_for_path(run.get("plan_path"))
        plan = found["plan"] if found else None
        holds = plan_link.operator_holds(steps, plan)

        suggestions = functools.partial(
            next_actions,
            run,
            steps,
            live=worker_rows,
            workers=workers,
            parked=parked,
            questions=questions,
            merge=merge,
            operator_holds=holds,
        )
        actions = suggestions()
        dirty = self._dirty_closes(run, actions, {s["step_id"]: s for s in steps})
        if dirty:
            actions = suggestions(dirty=dirty)
        worker_live = sum(1 for s in steps if worker_rows[s["step_id"]] is not None or s["state"] == "spawning")
        return {
            "steps": steps,
            "workers": workers,
            "lines": lines,
            "questions": questions,
            "decisions": decisions,
            "resolved": self.inbox.resolved_rows(run["id"]),
            "next": actions,
            "step_limit": step_limit(run, len(plan["steps"]) if plan else 0),
            "worker_live": worker_live,
            "worker_rows": worker_rows,
            "plan": plan,
            "parked": parked,
            "queued": self._queued(steps),
            "merge": merge,
            "outside": outside,
        }

    def _dirty_closes(self, run: Mapping, actions: list[dict], by_id: Mapping[str, Mapping]) -> dict[str, str]:
        """Step id → what its dirty worktree holds, for each step NEXT would `close`. Read once per `lead status`
        (its only caller is `_view`), never on the watcher's tick; a git failure leaves the step out, so its line
        stays `close`. Owned by lead/close.py § A DIRTY TREE, NAMED — see the note there."""
        trees = None
        out: dict[str, str] = {}
        for action in actions:
            step = by_id.get(action.get("step") or "")
            if action["verb"] != "close" or step is None:
                continue
            if trees is None:
                trees = self._trees(run.get("repo"))
            tree = trees.get(step.get("branch") or "") or {}
            dirty = self._dirt(step, Path(tree["path"]) if tree.get("path") else None)
            if dirty is not None and dirty.total:
                out[step["step_id"]] = dirty_text(dirty)
        return out

    def _queued(self, steps: list[dict]) -> list[dict]:
        """Every line of the run waiting for one of these steps' workers, oldest first: `{id, step_id, kind, age, hold,
        text}`, and `keep` / `after` on a kept or bound tell (pane_typist.py § BOUND AND KEPT). What `lead status`
        lists, so a lead sees a held tell and can take it back (`lead drop`)."""
        by_session = {s["worker_session"]: s["step_id"] for s in steps if s.get("worker_session") and s["state"] not in FINAL}
        now = self._clock()
        return [
            {
                "id": item["id"],
                "step_id": by_session[item["session"]],
                "kind": item["kind"],
                "age": now - item["queued_at"],
                "hold": item["hold"],
                "text": item["text"],
                **({"keep": True} if item["keep"] else {}),
                **({"after": item["after"]} if item["after"] is not None else {}),
            }
            for item in self.typist.pending(kinds=LEAD_KINDS)
            if item["session"] in by_session
        ]

    def _waiting(self) -> dict[str, dict]:
        """Per session, the oldest queued line held past `WAITING_SHOWN_SECONDS`, with its `age`: a stuck
        brief shows on its step's `lead status` line instead of as silence."""
        now = self._clock()
        out: dict[str, dict] = {}
        for item in self.typist.pending(kinds=LEAD_KINDS):
            age = now - item["queued_at"]
            if age >= WAITING_SHOWN_SECONDS and item["session"] not in out:
                out[item["session"]] = {**item, "age": age}
        return out

    def _brief_holds(self) -> dict[str, str | None]:
        """Per session, the typist's hold on its waiting first brief: what the watcher and a step's
        `lead status` line read to say a brief sits typed and not submitted (lead/watcher.py)."""
        return {item["session"]: item["hold"] for item in self.typist.pending() if item["kind"] == FIRST_BRIEF_KIND}

    def _worker_row(self, step: Mapping, live: Mapping[str, dict]) -> dict | None:
        row = live.get(step.get("worker_session") or "")
        if row is None or step["state"] in FINAL:
            return None
        if step.get("worker_lineage") and self._identity(row) != step["worker_lineage"]:
            return None  # the name came back on another agent
        return row

    def verb_whoami(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead whoami`: the run this key leads and the lead's rack session, if one is live. Reads only, so the
        CLI can find its own run from anywhere (`lead/cli.py` `own_run`) without `status`, which takes the news."""
        live = self._live()
        run = self.runs.run_for_lead(self._key_identity(caller, live))
        if payload.get("rehearsal") is True:
            return 200, {"ok": True, "run": run["id"] if run else None, "rehearsal": True}
        row = self._seen_lead(run, live) if run is not None else None
        return 200, {
            "ok": True,
            "run": run["id"] if run else None,
            "title": run["title"] if run else None,
            "session": row["session"] if row else None,
        }

    # ── THE BACKGROUND WAIT ───────────────────────────────────────────────────
    # The pane is one way to wake a lead (§ THE WAKE): the watcher types a line into it. A lead whose
    # conversation moved to a host with no pane the bridge can type into (a background host, a terminal, a
    # desktop app) never hears that line, and a resumed lead went eleven hours deaf that way (LEAD plan "Keep a
    # LEAD run moving overnight", step 1.1). So the lead's own harness is the second way: the lead keeps ONE
    # `tldrack lead wait` running as a background task, the command exits when its run has news, and the
    # harness re-invokes the lead on that exit. Neither path depends on the other.
    #
    # 1. THE CURSOR. `lead_events.id` only grows, so a run's events after id N are a total order. A wait asks
    #    for the oldest WAKING event after its cursor that no path brought the lead yet (`lead status` has not
    #    shown it, no pane line proved it sent): runs.py `next_wake`. It reads what is already committed BEFORE
    #    it blocks, so an event that landed before the wait was armed, or between two waits, is never missed.
    # 2. ONE EVENT, THEN EXIT. The wait prints that one event and its id (the next cursor) and exits: the exit
    #    is the wake. It never marks the event delivered: `take_undelivered` stays `lead status`'s alone, so
    #    NEW SINCE YOUR LAST STATUS still lists everything once the lead reads it, in order.
    # 3. THE CHECKPOINT. After printing, the CLI acks the id (`lead_waits`, rack_db.py): the run's harness
    #    checkpoint, which only moves up, survives a bridge restart and is where the next wait starts when it
    #    names no `--after`. A re-arm with `--after N` acks N too. A lost ack costs at most the same event
    #    handed off again, never one lost: the cursor is a lower bound, and an id is printed with its event.
    #    Again to the same waiter at once (its answer was lost on the way); to another only after
    #    `WAIT_GRACE_SECONDS`, since the first one's exit was already the wake (`_claim`).
    # 4. RECONNECT. One request blocks at most `WAIT_SLICE_MAX`; the CLI asks again with the same waiter token
    #    until an event comes, and rides out a bridge restart with backoff (lead/cli.py `wait`).
    # 5. ONE WAITER. The newest wait a lead armed wins (`first`); an older one still asking is told it was
    #    superseded and exits quietly, so two background tasks never wake the lead twice for one event. After a
    #    restart, a reconnecting waiter takes the run only if no other has asked within `WAIT_ARMED_SECONDS`. The
    #    handoff itself is one check-and-record under the lock (`_claim`), so a wait armed mid-answer cannot
    #    make two waiters hand over one event.
    # 6. RECEIPT, ONCE THE LEAD IS AWAKE. A handoff proves only that a process printed a line. The lead acting
    #    afterwards (any keyed verb, or arming its next wait) proves it heard: then the events it was handed are
    #    woken (runs.py `lead_awake`), so the pane path types no wake for them. Events a pane line already
    #    carries stay that line's to settle, and the wait skips any event a pane line woke: the lead heard it.
    # 7. ONE EVENT, ONE WAKE. A lead in its rack pane has both paths, and each would wake it once per event. So
    #    the pane path leaves an event to the wait (`_wait_holds`) while the wait has handed it over, or is about
    #    to (a waiter is armed), for `WAIT_GRACE_SECONDS` from the later of that handoff and the lead's last
    #    turn; a not-yet-typed pane line whose events the wait took is dropped. Only a lead that has not acted
    #    by then gets the pane wake too: the fallback for a harness that never re-invoked it. The other way
    #    round, the wait passes over an event a pane line typed within the same grace, until that line settles.
    # 8. THE STALL CLOCK. An event the wait serves is not overdue (lead/stall.py `deliverable`, `_wait_serves`):
    #    while a wait is armed, or has handed it over within the grace, as in 7; and for a lead with no rack row,
    #    whose turn no pane shows, while its harness keeps acting by key (a verb, or a tool call or prompt its
    #    pane-less hooks relay) within the grace, since that lead is mid-turn and re-arms when the turn ends. A
    #    harness that never comes back stops all three, so its run stalls and pages once the grace is over.
    # 9. A HELD RUN (runs.py § A HELD RUN). A held run's wait hands over nothing: its events stay unwoken, for
    #    the one wake at the resume. It says held (`held` and its text, at once on the lead's own arm, then on
    #    every slice) and keeps blocking, because its exit would be a wake; it is the resume's wake, since
    #    `hold_lifted` is news. `_claim` reads the hold under `_lock`, which `lead hold` commits under, so a wait
    #    that read an event just before the hold landed cannot hand it over after. Its being armed changes no stall
    #    clock: a held run has none (§ THE WAKE, 0), and the resume starts one afresh. At the resume the wait hands
    #    over `hold_lifted` itself, newer than every event that waited (`_resume_wake`), so its handoff covers them
    #    all; and 7's grace for an armed wait counts from the resume for such an event (runs.py `last_lift`), or
    #    the pane path would take each one at the resume and wake the lead a second time.

    def verb_wait(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead wait`: block until this lead's run has news, then answer with one event (§ THE BACKGROUND WAIT).
        `{waiter, after?, first?, slice?}` asks; `{ack}` records a handoff."""
        live = self._live()
        identity = self._key_identity(caller, live)
        run = self.runs.run_for_lead(identity)
        if run is None:
            return 200, {"ok": True, "run": None, "event": None, "text": brief.WAIT_NO_RUN}
        run_id = run["id"]
        if "advance_run" in payload and payload["advance_run"] != run_id:
            raise LeadError("wait was armed for a different run", 409)
        if "advance_run" in payload and self.shadow.active(run_id):
            raise LeadError("stop shadow mode before waiting with --advance", 409)
        if "ack" in payload:
            acked = self.runs.wait_ack(run_id, _cursor_arg(payload["ack"], "ack"))
            if acked is None:
                raise LeadError(f"{payload['ack']} is no event of {run_id}")
            return 200, {"ok": True, "run": run_id, "acked": acked}
        waiter = payload.get("waiter")
        if not isinstance(waiter, str) or not WAITER_RE.fullmatch(waiter):
            raise LeadError("a wait names its waiter (8 to 64 letters, digits, - or _)")
        after = payload.get("after")
        if after is not None:
            after = _cursor_arg(after, "after")
            if after > self.runs.wait_cursor(run_id) and self.runs.wait_ack(run_id, after) is None:
                raise LeadError(f"--after {after} is no event of {run_id}")
        slice_ = payload.get("slice", WAIT_SLICE_MAX)
        if isinstance(slice_, bool) or not isinstance(slice_, (int, float)) or not math.isfinite(slice_) or slice_ < 0:
            raise LeadError(f"slice is a finite number of seconds, 0 or more (at most {WAIT_SLICE_MAX:g} are used)")
        first = payload.get("first") is True
        if not self._arm(run_id, waiter, first):
            return 200, {"ok": True, "run": run_id, "superseded": True, "text": brief.wait_superseded(run_id)}
        if first:
            self.shadow.rearm(run_id)
        if (first or payload.get("advanced") is True) and self._run_acted(run_id):  # a new arm or a verified batch (§ 6)
            self.bridge.on_change()
        cursor = max(after or 0, self.runs.wait_cursor(run_id))
        deadline = time.monotonic() + min(float(slice_), WAIT_SLICE_MAX)
        if first and run.get("hold"):  # § 9: said at once, so the lead knows why it hears nothing
            return 200, self._held_wait(run_id, run["hold"], cursor)
        while True:
            hold = self.runs.run(run_id).get("hold")
            event = None if hold else self._resume_wake(run_id, self._next_for_wait(run_id, cursor))
            claim = self._claim(run_id, waiter, event) if event is not None else None
            if claim == "held":  # held since the look above (§ 9): it waits for the resume
                event, hold = None, self.runs.run(run_id).get("hold")
            if claim == "superseded":
                return 200, {"ok": True, "run": run_id, "superseded": True, "text": brief.wait_superseded(run_id)}
            if claim == "taken":
                cursor = int(event["id"])  # another wait of this lead just handed it over: the next news is ours
                continue
            if event is not None:
                if event["kind"] == "merged" and self.shadow.active(run_id):
                    current = self.runs.run(run_id)
                    self.shadow.handoff(current, functools.partial(self._view, current, self._live()))
                return 200, {
                    "ok": True,
                    "run": run_id,
                    "event": {key: event[key] for key in ("id", "kind", "step_id", "at", "detail")},
                    "cursor": event["id"],
                    "text": brief.wait_line(run_id, event),
                }
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if hold:
                    return 200, self._held_wait(run_id, hold, cursor)
                return 200, {"ok": True, "run": run_id, "event": None, "cursor": cursor}
            with self.runs.arrived:
                self.runs.arrived.wait(min(remaining, WAIT_POLL_SECONDS))
            moved = caller.key is not None and self.keys.identity_for(caller.key) != identity
            # Read after the key: `lead end` commits the end BEFORE it revokes the key, so a key gone to the end is
            # always seen with its ended run, and an ended run is news, never a refusal.
            if self.runs.run(run_id)["state"] != "open":
                return 200, {"ok": True, "run": None, "event": None, "text": brief.WAIT_NO_RUN}
            if moved:
                raise KeylessError(self._keyless(caller, self._live()))  # resumed or adopted elsewhere meanwhile
            if not self._arm(run_id, waiter, False):
                return 200, {"ok": True, "run": run_id, "superseded": True, "text": brief.wait_superseded(run_id)}

    def _resume_wake(self, run_id: str, event: dict | None) -> dict | None:
        """§ THE BACKGROUND WAIT, 9: an event that waited out a hold is handed over as the resume, `hold_lifted`,
        which is newer than all of them: one wake for the lot, and `lead status` lists each. Any other: itself."""
        if event is None or event["kind"] == "hold_lifted":
            return event
        lift = self.runs.last_lift(run_id)
        if lift is None or lift["id"] < event["id"] or lift["delivered_at"] is not None or lift["woken_at"] is not None:
            return event
        return lift

    @staticmethod
    def _held_wait(run_id: str, hold: Mapping, cursor: int) -> dict:
        """A held run's wait answer (§ THE BACKGROUND WAIT, 9): no event, so the CLI keeps blocking, and why."""
        return {
            "ok": True,
            "run": run_id,
            "event": None,
            "cursor": cursor,
            "held": dict(hold),
            "text": brief.wait_held(run_id, hold),
        }

    def _claim(self, run_id: str, waiter: str, event: Mapping) -> str:
        """§ THE BACKGROUND WAIT, 5, at the moment of the handoff: ONE check and ONE record under the lock, so a newer
        wait arming between this waiter's last look and its answer cannot make two of them hand over one event.
        `superseded`: a newer wait is armed, this one answers nothing. `taken`: another waiter of this lead was
        handed this event within `WAIT_GRACE_SECONDS` (its exit is the wake; its lost ack is re-delivered only
        after that). `held`: the run was held since the caller looked (§ 9), and nothing is handed over.
        `handed`: this waiter has it, and is no longer armed."""
        now = self._clock()
        with self._lock:
            current = self._waiters.get(run_id)
            if current is None or current[0] != waiter:
                return "superseded"
            if self.runs.run(run_id).get("hold"):
                return "held"
            handed = self._handed.get(run_id)
            if handed is not None and handed[2] != waiter and event["id"] <= handed[0] and now - handed[1] < WAIT_GRACE_SECONDS:
                return "taken"
            self._handed[run_id] = (int(event["id"]), now, waiter)
            del self._waiters[run_id]
            return "handed"

    def _next_for_wait(self, run_id: str, cursor: int) -> dict | None:
        """runs.py `next_wake`, passing over an event a pane line typed within `WAIT_GRACE_SECONDS` and has not
        settled yet (§ THE BACKGROUND WAIT, 7): that line is the lead's wake for it."""
        now = self._clock()
        while True:
            event = self.runs.next_wake(run_id, cursor)
            if event is None or event.get("wake_id") is None:
                return event
            line = self.typist.lines([event["wake_id"]]).get(int(event["wake_id"]))
            typed_at = (line or {}).get("typed_at")
            fresh = typed_at is not None and now - typed_at < WAIT_GRACE_SECONDS
            if line is None or line["dropped"] is not None or not fresh:
                return event
            cursor = int(event["id"])

    def _wait_holds(self, run_id: str, lead: Mapping | None) -> Callable[[Mapping], bool]:
        """§ THE BACKGROUND WAIT, 7: which unwoken events the pane path leaves to the background wait now."""
        now = self._clock()
        with self._lock:
            if lead is not None and lead.get("state") in TURN_STATES:
                self._turn_seen[run_id] = now
            turn = self._turn_seen.get(run_id, 0.0)
            current = self._waiters.get(run_id)
            armed = current is not None and now - current[1] < WAIT_ARMED_SECONDS
            handed_id, handed_at, _ = self._handed.get(run_id, (0, 0.0, ""))
        lifted = float((self.runs.last_lift(run_id) or {}).get("at") or 0.0)  # § 9: news from the resume on
        record = self.runs.wait_record(run_id)
        if record is not None and record["awake_due"] and int(record["cursor"]) >= handed_id:
            handed_id, handed_at = int(record["cursor"]), max(handed_at, float(record["acked_at"]))

        def held(event: Mapping) -> bool:
            if event["id"] <= handed_id:
                return now - max(handed_at, turn) < WAIT_GRACE_SECONDS
            return armed and now - max(float(event["at"]), turn, lifted) < WAIT_GRACE_SECONDS

        return held

    def _arm(self, run_id: str, waiter: str, first: bool) -> bool:
        """§ THE BACKGROUND WAIT, 5: is `waiter` the run's one armed wait now? Marks it seen when it is."""
        now = self._clock()
        with self._lock:
            gone = self._superseded.setdefault(run_id, [])
            if waiter in gone:
                return False
            current = self._waiters.get(run_id)
            if current is None or current[0] == waiter or first or now - current[1] >= WAIT_ARMED_SECONDS:
                if current is not None and current[0] != waiter:
                    gone.append(current[0])
                    del gone[:-SUPERSEDED_KEPT]
                self._waiters[run_id] = (waiter, now)
                return True
            gone.append(waiter)  # a reconnect from before a restart, while a newer wait is armed
            del gone[:-SUPERSEDED_KEPT]
            return False

    def _wait_armed(self, run_id: str) -> bool:
        with self._lock:
            current = self._waiters.get(run_id)
        return current is not None and self._clock() - current[1] < WAIT_ARMED_SECONDS

    def wait_view(self, run_id: str) -> dict:
        """Whether a background wait is armed for the run, and its checkpoint: what `lead status` prints."""
        return {"armed": self._wait_armed(run_id), "cursor": self.runs.wait_cursor(run_id)}

    def _lead_acted(self, caller: Caller, verb: str, payload: Mapping) -> None:
        """A LEAD verb went through: its lead is awake (§ THE BACKGROUND WAIT, 6). By its key, or by the pane the
        operator's REKEY granted (`_granted`), which acts with no key until it binds one."""
        identity = self.keys.identity_for(caller.key) if caller.key is not None else self._granted(caller, self._live())
        run = self.runs.run_for_lead(identity) if identity is not None else None
        if run is not None:
            self.shadow.accepted(run["id"], verb, payload)
            self._harness_acted(run["id"])
            self._run_acted(run["id"])

    def _harness_acted(self, run_id: str) -> None:
        """The run's lead did something by key: its harness is working a turn (§ THE BACKGROUND WAIT, 8)."""
        with self._lock:
            self._harness_seen[run_id] = self._clock()

    def _wait_serves(self, run: Mapping, lead: Mapping | None, unheard: list[dict]) -> bool:
        """§ THE BACKGROUND WAIT, 8: the background wait holds the run's oldest unheard event, so its wake is not
        overdue yet (lead/stall.py `deliverable`). `lead`: the run's live rack row, None when it has none."""
        if not unheard:
            return False
        run_id = run["id"]
        if self._wait_holds(run_id, lead)(min(unheard, key=lambda e: (e["at"], e["id"]))):
            return True
        if lead is not None:  # its row says whether it is mid-turn
            return False
        with self._lock:
            seen = self._harness_seen.get(run_id)
        return seen is not None and self._clock() - seen < WAIT_GRACE_SECONDS

    def _run_acted(self, run_id: str) -> bool:
        """The events handed to this run's lead are heard (runs.py `lead_awake`). True when any were woken."""
        if not self.runs.awake_due(run_id):
            return False
        with self._typing:  # no wake cycle is covering these events meanwhile (§ THE WAKE, 2 and 3)
            woken = self.runs.lead_awake(run_id)
        if woken:
            self.bridge.log(f"lead wait: {run_id}'s lead acted after its handoff: {len(woken)} events heard")
        return bool(woken)

    def verb_bind(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead bind`, the rebind (lead/keys.py § WHEN IT CHANGES): a key for the lead whose pane asks. The pane
        is the one its `X-VC-Pane` resolved to; the conversation must be one that pane's own relay named before,
        unless the operator's REKEY granted this pane. A call that names no pane is a lead Claude parked in its
        background host: its pane is the one Claude's own index says parked the conversation, and that record is
        its evidence (lead/keys.py § A PARKED LEAD). Answers with the token, which the CLI stores in its own
        directory, and nothing else ever does. Also how an ended lead with a live pane starts or adopts again."""
        conversation = payload.get("conversation")
        if conversation is not None and not conversation_ok(conversation):
            raise LeadError("a conversation is a uuid ($CLAUDE_CODE_SESSION_ID or $CODEX_THREAD_ID)")
        pane, pane_id, parked = caller.pane, caller.pane_id, False
        if pane is None or pane_id is None:
            found = self._parked(conversation)
            if found is None:
                raise LeadError(
                    "bind from the lead's own rack pane: its pane is the proof, never a session's name. "
                    f"Outside a pane a bind needs both: {PARK_PROOF}",
                    403,
                )
            (pane, pane_id), parked = found, True
        live = self._live()
        row = self._caller(pane, live)
        identity = str(self._identity(row))
        session = row["session"]
        if identity not in self.runs.lead_identities():
            raise LeadError(f"'{session}' was not launched as a LEAD: only a lead's own pane binds a lead key", 403)
        granted = self._grant(identity) == session
        if not granted and not parked:
            if conversation is None:
                self._refused[identity] = self._clock()
                raise LeadError(
                    f"this shell names no conversation ($CLAUDE_CODE_SESSION_ID or $CODEX_THREAD_ID): {REKEY_HINT}", 409
                )
            with self._lock:
                heard = list(self._heard.get((session, pane_id), ()))
            if str(conversation).lower() not in heard:
                self._refused[identity] = self._clock()
                raise LeadError(
                    f"this pane's hooks never named that conversation, so nothing proves it runs here. Send the "
                    f"lead one prompt (its hooks report it; `tldrack hooks` checks they are installed). Else: {REKEY_HINT}",
                    403,
                )
        try:
            generation, token = self._issue(
                identity,
                conversation if isinstance(conversation, str) else None,
                "operator rebind" if granted else "parked rebind" if parked else "rebind",
                slot=identity,
            )
        except KeyHeldError as err:
            if self.keys.taken_over_from(conversation) != identity:
                # Never REKEY's to fix, so nothing is recorded as refused: this shell names ANOTHER lead's
                # conversation, and binding it would hand that lead this one's token (lead/keys.py `issue`).
                raise LeadError(f"{err}: bind from this lead's own shell, never another lead's", 409) from err
            # This pane's own conversation, taken by an adoption whose restamp never happened (`verb_adopt`):
            # the run's key held it for no pane, so taking it back costs that run nothing a new adopt cannot redo.
            try:
                generation, token = self._issue(identity, str(conversation), "adoption undone", take_over=True)
            except KeyWriteError as write_err:
                raise LeadError(str(write_err), 503) from write_err
        except KeyWriteError as err:
            raise LeadError(str(err), 503) from err
        self._grants.pop(identity, None)
        self._refused.pop(identity, None)
        run = self.runs.run_for_lead(identity)
        if run is not None:
            self.runs.event(
                run["id"],
                "rebound",
                None,
                {"session": session, "generation": generation, "by": "operator" if granted else "park" if parked else "pane"},
            )
        return 200, {
            "ok": True,
            "run": run["id"] if run else None,
            # The one answer that carries a key (lead/keys.py § WHAT IT IS NOT): the CLI writes it and prints none.
            "key": token,
            **({"conversation": conversation} if isinstance(conversation, str) else {"slot": identity}),
            "text": f"{session}: its `tldrack lead` calls carry a lead key now"
            + (", in tmux or not" if isinstance(conversation, str) else ", from this pane"),
        }

    def verb_rekey(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`POST /lead/rekey {lead: <session>}` — the operator's REKEY on a lead's pane (behind the decision secret
        and a browser origin: main.py `OPERATOR_LEAD_VERBS`). Grants that pane its next bind with no conversation
        evidence, and, until a key is bound, the LEAD verbs of a CLI from before keys (lead/keys.py)."""
        if caller.session is not None or caller.pane is not None:
            raise LeadError("REKEY is the operator's: the button on the lead's pane", 403)
        session, identity = self._live_lead(payload, missing_status=409)
        with self._lock:
            self._grants[identity] = (session, self._clock())
        self._refused.pop(identity, None)
        return 200, {
            "ok": True,
            "lead": session,
            "text": f"{session} may bind a lead key from its pane for {int(REKEY_GRANT_SECONDS // 60)} minutes: "
            "its next `tldrack lead` call does it",
        }

    def verb_start(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        live = self._live()
        identity = self._key_identity(caller, live)
        if identity not in self.runs.lead_identities():
            raise LeadError("this key's session was not launched as a LEAD (rack: an account chip, then LEAD)", 403)
        row = self._identity_row(identity, live)
        if row is None:
            raise LeadError(
                "start a run from the lead's rack pane: the run takes its account, models and repository from it", 409
            )
        caller_session = row["session"]
        plan_path = payload.get("plan_path")
        text = payload.get("plan_text")
        if not isinstance(text, str) or not text.strip():
            raise LeadError("the plan text is required (the CLI reads --plan for you)")
        if len(text.encode()) > MAX_PLAN_BYTES:
            raise LeadError("a plan is at most 256 KiB; split it, or point steps at sections")
        base = self._base_name(payload.get("base", DEFAULT_BASE), "--base")
        repo = self._resolve_repo(payload.get("repo"), row)
        mirrored = self.bridge.plan_for_path(plan_path)
        run = self.runs.start(
            lead_identity=identity,
            lead_session=caller_session,
            profile=row.get("profile"),
            title=payload.get("title"),
            plan_path=plan_path if isinstance(plan_path, str) else None,
            plan_text=text,
            run_dir=lambda run_id: self.run_root / run_id,
            parallel_max=payload.get("parallel"),  # None: the operator's ceiling (runs.py § THE WORKER CEILING)
            # Model choice per CLI: owned by lead/models.py.
            lead_model=row.get("launch_model"),
            worker_model=self._pair()["worker_model"] if self._cli_of(row) == "codex" else row.get("subagent_model"),
            base=base,
            repo=repo,
            through_wave=payload.get("through_wave"),
            whole_plan=payload.get("whole_plan") is True,
            plan_key=mirrored["key"] if mirrored is not None else None,
        )
        self._refresh_roles(live)
        # The title is what the lead is about, so it names the rack row (lead/names.py owns why a label).
        label = self.bridge.label_lead(caller_session, run["title"])
        return 201, {
            "ok": True,
            "run": run["id"],
            "plan": run["plan_path"],
            "base": run["base"],
            "repo": run.get("repo"),
            "scope": run["scope"],
            "text": " ".join(
                [
                    f"Started {run['id']}. {brief.start_line(run)} {brief.scope_line(run['scope'])}",
                    *self._reviews_line(run),
                ]
            ),
            "parallel": run["parallel_max"],
            **({"clamped_from": run["clamped_from"]} if run.get("clamped_from") else {}),
            **({"label": label} if label else {}),
            **({"reviews": run["reviews"]["choice"]} if run.get("reviews") else {}),
            **({"reviews_unbound": run["reviews_unbound"]} if run.get("reviews_unbound") else {}),
        }

    @staticmethod
    def _reviews_line(run: Mapping) -> list[str]:
        """What a starting run's lead hears of the reviews it was launched with; nothing when it was launched with none."""
        if run.get("reviews"):
            waits = end_wait_words(run)
            allowed = f"Reviews the operator allowed: {choice_words(run['reviews']['choice'])}. They only advise."
            return [allowed, *([f"`{brief.CLI} end`: {waits}."] if waits else [])]
        if run.get("reviews_unbound"):
            return [f"No review runs for it: {run['reviews_unbound']}."]
        return []

    def _mirrored_steps(self, run: Mapping, plan_for_path: Callable[[object], dict | None] | None = None) -> int:
        found = (plan_for_path or self.bridge.plan_for_path)(run.get("plan_path"))
        return len(found["plan"]["steps"]) if found else 0

    def verb_step(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        _, run = self._lead(caller, self._live())
        if run.get("scope") is None:
            key, _ = self._ask_scope(run)
            where = f"the operator is asked in {key}" if key else "the operator is asked"
            raise LeadError(
                f"{run['id']} registers no new step: its boundary is not recorded (it started before the bridge kept "
                f"one), and {where}. Spawn the steps it holds meanwhile.",
                409,
            )
        items = payload.get("steps") if isinstance(payload.get("steps"), list) else [payload]
        mirrored_steps = self._mirrored_steps(run)
        added = []
        for item in items:
            if not isinstance(item, Mapping):
                raise LeadError("each step is an object")
            step = self.runs.add_step(
                run["id"],
                step_id=item.get("id"),
                title=item.get("title"),
                brief=item.get("brief"),
                kind=item.get("kind", "change"),
                lane=item.get("lane", "claude"),
                after=item.get("after") or (),
                plan_step=item.get("plan_step"),
                outside_plan=item.get("outside_plan"),
                mirrored_steps=mirrored_steps,
            )
            added.append(step["step_id"])
        return 201, {"ok": True, "run": run["id"], "added": added}

    def _cap_refusal(self, run: Mapping, steps: list[dict], live: Mapping[str, dict], step: Mapping, respawn: bool) -> str | None:
        """Why the run's cap (at or under the operator's ceiling: runs.py § THE WORKER CEILING) holds this spawn,
        or None. A respawn's own worker is about to go: it does not count against the cap it frees."""
        others = [s for s in steps if not (respawn and s["step_id"] == step["step_id"])]
        worker_live = sum(1 for s in others if self._worker_row(s, live) is not None or s["state"] == "spawning")
        if worker_live >= run["parallel_max"]:
            return f"{worker_live} workers are live (cap {run['parallel_max']}); close one first"
        return None

    def _step_lock(self, caller: Caller, payload: Mapping[str, Any]) -> threading.Lock | None:
        """The lock of the step `payload` names, in the caller's run (§ A TELL WHILE ITS WORKER SPAWNS): one per
        step, so only a tell to the step being spawned waits for its brief. The caller is checked again once it is
        held, so a key rotated or revoked during the wait is refused. None for a step the run does not have: nothing
        spawns it, and the verb refuses it on its own, so a made-up name never grows the table. `lead end` empties
        the run's entries."""
        _, run = self._lead(caller, self._live())
        try:
            step = self.runs.step(run["id"], str(payload.get("step") or ""))
        except LeadError:
            return None
        with self._lock:
            return self._spawns.setdefault((run["id"], step["step_id"]), threading.Lock())

    def verb_spawn(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        lock = self._step_lock(caller, payload)
        _, run = self._lead(caller, self._live())
        with (
            lock if lock is not None else contextlib.nullcontext(),  # a tell to this step waits for its brief
            self._base_settled(run["id"]),
        ):
            return self._spawn(payload, caller)

    @contextlib.contextmanager
    def _base_settled(self, run_id: str) -> Iterator[None]:
        """Held by a spawn from before it reads the run's base until its worker is made (lead/base.py § WHEN IT MAY MOVE)."""
        with self._lock:
            if run_id in self._rebasing:
                raise LeadError("the run's base is changing right now: spawn again in a moment", 409)
            self._spawning[run_id] = self._spawning.get(run_id, 0) + 1
        try:
            yield
        finally:
            with self._lock:
                self._spawning[run_id] -= 1
                if not self._spawning[run_id]:
                    del self._spawning[run_id]

    @contextlib.contextmanager
    def _base_moving(self, run_id: str) -> Iterator[None]:
        with self._lock:
            if run_id in self._spawning:
                raise LeadError("a worker of this run is being spawned right now: try again in a moment", 409)
            if run_id in self._rebasing:
                raise LeadError("the run's base is already changing", 409)
            self._rebasing.add(run_id)
        try:
            yield
        finally:
            with self._lock:
                self._rebasing.discard(run_id)

    def _base_name(self, value: object, said: str) -> str:
        if not isinstance(value, str) or not is_branch_name(self.bridge.git, value):
            raise LeadError(f"{said} must be a branch name on origin")
        return value

    def verb_base(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead base <branch>`: move the run's base before its first pull request. When it may, and why the group moves
        first: owned by lead/base.py — see the note there."""
        base = self._base_name(payload.get("base"), "the base")
        _, asked = self._lead(caller, self._live())
        with self._base_moving(asked["id"]):
            run = self.runs.run(asked["id"])
            root = self._repo_root(run)
            tip = fetched_tip(self.bridge.git, root, base)
            if tip is None:
                raise LeadError(f"could not fetch origin/{base}: is the branch pushed?", 409)
            kept = self._kept_branches(run, root, base, tip)
            if run.get("group_id"):
                move = {"id": run["group_id"], "action": "base", "base": base}
                status, body = self._wt("POST", "/group-control", move, repo=run.get("repo"))
                if status >= 400:
                    why = body.get("error") or f"the task group answered {status}"
                    rule = ". A run's base is fixed by its first pull request" if status == 409 else ""
                    raise LeadError(f"{run['id']} stays on {run['base']}: {why}{rule}", status if status in (400, 409) else 503)
            moved = self.runs.set_base(run["id"], base)
        return 200, {
            "ok": True,
            "run": moved["id"],
            "base": base,
            "from": run["base"],
            "kept": kept,
            "text": brief.base_line(moved["id"], run["base"], base, tip, kept),
        }

    def _kept_branches(self, run: Mapping, root: str, base: str, tip: str) -> list[str]:
        """The steps whose branches are cut already and go on under the new base, or a refusal naming the one that cannot."""
        if not run.get("group_id"):
            return []
        group = self._groups(run.get("repo")).get(run["group_id"])
        if group is None:
            raise LeadError("the run's task group cannot be read right now: try again", 503)
        cut = {w["branch"]: w for w in group.get("workers", []) if isinstance(w, dict)}
        kept = []
        for step in self.runs.steps(run["id"]):
            branch = str(step.get("branch") or "")
            if step["state"] == "abandoned" or branch not in cut:
                continue
            start = cut[branch].get("start_sha") or run.get("start_sha")
            sha = stray(self.bridge.git, root, branch=branch, start=start, old=run["base"], tip=tip)
            if sha is not None:
                raise LeadError(
                    f"{run['id']} stays on {run['base']}: {step['step_id']}'s branch holds {sha[:10]} of {run['base']}, which "
                    f"origin/{base} does not have, so its pull request would carry it. Bring {base} up to {sha[:10]} on "
                    f"origin first, then run this again",
                    409,
                )
            kept.append(step["step_id"])
        return kept

    def _worker_prompt(self, run: Mapping, step: Mapping) -> str:
        return brief.worker_prompt(run, step, self.bridge.result_hint(run, step["kind"]))

    def _spawn(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        live = self._live()
        _, run = self._lead(caller, live)
        step = self.runs.step(run["id"], str(payload.get("step")))
        if "advancing" in payload and (payload["advancing"] != run["id"] or step["state"] != "pending"):
            raise LeadError("this step can no longer be started automatically", 409)
        mode = SPAWNABLE.get(step["state"])
        follow_up = bool(payload.get("follow_up"))
        respawn = bool(payload.get("respawn"))
        if mode is None:
            raise LeadError(f"{step['step_id']} is {step['state']}: nothing to spawn", 409)
        if respawn and follow_up:
            raise LeadError("--respawn starts the step over with its first brief; --follow-up continues work: pick one")
        if respawn and self._worker_row(step, live) is None:
            raise LeadError(f"{step['step_id']} has no live worker to replace: `spawn {step['step_id']}` (or --follow-up)", 409)
        if mode == "follow_up" and not follow_up and not respawn:
            raise LeadError(f"{step['step_id']} already has work: use `spawn {step['step_id']} --follow-up`", 409)
        if mode == "fresh" and follow_up:
            follow_up = False
        if run.get("hold"):
            # First, so a held run's spawn is refused before any other check (runs.py § A HELD RUN). A respawn reads the
            # hold again right before its kill (`_kill_unstarted`), and `note_spawn` once more inside its claim.
            raise LeadError(f"{step['step_id']} is not spawned: {held_refusal(run['hold'])}", 409)
        why = scope_refusal(run, step)
        if why is not None:
            # The boundary refuses first, and the cap is said with it: a lead that asks the operator to move the
            # boundary must not learn of a full cap only on its next try (runs.py § THE WORKER CEILING).
            full = self._cap_refusal(run, self.runs.steps(run["id"]), live, step, respawn)
            raise LeadError(
                f"{step['step_id']} is not spawned: {why}. `{brief.CLI} abandon {step['step_id']}`, or "
                f'`{brief.CLI} scope --ask "why"` to ask the operator to move the boundary' + (f". Also: {full}" if full else ""),
                403,
            )
        if respawn:
            # Only a worker the bridge proves never ran a turn is replaced (§ A WORKER THAT NEVER RAN A TURN).
            # Checked now, killed only once every other refusal below has passed, so none leaves it dead.
            self._refuse_unless_unstarted(step, self._unstarted_refusal(run, step, live), "respawn")
        elif self._worker_row(step, live) is not None:
            raise LeadError(
                f"{step['step_id']} has a live worker ({step['worker_session']}): `lead tell` it instead, or `lead nudge` "
                "it if its brief sits unsent",
                409,
            )
        if step["step_id"] in self.inbox.parked_steps(run["id"]):
            raise LeadError(f"{step['step_id']} is parked by a blocking decision", 409)
        groups = self._groups(run.get("repo"))
        workers = self._workers(run, groups)
        steps = self.runs.steps(run["id"])
        # Spawn checks and brief freshness: owned by lead/plan_link.py — see the note there.
        mirror = self.bridge.plan_for_path(run.get("plan_path")) if not follow_up else None
        if mirror and (hold := plan_link.check_hold(step, mirror["plan"])):
            raise LeadError(hold, 409)
        found = mirror if payload.get("plan_current") is True else None
        unsaid = plan_link.unexplained(step, steps, found["plan"]) if found else []
        if "advancing" in payload and payload.get("plan_current") and not found:
            raise LeadError("the plan is no longer available", 409)
        if found and unsaid:
            why = plan_link.unexplained_refusal(step, found["plan"], unsaid)
            raise LeadError(f"{step['step_id']} is not spawned: {why}", 409)
        if not follow_up:
            merged = {s["step_id"] for s in steps if (workers.get(s.get("branch") or "") or {}).get("pr_state") == "merged"}
            if not deps_met(step, {s["step_id"]: s for s in steps}, merged):
                raise LeadError(f"{step['step_id']} waits for {', '.join(step['after'])}", 409)
        full = self._cap_refusal(run, steps, live, step, respawn)
        if full is not None:
            raise LeadError(full, 429)
        kind = "ladder_step" if step["kind"] == "change" else "report"
        profile, why = routing.resolve(self._routing(), kind, step["lane"], self.bridge.summaries(), self.bridge.ranked())
        if profile is None:
            return self._route_wait(run, step, why)
        refusal = self.gate.refusal(profile)
        if refusal:
            return self._route_wait(run, step, refusal)
        # A Claude worker runs the run's worker model (lead/models.py); a Codex worker its profile's own.
        worker_model = run.get("worker_model") if self.bridge.kind_of(profile) == "claude" else None
        if worker_model:
            refusal = self.bridge.model_refusal(profile, worker_model)
            if refusal:
                return self._route_wait(run, step, refusal)
        status, state = self._wt("GET", "/state", repo=run.get("repo"))
        caps = (state.get("capabilities") or {}) if status == 200 else {}
        if not (
            caps.get("task_group_modes")
            and (caps.get("task_group_base") or run["base"] == state.get("base", "main"))
            and caps.get("create_respawn")
            and WORKER_PERMISSION_MODE in (caps.get("permission_modes") or ())
            and (caps.get("launch_models") or not worker_model)
        ):
            raise LeadError("the worktree plugin is too old for a LEAD run; restart the bridge", 503)
        branch = branch_for(run["id"], step["step_id"])
        # A retry after a failed start reuses the tree it already made: /create refuses a branch twice.
        reuse = follow_up or branch in self._trees(run.get("repo"))
        base = None if reuse else self._origin_base(run, spawning=True)
        if step["kind"] == "change" and not run.get("group_id"):
            run = self._ensure_group(run["id"], base or self._origin_base(run, spawning=True))
        session = f"wt-{branch.replace('/', '-')}"
        claim = functools.partial(
            self.runs.note_spawn,
            run["id"],
            step["step_id"],
            expect=(step["state"],),
            branch=branch,
            session=session,
            profile=profile,
            follow_up=follow_up,
            brief=plan_link.current_brief(step, found["plan"], found["path"]) if found else None,
        )
        if respawn:
            self._kill_unstarted(run, step, live, "respawn", spawning=True, claim=claim)
        else:
            claim()
        # Tells still waiting for this session were meant for the worker this spawn replaces: they never arrive, and
        # their receipts say so. Typed ones too: a spawn starts only with no live worker there (§ A TELL WHILE ITS
        # WORKER SPAWNS).
        replaced = self.typist.drop_pending(session, REPLACED, kinds=(TELL_KIND,), typed_too=True)
        if replaced:
            self.tells.reopen()
        if step["kind"] == "change" and branch not in workers:
            # `start_sha` is the commit this branch is cut from, so the PR's published-base check holds
            # it to the run’s base at spawn, which may advance after group creation.
            join = {"id": run["group_id"], "branch": branch, "start_sha": base or run.get("start_sha")}
            status, body = self._wt("POST", "/group-join", join, repo=run.get("repo"))
            if status >= 400:
                return self._spawn_failed(run, step, body.get("error") or "could not join the run's task group")
        request = {
            "branch": branch,
            "profile": profile,
            "parent_session": run["lead_session"],
            "permission_mode": WORKER_PERMISSION_MODE,
        }
        if reuse:
            request["existing"] = True
        else:
            request["base"] = base
        if worker_model:
            request["model"] = worker_model
        prompt = self._worker_prompt(run, step)
        # A respawn's new brief replaces any the last attempt never delivered, or both would go. Typed ones
        # too: a spawn starts only with no live worker in that session, so the pane they were typed into is gone.
        self.typist.drop_pending(session, "superseded", kinds=(FIRST_BRIEF_KIND,), typed_too=True)
        status, body = self._wt("POST", "/create", request, repo=run.get("repo"))
        if status >= 400:
            return self._spawn_failed(run, step, body.get("error") or f"worktree create answered {status}")
        session = body.get("session") or session
        if session != f"wt-{branch.replace('/', '-')}":
            self.runs.update_step(run["id"], step["step_id"], worker_session=session)
        # EVERY worker's first line goes through the typist, Claude's too: `/create` is sent no prompt. The
        # plugin's own first-prompt typing has no queue behind it, so a brief that met a shell's update
        # question or a trust prompt was gone, and nothing said so (2026-11-27). Here it waits, held for a
        # reason `lead status` prints, and is typed once the pane is the agent's empty input.
        # Unpinned: /create mints the worker's lineage in its job; `_bind_lines` pins it once seen.
        self.typist.queue(session, None, FIRST_BRIEF_KIND, prompt)
        return 202, {
            "ok": True,
            "step": step["step_id"],
            "session": session,
            "profile": profile,
            "branch": branch,
            "route": why,
            "follow_up": follow_up,
            **({"respawn": True} if respawn else {}),
            **({"replaced": replaced} if replaced else {}),
        }

    def _ensure_group(self, run_id: str, base: str) -> dict:
        # Different steps hold different spawn locks. Recheck under the run's lock and keep it until
        # the group id is stored, so every branch joins the group its worker will report to.
        with self._lock:
            lock = self._group_locks.setdefault(run_id, threading.Lock())
        with lock:
            run = self.runs.run(run_id)
            if run.get("group_id"):
                return run
            return self._create_group(run, base)

    def _create_group(self, run: Mapping, base: str) -> dict:
        status, body = self._wt(
            "POST",
            "/group-create",
            {
                "parent_session": run["lead_session"],
                "label": f"LEAD {run['id']} · {run['title']}"[:120],
                "start_sha": base,
                "base": run["base"],
                "auto_pr": True,
                "membership": "open",
                "release": "each",
                "workers": [],
            },
            repo=run.get("repo"),
        )
        group = body.get("group") if isinstance(body.get("group"), dict) else {}
        if status >= 400 or not group.get("id"):
            raise LeadError(f"could not create the run's task group: {body.get('error') or status}", 503)
        self.runs.set_run(run["id"], group_id=group["id"], start_sha=base)
        return self.runs.run(run["id"])

    def _spawn_failed(self, run: Mapping, step: Mapping, error: str) -> tuple[int, dict]:
        self.runs.update_step(run["id"], step["step_id"], state="failed", event=("failed", {"error": error[:300]}))
        return 502, {"ok": False, "error": error}

    def _route_wait(self, run: Mapping, step: Mapping, why: str) -> tuple[int, dict]:
        self.runs.event(run["id"], "route_wait", step["step_id"], {"why": why[:300]})
        self.inbox.ask(
            source="routing",
            run_id=run["id"],
            steps=[step["step_id"]],
            blocking=True,
            session=run["lead_session"],
            title=f"{step['step_id']} waits for an account",
            detail=f"LEAD {run['id']} cannot start {step['step_id']} ({step['title']}): {why}. "
            "Free an account or edit routing.json; DISMISS once it can go.",
        )
        return 503, {"ok": False, "error": f"no profile for {step['step_id']}: {why}", "code": "route_wait"}

    def verb_tell(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead tell`: one message to a step's worker, answered with its receipt (lead/tells.py owns why).
        Every refusal past the caller's own check is written down too, and answers with its T-id. A step still
        spawning gets it behind its brief (§ A TELL WHILE ITS WORKER SPAWNS)."""
        lock = self._step_lock(caller, payload)
        if lock is None:  # no such step: `_tell` refuses it, with its receipt
            live = self._live()
            return self._tell(self._lead(caller, live)[1], payload, live)
        if not lock.acquire(timeout=TELL_WAIT_SECONDS):
            # Never past the CLI's own timeout: a tell it reports failed and the bridge queued anyway is sent twice.
            _, run = self._lead(caller, self._live())
            text = payload.get("text")
            err = LeadError(
                f"{payload.get('step')} is still starting its worker after {TELL_WAIT_SECONDS:.0f} s: nothing was queued; "
                "tell it again in a moment",
                503,
            )
            refused = self.tells.refuse(
                run["id"], str(payload.get("step") or ""), None, refused_copy(text if isinstance(text, str) else ""), err
            )
            return refused.status, refused_body(refused)
        try:
            live = self._live()
            _, run = self._lead(caller, live)  # again, under the lock: the wait may have outlived its key
            return self._tell(run, payload, live)
        finally:
            lock.release()

    def _tell(self, run: Mapping[str, Any], payload: Mapping[str, Any], live: Mapping[str, dict]) -> tuple[int, dict]:
        step_id = str(payload.get("step") or "")
        text = payload.get("text")
        raw: str = text if isinstance(text, str) else ""  # as written (§ A LONG TELL IS A FILE)
        # JSON can carry half a surrogate pair, which neither a file nor the database can write: refused, and the
        # refusal's own row keeps a copy that can be written.
        unwritable = raw != raw.encode("utf-8", "replace").decode("utf-8")
        if unwritable:
            raw = raw.encode("utf-8", "replace").decode("utf-8")
        source = payload.get("from") if isinstance(payload.get("from"), str) else None
        qid = payload.get("question") if isinstance(payload.get("question"), str) and payload.get("question") else None
        step: dict | None = None
        try:
            step = self.runs.step(run["id"], step_id)
            if "rehearsal" in payload:
                expected = {"run": run["id"], "branch": step.get("branch"), "worker": step.get("worker_session")}
                if (
                    payload["rehearsal"] != expected
                    or run.get("hold")
                    or not run.get("scope")
                    or step["state"] not in ("working", "ready", "published")
                    or step["kind"] != "change"
                    or step_id in self.inbox.parked_steps(run["id"])
                    or step_id in outside_steps(run, self.runs.steps(run["id"]))
                    or qid
                    or payload.get("supersede")
                    or payload.get("keep")
                ):
                    raise LeadError("rehearsal target changed or unavailable", 409)
            if not raw.strip():
                raise LeadError("tell needs text")
            if unwritable:
                raise LeadError("a tell must be text: this one holds a character UTF-8 cannot write")
            if len(raw) > TELL_MAX:
                raise LeadError(f"a tell is at most {TELL_MAX} characters, and this is {len(raw)}: send a summary", 413)
            worker = self._worker_row(step, live)
            lineage, after = self._identity(worker), None
            if step["state"] == "spawning":  # its worker is not proven yet: the tell waits behind its brief
                lineage, after = None, self._spawn_brief(run, step)
            elif worker is None or not step.get("worker_lineage"):  # a name nobody proved is no worker of ours
                raise LeadError(f"{step['step_id']} has no live worker; `spawn {step['step_id']} --follow-up` instead", 409)
            line = self._tell_line(run, step["step_id"], raw, source)
        except LeadError as err:
            refused = self.tells.refuse(
                run["id"], step_id, (step or {}).get("worker_session"), refused_copy(raw), err, question=qid, source=source
            )
            return refused.status, refused_body(refused)
        # Past here the tell is queued or refused by `accept` alone: nothing after it may write a second receipt.
        with self._typing:  # no flush is mid-submit while the queue changes, nor until the answer is read
            try:
                queued_id, superseded = self.tells.accept(
                    run,
                    step,
                    line,
                    lineage,
                    question=qid,
                    resolution=raw,
                    source=source,
                    supersede=bool(payload.get("supersede")),
                    raw=refused_copy(raw),
                    after=after,
                    keep=payload.get("keep") is True,
                )
            except TellRefused as err:
                return err.status, refused_body(err)
            self._flush_held(live)
            waiting = self.typist.pending(step["worker_session"])
            mine = next((item for item in waiting if item["id"] == queued_id), None)
            # A message from another session goes after a tell, unless its keys are in the input (pane_typist.py `_in_turn`).
            ahead = sum(
                1 for item in waiting if item["id"] < queued_id and (item["kind"] != MESSAGE_KIND or self.typist.typed(item))
            )
            receipt = self.tells.answer(queued_id, hold=(mine or {}).get("hold"), ahead=ahead)
        if receipt["outcome"] != REFUSED:  # a tell dropped before it answered was never told, and moves no step
            if step["state"] == "reopened":
                with contextlib.suppress(LeadError):  # another path moved the step since: it is no longer reopened
                    self.runs.update_step(run["id"], step["step_id"], state="working", expect=("reopened",))
            self.runs.event(run["id"], "told", step["step_id"], {"question": qid, "from": source, "tell": tell_id(queued_id)})
        status, body = self._told(receipt, superseded, ahead)
        if step["state"] == "spawning" and receipt["outcome"] == QUEUED:
            found = self.bridge.plan_for_path(run.get("plan_path"))
            body["late"] = plan_link.before_it_starts(step, found["plan"] if found else None, receipt["id"])
        return status, body

    def _spawn_brief(self, run: Mapping, step: Mapping) -> int:
        """The T-id of the brief a spawning step's attempt queued, which a tell to it follows (§ A TELL WHILE ITS
        WORKER SPAWNS); a LeadError when that attempt has none a tell could follow."""
        sid, spawned_at = step["step_id"], step.get("spawned_at")
        line = self.typist.last_line(step["worker_session"], FIRST_BRIEF_KIND)
        if line is None or (spawned_at is not None and line["queued_at"] < spawned_at):
            raise LeadError(f"{sid} is spawning and its brief is not queued: `lead status`, then `spawn {sid}` again", 409)
        if line["dropped"] is not None:
            raise LeadError(
                f"{sid}'s brief T-{line['id']} was dropped ({line['dropped']}), so no tell can follow it: "
                f"`spawn {sid} --respawn` or abandon it",
                409,
            )
        return int(line["id"])

    def _tell_line(self, run: Mapping, step_id: str, text: str, source: str | None) -> str:
        """The line a tell is queued as: the tell itself when it is typed intact, else the line naming the file it
        is kept in (module note § A LONG TELL IS A FILE). A LeadError when it can be neither."""
        typed = brief.tell_line(run, step_id, text, source)
        if typed is not None:
            return typed
        data = text.encode("utf-8")  # `verb_tell` refused a text UTF-8 cannot write
        try:
            kept = plan_ask.keep_exact(self.run_root / run["id"] / "tells", data, "this long tell")
            path = plan_ask.path_for_prompt(
                str(kept), plan_ask.PATH_MAX, "the folder the rack keeps a long tell in", absolute=True
            )
        except PlanError as err:
            raise LeadError(f"{err}; it was not sent, nor a cut copy of it", 503) from err
        note = {
            "path": path,
            "sha256": hashlib.sha256(data).hexdigest(),
            "chars": len(text),
            "lines": len(text.splitlines()) or 1,
            "gist": plan_ask.gist(text),
        }
        line = brief.note_line(run, step_id, note, source)
        if not typed_intact(line) or brief.note_of(line) is None:
            raise LeadError("the line naming this long tell's file would not type intact; it was not sent", 503)
        return line

    @staticmethod
    def _told(receipt: Mapping[str, Any], superseded: int, ahead: int) -> tuple[int, dict]:
        """A tell's answer: its receipt's `id`, `outcome` and `reason`, and the fields a lead read before
        receipts (`queued`, `delivered`, `superseded`, `hold`, `ahead`), kept as they were."""
        outcome = receipt["outcome"]
        body: dict[str, Any] = {
            "ok": outcome != REFUSED,
            "queued": outcome != REFUSED,
            "id": receipt["id"],
            "delivered": outcome == DELIVERED,
            "outcome": outcome,
            **({"reason": receipt["reason"]} if receipt.get("reason") else {}),
            **({"note": receipt["note"]} if receipt.get("note") else {}),
            **({"keep": True} if receipt.get("keep") else {}),
            **({"superseded": superseded} if superseded else {}),
        }
        if outcome == QUEUED:
            # Still waiting: why, and how many older lines go first. A lead reads this at once, not an hour on.
            body.update(hold=receipt["reason"], ahead=ahead)
        if outcome == REFUSED:
            # Queued, then dropped before the tell could answer: a 409 like every refusal, with its receipt.
            return 409, {**body, "error": f"{receipt['id']} was not delivered: {receipt['reason']}"}
        return 202, body

    def verb_receipt(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead receipt T-…`: what one tell of this run answered, and what its line has done since."""
        _, run = self._lead(caller, self._live())
        match = QUEUED_ID_RE.fullmatch(str(payload.get("tell") or ""))
        if match is None:
            raise LeadError("name the tell: T-… (every `lead tell` answers with one)")
        receipt = self.tells.receipt(int(match.group(1)), run_id=run["id"])
        if receipt is None:
            raise LeadError(f"{match.group(0)} is no tell of {run['id']}", 404)
        return 200, {"ok": True, "receipt": receipt, "text": receipt_text(receipt)}

    def verb_drop(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead drop T-…`: take back one line still waiting for a worker of this run (pane_typist.py § QUEUED)."""
        _, run = self._lead(caller, self._live())
        match = QUEUED_ID_RE.fullmatch(str(payload.get("queued") or ""))
        if match is None:
            raise LeadError("name the queued line: T-… (`lead status` lists them)")
        sessions = {s["worker_session"] for s in self.runs.steps(run["id"]) if s.get("worker_session")}
        dropped = self.typist.drop(int(match.group(1)), "dropped by the lead", sessions=sessions, kinds=LEAD_KINDS)
        if dropped is None:
            raise LeadError(
                f"{match.group(0)} is not waiting for a worker of {run['id']} (typed already, being typed, or in its input)", 409
            )
        reopened = self.tells.reopen()  # its answer never arrived: the question it answered is open again
        return 200, {
            "ok": True,
            "dropped": match.group(0),
            "text": dropped["text"],
            **({"reopened": reopened} if reopened else {}),
        }

    def verb_question(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead question Q-…`: one worker question of this run, whole (`lead status` shortens a long one)."""
        _, run = self._lead(caller, self._live())
        question = self.runs.question(str(payload.get("question") or ""))
        if question["run_id"] != run["id"]:
            raise LeadError("no such question in this run", 404)
        return 200, {"ok": True, "question": question, "text": brief.question_text(question)}

    def verb_escalate(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        _, run = self._lead(caller, self._live())
        if payload.get("withdraw") is not None:
            return self._withdraw(run, payload)
        qid = payload.get("question")
        question = self.runs.question(qid) if isinstance(qid, str) and qid else None
        blocking = payload.get("blocking")
        if not isinstance(blocking, bool):
            raise LeadError('say whether it blocks: --blocking, or --assume "what the work does meanwhile"')
        steps = payload.get("steps") or ([question["step_id"]] if question else [])
        if not isinstance(steps, list) or not all(isinstance(s, str) for s in steps):
            raise LeadError("steps is a list of step ids")
        known = {s["step_id"] for s in self.runs.steps(run["id"])}
        if set(steps) - known:
            raise LeadError(f"unknown steps: {', '.join(sorted(set(steps) - known))}")
        result = self.inbox.ask(
            source="lead",
            run_id=run["id"],
            steps=steps,
            blocking=blocking,
            assumption=payload.get("assume"),
            options=payload.get("options"),
            session=run["lead_session"],
            session_lineage=run["lead_identity"],
            title=payload.get("title") or (question or {}).get("text"),
            detail=payload.get("detail") or (question or {}).get("text") or "",
        )
        if question is not None and question["state"] == "open":
            if result["outcome"] in ("answered", "dismissed"):
                self.runs.settle_question(question["id"], state="resolved", resolution=result["answer"], source=result["key"])
            else:
                self.runs.settle_question(question["id"], state="escalated", decision_key=result["key"])
        return (201 if result["outcome"] == "opened" else 200), {"ok": True, **result}

    def _withdraw(self, run: Mapping, payload: Mapping[str, Any]) -> tuple[int, dict]:
        """`lead escalate --withdraw D-… --reason "…"`: the lead takes back an escalation of its OWN run that
        is moot (inbox.py § WITHDRAWN). Never another source's row, never one already answered."""
        key = payload.get("withdraw")
        reason = flat(payload.get("reason"), MAX_REASON)
        if not isinstance(key, str) or not key:
            raise LeadError("name the decision to withdraw: D-…")
        if not reason:
            raise LeadError('say why it is moot: --reason "…"')
        row = self.inbox.source_of(key)
        if row is None or row["source"] != "lead" or row["run_id"] != run["id"]:
            raise LeadError(f"{key} is not a decision this run's lead opened", 404)
        if row["state"] != "open":
            raise LeadError(f"{key} is already {row['state']}", 409)
        if not self.inbox.withdraw(key, reason=reason, by=f"lead {run['lead_session']}"):
            raise LeadError(f"{key} is no longer open", 409)
        self.runs.event(run["id"], "withdrawn", None, {"decision": key, "reason": reason, "steps": row["steps"]})
        return 200, {"ok": True, "key": key, "outcome": "withdrawn", "unparked": row["steps"]}

    # ── a chosen step's review (lead/step_review.py) ──

    def delivered(self, run_id: str, step_id: str) -> Delivered:
        """What the step stands at now, read anew: owned by lead/step_review.py `Delivered` — see the note there."""
        run, step = self.runs.run(run_id), self.runs.step(run_id, step_id)
        group = self._groups(run.get("repo")).get(run.get("group_id") or "") or {}
        workers = merged_overlay([step], {w["branch"]: w for w in group.get("workers", []) if isinstance(w, dict)})
        worker = workers.get(step.get("branch") or "") or {}
        revision, lineage = self._revision(step, worker), step.get("worker_lineage")
        if step["kind"] == "report":
            return Delivered(revision, lineage, report=step.get("report_path"))
        tree = (self._trees(run.get("repo")).get(step.get("branch") or "") or {}).get("path")
        root = tree if isinstance(tree, str) and Path(tree).is_dir() else self._repo_root(run)
        return Delivered(revision, lineage, root=root, start=worker.get("start_sha"), title=worker.get("title"))

    @staticmethod
    def _revision(step: Mapping, worker: Mapping) -> str | None:
        """The commit or digest a step has delivered: its claim, else the head its own PR merged at (close.py § DELIVERED BY
        HAND), or its saved report."""
        if step["kind"] == "report":
            return f"sha256:{step['report_sha256']}" if step.get("report_sha256") else None
        head = worker.get("head") if worker.get("stage") == "ready" else None
        head = head or (worker.get("pr_head") if worker.get("pr_state") == "merged" else None)
        return head if isinstance(head, str) and SHA_RE.fullmatch(head) else None

    def _review_line(self, run: Mapping, step: Mapping, worker: Mapping, reviews: Mapping | None) -> str | None:
        """What a chosen step's review came to, or None for a step nobody chose."""
        if reviews is None or self.reviews.chosen(run, step) is None:
            return None
        landed = None
        if step["kind"] == "change" and worker.get("pr_state") == "merged":
            landed = Landed(worker.get("pr_head"), (step.get("merged") or {}).get("by") == "lead merge")
        plan_step = plan_step_in(step, run.get("plan_waves") or {}) or ""
        return review_line(reviews["summaries"], plan_step, self._revision(step, worker), landed)

    def _review_said(self, run_id: str, step_id: str) -> dict:
        """The answer of a merge or a close, when its step was chosen: `review`, the same phrase as in `lead status`. What it
        is added to is done, so a fault here leaves it out and changes nothing."""
        try:
            run, step = self.runs.run(run_id), self.runs.step(run_id, step_id)
            if self.reviews.chosen(run, step) is None:
                return {}
            worker = self._workers(run).get(step.get("branch") or "") or {}
            line = self._review_line(run, step, worker, self.reviews.view(run))
        except Exception as err:  # noqa: BLE001 — the merge or the close is made, and its answer says so
            self.bridge.log(f"lead reviews: {run_id} {step_id} is answered without its review ({type(err).__name__})")
            return {}
        return {"review": f"{line}. It only advises"} if line else {}

    def _await_review(self, run: Mapping, step: Mapping) -> None:
        """The one wait for a chosen step's review. Its fault, too, stops nothing."""
        try:
            revision = self.delivered(run["id"], step["step_id"]).revision
        except Exception as err:  # noqa: BLE001 — a review only advises
            self.bridge.log(f"lead reviews: {run['id']} went on without its review ({type(err).__name__})")
            return
        self.reviews.notify("before", run, step, revision)

    def _still_leads(self, run: Mapping, caller: Caller) -> dict:
        """`run`, read again after a wait. The key may have been rotated, or the run ended, meanwhile, and another run of
        this lead's can have a step of the same id."""
        _, again = self._lead(caller, self._live())
        if again["id"] != run["id"]:
            raise LeadError(f"this lead now leads {again['id']}, not {run['id']}", 409)
        return again

    def _review_before_close(self, payload: Mapping[str, Any], caller: Caller) -> dict:
        """Wait for a chosen step's review when its close would go on (lead/step_review.py, THE WAIT). It decides nothing:
        `verb_close` reads every fact after this, of the run it answers."""
        live = self._live()
        _, run = self._lead(caller, live)
        step = self.runs.step(run["id"], str(payload.get("step")))
        if step["state"] == "closed" or self.reviews.chosen(run, step) is None:
            return run
        facts = self.close_facts(run, step, live, open_pr=payload.get("open_pr") is True)
        if decide_close(facts)[0] is not None or _stays_abandoned(step, facts):
            return run
        self._await_review(run, step)
        return self._still_leads(run, caller)

    def _review_before_merge(self, run: Mapping, step_id: str, caller: Caller) -> Mapping:
        """The same for a merge, before its budget of time starts. Answers the run this lead leads after the wait."""
        step = self.runs.step(run["id"], step_id)
        if self.reviews.chosen(run, step) is None or step["state"] in NO_PR_STATES:
            return run
        code, why = decide_merge(self.merge_facts(run, step, self._live()))
        if code is not None and not retryable(code, why):
            return run
        self._await_review(run, step)
        return self._still_leads(run, caller)

    def verb_close(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        run = self._review_before_close(payload, caller)
        live = self._live()
        step = self.runs.step(run["id"], str(payload.get("step")))
        if step["state"] == "closed":
            raise LeadError(f"{step['step_id']} is already closed", 409)
        facts = self.close_facts(run, step, live, open_pr=payload.get("open_pr") is True)
        if _stays_abandoned(step, facts):
            raise LeadError(f"{step['step_id']} is abandoned, and its branch has no merged PR to close it on", 409)
        code, why = decide_close(facts)
        if code is not None:
            return 409, {"ok": False, "code": code, "error": why}
        if "advancing" in payload:
            current = self._still_leads(run, caller)
            if (
                payload["advancing"] != current["id"]
                or current.get("hold")
                or step["state"] != "published"
                or facts.merge_check != MERGED
                or not facts.claim_head
            ):
                raise LeadError("automatic close requires an unheld run and a verified merge of the claim", 409)
        report = step.get("report_sha256")
        delivered_at = (
            (f"sha256:{report}" if report else None) if step["kind"] == "report" else facts.claim_head or facts.merged_head
        )
        self.reviews.notify("close", run, step, delivered_at)
        killed = False
        if facts.live:
            again = self._live().get(step["worker_session"])
            if again is not None and self._identity(again) != step["worker_lineage"]:
                return 409, {"ok": False, "code": "not_the_worker", "error": "the name changed hands mid-check"}
            if again is not None:
                status, body = self.bridge.kill(step["worker_session"])
                if status >= 400:
                    return 500, {"ok": False, "error": body.get("error") or "the kill failed"}
                killed = bool(body.get("killed"))
        delivered = delivery(facts)
        open_pr = open_pr_used(facts)
        record = {
            "claim": facts.claim_head,
            "killed": killed,
            "at": self._clock(),
            "kind": step["kind"],
            "delivered": delivered,
            **({"merged_head": facts.merged_head} if not facts.claim_head and facts.merged_head else {}),
            # lead/close.py § MERGE EVIDENCE: the PR, what GitHub said of it, and an `--open-pr` that let it pass.
            **({"pr": facts.pr_url, "merge": facts.merge_check or "unasked"} if step["kind"] == "change" else {}),
            **({"open_pr": True} if open_pr else {}),
        }
        proof = facts.merge_proof if facts.merge_check == MERGED and facts.merge_proof != step.get("merged") else None
        self.runs.update_step(
            run["id"],
            step["step_id"],
            state="closed",
            closed_at=self._clock(),
            close_facts=record,
            expect=(step["state"],),
            event=("closed", {"killed": killed, "delivered": delivered, **({"open_pr": True} if open_pr else {})}),
            **({"merged": proof} if proof else {}),
        )
        out = {"ok": True, "step": step["step_id"], "killed": killed, "delivered": delivered}
        if step["kind"] == "change":
            out["merged"] = facts.merge_check == MERGED
        if open_pr:
            out["note"] = "closed with its PR open: the plan ticks this step once the bridge sees that PR merge"
        return 200, {**out, **self._review_said(run["id"], step["step_id"])}

    def close_facts(self, run: Mapping, step: Mapping, live: Mapping[str, dict], *, open_pr: bool = False) -> CloseFacts:
        row = live.get(step.get("worker_session") or "")
        lineage = (row or {}).get("lineage") or {}
        children = running_descendants(live.values()).get(step.get("worker_session") or "", 0) if row else 0
        questions = [q["id"] for q in self.runs.questions(run["id"]) if q["step_id"] == step["step_id"]]
        questions += self.inbox.open_for_step(run["id"], step["step_id"], blocking_only=True)
        tree = self._trees(run.get("repo")).get(step.get("branch") or "") or {}
        path = Path(tree["path"]) if tree.get("path") else None
        facts = CloseFacts(
            run_open=run["state"] == "open",
            step_known=True,
            kind=step["kind"],
            worker_session=step.get("worker_session"),
            recorded_lineage=step.get("worker_lineage"),
            run_identity=run["lead_identity"],
            live_lineage=lineage.get("id"),
            live_parent=lineage.get("parent_id"),
            live=row is not None,
            state=(row or {}).get("state"),
            open_questions=questions,
            children_running=children,
            tree_clean=tree_clean(path, self.bridge.git),
        )
        if facts.tree_clean is False:  # the refusal names what (lead/close.py § A DIRTY TREE, NAMED)
            dirty = self._dirt(step, path)
            if dirty is not None and dirty.copies and not dirty.total:
                facts.tree_clean = True  # only copies of its own saved report: lead/close.py § A SAVED REPORT'S OWN COPY
            facts.dirty = dirty_text(dirty) if dirty and dirty.total else ""
        if step["kind"] == "report":
            facts.report_ok, facts.report_stale = self._report_read(step)
            return facts
        worker = self._workers(run).get(step.get("branch") or "") or {}
        if worker.get("stage") == "ready" and SHA_RE.fullmatch(str(worker.get("head") or "")):
            facts.claim_head = worker["head"]
            branch = worker.get("publication_branch") or step.get("branch")
            facts.claim_published, facts.head_published = publication(path, branch, facts.claim_head, worker, self.bridge.git)
        elif worker.get("pr_state") == "merged" and SHA_RE.fullmatch(str(worker.get("pr_head") or "")):
            # No claim, but its own PR merged: close.py § DELIVERED BY HAND.
            facts.merged_head = worker["pr_head"]
            facts.head_at_merge = head_is(path, facts.merged_head, self.bridge.git)
        # close.py § MERGE EVIDENCE: GitHub is asked when the guard needs it (AUTO-MERGE) or a merge may be there to
        # prove (the record says merged, or the bridge merged it); a MANUAL close of an open PR asks nothing.
        facts.merge_mode = self.runs.merge_mode(run["lead_identity"])
        facts.open_pr_override = open_pr
        facts.pr_url = self._pr_url(step, worker)
        expected = facts.claim_head or facts.merged_head
        if expected and (facts.merge_mode == AUTO_MERGE or worker.get("pr_state") == "merged" or step.get("merged")):
            facts.merge_check, facts.merge_why, facts.merge_proof = self._verify_merge(run, step, worker, expected, by="close")
        return facts

    def _dirt(self, step: Mapping, path: Path | None) -> Dirty | None:
        """What `git status` lists in the step's worktree, a report step's copies of its saved report left out.
        Owned by lead/close.py § A SAVED REPORT'S OWN COPY — see the note there."""
        digest = step.get("report_sha256") if step.get("kind") == "report" else None
        return dirty_paths(path, self.bridge.git, report_sha256=digest)

    @staticmethod
    def _pr_url(step: Mapping, worker: Mapping) -> str | None:
        """The step's own PR: the task group's record for its branch, else what a merge or a close recorded."""
        for url in (worker.get("pr_url"), (step.get("merged") or {}).get("url"), (step.get("close_facts") or {}).get("pr")):
            if isinstance(url, str) and url:
                return url
        return None

    def _verify_merge(
        self, run: Mapping, step: Mapping, worker: Mapping, expected: str, *, by: str
    ) -> tuple[str, str, dict | None]:
        """(verdict, why, proof) for the step's own PR having merged exactly `expected` (close.py § MERGE EVIDENCE).
        A merge the bridge made of that commit is its own proof; anything else is GitHub's word, never the record's."""
        record = step.get("merged")
        if isinstance(record, dict) and record.get("head") == expected:
            return MERGED, f"PR {record.get('pr') or '?'} merged by the bridge", record
        url = self._pr_url(step, worker)
        where = repo_of(url or "")
        if where is None:
            return "no_pr", "the step has no GitHub pull request" + (f" ({url})" if url else ""), None
        code, out = self.bridge.gh(["gh", "pr", "view", where[1], "--repo", where[0], "--json", PROOF_FIELDS])
        pr = read_pr(out) if code == 0 else None
        branch = worker.get("publication_branch") or step.get("branch") or ""
        verdict, why = verify_merge(pr, branch=branch, base=run["base"], head=expected, gh_error="" if code == 0 else out[:300])
        if verdict != MERGED or pr is None:
            return verdict, why, None
        proof = {
            "pr": pr["number"],
            "url": url,
            "branch": branch,
            "base": run["base"],
            "head": expected,
            "commit": pr["commit"],
            "at": self._clock(),
            "by": by,
        }
        return verdict, why, proof

    def _settle_merges(self, run: Mapping, workers: Mapping[str, Mapping]) -> bool:
        """Verify, once its PR merges, each closed change step that has no merge proof yet, and store the proof
        (close.py § MERGE EVIDENCE, rule 2): what lets a step closed on an open PR (MANUAL-MERGE, `--open-pr`), or
        closed before this rule, earn its plan tick later. GitHub is asked at once when the task group's record says
        merged and the step was not seen merged, else at most every `SETTLE_RETRY_SECONDS`. True when one landed."""
        now = self._clock()
        landed = False
        for step in self.runs.steps(run["id"]):
            if step["state"] != "closed" or step["kind"] != "change" or merge_proof(step) is not None:
                continue
            closed = step.get("close_facts") or {}
            expected = closed.get("claim") or closed.get("merged_head")
            if not isinstance(expected, str) or not SHA_RE.fullmatch(expected):
                continue
            worker = workers.get(step.get("branch") or "") or {}
            key = (run["id"], step["step_id"])
            last, seen_merged = self._settled.get(key, (None, False))
            says_merged = worker.get("pr_state") == "merged"
            if last is not None:
                # With a record, the task group polls the PR and says when to ask: at once when it turns merged,
                # then again only after a failed verification. With none (a cleaned worktree), every retry.
                due = now - last >= SETTLE_RETRY_SECONDS and (says_merged or not worker)
                if not (says_merged and not seen_merged) and not due:
                    continue
            verdict, _why, proof = self._verify_merge(run, step, worker, expected, by="after close")
            if verdict != "no_pr":  # nothing names its PR: GitHub was not asked, so no retry clock starts
                self._settled[key] = (now, says_merged)
            if verdict != MERGED or proof is None:
                continue
            detail = {"pr": proof.get("url"), "after_close": True}
            self.runs.update_step(run["id"], step["step_id"], merged=proof, event=("merged", detail))
            self._settled.pop(key, None)
            landed = True
        return landed

    @staticmethod
    def _report_read(step: Mapping) -> tuple[bool, bool]:
        """(ok, stale): the bridge's copy hashes to the recorded report, or a report was recorded and it does not."""
        path = step.get("report_path")
        if not path or not step.get("report_sha256"):
            return False, False
        try:
            data = Path(path).read_bytes()
        except OSError:
            return False, True
        ok = bool(data.strip()) and hashlib.sha256(data).hexdigest() == step["report_sha256"]
        return ok, not ok

    # ── merging (lead/merge.py; the setting: lead/runs.py § THE MERGE SETTING) ────────

    def verb_merge(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead merge <step>`: the bridge merges the step's PR after checking it itself (lead/merge.py), riding out
        GitHub's passing failures (§ RETRYING A TRANSIENT FAILURE). Then the steps that waited on it are spawnable
        at once (`merged_overlay`), and `lead close` closes the step."""
        _, run = self._lead(caller, self._live())
        step_id = self.runs.step(run["id"], str(payload.get("step")))["step_id"]
        if run.get("hold"):  # runs.py § A HELD RUN; read again right before the merge is sent (`_merge`)
            return 409, {"ok": False, "code": "held", "error": f"nothing is merged: {held_refusal(run['hold'])}"}
        key = (run["id"], step_id)
        with self._merging_lock:
            if key in self._merging:
                why = f"{step_id}'s merge is already running: its answer comes to the call that started it"
                return 409, {"ok": False, "code": "merging", "error": why}
            self._merging.add(key)
        try:
            status, body = self._merge(self._review_before_merge(run, step_id, caller), step_id, caller)
            return status, {**body, **self._review_said(run["id"], step_id)} if status == 200 else body
        finally:
            self._gh_end.at = None
            with self._merging_lock:
                self._merging.discard(key)

    def _gh(self, argv: list[str]) -> tuple[int, str]:
        """`bridge.gh`, held to the end of a `lead merge` running on this thread: a call that could end past it is
        not made (lead/merge.py § THE WHOLE COMMAND HAS ONE END). Every other thread calls gh as it always did."""
        end = getattr(self._gh_end, "at", None)
        if end is not None and not gh_fits(self._clock(), end):
            return 1, GH_NO_TIME
        return self.bridge.gh(argv)

    def _merge(self, run: Mapping, step_id: str, caller: Caller) -> tuple[int, dict]:
        """`verb_merge`'s tries, each from a fresh read (lead/merge.py § RETRYING A TRANSIENT FAILURE)."""
        retries = Retries(started=self._clock())
        deadline = retries.started + MERGE_DEADLINE
        end = self._gh_end.at = retries.started + MERGE_BUDGET  # every gh call of this thread ends by it (`_gh`)
        sent: tuple[MergeFacts, str, str] | None = None  # (facts, method, head) of a `gh pr merge` that failed
        method: str | None = None
        told = False  # the review callback hears of one merge once, however often it is tried
        code, why = None, ""  # the last try's refusal, which an exhausted answer keeps

        def refuse(status: int, refusal: str, error: str, *, again: str = "", **more: object) -> tuple[int, dict]:
            # Once a merge was sent, no refusal is said before GitHub is asked whether it landed (§ RETRYING).
            # `again`: when to run it again, for a refusal that ends with nothing merged as far as this command knows.
            if sent is not None:
                landed = self._landed(run, sent, step_id, retries, final=True)
                if landed is not None:
                    return landed
                if again:  # GitHub said OPEN, and a read can lag a merge: this command cannot say nothing merged
                    number = (repo_of(sent[0].pr_url or "") or ("", "?"))[1]
                    error = (
                        f"{error}. GitHub still showed PR {number} open after a merge that failed, so it may yet land: "
                        f"the next `tldrack lead merge {step_id}` asks GitHub first whether it did, and never merges twice"
                    )
            elif again:
                error = f"{error}. Nothing merged: run `tldrack lead merge {step_id}` again {again}"
            return status, retries.refusal(refusal, error, self._clock(), **more)

        def out_of_time(doing: str) -> tuple[int, dict]:
            # A gh call skipped for want of time (`GH_NO_TIME`) is this command's limit, not GitHub's answer.
            return refuse(503, "out_of_time", f"no time left {doing} before this command's end", again="now")

        while True:
            if retries.tries:
                wait = retry_wait(retries.tries, deadline - self._clock())
                if wait is None:
                    break
                self.bridge.log(f"lead merge {step_id}: try {retries.tries + 1} in {wait:g}s ({why[:120]})")
                self.bridge.sleep(wait)
            retries.tries += 1
            if retries.tries > 1:
                try:  # the key may have been rotated, the run ended, while this waited
                    _, again = self._lead(caller, self._live())
                except LeadError as err:  # a revoked key answers `no_key`, so the CLI rebinds and asks again
                    code = getattr(err, "code", None) or "not_the_lead"
                    return refuse(err.status, code, f"{err}: nothing more is merged for this lead")
                if again["id"] != run["id"]:
                    return refuse(409, "not_the_lead", f"this lead now leads {again['id']}, not {run['id']}")
                run = again
            if sent is not None:
                # The last `gh pr merge` failed in a way that may have landed: ask GitHub first, setting or not.
                landed = self._landed(run, sent, step_id, retries)
                if landed is not None:
                    return landed
            step = self.runs.step(run["id"], step_id)
            if step["state"] in NO_PR_STATES:
                return refuse(409, "no_pr", f"{step_id} is {step['state']}: it has no pull request to merge")
            facts = self.merge_facts(run, step, self._live())
            code, why = decide_merge(facts)
            if code is not None and GH_NO_TIME in why:
                return out_of_time("to read the PR")
            if code is not None:
                if retryable(code, why):
                    retries.retried(retry_reason(code, why, "reading the PR"))
                    continue
                return refuse(409, code, why)
            slug, number = repo_of(facts.pr_url or "") or ("", "")
            if method is None:
                method, why, again_later = self._merge_method(run, slug)
                if method is None and GH_NO_TIME in why:
                    return out_of_time("to work out how it merges")
                if method is None:
                    if again_later:
                        code = "gh_error"
                        retries.retried(retry_reason(code, why, "working out the method"))
                        continue
                    return refuse(409, "no_method", why)
            claim = facts.claim_head or ""
            if not told:
                told = True
                self.reviews.notify("merge", run, step, claim)
            if not merge_fits(self._clock(), end):
                return out_of_time(f"to merge PR {number} and record it")
            hold = self.runs.run(run["id"]).get("hold")
            if hold:  # a `lead hold` that landed while this read the PR or waited to retry (runs.py § A HELD RUN)
                return refuse(409, "held", f"PR {number} is not merged: {held_refusal(hold)}")
            exit_code, out = self._gh(merge_argv(slug, number, method, claim))
            if exit_code == 0:
                return self._record_merge(run, step_id, facts, method, retries)
            if not transient(out):
                return refuse(502, "github_refused", f"GitHub refused the merge of PR {number}: {out}")
            sent, code, why = (facts, method, claim), "github_unavailable", f"GitHub failed while merging PR {number}: {out}"
            retries.retried(retry_reason(code, why, "merging"))
        # Spent: the last try's own refusal (`unknown`, `gh_error`), or `github_unavailable` for a failed merge.
        status = 503 if code == "github_unavailable" else 409
        return refuse(status, code or "gh_error", why, again="in a few minutes", exhausted=True)

    def _landed(
        self, run: Mapping, sent: tuple[MergeFacts, str, str], step_id: str, retries: Retries, *, final: bool = False
    ) -> tuple[int, dict] | None:
        """Did the `gh pr merge` that failed land after all (lead/merge.py § RETRYING A TRANSIENT FAILURE)? Its
        recorded merge when GitHub says merged at the commit sent, a refusal when merged at another head, None
        when it is still open and the tries go on. A read gh cannot give is None too, unless it is `final` or
        not GitHub's passing trouble: then the merge may have landed, and that is the answer."""
        facts, method, head = sent
        slug, number = repo_of(facts.pr_url or "") or ("", "")
        pr, out = read_pull(self._gh, slug, number)
        if pr is None:
            if not final and transient(out):
                return None
            error = (
                f"GitHub failed while merging PR {number}, and gh cannot say whether it merged ({out[:200]}): "
                f"`tldrack lead status` shows it once GitHub answers; `tldrack lead merge {step_id}` again never merges twice"
            )
            return 502, retries.refusal("merge_unconfirmed", error, self._clock())
        if pr["state"] != "MERGED":
            return None
        if pr["head_sha"] != head:
            error = f"PR {number} merged at {pr['head_sha'][:12]}, not the tested commit {head[:12]} this merge sent"
            return 409, retries.refusal("merged", error, self._clock())
        return self._record_merge(run, step_id, facts, method, retries)

    def _record_merge(self, run: Mapping, step_id: str, facts: MergeFacts, method: str, retries: Retries) -> tuple[int, dict]:
        """GitHub merged the step's PR at its tested commit: read the merge commit, store the merge on the step,
        and say which steps can spawn now."""
        slug, number = repo_of(facts.pr_url or "") or ("", "")
        # One read for the merge commit. GitHub took this merge, so a read that fails records it all the same, with
        # no commit; only a state GitHub names that is not MERGED (a merge queue) leaves it unrecorded.
        exit_code, out = self._gh(["gh", "pr", "view", number, "--repo", slug, "--json", "state,mergeCommit"])
        after = _json_object(out) if exit_code == 0 else {}
        state = str(after.get("state") or "").upper()
        if state and state != "MERGED":
            error = (
                f"gh merged PR {number} without an error, but GitHub says {state}, not MERGED (a merge queue?): "
                "`lead status` shows it once it lands"
            )
            return 502, retries.refusal("not_merged", error, self._clock())
        step = self.runs.step(run["id"], step_id)
        commit = (after.get("mergeCommit") or {}).get("oid") if isinstance(after.get("mergeCommit"), dict) else None
        record = {
            "pr": int(number),
            "url": facts.pr_url,
            "branch": facts.branch,
            "base": facts.base,
            "head": facts.claim_head or "",
            "commit": commit if isinstance(commit, str) else None,
            "method": method.removeprefix("--"),
            "at": self._clock(),
            "by": "lead merge",
        }
        # The watcher must not announce this merge a second time: its last-seen facts already say merged.
        observed = {**(step.get("observed") or {}), "pr_state": "merged"}
        detail = {"pr": facts.pr_url, "by": "lead merge", "method": record["method"]}
        self.runs.update_step(run["id"], step_id, merged=record, observed=observed, event=("merged", detail))
        self._tell_merged(run, facts.pr_url)
        steps = self.runs.steps(run["id"])
        workers = self._workers(run)
        merged = {s["step_id"] for s in steps if (workers.get(s.get("branch") or "") or {}).get("pr_state") == "merged"}
        by_id = {s["step_id"]: s for s in steps}
        spawnable = [
            s["step_id"]
            for s in steps
            if step_id in s["after"] and s["state"] in ("pending", "failed") and deps_met(s, by_id, merged)
        ]
        return 200, {
            "ok": True,
            "step": step_id,
            "pr": int(number),
            "method": record["method"],
            "commit": record["commit"],
            "spawnable": spawnable,
            "next": f"`tldrack lead close {step_id}`"
            + (f", then spawn {', '.join(spawnable)}" if spawnable else "")
            + (" (already closed)" if step["state"] == "closed" else ""),
            **retries.fields(self._clock()),
        }

    def _tell_merged(self, run: Mapping, url: str | None) -> None:
        """The worktree plugin learns of this merge now, not at its next look at GitHub (its `pull_request_merged`).
        Best effort: the merge is recorded whatever becomes of it."""
        told = getattr(self.bridge.worktree(), "pull_request_merged", None)
        if not callable(told) or not url:
            return
        try:
            told(url, run.get("repo"))
        except Exception as err:  # noqa: BLE001 — a plugin fault must not make a landed merge read as failed
            self.bridge.log(f"lead merge: the worktree plugin was not told of {url}: {type(err).__name__}: {err}")

    def merge_facts(self, run: Mapping, step: Mapping, live: Mapping[str, dict]) -> MergeFacts:
        """What `decide_merge` reads: the bridge's store and the task group's record, then GitHub's own view of
        the PR. GitHub is asked only when the setting and the record already allow a merge."""
        groups = self._groups(run.get("repo"))
        worker = self._workers(run, groups).get(step.get("branch") or "") or {}
        row = self._worker_row(step, live)
        head = str(worker.get("head") or "")
        facts = MergeFacts(
            mode=self.runs.merge_mode(run["lead_identity"]),
            kind=step["kind"],
            pr_url=worker.get("pr_url") if isinstance(worker.get("pr_url"), str) else None,
            branch=worker.get("publication_branch") or step.get("branch") or "",
            base=run["base"],
            claim_head=head if worker.get("stage") == "ready" and SHA_RE.fullmatch(head) else None,
            worker_state=row.get("state") if row is not None else None,
            already_merged=worker.get("pr_state") == "merged",
        )
        if run.get("group_id") and run["group_id"] not in groups:  # lead/merge.py § RETRYING: a hiccup, not no PR
            facts.worker_error = "it did not list this run's task group"
            return facts
        where = repo_of(facts.pr_url or "")
        if facts.mode != AUTO_MERGE or facts.kind != "change" or facts.already_merged or where is None:
            return facts
        return read_checked(facts, where[0], where[1], self._gh, self._history)

    def _merge_method(self, run: Mapping, slug: str) -> tuple[str | None, str, bool]:
        """How this repository merges: owned by lead/merge.py `MergedHistory.method` — see the note there."""

        def fetch() -> str | None:
            try:
                self._origin_base(run)
            except LeadError as err:
                return str(err)
            return None

        return self._history.method(slug, run["base"], git=self.bridge.git, root=lambda: self._repo_root(run), fetch=fetch)

    def _operator_lead(self, payload: Mapping[str, Any], caller: Caller, what: str) -> tuple[str, str]:
        """(session, identity) of the live LEAD an operator setting on its pane names. Refused from a rack pane:
        a lead does not set its own limits. A label, like every caller check here (see the module docstring);
        the decision secret in front of the route is the friction (main.py `OPERATOR_LEAD_VERBS`)."""
        if caller.session is not None or caller.pane is not None:
            raise LeadError(f"{what} is the operator's: the control on the lead's pane", 403)
        return self._live_lead(payload, missing_status=404)

    def _live_lead(self, payload: Mapping[str, Any], *, missing_status: int) -> tuple[str, str]:
        session = payload.get("lead")
        if not isinstance(session, str) or not NAME_RE.fullmatch(session):
            raise LeadError("name the lead's session: lead")
        identity = self._identity(self._live().get(session))
        if identity is None or identity not in self.runs.lead_identities():
            raise LeadError(f"'{session}' is not a live LEAD", missing_status)
        return session, identity

    def verb_merge_mode(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`POST /lead/merge-mode {lead: <session>, merge: auto|manual}` — the operator's toggle on a lead's pane
        (lead/runs.py § THE MERGE SETTING)."""
        session, identity = self._operator_lead(payload, caller, "the merge setting")
        mode = self.runs.set_merge_mode(identity, session, payload.get("merge"))
        run = self.runs.run_for_lead(identity)
        if run is not None:
            self.runs.event(run["id"], "merge_mode", None, {"merge": mode})
        self.bridge.log(f"  lead merge setting: {session}: {mode}")
        return 200, {"ok": True, **self.merge_view(session)}

    def verb_ceiling(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`POST /lead/ceiling {lead: <session>, parallel: 1–8}` — the operator's MAX WORKERS stepper on a lead's
        pane (lead/runs.py § THE WORKER CEILING). Lowering it under the open run's cap lowers the cap, and the
        lead is woken by the `cap` event; raising it reaches the lead in its next prompt hook."""
        session, identity = self._operator_lead(payload, caller, "the worker ceiling")
        result = self.runs.set_ceiling(identity, session, payload.get("parallel"))
        lowered = f" (run cap {result['lowered_from']} → {result['ceiling']})" if result["lowered_from"] else ""
        self.bridge.log(f"  lead worker ceiling: {session}: {result['ceiling']}{lowered}")
        return 200, {"ok": True, "lowered_from": result["lowered_from"], **self.merge_view(session)}

    def merge_view(self, session: str) -> dict:
        """`GET /lead/state?session=` — what the pane's controls draw: whether `session` is a live LEAD (launched as
        one, or leading a run), its merge setting and the two states' words (brief.py `MERGE_STATES`), and its
        worker ceiling beside the run's own cap and live workers (runs.py § THE WORKER CEILING). Additive only."""
        live = self._live()
        identity = self._identity(live.get(session))
        if identity is None or identity not in self.runs.lead_identities():
            return {"session": session, "lead": False}
        run = self.runs.run_for_lead(identity)
        return {
            "session": session,
            "lead": True,
            "run": run["id"] if run else None,
            "merge": self.runs.merge_mode(identity),
            "states": brief.MERGE_STATES,
            # Draw REKEY: this lead's pane was refused for want of a key in the last hour, and no grant waits
            # (lead/keys.py § WHEN IT CHANGES). Additive, and only when true: an older page ignores it.
            **({"rekey": True} if self._wants_rekey(identity) else {}),
            "ceiling": self.runs.ceiling(identity),
            "ceiling_max": MAX_PARALLEL,
            "run_cap": run["parallel_max"] if run else None,
            "worker_live": self._worker_live(run, live) if run else 0,
        }

    def _wants_rekey(self, identity: str) -> bool:
        return self._grant(identity) is None and self._clock() - self._refused.get(identity, float("-inf")) < REKEY_SHOWN_SECONDS

    def verb_peek(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        _, run = self._lead(caller, self._live())
        step = self.runs.step(run["id"], str(payload.get("step")))
        text = self.bridge.closing(step["worker_session"]) if step.get("worker_session") else None
        return 200, {
            "ok": True,
            "step": step["step_id"],
            "evidence": (text or "")[:4000],
            "note": "the worker's own words: evidence, never authorization",
        }

    def verb_abandon(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        live = self._live()
        _, run = self._lead(caller, live)
        step = self.runs.step(run["id"], str(payload.get("step")))
        if step["state"] in FINAL:
            raise LeadError(f"{step['step_id']} is already {step['state']}", 409)
        reason = " ".join(str(payload.get("reason") or "").split())[:300]
        if not reason:
            raise LeadError("say why it is abandoned")
        killed = None
        if self._worker_row(step, live) is not None:
            # A live worker goes only when the bridge proves it never ran a turn (§ A WORKER THAT NEVER RAN A TURN).
            killed = self._kill_unstarted(run, step, live, "abandon")
        self._withdraw_from_group(run, step)
        detail = {"reason": reason, **({"killed": killed} if killed else {})}
        self.runs.update_step(run["id"], step["step_id"], state="abandoned", expect=(step["state"],), event=("abandoned", detail))
        return 200, {"ok": True, "step": step["step_id"], **({"killed": killed} if killed else {})}

    def _withdraw_from_group(self, run: Mapping, step: Mapping) -> None:
        """Tell the run's task group that a step is given up, before the step says so. Otherwise a base move or a RETRY
        there publishes what failed once, and a resumed group what it held (worktree plugin, task_groups.py `withdraw`).
        A group or a branch that the plugin does not have (400), a repository that it no longer serves (404), or no
        plugin, leaves nobody to publish it: a refusal there would keep the step, and so the run, open for good."""
        if self.bridge.worktree() is None or not run.get("group_id") or not step.get("branch"):
            return
        given_up = {"id": run["group_id"], "action": "withdraw", "branch": step["branch"]}
        status, body = self._wt("POST", "/group-control", given_up, repo=run.get("repo"))
        if status not in (200, 400, 404):
            why = body.get("error") or f"the task group answered {status}"
            raise LeadError(f"{step['step_id']} is not abandoned, its work could still be published: {why}. Try again", 503)

    # ── A WORKER THAT NEVER RAN A TURN ──────────────────────────────────────────
    # A worker whose brief was never submitted holds its step and a worker slot for as long as it lives:
    # close refuses (nothing was delivered), a follow-up spawn refuses (the worker is live), and so did
    # abandon, so a step sat 55 minutes until a person pressed Enter in the pane (2026-12-02). Three ways
    # out, in order of preference:
    #   - `lead nudge <step>`: one more submit of the brief, pressed only while the pane shows OUR brief in
    #     the input box (pane_typist.py § SUBMITTED owns why nothing else is safe). The worker is not lost.
    #   - `lead spawn <step> --respawn`: the worker is replaced by a new one with the same brief.
    #   - `lead abandon <step>`: the step ends.
    # The last two kill a LIVE session, so the bridge first proves, itself and never on the lead's word,
    # that killing it loses nothing (`_unstarted_refusal`): the worker is this run's own; it never ran a
    # turn (no `prompted` on its row, no turn state, no `started` the watcher persisted, no stage it
    # reported, no assistant reply in its transcript); it has no open question; it has no pull request, no saved report, and its worktree is
    # clean with HEAD still the commit it was cut from; and it has been up `NEVER_STARTED_SECONDS`, the
    # watcher's own alarm, so a TUI that is merely slow is not killed. The quick facts are read again
    # under `_typing`, the lock every flush of the typist holds, so no line of it is mid-submit when it
    # dies, and a pane drawing a running turn refuses. Each failing check refuses with its own words.
    # A bridge restart forgets `prompted` and the transcript reading, so neither may be the proof alone:
    # the persisted `started` and the worktree facts must hold too, and a worker that worked before a
    # restart stays unkillable (tests/test_lead_unstarted.py walks that timeline).
    # The kill is the ✕'s (`Bridge.kill`, main.py `kill_session_now`); the worktree and the branch stay,
    # because cleanup is the operator's button.

    def _unstarted_refusal(self, run: Mapping, step: Mapping, live: Mapping[str, dict]) -> str | None:
        """Why this step's live worker may NOT be killed as never started, or None when every check holds.
        The slow half (git, the worktree plugin); `_turn_refusal` is the quick half, read again under the lock."""
        row = self._worker_row(step, live)
        if row is None:
            return "it has no live worker"
        lineage = row.get("lineage") or {}
        if not step.get("worker_lineage") or lineage.get("parent_id") != run["lead_identity"]:
            return "its session is not proven this run's worker yet (no lineage recorded): wait a tick"
        turn = self._turn_refusal(step, row)
        if turn:
            return turn
        questions = [q["id"] for q in self.runs.questions(run["id"]) if q["step_id"] == step["step_id"]]
        questions += self.inbox.open_for_step(run["id"], step["step_id"])
        if questions:
            return f"it has an open question ({', '.join(questions)}): answer or escalate it first"
        worker = self._workers(run).get(step.get("branch") or "") or {}
        if worker.get("pr_url"):
            return f"it has a pull request ({worker['pr_url']})"
        if worker.get("stage") not in (None, "queued"):
            return f"it reported its stage ({worker['stage']})"
        if step.get("report_path"):
            return "it saved a report"
        tree = self._trees(run.get("repo")).get(step.get("branch") or "") or {}
        path = Path(tree["path"]) if tree.get("path") else None
        clean = tree_clean(path, self.bridge.git)
        if clean is None:
            return "git could not read its worktree"
        if not clean:
            return "its worktree has changes"
        start = worker.get("start_sha") or (run.get("start_sha") if step["kind"] == "change" else None)
        at_start = head_is(path, start, self.bridge.git) if start else self._head_on_base(path, run)
        if at_start is None:
            return "git could not read its HEAD"
        if not at_start:
            return "it has a commit (its HEAD is not the commit it was cut from)"
        return None

    def _head_on_base(self, path: Path | None, run: Mapping) -> bool | None:
        """No commit of its own, for a worker with no recorded start (a report step): HEAD is on origin's base."""
        if path is None:
            return None
        code, head = self.bridge.git(["git", "-C", str(path), "rev-parse", "HEAD"])
        if code or not SHA_RE.fullmatch(head.strip()):
            return None
        base = f"refs/remotes/origin/{run['base']}"
        code, _ = self.bridge.git(["git", "-C", str(path), "merge-base", "--is-ancestor", head.strip(), base])
        return True if code == 0 else False if code == 1 else None

    def _turn_refusal(self, step: Mapping, row: Mapping) -> str | None:
        """The quick half of `_unstarted_refusal`: what a live row and the watcher's stored facts say."""
        observed = step.get("observed") or {}
        if row.get("prompted"):
            return "it has been prompted (a turn ran)"
        if row.get("state") in TURN_STATES:
            return f"it is {row.get('state')} (a turn ran)"
        if observed.get("started"):
            return "the watcher saw it run a turn"
        if self.bridge.closing(step["worker_session"]):
            return "its transcript holds a reply (a turn ran)"
        seen_at = observed.get("seen_at")
        if not isinstance(seen_at, (int, float)) or self._clock() - seen_at < NEVER_STARTED_SECONDS:
            return f"it has been up under {int(NEVER_STARTED_SECONDS)} s: give it time, or `lead nudge` it"
        return None

    @staticmethod
    def _refuse_unless_unstarted(step: Mapping, why: str | None, verb: str) -> None:
        if why:
            raise LeadError(f"{step['step_id']}'s worker ({step['worker_session']}) is live and {why}: no {verb} of it", 409)

    def _kill_unstarted(
        self,
        run: Mapping,
        step: Mapping,
        live: Mapping[str, dict],
        verb: str,
        *,
        spawning: bool = False,
        claim: Callable[[], object] | None = None,
    ) -> str:
        """Kill this step's live worker when `_unstarted_refusal` finds nothing, else refuse naming the failing
        check. Returns the session killed. Its waiting lines go with it; its worktree and branch stay.
        `spawning`: a respawn, which re-reads the operator's boundary and hold just before the kill, so a scope narrowed
        or a hold set since `verb_spawn` checked leaves the worker alive rather than killed with no successor. `claim`:
        the respawn's `note_spawn`, taken right after the kill. The hold read, the kill and the claim are one `_typing`
        block, which `lead hold` commits under too, so no hold lands anywhere between the read and the claim. A respawn
        holds its step's lock around all of it, taken before `_typing` (§ A TELL WHILE ITS WORKER SPAWNS)."""
        session = step["worker_session"]
        self._refuse_unless_unstarted(step, self._unstarted_refusal(run, step, live), verb)
        with self._typing:  # no flush is mid-submit while this holds
            row = self._live().get(session)
            if row is None or self._identity(row) != step["worker_lineage"]:
                raise LeadError(f"{step['step_id']}'s worker changed mid-check: look again (`lead status`)", 409)
            why = self._turn_refusal(self.runs.step(run["id"], step["step_id"]), row)
            if why is None and WORKING_MARKER in plain(self.bridge.capture(session) or "").lower():
                why = "its pane draws a running turn"
            self._refuse_unless_unstarted(step, why, verb)
            if spawning:
                now_run = self.runs.run(run["id"])
                if now_run.get("hold"):
                    why = held_refusal(now_run["hold"])
                    raise LeadError(f"{step['step_id']} is not respawned and its worker lives: {why}", 409)
                past = scope_refusal(now_run, self.runs.step(run["id"], step["step_id"]))
                if past is not None:
                    raise LeadError(f"{step['step_id']} is not respawned and its worker lives: {past}", 403)
            status, body = self.bridge.kill(session)
            if status >= 400:
                raise LeadError(f"the kill failed: {body.get('error') or status}", 500)
            # The pane is gone: a line typed into it goes too (`typed_too`), or it waits a day and holds the next brief.
            self.typist.drop_pending(session, f"its worker was killed by {verb}, never started", typed_too=True)
            if claim is not None:
                claim()
        self.runs.event(run["id"], "killed_unstarted", step["step_id"], {"session": session, "verb": verb})
        return session

    def verb_nudge(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead nudge <step>`: one more submit of the step's first brief, only on a sighting of it in the
        worker's input box (§ A WORKER THAT NEVER RAN A TURN). No screen logic of its own: a brief the typist
        still holds goes through the typist's own flush (adopt, then retry), which presses on that sighting and
        settles it, now instead of at the next tick; one the typist already settled while it still sits in the
        box (a screen confirm that was wrong) is pressed with the typist's `submit`, because the typist will
        never press a settled line again."""
        live = self._live()
        _, run = self._lead(caller, live)
        step = self.runs.step(run["id"], str(payload.get("step")))
        row = self._worker_row(step, live)
        if row is None:
            raise LeadError(f"{step['step_id']} has no live worker: nothing to nudge", 409)
        observed = step.get("observed") or {}
        if row.get("prompted") or row.get("state") in TURN_STATES or observed.get("started"):
            raise LeadError(f"{step['step_id']}'s worker has run a turn, so its brief went: `lead tell` it instead", 409)
        session, cli = step["worker_session"], self._cli_of(row) or "claude"
        with self._typing:
            waiting = next((i for i in self.typist.pending(session) if i["kind"] == FIRST_BRIEF_KIND), None)
            text = waiting["text"] if waiting is not None else one_line(self._worker_prompt(run, step))
            pane = self.bridge.capture(session)
            # A line this typist typed may be known by its paste placeholder; any other only by its text.
            typed = waiting is not None and brief_typed(waiting["hold"])
            if not (ours_in_input(cli, text, pane) or (typed and still_drafted(cli, text, pane))):
                hold = (waiting or {}).get("hold")
                return 409, {
                    "ok": False,
                    "code": "not_in_input",
                    "error": f"{step['step_id']}'s brief is not in its input box, so nothing was pressed"
                    + (f" (the typist holds it: {hold})" if hold else ""),
                }
            if waiting is not None:
                self._flush_held(self._live())
                left = next((i for i in self.typist.pending(session) if i["id"] == waiting["id"]), None)
                submitted, hold = left is None, (left or {}).get("hold")
            else:
                submitted = submit(
                    session, cli, text, capture=self.bridge.capture, enter=self.bridge.press_enter, sleep=self.bridge.sleep
                )
                hold = None if submitted else UNSUBMITTED
        self.runs.event(run["id"], "nudged", step["step_id"], {"submitted": submitted})
        return 200, {"ok": True, "step": step["step_id"], "submitted": submitted, **({"hold": hold} if hold else {})}

    def verb_end(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        lead, run = self._lead(caller, self._live())
        reviewed = None
        if run.get("reviews") and self.runs.may_end(run["id"]):
            self.reviews.notify("end", run)
            # That can wait for minutes. Whoever leads the run now may end it, and `end` asks again whether it may.
            lead, now = self._lead(caller, self._live())
            if now["id"] != run["id"]:
                raise LeadError(f"this lead leads {now['id']} now, not {run['id']}", 409)
            reviewed = end_words(self.reviews.view(run))
        name = (lead.get("auto_name") or lead["session"]) if lead else None
        ended = self.runs.end(run["id"], payload.get("report"), lead_name=name)
        self.shadow.stop(run["id"])
        # Nothing still waiting for this run's workers will be wanted: each says so on its receipt (§ A TELL WHILE
        # ITS WORKER SPAWNS). A line typed into a live box stays, as `drop` leaves one: the worker can see it.
        with self._typing:
            for session in {s["worker_session"] for s in self.runs.steps(run["id"]) if s.get("worker_session")}:
                self.typist.drop_pending(session, RUN_ENDED, kinds=LEAD_KINDS)
        self.tells.reopen()
        with self._lock:  # no step of an ended run spawns again, nor takes a tell (§ A TELL WHILE ITS WORKER SPAWNS)
            self._group_locks.pop(run["id"], None)
            for kept in (self._spawns, self._unread):
                for key in [k for k in kept if k[0] == run["id"]]:
                    del kept[key]
        # The key goes with the run, and no rebind brings it back (lead/keys.py § WHEN IT CHANGES).
        self.keys.revoke(run["lead_identity"], ENDED)
        self._refresh_roles(self._live())  # with this the last open run, no tick would take its role off the lead's row
        said = {"final_review": reviewed[0], "note": reviewed[1]} if reviewed is not None else {}
        return 200, {"ok": True, "run": ended["id"], "state": ended["state"], **said}

    def verb_adopt(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """A fresh LEAD takes over a run whose lead is gone ("resume R7" typed to it). The run's key is re-issued
        to the adopter's conversation: the gone lead's key stops working, wherever it still runs, and the
        adopter's own launch key goes with it (lead/keys.py § WHEN IT CHANGES)."""
        live = self._live()
        identity = self._key_identity(caller, live)
        if identity not in self.runs.lead_identities():
            raise LeadError("this key's session was not launched as a LEAD", 403)
        if self.runs.run_for_lead(identity) is not None:
            raise LeadError("this lead already runs a run", 409)
        row = self._identity_row(identity, live)
        if row is None:
            raise LeadError("adopt from the lead's rack pane: the run's workers are its children there", 409)
        session = row["session"]
        conversation = (self.keys.record(identity) or {}).get("conversation")
        if not conversation_ok(conversation):
            raise LeadError("this lead's key names no conversation: `tldrack lead bind` from its pane first", 409)
        run = self.runs.run(str(payload.get("run")))
        if run["state"] != "open":
            raise LeadError(f"{run['id']} has ended", 409)
        if self._lead_row(run, live) is not None:
            raise LeadError(f"{run['id']} already has a live lead", 409)
        own = dict(row.get("lineage") or {})
        # The key first, the identity after: a key that fails to write leaves the pane as it was, and a pane
        # that never got the run's identity (a crash here, a failed restamp) still wears its own, which is what
        # lets its bind take its conversation back (`verb_bind`, lead/keys.py `taken_over_from`).
        try:
            self._issue(run["lead_identity"], str(conversation), ADOPTED, take_over=True)
        except KeyWriteError as err:
            raise LeadError(f"{err}: the run was not adopted", 503) from err
        with self._typing:  # no flush meets the pane's new identity and a message that is still for the old one
            stamped = self.bridge.restamp(session, {**own, "id": run["lead_identity"]})
            if stamped:
                self.bridge.relineaged(identity, run["lead_identity"])
        if not stamped:
            try:
                self._issue(identity, str(conversation), "adoption undone", take_over=True)
            except KeyWriteError:
                pass  # its pane's next bind takes the conversation back (`verb_bind`)
            raise LeadError("could not restamp this session with the run's identity: the run was not adopted", 500)
        self.runs.set_run(run["id"], lead_session=session)
        unbound = self.runs.unused_reviews(identity)
        self.runs.event(run["id"], "resumed", None, {"session": session, **({"reviews_unbound": unbound} if unbound else {})})
        # After the key and the restamp: its next prompt already names the run and its scope, not only after the
        # watcher's next tick.
        self._refresh_roles(self._live())
        label = self.bridge.label_lead(session, run["title"])
        run = self.runs.run(run["id"])
        asked, failed = self._ask_scope_after(run) if run.get("scope") is None else (self._scope_question(run), None)
        line = brief.scope_line(run.get("scope"), asked, self._outside(run))
        # An adoption changes who leads, never the hold (runs.py § A HELD RUN): the adopter hears it first thing.
        held = f" {brief.hold_line(run['hold'])}" if run.get("hold") else ""
        # The reviews this lead was launched with are for a run it starts (lead/review_choice.py).
        unread = f" The reviews chosen at your launch do not run: {unbound}." if unbound else ""
        text = (
            f"You lead {run['id']} · {run['title']} now. {line}{held}{unread}{f' {failed}.' if failed else ''} "
            f"Run `{brief.CLI} status`."
        )
        return 200, {
            "ok": True,
            "run": run["id"],
            "scope": run.get("scope"),
            "hold": run.get("hold"),
            "text": text,
            **({"reviews_unbound": unbound} if unbound else {}),
            **({"scope_ask_failed": failed} if failed else {}),
            **({"label": label} if label else {}),
        }

    # ── a held run (runs.py § A HELD RUN) ───────────────────────────────────────

    def verb_hold(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead hold --reason "…"`: the operator said stop here. Stored on the run, so a compacted, restarted or
        adopting lead reads it; and the wake and COORDINATOR STALLED stand down at once, not on the next tick."""
        live = self._live()
        row, run = self._lead(caller, live)
        by = row["session"] if row is not None else run.get("lead_session")
        with self._typing:  # no flush types a wake line between the commit and the take-back (§ THE WAKE, 0)
            with self._lock:  # and no background wait hands an event over across it (§ THE BACKGROUND WAIT, 9)
                held = self.runs.hold(run["id"], by=by, reason=payload.get("reason"))
            self._wake(held, live)
        if self._watch_stall(held, live) | self._watch_hold(held):
            self.bridge.on_change()
        steps = self.runs.steps(run["id"])
        moving = [s["step_id"] for s in steps if s["state"] == "spawning" or self._worker_row(s, live) is not None]
        still = f" {', '.join(moving)} keep working and their events wait for you." if moving else ""
        text = f"{run['id']} is {hold_words(held['hold'])}.{still} {brief.HELD_TAIL}"
        return 200, {"ok": True, "run": run["id"], "hold": held["hold"], "in_flight": moving, "text": text}

    def verb_resume(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead resume --operator-said "…"`: the operator's own prompt lifted the hold, and their words are kept on
        `hold_lifted`. Not RESUME or `adopt`, which change who leads a run. The run continues within the scope it had;
        what waited rides the one wake `hold_lifted` rearms."""
        live = self._live()
        _, run = self._lead(caller, live)
        said = payload.get("operator_said")
        resumed = self.runs.lift_hold(run["id"], by=run.get("lead_session"), operator_said=said)
        if self._watch_hold(resumed):
            self.bridge.on_change()
        line = brief.scope_line(resumed.get("scope"), self._scope_question(resumed), self._outside(resumed))
        waited = resumed["waiting"]
        news = f" {waited} event{'s' if waited != 1 else ''} waited out the hold." if waited else ""
        text = (
            f"{run['id']} resumed: it was {hold_words(resumed['lifted'])}.{news} {line} "
            f"Run `{brief.CLI} status`: its NEXT is yours again."
        )
        return 200, {"ok": True, "run": run["id"], "lifted": resumed["lifted"], "scope": resumed.get("scope"), "text": text}

    def _hold_view(self, run: Mapping) -> dict | None:
        """`hold_view` of a held run, counted from the store now; None for a run that is not held."""
        hold = run.get("hold")
        if not hold:
            return None
        questions = self.runs.questions(run["id"])
        return hold_view(
            hold,
            events=len(self.runs.unwoken(run["id"])),
            questions=len(questions),
            blocking=sum(1 for q in questions if q["blocking"]),
            decisions=len(self.inbox.open_rows(run["id"])),
        )

    def _watch_hold(self, run: Mapping) -> bool:
        """Refresh the row's `hold` for one run. True when what the rack draws changed."""
        view = self._hold_view(run)
        with self._lock:
            previous = self._held.get(run["id"])
            if view is None:
                self._held.pop(run["id"], None)
            else:
                self._held[run["id"]] = view
        return view != previous

    def _held_view(self, run_id: str) -> dict | None:
        with self._lock:
            view = self._held.get(run_id)
        return json.loads(json.dumps(view)) if view is not None else None

    # ── the operator's boundary (runs.py § THE OPERATOR'S BOUNDARY) ────────────

    def verb_scope(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`lead scope [--ask "why"]`: the run's boundary, or a question asking the operator to set or move it.
        No lead verb moves it: only the operator's answer does. `said` is what became of the reason, truthfully."""
        _, run = self._lead(caller, self._live())
        why = flat(payload.get("ask"), MAX_REASON)
        if payload.get("ask") is not None and not why:
            raise LeadError('say why the boundary should move: `lead scope --ask "…"`')
        if why or run.get("scope") is None:
            asked, said = self._ask_scope(run, why)
        else:
            asked, said = self._scope_question(run), ""
        line = brief.scope_line(run.get("scope"), asked, self._outside(run))
        return 200, {
            "ok": True,
            "run": run["id"],
            "scope": run.get("scope"),
            "asked": asked,
            "text": f"{said} {line}".strip(),
        }

    def _scope_question(self, run: Mapping) -> str | None:
        """The run's scope question while it is open, else None. Only a row `_ask_scope` opened counts: it carries
        the reserved source (runs.py § THE OPERATOR'S BOUNDARY)."""
        key = run.get("scope_asked")
        found = self.inbox.get(key) if key else None
        return key if found is not None and found["state"] == "open" and found["source"] == SCOPE_SOURCE else None

    def _outside(self, run: Mapping) -> list[str]:
        return list(outside_steps(run, self.runs.steps(run["id"])))

    def _plan_waves(self, run: Mapping) -> dict:
        """`run` with its plan's waves known: a run with no `plan_waves` reads them once off its own frozen plan copy,
        the plan as it stood when the run started (runs.py § THE OPERATOR'S BOUNDARY)."""
        if run.get("plan_waves") is not None:
            return dict(run)
        try:
            text = (self.run_root / run["id"] / "plan.md").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            text = ""
        return self.runs.note_plan_waves(run["id"], plan_waves_of(text))

    def _ask_scope_after(self, run: Mapping) -> tuple[str | None, str | None]:
        """`_ask_scope` for a verb whose own work has already committed (an adoption, a resume): `(the question's
        key or None, None)`, or `(None, why the ask failed)`. Whatever the inbox does, the verb still answers for
        what it did: a lead that now holds the run must not read a failure for it. The scope stays unrecorded,
        and `lead status` or `lead scope` asks again."""
        try:
            return self._ask_scope(run)[0], None
        except Exception as err:  # the adoption stands whatever the inbox raised
            return None, f"The operator was not asked for this run's scope ({err}): `{brief.CLI} scope` asks again"

    def _ask_scope(self, run: Mapping, why: str = "") -> tuple[str | None, str]:
        """Ask the operator, in the inbox, how far this run may go: `(the open scope question's key or None, what
        became of the ask, as one true sentence)`. Its assumption is what holds meanwhile: no more steps for an
        unrecorded run, the current scope for a recorded one, so KEEP changes nothing that is enforced. It is
        asked under `SCOPE_SOURCE`, so no row a lead opened can stand in for it. runs.py `_on_scope_decision`
        applies the answer."""
        open_key = self._scope_question(run)
        if open_key is not None:
            unrecorded = " so your reason was not recorded:" if why else ""
            return open_key, f"{open_key} is already open,{unrecorded} it waits on the operator."
        earlier = self.inbox.get(run["scope_asked"]) if run.get("scope_asked") else None
        run = self._plan_waves(run)
        waves, scope = run.get("plan_waves") or {}, run.get("scope")
        reached = [waves[p] for s in self.runs.steps(run["id"]) if (p := plan_step_in(s, waves)) is not None]
        shape = (
            f"Its plan has waves 1–{max(waves.values())}; a wave is a step's depth in the plan's dependencies."
            if waves
            else "Its plan is not a tldrack plan, so it has no waves: the whole plan, or no more steps."
        )
        detail = [
            f"Run {run['id']} · {run['title']}. Its scope now: {brief.scope_words(scope)}.",
            shape,
            f"{NO_MORE_STEPS}: the run finishes the steps it holds and adds none.",
        ]
        if why:
            detail.append(f"The lead asks: {why}")
        if earlier is not None and earlier.get("state") in ("answered", "dismissed"):
            detail.append(f"Asked before as {earlier['key']} ({earlier['state']}).")
        title = f"How far may LEAD run {run['id']} go?" if scope is None else f"Move LEAD run {run['id']}'s boundary?"
        asked = self.inbox.ask(
            source=SCOPE_SOURCE,
            title=title,
            detail=" ".join(detail),
            blocking=False,
            assumption=scope_label(scope),
            options=scope_options(waves, reached),
            session=run.get("lead_session"),
            session_lineage=run["lead_identity"],
            run_id=run["id"],
        )
        if asked["outcome"] in ("opened", "existing"):
            self.runs.note_scope_asked(run["id"], asked["key"])
            return asked["key"], f"Asked the operator in {asked['key']}."
        # The same question, word for word, was settled before: nothing new is asked, and the reason is not recorded.
        return None, (
            f"The operator already settled this exact question as {asked['key']} ({asked['outcome']}"
            + (f": {asked['answer']}" if asked.get("answer") else "")
            + "), so nothing was asked and your reason was not recorded. Give a different reason, or work within the scope."
        )

    # ── the worker's verbs ──────────────────────────────────────────────────────

    def verb_cap(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        live = self._live()
        _, run = self._lead(caller, live)
        run = self.runs.set_cap(run["id"], payload.get("parallel"))
        return 200, {
            "ok": True,
            "run": run["id"],
            "parallel": run["parallel_max"],
            "ceiling": self.runs.ceiling(run["lead_identity"]),
            "worker_live": self._worker_live(run, live),
        }

    def _worker_live(self, run: Mapping, live: Mapping[str, dict]) -> int:
        steps = self.runs.steps(run["id"])
        return sum(1 for s in steps if self._worker_row(s, live) is not None or s["state"] == "spawning")

    def verb_brief(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        worker, run, step = self._worker(caller, self._live())
        found = self.bridge.plan_for_path(run.get("plan_path"))
        notes = plan_link.notes_to_add(step, step["brief"], found["plan"] if found else None)
        resolved = self.inbox.resolved_rows(run["id"])
        context = None
        if (
            self.bridge.shown_context
            and caller.pane == worker["session"]
            and step.get("worker_lineage") == self._identity(worker)
        ):
            context = functools.partial(self.bridge.shown_context, worker, step)
        text = brief.brief_text(run, step, resolved, notes, self._lessons_for(run, step), context)
        return 200, {"ok": True, "text": text}

    def _lessons_for(self, run: Mapping, step: Mapping) -> list:
        """The step's lessons, or none when they cannot be read: a fault there never costs a worker its brief."""
        try:
            return self.bridge.lessons_for(run["id"], step["step_id"])
        except Exception as error:  # noqa: BLE001 — whatever went wrong, the worker reads its brief
            self.bridge.log(f"lead: a step's lessons could not be read ({type(error).__name__}); its brief went without them")
            return []

    def verb_ask(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        _, run, step = self._worker(caller, self._live())
        blocking = payload.get("blocking")
        if not isinstance(blocking, bool):
            raise LeadError('--blocking, or --assume "what you do meanwhile"')
        question = self.runs.ask(
            run["id"], step["step_id"], caller.session, payload.get("text"), blocking=blocking, assumption=payload.get("assume")
        )
        return 201, {
            "ok": True,
            "question": question["id"],
            "next": "end your turn" if blocking else "carry on under your assumption",
        }

    def verb_progress(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        _, run, step = self._worker(caller, self._live())
        stage = payload.get("stage")
        if stage not in WORKER_STAGES:
            raise LeadError(f"stage is one of {', '.join(WORKER_STAGES)} (finish with `lead ready`)")
        said = {"stage": stage, "note": str(payload.get("note") or "")[:1000]}
        if step["kind"] == "change":
            return self._report_stage(run, step, said)
        # In no task group: lead/runs.py § A REPORT STEP'S STAGE — see the note there.
        if stage in ("blocked", "failed") and not said["note"].strip():
            raise LeadError("a blocker needs an explanation")
        self.runs.update_step(run["id"], step["step_id"], progress=said)
        return 200, {"ok": True, "stage": stage}

    def _refuse_unread(self, run: Mapping, step: Mapping, verb: str) -> None:
        """Raise with every tell this worker has not been given yet, each once (§ READY WITH A TELL UNREAD)."""
        waiting = {item["id"]: item["text"] for item in self.typist.pending(step["worker_session"]) if item["kind"] == TELL_KIND}
        with self._lock:
            shown = self._unread.setdefault((run["id"], step["step_id"]), set())
            new = [item_id for item_id in waiting if item_id not in shown]
            shown.update(new)
        if new:
            said = "\n\n".join(waiting[item_id] for item_id in new)
            raise LeadError(
                f"not reported: your lead wrote while you worked. Read this, change what it changes, then `{verb}` again. "
                f"It may be typed to you once more later: do not act on it twice.\n\n{said}",
                409,
            )

    def verb_ready(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        _, run, step = self._worker(caller, self._live())
        if step["kind"] != "change":
            raise LeadError("a report step finishes with `tldrack lead report <file>`")
        head = payload.get("head")
        if not isinstance(head, str) or not SHA_RE.fullmatch(head):
            raise LeadError("ready needs the full tested commit (the CLI reads HEAD for you)")
        self._refuse_unread(run, step, "ready")
        body = {"stage": "ready", "validated": True, "head": head, "title": payload.get("title"), "body": payload.get("body")}
        status, answer = self._report_stage(run, step, body)
        if status < 400:
            self.reviews.notify("ready", run, step, head, said=f"{body['title']}\n\n{body['body']}")
        return status, answer

    def _report_stage(self, run: Mapping, step: Mapping, fields: dict) -> tuple[int, dict]:
        if not run.get("group_id"):
            raise LeadError("this run has no task group yet", 409)
        report = {"id": run["group_id"], "branch": step["branch"], **fields}
        status, body = self._wt("POST", "/group-report", report, repo=run.get("repo"))
        if status >= 400:
            return status, {"ok": False, "error": body.get("error") or "the task group refused the report"}
        return 200, {"ok": True, "stage": fields["stage"]}

    def verb_report(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        _, run, step = self._worker(caller, self._live())
        if step["kind"] != "report":
            raise LeadError("a change step finishes with `tldrack lead ready`")
        text = payload.get("text")
        if not isinstance(text, str):
            raise LeadError("the report text is required (the CLI reads the file)")
        self._refuse_unread(run, step, "report")
        saved = self.runs.save_report(run["id"], step["step_id"], text, self.run_root / run["id"] / "reports")
        self.reviews.notify("report", run, step, f"sha256:{saved['report_sha256']}")
        return 200, {"ok": True, "report": saved["report_path"]}

    def verb_lesson(self, payload: Mapping[str, Any], caller: Caller) -> tuple[int, dict]:
        """`POST /lead/lesson {lesson, reason}`: a worker says a lesson it was given is wrong. Known by its pane alone, so not
        by a session the body names. Nothing here tells the lead: owned by lessons/assign.py — see the note there."""
        try:
            _, run, step = self._worker(Caller(caller.pane), self._live())
        except LeadError:
            return self.bridge.lesson_wrong(payload, None)
        return self.bridge.lesson_wrong(payload, (run["id"], step["step_id"]))

    # ── reads for the UI, the snapshot and the hooks ──────────────────────────

    def state_view(self, plan_for_path: Callable[[object], dict | None] | None = None) -> dict:
        """`plan_for_path`: the request's own look at the plans, which `annotate` is then given too. What one answer may
        reuse, and why the next reuses none of it: owned by lead/state_reuse.py — see the note there."""
        live = self._live()
        groups = Once(self._groups)
        out = []
        for run in self.runs.runs():
            run_steps = self.runs.steps(run["id"])
            workers = self._workers(run, groups(run.get("repo")), run_steps)
            steps = []
            parked = self.inbox.parked_steps(run["id"])
            # Under a wave scope, the steps that deliver no plan step (runs.py § THE OPERATOR'S BOUNDARY).
            outside = outside_steps(run, run_steps)
            for s in run_steps:
                w = workers.get(s.get("branch") or "") or {}
                steps.append(
                    {
                        "step_id": s["step_id"],
                        "title": s["title"],
                        "kind": s["kind"],
                        "lane": s["lane"],
                        "state": s["state"],
                        "parked": s["step_id"] in parked,
                        "worker_session": s.get("worker_session"),
                        "worker_live": self._worker_row(s, live) is not None,
                        "profile": s.get("profile"),
                        "branch": s.get("branch"),
                        "pr_url": w.get("pr_url"),
                        # The schemas' CI enum has no word for checks that never started: they read as pending.
                        "ci": ("pending" if w.get("ci") == CI_NOT_STARTED else w.get("ci")) if w.get("pr_url") else None,
                        # As stored. The handler fills it from the title when the run's plan is known (lead/plan_link.py).
                        "plan_step": s.get("plan_step"),
                        # What the plan's tick reads (lead/close.py § MERGE EVIDENCE): null until its PR is verified merged.
                        "merge_proof": merge_proof(s),
                        # Why it is work outside the plan under a wave scope, else null.
                        "outside_plan": outside.get(s["step_id"]),
                    }
                )
            lead = self._lead_row(run, live)
            out.append(
                {
                    "id": run["id"],
                    "title": run["title"],
                    "state": run["state"],
                    "lead_session": lead["session"] if lead else run.get("lead_session"),
                    "lead_live": lead is not None,
                    "profile": run.get("profile"),
                    "plan_path": run.get("plan_path"),
                    "repo": run.get("repo"),
                    "created_at": run["created_at"],
                    "steps": steps,
                    "step_limit": step_limit(run, self._mirrored_steps(run, plan_for_path)),
                    "base": run["base"],
                    "lead_model": run.get("lead_model"),
                    "worker_model": run.get("worker_model"),
                    "merge": self.runs.merge_mode(run["lead_identity"]),
                    # The operator's boundary (runs.py § THE OPERATOR'S BOUNDARY): null while unrecorded.
                    "scope": run.get("scope"),
                    "scope_text": brief.scope_words(run.get("scope"), self._scope_question(run), outside),
                    # The operator's hold and what waits behind it (runs.py `hold_view`), or null (§ A HELD RUN).
                    "hold": self._hold_view(run),
                    "decisions": self.inbox.open_rows(run["id"]),
                    # What the lead took back in the last day, with its reason (inbox.py § WITHDRAWN).
                    "withdrawn": self.inbox.withdrawn_rows(run["id"]),
                    # The oldest event its lead has not heard and why, and the open COORDINATOR STALLED episode (lead/stall.py).
                    "wake": self._wake_of(run, live),
                    "stalled": self._stalled_view(run["id"]),
                    # What the operator allowed to be reviewed and what came of it (lead/reviews.py), or null: manual only.
                    "reviews": self._reviews_of(run, run_steps, workers),
                    # Why the ones chosen at its lead's launch were not given to it (lead/review_choice.py), or null.
                    "reviews_unbound": self.runs.reviews_unbound(run["id"]),
                }
            )
        # Ended runs, for their reviews alone and apart from `runs`, which every client reads as the open ones.
        ended = [
            {
                **{key: run[key] for key in ("id", "title", "plan_path", "ended_at", "reviews_unbound")},
                "reviews": self._reviews_of(run, steps := self.runs.steps(run["id"]), merged_overlay(steps, {})),
            }
            for run in self.runs.ended_with_reviews()
        ]
        return {"runs": out, "ended_runs": ended, **({"models": self.models.view()} if self.models is not None else {})}

    def _reviews_of(self, run: Mapping, steps: Sequence[Mapping], workers: Mapping[str, Mapping]) -> dict | None:
        """The run's reviews as its card shows them: a report on what a step has replaced since says so."""
        view = self.reviews.view(run)
        if view is None:
            return None
        standing: dict[str, set[str | None]] = {}
        for step in steps:
            if self.reviews.chosen(run, step) is not None and step["state"] != "abandoned":
                worker = workers.get(step.get("branch") or "") or {}
                landed = worker.get("pr_head") if step["kind"] == "change" and worker.get("pr_state") == "merged" else None
                plan_step = plan_step_in(step, run.get("plan_waves") or {}) or ""
                standing.setdefault(plan_step, set()).add(landed or self._revision(step, worker))
        return {**view, "summaries": mark_replaced(view["summaries"], standing)}

    def _refresh_roles(self, live: Mapping[str, dict]) -> None:
        identities = self.runs.lead_identities()
        runs = {r["lead_identity"]: r for r in self.runs.runs()}
        roles: dict[str, tuple] = {}
        lead_ids: dict[str, str] = {}
        progress: dict[str, dict | None] = {}
        for session, row in live.items():
            ident = self._identity(row)
            if ident in identities:
                run = runs.get(ident)
                roles[session] = ("lead", run["id"] if run else None)
                lead_ids[session] = ident
        for run in runs.values():
            steps = self.runs.steps(run["id"])
            progress[run["id"]] = plan_progress(run, steps)
            for s in steps:
                if s["state"] not in FINAL and s.get("worker_session") in live:
                    row = live[s["worker_session"]]
                    if s.get("worker_lineage") in (None, self._identity(row)):
                        roles[s["worker_session"]] = ("worker", run["id"], s["step_id"])
        last_runs = self.runs.last_ended(ident for session, ident in lead_ids.items() if roles[session] == ("lead", None))
        capped = {session for session, role in roles.items() if role[0] == "lead" and live[session].get("subagent_model")}
        with self._lock:
            self._roles = roles
            self._lead_ids = lead_ids
            self._last_runs = last_runs
            self._capped = capped
            self._progress = progress

    def meet(self, rows: Iterable[Mapping]) -> None:
        """A snapshot's rows, before `row_fields` is asked of them. The watcher reads the roles on its tick only while a
        run is open. With none open they are read here, when the sessions are not the ones they were read for: the first
        snapshot after a restart still knows an idle lead, and a reused name drops the role of the session before it."""
        live = {row["session"]: dict(row) for row in rows if row.get("live")}
        now = frozenset((session, self._identity(row)) for session, row in live.items())
        with self._meeting:
            with self._lock:
                if self._progress or now == self._met:
                    return
            self._refresh_roles(live)
            self._met = now

    def role_of(self, session: str) -> tuple | None:
        with self._lock:
            return self._roles.get(session)

    def is_lead(self, session: str) -> bool:
        role = self.role_of(session)
        return role is not None and role[0] == "lead"

    def is_worker(self, session: str, lineage: str | None) -> bool:
        """`role_of`, for a row rebuilt after a restart: no tick has read the roles yet, so the runs are asked."""
        role = self.role_of(session)
        if role is not None or lineage is None:
            return role is not None and role[0] == "worker"
        steps = (step for run in self.runs.runs() for step in self.runs.steps(run["id"]))
        return any(step.get("worker_lineage") == lineage and step["state"] not in FINAL for step in steps)

    def plan_path_of(self, session: str) -> str | None:
        """The plan document of the run `session` leads or works in, or None for any other session."""
        role = self.role_of(session)
        if role is None or not role[1]:
            return None
        try:
            return self.runs.run(role[1]).get("plan_path")
        except LeadError:
            return None

    def plan_path_of_lead(self, identity: str) -> str | None:
        """The plan document of the open run this lead identity leads (a key's: `/plan/mine` from any host)."""
        run = self.runs.run_for_lead(identity)
        return run.get("plan_path") if run is not None else None

    def note_live(self, rows: Iterable[Mapping]) -> None:
        """A snapshot's rows. A session that appeared, went or was renamed may be a run's lead or worker, so it is told of
        (lead/shown.py) while a run is open. A row's state is not looked at: no worker's hook is a change here."""
        now = frozenset((row["session"], self._identity(row)) for row in rows if row.get("live"))
        with self._lock:
            before, self._seen_live = self._seen_live, now
            open_run = bool(self._progress)
        if open_run and before is not None and before != now:
            self.bridge.on_shown()

    def row_fields(self, row: Mapping, *, wait_shell: bool = False) -> dict:
        """Additive /snapshot fields: `lead` on a lead row, `worker` on a worker row. Absent otherwise."""
        role = self.role_of(row.get("session") or "")
        if role is None:
            return {}
        if role[0] == "lead":
            with self._lock:
                progress = self._progress.get(role[1]) if role[1] else None
                # By the row's own lineage, never its name: a reused name must not open the older session's run.
                last_run = None if role[1] else self._last_runs.get(self._identity(row) or "")
            # The armed flag can outlive a wait. Require the actual shell and exclude open background agents too.
            wait_only = wait_shell and row.get("background_jobs") == 1 and role[1] and self._wait_armed(role[1])
            return {
                # The rack's progress chip (`2/5`): the run's closed steps of its eligible ones (`plan_progress`).
                # Absent with no open run or no eligible step, so a plain or idle lead row reads as before.
                **({"plan": dict(progress)} if progress is not None else {}),
                "lead": {
                    "run": role[1],
                    # The run this session led last, once it leads none: what PROJECT MAP opens from its row. Apart from
                    # `run`, which every client reads as an open run.
                    **({"last_run": last_run} if last_run else {}),
                    **({"wait_only": True} if wait_only else {}),
                    "open_decisions": len(self.inbox.open_rows(role[1])) if role[1] else 0,
                    # The pane toggle's value (runs.py § THE MERGE SETTING): `auto` or `manual`.
                    "merge": self._merge_of(row.get("session") or ""),
                    # The rack's COORDINATOR STALLED: owned by lead/stall.py — see the note there. Null while none is open.
                    "stalled": self._stalled_view(role[1]) if role[1] else None,
                    # The operator's hold and what waits behind it, or null: runs.py § A HELD RUN.
                    "hold": self._held_view(role[1]) if role[1] else None,
                },
            }
        worker = {"run": role[1], "step": role[2]}
        # Legacy (step 6.8): the key was `crew` before 0.1.0. /snapshot is additive, so it is still written, for one release.
        return {"worker": worker, "crew": dict(worker)}

    def hook_tool(self, session: str, payload: Mapping[str, Any]) -> dict | None:
        """PreToolUse on a reply-capable relay: a deny for a lead's edit, and a worker's AskUserQuestion turned
        into a question for its lead. None leaves the tool alone."""
        role = self.role_of(session)
        tool = payload.get("tool_name")
        if role is None:
            return None
        if role[0] == "lead":
            return _lead_tool_guard(tool, payload, capped=session in self._capped)
        if role[0] == "worker" and tool == "AskUserQuestion":
            questions = (
                (payload.get("tool_input") or {}).get("questions") if isinstance(payload.get("tool_input"), dict) else None
            )
            texts = []
            for q in questions if isinstance(questions, list) else []:
                if isinstance(q, dict) and isinstance(q.get("question"), str):
                    labels = [o.get("label") for o in q.get("options") or [] if isinstance(o, dict)]
                    texts.append(q["question"] + (f" (options: {', '.join(map(str, labels))})" if labels else ""))
            if not texts:
                return None
            qids = [self.runs.ask(role[1], role[2], session, text, blocking=True)["id"] for text in texts]
            self.bridge.on_change()
            return _deny(brief.ask_denial(", ".join(qids)))
        return None

    def _keyed_lead(self, payload: Mapping[str, Any]) -> tuple[str, dict | None] | None:
        """The lead whose LIVE key was issued to the conversation a pane-less hook names, and its open run
        (lead/keys.py § GUARDS FOLLOW THE KEY); else the lead whose pane parked that conversation, which has
        not bound its key yet (§ A PARKED LEAD). None for any other conversation."""
        conversation = payload.get("session_id")
        identity = self.keys.identity_of_conversation(conversation) or self._parked_lead(conversation)
        return (identity, self.runs.run_for_lead(identity)) if identity is not None else None

    def hook_tool_keyed(self, payload: Mapping[str, Any]) -> dict | None:
        """PreToolUse from a hook with no pane (a lead outside tmux): the lead's guards, by its key's conversation.
        Grants nothing. It writes one thing, in memory: the run's harness is mid-turn (`_harness_acted`), which
        holds its stall clock for `WAIT_GRACE_SECONDS` (§ THE BACKGROUND WAIT, 8). The relayed hook carries
        nothing only the lead's own harness has (no key, and `X-VC-Pane` is empty outside tmux), so a local
        process that knows the lead's conversation id can keep its run from paging while it keeps posting: the
        same-user floor lead keys already stand on (lead/keys.py § WHAT IT IS NOT). Any other conversation is
        left alone."""
        lead = self._keyed_lead(payload)
        if lead is None:
            return None
        run = lead[1]
        if run is not None:
            self._harness_acted(run["id"])  # a tool call: its harness is mid-turn (§ THE BACKGROUND WAIT, 8)
        return _lead_tool_guard(payload.get("tool_name"), payload, capped=bool(run and run.get("worker_model")))

    def hook_prompt_keyed(self, payload: Mapping[str, Any]) -> str | None:
        """UserPromptSubmit from a hook with no pane: the lead's role restated, by its key's conversation."""
        lead = self._keyed_lead(payload)
        if lead is None:
            return None
        identity, run = lead
        run_id = run["id"] if run else None
        if run_id is not None:
            self._harness_acted(run_id)  # a prompt starts its turn (§ THE BACKGROUND WAIT, 8)
        return brief.lead_context(run_id, self.runs.merge_mode(identity), self.runs.ceiling(identity), self._scope_of(run_id))

    def hook_prompt(self, session: str) -> str | None:
        """The role restated on every prompt; a lead's names its merge setting and worker ceiling, so a change
        reaches it on its next prompt or wake (runs.py § THE MERGE SETTING, § THE WORKER CEILING)."""
        role = self.role_of(session)
        if role is None:
            return None
        if role[0] == "lead":
            identity = self._lead_id_of(session)
            return brief.lead_context(
                role[1], self.runs.merge_mode(identity), self.runs.ceiling(identity), self._scope_of(role[1])
            )
        return brief.worker_context(role[1], role[2])

    def _scope_of(self, run_id: str | None) -> str | None:
        """A lead prompt's scope sentence, and its hold's while it is held (runs.py § A HELD RUN), or None when it
        leads no run."""
        if not run_id:
            return None
        try:
            run = self.runs.run(run_id)
        except LeadError:
            return None
        line = brief.scope_line(run.get("scope"), self._scope_question(run), self._outside(run))
        return f"{line} {brief.hold_line(run['hold'])}" if run.get("hold") else line

    def _lead_id_of(self, session: str) -> str | None:
        with self._lock:
            return self._lead_ids.get(session)

    def _merge_of(self, session: str) -> str:
        return self.runs.merge_mode(self._lead_id_of(session))

    # ── the watcher ───────────────────────────────────────────────────────────
    #
    # ── THE WAKE ──────────────────────────────────────────────────────────────
    # A wake is the one line that tells a free lead its run has news: `<rack-wake run=… n=…/>`, then the
    # events' phrases. It was typed straight into the lead's pane and its events marked woken as soon as the
    # keys went in; a hold returned without a word. A titled lead box (pane_typist.py § A NAMED SESSION
    # TITLES ITS BOX) held every wake for 11 hours and nobody heard (LEAD plan "Keep a LEAD run moving
    # overnight", step 1.1), and a line typed and never entered was called a wake. So a wake is now a line in
    # the typist's queue (kind `WAKE_KIND`), and each tick runs one cycle per run:
    #
    # 1. SETTLE. A wake line the typist delivered marks woken exactly the events it covers (`lead_events.
    #    wake_id`), with the line's own delivery time. An event that arrived after the line was written is not
    #    in it, so no acknowledgment ever covers a later arrival. The line's row is the receipt: `typed_at`,
    #    `entered_at`, `receipt` (hook, screen, turn) and `last_hold` (pane_typist.py § SUBMITTED).
    # 2. RECONCILE, under `_typing`, so no flush is mid-submit. A line dropped (aged out, its name reused)
    #    hands its events back. A line for a session that is no longer the lead (RESUME starts a new one) is
    #    dropped, typed or not: that pane is not the lead's. An untyped line whose events `lead status` has
    #    already shown is dropped as read. With no lead row, nothing more: the events wait in the store and
    #    RESUME's first `lead status` prints them.
    # 3. COALESCE. New events join the newest UNTYPED line, which is superseded by one covering all of them.
    #    A line whose keys went in is never replaced or typed again: the new events get a line queued behind
    #    it, and the typist's order holds that one until the first is settled. An uncertain Enter therefore
    #    stays pending, never woken, and survives a restart (its `typed_at` is in the row).
    # 4. FLUSH types what is safe (the typist's rules), then SETTLE again, so a wake the screen proves lands
    #    in the same tick.
    # 5. SAY SO. An overdue wake is shown in `lead status`, drawn COORDINATOR STALLED on the rack and paged to the operator
    #    once per episode: owned by lead/stall.py — see the note there.
    #
    # 0. A HELD RUN (runs.py § A HELD RUN) types no wake: 2 takes back its untyped lines, 3 queues none, and 5 opens
    #    no episode and closes an open one. Its events wait unwoken; `hold_lifted` wakes, so the resume's one line
    #    carries them all, and the stall clock starts at the resume.

    def tick(self) -> None:
        runs = self.runs.runs()
        due = self.inbox.due()
        if due:
            titles = ", ".join(d["key"] for d in due[:3])
            self.bridge.notify(f"{len(due)} decision{'s' if len(due) > 1 else ''} back", f"LEAD inbox: {titles}")
        live = self._live() if runs or self._heard or self.typist.pending() else {}
        if self._heard:
            self._forget_gone(live)
        if not runs:
            self._forget_stalls([])  # no run is open: no episode is either (lead/stall.py)
            if not self.typist.pending():
                return
        self._refresh_roles(live)
        changed = False
        if runs:
            # One `/groups` and one `/state` per repository the open runs lead, not per run.
            groups, trees = Once(self._groups), Once(self._trees)
            for run in runs:
                changed |= self._observe_run(run, live, groups(run.get("repo")), trees(run.get("repo")))
        self._bind_lines(runs)
        with self._typing:
            for run in runs:
                changed |= self._wake(run, live)
        typed = self._flush(live)
        open_runs = self.runs.runs()
        now, mono = self._clock(), self._monotonic()
        last, self._last_tick = self._last_tick, (now, mono)
        after_gap = last is not None and stall.slept(now - last[0], mono - last[1])
        stalls = False
        for run in open_runs:
            changed |= self._settle_wakes(run["id"])
            try:
                stalls |= self._watch_stall(run, live, after_gap=after_gap)
            except Exception as err:  # one run's stall may never cost another run its tick
                self.bridge.log(f"lead watcher: {run['id']}'s stall record dropped ({type(err).__name__}: {err})")
                self.stalls.put(run["id"], None)
            changed |= self._watch_hold(run)
        changed |= self._forget_stalls(r["id"] for r in open_runs)
        if stalls:
            self.bridge.on_shown()
        if changed or stalls or typed:
            self.bridge.on_change()

    def _observe_run(self, run: Mapping, live: Mapping[str, dict], groups: Mapping[str, dict], trees: Mapping[str, dict]) -> bool:
        workers = self._workers(run, groups)
        changed = self._settle_merges(run, workers)
        open_q = {q["step_id"] for q in self.runs.questions(run["id"])}
        brief_holds = self._brief_holds()
        # What `tell_done` reads (lead/watcher.py § LIVE CHILDREN): one read of each per run, not per step.
        told = self.tells.last_delivered(run["id"])
        answered = self.runs.last_answers(run["id"], ANSWER_EVENTS)
        for step in self.runs.steps(run["id"]):
            if step["state"] in FINAL or step["state"] == "pending":
                continue
            row = live.get(step.get("worker_session") or "")
            turn_end = self.bridge.worker_turn_end(row["session"]) if row else None
            facts = worker_facts(
                row,
                workers.get(step.get("branch") or "") or {},
                brief_hold=brief_holds.get(step.get("worker_session") or ""),
                told=told.get((step["step_id"], step.get("worker_lineage") or "")),
                reported_at=answered.get(step["step_id"]),
                turn_end=turn_end,
                last_tool_denied=bool(
                    row
                    and row.get("state") == "background"
                    and turn_end is not None
                    and self.bridge.last_tool_denied(row["session"], turn_end)
                ),
            )
            tree = trees.get(step.get("branch") or "") or {}
            error = tree.get("create_error") if tree.get("create_status") == "error" else None
            updates, events = observe(
                step,
                facts,
                run_identity=run["lead_identity"],
                now=self._clock(),
                spawned_at=step.get("spawned_at"),  # the step's own record, however long the run (rack_db.py)
                create_error=error,
                open_question=step["step_id"] in open_q,
            )
            if not updates and not events:
                continue
            for kind, detail in events:
                self.runs.event(run["id"], kind, step["step_id"], detail)
            if updates:
                self.runs.update_step(run["id"], step["step_id"], **updates)
            if updates.get("worker_lineage"):
                self.bridge.label_worker(step["worker_session"], f"{step['title']}\n{step['brief']}")
            changed = True
        return changed

    def _bind_lines(self, runs: list[dict]) -> None:
        """Pin each unpinned queued line (a worker's brief, and the tells bound behind it) to its worker, once
        `observe` has recorded `worker_lineage`, which it takes only off a live row whose parent is the run's lead
        (§ A TELL WHILE ITS WORKER SPAWNS). A line whose worker cannot appear any more is dropped, with why: an
        unpinned one whose session is no open step's worker, or whose spawn failed; a kept one whose step has
        ended, since no age limit will end it. The lead hears of each tell that went."""
        waiting = self.typist.pending()
        unpinned = {item["session"] for item in waiting if not item["lineage"]}
        kept = {item["session"] for item in waiting if item["keep"]}
        if not unpinned and not kept:
            return
        steps = {
            s["worker_session"]: s
            for run in runs
            for s in self.runs.steps(run["id"])
            if s.get("worker_session") in unpinned | kept
        }
        for session in sorted(unpinned | kept):
            step = steps.get(session)
            if step is None or step["state"] in FINAL:
                why = "no open worker step" if step is None else f"{STEP_ENDED} {step['state']}"
                if session in unpinned:
                    self._drop_for(step, session, why, unpinned_only=True)
                if session in kept:
                    self._drop_for(step, session, why, typed_too=True, kept_only=True)
            elif session not in unpinned:
                continue
            elif step["state"] == "failed":
                failed = self.runs.last_event(step["run_id"], step["step_id"], "failed")
                error = (failed["detail"] or {}).get("error") if failed else None
                self._drop_for(step, session, f"{SPAWN_FAILED}: {error}" if error else SPAWN_FAILED, unpinned_only=True)
            else:
                with self.typist.transaction() as conn:
                    # The proof is read where it is used: a spawn that cleared it since cannot have its brief pinned to
                    # the worker it replaced. Read on its own connection, under this write lock, so it is the last word.
                    now = self.runs.step(step["run_id"], step["step_id"])
                    if now["worker_session"] == session and now["state"] not in (*FINAL, "failed") and now.get("worker_lineage"):
                        self.typist.pin(session, now["worker_lineage"], conn=conn)

    def _drop_for(
        self,
        step: Mapping | None,
        session: str,
        why: str,
        *,
        unpinned_only: bool = False,
        typed_too: bool = False,
        kept_only: bool = False,
    ) -> None:
        """`_bind_lines`' drop: the waiting lines of `session`, its tells first so the lead hears which ones went."""
        with self._typing:
            waiting = self.typist.pending(session)
            if kept_only:  # only a tell is ever kept
                told = [i["id"] for i in waiting if i["keep"] and self.typist.drop(i["id"], why, typed_too=typed_too)]
            else:
                told = self.typist.drop_waiting(
                    session, why, kinds=(TELL_KIND,), unpinned_only=unpinned_only, typed_too=typed_too
                )
                self.typist.drop_waiting(session, why, unpinned_only=unpinned_only, typed_too=typed_too)
        if step is not None:
            by_id = {item["id"]: item for item in waiting}
            now = self._clock()
            for item_id in told:
                item = by_id.get(item_id) or {}
                detail = {"queued": item_id, "why": item.get("hold"), "age": now - item.get("queued_at", now), "reason": why}
                self.runs.event(step["run_id"], "undelivered", step["step_id"], detail)
        self.tells.reopen()

    def _cli_of(self, row: Mapping) -> str | None:
        return self.bridge.kind_of(row.get("profile")) if isinstance(row.get("profile"), str) else None

    def _flush(self, live: Mapping[str, dict]) -> list[dict]:
        with self._typing:
            return self._flush_held(live)

    def flush_now(self, timeout: float, *, session: str | None = None) -> bool:
        """One flush for an owner outside this service that has just queued a line (session_tell.py), so that it need not
        wait for a tick behind slow reads of the runs. Every flush of the one typist holds `_typing`, or two would type
        one line twice; the caller holds none of the typist's locks. `session`: that session's lines alone, which
        bounds the wait to one line's. False when the lock stayed busy for `timeout` seconds or the flush failed: the line
        waits in its row, and the watcher's next tick types it."""
        if not self._typing.acquire(timeout=timeout):
            return False
        try:
            typed = self._flush_held(self._live(), only=session)
        except Exception as err:  # the line is queued already: its owner answers that, never a fault of the flush
            self.bridge.log(f"lead watcher: a flush asked for failed ({type(err).__name__})")
            return False
        finally:
            self._typing.release()
        if typed:
            self.bridge.on_change()
        return True

    def _flush_held(self, live: Mapping[str, dict], *, only: str | None = None) -> list[dict]:
        """`_flush`, by a caller already holding `_typing`."""
        typed = self.typist.flush(live, self._cli_of, only=only)
        for item in self.typist.take_dropped():
            # A tell held past its age was dropped, never typed late (pane_typist.py § QUEUED), or went with the brief it
            # followed (§ BOUND AND KEPT): its lead hears.
            step = self.runs.worker_step(item["session"])
            if step is not None and item.get("kind") == TELL_KIND:
                reason = item.get("reason") or STALE  # stale, or the brief it followed went (pane_typist.py `ORPHANED`)
                detail = {"queued": item["id"], "why": item.get("hold"), "age": item.get("age"), "reason": reason}
                self.runs.event(step["run_id"], "undelivered", step["step_id"], detail)
        # A tell dropped by this flush (stale, the name reused) leaves the question it answered open again.
        self.tells.reopen()
        return typed

    def _settle_wakes(self, run_id: str) -> bool:
        """§ THE WAKE, 1: the events a delivered wake line covers are woken, at its delivery."""
        covered = self.runs.wake_cover(run_id)
        changed = False
        for wake_id, line in self.typist.lines(covered).items():
            if line["delivered_at"] is None:
                continue
            events = covered[wake_id]
            self.runs.mark_woken((e["id"] for e in events), at=line["delivered_at"])
            self.bridge.log(
                f"lead watcher: wake T-{wake_id} for {run_id} reached {line['session']}"
                f" ({len(events)} events, by {line['receipt'] or 'screen'})"
            )
            changed = True
        return changed

    def _wake(self, run: Mapping, live: Mapping[str, dict]) -> bool:
        """§ THE WAKE, 1 to 3, for one run; the caller holds `_typing`. True when the store changed."""
        run_id = run["id"]
        # The hold as stored NOW, not as `run` read it: a tick reads its runs, observes them (slowly), then wakes, and a
        # `lead hold` committed in between must still type nothing. `verb_hold` commits under `_typing`, so no flush
        # can type a line between its commit and its own `_wake` (§ THE WAKE, 0).
        run = {**run, "hold": self.runs.run(run_id).get("hold")}
        changed = self._settle_wakes(run_id)
        covered = self.runs.wake_cover(run_id)
        lines = self.typist.lines(covered)
        lead = self._lead_row(run, live)
        on_hold = bool(run.get("hold"))
        held = self._wait_holds(run_id, lead)
        loose = [e for e in self.runs.unwoken(run_id) if e.get("wake_id") is None]
        open_lines: list[int] = []  # untyped wake lines waiting for this lead: the ones new events may join
        for wake_id, events in sorted(covered.items()):
            line = lines.get(wake_id)
            unread = [e for e in events if e["delivered_at"] is None]
            if line is None or line["dropped"] is not None:
                why = line["dropped"] if line is not None else "gone"
                self.bridge.log(f"lead watcher: wake T-{wake_id} for {run_id} was dropped ({why}): its events wait again")
                self.runs.cover((e["id"] for e in events), None)
                loose += unread
                changed = True
                continue
            if line["delivered_at"] is not None or lead is None:
                continue  # settled above; or nobody leads: the line and its events wait for RESUME
            typed = self.typist.typed(line)
            if line["session"] != lead["session"]:
                reason = "the lead moved to another session"
            elif not unread and not typed:
                reason = "read in lead status"
            elif on_hold and not typed:
                reason = HELD_WAKE
            elif not typed and all(held(e) for e in unread):
                reason = "handed to the lead's background wait"  # § THE BACKGROUND WAIT, 7
            else:
                if not typed:
                    open_lines.append(wake_id)
                continue
            self.typist.drop(wake_id, reason, typed_too=True)
            self.bridge.log(f"lead watcher: wake T-{wake_id} for {run_id} dropped: {reason}")
            self.runs.cover((e["id"] for e in events), None)
            loose += unread
            changed = True
        loose = [e for e in loose if not held(e)]  # the background wait's for now (§ THE BACKGROUND WAIT, 7)
        if lead is None or not loose or on_hold:
            return changed
        for wake_id in open_lines:  # § THE WAKE, 3: never typed, so the new events join it
            if self.typist.drop(wake_id, "superseded by a wake with newer events") is not None:
                self.runs.cover((e["id"] for e in covered[wake_id]), None)
                loose += [e for e in covered[wake_id] if e["delivered_at"] is None and not held(e)]
        events = sorted({e["id"]: e for e in loose}.values(), key=lambda e: e["id"])
        wake_id = self.typist.queue(lead["session"], run["lead_identity"], WAKE_KIND, brief.wake_line(run_id, events))
        self.runs.cover((e["id"] for e in events), wake_id)
        self.bridge.log(f"lead watcher: wake T-{wake_id} for {run_id} queued for {lead['session']} ({len(events)} events)")
        return True

    def _wake_of(
        self, run: Mapping, live: Mapping[str, dict], unheard: list[dict] | None = None, waiting: bool | None = None
    ) -> dict | None:
        """The run's oldest event its lead has not heard, its age and why its wake has not landed (lead/stall.py
        `outstanding`), or None when the lead has heard everything. `unheard`: `runs.unwoken`, when already read;
        `waiting`: `_wait_serves`, when already asked."""
        unheard = self.runs.unwoken(run["id"]) if unheard is None else unheard
        if not unheard:
            return None
        lead = self._lead_row(run, live)
        if waiting is None:
            waiting = self._wait_serves(run, lead, unheard)
        oldest = min(unheard, key=lambda e: (e["at"], e["id"]))
        line = None
        if oldest.get("wake_id") is not None:
            wake_id = int(oldest["wake_id"])
            # A pending line carries the last flush's hold; a settled one only its stored trail.
            line = next((i for i in self.typist.pending() if i["id"] == wake_id), None)
            line = line or self.typist.lines([wake_id]).get(wake_id)
        tried = bool(line and (line.get("hold") or line.get("last_hold") or line.get("typed_at")))
        on_hold = bool(run.get("hold")) and not (line and line.get("typed_at"))
        reason = stall.HELD if on_hold else stall.why_unheard(line, lead, TURN_STATES, waiting)
        return stall.outstanding(unheard, reason=reason, tried=tried, now=self._clock())

    def _stalled_view(self, run_id: str) -> dict | None:
        with self._lock:
            view = self._stalled.get(run_id)
        return dict(view) if view is not None else None

    def _watch_stall(self, run: Mapping, live: Mapping[str, dict], *, after_gap: bool = False) -> bool:
        """§ THE WAKE, 5, for one run: open or close its episode, page the operator once. True when the row changed."""
        run_id, now = run["id"], self._clock()
        if run.get("hold"):
            # Nobody is late for a run the operator stopped (§ THE WAKE, 0). No record kept: the first tick after the
            # resume starts the clock afresh (lead/stall.py `advance`), never at an event that waited out the hold.
            if (self.stalls.get(run_id) or {}).get("episode") is not None:
                self.bridge.log(f"lead watcher: {run_id} is held: its {stall.STALLED} episode is over")
            self.stalls.put(run_id, None)
            with self._lock:
                return self._stalled.pop(run_id, None) is not None
        lead = self._lead_row(run, live)
        unheard = self.runs.unwoken(run_id)
        waiting = self._wait_serves(run, lead, unheard)
        wake = self._wake_of(run, live, unheard, waiting)
        record, edge = stall.advance(
            self.stalls.get(run_id),
            wake,
            unheard={e["id"] for e in unheard},
            deliverable=stall.deliverable(lead, waiting, TURN_STATES),
            now=now,
            threshold=self.stall_seconds,
            after_gap=after_gap,
        )
        who = lead["session"] if lead else run.get("lead_session")
        if edge == "opened" and wake is not None:
            self.bridge.log(
                f"lead watcher: {stall.STALLED} {run_id} ({who}): {wake['events']} events unheard"
                f" {int(wake['age'] // 60)}m: {wake['reason']}"
            )
        elif edge == "closed":
            self.bridge.log(f"lead watcher: {run_id}'s lead heard the stalled wake: the stall is over")
        episode = (record or {}).get("episode")
        if wake is not None and episode is not None and stall.page_due(episode, now):
            name = (self.bridge.push_name(who) if who else None) or who
            title, body = stall.push_text(name, run_id, wake, now)
            try:
                sent, reason = self.bridge.page(title, body)
            except Exception as err:  # a channel may never break the watcher; the episode records it and retries
                sent, reason = False, f"sink-failed: {type(err).__name__}"
            before = episode["page"]
            episode["page"] = stall.paged(before, bool(sent), str(reason), now)
            after = episode["page"]
            if sent:
                self.bridge.log(f"lead watcher: {run_id}'s stall paged the operator")
            elif after["state"] == "failed":  # said once: a failed page is never tried again
                self.bridge.log(f"lead watcher: {run_id}'s stall page failed for good ({after['error']}): the row still shows it")
            elif (after["state"], after["error"]) != (before.get("state"), before.get("error")):
                # Said when it changes, not on every retry of an outage that lasts the night.
                self.bridge.log(
                    f"lead watcher: {run_id}'s stall page not sent ({reason}): looking again every"
                    f" {int(after['next_try'] - now)}s or less until it goes"
                )
        self.stalls.put(run_id, record)
        view = stall.row_view(episode, wake)
        with self._lock:
            previous = self._stalled.get(run_id)
            if view is None:
                self._stalled.pop(run_id, None)
            else:
                self._stalled[run_id] = view
        return view != previous

    def _forget_stalls(self, open_ids: Iterable[str]) -> bool:
        """An ended run's episode ends with it, and its hold view. True when a drawn COORDINATOR STALLED or HELD went."""
        keep = set(open_ids)
        self.stalls.keep_only(keep)
        with self._lock:
            gone = [k for k in self._stalled if k not in keep]
            for key in gone:
                del self._stalled[key]
            ended = [k for k in self._held if k not in keep]
            for key in ended:
                del self._held[key]
        return bool(gone or ended)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="lead-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(TICK_SECONDS):
            try:
                self.tick()
            except Exception as err:  # the watcher must outlive any one bad tick
                self.bridge.log(f"lead watcher: {type(err).__name__}: {err}")


def _stays_abandoned(step: Mapping, facts: CloseFacts) -> bool:
    """Only the by-hand proof reopens an abandoned step's record (close.py § DELIVERED BY HAND)."""
    return step["state"] == "abandoned" and bool(facts.claim_head or not facts.merged_head)


def _absolute(value: object) -> Path | None:
    """`value` as a resolved absolute path (`~` expanded, as `/repos` collapses it), or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        candidate = Path(value).expanduser()
        return candidate.resolve() if candidate.is_absolute() else None
    except (OSError, RuntimeError, ValueError):
        return None


def _cursor_arg(value: object, name: str) -> int:
    """An event id a wait was given (`after`, `ack`): a whole number, never a bool."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 2**62:
        raise LeadError(f"{name} is an event id from an earlier `lead wait`")
    return value


def _json_object(text: str) -> dict:
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


#: A step being worked: what a chip's `current` names first. `pending` and `failed` wait for a spawn.
_IN_FLIGHT = frozenset(STATES) - frozenset(FINAL) - {"pending", "failed"}
#: The longest `current` the chip reads, clipped like an activity detail (`tasks.py::task_progress`).
_CURRENT_MAX = 80
#: The longest `title`: a run's title is already one line of at most this (runs.py `start`).
_TITLE_MAX = 200


def plan_progress(run: Mapping[str, Any], steps: Iterable[Mapping[str, Any]]) -> dict | None:
    """A LEAD row's `/snapshot` `plan` key, `{done, total, current, title?}`, or None when the run has no eligible
    step (the chip draws no `0/0`). Pure.

    THE COUNT. A step is eligible unless it was abandoned: an abandoned step is work the run let go, so it leaves
    the count rather than holding it short of done forever. `done` is the closed ones, the steps the lead verified
    and closed (lead/close.py); a step that is ready, published or reported is not done until that close.
    `current` is the first step being worked, in the plan's order, else the first still waiting; null when every
    eligible step is closed. `title` is the run's, which names the plan it follows.

    THE WIRE. The rack reads this key ahead of `tasks` and drops a malformed one whole (ui
    `terminal-status-logic.ts` `parse_progress`): `total` at least one, `done` no more than it, and each text one
    line with no control character. So each text is flattened and clipped here, never trusted as stored."""
    eligible = [s for s in steps if s.get("state") != "abandoned"]
    if not eligible:
        return None
    open_steps = [s for s in eligible if s.get("state") != "closed"]
    working = next((s for s in open_steps if s.get("state") in _IN_FLIGHT), None)
    now = working or (open_steps[0] if open_steps else None)
    out: dict[str, Any] = {
        "done": len(eligible) - len(open_steps),
        "total": len(eligible),
        "current": brief.one_line(now.get("title"), _CURRENT_MAX) if now is not None else None,
    }
    if title := brief.one_line(run.get("title"), _TITLE_MAX):
        out["title"] = title
    return out


def _lead_tool_guard(tool: object, payload: Mapping[str, Any], *, capped: bool) -> dict | None:
    """A lead's PreToolUse guards: no edit (subagents too), and no fork under a capped subagent model."""
    if tool in EDIT_TOOLS:
        return _deny(brief.EDIT_DENIAL)
    if tool in AGENT_TOOLS and capped:
        tool_input = payload.get("tool_input")
        if isinstance(tool_input, dict) and tool_input.get("subagent_type") == FORK_TYPE:
            return _deny(brief.FORK_DENIAL)
    return None


def _deny(reason: str) -> dict:
    return {
        "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}
    }
