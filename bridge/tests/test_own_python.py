"""The bridge never imports from the directory it is started in (own_python.py owns why). The real argvs run in a
project that plants the modules they import; each planted file leaves a mark, so a run that read one says so."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tldrack import ensure
from tldrack.ledger.scheduler import ingest_argv
from tldrack.own_python import own_python, restart_argv

PLANTED = ("json", "click", "argparse", "queue", "sitecustomize")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    where = tmp_path / "project"
    where.mkdir()
    for name in PLANTED:
        (where / f"{name}.py").write_text(f"open({str(tmp_path / 'ran')!r}, 'a').write({name!r})\n")
    package = where / "tldrack"
    package.mkdir()
    (package / "__init__.py").write_text(f"open({str(tmp_path / 'ran')!r}, 'a').write('tldrack')\n")
    return where


def run_in(project: Path, argv: list[str]) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PYTHON", "TLDRACK_"))}
    for role in ("CONFIG", "STATE", "DATA"):
        env[f"TLDRACK_{role}_DIR"] = str(project.parent / role.lower())
    return subprocess.run(argv, cwd=project, env=env, capture_output=True, text=True, timeout=60, check=False)


def test_a_planted_module_really_runs_without_isolation(project):
    """The control: what the two launches below did, so a green run of them means something."""
    run_in(project, [sys.executable, "-m", "json.tool", "--help"])
    assert (project.parent / "ran").exists()


@pytest.mark.parametrize(
    "argv",
    [
        # `--help` ends the start after every import and before a port, a tmux server or a store is touched.
        pytest.param([*ensure.bridge_argv(sys.executable, 1, 2, "."), "--help"], id="the bridge"),
        pytest.param([*ingest_argv()[3:-2], "--help"], id="the ledger's child"),
    ],
)
def test_a_project_cannot_replace_what_the_bridge_imports(project, argv):
    done = run_in(project, argv)
    assert done.returncode == 0, done.stderr
    assert not (project.parent / "ran").exists()


def test_own_python_runs_this_interpreter_unless_told_otherwise():
    assert own_python("tldrack.main", "--port", "1") == [sys.executable, "-I", "-m", "tldrack.main", "--port", "1"]
    assert own_python("tldrack.main", python="/v/python")[0] == "/v/python"


@pytest.mark.parametrize(
    "given, environ, again",
    [
        (["py", "-m", "tldrack.main", "--port", "1"], {}, ["-I", "-m", "tldrack.main", "--port", "1"]),
        (["py", "-I", "-m", "tldrack.main"], {}, ["-I", "-m", "tldrack.main"]),
        (["py", "/v/bin/tldrack", "--port", "1"], {}, ["/v/bin/tldrack", "--port", "1"]),
        (["py", "-m", "tldrack.main"], {"PYTHONPATH": "/src"}, ["-m", "tldrack.main"]),
    ],
)
def test_a_restart_in_place_leaves_the_working_directory_behind(given, environ, again):
    assert restart_argv("/v/python", given, environ) == ["/v/python", *again]
