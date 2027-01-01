"""The session ledger (tldrack/ledger/): folds, archive, ingest, relay, export, status."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

import pytest

from tldrack.ledger import archive
from tldrack.ledger import ingest as ingest_module
from tldrack.ledger.claude_fold import fold_claude
from tldrack.ledger.codex_fold import _tool_row as codex_tool_row
from tldrack.ledger.codex_fold import fold_codex
from tldrack.ledger.export import export_decisions, export_pairs, search
from tldrack.ledger.ingest import AlreadyRunning, IngestLock, Root, discover_roots, ingest, ledger_status
from tldrack.ledger.relay import mark_relayed_prompts
from tldrack.ledger.side_ledgers import SideLedger, parse_row
from tldrack.ledger.store import DB_NAME, RAW_DIRNAME, connect

T0 = "2026-11-01T10:00:00.000Z"
#: Read before `settled_at_once` sets it to 0, for the tests whose subject it is.
SETTLE_SECONDS = ingest_module.SETTLE_SECONDS


@pytest.fixture(autouse=True)
def settled_at_once(monkeypatch):
    """Every tree here is born and ingested in the same second, so where stat records a birth (macOS) each test
    that ingests a fresh tree would see it held (ingest.py § A NEW FILE): measured, all 16 of them here and
    test_laya_links.py's one. On Linux none would. The tests whose subject it is pass `settle_seconds`."""
    monkeypatch.setattr(ingest_module, "SETTLE_SECONDS", 0)


def iso(seconds: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(1793527200 + seconds)) + ".000Z"


def line(obj: dict) -> bytes:
    return (json.dumps(obj) + "\n").encode()


def user(at: float, content, **extra) -> dict:
    return {
        "type": "user",
        "timestamp": iso(at),
        "sessionId": "s-1",
        "cwd": "/repo",
        "gitBranch": "main",
        "version": "2.1.316",
        "entrypoint": "cli",
        "message": {"role": "user", "content": content},
        **extra,
    }


def assistant(at: float, blocks: list, mid: str = "m") -> dict:
    return {
        "type": "assistant",
        "timestamp": iso(at),
        "sessionId": "s-1",
        "message": {
            "id": mid,
            "model": "claude-opus-5-5",
            "role": "assistant",
            "content": blocks,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        },
    }


def tool_result(at: float, tool_id: str, text: str, *, is_error: bool = False, **extra) -> dict:
    return user(at, [{"type": "tool_result", "tool_use_id": tool_id, "content": text, "is_error": is_error}], **extra)


QUESTION = {
    "questions": [
        {
            "question": "Which store?",
            "header": "Store",
            "multiSelect": False,
            "options": [{"label": "SQLite (Recommended)"}, {"label": "JSONL"}],
        }
    ]
}


