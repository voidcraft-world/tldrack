"""Upstream drift: one real turn of the installed agent CLI, inside a sealed rack, read back the way
the bridge reads it. A CLI that renames a hook event, retypes a payload key or adds one the rack has
never seen is caught here, on this Mac, before a row on the operator's page quietly stops changing.

    python3 scripts/drift.py --cli claude      # one short turn ("reply with the word ok"); exit 1 on DRIFT
    python3 scripts/drift.py --cli codex       # the same for Codex (§ THE CODEX SEAL)
    python3 scripts/drift.py --versions        # what each CLI answers to --version; spends nothing

It runs on this Mac only: it needs a logged-in CLI, and no login ever leaves this machine. Each run
spends one short turn of the operator's usage.

WHAT IT CHECKS (`check`, pure). The sealed rack's `/activity` shows the drift row go busy, then free;
its `/snapshot` row has `model` set and `usage` above zero; the transcript the hooks named parses
(`transcript.scan_lines`) to that same model; every hook that arrived carries the event name it was
registered under, and that name is one the bridge relays (`HOOK_EVENTS_BY_KIND`); every event a plain
turn always fires arrived (a renamed event shows up as a missing one: the CLI only calls the names a
settings file lists); and every top-level payload key is one a bridge parser reads, with the type it
reads, or one of `KNOWN_EXTRAS`; and the CLI sent every relay it was given (`skipped_relays`). Anything
else is a DRIFT line, printed with the CLI's version. A drift another step fixes is `KNOWN_DRIFT`.

THE SEAL FOR A REAL TURN, the hard part. The operator's own Claude settings already hold hooks that
post to the LIVE bridge, and a turn that fired them would paint a live row. Four layers keep the turn
on the sealed rack, each enough alone for the case it covers:

1. `--setting-sources ''`: the CLI loads no user, project or local settings file, so neither the live
   relays nor the plugins those settings enable are loaded. `--settings <file>` then supplies the only
   hooks: the bridge's own relay, in the form Claude runs for each event (`main.claude_relay_entry`),
   aimed at the SEALED status port with the session named in it, and a recorder (`record`) that keeps
   key names and value types only.
   A managed settings file that names hooks would still load, so `preflight` refuses to start then.
2. No tmux identity: the CLI runs with `TMUX` and `TMUX_PANE` unset (`turn_env`). A live relay that
   somehow fired anyway would send an empty pane header, which the live bridge answers `ignored`
   (curl relays skip outright outside tmux: `main.hook_command`). And Claude's session index then
   carries no `tmux` pane for the live state arbiter to join: the sealed server's first pane is `%0`,
   an id the live server holds too.
3. The account is the default one: `CLAUDE_CONFIG_DIR` is unset, because a bridge started by `up`
   sheds that variable (`ensure.clean_env`) and so allowlists transcripts under the default config
   dir only (`transcript._transcript_roots`). Nothing is copied: the CLI reads its own login where it
   always does, and nothing else of the caller's environment rides along (`turn_env`).
4. An audit after the fact (`audit_debug_log`): the CLI writes a debug log to the sealed root, and a
   hook it ran that was not ours, a plugin hook it registered, or any mention of the live status port
   there is a LEAK and fails the run. The live rack's session names are read before and after too.

The session runs on the sealed tmux server, so the row is one the sealed bridge lists. The relay names
its session in the URL instead of resolving a pane (layer 2), which is how the curl relay has always
spoken to `/hook`; what drifts upstream is the CLI's payload, and that arrives unchanged.

THE CODEX SEAL. Codex reads hooks from every config layer: `$CODEX_HOME/hooks.json` (the live relays)
and the `[hooks]` table of each layer's TOML, the session's `-c` flags included. `--ignore-user-config`
empties the user layer's TOML but keeps its `hooks.json`, and another `CODEX_HOME` would need a copy of
the login, so neither is the seal. What is: the turn runs in a `codex app-server` this script starts
on stdio (`codex_turn`), never `codex exec` (which may hand the turn to Codex's shared, auto-started
daemon, whose hooks run in ITS environment: profiles.py `build_inner` owns that), and that server
starts with `-c` flags alone (`codex_seal_flags`), measured on codex-cli 0.173.0 with no turn spent:

1. Our hooks, the bridge's curl relay (`main.hook_command`, named session) and the recorder, as
   `-c hooks.<Event>=…`, trusted for this run only by `-c hooks.state` naming their own hash; every
   other hook the server lists is switched off in the same table (`enabled = false`). Codex's
   `notify` program, its MCP servers, plugins and apps are switched off too. No file is written.
2. No tmux identity and no `CODEX_HOME`, as for Claude (`turn_env`); a live relay that fired anyway
   would find no `$TMUX` and skip (`main.hook_command`).
3. Audited BEFORE the turn: the server is asked what it would run (`hooks/list`, before and after the
   thread starts, and `config/read`), and any enabled hook that is not ours, any `notify` or MCP
   server, refuses the turn before a token is spent (`audit_codex_hooks`, `audit_codex_config`).
4. Audited AFTER: every hook run the server reported (`hook/completed`) must come from the session
   flags, none at all is a leak, and so is an event our recorder saw with no run reported, save the
   ones Codex runs after its last report (`CODEX_UNREPORTED_EVENTS`, `audit_codex_runs`); the
   server's stderr must not name the live status port; the live rack's session names are compared
   as for Claude.

The two servers that start no thread, the one that only lists and the one that deletes afterwards,
start with the live hooks still on. Neither may report a hook run or send a request
(`audit_quiet_server`): the listing one's leak refuses the run before the sealed one starts (exit
2, no turn spent), the deleting one's is a LEAK line.

The thread is deleted afterwards through the same sealed server (`forget_codex_turn`); its rollout
under `~/.codex/sessions` is what the Codex half of `check` reads, with the bridge's own readers
(`codex_rollout.read_codex_records`, `ledger.codex_fold.fold_codex`, `codex_closing.fold_codex_turn`):
every record is one they read (`ROLLOUT_READ`) or a known extra (`ROLLOUT_EXTRAS`), and the fold
finds the thread, its model, its tokens, one prompt, a closing reply and the request that opened the turn.

WHAT IS KEPT. Nothing of the turn but key names and value types (`shape`). The CLI's output and debug
log stay in the sealed root, which is removed after a clean run; the transcript and the per-session
directories the CLI wrote under its config dir are removed by `forget_turn`, by the session id this
script chose (a Codex thread and its rollout by `forget_codex_turn`, by the thread's id). The turn
always runs in one fixed folder (`WORK_DIR_NAME`): a CLI that keeps a line per working directory in
its own `.claude.json` then has one line to reuse, never one more per run.

WHAT CODEX LEAVES, which this script does not remove: a Codex run lists the Codex home's file names
and sizes before and after (`home_files`, nothing opened) and prints what changed. Measured on
codex-cli 0.173.0, with other Codex sessions running on the machine: no history line
(`history.jsonl` unchanged), no login refresh (`auth.json` unchanged), and no rollout of the turn;
but Codex wrote its own databases (`state_5`, `thread_history_1` and `logs_2` sqlite files and
their WAL files, a new empty `memories_1.sqlite-wal`) and its `models_cache.json`, and removed a
stale folder of its own under `tmp/`. What those rows hold was not read: the thread is deleted
through Codex itself (`thread/delete`) so its state rows go the way Codex removes them, and its log
rows (the app-server's own trace) stay until Codex rotates them.

THE LEDGER NEVER SEES THE TURN. The live bridge's ledger ingest (`bridge/tldrack/ledger/scheduler.py`,
every 15 minutes, or at once on INGEST NOW) walks every `~/.claude*/projects/` and `~/.codex/sessions/`,
and what it archives it keeps after the file is gone. It leaves alone every file born less than its
`SETTLE_SECONDS` ago (`ledger/ingest.py` § A NEW FILE), so a file that is created and removed inside
that window is never read. This script holds its side of that by construction: every deadline it
waits on, from just before the turn (so before any of its files is born) to their removal, sums under
`TURN_BUDGET_SECONDS`, and a run refuses before the rack starts when that budget does not fit inside the
ingest's settle time, or when the ingest reads no birth time on this machine and so holds nothing
back (`settle_refusal`). The files are removed after the sealed rack has stopped, so the
CLI that wrote them is gone and cannot write them again. And the clock is read once more at removal: a
run that outlived the settle time anyway (a machine that slept mid-turn) is a LEAK line
(`outlived_settle`). Nothing here pauses, stops or reconfigures the live rack.

The module's top is stdlib only: the recorder runs as `python3 -I` from the CLI's hook, the Codex
driver (`codex_turn`) the same way in the drift pane, and the tests import `check` with no project
installed. Everything that needs the bridge imports it where it is used; run from a plain `python3`,
`main` re-runs itself under the bridge's environment (`uv run`).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
BRIDGE = ROOT / "bridge"

KINDS = ("claude", "codex")
PROMPT = "reply with the word ok"
TURN_TIMEOUT_SECONDS = 180.0
#: The longest a turn's files can stand under the CLI's config dir, from just before `run_turn` to their
#: removal (§ THE LEDGER NEVER SEES THE TURN): the version probe (30 s) and the session's start (15 s), the
#: turn's own deadline with the Codex driver's servers (`run_turn`), the read-back's two requests (10 s
#: each), the sealed rack's stop (`tldrack kill`'s 60 s, then dev_rack's `PORT_FREE_SECONDS`) and the
#: Codex delete server's request and exit. About 510 s for Codex; the rest is room.
TURN_BUDGET_SECONDS = 600.0
#: The live rack's status port (dev_rack.py `LIVE_PORTS` owns the pair): read before and after, and a
#: string the audit refuses to find in the CLI's debug log.
LIVE_STATUS_PORT = 7682
#: The turn's working directory: ONE fixed folder under the system temp dir, per kind. The interactive
#: CLI keeps a line per working directory in its own `.claude.json`, forever, so a random folder per
#: run could add one a week; a fixed one could add one at most. (claude 2.1.336 in `-p` was measured
#: writing none, over five runs.) Emptied before the turn, removed after; this script never edits
#: `.claude.json` itself.
WORK_DIR_NAME = "tldrack-drift-{kind}"
#: The dev ports are shared with other short runs: a held one is looked at again this many times, this
#: far apart, before the run is refused. Whatever holds it is never stopped (dev_rack.py § WHAT IT MAY STOP).
PORT_LOOKS = 5
PORT_LOOK_SECONDS = 60.0
#: Set on the re-run under the bridge's environment, so a missing bridge never loops.
REEXEC_MARK = "DRIFT_UNDER_UV"

#: The events a plain one-turn, no-tool run always fires, by kind (measured on claude 2.1.336, and on
#: codex-cli 0.173.0 through its app-server).
EXPECTED_EVENTS = {
    "claude": ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"),
    "codex": ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"),
}

#: Every hook payload key a bridge parser reads, with the type it reads it as (None: any). A new
#: reader of a hook key adds it here, or the next drift run calls the key unknown.
PARSED_KEYS: dict[str, str | None] = {
    "session_id": "str",  # main.py: the conversation id a session record keeps
    "transcript_path": "str",  # main.py → transcript.py: model, usage, closing text
    "cwd": "str",  # main.py `apply_hook_cwds`, work_trees.py
    "hook_event_name": "str",  # plugins/agent-canvas nudge.py
    "source": "str",  # main.py § Fresh sessions
    "prompt": "str",  # main.py `note_prompt`, topic names
    "permission_mode": "str",  # permission_ledger.py
    "reason": "str",  # main.py `USER_ENDED_REASONS`
    "message": "str",  # main.py `hook_state` (Notification)
    "tool_name": "str",  # activity.py
    "tool_input": "dict",  # activity.py, tasks.py, missions.py
    "tool_response": None,  # main.py, decisions.py
    "tool_use_id": "str",  # permission_ledger.py
    "agent_id": "str",  # main.py `is_subagent_hook`
    "load_reason": "str",  # instruction_context.py: why Claude loaded instructions
    "task_id": "str",  # tasks.py
    "task_subject": "str",  # tasks.py
    "task_description": "str",  # tasks.py
    "model": "str",  # main.py: a payload's own model, when no transcript is allowlisted
    "turn_id": "str",  # codex_rollout.py, turn_witness.py
    "prompt_id": "str",  # turn_witness.py: Claude's, since 2.1.336, from UserPromptSubmit on
}
#: Keys a CLI sends that no parser reads, each measured on a real turn: known, so not drift.
KNOWN_EXTRAS = frozenset(
    {
        "effort",  # claude 2.1.336, Stop
        "stop_hook_active",  # claude 2.1.336, Stop
        "last_assistant_message",  # claude 2.1.336, Stop: the transcript is what the bridge reads
        "context_window",  # claude 2.1.358, Stop
        "background_tasks",  # claude 2.1.336, Stop
        "session_crons",  # claude 2.1.336, Stop
    }
)

#: A Codex rollout line's top-level keys, with the type the bridge's readers take each as
#: (`codex_rollout.read_codex_records`, `ledger.codex_fold._normalize`).
ROLLOUT_KEYS: dict[str, str] = {"timestamp": "str", "type": "str", "payload": "dict"}
#: The records whose payload `type` the readers branch on: such a record is named `<type>/<payload type>`.
ROLLOUT_SUBTYPED = ("event_msg", "response_item")
#: Every rollout record the bridge reads: `ledger/codex_fold.py` `fold_codex` and `codex_closing.py`
#: `fold_codex_turn`. A new reader of a record adds it here, or the next drift run calls it unknown.
ROLLOUT_READ = frozenset(
    {
        "session_meta",
        "turn_context",
        "compacted",
        "event_msg/item_completed",
        "event_msg/user_message",
        "event_msg/agent_message",
        "event_msg/token_count",
        "event_msg/turn_aborted",
        "event_msg/task_started",
        "event_msg/task_complete",
        "response_item/message",
        "response_item/function_call",
        "response_item/custom_tool_call",
        "response_item/local_shell_call",
        "response_item/web_search_call",
    }
)
#: Records a Codex turn writes that no reader reads, each measured on a real turn: known, so not drift.
ROLLOUT_EXTRAS = frozenset(
    {
        "world_state",  # codex-cli 0.173.0
        "token_usage_record",  # codex-cli 0.173.0: the fold reads tokens from event_msg/token_count
        "event_msg/thread_settings_applied",  # codex-cli 0.173.0
        "response_item/additional_tools",  # codex-cli 0.173.0
    }
)
#: Top-level rollout keys no reader reads, each measured on a real turn: known, so not drift.
ROLLOUT_KEY_EXTRAS = frozenset({"ordinal", "metadata"})  # codex-cli 0.173.0
#: What a `-c` hook's `hooks/list` source path holds (codex-cli 0.173.0: `/<session-flags>/config.toml`).
SESSION_FLAGS_PATH = "<session-flags>"
#: Events Codex runs after its server's last report, so `hook/completed` never names them (codex-cli
#: 0.173.0: SessionEnd fires at shutdown, and `thread/unsubscribe` did not close the thread within 15s).
#: Their seal is the pre-turn listing, which holds them, and the missing tmux identity.
CODEX_UNREPORTED_EVENTS = frozenset({"SessionEnd"})
#: Codex features that load programs the turn has no use for: off for the sealed turn (§ THE CODEX SEAL).
CODEX_OFF_FEATURES = ("plugins", "apps")
#: How long one app-server request may take, and how long the server may take to exit once its input closes.
CODEX_RPC_SECONDS = 30.0
CODEX_EXIT_SECONDS = 15.0

RECORD_FILE = "hooks.jsonl"
#: The one value the recorder keeps: the path the transcript check opens, and `forget_turn` removes.
KEPT_VALUE = "transcript_path"
#: Where a managed settings file sits on macOS: its hooks would load past `--setting-sources`.
MANAGED_SETTINGS = (
    Path("/Library/Application Support/ClaudeCode/managed-settings.json"),
    Path("/Library/Application Support/ClaudeCode/managed-settings.d"),
)
#: The CLI's debug log, as claude 2.1.336 writes it. A command hook it ran:
#: `Hooks: <Event>[:<matcher>] [<command>] finished …`; an http one: `Hooks: HTTP hook POST to <url>`,
#: or `Skipping HTTP hook <url> — <why>` when it will not send it at all.
COMMAND_RUN_RE = re.compile(r"Hooks: (?P<event>[A-Za-z]+)(?::\S+)? \[(?P<target>[^\]]*)\]")
HTTP_RUN_RE = re.compile(r"HTTP hook (?:[A-Z]+ to )?(?P<url>[a-z]+://\S+)")
HTTP_SKIP_RE = re.compile(r"Skipping HTTP hook (?P<url>\S+) \S+ (?P<why>[^\n]+)")
PLUGIN_HOOKS_RE = re.compile(r"Registered (?P<count>\d+) hooks from \d+ plugins")


@dataclass(frozen=True)
class KnownDrift:
    """A drift a run found that another step fixes: exact, printed on every run that sees it, and a
    FAIL on a run that does not, so the entry leaves when the fix lands (`settle_known`)."""

    id: str
    #: The DRIFT line's text after its `DRIFT (<cli> <version>): ` head, exactly.
    line: str
    fixed_by: str


KNOWN_DRIFT: tuple[KnownDrift, ...] = ()


class Refused(RuntimeError):
    """The turn did not start: what is in the way is in the message."""


# -- what a turn leaves: shapes only ---------------------------------------------------------------


def shape(payload: Mapping[str, Any]) -> dict[str, str]:
    """A payload's top-level key names and value type names; nothing of a value. Pure."""
    return {str(key): type(value).__name__ for key, value in payload.items()}


