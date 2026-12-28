"""A Codex session's evidence (review_codex.py): its rollout read as a transcript is, held to the same rules, in a checkout of
its own. Every record here is invented, in the shape codex-cli 0.180.0 writes."""

from __future__ import annotations

import difflib
import json
import time
from dataclasses import replace
from datetime import datetime, timezone


import pytest

from test_review_evidence import A, B, BASE, FOREIGN, KEY, Rack, choice, git, omitted, rack, template, texts  # noqa: F401
from tldrack.review_codex import patch_hunks, read_rollout
from tldrack.review_evidence import EvidenceRefused, check_freshness, conversation_runs
from tldrack.session_images import find_source

CONVERSATION = "c0dec0de-0000-4000-8000-000000000001"


def unified(before: str, after: str) -> str:
    """Codex's `unified_diff`: one line of context and no file names."""
    lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(), n=1, lineterm=""))[2:]
    return "\n".join(lines) + "\n"


class Codex:
    """One Codex session: its row, its rollout, and what it does on disk while it writes that down."""

    def __init__(self, rack: Rack, name: str = "rs-dev-c", lineage: str = A) -> None:  # noqa: F811
        self.rack, self.cwd, self.name, self.calls, self.turns = rack, rack.repo, name, 0, 0
        self.home = rack.claude.parent / "codex"
        self.rollout = self.home / "sessions" / "2026" / "12" / "28" / f"rollout-2026-12-28T10-00-00-{CONVERSATION}.jsonl"
        self.rollout.parent.mkdir(parents=True, exist_ok=True)
        self.conversation = CONVERSATION
        self.row = {
            "session": name,
            "live": True,
            "state": "free",
            "cwd": str(self.cwd),
            "profile": "cx",
            "lineage": {"id": lineage},
        }
        rack.agents[name] = self  # type: ignore[assignment]

    def record(self, kind: str, payload: dict) -> None:
        stamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self.rollout.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"timestamp": stamp, "type": kind, "payload": payload}) + "\n")

    def event(self, kind: str, **more) -> None:
        self.record("event_msg", {"type": kind, "turn_id": self.turn, **more})

    def item(self, kind: str, began: float | None = None, **more) -> None:
        now = time.time()
        times = {"started_at_ms": int((began or now) * 1000), "completed_at_ms": int(now * 1000)}
        self.calls += 1
        self.event("item_completed", item={"type": kind, "id": f"exec-{self.calls}", **more}, **times)

    @property
    def turn(self) -> str:
        return f"turn-{self.turns}"

    def begin(self) -> None:
        self.turns += 1
        self.event("task_started")

    def told(self, text: str) -> None:
        self.item("UserMessage", content=[{"type": "text", "text": text, "text_elements": []}])

    def ask(self, text: str) -> str:
        self.begin()
        self.told(text)
        time.sleep(0.02)  # as in `Agent.ask`
        return self.turn

    def say(self, text: str | None) -> None:
        self.event("task_complete", last_agent_message=text)

    def ran(self, command: str, text: str = "", code: int = 0, began: float | None = None, **more) -> None:
        said = {"command": ["/bin/zsh", "-lc", command], "aggregated_output": text, "exit_code": code, "process_id": "1"}
        self.item("CommandExecution", began, **{**said, "status": "failed" if code else "completed", **more})

    def patch(self, **files: str | None) -> None:
        """Write, change or delete files by their path, `/` as `__`, and record it as `apply_patch` does."""
        changes = {}
        for name, after in files.items():
            file = self.cwd / name.replace("__", "/").replace("_dot_", ".")
            before = file.read_text(encoding="utf-8") if file.exists() else None
            if after is None:
                file.unlink()
                changes[str(file)] = {"type": "delete", "content": before}
            else:
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(after, encoding="utf-8")
                update = {"type": "update", "unified_diff": unified(before or "", after), "move_path": None}
                changes[str(file)] = {"type": "add", "content": after} if before is None else update
        self.item("FileChange", changes=changes, status="completed", stdout="", stderr="")

    def commit(self) -> str:
        began = time.time()
        git(self.cwd, "add", "-A", at=began)
        git(self.cwd, "commit", "-q", "-m", "A change", at=began)
        self.ran("git add -A && git commit -q -m 'A change'", began=began)
        return git(self.cwd, "rev-parse", "HEAD")


