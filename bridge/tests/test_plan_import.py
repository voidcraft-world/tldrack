"""The Markdown importer: an existing step plan read once into the format, with nothing dropped silently."""

from __future__ import annotations

import pytest

from tldrack import plan_doc
from tldrack.plan_import import import_markdown
from tldrack.plan_doc import PlanError

PLAN = """# A faster first load: the page answers in a second

Last substantive update: 2026-11-20 · Status: plan, no code written
Styled HTML twin: [load.html](load.html)

The first load takes four seconds and nobody knows which stage holds it.
This plan measures it, then moves the slow stage off the main thread.

## 01 · Start here

Two phases. The first starts now.

### Size

| Part | Value |
|---|---|
| Agent work | 6 h across 4 steps |

## 02 · Models

| Model | Use it for |
|---|---|
| Fable | designs a contract other steps build on |
| Opus | follows a contract that is already written |

## 03 · Rules for every step

**Branch.** A fresh worktree and a pull request.

**Tests.** Only the tests that import what changed.

## 04 · Phase 01 · Measure

**Delivers:** A timeline on the page that says
which stage held the load.

Read the old trace first.

### [x] 01.1 · A load timeline
- **Model:** Fable · **After:** — · **Size:** M
- **Done:** 2026-11-20 · PR #1
- **Files:** `src/load.ts`, `src/timeline.ts`
- **Change:** Record each stage in `load()`:
  - start and end
  - the stage's name
- **Test:** `load.test.ts` has a timeline case.
- **Done when:** The page prints a timeline.

### [ ] 01.2 · A budget per stage
- **Model:** Opus · **After:** 01.1 · **Size:** S · **Risk:** high · **Where:** main
- **Change:** Fail the build over budget.

A note that is not a bullet.

## 05 · Phase 02 — Build

### [ ] 02.1 · Move parsing to a worker
- **Model:** Opus · **After:** 01.1 · **Size:** L

### [ ] 02.2 · Pick the default
- **Model:** Opus · **After:** Phase 01, 02.1 · **Size:** XS · **Gate:** developer

## 06 · What is true today

| Claim | Evidence |
|---|---|
| The load takes 4 s | measured |
"""


def test_the_whole_plan_comes_across():
    plan, warnings = import_markdown(PLAN)
    assert warnings == []
    assert plan_doc.validate(plan) == []
    assert plan["title"] == "A faster first load: the page answers in a second"
    assert plan["summary"].startswith("The first load takes four seconds") and plan["summary"].endswith("off the main thread.")
    assert plan["models"] == [
        {"id": "fable", "label": "Fable", "use": "designs a contract other steps build on"},
        {"id": "opus", "label": "Opus", "use": "follows a contract that is already written"},
    ]
    assert plan["rules"].startswith("**Branch.** A fresh worktree") and "**Tests.**" in plan["rules"]
    assert plan["phases"] == [
        {"id": "01", "title": "Measure", "delivers": "A timeline on the page that says which stage held the load."},
        {"id": "02", "title": "Build"},
    ]
    assert [step["id"] for step in plan["steps"]] == ["01.1", "01.2", "02.1", "02.2"]


def test_a_ticked_step_keeps_its_proof_and_its_fields():
    plan, _ = import_markdown(PLAN)
    step = plan_doc.step_of(plan, "01.1")
    assert step["state"] == "done" and step["done"] == {"at": "2026-11-20", "note": "PR #1"}
    assert (step["model"], step["after"], step["size"]) == ("fable", [], "M")
    assert step["files"] == ["src/load.ts", "src/timeline.ts"]
    assert step["change"] == "Record each stage in `load()`:\n- start and end\n- the stage's name"
    assert step["test"] == "`load.test.ts` has a timeline case." and step["done_when"] == "The page prints a timeline."


def test_a_files_line_that_is_phrases_keeps_each_phrase_whole():
    text = PLAN.replace(
        "- **Files:** `src/load.ts`, `src/timeline.ts`",
        "- **Files:** `src/load.ts` (`load`, `save`); new `src/timeline.ts`, `src/app.vue` (the `ready` chip).",
    )
    assert plan_doc.step_of(import_markdown(text)[0], "01.1")["files"] == [
        "`src/load.ts` (`load`, `save`)",
        "new `src/timeline.ts`",
        "`src/app.vue` (the `ready` chip)",
    ]


def test_what_the_format_has_no_field_for_lands_in_notes():
    plan, _ = import_markdown(PLAN)
    step = plan_doc.step_of(plan, "01.2")
    assert step["risk"] == "high" and step["after"] == ["01.1"] and step["state"] == "todo"
    assert step["notes"] == "Where: main\nA note that is not a bullet."


