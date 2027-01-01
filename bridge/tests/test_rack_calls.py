"""`ledger/rack_calls.py`: which shell commands are rack calls, how their output is matched and counted, and
the cohorts a ledger's conversations fall into. Every byte figure below is counted by hand in its comment."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from tldrack.ledger import ingest as ingest_module
from tldrack.ledger.cli import ledger_group
from tldrack.ledger.ingest import Root, ingest
from tldrack.ledger.rack_calls import Source, classify_command, measure, measure_claude, measure_codex, render
from tldrack.ledger.store import connect

BASE = 1793527200.0


@pytest.fixture(autouse=True)
def settled_at_once(monkeypatch):
    """Fresh files are ingested at once: `test_ledger.py` § settled_at_once owns why."""
    monkeypatch.setattr(ingest_module, "SETTLE_SECONDS", 0)


# ── the classifier ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("command", "verbs", "other"),
    [
        ("tldrack lead status", ["cli:lead status"], False),
        ("cd /repo && tldrack lead brief 2>&1 | head -50", ["cli:lead brief"], False),
        ("timeout 30 tldrack lead wait", ["cli:lead wait"], False),
        ("TLDRACK_STATUS_PORT=7791 uv run --project bridge tldrack up --port 7781", ["cli:up"], False),
        ('X=$(tldrack plan status --json); echo "$X"', ["cli:plan status"], False),
        ("for s in S1 S2; do tldrack lead peek $s | tail -5; done", ["cli:lead peek"], False),
        ("if tldrack up --no-start; then echo up; fi", ["cli:up"], False),
        ("tldrack lead ready --title 'a && b' --body-file /tmp/b.md && git status", ["cli:lead ready"], True),
        ("cat > /tmp/b.md <<'EOF'\nfix it\nEOF\ntldrack lead tell S2 --file /tmp/b.md", ["cli:lead tell"], False),
        ("tldrack plan note 6.8 'done' | tail -1; rm -rf /tmp/x", ["cli:plan note"], False),
        ("curl -s http://127.0.0.1:7682/snapshot | jq '.sessions|length'", ["http:/snapshot"], False),
        ("curl -s localhost:7791/plugin/laya/status?x=1", ["http:/plugin/laya/status"], False),
        (
            "python3 - <<'EOF'\nimport urllib.request\nurllib.request.urlopen('http://localhost:7682/lead/state')\nEOF",
            ["http:/lead/state"],
            False,
        ),
        # Mentions, never calls.
        ('git commit -m "fix; tldrack lead status reads right"', [], True),
        ("cat > notes.md <<EOF\ntldrack lead ready\nhttp://127.0.0.1:7682/snapshot\nEOF", [], False),
        ("grep -rn tldrack .", [], True),
        ("echo tldrack lead status", [], False),
        ("# tldrack lead status\nls", [], True),
        ("curl -s https://example.test/7682", [], True),
        ("curl -s http://127.0.0.1:8080/snapshot", [], True),
    ],
)
def test_a_rack_call_is_tldrack_in_command_position_or_a_bridge_url(command, verbs, other):
    found = classify_command(command)
    assert found.verbs == verbs
    assert found.other is other


def test_every_rack_call_in_one_command_is_listed():
    found = classify_command("tldrack lead merge S9 && tldrack lead close S9; tldrack lead status | sed -n 1,9p")
    assert found.verbs == ["cli:lead merge", "cli:lead close", "cli:lead status"] and not found.other


def test_reading_a_rack_background_output_file_is_rack_output():
    command = "cat /t/tasks/tk1.output; tldrack lead status"
    assert not classify_command(command, rack_tasks={"tk1"}).other
    assert classify_command(command, rack_tasks={"zz"}).other


# ── one Claude conversation ─────────────────────────────────────────────────


def iso(seconds: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(BASE + seconds)) + ".000Z"


def entry(kind: str, uid: str, at: float, content, session: str = "s-lead", **extra) -> dict:
    return {
        "type": kind,
        "uuid": uid,
        "timestamp": iso(at),
        "sessionId": session,
        "cwd": "/repo",
        "message": {"role": kind, "content": content},
        **extra,
    }


def bash(call_id: str, command: str, **extra) -> dict:
    return {"type": "tool_use", "id": call_id, "name": "Bash", "input": {"command": command, **extra}}


def result(call_id: str, content) -> dict:
    return {"type": "tool_result", "tool_use_id": call_id, "content": content}


NOTE = (
    "<task-notification>\n<task-id>tk1</task-id>\n<tool-use-id>b3</tool-use-id>\n<status>completed</status>\n</task-notification>"
)

LEAD = [
    {"type": "api-request", "params": "x" * 500},  # a request copy: never counted
    {"type": "attachment", "attachment": {"type": "hook_additional_context", "content": "y" * 300}},  # not counted
    entry("user", "u1", 0, '<rack-wake launch="lead"/> go'),  # 29
    entry("assistant", "u2", 1, [bash("b1", "tldrack lead status")]),  # {"command":"tldrack lead status"} 33
    entry("user", "u3", 2, [result("b1", "état ok")]),  # é is two bytes: 8
    entry("assistant", "u4", 3, [bash("b2", "git status")]),  # {"command":"git status"} 24
    entry("user", "u5", 4, [result("b2", "clean")]),  # 5
    entry("assistant", "u6", 5, [bash("b3", "tldrack lead wait", run_in_background=True)]),  # 56
    entry(
        "user",
        "u7",
        6,
        [result("b3", "Command running in background with ID: tk1. Output is being written to: /t/tasks/tk1.output")],  # 91
        toolUseResult={"backgroundTaskId": "tk1"},
    ),
    entry("user", "u8", 60, NOTE),  # 19+1+22+1+29+1+26+1+20 = 120
    entry(
        "assistant", "u9", 61, [{"type": "tool_use", "id": "b4", "name": "Read", "input": {"file_path": "/t/tasks/tk1.output"}}]
    ),  # 35
    entry("user", "u10", 62, [result("b4", [{"type": "text", "text": "NEW: S2 ready"}])]),  # 13
    entry("assistant", "u11", 63, [bash("b5", "tldrack lead close S1 && gh pr view 3")]),  # 51
    entry("user", "u12", 64, [result("b5", "closed\nPR 3 open")]),  # 16
    entry(
        "assistant",
        "u13",
        65,
        [
            {"type": "thinking", "thinking": "", "signature": "z" * 80},  # never counted
            {"type": "text", "text": "done"},  # 4
            bash("b6", "tldrack lead peek S2"),  # {"command":"tldrack lead peek S2"} 34; no result ever: UNMATCHED
        ],
    ),
    entry(
        "user", "u14", 66, [{"type": "image", "source": {"type": "base64", "data": "AAAA"}}]
    ),  # an image: counted, not measured
]
#: 29+33+8+24+5+56+91+120+35+13+51+16+4+34
LEAD_OBSERVED = 519


def lines(rows: list[dict]) -> list[bytes]:
    return [json.dumps(r, ensure_ascii=False).encode() for r in rows]


def test_a_claude_conversation_counts_rack_output_on_the_same_basis_as_its_context():
    m = measure_claude(lines(LEAD))
    assert m.observed == LEAD_OBSERVED
    assert m.images == 1 and m.prompts_lead and not m.prompts_worker
    assert set(m.calls) == {"b1", "b3", "b5", "b6"}  # git status is not one
    assert m.calls["b1"].result_bytes == 8 and not m.calls["b1"].mixed
    background = m.calls["b3"]
    assert background.background and background.task_id == "tk1"
    assert background.result_bytes == 91
    assert background.deferred_bytes == 120 + 13 and background.deferred_seen  # the notification and the read
    assert m.calls["b5"].mixed and m.calls["b5"].result_bytes == 16
    assert m.calls["b6"].result_bytes is None  # missing output is unmatched, never zero


def test_a_resume_copies_entries_that_are_counted_once():
    m = measure_claude(lines(LEAD))
    measure_claude(lines([*LEAD[2:5], entry("user", "u20", 70, "again")]), into=m)  # "again": 5
    assert m.copied_entries == 3 and m.observed == LEAD_OBSERVED + 5


# ── one Codex conversation ──────────────────────────────────────────────────


def codex(kind: str, payload: dict, at: float = 0) -> dict:
    return {"timestamp": iso(at), "type": kind, "payload": payload}


def codex_rows(prompt: str) -> list[dict]:
    script = 'text(await tools.exec_command({cmd:"cd /repo && tldrack lead brief", workdir:"/repo"}))'  # 87
    return [
        codex("session_meta", {"id": "c-1", "cwd": "/repo", "cli_version": "0.165.0", "source": "cli"}),
        codex("turn_context", {"model": "gpt-5-codex", "cwd": "/repo"}),
        codex("response_item", {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "d" * 400}]}),
        codex("response_item", {"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}, 1),
        codex("response_item", {"type": "custom_tool_call", "call_id": "x1", "name": "exec", "input": script}, 2),
        codex(
            "response_item",
            {
                "type": "custom_tool_call_output",
                "call_id": "x1",
                "output": [{"type": "input_text", "text": "brief ✓"}],
            },  # ✓ is three bytes: 9
            3,
        ),
        codex(
            "response_item",
            {"type": "function_call", "call_id": "f1", "name": "shell", "arguments": '{"command":["bash","-lc","ls"]}'},  # 31
            4,
        ),
        codex("response_item", {"type": "function_call_output", "call_id": "f1", "output": "a b"}, 5),  # 3
        codex("response_item", {"type": "reasoning", "summary": [], "encrypted_content": "e" * 90}, 6),  # never counted
    ]


def test_a_codex_conversation_reads_exec_scripts_and_shell_argv():
    prompt = '<lead-message from="lead" run="R1" step="S1"/> go'  # 49
    m = measure_codex(lines(codex_rows(prompt)))
    assert m.prompts_worker and not m.prompts_lead
    assert set(m.calls) == {"x1"} and m.calls["x1"].verbs == ["cli:lead brief"] and m.calls["x1"].result_bytes == 9
    assert m.observed == 49 + 87 + 9 + 31 + 3


# ── a ledger: threads, cohorts and the report ───────────────────────────────


def write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(line + b"\n" for line in lines(rows)))


def make_ledger(tmp_path: Path) -> Path:
    claude = tmp_path / ".claude"
    project = claude / "projects" / "-repo"
    write(project / "s-lead.jsonl", LEAD)
    # A resume: a new file that carries the thread's first entries, then goes on.
    resume = [*LEAD[2:5], entry("assistant", "u30", 80, [bash("b7", "tldrack lead status")], session="s-lead-2")]
    resume.append(entry("user", "u31", 81, [result("b7", "S" * 100)], session="s-lead-2"))
    write(project / "s-lead-2.jsonl", resume)
    # The lead's subagent, joined to its conversation by the session it runs under.
    subagent = [
        entry("user", "a1", 10, "look around", isSidechain=True),
        entry("assistant", "a2", 11, [bash("h1", "curl -s http://127.0.0.1:7682/snapshot")], isSidechain=True),
        entry("user", "a3", 12, [result("h1", '{"sessions":[]}')], isSidechain=True),
    ]
    write(project / "s-lead" / "subagents" / "agent-a1.jsonl", subagent)
    worker = [
        entry("user", "w1", 20, '<lead-message from="lead" run="R1" step="S1"/> brief', session="s-work"),
        entry("assistant", "w2", 21, [bash("w3", "tldrack lead brief")], session="s-work"),
        entry("user", "w4", 22, [result("w3", "B" * 50)], session="s-work"),
    ]
    write(project / "s-work.jsonl", worker)
    write(project / "s-quiet.jsonl", [entry("user", "q1", 30, "secret operator words", session="s-quiet")])
    codex_root = tmp_path / ".codex"
    write(codex_root / "sessions" / "2026" / "11" / "01" / "rollout-c-1.jsonl", codex_rows("plain question"))
    ledger = tmp_path / "agent-ledger"
    roots = [Root("claude", "claude", claude, ("projects",)), Root("codex", "codex", codex_root, ("sessions",))]
    assert ingest(ledger, roots=roots, side=[])["errors"] == 0
    return ledger


def test_a_message_from_another_session_makes_nobody_a_lead_or_a_worker(tmp_path: Path):
    told = [
        entry("user", "m1", 20, '<session-message from="rs-dev-b" id="5f2c"/> the port moved', session="s-told"),
        entry("assistant", "m2", 21, [bash("m3", "tldrack status")], session="s-told"),
        entry("user", "m4", 22, [result("m3", "B" * 50)], session="s-told"),
    ]
    root = tmp_path / ".claude"
    write(root / "projects" / "-repo" / "s-told.jsonl", told)
    ledger = tmp_path / "agent-ledger"
    ingest(ledger, roots=[Root("claude", "claude", root, ("projects",))], side=[])
    conn = connect(ledger, readonly=True)
    try:
        cohorts = measure(conn, sample=50)["cohorts"]
    finally:
        conn.close()
    assert [cohorts[name]["conversations"] for name in ("lead", "worker", "plain")] == [0, 0, 1]


def test_conversations_fall_into_cohorts_and_a_resume_joins_its_thread(tmp_path: Path):
    ledger = make_ledger(tmp_path)
    conn = connect(ledger, readonly=True)
    try:
        report = measure(conn, sample=50)
    finally:
        conn.close()
    lead, worker, plain = (report["cohorts"][name] for name in ("lead", "worker", "plain"))

    # LEAD: the thread (two main files) and its subagent are ONE conversation.
    assert lead["conversations"] == 1 and lead["files"] == 3 and lead["copied_entries_skipped"] == 3
    # 519, plus the resume's new 33 + 100, plus the subagent's 11 + 52 + 15
    # ({"command":"curl -s http://127.0.0.1:7682/snapshot"} is 12 + 38 + 2)
    assert lead["observed_bytes"] == LEAD_OBSERVED + 133 + 78
    assert (lead["calls"], lead["matched"], lead["unmatched"]) == (6, 5, 1)
    assert (lead["calls_cli"], lead["calls_http"]) == (5, 1)
    assert (lead["background"], lead["deferred_seen"], lead["deferred_unseen"]) == (1, 1, 0)
    # b1 8 · b3 91 + 133 deferred · b5 16 (mixed) · b7 100 · h1 15
    assert lead["rack_bytes"]["upper"] == 8 + 224 + 16 + 100 + 15
    assert lead["rack_bytes"]["lower"] == 8 + 224 + 100 + 15
    assert lead["mixed_calls"] == 1
    # The mixed close has no pure close to compare with, so its estimate is all of it.
    assert lead["rack_bytes"]["estimate"] == lead["rack_bytes"]["upper"]
    assert lead["share"]["upper"] == pytest.approx(363 / 730)

    # A worker conversation is in the sample; a plain one only with a rack call: the Codex one (its exec
    # script runs `tldrack lead brief`), never the quiet one.
    assert worker["conversations"] == 1 and worker["rack_bytes"]["upper"] == 50
    assert plain["conversations"] == 1 and plain["conversations_by_source"] == {"codex": 1}
    assert plain["rack_bytes"]["upper"] == 9 and plain["observed_bytes"] == 14 + 87 + 9 + 31 + 3  # "plain question" 14

    sample = {row["call_id"]: row for row in report["sample"]}
    assert sample["b6"]["result_bytes"] is None and sample["b3"]["deferred_bytes"] == 133


def test_the_report_carries_counts_and_verbs_never_text(tmp_path: Path):
    ledger = make_ledger(tmp_path)
    conn = connect(ledger, readonly=True)
    try:
        report = measure(conn)
    finally:
        conn.close()
    text = "\n".join(render(report)) + json.dumps(report)
    for private in ("secret operator words", "état ok", "NEW: S2 ready", "gh pr view", "/t/tasks", "s-lead", "/repo"):
        assert private not in text
    assert "cli:lead status" in text and "UNMATCHED 1" in text


def test_the_window_and_the_machine_kinds(tmp_path: Path):
    conn = connect(tmp_path / "ledger")
    for file_id, kind, started, session in (
        (1, "main", BASE, "old"),
        (2, "main", BASE + 40 * 86400, "new"),
        (3, "headless", BASE + 40 * 86400, "h"),
        (4, "subagent", BASE + 41 * 86400, "old"),  # its parent started before the window
    ):
        conn.execute(
            "INSERT INTO files (id, path, source, role, first_seen) VALUES (?, ?, 'claude', 'transcript', 0)",
            (file_id, f"/f{file_id}"),
        )
        conn.execute(
            "INSERT INTO sessions (file_id, source, kind, session_id, parent_session_id, started_at) VALUES (?, 'claude', ?, ?, ?, ?)",
            (file_id, kind, session, session if kind == "subagent" else None, started),
        )
    conn.commit()
    call = [entry("assistant", "x", 0, [bash("c1", "tldrack lead status")]), entry("user", "y", 1, [result("c1", "ok")])]
    read = lambda row: Source(lines(call), "source")  # noqa: E731
    report = measure(conn, read=read)
    conn.close()
    assert report["window"]["end"] == BASE + 41 * 86400
    assert report["excluded_files"] == {"headless": 1}
    assert report["conversations_without_main_file"] == 1
    assert report["cohorts"]["plain"]["conversations"] == 2  # file 2, and the subagent on its own; file 1 is too old


def test_the_cli_prints_the_report(tmp_path: Path, monkeypatch):
    ledger = make_ledger(tmp_path)
    monkeypatch.setenv("TLDRACK_LEDGER_DIR", str(ledger))
    out = CliRunner().invoke(ledger_group, ["rack-calls", "--json"])
    assert out.exit_code == 0, out.output
    assert json.loads(out.output)["cohorts"]["lead"]["conversations"] == 1
    out = CliRunner().invoke(ledger_group, ["rack-calls", "--until", "2026-01-01"])
    assert out.exit_code == 0 and "── LEAD · 0 conversations" in out.output
