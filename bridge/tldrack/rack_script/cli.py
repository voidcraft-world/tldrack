"""`tldrack run FILE [ARGS]...` (or a script on stdin): run one Node script in this shell and print one envelope.

Experimental and off (the package docstring). The command is hidden, and it prints and runs nothing
until the bridge says this pane may (`GET /script-runs/access`: the rack's switch, then this
session's own opt-in, `trial.py`): a bridge that refuses, or none answering, is exit 3 with the
reason, no API printed and no Node started. `--api` asks the same question, so a session the runner
is off for never learns the API from here either. Exit 0 is a run that returned a result; exit 1 a
run that did not.

WHERE IT RUNS. Node runs here, in the agent's shell, as that shell's user, with its environment and
working directory: no sandbox is promised, and none is added. The bridge only records that a run
started and how it ended (`script_runs.py`).

THE SCRIPT is a function body that returns its result, or an ES module whose default export is the
result (`runner.mjs` owns how the two are told apart). It holds `rack`, the typed rack API
(`rack.mjs`; `--api` prints its types, `rack.d.ts`), `args`, the words after FILE, and `scratch_dir`.
It is copied into the run's scratch directory as `script.mjs` and run from there, so a file and a
heredoc behave the same and the directory keeps exactly what ran. Import other files by absolute
path. At most `script_runs.MAX_SCRIPT_BYTES` of UTF-8; `args` at most `MAX_ARGS` words and
`MAX_ARGS_BYTES` in all.

THE RACK'S CONTEXT (`rack_context`) is resolved here, once the bridge has said yes, and handed to Node
in `runner.CONTEXT_ENV`, never written to a file: the run's id (what its trace posts name), the status
port, this pane and its session, whether
this session is a LEAD (the bridge's word, `GET /lead/state?session=`; with no answer, whether this
shell holds a lead's key), its run, and the run's deadline, which every wait is clamped to. The lead's
key is NOT in it: a LEAD's run serves `lead_relay.py`, which adds the key in this process, and the
context names only that relay's socket (`lead_socket`), so a script never holds the key.

LIMITS. `--timeout` is whole seconds, default 100, more than 0 and under 600
(`script_runs.timeout_error`). Node starts in a process group of its own. At the deadline the
group gets SIGTERM, and SIGKILL `KILL_GRACE_SECONDS` later if anything in it still runs: the
outcome is `timeout`. When Node exits on its own, whatever it left running in its group is killed
before the run reports, so a child the script spawned never outlives the run. (A child that leaves
the group on purpose, with `setsid`, is beyond this reach.) SIGINT, SIGTERM or SIGHUP to this
command does the same and reports `killed`.

WHAT THE BRIDGE IS TOLD: at the start the script's size, its SHA-256 and its absolute path (none for
stdin); at the end how it ended, its byte counts and `context_bytes`, the envelope as printed. The
runner reports its trace on its own (`trace.mjs`). The bridge reads the source only from the run's own
copy, and only when its hash still matches (`script_runs.py` § The source stays where it is).

WHERE A RUN'S FILES GO: `<state>/script-runs/<run id>/`, readable by this account only, holding
`script.mjs`, `stdout.log`, `stderr.log` and `result.json` or `error.json`. Each log keeps its first
`LOG_MAX_BYTES`; the byte counts are of everything printed. The newest `KEEP_RUN_DIRS` directories
are kept: a run makes room for itself by removing the oldest, and nothing else ever removes one.
None of these files, and no path to them, is sent to the bridge.

THE ENVELOPE is one JSON object on stdout, whatever happened once a run started, and it stays
small whatever the script did, because it is what enters the agent's context:

    {"run", "outcome": "ok" | "error" | "timeout" | "killed", "seconds", "timeout_s",
     "result"            only when the result is at most RESULT_INLINE_MAX bytes,
     "result_path", "result_bytes"   whenever there is a result,
     "error": {name, message, stack}  on error, each cut to its cap,
     "exit_code", "signal",           how Node ended,
     "stderr_tail"                    the last TAIL_BYTES of stderr when the run failed,
     "logs": {"dir", "stdout_bytes", "stderr_bytes"},
     "recorded": false                only when the bridge did not take the end,
     "trimmed": [...]                 the parts dropped to stay under ENVELOPE_MAX, if any}

A large result is never inlined: read it from `result_path` with what you need of it.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from types import FrameType
from typing import IO, Any
from urllib.parse import urlencode

import click

from tldrack import mission_cli
from tldrack.lead.keys import own_key
from tldrack.rack_script import MIN_NODE_MAJOR, node_supported, node_version
from tldrack.rack_script.lead_relay import LeadRelay
from tldrack.rack_script.script_runs import (
    DEFAULT_TIMEOUT_SECONDS,
    ERROR,
    KILLED,
    MAX_SCRIPT_BYTES,
    OK,
    RUN_ID,
    TIMEOUT,
    runs_root,
    timeout_error,
)

RUNNER = Path(__file__).with_name("runner.mjs")
#: The rack API's types: what `--api` prints, and what the API is held to (rack.mjs).
RACK_TYPES = Path(__file__).with_name("rack.d.ts")
#: runner.mjs `CONTEXT_ENV`.
CONTEXT_ENV = "TLDRACK_RACK_CONTEXT"
#: `args`: an environment variable carries them, so they stay small.
MAX_ARGS = 64
MAX_ARGS_BYTES = 32 * 1024
RESULT_INLINE_MAX = 8 * 1024
#: The envelope's ceiling, as printed. Its parts are capped below it; `bounded` holds it whatever escaping does.
ENVELOPE_MAX = 16 * 1024
#: What `bounded` drops first when the printed envelope would pass its ceiling.
TRIM_ORDER = ("stderr_tail", "error.stack", "result", "error.message")
LOG_MAX_BYTES = 4 * 1024 * 1024
TAIL_BYTES = 1024
ERROR_MESSAGE_MAX = 1024
ERROR_STACK_MAX = 2048
KILL_GRACE_SECONDS = 2.0
POLL_SECONDS = 0.05
KEEP_RUN_DIRS = 50
#: Asked before anything is printed or run (script_runs.py `allowed`).
ACCESS_ROUTE = "/script-runs/access"
#: The bridge calls are quick; a run's own length is the timeout's business, not theirs.
BRIDGE_TIMEOUT_SECONDS = 5
EXIT_FAILED, EXIT_REFUSED = 1, 3
#: The signals that stop this command, and with it the run.
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class Refused(click.ClickException):
    """No run: the runner is off, the bridge is not there to ask, or this shell cannot run Node."""

    exit_code = EXIT_REFUSED


def read_script(file: str | None, stdin: IO[bytes]) -> tuple[str, str]:
    """`(text, source)`: FILE, or stdin when FILE is absent or `-`."""
    if file in (None, "-"):
        if stdin.isatty():
            raise click.UsageError("give a FILE, or pipe a script on stdin")
        raw, source = stdin.read(MAX_SCRIPT_BYTES + 1), "stdin"
    else:
        try:
            with open(file, "rb") as handle:
                raw = handle.read(MAX_SCRIPT_BYTES + 1)
        except OSError as exc:
            raise click.UsageError(f"cannot read {file}: {exc.strerror or exc}") from exc
        source = "file"
    if not raw.strip():
        raise click.UsageError("the script is empty")
    if len(raw) > MAX_SCRIPT_BYTES:
        raise click.UsageError(f"the script is over {MAX_SCRIPT_BYTES} bytes")
    try:
        return raw.decode("utf-8"), source
    except UnicodeDecodeError as exc:
        raise click.UsageError("the script is not UTF-8") from exc


def bridge_call(path: str, body: dict | None = None) -> dict:
    """One call to the bridge (a GET without `body`); every failure a `Refused` that says why."""
    try:
        return mission_cli.call(
            path, body, missing="this bridge has no script runner: update and restart it", timeout=BRIDGE_TIMEOUT_SECONDS
        )
    except click.ClickException as exc:
        raise Refused(exc.message) from exc


def require_access() -> None:
    """Raise `Refused` unless the bridge says this pane may run a script now (module docstring)."""
    bridge_call(ACCESS_ROUTE)


def run_dir(run_id: str) -> Path:
    """The run's own scratch directory, made private; the oldest beyond `KEEP_RUN_DIRS` make room."""
    root = runs_root()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    prune(root, KEEP_RUN_DIRS - 1)
    directory = root / run_id
    directory.mkdir(mode=0o700)
    return directory


