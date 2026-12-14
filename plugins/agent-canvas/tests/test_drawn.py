"""A diagram the page could not draw: the report, the hook's wait, and what the agent reads."""

from __future__ import annotations

import threading
import time

import pytest
from conftest import IDLE_PANE, Clock, write_canvas, write_doc
from test_plugin import FakeContext, post_check

from agent_canvas.desk import CanvasDesk
from agent_canvas.drawn import MESSAGE_CHARS, MESSAGE_LINES, SHOWING_SECONDS, clean_message
from agent_canvas.plugin import AgentCanvasPlugin

KEY = "7-1760000000"
PAGE = {"origin": "http://127.0.0.1:7682", "host": "127.0.0.1:7682"}
GOOD = {"type": "mermaid", "source": "flowchart TD; a-->b"}
# A failure only a page can find: the grammar's, not the lexer's (`edge_labels.py`).
BAD = {"type": "mermaid", "source": "flowchart LR\n  a -->|one (two)| b"}
PARSER = "Parse error on line 2:\n...hart LR  a -->|one (two)| b\n----------------------^"
# One the check knows with no page, and what Mermaid says of it.
KNOWN = {"type": "mermaid", "source": "flowchart LR\n  a -- one --two --> b"}
KNOWN_PARSER = "Lexical error on line 2. Unrecognized text.\n...chart LR  a -- one --two --> b\n----------------------^"
ADVICE = (
    "line 2: the edge label 'one --two' holds '--', which Mermaid cannot read in an unquoted dash label. "
    'Write it in pipes: -->|"one --two"|'
)


@pytest.fixture()
def desk(canvas_root, tmux, host):
    tmux.keys["vc-1"] = KEY
    tmux.panes["vc-1"] = IDLE_PANE
    host.rows["vc-1"] = {"state": "free"}
    return CanvasDesk(host, tmux=tmux, clock=Clock())


@pytest.fixture()
def plugin(tmp_path, desk):
    return AgentCanvasPlugin(FakeContext(tmp_path), desk=desk, start_watcher=False)


def report(desk, failed, *, diagrams=2, rev=None):
    rev = rev or desk.fragment_view("vc-1")["rev"]
    return desk.report_drawn("vc-1", {"rev": rev, "diagrams": diagrams, "failed": failed})


def test_a_report_names_the_block_and_fails_the_check(canvas_root, desk):
    write_doc(canvas_root, KEY, {"type": "card", "blocks": [GOOD]}, BAD)
    assert desk.check_view(KEY)["ok"] is True
    assert report(desk, [{"index": 1, "message": PARSER}]) == (200, {"recorded": 1})
    view = desk.check_view(KEY)
    assert view["ok"] is False and view["drawn"] is True
    assert view["errors"] == [{"path": "blocks[1]", "code": "mermaid", "message": PARSER}]


def test_a_clean_report_keeps_the_check_clean(canvas_root, desk):
    write_doc(canvas_root, KEY, GOOD, GOOD)
    assert report(desk, []) == (200, {"recorded": 0})
    assert desk.check_view(KEY)["ok"] is True


def test_a_report_dies_with_its_revision(canvas_root, desk):
    write_doc(canvas_root, KEY, GOOD, BAD, mtime=1_760_000_000)
    old = desk.fragment_view("vc-1")["rev"]
    report(desk, [{"index": 1, "message": PARSER}])
    write_doc(canvas_root, KEY, GOOD, GOOD, mtime=1_760_000_100)
    assert desk.check_view(KEY)["ok"] is True
    assert report(desk, [{"index": 1, "message": PARSER}], rev=old)[0] == 409
    assert desk.check_view(KEY)["ok"] is True


def test_a_count_names_the_diagram_when_no_path_can(canvas_root, desk):
    # A cut block shifts every index after it, so the pruned doc's paths are not the file's.
    write_doc(canvas_root, KEY, {"type": "chart"}, BAD)
    report(desk, [{"index": 0, "message": PARSER}], diagrams=1)
    assert [error["path"] for error in desk.check_view(KEY)["errors"]] == ["blocks[0]", "diagram 1"]
    write_canvas(canvas_root, KEY, '<pre class="mermaid">nope</pre>')
    canvas_root.joinpath(f"{KEY}.json").unlink()
    report(desk, [{"index": 0, "message": "No diagram type detected"}], diagrams=1)
    assert desk.check_view(KEY)["errors"][0]["path"] == "diagram 1"
    # A page whose count disagrees with the doc drew something else: no path is claimed.
    write_doc(canvas_root, KEY, GOOD, BAD)
    report(desk, [{"index": 1, "message": PARSER}], diagrams=5)
    assert desk.check_view(KEY)["errors"][0]["path"] == "diagram 2"


