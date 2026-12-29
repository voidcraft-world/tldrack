"""scripts/covered.py: both parsers, the route reader and the run summary, over invented reports.

uvx --from pytest==9.2.0 pytest -q tests/test_covered.py
"""

from __future__ import annotations

import argparse
import json
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import covered
from covered import ROOT, Route, Tally, parse_lcov, parse_python, routes, summary
from projects import SHARE_ENV, Shard
from ratchet import compare

SOURCE = textwrap.dedent(
    '''\
    from pkg.verbs import VERBS as ACTIONS

    LOCAL = ("north", "south")


    def build():
        class Handler:
            GET_ROUTES = {
                "/kettle": "_handle_kettle",
                "/teapot": "_handle_teapot",
            }
            POST_ROUTES = {
                "/kettle": "_handle_kettle",
                **{f"/act/{verb}": "_handle_act" for verb in ACTIONS},
                **{f"/go/{way}": "_handle_go" for way in LOCAL},
                **{f"/say/{word}": "_handle_say" for word in ("hi", "bye")},
            }

            def _handle_kettle(self):
                """Boils."""
                return 1

            def _handle_teapot(self):
                return 2

            def _handle_act(self):
                return 3

            def _handle_go(self):
                return 4

            def _handle_say(self):
                return 5

        return Handler
    '''
)


def line_of(text: str) -> int:
    return next(number for number, line in enumerate(SOURCE.splitlines(), 1) if text in line)


@pytest.fixture
def package(tmp_path: Path) -> Path:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "verbs.py").write_text('VERBS = (\n    "lift",\n    "drop",\n)\n')
    return tmp_path


def test_parse_python_names_each_file_from_the_root_and_skips_one_outside():
    report = {
        "files": {
            "pkg/core.py": {"summary": {"num_statements": 40, "missing_lines": 3}},
            "pkg/__init__.py": {"summary": {"num_statements": 0, "missing_lines": 0}},
            "/var/tmp/run-1/conftest.py": {"summary": {"num_statements": 9, "missing_lines": 9}},
        }
    }
    assert parse_python(report, "plugins/widget") == {
        "plugins/widget/pkg/core.py": Tally(40, 3),
        "plugins/widget/pkg/__init__.py": Tally(0, 0),
    }


