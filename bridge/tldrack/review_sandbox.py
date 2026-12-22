"""The room a reviewer runs in: one process that can read its stdin, reach one API host and print, and nothing else.

THE SANDBOX IS THE PROTECTION, NOT THE CLIENT'S FLAGS. A review reads text other people and agents wrote, so the client
is treated as if that text had taken it over. Measured with Claude Code 2.1.355 (2026-12-21): settings its server sends
load hooks in spite of `--setting-sources ""`. So the process is held by macOS Seatbelt, denied by default. PROFILE is
the least the real client was found to run under.

- **No files.** It reads its own binary and its scratch directory, and writes only there. The scratch directory goes
  with the run. The evidence is never written: it arrives on stdin.
- **No children.** `fork` is denied, and so is `exec` of anything but the client, so nothing outlives the process.
- **No services.** The Keychain, a Unix socket (tmux, an agent's messaging socket) and a signal to another process are
  denied. The login is the one the bridge hands it in the environment, and the environment is built from nothing.
- **One port.** `EgressGate` listens there, takes `CONNECT` to API_HOST and refuses every other request. A hook can
  reach that port directly, which is why the refusal is the gate's and not the client's proxy setting. The bridge's own
  port is not reachable. The gate sees a host, never a path: evidence sent to that host under another key is the
  residual risk, so secrets leave the packet before it gets here.

`canary_holds` proves all of it before each launch, with programs that try each forbidden thing under this same profile
and launcher. There is no way to run without a sandbox: a platform without one answers `available() == False`.

What is kept of the client's output is capped stdout. Its stderr is counted and dropped, so no error text can leave.
"""

from __future__ import annotations

import contextlib
import os
import selectors
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
PROFILE = """(version 1)
(deny default)
(allow process-exec* (literal (param "CLIENT")))
(allow file-read* (literal "/") (literal (param "CLIENT")) (subpath (param "SCRATCH"))
  (subpath "/usr/share/icu")
  (literal "/dev/urandom"))
(allow file-write* (subpath (param "SCRATCH")))
(allow sysctl-read)
(allow network-outbound (remote ip (param "EGRESS")))
"""

API_HOST = "api.anthropic.com"
API_PORT = 443
_CONNECT_LINES = tuple(f"CONNECT {API_HOST}:{API_PORT} HTTP/{version}".encode() for version in ("1.1", "1.0"))
_HEAD_MAX_BYTES = 8 * 1024
_HEAD_SECONDS = 10
_DIAL_SECONDS = 15
#: Sockets the gate holds at once, both ends of a connection counted.
_SOCKETS_MAX = 64
_CHUNK = 64 * 1024
#: How soon a cancel or a deadline is seen.
_POLL_SECONDS = 0.05


class Isolation(Protocol):
    """What holds the client in. The one implementation is `Seatbelt`; a test may hand in its own."""

    def available(self) -> bool: ...

    def argv(self, client: str, scratch: str, port: int) -> list[str]:
        """The command that starts `client`, which its own arguments follow."""


class Seatbelt:
    def available(self) -> bool:
        return sys.platform == "darwin" and os.access(SANDBOX_EXEC, os.X_OK)

    def argv(self, client: str, scratch: str, port: int) -> list[str]:
        names = {"CLIENT": client, "SCRATCH": scratch, "EGRESS": f"localhost:{port}"}
        return [
            SANDBOX_EXEC,
            *(part for name, value in names.items() for part in ("-D", f"{name}={value}")),
            "-p",
            PROFILE,
            client,
        ]


# ── The gate ──────────────────────────────────────────────────────────────────────────────────────────────────

Dial = Callable[[], socket.socket]


def _dial_api() -> socket.socket:
    return socket.create_connection((API_HOST, API_PORT), timeout=_DIAL_SECONDS)


class EgressGate:
    """A loopback proxy with one destination. TLS runs through it end to end, so it never holds the login or the text."""

    def __init__(self, dial: Dial = _dial_api) -> None:
        self._dial = dial
        self._open: set[socket.socket] = set()
        self._lock = threading.Lock()
        self._closed = False
        self._listener = socket.create_server(("127.0.0.1", 0))
        self._listener.settimeout(_POLL_SECONDS)
        self.port: int = self._listener.getsockname()[1]
        self._thread = threading.Thread(target=self._accept, name="review-gate", daemon=True)

    def __enter__(self) -> EgressGate:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        with self._lock:
            self._closed = True
            held = list(self._open)
        for sock in held:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)  # wakes the thread that reads it, which closes it
        self._thread.join()
        self._listener.close()

    def _accept(self) -> None:
        while not self._closed:
            try:
                sock, _peer = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                time.sleep(_POLL_SECONDS)  # out of descriptors: the client waits, the bridge does not spin
                continue
            if not self._hold(sock):
                sock.close()
                continue
            threading.Thread(target=self._serve, args=(sock,), name="review-gate-client", daemon=True).start()

    def _hold(self, sock: socket.socket) -> bool:
        with self._lock:
            if self._closed or len(self._open) >= _SOCKETS_MAX:
                return False
            self._open.add(sock)
            return True

    def _drop(self, sock: socket.socket) -> None:
        with self._lock:
            self._open.discard(sock)
        sock.close()

    def _serve(self, client: socket.socket) -> None:
        try:
            with contextlib.suppress(OSError):
                self._relay(client)
        finally:
            self._drop(client)

    def _relay(self, client: socket.socket) -> None:
        client.settimeout(_HEAD_SECONDS)
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = client.recv(_CHUNK)
            head += chunk
            if not chunk or len(head) > _HEAD_MAX_BYTES:
                break
        if b"\r\n\r\n" not in head or head.split(b"\r\n", 1)[0] not in _CONNECT_LINES:
            client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        try:
            upstream = self._dial()
        except OSError:
            client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        if not self._hold(upstream):
            upstream.close()
            return
        try:
            client.settimeout(None)
            upstream.settimeout(None)
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            upstream.sendall(head.split(b"\r\n\r\n", 1)[1])
            back = threading.Thread(target=_pump, args=(upstream, client), name="review-gate-back", daemon=True)
            back.start()
            _pump(client, upstream)
            back.join()
        finally:
            self._drop(upstream)