def test_a_phase_in_after_is_every_step_of_it_and_any_gate_is_the_operators():
    plan, _ = import_markdown(PLAN)
    step = plan_doc.step_of(plan, "02.2")
    assert step["after"] == ["01.1", "01.2", "02.1"] and step["gate"] == "operator"
    assert plan_doc.waves(plan) == {"01.1": 1, "01.2": 2, "02.1": 2, "02.2": 3}


def test_after_takes_ranges_of_steps_and_of_phases():
    text = PLAN.replace("**After:** Phase 01, 02.1 · **Size:** XS", "**After:** 01.1–01.2, 02.1 · **Size:** XS")
    assert plan_doc.step_of(import_markdown(text)[0], "02.2")["after"] == ["01.1", "01.2", "02.1"]
    text = (
        PLAN + "\n## 07 · Phase 03 · Close\n\n### [ ] 03.1 · Ship it\n- **Model:** Opus · **After:** Phase 01–02 · **Size:** S\n"
    )
    plan, warnings = import_markdown(text)
    assert plan_doc.step_of(plan, "03.1")["after"] == ["01.1", "01.2", "02.1", "02.2"] and warnings == []
    assert plan_doc.validate(plan) == []


def test_a_model_beats_a_lane_and_the_lane_is_kept():
    both = PLAN.replace(
        "- **Model:** Opus · **After:** 01.1 · **Size:** L",
        "- **Lane:** bridge · **Size:** L · **Slot:** B · **After:** 01.1 · **Model:** Opus",
    )
    step = plan_doc.step_of(import_markdown(both)[0], "02.1")
    assert step["model"] == "opus" and step["notes"] == "Lane: bridge\nSlot: B"
    none = PLAN.replace(
        "- **Model:** Opus · **After:** 01.1 · **Size:** L", "- **Lane:** bridge · **After:** 01.1 · **Model:** —"
    )
    assert plan_doc.step_of(import_markdown(none)[0], "02.1")["model"] == "bridge"


def test_other_sections_stay_as_markdown_and_the_models_table_is_not_repeated():
    plan, _ = import_markdown(PLAN)
    assert [(section["id"], section["title"]) for section in plan["sections"]] == [
        ("start-here", "Start here"),
        ("phase-01-measure-notes", "Phase 01 · Measure: notes"),
        ("what-is-true-today", "What is true today"),
    ]
    assert "### Size" in plan["sections"][0]["markdown"] and "| Agent work |" in plan["sections"][0]["markdown"]
    assert plan["sections"][1]["markdown"] == "Read the old trace first."


def test_a_model_no_table_lists_is_added_and_said():
    plan, warnings = import_markdown(
        PLAN.replace("- **Model:** Opus · **After:** 01.1 · **Size:** L", "- **Lane:** Codex · **After:** 01.1 · **Size:** L")
    )
    assert plan_doc.step_of(plan, "02.1")["model"] == "codex"
    assert {"id": "codex", "label": "Codex"} in plan["models"]
    assert warnings == ["model Codex: named by step 02.1 but not in a Model table; added"]
    assert plan_doc.validate(plan) == []


def test_a_tick_with_no_done_line_still_validates():
    plan, _ = import_markdown(PLAN.replace("- **Done:** 2026-11-20 · PR #1\n", ""))
    assert plan_doc.step_of(plan, "01.1")["done"] == {"at": "", "note": "ticked before the import"}
    assert plan_doc.validate(plan) == []


def test_a_cut_is_a_warning():
    long = "x" * 2100
    plan, warnings = import_markdown(PLAN.replace("The page prints a timeline.", long))
    assert warnings == ["step 01.1 done when: 2100 characters, cut to 2000"]
    assert len(plan_doc.step_of(plan, "01.1")["done_when"]) == 2000


def test_an_inconsistent_source_is_left_to_the_checker():
    plan, _ = import_markdown(PLAN.replace("### [ ] 02.2", "### [x] 02.2"))
    assert any("02.2 is done, but" in problem for problem in plan_doc.validate(plan))


def test_a_heading_inside_a_code_fence_is_not_a_section():
    text = PLAN.replace("Read the old trace first.", "```\n## not a section\n### [ ] 9.9 · not a step\n```")
    plan, _ = import_markdown(text)
    assert [step["id"] for step in plan["steps"]] == ["01.1", "01.2", "02.1", "02.2"]
    assert "## not a section" in plan["sections"][1]["markdown"]


@pytest.mark.parametrize(
    "text, why", [("no heading here", "no `# Title`"), ("# A title\n\n## 01 · Notes\n\nprose", "no steps found")]
)
def test_a_file_that_is_not_a_step_plan_says_so(text, why):
    with pytest.raises(PlanError, match=why):
        import_markdown(text)
