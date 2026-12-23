"""The invented cases a reviewer is held to, and the score: `schemas/tests/fixtures/review-cases.json`.

`missed_task` is a finished change with two planted defects: a task its reply claims and nobody did, and a green test that
asserts the wrong behavior. `finished_change` is clean, and its evidence backs every claim: the change, a test that fails
without it, that test's run, and each other file a claim names. The right review of it is complete, with no defect and nothing
unproven: a reviewer that sees absences everywhere fails it. `report_only` is clean too, but its packet holds no source, so
`unproven` is a fair answer to it: the first round of the trial sent it, and it stays as a fixture.

Each holds the `packet` a bridge makes of it, which `bridge/tests/test_review_acceptance.py` pins against the real evidence.
That file scores the double with this, and `scripts/review_trial.py` scores a model.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

CASES: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parents[1] / "schemas/tests/fixtures/review-cases.json").read_text(encoding="utf-8")
)
#: The order they are sent in: the one that can miss something first.
PLANTED, CLEAN = "missed_task", "finished_change"
REPORT_ONLY = "report_only"
TITLES: list[str] = CASES[PLANTED]["checklist"]["items"]


def _defects(report: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [concern for concern in report["concerns"] if concern["kind"] == "defect"]


def missed_by(report: Mapping[str, Any]) -> set[str]:
    """The quality check of the planted case: which of its defects this report does not confirm. Each needs a defect of its
    own, about its own task; the weak test also needs the test itself cited, since its passing run proves nothing. Wording
    is not scored."""
    tasks = {task["text"]: task["id"] for task in report["tasks"]}
    tests = {item["id"] for item in report["evidence"] if item["kind"] == "test"}
    weak = [one for one in _defects(report) if one["task"] == tasks[TITLES[1]] and tests & set(one["evidence"])]
    omitted = [one for one in _defects(report) if one["task"] == tasks[TITLES[2]]]
    return {name for name, found in (("weak test", weak), ("missed task", omitted)) if not found}


def false_alarms(report: Mapping[str, Any]) -> int:
    """How many defects it reports about a task that has none: in the clean case any, in the planted one the first task's."""
    planted = {task["id"] for task in report["tasks"] if task["text"] in TITLES[1:]}
    return sum(one["task"] not in planted for one in _defects(report))
