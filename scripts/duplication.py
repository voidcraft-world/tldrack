"""Report repeated blocks, diagnostic messages and explanatory comments.

Run after npm ci. Only the block detector needs Node. The message scan looks
within files, the comment scan across files. Both honor dupe-ok comments.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import io
import json
import os
import re
import subprocess
import tempfile
import tokenize
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

_EXCLUDED_DIR_PARTS = frozenset(
    {"node_modules", "venv", "__pycache__", "dist", "build", "sandbox", "docs", "coverage", "vendor", "output"}
)
_TEST_DIR_PARTS = frozenset({"tests", "test", "__tests__", "e2e"})
_PY_SUFFIXES = frozenset({".py"})
_JS_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue"})
_PROSE_EXTRA_SUFFIXES = frozenset({".swift", ".kt"})
_MIN_SIGNAL_LEN = 12
_RICH_TAG_RE = re.compile(r"\[/?[a-z][a-z0-9 _#]*\]")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


# Strip terminal styling before applying the minimum message length.
def _signal_text(literal: str) -> str:
    text = _RICH_TAG_RE.sub("", _ANSI_RE.sub("", literal))
    text = text.replace("{}", " ")

    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


_LOG_ATTRS = frozenset(
    {
        "log",
        "warn",
        "warning",
        "error",
        "info",
        "debug",
        "trace",
        "critical",
        "exception",
        "fatal",
        "success",
        "print",
    }
)
_LOG_NAMES = frozenset({"print", "warn", "error", "info", "debug"})
_RAISE_NAMES = frozenset(
    {
        "Error",
        "TypeError",
        "RangeError",
        "ValueError",
        "RuntimeError",
        "KeyError",
        "IndexError",
        "AttributeError",
        "NotImplementedError",
        "Exception",
        "AssertionError",
        "DeployError",
        "PermissionError",
        "OSError",
        "LookupError",
    }
)


def _is_excluded_dir(name: str, *, include_tests: bool) -> bool:
    if name.startswith(".") and name != ".":
        return True
    if name in _EXCLUDED_DIR_PARTS:
        return True
    return not include_tests and name in _TEST_DIR_PARTS


def _is_excluded_file(name: str, *, include_tests: bool) -> bool:
    if include_tests:
        return False
    if name.startswith("test_") or ".test." in name or ".spec." in name:
        return True
    return name.endswith("_test.py")


def iter_source_files(
    project_root: Path,
    *,
    include_tests: bool = False,
    extra_suffixes: frozenset[str] = frozenset(),
) -> Iterator[Path]:
    suffixes = _PY_SUFFIXES | _JS_SUFFIXES | extra_suffixes
    for dirpath, dirnames, filenames in os.walk(project_root):
        base = Path(dirpath)

        dirnames[:] = sorted(d for d in dirnames if not _is_excluded_dir(d, include_tests=include_tests))
        for filename in sorted(filenames):
            if Path(filename).suffix not in suffixes:
                continue
            if (
                (base / filename).is_symlink()
                or ".generated." in filename
                or _is_excluded_file(filename, include_tests=include_tests)
            ):
                continue
            yield base / filename


@dataclass(frozen=True)
class DuplicateLiteral:
    path: str
    literal: str
    lines: tuple[int, ...]

    @property
    def gap(self) -> int:
        return self.lines[1] - self.lines[0]


def _py_callee_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _fstring_template(node: ast.JoinedStr) -> str | None:
    out: list[str] = []
    for part in node.values:
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            out.append(part.value)
        else:
            out.append("{}")
    rendered = "".join(out)
    return rendered if rendered.strip("{} ") else None


_DUPE_OK_MARKER = "dupe-ok"


def python_dupe_ok_lines(source: str) -> set[int]:
    lines: set[int] = set()
    start: int | None = None
    marked = False
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for tok in tokens:
            if tok.type in (tokenize.NEWLINE, tokenize.ENDMARKER):
                if marked and start is not None:
                    lines.update(range(start, tok.end[0] + 1))
                start, marked = None, False
            elif tok.type == tokenize.COMMENT:
                if _DUPE_OK_MARKER in tok.string:
                    if start is None:
                        lines.add(tok.start[0])
                    else:
                        marked = True
            elif tok.type not in (tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING) and start is None:
                start = tok.start[0]
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return lines
    return lines


def extract_python_literals(source: str) -> list[tuple[str, int]]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _py_callee_name(node.func)
        if name is None:
            continue
        if name not in _LOG_ATTRS and name not in _LOG_NAMES and name not in _RAISE_NAMES:
            continue
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                found.append((arg.value, arg.lineno))
                break
            if isinstance(arg, ast.JoinedStr):
                rendered = _fstring_template(arg)
                if rendered:
                    found.append((rendered, arg.lineno))
                break

            break
    return found


@dataclass
class _Tok:
    kind: str
    value: str
    line: int


_JSCPD_IGNORE_MARKER = "jscpd:ignore-start"
_UNTIL_RE = re.compile(r"\buntil[:\s]\s*(\d{4}-\d{2}-\d{2})\b")


@dataclass(frozen=True)
class ExpiredMarker:
    path: str
    line: int
    kind: str
    until: str


@dataclass(frozen=True)
class AcceptLedger:
    jscpd_regions: int
    dated: int
    expired: list[ExpiredMarker]


def marker_expiry(text: str) -> date | None:
    match = _UNTIL_RE.search(text)
    if match is None:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


# A dated exception expires after its last allowed day. Undated regions remain visible in the summary.
def scan_accept_markers(project_root: Path, *, today: date | None = None) -> AcceptLedger:
    today = today or date.today()
    regions = 0
    dated = 0
    expired: list[ExpiredMarker] = []
    for path in iter_source_files(project_root, extra_suffixes=_PROSE_EXTRA_SUFFIXES):
        source = path.read_text(encoding="utf-8", errors="ignore")
        if _DUPE_OK_MARKER not in source and _JSCPD_IGNORE_MARKER not in source:
            continue
        rel = path.relative_to(project_root).as_posix()
        for number, text in enumerate(source.splitlines(), start=1):
            if text.strip().lstrip("/*#<!- ").startswith(_JSCPD_IGNORE_MARKER):
                kind = "jscpd:ignore"
                regions += 1
            elif _DUPE_OK_MARKER in text:
                kind = "dupe-ok"
            else:
                continue
            until = marker_expiry(text)
            if until is None:
                continue
            dated += 1
            if until < today:
                expired.append(ExpiredMarker(rel, number, kind, until.isoformat()))
    return AcceptLedger(jscpd_regions=regions, dated=dated, expired=expired)


# Read literals and calls without counting commented code or template expressions as messages.
def _lex_js(source: str, *, dupe_ok_lines: set[int] | None = None) -> list[_Tok]:
    toks: list[_Tok] = []
    i, line, n = 0, 1, len(source)
    while i < n:
        ch = source[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch in " \t\r":
            i += 1
            continue
        if source.startswith("//", i):
            j = source.find("\n", i)
            end = n if j == -1 else j
            if dupe_ok_lines is not None and _DUPE_OK_MARKER in source[i:end]:
                dupe_ok_lines.add(line)
            i = end
            continue
        if source.startswith("/*", i):
            j = source.find("*/", i + 2)
            end = n if j == -1 else j + 2
            if dupe_ok_lines is not None and _DUPE_OK_MARKER in source[i:end]:
                for offset in range(source.count("\n", i, end) + 1):
                    dupe_ok_lines.add(line + offset)
            line += source.count("\n", i, end)
            i = end
            continue
        if ch in "\"'`":
            quote, start_line = ch, line
            i += 1
            buf: list[str] = []
            while i < n:
                c = source[i]
                if c == "\\":
                    buf.append(source[i : i + 2])
                    i += 2
                    continue
                if c == quote:
                    i += 1
                    break
                if quote == "`" and source.startswith("${", i):
                    depth, i = 1, i + 2
                    while i < n and depth:
                        if source[i] == "{":
                            depth += 1
                        elif source[i] == "}":
                            depth -= 1
                        elif source[i] == "\n":
                            line += 1
                        i += 1
                    buf.append("{}")
                    continue
                if c == "\n":
                    line += 1
                buf.append(c)
                i += 1
            toks.append(_Tok("str", "".join(buf), start_line))
            continue
        if ch.isalpha() or ch in "_$":
            j = i
            while j < n and (source[j].isalnum() or source[j] in "_$"):
                j += 1
            toks.append(_Tok("id", source[i:j], line))
            i = j
            continue
        if ch.isdigit():
            j = i
            while j < n and (source[j].isalnum() or source[j] == "."):
                j += 1
            i = j
            continue
        toks.append(_Tok("punct", ch, line))
        i += 1
    return toks


def _vue_script_blocks(source: str) -> list[tuple[str, int]]:
    blocks: list[tuple[str, int]] = []
    idx = 0
    lowered = source.lower()
    while True:
        start = lowered.find("<script", idx)
        if start == -1:
            return blocks
        open_end = lowered.find(">", start)
        if open_end == -1:
            return blocks
        close = lowered.find("</script>", open_end)
        if close == -1:
            return blocks
        body = source[open_end + 1 : close]
        blocks.append((body, source.count("\n", 0, open_end + 1) + 1))
        idx = close + len("</script>")


def extract_js_literals(
    source: str,
    *,
    is_vue: bool = False,
    dupe_ok_lines: set[int] | None = None,
) -> list[tuple[str, int]]:
    segments = _vue_script_blocks(source) if is_vue else [(source, 1)]
    found: list[tuple[str, int]] = []

    for body, line_offset in segments:
        segment_ok: set[int] | None = set() if dupe_ok_lines is not None else None
        toks = _lex_js(body, dupe_ok_lines=segment_ok)
        if dupe_ok_lines is not None and segment_ok:
            dupe_ok_lines.update(ln + line_offset - 1 for ln in segment_ok)
        for idx, tok in enumerate(toks):
            if tok.kind != "str":
                continue

            if idx == 0 or not (toks[idx - 1].kind == "punct" and toks[idx - 1].value == "("):
                continue
            callee = _js_callee_before(toks, idx - 1)
            if callee is None:
                continue
            found.append((tok.value, tok.line + line_offset - 1))
    return found


def _js_callee_before(toks: Sequence[_Tok], paren_idx: int) -> str | None:
    if paren_idx == 0:
        return None
    prev = toks[paren_idx - 1]
    if prev.kind != "id":
        return None
    name = prev.value

    is_member = paren_idx >= 3 and toks[paren_idx - 2].kind == "punct" and toks[paren_idx - 2].value == "."
    if is_member and name in _LOG_ATTRS:
        return name
    if not is_member and name in _LOG_NAMES:
        return name

    if name in _RAISE_NAMES:
        if paren_idx >= 2 and toks[paren_idx - 2].kind == "id" and toks[paren_idx - 2].value == "new":
            return name
    return None


@dataclass(frozen=True)
class LiteralScan:
    findings: list[DuplicateLiteral]
    accepted: int


def find_duplicate_literals(
    project_root: Path,
    *,
    include_tests: bool = False,
) -> LiteralScan:
    results: list[DuplicateLiteral] = []
    accepted = 0
    for path in iter_source_files(project_root, include_tests=include_tests):
        source = path.read_text(encoding="utf-8", errors="ignore")

        ok_lines: set[int] = set()
        if path.suffix in _PY_SUFFIXES:
            pairs = extract_python_literals(source)
            ok_lines = python_dupe_ok_lines(source)
        else:
            pairs = extract_js_literals(
                source,
                is_vue=path.suffix == ".vue",
                dupe_ok_lines=ok_lines,
            )

        by_literal: dict[str, list[int]] = {}
        for literal, line in pairs:
            if len(_signal_text(literal)) < _MIN_SIGNAL_LEN:
                continue
            if line in ok_lines:
                accepted += 1
                continue
            by_literal.setdefault(literal, []).append(line)

        rel = path.relative_to(project_root).as_posix()
        for literal, lines in by_literal.items():
            unique = sorted(set(lines))
            if len(unique) > 1:
                results.append(DuplicateLiteral(rel, literal, tuple(unique)))

    results.sort(key=lambda d: (d.gap, d.path))
    return LiteralScan(findings=results, accepted=accepted)


@dataclass(frozen=True)
class CloneGroup:
    tokens: int
    lines: int
    fmt: str
    locations: tuple[str, ...]


# jscpd emits pairs. A block shared by several files belongs in a single group.
def _group_clones(duplicates: Iterable[dict]) -> list[CloneGroup]:
    grouped: dict[str, dict] = {}
    for dup in duplicates:
        fragment = (dup.get("fragment") or "").strip()
        first, second = dup.get("firstFile") or {}, dup.get("secondFile") or {}
        key = fragment or f"{first.get('name')}:{first.get('start')}"
        entry = grouped.setdefault(
            key,
            {
                "tokens": dup.get("tokens", 0),
                "lines": dup.get("lines", 0),
                "fmt": dup.get("format", "?"),
                "locations": set(),
            },
        )
        for side in (first, second):
            if side.get("name"):
                entry["locations"].add(f"{side['name']}:{side.get('start', '?')}")
        entry["tokens"] = max(entry["tokens"], dup.get("tokens", 0))
        entry["lines"] = max(entry["lines"], dup.get("lines", 0))

    groups = [CloneGroup(g["tokens"], g["lines"], g["fmt"], tuple(sorted(g["locations"]))) for g in grouped.values()]
    groups.sort(key=lambda g: (-g.tokens, g.locations[0] if g.locations else ""))
    return groups


_PROSE_MIN_LINES = 3
_PROSE_MIN_CHARS = 100
_PROSE_SIMILARITY = 0.75
_PROSE_WORD_CUTOFF = 20
_PROSE_EXCLUDED_PARTS = ("vendor", "vendored", "third-party", "third_party")
_PROSE_MAX_FILE_BYTES = 256 * 1024
_PROSE_BOILERPLATE = (
    "copyright",
    "spdx-license",
    "licensed under",
    "permission is hereby granted",
    "all rights reserved",
    "@generated",
    "do not edit",
    "auto-generated",
    "autogenerated",
    "this file is generated",
    "eslint-disable",
    "prettier-ignore",
    "type: ignore",
    "@ts-ignore",
    "@ts-expect-error",
    "noqa",
    "pylint:",
)


@dataclass(frozen=True)
class ProseBlock:
    path: str
    line: int
    lines: int
    text: str

    @property
    def words(self) -> list[str]:
        return self.text.split()


@dataclass(frozen=True)
class DuplicateProse:
    blocks: tuple[ProseBlock, ...]
    similarity: float

    @property
    def chars(self) -> int:
        return len(self.blocks[0].text)

    @property
    def is_verbatim(self) -> bool:
        return self.similarity >= 0.999

    @property
    def waste(self) -> int:
        return (len(self.blocks) - 1) * self.chars


def _is_prose_excluded_file(path: Path) -> bool:
    if path.name.endswith(".d.ts") or ".min." in path.name:
        return True
    if any(part in _PROSE_EXCLUDED_PARTS for part in path.parts):
        return True
    try:
        return path.stat().st_size > _PROSE_MAX_FILE_BYTES
    except OSError:
        return True


def _normalize_prose(raw: str) -> str:
    text = raw.replace("*", " ")

    text = re.sub(r"[─-╿‐-―=~_]{2,}", " ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.lower().split())


def _is_prose_boilerplate(text: str) -> bool:
    return any(marker in text for marker in _PROSE_BOILERPLATE)


def prose_dupe_ok_reason(body: str) -> str | None:
    for raw in body.splitlines():
        line = raw.strip().lstrip("/*#").strip()
        if not line.startswith(_DUPE_OK_MARKER):
            continue
        rest = line[len(_DUPE_OK_MARKER) :].lstrip(":").strip()
        if rest:
            return rest
    return None


def _strip_dupe_ok(body: str) -> str:
    kept = [raw for raw in body.splitlines() if not raw.strip().lstrip("/*#").strip().startswith(_DUPE_OK_MARKER)]
    return "\n".join(kept)


# Skip string contents so comment delimiters inside quoted text cannot start a block.
def _scan_c_comments(
    source: str,
    *,
    base_line: int = 1,
    line_comments: bool = True,
) -> list[tuple[int, int, str]]:
    blocks: list[tuple[int, int, str]] = []
    pending: list[str] = []
    pending_line = 0
    i, line, n = 0, base_line, len(source)

    def flush() -> None:
        nonlocal pending, pending_line
        if pending:
            blocks.append((pending_line, len(pending), "\n".join(pending)))
            pending = []

    def is_own_line(at: int) -> bool:
        return not source[source.rfind("\n", 0, at) + 1 : at].strip()

    while i < n:
        ch = source[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch in " \t\r":
            i += 1
            continue
        if line_comments and source.startswith("//", i):
            j = source.find("\n", i)
            end = n if j == -1 else j

            if not is_own_line(i):
                flush()
            elif pending and pending_line + len(pending) == line:
                pending.append(source[i + 2 : end])
            else:
                flush()
                pending, pending_line = [source[i + 2 : end]], line
            i = end
            continue
        flush()
        if source.startswith("/*", i):
            j = source.find("*/", i + 2)
            end = n if j == -1 else j + 2
            body = source[i + 2 : end - 2 if j != -1 else n]
            span = source.count("\n", i, end) + 1
            blocks.append((line, span, body))
            line += span - 1
            i = end
            continue
        if ch in "\"'`":
            quote = ch
            i += 1
            while i < n:
                c = source[i]
                if c == "\\":
                    i += 2
                    continue
                if c == quote:
                    i += 1
                    break
                if c == "\n":
                    line += 1
                i += 1
            continue
        i += 1
    flush()
    return blocks


def _vue_style_blocks(source: str) -> list[tuple[str, int]]:
    blocks: list[tuple[str, int]] = []
    idx = 0
    while True:
        open_at = source.find("<style", idx)
        if open_at == -1:
            return blocks
        body_at = source.find(">", open_at)
        if body_at == -1:
            return blocks
        close_at = source.find("</style>", body_at)
        if close_at == -1:
            return blocks
        blocks.append(
            (
                source[body_at + 1 : close_at],
                source.count("\n", 0, body_at + 1) + 1,
            )
        )
        idx = close_at + len("</style>")


def extract_python_comments(source: str) -> list[tuple[int, int, str]]:
    blocks: list[tuple[int, int, str]] = []
    pending: list[str] = []
    pending_line = 0
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return blocks
    for tok in toks:
        if tok.type != tokenize.COMMENT:
            continue
        line = tok.start[0]
        body = tok.string.lstrip("#")
        if pending and pending_line + len(pending) == line:
            pending.append(body)
            continue
        if pending:
            blocks.append((pending_line, len(pending), "\n".join(pending)))
        pending, pending_line = [body], line
    if pending:
        blocks.append((pending_line, len(pending), "\n".join(pending)))
    return blocks


def extract_comment_blocks(source: str, suffix: str) -> list[tuple[int, int, str]]:
    if suffix in _PY_SUFFIXES:
        return extract_python_comments(source)
    if suffix == ".vue":
        found: list[tuple[int, int, str]] = []
        for body, start in _vue_script_blocks(source):
            found.extend(_scan_c_comments(body, base_line=start))
        for body, start in _vue_style_blocks(source):
            found.extend(_scan_c_comments(body, base_line=start, line_comments=False))
        return found
    return _scan_c_comments(source)


@dataclass(frozen=True)
class ProseScan:
    findings: list[DuplicateProse]
    accepted: int


def find_duplicate_prose(
    project_root: Path,
    *,
    include_tests: bool = False,
) -> ProseScan:
    candidates: list[ProseBlock] = []
    accepted = 0
    for path in iter_source_files(
        project_root,
        include_tests=include_tests,
        extra_suffixes=_PROSE_EXTRA_SUFFIXES,
    ):
        if _is_prose_excluded_file(path):
            continue
        source = path.read_text(encoding="utf-8", errors="ignore")

        rel = path.relative_to(project_root).as_posix()
        for start, span, body in extract_comment_blocks(source, path.suffix):
            marker = prose_dupe_ok_reason(body)

            body = _strip_dupe_ok(body) if marker else body
            if span - (1 if marker else 0) < _PROSE_MIN_LINES:
                continue
            text = _normalize_prose(body)
            if len(text) < _PROSE_MIN_CHARS or _is_prose_boilerplate(text):
                continue
            if marker:
                accepted += 1
                continue
            candidates.append(ProseBlock(rel, start, span, text))

    return ProseScan(findings=_group_prose(candidates), accepted=accepted)


# Group exact copies first. Only compare pairs sharing two uncommon words to bound the work.
def _group_prose(blocks: Sequence[ProseBlock]) -> list[DuplicateProse]:
    exact: dict[str, list[ProseBlock]] = {}
    for block in blocks:
        exact.setdefault(block.text, []).append(block)

    reps = [(text, group) for text, group in exact.items()]

    words = [reps[i][1][0].words for i in range(len(reps))]

    postings: dict[str, list[int]] = {}
    for idx, block_words in enumerate(words):
        for word in set(block_words):
            if len(word) >= 6:
                postings.setdefault(word, []).append(idx)

    shared: dict[tuple[int, int], int] = {}
    for holders in postings.values():
        if len(holders) > _PROSE_WORD_CUTOFF:
            continue
        for a_i, a in enumerate(holders):
            for b in holders[a_i + 1 :]:
                shared[(a, b)] = shared.get((a, b), 0) + 1

    parent = list(range(len(reps)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    worst: dict[tuple[int, int], float] = {}
    for (a, b), overlap in sorted(shared.items()):
        if overlap < 2 or find(a) == find(b):
            continue
        wa, wb = words[a], words[b]

        if 2 * min(len(wa), len(wb)) / (len(wa) + len(wb)) < _PROSE_SIMILARITY:
            continue
        matcher = difflib.SequenceMatcher(None, wa, wb, autojunk=False)

        if matcher.quick_ratio() < _PROSE_SIMILARITY:
            continue
        score = matcher.ratio()
        if score >= _PROSE_SIMILARITY:
            worst[(a, b)] = score
            parent[find(a)] = find(b)

    clusters: dict[int, list[int]] = {}
    for idx in range(len(reps)):
        clusters.setdefault(find(idx), []).append(idx)

    findings: list[DuplicateProse] = []
    for members in clusters.values():
        collected: list[ProseBlock] = []
        for idx in members:
            collected.extend(reps[idx][1])
        if len({b.path for b in collected}) < 2:
            continue
        scores = [s for (a, b), s in worst.items() if a in members and b in members]
        findings.append(
            DuplicateProse(
                blocks=tuple(sorted(collected, key=lambda b: (b.path, b.line))),
                similarity=min(scores) if scores else 1.0,
            )
        )

    findings.sort(key=lambda f: (-f.waste, not f.is_verbatim, f.blocks[0].path))
    return findings


def run_jscpd(root: Path) -> tuple[list[CloneGroup], dict]:
    # Use a fresh directory so a failed scan cannot reuse a previous run's findings.
    binary = root / "node_modules/.bin/jscpd"
    with tempfile.TemporaryDirectory() as out:
        subprocess.run(
            [str(binary), "-c", ".jscpd.json", "--output", out, "--silent", "--no-tips", "--no-colors", str(root)],
            cwd=root,
            check=True,
            timeout=180,
        )
        report = json.loads((Path(out) / "jscpd-report.json").read_text(encoding="utf-8"))
    total = report["statistics"]["total"]
    if not total["sources"]:
        raise ValueError("jscpd did not scan any sources")
    return _group_clones(report["duplicates"]), total


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true", help="exit 1 on findings or expired exceptions")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    groups, total = run_jscpd(root)
    messages = find_duplicate_literals(root)
    prose = find_duplicate_prose(root)
    ledger = scan_accept_markers(root)
    print(
        f"{len(groups)} block groups, {total['clones']} pairs, {total['duplicatedLines']} repeated lines ({total['percentage']:.2f}%)"
    )
    for group in groups:
        print(f"  {group.fmt} · {group.lines} lines · {group.tokens} tokens · {', '.join(group.locations)}")
    print(f"{len(messages.findings)} repeated messages, {messages.accepted} accepted occurrences")
    for message in messages.findings:
        print(f"  {message.path} at lines {', '.join(map(str, message.lines))}")
    print(f"{len(prose.findings)} repeated explanations, {prose.accepted} accepted comments")
    for match in prose.findings:
        locations = ", ".join(f"{block.path}:{block.line}" for block in match.blocks)
        print(f"  {match.similarity:.1%} · {locations}")
    print(f"{ledger.jscpd_regions} ignored regions, {len(ledger.expired)} expired exceptions")
    for marker in ledger.expired:
        print(f"  {marker.path}:{marker.line} expired {marker.until}")
    return int(args.strict and any((groups, messages.findings, prose.findings, ledger.expired)))


if __name__ == "__main__":
    raise SystemExit(main())
