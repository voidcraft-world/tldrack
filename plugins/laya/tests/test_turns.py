"""The turn identity: which stored texts are one finished turn. The states here are cut by hand, as open_work.py cuts
them; lab/tests/test_turns.py asks the same of the builder itself. Every text is invented."""

from __future__ import annotations

import json
from dataclasses import replace
from itertools import combinations

import pytest

from laya_bridge import rows, turns

from test_review_data import SURFACE, record

TALK, OTHER = "0f9d1c1e-0000-4000-8000-000000000001", "0f9d1c1e-0000-4000-8000-000000000002"
PROSE = " ".join(f"Table {i} moved and its rows were counted twice." for i in range(90))
CODE = "```py\nmove(table)\n```"


def cut(opening, end, budget):
    """A reply past its budget: its opening and its end, joined where the middle was."""
    head = turns.HEAD_CHARS * budget // turns.HEAD_OF
    return opening[:head].rstrip() + turns.ELISION + end[-(budget - head - len(turns.ELISION)) :].lstrip()


def said(state, version=2, message=None, talk=TALK, **row):
    """The ledger's row of `state`; `message` is the closing it was cut from, whose length newer rows record."""
    row = {"decision_id": "d", "at": "2026-12-01T12:00:00Z", "state": state, "question_version": version, **row}
    row |= {"conversation": talk} if talk else {}
    row |= {"closing_chars": len(message)} if message is not None else {}
    found = turns.said_decision(rows.state_key(state), row)
    assert found is not None
    return found


def one_turn(*texts):
    return all(turns.same(a, b) and turns.same(b, a) for a, b in combinations(texts, 2))


def test_a_reply_kept_whole_is_compared_letter_for_letter():
    reply = said("Done, and the checks pass.")
    asked = said("Request: move it\n\nFacts: tests ran\n\nReply: Done, and the checks pass.", 4)
    assert one_turn(reply, asked, turns.said_text("e" * 16, "Done, and the checks pass."))
    for other in ("The tables moved. Done, and the checks pass.", "the checks pass.", "Done, and the checks pass"):
        assert not turns.same(reply, said(other)) and not turns.same(asked, turns.said_text("e" * 16, other))


def test_a_state_that_holds_no_request_is_its_reply_alone():
    assert turns.split("Request: move it\n\nReply: Moved.", 5) == ("move it", "Moved.")
    whole = "Request: move it\n\nReply: Moved."
    assert turns.split(whole, 2) == turns.split(whole, None) == (None, whole), "a version that reads no request"
    for odd in ("A heading\n\nReply: Moved.", "Request: a\n\nRequest: b\n\nReply: Moved.", "Reply: Moved."):
        assert turns.split(odd, 5) == (None, odd)


@pytest.mark.parametrize("size", [1_600, 3_900])
def test_a_cut_reply_is_compared_by_all_that_was_kept_of_it(size):
    message = PROSE[:size]
    tail = message[-turns.TAIL_CHARS :]
    short, long = said(cut(tail, tail, 1_300), 2, message), said(cut(message, message, 2_600), 6, message)
    small = said(cut(message, message, 1_300), 5, message)
    texts = [short, small, turns.said_text("e" * 16, tail)]
    texts += [long] if size > 2_600 else [said(message, 6, message)]
    assert one_turn(*texts)
    old = said(cut(tail, tail, 1_300))  # from before a row recorded its message's length
    assert one_turn(old, *texts)
    ending = message[-900:]
    assert not turns.same(small, said(cut("Another report. " + PROSE, ending, 1_300), 5, message)), "one page, two openings"
    assert not turns.same(old, said(cut("Another report. " + PROSE, ending, 1_300))), "and so for two older rows"
    assert not turns.same(small, said(cut(message, message, 1_300), 5, message + "!")), "two lengths"
    assert not turns.same(small, turns.said_text("e" * 16, message[-300:])), "the end of a message is not the message"


def test_code_collapsed_to_fit_is_still_the_same_reply():
    message = f"Moved.\n{CODE * 70}\nThe counts match."
    state = turns.CODE_FENCE.sub(turns.CODE_PLACEHOLDER, message)
    assert len(state) <= 1_300 < len(message) <= turns.TAIL_CHARS
    export = turns.said_text("e" * 16, message)
    assert one_turn(said(state, 5, message), said(state), export)
    assert not turns.same(said(state), turns.said_text("e" * 16, message + " Not all.")) and not turns.same(
        said(state), said("The counts match.")
    )


def test_a_tail_that_opens_inside_a_code_block_is_still_the_same_reply():
    """Every fence after its start pairs the other way round, so the two states kept different words of one message."""
    block = "```py\n" + "move(table)\n" * 60 + "```\n"
    message = f"{PROSE[:900]}\n{block}{PROSE[:300]}\n{block}{PROSE[:500]}\n```\nshow()\n```\nThe last table waits."
    tail = message[-turns.TAIL_CHARS :]
    assert tail.count("```") % 2, "it opens inside the first block"
    mine, theirs = (turns.CODE_FENCE.sub(turns.CODE_PLACEHOLDER, text) for text in (tail, message))
    first = said(mine if len(mine) <= 1_300 else cut(mine, mine, 1_300), 2, message)
    second = said(cut(theirs, theirs, 1_300), 5, message)
    assert one_turn(first, second, turns.said_text("e" * 16, tail))
    assert turns.Index([first]).matches(second) == [first], "found by where it was said and how long it is"
    assert not turns.same(first, said(second.key + theirs[:1_200] + "\nAnother end.", 5, message))


