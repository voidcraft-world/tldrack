"""Trace repeated updates from one measurement, through a contrary check, to two different recommendations."""

import copy

import pytest

from tldrack.project_map import wire
from tldrack.project_map.tree import Branch, branch_status, decision_tree

PROJECT = "prj-0123456789ab"
SCOPE = {"paths": ["src/updates.ts"], "revision": None, "conditions": "One idle viewer"}
REPORT = {"kind": "report", "digest": "sha256:" + "a" * 64, "commit": None}
MERGE = {"kind": "merge", "head": "b" * 40, "commit": None, "pr": None, "by_hand": True}
OPERATOR = {"kind": "operator"}
COVERED = {"state": "covered", "reason": None}


def source(kind, **fields):
    locator = {"kind": kind, **fields}
    if kind in ("run", "step"):
        locator["run"] = "R0402-0a1b"
    return {
        "id": wire.source_id(PROJECT, locator),
        "project": PROJECT,
        "title": kind,
        "locator": locator,
        "observed_at": 1,
        "effective_at": None,
        "revision": None,
        "latest": None,
        "coverage": COVERED,
    }


STEP = source("step", step="S1")


def record(rev, kind, title, **more):
    fields = {
        "result": {"proof": REPORT, "outcome": None, "limits": None, "evidence": [STEP["id"]]},
        "decision": {"state": "asked", "answer": None, "detail": None},
        "idea": {"state": "proposed", "detail": None, "test": None, "owner": None, "origin": None},
    }
    return {
        "id": f"{kind}-{rev:012x}",
        "project": PROJECT,
        "rev": rev,
        "kind": kind,
        "title": title,
        "observed_at": rev,
        "effective_at": rev,
        "actor": {"kind": "bridge"},
        "reason": None,
        "scope": None,
        "revisit": None,
        "evidence": [],
        **fields[kind],
        **more,
    }


def link(rev, start, relation, end, standing="exact", **more):
    return {
        "id": f"edge-{rev:012x}",
        "project": PROJECT,
        "rev": rev,
        "from_id": start["id"],
        "to_id": end["id"],
        "observed_at": rev,
        "effective_at": None,
        "relation": relation,
        "standing": standing,
        "basis": {"exact": "stored_id", "confirmed": "operator", "suggested": "proposed"}[standing],
        "actor": OPERATOR if standing == "confirmed" else {"kind": "bridge"},
        "reason": None,
        "evidence": [],
        **more,
    }


def page(records, edges, *, sources=(STEP,), absent=(), known_at=None):
    return {
        "project": {"id": PROJECT, "label": "Board"},
        "selection": {"project": PROJECT, "ref": records[0]["id"], "known_at": known_at},
        "rev": 100,
        "read_at": 100,
        "records": sorted(records, key=lambda row: -row["rev"]),
        "sources": list(sources),
        "edges": edges,
        "absent": list(absent),
        "next_before": None,
        "coverage": [{"kind": kind, **COVERED} for kind in wire.MAP_SOURCE_KINDS],
    }


def test_a_measurement_a_challenge_and_a_merge_that_says_nothing_about_the_proposal():
    batch = record(1, "decision", "Batch updates per frame?")
    measure = record(
        2,
        "result",
        "Count repeated updates",
        outcome="One update per frame",
        scope=SCOPE,
        reason="There was nothing to batch.",
        revisit="Check again with several viewers.",
    )
    suppress = record(3, "idea", "Suppress unchanged pushes?")
    check = record(6, "result", "Check confirmations", outcome="Retries can arrive in the same frame.")
    merge = record(8, "result", "Merge confirmation logging", proof=MERGE)
    verify = record(
        10,
        "decision",
        "Log every retry?",
        state="answered",
        answer="Yes",
        actor=OPERATOR,
        reason="Sampled logs miss retries.",
        scope=SCOPE,
    )
    edges = [
        link(4, measure, "settles", batch, "confirmed"),
        link(5, measure, "raises", suppress),
        link(7, check, "contradicts", measure),
        link(9, merge, "follows", check),
        link(11, check, "raises", verify),
        link(12, merge, "settles", suppress, "suggested"),
    ]
    reply = page([measure, batch, suppress, check, merge, verify], edges)
    before = copy.deepcopy(reply)
    tree = decision_tree(reply)
    assert reply == before
    assert tree.anchor == measure["id"]
    assert tree.center == (measure, check, merge)
    assert tree.edges == tuple(edges)
    assert tree.left == (Branch(batch, "settled", (measure["id"],)), Branch(verify, "settled", (verify["id"],)))
    assert tree.right == (Branch(suppress, "proposed", ()),)
    assert tree.center[0]["revisit"] == "Check again with several viewers."
    assert tree == decision_tree(reply | {"edges": edges[::-1], "coverage": reply["coverage"][::-1]})


