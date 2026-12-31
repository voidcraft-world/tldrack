"""`tldrack settings`: an agent reads the rack's settings from its pane, and asks the operator to change some.

NOTHING HERE CHANGES A SETTING. `request` files what is asked, with the reason, and prints its id. The operator decides on the
rack's page, and no verb, flag or header of this command stands in for that press: owned by `settings_requests.py` — see the
note there. So every answer about a request that is open says that nothing has changed. This is a client of the running bridge:
the pane (`mission_cli.call` adds `X-VC-Pane`) is the caller's whole identity.

The list, its words and what a value may be: `settings_catalogue.py`. A first word that is no verb is one to search by, so
`tldrack settings push` finds the phone pushes.

`wait` returns when the request is over: decided, dismissed, withdrawn, replaced or expired. It asks every few seconds and holds
nothing on the bridge, so an agent runs it in the background, and a bridge that restarts meanwhile is asked again. Exit 0 says
that it is over, and the lines say how: an agent reads them and assumes nothing from the exit.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import click

from tldrack.mission_cli import BridgeUnreachable, call
from tldrack.settings_catalogue import SETTING_TABS, shown, unknown_key_among
from tldrack.settings_requests import (
    NOTHING_CHANGED,
    SETTINGS_REQUEST_ROUTE,
    SETTINGS_REQUESTS_ROUTE,
    SETTINGS_ROUTE,
    SETTINGS_WITHDRAW_ROUTE,
)

MISSING_ROUTE = "this bridge has no settings list yet: restart it"
#: A plugin is asked for its own settings, and one may look at a process first.
CALL_SECONDS = 20
POLL_SECONDS = 3.0
DIFFERS = "*"
#: What a mark says in a list.
MARK_WORDS = {"spends": "spends your plan or money", "sends": "sends text off this machine", "acts": "acts with no click"}
OUTCOME_WORDS = {
    "applied": "applied",
    "stale": "not applied: the value had moved",
    "failed": "not applied",
    "declined": "not accepted",
    "page": "accepted: the operator's browser is applying it",
    "unknown": "accepted, and nobody can say whether it was applied: read the setting",
}


class _WordsToo(click.Group):
    """A first word that names no verb is one to search by."""

    def resolve_command(self, ctx: click.Context, args: list[str]) -> tuple[str | None, click.Command | None, list[str]]:
        if args and not args[0].startswith("-") and self.get_command(ctx, args[0]) is None:
            args = ["find", *args]
        return super().resolve_command(ctx, args)


@click.group(name="settings", cls=_WordsToo, invoke_without_command=True)
@click.option("--json", "as_json", is_flag=True, help="The list as the bridge sends it.")
@click.pass_context
def settings(ctx: click.Context, as_json: bool) -> None:
    """Read the rack's settings, and ask the operator to change some.

    Alone it lists them all by tab. A word lists those that hold it. Nothing here changes a setting: a request waits until the
    operator applies it on the rack's page."""
    if ctx.invoked_subcommand is None:
        _list(None, as_json)


@settings.command(name="find")
@click.argument("word")
@click.option("--json", "as_json", is_flag=True, help="The list as the bridge sends it.")
def find(word: str, as_json: bool) -> None:
    """The settings with WORD in their key, title or description."""
    _list(word, as_json)


@settings.command(name="get")
@click.argument("key")
@click.option("--json", "as_json", is_flag=True, help="The setting as the bridge sends it.")
def get(key: str, as_json: bool) -> None:
    """One setting: its value, what it takes, what it does and costs."""
    rows = _catalogue()["settings"]
    row = next((row for row in rows if row["key"] == key), None)
    if row is None:
        raise click.ClickException(unknown_key_among(key, {row["key"]: row["title"] for row in rows}))
    click.echo(json.dumps(row, ensure_ascii=False, indent=2) if as_json else "\n".join(_whole(row)))


@settings.command(name="request")
@click.argument("changes", nargs=-1, required=True, metavar="KEY=VALUE...")
@click.option("--why", required=True, help="What the change is for. The operator reads it beside the change.")
@click.option("--json", "as_json", is_flag=True, help="The answer as the bridge sends it.")
def request(changes: tuple[str, ...], why: str, as_json: bool) -> None:
    """Ask the operator for changes. Nothing changes until they apply them.

    A switch takes on or off. A session has one open request: a new one takes its place."""
    lines = []
    for change in changes:
        key, equals, value = change.partition("=")
        if not equals or not key.strip():
            raise click.UsageError(f"{change!r} is not KEY=VALUE")
        lines.append({"key": key.strip(), "value": value.strip()})
    answer = _call(SETTINGS_REQUEST_ROUTE, {"lines": lines, "reason": why})
    if as_json:
        click.echo(json.dumps(answer, ensure_ascii=False, indent=2))
        return
    held = answer["request"]
    click.echo(held["id"])
    if answer["replaced"]:
        click.echo(f"It takes the place of {answer['replaced']}, which was still open.")
    click.echo("\n".join(_lines(held)))
    click.echo(f"{answer['note']} To hear the answer, run in the background: tldrack settings wait {held['id']}")


@settings.command(name="status")
@click.argument("request_id", metavar="ID")
@click.option("--json", "as_json", is_flag=True, help="The request as the bridge sends it.")
def status(request_id: str, as_json: bool) -> None:
    """What became of a request, line by line."""
    _say(_request(request_id), as_json)


