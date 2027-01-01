"""Fakes for the LEAD tests: a bridge with no tmux, a worktree plugin with no git, a git with no repo.

Imported by tests/test_lead_*.py (pytest puts this directory on sys.path). Each fake keeps only the
behaviour the service reads, so a test states the world it needs in a few lines.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path


from tldrack.inbox import Inbox
from tldrack.lead.keys import LEAD_VERBS as KEYED_VERBS
from tldrack.lead.keys import LeadKeys, read_key
from tldrack.lead.runs import LeadRuns
from tldrack.lead.service import Bridge, LeadService
from tldrack.pane_typist import PaneTypist
from tldrack.rack_db import RackDb
from tldrack.session_names import SessionNameStore
from tldrack.session_topics import title_label

H1 = "a" * 40
H2 = "b" * 40
MAIN = "c" * 40
CLAUDE_BOX = "────────────────\n❯  \n────────────────\n"


class Clock:
    """The wall clock a test moves. `monotonic` moves with it, except over `slept`: the seconds the machine spent
    asleep, which `time.monotonic` does not count on macOS (lead/stall.py `slept`)."""

    def __init__(self, now: float = 1_900_000_000.0) -> None:
        self.now = now
        self.slept = 0.0

    def __call__(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.now - self.slept

    def sleep(self, seconds: float) -> None:
        """The machine sleeps: the wall clock moves, the monotonic clock does not."""
        self.now += seconds
        self.slept += seconds


class FakeWorktree:
    """`repos` is what `/repos` lists (None: a plugin from before it, which 404s the route); `calls` is every
    call as `(method, path, repo)`, the `repo` the router would have read (query for GET, body for POST)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.group: dict | None = None
        self.trees: dict[str, dict] = {}
        self.creates: list[dict] = []
        self.reports: list[dict] = []
        self.launch_models = True
        #: The status a `withdraw` fails with.
        self.withdraw_fault: int | None = None
        self.repos: list[dict] | None = [repo_row("repo-1", "/repo", default=True)]
        self.calls: list[tuple[str, str, str | None]] = []

    def worker(self, branch: str) -> dict:
        return next(w for w in self.group["workers"] if w["branch"] == branch)

    def handle_get(self, path, query):
        self.calls.append(("GET", path, (query.get("repo") or [None])[0]))
        if path == "/repos":
            return (404, {}) if self.repos is None else (200, {"repos": self.repos, "default": self.repos[0]["key"]})
        if path == "/groups":
            return 200, {"groups": [self.group] if self.group else []}
        if path == "/state":
            return 200, {
                "worktrees": list(self.trees.values()),
                "capabilities": {
                    "task_groups": True,
                    "task_group_modes": True,
                    "task_group_base": True,
                    "create_respawn": True,
                    "permission_modes": ["auto"],
                    "launch_models": self.launch_models,
                },
            }
        return 404, {}

    def handle_post(self, path, query, body):
        self.calls.append(("POST", path, body.get("repo")))
        if path == "/group-create":
            self.group = {"id": str(uuid.uuid4()), "workers": [], **{k: body[k] for k in ("membership", "release", "base")}}
            return 200, {"group": self.group}
        if path == "/group-join":
            assert body.get("start_sha"), "a worker branch names the commit it was cut from"
            self.group["workers"].append(
                {
                    "branch": body["branch"],
                    "stage": "queued",
                    "note": "",
                    "head": None,
                    "pr_url": None,
                    "ci": None,
                    "pr_state": None,
                    "pr_head": None,
                    "start_sha": body["start_sha"],
                }
            )
            return 200, {"group": self.group}
        if path == "/group-report":
            self.reports.append(body)
            worker = self.worker(body["branch"])
            worker["stage"] = body["stage"]
            if body["stage"] == "ready":
                worker["head"] = body["head"]
            return 200, {"group": self.group}
        if path == "/group-control":
            if body["action"] == "withdraw":
                if self.withdraw_fault:
                    return self.withdraw_fault, {"error": "the store is locked"}
                member = next((w for w in self.group["workers"] if w["branch"] == body["branch"]), None)
                if member is None:
                    return 400, {"error": "branch is not a member of this group"}
                member["withdrawn"] = True
                return 200, {"group": self.group}
            assert body["action"] == "base", "the other control the lead sends"
            taken = next((w for w in self.group["workers"] if w["pr_url"] and w["pr_state"] != "closed"), None)
            if taken is not None:
                return 409, {"error": f"{taken['branch']} already has {taken['pr_url']} on {self.group['base']}"}
            self.group["base"] = body["base"]
            return 200, {"group": self.group}
        if path == "/create":
            self.creates.append(body)
            branch = body["branch"]
            path_ = self.root / branch.replace("/", "-")
            path_.mkdir(parents=True, exist_ok=True)
            self.trees[branch] = {"branch": branch, "path": str(path_)}
            return 202, {"status": "creating", "session": "wt-" + branch.replace("/", "-"), "branch": branch}
        return 404, {}


