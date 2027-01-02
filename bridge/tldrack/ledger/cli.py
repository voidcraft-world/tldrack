"""`tldrack ledger …` — the session ledger from a terminal. What it is: `ledger/__init__.py`."""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from datetime import timezone
from pathlib import Path

import click

from tldrack import retrieval
from tldrack.ledger.audience import CHILD_KINDS, CLASS_ORDER, measure
from tldrack.ledger.export import export_decisions, export_pairs, search
from tldrack.ledger.ingest import AlreadyRunning, ingest, ledger_status, load_roots
from tldrack.ledger.rack_calls import BRIDGE_PORTS, WINDOW_DAYS, render
from tldrack.ledger.rack_calls import measure as measure_rack_calls
from tldrack.ledger.store import DB_NAME, connect, ledger_dir
from tldrack.ledger.trial_arms import DEFAULT_SAMPLE, SAMPLES, compare
from tldrack.ledger.trial_arms import render as render_trial
from tldrack.rack_metrics import resolve_metrics_path


def _require_dir():
    root = ledger_dir()
    if root is None:
        raise click.ClickException("the ledger is off: set TLDRACK_LEDGER_DIR (or the data directory, `tldrack/paths.py`)")
    return root


def _read_ledger() -> sqlite3.Connection:
    """A read-only connection for a reading command. A ledger nothing has been ingested into yet (a fresh
    install) is said in one line: SQLite's read-only open cannot create the file and raises otherwise."""
    root = _require_dir()
    if not (root / DB_NAME).is_file():
        raise click.ClickException("no conversations indexed yet: run `tldrack ledger ingest` first")
    return connect(root, readonly=True)


def _gb(n: int) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e8 else f"{n / 1e6:.1f} MB"


@click.group(name="ledger")
def ledger_group() -> None:
    """The session ledger: every agent conversation on this Mac, kept, and the human decisions in it."""


@ledger_group.command(name="ingest")
@click.option(
    "--only",
    type=click.Choice(["claude", "codex", "bridge"]),
    default=None,
    help="One source only (the gone-file pass then skips).",
)
@click.option("--quiet", is_flag=True, help="Only the summary line.")
def ingest_cmd(only: str | None, quiet: bool) -> None:
    """Archive and index everything new. Safe to run any time; a second run waits for nobody."""
    root = _require_dir()
    log = None if quiet else (lambda msg: click.echo(msg, err=True))
    try:
        totals = ingest(root, only=only, log=log)
    except AlreadyRunning:
        click.echo("ledger · an ingest is already running")
        return
    click.echo(
        f"ledger · {totals['files_changed']}/{totals['files_seen']} files changed · "
        f"{_gb(totals['bytes_read'])} read · {_gb(totals['bytes_archived'])} archived · "
        f"{totals['rows_inserted']} side rows · {totals['errors']} errors · {totals['seconds']} s"
    )


@ledger_group.command(name="status")
@click.option("--json", "as_json", is_flag=True)
def status_cmd(as_json: bool) -> None:
    """What the ledger holds — counts only."""
    status = ledger_status(ledger_dir(), roots=load_roots())
    if as_json:
        click.echo(json.dumps(status, indent=2, default=str))
        return
    if not status.get("enabled"):
        click.echo(f"ledger · off — {status.get('reason')}")
        return
    if not status.get("ingested"):
        click.echo(f"ledger · {status['dir']} · never ingested — run `tldrack ledger ingest`")
        return
    files = status["files"]
    click.echo(
        f"ledger · {status['dir']} · db {_gb(status['db_bytes'])} · archive {_gb(files['archive_bytes'])} "
        f"of {_gb(files['source_bytes'])} source · {files['outlived_source']} files outlived their source"
    )
    click.echo(
        f"sessions · {sum(status['sessions'].values())} · "
        + " · ".join(f"{k} {v}" for k, v in sorted(status["sessions"].items()))
    )
    human = {k: v for k, v in status["events"].items() if k.startswith("human:")}
    machine = {k: v for k, v in status["events"].items() if k.startswith("machine:")}
    click.echo(f"human decisions · {sum(human.values())} · " + " · ".join(f"{k[6:]} {v}" for k, v in sorted(human.items())))
    if machine:
        click.echo(
            f"machine decisions · {sum(machine.values())} · " + " · ".join(f"{k[8:]} {v}" for k, v in sorted(machine.items()))
        )
    click.echo(f"turns {status['turns']} · messages {status['messages']} · tool calls {status['tool_calls']}")
    if status["bridge_rows"]:
        click.echo("side ledgers · " + " · ".join(f"{k} {v}" for k, v in sorted(status["bridge_rows"].items())))
    risk = status["at_risk"]
    if risk["count"]:
        click.echo(
            f"AT RISK · {risk['count']} transcripts near the reaper and not fully archived "
            f"(oldest {risk['oldest_age_days']} d) — run ingest now"
        )
    if status.get("running"):
        click.echo("an ingest is running now")


