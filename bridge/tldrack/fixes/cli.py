"""`tldrack fix`: how the agent of a fix job reads its problem or its lesson, names its pull request, or says that it cannot.

A client of the running bridge, never of the database. The pane header (`mission_cli.call`) is the caller's whole identity, so
no command takes a job. What a verb does: `service.py` and `store.py`. What the brief says: `brief.py`.

NO COMMAND STARTS OR STOPS A JOB, closes a problem or retires a lesson. That is the operator's, on the rack's page.

`ready` AND `cannot` ARE STORED ONCE, whoever sends them again. So after an answer that was lost the one safe thing is the same
command, and that is what it says.
"""

from __future__ import annotations

import sys
from typing import Any

import click

from tldrack.fixes.brief import brief_text
from tldrack.fixes.wire import FIX_REASON_MAX_BYTES, FIX_SESSION_ROUTE
from tldrack.mission_cli import BRIDGE_TIMEOUT_SECONDS, BridgeRefused, BridgeUnreachable, call

MISSING = "this bridge is older than fix jobs: it takes them after a restart"
OFF = "shared memory is off, so a fix job has no brief and takes no answer: only the operator switches it on"
AGAIN = "It may be stored or not. Run the same command again: it is stored once."


#: The bridge asks GitHub for the commit that a `ready` stands for, and gives up in less (`finish.py` HEAD_SECONDS).
READY_SECONDS = 30.0


def _say(**said: Any) -> dict[str, Any]:
    timeout = READY_SECONDS if said["verb"] == "ready" else BRIDGE_TIMEOUT_SECONDS
    try:
        return call(FIX_SESSION_ROUTE, said, missing=MISSING, timeout=timeout)
    except BridgeRefused as err:
        if err.code != "off":
            raise
        raise click.ClickException(OFF) from err  # the bridge's sentence says how to switch it on, which is no agent's to do


def _settle(**said: Any) -> dict[str, Any]:
    """`_say`, for a verb that is stored: an answer that says neither yes nor no is told as that."""
    try:
        return _say(**said)
    except BridgeRefused as err:
        if err.status != 500:  # refused before anything was written
            raise
        raise click.ClickException(f"not confirmed: {err.message}. {AGAIN}") from err
    except BridgeUnreachable as err:
        raise click.ClickException(f"not confirmed: {err.message}. {AGAIN}") from err


@click.group(name="fix")
def fix() -> None:
    """What this session was started for, a problem or a lesson: read it, then name your pull request or say why there is none.

    The operator starts and stops fix jobs on the rack's findings page. No command here starts one, closes a problem or retires a lesson."""


@fix.command()
def brief() -> None:
    """Print every report of the problem, or the lesson and its evidence, with what to do and the rules. It can be read again."""
    click.echo(brief_text(_say(verb="brief")))


@fix.command()
@click.option("--pr", "link", required=True, metavar="URL", help="The https link of the pull request on GitHub.")
def ready(link: str) -> None:
    """Say that the pull request at URL fixes the problem or makes the lesson code, and that its checks are what they should be.

    The rest is the rack's or the operator's."""
    answer = _settle(verb="ready", pr=link)
    click.echo(f"{'ready already' if answer['replayed'] else 'ready'}: {answer['pr']}")
    click.echo("The rest is the rack's or the operator's. Do nothing more for this job.")


@fix.command(context_settings={"ignore_unknown_options": True})  # a reason may begin with a dash
@click.argument("why")
def cannot(why: str) -> None:
    """End the job with no pull request, and say WHY. With `-`, WHY is read from stdin, where no shell looks into it."""
    reason = (sys.stdin.read() if why == "-" else why).strip()
    if not reason or len(reason.encode("utf-8", "surrogatepass")) > FIX_REASON_MAX_BYTES:
        raise click.BadParameter(f"is text of 1 to {FIX_REASON_MAX_BYTES} bytes", param_hint="WHY")
    answer = _settle(verb="cannot", reason=reason)
    click.echo("said already" if answer["replayed"] else "said: the operator reads why. Do nothing more for this job.")
