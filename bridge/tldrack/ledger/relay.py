"""Prompts an AGENT typed into another session, told apart from the operator's.

Agents steer each other by typing into tmux panes: a coordinator's `tmux send-keys -t wt-x -l "The
base moved: …"`, a session relaying "User update: …" to a Codex lane. In the receiving transcript
that prompt is indistinguishable from typing — same entry, same `turnOrigin: human` — and counted as
a human decision it would teach a judge that the operator said things they never said. On a
backfill, a visible share of the prompts in a Codex lane were typed by another agent.

The sender's transcript is what gives it away: a Bash/shell call just before a prompt lands in another
conversation. This pass joins the two across sessions after every ingest. A call whose command runs
`send-keys` / `paste-buffer` is matched two ways:

- **Text match** — the call's (redacted, clipped) command contains the prompt's first words: that
  prompt was typed by that call, at any distance inside `WINDOW_SECONDS`.
- **Time match** — no text in the summary (a buffer paste, a variable): only the single NEAREST
  human prompt in another conversation within `NEAREST_SECONDS`, so an operator typing elsewhere at
  the same moment is not swept up with it.

Any other shell call is matched one way, because the typing is often not in the command that holds the text (it
wrote a file and a helper script typed it, or the clip cut `send-keys` off the end of a long command):

- **Written match** — the command contains the prompt's first `WRITTEN_CHARS` characters exactly, at most
  `WRITTEN_WINDOW_SECONDS` before it landed, and the sender's turn was STILL RUNNING when it landed. An agent
  types only while its turn runs. A brief it wrote and the operator then pasted lands after the turn closed, and
  stays the operator's. So does a prompt the operator gave the sending conversation too, in the same words.

A matched prompt becomes `actor = machine`, `scope = relay`, its turn's origin `relay`, and `data`
names the sending conversation. Each pass first reverts every earlier mark and re-applies the current
rules to all of history (`_revert_marks`): the fold only re-derives files that changed, and a rule fix
must reach the ones that did not.

- **Marked by the rack** — a prompt that STARTS with a rack marker (`pane_typist.RACK_TAGS`) was
  typed by the bridge itself (a LEAD's wake, a lead's message to its worker, a message from another session). The marker is the
  evidence; there is no sender transcript to join. Claude Code folds a long typed line into a paste,
  so the transcript holds `<pasted_content id="…">` and then the marker: that wrapper is unwrapped
  first (`rack_tag`). Until 2026-11-30 it was not, and every long lead message read as the
  operator's own prompt.

A turn a LEAD's own `lead wait` woke is `relay` too, set by the fold and never by this pass (no prompt event
carries it, so `_revert_marks` leaves it): owned by addressee.py — see "THE LEAD'S OWN WAIT".

What it cannot see: a bridge PLUGIN that types an UNMARKED first prompt (worktree `/create`, the
deploy fix agent, the canvas DRAW delivery, a Codex launch) leaves no transcript of its own. Those
first prompts still read as human: a known gap. So does text no shell call shows: written with a file tool
(its contents are never stored), built by a script, or past the summary's clip.
"""

from __future__ import annotations

import json
import re
import sqlite3
from bisect import bisect_left, bisect_right
from collections import defaultdict

from tldrack.pane_typist import RACK_TAGS

WINDOW_SECONDS = 120.0
#: `send-keys` then Enter lands the prompt within a second or two; 30 s swept up an operator prompt
#: typed in another pane at the same time on the first backfill.
NEAREST_SECONDS = 8.0
MATCH_CHARS = 24
#: A command that types nothing itself is weaker evidence, so it must hold more of the prompt. The helper that
#: types the text can run minutes after the call that wrote it.
WRITTEN_CHARS = 40
WRITTEN_WINDOW_SECONDS = 300.0
IMAGE_MARK = "[Image #"
TYPING = ("send-keys", "paste-buffer")
_SPACE = re.compile(r"\s+")
#: Claude Code's fold of a long paste: the typed text follows this opener whole.
_PASTE_OPENER = re.compile(r"\s*<pasted_content\b[^>]{0,80}>\s*")