def repo_row(key: str, path: str, *, default: bool = False, label: str | None = None) -> dict:
    """One `/repos` row, the fields the service reads."""
    return {"key": key, "label": label or key, "path": path, "worktree_root": f"/trees/{key}", "default": default}


class FakeGit:
    """`clean`, the remote `tips` per branch, the `heads` per tree and which commits contain which. `mains` is
    origin/main per repository root (`git -C <root>`), MAIN for any other; `calls` is every argv."""

    def __init__(self) -> None:
        self.mains: dict[str, str] = {}
        self.calls: list[list[str]] = []
        self.clean = True
        self.tips: dict[str, str] = {}
        self.head = H1
        self.ancestry: set[tuple[str, str]] = set()
        self.fail_status = False
        #: What `status --porcelain=v2 -z` lists while the tree is dirty (close.py `dirty_paths`).
        self.status_v2 = f"1 .M N... 100644 100644 100644 {H1} {H1} x.py\0"

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(list(argv))
        args = argv[3:] if argv[:2] == ["git", "-C"] else argv[1:]
        if args[:3] == ["--no-optional-locks", "status", "--porcelain=v2"]:
            return (1, "") if self.fail_status else (0, "" if self.clean else self.status_v2)
        if args[:3] == ["--no-optional-locks", "status", "--porcelain"]:
            return (1, "") if self.fail_status else (0, "" if self.clean else " M x.py")
        if args[:1] == ["ls-remote"]:
            branch = args[2].removeprefix("refs/heads/")
            tip = self.tips.get(branch)
            return 0, f"{tip}\trefs/heads/{branch}" if tip else ""
        if args[:1] == ["cat-file"]:
            return 0, ""
        if args[:2] == ["rev-parse", "HEAD"]:
            return 0, self.head
        if args[:2] == ["merge-base", "--is-ancestor"]:
            older, newer = args[2], args[3]
            return (0, "") if older == newer or (older, newer) in self.ancestry else (1, "")
        if args[:2] == ["rev-parse", "refs/remotes/origin/main"]:
            return 0, self.mains.get(argv[2], MAIN) if argv[:2] == ["git", "-C"] else MAIN
        return 0, ""


