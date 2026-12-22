"""Unsent answers on a canvas: what `drafts.js` and `kit.js` keep, played under node."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from agent_canvas.page import build_page

ASSETS = Path(__file__).parents[1] / "agent_canvas/assets"
FORM = {"selected": ["column"], "ranked": ["a", "c", "b"]}


@pytest.fixture(scope="module")
def played():
    node = shutil.which("node")
    if not node:
        pytest.skip("needs node on PATH")
    harness = Path(__file__).parent / "fixtures/canvas-drafts-harness.cjs"
    result = subprocess.run([node, str(harness), str(ASSETS)], capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stderr.strip()
    return json.loads(result.stdout)


def test_a_reload_keeps_every_answer_but_a_risky_pick(played):
    assert played["empty"]["chosen"] == [] and played["empty"]["state"] == "1/3 ANSWERED"
    assert played["filled"]["chosen"] == ["Database", "Types", "DELETE LOGS"]
    kept = {**played["filled"], "chosen": ["Database", "Types"]}
    assert played["reloaded"] == kept, "a risky option takes two presses, and a reload is not one of them"
    assert kept["typed"] == ["", "and the docs", "desk", True] and kept["state"] == "3/3 ANSWERED"


def test_a_rewritten_canvas_keeps_the_answers_of_the_questions_it_left_alone(played):
    rewritten = played["rewritten"]
    assert rewritten["chosen"] == ["Types"], "the reworded question starts empty"
    assert rewritten["typed"] == ["", "", "and the docs", "desk", True]
    assert {name: rewritten[name] for name in FORM} == FORM
    assert played["other_session"] == played["empty"]


def test_sent_answers_are_forgotten(played):
    assert len(played["sent"]) == 1 and played["sent"][0]["q3"] == ["Types", "and the docs"]
    assert played["after_send"] == {}
    assert played["asked_again"] == played["empty"]


def test_a_lone_questions_text_is_kept_too(played):
    assert played["lone"]["typed"] == ["neither"] and played["lone"]["chosen"] == []


def test_blocked_or_broken_storage_never_stops_the_canvas(played):
    assert played["blocked"] == played["reloaded"], "a redraw is covered without storage"
    assert played["broken"] == played["empty"]


def test_the_page_defines_the_drafts_before_the_kit_uses_them():
    page = build_page("vc-1", "nonce")
    assert page.index("function create_draft_store(") < page.index("create_draft_store(() => window.localStorage)")
