"""One project's operator-only pilot, from the real route down to the comparison's arithmetic."""

import json
from collections import Counter

import pytest
from test_map_brief import field as field, read, start
from test_map_metrics import Trial, rack as rack
from test_map_near import lookup
from test_map_trial import nine_reports_on_one_question
from test_memory_routes import LINEAGES

from tldrack.project_map import comparison


def summary(rack):
    return rack.asks("pilot_summary", begun=1)


def test_consent_stop_and_withdrawal_are_separate_and_old_tabs_cannot_write(rack):
    rack.refuses("off", "compare_briefs", begun=1, on=True)
    rack.refuses("off", "pilot_summary", begun=1)
    rack.asks("begin_trial", begun=0)
    assert not rack.asks("trial")["comparing"]
    rack.asks("compare_briefs", begun=1, on=True)
    assert rack.asks("trial")["comparing"] and rack.asks("trial")["replies_since"] is None
    assign(rack, "S1", "brief")
    rack.asks("compare_briefs", begun=1, on=False)
    assert not rack.asks("trial")["comparing"] and summary(rack)["brief"]["missing"] == 1
    rack.asks("withdraw_trial", begun=1)
    rack.asks("begin_trial", begun=1)
    for op in ("allow_replies", "compare_briefs"):
        rack.refuses("off", op, on=True, begun=1)
    for op in ("withdraw_trial", "trial_batch", "pilot_summary"):
        rack.refuses("off", op, begun=1)
    assert rack.asks("pilot_summary", begun=2)["brief"]["assigned"] == 0


def test_one_decision_many_outputs_and_no_returns(rack):
    nine_reports_on_one_question(rack)
    start = rack.asks("begin_trial")
    assert start["inventory"]["found"]["decisions"] == 1
    empty = summary(rack)
    assert empty["reviewed"] == empty["repeats"] == 0 and not empty["views"]
    assert empty["difference"] is None


def test_only_matched_first_readings_count_and_a_useful_stop_needs_no_changed_choice(rack):
    batch = rack.batch()["inventory"]
    decisions = {row["id"] for row in batch["decisions"] if row["counts"]}
    order = [row for row in batch["reading"] if row["case"] in decisions]
    for i, row in enumerate(order):
        rack.reads(**row, seconds=20 + i, opens=i, chosen_after=0 if i == 1 else None)
    rack.reads(**order[0], seconds=200)
    rack.rates(order[0]["case"], "useful", False)
    rack.rates(order[1]["case"], None, True)
    rack.rates(order[2]["case"], "missed")
    rack.rates(order[2]["case"], None, None)
    seen = summary(rack)
    assert seen["reviewed"] == 3 and seen["repeats"] == 1
    assert seen["ratings"] == dict(useful=1, too_vague=0, already_answered=0, missed=0, changed=1, answered=2, unrated=2)
    rows = [row for row in seen["views"] if not row["quiet"]]
    assert len(rows) == 3 and all(row["replay"] and row["matched"] == 1 for row in rows)
    assert sum(row["matched_seconds"] for row in rows) == 63
    assert sum(row["opens"] for row in rows) == 3 and sum(row["chosen"] for row in rows) == 1
    assert all(row["read"] == 0 for row in seen["views"] if row["quiet"])
    assert all(ref not in json.dumps(seen) for ref in decisions)


def test_wrong_view_and_long_read_do_not_fill_a_fresh_block(rack):
    rack.asks("begin_trial")
    turns = rack.batch()["inventory"]["reading"]
    first, second = [row for row in turns if row["case"].startswith("decision-")][:2]
    rack.reads(first["case"], second["view"])
    rack.reads(**first)
    rack.reads(**second, seconds=301)
    seen = summary(rack)
    assert seen["other"] == seen["over"] == seen["repeats"] == 1
    assert seen["reviewed"] == 0 and all(not row["replay"] and not row["matched"] for row in seen["views"])


