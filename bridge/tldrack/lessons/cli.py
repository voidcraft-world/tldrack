"""`tldrack lesson`: how a session reads a finished run and answers, one that REFLECT started or one that asked for the run.

A client of the running bridge. The pane header (`mission_cli.call`) is the caller's whole identity, so no command takes a session.
What a verb does: `session.py`, and for `retire` `service.py`. A worker's word that a lesson is wrong is `tldrack lead lesson`, and only
the operator keeps or drops one, on the page."""

from __future__ import annotations

import json
import sys
from typing import Any, BinaryIO

import click

from tldrack.lessons.wire import LESSON_ANSWER_MAX_BYTES, LESSON_SESSION_ROUTE
from tldrack.memory_cli import RESOLVE_SECONDS
from tldrack.mission_cli import BRIDGE_TIMEOUT_SECONDS, BridgeRefused, BridgeUnreachable, call

MISSING = "this bridge is older than reflections in a session: it takes them after a restart"
NO_RETIRE = "this bridge cannot retire a lesson for a session yet: it can after a restart"
#: GitHub is asked before the bridge answers, which can take a few calls.
RETIRE_SECONDS = RESOLVE_SECONDS


def _say(timeout: float = BRIDGE_TIMEOUT_SECONDS, **said: Any) -> dict[str, Any]:
    return call(LESSON_SESSION_ROUTE, said, missing=MISSING, timeout=timeout)


@click.group(name="lesson")
def lesson() -> None:
    """Read one finished LEAD run for what it teaches: its brief, and your answer.

    A session that REFLECT started has its run: `brief`, then `answer`. When the operator asks you to reflect on runs, take
    one at a time: `runs`, `reflect R…`, `brief`, `answer`. Each ends in at most one draft, and only the operator keeps one.

    A lesson that a merged change made unnecessary ends with `retire`."""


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


@lesson.command()
@click.argument("lesson_id", metavar="ID")
@click.option("--pr", "pull_request", metavar="URL", help="The https link of the merged pull request that made it code.")
@click.option("--commit", metavar="URL", help="Instead of --pr: the https link of the commit, when there was no pull request.")
@click.option("--proof", required=True, metavar="TEXT", help="What you saw that shows it. With `-` it is read from stdin.")
def retire(lesson_id: str, pull_request: str | None, commit: str | None, proof: str) -> None:
    """Retire the lesson ID, a draft too, because a merged change makes its mistake impossible or catches it.

    The rack retires it only if GitHub shows that change on the default branch. Look at the code there first: the rack cannot
    tell whether it does what the lesson asked, and the operator reads your proof beside your name. Running the same command again
    is safe. One that came back needs the change that holds now. To keep or drop a lesson is the operator's."""
    if (pull_request is None) == (commit is None):
        raise click.UsageError("name one: --pr or --commit")
    shown = sys.stdin.read().strip() if proof == "-" else proof
    said = {"id": lesson_id, "link": pull_request or commit, "proof": shown}
    try:
        retired = _say(timeout=RETIRE_SECONDS, verb="retire", lesson=said)
    except BridgeUnreachable as lost:
        raise click.ClickException(f"{lost.message}. It may be retired or not: run the same command again") from None
    except BridgeRefused as refused:
        if "said.verb" in refused.message:  # an older bridge has the route and not the verb
            raise click.ClickException(NO_RETIRE) from None
        raise
    click.echo(f"{lesson_id} was retired with that change before." if retired["replayed"] else f"{lesson_id} is retired.")
