"""Which browser pages this bridge answers: its own, and the ones the operator named.

── WHY A PAGE ON ANOTHER LOCAL PORT IS REFUSED ────────────────────────────
The core passes every loopback origin on any port (`guards.is_loopback_origin`), on the reading that
a page served from this machine adds nothing an attacker here lacks. For a rack that reading is
wrong twice.

It is wrong about the page. The operator of a rack opens pages on other local ports all day: an
agent's preview server, a docs server, a notebook, a container's forwarded port. The PROCESS that
serves such a page could call the bridge anyway, with no `Origin` at all. What it serves cannot: a
script a preview pulled from a CDN, or markup an agent fetched from the web and a page drew
unescaped, runs in the browser and nowhere else. The Origin guard is the only thing between that
script and the bridge.

And it is wrong about the stakes. `GET /ws` is a writable shell, and `POST /spawn` starts an agent
on a first prompt the caller wrote, in permission mode `auto`. Behind "any loopback page", one
injected script on any local port was a shell on this machine.

── WHO IS ANSWERED ────────────────────────────────────────────────────────
- **No `Origin`**: curl, the CLI, a native app. A browser request that hides its Origin is told
  apart where that matters (the core's `is_no_cors_browser_request`).
- **The bridge's own pages** (`own_origins`): the rack page on the status port and the terminal page
  on the terminal port, under each name the listeners answer to. Plain http: neither listener speaks
  TLS. No `[::1]`: both bind `127.0.0.1`, so a page on that address is another process's.
- **The operator's origins**: settings.py `allowed_origins`. A hosted rack page goes there, and so
  does a page on another local port the operator does trust: the UI's dev server
  (`http://localhost:5173`), or the rack reached through a forwarded port, whose origin carries the
  forwarding port and not this bridge's.

One set, `served_origins`, and three readers, so the rule cannot drift between them: the Origin
guard (`main.StatusHandler._allows_origin`), the frame policy (framing.py) and the terminal page's
trusted parents (index_patch.py).

A refused local page is named once in the bridge's log, with the line to add (`RefusedPages`): a
browser shows a blocked request as a network error and never the 403's reason.

Stdlib and the core's guard helpers only.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable
from collections.abc import Set as AbstractSet

from voidcraft_world_bridge.guards import canonical_origin, is_loopback_origin

#: The names a browser on this machine reaches the two listeners by.
OWN_HOSTS = ("localhost", "127.0.0.1")
#: How many refused pages are named before the log goes quiet: a page can send any port it likes.
MAX_REFUSALS_NAMED = 32


def _is_port(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < 65536


def own_origins(*ports: object) -> frozenset[str]:
    """The origins of the pages this bridge serves on `ports` (the terminal port, the status port).

    A value that is no port names nothing: a handler built without ports (a test's) serves no page
    of its own, and is called by native clients and the operator's origins only.
    """
    return frozenset(canonical_origin(f"http://{host}:{port}") for port in ports if _is_port(port) for host in OWN_HOSTS)


def served_origins(ports: Iterable[object], allowed_origins: Iterable[str]) -> frozenset[str]:
    """Every browser origin this bridge answers: its own pages on `ports`, and the operator's
    `allowed_origins` (already in a browser's spelling: settings.py reads them through the core)."""
    return own_origins(*ports) | frozenset(allowed_origins)


def origin_served(origin: str | None, served: AbstractSet[str] = frozenset()) -> bool:
    """Whether a request carrying this Origin is answered at all. An absent one is (the module note
    owns why); a present one must be in `served`, compared as the plain string a browser sends."""
    return origin is None or origin in served


def refused_local_page(origin: str | None, served: AbstractSet[str]) -> str | None:
    """The origin of a refused page ON THIS MACHINE, in the spelling `allowed_origins` takes, or None.

    None for a served origin, an absent one, and every hosted one: a site that is refused is the
    guard working, and naming it would let any page write lines into the operator's log. The
    spelling is rebuilt from the parsed parts, so nothing of the header's own text is echoed.
    """
    if origin is None or origin in served or not is_loopback_origin(origin):
        return None
    try:
        return canonical_origin(origin)
    except (TypeError, ValueError):
        return None


class RefusedPages:
    """Which refused local pages the log has named already: each once, and no more than a bound."""

    def __init__(self, limit: int = MAX_REFUSALS_NAMED) -> None:
        self._limit = limit
        self._named: set[str] = set()
        self._lock = threading.Lock()

    def first(self, origin: str) -> bool:
        """True the first time `origin` is seen, while there is room; False ever after."""
        with self._lock:
            if origin in self._named or len(self._named) >= self._limit:
                return False
            self._named.add(origin)
            return True


def refusal_line(origin: str, settings_file: object) -> str:
    """What the log says about a refused local page: what happened, and the one change that allows it."""
    return (
        f"tldrack: refused a page on another local port, {origin}. If it is yours, add "
        f'"{origin}" to allowed_origins in {settings_file} and restart the bridge (page_origins.py owns why).'
    )
