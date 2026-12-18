"""The operator's checklist. Only a final FOR YOU block opens tasks. A tick records work the
operator did, so it never answers a decision, types into a pane or changes an agent's own plan.

One open copy per conversation and normalized line. Remember the last turn that asked too, so
a repeated Stop after a tick cannot resurrect it. A fresh request after completion counts again.
The canvas fetches the list only when the snapshot revision changes, including at local midnight.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
from collections.abc import Callable

from tldrack.checklists import BOX, clean_text
from tldrack.rack_db import RackDb

HINT = "If only the operator can do something, end your reply with '### FOR YOU' and one '- [ ] action' line per required task. Omit optional suggestions."
HEADING = re.compile(r"(?:#{1,6} +)?(?:\*\*)?FOR YOU:?(?:\*\*)?:?", re.IGNORECASE)
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
MAX_TASKS = 32
MAX_TEXT = 1000


def parse_tasks(reply: str) -> tuple[str, list[str]]:
    """Read only a trailing checklist. Skip examples, quotes, ordinary lists and checked boxes."""
    if "[ ]" not in reply:
        return "", []
    lines = reply.splitlines()
    start = None
    fence = ""
    tasks: list[str] = []
    for index, line in enumerate(lines):
        if fence:
            if line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                fence = ""
        elif match := FENCE.match(line):
            fence = match[1]
            start = None
        elif HEADING.fullmatch(line.rstrip()):
            start = index
            tasks = []
        elif start is not None and line.strip():
            box = BOX.fullmatch(line)
            if not box or box[1] not in " xX":
                start = None
            elif box[1] == " " and len(tasks) < MAX_TASKS:
                text = clean_text(box[2])
                if 0 < len(text) <= MAX_TEXT:
                    tasks.append(text)
    if start is None or not tasks:
        return "", []
    return "\n".join(lines[:start]).strip()[-600:], tasks


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class OperatorTasks:
    def __init__(self, db: RackDb, clock: Callable[[], float] = time.time):
        self.db = db
        self.clock = clock
        self._revision = secrets.token_hex(8)
        self._lock = threading.Lock()
        self._briefed: dict[str, str] = {}

    def hint(self, session: str, conversation: str) -> str | None:
        with self._lock:
            if self._briefed.get(session) == conversation:
                return None
            self._briefed[session] = conversation
            return HINT

    def forget_hint(self, session: str) -> None:
        with self._lock:
            self._briefed.pop(session, None)

    def revision(self) -> str:
        return self._revision + time.strftime("%Y%m%d", time.localtime(self.clock()))

    def capture(self, session: str, conversation: str, turn: str, reply: str, lineage: Callable[[], str | None]) -> bool:
        context, tasks = parse_tasks(reply)
        if not tasks:
            return False
        owner = lineage()
        scope = digest(f"{owner or session}\n{conversation}")
        source = digest(turn or reply)
        now = self.clock()
        changed = False
        with self.db.write() as conn:
            for text in tasks:
                mark = digest(text.casefold())
                current = conn.execute(
                    "SELECT id, turn, done FROM operator_tasks WHERE scope=? AND mark=? ORDER BY id DESC LIMIT 1",
                    (scope, mark),
                ).fetchone()
                if current and current["turn"] == source:
                    continue
                if current and current["done"] is None:
                    conn.execute("UPDATE operator_tasks SET turn=? WHERE id=?", (source, current["id"]))
                    continue
                conn.execute(
                    "INSERT INTO operator_tasks (scope, mark, turn, session, lineage, text, context, asked) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (scope, mark, source, session, owner, text, context, now),
                )
                changed = True
        if changed:
            self._revision = secrets.token_hex(8)
        return changed

    def set_done(self, items: int | list[int], done: bool) -> bool:
        """Tick or undo one task, or a session's whole list in one write.

        The page sends the ids it shows, so a task that arrived after its last read stays open.
        A later request supersedes a completed copy. Undo must never make two copies open.
        """
        changed = 0
        with self.db.write() as conn:
            for item in [items] if isinstance(items, int) else items:
                if done:
                    changed += conn.execute(
                        "UPDATE operator_tasks SET done=? WHERE id=? AND done IS NULL", (self.clock(), item)
                    ).rowcount
                else:
                    changed += conn.execute(
                        "UPDATE operator_tasks SET done=NULL WHERE id=? AND done IS NOT NULL AND NOT EXISTS "
                        "(SELECT 1 FROM operator_tasks newer WHERE newer.scope=operator_tasks.scope "
                        "AND newer.mark=operator_tasks.mark AND newer.id > operator_tasks.id)",
                        (item,),
                    ).rowcount
        if changed:
            self._revision = secrets.token_hex(8)
        return bool(changed)

    def view(self) -> dict:
        today = time.localtime(self.clock())
        midnight = time.mktime((*today[:3], 0, 0, 0, 0, 0, -1))
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT id, session, lineage, text, context, asked, done FROM operator_tasks "
                "WHERE done IS NULL OR done >= ? ORDER BY asked DESC, id",
                (midnight,),
            ).fetchall()
        return {"items": [dict(row) for row in rows], "requested": sum(row["asked"] >= midnight for row in rows)}