class FakeGh:
    """GitHub as `lead merge` reads it (lead/merge.py): one PR, the repository's allowed methods and its merged
    history, with no network. `calls` is every argv; `refuse_merge` makes `gh pr merge` fail with that text.
    `history_checks`: each merged PR of `history` carried a check; `list_error` makes `gh pr list` fail."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.pr: dict = {}
        self.allowed = {"mergeCommitAllowed": True, "squashMergeAllowed": True, "rebaseMergeAllowed": True}
        self.history: list[str] = []
        self.history_checks = True
        self.list_error: str | None = None
        self.refuse_merge: str | None = None

    def open_pr(self, branch: str, head: str = H1, *, base: str = "main", number: int = 7, checks=None) -> dict:
        self.pr = {
            "number": number,
            "url": f"https://github.com/o/r/pull/{number}",
            "state": "OPEN",
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "headRefName": branch,
            "headRefOid": head,
            "baseRefName": base,
            "statusCheckRollup": [{"name": "ci-ok", "status": "COMPLETED", "conclusion": "SUCCESS"}]
            if checks is None
            else checks,
        }
        return self.pr

    def merges(self) -> list[list[str]]:
        return [argv for argv in self.calls if argv[1:3] == ["pr", "merge"]]

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(list(argv))
        verb = argv[1:3]
        if verb == ["pr", "view"]:
            fields = argv[argv.index("--json") + 1]
            if fields == "state,mergeCommit":
                commit = {"oid": "d" * 40} if self.pr.get("state") == "MERGED" else None
                return 0, json.dumps({"state": self.pr.get("state"), "mergeCommit": commit})
            return (0, json.dumps(self.pr)) if self.pr else (1, "no pull requests found")
        if verb == ["repo", "view"]:
            return 0, json.dumps(self.allowed)
        if verb == ["pr", "list"]:
            if self.list_error:
                return 1, self.list_error
            rollup = [{"name": "ci-ok", "status": "COMPLETED", "conclusion": "SUCCESS"}] if self.history_checks else []
            return 0, json.dumps([{"mergeCommit": {"oid": oid}, "statusCheckRollup": rollup} for oid in self.history])
        if verb == ["pr", "merge"]:
            if self.refuse_merge:
                return 1, self.refuse_merge
            self.pr["state"] = "MERGED"
            return 0, ""
        return 1, f"unknown gh call {argv}"


class FakeBridge:
    def __init__(self, root: Path) -> None:
        self.rows: list[dict] = []
        self.spawned: list[dict] = []
        self.killed: list[str] = []
        self.typed: list[tuple[str, str]] = []
        self.panes: dict[str, str] = {}
        self.enters: list[str] = []  # every Enter the service pressed itself (`lead nudge`)
        self.pane_after_enter: dict[str, str] = {}  # what a session's pane shows once an Enter lands
        self.closings: dict[str, str | None] = {}  # a session's last reply; unset: "closing words of <session>"
        self.worktree = FakeWorktree(root / "trees")
        self.git = FakeGit()
        self.gh = FakeGh()
        self.pushes: list[tuple[str, str]] = []
        # The operator's page channel (lead/stall.py): every try, and what each answers, oldest first; with none
        # left, `page_default`. `(False, "unconfigured")` is a bridge with no phone pushes set up.
        self.pages: list[tuple[str, str]] = []
        self.page_answers: list[tuple[bool, str]] = []
        self.page_default: tuple[bool, str] = (True, "sent")
        self.names = SessionNameStore(root / "names.json")
        # Per session, the conversation it runs: what its hooks would report (session_records.py), and what
        # `$CLAUDE_CODE_SESSION_ID` says inside it. A launch names it; a test may move it (a host move).
        self.conversations: dict[str, str] = {}
        # conversation → (session, pane id): the parks Claude's index would show (`park`).
        self.parked: dict[str, tuple[str, str]] = {}
        self.summaries = [
            {"id": "a", "kind": "claude", "cli_found": True, "usage": None},
            {"id": "b", "kind": "claude", "cli_found": True, "usage": None},
            {"id": "codex", "kind": "codex", "cli_found": True, "usage": None},
        ]

    def row(self, session: str, identity: str, *, parent: str | None = None, state: str = "free", profile: str = "a") -> dict:
        lineage = {"id": identity, **({"parent_id": parent} if parent else {})}
        existing = next((r for r in self.rows if r["session"] == session), None)
        if existing is not None:
            self.rows.remove(existing)
        row = {"session": session, "live": True, "state": state, "lineage": lineage, "profile": profile}
        self.rows.append(row)
        self.panes.setdefault(session, CLAUDE_BOX)
        return row

    def drop(self, session: str) -> None:
        self.rows = [r for r in self.rows if r["session"] != session]

    def park(self, session: str) -> str:
        """Claude moves `session`'s conversation into its background host: a NEW conversation id, in a shell with
        no pane, which Claude's index ties to that session's pane (agent_index.py § A PARKED CONVERSATION)."""
        conversation = str(uuid.uuid4())
        self.parked[conversation] = (session, f"%{session}")
        return conversation

    def spawn(self, name, profile, prompt, lineage, conversation=None, **models):
        """`models`: the `model` / `subagent_model` a launch named, stamped on the row as tmux would.
        `conversation`: the `--session-id` a LEAD launch starts Claude with."""
        self.spawned.append({"name": name, "profile": profile, "prompt": prompt, "lineage": lineage, **models})
        if conversation is not None:
            self.conversations[name] = conversation
        row = self.row(name, lineage["id"], parent=lineage.get("parent_id"), profile=profile)
        row.update(
            {
                stamp: models[key]
                for key, stamp in (("model", "launch_model"), ("subagent_model", "subagent_model"))
                if key in models
            }
        )
        return 201, {"ok": True, "session": name}

    def kill(self, session):
        self.killed.append(session)
        self.drop(session)
        return 200, {"ok": True, "killed": True}

    def label_lead(self, session, title):
        """main.py's `label_from_title`, with every other row's label taken."""
        live = {r["session"] for r in self.rows}
        taken = [label for name, label in self.names.get_all().items() if name != session and name in live]
        label = title_label(title, taken)
        return label if label and self.names.title(session, label) else None

    def bridge(self) -> Bridge:
        kinds = {s["id"]: s["kind"] for s in self.summaries}
        return Bridge(
            rows=lambda: list(self.rows),
            summaries=lambda: self.summaries,
            ranked=lambda: ["b", "a", "codex"],
            kind_of=lambda p: kinds.get(p),
            prepare_lineage=lambda: {"id": str(uuid.uuid4())},
            spawn=self.spawn,
            kill=self.kill,
            restamp=self._restamp,
            worktree=lambda: self.worktree,
            closing=lambda s: self.closings.get(s, f"closing words of {s}"),
            notify=lambda t, b: self.pushes.append((t, b)),
            page=self.page,
            git=self.git,
            gh=self.gh,
            start_dir="/repo",
            label_lead=self.label_lead,
            capture=lambda s: self.panes.get(s),
            press_enter=self.press_enter,
            sleep=lambda seconds: None,
            parked_pane=lambda conversation: self.parked.get(conversation),
        )

    def page(self, title, body):
        self.pages.append((title, body))
        return self.page_answers.pop(0) if self.page_answers else self.page_default

    def press_enter(self, session):
        self.enters.append(session)
        if session in self.pane_after_enter:
            self.panes[session] = self.pane_after_enter.pop(session)
        return True

    def _restamp(self, session, stamp):
        row = next(r for r in self.rows if r["session"] == session)
        row["lineage"] = dict(stamp)
        return True


class OpenGate:
    def refusal(self, profile_id):
        return None


#: `CliService.handle`'s default: send what `tldrack lead` would send from that session.
AS_CLI = object()


class CliService(LeadService):
    """The service as `tldrack lead` reaches it from inside `caller`'s pane. A call carries, for a LEAD verb, the
    key the CLI would find there: the file of that session's conversation (lead/keys.py `read_key`, as lead/cli.py
    reads it), and the pane main.py would resolve (`%<session>`). So every test exercises the key's delivery, and
    a test that says `key=None` makes a pane-name-only claim."""

    fake: FakeBridge

    def handle(self, verb, payload, caller, key=AS_CLI, pane=AS_CLI):
        if key is AS_CLI:
            key = self.key_in(caller) if verb in KEYED_VERBS else None
        if pane is AS_CLI:
            pane = (f"%{caller}", caller) if caller else None
        return super().handle(verb, payload, caller, key, pane)

    def key_in(self, session: str | None) -> str | None:
        """The key a `tldrack lead` call inside `session` would carry, or None."""
        return read_key(self.keys.directory, self.fake.conversations.get(session or ""))


def build(
    tmp_path: Path, clock: Clock | None = None, models=None, *, fake: FakeBridge | None = None, db: RackDb | None = None
) -> tuple[CliService, FakeBridge, Clock]:
    """A bridge's LEAD service. `fake` and `db`: the world and the file an earlier bridge left, for one that starts again."""
    clock = clock or Clock()
    fake = fake or FakeBridge(tmp_path)
    db = db or RackDb(tmp_path / "rack.sqlite")
    typist = PaneTypist(
        db, capture=lambda s: fake.panes.get(s), clock=clock, send=lambda s, cli, text: fake.typed.append((s, text))
    )
    service = CliService(
        runs=LeadRuns(db, clock=clock),
        inbox=Inbox(db, clock=clock),
        typist=typist,
        gate=OpenGate(),
        bridge=fake.bridge(),
        run_root=tmp_path / "runs",
        routing_table=dict,
        clock=clock,
        models=models,
        keys=LeadKeys(db, tmp_path / "lead-keys", clock=clock),
        monotonic=clock.monotonic,
    )
    service.fake = fake
    return service, fake, clock


