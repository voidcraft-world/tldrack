"""scripts/dev_rack.py: the seal a sealed dev rack is started in. No rack is started here: the
selftest (`python3 scripts/dev_rack.py selftest`) is what starts one, where tmux, ttyd and the
CLI exist."""

from __future__ import annotations

import json
import shutil
import os
import socket
import stat
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dev_rack


@pytest.fixture
def root():
    # A pytest tmp_path is too deep for a tmux socket on macOS (dev_rack.SOCKET_PATH_MAX).
    made = dev_rack._short_root("dev-rack-test-")
    yield made / "rack"
    shutil.rmtree(made, ignore_errors=True)


@pytest.fixture
def listener():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        yield sock.getsockname()[1]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_the_seal_is_four_fresh_directories_and_both_ports(root):
    env = dev_rack.sealed_env(root, 7781, 7791, base={"PATH": "/usr/bin", "HOME": "/h"})
    dirs = [Path(env[name]) for name in ("TLDRACK_CONFIG_DIR", "TLDRACK_STATE_DIR", "TLDRACK_DATA_DIR", "TMUX_TMPDIR")]
    assert len(set(dirs)) == 4
    for path in dirs:
        assert path.is_dir()
        assert path.parent == root.resolve()
        assert not any(path.iterdir())
    assert (env["TLDRACK_PORT"], env["TLDRACK_STATUS_PORT"]) == ("7781", "7791")
    assert (env["PATH"], env["HOME"]) == ("/usr/bin", "/h")


def test_the_seal_sheds_what_points_at_the_live_rack(root):
    base = {
        "TLDRACK_PATHS_FILE": "/live/paths.json",
        "TLDRACK_PLUGINS": "/live/plugins",
        "TLDRACK_START_DIR": "/live",
        "VOIDCRAFT_BRIDGE_ALLOWED_HOSTS": "host.example",
        "TMUX": "/live/tmux-socket,1,0",
        "TMUX_PANE": "%1",
        "TMUX_TMPDIR": "/live/tmux",
        "KEPT": "yes",
    }
    env = dev_rack.sealed_env(root, base=base)
    assert env["KEPT"] == "yes"
    assert env["TMUX_TMPDIR"] == str(root.resolve() / "tmux")
    for name in (
        "TLDRACK_PATHS_FILE",
        "TLDRACK_PLUGINS",
        "TLDRACK_START_DIR",
        "VOIDCRAFT_BRIDGE_ALLOWED_HOSTS",
        "TMUX",
        "TMUX_PANE",
    ):
        assert name not in env


def test_the_worktree_plugin_writes_inside_the_seal(root):
    """It reads no `TLDRACK_STATE_DIR`: a journey that saved a setting saved the operator's (2026-12-28)."""
    env = dev_rack.sealed_env(root, base={"TLDRACK_WORKTREE_PATH": "/live/worktree-prs.json"})
    assert Path(env["TLDRACK_WORKTREE_PATH"]).parent == Path(env["TLDRACK_STATE_DIR"])


@pytest.mark.parametrize(("port", "status_port"), [(7681, 7791), (7781, 7682), (7681, 7682), (7781, 7781)])
def test_the_seal_refuses_the_live_ports(root, port, status_port):
    with pytest.raises(dev_rack.RackError):
        dev_rack.sealed_env(root, port, status_port)
    assert not root.exists()


def test_the_seal_refuses_a_directory_that_is_not_fresh(root):
    (root / "state").mkdir(parents=True)
    (root / "state" / "left-over.json").write_text("{}")
    with pytest.raises(dev_rack.RackError, match="not a fresh directory"):
        dev_rack.sealed_env(root)


def test_a_rack_that_is_up_rebuilds_its_seal_from_existing_directories(root):
    with pytest.raises(dev_rack.RackError, match="missing"):
        dev_rack.sealed_env(root, fresh=False)
    first = dev_rack.sealed_env(root, base={})
    (Path(first["TLDRACK_STATE_DIR"]) / "bridge-7791.log").write_text("")
    assert dev_rack.sealed_env(root, base={}, fresh=False) == first


