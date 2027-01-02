"""Property tests for hook payloads: whatever an agent CLI relays, the bridge answers it and keeps serving.

A hook's body is the CLI's raw stdin JSON, whose shape moves with every CLI release, and any local process
can POST one. So the pure helpers must take any payload, and the route must answer 2xx or 4xx, never 5xx,
with `/snapshot` still answering after it. Every payload is generated: nothing here comes from a real session.

The profiles and the seed: tests/conftest.py § property tests.
"""

import http.client
import json
import os
import select
import socket
import subprocess
import sys
import time
from urllib.parse import urlencode

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from test_property_transcripts import HOSTILE_LINES, JSON, TEXT, keyed, often, words
from ports import free_port
from test_standalone import RUNNER, request

from tldrack import antigravity_hooks, attention, main, pane_typist, session_names

# ── strategies ───────────────────────────────────────────────────────────────

#: Every event a profile kind's hooks file relays, and the kind that relays it.
KIND_EVENTS = [(kind, event) for kind, events in main.HOOK_EVENTS_BY_KIND.items() for event in events]
EVENTS = sorted({event for _kind, event in KIND_EVENTS})
#: Every state a hook table can name.
HOOK_TABLE_STATES = {
    *main.HOOK_STATES.values(),
    *main.CODEX_HOOK_STATES.values(),
    *antigravity_hooks.HOOK_STATES.values(),
}
ROW_STATES = ("free", "busy", "attention", "background")

TOOL_INPUT = keyed(
    {},
    {
        "command": TEXT,
        "file_path": TEXT,
        "cwd": TEXT,
        "questions": st.lists(keyed({"question": TEXT}, {"options": st.lists(TEXT, max_size=2)}), max_size=2),
        "CommandLine": TEXT,
        "AbsolutePath": TEXT,
    },
)
PAYLOAD = keyed(
    {"hook_event_name": often(st.sampled_from(EVENTS), st.text(max_size=8))},
    {
        "session_id": words("00000000-0000-4000-8000-000000000001"),
        "transcript_path": words("/nowhere/x.jsonl", "../../x.jsonl", ""),
        "cwd": words("/", "/nowhere", "relative"),
        "tool_name": words("Bash", "Edit", "Write", "AskUserQuestion", "apply_patch", "run_command"),
        "tool_input": TOOL_INPUT,
        "tool_response": JSON,
        "message": words("Claude is waiting for your input", "Claude needs your permission"),
        "source": words("startup", "resume", "compact", "clear"),
        "agent_id": words("a1", ""),
        "agent_type": words("general-purpose"),
        "prompt": TEXT,
        "turn_id": words("t1"),
        "model": words("model-a"),
        "task_id": words("1"),
        "toolName": words("run_command"),
        "toolArgs": JSON,
    },
)

# ── the pure helpers ─────────────────────────────────────────────────────────


@given(event=often(st.sampled_from(EVENTS), st.text(max_size=12)), payload=PAYLOAD)
# Drawn by the weekly long run: a `source` that is a list was tested for membership in a frozenset (TypeError).
@example(event="SessionStart", payload={"source": []})
def test_the_hook_helpers_take_any_payload(event, payload):
    assert main.fresh_for_event(event, payload) in (True, False, main.KEEP)
    assert main.is_subagent_hook(payload) in (True, False)


@given(stored=often(st.sampled_from(ROW_STATES), st.none() | st.text(max_size=8)))
def test_a_subagent_hook_leaves_the_row_in_a_row_state(stored):
    assert main.subagent_work_state(stored) in (None, "busy", "background")


@given(pair=st.sampled_from(KIND_EVENTS), payload=PAYLOAD)
def test_every_event_a_table_holds_maps_to_a_known_state(pair, payload):
    """`/hook` reads each kind's events through its own table: agy's through its module, the rest through main."""
    kind, event = pair
    if event == main.instruction_context.EVENT:
        assert event not in main.HOOK_STATES
        return
    if kind == antigravity_hooks.KIND:
        state = antigravity_hooks.hook_state(event, antigravity_hooks.normalize_payload(payload))
    else:
        state = main.hook_state(event, payload)
    assert state in HOOK_TABLE_STATES, (kind, event, state)


