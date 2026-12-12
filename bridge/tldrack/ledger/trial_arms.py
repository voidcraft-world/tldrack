"""The runner trial's comparison: the two arms side by side, on the baseline's own counting rules.

── WHAT IS COMPARED ────────────────────────────────────────────────────────────
The script runner is on trial (plan step 2.3's go): an opted-in Claude session may run scripts, and
every other Claude session on the same rack is the other arm (`rack_script/trial.py` § Which arm). The
operator chooses to keep, open up or remove the runner from four numbers per arm, each per
conversation and in total, with how much of each was actually measured:

- **rack calls**, and how many of them were matched to their output (coverage);
- **returned bytes**: rack call output, LOWER, ESTIMATE and UPPER, and its share of observed context;
- **turns**: prompts that opened a turn in the main files (`claude_fold.opens_turn`);
- **cost**: the conversation's own running total, as the statusline reported it (`session_costs.py`).

And beside them, **actual runner use**: conversations with at least one `tldrack run` call, and the
number of those calls (`--api` and refused runs included: the transcript does not say which ran).

── THE SAME RULES AS THE BASELINE ──────────────────────────────────────────────
Everything a conversation is, and every byte, is `ledger/rack_calls.py`'s protocol (plan step 2.2),
read through its own functions: the window, the thread join, the cohorts, the counting of a mixed or a
background call, unmatched output never read as zero. Only the split is new: by arm, where the baseline
split by cohort. Each arm also lists its cohorts' sizes, because a LEAD and a plain session are not
the same kind of work.

── WHICH ARM, BY CONVERSATION ──────────────────────────────────────────────────
A conversation's arm is what the bridge logged when its prompt was answered (`rack_script/trial_arms.py`),
folded into the ledger as `bridge_rows` source `trial-arms`, keyed by conversation id: the id a hook
names, which is the transcript's file stem (`file_conversation`). A thread is every main file's
conversation id (a resume is a new one); its arm is the one arm those ids were logged in. Nothing else assigns an arm: not a tmux name (a rename moves it), not a cohort, not a date.

── NAMED SAMPLES ───────────────────────────────────────────────────────────────
`SAMPLES` is the closed set a report is asked for by name. `phase2` is the operator's rule set before
the baseline was measured (decision D-2b5b210d): every LEAD and worker conversation, a plain one only
with at least one rack call, in the window. `all` is every conversation an arm was logged for.

── NOTHING MISSING IS READ AS ZERO ─────────────────────────────────────────────
Every conversation in the window lands in exactly one bucket, and `reconcile` adds them back up:

- in an arm, measured (`arms.<arm>.conversations`);
- in an arm, outside the sample (`arms.<arm>.outside_sample`: `phase2`'s plain rule);
- **pre_trial**: no arm, and it started before the first arm was ever logged;
- **unassigned**: no arm, started after: a Codex session, a prompt that could not be answered, the
  switch off at the time;
- **crossed**: logged in both arms (should not happen): in neither.

Inside an arm, each measurement that is absent is counted as absent: a call with no output is
UNMATCHED, a conversation whose transcript is gone from disk and archive is `transcripts_missing`, a
conversation with no reported cost is `cost.missing` (and one with a cost for only some of its
resumes is `cost.partial`); neither enters a total. A logged conversation id the ledger has not read
yet is counted in `ids_not_in_ledger`, and one whose file started outside the window in
`ids_outside_window`: ids, not conversations, because a resume is an id of its own.

── WHAT LEAVES THIS MODULE ─────────────────────────────────────────────────────
Counts, byte totals, turns and dollars: never a command, a prompt, a path or a conversation id.
"""

from __future__ import annotations

import json
import sqlite3
import statistics
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any

from tldrack.ledger.rack_calls import (
    BRIDGE_PORTS,
    COHORTS,
    WINDOW_DAYS,
    Conversation,
    cohort_numbers,
    measure_thread,
    read_file,
    threads,
    window_end,
    window_rows,
)
from tldrack.ledger.side_ledgers import SESSION_COSTS_SOURCE
from tldrack.rack_script.trial import ARM_OFF, ARM_ON, ARMS
from tldrack.rack_script.trial_arms import SIDE_LEDGER_SOURCE as TRIAL_ARMS_SOURCE
from tldrack.rack_script.trial_arms import parse_line