def claude_transcript() -> list[bytes]:
    rows = [
        {"type": "api-request", "params": "x" * 1000},  # skipped unparsed
        user(0, "build the ledger", turnOrigin="human", promptSource="typed"),
        assistant(
            5,
            [
                {"type": "text", "text": "Which store do you want?"},
                {"type": "tool_use", "id": "q1", "name": "AskUserQuestion", "input": QUESTION},
            ],
            mid="a1",
        ),
        tool_result(
            65,
            "q1",
            'The user answered: "Which store?"="SQLite"',
            toolUseResult={**QUESTION, "answers": {"Which store?": "SQLite"}},
            permissionDecision={"decision": "accept", "source": "config"},
        ),
        assistant(70, [{"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "rm -rf build"}}], mid="a2"),
        tool_result(
            90,
            "b1",
            "The user doesn't want to proceed with this tool use. To tell you how to proceed, the user said:\nuse trash instead",
            is_error=True,
            toolDenialKind="user-rejected",
            permissionDecision={"decision": "reject", "source": "user_reject"},
        ),
        assistant(95, [{"type": "tool_use", "id": "b2", "name": "Bash", "input": {"command": "npm test"}}], mid="a3"),
        tool_result(
            100, "b2", "ok", permissionDecision={"decision": "accept", "source": "user_temporary", "grantScope": "session"}
        ),
        assistant(101, [{"type": "tool_use", "id": "b3", "name": "Bash", "input": {"command": "curl evil"}}], mid="a4"),
        tool_result(
            102,
            "b3",
            "blocked",
            is_error=True,
            toolDenialKind="automode-blocked",
            permissionDecision={"decision": "reject", "source": "config", "reasonType": "classifier"},
        ),
        assistant(110, [{"type": "text", "text": "Done: the ledger is built."}], mid="a5"),
        user(400, "<task-notification>\n<task-id>x</task-id>\n</task-notification>"),
        assistant(405, [{"type": "text", "text": "The task finished."}], mid="a6"),
        user(500, 'Another Claude session sent a message: <teammate-message teammate_id="x">hi</teammate-message>'),
        assistant(505, [{"type": "text", "text": "Noted."}], mid="a7"),
        user(600, [{"type": "text", "text": "[Request interrupted by user]"}]),
        user(610, "<command-name>/effort</command-name>\n<command-args>high</command-args>"),
        user(611, "<local-command-stdout>Effort high</local-command-stdout>"),
        user(612, "meta", isMeta=True),
        {"type": "ai-title", "aiTitle": "Build the ledger"},
        {"type": "pr-link", "prUrl": "https://example.test/pr/1"},
    ]
    return [line(r) for r in rows]


def notified(at: float, tool_use_id: str) -> dict:
    return user(
        at,
        f"<task-notification>\n<task-id>t</task-id>\n<tool-use-id>{tool_use_id}</tool-use-id>\n<status>completed</status>\n"
        '<summary>Background command "anything at all" completed (exit code 0)</summary>\n</task-notification>',
    )


def test_the_turn_a_lead_wait_wakes_is_a_rack_wake_and_another_background_command_is_a_task():
    def shell(at: float, call: str, command: str, description: str = "") -> dict:
        tool_input = {"command": command, "description": description, "run_in_background": True}
        return assistant(at, [{"type": "tool_use", "id": call, "name": "Bash", "input": tool_input}], mid=call)

    rows = [
        user(10, "how goes progress?"),
        shell(11, "w1", "tldrack lead wait --after 12"),
        shell(12, "t1", "npm test", description="not a lead wait, whatever it says"),
        assistant(13, [{"type": "text", "text": "Two steps are open. The wait is armed."}], mid="a1"),
        notified(100, "w1"),
        assistant(101, [{"type": "text", "text": "S2 is ready; reviewing it."}], mid="a2"),
        notified(200, "t1"),
        assistant(201, [{"type": "text", "text": "The tests pass."}], mid="a3"),
        notified(300, "never-seen"),
        assistant(301, [{"type": "text", "text": "Noted."}], mid="a4"),
    ]
    fold = fold_claude([line(r) for r in rows], path="/x/projects/p/s-1.jsonl")
    assert [t.origin for t in fold.turns] == ["human", "relay", "task", "task"]
    assert [e["kind"] for e in fold.events if e["actor"] == "human"] == ["prompt"], "a wake is nobody's prompt"
    assert fold.session["human_turns"] == 1


def test_claude_fold_human_decisions():
    fold = fold_claude(claude_transcript(), path="/x/.claude/projects/p/s-1.jsonl")
    s = fold.session
    assert (s["kind"], s["session_id"], s["model"], s["title"]) == ("main", "s-1", "claude-opus-5-5", "Build the ledger")
    assert s["pr_url"] == "https://example.test/pr/1"
    kinds = [(e["actor"], e["kind"], e["decision"]) for e in fold.events]
    assert kinds == [
        ("human", "prompt", None),
        ("human", "question", "answer"),
        ("human", "permission", "reject"),
        ("human", "permission", "accept"),
        ("machine", "auto_block", "reject"),
        ("human", "interrupt", None),
        ("human", "command", None),
    ]
    question = fold.events[1]
    assert question["latency_s"] == 60.0
    assert question["context"] == "Which store do you want?"
    assert json.loads(question["data"])["answers"] == {"Which store?": "SQLite"}
    reject = fold.events[2]
    assert reject["text"] == "use trash instead" and reject["summary"] == "rm -rf build"
    assert fold.events[3]["scope"] == "session"
    assert [t.origin for t in fold.turns] == ["human", "task", "peer", "command"]
    assert fold.turns[0].closing_text == "Done: the ledger is built."
    assert fold.turns[2].interrupted
    assert s["human_events"] == 6 and s["human_turns"] == 2 and s["tool_calls"] == 4
    assert s["input_tokens"] == 70  # seven message ids, one usage each
    sources = [c["decision_source"] for c in fold.tool_calls]
    assert sources == ["config", "user_reject", "user_temporary", "config"]


def test_claude_fold_plan_and_subagent_shape():
    rows = [
        user(0, "plan it"),
        assistant(1, [{"type": "tool_use", "id": "p1", "name": "ExitPlanMode", "input": {"plan": "# Plan"}}]),
        tool_result(30, "p1", "User has approved your plan."),
    ]
    fold = fold_claude([line(r) for r in rows], path="/x/projects/p/s-1.jsonl")
    plan = [e for e in fold.events if e["kind"] == "plan"][0]
    assert plan["decision"] == "accept" and json.loads(plan["data"])["plan"] == "# Plan"
    sub = fold_claude(
        [line(user(0, "do the thing", isSidechain=True))],
        path="/x/projects/p/s-1/subagents/workflows/wf_1/agent-abc.jsonl",
        meta={"agentType": "workflow-subagent", "description": "A:verify:3"},
    )
    assert (sub.session["kind"], sub.session["agent_id"], sub.session["parent_session_id"]) == ("workflow", "abc", "s-1")
    assert sub.turns[0].origin == "parent" and not sub.events  # a spawner's prompt is not a human's


# ── a value of the wrong shape (claude_fold.py § A VALUE OF THE WRONG SHAPE) ──
# Each was a raise in fold_claude, and a raise there failed every ingest pass that reached the file.


def usage_line(value: object, mid: str = "m1") -> bytes:
    entry = assistant(1, [], mid)
    entry["message"]["usage"] = {"input_tokens": value}
    return line(entry)


@pytest.mark.parametrize(
    "value",
    ["x", float("nan"), float("inf"), [1], {"n": 1}, -1, True, 1.5],
    ids=["string", "nan", "infinity", "list", "object", "negative", "bool", "float"],
)
def test_a_usage_value_that_is_not_a_count_adds_nothing(value):
    """Shrunk by test_property_transcripts: `int()` of a usage value raised ValueError on a string or NaN,
    OverflowError on an infinity and TypeError on a list, and silently counted a bool, a float, a negative."""
    fold = fold_claude([usage_line(7, "m0"), usage_line(value)], path="/x/projects/p/s-1.jsonl")
    assert fold.session["input_tokens"] == 7


def test_a_usage_total_stays_inside_an_sqlite_integer():
    """An int past SQLite's 64-bit INTEGER is a count by `_add_usage`'s rule, and binding it raised in write_fold."""
    fold = fold_claude([usage_line(7, "m0"), usage_line(10**30)], path="/x/projects/p/s-1.jsonl")
    assert fold.session["input_tokens"] == 7


@pytest.mark.parametrize("value", [True, 5, ["x"], {"a": 1}], ids=["bool", "int", "list", "object"])
def test_a_text_block_that_is_not_a_string_is_skipped(value):
    """Shrunk by test_property_transcripts: Fold.agent_text called `.strip` on a block's `text` of any type."""
    rows = [user(0, "go"), assistant(1, [{"type": "text", "text": value}, {"type": "text", "text": "kept"}])]
    fold = fold_claude([line(r) for r in rows], path="/x/projects/p/s-1.jsonl")
    assert [m["text"] for m in fold.messages] == ["go", "kept"]


def test_question_options_that_are_not_a_list_are_none():
    """`q.get("options") or ()` iterated whatever was there: an int raised TypeError, in the call's summary
    and again in the answer's event."""
    question = {"questions": [{"question": "Which?", "options": 5}]}
    rows = [
        user(0, "ask me"),
        assistant(1, [{"type": "tool_use", "id": "q1", "name": "AskUserQuestion", "input": question}]),
        tool_result(9, "q1", "answered", toolUseResult={"questions": question["questions"], "answers": {"Which?": "this"}}),
    ]
    fold = fold_claude([line(r) for r in rows], path="/x/projects/p/s-1.jsonl")
    event = next(e for e in fold.events if e["kind"] == "question")
    assert json.loads(event["data"])["questions"][0]["options"] == []


@pytest.mark.parametrize(
    ("value", "kept"),
    [(1.25, 1.25), (3, 3.0), (10**400, None), (True, None), (-1, None)],
    ids=["float", "int", "past-a-float", "bool", "negative"],
)
def test_only_a_finite_cost_is_kept(value, kept):
    """`float()` of an int too large for a float raised OverflowError."""
    lines = [line({"type": "cost-state", "totalCostUSD": value})]
    assert fold_claude(lines, path="/x/projects/p/s-1.jsonl").session.get("cost_usd") == kept


def test_a_permission_field_that_is_not_a_string_is_none():
    """SQLite refuses a list or an object: a `permissionDecision` field of either failed the file's write."""
    rows = [
        user(0, "go"),
        assistant(1, [{"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "ls"}}]),
        tool_result(
            5,
            "b1",
            "ok",
            permissionDecision={"decision": ["accept"], "source": "user_temporary", "reasonType": {}, "grantScope": [1]},
        ),
    ]
    fold = fold_claude([line(r) for r in rows], path="/x/projects/p/s-1.jsonl")
    call = fold.tool_calls[0]
    assert (call["decision"], call["decision_source"], call["reason_type"]) == (None, "user_temporary", None)
    assert fold.events[-1]["scope"] == "user_temporary"


def codex_lines(source: object = "cli", thread_source: str = "user") -> list[bytes]:
    def ev(at, etype, payload):
        return line({"timestamp": iso(at), "type": etype, "payload": payload})

    return [
        ev(
            0,
            "session_meta",
            {"id": "c-1", "cwd": "/repo", "cli_version": "0.165.0", "source": source, "thread_source": thread_source},
        ),
        ev(0, "turn_context", {"model": "gpt-5-codex", "cwd": "/repo"}),
        ev(
            1,
            "response_item",
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "# AGENTS.md instructions"}]},
        ),
        ev(2, "response_item", {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "fix it"}]}),
        ev(
            2,
            "event_msg",
            {"type": "item_completed", "item": {"type": "UserMessage", "content": [{"type": "text", "text": "fix it"}]}},
        ),
        ev(
            5,
            "event_msg",
            {
                "type": "item_completed",
                "item": {"type": "CommandExecution", "command": ["/bin/zsh", "-lc", "git status"], "status": "completed"},
            },
        ),
        ev(
            9,
            "event_msg",
            {
                "type": "item_completed",
                "item": {
                    "type": "AgentMessage",
                    "content": [
                        {
                            "type": "Text",
                            "text": '{"risk_level":"low","user_authorization":"high","outcome":"allow","rationale":"safe"}',
                        }
                    ],
                },
            },
        ),
        ev(9, "response_item", {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "dup"}]}),
        ev(20, "event_msg", {"type": "turn_aborted", "reason": "interrupted"}),
        ev(
            21,
            "event_msg",
            {
                "type": "token_count",
                "info": {"total_token_usage": {"input_tokens": 7, "output_tokens": 3, "cached_input_tokens": 2}},
            },
        ),
    ]


