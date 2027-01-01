"""A finished turn's evidence (review_evidence.py): whose edit it is in a checkout two sessions share, what never reaches
the packet, what an operator is offered when that is not certain, and what makes a target stale. Every session, file and
commit here is invented, in a git checkout of its own."""

from __future__ import annotations

import difflib
import json
import os
import shutil
import subprocess
import time
from dataclasses import replace
from datetime import datetime, timezone
from itertools import count
from pathlib import Path

import pytest

from tldrack import review_evidence as evidence
from tldrack.checklists import ChecklistStore, parse_markdown
from tldrack.lead.brief import launch_prompt, tell_line, wake_line, worker_prompt
from tldrack.rack_db import RackDb
from tldrack.review_evidence import (
    EvidenceRefused,
    ReviewSources,
    check_freshness,
    clean_target,
    collect_evidence,
    evidence_digest,
    line_diff,
    one_line,
    packet_issue,
    resolve_target,
    scrub,
)
from tldrack.transcript import TranscriptTracker, entry_epoch

A = "a0a0a0a0-0000-4000-8000-00000000000a"
B = "b0b0b0b0-0000-4000-8000-00000000000b"
FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/reviews.json").read_text(encoding="utf-8"))
#: What the other session writes. No packet may hold it, whatever else it says.
FOREIGN = "FOREIGN-BYTES"
#: Built here, so that this file holds nothing shaped like a token.
TOKEN = "gh" + "p_" + "a1B2" * 9
KEY, KEY_2 = "abc123" + "def456ghi789", "zyx987" + "wvu654tsr321"
BASE = "".join(f"line {n}\n" for n in range(1, 41))


def git(root: Path, *args: str, at: float | None = None) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    if at is not None:
        env |= {"GIT_COMMITTER_DATE": f"{int(at)} +0000", "GIT_AUTHOR_DATE": f"{int(at)} +0000"}
    # A commit starts git's own maintenance in the background, and its lock can vanish while the template is copied.
    set_to = ("user.name=t", "user.email=t@example.com", "commit.gpgsign=false", "maintenance.auto=false", "gc.auto=0")
    argv = ["git", *(word for one in set_to for word in ("-c", one)), "-C", str(root), *args]
    return subprocess.run(argv, env=env, check=True, capture_output=True, text=True).stdout.strip()


def patch(before: str, after: str) -> list[dict]:
    """Claude Code's `structuredPatch` of an edit: hunks with three lines of context."""
    a, b, out = before.splitlines(), after.splitlines(), []
    for group in difflib.SequenceMatcher(None, a, b).get_grouped_opcodes(3):
        lines = []
        for tag, i1, i2, j1, j2 in group:
            lines += (
                [" " + line for line in a[i1:i2]]
                if tag == "equal"
                else ["-" + line for line in a[i1:i2]] + ["+" + line for line in b[j1:j2]]
            )
        i1, i2, j1, j2 = group[0][1], group[-1][2], group[0][3], group[-1][4]
        sizes = {"oldLines": i2 - i1, "newLines": j2 - j1}
        out.append({"oldStart": i1 + (i2 > i1), "newStart": j1 + (j2 > j1), **sizes, "lines": lines})
    return out


def notice(task: str, status: str = "completed") -> str:
    return f"<task-notification>\n<task-id>{task}</task-id>\n<status>{status}</status>\n</task-notification>"


class Agent:
    """One session: its row on the rack, its transcript, and the edits it makes on disk while it writes them down."""

    ids = count(1)

    def __init__(self, rack: Rack, name: str, lineage: str, cwd: Path) -> None:
        self.rack, self.name, self.lineage = rack, name, lineage
        self.conversation = f"c1c1c1c1-0000-4000-8000-{next(self.ids):012d}"
        self.transcript = rack.claude / "projects" / "p" / f"{self.conversation}.jsonl"
        self.transcript.parent.mkdir(parents=True, exist_ok=True)
        self.row = {"session": name, "live": True, "state": "free", "cwd": str(cwd), "lineage": {"id": lineage}}
        self.cwd = cwd
        rack.agents[name] = self

    def _entry(self, kind: str, content: object, /, at: float | None = None, **more) -> str:
        uuid = f"entry-{next(self.ids)}"
        stamp = datetime.fromtimestamp(time.time() if at is None else at, timezone.utc).isoformat()
        entry = {"type": kind, "uuid": uuid, "sessionId": self.conversation, "timestamp": stamp, "message": {"content": content}}
        entry["cwd"] = str(self.cwd)
        entry["message"] |= more.pop("message", {})
        with self.transcript.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({**entry, **more}, ensure_ascii=False) + "\n")
        self.rack.tracker.update(self.name, str(self.transcript))
        return uuid

    def ask(self, text: str, **more) -> str:
        uuid = self._entry("user", text, **more)
        time.sleep(0.02)  # a file's own clock is coarse: a write that follows must not read as older than the prompt
        return uuid

    def say(self, text: str, **message) -> str:
        said = {"id": f"m{next(self.ids)}", "stop_reason": "end_turn", **message}
        return self._entry("assistant", [{"type": "text", "text": text}], message=said)

    def call(self, name: str, given: dict, text: str = "ok", result: object = None, at: float | None = None, **block) -> None:
        call = f"t{next(self.ids)}"
        self._entry("assistant", [{"type": "tool_use", "id": call, "name": name, "input": given}], at, message={"id": f"m{call}"})
        self._entry("user", [{"type": "tool_result", "tool_use_id": call, "content": text, **block}], at, toolUseResult=result)

    def start(self, command: str, task: str | None = None) -> str:
        """A Bash command with no end: still running, or, with `task`, sent to the background and answered at once."""
        call = f"t{next(self.ids)}"
        given = {"command": command, **({"run_in_background": True} if task else {})}
        self._entry("assistant", [{"type": "tool_use", "id": call, "name": "Bash", "input": given}], message={"id": f"m{call}"})
        if task:
            text = f"Command running in background with ID: {task}"
            said = {"stdout": "", "backgroundTaskId": task}
            self._entry("user", [{"type": "tool_result", "tool_use_id": call, "content": text}], toolUseResult=said)
        return call

    def notified(self, task: str, status: str = "completed", at: float | None = None) -> None:
        """What Claude Code itself writes when a background task is over."""
        self._entry("user", notice(task, status), at, turnOrigin="task_notification")

    def queued(self, text: str, kind: str) -> None:
        """What it writes of a prompt or a notification that came during a turn."""
        self._entry("attachment", "", attachment={"type": "queued_command", "prompt": text, "origin": {"kind": kind}})

    def edit(self, path: str, old: str, new: str) -> None:
        file = self.cwd / path
        before = file.read_text(encoding="utf-8")
        assert before.count(old) == 1
        after = before.replace(old, new)
        file.write_text(after, encoding="utf-8")
        said = {"filePath": str(file), "structuredPatch": patch(before, after), "originalFile": before}
        self.call("Edit", {"file_path": str(file), "old_string": old, "new_string": new}, result=said)

    def write(self, path: str, content: str) -> None:
        file = self.cwd / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        said = {"type": "create", "filePath": str(file), "content": content, "structuredPatch": [], "originalFile": None}
        self.call("Write", {"file_path": str(file), "content": content}, result=said)

    def shell_edit(self, path: str, old: str, new: str) -> None:
        file = self.cwd / path
        before = file.read_text(encoding="utf-8")
        after = before.replace(old, new)
        file.write_text(after, encoding="utf-8")
        shown = [{"filePath": str(file), "hunks": patch(before, after)}]
        diff = {"files": shown, "changedFiles": [str(file)], "moreFiles": 0}
        self.call("Bash", {"command": f"sed -i s/{old}/{new}/ {path}"}, "", {"stdout": "", "bashEditDiff": diff})

    def commit(self, *args: str, text: str = "", at: float | None = None) -> str:
        at = time.time() if at is None else at
        git(self.cwd, "commit", "-q", "-m", "A change", *args, at=at)
        self.call("Bash", {"command": "git commit -q -m 'A change'"}, text, {"stdout": text}, at=at)
        return git(self.cwd, "rev-parse", "HEAD")