def record(out: Path, event: str, stdin: IO[str]) -> None:
    """The recorder hook's body: one line per hook into `out`. Never raises and prints nothing: a
    hook that fails or talks back changes the turn it is measuring."""
    try:
        payload = json.load(stdin)
    except (ValueError, OSError):
        payload = None
    line: dict[str, Any] = {"event": event}
    if isinstance(payload, dict):
        line["name"] = payload.get("hook_event_name")
        line["keys"] = shape(payload)
        kept = payload.get(KEPT_VALUE)
        if isinstance(kept, str):
            line[KEPT_VALUE] = kept
    else:
        line["keys"] = None
    try:
        with out.open("a") as handle:
            handle.write(json.dumps(line) + "\n")
    except OSError:
        pass


def read_records(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    found = []
    for raw in lines:
        try:
            body = json.loads(raw)
        except ValueError:
            continue
        if isinstance(body, dict):
            found.append(body)
    return found


# -- the check ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Known:
    """What the bridge knows, for one kind: `known_for` reads it from the bridge's own tables."""

    events: frozenset[str]
    expected: tuple[str, ...]
    parsed: Mapping[str, str | None] = field(default_factory=lambda: dict(PARSED_KEYS))
    extras: frozenset[str] = KNOWN_EXTRAS
    rollout_read: frozenset[str] = ROLLOUT_READ
    rollout_extras: frozenset[str] = ROLLOUT_EXTRAS
    rollout_key_extras: frozenset[str] = ROLLOUT_KEY_EXTRAS


@dataclass
class Seen:
    """What one turn showed, as shapes and states: everything `check` reads."""

    cli: str
    version: str
    states: list[str]
    model: str | None
    usage: Mapping[str, Any] | None
    transcript_model: str | None
    hooks: list[dict[str, Any]]
    leaks: list[str] = field(default_factory=list)
    #: Relays the CLI refused to send, one line each (`skipped_relays`).
    skips: list[str] = field(default_factory=list)
    #: Codex only: the rollout's lines as shapes (`rollout_shape`), None when none was read.
    rollout: list[dict[str, Any]] | None = None
    #: Codex only: what the bridge's folds made of that rollout (`fold_facts`).
    folded: Mapping[str, Any] | None = None


def _tokens(usage: Mapping[str, Any] | None) -> int:
    if not isinstance(usage, Mapping):
        return 0
    return sum(value for value in usage.values() if isinstance(value, int) and not isinstance(value, bool))


def went_busy_then_free(states: Sequence[str]) -> bool:
    """Is there a `free` after the first `busy`, in order?"""
    return "busy" in states and "free" in states[states.index("busy") + 1 :]


def check(seen: Seen, known: Known) -> list[str]:
    """Every way `seen` differs from what the bridge knows, one line each; empty is a pass. Pure.
    DRIFT is the CLI changing under the rack; FAIL is the turn not reading as one; LEAK is the seal."""
    who = f"{seen.cli} {seen.version}"
    problems = [f"LEAK ({who}): {leak}" for leak in seen.leaks]
    problems += [f"DRIFT ({who}): {skip}" for skip in seen.skips]
    table = "CODEX_HOOK_STATES" if seen.cli == "codex" else "HOOK_STATES"
    arrived = []
    for hook in seen.hooks:
        registered, name, keys = hook.get("event"), hook.get("name"), hook.get("keys")
        if not isinstance(keys, dict):
            problems.append(f"DRIFT ({who}): the {registered} hook's payload is not a JSON object")
            continue
        if name != registered:
            problems.append(f"DRIFT ({who}): the hook registered as {registered} arrived named {name!r}")
        if name not in known.events:
            problems.append(f"DRIFT ({who}): event {name!r} arrived and {table} does not know it")
        arrived.append(name)
        for key, kind in sorted(keys.items()):
            if key in known.parsed:
                want = known.parsed[key]
                if want is not None and kind != want:
                    problems.append(f"DRIFT ({who}): {name} key {key!r} is {kind}; the bridge reads it as {want}")
            elif name == "InstructionsLoaded" and key in (
                "file_path",
                "memory_type",
                "globs",
                "trigger_file_path",
                "parent_file_path",
            ):
                continue  # https://code.claude.com/docs/en/hooks#instructionsloaded — diagnostic counts omit paths and scope
            elif key not in known.extras:
                problems.append(f"DRIFT ({who}): {name} key {key!r} ({kind}) is neither parsed nor a known extra")
    for event in known.expected:
        if event not in arrived:
            problems.append(f"DRIFT ({who}): no {event} hook arrived (renamed or removed upstream?)")
    if not went_busy_then_free(seen.states):
        problems.append(f"FAIL ({who}): the sealed row did not go busy and then free (states seen: {seen.states})")
    if not seen.model:
        problems.append(f"FAIL ({who}): the sealed row's model is not set")
    if seen.cli == "codex":
        # A Codex row's tokens are not the row's: the bridge reads them from the rollout (codex_usage.py).
        problems += check_rollout(seen, known)
    elif _tokens(seen.usage) <= 0:
        problems.append(f"FAIL ({who}): the sealed row's usage holds no tokens")
    if seen.transcript_model != seen.model:
        problems.append(f"FAIL ({who}): the transcript parses to model {seen.transcript_model!r}, the row says {seen.model!r}")
    return problems


def rollout_shape(entry: Mapping[str, Any]) -> dict[str, Any]:
    """One rollout line as its record name (`ROLLOUT_SUBTYPED`) and top-level shape; nothing of a value. Pure."""
    kind, payload = entry.get("type"), entry.get("payload")
    record = str(kind)
    if kind in ROLLOUT_SUBTYPED and isinstance(payload, Mapping):
        record = f"{kind}/{payload.get('type')}"
    return {"record": record, "keys": shape(entry)}


def check_rollout(seen: Seen, known: Known) -> list[str]:
    """The Codex half of `check`: the rollout's shapes against what the bridge reads, and what its folds
    made of it. Pure."""
    who = f"{seen.cli} {seen.version}"
    if not seen.rollout:
        return [f"FAIL ({who}): no rollout of this turn was read"]
    problems = []
    records: dict[str, None] = {}
    for line in seen.rollout:
        for key, kind in sorted((line.get("keys") or {}).items()):
            want = ROLLOUT_KEYS.get(key)
            if want is None and key in known.rollout_key_extras:
                continue
            if want is None:
                problem = f"DRIFT ({who}): rollout key {key!r} ({kind}) is one no reader reads"
            elif kind != want:
                problem = f"DRIFT ({who}): rollout key {key!r} is {kind}; the readers take it as {want}"
            else:
                continue
            if problem not in problems:
                problems.append(problem)
        records.setdefault(str(line.get("record")))
    for record in records:
        if record not in known.rollout_read and record not in known.rollout_extras:
            problems.append(f"DRIFT ({who}): rollout record {record!r} is neither read nor a known extra")
    folded = seen.folded or {}
    if not folded.get("thread"):
        problems.append(f"DRIFT ({who}): fold_codex reads no session id matching the thread (session_meta)")
    if not folded.get("model"):
        problems.append(f"DRIFT ({who}): fold_codex reads no model (turn_context)")
    if not isinstance(folded.get("tokens"), int) or folded["tokens"] <= 0:
        problems.append(f"DRIFT ({who}): fold_codex reads no tokens (event_msg/token_count)")
    if folded.get("prompts") != 1:
        problems.append(f"DRIFT ({who}): fold_codex reads {folded.get('prompts')} human prompts in a one-prompt turn")
    if not folded.get("closing"):
        problems.append(f"DRIFT ({who}): fold_codex_turn reads no closing reply")
    if not folded.get("request"):
        problems.append(f"DRIFT ({who}): fold_codex_turn reads no request for the turn")
    return problems


def audit_debug_log(text: str, ours: Iterable[str], live_port: int = LIVE_STATUS_PORT) -> list[str]:
    """Every sign in the CLI's debug log that the turn reached past the seal. `ours` are the hook
    targets this script wrote; a hook run whose target holds none of them is not ours. A log that
    shows no hook run at all is a leak too: an audit that read nothing proves nothing. Pure."""
    ours = [mark for mark in ours if mark]
    leaks = []
    runs = 0
    for match in COMMAND_RUN_RE.finditer(text):
        runs += 1
        if not any(mark in match.group("target") for mark in ours):
            leaks.append(f"the CLI ran a {match.group('event')} hook that is not ours: {match.group('target')[:120]}")
    for match in HTTP_RUN_RE.finditer(text):
        runs += 1
        if not any(mark in match.group("url") for mark in ours):
            leaks.append(f"the CLI sent an http hook that is not ours: {match.group('url')[:120]}")
    if not runs:
        leaks.append("the debug log shows no hook run, so the seal cannot be audited")
    for match in PLUGIN_HOOKS_RE.finditer(text):
        if int(match.group("count")):
            leaks.append(f"the CLI registered {match.group('count')} plugin hooks")
    if re.search(rf"(127\.0\.0\.1|localhost):{live_port}\b", text):
        leaks.append(f"the debug log names the live status port {live_port}")
    return leaks


def _is_ours(hook: Mapping[str, Any], ours: Iterable[str]) -> bool:
    """A `hooks/list` entry this script wrote: from the session flags, its command naming one of `ours`."""
    command = str(hook.get("command") or "")
    return hook.get("source") == "sessionFlags" and any(mark and mark in command for mark in ours)


def audit_codex_hooks(listed: Iterable[Mapping[str, Any]], ours: Iterable[str]) -> list[str]:
    """Every hook a Codex app-server says it would run (`hooks/list`) that is not ours; and a list
    holding none of ours, which audits nothing. Pure."""
    ours = list(ours)
    leaks, mine = [], 0
    for hook in listed:
        if not hook.get("enabled"):
            continue
        if _is_ours(hook, ours):
            mine += 1
            if hook.get("trustStatus") not in ("trusted", "managed"):
                leaks.append(f"codex lists our {hook.get('eventName')} hook as {hook.get('trustStatus')}: it would not run")
        else:
            leaks.append(
                f"codex would run a {hook.get('source')} {hook.get('eventName')} hook that is not ours: {hook.get('key')}"
            )
    if not mine:
        leaks.append("codex lists none of our hooks, so the seal cannot be audited")
    return leaks


def audit_codex_config(config: Mapping[str, Any]) -> list[str]:
    """Every program Codex's effective config (`config/read`) would start besides its hooks. Pure."""
    leaks = []
    if config.get("notify"):
        leaks.append("codex would run a notify program")
    servers = config.get("mcp_servers")
    for name, server in sorted((servers if isinstance(servers, Mapping) else {}).items()):
        if not isinstance(server, Mapping) or server.get("enabled") is not False:
            leaks.append(f"codex would start the MCP server {name!r}")
    features = config.get("features")
    for feature in CODEX_OFF_FEATURES:
        if not isinstance(features, Mapping) or features.get(feature) is not False:
            leaks.append(f"codex has the {feature} feature on")
    return leaks


def audit_codex_runs(
    runs: Iterable[Mapping[str, Any]], stderr: str, recorded: Iterable[str] = (), live_port: int = LIVE_STATUS_PORT
) -> list[str]:
    """Every hook run a Codex app-server reported (`hook/completed`) that did not come from our session
    flags; none at all is a leak too, and so is an event our recorder saw (`recorded`) with no run
    reported, which ran unaudited. And any mention of the live status port in its stderr. Pure."""
    leaks, count, reported = [], 0, set()
    for run in runs:
        count += 1
        reported.add(str(run.get("eventName")).lower())
        if run.get("source") != "sessionFlags" or SESSION_FLAGS_PATH not in str(run.get("sourcePath") or ""):
            leaks.append(f"codex ran a {run.get('source')} {run.get('eventName')} hook: {run.get('sourcePath')}")
    if not count:
        leaks.append("codex reported no hook run, so the seal cannot be audited")
    for event in dict.fromkeys(recorded):
        if count and event.lower() not in reported and event not in CODEX_UNREPORTED_EVENTS:
            leaks.append(f"our recorder saw {event}, and codex reported no run of it to audit")
    if re.search(rf"(127\.0\.0\.1|localhost):{live_port}\b", stderr):
        leaks.append(f"the codex app-server's stderr names the live status port {live_port}")
    return leaks


def skipped_relays(text: str) -> list[str]:
    """Each relay the CLI would not send, by event, with its own reason, once. Pure."""
    found = []
    for match in HTTP_SKIP_RE.finditer(text):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(match.group("url")).query)
        event = (query.get("event") or ["?"])[0]
        line = f"the CLI skips the bridge's http relay for {event}: {match.group('why').strip()}"
        if line not in found:
            found.append(line)
    return found