def test_codex_fold_prefers_newest_generation():
    fold = fold_codex(codex_lines())
    s = fold.session
    assert (s["kind"], s["session_id"], s["model"], s["input_tokens"]) == ("main", "c-1", "gpt-5-codex", 7)
    assert [e["kind"] for e in fold.events] == ["prompt", "interrupt"]  # one prompt, not two
    assert [m["role"] for m in fold.messages] == ["human", "agent"]
    assert fold.tool_calls[0]["summary"] == "git status"


def test_codex_guardian_thread_is_a_machine_reviewer():
    fold = fold_codex(codex_lines({"subagent": {"other": "guardian"}}, "guardian_review"))
    assert fold.session["kind"] == "auto_review"
    review = [e for e in fold.events if e["kind"] == "auto_review"]
    assert len(review) == 1 and review[0]["decision"] == "allow" and review[0]["scope"] == "low"
    assert not [e for e in fold.events if e["actor"] == "human"]


def test_archive_appends_frames_and_keeps_rewrites(tmp_path: Path):
    src = tmp_path / "t.jsonl"
    dest = tmp_path / "raw" / "t.jsonl.zst"
    src.write_bytes(b'{"a":1}\n{"b":2}\n{"half"')
    consumed = archive.append_lines(src, dest, 0, src.stat().st_size)
    assert consumed == len(b'{"a":1}\n{"b":2}\n')
    src.write_bytes(src.read_bytes() + b":3}\n")
    consumed += archive.append_lines(src, dest, consumed, src.stat().st_size)
    assert archive.read_archive(dest) == src.read_bytes()
    archive.rotate_generation(dest, 1)
    assert archive.generation_path(dest, 1).exists() and not dest.exists()
    assert oct(dest.parent.stat().st_mode & 0o777) == "0o700"


def make_tree(tmp_path: Path) -> tuple[Root, Root, Path]:
    claude = tmp_path / ".claude-a"
    session_dir = claude / "projects" / "-repo"
    session_dir.mkdir(parents=True)
    (session_dir / "s-1.jsonl").write_bytes(b"".join(claude_transcript()))
    codex = tmp_path / ".codex"
    day = codex / "sessions" / "2026" / "11" / "01"
    day.mkdir(parents=True)
    (day / "rollout-2026-11-01T10-00-00-c-1.jsonl").write_bytes(b"".join(codex_lines()))
    return (
        Root("claude", "claude-a", claude, ("projects",)),
        Root("codex", "codex", codex, ("sessions", "archived_sessions")),
        session_dir / "s-1.jsonl",
    )


def test_ingest_is_incremental_and_outlives_the_reaper(tmp_path: Path):
    claude, codex, transcript = make_tree(tmp_path)
    side_file = tmp_path / "permission-ledger.jsonl"
    side_file.write_text('{"t":"request","id":"r1","at":1793527200,"session":"vc-1"}\n')
    ledger = tmp_path / "agent-ledger"
    side = [SideLedger("permissions", side_file)]
    first = ingest(ledger, roots=[claude, codex], side=side)
    assert first["errors"] == 0 and first["files_changed"] == 3 and first["rows_inserted"] == 1
    second = ingest(ledger, roots=[claude, codex], side=side)
    assert second["files_changed"] == 0

    # The transcript grows: only the new bytes are archived, the whole file is re-folded.
    with transcript.open("ab") as handle:
        handle.write(line(user(900, "one more thing")))
    third = ingest(ledger, roots=[claude, codex], side=side)
    assert third["files_changed"] == 1
    conn = connect(ledger)
    archived = conn.execute("SELECT archive_path, archived_bytes, size FROM files WHERE path = ?", (str(transcript),)).fetchone()
    assert archive.read_archive(Path(archived["archive_path"])) == transcript.read_bytes()
    prompts = conn.execute("SELECT COUNT(*) FROM events WHERE kind = 'prompt'").fetchone()[0]
    assert prompts == 3  # two Claude + one Codex, never doubled by a re-fold

    # The reaper deletes the transcript: its rows and archive stay, and it is marked gone.
    transcript.unlink()
    ingest(ledger, roots=[claude, codex], side=side)
    row = conn.execute("SELECT gone_at FROM files WHERE path = ?", (str(transcript),)).fetchone()
    assert row["gone_at"] is not None
    assert conn.execute("SELECT COUNT(*) FROM sessions WHERE session_id = 's-1'").fetchone()[0] == 1
    conn.close()

    status = ledger_status(ledger, roots=[claude, codex])
    assert status["files"]["outlived_source"] == 1
    assert status["events"]["human:question:answer"] == 1
    flat = json.dumps(status)
    assert "build the ledger" not in flat and "use trash instead" not in flat  # counts, never text
    assert oct(ledger.stat().st_mode & 0o777) == "0o700"
    assert oct((ledger / "ledger.sqlite").stat().st_mode & 0o777) == "0o600"


def test_export_and_search(tmp_path: Path):
    claude, codex, _ = make_tree(tmp_path)
    ledger = tmp_path / "agent-ledger"
    ingest(ledger, roots=[claude, codex], side=[])
    conn = connect(ledger, readonly=True)
    pairs = list(export_pairs(conn))
    first = next(p for p in pairs if p["source"] == "claude" and p["turn"] == 0)
    assert first["agent_said"] == "Done: the ledger is built."
    assert first["next"]["origin"] == "task" and first["next"]["after_s"] == 290.0
    assert first["in_turn_human_events"] == 3
    decisions = list(export_decisions(conn))
    assert all(d["actor"] == "human" for d in decisions)
    assert any(d["kind"] == "auto_block" for d in export_decisions(conn, machine=True))
    assert search(conn, "ledger")[0]["session_id"] == "s-1"
    conn.close()


