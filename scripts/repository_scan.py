"""Advisory scans of tracked source. Run from the checkout root with Python 3.12+.

Use --history to include recent hotspots and files that change together. Those two describe the
history and are never findings. Use --json for all rows. Exit 1 means findings, 2 means an incomplete scan.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import posixpath
import re
import subprocess
import sys
import warnings
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from urllib.parse import unquote

LINK = re.compile(r"""\]\(\s*(?:<([^>]+)>|((?:[^\s()]|\([^()\s]*\))+))(?:\s+["'][^"']*["'])?\s*\)""")
SOURCE = (".py", ".ts", ".vue", ".mjs", ".js", ".kt", ".swift")
IO = {"read_text", "read_bytes", "write_text", "write_bytes", "urlopen", "check_output", "open"}
#: What the history says of the tree, not a defect in it: shown, never counted as a finding.
CONTEXT = {"hotspot", "co-change"}


def git(*args):
    return os.fsdecode(subprocess.check_output(["git", *args]))


def markdown(text, *, heading=False):
    fence = ""
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.lstrip()
        if fence:
            if stripped.startswith(fence) and not stripped.strip(fence[0]).strip():
                fence = ""
        elif marker := re.match(r"`{3,}|~{3,}", stripped):
            fence = marker[0]
        else:
            yield number, line.replace("`", "") if heading else re.sub(r"(`+).*?\1", "", line)


def anchors(text):
    seen = set()
    for _, line in markdown(text, heading=True):
        if heading := re.match(r"^ {0,3}#{1,6}\s+(.+)", line):
            title = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", heading[1])
            base = re.sub(r"[^\w -]", "", title.lower().strip()).replace(" ", "-")
            slug = base
            i = 0
            while slug in seen:
                i += 1
                slug = f"{base}-{i}"
            seen.add(slug)
        seen.update(re.findall(r"""<(?:a|h[1-6])\s+(?:id|name)=["']([^"']+)""", line))
    return seen


def check_docs(files, findings):
    folders = {str(p) for name in files for p in Path(name).parents}
    docs = {f: Path(f).read_text(encoding="utf-8") for f in files if f.lower().endswith((".md", ".mdx")) and regular(f)}
    headings = {}
    for name, text in sorted(docs.items()):
        for number, line in markdown(text):
            for match in LINK.finditer(line):
                raw = match[1] or match[2]
                if re.match(r"^(?:[\w+.-]+:|//)", raw):
                    continue
                path, _, anchor = raw.partition("#")
                path = unquote(path.partition("?")[0])
                if not path:
                    target = name
                elif path.startswith("/"):
                    target = posixpath.normpath(path[1:])
                else:
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(name), path))
                if target not in files and target not in folders:
                    findings["broken-link"].append((name, number, target))
                elif anchor and target in docs:
                    if target not in headings:
                        headings[target] = anchors(docs[target])
                    if unquote(anchor) not in headings[target]:
                        findings["missing-anchor"].append((name, number, target + "#" + anchor))


def regular(name):
    path = Path(name)
    return path.is_file() and path.resolve() == path.absolute()