def settle_known(problems: Iterable[str], known: Iterable[KnownDrift] = KNOWN_DRIFT) -> tuple[list[str], list[str]]:
    """Split `problems` into (what fails the run, what is known and only printed). A known drift that
    did not occur is a FAIL of its own: its fix landed, or the check stopped seeing it. Pure."""
    known = list(known)
    left, printed, seen_ids = [], [], set()
    for problem in problems:
        head, _, body = problem.partition("): ")
        match = next((k for k in known if head.startswith("DRIFT (") and body == k.line), None)
        if match is None:
            left.append(problem)
        else:
            seen_ids.add(match.id)
            printed.append(f"KNOWN DRIFT [{match.id}] {problem.removeprefix('DRIFT ')} — fixed by {match.fixed_by}")
    for each in known:
        if each.id not in seen_ids:
            left.append(f"FAIL: known drift [{each.id}] did not occur: remove it from KNOWN_DRIFT")
    return left, printed


# -- the turn -------------------------------------------------------------------------------------


def cli_versions(clis: Iterable[str] = KINDS) -> dict[str, str | None]:
    """What each CLI's `--version` answers, its first line; None when it is not installed or fails."""
    found: dict[str, str | None] = {}
    for cli in clis:
        try:
            ran = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired):
            found[cli] = None
            continue
        lines = [line.strip() for line in ran.stdout.splitlines() if line.strip()]
        found[cli] = lines[0] if ran.returncode == 0 and lines else None
    return found


