"""A burst of connections waits in the status server's listen queue instead of being dropped.

Why the queue is as long as it is: owned by tldrack/status_server.py — see the note there.

The accept loop is held still by never starting it: the server is built (so it binds and listens,
exactly as `main.py` builds it) and `serve_forever` waits. Every connection of the burst must then
complete its handshake into the kernel's queue. A connection the queue has no room for is dropped
by the kernel (its SYN is never answered), so it stays unconnected: nothing here depends on how
long anything takes, and the deadline below is spent only when the test fails. Then the loop
starts and every one of them must get its answer, as a hook does.
"""

from __future__ import annotations

import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler

from tldrack.status_server import LISTEN_BACKLOG, StatusServer

# Python's default backlog of 5 lets 5 through on macOS and 6 on Linux; a backlog of 128, the
# least either kernel grants this server (status_server.py), takes all of them. Half of 128 and
# ten times 6: a margin on both sides that neither kernel's rounding reaches.
BURST = 64

# Spent only when a connection never completes: on loopback a queued handshake finishes inside
# `connect`, and a dropped one is not retried for a whole second.
DEADLINE_SECONDS = 3.0


class _Ok(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


def _connected(clients: list[socket.socket]) -> list[socket.socket]:
    """The clients whose handshake completed, waiting at most DEADLINE_SECONDS for the rest."""
    pending = list(clients)
    done: list[socket.socket] = []
    deadline = time.monotonic() + DEADLINE_SECONDS
    while pending:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        _, writable, _ = select.select([], pending, [], left)
        for sock in writable:
            pending.remove(sock)
            if sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                done.append(sock)
    return done


def _answer(sock: socket.socket) -> bytes:
    sock.setblocking(True)
    sock.settimeout(10.0)
    sock.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    chunks = []
    while chunk := sock.recv(4096):
        chunks.append(chunk)
    return b"".join(chunks)


def test_the_backlog_is_far_past_pythons_default() -> None:
    assert StatusServer.request_queue_size == LISTEN_BACKLOG >= 128


def test_a_burst_waits_in_the_queue_while_the_accept_loop_is_held() -> None:
    server = StatusServer(("127.0.0.1", 0), _Ok)
    port = server.server_address[1]
    clients: list[socket.socket] = []
    loop: threading.Thread | None = None
    try:
        for _ in range(BURST):
            client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            client.setblocking(False)
            clients.append(client)
            client.connect_ex(("127.0.0.1", port))
        connected = _connected(clients)
        assert len(connected) == BURST, f"{len(connected)} of a burst of {BURST} got into the listen queue"

        loop = threading.Thread(target=server.serve_forever, daemon=True)
        loop.start()
        answers = [_answer(client) for client in clients]
        assert all(answer.startswith(b"HTTP/1.0 200 ") for answer in answers), answers
    finally:
        for client in clients:
            client.close()
        if loop is not None:
            server.shutdown()
        server.server_close()
