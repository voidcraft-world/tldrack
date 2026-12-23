"""A session's own checklist: a Markdown file of `- [ ]` items, synced to the rack beside HTML plans.

WHY. A plan (`plan_doc.py`) is a LEAD-sized thing: phases, waves, steps a run delivers. Most sessions keep
something smaller, a list of what this one conversation still owes, and the operator wants the same `2/5` on
its row. So `tldrack plan sync TODO.md` reads the file IN THE CLI (`parse_markdown`, here, so the bridge
never opens a path an agent named: the rule `plans.py` states) and sends its items. The bridge keeps them in
`rack.sqlite` (`rack_db.py` V17), never in the plan mirror: a checklist is not a plan, has no page, and is
not on the PLANS page.

OWNED BY A LINEAGE. A checklist belongs to the session that synced it, by its lineage id
(`session_lineage.py`), never its name: a rename needs nothing, a reused name does not inherit one, and a
reopened session (which keeps its stamp) gets its list back. A session the rack did not start has no stamp
and cannot sync one. Who may write, and which checklist a verb means: `authorized` and `owner_for`.

  - The OWNER syncs and ticks.
  - A VERIFIED CHILD ticks: a session whose lineage chain, as the tmux stamps say, leads up to the owner.
    That is how a subagent session or a worktree helper marks the item it finished on its parent's list.
  - Anyone else is refused. The caller is read off its pane (`X-VC-Pane`) or a lead's key, never a name the
    body sent (`main.py` `_verified_lineage`).

STABLE ITEM IDS. An item's id is a hash of its text (`item_id`): reordering the file, or ticking a box,
keeps every id, and a reworded item is a new item. Two items with the same text are told apart by their
order (`c1a2b3c`, `c1a2b3c-2`).

THREE STATES, AND WHO WINS ON A RESYNC. `todo`, `working`, `done`; the file says them as `[ ]`, `[~]` (or
`[/]`) and `[x]`. A tick changes the store and not the file, so a resync must not undo a tick the file never
heard of. Each item keeps the state the file last said (`file_state`): when the file says the same again,
the store's state stands (a `working` item stays working, a child's tick stays ticked); when the file says
something new, the file wins. Items gone from the file go from the list.

THE ROW. `/snapshot` reads `summaries()`, a dict kept in memory and rewritten on every write, so polling
never queries the database. The row key is `plan: {done, total, current, title}` (the chip's wire,
`ui/src/engine/terminal/terminal-status-logic.ts` `parse_progress`); a LEAD's own progress wins where both
apply (`main.py`, beside `lead_service.row_fields`).

Cleanup is pressed, never scheduled: nothing here ages out on a timer. The table is capped
(`MAX_CHECKLISTS`), and a sync past the cap drops the least recently changed list, as the plan mirror does.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from collections.abc import Callable, Mapping

from tldrack.rack_db import RackDb

STATES = ("todo", "working", "done")
#: The Markdown box for each state, and what `parse_markdown` reads back. `[/]` is a common "in progress" too.
MARKS = {" ": "todo", "x": "done", "X": "done", "~": "working", "/": "working"}
WRITTEN_MARK = {"todo": " ", "working": "~", "done": "x"}

MAX_ITEMS = 200
MAX_TEXT = 200
MAX_TITLE = 120
MAX_SOURCE = 4096
MAX_CHECKLISTS = 500
#: `POST /checklist/sync`: every item at its longest, and JSON's escaping of them.
MAX_BODY_BYTES = 256 * 1024
#: How far `authorized` and `owner_for` walk up a lineage chain. Spawn chains are a handful deep.
MAX_DEPTH = 32

ITEM_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
LINEAGE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
BOX = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[(.)\]\s+(.*\S)\s*$")
HEADING = re.compile(r"^#\s+(.*\S)\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")


class ChecklistError(ValueError):
    """A refusal, as a sentence the CLI prints."""


# ── the file (the CLI's side) ───────────────────────────────────────────────


def clean_text(raw: str) -> str:
    """One line of item text: whitespace collapsed, control characters gone."""
    return " ".join(CONTROL.sub(" ", raw).split())


def item_id(text: str) -> str:
    """An item's stable id: a hash of its text, case and spacing ignored (module note)."""
    return "c" + hashlib.sha256(clean_text(text).casefold().encode()).hexdigest()[:7]


