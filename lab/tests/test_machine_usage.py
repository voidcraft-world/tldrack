"""What the machine has left (laya_lab/machine_usage.py `room`): how each figure is read. Every reading is invented. What a
process used: test_decision_perf.py."""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from laya_lab import machine_usage

#: `vm_stat` with 1 GB free, 2 GB of file cache and half a GB that is purgeable. All the rest is somebody's.
VM_STAT = """Mach Virtual Memory Statistics: (page size of 10000 bytes)
Pages free:                                  100000.
Pages active:                                900000.
Pages inactive:                              800000.
Pages speculative:                            30000.
Pages wired down:                            400000.
Pages purgeable:                              50000.
"Translation faults":                     123456789.
Pages purged:                                777777.
File-backed pages:                           200000.
Anonymous pages:                             700000.
"""


@pytest.fixture
def a_mac(monkeypatch):
    """`a_mac(text)`: `vm_stat` says so."""

    def says(text: str) -> None:
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(machine_usage.subprocess, "run", lambda *_a, **_k: SimpleNamespace(stdout=text))

    return says


def test_free_is_what_no_program_would_miss(a_mac):
    a_mac(VM_STAT)
    assert machine_usage.free_memory_gb() == pytest.approx(3.5)


@pytest.mark.parametrize("line", ["Pages free", "File-backed pages", "Pages purgeable", "Mach Virtual"])
def test_a_figure_that_is_not_there_is_never_guessed(a_mac, line):
    a_mac("".join(row for row in VM_STAT.splitlines(keepends=True) if not row.startswith(line)))
    assert machine_usage.free_memory_gb() is None


def test_a_vm_stat_that_does_not_run_is_no_figure(monkeypatch):
    def fail(*_a, **_k):
        raise subprocess.TimeoutExpired("vm_stat", 2)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(machine_usage.subprocess, "run", fail)
    assert machine_usage.free_memory_gb() is None


def test_this_machine_can_be_read():
    found = machine_usage.room()
    assert found.free_gb is not None and found.free_gb > 0
    assert found.pressure in (1, 2, 4)
    assert found.load is not None and found.load >= 0
