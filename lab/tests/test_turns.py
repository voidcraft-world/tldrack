"""The turn identity (`laya_bridge/turns.py`) against the builder it mirrors: the plugin cannot import tldrack, so the
states here come from `open_work.decide_state` itself. Every text is invented."""

from __future__ import annotations

from itertools import combinations, product

import pytest

from laya_bridge import rows, turns
from tldrack import open_work, transcript

TALK, OTHER = "0f9d1c1e-0000-4000-8000-000000000001", "0f9d1c1e-0000-4000-8000-000000000002"
REQUEST = "Move the tables to the new schema and say what is left. " * 12
CODE = "```py\nfor each in tables:\n    move(each)\n```"
LINES = "".join(f"Step {i}: checked the schema, the indexes and the rows of table {i}.\n" for i in range(90))
PROSE = " ".join(f"Table {i} moved and its rows were counted twice." for i in range(90))

#: One message per way a reply is kept, cut or collapsed.
MESSAGES = {
    "short": "Done, and the checks pass.",
    "an ellipsis of its own": "The first half … is done. " + PROSE[:900],
    "short with code": f"Moved.\n\n{CODE}\n\nNothing is left.",
    "over the small budget": PROSE[:1_500],
    "code that brings it under": f"Moved {CODE * 30}\n\nNothing is left, and the counts match.",
    "over the tail": PROSE[:2_400],
    "long": PROSE[:3_900],
    "long with code at both ends": f"{CODE}\n{LINES[:3_600]}\n{CODE}\nThe last table waits for an answer.",
    "ending in code": f"{LINES[:2_600]}\n{CODE}",
    "opening with an ellipsis, then cut": "So … that took a while. " + PROSE[:2_900],
    "with white space at its end": PROSE[:1_800] + "\n\n",
}


def states(message, *, request=REQUEST, talk=TALK, chars=True):
    """The message as the ledger holds it at every version. Without `chars`, the rows of versions 2 to 4 are from before
    2026-12-06, when a row began to say how long its message was and where its parts are; 5 and 6 are newer than that."""
    found = []
    for version, asked in product(open_work.STATE_VERSIONS, (request, None)):
        state = open_work.decide_state(message, asked, version=version).strip()
        row = {
            "decision_id": f"20261201T120000-{len(found):012x}",
            "at": "2026-12-01T12:00:00Z",
            "state": state,
            "question_version": version,
            "conversation": talk,
        }
        if chars or version > 4:
            row |= {"closing_chars": len(message), "parts": open_work.state_spans(state, version)}
        found.append(turns.said_decision(rows.state_key(state), row))
    return found


def exported(message):
    tail = message[-transcript.CLOSING_TEXT_MAX_CHARS :]
    return turns.said_text(rows.state_key(tail), tail)


def test_the_twin_is_the_builders():
    assert {
        version: turns.Fit(spec.state_chars, bool(spec.request_chars or spec.facts), spec.opening)
        for version, spec in open_work.STATE_SPECS.items()
    } == turns.VERSIONS
    assert (turns.HEAD_CHARS, turns.HEAD_OF) == (open_work.STATE_HEAD_CHARS, open_work.STATE_MAX_CHARS)
    assert (turns.ELISION, turns.CODE_PLACEHOLDER) == (open_work.ELISION, open_work.CODE_PLACEHOLDER)
    assert turns.CODE_FENCE.pattern == open_work.CODE_FENCE.pattern and turns.CODE_FENCE.flags == open_work.CODE_FENCE.flags
    assert (turns.REQUEST_LABEL, turns.FACTS_LABEL) == (open_work.REQUEST_LABEL, open_work.FACTS_LABEL)
    assert (turns.REPLY_LABEL, turns.PART_BREAK) == (open_work.REPLY_LABEL, open_work.PART_BREAK)
    assert turns.TAIL_CHARS == transcript.CLOSING_TEXT_MAX_CHARS


