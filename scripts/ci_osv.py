"""CI's known-vulnerability scan: osv-scanner over every lockfile the tree tracks, in one invocation.

    python3 scripts/ci_osv.py --scanner "$RUNNER_TEMP/osv-scanner"   # the osv workflow's scan step, from the root

Scanned: every file `git ls-files` lists under a lockfile name osv-scanner reads (`LOCKFILES`), at the root
or in any directory below it, so a new project is scanned without an edit here or in the workflow. Each is
reported (`scanning <file>`) and handed to ONE scanner call as its own `--lockfile`, in git's order, with
the advisories left on purpose read from `osv-scanner.toml`. Only what git tracks counts: an untracked file
under a lockfile's name (a stray `npm install` in a checkout) is not this commit's and is never scanned.

Not scanned: android/gradle/libs.versions.toml, a version catalogue and not a lockfile; the scanner has no
extractor for it (Dependabot's gradle entry watches it).

An empty set is a failure, never a pass: a scan of nothing reports no advisory, so a pathspec that stopped
matching (a renamed lockfile name, a run from the wrong directory) would turn the gate green silently. The
exit is otherwise the scanner's own, unchanged: it is the gate.

Where this differs from the Bash block it replaced (kept in `tests/test_ci_osv.py`, which runs both on the
same fixtures): git is read with `-z`, so a path git would quote (a tab, a quote, a byte past ASCII) reaches
the scanner as the file's real name instead of a quoted string no file has. Every other path, a space
included, gives the same argv in the same order.

The scanner binary itself, its pinned version and its SHA-256, stay in `.github/workflows/osv.yml`: this
script runs whatever `--scanner` names and downloads nothing. The layout, and why the scan gates every pull
request: owned by docs/TESTING.md — see the note there.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Sequence

# Every lockfile name osv-scanner 2.7.1 reads that a project here could carry, as git glob patterns.
LOCKFILES = (
    "uv.lock",
    "poetry.lock",
    "pdm.lock",
    "Pipfile.lock",
    "pylock.toml",
    "requirements*.txt",
    "package-lock.json",
    "npm-shrinkwrap.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lock",
    "gradle.lockfile",
    "verification-metadata.xml",
    "Cargo.lock",
    "go.mod",
    "Gemfile.lock",
    "composer.lock",
)
CONFIG = "osv-scanner.toml"
EMPTY = "::error::no tracked lockfile found: the scan would pass on nothing"


def pathspecs(names: Sequence[str] = LOCKFILES) -> list[str]:
    """Two git pathspecs per name: the name at the root, and under any directory (`**/` needs a directory)."""
    return [spec for name in names for spec in (f":(glob){name}", f":(glob)**/{name}")]


def tracked_lockfiles(cwd: str | None = None) -> list[str]:
    """Every tracked file the pathspecs match, in git's order, as paths relative to `cwd`."""
    out = subprocess.run(["git", "ls-files", "-z", "--", *pathspecs()], cwd=cwd, check=True, capture_output=True).stdout
    return [os.fsdecode(path) for path in out.split(b"\0") if path]


def scanner_argv(scanner: str, files: Sequence[str], config: str = CONFIG) -> list[str]:
    """One scanner call over every file, each its own `--lockfile`."""
    return [scanner, "scan", "source", "--config", config, *(arg for file in files for arg in ("--lockfile", file))]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--scanner", required=True, help="the osv-scanner binary to run, its checksum already checked")
    given = parser.parse_args(argv)
    files = tracked_lockfiles()
    for file in files:
        print(f"scanning {file}")
    if not files:
        print(EMPTY)
        return 1
    sys.stdout.flush()  # the scanner writes to the same stream: every `scanning` line lands ahead of its output
    return subprocess.run(scanner_argv(given.scanner, files), check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