def version_number(answer: str | None) -> str:
    """`2.1.336 (Claude Code)` → `2.1.336`; `codex-cli 0.173.0` → `0.173.0`."""
    found = re.search(r"\d+\.\d+\.\d+\S*", answer or "")
    return found.group(0) if found else (answer or "unknown")


def recorder_command(script: Path, out: Path, event: str) -> str:
    """The recorder hook's shell line, every part quoted: it runs `record` with no site, no env."""
    return shlex.join(["python3", "-I", str(script), "record", str(out), event])


def turn_settings(
    relay_entry: Callable[..., dict[str, Any]],
    status_port: int,
    session: str,
    events: Iterable[str],
    record_file: Path,
    script: Path = SCRIPT,
) -> dict[str, Any]:
    """The only settings the turn loads: per event, the bridge's own relay entry aimed at the sealed
    status port with `session` named in it (`relay_entry(port, event, session=…)`), then the
    recorder. Refuses the live port."""
    if status_port == LIVE_STATUS_PORT:
        raise Refused(f"port {status_port} is the live rack's status port")
    hooks: dict[str, Any] = {}
    for event in dict.fromkeys(events):
        relay = dict(relay_entry(status_port, event, session=session))
        recorder = {"type": "command", "command": recorder_command(script, record_file, event), "timeout": 10}
        hooks[event] = [{"hooks": [relay, recorder]}]
    return {"hooks": hooks}


def turn_env(clean: Mapping[str, str], tmux_tmpdir: str, shed: Iterable[str] = ()) -> dict[str, str]:
    """The CLI's whole environment: `clean` (the one `up` gives a bridge, `ensure.clean_env`) without
    the rack's own variables, a tmux identity, a config dir or anything in `shed`, plus the sealed
    `TMUX_TMPDIR`, so a tmux call the CLI makes lands on the sealed server. Pure."""
    drop = {"TMUX", "TMUX_PANE", "CLAUDE_CONFIG_DIR", "CODEX_HOME", *shed}
    env = {
        key: value for key, value in clean.items() if key not in drop and not key.startswith(("TLDRACK_", "VOIDCRAFT_BRIDGE_"))
    }
    env["TMUX_TMPDIR"] = tmux_tmpdir
    return env


def turn_argv(settings: Path, session_id: str, debug_file: Path) -> list[str]:
    return [
        "claude",
        "-p",
        PROMPT,
        "--setting-sources",
        "",
        "--settings",
        str(settings),
        "--strict-mcp-config",
        "--session-id",
        session_id,
        "--debug-file",
        str(debug_file),
    ]


