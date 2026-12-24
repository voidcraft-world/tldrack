"""`tldrack playbook`: how the agent of a playbook step reads its job, shows the parts of its work and what it asks, leaves a
caveat and says that it is done, from its pane.

A client of the running bridge, never of the database. It sends the verb and nothing else: the pane header
(`mission_cli.call` adds `X-VC-Pane` from `$TMUX_PANE`) is the caller's whole identity, so no command here takes a step or a
run. What a verb does: `playbooks/step_routes.py`. What the brief says: `playbooks/brief.py`.

NO COMMAND STARTS A PLAYBOOK RUN. That is the operator's RUN, on the rack's page.

A REFUSAL is the bridge's sentence on stderr and exit 1. `done` settles a step once, whoever sends it again, so after an
answer that was lost the one safe thing is the same command, and that is what it says. The others can be run again whatever
came of them: `ask` only shows a question, and the same sub-step or caveat twice is one.

A SUB-STEP IS A LINE, NOT A SESSION. It belongs to its step and starts nothing: the agent does that part itself or gives it to
a subagent.
"""

from __future__ import annotations

import sys
from typing import Any, cast

import click

from tldrack.mission_cli import BridgeRefused, BridgeUnreachable, call
from tldrack.playbooks.brief import brief_text, sub_step_line
from tldrack.playbooks.wire import PLAYBOOK_LINE_MAX, PLAYBOOK_STEP_ROUTE, Brief, SubStep

MISSING_ROUTE = "this bridge is older than playbook steps: it takes them once the operator restarts it"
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

    The operator makes and runs playbooks on the rack's PLAYBOOKS page. No command here starts one."""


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
def done_command(text: str) -> None:
    """Say that this step is done, with TEXT: one line on what came of it. The steps after it read that line.
    With `-`, TEXT is read from stdin."""
    line = one_line(text)
    try:
        answer = step_verb("done", text=line)
    except BridgeRefused as err:
        if err.status != 500:  # refused before anything was written
            raise
        raise click.ClickException(f"not confirmed: {err.message}. {AGAIN}") from err
    except BridgeUnreachable as err:
        raise click.ClickException(f"not confirmed: {err.message}. {AGAIN}") from err
    result = answer.get("result")
    said = f": {result}" if result is not None else ""
    click.echo(f"done already, and this line was not stored{said}" if answer.get("replayed") else f"done{said}")
    for sub_step in answer.get("open") or []:
        click.echo(f"left open: {sub_step['n']}. {sub_step['text']}")
