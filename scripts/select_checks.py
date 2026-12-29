"""Which checks does this change need? The one owner of the answer, and of whether the run kept to it.

`ci.yml` asks it first (`--github-output`), every job runs only if it was chosen, and `ci-ok` asks it last
(`--verdict`). The policy is written here once; docs/TESTING.md § What runs says how to read it. What a project
depends on is not written anywhere: `scripts/project_reads.py` reads it from the source.

THE CHANGE is the merge GitHub made of a pull request, against its first parent: what the pull request adds to
`main`, which is what it changed since their merge base. A push to `main` is compared with what `main` was, so the
merge of that pull request is given the same files and the same selection.

EACH CHANGED FILE IS PLACED (`place`), and what cannot be placed runs everything:

- a workflow, `scripts/` (this file is there), a lockfile or a `.gitignore`: everything. They decide what the checks do,
  what they run against and which files git shows them;
- a document (`*.md`, `docs/`, a licence): the suites that read it, and nothing else;
- a file of a project: that project;
- a file that a project outside it reads: that project too;
- a baseline: the check that reads it, or, where its keys are files, the projects of the files whose number moved;
- `android/`, a root test, a bench result: the Android tests, the root's own suite, the page that bundles it.

A KIND THEN FOLLOWS from the files placed (`KINDS`). `purity` and `lint` run always, on everything: they hold the
purity scan, the root's own tests, the source checks and the secret scan.

WHAT RUNS ONLY WITH EVERYTHING: the workflow audit, the advisories, the maintenance reports and the second
interpreter of a project that is tested at its floor. None reads what an ordinary change changes, and the full set
runs every night (`full.yml`). A pull request from a fork runs everything: nobody here wrote it.

A SKIPPED JOB IS EITHER A CHOICE OR A FAILURE (`verdict`). GitHub calls both `skipped`. `ci-ok` compares every job's
result with what was chosen: a job left out on purpose passes, and a job that was chosen and did not succeed fails,
whatever GitHub calls it. So does a job that ran and was not chosen, and a run whose selection failed.

    python3 scripts/select_checks.py --base HEAD^1            # what the change since HEAD^1 would run, and why
    python3 scripts/select_checks.py --everything "by hand"   # the full set
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_osv
import first_run
from project_reads import ANDROID, LICENCES, Tree, is_document
from projects import MANIFESTS, ROOT, Project, find_projects

#: Any test that runs git in this checkout reads these.
GIT_READS = frozenset({".gitignore", ".gitattributes"})
#: Every lockfile the advisories are read from, so none can change unscanned, and what pins the Gradle build.
LOCKFILES = (*ci_osv.LOCKFILES, "gradle-wrapper.properties", "gradle-wrapper.jar", "libs.versions.toml")
#: What decides the checks themselves.
DECIDES = (".github/", "scripts/")
#: The rack a browser journey drives is these three.
JOURNEYS = ("bridge", "ui", "schemas")
#: What the two release tarballs are packed from.
PACKED = ("ui", "schemas")
#: CodeQL's language for a file, by its suffix. The workflows are its third, and a workflow runs everything.
LANGUAGES = {
    ".py": "python",
    **dict.fromkeys((".ts", ".mts", ".js", ".mjs", ".cjs", ".vue", ".html"), "javascript-typescript"),
}
ALL_LANGUAGES = ("python", "javascript-typescript", "actions")

#: Baselines whose keys are files: a number that moved is a change to that file's own project.
KEYED_BY_FILE = frozenset({"tests/coverage-baseline.json", "tests/mypy-baseline.json"})
#: Baselines of a check that always runs, or that no pull request runs, and of one kind. A baseline named in neither is
#: not placed, so it runs everything.
READ_ALWAYS = frozenset(
    f"tests/{name}-baseline.json" for name in ("purity", "gitleaks", "context", "schema-api", "suppressions", "speed")
)
BASELINE_OF = {"tests/size-baseline.json": "size"}

#: Every job of `ci.yml` but the two that ask this file. tests/test_workflows.py holds the list to the workflow.
ALWAYS = ("purity", "lint")
WITH_EVERYTHING = ("newest", "zizmor", "osv", "maintenance")
KINDS = ("python", "coverage", "node", "android", "install", "codeql", "size", "release-install", "journeys")
JOBS = (*ALWAYS, *KINDS, *WITH_EVERYTHING)
SELECT = "select"


@dataclass(frozen=True)
class Change:
    """One changed file. `listed`: it was added or removed (a rename is both), so its directory's listing changed."""

    path: str
    listed: bool = False


