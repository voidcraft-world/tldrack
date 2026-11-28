"""The page a plan file is: the renderer every plan carries, and how it is stamped in.

A plan file is self-contained, so it opens from disk, from a pull request's raw view or from the rack
with no server behind it. The renderer (`renderer.css`, `renderer.js` beside this file) is therefore
COPIED into each plan, between marker comments, and `stamp` replaces exactly what is between them.
That is what makes the look a standard instead of a habit: every plan is drawn by the same code, and
`tldrack plan draw` brings an old plan up to the current renderer without touching its data or its
own prose.

`stamp` also adopts a page that has only the JSON block: a missing style block goes into the head,
a missing root and script go after the block. So an author may write the block alone and run `draw`.

The renderer draws from the block only and builds nodes, never HTML (`renderer.js` owns why). What a
plan is: owned by `plan_doc.py` — see the note there.
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from functools import cache
from pathlib import Path

from tldrack import plan_doc

STYLE_OPEN, STYLE_CLOSE = "<!-- tldrack-plan:style -->", "<!-- /tldrack-plan:style -->"
SCRIPT_OPEN, SCRIPT_CLOSE = "<!-- tldrack-plan:script -->", "<!-- /tldrack-plan:script -->"
ROOT = '<main id="tldrack-plan-root"></main>'
_ROOT = re.compile(r'<main\s+id="tldrack-plan-root"\s*>')
_TITLE = re.compile(r"<title>.*?</title>", re.DOTALL | re.IGNORECASE)
_HERE = Path(__file__).resolve().parent

HOW_TO = """<!--
  A tldrack plan. The JSON block below IS the plan: phases, steps, what each step follows, the model
  it wants and its state. Everything on the page is drawn from it.
  Change it with `tldrack plan` (claim, done, drop, draw), which locks the file and tells the rack.
  The format: `tldrack plan guide`. Your own prose goes anywhere outside the marked blocks.
-->"""


@cache
def _asset(name: str) -> str:
    return (_HERE / name).read_text(encoding="utf-8").strip()


def style_block() -> str:
    return f"{STYLE_OPEN}\n<style>\n{_asset('renderer.css')}\n</style>\n{STYLE_CLOSE}"


def script_block() -> str:
    return f"{SCRIPT_OPEN}\n<script>\n{_asset('renderer.js')}\n</script>\n{SCRIPT_CLOSE}"


def _between(page: str, opening: str, closing: str, block: str) -> str | None:
    """`page` with the marked span replaced by `block`, or None when the markers are not both there, once, in order."""
    start, end = page.find(opening), page.find(closing)
    if start < 0 or end < start or page.count(opening) != 1 or page.count(closing) != 1:
        return None
    return page[:start] + block + page[end + len(closing) :]


def _title_tag(plan: Mapping) -> str:
    return f"<title>{html.escape(str(plan.get('title') or 'Plan'))} · plan</title>"


def stamp(page: str, plan: Mapping) -> str:
    """`page` carrying the current renderer and the plan's title (module note). The block and every byte of
    the author's own markup stay as they are."""
    plan_doc.read_island(page)  # exactly one block, or a sentence
    styled = _between(page, STYLE_OPEN, STYLE_CLOSE, style_block())
    if styled is None:
        head_end = page.lower().find("</head>")
        at = max(head_end, 0)
        styled = page[:at] + style_block() + "\n" + page[at:]
    scripted = _between(styled, SCRIPT_OPEN, SCRIPT_CLOSE, script_block())
    if scripted is None:
        # After the block, so the root exists and the block is parsed before the script runs.
        block_end = styled.find(plan_doc.ISLAND_CLOSE, styled.find(plan_doc.ISLAND_OPEN)) + len(plan_doc.ISLAND_CLOSE)
        body_end = styled.lower().rfind("</body>")
        at = body_end if body_end >= block_end else len(styled)
        scripted = styled[:at] + script_block() + "\n" + styled[at:]
    if not _ROOT.search(scripted):
        block_end = scripted.find(plan_doc.ISLAND_CLOSE, scripted.find(plan_doc.ISLAND_OPEN)) + len(plan_doc.ISLAND_CLOSE)
        scripted = scripted[:block_end] + "\n" + ROOT + scripted[block_end:]
    title = _title_tag(plan)
    return _TITLE.sub(lambda _match: title, scripted, count=1) if _TITLE.search(scripted) else scripted


def new_page(plan: Mapping) -> str:
    """A whole plan file for `plan`: what `tldrack plan new` and `import` write."""
    return "\n".join(
        [
            "<!doctype html>",
            '<html lang="en">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            _title_tag(plan),
            style_block(),
            "</head>",
            "<body>",
            HOW_TO,
            plan_doc.ISLAND_OPEN,
            plan_doc.dumps(plan),
            plan_doc.ISLAND_CLOSE,
            ROOT,
            script_block(),
            "</body>",
            "</html>",
            "",
        ]
    )