@settings.command(name="withdraw")
@click.argument("request_id", metavar="ID")
def withdraw(request_id: str) -> None:
    """Take back this session's own open request."""
    answer = _call(SETTINGS_WITHDRAW_ROUTE, {"id": request_id})
    click.echo(f"{request_id} is withdrawn. {answer['note']}")


def _nap() -> None:
    """Between two polls. Its own name, so that a test can replace it: `time.sleep` is every thread's."""
    time.sleep(POLL_SECONDS)


@settings.command(name="wait")
@click.argument("request_id", metavar="ID")
@click.option("--json", "as_json", is_flag=True, help="The request as the bridge sends it.")
def wait(request_id: str, as_json: bool) -> None:
    """Return when the operator has decided, or the request is over. Run it in the background."""
    while True:
        try:
            held = _request(request_id)
        except BridgeUnreachable:  # it restarts, or is slow: the request is kept on disk
            held = None
        if held is not None and held["settled"]:
            _say(held, as_json)
            return
        _nap()


def _call(path: str, body: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return call(path, body, missing=MISSING_ROUTE, timeout=CALL_SECONDS)


def _catalogue() -> dict[str, Any]:
    return _call(SETTINGS_ROUTE)


def _request(request_id: str) -> dict[str, Any]:
    held = _call(f"{SETTINGS_REQUESTS_ROUTE}?id={quote(request_id, safe='')}")["request"]
    if held is None:
        raise click.ClickException(f"no request has the id {request_id}")
    return held


def _say(held: Mapping[str, Any], as_json: bool) -> None:
    if as_json:
        click.echo(json.dumps(held, ensure_ascii=False, indent=2))
        return
    click.echo(f"{held['id']}: {held['state']}")
    click.echo("\n".join(_lines(held)))
    if held["state"] == "open":
        click.echo(NOTHING_CHANGED)
    elif held["state"] != "decided":
        click.echo("Nothing was changed.")
    if held["restart_due"]:
        click.echo("A restart of the bridge is due for a line marked (restart). Applying it did not restart the bridge.")


def _lines(held: Mapping[str, Any]) -> list[str]:
    found = []
    for line in held["lines"]:
        restart = " (restart)" if line["applies"] == "restart" else ""
        said = f": {OUTCOME_WORDS.get(line['outcome'], line['outcome'])}" if line["outcome"] else ""
        note = f". {line['note']}" if line["note"] else ""
        found.append(f"  {line['key']}: {shown(line['seen'])} → {shown(line['asked'])}{restart}{said}{note}")
    return found


def _list(word: str | None, as_json: bool) -> None:
    answer = _catalogue()
    rows = answer["settings"]
    if word is not None:
        wanted = word.lower()
        rows = [row for row in rows if wanted in f"{row['key']} {row['title']} {row['does']}".lower()]
        if not rows:
            raise click.ClickException(f"no setting holds the word {word!r}: `tldrack settings` lists them all")
    if as_json:
        click.echo(json.dumps({**answer, "settings": rows}, ensure_ascii=False, indent=2))
        return
    width = max(len(row["key"]) for row in rows) if rows else 0
    for tab in SETTING_TABS:
        of_tab = [row for row in rows if row["tab"] == tab]
        if of_tab:
            click.echo(tab.upper())
        for row in of_tab:
            mark = DIFFERS if row["differs"] else " "
            more = " (read-only)" if row["read_only"] else " (at the next restart)" if row["pending"] else ""
            where = " [browser]" if row["scope"] == "browser" else ""
            click.echo(f"{mark} {row['key']:<{width}}  {shown(row['value'])}{more}  {row['title']}{where}")
    if word is None:
        said = answer["browsers"][0]["device"] if answer["browsers"] else None
        click.echo(f"[browser]: as {said} said" if said else "No browser has said its own settings: they are not listed.")
    click.echo(f"{DIFFERS} differs from its default. `tldrack settings get KEY` says more. Only the operator changes one:")
    click.echo('`tldrack settings request KEY=VALUE --why "…"` asks them.')


def _whole(row: Mapping[str, Any]) -> list[str]:
    lines = [f"{row['key']}: {row['title']}", f"  now: {shown(row['value'])}", f"  default: {shown(row['default'])}"]
    if row["kind"] == "choice":
        lines.append("  takes one of:")
        for choice in row["choices"]:
            note = f": {choice['note']}" if choice["note"] else ""
            lines.append(f"    {shown(choice['value'])}{note}")
    elif row["kind"] == "number":
        lines.append(f"  takes: {row['min']} to {row['max']}")
    elif row["kind"] == "switch":
        lines.append("  takes: on or off")
    lines.append(f"  applies: {'at the next restart of the bridge' if row['applies'] == 'restart' else 'at once'}")
    if row["pending"]:
        lines.append("  saved, and waiting for that restart")
    lines.append(f"  does: {row['does']}")
    if row["cost"]:
        lines.append(f"  cost: {row['cost']}")
    if row["marks"]:
        lines.append(f"  note: it {', '.join(MARK_WORDS[mark] for mark in row['marks'])}")
    if row["read_only"]:
        lines.append(f"  read-only: {row['read_only']}")
    return lines