#: The samples a report may be asked for, by name (module docstring § Named samples).
SAMPLES = {
    "phase2": "every LEAD and worker conversation, and every plain one with at least one rack call (D-2b5b210d)",
    "all": "every conversation an arm was logged for",
}
DEFAULT_SAMPLE = "phase2"
#: The longest window a report reads: the ledger keeps everything, a request should not read all of it.
MAX_DAYS = 365.0
#: `tldrack run`, as `rack_calls.classify_command` names it (`run`, or `run <word>` for a bare script name).
RUNNER_VERB = "cli:run"


def is_runner_call(verbs: list[str]) -> bool:
    return any(verb == RUNNER_VERB or verb.startswith(RUNNER_VERB + " ") for verb in verbs)


@dataclass
class Assignment:
    arms: set[str] = field(default_factory=set)
    first_at: float | None = None


def load_arms(conn: sqlite3.Connection) -> dict[str, Assignment]:
    """Every logged conversation and the arm(s) it was logged in, from the ledger's `trial-arms` rows."""
    out: dict[str, Assignment] = {}
    for ts, data in conn.execute("SELECT ts, data FROM bridge_rows WHERE source = ?", (TRIAL_ARMS_SOURCE,)):
        pair = parse_line(data) if isinstance(data, str) else None
        if pair is None:
            continue
        got = out.setdefault(pair[0], Assignment())
        got.arms.add(pair[1])
        if isinstance(ts, (int, float)) and (got.first_at is None or ts < got.first_at):
            got.first_at = float(ts)
    return out


def load_costs(conn: sqlite3.Connection) -> dict[str, float]:
    """Each conversation's last reported running total, from the ledger's `session-costs` rows."""
    out: dict[str, float] = {}
    for key, data in conn.execute("SELECT row_key, data FROM bridge_rows WHERE source = ?", (SESSION_COSTS_SOURCE,)):
        try:
            usd = json.loads(data).get("usd")
        except (TypeError, ValueError, AttributeError):
            continue
        if isinstance(usd, (int, float)) and not isinstance(usd, bool) and usd >= 0:
            out[str(key)] = float(usd)
    return out


@dataclass
class Member:
    """One conversation in an arm: its measure and its cost (None: not reported for every resume)."""

    conversation: Conversation
    usd: float | None
    cost_ids: int
    ids: int


def file_conversation(row: sqlite3.Row) -> str | None:
    """The conversation id a hook names for this main file: a Claude transcript's file stem. Not the
    ledger's `session_id`, which is the first entry's, and a resume's first entries are copies that carry
    the conversation they were copied from."""
    if row["source"] == "claude" and row["path"]:
        return PurePath(row["path"]).stem
    return row["session_id"]


def _thread_ids(files: list[sqlite3.Row]) -> list[str]:
    """The conversation ids a thread answers to: each main file's, else the parent a subagent names."""
    mains = [cid for r in files if r["kind"] == "main" and (cid := file_conversation(r))]
    if mains:
        return list(dict.fromkeys(mains))
    first = files[0]
    parent = first["parent_session_id"] or first["session_id"]
    return [parent] if parent else []


