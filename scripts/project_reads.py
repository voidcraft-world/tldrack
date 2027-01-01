"""What each project reads outside its own directory: the real dependencies between the parts of this tree.

One owner for the question, because two callers ask it: the selector (`scripts/select_checks.py`, which runs a
project when a file it reads changes) and the check that holds the answer true (`--check`, on every CI job that
runs a suite). Nothing here is a list of dependencies: they are read from the source, every time.

READ FROM THE SOURCE (`reads_of`). Every tracked text file of a project is read for a path that leaves it:

- Python, by its syntax tree, so a comment or a docstring that only names a file is no dependency: a string that
  is a tracked path, a `Path(__file__).parents[2] / "schemas" / …` chain and one that starts from a name given such a
  value (`REPO / "plugins"`), an `os.path.join`, and an import of a package another project owns (`lab` imports
  `laya_bridge`). A chain from anything else (`tmp_path / "docs"`) is a test's invented tree.
- Everything else as text without its comments: `'../../../schemas/tests/…'`, `join(REPO, 'bridge', 'x.py')`,
  and a manifest's `file:../schemas`.

A name that is not a tracked file or directory is nobody's dependency: most are paths of a test's invented tree. A
project's own files are its own, so none is listed, but for a document (`is_document`): a change to one runs only the
suites that read it, its own project's among them. There its bare name is enough (`VENDOR / "VENDORED.md"`, with `VENDOR`
from another module): two documents of one name in one project are both read, which costs a suite and misses none.

A DIRECTORY THAT IS A PROJECT, OR HOLDS ONE, IS READ AS A LISTING. `Path(…) / "plugins"` says the bridge walks
`plugins/`, not that it depends on every line of every plugin, so only a file added or removed there counts. Any
other directory (`bench/results`) counts whole. A manifest's `file:` and an import count whole too.

HELD TRUE BY WHAT WAS OPENED (`--mark`, `--check`). A path built at run time is one this reader cannot see, and a
dependency it misses is a suite that is skipped when it should run. So a CI job marks every tracked file as unread
(its access time set back) before a suite, and afterwards asks the kernel which ones were opened. A file the suite
opened, and whose change would not have run that suite, fails the job by name. It sees every process and every
language, because it asks the filesystem. The way through is to name the path where it is used, or, for one that
cannot be written there, to add it to the project's own manifest, where it is a tracked path or a glob:

    [tool.tldrack]                       # pyproject.toml
    reads = ["plugins/*/bridge_plugin.py"]

    "tldrack": {"reads": ["bridge/tldrack/features.py"]}          (package.json)

BEFORE THE HAND-OVER (`--changed`). CI does that around a whole suite, minutes after the work was handed over, and the tests
themselves pass. So `.claude/hooks/ready_gate.py` asks it of the Python test files the branch changed, and of nothing else:
each project's are run in a clone made for it, and deleted after it, within one limit for all (`CHANGED_S`). Whether they pass
is not judged here. A file opened before the limit is a finding all the same. A Node project, and a test that did not change
over source that did, are left to CI.

Stdlib only: the selector runs before anything is installed.

    python3 scripts/project_reads.py                  # every project and what it reads outside itself
    python3 scripts/project_reads.py --mark           # CI, before a suite: every tracked file is unread
    python3 scripts/project_reads.py --check bridge   # CI, after it: every file it opened would select it
    python3 scripts/project_reads.py --changed origin/main   # both, here, around the test files changed since it
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import fnmatch
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from functools import cache, cached_property
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from projects import MANIFESTS, ROOT, TEST_FILES, Project, projects_of

#: The Gradle build is no project of `scripts/projects.py` (android.yml says why), and it depends on files as one does.
ANDROID = "android"
#: Read as text, without `//` and `/* */` comments. Python is read by its syntax tree.
TEXT_SUFFIXES = frozenset({".ts", ".mts", ".js", ".mjs", ".cjs", ".vue", ".json", ".html", ".css", ".toml", ".sh", ".kt", ".kts"})
#: A lockfile names packages, never files of this tree, and is long.
SKIP_FILES = frozenset({"package-lock.json", "uv.lock"})
LICENCES = frozenset({"LICENSE", "NOTICE"})
#: The access time of a file nobody has opened since `--mark`: a moment no checkout has.
UNREAD_NS = 1_000_000_000
#: How long `--changed` runs tests, for all projects together.
CHANGED_S = 120
#: How long a stopped run has to take down what its tests started.
STOP_S = 10

_QUOTED = re.compile(r"""(['"`])((?:\\.|(?!\1)[^\\\n])*)\1""")
_COMMENT = re.compile(r"/\*.*?\*/|(?:^|(?<=\s))//[^\n]*", re.DOTALL | re.MULTILINE)
_BETWEEN_ARGUMENTS = re.compile(r"\s*,\s*")


def is_document(path: str) -> bool:
    """A file that is written for a reader. Only a suite that reads it can turn red with it."""
    return path.endswith(".md") or path.startswith("docs/") or path in LICENCES


@dataclass
class Reads:
    """What one project reads outside itself. `files` and `trees` count whole, `listings` only by what is in them."""

    files: set[str] = field(default_factory=set)
    trees: set[str] = field(default_factory=set)
    listings: set[str] = field(default_factory=set)
    globs: set[str] = field(default_factory=set)

    def holds(self, path: str, *, listed: bool = False) -> bool:
        """Whether a change to `path` is a change to what the project reads. `listed`: it was added or removed."""
        above = {parent.as_posix() for parent in PurePosixPath(path).parents}
        return (
            path in self.files
            or bool(above & self.trees)
            or (listed and bool(above & self.listings))
            or any(fnmatch.fnmatchcase(path, pattern) for pattern in self.globs)
        )

    def lines(self) -> list[str]:
        return sorted(
            [*self.files, *(f"{t}/**" for t in self.trees), *(f"{d}/ (its listing)" for d in self.listings), *self.globs]
        )


def tracked_files(root: Path = ROOT) -> list[str]:
    listing = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    return [os.fsdecode(raw) for raw in listing.split(b"\0") if raw]


class Tree:
    """The tracked files of one checkout, the projects among them, and what each of those reads outside itself."""

    def __init__(self, root: Path = ROOT, files: Iterable[str] | None = None) -> None:
        self.root = root
        self.files = frozenset(tracked_files(root) if files is None else files)

    @cached_property
    def directories(self) -> frozenset[str]:
        return frozenset(
            parent.as_posix() for name in self.files for parent in PurePosixPath(name).parents if parent.as_posix() != "."
        )

    @cached_property
    def projects(self) -> dict[str, list[str]]:
        """Each project's directory → its files, a nested project's left out."""
        roots = {PurePosixPath(name).parent.as_posix() for name in self.files if PurePosixPath(name).name in MANIFESTS}
        roots = (roots - {"."}) | ({ANDROID} & self.directories)
        held: dict[str, list[str]] = {root: [] for root in sorted(roots)}
        for name in sorted(self.files):
            if (owner := self.owner(name, roots)) is not None:
                held[owner].append(name)
        return held

    def owner(self, path: str, roots: Iterable[str] | None = None) -> str | None:
        """The directory of the project `path` belongs to, deleted or not; None outside every one."""
        among = self.projects if roots is None else roots
        return next((p.as_posix() for p in PurePosixPath(path).parents if p.as_posix() in among), None)

    @cached_property
    def packages(self) -> dict[str, str]:
        """An importable name → the path it is: `laya_bridge` → `plugins/laya/laya_bridge`. A name two projects have is
        neither's: each means its own."""
        found: dict[str, set[str]] = {}
        for root, files in self.projects.items():
            for name in files:
                inside = PurePosixPath(name).relative_to(root).parts
                if inside[0] == "tests" or not name.endswith(".py"):
                    continue
                if len(inside) == 1:
                    found.setdefault(inside[0].removesuffix(".py"), set()).add(name)
                elif inside[1] == "__init__.py":
                    found.setdefault(inside[0], set()).add(f"{root}/{inside[0]}")
        return {name: paths.pop() for name, paths in found.items() if len(paths) == 1}

    @cached_property
    def reads(self) -> dict[str, Reads]:
        return {project: self._reads_of(project, self.projects[project]) for project in self.projects}

    @cached_property
    def root_reads(self) -> Reads:
        """What the root's own suite reads: it always runs, so a file it names is a file that is checked."""
        return self._reads_of("tests", [name for name in sorted(self.files) if re.fullmatch(r"tests/\w+\.py", name)])

    def _reads_of(self, project: str, files: Iterable[str]) -> Reads:
        found = Reads(globs=declared(self.root / project))
        own = [name for name in self.projects.get(project, ()) if is_document(name)]
        for name in files:
            path = self.root / name
            suffix = path.suffix
            if path.name in SKIP_FILES or path.is_symlink() or not path.is_file():
                continue
            python = suffix == ".py" or (not suffix and _is_python(path))
            if not python and suffix not in TEXT_SUFFIXES:
                continue
            mentions, quoted = said_by(path.read_text(encoding="utf-8", errors="replace"), name, python)
            found.files.update(document for document in own if PurePosixPath(document).name in quoted)
            for mention in mentions:
                self._place(mention, project, found)
        return found

    def _place(self, mention: Mention, project: str, found: Reads) -> None:
        target = self.packages.get(mention.path) if mention.imported else self._resolve(mention)
        if target is None:
            return
        if target == project or target.startswith(f"{project}/"):
            if target in self.files and is_document(target):
                found.files.add(target)
            return
        if target in self.files:
            found.files.add(target)
        elif not (mention.imported or mention.whole) and self._holds_a_project(target):
            found.listings.add(target)
        else:
            found.trees.add(target)

    def _holds_a_project(self, directory: str) -> bool:
        return any(root == directory or root.startswith(f"{directory}/") for root in self.projects)

    def _resolve(self, mention: Mention) -> str | None:
        """The tracked file or directory a mention names. One that climbs is tried from its own file first, then from
        the root: `readFileSync('../bench/…')` is read from where the suite runs, not from where the line is."""
        tries = [os.path.normpath(f"{mention.base}/{mention.path}")] if mention.base is not None else []
        if not mention.exact:
            tries.append(re.sub(r"^(?:\.{1,2}/)+", "", os.path.normpath(mention.path)))
        return next((path for path in tries if path in self.files or path in self.directories), None)


@dataclass(frozen=True)
class Mention:
    """One path as the source writes it. `base`: the directory it is relative to, when the source says so. `whole`: every
    file below it counts, a project's too."""

    path: str
    base: str | None = None
    exact: bool = False  # relative to `base` and nothing else
    imported: bool = False
    whole: bool = False


@cache
def said_by(text: str, name: str, python: bool) -> tuple[list[Mention], frozenset[str]]:
    """Every mention in one file, and the last part of every string it quotes. Kept: two trees of one checkout that
    differ by a removed file (`select_checks.py`) read the same source."""
    mentions = list(python_mentions(text, name) if python else text_mentions(text, name))
    return mentions, frozenset(match[2].rsplit("/", 1)[-1] for match in _QUOTED.finditer(text))


def declared(directory: Path) -> set[str]:
    """The `reads` of a project's own manifest (module note)."""
    found: list = []
    if (directory / "pyproject.toml").is_file():
        import tomllib  # 3.11 and up, as CI's is: the edit hook, which runs on an older one, never comes here

        tool = tomllib.loads((directory / "pyproject.toml").read_text(encoding="utf-8")).get("tool", {})
        found += tool.get("tldrack", {}).get("reads", [])
    if (directory / "package.json").is_file():
        found += json.loads((directory / "package.json").read_text(encoding="utf-8")).get("tldrack", {}).get("reads", [])
    if not all(isinstance(pattern, str) and pattern for pattern in found):
        raise ValueError(f"{directory}: tldrack `reads` is a list of tracked paths or globs")
    return set(found)


def _is_python(path: Path) -> bool:
    with path.open("rb") as file:
        first = file.readline(200)
    return first.startswith(b"#!") and b"python" in first


# ── Python ───────────────────────────────────────────────────────────────────────────────────────


_READ = frozenset({ast.Expr, ast.Import, ast.ImportFrom, ast.BinOp, ast.Call, ast.Constant, ast.Assign})


def python_mentions(text: str, name: str) -> Iterator[Mention]:
    """Every path and import in one Python file. `name`: the file, from the root."""
    try:
        tree = ast.parse(text)
    except SyntaxError:  # a fixture that is broken on purpose
        return
    said: set[ast.AST] = set()  # docstrings, and the parts of a chain that was read whole
    nodes = [node for node in ast.walk(tree) if type(node) in _READ]  # one walk: most of a tree says nothing here
    places = _places(nodes, name)
    for node in nodes:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            said.add(node.value)
        elif isinstance(node, ast.Import):
            yield from (Mention(alias.name.split(".")[0], imported=True) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield Mention(node.module.split(".")[0], imported=True)
        elif node not in said and isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            base, words = _chain(node, said)
            place = _place_of(base, name, places)
            if words and place is not None:
                yield Mention("/".join(words), place, exact=True)
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "join":
            words = [arg.value for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)]
            if len(words) > 1:
                yield Mention("/".join(words))
        elif isinstance(node, ast.Constant) and node not in said and isinstance(node.value, str) and _is_a_path(node.value):
            yield Mention(node.value)


def _chain(node: ast.expr, said: set[ast.AST]) -> tuple[ast.expr, list[str]]:
    """`a / "b" / "c"` as what it starts from and its plain strings, up to the first part that is not one."""
    parts: list[ast.expr] = []
    while isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        said.add(node)
        parts.insert(0, node.right)
        node = node.left
    words = []
    for part in parts:
        if not (isinstance(part, ast.Constant) and isinstance(part.value, str)):
            break
        said.add(part)
        words.append(part.value)
    return node, words


def _places(nodes: list[ast.AST], name: str) -> dict[str, str]:
    """Each name of the file that is given a directory or file of this checkout → that path, from the root."""
    places: dict[str, str] = {}
    given = [node for node in nodes if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)]
    for _ in range(2):  # a name may be given from one that is given further down
        for node in given:
            base, words = _chain(node.value, set())
            place = _place_of(base, name, places)
            if place is not None:
                places[node.targets[0].id] = os.path.normpath("/".join([place, *words]))
    return places


def _place_of(node: ast.expr, name: str, places: dict[str, str]) -> str | None:
    """The path `Path(__file__).resolve().parents[2]` is, for the file `name`, or a name `places` holds; None for any
    other expression."""
    ups = 0
    while True:
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "parents":
            if not (isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int)):
                return None
            ups += node.slice.value + 1
            node = node.value.value
        elif isinstance(node, ast.Attribute) and node.attr == "parent":
            ups += 1
            node = node.value
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {"resolve", "absolute"}:
            node = node.func.value
        elif isinstance(node, ast.Name) and node.id in places:
            start = places[node.id]
            break
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Name) and node.args[0].id == "__file__":
            start = name
            break
        else:
            return None
    return os.path.normpath("/".join([start, *[".."] * ups]))


