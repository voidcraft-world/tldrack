"""`tldrack mission`: how an agent (or a shell) reads and writes its mission.

The store and the why: `missions.py`. This is a client of the running bridge, never of
the file, so one process owns the writes. The caller is whichever tmux session
`$TMUX_PANE` sits in, asked of tmux at call time, because a rename would make a stored
name wrong.
"""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any

import click

from tldrack.session_lineage import LINEAGE_OPTION, parse_lineage

BRIDGE_TIMEOUT_SECONDS = 5
TMUX_TIMEOUT_SECONDS = 3


def status_port() -> int:
    return int(os.environ.get("TLDRACK_STATUS_PORT", "7682"))


class TmuxSilent(click.ClickException):
    """tmux gave no answer this time: it timed out, or the machine could not start it (both happen under load). It
    says nothing about where this shell runs, so it is never read as "outside tmux": a lead whose key its pane's
    lineage names would then ask with no key and be refused for good. A caller that can wait it out (`lead wait`)
    asks again; every other caller reads the sentence."""


def ask_tmux(field: str) -> str | None:
    """One format field of this pane, or None when there is no tmux to ask: no pane, no tmux this shell may run, or
    a tmux that does not know the pane. Raises TmuxSilent when it did not answer."""
    pane = os.environ.get("TMUX_PANE")
    if not pane:
        return None
    try:
        result = subprocess.run(
            ["tmux", "display-message", "-p", "-t", pane, field],
            capture_output=True,
            text=True,
            timeout=TMUX_TIMEOUT_SECONDS,
            check=False,
        )
    except (FileNotFoundError, PermissionError):
        return None
    except (OSError, subprocess.TimeoutExpired) as err:
        raise TmuxSilent(f"tmux did not answer ({type(err).__name__}): run this again") from err
    return result.stdout.strip() if result.returncode == 0 else None


def own_session() -> str | None:
    """This pane's tmux session, or None outside tmux. Raises TmuxSilent."""
    return ask_tmux("#{session_name}") or None


def own_lineage() -> str | None:
    """This pane's session lineage id (`@vc_lineage`, session_lineage.py), or None outside tmux or unstamped.
    Raises TmuxSilent."""
    lineage = parse_lineage(ask_tmux("#{" + LINEAGE_OPTION + "}") or "")
    found = (lineage or {}).get("id")
    return found if isinstance(found, str) else None


class MissingRoute(click.ClickException):
    """A bare 404: the bridge predates the route (`route_answered` says which 404 that is)."""


def require_session() -> str:
    session = own_session()
    if session is None:
        raise click.ClickException("not inside a tmux session: run this from the agent's pane")
    return session


class BridgeRefused(click.ClickException):
    """The bridge answered and refused: the sentence an agent reads, and the whole answer, for a verb
    whose refusal is a result too (`lead tell`'s receipt, lead/tells.py)."""

    def __init__(self, message: str, status: int, body: dict) -> None:
        super().__init__(message)
        self.status = status
        self.body = body
        code = body.get("code")
        #: The refusal's machine word, when it named one (a lead's `no_key`: lead/keys.py).
        self.code: str | None = code if isinstance(code, str) else None


class BridgeUnreachable(click.ClickException):
    """No answer at all: nothing listens, the connection dropped mid-answer (a bridge restart), or it timed out. A
    caller that can wait it out (`lead wait`) asks again; every other caller reads the sentence."""


def route_answered(body: Mapping[str, Any]) -> bool:
    """Did the route itself answer this 404? A bridge without the route answers with the core's
    `{"error": "unknown path …"}` and nothing else; a route that refuses (a LEAD verb's unknown step, a
    tell's receipt) always says `ok`, and a tell its `outcome`. Only the bare one means: restart."""
    return "ok" in body or "outcome" in body