def check_python(files, findings):
    used = set()
    private = []
    for name in sorted(files):
        if not name.endswith(".py") or not regular(name):
            continue
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(Path(name).read_bytes(), filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                used.add(node.id)
            elif isinstance(node, ast.Attribute):
                used.add(node.attr)
            elif isinstance(node, ast.alias):
                used.add(node.name)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("_"):
                used.add(node.value)
        if "tests" in Path(name).parts or Path(name).name.startswith("test_"):
            continue
        for fn in tree.body:
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and not fn.decorator_list and re.match(r"^_[^_]", fn.name):
                private.append((name, fn.lineno, fn.name))
        for loop in ast.walk(tree):
            findings["loop-io"].extend((name, line, label) for line, label in repeated_io(loop))
    findings["unused-private"] = [row for row in private if row[2] not in used]
    findings["loop-io"] = sorted(set(findings["loop-io"]))


def repeated_io(loop):
    """I/O a loop over items repeats unchanged on every pass: nothing the loop binds reaches the call.

    One read or write per item is what such a loop is for, so a call that names the item, or anything
    assigned inside the loop, is not reported. Nor is a call under an `if` that tests the item: the loop
    is choosing which items get it. A `while`, and a `for` that binds no name (a fixed number of tries),
    wait on something that changes between passes: repeating the call is their point."""
    if not isinstance(loop, (ast.For, ast.AsyncFor)):
        return
    if not any(isinstance(node, ast.Name) and node.id != "_" for node in ast.walk(loop.target)):
        return
    bound = {node.id for node in ast.walk(loop) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
    bound.update(node.arg for node in ast.walk(loop) if isinstance(node, ast.arg))

    def uses_item(node):
        return any(isinstance(part, ast.Name) and part.id in bound for part in ast.walk(node))

    def visit(node, chosen):
        if isinstance(node, ast.Call) and not chosen and not uses_item(node):
            func = node.func
            label = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if label in IO:
                yield node.lineno, label
        picks = isinstance(node, (ast.If, ast.IfExp)) and uses_item(node.test)
        for child in ast.iter_child_nodes(node):
            yield from visit(child, chosen or (picks and child is not node.test))

    for statement in loop.body:
        yield from visit(statement, False)


def history(files, findings):
    # Ignore bulk changes and merges. A pair is useful even across a language or process boundary.
    counts = Counter()
    pairs = Counter()
    commits = git("log", "-500", "--no-merges", "--format=%x00%H", "--name-only", "-z", "--no-renames")
    for commit in commits.split("\0\0"):
        paths = commit.lstrip("\0").split("\0")[1:]
        paths = [p.lstrip("\n") for p in paths if p]
        if len(paths) > 15:
            continue
        source = sorted({p for p in paths if p in files and p.endswith(SOURCE)})
        counts.update(source)
        pairs.update(combinations(source, 2))
    findings["hotspot"] = [(name, n) for name, n in counts.most_common() if n >= 10]
    findings["co-change"] = []
    for (a, b), n in pairs.most_common():
        smaller = min(counts[a], counts[b])
        if n >= 4 and 2 * n >= smaller:
            findings["co-change"].append((a, b, n, smaller))


LABELS = {
    "broken-link": ("Broken links", "Target"),
    "missing-anchor": ("Missing headings", "Anchor"),
    "unused-private": ("Unused private functions", "Function"),
    "loop-io": ("Repeated I/O in loops", "Operation"),
    "hotspot": ("Frequently edited files", "Edits"),
    "co-change": ("Files edited together", "Shared edits"),
}


def show_findings(report, findings, strict, details):
    from scan_tables import ACCENT, BAD, GOOD, WARN, badge, cell

    rows = []
    for kind, (label, _) in LABELS.items():
        if kind not in findings:
            continue
        items = findings[kind]
        gate = strict and kind == "broken-link"
        status = "INFO" if kind in CONTEXT else "PASS" if not items else "FAIL" if gate else "REPORT"
        sample = "—"
        if items:
            first = items[0]
            if kind == "co-change":
                sample = f"{Path(first[0]).name} + {Path(first[1]).name}"
            elif kind == "hotspot":
                sample = f"{Path(first[0]).name} ({first[1]} edits)"
            else:
                sample = f"{report.path(first[0], max(22, report.width - 55))}:{first[1]}"
        tone = "" if kind in CONTEXT else (BAD if gate else WARN) if items else GOOD
        row = (badge(status), label, cell(len(items), tone))
        rows.append(row if report.narrow else (*row, sample))
    title = "Source and history" if "hotspot" in findings else "Source checks"
    if strict:
        title += "  ·  Broken links block"
    else:
        title += "  ·  Advisory"
    headings = ("Result", "Check", "Count")
    report.table(title, headings if report.narrow else (*headings, "Example"), rows, right=(2,))
    for kind, (label, detail) in LABELS.items():
        items = findings.get(kind, [])
        gate = strict and kind == "broken-link"
        if not items or not (details or gate):
            continue
        if kind == "co-change":
            headings = ("File", "Often edited with", detail)
            rows = [(a, b, f"{n} / {total}") for a, b, n, total in items]
        elif kind == "hotspot":
            headings = ("File", detail)
            rows = items
        else:
            headings = ("Location", detail)
            rows = [(f"{name}:{number}", value) for name, number, value in items]
        title = f"{label}  ·  {len(items)}"
        report.table(
            title,
            headings,
            rows,
            right=(len(headings) - 1,) if kind in CONTEXT else (),
            style=BAD if gate else ACCENT if kind in CONTEXT else WARN,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--strict-links", action="store_true", help="exit 3 for a missing local link target")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--details", action="store_true", help="show every finding in the tables")
    args = parser.parse_args()
    findings = defaultdict(list, {"broken-link": [], "missing-anchor": []})
    files = set(git("ls-files", "-z").split("\0")) - {""}
    files.difference_update(git("ls-files", "--deleted", "-z").split("\0"))
    if not files:
        raise ValueError("no tracked files")

    def collect():
        check_docs(files, findings)
        check_python(files, findings)
        if args.history:
            history(files, findings)

    if args.json:
        collect()
        print(json.dumps(findings, sort_keys=True))
    else:
        from scan_tables import Report

        report = Report()
        with report.busy("Reading tracked files and recent changes…"):
            collect()
        report.title(f"Repository scan  ·  {Path.cwd().name}  ·  {len(files):,} tracked files")
        show_findings(report, findings, args.strict_links, args.details)
        if not args.details and any(findings.values()):
            report.line("Use --details for every location and target, or --json for structured data.")
    if args.strict_links and findings["broken-link"]:
        return 3
    return int(any(rows for kind, rows in findings.items() if kind not in CONTEXT))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # An unexpected crash must never share the advisory exit code.
        print(f"Scan incomplete ({type(exc).__name__}): {getattr(exc, 'filename', None)!r}", file=sys.stderr)
        sys.exit(2)