# ── Everything else ──────────────────────────────────────────────────────────────────────────────


def text_mentions(text: str, name: str) -> Iterator[Mention]:
    """Every quoted path of a file that is not Python, comments left out. Strings that are arguments in a row are also
    read as one path: `join(REPO, 'bridge', 'x.py')`."""
    here = PurePosixPath(name).parent.as_posix()
    bare = text if name.endswith(".json") else _COMMENT.sub(" ", text)
    run: list[str] = []
    end = 0
    for match in _QUOTED.finditer(bare):
        value = match[2].split("${", 1)[0].split("?", 1)[0]  # Vite's `./notes.md?raw` is the file
        linked = value.startswith("file:")
        value = value.removeprefix("file:")
        if _is_a_path(value):
            yield Mention(value, here, whole=linked)
        run = [*run, value] if run and _BETWEEN_ARGUMENTS.fullmatch(bare, end, match.start()) else [value]
        if len(run) > 1:
            yield Mention("/".join(run))
        end = match.end()


def _is_a_path(text: str) -> bool:
    """A string worth resolving. A bare word (`docs`) is a word: only a chain or a climb makes it a path."""
    return "/" in text and len(text) < 300 and not any(c in text for c in " \n\t<>")


# ── What a suite opened ──────────────────────────────────────────────────────────────────────────