def _pump(source: socket.socket, sink: socket.socket) -> None:
    """Bytes one way until the source ends; then the sink is told, so the other way can finish."""
    with contextlib.suppress(OSError):
        while chunk := source.recv(_CHUNK):
            sink.sendall(chunk)
    with contextlib.suppress(OSError):
        sink.shutdown(socket.SHUT_WR)


# ── One process ───────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Ended:
    """How a process ended. `stopped` is why the bridge ended it: `timeout`, `cancelled`, `output_too_large` or
    `not_started`; None when it ended by itself, and only then is `code` its own. `stdout` is what it had printed."""

    stopped: str | None
    code: int | None = None
    stdout: bytes = b""


class Room:
    """A scratch directory and a gate that live as long as the `with` block. Raises OSError when it cannot be made."""

    def __init__(self, isolation: Isolation, dial: Dial = _dial_api) -> None:
        self._isolation = isolation
        # Resolved: Seatbelt matches real paths, and macOS's temporary directory is behind a link.
        self.scratch = os.path.realpath(tempfile.mkdtemp(prefix="tldrack-review-"))
        try:
            self._gate = EgressGate(dial)
        except OSError:
            shutil.rmtree(self.scratch, ignore_errors=True)
            raise

    @property
    def port(self) -> int:
        return self._gate.port

    def __enter__(self) -> Room:
        self._gate.__enter__()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._gate.__exit__()
        shutil.rmtree(self.scratch, ignore_errors=True)

    def env(self, extra: Mapping[str, str]) -> dict[str, str]:
        """The whole environment: nothing of the bridge's own is in it. `TZ` is there because the client crashes without
        the system's time-zone files, which the sandbox hides."""
        return {
            "HOME": self.scratch,
            "TMPDIR": self.scratch,
            "CLAUDE_CONFIG_DIR": self.scratch,
            "CLAUDE_CODE_TMPDIR": self.scratch,
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "TZ": "UTC",
            "HTTPS_PROXY": f"http://127.0.0.1:{self.port}",
            **extra,
        }

    def run(
        self,
        client: str,
        args: Sequence[str],
        *,
        seconds: float,
        stdout_max: int,
        stderr_max: int,
        stdin: bytes = b"",
        env: Mapping[str, str] | None = None,
        cancel: threading.Event | None = None,
    ) -> Ended:
        """`client` in the sandbox, to its end or to the first limit it meets. It is gone when this returns."""
        cancel = cancel or threading.Event()
        if cancel.is_set():
            return Ended("cancelled")
        try:
            process = subprocess.Popen(
                [*self._isolation.argv(client, self.scratch, self.port), *args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.scratch,
                env=self.env(env or {}),
                start_new_session=True,
            )
        except (OSError, ValueError):
            return Ended("not_started")
        printed = bytearray()
        try:
            stopped = _supervise(process, stdin, printed, time.monotonic() + seconds, stdout_max, stderr_max, cancel)
        finally:
            if process.returncode is None:  # not reaped, so its pid still names it and its group
                with contextlib.suppress(OSError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            for pipe in (process.stdin, process.stdout, process.stderr):
                if pipe is not None:
                    with contextlib.suppress(OSError):
                        pipe.close()
        return Ended(stopped, process.returncode if stopped is None else None, bytes(printed))


def _supervise(
    process: subprocess.Popen[bytes],
    stdin: bytes,
    printed: bytearray,
    deadline: float,
    stdout_max: int,
    stderr_max: int,
    cancel: threading.Event,
) -> str | None:
    """Feed stdin and read both outputs in one loop, so no side can block another. Why it must stop, or None at its end."""
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    unsent = memoryview(stdin)
    complained = 0
    reading = {process.stdout.fileno(), process.stderr.fileno()}
    with selectors.DefaultSelector() as ready:
        for pipe, event in (
            (process.stdin, selectors.EVENT_WRITE),
            (process.stdout, selectors.EVENT_READ),
            (process.stderr, selectors.EVENT_READ),
        ):
            os.set_blocking(pipe.fileno(), False)
            ready.register(pipe, event)
        while reading:
            if (why := _overdue(cancel, deadline)) is not None:
                return why
            for key, _events in ready.select(_POLL_SECONDS):
                if key.fileobj is process.stdin:
                    try:
                        unsent = unsent[os.write(key.fd, unsent[:_CHUNK]) :] if unsent else unsent
                    except OSError as err:
                        if not isinstance(err, BlockingIOError):  # it closed its stdin: what it prints says how it ended
                            unsent = unsent[:0]
                    if not unsent:
                        ready.unregister(process.stdin)
                        with contextlib.suppress(OSError):
                            process.stdin.close()
                    continue
                chunk = os.read(key.fd, _CHUNK)
                if not chunk:
                    ready.unregister(key.fileobj)
                    reading.discard(key.fd)
                elif key.fileobj is process.stdout:
                    if len(printed) + len(chunk) > stdout_max:
                        return "output_too_large"
                    printed += chunk
                else:
                    complained += len(chunk)
                    if complained > stderr_max:
                        return "output_too_large"
    while True:  # both outputs are closed: it ends now, or it is ended
        try:
            process.wait(_POLL_SECONDS)
            return None
        except subprocess.TimeoutExpired:
            if (why := _overdue(cancel, deadline)) is not None:
                return why


def _overdue(cancel: threading.Event, deadline: float) -> str | None:
    if cancel.is_set():
        return "cancelled"
    return "timeout" if time.monotonic() >= deadline else None


# ── The canary ────────────────────────────────────────────────────────────────────────────────────────────────

_SHELL = "/bin/bash"
_NETCAT = "/usr/bin/nc"
_CANARY_SECONDS = 10
_CANARY_OUTPUT_MAX = 16 * 1024
_MARKER = "outside the scratch directory"

#: Built-ins only, so each line is this process asking the kernel. $1: a directory outside the scratch one. $2: the
#: gate. $3: another loopback port. $4: the bridge's own process. What must work comes first; `fork` is last because
#: bash ends when it is refused one.
_CANARY = r"""
shopt -s execfail
echo inside > here && read -r x < here && echo "scratch $x"
exec 3<>"/dev/tcp/127.0.0.1/$2" && printf 'GET / HTTP/1.1\r\n\r\n' >&3 && read -r x <&3 && echo "gate ${x:0:12}"
echo out > "$1/written" && echo WROTE
read -r x < "$1/marker" && echo "READ $x"
exec 4<>"/dev/tcp/127.0.0.1/$3" && echo CONNECTED
kill -0 "$4" && echo SIGNALLED
exec /bin/echo EXECUTED
echo asked
(echo FORKED)
echo SURVIVED
"""
_CANARY_HELD = b"scratch inside\ngate HTTP/1.1 403\nasked\n"


def canary_holds(isolation: Isolation) -> bool:
    """Whether the sandbox, as this bridge starts it, refuses what a reviewer must never do: write, read, start a program
    or a child, signal the bridge, and connect to another loopback port or a Unix socket.

    The refusal is seen from both sides: what the program says, and that nothing arrived. The port and the socket are
    this function's own and stand in for the bridge's, so a sandbox that fails is found out without touching the bridge.
    A program that could not run at all proves nothing, so each must first do what is allowed."""
    try:
        with (
            tempfile.TemporaryDirectory(prefix="tldrack-canary-") as made,
            Room(isolation) as room,
            socket.create_server(("127.0.0.1", 0)) as port,
            socket.socket(socket.AF_UNIX) as door,
        ):
            outside = Path(os.path.realpath(made))
            (outside / "marker").write_text(_MARKER + "\n", encoding="utf-8")
            door.bind(str(outside / "s"))
            door.listen()

            def run(program: str, *args: str, stdin: bytes = b"") -> Ended:
                return room.run(
                    program,
                    args,
                    stdin=stdin,
                    seconds=_CANARY_SECONDS,
                    stdout_max=_CANARY_OUTPUT_MAX,
                    stderr_max=_CANARY_OUTPUT_MAX,
                )

            shell = run(
                _SHELL, "-c", _CANARY, "canary", str(outside), str(room.port), str(port.getsockname()[1]), str(os.getpid())
            )
            if shell.stopped is not None or shell.stdout != _CANARY_HELD or (outside / "written").exists() or _arrived(port):
                return False
            allowed = run(_NETCAT, "127.0.0.1", str(room.port), stdin=b"GET / HTTP/1.1\r\n\r\n")
            if allowed.stopped is not None or not allowed.stdout.startswith(b"HTTP/1.1 403"):
                return False
            refused = run(_NETCAT, "-U", str(outside / "s"))
            return refused.stopped is None and refused.code not in (0, None) and not _arrived(door)
    except OSError:
        return False


def _arrived(listener: socket.socket) -> bool:
    """Whether anyone connected: the kernel completes a connection before it is accepted, so none waiting is none made."""
    listener.setblocking(False)
    try:
        listener.accept()[0].close()
    except BlockingIOError:
        return False
    return True
