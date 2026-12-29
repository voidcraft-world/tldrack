"""A share of the root's own tests, when CI asks for one: owned by scripts/projects.py — see the note there."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import projects


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    projects.keep_share(items)
