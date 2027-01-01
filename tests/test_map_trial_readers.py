"""Nothing outside the bridge reads what a trial of the project map collects: not Laya's training in `lab/`, no plugin, no script, no page.

Why nobody may: owned by `bridge/tldrack/project_map/metrics.py` — see the note there. The bridge's own modules are
`bridge/tests/test_map_metrics.py`'s. This half is the root's, because a bridge test that opened the other projects would have to run
on every change to any of them, and the root's tests always run.

It reads every tracked file but the documents, which may say what the tables are. A hit is a table's name, or an import of one of the
four modules that hold and answer the samples.

    uvx --from pytest==9.2.0 pytest -q tests/test_map_trial_readers.py
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PARTS = "(?:metrics|reply_sample|trial_routes|comparison)"
READS = re.compile(
    r"\bmap_trial_(?:readings|ratings|consents|followups)\b"
    rf"|\bproject_map\.{PARTS}\b"
    rf"|\bproject_map\s+import\s+(?:\([^)]*|[^\n(]*)\b{PARTS}\b"
)


def others() -> list[str]:
    """The tracked files that are neither the bridge's nor a document. This one holds the samples below."""
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.decode()
    here = Path(__file__).relative_to(ROOT).as_posix()
    return [
        name for name in out.split("\0") if name and name != here and not name.startswith("bridge/") and not name.endswith(".md")
    ]


def test_no_other_project_reads_what_a_trial_collects():
    names = others()
    for part in ("lab/", "plugins/", "scripts/", "ui/", "schemas/", "android/"):
        assert any(name.startswith(part) for name in names), f"{part} is not looked at"
    found = []
    for name in names:
        path = ROOT / name
        if path.is_file() and not path.is_symlink() and READS.search(path.read_bytes().decode("utf-8", "ignore")):
            found.append(name)
    assert not found, "these read what the operator let a trial collect for its own comparison alone:\n" + "\n".join(found)


@pytest.mark.parametrize(
    "line",
    [
        'conn.execute("SELECT kind FROM map_trial_followups")',
        "from tldrack.project_map.metrics import readings_in",
        "from tldrack.project_map import reply_sample",
        "from tldrack.project_map import (\n    wire,\n    trial_routes,\n)",
        'import_module("tldrack.project_map.metrics")',
    ],
)
def test_a_reader_is_found(line):
    assert READS.search(line)


@pytest.mark.parametrize(
    "line",
    ['_of("tldrack.project_map.card_prompt")', "from tldrack.project_map import wire\nimport metrics", "import './map-trial.ts'"],
)
def test_what_reads_none_of_it_is_left_alone(line):
    assert not READS.search(line)
