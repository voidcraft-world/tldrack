"""What a session is answered. `POST /playbook/step {verb}`: a step's agent reads its brief, shows the parts of its work,
leaves a caveat, asks, and says that the step is done. `POST /playbook/draft`: any rack session proposes a playbook.

WHO ASKS IS THE PANE. `main.py` resolves the pane to a session. Here that session's own stamp gives the lineage, which has to be
one of a playbook run, and the store finds the one step that holds it. A request names no step, no run and no session: the
wire refuses one that tries. tmux that cannot be read is said as that, never as "you have no step".

WHAT A VERB DOES is the store's (`store.py` `verb`), and so is the proof that the session is up. This file adds what the store
does not know: the switch, the question of `ask` (kept in memory: `questions.py`), and that somebody has to hear of it. A verb
that was taken tells the open pages to read again, and a step that was settled wakes the engine for what comes next: the steps
after it, or the next round of its loop.
Neither carries a text.

A DRAFT STARTS NOTHING. Any session of the rack may send one, named by its pane as everywhere, and all that comes of it is a
row that waits for the operator and an event that tells the open pages to look. The engine is not woken: it has nothing to do
with a draft (`store.py`, A DRAFT IS NO PLAYBOOK).
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterable
from typing import Any, cast

from tldrack.playbooks.engine import PlaybookEngine
from tldrack.playbooks.store import PlaybookRefused
from tldrack.playbooks.wire import PLAYBOOKS_FEATURE, Delivery, DraftAuthor, LineVerb, PlaybookInvalid, check_propose, check_verb

OFF = "playbooks are off: only the operator switches them on, on the rack's Settings page"
NO_TMUX = "tmux did not answer, so the rack cannot tell which step is yours: run the same command again"
NO_STORE = "the playbook store cannot be used right now"


def _answer(engine: PlaybookEngine, answer: Callable[[], tuple[int, dict[str, Any]]]) -> tuple[int, dict[str, Any]]:
    """The status and the body, with the switch asked first and every refusal said the same way."""
    try:
        if not engine.rack.on():
            raise PlaybookRefused("off", OFF, {"feature": PLAYBOOKS_FEATURE})
        return answer()
    except PlaybookInvalid as invalid:
        refused = PlaybookRefused("invalid", str(invalid))
        return refused.status, refused.reply()
    except PlaybookRefused as refused:
        return refused.status, refused.reply()
    except sqlite3.Error:
        return 500, {"ok": False, "error": NO_STORE}  # no `code`: nobody knows whether it landed


def answer_draft(
    engine: PlaybookEngine, body: object, author: Callable[[], DraftAuthor | None], saved: Callable[[], Iterable[str]]
) -> tuple[int, dict[str, Any]]:
    """`author`: the session the caller's pane is in, None when that is none. `saved`: the saved launch directories."""

    def propose() -> tuple[int, dict[str, Any]]:
        said = check_propose(body)
        draft = engine.store.propose(said, author(), saved())
        engine.rack.tell()
        return 200, {"ok": True, "draft": draft}

    return _answer(engine, propose)


def _matching(pattern: str, text: object) -> str:
    if not isinstance(text, str) or not re.fullmatch(pattern, text):
        raise PlaybookRefused("bad_state", "invalid Canvas artifact receipt")
    return text


def _receipt(reply: tuple[int, dict]) -> Delivery:
    status, value = reply
    if status != 200:
        raise PlaybookRefused("bad_state", "artifact not delivered: " + str(value.get("error", "try again")))
    artifact = value.get("artifact")
    row = artifact if isinstance(artifact, dict) else {}
    return Delivery(
        key=_matching(r"[0-9]{1,6}-[0-9]{1,12}", value.get("key")),
        id=_matching(r"[a-f0-9]{24}", row.get("id")),
        revision=_matching(r"[a-f0-9]{64}", row.get("revision")),
    )


def answer_verb(
    engine: PlaybookEngine, body: object, session: str | None, register: Callable[[str, str], tuple[int, dict]] | None = None
) -> tuple[int, dict[str, Any]]:
    """`session`: the one the caller's pane is in, None when its pane is in none."""

    def say() -> tuple[int, dict[str, Any]]:
        said = check_verb(body)
        live = engine.rack.sessions()
        if live is None:
            return 503, {"ok": False, "error": NO_TMUX}
        lineage = next((held for held, one in live.items() if one.name == session), None)

        def deliver(path: str) -> Delivery:
            assert register is not None and session is not None
            return _receipt(register(session, path))

        answer = engine.store.verb(lineage, said, deliver if register else None)
        if said["verb"] == "ask" and session is not None and lineage is not None:
            engine.questions.said(session, lineage, cast(LineVerb, said)["text"])
        if not answer.get("replayed"):
            engine.rack.tell()
            if said["verb"] == "done":
                engine.wake()
        return 200, {"ok": True, **answer}

    return _answer(engine, say)