def regular_files(tree: Tree) -> dict[str, Path]:
    """Each tracked file that has bytes of its own. A link has none: opening it opens what it points at."""
    paths = {name: tree.root / name for name in sorted(tree.files)}
    return {name: path for name, path in paths.items() if path.is_file() and not path.is_symlink()}


def mark(tree: Tree) -> None:
    """Set every tracked file's access time back, so one that is opened shows it (`relatime`, every Linux default,
    writes the time of the first read after that). Git is told first not to read a file again because of it: setting a
    time moves the change time, which git otherwise takes for an edit. Its index is written again too: a file as new as
    the index is one git reads to be sure of, and a suite that runs `git status` would open it."""
    subprocess.run(["git", "config", "core.trustctime", "false"], cwd=tree.root, check=True)
    subprocess.run(["git", "update-index", "-q", "--refresh", "--force-write-index"], cwd=tree.root, check=False)
    files = regular_files(tree)
    for path in files.values():
        os.utime(path, ns=(UNREAD_NS, path.stat().st_mtime_ns))
    probe = files[min(files)]
    probe.read_bytes()
    if probe.stat().st_atime_ns == UNREAD_NS:
        raise RuntimeError("this filesystem keeps no access times, so what a suite opens cannot be seen here")
    os.utime(probe, ns=(UNREAD_NS, probe.stat().st_mtime_ns))


