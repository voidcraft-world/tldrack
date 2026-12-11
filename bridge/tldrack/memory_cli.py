"""`tldrack memory`: how an agent reads and writes the rack's shared memory from its pane.

The store, revisions and caps: `shared_memory.py`. Who a request speaks for, and which id a scope means: `main.py`
§ Shared memory. This is a client of the running bridge, never of the database, and it sends what the wire names and
nothing else: the pane header (`mission_cli.call` adds `X-VC-Pane` from `$TMUX_PANE`) is the caller's whole identity.
An author, a scope id or a session name in a request is refused by the route, so none is ever sent.

EVERY WRITE NAMES THE REVISION IT READ. `set` and `rm` take `--if-rev` with no default: 0 creates, anything else is
the rev `get` printed. A stale rev is refused by the bridge with the record as it stands now, and this CLI prints that
refusal and stops. It NEVER retries: a writer that lost the race has not seen the value it would overwrite, so only
it, after rereading, can decide whether its change still holds.

A REFUSAL IS PRINTED AS THE BRIDGE SENT IT. On stderr: the bridge's sentence as it stands (the 503 of a switched-off
store says how to switch it on), for a stale rev the current revision, then the HTTP envelope itself as one JSON line,
so a script reads `code` and `current` without parsing prose. The exit is non-zero: `EXIT_STALE` for a stale rev,
1 for every other refusal.

`observe TEXT` is the one-command finding: a new key `observations/<unique id>` in the rack scope (the operator's
MEMORY section lists that prefix first), created with `if_rev: 0` so it can never land on another record. Its key is
the one line on stdout.
"""

from __future__ import annotations

import datetime
import json
import secrets
import sys
import time
import urllib.parse
from collections.abc import Mapping
from typing import Any, NoReturn

import click

from tldrack.mission_cli import BridgeRefused, call
from tldrack.shared_memory import MEMORY_LIST_DEFAULT, MEMORY_LIST_MAX, MEMORY_REV_MAX, MEMORY_ROUTE, MEMORY_SCOPES

#: The exit of a write refused for a stale rev: reread, then decide. Every other refusal exits 1.
EXIT_STALE = 3
#: Where a finding lives: `ui/src/agent-rack/shared-memory-client.ts` `OBSERVATIONS_PREFIX` lists it first.
OBSERVATIONS_PREFIX = "observations/"
#: Fresh ids `observe` tries before giving up. A collision is a refused create (`if_rev: 0`), never an overwrite.
OBSERVE_ATTEMPTS = 3
MISSING_ROUTE = "this bridge has no shared memory yet: restart it"


class MemoryCommandFailed(click.ClickException):
    """A refusal, printed as `call` received it (module docstring § A refusal is printed as the bridge sent it)."""

    exit_code = 1

    def __init__(self, lines: list[str], envelope: Mapping[str, Any]) -> None:
        super().__init__(lines[0] if lines else "refused")
        self.lines = lines
        self.envelope = envelope

    def show(self, file: Any = None) -> None:
        out = file if file is not None else sys.stderr
        for line in self.lines:
            click.echo(line, file=out)
        click.echo(json.dumps(self.envelope, ensure_ascii=False, separators=(",", ":")), file=out)


class StaleWrite(MemoryCommandFailed):
    """A write refused for a stale rev: nothing was written, and nothing will be tried again."""

    exit_code = EXIT_STALE


def scope_option(command: Any) -> Any:
    return click.option(
        "--scope",
        type=click.Choice(MEMORY_SCOPES),
        default="rack",
        show_default=True,
        help="rack: every session and the operator's MEMORY section; run: this LEAD run; session: this session only.",
    )(command)


def rev_option(command: Any) -> Any:
    return click.option(
        "--if-rev",
        "if_rev",
        type=click.IntRange(0, MEMORY_REV_MAX),
        required=True,
        help="The rev you read (`tldrack memory get`); 0 creates a key that does not exist yet.",
    )(command)


def refused(err: BridgeRefused, key: str | None, scope: str) -> NoReturn:
    """Turn the bridge's refusal into what the agent reads. Stale: the current revision and how to reread; never a retry."""
    body = err.body
    lines = [str(body.get("error") or err.message)]
    if err.code == "stale_rev" and key is not None:
        current = body.get("current")
        flag = "" if scope == "rack" else f" --scope {scope}"
        if isinstance(current, dict):
            author = current.get("author") or {}
            lines.append(f"current: rev {current.get('rev')} by {author.get('name', '?')}")
        else:
            lines.append("current: no record (the key was removed)")
        lines.append(f"nothing was written: reread with `tldrack memory get {key}{flag}`, then decide again")
        raise StaleWrite(lines, body)
    raise MemoryCommandFailed(lines, body)


def memory_call(body: Mapping[str, Any] | None = None, *, query: Mapping[str, Any] | None = None) -> dict:
    """One `/memory` call: a POST with `body`, else a GET with `query`."""
    path = MEMORY_ROUTE
    if query is not None:
        path += "?" + urllib.parse.urlencode({name: value for name, value in query.items() if value is not None})
    return call(path, body, missing=MISSING_ROUTE)


def write(body: Mapping[str, Any]) -> dict:
    try:
        return memory_call(body)
    except BridgeRefused as err:
        refused(err, str(body.get("key")), str(body.get("scope")))


def value_text(value: object) -> str:
    """A value as the rack's MEMORY section draws it: a string as written, anything else as indented JSON."""
    return value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False)


