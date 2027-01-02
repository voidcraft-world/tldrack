"""`tldrack plan …`: the only door to a plan file, for an agent, a worker or the operator.

Every verb works on the file alone, so a plan can be written, checked and ticked with no bridge
running. A verb that changes the file then pushes the result to the bridge (`plans.py`), which is how
the rack's PLAN card moves on the tick. The CLI reads the file and sends its text; the bridge never
opens a path an agent named (`lead/cli.py` states the same rule). A bridge that is down, or older
than the route, is a line on stderr and never a failed tick: the file is the plan.

Which file a verb means, the lock and the write: owned by `plan_file.py`. What a plan is: owned by
`plan_doc.py`. The format as an author reads it: `plan_guide.py`.

`sync` also takes a Markdown file: the session's own checklist, parsed here and kept by the bridge, with
`tick` and `checklist` beside it. A checklist lives only on the rack, so those verbs need a bridge. Owned by
`checklists.py` — see the note there.
"""

from __future__ import annotations

import datetime
import getpass
import json
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import click

from tldrack import checklists, plan_checks, plan_doc, plan_file, plan_page
from tldrack.lead.base import DEFAULT_BASE
from tldrack.mission_cli import call as bridge_call
from tldrack.mission_cli import own_session
from tldrack.plan_doc import PlanError
from tldrack.plan_guide import GUIDE
from tldrack.plan_import import import_markdown
from tldrack.project_map import handoff, wire

T = TypeVar("T")

PLAN_ENV = "TLDRACK_PLAN"
MISSING = "this bridge has no plan routes yet: restart it (↻ › Restart bridge)"
CHECKLIST_MISSING = "this bridge has no checklist routes yet: restart it (↻ › Restart bridge)"
HTML_SUFFIXES = (".html", ".htm")
PUSH_TIMEOUT = 10
#: The bridge reads again what an approved note rests on, once of it with the plan's lock held.
HANDOFF_TIMEOUT = 15

plan_option = click.option(
    "--plan",
    "-p",
    "plan_arg",
    envvar=PLAN_ENV,
    help=f"The plan file. Default: ${PLAN_ENV}, then the plan this session follows on the rack.",
)


def fail(err: PlanError) -> click.ClickException:
    return click.ClickException(str(err))


def resolve(plan_arg: str | None) -> Path:
    """The plan file a verb means (`plan_file.py` § which copy)."""
    if plan_arg:
        path = plan_file.main_copy(Path(plan_arg))
        if not path.is_file():
            raise click.ClickException(f"no plan at {path}")
        return path
    session = own_session()
    if session is not None:
        try:
            found = bridge_call("/plan/mine", {"session": session}, missing=MISSING).get("path")
        except click.ClickException:
            found = None
        if isinstance(found, str) and Path(found).is_file():
            return Path(found)
    raise click.ClickException(f"name the plan: --plan <file> (or ${PLAN_ENV}). The rack knows no plan this session follows")


def tell_rack(path: Path, plan: dict, page: str, *, required: bool = False) -> bool:
    """Push the plan as written, and say whether it landed. Never fails a tick (module note); `sync` passes `required`."""
    try:
        body = {"path": str(path), "plan": plan, "page": page, "session": own_session()}
        bridge_call("/plan", body, missing=MISSING, timeout=PUSH_TIMEOUT)
    except click.ClickException as err:
        if required:
            raise
        click.echo(f"the rack was not told ({err.message}). The file is written; `tldrack plan sync` tells it later.", err=True)
        return False
    return True


def changed(path: Path, mutate: Callable[[dict], T], *, restamp: bool = False) -> tuple[dict, T]:
    """One locked change, then the push."""
    plan, result, _told = changed_and_told(path, mutate, restamp=restamp)
    return plan, result


def changed_and_told(path: Path, mutate: Callable[[dict], T], *, restamp: bool = False) -> tuple[dict, T, bool]:
    """`changed`, and whether the push landed."""
    try:
        plan, page, result = plan_file.change(path, mutate, restamp=plan_page.stamp if restamp else None)
    except PlanError as err:
        raise fail(err) from err
    return plan, result, tell_rack(path, plan, page)


