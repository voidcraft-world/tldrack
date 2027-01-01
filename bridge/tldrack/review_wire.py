"""What every review module needs of the wire, once: the routes, the bounds and patterns two of them share, and the
refusals.

THE WIRE is `schemas/src/reviews.ts`, which owns every shape, bound and rule: see the notes there. The constants here are
its Python twin, pinned by `schemas/tests/twins.test.ts`. A bound that one module alone holds stays in that module.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, TypedDict

REVIEWS_ROUTE = "/reviews"
REVIEWS_CAPABILITY_ROUTE = "/reviews/capability"
REVIEWS_OFFER_ROUTE = "/reviews/offer"
REVIEWS_STATUS_ROUTE = "/reviews/status"
REVIEWS_AUTO_ROUTE = "/reviews/auto"
REVIEWS_ACTION_ROUTE = "/reviews/action"

REVIEW_BODY_MAX_BYTES = 4 * 1024
REVIEW_PACKET_MAX_BYTES = 256 * 1024
REVIEW_REPORT_MAX_BYTES = 512 * 1024
REVIEW_EXCERPT_MAX_BYTES = 4096
REVIEW_TASKS_MAX = 200
REVIEW_CONCERNS_MAX = 40
REVIEWS_PAGE_DEFAULT = 25
REVIEWS_PAGE_MAX = 100

REVIEW_ID_RE = re.compile(r"audit-[0-9a-f]{12}")
REVIEW_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
#: The turn of a target whose scope is `pull_request`.
REVIEW_PULL_TURN_RE = re.compile(r"pr-([1-9][0-9]{0,9})")

TARGET_FIELDS = ("lineage", "conversation", "turn", "scope", "revision")

# ── Automatic reviews: GET /reviews/auto ──────────────────────────────────────────────────────────────────────────

#: The switch, and the two it cannot do without, by the names of `features.py`.
REVIEW_AUTO_FEATURE = "auto_reviews"
REVIEW_AUTO_NEEDS = ("adversarial_review", "shared_memory")
REVIEW_AUTO_LIMIT_MIN = 1
REVIEW_AUTO_LIMIT_MAX = 200
REVIEW_AUTO_LIMIT_DEFAULT = 40
REVIEW_AUTO_DAYS = 7
REVIEW_AUTO_RECENT_MAX = 25
#: Owner and name in lower case: the key a pull request is stored and compared by.
REVIEW_AUTO_REPO_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,99}/(?!\.{1,2}$)[a-z0-9._-]{1,100}")
REVIEW_AUTO_STATES = ("waiting", "sent", "skipped")
#: Why a pull request gets none. The file knows these words too (`_SCHEMA_V48` of `rack_db.py`), so a new one needs a rung.
REVIEW_AUTO_SKIPS = (
    "docs_only",
    "reviewed",
    "cancelled",
    "session_gone",
    "unsupported",
    "no_evidence",
    "too_large",
    "too_old",
    "day_full",
    "closed",
    "gave_up",
)
#: What can hold them all, beside the reasons of `/reviews/capability`.
REVIEW_AUTO_WAITS = ("day_full", "busy", "store_full", "failing", "billed", "restart")


class AutoDay(TypedDict):
    """What the automatic reviews sent on one local day came to. `list_usd` is None when some were sent and none has a price."""

    day: str
    reviews: int
    bugs: int
    input_tokens: int
    output_tokens: int
    duration_ms: int
    list_usd: float | None
    unknown: int


class AutoRow(TypedDict):
    """One pull request. `review` is the status of its audit (`ReviewStatus.wire` of `review_store.py`), and there once it is `sent`."""

    repo: str
    number: int
    title: str
    url: str
    seen_at: float
    state: str
    reason: str | None
    review: dict[str, Any] | None


class AutoNow(TypedDict):
    """The one under way. `review` is its id."""

    repo: str
    number: int
    title: str
    started_at: float
    review: str


class AutoView(TypedDict):
    """The whole reply."""

    on: bool
    needs: list[str]
    since: float | None
    waits: str | None
    limit: int
    limit_max: int
    waiting: int
    now: AutoNow | None
    today: AutoDay
    days: list[AutoDay]
    recent: list[AutoRow]


REVIEW_REFUSALS: Mapping[str, int] = MappingProxyType(
    {
        "invalid": 400,
        "not_operator": 403,
        "not_finished": 409,
        "stale_target": 409,
        "needs_scope": 409,
        "unknown_session": 422,
        "unknown_review": 422,
        "unavailable": 503,
        "full": 507,
    }
)


class ReviewRefused(Exception):
    """A refusal, which stored and sent nothing: `code` is a key of REVIEW_REFUSALS, `reply()` the body. `more` is what the
    code carries beside its message: a 409's `offer`, the `reason` of `unavailable`. The message quotes nothing it refused.

    A `ValueError` from a review module is not one: it is a caller that broke the contract."""

    def __init__(self, code: str, message: str, more: Mapping[str, Any] | None = None) -> None:
        if code not in REVIEW_REFUSALS:
            raise ValueError(f"unknown refusal {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.more = dict(more or {})

    @property
    def status(self) -> int:
        return REVIEW_REFUSALS[self.code]

    def reply(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "error": self.message, **self.more}


def digest_of(data: bytes | str) -> str:
    raw = data.encode("utf-8", "replace") if isinstance(data, str) else data
    return "sha256:" + hashlib.sha256(raw).hexdigest()
