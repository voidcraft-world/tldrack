"""scripts/projects.py: what a project is and how its tests run, for CI and the edit hook alike."""

from __future__ import annotations

import json
import re
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import projects
from projects import ROOT, Project, Shard, find_projects, projects_of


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


def test_every_sharded_project_deals_its_tests_out():
    """A `conftest.py` that does not call `keep_share` makes every shard run the whole suite."""
    split = [project for project in find_projects() if project.shards()]
    assert [project.rel() for project in split] == ["bridge", "lab"]
    for conftest in [*(project.path / "tests" / "conftest.py" for project in split), ROOT / "tests" / "conftest.py"]:
        hook = conftest.read_text().split("def pytest_collection_modifyitems(", 1)[1]
        assert "    projects.keep_share(items)\n" in hook, conftest


def kept(monkeypatch, share: str, names: list[str]) -> list[str]:
    items = [types.SimpleNamespace(nodeid=name) for name in names]
    monkeypatch.setenv(projects.SHARE_ENV, share)
    projects.keep_share(items)
    return [item.nodeid for item in items]


def test_every_test_is_in_exactly_one_shard_and_a_new_one_moves_no_other(monkeypatch):
    names = [f"tests/test_{file}.py::test_{n}" for file in range(6) for n in range(20)]
    before = [kept(monkeypatch, f"{k}/3", names) for k in (1, 2, 3)]
    assert sorted(name for share in before for name in share) == sorted(names), "one in no shard never runs"
    assert all(len({name.split("::")[0] for name in share}) == 6 for share in before), "a long file is spread over them"
    new = "tests/test_0.py::test_new"
    after = [kept(monkeypatch, f"{k}/3", [new, *names]) for k in (1, 2, 3)]
    assert [[name for name in share if name != new] for share in after] == before
    assert sum(new in share for share in after) == 1


def test_a_tests_parameters_stay_in_one_shard_whatever_they_are_called(monkeypatch):
    """Their ids can differ between two processes, and a test judged by its id would then run in none."""
    one = [[bool(kept(monkeypatch, f"{k}/4", [f"tests/test_a.py::test_x[{i}]"])) for k in (1, 2, 3, 4)] for i in "abcdefgh"]
    assert all(row == one[0] and sum(row) == 1 for row in one)


def test_a_module_that_asks_stays_in_one_shard(monkeypatch):
    whole = types.SimpleNamespace(ONE_SHARE=True)
    held = []
    for k in (1, 2, 3):
        items = [types.SimpleNamespace(nodeid=f"tests/test_slow.py::test_{n}", module=whole) for n in range(20)]
        monkeypatch.setenv(projects.SHARE_ENV, f"{k}/3")
        projects.keep_share(items)
        held.append(len(items))
    assert sorted(held) == [0, 0, 20]


def test_without_a_share_every_test_runs(monkeypatch):
    items = [types.SimpleNamespace(nodeid=str(n)) for n in range(9)]
    monkeypatch.delenv(projects.SHARE_ENV, raising=False)
    projects.keep_share(items)
    assert len(items) == 9


def test_a_shard_reaches_its_run_and_a_node_project_has_none(tmp_path, monkeypatch):
    given = {}
    monkeypatch.setattr(
        projects.subprocess,
        "run",
        lambda command, env, **_: given.update(env) or projects.subprocess.CompletedProcess(command, 0),
    )
    assert projects.run_tests(sharded(tmp_path), Shard(2, 3), None) == 0 and given[projects.SHARE_ENV] == "2/3"
    with pytest.raises(ValueError, match="only a Python project"):
        projects.run_tests(Project("node", tmp_path), Shard(1, 2), None)


def test_the_parts_of_a_split_suite_hold_every_share_once(tmp_path):
    project = sharded(tmp_path)
    project.manifest.write_text("[project]\nname='x'\n[tool.tldrack]\ntest-jobs = 2\ntest-shards = 3\n")
    assert [str(part) for part in project.parts()] == ["1/2", "2/2"]
    shares = [str(shard) for part in project.parts() for shard in project.shards(part)]
    assert shares == ["1/6", "2/6", "3/6", "4/6", "5/6", "6/6"]
    assert [str(shard) for shard in project.shards()] == ["1/3", "2/3", "3/3"], "without a part, the whole suite"
    with pytest.raises(ValueError, match="none of its test-jobs"):
        project.shards(projects.Shard(1, 3))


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


