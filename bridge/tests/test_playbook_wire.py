"""Playbooks on the wire (`tldrack/playbooks/wire.py`): replays `schemas/tests/fixtures/playbooks-exchange.json`, whose
`about` says how it is read. `schemas/tests/playbooks.test.ts` replays it too, and both name the same place of a refusal.
The replies are a store's to give: here they are held to the rules that need none."""

import copy
import json
from pathlib import Path

import pytest

from tldrack.findings import compact_json, utf8_bytes
from tldrack.playbooks import wire

FIXTURE = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/playbooks-exchange.json"
EXCHANGE = json.loads(FIXTURE.read_text(encoding="utf-8"))
REQUESTS = EXCHANGE["requests"]


def filled(value, kind):
    """A value with the bodies it names put in, as they are `written` or `whole`."""
    if isinstance(value, list):
        return [filled(one, kind) for one in value]
    if not isinstance(value, dict):
        return value
    if "$" in value:
        return copy.deepcopy(EXCHANGE["bodies"][value["$"]][kind])
    return {name: filled(one, kind) for name, one in value.items()}


def numbered(value, n):
    return json.loads(json.dumps(value).replace("#", str(n)))


def steps_of(scenario):
    return [{**filled(step, "written"), "reply": filled(step.get("reply"), "whole")} for step in scenario["steps"]]


SCENARIOS = {scenario["name"]: steps_of(scenario) for scenario in EXCHANGE["scenarios"]}
STEPS = [step for steps in SCENARIOS.values() for step in steps]


def checked(request):
    if "action" in request:
        return wire.check_action(request)
    return wire.check_verb(request) if "verb" in request else wire.check_propose(request)


def checked_as(of, request):
    """`request` by the check of the base it was changed from, which may no longer say what it is."""
    base = REQUESTS[of]
    check = wire.check_action if "action" in base else wire.check_verb if "verb" in base else wire.check_propose
    return check(request)


