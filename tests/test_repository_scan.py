"""End-to-end planted findings for the portable repository scan."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCANNER = Path(__file__).resolve().parents[1] / "scripts" / "repository_scan.py"
if not SCANNER.exists():
    SCANNER = SCANNER.parents[1] / "repository_scan.py"


class RepositoryScanTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def scan(self, expected, *args):
        result = subprocess.run(
            [sys.executable, str(SCANNER), "--json", *args], cwd=self.root, capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, expected, result.stderr or result.stdout)
        return json.loads(result.stdout) if result.stdout else {}

    def test_local_links(self):
        (self.root / "page one.md").write_text("# Foo Bar\n# Foo Bar\n")
        (self.root / "guide.md").write_text(
            "[target](page%20one.md#foo-bar-1) [wrong](page%20one.md#old) [image](lost.png)\n"
            "[web](https://example.org) `[sample](fake)`\n~~~\n[example](fake)\n~~~\n"
        )
        self.git("add", ".")
        findings = self.scan(3, "--strict-links")
        self.assertEqual(findings["broken-link"], [["guide.md", 1, "lost.png"]])
        self.assertEqual(findings["missing-anchor"], [["guide.md", 1, "page one.md#old"]])
        self.scan(1)

    def test_local_deletion_and_parentheses(self):
        (self.root / "guide.md").write_text("[link](figure(1).png)")
        target = self.root / "figure(1).png"
        target.touch()
        self.git("add", ".")
        self.scan(0, "--strict-links")
        target.unlink()
        self.scan(3, "--strict-links")

    def commit_together(self, *names):
        for i in range(10):
            for name in names:
                with (self.root / name).open("a") as f:
                    f.write("\n")
            self.git("add", ".")
            self.git(
                "-c", "user.name=Test", "-c", "user.email=test@example.org", "-c", "commit.gpgsign=false", "commit", "-qm", str(i)
            )

    def test_python_and_history(self):
        (self.root / "lib.py").write_text("def _old(): pass\ndef _used(): pass\n")
        (self.root / "reader.py").write_text("from lib import _used\n")
        self.git("add", ".")
        self.assertEqual(self.scan(1)["unused-private"], [["lib.py", 1, "_old"]])
        self.commit_together("reader.py", "app.ts")
        findings = self.scan(1, "--history")
        self.assertEqual(findings["co-change"], [["app.ts", "reader.py", 10, 10]])
        self.assertEqual(len(findings["hotspot"]), 2)

    def test_history_alone_is_context_not_a_finding(self):
        self.commit_together("reader.py", "app.ts")
        findings = self.scan(0, "--history")
        self.assertEqual(len(findings["hotspot"]), 2)
        result = subprocess.run(
            [sys.executable, str(SCANNER), "--history"], cwd=self.root, capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("INFO", result.stdout)
        self.assertNotIn("REVIEW", result.stdout)

    def test_only_io_the_loop_repeats_unchanged_is_reported(self):
        (self.root / "lib.py").write_text(
            "for p in paths:\n"
            "    p.read_text()\n"  # one read per item: what the loop is for
            "    text = settings.read_text()\n"  # line 3: the same file on every pass
            "    if p.suffix:\n"
            "        notes.read_text()\n"  # the loop picks which items get it
            "    if verbose:\n"
            "        log.write_text(text)\n"  # uses what the loop assigned
            "    for line in lines:\n"
            "        p.read_bytes()\n"  # line 9: unchanged across the inner loop
            "for _ in range(3):\n"
            "    lock.read_text()\n"  # a fixed number of tries
            "while waiting:\n"
            "    lock.read_text()\n"  # a poll
        )
        self.git("add", ".")
        self.assertEqual(self.scan(1)["loop-io"], [["lib.py", 3, "read_text"], ["lib.py", 9, "read_bytes"]])

    def test_tables_show_blocking_locations_and_preserve_status(self):
        (self.root / "guide.md").write_text("[lost](missing.md)")
        self.git("add", ".")
        for flags, code in [(["--strict-links"], 3), (["--details"], 1)]:
            result = subprocess.run(
                [sys.executable, str(SCANNER), *flags], cwd=self.root, capture_output=True, text=True, check=False
            )
            self.assertEqual(result.returncode, code)
            self.assertIn("Broken links", result.stdout)
            self.assertIn("guide.md:1", result.stdout)
            self.assertIn("missing.md", result.stdout)
            self.assertNotIn("broken-link:", result.stdout)

    def test_clean_and_incomplete(self):
        self.scan(2)
        path = self.root / "one.py"
        path.write_text("pass\n")
        self.git("add", ".")
        self.scan(0)
        path.write_text("def broken(")
        self.scan(2)


if __name__ == "__main__":
    unittest.main()
