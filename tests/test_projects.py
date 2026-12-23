"""scripts/projects.py: what a project is, for CI's matrix and the edit hook alike."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import projects
from projects import ROOT, Project, Shard, find_projects, projects_of, python_runs


def make_tree(root: Path) -> None:
    (root / "bridge").mkdir()
    (root / "bridge" / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    (root / "bridge" / "src").mkdir()
    (root / "ui" / "node_modules" / "dep").mkdir(parents=True)
    (root / "ui" / "package.json").write_text(json.dumps({"scripts": {"test": "node --test"}}))
    (root / "ui" / "node_modules" / "dep" / "package.json").write_text("{}")
    (root / "schemas").mkdir()
    (root / "schemas" / "package.json").write_text("{}")
    (root / "both").mkdir()
    (root / "both" / "package.json").write_text("{}")
    (root / "both" / "pyproject.toml").write_text("")
    (root / "pyproject.toml").write_text("")  # the root is never a project


def test_find_projects_skips_the_root_and_installed_dependencies(tmp_path):
    make_tree(tmp_path)
    found = sorted((p.kind, p.rel(tmp_path)) for p in find_projects(tmp_path))
    assert found == [("node", "both"), ("node", "schemas"), ("node", "ui"), ("python", "both"), ("python", "bridge")]


def test_a_file_belongs_to_its_nearest_project(tmp_path):
    make_tree(tmp_path)
    assert projects_of(tmp_path / "bridge" / "src" / "x.py", tmp_path) == [Project("python", tmp_path / "bridge")]
    assert projects_of(tmp_path / "bridge" / "src" / "deleted.py", tmp_path) == [Project("python", tmp_path / "bridge")]
    assert {p.kind for p in projects_of(tmp_path / "both" / "a.ts", tmp_path)} == {"node", "python"}
    assert projects_of(tmp_path / "README.md", tmp_path) == []
    assert projects_of(tmp_path / "ui" / "node_modules" / "dep" / "i.js", tmp_path) == []
    assert projects_of(tmp_path.parent / "elsewhere.py", tmp_path) == []


def test_the_test_command_follows_the_manifest(tmp_path):
    make_tree(tmp_path)
    assert Project("python", tmp_path / "bridge").test_command() == ["uv", "run", "pytest", "-q"]
    assert Project("node", tmp_path / "ui").test_command() == ["npm", "test"]
    assert Project("node", tmp_path / "schemas").test_command() == ["node", "--test"]


def test_a_project_without_a_test_file_has_nothing_to_run(tmp_path):
    make_tree(tmp_path)
    (tmp_path / "bridge" / "tests").mkdir()
    (tmp_path / "bridge" / "tests" / "test_x.py").write_text("")
    (tmp_path / "bridge" / "runtime").mkdir()  # a pinned environment: a manifest, no source
    (tmp_path / "bridge" / "runtime" / "pyproject.toml").write_text("")
    (tmp_path / "both" / "runtime").mkdir()
    (tmp_path / "both" / "runtime" / "pyproject.toml").write_text("")
    (tmp_path / "both" / "runtime" / "test_y.py").write_text("")  # a nested project's test is not its parent's
    (tmp_path / "schemas" / "tests").mkdir()
    (tmp_path / "schemas" / "tests" / "a.test.ts").write_text("")
    assert Project("python", tmp_path / "bridge").has_tests()
    assert not Project("python", tmp_path / "bridge" / "runtime").has_tests()
    assert not Project("python", tmp_path / "both").has_tests()
    assert Project("python", tmp_path / "both" / "runtime").has_tests()
    assert Project("node", tmp_path / "ui").has_tests()  # its own test script
    assert Project("node", tmp_path / "schemas").has_tests()
    assert not Project("node", tmp_path / "both").has_tests()


def test_the_matrix_and_run_leave_out_a_project_with_nothing_to_run(tmp_path, monkeypatch, capsys):
    make_tree(tmp_path)
    (tmp_path / "bridge" / "test_x.py").write_text("")
    assert projects.matrix(find_projects(tmp_path), tmp_path) == {"python": ["bridge"], "node": ["ui"]}
    monkeypatch.setattr(projects.subprocess, "run", lambda *a, **k: pytest.fail("a runner was started"))
    assert projects.main(["--run", str(tmp_path / "both"), "--kind", "python"]) == 0
    assert "no tests" in capsys.readouterr().out


def test_a_project_that_asks_for_its_floor_runs_there(tmp_path):
    def project(text: str) -> Project:
        (tmp_path / "p").mkdir(exist_ok=True)
        (tmp_path / "p" / "pyproject.toml").write_text(text)
        return Project("python", tmp_path / "p")

    asks = '[tool.tldrack]\ntest-python = "floor"\n'
    assert project('[project]\nrequires-python = ">=3.11,<3.14"\n' + asks).test_command() == [
        *("uv", "run", "--python", "3.11", "pytest", "-q")
    ]
    assert project('[project]\nrequires-python = " < 4 , >= 3.10.1 "\n' + asks).python_floor() == "3.10.1"
    assert project('[project]\nrequires-python = ">=3.11,<3.14"\n').python_floor() is None  # not asked: the newest
    for refused in ('[project]\nrequires-python = "<3.14"\n', "[project]\n", '[project]\nrequires-python = "==3.12"\n'):
        with pytest.raises(ValueError, match="floor"):
            project(refused + asks).python_floor()


def test_the_laya_projects_are_tested_at_one_floor():
    """lab trains what plugins/laya/runtime serves: one range, and CI proves its floor (projects.py's note)."""
    lab, runtime = (Project("python", projects.ROOT / d) for d in ("lab", "plugins/laya/runtime"))
    assert lab.python_floor() == runtime.python_floor() == "3.11"


SHARDED = "[project]\nname = 'x'\n[tool.tldrack]\ntest-shards = 3\n"


def sharded(root: Path, files: int = 30) -> Project:
    (root / "big" / "tests").mkdir(parents=True)
    (root / "big" / "pyproject.toml").write_text(SHARDED)
    for number in range(files):
        (root / "big" / "tests" / f"test_{number}.py").write_text("")
    return Project("python", root / "big")


def shares(project: Project) -> list[list[str]]:
    """Each shard's files, read from the command it runs."""
    return [project.test_command(shard)[4:] for shard in project.shards()]


def test_every_test_file_of_every_sharded_project_is_in_exactly_one_shard():
    split = [project for project in find_projects() if project.shards()]
    assert [project.rel() for project in split] == ["bridge"]
    for project in split:
        held = [name for share in shares(project) for name in share]
        on_disk = [path.relative_to(project.path).as_posix() for path in (project.path / "tests").rglob("test_*.py")]
        assert sorted(held) == sorted(on_disk), "a file in no shard never runs; one in two runs twice"


def test_a_new_test_file_joins_one_shard_and_moves_no_other(tmp_path):
    project = sharded(tmp_path)
    before = shares(project)
    (project.path / "tests" / "test_new.py").write_text("")
    after = shares(project)
    assert [sorted(set(now) - set(was)) for was, now in zip(before, after, strict=True)].count(["tests/test_new.py"]) == 1
    assert [[name for name in now if name != "tests/test_new.py"] for now in after] == before


def test_a_shard_with_no_file_is_refused_because_pytest_would_run_them_all(tmp_path):
    project = sharded(tmp_path, files=1)
    empty = [shard for shard in project.shards() if not shard.holds("tests/test_0.py")]
    assert len(empty) == 2
    with pytest.raises(ValueError, match="holds no test file"):
        project.test_command(empty[0])


@pytest.mark.parametrize("text", ["0/3", "4/3", "3", "a/b", "1/0", "-1/3"])
def test_a_shard_that_is_none_of_them_is_refused(text):
    with pytest.raises(ValueError, match="shard"):
        Shard.parse(text)


@pytest.mark.parametrize("count", ["0", "'3'", "true", "2.5"])
def test_a_shard_count_that_is_no_count_is_refused(tmp_path, count):
    project = sharded(tmp_path)
    project.manifest.write_text(SHARDED.replace("= 3", f"= {count}"))
    with pytest.raises(ValueError, match="test-shards"):
        project.shards()


def test_ci_runs_one_job_per_shard_and_one_per_whole_project(tmp_path):
    make_tree(tmp_path)
    (tmp_path / "bridge" / "test_x.py").write_text("")
    sharded(tmp_path)
    runs = python_runs(find_projects(tmp_path), tmp_path)
    assert [(run["name"], run["project"], run["shard"], run["first"]) for run in runs] == [
        ("big 1/3", "big", "1/3", "yes"),
        ("big 2/3", "big", "2/3", ""),
        ("big 3/3", "big", "3/3", ""),
        ("bridge", "bridge", "", "yes"),
    ]


def timed(monkeypatch, *, seconds: float, code: int = 0) -> list[list[str]]:
    """Every test run takes `seconds` and ends with `code`; the commands that were run."""
    ran: list[list[str]] = []
    now = [0.0]

    def run(command, **_):
        ran.append(command)
        now[0] += seconds
        return projects.subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(projects.subprocess, "run", run)
    monkeypatch.setattr(projects.time, "monotonic", lambda: now[0])
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    return ran


def test_a_run_over_its_budget_fails_by_name_with_its_seconds(tmp_path, monkeypatch, capsys):
    project = sharded(tmp_path)
    given = ["--run", str(project.path), "--shard", "2/3", "--budget", "240"]
    ran = timed(monkeypatch, seconds=241)
    assert projects.main(given) == 1, "every test passed, and the job is still red"
    assert "big 2/3: its tests took 241 s, over the budget of 240 s" in capsys.readouterr().err
    assert ran[0][-1] == f"--durations={projects.SLOWEST}", "the log says which tests are slow"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert projects.main(given) == 1
    assert "::error title=Test budget::big 2/3: its tests took 241 s" in capsys.readouterr().out


def test_a_run_inside_its_budget_keeps_the_tests_own_answer(tmp_path, monkeypatch, capsys):
    project = sharded(tmp_path)
    timed(monkeypatch, seconds=240)
    assert projects.main(["--run", str(project.path), "--budget", "240"]) == 0
    assert "big: its tests took 240 s of a budget of 240 s" in capsys.readouterr().out
    timed(monkeypatch, seconds=300, code=2)
    assert projects.main(["--run", str(project.path), "--budget", "240"]) == 2, "a failed test is not hidden by the time"
    assert projects.main(["--run", str(project.path)]) == 2, "no budget, no judgement: the edit hook's run"


def test_the_whole_suite_is_what_runs_without_a_shard():
    assert Project("python", ROOT / "bridge").test_command() == ["uv", "run", "pytest", "-q"]