def parse_markdown(text: str, fallback_title: str) -> dict:
    """`{title, items: [{id, text, state}]}` from a Markdown checklist. The title is the first `# ` heading,
    else `fallback_title` (the file's name). A box inside a fenced code block is an example, not an item.
    Raises ChecklistError when there is no item, or more than the rack keeps."""
    title: str | None = None
    items: list[dict] = []
    seen: dict[str, int] = {}
    fenced = False
    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        if title is None and (heading := HEADING.match(line)):
            title = clean_text(heading.group(1))[:MAX_TITLE] or None
            continue
        box = BOX.match(line)
        if box is None or box.group(1) not in MARKS:
            continue
        body = clean_text(box.group(2))[:MAX_TEXT]
        if not body:
            continue
        base = item_id(body)
        seen[base] = seen.get(base, 0) + 1
        items.append({"id": base if seen[base] == 1 else f"{base}-{seen[base]}", "text": body, "state": MARKS[box.group(1)]})
    if not items:
        raise ChecklistError("no checklist items in it: write each one as `- [ ] what`, `- [~] what` (working) or `- [x] what`")
    if len(items) > MAX_ITEMS:
        raise ChecklistError(f"{len(items)} items: the rack keeps at most {MAX_ITEMS} on one checklist")
    return {"title": title or clean_text(fallback_title)[:MAX_TITLE] or "checklist", "items": items}


# ── the wire ────────────────────────────────────────────────────────────────


