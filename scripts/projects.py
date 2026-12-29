"""Which projects this repository holds, which one a file belongs to, and how each one's tests run.

One owner for the question, because three callers ask it: the selector (`scripts/select_checks.py`
picks the projects a change needs), the coverage run that is CI's test run (`scripts/covered.py`)
and the edit hook (`.claude/hooks/affected_tests.py` runs the project a changed file belongs to). A
project is a directory with its own manifest, below the root:

- Python: `pyproject.toml`, tested with `uv run pytest`.
- Node: `package.json`, tested with `npm test` when it names a test script,
  otherwise `node --test`.

A project that holds no test file (a pinned environment such as
`plugins/laya/runtime`: a manifest and a lockfile, no source) is still a project,
but it has nothing to run: CI's matrix leaves it out and `--run` passes without
starting a runner, which would only install its dependencies to fail on a missing
`pytest`.

A Python project runs on the newest interpreter its `requires-python` allows,
because that is what uv picks. One that declares

    [tool.tldrack]
    test-python = "floor"

runs on the lowest instead (`uv run --python 3.11` for `>=3.11,<3.14`), so the
floor it states is one a run has proven. The full set also runs it on the newest (`--newest`, ci.yml's
`newest` job), so both ends are tested. The Laya projects declare it: their floor was
raised for a dependency's fixed release, and a floor nobody runs is a guess.
Read with `tomllib`; an interpreter without it (3.10) runs every project on the
newest, as before.

A Python project whose suite is long declares

    [tool.tldrack]
    test-shards = 4

and CI runs it as that many processes side by side in one job, each on its own share of the tests. A runner has four
cores, and more shards than that broke tests that hold a time (6 and 8, 2026-12-29). A test's shard is a hash of its
file and function and nothing else, so every test is in exactly one shard, a new test is in one the moment it exists,
and it moves no other. The share is of tests and not of files, because files are uneven: by file, the bridge's slowest
shard took 217 seconds and its fastest 121. A test's parameters stay together: their names can differ from one process
to the next (the order of a set), and a test that changes shard between them would run in none. A module that says
`ONE_SHARE = True` stays whole too: its tests share a fixture so slow that making it once per shard costs more. The project's
`conftest.py` calls `keep_share`; without `TLDRACK_TEST_SHARE` a run is the whole suite, as the edit hook's is.

One that is too long for one runner declares

    test-jobs = 2

too, and is that many jobs, each running `test-shards` processes on shares of its own. GitHub's runners differ by a factor
of two: on 2026-12-29 the bridge's same tests took 136 seconds on one and 272 on another, over the budget with nothing
wrong. A missed line is a fact of the whole suite, so no part's count is judged alone: `scripts/covered.py` adds them up.

A project's environment is installed BEFORE its tests are timed (`--prepare`), in a step of its own. `uv run`
installs what is missing, so a run that did both was timed on the network: on 2026-12-29 the lab's suite "took
424 s" of a budget of 240 and had finished in 70; the rest was a download. That download is torch and the CUDA
libraries it brings, gigabytes that no test loads, so the lab declares

    [tool.tldrack]
    test-without = ["torch"]

and `--prepare` leaves out each package named and everything in the lockfile that only it needs. A test that does
load one fails on the import, by name. What runs after it runs under `UV_NO_SYNC=1` (ci.yml sets it), or `uv run`
would put them back.

Anything outside a project belongs to the root, whose tests are `tests/`: `--root-tests` runs them as shards side
by side, too. Stdlib only: it runs before anything is installed.

    python3 scripts/projects.py                   # one line per project
    python3 scripts/projects.py --prepare lab     # install what its tests need, and nothing they do not
    python3 scripts/projects.py --run ui --kind node   # that project's tests
    python3 scripts/projects.py --run bridge --kind python --shard 1/4   # one share of them
    python3 scripts/projects.py --root-tests --budget 240   # the root's own tests, timed
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
import threading
import time
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

try:
    import tomllib
except ImportError:  # pragma: no cover — interpreters before 3.11
    tomllib = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parents[1]

# Directories that hold someone else's manifests (installed dependencies, build
# output) or no source at all. A manifest under one of these is never a project.
SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "dist",
        "build",
        ".gradle",
        ".vite",
        "coverage",
    }
)

MANIFESTS = {"pyproject.toml": "python", "package.json": "node"}

# What a test file is called, per kind: pytest's own two patterns, and node's `*.test.*`.
TEST_FILES = {"python": ("test_*.py", "*_test.py"), "node": ("*.test.*",)}


#: The root's own tests, and how many processes they run in: a runner's four cores.
ROOT_TESTS = "tests"
ROOT_SHARDS = 4
#: `2/4`: the share of its tests one pytest process runs.
SHARE_ENV = "TLDRACK_TEST_SHARE"
PROJECT_PYTEST = ("pytest", "-q")
PYTEST = ["uvx", "--from", "pytest==9.2.0", "pytest", "-q"]

#: How many of its slowest tests a run held to a budget prints: a passing one too, so the log says what is growing.
SLOWEST = 15


@dataclass(frozen=True, order=True)
class Shard:
    """One of `count` shares of a project's tests; `index` counts from 1, as the job's name does."""

    index: int
    count: int

    def __post_init__(self) -> None:
        if not 1 <= self.index <= self.count:
            raise ValueError(f"shard {self}: a shard is K/N with 1 <= K <= N")

    def __str__(self) -> str:
        return f"{self.index}/{self.count}"

    @classmethod
    def parse(cls, text: str) -> Shard:
        index, slash, count = text.partition("/")
        if not (slash and index.isdigit() and count.isdigit()):
            raise ValueError(f"shard {text!r}: a shard is K/N, as in 1/3")
        return cls(int(index), int(count))

    @property
    def env(self) -> dict[str, str]:
        """What tells a pytest run that it is this share (`keep_share`)."""
        return {SHARE_ENV: str(self)}

    def holds(self, name: str) -> bool:
        return zlib.crc32(name.encode()) % self.count == self.index - 1


@dataclass(frozen=True)
class Project:
    kind: str  # "python" | "node"
    path: Path  # absolute

    @property
    def manifest(self) -> Path:
        return self.path / next(name for name, kind in MANIFESTS.items() if kind == self.kind)

    def rel(self, root: Path = ROOT) -> str:
        return self.path.relative_to(root).as_posix()

    def test_command(self, slowest: int = 0, newest: bool = False) -> list[str]:
        if self.kind == "node":
            return ["npm", "test"] if has_test_script(self.path) else ["node", "--test"]
        floor = None if newest else self.python_floor()
        report = [f"--durations={slowest}"] if slowest else []
        return ["uv", "run", *(["--python", floor] if floor else []), *PROJECT_PYTEST, *report]

    def settings(self) -> tuple[dict, dict]:
        """A Python project's `[project]` and `[tool.tldrack]` tables (module note); empty when it has neither."""
        if self.kind != "python" or tomllib is None:
            return {}, {}
        try:
            manifest = tomllib.loads(self.manifest.read_text())
        except (OSError, ValueError):
            return {}, {}
        project, tool = manifest.get("project"), manifest.get("tool")
        tldrack = tool.get("tldrack") if isinstance(tool, dict) else None
        return project if isinstance(project, dict) else {}, tldrack if isinstance(tldrack, dict) else {}

    def left_out(self) -> list[str]:
        """The locked packages `--prepare` does not install: each one of `test-without`, and all that only they need."""
        named = self.settings()[1].get("test-without", [])
        if not isinstance(named, list) or not all(isinstance(name, str) for name in named):
            raise ValueError(f"{self.manifest}: test-without is a list of package names, not {named!r}")
        if not named:
            return []
        lock = tomllib.loads((self.path / "uv.lock").read_text())["package"]
        needs: dict[str, set[str]] = {}
        for package in lock:
            groups = [package.get("dependencies", [])]
            groups += [*package.get("optional-dependencies", {}).values(), *package.get("dev-dependencies", {}).values()]
            needs.setdefault(package["name"], set()).update(entry["name"] for group in groups for entry in group)
        if unknown := sorted(set(named) - needs.keys()):
            raise ValueError(f"{self.manifest}: test-without names {', '.join(unknown)}, which uv.lock does not hold")
        # An editable or virtual source is the project itself: where the walk starts.
        own = {package["name"] for package in lock if {"editable", "virtual"} & package.get("source", {}).keys()}

        def reached(without: set[str]) -> set[str]:
            found: set[str] = set()
            left = own - without
            while left:
                name = left.pop()
                found.add(name)
                left |= needs.get(name, set()) - found - without
            return found

        return sorted(reached(set()) - reached(set(named)))

    def prepare_command(self, newest: bool = False) -> list[str]:
        """What installs the project's environment for its tests, so that running them installs nothing."""
        floor = None if newest else self.python_floor()
        without = [word for name in self.left_out() for word in ("--no-install-package", name)]
        return ["uv", "sync", *(["--python", floor] if floor else []), *without]

    def python_floor(self) -> str | None:
        """The lower bound of `requires-python`, when the project asks to be tested there (module note)."""
        project, tldrack = self.settings()
        if tldrack.get("test-python") != "floor":
            return None
        requires = project.get("requires-python")
        if not isinstance(requires, str):
            raise ValueError(f'{self.manifest}: test-python = "floor" needs a requires-python')
        floors = [spec.strip()[2:].strip() for spec in requires.split(",") if spec.strip().startswith(">=")]
        if len(floors) != 1:
            raise ValueError(f'{self.manifest}: test-python = "floor" needs one >= in {requires!r}')
        return floors[0]

    def _count(self, setting: str) -> int:
        count = self.settings()[1].get(setting, 1)
        if type(count) is not int or count < 1:
            raise ValueError(f"{self.manifest}: {setting} is a whole number from 1, not {count!r}")
        return count

    def parts(self) -> list[Shard]:
        """The jobs CI splits the suite over; `[]` for a suite that is one job (module note)."""
        count = self._count("test-jobs")
        return [Shard(index, count) for index in range(1, count + 1)] if count > 1 else []

    def shards(self, part: Shard | None = None) -> list[Shard]:
        """The shares to run side by side, of the whole suite or of one of its `parts`; `[]` for a suite that runs whole."""
        each = self._count("test-shards")
        if part is None:
            return [Shard(index, each) for index in range(1, each + 1)] if each > 1 else []
        if part not in self.parts():
            raise ValueError(f"{self.manifest}: {part} is none of its test-jobs")
        first = (part.index - 1) * each
        return [Shard(first + index, part.count * each) for index in range(1, each + 1)]

    def test_files(self) -> list[str]:
        """Every test file below the project that no nested project owns, named from it, sorted."""
        found = []
        for current, dirs, files in os.walk(self.path):
            here = Path(current)
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not projects_at(here / d)]
            found += [
                (here / name).relative_to(self.path).as_posix()
                for name in files
                if any(fnmatch.fnmatch(name, pattern) for pattern in TEST_FILES[self.kind])
            ]
        return sorted(found)

    def has_tests(self) -> bool:
        """A test script of its own, or a test file below it that no nested project owns."""
        return (self.kind == "node" and has_test_script(self.path)) or bool(self.test_files())