class Rack:
    def __init__(self, root: Path, template: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.claude = root / "claude"
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(self.claude))
        self.agents: dict[str, Agent] = {}
        self.tracker = TranscriptTracker()
        self.checklists = ChecklistStore(RackDb(root / "rack.sqlite"))
        self.repo = root / "repo"
        shutil.copytree(template, self.repo)
        self.sources = ReviewSources(
            rows=lambda: [dict(agent.row) for agent in self.agents.values()],
            conversation_of=lambda name: self.agents[name].conversation,
            transcripts=self.tracker,
            checklists=self.checklists,
            clock=lambda: 1797847345.0,
        )

    def agent(self, name: str = "rs-dev-a", lineage: str = A, cwd: Path | None = None) -> Agent:
        return Agent(self, name, lineage, cwd or self.repo)

    def offer(self, lineage: str = A) -> dict:
        return resolve_target(self.sources, lineage)

    def pin(self, target: dict | None = None) -> evidence.PinnedEvidence:
        if target is None:
            offer = self.offer()
            assert offer["state"] == "ready", offer
            target = offer["target"]
        pinned = collect_evidence(self.sources, target)
        assert packet_issue(pinned.packet) is None
        assert set(pinned.provenance) == {item["id"] for item in pinned.packet["evidence"]}, "every claim has a source"
        assert pinned.digest == evidence_digest(pinned.packet["evidence"])
        assert FOREIGN not in json.dumps(pinned.packet)
        return pinned


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One committed checkout, copied for every test: a copy costs less than four runs of git."""
    root = tmp_path_factory.mktemp("template") / "repo"
    (root / "src").mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    for name in ("src/rename.ts", "src/board.ts"):
        (root / name).write_text(BASE, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "Start", at=time.time() - 3600)
    return root


@pytest.fixture
def rack(tmp_path: Path, template: Path, monkeypatch: pytest.MonkeyPatch) -> Rack:
    return Rack(tmp_path.resolve(), template, monkeypatch)


def texts(pinned: evidence.PinnedEvidence, kind: str) -> dict[str, str]:
    return {item["label"]: item["text"] for item in pinned.packet["evidence"] if item["kind"] == kind}


def omitted(pinned: evidence.PinnedEvidence) -> set[tuple[str, str]]:
    return {(left["label"], left["reason"]) for left in pinned.packet["omissions"]}


def choice(offer: dict, scope: str) -> dict:
    assert offer["state"] == "narrow", offer
    return next(one["target"] for one in offer["choices"] if one["target"]["scope"] == scope)


# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_fixtures_packets_targets_and_digests_are_ours_too() -> None:
    for packet in FIXTURE["packets"].values():
        assert packet_issue(packet) is None
        assert clean_target(packet["target"]) == packet["target"]
    for name, audit in (("code", "unsaved"), ("report_only", "clean"), ("report_only_short", "missing_proof")):
        assert evidence_digest(FIXTURE["packets"][name]["evidence"]) == FIXTURE["audits"][audit]["review"]["evidence_digest"]


def test_a_target_the_wire_refuses_is_refused_here(rack: Rack) -> None:
    good = FIXTURE["packets"]["code"]["target"]
    asked = [case for case in FIXTURE["invalid_requests"] if case["request"].get("action") == "start"]
    refused = [case["why"] for case in asked if clean_target(case["request"]["target"]) is None]
    assert refused == [case["why"] for case in asked if case["request"]["target"] != good]
    assert len(refused) >= 6
    for bad in (None, [], "main", {**good, "path": "/etc/passwd"}, {**good, "turn": 4}, {**good, "revision": "HEAD"}):
        with pytest.raises(EvidenceRefused) as refusal:
            collect_evidence(rack.sources, bad)
        assert refusal.value.code == "invalid"


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p["evidence"][0].update(text="Another text"),
        lambda p: p["evidence"][1].update(id="e1"),
        lambda p: p["tasks"][0].update(source="e9"),
        lambda p: p["tasks"][1].update(id=p["tasks"][0]["id"]),
        lambda p: p.update(tasks=[]),
        lambda p: p["omissions"][0].update(reason="boring"),
        lambda p: p["evidence"][0].update(label="two\nlines"),
        lambda p: p["target"].update(scope="reply"),
        lambda p: p.update(changed_files=None),
        lambda p: p.update(changed_files={"over": "turn", "complete": True}),
        lambda p: p.update(changed_files={"over": "day", "complete": True, "whole_work": True}),
        lambda p: p.update(changed_files={"over": "turn", "complete": 1, "whole_work": False}),
        lambda p: p.update(changed_files={"over": "turn", "complete": False, "whole_work": True}),
        lambda p: p.update(changed_files={"over": "turn", "complete": True, "whole_work": True, "why": "it said so"}),
    ],
)
def test_a_packet_the_wire_refuses_is_never_ours(change) -> None:
    packet = json.loads(json.dumps(FIXTURE["packets"]["code"]))
    change(packet)
    assert packet_issue(packet) is not None


def test_a_label_is_one_line_counted_as_a_browser_counts() -> None:
    assert one_line("  a\n\tb\x00 ") == "a b"
    cut = one_line("😀" * 300)
    assert cut.endswith("…") and len(cut.encode("utf-16-le")) // 2 <= 200
    assert one_line(cut) == cut


# ── One session, alone ────────────────────────────────────────────────────────────────────────────────────────────


def test_a_committed_turn_is_pinned_whole(rack: Rack) -> None:
    a = rack.agent()
    rack.checklists.sync(A, a.name, parse_markdown("# Rename checklist\n- [x] Keep the label\n- [ ] Test it\n", "x"))
    turn = a.ask("Renaming a session must keep its label. Add a test for it.")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.write("tests/rename.test.ts", "assert.equal(label, 'kept');\n")
    a.call("Bash", {"command": "npx vitest run tests/rename.test.ts"}, "1 passed", {"stdout": "1 passed"})
    git(rack.repo, "add", "-A")
    sha = a.commit()
    a.say("Done. The label survives a rename.")

    offer = rack.offer()
    target = {"lineage": A, "conversation": a.conversation, "turn": turn, "scope": "turn", "revision": sha}
    assert offer == {"state": "ready", "target": target, "tasks": 2, "latest": None}
    pinned = rack.pin()
    assert [item["kind"] for item in pinned.packet["evidence"]] == ["request", "tasks", "reply", "change", "test", "test_result"]
    assert [item["id"] for item in pinned.packet["evidence"]] == ["e1", "e2", "e3", "e4", "e5", "e6"]
    assert {task["source"] for task in pinned.packet["tasks"]} == {"e2"}
    assert texts(pinned, "tasks") == {"Rename checklist": "- [x] Keep the label\n- [ ] Test it"}
    change = texts(pinned, "change")["src/rename.ts"]
    assert "-line 20\n+line twenty" in change and " line 19" in change
    assert "assert.equal(label, 'kept');" in texts(pinned, "test")["tests/rename.test.ts"]
    (result,) = texts(pinned, "test_result").values()
    assert "Read as: passed" in result and "edited files after" not in result
    assert pinned.packet["omissions"] == []
    assert pinned.provenance["e4"] == {"from": "commit", "commit": sha, "path": "src/rename.ts"}
    assert check_freshness(rack.sources, target, pinned.digest) == {"state": "current", "checked_at": 1797847345.0}


def test_a_plain_node_run_is_read_for_the_reviewer(rack: Rack) -> None:
    """Node's default summary, not only its TAP: a green run is never handed over as unclear."""
    a = rack.agent()
    a.ask("Run both suites")
    for name, passed, failed in (("green", 2, 0), ("red", 1, 1)):
        said = f"ℹ tests 2\nℹ suites 0\nℹ pass {passed}\nℹ fail {failed}\n"
        a.call("Bash", {"command": f"node --test tests/{name}.test.mjs | cat"}, said, {"stdout": said})
    a.say("Ran them.")
    results = texts(rack.pin(), "test_result")
    assert "Read as: passed" in results["node --test tests/green.test.mjs | cat"]
    assert "Read as: failed" in results["node --test tests/red.test.mjs | cat"]