@pytest.mark.parametrize(
    "failed",
    [
        None,
        "x",
        [{"index": 0}],
        [{"index": -1, "message": "m"}],
        [{"index": True, "message": "m"}],
        [{"index": 0, "message": "  \n "}],
        ["x"],
        [{"index": 0, "message": "m"}] * 33,
    ],
)
def test_a_malformed_report_is_refused(canvas_root, desk, failed):
    write_doc(canvas_root, KEY, GOOD, BAD)
    assert report(desk, failed)[0] == 400
    assert desk.check_view(KEY)["ok"] is True


def test_a_report_needs_its_revision_and_a_live_session(canvas_root, desk):
    write_doc(canvas_root, KEY, BAD)
    assert desk.report_drawn("vc-1", {"diagrams": 1, "failed": []})[0] == 400
    assert desk.report_drawn("vc-9", {"rev": "1", "diagrams": 1, "failed": []})[0] == 410


def test_a_message_is_cut_to_a_few_printable_lines():
    assert clean_message("a\x1b[31m\n\n b\x00 \n") == "a[31m\n b"
    assert clean_message("\n".join(str(n) for n in range(40))).count("\n") == MESSAGE_LINES - 1
    assert len(clean_message("x" * 5000)) == MESSAGE_CHARS
    assert clean_message(7) is None and clean_message(" \n") is None


def test_the_check_waits_for_a_showing_page(canvas_root, desk):
    write_doc(canvas_root, KEY, BAD)
    rev = desk.fragment_view("vc-1", showing=True)["rev"]
    page = threading.Timer(
        0.05, lambda: desk.report_drawn("vc-1", {"rev": rev, "diagrams": 1, "failed": [{"index": 0, "message": PARSER}]})
    )
    page.start()
    view = desk.check_view(KEY, wait=5.0, telling=True)
    page.join()
    assert view["errors"] == [{"path": "blocks[0]", "code": "mermaid", "message": PARSER}]
    assert desk.fragment_view("vc-1")["undrawn_told"] is True


def test_the_check_never_waits_with_nobody_to_report(canvas_root, desk):
    def timed(**kwargs):
        started = time.monotonic()
        view = desk.check_view(KEY, wait=5.0, **kwargs)
        return view, time.monotonic() - started

    # No page has this canvas on screen.
    write_doc(canvas_root, KEY, BAD)
    desk.fragment_view("vc-1")
    view, took = timed()
    assert view["ok"] is True and took < 1.0
    # A page is showing, and the canvas has nothing to parse.
    write_doc(canvas_root, KEY, {"type": "text", "text": "hi"})
    desk.fragment_view("vc-1", showing=True)
    assert timed()[1] < 1.0
    # The page that was showing has gone.
    write_doc(canvas_root, KEY, BAD)
    desk.fragment_view("vc-1", showing=True)
    desk._clock.now += SHOWING_SECONDS + 1
    assert timed()[1] < 1.0


def test_a_showing_page_that_never_reports_costs_the_wait_and_no_more(canvas_root, desk):
    write_doc(canvas_root, KEY, BAD)
    desk.fragment_view("vc-1", showing=True)
    started = time.monotonic()
    assert desk.check_view(KEY, wait=0.1)["ok"] is True
    assert 0.1 <= time.monotonic() - started < 1.0


def test_told_is_only_what_the_hook_printed(canvas_root, desk):
    write_doc(canvas_root, KEY, BAD)
    report(desk, [{"index": 0, "message": PARSER}], diagrams=1)
    desk.check_view(KEY)
    assert desk.fragment_view("vc-1")["undrawn_told"] is False
    desk.check_view(KEY, telling=True)
    assert desk.fragment_view("vc-1")["undrawn_told"] is True


def test_draw_reports_come_from_the_canvas_page_only(plugin, canvas_root):
    write_doc(canvas_root, KEY, BAD)
    rev = plugin.handle_get("/frag", {"session": ["vc-1"]})[1]["rev"]
    body = {"session": "vc-1", "rev": rev, "diagrams": 1, "failed": [{"index": 0, "message": PARSER}]}
    for headers in ({"origin": "http://localhost:5173", "host": "127.0.0.1:7682"}, {"sec-fetch-site": "cross-site"}):
        assert plugin.handle_request("POST", "/drawn", {}, body, headers)[0] == 403
    assert plugin.handle_request("POST", "/drawn", {}, body, PAGE) == (200, {"recorded": 1})
    assert plugin.handle_request("POST", "/drawn", {}, {**body, "session": "a b"}, PAGE)[0] == 400
    assert "/plugin/agent-canvas/drawn" in plugin.routes()


