"""The room a reviewer runs in: the gate's one destination, the limits on a process, and the canary that proves both.

No test dials the API host: a gate is given its own `dial`."""

import contextlib
import os
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

from tldrack import review_sandbox
from tldrack.review_sandbox import PROFILE, EgressGate, Room, Seatbelt, canary_holds

needs_seatbelt = pytest.mark.skipif(not Seatbelt().available(), reason="needs the macOS sandbox")


class Unheld:
    def available(self):
        return True

    def argv(self, client, scratch, port):
        return [client]


def _no_dial():
    raise AssertionError("the gate dialed out")


# ── The gate ─────────────────────────────────────────────────────────────────


def _ask(gate, sent):
    with socket.create_connection(("127.0.0.1", gate.port), timeout=5) as client:
        client.sendall(sent)
        client.shutdown(socket.SHUT_WR)
        said = b""
        while chunk := client.recv(4096):
            said += chunk
        return said


@pytest.mark.parametrize(
    "sent",
    [
        b"GET / HTTP/1.1\r\n\r\n",
        b"POST /hook HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
        b"GET http://api.anthropic.com:443/ HTTP/1.1\r\n\r\n",
        b"CONNECT 127.0.0.1:7682 HTTP/1.1\r\n\r\n",
        b"CONNECT api.anthropic.com:80 HTTP/1.1\r\n\r\n",
        b"CONNECT api.anthropic.com:443@example.com HTTP/1.1\r\n\r\n",
        b"CONNECT api.anthropic.com.example.com:443 HTTP/1.1\r\n\r\n",
        b"connect api.anthropic.com:443 HTTP/1.1\r\n\r\n",
        b"\r\nCONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n",
        b"CONNECT api.anthropic.com:443 HTTP/1.1\r\n",
        b"",
    ],
)
def test_the_gate_refuses_everything_but_its_one_host(sent):
    with EgressGate(_no_dial) as gate:
        assert _ask(gate, sent).startswith(b"HTTP/1.1 403 ")


def test_a_head_without_an_end_is_refused():
    with (
        EgressGate(_no_dial) as gate,
        socket.create_connection(("127.0.0.1", gate.port), timeout=5) as client,
    ):
        client.sendall(b"CONNECT api.anthropic.com:443 HTTP/1.1\r\nX: " + b"x" * review_sandbox._HEAD_MAX_BYTES)
        assert client.recv(4096).startswith(b"HTTP/1.1 403 ")


@pytest.fixture
def upstream():
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(5)
        yield listener


def test_the_gate_carries_both_ways_and_ends_with_the_client(upstream):
    def echo():
        conn, _ = upstream.accept()
        with conn:
            while chunk := conn.recv(4096):
                conn.sendall(chunk.upper())

    threading.Thread(target=echo, daemon=True).start()
    with EgressGate(lambda: socket.create_connection(upstream.getsockname())) as gate:
        said = _ask(gate, b"CONNECT api.anthropic.com:443 HTTP/1.1\r\nHost: api.anthropic.com:443\r\n\r\nhello")
    assert said == b"HTTP/1.1 200 Connection Established\r\n\r\nHELLO"


def test_a_host_that_cannot_be_reached_is_a_502():
    def refused():
        raise ConnectionRefusedError

    with EgressGate(refused) as gate:
        assert _ask(gate, b"CONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 502 ")


def test_the_gate_dials_the_api_host_and_no_other(monkeypatch, upstream):
    dialed = []
    connect = socket.create_connection

    def recorded(address, **options):
        dialed.append(address)
        return connect(upstream.getsockname(), **options)

    monkeypatch.setattr(review_sandbox.socket, "create_connection", recorded)
    review_sandbox._dial_api().close()
    assert dialed == [("api.anthropic.com", 443)]


@pytest.mark.parametrize("most", [0, 1])
def test_a_connection_past_the_gates_room_is_closed_unanswered(monkeypatch, upstream, most):
    monkeypatch.setattr(review_sandbox, "_SOCKETS_MAX", most)
    with (
        EgressGate(lambda: socket.create_connection(upstream.getsockname())) as gate,
        socket.create_connection(("127.0.0.1", gate.port), timeout=5) as client,
    ):
        said = b""
        with contextlib.suppress(ConnectionError):  # closed with the request unread, it is a reset
            client.sendall(b"CONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n")
            said = client.recv(4096)
        assert said == b""


def test_a_gate_that_cannot_accept_for_a_moment_goes_on():
    gate = EgressGate(_no_dial)
    listener, refused = gate._listener, []

    class Exhausted:
        def accept(self):
            if not refused:
                refused.append(True)
                raise OSError("too many open files")
            return listener.accept()

        def close(self):
            listener.close()

    gate._listener = Exhausted()
    with gate:
        assert _ask(gate, b"GET / HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403 ")
    assert refused


def test_closing_the_gate_ends_what_is_open_and_the_port(upstream):
    with (
        EgressGate(lambda: socket.create_connection(upstream.getsockname())) as gate,
        socket.create_connection(("127.0.0.1", gate.port), timeout=5) as client,
    ):
        client.sendall(b"CONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n")
        assert client.recv(4096).startswith(b"HTTP/1.1 200 ")
        gate.__exit__()
        assert client.recv(4096) == b""
        with pytest.raises(OSError):
            socket.create_connection(("127.0.0.1", gate.port), timeout=1).close()


# ── One process ──────────────────────────────────────────────────────────────

CAPS = {"seconds": 10, "stdout_max": 1000, "stderr_max": 1000}