def opened(tree: Tree) -> list[str]:
    """The tracked files that were opened since `mark`."""
    files = regular_files(tree)
    found = [name for name, path in files.items() if path.stat().st_atime_ns != UNREAD_NS]
    if len(found) == len(files):
        raise RuntimeError("every tracked file reads as opened: was `--mark` run before the suite?")
    return found


def check(tree: Tree, project: str) -> list[str]:
    """The files the suite of `project` opened, and whose change would not run it."""
    from select_checks import runs_project  # it reads this module: the import is here so neither needs the other first

    seen = opened(tree)  # before anything here reads the source itself
    return [name for name in seen if not runs_project(tree, project, name)]


# ── What the changed tests opened ────────────────────────────────────────────────────────────────


def changed_tests(root: Path, base: str) -> dict[Project, list[str]]:
    """Each Python project → the test files that HEAD adds or changes since it left `base`, named from the project."""
    listing = subprocess.run(
        ["git", "diff", "--name-only", "-z", "--diff-filter=d", f"{base}...HEAD"], cwd=root, capture_output=True, check=True
    ).stdout
    found: dict[Project, list[str]] = {}
    for name in filter(None, os.fsdecode(listing).split("\0")):
        path = root / name
        if any(fnmatch.fnmatch(path.name, pattern) for pattern in TEST_FILES["python"]):
            for project in projects_of(path, root):
                if project.kind == "python":
                    found.setdefault(project, []).append(path.relative_to(project.path).as_posix())
    return found


