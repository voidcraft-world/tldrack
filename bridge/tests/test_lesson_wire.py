"""The packet, the answer, the lesson and the requests (`tldrack/lessons/wire.py`): replays
`schemas/tests/fixtures/lesson-drafts.json`, whose `note` says how a case is read, and the requests of
`lessons-exchange.json` beside it. `schemas/tests/lessons.test.ts` replays both too, and of a draft both name the same
place. The replies of the exchange are a store's to give: here only what `match.py` and the rules without a store say."""

import copy
import json
from pathlib import Path
from urllib.parse import urlencode

import pytest

from tldrack.findings import compact_json, utf8_bytes
from tldrack.lessons import match, wire
from tldrack.review_wire import digest_of

FIXTURES = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures"
FIXTURE = json.loads((FIXTURES / "lesson-drafts.json").read_text(encoding="utf-8"))
EXCHANGE = json.loads((FIXTURES / "lessons-exchange.json").read_text(encoding="utf-8"))
PACKET, PROBLEM, ANSWERS = FIXTURE["packet"], FIXTURE["problem"], FIXTURE["answers"]
PACKETS = {"packet": (PACKET, wire.check_packet), "problem": (PROBLEM, wire.check_problem_packet)}


def changed(case):
    root = {"it": copy.deepcopy(PACKETS[case["of"]][0] if case["of"] in PACKETS else ANSWERS[case["of"]])}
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
    return PACKETS[of][1](value) if of in PACKETS else wire.check_answer(value, PACKET)


def test_the_run_and_one_answer_of_each_outcome_come_back_unchanged():
    for packet, check in PACKETS.values():
        assert check(copy.deepcopy(packet)) == packet == wire.check_any_packet(copy.deepcopy(packet))
    assert (wire.subject_of(PACKET), wire.subject_of(PROBLEM)) == (PACKET["run"], PROBLEM["problem"]["id"])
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


# ── What is stored and asked ──────────────────────────────────────────────────────────────────────────────────────

WORDS = {"cue": "a step shows a time", "lesson": "Name its zone.", "scope": {"paths": [], "terms": ["time"]}}


def asked(step):
    """A step's request, checked; None for what the bridge does itself."""
    for name, check in (("act", wire.check_action), ("wrong", wire.check_wrong), ("read", wire.read_request)):
        if name in step:
            return check(copy.deepcopy(step[name]))
    return None


def test_takes_every_request_the_exchange_sends():
    for step in EXCHANGE["steps"]:
        said = asked(step)
        if "read" not in step:
            assert said is None or said == step.get("act", step.get("wrong")), step["note"]


@pytest.mark.parametrize("case", EXCHANGE["invalid"], ids=lambda case: case["why"])
def test_refuses_an_invalid_request(case):
    with pytest.raises(wire.LessonInvalid):
        asked(case)


@pytest.mark.parametrize("value", [None, [], "keep", {"action": ["keep"]}, {"action": None}])
def test_refuses_what_is_no_action_at_all(value):
    with pytest.raises(wire.LessonInvalid):
        wire.check_action(value)


def test_a_read_has_its_default_limit_and_its_scope_as_an_object():
    assert wire.read_request("") == {"limit": wire.LESSONS_PAGE_DEFAULT}
    assert wire.read_request("runs=all") == {"runs": "all", "limit": wire.LESSONS_PAGE_DEFAULT}
    scope = {"paths": ["store/**/*.{sql,py}"], "terms": ["a & b", "größe=1"]}
    query = urlencode({"preview": "L-00000001", "scope": json.dumps(scope)})
    assert wire.read_request(query) == {"preview": "L-00000001", "scope": scope}


def test_an_edit_is_held_to_the_words_it_leaves():
    keep = {"action": "keep", "id": "L-00000001", "if_rev": 1}
    most = "l" * (wire.LESSON_DRAFT_MAX - len(WORDS["cue"]))
    assert wire.edited(WORDS, keep) == WORDS
    assert wire.edited(WORDS, {**keep, "lesson": most}) == {**WORDS, "lesson": most}
    with pytest.raises(wire.LessonInvalid):
        wire.edited(WORDS, wire.check_action({**keep, "lesson": most + "l"}))


def test_each_decision_and_report_of_the_exchange_is_in_the_table_with_its_date():
    seen = set()
    for step in EXCHANGE["steps"]:
        date = None
        # A page of a history that starts later than the draft would not say the date it starts from.
        for entry in reversed(step.get("reply", {}).get("history", [])):
            if entry["kind"] == "drafted":
                continue
            event = entry.get("decision", "wrong")
            seen.add(event)
            assert wire.next_state(entry["from"], event) == entry["to"]
            if event != "wrong":
                date = wire.date_after(entry["from"], date, event, entry["at"])
                assert date == entry["expires_at"]
    assert seen == {"keep", "renew", "retire", "wrong"}
    assert wire.next_state("dropped", "keep") is None


def test_a_kept_lesson_expires_at_its_date_and_no_other_does():
    assert [wire.standing("kept", 100, now) for now in (99, 100)] == ["kept", "expired"]
    assert wire.standing("paused", 100, 101) == "paused"
    assert wire.standing("draft", None, 101) == "draft"


def test_a_run_waits_until_it_was_read_unless_it_has_no_packet():
    assert wire.run_waits(None)
    ended = [step["reply"] for step in EXCHANGE["steps"] if "settle" in step]
    waits = {(end["state"], end["reason"]) for end in ended if wire.run_waits(end)}
    assert waits == {("failed", "no_login"), ("failed", "limit_reached"), ("failed", "interrupted")}
    assert {end["reason"] for end in ended if wire.run_stopped(end)} == {"limit_reached"} and not wire.run_stopped(None)
    again = {(end["state"], end["reason"]) for end in ended if wire.can_reflect(end)}
    assert again == waits | {("failed", "no_steps")}


@pytest.mark.parametrize("case", EXCHANGE["excerpts"], ids=lambda case: f"{case['times']} of {case['unit']}")
def test_a_citation_keeps_the_start_of_its_text(case):
    item = {**PACKET["evidence"][0], "text": "\n " + case["unit"] * case["times"]}
    kept = wire.cited(item)
    assert kept["text"] == case["unit"] * case["keeps"]
    assert kept["cut"] is (case["keeps"] < case["times"])


def test_the_previews_of_the_exchange_are_what_the_matcher_finds():
    drafted = next(step["reply"]["lesson"] for step in EXCHANGE["steps"] if step.get("read") == "id=L-00000001")
    previews = [step for step in EXCHANGE["steps"] if step.get("read", "").startswith("preview=") and step["status"] == 200]
    assert previews
    for step in previews:
        lesson = {**drafted, "scope": wire.read_request(step["read"]).get("scope", drafted["scope"])}
        past = [one for one in EXCHANGE["past"] if one["repository"] == lesson["repository"]]
        found = []
        for one in past:
            facts = match.StepFacts(one["repository"], tuple(one["paths"]), one["words"].casefold())
            if fits := match.matches(lesson, facts):
                why = {"paths": [path._asdict() for path in fits.paths], "terms": list(fits.terms)}
                found.append({"run": one["run"], "step": one["step"], "title": one["title"], "match": why})
        assert step["reply"] == {"steps": len(past), "matched": len(found), "shown": found}, step["note"]