def test_search_json_preserves_matches_and_limit(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from tldrack.ledger.cli import ledger_group

    claude, _, transcript = make_tree(tmp_path)
    transcript.write_bytes(line(user(0, 'ledger "entry"\nsecond line')) + line(user(5, "ledger again")))
    ledger = tmp_path / "agent-ledger"
    monkeypatch.setenv("TLDRACK_LEDGER_DIR", str(ledger))
    ingest(ledger, roots=[claude], side=[])
    runner = CliRunner()

    def run(*args):
        result = runner.invoke(ledger_group, ["search", *args])
        assert result.exit_code == 0, result.output
        return result.output

    rows = json.loads(run("ledger", "--json"))
    assert len(rows) == 2
    assert set(rows[0]) == {"session_id", "source", "profile", "role", "ts", "snippet"}
    assert rows[0]["ts"] > rows[1]["ts"]
    assert '"entry"\nsecond line' in rows[1]["snippet"]
    assert json.loads(run("--json", "--limit", "1", "ledger")) == rows[:1]
    assert json.loads(run("absent", "--json")) == []
    assert run("ledger", "--limit", "1").endswith(f" s-1  {rows[0]['snippet']}\n")


@pytest.mark.parametrize("interrupted", [False, True])
def test_relay_marks_prompts_another_agent_typed(tmp_path: Path, monkeypatch, interrupted):
    root = tmp_path / ".claude"
    proj = root / "projects" / "-repo"
    proj.mkdir(parents=True)
    sender = [
        user(0, "tell the lane"),
        assistant(
            10,
            [
                {
                    "type": "tool_use",
                    "id": "t1",
                    "name": "Bash",
                    "input": {
                        "command": "tmux send-keys -t wt-lane -l 'The base moved: rebase onto main' && tmux send-keys -t wt-lane Enter"
                    },
                }
            ],
        ),
    ]
    receiver = [user(11, "The base moved: rebase onto main"), user(300, "an operator prompt")]
    # An operator prompt with a pasted image, 2 s after an untexted paste-buffer: never relayed.
    sender.append(
        assistant(
            400,
            [{"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "tmux paste-buffer -b x -t wt-other"}}],
            mid="m2",
        )
    )
    receiver.append(user(402, "also this [Image #1]"))
    (proj / "a.jsonl").write_bytes(b"".join(line(r) for r in sender))
    (proj / "b.jsonl").write_bytes(b"".join(line({**r, "sessionId": "s-2"}) for r in receiver))
    ledger = tmp_path / "agent-ledger"
    roots = [Root("claude", "claude", root, ("projects",))]
    if interrupted:

        def interrupt(_conn):
            raise RuntimeError("stopped before relay")

        with monkeypatch.context() as patch:
            patch.setattr("tldrack.ledger.ingest.mark_relayed_prompts", interrupt)
            with pytest.raises(RuntimeError, match="stopped before relay"):
                ingest(ledger, roots=roots, side=[])
    totals = ingest(ledger, roots=roots, side=[])
    if interrupted:
        assert totals["files_changed"] == 0
    assert totals["relayed"] == 1
    conn = connect(ledger, readonly=True)
    rows = conn.execute("SELECT actor, scope, text FROM events WHERE kind = 'prompt' ORDER BY ts").fetchall()
    assert [(r["actor"], r["scope"]) for r in rows] == [("human", None), ("machine", "relay"), ("human", None), ("human", None)]
    origins = conn.execute("SELECT origin FROM turns JOIN sessions USING (file_id) WHERE session_id = 's-2' ORDER BY idx")
    assert [row[0] for row in origins] == ["relay", "human", "human"]
    assert conn.execute("SELECT human_turns FROM sessions WHERE session_id = 's-2'").fetchone()[0] == 2
    conn.close()


@pytest.mark.parametrize("recorded", [{"turnOrigin": "human"}, {}], ids=["claude says a person", "claude says nothing"])
@pytest.mark.parametrize(
    "text", ["Did it land?", "Run <command-name>/ship</command-name> now"], ids=["words", "a quoted command"]
)
def test_a_message_from_another_session_is_no_decision_of_the_operator(tmp_path: Path, recorded, text):
    root = tmp_path / ".claude"
    proj = root / "projects" / "-repo"
    proj.mkdir(parents=True)
    line_typed = f'<session-message from="rs-dev-b" id="5f2c"/> {text}'
    (proj / "b.jsonl").write_bytes(line({**user(5, line_typed), **recorded}) + line(user(300, "an operator prompt")))
    ledger = tmp_path / "agent-ledger"
    ingest(ledger, roots=[Root("claude", "claude", root, ("projects",))], side=[])
    conn = connect(ledger, readonly=True)
    origins = [row[0] for row in conn.execute("SELECT origin FROM turns ORDER BY idx")]
    assert origins == ["relay" if recorded else "peer", "human"]
    assert conn.execute("SELECT human_turns, human_events FROM sessions").fetchone()[:] == (1, 1)
    assert [d["text"] for d in export_decisions(conn)] == ["an operator prompt"]
    conn.close()


HANDOFF = "The base moved while you were working: rebase onto main, then push the branch again."
#: Longer than a plain command's summary, as a scratch directory's path is.
SCRATCH = "/scratch/" + "nested-directory/" * 9


def bash(at: float, call: str, command: str) -> list[dict]:
    """One shell call and its result a second later."""
    block = {"type": "tool_use", "id": call, "name": "Bash", "input": {"command": command}}
    return [assistant(at, [block], mid=call), tool_result(at + 1, call, "ok")]


@pytest.mark.parametrize(
    ("asked", "write", "lands", "turn_ends", "relayed"),
    [
        # A helper script types the file 132 s after the call that wrote it; neither command says send-keys.
        ("tell the lane", f"mkdir -p {SCRATCH} && cat > {SCRATCH}note.txt <<'EOF'\n{HANDOFF}\nEOF", 142, 160, 1),
        # One command does both, and the clip cuts the typing off its end.
        ("tell the lane", f"cat > n.txt <<'EOF'\n{HANDOFF}\n{'more ' * 300}\nEOF\ntmux send-keys -t wt-lane", 12, 160, 1),
        # The turn that wrote the brief had closed: the operator pasted it.
        ("write me a brief", f"cat > note.txt <<'EOF'\n{HANDOFF}\nEOF", 142, 20, 0),
        # The operator gave both sessions the same prompt, and the first one wrote it down.
        (HANDOFF, f"cat > note.txt <<'EOF'\n{HANDOFF}\nEOF", 142, 160, 0),
        # Too long before.
        ("tell the lane", f"cat > note.txt <<'EOF'\n{HANDOFF}\nEOF", 400, 500, 0),
    ],
    ids=["helper-script", "clipped-typing", "turn-closed", "operator-said-it-twice", "outside-window"],
)
def test_relay_marks_a_prompt_whose_text_another_agents_command_wrote(tmp_path, asked, write, lands, turn_ends, relayed):
    root = tmp_path / ".claude"
    proj = root / "projects" / "-repo"
    proj.mkdir(parents=True)
    sender = [user(0, asked), *bash(10, "t1", write)]
    sender.append(assistant(turn_ends, [{"type": "text", "text": "Done."}], mid="end"))
    (proj / "a.jsonl").write_bytes(b"".join(line(r) for r in sender))
    (proj / "b.jsonl").write_bytes(line({**user(lands, HANDOFF + "\n\nThanks."), "sessionId": "s-2"}))
    ledger = tmp_path / "agent-ledger"
    totals = ingest(ledger, roots=[Root("claude", "claude", root, ("projects",))], side=[])
    assert totals["relayed"] == relayed
    conn = connect(ledger)
    assert mark_relayed_prompts(conn) == relayed  # a second pass reverts its own marks and finds them again
    origins = conn.execute("SELECT origin FROM turns t JOIN sessions s USING (file_id) WHERE session_id = 's-2'").fetchall()
    assert [row[0] for row in origins] == ["relay" if relayed else "human"]
    assert conn.execute("SELECT human_turns FROM sessions WHERE session_id = 's-2'").fetchone()[0] == 1 - relayed
    conn.close()


@pytest.mark.parametrize(("command", "kept"), [(f"cat > {SCRATCH}n.txt <<'EOF'\n{HANDOFF}\nEOF", True), ("x " * 300, False)])
def test_a_codex_heredoc_keeps_the_text_it_carries(command, kept):
    tool, summary = codex_tool_row({"type": "CommandExecution", "command": ["zsh", "-lc", command]})
    assert (tool, HANDOFF in summary, len(summary) > 160) == ("shell", kept, kept)


def test_a_heredocs_text_stays_out_of_the_event_an_export_carries():
    call, result = bash(10, "t1", f"mkdir -p {SCRATCH} && cat > {SCRATCH}n.txt <<'EOF'\n{HANDOFF}\nEOF")
    result["permissionDecision"] = {"decision": "accept", "source": "user_temporary"}
    fold = fold_claude([line(r) for r in (user(0, "tell the lane"), call, result)], path="/x/projects/p/s-1.jsonl")
    [event] = [e for e in fold.events if e["kind"] == "permission"]
    assert HANDOFF in fold.tool_calls[0]["summary"]
    assert HANDOFF not in event["summary"] and len(event["summary"]) <= 160


def test_side_rows_dedupe_across_rotation():
    a = parse_row("permissions", b'{"t":"request","id":"r1","at":1793527200.5,"session":"vc-1"}\n')
    b = parse_row("permissions", b'{"t":"request","id":"r1","at":1793527200.5,"session":"vc-1"}\n')
    assert a == b and a[1] == 1793527200.5 and a[2] == "vc-1" and a[3] == "request"
    history = parse_row("claude-history:x", b'{"display":"hi","timestamp":1700000000123,"sessionId":"s"}\n')
    assert history[1] == 1700000000.123 and history[3] == "prompt"
    assert parse_row("x", b"not json\n") is None


# ── one file's failure is that file's own (ingest.py § ONE FILE'S FAILURE) ───


class Crash(BaseException):
    """The process dying between two statements: no handler in the bridge catches it, as none catches a kill."""


#: A first prompt past `archive.HEAD_BYTES`, so a file's head is whole from its first run and growing never moves it.
LONG = "a pasted log " * 400


def two_transcripts(tmp_path: Path) -> tuple[Root, Path, Path]:
    base = tmp_path / ".claude-a"
    folder = base / "projects" / "-repo"
    folder.mkdir(parents=True)
    failing, folding = folder / "a-fails.jsonl", folder / "b-folds.jsonl"
    failing.write_bytes(line(user(0, "this one fails to fold " + LONG)))
    folding.write_bytes(line(user(0, "this one folds " + LONG)))
    return Root("claude", "claude-a", base, ("projects",)), failing, folding


def archive_of(ledger: Path, root: Root, path: Path) -> Path:
    return archive.archive_path_for(ledger / RAW_DIRNAME, root.source, root.profile, str(path.relative_to(root.base)))


def fold_fails_for(monkeypatch, failing: Path, error: BaseException) -> list[Path]:
    """Make the fold raise `error` for one file; returns every path the fold was asked for."""
    real, asked = ingest_module.fold_file, []

    def fold_file(source: str, path: Path):
        asked.append(path)
        if path == failing:
            raise error
        return real(source, path)

    fold_file.__wrapped__ = real  # type: ignore[attr-defined]
    monkeypatch.setattr(ingest_module, "fold_file", fold_file)
    return asked


@pytest.mark.parametrize(
    "error",
    [TypeError("t"), AttributeError("a"), OverflowError("o"), KeyError("k"), RuntimeError("r"), sqlite3.InterfaceError("i")],
    ids=lambda error: type(error).__name__,
)
def test_a_file_that_fails_to_fold_is_its_own_error(tmp_path: Path, monkeypatch, error):
    """Found by S37's probe: a fold raising anything but ValueError left `ingest()` itself, so every later file,
    the side ledgers and the run's `finished_at` were lost, on every tick, and the failing file's lines were
    appended to its archive again each time (80 B, then 160 B)."""
    root, failing, folding = two_transcripts(tmp_path)
    ledger = tmp_path / "ledger"
    asked = fold_fails_for(monkeypatch, failing, error)
    for _tick in range(2):
        totals = ingest(ledger, roots=[root], side=[])
    assert totals["errors"] == 0 and totals["files_changed"] == 0  # tick 2: it waits for the file to change
    assert asked.count(failing) == 1
    conn = connect(ledger)
    rows = {r["path"]: r for r in conn.execute("SELECT path, error, last_ingest FROM files")}
    assert rows[str(failing)]["error"].startswith(type(error).__name__ + ":")
    assert rows[str(folding)]["error"] is None
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1  # the other file folded
    assert conn.execute("SELECT COUNT(*) FROM ingest_runs WHERE finished_at IS NULL").fetchone()[0] == 0
    assert archive.read_archive(archive_of(ledger, root, failing)) == failing.read_bytes()  # never twice

    with failing.open("ab") as handle:  # it changes: folded again, and only its new line is archived
        handle.write(line(user(5, "and again")))
    assert ingest(ledger, roots=[root], side=[])["errors"] == 1
    assert asked.count(failing) == 2
    assert archive.read_archive(archive_of(ledger, root, failing)) == failing.read_bytes()
    conn.close()


def test_a_crash_between_the_append_and_its_commit_archives_no_line_twice(tmp_path: Path, monkeypatch):
    """The commit is what measures an archive. Frames written past `archive_size` were never measured, so the next
    run cuts them off before it appends the same source bytes again."""
    root, failing, _folding = two_transcripts(tmp_path)
    ledger = tmp_path / "ledger"
    ingest(ledger, roots=[root], side=[])
    with failing.open("ab") as handle:
        handle.write(line(user(5, "a second line")))
    real = archive.append_lines

    def append_then_die(*args):
        real(*args)
        raise Crash

    monkeypatch.setattr(archive, "append_lines", append_then_die)
    with pytest.raises(Crash):
        ingest(ledger, roots=[root], side=[])
    monkeypatch.setattr(archive, "append_lines", real)
    ingest(ledger, roots=[root], side=[])
    assert archive.read_archive(archive_of(ledger, root, failing)) == failing.read_bytes()


def test_a_crash_inside_a_rewrite_keeps_the_old_generation(tmp_path: Path, monkeypatch):
    """A rewritten file's archive becomes generation 1 and a new one starts. A crash after the new one's first
    append, before any commit, once made the next run rotate THAT over generation 1, losing the old archive."""
    root, failing, _folding = two_transcripts(tmp_path)
    ledger = tmp_path / "ledger"
    ingest(ledger, roots=[root], side=[])
    old = failing.read_bytes()
    failing.write_bytes(line(user(9, "rewritten from the top")))
    real = archive.append_lines

    def append_then_die(*args):
        real(*args)
        raise Crash

    monkeypatch.setattr(archive, "append_lines", append_then_die)
    with pytest.raises(Crash):
        ingest(ledger, roots=[root], side=[])
    monkeypatch.setattr(archive, "append_lines", real)
    ingest(ledger, roots=[root], side=[])
    dest = archive_of(ledger, root, failing)
    assert archive.read_archive(archive.generation_path(dest, 1)) == old
    assert archive.read_archive(dest) == failing.read_bytes()


def test_a_small_transcript_that_grows_is_not_a_rewrite(tmp_path: Path):
    """The head was hashed over min(4 KiB, the file's size NOW), so a file under 4 KiB had a new head on every growth
    and was archived again whole as one more generation: its first lines once per run that saw it grow."""
    base = tmp_path / ".claude-a"
    small = base / "projects" / "-repo" / "s.jsonl"
    small.parent.mkdir(parents=True)
    small.write_bytes(line(user(0, "short")))
    root, ledger = Root("claude", "claude-a", base, ("projects",)), tmp_path / "ledger"
    for at in (1, 2, 3):
        ingest(ledger, roots=[root], side=[])
        with small.open("ab") as handle:
            handle.write(line(user(at, f"line {at}")))
    ingest(ledger, roots=[root], side=[])
    dest = archive_of(ledger, root, small)
    assert not archive.generation_path(dest, 1).exists()
    assert archive.read_archive(dest) == small.read_bytes()


def lose_the_index(ledger: Path) -> None:
    """The index gone (a wiped or restored `ledger.sqlite`) while the archives under `raw/` stay."""
    for path in ledger.glob(DB_NAME + "*"):
        path.unlink()


def test_an_archive_the_index_does_not_measure_is_kept_whole(tmp_path: Path):
    """With the index lost, a row starts at `archive_size` 0 over an archive that holds bytes: cutting back to 0
    wiped it, and with the source rewritten meanwhile those were the only copy of its old lines."""
    root, failing, _folding = two_transcripts(tmp_path)
    ledger = tmp_path / "ledger"
    ingest(ledger, roots=[root], side=[])
    old = failing.read_bytes()
    lose_the_index(ledger)
    failing.write_bytes(line(user(9, "rewritten while the index was gone " + LONG)))
    ingest(ledger, roots=[root], side=[])
    dest = archive_of(ledger, root, failing)
    assert archive.read_archive(archive.generation_path(dest, 1)) == old
    assert archive.read_archive(dest) == failing.read_bytes()


def test_a_rotation_never_overwrites_a_generation(tmp_path: Path):
    """The generation counter lives in the index: after an index loss it restarts at 0, and `dest.replace` put the
    next rotation over the kept generation 1."""
    root, failing, _folding = two_transcripts(tmp_path)
    ledger = tmp_path / "ledger"
    contents = []
    for text in ("first", "second"):
        failing.write_bytes(line(user(0, f"{text} {LONG}")))
        contents.append(failing.read_bytes())
        ingest(ledger, roots=[root], side=[])
    lose_the_index(ledger)
    failing.write_bytes(line(user(0, "third " + LONG)))
    ingest(ledger, roots=[root], side=[])
    dest = archive_of(ledger, root, failing)
    kept = [archive.read_archive(archive.generation_path(dest, g)) for g in (1, 2)]
    assert kept == contents
    assert archive.read_archive(dest) == failing.read_bytes()


def test_rotate_generation_takes_the_next_free_name(tmp_path: Path):
    dest = tmp_path / "t.jsonl.zst"
    archive.generation_path(dest, 1).write_bytes(b"kept")
    dest.write_bytes(b"current")
    assert archive.rotate_generation(dest, 1) == 2
    assert archive.generation_path(dest, 1).read_bytes() == b"kept"
    assert archive.generation_path(dest, 2).read_bytes() == b"current" and not dest.exists()


def test_rotating_an_archive_that_is_not_there_takes_no_name(tmp_path: Path):
    """A file the index saw rewritten whose archive is gone (deleted by hand, or never written): there is nothing to
    keep, so no generation name is spent and none is created; the number asked for comes back unused."""
    dest = tmp_path / "raw" / "t.jsonl.zst"
    assert archive.rotate_generation(dest, 3) == 3
    assert not dest.parent.exists() or not any(dest.parent.iterdir())


def test_cut_back_leaves_an_archive_that_is_not_there_alone(tmp_path: Path):
    """The index committed a length for an archive since deleted: nothing to cut, nothing created in its place."""
    dest = tmp_path / "raw" / "t.jsonl.zst"
    assert archive.cut_back(dest, 128) == 0
    assert not dest.exists()


def test_a_source_shorter_than_its_measured_size_archives_what_it_holds(tmp_path: Path):
    """`size` comes from a stat taken before the read: a file cut down in between ends the read at its real end,
    every whole line it did hold is archived once, and the count says exactly that much."""
    src, dest = tmp_path / "t.jsonl", tmp_path / "raw" / "t.jsonl.zst"
    src.write_bytes(b'{"a":1}\n{"b":2}\n')
    assert archive.append_lines(src, dest, 0, 4096) == src.stat().st_size
    assert archive.read_archive(dest) == src.read_bytes()


def test_a_backlog_with_no_whole_line_archives_nothing(tmp_path: Path):
    """A line still being written (no newline yet) waits for the next run: no frame, and 0 consumed, so the next
    run starts at the same offset."""
    src, dest = tmp_path / "t.jsonl", tmp_path / "raw" / "t.jsonl.zst"
    src.write_bytes(b'{"half": "of a line')
    assert archive.append_lines(src, dest, 0, src.stat().st_size) == 0
    assert dest.stat().st_size == 0
    src.write_bytes(src.read_bytes() + b'"}\n')
    assert archive.append_lines(src, dest, 0, src.stat().st_size) == src.stat().st_size
    assert archive.read_archive(dest) == src.read_bytes()


@pytest.mark.parametrize("frame_max", [1, 7, 8, 9, 20, 4096])
def test_a_line_cut_by_a_read_is_archived_whole(tmp_path: Path, monkeypatch, frame_max):
    """A backlog longer than one read stopped at the first read's last newline, and a line longer than a read stopped
    it for good: the archive of a 130 MB conversation held its first 32 MB. The unfinished last line still waits."""
    monkeypatch.setattr(archive, "FRAME_MAX", frame_max)
    src, dest = tmp_path / "t.jsonl", tmp_path / "raw" / "t.jsonl.zst"
    whole = b'{"a":1}\n{"b":"' + b"x" * 50 + b'"}\n{"c":3}\n'
    src.write_bytes(whole + b'{"half": "of a line')
    assert archive.append_lines(src, dest, 0, src.stat().st_size) == len(whole)
    assert archive.read_archive(dest) == whole


def test_an_unchanged_transcript_with_a_short_archive_is_completed(tmp_path: Path, monkeypatch):
    """A finished conversation never changes again, so an archive an earlier run left short was skipped on every pass
    until the reaper deleted the only whole copy."""
    root, short, _folding = two_transcripts(tmp_path)
    short.write_bytes(short.read_bytes() + line(user(5, "what the first run missed")))
    first_line = short.read_bytes().index(b"\n") + 1
    ledger = tmp_path / "ledger"
    real = archive.append_lines
    monkeypatch.setattr(archive, "append_lines", lambda src, dest, start, size: real(src, dest, start, min(size, first_line)))
    ingest(ledger, roots=[root], side=[])
    dest = archive_of(ledger, root, short)
    assert archive.read_archive(dest) == short.read_bytes()[:first_line]
    monkeypatch.setattr(archive, "append_lines", real)
    assert ingest(ledger, roots=[root], side=[])["files_changed"] == 1
    assert archive.read_archive(dest) == short.read_bytes()
    assert ingest(ledger, roots=[root], side=[])["files_changed"] == 0


def test_an_unchanged_transcript_ending_mid_line_is_not_folded_every_pass(tmp_path: Path):
    """A session killed mid-write leaves a last line with no newline for good: its archive stays short of the file, and
    that alone is not a change."""
    root, killed, _folding = two_transcripts(tmp_path)
    whole = killed.read_bytes()
    killed.write_bytes(whole + b'{"half": "of a line')
    ledger = tmp_path / "ledger"
    ingest(ledger, roots=[root], side=[])
    assert ingest(ledger, roots=[root], side=[])["files_changed"] == 0
    assert archive.read_archive(archive_of(ledger, root, killed)) == whole


def test_a_gzip_archive_round_trips_and_reads_by_its_extension(tmp_path: Path):
    """The codec is the extension's, not the interpreter's: a ledger written as `.gz` (an interpreter with no zstd)
    still reads after a move to one with it, frames joined the same way."""
    first, second = b'{"a":1}\n', b'{"b":2}\n'
    dest = tmp_path / "t.jsonl.gz"
    dest.write_bytes(archive.compress(first, "gz") + archive.compress(second, "gz"))
    assert archive.read_archive(dest) == first + second
    assert archive.compress(first, "gz") == archive.compress(first, "gz"), "mtime 0: the same bytes every run"
    assert archive.decompress(archive.compress(second, "gz"), "gz") == second


def test_a_zst_archive_without_zstd_says_so(monkeypatch):
    """An interpreter with no `compression.zstd` handed a `.zst` archive refuses by name, never falls back to gzip
    and reads garbage or writes a `.zst` that holds gzip."""
    monkeypatch.setattr(archive, "_zstd", None)
    with pytest.raises(RuntimeError, match="zstd is not available"):
        archive.compress(b"x\n", "zst")
    with pytest.raises(RuntimeError, match="zstd is not available"):
        archive.decompress(b"\x28\xb5\x2f\xfd", "zst")


def test_replace_whole_archives_a_sidecar_atomically_and_privately(tmp_path: Path):
    src, dest = tmp_path / "abc.meta.json", tmp_path / "raw" / "abc.meta.json.zst"
    src.write_bytes(b'{"agentType": "first"}')
    assert archive.replace_whole(src, dest) == src.stat().st_size
    src.write_bytes(b'{"x": 1}')
    assert archive.replace_whole(src, dest) == src.stat().st_size
    assert archive.read_archive(dest) == b'{"x": 1}', "a rewrite replaces the copy whole, never appends to it"
    assert [p.name for p in dest.parent.iterdir()] == [dest.name], "no .tmp is left behind"
    assert oct(dest.stat().st_mode & 0o777) == "0o600" and oct(dest.parent.stat().st_mode & 0o777) == "0o700"


def test_ingest_keeps_a_sidecar_as_its_latest_copy(tmp_path: Path):
    """A sidecar (here a session's `.meta.json`) is rewritten in place by its writer, so the archive keeps its newest
    content whole: never frames of every version, never a generation."""
    root, _failing, _folding = two_transcripts(tmp_path)
    meta = root.base / "projects" / "-repo" / "a-fails.meta.json"
    meta.write_text('{"agentType": "general-purpose"}')
    ledger = tmp_path / "ledger"
    ingest(ledger, roots=[root], side=[], settle_seconds=0)
    dest = archive_of(ledger, root, meta)
    assert archive.read_archive(dest) == meta.read_bytes()
    meta.write_text('{"agentType": "Explore", "description": "a longer rewrite"}')
    ingest(ledger, roots=[root], side=[], settle_seconds=0)
    assert archive.read_archive(dest) == meta.read_bytes()
    assert not archive.generation_path(dest, 1).exists()


@pytest.mark.parametrize(
    "error", [OSError("disk full"), sqlite3.OperationalError("database is locked")], ids=lambda e: type(e).__name__
)
def test_a_transient_failure_is_tried_again_next_tick(tmp_path: Path, monkeypatch, error):
    """Stamping the size and mtime a file failed at makes it wait for its next change, right for a failure of its
    content and wrong for this: a finished transcript never changes again and would stay unfolded."""
    root, failing, _folding = two_transcripts(tmp_path)
    ledger = tmp_path / "ledger"
    asked = fold_fails_for(monkeypatch, failing, error)
    assert ingest(ledger, roots=[root], side=[])["errors"] == 1
    monkeypatch.setattr(ingest_module, "fold_file", ingest_module.fold_file.__wrapped__)
    totals = ingest(ledger, roots=[root], side=[])
    assert totals["errors"] == 0 and totals["files_changed"] == 1
    assert asked.count(failing) == 1
    conn = connect(ledger)
    assert conn.execute("SELECT error FROM files WHERE path = ?", (str(failing),)).fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 2
    assert archive.read_archive(archive_of(ledger, root, failing)) == failing.read_bytes()
    conn.close()


def test_a_side_ledger_that_fails_is_its_own_error(tmp_path: Path, monkeypatch):
    root, _failing, _folding = two_transcripts(tmp_path)
    ledger = tmp_path / "ledger"
    broken, kept = tmp_path / "broken.jsonl", tmp_path / "kept.jsonl"
    for path in (broken, kept):
        path.write_text('{"t":"request","id":"r1","at":1793527200,"session":"vc-1"}\n')
    real = ingest_module.parse_row

    def parse_row(source: str, raw: bytes):
        if source == "broken":
            raise TypeError("a reader bug")
        return real(source, raw)

    monkeypatch.setattr(ingest_module, "parse_row", parse_row)
    totals = ingest(ledger, roots=[root], side=[SideLedger("broken", broken), SideLedger("permissions", kept)])
    assert totals["errors"] == 1 and totals["rows_inserted"] == 1
    conn = connect(ledger)
    assert conn.execute("SELECT error FROM files WHERE path = ?", (str(broken),)).fetchone()[0].startswith("TypeError:")
    assert conn.execute("SELECT COUNT(*) FROM ingest_runs WHERE finished_at IS NULL").fetchone()[0] == 0
    conn.close()


def test_one_ingest_at_a_time(tmp_path: Path):
    tmp_path.mkdir(exist_ok=True)
    with IngestLock(tmp_path), pytest.raises(AlreadyRunning):
        ingest(tmp_path, roots=[], side=[])


def test_discovery_walks_each_real_folder_once(tmp_path: Path):
    (tmp_path / ".claude" / "projects").mkdir(parents=True)
    (tmp_path / ".claude-a" / "projects").mkdir(parents=True)
    (tmp_path / ".claude-old" / "projects").mkdir(parents=True)
    os.symlink(tmp_path / ".claude-a", tmp_path / ".claude-alias")
    roots = discover_roots(
        [("claude-a", "claude", str(tmp_path / ".claude-a")), ("claude-b", "claude", str(tmp_path / ".claude"))], tmp_path
    )
    assert sorted(r.profile for r in roots) == ["claude-a", "claude-b", "claude-old"]


def drift_script():
    """scripts/drift.py: stdlib at its top, so it imports here without its own environment."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    import drift

    return drift


def born(monkeypatch, ages: dict[Path, float | None]) -> None:
    """Each file's birth, in seconds ago (None: unreadable), as `ingest.birth_time` will read it. Said here,
    because Linux's stat has no birth time to set; the platform's own reader has its test below."""
    now = time.time()
    by_inode = {path.stat().st_ino: None if ago is None else now - ago for path, ago in ages.items()}
    monkeypatch.setattr(ingest_module, "birth_time", lambda st: by_inode.get(st.st_ino))


def test_a_drift_turn_never_reaches_the_ledger(tmp_path: Path, monkeypatch):
    """What a drift turn leaves, Claude's under the default account and Codex's under its home, each born as
    long ago as the run's budget allows before drift removes it, beside an ordinary settled conversation of each."""
    drift = drift_script()
    account, codex_home = tmp_path / ".claude", tmp_path / ".codex"
    roots = [
        Root("claude", "claude", account, ("projects",)),
        Root("codex", "codex", codex_home, ("sessions", "archived_sessions")),
    ]
    sid, thread = str(uuid.uuid4()), str(uuid.uuid4())
    turn_dir = account / "projects" / ("-sealed-" + drift.WORK_DIR_NAME.format(kind="claude"))
    (turn_dir / sid / "tool-results").mkdir(parents=True)
    turn_file = turn_dir / f"{sid}.jsonl"
    turn_file.write_bytes(line({**user(0, "a drift fixture prompt"), "sessionId": sid}))
    sidecar = turn_dir / sid / "tool-results" / "out.txt"
    sidecar.write_text("a drift fixture tool result")
    day = codex_home / "sessions" / "2026" / "12" / "03"
    day.mkdir(parents=True)
    rollout = day / f"rollout-2026-12-03T10-00-00-{thread}.jsonl"
    rollout.write_bytes(b"".join(codex_lines()).replace(b'"c-1"', f'"{thread}"'.encode()))
    ordinary_dir = account / "projects" / "-repo"
    ordinary_dir.mkdir(parents=True)
    ordinary = ordinary_dir / "s-1.jsonl"
    ordinary.write_bytes(b"".join(claude_transcript()))
    ordinary_rollout = day / "rollout-2026-12-03T09-00-00-c-1.jsonl"
    ordinary_rollout.write_bytes(b"".join(codex_lines()))
    budget, settled = drift.TURN_BUDGET_SECONDS, SETTLE_SECONDS + 60
    born(monkeypatch, {turn_file: budget, sidecar: budget, rollout: budget, ordinary: settled, ordinary_rollout: settled})
    ledger = tmp_path / "agent-ledger"

    first = ingest(ledger, roots=roots, side=[], settle_seconds=SETTLE_SECONDS)
    drift.forget_turn(drift.Turn("claude", "9.8.7", "drift-claude", sid, tmp_path / "sealed", 0), account)
    rollout.unlink()  # forget_codex_turn: Codex's own `thread/delete`, else this, by the thread id
    assert not turn_file.exists() and ordinary.exists()
    ingest(ledger, roots=roots, side=[], settle_seconds=SETTLE_SECONDS)

    conn = connect(ledger, readonly=True)
    assert sorted(r[0] for r in conn.execute("SELECT path FROM files")) == sorted([str(ordinary), str(ordinary_rollout)])
    assert sorted(r[0] for r in conn.execute("SELECT session_id FROM sessions")) == ["c-1", "s-1"]
    assert not conn.execute("SELECT COUNT(*) FROM messages WHERE text LIKE '%drift fixture%'").fetchone()[0]
    conn.close()
    archived = [p for p in (ledger / RAW_DIRNAME).rglob("*") if p.is_file()]
    assert len(archived) == 2 and not [p for p in archived if sid in str(p) or thread in str(p)]
    assert first["files_settling"] == 3 and first["files_changed"] == 2 and first["errors"] == 0


def test_a_file_born_five_minutes_ago_waits_for_its_fifteenth_minute(tmp_path: Path, monkeypatch):
    assert SETTLE_SECONDS == 15 * 60
    claude, _, transcript = make_tree(tmp_path)
    ledger = tmp_path / "agent-ledger"
    born(monkeypatch, {transcript: 5 * 60})
    young = ingest(ledger, roots=[claude], side=[], settle_seconds=SETTLE_SECONDS)
    assert young["files_settling"] == 1 and young["files_changed"] == 0
    conn = connect(ledger, readonly=True)
    assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
    conn.close()
    born(monkeypatch, {transcript: 15 * 60 + 1})  # the next pass, past its 15th minute
    settled = ingest(ledger, roots=[claude], side=[], settle_seconds=SETTLE_SECONDS)
    assert settled["files_settling"] == 0 and settled["files_changed"] == 1
    conn = connect(ledger, readonly=True)
    assert conn.execute("SELECT COUNT(*) FROM sessions WHERE session_id = 's-1'").fetchone()[0] == 1
    conn.close()


def test_a_file_busy_for_an_hour_is_ingested(tmp_path: Path, monkeypatch):
    """The wait counts from birth: born an hour ago and written a second ago, it is read on this pass."""
    claude, _, transcript = make_tree(tmp_path)
    with transcript.open("ab") as handle:
        handle.write(line(user(900, "one more thing")))
    written = time.time() - 1
    os.utime(transcript, (written, written))
    born(monkeypatch, {transcript: 60 * 60})
    totals = ingest(tmp_path / "agent-ledger", roots=[claude], side=[], settle_seconds=SETTLE_SECONDS)
    assert totals["files_settling"] == 0 and totals["files_changed"] == 1
    conn = connect(tmp_path / "agent-ledger", readonly=True)
    assert conn.execute("SELECT size FROM files WHERE path = ?", (str(transcript),)).fetchone()[0] == transcript.stat().st_size
    conn.close()


def test_a_file_with_no_readable_birth_is_read_at_once(tmp_path: Path, monkeypatch):
    claude, _, transcript = make_tree(tmp_path)
    born(monkeypatch, {transcript: None})
    totals = ingest(tmp_path / "agent-ledger", roots=[claude], side=[], settle_seconds=SETTLE_SECONDS)
    assert totals["files_settling"] == 0 and totals["files_changed"] == 1


def test_the_platforms_birth_time_stays_put_while_the_file_grows(tmp_path: Path):
    path = tmp_path / "t.jsonl"
    path.write_bytes(line(user(0, "first")))
    if ingest_module.birth_time(path.stat()) is None:
        pytest.skip("this platform's stat records no birth time (Linux): the ingest reads a new file at once")
    assert time.time() - ingest_module.birth_time(path.stat()) < 60
    then = time.time() - (SETTLE_SECONDS + 60)
    os.utime(path, (then, then))  # an mtime before the birth moves the birth back with it
    with path.open("ab") as handle:
        handle.write(line(user(1, "second")))
    st = path.stat()
    assert time.time() - st.st_mtime < 60 and ingest_module.birth_time(st) == pytest.approx(then, abs=1)
    assert not ingest_module.settling(path, SETTLE_SECONDS)


# ── a reading command on a ledger nothing was ingested into ─────────────────


@pytest.mark.parametrize(
    "args",
    [
        ["export", "pairs"],
        ["audience"],
        ["trial-arms"],
        ["rack-calls"],
        ["search", "anything"],
    ],
)
def test_a_reading_command_on_a_fresh_install_says_so_in_one_line_and_creates_nothing(tmp_path, monkeypatch, args):
    """Plan 4.4.3's check: `tldrack ledger trial-arms` on a fresh install was a sqlite traceback, as was
    every other reading command (a read-only open cannot create the file). Now one line, exit 1."""
    from click.testing import CliRunner

    from tldrack.ledger.cli import ledger_group

    monkeypatch.setenv("TLDRACK_LEDGER_DIR", str(tmp_path / "ledger"))
    result = CliRunner().invoke(ledger_group, args)
    assert result.exit_code == 1 and result.exception is not None and isinstance(result.exception, SystemExit)
    assert "no conversations indexed yet: run `tldrack ledger ingest` first" in result.output
    assert "Traceback" not in result.output
    assert not (tmp_path / "ledger" / DB_NAME).exists()


# ── Which turn, and whether it is over ────────────────────────────────────────


def turn_ends(rows: list[dict]) -> list[tuple]:
    return [
        (turn.turn_id, turn.ended, turn.interrupted)
        for turn in fold_claude([line(row) for row in rows], path="/x/projects/p/s-1.jsonl").turns
    ]


def over(at: float) -> dict:
    return {"type": "system", "subtype": "turn_duration", "timestamp": iso(at), "sessionId": "s-1", "durationMs": 1000}


def test_a_claude_turn_has_the_id_of_its_opening_entry_and_ends_when_the_client_says_so():
    said = [user(0, "fold a boat", uuid="u-1"), assistant(5, [{"type": "text", "text": "folded"}])]
    assert turn_ends(said) == [("u-1", False, False)], "a last message is not an end: a hook can send the turn on"
    assert turn_ends([*said, over(6)]) == [("u-1", True, False)]
    assert turn_ends([*said, over(6), user(9, "and a kite", uuid="u-2")]) == [("u-1", True, False), ("u-2", False, False)]
    went_on = [*said, over(6), assistant(8, [{"type": "text", "text": "one more fold"}], "m2")]
    assert turn_ends(went_on) == [("u-1", False, False)]
    assert turn_ends([user(0, "fold a boat")]) == [(None, False, False)], "an entry with no id gives none"


def test_a_codex_turn_has_the_id_of_its_rollout_and_a_message_sent_into_it_is_of_the_same_turn():
    def ev(at, etype, **payload):
        return line({"timestamp": iso(at), "type": etype, "payload": payload})

    def asks(at, text):
        content = [{"type": "input_text", "text": text}]
        return ev(at, "response_item", type="message", role="user", content=content)

    head = ev(0, "session_meta", id="c-1", cwd="/repo", cli_version="0.165.0", source="cli", thread_source="user")
    first = [ev(1, "event_msg", type="task_started", turn_id="t-1"), asks(2, "fold a boat"), asks(4, "a wide one")]
    done = ev(6, "event_msg", type="task_complete", turn_id="t-1", last_agent_message="folded")
    cut = [
        ev(7, "event_msg", type="task_started", turn_id="t-2"),
        asks(8, "a kite"),
        ev(9, "event_msg", type="turn_aborted", reason="replaced"),
    ]
    turns = fold_codex([head, *first, done, *cut]).turns
    assert [(turn.turn_id, turn.ended, turn.interrupted) for turn in turns] == [
        ("t-1", False, False),
        ("t-1", True, False),
        ("t-2", True, False),
    ]


def test_an_older_ledger_gains_the_ids_and_keeps_its_turns(tmp_path: Path):
    claude, codex, _ = make_tree(tmp_path)
    ledger = tmp_path / "agent-ledger"
    ingest(ledger, roots=[claude, codex], side=[])
    with connect(ledger) as conn:
        before = conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
        conn.execute("ALTER TABLE turns DROP COLUMN turn_id")
        conn.execute("ALTER TABLE turns DROP COLUMN ended")
        conn.execute("PRAGMA user_version = 2")
    with connect(ledger) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
        rows = conn.execute("SELECT turn_id, ended FROM turns").fetchall()
    assert before and [tuple(row) for row in rows] == [(None, None)] * before, "not recorded, and not guessed"