def ok(result):
    status, body = result
    assert status < 400, body
    return body


def launch_and_start(service: LeadService, fake: FakeBridge, steps=("S1", "S2", "S3"), parallel=3, **pair) -> tuple[str, str]:
    """A launched lead with a run of independent ship steps; `pair` is the launch's own model keys.
    Returns (lead session, run id)."""
    lead = ok(service.handle("launch", {"profile": "auto", **pair}, None))["session"]
    run_id = ok(service.handle("start", {"title": "T", "plan_text": "# plan", "parallel": parallel}, lead))["run"]
    ok(service.handle("step", {"steps": [{"id": s, "title": f"step {s}", "brief": "do it"} for s in steps]}, lead))
    return lead, run_id


def worker_appears(service: LeadService, fake: FakeBridge, lead: str, step_id: str, run_id: str) -> str:
    """The worker session the worktree plugin would have started, live and parented to the lead."""
    step = service.runs.step(run_id, step_id)
    lead_identity = service.runs.run(run_id)["lead_identity"]
    fake.row(step["worker_session"], str(uuid.uuid4()), parent=lead_identity)
    service.tick()
    return step["worker_session"]


def publish(fake: FakeBridge, branch: str, head: str = H1, ci: str = "passing") -> None:
    worker = fake.worktree.worker(branch)
    worker.update(
        stage="ready", head=head, pr_url="https://github.com/o/r/pull/7", ci=ci, ci_head=head, pr_head=head, pr_state="open"
    )
    fake.git.tips[branch] = head
