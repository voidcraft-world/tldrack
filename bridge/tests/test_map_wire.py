"""The project map's wire (`tldrack/project_map/wire.py`): replays `schemas/tests/fixtures/project-map.json`, whose `about` says
how it is read. `schemas/tests/project-map.test.ts` replays it too, and both name the same place of whatever is refused."""

import copy
import json
from pathlib import Path

import pytest

from tldrack.project_map import wire

FIXTURE = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/project-map.json").read_text(encoding="utf-8")
)
EXCHANGE = {step["note"]: step for step in FIXTURE["exchange"]}
BODIES = FIXTURE["bodies"]
PIN = EXCHANGE["The operator pins an idea"]["request"]


def why(case):
    return case["why"]


def check_reply(step, reply):
    return wire.check_reply(step["request"]["op"], reply) if step["status"] == 200 else wire.check_error_reply(reply)


def checked(case):
    """What a case is taken as. A request goes through its body, as a route has it."""
    step = EXCHANGE[case["step"]]
    root = {"it": copy.deepcopy(step[case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    if case.get("absent"):
        del parent[last]
    else:
        parent[last] = case["repeat"][0] * case["repeat"][1] if "repeat" in case else case["value"]
    value = root["it"]
    return wire.parse_request(json.dumps(value)) if case["of"] == "request" else check_reply(step, value)


def body_of(case):
    body = case["body"]
    text = body if isinstance(body, str) else body[0] + body[1] * body[2] + body[3]
    return text.ljust(case.get("pad", 0))


@pytest.mark.parametrize("step", FIXTURE["exchange"], ids=lambda step: step["note"])
def test_reads_the_exchange(step):
    asked = wire.parse_request(json.dumps(step["request"]).encode())
    paged = step["request"]["op"] in ("runs", "select", "history", "search")
    assert asked == ({"limit": wire.MAP_PAGE_DEFAULT} if paged else {}) | step["request"]
    reply = copy.deepcopy(step["reply"])
    assert check_reply(step, reply) is reply
    assert reply == step["reply"]
    assert step["status"] == (200 if "code" not in reply else wire.MAP_REFUSALS[reply["code"]])


@pytest.mark.parametrize("case", FIXTURE["accepted"], ids=why)
def test_accepts(case):
    assert checked(case)


@pytest.mark.parametrize("case", FIXTURE["refused"], ids=why)
def test_refuses_at_the_same_place(case):
    with pytest.raises(wire.MapInvalid) as refused:
        checked(case)
    assert refused.value.at == case["refused_at"]
    assert str(refused.value).startswith(case["refused_at"] + " ")


@pytest.mark.parametrize("case", BODIES["accepted"], ids=why)
def test_takes_a_body(case):
    asked = wire.parse_request(body_of(case))
    assert asked == wire.parse_request(body_of(case).encode()) == case["request"]
    # A whole number is one, also when it was written with a point: a store that is given 5.0 would keep it.
    assert not any(isinstance(value, float) for value in asked.values())


@pytest.mark.parametrize("case", BODIES["refused"], ids=why)
def test_refuses_a_body(case):
    for body in (body_of(case), body_of(case).encode()):
        with pytest.raises(wire.MapInvalid) as refused:
            wire.parse_request(body)
        assert refused.value.at == case["refused_at"]


@pytest.mark.parametrize("body", [b'{"op":"\xff"}', '{"op":"projects"}'.encode("utf-16")], ids=["broken", "utf-16"])
def test_a_body_is_utf_8(body):
    with pytest.raises(wire.MapInvalid):
        wire.parse_request(body)


@pytest.mark.parametrize("title", ["PLANTED\nPLANTED", " PLANTED", "PLANTED\x1b[2J"])
def test_a_refusal_never_quotes_what_it_refused(title):
    with pytest.raises(wire.MapInvalid) as refused:
        wire.parse_request(json.dumps(PIN | {"title": title}))
    assert "PLANTED" not in str(refused.value)


@pytest.mark.parametrize("case", FIXTURE["standings"], ids=why)
def test_what_a_reply_lets_a_reader_say(case):
    reply = wire.check_select_reply(EXCHANGE[case["reply"]]["reply"])
    record = next(record for record in reply["records"] if record["id"] == case["record"])
    assert (None if record["kind"] == "result" else wire.question_standing(record, reply)) == case["standing"]
    assert wire.gaps(record, reply) == case["gaps"]
    assert wire.can_settle(record) is case["can_settle"]


def test_an_idea_moves_as_its_decisions_say():
    before, decided = None, []
    for step in FIXTURE["exchange"]:
        asked, idea = step["request"], step["reply"].get("idea")
        if asked["op"] == "decide":
            after = wire.idea_next(before["state"], asked["decision"])
            if idea:
                assert (before["rev"], after) == (asked["if_rev"], idea["state"])
                decided.append(asked["decision"])
            else:
                assert step["status"] == 409 or after is None
        before = idea or before
    assert set(decided) == set(wire.MAP_IDEA_CHANGES)


def test_the_same_path_in_two_projects_is_two_sources():
    file = {"kind": "file", "path": "src/queue.ts"}
    one, other = (wire.source_id(project["id"], file) for project in EXCHANGE["The projects"]["reply"]["projects"])
    assert one != other
    # A report and a merge of one step are two sources, and the order of a locator's fields is no part of an id.
    step = {"run": "R0402-0a1b", "step": "S1"}
    assert len({wire.source_id("prj-0a0a0a0a0a0a", {"kind": kind, **step}) for kind in ("step", "report", "merge")}) == 3
    assert wire.source_id("p", {"kind": "step", "run": "r", "step": "s"}) == wire.source_id(
        "p", {"step": "s", "run": "r", "kind": "step"}
    )


def test_an_edge_has_the_id_of_what_it_joins():
    edges = [edge for step in FIXTURE["exchange"] for edge in step["reply"].get("edges", ())]
    assert edges
    for edge in edges:
        assert edge["id"] == wire.edge_id(edge["project"], edge["relation"], edge["from_id"], edge["to_id"])
    one = edges[0]
    ends = {(one["from_id"], one["to_id"]), (one["to_id"], one["from_id"])}
    others = {wire.edge_id(project, relation, *pair) for project in "pq" for relation in ("follows", "raises") for pair in ends}
    assert len(others) == 8


def test_a_source_changed_only_when_both_ends_are_known():
    then, now = "1" * 40, "2" * 40
    said = {
        (a, b): wire.freshness({"revision": a, "latest": b}) for a, b in ((then, then), (then, now), (then, None), (None, now))
    }
    assert list(said.values()) == ["same", "changed", "unknown", "unknown"]


def test_a_long_chain_a_diamond_and_a_ring_are_followed_to_their_ends():
    def joins(pairs):
        return [{"from_id": f"result-{a:012d}", "to_id": f"result-{b:012d}"} for a, b in pairs]

    chain = joins((n, n + 1) for n in range(20_000))
    assert not wire.goes_round(chain)
    assert wire.goes_round(chain + joins([(20_000, 0)]))
    assert not wire.goes_round(joins([(1, 2), (1, 3), (2, 4), (3, 4)]))
    assert not wire.goes_round([])
