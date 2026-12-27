"""The names and numbers of `/fixes`: the Python twin of `schemas/src/fixes.ts`, which says what each one means.
`schemas/tests/twins.test.ts` holds every one of them to that file. A pattern is used with `fullmatch`."""

import re
from types import MappingProxyType

FIXES_ROUTE = "/fixes"
FIXES_COUNTS_ROUTE = "/fixes/counts"
FIXES_ACTION_ROUTE = "/fixes/action"
FIXES_LANDED_ROUTE = "/fixes/landed"
FIX_SESSION_ROUTE = "/fixes/session"
FIXES_FEATURE = "shared_memory"

FIX_SUBJECTS_MAX = 100
FIX_LIMIT_MIN = 1
FIX_LIMIT_MAX = 6
FIX_LIMIT_DEFAULT = 3
FIX_LINKS_MAX = 100
FIX_REPOSITORY_MAX = 300
FIX_REASON_MAX_BYTES = 2048
FIX_BODY_MAX_BYTES = 256 * 1024
FIX_REPORTS_MAX = 100
FIX_REPORTS_MAX_BYTES = 256 * 1024
FIX_JOBS_MAX = 10_000
FIXES_PAGE_DEFAULT = 25
FIXES_PAGE_MAX = 100

FIX_JOB_RE = re.compile(r"FIX-[0-9a-f]{8}")
FIX_PULL_RE = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9_-]{0,99})/(?!\.{1,2}/)([A-Za-z0-9._-]{1,100})/pull/([1-9][0-9]{0,9})(?:[/?#].*)?"
)
FIX_COMMIT_RE = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9_-]{0,99})/(?!\.{1,2}/)([A-Za-z0-9._-]{1,100})/commit/([0-9a-f]{7,40})(?:[/?#].*)?"
)

FIX_STATES = ("queued", "starting", "working", "ready", "cannot", "ended", "stopped")
FIX_UNSETTLED = ("queued", "starting", "working")
FIX_AT_WORK = ("starting", "working")
FIX_CHANGES = MappingProxyType(
    {
        "claim": {"queued": "starting"},
        "up": {"starting": "working"},
        "lost": {"starting": "queued"},
        "gone": {"working": "ended"},
        "ready": {"working": "ready"},
        "cannot": {"working": "cannot"},
        "stop": {"queued": "stopped", "starting": "stopped", "working": "stopped", "ready": "stopped"},
    }
)
FIX_STARTS = ("came_back", "fix_waits", "open", "deferred", "kept", "paused")
FIX_READY_HOLDS = ("fix_waits", "kept", "paused")
FIX_HELD = ("no_account", "no_worktrees", "not_served", "failed")
FIX_SESSION_STATES = ("busy", "asks", "idle", "gone")

FIX_ACTIONS = ("start", "stop", "stop_queued", "limit", "close_sessions")
FIX_OUTCOMES = ("queued", "off", "unknown_subject", "has_job", "stale_rev", "bad_state", "unknown_repository", "full")
FIX_VERBS = ("brief", "ready", "cannot")

FIX_LANDED_STATES = ("landed", "open", "closed", "unknown")
FIX_UNKNOWN_REASONS = (
    "not_github",
    "not_a_change",
    "no_repository",
    "no_gh",
    "signed_out",
    "not_readable",
    "too_slow",
    "later",
    "failed",
)

FIX_REFUSALS = MappingProxyType(
    {
        "invalid": 400,
        "not_operator": 403,
        "no_job": 403,
        "press_conflict": 409,
        "other_pull_request": 409,
        "unknown_job": 422,
        "job_over": 422,
        "bad_state": 422,
        "not_a_pull_request": 422,
        "off": 503,
        "full": 507,
    }
)
