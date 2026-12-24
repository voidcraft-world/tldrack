"""`tldrack playbook`: how the agent of a playbook step reads its job, shows what it asks and says that it is done, from its
pane.

A client of the running bridge, never of the database. It sends the verb and nothing else: the pane header
(`mission_cli.call` adds `X-VC-Pane` from `$TMUX_PANE`) is the caller's whole identity, so no command here takes a step or a
run. What a verb does: `playbooks/step_routes.py`. What the brief says: `playbooks/brief.py`.

NO COMMAND STARTS A PLAYBOOK RUN. That is the operator's RUN, on the rack's page.

A REFUSAL is the bridge's sentence on stderr and exit 1. `done` settles a step once, whoever sends it again, so after an
answer that was lost the one safe thing is the same command, and that is what it says. `ask` only shows a question, so it can
be run again whatever came of it.
"""

from __future__ import annotations

import sys
from typing import Any, cast

import click

from tldrack.mission_cli import BridgeRefused, BridgeUnreachable, call
from tldrack.playbooks.brief import brief_text
from tldrack.playbooks.wire import PLAYBOOK_LINE_MAX, PLAYBOOK_STEP_ROUTE, Brief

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
    """The playbook step this session works on: read it, show what you ask, and say when it is done.

    The operator makes and runs playbooks on the rack's PLAYBOOKS page. No command here starts one."""


@playbook.command(name="brief")
def brief_command() -> None:
    """Print this step's whole job and its rules. It can be read again at any time."""
    click.echo(brief_text(cast(Brief, step_verb("brief"))))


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