@dataclass
class Selection:
    """What runs. `why` holds each chosen job's reasons; a job with none is left out."""

    python: set[str] = field(default_factory=set)
    node: set[str] = field(default_factory=set)
    newest: set[str] = field(default_factory=set)
    languages: set[str] = field(default_factory=set)
    why: dict[str, list[str]] = field(default_factory=dict)
    everything: str = ""

    def add(self, job: str, reason: str) -> None:
        reasons = self.why.setdefault(job, [])
        if reason not in reasons:
            reasons.append(reason)

    @property
    def run(self) -> dict[str, bool]:
        return {job: job in self.why for job in JOBS}


def decides_the_checks(path: str) -> bool:
    name = PurePosixPath(path).name
    return path.startswith(DECIDES) or name in GIT_READS or any(fnmatch.fnmatchcase(name, pattern) for pattern in LOCKFILES)


def suites(tree: Tree) -> dict[str, set[str]]:
    """Each project's directory → the kinds of suite it has (`python`, `node`, or `android`), of those with a test."""
    found: dict[str, set[str]] = {ANDROID: {ANDROID}} if ANDROID in tree.projects else {}
    for project in find_projects(tree.root):
        if project.has_tests() and project.rel(tree.root) in tree.projects:
            found.setdefault(project.rel(tree.root), set()).add(project.kind)
    return found


def readers(tree: Tree, change: Change) -> set[str]:
    """The projects whose suites a change to this file can turn red."""
    found = {project for project, reads in tree.reads.items() if reads.holds(change.path, listed=change.listed)}
    owner = tree.owner(change.path)
    if owner is not None and not is_document(change.path):
        found.add(owner)
    return found


def runs_project(tree: Tree, project: str, path: str) -> bool:
    """Whether a change to the contents of `path` runs the suite of `project` (`project_reads.py --check` asks)."""
    return decides_the_checks(path) or project in readers(tree, Change(path))


# ── The selection ────────────────────────────────────────────────────────────────────────────────


def everything(tree: Tree, reason: str) -> Selection:
    chosen = Selection(everything=reason, languages=set(ALL_LANGUAGES))
    for project in find_projects(tree.root):
        if project.has_tests():
            getattr(chosen, project.kind).add(project.rel(tree.root))
            if project.python_floor():
                chosen.newest.add(project.rel(tree.root))
    for job in JOBS:
        chosen.add(job, reason)
    return chosen


def select(tree: Tree, changes: Iterable[Change], before: Callable[[str], str | None]) -> Selection:
    """What `changes` need. `before(path)`: a file's text before the change, None when it was not there."""
    changes = sorted(changes, key=lambda change: change.path)
    if not changes:
        return everything(tree, "no changed file was found")
    chosen = Selection()
    for job in ALWAYS:
        chosen.add(job, "always")
    kinds = suites(tree)
    gone = {change.path for change in changes} - tree.files
    if gone:
        # A suite that still names a removed file is the one its removal breaks, and only a file of the tree is a
        # dependency: read the source again with what was removed counted in.
        tree = Tree(tree.root, tree.files | gone)
    for change in changes:
        if change.path in gone and PurePosixPath(change.path).name in MANIFESTS:
            return everything(tree, f"`{change.path}` is gone, and a project with it")
        if decides_the_checks(change.path):
            return everything(tree, f"`{change.path}` decides what the checks do")
        if not place(tree, kinds, change, before, chosen):
            return everything(tree, f"`{change.path}` belongs to nothing this script knows")
    for project in find_projects(tree.root):
        if project.kind == "python" and project.rel(tree.root) in chosen.python and project.parts():
            chosen.add("coverage", f"`{project.rel(tree.root)}` is split over jobs, whose counts it adds up")
    return chosen