def prune(root: Path, keep: int) -> None:
    """Remove all but the newest `keep` run directories under `root`. Only names a run id could have."""
    found = []
    for entry in root.iterdir():
        if RUN_ID.fullmatch(entry.name) and entry.is_dir() and not entry.is_symlink():
            try:
                found.append((entry.stat().st_mtime, entry))
            except OSError:
                continue
    for _, entry in sorted(found, reverse=True)[max(keep, 0) :]:
        shutil.rmtree(entry, ignore_errors=True)


@dataclass
class CappedLog:
    """Copies one of Node's pipes to a file, keeping the first `cap` bytes and counting all of them."""

    path: Path
    cap: int = LOG_MAX_BYTES
    total: int = 0
    tail: bytes = b""
    _thread: threading.Thread | None = field(default=None, repr=False)

    def follow(self, pipe: IO[bytes]) -> None:
        def copy() -> None:
            with open(self.path, "wb") as out, pipe:
                for chunk in iter(lambda: pipe.read1(65536), b""):  # type: ignore[attr-defined]
                    room = self.cap - self.total
                    if room > 0:
                        out.write(chunk[:room])
                    self.total += len(chunk)
                    self.tail = (self.tail + chunk)[-TAIL_BYTES:]

        self._thread = threading.Thread(target=copy, daemon=True)
        self._thread.start()

    def join(self, timeout: float = 2.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout)


