"""`tldrack turn`: what an agent says about the turn it is in, from its pane.

This is a client of the running bridge. The pane header (`mission_cli.call` adds `X-VC-Pane` from `$TMUX_PANE`) is the caller's
whole identity: no verb takes a session, a project or a turn.

- `quiet`: the agent's own word that the turn it is ending has nothing for the operator. Which turns may be quiet, what that changes
  on the rack and what it never hides: owned by `quiet_turns.py` — see the note there. It sends an empty body.
- `result`: what came of the turn, as a card on the project map. What the bridge proves of the caller: owned by
  `project_map/card_routes.py` — see the note there. The card is JSON on stdin, and is checked here first, so that a mistake in it
  costs no request. Its words stay out of the pane's activity: owned by `activity.py` — see the note there.

A refusal is the bridge's own sentence on stderr and exit 1 (`mission_cli.BridgeRefused`). Neither verb is needed for a turn to end:
one that is refused `quiet` ends marked, and one that is refused `result` has no card.

Only `result` sends anything twice, once, when no answer came: the bridge may have kept the card, and the `press` of a request
makes the second one the same card.
"""

from __future__ import annotations

import secrets
import sys
from typing import Any

import click

from tldrack.mission_cli import BridgeRefused, BridgeUnreachable, call
from tldrack.project_map.cards import MAP_CARD_ROUTE, check_write
from tldrack.project_map.wire import MAP_BODY_MAX_BYTES, MapInvalid, read_body
from tldrack.quiet_turns import QUIET_ROUTE

MISSING_ROUTE = "this bridge has no quiet turns yet: restart it"
MISSING_RESULT = "this bridge keeps no cards yet: restart it"
#: Said with every card that was not kept: an agent must not hold its turn open for one.
GO_ON = "Your turn needs no card to end."
#: What a card may leave out. `next` is not here: that nothing is left to decide has to be said.
OPTIONAL: dict[str, Any] = {"scope": None, "pr": None, "evidence": []}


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


@turn.command(name="result")
def result() -> None:
    """Leave a card on the project map: what came of this turn, read as JSON from stdin.

    Run it by itself, as one shell command, from the session and not from a subagent. Run again in the same turn, it
    changes that turn's card.

    \b
    tldrack turn result <<'JSON'
    {"title": "What it is about, in one line",
     "outcome": "What came of it",
     "how": "What you did to find that out",
     "weakest": "What it does not show",
     "next": {"decision": "What is to be decided next",
              "changes": "The decision a further check would change, or null",
              "unless": "The outcome that would make that check unnecessary, or null"}}
    JSON

    "next": null says that nothing is left to decide. It may also have "scope" ({"paths": [...], "revision": a commit or
    null, "conditions": ... or null}), "pr" (an https link) and "evidence" (ids that the map gave you)."""
    card = _card(sys.stdin.buffer.read(MAP_BODY_MAX_BYTES + 1))
    try:
        try:
            kept = call(MAP_CARD_ROUTE, card, missing=MISSING_RESULT)
        except BridgeUnreachable:
            kept = call(MAP_CARD_ROUTE, card, missing=MISSING_RESULT)
    except BridgeRefused as refused:
        raise click.ClickException(f"no card was kept: {refused.message}. {GO_ON}") from refused
    except BridgeUnreachable as silent:
        raise click.ClickException(
            f"{silent.message}. The card may be kept or not. Run this again: it is never kept twice in one turn. {GO_ON}"
        ) from silent
    project = kept.get("project")
    label = project.get("label") if isinstance(project, dict) else None
    click.echo(f"result: {kept.get('card')} is on the map of {label}, provisional until this work is over")


def _card(raw: bytes) -> dict[str, Any]:
    """The request that `raw` makes, checked as the bridge will."""
    try:
        said = read_body(raw)
        if isinstance(said, dict):
            if "press" in said:
                raise MapInvalid("request.press", "is made here")
            said = {**OPTIONAL, **said, "press": f"card-{secrets.token_hex(12)}"}
        return dict(check_write(said))
    except MapInvalid as wrong:
        raise click.ClickException(f"no card was sent: {wrong}. See `tldrack turn result --help`. {GO_ON}") from None
