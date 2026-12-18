"""`tldrack turn`: what an agent says about the turn it is in, from its pane.

One verb today, `quiet`: the agent's own word that the turn it is ending has nothing for the operator.
Which turns may be quiet, what that changes on the rack and what it never hides: owned by
`quiet_turns.py` — see the note there. This is a client of the running bridge. It sends an empty body:
the pane header (`mission_cli.call` adds `X-VC-Pane` from `$TMUX_PANE`) is the caller's whole
identity, and a session named any other way is refused by the route.

A refusal is the bridge's own sentence on stderr and exit 1 (`mission_cli.BridgeRefused`): the switch
is off, the operator started this turn, or no turn is running. Nothing is retried. A refused
declaration costs nothing: the turn simply ends marked, as every turn does without this command.
"""

from __future__ import annotations

import click

from tldrack.mission_cli import call
from tldrack.quiet_turns import QUIET_ROUTE

MISSING_ROUTE = "this bridge has no quiet turns yet: restart it"


@click.group(name="turn")
def turn() -> None:
    """What this session says about the turn it is in."""


@turn.command(name="quiet")
def quiet() -> None:
    """Say this turn has nothing the operator needs to read, decide or act on.

    Only for a turn the operator did not start. Run it before your last message. Open work is
    flagged either way."""
    answer = call(QUIET_ROUTE, {}, missing=MISSING_ROUTE)
    click.echo(f"quiet: {answer.get('session', 'this session')}'s turn will end unmarked")
