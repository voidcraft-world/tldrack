"""Which repository a problem is about: suggested when FIX is pressed, and only when its reports say so.

A finding names no repository. What says it is where each report came from: the one that the pull request is in that an audit read,
else the repository of the LEAD run it was made in, else the one that holds its session's directory. When every report has one and
all are the same, that is the answer. A pull request in no served repository says nothing: it may be in the one that a served fork
came from.

A session can be forgotten, and then nobody knows where it worked. Then the paths that the reports write are asked: the one
repository in which every one of them is a file. A report whose place is known still has its say, so the two never disagree.

IT GUESSES NOTHING ELSE. Reports from two repositories, a session in a repository that is not served, a path that is in none or
in two: the answer is None, and the operator picks. A bug can be in another repository than the one it was seen from, which is
why a page shows the suggestion before anything starts.

A PATH IS TEXT THAT AN AGENT WROTE. It is only looked up, never opened, and one with `..` in it is a file nowhere. No process
is started here: a checkout is read off git's own files (`checkouts.py`), and whose a pull request is, is the caller's to say.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from tldrack.checkouts import checkout_root, repo_identity
from tldrack.findings import FindingSighting

#: A known place that is no served repository.
_ELSEWHERE = ""
#: A file's path with a directory and an extension, from the root of a repository, of the disk or of the home directory. Never
#: a part of a longer word or of a link.
_PATH_RE = re.compile(r"(?<![\w.@+/:~-])(?:~?/)?(?:[\w.@+-]+/)+[\w.@+-]*\.[A-Za-z0-9]{1,10}(?![\w/-])")

Served = Mapping[str, Mapping[str, Any]]


def suggested(
    reports: Iterable[FindingSighting],
    served: Served,
    directory_of: Mapping[str, str],
    repository_of_run: Callable[[str], str | None],
    repository_of_pull: Callable[[str], str | None],
) -> str | None:
    """The key of the served repository that these reports are about, or None. `served`: the worktree plugin's rows by key.
    `directory_of`: where each session that is still known works or worked, by its lineage.
    `repository_of_pull`: the key of the served repository that a pull request is in, by its link."""
    found: set[str | None] = set()
    paths: set[str] = set()
    for report in reports:
        pull, run = report.said.get("pull"), report.said.get("run")
        place = repository_of_pull(pull) if pull is not None else None
        if place is None and run is not None:
            place = repository_of_run(run["id"])
        if place is None:
            directory = directory_of.get(report.said["source"]["lineage"])
            place = repository_at(directory, served) if directory is not None else None
        found.add(place)
        paths.update(_paths(report.said))
    if None in found:
        holding = _holding(paths, served)
        if len(holding) != 1:
            return None
        found = (found - {None}) | holding
    only = found.pop() if len(found) == 1 else None
    return only if only in served else None


def repository_at(path: str, served: Served) -> str | None:
    """The served repository that holds this path, _ELSEWHERE when another one does, or None when none can be told. A worktree
    that was removed is still known by the directory that its repository's worktrees are in."""
    root = checkout_root(path) if os.path.exists(path) else None
    if root is not None:
        identity = repo_identity(root)
        return next((key for key, row in served.items() if repo_identity(_real(row["path"])) == identity), _ELSEWHERE)
    real = _real(path)
    bases = {key: [_real(row[name]) for name in ("path", "worktree_root") if row.get(name)] for key, row in served.items()}
    return next((key for key, held in bases.items() if any(real.startswith(f"{base}{os.sep}") for base in held)), None)


def _real(path: str) -> str:
    return os.path.realpath(os.path.expanduser(path))


def _paths(said: Mapping[str, Any]) -> set[str]:
    texts = [said["description"], said["impact"], said["next_check"], *(item["text"] for item in said["evidence"])]
    return {path for text in texts if text is not None for path in _PATH_RE.findall(text)}


def _holding(paths: set[str], served: Served) -> set[str]:
    """The served repositories in which every one of these paths is a file. No path is in none."""
    return {key for key in served if paths and all(_is_file_of(key, path, served) for path in paths)}


def _is_file_of(key: str, path: str, served: Served) -> bool:
    if ".." in path.split("/"):
        return False
    if path.startswith(("/", "~")):
        whole = os.path.expanduser(path)
        return os.path.isfile(whole) and repository_at(whole, served) == key
    return os.path.isfile(os.path.join(_real(served[key]["path"]), path))
