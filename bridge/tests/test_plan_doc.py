"""The plan format: the checker against the vectors the browser's schema reads too, the block in the file,
the canonical text, and the four changes a step can take."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tldrack import plan_doc
from tldrack.plan_doc import PlanError

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/plan-vectors.json").read_text(encoding="utf-8")
)


def plan_of(case: dict) -> dict:
    """The case's plan: its own, or the base with each `set` pair applied (the same rule as plan.test.ts)."""
    if "plan" in case:
        return copy.deepcopy(case["plan"])
    plan = copy.deepcopy(VECTORS["base"])
    for path, value in case.get("set", []):
        at = plan
        for key in path[:-1]:
            at = at[key]
        at[path[-1]] = value
    return plan


def base() -> dict:
    return copy.deepcopy(VECTORS["base"])


@pytest.mark.parametrize("case", VECTORS["valid"], ids=lambda case: case["name"])
def test_the_checker_accepts(case):
    assert plan_doc.validate(plan_of(case)) == []


@pytest.mark.parametrize("case", VECTORS["invalid"], ids=lambda case: case["name"])
def test_the_checker_refuses_and_says_why(case):
    problems = plan_doc.validate(plan_of(case))
    assert problems, "accepted"
    assert any(case["problem"] in problem for problem in problems), problems


def test_a_problem_names_where_it_is():
    plan = base()
    plan["steps"][2]["after"] = ["9.9"]
    assert plan_doc.validate(plan) == ['steps[2].after: unknown step "9.9"']
    with pytest.raises(PlanError, match="not a valid plan"):
        plan_doc.checked(plan)


def test_a_plan_that_is_not_an_object_is_one_problem():
    assert plan_doc.validate([]) == [": must be an object"]


# ── the block in the file ───────────────────────────────────────────────────


def page(plan: dict) -> str:
    return f"<!doctype html>\n<title>t</title>\n{plan_doc.ISLAND_OPEN}\n{plan_doc.dumps(plan)}\n{plan_doc.ISLAND_CLOSE}\n<main></main>\n"


def test_a_plan_survives_the_file():
    assert plan_doc.read_island(page(base())) == plan_doc.canonical(base())


def test_writing_touches_only_the_block():
    html = page(base())
    plan = plan_doc.read_island(html)
    plan_doc.mark_done(plan, "1.2", "PR #2", "2026-11-22")
    after = plan_doc.write_island(html, plan)
    assert after.startswith("<!doctype html>\n<title>t</title>\n") and after.endswith("<main></main>\n")
    assert plan_doc.read_island(after)["steps"][1]["state"] == "done"


def test_a_tick_changes_two_lines():
    html = page(base())
    plan = plan_doc.read_island(html)
    plan_doc.mark_done(plan, "1.2", "PR #2", "2026-11-22")
    before, after = html.splitlines(), plan_doc.write_island(html, plan).splitlines()
    assert len(before) == len(after)
    assert sum(1 for old, new in zip(before, after) if old != new) == 2


def test_no_string_can_close_or_swallow_the_block():
    plan = base()
    plan["summary"] = "ends </script><script>alert(1)</script> and opens <!-- <script>"
    html = page(plan)
    assert html.count("</script>") == 1 and "<!--" not in plan_doc.dumps(plan)
    assert plan_doc.read_island(html)["summary"] == plan["summary"]


def test_canonical_text_is_stable_and_drops_nulls():
    plan = base()
    plan["steps"][2]["gate"] = None
    text = plan_doc.dumps(plan)
    assert plan_doc.dumps(json.loads(text)) == text
    assert '"gate": null' not in text
    assert '"after": ["1.2", "2.1"]' in text


@pytest.mark.parametrize(
    "html, why",
    [
        ("<html></html>", "not a tldrack plan"),
        (f"{plan_doc.ISLAND_OPEN}{{}}{plan_doc.ISLAND_CLOSE}" * 2, "exactly one"),
        (f"{plan_doc.ISLAND_OPEN}{{nope{plan_doc.ISLAND_CLOSE}", "not JSON"),
        (f"{plan_doc.ISLAND_OPEN}[]{plan_doc.ISLAND_CLOSE}", "JSON object"),
    ],
)
def test_a_file_that_is_not_a_plan_says_so(html, why):
    with pytest.raises(PlanError, match=why):
        plan_doc.read_island(html)


# ── reading ─────────────────────────────────────────────────────────────────


def test_a_wave_is_depth_in_the_after_graph():
    assert plan_doc.waves(base()) == {"1.1": 1, "1.2": 2, "2.1": 2, "2.2": 3}


