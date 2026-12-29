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
  here by `plan_doc.view` so the page draws without redoing the plan's arithmetic.
- `GET /plan/page?plan=<key>`: the pushed page, served sandboxed (`PAGE_POLICY`). It is a document an
  agent wrote, so it gets an opaque origin, no network and no way to call this bridge, whatever its
  script does. The same reasoning as the artifact viewer's (`plugins/agent-canvas`), one layer down:
  here the response header carries the sandbox, so a new tab is confined exactly as a frame is.
- which plan a session follows (`plan_of_follower`), and which plan a path means (`plan_for_path`,
  which also answers the file an import read, so a LEAD run started on the old Markdown follows the
  plan that replaced it).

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
import threading
import time
from collections.abc import Callable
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
        self._plans: dict[str, dict] = self._load()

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

    def _forget(self, key: str) -> None:
        self._plans.pop(key, None)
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
        with self._lock:
            held = self._plans.get(key) or {}
            followers = list(held.get("followers") or [])
            if follower is not None and LINEAGE.fullmatch(follower):
                for other in self._plans.values():  # a session follows one plan: the one it last pushed
                    if follower in other["followers"]:
                        other["followers"].remove(follower)
                followers = [*(item for item in followers if item != follower), follower][-MAX_FOLLOWERS:]
            self._plans[key] = {
                "path": path,
                "directory": directory,
                "synced_at": self._clock(),
                "followers": followers,
                "completed_at": held.get("completed_at"),
                "plan": plan_doc.canonical(plan),
            }
            if page is not None:
                atomic_write(self._page_file(key), page, "the plan page")
            self._prune()
            self._save()
            return self._row(key)

    def forget(self, key: object) -> bool:
        """Drop one plan from the mirror: the operator's FORGET on the PLANS page. The plan file is not
        touched, and the next `tldrack plan` verb on it puts it back. False when there was none."""
        if not isinstance(key, str) or not KEY.fullmatch(key):
            return False
        with self._lock:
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
        with self._lock:
            row = self._plans.get(key)
            if row is None:
                return None
            if completed != (row["completed_at"] is not None):
                row["completed_at"] = self._clock() if completed else None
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

    def view(self) -> dict:
        """`GET /plans`: every mirrored plan, the newest push first."""
        with self._lock:
            keys = sorted(self._plans, key=lambda key: self._plans[key]["synced_at"], reverse=True)
            return {"plans": [self._row(key) for key in keys]}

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
