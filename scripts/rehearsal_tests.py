"""Run affected local unit suites inside a trusted rehearsal. No bridge call, release, browser or deploy.

Use the CI reader graph to include consumers. Root script changes select the corresponding root tests.
The workflow's wider job selection, especially its fall-back to the full matrix, stays in CI.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from project_reads import Tree
from projects import ROOT, Project, find_projects, side_by_side
from select_checks import Change, changed, readers


def suites(tree: Tree, changes: list[Change]) -> tuple[list[Project], list[str]]:
    projects: set[str] = set()
    tests: set[str] = set()
    for change in changes:
        projects.update(readers(tree, change))
        path = Path(change.path)
        if path.parent.as_posix() == "scripts" and path.suffix == ".py":
            path = Path("tests") / ("test_" + path.name)
        if path.parent.as_posix() == "tests" and path.match("test_*.py") and path.as_posix() in tree.files:
            tests.add(path.as_posix())
    return [p for p in find_projects(tree.root) if p.rel(tree.root) in projects and p.has_tests()], sorted(tests)


def project_tests(project: Project) -> bool:
    command = project.test_command()
    if project.kind == "node":
        if (project.path / "package-lock.json").is_file():
            subprocess.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=project.path, check=True)
        return subprocess.run(command, cwd=project.path, check=False).returncode == 0

    # Shards and omitted dependencies: owned by scripts/projects.py — see the note there.
    subprocess.run(project.prepare_command(), cwd=project.path, check=True)
    runs = [(str(share), command, share.env) for share in project.shards()] or [(project.rel(), command, {})]
    return not any(side_by_side(runs, project.path, {**os.environ, "UV_NO_SYNC": "1"}))


def main(base: str) -> int:
    if (
        os.environ.get("TLDRACK_REHEARSAL_ROOT") != str(ROOT)
        or Path.cwd().resolve() != ROOT
        or not re.fullmatch("[a-f0-9]{40}(?:[a-f0-9]{24})?", base)
    ):
        raise SystemExit("Use tldrack lead rehearse --affected in the source repo")
    if subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], capture_output=True, check=False).returncode != 1:
        raise SystemExit("Expected a detached scratch checkout")
    projects, tests = suites(Tree(), changed(ROOT, base))
    if not projects and not tests:
        print("No affected local unit suites")
        return 3
    if tests:
        subprocess.run(["uvx", "--from", "pytest==9.2.0", "pytest", "-q", *tests], check=True)
    for project in projects:
        print(f"Testing {project.rel()} ({project.kind})", flush=True)
        if not project_tests(project):
            print(f"Failed unit tests in {project.rel()}", flush=True)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) == 2 else ""))