def has_test_script(directory: Path) -> bool:
    try:
        manifest = json.loads((directory / "package.json").read_text())
    except (OSError, ValueError):
        return False
    scripts = manifest.get("scripts") if isinstance(manifest, dict) else None
    return isinstance(scripts, dict) and isinstance(scripts.get("test"), str)


def projects_at(directory: Path) -> list[Project]:
    """One project per manifest in `directory`: a Node app with a pyproject is both."""
    return [Project(kind, directory) for manifest, kind in MANIFESTS.items() if (directory / manifest).is_file()]


def find_projects(root: Path = ROOT) -> list[Project]:
    found: list[Project] = []
    for current, dirs, _ in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        if Path(current) != root:
            found += projects_at(Path(current))
    return found


def projects_of(path: Path, root: Path = ROOT) -> list[Project]:
    """The projects of the nearest manifest directory above `path`; [] means the root's."""
    path = path.resolve()
    root = root.resolve()
    if root not in path.parents or set(path.relative_to(root).parts) & SKIP_DIRS:
        return []
    for directory in [path, *path.parents] if path.is_dir() else path.parents:
        if directory == root:
            return []
        if found := projects_at(directory):
            return found
    return []


def matrix(projects: list[Project], root: Path = ROOT) -> dict[str, list[str]]:
    """Per kind, the projects that have something to run."""
    return {kind: [p.rel(root) for p in projects if p.kind == kind and p.has_tests()] for kind in ("python", "node")}