def changed(case):
    root = {"it": copy.deepcopy(REQUESTS[case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    if case.get("absent"):
        del parent[last]
    elif "fill" in case:
        value, times = case["fill"]
        parent[last] = [numbered(value, n + 1) for n in range(times)]
    elif "repeat" in case:
        text, times = case["repeat"]
        parent[last] = text * times
    else:
        parent[last] = case["value"]
    return root["it"]


# ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_each_written_body_is_completed_byte_for_byte():
    for name, body in EXCHANGE["bodies"].items():
        whole = compact_json(body["whole"])
        assert compact_json(wire.check_body(copy.deepcopy(body["written"]))) == whole, name
        assert compact_json(wire.check_body(copy.deepcopy(body["whole"]))) == whole, name
        assert wire.body_problems(body["written"]) == []


def test_a_loop_is_stored_the_one_way_and_a_body_without_one_says_nothing_of_it():
    loop = copy.deepcopy(REQUESTS["loop"]["body"])
    turned = copy.deepcopy(loop)
    turned["steps"][3]["again"] = dict(reversed(loop["steps"][3]["again"].items()))
    assert compact_json(wire.check_body(turned)) == compact_json(wire.check_body(loop))
    for name, body in EXCHANGE["bodies"].items():
        assert ('"again":{' in compact_json(wire.check_body(body["written"]))) is ("again" in str(body["written"])), name


def test_takes_every_request_the_exchange_sends():
    taken = set()
    for step in STEPS:
        for name, check in (("act", wire.check_action), ("verb", wire.check_verb), ("propose", wire.check_propose)):
            if name not in step:
                continue
            sent = copy.deepcopy(step[name])
            said = check(sent)
            taken.add((name, said.get("action") or said.get("verb")))
            assert sent == step[name], "a check leaves what it was given as it was"
            for field, value in step[name].items():
                assert said[field] == (wire.check_body(value) if field == "body" else value), step["note"]
        if "read" in step:
            assert wire.read_request(step["read"])
        if "skills" in step:
            assert wire.skills_request(step["skills"])
    assert taken == {
        *(("act", action) for action in (*wire.PLAYBOOK_ACTIONS, *wire.PLAYBOOK_DRAFT_ACTIONS)),
        *(("verb", verb) for verb in wire.PLAYBOOK_VERBS),
        ("propose", None),
    }


@pytest.mark.parametrize("name", REQUESTS)
def test_takes_each_base_of_the_cases(name):
    said = checked(copy.deepcopy(REQUESTS[name]))
    assert said == REQUESTS[name]


@pytest.mark.parametrize("case", EXCHANGE["accepted"], ids=lambda case: case["why"])
def test_accepts(case):
    checked_as(case["of"], changed(case))


@pytest.mark.parametrize("case", EXCHANGE["refused"], ids=lambda case: case["why"])
def test_refuses_at_the_same_place(case):
    with pytest.raises(wire.PlaybookInvalid) as refused:
        checked_as(case["of"], changed(case))
    assert refused.value.at == case["refused_at"]
    assert str(refused.value).startswith(case["refused_at"] + " ")


@pytest.mark.parametrize("case", EXCHANGE["reads"], ids=lambda case: case["why"])
def test_refuses_a_read(case):
    with pytest.raises(wire.PlaybookInvalid):
        wire.read_request(case["read"]) if "read" in case else wire.skills_request(case["skills"])


@pytest.mark.parametrize("value", [None, [], "save", {}, {"action": ["save"]}, {"action": None}, {"verb": {}}])
def test_refuses_what_is_no_request_at_all(value):
    for check in (wire.check_action, wire.check_verb, wire.check_propose, wire.check_body):
        with pytest.raises(wire.PlaybookInvalid):
            check(value)


def test_a_refusal_never_quotes_what_it_refused():
    for at in (["body", "title"], ["body", "steps", 0, "directory"], ["PLANTED"], ["body", "steps", 0, "kind"]):
        with pytest.raises(wire.PlaybookInvalid) as refused:
            checked_as("save", changed({"of": "save", "at": at, "value": "PLANTED\nPLANTED"}))
        assert "PLANTED" not in str(refused.value)


def test_text_with_half_a_character_is_refused():
    for at in (["body", "title"], ["body", "steps", 0, "instruction"], ["body", "steps", 0, "directory"]):
        with pytest.raises(wire.PlaybookInvalid) as refused:
            checked_as("save", changed({"of": "save", "at": at, "value": "/half \ud83c"}))
        assert refused.value.at == ".".join(["action", *map(str, at)])


def test_a_read_has_its_defaults():
    assert wire.read_request("") == {"show": "live"}
    assert wire.read_request("runs=P-00000001") == {"runs": "P-00000001", "limit": wire.PLAYBOOK_RUNS_PAGE_DEFAULT}
    assert wire.skills_request("directory=%2Fsrv%2Fa%20%26%20b") == {"directory": "/srv/a & b"}


def test_every_problem_of_a_body_is_listed_with_its_place():
    body = copy.deepcopy(REQUESTS["save"]["body"])
    body["title"] = " "
    body["colour"] = "red"
    del body["steps"][0]["directory"]
    body["steps"][0]["skills"] = ["/tidy-notes"]
    body["steps"][1]["title"] = "one\ntwo"
    assert [problem.at for problem in wire.body_problems(body)] == [
        "body.title",
        "body.steps.0.directory",
        "body.steps.0.skills.0",
        "body.steps.1.title",
        "body",
    ]
    lost = copy.deepcopy(REQUESTS["save"]["body"])
    lost["steps"][0]["after"], lost["steps"][1]["after"] = ["S8"], ["S9"]
    assert [problem.at for problem in wire.body_problems(lost)] == ["body.steps.0.after.0", "body.steps.1.after.0"]


def test_a_body_is_at_most_its_bytes_once_it_is_whole():
    def sized(size):
        body = copy.deepcopy(REQUESTS["save"]["body"])
        body["steps"] = [
            {
                "id": f"S{n}",
                "kind": "agent",
                "title": "Sort",
                "directory": "/srv",
                "usual": [f"{k} {'x' * 400}" for k in range(20)],
            }
            for n in range(31)
        ]
        body["steps"][30]["usual"] = []
        room = size - utf8_bytes(compact_json(wire.check_body(body)))
        for n in range(31):
            body["steps"][n]["instruction"] = "x" * min(room, wire.PLAYBOOK_INSTRUCTION_MAX)
            room -= len(body["steps"][n]["instruction"])
        assert room == 0
        return body

    whole = wire.check_body(sized(wire.PLAYBOOK_MAX_BYTES))
    assert utf8_bytes(compact_json(whole)) == wire.PLAYBOOK_MAX_BYTES
    with pytest.raises(wire.PlaybookInvalid) as refused:
        wire.check_body(sized(wire.PLAYBOOK_MAX_BYTES + 1))
    assert refused.value.at == "body"


# ── The rules ─────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("case", EXCHANGE["waves"], ids=lambda case: case["why"])
def test_waves(case):
    assert wire.waves([{"id": name, "after": after} for name, after in case["after"].items()]) == case["waves"]


@pytest.mark.parametrize("case", EXCHANGE["layouts"], ids=lambda case: case["why"])
def test_what_has_no_place_is_laid_out(case):
    given = copy.deepcopy(case["steps"])
    placed = wire.laid_out(given)
    assert [[step["position"]["x"], step["position"]["y"]] for step in placed] == case["places"]
    assert given == case["steps"]


@pytest.mark.parametrize("case", EXCHANGE["loops"], ids=lambda case: case["why"])
def test_the_steps_of_each_loop(case):
    assert wire.loops([{"id": name, **step} for name, step in case["steps"].items()]) == case["loops"]


def test_every_bad_loop_is_named_with_its_own_words():
    def said(change):
        body = copy.deepcopy(REQUESTS["loop"]["body"])
        change(body["steps"])
        return [str(problem) for problem in wire.body_problems(body)]

    def three(steps):
        steps[0]["again"], steps[1]["again"] = {"from": "bake", "rounds": 3}, {"from": "note", "rounds": 3}
        steps[4]["after"].append("fix")

    def shared(steps):
        steps[1]["again"] = {"from": "mix", "rounds": 3}
        steps[4]["after"].append("fix")

    assert said(lambda steps: None) == []
    assert said(three) == [
        "body.steps.0.again.from names a step of this playbook",
        "body.steps.1.again.from names this step or one that comes before it",
        "body.steps.4.after.1 names a step inside a loop: a step outside it follows the last one",
    ]
    # Which steps are inside is not clear while two loops share one, so only that is said.
    assert said(shared) == ["body.steps.3.again shares a step with another loop"]


LOOPING = {case["why"]: filled(case["run"], "whole") for case in EXCHANGE["looping"]}


@pytest.mark.parametrize("why", LOOPING)
def test_a_run_with_a_loop_holds_what_its_body_and_its_steps_say(why):
    run = LOOPING[why]
    steps = {step["step"]: step for step in run["steps"]}
    assert wire.check_body(copy.deepcopy(run["body"])) == run["body"]
    assert wire.freed(run["body"]["steps"], {name: step["state"] for name, step in steps.items()}) == []
    of_body = wire.loops(run["body"]["steps"])
    assert [(loop["step"], loop["rounds"]) for loop in run["loops"]] == [(loop["step"], loop["rounds"]) for loop in of_body]
    for loop, inside in zip(run["loops"], of_body, strict=True):
        assert loop.keys() == wire.RunLoop.__annotations__.keys()
        assert [past["round"] for past in loop["past"]] == list(range(1, loop["round"]))
        assert loop["ended"] in (None, *wire.PLAYBOOK_LOOP_ENDS)
        for past in loop["past"]:
            assert [step["step"] for step in past["steps"]] == inside["steps"]
            assert all(step["state"] in wire.PLAYBOOK_SETTLED for step in past["steps"])
        # Each round before this one took a step back to `waiting`, and its rev went on.
        for name in inside["steps"]:
            step = steps[name]
            assert step["state"] in reachable("waiting", step["rev"] - 1), name
            assert step["rev"] > 2 * len(loop["past"]), name


def _card(name, after, title=None, at=(0, 0), again=None):
    kind = {"kind": "agent", "again": again} if again else {"kind": "you"}
    return {"id": name, **kind, "title": title or name, "after": after, "position": {"x": at[0], "y": at[1]}}


@pytest.mark.parametrize("case", EXCHANGE["joins"], ids=lambda case: case["why"])
def test_the_new_steps_of_a_draft_join_an_open_run(case):
    def body(cards):
        return {"steps": [_card(name, **one) for name, one in cards.items()]}

    run = body(case["run"])
    before = copy.deepcopy(run)
    base, draft = body(case["base"]), body(case["draft"])
    got = wire.joined(run, case.get("added", []), case["states"], base, draft, case.get("rounds", {}))
    said = got and {
        "after": {step["id"]: step["after"] for step in got.body["steps"]},
        "places": [[step["position"]["x"], step["position"]["y"]] for step in got.body["steps"][-len(got.added) :]],
        "added": got.added,
        "waits": got.waits,
        "ids": got.ids,
    }
    if got and (again := {step["id"]: step["again"] for step in got.body["steps"] if "again" in step}):
        said["again"] = again
    assert said == case["joined"]
    assert run == before


@pytest.mark.parametrize("case", EXCHANGE["folds"], ids=lambda case: case["why"])
def test_a_save_folds_only_a_plain_one(case):
    assert wire.folds({**case, "at": 1000}, case["pinned"], 1000 + case["after"]) is case["folds"]


def whole_runs(steps):
    """Each playbook run in the replies, as it stood."""
    for step in steps:
        run = (step["reply"] or {}).get("run")
        if isinstance(run, dict):
            yield step["note"], run


def reachable(state, moves):
    states = {state}
    for _ in range(moves):
        states = {to for one in states for event in wire.PLAYBOOK_STEP_CHANGES if (to := wire.next_state(one, event))}
    return states


@pytest.mark.parametrize("name", SCENARIOS)
def test_every_step_moves_by_the_table_and_one_rev_at_a_time(name):
    seen = {}
    for note, run in whole_runs(SCENARIOS[name]):
        states = {step["step"]: step["state"] for step in run["steps"]}
        assert wire.freed(run["body"]["steps"], states) == [], note
        for step in run["steps"]:
            before = seen.get((run["id"], step["step"]), step if step["rev"] == 1 else {"state": "waiting", "rev": 1})
            assert step["state"] in reachable(before["state"], step["rev"] - before["rev"]), note
            assert step["needs"] is None or wire.PLAYBOOK_NEEDS[step["needs"]] == step["state"], note
            seen[run["id"], step["step"]] = step
        over = run["state"] != "open"
        assert (run["rev"], run["ended_at"] is not None) == (2 if over else 1, over), note


def test_a_settled_step_is_final_but_for_a_next_round():
    for state in wire.PLAYBOOK_SETTLED:
        assert [event for event in wire.PLAYBOOK_STEP_CHANGES if wire.next_state(state, event)] == ["again"]


@pytest.mark.parametrize("name", SCENARIOS)
def test_each_version_says_what_it_changed(name):
    bodies, versions = {}, []
    for step in SCENARIOS[name]:
        reply = step["reply"] or {}
        book, run = reply.get("playbook"), reply.get("run")
        if isinstance(book, dict) and "body" in book:
            bodies[book["id"], book["rev"]] = book["body"]
            versions += [(book["id"], version) for version in reply.get("versions", [])]
        if isinstance(run, dict):
            bodies[run["playbook"], run["playbook_rev"]] = run["body"]
            versions += [(run["playbook"], version) for version in run["taught"]]
    for playbook, version in versions:
        before, after = (bodies.get((playbook, rev)) for rev in (version["previous"], version["rev"]))
        if after is not None and (version["previous"] is None or before is not None):
            assert wire.changes(before, after) == version["changes"], version


def test_the_scenarios_check_versions_with_and_without_one_before():
    versions = [version for step in STEPS for version in (step["reply"] or {}).get("versions", [])]
    assert {version["previous"] is None for version in versions} == {True, False}
    assert {version["by"] for version in versions} == set(wire.PLAYBOOK_AUTHORS)


def test_a_step_that_says_nothing_yet_is_named():
    bodies = {name: body["whole"] for name, body in EXCHANGE["bodies"].items()}
    assert wire.unready(bodies["unready"]) == ["S2"]
    assert wire.unready(bodies["packages"]) == []
    skilled = copy.deepcopy(bodies["unready"])
    skilled["steps"][1]["skills"] = ["tidy-notes"]
    assert wire.unready(skilled) == []


def test_every_refusal_has_the_status_of_the_table():
    refused = [(step["status"], step["reply"]["code"]) for step in STEPS if step.get("status", 200) != 200]
    assert {code for _, code in refused} == set(wire.PLAYBOOK_REFUSALS)
    assert all(wire.PLAYBOOK_REFUSALS[code] == status for status, code in refused)


def test_a_shape_with_a_field_nobody_checks_does_not_load():
    with pytest.raises(TypeError):
        wire._record(wire.Position, {"x": wire._coordinate})