def codex(rack: Rack) -> Codex:  # noqa: F811
    """A Codex session on the rack, and the bridge's way to its rollout."""
    c = Codex(rack)

    def rollout_of(profile: object, conversation: str) -> str | None:
        source = find_source("codex", conversation, str(c.home)) if profile == "cx" else None
        return source.path if source is not None else None

    rack.sources = replace(rack.sources, kind_of={"cx": "codex"}.get, rollout_of=rollout_of)
    return c


CHANGED = BASE.replace("line 20\n", "line twenty\n")


def test_a_committed_codex_turn_is_pinned_whole(rack: Rack) -> None:  # noqa: F811
    c = codex(rack)
    turn = c.ask("Renaming a session must keep its label. Add a test for it.")
    c.patch(src__rename_dot_ts=CHANGED, tests__rename_dot_test_dot_ts="assert.equal(label, 'kept');\n")
    c.ran("npx vitest run tests/rename.test.ts", "1 passed")
    sha = c.commit()
    c.say("Done. The label survives a rename.")

    target = {"lineage": A, "conversation": CONVERSATION, "turn": turn, "scope": "turn", "revision": sha}
    assert rack.offer() == {"state": "ready", "target": target, "tasks": 1, "latest": None}
    pinned = rack.pin()
    assert [item["kind"] for item in pinned.packet["evidence"]] == ["request", "reply", "change", "test", "test_result"]
    assert texts(pinned, "request") == {"The operator's request": "Renaming a session must keep its label. Add a test for it."}
    assert texts(pinned, "reply") == {"Final reply": "Done. The label survives a rename."}
    assert "-line 20\n+line twenty" in texts(pinned, "change")["src/rename.ts"]
    (result,) = texts(pinned, "test_result").values()
    assert "Read as: passed" in result and "edited files after" not in result
    assert pinned.packet["omissions"] == []
    assert pinned.packet["changed_files"]["complete"] is True
    assert check_freshness(rack.sources, target, pinned.digest)["state"] == "current"

    c.ask("And another thing")
    assert rack.offer() == {"state": "none", "reason": "busy"}
    c.say("Done too.")
    assert check_freshness(rack.sources, target, pinned.digest)["moved"] == "turn"


def test_uncommitted_patches_come_off_the_files_as_they_are(rack: Rack) -> None:  # noqa: F811
    c = codex(rack)
    c.ask("Change one, delete the other, write notes")
    c.patch(src__rename_dot_ts=CHANGED)
    c.patch(src__rename_dot_ts=CHANGED.replace("line 5\n", ""), src__board_dot_ts=None, notes_dot_md="# Notes\n")
    c.say("Done.")
    pinned = rack.pin()
    change = texts(pinned, "change")
    assert "-line 20\n+line twenty" in change["src/rename.ts"] and "-line 5\n" in change["src/rename.ts"]
    assert "-line 40" in change["src/board.ts"]
    assert texts(pinned, "artifact") == {"notes.md": "# Notes\n"}
    assert pinned.packet["omissions"] == []


def test_a_file_only_a_command_wrote_is_named_and_not_shown(rack: Rack) -> None:  # noqa: F811
    c = codex(rack)
    c.ask("Change it")
    (rack.repo / "src/board.ts").write_text(BASE + FOREIGN, encoding="utf-8")
    c.ran("sed -i '' s/a/b/ src/board.ts")
    c.say("Done.")
    pinned = rack.pin()
    assert ("src/board.ts", "missing") in omitted(pinned)
    assert "src/board.ts" not in texts(pinned, "change")