def test_status_and_counts():
    plan = base()
    assert {step["id"]: plan_doc.step_status(plan, step) for step in plan["steps"]} == {
        "1.1": "done",
        "1.2": "doing",
        "2.1": "ready",
        "2.2": "waiting",
    }
    assert plan_doc.progress(plan) == {"done": 1, "doing": 1, "ready": 1, "waiting": 1, "dropped": 0, "owed": 4}
    assert plan_doc.view(plan)["wave"]["2.2"] == 3


def test_a_dropped_step_is_not_owed_and_blocks_nothing():
    plan = base()
    plan_doc.drop(plan, "1.2", "merged into 2.1")
    assert plan_doc.progress(plan)["owed"] == 3
    assert plan_doc.waits_on(plan, plan_doc.step_of(plan, "2.2")) == ["2.1"]
    assert "Dropped: merged into 2.1" in plan_doc.step_of(plan, "1.2")["notes"]
    assert plan_doc.validate(plan) == []


# ── changing ────────────────────────────────────────────────────────────────


def test_claim_takes_a_ready_step_once():
    plan = base()
    assert plan_doc.claim(plan, "2.1", "wt-worker", "2026-11-22T09:00:00Z") is True
    assert plan_doc.step_of(plan, "2.1")["claim"] == {"by": "wt-worker", "at": "2026-11-22T09:00:00Z"}
    assert plan_doc.claim(plan, "2.1", "wt-worker", "later") is False
    with pytest.raises(PlanError, match="held by wt-worker"):
        plan_doc.claim(plan, "2.1", "wt-other", "later")
    with pytest.raises(PlanError, match=r"2\.2 waits on 1\.2"):
        plan_doc.claim(plan, "2.2", "wt-other", "later")
    with pytest.raises(PlanError, match="is done"):
        plan_doc.claim(plan, "1.1", "wt-other", "later")


def test_a_forced_claim_is_the_bridge_saying_who_works():
    plan = base()
    assert plan_doc.claim(plan, "2.2", "wt-worker", "now", force=True) is True
    assert plan_doc.claim(plan, "1.2", "wt-new", "now", force=True) is True
    assert plan_doc.step_of(plan, "1.2")["claim"]["by"] == "wt-new"


def test_done_needs_what_it_follows():
    plan = base()
    with pytest.raises(PlanError, match=r"2\.2 follows 1\.2, 2\.1"):
        plan_doc.mark_done(plan, "2.2", "PR #9", "2026-11-23")
    plan_doc.mark_done(plan, "1.2", "  PR   #2 ", "2026-11-22")
    step = plan_doc.step_of(plan, "1.2")
    assert step["done"] == {"at": "2026-11-22", "note": "PR #2"} and "claim" not in step
    with pytest.raises(PlanError, match="already done"):
        plan_doc.mark_done(plan, "1.2", "again", "2026-11-22")
    assert plan_doc.validate(plan) == []


def test_reopen_refuses_under_a_done_step():
    plan = base()
    plan_doc.mark_done(plan, "1.2", "PR #2", "2026-11-22")
    with pytest.raises(PlanError, match=r"1\.2 is done and follows 1\.1"):
        plan_doc.reopen(plan, "1.1")
    plan_doc.reopen(plan, "1.2")
    assert plan_doc.step_of(plan, "1.2")["state"] == "todo" and "done" not in plan_doc.step_of(plan, "1.2")
    with pytest.raises(PlanError, match="already todo"):
        plan_doc.reopen(plan, "1.2")


def test_a_note_is_one_line_appended_under_what_the_step_says():
    plan = base()
    assert plan_doc.add_note(plan, "2.2", "  Keep the old default\n for one release. ")
    assert plan_doc.add_note(plan, "2.2", "The flag lives in settings.json")
    step = plan_doc.step_of(plan, "2.2")
    assert step["notes"] == "Keep the old default for one release.\nThe flag lives in settings.json"
    assert plan_doc.note_lines(step["notes"]) == ["Keep the old default for one release.", "The flag lives in settings.json"]
    assert plan_doc.validate(plan) == []


def test_the_same_note_twice_is_said_once():
    plan = base()
    assert plan_doc.add_note(plan, "2.1", "Use the worker pool")
    before = copy.deepcopy(plan)
    assert plan_doc.add_note(plan, "2.1", "Use  the worker\tpool") is False and plan == before


