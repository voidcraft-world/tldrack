"""Exercise the secret gate without exposing scanner output."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scan_secrets as scan  # noqa: E402


def test_fixture_is_content_bound_and_counted(tmp_path):
    path = tmp_path / "sample"
    path.write_text("example\n")
    row = {"File": path.name, "StartLine": 1, "EndLine": 1, "RuleID": "example"}
    baseline = ["sample example " + hashlib.sha256(b"example").hexdigest()]
    assert list(scan.unexpected(tmp_path, [row, row], baseline)) == [row]
    path.write_text("replacement\n")
    assert list(scan.unexpected(tmp_path, [row], baseline)) == [row]


def test_snapshot_only_copies_tracked_bytes(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "file").write_text("file")
    (root / "link").symlink_to("private")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    (root / "private").write_text("never read")
    dest = tmp_path / "dest"
    assert scan.snapshot(root, dest) == 2
    assert (dest / "link").read_text() == "private"
    assert not (dest / "private").exists()


def test_report_is_metadata_only_and_errors_fail_closed(monkeypatch, capsys):
    row = {"File": "one", "StartLine": 1, "EndLine": 1, "RuleID": "demo", "Secret": "never-print-this"}

    def fake_snapshot(_root, tree):
        tree.mkdir()
        (tree / "one").write_text(row["Secret"])
        return 1

    monkeypatch.chdir(Path(__file__).resolve().parents[1])
    monkeypatch.setattr(scan, "snapshot", fake_snapshot)
    for code, expected in ((10, 1), (0, 2), (99, 2)):
        result = subprocess.CompletedProcess([], code, json.dumps([row]), row["Secret"])
        monkeypatch.setattr(scan.subprocess, "run", lambda *a, value=result, **kw: value)
        assert scan.main() == expected
        out, err = capsys.readouterr()
        assert row["Secret"] not in out + err
        assert ("demo" in out) == (expected == 1)
