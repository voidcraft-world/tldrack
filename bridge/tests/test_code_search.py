"""Local Git objects, two linked checkouts and a simulated search provider. No server needed."""

import json
import subprocess
from io import BytesIO

import pytest
from click.testing import CliRunner
from test_map_store import git, make_repository

from tldrack import code_cli, xerj


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = make_repository(tmp_path / "app")
    (root / "src").mkdir()
    (root / "src/a.py").write_text("def match_near():\n    return 42\n")
    (root / "usage.md").write_text("Call match_near() here.\n")
    (root / ".env").write_text("match_near\n")
    (root / "copy.py").symlink_to(root / "src/a.py")
    git("add", "-A", cwd=root)
    git("commit", "-qm", "Initial", cwd=root)
    monkeypatch.chdir(root)
    return root


def search(*args, expected=0):
    answer = CliRunner().invoke(code_cli.code_group, ["search", *args], catch_exceptions=False)
    assert answer.exit_code == expected, answer.output
    return answer.output


def test_definitions_worktree_and_git_overlay(repo, tmp_path, monkeypatch):
    for i in range(6):
        (repo / f"ab{i}.py").write_text("match()\n")
    git("add", "-A", cwd=repo)
    git("commit", "-qm", "More", cwd=repo)
    monkeypatch.setattr(code_cli, "FILES", 3)
    out = search("match_near", "--definition")
    assert "src/a.py:1" in out and "usage.md" not in out
    out = search("match_near")
    assert "usage.md:1" in out and "copy.py" not in out and ".env" not in out
    tree = tmp_path / "branch"
    git("worktree", "add", "-q", str(tree), cwd=repo)
    (tree / "usage.md").unlink()
    (tree / "src/a.py").write_text("def just_here(): pass\n")
    (tree / "extra.py").write_text("def just_here(): pass\n")
    monkeypatch.chdir(tree / "src")
    assert "No matching" in search("match_near")
    out = search("just_here")
    assert "src/a.py" in out and "extra.py" not in out
    git("add", "extra.py", cwd=tree)
    assert "extra.py" in search("just_here")
    (tree / "src/a.py").unlink()
    (tree / "src/a.py").symlink_to(repo / "src/a.py")
    assert "No matching" in search("match_near")
    assert code_cli.code_lookup(str(repo), "match_near", True) == {
        "rows": [{"path": "src/a.py", "line": 1, "text": "def match_near():"}],
        "cut": False,
    }


def test_references_stay_pinned(repo, tmp_path, monkeypatch):
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    monkeypatch.setenv("TLDRACK_CONFIG_DIR", str(tmp_path))
    file = tmp_path / "references.json"
    entry = {"root": str(repo), "commit": sha, "license": "MIT", "use": "ideas"}
    file.write_text(json.dumps({"paper": entry}))
    file.chmod(0o600)
    (repo / "src/a.py").write_text("def later(): pass\n")
    git("commit", "-am", "Later", cwd=repo)
    out = search("match_near", "--reference", "paper")
    assert sha in out and "MIT" in out and "ideas only" in out and "src/a.py" in out
    assert "No matching" in search("later", "--reference", "paper")
    assert "invalid reference" in search("later", "--reference", "missing", expected=1)
    file.write_text(json.dumps({"paper": {**entry, "commit": "HEAD"}}))
    assert "invalid reference" in search("later", "--reference", "paper", expected=1)
    file.chmod(0o644)
    assert "invalid reference" in search("later", "--reference", "paper", expected=1)


def test_search_provider_is_opt_in_and_never_returns_remote_text(repo, monkeypatch):
    requests = []
    response = json.dumps(
        {
            "hits": {
                "hits": [
                    {"_source": {"path": p, "body": "forged"}} for p in ("../other.py", "copy.py", "untracked.md", "usage.md")
                ]
            }
        }
    ).encode()

    class Local:
        status = 200

        def __init__(self, host, port, timeout):
            assert (host, port) == ("127.0.0.1", 9200) and timeout <= 2

        def request(self, method, path, body, headers):
            requests.append((method, path, json.loads(body)))

        def getresponse(self):
            out = BytesIO(response)
            out.status = self.status
            return out

        def close(self):
            pass

    monkeypatch.setattr(xerj.http.client, "HTTPConnection", Local)
    assert "match_near" in search("match_near") and not requests
    assert "single local index" in search("match_near", "--xerj-index", "../admin", expected=2)
    assert xerj.hints("/bad", "q") is None and not requests
    out = search("match_near", "--xerj-index", "current")
    assert "Xerj hints" in out and "usage.md" in out and "forged" not in out and "copy.py" not in out
    assert requests[0][:2] == ("POST", "/current/_search") and requests[0][2]["_source"] == ["path"]
    Local.status = 302
    assert "Xerj unavailable" in search("match_near", "--xerj-index", "current") and len(requests) == 2
    Local.status = 200
    for raw in (b"{", b"{}", b" " * 70000):
        response = raw
        assert xerj.hints("current", "q") is None

    def unavailable(*args, **kwargs):
        raise OSError

    monkeypatch.setattr(xerj.http.client, "HTTPConnection", unavailable)
    assert xerj.hints("current", "q") is None


def test_semantic_scan_visits_nonmatching_tracked_lines_and_local_edits(repo, monkeypatch):
    from tldrack import embeddings

    (repo / "usage.md").write_text("Puppies need a home.\n")
    (repo / "missing.md").write_text("Untracked file.\n")
    seen = []

    def scores(query, texts):
        seen.extend(texts)
        return [0.74 if "Puppies" in t else 0.01 for t in texts]

    monkeypatch.setattr(embeddings, "scores", scores)
    assert "No matching" in search("dog adoption") and not seen
    result = search("dog adoption", "--semantic")
    assert "[usage.md:1] semantic 0.74" in result
    assert "Untracked" not in str(seen) and "copy.py" not in result
    assert sum("match_near" in text for text in seen) == 1
    monkeypatch.setattr(embeddings, "scores", lambda *_: None)
    assert "MiniLM skipped" in search("Puppies", "--semantic")
    assert "Puppies" in search("Puppies", "--semantic")
