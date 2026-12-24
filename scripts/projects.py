"""Which projects this repository holds, and which one a file belongs to.

One owner for the question, because two callers ask it: CI (`--github-output`
builds the test matrix) and the edit hook (`.claude/hooks/affected_tests.py` runs
the project a changed file belongs to). A project is a directory with its own
manifest, below the root:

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
floor it states is one a run has proven; coverage.yml still runs it on the
newest, so both ends are tested. The Laya projects declare it: their floor was
raised for a dependency's fixed release, and a floor nobody runs is a guess.
Read with `tomllib`; an interpreter without it (3.10) runs every project on the
newest, as before.

A Python project whose suite is long declares

    [tool.tldrack]
    test-shards = 3

and CI runs it as that many jobs side by side (`python_runs` in `--github-output`), each on its own share of the
test files. A file's shard is a hash of its path and nothing else, so every file is in exactly one shard, a new
file is in one the moment it exists, and it moves no other. The shares are therefore only roughly even; one that
grows past its time budget (`--budget`: what the number is and why, owned by docs/TESTING.md § Budgets) fails by
name, and a higher `test-shards` is one way to answer it. A shard is told its files by name, so pytest collects
nothing else. Without `--shard` a run is the whole suite in one process, which is what the edit hook does.

Anything outside a project belongs to the root, whose only test is the purity
test. Stdlib only: it runs before anything is installed.

    python3 scripts/projects.py                   # one line per project
    python3 scripts/projects.py --github-output   # python=[…], node=[…] and python_runs=[…] for a matrix
    python3 scripts/projects.py --run ui --kind node   # that project's tests (CI and the hook)
    python3 scripts/projects.py --run bridge --kind python --shard 1/3 --budget 240   # one CI job's share, timed
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
import time
import zlib
from dataclasses import dataclass
from pathlib import Path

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


#: How many of its slowest tests a run held to a budget prints: a passing one too, so the log says what is growing.
SLOWEST = 15


@dataclass(frozen=True)
class Shard:
    """One of `count` shares of a project's test files; `index` counts from 1, as the job's name does."""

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

    def test_command(self, shard: Shard | None = None, slowest: int = 0) -> list[str]:
        if self.kind == "node":
            if shard is not None:
                raise ValueError(f"{self.path}: only a Python project runs in shards")
            return ["npm", "test"] if has_test_script(self.path) else ["node", "--test"]
        floor = self.python_floor()
        report = [f"--durations={slowest}"] if slowest else []
        return ["uv", "run", *(["--python", floor] if floor else []), *self.pytest_args(shard), *report]

    def pytest_args(self, shard: Shard | None = None) -> list[str]:
        """`pytest -q`, with the shard's files named. A shard with none is refused: pytest given no file runs them all."""
        files = [name for name in self.test_files() if shard.holds(name)] if shard else []
        if shard and not files:
            raise ValueError(f"{self.path}: shard {shard} holds no test file: lower test-shards")
        return ["pytest", "-q", *files]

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

    def shards(self) -> list[Shard]:
        """The shares CI runs side by side; `[]` for a suite that runs whole (module note)."""
        count = self.settings()[1].get("test-shards", 1)
        if type(count) is not int or count < 1:
            raise ValueError(f"{self.manifest}: test-shards is a whole number from 1, not {count!r}")
        return [Shard(index, count) for index in range(1, count + 1)] if count > 1 else []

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
    """CI's test matrix: per kind, the projects that have something to run."""
    return {kind: [p.rel(root) for p in projects if p.kind == kind and p.has_tests()] for kind in ("python", "node")}


def python_runs(projects: list[Project], root: Path = ROOT) -> list[dict[str, str]]:
    """CI's Python jobs: one per project with something to run, or one per shard of a project that has them.
    `name` is what the job is called, `shard` is `--shard`'s value ("" for a whole suite) and `first` marks the one
    job that also does what a project needs once."""
    runs = []
    for project in projects:
        if project.kind != "python" or not project.has_tests():
            continue
        rel = project.rel(root)
        for shard in project.shards() or [None]:
            name = f"{rel} {shard}" if shard else rel
            first = "yes" if shard is None or shard.index == 1 else ""
            runs.append({"name": name, "project": rel, "shard": str(shard or ""), "first": first})
    return runs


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


def run_tests(project: Project, shard: Shard | None, budget: float | None) -> int:
    """The project's tests, or one shard's. Past `budget` seconds the run fails, even when every test passed."""
    label = project.path.name + (f" {shard}" if shard else "")
    command = project.test_command(shard, slowest=SLOWEST if budget and project.kind == "python" else 0)
    began = time.monotonic()
    code = subprocess.run(command, cwd=project.path, check=False).returncode
    took = time.monotonic() - began
    if budget is None:
        return code
    return (code or 1) if over_budget(label, took, budget) else code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--github-output",
        action="store_true",
        help="append python=[…], node=[…] and python_runs=[…] to $GITHUB_OUTPUT (stdout without it)",
    )
    parser.add_argument("--run", type=Path, metavar="DIR", help="run the tests of the project at DIR")
    parser.add_argument("--kind", choices=sorted(set(MANIFESTS.values())), help="with --run: which manifest")
    parser.add_argument("--shard", default="", metavar="K/N", help="with --run: that share of its test files ('' for all)")
    parser.add_argument("--budget", type=float, metavar="SECONDS", help="with --run: fail a run that takes longer")
    args = parser.parse_args(argv)
    if args.run:
        found = [p for p in projects_at(args.run.resolve()) if args.kind in (None, p.kind)]
        if len(found) != 1:
            parser.error(f"{args.run}: {len(found)} matching projects; name one with --kind")
        if not found[0].has_tests():
            print(f"{args.run}: no tests")
            return 0
        try:
            return run_tests(found[0], Shard.parse(args.shard) if args.shard else None, args.budget)
        except ValueError as error:
            parser.error(str(error))
    projects = find_projects()
    if not args.github_output:
        for project in projects:
            print(f"{project.kind:7} {project.rel()}")
        return 0
    outputs = {**matrix(projects), "python_runs": python_runs(projects)}
    lines = [f"{name}={json.dumps(value)}" for name, value in outputs.items()]
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a") as out:
            out.write("\n".join(lines) + "\n")
    else:
        print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