def test_a_state_splits_as_the_builder_splits_it():
    facts = {"ran_tests": True, "tests_passed": True, "edited_files": 2, "made_commit": True, "opened_pr": False}
    prefixes = [None, REQUEST, "short ask"]
    for version, asked, known in product((*open_work.STATE_VERSIONS, 1, 9, None, "5"), prefixes, (None, facts)):
        built = version if version in open_work.STATE_VERSIONS else 5
        state = open_work.decide_state("Moved.\n\nReply: to nobody", asked, facts=known, version=built)
        parts = open_work.split_state(state, version)
        assert turns.split(state, version) == (parts.request, parts.reply), (version, asked, known)
    odd = "Something else\n\nReply: here"
    assert turns.split(odd, 5) == (None, odd)


@pytest.mark.parametrize("name", MESSAGES)
@pytest.mark.parametrize("chars", [True, False], ids=["its length recorded", "a row from before"])
def test_every_text_of_one_turn_is_one_turn(name, chars):
    found = [*states(MESSAGES[name], chars=chars), exported(MESSAGES[name])]
    assert not [(a, b) for a, b in combinations(found, 2) if not (turns.same(a, b) and turns.same(b, a))]
    filed = turns.Index(found)
    assert all(len(filed.matches(each)) == len(found) for each in found), "and the index finds each from any other"


@pytest.mark.parametrize("chars", [True, False], ids=["its length recorded", "a row from before"])
def test_no_two_messages_are_one_turn(chars):
    """Not in one conversation, not when one is the end of the other, and not when both end on the same page."""
    ending = "Everything else is unchanged, and the usual checks ran. " * 12
    messages = [
        *MESSAGES.values(),
        *(f"Part {i} is finished. {ending}" for i in range(6)),
        *(f"Part {i} is finished. {PROSE[i * 48 : 1_100 + i * 48]}{ending}" for i in range(6)),
        ending,
        ending[-300:],
        "the checks pass.",
    ]
    found = [[*states(message, chars=chars), exported(message)] for message in messages]
    wrong = [
        (messages[i][:40], messages[j][:40])
        for i, j in combinations(range(len(messages)), 2)
        if any(turns.same(a, b) for a in found[i] for b in found[j])
    ]
    assert wrong == []


def test_the_same_words_in_another_conversation_are_another_turn():
    here, there = states("Done."), states("Done.", talk=OTHER)
    assert not any(turns.same(a, b) for a in here for b in there)
    unknown = states("Done.", talk=None)
    assert all(turns.same(a, b) for a in here for b in unknown), "a side that does not know has no say"


def test_where_a_side_knows_no_conversation_the_request_tells_two_turns_apart():
    here = turns.said_state("a" * 16, open_work.decide_state("Done.", REQUEST, version=5), 5, conversation=TALK)
    same = turns.said_text("b" * 16, "Done.", request=REQUEST)
    other = turns.said_text("b" * 16, "Done.", request="Now the indexes")
    assert turns.same(here, same) and not turns.same(here, other)
    assert turns.same(here, turns.said_text("b" * 16, "Done."))


def test_a_state_the_ledger_cut_is_matched_by_the_end_it_kept():
    row = {"decision_id": "d", "at": "2026-12-01T12:00:00Z", "state": PROSE[-900:], "state_truncated": True}
    assert turns.same(turns.said_decision("a" * 16, row), turns.said_text("b" * 16, PROSE))
    assert turns.said_decision("a" * 16, {**row, "state": None}) is None
    assert turns.said_decision("a" * 16, {**row, "state": " "}) is None


def test_parts_a_row_cannot_vouch_for_are_read_from_the_state_instead():
    state = open_work.decide_state("Moved.", "move it", version=3)
    row = {"decision_id": "d", "at": "2026-12-01T12:00:00Z", "state": state, "question_version": 3}
    told = turns.said_decision("a" * 16, {**row, "parts": {"reply": [0, 999]}, "conversation": "not one", "closing_chars": -1})
    assert (told.raw, told.request, told.conversation, told.chars) == ("Moved.", "move it", None, None)