def test_the_seal_refuses_a_root_too_deep_for_a_tmux_socket(root):
    with pytest.raises(dev_rack.RackError, match="too deep"):
        dev_rack.sealed_env(root / ("d" * 120))


def test_ports_held_names_a_listener(listener):
    other = free_port()
    held = dev_rack.ports_held(listener, other)
    assert len(held) == 1
    assert held[0].startswith(f":{listener} is held by ")
    assert dev_rack.ports_held(other, free_port()) == []


def test_start_refuses_while_a_port_is_held_and_starts_nothing(root, listener):
    ran = []
    with pytest.raises(dev_rack.RackError, match="never adopts or stops it"):
        dev_rack.start(root, listener, free_port(), tldrack=("false",), say=ran.append)
    assert ran == []
    assert not root.exists()


def test_write_config_names_no_listening_plugin_and_one_shell_profile(root):
    files = dev_rack.write_config(root)
    plugins = json.loads(files["plugins.json"].read_text())
    named = {Path(path).name for path in plugins["plugins"]}
    # The list is exact: the bridge then offers the Settings page no plugin it left out.
    assert plugins["exact"] is True
    listening = dev_rack.listening_plugins()
    assert "phone-link" in listening  # binds 7683: the scan must see it, or it proves nothing
    assert named
    assert not named & listening
    for path in plugins["plugins"]:
        assert Path(path).is_absolute()
        assert (Path(path) / "bridge_plugin.py").is_file()
    profiles = json.loads(files["profiles.json"].read_text())
    assert [profile["kind"] for profile in profiles["profiles"]] == ["shell"]
    assert profiles["default"] == profiles["profiles"][0]["id"]
    off = json.loads(files["features.json"].read_text())["off"]
    assert "ledger_ingest" in off
    assert sorted(path.name for path in files["plugins.json"].parent.iterdir()) == sorted(files)
    assert "settings.json" not in files  # no supervisor app is ever asked to start a sealed rack


def test_write_config_refuses_a_sealed_plugin_that_listens(root, tmp_path):
    for name in dev_rack.SEALED_PLUGINS:
        (tmp_path / name).mkdir()
        (tmp_path / name / "bridge_plugin.py").write_text("PLUGIN_NAME = 'x'\n")
    (tmp_path / dev_rack.SEALED_PLUGINS[0] / "server.py").write_text("from http.server import ThreadingHTTPServer\n")
    (tmp_path / dev_rack.SEALED_PLUGINS[1] / "tests").mkdir()
    (tmp_path / dev_rack.SEALED_PLUGINS[1] / "tests" / "test_x.py").write_text("import socketserver\n")
    assert dev_rack.listening_plugins(tmp_path) == {dev_rack.SEALED_PLUGINS[0]}
    with pytest.raises(dev_rack.RackError, match="listener"):
        dev_rack.write_config(root, tmp_path)


def test_a_sealed_profile_with_an_account_outside_the_root_is_refused(root):
    inside = {"id": "one", "label": "ONE", "kind": "claude", "config_dir": str(root / "claude")}
    files = dev_rack.write_config(root, profiles=(dev_rack.SHELL_PROFILE, inside))
    written = json.loads(files["profiles.json"].read_text())
    assert [profile["id"] for profile in written["profiles"]] == ["shell", "one"] and written["default"] == "shell"
    for account in (Path.home() / ".claude", root.parent, root / ".." / "beside"):
        with pytest.raises(dev_rack.RackError, match="outside the root: one"):
            dev_rack.write_config(root, profiles=({**inside, "config_dir": str(account)},))
    with pytest.raises(dev_rack.RackError, match="no profile"):
        dev_rack.write_config(root, profiles=())


SECRETS = (
    "GH_TOKEN",
    "ANTHROPIC_API_KEY",
    "SSH_AUTH_SOCK",
    "CLAUDE_CONFIG_DIR",
    "CODEX_HOME",
    "XDG_CONFIG_HOME",
    "GIT_SSH_COMMAND",
)