def args_error(args: tuple[str, ...]) -> str | None:
    """Why the script's words are refused, or None."""
    if len(args) > MAX_ARGS:
        return f"at most {MAX_ARGS} words after the script"
    if sum(len(word.encode()) for word in args) > MAX_ARGS_BYTES:
        return f"the words after the script are over {MAX_ARGS_BYTES} bytes"
    return None


def lead_view(session: str) -> dict | None:
    """The bridge's word on whether `session` is a LEAD, and its run (`GET /lead/state?session=`); None when it
    gave none (an older bridge, no LEAD store, no answer)."""
    try:
        view = mission_cli.call(f"/lead/state?{urlencode({'session': session})}", timeout=BRIDGE_TIMEOUT_SECONDS)
    except click.ClickException:
        return None
    return view if isinstance(view.get("lead"), bool) else None


def rack_context(timeout_s: int, args: tuple[str, ...], run_id: str | None = None) -> tuple[dict[str, Any], str | None]:
    """What rack.mjs needs to speak for this pane (module note), and, apart from it, the lead's key when this
    session is the lead and this shell holds one: the relay's, never the script's. Resolved after the start was
    allowed, so a refused run makes no call of its own."""
    try:
        session, lineage = mission_cli.own_session(), mission_cli.own_lineage()
    except (OSError, subprocess.SubprocessError):  # a tmux that does not answer: a script with no session of its own
        session, lineage = None, None
    key = own_key(lineage)
    view = lead_view(session) if session is not None else None
    lead = view["lead"] if view is not None else key is not None
    run = view.get("run") if view is not None and isinstance(view.get("run"), str) else None
    context = {
        "v": 1,
        "run_id": run_id,
        "port": mission_cli.status_port(),
        "pane": os.environ.get("TMUX_PANE") or None,
        "session": session,
        "role": "lead" if lead else "other",
        "run": run,
        "lead_socket": None,
        "deadline_ms": int(time.time() * 1000) + timeout_s * 1000,
        "args": list(args),
    }
    return context, key if lead else None


