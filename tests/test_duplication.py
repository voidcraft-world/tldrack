"""Small planted repeats for each duplicate detector."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import duplication as dup


def test_pairs_collapse_to_one_group():
    def pair(left, right):
        return {"fragment": "shared", "firstFile": {"name": left, "start": 1}, "secondFile": {"name": right, "start": 3}}

    (group,) = dup._group_clones([pair("a", "b"), pair("a", "c")])
    assert group.locations == ("a:1", "b:3", "c:3")


def test_messages_are_local_and_test_sources_are_excluded(tmp_path):
    line = 'print("could not open the settings")\n'
    (tmp_path / "a.py").write_text(line * 2)
    (tmp_path / "b.py").write_text(line)
    (tmp_path / "test_a.py").write_text(line * 3)
    (tmp_path / "panel.vue").write_text('<script lang="ts">\n' + 'console.warn("cannot reach the bridge");\n' * 2 + "</script>")
    found = dup.find_duplicate_literals(tmp_path).findings
    assert [(item.path, item.lines) for item in found] == [("a.py", (1, 2)), ("panel.vue", (2, 3))]


def test_cross_file_comments_and_expiry(tmp_path):
    text = "# Keep the original selection until the reply arrives.\n# Dropping it while a request is pending would\n# discard the last known session on a timeout.\n"
    (tmp_path / "first.py").write_text(text)
    (tmp_path / "next.py").write_text(text.replace("pending", "running"))
    (match,) = dup.find_duplicate_prose(tmp_path).findings
    assert 0.75 <= match.similarity < 1
    (tmp_path / "last.py").write_text("# dupe-ok: until:2026-03-01 migration\n")
    assert not dup.scan_accept_markers(tmp_path, today=date(2026, 3, 1)).expired
    assert len(dup.scan_accept_markers(tmp_path, today=date(2026, 3, 2)).expired) == 1


def test_missing_tool_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        dup.run_jscpd(tmp_path)


def test_vue_blocks_keep_source_lines_and_comment_rules():
    source = """<SCRIPT setup>
    // First
    console.warn("Keep this case")
</SCRIPT>
<style scoped>
    // ignored
    /* Theme */
</style>
<script
    lang="ts">// Second
</script>
<STYLE>/* ignored */</STYLE>
<style>/* Footer */</style>
<script>console.warn("unfinished")
<style>/* unfinished */"""
    assert dup.extract_js_literals(source, is_vue=True) == [("Keep this case", 3)]
    assert dup.extract_comment_blocks(source, ".vue") == [
        (2, 1, " First"),
        (10, 1, " Second"),
        (7, 1, " Theme "),
        (13, 1, " Footer "),
    ]


@pytest.mark.parametrize("tag", ["script", "style"])
def test_missing_end_of_vue_opening_tag(tag):
    assert dup.extract_comment_blocks(f"<{tag}", ".vue") == []
