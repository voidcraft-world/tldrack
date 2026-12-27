"""Does a pull request change what its own checks take their verdict from? Then its green checks prove nothing by themselves, and
a fix job that finishes by itself leaves it to the operator (`finish.py`).

It is a list of names, and it errs to yes: a yes costs the operator one look. In any repository the bridge serves, these decide:

- the workflows and all else of the CI's own directories, and the scripts such a workflow runs: a top-level `scripts/`, `ci/`
  or `tools/`, the same directly under one part of the repository, and any file that a workflow of the default branch names;
- what a check is configured by: a linter's, a type checker's, a test runner's or a coverage tool's file, a package's manifest
  (it holds the commands and the settings of its tests), `conftest.py`, a Makefile, the owners who must review;
- a recorded baseline, which is what a check compares with;
- a test that is taken away or renamed. A test that is added or edited is not one of these: a fix brings its tests, and whether
  they say enough is what no list can tell.

Pure. Who reads the files and the workflows: `finish.py`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple


class Changed(NamedTuple):
    """One file of a pull request, as GitHub lists it: `was` is the path that a renamed one had."""

    status: str
    path: str
    was: str | None = None


_CI_DIRECTORIES = (".github/", ".circleci/", ".buildkite/", ".gitlab/", ".husky/", ".ci/")
_SCRIPTS_RE = re.compile(r"(?:[^/]+/)?(?:scripts|ci|tools)/.+")
_SETTINGS_RE = re.compile(
    r"\.gitlab-ci\.ya?ml|\.travis\.ya?ml|azure-pipelines\.ya?ml|jenkinsfile|codeowners|action\.ya?ml"
    r"|makefile|justfile|taskfile\.ya?ml|noxfile\.py|tox\.ini|pytest\.ini|conftest\.py|setup\.(?:cfg|py)|\.coveragerc"
    r"|pyproject\.toml|package\.json|cargo\.toml|go\.mod|build\.gradle(?:\.kts)?|pom\.xml"
    r"|\.?ruff\.toml|\.?mypy\.ini|\.flake8|\.pylintrc|pyrightconfig\.json|\.pre-commit-config\.ya?ml"
    r"|\.(?:eslint|oxlint|prettier|stylelint)(?:rc|ignore)[^/]*|(?:eslint|prettier|vite|vitest|jest|playwright|karma)\.config\.[^/]+"
    r"|biome\.jsonc?|tsconfig[^/]*\.json|\.?codecov\.ya?ml|\.golangci\.[^/]+|osv-scanner\.toml|sonar-project\.properties|\.jscpd\.json"
    r"|[^/]*baseline[^/]*"
)
_TEST_RE = re.compile(
    r"(?:.*/)?(?:tests?|__tests__|e2e|spec)/.+|(?:.*/)?(?:test_[^/]+|[^/]+[._-](?:test|spec|e2e)\.[^/]+|[^/]+Tests?\.[^/]+)"
)
#: A comment of a workflow names files that it does not run.
_COMMENT_RE = re.compile(r"(?:^|\s)#.*")
_NAMED_RE = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+")


def _named(workflows: str) -> set[str]:
    lines = (_COMMENT_RE.sub("", line) for line in workflows.splitlines())
    return {path.removeprefix("./") for line in lines for path in _NAMED_RE.findall(line)}


def decides(changed: Iterable[Changed], workflows: str) -> bool:
    """Whether any of these files is one that the checks take their verdict from. `workflows`: the text of the CI's files on the
    default branch."""
    named = _named(workflows)
    return any(_one(change, named) for change in changed)


def _one(change: Changed, named: set[str]) -> bool:
    if change.status in ("removed", "renamed") and _TEST_RE.fullmatch(change.was or change.path):
        return True
    return any(_is_decisive(path, named) for path in (change.path, change.was) if path is not None)


def _is_decisive(path: str, named: set[str]) -> bool:
    if path.startswith(_CI_DIRECTORIES) or _SCRIPTS_RE.fullmatch(path):
        return True
    if _SETTINGS_RE.fullmatch(path.rpartition("/")[2].lower()):
        return True
    # A step with a working directory names a file from there.
    parts = path.split("/")
    return any("/".join(parts[at:]) in named for at in range(len(parts) - 1))
