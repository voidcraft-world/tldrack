"""Upstream drift: one real turn of the installed agent CLI, inside a sealed rack, read back the way
the bridge reads it. A CLI that renames a hook event, retypes a payload key or adds one the rack has
never seen is caught here, on this Mac, before a row on the operator's page quietly stops changing.

    python3 scripts/drift.py --cli claude      # one short turn ("reply with the word ok"); exit 1 on DRIFT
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
   hooks: the bridge's own http relay (`main.hook_http_entry`) aimed at the SEALED status port with
   the session named in the URL, and a recorder (`record`) that keeps key names and value types only.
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

Codex is refused (`CodexRefused`): its hooks live only in `$CODEX_HOME/hooks.json`, which is the live
configuration, and another `CODEX_HOME` would need a copy of its login. `cli_versions` still reads it.

WHAT IS KEPT. Nothing of the turn but key names and value types (`shape`). The CLI's output and debug
log stay in the sealed root, which is removed after a clean run; the transcript and the per-session
directories the CLI wrote under its config dir are removed by `forget_turn`, by the session id this
script chose. The turn always runs in one fixed folder (`WORK_DIR_NAME`): a CLI that keeps a line per
working directory in its own `.claude.json` then has one line to reuse, never one more per run.

ONE KNOWN WAY OUT. The live bridge's ledger ingest (`bridge/tldrack/ledger/scheduler.py`, every 15
minutes, or at once on INGEST NOW) walks every `~/.claude*/projects/` (`ledger/ingest.py`
`discover_roots`). A tick that walks past the transcript in the seconds it exists archives it, and
the ledger keeps what it archived after the file is gone (`gone_at`). Switching that loop off would
be a change to the live rack, which this script never makes.

The module's top is stdlib only: the recorder runs as `python3 -I` from the CLI's hook, and the tests
import `check` with no project installed. Everything that needs the bridge imports it where it is used;
run from a plain `python3`, `main` re-runs itself under the bridge's environment (`uv run`).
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

#: The events a plain one-turn, no-tool run always fires, by kind (measured on claude 2.1.336).
EXPECTED_EVENTS = {"claude": ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd")}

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
    "task_id": "str",  # tasks.py
    "task_subject": "str",  # tasks.py
    "task_description": "str",  # tasks.py
    "model": "str",  # main.py: a payload's own model, when no transcript is allowlisted
    "turn_id": "str",  # codex_rollout.py
}
#: Keys a CLI sends that no parser reads, each measured on a real turn: known, so not drift.
KNOWN_EXTRAS = frozenset(
    {
        "prompt_id",  # claude 2.1.336, from UserPromptSubmit on
        "effort",  # claude 2.1.336, Stop
        "stop_hook_active",  # claude 2.1.336, Stop
        "last_assistant_message",  # claude 2.1.336, Stop: the transcript is what the bridge reads
        "background_tasks",  # claude 2.1.336, Stop
        "session_crons",  # claude 2.1.336, Stop
    }
)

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


KNOWN_DRIFT = (
    KnownDrift(
        id="sessionstart-http-skipped",
        line="the CLI skips the bridge's http relay for SessionStart: HTTP hooks are not supported for SessionStart",
        fixed_by="a bridge step: relay Claude's SessionStart by command (main.py build_hooks_settings)",
    ),
)


class CodexRefused(RuntimeError):
    """No way found to keep a codex turn off the live configuration (module docstring § THE SEAL)."""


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
    arrived = []
    for hook in seen.hooks:
        registered, name, keys = hook.get("event"), hook.get("name"), hook.get("keys")
        if not isinstance(keys, dict):
            problems.append(f"DRIFT ({who}): the {registered} hook's payload is not a JSON object")
            continue
        if name != registered:
            problems.append(f"DRIFT ({who}): the hook registered as {registered} arrived named {name!r}")
        if name not in known.events:
            problems.append(f"DRIFT ({who}): event {name!r} arrived and HOOK_STATES does not know it")
        arrived.append(name)
        for key, kind in sorted(keys.items()):
            if key in known.parsed:
                want = known.parsed[key]
                if want is not None and kind != want:
                    problems.append(f"DRIFT ({who}): {name} key {key!r} is {kind}; the bridge reads it as {want}")
            elif key not in known.extras:
                problems.append(f"DRIFT ({who}): {name} key {key!r} ({kind}) is neither parsed nor a known extra")
    for event in known.expected:
        if event not in arrived:
            problems.append(f"DRIFT ({who}): no {event} hook arrived (renamed or removed upstream?)")
    if not went_busy_then_free(seen.states):
        problems.append(f"FAIL ({who}): the sealed row did not go busy and then free (states seen: {seen.states})")
    if not seen.model:
        problems.append(f"FAIL ({who}): the sealed row's model is not set")
    if _tokens(seen.usage) <= 0:
        problems.append(f"FAIL ({who}): the sealed row's usage holds no tokens")
    if seen.transcript_model != seen.model:
        problems.append(f"FAIL ({who}): the transcript parses to model {seen.transcript_model!r}, the row says {seen.model!r}")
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
    relay_entry: Callable[[int, str], dict[str, Any]],
    status_port: int,
    session: str,
    events: Iterable[str],
    record_file: Path,
    script: Path = SCRIPT,
) -> dict[str, Any]:
    """The only settings the turn loads: per event, the bridge's own relay entry aimed at the sealed
    status port with `session` named in its URL, then the recorder. Refuses the live port."""
    if status_port == LIVE_STATUS_PORT:
        raise Refused(f"port {status_port} is the live rack's status port")
    hooks: dict[str, Any] = {}
    for event in dict.fromkeys(events):
        relay = dict(relay_entry(status_port, event))
        relay["url"] = f"{relay['url']}&{urllib.parse.urlencode({'session': session})}"
        recorder = {"type": "command", "command": recorder_command(script, record_file, event), "timeout": 10}
        hooks[event] = [{"hooks": [relay, recorder]}]
    return {"hooks": hooks}


def turn_env(clean: Mapping[str, str], tmux_tmpdir: str, shed: Iterable[str] = ()) -> dict[str, str]:
    """The CLI's whole environment: `clean` (the one `up` gives a bridge, `ensure.clean_env`) without
    the rack's own variables, a tmux identity, a config dir or anything in `shed`, plus the sealed
    `TMUX_TMPDIR`, so a tmux call the CLI makes lands on the sealed server. Pure."""
    drop = {"TMUX", "TMUX_PANE", "CLAUDE_CONFIG_DIR", *shed}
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
    session_id: str
    folder: Path
    exit_code: int | None
    work: Path | None = None

    @property
    def record_file(self) -> Path:
        return self.folder / RECORD_FILE

    @property
    def debug_file(self) -> Path:
        return self.folder / "debug.log"


def _get_json(port: int, route: str, timeout: float = 10.0) -> Any:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{route}", timeout=timeout) as resp:
        return json.loads(resp.read())


def run_turn(kind: str, rack: Any, *, timeout: float = TURN_TIMEOUT_SECONDS) -> Turn:
    """One short real turn of the installed `kind` CLI, in a session on `rack`'s sealed tmux server,
    with hooks that post to its sealed status port only. Returns once the CLI has exited."""
    if kind == "codex":
        raise CodexRefused(
            "codex reads hooks only from $CODEX_HOME/hooks.json, the live configuration, and another"
            " CODEX_HOME would need a copy of its login: no codex turn is run"
        )
    if kind != "claude":
        raise Refused(f"unknown CLI kind {kind!r}")
    preflight()
    from tldrack.ensure import clean_env
    from tldrack.main import hook_http_entry
    from tldrack.profiles import SHED_ENV

    known = known_for(kind)
    session = f"drift-{kind}"
    session_id = str(uuid.uuid4())
    folder = Path(rack.root) / "drift"
    folder.mkdir(parents=True, mode=0o700)
    work = fresh_work_dir(work_dir(kind))
    turn = Turn(kind, version_number(cli_versions([kind])[kind]), session, session_id, folder, None, work)
    settings = folder / "settings.json"
    events = [*known.events, *known.expected]
    settings.write_text(json.dumps(turn_settings(hook_http_entry, rack.status_port, session, events, turn.record_file), indent=2))
    sealed = rack.env()
    env = turn_env(clean_env(dict(os.environ), str(Path.home())), sealed["TMUX_TMPDIR"], SHED_ENV)
    exit_file = folder / "exit"
    argv = turn_argv(settings, session_id, turn.debug_file)
    # The pane outlives the CLI, so the row stays a live session until the rack stops.
    script = (
        f"env -i {shlex.join(f'{k}={v}' for k, v in sorted(env.items()))} {shlex.join(argv)}"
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
    deadline = time.monotonic() + timeout
    while not exit_file.exists() and time.monotonic() < deadline:
        time.sleep(0.25)
    try:
        turn.exit_code = int(exit_file.read_text().strip())
    except (OSError, ValueError):
        turn.exit_code = None
    return turn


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


def observe(rack: Any, turn: Turn, config_dir: Path) -> Seen:
    """Read the turn back off the sealed rack, the recorder and the transcript."""
    from tldrack.transcript import scan_lines

    activity = _get_json(rack.status_port, "/activity?limit=500").get("entries") or []
    mine = sorted(
        (e for e in activity if isinstance(e, dict) and e.get("session") == turn.session), key=lambda e: e.get("ts") or 0
    )
    rows = _get_json(rack.status_port, "/snapshot").get("sessions") or []
    row = next((r for r in rows if isinstance(r, dict) and r.get("session") == turn.session), {})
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
    leaks += audit_debug_log(debug, [str(turn.record_file), f"http://127.0.0.1:{rack.status_port}/hook?"])
    return Seen(
        cli=turn.kind,
        version=turn.version,
        states=[str(e.get("to_state")) for e in mine],
        model=row.get("model"),
        usage=row.get("usage"),
        transcript_model=transcript_model,
        hooks=[{key: hook.get(key) for key in ("event", "name", "keys")} for hook in hooks],
        leaks=leaks,
        skips=skipped_relays(debug),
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


def drift_run(kind: str, port: int, status_port: int, *, keep: bool = False) -> int:
    """Start a sealed rack, run one turn in it, check it, stop the rack. 0 pass, 1 drift, 2 refused."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import dev_rack

    print(f"drift: {kind} {cli_versions([kind])[kind] or 'not installed'}")
    taken = wait_for_ports(lambda: dev_rack.ports_held(port, status_port))
    if taken:
        print(f"drift: refused: a dev port is still held, and is not this run's to stop: {'; '.join(taken)}", file=sys.stderr)
        return 2
    before = live_session_names()
    tldrack = Path(sys.executable).with_name("tldrack")
    root = dev_rack._short_root("drift-")
    rack = None
    config_dir = Path.home() / ".claude"
    problems: list[str] = []
    turn = None
    try:
        rack = dev_rack.start(root, port, status_port, tldrack=[str(tldrack) if tldrack.exists() else "tldrack"])
        turn = run_turn(kind, rack)
        seen = observe(rack, turn, config_dir)
        problems = check(seen, known_for(kind))
        if turn.exit_code != 0:
            problems.append(f"FAIL ({kind} {turn.version}): the CLI exited {turn.exit_code}")
        keys = sorted({key for hook in seen.hooks for key in (hook.get("keys") or {})})
        print(f"drift: {len(seen.hooks)} hooks arrived: {', '.join(str(h.get('name')) for h in seen.hooks)}")
        print(f"drift: keys seen: {', '.join(keys)}")
    except (CodexRefused, Refused, dev_rack.RackError) as exc:
        print(f"drift: refused: {exc}", file=sys.stderr)
        return 2
    finally:
        if turn is not None:
            for path in forget_turn(turn, config_dir):
                print(f"drift: removed {path.replace(str(Path.home()), '~')}")
            for scratch in (turn.debug_file, turn.folder / "out.txt"):
                scratch.unlink(missing_ok=True)
        left = dev_rack.stop(rack) if rack is not None else []
        if left:
            problems.append(f"FAIL: the sealed rack did not stop: {left}")
        if remove_work_dir(work_dir(kind)):  # after the stop: the pane's shell stood in it
            print("drift: removed the turn's working directory")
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
    if args.cli == "codex":
        try:
            run_turn("codex", None)
        except CodexRefused as exc:
            print(f"drift: refused: {exc}", file=sys.stderr)
            return 2
    if not _bridge_importable():
        if os.environ.get(REEXEC_MARK):
            print("drift: the bridge does not import even under its own environment", file=sys.stderr)
            return 2
        argv_uv = ["uv", "run", "--quiet", "--project", str(BRIDGE), "python", str(SCRIPT), *args_in]
        return subprocess.run(argv_uv, env={**os.environ, REEXEC_MARK: "1"}, check=False).returncode
    return drift_run(args.cli, args.port, args.status_port, keep=args.keep)


if __name__ == "__main__":
    sys.exit(main())
