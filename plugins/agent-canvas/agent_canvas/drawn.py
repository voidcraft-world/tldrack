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

── WHAT IS KNOWN WITH NO PAGE ──────────────────────────────────────────────
A worker draws as its turn ends, in a session nobody is looking at, so no page
reports and the hook has nothing to wait for. One failure needs no parser to
see: an inline edge label holding its link's own character (`edge_labels.py`
mirrors the lexer's rules and owns why). `known_undrawn` finds it when the
file is read, the check prints it on that write as the same `mermaid` issue,
and it says what to write instead, which the parser's message never does. A
page's report replaces it: the page is the judge, and a failure it confirms
keeps the advice under its message.

── WHAT A REPORT MAY SAY ───────────────────────────────────────────────────
The message is printed to an agent, so it is the canvas page's alone to send
(`plugin.py` narrows the route like `/reply`) and is cut to a few short lines.
"""

from __future__ import annotations

from agent_canvas.doc import Issue, Path_, typed_blocks
from agent_canvas.edge_labels import refused_edge_label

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
    return [path for path, _ in typed_blocks(doc, "mermaid")]


def diagram_path(paths: list[Path_] | None, count: object, index: int) -> Path_:
    """Where diagram `index` of `count` is: its block's path, or its number when no path can be claimed."""
    if paths is not None and count == len(paths) and index < len(paths):
        return paths[index]
    return (f"diagram {index + 1}",)


def known_undrawn(doc: dict | None, cut: bool) -> list[Issue]:
    """The diagrams of a typed doc that cannot parse, as far as no page is needed to tell."""
    if doc is None:
        return []
    sources = [block.get("source") for _, block in typed_blocks(doc, "mermaid")]
    paths = diagram_paths("doc", doc, cut)
    issues = []
    for index, source in enumerate(sources):
        refused = refused_edge_label(source) if isinstance(source, str) else None
        if refused is not None:
            issues.append(Issue(diagram_path(paths, len(sources), index), UNDRAWN_CODE, refused.message()))
    return issues


def with_known(reported: list[Issue] | None, known: list[Issue]) -> list[Issue]:
    """What the check says of a revision's diagrams: the page's report when it sent one,
    each failure it shares with `known` carrying that advice; else what is known alone."""
    if reported is None:
        return list(known)
    advice = {issue.path: issue.message for issue in known}
    return [
        Issue(issue.path, issue.code, f"{issue.message}\n{advice[issue.path]}") if issue.path in advice else issue
        for issue in reported
    ]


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
        issues.append(Issue(diagram_path(paths, body.get("diagrams"), index), UNDRAWN_CODE, message))
    return issues