def test_an_exported_tail_is_the_end_of_a_message_kept_whole():
    """The widest version keeps a message whole past the length of an export."""
    message = PROSE[: turns.TAIL_CHARS + 300]
    export = turns.said_text("e" * 16, message[-turns.TAIL_CHARS :])
    assert export.raw_tail and one_turn(said(message, 6, message), export)
    assert not turns.same(said(message + "!", 6, message + "!"), export)


def test_who_was_asked_and_where_tell_two_turns_apart():
    here, there = said("Done."), said("Done.", talk=OTHER)
    nowhere = said("Done.", talk="not a conversation")
    assert not turns.same(here, there) and one_turn(here, nowhere) and one_turn(there, nowhere)
    asked = said(f"Request: {'Move the tables. ' * 17}…\n\nReply: Done.", 5)
    assert one_turn(asked, turns.said_text("e" * 16, "Done.", request="Move the  tables. " * 40))
    assert not turns.same(asked, turns.said_text("e" * 16, "Done.", request="Now the indexes"))


def test_two_requests_in_one_conversation_are_two_turns():
    first, second = (said(f"Request: {ask}\n\nReply: Done.", 5) for ask in ("Move the tables", "Now the indexes"))
    assert not turns.same(first, second) and one_turn(first, said("Done.")) and one_turn(second, said("Done."))
    longer = said("Request: Move the tables\n\nFacts: tests ran\n\nReply: Done.", 4)
    assert one_turn(first, longer)


def test_a_hold_does_not_ask_which_prompt_the_verdict_was_paired_with():
    """A turn judged again after another prompt was typed carries that prompt beside the old reply."""
    first, again = (said(f"Request: {ask}\n\nReply: Done.", 5) for ask in ("Move the tables", "/model"))
    assert not turns.same(first, again) and turns.same(first, again, hold=True)
    assert turns.Index([first]).matches(again) == [] and turns.Index([first]).matches(again, hold=True) == [first]
    other = replace(again, conversation="0f9d1c1e-0000-4000-8000-000000000002")
    assert not turns.same(first, other, hold=True) and not turns.same(first, replace(again, conversation=None), hold=True)
    assert not turns.same(first, said("Request: /model\n\nReply: Not done.", 5), hold=True)


def test_a_row_is_read_again_field_by_field():
    state = "Request: move it\n\nReply: Moved."
    told = said(state, 5, parts={"request": [9, 16], "reply": [25, 31]}, subject="vc-7")
    assert (told.request, told.raw, told.subject) == ("move it", "Moved.", "vc-7")
    odd = said(state, 5, parts={"reply": [0, 999]}, subject="no such name!", closing_chars=-1)
    assert (odd.request, odd.raw, odd.subject, odd.chars) == ("move it", "Moved.", None, None)
    row = {"decision_id": "d", "at": "2026-12-01T12:00:00Z"}
    assert turns.said_decision("a" * 16, {**row, "state": None}) is None
    cut_by_the_ledger = turns.said_decision("a" * 16, {**row, "state": PROSE[-900:], "state_truncated": True})
    assert cut_by_the_ledger is not None and turns.same(cut_by_the_ledger, turns.said_text("e" * 16, PROSE))


def test_a_row_of_another_surface_or_without_its_whole_hash_is_no_text(tree):
    record(tree, "Done.", 0.9)
    path = tree.path(f"ledger/{SURFACE}.jsonl")
    [row] = path.read_text().splitlines()
    kept = json.loads(row)
    path.write_text("".join(json.dumps(each) + "\n" for each in ({**kept, "state_hash": "ab"}, {**kept, "state_hash": None})))
    assert list(turns.Store(tree.base, SURFACE).fresh()) == []
    assert turns.decision_key({**kept, "surface": "another"}, SURFACE) is None and turns.decision_key(None, SURFACE) is None


def test_the_store_gives_each_text_once_and_an_export_of_a_known_turn_adds_nothing(tree):
    record(tree, "Done.", 0.9, conversation=TALK)
    record(tree, "Moved.", 0.9)
    tree.unlabelled(["Done.", "Moved.", "Waiting for an answer."])
    store = turns.Store(tree.base, SURFACE)
    first = list(store.fresh())
    assert [(each.raw, each.decision_id is None) for each in first] == [
        ("Done.", False),
        ("Moved.", False),
        ("Moved.", True),
        ("Waiting for an answer.", True),
    ]
    assert list(store.fresh()) == []
    record(tree, "Done.", 0.9, conversation=OTHER)
    [again] = store.fresh()
    assert again.conversation == OTHER
    filed = turns.Index([*first, again])
    assert [each.conversation for each in filed.of[rows.state_key("Done.")]] == [TALK, OTHER]
    assert filed.matches(again) == [again]
