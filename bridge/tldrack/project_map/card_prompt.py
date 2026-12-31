"""One invitation to leave a result while the turn still has the evidence.

A worker gets it in the one line queued at spawn. For an ordinary turn the only reliable opportunity on both clients is
UserPromptSubmit. PreToolUse can repeat after a permission grant, miss calls or include nested work. It cannot tell us that
a turn reached the threshold. Ask conditionally, and measure eligibility and missing cards later from the ledger's
turns.tool_calls. Nothing here reads a transcript, starts a turn or answers Stop.

Only ids are remembered, in memory, bounded even if sessions disappear without a last hook.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from typing import Any

from tldrack.findings import FINDING_STAMP_RE
from tldrack.project_map.ops import MapRack

TOOL_THRESHOLD = 20
RECENT_TURNS = 4096


def result_hint(kind: str | None = None) -> str:
    """The request alone, also measured by scripts/context_budget.py."""
    if kind is None:
        when = f"If this turn reaches {TOOL_THRESHOLD} tool calls"
    else:
        when = "Before `tldrack lead report`" if kind == "report" else "Before `tldrack lead ready`"
    return (
        f"{when}, run `tldrack turn result` once by itself (JSON on stdin, see --help). "
        "Include a question in `next` only if its answer could change course. Finish even if refused."
    )


class CardPrompts:
    def __init__(self, rack: MapRack) -> None:
        self.rack = rack
        self._lock = threading.Lock()
        self._asked: dict[tuple[str, str], None] = {}

    def worker(self, run: Mapping[str, Any], kind: str) -> str | None:
        """The worktree has yet to be created. Check the run's binding as the card write will (card_routes.py)."""
        try:
            if self.rack.on() and run.get("repo"):
                store = self.rack.store
                project = store.project_of_record(run["repo"], int(run["created_at"]))
                if project is not None:
                    store.opened(project)
                    return result_hint(kind)
        except Exception:  # noqa: BLE001 — a map failure must never cost a worker its launch
            return None
        return None

    def ordinary(self, conversation: str, payload: Mapping[str, Any], cwd: object, opening: Mapping | None) -> str | None:
        """Claude's prompt id (older clients, the already-read opening entry) or Codex's turn id. Ignore unidentifiable turns."""
        turn = payload.get("turn_id", payload.get("prompt_id"))
        if turn is None and opening and opening.get("sessionId") == conversation:
            turn = opening.get("uuid")
        if not isinstance(cwd, str) or not cwd or not isinstance(turn, str):
            return None
        if not FINDING_STAMP_RE.fullmatch(conversation) or not FINDING_STAMP_RE.fullmatch(turn):
            return None
        try:
            project = self.rack.store.project_at(cwd) if self.rack.on() else None
        except Exception:  # noqa: BLE001 — an optional hint must never cost a hook its answer
            return None
        if project is None or not project.enabled:
            return None
        key = conversation, turn
        with self._lock:
            if key in self._asked:
                return None
            self._asked[key] = None
            if len(self._asked) > RECENT_TURNS:
                del self._asked[next(iter(self._asked))]
        return result_hint()
