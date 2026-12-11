"""The release workflow's publication: create the tag's GitHub release with its tarballs, or, on a re-run,
replace the files of the release that is already there.

    python3 scripts/ci_release_assets.py --tag="$TAG" --dir "$OUT"   # release.yml's `Publish the release` step

The files are every `tldrack-*.tgz` directly in `--dir` (what `scripts/pack.py --out` wrote), in byte order,
the order Bash's glob gave them under the runner's C.UTF-8 locale. Each reaches `gh` as `<dir>/<name>`, the
spelling the glob gave.

The decision is one call to `gh release view <tag>`, its output discarded:

- it succeeds: a re-run of the job. `gh release upload <tag> <files> --clobber` replaces the files and keeps
  the release and its notes.
- it fails, for any reason: `gh release create <tag> <files> --verify-tag --title "tldrack <version>"
  --generate-notes`, plus `--prerelease` when the tag holds a `-` (`v0.1.0-rc.1`). `<version>` is the tag
  without its leading `v`. `--verify-tag` refuses a tag that is not on GitHub, so a view that failed on
  something else (the network, the token) still publishes nothing wrong: the create fails on it too.

The exit is the upload's or the create's own, and their output passes through untouched.

Where this differs from the Bash block it replaced (kept in `tests/test_ci_release_assets.py`, which runs
both against one recording `gh`): an empty set is refused before `gh` runs at all, with an `::error::` line and
exit 1. The block let its unmatched glob through as a literal path and failed in `gh` instead, after a view.

The tag reaches this script through the job's env and `--tag=` (a tag name is pushed text, never inlined
into a script); `gh` authenticates with the `GH_TOKEN` the step sets. The jobs around this step, the ancestor
gate, the pack and the checksum of what was uploaded, stay in `.github/workflows/release.yml`.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import subprocess
import sys
from collections.abc import Sequence

PATTERN = "tldrack-*.tgz"
EMPTY = "::error::no tldrack-*.tgz in {dir}: nothing to publish"


def tarballs(directory: str) -> list[str]:
    """Every `tldrack-*.tgz` file directly in `directory`, in byte order, each joined to it as given."""
    names = [name for name in os.listdir(directory) if fnmatch.fnmatchcase(name, PATTERN)]
    return [os.path.join(directory, name) for name in sorted(names, key=os.fsencode)]


def version(tag: str) -> str:
    """The tag without one leading `v`, as `${TAG#v}` gives it."""
    return tag[1:] if tag.startswith("v") else tag


def view_argv(tag: str) -> list[str]:
    return ["gh", "release", "view", tag]


def upload_argv(tag: str, files: Sequence[str]) -> list[str]:
    return ["gh", "release", "upload", tag, *files, "--clobber"]


def create_argv(tag: str, files: Sequence[str]) -> list[str]:
    flags = ["--verify-tag", "--title", f"tldrack {version(tag)}", "--generate-notes"]
    if "-" in tag:
        flags.append("--prerelease")
    return ["gh", "release", "create", tag, *files, *flags]


def release_exists(tag: str) -> bool:
    """Whether `gh release view` succeeds, with nothing it writes kept."""
    view = subprocess.run(view_argv(tag), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return view.returncode == 0


def publish(tag: str, directory: str) -> int:
    files = tarballs(directory)
    if not files:
        print(EMPTY.format(dir=directory), flush=True)
        return 1
    argv = upload_argv(tag, files) if release_exists(tag) else create_argv(tag, files)
    return subprocess.run(argv, check=False).returncode


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--tag", required=True, help="the pushed tag, `v0.1.0` or `v0.1.0-rc.1`; pass it as --tag=")
    parser.add_argument("--dir", required=True, help="the directory pack.py wrote the tarballs to")
    given = parser.parse_args(argv)
    return publish(given.tag, given.dir)


if __name__ == "__main__":
    sys.exit(main())