@pytest.fixture(scope="module")
def names(tmp_path_factory):
    return session_names.SessionNameStore(tmp_path_factory.mktemp("names") / "names.json")


@given(prompt=often(TEXT, JSON))
def test_a_prompt_of_any_shape_is_read_without_raising(names, prompt):
    """`UserPromptSubmit` hands the payload's `prompt`, any JSON value, to each of these unguarded."""
    assert session_names.rack_typed(prompt) in (True, False)
    assert session_names.prompt_name(prompt) is None or isinstance(prompt, str)
    names.note_prompt("vc-1", prompt)
    attention.prompt_origin(prompt)
    pane_typist.rack_marker(prompt)


# ── the route, on a whole status-only bridge ─────────────────────────────────


@pytest.fixture(scope="module")
def bridge(tmp_path_factory):
    """One bridge for every example: `test_standalone.RUNNER`, sealed in its own home and tmux directory.

    Its output goes to a file, never a pipe: a bridge logging 100 hooks into a pipe nobody drains fills it
    and blocks mid-request. Yields the status port and that log, whose tail a red example prints."""
    root = tmp_path_factory.mktemp("hook-bridge")
    home = root / "home"
    home.mkdir()
    log = root / "bridge.log"
    status_port = free_port()
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", ""), "TMUX_TMPDIR": str(root)}
    with log.open("wb") as sink:
        proc = subprocess.Popen(
            [sys.executable, "-c", RUNNER, str(free_port()), str(status_port), str(root)],
            env=env,
            cwd=root,
            stdout=sink,
            stderr=subprocess.STDOUT,
        )
    try:
        deadline = time.monotonic() + 30
        while True:
            if proc.poll() is not None:
                pytest.fail(f"the bridge exited {proc.returncode}: {log.read_text()[-2000:]}")
            try:
                if request(status_port, "GET", "/snapshot")[0] == 200:
                    break
            except OSError:
                pass
            assert time.monotonic() < deadline, "no /snapshot 200 within 30 s"
            time.sleep(0.05)
        yield status_port, log
    finally:
        try:
            request(status_port, "POST", "/shutdown", body={})
            proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait(timeout=10)


BODY = often(
    PAYLOAD.map(lambda payload: json.dumps(payload).encode()),
    JSON.map(lambda value: json.dumps(value).encode()) | st.sampled_from(HOSTILE_LINES) | st.binary(max_size=24),
)
QUERY = st.fixed_dictionaries(
    {"event": often(st.sampled_from(EVENTS), st.text(max_size=8))},
    optional={
        # vc-1 is a name the rack mints: the only kind whose first prompt writes a label (session_names.py).
        "session": words("property-row", "vc-1", "bad name", ""),
        "agent": words(antigravity_hooks.AGENT_PARAM),
    },
)


#: A `prompt` of each JSON type, and one the rack types: `UserPromptSubmit` reads it in four places (main.py).
PROMPT_VALUES = (None, True, 0, -1.5, "", "a prompt", "<rack-wake x>", [], ["a"], {}, {"text": "a"})


def prompts_of_every_type(session: str | None) -> list[tuple[dict, bytes, None, None]]:
    query = {"event": "UserPromptSubmit", **({} if session is None else {"session": session})}
    payload = {"hook_event_name": "UserPromptSubmit"}
    return [(query, json.dumps({**payload, "prompt": prompt}).encode(), None, None) for prompt in PROMPT_VALUES]