def prompt_body(text: str | None) -> str:
    """The prompt after any leading space or single paste wrapper."""
    body = text or ""
    opener = _PASTE_OPENER.match(body)
    return body[opener.end() :] if opener else body.lstrip()


def rack_tag(text: str | None) -> str | None:
    """The rack marker (`pane_typist.RACK_TAGS`) a prompt opens with, through one paste wrapper, or None. Pure."""
    body = prompt_body(text)
    return next((tag for tag in RACK_TAGS if body.startswith(tag)), None)


def _norm(text: str | None) -> str:
    return _SPACE.sub(" ", text or "").strip().lower()


def _revert_marks(conn: sqlite3.Connection) -> set[int]:
    """Undo every relay mark, so each pass applies the CURRENT rules to all history, not only to the
    files that changed since a rule did."""
    touched: set[int] = set()
    for event_id, file_id, kind, turn_idx in conn.execute(
        "SELECT id, file_id, kind, turn_idx FROM events WHERE scope = 'relay'"
    ).fetchall():
        conn.execute("UPDATE events SET actor = 'human', scope = NULL, data = NULL WHERE id = ?", (event_id,))
        if turn_idx is not None:
            conn.execute(
                "UPDATE turns SET origin = ? WHERE file_id = ? AND idx = ? AND origin = 'relay'",
                ("command" if kind == "command" else "human", file_id, turn_idx),
            )
        touched.add(file_id)
    return touched


def _mark(conn: sqlite3.Connection, touched: set[int], event_id: int, file_id: int, turn_idx: int | None, data: dict) -> None:
    """File one prompt, and the turn it opened, as relayed. `data` says who typed it and how that is known."""
    conn.execute("UPDATE events SET actor = 'machine', scope = 'relay', data = ? WHERE id = ?", (json.dumps(data), event_id))
    if turn_idx is not None:
        conn.execute("UPDATE turns SET origin = 'relay' WHERE file_id = ? AND idx = ?", (file_id, turn_idx))
    touched.add(file_id)


def _mark_rack_typed(conn: sqlite3.Connection, touched: set[int]) -> int:
    """Prompts the bridge typed itself, known by their marker (module docstring)."""
    found = conn.execute(
        "SELECT id, file_id, turn_idx, substr(text, 1, 200) AS head FROM events WHERE actor = 'human' AND kind = 'prompt' AND ("
        + " OR ".join("instr(substr(text, 1, 200), ?) > 0" for _ in RACK_TAGS)
        + ")",
        list(RACK_TAGS),
    ).fetchall()
    rows = [row for row in found if rack_tag(row["head"]) is not None]
    for event_id, file_id, turn_idx, _head in rows:
        _mark(conn, touched, event_id, file_id, turn_idx, {"typed_by": "rack", "match": "marker"})
    return len(rows)


def _turn_running(conn: sqlite3.Connection, file_id: int, at: float) -> bool:
    return (
        conn.execute("SELECT 1 FROM turns WHERE file_id = ? AND prompt_ts <= ? AND end_ts >= ?", (file_id, at, at)).fetchone()
        is not None
    )