def test_parse_lcov_counts_a_line_once_and_only_the_projects_own_source(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(covered, "ROOT", tmp_path)
    project = tmp_path / "web"
    project.mkdir()
    lcov = textwrap.dedent(
        """\
        TN:
        SF:src/clock.ts
        DA:1,1
        DA:2,0
        DA:3,0
        LF:3
        LH:1
        end_of_record
        SF:src/clock.ts
        DA:2,4
        end_of_record
        SF:src/idle.ts
        DA:7,0
        end_of_record
        SF:tests/helper.mjs
        DA:1,0
        end_of_record
        SF:../shared/src/other.ts
        DA:1,0
        end_of_record
        SF:node_modules/dep/index.js
        DA:1,0
        end_of_record
        """
    )
    assert parse_lcov(lcov, project) == {"web/src/clock.ts": Tally(3, 1), "web/src/idle.ts": Tally(1, 1)}


#: Stands in for `coverage`: `run` leaves the names of its share of twelve tests as its data, `combine` joins them.
FAKE_COVERAGE = """
import os, pathlib, sys
sys.path.insert(0, SCRIPTS)
from projects import SHARE_ENV, Shard
data = pathlib.Path(os.environ["COVERAGE_FILE"])
if sys.argv[1] == "run":
    print("ran")
    asked = os.environ.get(SHARE_ENV)
    mine = [f"test_{n}" for n in range(12) if asked is None or Shard.parse(asked).holds(f"test_{n}")]
    if DIES in mine:
        sys.exit(3)
    data.write_text(" ".join(mine))
    sys.exit(int(FAILS in mine))
else:
    data.write_text(" ".join(pathlib.Path(a).read_text() for a in sys.argv[3:]))
"""


def shard_project(tmp_path: Path, monkeypatch, manifest: str, dies: str = "", fails: str = "") -> tuple[Path, list[str]]:
    monkeypatch.setattr(covered, "ROOT", tmp_path)
    monkeypatch.delenv(SHARE_ENV, raising=False)
    (tmp_path / "big").mkdir()
    (tmp_path / "big" / "pyproject.toml").write_text(manifest)
    given = f"SCRIPTS, DIES, FAILS = {[str(ROOT / 'scripts'), dies, fails]!r}\n"
    return tmp_path / "big", [sys.executable, "-c", given + FAKE_COVERAGE]


WHOLE = sorted(f"test_{n}" for n in range(12))


def test_a_sharded_suite_is_measured_whole_in_one_job(tmp_path: Path, monkeypatch):
    project, tool = shard_project(tmp_path, monkeypatch, "[tool.tldrack]\ntest-shards = 3\n")
    assert covered.run_shards(project, tool, [], tmp_path / "data")[0] == 0
    assert sorted((tmp_path / "data").read_text().split()) == WHOLE


def test_one_red_shard_is_the_suites_answer_and_its_count_is_kept(tmp_path: Path, monkeypatch):
    project, tool = shard_project(tmp_path, monkeypatch, "[tool.tldrack]\ntest-shards = 3\n", fails="test_0")
    assert covered.run_shards(project, tool, [], tmp_path / "data")[0] == 1
    assert sorted((tmp_path / "data").read_text().split()) == WHOLE


def suite_of(monkeypatch, *, code: int, seconds: float) -> None:
    measured = covered.Suite({"schemas/src/a.ts": Tally(10, 9)}, code, seconds)
    monkeypatch.setattr(covered, "measure", lambda *_, **__: measured)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.mark.parametrize(
    ("code", "seconds", "answer"),
    [(0, 10, 0), (3, 10, 3), (0, 241, 1), (3, 241, 3)],
    ids=["green", "red", "late", "red-and-late"],
)
def test_the_test_run_answers_for_the_tests_and_never_for_a_count(tmp_path: Path, monkeypatch, code, seconds, answer):
    suite_of(monkeypatch, code=code, seconds=seconds)
    kept = tmp_path / "deep" / "covered.json"
    assert covered.main(["--run", "schemas", "--tests", "--budget", "240", "--save", str(kept)]) == answer
    assert covered.load_measured(kept) == ({"schemas": {"schemas/src/a.ts": Tally(10, 9)}}, None), "a red run is judged too"


def test_the_step_after_judges_what_the_test_run_kept(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(covered, "BASELINE", tmp_path / "coverage-baseline.json")
    covered.save(covered.BASELINE, {"schemas/src/a.ts": 8})
    route = covered.Route("GET", "/x", "get_x", False)
    covered.save_measured(tmp_path / "kept", {"schemas": {"schemas/src/a.ts": Tally(10, 9)}}, [route])
    monkeypatch.setattr(covered, "measure", lambda *_, **__: pytest.fail("the suite ran a second time"))
    assert covered.main(["--saved", str(tmp_path / "kept"), "--check"]) == 1
    assert "get_x" in capsys.readouterr().out


def test_a_test_run_that_kept_nothing_is_an_error_never_a_pass(tmp_path: Path, capsys):
    assert covered.main(["--saved", str(tmp_path / "none"), "--check"]) == 2
    assert "kept nothing to judge" in capsys.readouterr().err


def part_of(tmp_path: Path, index: int, missed: list[int], ran: bool, count: int = 2) -> str:
    """One part's job output, as `needs.python.outputs` holds it."""
    kept = tmp_path / f"part-{index}"
    measured = {"bridge": {"bridge/a.py": Tally(10, len(missed))}}
    route = covered.Route("GET", "/x", "get_x", ran)
    covered.save_measured(kept, measured, [route], Shard(index, count), {"bridge/a.py": missed})
    name, _, value = covered.as_output(kept).partition("=")
    assert name == f"part_{index}" and "\n" not in value
    return value


def test_a_split_suite_misses_only_what_every_part_missed(tmp_path: Path, monkeypatch, capsys):
    parts = {"part_1": part_of(tmp_path, 1, [2, 3, 4], False), "part_2": part_of(tmp_path, 2, [4, 5], True)}
    measured, routes = covered.add_up(parts)
    assert measured == {"bridge": {"bridge/a.py": Tally(10, 1)}} and [route.ran for route in routes] == [True]
    monkeypatch.setattr(covered, "BASELINE", tmp_path / "coverage-baseline.json")
    monkeypatch.setenv("PARTS", json.dumps(parts))
    for allowed, answer in ((1, 0), (0, 1)):
        covered.save(covered.BASELINE, {"bridge/a.py": allowed} if allowed else {})
        assert covered.main(["--parts", "--check"]) == answer
    assert "covered-counts bridge" in capsys.readouterr().err, "a full run's log holds the suite's count"


def test_a_part_that_did_not_come_is_an_error_never_a_count(tmp_path: Path, monkeypatch, capsys):
    one, two = part_of(tmp_path, 1, [1], True), part_of(tmp_path, 2, [1], True)
    for parts in ({}, {"part_1": one, "part_2": ""}, {"part_1": one, "part_2": one}, {"part_2": two}, {"part_1": "AAAA"}):
        monkeypatch.setenv("PARTS", json.dumps(parts))
        assert covered.main(["--parts", "--check"]) == 2, parts.keys()
        assert "does not hold every part" in capsys.readouterr().err
    assert covered.main(["--saved", str(tmp_path / "part-1"), "--check"]) == 2, "one part is never judged alone"


def test_a_parts_run_leaves_no_count_in_its_log(tmp_path: Path, monkeypatch, capsys):
    suite_of(monkeypatch, code=0, seconds=10)
    assert covered.main(["--run", "schemas", "--part", "1/2", "--tests", "--save", str(tmp_path / "kept")]) == 0
    assert "covered-counts" not in capsys.readouterr().err
    with pytest.raises(SystemExit):
        covered.main(["--run", "schemas", "--part", "1/2", "--check"])


def test_the_jobs_that_measure_are_found_in_a_gate_run_and_in_a_full_one():
    names = [
        "python (lab)",
        "gate / node (ui)",
        "gate / python (plugins/laya)",
        "gate / coverage",
        "gate / newest (lab)",
        "gate / size / size",
        "purity",
    ]
    assert [name for name in names if covered.COVERAGE_JOBS.fullmatch(name)] == names[:4]


def test_an_unsharded_suite_is_one_run(tmp_path: Path, monkeypatch, capfd):
    project, tool = shard_project(tmp_path, monkeypatch, "")
    covered.run_shards(project, tool, [], tmp_path / "data")
    assert sorted((tmp_path / "data").read_text().split()) == WHOLE
    assert capfd.readouterr().err.count("ran") == 1


def test_a_shard_that_measured_nothing_is_an_error_never_a_smaller_count(tmp_path: Path, monkeypatch):
    project, tool = shard_project(tmp_path, monkeypatch, "[tool.tldrack]\ntest-shards = 3\n", dies="test_0")
    with pytest.raises(RuntimeError, match="1 of 3 runs left no coverage data"):
        covered.run_shards(project, tool, [], tmp_path / "data")


def test_node_command_widens_the_projects_own_test_script(tmp_path: Path):
    (tmp_path / "package.json").write_text('{"scripts": {"test": "node --import ./tests/setup.mjs --test tests/*.test.ts"}}')
    command = covered.node_command(tmp_path, tmp_path / "out.info")
    assert command[0] == "node"
    assert "--experimental-test-coverage" in command
    assert f"--test-reporter-destination={tmp_path / 'out.info'}" in command
    assert command[-4:] == ["--import", "./tests/setup.mjs", "--test", "tests/*.test.ts"]


@pytest.mark.parametrize("script", ["vitest run", "node --test a.ts && node --test b.ts", None])
def test_node_command_refuses_a_script_that_is_not_one_node_command(tmp_path: Path, script):
    scripts = {} if script is None else {"test": script}
    (tmp_path / "package.json").write_text(json.dumps({"scripts": scripts}))
    with pytest.raises(RuntimeError, match="not one node command"):
        covered.node_command(tmp_path, tmp_path / "out.info")


def test_routes_marks_a_handler_that_ran_and_one_that_did_not(package: Path):
    ran = [line_of("return 1"), line_of("return 3"), line_of("return 5")]
    found = routes({"executed_lines": ran}, SOURCE, package_root=package)
    assert {(route.method, route.path): route.ran for route in found} == {
        ("GET", "/kettle"): True,
        ("GET", "/teapot"): False,
        ("POST", "/kettle"): True,
        ("POST", "/act/lift"): True,
        ("POST", "/act/drop"): True,
        ("POST", "/go/north"): False,
        ("POST", "/go/south"): False,
        ("POST", "/say/hi"): True,
        ("POST", "/say/bye"): True,
    }


def test_a_def_line_that_ran_is_not_a_handler_that_ran(package: Path):
    """The class body runs every `def` line when it is built: only the body says a test called it."""
    defs = [number for number, line in enumerate(SOURCE.splitlines(), 1) if "def _handle_" in line]
    assert not any(route.ran for route in routes({"executed_lines": defs}, SOURCE, package_root=package))


def test_routes_refuses_a_handler_the_file_does_not_define(package: Path):
    broken = SOURCE.replace('"/teapot": "_handle_teapot"', '"/teapot": "_handle_missing"')
    with pytest.raises(ValueError, match="_handle_missing"):
        routes({}, broken, package_root=package)


def test_routes_reads_the_bridges_own_tables():
    found = routes({}, covered.MAIN.read_text(), package_root=covered.BRIDGE)
    paths = {(route.method, route.path) for route in found}
    assert ("GET", "/costs") in paths
    assert ("POST", "/inbox/answer") in paths
    assert any(path.startswith("/lead/") for method, path in paths if method == "POST")
    assert not any(route.ran for route in found)


def test_a_rise_is_reported_with_its_file():
    measured = {"bridge": {"bridge/pkg/a.py": Tally(50, 6), "bridge/pkg/b.py": Tally(20, 0)}}
    baseline = {"bridge/pkg/a.py": 4, "bridge/pkg/b.py": 2}
    counts = {name: tally.missed for name, tally in measured["bridge"].items()}
    risen, dropped = compare(counts, baseline)
    text = summary(measured, baseline, risen, dropped)
    assert "| bridge | 2 | 70 | 6 | 1 |" in text
    assert "bridge/pkg/a.py: 6 missed lines, the baseline allows 4" in text
    assert "2 fewer missed lines than the baseline in 1 files; bank them with --tighten" in text


def test_the_summary_lists_every_route_whose_handler_no_test_runs():
    measured = {"bridge": {"bridge/pkg/a.py": Tally(10, 0)}}
    found = [Route("GET", "/costs", "_handle_costs", False), Route("POST", "/hook", "_handle_hook", True)]
    text = summary(measured, {}, route_list=found)
    assert "Routes whose handler no test runs** (1 of 2)" in text
    assert "- `GET /costs` (_handle_costs)" in text
    assert "/hook" not in text


def test_the_baseline_names_only_source_files_of_projects():
    """Every key is a file of a project that exists, never a test, so a moved file cannot linger."""
    baseline = covered.load(covered.BASELINE)
    assert baseline, "the baseline is recorded"
    for name in baseline:
        assert (ROOT / name).is_file(), name
        assert "/tests/" not in name, name


def test_a_runs_counts_read_back_from_its_logs_through_the_runners_prefix_and_colours():
    bridge = {"bridge/pkg/a.py": Tally(50, 6), "bridge/pkg/b.py": Tally(20, 0)}
    widget = {"widget/src/c.ts": Tally(9, 2)}
    logs = [
        f"2026-12-03T10:00:00.0000000Z \x1b[36;1m{covered.counts_line('bridge', bridge)}\x1b[0m\nunrelated line\n",
        f"2026-12-03T10:00:01.0000000Z {covered.counts_line('widget', widget)}\n",
    ]
    measured, unstable = covered.parse_logs(logs)
    assert measured == {"bridge": bridge, "widget": widget}
    assert unstable == {}


def test_two_jobs_that_measured_one_file_differently_name_it_and_keep_the_higher_count():
    """The matrix's bridge job and the routes job both measure the bridge: a file they disagree on is
    not stable, and is named."""
    first = covered.counts_line("bridge", {"bridge/pkg/a.py": Tally(50, 6), "bridge/pkg/b.py": Tally(20, 1)})
    second = covered.counts_line("bridge", {"bridge/pkg/a.py": Tally(50, 8), "bridge/pkg/b.py": Tally(20, 1)})
    measured, unstable = covered.parse_logs([first, second])
    assert measured == {"bridge": {"bridge/pkg/a.py": Tally(50, 8), "bridge/pkg/b.py": Tally(20, 1)}}
    assert unstable == {"bridge/pkg/a.py": [6, 8]}


def test_from_run_takes_no_project_of_its_own(capsys):
    with pytest.raises(SystemExit):
        covered.main(["--from-run", "1", "--run", "bridge"])
    assert "--from-run takes every project of the run" in capsys.readouterr().err


def judged(tmp_path: Path, monkeypatch, baseline: dict, measured: dict, **flags) -> tuple[int, str]:
    """Run `judge` against a baseline of its own, with one unstable file of its own."""
    path = tmp_path / "coverage-baseline.json"
    covered.save(path, baseline)
    monkeypatch.setattr(covered, "BASELINE", path)
    monkeypatch.setattr(covered, "UNSTABLE", {"bridge/pkg/flaky.py": "moves with the machine's load"})
    args = argparse.Namespace(**{"check": True, "tighten": False, "record": False, **flags})
    return covered.judge(args, measured, None), path.read_text()


def test_an_unstable_file_is_held_out_by_name_with_its_reason_never_silently(tmp_path: Path, monkeypatch, capsys):
    baseline = {"bridge/pkg/flaky.py": 5, "bridge/pkg/steady.py": 3}
    measured = {"bridge": {"bridge/pkg/flaky.py": Tally(40, 9), "bridge/pkg/steady.py": Tally(30, 3)}}
    code, _ = judged(tmp_path, monkeypatch, baseline, measured)
    out = capsys.readouterr().out
    assert code == 0
    assert "**Not judged: unstable**" in out
    assert "- `bridge/pkg/flaky.py`: 9 missed lines, the baseline holds 5. moves with the machine's load" in out
    assert "the baseline allows" not in out


def test_tighten_never_banks_an_unstable_files_lucky_draw(tmp_path: Path, monkeypatch, capsys):
    baseline = {"bridge/pkg/flaky.py": 5, "bridge/pkg/steady.py": 3}
    measured = {"bridge": {"bridge/pkg/flaky.py": Tally(40, 1), "bridge/pkg/steady.py": Tally(30, 2)}}
    _, written = judged(tmp_path, monkeypatch, baseline, measured, check=False, tighten=True)
    assert json.loads(written) == {"bridge/pkg/flaky.py": 5, "bridge/pkg/steady.py": 2}


def test_every_unstable_name_is_a_source_file_with_a_reason():
    for name, why in covered.UNSTABLE.items():
        assert (ROOT / name).is_file(), name
        assert why.strip(), name
