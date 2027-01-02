"""The rehearsal is a CLI client of LEAD. No bridge route accepts a checkout or a test command.

A watcher notes a run once and listens to the normal event stream, independent of the lead's wait
and news cursor. Merge once per changed set of commits. A notice uses the ordinary guarded tell,
bound to the same run and worker. Never turn test output, arbitrary filenames or branch names into
instructions. Nothing in a rehearsal approves a merge or changes a plan.
"""

from __future__ import annotations

import http.client
import json
import time
from collections.abc import Iterator
from pathlib import Path

import click
from voidcraft_world_bridge.shape import typed

from tldrack import mission_cli, plan_ask, plan_doc
from tldrack.lead import rehearsal as engine
from tldrack.lead.runs import STEP_ID_RE


def changes() -> Iterator[None]:
    """Coalesce bursts of rack changes. A heartbeat also catches a local commit made outside the UI."""
    connection = http.client.HTTPConnection("127.0.0.1", mission_cli.status_port(), timeout=45)
    try:
        connection.request("GET", "/events")
        response = connection.getresponse()
        if response.status != 200:
            raise click.ClickException(f"Event stream refused ({response.status})")
        after = time.monotonic() + 5
        while line := response.readline(65536):
            if line in (b"\n", b"\r\n") and time.monotonic() >= after:
                yield None
                after = time.monotonic() + 5
        raise click.ClickException("Event stream closed. Restart the rehearsal after checking the bridge.")
    except (OSError, http.client.HTTPException) as exc:
        raise click.ClickException("Lost the event stream. Restart the rehearsal after checking the bridge.") from exc
    finally:
        connection.close()


def read_run() -> dict | None:
    from tldrack.lead.cli import post

    owner = post("whoami", {"rehearsal": True})
    if owner.get("rehearsal") is not True:
        raise click.ClickException("Update the bridge before rehearsing a live run.")
    if not owner.get("run"):
        return None
    rows = mission_cli.call("/lead/state", missing="No LEAD state")
    return next((r for r in typed(rows.get("runs"), list, []) if isinstance(r, dict) and r.get("id") == owner["run"]), None)


def root_for(run: dict) -> Path:
    key = run.get("repo")
    if not isinstance(key, str) or not key:
        raise click.ClickException("This run has no repository key. Specify local branches instead.")
    repos = mission_cli.call("/plugin/worktree/repos", missing="Worktree plugin is unavailable")
    for repo in typed(repos.get("repos"), list, []):
        if isinstance(repo, dict) and repo.get("key") == key:
            path = typed(repo.get("path"), str, "")
            if path and Path(path).is_absolute():
                return Path(path)
    raise click.ClickException("The worktree plugin no longer serves this run's repository")


def selected(run: dict) -> list[dict]:
    steps = typed(run.get("steps"), list, [])
    result = []
    for row in steps:
        if not isinstance(row, dict) or not STEP_ID_RE.fullmatch(typed(row.get("step_id"), str, "")):
            raise click.ClickException("Invalid step from the bridge")
        if row.get("kind") != "change" or row.get("state") in ("pending", "abandoned", "failed", "spawning"):
            continue
        if row.get("merge_proof") or row.get("outside_plan") or not row.get("branch"):
            continue
        result.append(row)
    return result


def automatic(run: dict, root: Path) -> engine.Batch:
    base = engine.pin(root, "base", run["base"], base=True, require_origin=True)
    tips = tuple(engine.pin(root, s["step_id"], s["branch"]) for s in selected(run))
    return engine.Batch(root, base, tips, run["id"])


def conflict_paths(names: list[str]) -> str:
    paths = []
    for path in names[:3]:
        try:
            safe = plan_ask.path_for_prompt(path, 120, "conflict")
        except plan_doc.PlanError:
            continue
        if safe == path:
            paths.append(f"'{safe}'")
    return ", ".join(paths) or "paths in the lead's rehearsal report"


def proposed(report: dict) -> dict[str, str]:
    """Only name the paths reproduced with each peer. Additional paths may need the whole batch."""
    notices: dict[str, list[str]] = {}
    for row in report["branches"]:
        if row["state"] != "conflict":
            continue
        step = row["step"]
        lines = notices.setdefault(step, [])
        remaining = dict.fromkeys(row["paths"])
        if row["base_paths"]:
            lines.append(f"Conflict with the base at {conflict_paths(row['base_paths'])}.")
            for path in row["base_paths"]:
                remaining.pop(path, None)
        for peer in row["peers"]:
            other = peer["step"]
            names = conflict_paths(peer["paths"])
            lines.append(f"Conflict with {other} at {names}.")
            notices.setdefault(other, []).append(f"Conflict with {step} at {names}.")
            for path in peer["paths"]:
                remaining.pop(path, None)
        if remaining:
            lines.append(f"Conflict with the combined changes at {conflict_paths(list(remaining))}.")
    if report["tests"]["state"] == "failed":
        for step in report["order"]:
            notices.setdefault(step, []).append("The combined affected tests failed. Individual attribution is unknown.")
    # Never truncate inside a quoted path.
    return {
        step: f"Integration rehearsal at base {report['revision'][:10]}. "
        + " ".join(lines[:2])
        + (" See the report for further conflicts." if len(lines) > 2 else "")
        + " Coordinate with the lead. This is information only, with no approval to merge or change scope."
        for step, lines in notices.items()
    }


