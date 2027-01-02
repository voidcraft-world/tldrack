"""`tldrack lead …` — the only door a LEAD and its workers use. A client of the running bridge.

Every verb posts to `/lead/<verb>` with the caller's session (its pane, as the hook relay names it), and
a LEAD verb also carries the lead's key, read for this conversation wherever it runs, in tmux or not
(lead/keys.py owns why; `lead_key` finds it). The bridge checks both against the stored run
(lead/service.py). There is NO answer verb: answers to the operator's decisions come only from the
operator's UI (decision_secret.py owns why).

The CLI reads local files for the bridge (`--plan`, `--brief-file`, `--body-file`, a report) and
`git rev-parse HEAD` for `ready`, so the bridge never opens a path an agent named.
"""

from __future__ import annotations

import json
import secrets
import subprocess
import sys
import time
from pathlib import Path

import click

from tldrack import plan_doc, plan_file, plan_page
from tldrack.lead import plan_link, rehearsal_cli
from tldrack.lead.base import DEFAULT_BASE
from tldrack.lead.keys import BIND_VERB, KEY_HEADER, NO_KEY, TOKEN_RE, KeyWriteError
from tldrack.lead.keys import conversation_ok, key_dir, key_file, own_conversation, own_key, read_key, slot_file, write_key
from tldrack.lead.keys import LEAD_VERBS as KEYED_VERBS
from tldrack.lead.merge import GH_TIMEOUT, MERGE_CLI_TIMEOUT
from tldrack.lead.review_choice import LEAD_REVIEW_WAIT_SECONDS
from tldrack.lead.runs import MAX_PARALLEL
from tldrack.mission_cli import BridgeRefused, BridgeUnreachable, MissingRoute, TmuxSilent, call as bridge_call
from tldrack.mission_cli import own_lineage, own_session, require_session
from tldrack.plan_cli import MISSING as PLAN_MISSING
from tldrack.plan_cli import now_utc, tell_rack, today
from tldrack.plan_doc import PlanError
from tldrack.plan_import import import_markdown

MISSING = "this bridge has no LEAD routes yet: restart it (↻ › Restart bridge)"
TIMEOUT = 60  # a spawn fetches origin and builds a worktree in the bridge
#: What a chosen step's review may add to its merge or close: the two `gh` reads that say whether it would go on, and the wait.
REVIEW_CLI_TIMEOUT = 2 * GH_TIMEOUT + LEAD_REVIEW_WAIT_SECONDS
CLOSE_CLI_TIMEOUT = TIMEOUT + REVIEW_CLI_TIMEOUT
#: `lead end` may wait for the run's final review (lead/final_review.py): the longest one, and the readings around it.
END_TIMEOUT = LEAD_REVIEW_WAIT_SECONDS + 180
#: `lead wait`: how long one request may block in the bridge (it holds at most `WAIT_SLICE_MAX`), the margin the
#: socket gets beyond that, and the backoff between asks while the bridge is away (lead/service.py § THE BACKGROUND
#: WAIT, 4). `sleep` is the module's, so a test waits for nothing.
WAIT_SLICE = 25.0
WAIT_MARGIN = 15.0
WAIT_BACKOFF = (1.0, 15.0)
sleep = time.sleep


def post(verb: str, body: dict | None = None, *, timeout: float = TIMEOUT) -> dict:
    """One verb. A LEAD verb carries the lead's key and names its pane only when it has one; a worker's
    verb is its pane's, always."""
    if verb not in KEYED_VERBS:
        return bridge_call(f"/lead/{verb}", {"session": require_session(), **(body or {})}, missing=MISSING, timeout=timeout)
    return lead_call(f"/lead/{verb}", body or {}, missing=MISSING, timeout=timeout)


def lead_call(path: str, body: dict, **kwargs) -> dict:
    """A call that speaks for this lead: its key in `KEY_HEADER`, its pane's session when there is one.

    The verb goes first, with whatever key this shell has. Only when the bridge answers `no_key` to a shell
    that has something to bind with (a pane, or outside one the conversation Claude names: `bind_call`) does
    the CLI bind (lead/keys.py § WHEN IT CHANGES) and ask once more: so a bridge from before lead keys, which
    never answers that, costs no extra round trip, and a refused bind leaves the verb's own answer, which
    names the operator's REKEY."""
    session = own_session()
    payload = {**({"session": session} if session else {}), "binds": True, **body}
    try:
        return bridge_call(path, payload, headers=key_header(own_key(own_lineage())), **kwargs)
    except BridgeRefused as refused:
        if refused.code != NO_KEY or (session is None and own_conversation() is None):
            raise
        try:
            bound = bind_call()
        except TmuxSilent:
            raise  # no word on the key either way: `lead wait` asks again
        except click.ClickException:
            raise refused from None
    return bridge_call(path, payload, headers=key_header(bound), **kwargs)


def verb_unknown(err: BridgeRefused) -> bool:
    """A bridge that has `/lead/<verb>` but not this verb answers 404 with `ok` (so mission_cli.py reads it as a
    refusal, not a missing route) and the sentence `no lead verb '…'` (lead/service.py `handle`)."""
    error = err.body.get("error")
    return err.status == 404 and isinstance(error, str) and error.startswith("no lead verb")


def key_header(key: str | None) -> dict | None:
    return {KEY_HEADER: key} if key else None


