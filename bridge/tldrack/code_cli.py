"""Local code search. The shared Git objects and this checkout's index are the baseline.
Search the index for candidate names and add tracked working changes before reading actual lines.
Only a pinned reference reads blobs directly. No command fetches a reference or executes its code.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import click
from voidcraft_world_bridge.shape import typed

from tldrack import paths, retrieval, xerj
from tldrack.checkouts import checkout_root
from tldrack.private_file import PrivateFileRefused, read_private_file
from tldrack.review_evidence import FILE_MAX_BYTES, _read_inside, _text_of

SUFFIXES = "py pyi ts tsx vue js mjs cjs jsx rs go rb java kt swift c cpp h hpp cs sh bash zsh sql html css scss md mdx rst txt"
SPEC = ["*." + suffix for suffix in SUFFIXES.split()]
DEFINITION = re.compile(
    r"^\s*(?:(?:export|default|async|pub|public|private|static|abstract|declare)\s+)*"
    r"(?:def|class|function|interface|type|const|let|fn|struct|enum|trait|func|var)\s+([\w$]+)"
)
FILES = 250
PASSAGES = 1500


@dataclass(frozen=True)
class Source:
    root: str
    label: str
    revision: str = ""


def _source(reference: str | None) -> Source:
    if reference is None:
        root = checkout_root(os.getcwd())
        if not root:
            raise click.ClickException("run this from a Git checkout")
        return Source(root, "Tracked worktree")
    bad = click.ClickException("unknown or invalid reference in references.json (private file, pinned commit required)")
    try:
        data = read_private_file(paths.config_file("references.json"), 65536)
        entry = typed(typed(json.loads(data or b"{}"), dict, {}).get(reference), dict, {})
    except (ValueError, RecursionError, PrivateFileRefused):
        raise bad from None
    root, rev, licence, use = (typed(entry.get(name), str, "") for name in ("root", "commit", "license", "use"))
    if not (
        re.fullmatch(r"[\w-]{1,32}", reference)
        and Path(root).is_absolute()
        and (Path(root) / ".git").exists()
        and re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", rev)
        and re.fullmatch(r"[\w.+-]{1,40}", licence)
        and use in ("ideas", "reuse")
    ):
        raise bad
    source = Source(root, f"{reference}@{rev} · {licence} · {use} only", rev)
    if _git(source, "cat-file", "-t", rev).strip() != b"commit":
        raise bad
    return source


def _git(source: Source, *args: str) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
    try:
        done = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-c", "protocol.allow=never", *args],
            cwd=source.root,
            env=env,
            capture_output=True,
            timeout=12,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise click.ClickException("could not read the local Git checkout") from None
    if done.returncode and not (args[0] == "grep" and done.returncode == 1):
        raise click.ClickException("Git could not search this checkout or pinned commit")
    return done.stdout


def _files(source: Source, needles: list[str]) -> tuple[dict[str, str], set[str]]:
    """Only regular file entries, including staged additions. Never follow a symlink or visit a submodule."""
    rev = source.revision
    listing = ("ls-tree", "-r", rev) if rev else ("ls-files", "--stage")
    tracked = {}
    for entry in _git(source, *listing, "-z").split(b"\0"):
        meta, _, raw = entry.partition(b"\t")
        if not meta.startswith((b"100644 ", b"100755 ")):
            continue
        name = os.fsdecode(raw)
        parts = name.split("/")
        if (
            not name.isprintable()
            or any(p.startswith(".") or p in ("", "node_modules", "vendor", "dist", "generated") for p in parts)
            or Path(name).suffix[1:] not in SUFFIXES.split()
        ):
            continue
        tracked[name] = meta.split()[2 if rev else 1].decode("ascii")
    patterns = [part for needle in needles for part in ("-e", needle)]
    result = _git(source, "grep", "--no-textconv", "-l", "-z", "-I", "-i", "-F", *patterns, rev or "--cached", "--", *SPEC)
    prefix = rev + ":" if rev else ""
    candidates = {os.fsdecode(line).removeprefix(prefix) for line in result.split(b"\0")}
    if not rev:
        candidates.update(os.fsdecode(line) for line in _git(source, "ls-files", "--modified", "-z").split(b"\0"))
    return tracked, candidates.intersection(tracked)


def _read(source: Source, name: str, oid: str) -> str | None:
    if not source.revision:
        try:
            return _text_of(_read_inside(source.root, name))
        except OSError:
            return None
    if int(_git(source, "cat-file", "-s", oid)) > FILE_MAX_BYTES:
        return None
    return _text_of(_git(source, "cat-file", "blob", oid))


def _line_passage(name: str, lines: list[str], number: int, symbol: re.Match[str] | None) -> retrieval.Passage:
    # Short code fragments are ambiguous in isolation. Give MiniLM the file stem and immediate neighbours.
    line = lines[number - 1]
    stem = " ".join(retrieval.words(Path(name).stem))
    before = lines[number - 2][-120:] if number > 1 else ""
    after = lines[number][:120] if number < len(lines) else ""
    context = f"{stem} {line[:320]}"
    if len(line.strip()) < 44:
        context += f" {before} {after}"
    return retrieval.Passage(f"{name}:{number}", symbol[1] if symbol else "", line, context)


def _samples(name: str, lines: list[str]) -> list[retrieval.Passage]:
    """Take the first few descriptive lines of each file. Use the actual line as the citation."""
    prose = Path(name).suffix in (".md", ".mdx", ".rst", ".txt")
    samples = []
    for number, line in enumerate(lines, 1):
        if not 8 <= len(line) <= 2000:
            continue
        symbol = DEFINITION.match(line)
        if not (prose or symbol or line.lstrip().startswith(("#", "//", "/*", '"""'))):
            continue
        words = " ".join(retrieval.words(line))
        if len(words) < 8:
            continue
        samples.append(_line_passage(name, lines, number, symbol))
        if len(samples) == 4:
            break
    return samples