def age(updated_at: object, now: float) -> str:
    if not isinstance(updated_at, (int, float)):
        return "?"
    seconds = max(0, int(now - updated_at))
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def preview(value: object, width: int = 80) -> str:
    line = " ".join((value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)).split())
    return line if len(line) <= width else line[: width - 1] + "…"


def header(record: Mapping[str, Any], now: float) -> str:
    author = record.get("author") or {}
    return f"{record['key']}  rev {record['rev']}  by {author.get('name', '?')}  {age(record.get('updated_at'), now)} ago"


def read_value(raw: str, as_text: bool) -> object:
    """VALUE as stored: `-` reads stdin; `--text` keeps it a string; otherwise it is JSON."""
    text = sys.stdin.read() if raw == "-" else raw
    if as_text:
        return text
    try:
        return json.loads(text)
    except ValueError:
        raise click.BadParameter("not JSON: pass --text to store it as a string", param_hint="VALUE") from None


def observation_key() -> str:
    """`observations/<UTC second>-<random>`: sorts by time when listed by key, and two panes in one second still differ."""
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{OBSERVATIONS_PREFIX}{stamp}-{secrets.token_hex(4)}"


@click.group(name="memory")
def memory() -> None:
    """Shared memory: small JSON values the rack's sessions keep under a key. Off until the operator switches it on."""


@memory.command(name="get")
@click.argument("key")
@scope_option
@click.option("--json", "as_json", is_flag=True, help="Print the record as the bridge sent it.")
def get_command(key: str, scope: str, as_json: bool) -> None:
    """One key: its rev and author, then its value. Read this before you revise it."""
    try:
        record = memory_call(query={"scope": scope, "key": key}).get("record")
    except BridgeRefused as err:
        refused(err, None, scope)
    if as_json:
        click.echo(json.dumps(record, indent=2, ensure_ascii=False))
        if record is None:
            sys.exit(1)
        return
    if not isinstance(record, dict):
        raise click.ClickException(f"{key}: no record in the {scope} scope (create it with --if-rev 0)")
    click.echo(header(record, time.time()))
    click.echo(value_text(record.get("value")))


@memory.command(name="list")
@scope_option
@click.option("--prefix", default="", help="Only keys that start with this text (literal), such as observations/.")
@click.option("--limit", type=click.IntRange(1, MEMORY_LIST_MAX), default=MEMORY_LIST_DEFAULT, show_default=True)
@click.option("--before", type=click.IntRange(1, MEMORY_REV_MAX), default=None, help="The cursor a previous page printed.")
@click.option("--json", "as_json", is_flag=True, help="Print the page as the bridge sent it.")
def list_command(scope: str, prefix: str, limit: int, before: int | None, as_json: bool) -> None:
    """A page of the scope, newest first: rev, key, author, age and a one-line preview."""
    query = {"scope": scope, "prefix": prefix or None, "limit": limit, "before": before}
    try:
        page = memory_call(query=query)
    except BridgeRefused as err:
        refused(err, None, scope)
    if as_json:
        click.echo(json.dumps(page, indent=2, ensure_ascii=False))
        return
    records = page.get("records") or []
    if not records:
        click.echo(f"no keys in the {scope} scope" + (f" under {prefix}" if prefix else ""))
    now = time.time()
    for record in records:
        click.echo(f"{header(record, now)}  ·  {preview(record.get('value'))}")
    if page.get("next_before") is not None:
        click.echo(f"more: --before {page['next_before']}")


@memory.command(name="set")
@click.argument("key")
@click.argument("value")
@rev_option
@scope_option
@click.option("--text", "as_text", is_flag=True, help="Store VALUE as a string instead of reading it as JSON.")
def set_command(key: str, value: str, if_rev: int, scope: str, as_text: bool) -> None:
    """Write VALUE (JSON, or `-` for stdin) at KEY if its rev is still --if-rev. A stale rev writes nothing."""
    written = write({"op": "set", "scope": scope, "key": key, "if_rev": if_rev, "value": read_value(value, as_text)})
    record = written["record"]
    click.echo(f"{record['key']}  rev {record['rev']}")


@memory.command(name="rm")
@click.argument("key")
@rev_option
@scope_option
def rm_command(key: str, if_rev: int, scope: str) -> None:
    """Remove KEY if its rev is still --if-rev. A stale rev removes nothing."""
    removed = write({"op": "rm", "scope": scope, "key": key, "if_rev": if_rev})
    click.echo(f"removed {removed['key']} (was rev {removed['removed_rev']})")


@memory.command(name="observe")
@click.argument("text")
@scope_option
def observe_command(text: str, scope: str) -> None:
    """Record one finding (TEXT, or `-` for stdin) under a new key of its own. Prints the key."""
    value = read_value(text, as_text=True)
    if not isinstance(value, str) or not value.strip():
        raise click.BadParameter("a finding is some text", param_hint="TEXT")
    for attempt in range(OBSERVE_ATTEMPTS):
        key = observation_key()
        try:
            record = memory_call({"op": "set", "scope": scope, "key": key, "if_rev": 0, "value": value})["record"]
        except BridgeRefused as err:
            # A fresh key that exists already is a collision, not a lost race: nothing was overwritten, so another
            # fresh key is safe. Every other refusal is the caller's to read.
            if err.code == "stale_rev" and attempt + 1 < OBSERVE_ATTEMPTS:
                continue
            refused(err, key, scope)
        click.echo(record["key"])
        flag = "" if scope == "rack" else f" --scope {scope}"
        click.echo(f"rev {record['rev']} in the {scope} scope: reread with `tldrack memory get {record['key']}{flag}`", err=True)
        return