def bind_call() -> str:
    """Bind a lead key and keep it in THIS shell's key directory (the bridge's may differ): under the conversation
    the CLI names, else under the pane's lineage. Returns the key; never prints it.

    From this pane, or, in a shell with no pane, for the conversation Claude names: the bridge finds the pane
    that parked it in Claude's background host (lead/keys.py § A PARKED LEAD). The CLI sends what it has and
    proves neither."""
    session, conversation = own_session(), own_conversation()
    if session is None and conversation is None:
        raise click.ClickException(
            "nothing to bind with: this shell is in no tmux pane and names no conversation. Run this from the lead's pane"
        )
    answer = bridge_call(
        f"/lead/{BIND_VERB}",
        {**({"session": session} if session else {}), **({"conversation": conversation} if conversation else {})},
        missing=MISSING,
        timeout=TIMEOUT,
    )
    key, directory = answer.get("key"), key_dir()
    if not isinstance(key, str) or not TOKEN_RE.fullmatch(key):
        raise click.ClickException("the bridge bound no key")
    named = answer.get("conversation")
    slot = answer.get("slot")
    try:
        if conversation_ok(named):
            # A sandboxed CLI may read, but cannot rewrite, the very file the bridge just wrote.
            if read_key(directory, named) != key:
                write_key(key_file(directory, str(named)), key)
        elif isinstance(slot, str) and slot:
            write_key(slot_file(directory, slot), key)
    except KeyWriteError as err:
        raise click.ClickException(str(err)) from err
    return key