def kill_group(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


#: `os.waitid`, which Python offers on macOS only from 3.13; None where it is missing.
_WAITID: Callable[..., object] | None = getattr(os, "waitid", None)


def exited(child: subprocess.Popen[bytes]) -> bool:
    """Whether the child has exited, WITHOUT reaping it where the system allows: while it is unreaped
    its pid, which is also its process group's id, cannot be handed to another process, so killing
    the group after it stays safe. Without `waitid` the child is reaped here, and the group is killed
    microseconds later: a pid reused inside that window is the one gap left."""
    if _WAITID is None:
        return child.poll() is not None
    try:
        return _WAITID(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is not None
    except ChildProcessError:
        return True


@dataclass
class Ended:
    outcome: str
    exit_code: int | None
    signal: str | None
    seconds: float


def supervise(
    argv: list[str],
    timeout_s: int,
    stdout: CappedLog,
    stderr: CappedLog,
    *,
    interrupted: Callable[[], bool],
    clock: Callable[[], float] = time.monotonic,
    env: dict[str, str] | None = None,
) -> Ended:
    """Run `argv` in its own process group until it exits, the deadline passes or `interrupted()`;
    then take the whole group down and say how it ended (`outcome` is ok or error by exit status)."""
    started = clock()
    child = subprocess.Popen(
        argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, env=env
    )
    assert child.stdout is not None and child.stderr is not None
    stdout.follow(child.stdout)
    stderr.follow(child.stderr)
    stopped_by: str | None = None
    while not exited(child):
        if interrupted():
            stopped_by = KILLED
        elif clock() - started >= timeout_s:
            stopped_by = TIMEOUT
        if stopped_by is not None:
            kill_group(child.pid, signal.SIGTERM)
            grace_ends = clock() + KILL_GRACE_SECONDS
            while not exited(child) and clock() < grace_ends:
                time.sleep(POLL_SECONDS)
            break
        time.sleep(POLL_SECONDS)
    # Node has exited or is being stopped: nothing it started may outlive the run.
    kill_group(child.pid, signal.SIGKILL)
    code = child.wait()
    seconds = round(clock() - started, 3)
    stdout.join()
    stderr.join()
    signal_name = signal.Signals(-code).name if code < 0 else None
    exit_code = code if code >= 0 else None
    if stopped_by is not None:
        return Ended(stopped_by, exit_code, signal_name, seconds)
    return Ended(OK if code == 0 else ERROR, exit_code, signal_name, seconds)


def cut(text: object, limit: int) -> str | None:
    if not isinstance(text, str):
        return None
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[: limit - 3].decode("utf-8", "ignore") + "..."


def read_error(path: Path) -> dict[str, Any] | None:
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(body, dict):
        return None
    return {
        "name": cut(body.get("name"), 128) or "Error",
        "message": cut(body.get("message"), ERROR_MESSAGE_MAX) or "",
        "stack": cut(body.get("stack"), ERROR_STACK_MAX),
    }


def envelope(run_id: str, directory: Path, ended: Ended, timeout_s: int, stdout: CappedLog, stderr: CappedLog) -> dict[str, Any]:
    """The one answer a run prints: bounded by construction, whatever the script did."""
    result_path, error_path = directory / "result.json", directory / "error.json"
    outcome = ended.outcome
    answer: dict[str, Any] = {"run": run_id, "outcome": outcome, "seconds": ended.seconds, "timeout_s": timeout_s}
    has_result = outcome == OK and result_path.is_file()
    if outcome == OK and not has_result:
        # Exit 0 with no result: the script ended the process itself before it returned.
        outcome = answer["outcome"] = ERROR
        answer["error"] = {"name": "NoResult", "message": "the script exited before it returned a result", "stack": None}
    if has_result:
        size = result_path.stat().st_size
        answer["result_path"], answer["result_bytes"] = str(result_path), size
        if size <= RESULT_INLINE_MAX:
            answer["result"] = json.loads(result_path.read_text(encoding="utf-8"))
    elif outcome == ERROR and "error" not in answer:
        answer["error"] = read_error(error_path) or {
            "name": "Exited",
            "message": f"node ended with {ended.signal or f'exit status {ended.exit_code}'} and wrote no error",
            "stack": None,
        }
    answer["exit_code"], answer["signal"] = ended.exit_code, ended.signal
    if outcome != OK and stderr.tail:
        answer["stderr_tail"] = stderr.tail.decode("utf-8", "replace")
    answer["logs"] = {"dir": str(directory), "stdout_bytes": stdout.total, "stderr_bytes": stderr.total}
    return answer


def printed(answer: dict[str, Any]) -> str:
    return json.dumps(answer, ensure_ascii=False, separators=(",", ":"))


def bounded(answer: dict[str, Any]) -> str:
    """The envelope as printed, under `ENVELOPE_MAX`. Each part has its own cap, but JSON escaping
    can grow text up to six times (a control character), so past the ceiling the parts in
    `TRIM_ORDER` go, in that order, and `trimmed` names them. A result is never lost to this: its
    file and byte count stay."""
    text = printed(answer)
    for part in TRIM_ORDER:
        if len(text.encode()) <= ENVELOPE_MAX:
            break
        holder, _, key = part.rpartition(".")
        target = answer.get(holder) if holder else answer
        if not isinstance(target, dict) or target.get(key) is None:
            continue
        if holder:
            target[key] = None
        else:
            del target[key]
        answer.setdefault("trimmed", []).append(part)
        text = printed(answer)
    return text


class StopSignals:
    """While held, SIGINT, SIGTERM and SIGHUP mark the run interrupted instead of killing this
    command, so the run's process group is taken down and the end is still recorded."""

    def __init__(self) -> None:
        self.caught: int | None = None
        self._previous: dict[int, Any] = {}

    def __enter__(self) -> StopSignals:
        if threading.current_thread() is threading.main_thread():
            for sig in STOP_SIGNALS:
                self._previous[sig] = signal.signal(sig, self._catch)
        return self

    def _catch(self, signum: int, _frame: FrameType | None) -> None:
        self.caught = signum

    def __exit__(self, *_exc: object) -> None:
        for sig, previous in self._previous.items():
            signal.signal(sig, previous)


def run_script(
    text: str, source: str, timeout_s: int, args: tuple[str, ...] = (), script_path: str | None = None
) -> tuple[dict[str, Any], int]:
    """Ask, run, record. `(envelope, exit status)`; raises `Refused` when nothing ran. `script_path` is the
    file's absolute path, None for stdin."""
    node = shutil.which("node")
    version = node_version(node)
    raw = text.encode()
    started = bridge_call(
        "/script-runs/start",
        {
            "timeout_s": timeout_s,
            "source": source,
            "script_bytes": len(raw),
            "script_sha256": hashlib.sha256(raw).hexdigest(),
            "script_path": script_path,
        },
    )
    run_id = (started.get("run") or {}).get("id")
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise Refused("the bridge answered the start without a run id")
    # Held from here until the end is recorded: a stop that lands at any point kills the run's
    # group (or keeps it from starting) and is still reported, never left to read as lost.
    with StopSignals() as stops:
        try:
            directory = run_dir(run_id)
        except OSError as exc:
            nothing = {"run": run_id, "outcome": ERROR, "exit_code": None, "signal": None, "seconds": 0}
            try:
                bridge_call("/script-runs/end", {**nothing, "result_bytes": None, "stdout_bytes": 0, "stderr_bytes": 0})
            except Refused:
                pass  # unrecorded, the start reads as lost after its deadline
            raise click.ClickException(f"cannot make the run's scratch directory under {runs_root()}: {exc}") from exc
        stdout, stderr = CappedLog(directory / "stdout.log"), CappedLog(directory / "stderr.log")
        if node is None or not node_supported(version):
            found = f"node {version}" if version else "no node on PATH"
            answer = envelope(run_id, directory, Ended(ERROR, None, None, 0.0), timeout_s, stdout, stderr)
            answer["error"] = {
                "name": "NoNode",
                "message": f"the runner needs node {MIN_NODE_MAJOR} or newer: {found}",
                "stack": None,
            }
        else:
            script = directory / "script.mjs"
            script.write_text(text, encoding="utf-8")
            argv = [node, str(RUNNER), str(script), str(directory / "result.json"), str(directory / "error.json"), str(directory)]
            context, key = rack_context(timeout_s, args, run_id)
            with LeadRelay(key, context["port"], context["pane"]) if key else nullcontext() as relay:
                context["lead_socket"] = relay.socket_path if relay is not None else None
                env = {**os.environ, CONTEXT_ENV: json.dumps(context)}
                ended = supervise(argv, timeout_s, stdout, stderr, interrupted=lambda: stops.caught is not None, env=env)
            answer = envelope(run_id, directory, ended, timeout_s, stdout, stderr)
        record = {
            "run": run_id,
            "outcome": answer["outcome"],
            "exit_code": answer["exit_code"],
            "signal": answer["signal"],
            "seconds": answer["seconds"],
            "result_bytes": answer.get("result_bytes"),
            "stdout_bytes": stdout.total,
            "stderr_bytes": stderr.total,
            # What enters the agent's context: the envelope as `run_command` prints it, and its newline.
            "context_bytes": len(bounded(answer).encode()) + 1,
        }
        try:
            bridge_call("/script-runs/end", record)
        except Refused as exc:
            answer["recorded"] = False
            click.echo(f"tldrack run: the bridge did not record how {run_id} ended: {exc.message}", err=True)
    return answer, 0 if answer["outcome"] == OK else EXIT_FAILED


@click.command(name="run", hidden=True)
@click.argument("file", required=False)
@click.argument("args", nargs=-1)
@click.option(
    "--timeout",
    "timeout_s",
    type=int,
    default=DEFAULT_TIMEOUT_SECONDS,
    show_default=True,
    help="Seconds before the run's whole process group is killed; under 600.",
)
@click.option("--api", "api", is_flag=True, help="Print the rack API's types (what a script holds) and run nothing.")
def run_command(file: str | None, args: tuple[str, ...], timeout_s: int, api: bool) -> None:
    """Run one Node script (FILE, or stdin as `-`) and print one JSON envelope. ARGS reach it as `args`; put
    `--` before any that start with a dash. Experimental, off by default."""
    if api:
        require_access()
        click.echo(RACK_TYPES.read_text(encoding="utf-8"), nl=False)
        return
    why = args_error(args)
    if why is not None:
        raise click.BadParameter(why, param_hint="ARGS")
    why = timeout_error(timeout_s)
    if why is not None:
        raise click.BadParameter(why, param_hint="--timeout")
    # Usage mistakes are this shell's own business and need no bridge; past them, nothing is read or run
    # until the bridge says this pane may (module docstring).
    require_access()
    text, source = read_script(file, sys.stdin.buffer)
    script_path = os.path.abspath(file) if source == "file" and file is not None else None
    answer, status = run_script(text, source, timeout_s, args, script_path)
    click.echo(bounded(answer))
    sys.exit(status)