def side_by_side(
    runs: Sequence[tuple[str, Sequence[str], Mapping[str, str]]], cwd: Path, env: Mapping[str, str], out: TextIO | None = None
) -> list[int]:
    """Run each `(label, command, its own environment)` at once and return their exit codes. Every line is printed as
    it comes with its run's label before it, so a run that hangs has said in the log how far it got. One run alone is
    printed as it is."""
    out = out or sys.stdout
    if len(runs) == 1:
        _, command, own = runs[0]
        out.flush()
        return [
            subprocess.run(command, cwd=cwd, env={**env, **own}, stdout=out, stderr=subprocess.STDOUT, check=False).returncode
        ]
    printing = threading.Lock()

    def follow(label: str, stream: TextIO) -> None:
        for line in stream:
            with printing:
                print(f"[{label}] {line.rstrip()}", file=out, flush=True)

    started = []
    for label, command, own in runs:
        process = subprocess.Popen(
            command, cwd=cwd, env={**env, **own}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace"
        )
        reader = threading.Thread(target=follow, args=(label, process.stdout), daemon=True)
        reader.start()
        started.append((process, reader))
    codes = []
    for process, reader in started:
        codes.append(process.wait())
        reader.join(timeout=5)  # a grandchild that outlives its run may hold the pipe open
    return codes