def read_text(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    try:
        return Path(path).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise click.ClickException(f"cannot read {path}: {err}") from err


def show(result: dict, *, as_json: bool = False) -> None:
    if as_json:
        click.echo(json.dumps(result, indent=2))
    elif "text" in result:
        click.echo(result["text"])
    else:
        click.echo(json.dumps({k: v for k, v in result.items() if k != "ok"}, indent=2))


def blocking_flags(blocking: bool, assume: str | None) -> dict:
    if blocking == bool(assume):
        raise click.UsageError('say exactly one: --blocking, or --assume "what the work does meanwhile"')
    return {"blocking": blocking, "assume": assume}


# ── the run's plan (lead/plan_link.py owns the why) ──────────────────────────


MARKDOWN_SUFFIXES = (".md", ".markdown")


def converted(source: Path, markdown: str) -> Path | None:
    """A Markdown step plan named at `lead start`, converted beside itself as `<name>.plan.html`, or None.

    A lead is started on a document the operator already has, and for a plan with steps that document was
    Markdown until the format existed. Asking for an import first would be one more thing to remember, so
    the start does it: one new file next to the original, which is never changed, and one line saying so.
    It converts only what reads as a step plan and validates (`plan_import.py`); anything else is a plain
    document and the run starts on it exactly as before, with a line saying why when steps were found but
    did not convert. A conversion already there is used, never redone: its ticks are the plan's now."""
    try:
        imported, warnings = import_markdown(markdown)
    except PlanError:
        return None  # prose, not a step plan
    target = source.with_name(f"{source.stem}.plan.html")
    if target.exists():
        try:
            earlier = plan_file.read_plan(target)
        except PlanError:
            earlier = {}
        if earlier.get("imported_from") == str(source):
            click.echo(f"plan: using {target}, converted from this document earlier")
            return target
        click.echo(
            f"plan: not converted, {target} exists and is not this document's plan. The run starts on the Markdown.", err=True
        )
        return None
    imported["imported_from"] = str(source)
    problems = plan_doc.validate(imported)
    if problems:
        click.echo(
            f"plan: not converted ({len(problems)} problem(s); `tldrack plan import` lists them). The run starts on the Markdown.",
            err=True,
        )
        return None
    try:
        plan_file.write_page(target, plan_page.new_page(imported))
    except PlanError as err:
        click.echo(f"plan: not converted ({err}). The run starts on the Markdown.", err=True)
        return None
    count = plan_doc.progress(imported)
    noted = f", {len(warnings)} note(s) from `tldrack plan import`" if warnings else ""
    click.echo(
        f"plan: converted {source.name} to {target} ({len(imported['steps'])} steps, {count['done']} done{noted}). "
        "That file is the plan now; the Markdown is stale."
    )
    return target


def tldrack_plan(named: str, *, convert: bool = True) -> tuple[str, str] | None:
    """`lead start --plan <file>` on a tldrack plan: its main-checkout path and its data as text, once
    checked and pushed to the rack. A Markdown step plan is converted first (`converted`). None for any
    other document, which starts a run exactly as before."""
    if named == "-":
        return None
    path = plan_file.main_copy(Path(named))
    if not path.is_file():
        return None
    document = read_text(str(path))
    if plan_doc.ISLAND_OPEN not in document:
        made = converted(path, document) if convert and path.suffix.lower() in MARKDOWN_SUFFIXES else None
        if made is None:
            return None
        path = made
    try:
        page = plan_file.read_page(path)
        loaded = plan_doc.checked(plan_doc.read_island(page))
    except PlanError as err:
        raise click.ClickException(
            f"{path} is a tldrack plan the checker refuses (`tldrack plan check --plan {path}`):\n{err}"
        ) from err
    tell_rack(path, loaded, page)
    return str(path), plan_doc.dumps(loaded)


def own_run() -> dict | None:
    """The open run this lead leads, as `/lead/state` shows it: its steps with their plan steps. Found by the
    lead's key (`lead whoami`), so it is the same run in tmux or out of it."""
    try:
        run_id = post("whoami").get("run")
    except (MissingRoute, BridgeRefused) as err:
        if isinstance(err, BridgeRefused) and not verb_unknown(err):
            raise
        # A bridge from before lead keys: the run its pane leads, as it was found then.
        session = require_session()
        runs = bridge_call("/lead/state", missing=MISSING).get("runs") or []
        return next((run for run in runs if run.get("lead_session") == session), None)
    if not run_id:
        return None
    runs = bridge_call("/lead/state", missing=MISSING).get("runs") or []
    return next((run for run in runs if run.get("id") == run_id), None)


def mine() -> str | None:
    """The plan file this lead's run follows (`POST /plan/mine`), asked with the lead's key."""
    return lead_call("/plan/mine", {}, missing=PLAN_MISSING).get("path")


def own_plan() -> tuple[Path, dict]:
    """The tldrack plan this session's run follows."""
    path = mine()
    if not path:
        raise click.ClickException(
            "this run does not follow a tldrack plan: `lead start --plan <plan.html>`, or `tldrack plan import` its Markdown"
        )
    try:
        return Path(path), plan_doc.checked(plan_file.read_plan(Path(path)))
    except PlanError as err:
        raise click.ClickException(str(err)) from err


def from_plan_step(
    plan_step: str, title: str | None, brief_file: str | None, after: tuple[str, ...]
) -> tuple[str, str, list[str]]:
    """A run step's title, brief and `after` from the plan step it delivers; each one given on the command line wins."""
    path, loaded = own_plan()
    try:
        step = plan_doc.step_of(loaded, plan_step)
        brief = plan_link.led_brief(loaded, plan_step, str(path))
    except PlanError as err:
        raise click.ClickException(str(err)) from err
    deps = list(after)
    if not deps:
        in_run = {row["plan_step"]: row["step_id"] for row in (own_run() or {}).get("steps") or [] if row.get("plan_step")}
        for dep in step["after"]:
            if dep in in_run:
                deps.append(in_run[dep])
            elif plan_doc.step_of(loaded, dep)["state"] not in plan_doc.SETTLED:
                raise click.ClickException(
                    f"{plan_step} follows {dep}, which is not done and is not a step of this run. Add it first "
                    f"(`tldrack lead step add <id> --plan-step {dep}`), or say what this step waits on with --after"
                )
    return title or f"{step['id']} · {step['title']}"[:200], read_text(brief_file) if brief_file else brief, deps


def push_plan() -> bool:
    """Tell the bridge the plan as its file says now, before a worker starts, and answer whether it has it. The
    spawn reads the step's brief from that copy (lead/plan_link.py § A STEP STARTS ON WHAT THE PLAN SAYS NOW),
    and a change written while the bridge was down never reached it. Best effort and quiet."""
    try:
        path = mine()
    except click.ClickException:
        return False
    if not path:
        return False
    try:
        with plan_file.locked(Path(path)):
            page = plan_file.read_page(Path(path))
        loaded = plan_doc.checked(plan_doc.read_island(page))
    except PlanError as err:
        click.echo(f"plan not pushed before the spawn: {err}", err=True)
        return False
    return tell_rack(Path(path), loaded, page)


def reconcile_plan(*, expected_run: str | None = None) -> None:
    """Make the plan say what the run did, after a verb that may have moved the run (lead/plan_link.py).
    Best effort for the ordinary lead. An automatic batch on a plan requires this exact run and a
    working mirror before it can spend another worker slot."""
    try:
        path = mine()
        run = own_run() if path else None
    except click.ClickException:
        if expected_run:
            raise
        return
    if expected_run and (not run or run["id"] != expected_run or path != run.get("plan_path")):
        raise click.ClickException("the plan or run changed: read lead status")
    if not path or run is None:
        return
    try:
        loaded, page, said = plan_file.change(
            Path(path),
            lambda plan: plan_link.reconcile(
                plan, run.get("steps") or [], now=now_utc(), today=today(), directory=Path(path).parent
            ),
        )
    except PlanError as err:
        if expected_run:
            raise click.ClickException(f"plan not reconciled: {err}") from err
        click.echo(f"plan not reconciled: {err}", err=True)
        return
    if said:
        if not tell_rack(Path(path), loaded, page) and expected_run:
            raise click.ClickException("the plan changed but the rack was not told: sync it and read lead status")
        click.echo("\n".join(said))
    if expected_run:
        for step in run.get("steps") or []:
            linked = plan_link.plan_step_of(step, loaded)
            if step["state"] == "closed" and linked and plan_doc.step_of(loaded, linked)["state"] != "done":
                raise click.ClickException(f"plan step {linked} is still open after close: read lead status")


@click.group(name="lead")
def lead() -> None:
    """The LEAD launch: a lead runs a planned feature through worker sessions."""


lead.add_command(rehearsal_cli.command)


# ── the lead ─────────────────────────────────────────────────────────────────


@lead.command()
@click.option("--json", "as_json", is_flag=True, help="The raw view, NEXT included.")
def status(as_json: bool) -> None:
    """Everything a wake needs: the run, the steps, questions, decisions, what is new, NEXT."""
    show(post("status"), as_json=as_json)
    if not as_json:
        reconcile_plan()


ADVANCE_LIMIT = 4


def advance_batch(run: str, limit: int, *, waiter: str | None = None) -> tuple[int, str]:
    """Apply one choice at a time. No speculative requests: a lost reply ends this batch."""

    def current() -> dict:
        preview = post("advance")
        if preview["run"] != run:
            raise click.ClickException("the lead's run changed: read lead status")
        if preview.get("shadow"):
            raise click.ClickException("stop shadow mode before advancing automatically")
        return preview

    for count in range(limit):
        preview = current()
        if count == 0 and preview.get("reconcile"):
            reconcile_plan(expected_run=run)
            preview = current()
        if not preview["actions"]:
            return count, preview["reason"]
        action = preview["actions"][0]
        if preview["plan"] and not push_plan():
            raise click.ClickException("cannot advance without pushing the current plan to the rack")
        request = {"apply": run, "action": action, "plan_current": preview["plan"]}
        if waiter is not None:
            request["waiter"] = waiter
        result = post(
            "advance",
            request,
            timeout=CLOSE_CLI_TIMEOUT if action["verb"] == "close" else TIMEOUT,
        )
        click.echo(f"{run} {action['verb']} {result['step']}")
        if preview["plan"]:
            reconcile_plan(expected_run=run)
    return limit, "action limit reached"


@lead.command()
@click.option("--apply", "run", metavar="RUN", help="Run one bounded batch for this exact run id.")
@click.option(
    "--limit", type=click.IntRange(1, MAX_PARALLEL), default=ADVANCE_LIMIT, show_default=True, help="Maximum actions to apply."
)
@click.option("--json", "as_json", is_flag=True, help="Preview as JSON.")
def advance(run: str | None, limit: int, as_json: bool) -> None:
    """Preview routine NEXT actions without consuming news. With --apply RUN, recheck each action,
    close verified merged changes and start registered pending steps. Never merge, retry, answer,
    close a report or override a gate. Use lead status for everything left."""
    if run is None:
        preview = post("advance")
        if as_json:
            show(preview, as_json=True)
        else:
            actions = ", ".join(f"{a['verb']} {a['step']}" for a in preview["actions"])
            click.echo(f"{preview['run']} preview: {actions or preview['reason']}")
        return
    if as_json:
        raise click.UsageError("--json is for preview only")
    done, why = advance_batch(run, limit)
    click.echo(f"{done} action(s): {why}. Read lead status.")


@lead.command()
@click.argument("action", type=click.Choice(["start", "stop", "report"]), default="report")
@click.argument("run", required=False)
@click.option("--json", "as_json", is_flag=True, help="Local aggregate counters as JSON.")
def shadow(action: str, run: str | None, as_json: bool) -> None:
    """Compare the first routine choice on a merge wake with the lead's actual next action.
    Start or stop with the exact RUN id. Observation never acts and ends on a bridge restart.
    With no arguments, report counts across all opted-in runs on this rack."""
    if (action == "report") != (run is None):
        raise click.UsageError("use shadow start RUN, shadow stop RUN or shadow report")
    report = post("shadow", {"action": action, **({"run": run} if run else {})})
    if as_json:
        show(report, as_json=True)
        return
    mode = "on" if report["active"] else "off"
    click.echo(f"Shadow {mode} for this run. Local totals across runs:")
    click.echo(f"{report['merge_wakes']} merge wakes = {report['eligible']} eligible + {report['stopped']} stopped")
    click.echo(
        f"{report['eligible']} eligible = {report['matched']} matched + {report['diverged']} diverged + "
        f"{report['no_action']} no action + {report['pending']} pending"
    )
    for reason, count in sorted(report["stop_reasons"].items()):
        click.echo(f"  {reason}: {count}")
    click.echo(
        f"Matched turns: {report['matched_status_bytes']} status text bytes, "
        f"{report['matched_elapsed_ms']} ms to completed actions (observed, not savings)"
    )
    if report["recording_errors"]:
        click.echo(f"Incomplete counts: {report['recording_errors']} recording errors since restart", err=True)


@lead.command()
@click.option("--plan", "plan", required=True, help="The plan file (or - for stdin).")
@click.option("--title", required=True)
@click.option(
    "--parallel",
    type=click.IntRange(1, MAX_PARALLEL),
    default=None,
    help="The run's live-worker cap. Default: the plan's run.parallel, else the operator's ceiling (MAX WORKERS on "
    "your pane); above the ceiling is clamped.",
)
@click.option(
    "--repo",
    help="The repository the run leads: a key from the worktree plugin's /repos, or a path in it. "
    "Default: the one your session works in, else the plugin's first.",
)
@click.option(
    "--base",
    default=None,
    help=f"Branch on origin for worker worktrees and PRs. Default: the plan's run.base, else {DEFAULT_BASE}.",
)
@click.option("--no-import", "no_import", is_flag=True, help="Do not convert a Markdown step plan into a tldrack plan first.")
@click.option("--whole-plan", "whole_plan", is_flag=True, help="The operator said the whole plan (also the default).")
@click.option(
    "--through-wave",
    "through_wave",
    type=click.IntRange(1),
    help="The operator's boundary: plan steps through this wave and nothing later. A tldrack plan only.",
)
def start(
    plan: str,
    title: str,
    parallel: int | None,
    repo: str | None,
    base: str | None,
    no_import: bool,
    whole_plan: bool,
    through_wave: int | None,
) -> None:
    """Start a run from a plan. The bridge keeps a frozen copy and its hash. A tldrack plan is checked and
    pushed to the rack first, and the run updates it (lead/plan_link.py). A Markdown plan with
    `### [ ] 1.1 · Title` steps is converted to one beside itself first, unless --no-import. A tldrack plan's `run`
    gives the base and the cap; a flag wins over it. The run keeps the
    operator's boundary, --whole-plan or --through-wave N, and refuses a step past it (lead/runs.py § THE
    OPERATOR'S BOUNDARY)."""
    if whole_plan and through_wave is not None:
        raise click.UsageError("say one boundary: --whole-plan or --through-wave N")
    standard = tldrack_plan(plan, convert=not no_import)
    path: str | None
    if standard is not None:
        path, text = standard
        base, parallel = planned(plan_doc.run_settings(json.loads(text)), base, parallel)
    else:
        path, text = (None if plan == "-" else str(Path(plan).expanduser().resolve())), read_text(plan)
    body: dict = {"plan_text": text, "plan_path": path, "title": title, "base": base if base is not None else DEFAULT_BASE}
    if parallel is not None:  # unset: the bridge takes the operator's ceiling (runs.py § THE WORKER CEILING)
        body["parallel"] = parallel
    if through_wave is not None:
        body["through_wave"] = through_wave
    elif whole_plan:
        body["whole_plan"] = True
    if repo is not None:
        body["repo"] = repo_arg(repo)
    show(post("start", body))


def planned(says: dict, base: str | None, parallel: int | None) -> tuple[str | None, int | None]:
    """The run's base and cap: a flag, else what the plan says. A flag that overrules the plan is said, so a lead that
    typed it out of habit hears it while `lead base` and `lead cap` still fix it."""
    for flag, given, wanted in (("--base", base, says.get("base")), ("--parallel", parallel, says.get("parallel"))):
        if given is not None and wanted is not None and given != wanted:
            click.echo(f"plan: it says {flag[2:]} {wanted}; your {flag} {given} wins for this run")
    return (base if base is not None else says.get("base")), (parallel if parallel is not None else says.get("parallel"))


def repo_arg(value: str) -> str:
    """A directory that exists is sent as its absolute path (the bridge never reads a relative one); anything
    else goes as written, a repository key."""
    candidate = Path(value).expanduser()
    return str(candidate.resolve()) if candidate.is_dir() else value


@lead.command()
@click.argument("parallel", type=click.IntRange(1, MAX_PARALLEL))
def cap(parallel: int) -> None:
    """Change the run's live-worker cap, at or under the operator's ceiling (MAX WORKERS on your pane). Lowering it
    kills no worker; it only holds new spawns."""
    result = post("cap", {"parallel": parallel})
    ceiling = f", ceiling {result['ceiling']}" if "ceiling" in result else ""
    click.echo(f"{result['run']}: worker cap {result['parallel']} ({result['worker_live']} live{ceiling})")


@lead.command("base")
@click.argument("branch")
def move_base(branch: str) -> None:
    """Move the run to another base BRANCH on origin, until its first pull request. New workers branch from it. A live
    worker goes on in its own branch, and its pull request opens against the new base."""
    show(post("base", {"base": branch}))


@lead.group()
def step() -> None:
    """The run's steps."""


@step.command("add")
@click.argument("step_id")
@click.option("--title", help="Required unless --plan-step gives it.")
@click.option("--brief-file", help="The worker's brief: its slice of the plan, the files it owns, its acceptance test.")
@click.option(
    "--plan-step",
    help="The step of the run's tldrack plan this step delivers (24.2). Title, brief and --after come from it "
    "unless given. A verified close ticks only ungated steps.",
)
@click.option(
    "--kind",
    type=click.Choice(["change", "report", "ship", "scout"]),  # ship, scout: legacy (step 6.8), read as change, report
    default="change",
    show_default=True,
    help="change: delivers a PR or a merge. report: research that ends in a report. (ship and scout are their old names, taken for one release.)",
)
@click.option(
    "--lane",
    type=click.Choice(["claude", "codex", "any"]),
    default="claude",
    show_default=True,
    help="Who does it. codex suits a visual step: reading images or producing graphics.",
)
@click.option("--after", multiple=True, help="A step that must land first (repeat).")
@click.option(
    "--outside-plan",
    "outside_plan",
    help="Why this step is work the plan does not name (a repair, a follow-on). A run bounded to a wave registers a "
    "step with no --plan-step only with it (lead/runs.py § THE OPERATOR'S BOUNDARY).",
)
def step_add(
    step_id: str,
    title: str | None,
    brief_file: str | None,
    plan_step: str | None,
    kind: str,
    lane: str,
    after: tuple[str, ...],
    outside_plan: str | None,
) -> None:
    if plan_step and outside_plan is not None:
        raise click.UsageError("a step that delivers --plan-step is not outside the plan: give one or the other")
    if plan_step:
        name, brief, deps = from_plan_step(plan_step, title, brief_file, after)
    elif title and brief_file:
        name, brief, deps = title, read_text(brief_file), list(after)
    else:
        raise click.UsageError("give --title and --brief-file, or --plan-step for a step of the run's tldrack plan")
    body = {"id": step_id, "title": name, "brief": brief, "kind": kind, "lane": lane, "after": deps}
    if outside_plan is not None:
        body["outside_plan"] = outside_plan
    show(post("step", {**body, "plan_step": plan_step} if plan_step else body))


@lead.command()
@click.argument("step_id")
@click.option("--follow-up", is_flag=True, help="Into the step's existing worktree (reopened, CI red, worker gone).")
@click.option(
    "--respawn",
    is_flag=True,
    help="Replace a live worker that never ran a turn (its brief never went): the bridge checks that, kills it, "
    "and starts a new one in the same worktree.",
)
def spawn(step_id: str, follow_up: bool, respawn: bool) -> None:
    """Start a worker session for a step: its own worktree, routed profile, parent = you. A step from the plan starts
    on the plan's text as it is now, and not while it follows an unfinished step that no `tldrack plan note` explains."""
    body = {"step": step_id, "follow_up": follow_up, **({"respawn": True} if respawn else {})}
    show(post("spawn", {**body, "plan_current": True} if push_plan() else body))
    reconcile_plan()


@lead.command()
@click.argument("step_id")
@click.argument("text")
@click.option("--from", "source", help='Where the answer comes from: "plan §3", a decision key.')
@click.option("--question", help="The worker question this answers (Q-…).")
@click.option("--supersede", is_flag=True, help="Drop your earlier tells still waiting for this worker: this one replaces them.")
@click.option(
    "--keep-until-delivered",
    "keep",
    is_flag=True,
    help="Never drop this tell for waiting (20 minutes, or a day): it reaches the worker at its next safe moment.",
)
def tell(step_id: str, text: str, source: str | None, question: str | None, supersede: bool, keep: bool) -> None:
    """A message to a step's worker, typed when its pane is safe. It reads as yours, never the operator's.
    The answer is a receipt: its T-id and an outcome, delivered, queued or refused, with why; a refused
    tell prints the same answer and exits 1. A tell that waits 20 minutes is dropped and you are told,
    never typed late, unless it answers a --question or you sent it --keep-until-delivered (a review note
    for a busy worker). A tell to a step still spawning waits behind its brief; `lead receipt T-…` says
    what became of one."""
    body = {"step": step_id, "text": text, "from": source, "question": question, "supersede": supersede}
    if keep:
        body["keep"] = True
    try:
        result = post("tell", body)
    except BridgeRefused as err:
        if "outcome" not in err.body:
            raise  # refused before it was a tell (not this run's lead): no receipt
        show(err.body)  # the same answer a tell that went prints, receipt and all, and then the exit says so
        raise
    show(result)


@lead.command()
@click.argument("tell_id")
@click.option("--json", "as_json", is_flag=True)
def receipt(tell_id: str, as_json: bool) -> None:
    """What one of your tells answered (T-…), and what has become of it since."""
    show(post("receipt", {"tell": tell_id}), as_json=as_json)


@lead.command()
@click.argument("queued")
def drop(queued: str) -> None:
    """Take back one line still waiting for a worker (T-…, from `lead status` § QUEUED)."""
    show(post("drop", {"queued": queued}))


@lead.command()
@click.argument("question_id")
@click.option("--json", "as_json", is_flag=True)
def question(question_id: str, as_json: bool) -> None:
    """One worker question, whole (Q-…): `lead status` shows only the start of a long one."""
    show(post("question", {"question": question_id}), as_json=as_json)


@lead.command()
@click.option("--question", help="Escalate this worker question (Q-…).")
@click.option("--title")
@click.option("--detail", default="")
@click.option("--steps", "steps", multiple=True, help="Steps it parks (blocking) or that carry the assumption.")
@click.option("--blocking", is_flag=True)
@click.option("--assume", help="What the work does meanwhile (non-blocking).")
@click.option("--option", "options", multiple=True, help="An answer the operator can press (2–6).")
@click.option("--withdraw", help="Take back a decision YOU opened that is now moot (D-…); needs --reason.")
@click.option("--reason", help="Why the withdrawn decision no longer needs the operator.")
def escalate(
    question: str | None,
    title: str | None,
    detail: str,
    steps: tuple[str, ...],
    blocking: bool,
    assume: str | None,
    options: tuple[str, ...],
    withdraw: str | None,
    reason: str | None,
) -> None:
    """A real decision for the operator's inbox. Answer what you can from the plan first.
    `--withdraw D-… --reason "…"` takes back one of yours that events have settled; its steps unpark."""
    if withdraw is not None:
        if not reason:
            raise click.UsageError('--withdraw needs --reason "why it is moot"')
        show(post("escalate", {"withdraw": withdraw, "reason": reason}))
        return
    if reason is not None:
        raise click.UsageError("--reason goes with --withdraw")
    body = {
        "question": question,
        "title": title,
        "detail": detail,
        "steps": list(steps) or None,
        **blocking_flags(blocking, assume),
        "options": list(options) or None,
    }
    show(post("escalate", {k: v for k, v in body.items() if v is not None}))


@lead.command()
@click.argument("step_id")
@click.option(
    "--open-pr",
    "open_pr",
    is_flag=True,
    help="AUTO-MERGE only: close although the step's own PR is still open (GitHub must confirm it is the step's "
    "and open). The plan waits for that PR to merge.",
)
def close(step_id: str, open_pr: bool) -> None:
    """End a worker session once the bridge verifies its work (free, no question, no children, clean
    tree, the claimed commit on its pushed branch or a saved report). A change step with no `ready`
    report also closes once its own PR has merged and the tree's HEAD is that PR's head (delivered by hand).
    Under AUTO-MERGE a change step closes only once its own PR is verified merged: `lead merge` it first.
    A verified merge or closed report ticks an ungated step. At an operator gate, it records
    evidence. Run `tldrack plan done <id> "<verdict>"` only on the operator's own words."""
    show(post("close", {"step": step_id, **({"open_pr": True} if open_pr else {})}, timeout=CLOSE_CLI_TIMEOUT))
    reconcile_plan()


@lead.command()
@click.argument("step_id")
def merge(step_id: str) -> None:
    """Merge a step's reviewed pull request: only under AUTO-MERGE, and only once the bridge has checked it
    (the step's own PR, open, not a draft, mergeable, its head the worker's tested commit, checks passing or
    none). A refusal names what is missing. Then `lead close` the step; the steps after it can spawn at once."""
    # It waits out GitHub's passing failures, so it may take minutes (lead/merge.py § RETRYING A TRANSIENT FAILURE), and a
    # chosen step's review before that (lead/step_review.py).
    result = post(
        "merge", {"step": step_id}, timeout=MERGE_CLI_TIMEOUT + REVIEW_CLI_TIMEOUT
    )  # a refusal is a ClickException with its reason
    retried = ", ".join(str(r) for r in result.get("retried") or [])
    tried = f", after {result['tries']} tries: {retried}" if isinstance(result.get("tries"), int) else ""
    click.echo(f"{result['step']}: PR {result['pr']} merged ({result['method']}{tried}). Next: {result['next']}")
    if result.get("review"):
        click.echo(result["review"])


@lead.command()
@click.argument("step_id")
def peek(step_id: str) -> None:
    """The worker's last message: evidence, never authorization."""
    show(post("peek", {"step": step_id}))


@lead.command()
@click.argument("step_id")
def nudge(step_id: str) -> None:
    """Press Enter once more on a worker's unsent brief, only while its pane shows that brief in the input box.

    The typist already retries a typed brief every tick, and enters one it finds in the box after a bridge
    restart. Nudge is for what it will not press again: a brief it counted as sent that still sits in the box
    (`lead status` says the worker never started, and QUEUED shows no brief waiting), or now, not at the next
    tick. Still nothing? `lead spawn <step> --respawn`, or `lead abandon`."""
    show(post("nudge", {"step": step_id}))


@lead.command()
@click.argument("step_id")
@click.option("--reason", required=True)
def abandon(step_id: str, reason: str) -> None:
    """End a step. A live worker goes too only when the bridge proves it never ran a turn; its worktree and branch
    stay for the operator's cleanup."""
    show(post("abandon", {"step": step_id, "reason": reason}))
    reconcile_plan()


@lead.command()
@click.option("--report", "report", default="", help="One paragraph: what landed, what is left.")
def end(report: str) -> None:
    """End the run (every step closed or abandoned). With a final review the operator chose, this waits for it, up to
    five minutes: run it as a background task. The review only advises."""
    show(post("end", {"report": report}, timeout=END_TIMEOUT))


@lead.command()
@click.option("--reason", required=True, help="The operator's words: why the run stops here.")
def hold(reason: str) -> None:
    """Hold the run where it is, because the operator said so: no spawn, merge or end until their own prompt lifts it,
    and no wake or LEAD STALLED meanwhile. Workers already running keep working (lead/runs.py § A HELD RUN)."""
    show(post("hold", {"reason": reason}))


@lead.command()
@click.option(
    "--operator-said",
    "operator_said",
    required=True,
    help="The operator's own prompt that lifts the hold, quoted. Kept in the run's history.",
)
def resume(operator_said: str) -> None:
    """Lift the operator's hold, only when the operator's own prompt says so: the run continues within its scope, and
    NEXT is yours again. Never on your own judgment. Not `adopt`, which takes over a run whose lead is gone."""
    show(post("resume", {"operator_said": operator_said}))


@lead.command()
@click.argument("run_id")
def adopt(run_id: str) -> None:
    """Lead a run whose lead is gone (the operator said "resume <run>"). The run's key moves to this
    conversation: the gone lead's stops working, wherever it still runs."""
    show(post("adopt", {"run": run_id}))


@lead.command()
@click.option(
    "--after",
    type=click.IntRange(0),
    help="The cursor the last wait printed: only news after it. Default: the run's own checkpoint.",
)
@click.option(
    "--timeout", type=click.FloatRange(0), default=0, show_default=True, help="Give up after this many seconds (0: never)."
)
@click.option("--json", "as_json", is_flag=True, help="The event and its cursor as JSON.")
@click.option(
    "--advance",
    "advance_run",
    metavar="RUN",
    help="On verified merges, advance up to four actions total and keep waiting while work is in flight.",
)
def wait(after: int | None, timeout: float, as_json: bool, advance_run: str | None) -> None:
    """Your wake when no pane can be typed into: run it as a BACKGROUND task, one at a time. It returns at
    once with any news after the cursor, else blocks until some arrives, prints that one event and the
    cursor to re-arm from, and exits: the exit is the wake. Then `lead status`, act on NEXT, and arm the
    next one. It never marks news read; `lead status` does (lead/service.py § THE BACKGROUND WAIT)."""
    if advance_run is not None and as_json:
        raise click.UsageError("--advance cannot be combined with --json")
    remaining = ADVANCE_LIMIT
    waiter = secrets.token_urlsafe(12)
    deadline = time.monotonic() + timeout if timeout else None
    backoff = WAIT_BACKOFF[0]
    told_held = False
    body: dict = {"waiter": waiter, "first": True, "slice": WAIT_SLICE, **({"after": after} if after is not None else {})}
    if advance_run is not None:
        body["advance_run"] = advance_run
    while True:
        try:
            answer = lead_call("/lead/wait", body, missing=MISSING, timeout=WAIT_SLICE + WAIT_MARGIN)
        except (BridgeUnreachable, BridgeRefused, TmuxSilent) as err:
            if isinstance(err, BridgeRefused) and verb_unknown(err):
                raise click.ClickException("this bridge has no `lead wait` yet: a restart adds it") from err
            if isinstance(err, BridgeRefused) and err.status < 500:
                raise  # refused for good: no key (the run was resumed elsewhere), a bad cursor
            if deadline is not None and time.monotonic() >= deadline:
                raise
            # The bridge is away (a restart), or tmux is slow: the checkpoint and the run wait in the bridge's store.
            sleep(backoff)
            backoff = min(backoff * 2, WAIT_BACKOFF[1])
            continue
        backoff = WAIT_BACKOFF[0]
        body.pop("advanced", None)
        body["first"] = False  # every later ask is this wait reconnecting, not the lead acting (§ 6)
        if answer.get("event") is not None:
            if advance_run is not None and answer["event"]["kind"] == "merged":
                done, reason = advance_batch(advance_run, remaining, waiter=waiter)
                remaining -= done
                if done and reason == "working" and (deadline is None or time.monotonic() < deadline):
                    # Reuse the existing waiter, not a first arm: a newer wait still wins. The
                    # next --after acknowledges this event, which remains in the status history.
                    body["after"] = answer["cursor"]
                    body["advanced"] = True
                    continue
                click.echo(f"advance: {reason}")
            show(answer, as_json=as_json)
            sys.stdout.flush()
            try:  # the handoff: the checkpoint moves past this event. Lost, the next wait hands it over again.
                lead_call("/lead/wait", {"ack": answer["cursor"]}, missing=MISSING, timeout=TIMEOUT)
            except click.ClickException as err:
                click.echo(
                    f"(the bridge did not record this handoff: {err.message}. Re-arm with --after {answer['cursor']})", err=True
                )
            return
        if answer.get("superseded") or answer.get("run") is None:
            show(answer, as_json=as_json)
            return
        if answer.get("held") and not told_held:  # said once; the wait keeps blocking (§ THE BACKGROUND WAIT, 9)
            click.echo(answer["text"], err=True)
            told_held = True
        elif not answer.get("held"):
            told_held = False
        if deadline is not None and time.monotonic() >= deadline:
            text = f"no news for {int(timeout)}s: re-arm `tldrack lead wait` as a background task"
            if answer.get("held"):
                text = f"{answer['text']} (no news for {int(timeout)}s: re-arm `tldrack lead wait` as a background task)"
            show(
                {"ok": True, "run": answer.get("run"), "event": None, "cursor": answer.get("cursor"), "text": text},
                as_json=as_json,
            )
            return


@lead.command()
@click.option("--json", "as_json", is_flag=True)
def whoami(as_json: bool) -> None:
    """The run this lead's key leads, and its rack session if one is live. Reads only."""
    result = post("whoami")
    if as_json:
        show(result, as_json=True)
    elif result.get("run"):
        click.echo(f"{result['run']} · {result['title']} · " + (result.get("session") or "no live rack session"))
    else:
        click.echo("this lead leads no open run (`tldrack lead start` or `adopt`)")


@lead.command()
def bind() -> None:
    """Get a lead key: from the lead's own rack pane, or for a lead Claude moved to its background host.
    Every lead verb does this by itself when the bridge asks for one; this says why when the bridge refuses
    (lead/keys.py § WHEN IT CHANGES)."""
    bind_call()
    click.echo("bound: this lead's `tldrack lead` calls carry its key now")


# ── a worker ───────────────────────────────────────────────────────────────────


@lead.command()
@click.option("--ask", "ask", help="Ask the operator to set or move the boundary, saying why. Only their answer moves it.")
def scope(ask: str | None) -> None:
    """The run's boundary: the whole plan, through a wave, or no more steps (lead/runs.py § THE OPERATOR'S BOUNDARY)."""
    show(post("scope", {"ask": ask} if ask is not None else {}))


@lead.command()
def brief() -> None:
    """Your step's whole brief, and the operator decisions that bind it."""
    show(post("brief"))


@lead.command()
@click.argument("text")
@click.option("--blocking", is_flag=True, help="You cannot go on without the answer: end your turn after.")
@click.option("--assume", help="What you do meanwhile.")
def ask(text: str, blocking: bool, assume: str | None) -> None:
    """A question for your lead (never the operator directly, never AskUserQuestion)."""
    show(post("ask", {"text": text, **blocking_flags(blocking, assume)}))


@lead.command()
@click.argument("stage", type=click.Choice(["research", "implement", "validate", "blocked", "failed"]))
@click.option("--note", default="")
def progress(stage: str, note: str) -> None:
    show(post("progress", {"stage": stage, "note": note}))


@lead.command()
@click.option("--title", required=True, help="The PR title.")
@click.option("--body-file", required=True, help="The PR body (Markdown).")
def ready(title: str, body_file: str) -> None:
    """Report the tested HEAD of this worktree. Commit first; edit nothing after. The bridge pushes it."""
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, check=False).stdout.strip()
    if dirty:
        raise click.ClickException("commit (or remove) every change first: ready reports one tested commit")
    show(post("ready", {"head": head, "title": title, "body": read_text(body_file)}))


