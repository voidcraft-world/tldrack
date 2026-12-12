"""The LEAD relay: a script's LEAD reads and tells carry the lead's key, and the script never holds it.

A LEAD verb is authorized by the lead's key (`X-VC-Lead-Key`; lead/keys.py owns why), which `tldrack lead`
resolves for this conversation or pane. Handing that key to Node would hand it to the script: a script can
patch Node's HTTP layer and read every header it sends. So the key stays in THIS process. For a run whose
session is a LEAD with a key, `tldrack run` (cli.py) serves this relay on a Unix socket in a fresh directory
only this account can enter, and tells rack.mjs the socket's path, never the key.

WHAT IT FORWARDS: `POST /lead/<verb>` for a verb in `RELAY_VERBS` (reads and tells: rack.mjs `LEAD_VERBS` is
the same list) and nothing else, a body of at most `MAX_BODY_BYTES`, to the bridge's status port, with this
pane and the key added. The bridge's answer goes back as it came, status and body. Anything else is a 403
`not_allowed`, before the bridge hears of it. The relay lives exactly as long as the run.
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import socketserver
import tempfile
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from tldrack.lead.keys import KEY_HEADER

RELAY_VERBS = frozenset({"whoami", "receipt", "question", "peek", "tell"})
MAX_BODY_BYTES = 64 * 1024
FORWARD_TIMEOUT_SECONDS = 15
SOCKET_NAME = "lead.sock"
#: A Unix socket's path is short on every system (104 bytes on macOS): the directory goes where a short one fits.
SOCKET_PATH_MAX = 100


def short_private_dir() -> Path:
    """A fresh 0700 directory whose socket path fits: under /tmp when there is one (a caller's TMPDIR can be long)."""
    base = "/tmp" if os.path.isdir("/tmp") else None
    directory = Path(tempfile.mkdtemp(prefix="tldrack-lead-", dir=base))
    directory.chmod(0o700)
    return directory


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    relay: LeadRelay


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def log_message(self, *_args: object) -> None:  # a log line could carry a verb's text
        pass

    def _send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _refuse(self, status: int, code: str, error: str) -> None:
        self._send(status, json.dumps({"ok": False, "code": code, "error": error}).encode())

    def do_GET(self) -> None:
        self._refuse(403, "not_allowed", "the LEAD relay forwards POST /lead/<verb> for reads and tells only")

    def do_POST(self) -> None:
        verb = self.path.removeprefix("/lead/") if self.path.startswith("/lead/") else ""
        if verb not in RELAY_VERBS:
            self._refuse(403, "not_allowed", f"the LEAD relay forwards {', '.join(sorted(RELAY_VERBS))} only")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY_BYTES:
            self._refuse(400, "invalid", f"a LEAD verb's body is at most {MAX_BODY_BYTES} bytes")
            return
        status, body = self.server.relay.forward(verb, self.rfile.read(length))
        self._send(status, body)


class LeadRelay:
    """Serve the relay for one run: `with LeadRelay(key, port, pane) as relay: … relay.socket_path …`."""

    def __init__(self, key: str, port: int, pane: str | None) -> None:
        self._key = key
        self._port = port
        self._pane = pane
        self._dir: Path | None = None
        self._server: _Server | None = None
        self.socket_path: str | None = None

    def forward(self, verb: str, body: bytes) -> tuple[int, bytes]:
        headers = {"Content-Type": "application/json", KEY_HEADER: self._key}
        if self._pane:
            headers["X-VC-Pane"] = self._pane
        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=FORWARD_TIMEOUT_SECONDS)
        try:
            conn.request("POST", f"/lead/{verb}", body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()
        except (OSError, http.client.HTTPException) as err:
            failed = {"ok": False, "code": "unreachable", "error": f"bridge not reachable: {type(err).__name__}"}
            return 502, json.dumps(failed).encode()
        finally:
            conn.close()

    def __enter__(self) -> LeadRelay:
        self._dir = short_private_dir()
        path = self._dir / SOCKET_NAME
        if len(os.fsencode(path)) > SOCKET_PATH_MAX:
            self.close()
            return self  # no socket: rack.mjs answers the LEAD verbs `no_key`
        server = _Server(str(path), _Handler)
        server.relay = self
        self._server = server
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.socket_path = str(path)
        return self

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._dir is not None:
            shutil.rmtree(self._dir, ignore_errors=True)
            self._dir = None
        self.socket_path = None

    def __exit__(self, *_exc: object) -> None:
        self.close()
