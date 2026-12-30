"""The rack's copy of each plan: the last one the CLI pushed, and who follows it.

A plan is a file (`plan_doc.py` owns what one is, and why the file owns its state). The bridge never
opens that file: a path an agent named is not something this process reads. Instead `tldrack plan`
is the plan's only writer, and after every write it pushes the plan and its page here
(`POST /plan`). So this store is a mirror, kept in the state directory: the next `tldrack plan` verb,
or `tldrack plan sync`, puts a lost plan back. Only the operator's mark below is not in the file.

It is also the rack's LIST of plans (the PLANS page), so nothing here ages out: a plan finished months
ago is still a document the operator wants to find. A plan leaves when the operator forgets it
(`forget`, which never touches the file) or when the cap pushes the least recently pushed one out.

WHOSE PLAN. Each row names its `directory`: the main checkout that holds the plan, also for one pushed from
a linked worktree, so one repository's plans are one group on the page. No checkout: the folder the file is
in. It is worked out from git's own files (`checkouts.py`), never from the plan's, when the plan is pushed,
and kept: a worktree removed since then does not move its plan to another group.

MARKED COMPLETE. The operator can call a plan complete whatever its steps say (`set_completed`): the rest
was done elsewhere, or is no longer wanted. It is kept here as `completed_at`, beside the plan and never in
it, because the bridge does not write plan files and a step's state is a claim about work with its proof. So
no step is ticked, a later push keeps the mark, and only the operator's REOPEN (or a forget) clears it.

What it answers:

- `GET /plans`: every mirrored plan with `view`, each step's wave and status and the counts, computed
  here by `plan_doc.view` so the page draws without redoing the plan's arithmetic. Two smaller answers are
  asked for by a parameter (below).
- `GET /plan/page?plan=<key>`: the pushed page, served sandboxed (`PAGE_POLICY`). It is a document an
  agent wrote, so it gets an opaque origin, no network and no way to call this bridge, whatever its
  script does. The same reasoning as the artifact viewer's (`plugins/agent-canvas`), one layer down:
  here the response header carries the sandbox, so a new tab is confined exactly as a frame is.
- which plan a session follows (`plan_of_follower`), and which plan a path means (`plan_for_path`,
  which also answers the file an import read, so a LEAD run started on the old Markdown follows the
  plan that replaced it).

THE SMALLER ANSWERS (`answer`). Every plan whole is megabytes on a rack with a library of them, and pages poll it.
So a page may ask for less, and the plain `GET /plans` stays what it was for one that does not:

- `?list=1`: one light row per plan (`_summary`), with what a list draws, groups, searches and joins by, and no step;
- `?key=<key>`: that plan's whole row. `plan: null` when the mirror has none: a 404 is only ever an older bridge;
- `?known=<revision>`, with any of the three: `unchanged: true` and no plan, when nothing moved since the answer that
  carried that `revision`. Nothing is built for it.

`format` names the two new shapes. An older bridge ignores a parameter it does not know and sends every plan whole, with no
`format`, and so does this one for a version of the list it does not write: that is how a page tells. The wire:
`schemas/src/plan.ts`; the page's half: `ui/src/agent-rack/plan-reads.ts`.

WHAT A REVISION IS. Each row gets a new random mark in every write that changes it (`_touch`): a push, the operator's mark,
a follower that left for another plan. A row's revision is that mark and whether its page is on disk; the revision of all is
a hash of this bridge's own random mark (`_life`) and the rows' revisions, so a forgotten plan moves it too, and an empty
mirror's is another one after a restart. The marks live in memory: no revision outlives the bridge that gave it or is another
bridge's. It is compared for being the same, never for being later, and it has moved by the time the write returns, so a page
that is told of the write and asks with the one it holds gets the change.
The page sends it back by itself, not the browser: these answers are `no-store`, because a plan's text and paths do not belong
in a browser's cache on disk (`revalidate.py` is for answers that may).

WHO IS TOLD. `watch` names one listener, called after each write that changed an answer, once the lock is free and the
revisions have moved. A write that failed halfway tells too: what is held in memory is what the pages are answered. One
change needs no write here: a page file that appears or goes by another hand (`has_page`). `look_for_pages` finds it, with
one listing of the directory, and `/snapshot` asks it before it counts, so also that change is told (events.py `ChangeHints`
owns why a count may miss none).

WHO FOLLOWS. A session follows the plan it last pushed. It is recorded by its lineage id, never its
name: a rename then needs no migration, and a new session under a reused name does not inherit a
plan. A session with no lineage stamp (one the rack did not start) is not recorded; its pushes still
land. A LEAD and its workers are tied to their plan through the run instead (`lead/plan_link.py`).

A session's own Markdown checklist (`tldrack plan sync TODO.md`) is not a plan and is not kept here: owned by
`checklists.py` — see the note there.

Everything pushed is checked again on arrival (`plan_doc.validate`, the size caps): the CLI is the
usual caller, never the only possible one.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from tldrack import checkouts, paths, plan_doc
from tldrack.atomic_store import atomic_write
from tldrack.lead.state_reuse import Once
from tldrack.plan_doc import PlanError

#: The mirror is also the rack's list of plans (the PLANS page), so it is sized as a library: a
#: finished plan stays findable until the operator forgets it (`forget`) or the cap pushes it out.
#: The pages read this many and no more (`schemas/src/plan.ts` `PLANS_MAX`), so the two move together.
MAX_PLANS = 200
MAX_FOLLOWERS = 64
#: The page as pushed. `plan_file.MAX_PAGE_BYTES` is the same number on the writing side.
MAX_PAGE_BYTES = 1024 * 1024
#: `POST /plan`: the page, the plan and JSON's escaping of both.
MAX_PLAN_BODY_BYTES = 3 * 1024 * 1024
KEY = re.compile(r"[0-9a-f]{16}")
LINEAGE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

#: The two smaller answers' `format` (module note), and the one version of the list written here, as `?list=` asks for it.
LIST_FORMAT = "tldrack-plan-list/1"
DETAIL_FORMAT = "tldrack-plan-detail/1"
LIST_VERSION = "1"

PAGE_POLICY = (
    "sandbox allow-scripts; default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "img-src data:; base-uri 'none'; form-action 'none'"
)


def resolve_plans_dir() -> Path:
    override = os.environ.get("TLDRACK_PLANS_DIR")
    return Path(override) if override else paths.state_dir() / "plans"


def plan_key(path: str) -> str:
    """A plan's key: a hash of its absolute path (`plan_file.plan_key` is the same on the CLI's side)."""
    return hashlib.sha256(path.encode()).hexdigest()[:16]


def directory_of(path: str) -> str:
    """The directory a plan belongs to (module note: whose plan)."""
    folder = os.path.dirname(path)
    root = checkouts.checkout_root(folder)
    if root is None:
        return folder
    tree = checkouts.linked_tree(root)
    return tree.main if tree is not None else root


def _moment(value: object) -> float | None:
    """Epoch seconds as stored, or None: an index from before the mark has no such key."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _resolver() -> Once[str, str]:
    """What file each path means on the disk now, resolved once for as long as the answer is wanted."""
    return Once(os.path.realpath)