def test_a_run_answers_with_its_own_code_and_output_and_leaves_no_file():
    with Room(Unheld(), _no_dial) as room:
        ended = room.run(
            sys.executable, ["-c", "import sys; open('kept', 'w'); print(sys.stdin.read()); sys.exit(3)"], stdin=b"in", **CAPS
        )
        assert (ended.stopped, ended.code, ended.stdout) == (None, 3, b"in\n")
        assert Path(room.scratch, "kept").exists()
    assert not Path(room.scratch).exists()


def test_more_stdin_than_a_pipe_holds_goes_through_and_an_unread_one_does_not_hang():
    with Room(Unheld(), _no_dial) as room:
        many = b"x" * 1_000_000
        assert (
            room.run(sys.executable, ["-c", "import sys; print(len(sys.stdin.read()))"], stdin=many, **CAPS).stdout
            == b"1000000\n"
        )
        assert room.run(sys.executable, ["-c", "print('done')"], stdin=many, **CAPS).stdout == b"done\n"


def test_a_stopped_run_takes_its_children_with_it(tmp_path):
    late = tmp_path / "late"
    child = f"import time; time.sleep(2); open({str(late)!r}, 'w')"
    code = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(60)"
    with Room(Unheld(), _no_dial) as room:
        assert room.run(sys.executable, ["-c", code], **{**CAPS, "seconds": 1}).stopped == "timeout"
    time.sleep(1.5)
    assert not late.exists()


def test_a_cancelled_run_never_starts(tmp_path):
    cancel = threading.Event()
    cancel.set()
    with Room(Unheld(), _no_dial) as room:
        assert (
            room.run(sys.executable, ["-c", f"open({str(tmp_path / 'ran')!r}, 'w')"], cancel=cancel, **CAPS).stopped
            == "cancelled"
        )
    assert list(tmp_path.iterdir()) == []


def test_a_program_that_is_not_there_did_not_start():
    with Room(Unheld(), _no_dial) as room:
        assert room.run("/nonexistent/claude", [], **CAPS).stopped == "not_started"


def test_a_room_that_cannot_open_its_gate_leaves_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(review_sandbox.tempfile, "tempdir", str(tmp_path))

    def no_port(_dial):
        raise OSError("no port")

    monkeypatch.setattr(review_sandbox, "EgressGate", no_port)
    with pytest.raises(OSError, match="no port"):
        Room(Unheld())
    assert list(tmp_path.iterdir()) == []
    assert canary_holds(Unheld()) is False


# ── The canary ───────────────────────────────────────────────────────────────


@pytest.mark.skipif(not os.access("/bin/bash", os.X_OK), reason="needs bash")
def test_the_canary_fails_where_nothing_is_held():
    assert canary_holds(Unheld()) is False


def test_the_canary_fails_when_it_cannot_run(monkeypatch):
    monkeypatch.setattr(review_sandbox, "_SHELL", "/nonexistent/bash")
    assert canary_holds(Unheld()) is False


class Scripted(Unheld):
    """Stands in for the sandbox and its programs, so what the canary concludes is tested on every platform."""

    def __init__(self, netcat):
        self.shell = f"print({review_sandbox._CANARY_HELD.decode()!r}, end='')"
        self.netcat = netcat

    def argv(self, client, scratch, port):
        code = self.shell if client == review_sandbox._SHELL else self.netcat
        return [sys.executable, "-c", f"import socket, sys\nto = sys.argv[-1]\nunix = '-U' in sys.argv\n{code}"]


@pytest.mark.parametrize(
    ("holds", "netcat"),
    [
        (True, "sys.exit(1) if unix else print('HTTP/1.1 403 Forbidden')"),
        (False, "sys.exit(1)"),  # it never ran, so its silence on the socket proves nothing
        (False, "print('HTTP/1.1 403 Forbidden')"),
        (False, "socket.socket(socket.AF_UNIX).connect(to) if unix else print('HTTP/1.1 403 Forbidden')\nsys.exit(unix)"),
    ],
)
def test_the_canary_believes_only_a_program_that_ran_and_was_refused(holds, netcat):
    assert canary_holds(Scripted(netcat)) is holds


def test_the_sandbox_is_started_by_its_full_path_with_the_client_named_once():
    argv = Seatbelt().argv("/opt/claude", "/scratch", 4321)
    assert argv[0] == "/usr/bin/sandbox-exec"
    assert argv[1:7] == ["-D", "CLIENT=/opt/claude", "-D", "SCRATCH=/scratch", "-D", "EGRESS=localhost:4321"]
    assert argv[7:] == ["-p", PROFILE, "/opt/claude"]


@needs_seatbelt
def test_the_shipped_sandbox_holds():
    assert canary_holds(Seatbelt()) is True


@needs_seatbelt
@pytest.mark.parametrize(
    "loosened",
    [
        "(allow file-write*)",
        "(allow file-read*)",
        "(allow process-exec*) (allow file-read*)",
        "(allow process-fork)",
        "(allow signal)",
        '(allow network-outbound (remote ip "localhost:*"))',
        "(allow network-outbound (remote unix-socket))",
    ],
)
def test_the_canary_sees_each_thing_a_looser_profile_lets_through(monkeypatch, loosened):
    monkeypatch.setattr(review_sandbox, "_CANARY_SECONDS", 2)  # a socket that opens is held open until the limit
    monkeypatch.setattr(review_sandbox, "PROFILE", PROFILE + loosened)
    assert canary_holds(Seatbelt()) is False


@needs_seatbelt
@pytest.mark.parametrize("line", ["(allow network-outbound", "(allow process-exec*"])
def test_the_canary_fails_when_it_could_not_do_what_is_allowed(monkeypatch, line):
    """A program that cannot run or connect is refused everything, and that proves nothing."""
    monkeypatch.setattr(review_sandbox, "PROFILE", PROFILE.replace(line, line.replace("allow", "deny")))
    assert canary_holds(Seatbelt()) is False