def test_a_diamond_and_a_loop_keep_every_link_once_and_an_undated_claim_stays_undated():
    first = record(1, "result", "Count")
    other = record(2, "result", "Compare", effective_at=1)
    anchor = record(3, "result", "Start", effective_at=0)
    question = record(4, "decision", "Retry?", evidence=[first["id"], other["id"]])
    claim = record(5, "result", "Worker stopped", proof={"kind": "claim", "pr": None}, effective_at=None)
    cited = record(6, "result", "Check the count", evidence=[first["id"]], effective_at=4)
    edges = [
        link(7, first, "follows", anchor),
        link(8, other, "follows", anchor),
        link(9, first, "raises", question),
        link(10, other, "raises", question),
        link(11, anchor, "follows", question),
        link(12, claim, "follows", question),
    ]
    tree = decision_tree(page([anchor, first, other, question, claim, cited], edges))
    assert tree.center == (anchor, first, other, cited, claim)
    assert tree.right == (Branch(question, "open", ()),)
    assert tree.edges == tuple(edges)


def test_shared_steps_keep_both_sources_without_pulling_in_the_entire_run_or_a_guess():
    run, second, third = source("run"), source("step", step="S2"), source("step", step="S3")
    inbox = source("decision", decision="D-1234")
    first = record(1, "result", "Check")
    parallel = record(2, "result", "Check", evidence=[second["id"]])
    separate = record(3, "result", "Check", evidence=[third["id"]])
    shared = record(4, "decision", "Check both?", evidence=[inbox["id"]])
    pin = record(5, "idea", "Another check?", origin=second["id"])
    edges = [
        link(6, STEP, "part_of", run),
        link(7, second, "part_of", run),
        link(8, third, "part_of", run),
        link(9, first, "follows", separate, "suggested", evidence=[third["id"]]),
        link(10, inbox, "part_of", STEP),
        link(11, inbox, "part_of", second),
    ]
    tree = decision_tree(page([first, parallel, separate, shared, pin], edges, sources=[third, second, run, STEP, inbox]))
    assert tree.center == (first, parallel)
    assert [branch.question for branch in tree.right] == [shared, pin]
    assert tree.edges == (*edges[:2], *edges[4:])
    assert {item["id"] for item in tree.sources} == {run["id"], STEP["id"], second["id"], inbox["id"]}


@pytest.mark.parametrize("state", ["covered", "partial"])
def test_a_draft_beside_the_operators_question_is_never_open_whatever_was_read(state):
    result = record(1, "result", "Count")
    mine = record(2, "idea", "Count again at night?", state="open", actor=OPERATOR, origin=STEP["id"])
    draft = record(3, "idea", "Count by hand?", origin=STEP["id"])
    reply = page([result, mine, draft], [])
    if state == "partial":
        reply["coverage"] = [area | {"state": state, "reason": "older_unread"} for area in reply["coverage"]]
    held = "open" if state == "covered" else "unknown"
    assert decision_tree(reply).right == (Branch(mine, held, ()), Branch(draft, "proposed", ()))


def test_a_step_the_lead_abandoned_is_there_with_its_reason_and_joins_nothing():
    given_up = {"at": 1, "reason": "The list grew too long."}
    run = source("run")
    linked, alone = (source("step", step=step) | {"abandoned": given_up} for step in ("S2", "S3"))
    elsewhere = source("step", step="S4")
    elsewhere["locator"]["run"] = "R0402-ffff"
    elsewhere |= {"id": wire.source_id(PROJECT, elsewhere["locator"]), "abandoned": given_up}
    first = record(1, "result", "Check")
    shared = record(2, "decision", "Check both?", evidence=[STEP["id"], linked["id"]])
    pinned = record(3, "idea", "Try a shorter list?", state="open", actor=OPERATOR, origin=alone["id"])
    edges = [link(rev, step, "part_of", run) for rev, step in enumerate((STEP, linked, alone), 4)]
    reply = page([first, shared, pinned], edges, sources=[run, STEP, linked, alone, elsewhere])
    tree = decision_tree(reply)
    assert tree.center == (first,) and not tree.left, "it is no result and it settles nothing"
    assert [branch.question for branch in tree.right] == [shared]
    assert [item["id"] for item in tree.sources if "abandoned" in item] == sorted([linked["id"], alone["id"]])
    assert tree.edges == tuple(edges[:2]), "the same run is no link"


