"""Codex reply boundaries and the hook-controlled path fence."""

import json

import pytest

from tldrack.codex_closing import NO_TURN, read_codex_turn
from tldrack.transcript import CLOSING_OPENING_MAX_CHARS, CLOSING_TEXT_MAX_CHARS

SESSION = "dddddddd-0000-4000-8000-000000000004"


def reply(text, phase="final_answer"):
    return {
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "assistant",
            "phase": phase,
            "content": [{"type": "output_text", "text": text}],
        },
    }


@pytest.fixture
def rollout(tmp_path):
    root = tmp_path / "codex"
    path = root / "sessions" / "2026" / "10" / "26" / f"rollout-date-{SESSION}.jsonl"
    path.parent.mkdir(parents=True)

    def read(*entries, suffix="", source=None, session_id=SESSION):
        path.write_text("".join(json.dumps(row) + "\n" for row in entries) + suffix)
        closing = read_codex_turn(str(source or path), str(root), session_id).closing
        return closing.whole() if closing else None

    return root, path, read


def test_research_reply_is_available_without_tool_use(rollout):
    _, _, read = rollout
    assert read(reply("Looking at the options", "commentary"), reply("Three options; pick one.")) == "Three options; pick one."
    assert read(reply("I will investigate", "analysis")) is None


@pytest.mark.parametrize(
    "new_turn",
    [
        {"type": "event_msg", "payload": {"type": "task_started"}},
        {"type": "event_msg", "payload": {"type": "user_message", "message": "Now implement A"}},
        {"type": "event_msg", "payload": {"type": "turn_aborted"}},
        {"type": "response_item", "payload": {"type": "message", "role": "user"}},
        {"type": "response_item", "payload": {"type": "function_call"}},
        reply("Working on your follow-up", "commentary"),
    ],
)
def test_never_reuses_an_earlier_turn_or_intermediate_answer(rollout, new_turn):
    _, _, read = rollout
    assert read(reply("Old answer"), new_turn) is None


def test_task_complete_supports_rollouts_without_message_phase(rollout):
    _, _, read = rollout
    assert (
        read(
            reply("old", None),
            {
                "type": "event_msg",
                "payload": {
                    "type": "task_complete",
                    "last_agent_message": "Current final reply",
                },
            },
        )
        == "Current final reply"
    )


def test_bounds_tail_and_reply_and_skips_partial_or_malformed_records(rollout):
    from tldrack.codex_closing import TAIL_BYTES

    _, _, read = rollout
    final = "THE START" + "x" * (CLOSING_TEXT_MAX_CHARS + CLOSING_OPENING_MAX_CHARS) + "THE END"
    assert read({"ignored": "x" * TAIL_BYTES}, reply(final), suffix='{broken}\n{"type":') is None  # its middle is gone
    closing = read_codex_turn(str(rollout[1]), str(rollout[0]), SESSION).closing
    assert closing.tail == final[-CLOSING_TEXT_MAX_CHARS:] and closing.opening == final[:CLOSING_OPENING_MAX_CHARS]
    assert closing.chars == len(final)
    assert read(reply("valid"), None, [], {"payload": []}) == "valid"


def test_refuses_wrong_conversation_and_paths_outside_sessions(rollout, tmp_path):
    root, path, read = rollout
    assert read(reply("answer"), session_id="00000000-0000-0000-0000-000000000000") is None
    assert read(reply("answer"), session_id="../../secrets") is None
    for parent in (root, tmp_path / "codex-evil" / "sessions"):
        parent.mkdir(parents=True, exist_ok=True)
        outside = parent / path.name
        outside.write_text(json.dumps(reply("outside")) + "\n")
        assert read_codex_turn(str(outside), str(root), SESSION) == NO_TURN
    path.unlink()
    path.symlink_to(outside)
    assert read_codex_turn(str(path), str(root), SESSION) == NO_TURN


def test_missing_or_invalid_paths_are_no_verdict(rollout):
    root, path, _ = rollout
    assert read_codex_turn(str(path), str(root), SESSION) == NO_TURN
    assert read_codex_turn(None, str(root), SESSION) == NO_TURN


def test_sessions_directory_symlink_cannot_widen_the_profile_root(tmp_path):
    root, outside = tmp_path / "codex", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "sessions").symlink_to(outside, target_is_directory=True)
    name = f"rollout-date-{SESSION}.jsonl"
    (outside / name).write_text(json.dumps(reply("outside")) + "\n")
    assert read_codex_turn(str(root / "sessions" / name), str(root), SESSION) == NO_TURN


# ── the request that opened the turn ──────────────────────────────────────────

STARTED = {"type": "event_msg", "payload": {"type": "task_started"}}


def user_item(text):
    return {
        "type": "event_msg",
        "payload": {"type": "item_completed", "item": {"type": "UserMessage", "content": [{"type": "text", "text": text}]}},
    }


def user_event(text):
    return {"type": "event_msg", "payload": {"type": "user_message", "message": text}}


def user_response(text):
    return {
        "type": "response_item",
        "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]},
    }


@pytest.fixture
def turn(rollout):
    root, path, _ = rollout

    def read(*entries):
        path.write_text("".join(json.dumps(row) + "\n" for row in entries))
        return read_codex_turn(str(path), str(root), SESSION)

    return read


@pytest.mark.parametrize("prompt", [user_item, user_event, user_response])
def test_every_rollout_generation_gives_the_turn_its_request(turn, prompt):
    read = turn(STARTED, prompt("  Which of the three is cheapest?\n"), reply("thinking", "commentary"), reply("The second."))
    assert (read.request, read.closing.whole()) == ("Which of the three is cheapest?", "The second.")


def test_a_rollout_holding_two_generations_reads_one_request(turn):
    read = turn(STARTED, user_response("Explain the fold."), user_item("Explain the fold."), reply("It is pure."))
    assert read.request == "Explain the fold."


@pytest.mark.parametrize("injected", ["# AGENTS.md\nrules", "<environment_context>cwd</environment_context>", "<turn_aborted>"])
def test_what_codex_injects_is_never_the_request(turn, injected):
    assert turn(STARTED, user_response(injected), reply("Done.")).request is None
    assert turn(STARTED, user_event("Ship it?"), user_response(injected), reply("Shipped.")).request == "Ship it?"


def test_an_echo_after_stop_keeps_the_decision_but_a_new_turn_does_not(turn):
    start = {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "a"}}
    complete = {"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "Done."}}
    final = reply("Done.")
    marker = turn(start, final).turn_sha
    assert marker and turn(start, final, complete).turn_sha == marker
    assert turn(start, final, complete, start, final).turn_sha != marker
    assert turn({**start, "payload": {**start["payload"], "turn_id": "b"}}, final).turn_sha != marker
    assert turn(start, final, complete, start).turn_sha is None


def test_a_new_turn_forgets_the_last_turns_request(turn):
    read = turn(STARTED, user_event("Why did it fail?"), reply("A race."), STARTED, reply("Woken: the task finished."))
    assert (read.request, read.closing.whole()) == (None, "Woken: the task finished.")


def test_an_aborted_turn_keeps_its_request_and_has_no_closing(turn):
    read = turn(
        STARTED, user_event("Refactor it"), reply("Refactored."), {"type": "event_msg", "payload": {"type": "turn_aborted"}}
    )
    assert (read.request, read.closing) == ("Refactor it", None)
