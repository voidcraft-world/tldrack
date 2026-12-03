"""What the page could not draw: a Mermaid block whose source is not a diagram.

── WHY THE PAGE REPORTS IT ─────────────────────────────────────────────────
The write check (`doc.py`) knows a block's shape, not whether its `source`
parses. Mermaid's parser needs a browser: under plain node the vendored bundle
stops in its sanitizer at the first node label, and a plugin is stdlib-only, so
the one parser that can answer is the one already in the page. The kit parses
every diagram of a revision and posts what failed (`POST /drawn`); the desk
keeps the answer for that revision.

── HOW THE AGENT HEARS ─────────────────────────────────────────────────────
`hooks/check.sh` runs the moment the file is written, before any page has
polled it. So when a page has this canvas on screen (it says so on each `/frag`
poll), the hook's check WAITS, up to `DRAW_WAIT_SECONDS`, for that page's
report on the new revision, and the agent reads the parse error beside the
schema issues. With no page showing there is nothing to wait for: the report
lands when someone opens the pane, `GET /check` carries it from then on, and
the page shows the error over the diagram's source and says whether the agent
was told.

── WHAT A REPORT MAY SAY ───────────────────────────────────────────────────
The message is printed to an agent, so it is the canvas page's alone to send
(`plugin.py` narrows the route like `/reply`) and is cut to a few short lines.
"""

from __future__ import annotations

from agent_canvas.doc import Issue, Path_, block_paths

#: The issue code of a diagram the page could not draw.
UNDRAWN_CODE = "mermaid"
#: How long the post-write check waits for a showing page to report a new revision.
#: The page polls every second and parses in milliseconds; `hooks/check.sh` allows more.
DRAW_WAIT_SECONDS = 2.5
#: A page that said "showing" this recently is still there to report.
SHOWING_SECONDS = 2.5
#: Mermaid's own message is three lines: what, the source around it, a caret.
MESSAGE_LINES = 6
MESSAGE_CHARS = 600
FAILED_MAX = 32


def clean_message(raw: object) -> str | None:
    """A parser message as an agent may read it: printable, a few lines, bounded."""
    if not isinstance(raw, str):
        return None
    lines = ["".join(char for char in line if char.isprintable()).rstrip() for line in raw.splitlines()]
    text = "\n".join([line for line in lines if line.strip()][:MESSAGE_LINES])[:MESSAGE_CHARS].strip()
    return text or None


def diagram_paths(kind: str, doc: dict | None, cut: bool) -> list[Path_] | None:
    """The path of each diagram, in the order the page draws them. None when only
    a count can name one: a markup canvas, or a doc some blocks were cut from
    (the page drew the pruned doc, whose indexes are not the file's)."""
    if kind != "doc" or doc is None or cut:
        return None
    return block_paths(doc, "mermaid")


def read_report(body: dict, paths: list[Path_] | None) -> list[Issue] | str:
    """The issues in a page's `POST /drawn` body, or why the body is refused."""
    failed = body.get("failed")
    if not isinstance(failed, list) or len(failed) > FAILED_MAX:
        return f"failed must be a list of at most {FAILED_MAX}"
    issues = []
    for entry in failed:
        index = entry.get("index") if isinstance(entry, dict) else None
        message = clean_message(entry.get("message")) if isinstance(entry, dict) else None
        if not isinstance(index, int) or isinstance(index, bool) or index < 0 or message is None:
            return "each failure needs an index and a message"
        if paths is not None and body.get("diagrams") == len(paths) and index < len(paths):
            path: Path_ = paths[index]
        else:
            path = (f"diagram {index + 1}",)
        issues.append(Issue(path, UNDRAWN_CODE, message))
    return issues