def _line(value: object, longest: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= longest and not CONTROL.search(value) and value == value.strip()


def validate_sync(body: object) -> list[str]:
    """Every problem with a sync body `{title, items, source?}`, as `field: what`. Empty when it is good.
    `schemas/src/plan.ts` `checklist_sync_schema` reads the same vectors (`checklist-vectors.json`)."""
    if not isinstance(body, dict):
        return ["body: must be an object"]
    problems = []
    if not _line(body.get("title"), MAX_TITLE):
        problems.append(f"title: one line of 1 to {MAX_TITLE} characters")
    source = body.get("source")
    if source is not None and not _line(source, MAX_SOURCE):
        problems.append(f"source: one line of at most {MAX_SOURCE} characters, or absent")
    items = body.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        return [*problems, f"items: a list of 1 to {MAX_ITEMS} items"]
    seen: set[str] = set()
    for index, item in enumerate(items):
        where = f"items[{index}]"
        if not isinstance(item, dict) or set(item) - {"id", "text", "state"}:
            problems.append(f"{where}: an object of id, text and state")
            continue
        if not isinstance(item.get("id"), str) or not ITEM_ID.fullmatch(item["id"]):
            problems.append(f"{where}.id: lowercase letters, digits and dashes, at most 32")
        elif item["id"] in seen:
            problems.append(f"{where}.id: {item['id']} is there twice")
        else:
            seen.add(item["id"])
        if not _line(item.get("text"), MAX_TEXT):
            problems.append(f"{where}.text: one line of 1 to {MAX_TEXT} characters")
        if item.get("state") not in STATES:
            problems.append(f"{where}.state: one of {', '.join(STATES)}")
    return problems


def progress(title: str, items: list[dict]) -> dict:
    """The row's `plan` value: `{done, total, current, title}`. `current` is the first working item, else
    the first one to do, else None."""
    current = next((item for item in items if item["state"] == "working"), None) or next(
        (item for item in items if item["state"] == "todo"), None
    )
    return {
        "done": sum(item["state"] == "done" for item in items),
        "total": len(items),
        "current": current["text"] if current else None,
        "title": title,
    }


# ── who may write ───────────────────────────────────────────────────────────


def ancestors(lineage: str, parents: Mapping[str, str | None]) -> list[str]:
    """`lineage`'s parent, grandparent, … as the live stamps say, nearest first, bounded and cycle-safe."""
    out: list[str] = []
    here = parents.get(lineage)
    while here and here not in out and here != lineage and len(out) < MAX_DEPTH:
        out.append(here)
        here = parents.get(here)
    return out


def authorized(caller: str | None, owner: str, parents: Mapping[str, str | None]) -> bool:
    """The owner, or a session descended from it (module note). `parents` maps each live lineage id to its
    parent's, read off the tmux stamps; a name never enters it."""
    return caller is not None and (caller == owner or owner in ancestors(caller, parents))


def owner_for(caller: str, parents: Mapping[str, str | None], has: Callable[[str], bool]) -> str | None:
    """Which checklist a caller's verb means when it names none: its own, else its nearest ancestor's."""
    return next((lineage for lineage in (caller, *ancestors(caller, parents)) if has(lineage)), None)


# ── the store (the bridge's side) ───────────────────────────────────────────


class ChecklistStore:
    """The checklists in `rack.sqlite` (`checklists`, `checklist_items`), and the row summaries in memory."""

    def __init__(self, db: RackDb, *, clock: Callable[[], float] = time.time) -> None:
        self._db = db
        self._clock = clock
        self._lock = threading.Lock()
        self._summaries: dict[str, dict] | None = None

    def _items(self, conn, owner: str) -> list[dict]:
        rows = conn.execute(
            "SELECT item_id, text, state, file_state, updated_at, updated_by FROM checklist_items WHERE lineage = ? ORDER BY ord",
            (owner,),
        ).fetchall()
        return [dict(row) for row in rows]

    def _load(self) -> dict[str, dict]:
        """Every summary, read once; after that each write keeps the dict current (module note)."""
        if self._summaries is None:
            with self._db.read() as conn:
                titles = {row["lineage"]: row["title"] for row in conn.execute("SELECT lineage, title FROM checklists")}
                items: dict[str, list[dict]] = {lineage: [] for lineage in titles}
                for row in conn.execute("SELECT lineage, text, state FROM checklist_items ORDER BY lineage, ord"):
                    items.setdefault(row["lineage"], []).append({"text": row["text"], "state": row["state"]})
            self._summaries = {lineage: progress(title, items[lineage]) for lineage, title in titles.items() if items[lineage]}
        return self._summaries

    def summaries(self) -> dict[str, dict]:
        """lineage id → the row's `plan` value. A copy: the snapshot pass may hold it while a write lands."""
        with self._lock:
            return {lineage: dict(summary) for lineage, summary in self._load().items()}

    def has(self, owner: str) -> bool:
        with self._lock:
            return owner in self._load()

    def sync(self, owner: object, session: object, body: object) -> dict:
        """Take a sync from the owner: the file's items, merged with what the store holds (module note)."""
        if not isinstance(owner, str) or not LINEAGE.fullmatch(owner):
            raise ChecklistError("this session has no lineage stamp (the rack did not start it), so it cannot own a checklist")
        problems = validate_sync(body)
        if problems:
            raise ChecklistError("not a checklist: " + "; ".join(problems[:5]))
        assert isinstance(body, dict)
        now = self._clock()
        with self._lock:
            self._load()
            with self._db.write() as conn:
                before = {item["item_id"]: item for item in self._items(conn, owner)}
                conn.execute("DELETE FROM checklist_items WHERE lineage = ?", (owner,))
                for order, item in enumerate(body["items"]):
                    prev = before.get(item["id"]) or {}
                    kept = prev.get("file_state") == item["state"]
                    conn.execute(
                        "INSERT INTO checklist_items (lineage, item_id, ord, text, state, file_state, updated_at, updated_by)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            owner,
                            item["id"],
                            order,
                            item["text"],
                            prev["state"] if kept else item["state"],
                            item["state"],
                            prev["updated_at"] if kept else now,
                            prev["updated_by"] if kept else owner,
                        ),
                    )
                conn.execute(
                    "INSERT INTO checklists (lineage, session, title, source, synced_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT(lineage) DO UPDATE SET session = excluded.session, title = excluded.title,"
                    " source = excluded.source, synced_at = excluded.synced_at, updated_at = excluded.updated_at",
                    (owner, session if isinstance(session, str) else None, body["title"], body.get("source"), now, now),
                )
                gone = [
                    row["lineage"]
                    for row in conn.execute(
                        "SELECT lineage FROM checklists ORDER BY updated_at DESC LIMIT -1 OFFSET ?", (MAX_CHECKLISTS,)
                    )
                ]
                for lineage in gone:
                    conn.execute("DELETE FROM checklist_items WHERE lineage = ?", (lineage,))
                    conn.execute("DELETE FROM checklists WHERE lineage = ?", (lineage,))
                view = self._written(conn, owner)
            for lineage in gone:
                self._load().pop(lineage, None)
            self._load()[owner] = view["progress"]
        return view

    def tick(self, owner: str, item: object, state: object, by: str) -> dict:
        """Set one item's state: by its id, or its 1-based place in the list. The caller is authorized already."""
        if state not in STATES:
            raise ChecklistError(f"state must be one of {', '.join(STATES)}")
        if not isinstance(item, str) or not item:
            raise ChecklistError("name the item: its id, or its number in the list")
        with self._lock:
            self._load()
            with self._db.write() as conn:
                items = self._items(conn, owner)
                if not items:
                    raise ChecklistError("no checklist to tick: `tldrack plan sync <file.md>` makes one")
                found = (
                    items[int(item) - 1]
                    if item.isdigit() and 1 <= int(item) <= len(items)
                    else next((row for row in items if row["item_id"] == item), None)
                )
                if found is None:
                    raise ChecklistError(f"no item {item} on this checklist: `tldrack plan checklist` lists them")
                now = self._clock()
                conn.execute(
                    "UPDATE checklist_items SET state = ?, updated_at = ?, updated_by = ? WHERE lineage = ? AND item_id = ?",
                    (state, now, by, owner, found["item_id"]),
                )
                conn.execute("UPDATE checklists SET updated_at = ? WHERE lineage = ?", (now, owner))
                view = self._written(conn, owner)
            self._load()[owner] = view["progress"]
        view["ticked"] = found["item_id"]
        return view

    def get(self, owner: str) -> dict | None:
        with self._db.read() as conn:
            return self._view(conn, owner)

    def oldest_item(self, owner: str) -> float | None:
        """When the item that has stood longest without a word was last synced or ticked; None with no checklist."""
        with self._db.read() as conn:
            return min((item["updated_at"] for item in self._items(conn, owner)), default=None)

    def _written(self, conn, owner: str) -> dict:
        """The view of a checklist this transaction just wrote, so it is there."""
        view = self._view(conn, owner)
        assert view is not None
        return view

    def _view(self, conn, owner: str) -> dict | None:
        head = conn.execute("SELECT * FROM checklists WHERE lineage = ?", (owner,)).fetchone()
        if head is None:
            return None
        items = [
            {"id": row["item_id"], "text": row["text"], "state": row["state"], "updated_by": row["updated_by"]}
            for row in self._items(conn, owner)
        ]
        return {
            "owner": owner,
            "session": head["session"],
            "title": head["title"],
            "source": head["source"],
            "synced_at": head["synced_at"],
            "updated_at": head["updated_at"],
            "items": items,
            "progress": progress(head["title"], items),
        }


def checklist_text(view: dict) -> str:
    """A view as the terminal reads it: one `[x] id  text` line per item, the count first."""
    count = view["progress"]
    lines = [f"{view['title']} — {count['done']}/{count['total']} done"]
    lines += [f"  [{WRITTEN_MARK[item['state']]}] {item['id']:<10} {item['text']}" for item in view["items"]]
    return "\n".join(lines)
