"""CodeQL's rule on a host looked for inside a URL (scripts/url_checks.py), on planted samples and on this tree."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import url_checks

ROOT = Path(__file__).resolve().parents[1]
HOST = "git" + "hub.com"  # in two parts, so that no sample below is one in this file


@pytest.mark.parametrize(
    "name, line, found",
    [
        ("a.py", "assert '{h}' in url", True),
        ("a.py", "assert 'https://{h}/' in url", True),
        ("a.py", "assert 'https://rack.example' in page", True),
        ("a.py", "ok = url.startswith('https://{h}')", True),
        ("a.py", "ok = host.endswith('{h}')", True),
        ("a.py", "assert 'https://{h}/o/r/pull/7' in url", False),
        ("a.py", "ok = url.startswith('https://{h}/')", False),
        ("a.py", "ok = host.endswith('.{h}')", False),
        ("a.py", "assert url == 'https://{h}'", False),
        ("a.py", "assert 'README.md' in names and 'a.b' in text", False),
        ("a.ts", "expect(url.includes('{h}')).toBe(true)", True),
        ("a.vue", 'if (url.includes(\n  "https://{h}/o/r"\n)) go()', True),
        ("a.mjs", "url.startsWith(`https://{h}`)", True),
        ("a.ts", "url.startsWith('https://{h}/')", False),
        ("a.ts", "url.startsWith('http://rack.example:7682')", False),
        ("a.ts", "new URL(url).host.endsWith('.{h}')", False),
        ("a.ts", "expect(new URL(url).host).toBe('{h}')", False),
        ("a.md", "url.includes('{h}')", False),
    ],
)
def test_the_rule_is_codeqls(name, line, found):
    assert bool(url_checks.checks(name, line.replace("{h}", HOST))) is found


def test_a_finding_names_its_line_and_what_to_do_and_an_unstaged_file_counts(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "test_new.py").write_text(f"url = make()\nassert '{HOST}' in url\n")
    ran = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "url_checks.py")], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert ran.returncode == 1 and ran.stdout.startswith("test_new.py:2: ") and "compare the host" in ran.stdout


def test_this_tree_has_none():
    ran = subprocess.run([sys.executable, "scripts/url_checks.py"], cwd=ROOT, capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stdout + ran.stderr