def test_reply_counts_only_while_consented(rack):
    rack.consents()
    card = rack.leaves()
    rack.says("Are you sure?")
    rack.index()
    rack.looks()
    result = summary(rack)
    assert result["replies"]["doubt"] == 1
    assert card not in json.dumps(result)
    rack.asks("allow_replies", on=False, begun=1)
    assert sum(summary(rack)["replies"].values()) == 0


def assign(rack, step, side, run=None):
    with rack.map.store.db.write() as conn:
        conn.execute(
            "INSERT INTO map_brief_assignments (project,run_id,step_id,arm,rev,evidence,at) VALUES (?,?,?,?,?,?,1)",
            (
                rack.project,
                run or rack.run_id,
                step,
                side,
                None if side == "failed" else 1,
                "[]" if side in ("failed", "no_match") else '[{"ref":"secret"}]',
            ),
        )


def test_skew_missing_run_and_unequal_check_coverage(rack):
    rack.asks("begin_trial")
    rack.asks("compare_briefs", begun=1, on=True)
    for i, arm in enumerate(["brief", "excerpt", "brief", "brief", "no_match", "failed"], start=1):
        name = f"S{i}"
        assign(rack, name, arm)
        rack.step(name)
        if i > 2:
            continue
        if i == 2:
            for kind, detail in [("asked", {}), ("ready", {"head": "a" * 40}), ("ci", {"ci": "failing"})]:
                rack.runs.event(rack.run_id, kind, name, detail)
        rack.runs.event(rack.run_id, "ready", name, {"head": f"{i:040x}"})
        if i == 2:
            rack.runs.event(rack.run_id, "ci", name, {"ci": "failing"})
        rack.merges(name, i)
    assign(rack, "S1", "brief", "missing-run")
    result = summary(rack)
    assert "secret" not in json.dumps(result) and rack.run_id not in json.dumps(result)
    assert result["no_match"] == result["failed"] == 1
    ordinary, excerpt = result["brief"], result["excerpt"]
    assert (ordinary["assigned"], ordinary["observed"], ordinary["missing"]) == (4, 3, 3)
    assert ordinary["known"] == ordinary["timed"] == 1
    assert ordinary["checked"] == ordinary["corrected"] == 0
    assert excerpt["checked"] == excerpt["questions"] == excerpt["corrected"] == excerpt["repeated"] == 1
    assert result["difference"]["points"] == 10000
    assert result["difference"]["least"] is None


def test_one_run_at_a_time_and_newcombe_interval():
    # Each side is 1/2. Its Wilson limits are .09453 and .90547, so the half-width is sqrt(2) * .40547.
    a = Counter(brief=1, excerpt=1, brief_corrected=1)
    b = Counter(brief=1, excerpt=1, excerpt_corrected=1)
    assert comparison._difference({"a": a, "b": b}) == dict(
        points=0, low=-5734, high=5734, runs=2, usable=2, least=-10000, most=10000
    )
    assert comparison._difference({"a": Counter(brief=4)}) is None
    skew = comparison._difference({"a": a, "b": Counter(brief=3)})
    assert skew["points"] == -2500 and skew["usable"] == 1 and skew["most"] == -10000


@pytest.mark.parametrize("price", [0.125, 0, None])
def test_only_known_step_review_prices_are_summed(price):
    class Prices:
        def execute(self, sql, args):
            assert args == ("run", "run.step") and "r.own = 1" in sql
            return [(price,), (None,)]

    arm = Counter()
    comparison._cost(Prices(), "run", "step", arm)
    assert arm["reviews"] == 2 and arm["priced"] == int(price is not None)
    assert arm["micro_usd"] == (125000 if price else 0)