LOCK = """\
[[package]]
name = "lab"
source = { virtual = "." }
dependencies = [{ name = "served" }]
[package.dev-dependencies]
dev = [{ name = "pytest" }]

[[package]]
name = "served"
source = { registry = "https://example.com" }
dependencies = [{ name = "torch" }, { name = "shared" }]

[[package]]
name = "torch"
source = { registry = "https://example.com" }
dependencies = [{ name = "cuda", marker = "sys_platform == 'linux'" }, { name = "shared" }]

[[package]]
name = "cuda"
source = { registry = "https://example.com" }
dependencies = [{ name = "torch" }]

[[package]]
name = "shared"
source = { registry = "https://example.com" }

[[package]]
name = "pytest"
source = { registry = "https://example.com" }
"""


def locked(root: Path, without: str) -> Project:
    (root / "lab").mkdir()
    (root / "lab" / "pyproject.toml").write_text(f"[project]\nname = 'lab'\n[tool.tldrack]\ntest-without = {without}\n")
    (root / "lab" / "uv.lock").write_text(LOCK)
    return Project("python", root / "lab")


def test_a_package_left_out_takes_only_what_nothing_else_needs(tmp_path):
    project = locked(tmp_path, '["torch"]')
    assert project.left_out() == ["cuda", "torch"], "`shared` is another package's too, so it is installed"
    without = ["--no-install-package", "cuda", "--no-install-package", "torch"]
    assert project.prepare_command() == ["uv", "sync", *without]


@pytest.mark.parametrize(("without", "why"), [('["torhc"]', "uv.lock does not hold"), ('"torch"', "a list of package names")])
def test_a_package_to_leave_out_that_is_none_is_refused(tmp_path, without, why):
    with pytest.raises(ValueError, match=why):
        locked(tmp_path, without).left_out()


def test_the_lab_leaves_out_torch_and_every_nvidia_library_and_keeps_its_model_code():
    left_out = Project("python", ROOT / "lab").left_out()
    assert "torch" in left_out and any(name.startswith("nvidia-") for name in left_out)
    assert not {"laya", "transformers", "pytest", "numpy"} & set(left_out)


def test_newest_drops_the_floor_from_the_install_and_the_run():
    lab = Project("python", ROOT / "lab")
    assert lab.prepare_command()[:4] == ["uv", "sync", "--python", "3.11"]
    assert "--python" not in lab.prepare_command(newest=True) + lab.test_command(newest=True)


def test_runs_side_by_side_keep_every_line_under_its_label_and_every_exit_code(tmp_path):
    say = "import os, sys; print('hello from', os.environ['WHO']); sys.exit(int(os.environ['CODE']))"
    runs = [(who, [sys.executable, "-c", say], {"WHO": who, "CODE": code}) for who, code in (("1/2", "0"), ("2/2", "3"))]
    with (tmp_path / "log").open("w") as out:
        assert projects.side_by_side(runs, tmp_path, projects.os.environ, out) == [0, 3]
    assert sorted((tmp_path / "log").read_text().splitlines()) == ["[1/2] hello from 1/2", "[2/2] hello from 2/2"]


def test_the_roots_own_tests_all_run_once_and_one_failure_is_the_answer(tmp_path, monkeypatch, capfd):
    """Run for real, with this pytest and the real `conftest.py`: the shares together hold every test once."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "scripts").symlink_to(ROOT / "scripts")
    (tmp_path / "tests" / "conftest.py").write_text((ROOT / "tests" / "conftest.py").read_text())
    body = "\n".join(f"def test_it_{n}():\n    assert {n} != 7\n" for n in range(40))
    (tmp_path / "tests" / "test_one.py").write_text(body)
    monkeypatch.setattr(projects, "PYTEST", [sys.executable, "-m", "pytest", "-v", "-p", "no:cacheprovider"])
    assert projects.run_root_tests(None, tmp_path) == 1
    said = capfd.readouterr().out
    assert sorted(int(n) for n in re.findall(r"::test_it_(\d+) (?:PASSED|FAILED)", said)) == list(range(40))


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