def wait_until(deadline: float, running: list[subprocess.Popen]) -> None:
    for ran in running:
        with contextlib.suppress(subprocess.TimeoutExpired):
            ran.wait(max(0.0, deadline - time.monotonic()))


def run_until(deadline: float, command: list[str], cwd: Path, shares: list[dict[str, str]]) -> None:
    """Run it once for each share's environment, side by side, and at the deadline stop every one with all it started.
    Interrupted first: pytest then takes its fixtures down. They stop the same way when this process is stopped."""
    quiet = subprocess.DEVNULL
    env = {**os.environ, "UV_NO_SYNC": "1"}
    running: list[subprocess.Popen] = []
    try:
        for share in shares:
            running.append(
                subprocess.Popen(command, cwd=cwd, env={**env, **share}, stdout=quiet, stderr=quiet, start_new_session=True)
            )
        wait_until(deadline, running)
    finally:
        for stop in (signal.SIGINT, signal.SIGKILL):
            left = [ran for ran in running if ran.poll() is None]
            for ran in left:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(ran.pid, stop)
            wait_until(time.monotonic() + STOP_S, left)


def check_changed(root: Path, base: str, seconds: float = CHANGED_S) -> dict[str, list[str]]:
    """Each project whose changed tests opened a file that would not run them → those files (module note)."""
    found = {}
    if not changed_tests(root, base):
        return found
    with tempfile.TemporaryDirectory(prefix="tldrack-reads-", ignore_cleanup_errors=True) as made:
        clone = Path(made).resolve() / "tree"
        subprocess.run(["git", "clone", "-q", "--shared", str(root), str(clone)], check=True)
        tree, deadline = Tree(clone), time.monotonic() + seconds
        for its, files in changed_tests(root, base).items():
            project = Project(its.kind, clone / its.rel(root))
            subprocess.run(project.prepare_command(), cwd=project.path, check=True, capture_output=True, timeout=seconds)
            mark(tree)
            shares = [share.env for share in project.shards()] or [{}]
            run_until(deadline, [*project.test_command(), *files], project.path, shares)
            if missed := check(tree, project.rel(clone)):
                found[project.rel(clone)] = missed
    return found