def place(
    tree: Tree, kinds: Mapping[str, set[str]], change: Change, before: Callable[[str], str | None], chosen: Selection
) -> bool:
    """Add what one changed file needs to `chosen`. False when the file cannot be placed."""
    path = change.path
    owner = tree.owner(path)
    reading = readers(tree, change)
    for project in sorted(reading):
        because = f"`{path}`" if project == owner else f"`{path}`, which `{project}` reads"
        for kind in kinds.get(project, ()):
            chosen.add(kind, because)
            if kind != ANDROID:
                getattr(chosen, kind).add(project)
    if path in KEYED_BY_FILE:
        _place_keys(tree, kinds, path, before, chosen)
    if path in BASELINE_OF:
        chosen.add(BASELINE_OF[path], f"`{path}`")
    if path in LICENCES:
        chosen.add("release-install", f"both tarballs carry `{path}`")
    if path == "README.md" and _install_lines_changed(before(path), _text(tree, path)):
        chosen.add("install", "the README's Quickstart changed")
    if is_document(path) and owner not in reading:
        return True  # a page its own project bundles (`rack-architecture.md`) goes on: it is source too
    name = PurePosixPath(path).name
    if name in MANIFESTS and owner is not None:
        chosen.add("install", f"`{path}` is a manifest")
    if (language := LANGUAGES.get(PurePosixPath(path).suffix)) is not None:
        chosen.languages.add(language)
        chosen.add("codeql", f"{language}: `{path}`")
    if owner in JOURNEYS:
        chosen.add("journeys", f"`{path}`")
    if owner in PACKED or (owner is None and "ui" in reading):
        chosen.add("size", f"`{path}`")
        chosen.add("release-install", f"`{path}`")
    placed_at_the_root = path in KEYED_BY_FILE | READ_ALWAYS | BASELINE_OF.keys() or _is_a_root_test(path)
    # The root's own suite always runs, so a file it names (`.claude/hooks/affected_tests.py`) is one that is checked.
    return owner is not None or bool(reading) or placed_at_the_root or tree.root_reads.holds(path)


def _is_a_root_test(path: str) -> bool:
    return PurePosixPath(path).parent.as_posix() == "tests" and path.endswith(".py")


def _place_keys(
    tree: Tree, kinds: Mapping[str, set[str]], path: str, before: Callable[[str], str | None], chosen: Selection
) -> None:
    was, now = (json.loads(text) if text else {} for text in (before(path), _text(tree, path)))
    for key in sorted(name for name in was.keys() | now.keys() if was.get(name) != now.get(name)):
        owner = tree.owner(key)
        for kind in kinds.get(owner or "", ()):
            chosen.add(kind, f"`{path}` moved `{key}`")
            getattr(chosen, kind).add(owner)


def _text(tree: Tree, path: str) -> str | None:
    file = tree.root / path
    return file.read_text(encoding="utf-8") if file.is_file() else None


def _install_lines_changed(was: str | None, now: str | None) -> bool:
    """Whether what `install.yml` runs changed. A README it cannot read is one that changed."""

    def lines(text: str | None) -> list[str] | None:
        try:
            return first_run.quickstart_commands(text or "")
        except first_run.FirstRunError:
            return None

    before, after = lines(was), lines(now)
    return before is None or before != after


# ── The change ───────────────────────────────────────────────────────────────────────────────────


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def changed(root: Path, base: str, head: str = "HEAD") -> list[Change]:
    """Every file that differs between two commits. No rename is guessed: a move removes one file and adds another."""
    fields = _git(root, "diff", "--name-status", "--no-renames", "-z", base, head).split("\0")[:-1]
    return [Change(path, listed=status != "M") for status, path in zip(fields[::2], fields[1::2], strict=True)]


def reader_of(root: Path, commit: str) -> Callable[[str], str | None]:
    def before(path: str) -> str | None:
        shown = subprocess.run(["git", "show", f"{commit}:{path}"], cwd=root, capture_output=True, text=True, check=False)
        return shown.stdout if shown.returncode == 0 else None

    return before


def base_of_the_event(root: Path, event: Mapping) -> str | None:
    """What this run's commit is compared with, for a pull request or a push; None when that is not there to compare."""
    if "pull_request" in event:
        parents = _git(root, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:]
        return parents[0] if len(parents) == 2 else None  # the merge GitHub made: its first parent is the base
    before = str(event.get("before") or "")
    if not before.strip("0"):
        return None
    if subprocess.run(["git", "cat-file", "-e", f"{before}^{{commit}}"], cwd=root, capture_output=True, check=False).returncode:
        subprocess.run(["git", "fetch", "-q", "--depth=1", "origin", before], cwd=root, capture_output=True, check=False)
    known = subprocess.run(["git", "cat-file", "-e", f"{before}^{{commit}}"], cwd=root, capture_output=True, check=False)
    return before if known.returncode == 0 else None


def for_event(tree: Tree, event: Mapping) -> Selection:
    """The selection of one run of `ci.yml`, from the event that started it."""
    pull = event.get("pull_request")
    if pull is not None:
        came_from = ((pull.get("head") or {}).get("repo") or {}).get("full_name")
        if came_from != (event.get("repository") or {}).get("full_name"):
            return everything(tree, "a pull request from a fork")
    base = base_of_the_event(tree.root, event)
    if base is None:
        return everything(tree, "there is no earlier commit to compare with")
    return select(tree, changed(tree.root, base), reader_of(tree.root, base))