def call(
    path: str,
    body: Mapping[str, Any] | None = None,
    *,
    missing: str = "this bridge has no missions yet: restart it",
    timeout: float = BRIDGE_TIMEOUT_SECONDS,
    headers: Mapping[str, str] | None = None,
) -> dict:
    """One bridge call. Every failure is a ClickException, so an agent reads a sentence. The call
    names its pane (`X-VC-Pane`), as the hook relay does, so the bridge knows which session asks.
    `tldrack lead` (lead/cli.py) shares it, and adds a lead's key in `headers` (lead/keys.py); no
    error here ever repeats a header."""
    headers = {"Content-Type": "application/json", **(headers or {})}
    if os.environ.get("TMUX_PANE"):
        headers["X-VC-Pane"] = os.environ["TMUX_PANE"]
    # UTF-8, not \u escapes: a route caps the body's bytes, and an escape triples most scripts (a lone surrogate, which
    # the bridge's own checks refuse, still arrives as one).
    data = json.dumps(body, ensure_ascii=False).encode("utf-8", "surrogatepass") if body is not None else None
    request = urllib.request.Request(f"http://127.0.0.1:{status_port()}{path}", data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as err:
        try:
            body = json.loads(err.read())
        except ValueError:
            body = None
        body = body if isinstance(body, dict) else {}
        if err.code == 404 and not route_answered(body):
            raise MissingRoute(missing) from err  # the bridge predates the route
        message = body.get("error") if isinstance(body.get("error"), str) else None
        raise BridgeRefused(message or f"bridge answered {err.code}", err.code, body) from err
    except (OSError, http.client.HTTPException) as err:  # URLError, a timeout, a connection reset or cut short
        raise BridgeUnreachable(f"bridge not reachable: {err}") from err
    except ValueError as err:
        raise click.ClickException(f"bridge not reachable: {err}") from err


def format_mission(mission: Mapping[str, Any]) -> str:
    """A mission as plain text: what an agent reads back."""
    closed = " (closed)" if mission.get("closed_at") else ""
    lines = [f"{mission['title']}{closed} · {mission['id']}"]
    if mission.get("brief"):
        lines.append(mission["brief"])
    lines.append("")
    for member in mission.get("members") or []:
        touching = member.get("touching") or []
        lines.append(
            f"  {member['session']}: {member.get('role') or '(no role)'}"
            + (f"  [touching {', '.join(touching)}]" if touching else "")
            + ("  (cannot hear hooks)" if member.get("hears") is False else "")
        )
    notes = mission.get("notes") or []
    if notes:
        lines.append("")
        lines.extend(f"  {note.get('author')}: {note.get('text')}" for note in notes)
    return "\n".join(lines)


def own_mission_id() -> str:
    """The caller's open mission."""
    session = require_session()
    for mission in call("/missions").get("missions", []):
        if any(member.get("session") == session for member in mission.get("members", [])):
            return mission["id"]
    raise click.ClickException(f"{session} is not on a mission")


@click.group(name="mission")
def mission() -> None:
    """Sessions assigned to one task, and the notes they share."""


@mission.command(name="status")
@click.argument("mission_ref", required=False)
@click.option("--json", "as_json", is_flag=True, help="Print the raw document.")
def status_command(mission_ref: str | None, as_json: bool) -> None:
    """This session's mission in full, or MISSION_REF (an id, id prefix or title)."""
    ref = mission_ref or own_mission_id()
    body = call(f"/missions?{urllib.parse.urlencode({'mission': ref})}")
    click.echo(json.dumps(body, indent=2) if as_json else format_mission(body))


@mission.command(name="list")
def list_command() -> None:
    """Every open mission."""
    missions = call("/missions").get("missions", [])
    if not missions:
        click.echo("no open missions")
    for row in missions:
        click.echo(
            f"{row['id'][:8]}  {row['title']}  ·  {len(row.get('members') or [])} sessions  ·  {row.get('note_count', 0)} notes"
        )


@mission.command(name="start")
@click.argument("title")
@click.option("--brief", default="", help="One line on the overall task.")
def start_command(title: str, brief: str) -> None:
    """Start a mission with this session on it. Other sessions join for themselves."""
    own = own_session()
    created = call(
        "/missions", {"op": "create", "title": title, "brief": brief, "session": own, "sessions": [own] if own else []}
    )
    click.echo(f"{created['mission']['id'][:8]}  {created['mission']['title']}")


@mission.command(name="join")
@click.argument("mission_ref")
def join_command(mission_ref: str) -> None:
    """Put this session on a mission."""
    call("/missions", {"op": "assign", "session": require_session(), "mission": mission_ref})
    click.echo("joined")


@mission.command(name="leave")
def leave_command() -> None:
    """Take this session off its mission."""
    call("/missions", {"op": "assign", "session": require_session(), "mission": None})
    click.echo("left")


@mission.command(name="note")
@click.argument("text")
def note_command(text: str) -> None:
    """Tell every teammate something, now and in the mission's memory."""
    call("/missions", {"op": "note", "session": require_session(), "text": text})
    click.echo("noted")


@mission.command(name="role")
@click.argument("text")
def role_command(text: str) -> None:
    """Say what this session owns."""
    call("/missions", {"op": "role", "session": require_session(), "role": text})
    click.echo("set")


@mission.command(name="close")
@click.argument("mission_ref", required=False)
def close_command(mission_ref: str | None) -> None:
    """Close a mission. Its notes stay readable."""
    call("/missions", {"op": "close", "mission": mission_ref or own_mission_id()})
    click.echo("closed")
