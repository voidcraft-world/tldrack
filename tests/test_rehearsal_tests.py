"""The test adapter runs only in the rehearsal checkout, with the same project readers as CI."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import rehearsal_tests as adapter
from project_reads import Tree
from select_checks import Change


def test_changed_project_and_its_external_reader():
    projects, tests = adapter.suites(
        Tree(), [Change("plugins/devices/devices_plugin/disk.py"), Change("scripts/development_eval.py")]
    )
    assert {"bridge", "plugins/devices"} <= {p.rel() for p in projects}
    assert tests == ["tests/test_development_eval.py"]


def test_no_programs_run_in_the_source_checkout(monkeypatch):
    monkeypatch.delenv("TLDRACK_REHEARSAL_ROOT", raising=False)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("started a program"))
    with pytest.raises(SystemExit, match="rehearse"):
        adapter.main("a" * 40)


def test_a_doc_alone_is_no_test():
    assert adapter.suites(Tree(), [Change("docs/TESTING.md")]) == ([], [])
