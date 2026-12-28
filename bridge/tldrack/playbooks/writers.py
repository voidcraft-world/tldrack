"""The sessions that DESCRIBE IT and ASK started, for the PLAYBOOKS page.

THE BUG THIS EXISTS FOR (2026-12-25). The page named the session it had started in the open form alone. With the form closed, or
the page read again, nothing on it said that a playbook was being written, or that its agent waited for answers.

THE LINEAGE STAMP IS THE WHOLE RECORD. The session is started with the purpose `describe` on its tmux stamp, and loses it when
it proposes a draft: from then on the draft is what the page lists, and an accepted or discarded one brings no line back. The
stamp goes with the session, so one that is gone has no line, and it survives a rename, a reload and a restart of the bridge.
What the session does now is its row's state (`asks.py` has the questions in it). Nothing of this is stored a second time.

ONE THAT WAS ASKED ABOUT A PLAYBOOK STAYS (`playbook` on its stamp, which a draft does not take off). The operator talks to it
beside the board: they ask for more, and it proposes again. So its line ends with the session, and `drafted` says that its
purpose is gone.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

PURPOSE = "describe"


def _stamp(pane: Mapping[str, Any]) -> Mapping[str, Any]:
    return pane.get("lineage") or {}


def is_writer(pane: Mapping[str, Any]) -> bool:
    """No draft of it has come yet."""
    return _stamp(pane).get("purpose") == PURPOSE and not pane.get("exited")


def is_listed(pane: Mapping[str, Any]) -> bool:
    return is_writer(pane) or ("playbook" in _stamp(pane) and not pane.get("exited"))


def writers(
    panes: Mapping[str, Mapping[str, Any]], rows: Iterable[Mapping[str, Any]], labels: Mapping[str, str]
) -> list[dict[str, Any]]:
    """One line for each, the oldest first. Pure. `state`: `asks` waits for the operator, `writing` works, and `idle` does
    neither: its turn ended, or it has not reported yet."""
    states = {row["session"]: row.get("state") for row in rows}
    found = sorted((pane.get("created_at") or 0, name) for name, pane in panes.items() if is_listed(pane))
    return [
        {
            "session": name,
            "lineage": _stamp(panes[name])["id"],
            "label": labels.get(name),
            "state": _word(states.get(name)),
            "playbook": _stamp(panes[name]).get("playbook"),
            "drafted": not is_writer(panes[name]),
        }
        for _at, name in found
    ]


def _word(state: object) -> str:
    return "asks" if state == "attention" else "writing" if state in ("busy", "background") else "idle"


def written(panes: Mapping[str, Mapping[str, Any]], lineage: str) -> tuple[str, dict[str, Any]] | None:
    """The session whose draft has come and the stamp it has from now on, or None when it is no writer."""
    for name, pane in panes.items():
        if is_writer(pane) and pane["lineage"]["id"] == lineage:
            return name, {key: value for key, value in pane["lineage"].items() if key != "purpose"}
    return None
