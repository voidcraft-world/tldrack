"""`tldrack lesson`: how a session reads a finished run and answers, one that REFLECT started or one that asked for the run.

A client of the running bridge. The pane header (`mission_cli.call`) is the caller's whole identity, so no command takes a session.
What a verb does: `session.py`. A worker's word that a lesson is wrong is `tldrack lead lesson`, and only the operator keeps or
drops one, on the page."""

from __future__ import annotations

import json
from typing import Any, BinaryIO

import click

from tldrack.lessons.wire import LESSON_ANSWER_MAX_BYTES, LESSON_SESSION_ROUTE
from tldrack.mission_cli import BridgeUnreachable, call

MISSING = "this bridge is older than reflections in a session: it takes them after a restart"


def _say(**said: Any) -> dict[str, Any]:
    return call(LESSON_SESSION_ROUTE, said, missing=MISSING)


@click.group(name="lesson")
def lesson() -> None:
    """Read one finished LEAD run for what it teaches: its brief, and your answer.

    A session that REFLECT started has its run: `brief`, then `answer`. When the operator asks you to reflect on runs, take
    one at a time: `runs`, `reflect R…`, `brief`, `answer`. Each ends in at most one draft, and only the operator keeps one."""


@lesson.command()
def runs() -> None:
    """The finished runs that wait to be read, newest first."""
    for run in (page := _say(verb="runs"))["runs"]:
        standing = "being read" if run["reflection"] and run["reflection"]["state"] == "running" else ""
        friction = "" if run["friction"] else "nothing to learn from"
        click.echo("  ".join(part for part in (run["run"], run["repository"], run["title"], standing or friction) if part))
    if not page["runs"]:
        click.echo("No finished run waits to be read.")
    if page["next_before_run"]:
        click.echo("There are more: these are the newest.")


@lesson.command()
@click.argument("run")
def reflect(run: str) -> None:
    """Take RUN to read it in this session, when the operator asked you to. Not one that you led or worked in."""
    said = _say(verb="reflect", run=run)
    if not said["run"]["friction"]:
        click.echo(f"{run} had no question, correction or failing check: it is recorded as nothing to learn from.")
        return
    click.echo(f"{run} is yours to read: run `tldrack lesson brief`.")


@lesson.command()
def leave() -> None:
    """Give back a run that you took with `reflect`, unread."""
    _say(verb="leave")
    click.echo("Given back. It can be read again.")


@lesson.command()
def brief() -> None:
    """Print what to read, and what to answer."""
    click.echo(_say(verb="brief")["text"])


@lesson.command()
@click.argument("file", type=click.File("rb"))
def answer(file: BinaryIO) -> None:
    """Send the answer in FILE (`-` for stdin). A refusal names the rule it breaks: fix that and send it again."""
    raw = file.read(LESSON_ANSWER_MAX_BYTES + 1)
    if len(raw) > LESSON_ANSWER_MAX_BYTES:
        raise click.ClickException(f"an answer is at most {LESSON_ANSWER_MAX_BYTES} bytes")
    try:
        said = json.loads(raw)
    except (ValueError, RecursionError):
        raise click.ClickException("that file is not JSON") from None
    try:
        _say(verb="answer", answer=said)
    except BridgeUnreachable as lost:
        raise click.ClickException(f"{lost.message}. It may be taken or not: run the same command again") from None
    click.echo("Taken. The operator decides what becomes of it.")