def _arm(members: list[Member], outside: int, unseen: Counter) -> dict[str, Any]:
    convs = [m.conversation for m in members]
    rack = cohort_numbers(convs)
    costed = [m.usd for m in members if m.usd is not None]
    runner_calls = [sum(1 for c in m.conversation.measure.calls.values() if is_runner_call(c.verbs)) for m in members]
    turns = sum(m.conversation.measure.turns for m in members)
    # Per conversation is the arm's total over its conversations: a mixed call's estimate is the arm's
    # own (`rack_calls._cohort`), so a per-conversation figure computed alone would not add back up.
    per = lambda total: round(total / len(members), 4) if members else None  # noqa: E731
    return {
        "conversations": len(members),
        "by_cohort": {name: sum(1 for c in convs if c.cohort == name) for name in COHORTS},
        "outside_sample": outside,
        "ids_not_in_ledger": unseen["ids_not_in_ledger"],
        "ids_outside_window": unseen["ids_outside_window"],
        "transcripts_missing": sum(1 for c in convs if c.origins.get("missing")),
        "files_by_origin": dict(sum((c.origins for c in convs), Counter())),
        "rack": {
            key: rack[key]
            for key in (
                "observed_bytes",
                "calls",
                "calls_cli",
                "calls_http",
                "matched",
                "unmatched",
                "coverage",
                "mixed_calls",
                "background",
                "deferred_unseen",
                "rack_bytes",
                "share",
                "median_conversation_share",
            )
        },
        "turns": turns,
        "cost": {
            "costed": len(costed),
            "missing": sum(1 for m in members if m.cost_ids == 0),
            "partial": sum(1 for m in members if 0 < m.cost_ids < m.ids),
            "usd": round(sum(costed), 4),
        },
        "runner": {"conversations": sum(1 for n in runner_calls if n), "calls": sum(runner_calls)},
        "per_conversation": {
            "rack_calls": per(rack["calls"]),
            "rack_bytes": per(rack["rack_bytes"]["estimate"]),
            "turns": per(turns),
            "usd": round(statistics.fmean(costed), 4) if costed else None,
        },
    }


def compare(
    conn: sqlite3.Connection,
    *,
    sample: str = DEFAULT_SAMPLE,
    days: float = WINDOW_DAYS,
    until: float | None = None,
    ports: frozenset[int] = BRIDGE_PORTS,
    read=read_file,
) -> dict[str, Any]:
    """The two arms over the window (module docstring). `read` is how a file row becomes lines."""
    if sample not in SAMPLES:
        raise ValueError(f"unknown sample {sample!r}: one of {', '.join(SAMPLES)}")
    days = min(max(float(days), 1.0), MAX_DAYS)
    arms = load_arms(conn)
    trial_start = min((a.first_at for a in arms.values() if a.first_at is not None), default=None)
    head: dict[str, Any] = {
        "sample": sample,
        "sample_rule": SAMPLES[sample],
        "trial_start": trial_start,
        "logged_conversations": len(arms),
    }
    end = until if until is not None else window_end(conn)
    if end is None:
        return {**head, "window": None, "note": "the ledger holds no sessions"}
    start = end - days * 86400
    costs = load_costs(conn)

    members: dict[str, list[Member]] = {arm: [] for arm in ARMS}
    outside = Counter[str]()
    buckets = Counter[str]()
    window_ids: set[str] = set()
    all_threads = threads(window_rows(conn, start, end))
    for files in all_threads:
        ids = _thread_ids(files)
        window_ids.update(ids)
        logged = set().union(*(arms[i].arms for i in ids if i in arms)) if ids else set()
        if not logged:
            started = min((r["started_at"] for r in files if r["started_at"] is not None), default=None)
            before = trial_start is None or (started is not None and started < trial_start)
            buckets["pre_trial" if before else "unassigned"] += 1
            continue
        if len(logged) > 1:
            buckets["crossed"] += 1
            continue
        (arm,) = logged
        conversation = measure_thread(files, ports, read)
        if sample == "phase2" and not conversation.in_sample():
            outside[arm] += 1
            continue
        known = [costs[i] for i in ids if i in costs]
        usd = sum(known) if len(known) == len(ids) and ids else None
        members[arm].append(Member(conversation, usd, len(known), len(ids)))

    # Logged conversations this window never met: not read yet, or started outside it.
    unseen: dict[str, Counter] = {arm: Counter() for arm in ARMS}
    missing = [cid for cid in arms if cid not in window_ids and len(arms[cid].arms) == 1]
    in_ledger = _known_ids(conn, missing)
    for cid in missing:
        (arm,) = arms[cid].arms
        unseen[arm]["ids_outside_window" if cid in in_ledger else "ids_not_in_ledger"] += 1

    report = {arm: _arm(members[arm], outside[arm], unseen[arm]) for arm in ARMS}
    accounted = sum(r["conversations"] + r["outside_sample"] for r in report.values()) + sum(buckets.values())
    return {
        **head,
        "window": {"start": start, "end": end, "days": days},
        "ports": sorted(ports),
        "arms": report,
        "pre_trial": buckets["pre_trial"],
        "unassigned": buckets["unassigned"],
        "crossed": buckets["crossed"],
        "reconcile": {"conversations": len(all_threads), "accounted": accounted, "ok": accounted == len(all_threads)},
    }


