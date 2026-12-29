"""scripts/project_reads.py: the dependencies between projects, read from an invented tree and held to this one."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import project_reads
from project_reads import UNREAD_NS, Tree
from projects import ROOT, find_projects

FILES = {
    "app/pyproject.toml": "[project]\nname = 'app'\n",
    "app/core/__init__.py": "",
    "app/NOTES.md": "",
    "lib/pyproject.toml": "[project]\nname = 'lib'\n",
    "lib/kit/__init__.py": "",
    "lib/kit/deep.py": "",
    "web/package.json": '{"dependencies": {"shared": "file:../shared"}}',
    "web/src/a.ts": "",
    "shared/package.json": "{}",
    "shared/keys.json": "{}",
    "data/one.json": "{}",
    "docs/guide.md": "",
}


def reads(tmp_path: Path, **extra: str) -> project_reads.Reads:
    """What `app` reads, with one more file of its own whose text is given."""
    files = {**FILES, **{f"app/{name.replace('__', '.')}": text for name, text in extra.items()}}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return Tree(tmp_path, files).reads["app"]


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ('from pathlib import Path\nX = Path(__file__).resolve().parents[1] / "docs" / "guide.md"', ["docs/guide.md"]),
        ('R = Path(__file__).parent.parent\nD = R / "data"\nopen(D / "one.json")', ["data/**", "data/one.json"]),
        ('R = Path(__file__).parents[1]\nfor p in (R / "shared").glob("*"): ...', ["shared/ (its listing)"]),
        ('open("shared/keys.json")', ["shared/keys.json"]),
        ('os.path.join(R, "shared", "keys.json")', ["shared/keys.json"]),
        ("import kit.deep", ["lib/kit/**"]),
        ("from kit import deep", ["lib/kit/**"]),
        ('def test(tmp_path): (tmp_path / "docs" / "guide.md").write_text("")', []),
        ('"""See docs/guide.md."""\n# and data/one.json', []),
        ('open("docs/no-such.md")', []),
        ("import json, core", []),
        ('R = Path(__file__).parent\nopen(R / "NOTES.md")', ["app/NOTES.md"]),
        ('from core import HOME\nopen(HOME / "NOTES.md")', ["app/NOTES.md"]),
    ],
    ids=[
        *("parents", "named-place", "a-project-is-a-listing", "string", "join", "import", "import-from"),
        *("invented-tree", "prose", "untracked", "own-package", "own-document", "own-document-by-name"),
    ],
)
def test_what_a_python_file_reads(tmp_path, source, found):
    assert reads(tmp_path, x__py=source).lines() == found


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("readFileSync('../shared/keys.json')", ["shared/keys.json"]),
        ("join(REPO, 'data', 'one.json')", ["data/one.json"]),
        ("import x from '../docs/guide.md?raw'", ["docs/guide.md"]),
        ("// see ../shared/keys.json, '../shared/keys.json'\n/* '../data/one.json' */", []),
    ],
    ids=["climb", "join", "query", "comment"],
)
def test_what_a_script_reads(tmp_path, source, found):
    assert reads(tmp_path, x__ts=source).lines() == found


def test_a_linked_package_counts_whole_and_a_walked_one_by_its_listing(tmp_path):
    reads(tmp_path)
    web = Tree(tmp_path, FILES).reads["web"]
    assert web.trees == {"shared"} and web.holds("shared/keys.json")
    walked = project_reads.Reads(listings={"shared"})
    assert walked.holds("shared/new.json", listed=True) and not walked.holds("shared/keys.json")


def test_a_manifest_may_name_what_the_source_cannot_say(tmp_path):
    manifest = "[project]\nname = 'app'\n[tool.tldrack]\nreads = ['lib/*/deep.py']\n"
    assert reads(tmp_path, pyproject__toml=manifest).holds("lib/kit/deep.py")
    with pytest.raises(ValueError, match="list of tracked paths"):
        reads(tmp_path, pyproject__toml="[tool.tldrack]\nreads = [3]\n")


@pytest.fixture
def checkout(tmp_path: Path) -> Tree:
    reads(tmp_path, x__py='open("shared/keys.json")')
    for name in FILES.keys() | {"app/x.py"}:
        os.utime(tmp_path / name, (1_700_000_000, 1_700_000_000))  # older than git's index, as after any install step
    (tmp_path / ".first").symlink_to("docs")  # the first name of the tree, and a directory behind it
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    tree = Tree(tmp_path)
    try:
        project_reads.mark(tree)
    except RuntimeError:
        pytest.skip("this filesystem keeps no access times")
    return tree


def test_a_file_a_suite_opened_that_would_not_select_it_is_named(checkout):
    subprocess.run(
        [sys.executable, "-c", "open('shared/keys.json').read(); open('app/x.py').read()"], cwd=checkout.root, check=True
    )
    assert project_reads.check(checkout, "app") == []
    project_reads.mark(checkout)  # the reader itself opened the projects' source just now
    subprocess.run([sys.executable, "-c", "open('data/' + 'one.json').read()"], cwd=checkout.root, check=True)
    assert project_reads.check(checkout, "app") == ["data/one.json"]


def test_marking_leaves_git_nothing_to_report(checkout):
    changed = subprocess.run(["git", "diff", "--name-only"], cwd=checkout.root, capture_output=True, text=True, check=True).stdout
    assert changed == "" and os.stat(checkout.root / "data/one.json").st_atime_ns == UNREAD_NS


def test_a_check_with_no_mark_before_it_is_an_error_never_a_pass(checkout):
    for name in checkout.files:
        os.utime(checkout.root / name)
    with pytest.raises(RuntimeError, match="was `--mark` run"):
        project_reads.opened(checkout)


def test_the_dependencies_everyone_knows_are_read_from_this_tree():
    tree = Tree(ROOT)
    assert set(tree.projects) >= {project.rel() for project in find_projects()} | {"android"}
    assert tree.reads["lab"].holds("bridge/tldrack/main.py") and tree.reads["lab"].holds("plugins/laya/laya_bridge/__init__.py")
    assert tree.reads["ui"].holds("schemas/src/index.ts")
    assert tree.reads["bridge"].holds("schemas/tests/fixtures/snapshot-keys.json")
    assert not tree.reads["plugins/worktree"].holds("bridge/tldrack/main.py")
