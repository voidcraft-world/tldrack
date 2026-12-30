"""The bridge's short commands: how one is started, who starts them so, and what a real tmux answers.

The second half runs a tmux server of its own under a private `TMUX_TMPDIR`, with clients attached on pseudo-terminals, and
holds what the one listing says about them to `tmux list-clients`, which a rack asked before.
"""

import os
import pty
import shutil
import socket
import subprocess
import tempfile
import time

import pytest

from tldrack import agent_index, agents_cli, main, pane_typist, rack_load, snapshot, wait
from tldrack.icons import SessionIconStore
from tldrack.main import build_status_handler
from tldrack.models import SessionModelStore
from tldrack.snapshot import list_tmux_clients, list_tmux_sessions, pane_clients, read_tmux_sessions
from tldrack.short_commands import read_tmux, run_short


@pytest.fixture
def fake_tmux(tmp_path, monkeypatch):
    """Put a shell script on PATH as `tmux`; the rest of PATH stays, for what the script runs."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")

    def write(body: str) -> None:
        (folder / "tmux").write_text(f"#!/bin/sh\n{body}\n")
        (folder / "tmux").chmod(0o755)

    return write


# -- how it is started -------------------------------------------------------


@pytest.fixture
def spawned(monkeypatch):
    """The names of the programs started without a fork, in order."""
    if not getattr(subprocess, "_USE_POSIX_SPAWN", False):
        pytest.skip("this Python always forks here")
    started: list[str] = []
    spawn = os.posix_spawn

    def noted(path, *rest, **more):
        started.append(os.path.basename(path))
        return spawn(path, *rest, **more)

    monkeypatch.setattr(os, "posix_spawn", noted)
    return started


def test_a_read_is_started_without_a_fork(fake_tmux, spawned):
    fake_tmux('echo "$@"')
    assert read_tmux("list-panes", "-a").stdout == "list-panes -a\n"
    assert spawned == ["tmux"]


@pytest.mark.parametrize(
    ("look", "program"),
    [
        (rack_load.list_processes, "ps"),
        (agent_index.read_process_table, "ps"),
        (lambda: agent_index.process_started(os.getpid()), "ps"),
        (agents_cli.read_pane_pids, "tmux"),
        (lambda: pane_typist.capture_pane("vc-1"), "tmux"),
        (wait.list_session_ids, "tmux"),
        (lambda: snapshot.RepoResolver().resolve(os.getcwd()), "git"),
    ],
)
def test_what_the_bridge_asks_again_and_again_is_started_without_a_fork(fake_tmux, spawned, look, program):
    fake_tmux("exit 0")
    assert look() is not None
    assert spawned == [program]


def test_the_path_that_is_searched_is_the_one_in_the_childs_environment(fake_tmux, tmp_path):
    fake_tmux("echo the bridge's own")
    other = tmp_path / "other"
    other.mkdir()
    (other / "tmux").write_text('#!/bin/sh\necho "$PATH $ONLY"\n')
    (other / "tmux").chmod(0o755)
    env = {"PATH": str(other), "ONLY": "this"}
    assert run_short(["tmux"], timeout=10, env=env).stdout == f"{other} this\n"
    with pytest.raises(FileNotFoundError):
        run_short(["tmux"], timeout=10, env={"PATH": str(tmp_path)})


def test_a_command_named_by_its_path_and_its_own_name_reach_it_as_given(tmp_path):
    script = tmp_path / "says-its-name"
    script.write_text('#!/bin/sh\necho "$0"; exit 3\n')
    script.chmod(0o755)
    done = run_short([str(script)], timeout=10)
    assert (done.returncode, done.stdout) == (3, f"{script}\n")
    assert run_short(["sh", "-c", "echo $0"], timeout=10).stdout == "sh\n"


def test_bytes_that_are_not_text_are_read_as_the_caller_says(fake_tmux):
    fake_tmux("printf 'a\\377b'")
    assert run_short(["tmux"], timeout=10, errors="replace").stdout == "a\ufffdb"
    with pytest.raises(UnicodeDecodeError):
        run_short(["tmux"], timeout=10)


def test_a_read_hands_the_child_none_of_the_bridges_files(fake_tmux):
    fake_tmux("ls /dev/fd")
    alone = set(read_tmux().stdout.split())
    pairs = [os.pipe() for _ in range(20)]
    try:
        with socket.create_server(("127.0.0.1", 0)) as listener, socket.create_connection(listener.getsockname()):
            assert set(read_tmux().stdout.split()) == alone
    finally:
        for end in (end for pair in pairs for end in pair):
            os.close(end)


def test_reads_leave_no_file_open(fake_tmux):
    fake_tmux("exit 1")
    read_tmux()
    before = len(os.listdir("/dev/fd"))
    for _ in range(20):
        read_tmux("list-panes")
    assert len(os.listdir("/dev/fd")) == before


def test_no_tmux_reads_as_it_did(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        read_tmux("list-panes")
    assert list_tmux_sessions() == {} and list_tmux_clients() == {}
    assert read_tmux_sessions() is None  # nobody may take this for "every session is gone"


def test_a_read_that_hangs_is_given_up(fake_tmux, monkeypatch):
    fake_tmux("exec sleep 30")
    monkeypatch.setattr(snapshot, "TMUX_READ_TIMEOUT_SECONDS", 0.2)
    assert read_tmux_sessions() is None


# -- what a snapshot asks ----------------------------------------------------

ROW = "\x1f".join(("{clients}", "", "", " ", "", "", "", "", "vc-1", "{attached}", "1", "1", "/", "", "a title"))


def handler_for(tmp_path):
    return object.__new__(
        build_status_handler(
            store=main.StatusStore(),
            icon_store=SessionIconStore(tmp_path / "icons.json"),
            model_store=SessionModelStore(tmp_path / "models.json"),
            default_session="tldrack",
            bridge_info={"pid": 1234, "started_at": 0},
            control=main.ShutdownControl("status-only"),
        )
    )


def snapshot_asks(tmp_path, monkeypatch, clients: str, attached: int) -> tuple[list[str], list[str]]:
    """The `client_ttys` of the one row, and the tmux commands the snapshot ran, for a tmux that answers so."""
    asked = []

    def answers(*arguments, timeout=None):
        asked.append(arguments[0])
        said = ROW.format(clients=clients, attached=attached) if arguments[0] == "list-panes" else "vc-1\x1f/dev/ttys009"
        return subprocess.CompletedProcess(arguments, 0, said + "\n", "")

    monkeypatch.setattr(snapshot, "read_tmux", answers)
    (row,) = handler_for(tmp_path).snapshot_payload()["sessions"]
    assert row["session"] == "vc-1" and row["attached"] is (attached > 0) and row["title"] == "a title"
    return row["client_ttys"], asked


@pytest.mark.parametrize(
    ("clients", "attached", "ttys"),
    [("/dev/ttys001,/dev/ttys002", 2, ["/dev/ttys001", "/dev/ttys002"]), ("", 0, []), ("client-4242", 1, [])],
)
def test_a_snapshot_asks_tmux_once(tmp_path, monkeypatch, clients, attached, ttys):
    assert snapshot_asks(tmp_path, monkeypatch, clients, attached) == (ttys, ["list-panes"])


def test_a_tmux_that_cannot_name_the_clients_is_asked_for_them(tmp_path, monkeypatch):
    assert snapshot_asks(tmp_path, monkeypatch, "", 1) == (["/dev/ttys009"], ["list-panes", "list-clients"])


def test_a_preview_is_read_without_a_fork_and_a_dead_pane_is_an_answer(tmp_path, monkeypatch, fake_tmux, spawned):
    handler, said = handler_for(tmp_path), []
    monkeypatch.setattr(handler, "_send_json", lambda status, body: said.append((status, body)))
    dead = {"session": "vc-1", "lines": [], "live": False}

    fake_tmux('echo "$@"')
    handler._handle_capture({"session": ["vc-1"]})
    assert said.pop() == (200, {"session": "vc-1", "lines": ["capture-pane -p -t =vc-1:"], "live": True})
    assert spawned == ["tmux"]
    fake_tmux("exit 1")
    handler._handle_capture({"session": ["vc-1"]})
    assert said.pop() == (200, dead)
    monkeypatch.setenv("PATH", str(tmp_path))
    handler._handle_capture({"session": ["vc-1"]})
    assert said.pop() == (200, dead)


# -- a real tmux -------------------------------------------------------------


def until(look, seconds: float = 10.0):
    deadline = time.monotonic() + seconds
    while not (found := look()):
        assert time.monotonic() < deadline, "tmux did not get there"
        time.sleep(0.02)
    return found


class Server:
    """A tmux server of this test alone, and the clients it attached."""

    def __init__(self) -> None:
        self.clients: list[tuple[subprocess.Popen, int]] = []

    def run(self, *arguments: str) -> None:
        subprocess.run(["tmux", "-f", "/dev/null", *arguments], check=True, capture_output=True, timeout=10)

    def new(self, *names: str) -> None:
        for name in names:
            self.run("new-session", "-d", "-s", name, "/bin/sh")

    def attach(self, name: str) -> None:
        ours, theirs = pty.openpty()
        tty = os.ttyname(theirs)
        argv = ["tmux", "attach-session", "-t", f"={name}"]
        client = subprocess.Popen(argv, stdin=theirs, stdout=theirs, stderr=theirs, start_new_session=True)
        os.close(theirs)
        self.clients.append((client, ours))
        until(lambda: tty in list_tmux_clients().get(name, []))

    def stop(self) -> None:
        subprocess.run(["tmux", "kill-server"], capture_output=True, timeout=10, check=False)
        for client, ours in self.clients:
            os.close(ours)
            client.wait(10)


@pytest.fixture
def server(monkeypatch):
    if shutil.which("tmux") is None:
        pytest.skip("no tmux on this machine")
    folder = tempfile.mkdtemp(prefix="tmux-reader-", dir="/tmp")  # short: a socket's path has a limit
    monkeypatch.setenv("TMUX_TMPDIR", folder)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("TMUX", raising=False)
    server = Server()
    try:
        yield server
    finally:
        server.stop()
        shutil.rmtree(folder, ignore_errors=True)


def held_to_list_clients() -> dict[str, list[str]]:
    """Who is attached, by the one listing: the same as `list-clients` says."""
    clients, direct = pane_clients(list_tmux_sessions()), list_tmux_clients()
    assert (clients if clients is not None else direct) == direct
    return direct


def test_the_listing_names_the_clients_as_list_clients_does(server):
    server.new("one", "two", "alone")
    server.run("new-session", "-d", "-t", "one", "-s", "grouped")
    for name in ("one", "two", "one", "grouped"):
        server.attach(name)
    found = held_to_list_clients()
    assert {name: len(ttys) for name, ttys in found.items()} == {"one": 2, "two": 1, "grouped": 1}

    server.run("detach-client", "-s", "=two")
    until(lambda: "two" not in list_tmux_clients())
    held_to_list_clients()


def test_a_name_that_is_moved_and_used_again_keeps_its_own_clients(server):
    server.new("one", "other")
    server.attach("one")
    (tty,) = held_to_list_clients()["one"]
    server.run("rename-session", "-t", "=one", "moved")
    server.new("one")
    assert held_to_list_clients() == {"moved": [tty]}


def test_a_tmux_that_goes_and_comes_back_is_read_as_it_is(server):
    server.new("one")
    server.attach("one")
    server.run("kill-server")
    until(lambda: read_tmux_sessions() == {})  # an answer: no server, so no session
    assert list_tmux_sessions() == {} and held_to_list_clients() == {}
    server.new("two")
    assert set(list_tmux_sessions()) == {"two"} and held_to_list_clients() == {}


def test_reading_attaches_nobody_and_keeps_no_server_alive(server):
    server.new("one")
    for _ in range(5):
        assert list_tmux_sessions()["one"]["attached"] is False
    assert list_tmux_clients() == {}
    server.run("kill-session", "-t", "=one")
    until(lambda: read_tmux("list-panes", "-a").returncode != 0)