@lead.command()
@click.argument("path")
def report(path: str) -> None:
    """Save a report step's report from PATH, or from stdin with `-` (the bridge keeps a copy; your worktree can go).
    Run it again to replace the report until your lead closes the step.

    Pipe it, or keep its file outside your worktree: lead/close.py § A SAVED REPORT'S OWN COPY — see the note there."""
    show(post("report", {"text": read_text(path)}))


@lead.command(hidden=True)  # a worker reads of it in its brief; `lead --help` is its lead's too (lessons/assign.py)
@click.argument("lesson_id")
@click.option("--wrong", "why", required=True, help="Why it is wrong, for the operator: up to 1000 characters.")
def lesson(lesson_id: str, why: str) -> None:
    """Say that a lesson your brief gave you (L-…) is wrong. No new step is given it until the operator decides.

    Safe to run again: the same words are one report. Then carry on with your brief."""
    require_session()
    # Not `post`: this request is strict, and names no session. The bridge knows its pane.
    said = bridge_call(
        "/lead/lesson",
        {"lesson": lesson_id, "reason": why},
        missing="this bridge has no `lead lesson` yet: a restart adds it",
        timeout=TIMEOUT,
    )
    heard = "you had reported this already" if said["replayed"] else "reported wrong"
    click.echo(f"{said['lesson']}: {heard}. The operator decides what becomes of it. Carry on with your brief.")
