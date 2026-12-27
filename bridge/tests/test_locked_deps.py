"""locked_deps.py: what the lock pins at run time, and what this environment holds of it."""

import sys
from pathlib import Path

import pytest

from tldrack import locked_deps
from tldrack.locked_deps import Drift, drift, pinned, sync_commands

REPO = Path(__file__).resolve().parents[2]

LOCK = """version = 1
requires-python = ">=3.10"

[[package]]
name = "core"
version = "2.0.0"
source = { registry = "https://pypi.org/simple" }
dependencies = [
    { name = "deep" },
    { name = "windows-only", marker = "sys_platform == 'win32'" },
]
wheels = [
    { url = "https://example.test/core.whl", hash = "sha256:00", size = 1 },
]

[[package]]
name = "deep"
version = "1.10.0"

[[package]]
name = "split"
version = "1.0.0"
resolution-markers = [
    "python_full_version < '3.11'",
]

[[package]]
name = "split"
version = "2.0.0"

[[package]]
name = "test-tool"
version = "9.0.0"

[[package]]
name = "tldrack"
version = "0.1.0"
source = { editable = "." }
dependencies = [
    { name = "core" },
    { name = "split", version = "1.0.0", source = { registry = "https://pypi.org/simple" }, marker = "python_full_version < '3.11'" },
    { name = "split", version = "2.0.0", source = { registry = "https://pypi.org/simple" }, marker = "python_full_version >= '3.11'" },
]

[package.dev-dependencies]
dev = [
    { name = "test-tool" },
]

[[package]]
name = "windows-only"
version = "3.0.0"
"""
HELD = {"core": "2.0.0", "deep": "1.10.0", "split": "2.0.0"}


@pytest.fixture
def root(tmp_path):
    (tmp_path / "bridge").mkdir()
    (tmp_path / "bridge" / "uv.lock").write_text(LOCK)
    return tmp_path


def test_what_is_pinned_is_what_the_bridge_imports_and_what_that_does(root):
    assert pinned(LOCK) == {
        "core": ({"2.0.0"}, True),
        "deep": ({"1.10.0"}, True),
        "split": ({"1.0.0", "2.0.0"}, False),
        "windows-only": ({"3.0.0"}, False),
    }
    assert drift(root, HELD.get) == []


@pytest.mark.parametrize(
    ("change", "found", "behind"),
    [
        ({"core": "1.9.9"}, Drift("core", "1.9.9", "2.0.0"), True),
        ({"deep": "1.9.0"}, Drift("deep", "1.9.0", "1.10.0"), True),  # numbers, not text
        ({"core": None}, Drift("core", None, "2.0.0"), True),
        ({"core": "2.1"}, Drift("core", "2.1", "2.0.0"), False),
        ({"core": "2.0.0rc1"}, Drift("core", "2.0.0rc1", "2.0.0"), True),
        ({"windows-only": "2.0.0"}, Drift("windows-only", "2.0.0", "3.0.0"), True),
        ({"split": "0.9"}, Drift("split", "0.9", "2.0.0"), True),
    ],
)
def test_a_package_that_is_not_as_pinned_is_named(root, change, found, behind):
    (got,) = drift(root, {**HELD, **change}.get)
    assert got == found and got.behind is behind
    assert found.name in str(got) and found.locked in str(got)


def test_a_lock_that_cannot_be_read_asks_for_nothing(tmp_path, root):
    (root / "bridge" / "uv.lock").write_text("not a lock")
    assert drift(root, {}.get) == [] and drift(tmp_path / "nowhere", {}.get) == []


def test_this_checkouts_own_lock_is_read_and_names_what_pyproject_asks_for():
    """The parser reads uv's layout, so uv changing it must fail here and not ask for nothing in silence."""
    needs = pinned((REPO / "bridge" / "uv.lock").read_text())
    assert {"click", "voidcraft-world-bridge"} <= {name for name, (_versions, required) in needs.items() if required}
    assert "pytest" not in needs, "a test tool is not what the bridge runs on"
    assert [package for package in drift(REPO) if package.behind] == [], "the suite runs on the lock"


def test_the_lock_is_installed_by_hash_into_the_python_that_runs(tmp_path):
    (sync,) = sync_commands("/x/uv", tmp_path, project_venv=True, exported=tmp_path / "r.txt")
    assert sync == ["/x/uv", "sync", "--locked", "--project", str(tmp_path / "bridge")]
    export, install = sync_commands("/x/uv", tmp_path, project_venv=False, exported=tmp_path / "r.txt")
    assert {"--locked", "--no-default-groups", "--no-emit-project"} <= set(export)
    assert install[:5] == ["/x/uv", "pip", "install", "--python", sys.executable] and "--require-hashes" in install
    assert export[-1] == install[-1] == str(tmp_path / "r.txt")


def test_the_project_environment_is_known_by_its_place(tmp_path, monkeypatch):
    monkeypatch.setattr(locked_deps.sys, "prefix", str(tmp_path / "bridge" / ".venv"))
    assert locked_deps.runs_project_venv(tmp_path) and not locked_deps.runs_project_venv(tmp_path / "other")