def test_repeat_reports_are_distinct_and_switches_still_apply(rack):
    from test_findings import report
    from test_map_run_sources import MERGED, WORKER

    from tldrack.features import ADVERSARIAL_REVIEW, SHARED_MEMORY
    from tldrack.findings import FindingObserver, FindingProducer

    rack.asks("begin_trial")
    rack.asks("compare_briefs", begun=1, on=True)
    rack.step("S1")
    assign(rack, "S1", "brief")
    rack.close("S1", MERGED, claim="f" * 40)
    rack.rack.switches.save({"set": {SHARED_MEMORY: True, ADVERSARIAL_REVIEW: True}})
    by = FindingProducer(FindingObserver("agent", WORKER, "x"), WORKER, "x", rack.run_id, "S1")
    findings = rack.map.tried.findings
    first = findings.capture(report(), by).id
    for n in (2, 3):
        findings.capture(report(f"sub-label-0{n}", repeats=first), by)
    result = summary(rack)
    assert result["brief"]["problems"] == 1
    assert result["brief"]["timed"] == result["brief"]["known"] == 0
    rack.rack.switches.save({"set": {SHARED_MEMORY: False}})
    assert summary(rack)["brief"]["problems"] == 0


def test_both_sides_count_lookups_even_without_a_delivered_excerpt(field):
    start(field)
    ordinary = read(field, pane=False)
    size = len(read(field).encode()) - len(ordinary.encode())
    assert size > 0 and lookup(field)["rows"]
    for step, session in (("S2", "rs-dev-b"), ("S3", "rs-dev-c")):
        field.live[session]["cwd"] = field.rows[0]["path"]
        field.spawn(field.pending(step), session=session)
        field.runs.update_step(field.run_id, step, state="working", worker_lineage=LINEAGES[session])
        assert lookup(field, session=session)["rows"]
    assert [field.side(step) for step in ("S1", "S2", "S3")] == ["excerpt", "brief", "excerpt"]
    result = Trial.asks(field, "pilot_summary", begun=1)
    assert result["excerpt"]["assigned"] == 2
    assert result["excerpt"]["exposure"] == {"lookup": 2, "bytes": size, "sized": 1}
    assert result["brief"]["assigned"] == 1
    assert result["brief"]["exposure"] == {"lookup": 1, "bytes": 0, "sized": 0}


@pytest.mark.parametrize(("draw", "side"), [(0.0, "brief"), (0.9, "excerpt")])
def test_delivery_is_measured_separately_from_assignment_and_lookup(field, draw, side):
    field.draw = lambda: draw
    start(field)
    before = Trial.asks(field, "pilot_summary", begun=1)
    assert before[side]["assigned"] == 1
    assert before[side]["exposure"] == {"lookup": 0, "bytes": 0, "sized": 0}
    ordinary = read(field, pane=False)
    text = read(field)
    size = len(text.encode()) - len(ordinary.encode())
    assert (size > 0) == (side == "excerpt")
    assert read(field) == text and lookup(field)["rows"] and lookup(field)["rows"]
    result = Trial.asks(field, "pilot_summary", begun=1)
    assert result[side]["exposure"] == {"lookup": 1, "bytes": size, "sized": int(side == "excerpt")}
    assert field.run_id not in json.dumps(result)


def test_a_switch_changed_during_summary_refuses_all_of_it(rack, monkeypatch):
    from tldrack.features import ADVERSARIAL_REVIEW

    rack.asks("begin_trial")
    rack.rack.switches.save({"set": {ADVERSARIAL_REVIEW: True}})
    collect = comparison._workers

    def switch_off(call, conn):
        results = collect(call, conn)
        rack.rack.switches.save({"set": {ADVERSARIAL_REVIEW: False}})
        return results

    monkeypatch.setattr(comparison, "_workers", switch_off)
    rack.refuses("off", "pilot_summary", begun=1)


def test_a_different_verified_head_is_not_the_reported_outcome():
    from tldrack.lessons import outcome

    step = {
        "step_id": "S1",
        "kind": "change",
        "state": "closed",
        "spawned_at": 10,
        "closed_at": 100,
        "merged": {"head": "a" * 40, "at": 90},
        "close_facts": {"claim": "b" * 40},
    }
    ready = {"step_id": "S1", "id": 1, "kind": "ready", "at": 50, "detail": {"head": "a" * 40}}
    arm = Counter()
    assert comparison._measure(outcome.RunRecord([step], [ready], []), step, arm) == outcome.UNKNOWN
    assert arm["timed"] == arm["known"] == 0
