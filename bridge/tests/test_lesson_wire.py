"""The packet, the answer and the lesson (`tldrack/lessons/wire.py`): replays `schemas/tests/fixtures/lesson-drafts.json`,
whose `note` says how a case is read. `schemas/tests/lessons.test.ts` replays it too, and both name the same place."""

import copy
import json
from pathlib import Path

import pytest

from tldrack.findings import compact_json, utf8_bytes
from tldrack.lessons import wire
from tldrack.review_wire import digest_of

FIXTURE = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/lesson-drafts.json").read_text(encoding="utf-8")
)
PACKET, ANSWERS = FIXTURE["packet"], FIXTURE["answers"]


def changed(case):
    root = {"it": copy.deepcopy(PACKET if case["of"] == "packet" else ANSWERS[case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    if case.get("absent"):
        del parent[last]
    elif "copies" in case:
        parent[last] = parent[last][:1] * case["copies"]
    elif "repeat" in case:
        text, times = case["repeat"]
        parent[last] = text * times
    else:
        parent[last] = case["value"]
    return root["it"]


def checked(of, value):
    return wire.check_packet(value) if of == "packet" else wire.check_answer(value, PACKET)


def test_the_run_and_one_answer_of_each_outcome_come_back_unchanged():
    assert wire.check_packet(copy.deepcopy(PACKET)) == PACKET
    assert tuple(ANSWERS) == wire.LESSON_OUTCOMES
    for answer in ANSWERS.values():
        assert wire.check_answer(copy.deepcopy(answer), PACKET) == answer
    draft = ANSWERS["lesson"]["lesson"]
    assert wire.check_lesson(copy.deepcopy(draft)) == draft


@pytest.mark.parametrize("case", FIXTURE["accepted"], ids=lambda case: case["why"])
def test_accepts(case):
    value = changed(case)
    assert checked(case["of"], value) is value


@pytest.mark.parametrize("case", FIXTURE["refused"], ids=lambda case: case["why"])
def test_refuses_at_the_same_place(case):
    with pytest.raises(wire.LessonInvalid) as refused:
        checked(case["of"], changed(case))
    assert refused.value.at == case["refused_at"]
    assert str(refused.value).startswith(case["refused_at"] + " ")


def test_a_packet_is_at_most_256_kib_of_compact_json():
    def sized(size):
        packet = copy.deepcopy(PACKET)
        item = packet["evidence"][0]
        item["text"] = "é"
        item["text"] += "x" * (size - utf8_bytes(compact_json(packet)))
        item["digest"] = digest_of(item["text"])
        assert utf8_bytes(compact_json(packet)) == size
        return packet

    wire.check_packet(sized(wire.LESSON_PACKET_MAX_BYTES))
    with pytest.raises(wire.LessonInvalid) as refused:
        wire.check_packet(sized(wire.LESSON_PACKET_MAX_BYTES + 1))
    assert refused.value.at == "packet"


@pytest.mark.parametrize(
    ("of", "at"), [("lesson", ["lesson", "cue"]), ("lesson", ["PLANTED"]), ("packet", ["evidence", 0, "kind"])]
)
def test_a_refusal_never_quotes_what_it_refused(of, at):
    with pytest.raises(wire.LessonInvalid) as refused:
        checked(of, changed({"of": of, "at": at, "value": "PLANTED\nPLANTED"}))
    assert "PLANTED" not in str(refused.value)
