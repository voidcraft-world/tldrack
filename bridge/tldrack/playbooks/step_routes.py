"""What `POST /playbook/step {verb}` answers: a step's agent reads its brief and says that the step is done.

WHO ASKS IS THE PANE. `main.py` resolves the pane to a session. Here that session's own stamp gives the lineage, which has to be
one of a playbook run, and the store finds the one step that holds it. A request names no step, no run and no session: the
wire refuses one that tries. tmux that cannot be read is said as that, never as "you have no step".

WHAT A VERB DOES is the store's (`store.py` `verb`), and so is the proof that the session is up. This file adds what the store
does not know: the switch, and that somebody has to hear of it. A verb that was taken tells the open pages to read again,
and a step that was settled wakes the engine for the steps after it. Neither carries a text.

`ask` IS NOT TAKEN YET. The store would answer it and nobody would see the question, so it is refused in words.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from tldrack.playbooks.engine import PlaybookEngine
from tldrack.playbooks.store import PlaybookRefused
from tldrack.playbooks.wire import PLAYBOOKS_FEATURE, PlaybookInvalid, check_verb

OFF = "playbooks are off: only the operator switches them on, on the rack's Settings page"
NO_QUESTIONS = "a question cannot be shown on the step yet: ask it here, in your session"
NO_TMUX = "tmux did not answer, so the rack cannot tell which step is yours: run the same command again"
NO_STORE = "the playbook store cannot be used right now"


def answer_verb(engine: PlaybookEngine, body: object, session: str | None) -> tuple[int, dict[str, Any]]:
    """The status and the body. `session`: the one the caller's pane is in, None when its pane is in none."""
    try:
        if not engine.rack.on():
            raise PlaybookRefused("off", OFF, {"feature": PLAYBOOKS_FEATURE})
        said = check_verb(body)
        if said["verb"] == "ask":
            raise PlaybookRefused("invalid", NO_QUESTIONS)
        live = engine.rack.sessions()
        if live is None:
            return 503, {"ok": False, "error": NO_TMUX}
        lineage = next((held for held, one in live.items() if one.name == session), None)
        answer = engine.store.verb(lineage, said)
    except PlaybookInvalid as invalid:
        refused = PlaybookRefused("invalid", str(invalid))
        return refused.status, refused.reply()
    except PlaybookRefused as refused:
        return refused.status, refused.reply()
    except sqlite3.Error:
        return 500, {"ok": False, "error": NO_STORE}  # no `code`: nobody knows whether it landed
    if not answer.get("replayed"):
        engine.rack.changed()
        if said["verb"] == "done":
            engine.wake()
    return 200, {"ok": True, **answer}