def preflight() -> None:
    """Refuse a turn whose hooks this script cannot choose: a managed settings file loads past
    `--setting-sources` (module docstring § THE SEAL, layer 1)."""
    for path in MANAGED_SETTINGS:
        if path.exists():
            raise Refused(f"a managed settings file is present ({path}): its hooks would run outside the seal")


def work_dir(kind: str, base: str | Path | None = None) -> Path:
    """The turn's fixed working directory for `kind`, its real path (the CLI keys its line on that)."""
    return Path(os.path.realpath(base or tempfile.gettempdir())) / WORK_DIR_NAME.format(kind=kind)


def _ours(path: Path) -> bool:
    """A real directory (not a link) this account owns: the only kind `fresh_work_dir` empties."""
    return path.is_dir() and not path.is_symlink() and path.stat().st_uid == os.getuid()


def fresh_work_dir(path: Path) -> Path:
    """Empty `path` (made if missing) at mode 0700. Refuses a link, a file, or a folder another account owns."""
    if path.is_symlink() or (path.exists() and not _ours(path)):
        raise Refused(f"the drift working directory {path} is not a directory this account owns")
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(mode=0o700)
    path.chmod(0o700)  # mkdir's mode is masked by the umask
    return path


def remove_work_dir(path: Path) -> bool:
    """Remove `path` when it is ours; returns whether it did."""
    if not _ours(path):
        return False
    shutil.rmtree(path, ignore_errors=True)
    return not path.exists()


@dataclass
class Turn:
    kind: str
    version: str
    session: str
    #: Claude's, chosen by this script; a Codex thread's id, known once `codex_turn` has written it.
    session_id: str
    folder: Path
    exit_code: int | None
    work: Path | None = None
    #: The CLI's whole environment (`turn_env`); `forget_codex_turn` starts its server with it again.
    env: dict[str, str] = field(default_factory=dict)

    @property
    def record_file(self) -> Path:
        return self.folder / RECORD_FILE

    @property
    def debug_file(self) -> Path:
        """Claude's `--debug-file`; the Codex app-server's stderr."""
        return self.folder / "debug.log"

    @property
    def codex_file(self) -> Path:
        """What `codex_turn` writes: the thread, the hook runs, the audits' leaks, the seal's flags."""
        return self.folder / "codex.json"


def ours_marks(turn: Turn, status_port: int) -> list[str]:
    """What every hook command this script writes holds, and no other hook does."""
    return [str(turn.record_file), f"http://127.0.0.1:{status_port}/hook?"]


def _get_json(port: int, route: str, timeout: float = 10.0) -> Any:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{route}", timeout=timeout) as resp:
        return json.loads(resp.read())


def codex_relay_entry(hook_command: Callable[..., str]) -> Callable[..., dict[str, Any]]:
    """Codex's relay for one event, in `turn_settings`' form: the curl command an installed Codex
    `hooks.json` holds (`main.build_hooks_settings`), with the session named in it."""

    def entry(status_port: int, event: str, *, session: str | None = None) -> dict[str, Any]:
        return {"type": "command", "command": hook_command(status_port, event, session=session)}

    return entry


