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
from typing import Any

REVIEWS_ROUTE = "/reviews"
REVIEWS_CAPABILITY_ROUTE = "/reviews/capability"
REVIEWS_OFFER_ROUTE = "/reviews/offer"
REVIEWS_STATUS_ROUTE = "/reviews/status"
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