def test_the_hook_prints_the_parser_message_under_its_block(plugin, canvas_root):
    write_doc(canvas_root, KEY, GOOD, BAD)
    rev = plugin.handle_get("/frag", {"session": ["vc-1"], "showing": ["1"]})[1]["rev"]
    body = {"session": "vc-1", "rev": rev, "diagrams": 2, "failed": [{"index": 1, "message": PARSER}]}
    plugin.handle_request("POST", "/drawn", {}, body, PAGE)
    text = post_check(plugin, str(canvas_root / f"{KEY}.json"))[1].decode()
    assert "1 issue in" in text and "Mermaid cannot parse" in text and "were cut" not in text
    assert "  blocks[1]  mermaid: Parse error on line 2:\n      ...hart LR  a -->|one (two)| b\n" in text
    assert plugin.handle_get("/frag", {"session": ["vc-1"]})[1]["undrawn_told"] is True


def test_the_hook_says_both_when_a_block_was_cut_and_a_diagram_failed(plugin, canvas_root):
    write_doc(canvas_root, KEY, {"type": "chart"}, BAD)
    rev = plugin.handle_get("/frag", {"session": ["vc-1"]})[1]["rev"]
    body = {"session": "vc-1", "rev": rev, "diagrams": 1, "failed": [{"index": 0, "message": PARSER}]}
    plugin.handle_request("POST", "/drawn", {}, body, PAGE)
    text = plugin.handle_get("/check", {"key": [KEY], "format": ["text"]})[1].decode()
    assert "2 issues in" in text and "those blocks were cut, the rest was drawn; a `mermaid` issue" in text


# ── what is known with no page (`drawn.py` § WHAT IS KNOWN WITH NO PAGE) ─────


def test_a_refused_edge_label_fails_the_check_with_no_page(canvas_root, desk):
    write_doc(canvas_root, KEY, GOOD, {"type": "card", "blocks": [KNOWN]})
    started = time.monotonic()
    view = desk.check_view(KEY, wait=5.0, telling=True)
    assert time.monotonic() - started < 1.0
    assert view["ok"] is False and view["drawn"] is True
    assert view["errors"] == [{"path": "blocks[1].blocks[0]", "code": "mermaid", "message": ADVICE}]


def test_the_hook_prints_the_advice_on_the_write_itself(plugin, canvas_root):
    path = write_doc(canvas_root, KEY, KNOWN)
    text = post_check(plugin, str(path))[1].decode()
    assert "1 issue in" in text and "Mermaid cannot parse" in text and "were cut" not in text
    assert f"  blocks[0]  mermaid: {ADVICE}\n" in text


def test_a_cut_block_leaves_the_known_failure_a_number(canvas_root, desk):
    write_doc(canvas_root, KEY, {"type": "chart"}, GOOD, KNOWN)
    assert [error["path"] for error in desk.check_view(KEY)["errors"]] == ["blocks[0]", "diagram 2"]


def test_the_page_report_replaces_what_was_known_and_keeps_its_advice(canvas_root, desk):
    write_doc(canvas_root, KEY, KNOWN, BAD)
    report(desk, [{"index": 0, "message": KNOWN_PARSER}, {"index": 1, "message": PARSER}])
    assert desk.check_view(KEY)["errors"] == [
        {"path": "blocks[0]", "code": "mermaid", "message": f"{KNOWN_PARSER}\n{ADVICE}"},
        {"path": "blocks[1]", "code": "mermaid", "message": PARSER},
    ]
    # The page is the judge: a diagram it drew is not a failure, whatever was known.
    report(desk, [], diagrams=2)
    assert desk.check_view(KEY)["ok"] is True


def test_told_covers_only_the_failures_the_hook_printed(canvas_root, desk):
    write_doc(canvas_root, KEY, KNOWN, BAD)
    desk.check_view(KEY, telling=True)
    report(desk, [{"index": 0, "message": KNOWN_PARSER}])
    assert desk.fragment_view("vc-1")["undrawn_told"] is True
    # The page then finds a second failure the agent never read.
    report(desk, [{"index": 0, "message": KNOWN_PARSER}, {"index": 1, "message": PARSER}])
    assert desk.fragment_view("vc-1")["undrawn_told"] is False
    desk.check_view(KEY, telling=True)
    assert desk.fragment_view("vc-1")["undrawn_told"] is True
