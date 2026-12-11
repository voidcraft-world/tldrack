"""Fakes for the LEAD tests: a bridge with no tmux, a worktree plugin with no git, a git with no repo.

Imported by tests/test_lead_*.py (pytest puts this directory on sys.path). Each fake keeps only the
behaviour the service reads, so a test states the world it needs in a few lines.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from tldrack.inbox import Inbox
from tldrack.lead import brief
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

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(list(argv))
        args = argv[3:] if argv[:2] == ["git", "-C"] else argv[1:]
        if args[:2] == ["status", "--porcelain"]:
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
        """`models`: the `model` / `subagent_model` a launch named, stamped on the row as tmux would. `conversation`:
        the `--session-id` a LEAD launch starts Claude with."""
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


def build(tmp_path: Path, clock: Clock | None = None, models=None) -> tuple[CliService, FakeBridge, Clock]:
    clock = clock or Clock()
    fake = FakeBridge(tmp_path)
    db = RackDb(tmp_path / "rack.sqlite")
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


def launch_and_start(service: LeadService, fake: FakeBridge, steps=("S1", "S2", "S3"), parallel=3) -> tuple[str, str]:
    """A launched lead with a run of independent ship steps. Returns (lead session, run id)."""
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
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


# ── a pane the typist drives through its own tmux path (lead plan "Keep a LEAD run moving overnight", 1.1) ──

LEAD_TITLE = "\x1b[38;5;244m────────────────\x1b[39m \x1b[38;5;244mlead\x1b[39m \x1b[38;5;244mrun\x1b[39m \x1b[38;5;244m─"
LEAD_RULE = "\x1b[38;5;244m────────────────"
TITLED_LEAD_BOX = f"{LEAD_TITLE}\n\x1b[39m❯\xa0\n{LEAD_RULE}\n"


class TitledLead:
    """The resumed lead's pane as 1.1 measured it, its name in the box's top rule. Keys land in the box; an Enter
    sends what the box holds, and the `UserPromptSubmit` hook that follows reaches the typist as main.py hands it
    on (`note_prompt`): at once, or kept in `hooks` while `hook_later` is set. `deaf` drops Enters (a TUI that
    never took one); `screen` set by a test replaces the box (a dialog, an operator's draft)."""

    def __init__(self, session: str) -> None:
        self.session = session
        self.note_prompt = None  # the live typist's, bound by `real_typist`
        self.draft = ""
        self.screen: str | None = None
        self.keys: list[str] = []
        self.enters = 0
        self.sent: list[str] = []
        self.hooks: list[str] = []
        self.hook_later = False
        self.deaf = False

    def run(self, argv: list[str]) -> bool:
        if argv[argv.index("-t") + 1] != f"={self.session}:":
            return True
        if "-l" in argv:
            self.keys.append(argv[-1])
            self.draft += argv[-1]
        elif argv[-1] == "Enter":
            self.enters += 1
            if self.screen is None and not self.deaf:
                self.take_enter()
        return True

    def take_enter(self) -> None:
        """The box's line is sent: by an Enter that lands now, or one the TUI was behind on."""
        if not self.draft:
            return
        prompt, self.draft = self.draft, ""
        self.sent.append(prompt)
        self.hooks.append(prompt)
        if not self.hook_later:
            self.deliver()

    def capture(self, session: str) -> str | None:
        if session != self.session:
            return None
        return self.screen if self.screen is not None else TITLED_LEAD_BOX.replace("❯\xa0", f"❯\xa0{self.draft}")

    def deliver(self) -> None:
        while self.hooks:
            self.note_prompt(self.session, self.hooks.pop(0))


def real_typist(service, clock, tui: TitledLead, logs: list[str]) -> None:
    """Swap the fakes' instant `send` for the typist's own tmux path, on the same rack.sqlite: what a bridge
    (or a bridge after a restart) runs."""
    service.typist = PaneTypist(
        service.runs.db, capture=tui.capture, run=tui.run, clock=clock, sleep=lambda _s: None, log=logs.append
    )
    tui.note_prompt = service.typist.note_prompt


# ── a long review note (lead/service.py § A LONG TELL IS A FILE) ─────────────────

#: A review note as a lead writes one: paragraphs, a list, a code block, several scripts, indentation, a
#: double space, and a last line with no line break after it. Exactly 3,000 characters.
_PARTS = (
    "Review of S7 — three findings, one blocker.\n\n",
    "1. `verb_tell` flattens the text:  two spaces become one.\n",
    "2. Ünïcödé survives: 日本語のメモ, русский текст, emoji 🚀✅, math ∑∫√.\n",
    "\t3. A tab-indented line stays tab-indented.\n\n",
    "```python\ndef f(x):\n    return x  # indentation is content\n```\n\n",
)
_HEAD = "".join(_PARTS)
_LAST = "FINAL LINE: merge only after the three fixes land — ✓ end."
NOTE = _HEAD + ("Filler paragraph, kept word for word. " * 200)[: 3000 - len(_HEAD) - len(_LAST) - 1] + "\n" + _LAST
assert len(NOTE) == 3000 and NOTE.endswith(_LAST) and not NOTE.endswith("\n")


def worker_reads(line: str) -> bytes:
    """What the worker does with the line it was typed: open the one single-quoted path and read it."""
    note = brief.note_of(line)
    assert note is not None, line
    with open(note["path"], "rb") as handle:
        return handle.read()
