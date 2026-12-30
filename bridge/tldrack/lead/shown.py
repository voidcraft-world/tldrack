"""When what `GET /lead/state` answers has changed, so that the bridge can hint `lead` (events.py `ChangeHints`).

THE STORE TELLS OF ITSELF. What the answer shows from `rack.sqlite` is written by five modules (the inbox, the runs, the
tells, the runs' reviews and the audits behind them), some of them inside each other's transactions. A call beside each
write is one that the next writer forgets. So `SHOWN` names the tables and columns once, and SQLite says when a commit
moved one of them (rack_db.py `watch`): one hint for a commit, after it, and none for one that was rolled back.

A WORKER'S HOOK IS NO CHANGE. The watcher keeps what it saw of each worker in `lead_steps.observed`, and a report step's stage
is in `progress`. Both move with a worker's every turn, and the answer shows neither, so neither is here. The same value
written again is no change either. A new column that `/lead/state` serves belongs in `SHOWN`.

WHAT IS NOT IN THE STORE has a caller of its own:
- a lead or a worker that appeared, went or was renamed: service.py `note_live`, off each snapshot;
- a COORDINATOR STALLED that opened, moved or closed, and the operator's model pair: service.py, `Bridge.on_shown`;
- a pull request, its checks and a worker's stage: the worktree plugin, once its task group is stored (`task_groups.py`);
- the plan a run follows: main.py `plans_changed`.

`lead` IS NOT ADVERTISED, SO NO PAGE RESTS ITS TIMER ON IT. These change with nobody to tell of them: the age and the reason
of an unheard wake, a withdrawn question that is a day old, a review whose wait is over, whether a repository has checks at
all, a plan's path that means another file now. The table in lead/state_reuse.py has the whole list.
"""

from __future__ import annotations

from collections.abc import Iterator

#: Table → the columns whose new value the answer shows, and what must hold of the row (`NEW`) for it to be shown at all.
#: A new row is always news, except of an audit, which nobody shows before a run's review names it.
SHOWN: dict[str, tuple[tuple[str, ...], str]] = {
    # `resurfaced_at` is written when a deferral has run out, which is when the question is back.
    "decisions": (("state", "defer_until", "resurfaced_at"), "NEW.run_id IS NOT NULL"),
    "lead_runs": (
        ("state", "lead_session", "lead_identity", "profile", "group_id", "hold", "scope", "scope_asked", "plan_waves"),
        "1",
    ),
    "lead_steps": (
        ("state", "branch", "worker_session", "worker_lineage", "profile", "report_sha256", "merged", "close_facts"),
        "1",
    ),
    "worker_questions": (("state",), "1"),
    # The wake the lead has not heard.
    "lead_events": (("woken_at", "delivered_at"), "NEW.wakes = 1"),
    "lead_sessions": (("merge",), "1"),
    "lead_reviews": (("state", "reason", "audit"), "1"),
    "review_audits": (
        ("state", "reason", "sent_at", "usage", "counts", "freshness"),
        "EXISTS (SELECT 1 FROM lead_reviews WHERE audit = NEW.id)",
    ),
}


def triggers(call: str) -> Iterator[str]:
    """`SHOWN` as statements for one connection (rack_db.py `watch`): each runs the SQL function `call` for a row that moved."""
    for table, (columns, shown) in SHOWN.items():
        moved = " OR ".join(f"OLD.{column} IS NOT NEW.{column}" for column in columns)
        for name, event, when in (
            ("made", "INSERT", shown),
            ("moved", f"UPDATE OF {', '.join(columns)}", f"({moved}) AND {shown}"),
        ):
            yield (
                f"CREATE TEMP TRIGGER lead_shown_{table}_{name} AFTER {event} ON main.{table} WHEN {when} BEGIN SELECT {call}(); END"
            )
