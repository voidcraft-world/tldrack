"""Property tests for the transcript and rollout readers: any bytes a file can hold are read, never raised on.

A transcript is appended to live by a CLI whose format moves, and the bridge reads it on every hook. So the
strategy here is "nearly an entry": the key names the folds read, with arbitrary JSON under them, mixed with
truncated lines, bytes that are not UTF-8, numbers past what Python will parse, and nesting past the decoder's
depth, so examples get past the first type check and into the folds. Every text is generated: nothing here
comes from a real session.

The profiles and the seed: tests/conftest.py § property tests.
"""

import json
from uuid import UUID

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from tldrack import codex_closing, codex_rollout, transcript
from tldrack.ledger.claude_fold import fold_claude
from tldrack.ledger.codex_fold import fold_codex

#: The conversation the invented rollout files name.
SESSION = str(UUID(int=7, version=4))

# ── strategies ───────────────────────────────────────────────────────────────

#: Any JSON value, NaN and infinities included (Python's encoder writes them and its decoder reads them back).
JSON_LEAF = st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=12)
JSON = st.recursive(
    JSON_LEAF,
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=8), inner, max_size=3),
    max_leaves=6,
)


def often(likely: st.SearchStrategy, rarely: st.SearchStrategy) -> st.SearchStrategy:
    """`likely` three draws in four, else `rarely`: enough of the expected shape to reach the deep branches."""
    return st.integers(min_value=0, max_value=3).flatmap(lambda roll: rarely if roll == 0 else likely)


def keyed(required: dict, optional: dict) -> st.SearchStrategy[dict]:
    """An object with a reader's key names, each holding the shape it expects or, now and then, anything at all."""
    loose = {key: often(value, JSON) for key, value in optional.items()}
    return st.fixed_dictionaries({key: often(value, JSON) for key, value in required.items()}, optional=loose)


def words(*values: str) -> st.SearchStrategy[str]:
    return often(st.sampled_from(values), st.text(max_size=12))


IDS = words("t1", "t2", "t3", "a1", "w1", "m1", "m2")
WHEN = words("2026-01-02T03:04:05Z", "2026-01-02T03:04:05", "2026-13-45", "")
TEXT = words(
    *("pytest -q", "npm test", "git commit -m x", "gh pr create", "3 passed", "1 failed", "Ship it?", " "),
    "<task-notification><task-id>a1</task-id><status>completed</status></task-notification>",
    "<task-notification><task-id>w1</task-id><status>killed</status></task-notification>",
    *("[Request interrupted by user]", "<command-name>/x</command-name>"),
)

#: A token count, or what a count field can hold instead: each reader parses these its own way.
ODD_COUNTS = ("12", "x", "", -1, 1.5, float("nan"), float("inf"), 10**30, True, None, [1], {})
TOKENS = st.one_of(st.integers(), st.sampled_from(ODD_COUNTS), JSON_LEAF)

CLAUDE_BLOCK = keyed(
    {"type": words("text", "tool_use", "tool_result")},
    {
        "text": TEXT,
        "id": IDS,
        "name": words("Bash", "Edit", "Write", "NotebookEdit", "AskUserQuestion", "Agent"),
        "input": keyed({}, {"command": TEXT, "file_path": TEXT, "notebook_path": TEXT}),
        "tool_use_id": IDS,
        "is_error": JSON_LEAF,
        "content": TEXT | st.lists(keyed({"type": words("text")}, {"text": TEXT}), max_size=2),
    },
)
CLAUDE_MESSAGE = keyed(
    {
        "usage": st.dictionaries(st.sampled_from(transcript.USAGE_KEYS), TOKENS, max_size=3),
        "content": often(st.lists(CLAUDE_BLOCK, max_size=3), TEXT),
    },
    {"id": IDS, "model": words("model-a", "model-b", ""), "role": words("assistant", "user")},
)
CLAUDE_ENTRY = keyed(
    {"type": words("assistant", "user", "assistant", "user", "queue-operation", "system"), "message": CLAUDE_MESSAGE},
    {
        "timestamp": WHEN,
        "isSidechain": JSON_LEAF,
        "isMeta": JSON_LEAF,
        "isCompactSummary": JSON_LEAF,
        "turnOrigin": words("human", "peer", "task_notification"),
        "content": TEXT,
        "toolUseResult": keyed(
            {"status": words("async_launched", "completed")},
            {"agentId": IDS, "taskId": IDS, "taskType": words("local_workflow")},
        ),
        "isApiErrorMessage": JSON_LEAF,
        "error": words("rate_limit", "Not A Token"),
        "apiErrorParams": keyed({}, {"rate_limit_info": keyed({}, {"rateLimitType": words("five_hour"), "resetsAt": JSON_LEAF})}),
    },
)
#: Mostly shaped entries, now and then any object at all.
CLAUDE_ENTRIES = often(CLAUDE_ENTRY, st.dictionaries(st.text(max_size=6), JSON, max_size=3))

