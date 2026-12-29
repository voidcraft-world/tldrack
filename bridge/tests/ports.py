"""A port nothing listens on, for a server a test starts in another process, or for one that must be down.

`bind(("", 0))`, then `close()`, gives back a port the kernel may hand to the next process that asks for any: the suite
runs as shards side by side, and on 2026-12-29 another shard's server took such a port before the bridge under test had
bound it, and answered its first request with a 403. So the port comes from below the range the kernel hands out by
itself (32768 and up on Linux, 49152 on macOS), where only a test that asks here can take it.
"""

import random
import socket

#: Clear of the rack's own ports (7681, 7682), the dev rack's (7781, 7791) and the kernel's range.
LOW, HIGH = 20000, 32000


def free_port() -> int:
    for port in random.SystemRandom().sample(range(LOW, HIGH), 50):  # a seeded test must not repeat a port
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"no free port among 50 from {LOW} to {HIGH}")