def test_a_note_goes_only_to_a_step_a_session_is_still_to_run():
    plan = base()
    with pytest.raises(PlanError, match=r"1\.1 is done: a note is for a step a session is still to run"):
        plan_doc.add_note(plan, "1.1", "too late")
    plan_doc.drop(plan, "2.1", "not needed")
    with pytest.raises(PlanError, match=r"2\.1 is dropped"):
        plan_doc.add_note(plan, "2.1", "too late")
    with pytest.raises(PlanError, match=r"no step 9\.9"):
        plan_doc.add_note(plan, "9.9", "nowhere")
    with pytest.raises(PlanError, match="a note needs words"):
        plan_doc.add_note(plan, "2.2", " \n ")
    assert plan_doc.add_note(plan, "1.2", "a step being worked still takes one")


def test_notes_past_the_cap_are_refused_never_cut():
    plan = base()
    plan_doc.add_note(plan, "2.2", "x" * (plan_doc.MAX_NOTES - 10))
    before = copy.deepcopy(plan)
    with pytest.raises(PlanError, match="over 2000: shorten this note"):
        plan_doc.add_note(plan, "2.2", "one more note")
    assert plan == before


def test_a_brief_carries_every_note_one_per_line():
    plan = base()
    for note in ("first", "second", "third"):
        plan_doc.add_note(plan, "2.2", note)
    text = plan_doc.brief_text(plan, "2.2", "/p/plan.html", led=True)
    assert "\nNotes: first\nsecond\nthird\n" in text


def test_an_unknown_step_lists_the_ones_there_are():
    with pytest.raises(PlanError, match=r"no step 7\.7.*1\.1, 1\.2, 2\.1, 2\.2"):
        plan_doc.step_of(base(), "7.7")


# ── text ────────────────────────────────────────────────────────────────────


def test_status_text_reads_top_down():
    text = plan_doc.status_text(base())
    lines = text.splitlines()
    assert lines[0] == "A faster first load — 1 / 4 done · 1 doing · 1 ready · 1 waiting"
    assert lines[1] == "READY NOW: 2.1 (Opus)"
    assert "Phase 1 · Measure" in lines and "Phase 2 · Build" in lines
    assert any(line.startswith("  ✓ 1.1  A load timeline  [Fable · M · wave 1]  done · 2026-11-20 · PR #1") for line in lines)
    assert any("◐ 1.2" in line and "doing · wt-budget" in line for line in lines)
    assert any("· 2.2" in line and "waits on 1.2, 2.1" in line for line in lines)


def test_next_lists_what_can_start_with_its_brief_command():
    plan = base()
    assert plan_doc.next_text(plan, "/p/plan.html") == (
        "2.1 · Move parsing to a worker · Opus · L\n    tldrack plan brief 2.1 --plan /p/plan.html"
    )
    plan_doc.mark_done(plan, "1.2", "PR #2", "d")
    plan_doc.mark_done(plan, "2.1", "PR #3", "d")
    assert plan_doc.next_text(plan, "/p/plan.html").startswith("WITH THE OPERATOR · 2.2 · Pick the default")


def test_a_brief_is_one_step_and_the_rules():
    text = plan_doc.brief_text(base(), "1.1", "/p/plan.html")
    assert text.startswith("# Step 1.1 · A load timeline   [DONE · 2026-11-20 · PR #1]")
    assert "Phase 1 · Measure   Model: Fable   Size: M   Wave 1" in text
    assert "After: nothing   Unblocks: 1.2, 2.1" in text
    assert "Files:\n  src/load.ts" in text and "Done when: The page prints a timeline." in text
    assert "## Rules for every step\nA fresh worktree per step." in text
    assert 'tldrack plan done 1.1 "<the PR or branch>" --plan /p/plan.html' in text
    assert "Move parsing" not in text


def test_the_empty_plan_is_a_plan():
    assert plan_doc.validate(plan_doc.empty_plan("A new thing")) == []


def test_an_operator_gate_requires_a_verdict_and_the_brief_says_who_decides():
    plan = base()
    plan_doc.mark_done(plan, "1.2", "PR #2", "d")
    plan_doc.mark_done(plan, "2.1", "PR #3", "d")
    assert "with the operator" in plan_doc.status_text(plan)
    brief = plan_doc.brief_text(plan, "2.2", "plan.html")
    assert "Gate: with the operator" in brief and 'plan done 2.2 "<verdict>"' in brief
    worker = plan_doc.brief_text(plan, "2.2", "plan.html", led=True)
    assert "lead ready" in worker and "close ticks" not in worker and "plan done" not in worker
    with pytest.raises(PlanError, match="verdict"):
        plan_doc.mark_done(plan, "2.2", "  ", "d")
    plan_doc.mark_done(plan, "2.2", "Keep the old default", "d")
    assert plan_doc.step_of(plan, "2.2")["done"]["note"] == "Keep the old default"
