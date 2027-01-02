"""tldrack — launch ttyd serving persistent local tmux sessions for the agent rack.

Foreground process (Ctrl-C to stop), loopback-only. The rack's live pane points at
http://localhost:<port>; by default the URL's ?arg=<name> picks (attach-or-create) a
tmux session, so ONE server hosts any number of sessions, differing only in URL. Attach any of them from a terminal with
`tmux attach -t <name>`. Run `claude` inside a session to watch your Claude Code
session in the rack.

Alongside ttyd, a stdlib HTTP "status" listener (default: ttyd port + 1) receives
Claude Code state reports from hooks (POST /hook — the raw hook stdin JSON, from
which state AND an architecture-zone activity are derived; the legacy POST /status
state-only route still works) and serves them back to the rack page
(GET /status, GET /snapshot) so every rack surface can mark each session by state —
busy / attention / free — and the agent character can stand in the right zone. Print the
ready-made hooks config with --print-hooks.

The listener also pushes: GET /events streams every state change over SSE (the
poll routes stay as fallback), GET /activity returns recent transitions for the
rack's ticker, and POST /usage receives account usage-limit reports from the
Claude Code statusLine command (statusline.py — print its config with
--print-statusline) for the rack's usage bar.
"""

from __future__ import annotations

import atexit
import collections
import contextlib
import functools
import itertools
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Collection, Iterable, Mapping, MutableMapping
from typing import Any, TypeVar, cast
from dataclasses import replace
from functools import partial
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlsplit

import click

from tldrack import antigravity_hooks, instruction_context
from tldrack import asks
from tldrack import own_page
from tldrack.own_python import restart_argv
from tldrack import locked_deps
from tldrack import page_origins
from tldrack.activity import KEEP_ACTIVITY, activity_update_for_event
from tldrack.tasks import fold_task_event, task_progress
from tldrack.agent_index import (
    TURN_OVER_STATES,
    AgentIndexReader,
    IndexEntry,
    default_index_roots,
    parse_ps_table,
    read_process_table,
    work_children,
)
from tldrack.claude_cli import ClaudeCliRuntime, PlanLedger
from tldrack.events import ChangeHints, ChangeRelay, EventBroker, SnapshotPush, format_sse_event, next_chunk
from tldrack.history import TransitionLog, transition_entry
from tldrack.activity_log import ActivityLog, push_row, transition_row
from tldrack.ledger.addressee import AddresseeIndex, worker_sessions
from tldrack.ledger.cli import ledger_group
from tldrack.ledger.ingest import discover_roots, ledger_status
from tldrack.ledger.rack_search import LiveTails, RowBinding, rack_search
from tldrack.ledger.reader import read_history, read_trial_arms
from tldrack.ledger.scheduler import INTERVAL_SECONDS as LEDGER_INTERVAL_SECONDS, LedgerScheduler

from tldrack.ledger.store import ledger_dir
from tldrack.icons import ICON_TOKEN_RE, SessionIconStore, resolve_icons_path
from tldrack.stars import SessionStarStore, resolve_stars_path
from tldrack.pauses import SessionPauseStore, resolve_pauses_path, stirs
from tldrack.scheduled_prompts import ScheduledPromptStore, resolve_scheduled_prompts_path
from tldrack import quiet_turns
from tldrack.status_server import StatusServer
from tldrack.subscription_calls import SubscriptionCalls
from tldrack.tree_use import Known, TreeUse, lead_lanes, newest_transcripts
from tldrack.work_trees import SessionWorkTreeStore, TreeResolver, resolve_work_trees_path, row_field, worked_since
from tldrack.work_trees import evidence as work_tree_evidence
from tldrack.models import MODEL_TOKEN_RE, SessionModelStore, current_readings, resolve_models_path
from tldrack.memory_cli import FINDING_CUE, memory as memory_group
from tldrack.playbook_cli import playbook as playbook_group
from tldrack.settings_cli import settings as settings_group
from tldrack.session_tell import FOLDER as TELLS_FOLDER
from tldrack.session_tell import TELL_BODY_MAX_BYTES, TELL_CUE, SessionTells, TellRack, TellRefused
from tldrack.tell_cli import tell as tell_command
from tldrack.turn_cli import turn as turn_group
from tldrack.turn_witness import NoTurn, RunningTurn, TurnWitness
from tldrack.mission_cli import mission as mission_group
from tldrack.plan_cli import plan as plan_group
from tldrack.repo_cli import repo as repo_group
from tldrack.rack_script import node_version
from tldrack.rack_script.cli import run_command as script_run_command
from tldrack.rack_script.run_trace import TRACE_BODY_MAX_BYTES as SCRIPT_TRACE_BODY_MAX
from tldrack.rack_script.script_runs import (
    BODY_MAX_BYTES as SCRIPT_RUN_BODY_MAX,
    RUNNER_OFF,
    ScriptRuns,
    refusal as runner_refusal,
)
from tldrack.rack_script.access import RUNNER_PROMPT, RunnerSwitch
from tldrack import plan_ask
from tldrack import pr_ask
from tldrack.lead import plan_link
from tldrack.lead import shown as lead_shown
from tldrack.lead import stall as lead_stall
from tldrack.pane_typist import capture_pane, draft_line, holds_draft
from tldrack.plan_doc import PlanError
from tldrack import checklists as checklists_mod
from tldrack.checklists import ChecklistError, ChecklistStore
from tldrack.plans import KEY as PLAN_KEY
from tldrack.plans import MAX_PLAN_BODY_BYTES, PAGE_POLICY, PlanStore
from tldrack.playbooks.engine import LiveSession, PlaybookEngine
from tldrack.playbooks.engine import Rack as PlaybookRack
from tldrack.playbooks.engine import Start as PlaybookStart
from tldrack.playbooks.routes import PlaybookRoutes
from tldrack.playbooks.skills import Accounts as SkillAccounts
from tldrack.playbooks import writers as playbook_writers
from tldrack.playbooks.step_routes import answer_draft as answer_playbook_draft
from tldrack.playbooks.step_routes import answer_verb as answer_step_verb
from tldrack.playbooks.store import PlaybookStore
from tldrack.playbooks.wire import PLAYBOOK_POST_MAX_BYTES, PLAYBOOKS_ACTION_ROUTE, DraftAuthor
from tldrack.lead.cli import lead as lead_group
from tldrack.missions import (
    MissionError,
    MissionNotFound,
    MissionStore,
    prompt_hook_output,
    resolve_missions_path,
    standing_seeds,
)
from tldrack.session_costs import SessionCostStore, fix_cap_usd, parse_statusline_cost, resolve_costs_path, resolve_tmux_session
from tldrack import rack_stats as rack_stats_mod
from tldrack.rack_load import LoadSampler, load_row, machine
from tldrack.rack_stats import RackStats, resolve_stats_path
from tldrack.rack_metrics import RackMetrics, SignalQueue, metrics_response, resolve_metrics_path
from tldrack.attention import (
    HELD,
    OpenLoops,
    attention_row_fields,
    held_reason,
    in_process_children,
    is_held,
    landing_class,
    prompt_origin,
    resolve_attention_path,
    running_descendants,
)
from tldrack.stuck import StuckDetector
from tldrack.diagnostics import Diagnostics, describe, hook_reason, inspect_command, replay_command
from tldrack import error_fix
from tldrack.decisions import ANSWER_HOOK, DecisionLedger, ShadowJudge, capture_blocked, decisions_dir, doc_files
from tldrack import paths
from tldrack.plugin_context import RackPluginContext, unclaimed_settings
from tldrack.settings import Settings, SettingsError, load_settings, settings_path
from tldrack.settings_catalogue import (
    BrowserReports,
    Setting,
    SettingOffers,
    SettingRefused,
    auto_review_limit_settings,
    feature_settings,
    launch_folder_settings,
    next_step_setting,
    notify_setting,
    profile_settings,
    rack_metrics_setting,
)
from tldrack.settings_requests import (
    ASK_INSTEAD,
    OPERATOR_ROUTES as SETTINGS_OPERATOR_ROUTES,
    SETTINGS_BODY_MAX_BYTES,
    Asker,
    RequestRefused,
    SettingsDesk,
    SettingsRequestStore,
)
from tldrack.once_per_conversation import OncePerConversation
from tldrack.open_work import (
    GRADE_KEPT,
    GRADE_RECORDED,
    QUESTION_VERSION,
    OpenWorkJudge,
    OpenWorkReactions,
    TurnReading,
    grade_verdict,
    label_change,
    landing_body,
    ledger_judged,
    plugin_caller,
    post_landing,
    rack_grader,
    status_version,
    study_held,
    turn_facts,
    turn_request,
    typed_request,
    verdict_row_fields,
    watch_operator_labels,
)
from tldrack.verdicts import SessionVerdictStore, codex_owner, codex_profile, resolve_verdicts_path, restorable
from tldrack import framing, live_marks, pane_buttons, plugin_sources, revalidate, ttyd_front, ui_static
from tldrack import next_step as next_step_mod
from tldrack import doctor as doctor_mod
from tldrack import update as update_mod
from tldrack.codex_closing import read_codex_turn
from tldrack.closing_ask import closing_asks
from tldrack.codex_rollout import codex_uses_auto_review, read_codex_records
from tldrack.sinks import PRIORITY_HIGH
from tldrack.notify import (
    EVENT_DOORS,
    NOTIFY_DAILY_BUDGET,
    NOTIFY_GRACE_SECONDS,
    NotifyConfigStore,
    NotifyDaemon,
    generate_topic,
    resolve_notify_path,
)
from tldrack.freshness import FreshnessMonitor, describe_freshness, mounted_plugin_dirs, start_freshness
from tldrack.identity import capture_identity, format_uptime
from tldrack.index_patch import get_patched_index_path
from tldrack.presence import PresenceStore, parse_presence
from tldrack.closed_sessions import ClosedSessionStore, is_closed_id, reopen_name, resolve_closed_path
from tldrack.restore import find_transcript, open_conversations, plan_restore, restore_argv
from tldrack.session_engine import DoneSessions
from tldrack.session_lineage import LESSON_STAMP, clean_lineage, lineage_args
from tldrack.decision_secret import (
    NO_OPERATOR_PROOF,
    SECRET_HEADER,
    DecisionSecret,
    answer_refusal,
    browser_origin,
    from_local_shell,
    secret_refusal,
)
from tldrack import decision_files
from tldrack.inbox import Inbox, InboxError
from tldrack.for_you import OperatorTasks
from tldrack.lead.close import run_git
from tldrack.lead.final_review import FinalReview
from tldrack.lead.keys import KEY_HEADER as LEAD_KEY_HEADER, LeadKeys, conversation_ok, key_dir as lead_key_dir
from tldrack.lead.merge import run_gh
from tldrack.lead.models import LeadModels
from tldrack.lead.reviews import LeadReviews, ReviewCallbacks
from tldrack.lead.step_review import StepReviews
from tldrack.lead.runs import LeadError, LeadRuns
from tldrack.lead.service import BODY_MAX as LEAD_BODY_MAX, LEAD_VERBS, WORKER_PERMISSION_MODE, Bridge as LeadBridge, LeadService
from tldrack.lead.subscription import SubscriptionGate
from tldrack.lessons.assign import StepLessons
from tldrack.lessons.cli import lesson as lesson_group
from tldrack.lessons.closer import ReflectionCloser
from tldrack.lessons.service import LessonService, Reader
from tldrack.lessons.session import TITLE as REFLECTION_TITLE
from tldrack.lessons.session import Rack as ReflectionRack
from tldrack.lessons.session import SessionReader
from tldrack.lessons.store import LessonRefused, LessonStore
from tldrack.lessons.wire import (
    LESSON_ANSWER_MAX_BYTES,
    LESSON_BODY_MAX_BYTES,
    LESSON_SESSION_ROUTE,
    LESSON_WRONG_ROUTE,
    LESSONS_ACTION_ROUTE,
)
from tldrack.pane_typist import FIRST_BRIEF_KIND, PaneTypist
from tldrack.rack_db import RackDb, resolve_rack_db_path
from tldrack.review_evidence import ReviewSources
from tldrack.review_pulls import PullReviews
from tldrack.review_service import ReviewService
from tldrack.review_store import ReviewStore
from tldrack.review_wire import REVIEW_AUTO_NEEDS, REVIEW_BODY_MAX_BYTES, REVIEWS_ACTION_ROUTE, ReviewRefused
from tldrack.reviewer import ReviewSetup
from tldrack.review_cli import review as review_group
from tldrack.review_plan import Usage
from tldrack.review_login import LoginRefused, login_state as review_login_state, read_login
from tldrack.review_prove import installed_client
from tldrack.session_records import RECORD_MAX_AGE_DAYS, SessionRecordStore, resolve_records_path
from tldrack.service_names import reserved_error, reserved_prefix
from tldrack.short_commands import read_tmux
from tldrack.agents_cli import PublicStatus
from tldrack.permission_ledger import PermissionLedger, redact
from tldrack.permission_ledger import resolve_path as resolve_permissions_path
from tldrack.state_arbiter import StateArbiter, refine_turn_end, settled_state
from tldrack.launch_pick import AGENT_KINDS, account_lines, pick_launch_profile, ranked_accounts
from tldrack.launch_directories import DIRECTORIES_BODY_BYTES, LaunchDirectories
from tldrack.low_disk import LowDiskWatch
from tldrack.finding_routes import FindingRoutes
from tldrack.fixes.landed import LandedFixes
from tldrack.fixes.cli import fix as fix_group
from tldrack.fixes.service import FixService
from tldrack.fixes.wire import (
    FIX_BODY_MAX_BYTES,
    FIX_SESSION_ROUTE,
    FIXES_ACTION_ROUTE,
    FIXES_COUNTS_ROUTE,
    FIXES_LANDED_ROUTE,
    FIXES_ROUTE,
)
from tldrack.fixes.engine import FIRST_LINE as FIX_FIRST_LINE
from tldrack.fixes.engine import FixEngine
from tldrack.fixes.engine import Rack as FixRack
from tldrack.fixes.finish import FixFinisher
from tldrack.fixes.finish import Rack as FinishRack
from tldrack.fixes.finish import Turn as FixTurn
from tldrack.fixes.finishes import FixFinishes
from tldrack.fixes.store import FixRefused, FixStore
from tldrack.fixes.worktrees import Worktrees as FixWorktrees
from tldrack.fixes.worktrees import session_name as fix_session_name
from tldrack.findings import FINDING_BODY_MAX_BYTES, FINDINGS_ACTION_ROUTE, FindingRefused, FindingStore
from tldrack.features import (
    CODE_WATCH,
    LEDGER_INGEST,
    PUBLIC_STATUS,
    RACK_STATS,
    AUTO_PR,
    QUIET_TURNS,
    SCRIPT_RUNNER,
    SHARED_MEMORY,
    SESSION_INSPECTOR,
    SESSION_TELL,
    ADVERSARIAL_REVIEW,
    AUTO_REVIEWS,
    LEAD_LESSONS,
    PLAYBOOK_CLOSE,
    PLAYBOOKS,
    PROJECT_MAP,
    INCIDENT_CAPTURE,
    FeatureSwitches,
    mountable,
)
from tldrack.shared_memory import (
    MEMORY_BODY_MAX_BYTES,
    MemoryAuthor,
    MemoryRefused,
    MemoryScope,
    MemoryStore,
    read_request as memory_read_request,
    write_request as memory_write_request,
)
from tldrack.profiles import (
    AUTO_PROFILE_ID,
    CODEX_REPLY_EVENTS,
    HTTP_RELAY_TIMEOUT_SECONDS,
    PANE_HEADER,
    PROFILE_ID_RE,
    PROMPT_KINDS,
    VENV_ENV,
    ProfileRegistry,
    claude_client,
    claude_five_hour_limit,
    claude_relay_transport,
    codex_reply_command,
    install_hooks,
    load_profiles,
    resolve_profiles_path,
)
from tldrack.project_map.access import Caller as MapCaller
from tldrack.project_map.assignment import MapAssignment
from tldrack.project_map.brief import shown_context
from tldrack.project_map.card_prompt import CardPrompts
from tldrack.project_map.card_routes import CardRoutes
from tldrack.project_map.cards import MAP_CARD_ROUTE
from tldrack.project_map.cli import map_group
from tldrack.code_cli import code_group, code_lookup
from tldrack.project_map.history_sources import Coordinator, HistoryOwners, PrIndex
from tldrack.project_map.ops import MapRack, TriedStores
from tldrack.project_map.playbook_handoff import Handoffs
from tldrack.project_map.routes import MapRoutes
from tldrack.project_map.run_sources import saved_reports
from tldrack.project_map.scope import Repository
from tldrack.project_map.store import MapStore
from tldrack.project_map.wire import MAP_BODY_MAX_BYTES, MAP_ROUTE
from tldrack.snapshot import (
    SESSION_NAME_RE,
    PaneSessionCache,
    RepoResolver,
    apply_hook_cwds,
    capture_lines,
    list_tmux_clients,
    list_tmux_sessions,
    merge_snapshot,
    pane_clients,
    read_tmux_sessions,
    tail_visible,
)
from tldrack.wait import (
    MAX_WAIT_SESSIONS,
    WAITABLE_STATES,
    WaiterSlots,
    WaitResult,
    list_session_ids,
    parse_session_names,
    parse_timeout_ms,
    parse_wait_states,
    peer_closed,
    wait_for_any,
)
from tldrack.statusline_models import (
    StatuslineReadingStore,
    parse_statusline_context_left,
    parse_statusline_model,
    resolve_context_left,
    resolve_fallback_models,
)
from tldrack.transcript import (
    TranscriptTracker,
    configure_transcript_roots,
    json_object,
    normalize_transcript_path,
)
from tldrack.account_standing import AccountStandingStore, resolve_standing_path
from tldrack.auto_reviews import AutoReviews, AutoReviewStore
from tldrack.usage import UsageLimitsStore, parse_usage_limits, resolve_usage_path
from tldrack.images import MAX_IMAGE_BODY_BYTES, save_image
from tldrack.session_images import Prompt, SessionImages, Source, find_source, read_prompt, record_kind
from tldrack.session_names import SessionNameStore, is_generated, next_generated_name, resolve_names_path, valid_title
from tldrack.session_starts import PICK_LISTING_SECONDS, SessionStarts
from tldrack.session_topics import TOPIC_MODEL, TopicNamer, TopicResult, ask_topic, directory_names, title_label
from tldrack.topic_labels import VERDICTS as TOPIC_VERDICTS, TopicLabels, resolve_topic_labels_path
from tldrack.ws_proxy import (
    ProxySlot,
    build_upstream_request,
    is_websocket_upgrade,
    pending_buffered,
    relay,
)
from voidcraft_world_bridge.guards import (  # noqa: F401 — re-exported: tests and callers import them from here
    allowed_remote_hosts,
    host_allowed,
    host_header_hostname,
    is_loopback_origin,
    is_no_cors_browser_request,
)
from voidcraft_world_bridge.builtins import builtin_plugins
from voidcraft_world_bridge.plugins import close_plugins, load_plugins, plugin_routes
from voidcraft_world_bridge.server import BridgeHandler, bridge_block
from voidcraft_world_bridge.shape import typed

#: GET /ledger/status is recounted at most this often.
LEDGER_STATUS_TTL = 30.0

DEFAULT_PORT = int(os.environ.get("TLDRACK_PORT", "7681"))
DEFAULT_SESSION = os.environ.get("TLDRACK_SESSION", "tldrack")
# New tmux sessions start where the operator started the bridge: `cd my-project && tldrack up`.
# The project is theirs, not this package's, so the package's own location is never the answer.
DEFAULT_START_DIR = os.environ.get("TLDRACK_START_DIR") or os.getcwd()

# The server-side default, for a PLAIN BROWSER VISIT to this port. Every
# rack surface sends its own `theme=` on the URL, which wins
# (applyPreferences merges query options last) and carries the full 16-colour
# ANSI palette this dict deliberately does not duplicate — the source of truth
# is TERMINAL_THEME in ui/src/engine/terminal/terminal-render-options.ts.
# These four keys track its background/foreground/cursor/selection so a raw
# visit is not a jarringly different terminal. Editing them needs a bridge
# restart; editing the TS constant does not.
DARK_THEME = {
    "background": "#2c2c2c",
    "foreground": "#acfcd9",
    "cursor": "#ffffff",
    "selectionBackground": "#b3d7ff",
}

# --- Claude Code status ------------------------------------------------------
# States reported by Claude Code hooks (see --print-hooks). "unknown" is never
# stored — it's what GET returns for a session nobody has reported on. Nor is
# "background" reportable: it is derived (state_arbiter.py), never claimed.
VALID_STATES = ("busy", "attention", "free")
# SESSION_NAME_RE lives in snapshot.py (re-imported above) so that module needs no
# import back into main; POST /status validation below still uses it.
MAX_MESSAGE_LEN = 300
# POST /hook bodies are raw Claude Code hook payloads — Write/Edit tool_input
# carries whole file contents, so the cap is generous. Loopback-only traffic.
MAX_HOOK_BODY_BYTES = 512 * 1024
# POST /usage bodies are raw statusline stdin payloads — a few KB of model /
# rate-limit / cost fields.
MAX_USAGE_BODY_BYTES = 64 * 1024
# POST /spawn runs one `tmux new-session -d`, which returns once the pane is
# forked — a wedged-tmux backstop, not a budget for the agent inside it.
SPAWN_TIMEOUT_SECONDS = 15
#: How old the STATS page's count of Laya's calls may be.
LAYA_COUNT_SECONDS = 300
# POST /spawn's optional first message: why it is bounded, `_handle_spawn`.
SPAWN_PROMPT_MAX = 1000


def spawn_prompt_error(prompt: object, kind: str) -> str | None:
    """Why POST /spawn refuses this `prompt`, or None when it may ride. Pure."""
    if not isinstance(prompt, str) or not prompt.strip():
        return "prompt must be a non-empty string"
    if len(prompt) > SPAWN_PROMPT_MAX:
        return f"prompt is over {SPAWN_PROMPT_MAX} chars — point at a file instead"
    if "\n" in prompt or "\r" in prompt:
        return "prompt must be one line"
    if prompt.lstrip().startswith("-"):
        return "prompt must not start with '-' (the CLI would read a flag)"
    if kind not in PROMPT_KINDS:
        return f"a {kind} profile takes no prompt"
    return None


# POST /restore bodies name sessions to bring back, nothing more.
MAX_RESTORE_BODY_BYTES = 16 * 1024
# A Claude `SessionEnd` whose `reason` means the USER closed the conversation —
# the only kind that clears a session record's conversation id. Anything else
# (`other`, a signal at shutdown) leaves it, so a reboot can still resume it.
USER_ENDED_REASONS = frozenset({"prompt_input_exit", "logout"})


def user_ended(event: str, payload: dict) -> bool:
    """A SessionEnd the user closed (USER_ENDED_REASONS). A `reason` that is not a string is no reason."""
    return event == "SessionEnd" and typed(payload.get("reason"), str, None) in USER_ENDED_REASONS


# Which surface a POST /focus should steer. `world` = an embedding page's own
# view of the rack, `rack` = the popped-out agent-rack window. The DEFAULT must stay
# `world`: it is the behaviour every caller had before `target` existed, so an
# older client that omits the param keeps working unchanged.
#: LEAD verbs only the operator's page may call: behind the decision secret, as the inbox answers (decision_secret.py).
#: A lead's limits (whether it may merge, how many workers it may run: lead/runs.py), its key (lead/keys.py), and the
#: start of one: a new lead takes the operator's standing merge setting, so whoever starts it merges as they do.
OPERATOR_LEAD_VERBS = frozenset({"/lead/launch", "/lead/models", "/lead/merge-mode", "/lead/rekey", "/lead/ceiling"})
#: The plugin routes a page sends the decision secret to. From a page on another origin the operator allowed (settings.py
#: `allowed_origins`), the browser never sends such a press unless its route is here.
PLUGIN_SECRET_ROUTES = frozenset({"/plugin/laya/votes", "/plugin/devices/cloud/start", "/plugin/devices/cloud/stop"})
FOCUS_TARGETS = frozenset({"world", "rack"})
FOCUS_TARGET_DEFAULT = "world"

# Claude Code hook event → state it implies for the session.
HOOK_STATES = {
    "SessionStart": "free",
    "UserPromptSubmit": "busy",
    "PreToolUse": "busy",  # also flips attention → busy after a permission grant
    "Notification": "attention",  # permission prompt / question — see hook_state()
    "Stop": "free",
    # Fires INSTEAD of Stop when an API error ended the turn — the session or
    # weekly limit, an overload, a lapsed login (2.1.306). Without it a cut-off
    # turn reaches no hook at all; why the row then says more than `free`:
    # transcript.py `fold_stop_failure`.
    "StopFailure": "free",
    "SessionEnd": "free",
    # The permission dialog itself, the moment it opens — `Notification` only
    # says so ~6 s later. The relay prints nothing and exits 0, which is "no
    # decision", so Claude's own dialog runs exactly as it would without us.
    "PermissionRequest": "attention",
    # The task list's own events (2.1.268+, with CLAUDE_CODE_ENABLE_TODO_TOOLS:
    # profiles.py `CLAUDE_SETTINGS_ENV`). They fire inside a TaskCreate/TaskUpdate
    # call, so the session is working; their real `task_id` is what tasks.py folds.
    "TaskCreated": "busy",
    "TaskCompleted": "busy",
}

# Codex CLI hook event → state. Codex (0.160+, `hooks` stable) fires
# Claude-shaped hooks from `$CODEX_HOME/hooks.json`, so the SAME relay command
# (`hook_command`) serves both. Kept a separate table on purpose: HOOK_STATES
# generates `--print-hooks`, and a Claude settings.json must not grow events
# Claude does not have. `PermissionRequest` defaults to attention; _handle_hook
# keeps proven automatic local-tool review busy. `PostToolUse` clears manual
# approval attention once the tool finishes; `Interrupt` is Esc mid-turn.
# Pre/PostCompact and Subagent* say nothing about whether the session wants you,
# so they are not installed. They reach the bridge only from a pane-local
# app-server: owned by profiles.py `build_inner` — see the note there.
CODEX_HOOK_STATES = {
    "SessionStart": "free",
    "UserPromptSubmit": "busy",
    "PreToolUse": "busy",
    "PostToolUse": "busy",
    "PermissionRequest": "attention",
    "Stop": "free",
    "Interrupt": "free",
    "SessionEnd": "free",
}

#: Claude hooks relayed for ONE tool only, through a matcher: `PostToolUse` fires after every tool
#: call, and the bridge needs just the answer to an `AskUserQuestion` (decisions.py `ANSWER_HOOK`). Its
#: state is CODEX_HOOK_STATES' `busy` (hook_state), which is what an answered question leaves a turn in.
CLAUDE_MATCHED_HOOKS = dict([ANSWER_HOOK])

#: Which events a profile kind's hooks file must relay (profiles.hooks_status).
#: Antigravity's table, and why it never relays PreToolUse: antigravity_hooks.py.
HOOK_EVENTS_BY_KIND = {
    "claude": (*HOOK_STATES, *CLAUDE_MATCHED_HOOKS, instruction_context.EVENT),
    "codex": tuple(CODEX_HOOK_STATES),
    antigravity_hooks.KIND: tuple(antigravity_hooks.HOOK_STATES),
}

# Claude Code's idle nag ("Claude is waiting for your input") arrives as a
# Notification hook — the same event as a permission prompt, but it only means
# the turn ended and nobody has typed yet. Without this carve-out a finished
# session flips to attention ~60s after Stop and sits on "needs input" until
# the next prompt (there is no hook that clears attention on mere idleness).
IDLE_NOTIFICATION_RE = re.compile(r"waiting for your input", re.IGNORECASE)


def hook_state(event: str, payload: dict) -> str:
    """State a hook event implies, refined by the Notification message.

    Deliberately narrow: only the known idle-waiting wording downgrades to
    free. Any other Notification — permission, question, or future wording we
    don't recognize — stays attention; never silently swallow a real "needs
    you". Pure (like activity.py) so pytest covers it directly.
    """
    if event == "Notification":
        message = payload.get("message")
        if isinstance(message, str) and IDLE_NOTIFICATION_RE.search(message):
            return "free"
    return HOOK_STATES[event] if event in HOOK_STATES else CODEX_HOOK_STATES[event]


def state_after_compaction(stored: object, event: str, payload: dict, implied: str) -> str:
    """The state of a Codex session at a `SessionStart` that came of a compaction: what it was. Pure.

    Codex compacts in the middle of a turn and then fires `SessionStart` with `source: compact`, while it works on (0.180.0,
    2027-01-01: the turn's next tool call came 3 to 7 s later). Read as `free`, the row invited the typist, which put another
    session's message into a running turn. An idle `/compact` fires none until the next prompt, so a row that is `free` stays
    it. Claude's own index corrects its rows (state_arbiter.py), and nothing does that for Codex."""
    if event == "SessionStart" and payload.get("source") == "compact" and isinstance(stored, str) and stored in PROMPTED_STATES:
        return stored
    return implied


# ── Fresh sessions ──────────────────────────────────────────────────────────
# A session that just started a NEW conversation and has not been prompted yet
# reads `free` — exactly like one whose reply you already read. The rack drew
# both as ○, so a just-opened agent was lost among finished ones (2026-10-29).
# `fresh` is that difference: set by a SessionStart that opens a conversation,
# kept while the row stays `free`, and gone for good at the first turn — any
# busy / attention / background write clears it (`StatusStore` enforces that,
# so a legacy POST /status or an arbiter correction cannot leave it standing).
#
#: SessionStart `source` values that CONTINUE a conversation which already had
#: turns: `resume` (a restore, `--resume`) and `compact`. `startup` and `clear`
#: open an empty one; a Codex payload without `source` is a startup.
NOT_FRESH_SOURCES = frozenset({"resume", "compact"})


def fresh_for_event(event: str, payload: dict) -> object:
    """What a hook says about `fresh`: True for a SessionStart that opens an
    empty conversation, False for one that continues a conversation or for
    SessionEnd (the agent is gone), else KEEP. Pure."""
    if event == "SessionStart":
        return typed(payload.get("source"), str, None) not in NOT_FRESH_SOURCES
    if event == "SessionEnd":
        return False
    return KEEP


# ── Prompted sessions ───────────────────────────────────────────────────────
# `fresh` says "nobody has prompted this yet" only when SessionStart landed, so its
# absence proves nothing: a new Claude row first appears from the index, before its
# SessionStart, with `fresh` false. The LEAD watcher read that absence as a turn and
# latched every new worker `started` on sight, so a worker whose brief was never
# submitted sat `free` for an hour and its lead was never told (2026-12-02: 0
# `never_started` in 199 spawns). `prompted` is the positive fact instead: set by any
# main-thread busy, background or attention write (UserPromptSubmit is a busy one;
# an arbiter correction is Claude's own index, so it counts), carried across `free`,
# and cleared only by a SessionStart that opens a new conversation. A subagent's hook
# never sets it: one still running from before a `/clear` is not this conversation's
# turn. Served as `prompted: true` on a live row (`/snapshot`), read by lead/watcher.py.
#
#: Row states only a turn writes.
PROMPTED_STATES = frozenset({"busy", "background", "attention"})


def prompted_after(previous: dict, state: str, fresh: object) -> bool:
    """`prompted` after a main-thread write of `state` with `fresh` (KEEP or a bool). Pure."""
    return state in PROMPTED_STATES or (fresh is not True and bool(previous.get("prompted")))


# ── Subagent hooks ──────────────────────────────────────────────────────────
# A subagent's tool calls fire the SESSION's hooks — same tmux pane, same
# relay — and Claude Code marks them with `agent_id`, "present only when the
# hook fires from within a subagent… absent for the main thread" (its own hook
# schema, 2.1.301). A row's state is about the MAIN thread: is it working, is
# it done, is it asking you something. So a subagent's busy report is evidence
# that work runs and nothing more.
#
# Seen 2026-10-15: a session asked an AskUserQuestion while its
# research subagents kept fetching, and every one of their PreToolUse hooks
# repainted the row `busy`. The question waited 15 minutes behind a blue dot.


def is_subagent_hook(payload: dict) -> bool:
    """Did this hook fire inside a subagent? Pure. `agent_type` alone is NOT the
    signal: Claude also sets it on the main thread of an `--agent` session."""
    agent_id = payload.get("agent_id")
    return isinstance(agent_id, str) and bool(agent_id)


def subagent_work_state(stored: str | None) -> str | None:
    """The row's state after a subagent's busy hook, or None to leave it. Pure.

    - `attention` holds: the main thread is waiting on YOU, and a subagent's
      tool call cannot answer for you.
    - a finished turn (`free` / `background`) is `background` — the turn is
      over and work still runs, the definition of that state.
    - otherwise (`busy`, nothing stored yet) it is `busy`.
    """
    if stored == "attention":
        return None
    if stored in TURN_OVER_STATES:
        return "background"
    return "busy"


# Sentinel for StatusStore.set's model/usage params: carry the stored value
# forward. Same rationale as KEEP_ACTIVITY — the legacy POST /status path knows
# nothing about model/usage and must not wipe what a hook read from the transcript.
KEEP = object()

_V = TypeVar("_V")


def carry_on_rename(table: MutableMapping[str, _V], old: str, new: str) -> None:
    """`/rename-session`'s move of one name-keyed entry that no store owns: `old`'s goes to `new`,
    and with none, an earlier holder's left under `new` goes. Left under `old`, an entry outlives its
    row, because no kill or eviction ever names that key again (tests/test_churn_leaks.py)."""
    if old in table:
        table[new] = table.pop(old)
    else:
        table.pop(new, None)


def _session_row(session: str, entry: dict, now: float) -> dict:
    """One stored session in the `GET /status` shape, aged against `now`.

    The single owner of that shape: `StatusStore.get` and `StatusStore.list` both
    answer with it, and a field added to only one of them is a field the rack sees
    on one route and not the other.
    """
    return {
        "session": session,
        # `state`, `age_seconds`, `message`, and `asking` while a question waits for the operator (asks.py).
        **asks.row_fields(entry["state"], entry["at"], entry["message"], entry.get("ask"), now),
        "activity": entry["activity"],
        # Step progress from the agent's task-list tool calls (tasks.py).
        "tasks": task_progress(entry.get("tasks")),
        "model": entry.get("model"),
        "usage": entry.get("usage"),
        "cwd": entry.get("cwd"),
        "profile": entry.get("profile"),
        # Who wrote the state: "hook" (a hook or legacy POST /status) or
        # "index" (Claude's state arbiter) or "rollout" (a restored Codex turn).
        "state_source": entry.get("source"),
        # A new conversation nobody has prompted yet (§ Fresh sessions).
        "fresh": bool(entry.get("fresh")),
        # This conversation has run a turn (§ Prompted sessions).
        "prompted": bool(entry.get("prompted")),
        # The turn ended with the agent's own word that it has nothing for the operator (quiet_turns.py).
        "quiet": quiet_turns.shown(entry.get("quiet")),
        # Laya's turn-end verdict: is planned work still open? (open_work.py)
        **verdict_row_fields(entry.get("open_work")),
    }


# Turn tokens come from ONE process-wide counter and are never handed out twice. A per-entry
# count would restart at 0 when `StatusStore.forget` drops a name (a spawn, an ended row past
# ENDED_ROWS_MAX) and a new
# session refills it, so a judgement still in flight for the dead session could present a token
# the newcomer had just been given and land its verdict on the wrong agent.
_TURN_TOKENS = itertools.count(1)


def _open_work_fields(previous: dict, *, clear: bool) -> dict:
    """`open_work` + its `turn` token, carried forward or cleared. Clearing takes a new
    token, which is what voids a verdict still in flight (`set_open_work`)."""
    if clear:
        return {"open_work": None, "turn": next(_TURN_TOKENS), "turn_ended": None}
    return {name: previous.get(name, default) for name, default in (("open_work", None), ("turn", 0), ("turn_ended", None))}


class StatusStore:
    """In-memory per-session Claude state. Lost on restart by design — hooks
    re-report on the next event, and the frontend treats "unknown" as no-glow.
    Laya's verdict is the exception: owned by verdicts.py — see the note there."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, dict] = {}
        # Bumped on every write, so `correct` can compare-and-set: the state
        # arbiter must never overwrite a hook that landed after it looked.
        self._seq = 0
        #: Since when this store hears of turns (`turn_began`).
        self._since = time.time()
        #: Told a session's name, outside the lock, when a write starts a turn or opens a dialog
        #: (pauses.py `stirs`).
        self.on_stir: Callable[[str], object] | None = None

    def _tell_stir(self, session: str, previous: Mapping, state: str) -> None:
        if self.on_stir is not None and stirs(previous.get("state"), state):
            self.on_stir(session)

    def set(
        self,
        session: str,
        state: str,
        message: str | None,
        activity: object = KEEP_ACTIVITY,
        model: object = KEEP,
        usage: object = KEEP,
        cwd: object = KEEP,
        profile: object = KEEP,
        fold_tasks: Callable[[dict | None], dict | None] | None = None,
        open_work: object = KEEP,
        fresh: object = KEEP,
        event: str | None = None,
        reported: str | None = None,
        origin: str | None = None,
        fold_ask: Callable[[asks.Ask | None], asks.Ask | None] | None = None,
    ) -> dict:
        """Record a report; returns the previous entry ({} on first report).

        `fold_ask` maps the question that waits for the operator to the next one (asks.py `after`), under the lock as
        `fold_tasks` is. None carries it forward.

        `origin` is who wrote a `UserPromptSubmit`'s prompt (`attention.prompt_origin`): with `event`
        and `state` it moves the turn's `quiet` value (quiet_turns.py `after`).

        `activity` is a zone dict to store, None to clear, or the default
        KEEP_ACTIVITY sentinel to carry the stored one forward — legacy
        POST /status reports know nothing about activity and must not wipe it.
        `model`/`usage` follow the same keep-forward rule (KEEP sentinel): a hook
        reads them from the Claude transcript, POST /status never touches them.

        `cwd` is where CLAUDE is, as its hook JSON reports it — which follows
        `EnterWorktree` and `/cd`, while tmux's `pane_current_path` stays with
        the pane's shell. Same keep-forward rule; `None` clears it (SessionEnd:
        the shell is the truth again). `snapshot.apply_hook_cwds` is the reader.

        `profile` is the launch profile whose config dir holds the session's
        transcript — the hint `merge_snapshot` prefers over the tmux stamp.
        Same keep-forward rule and the same SessionEnd clear.

        `fold_tasks` maps the stored task state to the next one (`tasks.py`),
        applied under the lock: parallel tool calls fire their PreToolUse hooks
        concurrently, and a read-then-write outside it would lose a create.
        None carries the state forward, so neither Stop nor POST /status
        touches it.

        `open_work` is KEEP or None: None clears Laya's verdict AND voids any
        judgement still in flight for this session (a new turn began).

        `fresh` is KEEP or a bool (`fresh_for_event`), and only a `free` row
        keeps it: any other state is a turn, which ends freshness for good.
        The same write moves `prompted` (`prompted_after`).
        """
        with self._lock:
            previous = self._sessions.get(session, {})
            tasks = previous.get("tasks")
            was_fresh = previous.get("fresh", False) if fresh is KEEP else bool(fresh)
            self._sessions[session] = {
                "state": state,
                "message": message,
                "activity": previous.get("activity") if activity is KEEP_ACTIVITY else activity,
                "model": previous.get("model") if model is KEEP else model,
                "usage": previous.get("usage") if usage is KEEP else usage,
                "cwd": previous.get("cwd") if cwd is KEEP else cwd,
                "cwd_at": previous.get("cwd_at") if cwd is KEEP else time.time(),
                "profile": previous.get("profile") if profile is KEEP else profile,
                "tasks": tasks if fold_tasks is None else fold_tasks(tasks),
                "fresh": state == "free" and was_fresh,
                "prompted": prompted_after(previous, state, fresh),
                "quiet": quiet_turns.after(previous.get("quiet"), event, state, origin),
                # A background task that reports back goes on with the turn that started it (`turn_began`).
                "began": time.time() if event == "UserPromptSubmit" and origin != "task" else previous.get("began"),
                "ask": previous.get("ask") if fold_ask is None else fold_ask(previous.get("ask")),
                **_open_work_fields(previous, clear=open_work is None),
                "at": time.monotonic(),
                **self._stamp_locked("hook"),
            }
            entry = self._sessions[session]
            entry["reason"] = (
                hook_reason(event, reported or state, state) if event else f"A status report set the session to {state}."
            )
            if event:
                entry["hook"] = (event, reported or state, entry["wall_at"])
        self._tell_stir(session, previous, state)
        return previous

    def note_subagent_work(
        self,
        session: str,
        activity: object,
        model: object = KEEP,
        usage: object = KEEP,
    ) -> tuple[dict, str] | None:
        """Record a SUBAGENT's busy hook; returns `(previous, new_state)`, or
        None when the row's state was left alone (`subagent_work_state`).

        The decision runs under the lock, so a Notification landing beside a
        subagent's tool call can never be overwritten by it. What a subagent
        hook may move is what belongs to the whole session — model and usage,
        read off the MAIN transcript (a subagent's own is the separate
        `agent_transcript_path`) — and, on a busy row, the activity. Never:

        - `cwd` — a worktree-isolated subagent reports ITS checkout;
        - `tasks` — a subagent's task list is its own;
        - `wall_at` — the arbiter's "a hook is newer than the index" clock
          (state_arbiter.py rule 2). A subagent's hook says nothing about the
          main thread, so it must not out-date Claude's own index — which is
          what lets the index's `waiting` through while subagents keep working.
          A row a subagent creates gets 0, so the index always outranks it.
        """
        with self._lock:
            previous = self._sessions.get(session, {})
            state = subagent_work_state(previous.get("state"))
            if state is None:
                # Model/usage are not part of the state, so they move without a
                # stamp: `at` is an attention row's blocked duration (notify.py's
                # grace window), and `seq` would void an arbiter read for nothing.
                if model is not KEEP:
                    previous["model"] = model
                if usage is not KEEP:
                    previous["usage"] = usage
                return None
            wall_at = previous.get("wall_at", 0.0)
            self._sessions[session] = {
                "message": None,
                "cwd": None,
                "profile": None,
                "tasks": None,
                **previous,
                "state": state,
                # A subagent runs inside a turn, so the conversation has had one.
                "fresh": False,
                "activity": activity if state == "busy" and activity is not KEEP_ACTIVITY else previous.get("activity"),
                "model": previous.get("model") if model is KEEP else model,
                "usage": previous.get("usage") if usage is KEEP else usage,
                "at": time.monotonic(),
                **self._stamp_locked("hook"),
                "wall_at": wall_at,
                "reason": "A subagent reported work during this turn.",
            }
            return previous, state

    def correct(
        self,
        session: str,
        expect_seq: int | None,
        state: str,
        message: str | None,
        activity: object = KEEP_ACTIVITY,
        reason: str = "The session index corrected the state.",
    ) -> dict | None:
        """Write a state the ARBITER derived, only if nothing wrote since it
        looked (`expect_seq` is the `seq` it read, None for "no entry").

        Returns the previous entry ({} if none), or None when the CAS lost — a
        hook landed in between, and a hook that recent is the better witness.
        Everything but state/message/activity carries forward: the arbiter knows
        nothing about models, usage, cwd or profile.
        """
        with self._lock:
            current = self._sessions.get(session)
            if (current["seq"] if current else None) != expect_seq:
                return None
            previous = current or {}
            self._sessions[session] = {
                **previous,
                "state": state,
                "message": message,
                "activity": previous.get("activity") if activity is KEEP_ACTIVITY else activity,
                # A busy the hooks missed is still a new turn.
                **_open_work_fields(previous, clear=state == "busy"),
                "fresh": state == "free" and previous.get("fresh", False),
                "prompted": prompted_after(previous, state, KEEP),
                "quiet": quiet_turns.after(previous.get("quiet"), None, state),
                "began": time.time() if state == "busy" and previous.get("state") != "busy" else previous.get("began"),
                # A turn the hooks missed was started by a prompt they missed, which is what ends a closing's question.
                "ask": None if state == "busy" and previous.get("state") != "busy" else previous.get("ask"),
                "at": time.monotonic(),
                **self._stamp_locked("index"),
                "reason": reason,
            }
        self._tell_stir(session, previous, state)
        return previous

    def restore_codex(self, session: str, profile: str, verdict: dict, pane: dict) -> bool:
        """Install the verified idle row and its verdict together. Any hook during the read wins."""
        with self._lock:
            if session in self._sessions:
                return False
            self._sessions[session] = {
                "state": "free",
                "message": None,
                "activity": None,
                "profile": profile,
                "codex_owner": codex_owner(pane),
                "prompted": True,
                "open_work": verdict,
                "turn": next(_TURN_TOKENS),
                "at": time.monotonic(),
                **self._stamp_locked("rollout"),
                "wall_at": 0.0,  # any live index report outranks a pre-restart Stop
            }
            return True

    def turn_began(self, session: str) -> float:
        """When the session's newest turn began, by the wall clock. One this store never heard begin (a restart came
        between) counts from the store's own start: never too early, so nothing later is taken for older work."""
        with self._lock:
            return self._sessions.get(session, {}).get("began") or self._since

    def ask_of(self, session: str) -> asks.Ask | None:
        with self._lock:
            return self._sessions.get(session, {}).get("ask")

    def settle_closing_ask(self, session: str, settled: Iterable[asks.Settled]) -> None:
        """The operator settled these decisions of the session in the inbox (asks.py § ANSWERED IN THE INBOX)."""
        with self._lock:
            entry = self._sessions.get(session)
            if entry is not None:
                entry["ask"] = asks.inbox_settled(entry.get("ask"), settled)

    def set_closing_ask(self, session: str, at: float, said: float) -> None:
        """The turn-over row a restart lost and the index rebuilt had ended on a question (`recover_turn_end`)."""
        with self._lock:
            entry = self._sessions.get(session)
            if entry is not None and entry["state"] in TURN_OVER_STATES and entry.get("ask") is None:
                entry["ask"] = asks.Ask(asks.CLOSING, at, said=said)

    def restore_codex_ask(self, session: str, profile: str, found: asks.CodexAsk, pane: dict) -> bool:
        """Install the row of a Codex session whose rollout left a question open, or lay it on the row its verdict restored.
        Any hook during the read wins, as in `restore_codex`."""
        with self._lock:
            entry = self._sessions.get(session)
            if entry is not None:
                if entry["source"] != "rollout" or found.running or entry.get("ask") is not None:
                    return False
                entry["ask"] = found.ask
                return True
            self._sessions[session] = {
                "state": "busy" if found.running else "free",
                "message": None,
                "activity": None,
                "profile": profile,
                "codex_owner": codex_owner(pane),
                "prompted": True,
                "ask": found.ask,
                "turn": next(_TURN_TOKENS),
                "at": time.monotonic(),
                **self._stamp_locked("rollout"),
                "wall_at": 0.0,
            }
            return True

    def tool_asks(self) -> list[str]:
        with self._lock:
            return [name for name, entry in self._sessions.items() if (ask := entry.get("ask")) and ask.by == asks.TOOL]

    def see_title(self, session: str, title: object) -> bool:
        """A pane's title, read for the question it may no longer show (asks.py `seen_title`). True when that ended the ask."""
        with self._lock:
            entry = self._sessions.get(session)
            ask = entry.get("ask") if entry is not None else None
            if entry is None or ask is None:
                return False
            entry["ask"] = asks.seen_title(ask, title)
            return entry["ask"] is None

    def drop_reused_codex(self, panes: dict) -> list[str]:
        """A live name changed owners without a hook or a bridge spawn."""
        with self._lock:
            reused = [
                name
                for name, entry in self._sessions.items()
                if "codex_owner" in entry and name in panes and entry["codex_owner"] != codex_owner(panes[name])
            ]
            for name in reused:
                del self._sessions[name]
            return reused

    def declare_quiet(self, session: str) -> str | None:
        """The agent's word that its running turn has nothing for the operator: None once the turn is
        declared, else the refusal's code (quiet_turns.py `declare`). A session with no entry has no
        turn the bridge saw start, which is refused like the operator's own."""
        with self._lock:
            entry = self._sessions.get(session)
            value, refusal = quiet_turns.declare(entry.get("quiet") if entry is not None else None)
            if entry is not None and refusal is None:
                entry["quiet"] = value
            return refusal

    def begin_open_work(self, session: str, ended_at: float | None = None) -> int | None:
        """Open a judgement for the turn that just ended: clears the old verdict and
        returns the token `set_open_work` must present. None for an unknown session. `ended_at`: when it ended, for one
        that ended before this bridge heard of it."""
        with self._lock:
            entry = self._sessions.get(session)
            if entry is None:
                return None
            entry.update(_open_work_fields(entry, clear=True))
            entry["turn_ended"] = time.time() if ended_at is None else ended_at
            return entry["turn"]

    def turn_ended(self, session: str, token: int) -> float | None:
        """When the turn of this token ended, while the row still holds it."""
        with self._lock:
            entry = self._sessions.get(session)
            return entry.get("turn_ended") if entry is not None and entry.get("turn") == token else None

    def latest_turn(self, session: str) -> tuple[float | None, bool | None]:
        """When the session's latest turn ended, and whether the row draws the ⚠️ for it, by Laya or by the operator's label. None:
        nothing judged it (fixes/finish.py § THE WARNING). No time: it runs, or this bridge cannot say. A verdict says when the
        turn it judged ended, so one that a restart brought back says the same."""
        with self._lock:
            entry = self._sessions.get(session)
            if entry is None or entry["state"] == "busy":
                return None, None
            verdict = entry.get("open_work")
            ended = (verdict or {}).get("ended_at", entry.get("turn_ended"))
            return ended, cast("bool | None", verdict_row_fields(verdict)["open_work"])

    def set_open_work(self, session: str, token: int, verdict: dict) -> bool:
        """Land a verdict, compare-and-set on the turn token — False when a newer
        turn (or a dismiss) began while Laya was thinking, or the row is busy."""
        with self._lock:
            entry = self._sessions.get(session)
            if entry is None or entry.get("turn") != token or entry["state"] == "busy":
                return False
            entry["open_work"] = verdict
            return True

    def holds_open_work(self, session: str, token: int) -> bool:
        """True while the verdict landed on `token` is still on the row: no new turn, busy,
        dismiss, kill or rename since. `OpenWorkReactions.landed` asks it under its own lock."""
        with self._lock:
            entry = self._sessions.get(session)
            return entry is not None and entry.get("turn") == token and entry.get("open_work") is not None

    def dismiss_open_work(self, session: str) -> dict | None:
        """The operator cleared the ⚠️: the verdict it took off the row (the grade's subject), or None
        when there was none. Until the next turn end."""
        with self._lock:
            entry = self._sessions.get(session)
            if entry is None or entry.get("open_work") is None:
                return None
            verdict = entry["open_work"]
            entry.update(_open_work_fields(entry, clear=True))
            return verdict

    def open_work_verdict(self, session: str) -> dict | None:
        """A copy of the verdict on the row, or None."""
        with self._lock:
            entry = self._sessions.get(session)
            verdict = entry.get("open_work") if entry is not None else None
            return dict(verdict) if verdict else None

    def mark_open_work_graded(self, session: str, decision_id: str) -> bool:
        """The operator answered the ⚠️ still on the row (✓ STILL OPEN). Compare-and-set on the verdict's
        own `decision_id`: a newer turn's verdict is not the one that was graded."""
        with self._lock:
            entry = self._sessions.get(session)
            verdict = entry.get("open_work") if entry is not None else None
            if not verdict or verdict.get("decision_id") != decision_id:
                return False
            entry["open_work"] = {**verdict, "graded": True}
            return True

    def label_open_work(self, decision_id: str, label: dict | None) -> list[str]:
        """The operator labelled the text of `decision_id` elsewhere (open_work.py § The operator's label):
        every row whose verdict IS that decision takes `label` as its `operator`, which also grades it
        (`graded_open_work`). None takes the label back, and a ✓ STILL OPEN's `graded` with it: that grade
        was a label too, and none stands now. Compare-and-set on the decision id, so a newer turn's verdict
        is never repainted. Returns the sessions whose verdict changed."""
        changed = []
        with self._lock:
            for session, entry in self._sessions.items():
                verdict = entry.get("open_work")
                if not verdict or verdict.get("decision_id") != decision_id:
                    continue
                relabelled = {key: value for key, value in verdict.items() if key not in ("operator", "graded")}
                if label is not None:
                    relabelled["operator"] = dict(label)
                if relabelled != verdict:
                    entry["open_work"] = relabelled
                    changed.append(session)
        return changed

    def mark_answer_read(self, session: str) -> tuple[bool, bool]:
        """The operator opened the pane of a turn-over row (open_work.py § An answer to read): stamp its verdict
        `read`, so `answer_to_read` drops and the ✅ stays. `(stamped, shown)`: whether the verdict was unread,
        and whether it drew a 📖 (the 📖 rule, an operator's READ label included, is `verdict_row_fields`'s
        alone). Any unread verdict is stamped, 📖 or not: a READ label given after the pane was opened asks for
        a read the operator already gave."""
        with self._lock:
            entry = self._sessions.get(session)
            verdict = entry.get("open_work") if entry is not None else None
            if not verdict or verdict.get("read") is True:
                return False, False
            entry["open_work"] = {**verdict, "read": True}
            return True, bool(verdict_row_fields(verdict)["answer_to_read"])

    def open_work_states(self) -> dict[str, str]:
        """session → the hash of the state its verdict judged, for every row that carries one (open_work.py `study_held`)."""
        with self._lock:
            return {
                session: sha
                for session, entry in self._sessions.items()
                if isinstance(sha := (entry.get("open_work") or {}).get("state_sha"), str)
            }

    def graded_open_work(self) -> frozenset[str]:
        """The sessions whose ⚠️ the operator already answered, by ✓ or by a label given elsewhere (open_work.py
        § The operator's label): the snapshot's `open_work_graded`."""
        with self._lock:
            return frozenset(
                session
                for session, entry in self._sessions.items()
                if (verdict := entry.get("open_work") or {}).get("graded") or verdict.get("operator")
            )

    def labelled_open_work(self) -> frozenset[str]:
        """The sessions whose mark is the operator's label, not Laya's band: the snapshot's `open_work_labelled`.
        (A `frozenset`, as `graded_open_work`: inside this class `set` names the method.)"""
        with self._lock:
            return frozenset(
                session for session, entry in self._sessions.items() if (entry.get("open_work") or {}).get("operator")
            )

    def void_open_work(self, session: str) -> None:
        """The session is gone (`/kill-session`): clear its verdict and void any judgement
        still in flight, so nothing lands — or is reported shown — on the dead row."""
        with self._lock:
            entry = self._sessions.get(session)
            if entry is not None:
                entry.update(_open_work_fields(entry, clear=True))

    def state_report(self, session: str) -> dict:
        with self._lock:
            entry = self._sessions.get(session)
            return {k: entry.get(k) for k in ("state", "reason", "hook", "source", "wall_at", "updated")} if entry else {}

    def versions(self) -> dict[str, dict]:
        """session → {state, seq, wall_at}: what the arbiter compares against."""
        with self._lock:
            return {
                session: {"state": entry["state"], "seq": entry["seq"], "wall_at": entry["wall_at"]}
                for session, entry in self._sessions.items()
            }

    def _stamp_locked(self, source: str) -> dict:
        """The write's sequence number, wall-clock time and source. `at` stays
        monotonic (ages are differences); `wall_at` is compared with Claude's
        own epoch timestamps, so it has to be the wall clock."""
        self._seq += 1
        now = time.time()
        return {"seq": self._seq, "wall_at": now, "updated": now, "source": source}

    def get(self, session: str) -> dict:
        with self._lock:
            entry = self._sessions.get(session)
        if entry is None:
            return {
                "session": session,
                "state": "unknown",
                "age_seconds": None,
                "message": None,
                "activity": None,
                "tasks": None,
                "model": None,
                "usage": None,
                "cwd": None,
                "profile": None,
                "state_source": None,
                "asking": None,
                "fresh": False,
                "prompted": False,
                **verdict_row_fields(None),
            }
        return _session_row(session, entry, time.monotonic())

    def rename(self, old: str, new: str) -> bool:
        """Move a session's reported state onto a new name; True if there was one.

        MANDATORY after `tmux rename-session`, not a nicety. `merge_snapshot`
        union-merges tmux with this store, and a store row with no matching tmux
        session comes back `live: False` — which the agent rack renders as a
        dimmed `— session gone —` row. Leave the old key behind and the renamed
        session haunts the rack as a permanent ghost until the bridge restarts.

        The new name wins if something is already stored under it: the rename
        already happened in tmux, so that entry describes a session that no
        longer exists under that name.
        """
        with self._lock:
            entry = self._sessions.pop(old, None)
            if entry is None:
                return False
            self._sessions[new] = entry
            return True

    def drop_older_cwds(self, panes: Mapping[str, Mapping]) -> None:
        """Forget where a session is said to be when that was said before the live session of its name was made. A name that is used
        again outside /spawn (`tmux new`, a ttyd URL) else works where its last occupant did, and may read that one's project
        (project_map/access.py). tmux counts whole seconds, so what was said within the same second is not believed either: the
        next hook says it again."""
        with self._lock:
            for session, pane in panes.items():
                entry, made = self._sessions.get(session), pane.get("created_at")
                if entry is not None and made is not None and entry.get("cwd") and (entry.get("cwd_at") or 0) < made + 1:
                    entry["cwd"] = None

    def forget(self, session: str) -> bool:
        """Drop a session's reported state; True if there was any. Called by `forget_reported`
        (a spawn, an ended row past `ENDED_ROWS_MAX`) and a respawn."""
        with self._lock:
            return self._sessions.pop(session, None) is not None

    def list(self) -> list[dict]:
        """Thread-safe snapshot of every reported session (`GET /status` shape each)."""
        with self._lock:
            entries = [(session, entry.copy()) for session, entry in self._sessions.items()]
        now = time.monotonic()  # after the copy, so age_seconds can't go negative
        return [_session_row(session, entry, now) for session, entry in entries]


# How many ended sessions keep their last reported row. An ended session's row is kept ON PURPOSE:
# it lists as a store-only row (`live: false`, snapshot.py `merge_snapshot`) so the rack can still
# show what it last said, and its name stays claimed (session_names.py `next_generated_name`). Kept
# for every session ever ended, the store grew without end: every /events frame carried them all,
# and after MAX_GENERATED ended `vc-N` rows `+ NEW` had no name left. Not the undo list's bound
# (closed_sessions.py `CLOSED_MAX`, and its age): that list is what can be reopened, this is what is
# still drawn, and neither waits for the other.
ENDED_ROWS_MAX = 50


class EndedRows:
    """The names whose session ended while this bridge ran, oldest end first; `mark` returns the
    ones pushed past ENDED_ROWS_MAX, whose rows the caller then forgets. In memory, like the
    StatusStore it bounds: a bridge restart starts both empty, so nothing ended before it is held."""

    def __init__(self, limit: int = ENDED_ROWS_MAX) -> None:
        self._limit = limit
        self._lock = threading.Lock()
        self._names: collections.OrderedDict[str, None] = collections.OrderedDict()

    def mark(self, session: str) -> list[str]:
        """`session` ended now (again, if it was held: it moves to the newest end)."""
        with self._lock:
            self._names.pop(session, None)
            self._names[session] = None
            evicted = []
            while len(self._names) > self._limit:
                evicted.append(self._names.popitem(last=False)[0])
            return evicted

    def drop(self, session: str) -> None:
        """The name holds a session again (a spawn, a respawn): it is not an ended row any more."""
        with self._lock:
            self._names.pop(session, None)


# The Host guard is owned by voidcraft_world_bridge/guards.py — see the note there.
# Which pages are answered: owned by tldrack/page_origins.py — see the note there.
origin_allowed = page_origins.origin_served


# Which plugins mount, and from where: owned by tldrack/plugin_sources.py — see the note there.
PLUGINS_ENV = plugin_sources.PLUGINS_ENV
PLUGINS_FILE = plugin_sources.PLUGINS_FILE


def plugins_config_path() -> Path:
    return paths.config_file(PLUGINS_FILE)


class ShutdownControl:
    """Shared kill switch between the status-server thread and the main thread.

    POST /shutdown calls trigger() from a handler thread; the main thread is
    blocked either on ttyd.wait() (full mode — terminating the child unblocks
    it) or on event.wait() (status-only mode). `requested` lets main exit 0 on
    a deliberate shutdown instead of mirroring ttyd's signal exit code.
    """

    def __init__(self, mode: str) -> None:
        self.event = threading.Event()
        self.requested = False
        #: Set by `trigger_restart`: the exit that follows ends in `restart_in_place`, not in an exit.
        self.restart = False
        self.ttyd_proc: subprocess.Popen | None = None
        self.mode = mode
        self.external_ttyd_pid: int | None = None

    def trigger(self) -> None:
        self.requested = True
        if self.ttyd_proc is not None:
            self.ttyd_proc.terminate()
        self.event.set()

    def trigger_restart(self) -> bool:
        """Stop the way `/shutdown` does, then come back as the code on disk. False in status-only
        mode, where the ttyd is somebody else's: stopping it to restart would take a terminal
        server this bridge did not start."""
        if self.mode != "full":
            return False
        self.restart = True
        self.trigger()
        return True


def restart_in_place(control: ShutdownControl) -> None:
    """The last step of an exit that `trigger_restart` asked for: become the code on disk.

    Registered with `atexit` BEFORE anything else this process registers, so it runs after all of
    it: by now ttyd has exited, the plugins are closed and the socket directory is gone, exactly
    as on a `/shutdown`. Then the same pid re-executes its own command line. Why in place and not
    exit-and-be-restarted: owned by update.py — see the note there. Listening sockets are not
    inherited across exec, so the new process binds its ports like any first start."""
    if not control.restart:
        return
    click.echo("tldrack: restarting in place to run the code on disk")
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, restart_argv(sys.executable, sys.orig_argv))


def build_status_handler(
    store: StatusStore,
    icon_store: SessionIconStore,
    model_store: SessionModelStore,
    default_session: str,
    bridge_info: dict,
    control: ShutdownControl,
    plugins: dict[str, object] | None = None,
    *,
    start_dir: str | None = None,
    profiles: ProfileRegistry | None = None,
    records: SessionRecordStore | None = None,
    closed: ClosedSessionStore | None = None,
    freshness: FreshnessMonitor | None = None,
    usage_limits: UsageLimitsStore | None = None,
    standing: AccountStandingStore | None = None,
    auto_names: SessionNameStore | None = None,
    permissions: PermissionLedger | None = None,
    pane_sessions: PaneSessionCache | None = None,
    stars: SessionStarStore | None = None,
    pauses: SessionPauseStore | None = None,
    scheduled: ScheduledPromptStore | None = None,
    missions: MissionStore | None = None,
    costs: SessionCostStore | None = None,
    decisions: DecisionLedger | None = None,
    judge_worker: bool = False,
    ledger: LedgerScheduler | None = None,
    activity_log: ActivityLog | None = None,
    topic_ask: Callable[[str, list[str], list[str]], TopicResult] | None = None,
    verdicts: SessionVerdictStore | None = None,
    work_trees: SessionWorkTreeStore | None = None,
    rack_metrics: RackMetrics | None = None,
    rack_stats: RackStats | None = None,
    load_sampler: LoadSampler | None = None,
    next_step_paths: tuple[Path, Path] | None = None,
    next_step_chat: next_step_mod.Chat | None = None,
    loops: OpenLoops | None = None,
    signal_worker: bool = False,
    rack_db: RackDb | None = None,
    decision_secret: DecisionSecret | None = None,
    topic_labels: TopicLabels | None = None,
    settings: Settings | None = None,
    find_ui: Callable[[], Path | None] | None = None,
    features: FeatureSwitches | None = None,
    updater: update_mod.Updater | None = None,
    plans: PlanStore | None = None,
    script_runs: ScriptRuns | None = None,
    review_setup: Callable[[], ReviewSetup] | None = None,
    lesson_reader: Callable[[ReflectionRack], Reader] | None = None,
    tree_use: TreeUse | None = None,
    plugin_changes: ChangeRelay | None = None,
    setting_offers: SettingOffers | None = None,
) -> type[BridgeHandler]:
    # `setting_offers` (settings_catalogue.py) holds the settings the plugins offered as they were made.
    # `tree_use` (tree_use.py) and `plugin_changes` (events.py `ChangeRelay`) are what the plugins were handed before this
    # handler existed: bound below to what it knows.
    # `lesson_reader` makes what reads a finished run (lessons/session.py), from what this handler gives it; absent, a press
    # ends as `no_session`, so a test-built handler starts none.
    # `review_setup` (reviewer.py) is what this bridge reviews with; absent, it has no client, so a test-built handler
    # answers `unavailable` and never starts one.
    # `plans` (plans.py) is the mirror of every plan the CLI pushed; absent, the plan routes answer 503,
    # so a test-built handler never writes the operator's state directory.
    # `features` (features.py) is what the operator switched off on the Settings page. Absent, it is
    # read from the config role, which a test's own empty directories make "everything on".
    switches: FeatureSwitches = features if features is not None else FeatureSwitches()
    # `script_runs` (rack_script/script_runs.py) is the script runner's access and its recent runs. Absent, the
    # production access: the rack's `script_runner` switch, then whether the session leads, both read at every
    # ask (rack_script/access.py). A test's own empty config directory makes that switch off.
    runs: ScriptRuns = (
        script_runs
        if script_runs is not None
        else ScriptRuns(
            RunnerSwitch(
                lambda: switches.on(SCRIPT_RUNNER),
                lambda session: lead_service is not None and lead_service.is_lead(session),
            )
        )
    )
    # `updater` (update.py) is the checkout's self-update; absent, `/update` answers 503, so a
    # test-built handler never runs git or npm in the tree the tests run from.
    # `settings` (settings.py) is what the operator turned on; absent, every optional part is off and
    # only this bridge's own pages are answered. `find_ui` finds the built rack page served at `/`
    # (ui_static.py), asked per request so a build that lands after startup is served without a
    # restart; absent, there is no page.
    settings = settings if settings is not None else Settings()
    # `topic_labels` (topic_labels.py) is the name-label log: absent (a test that gives none),
    # nothing is recorded and /topic-labels answers 503.
    # `rack_db` (rack_db.py) turns on the decision inbox and the LEAD launch (lead/); absent, their
    # routes answer 503 and no row grows `lead`/`worker`, so a test-built handler never touches a real
    # operator store. `decision_secret` is minted here when not given (decision_secret.py owns why).
    # `next_step_paths` = (state file, log file) turns the suggested next step on
    # (next_step.py); absent, the bridge has no suggester and the routes 503, so a
    # test-built handler never writes the operator's real log. `next_step_chat`
    # stands in for Ollama in tests.
    # `start_dir` is where POST /spawn opens a session — the same directory
    # ttyd's attach-or-create uses — and `profiles` is the launch-profile
    # registry (profiles.py). Both default to absent so a handler built
    # without them is the pre-profile bridge exactly: no `profiles` key on
    # /snapshot, and POST /spawn answers 503. `records` (session_records.py)
    # is the same: absent → no `restorable` key, and the restore routes 503.
    # `closed` (closed_sessions.py) too: absent → no `closed` key, and
    # GET /closed + POST /reopen answer 503.
    # One tracker per server: tails each session's Claude transcript incrementally
    # to surface the running model + cumulative token usage on POST /hook.
    transcripts = TranscriptTracker()

    def prompt_look(session: str) -> Prompt | None:
        """What `session`'s pane shows of its prompt's pictures: owned by session_images.py § A DRAFT
        TAKEN OUT — see the note there. The CLI is the one `image_source` reads the record of."""
        record = records.get(session) if records is not None else None
        kind = "claude" if transcripts.paths().get(session) is not None else record_kind(record, profiles)
        return read_prompt(kind, lambda: capture_pane(session))

    # Which picture is `[Image #N]` in each session's prompts, and the uploads not sent yet
    # (session_images.py). In memory: the index is rebuilt from the record on the next read.
    prompt_images = SessionImages(look=prompt_look)

    def image_source(session: str) -> Source | None:
        """The record whose pictures `session` shows: owned by session_images.py (`SessionImages.source`)
        — see the note there. Never a path from the request."""
        record = records.get(session) if records is not None else None
        return prompt_images.source(session, transcripts.paths().get(session), record, profiles)

    # pane → session for the `http` hook relay (hook_http_entry).
    pane_sessions = pane_sessions if pane_sessions is not None else PaneSessionCache()
    # Advertised once at build time — routes() is static per plugin. Only added
    # to /snapshot when non-empty so a plugin-less bridge stays byte-identical.
    advertised_plugins = plugin_routes(plugins)
    # Account usage limits (POST /usage). The production path passes a
    # PERSISTED store (usage.py owns why); a test-built handler keeps one in
    # memory. SSE clients (GET /events) and the transition ring buffer
    # (GET /activity) are in-memory, per-server.
    usage_limits = usage_limits if usage_limits is not None else UsageLimitsStore()
    # Which accounts cannot run a turn at all (account_standing.py). Persisted on the production
    # path for the usage store's reason; a test-built handler keeps it in memory.
    account_standing = standing if standing is not None else AccountStandingStore()
    # The running model as the STATUSLINE reports it — the only source that
    # knows it before the session's first reply exists. Rides in on the same
    # POST /usage payload as the rate limits; see statusline_models.py.
    statusline_models = StatuslineReadingStore()
    # Context left (0–100) per Claude session, off the same payload — served as
    # each row's `context_left`. statusline.py owns the formula.
    statusline_contexts = StatuslineReadingStore()
    broker = EventBroker()
    # A domain is advertised by the change that makes its last writer call `changed` (events.py): so far `plans` alone. `lead`
    # is told of and never advertised: owned by lead/shown.py — see the note there.
    change_hints = ChangeHints(broker)
    auto_reviews: AutoReviews | None = None  # made below; a hint can come before that

    def domain_changed(domain: str) -> None:
        """`ChangeHints.changed` of a domain that the automatic reviews listen to: a pull request may be there now."""
        change_hints.changed(domain)
        if auto_reviews is not None:
            auto_reviews.heard(domain)

    lead_changed = partial(domain_changed, "lead")
    if rack_db is not None:
        rack_db.watch(lead_shown.triggers, lead_changed)
    if plans is not None:

        def plans_changed() -> None:
            change_hints.changed("plans")
            # `/lead/state` names the plan of each run and the plan step of each run step (lead/plan_link.py).
            lead_changed()

        plans.watch(plans_changed)
        change_hints.advertise("plans")
    if plugin_changes is not None:
        plugin_changes.bind(domain_changed)
    transitions = TransitionLog()
    ledger_status_cache: dict[str, object] = {}
    # The rack search's folded live-transcript tails (ledger/rack_search.py owns why).
    rack_tails = LiveTails()
    # Which browser surfaces are on screen (POST /presence). The one
    # thing the bridge cannot observe for itself — see presence.py — and what
    # lets a native client offer "jump to where this session already is".
    presence = PresenceStore()
    # The attention telemetry (rack_metrics.py § Attention signals): every interruption the bridge
    # raises and every one the policy holds back, written off the hook path.
    signals = SignalQueue(rack_metrics, records.get if records is not None else (lambda _: None), worker=signal_worker)
    # Who has heard where a finding goes (`_handle_hook`, `finding_context`).
    finding_cues = OncePerConversation()
    # Who has heard of `tldrack tell` (`_handle_hook`, `tell_context`).
    tell_cues = OncePerConversation()
    # Busy rows that are circling or silent (stuck.py). Evaluated at snapshot time.
    stuck = StuckDetector(on_flagged=lambda session, kind: signals.put("stuck_flagged", session, kind))
    # When each row's newest verdict landed (wall s): the digest's "done since the last one".
    verdict_landed: dict[str, float] = {}
    # Which linked worktree holds a path, read off git's files behind a short cache (work_trees.py).
    tree_resolver = TreeResolver()

    def pull_request_view(path: str) -> dict | None:
        """What the worktree at `path` owes a pull request, from the mounted worktree plugin, asked in process."""
        view = getattr(capability("worktree"), "pull_request_view", None)
        try:
            return view(path) if callable(view) else None
        except Exception:  # noqa: BLE001 — a plugin bug is an agent not asked, never a hook without its state
            return None

    def worked_pulls(watch: bool) -> list[dict]:
        """The pull requests the worktree plugin knows (its `worked_pulls`), asked in process. What it raises is the caller's."""
        worked = getattr(capability("worktree"), "worked_pulls", None)
        return worked(watch=watch) if callable(worked) else []

    def runs_no_playbook_step(session: str) -> bool:
        """By tmux's stamp, and False when tmux cannot be read (pr_ask.py § WHEN IT ASKS)."""
        panes = read_tmux_sessions()
        return panes is not None and (panes.get(session, {}).get("lineage") or {}).get("purpose") != "playbook"

    # Which agents have been asked to open their pull request (pr_ask.py).
    pr_asks = pr_ask.PrAsks(pull_request_view, plain=runs_no_playbook_step)

    def works_in(session: str, cwd: object) -> str | None:
        """The linked worktree a session works in now, as its row says it (work_trees.py § WHAT WINS ON THE ROW)."""
        tree = row_field(cwd, work_trees.get(session) if work_trees is not None else None, tree_resolver)
        return tree["path"] if tree is not None else None

    def served_worktree_repos_now() -> tuple[str, ...] | None:
        """The mounted worktree plugin's repositories, asked in process (doctor.py `worktree_repos_check`)."""
        worktree = capability("worktree")
        handle_get = getattr(worktree, "handle_get", None)
        if not callable(handle_get):
            return None
        try:
            status, body = handle_get("/repos", {})[:2]
        except Exception:  # noqa: BLE001 — a plugin bug is a missing doctor line, never a 500
            return None
        return doctor_mod.served_worktree_repos(body) if status == 200 else None

    def capability(name: str) -> object | None:
        """The mounted plugin that provides `name` (`laya`: turn-end verdicts; `worktree`: checkouts),
        or None. Every optional part asks here, once per use: a bridge without the plugin has the
        feature off, and nothing in this file assumes one is there."""
        return StatusHandler.plugins.get(name) if StatusHandler.plugins else None

    def lineage_rows() -> list[dict]:
        """Every live session with its state and lineage: tmux's stamps beside the store's states."""
        states = {row["session"]: row["state"] for row in store.list()}
        return [
            {"session": name, "live": True, "state": states.get(name), "lineage": pane.get("lineage")}
            for name, pane in list_tmux_sessions().items()
        ]

    def children_now(rows: list[dict] | None = None) -> dict[str, int]:
        """session → unfinished live descendants (attention.py § 1). `rows` reuses a snapshot's
        merged rows when the caller has them."""
        return running_descendants(lineage_rows() if rows is None else rows)

    def seen_at_pause(session: str) -> list[str]:
        """The sessions whose ask a pause of `session` answers (pauses.py § WHAT A PAUSE NEVER HIDES)."""
        rows = lineage_rows()
        family = [row for row in rows if row["session"] == session] + list(next_step_mod.descendants(rows).get(session, []))
        return [row["session"] for row in family if row["state"] != "busy"]

    if pauses is not None:
        store.on_stir = pauses.note_stir

    def stuck_of(row: dict, inputs: dict[str, tuple[int, float]] | None = None) -> dict | None:
        return stuck.evaluate(row["session"], row.get("state"), transcripts.tool_events(row["session"]), inputs=inputs)

    def push_labels() -> dict[str, str]:
        """session → the name a phone push prints for it; the tmux name stands for any other. Never a placeholder,
        which is a prompt's first words (session_names.py `named_labels`), and never a name that reads like it holds
        a credential: a push leaves this machine for a server anyone may read who knows the topic (notify.py § WHAT
        MAY GO)."""
        named = auto_names.named_labels() if auto_names is not None else {}
        return {name: label for name, label in named.items() if redact(label) == label}

    def notify_rows() -> list[dict]:
        """What the phone policy reads: the store's rows for LIVE sessions, each carrying `stuck`. A
        dead row's last state describes nobody, and a stale `busy` on one would read as stuck."""
        live = list_tmux_sessions()
        recover_codex_asks(live)
        rows = [dict(row) for row in store.list() if row["session"] in live]
        labels = push_labels()
        for row in rows:
            if (reading := stuck_of(row)) is not None:
                row["stuck"] = reading
            if row["session"] in labels:
                row["label"] = labels[row["session"]]
        return rows

    def account_roots() -> list:
        """Every account's transcript root, as the ledger walks them (`ingest.discover_roots`)."""
        described = [profiles.describe(pid) for pid in profiles.ids()] if profiles is not None else []
        return discover_roots([(d["id"], d["kind"], d["config_dir"]) for d in described if d], Path.home())

    def bind_rack_rows(sessions: list[str]) -> list[RowBinding]:
        """What the rack search needs of each row: the title its filter reads (the session name and
        the auto title the snapshot serves as `auto_name`), the conversation it runs and the
        transcript the tracker bound. ledger/rack_search.py owns how they are used."""
        labels = auto_names.get_all() if auto_names is not None else {}
        bound = transcripts.paths()
        rows = []
        for name in sessions:
            record = records.get(name) if records is not None else None
            rows.append(
                RowBinding(
                    session=name,
                    title=f"{name} {labels.get(name) or ''}",
                    conversation=(record or {}).get("agent_session_id"),
                    transcript=bound.get(name),
                )
            )
        return rows

    def digest_items(since: float) -> dict:
        """The optional reviews for notify.py's digest (property 7), by the name a push may print: open work that is
        not held or parked, parked loops, and verdicts of done work that landed since `since` on a turn
        its agent did not declare quiet."""
        live = list_tmux_sessions()
        rows = [row for row in store.list() if row["session"] in live and row.get("state") in TURN_OVER_STATES]
        children = children_now()
        parked = loops.parked() if loops is not None else set()
        labels = push_labels()
        open_work, done, parked_count = [], [], 0
        for row in rows:
            name = row["session"]
            if row.get("open_work"):
                if name in parked:
                    parked_count += 1
                elif not is_held(row.get("state"), children.get(name, 0), sum(in_process_now(name))):
                    open_work.append(labels.get(name, name))
            elif row.get("work_done") and not row.get("quiet") and verdict_landed.get(name, 0.0) >= since:
                done.append(labels.get(name, name))  # a quiet turn's done work is no news (quiet_turns.py)
        return {"open_work": open_work, "done": done, "parked": parked_count}

    def forget_attention(session: str) -> None:
        """A name about to describe a different session (kill, spawn, respawn): its open loop and
        stuck clocks belonged to the last occupant."""
        if loops is not None:
            loops.forget(session)
        stuck.forget(session)
        finding_cues.forget(session)
        tell_cues.forget(session)
        pr_asks.forget(session)
        if auto_reviews is not None:
            auto_reviews.forget(session)
        verdict_landed.pop(session, None)

    # cwd → repo name, cached for the life of the server. A session's repo is
    # fixed while it lives, so this is one `git rev-parse` per distinct directory
    # ever, not one per poll.
    repo_resolver = RepoResolver()
    # Phone push for a session that has been blocked a while with nobody looking
    # (notify.py). Reads the two stores above rather than hooking POST /hook: the
    # case it exists for is "the agent is stuck and NOTHING further happens",
    # which by definition produces no further events to hang off. Does nothing at
    # all until a topic is configured — see start() below.
    notifier = NotifyDaemon(
        config_store=NotifyConfigStore(resolve_notify_path()),
        read_sessions=notify_rows,
        read_presence_count=lambda: len(presence.list()),
        on_push=(
            None
            if activity_log is None
            else lambda kind, sessions, title, sent: activity_log.append(push_row(kind, sessions, title, sent))
        ),
        # Optional reviews as a digest, and every ping counted (notify.py properties 6 and 7).
        read_digest=digest_items,
        on_signal=lambda signal, session, reason, count: signals.put(signal, session, reason, count),
        low_disk=LowDiskWatch(),
    )
    if notifier.start():
        state = notifier.state()
        status = "on" if state["enabled"] else "off (toggle to enable)"
        click.echo(f"  phone notify:      {status}  → {state['server']}, {state['daily_budget']}/day max")

    def freshness_block() -> dict | None:
        if freshness is None:
            return None
        try:
            return freshness.snapshot()
        except Exception:  # noqa: BLE001 — unknown beats a /snapshot 500
            return None

    # The LEAD launch (lead/service.py), built below once spawn and kill exist; read late by the
    # snapshot (rows' `lead` / `worker`) and the hook.
    lead_service: LeadService | None = None
    playbook_engine: PlaybookEngine | None = None
    fix_engine: FixEngine | None = None
    fix_finisher: FixFinisher | None = None
    reflection_closer: ReflectionCloser | None = None
    fix_service: FixService | None = None

    def engines_look() -> None:
        """A session ended, was renamed or ended its turn: an engine with open work looks at once (session_engine.py)."""
        for engine in (playbook_engine, fix_engine, fix_finisher, reflection_closer, auto_reviews):
            if engine is not None:
                engine.session_moved()

    playbook_routes: PlaybookRoutes | None = None
    settings_desk: SettingsDesk | None = None
    session_tells: SessionTells | None = None
    # A session's own synced checklist (checklists.py), in the same rack.sqlite; absent with no `rack_db`, so the
    # checklist routes answer 503 and no row grows a checklist `plan`.
    checklists = ChecklistStore(rack_db) if rack_db is not None else None
    operator_tasks = OperatorTasks(rack_db) if rack_db is not None else None
    secret = decision_secret if decision_secret is not None else DecisionSecret()

    def account_rows() -> list[dict] | None:
        """Each account with its usage and standing, or None on a bridge without accounts."""
        if profiles is None:
            return None
        return profiles.summary(
            bridge_info.get("status_port") or 0,
            HOOK_EVENTS_BY_KIND,
            usage_limits.by_profile(),
            account_standing.by_profile(),
        )

    def snapshot_payload() -> dict:
        """The GET /snapshot envelope — also the body of every SSE `snapshot`
        event, so push clients reuse their poll-ingestion path unchanged."""
        # The legacy single slot prefers the DEFAULT account, so readers that
        # predate per-profile usage (an older page, a native client) stop flipping
        # between accounts — see UsageLimitsStore.get_preferred.
        usage = usage_limits.get_preferred(profiles.default_id if profiles else None)
        if plans is not None:
            plans.look_for_pages()  # so `changes` below counts a page file that came or went by another hand (plans.py)
        # Taken BEFORE tmux is listed: session_records.py § A LISTING IS EVIDENCE ONLY IF NO NAME
        # MOVED UNDER IT — see the note there.
        listing_mark = records.listing_mark() if records is not None else None
        panes = list_tmux_sessions()
        watching = pane_clients(panes)  # who is attached, from that same listing
        for name in store.drop_reused_codex(panes):
            verdict_left_row(name, "expired")
        recover_codex(panes)
        recover_codex_asks(panes)
        store.drop_older_cwds(panes)
        store_rows = store.list()
        # A hook-reported cwd (where Claude is) overrides the pane's (where the
        # shell is) BEFORE merge and repo resolution, so `cwd` and `repo` move
        # together when a session enters a worktree — see apply_hook_cwds.
        tmux_sessions = apply_hook_cwds(panes, store_rows)
        session_paths = transcripts.paths()
        sessions = merge_snapshot(
            tmux_sessions,
            store_rows,
            icon_store.get_all(),
            watching if watching is not None else list_tmux_clients(),
            # Cached per cwd, so this is one `git rev-parse` the first time a
            # session's directory is seen and a dict hit on every poll after.
            repo_resolver.resolve_all(tmux_sessions),
            # Fallback only — fills the model for a session whose live
            # StatusStore row has none. Two tiers: the statusline (which
            # knows the model before the first reply exists) over the disk
            # store (which keeps an IDLE session labelled across a bridge
            # restart). See statusline_models.py for the precedence.
            # Only a reading of the session that holds the name NOW: models.py `current_readings`.
            resolve_fallback_models(
                current_readings(model_store.get_all(), tmux_sessions), statusline_models.get_all(), session_paths
            ),
        )
        # Additive per-row `context_left` (0–100): live rows only — a dead row's
        # last reading describes a conversation nobody can continue in it.
        context_left = resolve_context_left(statusline_contexts.get_all(), session_paths)
        for row in sessions:
            if row.get("live") and row["session"] in context_left:
                row["context_left"] = context_left[row["session"]]
        # Additive per-row `background_jobs` on background rows: the work
        # children the arbiter counted last tick plus the transcript's open
        # background agents. None when the state is known and the count is not
        # (agent_index.py § BACKGROUND WORK owns why each source is which).
        work, wait_shells = arbiter.background_work()
        for row in sessions:
            if row.get("live") and row.get("state") == "background":
                jobs = work.get(row["session"], 0) + transcripts.open_agents(row["session"])
                row["background_jobs"] = jobs or None
        # Additive per-row `stop_failure` on live turn-over rows: the turn did not
        # finish, an API error (the session limit, mostly) CUT IT OFF. Omitted
        # otherwise — a working or blocked row's last error is history.
        for row in sessions:
            if row.get("live") and row.get("state") in TURN_OVER_STATES:
                stop_failure = transcripts.stop_failure(row["session"])
                if stop_failure is not None:
                    row["stop_failure"] = stop_failure
        # A cut-off that is the ACCOUNT's (a lapsed plan, a dead login) marks its profile out,
        # here because this is the one place every row's cut-off and profile meet. A write only
        # when a mark is new (account_standing.py).
        account_standing.observe(sessions)
        # Additive per-row attention fields (attention.py): `children_running` on a parent whose
        # descendants still work, `open_work_seen` on a parked ⚠️, `open_work_repeat` on a ⚠️ that
        # retells an open loop; and `stuck` (stuck.py) on a busy row circling or silent.
        children = children_now(sessions)
        checklist_rows = checklists.summaries() if checklists is not None else {}
        plan_runners = plans.running() if plans is not None else {}
        parked = loops.parked() if loops is not None else set()
        capture_inputs: dict[str, tuple[int, float]] | None = {} if switches.on(INCIDENT_CAPTURE) else None
        classes = loops.last_class() if loops is not None else {}
        graded, labelled = store.graded_open_work(), store.labelled_open_work()
        judged = store.open_work_states()
        held = study_held(capability("laya"), judged.values())
        if lead_service is not None:
            lead_service.meet(sessions)
        for row in sessions:
            if not row.get("live"):
                continue
            row.update(attention_row_fields(row, children=children, parked=parked, classes=classes))
            # Additive `open_work_graded: true`: a ✓ STILL OPEN, or a label, left this ⚠️'s turn graded.
            if row.get("open_work") is True and row["session"] in graded:
                row["open_work_graded"] = True
            # Additive `open_work_held: true`: the blind study drew this ⚠️'s turn, so its menu offers no grade.
            if row.get("open_work") is True and judged.get(row["session"]) in held:
                row["open_work_held"] = True
            # Additive `open_work_labelled: true`: the row's ⚠️ / ✅ / 📖 is the operator's label (open_work.py
            # § The operator's label), so its title reads as theirs, not as Laya's p.
            if row["session"] in labelled:
                row["open_work_labelled"] = True
            # Additive `work_tree` `{path, branch, main, by}`: the linked worktree this session works in, by
            # its cwd or by what its tools did (work_trees.py). Omitted on main, like `stop_failure`.
            if work_trees is not None:
                tree = row_field(row.get("cwd"), work_trees.get(row["session"]), tree_resolver)
                if tree is not None:
                    row["work_tree"] = tree
            if (reading := stuck_of(row, capture_inputs)) is not None:
                row["stuck"] = reading
            if lead_service is not None:  # `lead` on a lead row, `worker` on a worker row (lead/service.py)
                row.update(lead_service.row_fields(row, wait_shell=row["session"] in wait_shells))
            # Additive `plan` `{done, total, current, title}` from the session's own synced checklist (checklists.py),
            # read off an in-memory summary: never a query per row. A LEAD's run progress, written above, wins.
            owner = (row.get("lineage") or {}).get("id")
            if not row.get("plan") and owner in checklist_rows:
                row["plan"] = checklist_rows[owner]
            # Additive `plan_run`, `plan`'s shape, while the session holds a step of the plan it follows (plans.py `running`).
            if owner and (plan_run := plan_runners.get((owner, row["session"]))) is not None:
                row["plan_run"] = plan_run
        # Additive per-row `pr_links` `[{url, number, repo}]`, newest first, on a live row whose conversation
        # linked TWO or more pull requests (transcript.py `fold_pr_links`). One is the usual case, and its
        # branch's PR button already opens it, so the rack is told nothing new.
        for row in sessions:
            if row.get("live") and len(links := transcripts.pr_links(row["session"])) > 1:
                row["pr_links"] = links
        # Additive per-row `fresh: true` on a live `free` row that has not been
        # prompted yet (§ Fresh sessions). Omitted otherwise, like `stop_failure`.
        fresh = {entry["session"] for entry in store_rows if entry.get("fresh")}
        for row in sessions:
            if row.get("live") and row.get("state") == "free" and row["session"] in fresh:
                row["fresh"] = True
        # Additive per-row `quiet: true` on a live turn-over row whose agent declared the turn has nothing
        # for the operator (quiet_turns.py). Omitted otherwise, like `stop_failure`.
        quiet = {entry["session"] for entry in store_rows if entry.get("quiet")}
        for row in sessions:
            if row.get("live") and row.get("state") in TURN_OVER_STATES and row["session"] in quiet:
                row["quiet"] = True
        # Additive per-row `asking` `{by, turn}` on a live row with a question open for the operator (asks.py).
        asking = {entry["session"]: entry["asking"] for entry in store_rows if entry.get("asking")}
        for row in sessions:
            if row.get("live") and row["session"] in asking:
                row["asking"] = asking[row["session"]]
        # Additive per-row `prompted: true` on a live row whose conversation ran a turn (§ Prompted sessions).
        prompted = {entry["session"] for entry in store_rows if entry.get("prompted")}
        for row in sessions:
            if row.get("live") and row["session"] in prompted:
                row["prompted"] = True
        if auto_names is not None:
            names = auto_names.get_all()
            for row in sessions:
                if row["session"] in names:
                    row["auto_name"] = names[row["session"]]
        # Additive per-row `playbook` on a live row that holds a step of a playbook run, and `playbook_group` on that and on a
        # chat about a playbook (playbooks/engine.py `on_rows`).
        # Additive `step_open: true` beside `playbook`, from there too, while its run waits for that step.
        # Additive `step_done: true` beside it once that step is `done` and no later turn worked in a linked worktree: what
        # lets the row be finished though its run's tree is still there (work_trees.py § WHOSE TREE IT IS).
        if playbook_engine is not None:
            done_at = playbook_engine.on_rows(sessions)
            for row in sessions:
                name = row["session"]
                if row.get("live") and name in done_at:
                    kept = work_trees.get(name) if work_trees is not None else None
                    if not worked_since(row.get("work_tree"), kept, store.turn_began(name), done_at[name]):
                        row["step_done"] = True
        # Additive per-row `starred`, on every row so a client knows this bridge keeps stars (stars.py).
        if stars is not None:
            starred = stars.get_all()
            for row in sessions:
                row["starred"] = row["session"] in starred
        # Additive per-row `paused` on every row, `paused_until` on a timed one, and `pause_seen: true` on
        # a live row whose ask the operator had seen when they paused it or its head (pauses.py).
        if pauses is not None:
            paused = pauses.active()
            pause_seen = {name for pause in paused.values() for name in pause.get("seen", [])}
            for row in sessions:
                pause = paused.get(row["session"])
                row["paused"] = pause is not None
                if pause is not None and "until" in pause:
                    row["paused_until"] = pause["until"]
                if row.get("live") and row["session"] in pause_seen:
                    row["pause_seen"] = True
        # Who is alive, and which new children join their parent's mission (missions.py).
        if missions is not None:
            missions.observe_rows(sessions)
        # A lead or a worker that appeared or went is a change of `/lead/state` (lead/shown.py).
        if lead_service is not None:
            lead_service.note_live(sessions)
        # The suggested next step (next_step.py): this pass feeds it, and in `live` mode a turn-over
        # row carries the additive `next_step` it settled on. Shadow mode adds nothing to any row.
        if next_steps is not None:
            next_steps.observe(sessions)
            for row in sessions:
                field = next_steps.row_field(row)
                if field is not None:
                    row["next_step"] = field
        if capture_inputs is not None:
            try:
                diagnostics.observe(
                    sessions, capture_inputs, lead_service.stall_seconds if lead_service else lead_stall.DEFAULT_STALL_SECONDS
                )
            except Exception as err:  # noqa: BLE001 — optional recording must never cost the rack a snapshot
                click.echo(f"Incident capture failed ({type(err).__name__})", err=True)
        if tree_use is not None:
            tree_use.saw(sessions)
        restorable = 0
        if records is not None:
            # Where each live session is, for a restore after a reboot. Rows
            # are post-apply_hook_cwds, so a worktree agent records where
            # CLAUDE is — the directory it must come back to.
            dropped = records.observe_live(
                sessions, profiles.kind_of if profiles is not None else (lambda _p: None), mark=listing_mark
            )
            live_names = {row["session"] for row in sessions if row["live"]}
            # Gone since the last pass while tmux is plainly fine: a close made
            # outside the bridge, and as undoable as a ✕ (closed_sessions.py).
            # `observe_live` drops nothing while tmux lists no session at all: a dead tmux
            # server is a reboot, never an end (session_records.py).
            for name, record in dropped.items():
                file_close(name, record, "gone")
                session_ended(name, live=live_names)
            restorable = sum(plan.ok for plan in restore_plans(live_names, check_transcript=False))
        # A lead's row says it may use the script runner (rack_script/access.py), under the key the wire has always had.
        # While the rack's switch is off nothing of the runner is served.
        if runs.access.rack_on():
            for row in sessions:
                if "lead" in row:
                    row["runner_trial"] = True
        # The same way: a restore replays the mark of a session that works for a lesson, and no row says it, because any
        # session can read this (project_map/visibility.py).
        for row in sessions:
            if LESSON_STAMP in (row.get("lineage") or {}):
                row["lineage"] = {key: value for key, value in row["lineage"].items() if key != LESSON_STAMP}
        reopenable = len(closed_plans(check_transcript=False)) if closed is not None else 0
        profile_summaries = account_rows()
        return {
            "sessions": sessions,
            SESSION_INSPECTOR: switches.on(SESSION_INSPECTOR),
            INCIDENT_CAPTURE: switches.on(INCIDENT_CAPTURE),
            # Additive: old frontends and the Swift decoder ignore it. Starts from
            # the core's block (name, version, protocol) so this bridge answers
            # the same capability probe a stranger's does.
            "bridge": {
                **bridge_block(),
                **bridge_info,
                "uptime_seconds": round(time.time() - bridge_info["started_at"], 1),
                # Additive: GET /ws fronts ttyd's socket behind this server's
                # Origin guard. A browser cannot read a status code off a failed
                # WebSocket, so "does this bridge have the route" has to be
                # answerable over plain HTTP — see ws_proxy.py and the frontend's
                # TtydClient. An older bridge omits the key and the panel says
                # "restart the bridge" instead of retrying a socket forever.
                "ws_proxy": True,
                # Additive: POST /hook resolves an `http` relay's pane header
                # (hook_http_entry). `profiles --install-hooks` refuses to write
                # http relays for a running bridge that lacks this — it would
                # file every agent's events under the default session.
                "hook_transports": ["command", "http"],
                # Additive: is the running code still the code on disk, and
                # what would a restart kill — owned by freshness.py. null means
                # unknown (no watcher), never "stale".
                "freshness": freshness_block(),
            },
            # Additive again: which plugins are mounted (omitted when none).
            **({"plugins": advertised_plugins} if advertised_plugins else {}),
            **({"plugin_diagnostics": plugins.diagnostics} if hasattr(plugins, "diagnostics") else {}),
            # Additive again: account usage limits (omitted until the first
            # statusline report — see usage.py).
            **({"usage_limits": usage} if usage else {}),
            # Additive again: which rack surfaces are on screen right now
            # (omitted when nothing has reported — see presence.py). Expiry
            # happens on this read, so a record here is always within its TTL.
            **({"clients": clients} if (clients := presence.list()) else {}),
            # Additive again: per Claude config dir, does `claude agents --json`
            # agree with the private index, and is that root on the public
            # fallback (agents_cli.py). Omitted until the first public read.
            **({"state_sources": sources} if (sources := public_status.health()) else {}),
            # Additive again: the launch profiles (profiles.py), each with its
            # own account's usage. ALWAYS present on a bridge that has
            # POST /spawn — its presence IS that capability, the same
            # structural gating `worktrees` uses on the client.
            **({"profiles": profile_summaries} if profile_summaries is not None else {}),
            # Additive again, beside `profiles`: where `"profile": "auto"` would
            # launch right now (launch_pick.py owns the scoring). Its presence
            # is the client's cue to offer AUTO; POST /spawn re-picks at click
            # time rather than trusting this copy.
            **(
                {
                    "launch_pick": pick_launch_profile(
                        profile_summaries,
                        sessions,
                        time.time(),
                    ).as_wire()
                }
                if profile_summaries is not None
                else {}
            ),
            # Additive again: how many recorded sessions POST /restore could
            # bring back (session_records.py). Omitted at 0, so its presence is
            # the client's cue to show RESTORE.
            **({"restorable": restorable} if restorable else {}),
            # Additive again: how many recent closes the rack's ↺ CLOSED list
            # could reopen (closed_sessions.py). Omitted at 0 — its presence is
            # the client's cue to draw the button.
            **({"closed": reopenable} if reopenable else {}),
            # Additive again: the open requests for changes to the settings, which the operator decides
            # (settings_requests.py). Omitted when there is none.
            **(
                {"settings_requests": asked} if settings_desk is not None and (asked := settings_desk.open_rows(sessions)) else {}
            ),
            **({"for_you_rev": operator_tasks.revision()} if operator_tasks is not None else {}),
            # Additive again: the count of each domain's changes (events.py `ChangeHints`).
            "changes": change_hints.as_wire(),
            # Additive again: the suggester's mode (next_step.py). Present on a bridge that has
            # one, so the rack knows to report its control presses (`POST /next-step/event`) —
            # the evidence shadow mode is scored against. Omitted when off or absent.
            **({"next_step": {"mode": next_steps.mode}} if next_steps is not None and next_steps.mode != "off" else {}),
        }

    # What AUTO's pick read of tmux, for the name check of the SAME request: POST /spawn asks both within milliseconds, and
    # each listing is a process. Per thread, so no other request sees it, and taken once. `picked_sessions` owns when it
    # still counts; else the check lists tmux itself.
    pick_listing = threading.local()
    starts = SessionStarts()  # the names an agent is starting under right now (session_starts.py)

    def pick_launch_now() -> dict | None:
        mark = records.listing_mark() if records is not None else None
        began = time.monotonic()  # before tmux is listed: the age is the listing's, not the snapshot's
        payload = snapshot_payload()
        pick_listing.read = (began, mark, frozenset(row["session"] for row in payload["sessions"] if row.get("live")))
        return payload.get("launch_pick")

    def picked_sessions(name: str) -> frozenset[str] | None:
        """The live sessions this thread's last pick saw, or None when they cannot say that `name` is free: no pick, one older
        than PICK_LISTING_SECONDS (a pick can wait for a CLI's `--help` after it listed), a rename or a kill since
        (session_records.py § A LISTING IS EVIDENCE), or a start of `name` (session_starts.py)."""
        read = pick_listing.__dict__.pop("read", None)
        if read is None:
            return None
        began, mark, live = read
        if time.monotonic() - began > PICK_LISTING_SECONDS or not starts.counts(name, began):
            return None
        if records is not None and not records.unmoved_since(mark):
            return None
        return live

    if profiles is not None:
        # `"auto"` resolves against a FRESH snapshot — the rows a click just
        # changed (a spawn a second ago) — never a cached one.
        profiles.set_launch_picker(pick_launch_now)
        profiles.set_start_listener(starts.began)

    # POST /restore spawns serially: two clicks must never race one name.
    restore_lock = threading.Lock()

    def restore_plans(live: set[str], *, check_transcript: bool) -> list:
        """A plan per recorded session with no live tmux session behind it."""
        if records is None or profiles is None:
            return []
        open_ids = open_conversations(arbiter.last_index())
        now = time.time()
        return [
            plan_restore(name, record, profiles, open_ids=open_ids, now=now, check_transcript=check_transcript)
            for name, record in sorted(records.not_live(live).items())
        ]

    def moving_names() -> contextlib.AbstractContextManager[None]:
        """Held around a tmux rename or kill and the record write after it: owned by
        session_records.py § A LISTING IS EVIDENCE ONLY IF NO NAME MOVED UNDER IT — see the note there."""
        return records.moving_names() if records is not None else contextlib.nullcontext()

    def file_close(session: str, record: dict | None, how: str) -> None:
        """One close into the undo list, with the label the rack showed for it and the star it
        carried. The star leaves the live store here whether or not the close can be listed: it
        belongs to the conversation that just ended, never to the next one under this name."""
        starred_at = stars.take(session) if stars is not None else None
        if pauses is not None:  # a reopen is wanting it now: it comes back unpaused (pauses.py)
            pauses.forget(session)
        if closed is None:
            return
        # One value says both: a topic that lands between two reads must not pass a prompt's words off as a name.
        name = auto_names.named_labels().get(session) if auto_names is not None else None
        label = name or (auto_names.get_all().get(session) if auto_names is not None else None)
        closed.add(session, record, how, label, starred_at, label_named=name is not None)

    def closed_plans(*, check_transcript: bool) -> list[tuple[str, dict, object]]:
        """`(id, entry, plan)` per close the rack can still offer, newest first.

        Two kinds are left out rather than shown dead: a close whose cwd is
        gone (a removed worktree — restore.py owns why it is never relocated),
        and one whose conversation is running again somewhere, under any name —
        it is not closed any more. Other refusals (`unknown profile`, `cli
        missing`) stay, with their reason, so the row explains itself."""
        if closed is None or profiles is None:
            return []
        open_ids = open_conversations(arbiter.last_index())
        now = time.time()
        plans = []
        for closed_id, entry in closed.entries():
            if entry.get("agent_session_id") in open_ids:
                continue
            plan = plan_restore(
                entry["session"],
                {**entry, "last_seen": entry["closed_at"]},
                profiles,
                open_ids=open_ids,
                now=now,
                check_transcript=check_transcript,
            )
            if plan.reason != "cwd gone":
                plans.append((closed_id, entry, plan))
        return plans

    def turn_rows_now() -> list[dict]:
        """The snapshot's rows for a reader that acts on a turn's end (asks.py § WHO READS WHICH)."""
        return asks.turn_rows(snapshot_payload().get("sessions") or [])

    snapshot_push = SnapshotPush(broker, snapshot_payload, log=lambda message: click.echo(message, err=True))

    def notify_snapshot() -> None:
        """Ask for the current snapshot to go to SSE clients (events.py `SnapshotPush`: it never waits for the build).
        Skips the tmux subprocess entirely when nobody is listening."""
        if broker.client_count():
            snapshot_push.push()

    def record_transition(session: str, event: str, previous: dict, state: str, activity: object) -> None:
        """Ring-buffer + push a ticker entry when the report changed something
        user-visible (see history.py)."""
        if state == "free":  # a turn's end can be what a step waits for
            engines_look()
        # From here on, what the operator saw and sees (asks.py `shown_state`).
        state = asks.shown_state(state, store.ask_of(session)) or state
        previous = {**previous, "state": asks.shown_state(previous.get("state"), previous.get("ask"))}
        if state == "attention" and previous.get("state") != "attention":
            signals.put("wait_started", session)  # the denominator for every ping (rack_metrics.py)
        entry = transition_entry(session, event, previous, state, activity)
        if entry is not None:
            transitions.append(entry)
            if activity_log is not None:  # the session ledger's copy (activity_log.py)
                activity_log.append(transition_row(entry))
            broker.broadcast("activity", entry)

    def on_arbiter_correction(session: str, previous: dict, state: str, activity: object) -> None:
        if state == "busy":  # `correct` cleared the ⚠️: a prompt the hooks missed is a new turn
            verdict_left_row(session, "expired")
        elif not previous.get("state") and state in TURN_OVER_STATES:
            recover_turn_end(session)  # the row a restart lost, rebuilt from the index
        if playbook_engine is not None:  # a dialog closed with Esc fires no hook
            playbook_engine.questions.heard(session, "index", state, {})
        record_transition(session, "index", previous, state, activity)
        click.echo(f"  status: {session}: {previous.get('state') or '(new)'} → {state}  (index)")

    def background_now(session: str) -> tuple[int, int]:
        """`(work children, open background agents and workflows)` behind a
        session this instant — the evidence `refine_turn_end` asks for. (0, 0)
        without a believable index entry: nothing could ever settle a background
        row the index does not describe, so such a session keeps hook-only
        behaviour. The agents are `in_process_now`'s: an index that already says
        idle overrules a launch that never notified (attention.py § 1b). It reads
        the last tick, never a fresh index: on the hook path, and a read taken at
        the Stop itself would still say busy."""
        index = arbiter.last_index()
        entry = index.get(session)
        if entry is None:
            return 0, 0
        return shells_of(entry), sum(in_process_now(session, index))

    def shells_of(entry: IndexEntry) -> int:
        """The work children of the entry's Claude this instant: one process-table read."""
        table = read_process_table()
        return work_children(parse_ps_table(table), [entry.pid])[entry.pid] if table else 0

    def drop_skipped_asks() -> bool:
        """A question the operator skipped in the pane, which only its title tells (asks.py `seen_title`)."""
        asked = store.tool_asks()
        panes = list_tmux_sessions() if asked else {}
        skipped = [name for name in asked if name in panes and store.see_title(name, panes[name].get("title"))]
        return bool(skipped)

    def refresh_turn_over_transcripts() -> bool:
        """Re-tail each turn-over row's transcript, every arbiter tick; True when a
        stop failure moved. A cut-off turn can land with no hook at all
        (TranscriptTracker.refresh owns why) — and is then free only because the
        arbiter corrected it, which is exactly the tick this runs at the end of.
        The tick also gives an idle search its memory back (ledger/rack_search.py)."""
        rack_tails.release_idle()
        changed = drop_skipped_asks()
        for session, version in store.versions().items():
            if version["state"] in TURN_OVER_STATES:
                changed |= transcripts.refresh(session)
                # A rejection that ended the turn fires no hook; this re-tail is
                # what resolves it (permission_ledger.py § HOW IT IS RESOLVED).
                if permissions is not None:
                    permissions.observe(session, "tick", {}, transcripts.tool_events(session))
        return changed

    def on_index(index: dict) -> None:
        # Claude's own `sessionId` per session — the conversation a restore
        # resumes, even on an account with no hooks installed.
        if records is not None:
            for session, entry in index.items():
                records.note_agent_session(session, entry.agent_session_id)

    # Corrects what the hooks miss — Esc, an answered permission prompt — from
    # Claude Code's own live index (agent_index.py owns why, state_arbiter.py
    # the rule). Built here, STARTED only by start_status_server.
    def index_roots() -> list[str]:
        return (profiles.claude_roots() if profiles is not None else []) or default_index_roots()

    def claude_cli() -> str | None:
        return claude_client(profiles)

    # `claude agents --json`, the SUPPORTED surface, checks that index every
    # 15 s and stands in for a root whose index format drifted (agents_cli.py
    # owns why it is the check and not the fast path). Started with the arbiter.
    public_status = PublicStatus(
        index_roots,
        claude_cli,
        os.path.realpath(os.path.expanduser("~/.claude")),
        enabled=lambda: switches.on(PUBLIC_STATUS),
    )
    arbiter = StateArbiter(
        store,
        AgentIndexReader(index_roots, public=public_status),
        on_correction=on_arbiter_correction,
        on_changed=notify_snapshot,
        on_index=on_index,
        on_settled=refresh_turn_over_transcripts,
    )

    loads = instruction_context.Loads()

    def inspection(rows: list[dict], row: dict, live_read: bool) -> dict:
        session = row["session"]
        view = describe(rows, row, store.state_report(session), arbiter, transcripts.open_agents(session), live_read=live_read)
        if live_read and row.get("live"):
            view["instructions"] = loads.read(hooked_conversation(session))
        return view

    diagnostics = Diagnostics(switches, inspection, arbiter, store.state_report)

    # session -> (token, transcript_path, conversation) of the turn the judge is reading, so a
    # verdict that lands can be kept for a restart against the exact turn it judged.
    judged_from: dict[str, tuple[int, object, object]] = {}

    def on_open_work(session: str, token: int, verdict: dict) -> None:
        # The copy is kept BEFORE the row shows the verdict. In the other order a restart between
        # the two forgot a mark the operator had already seen (and a reader that waits on the row
        # could not know the copy was on disk yet).
        origin = judged_from.get(session)
        kept = verdicts is not None and origin is not None and origin[0] == token
        ended_at = store.turn_ended(session, token)
        if ended_at is not None:
            verdict = {**verdict, "ended_at": ended_at}
        if kept:
            verdicts.set(session, verdict, origin[1], origin[2])
        if not store.set_open_work(session, token, verdict):
            if kept:
                verdicts.forget(session)  # the turn moved on: the copy describes nothing on screen
            return
        open_work_reactions.landed(session, verdict, live=lambda: store.holds_open_work(session, token))
        verdict_landed[session] = time.time()
        kind = classify_verdict(session, verdict)
        click.echo(f"  open-work: {session}: p={verdict['p']:.2f}{f'  ({kind})' if kind else ''}")
        notify_snapshot()

    def index_after_write(session: str) -> dict[str, IndexEntry]:
        """Claude's index as read after the row's current state was written, so a turn-over row is
        judged by an index that has seen its Stop (`StateArbiter.index_since` owns why)."""
        written = (store.versions().get(session) or {}).get("wall_at")
        return arbiter.index_since(written if isinstance(written, (int, float)) else 0.0)

    def in_process_now(session: str, index: Mapping[str, IndexEntry] | None = None) -> tuple[int, int]:
        """`(agents, workflows)` running inside the session's own Claude (attention.py § 1b), judged
        by `index`: by default one read after the row's state was written (`index_after_write`)."""
        entry = (index_after_write(session) if index is None else index).get(session)
        return in_process_children(*transcripts.open_children(session), entry.state if entry else None)

    def classify_verdict(session: str, verdict: dict) -> str | None:
        """Where a landed verdict sits: its ⚠️'s place in the session's open loop (attention.py § 2–3),
        or held as ⏳ (§ 1, § 1b), recorded as the telemetry signal for what the operator was shown;
        then the landing record for every verdict the ledger holds (open_work.py § The landing record).
        The row's state and its in-process children are both read off ONE index taken after the Stop,
        as the arbiter's next ticks will settle them (state_arbiter.py `settled_state`)."""
        index = index_after_write(session)
        entry = index.get(session)
        shells_now = functools.cache(lambda: shells_of(entry) if entry is not None else arbiter.last_work().get(session, 0))
        state = settled_state(asks.turn_state(store.get(session)), entry, shells_now, session in arbiter.unbacked_shells())
        descendants = children_now().get(session, 0)
        agents, workflows = in_process_now(session, index)
        reason = held_reason(state, descendants, agents + workflows)
        kind = None
        if loops is not None:
            fields = verdict_row_fields(verdict)
            kind = landing_class(
                loops.classify(session, is_open=fields["open_work"] is True, work_done=fields["work_done"] is True), reason
            )
        if kind == HELD:
            signals.put("warning_held", session, reason)
        elif kind is not None:
            signals.put(f"warning_{kind}", session)
        post_landing_row(
            session,
            verdict,
            kind,
            reason,
            {
                "descendants": descendants,
                "agents": agents,
                "workflows": workflows,
                "shells": shells_now() if state == "background" else 0,
            },
        )
        return kind

    def post_landing_row(session: str, verdict: dict, kind: str | None, reason: str | None, running: dict) -> None:
        """The landing record (open_work.py § The landing record), on the judge's thread: one file append
        in the plugin. Silent on every failure, like a reaction (`plugin_caller` never raises): it is
        telemetry, never the mark."""
        call = laya_caller()
        body = landing_body(verdict, kind, reason, running, transcripts.turn_trace(session))
        if call is not None and body is not None:
            post_landing(call, body)

    def verdict_left_row(session: str, action: str) -> None:
        """The row's verdict is gone, so its ⚠️ reaction is posted and the copy kept for a restart
        is dropped (verdicts.py owns why that copy must follow the row). Call it AFTER the store's
        own clear: OpenWorkReactions.landed owns why."""
        open_work_reactions.cleared(session, action)
        if verdicts is not None:
            verdicts.forget(session)

    # Codex has no Claude index entry. Check the pre-restart record BEFORE observe_live can
    # overwrite its profile, lineage and last_seen with those of a new owner of the same name.
    pending_codex: set[str] = set()
    if records is not None and profiles is not None and verdicts is not None:
        pending_codex = {name for name in verdicts.sessions() if record_kind(records.get(name), profiles) == "codex"}
    # The Codex sessions whose question a restart lost from memory (asks.py § A RESTART), each looked at once.
    pending_asks: set[str] = set()
    if records is not None and profiles is not None:
        pending_asks = {name for name in records.not_live(()) if record_kind(records.get(name), profiles) == "codex"}
    recovery_lock = threading.Lock()

    def reads_closing(session: str, pane: dict | None = None) -> bool:
        """Whether a turn's last message is the operator's to answer. A LEAD's worker writes it to its lead. `pane`: the
        session's, when its row is only now rebuilt."""
        lineage = ((pane or {}).get("lineage") or {}).get("id")
        return lead_service is None or not lead_service.is_worker(session, lineage)

    def fold_ask_event(
        session: str, event: str, payload: dict, state: str, ask: asks.Ask | None, origin: str | None = None
    ) -> asks.Ask | None:
        """asks.py `after` for one main-thread hook."""
        reads = event == "Stop" and reads_closing(session)
        return asks.after(ask, event, payload, state, time.monotonic(), wall=time.time(), reads_closing=reads, origin=origin)

    def settled_in_inbox(pane: dict | None) -> list[asks.Settled]:
        lineage = ((pane or {}).get("lineage") or {}).get("id")
        return decision_inbox.settled_times(lineage) if decision_inbox is not None and lineage else []

    def inbox_settles_ask(decision: Mapping[str, Any]) -> None:
        """An inbox `on_resolved` callback: the answer ends the asker's closing question (asks.py § ANSWERED IN THE INBOX).
        By lineage: the session may have a new name, or the run a new lead (`lead adopt`)."""
        lineage = decision.get("session_lineage")
        if not lineage:
            return
        for session, pane in list_tmux_sessions().items():
            if (pane.get("lineage") or {}).get("id") == lineage:
                store.settle_closing_ask(session, [(decision["opened_at"], decision["answered_at"])])

    def recover_codex_asks(panes: dict) -> None:
        """One bounded read of each live Codex session's rollout, at the first listing after a start."""
        if records is None or profiles is None:
            return
        with recovery_lock:
            for session in pending_asks.intersection(panes):
                pending_asks.remove(session)
                record, pane = records.get(session), panes[session]
                conversation = record.get("agent_session_id") if record is not None else None
                account = profiles.describe(record.get("profile")) if record is not None else None
                path = find_transcript(account["config_dir"], conversation, "codex") if account and conversation else None
                if record is None or account is None or path is None:
                    continue
                profile = codex_profile(pane, record, {"agent_session_id": conversation, "transcript_path": path}, profiles)
                if profile is None:
                    continue
                turn = read_codex_records(path, account["config_dir"], conversation, asks.ROLLOUT_TAIL_BYTES)
                now, wall = time.monotonic(), time.time()
                found = asks.codex_ask(
                    turn,
                    pane.get("title"),
                    now=now,
                    wall=wall,
                    reads_closing=reads_closing(session, pane),
                    settled=settled_in_inbox(pane),
                )
                if found is not None:
                    store.restore_codex_ask(session, profile, found, pane)

    def recover_codex(panes: dict | None = None) -> None:
        """One bounded check per live candidate, shared by snapshots and a review arriving first."""
        if records is None or profiles is None or verdicts is None:
            return
        with recovery_lock:
            if not pending_codex:
                return
            if panes is None:
                panes = list_tmux_sessions()
            index = arbiter.last_index()
            for session in pending_codex.intersection(panes):
                pending_codex.remove(session)
                kept = verdicts.get(session)
                record = records.get(session)
                if kept is None or record is None or session in index or store.get(session)["state"] != "unknown":
                    continue
                pane = panes[session]
                profile = codex_profile(pane, record, kept, profiles)
                conversation = record.get("agent_session_id")
                reading = turn_reading(session, kept["transcript_path"], conversation) if profile else None
                verdict = (
                    restorable(kept, conversation, reading.state_as(kept["verdict"]["v"]), codex=reading.codex)
                    if reading and reading.codex
                    else None
                )
                if profile is None or verdict is None:
                    verdicts.discard_if_current(session, kept)
                elif verdicts.get(session) == kept and store.restore_codex(session, profile, verdict, pane):
                    open_work_reactions.restored(session, verdict)

    def on_operator_labels(changes: object) -> None:
        """The laya plugin wrote operator labels (open_work.py § The operator's label): each row still holding
        a labelled decision repaints from the label, its kept copy follows, and a DONE closes the row's open
        loop as ✗ NOT OPEN does (attention.py § 3). Runs on the plugin's request thread, after its write."""
        labels = [found for change in changes if (found := label_change(change))] if isinstance(changes, list) else []
        if not labels:
            return
        recover_codex()
        repainted = []
        for decision_id, label in labels:
            for session in store.label_open_work(decision_id, label):
                if verdicts is not None:
                    verdicts.label(session, decision_id, label)
                if label is not None and not label["open"] and loops is not None:
                    loops.forget(session)
                word = "unlabelled" if label is None else ("open" if label["open"] else "done")
                click.echo(f"  open-work: {session}: operator label → {word}")
                repainted.append(session)
        if repainted:
            notify_snapshot()

    def recover_closing_ask(session: str, entry: IndexEntry) -> None:
        """The question a restart lost with the row, read again from the turn's last message (asks.py § A RESTART)."""
        path = find_transcript(entry.root, entry.agent_session_id) if entry.agent_session_id else None
        pane = list_tmux_sessions().get(session) if path else None
        reading = turn_reading(session, path, entry.agent_session_id) if path and reads_closing(session, pane) else None
        if reading is not None and closing_asks(reading.closing.tail):
            wall = time.time()
            said = min(wall, entry.status_at) if entry.status_at else wall
            store.set_closing_ask(session, time.monotonic() - (wall - said), said)
            store.settle_closing_ask(session, settled_in_inbox(pane))

    def recover_turn_end(session: str) -> None:
        """A row the index just rebuilt after a restart: its kept verdict comes back when it is
        provably the same turn (verdicts.py § WHY A RESTORE CANNOT LIE); otherwise a turn end whose
        `Stop` never reached this bridge is judged now (open_work.py `ledger_judged` owns why)."""
        entry = arbiter.last_index().get(session)
        if entry is None:
            return
        recover_closing_ask(session, entry)
        kept = verdicts.get(session) if verdicts is not None else None
        if kept is not None:
            reading = turn_reading(session, kept["transcript_path"], kept["agent_session_id"])
            # Rebuilt at the version the kept verdict was judged at: the served one may have moved since.
            state = reading.state_as(kept["verdict"]["v"]) if reading is not None else None
            verdict = restorable(kept, entry.agent_session_id, state)
            if verdict is not None:
                # A copy from before turns had a time is of no known one: 0, never now.
                token = store.begin_open_work(session, verdict.get("ended_at", 0.0))
                if token is not None and store.set_open_work(session, token, verdict):
                    open_work_reactions.restored(session, verdict)
                    click.echo(f"  open-work: {session}: p={verdict['p']:.2f}  (restored)")
                return
            verdicts.forget(session)  # another turn or conversation: the copy describes nothing on screen
        conversation = entry.agent_session_id
        transcript_path = find_transcript(entry.root, conversation) if conversation else None
        if transcript_path is None:
            return

        def unjudged_turn() -> TurnReading | None:
            reading = turn_reading(session, transcript_path, conversation)
            if (
                reading is None
                or ledger_judged(capability("laya"), conversation, reading.state(served_version_now())) is not False
            ):
                return None
            return reading

        missed = store.begin_open_work(session, entry.status_at)
        if judge_turn_end(session, missed, transcript_path, conversation, unjudged_turn):
            click.echo(f"  open-work: {session}: judging a turn end the bridge missed")

    def task_reader(session: str, path: object, conversation: str, payload: dict) -> Callable[[], TurnReading | None] | None:
        """Prefer the Stop's own final answer. Otherwise share the judge's settled read, even with Laya off."""
        if operator_tasks is None or (lead_service is not None and lead_service.role_of(session) is not None):
            return None
        tasks = operator_tasks
        turn = typed(payload.get("turn_id"), str, "")
        if not turn and normalize_transcript_path(path) is not None:
            turn = typed((transcripts.turn_opening(session) or {}).get("uuid"), str, "")

        def lineage() -> str | None:
            return (list_tmux_sessions().get(session, {}).get("lineage") or {}).get("id")

        def capture(text: str, source: str, *, settled: bool) -> None:
            try:
                if tasks.capture(session, conversation, source, text, lineage) and settled:
                    notify_snapshot()
            except (sqlite3.Error, OSError, UnicodeError) as err:
                click.echo(f"FOR YOU: {session} capture failed ({type(err).__name__})", err=True)

        message = typed(payload.get("last_assistant_message"), str, "")
        if message:
            capture(message, turn, settled=False)
            return None

        def read() -> TurnReading | None:
            reading = turn_reading(session, path, conversation)
            if reading:
                source = reading.codex.turn_sha if reading.codex else None
                capture(reading.closing.whole() or reading.closing.tail, turn or source or "", settled=True)
            return reading

        return read

    def judge_turn_end(
        session: str,
        token: int | None,
        transcript_path: object,
        conversation: object,
        read_state: Callable[[], TurnReading | None] | None = None,
    ) -> bool:
        """Queue Laya's judgement of the turn `token` (`StatusStore.begin_open_work`) opened: THE submit
        for a `Stop` and for a missed one (`recover_turn_end`). `read_state` runs on the judge's thread,
        after the settle; by default the turn as it reads then (`turn_reading`). False when the row holds
        no turn or this bridge has no Laya."""
        if token is None:
            return False
        judged_from[session] = (token, transcript_path, conversation)
        return open_work_judge.submit(
            session,
            token,
            read_state or (lambda: turn_reading(session, transcript_path, conversation)),
            conversation=conversation,
        )

    def turn_reading(session: str, transcript_path: object, agent_session_id: object) -> TurnReading | None:
        """Re-tail, then the turn as Laya is asked about it — read at judgement time: its closing message,
        the request that opened it and its facts. THE one read of a finished turn: the judge, a restore, a
        missed Stop and the next-step suggester all take it, so a question version that reads more is the
        version alone (`open_work.served_version`). None when there is nothing to judge. A Codex turn's
        request comes from its rollout (`codex_closing.read_codex_turn`); it has no facts."""
        request, facts, turn = None, None, None
        codex_profile = profiles.profile_for_path(transcript_path, kind="codex", first_on_tie=True) if profiles else None
        if codex_profile:
            turn = read_codex_turn(transcript_path, profiles.describe(codex_profile)["config_dir"], agent_session_id)
            closing, request = turn.closing, typed_request(turn.request)
        elif normalize_transcript_path(transcript_path) is not None:
            transcripts.update(session, transcript_path)
            # A turn an API error cut off has no hand-off: its "closing text" is Claude Code's own notice
            # (transcript.py `fold_stop_failure`), and the row already draws 🪫/🛑 for it.
            if transcripts.stop_failure(session) is not None:
                return None
            closing = transcripts.closing(session)
            opening = transcripts.turn_opening(session)
            request = turn_request(opening) if opening is not None else None
            facts = turn_facts(transcripts.turn_trace(session))
        else:
            return None
        if not closing:
            return None
        return TurnReading(closing, request, facts, codex=turn)

    def served_version_now() -> int:
        """The question version the served checkpoint takes, by one `/status` read (`open_work.status_version`)."""
        call = laya_caller()
        if call is None:
            return QUESTION_VERSION
        status, info = call("/status", None)
        return status_version(info) if status == 200 else QUESTION_VERSION

    # Laya's turn-end warning (open_work.py owns why). Reaches the
    # mounted laya plugin in process; a bridge without it never queues a thing.
    def laya_caller():
        laya = capability("laya")
        if laya is None:
            return None
        return plugin_caller(laya, on_decide=lambda: live_marks.mark(live_marks.LAYA_DECIDE))

    def laya_grader(headers):
        """The grade door for one operator press, with that request's headers (open_work.py § The operator's grade)."""
        laya = capability("laya")
        return rack_grader(laya, headers) if laya is not None else None

    open_work_judge = OpenWorkJudge(laya_caller, on_open_work)

    laya_counts: dict[int, tuple[float, list[dict]]] = {}

    def laya_calls(days: int) -> list[dict] | None:
        """Laya's calls per day (`plugins/laya` `ledger.daily`), or None: not mounted, too old to say, or unreadable.
        A count reads the whole ledger, about two seconds for ninety days, so one is kept for `LAYA_COUNT_SECONDS`."""
        daily = getattr(capability("laya"), "daily_calls", None)
        if not callable(daily):
            return None
        kept = laya_counts.get(days)
        if kept is None or time.monotonic() - kept[0] > LAYA_COUNT_SECONDS:
            try:
                kept = laya_counts[days] = (time.monotonic(), daily(days))
            except Exception:  # noqa: BLE001 — a plugin bug is a missing chart, never a 500
                return None
        return kept[1]

    def stats_payload(days: int) -> dict:
        """`GET /stats`: owned by schemas/src/stats.ts — see the note there."""
        assert rack_stats is not None  # the route's own check
        now = time.time()
        first = rack_stats_mod.first_day(days, now)
        latest = load_sampler.latest() if load_sampler is not None else None
        accounts = [
            {key: row.get(key) for key in ("id", "label", "kind", "usage")}
            for row in account_rows() or []
            if row.get("kind") in AGENT_KINDS
        ]
        return {
            "days": days,
            "first_day": first,
            "today": rack_stats_mod.day_of(now),
            "since": rack_stats.since(),
            "recording": rack_stats.enabled(),
            "namer": settings.session_namer,
            "accounts": accounts,
            "calls": rack_stats.calls(days),
            "sessions": [row for row in (costs.daily() if costs is not None else []) if row["day"] >= first],
            "laya": laya_calls(days),
            "load": {
                "now": None if latest is None else {"at": latest[0], "parts": [load_row(part) for part in latest[1]]},
                **rack_stats.load(days),
                **machine(),
            },
        }

    # Topic labels for generated rows (session_topics.py owns why). A real call only
    # on the production path (`judge_worker`) or when a test injects `topic_ask`.
    def topic_taken(session: str) -> list[str]:
        """Every other LIVE row's label and every custom tmux name: a label left on a session that
        ended by itself is not in the rack, and must not push a new one to `-2`."""
        live = list_tmux_sessions()
        held = {
            label
            for name, label in (auto_names.get_all() if auto_names is not None else {}).items()
            if name != session and name in live
        }
        held.update(name for name in live if name != session and not is_generated(name))
        return sorted(held, key=str.casefold)

    def topic_directories(session: str) -> list[str]:
        """The names of the directories a session runs in: its pane's, and the one its hooks last named."""
        pane = list_tmux_sessions().get(session, {}).get("cwd")
        return directory_names([pane, *(row.get("cwd") for row in store.list() if row["session"] == session)])

    def on_topic(session: str, epoch: int, result: TopicResult) -> None:
        if result.label and auto_names is not None and auto_names.settle_topic(session, epoch, result.label):
            click.echo(f"  name: {session} → {result.label}")
            if topic_labels is not None and result.request:
                model = result.model or settings.session_namer or TOPIC_MODEL
                topic_labels.named(session, result.label, result.request, model=model, profile=result.profile)
            notify_snapshot()
        elif result.error:
            click.echo(f"  name: {session}: {result.error}", err=True)

    # Off until the operator turns it on (settings.py `session_namer`): it is a model call per session.
    namer_model = settings.session_namer
    if topic_ask is None and judge_worker and profiles is not None and namer_model is not None:
        topic_plans = PlanLedger()  # gate 2's memory of each account's plan (claude_cli.py)

        def topic_ask(prompt: str, taken: list[str], directories: list[str]) -> TopicResult:
            return ask_topic(profiles, prompt, taken, directories, plans=topic_plans, model=namer_model)

    topic_namer = (
        TopicNamer(topic_ask, topic_taken, on_topic, directories=topic_directories, worker=judge_worker)
        if auto_names is not None and topic_ask is not None
        else None
    )

    def note_prompt(session: str, prompt: object) -> None:
        """The placeholder label now, the topic call that replaces it after (session_names.py)."""
        if auto_names is None:
            return
        epoch = auto_names.note_prompt(session, prompt)
        if epoch is not None and topic_namer is not None and isinstance(prompt, str):
            topic_namer.submit(session, epoch, prompt)

    def label_from_title(session: str, title: str) -> str | None:
        """A LEAD's label from its run's title: the topic rules with no model call (session_topics.py)."""
        label = title_label(title, topic_taken(session), topic_directories(session)) if auto_names is not None else None
        if label is None or not auto_names.title(session, label):
            return None
        click.echo(f"  name: {session} → {label} (run title)")
        return label  # LeadService.handle pushes the snapshot

    # The decision ledger's shadow judge (decisions.py): it predicts, it never answers.
    decision_judge = ShadowJudge(decisions, laya_caller, worker=judge_worker) if decisions is not None else None
    # What became of each ⚠️ shown, as ledger reactions (open_work.py § The ledger).
    open_work_reactions = OpenWorkReactions(laya_caller)

    # The suggested next step (next_step.py owns what, when and why). It reads the same closing
    # message Laya judges, fitted the same way, and the worktree plugin's rows in process.
    def next_step_message(session: str) -> str | None:
        origin = judged_from.get(session)
        if origin is not None:
            reading = turn_reading(session, origin[1], origin[2])
        else:  # a restart lost the Stop that bound the path
            closing = transcripts.closing(session)
            reading = TurnReading(closing) if closing else None
        return reading.state(served_version_now()) if reading is not None else None

    def next_step_worktrees() -> list[dict]:
        plugin = capability("worktree")
        if plugin is None:
            return []
        status, payload = plugin.handle_get("/state", {})[:2]
        rows = payload.get("worktrees") if status == 200 and isinstance(payload, dict) else None
        return rows if isinstance(rows, list) else []

    next_steps = (
        next_step_mod.NextSteps(
            next_step_message,
            next_step_worktrees,
            chat=next_step_chat,
            log=next_step_mod.NextStepLog(next_step_paths[1]),
            state_path=next_step_paths[0],
            on_change=notify_snapshot,
            idle_tick=lambda: snapshot_payload(),
            worker=judge_worker,
            on_model_call=lambda: live_marks.mark(live_marks.NEXT_STEP),
        )
        if next_step_paths is not None
        else None
    )

    ended_rows = EndedRows()

    def forget_reported(session: str) -> None:
        """THE owner of "this name's reported state is gone": a spawn under the name, and an ended
        row `session_ended` pushes past ENDED_ROWS_MAX. Goes with the row: the kept verdict, the
        transcript binding and the judge's note of what it read, the notify cooldown, the attention
        clocks, and the model store's reading. A kill keeps that reading because a reopen resumes
        the same conversation and `_respawn` reuses it, but nothing draws an evicted row, and a
        reopen relearns its model from its own first statusline. Never forgotten here: the icon (a
        recreated name keeps its pick) and the undo list, which has its own bound."""
        ended_rows.drop(session)
        store.forget(session)
        verdict_left_row(session, "expired")  # after the store's clear: OpenWorkReactions.landed owns why
        model_store.forget(session)
        transcripts.forget(session)
        prompt_images.forget(session)
        judged_from.pop(session, None)
        notifier.forget(session)
        forget_attention(session)

    def session_ended(session: str, *, live: set[str] | None = None) -> None:
        """THE one place an end is marked: `kill_session_now` (killed, and already gone, so the
        LEAD's verified close too) and the snapshot pass's names gone while tmux stayed up. The row
        stays (ENDED_ROWS_MAX owns why); the oldest ended past the bound are forgotten. One evicted
        name that holds a live session again (re-created outside /spawn) is not ended, so it keeps
        its row. `live` is the caller's tmux listing, when it has one."""
        engines_look()
        evicted = ended_rows.mark(session)
        if not evicted:
            return
        holding = live if live is not None else set(list_tmux_sessions())
        for name in evicted:
            if name not in holding:
                forget_reported(name)

    def forget_ended_session(session: str, *, killed: bool) -> None:
        # The store's clear first: OpenWorkReactions.landed owns why.
        store.void_open_work(session)
        verdict_left_row(session, "expired")
        session_ended(session)
        if auto_names is not None:
            auto_names.forget(session)
        if stars is not None:  # a no-op when `file_close` took it into the closed entry
            stars.forget(session)
        if pauses is not None:
            pauses.forget(session)
        if scheduled is not None:
            scheduled.forget(session)
        if killed and missions is not None:
            missions.forget(session)
        if killed and next_steps is not None:  # held for the press that killed it (next_step.py `forget`)
            next_steps.forget(session)
        if work_trees is not None:
            work_trees.forget(session)

    def kill_session_now(session: str, by: str, still: Callable[[], bool] | None = None) -> tuple[int, dict]:
        """Kill ONE tmux session and forget it in every store a close owes. POST /kill-session, the
        LEAD's verified close (lead/close.py) and a playbook run's two closes (playbooks/engine.py)
        all end a session here, so none can skip one. `still` is asked right before the kill, and a
        no is a 409 that touched nothing: it is for a caller that chose the session by more than its name."""
        # '=' prefix = exact match; a bare -t would prefix-match some OTHER
        # session when the named one is already gone.
        # The record is filed and forgotten inside the fence, with the kill: session_records.py
        # § A LISTING IS EVIDENCE ONLY IF NO NAME MOVED UNDER IT — see the note there.
        with moving_names():
            if still is not None and not still():
                return 409, {"error": "that session is not the one it was a moment ago"}
            result = subprocess.run(
                ["tmux", "kill-session", "-t", f"={session}"],
                capture_output=True,
                text=True,
                check=False,
            )
            # Killed on purpose: nothing to bring back after a reboot — but
            # it IS the undo list's, until it ages out. Filed FIRST, while
            # the name store still holds the label the rack showed.
            if result.returncode == 0 and records is not None:
                file_close(session, records.get(session), "killed")
                records.forget(session)
        stderr = result.stderr or ""
        if result.returncode == 0:
            click.echo(f"tldrack: killed tmux session '{session}' via {by}")
            # A `+ NEW` reusing this name is a genuinely new agent, and must
            # not start life muted by the cooldown its predecessor earned.
            notifier.forget(session)
            forget_attention(session)
            # A prompt nobody will send; the sent pictures stay with the ended row (`forget_reported`).
            prompt_images.clear_drafts(session)
            forget_ended_session(session, killed=True)
            notify_snapshot()
            return 200, {"ok": True, "killed": True}
        if "can't find session" in stderr or "no server running" in stderr:
            forget_ended_session(session, killed=False)
            # Already gone (or no tmux server at all) — the caller's goal
            # state is met, so this is success, just nothing to do.
            return 200, {"ok": True, "killed": False, "detail": "session not found"}
        return 500, {"error": (stderr or "tmux kill-session failed").strip()}

    launch_directories = LaunchDirectories(start_dir)

    def codex_hook_refusal(profile_id: str) -> str | None:
        profile = profiles.get(profile_id) if profiles else None
        if (
            profiles
            and profile
            and profile.kind == "codex"
            and profiles.hooks_missing(profile, bridge_info.get("status_port") or 0, {"codex": CODEX_REPLY_EVENTS})
        ):
            return (
                f"{profile_id} needs updated prompt and tool hooks. Run `tldrack hooks --install --profile {profile_id}` "
                "and review them in Codex with /hooks before launching."
            )
        return None

    def spawn_session_now(name: str, *args: Any, **options: Any) -> tuple[int, dict]:
        """`start_session` with its name held for as long as it runs: session_starts.py owns why. POST /spawn, the LEAD
        launch and every session the bridge starts itself come through here."""
        with starts.claim(name) as mine:
            if not mine:
                return 409, {"ok": False, "error": f"a session named '{name}' is starting"}
            return start_session(name, *args, **options)

    def start_session(
        name: str,
        profile_id: str,
        prompt: object,
        lineage_for: Callable[[], dict],
        by: str,
        *,
        auto: bool = False,
        model: object = None,
        subagent_model: object = None,
        permission_mode: object = None,
        cwd: str | None = None,
        session_id: str | None = None,
        title: str | None = None,
        listed: Callable[[str], Collection[str] | None] = lambda _name: None,
    ) -> tuple[int, dict]:
        """Start a NEW tmux session on a resolved profile, for `spawn_session_now` alone.
        `lineage_for` runs only after the name is known to be free (it may stamp a legacy parent).
        `session_id`: the conversation id a Claude launch starts with (`--session-id`), the LEAD launch's only:
        its key is bound to that conversation before the agent exists (lead/keys.py owns why).
        `model` / `subagent_model`: owned by profiles.py § LAUNCH MODELS — see the note there.
        `permission_mode`: owned by profiles.py (`PERMISSION_ARGS`) — see the note there.
        `title`: what the session is for, in words someone wrote. It is the row's label, for good and with no
        model call, where the prompt would only name the rack's own fixed line.
        `listed`: the live sessions the caller has just read, if they can speak for this name (`picked_sessions`), or None to
        list them here. tmux itself still refuses a name that was taken since."""
        profile = profiles.get(profile_id) if profiles is not None else None
        if profile is None or profiles is None:
            return 400, {"ok": False, "error": f"unknown profile '{profile_id}'"}
        refused = profiles.launch_refusal(profile_id)
        if refused:
            return 400, {"ok": False, "error": refused}
        if prompt is not None:
            prompt_error = spawn_prompt_error(prompt, profile.kind)
            if prompt_error:
                return 400, {"ok": False, "error": prompt_error}
        if not profiles.cli_found(profile_id):
            return 503, {"ok": False, "error": f"the `{profile.kind}` CLI was not found"}
        model_refused = profiles.model_refusal(profile_id, model, subagent_model)
        if model_refused:
            return 400, {"ok": False, "error": model_refused}
        if permission_mode is not None:
            mode_refused = profiles.permission_refusal(profile_id, permission_mode)
            if mode_refused:
                return 400, {"ok": False, "error": mode_refused}
        if session_id is not None and (profile.kind != "claude" or not conversation_ok(session_id)):
            return 400, {"ok": False, "error": "a launch names its conversation only for Claude, and only as a uuid"}
        live = listed(name)
        if name in (list_tmux_sessions() if live is None else live):
            return 409, {"ok": False, "error": f"a session named '{name}' already exists"}
        try:
            lineage = lineage_for()
        except ValueError as err:
            return 400, {"ok": False, "error": str(err)}
        # The name is free, so whatever the stores still hold under it
        # describes a PREVIOUS occupant — a reused `vc-3` must not open
        # wearing the last one's state, transcript binding or Opus label
        # (merge_snapshot's model fallback reads the disk store). Forgotten
        # BEFORE the spawn so a first hook from the new agent is never
        # wiped behind it. The icon is kept: a recreated name keeps its pick.
        forget_reported(name)
        if auto_names is not None:
            auto_names.forget(name)
        if next_steps is not None:
            next_steps.forget(name)
        if stars is not None:  # unlike the icon: a star is the earlier conversation's (stars.py)
            stars.forget(name)
        if pauses is not None:  # and so is a pause (pauses.py)
            pauses.forget(name)
        if scheduled is not None:
            scheduled.forget(name)
        if missions is not None:
            missions.forget(name)
        if records is not None:
            records.forget(name)
        if work_trees is not None:
            work_trees.forget(name)
        cwd = cwd or (start_dir if start_dir and os.path.isdir(start_dir) else str(Path.home()))
        try:
            result = subprocess.run(
                profiles.spawn_argv(
                    profile_id,
                    name,
                    cwd,
                    # `=`-attached, before the prompt: never read as a flag's value (profiles.py `resume_args`).
                    [*([f"--session-id={session_id}"] if session_id else []), *([prompt] if prompt else [])],
                    lineage=lineage,
                    model=model,
                    subagent_model=subagent_model,
                    permission_mode=permission_mode,
                ),
                capture_output=True,
                text=True,
                timeout=SPAWN_TIMEOUT_SECONDS,
                check=False,
            )
        except ValueError as err:
            return 400, {"ok": False, "error": str(err)}
        except subprocess.TimeoutExpired:
            return 500, {"ok": False, "error": "tmux new-session timed out"}
        except OSError as err:
            return 503, {"ok": False, "error": f"could not run tmux ({err})"[:200]}
        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            if "duplicate session" in stderr.lower():
                # Lost a race the probe above could not see — same answer.
                return 409, {"ok": False, "error": f"a session named '{name}' already exists"}
            return 500, {"ok": False, "error": (stderr or "tmux new-session failed")[:300]}
        click.echo(f"tldrack: spawned '{name}' on profile '{profile_id}'{' (auto)' if auto else ''} ({by})")
        notify_snapshot()
        body: dict = {"ok": True, "session": name, "profile": profile_id}
        if auto:
            body["auto"] = True
        if model:
            body["model"] = model
        if subagent_model:
            body["subagent_model"] = subagent_model
        if permission_mode:
            body["permission_mode"] = permission_mode
        if title is not None and auto_names is not None:
            taken = topic_taken(name)
            auto_names.title(name, title_label(title, taken, topic_directories(name)) or title_label("playbook step", taken))
        elif prompt:
            note_prompt(name, prompt)
        if prompt:
            body["prompt"] = True
        return 201, body

    # Two presses landing together must not mint the same `vc-N`: the name is picked and taken under this.
    generated_name_lock = threading.Lock()

    def start_generated_session(
        profile_id: str,
        prompt: str,
        lineage_for: Callable[[], dict],
        by: str,
        cwd: str,
        title: str | None = None,
        *,
        permission_mode: str | None = None,
    ) -> tuple[int, dict]:
        """`spawn_session_now` under the next free `vc-N`, for a session the bridge starts on AUTO."""
        with generated_name_lock:
            taken = set(list_tmux_sessions()) | {row.get("session") for row in snapshot_payload().get("sessions") or []}
            name = next_generated_name(taken)
            if name is None:
                return 409, {"ok": False, "error": "no free session name is left"}
            return spawn_session_now(
                name, profile_id, prompt, lineage_for, by, auto=True, cwd=cwd, title=title, permission_mode=permission_mode
            )

    def start_asked_session(
        text: str, requested: object, by: str, *, stamp: Mapping[str, str] | None = None, title: str | None = None
    ) -> tuple[int, dict]:
        """A session started for a request the rack wrote, `text` its first prompt. AUTO among the accounts
        whose CLI takes one, a saved launch directory, a generated name (plan_ask.py § A NEW SESSION owns
        why each). `stamp` is added to its lineage."""
        if profiles is None:
            return 503, {"ok": False, "error": "this bridge has no launch profiles"}
        if len(text) > SPAWN_PROMPT_MAX:
            return 400, {"ok": False, "error": "that request is too long to start a session with"}
        try:
            cwd = launch_directories.resolve(requested)
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}
        profile_id = profiles.pick_launch(kinds=PROMPT_KINDS)
        if profile_id is None:
            return 503, {"ok": False, "error": "no account can start a session right now"}
        status, body = start_generated_session(
            profile_id, text, lambda: {**profiles.prepare_lineage(None), **(stamp or {})}, by, cwd, title
        )
        if status >= 400:
            return status, {"ok": False, "error": f"no session started: {body.get('error') or 'spawn failed'}"}
        return 201, {"ok": True, "session": body.get("session"), "started": True, "profile": body.get("profile"), "cwd": cwd}

    def start_plan_session(text: str, fresh: dict) -> tuple[int, dict]:
        """NEW PLAN / IMPORT PLAN into a session started for it. Every answer carries the line, so the page can
        offer a refused one to copy, or to put in a live session."""
        status, body = start_asked_session(text, fresh.get("cwd"), "PLANS page", stamp={"purpose": "plan"})
        return status, {**body, "text": text}

    def start_describe_session(text: str, directory: str, playbook: str | None) -> tuple[int, dict]:
        """DESCRIBE IT, and ASK about a playbook (playbooks/ask.py). Named by a fixed title: no model reads the operator's words
        for a label."""
        stamp = {"purpose": playbook_writers.PURPOSE, **({"playbook": playbook} if playbook is not None else {})}
        title = "playbook request" if playbook is not None else "playbook draft"
        return start_asked_session(text, directory, "PLAYBOOKS page", stamp=stamp, title=title)

    def describing_now() -> list[dict]:
        labels = auto_names.get_all() if auto_names is not None else {}
        panes = list_tmux_sessions()
        recover_codex_asks(panes)  # the page may be the first to look after a restart
        return playbook_writers.writers(panes, store.list(), labels)

    def restamp_lineage(session: str, stamp: dict) -> bool:
        """Set a live session's `@vc_lineage` (lead adopt: the fresh lead wears its run's identity)."""
        try:
            done = subprocess.run(["tmux", *lineage_args(session, stamp)[1:]], capture_output=True, timeout=3, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return False
        notify_snapshot()
        return done.returncode == 0

    def ranked_profiles() -> list[str]:
        pick = snapshot_payload().get("launch_pick") or {}
        return [row["id"] for row in ranked_accounts(pick)]

    # The decision inbox (rung 2) stands alone; the LEAD is its first source and needs the profiles.
    decision_inbox = Inbox(rack_db) if rack_db is not None else None
    # Shared memory lives in the same file (shared_memory.py); the `shared_memory` switch gates its routes.
    memory_store = MemoryStore(rack_db) if rack_db is not None else None

    # The saves behind the Settings page's presses: one each for its route and for an accepted request
    # (settings_requests.py), so both have the same side effects. Each raises what its owner raises.

    def save_features(body: object) -> dict:
        view = switches.save(body)
        diagnostics.clear_if_off()
        if not switches.on(SESSION_INSPECTOR):
            loads.clear()
        if review_service is not None and not switches.on(ADVERSARIAL_REVIEW):
            review_service.switched_off()
        if auto_reviews is not None:
            auto_reviews.switched()
        if lesson_service is not None:
            lesson_service.switched()
        if fix_finisher is not None:
            fix_finisher.wake()
        if session_tells is not None:
            try:
                session_tells.switched()
            except sqlite3.Error as err:  # the switch is saved, and a line that waits still asks it before it is typed
                click.echo(f"  tell: what waits was not taken back ({type(err).__name__})", err=True)
        click.echo(f"  features: off → {', '.join(switches.off_keys()) or 'nothing'}")
        return view

    def save_next_step(mode: Any) -> bool:
        assert next_steps is not None
        changed = next_steps.set_mode(mode)
        if changed:
            click.echo(f"  next-step: mode → {next_steps.mode}")
        return changed

    def save_pushes(enabled: bool) -> dict:
        state = notifier.set_enabled(enabled)
        if state["configured"]:
            click.echo(f"tldrack: phone notifications {'enabled' if state['enabled'] else 'disabled'}")
        return state

    def save_metrics(enabled: bool) -> None:
        status, answer = metrics_response(rack_metrics, "settings", body={"enabled": enabled})
        if status != 200:
            raise SettingRefused(str(answer["error"]))

    def save_profile(save: Callable[[ProfileRegistry], dict]) -> dict:
        assert profiles is not None
        state = save(profiles)
        notify_snapshot()
        return state

    def setting_entries() -> list[Setting]:
        """The catalogue (settings_catalogue.py), each part read as it is now. One that cannot be read is left out."""
        readers: list[Callable[[], list[Setting]]] = [
            lambda: feature_settings(switches, save_features),
            lambda: [notify_setting(notifier, save_pushes)],
            lambda: launch_folder_settings(launch_directories),
        ]
        if next_steps is not None:
            readers.append(lambda: [next_step_setting(next_steps, save_next_step)])
        if rack_metrics is not None:
            readers.append(lambda: [rack_metrics_setting(rack_metrics, save_metrics)])
        if profiles is not None:
            readers.append(
                lambda: profile_settings(
                    profiles,
                    lambda body: save_profile(lambda registry: registry.launch_settings.save(body)),
                    lambda body: save_profile(lambda registry: registry.availability.save(body)),
                )
            )
        if auto_reviews is not None:
            readers.append(partial(auto_review_limit_settings, auto_reviews))
        if setting_offers is not None:
            readers.append(setting_offers.entries)
        found: list[Setting] = []
        for read in readers:
            try:
                found.extend(read())
            except (ValueError, OSError, sqlite3.Error) as err:
                click.echo(f"  settings: a part could not be read ({type(err).__name__})", err=True)
        return found

    def live_lineages() -> dict[str, str] | None:
        """The live sessions by the id of their lineage, or None when tmux could not be read."""
        panes = read_tmux_sessions()
        if panes is None:
            return None
        return {pane["lineage"]["id"]: name for name, pane in panes.items() if pane.get("lineage") and not pane.get("exited")}

    if rack_db is not None:
        settings_desk = SettingsDesk(
            entries=setting_entries,
            store=SettingsRequestStore(rack_db),
            reports=BrowserReports(),
            log=click.echo,
            changed=notify_snapshot,
            live=live_lineages,
            process=secrets.token_hex(8),
        )

    def running_turn(session: str) -> object:
        """The id of the entry that opened the turn `session` is in now, or None when the bridge cannot be sure: the
        turn is over, or the last transcript read is not of the conversation its hooks name (a CLI whose transcript is
        not read, Codex today, started where Claude ran)."""
        if asks.turn_state(store.get(session)) not in ("busy", "attention"):
            return None
        opening = transcripts.turn_opening(session) or {}
        conversation = hooked_conversation(session)
        return opening.get("uuid") if conversation is not None and opening.get("sessionId") == conversation else None

    # Asked by a page, and by a fix job that merged by itself.
    landed_fixes = LandedFixes(
        run_gh,
        lambda key: lead_service.repository_root(key) if lead_service is not None else None,
        keys=lambda: lead_service.repository_keys() if lead_service is not None else (),
    )

    # Findings (findings.py) are in it too, behind the same switch.
    finding_routes = (
        FindingRoutes(
            FindingStore(rack_db),
            role_of=lambda session: lead_service.role_of(session) if lead_service is not None else None,
            turn_of=running_turn,
            summaries=lambda: checklists.summaries() if checklists is not None else {},
            landed=landed_fixes,
            decided=lambda finding: fix_service.decided(finding) if fix_service is not None else None,
        )
        if rack_db is not None
        else None
    )

    def hooked_conversation(session: str) -> object:
        return ((records.get(session) if records is not None else None) or {}).get("agent_session_id")

    def rollout_of(profile: object, conversation: str) -> str | None:
        account = profiles.describe(profile) if profiles is not None else None
        source = find_source("codex", conversation, account["config_dir"]) if account is not None else None
        return source.path if source is not None else None

    # A finished turn's reviews (review_service.py), in the same file, on a switch of their own. Shared memory's holds back
    # only their findings.
    review_sources = ReviewSources(
        rows=turn_rows_now,
        conversation_of=hooked_conversation,
        transcripts=transcripts,
        checklists=checklists,
        kind_of=profiles.kind_of if profiles is not None else (lambda _profile: None),
        rollout_of=rollout_of,
    )
    review_pulls = PullReviews(
        review_sources, run_gh, known=lambda row: auto_reviews.known(row) if auto_reviews is not None else ()
    )
    review_service = (
        ReviewService(
            ReviewStore(rack_db),
            review_sources,
            review_setup if review_setup is not None else lambda: ReviewSetup(client=None),
            FindingStore(rack_db),
            on=lambda: switches.on(ADVERSARIAL_REVIEW),
            findings_on=lambda: switches.on(SHARED_MEMORY),
            pulls=review_pulls,
            leaving=lambda: control.requested or (updater is not None and updater.leaving()),
        )
        if rack_db is not None
        else None
    )

    # A review of each new pull request, with no press (auto_reviews.py), on a switch of its own. STARTED only by
    # start_status_server, as every engine is.
    if rack_db is not None and review_service is not None:
        auto_reviews = AutoReviews(
            AutoReviewStore(rack_db),
            review_service,
            review_sources,
            review_pulls,
            switches.on,
            worked=worked_pulls,
            lead=lambda: lead_service.reviews if lead_service is not None else None,
            restart_held=updater.restart_held if updater is not None else lambda: False,
            log=lambda message: click.echo(message, err=True),
        )
        review_service.auto, review_service.ended = auto_reviews, auto_reviews.review_ended
    if freshness is not None and review_service is not None:
        freshness.also_busy("reviews", review_service)

    # Lessons from finished LEAD runs (lessons/service.py), in the same file, on a switch of their own. The LEAD service has two
    # things of them, what a worker's own brief shows and that worker's word that one is wrong: a run ends the same whatever
    # becomes of this, and what a step is given is stored beside its first spawn with no word to its lead (lessons/assign.py).
    def start_reflection(text: str, lineage: Mapping[str, object], repository: str) -> tuple[int, dict]:
        """REFLECT and MAKE A LESSON (lessons/session.py): a session on AUTO, in the repository while the worktree plugin serves it."""
        profile_id = profiles.pick_launch(kinds=PROMPT_KINDS) if profiles is not None else None
        if profile_id is None:
            return 503, {"ok": False, "error": "no account can start a session right now"}
        root = lead_service.repository_root(repository) if lead_service is not None else None
        try:
            cwd = root if root is not None and os.path.isdir(root) else launch_directories.resolve(None)
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}
        return start_generated_session(profile_id, text, lambda: dict(lineage), "REFLECT", cwd, REFLECTION_TITLE)

    def reflection_answered(lineage: str) -> None:
        if reflection_closer is not None:
            reflection_closer.answered(lineage)

    lesson_service: LessonService | None = None
    if rack_db is not None:
        reader = (
            lesson_reader(ReflectionRack(start_reflection, live_lineages, reflection_answered))
            if lesson_reader is not None
            else SessionReader(
                ReflectionRack(lambda *_asked: (503, {}), live_lineages, reflection_answered), rack_db.path.parent / "reflections"
            )
        )
        store_of_lessons = LessonStore(rack_db, rack_db.path.parent / "runs")
        lesson_service = LessonService(
            store_of_lessons,
            reader,
            on=lambda: switches.on(LEAD_LESSONS),
            problems_on=lambda: switches.on(SHARED_MEMORY),
            serves=lambda repository: lead_service is not None and lead_service.repository_root(repository) is not None,
            unproven=landed_fixes.unproven,
        )

    def lesson_answer(answer: Callable[[], dict]) -> tuple[int, dict]:
        try:
            return 200, answer()
        except LessonRefused as refused:
            return refused.status, refused.reply()
        except sqlite3.Error:
            # No `code`, as for a review: nobody knows whether it landed, so the page rereads and a worker says it again.
            return 500, {"ok": False, "error": "the lesson store cannot be used right now"}

    def lesson_wrong(said: Mapping[str, object], worker: tuple[str, str] | None) -> tuple[int, dict]:
        if lesson_service is None:
            return 503, {"ok": False, "error": "no lesson store on this bridge"}
        return lesson_answer(partial(lesson_service.wrong, said, worker))

    # What starts the steps of a playbook run (playbooks/engine.py), in the same file, on a switch of its own. Built here,
    # STARTED only by start_status_server, as the LEAD watcher is.
    if rack_db is not None and profiles is not None:
        launch_profiles = profiles

        def stamped_sessions(purpose: str | None, *, open_work_keeps: bool = True) -> dict[str, LiveSession] | None:
            """The live sessions of this purpose by their lineage, for the engines, or with None those of any. Off the tmux
            stamps and the reported states alone: a pass must not cost a whole snapshot.

            One is KEPT, so that no engine closes it by itself, while somebody has it open in a terminal, while it is starred
            or paused, while a question of it is open or (`open_work_keeps`) Laya says that work is, and while a session it
            started is there."""
            panes = read_tmux_sessions()
            if panes is None:
                return None
            reported = {row["session"]: row for row in asks.turn_rows(store.list())}
            wanted = {*(stars.get_all() if stars is not None else ()), *(pauses.active() if pauses is not None else ())}
            parents = {(pane.get("lineage") or {}).get("parent_id") for pane in panes.values()}
            live = {}
            for name, pane in panes.items():
                stamp, row = pane.get("lineage") or {}, reported.get(name) or {}
                if stamp.get("id") and purpose in (None, stamp.get("purpose")):
                    state, prompted = row.get("state") or "unknown", bool(row.get("prompted"))
                    live[stamp["id"]] = LiveSession(
                        name,
                        state,
                        prompted,
                        ended=bool(pane.get("exited")),
                        began=max(store.turn_began(name), pane.get("created_at") or 0),
                        kept=bool(pane.get("attached") or row.get("asking") or (open_work_keeps and row.get("open_work")))
                        or name in wanted
                        or stamp["id"] in parents,
                        tasks=(tasks["done"], tasks["total"]) if (tasks := row.get("tasks")) else None,
                    )
            return live

        def auto_account(kinds: tuple[str, ...], refusal: Callable[[str], str | None] = lambda _profile_id: None) -> str | None:
            """AUTO's account of these CLIs, or None. `pick_launch` names one that would refuse, or one with no room left,
            when it has no better: an operator who presses can judge that, and what an engine starts by itself waits."""
            chosen = launch_profiles.pick_launch(permission_mode=WORKER_PERMISSION_MODE, kinds=kinds, hook_refusal=refusal)
            if (
                chosen is None
                or launch_profiles.kind_of(chosen) not in kinds
                or refusal(chosen) is not None
                or launch_profiles.permission_refusal(chosen, WORKER_PERMISSION_MODE) is not None
            ):
                return None
            ranking = (snapshot_payload().get("launch_pick") or {}).get("ranking") or []
            return None if any(row.get("id") == chosen and row.get("spent") for row in ranking) else chosen

        def claude_accounts() -> SkillAccounts:
            """Whose skills a step can have: an account that is paused, or that cannot run a turn, starts none."""
            out = account_standing.by_profile()
            able = [
                launch_profiles.describe(one) or {}
                for one in launch_profiles.ids()
                if one not in out and launch_profiles.cli_found(one) and not launch_profiles.launch_refusal(one)
            ]
            roots = [one["config_dir"] for one in able if one.get("kind") == "claude" and one["config_dir"]]
            return SkillAccounts(launch=roots, known=launch_profiles.claude_roots())

        def holds_work(session: str) -> bool:
            if holds_draft(capture_pane(session) or ""):
                return True
            stands = next((row.get("cwd") for row in store.list() if row["session"] == session), None)
            path = works_in(session, stands)
            return path is not None and bool((pull_request_view(path) or {}).get("open"))

        # Closes the reflections that have answered (lessons/closer.py). STARTED only by start_status_server, as the engines are.
        reflection_closer = ReflectionCloser(
            DoneSessions(
                partial(stamped_sessions, None, open_work_keeps=False),
                lambda session, still: kill_session_now(session, "its answered reflection", still),
                lambda session: holds_draft(capture_pane(session) or ""),
            ),
            log=lambda message: click.echo(message, err=True),
        )

        def start_playbook_session(start: PlaybookStart) -> tuple[int, dict]:
            return start_generated_session(
                start.profile,
                start.prompt,
                lambda: start.lineage,
                "playbook run",
                start.directory,
                start.title,
                permission_mode=WORKER_PERMISSION_MODE,
            )

        playbook_engine = PlaybookEngine(
            PlaybookStore(rack_db),
            PlaybookRack(
                sessions=partial(stamped_sessions, "playbook"),
                resolve=launch_directories.resolve,
                pick=auto_account,
                spawn=start_playbook_session,
                close=lambda session, still: kill_session_now(session, "its playbook run", still),
                on=lambda: switches.on(PLAYBOOKS),
                closes=lambda: switches.on(PLAYBOOK_CLOSE),
                holds=holds_work,
                changed=notify_snapshot,
                board=partial(change_hints.changed, "playbooks"),
                log=lambda message: click.echo(message, err=True),
            ),
        )
        playbook_routes = PlaybookRoutes(
            playbook_engine, launch_directories.view, claude_accounts, start_describe_session, describing_now
        )

    # Which turn ran `tldrack turn result`. Every hook tells it, and it knows nothing of the map (turn_witness.py).
    def reread_transcript(session: str) -> None:
        if transcripts.refresh(session):
            notify_snapshot()

    turn_witness = TurnWitness(
        opening=transcripts.turn_opening,
        reread=reread_transcript,
        running=lambda session: asks.turn_state(store.get(session)) in ("busy", "attention"),
    )

    # The project map (project_map/routes.py). Only a request or a prompt asks it, never a timer or snapshot.
    map_routes: MapRoutes | None = None
    card_routes: CardRoutes | None = None
    card_prompts: CardPrompts | None = None
    map_assignment: MapAssignment | None = None
    if rack_db is not None and plans is not None:
        map_books = PlaybookStore(rack_db)
        map_store = MapStore(
            rack_db,
            lambda: lead_service.served_repositories() if lead_service is not None else None,
            saved=partial(saved_reports, rack_db),
        )
        map_store.clean_erased()  # only what an erase that was stopped half way still owes the file (project_map/store.py)
        # What only the operator is shown beside a tree (project_map/visibility.py), each kind under the switch of its own part.
        tried_switches = {"finding": SHARED_MEMORY, "review": ADVERSARIAL_REVIEW, "lesson": LEAD_LESSONS}
        tried_stores = TriedStores(
            FindingStore(rack_db),
            ReviewStore(rack_db),
            LessonStore(rack_db, rack_db.path.parent / "runs"),
            on=lambda kind: switches.on(tried_switches[kind]),
        )

        def saved_pull_index(repository: Repository) -> PrIndex | None:
            """The worktree plugin's saved list of one repository's pull requests. None while no such plugin is mounted."""
            saved = getattr(capability("worktree"), "pull_request_index", None)
            return saved(repository.key) if callable(saved) else None

        map_rack = MapRack(
            map_store,
            LeadRuns(rack_db),
            plans,
            on=lambda: switches.on(PROJECT_MAP),
            ledger=ledger_dir,
            tried=tried_stores,
            handoffs=Handoffs(playbook_routes) if playbook_routes is not None else None,
            # Whoever else holds evidence of a project (project_map/history_sources.py), each only while its own part is on.
            owners=lambda: HistoryOwners(
                index=saved_pull_index,
                books=lambda: map_books if switches.on(PLAYBOOKS) else None,
                ledger=decisions,
                coordinator=cast("Coordinator | None", capability("coordinator")),
            ),
        )
        map_routes = MapRoutes(map_rack, log=lambda message: click.echo(message, err=True))
        card_prompts = CardPrompts(map_rack)
        card_routes = CardRoutes(map_rack, log=lambda message: click.echo(message, err=True))
        map_assignment = MapAssignment(map_rack, log=lambda message: click.echo(message, err=True))

    if decision_inbox is not None:
        decision_inbox.on_resolved(inbox_settles_ask)
    if decision_inbox is not None and decisions is not None:
        decision_inbox.on_resolved(decisions.record_inbox)
    if decision_inbox is not None and profiles is not None:
        step_lessons = (
            StepLessons(lesson_service.store, on=lambda: switches.on(LEAD_LESSONS)) if lesson_service is not None else None
        )
        lead_runs = LeadRuns(
            rack_db,
            first_spawn=[hears for hears in (step_lessons, map_assignment) if hears is not None],
            before_spawn=map_assignment.prepare if map_assignment is not None else None,
        )
        plan_of = plans.get if plans is not None else (lambda _key: None)
        final_review = FinalReview(
            lead_runs,
            lambda: lead_service.reviews,
            review_service.store if review_service is not None else None,
            FindingStore(rack_db),
            plan_of=plan_of,
            findings_on=lambda: switches.on(SHARED_MEMORY),
            checkout=lambda run, fetch: lead_service.checkout_of(run, fetch),
        )
        lead_service = LeadService(
            runs=lead_runs,
            inbox=decision_inbox,
            typist=PaneTypist(rack_db, log=lambda message: click.echo(message, err=True)),
            gate=SubscriptionGate(profiles),
            run_root=rack_db.path.parent / "runs",
            models=LeadModels(),
            # LEAD STALLED's threshold: lead/stall.py `STALL_ENV`, five minutes unless the operator says otherwise.
            stall_seconds=lead_stall.environ_threshold(lambda message: click.echo(message, err=True)),
            bridge=LeadBridge(
                rows=turn_rows_now,
                worker_turn_end=lambda session: store.latest_turn(session)[0],
                last_tool_denied=lambda session, ended: transcripts.last_tool_denied(session, store.turn_began(session), ended),
                summaries=lambda: snapshot_payload().get("profiles") or [],
                ranked=ranked_profiles,
                accounts=lambda: account_lines(snapshot_payload(), time.time()),
                kind_of=profiles.kind_of,
                prepare_lineage=profiles.prepare_lineage,
                spawn=lambda name, profile_id, prompt, lineage, conversation=None, **options: spawn_session_now(
                    name, profile_id, prompt, lambda: lineage, "LEAD launch", session_id=conversation, **options
                ),
                permission_refusal=profiles.permission_refusal,
                model_refusal=profiles.model_refusal,
                hook_refusal=codex_hook_refusal,
                kill=lambda session: kill_session_now(session, "the LEAD's verified close"),
                restamp=restamp_lineage,
                relineaged=lambda old, new: session_tells.relineaged(old, new) if session_tells is not None else None,
                worktree=lambda: capability("worktree"),
                closing=transcripts.closing_text,
                notify=lambda title, body: notifier.send_event(title, body),
                page=lambda title, body: notifier.send_event(title, body, tags="rotating_light", priority=PRIORITY_HIGH),
                git=run_git,
                gh=run_gh,
                start_dir=start_dir,
                label_lead=label_from_title,
                label_worker=note_prompt,
                worker_label=lambda session: auto_names.get_all().get(session) if auto_names is not None else None,
                push_name=lambda session: push_labels().get(session),
                parked_pane=lambda conversation: arbiter.parked_pane(conversation),
                on_change=notify_snapshot,
                on_shown=lead_changed,
                log=lambda message: click.echo(message, err=True),
                plan_for_path=plans.plan_for_path if plans is not None else (lambda path: None),
                result_hint=card_prompts.worker if card_prompts is not None else (lambda run, kind: None),
                shown_context=partial(shown_context, map_routes.rack) if map_routes is not None else None,
                lessons_for=step_lessons.shown if step_lessons is not None else (lambda run, step: []),
                lesson_wrong=lesson_wrong,
            ),
            keys=LeadKeys(lead_runs.db, lead_key_dir()),
            reviews=LeadReviews(
                lead_runs,
                review_service,
                plan_of=plan_of,
                callbacks=ReviewCallbacks(end=final_review.at_end),
                log=lambda message: click.echo(message, err=True),
            ),
        )
        StepReviews(
            lead_service,
            review_sources,
            plan_of=plan_of,
            log=lambda message: click.echo(message, err=True),
        ).plug()

        # What starts the fix jobs (fixes/engine.py), under Shared memory's switch. STARTED only by start_status_server, as
        # the playbooks' engine is. Its first line is typed by the LEAD watcher's flush, which takes every session's.
        typist, subscription = lead_service.typist, lead_service.gate

        fix_worktrees = FixWorktrees(lambda: capability("worktree"), run_git)
        fix_engine = FixEngine(
            FixStore(lead_runs.db, fix_session_name, lessons_on=lambda: switches.on(LEAD_LESSONS)),
            FixRack(
                sessions=partial(stamped_sessions, "fix"),
                repositories=fix_worktrees.repositories,
                account=lambda: auto_account(PROMPT_KINDS, subscription.refusal),
                start=fix_worktrees.start,
                making=fix_worktrees.making,
                tell=lambda session, lineage: typist.queue(session, lineage, FIRST_BRIEF_KIND, FIX_FIRST_LINE),
                untell=lambda session: typist.drop_pending(session, "superseded", typed_too=True),
                close=lambda session, still: kill_session_now(session, "CLOSE SESSIONS of fix jobs", still),
                pulls=landed_fixes.answers,
                on=lambda: switches.on(SHARED_MEMORY),
                changed=notify_snapshot,
                log=lambda message: click.echo(message, err=True),
            ),
        )

        def session_directories() -> dict[str, str]:
            """Where each session that the rack still knows works or worked, by its lineage: a live one's own say comes last."""
            # Read in the order that a session moves in: this pass itself files one that is gone.
            live = [
                {**row, "cwd": (row.get("work_tree") or {}).get("path") or row.get("cwd")}
                for row in snapshot_payload().get("sessions") or []
            ]
            kept = list(records.not_live(()).values()) if records is not None else []
            left = [entry for _id, entry in reversed(closed.entries())] if closed is not None else []
            rows = [row for row in (*left, *kept, *live) if row.get("lineage") and row.get("cwd")]
            return {row["lineage"]["id"]: row["cwd"] for row in rows}

        def run_repository(run_id: str) -> str | None:
            try:
                return lead_runs.run(run_id).get("repo")
            except LeadError:
                return None  # an audit's stamp, or a store that was put back from before the run

        def type_to_fix(conn: sqlite3.Connection, session: str, lineage: str, line: str) -> None:
            typist.queue(session, lineage, "fix", line, conn=conn)

        # What merges a fix job that the operator started to finish by itself (fixes/finish.py). STARTED as the engine is.
        fix_finisher = FixFinisher(
            FixFinishes(fix_engine.store, lesson_service.store if lesson_service is not None else None),
            FinishRack(
                sessions=fix_engine.rack.sessions,
                turn=lambda session: FixTurn(*store.latest_turn(session)),
                gh=run_gh,
                git=run_git,
                slug=landed_fixes.slug,
                root=lead_service.repository_root,
                landed=landed_fixes.state,
                tell=type_to_fix,
                close=fix_engine.close_sessions,
                on=lambda: switches.on(SHARED_MEMORY),
                changed=notify_snapshot,
                log=lambda message: click.echo(message, err=True),
            ),
        )
        fix_service = FixService(fix_engine, fix_finisher, fix_worktrees.served, session_directories, run_repository)

        def remembered_stamps() -> list[tuple[str, dict]]:
            """The lineage stamps of the sessions this bridge still knows, live or gone."""
            kept = list(records.not_live(()).items()) if records is not None else []
            left = [(entry["session"], entry) for _id, entry in closed.entries()] if closed is not None else []
            return [(name, one["lineage"]) for name, one in (*left, *kept) if one.get("lineage")]

        # Messages between sessions (session_tell.py), typed by that same typist and flush.
        session_tells = SessionTells(
            typist,
            TellRack(
                panes=lambda: read_tmux_sessions(),
                rows=turn_rows_now,
                cli_of=lambda profile: launch_profiles.kind_of(profile) if isinstance(profile, str) else None,
                roles=lead_runs.run_roles,
                fixes=fix_engine.store.lineages,
                steps=lambda: playbook_engine.store.lineages() if playbook_engine is not None else (),
                remembered=remembered_stamps,
                paused=lambda: pauses.active() if pauses is not None else (),
                on=lambda: switches.on(SESSION_TELL),
                flush=lead_service.flush_now,
                log=click.echo,
            ),
            lead_runs.db.path.parent / TELLS_FOLDER,
        )

    def known_uses(kept: SessionRecordStore, lead_runs: LeadRuns) -> Known:
        """What this bridge knows of who works where (tree_use.py). A session that is gone keeps the tree its tools
        last acted in, when the store still holds it."""
        rows = snapshot_payload().get("sessions") or []
        live = {row["session"] for row in rows if row.get("live")}
        gone = kept.not_live(live)
        left = [
            (name, works_in(name, record.get("cwd")) or record.get("cwd"), record["last_seen"]) for name, record in gone.items()
        ]
        shut = [entry for _id, entry in closed.entries()] if closed is not None else []
        left += [(entry["session"], entry.get("cwd"), entry["closed_at"]) for entry in shut]
        transcripts, worked = newest_transcripts(profiles.claude_roots() if profiles is not None else [])
        talking = []
        for record in filter(None, map(kept.get, live)):
            account = profiles.describe(record.get("profile")) if profiles is not None else None
            conversation = record.get("agent_session_id")
            if account is not None and conversation:
                talking.append(find_transcript(account["config_dir"], conversation, account["kind"]))
        return Known(
            rows=rows,
            left=left,
            lanes=lead_lanes(lead_runs.runs(), lead_runs.steps),
            transcripts=transcripts,
            worked=worked,
            talking=[path for path in talking if path is not None],
        )

    # Without the session records or the LEAD store there is no telling who needs a tree, and unbound says exactly that.
    if tree_use is not None and records is not None and lead_service is not None:
        tree_use.bind(partial(known_uses, records, lead_service.runs))

    class StatusHandler(BridgeHandler):
        """The core's handler (guards, CORS, plugins, /snapshot) plus this
        bridge's own routes. Every route here runs behind the core's Host and
        Origin guards, because those live in do_GET/do_POST, not in the routes."""

        # The topic-label queue, reachable so a test can `drain()` it.
        topics = topic_namer
        # The suggested next step (next_step.py): started by start_status_server, drained by tests.
        suggester = next_steps
        # The attention telemetry queue and the stuck clocks, reachable for the same reason.
        signal_queue = signals
        stuck_detector = stuck
        phone = notifier

        server_version = "tldrack"
        # This bridge's own pages, and the origins the operator named (settings.py `allowed_origins`).
        # Which pages are answered: owned by tldrack/page_origins.py — see the note there.
        ALLOWED_ORIGINS = page_origins.served_origins(
            (bridge_info.get("port"), bridge_info.get("status_port")), settings.allowed_origins
        )
        # Sent on every response: a page here may be framed only by a page that may call it (framing.py).
        FRAME_POLICY = framing.frame_ancestors(ALLOWED_ORIGINS)
        refused_pages = page_origins.RefusedPages()
        # Both waits' shared cap, one per handler: owned by tldrack/wait.py — see the note there.
        WAIT_SLOTS = WaiterSlots()

        GET_ROUTES = {
            "/profile-availability": "_handle_get_profile_availability",
            "/profile-launch-settings": "_handle_get_profile_launch_settings",
            "/launch-directories": "_handle_get_launch_directories",
            "/features": "_handle_get_features",
            # Every setting, and what agents asked to change (settings_catalogue.py, settings_requests.py).
            "/settings": "_handle_get_settings",
            "/settings/requests": "_handle_get_settings",
            # What the sessions sent to each other, for the operator's page (session_tell.py).
            "/tells": "_handle_get_tells",
            "/pane-buttons": "_handle_get_pane_buttons",
            "/update": "_handle_get_update",
            # Shells out (`ps`, `lsof`) on every call, so it also refuses a no-cors browser GET.
            "/doctor": "_route_doctor",
            "/ws": "_handle_ws_proxy",
            # /events, /capture and both waits each cost real resources per call (an
            # SSE slot, a tmux shell-out, a held thread), so they additionally
            # refuse a no-cors browser GET — see _expensive_route_guard.
            "/events": "_route_events",
            "/activity": "_handle_activity",
            "/diagnostics": "_handle_diagnostics",
            "/notify": "_handle_notify_state",
            "/capture": "_route_capture",
            "/wait": "_route_wait",
            "/wait-any": "_route_wait_any",
            "/status": "_handle_get_status",
            "/restorable": "_handle_restorable",
            "/closed": "_handle_closed",
            "/permission/ledger": "_handle_permission_ledger",
            "/permission/stats": "_handle_permission_stats",
            "/topic-labels": "_handle_get_topic_labels",
            "/missions": "_handle_get_missions",
            "/costs": "_handle_get_costs",
            "/stats": "_handle_get_stats",
            "/rack-metrics": "_handle_rack_metrics",
            "/next-step": "_handle_get_next_step",
            "/decisions": "_handle_get_decisions",
            "/ledger/status": "_handle_ledger_status",
            "/ledger/search": "_handle_ledger_history",
            "/ledger/conversation": "_handle_ledger_history",
            "/ledger/threads": "_handle_ledger_history",
            "/ledger/rack-search": "_handle_rack_search",
            "/ledger/trial-arms": "_handle_trial_arms",
            "/lead/state": "_handle_lead_state",
            "/inbox": "_handle_inbox",
            "/inbox/tasks": "_handle_operator_tasks",
            "/decision-secret": "_handle_decision_secret",
            # The plan mirror (plans.py): every pushed plan, and one plan's page, sandboxed.
            "/plans": "_handle_plans",
            "/plan/page": "_handle_plan_page",
            # Which picture is `[Image #N]` in a session's prompts (session_images.py).
            "/session-images": "_handle_session_images",
            "/session-images/file": "_handle_session_image_file",
            # Shared memory (shared_memory.py): one key, or a page of a scope. Values are served here and nowhere else.
            "/memory": "_handle_get_memory",
            # Findings (findings.py): a page or one with its history, and the counts a folded section shows.
            "/findings": "_handle_get_findings",
            "/findings/counts": "_handle_finding_counts",
            # Fix jobs (fixes/service.py): the newest job of each problem, a page of jobs, a problem's repository, the counts.
            "/fixes": "_handle_get_fixes",
            "/fixes/counts": "_handle_fix_counts",
            # Reviews of a finished turn (review_service.py). Only `/reviews?id=` serves a report.
            "/reviews": "_handle_get_reviews",
            "/reviews/capability": "_handle_get_reviews",
            "/reviews/offer": "_handle_get_reviews",
            "/reviews/status": "_handle_get_reviews",
            "/reviews/auto": "_handle_get_reviews",
            # Lessons from finished LEAD runs (lessons/service.py): what is stored, how many wait for the operator, and
            # whether they helped.
            "/lessons": "_handle_get_lessons",
            "/lessons/counts": "_handle_get_lessons",
            "/lessons/comparison": "_handle_get_lessons",
            # Playbooks (playbooks/routes.py): the list with every open run, one playbook, or one run.
            "/playbooks": "_handle_get_playbooks",
            # The skills a Claude session started in one saved directory would have (playbooks/skills.py).
            "/playbooks/skills": "_handle_get_playbook_skills",
            # The project map (project_map/routes.py): the projects that are on.
            "/map": "_handle_get_map",
            # The script runner's recent runs, metadata only, behind its switch (rack_script/script_runs.py).
            "/script-runs": "_handle_script_runs",
            # May the calling pane run a script now: `tldrack run` asks before it prints or runs anything.
            "/script-runs/access": "_handle_script_run_access",
            # One run's trace, and the script it ran: explicit reads, behind the same switch.
            "/script-runs/trace": "_handle_script_run_read",
            "/script-runs/source": "_handle_script_run_read",
        }
        POST_ROUTES = {
            "/profile-availability": "_handle_save_profile_availability",
            "/profile-launch-settings": "_handle_save_profile_launch_settings",
            "/launch-directories": "_handle_save_launch_directories",
            "/features": "_handle_save_features",
            # A session's request for changes, from its pane, and its word that it takes one back. Neither changes a setting.
            "/settings/request": "_handle_settings_ask",
            "/settings/withdraw": "_handle_settings_ask",
            # The operator's decision, and what a page says of its own browser's settings, behind the secret.
            "/settings/decide": "_handle_settings_operator",
            "/settings/browser": "_handle_settings_operator",
            "/update": "_handle_post_update",
            "/images": "_handle_image",
            "/shutdown": "_handle_shutdown",
            "/kill-session": "_handle_kill_session",
            "/spawn": "_handle_spawn",
            "/profiles/install-hooks": "_handle_install_hooks",
            "/rename-session": "_handle_rename_session",
            "/restore": "_handle_restore",
            "/restore/forget": "_handle_restore_forget",
            "/reopen": "_handle_reopen",
            "/focus": "_handle_focus",
            "/session-icon": "_handle_session_icon",
            "/session-star": "_handle_session_star",
            "/session-pause": "_handle_session_pause",
            "/topic-labels": "_handle_post_topic_labels",
            "/missions": "_handle_post_missions",
            "/errors/fix": "_handle_error_fix",
            "/decisions/import": "_handle_decisions_import",
            "/rack-metrics/event": "_handle_rack_metric_event",
            "/rack-metrics/settings": "_handle_rack_metric_settings",
            "/next-step/event": "_handle_next_step_event",
            "/next-step/settings": "_handle_next_step_settings",
            "/ledger/ingest": "_handle_ledger_ingest",
            "/open-work/dismiss": "_handle_open_work_dismiss",
            "/open-work/snooze": "_handle_open_work_snooze",
            "/open-work/confirm": "_handle_open_work_confirm",
            "/open-work/read": "_handle_open_work_read",
            "/presence": "_handle_presence",
            "/notify": "_handle_notify",
            "/notify/test": "_handle_notify_test",
            "/notify/send": "_handle_notify_send",
            "/hook": "_handle_hook",
            "/usage": "_handle_usage",
            "/status": "_handle_post_status",
            # `tldrack plan`'s pushes and questions (plans.py; plan_cli.py is the caller).
            "/plan": "_handle_plan_push",
            "/plan/mine": "_handle_plan_mine",
            "/plan/led": "_handle_plan_led",
            # The PLANS page's verbs (plans.py, plan_ask.py).
            "/plan/forget": "_handle_plan_forget",
            "/plan/complete": "_handle_plan_complete",
            "/plan/ask": "_handle_plan_ask",
            # A session's own checklist (checklists.py; `tldrack plan sync <file.md>`, `plan tick`, `plan checklist`).
            "/checklist/sync": "_handle_checklist_sync",
            "/checklist/tick": "_handle_checklist_tick",
            "/checklist/mine": "_handle_checklist_mine",
            # Shared memory's compare-and-set writes (shared_memory.py).
            "/memory": "_handle_post_memory",
            # A session's finding and its fix claim, from its pane; the operator's grouping and decisions, behind the secret.
            "/findings": "_handle_post_finding",
            "/findings/fix": "_handle_finding_fix",
            "/findings/match": "_handle_finding_match",
            "/findings/action": "_handle_finding_action",
            # Which fixes have landed (fixes/landed.py): a read, by POST so that no link is in a URL.
            "/fixes/landed": "_handle_fixes_landed",
            # The operator's start, stop, limit and close of fix jobs, behind the secret.
            "/fixes/action": "_handle_fix_action",
            # The agent of a fix job, known by its pane (fixes/service.py; `tldrack fix`).
            "/fixes/session": "_handle_fix_session",
            # The operator's start, cancel, rerun and save retry of a review, behind the secret.
            "/reviews/action": "_handle_review_action",
            # The operator's reflect, keep, drop, renew and retire, behind the secret.
            "/lessons/action": "_handle_lesson_action",
            # The session that reads a finished run, known by its pane (lessons/session.py; `tldrack lesson`).
            "/lessons/session": "_handle_lesson_session",
            # The operator's presses on a playbook and its runs, behind the secret.
            "/playbooks/action": "_handle_playbook_action",
            # An agent's word that its turn has nothing for the operator (quiet_turns.py `QUIET_ROUTE`; `tldrack turn
            # quiet`). Written out, like every path here: scripts/covered.py reads these tables as literals.
            "/turn/quiet": "_handle_turn_quiet",
            # A session's message to another, whom it can reach, and what became of one (session_tell.py; `tldrack tell`).
            "/tells": "_handle_post_tells",
            # What a turn says came of its work, kept on the project map (project_map/card_routes.py; `tldrack turn result`).
            "/turn/result": "_handle_turn_result",
            # A playbook step's agent, known by its pane (playbooks/step_routes.py; `tldrack playbook`).
            "/playbook/step": "_handle_playbook_step",
            # A draft of a playbook from any rack session, known by its pane (`tldrack playbook propose`).
            "/playbook/draft": "_handle_playbook_draft",
            # Everything else that the project map is asked, reads included, by POST so that no words of it are in a URL.
            "/map": "_handle_post_map",
            # The LEAD launch (lead/service.py): one handler, the verb is the path's last segment.
            **{f"/lead/{verb}": "_handle_lead_verb" for verb in LEAD_VERBS},
            # The operator's decision verbs, behind the per-launch secret (decision_secret.py).
            "/inbox/tasks": "_handle_inbox_verb",
            **{f"/inbox/{verb}": "_handle_inbox_verb" for verb in ("answer", "defer", "dismiss", "reveal")},
            # `tldrack run` asks to start and says how it ended (rack_script/script_runs.py).
            "/script-runs/start": "_handle_script_run_verb",
            "/script-runs/end": "_handle_script_run_verb",
            # The runner reporting what the script's rack calls did (rack_script/run_trace.py).
            "/script-runs/trace": "_handle_script_run_verb",
        }

        def snapshot_payload(self) -> dict:
            return snapshot_payload()

        def _allows_origin(self, origin: str | None) -> bool:
            """The core's one judge of an Origin (its 403, its CORS echo and its preflight all ask
            it), held to this bridge's set: the core's own rule passes a page on any local port."""
            if page_origins.origin_served(origin, self.ALLOWED_ORIGINS):
                return True
            local = page_origins.refused_local_page(origin, self.ALLOWED_ORIGINS)
            if local is not None and self.refused_pages.first(local):
                click.echo(page_origins.refusal_line(local, settings_path()), err=True)
            return False

        def do_GET(self) -> None:
            # A read from this bridge's own page names no Origin: stated here, ahead of every guard
            # and every plugin's caller policy (own_page.py owns why, and why loopback only).
            stated = own_page.own_page_origin(
                self.headers.get("Origin"), self.headers.get("Sec-Fetch-Site"), self.headers.get("Host")
            )
            if stated is not None:
                self.headers["Origin"] = stated
            # A path that is no API route may be a file of the rack page (ui_static.py). The API's
            # own routes are asked first, so a build can never shadow one; the guards run here
            # exactly as the core runs them in front of every route.
            path = urlsplit(self.path).path
            if path != "/snapshot" and path not in self.GET_ROUTES and not path.startswith("/plugin/"):
                if not self._host_guard() or not self._origin_guard():
                    return
                if self._serve_ui(path):
                    return
            super().do_GET()

        def _serve_ui(self, path: str) -> bool:
            """Answer `path` from the built page. False when it names no file: the caller's 404."""
            ui_dist = find_ui() if find_ui is not None else None
            if ui_dist is None:
                if path != "/":
                    return False
                body, kind, cache, code = ui_static.NOT_BUILT.encode(), "text/html; charset=utf-8", "no-store", 503
            else:
                found = ui_static.resolve(ui_dist, path)
                if found is None:
                    return False
                try:
                    body = found.read_bytes()
                except OSError:
                    return False
                kind, cache, code = ui_static.content_type(found), ui_static.cache_control(ui_dist, found), 200
            self.send_response(code)
            self._send_cors_headers()
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return True

        def end_headers(self) -> None:
            if urlsplit(self.path).path in (
                "/profile-launch-settings",
                "/settings",
                "/settings/requests",
                "/settings/request",
                "/settings/withdraw",
                "/settings/decide",
                "/settings/browser",
                "/ledger/search",
                "/ledger/conversation",
                "/ledger/threads",
                "/ledger/rack-search",
                "/ledger/trial-arms",
                "/rack-metrics",
                "/decision-secret",
                "/lead/state",
                "/inbox",
                "/inbox/tasks",
                "/topic-labels",
                "/tells",
                "/plans",
                "/plan/page",
                "/session-images",
                "/memory",
                "/findings",
                "/findings/counts",
                "/findings/action",
                "/findings/fix",
                "/findings/match",
                FIXES_LANDED_ROUTE,
                FIXES_ROUTE,
                FIXES_COUNTS_ROUTE,
                FIXES_ACTION_ROUTE,
                FIX_SESSION_ROUTE,
                "/reviews",
                "/reviews/capability",
                "/reviews/offer",
                "/reviews/status",
                "/reviews/auto",
                "/reviews/action",
                "/lessons",
                "/lessons/counts",
                "/lessons/comparison",
                "/lessons/action",
                LESSON_SESSION_ROUTE,
                LESSON_WRONG_ROUTE,
                "/playbooks",
                "/playbooks/skills",
                "/playbooks/action",
                "/playbook/step",
                "/playbook/draft",
                MAP_ROUTE,
                MAP_CARD_ROUTE,
                "/script-runs",
                "/script-runs/trace",
                "/script-runs/source",
            ):
                self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", self.FRAME_POLICY)
            super().end_headers()

        def send_header(self, keyword: str, value: str) -> None:
            # The core's preflight allows Content-Type only; an operator verb also carries the decision
            # secret (decision_secret.py), a non-safelisted header the browser preflights.
            path = urlsplit(self.path).path
            operators = path.startswith("/inbox/") or path in (
                *OPERATOR_LEAD_VERBS,
                *PLUGIN_SECRET_ROUTES,
                *SETTINGS_OPERATOR_ROUTES,
                "/features",
                "/update",
                FINDINGS_ACTION_ROUTE,
                FIXES_ACTION_ROUTE,
                REVIEWS_ACTION_ROUTE,
                LESSONS_ACTION_ROUTE,
                PLAYBOOKS_ACTION_ROUTE,
                MAP_ROUTE,
            )
            if keyword == "Access-Control-Allow-Headers" and operators:
                value = f"{value}, {SECRET_HEADER}"
            super().send_header(keyword, value)

        def _send_plugin_response(self, response: tuple) -> None:
            """The core's, but a 200 of a `REVALIDATED_ROUTES` route is not sent again to a browser that holds it.
            The why, and why it says HTTP/1.1: owned by revalidate.py — see the note there."""
            asked = self.command == "GET" and urlsplit(self.path).path in revalidate.REVALIDATED_ROUTES
            if not asked or len(response) != 2 or response[0] != 200:
                super()._send_plugin_response(response)
                return
            body = json.dumps(response[1]).encode()
            etag = revalidate.etag_of(body)
            held = revalidate.holds(self.headers.get("If-None-Match"), etag)
            self.protocol_version = "HTTP/1.1"
            self.send_response(304 if held else 200)
            self._send_cors_headers()
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", revalidate.CACHE_CONTROL)
            self.send_header("Connection", "close")
            if not held:
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not held:
                self.wfile.write(body)

        def _handle_image(self) -> None:
            if not self._origin_allowed():
                return
            payload = self._read_json_object(MAX_IMAGE_BODY_BYTES)
            if payload is None:
                return
            try:
                result = save_image(payload)
            except ValueError as error:
                self._send_json(400, {"error": str(error)})
                return
            except OSError:
                self._send_json(500, {"error": "Could not save image on the bridge host"})
                return
            # The pane names its session, so the picture is on that session's canvas before it is sent.
            session = payload.get("session")
            if isinstance(session, str) and SESSION_NAME_RE.fullmatch(session):
                prompt_images.note_draft(session, result["path"])
            self._send_json(201, result)

        def _image_session(self) -> str | None:
            """The opening of both picture routes: the session they name, or None with the refusal sent.

            These are the operator's own screenshots, so another site's `<img>` is refused here as well
            as by the browser (`Cross-Origin-Resource-Policy` below). Not `_expensive_route_guard`: that
            one also refuses the canvas page's own read behind a proxy, where `own_page.py` infers no
            origin. A same-origin read, a hand-typed address and a native client all pass."""
            site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if self.headers.get("Origin") is None and site in ("cross-site", "same-site"):
                self._send_json(403, {"error": "another site's request is not allowed on this route"})
                return None
            session = (self._query().get("session") or [""])[0]
            if not SESSION_NAME_RE.fullmatch(session):
                self._send_json(400, {"error": "invalid session name"})
                return None
            return session

        def _handle_session_images(self) -> None:
            """GET /session-images?session=<name> → `{session, images, drafts, more}`: the pictures in that
            session's prompts, each with the `[Image #N]` its CLI gave it. Owned by session_images.py."""
            session = self._image_session()
            if session is not None:
                self._send_json(200, {"session": session, **prompt_images.listing(session, image_source(session))})

        def _handle_session_image_file(self) -> None:
            """GET /session-images/file?session=<name>&id=<id> → one listed picture's bytes. An id names
            one picture for good, so a sent one is cached; a draft is not kept by the browser."""
            session = self._image_session()
            if session is None:
                return
            wanted = (self._query().get("id") or [""])[0]
            shown = prompt_images.read(session, wanted, image_source(session))
            if shown is None:
                self._send_json(404, {"error": "no such image"})
                return
            body, kind = shown
            cache = "no-store" if wanted.startswith("draft-") else "private, max-age=31536000, immutable"
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            self.wfile.write(body)

        def _query(self) -> dict:
            return parse_qs(urlparse(self.path).query)

        def _session_body(self) -> tuple[dict, str] | None:
            """The opening of a POST that acts on one session: the Origin guard, a JSON object body and its
            `session`, which must be a valid name. Answers the refusal itself and returns None when one fails."""
            if not self._origin_allowed():
                return None
            payload = self._read_json_object()
            if payload is None:
                return None
            session = payload.get("session")
            if not isinstance(session, str) or not SESSION_NAME_RE.fullmatch(session):
                self._send_json(400, {"error": "invalid session name"})
                return None
            return payload, session

        def _route_events(self) -> None:
            if self._expensive_route_guard():
                self._handle_events()

        def _route_capture(self) -> None:
            if self._expensive_route_guard():
                self._handle_capture(self._query())

        def _route_wait(self) -> None:
            if self._expensive_route_guard():
                self._handle_wait(self._query())

        def _route_wait_any(self) -> None:
            if self._expensive_route_guard():
                self._handle_wait_any(self._query())

        def _handle_notify_state(self) -> None:
            # Never carries the topic — see NotifyDaemon.state(). On hosted
            # ntfy the topic is the only secret there is, and a UI needs to
            # know it is SET, never what it is.
            self._send_json(200, notifier.state())

        def _handle_get_status(self) -> None:
            session = (self._query().get("session") or [default_session])[0]
            self._send_json(200, store.get(session))

        def _handle_shutdown(self) -> None:
            if not self._origin_allowed():
                return
            click.echo(f"tldrack: shutdown requested via POST /shutdown (origin: {self._requesting_origin() or 'none'})")
            # Respond first, then trigger — the process is about to exit.
            self._send_json(200, {"ok": True, "pid": bridge_info["pid"], "mode": control.mode})
            control.trigger()

        def _handle_post_status(self) -> None:
            """POST /status — the legacy state-only report (no activity/model)."""
            payload = self._read_json_object()
            if payload is None:
                return
            session = payload.get("session") or default_session
            state = payload.get("state")
            message = payload.get("message")
            if not isinstance(session, str) or not SESSION_NAME_RE.fullmatch(session):
                self._send_json(400, {"error": "invalid session name"})
                return
            if state not in VALID_STATES:
                self._send_json(400, {"error": f"state must be one of: {', '.join(VALID_STATES)}"})
                return
            if message is not None and not isinstance(message, str):
                self._send_json(400, {"error": "message must be a string"})
                return
            previous = store.set(session, state, message[:MAX_MESSAGE_LEN] if message else None)
            record_transition(session, "status", previous, state, KEEP_ACTIVITY)
            if previous.get("state") != state:
                click.echo(f"  status: {session}: {previous.get('state') or '(new)'} → {state}")
            notify_snapshot()
            self._send_json(200, {"ok": True})

        def _handle_kill_session(self) -> None:
            """POST /kill-session?session=<name> — kill ONE tmux session (the rack's
            quick-close). Origin-guarded like /shutdown: it acts on
            the machine. Killing the session also ends any ttyd client attached to
            it. A session that's already gone reports killed: false but still 200 —
            the caller's goal state (\"session doesn't exist\") is met either way.
            """
            if not self._origin_allowed():
                return
            session = (parse_qs(urlparse(self.path).query).get("session") or [""])[0]
            if not SESSION_NAME_RE.fullmatch(session):
                self._send_json(400, {"error": "invalid session name"})
                return
            self._send_json(*kill_session_now(session, f"POST /kill-session (origin: {self._requesting_origin() or 'none'})"))

        def _handle_spawn(self) -> None:
            """POST /spawn {"name": <session>, "profile": <id>} — start a NEW tmux
            session running a launch profile, stamped with it (profiles.py).

            `+ NEW` used to need no route: pointing ttyd at an unused
            `?arg=<name>` made the session, attach-or-create. That door can only
            ever open a bare shell in the one start dir; a session running a
            profile's CLI on a chosen account needs a real `tmux new-session`,
            and this is it. Origin-guarded like /kill-session: it acts on the
            machine.

            Optional `"prompt"`: the agent's first message, handed to the CLI as
            its positional argument (`codex "<prompt>"`, `claude "<prompt>"`),
            so a batch launcher needs no type-into-the-pane step. One line, at
            most SPAWN_PROMPT_MAX chars (the 4 KiB body cap: point at a file for
            anything longer), never starting with `-` (the CLI would read a
            flag). Refused on a plain-shell profile, which has no CLI to take it.

            Optional `"permission_mode"` (`"auto"`): the session starts in that
            mode, so a worker a launcher starts does not stop on its first
            approval. Refused (400) where the profile cannot start in it; the
            body echoes it when it was applied.

            201 created · 400 bad body, name, profile or prompt · 409 the name is taken
            · 503 no CLI for that profile (or a bridge built without profiles)
            · 500 tmux failed. 404 keeps its one meaning: a bridge too old to
            have this route.
            """
            if not self._origin_allowed():
                return
            payload = self._read_json_object()
            if payload is None:
                return
            name = payload.get("name")
            profile_id = payload.get("profile")
            if not isinstance(name, str) or not SESSION_NAME_RE.fullmatch(name):
                self._send_json(400, {"ok": False, "error": "invalid session name — must match [A-Za-z0-9_-]+"})
                return
            # An agent never takes a machinery name: service_names.py owns why.
            if reserved_error(name):
                self._send_json(400, {"ok": False, "error": reserved_error(name)})
                return
            if not isinstance(profile_id, str) or not PROFILE_ID_RE.fullmatch(profile_id):
                self._send_json(400, {"ok": False, "error": "invalid profile id"})
                return
            if profiles is None:
                self._send_json(503, {"ok": False, "error": "this bridge has no launch profiles"})
                return
            auto = profile_id == AUTO_PROFILE_ID
            if auto:
                # The freest account, picked now (launch_pick.py). The stamp,
                # the echo and the log all name the REAL profile. A first prompt
                # rules out the accounts whose CLI cannot take one.
                asked = (payload.get("model"), payload.get("subagent_model"), payload.get("permission_mode"))
                picked_sessions(name)  # drops what an earlier request on this connection's thread left
                if payload.get("prompt") is not None:
                    profile_id = profiles.pick_launch(*asked, kinds=PROMPT_KINDS)
                else:
                    profile_id = profiles.pick_launch(*asked)
                if profile_id is None:
                    self._send_json(503, {"ok": False, "error": "no launchable agent profile for auto"})
                    return
            if profiles.get(profile_id) is None:
                self._send_json(400, {"ok": False, "error": f"unknown profile '{profile_id}'"})
                return
            try:
                cwd = launch_directories.resolve(payload.get("cwd"))
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            status, body = spawn_session_now(
                name,
                profile_id,
                payload.get("prompt"),
                lambda: profiles.prepare_lineage(payload.get("parent_session")),
                f"origin: {self._requesting_origin() or 'none'}",
                auto=auto,
                cwd=cwd,
                model=payload.get("model"),
                subagent_model=payload.get("subagent_model"),
                permission_mode=payload.get("permission_mode"),
                listed=picked_sessions if auto else lambda _name: None,
            )
            self._send_json(status, body)

        def _profile_setting(self, read: Callable[[ProfileRegistry], dict]) -> None:
            if profiles is None:
                self._send_json(503, {"error": "Launch profiles are unavailable"})
                return
            self._send_json(200, read(profiles))

        def _save_profile_setting(self, save: Callable[[ProfileRegistry, dict], dict], label: str) -> None:
            if not self._origin_allowed():
                return
            body = self._read_json_object()
            if body is None:
                return
            if profiles is None:
                self._send_json(503, {"error": "Launch profiles are unavailable"})
                return
            try:
                state = save_profile(lambda registry: save(registry, body))
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            except OSError:
                self._send_json(500, {"error": f"Could not save {label} to disk"})
                return
            self._send_json(200, state)

        def _handle_get_profile_launch_settings(self) -> None:
            self._profile_setting(lambda registry: registry.launch_settings.view())

        def _handle_save_profile_launch_settings(self) -> None:
            self._save_profile_setting(lambda registry, body: registry.launch_settings.save(body), "launch defaults")

        def _handle_get_profile_availability(self) -> None:
            self._profile_setting(lambda registry: registry.availability.view())

        def _handle_save_profile_availability(self) -> None:
            self._save_profile_setting(lambda registry, body: registry.availability.save(body), "profile availability")

        def _handle_get_launch_directories(self) -> None:
            try:
                self._send_json(200, launch_directories.view())
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})

        def _handle_save_launch_directories(self) -> None:
            if not self._origin_allowed():
                return
            body = self._read_json_object(DIRECTORIES_BODY_BYTES)
            if body is None:
                return
            try:
                state = launch_directories.save(body)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            except OSError:
                self._send_json(500, {"error": "Could not save launch directories to disk"})
                return
            self._send_json(200, state)

        def _handle_get_features(self) -> None:
            """GET /features: every feature switch, on or off, in the Settings page's words (features.py)."""
            self._send_json(200, switches.view())

        def _handle_get_pane_buttons(self) -> None:
            """GET /pane-buttons: the buttons mounted plugins put in every terminal pane (pane_buttons.py)."""
            self._send_json(200, pane_buttons.collect(StatusHandler.plugins))

        def _handle_save_features(self) -> None:
            """POST /features `{"set": {key: bool}}`: switch parts of this bridge off or back on.
            Behind the decision secret: it writes the operator's config, and a switch turns on parts that start agents
            or keep what agents say, so no agent's shell may press it. It can name no path and load no code."""
            if not self._origin_allowed() or self._not_the_operator("the feature switches are", ASK_INSTEAD):
                return
            body = self._read_json_object()
            if body is None:
                return
            try:
                view = save_features(body)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            except OSError:
                self._send_json(500, {"error": "Could not save the feature switches to disk"})
                return
            self._send_json(200, view)

        # ── Settings, listed and asked for ──────────────────────────────────────────────────────────────────────
        # What each answers: settings_requests.py `SettingsDesk`. Here are the guards that read the request: who asks is the
        # pane, as for a note (§ Shared memory), and a decision carries the decision secret, asked before its body is read.

        def _answer_settings(self, answer: Callable[[], dict]) -> None:
            try:
                self._send_json(200, answer())
            except RequestRefused as refused:
                self._send_json(refused.status, refused.reply())
            except sqlite3.Error:
                self._send_json(500, {"ok": False, "error": "the settings requests cannot be used right now"})

        def _handle_get_settings(self) -> None:
            """GET /settings (every setting as it is now) · /settings/requests (the open ones, or `?id=` one)."""
            if not self._expensive_route_guard() or self._unavailable(settings_desk, "settings desk") or settings_desk is None:
                return
            asked = urlsplit(self.path)
            one = partial(settings_desk.read, asked.query)
            self._answer_settings(settings_desk.catalogue if asked.path == "/settings" else one)

        def _handle_settings_ask(self) -> None:
            """POST /settings/request {lines, reason} · /settings/withdraw {id}: a session's, by its pane (X-VC-Pane)."""
            if not self._origin_allowed() or self._unavailable(settings_desk, "settings desk") or settings_desk is None:
                return
            body = self._read_json_object(SETTINGS_BODY_MAX_BYTES)
            if body is None:
                return
            try:
                _scope, by = self._memory_scope("rack", write=True)
            except MemoryRefused:  # no pane, or one that names no live session with a lineage
                by = None
            asker = Asker(by.lineage, by.name) if by is not None else None
            if urlsplit(self.path).path == "/settings/withdraw":
                self._answer_settings(partial(settings_desk.withdraw, asker, body))
                return
            worker = asker is not None and lead_service is not None and lead_service.is_worker(asker.session, asker.lineage)
            self._answer_settings(partial(settings_desk.file, asker, worker, body))

        def _handle_settings_operator(self) -> None:
            """POST /settings/decide · /settings/browser: the operator's, and no session's."""
            if not self._origin_allowed() or self._unavailable(settings_desk, "settings desk") or settings_desk is None:
                return
            why = answer_refusal(self.headers, secret, self._allows_origin)
            if why is not None:
                refused = RequestRefused("not_operator", why)
                self._send_json(refused.status, refused.reply())
                return
            body = self._read_json_object(SETTINGS_BODY_MAX_BYTES)
            if body is None:
                return
            if urlsplit(self.path).path == "/settings/browser":
                self._answer_settings(partial(settings_desk.browser, body))
            else:
                headers = {key.lower(): value for key, value in self.headers.items()}
                self._answer_settings(partial(settings_desk.decide, body, headers))

        def _handle_get_update(self) -> None:
            """GET /update: is the checkout behind its remote, is the page built from it, is the
            running code the code on disk (update.py). The last look, never a fetch: cheap to poll."""
            if updater is None:  # a test-built handler: there is no checkout to speak for
                self._send_json(503, {"error": "this bridge cannot update itself"})
                return
            self._send_json(200, updater.view())

        def _handle_post_update(self) -> None:
            """POST /update `{"action": "check" | "apply" | "restart"}`: look at the remote, or pull, rebuild the
            page and restart as due, or restart alone. Behind the decision secret: it runs git and npm. A shell on this
            machine may send `restart` without it: owned by decision_secret.py — see the note there.
            The body names an action and nothing else; what is pulled is read from the checkout."""
            address = getattr(self, "client_address", None)
            local_shell = from_local_shell(self.headers, address[0] if address else None)
            if not self._origin_allowed() or (not local_shell and self._not_the_operator("an update is")):
                return
            if updater is None:
                self._send_json(503, {"error": "this bridge cannot update itself"})
                return
            body = self._read_json_object()
            if body is None:
                return
            if local_shell and body.get("action") != "restart" and self._not_the_operator("an update is"):
                return
            status, payload = updater.request(body.get("action"))
            if status == 202:
                click.echo(f"  update: {body.get('action')} requested (origin: {self._requesting_origin() or 'none'})")
            self._send_json(status, payload)

        def _route_doctor(self) -> None:
            if self._expensive_route_guard():
                self._handle_doctor()

        def _handle_doctor(self) -> None:
            """GET /doctor: `tldrack doctor` as JSON, for the Settings page's SETUP tab (doctor.py
            `wire`). The same facts the command gathers, with this bridge's own snapshot in place
            of the one the command fetches. Changes nothing."""
            status_port = bridge_info.get("status_port")
            if not status_port:  # a test-built handler: there are no ports to describe
                self._send_json(503, {"error": "this bridge does not know its ports"})
                return
            try:
                facts = doctor_facts(
                    bridge_info.get("port") or status_port - 1,
                    status_port,
                    self.snapshot_payload(),
                    switches,
                    worktree_repos=served_worktree_repos_now(),
                )
            except Exception as exc:  # noqa: BLE001 — a check that cannot run is an error line, never a traceback
                self._send_json(500, {"error": f"doctor could not read this machine: {type(exc).__name__}"})
                return
            self._send_json(200, doctor_mod.wire(doctor_mod.run_checks(facts)))

        def _handle_rename_session(self) -> None:
            """POST /rename-session {"session": <old>, "name": <new>} — rename ONE
            tmux session (the agent rack's ✎, which exists so a rack isn't a wall
            of `vc-1`, `vc-2`). Origin-guarded like /kill-session: it acts on the
            machine.

            A REAL rename, not a display alias, so the new name is what `tmux ls`,
            a terminal app, a native client and the status line all show. Claude Code hooks
            keep reporting correctly with no migration because they resolve the
            name at post time — see `hook_command`, which builds
            `?session=$(tmux display-message -p '#S')`. Claude's own index keeps
            the OLD name, so the arbiter joins it by pane id: agent_index.py rule 3.

            The caller must re-point its ttyd iframe afterwards: the live socket
            survives (tmux clients attach by id, not name), but the URL still says
            `?arg=<old>`, and with ttyd's `-a` that means `tmux new -A -s <old>` —
            a reload would silently create an empty session under the freed name.
            """
            if not self._origin_allowed():
                return
            payload = self._read_json_object()
            if payload is None:
                return
            old = payload.get("session")
            new = payload.get("name")
            # Both ends validated: `old` lands in a tmux target and `new` becomes
            # a session name every other route will look up by.
            if not isinstance(old, str) or not SESSION_NAME_RE.fullmatch(old):
                self._send_json(400, {"error": "invalid session name"})
                return
            if not isinstance(new, str) or not SESSION_NAME_RE.fullmatch(new):
                self._send_json(400, {"error": "invalid new name — must match [A-Za-z0-9_-]+"})
                return
            # Never INTO a machinery name (service_names.py owns why). Out of one stays open: it is
            # the way back for a session that already carries such a name.
            if reserved_error(new) and reserved_prefix(old) is None:
                self._send_json(400, {"error": reserved_error(new)})
                return
            if old == new:
                if auto_names is not None:
                    auto_names.manual(old, new)
                notify_snapshot()
                self._send_json(200, {"ok": True, "renamed": False, "detail": "name unchanged"})
                return
            # Answer the collision ourselves rather than forwarding tmux's stderr:
            # renaming ONTO a live session is the one failure a user hits by
            # accident, and "duplicate session" deserves a status code the client
            # can branch on.
            panes = list_tmux_sessions()
            if new in panes:
                self._send_json(409, {"error": f"a session named '{new}' already exists"})
                return
            # '=' prefix = exact match, for the same reason kill-session uses it:
            # a bare -t would prefix-match some OTHER session.
            # The record moves inside the fence, FIRST: until it does, a snapshot pass would read the
            # rename as `old` ending (session_records.py § A LISTING IS EVIDENCE ONLY IF NO NAME MOVED
            # UNDER IT — see the note there).
            with moving_names():
                result = subprocess.run(
                    ["tmux", "rename-session", "-t", f"={old}", new],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if result.returncode == 0 and records is not None:
                    records.rename(old, new)
            stderr = result.stderr or ""
            if result.returncode != 0:
                if "can't find session" in stderr or "no server running" in stderr:
                    # 410, NOT 404. Every client of this bridge reads 404 as
                    # "this bridge predates the route — go restart it", which is
                    # very different advice from "that session died while you
                    # were typing". Keep 404 meaning exactly one thing.
                    self._send_json(410, {"error": f"session '{old}' not found"})
                else:
                    self._send_json(500, {"error": (stderr or "tmux rename-session failed").strip()})
                return
            # Carry the per-session state across BEFORE answering. Skipping this
            # leaves `old` in the StatusStore with no tmux session behind it,
            # which merge_snapshot reports as live: false — a permanent
            # "— session gone —" ghost row in the rack. The icon pick would
            # likewise revert to its hash default.
            if topic_labels is not None:
                topic_labels.on_rename(old, new, auto_names.final_label(old) if auto_names is not None else None)
            store.rename(old, new)
            open_work_reactions.rename(old, new)
            if verdicts is not None:
                verdicts.rename(old, new)
            if work_trees is not None:
                work_trees.rename(old, new)
            if next_steps is not None:
                next_steps.rename(old, new)
            if loops is not None:
                loops.rename(old, new)
            stuck.rename(old, new)
            finding_cues.rename(old, new)
            tell_cues.rename(old, new)
            pr_asks.rename(old, new)
            stamp = clean_lineage((panes.get(old) or {}).get("lineage"))
            if auto_reviews is not None:
                auto_reviews.rename(old, new, stamp["id"] if stamp is not None else None)
            if session_tells is not None:
                try:
                    session_tells.renamed(old, new, stamp["id"] if stamp is not None else None)
                except sqlite3.Error as err:  # the next flush follows the lineage
                    click.echo(f"  tell: what waits for {new} was not moved ({type(err).__name__})", err=True)
            if playbook_engine is not None:
                playbook_engine.questions.renamed(old, new)
            engines_look()  # a look at tmux that began before the rename is taken again
            carry_on_rename(verdict_landed, old, new)
            carry_on_rename(judged_from, old, new)  # the turn the judge read (`judge_turn_end`)
            if auto_names is not None:
                auto_names.manual(old, new)
            icon_store.rename(old, new)
            if stars is not None:
                stars.rename(old, new)
            if pauses is not None:
                pauses.rename(old, new)
            if scheduled is not None:
                scheduled.rename(old, new)
            if missions is not None:
                missions.rename(old, new)
            if costs is not None:
                costs.rename(old, new)
            # Without these two the renamed session drops back to an unknown
            # model — the very bug models.py and statusline_models.py exist to
            # fix, re-entered through rename. The tracker carries the transcript
            # binding the statusline tier joins on, so it moves too.
            model_store.rename(old, new)
            transcripts.rename(old, new)
            prompt_images.rename(old, new)
            pane_sessions.invalidate()  # the pane kept its id; its name changed
            # The notify cooldown is deliberately DROPPED rather than carried:
            # the rename is a deliberate act on a session the user is looking
            # at, so the 15-minute silence earned by its old name is not
            # something they would expect to inherit.
            notifier.forget(old)
            click.echo(f"tldrack: renamed tmux session '{old}' → '{new}' (origin: {self._requesting_origin() or 'none'})")
            notify_snapshot()
            self._send_json(200, {"ok": True, "renamed": True, "session": new})

        def _handle_restorable(self) -> None:
            """GET /restorable — every recorded session with no live tmux
            session behind it, and whether POST /restore could bring it back
            (`ok`, else `reason`). Never carries a conversation id. The refusal
            table is owned by restore.py."""
            if records is None or profiles is None:
                self._send_json(503, {"error": "this bridge keeps no session records"})
                return
            plans = restore_plans(set(list_tmux_sessions()), check_transcript=True)
            # The first-prompt name the rack showed, so a `vc-N` row says what the agent was doing
            # (the same join a close makes: `file_close`).
            labels = auto_names.get_all() if auto_names is not None else {}
            rows = []
            for plan in plans:
                row = plan.row()
                if labels.get(plan.session):
                    row["label"] = labels[plan.session]
                rows.append(row)
            self._send_json(200, {"max_age_days": RECORD_MAX_AGE_DAYS, "sessions": rows})

        def _handle_restore(self) -> None:
            """POST /restore {"sessions"?: [<name>, …]} — respawn recorded
            sessions under their old names, resuming each conversation where
            one can be (`claude --resume=<id>`). `{}` restores every `ok` row.

            A BUTTON, never automatic: nothing calls this at boot. Origin-guarded
            like /spawn — it starts agents. Serial under one lock, so two clicks
            cannot spawn one name twice. Per-row outcomes ride `results`
            (`restored`, `resumed`, or a `reason`); the request itself is 200.
            """
            if not self._origin_allowed():
                return
            if records is None or profiles is None:
                self._send_json(503, {"ok": False, "error": "this bridge keeps no session records"})
                return
            payload = self._read_json_object(MAX_RESTORE_BODY_BYTES)
            if payload is None:
                return
            requested = payload.get("sessions")
            if requested is not None and (
                not isinstance(requested, list)
                or not all(isinstance(name, str) and SESSION_NAME_RE.fullmatch(name) for name in requested)
            ):
                self._send_json(400, {"ok": False, "error": "sessions must be a list of session names"})
                return
            with restore_lock:
                live = set(list_tmux_sessions())
                plans = {plan.session: plan for plan in restore_plans(live, check_transcript=True)}
                names = (
                    list(dict.fromkeys(requested)) if requested is not None else [name for name, plan in plans.items() if plan.ok]
                )
                results = [self._restore_one(name, plans.get(name), live) for name in names]
            if any(result["restored"] for result in results):
                notify_snapshot()
            self._send_json(200, {"ok": True, "results": results})

        def _restore_one(self, name: str, plan, live: set[str]) -> dict:
            if name in live:
                return {"session": name, "restored": False, "reason": "already running"}
            if plan is None:
                return {"session": name, "restored": False, "reason": "no record"}
            if not plan.ok:
                reason = f"cwd gone: {plan.cwd}" if plan.reason == "cwd gone" and plan.cwd else plan.reason
                return {"session": name, "restored": False, "reason": reason}
            remembered = records.get(name) if records is not None else None
            reason = self._respawn(plan, (remembered or {}).get("lineage"), "restored")
            if reason is not None:
                return {"session": name, "restored": False, "reason": reason}
            return {"session": name, "restored": True, "resumed": plan.resume is not None}

        def _respawn(self, plan, lineage: dict | None, verb: str) -> str | None:
            """THE respawn behind /restore and /reopen: one `ok` plan, under
            `plan.session`. None on success, else the reason it failed. The name is held meanwhile: session_starts.py."""
            with starts.claim(plan.session) as mine:
                return self._respawn_held(plan, lineage, verb) if mine else "already running"

        def _respawn_held(self, plan, lineage: dict | None, verb: str) -> str | None:
            name = plan.session
            # The name is free again, so whatever the live stores hold under it
            # describes the session that died — same hygiene as /spawn. The
            # model reading is KEPT when resuming: same conversation, same model.
            ended_rows.drop(name)
            store.forget(name)
            transcripts.forget(name)
            prompt_images.forget(name)
            notifier.forget(name)
            if plan.resume is None:
                model_store.forget(name)
                forget_attention(name)  # a resumed conversation keeps its loop
                if work_trees is not None:  # and where it worked (work_trees.py)
                    work_trees.forget(name)
            try:
                # The remembered lineage (restore.py), in the one spawn.
                argv = restore_argv(plan, profiles, lineage or None)
                result = subprocess.run(argv, capture_output=True, text=True, timeout=SPAWN_TIMEOUT_SECONDS, check=False)
            except subprocess.TimeoutExpired:
                return "tmux new-session timed out"
            except OSError as err:
                return f"could not run tmux ({err})"[:200]
            if result.returncode != 0:
                stderr = (result.stderr or "").strip()
                return "already running" if "duplicate session" in stderr.lower() else (stderr or "tmux failed")[:300]
            click.echo(
                f"tldrack: {verb} '{name}' on profile '{plan.spawn_profile or 'none'}'"
                f"{' (resumed)' if plan.resume else ''} (origin: {self._requesting_origin() or 'none'})"
            )
            return None

        def _handle_closed(self) -> None:
            """GET /closed — the recent closes POST /reopen can bring back,
            newest first. What counts as a close, and what is left off the
            list: closed_sessions.py and `closed_plans`. Never carries a
            conversation id."""
            if closed is None or profiles is None:
                self._send_json(503, {"error": "this bridge keeps no closed-session list"})
                return
            rows = [
                {
                    **plan.row(),
                    "id": closed_id,
                    "label": entry.get("label"),
                    "how": entry["how"],
                    "closed_at": entry["closed_at"],
                    # Additive: the close carried a star (stars.py). Absent otherwise.
                    **({"starred": True} if entry.get("starred_at") else {}),
                }
                for closed_id, entry, plan in closed_plans(check_transcript=True)
            ]
            self._send_json(200, {"max_age_days": RECORD_MAX_AGE_DAYS, "sessions": rows})

        def _handle_reopen(self) -> None:
            """POST /reopen {"id": <close id>} — bring one closed session back
            where it was, on the same account, resuming its conversation where
            one can be (`claude --resume=<id>`), under its old name when that
            is free (`closed_sessions.reopen_name` otherwise).

            Origin-guarded like /spawn — it starts an agent. Serial under the
            restore lock, and the reopen TAKES the entry, so a double click
            finds nothing the second time. 200 {ok, session, profile, resumed} · 400 bad
            body · 404 not on the list (reopened, aged out, or running again) ·
            409 refused (the plan's reason, or no free name) · 500 tmux failed ·
            503 no store."""
            if not self._origin_allowed():
                return
            if closed is None or profiles is None:
                self._send_json(503, {"ok": False, "error": "this bridge keeps no closed-session list"})
                return
            payload = self._read_json_object(MAX_RESTORE_BODY_BYTES)
            if payload is None:
                return
            closed_id = payload.get("id")
            if not is_closed_id(closed_id):
                self._send_json(400, {"ok": False, "error": "id must be a close id from GET /closed"})
                return
            with restore_lock:
                found = next(
                    ((entry, plan) for cid, entry, plan in closed_plans(check_transcript=True) if cid == closed_id), None
                )
                if found is None:
                    self._send_json(404, {"ok": False, "error": "that session is no longer on the closed list"})
                    return
                entry, plan = found
                if not plan.ok:
                    self._send_json(409, {"ok": False, "error": plan.reason})
                    return
                name = reopen_name(entry["session"], list_tmux_sessions())
                if name is None:
                    self._send_json(409, {"ok": False, "error": f"no free session name near {entry['session']}"})
                    return
                reason = self._respawn(replace(plan, session=name), entry.get("lineage"), "reopened")
                if reason is not None:
                    self._send_json(409 if reason == "already running" else 500, {"ok": False, "error": reason})
                    return
                closed.take(closed_id)
                if auto_names is not None:
                    auto_names.adopt(name, entry.get("label"), named=entry.get("label_named") is True)
                if stars is not None:
                    stars.adopt(name, entry.get("starred_at"))
            notify_snapshot()
            self._send_json(200, {"ok": True, "session": name, "profile": plan.spawn_profile, "resumed": plan.resume is not None})

        def _handle_restore_forget(self) -> None:
            """POST /restore/forget {"sessions": [<name>, …]} — drop records the
            user does not want offered again. Origin-guarded: it writes to disk."""
            if not self._origin_allowed():
                return
            if records is None:
                self._send_json(503, {"ok": False, "error": "this bridge keeps no session records"})
                return
            payload = self._read_json_object(MAX_RESTORE_BODY_BYTES)
            if payload is None:
                return
            names = payload.get("sessions")
            if not isinstance(names, list) or not all(
                isinstance(name, str) and SESSION_NAME_RE.fullmatch(name) for name in names
            ):
                self._send_json(400, {"ok": False, "error": "sessions must be a list of session names"})
                return
            forgotten = [name for name in dict.fromkeys(names) if records.forget(name)]
            if forgotten:
                notify_snapshot()
            self._send_json(200, {"ok": True, "forgotten": forgotten})

        def _handle_wait(self, query: dict) -> None:
            """GET /wait?session=<name>&for=<state[,state]>[&timeout_ms=] — block
            until a session reaches one of the wanted states, then answer.

            Makes the bridge *agent-addressable*: a script or a coordinating agent
            can rendezvous on another session's state instead of busy-polling
            /status and re-inventing a debounce. Convergent design — Orca ships
            `terminal wait --for tui-idle`, herdr a socket `agent.wait`.

            Deliberately a poll loop over the in-memory StatusStore, NOT a
            registration on the SSE broker: a broker client burns one of only 16
            slots and is fed whole snapshot payloads it would just discard, so
            waiters would starve real SSE consumers. ThreadingHTTPServer gives
            every request its own thread, and the store read is a dict lookup
            under a lock.

            Returns immediately when the state already matches, so
            prompt-then-wait can't lose a race against a fast agent.

            Guarded like every route (do_GET checks Host then Origin) and then
            once more: read-only does not mean cheap, and this is the most
            expensive route on the server — see _expensive_route_guard. It is
            /wait-any's one-name case, and shares its slots: owned by
            tldrack/wait.py — see the note there.
            """
            session = (query.get("session") or [""])[0]
            if not SESSION_NAME_RE.fullmatch(session):
                self._send_json(400, {"error": "invalid session name"})
                return
            result = self._run_wait([session], query)
            if result is None:
                return
            state = result.states[0]
            outcome = result.outcomes[0]
            self._send_json(
                200,
                {
                    "session": session,
                    "state": state,
                    "matched": outcome == "matched",
                    "replaced": outcome == "replaced",
                    "timed_out": result.timed_out,
                    "waited_ms": result.waited_ms,
                },
            )

        def _handle_wait_any(self, query: dict) -> None:
            """GET /wait-any?sessions=<a,b,…>&for=<state[,state]>[&timeout_ms=] — block until
            ANY of up to MAX_WAIT_SESSIONS sessions reaches a wanted state, is replaced, or the
            timeout passes.

            The answer is /wait's keys for the deciding session (`session` and `state` null on
            a timeout) plus `sessions`: every name's `state` and `outcome` in the deciding
            poll, in the order asked. Pins, ties, replacement and timeout: owned by
            tldrack/wait.py — see the note there.
            """
            names = parse_session_names((query.get("sessions") or [None])[0], SESSION_NAME_RE)
            if names is None:
                self._send_json(
                    400,
                    {"error": f"sessions= must be 1 to {MAX_WAIT_SESSIONS} comma-separated valid session names"},
                )
                return
            result = self._run_wait(names, query)
            if result is None:
                return
            won = result.winner
            outcome = result.outcomes[won] if won is not None else "waiting"
            self._send_json(
                200,
                {
                    "session": names[won] if won is not None else None,
                    "state": result.states[won] if won is not None else None,
                    "matched": outcome == "matched",
                    "replaced": outcome == "replaced",
                    "timed_out": result.timed_out,
                    "waited_ms": result.waited_ms,
                    "sessions": [
                        {"session": name, "state": state, "outcome": each}
                        for name, state, each in zip(names, result.states, result.outcomes, strict=True)
                    ],
                },
            )

        def _run_wait(self, names: list[str], query: dict) -> WaitResult | None:
            """Both waits' shared body: `for=`, `timeout_ms=`, a slot, the wait. None when it has
            already answered (400 or 503) or the client hung up; a slot is given back on every exit."""
            wanted = parse_wait_states((query.get("for") or [None])[0])
            if wanted is None:
                self._send_json(400, {"error": f"for= must be a comma-separated subset of: {', '.join(WAITABLE_STATES)}"})
                return None
            timeout_ms = parse_timeout_ms((query.get("timeout_ms") or [None])[0])
            with self.WAIT_SLOTS.held() as taken:
                if not taken:
                    self._send_json(503, {"error": "too many waiters", "limit": self.WAIT_SLOTS.limit})
                    return None
                result = wait_for_any(
                    names,
                    wanted,
                    timeout_ms,
                    read_state=lambda name: asks.turn_state(store.get(name)),
                    list_ids=list_session_ids,
                    client_gone=lambda: peer_closed(self.connection),
                )
            if result.gone:
                self.close_connection = True
                return None
            return result

        def _handle_capture(self, query: dict) -> None:
            """GET /capture?session=<name>&lines=<n> — the CURRENTLY VISIBLE rows of
            a session's active pane, for the rack's cheap preview tiles.

            Visible only. Never `-S` scrollback, and that is a CORRECTNESS
            requirement, not an optimisation: full-screen TUI agents (Claude Code,
            OpenCode) draw into the terminal's ALTERNATE SCREEN, whose rows never
            enter scrollback — asking for history returns less, not more. Measured
            on tmux 3.7b: a `top` pane yields 20 live rows from `-p`, while
            `-S -100` adds nothing. herdr's docs describe the same trap, which is
            why it exposes a separate `detection` read source instead of scraping.

            Origin-guarded like every other route (do_GET checks before
            dispatch). "Read-only" is NOT a reason to skip it here: this returns
            whatever is on the user's screen — source, API responses, an echoed
            token — so wildcard CORS on it handed any open tab a live read of
            the terminal. Target is `=<session>:` — the `=` forces an
            exact session match (a bare name prefix-matches some OTHER session once
            the named one dies) and the trailing colon makes it a *pane* target;
            `-t =<session>` alone is a session target and errors here.
            """
            session = (query.get("session") or [""])[0]
            if not SESSION_NAME_RE.fullmatch(session):
                self._send_json(400, {"error": "invalid session name"})
                return
            lines = capture_lines((query.get("lines") or [None])[0])
            try:
                result = read_tmux("capture-pane", "-p", "-t", f"={session}:", timeout=2)
            except (FileNotFoundError, subprocess.TimeoutExpired):
                self._send_json(200, {"session": session, "lines": [], "live": False})
                return
            if result.returncode != 0:
                # Session gone (or no server). Not an error for the caller: the
                # tile just renders as dead, which it must be able to do anyway.
                self._send_json(200, {"session": session, "lines": [], "live": False})
                return
            self._send_json(
                200,
                {"session": session, "lines": tail_visible(result.stdout, lines), "live": True},
            )

        def _handle_focus(self) -> None:
            """POST /focus?session=<name>[&target=world|rack] — ask an already-running
            page to jump to a session, so a native client can land you in the
            surface you already have open instead of reloading one.

            This is a *pass-through to connected clients*: the bridge does not touch
            the machine, it broadcasts a `command` SSE frame and returns how many
            clients heard it. Origin-guarded anyway (it steers the user's UI), and
            `delivered: 0` is the honest answer when no page is listening — the caller
            then falls back to opening a deep link.

            A new SSE *event name*, not new infrastructure: the broker already
            formats-once/enqueue-everywhere. One caveat inherited from it — an
            overflowing client queue drops its OLDEST chunk, so a command can be
            dropped for a client that is already drowning in undelivered snapshots.

            `target` picks WHICH surface: `world` steers an embedding page's
            own view (the original behaviour, and the default so an older
            caller is unchanged), `rack` steers the popped-out agent-rack window.
            It rides the same frame rather than getting a route of its own —
            "which surface" is an argument to focusing, not a different verb.
            """
            if not self._origin_allowed():
                return
            query = parse_qs(urlparse(self.path).query)
            session = (query.get("session") or [""])[0]
            if not SESSION_NAME_RE.fullmatch(session):
                self._send_json(400, {"error": "invalid session name"})
                return
            target = (query.get("target") or [FOCUS_TARGET_DEFAULT])[0]
            if target not in FOCUS_TARGETS:
                self._send_json(400, {"error": f"target must be one of {sorted(FOCUS_TARGETS)}"})
                return
            listeners = broker.client_count()
            broker.broadcast("command", {"action": "focus_session", "session": session, "target": target})
            click.echo(f"tldrack: focus '{session}' → {target} → {listeners} page client(s)")
            self._send_json(200, {"ok": True, "session": session, "target": target, "delivered": listeners})

        def _handle_presence(self) -> None:
            """POST /presence — a rack surface reporting that it is on screen.

            The bridge cannot observe the browser side for itself: `delivered` from
            /focus counts SSE clients without saying what they are showing, and the
            agent-rack POP-OUT window never talks to this process at all (by
            design). See presence.py.

            Deliberately quiet on the console: this is a heartbeat, and the startup
            banner's rule is that only state TRANSITIONS get echoed. The SSE push is
            gated on an actual change for the same reason — an unchanged keep-alive
            from N tabs must not fan a snapshot out to every listener N times a beat.
            """
            payload = self._read_json_object(require_object=False)
            if payload is None:
                return
            try:
                client_id, record = parse_presence(payload)
            except ValueError as err:
                self._send_json(400, {"error": str(err)})
                return
            if presence.set(client_id, record):
                notify_snapshot()
            self._send_json(200, {"ok": True, "client_id": client_id})

        def _handle_notify(self) -> None:
            """POST /notify {"enabled": bool} — turn phone notifications on or off.

            Origin-guarded like /session-icon because it WRITES TO DISK (the flag
            persists in notify.json so the choice survives a bridge restart).

            Deliberately the only writable field. The topic is a secret that
            grants both read and publish on hosted ntfy, so it is set by hand in
            the config file or the environment — never over an HTTP route any
            allowlisted page could reach. A UI can flip the switch; it cannot
            redirect where your alerts go.
            """
            if not self._origin_allowed():
                return
            payload = self._read_json_object(require_object=False)
            if payload is None:
                return
            if not isinstance(payload, dict) or not isinstance(payload.get("enabled"), bool):
                self._send_json(400, {"error": 'body must be {"enabled": true|false}'})
                return
            state = save_pushes(payload["enabled"])
            if not state["configured"]:
                # 409 rather than 400: the request was well-formed, the machine
                # just has nowhere to send to. Distinct from "you sent nonsense"
                # so a client can show the right thing — "set a topic first".
                self._send_json(409, {"error": "no ntfy topic configured", **state})
                return
            self._send_json(200, state)

        def _handle_notify_test(self) -> None:
            """POST /notify/test — publish a test notification right now.

            Bypasses grace, presence and cooldown on purpose: the user pressed a
            button and is owed a straight answer about whether the transport
            works. It still spends a budget unit, so the button cannot be used to
            climb over the daily ceiling.

            Answers `sent` rather than 5xx on a transport failure — a phone that
            did not buzz is a normal, expected outcome to report (bad topic, no
            network), not a bridge error.
            """
            if not self._origin_allowed():
                return
            sent = notifier.send_test()
            self._send_json(200, {"ok": True, "sent": sent, **notifier.state()})

        def _handle_notify_send(self) -> None:
            """POST /notify/send {"title", "body", "tags"?, "open"?} — a local tool reports an event
            finished (a benchmark, a long run). Policy and the text limits: owned by
            `NotifyDaemon.send_event` in notify.py — see the note there. `open` names where a tap
            lands (notify.py `EVENT_DOORS`); any other value is a 400.

            Origin-guarded like /notify/test: it spends a budget unit. Answers 200 with
            `sent` + `reason` on every policy outcome, as /notify/test does — a phone that
            did not buzz is an outcome, and the caller must never fail its run over it.
            """
            if not self._origin_allowed():
                return
            payload = self._read_json_object()
            if payload is None:
                return
            title, body, tags, door = payload.get("title"), payload.get("body"), payload.get("tags"), payload.get("open")
            if (
                not isinstance(title, str)
                or not title.strip()
                or not isinstance(body, str)
                or (tags is not None and not isinstance(tags, str))
                or (door is not None and (not isinstance(door, str) or door not in EVENT_DOORS))
            ):
                self._send_json(400, {"error": 'body must be {"title": str, "body": str, "tags"?: str, "open"?: a known door}'})
                return
            sent, reason = notifier.send_event(title, body, tags, door)
            self._send_json(200, {"ok": True, "sent": sent, "reason": reason, **notifier.state()})

        def _handle_session_icon(self) -> None:
            """POST /session-icon {"session": <name>, "icon": <id> | null} — record or
            clear a session's explicit icon pick (see icons.py for what an id is and
            why membership in the client catalogs is deliberately not checked).
            Origin-guarded like /kill-session: it writes to disk. Both clients pick
            up the change on their next /snapshot poll.
            """
            body = self._session_body()
            if body is None:
                return
            payload, session = body
            icon = payload.get("icon")
            if icon is not None and (not isinstance(icon, str) or not ICON_TOKEN_RE.fullmatch(icon)):
                self._send_json(400, {"error": "icon must be null or a short lowercase token"})
                return
            icon_store.set(session, icon)
            click.echo(f"  icon: {session}: {icon or '(auto)'}")
            notify_snapshot()
            self._send_json(200, {"ok": True, "session": session, "icon": icon})

        def _handle_session_star(self) -> None:
            """POST /session-star {"session": <name>, "starred": <bool>} — the operator stars a
            session to come back to, or clears that star (stars.py owns what a star is and what
            happens to it at a rename, a close and a reopen). Origin-guarded like /session-icon:
            it writes to disk. Idempotent: starring a starred session answers 200 and changes
            nothing. 200 {ok, session, starred} · 400 bad body · 404 no such session (a star on a
            name nothing holds would wait for whoever takes that name next) · 503 no store."""
            body = self._session_body()
            if body is None:
                return
            if stars is None:
                self._send_json(503, {"error": "this bridge keeps no stars"})
                return
            payload, session = body
            starred = payload.get("starred")
            if not isinstance(starred, bool):
                self._send_json(400, {"error": "starred must be true or false"})
                return
            # Clearing never needs the session to exist: that is how a stale star is removed.
            if starred and session not in list_tmux_sessions():
                self._send_json(404, {"error": f"no session named '{session}'"})
                return
            if stars.set(session, starred):
                click.echo(f"  star: {session}: {'on' if starred else 'off'}")
                notify_snapshot()
            self._send_json(200, {"ok": True, "session": session, "starred": starred})

        def _handle_session_pause(self) -> None:
            """POST /session-pause {"session": <name>, "paused": <bool>, "until"?: <epoch seconds> | null}
            — the operator sets a session aside, or resumes it (pauses.py owns what a pause is, how one
            ends and what a rename, a close and a reopen do to it). Origin-guarded like /session-star:
            it writes to disk. Idempotent. 200 {ok, session, paused, until} · 400 bad body or `until` ·
            404 no such session (only on a pause: a resume is how a stale one is cleared) · 503 no store."""
            body = self._session_body()
            if body is None:
                return
            if pauses is None:
                self._send_json(503, {"error": "this bridge keeps no pauses"})
                return
            payload, session = body
            paused = payload.get("paused")
            if not isinstance(paused, bool):
                self._send_json(400, {"error": "paused must be true or false"})
                return
            until = payload.get("until")
            if paused:
                refusal = pauses.check_until(until)
                if refusal is not None:
                    self._send_json(400, {"error": refusal})
                    return
                if session not in list_tmux_sessions():
                    self._send_json(404, {"error": f"no session named '{session}'"})
                    return
            ends = float(until) if paused and until is not None else None
            if pauses.set(session, paused, ends, seen_at_pause(session) if paused else ()):
                click.echo(f"  pause: {session}: {'on' if paused else 'off'}")
                notify_snapshot()
            self._send_json(200, {"ok": True, "session": session, "paused": paused, "until": ends})

        def _topic_since(self, raw: object) -> tuple[bool, float | None]:
            """`since` as a tmux `session_created` (whole epoch seconds), or None when absent."""
            if raw is None or raw == "":
                return True, None
            text = str(raw)
            if not text.isdigit() or len(text) != 10 or text.startswith("0"):
                self._send_json(400, {"error": "since must be whole epoch seconds"})
                return False, None
            return True, float(text)

        def _handle_get_topic_labels(self) -> None:
            """GET /topic-labels?session=<name>[&since=<epoch s>] — the NAME card: the session's auto
            name, the request it was named from, and the live verdict (topic_labels.py owns the rows).
            It serves the operator's prompt text, so a no-cors probe is refused like the ledger's."""
            if not self._expensive_route_guard():
                return
            if topic_labels is None:
                self._send_json(503, {"error": "this bridge has no name-label log"})
                return
            query = self._query()
            session = (query.get("session") or [""])[0]
            if not SESSION_NAME_RE.fullmatch(session):
                self._send_json(400, {"error": "invalid session name"})
                return
            ok, since = self._topic_since((query.get("since") or [None])[0])
            if not ok:
                return
            body = topic_labels.view(session, since)
            body["shown"] = auto_names.get_all().get(session) if auto_names is not None else None
            self._send_json(200, body)

        def _handle_post_topic_labels(self) -> None:
            """POST /topic-labels {"session", "verdict": "fits"|"wrong", "better"?, "since"?} — the NAME
            card's answer on the session's auto name. A `better` name on a vc-N row becomes its label
            at once, as a final one (`SessionNameStore.adopt`); the tmux name stays, so the live pane
            and Laya's subject never move."""
            if not self._origin_allowed():
                return
            if topic_labels is None:
                self._send_json(503, {"error": "this bridge has no name-label log"})
                return
            payload = self._read_json_object()
            if payload is None:
                return
            if set(payload) - {"session", "verdict", "better", "since"}:
                self._send_json(400, {"error": "only session, verdict, better and since may be sent"})
                return
            session, verdict, better = payload.get("session"), payload.get("verdict"), payload.get("better")
            if not isinstance(session, str) or not SESSION_NAME_RE.fullmatch(session):
                self._send_json(400, {"error": "invalid session name"})
                return
            if verdict not in TOPIC_VERDICTS:
                self._send_json(400, {"error": "verdict must be fits or wrong"})
                return
            if better is not None:
                better = better.strip() if isinstance(better, str) else better
                if verdict != "wrong" or not isinstance(better, str) or not better or not valid_title(better):
                    self._send_json(400, {"error": "better is a short name, sent only with wrong"})
                    return
            ok, since = self._topic_since(payload.get("since"))
            if not ok:
                return
            named = topic_labels.view(session, since)["named"]
            if named is None:
                self._send_json(409, {"error": "this session has no auto name to label"})
                return
            relabel = bool(better) and named["session"] == session and auto_names is not None
            if relabel and better.casefold() in {label.casefold() for label in topic_taken(session)}:
                self._send_json(409, {"error": f"'{better}' already names another session"})
                return
            relabeled = relabel and auto_names.adopt(session, better, named=True)
            topic_labels.label(named["session"], named["name"], verdict, via="card", better=better or None)
            if relabeled:
                click.echo(f"  name: {session} → {better} (operator)")
                notify_snapshot()
            self._send_json(
                200,
                {
                    **topic_labels.view(session, since),
                    "relabeled": relabeled,
                    "shown": auto_names.get_all().get(session) if auto_names is not None else None,
                },
            )

        def _handle_get_missions(self) -> None:
            """GET /missions[?mission=<id, id prefix or title>] — every open mission, or
            one with all its notes. 410 for an unknown mission: 404 keeps its one
            meaning, "this bridge predates the route"."""
            if missions is None:
                self._send_json(503, {"error": "this bridge has no mission store"})
                return
            if (self._query().get("standing") or [None])[0] == "1":
                self._send_json(200, missions.standing_state())
                return
            ref = (self._query().get("mission") or [None])[0]
            if ref is None:
                self._send_json(200, missions.state())
                return
            try:
                self._send_json(200, missions.detail(ref))
            except MissionError as err:
                self._send_json(410, {"error": str(err)})

        def _note_decision(self, session: str, event: str, payload: dict) -> None:
            if event == "PreToolUse":
                asked = decisions.asked(session, payload.get("tool_input"))
                if decision_judge is not None:
                    decision_judge.asked(session, asked)
            elif event == "PostToolUse":
                rows = decisions.answered(
                    session,
                    payload.get("tool_input"),
                    payload.get("tool_response"),
                    mission=missions.mission_of(session) if missions is not None else None,
                    cwd=payload.get("cwd") if isinstance(payload.get("cwd"), str) else None,
                )
                if decision_judge is not None and rows:
                    decision_judge.answered(session, rows)

        def _handle_get_decisions(self) -> None:
            """GET /decisions — the ledger's counts, the shadow judge's agreement and the newest
            answers (decisions.py owns every number), plus `capture_blocked`: the Claude accounts whose
            hooks would drop every answer. Absent when this bridge cannot judge (no profiles, no port)."""
            if decisions is None:
                self._send_json(503, {"error": "this bridge has no decision ledger"})
                return
            summary = decisions.summary()
            port = bridge_info.get("status_port")
            if profiles is not None and port:
                summary["capture_blocked"] = capture_blocked(profiles.summary(port, HOOK_EVENTS_BY_KIND))
            self._send_json(200, summary)

        def _handle_rack_metrics(self) -> None:
            if not self._expensive_route_guard():
                return
            self._send_json(*metrics_response(rack_metrics, "summary", query=self._query()))

        def _write_rack_metrics(self, route: str) -> None:
            if not self._origin_allowed():
                return
            body = self._read_json_object()
            if body is None:
                return
            self._send_json(
                *metrics_response(
                    rack_metrics, route, body=body, record_of=records.get if records is not None else lambda _: None
                )
            )

        def _handle_rack_metric_event(self) -> None:
            self._write_rack_metrics("event")

        def _handle_rack_metric_settings(self) -> None:
            self._write_rack_metrics("settings")

        def _handle_decisions_import(self) -> None:
            """POST /decisions/import {} — the DECISIONS row's IMPORT: append the operator calls written
            in the project's documents (decisions.py `DOC_DECISION_RES`), once each. Takes no path: the
            root is the bridge's start directory and the globs are the operator's (settings.py
            `decision_docs`), so a page cannot point the scan anywhere."""
            if not self._origin_allowed():
                return
            if self._read_json_object() is None:
                return
            if decisions is None or not decisions.enabled:
                self._send_json(503, {"error": "this bridge has no decision ledger"})
                return
            docs = doc_files(Path(start_dir or os.getcwd()), settings.decision_docs)
            added = decisions.import_docs(docs)
            self._send_json(200, {"ok": True, "added": added, "message": f"{added} new from {len(docs)} docs"})

        def _handle_ledger_history(self) -> None:
            # Local/tailnet reads inherit the host and origin guards; also reject no-cors
            # browser probes before doing a bounded SQLite search (reader.py owns limits).
            if not self._expensive_route_guard():
                return
            route = urlsplit(self.path).path.rsplit("/", 1)[-1]
            status, body = read_history(ledger_dir(), route, self._query())
            self._send_json(status, body)

        def _handle_rack_search(self) -> None:
            """GET /ledger/rack-search?q=&s=… — the rack's search box, past the titles: which of these
            live sessions SAID every term. Owner: ledger/rack_search.py — see the note there. The same
            guards as the history reads; it reads conversation text too."""
            if not self._expensive_route_guard():
                return
            status, body = rack_search(ledger_dir(), self._query(), bind_rack_rows, rack_tails, account_roots)
            self._send_json(status, body)

        def _handle_trial_arms(self) -> None:
            """GET /ledger/trial-arms?sample=&days= — the script runner trial's two arms, read from the
            ledger (ledger/trial_arms.py owns every number; reader.py the caching and the one-at-a-time).
            Behind the rack's `script_runner` switch like every runner route: off, 403 `runner_off`, and
            nothing is read. The same guards as the history reads: it reads whole transcripts."""
            if not self._expensive_route_guard():
                return
            if not runs.access.rack_on():
                self._send_json(*runner_refusal(403, RUNNER_OFF, "the script runner is off for this rack"))
                return
            status, body = read_trial_arms(ledger_dir(), self._query())
            self._send_json(status, body)

        def _handle_ledger_status(self) -> None:
            """GET /ledger/status — the session ledger's counts (`ledger/ingest.py` `ledger_status`,
            counts only, never text) plus the timer's last child run. Cached `LEDGER_STATUS_TTL`: the
            OPS row polls, and a count over a few hundred thousand rows is not free."""
            now = time.monotonic()
            cached = ledger_status_cache.get("value")
            if cached is None or now - ledger_status_cache.get("at", 0.0) > LEDGER_STATUS_TTL:
                try:
                    cached = ledger_status(ledger_dir(), roots=account_roots())
                except (OSError, sqlite3.Error) as exc:
                    cached = {"enabled": True, "ingested": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
                ledger_status_cache.update(value=cached, at=now)
            body = dict(cached)
            if ledger is not None:
                body["scheduler"] = {
                    "last": ledger.last,
                    "child_running": ledger.child_running,
                    "interval_s": LEDGER_INTERVAL_SECONDS,
                }
            self._send_json(200, body)

        def _handle_ledger_ingest(self) -> None:
            """POST /ledger/ingest {} — AGENT RACK › SESSION LEDGER's INGEST NOW: wake the timer. 202; the
            child takes the ingest lock, so a press during a run is a no-op, never a second run."""
            if not self._origin_allowed():
                return
            if self._read_json_object() is None:
                return
            if ledger is None or not ledger.request():
                self._send_json(503, {"error": "this bridge has no session ledger"})
                return
            ledger_status_cache.clear()
            self._send_json(202, {"ok": True, "queued": True})

        def _handle_get_costs(self) -> None:
            """GET /costs — agent spend today and this week, per rack session and mission, and the
            fixer total against its daily cap (session_costs.py owns every number)."""
            if costs is None:
                self._send_json(503, {"error": "this bridge has no cost store"})
                return
            mission_of = missions.mission_of if missions is not None else None
            self._send_json(200, costs.summary(mission_of))

        def _handle_get_stats(self) -> None:
            """GET /stats[?days=1..90] — what TLDRack itself uses, beside what the sessions cost and how often Laya was
            asked. Shape: schemas/src/stats.ts. What counts as the rack's own: owned by rack_stats.py — see the note there."""
            if not self._expensive_route_guard():
                return
            if rack_stats is None:
                self._send_json(503, {"error": "this bridge keeps no stats"})
                return
            asked = (self._query().get("days") or ["7"])[0]
            if not re.fullmatch(r"[1-9][0-9]?", asked) or int(asked) > rack_stats_mod.KEEP_DAYS:
                self._send_json(400, {"error": f"days must be a whole number from 1 to {rack_stats_mod.KEEP_DAYS}"})
                return
            try:
                self._send_json(200, stats_payload(int(asked)))
            except (sqlite3.Error, OSError) as err:
                self._send_json(503, {"error": f"the stats could not be read ({type(err).__name__})"})

        def _handle_error_fix(self) -> None:
            """POST /errors/fix {the OPS › ERRORS row} — write its brief and start a fixer agent in a new
            worktree (error_fix.py owns the brief, the branch and why the row is data). 429 past the
            daily fixer budget (session_costs.py); 503 without the worktree plugin."""
            if not self._origin_allowed():
                return
            body = self._read_json_object()
            if body is None:
                return
            req, error = error_fix.parse_fix_request(body)
            if req is None:
                self._send_json(400, {"error": error})
                return
            if costs is not None and costs.fixer_spend_today() >= fix_cap_usd():
                self._send_json(
                    429,
                    {
                        "error": "fixer budget spent today — raise TLDRACK_FIX_CAP_USD or fix this one by hand",
                        "code": "fixer_budget",
                    },
                )
                return
            worktree = capability("worktree")
            if worktree is None:
                self._send_json(503, {"error": "the worktree plugin is not mounted"})
                return
            owner = (
                missions.owning_mission([req["route"], req["message_shape"], *req["frames"]]) if missions is not None else None
            )
            try:
                brief = error_fix.write_brief(req, error_fix.mission_note(owner))
            except OSError as err:
                self._send_json(500, {"error": f"could not write the brief ({err})"})
                return
            status, result = worktree.handle_post(
                "/create",
                {},
                {
                    "branch": error_fix.branch_for(req["fingerprint"]),
                    "prompt": error_fix.build_prompt(brief),
                    "profile": "auto",
                },
            )[:2]
            if status >= 400:
                self._send_json(status, result if isinstance(result, dict) else {"error": "worktree create failed"})
                return
            if owner is not None:
                try:
                    missions.add_note(
                        owner["id"],
                        "agent-ops",
                        f"Fixer {result.get('session')} started on production error {req['fingerprint']}.",
                    )
                except MissionError:
                    pass
            self._send_json(
                202,
                {
                    "ok": True,
                    "session": result.get("session"),
                    "branch": result.get("branch"),
                    "brief": str(brief),
                    "mission": owner["title"] if owner else None,
                },
            )

        def _handle_post_missions(self) -> None:
            """POST /missions {"op": create|assign|role|note|close, …} — one write
            (missions.py owns each). An Origin means a rack page, so its note is the
            operator's; a CLI has none and names its session. A label, not a credential."""
            if not self._origin_allowed():
                return
            if missions is None:
                self._send_json(503, {"error": "this bridge has no mission store"})
                return
            payload = self._read_json_object()
            if payload is None:
                return
            try:
                changed = missions.apply(payload.get("op"), payload, operator=self.headers.get("Origin") is not None)
            except MissionNotFound as err:
                self._send_json(410, {"error": str(err)})
                return
            except MissionError as err:
                self._send_json(400, {"error": str(err)})
                return
            self._send_json(200, {"ok": True, "mission": changed})

        def _handle_get_next_step(self) -> None:
            """GET /next-step[?days=N] — the suggester's mode and the log's verdict over the last N days
            (default 7): suggested, taken, dismissed, ignored, the take rate (next_step.py `summarize`).
            Counts only, never transcript text."""
            if next_steps is None:
                self._send_json(503, {"error": "this bridge has no next-step suggester"})
                return
            raw_days = (self._query().get("days") or ["7"])[0]
            try:
                days = float(raw_days)
            except ValueError:
                self._send_json(400, {"error": "days must be a number"})
                return
            since = time.time() - days * 86400 if 0 < days <= 365 else None
            self._send_json(200, next_steps.status(since))

        def _handle_next_step_event(self) -> None:
            """POST /next-step/event {session, event: shown|dismissed|press, hash?, action?, via?} —
            what the rack did about a suggestion (next_step.py `parse_event`). A press is REPORTED,
            never performed: the rack fired its own control already."""
            if not self._origin_allowed():
                return
            body = self._read_json_object()
            if body is None:
                return
            if next_steps is None:
                self._send_json(503, {"error": "this bridge has no next-step suggester"})
                return
            event, error = next_step_mod.parse_event(body)
            if event is None:
                self._send_json(400, {"error": error})
                return
            session = event["session"]
            if event["event"] == "shown":
                recorded: object = next_steps.note_shown(session, event["hash"])
            elif event["event"] == "dismissed":
                recorded = next_steps.note_dismiss(session, event["hash"])
            else:
                recorded = next_steps.note_press(session, event["action"], event["via"], event["hash"])
            self._send_json(200, {"ok": True, "recorded": recorded})

        def _handle_next_step_settings(self) -> None:
            """POST /next-step/settings {"mode": off|shadow|live} — AGENT RACK › NEXT STEP's switch."""
            if not self._origin_allowed():
                return
            body = self._read_json_object()
            if body is None:
                return
            if next_steps is None:
                self._send_json(503, {"error": "this bridge has no next-step suggester"})
                return
            try:
                changed = save_next_step(body.get("mode"))
            except ValueError as err:
                self._send_json(400, {"error": str(err)})
                return
            self._send_json(200, {"ok": True, "mode": next_steps.mode, "changed": changed})

        def _handle_open_work_dismiss(self) -> None:
            """POST /open-work/dismiss {"session": <name>} — ✗ NOT OPEN: clear Laya's ⚠️ on a row until
            its next turn end, and record the operator's answer to it as a label (open_work.py § The
            operator's grade). The row is cleared and repainted first; `graded` says whether a label
            now stands. A caller the plugin refuses for a label still clears the mark, ungraded, and so does a turn
            the blind study holds (`study_held`)."""
            body = self._session_body()
            if body is None:
                return
            _, session = body
            verdict = store.dismiss_open_work(session)
            grade = None
            if verdict is not None:
                verdict_left_row(session, "dismissed")
                # ✗ says no work is open, so the loop it belonged to is closed (attention.py § 3).
                if loops is not None:
                    loops.forget(session)
                signals.put("warning_dismissed", session)
                notify_snapshot()
                grade = grade_verdict(laya_grader(self.headers), verdict, is_open_now=False)
                click.echo(f"  open-work: {session}: dismissed (grade: {grade})")
            self._send_json(
                200,
                {"ok": True, "session": session, "cleared": verdict is not None, "graded": grade in (GRADE_RECORDED, GRADE_KEPT)},
            )

        def _handle_open_work_confirm(self) -> None:
            """POST /open-work/confirm {"session": <name>} — ✓ STILL OPEN: the operator says the ⚠️ is
            right. The ⚠️ and its loop stay as they are (the work IS open); the answer is recorded as a
            label (a text that already has one keeps it), an `accepted` reaction goes to the ledger,
            and the row carries `open_work_graded` from then on, so the menu stops offering a second
            ✓. `graded` false: no label stands (no ⚠️ on the row, or the grade could not be written),
            and the row is unchanged."""
            body = self._session_body()
            if body is None:
                return
            _, session = body
            verdict = store.open_work_verdict(session)
            grade = grade_verdict(laya_grader(self.headers), verdict, is_open_now=True)
            graded = grade in (GRADE_RECORDED, GRADE_KEPT) and store.mark_open_work_graded(session, verdict["decision_id"])
            if graded:
                open_work_reactions.accepted(session)
                signals.put("warning_confirmed", session)
                click.echo(f"  open-work: {session}: still open (grade: {grade})")
                notify_snapshot()
            self._send_json(200, {"ok": True, "session": session, "graded": graded})

        def _handle_open_work_snooze(self) -> None:
            """POST /open-work/snooze {"session": <name>} — ⏸ "seen, not now": park the row's open-work
            loop, so this ⚠️ and every repeat of it draw nothing until the operator next prompts that
            session (attention.py § 3). Not a grade: Laya's ledger hears nothing. Persisted."""
            body = self._session_body()
            if body is None:
                return
            _, session = body
            if loops is None:
                self._send_json(503, {"error": "this bridge keeps no open-work loops"})
                return
            snoozed = store.get(session).get("open_work") is True and loops.park(session)
            if snoozed:
                signals.put("warning_snoozed", session)
                click.echo(f"  open-work: {session}: seen, not now")
                notify_snapshot()
            self._send_json(200, {"ok": True, "session": session, "snoozed": snoozed})

        def _handle_open_work_read(self) -> None:
            """POST /open-work/read {"session": <name>} — the operator opened this session's pane, so its
            answer to read is read (open_work.py § An answer to read). The ✅ stays; only
            `answer_to_read` drops, on the row and in the kept copy. Not a grade: Laya hears nothing.
            `cleared` false: the row drew no 📖 (its verdict is still stamped read: `mark_answer_read`)."""
            body = self._session_body()
            if body is None:
                return
            _, session = body
            stamped, cleared = store.mark_answer_read(session)
            if stamped and verdicts is not None:
                verdicts.mark_read(session)
            if cleared:
                notify_snapshot()
            self._send_json(200, {"ok": True, "session": session, "cleared": cleared})

        def _note_permission(
            self, session: str, event: str, payload: dict, profile_hint: object, transcript_path: object
        ) -> None:
            """Feed the shadow permission ledger (permission_ledger.py). It decides
            nothing and must never cost the hook its answer, so it cannot raise."""
            try:
                events = transcripts.tool_events(session)
                if event != "PermissionRequest":
                    permissions.observe(session, event, payload, events)
                    return
                profile_id = profile_hint if isinstance(profile_hint, str) else None
                kind = (profiles.kind_of(profile_id) if profiles is not None and profile_id else None) or (
                    "claude" if normalize_transcript_path(transcript_path) else "codex"
                )
                permissions.request(session, payload, profile=profile_id, kind=kind, tool_events=events)
            except Exception as err:  # noqa: BLE001 — a ledger bug must not fail a hook
                click.echo(f"tldrack: permission ledger failed ({err})", err=True)

        def _permission_since(self) -> float | None:
            raw = (self._query().get("since") or [None])[0]
            try:
                return float(raw) if raw is not None else None
            except ValueError:
                return None

        # ── the LEAD launch and the decision inbox (lead/service.py, inbox.py) ────────────────

        def _unavailable(self, part: object, what: str) -> bool:
            if part is None:
                self._send_json(
                    503, {"ok": False, "error": f"no {what} on this bridge (it was built without one, or has no launch profiles)"}
                )
                return True
            return False

        def _handle_lead_state(self) -> None:
            """GET /lead/state — every run; with `?session=<name>`, only whether that session is a LEAD and its
            merge setting, which is what a pane's toggle draws (index_patch.py; lead/runs.py § THE MERGE SETTING)."""
            if self._unavailable(lead_service, "LEAD store") or lead_service is None:
                return
            session = self._query().get("session")
            if session is not None:
                if not SESSION_NAME_RE.fullmatch(session[0]):
                    self._send_json(400, {"error": "invalid session name"})
                    return
                self._send_json(200, lead_service.merge_view(session[0]))
                return
            # One look at the plans for the whole answer, and a new one for the next (lead/state_reuse.py).
            look = plans.look() if plans is not None else None
            state = lead_service.state_view(look)
            # Which plan each run follows, and which plan step each run step delivers (lead/plan_link.py).
            self._send_json(200, plan_link.annotate(state, look) if look is not None else state)

        def _handle_operator_tasks(self) -> None:
            if operator_tasks is None:
                self._unavailable(None, "operator tasks")
                return
            self._send_json(200, operator_tasks.view())

        def _handle_inbox(self) -> None:
            inbox = decision_inbox
            if inbox is None:
                self._unavailable(inbox, "decision inbox")
                return
            run = (parse_qs(urlparse(self.path).query).get("run") or [None])[0]
            # Additive `withdrawn`: what an asker took back in the last day, with its reason (inbox.py § WITHDRAWN).
            self._send_json(200, {"decisions": inbox.open_rows(run), "withdrawn": inbox.withdrawn_rows(run)})

        def _handle_decision_secret(self) -> None:
            why = secret_refusal(self.headers, self._allows_origin)
            if why is not None:
                self._send_json(403, {"ok": False, "error": why})
                return
            self._send_json(200, {"secret": secret.value})

        def _not_the_operator(self, what: str, instead: str | None = None) -> bool:
            """Whether this request lacks the operator's decision secret (decision_secret.py); its 403 is then sent.
            `what` opens the refusal, up to "the operator's". `instead`: what an agent may do, only `ASK_INSTEAD`."""
            why = answer_refusal(self.headers, secret, self._allows_origin)
            if why is not None:
                more = f" ({instead})" if instead else ""
                self._send_json(403, {"ok": False, "error": f"{what} the operator's: {why}{more}"})
            return why is not None

        def _pane_caller(self) -> tuple[str, str] | None:
            """`(pane, session)` when the request's X-VC-Pane resolves to a session, else None. What a lead
            rebind and an operator's grant read (lead/service.py `Caller`): never a name the body sent."""
            pane = (self.headers.get(PANE_HEADER) or "").strip()
            session = pane_sessions.session_of(pane) if pane else None
            return (pane, session) if session is not None else None

        def _lead_caller(self, payload: dict) -> str | None:
            """The CLI's own session: its pane (X-VC-Pane) first, the name it sent second."""
            resolved = self._pane_caller()
            if resolved is not None:
                return resolved[1]
            named = payload.get("session")
            return named if isinstance(named, str) else None

        def _handle_lead_verb(self) -> None:
            """POST /lead/<verb> — the LEAD's, a worker's, or the operator's verb (`OPERATOR_LEAD_VERBS`)."""
            if not self._origin_allowed() or self._unavailable(lead_service, "LEAD store"):
                return
            payload = self._read_json_object(LEAD_BODY_MAX)
            if payload is None:
                return
            verb = urlsplit(self.path).path.rsplit("/", 1)[-1]
            # Starting a lead and a lead's limits (whether it may merge, how many workers it may run) are the operator's,
            # so no agent's shell may reach them: the operator's page carries the decision secret, as an answer does
            # (decision_secret.py). A launch may also name reviews, which use the operator's plan (lead/review_choice.py).
            if f"/lead/{verb}" in OPERATOR_LEAD_VERBS and self._not_the_operator("starting a lead and its settings are"):
                return
            if verb == "launch" and not plan_link.picked_plan(payload, plans.get if plans is not None else None):
                self._send_json(404, {"ok": False, "error": "no such plan on this bridge: reload the PLANS page"})
                return
            # A lead's key (lead/keys.py): read here, handed on, never logged or echoed.
            key = (self.headers.get(LEAD_KEY_HEADER) or "").strip() or None
            self._send_json(*lead_service.handle(verb, payload, self._lead_caller(payload), key, self._pane_caller()))

        # ── plans (plans.py) ──────────────────────────────────────────────────────────────────

        def _keyed_lead(self) -> str | None:
            """The lead identity this request's lead key speaks for, or None (lead/keys.py)."""
            key = (self.headers.get(LEAD_KEY_HEADER) or "").strip()
            return lead_service.key_identity(key) if key and lead_service is not None else None

        def _caller_lineage(self, payload: dict) -> str | None:
            """The lineage id of the session a CLI call came from, or None: a lead's key first (it speaks for the
            lead wherever its conversation runs: lead/keys.py), else its pane, as `_lead_caller`."""
            keyed = self._keyed_lead()
            if keyed is not None:
                return keyed
            session = self._lead_caller(payload)
            row = next((row for row in snapshot_payload().get("sessions") or [] if row.get("session") == session), None)
            return ((row or {}).get("lineage") or {}).get("id")

        def _verified_lineage(self) -> str | None:
            """The caller's lineage id as the bridge can prove it: a lead's key, else the session its pane
            (X-VC-Pane) resolves to. Never a name the body sent, unlike `_caller_lineage`: a checklist write is
            authorized by it (checklists.py § owned by a lineage)."""
            keyed = self._keyed_lead()
            if keyed is not None:
                return keyed
            resolved = self._pane_caller()
            if resolved is None:
                return None
            row = next((row for row in snapshot_payload().get("sessions") or [] if row.get("session") == resolved[1]), None)
            found = ((row or {}).get("lineage") or {}).get("id")
            return found if isinstance(found, str) else None

        def _checklist_family(self) -> tuple[dict[str, str | None], dict[str, str]]:
            """Each live lineage id's parent, and each live session name's lineage id, off the tmux stamps."""
            parents: dict[str, str | None] = {}
            names: dict[str, str] = {}
            for row in snapshot_payload().get("sessions") or []:
                lineage = row.get("lineage") if row.get("live") else None
                if isinstance(lineage, dict) and isinstance(lineage.get("id"), str):
                    parents[lineage["id"]] = lineage.get("parent_id")
                    names[row["session"]] = lineage["id"]
            return parents, names

        def _checklist_call(self) -> tuple[ChecklistStore, dict, str] | None:
            """The guards every checklist verb shares: the store, the body, and a caller with a provable lineage."""
            if not self._origin_allowed() or self._unavailable(checklists, "checklist store") or checklists is None:
                return None
            payload = self._read_json_object(checklists_mod.MAX_BODY_BYTES)
            if payload is None:
                return None
            caller = self._verified_lineage()
            if caller is None:
                self._send_json(
                    409,
                    {
                        "ok": False,
                        "error": "the bridge cannot tell which session asks: run it in a rack session's own pane "
                        "(one the rack started, so it carries a lineage stamp)",
                    },
                )
                return None
            return checklists, payload, caller

        def _checklist_owner(self, store: ChecklistStore, payload: dict, caller: str) -> str | None:
            """The checklist a tick or read means: the session `of` names, else the caller's own, else its nearest
            ancestor's. Answers 404 or 403 itself and returns None when there is none the caller may touch."""
            parents, names = self._checklist_family()
            named = payload.get("of")
            if named is not None:
                owner = names.get(named) if isinstance(named, str) else None
                if owner is None:
                    self._send_json(404, {"ok": False, "error": f"no live rack session {named!r} with a lineage stamp"})
                    return None
            else:
                owner = checklists_mod.owner_for(caller, parents, store.has)
                if owner is None:
                    self._send_json(
                        404, {"ok": False, "error": "no checklist here or above: `tldrack plan sync <file.md>` makes one"}
                    )
                    return None
            if not checklists_mod.authorized(caller, owner, parents):
                self._send_json(
                    403,
                    {
                        "ok": False,
                        "error": "that checklist is another session's: only its owner or a session it started may tick it",
                    },
                )
                return None
            return owner

        def _handle_checklist_sync(self) -> None:
            """POST /checklist/sync {title, items, source?}: the caller's own checklist, parsed from its Markdown by
            the CLI. Merged with what the store holds (checklists.py § who wins on a resync)."""
            call = self._checklist_call()
            if call is None:
                return
            store, payload, caller = call
            resolved = self._pane_caller()
            try:
                view = store.sync(caller, resolved[1] if resolved else None, payload)
            except ChecklistError as err:
                self._send_json(400, {"ok": False, "error": str(err)})
                return
            self._send_json(200, {"ok": True, "checklist": view})
            notify_snapshot()

        def _handle_checklist_tick(self) -> None:
            """POST /checklist/tick {item, state?, of?}: one item to done (or `working`, `todo`), by the owner or a
            session descended from it."""
            call = self._checklist_call()
            if call is None:
                return
            store, payload, caller = call
            owner = self._checklist_owner(store, payload, caller)
            if owner is None:
                return
            try:
                view = store.tick(owner, payload.get("item"), payload.get("state", "done"), caller)
            except ChecklistError as err:
                self._send_json(400, {"ok": False, "error": str(err)})
                return
            self._send_json(200, {"ok": True, "checklist": view})
            notify_snapshot()

        def _handle_checklist_mine(self) -> None:
            """POST /checklist/mine {of?}: the checklist a tick would touch, with its items and ids."""
            call = self._checklist_call()
            if call is None:
                return
            store, payload, caller = call
            owner = self._checklist_owner(store, payload, caller)
            if owner is not None:
                self._send_json(200, {"ok": True, "checklist": store.get(owner)})

        def _plan_mirror(self) -> PlanStore | None:
            """The plan mirror, or None once it has answered 503 for a bridge built without one."""
            if plans is None:
                self._unavailable(plans, "plan mirror")
            return plans

        def _handle_plans(self) -> None:
            """GET /plans[?list=1 | ?key=<key>][&known=<revision>]: every plan whole, or the smaller answer asked for
            (plans.py § the smaller answers)."""
            mirror = self._plan_mirror()
            if mirror is None:
                return
            query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
            version, key, known = (query.get(name, [None])[0] for name in ("list", "key", "known"))
            if key is not None and not PLAN_KEY.fullmatch(key):
                self._send_json(400, {"error": "key must be a plan's key: 16 hex digits"})
                return
            self._send_json(200, mirror.answer(version=version, key=key, known=known))

        def _handle_plan_page(self) -> None:
            """GET /plan/page?plan=<key>: the pushed page, confined by its own response (plans.py `PAGE_POLICY`)."""
            mirror = self._plan_mirror()
            if mirror is None:
                return
            page = mirror.page((self._query().get("plan") or [""])[0])
            if page is None:
                self._send_json(404, {"error": "no page for that plan: `tldrack plan sync` pushes one"})
                return
            body = page.encode()
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", PAGE_POLICY)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _handle_plan_push(self) -> None:
            """POST /plan {path, plan, page?}: the CLI's push after a write. Checked again here (plans.py)."""
            mirror = self._plan_mirror() if self._origin_allowed() else None
            payload = self._read_json_object(MAX_PLAN_BODY_BYTES) if mirror is not None else None
            if mirror is None or payload is None:
                return
            try:
                row = mirror.put(payload.get("path"), payload.get("plan"), payload.get("page"), self._caller_lineage(payload))
            except PlanError as err:
                self._send_json(400, {"ok": False, "error": str(err)})
                return
            self._send_json(200, {"ok": True, "key": row["key"]})

        def _handle_plan_mine(self) -> None:
            """POST /plan/mine: the plan file the calling session follows, or null. A LEAD and its workers
            follow their run's plan; any other session the plan it last pushed (plans.py § who follows)."""
            mirror = self._plan_mirror() if self._origin_allowed() else None
            payload = self._read_json_object() if mirror is not None else None
            if mirror is None or payload is None:
                return
            session, keyed = self._lead_caller(payload), self._keyed_lead()
            if keyed is not None and lead_service is not None:
                led = lead_service.plan_path_of_lead(keyed)
            else:
                led = lead_service.plan_path_of(session) if lead_service is not None and session else None
            found = mirror.plan_for_path(led) if led else mirror.plan_of_follower(self._caller_lineage(payload))
            self._send_json(200, {"ok": True, "path": found["path"] if found else None, "key": found["key"] if found else None})

        def _handle_plan_led(self) -> None:
            """POST /plan/led {path, step}: does an unfinished step of the caller's LEAD run deliver this plan
            step? Then the run's verified close ticks it, never a hand (lead/plan_link.py owns why)."""
            mirror = self._plan_mirror() if self._origin_allowed() else None
            payload = self._read_json_object() if mirror is not None else None
            if mirror is None or payload is None:
                return
            session = self._lead_caller(payload)
            role = lead_service.role_of(session) if lead_service is not None and session else None
            answer: dict = {"ok": True, "led": False}
            if lead_service is not None and role is not None and role[1]:
                found = mirror.plan_for_path(lead_service.plan_path_of(session or ""))
                named = mirror.plan_for_path(payload.get("path"))
                step_id = payload.get("step")
                if found is not None and named is not None and found["key"] == named["key"] and isinstance(step_id, str):
                    steps = lead_service.runs.steps(role[1])
                    run_step = plan_link.led_step(steps, found["plan"], step_id)
                    if run_step is not None:
                        answer = {"ok": True, "led": True, "run": role[1], "run_step": run_step["step_id"]}
                    elif any(s["id"] == step_id and s.get("checks") for s in found["plan"]["steps"]):
                        heads = plan_link.delivered_heads(steps, found["plan"], step_id)
                        if heads:
                            answer["revision"] = heads[0] if len(heads) == 1 else None
            self._send_json(200, answer)

        def _handle_plan_forget(self) -> None:
            """POST /plan/forget {key}: drop one plan from the mirror (the PLANS page). Its file is not touched."""
            mirror = self._plan_mirror() if self._origin_allowed() else None
            payload = self._read_json_object() if mirror is not None else None
            if mirror is None or payload is None:
                return
            if not mirror.forget(payload.get("key")):
                self._send_json(404, {"ok": False, "error": "no such plan on this bridge"})
                return
            self._send_json(200, {"ok": True})

        def _handle_plan_complete(self) -> None:
            """POST /plan/complete {key, completed: bool}: the operator's mark on a plan, or its REOPEN. Its file
            is not touched and no step is ticked (plans.py § marked complete)."""
            mirror = self._plan_mirror() if self._origin_allowed() else None
            payload = self._read_json_object() if mirror is not None else None
            if mirror is None or payload is None:
                return
            completed = payload.get("completed")
            if not isinstance(completed, bool):
                self._send_json(400, {"ok": False, "error": "completed must be true or false"})
                return
            row = mirror.set_completed(payload.get("key"), completed)
            if row is None:
                self._send_json(404, {"ok": False, "error": "no such plan on this bridge"})
                return
            self._send_json(200, {"ok": True, "key": row["key"], "completed_at": row["completed_at"]})

        def _handle_plan_ask(self) -> None:
            """POST /plan/ask {kind: new|import, about?, path?, session | new_session: {cwd?}}: a NEW PLAN or
            IMPORT PLAN request, put in a live session's input with no Enter, or handed to a session started
            for it as its first prompt. What is written, why the request cannot choose the words, and why a new
            session is the one door that sends: plan_ask.py. When the line cannot go anywhere now, the answer
            says why and carries the line, so the page can offer it to copy."""
            if not self._origin_allowed():
                return
            payload = self._read_json_object(plan_ask.BODY_MAX_BYTES)
            if payload is None:
                return
            try:
                text = plan_ask.request_text(payload.get("kind"), about=payload.get("about"), path=payload.get("path"))
                fresh = plan_ask.new_session_of(payload)
            except PlanError as err:
                self._send_json(400, {"ok": False, "error": str(err)})
                return
            if fresh is not None:
                status, body = start_plan_session(text, fresh)
                self._send_json(status, body)
                return
            session = payload.get("session")
            row = next((row for row in turn_rows_now() if row.get("session") == session), None)
            if row is None or not isinstance(session, str):
                self._send_json(404, {"ok": False, "error": "no such live session", "text": text})
                return
            role = lead_service.role_of(session) if lead_service is not None else None
            refusal = plan_ask.refusal_for_lead(payload.get("kind"), role is not None and role[0] == "lead")
            if refusal is None:
                cli = profiles.kind_of(row.get("profile")) if profiles is not None else None
                refusal = draft_line(session, cli, row.get("state"), text)
            if refusal is not None:
                self._send_json(409, {"ok": False, "error": f"not put in {session}: {refusal}", "text": text})
                return
            self._send_json(200, {"ok": True, "session": session, "text": text})

        # ── Shared memory ───────────────────────────────────────────────────────────────────────────────────────
        # The store and the wire own what a record is (shared_memory.py). This route owns WHO: the scope id and the
        # author come from the caller's pane (X-VC-Pane → its session → its snapshot row's lineage, and its LEAD run
        # from the run's roles), never from the request, which `memory_*_request` refuse when it tries to say. A pane
        # header that names no live session is refused outright rather than read as no pane: a caller that claims a
        # pane and cannot prove it is not the operator's page. The one pane-free door is a READ of the rack scope:
        # the operator's MEMORY tab. The experimental switch (features.py `shared_memory`) is asked on every
        # request, so switching it off stops the next one; off, nothing is read or stored. Values never leave on a
        # hook reply, the snapshot or a log line: nothing here echoes one.

        def _memory_ready(self, **more: object) -> MemoryStore | None:
            """The store, or None once the refusal is sent: the switch is off, or the bridge has no rack database.
            `more` is what the switch's refusal also carries."""
            if not switches.on(SHARED_MEMORY):
                self._send_json(
                    503,
                    {
                        "ok": False,
                        "error": "shared memory is off: the operator switches on Shared memory on the rack's Settings page",
                        "feature": SHARED_MEMORY,
                        **more,
                    },
                )
                return None
            if self._unavailable(memory_store, "shared memory store"):
                return None
            return memory_store

        def _memory_scope(self, kind: str, *, write: bool) -> tuple[MemoryScope, MemoryAuthor | None]:
            """The scope `kind` means for this caller, and the author a write is stamped with. Raises MemoryRefused."""
            pane = (self.headers.get(PANE_HEADER) or "").strip()
            if not pane:
                if write:
                    raise MemoryRefused("no_writer", "a write comes from a rack session's pane (X-VC-Pane)")
                if kind != "rack":
                    raise MemoryRefused("no_writer", f"a {kind} read comes from a rack session's pane (X-VC-Pane)")
                return MemoryScope.rack(), None
            resolved = self._pane_caller()
            if resolved is None:
                raise MemoryRefused("no_writer", "X-VC-Pane names no live session on this rack")
            session = resolved[1]
            row = next((row for row in snapshot_payload().get("sessions") or [] if row.get("session") == session), None)
            lineage = ((row or {}).get("lineage") or {}).get("id")
            author = None
            if write:
                if not isinstance(lineage, str):
                    raise MemoryRefused("no_writer", f"{session} has no lineage, so a write cannot be tied to it")
                author = MemoryAuthor(lineage, session)
            if kind == "rack":
                return MemoryScope.rack(), author
            if kind == "session":
                if not isinstance(lineage, str):
                    raise MemoryRefused("no_scope", f"{session} has no lineage, so it has no session scope")
                return MemoryScope.session(lineage), author
            role = lead_service.role_of(session) if lead_service is not None else None
            if role is None or not role[1]:
                raise MemoryRefused("no_scope", f"{session} is in no LEAD run, so it has no run scope")
            return MemoryScope.run(role[1]), author

        def _handle_get_memory(self) -> None:
            """GET /memory?scope=&key= (one record, null when absent) or ?scope=[&prefix=][&limit=][&before=]
            (a page, newest first)."""
            store = self._memory_ready()
            if store is None:
                return
            try:
                read = memory_read_request(urlsplit(self.path).query)
                scope, _author = self._memory_scope(read.scope, write=False)
                if read.key is not None:
                    record = store.get(scope, read.key)
                    self._send_json(200, {"record": record.wire() if record is not None else None})
                    return
                self._send_json(200, store.list(scope, prefix=read.prefix, limit=read.limit, before=read.before).wire())
            except MemoryRefused as refused:
                self._send_json(refused.status, refused.reply())

        def _handle_post_memory(self) -> None:
            """POST /memory {op: set|rm, scope, key, if_rev, value?}: a compare-and-set write. A stale `if_rev` is a
            409 carrying the record as it stands (`current`); nothing is retried on the writer's behalf."""
            if not self._origin_allowed():
                return
            store = self._memory_ready()
            if store is None:
                return
            body = self._read_json_object(MEMORY_BODY_MAX_BYTES)
            if body is None:
                return
            try:
                write = memory_write_request(body)
                scope, author = self._memory_scope(write.scope, write=True)
                if write.op == "rm":
                    removed = store.rm(scope, write.key, if_rev=write.if_rev)
                    self._send_json(200, {"ok": True, "scope": scope.kind, "key": write.key, "removed_rev": removed})
                    return
                if author is None:  # _memory_scope stamps every write; this keeps the store's own check honest
                    raise MemoryRefused("no_writer", "a write needs its author")
                record = store.set(scope, write.key, if_rev=write.if_rev, value=write.value, author=author)
                self._send_json(200, {"ok": True, "record": record.wire()})
            except MemoryRefused as refused:
                self._send_json(refused.status, refused.reply())

        # ── Findings ────────────────────────────────────────────────────────────────────────────────────────────
        # What each answers: finding_routes.py, over the store and the parsers of findings.py. Here are the guards that
        # read the request: the Shared memory switch, asked on every one, the caller's pane, resolved as for a note
        # (§ Shared memory), and for an action the decision secret, asked before the body is read. An action asks for no
        # pane. Nothing here tells the snapshot or logs: a finding's text is served by `GET /findings`, a match, an
        # operator's own action and its 409, and by nothing else.

        def _findings_ready(self) -> FindingRoutes | None:
            """The routes' answers, or None once the refusal is sent: `_memory_ready`'s, with the wire's `off`."""
            return finding_routes if self._memory_ready(code="off") is not None else None

        def _answer_finding(self, answer: Callable[[], dict]) -> None:
            try:
                self._send_json(200, answer())
            except (FindingRefused, MemoryRefused) as refused:  # MemoryRefused: the pane, from _memory_scope
                self._send_json(refused.status, refused.reply())

        def _read_findings(self, read: Callable[[str], dict]) -> None:
            def answer() -> dict:
                self._memory_scope("rack", write=False)  # a pane that names no live session is refused
                return read(urlsplit(self.path).query)

            self._answer_finding(answer)

        def _handle_get_findings(self) -> None:
            """GET /findings?[state=][&lineage=][&limit=][&before=] (a page, newest first; with a lineage,
            that session's checklist progress) or ?id=[&before=] (one finding, its history, and its session's progress). An id that is not there is `finding: null`."""
            routes = self._findings_ready()
            if routes is not None:
                self._read_findings(routes.read)

        def _handle_finding_counts(self) -> None:
            """GET /findings/counts[?lineage=]: how many are in each state, how many problems wait, and nothing else."""
            routes = self._findings_ready()
            if routes is not None:
                self._read_findings(routes.counts)

        def _handle_post_finding(self) -> None:
            """POST /findings: a session's submission, stamped with the session its pane (X-VC-Pane) names."""
            self._store_from_pane(lambda routes: routes.submit)

        def _handle_finding_fix(self) -> None:
            """POST /findings/fix: a session's claim that a pull request fixes a finding, stamped the same way."""
            self._store_from_pane(lambda routes: routes.claim)

        def _handle_finding_match(self) -> None:
            """POST /findings/match {description[, submission_id]}: the known problems it looks like. A read, so it takes a
            pane or none, as GET /findings does; one that names a submission is about its sender, so it needs that session."""
            self._post_finding(
                lambda routes, author, body: routes.match(author, body), writes=lambda body: "submission_id" in body
            )

        def _handle_fixes_landed(self) -> None:
            """POST /fixes/landed {fixes: [{ref[, repository]}]}: has each one landed? A read, for a pane or none, as a match is."""
            self._post_finding(lambda routes, _author, body: routes.landed.read(body), most=FIX_BODY_MAX_BYTES)

        def _store_from_pane(self, door: Callable[[FindingRoutes], Callable[[MemoryAuthor, object], dict]]) -> None:
            def store(routes: FindingRoutes, author: MemoryAuthor | None, body: dict) -> dict:
                if author is None:  # as in _handle_post_memory
                    raise FindingRefused("no_writer", "a submission needs its author")
                return door(routes)(author, body)

            self._post_finding(store, writes=lambda _body: True)

        def _post_finding(
            self,
            answer: Callable[[FindingRoutes, MemoryAuthor | None, dict], dict],
            *,
            writes: Callable[[dict], bool] = lambda _body: False,
            most: int = FINDING_BODY_MAX_BYTES,
        ) -> None:
            """Answer a post from a pane. `writes` says whether this body needs the session that sends it."""
            if not self._origin_allowed():
                return
            routes = self._findings_ready()
            body = self._read_json_object(most) if routes is not None else None
            if routes is None or body is None:
                return

            def said() -> dict:
                _scope, author = self._memory_scope("rack", write=writes(body))
                return answer(routes, author, body)

            self._answer_finding(said)

        def _handle_finding_action(self) -> None:
            """POST /findings/action: the operator's promote, link, ungroup, defer, resolve, dismiss or reopen."""
            if not self._origin_allowed():
                return
            routes = self._findings_ready()
            if routes is None:
                return
            why = answer_refusal(self.headers, secret, self._allows_origin)
            if why is not None:
                refused = FindingRefused("not_operator", why)
                self._send_json(refused.status, refused.reply())
                return
            body = self._read_json_object(FINDING_BODY_MAX_BYTES)
            if body is not None:
                self._answer_finding(lambda: routes.act(body))

        # ── Fix jobs ────────────────────────────────────────────────────────────────────────────────────────────
        # What each answers: fixes/service.py. The switch is Shared memory's and is asked first, so every route answers `off`
        # the same way. A read may look into the repositories, so a page that names no origin gets none.

        def _fixes_ready(self) -> FixService | None:
            """The service, or None once the refusal is sent."""
            if self._memory_ready(code="off") is None or self._unavailable(fix_service, "store of fix jobs"):
                return None
            return fix_service

        def _handle_get_fixes(self) -> None:
            """GET /fixes?subjects= (the newest job of each), ?suggest= (the repository each is about, null when nobody can
            tell), ?checks= (whether the pull requests of each repository get checks, which asks GitHub) or ?[subject=][&state=][&limit=][&before=] (a page of jobs, newest first)."""
            self._read_fixes(FixService.read)

        def _handle_fix_counts(self) -> None:
            """GET /fixes/counts: how many jobs wait, work and are over, and how many may work at once."""
            self._read_fixes(FixService.counts)

        def _read_fixes(self, read: Callable[[FixService, str], tuple[int, dict]]) -> None:
            fixes = self._fixes_ready() if self._expensive_route_guard() else None
            if fixes is not None:
                self._send_json(*read(fixes, urlsplit(self.path).query))

        def _handle_fix_action(self) -> None:
            """POST /fixes/action {action: start|stop|stop_queued|start_now|limit|close_sessions|finish|finish_off, …}: the operator's, and no session's."""
            fixes = self._fixes_ready() if self._origin_allowed() else None
            if fixes is None:
                return
            why = answer_refusal(self.headers, secret, self._allows_origin)
            if why is not None:
                refused = FixRefused("not_operator", why)
                self._send_json(refused.status, refused.reply())
                return
            body = self._read_json_object(FIX_BODY_MAX_BYTES)
            if body is not None:
                self._send_json(*fixes.act(body))

        def _handle_fix_session(self) -> None:
            """POST /fixes/session {verb: brief|ready|cannot, …}: what a job's agent asks or says. Which job is its pane's to
            tell (X-VC-Pane)."""
            fixes = self._fixes_ready() if self._origin_allowed() else None
            body = self._read_json_object(FIX_BODY_MAX_BYTES) if fixes is not None else None
            if fixes is not None and body is not None:
                caller = self._pane_caller()
                self._send_json(*fixes.said(body, caller[1] if caller is not None else None))

        # ── Reviews ─────────────────────────────────────────────────────────────────────────────────────────────
        # What each answers, and the order of a start: review_service.py. Here are the guards that read the request. A read
        # may run git or a sandbox and may hold a report, so a page that names no origin gets none; an action carries the
        # decision secret, asked before its body is read. Nothing here tells the snapshot, an event or a log line.

        def _answer_review(self, answer: Callable[[], dict]) -> None:
            try:
                self._send_json(200, answer())
            except ReviewRefused as refused:
                self._send_json(refused.status, refused.reply())
            except sqlite3.Error:
                # No `code`: the wire's word for "nobody knows whether it landed", so the page rereads.
                self._send_json(500, {"ok": False, "error": "the review store cannot be used right now"})

        def _handle_get_reviews(self) -> None:
            """GET /reviews?[lineage=][&limit=][&before=] (a page, newest first) or ?id= (one, with its report) ·
            /reviews/status?id= · /reviews/offer?lineage= · /reviews/capability · /reviews/auto. An id that is not there is
            null."""
            if not self._expensive_route_guard() or self._unavailable(review_service, "review store") or review_service is None:
                return
            asked = urlsplit(self.path)
            self._answer_review(partial(review_service.read, asked.path, asked.query))

        def _handle_review_action(self) -> None:
            """POST /reviews/action {action: start|cancel|rerun|retry_save|auto_limit, …}: the operator's, and no session's."""
            if not self._origin_allowed() or self._unavailable(review_service, "review store") or review_service is None:
                return
            why = answer_refusal(self.headers, secret, self._allows_origin)
            if why is not None:
                refused = ReviewRefused("not_operator", why)
                self._send_json(refused.status, refused.reply())
                return
            body = self._read_json_object(REVIEW_BODY_MAX_BYTES)
            if body is not None:
                self._answer_review(partial(review_service.act, body))

        # ── Lessons ─────────────────────────────────────────────────────────────────────────────────────────────
        # What each answers, and the order of an attempt: lessons/service.py. The guards are a review's (§ Reviews), and the
        # switch is asked before the secret, so every route answers `off` the same way.

        def _lessons_ready(self) -> LessonService | None:
            """The service, or None once the refusal is sent: this bridge has no rack database."""
            return None if self._unavailable(lesson_service, "lesson store") else lesson_service

        def _answer_lesson(self, answer: Callable[[], dict]) -> None:
            self._send_json(*lesson_answer(answer))

        def _handle_get_lessons(self) -> None:
            """GET /lessons?[state=][&limit=][&before=] (a page, newest first), ?runs=waiting|all[&limit=][&before_run=] (finished
            runs), ?id=[&before=] (one, with its history), ?problem= (how the reading of a problem stands) or ?preview=[&scope=] (the
            past steps a scope fits) ·
            /lessons/counts · /lessons/comparison[?repo=]. An id that is not there is null.

            The comparison is a GET THAT STORES, once each: the number of steps it needs, then its one result (lessons/compare.py
            § WHO STORES). So the guard here is what keeps another site from fixing either, and no CLI verb asks for it."""
            lessons = self._lessons_ready() if self._expensive_route_guard() else None
            if lessons is not None:
                asked = urlsplit(self.path)
                self._answer_lesson(partial(lessons.read, asked.path, asked.query))

        def _handle_lesson_action(self) -> None:
            """POST /lessons/action {action: reflect|reflect_problem|keep|drop|renew|retire|applied, …}: the operator's, and no session's."""
            lessons = self._lessons_ready() if self._origin_allowed() else None
            if lessons is None:
                return
            refused = lessons.off()
            why = answer_refusal(self.headers, secret, self._allows_origin)
            if refused is None and why is not None:
                refused = LessonRefused("not_operator", why)
            if refused is not None:
                self._send_json(refused.status, refused.reply())
                return
            body = self._read_json_object(LESSON_BODY_MAX_BYTES)
            if body is not None:
                self._answer_lesson(partial(lessons.act, body))

        def _handle_lesson_session(self) -> None:
            """POST /lessons/session {verb: runs|reflect|brief|answer|leave|retire, …}: the session that REFLECT started, or one that
            reads a run or retires a lesson itself. Who it is, is its pane's to tell (X-VC-Pane). Every answer: lessons/session.py."""
            lessons = self._lessons_ready() if self._origin_allowed() else None
            body = self._read_json_object(LESSON_ANSWER_MAX_BYTES + 1024) if lessons is not None else None
            if lessons is None or body is None:
                return
            caller = self._pane_caller()
            pane = list_tmux_sessions().get(caller[1]) if caller is not None else None
            lineage = (pane or {}).get("lineage") or {}
            self._answer_lesson(
                partial(lessons.said, [lineage["id"]] if lineage else [], body, caller[1] if caller is not None else "")
            )

        # ── Playbooks ───────────────────────────────────────────────────────────────────────────────────────────
        # What each answers: playbooks/routes.py. The guards are a lesson's (§ Lessons), in the same order.

        def _handle_get_playbooks(self) -> None:
            """GET /playbooks?[show=archived] (the list, every open run and the saved launch directories), ?id=[&before=] (one
            playbook and its versions), ?id=&rev= (one version), ?draft= (one draft), ?run= (one run) or ?runs=[&limit=][&before=] (its past runs)."""
            self._answer_playbooks(PlaybookRoutes.read)

        def _handle_get_playbook_skills(self) -> None:
            """GET /playbooks/skills?directory=: a saved launch directory's own skills, then the Claude accounts'."""
            self._answer_playbooks(PlaybookRoutes.skills)

        def _answer_playbooks(self, read: Callable[[PlaybookRoutes, str], tuple[int, dict]]) -> None:
            if (
                not self._expensive_route_guard()
                or self._unavailable(playbook_routes, "playbook store")
                or playbook_routes is None
            ):
                return
            self._send_json(*read(playbook_routes, urlsplit(self.path).query))

        def _handle_playbook_action(self) -> None:
            """POST /playbooks/action {action: save|archive|accept|describe|run|stop|done|skip|retry|close_sessions, …}: the operator's, and no session's."""
            if not self._origin_allowed() or self._unavailable(playbook_routes, "playbook store") or playbook_routes is None:
                return
            refused = playbook_routes.refusal(answer_refusal(self.headers, secret, self._allows_origin))
            if refused is not None:
                self._send_json(refused.status, refused.reply())
                return
            body = self._read_json_object(PLAYBOOK_POST_MAX_BYTES)
            if body is not None:
                self._send_json(*playbook_routes.act(body))

        # ── The project map ─────────────────────────────────────────────────────────────────────────────────────
        # What each op answers, and every refusal but these guards: project_map/routes.py.

        def _handle_get_map(self) -> None:
            """GET /map: the projects whose map is on."""
            if self._expensive_route_guard() and not self._unavailable(map_routes, "project map") and map_routes is not None:
                self._send_json(*map_routes.get(urlsplit(self.path).query, self._map_caller))

        def _handle_post_map(self) -> None:
            """POST /map {op, …}: every op of the map (schemas/src/project-map.ts § The requests)."""
            if not self._origin_allowed() or self._unavailable(map_routes, "project map") or map_routes is None:
                return
            self._send_json(*map_routes.post(self._map_body(), self._map_caller))

        def _handle_turn_result(self) -> None:
            """POST /turn/result: the card of the turn that the caller's pane is in (schemas/src/map-cards.ts). What is proved of the
            caller, and every refusal but these guards: project_map/card_routes.py."""
            if not self._origin_allowed() or self._unavailable(card_routes, "project map") or card_routes is None:
                return

            def turn_of(press: str) -> RunningTurn:
                caller = self._pane_caller()
                if caller is None:  # its session went since it was asked for
                    raise NoTurn("no_turn")
                pane, session = caller
                return turn_witness.witnessed(session, pane, press)

            self._send_json(*card_routes.post(self._map_body(), self._map_caller, turn_of))

        def _map_body(self) -> bytes:
            length = self._content_length()
            # A body that is too long is not read: one byte past the most there may be says as much to the parser.
            fits = length is not None and 0 <= length <= MAP_BODY_MAX_BYTES
            return self.rfile.read(length) if fits and length is not None else b" " * (MAP_BODY_MAX_BYTES + 1)

        def _map_caller(self) -> MapCaller:
            """Who asks (project_map/access.py), off the headers alone."""
            pane, resolved = (self.headers.get(PANE_HEADER) or "").strip(), self._pane_caller()
            session = resolved[1] if resolved is not None else None
            rows = snapshot_payload().get("sessions") or [] if session is not None else []
            row = next((row for row in rows if row.get("session") == session), None) or {}
            # Off the pane itself: the row leaves out that a session works for a lesson.
            live = (list_tmux_sessions().get(session) or {}) if session is not None else {}
            stamp = live.get("lineage") or {}
            lineage, directory = stamp.get("id"), row.get("cwd")
            if live.get("created_at") is None and directory != live.get("cwd"):
                directory = None  # a hook said it, and nobody can tell whether of this session (`drop_older_cwds`)
            return MapCaller(
                not_operator=answer_refusal(self.headers, secret, self._allows_origin),
                page=browser_origin(self.headers, self._allows_origin) is not None,
                pane=bool(pane),
                session=session,
                lineage=lineage if isinstance(lineage, str) else None,
                directory=directory if isinstance(directory, str) else None,
                for_lesson=stamp.get(LESSON_STAMP) is True,
            )

        def _handle_turn_quiet(self) -> None:
            """POST /turn/quiet {}: the caller's pane declares its running turn quiet (quiet_turns.py owns which
            turns may be, and what it changes). The session is the pane's (X-VC-Pane), never a name the body
            sent, and the body holds nothing. 200 {ok, session, quiet: "declared"} · 400 a body with a field ·
            403 no pane, or one that names no live session · 409 {error, code} a turn that may not be quiet ·
            503 the switch is off."""
            if not self._origin_allowed():
                return
            if not switches.on(QUIET_TURNS):
                self._send_json(
                    503,
                    {
                        "ok": False,
                        "error": "quiet turns are off: the operator switches on Quiet turns on the rack's Settings page",
                        "feature": QUIET_TURNS,
                    },
                )
                return
            body = self._read_json_object(1024)
            if body is None:
                return
            if body:
                self._send_json(400, {"ok": False, "error": "a quiet turn takes no field: who asks is the pane"})
                return
            resolved = self._pane_caller()
            if resolved is None:
                self._send_json(403, {"ok": False, "error": "a quiet turn is declared from a rack session's pane (X-VC-Pane)"})
                return
            session = resolved[1]
            refusal = store.declare_quiet(session)
            if refusal is not None:
                self._send_json(409, {"ok": False, "error": quiet_turns.REFUSALS[refusal], "code": refusal})
                return
            click.echo(f"  quiet: {session}: declared")
            self._send_json(200, {"ok": True, "session": session, "quiet": quiet_turns.DECLARED})

        # ── Messages between sessions ───────────────────────────────────────────────────────────────────────────
        # What each answers: session_tell.py. Here are the guards that read the request: who sends is the pane and nothing else,
        # so a page sends nothing, and the log is the page's, so a pane does not read it.

        def _answer_tells(self, answer: Callable[[SessionTells], dict]) -> None:
            if self._unavailable(session_tells, "session messages") or session_tells is None:
                return
            try:
                self._send_json(200, answer(session_tells))
            except TellRefused as refused:
                self._send_json(refused.status, refused.reply())
            except sqlite3.Error:
                failed = TellRefused("failed", "the rack's database did not answer, so whether it was sent is not known")
                self._send_json(failed.status, failed.reply())

        def _handle_get_tells(self) -> None:
            """GET /tells: the newest messages, for the operator's page."""
            if not self._expensive_route_guard():
                return
            if (self.headers.get(PANE_HEADER) or "").strip():
                refused = TellRefused(
                    "not_operator", "the messages of the rack are the operator's to read: `tldrack tell --receipt`"
                )
                self._send_json(refused.status, refused.reply())
                return
            self._answer_tells(lambda tells: tells.log())

        def _handle_post_tells(self) -> None:
            """POST /tells {op: send, to, text, press} · {op: list} · {op: receipt, id}: a session's, by its pane (X-VC-Pane)."""
            if not self._origin_allowed():
                return
            body = self._read_json_object(TELL_BODY_MAX_BYTES)
            if body is None:
                return
            resolved = self._pane_caller() if not self.headers.get("Origin") else None
            self._answer_tells(lambda tells: tells.post(resolved[1] if resolved is not None else None, body))

        def _handle_playbook_step(self) -> None:
            """POST /playbook/step {verb}: what a step's agent asks or says. Which step is its pane's to tell
            (X-VC-Pane). Every answer: playbooks/step_routes.py."""
            if not self._origin_allowed() or self._unavailable(playbook_engine, "playbook store") or playbook_engine is None:
                return
            body = self._read_json_object(PLAYBOOK_POST_MAX_BYTES)
            if body is not None:
                caller = self._pane_caller()
                deliver = getattr(capability("agent-canvas"), "deliver_artifact", None)
                headers = {key.lower(): value for key, value in self.headers.items()}
                register = partial(deliver, headers=headers) if deliver else None
                self._send_json(*answer_step_verb(playbook_engine, body, caller[1] if caller is not None else None, register))

        def _handle_playbook_draft(self) -> None:
            """POST /playbook/draft {[id,] if_rev, body}: a playbook, or a change to one, that a session proposes. Who wrote it
            is its pane's to tell. Every answer: playbooks/step_routes.py."""
            if not self._origin_allowed() or self._unavailable(playbook_routes, "playbook store") or playbook_routes is None:
                return
            body = self._read_json_object(PLAYBOOK_POST_MAX_BYTES)
            if body is None:
                return

            def author() -> DraftAuthor | None:
                try:
                    _scope, by = self._memory_scope("rack", write=True)
                except MemoryRefused:  # no pane, or one that names no live session with a lineage
                    return None
                return DraftAuthor(lineage=by.lineage, name=by.name) if by is not None else None

            by = author()
            status, reply = answer_playbook_draft(playbook_routes.engine, body, lambda: by, playbook_routes.saved_directories)
            if status == 200 and by is not None and (done := playbook_writers.written(list_tmux_sessions(), by["lineage"])):
                restamp_lineage(*done)
            self._send_json(status, reply)

        def _handle_inbox_verb(self) -> None:
            """POST /inbox/answer|defer|dismiss|reveal|tasks — the operator's, from a browser page holding the secret."""
            if not self._origin_allowed() or self._unavailable(decision_inbox, "decision inbox") or decision_inbox is None:
                return
            why = answer_refusal(self.headers, secret, self._allows_origin)
            if why is not None:
                self._send_json(403, {"ok": False, "error": why})
                return
            payload = self._read_json_object(16 * 1024)
            if payload is None:
                return
            verb = urlsplit(self.path).path.rsplit("/", 1)[-1]
            via = browser_origin(self.headers, self._allows_origin)
            inbox = decision_inbox
            if verb == "tasks" and operator_tasks is not None:
                # One id, or a session's ids for its whole-list tick: owned by tldrack/for_you.py — see the note there.
                ids = typed(payload.get("ids"), list, None) if "ids" in payload else [typed(payload.get("id"), int, 0)]
                if not ids or len(ids) > 1000 or any(type(item) is not int or not 0 < item < 2**53 for item in ids):
                    self._send_json(400, {"ok": False, "error": "invalid task id"})
                    return
                done = typed(payload.get("done"), bool, None)
                if done is None:
                    self._send_json(400, {"ok": False, "error": "done must be a boolean"})
                    return
                changed = operator_tasks.set_done(ids, done)
                if changed:
                    notify_snapshot()
                self._send_json(200, {"ok": True, "changed": changed})
                return
            try:
                if verb == "reveal":
                    decision_files.reveal(
                        inbox, lead_service, typed(payload.get("key"), str, ""), typed(payload.get("path"), str, "")
                    )
                    self._send_json(200, {"ok": True})
                    return
                if verb == "answer":
                    result = inbox.answer(payload.get("key"), payload.get("kind"), payload.get("answer"), via=via)
                elif verb == "defer":
                    result = inbox.defer(payload.get("key"), payload.get("until"), via=via)
                else:
                    result = inbox.dismiss(payload.get("key"), payload.get("reason"), via=via)
            except InboxError as err:
                self._send_json(err.status, {"ok": False, "error": str(err)})
                return
            notify_snapshot()
            self._send_json(200, {"ok": True, "reopened": result.get("reopened") or [], **result})

        def _handle_permission_ledger(self) -> None:
            """GET /permission/ledger?since=<epoch>&limit=N — request rows joined
            with outcomes, newest first. Summaries are redacted at write time."""
            if permissions is None:
                self._send_json(503, {"error": "this bridge keeps no permission ledger"})
                return
            raw_limit = (self._query().get("limit") or ["200"])[0]
            limit = int(raw_limit) if raw_limit.isdigit() and 0 < int(raw_limit) <= 2000 else 200
            self._send_json(200, {"rows": permissions.rows(self._permission_since(), limit)})

        def _handle_permission_stats(self) -> None:
            """GET /permission/stats?since=<epoch> — counts by pattern, the human
            approval rate and the median wait: what calibrates a future policy."""
            if permissions is None:
                self._send_json(503, {"error": "this bridge keeps no permission ledger"})
                return
            self._send_json(200, permissions.stats(self._permission_since()))

        def _handle_install_hooks(self) -> None:
            """POST /profiles/install-hooks `{"profile": <id>}` — the OPS row's
            INSTALL: the same merge as `tldrack profiles --install-hooks`
            (backed up, atomic, re-read). Origin-guarded: it writes an account's
            settings file. Only a configured profile id is accepted — never a path."""
            if not self._origin_allowed():
                return
            if profiles is None:
                self._send_json(503, {"ok": False, "error": "this bridge has no launch profiles"})
                return
            payload = self._read_json_object()
            if payload is None:
                return
            profile_id = payload.get("profile")
            profile = profiles.get(profile_id) if isinstance(profile_id, str) else None
            if profile is None or profile.kind not in HOOK_EVENTS_BY_KIND or profile.config_dir is None:
                self._send_json(400, {"ok": False, "error": "unknown profile, or one with no hooks file"})
                return
            port = bridge_info.get("status_port")
            if not port:  # a test-built handler: the relay would name no port
                self._send_json(503, {"ok": False, "error": "this bridge does not know its status port"})
                return
            try:
                path, changed, backup, notes = install_profile_hooks(profile, port)
            except (ValueError, OSError) as error:
                self._send_json(500, {"ok": False, "error": f"could not install hooks for {profile.id}: {error}"})
                return
            click.echo(f"  hooks: {profile.id}: {'installed' if changed else 'already current'} → {path}")
            message = f"{profile.label}: hooks {'installed' if changed else 'already current'}"
            if changed and profile.kind == "codex":
                message += " — trust them once in Codex (/hooks)"
            elif changed and profile.kind == antigravity_hooks.KIND:
                message += " — new agy sessions pick them up (check with /hooks)"
            elif changed:
                message += " — new sessions pick them up"
            self._send_json(
                200,
                {"ok": True, "changed": changed, "message": message, "backup": str(backup) if backup else None, "notes": notes},
            )
            notify_snapshot()

        def _handle_hook(self) -> None:
            """POST /hook?session=<name>&event=<HookEvent> — body is the hook's raw
            stdin JSON. State comes from hook_state(event, payload); the activity
            (which architecture zone the agent is in) is classified from tool_name /
            tool_input. A malformed or oversized body degrades to a state-only
            update — the glow must never be lost to a classification problem.
            """
            query = parse_qs(urlparse(self.path).query)
            event = (query.get("event") or [""])[0]
            pane = self.headers.get(PANE_HEADER)
            # Read the body before ANY answer: a 400 sent over an unread body closes onto data the kernel still
            # holds, which resets the connection, so a client mid-send sees a reset instead of the 400.
            length = self._content_length()
            if length is None or length < 0:
                # No count of bytes to read, so nothing can be read first: the one answer sent over an unread body.
                self._send_json(400, {"error": "Content-Length must be a count of bytes"})
                return
            body = self.rfile.read(length) if 0 < length <= MAX_HOOK_BODY_BYTES else b""
            # A session-naming relay sends this answer to /dev/null: missions.py
            # needs to know, or it marks a briefing nobody received as heard.
            answerable = "session" not in query
            pane_resolved = False
            if answerable and pane is not None:
                # Both Claude HTTP and Codex reply commands name a pane.
                session = pane_sessions.session_of(pane.strip())
                if session is None:  # outside tmux, or a pane this server does not hold
                    self._send_json(200, self._keyed_lead_guard(event, body) or {"ok": True, "ignored": "no tmux session"})
                    return
                pane_resolved = True
            else:
                session = (query.get("session") or [default_session])[0]
            if not SESSION_NAME_RE.fullmatch(session):
                self._send_json(400, {"error": "invalid session name"})
                return
            # A CLI whose payloads need translating names itself (hook_command's `agent`).
            agent = (query.get("agent") or [None])[0]
            antigravity = agent == antigravity_hooks.AGENT_PARAM
            if agent is not None and not antigravity:
                self._send_json(400, {"error": f"agent must be {antigravity_hooks.AGENT_PARAM}"})
                return
            if antigravity and event not in antigravity_hooks.HOOK_STATES:
                self._send_json(400, {"error": "event must be one of: " + ", ".join(antigravity_hooks.HOOK_STATES)})
                return
            if event == instruction_context.EVENT:
                data = json_object(body) if body else None
                if pane_resolved and data and switches.on(SESSION_INSPECTOR) and not is_subagent_hook(data):
                    loads.note(data)
                self._send_json(200, {"ok": True})
                return
            if not antigravity and event not in HOOK_STATES and event not in CODEX_HOOK_STATES:
                known = list(dict.fromkeys([*HOOK_STATES, *CODEX_HOOK_STATES]))
                self._send_json(400, {"error": f"event must be one of: {', '.join(known)}"})
                return
            # A body that is no JSON object is a state-only update (`json_object` owns what that covers).
            payload: dict = (json_object(body) if body else None) or {}
            if review_service is not None and review_service.is_reviewer(payload.get("session_id")):
                # The bridge's own reviewer, whatever pane or name it claims: no session's state, and no answer.
                self._send_json(200, {"ok": True, "ignored": "a review's own client"})
                return
            if antigravity:
                # camelCase → the fields below; the event names stay agy's own.
                payload = antigravity_hooks.normalize_payload(payload)
                state = antigravity_hooks.hook_state(event, payload)
                activity = antigravity_hooks.activity_update(event, payload)
            else:
                state = hook_state(event, payload)
                activity = activity_update_for_event(event, payload)
            # `transcript_path` rides in every hook's raw stdin JSON — read the
            # running model + cumulative token usage from it (best-effort; a
            # missing/unreadable transcript keeps the last-known values).
            transcript_path = payload.get("transcript_path")
            if (
                event == "SessionStart"
                and profiles is not None
                and profiles.profile_for_path(transcript_path, kind="codex", first_on_tie=True)
            ):
                state = state_after_compaction(store.get(session).get("state"), event, payload, state)
            if event == "PermissionRequest" and profiles is not None and not is_subagent_hook(payload):
                codex_profile = profiles.profile_for_path(transcript_path, kind="codex", first_on_tie=True)
                if codex_profile and codex_uses_auto_review(payload, profiles.describe(codex_profile)["config_dir"]):
                    # PermissionRequest precedes the reviewer, not necessarily a
                    # human prompt. This changes only display state, no decision.
                    state = "busy"
            model, usage = transcripts.update(session, transcript_path)
            # After the transcript, which has the entry that opened the turn (turn_witness.py).
            turn_witness.note(
                session, pane.strip() if pane_resolved and pane else None, event, payload, subagent=is_subagent_hook(payload)
            )
            # A turn that ends with work still running is `background`, not
            # `free` — decided HERE, before any client sees a free frame.
            # state_arbiter.py's refine_turn_end owns why.
            reported = state
            state = refine_turn_end(state, event, lambda: background_now(session))
            # A plain session whose answer to this hook reaches it, while the operator has the switch on (pr_ask.py).
            conversation = typed(payload.get("session_id"), str, "")
            may_ask_pr = (
                event in ("Stop", "UserPromptSubmit")
                and answerable
                and pane_resolved
                and not antigravity
                and bool(conversation)
                and not is_subagent_hook(payload)
                and switches.on(AUTO_PR)
                and (lead_service is None or lead_service.role_of(session) is None)
            )
            # Asked to open its pull request, the agent goes on: this Stop ended no turn, so the row stays busy.
            pr_answer = None
            if event == "Stop" and may_ask_pr and pr_ask.turn_ended(payload, state):
                reason = pr_asks.at_stop(session, conversation, works_in(session, payload.get("cwd")))
                if reason is not None:
                    pr_answer = {"decision": "block", "reason": reason}
                    state = reported = "busy"
                    click.echo(f"  pr: asked {session} to open its pull request")
            # A Codex hook names its model in the payload and keeps its
            # transcript under CODEX_HOME — outside the allowlist, correctly,
            # since the tracker parses Claude's JSONL. Only for a path the
            # allowlist refused: a Claude session with no reply yet is the
            # statusline tier's job (statusline_models.py), not this one.
            if model is None and normalize_transcript_path(transcript_path) is None:
                payload_model = payload.get("model")
                if isinstance(payload_model, str) and MODEL_TOKEN_RE.fullmatch(payload_model):
                    model = payload_model
            if missions is not None and event == "PreToolUse":
                missions.note_tool(session, payload)
            # Where the agent works when it is not where it stands (work_trees.py). Main thread only: a
            # worktree-isolated subagent reports its own checkout. The hook's closing snapshot carries it.
            if work_trees is not None and event == "PreToolUse" and not is_subagent_hook(payload):
                found = work_tree_evidence(payload.get("tool_name"), payload.get("tool_input"), payload.get("cwd"))
                work_trees.observe(session, found, turn=store.turn_began(session))
            if event == "PreToolUse" and not is_subagent_hook(payload):
                pr_asks.note_tool(session, payload)
            if auto_reviews is not None and event == "PreToolUse":  # a subagent's pull request is its session's
                auto_reviews.note_tool(session, payload)
            # A rebind's evidence: which conversation THIS pane's relay named (lead/keys.py § WHEN IT CHANGES).
            # The pane-resolved path only: a `?session=` hook is anyone's word.
            if lead_service is not None and pane_resolved and pane is not None:
                lead_service.note_heard(session, pane.strip(), payload.get("session_id"))
            # A lead's edit is refused, a worker's AskUserQuestion goes to its lead (lead/service.py).
            # A subagent's call too: a lead delegating an edit to a subagent is still the lead editing.
            lead_answer = (
                lead_service.hook_tool(session, payload)
                if lead_service is not None and answerable and event == "PreToolUse"
                else None
            )
            # What a playbook step's agent asks, and that it was answered (playbooks/questions.py). A question that went to
            # a lead opens no dialog.
            if playbook_engine is not None and not is_subagent_hook(payload):
                playbook_engine.questions.heard(session, event, state, payload if lead_answer is None else {})
            # The operator's answers to an agent's questions (decisions.py). Main thread only: a
            # subagent cannot ask the operator anything.
            if decisions is not None and payload.get("tool_name") == ANSWER_HOOK[1] and not is_subagent_hook(payload):
                self._note_decision(session, event, payload)
            # Any hook at all is progress, a subagent's included (stuck.py rule 2).
            stuck.note_hook(session)
            if state == "busy" and is_subagent_hook(payload):
                self._record_subagent_work(session, event, payload, activity, model, usage, answer=lead_answer)
                return
            if scheduled is not None and event == "Stop" and not is_subagent_hook(payload):
                scheduled.note_stop(session, payload)
            # Who wrote this prompt, said once for every reader below (scheduled_prompts.py).
            origin = None
            if event == "UserPromptSubmit":
                prompt = payload.get("prompt")
                origin = scheduled.origin(session, prompt) if scheduled is not None else prompt_origin(prompt)
                note_prompt(session, payload.get("prompt"))
                prompt_images.clear_drafts(session)  # sent with this prompt, or taken out of it (session_images.py)
                # The agent's own word that a typed line was sent settles it (pane_typist.py § SUBMITTED).
                if lead_service is not None:
                    try:
                        lead_service.typist.note_prompt(session, payload.get("prompt"))
                    except Exception as err:  # noqa: BLE001 — a typist bug must not cost the hook its state
                        click.echo(f"typist: {session} hook confirm failed ({type(err).__name__})", err=True)
                # The operator's prompt answers a suggested `select`, and overrides any other (next_step.py). A line
                # the rack or another agent typed decides nothing about it.
                if next_steps is not None and origin == "human":
                    next_steps.note_prompt(session)
                stuck.note_turn(session)
                # A human prompt closes the open-work loop; a self-woken turn keeps it (attention.py § 2).
                if loops is not None:
                    loops.note_prompt(session, origin)
                # And resumes a paused session (pauses.py § HOW A PAUSE ENDS). The hook's own snapshot repaints it.
                if pauses is not None and origin == "human":
                    pauses.resume_on_prompt(session)
            elif event == "SessionStart" and fresh_for_event(event, payload) is True:
                if loops is not None:
                    loops.forget(session)  # a new conversation (startup, /clear) has no loop yet
                if work_trees is not None:
                    work_trees.forget(session)  # nor anywhere it worked (work_trees.py)
            elif user_ended(event, payload) and work_trees is not None:
                work_trees.forget(session)
            # Claude's cwd follows EnterWorktree / `/cd`. Codex local-tool hooks
            # instead report the execution directory, while its turn hooks report
            # the launch directory. Letting Stop overwrite the last tool's cwd made
            # a Codex session's worktree island disappear when it finished answering.
            # Keep that location across turns; a tool or SessionStart can move it,
            # and SessionEnd hands it back to tmux (snapshot.apply_hook_cwds).
            cwd: object = KEEP
            if event == "SessionEnd":
                cwd = None
            elif isinstance(payload.get("cwd"), str) and payload["cwd"]:
                codex_turn = (
                    event in ("Stop", "UserPromptSubmit", "Interrupt")
                    and profiles is not None
                    and profiles.profile_for_path(transcript_path, kind="codex") is not None
                )
                if not (codex_turn and store.get(session).get("cwd")):
                    cwd = payload["cwd"]
            # The mission and a LEAD's role ride back as this hook's answer (missions.py § DELIVERED BY THE HOOK).
            hook_contexts: list[str | None] = []
            if operator_tasks is not None and event in ("SessionStart", "SessionEnd"):
                operator_tasks.forget_hint(session)
            if event in ("SessionStart", "SessionEnd"):  # a compaction starts one too, and drops what was said
                finding_cues.forget(session)
                tell_cues.forget(session)
                pr_asks.forget(session)
            if event == "SessionStart" and session_tells is not None:
                session_tells.look()  # here, so that no prompt waits for it
            if event == "UserPromptSubmit":
                if missions is not None:
                    hook_contexts.append(missions.context_for_prompt(session, answerable=answerable))
                if lead_service is not None and answerable:  # the role survives /compact (lead/brief.py)
                    hook_contexts.append(lead_service.hook_prompt(session))
                if (
                    pane_resolved
                    and conversation
                    and not antigravity
                    and not is_subagent_hook(payload)
                    and (operator_tasks is not None or card_prompts is not None)
                    and (lead_service is None or lead_service.role_of(session) is None)
                ):
                    if operator_tasks is not None:
                        hook_contexts.append(operator_tasks.hint(session, conversation))
                    # A first worker message can precede the watcher's first sighting of the role.
                    if card_prompts is not None and origin not in ("peer", "task") and switches.on(PROJECT_MAP):
                        directory = store.get(session).get("cwd") if cwd is KEEP else cwd
                        hook_contexts.append(
                            card_prompts.ordinary(conversation, payload, directory, transcripts.turn_opening(session))
                        )
                # Where a bug outside the task goes (memory_cli.py `FINDING_CUE`): every role and both clients, while
                # Shared memory is on and this answer reaches the agent. The switch is asked before the cue counts as
                # said, so switching it on mid-conversation still tells it.
                finding_context = (
                    FINDING_CUE
                    if finding_routes is not None
                    and switches.on(SHARED_MEMORY)
                    and pane_resolved
                    and conversation
                    and not antigravity
                    and not is_subagent_hook(payload)
                    and finding_cues.due(session, conversation)
                    else None
                )
                hook_contexts.append(finding_context)
                # That a session can message another: session_tell.py § WHO HEARS OF THE COMMAND. The same conditions.
                tell_context = (
                    TELL_CUE
                    if session_tells is not None
                    and switches.on(SESSION_TELL)
                    and pane_resolved
                    and conversation
                    and not antigravity
                    and not is_subagent_hook(payload)
                    and session_tells.may_send(session)
                    and tell_cues.due(session, conversation)
                    else None
                )
                hook_contexts.append(tell_context)
                # Codex's Stop cannot be answered, so it hears the rule here (pr_ask.py § THE MOMENT IS THE STOP).
                if may_ask_pr and profiles is not None and profiles.profile_for_path(transcript_path, kind="codex") is not None:
                    hook_contexts.append(pr_asks.at_prompt(session, conversation, works_in(session, payload.get("cwd"))))
                # The quiet-turn command, named only on a prompt the operator did not type and only while its
                # switch is on (quiet_turns.py § WHO IS TOLD).
                if answerable and switches.on(QUIET_TURNS) and origin != "human":
                    hook_contexts.append(quiet_turns.HINT)
                # The script runner, named only to a session the access says yes to, on the one relay whose
                # answer reaches the agent (rack_script/access.py § What a lead hears).
                if answerable and pane_resolved and not antigravity and runs.access.session_on(session):
                    hook_contexts.append(RUNNER_PROMPT)
            elif event == "PreToolUse" and missions is not None:
                hook_contexts.append(missions.context_for_tool(session, answerable=answerable))
            hook_output = prompt_hook_output("\n\n".join(filter(None, hook_contexts)) or None, event)
            # A conversation that started or ended in the pane is no longer the
            # one the limit cut off (TranscriptTracker.clear_stop_failure).
            if event in ("SessionStart", "SessionEnd"):
                transcripts.clear_stop_failure(session)
            # Which launch profile owns that transcript — the hint
            # merge_snapshot prefers over the spawn stamp. KEEP when unknown,
            # cleared with the cwd on SessionEnd.
            profile_hint: object = KEEP
            if event == "SessionEnd":
                profile_hint = None
            elif profiles is not None:
                profile_hint = profiles.profile_for_path(transcript_path) or KEEP
            # A new turn (or a new/ended session) voids Laya's last verdict.
            clears_open_work = state == "busy" or event in ("SessionStart", "SessionEnd")
            previous = store.set(
                session,
                state,
                None,
                activity=activity,
                model=model,
                usage=usage,
                cwd=cwd,
                profile=profile_hint,
                fold_tasks=lambda tasks: fold_task_event(event, payload, tasks),
                open_work=None if clears_open_work else KEEP,
                fresh=fresh_for_event(event, payload),
                event=event,
                reported=reported,
                origin=origin,
                fold_ask=None
                if is_subagent_hook(payload)
                else lambda ask: fold_ask_event(session, event, payload, state, ask, origin),
            )
            if permissions is not None:
                self._note_permission(session, event, payload, profile_hint, transcript_path)
            # Each reaction AFTER the store's clear: OpenWorkReactions.landed owns why.
            if clears_open_work:
                verdict_left_row(session, "expired")
            if event == "Stop" and state in ("free", "background"):
                signals.put("turn_end", session)  # every turn end a "done" ping would have fired on
                token = store.begin_open_work(session)
                verdict_left_row(session, "expired")
                read = None
                if operator_tasks is not None and not is_subagent_hook(payload) and not antigravity:
                    read = task_reader(session, transcript_path, conversation, payload)
                queued = judge_turn_end(session, token, transcript_path, payload.get("session_id"), read)
                if not queued and read is not None:
                    read()
            # A main-thread turn the API answered: its account is in good standing again
            # (account_standing.py § WHAT CLEARS IT). A subagent's Stop is not the session's turn.
            if event == "Stop" and not is_subagent_hook(payload) and isinstance(profile_hint, str):
                account_standing.mark_ok(profile_hint)
            # Remember it across restarts. No-ops on a None model and on an
            # unchanged reading, so a busy agent's PreToolUse storm doesn't
            # rewrite the file on every tool call.
            model_store.set(session, model, usage)
            if records is not None:
                # Which conversation this session runs, for a restore after a
                # reboot. Cleared only when the USER ended it (`/exit`, logout)
                # — a SessionEnd from the reboot's own SIGHUP must not erase the
                # very thing a restore needs.
                if user_ended(event, payload):
                    records.clear_agent_session(session)
                elif event != "SessionEnd":
                    records.note_agent_session(session, payload.get("session_id"))
                    # The mode Claude is in NOW, so a restore never replays `auto` over a
                    # operator's switch out of it (`restore.restore_mode`).
                    records.note_live_mode(session, payload.get("permission_mode"))
            record_transition(session, event, previous, state, activity)
            zone = activity.get("zone") if isinstance(activity, dict) else None
            previous_zone = (previous.get("activity") or {}).get("zone")
            if previous.get("state") != state or (activity is not KEEP_ACTIVITY and zone != previous_zone):
                where = f"  [{zone}]" if zone else ""
                click.echo(f"  status: {session}: {previous.get('state') or '(new)'} → {state}{where}")
            # Documented hook-output fields ONLY when answering: Claude validates the
            # body against its schema, and a failure drops the whole answer.
            self._answer_hook(lead_answer or pr_answer or hook_output or {"ok": True})

        def _answer_hook(self, answer: dict) -> None:
            """The agent waits for this answer and for nothing after it, so the repaint comes second: building a
            snapshot takes seconds on a loaded machine. An agent that hung up still gets its row repainted."""
            try:
                self._send_json(200, answer)
            finally:
                notify_snapshot()

        def _keyed_lead_guard(self, event: str, body: bytes) -> dict | None:
            """A relay hook with no pane, from a lead outside tmux: its guards, found by the conversation its live
            key was issued to (lead/keys.py § GUARDS FOLLOW THE KEY). Nothing is recorded, nothing granted."""
            payload = json_object(body) if body else None
            if lead_service is None or not payload:
                return None
            if event == "PreToolUse":
                return lead_service.hook_tool_keyed(payload)
            if event == "UserPromptSubmit":
                return prompt_hook_output(lead_service.hook_prompt_keyed(payload), event) or None
            return None

        def _record_subagent_work(
            self,
            session: str,
            event: str,
            payload: dict,
            activity: object,
            model: object,
            usage: object,
            answer: dict | None = None,
        ) -> None:
            """The `/hook` tail for a subagent's busy hook. `is_subagent_hook`
            owns why it is not the main thread's report; `note_subagent_work`
            owns what it may and may not move."""
            noted = store.note_subagent_work(session, activity, model=model, usage=usage)
            model_store.set(session, model, usage)
            if records is not None:
                records.note_agent_session(session, payload.get("session_id"))
            if noted is not None:
                previous, state = noted
                kept = activity if state == "busy" else KEEP_ACTIVITY
                record_transition(session, event, previous, state, kept)
                if previous.get("state") != state:
                    click.echo(f"  status: {session}: {previous.get('state') or '(new)'} → {state}  [subagent]")
                self._answer_hook(answer or {"ok": True})
            else:
                self._send_json(200, answer or {"ok": True})

        def _handle_usage(self) -> None:
            """POST /usage — body is the raw statusline stdin JSON (see
            statusline.py). Host- and Origin-guarded at the top of do_POST like
            every other route; the "data-report routes are exempt" carve-out
            this used to claim was removed on 2026-08-01.
            Malformed rate_limits → 400 (never store garbage); a payload
            without them (a non-subscriber, or any session before its first API
            response) is a valid no-op FOR THE WINDOWS. No console echo —
            statusline refreshes are frequent.

            The payload also carries `model.id`, which is read FIRST — before
            the rate-limit parse and both of its early exits. Two reasons, and
            they are the whole point of statusline_models.py: `rate_limits` is
            absent for exactly the sessions whose model is not yet in any
            transcript, and a shape change in `rate_limits` must not cost the
            model its reading.
            """
            payload = self._read_json_object(MAX_USAGE_BODY_BYTES)
            if payload is None:
                return
            # The conversation's running cost (session_costs.py) — read before the rate-limit exits
            # for the same reason as the model below, and never a reason to fail the post.
            cost = parse_statusline_cost(payload) if costs is not None else None
            answered_since: float | None = None  # what it says of the windows below: usage.py § THE LATEST REPORT
            if costs is not None and cost is not None:
                answered_since = costs.risen_since(*cost)
                tmux_name = resolve_tmux_session(payload.get("transcript_path"), transcripts.paths(), normalize_transcript_path)
                costs.record(cost[0], cost[1], tmux_name)
            path = normalize_transcript_path(payload.get("transcript_path"))
            changed = statusline_models.set(path, parse_statusline_model(payload))
            reported, left = parse_statusline_context_left(payload)
            if reported:
                # None = "unknown right now" (pre-first-call, post-/compact):
                # drop the old reading rather than show a stale percentage.
                changed |= statusline_contexts.discard(path) if left is None else statusline_contexts.set(path, left)
            if changed:
                # Only on a CHANGED reading. Unguarded, one open Claude pane
                # would fan a full snapshot to every SSE client every second.
                notify_snapshot()
            try:
                windows = parse_usage_limits(payload)
            except ValueError as err:
                self._send_json(400, {"error": str(err)})
                return
            if not windows:
                self._send_json(200, {"ok": True, "stored": False})
                return
            # Keyed by the account whose transcript this statusline describes,
            # so two accounts stop overwriting each other (usage.py).
            account = profiles.profile_for_path(payload.get("transcript_path")) if profiles is not None else None
            usage_limits.set(windows, account, answered_since=answered_since)
            notify_snapshot()
            self._send_json(200, {"ok": True})

        def _handle_ws_proxy(self) -> None:
            """GET /ws — hand the caller ttyd's socket after checking WHO is asking.

            do_GET's guards have already run, so reaching here means a loopback
            `Host` and an `Origin` that is absent (a native client), loopback, or
            an origin the operator named. That is a STRICTER gate than ttyd's own
            `-O`, which can only ask "does Origin equal Host" and has no idea
            which origins are ours; `-O` stays on regardless, so anything that
            reaches 7681 directly is still refused.

            Restores two things `-O` took away on 2026-08-09: the native xterm
            panel (TerminalPanel.vue), and a no-Origin client attaching at all —
            CLAUDE.md listed the latter as an accepted cost on the grounds that
            nothing did it, which was true only because nothing could.
            """
            # Nothing after this may touch self.wfile: the socket stops being an
            # HTTP connection the moment ttyd answers 101 through the relay.
            self.close_connection = True
            if not is_websocket_upgrade(self.headers):
                self._send_json(400, {"error": "GET /ws takes a WebSocket upgrade"})
                return
            ttyd_port = bridge_info["port"]
            upstream_host = f"127.0.0.1:{ttyd_port}"
            with ProxySlot() as slot:
                if not slot:
                    self._send_json(503, {"error": "too many proxied terminal sockets"})
                    return
                try:
                    upstream = socket.create_connection(("127.0.0.1", ttyd_port), timeout=5)
                except OSError as err:
                    # Name the half that is actually down. The whole bug this
                    # route exists to fix was a green bridge indicator sitting
                    # beside a dead terminal, so a silent failure here would
                    # rebuild it one layer up.
                    self._send_json(502, {"error": f"ttyd unreachable at {upstream_host}: {err}"})
                    return
                try:
                    upstream.settimeout(None)
                    upstream.sendall(build_upstream_request(self.path, self.headers, upstream_host))
                    leftover = pending_buffered(self.rfile, self.connection)
                    if leftover:
                        upstream.sendall(leftover)
                    relay(self.connection, upstream)
                finally:
                    try:
                        upstream.close()
                    except OSError:
                        pass

        def _handle_events(self) -> None:
            """GET /events — SSE stream: an immediate `snapshot` event, then a
            `snapshot` on every state-affecting change, an `activity` event per
            ticker entry, a `changed` hint for an answer to re-read, and `: ping` heartbeats while idle. Streams until the
            client disconnects; this handler thread then reaps itself (see
            events.py for the broker design and shutdown notes).
            """
            handle = broker.register()
            if handle is None:
                self._send_json(503, {"error": "too many event streams"})
                return
            try:
                self.send_response(200)
                self._send_cors_headers()
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(format_sse_event("snapshot", snapshot_payload()))
                self.wfile.flush()
                while True:
                    self.wfile.write(next_chunk(handle))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass  # client went away — the only exit from the loop
            finally:
                broker.unregister(handle)

        def _handle_script_runs(self) -> None:
            """GET /script-runs[?limit=N]: the recent runs, newest first. Owned by rack_script/script_runs.py."""
            raw = (self._query().get("limit") or [None])[0]
            limit: object = None
            if raw is not None:
                limit = int(raw) if raw.isdigit() else -1
            status, body = runs.recent(limit)
            self._send_json(status, body)

        def _handle_script_run_access(self) -> None:
            """GET /script-runs/access: the start's yes or no for the calling pane (rack_script/script_runs.py)."""
            status, body = runs.allowed(self._pane_caller())
            self._send_json(status, body)

        def _handle_script_run_read(self) -> None:
            """GET /script-runs/trace | source?run=<id>: one run's trace, or the script it ran. Owned by
            rack_script/script_runs.py. The source is the operator's code, so another site's request that
            states no Origin is refused here too, as the picture routes do (`_image_session`)."""
            site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if self.headers.get("Origin") is None and site in ("cross-site", "same-site"):
                self._send_json(403, {"ok": False, "error": "another site's request is not allowed on this route"})
                return
            run_id = (self._query().get("run") or [""])[0]
            read = runs.trace if urlsplit(self.path).path.endswith("/trace") else runs.source
            status, body = read(run_id)
            self._send_json(status, body)

        def _handle_script_run_verb(self) -> None:
            """POST /script-runs/start | end | trace, from `tldrack run` and its runner in an agent's pane
            (rack_script/script_runs.py)."""
            if not self._origin_allowed():
                return
            verb = urlsplit(self.path).path.rsplit("/", 1)[-1]
            payload = self._read_json_object(SCRIPT_TRACE_BODY_MAX if verb == "trace" else SCRIPT_RUN_BODY_MAX)
            if payload is None:
                return
            caller = self._pane_caller()
            act = {"start": runs.start, "end": runs.end, "trace": runs.trace_post}[verb]
            status, body = act(caller, payload)
            self._send_json(status, body)

        def _handle_diagnostics(self) -> None:
            if not self._expensive_route_guard():
                return
            query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            status, result = diagnostics.query(query, lambda: self.snapshot_payload()["sessions"])
            self._send_json(status, result)

        def _handle_activity(self) -> None:
            """GET /activity?limit=N — recent transition entries, newest first,
            for seeding the ticker (live updates ride the SSE stream)."""
            raw_limit = (self._query().get("limit") or ["50"])[0]
            try:
                limit = int(raw_limit)
            except ValueError:
                limit = 0
            if limit < 1:
                self._send_json(400, {"error": "limit must be a positive integer"})
                return
            self._send_json(200, {"entries": transitions.latest(limit)})

    # Set after the class body: inside it, `plugins = plugins` would look the
    # right-hand name up in the class namespace and never reach this closure.
    StatusHandler.plugins = plugins if plugins is not None else {}
    switches.mounted(StatusHandler.plugins)
    # A label given on LAYA REVIEW repaints the row it overrules (open_work.py § The operator's label).
    watch_operator_labels(capability("laya"), on_operator_labels)
    StatusHandler.arbiter = arbiter
    StatusHandler.public_status = public_status
    # The LEAD service: started by start_status_server only (its watcher types into panes), driven
    # directly by tests.
    StatusHandler.lead = lead_service
    StatusHandler.plans = plans
    StatusHandler.inbox = decision_inbox
    StatusHandler.findings = finding_routes
    StatusHandler.reviews = review_service
    StatusHandler.auto_reviews = auto_reviews
    StatusHandler.lessons = lesson_service
    StatusHandler.playbooks = playbook_engine
    StatusHandler.project_map = map_routes
    StatusHandler.fixes = fix_engine
    StatusHandler.tells = session_tells
    StatusHandler.finisher = fix_finisher
    StatusHandler.reflections = reflection_closer
    StatusHandler.decision_secret = secret
    # Read by tests/test_churn_leaks.py only: a churned agent must leave it the size it was.
    StatusHandler.judged_from = judged_from
    return StatusHandler


def start_status_server(
    status_port: int,
    default_session: str,
    bridge_info: dict,
    control: ShutdownControl,
    plugins: dict[str, object] | None = None,
    *,
    start_dir: str | None = None,
    profiles: ProfileRegistry | None = None,
    freshness: FreshnessMonitor | None = None,
    settings: Settings | None = None,
    features: FeatureSwitches | None = None,
    updater: update_mod.Updater | None = None,
    agent_plans: PlanLedger | None = None,
    tree_use: TreeUse | None = None,
    decision_secret: DecisionSecret | None = None,
    plugin_changes: ChangeRelay | None = None,
    subscription_calls: SubscriptionCalls | None = None,
    setting_offers: SettingOffers | None = None,
) -> None:
    """Bind loopback-only and serve from a daemon thread (dies with ttyd).

    The production path, and the only one that starts the state arbiter —
    a handler built by a test is never reconciled against this machine's
    real Claude sessions."""
    settings = settings if settings is not None else Settings()
    switches = features if features is not None else FeatureSwitches()
    live_marks.configure(settings.lease_module)
    rack_path = resolve_rack_db_path()
    # The session ledger's timer (ledger/scheduler.py) — production only, like the arbiter.
    agent_plans = agent_plans if agent_plans is not None else PlanLedger()
    usage_limits = UsageLimitsStore(resolve_usage_path())
    if subscription_calls is not None:
        subscription_calls.bind(usage_limits.highest)
    rack_stats = RackStats(resolve_stats_path(), enabled=lambda: switches.on(RACK_STATS))
    rack_stats_mod.configure(rack_stats)
    load_sampler = LoadSampler(rack_stats.add_load, enabled=rack_stats.enabled)
    ledger = LedgerScheduler(
        ledger_dir(),
        log=lambda message: click.echo(message, err=True),
        enabled=lambda: switches.on(LEDGER_INGEST),
    )
    handler = build_status_handler(
        StatusStore(),
        SessionIconStore(resolve_icons_path()),
        SessionModelStore(resolve_models_path()),
        default_session,
        bridge_info,
        control,
        plugins,
        start_dir=start_dir,
        profiles=profiles,
        records=SessionRecordStore(resolve_records_path()),
        closed=ClosedSessionStore(resolve_closed_path()),
        auto_names=SessionNameStore(resolve_names_path()),
        stars=SessionStarStore(resolve_stars_path()),
        pauses=SessionPauseStore(resolve_pauses_path()),
        scheduled=ScheduledPromptStore(resolve_scheduled_prompts_path()),
        missions=seeded_missions(MissionStore(resolve_missions_path()), settings),
        costs=SessionCostStore(resolve_costs_path()),
        rack_metrics=RackMetrics(resolve_metrics_path()),
        rack_stats=rack_stats,
        load_sampler=load_sampler,
        decisions=DecisionLedger(decisions_dir()),
        judge_worker=True,
        freshness=freshness,
        usage_limits=usage_limits,
        standing=AccountStandingStore(resolve_standing_path()),
        permissions=PermissionLedger(resolve_permissions_path(), log=lambda message: click.echo(message, err=True)),
        ledger=ledger,
        activity_log=ActivityLog(),
        verdicts=SessionVerdictStore(resolve_verdicts_path()),
        work_trees=SessionWorkTreeStore(resolve_work_trees_path()),
        topic_labels=TopicLabels(resolve_topic_labels_path(), log=lambda message: click.echo(message, err=True)),
        next_step_paths=(next_step_mod.resolve_state_path(), next_step_mod.resolve_log_path()),
        loops=OpenLoops(resolve_attention_path()),
        signal_worker=True,
        rack_db=RackDb(rack_path),
        plans=PlanStore(),
        settings=settings,
        find_ui=lambda: ui_static.find_ui_dist(settings.ui_dist),
        features=switches,
        updater=updater,
        review_setup=lambda: bridge_review_setup(profiles, agent_plans, usage_limits.highest),
        lesson_reader=lambda rack: SessionReader(rack, rack_path.parent / "reflections"),
        tree_use=tree_use,
        decision_secret=decision_secret,
        plugin_changes=plugin_changes,
        setting_offers=setting_offers,
    )
    # The listen queue that holds a burst of hooks: owned by tldrack/status_server.py — see the note there.
    server = StatusServer(("127.0.0.1", status_port), handler)
    if profiles is not None:
        threading.Thread(target=profiles.probe_subscriptions, daemon=True, name="subscription-labels").start()
    if handler.reviews is not None:
        # After the bind: a second bridge that could not have this port must not end the first one's reviews.
        open_reviews(handler.reviews, handler.lead.reviews if handler.lead is not None else None, handler.auto_reviews)
    if handler.lessons is not None:
        open_lessons(handler.lessons)
    handler.arbiter.start()
    handler.public_status.start()
    if handler.lead is not None:
        if handler.tells is not None:
            handler.tells.start()  # before the watcher's first flush: what waits may have been switched off meanwhile
        handler.lead.start()
        click.echo(f"  LEAD + inbox:      {rack_path}")
    for engine in (handler.playbooks, handler.fixes, handler.finisher, handler.reflections, handler.auto_reviews):
        if engine is not None:
            engine.start()
            atexit.register(engine.stop)
    if handler.suggester is not None:
        handler.suggester.start()
        click.echo(
            f"  next step:         {handler.suggester.mode}  ({next_step_mod.MODEL_VERSION}; "
            f"log {next_step_mod.resolve_log_path()})"
        )
    load_sampler.start()
    if ledger.start():
        click.echo(f"  session ledger:    {ledger_dir()}  (ingest every {LEDGER_INTERVAL_SECONDS // 60} min)")
    threading.Thread(target=server.serve_forever, daemon=True, name="status-server").start()


def bridge_review_setup(profiles: ProfileRegistry | None, plans: PlanLedger, usage: Usage) -> ReviewSetup:
    """What a bridge reviews with (reviewer.py), read again at each asking. The login is the one the operator added with
    `tldrack review login`, and no flag, setting or variable is another: owned by `review_login.py` — see the note there. The
    switch is not here: the service puts it in. A sealed dev rack can review with a double: owned by
    `scripts/review_double.py` — see the note there."""
    login, refused = None, False
    try:
        login = read_login()
    except LoginRefused:
        refused = True  # `tldrack review status` and `doctor` say why
    return ReviewSetup(
        client=claude_client(profiles),
        login=login,
        login_refused=refused,
        plans=plans,
        usage=usage,
        five_hour_limit=lambda account: claude_five_hour_limit(profiles, account),
    )


def open_reviews(reviews: ReviewService, of_runs: LeadReviews | None = None, auto: AutoReviews | None = None) -> None:
    """A starting bridge's one look at its reviews: end what the last bridge left open, and stop with this one. `of_runs`,
    what LEAD runs reserved, and `auto`, the automatic ones, come after: each reads how its audits ended."""
    try:
        interrupted = reviews.recover()
        if of_runs is not None:
            of_runs.recover()
        if auto is not None:
            auto.recover()
            auto.switched()  # the file may have been changed while no bridge ran
    except sqlite3.Error as err:
        click.echo(f"  reviews:           could not be recovered ({type(err).__name__})", err=True)
    else:
        if interrupted:
            click.echo(f"  reviews:           {interrupted} interrupted by the last stop; what was sent is not sent again")
    atexit.register(reviews.stop)


def open_lessons(lessons: LessonService) -> None:
    """A starting bridge's one look at its lessons, as `open_reviews`: end what the last bridge left running, note the switch
    when it is on, and stop with this bridge. It starts nothing."""
    try:
        interrupted = lessons.recover()
    except sqlite3.Error as err:
        click.echo(f"  lessons:           could not be recovered ({type(err).__name__})", err=True)
    else:
        if interrupted:
            click.echo(f"  lessons:           {interrupted} interrupted by the last stop; none is read again by itself")
    lessons.switched()
    atexit.register(lessons.stop)


def load_bridge_profiles() -> ProfileRegistry:
    """Load the launch profiles (profiles.py), widen the transcript allowlist
    to every Claude account they name, and echo what is offered. Built once,
    BEFORE the plugins and the status server — both receive this one registry."""
    registry = load_profiles(log=lambda message: click.echo(message, err=True))
    configure_transcript_roots(registry.claude_roots())
    offered = " · ".join(registry.ids())
    click.echo(
        f"  profiles:          {offered}  (default {registry.default_id}; {registry.source} — edit {resolve_profiles_path()})"
    )
    return registry


def load_rack_plugins(
    port: int,
    status_port: int,
    session: str,
    start_dir: str | None,
    profiles: ProfileRegistry | None = None,
    settings: Settings | None = None,
    features: FeatureSwitches | None = None,
    agent_plans: PlanLedger | None = None,
    tree_use: TreeUse | None = None,
    decision_secret: DecisionSecret | None = None,
    changed: ChangeRelay | None = None,
    subscription_calls: SubscriptionCalls | None = None,
    setting_offers: SettingOffers | None = None,
) -> tuple[dict[str, object], list[Path]]:
    """The core's built-ins (local-llm), then the configured plugin dirs (or the
    checkout's defaults: plugin_sources.py), and echo what mounted. This bridge hands local-llm one agent runtime the bare
    core does not have: Claude Code on the launch profiles (claude_cli.py). Every
    plugin gets the operator's `plugins.<name>` object and origins through the
    host-side context (plugin_context.py). Also returns the dirs that actually
    mounted — the freshness watcher's plugin set."""
    settings = settings if settings is not None else Settings()
    served = page_origins.served_origins((port, status_port), settings.allowed_origins)

    def operator_refusal(headers: Mapping[str, str]) -> str | None:
        if decision_secret is None:
            return NO_OPERATOR_PROOF
        return answer_refusal(headers, decision_secret, lambda origin: page_origins.origin_served(origin, served))

    context = RackPluginContext(
        port=port,
        status_port=status_port,
        default_session=session,
        start_dir=start_dir or "",
        log=click.echo,
        profiles=profiles,
        allowed_origins=settings.allowed_origins,
        operator_settings=settings,
        turn_addressees=AddresseeIndex(ledger_dir, workers=lambda: worker_sessions(resolve_rack_db_path())),
        feature_on=features.on if features is not None else lambda _key: False,
        tree_use=tree_use,
        operator_refusal=operator_refusal,
        saved_directories=LaunchDirectories(start_dir).folders,
        code_lookup=code_lookup,
        changed=changed if changed is not None else ChangeRelay(),
        subscription_calls=subscription_calls,
        offer_settings=(setting_offers if setting_offers is not None else SettingOffers()).offer,
    )
    agent_runtimes = [ClaudeCliRuntime(profiles, plans=agent_plans)] if profiles is not None else []
    source = plugin_sources.resolve_plugin_source(os.environ, plugins_config_path())
    dirs = source.dirs
    click.echo(f"  plugins from:      {source.describe()}")
    if features is not None:
        # The source decides what MAY mount; the operator's switches only subtract (features.py).
        dirs, skipped = mountable(dirs, features)
        if skipped:
            click.echo(f"  plugins off:       {', '.join(skipped)}  (switched off on the Settings page)")
    builtins = builtin_plugins(context, agent_runtimes=agent_runtimes)
    registry = load_plugins(dirs, context, preloaded=builtins)
    for name in registry:
        click.echo(f"  plugin:            {name}  → http://127.0.0.1:{status_port}/plugin/{name}/…")
    for name in unclaimed_settings(settings, registry):
        click.echo(f"  plugin settings:   plugins.{name} in settings.json, but no plugin by that name mounted", err=True)
    return registry, mounted_plugin_dirs(dirs, registry, claimed=set(builtins))


def serve_status(
    port: int,
    status_port: int,
    session: str,
    start_dir: str | None,
    bridge_info: dict,
    control: ShutdownControl,
    settings: Settings | None = None,
) -> None:
    """Profiles, then plugins, then the status server — the one startup order
    both modes share. ONE registry reaches the plugins and the handler, so a
    `/spawn` and a worktree create can never disagree about a profile.
    Raises OSError when the status port cannot be bound."""
    profiles = load_bridge_profiles()
    # One store reaches the plugin loader, the code watch and the handler (features.py).
    features = FeatureSwitches()
    if features.error:
        click.echo(f"  features:          {features.error}", err=True)
    # What each account's plan last said (claude_cli.py): one for the agent runtime and the reviews.
    agent_plans = PlanLedger()
    # Handed to the plugins now, bound by the handler that knows the answers (tree_use.py) and owns the hints (events.py).
    tree_use = TreeUse()
    # One secret reaches the plugins and the handler that hands it to the page (decision_secret.py).
    decision_secret = DecisionSecret()
    plugin_changes = ChangeRelay()
    # The settings the plugins offer as they are made, read by the handler (settings_catalogue.py).
    setting_offers = SettingOffers(click.echo)
    # A plugin's background questions to Claude; bound to the sessions' usage readings below (subscription_calls.py).
    subscription_calls = SubscriptionCalls(profiles, agent_plans)
    plugins, plugin_dirs = load_rack_plugins(
        port,
        status_port,
        session,
        start_dir,
        profiles,
        settings,
        features,
        agent_plans,
        tree_use,
        decision_secret,
        plugin_changes,
        subscription_calls,
        setting_offers,
    )
    # The checkout's self-update (update.py). Built before the code watch, which asks it whether
    # an update is mid-run (its `busy_reasons`), and bound to that watch once it exists.
    ui_dist = settings.ui_dist if settings is not None else None
    updater = update_mod.Updater(
        update_mod.checkout_root(),
        switches=features,
        find_ui=lambda: ui_static.find_ui_dist(ui_dist),
        log=click.echo,
    )
    # After the plugins, so the baseline hashes exactly what was just imported.
    # The config file counts only when the env override did not shadow it (plugin_sources.py).
    # Watched even while it does not exist, so writing one over the checkout defaults is noticed.
    freshness = None
    try:
        freshness = start_freshness(
            plugin_dirs,
            {**plugins, "update": updater},
            plugins_config=None if os.environ.get(PLUGINS_ENV) else plugins_config_path(),
            profiles_path=resolve_profiles_path(),
            log=click.echo,
            enabled=lambda: features.on(CODE_WATCH),
        )
        if freshness is not None:
            updater.bind(
                stale=freshness.is_stale,
                preflight=freshness.preflight_now,
                busy=freshness.busy_now,
                restart=control.trigger_restart,
            )
        start_status_server(
            status_port,
            session,
            bridge_info,
            control,
            plugins,
            start_dir=start_dir,
            profiles=profiles,
            freshness=freshness,
            settings=settings,
            features=features,
            updater=updater,
            agent_plans=agent_plans,
            tree_use=tree_use,
            decision_secret=decision_secret,
            plugin_changes=plugin_changes,
            subscription_calls=subscription_calls,
            setting_offers=setting_offers,
        )
    except BaseException:
        if freshness is not None:
            freshness.stop()
        close_plugins(plugins, click.echo)
        raise
    updater.start()
    atexit.register(close_plugins, plugins, click.echo)
    atexit.register(updater.stop)
    if freshness is not None:
        atexit.register(freshness.stop)


def hook_command(status_port: int, event: str, agent: str | None = None, *, session: str | None = None) -> str:
    """Shell one-liner for a Claude Code hook: pipe the hook's raw stdin JSON to
    POST /hook for the current tmux session. The hook stays dumb on purpose —
    all parsing/classification lives in the bridge, so future changes there
    never require re-merging hooks into ~/.claude/settings.json again.

    Silent no-op outside tmux (so Claude sessions outside the rack don't fire it) —
    but stdin is still drained there, so the payload writer never sees EPIPE.
    2s curl timeout, and always exits 0 — a non-zero hook exit surfaces errors in
    Claude Code, and exit code 2 would block the hooked event outright.

    `agent` names a CLI whose payload /hook must translate first (`&agent=`,
    antigravity_hooks.AGENT_PARAM); Claude and Codex send none.

    `session` pins the session instead of asking tmux, and so needs no tmux:
    only a caller that already knows it (scripts/drift.py, a sealed turn run
    outside any pane) passes one. No installed relay does.
    """
    if session is not None:
        query = urlencode({"session": session, "event": event, **({"agent": agent} if agent else {})})
        return (
            f"curl -s -m 2 -X POST {shlex.quote(f'http://127.0.0.1:{status_port}/hook?{query}')} "
            "-H 'Content-Type: application/json' --data-binary @- >/dev/null 2>&1 || true"
        )
    url = f"http://127.0.0.1:{status_port}/hook?session=$(tmux display-message -p '#S')&event={event}"
    if agent is not None:
        url += f"&agent={agent}"
    return (
        'if [ -n "$TMUX" ]; then '
        f'curl -s -m 2 -X POST "{url}" '
        "-H 'Content-Type: application/json' "
        "--data-binary @- >/dev/null 2>&1 || true; "
        "else cat >/dev/null 2>&1; fi"
    )


def seeded_missions(store: MissionStore, settings: Settings) -> MissionStore:
    """The production store, with the operator's standing missions minted once (missions.py
    § STANDING MISSIONS). None are listed by default, so by default nothing is minted."""
    store.seed_standing(standing_seeds(settings.standing_missions))
    return store


def hook_http_entry(status_port: int, event: str) -> dict:
    """A Claude Code `http` hook (2.1.63+) relaying the raw hook JSON to POST /hook.

    Replaced `hook_command` for Claude on 2026-10-27, on every event Claude
    runs an http hook for (`claude_relay_entry` picks). The command form forks
    three processes per event (`sh`, `tmux display-message`, `curl`), and
    PreToolUse fires on every tool call of every agent; this one forks none —
    Claude POSTs in process. The tmux session cannot be computed without a
    shell, so the hook sends its PANE (`$TMUX_PANE`, interpolated by Claude
    because it is in `allowedEnvVars`) and the bridge resolves pane → session
    (`snapshot.PaneSessionCache`). Outside tmux the header is empty and the
    bridge ignores the event. A down bridge is a refused connection, which
    Claude treats as a non-blocking hook error — measured on 2.1.312."""
    return {
        "type": "http",
        "url": f"http://127.0.0.1:{status_port}/hook?event={event}",
        "headers": {PANE_HEADER: "$TMUX_PANE"},
        "allowedEnvVars": ["TMUX_PANE"],
        "timeout": HTTP_RELAY_TIMEOUT_SECONDS,
    }


#: How long Claude waits on a `command` relay: curl's own `-m 2` plus the shell
#: and the `tmux display-message` around it.
CLAUDE_COMMAND_RELAY_TIMEOUT = 5


def claude_relay_entry(status_port: int, event: str, *, session: str | None = None) -> dict:
    """Claude's relay for one event, in the form Claude runs for it: `http`
    (`hook_http_entry`), or the curl `command` where Claude refuses http — which
    events, and why: owned by profiles.py `CLAUDE_COMMAND_EVENTS` — see the note
    there. `session` names the session in the relay (scripts/drift.py's sealed
    turn); an installed relay never does."""
    if claude_relay_transport(event) == "command":
        command = hook_command(status_port, event, session=session)
        return {"type": "command", "command": command, "timeout": CLAUDE_COMMAND_RELAY_TIMEOUT}
    entry = hook_http_entry(status_port, event)
    if session is not None:
        entry["url"] += "&" + urlencode({"session": session})
    return entry


def build_hooks_settings(status_port: int, events: tuple[str, ...] | None = None, *, kind: str = "claude") -> dict:
    """The `hooks` block to merge into ~/.claude/settings.json (`claude_relay_entry`
    per event), or — with `events=tuple(CODEX_HOOK_STATES), kind="codex"` — into a
    Codex `hooks.json`, which has no http hooks and keeps the curl relay."""

    def entry(event: str) -> dict:
        if kind == "claude":
            return claude_relay_entry(status_port, event)
        if kind == "codex" and event in CODEX_REPLY_EVENTS:
            return {"type": "command", "command": codex_reply_command(status_port, event)}
        return {"type": "command", "command": hook_command(status_port, event)}

    def group(event: str) -> dict:
        matcher = CLAUDE_MATCHED_HOOKS.get(event) if kind == "claude" else None
        return {"matcher": matcher, "hooks": [entry(event)]} if matcher else {"hooks": [entry(event)]}

    chosen = HOOK_EVENTS_BY_KIND[kind] if events is None else events
    return {"hooks": {event: [group(event)] for event in chosen}}


def statusline_command(status_port: int, script: Path | None = None) -> str:
    """Command for the Claude Code statusLine setting: run statusline.py under
    the system python3 — it's deliberately stdlib-only and self-contained, so
    no venv / `uv run` resolver overhead on every statusline refresh. The path is
    quoted: the setting is a shell command, and a checkout may sit under a
    directory with a space in its name."""
    script = script or Path(__file__).resolve().with_name("statusline.py")
    return f"python3 {shlex.quote(str(script))} --status-port {status_port}"


def build_statusline_settings(status_port: int) -> dict:
    """The `statusLine` block to merge into ~/.claude/settings.json."""
    return {"statusLine": {"type": "command", "command": statusline_command(status_port)}}


def running_bridge_takes_http_hooks(status_port: int) -> bool:
    """Does the bridge on `status_port` resolve an http relay's pane header?
    True when nothing answers: a down bridge will be this code when it starts."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{status_port}/snapshot", timeout=3) as response:
            body = json.loads(response.read())
    except (OSError, ValueError):
        return True
    bridge = body.get("bridge") if isinstance(body, dict) else None
    return isinstance(bridge, dict) and "http" in (bridge.get("hook_transports") or [])


def install_profile_hooks(profile, status_port: int) -> tuple[Path, bool, Path | None, list[str]]:
    """Merge this bridge's relay (+ statusLine and env for Claude) into one
    profile's hooks file — the one install shared by `profiles --install-hooks`
    and POST /profiles/install-hooks. Raises ValueError/OSError like
    `install_hooks`."""
    if profile.kind == antigravity_hooks.KIND:
        agent = antigravity_hooks.AGENT_PARAM
        block = antigravity_hooks.hooks_block(
            lambda event: {
                "type": "command",
                "command": hook_command(status_port, event, agent),
                "timeout": antigravity_hooks.HOOK_TIMEOUT_SECONDS,
            }
        )
        return install_hooks(profile, block, None, status_port)
    return install_hooks(
        profile,
        build_hooks_settings(status_port, HOOK_EVENTS_BY_KIND[profile.kind], kind=profile.kind)["hooks"],
        build_statusline_settings(status_port)["statusLine"],
        status_port,
    )


#: A tmux client's identity: which server, and which PANE, it is running inside.
#: A bridge started from inside a pane inherits both. That happens by hand, or
#: through a supervisor app when the app was itself `open`ed from a pane, because
#: `open` passes on the caller's environment. Then every ttyd connection's
#: `tmux attach` counts as a client nesting inside that pane, tmux 3.7b refuses it
#: with "sessions should be nested with care", and every attach-only rack pane
#: went dark on live sessions (a supervisor app relaunched from a pane,
#: then a bridge restart). Dropping EITHER variable is enough (measured); the
#: bridge is a server, never a resident of a pane, so it sheds both at startup.
PANE_IDENTITY_ENV = ("TMUX", "TMUX_PANE")


def shed_pane_identity(environ: MutableMapping[str, str]) -> list[str]:
    """Remove `PANE_IDENTITY_ENV` from `environ` in place; returns the names that
    were set. Pure apart from that mutation."""
    shed = [key for key in PANE_IDENTITY_ENV if key in environ]
    for key in shed:
        del environ[key]
    return shed


def ttyd_session_script(session: str, start_dir: str | None) -> str:
    """The `sh -c` body ttyd runs per connection, in `--url-arg` mode.

    ttyd -a appends the URL's ?arg= values as argv, so $1 picks the tmux session
    and --session is the fallback when the URL doesn't choose. -c only applies
    when a session is created; attaches keep their cwd.

    TWO GRAMMARS, and the distinction is load-bearing:

        ?arg=<name>          attach-or-create — a CONSTRUCTOR
        ?arg=attach:<name>   attach-only      — a VIEW

    `tmux new -A` creates whatever it cannot find, so a bare ttyd URL does not
    *show* a session, it *makes* one. Anything that saves or replays such a URL
    therefore resurrects a session the user just killed — which is exactly what
    happened: a page persisted `?arg=scratch` in its saved layout and re-created
    that session on every load, defeating six successive POST /kill-session calls.

    So everything PERSISTED asks for `attach:`; only the agent rack's live pane
    keeps the bare form — the legacy `+ NEW` against a bridge too old for
    POST /spawn, and plain sessions nothing ever stamped with a profile.

    `:` can never appear in a session name (SESSION_NAME_RE, and tmux rejects it
    outright), so the prefix is unambiguous. Note $1 stays a shell VARIABLE in
    both branches — the URL arg is still never interpreted as script text, which
    is the property the security posture in CLAUDE.md rests on.

    The `read` on a failed attach is not cosmetic: without it the script exits
    immediately, ttyd's client reconnects (~30ms) and retries forever, turning
    one dead panel into a process-spawn storm. Blocking gives a readable panel
    and makes Enter a free retry.

    A failed attach is asked WHY before anything is printed, because the two
    answers need opposite treatment:

    - The session is gone: tmux's own stderr is DROPPED and our sentence is the
      only telling. Shown, it opened with `can't find session: <name>`, a raw
      diagnostic about a target the user never typed, and then our sentence
      saying the same thing in words. Two tellings of one fact, the worse first.
    - The session is LIVE and tmux refused anyway: tmux's reason IS the
      information, so it is printed. Dropping it once made every attach-only pane
      in the rack say "session vc-6 is gone" about live sessions while the real
      cause, `sessions should be nested with care` from a bridge that had
      inherited a pane's TMUX (`PANE_IDENTITY_ENV`), stayed invisible.

    The shell keeps tmux's stderr in a variable: `$( )` reads that stream alone,
    and fd 3 hands tmux the terminal as its stdout, as it always had. So an
    attach starts no program but tmux (a temp file took `mktemp` and `rm`, two
    thirds of the wait for a terminal), and nothing is on disk for the hang-up
    that ends most connections to leave behind. `exec` puts tmux in the place of
    the shell that `$( )` makes, so no second one waits beside it for the life
    of the terminal. Nothing branches on the text: the
    exit status is what `&& exit 0` reads, and the HTTP routes that DO match on
    "can't find session" parse their own `subprocess` stderr, not this pane.
    """
    start_dir_arg = f" -c {shlex.quote(start_dir)}" if start_dir else ""
    return (
        'case "$1" in\n'
        "attach:*)\n"
        "  name=${1#attach:}\n"
        "  exec 3>&1\n"
        '  why=$(exec tmux attach -t "=$name" 2>&1 >&3 3>&-) && exit 0\n'
        '  if tmux has-session -t "=$name" >/dev/null 2>&1; then\n'
        "    printf '\\n  session %s is running, but tmux refused to attach:\\n  %.300s\\n"
        '  press Enter to retry.\\n\' "$name" "$why"\n'
        "  else\n"
        "    printf '\\n  session %s is gone — press Enter to retry, "
        'or delete this panel.\\n\' "$name"\n'
        "  fi\n"
        "  read -r _ ;;\n"
        f'*) exec tmux new -A -s "${{1:-{session}}}"{start_dir_arg} ;;\n'
        "esac"
    )


def port_in_use(port: int) -> bool:
    result = subprocess.run(
        ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


def listening_pids(port: int) -> list[int]:
    """The PID of every process LISTENing on a TCP port (via lsof): two may, one an address family."""
    result = subprocess.run(
        ["lsof", "-t", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return []
    return [int(word) for word in result.stdout.split() if word.isdigit()]


def listening_pid(port: int) -> int | None:
    """The first of `listening_pids`, or None."""
    return next(iter(listening_pids(port)), None)


def ttyd_listen_args(port: int, socket_path: Path | None) -> list[str]:
    """Where ttyd listens. With the status listener in this process, a Unix socket that only this
    account can reach: the terminal port itself is `ttyd_front.TtydFront`, which checks `Host` first.
    `--no-status` execs ttyd and nothing else, so there it keeps the loopback port, unguarded
    against DNS rebinding as it always was."""
    if socket_path is None:
        return ["-p", str(port), "-i", "127.0.0.1"]
    return ["-i", str(socket_path)]


def reap_orphan_ttyds() -> list[tuple[int, Path]]:
    """SIGTERM every ttyd a killed bridge left behind (`ttyd_front.orphan_ttyds` owns what one is);
    the ones signalled, with the socket directory each was serving."""
    result = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True, check=False, timeout=10)
    reaped = []
    for pid, directory in ttyd_front.orphan_ttyds(result.stdout):
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            continue
        reaped.append((pid, directory))
    return reaped


def stop_ttyd_on_signal(ttyd: subprocess.Popen, socket_dir: Path) -> None:
    """A SIGTERM or SIGHUP to the bridge also stops its ttyd, then ends the bridge by that same signal.

    A supervisor that restarts the bridge signals whoever holds its ports. ttyd used to hold the
    terminal port and was signalled with it; on a socket it holds none, so the bridge has to take
    its own child down. The default action is restored and the signal re-sent, so the bridge still
    dies BY the signal and whoever started it reads the same exit as before."""

    def stop(signum: int, _frame: object) -> None:
        # No wait: the main thread is inside `ttyd.wait()` already, and ttyd exits on SIGTERM by itself.
        ttyd.terminate()
        shutil.rmtree(socket_dir, ignore_errors=True)
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, stop)


def terminal_host_allowed(host: str | None) -> bool:
    """The terminal port's Host rule: the status listener's (`host_allowed`), and never an absent
    Host. Every client of a terminal is a browser or this bridge's own proxy, and both send one."""
    return host is not None and host_allowed(host)


def is_ttyd(pid: int) -> bool:
    """Whether `ps` names this process ttyd."""
    result = subprocess.run(["ps", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return os.path.basename(result.stdout.strip()) == "ttyd"


def terminal_port_refusal(port: int) -> str | None:
    """Why status-only mode may not serve beside whatever holds the terminal port, or None: it is ttyd.

    The bridge answers a page on that port as one of its own (page_origins.py), and the rack page frames it as every
    session's terminal. So the holder is named first: 7681 is ttyd's own default port, and a dev server or a
    container that publishes it would otherwise be handed all of that by being there. Every listener is asked about,
    because `localhost` may reach the one on the other address family; one that cannot be named is refused."""
    holders = listening_pids(port)
    if holders and all(is_ttyd(pid) for pid in holders):
        return None
    from tldrack.ensure import process_command

    named = [f"pid {pid} ({process_command(pid)[:120] or 'gone already'})" for pid in holders if not is_ttyd(pid)]
    return (
        f"tldrack: port {port} is held by {' and '.join(named) or 'a process this account cannot name'}, not by ttyd,"
        f" so its page cannot be the rack's terminal. Stop it, or choose another port with --port."
    )


def terminate_if_ttyd(pid: int | None) -> bool:
    """SIGTERM pid only after verifying it is actually a ttyd process.

    Redundant check by design: the pid comes from an lsof port lookup, and the
    listener could have been replaced by an arbitrary squatter in between —
    never SIGTERM something we can't name.
    """
    if pid is None or not is_ttyd(pid):
        return False
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def resolve_status_port(port: int, status_port: int | None) -> int:
    """--status-port, else env TLDRACK_STATUS_PORT, else ttyd port + 1."""
    if status_port is not None:
        return status_port
    env_status_port = os.environ.get("TLDRACK_STATUS_PORT")
    return int(env_status_port) if env_status_port else port + 1


def fetch_snapshot(status_port: int, timeout: float = 2.0) -> dict | None:
    """GET /snapshot from a running bridge, or None if unreachable/invalid."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{status_port}/snapshot", timeout=timeout) as resp:
            payload = json.loads(resp.read())
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def post_shutdown(status_port: int, timeout: float = 2.0) -> dict | None:
    """POST /shutdown to a running bridge (no Origin header → guard admits it)."""
    request = urllib.request.Request(f"http://127.0.0.1:{status_port}/shutdown", method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            payload = json.loads(resp.read())
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


@click.group(invoke_without_command=True)
@click.pass_context
@click.option("--port", default=DEFAULT_PORT, show_default=True, help="Port ttyd listens on (env TLDRACK_PORT).")
@click.option("--session", default=DEFAULT_SESSION, show_default=True, help="Default tmux session name (env TLDRACK_SESSION).")
@click.option("--cmd", default=None, help="Full command override (disables tmux and ?arg= session selection).")
@click.option("--font-size", default=18, show_default=True, help="ttyd client fontSize (a page overrides it with ?fontSize=).")
@click.option("--read-only", is_flag=True, help="Disable keyboard input from the browser (omit ttyd -W).")
@click.option("--pinned", is_flag=True, help="Serve ONLY the default session — ignore ?arg= session selection from URLs.")
@click.option(
    "--start-dir",
    default=DEFAULT_START_DIR,
    show_default=True,
    help="Directory new tmux sessions start in (env TLDRACK_START_DIR).",
)
@click.option(
    "--status-port",
    default=None,
    type=int,
    help="Port for the Claude status listener (env TLDRACK_STATUS_PORT). [default: --port + 1]",
)
@click.option("--no-status", is_flag=True, help="Skip the status listener; exec ttyd exactly as before it existed.")
@click.option(
    "--no-index-patch",
    is_flag=True,
    help="Serve ttyd's stock index page (no live font size, no Shift+Enter newline, no pane controls).",
)
@click.option(
    "--print-hooks", is_flag=True, help="Print the Claude Code hooks JSON (merge into ~/.claude/settings.json) and exit."
)
@click.option(
    "--print-statusline",
    is_flag=True,
    help="Print the Claude Code statusLine JSON (usage-limit forwarding; merge into ~/.claude/settings.json) and exit.",
)
def main(
    ctx: click.Context,
    port: int,
    session: str,
    cmd: str | None,
    font_size: int,
    read_only: bool,
    pinned: bool,
    start_dir: str,
    status_port: int | None,
    no_status: bool,
    no_index_patch: bool,
    print_hooks: bool,
    print_statusline: bool,
) -> None:
    if ctx.invoked_subcommand == "doctor":
        return  # it reports a broken paths.json or settings.json itself, so it must still run
    try:
        # Before any store or plugin is built: every later path question has one answer (paths.py).
        paths.export_env()
        settings = load_settings()
        standing_seeds(settings.standing_missions)
    except (paths.PathsError, SettingsError, MissionError) as exc:
        raise click.ClickException(f"{exc}  (tldrack doctor shows the whole picture)") from exc
    ctx.obj = settings
    if ctx.invoked_subcommand is not None:
        return  # `tldrack status` / `kill` — don't start a server
    status_port = resolve_status_port(port, status_port)

    if print_hooks:
        click.echo(json.dumps(build_hooks_settings(status_port), indent=2))
        return

    if print_statusline:
        click.echo(json.dumps(build_statusline_settings(status_port), indent=2))
        return

    # Before ttyd or any tmux client is forked: see PANE_IDENTITY_ENV.
    shed = shed_pane_identity(os.environ)
    if shed:
        click.echo(f"tldrack: dropped {', '.join(shed)} inherited from a tmux pane (ttyd's attaches would read as nesting).")
    # A tmux server this bridge starts would hand it to every pane: owned by profiles.py (`PANE_CD_SCRIPT`) — see the note there.
    os.environ.pop(VENV_ENV, None)

    # `--cmd` runs its own command in ttyd, with no tmux session and no pane shell of the rack's.
    missing = doctor_mod.missing_required(("ttyd",) if cmd is not None else tuple(doctor_mod.REQUIRED_TOOLS))
    if missing:
        click.echo("tldrack: a tool the rack needs is missing:\n" + "\n".join(check.line() for check in missing), err=True)
        sys.exit(1)
    # The default session name lands inside a shell snippet below — keep it to
    # characters tmux accepts anyway (it rejects ':' and '.' in session names).
    if cmd is None and not re.fullmatch(r"[A-Za-z0-9_-]+", session):
        click.echo("tldrack: --session must contain only letters, digits, '-' or '_'", err=True)
        sys.exit(1)
    if port_in_use(port):
        beside = not no_status and not port_in_use(status_port)
        # Only where this start would serve beside it: a running bridge holds the port itself, and is no ttyd.
        refusal = terminal_port_refusal(port) if beside else None
        if refusal is not None:
            click.echo(refusal, err=True)
            sys.exit(1)
        click.echo(f"tldrack: port {port} already has a listener — assuming the rack's terminals are running.")
        click.echo(f"  terminals:         http://127.0.0.1:{port}")
        click.echo(f"  attach:            tmux attach -t {session}")
        if not beside:
            if not no_status:
                click.echo(f"  claude status:     http://127.0.0.1:{status_port}/status  (already listening)")
            sys.exit(0)
        # ttyd is running, by name, but the status listener isn't (raw ttyd, or a bridge
        # from before status existed) — serve ONLY the status listener beside it.
        control = ShutdownControl(mode="status-only")
        control.external_ttyd_pid = listening_pid(port)
        bridge_info = capture_identity(
            "status-only",
            port,
            status_port,
            control.external_ttyd_pid,
            ttyd_owned=False,
            supervisor_comms=settings.supervisor_process,
        )
        try:
            serve_status(port, status_port, session, start_dir, bridge_info, control, settings)
        except OSError as err:
            click.echo(f"tldrack: status port {status_port} unavailable ({err}).", err=True)
            sys.exit(1)
        click.echo(
            f"  claude status:     http://127.0.0.1:{status_port}/status  (status-only mode — kept the existing ttyd; Ctrl-C to stop)"
        )
        try:
            control.event.wait()
        except KeyboardInterrupt:
            sys.exit(0)
        # Woken by POST /shutdown — also stop the foreign ttyd, but only after
        # re-verifying the pid still names a ttyd (never an arbitrary squatter).
        if terminate_if_ttyd(control.external_ttyd_pid):
            click.echo(f"tldrack: shutdown — stopped existing ttyd (pid {control.external_ttyd_pid})")
        else:
            click.echo("tldrack: shutdown — left the existing ttyd running (couldn't verify it)")
        sys.exit(0)

    if cmd is None and not os.path.isdir(start_dir):
        click.echo(f"tldrack: --start-dir {start_dir} is not a directory — tmux will use its default.", err=True)
        start_dir = None

    url_arg_mode = cmd is None and not pinned
    if cmd is not None:
        command = shlex.split(cmd)
    elif pinned:
        command = ["tmux", "new", "-A", "-s", session] + (["-c", start_dir] if start_dir else [])
    else:
        # See ttyd_session_script for the two ?arg= grammars and why the
        # attach-only one exists.
        command = ["sh", "-c", ttyd_session_script(session, start_dir), "ttyd-session"]

    # Where ttyd listens: owned by ttyd_listen_args — see the note there.
    socket_dir = None if no_status else ttyd_front.make_socket_dir()
    socket_path = socket_dir / ttyd_front.SOCKET_NAME if socket_dir else None
    argv = [
        "ttyd",
        *ttyd_listen_args(port, socket_path),
        # -O/--check-origin: refuse a WebSocket whose Origin doesn't match Host.
        #
        # WITHOUT this, ANY page the user has open can `new WebSocket(
        # 'ws://127.0.0.1:7681/ws', ['tty'])`, send ttyd's `{"AuthToken":""}`
        # handshake (accepted — no -c credential is configured) and write to the
        # tty. That is drive-by RCE, and CORS does not stop it: the same-origin
        # policy has never applied to the WebSocket handshake, which is exactly
        # why the protocol hands the server an Origin header to check. The
        # loopback bind is not a control either — the victim's own browser is on
        # loopback. Verified against ttyd 1.7.7: without -O a handshake bearing
        # `Origin: https://evil.example` gets 101 Switching Protocols.
        #
        # This file previously omitted -O on the theory that "the embedding
        # iframe's origin is the hosting page (https://…), not localhost, so
        # origin checking would break the embed". That conflates two
        # documents. The page INSIDE the iframe is served by ttyd, so its origin
        # is http://localhost:<port> — matching Host — and it is that document's
        # JS which opens the socket. The parent's origin never appears in the
        # handshake. Verified: with -O, `Origin: http://localhost:<port>`
        # still gets 101 while every foreign origin is dropped.
        #
        # Cost of -O: a handshake with NO Origin is also refused, so a native
        # client could no longer attach to the ttyd socket. Nothing does — native
        # clients and the CLI subcommands all talk to the STATUS port, a
        # different server. Use `tmux attach` to reach the session from a terminal.
        "-O",
        "-t",
        f"fontSize={font_size}",
        "-t",
        f"theme={json.dumps(DARK_THEME, separators=(',', ':'))}",
        "-t",
        "titleFixed=tldrack",
        # Suppress ttyd's own beforeunload handler. Its onWindowUnload calls
        # preventDefault() and sets returnValue, which Chrome renders as the
        # generic "Leave site? Changes you made may not be saved." — and the
        # agent rack may load its terminal frame again on a session switch
        # (?arg=<name> is how a session is picked), so the dialog fired on the
        # single most common action in the rack. The frontend also appends
        # ?disableLeaveAlert=true (multi-terminal-layout.ts) so an
        # already-running bridge doesn't need a restart; this is the canonical
        # switch and covers every surface, including plain-browser visits.
        "-t",
        "disableLeaveAlert=true",
    ]
    for origin in framing.unframeable(settings.allowed_origins):
        click.echo(f"tldrack: allowed origin {origin} can call the bridge but never frame its pages (framing.py).", err=True)
    # Which pages are answered: owned by tldrack/page_origins.py — see the note there.
    served = page_origins.served_origins((port, status_port), settings.allowed_origins)
    index_path = None
    if not no_index_patch:
        # Patched index: live font size, the Shift+Enter newline and the pane controls.
        index_path = get_patched_index_path(status_port, framing.framer_origins(served))
        if index_path is not None:
            argv += ["-I", str(index_path)]
    if url_arg_mode:
        argv.append("-a")
    if not read_only:
        # ttyd >= 1.7 is read-only without -W
        argv.append("-W")
    argv += command

    click.echo(f"tldrack: serving http://localhost:{port}  (Ctrl-C to stop)")
    if url_arg_mode:
        click.echo(f"  sessions:          ?arg=<name> attaches-or-creates a tmux session (default: {session})")
        click.echo("                     ?arg=attach:<name> attaches ONLY — never creates one")
    click.echo(f"  attach:            tmux attach -t {session}")
    if index_path is not None:
        click.echo("  patched index:     live font size, Shift+Enter newline, pane controls — disable with --no-index-patch")

    if no_status:
        os.execvp("ttyd", argv)

    control = ShutdownControl(mode="full")
    atexit.register(restart_in_place, control)  # first registered, so last to run: see the note there
    # ttyd's pid isn't known yet (Popen comes after the server so /snapshot is
    # never up without identity); the dict is patched in place right below.
    bridge_info = capture_identity(
        "full", port, status_port, ttyd_pid=None, ttyd_owned=True, supervisor_comms=settings.supervisor_process
    )
    try:
        serve_status(port, status_port, session, start_dir, bridge_info, control, settings)
    except OSError as err:
        click.echo(f"tldrack: status port {status_port} unavailable ({err}) — continuing without status.", err=True)
    else:
        click.echo(
            f"  claude status:     http://127.0.0.1:{status_port}/status  (hooks: --print-hooks · usage bar: --print-statusline)"
        )

    # The terminal port is this process's now; ttyd is behind it on a socket (ttyd_front.py owns why).
    assert socket_dir is not None and socket_path is not None
    atexit.register(shutil.rmtree, socket_dir, ignore_errors=True)
    for orphan_pid, orphan_dir in reap_orphan_ttyds():
        click.echo(f"tldrack: stopped a ttyd left by a bridge that was killed (pid {orphan_pid}).")
        shutil.rmtree(orphan_dir, ignore_errors=True)
    front = ttyd_front.TtydFront(
        port,
        socket_path,
        terminal_host_allowed,
        log=click.echo,
        frame_policy=framing.frame_ancestors(served),
    )
    try:
        front.start()
    except OSError as err:
        click.echo(f"tldrack: terminal port {port} unavailable ({err}).", err=True)
        sys.exit(1)

    # Not execvp: the status thread must share the process with ttyd. Ctrl-C
    # reaches both (same foreground process group); mirror ttyd's exit code —
    # except on POST /shutdown, where a deliberate stop must exit 0.
    ttyd = subprocess.Popen(argv)
    control.ttyd_proc = ttyd
    bridge_info["ttyd"] = {"pid": ttyd.pid, "owned": True}
    stop_ttyd_on_signal(ttyd, socket_dir)
    if control.requested:
        ttyd.terminate()  # /shutdown raced the Popen — don't leave ttyd orphaned
    try:
        code = ttyd.wait()
        sys.exit(0 if control.requested else code)
    except KeyboardInterrupt:
        ttyd.terminate()
        sys.exit(ttyd.wait())


@main.command()
@click.option("--port", default=DEFAULT_PORT, show_default=True, help="ttyd port of the bridge to inspect (env TLDRACK_PORT).")
@click.option(
    "--status-port", default=None, type=int, help="Status listener port (env TLDRACK_STATUS_PORT). [default: --port + 1]"
)
def status(port: int, status_port: int | None) -> None:
    """Show whether a bridge is running, its pid, and who launched it."""
    status_port = resolve_status_port(port, status_port)
    snapshot = fetch_snapshot(status_port)
    if snapshot is None:
        if port_in_use(port):
            pid = listening_pid(port)
            click.echo(
                f"tldrack: no status listener on :{status_port}, but :{port} is taken"
                f" (pid {pid if pid is not None else '?'} — raw ttyd or a pre-status bridge)."
            )
            click.echo("  no identity available — restart it via: tldrack")
        else:
            click.echo(f"tldrack: OFFLINE — nothing listening on :{status_port} (ttyd :{port} also free)")
        sys.exit(1)

    sessions = snapshot.get("sessions") or []
    session_bits = [
        f"{row['session']} (attached)" if row.get("attached") else row["session"]
        for row in sessions
        if isinstance(row, dict) and row.get("live") and row.get("session")
    ]
    bridge = snapshot.get("bridge")
    if not isinstance(bridge, dict):
        click.echo(
            f"tldrack: ONLINE on :{port} / :{status_port} — pre-identity bridge"
            " (no `bridge` info; restart it for pid / launched-by)."
        )
        if session_bits:
            click.echo(f"  sessions:    {' · '.join(session_bits)}")
        return

    launched = bridge.get("launched_by") or {}
    ttyd_info = bridge.get("ttyd") or {}
    ttyd_pid = ttyd_info.get("pid")
    if ttyd_info.get("owned"):
        mode_line = f"{bridge.get('mode')} — owns ttyd (pid {ttyd_pid if ttyd_pid is not None else '?'})"
    else:
        mode_line = f"{bridge.get('mode')} — ttyd pid {ttyd_pid if ttyd_pid is not None else '?'} (not owned)"
    click.echo("tldrack: ONLINE")
    click.echo(f"  pid:         {bridge.get('pid')}  (up {format_uptime(bridge.get('uptime_seconds') or 0)})")
    click.echo(f"  mode:        {mode_line}")
    click.echo(f"  ports:       ttyd :{bridge.get('port')} · status :{bridge.get('status_port')}")
    click.echo(f"  cwd:         {bridge.get('cwd')}")
    click.echo(f"  tty:         {bridge.get('tty') or '(none — headless)'}")
    click.echo(f"  launched by: {launched.get('label') or launched.get('kind') or 'unknown'}")
    if launched.get("kind") == "menubar":
        click.echo(
            "               note: a supervisor app started this bridge and restarts it — quit it or"
            " turn its auto-start off before `tldrack kill`"
        )
    click.echo(f"  sessions:    {' · '.join(session_bits) if session_bits else '(none live)'}")
    click.echo(f"  code:        {describe_freshness(bridge.get('freshness'))}")


def build_ui_if_missing(settings: Settings, say: Callable[[str], None]) -> None:
    """Build `ui/dist` in the checkout when no build is found. Never fatal: the bridge starts
    either way, and `/` says the page is not built (ui_static.py `NOT_BUILT`)."""
    from tldrack import ensure  # noqa: PLC0415 — keeps every other subcommand's import cost

    if ui_static.find_ui_dist(settings.ui_dist) is not None:
        return
    ui_dir = ui_static.checkout_ui_dir()
    commands, why_not = ensure.ui_build_commands(ui_dir, shutil.which("npm"))
    if why_not is not None:
        say(f"tldrack up: the page is not built — {why_not}")
        return
    for command in commands:
        say(f"tldrack up: building the page — {' '.join(command[1:])} (in {ui_dir})")
        try:
            done = subprocess.run(command, cwd=ui_dir, stdout=sys.stderr, stderr=sys.stderr, check=False)
        except OSError as err:
            say(f"tldrack up: the page build could not run ({err}) — starting without it")
            return
        if done.returncode != 0:
            say(f"tldrack up: the page build failed (exit {done.returncode}) — starting without it")
            return
    root = update_mod.checkout_root()
    if root is not None:
        update_mod.stamp_build(root)  # so `/update` knows which source this page is (update.py)


@main.command(name="up")
@click.pass_context
@click.option(
    "--wait-for",
    "wait_for",
    multiple=True,
    metavar="ROUTE",
    help="A route that must answer 200 before `up` succeeds (repeatable), e.g. /plugin/worktree/state.",
)
@click.option("--timeout", default=90.0, show_default=True, help="Seconds to wait for the bridge and every route.")
@click.option("--no-start", is_flag=True, help="Only check: never start a bridge that is down.")
@click.option("--no-build", is_flag=True, help="Do not build the page (ui/dist) when it is missing.")
@click.option(
    "--open/--no-open",
    "open_page",
    default=None,
    help="Open the rack in a browser. [default: only when this run started the bridge, at a terminal]",
)
@click.option(
    "--start-dir",
    default=DEFAULT_START_DIR,
    show_default=True,
    help="Directory new sessions start in when this run starts the bridge (env TLDRACK_START_DIR).",
)
@click.option("--port", default=DEFAULT_PORT, show_default=True, help="ttyd port of the bridge (env TLDRACK_PORT).")
@click.option(
    "--status-port", default=None, type=int, help="Status listener port (env TLDRACK_STATUS_PORT). [default: --port + 1]"
)
def up(
    ctx: click.Context,
    wait_for: tuple[str, ...],
    timeout: float,
    no_start: bool,
    no_build: bool,
    open_page: bool | None,
    start_dir: str,
    port: int,
    status_port: int | None,
) -> None:
    """Start the rack: tmux, ttyd and the bridge, the page built when it is missing. Run again any
    time: a bridge that is up is left alone, and this only waits for its routes (ensure.py)."""
    import webbrowser  # noqa: PLC0415
    from tldrack import ensure  # noqa: PLC0415 — keeps every other subcommand's import cost

    settings: Settings = ctx.obj
    status_port = resolve_status_port(port, status_port)
    log_path = paths.state_dir() / ensure.bridge_log_name(status_port)
    io = ensure.MachineIO(
        port=port, status_port=status_port, start_dir=start_dir, log_path=log_path, supervisor_url=settings.supervisor_url
    )

    def say(text: str) -> None:
        click.echo(text, err=True)

    # Only on the way to starting one: an agent's routine `up` against a live bridge stays fast.
    if not no_start and not no_build and io.get("/snapshot", 2.0) is None and io.listener() is None:
        build_ui_if_missing(settings, say)
    progress = ensure.Progress(lambda text: (sys.stderr.write(text), sys.stderr.flush()), sys.stderr.isatty())
    result = ensure.run_up(
        io,
        progress,
        wait_for=wait_for or ensure.DEFAULT_WAIT_FOR,
        timeout=timeout,
        start=not no_start,
        status_port=status_port,
        log_path=str(log_path),
        attach=f"tmux -L {ensure.bridge_socket(status_port)} attach",
    )
    if result.code == 0:
        url = f"http://127.0.0.1:{status_port}/"
        say(f"tldrack up: the rack is at {url}")
        # An agent's or a script's `up` must never raise a browser tab: only a person at a
        # terminal who just started the rack gets one, unless a flag says otherwise.
        if open_page if open_page is not None else (result.started and sys.stderr.isatty() and sys.stdin.isatty()):
            webbrowser.open(url)
    sys.exit(result.code)


def port_holder(port: int) -> tuple[int, str] | None:
    """`(pid, command)` of the listener on `port`, or None when it is free."""
    pid = listening_pid(port)
    if pid is None:
        return (0, "?") if port_in_use(port) else None
    from tldrack.ensure import process_command

    return pid, process_command(pid)


@main.command(name="doctor")
@click.option("--port", default=DEFAULT_PORT, show_default=True, help="ttyd port of the bridge (env TLDRACK_PORT).")
@click.option(
    "--status-port", default=None, type=int, help="Status listener port (env TLDRACK_STATUS_PORT). [default: --port + 1]"
)
@click.option("--json", "as_json", is_flag=True, help="Print the checks as JSON (what the rack's Settings page reads).")
def doctor_command(port: int, status_port: int | None, as_json: bool) -> None:
    """Check this machine: tmux, ttyd, node, uv, an agent CLI, the hooks, the ports, the directories,
    and which optional parts are on. Changes nothing. Exit 1 when something stops the rack starting."""
    status_port = resolve_status_port(port, status_port)
    facts = doctor_facts(port, status_port, fetch_snapshot(status_port), worktree_repos=fetch_worktree_repos(status_port))
    sections = doctor_mod.run_checks(facts)
    code, closing = doctor_mod.verdict(sections)
    if as_json:
        click.echo(json.dumps(doctor_mod.wire(sections), indent=2))
        sys.exit(code)
    for title, checks in sections:
        click.echo(f"{title}")
        for check in checks:
            click.echo(check.line())
    click.echo(f"\ntldrack doctor: {closing}")
    sys.exit(code)


def fetch_worktree_repos(status_port: int, timeout: float = 2.0) -> tuple[str, ...] | None:
    """The running bridge's worktree plugin's served repositories (doctor.py `served_worktree_repos`), or
    None when no bridge or no plugin answers."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{status_port}/plugin/worktree/repos", timeout=timeout) as resp:
            return doctor_mod.served_worktree_repos(json.loads(resp.read()))
    except (OSError, ValueError):
        return None


def doctor_facts(
    port: int,
    status_port: int,
    snapshot: dict | None,
    features: FeatureSwitches | None = None,
    worktree_repos: tuple[str, ...] | None = None,
) -> doctor_mod.Facts:
    """Everything `doctor` reads from this machine (doctor.py `Facts`), for the command and for
    `GET /doctor`. `snapshot` is the running bridge's, or None when none answers; `features` is the
    running bridge's store, or None to read the file. Raises nothing a broken config file causes:
    each becomes the check that names it."""
    try:
        settings: Settings | None = load_settings()
        parts: Mapping[str, bool] | str = settings.enabled()
        standing_seeds(settings.standing_missions)
    except (paths.PathsError, SettingsError, MissionError) as exc:
        settings, parts = None, str(exc)
    described = paths.describe()
    profiles: list[tuple[str, str, bool, bool | None]] = []
    notify_on, mode = False, next_step_mod.DEFAULT_MODE
    claude_cli: str | None = None
    if "error" not in described:
        try:
            registry = load_profiles(log=lambda _message: None)
            claude_cli = claude_client(registry)
            profiles = [
                (
                    pid,
                    registry.get(pid).kind,
                    registry.cli_path(pid) is not None,
                    registry.hooks_ok(registry.get(pid), status_port, HOOK_EVENTS_BY_KIND),
                )
                for pid in registry.ids()
            ]
        except (OSError, ValueError) as exc:
            parts = parts if isinstance(parts, str) else f"profiles: {exc}"
        notify_on = NotifyConfigStore(resolve_notify_path()).get().topic is not None
        mode = next_step_mod.stored_mode(next_step_mod.resolve_state_path())
    source = plugin_sources.resolve_plugin_source(os.environ, plugins_config_path()) if "error" not in described else None
    review_login = review_login_state() if "error" not in described else None
    switches: FeatureSwitches | None = features
    if switches is None and source is not None:
        # No bridge handed its store over: read the file, and offer the same plugins a start would.
        switches = FeatureSwitches(plugins=(path.name for path in source.dirs))
    tools = doctor_mod.find_tools()
    reviews_on = switches is not None and switches.on(ADVERSARIAL_REVIEW)
    auto_reviews_on = switches is not None and all(map(switches.on, (AUTO_REVIEWS, *REVIEW_AUTO_NEEDS)))
    lessons_on = switches is not None and switches.on(LEAD_LESSONS)
    checkout = update_mod.checkout_root()
    behind = None if checkout is None else tuple(str(package) for package in locked_deps.drift(checkout) if package.behind)
    return doctor_mod.Facts(
        tools=tools,
        paths=described,
        settings=parts,
        profiles=profiles,
        ports={port: port_holder(port), status_port: port_holder(status_port)},
        status_port=status_port,
        snapshot=snapshot,
        ui_dist=ui_static.find_ui_dist(settings.ui_dist if settings is not None else None),
        packages_behind=behind,
        notify_on=notify_on,
        next_step_mode=mode,
        plugin_source=source.describe() if source is not None else None,
        plugin_settings=tuple(settings.plugins) if settings is not None else (),
        features_off=tuple(switches.off_keys()) if switches is not None else (),
        features_error=switches.error if switches is not None else None,
        worktree_repos=worktree_repos,
        node_version=node_version(tools.get("node")),
        script_runner_on=switches is not None and switches.on(SCRIPT_RUNNER),
        reviews_on=reviews_on,
        auto_reviews_on=auto_reviews_on,
        lessons_on=lessons_on,
        review_login=review_login,
        # Asking the client starts it, so it is asked only where something may use it.
        review_client=installed_client(claude_cli) if reviews_on or review_login not in (None, "none") else None,
    )


@main.command()
@click.option("--init", "init", is_flag=True, help="Generate a strong random ntfy topic and write it to the config file.")
@click.option("--test", "send_test", is_flag=True, help="Publish a test notification through the running bridge.")
@click.option("--port", default=DEFAULT_PORT, show_default=True, help="ttyd port of the bridge (env TLDRACK_PORT).")
@click.option(
    "--status-port", default=None, type=int, help="Status listener port (env TLDRACK_STATUS_PORT). [default: --port + 1]"
)
def notify(init: bool, send_test: bool, port: int, status_port: int | None) -> None:
    """Set up or check the phone push for blocked agents (see CLAUDE.md § /notify).

    `--init` exists because the bridge REFUSES a topic under 24 characters, and
    a refusal without a way to comply is just an obstacle. On hosted ntfy.sh the
    topic name is the only secret protecting the channel, so it has to be
    generated rather than typed.
    """
    path = resolve_notify_path()
    store = NotifyConfigStore(path)

    if init:
        config = store.set_topic(generate_topic())
        click.echo(f"tldrack: wrote a new ntfy topic to {path}")
        click.echo("")
        click.echo("  Subscribe on your phone (ntfy app → + → 'Subscribe to topic'):")
        click.echo(f"    {config.topic}")
        click.echo("")
        click.echo("  TREAT THIS LIKE A PASSWORD. Hosted ntfy.sh has no access control:")
        click.echo("  anyone who knows the topic can read your alerts AND publish to them.")
        click.echo("  An alert says a session's name and how long it waited, not your prompt or an agent's message.")
        click.echo("  With the session namer on, that name is one to three words taken from your first prompt.")
        click.echo("")
        click.echo("  Restart the bridge to pick it up.")
        return

    if send_test:
        status_port = resolve_status_port(port, status_port)
        try:
            request = urllib.request.Request(f"http://127.0.0.1:{status_port}/notify/test", method="POST")
            with urllib.request.urlopen(request, timeout=5) as response:
                answer = json.loads(response.read())
        except (urllib.error.URLError, OSError, ValueError) as err:
            click.echo(f"tldrack: no bridge answering on :{status_port} ({err})")
            sys.exit(1)
        if answer.get("sent"):
            click.echo("tldrack: test notification sent — check your phone.")
        else:
            click.echo("tldrack: the bridge accepted the request but ntfy did not take the message.")
            click.echo("  Check the bridge console for the reason (bad topic, rate limit, or no network).")
            sys.exit(1)
        return

    config = store.get()
    if not config.configured:
        click.echo(f"tldrack: phone notifications are OFF — no topic in {path}")
        click.echo("  set one up with: tldrack notify --init")
        return
    click.echo(f"tldrack: phone notifications {'ON' if config.enabled else 'OFF (topic set, toggle disabled)'}")
    click.echo(f"  config: {path}")
    click.echo(f"  server: {config.server}")
    click.echo(
        f"  budget: {NOTIFY_DAILY_BUDGET}/day · {int(NOTIFY_GRACE_SECONDS)}s grace · silent while a rack page is on screen"
    )


#: A `[hooks]` table in Codex's config.toml beside a hooks.json makes Codex load
#: both and warn; the install says so rather than writing a second copy blind.
CODEX_TOML_HOOKS_RE = re.compile(r"^\s*\[\[?hooks[.\]]", re.MULTILINE)


def _mark(value: bool | None) -> str:
    return "–" if value is None else ("✓" if value else "✗")


@main.command(name="permissions")
@click.option("--days", default=7.0, show_default=True, help="How far back to count.")
@click.option("--top", default=15, show_default=True, help="How many patterns to list.")
def permissions_command(days: float, top: int) -> None:
    """The shadow permission ledger as one screen: every prompt an agent raised,
    by pattern, and what the human did (permission_ledger.py). Reads the file,
    so it needs no running bridge."""
    path = resolve_permissions_path()
    stats = PermissionLedger(path).stats(time.time() - days * 86400)
    rate = f"{stats['approve_rate'] * 100:.0f}%" if stats["approve_rate"] is not None else "—"
    wait = f"{stats['median_wait_s']:.0f}s" if stats["median_wait_s"] is not None else "—"
    click.echo(f"permission ledger · last {days:g}d · {path}")
    click.echo(
        f"  {stats['requests']} prompts · {stats['approved']} approved · {stats['denied']} denied · "
        f"{stats['not_run']} not run · {stats['unknown']} unknown · {stats['pending']} pending"
    )
    click.echo(f"  human approve rate {rate} · median wait {wait}")
    if stats["patterns"]:
        click.echo(f"\n  {'pattern':<34} {'n':>4} {'ok':>4} {'no':>4} {'rate':>5}")
        for bucket in stats["patterns"][:top]:
            share = f"{bucket['approve_rate'] * 100:.0f}%" if bucket["approve_rate"] is not None else "—"
            click.echo(
                f"  {bucket['pattern'][:34]:<34} {bucket['requests']:>4} {bucket['approved']:>4} {bucket['denied']:>4} {share:>5}"
            )


@main.command(name="next-step")
@click.option("--days", default=7.0, show_default=True, help="How far back to count.")
@click.option(
    "--mode",
    type=click.Choice(next_step_mod.MODES),
    default=None,
    help="Switch the running bridge's suggester (the AGENT RACK › NEXT STEP row's switch).",
)
@click.option("--port", default=DEFAULT_PORT, show_default=True, help="ttyd port of the bridge (env TLDRACK_PORT).")
@click.option(
    "--status-port", default=None, type=int, help="Status listener port (env TLDRACK_STATUS_PORT). [default: --port + 1]"
)
def next_step_command(days: float, mode: str | None, port: int, status_port: int | None) -> None:
    """The suggested next step's week (next_step.py): how often the operator took a suggestion, by
    [Do it] or by hand. Reads the log file, so the counts need no running bridge; `--mode` does."""
    if mode is not None:
        status_port = resolve_status_port(port, status_port)
        request = urllib.request.Request(
            f"http://127.0.0.1:{status_port}/next-step/settings",
            method="POST",
            data=json.dumps({"mode": mode}).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                answer = json.loads(response.read())
        except (urllib.error.URLError, OSError, ValueError) as err:
            raise click.ClickException(f"no bridge answering on :{status_port} ({err})") from err
        click.echo(f"next step · mode {answer.get('mode')}{'' if answer.get('changed') else ' (unchanged)'}")
    log = next_step_mod.NextStepLog()
    stats = next_step_mod.summarize(log.read(time.time() - days * 86400))
    rate = f"{stats['take_rate'] * 100:.0f}%" if stats["take_rate"] is not None else "—"
    out = stats["outcomes"]
    click.echo(f"next step · last {days:g}d · {log.path}")
    click.echo(f"  {stats['suggested']} suggested · {stats['none']} none · took {stats['took']}/{stats['resolved']} ({rate})")
    click.echo(
        f"  clicked {out['clicked']} · taken by hand {out['taken']} · dismissed {out['dismissed']} · "
        f"other {out['other']} · ignored {out['ignored']} · shown {out['shown']}"
    )
    if stats["by_action"]:
        click.echo("  by action: " + " · ".join(f"{k} {v}" for k, v in sorted(stats["by_action"].items())))
    if stats["rejected"]:
        click.echo("  rejected: " + " · ".join(f"{k} {v}" for k, v in sorted(stats["rejected"].items())))


@main.group(name="decisions")
def decisions_group() -> None:
    """The decision ledger (decisions.py): the operator's answers, the canon a judge learns from."""


@decisions_group.command(name="import")
@click.option(
    "--root", default=".", show_default=True, help="Project whose documents to scan for `Decision (user, YYYY-MM-DD): …` lines."
)
@click.pass_context
def decisions_import(ctx: click.Context, root: str) -> None:
    """Append every operator decision written in the project's documents to the ledger, once each.
    Which documents: the globs under `decision_docs` in settings.json (none by default)."""
    globs = ctx.find_root().obj.decision_docs
    if not globs:
        raise click.ClickException(
            'no documents to read: list globs under "decision_docs" in '
            f'{paths.config_file("settings.json")}, e.g. ["docs/**/*.md"]'
        )
    ledger = DecisionLedger(decisions_dir())
    docs = doc_files(Path(root), globs)
    added = ledger.import_docs(docs)
    click.echo(f"decisions · {added} new from {len(docs)} docs → {ledger.path()}")


@decisions_group.command(name="status")
def decisions_status() -> None:
    """Counts, the shadow judge's agreement, and the newest answers. Reads the file; no bridge needed."""
    summary = DecisionLedger(decisions_dir()).summary()
    rate = f"{summary['agreement'] * 100:.0f}%" if summary["agreement"] is not None else "—"
    click.echo(
        f"{summary['decisions']} decisions ({summary['from_agents']} from agents, {summary['from_docs']} from docs)"
        f" · judge agreed {summary['agreed']}/{summary['judged']} ({rate})"
    )
    for row in summary["recent"]:
        click.echo(f"  {row['session'] or '?':<16} {str(row['question'])[:60]:<60} → {row['answer']}")


main.add_command(inspect_command)
main.add_command(instruction_context.context_command)
main.add_command(replay_command)
main.add_command(mission_group)
main.add_command(memory_group)
main.add_command(turn_group)
main.add_command(tell_command)
main.add_command(map_group)
main.add_command(code_group)
main.add_command(settings_group)
main.add_command(playbook_group)
main.add_command(review_group)
main.add_command(plan_group)
main.add_command(repo_group)
main.add_command(lead_group)
main.add_command(lesson_group)
main.add_command(fix_group)
main.add_command(ledger_group)
main.add_command(script_run_command)


def install_hooks_for(registry: ProfileRegistry, install_id: str, status_port: int) -> bool:
    """Merge this bridge's relay into one profile's hooks file and say what happened. The one
    install behind `profiles --install-hooks ID` and `hooks --install`. False when it could not."""
    profile = registry.get(install_id)
    if profile is None:
        click.echo(f"tldrack: no profile '{install_id}' — one of: {', '.join(registry.ids())}", err=True)
        return False
    if profile.kind == "shell":
        click.echo(f"tldrack: '{install_id}' is a plain shell — it has no hooks to install.", err=True)
        return False
    events = HOOK_EVENTS_BY_KIND[profile.kind]
    if profile.kind == "claude" and not running_bridge_takes_http_hooks(status_port):
        click.echo(
            "tldrack: the running bridge predates http hook relays — restart it first "
            "(tldrack kill && tldrack up), then run this again. Its events would land on the wrong row.",
            err=True,
        )
        return False
    try:
        path, changed, backup, notes = install_profile_hooks(profile, status_port)
    except (ValueError, OSError) as err:
        click.echo(f"tldrack: could not install hooks for '{install_id}': {err}", err=True)
        return False
    if changed:
        click.echo(f"tldrack: relayed {len(events)} hook events for '{install_id}' → {path}")
        if backup is not None:
            click.echo(f"  backup:  {backup}")
    else:
        click.echo(f"tldrack: '{install_id}' already relays to :{status_port} — {path} unchanged")
    for note in notes:
        click.echo(f"  note:    {note}")
    if profile.kind == "codex":
        toml = Path(profile.config_dir or "") / "config.toml"
        try:
            if CODEX_TOML_HOOKS_RE.search(toml.read_text()):
                click.echo(f"  WARNING: {toml} also has a [hooks] table — Codex loads both and warns.")
        except OSError:
            pass
        # Codex runs no non-managed hook until it has been reviewed, and
        # re-asks whenever the file's hash changes.
        click.echo("  next:    start Codex once and trust the new hooks (/hooks) — Codex runs none until reviewed.")
    return True


@main.command(name="profiles")
@click.option("--routing", is_flag=True, help="Show live plan limits, load and AUTO order as a coordinator sees them.")
@click.option(
    "--install-hooks",
    "install_id",
    default=None,
    metavar="ID",
    help="Merge this bridge's status relay into profile ID's hooks file (backed up first).",
)
@click.option("--port", default=DEFAULT_PORT, show_default=True, help="ttyd port of the bridge (env TLDRACK_PORT).")
@click.option(
    "--status-port", default=None, type=int, help="Status listener port (env TLDRACK_STATUS_PORT). [default: --port + 1]"
)
def profiles_command(install_id: str | None, port: int, status_port: int | None, routing: bool) -> None:
    """List the launch profiles `+ NEW` / `+ WORKTREE` can start (profiles.py).

    Each line says whether the CLI is installed, whether that account's hooks
    relay to this bridge, and (Claude) whether it is signed in. A profile with
    `hooks ✗` still spawns, but its rack row never leaves "unknown" — that is
    what `--install-hooks` fixes.
    """
    status_port = resolve_status_port(port, status_port)
    if routing:
        if install_id is not None:
            raise click.UsageError("Choose --routing or --install-hooks")
        snapshot = fetch_snapshot(status_port)
        if snapshot is None:
            raise click.ClickException("No live rack. Run tldrack up to see routing.")
        click.echo("\n".join(account_lines(snapshot, time.time())) or "No available agent profiles")
        return
    registry = load_profiles(log=lambda message: click.echo(message, err=True))

    if install_id is not None:
        sys.exit(0 if install_hooks_for(registry, install_id, status_port) else 1)

    click.echo(f"tldrack: {len(registry.ids())} launch profiles ({registry.source}: {resolve_profiles_path()})")
    missing = []
    auth_by_id = {pid: (registry.auth_info(pid) or {}).get("signed_in") for pid in registry.ids()}
    for account in registry.summary(status_port, HOOK_EVENTS_BY_KIND):
        profile_id = account["id"]
        profile = registry.get(profile_id)
        hooks = account["hooks_ok"]
        auth = auth_by_id[profile_id]
        plan = f"  {account['subscription']}" if account["subscription"] else ""
        if account["five_hour_limit"] is False:
            plan += "  no 5h cap"
        marker = "*" if profile_id == registry.default_id else " "
        # Only where it differs: the AUTO weight (launch_pick.py) of a smaller plan.
        capacity = f"  ×{account['capacity']:g}" if account["capacity"] != 1.0 else ""
        click.echo(
            f" {marker} {profile_id:<18} {profile.label:<10} {profile.kind:<11}"
            f" cli {_mark(account['cli_found'])}  hooks {_mark(hooks)}  auth {_mark(auth)}"
            f"  {profile.config_dir or ''}{plan}{capacity}"
        )
        if hooks is False:
            missing.append(profile_id)
    for profile_id in missing:
        click.echo(f"  → tldrack profiles --install-hooks {profile_id}")


@main.command(name="hooks")
@click.option(
    "--install", is_flag=True, help="Merge the relay into every launch profile that lacks it (each file is backed up first)."
)
@click.option("--profile", "profile_id", default=None, metavar="ID", help="With --install: only this profile.")
@click.option("--port", default=DEFAULT_PORT, show_default=True, help="ttyd port of the bridge (env TLDRACK_PORT).")
@click.option(
    "--status-port", default=None, type=int, help="Status listener port (env TLDRACK_STATUS_PORT). [default: --port + 1]"
)
def hooks_command(install: bool, profile_id: str | None, port: int, status_port: int | None) -> None:
    """The agent hooks that report each session's state to the rack.

    With no flag: print the Claude Code hooks JSON, to merge by hand (the same text as
    `--print-hooks`). With `--install`: do the merge for every launch profile whose CLI is
    installed and whose hooks do not relay to this bridge yet. A profile already set is left alone.
    """
    status_port = resolve_status_port(port, status_port)
    if not install:
        click.echo(json.dumps(build_hooks_settings(status_port), indent=2))
        return
    registry = load_profiles(log=lambda message: click.echo(message, err=True))
    if profile_id is not None:
        sys.exit(0 if install_hooks_for(registry, profile_id, status_port) else 1)
    wanted = [
        pid
        for pid in registry.ids()
        if registry.hooks_ok(registry.get(pid), status_port, HOOK_EVENTS_BY_KIND) is False and registry.cli_path(pid) is not None
    ]
    if not wanted:
        click.echo(f"tldrack: every installed agent CLI already relays to :{status_port} — nothing to install")
        return
    results = [install_hooks_for(registry, pid, status_port) for pid in wanted]
    sys.exit(0 if all(results) else 1)


@main.command()
@click.option("--port", default=DEFAULT_PORT, show_default=True, help="ttyd port of the bridge to kill (env TLDRACK_PORT).")
@click.option(
    "--status-port", default=None, type=int, help="Status listener port (env TLDRACK_STATUS_PORT). [default: --port + 1]"
)
@click.option(
    "--with-tmux", is_flag=True, help="Also kill the live tmux session(s) the bridge reported (default: leave tmux running)."
)
def kill(port: int, status_port: int | None, with_tmux: bool) -> None:
    """Stop the running bridge (ttyd + status listener). tmux survives by default."""
    status_port = resolve_status_port(port, status_port)
    snapshot = fetch_snapshot(status_port)

    if snapshot is not None:
        bridge = snapshot.get("bridge") if isinstance(snapshot.get("bridge"), dict) else None
        launched = (bridge or {}).get("launched_by") or {}
        if launched.get("kind") == "menubar":
            click.echo(
                "tldrack: WARNING — this bridge was started by a supervisor app, which"
                " restarts it. Quit it or turn its auto-start off, or it will come right back."
            )
        pid = (bridge or {}).get("pid")
        who = f" (launched via {launched['kind']})" if launched.get("kind") else ""
        click.echo(f"tldrack: shutting down{f' pid {pid}' if pid is not None else ''}{who}…")
        if post_shutdown(status_port) is None:
            click.echo("tldrack: POST /shutdown failed — falling back to SIGTERM.", err=True)
            # The port's listener is the bridge itself now; its ttyd is the pid it reported.
            ttyd_pid = ((bridge or {}).get("ttyd") or {}).get("pid")
            if not terminate_if_ttyd(ttyd_pid if isinstance(ttyd_pid, int) else listening_pid(port)):
                click.echo(
                    f"tldrack: couldn't stop the listener on :{port} — inspect it with: lsof -nP -iTCP:{port} -sTCP:LISTEN",
                    err=True,
                )
                sys.exit(1)
    elif port_in_use(port):
        # Raw ttyd or a pre-status bridge: no HTTP shutdown — SIGTERM a verified ttyd.
        pid = listening_pid(port)
        click.echo(f"tldrack: no status listener on :{status_port}; found listener pid {pid} on :{port}.")
        if not terminate_if_ttyd(pid):
            click.echo(
                f"tldrack: pid {pid} is not a ttyd process — refusing to kill it."
                f" Inspect it with: lsof -nP -iTCP:{port} -sTCP:LISTEN",
                err=True,
            )
            sys.exit(1)
        click.echo(f"  sent SIGTERM to ttyd (pid {pid})")
    else:
        click.echo(f"tldrack: nothing running on :{port} or :{status_port}.")
        sys.exit(1)

    for _ in range(10):  # ports can take a moment to free after the shutdown
        if not port_in_use(port) and not port_in_use(status_port):
            break
        time.sleep(0.5)
    ttyd_state = "stopped" if not port_in_use(port) else "STILL LISTENING"
    status_state = "stopped" if not port_in_use(status_port) else "STILL LISTENING"
    click.echo(f"  ttyd :{port} {ttyd_state} · status :{status_port} {status_state}")

    live_sessions = [
        row["session"]
        for row in (snapshot or {}).get("sessions") or []
        if isinstance(row, dict) and row.get("live") and row.get("session")
    ]
    if not with_tmux:
        if live_sessions:
            click.echo(f"  tmux sessions left running: {', '.join(live_sessions)}   (re-run with --with-tmux to kill them)")
        return
    # Only sessions the pre-kill snapshot listed as live (exactly the rack the
    # page shows) — never `tmux kill-server`, which would take unrelated sessions.
    targets = live_sessions or [DEFAULT_SESSION]
    for name in targets:
        result = subprocess.run(["tmux", "kill-session", "-t", name], capture_output=True, text=True, check=False)
        click.echo(f"  tmux kill-session {name}: {'ok' if result.returncode == 0 else (result.stderr.strip() or 'failed')}")


@main.command(
    name="laya", add_help_option=False, context_settings={"ignore_unknown_options": True, "allow_interspersed_args": False}
)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
def laya_command(args: tuple[str, ...]) -> None:
    """Laya's own CLI (`tldrack laya install`, `tldrack laya status`, `tldrack laya --help`): every word
    after `laya` goes to the checkout's plugins/laya/cli.py, run with this interpreter."""
    cli = plugin_sources.checkout_plugins_dir() / "laya" / "cli.py"
    if not cli.is_file():
        click.echo(f"tldrack laya: {cli} is not here: Laya's CLI runs from a checkout of tldrack", err=True)
        sys.exit(1)
    try:
        sys.exit(subprocess.run([sys.executable, str(cli), *args], check=False).returncode)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
