"""`tldrack lesson`: how the session that REFLECT started reads its run and answers.

A client of the running bridge. The pane header (`mission_cli.call`) is the caller's whole identity, so no command takes a run.
What a verb does: `session.py`. A worker's word that a lesson is wrong is `tldrack lead lesson`, and only the operator keeps or
drops one, on the page."""

from __future__ import annotations

import json
from typing import Any, BinaryIO

import click

from tldrack.lessons.wire import LESSON_ANSWER_MAX_BYTES, LESSON_SESSION_ROUTE
from tldrack.mission_cli import BridgeUnreachable, call

MISSING = "this bridge is older than reflections in a session: it takes them once the operator restarts it"


def _say(**said: Any) -> dict[str, Any]:
    return call(LESSON_SESSION_ROUTE, said, missing=MISSING)


@click.group(name="lesson")
def lesson() -> None:
    """The finished LEAD run this session was started to read: its brief, and your answer.

    The operator starts a reflection with REFLECT, on the rack's findings page. No command here starts one, or keeps a lesson."""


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