def say_missed(project: str, missed: list[str]) -> None:
    for name in missed:
        print(f"project_reads: {project}'s tests opened {name}, and a change to it would not run them", file=sys.stderr)
    if missed:
        print("project_reads: name the path where it is used, or add it to `reads` in the project's manifest", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mark", action="store_true", help="set every tracked file's access time back")
    parser.add_argument("--check", metavar="DIR", help="fail on a file this project's suite opened and does not depend on")
    parser.add_argument("--changed", metavar="BASE", help="the same of the test files changed since BASE, run in a clone")
    args = parser.parse_args(argv)
    tree = Tree()
    if args.check and args.check not in tree.projects:
        parser.error(f"{args.check}: not a project (see scripts/projects.py)")
    if args.mark and not os.environ.get("CI"):
        # Every worktree of a clone shares one git config, a developer's own checkout among them.
        parser.error("--mark changes how git reads this clone: use a throwaway one, and say so with CI=1")
    try:
        if args.mark:
            mark(tree)
            print(f"project_reads: {len(tree.files)} tracked files marked unread")
            return 0
        if args.check:
            missed = check(tree, args.check)
            say_missed(args.check, missed)
            if not missed:
                print(f"project_reads: a change to any tracked file that {args.check}'s tests opened runs them")
            return 1 if missed else 0
        if args.changed:
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))  # the gate's limit: unwind, so the tests and the clone go
            found = check_changed(ROOT, args.changed)
            for project, missed in found.items():
                say_missed(project, missed)
            return 1 if found else 0
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"project_reads: {error}", file=sys.stderr)
        return 2
    for project, reads in tree.reads.items():
        print(project)
        print("".join(f"    {line}\n" for line in reads.lines()), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
