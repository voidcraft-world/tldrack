"""`tldrack run` end to end: the real CLI in its own process, real Node, a real handler on a real port.

The bridge's access is switched on here by handing the handler an access that says yes, standing in
for the rack's switch and the session's opt-in (rack_script/trial.py; `test_runner_trial.py` holds
those two to their rules). No tmux runs: the pane `%7` is resolved to an invented session by the
handler's pane cache, and the CLI names that pane.

Node is required: without one these tests skip on a workstation and fail under CI, where the
bridge's job installs it (.github/workflows/ci.yml).
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from tldrack import mission_cli, paths
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.rack_script import cli as script_cli
from tldrack.rack_script import node_supported, node_version
from tldrack.rack_script.cli import ENVELOPE_MAX, LOG_MAX_BYTES, RESULT_INLINE_MAX
from tldrack.rack_script.script_runs import ScriptRuns
from tldrack.snapshot import PaneSessionCache

NODE = shutil.which("node")
CANARY = "canary-7f3a9c-never-leaves-this-machine"


@pytest.fixture(autouse=True)
def needs_node():
    if NODE is None or not node_supported(node_version(NODE)):
        if os.environ.get("CI"):
            pytest.fail("CI must install node for the script runner's tests")
        pytest.skip("no supported node on PATH")


class On:
    def rack_on(self) -> bool:
        return True

    def session_on(self, session: str) -> bool:
        return True

    def arm(self, session: str) -> str | None:
        return None if not self.rack_on() else "on" if self.session_on(session) else "off"


def serve(runs: ScriptRuns, monkeypatch) -> int:
    handler = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(Path(os.environ[paths.ROLE_ENV["state"]]) / "icons.json"),
        model_store=SessionModelStore(Path(os.environ[paths.ROLE_ENV["state"]]) / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        pane_sessions=PaneSessionCache(read=lambda: {"%7": "rs-dev-a"}),
        script_runs=runs,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    monkeypatch.setenv("TLDRACK_STATUS_PORT", str(port))
    monkeypatch.setenv("TMUX_PANE", "%7")
    return port


@pytest.fixture
def rack(monkeypatch):
    runs = ScriptRuns(On())
    return serve(runs, monkeypatch), runs


def cli(*args: str, stdin: str | None = None, timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", "from tldrack.main import main; main()", "run", *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def answer(done: subprocess.CompletedProcess) -> dict:
    lines = done.stdout.strip().splitlines()
    assert len(lines) == 1, f"one envelope, one line: {done.stdout!r} / {done.stderr!r}"
    return json.loads(lines[0])


def recent(port: int) -> tuple[list[dict], str]:
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", "/script-runs")
    raw = conn.getresponse().read().decode()
    conn.close()
    return json.loads(raw)["runs"], raw


def gone(pid: int, within: float = 3.0) -> bool:
    ends = time.monotonic() + within
    while time.monotonic() < ends:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


SPAWN_SLEEPER = """
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
function sleeper(scratch_dir) {
  const child = spawn("sleep", ["300"], { stdio: "ignore" });
  writeFileSync(join(scratch_dir, "child.pid"), String(child.pid));
  return child.pid;
}
"""


def child_pid(envelope: dict) -> int:
    return int((Path(envelope["logs"]["dir"]) / "child.pid").read_text())


# ── a run that returns ──────────────────────────────────────────────────────


def test_a_script_on_stdin_returns_its_result_inline_and_is_recorded(rack):
    port, _runs = rack
    done = cli(stdin="export default async ({ scratch_dir }) => ({ hello: 'rack', has_dir: Boolean(scratch_dir) })")
    got = answer(done)
    assert done.returncode == 0, done.stderr
    assert got["outcome"] == "ok" and got["result"] == {"hello": "rack", "has_dir": True}
    assert got["timeout_s"] == 100 and got["result_bytes"] == len(json.dumps(got["result"], separators=(",", ":")))
    (run,), _ = recent(port)
    assert run["id"] == got["run"] and run["outcome"] == "ok" and run["source"] == "stdin" and run["session"] == "rs-dev-a"
    assert run["result_bytes"] == got["result_bytes"] and run["exit_code"] == 0


def test_a_script_file_runs_and_a_module_without_a_default_returns_null(rack, tmp_path):
    port, _runs = rack
    script = tmp_path / "count.mjs"
    script.write_text("export default [1, 2, 3].length;\n")
    assert answer(cli(str(script), "--timeout", "5"))["result"] == 3
    bare = tmp_path / "bare.mjs"
    bare.write_text("const x = 1;\n")
    got = answer(cli(str(bare)))
    assert got["outcome"] == "ok" and got["result"] is None
    assert [run["source"] for run in recent(port)[0]] == ["file", "file"]


def test_a_thrown_error_is_the_envelope_and_the_record(rack):
    port, _runs = rack
    done = cli(stdin="export default () => { throw new RangeError('out of the rack') }")
    got = answer(done)
    assert done.returncode == 1
    assert got["outcome"] == "error" and got["error"]["name"] == "RangeError" and got["error"]["message"] == "out of the rack"
    assert "script.mjs" in got["error"]["stack"] and "result" not in got and "result_path" not in got
    assert recent(port)[0][0]["outcome"] == "error"


@pytest.mark.parametrize(
    ("script", "name", "says"),
    [
        ("export default () => 10n", "TypeError", "not JSON"),
        ("export default () => { const a = {}; a.a = a; return a }", "TypeError", "not JSON"),
        ("process.exit(0)", "NoResult", "exited before it returned"),
        ("setTimeout(() => { throw new Error('later') }, 1); export default new Promise(() => {})", "Error", "later"),
        ("export default 'unterminated", "SyntaxError", ""),
    ],
)
def test_every_way_a_script_fails_is_an_error_with_a_name(rack, script, name, says):
    port, _runs = rack
    got = answer(cli(stdin=script, timeout=20))
    assert got["outcome"] == "error" and got["error"]["name"] == name and says in got["error"]["message"]
    assert recent(port)[0][0]["outcome"] == "error"


def test_a_100_kib_result_is_a_path_and_a_byte_count_never_inline(rack):
    port, _runs = rack
    done = cli(stdin="export default 'x'.repeat(100 * 1024)")
    got = answer(done)
    assert got["outcome"] == "ok" and "result" not in got
    assert got["result_bytes"] == 100 * 1024 + 2 > RESULT_INLINE_MAX
    assert json.loads(Path(got["result_path"]).read_text()) == "x" * 100 * 1024
    assert len(done.stdout.encode()) < ENVELOPE_MAX
    assert recent(port)[0][0]["result_bytes"] == got["result_bytes"]


def test_a_flood_of_output_is_capped_on_disk_counted_in_full_and_kept_out_of_the_envelope(rack):
    port, _runs = rack
    flood = LOG_MAX_BYTES + 512 * 1024
    done = cli(
        stdin=f"process.stdout.write('o'.repeat({flood})); console.error('e'.repeat(70000)); throw new Error('after the flood')"
    )
    got = answer(done)
    logs = Path(got["logs"]["dir"])
    assert got["logs"]["stdout_bytes"] == flood and (logs / "stdout.log").stat().st_size == LOG_MAX_BYTES
    assert got["logs"]["stderr_bytes"] > 70000 and len(got["stderr_tail"].encode()) <= 1024
    assert len(done.stdout.encode()) < ENVELOPE_MAX
    assert recent(port)[0][0]["stdout_bytes"] == flood


def test_a_huge_error_message_is_cut(rack):
    got = answer(cli(stdin="throw new Error('m'.repeat(200000))"))
    assert len(got["error"]["message"].encode()) <= 1024 and len(got["error"]["stack"].encode()) <= 2048


# ── the process tree ────────────────────────────────────────────────────────


def test_a_child_the_script_left_running_does_not_outlive_the_run(rack):
    got = answer(cli(stdin=SPAWN_SLEEPER + "export default ({ scratch_dir }) => sleeper(scratch_dir)"))
    assert got["outcome"] == "ok" and got["result"] == child_pid(got)
    assert gone(got["result"]), "the run's process group is killed when Node exits"


def test_an_infinite_loop_under_timeout_3_takes_its_whole_tree_down_and_is_in_recent_runs(rack):
    port, _runs = rack
    began = time.monotonic()
    done = cli(
        "--timeout", "3", stdin=SPAWN_SLEEPER + "export default ({ scratch_dir }) => { sleeper(scratch_dir); while (true) {} }"
    )
    took = time.monotonic() - began
    got = answer(done)
    assert done.returncode == 1 and got["outcome"] == "timeout" and got["signal"] == "SIGTERM" and got["timeout_s"] == 3
    assert 3 <= got["seconds"] < 3 + 2.5 and took < 15
    assert gone(child_pid(got))
    (run,), _ = recent(port)
    assert run["id"] == got["run"] and run["outcome"] == "timeout" and run["signal"] == "SIGTERM"


def test_a_script_that_ignores_sigterm_is_killed_after_the_grace(rack):
    got = answer(cli("--timeout", "1", stdin="process.on('SIGTERM', () => {}); export default (() => { while (true) {} })()"))
    assert got["outcome"] == "timeout" and got["signal"] == "SIGKILL"


def test_an_interrupted_cli_kills_the_run_and_records_killed(rack):
    port, _runs = rack
    proc = subprocess.Popen(
        [sys.executable, "-c", "from tldrack.main import main; main()", "run", "--timeout", "60"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdin is not None
    proc.stdin.write(SPAWN_SLEEPER + "export default ({ scratch_dir }) => { sleeper(scratch_dir); while (true) {} }")
    proc.stdin.close()
    ends = time.monotonic() + 15
    while time.monotonic() < ends:
        runs, _ = recent(port)
        if runs and list((paths.state_dir() / "script-runs" / runs[0]["id"]).glob("child.pid")):
            break
        time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("the run never started its child")
    proc.send_signal(signal.SIGTERM)
    out, _err = proc.communicate(timeout=15)
    got = json.loads(out.strip())
    assert proc.returncode == 1 and got["outcome"] == "killed"
    assert gone(child_pid(got))
    assert recent(port)[0][0]["outcome"] == "killed"


# ── what stays here ─────────────────────────────────────────────────────────


def test_logs_and_results_stay_local_and_private(rack):
    port, _runs = rack
    got = answer(cli(stdin=f"console.log('{CANARY}'); console.error('{CANARY}'); export default '{CANARY}'"))
    logs = Path(got["logs"]["dir"])
    assert CANARY in (logs / "stdout.log").read_text() and CANARY in (logs / "stderr.log").read_text()
    assert logs.parent == paths.state_dir() / "script-runs"
    assert stat.S_IMODE(logs.stat().st_mode) == 0o700 and stat.S_IMODE(logs.parent.stat().st_mode) == 0o700
    _, raw = recent(port)
    assert CANARY not in raw and str(logs) not in raw and "script-runs/" not in raw


def test_only_the_newest_run_directories_are_kept(rack, monkeypatch):
    import tldrack.rack_script.cli as runner_cli

    root = paths.state_dir() / "script-runs"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for n in range(runner_cli.KEEP_RUN_DIRS + 3):
        old = root / f"sr-{n:012x}"
        old.mkdir()
        os.utime(old, (1_000_000 + n, 1_000_000 + n))
    keep = root / "not-a-run"
    keep.mkdir()
    got = answer(cli(stdin="export default 1"))
    names = {entry.name for entry in root.iterdir()}
    assert len([name for name in names if name.startswith("sr-")]) == runner_cli.KEEP_RUN_DIRS
    assert got["run"] in names and "not-a-run" in names and f"sr-{0:012x}" not in names


# ── nothing runs when it may not ────────────────────────────────────────────


def test_with_the_runner_off_nothing_runs_and_nothing_is_written(monkeypatch):
    serve(ScriptRuns(), monkeypatch)
    done = cli(stdin="export default 1")
    assert done.returncode == 3 and "off for this rack" in done.stderr and done.stdout == ""
    assert not (paths.state_dir(create=False) / "script-runs").exists()


def test_with_no_bridge_nothing_runs(monkeypatch):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]
    monkeypatch.setenv("TLDRACK_STATUS_PORT", str(free))
    done = cli(stdin="export default 1")
    assert done.returncode == 3 and "not reachable" in done.stderr and done.stdout == ""


@pytest.mark.parametrize("bad", ["0", "600", "-3", "ten"])
def test_a_timeout_outside_the_bound_is_a_usage_error_before_any_call(rack, bad):
    port, _runs = rack
    done = cli("--timeout", bad, stdin="export default 1")
    assert done.returncode == 2 and done.stdout == ""
    assert recent(port)[0] == []


def test_an_empty_or_unreadable_script_is_a_usage_error(rack, tmp_path):
    port, _runs = rack
    assert cli(stdin="   \n").returncode == 2
    assert cli(str(tmp_path / "missing.mjs")).returncode == 2
    assert recent(port)[0] == []


def test_run_is_hidden_from_help():
    done = subprocess.run(
        [sys.executable, "-c", "from tldrack.main import main; main()", "--help"], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0 and "  run " not in done.stdout


def test_a_tmux_that_does_not_answer_is_a_script_with_no_session(monkeypatch):
    def slow():
        raise mission_cli.TmuxSilent("tmux did not answer")

    monkeypatch.setattr(mission_cli, "own_session", slow)
    monkeypatch.setattr(script_cli, "own_key", lambda lineage: None)
    context, key = script_cli.rack_context(5, ())
    assert (context["session"], context["role"], key) == (None, "other", None)
