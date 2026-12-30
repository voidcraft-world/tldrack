"""A problem that keeps being reported, as a packet: every report of it, what was named as its fix, what the operator decided of
it, and the lessons its repository has. The question it is read with is `reflector.py`'s.

WHAT A PROBLEM IS AND WHAT COUNTS AS A REPORT are the findings' own (`findings.py` `FindingProblems`). This only reads, on the
caller's connection, so the packet is one view of a problem that may grow meanwhile. What comes later is not in it, and nothing
reads it again: the operator sees both numbers.

A REPORT SAYS WHERE IT STANDS AND NOT WHO MADE IT. Its first line is the bridge's: which report it is, and of which session, by
their order. That two reports are of one session, or of five, is what the question is about. No session's name and no run's id is
in it, because what a lesson cites stays with it, and the agent that turns a lesson into code reads that (`fixes/brief.py`).

THE CUTTING ORDER, one item at a time until the packet fits (`_cuts`): long reports are shortened, the longest first; then
reports are left out, the oldest first and the very first last; then what was done about it, the oldest first. The first and
the newest reports say the most: how it began, and what still happens. At most PROBLEM_REPORTS_READ are read at all, so a problem
with more has one omission for the rest, and its `reports` counts them all.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from tldrack.findings import FindingMove, FindingProblems, FindingSighting
from tldrack.lessons.evidence import Item, evidence_of, fitted, leave_out, omissions_of, shorten
from tldrack.lessons.wire import Known, Omission, ProblemFacts, ProblemPacket, check_problem_packet

#: The most reports that are read: the first, and the newest.
PROBLEM_REPORTS_READ = 200
#: Bytes that stay of a long report before any is left out.
REPORT_KEPT_BYTES = 2 * 1024


def collect_problem(conn: sqlite3.Connection, finding_id: str, repository: str, known: Iterable[Known]) -> ProblemPacket:
    """The packet of the problem that a known finding is in, for `repository`, whose lessons are `known`. Raises `NoPacket`."""
    problems = FindingProblems(conn)
    reports = sorted(problems.reports(finding_id), key=lambda report: report.at)
    lineages = [report.said["source"]["lineage"] for report in reports]
    sessions = {lineage: place for place, lineage in enumerate(dict.fromkeys(lineages), 1)}
    newest = len(reports) - PROBLEM_REPORTS_READ + 1
    said = [
        Item.of("finding", None, report.at, _report(report, f"Report {n} of {len(reports)}, by session {by} of {len(sessions)}"))
        for n, (report, by) in enumerate(zip(reports, map(sessions.__getitem__, lineages), strict=True), 1)
        if n == 1 or n > newest
    ]
    done = [Item.of("pr" if move.ref else "decision", None, move.at, _move(move)) for move in problems.moves(finding_id)]
    items = sorted([*said, *done], key=lambda item: item.at)
    unread = [Omission(kind="finding", step=None, reason="too_large")] if len(said) < len(reports) else []
    facts = ProblemFacts(
        id=problems.head(finding_id),
        reports=len(reports),
        sessions=len(sessions),
        standing=problems.standing(finding_id),
        first_at=int(reports[0].at),
        last_at=int(reports[-1].at),
    )
    known = list(known)

    def build() -> ProblemPacket:
        return ProblemPacket(
            problem=facts,
            repository=repository,
            evidence=evidence_of(items),
            omissions=[*unread, *omissions_of(items)],
            known=known,
        )

    return check_problem_packet(fitted(build, _cuts(said, done)))


def _cuts(reports: list[Item], moves: list[Item]) -> Iterator[int]:
    first, *later = reports
    yield from shorten(reports, REPORT_KEPT_BYTES, then_leave_out=False)
    yield from leave_out([*later, first, *moves])


def _report(report: FindingSighting, heading: str) -> str:
    said: Mapping[str, Any] = report.said
    seen = [part for item in said["evidence"] for part in ("Seen:", item["text"], item.get("link"))]
    parts = [
        heading,
        *("What is wrong:", said["description"]),
        *(("What it costs:", said["impact"]) if said["impact"] else ()),
        *seen,
        *(("How to check it:", said["next_check"]) if said["next_check"] else ()),
    ]
    return "\n".join(part for part in parts if part)


def _move(move: FindingMove) -> str:
    if move.ref is not None:
        return f"Named as its fix by {'the operator' if move.by == 'operator' else 'a session'}\n{move.ref}"
    who = {
        "operator": "The operator",
        "agent": "A session, once its fix was on the default branch",
        "rack": "The rack, once the pull request had merged, as the operator's START asked",
    }[move.by]
    return f"{who}: {move.decision}\n{move.reason}"
