"""The per-launch decision secret (ladder rung 3): what an answer must carry to count as the operator's.

The bridge mints 32 random bytes at start; nothing persists it. A browser page fetches it from
`GET /decision-secret`, which answers only a request carrying `Sec-Fetch-Site` AND an allowed `Origin`, or
the word `same-origin` in its place: a browser leaves `Origin` off a same-origin GET, which is what the rack's page
sends when the bridge serves it under its tailnet name (own_page.py states one for a loopback name alone). curl from
an agent shell sends neither by default. Every decision answer (`/inbox/answer`, `/inbox/defer`, `/inbox/dismiss`) must then carry it
in `X-VC-Decision-Secret`, compared in constant time, with an allowed Origin present. So must a LEAD's
limits (`/lead/merge-mode`, `/lead/ceiling`, main.py `OPERATOR_LEAD_VERBS`): they decide whether that lead
may merge and how many workers it may run, so the lead's own shell must not change them. So must the launch of one,
which takes the operator's standing merge setting, the feature switches (`/features`) and `/update`: each hands an
agent more than the operator gave it. No refusal an agent reads may name a request that would lift it. One command may be
named, where what was refused is a setting: `tldrack settings request`. It lifts nothing: it asks, and the operator's press on
`/settings/decide`, which carries the secret, is what applies a line. So does `/settings/browser`, what a page says of its own
browser's settings: the operator reads those words before they accept (settings_requests.py).
One action of `/update` is an agent's too: `restart`, from a shell on this machine (`from_local_shell`). It pulls and
builds nothing, and it starts only on code and settings that pass its checks (update.py). When an agent may: the root
`CLAUDE.md`. A page, and a client on another machine, still needs the secret for it.
So must an action on a finding (`/findings/action`): the agent that reported one never settles it. And one on a review
(`/reviews/action`): it can spend the operator's plan, and no session starts a review of itself. The automatic ones are
the operator's switch and limit, which carry it too.
And one on a playbook (`/playbooks/action`): RUN starts agents that may merge and push.
And a plugin's route that spends the operator's money: it asks through its context (`operator_refusal`, plugin_context.py),
as DEVICES does before it starts or stops a rented machine, and LAYA before `POST /plugin/laya/votes`
switches Opus on, which also sends text off this machine. Switching it off needs no proof.

THIS IS FRICTION, NOT A WALL. An agent shell runs as the same user as the bridge and can forge both
headers. The wall is the hard floor: an
agent reaches the bridge only through named CLI verbs (`tldrack lead …`), and none of them
answers. What this file buys is that an answer cannot arrive by accident, by a confused agent
reusing a route it saw, or from text an agent wrote — evidence is never authorization.
"""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Callable, Mapping
from ipaddress import ip_address

from voidcraft_world_bridge.guards import LOOPBACK_HOSTS, host_header_hostname

SECRET_HEADER = "X-VC-Decision-Secret"
SECRET_BYTES = 32
#: The refusal of a plugin's operator route on a bridge that handed its plugins no secret: closed, never open.
NO_OPERATOR_PROOF = "this bridge cannot tell the operator's page from any other client"


class DecisionSecret:
    def __init__(self, value: str | None = None) -> None:
        self.value = value if value is not None else secrets.token_urlsafe(SECRET_BYTES)

    def check(self, presented: object) -> bool:
        return isinstance(presented, str) and hmac.compare_digest(presented.encode(), self.value.encode())


def _header(headers: Mapping[str, str], name: str) -> str | None:
    value = headers.get(name)
    if value is None:  # http.server's message is case-insensitive; a plain dict in a test is not
        value = next((v for k, v in headers.items() if k.lower() == name.lower()), None)
    return value


def browser_origin(headers: Mapping[str, str], origin_allowed: Callable[[str | None], bool]) -> str | None:
    """The request's Origin when it is a real, allowed one; None for absent or refused."""
    origin = _header(headers, "Origin")
    if not origin or origin == "null" or not origin_allowed(origin):
        return None
    return origin


def from_local_shell(headers: Mapping[str, str], peer: str | None) -> bool:
    """The shell exception needs a loopback peer and Host. Requests marked as forwarded still need operator proof."""
    if not peer:
        return False
    try:
        if not ip_address(peer).is_loopback:
            return False
    except ValueError:
        return False
    names = [key.lower() for key in headers]
    if names.count("host") != 1 or any(name.startswith("x-forwarded-") for name in names):
        return False
    if set(names) & {"origin", "sec-fetch-site", "forwarded", "via", "x-real-ip"}:
        return False
    return host_header_hostname(_header(headers, "Host") or "") in LOOPBACK_HOSTS


def secret_refusal(headers: Mapping[str, str], origin_allowed: Callable[[str | None], bool]) -> str | None:
    """Why `GET /decision-secret` refuses this request, or None to hand the secret over."""
    if not _header(headers, "Origin") and (_header(headers, "Sec-Fetch-Site") or "").strip().lower() == "same-origin":
        return None  # this bridge's own page, by a name the Host guard has already let through
    if browser_origin(headers, origin_allowed) is None:
        return "the decision secret is served to an allowed browser origin only"
    if not _header(headers, "Sec-Fetch-Site"):
        return "the decision secret is served to a browser fetch only"
    return None


def answer_refusal(
    headers: Mapping[str, str], secret: DecisionSecret, origin_allowed: Callable[[str | None], bool]
) -> str | None:
    """Why an operator verb refuses this request, or None when it carries the secret from a browser."""
    if browser_origin(headers, origin_allowed) is None:
        return "decisions are answered from the operator's UI only"
    if not secret.check(_header(headers, SECRET_HEADER)):
        return "missing or wrong decision secret; reload the page"
    return None