def _since(days: float | None) -> float:
    return time.time() - days * 86400 if days else 0.0


@ledger_group.command(name="export")
@click.argument("kind", type=click.Choice(["pairs", "decisions"]))
@click.option("--days", type=float, default=None, help="Only the last N days.")
@click.option("--machine", is_flag=True, help="decisions: include the machine's (auto-review, auto-mode blocks).")
def export_cmd(kind: str, days: float | None, machine: bool) -> None:
    """JSONL to stdout: `pairs` (turn end → what the human did next) or `decisions` (every human event)."""
    conn = _read_ledger()
    try:
        rows = export_pairs(conn, _since(days)) if kind == "pairs" else export_decisions(conn, _since(days), machine)
        for row in rows:
            sys.stdout.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    finally:
        conn.close()


@ledger_group.command(name="audience")
@click.option("--days", type=float, default=None, help="Only the last N days.")
@click.option(
    "--metrics",
    "metrics_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="The rack-metrics database the signals come from (default: the bridge's own).",
)
@click.option("--json", "as_json", is_flag=True)
def audience_cmd(days: float | None, metrics_path: Path | None, as_json: bool) -> None:
    """Where each ⚠️ landed (held · new · repeat · retired) against the in-process children running then."""
    conn = _read_ledger()
    try:
        result = measure(conn, since=_since(days), metrics_path=metrics_path or resolve_metrics_path())
    finally:
        conn.close()
    if as_json:
        click.echo(json.dumps(result, indent=2))
        return
    free, held_bg = result["free_with_children"], result["held_background_with_children"]
    every = result["all_with_children"]
    click.echo(
        f"⚠️ {result['warnings']} · unlinked {result['unlinked']} · classified by landing "
        f"{result['classified_by']['landing']} · by signal {result['classified_by']['signal']}"
    )
    click.echo(f"{'class':<16}" + "".join(f"{kind:>10}" for kind in CHILD_KINDS))
    for name in CLASS_ORDER:
        cells = result["classes"][name]
        if sum(cells.values()):
            click.echo(f"{name:<16}" + "".join(f"{cells[kind]:>10}" for kind in CHILD_KINDS))
    click.echo(f"FREE with children running · {free['n']} of {free['of']}  (the misses: ⚠️ shown while its own agents ran)")
    click.echo(f"HELD bg with children · {held_bg['n']} of {held_bg['of']}  (held, for the wrong reason)")
    click.echo(f"ALL with children · {every['n']} of {every['of']}")


@ledger_group.command(name="trial-arms")
@click.option(
    "--sample", type=click.Choice(list(SAMPLES)), default=DEFAULT_SAMPLE, show_default=True, help="Which conversations."
)
@click.option("--days", type=click.FloatRange(1, 365), default=WINDOW_DAYS, show_default=True, help="The window's length.")
@click.option(
    "--until",
    type=click.DateTime(formats=["%Y-%m-%d", "%Y-%m-%dT%H:%M:%S"]),
    default=None,
    help="The window's end (UTC); default the ledger's newest session start.",
)
@click.option("--json", "as_json", is_flag=True)
def trial_arms_cmd(sample: str, days: float, until, as_json: bool) -> None:
    """The script runner trial, arm by arm: rack calls, returned bytes, turns, cost and runner use, with
    what is missing counted as missing. The rules: `ledger/trial_arms.py`. Counts and totals only."""
    end = until.replace(tzinfo=timezone.utc).timestamp() if until else None
    conn = _read_ledger()
    try:
        result = compare(conn, sample=sample, days=days, until=end)
    finally:
        conn.close()
    if as_json:
        click.echo(json.dumps(result, indent=2))
        return
    for line in render_trial(result):
        click.echo(line)


@ledger_group.command(name="rack-calls")
@click.option("--days", type=float, default=WINDOW_DAYS, show_default=True, help="The window's length.")
@click.option(
    "--until",
    type=click.DateTime(formats=["%Y-%m-%d", "%Y-%m-%dT%H:%M:%S"]),
    default=None,
    help="The window's end (UTC); default the ledger's newest session start.",
)
@click.option("--port", "ports", type=int, multiple=True, help="A bridge port (repeatable); default the live and dev racks'.")
@click.option(
    "--sample", type=int, default=0, help="Also list N rack calls by ledger file id and tool-call id, to check by hand."
)
@click.option("--json", "as_json", is_flag=True)
def rack_calls_cmd(days: float, until, ports: tuple[int, ...], sample: int, as_json: bool) -> None:
    """How much of each cohort's context is rack call output (LEAD, worker, plain): the protocol is
    `ledger/rack_calls.py`'s. Counts, bytes and verbs only."""
    end = until.replace(tzinfo=timezone.utc).timestamp() if until else None
    conn = _read_ledger()
    try:
        result = measure_rack_calls(conn, days=days, until=end, ports=frozenset(ports) or BRIDGE_PORTS, sample=sample)
    finally:
        conn.close()
    if as_json:
        click.echo(json.dumps(result, indent=2))
        return
    for line in render(result):
        click.echo(line)
    for row in result.get("sample", []):
        click.echo(
            f"  sample · {row['cohort']:<6} file {row['file_id']:>6} · {row['call_id']} · {','.join(row['verbs'])} · "
            f"result {row['result_bytes']} B · deferred {row['deferred_bytes']} B · mixed {row['mixed']}"
        )


@ledger_group.command(name="search")
@click.argument("query")
@click.option("--limit", type=int, default=20)
@click.option("--json", "as_json", is_flag=True, help="Print matches as a JSON array with timestamps in epoch seconds.")
def search_cmd(query: str, limit: int, as_json: bool) -> None:
    """Full-text search over every human and agent message."""
    conn = _read_ledger()
    try:
        matches = search(conn, query, limit)
        if as_json:
            click.echo(json.dumps(matches, indent=2))
            return
        for row in matches:
            stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["ts"])) if row["ts"] else "?"
            click.echo(f"{stamp} {row['source']}/{row['profile']} {row['role']:>6} {row['session_id']}  {row['snippet']}")
    finally:
        conn.close()


