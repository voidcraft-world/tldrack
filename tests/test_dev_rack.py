"""scripts/dev_rack.py: the seal a sealed dev rack is started in. No rack is started here: the
selftest (`python3 scripts/dev_rack.py selftest`) is what starts one, where tmux, ttyd and the
CLI exist."""

from __future__ import annotations

import json
import shutil
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dev_rack  # noqa: E402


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
    assert set(body) == {"root", "port", "status_port", "tldrack", "base_tmux_tmpdir"}
    assert dev_rack.Rack.load(root) == rack