def _mark_written(conn: sqlite3.Connection, touched: set[int]) -> int:
    """The written match (module docstring), over the prompts no other rule claimed."""
    prompts = []
    for row in conn.execute(
        "SELECT id, file_id, ts, text, turn_idx FROM events WHERE actor = 'human' AND kind IN ('prompt', 'command') "
        "AND ts IS NOT NULL ORDER BY ts, id"
    ):
        # A summary is stored with its whitespace folded, so the prompt is compared the same way.
        opening = _SPACE.sub(" ", prompt_body(row["text"]))[:WRITTEN_CHARS]
        if len(opening) == WRITTEN_CHARS:
            prompts.append((row, opening))
    landed = [row["ts"] for row, _ in prompts]
    # One walk of the calls: `tool_calls` has no index on time, and a query per prompt would read it whole each time.
    writers: defaultdict[int, list[tuple[float, int, str | None]]] = defaultdict(list)
    for file_id, ts, summary, session_id in conn.execute(
        "SELECT c.file_id, c.ts, c.summary, s.session_id FROM tool_calls c JOIN sessions s ON s.file_id = c.file_id "
        "WHERE c.tool IN ('Bash', 'shell') AND c.ts IS NOT NULL AND c.summary IS NOT NULL"
    ):
        for i in range(bisect_left(landed, ts), bisect_right(landed, ts + WRITTEN_WINDOW_SECONDS)):
            row, opening = prompts[i]
            if row["file_id"] != file_id and opening in summary:
                writers[i].append((ts, file_id, session_id))
    marked = 0
    operators: set[tuple[int, str]] = set()  # (conversation, opening) of each prompt that stays the operator's
    for i, (row, opening) in enumerate(prompts):
        for ts, sender, session_id in sorted(writers.get(i, ()), key=lambda w: w[:2], reverse=True):
            if (sender, opening) not in operators and _turn_running(conn, sender, row["ts"]):
                typed_by = {"file_id": sender, "session_id": session_id, "at": ts}
                _mark(conn, touched, row["id"], row["file_id"], row["turn_idx"], {"typed_by": typed_by, "match": "written"})
                marked += 1
                break
        else:
            operators.add((row["file_id"], opening))
    return marked


def mark_relayed_prompts(conn: sqlite3.Connection) -> int:
    touched = _revert_marks(conn)
    calls = conn.execute(
        "SELECT c.file_id, c.ts, c.summary, s.session_id FROM tool_calls c JOIN sessions s ON s.file_id = c.file_id "
        "WHERE c.tool IN ('Bash', 'shell') AND c.ts IS NOT NULL AND (" + " OR ".join("c.summary LIKE ?" for _ in TYPING) + ")",
        [f"%{word}%" for word in TYPING],
    ).fetchall()
    marked = 0
    for file_id, ts, summary, session_id in calls:
        candidates = conn.execute(
            "SELECT id, file_id, ts, text, turn_idx FROM events WHERE actor = 'human' AND kind IN ('prompt', 'command') "
            "AND file_id != ? AND ts BETWEEN ? AND ? ORDER BY ts",
            (file_id, ts, ts + WINDOW_SECONDS),
        ).fetchall()
        if not candidates:
            continue
        typed = _norm(summary)
        hits = [c for c in candidates if len(_norm(c["text"])) >= 8 and _norm(c["text"])[:MATCH_CHARS] in typed]
        match = "text"
        if not hits:
            match = "time"
            nearest = candidates[0]
            # A pasted image is a clipboard act at a keyboard; send-keys cannot type one.
            pasted = IMAGE_MARK in (nearest["text"] or "")
            hits = [nearest] if nearest["ts"] - ts <= NEAREST_SECONDS and not pasted else []
        for hit in hits:
            data = {"typed_by": {"file_id": file_id, "session_id": session_id, "at": ts}, "match": match}
            _mark(conn, touched, hit["id"], hit["file_id"], hit["turn_idx"], data)
            marked += 1
    marked += _mark_rack_typed(conn, touched)
    marked += _mark_written(conn, touched)
    for file_id in touched:
        conn.execute(
            "UPDATE sessions SET "
            "human_events = (SELECT COUNT(*) FROM events WHERE file_id = ? AND actor = 'human'), "
            "human_turns = (SELECT COUNT(*) FROM turns WHERE file_id = ? AND origin IN ('human', 'command')) "
            "WHERE file_id = ?",
            (file_id, file_id, file_id),
        )
    return marked