def test_an_isolated_rack_takes_no_login_and_no_home_and_rebuilds_the_same_environment(root, monkeypatch):
    for name in SECRETS:
        monkeypatch.setenv(name, "the-operators")
    base = dev_rack.isolated_base(root, os.environ)
    first = dev_rack.sealed_env(root, base=base)
    assert not set(SECRETS) & set(first) and "the-operators" not in first.values()
    assert first["HOME"] == str(root.resolve() / dev_rack.ISOLATED_HOME) and first["PATH"] == os.environ["PATH"]
    rack = dev_rack.Rack(str(root.resolve()), 7781, 7791, ["tldrack"], None, isolated=True)
    rack.save()
    assert dev_rack.Rack.load(root) == rack and rack.env() == first
    # A rack that asked for nothing keeps its caller's environment, as it always did.
    assert dev_rack.Rack(str(root.resolve()), 7781, 7791).env()["GH_TOKEN"] == "the-operators"


def test_a_start_directory_outside_the_root_and_a_second_environment_are_refused(root, tmp_path):
    (root / "repo").mkdir(parents=True)
    told = {"tldrack": ("false",), "say": lambda _: None}
    for place in (tmp_path, root / "missing", Path(dev_rack.__file__).parents[1]):
        with pytest.raises(dev_rack.RackError, match="not a directory under the root"):
            dev_rack.start(root, free_port(), free_port(), seal=dev_rack.Seal(start_dir=place), **told)
    with pytest.raises(dev_rack.RackError, match="takes no base"):
        dev_rack.start(root, free_port(), free_port(), seal=dev_rack.Seal(isolated=True), base={}, **told)
    assert not (root / dev_rack.RECORD_FILE).exists()


LISTENS = "from http.server import ThreadingHTTPServer\n"
SITE = Path(".venv/lib/python3.12/site-packages/voidcraft_world_bridge")


def make_plugin(plugins: Path, name: str, files: dict[Path, str]) -> Path:
    plugin = plugins / name
    for rel, body in {Path("bridge_plugin.py"): "PLUGIN_NAME = 'x'\n", **files}.items():
        (plugin / rel).parent.mkdir(parents=True, exist_ok=True)
        (plugin / rel).write_text(body)
    return plugin


def git(cwd: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if k not in dev_rack.GIT_LOCATION_VARS}
    subprocess.run(["git", "-C", str(cwd), *args], env=env, check=True, capture_output=True)


def test_without_git_the_scan_reads_the_plugin_source_and_skips_its_virtualenv(tmp_path):
    own = make_plugin(tmp_path, "own", {Path("app/serve.py"): LISTENS})
    venv = make_plugin(tmp_path, "venv", {SITE / "server.py": LISTENS, Path(".venv/.gitignore"): "*\n"})
    make_plugin(tmp_path, "modules", {Path("node_modules/x/serve.py"): LISTENS})
    make_plugin(tmp_path, "tested", {Path("tests/test_x.py"): "import socketserver\n"})
    assert dev_rack.git_listed_files(own) is None  # the walk is what this test reads
    assert dev_rack.listening_plugins(tmp_path) == {"own"}
    assert dev_rack.plugin_sources(venv) == [Path("bridge_plugin.py")]


