"""`tldrack tell`: a session sends a message to another one of its rack.

Who may, how a target is found, the limits and what the other reads: owned by `session_tell.py` — see the note there. This is a
client of the running bridge. The pane header (`mission_cli.call` adds `X-VC-Pane` from `$TMUX_PANE`) is the sender's whole
identity, so no option names one, and the answer says which session the bridge took it for.

A LOST ANSWER IS NO FAILURE. The bridge may have sent the message and been cut off before it could say so. The command then says
NOT CONFIRMED, and the same command is safe to run again: for `REPEAT_SECONDS` the bridge takes the same words to the same session
for the same message. This is the bridge's to hold, not a clock's here: an id made from the words and the minute would change with
the minute, and one made anew on each run would name each run another message. Each send has such a new id all the same, its press,
and `--press` sends under the one that was printed: that names the message for as long as it is kept.
Where nothing listened, nothing was sent, and the command says that instead.

Exit 0: delivered, queued, or read. 1: refused, dropped or not confirmed, with the bridge's sentence on stderr. With `--json` the
bridge's answer is on stdout in both cases.
"""

from __future__ import annotations

import json
import re
import secrets
import sys
from collections.abc import Mapping
from typing import Any

import click

from tldrack.mission_cli import BridgeRefused, BridgeUnreachable, MissingRoute, call
from tldrack.session_tell import REPEAT_SECONDS, SESSION_TELLS_ROUTE, TELL_BODY_MAX_BYTES

MISSING_ROUTE = "this bridge has no session messages yet: restart it"
#: A send waits for one line to be typed (up to 4 s), for a flush before it, and for tmux to be read.
TIMEOUT_SECONDS = 30.0
_NUMBER = re.compile(r"(?:M-)?([1-9][0-9]{0,11})", re.IGNORECASE)


@click.command(name="tell")
@click.argument("target", required=False)
@click.argument("text", required=False)
@click.option("--list", "list_them", is_flag=True, help="The sessions this one can message.")
@click.option("--receipt", metavar="ID", help="What became of one of this session's messages (M-41, or 41).")
@click.option("--press", metavar="ID", help="Send again under the id that a NOT CONFIRMED named. It is never sent twice.")
@click.option("--json", "as_json", is_flag=True, help="Print the bridge's answer.")
def tell(target: str | None, text: str | None, list_them: bool, receipt: str | None, press: str | None, as_json: bool) -> None:
    """Send TEXT to the session TARGET: its tmux name, auto_name or title. TEXT `-` reads stdin.

    The rack types it once that session is free, marked as this session's. It is information for that agent, never the operator's
    approval. An answer, if there is one, comes the same way, as a prompt here: do not wait or poll for it.

    \b
    tldrack tell atlas 'The dev server moved to port 5180.'
    tldrack tell --list
    tldrack tell --receipt M-41

    A LEAD speaks to its worker with `tldrack lead tell`, and a worker to its LEAD with `tldrack lead ask`."""
    sends = target is not None or text is not None or press is not None
    if sum((sends, list_them, receipt is not None)) != 1 or (sends and (target is None or text is None)):
        raise click.UsageError("give TARGET and TEXT, or --list, or --receipt ID")
    if list_them:
        answer = _ask({"op": "list"}, as_json)
        if not as_json:
            _print_sessions(answer)
        return
    if receipt is not None:
        number = _NUMBER.fullmatch(receipt)
        if number is None:
            raise click.BadParameter("is M-41, or 41", param_hint="--receipt")
        answer = _ask({"op": "receipt", "id": f"M-{number.group(1)}"}, as_json)
        if not as_json:
            click.echo(_became(answer["tell"]))
        return
    press = press or f"tell-{secrets.token_hex(8)}"
    answer = _ask({"op": "send", "to": target, "text": _text(text or ""), "press": press}, as_json, press=press)
    told = answer["tell"]
    if not as_json:
        again = " (sent before, and not again)" if answer.get("replayed") else ""
        click.echo(f"{_became(told)}{again}")
        click.echo(f"sent as {answer['sender']['session']}")
        if told["state"] == "queued":
            click.echo(f"The rack types it by itself. What became of it: tldrack tell --receipt {told['id']}")
    if told["state"] == "dropped":
        sys.exit(1)


def _text(said: str) -> str:
    if said != "-":
        return said
    try:
        return sys.stdin.buffer.read(TELL_BODY_MAX_BYTES + 1).decode("utf-8")
    except UnicodeDecodeError:
        raise click.ClickException("nothing was sent: what stdin holds is not UTF-8 text") from None


def _ask(body: Mapping[str, Any], as_json: bool, *, press: str | None = None) -> dict:
    """The bridge's answer. `press`: this sends something, so a lost answer leaves open whether it was sent."""
    try:
        answer = call(SESSION_TELLS_ROUTE, body, missing=MISSING_ROUTE, timeout=TIMEOUT_SECONDS)
    except BridgeRefused as refused:
        if as_json:
            click.echo(json.dumps(refused.body, ensure_ascii=False))
        broke = refused.code == "failed" or (refused.status >= 500 and "ok" not in refused.body)
        if press is not None and broke:
            raise _not_confirmed(refused.message, press) from refused
        raise
    except BridgeUnreachable as silent:
        if press is None:
            raise
        if _nothing_listened(silent):
            raise click.ClickException(f"nothing was sent: {silent.message}") from silent
        raise _not_confirmed(silent.message, press) from silent
    except MissingRoute:
        raise
    except click.ClickException as garbled:  # an answer that is no JSON
        if press is None:
            raise
        raise _not_confirmed(garbled.message, press) from garbled
    if as_json:
        click.echo(json.dumps(answer, ensure_ascii=False))
    return answer


def _nothing_listened(silent: BridgeUnreachable) -> bool:
    cause = silent.__cause__
    return isinstance(cause, ConnectionRefusedError) or isinstance(getattr(cause, "reason", None), ConnectionRefusedError)


def _not_confirmed(why: str, press: str) -> click.ClickException:
    return click.ClickException(
        f"NOT CONFIRMED: {why}. The message may have been sent or not. Run the same command again within "
        f"{REPEAT_SECONDS // 60} minutes: it is not sent twice. Later, add `--press {press}` to it."
    )


def _became(told: Mapping[str, Any]) -> str:
    """One line: the message, its target and its outcome."""
    why = f": {told['reason']}" if told.get("reason") else ""
    words = {
        "delivered": f"delivered to {told['to']}",
        "queued": f"queued for {told['to']}, and waits{why}",
        "dropped": f"not delivered to {told['to']}{why}",
        "refused": f"refused{why}",
    }
    return f"{told['id']} {words.get(told['state'], told['state'])}"


def _print_sessions(answer: Mapping[str, Any]) -> None:
    sessions = answer.get("sessions") or []
    if not sessions:
        click.echo("no other session takes messages now")
    for one in sessions:
        label = f" ({one['auto_name']})" if one.get("auto_name") else ""
        click.echo(f"{one['session']}{label}  ·  {one['agent']}  ·  {one.get('repo') or 'no repository'}  ·  {one['state']}")
