"""mypy over every Python project, held to a per-file count that only goes down.

The tree was not written under a type checker, so it does not start at zero: `tests/mypy-baseline.json`
records how many errors each file has, and a file whose count rises fails with its new errors printed.
The baseline's shape and its flags: owned by `scripts/ratchet.py` — see the note there. `mypy.ini` at
the root is the one configuration; the version is pinned here, because a newer mypy finds different
errors.

A project is what `scripts/projects.py` says it is. Its tests are not checked: they are full of
fakes typed loosely on purpose.

    python3 scripts/typecheck.py                 # every project against the baseline (exit 1 on a rise)
    python3 scripts/typecheck.py --run bridge    # one project (CI's matrix)
    python3 scripts/typecheck.py --tighten       # bank every drop into the baseline
    python3 scripts/typecheck.py --record        # write today's counts as they are (a rise too: say why in the commit)
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from projects import ROOT, SKIP_DIRS, find_projects, projects_at  # noqa: E402
from ratchet import add_flags, compare, load, report, save, tighten  # noqa: E402

MYPY = "mypy==2.4.1"
BASELINE = ROOT / "tests" / "mypy-baseline.json"
CONFIG = ROOT / "mypy.ini"
#: Directories of a project that hold no source of its own.
NOT_SOURCE = SKIP_DIRS | {"tests", "runtime"}
ERROR = re.compile(r"^(?P<path>[^:\n]+\.py):(?P<line>\d+): error: (?P<text>.*)$")


def targets(project: Path) -> list[str]:
    """What mypy is pointed at: the project's top-level modules and packages, never its tests."""
    found = []
    for entry in sorted(project.iterdir()):
        if entry.name.startswith(".") or entry.name in NOT_SOURCE:
            continue
        if entry.is_file() and entry.suffix == ".py" or entry.is_dir() and not projects_at(entry) and any(entry.rglob("*.py")):
            found.append(entry.name)
    return found


def parse(output: str, prefix: str) -> dict[str, list[str]]:
    """mypy's lines as `{file: [error line, …]}`, each file named from the repository root."""
    errors: dict[str, list[str]] = {}
    for line in output.splitlines():
        match = ERROR.match(line)
        if match:
            errors.setdefault(f"{prefix}/{match['path']}", []).append(f"{prefix}/{line}")
    return errors


def check(project: Path) -> dict[str, list[str]] | None:
    """One project's errors by file; None when mypy itself could not run."""
    found = targets(project)
    if not found:
        return {}
    command = [
        "uv",
        "run",
        "--with",
        MYPY,
        "mypy",
        "--config-file",
        str(CONFIG),
        "--no-error-summary",
        "--no-color-output",
        *found,
    ]
    result = subprocess.run(command, cwd=project, capture_output=True, text=True, check=False)
    if result.returncode not in (0, 1):
        print(result.stdout + result.stderr, file=sys.stderr)
        return None
    return parse(result.stdout, project.relative_to(ROOT).as_posix())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", type=Path, metavar="DIR", help="check only the project at DIR")
    add_flags(parser)
    args = parser.parse_args(argv)
    chosen = [args.run.resolve()] if args.run else [p.path for p in find_projects() if p.kind == "python"]
    baseline = load(BASELINE)
    errors: dict[str, list[str]] = {}
    for project in chosen:
        found = check(project)
        if found is None:
            return 2
        errors.update(found)
    counts = {path: len(lines) for path, lines in errors.items()}
    inside = tuple(f"{project.relative_to(ROOT).as_posix()}/" for project in chosen)
    scoped = {path: allowed for path, allowed in baseline.items() if path.startswith(inside)}
    risen, dropped = compare(counts, scoped)
    if args.tighten or args.record:
        kept = {path: allowed for path, allowed in baseline.items() if not path.startswith(inside)}
        kept.update(counts if args.record else tighten(counts, scoped))
        save(BASELINE, kept)
        print(f"typecheck: baseline is {sum(kept.values())} errors in {len(kept)} files")
        if args.record:
            return 0
    lines = report(
        risen, [] if args.tighten else dropped, counts, scoped, name="typecheck", unit="errors", keys="files", details=errors
    )
    if lines:
        print(lines)
    total = Counter(counts).total()
    print(f"typecheck: {total} errors in {len(counts)} files ({len(chosen)} projects); {len(risen)} files over the baseline")
    return 1 if risen else 0


if __name__ == "__main__":
    sys.exit(main())