def who(name: str | None) -> str:
    """Who a claim is for: `--as`, else this pane's session, else the account."""
    return name or own_session() or getpass.getuser()


def now_utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    return datetime.date.today().isoformat()


def load(path: Path) -> dict:
    try:
        return plan_doc.checked(plan_file.read_plan(path))
    except PlanError as err:
        raise fail(err) from err


@click.group(name="plan")
def plan() -> None:
    """A tldrack plan: one HTML file that is the plan, ticked under a lock and drawn on the rack. `guide` has the format.
    `sync FILE.md` keeps a session's own Markdown checklist instead, with `tick` and `checklist`."""


# ── writing a plan ───────────────────────────────────────────────────────────


@plan.command()
def guide() -> None:
    """The format, for whoever writes a plan."""
    click.echo(GUIDE, nl=False)


@plan.command()
@click.argument("file", type=click.Path(dir_okay=False, path_type=Path))
@click.option("--title", required=True, help="What the plan delivers, in one line.")
@click.option("--force", is_flag=True, help="Replace a file that is already there.")
def new(file: Path, title: str, force: bool) -> None:
    """Write a new plan file: the smallest valid plan, shaped to fill in."""
    path = file.expanduser().resolve()
    if path.exists() and not force:
        raise click.ClickException(f"{path} exists: --force replaces it")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        plan_file.write_page(path, plan_page.new_page(plan_doc.checked(plan_doc.empty_plan(title))))
    except (PlanError, OSError) as err:
        raise click.ClickException(str(err)) from err
    click.echo(f"wrote {path}\nFill in the tldrack-plan block (`tldrack plan guide`), then: tldrack plan draw --plan {path}")


@plan.command()
@plan_option
def check(plan_arg: str | None) -> None:
    """Every problem with the plan, as `path: what is wrong`. Exit 1 when there is one."""
    path = resolve(plan_arg)
    try:
        loaded = plan_file.read_plan(path)
    except PlanError as err:
        raise fail(err) from err
    problems = plan_doc.validate(loaded)
    if problems:
        raise click.ClickException(f"{path}: {len(problems)} problem(s)\n" + "\n".join(f"  {problem}" for problem in problems))
    base = plan_doc.run_settings(loaded).get("base")
    if base and base != DEFAULT_BASE:
        click.echo(
            f"Keep origin/{base} available until the run ends. If this repository deletes head branches on merge, "
            f"merging {base} into another branch can leave later workers without a base.",
            err=True,
        )
    click.echo(
        f"ok: {len(loaded['steps'])} steps in {len(loaded['phases'])} phases, {max(plan_doc.waves(loaded).values())} waves"
    )


@plan.command()
@plan_option
def draw(plan_arg: str | None) -> None:
    """Tidy the block, stamp the current page into the file, and tell the rack."""
    path = resolve(plan_arg)
    changed(path, lambda _plan: None, restamp=True)
    click.echo(f"drew {path}")


