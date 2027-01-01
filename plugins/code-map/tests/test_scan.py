import pytest
from code_map.classify import classify, is_vendored
from code_map.scan import MAX_COUNT_BYTES, ScanError, count_lines, repository_root, scan_repository
from conftest import git


def test_only_tracked_files_are_rows_and_a_link_is_not_followed(repo):
    body = scan_repository(repo)
    rows = {row["path"]: row for row in body["files"]}
    assert set(rows) == {".env", "docs/README.md", "pic.png", "src/a.ts", "src/b.py", "src/tabs.ts", "vendor/lib.js"}
    assert rows["src/a.ts"] == {
        "path": "src/a.ts",
        "bytes": 19,
        "lines": 4,
        "kind": "source",
        "lang": "ts",
        "vendored": False,
        "modified": True,
    }, "the file on disk, not the one in HEAD"
    assert rows["src/b.py"]["lines"] == 1 and not rows["src/b.py"]["modified"]
    assert rows["pic.png"]["lines"] is None and rows[".env"]["lines"] is None
    assert rows["vendor/lib.js"]["vendored"]
    assert body["branch"] == "main" and body["sha"]


def test_a_renamed_file_is_modified_and_a_deleted_one_is_gone(repo):
    git(repo, "mv", "src/b.py", "src/c.py")
    (repo / "docs/README.md").unlink()
    rows = {row["path"]: row["modified"] for row in scan_repository(repo)["files"]}
    assert rows["src/c.py"] and rows["src/a.ts"] and not rows["src/tabs.ts"]
    assert "src/b.py" not in rows and "docs/README.md" not in rows


def test_lines_count_a_last_line_with_no_newline(tmp_path):
    path = tmp_path / "f"
    for text, lines in (("", 0), ("a", 1), ("a\n", 1), ("a\nb", 2)):
        path.write_text(text)
        assert count_lines(path, len(text)) == lines
    assert count_lines(path, MAX_COUNT_BYTES + 1) is None
    assert count_lines(tmp_path / "gone", 1) is None


def test_the_root_is_the_top_of_the_work_tree(repo, tmp_path):
    assert repository_root(repo / "src") == repo.resolve()
    assert repository_root(tmp_path) is None and repository_root(tmp_path / "missing") is None
    with pytest.raises(ScanError):
        scan_repository(tmp_path)


def test_a_path_names_its_kind_and_language():
    assert classify("src/types.d.ts") == ("source", "ts")
    assert classify("a/Dockerfile") == ("config", "docker")
    assert classify("a/package-lock.json") == ("data", "lock")
    for secret in (".env", "app/.env.local", "prod.env", ".npmrc"):
        assert classify(secret)[0] == "other", "sized, never read"
    assert is_vendored("web/public/lib.js") and not is_vendored("public")