def keep_share(items: list) -> None:
    """For a `conftest.py`: leave only this process's share of the collected tests, when it was given one. A share that
    holds none ends pytest with an error of its own (no test ran), never with a pass."""
    if asked := os.environ.get(SHARE_ENV):
        share = Shard.parse(asked)
        items[:] = [item for item in items if share.holds(_dealt_as(item))]


def _dealt_as(item: Any) -> str:
    """The name a test is dealt by: its file and function, or its file alone (module note)."""
    name = item.nodeid.split("[", 1)[0]
    return name.split("::", 1)[0] if getattr(getattr(item, "module", None), "ONE_SHARE", False) else name


def run_root_tests(budget: float | None, root: Path = ROOT) -> int:
    """The root's own tests, a share to each process, judged as one run."""
    shares = [Shard(index, ROOT_SHARDS) for index in range(1, ROOT_SHARDS + 1)]
    command = [*PYTEST, ROOT_TESTS, *([f"--durations={SLOWEST}"] if budget else [])]
    began = time.monotonic()
    codes = side_by_side([(str(share), command, share.env) for share in shares], root, os.environ)
    took = time.monotonic() - began
    code = next((code for code in codes if code), 0)
    return (code or 1) if budget is not None and over_budget("the root", took, budget) else code


def over_budget(label: str, took: float, budget: float) -> bool:
    """Whether `label`'s tests took longer than `budget` seconds, said either way: by name and with the number.
    docs/TESTING.md § Budgets owns why."""
    print(f"{label}: its tests took {took:.0f} s of a budget of {budget:.0f} s", flush=True)
    if took <= budget:
        return False
    said = f"{label}: its tests took {took:.0f} s, over the budget of {budget:.0f} s (docs/TESTING.md § Budgets)"
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::error title=Test budget::{said}", flush=True)
    print(said, file=sys.stderr)
    return True


def run_tests(project: Project, shard: Shard | None, budget: float | None, newest: bool = False) -> int:
    """The project's tests, or one shard's. Past `budget` seconds the run fails, even when every test passed."""
    label = project.path.name + (f" {shard}" if shard else "")
    if shard and project.kind == "node":
        raise ValueError(f"{project.path}: only a Python project runs in shards")
    command = project.test_command(SLOWEST if budget and project.kind == "python" else 0, newest)
    began = time.monotonic()
    code = subprocess.run(command, cwd=project.path, env={**os.environ, **(shard.env if shard else {})}, check=False).returncode
    took = time.monotonic() - began
    if budget is None:
        return code
    return (code or 1) if over_budget(label, took, budget) else code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", type=Path, metavar="DIR", help="run the tests of the project at DIR")
    parser.add_argument("--kind", choices=sorted(set(MANIFESTS.values())), help="with --run: which manifest")
    parser.add_argument("--shard", default="", metavar="K/N", help="with --run: that share of its tests ('' for all)")
    parser.add_argument("--budget", type=float, metavar="SECONDS", help="with --run: fail a run that takes longer")
    parser.add_argument("--prepare", type=Path, metavar="DIR", help="install what the tests of the Python project at DIR need")
    parser.add_argument("--newest", action="store_true", help="with --prepare or --run: the newest interpreter, not the floor")
    parser.add_argument("--root-tests", action="store_true", help="run the root's own tests, in shards side by side")
    args = parser.parse_args(argv)
    if args.root_tests:
        return run_root_tests(args.budget)
    if args.prepare:
        found = [p for p in projects_at(args.prepare.resolve()) if p.kind == "python"]
        if not found:
            parser.error(f"{args.prepare}: not a Python project")
        try:
            return subprocess.run(found[0].prepare_command(args.newest), cwd=found[0].path, check=False).returncode
        except ValueError as error:
            parser.error(str(error))
    if args.run:
        found = [p for p in projects_at(args.run.resolve()) if args.kind in (None, p.kind)]
        if len(found) != 1:
            parser.error(f"{args.run}: {len(found)} matching projects; name one with --kind")
        if not found[0].has_tests():
            print(f"{args.run}: no tests")
            return 0
        try:
            return run_tests(found[0], Shard.parse(args.shard) if args.shard else None, args.budget, args.newest)
        except ValueError as error:
            parser.error(str(error))
    for project in find_projects():
        print(f"{project.kind:7} {project.rel()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
