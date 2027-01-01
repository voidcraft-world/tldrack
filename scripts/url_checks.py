"""Find a check that looks for a host inside a URL's text. Run from the checkout root with Python 3.12+.

`"github.com" in url` is also true of `https://github.com.evil.example`, so CodeQL fails a pull request for it, in a test's
assertion too (`py/incomplete-url-substring-sanitization` and its `js/` twin). CodeQL runs only in CI, minutes after a
change was handed over, and the same alert sent back one step after another. So this is its rule on the tree as it is,
in a second: compare the whole value, or parse it and compare the host.

The patterns are CodeQL's own (`IncompleteUrlSubstringSanitization.ql` and `.qll` in github/codeql). It follows a constant
through a variable and this does not, so CodeQL stays the gate and a clean run here is no promise of one there. What is
reported here it reports too: there is no allow comment, and none is wanted.
"""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import warnings
from collections.abc import Iterator
from pathlib import Path

SCRIPTS = (".ts", ".vue", ".mjs", ".js")
TLD = r"(?:com|org|edu|gov|uk|net|io)(?![a-z0-9])"
#: A host on a common top-level domain, with or without a scheme, or any http URL that is only a host.
HOST = re.compile(rf"([a-z]*:?//)?\.?([a-z0-9-]+\.)+{TLD}(:[0-9]+)?/?|https?://([a-z0-9-]+\.)+[a-z]+(:[0-9]+)?/?", re.IGNORECASE)
#: JavaScript's `includes` is held to a URL with a path too.
WITH_PATH = re.compile(r"https?://([a-z0-9-]+\.)+[a-z]+(:[0-9]+)?/[a-z0-9/_-]+", re.IGNORECASE)
#: A suffix that starts at a dot is a real check of a host.
SUBDOMAIN = re.compile(r"\.[a-z0-9-]+(\.[a-z0-9-]+)+", re.IGNORECASE)
CALL = re.compile(r"""\.(includes|startsWith|endsWith)\(\s*(['"`])([^'"`\n]*)\2""")
ADVICE = "compare the whole value, or parse it and compare the host: CodeQL fails the pull request for this, in a test too"


def python_checks(text: str, name: str) -> Iterator[tuple[int, str]]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(text, filename=name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for left, op in zip([node.left, *node.comparators], node.ops, strict=False):
                if isinstance(op, ast.In) and (said := literal(left)) and HOST.fullmatch(said):
                    yield node.lineno, said
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
            said = literal(node.args[0])
            if not said or not HOST.fullmatch(said):
                continue
            starts = node.func.attr == "startswith" and not re.match(r"https?://[.a-z0-9-]+/", said, re.IGNORECASE)
            ends = node.func.attr == "endswith" and not SUBDOMAIN.fullmatch(said)
            if starts or ends:
                yield node.lineno, said


def literal(node: ast.expr) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def script_checks(text: str) -> Iterator[tuple[int, str]]:
    for found in CALL.finditer(text):
        verb, said = found[1], found[3]
        if not (HOST.fullmatch(said) or (verb == "includes" and WITH_PATH.fullmatch(said))):
            continue
        if verb == "endsWith" and SUBDOMAIN.fullmatch(said):
            continue
        if verb == "startsWith" and re.search(r"(:[0-9]+|/)$", said):  # a port or a last slash ends the host
            continue
        yield text.count("\n", 0, found.start()) + 1, said


def checks(name: str, text: str) -> list[tuple[int, str]]:
    if name.endswith(".py"):
        return sorted(python_checks(text, name))
    return sorted(script_checks(text)) if name.endswith(SCRIPTS) else []


def main() -> int:
    listing = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"])
    found = 0
    for raw in sorted(filter(None, listing.split(b"\0"))):
        name = os.fsdecode(raw)
        path = Path(name)
        if not name.endswith((".py", *SCRIPTS)) or path.is_symlink() or not path.is_file():
            continue
        for line, said in checks(name, path.read_text("utf-8")):
            print(f"{name}:{line}: {said!r} is looked for inside a URL")
            found += 1
    if found:
        print(f"{found} found: {ADVICE}")
    return int(bool(found))


if __name__ == "__main__":
    sys.exit(main())
