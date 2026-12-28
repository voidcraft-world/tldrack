"""`step_done` on a `/snapshot` row, through a real handler, real hooks, a real git worktree and the playbook store.

The case: the steps of a run share one linked worktree. A step that only `cd`s in to read it is drawn on that tree from then
on, so its row could not be filed as finished, though its step was done and nothing was left to do. The rack's half of the rule
is `ui/src/engine/terminal/complete-sessions.ts` rule 3. Which turn counts: `work_trees.py` § WHOSE TREE IT IS."""

from __future__ import annotations

import io
import json
import subprocess
import time

import pytest

import tldrack.main as main_module
from tldrack.features import PLAYBOOKS, FeatureSwitches
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.playbooks.store import PlaybookStore
from tldrack.playbooks.wire import PLAYBOOK_FORMAT, check_body
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.rack_db import RackDb
from tldrack.settings import Settings
from tldrack.work_trees import SessionWorkTreeStore

STEP_ID = "50617283-94a5-4fb6-80c7-e1d3c2b1af96"
TASK_NOTIFICATION = "<task-notification>\n<task-id>a1</task-id>\n</task-notification>"


def git(*args: str, cwd) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class Step:
    """One session that holds the first step of a run, standing in the main checkout beside the run's worktree."""

    def __init__(self, tmp_path, monkeypatch) -> None:
        self.tmp, self.now = tmp_path, time.time()
        self.main, self.tree = tmp_path / "shelf", tmp_path / "trees" / "shelf-step"
        self.main.mkdir()
        git("init", "-q", "-b", "main", cwd=self.main)
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "one", cwd=self.main)
        git("worktree", "add", "-q", "-b", "shelf-step", str(self.tree), cwd=self.main)
        pane = {"title": None, "attached": False, "cwd": str(self.main), "profile": None}
        lineage = {"id": STEP_ID, "purpose": "playbook"}
        monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: {"vc-1": {**pane, "lineage": lineage}})
        monkeypatch.setattr(main_module, "list_tmux_clients", dict)
        monkeypatch.setattr(time, "time", lambda: self.now)
        self.store = PlaybookStore(RackDb(tmp_path / "rack.sqlite"), clock=lambda: self.now, new_lineage=lambda: STEP_ID)
        FeatureSwitches().save({"set": {PLAYBOOKS: True}})
        self.restart()

    def restart(self) -> None:
        self.now += 60
        self.handler = build_status_handler(
            store=StatusStore(),
            icon_store=SessionIconStore(self.tmp / "icons.json"),
            model_store=SessionModelStore(self.tmp / "models.json"),
            default_session="tldrack",
            bridge_info={"pid": 1234, "started_at": 0.0},
            control=ShutdownControl("status-only"),
            work_trees=SessionWorkTreeStore(self.tmp / "work-trees.json"),
            rack_db=RackDb(self.tmp / "rack.sqlite"),
            features=FeatureSwitches(),
            settings=Settings(),
            profiles=ProfileRegistry(
                [Profile("claude-a", "A", "claude", str(self.tmp / ".claude-a"), True)],
                "claude-a",
                home=self.tmp,
                source="file",
                which=lambda name: f"/usr/bin/{name}",
            ),
        )

    def run(self) -> None:
        step = {"id": "compare", "kind": "agent", "title": "Compare", "directory": str(self.main), "instruction": "Compare."}
        # A step after it keeps the run open once this one is settled.
        after = {"id": "read", "kind": "you", "title": "Read it", "after": ["compare"]}
        body = check_body({"format": PLAYBOOK_FORMAT, "title": "Morning round", "steps": [step, after]})
        playbook = self.store.save({"action": "save", "if_rev": 0, "body": body})["id"]
        run = self.store.start_run({"action": "run", "id": playbook, "if_rev": 1}, [str(self.main)]).run["id"]
        assert self.store.claim_ready(run, {}) is not None
        self.store.up(STEP_ID)

    def hook(self, event: str, **payload) -> None:
        self.now += 10
        handler = object.__new__(self.handler)
        raw = json.dumps({"cwd": str(self.main), **payload}).encode()
        handler.headers = {"Content-Length": str(len(raw))}
        handler.rfile = io.BytesIO(raw)
        handler.path = f"/hook?event={event}&session=vc-1"
        handler._send_json = lambda status, body: None
        handler._handle_hook()

    def prompt(self, text: str = "Go on.") -> None:
        self.hook("UserPromptSubmit", prompt=text)

    def bash(self, command: str, **more) -> None:
        self.hook("PreToolUse", tool_name="Bash", tool_input={"command": command}, **more)

    def done(self) -> None:
        self.now += 10
        self.store.verb(STEP_ID, {"verb": "done", "text": "Compared."})

    def row(self) -> dict:
        (row,) = object.__new__(self.handler).snapshot_payload()["sessions"]
        return row

    def finished_after_reading_the_tree(self) -> None:
        self.run()
        self.prompt()
        self.bash(f"cd {self.tree} && git log")
        self.done()
        self.hook("Stop", last_assistant_message="The report is on the shelf.")


