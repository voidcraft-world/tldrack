"""`tldrack playbook`: how the agent of a playbook step reads its job, shows the parts of its work and what it asks, leaves a
caveat and says that it is done, from its pane. And how any session of the rack proposes a playbook, as a draft.

A client of the running bridge, never of the database. It sends the verb and nothing else: the pane header
(`mission_cli.call` adds `X-VC-Pane` from `$TMUX_PANE`) is the caller's whole identity, so no command here takes a step or a
run. What a verb does: `playbooks/step_routes.py`. What the brief says: `playbooks/brief.py`.

NO COMMAND STARTS A PLAYBOOK RUN. That is the operator's RUN, on the rack's page.

A REFUSAL is the bridge's sentence on stderr and exit 1. `done` settles a step once, whoever sends it again, so after an
answer that was lost the one safe thing is the same command, and that is what it says. The others can be run again whatever
came of them: `ask` only shows a question, and the same sub-step or caveat twice is one.

A DRAFT IS ALL THAT A SESSION CAN WRITE OF A PLAYBOOK. `guide`, `check`, `show` and `propose` are for any session of the rack.
The first three send nothing, and no command starts, accepts, edits or discards anything: that is the operator's, on the page.
`check` asks the bridge only which directories are saved, so it lists what is wrong with the format also without one. A
problem names its place in the file and never quotes it. The same draft again is the one that waits, so after an answer that
was lost the same command is safe here too, also with `--replaces`.

A SUB-STEP IS A LINE, NOT A SESSION. It belongs to its step and starts nothing: the agent does that part itself or gives it to
a subagent.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any, BinaryIO, cast

import click

from tldrack.mission_cli import BridgeRefused, BridgeUnreachable, call
from tldrack.playbooks.brief import brief_text, sub_step_line
from tldrack.playbooks.guide import GUIDE
from tldrack.playbooks.step_routes import OFF
from tldrack.playbooks.store import unsaved_steps, usable_directories
from tldrack.playbooks.wire import (
    PLAYBOOK_DRAFT_RE,
    PLAYBOOK_DRAFT_ROUTE,
    PLAYBOOK_ID_RE,
    PLAYBOOK_LINE_MAX,
    PLAYBOOK_POST_MAX_BYTES,
    PLAYBOOK_STEP_ROUTE,
    PLAYBOOKS_ROUTE,
    Brief,
    LoopNow,
    Playbook,
    PlaybookRow,
    Propose,
    Run,
    SubStep,
    body_problems,
    check_propose,
    propose_problems,
    unready,
)

MISSING_ROUTE = "this bridge is older than playbook steps: it takes them after a restart"
MISSING_DRAFTS = "this bridge is older than playbook drafts: it takes them after a restart"
DRAFT_AGAIN = "It may be recorded or not. Run the same command again: the same draft is kept once."
AGAIN = "It may be recorded or not. Run the same command again: a step is settled once."


def step_verb(verb: str, **said: Any) -> dict[str, Any]:
    return call(PLAYBOOK_STEP_ROUTE, {"verb": verb, **said}, missing=MISSING_ROUTE)


def one_line(text: str) -> str:
    """TEXT as the one line it has to be. `-` reads it from stdin, where no shell looks into it (`playbooks/brief.py`)."""
    line = (sys.stdin.read() if text == "-" else text).strip()
    if not line or len(line.splitlines()) > 1 or len(line) > PLAYBOOK_LINE_MAX:
        raise click.BadParameter(f"is one line of 1 to {PLAYBOOK_LINE_MAX} characters", param_hint="TEXT")
    return line


@click.group(name="playbook")
def playbook() -> None:
    """The playbook step this session works on: read it, show its parts and what you ask, and say when it is done.
    From any session: propose a playbook as a draft (`guide` first).

    The operator makes and runs playbooks on the rack's PLAYBOOKS page. No command here starts one, or accepts a draft."""


@playbook.command(name="brief")
def brief_command() -> None:
    """Print this step's whole job and its rules. It can be read again at any time."""
    click.echo(brief_text(cast(Brief, step_verb("brief"))))


