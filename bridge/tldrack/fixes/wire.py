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
FIX_REPAIRS_MAX = 2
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
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9_-]{0,99})/(?!\.{1,2}/)([A-Za-z0-9._-]{1,100})/pull/([1-9][0-9]{0,9})(?![^?#]*[/\\](?:\.|%2[eE]){1,2}(?:[/\\?#]|$))(?:[/?#].*)?"
)
FIX_COMMIT_RE = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9_-]{0,99})/(?!\.{1,2}/)([A-Za-z0-9._-]{1,100})/commit/([0-9a-f]{7,40})(?![^?#]*[/\\](?:\.|%2[eE]){1,2}(?:[/\\?#]|$))(?:[/?#].*)?"
)

#: The characters of a commit's whole hash.
FIX_WHOLE_HASH = 40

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
FIX_STARTS = ("came_back", "fix_waits", "open", "deferred", "kept", "paused", "applied_came_back", "applied_fix_waits")
FIX_READY_HOLDS = ("fix_waits", "kept", "paused", "applied_fix_waits")
#: The last four came after the CHECK of `fix_jobs.held`: the file keeps them in `held_for` (`_SCHEMA_V48` of `rack_db.py`).
FIX_HELD = ("no_account", "no_worktrees", "not_served", "failed", "pull_open", "pull_closed", "pull_elsewhere", "pull_unknown")
#: The holds that end when a pull request lands, or when the operator says `start_now`.
FIX_PULL_HOLDS = ("pull_open", "pull_closed", "pull_elsewhere", "pull_unknown")
FIX_SESSION_STATES = ("busy", "asks", "idle", "gone")

FIX_WAITS_ITSELF = ("turn", "checks", "repairing", "merging")
FIX_WAITS_OPERATOR = (
    "asks",
    "no_checkmark",
    "flagged",
    "not_ready_again",
    "head_unknown",
    "pushed",
    "not_own",
    "own_checks",
    "draft",
    "closed",
    "merged",
    "failing",
    "conflict",
    "gave_up",
    "never_started",
    "blocked",
    "refused",
    "github",
    "decided",
    "other_fix",
    "came_back",
    "grouped",
    "new_report",
    "full",
)

FIX_ACTIONS = ("start", "stop", "stop_queued", "start_now", "limit", "close_sessions", "finish", "finish_off")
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
        "merging": 409,
        "unknown_job": 422,
        "job_over": 422,
        "bad_state": 422,
        "not_a_pull_request": 422,
        "not_a_commit": 422,
        "not_landed": 422,
        "off": 503,
        "full": 507,
    }
)


def fix_next_state(state: str, event: str) -> str | None:
    """The state `event` leaves a job in, or None when it does not apply to `state`."""
    return FIX_CHANGES[event].get(state)


def fix_is_lesson(subject: str) -> bool:
    """Whether a subject is a lesson. Any other is a problem, by a finding's id."""
    return not subject.startswith("f-")


def fix_can_start(standing: str) -> bool:
    """Whether a job can be started on a subject that no job holds."""
    return standing in FIX_STARTS


def fix_job_holds(state: str, standing: str) -> bool:
    """Whether a job keeps another from being started on its subject. Of a lesson, ask it of the newest job alone."""
    return state in FIX_UNSETTLED or (state == "ready" and standing in FIX_READY_HOLDS)


def fix_pull_request(link: str) -> str | None:
    """The pull request a link is about, written the one way. None: it is not one on GitHub."""
    found = FIX_PULL_RE.fullmatch(link)
    return f"https://github.com/{found[1]}/{found[2]}/pull/{found[3]}" if found is not None else None


def fix_commit(link: str) -> str | None:
    """The commit a link is about, written the one way. None: it is not one on GitHub, or not its whole hash."""
    found = FIX_COMMIT_RE.fullmatch(link)
    whole = found is not None and len(found[3]) == FIX_WHOLE_HASH
    return f"https://github.com/{found[1]}/{found[2]}/commit/{found[3]}" if found is not None and whole else None