def run_turn(kind: str, rack: Any, *, timeout: float = TURN_TIMEOUT_SECONDS) -> Turn:
    """One short real turn of the installed `kind` CLI, in a session on `rack`'s sealed tmux server,
    with hooks that post to its sealed status port only. Returns once the CLI has exited."""
    if kind not in KINDS:
        raise Refused(f"unknown CLI kind {kind!r}")
    if kind == "claude":
        preflight()
    from tldrack.ensure import clean_env
    from tldrack.main import claude_relay_entry, hook_command
    from tldrack.profiles import SHED_ENV

    known = known_for(kind)
    session = f"drift-{kind}"
    session_id = str(uuid.uuid4()) if kind == "claude" else ""
    folder = Path(rack.root) / "drift"
    folder.mkdir(parents=True, mode=0o700)
    work = fresh_work_dir(work_dir(kind))
    turn = Turn(kind, version_number(cli_versions([kind])[kind]), session, session_id, folder, None, work)
    settings = folder / "settings.json"
    events = [*known.events, *known.expected]
    relay = claude_relay_entry if kind == "claude" else codex_relay_entry(hook_command)
    settings.write_text(json.dumps(turn_settings(relay, rack.status_port, session, events, turn.record_file), indent=2))
    sealed = rack.env()
    turn.env = turn_env(clean_env(dict(os.environ), str(Path.home())), sealed["TMUX_TMPDIR"], SHED_ENV)
    exit_file = folder / "exit"
    if kind == "claude":
        argv = turn_argv(settings, session_id, turn.debug_file)
    else:
        plan = folder / "codex-plan.json"
        plan.write_text(
            json.dumps(
                {
                    "settings": str(settings),
                    "work": str(work),
                    "ours": ours_marks(turn, rack.status_port),
                    "result": str(turn.codex_file),
                    "stderr": str(turn.debug_file),
                    "timeout": timeout,
                },
                indent=2,
            )
        )
        argv = ["python3", "-I", str(SCRIPT), "codex-turn", str(plan)]
    # The pane outlives the CLI, so the row stays a live session until the rack stops.
    script = (
        f"env -i {shlex.join(f'{k}={v}' for k, v in sorted(turn.env.items()))} {shlex.join(argv)}"
        f" </dev/null >{shlex.quote(str(folder / 'out.txt'))} 2>&1;"
        f" echo $? >{shlex.quote(str(exit_file))}; exec sleep {int(timeout) + 600}"
    )
    made = subprocess.run(
        ["tmux", "new-session", "-d", "-s", session, "-c", str(work), "sh", "-c", script],
        env=sealed,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if made.returncode != 0:
        raise Refused(f"could not make the sealed session: {made.stderr.strip()}")
    # The Codex driver starts two servers before the turn and waits on the exit of one after it.
    deadline = time.monotonic() + timeout + (4 * CODEX_RPC_SECONDS + CODEX_EXIT_SECONDS if kind == "codex" else 0)
    while not exit_file.exists() and time.monotonic() < deadline:
        time.sleep(0.25)
    try:
        turn.exit_code = int(exit_file.read_text().strip())
    except (OSError, ValueError):
        turn.exit_code = None
    if kind == "codex":
        report = _read_json(turn.codex_file)
        if report.get("refused"):
            raise Refused("LEAK, so no turn was spent: " + "; ".join(str(leak) for leak in report["refused"]))
        thread = (report.get("thread") or {}).get("id")
        turn.session_id = thread if isinstance(thread, str) else ""
    return turn


def _read_json(path: Path) -> dict[str, Any]:
    try:
        body = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


# -- the codex turn: a stdio app-server, sealed by flags (module docstring § THE CODEX SEAL) --------


class CodexError(RuntimeError):
    """The Codex app-server did not answer as its protocol says."""


def toml_value(value: Any) -> str:
    """`value` as one inline TOML value, for a `-c key=value` flag. Pure. A string is a basic string:
    JSON's escapes are TOML's, once non-ASCII is left as it is (TOML refuses a surrogate escape)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{toml_key(str(k))} = {toml_value(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    raise TypeError(f"no TOML form for {type(value).__name__}")


def toml_key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key, ensure_ascii=False)


def codex_hook_flags(hooks: Mapping[str, Any]) -> list[str]:
    """`turn_settings`' hooks as Codex session flags: one `-c hooks.<Event>=[…]` per event. Pure.
    Codex takes a `-c` value that does not parse as TOML as a plain string, silently: such a hook
    would simply not be listed, which `audit_codex_hooks` refuses."""
    flags = []
    for event, groups in hooks.items():
        if not re.fullmatch(r"[A-Za-z]+", event):
            raise ValueError(f"not an event name: {event!r}")
        flags += ["-c", f"hooks.{event}={toml_value(groups)}"]
    return flags


def codex_seal_flags(listed: Iterable[Mapping[str, Any]], config: Mapping[str, Any], ours: Iterable[str]) -> list[str]:
    """The flags that seal a Codex app-server, from what an unsealed one listed (§ THE CODEX SEAL, 1):
    ours trusted by their own hash, every other hook off, notify, MCP servers, plugins and apps off. Pure."""
    ours = list(ours)
    state: dict[str, dict[str, Any]] = {}
    for hook in listed:
        key = hook.get("key")
        if not isinstance(key, str):
            continue
        if _is_ours(hook, ours):
            if isinstance(hook.get("currentHash"), str):
                state[key] = {"trusted_hash": hook["currentHash"]}
        else:
            state[key] = {"enabled": False}
    flags = ["-c", f"hooks.state={toml_value(state)}", "-c", "notify=[]"]
    servers = config.get("mcp_servers")
    if isinstance(servers, Mapping) and servers:
        flags += ["-c", f"mcp_servers={toml_value({str(name): {'enabled': False} for name in servers})}"]
    for feature in CODEX_OFF_FEATURES:
        flags += ["--disable", feature]
    return flags


def listed_hooks(answer: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A `hooks/list` answer's hooks, every working directory's, in one list."""
    found = []
    for entry in answer.get("data") or []:
        if isinstance(entry, dict):
            found += [hook for hook in entry.get("hooks") or [] if isinstance(hook, dict)]
    return found


class AppServer:
    """One `codex app-server` on stdio, this process its only client: JSON-RPC, a line each way."""

    def __init__(
        self,
        flags: Sequence[str],
        cwd: str,
        stderr: str,
        env: Mapping[str, str] | None = None,
        program: Sequence[str] = ("codex",),
    ) -> None:
        self.argv = [*program, "app-server", *flags]
        self.cwd, self.stderr_path, self.env = cwd, stderr, env
        self.notes: list[dict[str, Any]] = []
        #: The methods of the requests the server sent this client, each refused (`_take`).
        self.requests: list[str] = []
        self.buffer = b""
        self.next_id = 0

    def __enter__(self) -> AppServer:
        self.stderr = open(self.stderr_path, "ab")  # noqa: SIM115 — closed by __exit__
        self.proc = subprocess.Popen(
            self.argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.stderr,
            cwd=self.cwd,
            env=None if self.env is None else dict(self.env),
        )
        try:
            self.request("initialize", {"clientInfo": {"name": "tldrack-drift", "version": "0"}})
            self._send({"method": "initialized"})
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def _send(self, body: Mapping[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(body).encode() + b"\n")
        self.proc.stdin.flush()

    def _read(self, deadline: float) -> dict[str, Any] | None:
        """The next message, or None at the deadline. Raises at the server's exit."""
        import select

        assert self.proc.stdout is not None
        while b"\n" not in self.buffer:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.proc.stdout], [], [], left)[0]:
                return None
            chunk = os.read(self.proc.stdout.fileno(), 1 << 16)
            if not chunk:
                raise CodexError("the codex app-server exited")
            self.buffer += chunk
        line, _, self.buffer = self.buffer.partition(b"\n")
        try:
            body = json.loads(line)
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    def _take(self, body: dict[str, Any]) -> None:
        if "method" in body and "id" in body:
            # A request from the server (an approval, a question): the sealed turn answers none.
            self.requests.append(str(body["method"]))
            self._send({"id": body["id"], "error": {"code": -32601, "message": "the drift client answers no request"}})
        elif "method" in body:
            self.notes.append(body)

    def request(self, method: str, params: Mapping[str, Any], timeout: float = CODEX_RPC_SECONDS) -> dict[str, Any]:
        self.next_id += 1
        ident = self.next_id
        self._send({"id": ident, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            body = self._read(deadline)
            if body is None:
                raise CodexError(f"{method}: no answer in {timeout:.0f}s")
            if body.get("id") == ident and "method" not in body:
                if "error" in body:
                    error = body["error"]
                    raise CodexError(f"{method}: {error.get('message') if isinstance(error, dict) else error}")
                result = body.get("result")
                return result if isinstance(result, dict) else {}
            self._take(body)

    def wait_for(self, method: str, timeout: float) -> dict[str, Any] | None:
        """The first `method` notification from now (or already taken), or None at the timeout."""
        seen = len(self.notes)
        if any(note.get("method") == method for note in self.notes):
            return next(note for note in self.notes if note.get("method") == method)
        deadline = time.monotonic() + timeout
        while True:
            body = self._read(deadline)
            if body is None:
                return None
            self._take(body)
            for note in self.notes[seen:]:
                if note.get("method") == method:
                    return note
            seen = len(self.notes)

    def __exit__(self, *_: object) -> None:
        """Close its input and read it out, so the hooks it runs on the way down are reported too."""
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
            deadline = time.monotonic() + CODEX_EXIT_SECONDS
            while (body := self._read(deadline)) is not None:
                self._take(body)
        except (CodexError, OSError, ValueError):
            pass
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        self.stderr.close()


def audit_quiet_server(notes: Iterable[Mapping[str, Any]], requests: Iterable[str], role: str) -> list[str]:
    """A Codex server that starts no thread (the one that lists, the one that deletes) starts with
    the live hooks still on, so it must run none of them and ask nothing: each hook it reported
    running and each request it sent is a leak. Pure."""
    leaks = []
    for note in notes:
        if note.get("method") in ("hook/started", "hook/completed"):
            run = (note.get("params") or {}).get("run") or {}
            what = f"{run.get('source')} {run.get('eventName')} hook" if isinstance(run, Mapping) else "hook"
            leaks.append(f"the {role} codex server, which starts no thread, reported {note.get('method')} for a {what}")
    for method in requests:
        leaks.append(f"the {role} codex server, which starts no thread, sent a {method!r} request")
    return leaks


def codex_turn(plan_path: Path) -> int:
    """The sealed Codex turn, run in the drift pane under `python3 -I` (stdlib only). Two servers: one
    that only lists what is there, and the sealed one, audited before the turn is started at all.
    Writes `Turn.codex_file`; 0 when the turn completed with no leak, 2 when the listing server was
    not quiet (`audit_quiet_server`) and the sealed one was never started."""
    plan = json.loads(plan_path.read_text())
    work, ours = str(plan["work"]), [str(mark) for mark in plan["ours"]]
    program = [str(part) for part in plan.get("program") or ["codex"]]  # a test's fake server, else the CLI
    result: dict[str, Any] = {"thread": None, "status": None, "leaks": [], "runs": [], "flags": [], "error": None}
    server: AppServer | None = None
    try:
        hook_flags = codex_hook_flags(json.loads(Path(plan["settings"]).read_text())["hooks"])
        with AppServer(hook_flags, work, plan["stderr"], program=program) as looking:
            listed = listed_hooks(looking.request("hooks/list", {"cwds": [work]}))
            config = looking.request("config/read", {"cwd": work, "includeLayers": False}).get("config") or {}
        result["refused"] = audit_quiet_server(looking.notes, looking.requests, "listing")
        if result["refused"]:
            Path(plan["result"]).write_text(json.dumps(result, indent=2))
            return 2
        result["flags"] = flags = [*hook_flags, *codex_seal_flags(listed, config, ours)]
        with AppServer(flags, work, plan["stderr"], program=program) as server:
            leaks = audit_codex_hooks(listed_hooks(server.request("hooks/list", {"cwds": [work]})), ours)
            sealed = server.request("config/read", {"cwd": work, "includeLayers": False}).get("config") or {}
            leaks += audit_codex_config(sealed)
            if not leaks:
                params = {"cwd": work, "approvalPolicy": "never", "sandbox": "read-only"}
                thread = server.request("thread/start", params).get("thread") or {}
                result["thread"] = {key: thread.get(key) for key in ("id", "sessionId", "path")}
                leaks += audit_codex_hooks(listed_hooks(server.request("hooks/list", {"threadId": thread.get("id")})), ours)
            if not leaks:
                text = [{"type": "text", "text": PROMPT}]
                server.request("turn/start", {"threadId": result["thread"]["id"], "input": text})
                done = server.wait_for("turn/completed", float(plan["timeout"]))
                result["status"] = ((done or {}).get("params") or {}).get("turn", {}).get("status") if done else "timeout"
            result["leaks"] = leaks
    except (CodexError, OSError, ValueError, KeyError, TypeError) as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    if server is not None:
        runs = [note.get("params", {}).get("run") for note in server.notes if note.get("method") == "hook/completed"]
        keep = ("source", "sourcePath", "eventName", "status")
        result["runs"] = [{key: run.get(key) for key in keep} for run in runs if isinstance(run, dict)]
    Path(plan["result"]).write_text(json.dumps(result, indent=2))
    return 0 if result["status"] == "completed" and not result["leaks"] and not result["error"] else 1


def forget_codex_turn(
    turn: Turn, config_dir: Path, flags: Sequence[str], program: Sequence[str] = ("codex",)
) -> tuple[list[str], list[str]]:
    """Delete this turn's thread through a server sealed as the turn's was, then remove a rollout of
    it that is still there, found by the thread id and nothing else. Returns (what was removed, the
    leaks of that server, which starts no thread: `audit_quiet_server`)."""
    sid = str(uuid.UUID(turn.session_id))  # a uuid, never a path fragment
    removed: list[str] = []
    server = AppServer(flags, str(turn.work or turn.folder), str(turn.debug_file), env=turn.env or None, program=program)
    try:
        with server:
            server.request("thread/delete", {"threadId": sid})
            removed.append(f"codex thread {sid}")
    except (CodexError, OSError) as exc:
        print(f"drift: codex did not delete the thread ({exc}); removing its rollout by name", file=sys.stderr)
    config = Path(os.path.realpath(config_dir))
    for folder in ("sessions", "archived_sessions"):
        for rollout in sorted((config / folder).rglob(f"rollout-*-{sid}.jsonl")):
            rollout.unlink()
            removed.append(str(rollout))
    return removed, audit_quiet_server(server.notes, server.requests, "delete")


def known_for(kind: str) -> Known:
    """What this tree's bridge relays for `kind`, read from its own tables."""
    from tldrack.main import HOOK_EVENTS_BY_KIND

    return Known(events=frozenset(HOOK_EVENTS_BY_KIND[kind]), expected=EXPECTED_EVENTS.get(kind, ()))


def transcript_in(path: object, config_dir: Path, session_id: str) -> Path | None:
    """`path` when it is this turn's own transcript: a `<session_id>.jsonl` under `config_dir`."""
    if not isinstance(path, str):
        return None
    resolved = Path(os.path.realpath(path))
    root = Path(os.path.realpath(config_dir)) / "projects"
    if resolved.name != f"{session_id}.jsonl" or root not in resolved.parents:
        return None
    return resolved


def _row_and_states(rack: Any, turn: Turn) -> tuple[dict[str, Any], list[str]]:
    activity = _get_json(rack.status_port, "/activity?limit=500").get("entries") or []
    mine = sorted(
        (e for e in activity if isinstance(e, dict) and e.get("session") == turn.session), key=lambda e: e.get("ts") or 0
    )
    rows = _get_json(rack.status_port, "/snapshot").get("sessions") or []
    row = next((r for r in rows if isinstance(r, dict) and r.get("session") == turn.session), {})
    return row, [str(e.get("to_state")) for e in mine]


def observe(rack: Any, turn: Turn, config_dir: Path) -> Seen:
    """Read the turn back off the sealed rack, the recorder and the transcript."""
    if turn.kind == "codex":
        return observe_codex(rack, turn, config_dir)
    from tldrack.transcript import scan_lines

    row, states = _row_and_states(rack, turn)
    hooks = read_records(turn.record_file)
    transcript_model = None
    named = {path for hook in hooks if isinstance(path := hook.get(KEPT_VALUE), str)}
    for path in sorted(named):
        transcript = transcript_in(path, config_dir, turn.session_id)
        if transcript is not None and transcript.is_file():
            transcript_model, _ = scan_lines(transcript.read_bytes().splitlines())
    leaks = []
    try:
        debug = turn.debug_file.read_text(errors="replace")
    except OSError:
        debug = ""
        leaks.append("the CLI wrote no debug log, so the seal cannot be audited")
    leaks += audit_debug_log(debug, ours_marks(turn, rack.status_port))
    return Seen(
        cli=turn.kind,
        version=turn.version,
        states=states,
        model=row.get("model"),
        usage=row.get("usage"),
        transcript_model=transcript_model,
        hooks=[{key: hook.get(key) for key in ("event", "name", "keys")} for hook in hooks],
        leaks=leaks,
        skips=skipped_relays(debug),
    )


#: The most of a rollout `observe_codex` reads: a one-prompt turn writes a few dozen kilobytes.
ROLLOUT_MAX_BYTES = 8 * 1024 * 1024


def fold_facts(fold: Any, turn: Any, thread_id: str) -> dict[str, Any]:
    """What `check_rollout` asks of the bridge's folds of one rollout; nothing of the text. Pure."""
    session = fold.session
    return {
        "thread": bool(thread_id) and session.get("session_id") == thread_id,
        "model": session.get("model"),
        "tokens": int(session.get("input_tokens") or 0) + int(session.get("output_tokens") or 0),
        "prompts": sum(1 for each in fold.turns if each.origin == "human"),
        "closing": bool(turn.closing and turn.closing.tail.strip()),
        "request": bool(turn.request),
    }


def observe_codex(rack: Any, turn: Turn, config_dir: Path) -> Seen:
    """Read a Codex turn back: the sealed row, the recorder, the driver's report, and the rollout
    through the bridge's own readers."""
    from tldrack.codex_closing import NO_TURN, fold_codex_turn
    from tldrack.codex_rollout import read_codex_records
    from tldrack.ledger.codex_fold import fold_codex

    row, states = _row_and_states(rack, turn)
    hooks = read_records(turn.record_file)
    report = _read_json(turn.codex_file)
    entries: list[dict[str, Any]] = []
    named = {path for hook in hooks if isinstance(path := hook.get(KEPT_VALUE), str)}
    for path in sorted(named):
        entries = list(read_codex_records(path, str(config_dir), turn.session_id, ROLLOUT_MAX_BYTES))
        if entries:
            break
    read = NO_TURN
    for entry in entries:
        read = fold_codex_turn(read, entry)
    folded = fold_facts(fold_codex(json.dumps(entry).encode() for entry in entries), read, turn.session_id)
    try:
        stderr = turn.debug_file.read_text(errors="replace")
    except OSError:
        stderr = ""
    leaks = [str(leak) for leak in report.get("leaks") or []]
    if report.get("status") is not None:  # the turn ran: its hook runs are audited too
        recorded = [str(hook.get("event")) for hook in hooks]
        leaks += audit_codex_runs(report.get("runs") or [], stderr, recorded)
    return Seen(
        cli=turn.kind,
        version=turn.version,
        states=states,
        model=row.get("model"),
        usage=row.get("usage"),
        transcript_model=folded["model"],
        hooks=[{key: hook.get(key) for key in ("event", "name", "keys")} for hook in hooks],
        leaks=leaks,
        rollout=[rollout_shape(entry) for entry in entries] if entries else None,
        folded=folded,
    )


def forget_turn(turn: Turn, config_dir: Path) -> list[str]:
    """Remove what the CLI wrote under its config dir for this turn, found by the session id this
    script chose and nothing else; returns what was removed. Directories only when empty, save the
    per-session ones named by that id."""
    sid = str(uuid.UUID(turn.session_id))  # a uuid, never a path fragment
    config = Path(os.path.realpath(config_dir))
    removed: list[str] = []
    for project in sorted((config / "projects").glob(f"*/{sid}.jsonl")):
        project.unlink()
        removed.append(str(project))
        own = project.parent / sid
        if own.is_dir():
            shutil.rmtree(own)
            removed.append(str(own))
        for empty in (project.parent / "memory", project.parent):
            try:
                empty.rmdir()
                removed.append(str(empty))
            except OSError:
                pass
    for folder in ("session-env", "file-history", "tasks", "todos"):
        own = config / folder / sid
        if own.is_dir():
            shutil.rmtree(own)
            removed.append(str(own))
    return removed


# -- the run --------------------------------------------------------------------------------------


#: Folders of a Codex home whose files are per-session rollouts: `home_changes` counts their changes as
#: one line, since every other Codex session on the machine writes there too (and this turn's rollout
#: is gone by the time the home is listed again).
ROLLOUT_FOLDERS = ("sessions", "archived_sessions")


def home_files(root: Path) -> dict[str, tuple[int, int]]:
    """Every file under `root`, by its path relative to it: (size, mtime in ns). Names and sizes
    only: nothing is opened. Links are not followed."""
    found: dict[str, tuple[int, int]] = {}
    for folder, _dirs, files in os.walk(root):
        for name in files:
            path = os.path.join(folder, name)
            try:
                stat = os.lstat(path)
            except OSError:
                continue
            found[os.path.relpath(path, root)] = (stat.st_size, stat.st_mtime_ns)
    return found


def home_changes(before: Mapping[str, tuple[int, int]], after: Mapping[str, tuple[int, int]]) -> list[str]:
    """What changed between two `home_files` listings, one line a file (`+` new, `-` gone, `~`
    written), the rollout folders' changes as one count. Pure."""
    lines, rollouts = [], 0
    for rel in sorted(set(before) | set(after)):
        old, new = before.get(rel), after.get(rel)
        if old == new:
            continue
        if Path(rel).parts[0] in ROLLOUT_FOLDERS:
            rollouts += 1
        elif old is None and new is not None:
            lines.append(f"+ {rel} ({new[0]} bytes)")
        elif new is None:
            lines.append(f"- {rel}")
        else:
            lines.append(f"~ {rel} ({new[0] - old[0]:+d} bytes)")
    if rollouts:
        lines.append(f"~ {rollouts} rollout file(s) under {' or '.join(ROLLOUT_FOLDERS)}")
    return lines


def settle_refusal(settle: float, births: bool, budget: float = TURN_BUDGET_SECONDS) -> str | None:
    """Why no turn may run: the ledger ingest would not leave this turn's files alone for as long as they
    can stand (§ THE LEDGER NEVER SEES THE TURN). `births`: whether it reads a file's birth time here.
    None when it does and the budget fits inside the settle time. Pure."""
    if not births:
        return "the ledger ingest reads no file's birth time on this machine, so it holds no new file back: no turn was spent"
    if budget < settle:
        return None
    return (
        f"the ledger ingest leaves a new file alone for {settle:.0f}s and this turn's files may stand {budget:.0f}s,"
        " so a ledger pass could keep them: no turn was spent"
    )


def outlived_settle(elapsed: float, settle: float) -> str | None:
    """A LEAK line when the turn's files stood as long as the ledger's settle time or longer. Pure."""
    if elapsed < settle:
        return None
    return f"the turn's files stood {elapsed:.0f}s, not under the ledger's {settle:.0f}s settle time: a ledger pass may hold them"


def live_session_names(port: int = LIVE_STATUS_PORT) -> list[str] | None:
    """The live rack's `/snapshot` session names, read only; None when nothing answers."""
    try:
        rows = _get_json(port, "/snapshot", timeout=5).get("sessions") or []
    except (OSError, ValueError, AttributeError):
        return None
    return sorted(str(row.get("session")) for row in rows if isinstance(row, dict) and row.get("session"))


def wait_for_ports(
    held: Callable[[], list[str]],
    *,
    looks: int = PORT_LOOKS,
    pause: float = PORT_LOOK_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    say: Callable[[str], None] = print,
) -> list[str]:
    """Look at the dev ports until `held` answers nothing, at most `looks` more times `pause` apart;
    returns what still holds one (empty: free). Only looks: never stops anything."""
    taken = held()
    for look in range(looks):
        if not taken:
            break
        say(f"drift: a dev port is held ({'; '.join(taken)}): looking again in {pause:.0f}s ({look + 1}/{looks})")
        sleep(pause)
        taken = held()
    return taken


def refused(reason: object) -> int:
    print(f"drift: refused: {reason}", file=sys.stderr)
    return 2


def drift_run(kind: str, port: int, status_port: int, *, keep: bool = False) -> int:
    """Start a sealed rack, run one turn in it, check it, stop the rack. 0 pass, 1 drift, 2 refused."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import dev_rack
    from tldrack.ledger.ingest import SETTLE_SECONDS, birth_time

    config_dir = Path.home() / (".claude" if kind == "claude" else ".codex")
    # The volume the turn's files are born on: the config dir, or the home that will hold it.
    births = birth_time((config_dir if config_dir.is_dir() else Path.home()).stat()) is not None
    refusal = settle_refusal(SETTLE_SECONDS, births=births)
    if refusal:
        return refused(refusal)
    print(f"drift: {kind} {cli_versions([kind])[kind] or 'not installed'}")
    taken = wait_for_ports(lambda: dev_rack.ports_held(port, status_port))
    if taken:
        return refused(f"a dev port is still held, and is not this run's to stop: {'; '.join(taken)}")
    before = live_session_names()
    tldrack = Path(sys.executable).with_name("tldrack")
    root = dev_rack._short_root("drift-")
    rack = None
    home_before = home_files(config_dir) if kind == "codex" else None
    problems: list[str] = []
    turn = None
    turn_started = time.time()
    try:
        rack = dev_rack.start(root, port, status_port, tldrack=[str(tldrack) if tldrack.exists() else "tldrack"])
        turn_started = time.time()
        turn = run_turn(kind, rack)
        seen = observe(rack, turn, config_dir)
        problems = check(seen, known_for(kind))
        if turn.exit_code != 0:
            problems.append(f"FAIL ({kind} {turn.version}): the CLI exited {turn.exit_code}")
        if kind == "codex":
            report = _read_json(turn.codex_file)
            if report.get("error"):
                problems.append(f"FAIL ({kind} {turn.version}): the app-server driver stopped: {report['error']}")
            if report.get("status") not in (None, "completed"):
                problems.append(f"FAIL ({kind} {turn.version}): the turn ended {report['status']!r}")
            print(
                f"drift: codex ran {len(report.get('runs') or [])} hooks, all from: {sorted({str(r.get('source')) for r in report.get('runs') or []})}"
            )
        keys = sorted({key for hook in seen.hooks for key in (hook.get("keys") or {})})
        print(f"drift: {len(seen.hooks)} hooks arrived: {', '.join(str(h.get('name')) for h in seen.hooks)}")
        print(f"drift: keys seen: {', '.join(keys)}")
    except (Refused, dev_rack.RackError) as exc:
        return refused(exc)
    finally:
        # The rack stops first: the CLI that wrote the turn's files dies with it, so none is written again.
        left = dev_rack.stop(rack) if rack is not None else []
        if left:
            problems.append(f"FAIL: the sealed rack did not stop: {left}")
        if turn is not None:
            if kind == "claude":
                removed = forget_turn(turn, config_dir)
            else:
                flags = _read_json(turn.codex_file).get("flags")
                removed, leaks = forget_codex_turn(turn, config_dir, flags) if turn.session_id and flags else ([], [])
                problems += [f"LEAK ({kind} {turn.version}): {leak}" for leak in leaks]
            outlived = outlived_settle(time.time() - turn_started, SETTLE_SECONDS)
            if outlived:
                problems.append(f"LEAK ({kind} {turn.version}): {outlived}")
            for path in removed:
                print(f"drift: removed {path.replace(str(Path.home()), '~')}")
            for scratch in (turn.debug_file, turn.folder / "out.txt"):
                scratch.unlink(missing_ok=True)
        if remove_work_dir(work_dir(kind)):  # after the stop: the pane's shell stood in it
            print("drift: removed the turn's working directory")
        if home_before is not None:
            changed = home_changes(home_before, home_files(config_dir))
            print(f"drift: left under the codex home ({len(changed)} changes, other sessions' included):")
            for line in changed:
                print(f"drift:   {line}")
    after = live_session_names()
    if before is None or after is None:
        print("drift: the live rack did not answer, so its session names were not compared")
    elif any(name.startswith("drift-") for name in set(after) - set(before)):
        problems.append(f"LEAK: the live rack gained a drift session: {sorted(set(after) - set(before))}")
    elif before != after:
        print(
            f"drift: the live rack's sessions changed meanwhile, none a drift session: +{sorted(set(after) - set(before))} -{sorted(set(before) - set(after))}"
        )
    else:
        print(f"drift: the live rack's {len(after)} session names are the same before and after")
    problems, known_lines = settle_known(problems)
    for line in [*known_lines, *problems]:
        print(line)
    if not problems:
        print(f"drift: {kind} — no drift")
        if not keep:
            shutil.rmtree(root, ignore_errors=True)
        return 0
    print(f"drift: the sealed root (shapes only) is kept at {root}")
    return 1


def _bridge_importable() -> bool:
    try:
        import tldrack.main  # noqa: F401
    except ImportError:
        return False
    return True


def main(argv: Sequence[str] | None = None) -> int:
    args_in = list(sys.argv[1:] if argv is None else argv)
    if args_in[:1] == ["record"] and len(args_in) == 3:
        record(Path(args_in[1]), args_in[2], sys.stdin)
        return 0
    if args_in[:1] == ["codex-turn"] and len(args_in) == 2:
        return codex_turn(Path(args_in[1]))
    parser = argparse.ArgumentParser(
        description="One real agent-CLI turn into a sealed rack, checked for upstream drift.",
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--cli", choices=KINDS, default="claude")
    parser.add_argument("--versions", action="store_true", help="print each CLI's version and stop; spends nothing")
    parser.add_argument("--port", type=int, default=7781)
    parser.add_argument("--status-port", type=int, default=7791)
    parser.add_argument("--keep", action="store_true", help="keep the sealed root after a clean run")
    args = parser.parse_args(args_in)
    if args.versions:
        print(json.dumps(cli_versions(), indent=2))
        return 0
    if not _bridge_importable():
        if os.environ.get(REEXEC_MARK):
            print("drift: the bridge does not import even under its own environment", file=sys.stderr)
            return 2
        argv_uv = ["uv", "run", "--quiet", "--project", str(BRIDGE), "python", str(SCRIPT), *args_in]
        return subprocess.run(argv_uv, env={**os.environ, REEXEC_MARK: "1"}, check=False).returncode
    return drift_run(args.cli, args.port, args.status_port, keep=args.keep)


if __name__ == "__main__":
    sys.exit(main())