@playbook.command(name="sub", context_settings={"ignore_unknown_options": True})
@click.argument("text", metavar="TEXT|NUMBER")
@click.option("--doing", "state", flag_value="doing", help="Sub-step NUMBER is being worked on.")
@click.option("--done", "state", flag_value="done", help="Sub-step NUMBER is finished.")
def sub_command(text: str, state: str | None) -> None:
    """Add TEXT, one part of this step in one line, and print its number. Then move it by that NUMBER with --doing or --done.
    With `-`, TEXT is read from stdin.

    The same TEXT again is the sub-step that is there. It starts no session: do that part yourself or give it to a subagent."""
    if state is not None:
        if not text.isdecimal():
            raise click.BadParameter("is the number of a sub-step when --doing or --done is given", param_hint="NUMBER")
        answer = step_verb("sub", n=int(text), state=state)
    else:
        line = one_line(text)
        if line.isdecimal():  # a move that lost its flag, not a part of anybody's work
            raise click.BadParameter("is a number: add --doing or --done to move that sub-step", param_hint="TEXT")
        answer = step_verb("sub", text=line)
    click.echo(sub_step_line(cast(SubStep, answer["sub_step"])))


@playbook.command(name="caveat", context_settings={"ignore_unknown_options": True})
@click.argument("text")
@click.option("--again", is_flag=True, help="The next run will meet it too.")
def caveat_command(text: str, again: bool) -> None:
    """Record TEXT: one line on what this run ran into, when it changed what you did. With `-`, TEXT is read from stdin.

    The same TEXT again is one caveat, and --again stays once it was said."""
    caveat = step_verb("caveat", text=one_line(text), again=again)["caveat"]
    click.echo(f"caveat recorded{', for the next run too' if caveat['again'] else ''}: {caveat['text']}")


@playbook.command(name="ask", context_settings={"ignore_unknown_options": True})
@click.argument("text")
def ask_command(text: str) -> None:
    """Show TEXT on this step: the question you ask in this session, in one line. Then end your turn and wait.
    With `-`, TEXT is read from stdin.

    The answer comes in this session, never from this command. The line goes once the session works again."""
    step_verb("ask", text=one_line(text))
    click.echo("shown on the step. End your turn now: the answer comes in this session")


@playbook.command(name="done", context_settings={"ignore_unknown_options": True})  # a line may begin with a dash
@click.argument("text")
@click.option("--artifact", type=click.Path(path_type=Path), help="Deliver the planned file from this session’s workspace.")
@click.option("--again", is_flag=True, help="From the step that ends a loop: it is not good yet, so run the loop once more.")
def done_command(text: str, artifact: Path | None, again: bool) -> None:
    """Say that this step is done, with TEXT: one line on what came of it. The steps after it read that line.
    With `-`, TEXT is read from stdin.

    A step that ends a loop ends it with this. With --again its steps run once more, and TEXT says why. In the last round no
    other one follows, and the steps after it read that the loop was not green."""
    line = one_line(text)
    more = {**({"artifact": str(artifact.absolute())} if artifact else {}), **({"again": True} if again else {})}
    try:
        answer = step_verb("done", text=line, **more)
    except BridgeRefused as err:
        if err.status != 500:  # refused before anything was written
            raise
        raise click.ClickException(f"not confirmed: {err.message}. {AGAIN}") from err
    except BridgeUnreachable as err:
        raise click.ClickException(f"not confirmed: {err.message}. {AGAIN}") from err
    result = answer.get("result")
    said = f": {result}" if result is not None else ""
    click.echo(f"done already, and this line was not stored{said}" if answer.get("replayed") else f"done{said}")
    if "loop" in answer:
        click.echo(_loop_line(cast(LoopNow, answer["loop"])))
    for sub_step in answer.get("open") or []:
        click.echo(f"left open: {sub_step['n']}. {sub_step['text']}")


def _loop_line(loop: LoopNow) -> str:
    """How the loop that this step ends stands now."""
    if loop["ended"] is None:
        return f"the loop is in round {loop['round']} of {loop['rounds']}, with new sessions: this one is finished"
    if loop["ended"] == "spent":
        return f"the loop ended after all its {loop['rounds']} rounds, not green"
    return f"the loop ended in round {loop['round']} of {loop['rounds']}, {loop['ended']}"


# ── A draft, from any session ─────────────────────────────────────────────────────────────────────────────────────


