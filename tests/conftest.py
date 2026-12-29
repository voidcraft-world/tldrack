"""One share of the root's own tests, when `scripts/projects.py --root-tests` asks for one.

`TLDRACK_TEST_SHARE=2/4` keeps the tests whose id falls in that share, by the hash that deals out every other shard
(`projects.Shard`): each test is in exactly one. Without it, every test runs.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from projects import SHARE_ENV, Shard


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    asked = os.environ.get(SHARE_ENV)
    if not asked:
        return
    share = Shard.parse(asked)
    config.hook.pytest_deselected(items=[item for item in items if not share.holds(item.nodeid)])
    items[:] = [item for item in items if share.holds(item.nodeid)]