CODEX_ENTRY = keyed(
    {"type": words("event_msg", "response_item", "turn_context", "session_meta")},
    {
        "timestamp": WHEN,
        "payload": keyed(
            {
                "type": words(
                    *("task_started", "task_complete", "user_message", "turn_aborted", "item_completed"),
                    *("message", "function_call", "custom_tool_call"),
                )
            },
            {
                "role": words("assistant", "user"),
                "phase": words("final_answer", "commentary"),
                "last_agent_message": TEXT,
                "turn_id": IDS,
                "content": st.lists(keyed({"type": words("output_text", "input_text")}, {"text": TEXT}), max_size=2),
            },
        ),
    },
)

#: Lines no entry encodes to: what a crash mid-write, a foreign tool or a hostile writer leaves in the file.
HOSTILE_LINES = (
    b"\xff\xfe not utf-8 \xc3\x28",
    b'{"type": "assistant", "message": {"usage": {"input_tokens": 1' + b"7" * 5000 + b"}}}",
    b"[" * 200_000 + b"]" * 200_000,
    b'{"type": "user", "message": ' * 2000,
    b"\x00\x00\x00",
    b"   ",
)


def lines_of(entries: st.SearchStrategy[dict]) -> st.SearchStrategy[list[bytes]]:
    """JSONL lines: whole entries, the same cut short or with a damaged end, bare JSON, the hostile lines above."""
    whole = entries.map(lambda entry: json.dumps(entry).encode())
    cut = st.tuples(whole, st.integers(min_value=0)).map(lambda pair: pair[0][: pair[1] % (len(pair[0]) + 1)])
    damaged = st.tuples(whole, st.binary(min_size=1, max_size=4)).map(lambda pair: pair[0][:-1] + pair[1])
    bare = JSON.map(lambda value: json.dumps(value).encode())
    noise = st.sampled_from(HOSTILE_LINES) | st.binary(max_size=24)
    return st.lists(often(whole, cut | damaged | bare | noise), max_size=8)


CLAUDE_LINES = lines_of(CLAUDE_ENTRIES)
CODEX_LINES = lines_of(CODEX_ENTRY)

# ── parse and scan ───────────────────────────────────────────────────────────


@given(CLAUDE_LINES)
def test_parse_and_scan_never_raise_and_usage_stays_a_count(lines):
    entries = transcript.parse_entries(lines)
    assert all(isinstance(entry, dict) for entry in entries)
    model, usage = transcript.scan_lines(lines)
    assert model is None or (isinstance(model, str) and model)
    assert set(usage) == set(transcript.USAGE_KEYS)
    for key, total in usage.items():
        assert type(total) is int and total >= 0, (key, total)


def test_a_usage_value_that_is_not_a_token_count_adds_nothing():
    """Shrunk by the property above: a negative count, a bool or a float in `usage` once moved the totals."""
    for value in (-1, True, 1.5, "3", None):
        line = json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": value}}}).encode()
        assert transcript.scan_lines([line])[1]["input_tokens"] == 0, value


def test_a_line_python_will_not_parse_is_skipped_by_every_reader(tmp_path):
    """Shrunk by the properties here: a number past the int-parse limit (ValueError) and nesting past the
    decoder's depth (RecursionError) escaped every JSONL reader's guard, which named only the decode errors.
    In `parse_entries` that failed the hook that read the transcript."""
    hostile = [HOSTILE_LINES[1], HOSTILE_LINES[2]]
    assert transcript.parse_entries(hostile) == []
    fold_codex(hostile)
    fold_claude(hostile, path="projects/demo/0000.jsonl")
    root = tmp_path / "codex"
    rollout = root / "sessions" / f"rollout-2026-01-02-{SESSION}.jsonl"
    rollout.parent.mkdir(parents=True)
    rollout.write_bytes(b"\n".join([*hostile, b'{"type": "kept"}']) + b"\n")
    records = codex_rollout.read_codex_records(str(rollout), str(root), SESSION, codex_rollout.APPROVAL_TAIL_BYTES)
    assert list(records) == [{"type": "kept"}]


def test_an_id_or_type_that_is_a_list_is_read_as_no_match():
    """Shrunk by the properties here: membership in a dict or a set hashes its operand, so a `tool_use_id` or
    a Codex payload `type` that is a list raised TypeError in the fold that met it."""
    entry = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": []}]}}
    assert transcript.fold_tool_events({}, [entry]) == {}
    assert transcript.fold_turn_trace(None, [entry])["pending"] == {}
    fold_codex([b'{"type": "response_item", "timestamp": null, "payload": {"type": []}}'])