# ── What the run is told, and what it is held to ─────────────────────────────────────────────────


def python_jobs(root: Path, chosen: Iterable[str]) -> list[dict[str, str]]:
    """The `python` matrix: a job to each project, or to each part of one that is split (`projects.py`)."""
    jobs = []
    for rel in sorted(chosen):
        parts = Project("python", root / rel).parts()
        jobs += [{"project": rel, "part": str(part), "name": f"{rel} {part}"} for part in parts] or [
            {"project": rel, "part": "", "name": rel}
        ]
    return jobs


def outputs(root: Path, chosen: Selection) -> dict[str, object]:
    return {
        "run": chosen.run,
        "python": python_jobs(root, chosen.python),
        "node": sorted(chosen.node),
        "newest": sorted(chosen.newest),
        "languages": [language for language in ALL_LANGUAGES if language in chosen.languages],
    }


#: A reader wants the reason, not every file: this many are named, and the rest are counted.
REASONS_SHOWN = 3


def summary(chosen: Selection) -> str:
    """The selection as the run summary shows it: every job, whether it runs, and why."""
    said = f"Everything runs: {chosen.everything}." if chosen.everything else "Only what this change can break runs."
    lines = ["### What this change runs", "", said, "", "| job | runs | why |", "|---|---|---|"]
    parts = {"python": chosen.python, "node": chosen.node, "newest": chosen.newest, "codeql": chosen.languages}
    for job in JOBS:
        reasons = chosen.why.get(job)
        named = f" ({', '.join(sorted(parts[job]))})" if parts.get(job) else ""
        if reasons is None:
            why = "only with everything, and every night" if job in WITH_EVERYTHING else "no changed file needs it"
        elif chosen.everything:
            why = "everything runs"
        else:
            more = len(reasons) - REASONS_SHOWN
            why = "; ".join(reasons[:REASONS_SHOWN]) + (f"; and {more} more" if more > 0 else "")
        lines.append(f"| {job}{named} | {'yes' if reasons else 'no'} | {why.replace('|', '&#124;')} |")
    return "\n".join(lines)


def verdict(needs: Mapping[str, Mapping], run: Mapping[str, bool] | None) -> list[str]:
    """Every way the run did not do what was chosen (module note). `needs`: `ci-ok`'s own `needs`; `run`: the selection."""
    if (needs.get(SELECT) or {}).get("result") != "success" or not isinstance(run, Mapping):
        return ["the selection did not succeed, so nothing says which checks this change needs"]
    wrong = [f"{job} was chosen and is not a job of this run" for job in run if run[job] and job not in needs]
    for job, need in needs.items():
        result = need.get("result")
        if job == SELECT:
            continue
        if job not in run:
            wrong.append(f"{job} is no job the selection knows")
        elif run[job] and result != "success":
            wrong.append(f"{job} was chosen and ended `{result}`")
        elif not run[job] and result != "skipped":
            wrong.append(f"{job} was left out and ended `{result}`")
    return wrong


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    asked = parser.add_mutually_exclusive_group(required=True)
    asked.add_argument("--base", metavar="COMMIT", help="what the change from COMMIT to HEAD runs")
    asked.add_argument("--event", type=Path, metavar="FILE", help="CI: the event's payload ($GITHUB_EVENT_PATH)")
    asked.add_argument("--everything", metavar="WHY", help="the full set")
    asked.add_argument("--verdict", action="store_true", help="CI: hold $NEEDS to the selection in $RUN")
    parser.add_argument("--github-output", action="store_true", help="also write the outputs to $GITHUB_OUTPUT")
    args = parser.parse_args(argv)
    if args.verdict:
        wrong = verdict(json.loads(os.environ["NEEDS"]), json.loads(os.environ.get("RUN") or "null"))
        print("\n".join(wrong) if wrong else "every check this change needs ran and passed")
        return 1 if wrong else 0
    tree = Tree(ROOT)
    if args.everything:
        chosen = everything(tree, args.everything)
    elif args.event:
        chosen = for_event(tree, json.loads(args.event.read_text(encoding="utf-8")))
    else:
        chosen = select(tree, changed(ROOT, args.base), reader_of(ROOT, args.base))
    print(summary(chosen))
    if args.github_output:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.writelines(f"{name}={json.dumps(value)}\n" for name, value in outputs(ROOT, chosen).items())
    return 0


if __name__ == "__main__":
    sys.exit(main())