@pytest.fixture
def step(tmp_path, monkeypatch) -> Step:
    return Step(tmp_path, monkeypatch)


def test_a_step_that_read_the_tree_of_its_run_is_done_once_it_says_so(step):
    step.run()
    step.prompt()
    step.bash(f"cd {step.tree} && git log")
    step.hook("Stop", last_assistant_message="Half of it is compared.")
    assert step.row()["work_tree"]["by"] == "cd" and "step_done" not in step.row(), "a turn that ended is no step that is done"
    assert step.row()["step_open"] is True, "and its run still waits for it"
    step.done()
    row = step.row()
    assert row["step_done"] is True and "step_open" not in row and row["playbook"]["step"] == "compare"
    assert row["work_tree"]["path"] == str(step.tree), "the row still says where it worked"


@pytest.mark.parametrize("ends", ["skip", "stop"])
def test_a_step_nobody_waits_for_any_more_is_neither_open_nor_done(step, ends):
    step.run()
    step.prompt()
    step.hook("Stop", last_assistant_message="Half of it is compared.")
    assert step.row()["step_open"] is True
    (run,) = step.store.open_runs()
    if ends == "skip":
        step.store.settle({"action": "skip", "run": run["id"], "step": "compare", "if_rev": run["steps"][0]["rev"]})
    else:
        step.store.stop({"action": "stop", "run": run["id"], "if_rev": run["rev"]})
    row = step.row()
    assert row["playbook"]["step"] == "compare" and "step_open" not in row and "step_done" not in row


def test_a_follow_up_in_the_tree_does_not_open_a_done_step_again(step):
    step.finished_after_reading_the_tree()
    step.prompt("Fix it there.")
    step.bash(f"cd {step.tree} && make")
    step.hook("Stop")
    row = step.row()
    assert "step_done" not in row and "step_open" not in row


def test_what_the_same_turn_does_after_done_belongs_to_the_step(step):
    step.run()
    step.prompt()
    step.bash(f"cd {step.tree} && git log")
    step.done()
    step.bash(f"cd {step.tree} && git status")
    step.hook("Stop")
    step.prompt(TASK_NOTIFICATION)  # its own background task reports back
    step.bash(f"cd {step.tree} && git status")
    step.hook("Stop")
    assert step.row()["step_done"] is True


def test_a_follow_up_that_works_in_the_tree_takes_it_back_and_one_that_does_not_leaves_it(step):
    step.finished_after_reading_the_tree()
    step.prompt("What did you find?")
    step.bash(f"cd {step.main} && git log")
    step.hook("Stop")
    assert step.row()["step_done"] is True

    step.prompt("Fix it there.")
    step.bash(f"cd {step.tree} && make")  # the same tree by the same evidence as before
    step.hook("Stop")
    assert "step_done" not in step.row()
    step.restart()
    assert "step_done" not in step.row()


def test_with_the_cwd_in_the_tree_any_follow_up_takes_it_back(step):
    step.run()
    step.prompt()
    step.bash("git log", cwd=str(step.tree))
    step.done()
    step.hook("Stop", cwd=str(step.tree))
    assert step.row()["work_tree"]["by"] == "cwd" and step.row()["step_done"] is True
    step.prompt("Fix it there.")
    step.bash("make", cwd=str(step.tree))
    step.hook("Stop", cwd=str(step.tree))
    assert "step_done" not in step.row()


def test_it_survives_a_restart_and_a_turn_nobody_saw_begin_counts_as_later(step):
    step.finished_after_reading_the_tree()
    step.restart()
    assert step.row()["step_done"] is True
    step.bash(f"cd {step.tree} && make")
    assert "step_done" not in step.row()


def test_an_entry_from_before_the_turn_was_kept_is_read_by_its_own_time(step):
    step.finished_after_reading_the_tree()
    path = step.tmp / "work-trees.json"
    kept = json.loads(path.read_text())
    assert kept["sessions"]["vc-1"].pop("turn")
    path.write_text(json.dumps(kept))
    step.restart()
    assert step.row()["step_done"] is True


def test_with_playbooks_off_the_row_says_nothing_of_it(step):
    step.finished_after_reading_the_tree()
    FeatureSwitches().save({"set": {PLAYBOOKS: False}})
    step.restart()
    assert not {"step_done", "step_open", "playbook"} & step.row().keys()