def _known_ids(conn: sqlite3.Connection, ids: list[str]) -> set[str]:
    """Which of `ids` name a main file the ledger holds, at any date (`file_conversation`'s rule)."""
    if not ids:
        return set()
    wanted = set(ids)
    rows = conn.execute(
        "SELECT f.path, s.source, s.session_id FROM sessions s JOIN files f ON f.id = s.file_id WHERE s.kind = 'main'"
    )
    return {cid for r in rows if (cid := file_conversation(r)) in wanted}


# ── the report ──────────────────────────────────────────────────────────────


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.2f}%"


def _num(value: float | None, unit: str = "") -> str:
    return "n/a" if value is None else f"{value:,.2f}{unit}"


def render(result: dict[str, Any]) -> Iterator[str]:
    """The comparison as text lines: counts, bytes, turns and dollars only."""
    from datetime import datetime, timezone

    def day(t: float) -> str:
        return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")

    window = result.get("window")
    started = result.get("trial_start")
    yield f"runner trial · sample {result['sample']}: {result['sample_rule']}"
    yield (
        f"arms logged for {result['logged_conversations']} conversations"
        + (f" · first {day(started)}" if started else " · none yet: is the rack's script_runner switch on?")
    )
    if not window:
        yield f"· {result.get('note')}"
        return
    yield f"window {day(window['start'])} → {day(window['end'])} ({window['days']:g} days)"
    for arm in (ARM_ON, ARM_OFF):
        a = result["arms"][arm]
        r, cost, per = a["rack"], a["cost"], a["per_conversation"]
        yield ""
        yield f"── ARM {arm.upper()} · {a['conversations']} conversations {a['by_cohort']}"
        yield (
            f"not counted · outside the sample {a['outside_sample']} · transcripts missing {a['transcripts_missing']} · "
            f"logged ids not in the ledger yet {a['ids_not_in_ledger']} · started outside the window {a['ids_outside_window']}"
        )
        yield (
            f"rack calls {r['calls']} (cli {r['calls_cli']} · http {r['calls_http']}) · matched {r['matched']} · "
            f"UNMATCHED {r['unmatched']} · coverage {_pct(r['coverage'])} · per conversation {_num(per['rack_calls'])}"
        )
        b = r["rack_bytes"]
        yield (
            f"returned bytes · estimate {b['estimate']:,} (lower {b['lower']:,} · upper {b['upper']:,}) · "
            f"share {_pct(r['share']['estimate'])} of {r['observed_bytes']:,} observed · per conversation "
            f"{_num(per['rack_bytes'])}"
        )
        yield f"turns {a['turns']} · per conversation {_num(per['turns'])}"
        yield (
            f"cost ${cost['usd']:,.2f} over {cost['costed']} conversations · MISSING {cost['missing']} · "
            f"partial {cost['partial']} · per conversation {_num(per['usd'], ' USD')}"
        )
        yield f"runner used in {a['runner']['conversations']} conversations · {a['runner']['calls']} `tldrack run` calls"
    rec = result["reconcile"]
    yield ""
    yield (
        f"not in either arm · pre-trial {result['pre_trial']} · unassigned {result['unassigned']} · crossed {result['crossed']}"
    )
    yield f"reconcile · {rec['accounted']} of {rec['conversations']} conversations in the window accounted for · {'ok' if rec['ok'] else 'MISMATCH'}"
