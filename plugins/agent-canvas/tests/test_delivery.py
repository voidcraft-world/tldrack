"""The typing gate: every way an answer could land somewhere it must not."""

from __future__ import annotations

import pytest

from agent_canvas.delivery import (
    QUESTION_MESSAGE_PREFIX,
    decide_delivery,
    format_reply,
    input_box_draft,
    pending_question,
)
from agent_canvas.host import turn_row

RULE = "─" * 40
IDLE = f"some output\n{RULE}\n❯ \n{RULE}\n  92% left · 5h 53%\n"
DRAFT = f"some output\n{RULE}\n❯ half a thought\n{RULE}\n  92% left\n"
MULTILINE_DRAFT = f"{RULE}\n❯ line one\n  line two\n{RULE}\n"
SHELL = "someone@mac ~ % \n"


def test_empty_box_reads_empty_including_nbsp():
    assert input_box_draft(IDLE) == ""


def test_draft_is_seen_on_the_caret_line_and_below_it():
    assert input_box_draft(DRAFT) == "half a thought"
    assert input_box_draft(MULTILINE_DRAFT) == "line one line two"


def test_the_last_box_wins_over_earlier_scrollback():
    pane = f"{RULE}\n❯ an old echoed prompt\n{RULE}\nwork…\n{IDLE}"
    assert input_box_draft(pane) == ""


def test_idle_free_pane_sends():
    assert decide_delivery("free", None, IDLE) == ("send", None)
    assert decide_delivery("background", None, IDLE) == ("send", None)


def test_a_working_agent_queues():
    assert decide_delivery("busy", None, IDLE)[0] == "queue"


def test_foreign_attention_queues_because_enter_would_confirm_a_dialog():
    action, why = decide_delivery("attention", "Claude needs your permission to use Bash", IDLE)
    assert action == "queue" and "terminal" in why


def test_our_own_attention_is_safe_to_answer():
    assert decide_delivery("attention", f"{QUESTION_MESSAGE_PREFIX}Ship it?", IDLE) == ("send", None)


def test_a_draft_queues_rather_than_appending_to_it():
    assert decide_delivery("free", None, DRAFT) == ("queue", "a draft is in the input box")


def test_a_shell_never_gets_typed_into():
    assert decide_delivery("unknown", None, SHELL) == ("queue", "no empty agent prompt in the pane")
    assert decide_delivery("free", None, None)[0] == "queue"


def test_reply_is_one_bounded_line_carrying_the_question():
    assert format_reply("Ship it?", "yes") == "canvas › Ship it? → yes"
    assert format_reply("", "  defer \n until monday ") == "canvas → defer until monday"
    assert format_reply("q", "   ") == ""
    assert "\n" not in format_reply("multi\nline", "a\nb")
    assert len(format_reply("q", "x" * 5000)) <= 2000
    # Typed with `send-keys -l`, so a control character would be a KEY: ESC [ Z is Shift+Tab.
    assert format_reply("Go?\x1b[Z\x1b[Z", "Yes\x03\x7f") == "canvas › Go?[Z[Z → Yes"


def test_pending_question_prefers_data_q():
    html = '<div class="choice" data-q="Merge now?"><p>long text</p><button data-reply="yes">Y</button></div>'
    assert pending_question(html) == "Merge now?"


def test_pending_question_falls_back_to_leading_text():
    html = '<h1>Plan</h1><div class="choice"><p>Which  path?</p><button data-reply="a">A</button></div>'
    assert pending_question(html) == "Which path?"


def test_no_choice_or_no_reply_button_asks_nothing():
    assert pending_question("<div class='card'><p>just a diagram</p></div>") is None
    assert pending_question('<div class="choice"><p>no buttons</p></div>') is None
    assert pending_question('<button data-reply="x">outside a choice</button>') is None
    assert pending_question(None) is None


def test_void_tags_inside_a_choice_do_not_unbalance_it():
    html = '<div class="choice"><p>Pick<br>one</p><input><button data-reply="a">A</button></div><p>after</p>'
    assert pending_question(html) == "Pick one"


# `tmux capture-pane -p -e` of Claude Code's input box, as tmux wrote it on 2026-11-28 (rules cut short).
RULE = "\x1b[38;5;244m────────────────"
SUGGESTED = "\n".join((RULE, "\x1b[39m❯\xa0\x1b[2mrun tldrack lead ready now\x1b[0m", RULE)) + "\n"
TYPED = "\n".join((RULE, "\x1b[39m❯\xa0refactor the registry", RULE)) + "\n"


def test_a_dim_suggestion_is_not_a_draft_and_typed_text_is():
    assert input_box_draft(SUGGESTED) == ""
    assert decide_delivery("free", None, SUGGESTED) == ("send", None)
    assert input_box_draft(TYPED) == "refactor the registry"
    assert decide_delivery("free", None, TYPED) == ("queue", "a draft is in the input box")


def test_a_named_sessions_box_is_a_box_and_its_draft_is_a_draft():
    named = f"{'─' * 20} my-task {'─' * 4}"
    assert decide_delivery("free", None, f"out\n{named}\n❯ \n{RULE}\n") == ("send", None)
    assert decide_delivery("free", None, f"out\n{named}\n❯ half\n{RULE}\n") == ("queue", "a draft is in the input box")


def test_codex_takes_a_line_only_while_its_composer_is_empty():
    footer = "  gpt-5.5 high · ~/x\n"
    empty = f"out\n› Ask Codex to do anything\n\n{footer}"
    assert decide_delivery("free", None, empty) == ("send", None)
    assert decide_delivery("free", None, f"out\n› half a thought\n{footer}")[0] == "queue"
    assert decide_delivery("free", None, f"› Ask Codex to do anything\n› half a thought\n{footer}")[0] == "queue"
    for state in (None, "unknown"):
        assert decide_delivery(state, None, empty)[0] == "queue"


@pytest.mark.parametrize(
    "pane",
    [
        "$ grep -r 'Ask Codex to do anything' .\nnotes.md: Ask Codex to do anything\n$ \n",
        "› Ask Codex to do anything\n\nsomeone@mac ~ % \n",
        "› Ask Codex to do anything\n  gpt-5.5 high · ~/x\nsomeone@mac ~ % \n",
        "someone@mac ~ % Ask Codex to do anything\n",
    ],
)
def test_codex_words_in_a_shell_are_not_a_composer(pane):
    assert decide_delivery("free", None, pane)[0] == "queue"


def test_a_vouched_line_needs_a_state_a_hook_reported():
    assert decide_delivery("unknown", None, IDLE) == ("send", None)
    for state in (None, "unknown"):
        assert decide_delivery(state, None, IDLE, vouched=True)[0] == "queue"
    assert decide_delivery("background", None, IDLE, vouched=True) == ("send", None)


def test_a_trust_prompt_and_an_unvouched_running_turn_hold():
    assert decide_delivery("free", None, f"Do you trust the files here?\n{IDLE}") == ("queue", "a trust prompt is on screen")
    assert decide_delivery(None, None, f"• Working (3s • esc to interrupt)\n{IDLE}") == ("queue", "agent is working")


def test_an_answer_reaches_a_session_whose_turn_ended_on_a_question_and_waits_for_one_that_runs():
    ended = turn_row({"state": "attention", "asking": {"by": "closing", "turn": "free"}})
    assert decide_delivery(ended["state"], ended.get("message"), IDLE)[0] == decide_delivery("free", None, IDLE)[0]
    for asking in ({"by": "tool", "turn": "busy"}, None, "odd"):
        assert turn_row({"state": "attention", "asking": asking})["state"] == "attention"
