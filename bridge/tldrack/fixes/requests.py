"""What a request to `/fixes` may say: the parsers of `schemas/src/fixes.ts`'s request schemas. The exchange's `invalid` and
every request of its scenarios are replayed against them.

STRICT, as the wire is: a field that a request does not name is refused, so none can say who asks. A refusal names the fields
that a request has, and never repeats one that it carried.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection
from typing import Any

from tldrack.findings import FINDING_HISTORY_MAX, FINDING_ID_RE, FINDING_SUBMISSION_ID_RE, is_link, is_text
from tldrack.fixes import wire
from tldrack.fixes.store import FixRefused
from tldrack.lessons.wire import LESSON_ID_RE, LESSON_REPOSITORY_RE
from tldrack.shared_memory import MEMORY_REV_MAX, query_fields


def invalid(message: str) -> FixRefused:
    return FixRefused("invalid", message)


def _must(holds: bool, message: str) -> None:
    if not holds:
        raise invalid(message)


def _fields(what: str, body: object, *names: str, may: str | None = None) -> dict[str, Any]:
    if not isinstance(body, dict) or set(body) - {may} != set(names):
        raise invalid(f"{what} takes {', '.join(names)}{f', at most {may}' if may else ''}, and nothing else")
    return body


def _matches(pattern: re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _is_int(value: object, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _is_subject(value: object) -> bool:
    return _matches(FINDING_ID_RE, value) or _matches(LESSON_ID_RE, value)


def is_repository(value: object) -> bool:
    """Is this the key of a repository, as the worktree plugin writes one?"""
    return isinstance(value, str) and len(value) <= wire.FIX_REPOSITORY_MAX and _matches(LESSON_REPOSITORY_RE, value)


def _listed(what: str, values: object, is_one: Callable[[object], bool]) -> list[str]:
    """A list of 1 to FIX_SUBJECTS_MAX names, each there once."""
    most = wire.FIX_SUBJECTS_MAX
    if not isinstance(values, list) or not 1 <= len(values) <= most or not all(map(is_one, values)) or _twice(values):
        raise invalid(f"{what} are 1 to {most} ids, each named once")
    return values


def _twice(values: Collection[str]) -> bool:
    return len(set(values)) != len(values)


def _started(subject: object) -> dict[str, Any]:
    fields = _fields("a subject of a start", subject, "id", "if_rev", "repository")
    _must(_is_subject(fields["id"]), "a subject is the id of a finding or of a lesson")
    _must(_is_int(fields["if_rev"], 1, FINDING_HISTORY_MAX), f"if_rev is an integer from 1 to {FINDING_HISTORY_MAX}")
    _must(is_repository(fields["repository"]), "repository is the key of a repository the bridge serves")
    return fields


def fix_action(body: object) -> dict[str, Any]:
    """`POST /fixes/action` from its parsed JSON body: the body, checked."""
    action = body.get("action") if isinstance(body, dict) else None
    if action == "start":
        fields = _fields("a start", body, "action", "press", "subjects", may="finish")
        _must(_matches(FINDING_SUBMISSION_ID_RE, fields["press"]), "press is 8 to 80 letters, digits, '.', '_' and '-'")
        subjects, most = fields["subjects"], wire.FIX_SUBJECTS_MAX
        _must(isinstance(subjects, list) and 1 <= len(subjects) <= most, f"a start names 1 to {most} subjects")
        ids = [_started(subject)["id"] for subject in subjects]
        _must(not _twice(ids), "a subject is named once")
        _must(fields.get("finish", True) is True, "finish is true, or it is left out")
        _must("finish" not in fields or not any(map(wire.fix_is_lesson, ids)), "only a problem's fix job finishes by itself")
        return fields
    if action in ("stop", "start_now"):
        fields = _fields("a stop" if action == "stop" else "a start now", body, "action", "job")
        _must(_matches(wire.FIX_JOB_RE, fields["job"]), "job is the id of a fix job")
        return fields
    if action == "stop_queued":
        return _fields("a stop of the queue", body, "action")
    if action == "finish":
        fields = _fields("a finish", body, "action", "job", "on")
        _must(_matches(wire.FIX_JOB_RE, fields["job"]), "job is the id of a fix job")
        _must(isinstance(fields["on"], bool), "on is true or false")
        return fields
    if action == "finish_off":
        return _fields("a finish taken away from every job", body, "action")
    if action == "limit":
        fields, low, high = _fields("a limit", body, "action", "limit"), wire.FIX_LIMIT_MIN, wire.FIX_LIMIT_MAX
        _must(_is_int(fields["limit"], low, high), f"limit is an integer from {low} to {high}")
        return fields
    if action == "close_sessions":
        fields = _fields("a close", body, "action", "jobs")
        _listed("jobs", fields["jobs"], lambda job: _matches(wire.FIX_JOB_RE, job))
        return fields
    raise invalid(f"an action is one of {', '.join(wire.FIX_ACTIONS)}")


def fix_verb(body: object) -> dict[str, Any]:
    """`POST /fixes/session` from its parsed JSON body: the body, checked."""
    verb = body.get("verb") if isinstance(body, dict) else None
    if verb == "brief":
        return _fields("brief", body, "verb")
    if verb == "ready":
        if isinstance(body, dict) and "commit" in body:
            fields, most = _fields("ready with a commit", body, "verb", "commit", "proof"), wire.FIX_REASON_MAX_BYTES
            _must(is_link(fields["commit"]), "commit is the https link of a commit")
            _must(is_text(fields["proof"], most), f"proof is text of 1 to {most} bytes, and not blank")
            return fields
        fields = _fields("ready", body, "verb", "pr")
        _must(is_link(fields["pr"]), "pr is the https link of a pull request")
        return fields
    if verb == "cannot":
        fields, most = _fields("cannot", body, "verb", "reason"), wire.FIX_REASON_MAX_BYTES
        _must(is_text(fields["reason"], most), f"reason is text of 1 to {most} bytes, and not blank")
        return fields
    raise invalid(f"a verb is one of {', '.join(wire.FIX_VERBS)}")


def fix_read(query: str) -> dict[str, Any]:
    """`GET /fixes` from its query string (no `?`): `{subjects}`, `{suggest}` or `{checks}`, each a list, or a page's filters,
    its `limit` filled in."""
    try:
        raw: dict[str, Any] = query_fields(query, ("limit", "before"))
    except ValueError:
        raise invalid("a read names each parameter once") from None
    for name, is_one in (("subjects", _is_subject), ("suggest", _is_subject), ("checks", is_repository)):
        if name in raw:
            named = _fields(f"a read of {name}", raw, name)[name].split(",")
            return {name: _listed(name, named, is_one)}
    _must(raw.keys() <= {"subject", "state", "limit", "before"}, "a page takes at most subject, state, limit and before")
    page = {"limit": wire.FIXES_PAGE_DEFAULT, **raw}
    _must("subject" not in page or _is_subject(page["subject"]), "subject is the id of a finding or of a lesson")
    _must("state" not in page or page["state"] in wire.FIX_STATES, f"state is one of {', '.join(wire.FIX_STATES)}")
    _must(_is_int(page["limit"], 1, wire.FIXES_PAGE_MAX), f"limit is an integer from 1 to {wire.FIXES_PAGE_MAX}")
    _must("before" not in page or _is_int(page["before"], 1, MEMORY_REV_MAX), "before is the last page's next_before")
    return page