def _reads(query: str = "") -> dict[str, Any]:
    try:
        return call(f"{PLAYBOOKS_ROUTE}?{query}" if query else PLAYBOOKS_ROUTE, missing=MISSING_DRAFTS)
    except BridgeRefused as err:
        if err.code != "off":
            raise
        raise click.ClickException(OFF) from err  # the page's sentence says how to switch it on, which is no agent's to do


def _saved_directories() -> list[str]:
    return [row["path"] for row in _reads()["directories"]]


def _written(file: BinaryIO) -> Any:
    """The JSON of FILE. What is wrong with it is said without a word of it."""
    raw = file.read(PLAYBOOK_POST_MAX_BYTES + 1)
    if len(raw) > PLAYBOOK_POST_MAX_BYTES:
        raise click.ClickException(f"the file is over {PLAYBOOK_POST_MAX_BYTES} bytes")
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except UnicodeDecodeError as err:
        raise click.ClickException(f"the file is not UTF-8 at byte {err.start}") from None
    except json.JSONDecodeError as err:
        raise click.ClickException(f"the file is not JSON: {err}") from None
    except (RecursionError, ValueError):
        raise click.ClickException("the file is not JSON that can be read") from None


def _draft_of(written: Any) -> Propose:
    """The request that a file stands for: what `show` printed, or a playbook alone, which is a new one. Lists every problem of
    its format and exits 1 when there is one."""
    from_show = isinstance(written, dict) and "body" in written
    problems = propose_problems(written, "file") if from_show else body_problems(written, "file")
    if problems:
        _refuse_problems([str(problem) for problem in problems])
    return check_propose(written if from_show else {"if_rev": 0, "body": written})


def _refuse_problems(problems: Collection[str]) -> None:
    for problem in problems:
        click.echo(problem, err=True)
    raise click.ClickException(f"{len(problems)} problem{'s' if len(problems) > 1 else ''}, and nothing was sent")


def _check_directories(draft: Propose, written: Any) -> None:
    """Refuse a step whose directory is not a saved launch directory, by its place in the file."""
    try:
        saved = _saved_directories()
    except click.ClickException as err:
        raise click.ClickException(f"the format holds, but the directories were not checked: {err.message}") from err
    body = draft["body"]
    unsaved = unsaved_steps(body, usable_directories(body, saved))
    if not unsaved:
        return
    steps = "file.body.steps" if "body" in written else "file.steps"
    places = [place for place, step in enumerate(body["steps"]) if step["id"] in unsaved]
    click.echo(f"The saved launch directories: {', '.join(saved) or 'none'}", err=True)
    _refuse_problems([f"{steps}.{place}.directory is not a saved launch directory" for place in places])


def _checked(file: BinaryIO) -> Propose:
    written = _written(file)
    draft = _draft_of(written)
    _check_directories(draft, written)
    return draft


@playbook.command(name="guide")
def guide_command() -> None:
    """The format of a playbook, for whoever proposes one."""
    click.echo(GUIDE, nl=False)


@playbook.command(name="check")
@click.argument("file", type=click.File("rb"))
def check_command(file: BinaryIO) -> None:
    """Every problem with the playbook in FILE, each with its place. It sends nothing. With `-`, FILE is stdin."""
    body = _checked(file)["body"]
    for step in unready(body):
        click.echo(f"note: step {step} has no instruction and no skill, so the playbook cannot run until it has one")
    if not body["steps"]:
        click.echo("note: there is no step, so the playbook cannot run until it has one")
    click.echo("no problems. `tldrack playbook propose` sends it as a draft")


def _run_view(run: Run) -> dict[str, Any]:
    """A run as someone who is asked about it needs it: each step with how it stands, and no session's identity."""
    added = {one["step"] for one in run.get("added", [])}
    work = (
        "directory",
        "instruction",
        "artifact",
    )  # of a step that no version of the playbook has, for a draft that builds on it
    steps = [
        {
            **{name: step[name] for name in ("id", "title", "kind", "after")},
            **({name: step[name] for name in work if name in step} if step["id"] in added else {}),
            **{
                name: stands[name]
                for name in ("state", "needs", "line", "result", "note", "sub_steps", "caveats")
                if stands[name]
            },
        }
        for step, stands in zip(run["body"]["steps"], cast("list[dict[str, Any]]", run["steps"]), strict=True)
    ]
    rounds = [
        {name: loop[name] for name in ("step", "round", "rounds", "ended")} for loop in cast("list[dict]", run.get("loops", []))
    ]
    return {
        "run": run["id"],
        "of_rev": run["playbook_rev"],
        "note": run["note"],
        "added": sorted(added),
        "steps": steps,
        **({"loops": rounds} if rounds else {}),
    }