def notify(batch: engine.Batch, report: dict, run: dict, previous: dict[str, str] | None = None) -> list[dict]:
    from tldrack.lead.cli import post

    rows = {s["step_id"]: s for s in selected(run)}
    receipts = []
    messages = proposed(report)
    if previous is not None:
        for resolved in previous.keys() - messages.keys():
            del previous[resolved]
    for step, text in messages.items():
        row = rows[step]
        outcome = "skipped"
        if previous is not None and previous.get(step) == text:
            receipts.append({"step": step, "outcome": "already notified"})
            continue
        if (
            not run.get("hold")
            and not row.get("parked")
            and row.get("worker_live")
            and row.get("state") in ("working", "ready", "published")
        ):
            if not engine.current(batch):
                report.update(ok=False, stale=True)
                break
            try:
                receipt = post(
                    "tell",
                    {
                        "step": step,
                        "text": text,
                        "from": "integration rehearsal",
                        "rehearsal": {"run": run["id"], "branch": row["branch"], "worker": row["worker_session"]},
                    },
                )
                outcome = typed(receipt.get("outcome"), str, "unknown")
                if previous is not None and outcome in ("delivered", "queued"):
                    previous[step] = text
            except mission_cli.BridgeRefused:
                outcome = "refused"
        receipts.append({"step": step, "outcome": outcome})
    return receipts


def pass_once(
    batch: engine.Batch, run: dict | None, *, affected: bool, timeout: int, send: bool, previous: dict[str, str] | None = None
) -> dict:
    report = engine.rehearse(batch, affected=affected, timeout=timeout)
    if run and not report["stale"]:
        latest = read_run()
        if (
            not latest
            or latest.get("id") != batch.run
            or latest.get("repo") != run.get("repo")
            or automatic(latest, batch.root) != batch
        ):
            report.update(ok=False, stale=True)
        elif send:
            report["notifications"] = notify(batch, report, latest, previous)
    return report


@click.command("rehearse")
@click.argument("branches", nargs=-1)
@click.option("--base", help="Base branch for explicitly named local branches. Prefer the origin tracking ref.")
@click.option("--affected", is_flag=True, help="Run the combined checkout's test adapter as you. Trusted branches only.")
@click.option(
    "--timeout", type=click.IntRange(1, 3600), default=engine.TEST_TIMEOUT, show_default=True, help="Test limit in seconds."
)
@click.option("--notify", "send", is_flag=True, help="Send advisory tells to the current run's affected workers.")
@click.option("--watch", is_flag=True, help="Follow this run on bridge events until it ends. No tests in watch mode.")
@click.option("--json", "as_json", is_flag=True, help="Machine report. In watch mode, one JSON line per changed batch.")
def command(
    branches: tuple[str, ...], base: str | None, affected: bool, timeout: int, send: bool, watch: bool, as_json: bool
) -> None:
    """Try the lead's unmerged changes together, or name local BRANCHES in the current repo.
    Committed tips only. Refresh local refs first. No merge, push, cleanup or plan tick."""

    if branches and (send or watch):
        raise click.UsageError("--notify and --watch require the lead's own run")
    if base and not branches:
        raise click.UsageError("The run supplies its own base. Use --base with explicit branches.")
    if watch and affected:
        raise click.UsageError("Run --affected once, after checking the exact revisions you trust.")
    run = None if branches else read_run()
    if not branches and not run:
        raise click.ClickException("No open LEAD run. Supply local branches to rehearse them independently.")
    root = root_for(run) if run else Path.cwd()
    events = changes()
    previous: dict[str, str] = {}
    last = None
    while True:
        if run:
            batch = automatic(run, root)
        else:
            start = engine.pin(root, "base", base or "main", base=True)
            batch = engine.Batch(root, start, tuple(engine.pin(root, b, b) for b in branches))
        if not batch.tips and not watch:
            raise click.ClickException("No unmerged worker branches to rehearse.")
        if batch != last and batch.tips:
            report = pass_once(batch, run, affected=affected, timeout=timeout, send=send, previous=previous)
            click.echo(json.dumps(report) if as_json else engine.describe(report))
            if not watch:
                if not report["ok"]:
                    raise click.exceptions.Exit(1)
                return
            last = None if report["stale"] else batch
        if not batch.tips:
            previous.clear()
            last = None
        next(events)
        latest = read_run()
        if not run or not latest or latest.get("id") != run["id"] or latest.get("repo") != run["repo"]:
            return
        run = latest
