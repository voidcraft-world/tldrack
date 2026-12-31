"""The plan page: stamping the renderer into a file, and the renderer's own drawing.

The drawing is checked by running the page's script under node against a fake DOM
(`fixtures/plan_page_harness.cjs`): the chart's waves and states must be the checker's. Skipped where
node is not installed; the stamping tests always run.
"""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tldrack import plan_doc, plan_page

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/plan-vectors.json").read_text(encoding="utf-8")
)
HARNESS = Path(__file__).resolve().parent / "fixtures" / "plan_page_harness.cjs"
NODE = shutil.which("node")


def base() -> dict:
    return copy.deepcopy(VECTORS["base"])


def drawn(tmp_path: Path, page: str) -> dict:
    if NODE is None:
        pytest.skip("node is not installed")
    file = tmp_path / "plan.html"
    file.write_text(page, encoding="utf-8")
    out = subprocess.run([NODE, str(HARNESS), str(file)], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


# ── stamping ────────────────────────────────────────────────────────────────


def test_a_new_page_is_a_plan_and_stamping_it_again_changes_nothing():
    page = plan_page.new_page(base())
    assert plan_doc.read_island(page) == plan_doc.canonical(base())
    assert "<title>A faster first load · plan</title>" in page
    assert plan_page.stamp(page, base()) == page


def test_stamp_replaces_an_old_renderer_and_keeps_the_authors_prose():
    page = plan_page.new_page(base()).replace("</body>", '<section id="mine">My <b>own</b> notes.</section>\n</body>')
    old = page.replace(
        plan_page.style_block(), f"{plan_page.STYLE_OPEN}\n<style>body{{color:red}}</style>\n{plan_page.STYLE_CLOSE}"
    ).replace(plan_page.script_block(), f"{plan_page.SCRIPT_OPEN}\n<script>old()</script>\n{plan_page.SCRIPT_CLOSE}")
    assert "old()" in old and "color:red" in old
    assert plan_page.stamp(old, base()) == page
    assert '<section id="mine">My <b>own</b> notes.</section>' in page


def test_stamp_adopts_a_page_that_has_only_the_block():
    bare = f"<!doctype html>\n<html><head><title>x</title></head><body>\n{plan_doc.ISLAND_OPEN}\n{plan_doc.dumps(base())}\n{plan_doc.ISLAND_CLOSE}\n<p>prose</p>\n</body></html>\n"
    page = plan_page.stamp(bare, base())
    assert page.index(plan_page.STYLE_OPEN) < page.index("</head>")
    assert (
        page.index(plan_doc.ISLAND_CLOSE) < page.index(plan_page.ROOT) < page.index(plan_page.SCRIPT_OPEN) < page.index("</body>")
    )
    assert "<p>prose</p>" in page and "<title>A faster first load · plan</title>" in page
    assert plan_page.stamp(page, base()) == page


def test_a_title_is_escaped():
    plan = base()
    plan["title"] = "Fast </title><script>x</script>"
    assert "<title>Fast &lt;/title&gt;&lt;script&gt;x&lt;/script&gt; · plan</title>" in plan_page.new_page(plan)


def test_the_renderer_cannot_end_its_own_blocks():
    assert "</script" not in plan_page._asset("renderer.js") and "</style" not in plan_page._asset("renderer.css")
    assert "innerHTML" not in plan_page._asset("renderer.js")


# ── drawing ─────────────────────────────────────────────────────────────────


def test_the_chart_agrees_with_the_checker(tmp_path):
    plan = base()
    out = drawn(tmp_path, plan_page.new_page(plan))
    assert out["error"] is None and out["title"] == "A faster first load"
    view = plan_doc.view(plan)
    assert {chip["step"]: chip["wave"] for chip in out["chart"]} == view["wave"]
    assert {chip["step"]: chip["status"] for chip in out["chart"]} == view["status"]
    assert out["ready"] == ["2.1"]
    assert out["waves"] == ["Wave 11 step", "Wave 22 steps", "Wave 31 step"]
    assert out["stats"][0] == "1 / 4done"
    assert out["segments"] == ["seg seg--done", "seg seg--doing", "seg seg--ready", "seg seg--waiting"]


def test_the_page_says_where_the_plan_lands_and_how_many_work_at_once(tmp_path):
    said = drawn(tmp_path, plan_page.new_page({**base(), "run": {"base": "feat/new-inbox", "parallel": 2}}))["text"]
    assert "Lands on feat/new-inbox · 2 workers at most" in said
    assert "Lands on" not in drawn(tmp_path, plan_page.new_page(base()))["text"]


def test_every_step_is_one_chip_and_one_card_in_its_models_hue(tmp_path):
    out = drawn(tmp_path, plan_page.new_page(base()))
    assert [card["id"] for card in out["cards"]] == ["step-1-1", "step-1-2", "step-2-1", "step-2-2"]
    assert [chip["hue"] for chip in out["chart"]] == ["var(--m0)", "var(--m1)", "var(--m1)", "var(--m1)"]
    first, held, gated = out["cards"][0]["text"], out["cards"][1]["text"], out["cards"][3]["text"]
    assert "1.1 · A load timeline" in first and "2026-11-20 · PR #1" in first and "src/load.ts" in first
    assert "Unblocks" in first and "1.2 (doing)" in first
    assert "Held by" in held and "wt-budget" in held
    assert "with the operator" in gated and "1.2 (doing), 2.1 (todo)" in gated


def test_prose_is_drawn_as_nodes_never_as_markup(tmp_path):
    plan = base()
    plan["rules"] = (
        "Use `uv run`. **Never** push.\n\n- one\n- two\n  - inner\n\n[docs](https://example.com/a) and [bad](javascript:alert(1))"
        ' [plain](http://example.com/b?q=1) [here](#a-prose-anchor) [marked](https://example.com/c"d<e>)'
    )
    plan["sections"] = [
        {
            "id": "true-today",
            "title": "What is true today",
            "markdown": "| Claim | Evidence |\n|---|---|\n| slow | `load.ts` |\n\n```\nx < y </div>\n```",
        },
        {"id": "raw", "title": "Raw <img src=x onerror=1>", "markdown": "<script>alert(1)</script> stays text"},
    ]
    out = drawn(tmp_path, plan_page.new_page(plan))
    assert out["error"] is None
    assert out["tables"] == ["ClaimEvidenceslowload.ts"]
    # Each href is the text's own, with `"<>` percent-encoded as a browser would (CodeQL js/xss-through-dom).
    prose = ["https://example.com/a", "http://example.com/b?q=1", "#a-prose-anchor", "https://example.com/c%22d%3Ce%3E"]
    assert [link for link in out["links"] if link in prose] == prose
    assert not any("javascript" in (link or "") for link in out["links"])
    assert "[bad](javascript:alert(1))" in out["text"]
    assert "<script>alert(1)</script> stays text" in out["text"] and "x < y </div>" in out["text"]
    assert "script" not in out["tags"] and "img" not in out["tags"]
    assert {"table", "pre", "code", "strong", "ul", "li"} <= set(out["tags"])


def test_the_theme_button_cycles(tmp_path):
    assert drawn(tmp_path, plan_page.new_page(base()))["theme_after_click"] == "light"


def test_a_broken_block_says_so_on_the_page(tmp_path):
    page = plan_page.new_page(base()).replace('"steps": [', '"steps": null, "was": [', 1)
    out = drawn(tmp_path, page)
    assert "This plan cannot be drawn" in out["error"] and "tldrack plan check" in out["error"]