def test_a_codex_branch_is_checked_against_everything_it_was_asked(rack: Rack) -> None:  # noqa: F811
    git(rack.repo, "checkout", "-q", "-b", "feat/label")
    c = codex(rack)
    c.ask("Keep the label")
    c.patch(src__rename_dot_ts=CHANGED)
    c.told("And delete the board")
    c.patch(src__board_dot_ts=None)
    c.commit()
    c.say("Done.")
    c.ask("<lead-message from=x>Now the notes</lead-message>")
    c.patch(notes_dot_md="# Notes\n")
    c.say("Written.")
    branch = rack.offer()["branch"]
    assert (branch["name"], branch["commits"], branch["files"]) == ("feat/label", 1, 3)
    pinned = rack.pin(branch["target"])
    asked = "\n".join(texts(pinned, "request").values())
    assert "Keep the label" in asked and "And delete the board" in asked, "one typed while it worked is a request too"
    assert "Now the notes" in asked and any(label.startswith("The lead's message") for label in texts(pinned, "request"))
    assert {"src/rename.ts", "src/board.ts", "notes.md"} <= set(texts(pinned, "change"))


def test_a_secret_in_a_codex_session_never_reaches_the_packet(rack: Rack) -> None:  # noqa: F811
    c = codex(rack)
    c.ask(f"Use api_key = '{KEY}'")
    c.patch(_dot_env=f"API_KEY={KEY}\n", src__rename_dot_ts=CHANGED + f"const token = '{KEY}';\n")
    c.ran("npx vitest run", f"token={KEY}\n1 passed")
    c.say("Done.")
    pinned = rack.pin()
    assert KEY not in json.dumps(pinned.packet)
    assert (".env", "secret") in omitted(pinned)


def test_beside_another_session_only_what_codex_recorded_is_its_own(rack: Rack) -> None:  # noqa: F811
    c, other = codex(rack), rack.agent("rs-dev-b", B)
    c.ask("Change it")
    other.ask("Mine")
    other.edit("src/board.ts", "line 3\n", f"{FOREIGN}\n")
    c.patch(src__rename_dot_ts=CHANGED)
    git(rack.repo, "add", "src/rename.ts")
    c.commit()
    c.say("Done.")
    offer = rack.offer()
    pinned = rack.pin(choice(offer, "commit") if offer["state"] == "narrow" else offer["target"])
    assert "+line twenty" in texts(pinned, "change")["src/rename.ts"]
    assert ("src/board.ts", "unrelated") in omitted(pinned)


def test_what_has_no_finished_codex_turn_says_why(rack: Rack) -> None:  # noqa: F811
    c = codex(rack)
    assert rack.offer() == {"state": "none", "reason": "no_transcript"}
    c.record("session_meta", {"id": CONVERSATION})
    assert rack.offer() == {"state": "none", "reason": "no_turn"}
    c.ask("Change it")
    assert rack.offer() == {"state": "none", "reason": "busy"}
    c.item("AgentMessage", phase="commentary", content=[{"type": "Text", "text": "Looking"}])
    c.event("turn_aborted", reason="interrupted")
    assert rack.offer() == {"state": "none", "reason": "no_turn"}, "an interrupted turn has no reply"
    c.ask("Again")
    c.say("Done.")
    assert rack.offer()["state"] == "ready"
    c.row["state"] = "busy"
    assert rack.offer() == {"state": "none", "reason": "busy"}
    c.row["state"] = "unknown"
    assert rack.offer()["state"] == "ready", "a restarted bridge has no state for it, and its rollout says the turn ended"
    c.row["fresh"] = True
    assert rack.offer() == {"state": "none", "reason": "no_turn"}


def test_a_turn_nobody_prompted_is_part_of_the_one_before(rack: Rack) -> None:  # noqa: F811
    c = codex(rack)
    turn = c.ask("Say it")
    c.say("Said.")
    c.begin()
    c.item("ContextCompaction")
    c.say(None)
    offer = rack.offer()
    assert (offer["state"], offer["target"]["turn"]) == ("ready", turn)
    assert texts(rack.pin(), "reply") == {"Final reply": "Said."}


def test_only_the_rollout_of_its_own_conversation_and_generation_is_read(rack: Rack) -> None:  # noqa: F811
    c = codex(rack)
    c.ask("Say it")
    c.say("Said.")
    target = rack.offer()["target"]
    c.conversation = "c0dec0de-0000-4000-8000-000000000002"
    assert rack.offer() == {"state": "none", "reason": "no_transcript"}
    assert check_freshness(rack.sources, target)["state"] == "unknown"
    c.conversation = CONVERSATION
    c.begin()
    c.event("user_message", message="A prompt only an older Codex wrote down")
    c.say("Said.")
    assert rack.offer() == {"state": "none", "reason": "no_transcript"}
    c.rollout.unlink()
    with pytest.raises(EvidenceRefused):
        rack.pin(target)