#: A `Content-Length` no client should send: not a count of bytes. It goes with an empty body, so a declared length
#: the body does not hold cannot leave the bridge waiting on bytes that never come.
BAD_LENGTHS = ("x", "", "1.5", "0x10", "twelve", "-", "-1")
#: One hook as a CLI relays it: the query, the raw body, the pane header the http relay adds, and now and then a
#: malformed `Content-Length` in place of the true one.
HOOK = st.tuples(
    QUERY,
    BODY,
    st.none() | st.sampled_from(["%1", "%999", "", "not a pane"]),
    often(st.none(), st.sampled_from(BAD_LENGTHS)),
)
#: Each example is a session's run of hooks and then one `/snapshot`, which shells out to tmux and is the slow
#: half; a quarter as many examples as the profile's, each up to six hooks, covers more hooks in less time.
ROUTE_EXAMPLES = max(1, settings.default.max_examples // 4)


@settings(max_examples=ROUTE_EXAMPLES)
@given(hooks=st.lists(HOOK, min_size=1, max_size=6))
# Shrunk on this branch: a body holding a number past the int-parse limit dropped the connection unanswered.
@example(hooks=[({"event": "Stop"}, HOSTILE_LINES[1], None, None), ({"event": "Stop"}, HOSTILE_LINES[2], None, None)])
# A prompt of every JSON type, on a minted name (its first prompt is read for a label) and on the default session.
@example(hooks=[*prompts_of_every_type("vc-1"), *prompts_of_every_type(None)])
# Drawn by the weekly long run: a `transcript_path` holding a NUL raised ValueError in `realpath`, a 5xx.
@example(hooks=[({"event": "Stop"}, json.dumps({"transcript_path": "/nowhere/\x00.jsonl", "cwd": "/"}).encode(), None, None)])
# Drawn by the weekly long run once that was fixed: the same list `source` raised in tasks.fold_task_event.
@example(hooks=[({"event": "SessionStart"}, json.dumps({"hook_event_name": "SessionStart", "source": []}).encode(), None, None)])
# A `Content-Length` that is not a number raised ValueError in `int()` and dropped the connection unanswered.
@example(hooks=[({"event": "Stop"}, b"", None, "x")])
# Drawn by the long run (seed 1325288205): a `tool_name` that is a list raised TypeError in missions.note_tool. With it
# the one key the strategy never draws, read the same way: a SessionEnd `reason` that is a list.
@example(
    hooks=[
        ({"event": "PreToolUse"}, json.dumps({"hook_event_name": "PreToolUse", "tool_name": []}).encode(), None, None),
        ({"event": "SessionEnd"}, json.dumps({"hook_event_name": "SessionEnd", "reason": []}).encode(), None, None),
    ]
)
def test_any_hook_is_answered_and_the_bridge_keeps_serving(bridge, hooks):
    port, log = bridge
    for query, body, pane, bad_length in hooks:
        headers = {"Content-Type": "application/json", **({} if pane is None else {main.PANE_HEADER: pane})}
        if bad_length is not None:
            body, headers["Content-Length"] = b"", bad_length
        try:
            status, _, answer = raw_post(port, "/hook?" + urlencode(query), body, headers)
        except OSError as err:  # a handler that raised drops the connection with no answer at all
            pytest.fail(f"no answer ({err!r}); the bridge's log ends:\n{log.read_text()[-1500:]}")
        assert 200 <= status < 500, (status, answer[:300], log.read_text()[-1500:])
        assert bad_length is None or status == 400, (bad_length, status, answer[:300])
    assert request(port, "GET", "/snapshot")[0] == 200


def test_a_refused_hook_reads_the_whole_body_before_it_answers(bridge):
    """Found by the property above, as a flake: a 400 sent over an unread body closed onto bytes the kernel still
    held, which reset the connection, so a CLI still sending saw a reset where the 400 was. Half a body sent, the
    bridge must still be reading; the rest sent, it answers the 400."""
    port, _log = bridge
    body = b"x" * 4096
    head = f"POST /hook?event=NotAnEvent HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(body)}\r\n\r\n"
    with socket.create_connection(("127.0.0.1", port), timeout=10) as conn:
        conn.sendall(head.encode() + body[:2048])
        assert select.select([conn], [], [], 0.3)[0] == [], "answered before reading the body"
        conn.sendall(body[2048:])
        assert conn.recv(64).split(b" ")[1] == b"400"


def raw_post(port: int, path: str, body: bytes, headers: dict) -> tuple[int, dict, bytes]:
    """`test_standalone.request` sends JSON it encodes itself; a hook body here is bytes as relayed."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("POST", path, body=body, headers=headers)
        response = conn.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        conn.close()