@ledger_group.command(name="ask")
@click.argument("question")
@retrieval.budget_option
def ask_cmd(question: str, budget: int) -> None:
    """Which sessions had the most turns, tool calls, interruptions, compactions, input tokens or output tokens?"""
    from contextlib import closing
    from tldrack.ledger.recall import leaders

    with closing(_read_ledger()) as conn:
        answer = leaders(conn, question)
    if answer is None:
        raise click.UsageError("unsupported question. See ledger ask --help for metrics or ledger recall for dialogue")
    metric, rows = answer
    retrieval.display(f"Local ledger · up to 20 main transcripts by recorded {metric}", rows, budget)


@ledger_group.command(name="recall")
@retrieval.options
@click.option("--session", help="One exact session id. Otherwise search across the local ledger.")
def recall_cmd(query: str, literal: bool, semantic: bool, budget: int, session: str | None) -> None:
    """Rank up to 500 indexed dialogue excerpts locally, excluding machine messages."""
    from contextlib import closing
    from tldrack.ledger.recall import recall

    with closing(_read_ledger()) as conn:
        result = recall(conn, query, not literal, session, semantic)
    retrieval.display(
        "Local ledger · up to 500 keyword candidates" + retrieval.model_note(result.embedded),
        ((f"[{h.doc.ref}] {h.why}", h.excerpt) for h in result.hits),
        budget,
    )


if __name__ == "__main__":  # `python -m tldrack.ledger.cli ingest` — the bridge's child
    ledger_group()