def test_the_link_itself_can_cite_a_record_and_both_proofs_of_an_answer_survive():
    anchor = record(1, "result", "Baseline")
    question = record(2, "decision", "Keep the extra check?")
    trial = record(3, "result", "Trial", evidence=[anchor["id"]], scope=SCOPE, reason="No repeats.")
    follow_up = record(4, "result", "Follow-up", evidence=[trial["id"]], scope=SCOPE, reason="Still no repeats.")
    note = record(5, "decision", "Try again?", state="withdrawn")
    edges = [
        link(6, trial, "settles", question, evidence=[note["id"]]),
        link(7, follow_up, "settles", question, "confirmed"),
    ]
    tree = decision_tree(page([anchor, trial, follow_up, question, note], edges[::-1]))
    assert tree.center == (anchor, trial, follow_up, note)
    assert tree.left == (Branch(question, "settled", (trial["id"], follow_up["id"])),)


def test_the_view_before_an_operator_settles_an_idea_and_after_reopening():
    proof = record(1, "result", "Test", reason="Fast enough.", scope=SCOPE)
    idea = record(2, "idea", "Try it?")
    edges = [link(3, proof, "settles", idea)]
    for rev, state in enumerate(("proposed", "open", "parked", "declined", "open", "settled", "open"), 4):
        item = idea | {"state": state, "rev": rev, "observed_at": rev}
        if state != "proposed":
            item.update(actor=OPERATOR, scope=SCOPE, revisit="More viewers.")
        if state in wire.MAP_IDEA_REASONED:
            item.update(reason="The test covered one viewer.")
        tree = decision_tree(page([proof, item], edges, known_at=rev))
        if state in ("proposed", "open"):
            assert tree.right == (Branch(item, state, ()),)
            assert not tree.left
        else:
            assert tree.left == (Branch(item, state, (idea["id"],)),)
            assert not tree.right


@pytest.mark.parametrize("change", [{"reason": None}, {"scope": None}, {"proof": {"kind": "claim", "pr": None}}])
def test_no_closure_from_an_unqualified_result(change):
    result = record(1, "result", "Done", scope=SCOPE, reason="Tested twice.") | change
    question = record(2, "decision", "Done?")
    guess = link(3, result, "settles", question, "suggested")
    reply = page([result, question], [guess, link(4, result, "raises", question)])
    assert decision_tree(reply).right == (Branch(question, "open", ()),)
    with pytest.raises(wire.MapInvalid, match="closes a branch"):
        decision_tree(page([result, question], [link(3, result, "settles", question)]))


def test_inbox_state_does_not_invent_a_scoped_reason():
    result = record(1, "result", "Start")
    answer = record(2, "decision", "Try?", state="answered", actor=OPERATOR, answer="Yes")
    withdrawn = record(3, "decision", "Still needed?", state="withdrawn")
    reply = page([result, answer, withdrawn], [link(4, result, "raises", answer), link(5, answer, "raises", withdrawn)])
    assert branch_status(answer, reply) == "answered"
    assert decision_tree(reply).center == (result, answer, withdrawn)
    assert not decision_tree(reply).left


def test_unknown_coverage_and_an_answer_on_another_page():
    result = record(1, "result", "Start")
    question = record(2, "decision", "Ready?")
    reply = page([result, question], [link(3, result, "raises", question)])
    gap = {"kind": "report", "state": "partial", "reason": "older_unread"}
    reply["coverage"] = [gap if area["kind"] == "report" else area for area in reply["coverage"]]
    tree = decision_tree(reply)
    assert gap in tree.coverage
    assert tree.right == (Branch(question, "unknown", ()),)
    elsewhere = {"id": "result-000000000009", "state": "elsewhere", "reason": None}
    edges = [*reply["edges"], link(10, elsewhere, "settles", question)]
    tree = decision_tree(page([result, question], edges, absent=[elsewhere]))
    assert tree.right == (Branch(question, "unknown", ()),)
    assert tree.absent == (elsewhere,)


@pytest.mark.parametrize("part", ["records", "edges", "sources"])
def test_an_early_effective_date_cannot_backdate_knowledge(part):
    result = record(1, "result", "Start")
    question = record(2, "decision", "Ready?")
    reply = copy.deepcopy(page([result, question], [link(3, result, "raises", question)], known_at=3))
    assert decision_tree(reply).right[0].status == "open"
    reply[part][0]["observed_at"] = 4
    with pytest.raises(wire.MapInvalid, match="observed_at"):
        decision_tree(reply)


def test_no_fallback_to_another_anchor_or_project():
    result = record(1, "result", "Start")
    question = record(2, "decision", "Ready?")
    reply = page([question, result], [])
    assert decision_tree(reply) is None
    reply["selection"]["ref"] = None
    assert decision_tree(reply) is None
    reply["selection"]["ref"] = result["id"]
    result["project"] = "prj-0123456789ac"
    with pytest.raises(wire.MapInvalid, match="project"):
        decision_tree(reply)