@pytest.mark.parametrize("doubt", ["runs on", "failed patch", "unknown tool"])
def test_what_codex_does_not_record_leaves_the_list_of_files_in_doubt(rack: Rack, doubt: str) -> None:  # noqa: F811
    c = codex(rack)
    c.ask("Change it")
    c.patch(src__rename_dot_ts=CHANGED)
    if doubt == "runs on":
        text = [{"type": "input_text", "text": 'Script completed\n{"session_id":37490}'}]
        c.record("response_item", {"type": "custom_tool_call_output", "call_id": "c1", "output": text})
    elif doubt == "failed patch":
        c.item("FileChange", changes={}, status="failed")
    else:
        script = "await tools.spawn_agent({})"
        c.record("response_item", {"type": "custom_tool_call", "name": "exec", "call_id": "c1", "input": script})
    c.say("Done.")
    assert rack.pin().packet["changed_files"]["complete"] is False
    if doubt == "runs on":
        c.ask("Wait for it")
        c.ran("npm run dev", process_id="37490")
        c.patch(src__rename_dot_ts=BASE)
        c.say("Over.")
        assert rack.pin().packet["changed_files"]["complete"] is True


def test_a_test_that_began_before_an_edit_did_not_run_after_it(rack: Rack) -> None:  # noqa: F811
    c = codex(rack)
    c.ask("Change it")
    began = time.time()
    time.sleep(0.02)
    c.patch(src__rename_dot_ts=CHANGED)
    c.ran("npx vitest run", "1 passed", began=began)
    c.say("Done.")
    (result,) = texts(rack.pin(), "test_result").values()
    assert "The turn edited files after this run." in result


def test_a_long_output_is_said_to_be_cut_and_a_refused_command_never_ran(rack: Rack) -> None:  # noqa: F811
    c = codex(rack)
    c.ask("Test it")
    c.ran("npx vitest run", "x\n" * 32_000 + "1 passed")
    c.ran("npx jest", status="declined")
    c.say("Done.")
    assert {("npx vitest run", "truncated"), ("npx jest", "missing")} <= omitted(rack.pin())


def test_a_live_codex_conversations_test_runs_are_read(rack: Rack) -> None:  # noqa: F811
    c = codex(rack)
    c.ask("Test it")
    c.ran("npx vitest run", "1 failed", code=1)
    (run,) = conversation_runs(rack.sources, c.row).items
    assert "Read as: failed" in run.text
    c.rollout.unlink()
    assert conversation_runs(rack.sources, c.row).items == []


def test_a_diff_whose_counts_do_not_hold_says_nothing() -> None:
    assert patch_hunks("@@ -1,2 +1 @@\n a\n-b\n") == [{"newStart": 1, "lines": [" a", "-b"]}]
    assert patch_hunks("--- a\n+++ b\n@@ -1 +1 @@\n-a\n\\ No newline at end of file\n+b\n") == [
        {"newStart": 1, "lines": ["-a", "\\ No newline at end of file", "+b"]}
    ]
    for bad in (None, "", "@@ -1,3 +1 @@\n a\n-b\n", "@@ -1 +1 @@\n-a\n+b\nstray", "@@ -1 +1 @@\nwhat\n"):
        assert patch_hunks(bad) is None, bad


def test_odd_records_are_passed_by() -> None:
    odd: list[dict] = [{}, {"payload": 4}, {"type": "event_msg", "payload": {"type": ["x"]}}]
    odd += [
        {"type": "event_msg", "payload": {"type": "item_completed", "item": item}} for item in (None, {}, {"type": "FileChange"})
    ]
    odd += [{"type": "response_item", "payload": {"type": "function_call"}}]
    rollout = read_rollout(odd, CONVERSATION)
    assert rollout is not None and rollout.opening is None and not rollout.running