def _find(
    source: Source, query: str, related: bool, definitions: bool, hints: list[str], semantic: bool = False
) -> tuple[retrieval.Ranked, bool]:
    if len(query) > 200 or not query.isprintable() or not retrieval.terms(query):
        return retrieval.Ranked([]), False
    groups = retrieval.expanded(retrieval.terms(query), related)
    tokens = {word for group in groups.values() for word in group}
    symbol_query = definitions or ("_" in query or retrieval.CAMEL.search(query) is not None) and " " not in query
    tracked, candidates = _files(source, [query] if symbol_query else sorted(tokens))

    def order(name: str) -> tuple[bool, bool, str]:
        return ("test" in name or "fixture" in name, tokens.isdisjoint(retrieval.words(name)), name)

    ordered = list(dict.fromkeys([*(path for path in hints if path in candidates), *sorted(candidates, key=order)]))
    samples: list[list[retrieval.Passage]] = []
    if semantic:
        # Preserve the Git candidate window even when the model cannot run.
        ordered.extend(sorted(tracked.keys() - candidates, key=order))
    docs = []
    pattern = re.compile("|".join(map(re.escape, sorted(tokens))), re.IGNORECASE)
    cut = len(ordered) > FILES
    remaining = 16 * 1024 * 1024
    for name in ordered[:FILES]:
        text = _read(source, name, tracked[name])
        if not text:
            continue
        remaining -= len(text)
        if remaining < 0:
            cut = True
            break
        lines = text.split("\n")
        if semantic:
            samples.append(_samples(name, lines))
            if name not in candidates:
                continue
        for number, line in enumerate(lines, 1):
            if len(line) > 2000 or not pattern.search(line):
                continue
            symbol = DEFINITION.match(line)
            if symbol_query and query.casefold() not in line.casefold():
                continue
            if definitions and (not symbol or symbol[1].casefold() != query.casefold()):
                continue
            if tokens.isdisjoint(retrieval.words(line)):
                continue
            docs.append(_line_passage(name, lines, number, symbol))
            if len(docs) >= PASSAGES:
                cut = True
                break
        if len(docs) >= PASSAGES:
            break
    hits = retrieval.rank(query, docs, related)
    hits.sort(key=lambda h: (h.doc.title.casefold() != query.casefold(), query.casefold() not in h.doc.text.casefold()))
    if semantic:
        # Round robin so the first large module cannot take every semantic slot.
        pool = [group[i] for i in range(4) for group in samples if i < len(group)]
        result = retrieval.fuse(query, hits, pool)
        if result.embedded and len({d.ref for d in pool} | {h.doc.ref for h in hits}) > result.embedded:
            cut = True
        return result, cut
    return retrieval.Ranked(hits), cut


def code_lookup(root: str, query: str, definitions: bool, semantic: bool = False) -> dict:
    """The Code plugin supplies a saved checkout. No references or external providers on this surface."""
    try:
        result, cut = _find(Source(root, ""), query, False, definitions, [], semantic)
    except click.ClickException as error:
        raise ValueError("local search failed") from error
    rows = []
    for hit in result.hits[:20]:
        name, _, number = hit.doc.ref.rpartition(":")
        rows.append({"path": name, "line": int(number), "text": retrieval.clipped(retrieval.clean(hit.doc.text), 240)})
    body: dict = {"rows": rows, "cut": cut or len(result.hits) > 20}
    if result.embedded is not None:
        body["embedded"] = result.embedded
    return body


@click.group(name="code")
def code_group() -> None:
    """Search tracked code and documentation in this worktree or a local reference."""


@code_group.command(name="search")
@retrieval.options
@click.option("--definition", is_flag=True, help="Match a declaration of this exact symbol (common language forms).")
@click.option("--reference", help="Alias of a pinned local checkout in references.json.")
@click.option("--xerj-index", help="Ask a local Xerj index for path ordering hints. Sends the query to loopback only.")
def search_command(
    query: str, literal: bool, semantic: bool, budget: int, definition: bool, reference: str | None, xerj_index: str | None
) -> None:
    """Show ranked, locally verified file and line citations."""
    source = _source(reference)
    title = source.label
    hints = None
    if xerj_index is not None:
        if reference is not None or not xerj.INDEX.fullmatch(xerj_index):
            raise click.UsageError("use a single local index name without --reference")
        hints = xerj.hints(xerj_index, query)
        title += " · Xerj unavailable, local search" if hints is None else " · Xerj hints"
    result, cut = _find(source, query, not (literal or definition), definition, hints or [], semantic)
    title += retrieval.model_note(result.embedded)
    if cut:
        title += " · partial scan"
    retrieval.display(title, ((f"[{hit.doc.ref}] {hit.why}", hit.excerpt) for hit in result.hits), budget)
