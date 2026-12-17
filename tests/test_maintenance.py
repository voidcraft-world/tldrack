"""Maintenance findings from synthetic, never executed project files."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from maintenance import inventory


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)

    def write(name, text):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        subprocess.run(["git", "add", name], cwd=tmp_path, check=True)

    return write


def test_history_dates_the_annotation_not_the_file(tmp_path, repo):
    def commit(at):
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.org",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-qm",
                "edit",
            ],
            cwd=tmp_path,
            check=True,
            env={**os.environ, "GIT_AUTHOR_DATE": at, "GIT_COMMITTER_DATE": at},
        )

    old = "# TODO review after migration\n"
    repo("task.py", old)
    assert inventory(tmp_path)["Stale TODOs"] is None
    commit("2000-01-01T00:00:00Z")
    repo("task.py", old + "pass\n" * 500)
    repo("other.ts", "// FIXME review\n")
    commit("2000-01-02T00:00:00Z")
    repo("task.py", old + "pass\n" * 500 + "# FIXME brand new\n")
    data = inventory(tmp_path)
    assert {location for location, _ in data["Stale TODOs"]} == {"task.py:1", "other.ts:1"}
    assert data["Large file growth"] == [("task.py", "+500 lines · 502 now · 1 commit")]


def test_only_tracked_asset_references_and_expired_exceptions(tmp_path, repo):
    repo("used.svg", "")
    repo("lost.webp", "")
    repo("main.css", "body { background-image: url(used.svg) }")
    repo("page.html", '<link href="main.css">')
    (tmp_path / "scratch.md").write_text("lost.webp")
    (tmp_path / "alias.md").symlink_to("scratch.md")
    subprocess.run(["git", "add", "alias.md"], cwd=tmp_path, check=True)
    repo("osv-scanner.toml", "[[IgnoredVulns]]\nignoreUntil = 2001-01-01\n[[IgnoredVulns]]\nignoreUntil = 2999-01-01\n")
    repo("sample.py", "pass  # dupe-ok: until:2001-01-01 review\n# dupe-ok: until:2999-01-01 review\n")
    data = inventory(tmp_path)
    assert data["Orphaned assets"] == [("lost.webp", "No literal filename reference")]
    assert {p for p, _ in data["Expired exceptions"]} == {"osv-scanner.toml", "sample.py:1"}


def test_consumer_and_documentation_drift(tmp_path, repo):
    repo("bridge/tldrack/features.py", "BRIDGE_FEATURES: tuple = (Feature(READ), Feature(OLD))\n")
    repo(
        "bridge/tldrack/settings.py",
        '''"""| `kept` | works |
| `stale` | removed |
"""
class Settings:
    kept: str
    added: int
''',
    )
    repo("bridge/README.md", 'settings.json: "typo": false\nTLDRACK_DOCUMENTED, TLDRACK_OBSOLETE')
    repo(
        "bridge/tldrack/main.py",
        """raise RuntimeError("scanner must not import this")
switches.on(READ)
KEY = "TLDRACK_SILENT"
value = os.environ.get(KEY, "unreported-default")
other = os.getenv("TLDRACK_DOCUMENTED")
""",
    )
    repo("tests/test_example.py", "switches.on(OLD)")
    data = inventory(tmp_path)
    assert data["Feature switches"] == [("bridge/tldrack/features.py:1", "OLD has no static .on() consumer")]
    assert len(data["Settings drift"]) == 3
    assert len(data["Environment docs"]) == 2
    assert "TLDRACK_SILENT" in str(data["Environment docs"])
    assert "TLDRACK_OBSOLETE" in str(data["Environment docs"])
    assert "unreported-default" not in str(data)


def test_click_options_are_command_specific(tmp_path, repo):
    repo(
        "bridge/tldrack/main.py",
        """@click.group()
def main(): pass
@main.command()
@click.option("--global-only")
def start(): pass
""",
    )
    repo(
        "bridge/tldrack/plan_cli.py",
        """plan_option = click.option("--file")
def rev_option(fn): return click.option("--rev")(fn)
@click.group(name="plan")
def commands(): pass
@commands.command("check")
@plan_option
@rev_option
@click.option("--fast/--slow")
def check_file(): pass
""",
    )
    repo(
        "README.md",
        """tldrack runs locally.
Use `tldrack plan check --file example --rev 1 --slow`.
```bash
tldrack plan check --global-only
tldrack plan missing
```
Also `tldrack removed`.
""",
    )
    assert inventory(tmp_path)["CLI docs"] == [
        ("README.md:4", "Unknown option --global-only on plan check"),
        ("README.md:5", "Unknown command plan missing"),
        ("README.md:7", "Unknown command removed"),
    ]


def test_test_markers_and_duplicates_respect_scope(tmp_path, repo):
    repo(
        "tests/test_work.py",
        """@pytest.mark.skipif(cold, reason="private")
def test_first(): pass
async def test_first(): pass
class TestOther:
    @pytest.mark.xfail
    def test_first(self): pass
""",
    )
    repo(
        "ui/tests/one.test.ts",
        """describe("A", () => {
    test.skip("label", run)
    test("label", run)
})
describe("B", () => {
    test("label", run)
})
""",
    )
    data = inventory(tmp_path)
    assert {p for p, _ in data["Duplicate tests"]} == {"tests/test_work.py:3", "ui/tests/one.test.ts:3"}
    assert {s for _, s in data["Skip and xfail markers"]} == {"skipif", "xfail", "skip"}
    assert "private" not in str(data)
