"""The rule that says whether a turn's last message asks the operator something (`closing_ask.py`). Every text is invented."""

import time

import pytest

from tldrack.closing_ask import READ_CHARS, closing_asks

CHECKLIST = """I read the garden notes. Before I write the playbook I need these decided:

- ☐ Order — Fern first, or moss first?
- ☐ Water — One cup each time, or by the weather?
- ☐ Finish — Leave the can out, or put it away?

You can reply "All recommended" or specify exceptions."""

ASKS = {
    "a checklist of questions with a line on how to reply": CHECKLIST,
    "a checklist alone": CHECKLIST.rpartition("\n\n")[0],
    "a markdown checklist": "Two choices are yours:\n\n- [ ] **Order** — Fern first, or moss first?\n- [ ] **Water** — One cup, or two?",
    "numbered questions and a short remark": "1. Which bed comes first?\n2. How much water?\n\nI have not started.",
    "a single plain question": "The bed has room for one more plant. Which one do you want there?",
    "a question in bold": "Both beds are ready.\n\n**Should I plant the fern or the moss?**",
    "a question over its choices": "Which bed should I water first?\n\n- The fern bed\n- The moss bed",
    "a question and what the agent recommends": "Should the can stay outside? I recommend that it does.",
    "a wait for the choice": "I'll wait for your choice before planting. No work has started.",
    "a wait with a curly apostrophe": "I’m waiting for your go-ahead before I dig.",
    "an instruction to pick": "The fern costs less and the moss lasts longer. Tell me which you prefer.",
    "leave to go on": "The plan is written. Would you like me to proceed?",
    "an offer that is a choice": "Both work here. Do you want me to use the can or the hose?",
    "another language": "Beide Beete sind fertig. Welches soll ich zuerst gießen?",
}

DOES_NOT = {
    "nothing": "",
    "a finished report": "Watered both beds and put the can away. All 12 plants are upright.",
    "a report that ends in a list": "Done:\n\n- Watered the fern\n- Watered the moss",
    "want me to also": "Both beds are watered. Want me to also trim the fern?",
    "want me to": "The bed is fixed. Want me to water the others?",
    "would you like me to": "Watered. Would you like me to write that down?",
    "let me know if": "Both beds are watered. Let me know if you want the moss moved.",
    "let me know if, as a question": "Watered. Should I trim it, if you want a lower hedge?",
    "anything else": "All done. Anything else?",
    "if you like, reply": "Watered. If you want the moss moved too, reply with where to put it.",
    "a question in a block quote": "The label says:\n\n> Which bed do you water first?",
    "a question in a code block": "The form now shows this:\n\n```\nWhich bed should I water first?\n```",
    "a code block nobody closed": "The form now shows this:\n\n```\nWhich bed should I water first?",
    "a question in inline code": "The button now says `Which bed should I water?`",
    "a quoted question": 'I changed the heading to "Which bed do you want?"',
    "a question in a link": "Written up in [the notes](https://garden.example/?which=fern?)",
    "a question the text answers": "Why did the fern wilt? The can was empty.",
    "a heading in question form": "## What changed?\n\n- The fern has a new pot\n- The moss moved",
    "a question long before the end": "Which bed first? I took the fern.\n\nWatered it.\n\nThen I watered the moss.\n\nBoth are upright.",
    "nothing waits": "Both beds are watered. Nothing is waiting on you.",
    "approved somewhere else": "# ✅ Change request filed · 1 change · waiting for your approval",
    "a reply and an answer as nouns": "The late reply no longer lands on the wrong bed, and my answer to its question is queued.",
}


@pytest.mark.parametrize("text", ASKS.values(), ids=ASKS)
def test_the_operator_is_asked(text):
    assert closing_asks(text) is True


@pytest.mark.parametrize("text", DOES_NOT.values(), ids=DOES_NOT)
def test_the_operator_is_not_asked(text):
    assert closing_asks(text) is False


def test_only_the_end_is_read_and_what_is_no_text_asks_nothing():
    assert closing_asks("Watered a bed.\n" * READ_CHARS + CHECKLIST) is True
    assert closing_asks(CHECKLIST + "\n\nWatered a bed." * READ_CHARS) is False
    assert [closing_asks(odd) for odd in (None, 3, [], {"text": "Which one?"})] == [False] * 4


@pytest.mark.parametrize(
    "text", ["`" * 20000, "- " * 20000, "> " * 20000, '"' * 20000, "?" * 20000, "[" * 20000, "* " * 20000 + "x"]
)
def test_an_odd_text_is_read_at_once(text):
    # Measure the matching work, excluding time descheduled on a busy runner.
    started = time.thread_time()
    closing_asks(text)
    assert time.thread_time() - started < 1


@pytest.mark.parametrize("again", ["if it ", "if you, ", "still now ", "and so then ", "- ", "want me to ", "`", "[", '"a '])
def test_a_text_that_repeats_itself_is_read_at_once(again):
    started = time.thread_time()
    closing_asks(again * 6000 + "?")
    closing_asks((again * 6000)[:5990] + " x")
    assert time.thread_time() - started < 1