@pytest.mark.skipif(shutil.which("git") is None, reason="git lists a checkout's files")
def test_in_a_checkout_the_scan_reads_what_git_holds_so_a_venv_name_hides_nothing(tmp_path):
    git(tmp_path, "init", "-q")
    # A virtualenv as uv and venv make it: its own `.gitignore` of `*`, so git never lists it.
    venv = make_plugin(tmp_path, "venv", {SITE / "server.py": LISTENS, Path(".venv/.gitignore"): "*\n"})
    # A plugin that names its own source directory like a virtualenv, and tracks the file there.
    hidden = make_plugin(tmp_path, "hidden", {Path(".venv/serve.py"): LISTENS, Path(".venv/.gitignore"): "*\n"})
    make_plugin(tmp_path, "tested", {Path("tests/test_x.py"): "import socketserver\n"})
    git(tmp_path, "add", ".")
    git(tmp_path, "add", "-f", "hidden/.venv/serve.py")
    # A file written and not yet added is the plugin's source too: git lists what it does not ignore.
    make_plugin(tmp_path, "fresh", {Path("serve.py"): LISTENS})
    git(tmp_path, "add", "fresh/bridge_plugin.py")
    assert dev_rack.git_listed_files(venv) == [Path("bridge_plugin.py")]
    assert dev_rack.listening_plugins(tmp_path) == {"hidden", "fresh"}
    assert dev_rack.plugin_sources(hidden) == [Path(".venv/serve.py"), Path("bridge_plugin.py")]


def test_a_listener_is_ours_only_when_it_descends_from_the_bridge_pane():
    parents = {500: 400, 400: 300, 300: 1, 900: 800, 800: 1}
    assert dev_rack.descends_from(500, 300, parents.get)
    assert dev_rack.descends_from(300, 300, parents.get)
    assert not dev_rack.descends_from(900, 300, parents.get)
    loop = {10: 11, 11: 10}
    assert not dev_rack.descends_from(10, 300, loop.get)


def test_a_rack_record_never_holds_the_environment(root):
    dev_rack.sealed_env(root, base={})
    rack = dev_rack.Rack(str(root.resolve()), 7781, 7791, ["tldrack"], None)
    rack.save()
    body = json.loads((root / dev_rack.RECORD_FILE).read_text())
    assert set(body) == {"root", "port", "status_port", "tldrack", "base_tmux_tmpdir", "isolated"}
    assert dev_rack.Rack.load(root) == rack


# -- a start proves its bridge is its own, and two starts cannot interleave ------------------------

# A stand-in for another caller's rack: it binds nothing until `go` exists, then both ports, then
# writes `ready` and lives until it is killed. Started by the test, so the port check finds the ports
# free, and outside every pane `start` could make.
STAND_IN = """
import pathlib, socket, sys, time
go, ready = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
while not go.exists():
    time.sleep(0.02)
held = []
for port in sys.argv[3:]:
    sock = socket.socket()
    sock.bind(("127.0.0.1", int(port)))
    sock.listen(8)
    held.append(sock)
ready.write_text("up")
time.sleep(120)
"""

# A fake `tldrack`: `up` lets the stand-in take the ports and answers 0, as `tldrack up` does when a
# bridge is already up; `kill`, which must never run against a foreign bridge, leaves a mark.
FAKE_TLDRACK = """
import pathlib, sys, time
go, ready, marks = (pathlib.Path(a) for a in sys.argv[1:4])
verb = sys.argv[4]
with marks.open("a") as out:
    out.write(verb + "\\n")
if verb == "up":
    go.write_text("go")
    while not ready.exists():
        time.sleep(0.02)
"""

# A fake `tldrack` whose `up` holds the start lock open until `release` exists, then fails.
SLOW_UP = """
import pathlib, sys, time
began, release = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
began.write_text("began")
while not release.exists():
    time.sleep(0.02)
sys.exit(3)
"""


