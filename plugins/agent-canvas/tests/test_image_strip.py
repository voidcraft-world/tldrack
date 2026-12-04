"""The prompt-image strip: what `images.js` draws from the bridge's listing, played under node."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from agent_canvas.page import build_page, content_security_policy

ASSETS = Path(__file__).parents[1] / "agent_canvas/assets"
A, B, C, D = "a" * 24, "b" * 24, "c" * 24, "draft-" + "d" * 16
FILE = "/session-images/file?session=vc%201%26x&id="


@pytest.fixture(scope="module")
def played():
    node = shutil.which("node")
    if not node:
        pytest.skip("needs node on PATH")
    harness = Path(__file__).parent / "fixtures/image-strip-harness.cjs"
    result = subprocess.run(
        [node, str(harness), str(ASSETS / "images.js")], capture_output=True, text=True, timeout=60, check=False
    )
    assert result.returncode == 0, result.stderr.strip()
    return json.loads(result.stdout)


def test_each_picture_is_drawn_under_the_number_its_cli_gave_it(played):
    first = played["first"]
    assert (first["hidden"], first["count"], first["head"]) == (False, 4, "Prompt images · 4")
    labels = [shot.get("label", "time") for shot in first["shots"]]
    assert labels == ["time", "#1", "#2", "time", "IMAGE", "DRAFT"], "one time per prompt; a draft last, with no number"
    by_label = {shot["label"]: shot for shot in first["shots"] if "label" in shot}
    assert by_label["#1"]["src"] == FILE + A and by_label["#2"]["src"] == FILE + B, "the session is escaped into the address"
    assert by_label["#1"]["title"].startswith("#1 · [Image #1] in the prompt · 2 KB · ")
    assert by_label["#1"]["aria"] == "Enlarge #1" and by_label["#1"]["cls"] == "shot"
    assert by_label["IMAGE"]["title"].startswith("IMAGE · the CLI gave it no number")
    assert by_label["DRAFT"]["cls"] == "shot shot--draft" and by_label["DRAFT"]["src"] == FILE + D
    assert "not sent yet" in by_label["DRAFT"]["title"]
    assert played["scrolled"] == 999, "the newest are last, and in view"


def test_an_id_the_bridge_would_not_mint_is_never_put_in_an_address(played):
    drawn = json.dumps(played["first"]["shots"])
    assert "spawn" not in drawn and "draft-bad" not in drawn
    assert played["asked"] == ["/session-images?session=vc%201%26x"]


def test_the_strip_asks_again_at_the_pace_the_answer_calls_for(played):
    assert played["first"]["wait"] == 400, "the record is not read to its end: soon"
    assert played["same"]["wait"] == 3000
    assert played["same"]["changes"] == played["first"]["changes"] == 1, "an unchanged listing redraws nothing"
    assert played["absent"]["wait"] == 60000, "a bridge without the route is asked rarely"
    assert played["down"]["wait"] == 3000 and played["down_hidden"]["wait"] == 15000
    for kept in ("absent", "down", "down_hidden", "error"):
        assert (
            played[kept]["count"] in (0, 4) and played[kept]["shots"] == played["empty" if kept == "error" else "first"]["shots"]
        )


def test_a_press_enlarges_one_picture_and_the_other_face_puts_it_away(played):
    assert played["opened"]["open"] is True and played["opened"]["src"] == FILE + B and played["opened"]["alt"] == "#2"
    assert played["opened"]["caption"].startswith("#2 · [Image #2] in the prompt")
    assert played["pressed_picture"] is True, "a press on the picture keeps it"
    assert played["pressed_backdrop"] == {"open": False, "src": None}, "closing lets the bytes go"
    assert played["other_face"] == {"hidden": True, "open": False}
    assert played["back"] is False


def test_a_session_with_no_pictures_keeps_the_strip_out_of_the_page(played):
    empty = played["empty"]
    assert (empty["hidden"], empty["count"], empty["head"], empty["shots"]) == (True, 0, None, [])
    assert empty["changes"] == 2, "the rack hears that the pictures went"


def test_the_page_carries_the_strip_inside_its_one_nonced_script():
    page = build_page("vc-1", "n")
    assert '<section id="vc-images" hidden aria-label="Prompt images"></section>' in page
    assert page.index('id="vc-images"') < page.index('id="vc-canvas"'), "above the canvas, where a prompt's reader looks"
    assert page.count("<script") == 1 and "function create_image_strip(" in page
    assert page.index("function create_image_strip(") < page.index("create_image_strip(document.getElementById('vc-images')")
    policy = content_security_policy("n")
    assert "img-src 'self' data:" in policy and "connect-src 'self'" in policy, "the bridge's own origin, and no other"


def test_a_prompts_pictures_count_as_content_so_the_rack_does_not_fold_the_pane():
    kit = (ASSETS / "kit.js").read_text()
    assert "(data.view !== 'skills' && images.count() > 0)" in kit
    assert "images.set_shown(data.view !== 'skills');" in kit
    start = kit.index("if (parent_origin) {\n        poll();")
    assert "images.start();" in kit[start : start + 80], "a page framed by a stranger never asks the bridge"