def test_uncommitted_edits_are_the_turns_and_older_dirt_is_not(rack: Rack) -> None:
    a = rack.agent()
    (rack.repo / "src/board.ts").write_text(BASE + FOREIGN, encoding="utf-8")
    (rack.repo / "src/rename.ts").write_text(BASE.replace("line 22\n", f"{FOREIGN}\n"), encoding="utf-8")
    time.sleep(0.02)
    a.ask("Change it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.shell_edit("src/rename.ts", "line 30\n", "line thirty\n")
    a.say("Changed.")
    pinned = rack.pin()
    # Older dirt stands two lines from the edit: no context is shown, and the omission says the file has more.
    assert texts(pinned, "change") == {
        "src/rename.ts": "@@ -20,1 +20,1 @@\n-line 20\n+line twenty\n@@ -30,1 +30,1 @@\n-line 30\n+line thirty"
    }
    assert omitted(pinned) == {("src/rename.ts", "truncated")}
    assert pinned.packet["target"]["revision"].startswith("sha256:")


def test_a_change_nothing_explains_is_named_and_not_shown(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Generate it")
    (rack.repo / "src/made.ts").write_text(FOREIGN, encoding="utf-8")
    a.say("Generated.")
    pinned = rack.pin()
    assert ("src/made.ts", "missing") in omitted(pinned)
    assert texts(pinned, "change") == {}


def test_a_file_reformatted_after_the_edit_shows_the_edit_and_says_it_is_not_all(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Change it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    (rack.repo / "src/rename.ts").write_text(BASE.replace("line 20\n", "LINE TWENTY\n"), encoding="utf-8")
    a.say("Changed.")
    pinned = rack.pin()
    assert "+line twenty" in texts(pinned, "change")["src/rename.ts"]
    assert ("src/rename.ts", "truncated") in omitted(pinned)


def test_only_the_last_run_of_a_test_counts_and_a_later_edit_is_said(rack: Rack) -> None:
    a = rack.agent()
    (rack.repo / "tests").mkdir()
    (rack.repo / "tests/rename.test.ts").write_text("assert.ok(renamed);\n", encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "A test", at=time.time() - 1800)
    a.ask("Fix it")
    command = {"command": "npx vitest run tests/rename.test.ts"}
    a.call("Bash", command, "1 failed", {"stdout": "1 failed"}, is_error=True)
    a.call("Bash", command, "1 passed", {"stdout": "1 passed"})
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Fixed.")
    pinned = rack.pin()
    (result,) = texts(pinned, "test_result").values()
    assert "The last of 2 runs" in result and "edited files after this run" in result and "1 failed" not in result
    # The turn left the test alone: what it asserts is read from the commit, so a pass proves no more than that.
    assert texts(pinned, "test") == {"tests/rename.test.ts": "assert.ok(renamed);\n"}


def test_a_test_run_with_no_result_is_missing_and_never_passed(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Test it")
    a.call("Bash", {"command": "pytest -q"}, "The user doesn't want to proceed with this tool use", is_error=True)
    a.say("All tests pass.")
    pinned = rack.pin()
    assert texts(pinned, "test_result") == {}
    assert ("pytest -q", "missing") in omitted(pinned)


def test_a_count_with_nothing_behind_it_is_named(rack: Rack, monkeypatch: pytest.MonkeyPatch) -> None:
    a = rack.agent()
    a.ask("Test it")
    a.say("All tests pass.")
    monkeypatch.setattr(rack.tracker, "turn_trace", lambda session: {"ran_tests": True})
    pinned = rack.pin()
    assert texts(pinned, "test_result") == {} and ("A test run of this turn", "missing") in omitted(pinned)


def test_a_call_the_transcript_repeats_is_one_call(rack: Rack) -> None:
    a = rack.agent()
    rack.agent("rs-dev-b", B)  # shared, so an edit counted twice would not come off and would narrow the offer
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    sha = a.commit("-a")
    a.edit("src/rename.ts", "line 3\n", "line three\n")
    # Claude Code logs what it sent to the model as entries of their own: the same messages, with no time.
    lines = [json.loads(line) for line in a.transcript.read_text(encoding="utf-8").splitlines()]
    for kind in ("api-request-blob", None):
        for entry in lines[1:]:
            copy = {"type": kind or entry["type"], "sessionId": a.conversation, "message": entry["message"]}
            copy |= {"toolUseResult": entry.get("toolUseResult")}
            with a.transcript.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(copy) + "\n")
    a.say("Changed.")
    pinned = rack.pin()
    assert omitted(pinned) == set() and len(texts(pinned, "change")) == 1
    changes = [item["text"] for item in pinned.packet["evidence"] if item["kind"] == "change"]
    assert ["twenty" in text for text in changes] == [True, False] and "+line three" in changes[1]
    assert {"from": "commit", "commit": sha, "path": "src/rename.ts"} in pinned.provenance.values()


def test_a_word_in_a_here_document_is_not_a_run(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Write a script")
    script = "cat > run.sh <<'EOF'\ngit commit -m x\npytest -q\nEOF\necho written"
    a.call("Bash", {"command": script}, "written", {"stdout": "written"})
    a.say("Written.")
    pinned = rack.pin()
    assert texts(pinned, "test_result") == {} and omitted(pinned) == set()


def test_a_large_new_file_is_the_turns_only_when_nobody_else_is_there(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Generate it")
    file = rack.repo / "src/large.ts"
    file.write_text("one();\ntwo();\n", encoding="utf-8")
    # What Claude Code records of a file too large to show: that it was created, and no hunk.
    diff = {"files": [], "moreFiles": 1, "changedFiles": [str(file)], "createdFiles": [str(file)]}
    a.call("Bash", {"command": "node generate.js"}, "", {"stdout": "", "bashEditDiff": diff})
    a.edit("src/large.ts", "two();\n", "three();\n")
    file.write_text(file.read_text(encoding="utf-8") + "four();\n", encoding="utf-8")
    a.say("Generated.")
    pinned = rack.pin()
    assert "+one();\n+three();\n+four();" in texts(pinned, "change")["src/large.ts"] and omitted(pinned) == set()
    rack.agent("rs-dev-b", B)
    assert rack.offer()["state"] == "narrow"


@pytest.mark.parametrize("before", ["a file", "a folder"])
def test_a_folder_in_a_files_place_brings_in_none_of_its_files(rack: Rack, before: str) -> None:
    """Git takes `config` for the file and for everything under a folder of that name. The `.env` line is shaped like no token,
    so only the file's name can keep it out."""
    file, kept = rack.repo / "config", rack.repo / "config/.env"
    a = rack.agent()
    if before == "a file":
        file.write_text("plain\n", encoding="utf-8")
    else:
        file.mkdir()
        kept.write_text(f"COLOUR={FOREIGN}\n", encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "Before", at=time.time() - 600)
    a.ask("Turn it round")
    if before == "a file":
        file.unlink()
        a.write("config/.env", f"COLOUR={FOREIGN}\n")
    else:
        kept.unlink()
        file.rmdir()
        a.write("config", "plain\n")
    git(rack.repo, "add", "-A")
    sha = a.commit()
    a.say("Done.")
    offer = rack.offer()
    pinned = rack.pin(offer["target"] if offer["state"] == "ready" else choice(offer, "commit"))
    assert pinned.packet["target"]["revision"] == sha
    assert "plain" in texts(pinned, "change")["config"]
    assert ("config/.env", "secret") in omitted(pinned), "and `pin` holds that no foreign byte is in the packet"


def test_an_amended_commit_leaves_one_revision(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Change it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    first = a.commit("-a")
    a.edit("src/rename.ts", "line 21\n", "line twenty-one\n")
    second = a.commit("-a", "--amend")
    a.say("Done.")
    pinned = rack.pin()
    assert first != second and pinned.packet["target"]["revision"] == second
    assert "+line twenty-one" in texts(pinned, "change")["src/rename.ts"]


def test_a_commit_that_was_thrown_away_is_named(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Change it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.commit("-a")
    git(rack.repo, "reset", "-q", "--hard", "HEAD~1")
    a.say("Done.")
    pinned = rack.pin()
    assert ("A commit this turn ran that its checkout does not show", "missing") in omitted(pinned)
    assert pinned.packet["target"]["revision"].startswith("sha256:")


def test_what_a_commit_holds_that_no_reviewer_may_read_is_named(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Add them")
    (rack.repo / ".env").write_text(f"API_TOKEN={FOREIGN}\n", encoding="utf-8")
    (rack.repo / "logo.bin").write_bytes(b"\0\1" * 40)
    (rack.repo / "data.sql").write_text("insert\n" * (evidence.FILE_MAX_BYTES // 6), encoding="utf-8")
    git(rack.repo, "add", "-A")
    a.commit()
    (rack.repo / "chart.csv").write_bytes(b"\0\1")
    a.call("Write", {}, result={"type": "create", "filePath": str(rack.repo / "chart.csv"), "content": "a"})
    a.say("Added.")
    pinned = rack.pin()
    assert texts(pinned, "change") == {}
    left = {(".env", "secret"), ("logo.bin", "unreadable"), ("data.sql", "too_large"), ("chart.csv", "unreadable")}
    assert omitted(pinned) == left


def test_a_commit_on_a_branch_that_was_left_is_still_the_turns(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Change it on a branch")
    git(rack.repo, "switch", "-q", "-c", "fix/label")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    sha = a.commit("-a")
    git(rack.repo, "switch", "-q", "main")
    a.say("Done.")
    pinned = rack.pin()
    assert pinned.packet["target"]["revision"] == sha
    assert "+line twenty" in texts(pinned, "change")["src/rename.ts"]


def test_a_merge_brings_in_other_work_and_shows_none_of_it(rack: Rack) -> None:
    git(rack.repo, "switch", "-q", "-c", "other")
    (rack.repo / "src/board.ts").write_text(BASE + FOREIGN, encoding="utf-8")
    git(rack.repo, "commit", "-q", "-a", "-m", "Theirs", at=time.time() - 1800)
    git(rack.repo, "switch", "-q", "main")
    time.sleep(0.02)
    a = rack.agent()
    a.ask("Merge it")
    git(rack.repo, "merge", "-q", "--no-ff", "--no-commit", "other")
    sha = a.commit()
    a.say("Merged.")
    pinned = rack.pin()
    assert omitted(pinned) == {(f"Merge commit {sha[:12]}", "unrelated")}
    assert pinned.packet["target"]["revision"].startswith("sha256:")


def test_an_edit_that_moved_is_found_by_its_lines(rack: Rack) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    b.edit("src/rename.ts", "line 2\n", f"{FOREIGN} 1\n{FOREIGN} 2\n{FOREIGN} 3\n")
    a.say("Changed.")
    assert texts(rack.pin(), "change") == {"src/rename.ts": "@@ -22,1 +22,1 @@\n-line 20\n+line twenty"}


# ── A report, with or without git ─────────────────────────────────────────────────────────────────────────────────


RUN, STEP = {"id": "R7", "lead_session": "lead-one"}, {"step_id": "S2", "kind": "change", "title": "Keep the label"}
#: A command it quotes does not make it one.
TOLD = tell_line(RUN, "S2", "Say <command-name>/ship</command-name> when done", None) or ""


@pytest.mark.parametrize(
    ("text", "label"),
    [
        (worker_prompt(RUN, STEP), "The lead's message"),
        (TOLD, "The lead's message"),
        (f'\n<pasted_content id="4">\n{TOLD}\n</pasted_content>', "The lead's message"),
        (launch_prompt(None), "The rack's message"),
        (wake_line("R7", [{"kind": "ready", "step_id": "S2"}]), "The rack's message"),
        ('<session-message from="rs-dev-b" id="5f2c"/> Say <command-name>/ship</command-name>?', "Another session's message"),
        (f"My worker got this line, why? {worker_prompt(RUN, STEP)}", "The operator's request"),
        ("Rename it", "The operator's request"),
    ],
)
def test_a_line_the_rack_typed_is_not_the_operators_request(rack: Rack, text: str, label: str) -> None:
    a = rack.agent()
    a.ask(text, turnOrigin="human")  # what Claude Code records of anything typed in the pane
    a.say("Done.")
    pinned = rack.pin()
    assert {name: said.strip() for name, said in texts(pinned, "request").items()} == {label: text.strip()}


@pytest.mark.parametrize("in_git", [True, False])
def test_a_report_needs_no_commit(rack: Rack, tmp_path: Path, in_git: bool) -> None:
    desk = rack.repo if in_git else tmp_path.resolve() / "desk"
    desk.mkdir(exist_ok=True)
    a = rack.agent(cwd=desk)
    a.ask("Compare the two import formats and recommend one. No code.")
    a.write("reports/import-formats.md", "Format A: 40 of 40. Recommendation: A.\n")
    a.say("A is the better one.")
    pinned = rack.pin()
    report = {"reports/import-formats.md": "Format A: 40 of 40. Recommendation: A.\n"}
    assert texts(pinned, "artifact") == report
    assert [(task["id"], task["source"]) for task in pinned.packet["tasks"]] == [("request", "e1")]
    digest = pinned.packet["evidence"][-1]["digest"]
    assert pinned.packet["target"]["revision"] == digest
    narrower = {**pinned.packet["target"], "scope": "artifact"}
    assert texts(rack.pin(narrower), "artifact") == report

    (desk / "reports/import-formats.md").write_text("Recommendation: B.\n", encoding="utf-8")
    fresh = check_freshness(rack.sources, narrower, pinned.digest)
    assert (fresh["state"], fresh["moved"]) == ("stale", "revision") and fresh["now"] != digest
    with pytest.raises(EvidenceRefused) as refusal:
        rack.pin(narrower)
    assert (refusal.value.code, refusal.value.reason) == ("stale_target", "evidence_changed")

    (desk / "reports/import-formats.md").unlink()
    gone = check_freshness(rack.sources, narrower)
    assert (gone["moved"], gone["now"]) == ("revision", None)


def test_an_answer_alone_can_be_reviewed(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Which one is faster?")
    a.say("The second.")
    pinned = rack.pin()
    assert [item["kind"] for item in pinned.packet["evidence"]] == ["request", "reply"]
    assert pinned.packet["target"]["revision"] == pinned.packet["evidence"][1]["digest"]


# ── What was not changed ──────────────────────────────────────────────────────────────────────────────────────────


#: `changed_files` as (over, complete, whole_work).
WHOLE, TURN_ONLY, NOT_SURE = ("turn", True, True), ("turn", True, False), ("turn", False, False)


def worth(pinned: evidence.PinnedEvidence) -> tuple[str, bool, bool]:
    said = pinned.packet["changed_files"]
    return said["over"], said["complete"], said["whole_work"]


def turned(rack: Rack, during=lambda _a: None, **more) -> tuple[str, bool, bool]:
    """What the list is worth after a first turn that changed one file and did `during` beside it."""
    a = rack.agent(**more)
    a.ask("Change it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    during(a)
    a.say("Done.")
    return worth(rack.pin())


def test_a_first_turn_from_a_base_branch_is_the_whole_work(rack: Rack) -> None:
    assert turned(rack) == WHOLE


def test_a_committed_turn_and_an_amended_one_are_the_whole_work(rack: Rack) -> None:
    def during(a: Agent) -> None:
        git(rack.repo, "switch", "-q", "-c", "fix/label")  # a new branch at the same commit moves nothing
        a.commit("-a")
        a.edit("src/rename.ts", "line 21\n", "line twenty-one\n")
        a.commit("-a", "--amend")
        a.call("Bash", {"command": "npx vitest run"}, "1 passed", {"stdout": "1 passed"})

    assert turned(rack, during) == WHOLE


def test_an_omission_that_names_its_file_hides_nothing(rack: Rack) -> None:
    def during(a: Agent) -> None:
        a.write(".env", "API_TOKEN=x\n")
        (rack.repo / "logo.bin").write_bytes(b"\0\1" * 40)
        (rack.repo / "made.ts").write_text("made();\n", encoding="utf-8")

    assert turned(rack, during) == WHOLE
    assert omitted(rack.pin()) == {(".env", "secret"), ("logo.bin", "missing"), ("made.ts", "missing")}


def outside(a: Agent) -> None:
    a.call("Write", {}, result={"type": "create", "filePath": str(a.rack.repo.parent / "away.ts"), "content": "a"})


def many(a: Agent) -> None:
    for n in range(80):
        (a.rack.repo / f"made{n:02}.ts").write_text("x", encoding="utf-8")


def a_secret_name(a: Agent) -> None:
    (a.rack.repo / f"{TOKEN}.ts").write_text("x", encoding="utf-8")


def a_long_name(a: Agent) -> None:
    folder = a.rack.repo / ("d" * 120)
    folder.mkdir()
    (folder / ("f" * 120)).write_text("x", encoding="utf-8")


def thrown_away(a: Agent) -> None:
    a.commit("-a")
    git(a.rack.repo, "reset", "-q", "--hard", "HEAD~1")


def pulled(a: Agent) -> None:
    git(a.rack.repo, "stash", "-q")
    git(a.rack.repo, "commit", "-q", "--allow-empty", "-m", "Somebody else's")
    git(a.rack.repo, "stash", "pop", "-q")


def merged(a: Agent) -> None:
    git(a.rack.repo, "commit", "-q", "-a", "-m", "Mine", at=time.time() - 900)
    git(a.rack.repo, "switch", "-q", "-c", "other", "HEAD~1")
    git(a.rack.repo, "commit", "-q", "--allow-empty", "-m", "Theirs", at=time.time() - 1800)
    git(a.rack.repo, "switch", "-q", "main")
    git(a.rack.repo, "merge", "-q", "--no-ff", "--no-commit", "other")
    a.commit()


def a_submodule(a: Agent) -> None:
    (a.rack.repo / ".gitmodules").write_text("", encoding="utf-8")


def a_repository_inside(a: Agent) -> None:
    git(a.rack.repo, "init", "-q", "vendored")
    (a.rack.repo / "vendored/x").write_text("x", encoding="utf-8")


def more_files_than_said(a: Agent) -> None:
    diff = {"files": [], "changedFiles": [], "moreFiles": 3}
    a.call("Bash", {"command": "make all"}, "", {"stdout": "", "bashEditDiff": diff})


def no_reflog(a: Agent) -> None:
    shutil.rmtree(a.rack.repo / ".git/logs")


def an_edit_with_no_result(a: Agent) -> None:
    given = {"type": "tool_use", "id": "left-open", "name": "Edit", "input": {"file_path": str(a.rack.repo / "src/board.ts")}}
    a._entry("assistant", [given], message={"id": "m-left-open"})


@pytest.mark.parametrize(
    "during",
    [
        outside,
        many,
        a_secret_name,
        a_long_name,
        thrown_away,
        pulled,
        merged,
        a_submodule,
        a_repository_inside,
        more_files_than_said,
        an_edit_with_no_result,
        no_reflog,
        pytest.param(lambda a: a.start("npm run watch"), id="a command with no result"),
        pytest.param(lambda a: a.start("npm run watch", "task-1"), id="a command still running"),
        pytest.param(lambda a: a.call("Agent", {"prompt": "Do it"}), id="a subagent"),
        pytest.param(lambda a: a.call("SendMessage", {"to": "x"}), id="another agent"),
        pytest.param(lambda a: a.call("Bash", {"command": "git worktree add ../b"}), id="another checkout"),
        pytest.param(lambda a: a.call("Write", {}, result={"type": "create", "filePath": "b.ts", "content": ""}), id="no path"),
    ],
)
def test_a_list_that_may_miss_a_file_is_not_complete(rack: Rack, during) -> None:
    assert turned(rack, during) == NOT_SURE


@pytest.mark.parametrize(
    "refused",
    [("status",), ("log", "-g"), ("diff-tree",)],
    ids=" ".join,
)
def test_git_that_does_not_answer_makes_no_list_complete(rack: Rack, refused: tuple[str, ...]) -> None:
    def silent(root: str, *args: str, limit: int = evidence.FILE_MAX_BYTES) -> bytes | None:
        return None if args[: len(refused)] == refused else evidence.run_git(root, *args, limit=limit)

    rack.sources = replace(rack.sources, git=silent)
    a = rack.agent()
    a.ask("Change it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.commit("-a")
    a.say("Done.")
    offer = rack.offer()
    if offer["state"] == "ready":
        assert worth(rack.pin()) == NOT_SURE
    else:
        assert offer["state"] in ("narrow", "none"), "or it is not offered as a whole turn"


@pytest.mark.parametrize("count", ["ran_tests", "edited_files"])
def test_what_the_tracker_saw_and_this_reading_did_not_is_a_doubt(
    rack: Rack, monkeypatch: pytest.MonkeyPatch, count: str
) -> None:
    a = rack.agent()
    a.ask("Look at it")
    a.say("Looked.")
    assert worth(rack.pin()) == WHOLE
    seen = rack.tracker.turn_trace(a.name)
    monkeypatch.setattr(rack.tracker, "turn_trace", lambda _name: {**seen, count: 1})
    assert worth(rack.pin()) == NOT_SURE


@pytest.mark.parametrize(
    ("tool", "expected"),
    [("Read", ("turn", True)), ("WebSearch", ("turn", True)), ("Bash", ("turn", False)), ("mcp__files__save", ("turn", False))],
)
def test_with_no_git_only_tools_that_write_nothing_leave_the_list_complete(
    rack: Rack, tmp_path: Path, tool: str, expected: tuple[str, bool]
) -> None:
    desk = tmp_path.resolve() / "desk"
    desk.mkdir()
    a = rack.agent(cwd=desk)
    a.ask("Compare them. Change no code.")
    a.call(tool, {"command": "ls"} if tool == "Bash" else {})
    a.write("report.md", "A is better.\n")
    a.say("A.")
    over, complete, whole = worth(rack.pin())
    assert (over, complete) == expected and not whole, "no git says what was there before"


def test_a_scope_narrower_than_the_turn_says_so(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Change it, and write a report")
    a.write("reports/label.md", "Kept.\n")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    git(rack.repo, "add", "-A")
    sha = a.commit()
    a.say("Done.")
    target = rack.offer()["target"]
    assert worth(rack.pin(target)) == WHOLE
    assert worth(rack.pin({**target, "scope": "commit", "revision": sha})) == ("commit", True, False)
    offered = evidence._capture(rack.sources, evidence._read(rack.sources, A))
    for scope in ("artifact", "reply"):
        packet, _provenance = evidence._packet(offered, scope, "sha256:" + "0" * 64)
        assert tuple(packet["changed_files"].values()) == NOT_SURE


def test_two_sessions_that_come_apart_leave_the_list_complete(rack: Rack) -> None:
    b = rack.agent("rs-dev-b", B)
    b.ask("Mine")

    def during(_a: Agent) -> None:
        b.edit("src/board.ts", "line 3\n", f"{FOREIGN}\n")
        b.say("Done.")

    assert turned(rack, during) == WHOLE
    assert omitted(rack.pin()) == {("src/board.ts", "unrelated")}


def earlier_turn(rack: Rack) -> None:
    rack.agents["rs-dev-a"].ask("First")
    rack.agents["rs-dev-a"].say("Yes.")


def cleared(rack: Rack) -> None:
    rack.agents["rs-dev-a"].ask("<command-name>/clear</command-name>")


def older_checklist(rack: Rack) -> None:
    rack.checklists.sync(A, "rs-dev-a", parse_markdown("# Work\n- [x] The changelog names the fix\n", "x"))


def older_dirt(rack: Rack) -> None:
    (rack.repo / "CHANGELOG.md").write_text("- The fix\n", encoding="utf-8")


def older_dirt_in_the_same_file(rack: Rack) -> None:
    text = (rack.repo / "src/rename.ts").read_text(encoding="utf-8")
    (rack.repo / "src/rename.ts").write_text(text.replace("line 2\n", "line two\n"), encoding="utf-8")


def older_commit(rack: Rack) -> None:
    git(rack.repo, "switch", "-q", "-c", "fix/label")
    older_dirt(rack)
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "Name the fix", at=time.time() - 60)


def unpushed_commit(rack: Rack) -> None:
    git(rack.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    older_dirt(rack)
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "Name the fix", at=time.time() - 60)


@pytest.mark.parametrize(
    "before",
    [earlier_turn, cleared, older_checklist, older_dirt, older_dirt_in_the_same_file, older_commit, unpushed_commit],
)
def test_a_turn_with_earlier_work_is_complete_for_the_turn_only(rack: Rack, before) -> None:
    """The trap: the changelog named the fix before this turn began. The turn's list lacks it and refutes nothing."""
    a = rack.agent()
    before(rack)
    time.sleep(0.02)
    a.ask("Change it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Done.")
    pinned = rack.pin()
    assert worth(pinned) == TURN_ONLY
    assert "CHANGELOG.md" not in json.dumps(pinned.packet), "and it is not told of a file it cannot see"


def test_a_checklist_and_a_pushed_base_from_this_turn_are_no_earlier_work(rack: Rack) -> None:
    git(rack.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert turned(rack, lambda _a: older_checklist(rack)) == WHOLE


def test_a_summary_of_an_older_conversation_is_not_a_beginning(rack: Rack) -> None:
    a = rack.agent()
    a.ask("This session is being continued from a previous conversation.", isCompactSummary=True)
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Done.")
    assert worth(rack.pin()) == TURN_ONLY


def test_a_session_compacted_while_idle_still_offers_its_finished_turn(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Change it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Done.")
    before = rack.offer()
    assert before["state"] == "ready"
    a.ask("This session is being continued from a previous conversation.", isCompactSummary=True)
    assert rack.offer() == before


def test_a_transcript_that_was_cut_before_the_turn_may_hold_an_earlier_one(rack: Rack, monkeypatch: pytest.MonkeyPatch) -> None:
    a = rack.agent()
    a.say("x" * 20_000)
    a.ask("Change it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Done.")
    monkeypatch.setattr(evidence, "TRANSCRIPT_MAX_BYTES", 12_000)
    assert worth(rack.pin()) == TURN_ONLY


def test_a_doubt_of_either_reading_is_kept(rack: Rack, monkeypatch: pytest.MonkeyPatch) -> None:
    assert turned(rack) == WHOLE
    target, real, readings = rack.offer()["target"], evidence._packet, []

    def second_doubts(*given):
        packet, provenance = real(*given)
        readings.append(packet)
        if len(readings) == 2:
            packet["changed_files"].update(complete=False, whole_work=False)
        return packet, provenance

    monkeypatch.setattr(evidence, "_packet", second_doubts)
    assert worth(rack.pin(target)) == NOT_SURE and len(readings) == 2


def test_the_list_never_moves_a_reviews_digest(rack: Rack) -> None:
    """So a review stored before the field is as fresh as it was."""
    turned(rack)
    pinned = rack.pin()
    older = {name: value for name, value in pinned.packet.items() if name != "changed_files"}
    assert packet_issue(older) is None and evidence_digest(older["evidence"]) == pinned.digest
    assert check_freshness(rack.sources, older["target"], pinned.digest)["state"] == "current"


# ── Two sessions, one checkout ────────────────────────────────────────────────────────────────────────────────────


def test_edits_of_two_sessions_in_one_file_come_apart(rack: Rack) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    a.ask("Change line 20")
    b.edit("src/rename.ts", "line 5\n", f"{FOREIGN} 1\n{FOREIGN} 2\n")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    b.edit("src/rename.ts", "line 24\n", f"{FOREIGN} 3\n")
    b.edit("src/board.ts", "line 9\n", f"{FOREIGN} 4\n")
    a.say("Changed.")
    pinned = rack.pin()
    assert texts(pinned, "change") == {"src/rename.ts": "@@ -21,1 +21,1 @@\n-line 20\n+line twenty"}
    assert omitted(pinned) == {("src/rename.ts", "unrelated"), ("src/board.ts", "unrelated")}


def test_an_edit_written_over_makes_the_operator_choose(rack: Rack) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    a.ask("Change line 20")
    a.edit("src/board.ts", "line 3\n", "line three\n")
    sha = a.commit("src/board.ts", at=time.time() - 600)
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.write("notes.md", "What changed.\n")
    b.edit("src/rename.ts", "line twenty\n", f"{FOREIGN}\n")
    a.say("Changed.")

    offer = rack.offer()
    assert (offer["state"], offer["why"]) == ("narrow", "shared_checkout")
    assert [one["target"]["scope"] for one in offer["choices"]] == ["commit", "artifact", "reply"]
    assert offer["choices"][0]["includes"] == "The commit this turn made"
    whole = {**choice(offer, "commit"), "scope": "turn"}
    with pytest.raises(EvidenceRefused) as refusal:
        rack.pin(whole)
    assert (refusal.value.code, refusal.value.offer) == ("needs_scope", offer)

    commit = rack.pin(choice(offer, "commit"))
    assert commit.packet["target"]["revision"] == sha
    assert list(texts(commit, "change")) == ["src/board.ts"]
    assert {("src/rename.ts", "unrelated"), ("notes.md", "missing")} <= omitted(commit)
    reply = rack.pin(choice(offer, "reply"))
    assert [item["kind"] for item in reply.packet["evidence"]] == ["request", "reply"]
    assert ("Every file change of this turn", "missing") in omitted(reply)
    artifact = rack.pin(choice(offer, "artifact"))
    assert texts(artifact, "artifact") == {"notes.md": "What changed.\n"}


def test_a_commit_that_swept_in_another_sessions_work_shows_only_ours(rack: Rack) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    b.edit("src/rename.ts", "line 24\n", f"{FOREIGN} 1\n")
    b.edit("src/board.ts", "line 9\n", f"{FOREIGN} 2\n")
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.commit("-a")
    a.call("Bash", {"command": "npx vitest run"}, "1 passed", {"stdout": "1 passed"})
    a.say("Changed.")
    pinned = rack.pin()
    assert texts(pinned, "change") == {"src/rename.ts": "@@ -20 +20 @@\n-line 20\n+line twenty"}
    assert omitted(pinned) == {("src/rename.ts", "unrelated"), ("src/board.ts", "unrelated")}


def test_a_commit_beside_a_session_nobody_can_read_shows_only_ours(rack: Rack) -> None:
    a = rack.agent()
    rack.agent("rs-dev-b", B)  # a live row, no transcript: a Codex session, say
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    (rack.repo / "src/board.ts").write_text(BASE.replace("line 9\n", f"{FOREIGN}\n"), encoding="utf-8")
    a.commit("-a")
    a.say("Changed.")
    pinned = rack.pin()
    assert set(texts(pinned, "change")) == {"src/rename.ts"}
    assert omitted(pinned) == {("src/board.ts", "unrelated")}


def test_a_commit_with_nothing_of_ours_is_not_offered(rack: Rack) -> None:
    a = rack.agent()
    rack.agent("rs-dev-b", B)
    a.ask("Commit it")
    (rack.repo / "src/board.ts").write_text(BASE.replace("line 9\n", f"{FOREIGN}\n"), encoding="utf-8")
    sha = a.commit("-a")
    a.say("Committed.")
    offer = rack.offer()
    assert offer["state"] == "narrow" and offer["why"] == "shared_checkout"
    assert [one["target"]["scope"] for one in offer["choices"]] == ["reply"]
    pinned = rack.pin(choice(offer, "reply"))
    with pytest.raises(EvidenceRefused) as refused:
        collect_evidence(rack.sources, {**pinned.packet["target"], "scope": "commit", "revision": sha})
    assert refused.value.code == "stale_target"


def test_a_commit_alone_in_the_checkout_is_shown_whole(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Commit it")
    (rack.repo / "src/board.ts").write_text(BASE.replace("line 9\n", "line nine\n"), encoding="utf-8")
    a.commit("-a")
    a.say("Committed.")
    pinned = rack.pin()
    assert " line 8\n-line 9\n+line nine\n line 10" in texts(pinned, "change")["src/board.ts"] and omitted(pinned) == set()


def test_a_commit_that_swept_in_what_nobody_explains_shows_only_ours(rack: Rack) -> None:
    a = rack.agent()
    rack.agent("rs-dev-b", B)  # its transcript is not read, so it claims nothing
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    file = rack.repo / "src/rename.ts"
    file.write_text(file.read_text(encoding="utf-8").replace("line 24\n", f"{FOREIGN}\n"), encoding="utf-8")
    (rack.repo / "tests").mkdir()
    (rack.repo / "tests/other.test.ts").write_text(FOREIGN, encoding="utf-8")
    git(rack.repo, "add", "-A")
    a.commit()
    a.call("Bash", {"command": "npx vitest run tests/other.test.ts"}, "1 passed", {"stdout": "1 passed"})
    a.say("Changed.")
    pinned = rack.pin()
    assert texts(pinned, "change") == {"src/rename.ts": "@@ -20 +20 @@\n-line 20\n+line twenty"}
    assert omitted(pinned) == {("src/rename.ts", "unrelated"), ("tests/other.test.ts", "unrelated")}


def test_what_a_session_left_behind_before_the_turn_is_not_ours_once_committed(rack: Rack) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    b.edit("src/board.ts", "line 9\n", f"{FOREIGN}\n")
    b.row["live"] = False
    os.utime(b.transcript, (time.time() - 900, time.time() - 900))
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.commit("-a")
    a.say("Changed.")
    assert omitted(rack.pin()) == {("src/board.ts", "unrelated")}


@pytest.mark.parametrize("why", ["unreadable", "clipped"])
def test_a_record_that_cannot_be_read_is_not_a_record_of_nothing(rack: Rack, monkeypatch: pytest.MonkeyPatch, why: str) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    (rack.repo / "src/board.ts").write_text(FOREIGN, encoding="utf-8")
    b.say("x" * 5000)
    b.say("Done.")
    a.say("Changed.")
    b.row["live"] = False
    assert rack.offer()["state"] == "ready"
    read = evidence._tail

    def tail(path: str, most: int) -> tuple[list[bytes], bool]:
        if path == str(b.transcript) and why == "unreadable":
            raise PermissionError
        return read(path, most)

    monkeypatch.setattr(evidence, "_tail", tail)
    monkeypatch.setattr(evidence, "CLAIMS_MAX_BYTES", 1000)
    assert rack.offer()["state"] == "narrow"


def test_an_unseen_write_during_a_shell_command_is_not_ours(rack: Rack) -> None:
    a = rack.agent()
    rack.agent("rs-dev-b", B)  # no transcript: what it wrote while the command ran is in the command's own diff
    a.ask("Change line 20")
    a.shell_edit("src/rename.ts", "line 20", FOREIGN)
    a.say("Changed.")
    offer = rack.offer()
    assert offer["state"] == "narrow" and FOREIGN not in json.dumps(offer)
    a.ask("Commit it")
    a.commit("-a")
    a.say("Committed.")
    assert [one["target"]["scope"] for one in rack.offer()["choices"]] == ["reply"]


def test_another_sessions_subagent_is_unseen_too(rack: Rack) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    a.ask("Change it")
    a.shell_edit("src/rename.ts", "line 20", "line twenty")
    b.say("Not started.")
    a.say("Changed.")
    assert rack.offer()["state"] == "ready", "its whole record is read, and it wrote nothing"
    b.call("Agent", {"prompt": "Do it"})
    b.say("Started.")
    a.ask("Change more")
    a.shell_edit("src/rename.ts", "line 3\n", f"{FOREIGN}\n")
    a.say("Changed.")
    assert rack.offer()["state"] == "narrow"


@pytest.mark.parametrize("here", [True, False])
def test_an_ended_session_that_only_used_subagents_is_unseen_too(rack: Rack, tmp_path: Path, here: bool) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B, cwd=rack.repo if here else tmp_path)
    a.ask("Change it")
    b.ask("Do the other thing")
    b.call("Agent", {"prompt": "Do it"})
    a.shell_edit("src/rename.ts", "line 20\n", f"{FOREIGN}\n")
    b.say("It did it.")
    b.row["live"] = False
    a.say("Changed.")
    offer = rack.offer()
    assert offer["state"] == ("narrow" if here else "ready"), "a session of another repository is nobody here"
    if here:
        rack.pin(choice(offer, "reply"))


@pytest.mark.parametrize(("behind", "state"), [(0.004, "narrow"), (0.03, "ready")])
def test_an_ended_session_is_here_until_its_last_write_by_a_coarse_file_clock(rack: Rack, behind: float, state: str) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    a.ask("Change it")
    b.ask("Do the other thing")
    b.call("Agent", {"prompt": "Do it"})
    a.shell_edit("src/rename.ts", "line 20\n", f"{FOREIGN}\n")
    edited = json.loads(a.transcript.read_text(encoding="utf-8").splitlines()[-2])  # the call, not its result
    b.say("It did it.")
    b.row["live"] = False
    a.say("Changed.")
    # A Linux file clock moves once a tick: the last write, made after the edit, can carry a time from before it.
    last = entry_epoch(edited["timestamp"]) - behind
    os.utime(b.transcript, (last, last))
    assert rack.offer()["state"] == state


def test_a_change_just_after_the_prompt_is_in_the_turn_by_a_coarse_file_clock(rack: Rack) -> None:
    a = rack.agent()
    board = rack.repo / "src/board.ts"
    board.write_text(BASE.replace("line 9\n", f"{FOREIGN}\n"), encoding="utf-8")
    a.ask("Change line 20", at=board.stat().st_ctime + 0.004)
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Changed.")
    assert omitted(rack.pin()) == {("src/board.ts", "missing")}


@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize("task", [None, "bash_1"])
def test_a_command_of_another_session_with_no_end_is_unseen(rack: Rack, task: str | None, live: bool) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    a.ask("Change it")
    a.shell_edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Changed.")
    b.start("npm run generate", task)
    b.row["live"] = live
    assert rack.offer()["state"] == "ready", "what ran before it started is not its work"
    # The last thing an ended session wrote down is the start of the command, long before this turn.
    os.utime(b.transcript, (time.time() - 900, time.time() - 900))
    a.ask("Change more")
    a.shell_edit("src/rename.ts", "line 3\n", f"{FOREIGN}\n")
    a.say("Changed.")
    offer = rack.offer()
    assert (offer["state"], offer["why"]) == ("narrow", "shared_checkout")
    rack.pin(choice(offer, "reply"))


@pytest.mark.parametrize("task", [None, "bash_1"])
def test_what_an_ended_sessions_command_left_is_not_ours_once_committed(rack: Rack, task: str | None) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    b.start("npm run generate", task)
    b.row["live"] = False
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    (rack.repo / "src/board.ts").write_text(BASE.replace("line 9\n", f"{FOREIGN}\n"), encoding="utf-8")
    a.commit("-a")
    a.say("Changed.")
    pinned = rack.pin()
    assert set(texts(pinned, "change")) == {"src/rename.ts"} and omitted(pinned) == {("src/board.ts", "unrelated")}


@pytest.mark.parametrize("live", [True, False])
def test_a_command_of_another_session_that_ended_is_not_unseen(rack: Rack, live: bool) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    b.call("Bash", {"command": "npm test"}, "1 passed", {"stdout": "1 passed"})
    b.call("Bash", {"command": "npm publish"}, f"{evidence.REJECT_MARKER}.", is_error=True)  # it never ran
    b.start("npm run build", "bash_1")
    b.start("npm run docs", "bash_2")
    b.notified("bash_1")
    b.queued(notice("bash_2", "killed"), "task-notification")
    b.say("Done.")
    b.row["live"] = live
    a.ask("Change it")
    a.shell_edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Changed.")
    assert "+line twenty" in texts(rack.pin(), "change")["src/rename.ts"]


@pytest.mark.parametrize("why", ["asked", "quoted", "typed", "queued", "printed", "running", "another", "later"])
def test_only_claude_codes_own_word_ends_a_background_command(rack: Rack, why: str) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    b.start("npm run generate", "bash_1")
    if why == "asked":
        b.ask(notice("bash_1"), turnOrigin="human")
    elif why == "quoted":
        b.ask(f"What is this? {notice('bash_1')}")
    elif why == "typed":  # by a person, during the turn
        b.queued(notice("bash_1"), "human")
    elif why == "queued":  # says nothing of who wrote it
        b._entry("queue-operation", "", operation="enqueue", content=notice("bash_1"))
    elif why == "printed":
        b.call("Bash", {"command": "cat log"}, notice("bash_1"), {"stdout": notice("bash_1")})
    elif why == "running":
        b.notified("bash_1", "running")
    elif why == "another":
        b.notified("bash_2")
    else:  # over, but only after this turn's command
        b.notified("bash_1", at=time.time() + 60)
    a.ask("Change it")
    a.shell_edit("src/rename.ts", "line 20\n", f"{FOREIGN}\n")
    a.say("Changed.")
    offer = rack.offer()
    assert offer["state"] == "narrow" and FOREIGN not in json.dumps(offer)


def test_an_old_session_with_a_command_left_open_claims_no_file_of_this_turn(rack: Rack) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    b.edit("src/rename.ts", "line 24\n", "line 24b\n")
    git(rack.repo, "commit", "-q", "-a", "-m", "Theirs")
    b.start("npm run watch", "bash_1")
    b.row["live"] = False
    os.utime(b.transcript, (time.time() - 900, time.time() - 900))
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Changed.")
    pinned = rack.pin()
    assert " line 19" in texts(pinned, "change")["src/rename.ts"] and omitted(pinned) == set()


def test_a_session_that_started_after_the_command_did_not_write_during_it(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Change line 20")
    a.shell_edit("src/rename.ts", "line 20", "line twenty")
    a.say("Changed.")
    pinned = rack.pin()
    rack.agent("rs-dev-b", B).row["created_at"] = time.time() + 5
    assert check_freshness(rack.sources, pinned.packet["target"], pinned.digest)["state"] == "current"
    assert "+line twenty" in texts(rack.pin(), "change")["src/rename.ts"]


@pytest.mark.parametrize("here", [True, False])
def test_an_old_record_too_long_to_read_leaves_its_part_of_a_commit_out(
    rack: Rack, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, here: bool
) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B, cwd=rack.repo if here else tmp_path)
    b.ask("Do the other thing")
    if here:
        b.edit("src/board.ts", "line 9\n", f"{FOREIGN}\n")
    else:  # a long session of another repository is nobody here
        (rack.repo / "src/board.ts").write_text(BASE.replace("line 9\n", "line nine\n"), encoding="utf-8")
    b.say("x" * 20_000)
    b.row["live"] = False
    os.utime(b.transcript, (time.time() - 900, time.time() - 900))
    monkeypatch.setattr(evidence, "CLAIMS_MAX_BYTES", 10_000)
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.commit("-a")
    a.say("Changed.")
    assert omitted(rack.pin()) == ({("src/board.ts", "unrelated")} if here else set())


def test_a_session_that_comes_or_goes_does_not_make_a_commit_stale(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.commit("-a")
    a.say("Changed.")
    alone = rack.pin()
    b = rack.agent("rs-dev-b", B)
    shared = rack.pin()
    assert alone.digest != shared.digest
    assert check_freshness(rack.sources, alone.packet["target"], alone.digest)["state"] == "current"
    b.row["live"] = False
    assert check_freshness(rack.sources, shared.packet["target"], shared.digest)["state"] == "current"


def test_a_test_another_session_wrote_is_not_read_for_ours(rack: Rack) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Write a test")
    b.write("tests/other.test.ts", f"// {FOREIGN}\n")
    git(rack.repo, "add", "-A")
    b.commit(at=time.time() - 600)
    a.ask("Run it")
    a.call("Bash", {"command": "npx vitest run tests/other.test.ts"}, "1 passed", {"stdout": "1 passed"})
    a.say("It passes.")
    assert ("tests/other.test.ts", "unrelated") in omitted(rack.pin())


def test_a_change_no_transcript_explains_is_ambiguous_only_beside_another_session(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    (rack.repo / "src/board.ts").write_text(FOREIGN, encoding="utf-8")
    a.say("Changed.")
    assert rack.offer()["state"] == "ready"
    rack.agent("rs-dev-b", B)  # it wrote nothing down: a shell, or a CLI whose transcript is not read
    offer = rack.offer()
    assert (offer["state"], [one["target"]["scope"] for one in offer["choices"]]) == ("narrow", ["reply"])
    rack.agents["rs-dev-b"].row["cwd"] = str(rack.claude)
    assert rack.offer()["state"] == "ready"


def test_a_session_that_ended_still_owns_what_it_wrote(rack: Rack) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    a.ask("Change line 20")
    b.ask("Do the other thing")
    b.edit("src/rename.ts", "line 24\n", f"{FOREIGN}\n")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Changed.")
    b.row["live"] = False
    assert ("src/rename.ts", "unrelated") in omitted(rack.pin())


def test_a_shell_edit_that_ran_beside_another_write_is_not_certain(rack: Rack) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    a.ask("Change line 20")
    b.ask("Do the other thing")
    file, now = rack.repo / "src/rename.ts", time.time()
    after = BASE.replace("line 20\n", "line twenty\n").replace("line 24\n", f"{FOREIGN}\n")
    file.write_text(after, encoding="utf-8")
    ours = {"files": [{"filePath": str(file), "hunks": patch(BASE, after)}], "changedFiles": [str(file)]}
    theirs = {"filePath": str(file), "structuredPatch": patch(BASE, BASE.replace("line 24\n", f"{FOREIGN}\n"))}
    a.call("Bash", {"command": "sed -i s/20/twenty/ src/rename.ts"}, "", {"stdout": "", "bashEditDiff": ours}, at=now)
    b.call("Edit", {"file_path": str(file)}, result=theirs, at=now)
    a.say("Changed.")
    offer = rack.offer()
    assert (offer["state"], offer["why"]) == ("narrow", "shared_checkout")
    rack.pin(choice(offer, "reply"))


def test_two_commits_in_one_second_are_told_apart_by_what_was_printed(rack: Rack) -> None:
    a, b = rack.agent(), rack.agent("rs-dev-b", B)
    b.ask("Do the other thing")
    a.ask("Change line 20")
    at = time.time() - 600
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    ours = a.commit("src/rename.ts", at=at)
    b.edit("src/board.ts", "line 9\n", f"{FOREIGN}\n")
    b.commit("src/board.ts", at=at)
    a.say("Changed.")
    offer = rack.offer()
    assert [one["target"]["scope"] for one in offer["choices"]] == ["reply"], "a quiet commit proves nothing here"
    a.ask("Say which")
    a.call("Bash", {"command": "git commit -m x"}, f"[main {ours[:9]}] x", {"stdout": ""}, at=at)
    a.say("That one.")
    assert rack.pin().packet["target"]["revision"] == ours


# ── Who: identity, twice ──────────────────────────────────────────────────────────────────────────────────────────


def finished(rack: Rack) -> Agent:
    a = rack.agent()
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Changed.")
    return a


@pytest.mark.parametrize("state", ["busy", "attention", "background", "unknown"])
def test_only_a_finished_turn_is_offered(rack: Rack, state: str) -> None:
    a = finished(rack)
    target = rack.offer()["target"]
    a.row["state"] = state
    assert rack.offer() == {"state": "none", "reason": "busy"}
    with pytest.raises(EvidenceRefused) as refusal:
        rack.pin(target)
    assert (refusal.value.code, refusal.value.offer) == ("not_finished", {"state": "none", "reason": "busy"})


def test_a_prompt_the_tracker_has_not_heard_of_is_a_turn_that_is_not_over(rack: Rack) -> None:
    a = finished(rack)
    opened = {"type": "user", "uuid": "late", "message": {"content": "One more thing"}}
    with a.transcript.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(opened) + "\n")
    assert rack.offer() == {"state": "none", "reason": "busy"}


def test_what_has_no_finished_turn_says_why(rack: Rack) -> None:
    a = rack.agent()
    assert rack.offer() == {"state": "none", "reason": "no_transcript"}
    a.ask("Change it")
    assert rack.offer() == {"state": "none", "reason": "no_turn"}
    a.call("Bash", {"command": "ls"})
    assert rack.offer() == {"state": "none", "reason": "no_turn"}, "it was stopped after a tool"
    a.say("You've hit your limit", model="<synthetic>")
    lines = a.transcript.read_text(encoding="utf-8").splitlines()
    lines[-1] = json.dumps({**json.loads(lines[-1]), "isApiErrorMessage": True})
    a.transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert rack.offer() == {"state": "none", "reason": "no_turn"}, "an error notice is no reply"
    a.row["fresh"] = True
    assert rack.offer() == {"state": "none", "reason": "no_turn"}


@pytest.mark.parametrize("kind", ["antigravity", "shell"])
def test_a_session_of_another_client_is_unsupported_and_not_unreadable(rack: Rack, kind: str) -> None:
    a = finished(rack)
    a.row["profile"] = "other"
    target = rack.offer()["target"]
    kinds = {"other": kind, "main": "claude"}
    sources = replace(rack.sources, kind_of=lambda profile: kinds.get(str(profile)))
    assert resolve_target(sources, A) == {"state": "none", "reason": "unsupported_client"}
    assert check_freshness(sources, target)["state"] == "unknown"
    a.row["fresh"] = True
    assert resolve_target(sources, A)["reason"] == "unsupported_client", "its first turn would not change it"
    a.row["fresh"] = False
    for known in ("main", "a profile that was removed", None):
        a.row["profile"] = known
        assert resolve_target(sources, A)["state"] == "ready", known


def test_a_transcript_that_is_gone_is_missing_evidence(rack: Rack) -> None:
    a = finished(rack)
    pinned = rack.pin()
    kept = json.dumps(pinned.packet)
    a.transcript.unlink()
    assert rack.offer() == {"state": "none", "reason": "no_transcript"}
    with pytest.raises(EvidenceRefused) as refusal:
        rack.pin(pinned.packet["target"])
    assert refusal.value.reason == "evidence_missing"
    assert check_freshness(rack.sources, pinned.packet["target"])["state"] == "unknown"
    assert json.dumps(pinned.packet) == kept, "what was pinned needs nothing of its source"


def test_a_session_under_the_same_name_is_another_session(rack: Rack) -> None:
    a = finished(rack)
    target = rack.offer()["target"]
    a.row["lineage"] = {"id": B}
    for call in (lambda: rack.offer(), lambda: rack.pin(target)):
        with pytest.raises(EvidenceRefused) as refusal:
            call()
        assert (refusal.value.code, refusal.value.offer) == ("unknown_session", None)
    assert check_freshness(rack.sources, target)["state"] == "unknown"


def test_a_transcript_of_another_conversation_is_not_read(rack: Rack) -> None:
    finished(rack)
    sources = replace(rack.sources, conversation_of=lambda name: "another-conversation")
    assert resolve_target(sources, A) == {"state": "none", "reason": "no_transcript"}


@pytest.mark.parametrize("what", ["replaced", "prompted", "edited", "committed", "closed"])
def test_nothing_is_pinned_when_the_session_moves_between_the_two_readings(rack: Rack, what: str) -> None:
    a = finished(rack)
    target = rack.offer()["target"]
    calls = count(1)

    def move() -> None:
        if what == "replaced":
            a.row["lineage"] = {"id": B}
        elif what == "prompted":
            a.ask("One more thing")
        elif what == "edited":
            (rack.repo / "src/rename.ts").write_text("Another text\n", encoding="utf-8")
        elif what == "committed":
            a.commit("-a")
        else:
            rack.agents.clear()

    def rows() -> list[dict]:
        if next(calls) == 2:
            move()
        return [dict(agent.row) for agent in rack.agents.values()]

    with pytest.raises(EvidenceRefused) as refusal:
        collect_evidence(replace(rack.sources, rows=rows), target)
    assert refusal.value.reason in ("evidence_changed", "evidence_missing")


# ── Freshness ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_commit_is_stale_once_its_files_change_and_not_before(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Change line 20")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    first = a.commit("-a")
    a.say("Changed.")
    pinned = rack.pin()
    target = pinned.packet["target"]
    (rack.repo / "other.md").write_text("Somebody else's\n", encoding="utf-8")
    git(rack.repo, "add", "other.md")
    git(rack.repo, "commit", "-q", "-m", "Another file", at=time.time() + 60)
    assert check_freshness(rack.sources, target, pinned.digest)["state"] == "current"
    a.ask("And line 21")
    later = check_freshness(rack.sources, target, pinned.digest)
    assert (later["state"], later["moved"], later["now"]) == ("stale", "turn", first)
    a.edit("src/rename.ts", "line 21\n", "line twenty-one\n")
    second = a.commit("-a", at=time.time() + 120)
    a.say("Changed too.")
    moved = check_freshness(rack.sources, target, pinned.digest)
    assert (moved["state"], moved["moved"], moved["now"]) == ("stale", "revision", second)


def test_other_evidence_that_moved_is_said(rack: Rack) -> None:
    a = finished(rack)
    pinned = rack.pin()
    rack.checklists.sync(A, a.name, parse_markdown("- [ ] Something agreed later\n", "x"))
    fresh = check_freshness(rack.sources, pinned.packet["target"], pinned.digest)
    assert (fresh["state"], fresh["moved"]) == ("stale", "evidence")


# ── What never goes in, and what is cut ───────────────────────────────────────────────────────────────────────────


def test_secrets_are_removed_before_anything_is_digested(rack: Rack) -> None:
    a = rack.agent()
    a.ask(f"Use {TOKEN} for it")
    a.write("src/config.ts", f"export const url = 'https://u:{'p' * 9}@example.com';\nconst apiKey = 'q8f7-aa11-zz';\n")
    a.write(".env", f"API_TOKEN={TOKEN}\n")
    a.write("deploy.pem", FOREIGN)
    a.call("Bash", {"command": "pytest -q"}, f"1 passed\nAuthorization: Bearer {TOKEN}", {"stdout": ""})
    a.say(f"Done with {TOKEN}.")
    pinned = rack.pin()
    said = json.dumps(pinned.packet, ensure_ascii=False)
    for secret in (TOKEN, "p" * 9, "q8f7-aa11-zz"):
        assert secret not in said
    assert {(".env", "secret"), ("deploy.pem", "secret"), ("src/config.ts", "secret"), ("Final reply", "secret")} <= omitted(
        pinned
    )


def test_a_secret_split_by_a_cut_does_not_survive_in_part(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Say much")
    a.say("x " * 16_370 + TOKEN + " y" * 40_000)
    (reply,) = texts(rack.pin(), "reply").values()
    assert TOKEN[:12] not in reply


def test_a_secret_in_a_long_command_does_not_survive_its_cut(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Test it")
    head = len(evidence.CUT_MARK.encode())
    for at in ((1000 - head) * 2 // 3 - 12, 990):
        command = "pytest -q " + "x " * ((at - 10) // 2) + TOKEN + " y" * 900
        a.call("Bash", {"command": command}, "1 passed", {"stdout": "1 passed"})
    a.say("Tested.")
    pinned = rack.pin()
    assert TOKEN[:8] not in json.dumps(pinned.packet) and TOKEN[-8:] not in json.dumps(pinned.packet)
    assert "secret" in {reason for _, reason in omitted(pinned)}


@pytest.mark.parametrize(
    "unit",
    [
        "a",
        "a.",
        "a-",
        "eyJ-",
        "token",
        "token=",
        "token='",
        "token=&",
        "password=",
        "password='",
        'token="a ',
        'label="Auth:" ',
        'password="Password:" ',
        "token=\"a token='b ",
        'token="a token=\'b token=\\"c ',
        "auth: \"a client_secret='bcdefg' b\" ",
        "PRIVATE KEY ",
        "a://",
        "basic ",
        "<<x\n",
    ],
)
def test_a_file_of_anything_is_scrubbed_in_time(unit: str) -> None:
    text = "-----BEGIN " + (unit * evidence.FILE_MAX_BYTES)[: evidence.FILE_MAX_BYTES // 4] + "("
    began = time.process_time()
    scrub(text)
    evidence._shell(text)
    assert time.process_time() - began < 5, "the time grows faster than the text"


@pytest.mark.parametrize(
    "code",
    [
        "token = next_token(stream)",
        "const auth = headers.get('authorization');",
        "test_a_label_that_is_kept_when_a_session_is_renamed_twice",
        "src/components/AgentRack2/RenameDialog3/index",
        "a11c3f5b7d9e1a2b3c4d5e6f708192a3b4c5d6e7",
        "sha256:" + "ab12" * 16,
        "a0a0a0a0-0000-4000-8000-00000000000a",
        "a basic understanding of tokens",
        "password: string;",
        "password = config.password2",
        "password = read_password1(stream)",
        'password: "${DB_PASSWORD}"',
        'password: "<your password>"',
        "token: abcdef1234567890.decode()",
        "auth: \"say token='the word' and secret='${NAME}' here\"",
    ],
)
def test_code_is_not_mistaken_for_a_secret(code: str) -> None:
    assert scrub(code) == code


@pytest.mark.parametrize(
    "line",
    [
        'password: "hunter2-and-more"',
        '"client_secret": "' + KEY[:12] + '"',
        f"SESSION_TOKEN={KEY}",
        f"https://example.com/?token={KEY}&page=2",
        f"https://example.com/cb?token={KEY}&access_token={KEY_2}",
        f"https://example.com/cb?token_type=bearer&access_token={KEY_2}",
        f'auth: "send access_token={KEY_2} with it"',
        # A quoted sentence is kept, and what it quotes is read again, whatever marks it is in.
        f"auth: \"send client_secret='{KEY[:12]}' with it\"",
        f"auth: 'send client_secret=\"{KEY[:12]}\" with it'",
        f'auth: "send client_secret="{KEY[:12]}" with it"',
        f'"auth": "send client_secret=\\"{KEY[:12]}\\" with it"',
        f'auth: "the token: \'has api_key=\\"{KEY[:12]}\\" in it\' too"',
        f"auth: \"<client_secret='{KEY[:12]}'>\"",
        # And what stands beside a kept sentence is no part of it, however its marks can be paired.
        f'f(auth="enter the token:",secret="{KEY[:12]}")',
        f"f(auth='enter the token:',secret='{KEY[:12]}')",
        f'label="Auth:" token="{KEY[:12]}"',
        f'f(label="enter the token:",secret="{KEY[:12]}")',
        'label="Password:" password="hunter2"',
        "password=password='hunter2'",
        "AUTH_PASSWORD=hunter2",
        'private_key_passphrase = "several words 4 here"',
        "password=hunter2",
        "DB_PASSWORD: s3cr3t!x",
        'password: "$tr0ng-one"',
        'password: "{odd}1234"',
        '{\\"password\\": \\"hunter2x\\"}',
        'password = "with \\"quotes\\" in"',
        "-----BEGIN " + "RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
        "eyJhbGciOiJI" + ".eyJzdWIiOiIx" + ".abc",
        "key " + "ab12" * 16,
        "AgentRack2/" + "aB3dE5gH7jK9mN1pQ3rS5tU7vW9xY1zA",
        "aws " + "wJalrXUtnFEMI7K1MDENGbPxRfiCYzEXAMPLEKEY",
    ],
)
def test_what_looks_like_a_secret_goes(line: str) -> None:
    clean = scrub(line)
    assert evidence.REDACTED in clean and KEY[:12] not in clean and KEY_2 not in clean and "hunter2" not in clean
    assert scrub(clean) == clean


#: What stays: a sentence, a label, a place for a value, a call. Some end in a key's name, so that their last mark reads as
#: the first one of a value.
KEPT = (
    'auth="enter the token:"',
    "auth='enter the token:'",
    'label="Auth:"',
    "label='Password:'",
    'label="client_secret="',
    '\\"hint\\": \\"the api_key:\\"',
    'token="${NAME}"',
    'password: "<your password>"',
    "token = next_token(stream)",
    "password: string",
)
SECRETS = (
    (KEY[:12], 'secret="{}"'),
    (KEY[:12], "token: '{}'"),
    (KEY[:12], '\\"api_key\\": \\"{}\\"'),
    ("hunter2x", 'password="{}"'),
    ("hunter2x", "DB_PASSWORD={}"),
    ("two words 4x", "passphrase='{}'"),
    (KEY, "SESSION_TOKEN={}"),
    (TOKEN, "{}"),
    (KEY, "Authorization: Bearer {}"),
    ("p" * 9, "https://u:{}@example.com"),
    ("ab12" * 16, "{}"),
    ("q8f7", "-----BEGIN " + "PRIVATE KEY-----\n{}\n-----END " + "PRIVATE KEY-----"),
)


@pytest.mark.parametrize("kept", KEPT)
def test_a_secret_right_after_what_stays_goes(kept: str) -> None:
    for secret, form in SECRETS:
        for between in (",", " ", ";\n"):
            clean = scrub(kept + between + form.format(secret))
            assert clean.startswith(kept) and evidence.REDACTED in clean, (between, form)
            assert secret not in clean and scrub(clean) == clean, (between, form, clean)


def test_a_redaction_that_takes_in_an_older_one_is_still_named(rack: Rack) -> None:
    a = rack.agent()
    a.ask(f"password={evidence.REDACTED}hunter2x")
    a.say("Done.")
    pinned = rack.pin()
    assert "hunter2x" not in json.dumps(pinned.packet) and ("The operator's request", "secret") in omitted(pinned)


def test_no_link_leads_out_of_the_workspace(rack: Rack, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.md").write_text(FOREIGN, encoding="utf-8")
    a = rack.agent()
    a.ask("Write them down")
    a.write("notes.md", "Mine\n")
    (rack.repo / "notes.md").unlink()
    (rack.repo / "notes.md").symlink_to(outside / "private.md")
    a.call("Write", {}, result={"type": "create", "filePath": str(outside / "private.md"), "content": FOREIGN})
    (rack.repo / "shelf").symlink_to(outside)
    a.call("Write", {}, result={"type": "create", "filePath": str(rack.repo / "shelf/private.md"), "content": FOREIGN})
    a.call("Write", {}, result={"type": "create", "filePath": str(rack.repo / "../outside/private.md"), "content": FOREIGN})
    a.call("Write", {}, result={"type": "create", "filePath": str(rack.repo / ".git/hooks/x.md"), "content": FOREIGN})
    a.say("Written.")
    pinned = rack.pin()
    assert texts(pinned, "artifact") == {}
    assert ("5 files outside this session's workspace", "unreadable") in omitted(pinned)


def test_a_link_swapped_in_after_the_check_is_not_followed(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "real/a.md").write_text(FOREIGN, encoding="utf-8")
    (tmp_path / "dir").symlink_to(tmp_path / "real")
    (tmp_path / "file.md").symlink_to(tmp_path / "real/a.md")
    for rel in ("dir/a.md", "file.md"):
        with pytest.raises(OSError):
            evidence._read_inside(str(tmp_path), rel)
    assert evidence._read_inside(str(tmp_path), "real/none.md") is None


def test_a_long_reply_keeps_both_ends_and_says_so(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Explain")
    a.say("The first word. " + "More words. " * 9000 + "The last word.")
    pinned = rack.pin()
    (reply,) = texts(pinned, "reply").values()
    assert reply.startswith("The first word.") and reply.endswith("The last word.") and "cut here" in reply
    assert ("Final reply", "truncated") in omitted(pinned)
    assert pinned.packet["target"]["revision"] != pinned.packet["evidence"][1]["digest"], "the revision is of the whole reply"


def test_a_reply_the_model_did_not_finish_is_truncated(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Explain")
    a.say("The first half of", stop_reason="max_tokens")
    assert ("Final reply", "truncated") in omitted(rack.pin())


def test_a_turn_too_large_for_one_review_is_offered_in_parts(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Write a lot")
    a.write("src/one.ts", "one();\n")
    git(rack.repo, "add", "-A")
    sha = a.commit(at=time.time() - 600)
    for n in range(6):
        a.write(f"src/big{n}.ts", f"call({n});\n" * 8000)
    a.say("Written.")
    offer = rack.offer()
    assert (offer["state"], offer["why"]) == ("narrow", "too_large")
    assert choice(offer, "commit")["revision"] == sha
    whole = evidence._capture(rack.sources, evidence._read(rack.sources, A))
    with pytest.raises(EvidenceRefused) as refusal:
        rack.pin({**choice(offer, "commit"), "scope": "turn", "revision": whole.revision()})
    assert (refusal.value.code, refusal.value.reason) == ("needs_scope", "evidence_too_large")
    rack.pin(choice(offer, "commit"))


def test_a_commit_of_too_many_files_is_not_read(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Generate them")
    for n in range(70):
        (rack.repo / f"src/made{n}.ts").write_text("x\n", encoding="utf-8")
    git(rack.repo, "add", "-A")
    a.commit()
    a.say("Generated.")
    asked = []

    def counted(root: str, *args: str, limit: int = evidence.FILE_MAX_BYTES) -> bytes | None:
        asked.append(args)
        return evidence.run_git(root, *args, limit=limit)

    rack.sources = replace(rack.sources, git=counted)
    offer = rack.offer()
    assert (offer["why"], [one["target"]["scope"] for one in offer["choices"]]) == ("too_large", ["reply"])
    assert len(asked) < 15


def test_a_turn_longer_than_what_is_read_is_offered_as_its_reply(rack: Rack, monkeypatch: pytest.MonkeyPatch) -> None:
    a = rack.agent()
    a.ask("Read a lot")
    a.call("Bash", {"command": "cat big"}, "x" * 20_000)
    a.say("Read.")
    monkeypatch.setattr(evidence, "TRANSCRIPT_MAX_BYTES", 4096)
    offer = rack.offer()
    assert (offer["state"], offer["why"], len(offer["choices"])) == ("narrow", "too_large", 1)
    assert texts(rack.pin(choice(offer, "reply")), "request") == {"The operator's request": "Read a lot"}


def test_many_omissions_are_counted_not_lost(rack: Rack) -> None:
    a = rack.agent()
    a.ask("Generate them")
    for n in range(80):
        (rack.repo / f"src/made{n:02}.ts").write_text("x", encoding="utf-8")
    a.say("Generated.")
    left = rack.pin().packet["omissions"]
    assert len(left) == 64 and left[-1]["label"] == "17 more things left out"


def test_nothing_of_the_source_is_touched(rack: Rack) -> None:
    a = finished(rack)
    index = (rack.repo / ".git/index").read_bytes()
    said = a.transcript.read_bytes()
    pinned = rack.pin()
    check_freshness(rack.sources, pinned.packet["target"], pinned.digest)
    assert (rack.repo / ".git/index").read_bytes() == index and a.transcript.read_bytes() == said


# ── The parts ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_line_diff_is_what_git_would_say() -> None:
    before, after = BASE, BASE.replace("line 5\n", "").replace("line 30\n", "line thirty\nand more\n")
    assert line_diff(before, after, 0) == "@@ -5,1 +5,0 @@\n-line 5\n@@ -30,1 +29,2 @@\n-line 30\n+line thirty\n+and more"
    assert line_diff("", "a\nb\n", 3).endswith("+a\n+b\n ")
    assert " line 2\n line 3\n line 4\n-line 5\n line 6" in line_diff(before, after, 3)


def test_git_that_fails_or_says_too_much_is_no_answer(rack: Rack) -> None:
    assert evidence.run_git(str(rack.repo), "rev-parse", "no-such-ref") is None
    assert evidence.run_git(str(rack.repo), "cat-file", "blob", "HEAD:src/board.ts", limit=10) is None
    assert evidence.run_git(str(rack.repo), "cat-file", "blob", "HEAD:src/board.ts") == BASE.encode()


def test_a_checkout_git_cannot_describe_is_said(rack: Rack) -> None:
    finished(rack)

    def no_status(root: str, *args: str, limit: int = evidence.FILE_MAX_BYTES) -> bytes | None:
        return None if args[0] == "status" else evidence.run_git(root, *args, limit=limit)

    rack.sources = replace(rack.sources, git=no_status)
    assert ("The state of this session's checkout", "unreadable") in omitted(rack.pin())
