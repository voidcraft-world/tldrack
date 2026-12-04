"""The status server's class: the one place its listen queue is decided.

THE LISTEN QUEUE. A connection whose handshake the kernel has finished waits in the listening
socket's queue until the server's one accept loop takes it and hands it a thread. Python's
`socketserver` asks for a queue of 5 (`TCPServer.request_queue_size`), and a burst longer than the
queue is not refused by the bridge: the kernel drops it before the bridge ever sees it. Linux drops
the SYN (or the handshake's last ACK) and counts a listen-queue overflow, the client retries a second
later, and under load that ends in a reset; macOS leaves the SYN unanswered. Every hook of every agent
is one connection (`POST /hook`), so a turn ending on many agents at once, or a LEAD spawning a wave,
is exactly such a burst. On a loaded host the accept loop is a thread like any other and can go
unscheduled for long enough to let the queue fill: a 1-hour soak (`scripts/soak.py`) on an 8-CPU Linux
host at a load of 15 to 22 lost 101 of 1,772 fake agents' requests (`POST /hook` 73, `POST /spawn` 28),
in bursts of 4 to 6 at the start of a round, when 30 agents connect at once. Each was a lost event on
what would be a real rack.

THE NUMBER. A queue entry is only a limit, never an allocation: the kernel holds a socket for an entry
only while a connection actually waits in it, so a long queue costs nothing on a quiet rack, and it
lets no more threads run than before, because a thread is still started per accepted connection (the
caps on what a thread may hold are `events.MAX_SSE_CLIENTS` and `ws_proxy.MAX_PROXY_SOCKETS`). It only
turns a dropped burst into one that waits a few milliseconds. 1024 is room for every agent of a large
rack (dozens) firing several hooks together beside every page's own requests, with an order of
magnitude to spare. The kernel grants the smaller of this and its own ceiling:

- **Linux**: `net.core.somaxconn`, 4096 by default since kernel 5.4, so the queue is 1024; on an older
  kernel, or one set lower, 128.
- **macOS**: `kern.ipc.somaxconn`, 128 by default, so the queue is 128, four times the soak's burst of
  30. The operator may raise that sysctl; the bridge never does.

The floor of 128 is what `tests/test_status_server.py` holds a burst against.

THE OTHER LISTENERS the bridge opens. The WebSocket proxy (`ws_proxy.py`, `GET /ws`) and every plugin
mount (`/plugin/<name>/…`) are routes on this server and share this queue. The terminal port is
`ttyd_front.TtydFront`, its own socket with its own queue of 128, which only terminal frames reach,
never a hook or a spawn. The phone link (`plugins/phone-link`, its own port) keeps the default queue:
only a phone's tunnel reaches it, and it caps its own connections. The scratch socket in
`index_patch.py` binds only to find a free port and never listens.
"""

from __future__ import annotations

from http.server import ThreadingHTTPServer

LISTEN_BACKLOG = 1024


class StatusServer(ThreadingHTTPServer):
    """The bridge's status server: `ThreadingHTTPServer` with a listen queue that holds a burst."""

    request_queue_size = LISTEN_BACKLOG