class PlanLook:
    """`PlanStore.plan_for_path` for ONE request that asks it of many runs: each path is resolved on the disk once, and each
    answer kept, for as long as this object lives. Never keep one past its request: a link may move with no push to say so
    (lead/state_reuse.py owns the policy). It answers `key`, `path` and `plan` alone; the rest of a row is for who shows it."""

    def __init__(self, store: PlanStore) -> None:
        self._store = store
        self._real = _resolver()
        self._found: Once[str, dict | None] = Once(self._look)

    def _look(self, path: str) -> dict | None:
        with self._store._lock:
            key = self._store._key_for(path, self._real)
            if key is None:
                return None
            row = self._store._plans[key]
            return {"key": key, "path": row["path"], "plan": row["plan"]}

    def __call__(self, path: object) -> dict | None:
        return self._found(path) if isinstance(path, str) and path else None


class PlanStore:
    def __init__(self, root: Path | None = None, *, clock: Callable[[], float] = time.time) -> None:
        self._root = root if root is not None else resolve_plans_dir()
        self._clock = clock
        self._lock = threading.Lock()
        self._changed: Callable[[], None] = lambda: None
        #: A row or a page moved since the listener was last told. Read and written under the lock.
        self._moved = False
        self._plans: dict[str, dict] = self._load()
        self._life = secrets.token_hex(8)
        #: By key, for the rows held and no other: each row's mark, and its title and counts once a list asked for them.
        self._marks: dict[str, str] = {}
        self._headlines: dict[str, dict] = {}
        for key in self._plans:
            self._touch(key)
        #: The keys whose page file was there when somebody was last told.
        self._pages = self._pages_on_disk()
        self._moved = False

    # ── who is told ─────────────────────────────────────────────────────────

    def watch(self, changed: Callable[[], None]) -> None:
        self._changed = changed

    @contextmanager
    def _writing(self) -> Iterator[None]:
        """The lock for a write, and the listener told after it if anything moved (module note: who is told)."""
        moved = False
        try:
            with self._lock:
                try:
                    yield
                finally:
                    moved, self._moved = self._moved, False
        finally:
            if moved:
                self._changed()

    def _pages_on_disk(self) -> set[str]:
        """The held plans that have a page file."""
        try:
            names = set(os.listdir(self._root))
        except OSError:
            return set()
        return {key for key in self._plans if self._page_file(key).name in names}

    def look_for_pages(self) -> None:
        """Tell of a page file that another hand made or removed. During a write it leaves that to the next call: a snapshot
        never waits for the disk here."""
        if not self._lock.acquire(blocking=False):
            return
        try:
            found = self._pages_on_disk()
            moved, self._pages = found != self._pages, found
        finally:
            self._lock.release()
        if moved:
            self._changed()

    # ── the file ────────────────────────────────────────────────────────────

    def _index(self) -> Path:
        return self._root / "index.json"

    def _page_file(self, key: str) -> Path:
        return self._root / f"{key}.html"

    def _load(self) -> dict[str, dict]:
        """What survived the last run. A file this cannot read is dropped whole: the plans are on disk
        in their repositories, and the next push restores each."""
        try:
            raw = json.loads(self._index().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        rows = raw.get("plans") if isinstance(raw, dict) else None
        out: dict[str, dict] = {}
        for key, row in (rows if isinstance(rows, dict) else {}).items():
            if (
                isinstance(row, dict)
                and KEY.fullmatch(key)
                and isinstance(row.get("path"), str)
                and plan_key(row["path"]) == key
                and isinstance(row.get("synced_at"), (int, float))
                and not plan_doc.validate(row.get("plan"))
            ):
                followers = [item for item in row.get("followers") or [] if isinstance(item, str) and LINEAGE.fullmatch(item)]
                directory = row.get("directory")
                out[key] = {
                    "path": row["path"],
                    # An index from before the directory was kept has none: worked out once, here.
                    "directory": directory if isinstance(directory, str) and directory else directory_of(row["path"]),
                    "synced_at": row["synced_at"],
                    "followers": followers[:MAX_FOLLOWERS],
                    "completed_at": _moment(row.get("completed_at")),
                    "plan": row["plan"],
                }
        return out

    def _save(self) -> None:
        atomic_write(self._index(), json.dumps({"version": 1, "plans": self._plans}, ensure_ascii=False), "the plan mirror")

    def _touch(self, key: str) -> None:
        """The row at `key` is another one from here on: every write that changes a row calls this, under the lock."""
        self._marks[key] = secrets.token_hex(8)
        self._headlines.pop(key, None)
        self._moved = True

    def _forget(self, key: str) -> None:
        self._plans.pop(key, None)
        self._marks.pop(key, None)
        self._headlines.pop(key, None)
        self._pages.discard(key)
        self._moved = True
        try:
            self._page_file(key).unlink()
        except OSError:
            pass

    def _prune(self) -> None:
        for key in sorted(self._plans, key=lambda key: self._plans[key]["synced_at"])[: max(0, len(self._plans) - MAX_PLANS)]:
            self._forget(key)

    # ── writes ──────────────────────────────────────────────────────────────

    def put(self, path: object, plan: object, page: object = None, follower: str | None = None) -> dict:
        """Take a push. Refuses, with a sentence, anything that is not an absolute path, a valid plan and
        (when given) a page that fits. `follower` is the pushing session's lineage id."""
        if not isinstance(path, str) or not path or len(path) > 4096 or not os.path.isabs(path):
            raise PlanError("path must be the plan file's absolute path")
        problems = plan_doc.validate(plan)
        if problems:
            raise PlanError("not a valid plan: " + "; ".join(problems[:5]))
        assert isinstance(plan, dict)
        if len(plan_doc.dumps(plan).encode()) > plan_doc.MAX_PLAN_BYTES:
            raise PlanError(f"the plan is over {plan_doc.MAX_PLAN_BYTES // 1024} KiB")
        if page is not None and (not isinstance(page, str) or len(page.encode()) > MAX_PAGE_BYTES):
            raise PlanError(f"page must be text of at most {MAX_PAGE_BYTES // 1024} KiB")
        key = plan_key(path)
        directory = directory_of(path)
        with self._writing():
            held = self._plans.get(key) or {}
            followers = list(held.get("followers") or [])
            if follower is not None and LINEAGE.fullmatch(follower):
                for other_key, other in self._plans.items():  # a session follows one plan: the one it last pushed
                    if follower in other["followers"]:
                        other["followers"].remove(follower)
                        self._touch(other_key)
                followers = [*(item for item in followers if item != follower), follower][-MAX_FOLLOWERS:]
            self._plans[key] = {
                "path": path,
                "directory": directory,
                "synced_at": self._clock(),
                "followers": followers,
                "completed_at": held.get("completed_at"),
                "plan": plan_doc.canonical(plan),
            }
            self._touch(key)
            if page is not None:
                atomic_write(self._page_file(key), page, "the plan page")
                self._pages.add(key)
            self._prune()
            self._save()
            return self._row(key)

    def forget(self, key: object) -> bool:
        """Drop one plan from the mirror: the operator's FORGET on the PLANS page. The plan file is not
        touched, and the next `tldrack plan` verb on it puts it back. False when there was none."""
        if not isinstance(key, str) or not KEY.fullmatch(key):
            return False
        with self._writing():
            if key not in self._plans:
                return False
            self._forget(key)
            self._save()
            return True

    def set_completed(self, key: object, completed: bool) -> dict | None:
        """The operator marks a plan complete, or reopens it (module note: marked complete). The state asked
        for, never a toggle: a second press keeps the first one's time. None when there is no such plan."""
        if not isinstance(key, str) or not KEY.fullmatch(key):
            return None
        with self._writing():
            row = self._plans.get(key)
            if row is None:
                return None
            if completed != (row["completed_at"] is not None):
                row["completed_at"] = self._clock() if completed else None
                self._touch(key)
                self._save()
            return self._row(key)

    # ── reads ───────────────────────────────────────────────────────────────

    def _row(self, key: str) -> dict:
        row = self._plans[key]
        return {
            "key": key,
            "path": row["path"],
            "directory": row["directory"],
            "synced_at": row["synced_at"],
            "followers": list(row["followers"]),
            "has_page": self._page_file(key).is_file(),
            "completed_at": row["completed_at"],
            "plan": row["plan"],
            "view": plan_doc.view(row["plan"]),
        }

    def _newest_first(self) -> list[str]:
        return sorted(self._plans, key=lambda key: self._plans[key]["synced_at"], reverse=True)

    def view(self) -> dict:
        """Every mirrored plan whole, the newest push first."""
        with self._lock:
            return {"plans": [self._row(key) for key in self._newest_first()]}

    def _revision(self, key: str) -> str:
        return f"{self._marks[key]}{'p' if self._page_file(key).is_file() else ''}"

    def _summary(self, key: str, revision: str) -> dict:
        """A plan in a list: what is not here takes the plan itself (`?key=`)."""
        row = self._plans[key]
        headline = self._headlines.get(key)
        if headline is None:
            headline = {"title": row["plan"]["title"], "progress": plan_doc.progress(row["plan"])}
            self._headlines[key] = headline
        return {
            "key": key,
            "revision": revision,
            "path": row["path"],
            "directory": row["directory"],
            "synced_at": row["synced_at"],
            "followers": list(row["followers"]),
            "has_page": revision.endswith("p"),
            "completed_at": row["completed_at"],
            **headline,
        }

    def answer(self, *, version: str | None = None, key: str | None = None, known: str | None = None) -> dict:
        """`GET /plans` (module note: the smaller answers). `version` is `?list=`, `key` one plan, `known` the revision the
        page holds. The revision and the rows are read under one lock, so a push lands before both or after both."""
        with self._lock:
            if key is not None:
                held = key in self._plans
                revision = self._revision(key) if held else None
                told = {"format": DETAIL_FORMAT, "key": key, "revision": revision}
                if held and known == revision:
                    return {**told, "unchanged": True}
                return {**told, "plan": self._row(key) if held else None}
            revisions = {each: self._revision(each) for each in self._newest_first()}
            said = f"{self._life};" + "".join(f"{each}:{own};" for each, own in revisions.items())
            whole = hashlib.sha256(said.encode()).hexdigest()[:32]
            told = {"format": LIST_FORMAT} if version == LIST_VERSION else {}
            told["revision"] = whole
            if known == whole:
                return {**told, "unchanged": True}
            if version == LIST_VERSION:
                return {**told, "plans": [self._summary(each, own) for each, own in revisions.items()]}
            return {**told, "plans": [self._row(each) for each in revisions]}

    def get(self, key: object) -> dict | None:
        with self._lock:
            return self._row(key) if isinstance(key, str) and key in self._plans else None

    def page(self, key: object) -> str | None:
        """The page pushed for `key`, or None. `key` is checked by shape before it names a file."""
        if not isinstance(key, str) or not KEY.fullmatch(key):
            return None
        with self._lock:
            if key not in self._plans:
                return None
            try:
                return self._page_file(key).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return None

    def plan_for_path(self, path: object) -> dict | None:
        """The plan `path` means: the plan at that path, else the plan imported from it (module note)."""
        if not isinstance(path, str) or not path:
            return None
        with self._lock:
            key = self._key_for(path, _resolver())
            return self._row(key) if key is not None else None

    def look(self) -> PlanLook:
        """`plan_for_path` for one request that asks it many times."""
        return PlanLook(self)

    def _key_for(self, path: str, real: Callable[[str], str]) -> str | None:
        """The caller holds the lock. `real` resolves a path, so it is asked of the disk only when the words differ."""

        def same(other: str) -> bool:
            return other == path or real(other) == real(path)

        for key, row in self._plans.items():
            if same(row["path"]):
                return key
        sources = ((key, row["plan"].get("imported_from")) for key, row in self._plans.items())
        imported = [key for key, source in sources if source and same(source)]
        return max(imported, key=lambda key: self._plans[key]["synced_at"], default=None)

    def plan_of_follower(self, lineage_id: object) -> dict | None:
        if not isinstance(lineage_id, str):
            return None
        with self._lock:
            return next((self._row(key) for key, row in self._plans.items() if lineage_id in row["followers"]), None)