# ── the folds: never raise, and two halves fold to the whole ─────────────────
# TranscriptTracker._read_since feeds each fold the newly committed lines of a growing file, so a file read
# in two pieces must fold to what it folds to in one.

FOLDS = {
    "background_agents": (transcript.fold_background_agents, frozenset()),
    "background_workflows": (transcript.fold_background_workflows, frozenset()),
    "turn_trace": (transcript.fold_turn_trace, None),
    "turn_opening": (transcript.fold_turn_opening, None),
    "stop_failure": (transcript.fold_stop_failure, None),
    "closing": (transcript.fold_closing, (None, transcript.NO_CLOSING)),
    "tool_events": (transcript.fold_tool_events, {}),
}


@given(entries=st.lists(CLAUDE_ENTRIES, max_size=6), cut=st.integers(min_value=0, max_value=6))
# Drawn by the weekly long run: a tool_use `name` that is a list was tested for membership in a frozenset (TypeError).
@example(entries=[{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": []}]}}], cut=0)
# A content list may hold something that is no block.
@example(entries=[{"type": "assistant", "message": {"content": ["no block"]}}], cut=0)
def test_a_fold_in_two_halves_is_the_fold_whole(entries, cut):
    for name, (fold, start) in FOLDS.items():
        whole = fold(start, entries)
        assert fold(fold(start, entries[:cut]), entries[cut:]) == whole, name


@given(entries=st.lists(CLAUDE_ENTRIES, max_size=6))
@example(entries=[{"type": "user", "isSidechain": True, "isCompactSummary": True}])
def test_only_an_entry_of_the_main_conversation_opens_its_turn(entries):
    opening = transcript.fold_turn_opening(None, entries)
    assert opening is None or (opening["type"] == "user" and not opening.get("isSidechain"))


@given(CLAUDE_LINES)
@example([b'{"type": "assistant", "message": {"usage": {"input_tokens": "x"}}}'])
@example([b'{"type": "assistant", "message": {"content": [{"type": "text", "text": true}]}}'])
def test_the_claude_ledger_fold_never_raises(lines):
    fold_claude(lines, path="projects/demo/0000.jsonl")
    fold_claude(lines, path="projects/demo/0000/subagents/agent-a1.jsonl", meta={"name": "helper"})


@given(CLAUDE_LINES)
def test_the_codex_ledger_fold_never_raises_on_claude_shapes(lines):
    fold_codex(lines)


#: JSON inside a field, nested past the decoder's depth: a call's `arguments`, and a guardian thread's verdict text.
DEEP = "[" * 100_000 + "]" * 100_000


@given(CODEX_LINES)
# Each in-field decode caught ValueError alone, so nesting past the decoder's depth raised RecursionError.
@example([json.dumps({"type": "response_item", "payload": {"type": "function_call", "arguments": DEEP}}).encode()])
@example(
    [
        json.dumps({"type": "session_meta", "payload": {"id": "s", "thread_source": "guardian_review"}}).encode(),
        json.dumps({"type": "event_msg", "payload": {"type": "agent_message", "message": DEEP}}).encode(),
    ]
)
def test_the_codex_ledger_fold_never_raises_on_codex_shapes(lines):
    fold_codex(lines)


# ── a rollout file inside an invented config directory ───────────────────────


@pytest.fixture(scope="module")
def codex_home(tmp_path_factory):
    root = tmp_path_factory.mktemp("codex-home")
    (root / "sessions" / "2026").mkdir(parents=True)
    return root


@given(
    lines=CODEX_LINES,
    tail=st.booleans(),
    max_bytes=st.integers(min_value=1, max_value=4096) | st.just(codex_rollout.APPROVAL_TAIL_BYTES),
    reverse=st.booleans(),
)
def test_a_rollout_yields_objects_or_nothing(codex_home, lines, tail, max_bytes, reverse):
    path = codex_home / "sessions" / "2026" / f"rollout-2026-01-02-{SESSION}.jsonl"
    path.write_bytes(b"\n".join(lines) + (b"\n" if tail else b""))
    records = list(codex_rollout.read_codex_records(str(path), str(codex_home), SESSION, max_bytes, reverse=reverse))
    assert all(isinstance(record, dict) for record in records)
    turn = codex_closing.NO_TURN
    for record in records:
        turn = codex_closing.fold_codex_turn(turn, record)
        assert turn.closing is None or isinstance(turn.closing, transcript.Closing)
        assert turn.request is None or isinstance(turn.request, str)
    whole = codex_closing.read_codex_turn(str(path), str(codex_home), SESSION)
    assert isinstance(whole, codex_closing.CodexTurn)
