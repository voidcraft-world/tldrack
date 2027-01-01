import subprocess
from types import SimpleNamespace

import pytest


def git(root, *args):
    identity = ["-c", "user.email=t@example.com", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(root), *identity, *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    """A small repository with one change since its commit, and two files git does not track."""
    root = tmp_path / "garden"
    files = {
        "src/a.ts": "one\ntwo\nthree\n",
        "src/b.py": "x = 1",
        "src/tabs.ts": "\tindented\r\n" + "y" * 900 + "\n",
        "docs/README.md": "# hi\n\nbody\n",
        "vendor/lib.js": "v\n" * 50,
        ".env": "PLACEHOLDER=1\n",
    }
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    (root / "pic.png").write_bytes(b"\x89PNG" + b"\x00" * 64)
    (tmp_path / "outside.ts").write_text("outside\n")
    (root / "src/link.ts").symlink_to(tmp_path / "outside.ts")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    (root / "src/a.ts").write_text("one\ntwo\nthree\nfour\n")
    (root / "untracked.ts").write_text("never\n")
    return root


@pytest.fixture
def context_for():
    def build(*directories, start_dir=""):
        saved = [{"label": f"Saved {path.name}", "path": str(path)} for path in directories]
        return SimpleNamespace(start_dir=str(start_dir), saved_directories=lambda: saved)

    return build