def lock_is_free(port: int, status_port: int) -> bool:
    fd = os.open(dev_rack.start_lock_path(port, status_port), os.O_RDWR)
    try:
        dev_rack.fcntl.flock(fd, dev_rack.fcntl.LOCK_EX | dev_rack.fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


@pytest.fixture
def port_pair():
    pair = (free_port(), free_port())
    yield pair
    with suppress(FileNotFoundError):
        dev_rack.start_lock_path(*pair).unlink()


def test_start_refuses_a_bridge_that_is_not_its_own_and_stops_nothing_foreign(root, port_pair, tmp_path):
    port, status_port = port_pair
    go, ready, marks = tmp_path / "go", tmp_path / "ready", tmp_path / "marks"
    stand_in = subprocess.Popen([sys.executable, "-c", STAND_IN, str(go), str(ready), str(port), str(status_port)])
    try:
        said: list[str] = []
        fake = (sys.executable, "-c", FAKE_TLDRACK, str(go), str(ready), str(marks))
        with pytest.raises(dev_rack.RackError, match=f"another rack holds the dev ports.*:{port} is held by") as refused:
            dev_rack.start(root, port, status_port, tldrack=fake, say=said.append)
        assert f":{status_port} is held by" in str(refused.value)
        assert marks.read_text().split() == ["up"]  # `tldrack kill` never ran against the stand-in
        assert stand_in.poll() is None  # the stand-in survives
        assert len(dev_rack.ports_held(port, status_port)) == 2
        assert (root / dev_rack.RECORD_FILE).is_file()  # its root left as a failed start leaves one
        assert any("not this rack's, left alone" in line for line in said)
        assert lock_is_free(port, status_port)
    finally:
        stand_in.kill()
        stand_in.wait()


def test_two_starts_on_one_port_pair_never_both_pass_the_check(port_pair, tmp_path, monkeypatch):
    port, status_port = port_pair
    began, release = tmp_path / "began", tmp_path / "release"
    checked: list[str] = []
    real_ports_held = dev_rack.ports_held

    def spy(*args: int) -> list[str]:
        checked.append(threading.current_thread().name)
        return real_ports_held(*args)

    monkeypatch.setattr(dev_rack, "ports_held", spy)
    roots = [dev_rack._short_root("dev-rack-test-") for _ in range(2)]
    outcome: dict[str, BaseException] = {}

    def first() -> None:
        try:
            slow = (sys.executable, "-c", SLOW_UP, str(began), str(release))
            dev_rack.start(roots[0] / "rack", port, status_port, tldrack=slow, say=lambda _: None)
        except BaseException as exc:  # noqa: BLE001 - handed to the test thread
            outcome["first"] = exc

    holder = threading.Thread(target=first, name="first")
    try:
        holder.start()
        deadline = time.monotonic() + 30
        while not began.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert began.exists(), "the first start never reached `up`"
        assert not lock_is_free(port, status_port)
        said: list[str] = []
        waited = time.monotonic()
        with pytest.raises(
            dev_rack.RackError, match=f"another sealed rack is starting on :{port}/:{status_port} \\(pid {os.getpid()}"
        ):
            dev_rack.start(roots[1] / "rack", port, status_port, tldrack=("false",), lock_wait=0.6, say=said.append)
        assert time.monotonic() - waited >= 0.6  # it waited its bound before refusing
        assert any("waiting up to" in line for line in said)
        assert "MainThread" not in checked  # the second never reached the port check
        assert not (roots[1] / "rack").exists()  # and started nothing
    finally:
        release.write_text("go")
        holder.join(60)
        for made in roots:
            shutil.rmtree(made, ignore_errors=True)
    assert isinstance(outcome.get("first"), dev_rack.RackError)  # its `up` failed, by design
    assert checked[:1] == ["first"]
    assert lock_is_free(port, status_port)  # released after a failed start


def test_the_start_lock_is_released_after_a_start_and_after_a_refusal(port_pair, tmp_path):
    port, status_port = port_pair
    with dev_rack.start_lock(port, status_port, tmp_path, say=lambda _: None) as path:
        assert not lock_is_free(port, status_port)
        assert json.loads(path.read_text())["pid"] == os.getpid()
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert path.parent == dev_rack.lock_dir()
        assert Path.home().resolve() not in path.resolve().parents
    assert lock_is_free(port, status_port)
    assert path.read_text() == ""
    with pytest.raises(RuntimeError, match="body failed"), dev_rack.start_lock(port, status_port, tmp_path, say=lambda _: None):
        raise RuntimeError("body failed")
    assert lock_is_free(port, status_port)


def test_the_start_lock_refuses_a_link_in_its_place(port_pair, tmp_path):
    path = dev_rack.start_lock_path(*port_pair)
    target = tmp_path / "elsewhere"
    target.write_text("keep")
    path.symlink_to(target)
    with (
        pytest.raises(dev_rack.RackError, match="cannot open the start lock"),
        dev_rack.start_lock(*port_pair, tmp_path, say=lambda _: None),
    ):
        pass
    assert target.read_text() == "keep"


def test_only_a_bridge_that_is_its_own_is_stopped_and_started_again(root, port_pair, tmp_path):
    port, status_port = port_pair
    go, ready, marks = tmp_path / "go", tmp_path / "ready", tmp_path / "marks"
    dev_rack.sealed_env(root, port, status_port, base={})
    fake = [sys.executable, "-c", FAKE_TLDRACK, str(go), str(ready), str(marks)]
    rack = dev_rack.Rack(str(root.resolve()), port, status_port, fake)
    stand_in = subprocess.Popen([sys.executable, "-c", STAND_IN, str(go), str(ready), str(port), str(status_port)])
    try:
        go.write_text("go")
        while not ready.exists():
            time.sleep(0.02)
        with pytest.raises(dev_rack.RackError, match="another rack holds the dev ports"):
            dev_rack.again(rack, say=lambda _: None)
        rack.isolated = True
        with pytest.raises(dev_rack.RackError, match="isolated"):
            dev_rack.again(rack, say=lambda _: None)
        assert not marks.exists() and stand_in.poll() is None
    finally:
        stand_in.kill()
        stand_in.wait()


def test_ports_that_change_hands_while_again_waits_for_the_lock_are_left_alone(root, port_pair, monkeypatch):
    dev_rack.sealed_env(root, *port_pair, base={})
    foreign: list[str] = []
    killed: list[str] = []
    real_lock = dev_rack.start_lock

    def lock_after_a_wait(*args, **kwargs):
        foreign.append("another rack took them")
        return real_lock(*args, **kwargs)

    monkeypatch.setattr(dev_rack, "not_own", lambda _rack: foreign)
    monkeypatch.setattr(dev_rack, "start_lock", lock_after_a_wait)
    monkeypatch.setattr(dev_rack, "_bridge_kill", lambda *_: killed.append("kill"))
    with pytest.raises(dev_rack.RackError, match="another rack took them"):
        dev_rack.again(dev_rack.Rack(str(root.resolve()), *port_pair), say=lambda _: None)
    assert killed == [] and lock_is_free(*port_pair)


def test_a_free_port_is_not_this_racks_own(root):
    dev_rack.sealed_env(root, base={})
    rack = dev_rack.Rack(str(root.resolve()), free_port(), free_port(), ["tldrack"], None)
    assert len(dev_rack.not_own(rack)) == 2
    with pytest.raises(dev_rack.RackError, match="answers nothing"):
        dev_rack.require_own(rack)


# Takes the start lock in a process of its own, says so, and holds it until it is killed.
HOLD_LOCK = """
import pathlib, sys, time
sys.path.insert(0, sys.argv[1])
import dev_rack
with dev_rack.start_lock(int(sys.argv[2]), int(sys.argv[3]), pathlib.Path("/"), say=lambda _: None):
    pathlib.Path(sys.argv[4]).write_text("held")
    time.sleep(120)
"""


def test_a_killed_holder_never_blocks_the_next_start_and_starts_run_one_after_another(port_pair, tmp_path):
    port, status_port = port_pair
    held = tmp_path / "held"
    scripts = str(Path(dev_rack.__file__).parent)
    holder = subprocess.Popen([sys.executable, "-c", HOLD_LOCK, scripts, str(port), str(status_port), str(held)])
    try:
        deadline = time.monotonic() + 30
        while not held.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not lock_is_free(port, status_port)
    finally:
        holder.kill()  # a run killed mid-start: no release ever ran, and the file stays behind
        holder.wait()
    assert dev_rack.start_lock_path(port, status_port).exists()
    # weekly.py's sequence (speed, then the property run, then the soak) is starts one after another.
    for _ in range(3):
        with dev_rack.start_lock(port, status_port, tmp_path, wait=0.5, say=lambda _: None):
            pass