@playbook.command(name="show")
@click.argument("playbook_id", metavar="[ID]", required=False)
@click.option("--run", "open_run", is_flag=True, help="Print the newest open run of ID and how each step stands.")
def show_command(playbook_id: str | None, open_run: bool) -> None:
    """Print playbook ID as the JSON that `propose` takes, to edit its "body". Without ID, list every playbook."""
    if playbook_id is None:
        if open_run:
            raise click.UsageError("--run is of one playbook: name its ID")
        rows = cast("list[PlaybookRow]", _reads()["playbooks"])
        for row in rows:
            click.echo(f"{row['id']}  {row['title']}")
        if not rows:
            click.echo("no playbooks yet", err=True)
        return
    if not PLAYBOOK_ID_RE.fullmatch(playbook_id):
        raise click.BadParameter("is P- and 8 hex digits: `tldrack playbook show` lists them", param_hint="ID")
    found = cast("Playbook | None", _reads(f"id={playbook_id}")["playbook"])
    if found is None:
        raise click.ClickException("no such playbook: `tldrack playbook show` lists them")
    if open_run:
        run = cast("Run | None", _reads(f"run={found['open_run']}")["run"]) if found["open_run"] is not None else None
        if run is None:
            click.echo("no run of it is open", err=True)
        else:
            click.echo(json.dumps(_run_view(run), ensure_ascii=False, indent=2))
        return
    if found["archived"]:
        click.echo("archived: a change to it is refused until the operator brings it back", err=True)
    click.echo(json.dumps({"id": found["id"], "if_rev": found["rev"], "body": found["body"]}, ensure_ascii=False, indent=2))


@playbook.command(name="propose")
@click.argument("file", type=click.File("rb"))
@click.option("--replaces", metavar="DRAFT-ID", help="A draft of this session that still waits: the new one takes its place.")
def propose_command(file: BinaryIO, replaces: str | None) -> None:
    """Check the playbook in FILE, then send it as a draft. It waits for the operator and cannot run before they accept it.
    With `-`, FILE is stdin.

    FILE is one playbook, or what `show ID` printed with its "body" edited: a change to that playbook."""
    if replaces is not None and not PLAYBOOK_DRAFT_RE.fullmatch(replaces):
        raise click.BadParameter("is DRAFT- and 8 hex digits, as `propose` printed it", param_hint="--replaces")
    draft = _checked(file)
    if replaces is not None:
        draft["replaces"] = replaces
    sent = send_proposal(lambda: call(PLAYBOOK_DRAFT_ROUTE, draft, missing=MISSING_DRAFTS), draft)
    click.echo(f"to make it over: `tldrack playbook propose FILE --replaces {sent}`")


def send_proposal(send: Callable[[], dict[str, Any]], draft: Propose | None = None) -> str:
    """A file or a map handoff. Only a file is remade on the command line."""
    try:
        sent = send().get("draft")
        if not isinstance(sent, str) or not PLAYBOOK_DRAFT_RE.fullmatch(sent):
            raise click.ClickException(f"not confirmed. {DRAFT_AGAIN}")
    except BridgeRefused as err:
        if draft is not None and err.code == "unknown_draft":
            replaces = draft.get("replaces")
            said = f"{replaces} does not wait any more, or is not this session's. Nothing was sent: propose without --replaces"
            raise click.ClickException(said) from err
        if draft is not None and err.code == "stale_rev":
            again = f"tldrack playbook show {draft['id']}"
            raise click.ClickException(f"{err.message}. Nothing was sent: run `{again}` again and redo the change on it") from err
        if err.status != 500:
            raise
        raise click.ClickException(f"not confirmed: {err.message}. {DRAFT_AGAIN}") from err
    except BridgeUnreachable as err:
        raise click.ClickException(f"not confirmed: {err.message}. {DRAFT_AGAIN}") from err
    if draft is None:
        click.echo(f"Submitted {sent} for review in PLAYBOOKS. Nothing ran.")
    else:
        click.echo(f"{sent} waits for the operator on the PLAYBOOKS page. Nothing in it runs before they accept it")
    return sent
