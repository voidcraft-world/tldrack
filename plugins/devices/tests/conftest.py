import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


import pytest


@pytest.fixture(autouse=True)
def _no_state_dir(monkeypatch):
    """A test never reads or writes the bridge's real history: an agent's shell carries the live state directory."""
    monkeypatch.delenv("TLDRACK_STATE_DIR", raising=False)