@plan.command()
@click.argument("file", required=False, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@plan_option
def sync(file: Path | None, plan_arg: str | None) -> None:
    """Tell the rack what a file says now. Changes nothing in the file.

    An HTML plan (--plan, or FILE.html): the plan, after a hand edit. A Markdown FILE: this session's own
    checklist, its `- [ ]` / `- [~]` (working) / `- [x]` items, counted on this session's row. Sync it again
    after each edit; a tick (`tldrack plan tick`) the file never heard of is kept."""
    if file is not None and file.suffix.lower() not in HTML_SUFFIXES:
        sync_checklist(file)
        return
    path = resolve(str(file) if file is not None else plan_arg)
    with plan_file.locked(path):
        try:
            page = plan_file.read_page(path)
        except PlanError as err:
            raise fail(err) from err
    try:
        loaded = plan_doc.checked(plan_doc.read_island(page))
    except PlanError as err:
        raise fail(err) from err
    tell_rack(path, loaded, page, required=True)
    click.echo(f"synced {path}")


def sync_checklist(file: Path) -> None:
    """`sync FILE.md`: parse here, send the items (the bridge never opens the file: module note)."""
    path = file.expanduser().resolve()
    try:
        parsed = checklists.parse_markdown(path.read_text(encoding="utf-8"), path.stem)
    except (checklists.ChecklistError, OSError, UnicodeDecodeError) as err:
        raise click.ClickException(f"cannot sync {path}: {err}") from err
    body = {**parsed, "source": str(path)}
    view = bridge_call("/checklist/sync", body, missing=CHECKLIST_MISSING, timeout=PUSH_TIMEOUT)["checklist"]
    click.echo(
        f"{checklists.checklist_text(view)}\n\nsynced {path}: this session's row reads {view['progress']['done']}/{view['progress']['total']}"
    )


@plan.command()
@click.argument("item")
@click.option("--done", "state", flag_value="done", default=True, help="Mark it done (the default).")
@click.option("--working", "state", flag_value="working", help="Mark it the one being worked on.")
@click.option("--todo", "state", flag_value="todo", help="Back to not started.")
@click.option(
    "--of", "of", help="Whose checklist: a session above this one. Default: this session's own, else the nearest above."
)
def tick(item: str, state: str, of: str | None) -> None:
    """Tick one checklist item, by its id or its number (`tldrack plan checklist` lists both). The owner may,
    and so may a session it started. The rack keeps the tick; the Markdown file is not changed."""
    body = {"item": item, "state": state, **({"of": of} if of else {})}
    view = bridge_call("/checklist/tick", body, missing=CHECKLIST_MISSING, timeout=PUSH_TIMEOUT)["checklist"]
    click.echo(
        f"{state} {view.get('ticked', item)} on {view['title']}: {view['progress']['done']}/{view['progress']['total']} done"
    )


@plan.command()
@click.option(
    "--of", "of", help="Whose checklist: a session above this one. Default: this session's own, else the nearest above."
)
def checklist(of: str | None) -> None:
    """The checklist `tick` would touch: every item with its id and state."""
    view = bridge_call("/checklist/mine", {"of": of} if of else {}, missing=CHECKLIST_MISSING)["checklist"]
    click.echo(checklists.checklist_text(view))


@plan.command("import")
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--out", required=True, type=click.Path(dir_okay=False, path_type=Path), help="The plan file to write.")
@click.option("--force", is_flag=True, help="Replace a file that is already there.")
def import_plan(source: Path, out: Path, force: bool) -> None:
    """Convert an existing Markdown step plan, once. After it the Markdown is stale."""
    target = out.expanduser().resolve()
    if target.exists() and not force:
        raise click.ClickException(f"{target} exists: --force replaces it")
    origin = plan_file.main_copy(source)
    try:
        imported, warnings = import_markdown(origin.read_text(encoding="utf-8"))
    except (PlanError, OSError, UnicodeDecodeError) as err:
        raise click.ClickException(f"cannot import {origin}: {err}") from err
    imported["imported_from"] = str(origin)
    problems = plan_doc.validate(imported)
    if problems:
        raise click.ClickException(
            f"{origin} does not convert to a valid plan; nothing was written. Fix the Markdown and import again:\n"
            + "\n".join(f"  {problem}" for problem in problems)
        )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        page = plan_page.new_page(imported)
        plan_file.write_page(target, page)
    except (PlanError, OSError) as err:
        raise click.ClickException(str(err)) from err
    count = plan_doc.progress(imported)
    click.echo(
        f"wrote {target}\n"
        f"{len(imported['steps'])} steps ({count['done']} done, {len(imported['steps']) - count['done']} not) in {len(imported['phases'])} phases, "
        f"{len(imported['models'])} models, {len(imported.get('sections') or [])} sections"
    )
    for warning in warnings:
        click.echo(f"  note: {warning}")
    click.echo(f"{origin} is now stale: the new file is the plan. Tick steps with `tldrack plan done`, not in the Markdown.")
    tell_rack(target, imported, page)


# ── reading a plan ───────────────────────────────────────────────────────────


@plan.command()
@plan_option
def status(plan_arg: str | None) -> None:
    """The plan in the terminal: the count, what is ready, every step under its phase."""
    path = resolve(plan_arg)
    click.echo(f"{plan_doc.status_text(load(path))}\n\n{path}")


@plan.command("next")
@plan_option
def next_steps(plan_arg: str | None) -> None:
    """What can start now, with the model each step wants and the command for its brief."""
    path = resolve(plan_arg)
    click.echo(plan_doc.next_text(load(path), str(path)))


@plan.command()
@click.argument("step_id")
@plan_option
def brief(step_id: str, plan_arg: str | None) -> None:
    """One step and the plan's rules: all a session needs to run it cold."""
    path = resolve(plan_arg)
    try:
        click.echo(plan_doc.brief_text(load(path), step_id, str(path)))
    except PlanError as err:
        raise fail(err) from err


# ── changing a step ──────────────────────────────────────────────────────────


@plan.command()
@click.argument("step_id")
@click.option("--as", "name", help="Who holds the step. Default: this pane's session.")
@plan_option
def claim(step_id: str, name: str | None, plan_arg: str | None) -> None:
    """Hold a ready step: it reads `doing` for this session."""
    path = resolve(plan_arg)
    holder = who(name)
    _plan, took = changed(path, lambda loaded: plan_doc.claim(loaded, step_id, holder, now_utc()))
    click.echo(f"{'claimed' if took else 'already holds'} {step_id} for {holder} in {path}")


@plan.command()
@click.argument("step_id")
@click.option("--revision", help="Full commit id to preview. Defaults to the current checkout's HEAD.")
@click.option("--json", "as_json", is_flag=True, help="One result per check, in order.")
@plan_option
def verify(step_id: str, revision: str | None, as_json: bool, plan_arg: str | None) -> None:
    """Check committed files and named CI runs without changing a step. Exit 1 unless every check passes."""
    path = resolve(plan_arg)
    try:
        report = plan_checks.evaluate(path.parent, plan_doc.step_of(load(path), step_id), revision)
    except PlanError as err:
        raise fail(err) from err
    if as_json:
        click.echo(json.dumps(report))
    else:
        click.echo(f"{step_id} at {report['revision']}")
        if report["recorded"] and report["recorded"] != report["revision"]:
            click.echo(f"Previous evidence is for a different revision: {report['recorded']}")
        click.echo("\n".join(plan_checks.lines(report)))
    if not report["ok"]:
        raise click.exceptions.Exit(1)


@plan.command()
@click.argument("step_id")
@click.argument("note", default="")
@plan_option
def done(step_id: str, note: str, plan_arg: str | None) -> None:
    """Mark a step done after its dependencies settle. NOTE records the proof.

    For an operator gate, NOTE must give the verdict. A lead runs
    `tldrack plan done <id> "<verdict>"` only on the operator's own words
    after the run step closes with proof, never because a PR merged.
    """
    path = resolve(plan_arg)
    revision = refuse_a_led_step(path, step_id)
    before = {step["id"] for step in plan_doc.ready_steps(load(path))}

    def complete(loaded: dict) -> None:
        plan_doc.mark_done(loaded, step_id, note, today(), verify=lambda step: plan_checks.require(path.parent, step, revision))

    after, _ = changed(path, complete)
    opened = [step["id"] for step in plan_doc.ready_steps(after) if step["id"] not in before]
    click.echo(
        f"done {step_id}{f' · {note}' if note else ''} in {path}" + (f"\nnow ready: {', '.join(opened)}" if opened else "")
    )


@plan.command()
@click.argument("step_id", required=False)
@click.argument("text", required=False)
@click.option("--handoff", "ref", help="Add the note the operator approved on the project map, in place of STEP_ID and TEXT.")
@plan_option
@click.pass_context
def note(ctx: click.Context, step_id: str | None, text: str | None, ref: str | None, plan_arg: str | None) -> None:
    """Append a durable note to a step a later session runs: its brief carries it, also a brief a LEAD
    registered before the note (lead/plan_link.py `notes_to_add`). One line; the same note twice is said once."""
    if ref is not None:
        if step_id is not None:
            raise click.UsageError("--handoff has its own step and text: leave STEP_ID and TEXT out")
        # $TLDRACK_PLAN is this session's plan, and the note is for the one it was approved for.
        named = ctx.get_parameter_source("plan_arg") is click.core.ParameterSource.COMMANDLINE and plan_arg
        add_handoff(ref, Path(named) if named else None)
        return
    if step_id is None or text is None:
        raise click.UsageError(f"Missing argument '{'STEP_ID' if step_id is None else 'TEXT'}'.")
    path = resolve(plan_arg)
    _plan, added = changed(path, lambda loaded: plan_doc.add_note(loaded, step_id, text), restamp=True)
    click.echo(f"{'noted on' if added else 'already noted on'} {step_id} in {path}")


def take_note(ref: str) -> handoff.TakeReply:
    try:
        asked = handoff.check_handoff_request({"op": "take_note", "ref": ref})
        return handoff.check_take_reply(
            bridge_call(wire.MAP_ROUTE, asked, missing=handoff.TOO_OLD, timeout=HANDOFF_TIMEOUT),
        )
    except wire.MapInvalid as wrong:
        raise click.ClickException(str(wrong)) from None


def add_handoff(ref: str, named: Path | None) -> None:
    """Write one approved note, once. What holds at the write: owned by `project_map/handoff.py` — see the note there."""
    first = take_note(ref)
    try:
        path = handoff.approved_path(first, named)
    except PlanError as err:
        raise fail(err) from err
    after, added, told = changed_and_told(
        path, lambda loaded: handoff.add_approved(loaded, first, lambda: take_note(ref)), restamp=True
    )
    step_id = first["step"]
    click.echo(f"{'noted on' if added else 'already noted on'} {step_id} in {path}")
    if plan_doc.step_of(after, step_id)["state"] == "doing":
        click.echo(f"{step_id} is being worked on: its session sees the note when it reads its brief again")
    if not told:
        click.echo("The note is in the plan, and the rack does not show it yet: run this again, it is added once")


@plan.command()
@click.argument("step_id")
@click.option("--reason", required=True, help="Why the plan no longer owes it.")
@plan_option
def drop(step_id: str, reason: str, plan_arg: str | None) -> None:
    """The plan no longer owes this step; what followed it stops waiting on it."""
    path = resolve(plan_arg)
    changed(path, lambda loaded: plan_doc.drop(loaded, step_id, reason))
    click.echo(f"dropped {step_id} in {path}")


@plan.command()
@click.argument("step_id")
@plan_option
def reopen(step_id: str, plan_arg: str | None) -> None:
    """Back to todo. Refused while a done step follows it."""
    path = resolve(plan_arg)
    changed(path, lambda loaded: plan_doc.reopen(loaded, step_id))
    click.echo(f"reopened {step_id} in {path}")


def refuse_a_led_step(path: Path, step_id: str) -> str | None:
    """Ask the bridge whether the run still owes proof (lead/plan_link.py). A bridge that is down refuses nothing."""
    session = own_session()
    if session is None:
        return None
    try:
        answer = bridge_call("/plan/led", {"session": session, "path": str(path), "step": step_id}, missing=MISSING)
    except click.ClickException:
        return None
    if answer.get("led"):
        raise click.ClickException(
            f"{step_id} is step {answer.get('run_step')} of LEAD run {answer.get('run')}: the run step must close with proof "
            "first. Workers finish with `tldrack lead ready`."
        )
    if "revision" in answer:
        revision = answer["revision"]
        if not isinstance(revision, str) or not revision:
            raise click.ClickException(f"{step_id} needs one verified merged change for its checks")
        return revision
    return None
