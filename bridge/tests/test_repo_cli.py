"""`tldrack repo`: the argv it builds, the two refusals before node runs, and the exit code it hands back.

Nothing is spawned: `find_node` takes a fake `which` and version reader, the command's runner is
replaced, and the checkout is a temporary `ui/`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from click.testing import CliRunner

from tldrack import main, repo_cli

CHECKOUT_UI = Path(__file__).resolve().parents[2] / "ui"


def make_ui(root: Path, *, script: bool = True, register: bool = True, modules: bool = True) -> Path:
    ui = root / "ui"
    (ui / "scripts").mkdir(parents=True)
    (ui / "tests").mkdir()
    if script:
        (ui / repo_cli.SCRIPT).write_text("// the script\n")
    if register:
        (ui / repo_cli.REGISTER).write_text("// the loader\n")
    if modules:
        (ui / "node_modules").mkdir()
    return ui


# -- the argv ------------------------------------------------------------------


def test_repo_argv_loads_the_ui_loader_then_the_script_then_every_argument(tmp_path):
    script = make_ui(tmp_path) / repo_cli.SCRIPT
    argv = repo_cli.repo_argv("/bin/node", script, ["status", "--repo", "k", "--json"])
    assert argv == [
        "/bin/node",
        repo_cli.QUIET,
        "--import",
        str(tmp_path / "ui" / "tests" / "register.mjs"),
        str(script),
        "status",
        "--repo",
        "k",
        "--json",
    ]


def test_repo_env_points_the_script_at_the_status_port():
    env = repo_cli.repo_env({"PATH": "/bin", "TLDRACK_STATUS_URL": "http://elsewhere"}, 7791)
    assert env == {"PATH": "/bin", "TLDRACK_STATUS_URL": "http://127.0.0.1:7791"}


# -- node ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "version"),
    [("v22.18.0\n", (22, 18, 0)), ("v26.13.1", (26, 13, 1)), ("22.18.4", (22, 18, 4)), ("", None), ("node", None)],
)
def test_parse_node_version(text, version):
    assert repo_cli.parse_node_version(text) == version


def test_find_node_takes_the_minimum_and_newer():
    for version in ("v22.18.0", "v23.0.0", "v26.13.1"):
        assert repo_cli.find_node(which=lambda _name: "/bin/node", version_of=lambda _node, v=version: v) == "/bin/node"


@pytest.mark.parametrize("version", ["v22.17.9", "v20.19.0", "v18.0.0"])
def test_find_node_refuses_a_node_too_old_in_one_sentence(version):
    with pytest.raises(repo_cli.RepoCliError) as caught:
        repo_cli.find_node(which=lambda _name: "/bin/node", version_of=lambda _node: version)
    assert caught.value.exit_code == 2
    assert "too old" in caught.value.message and "22.18" in caught.value.message


def test_find_node_refuses_no_node_and_a_node_with_no_version():
    with pytest.raises(repo_cli.RepoCliError, match="not found on PATH"):
        repo_cli.find_node(which=lambda _name: None, version_of=lambda _node: "v26.0.0")
    with pytest.raises(repo_cli.RepoCliError, match="did not say its version"):
        repo_cli.find_node(which=lambda _name: "/bin/node", version_of=lambda _node: "")


def test_min_node_is_what_the_ui_package_requires():
    required = repo_cli.required_node_range(CHECKOUT_UI)
    assert required is not None
    match = re.fullmatch(r">=\s*(\d+)\.(\d+)(?:\.\d+)?", required)
    assert match, f"ui/package.json engines.node is {required!r}: teach this test the new shape"
    assert (int(match[1]), int(match[2])) == repo_cli.MIN_NODE


# -- the script ----------------------------------------------------------------


def test_find_script_finds_the_checkout_script(tmp_path):
    ui = make_ui(tmp_path)
    assert repo_cli.find_script(ui) == ui / repo_cli.SCRIPT


def test_the_real_checkout_holds_the_script_and_its_loader():
    assert (CHECKOUT_UI / repo_cli.SCRIPT).is_file()
    assert (CHECKOUT_UI / repo_cli.REGISTER).is_file()


@pytest.mark.parametrize("missing", ["script", "register"])
def test_find_script_refuses_a_checkout_without_it(tmp_path, missing):
    ui = make_ui(tmp_path, **{missing: False})
    with pytest.raises(repo_cli.RepoCliError, match="runs from a checkout") as caught:
        repo_cli.find_script(ui)
    assert caught.value.exit_code == 2


def test_find_script_refuses_a_checkout_with_no_installed_dependencies(tmp_path):
    ui = make_ui(tmp_path, modules=False)
    with pytest.raises(repo_cli.RepoCliError, match="npm ci"):
        repo_cli.find_script(ui)


# -- the command ---------------------------------------------------------------


@pytest.fixture
def ran(tmp_path, monkeypatch):
    """The command with node found, the script found, and the runner recording instead of exec'ing."""
    ui = make_ui(tmp_path)
    calls: list[tuple[list[str], dict[str, str]]] = []
    result = {"code": 0}

    def fake_run(argv: list[str], env: dict[str, str]) -> int:
        calls.append((argv, env))
        return result["code"]

    monkeypatch.setattr(repo_cli, "checkout_ui_dir", lambda: ui)
    monkeypatch.setattr(repo_cli, "find_node", lambda: "/bin/node")
    monkeypatch.setattr(repo_cli, "run_node", fake_run)
    monkeypatch.delenv("TLDRACK_STATUS_PORT", raising=False)
    monkeypatch.delenv("TLDRACK_PORT", raising=False)
    return calls, result


def invoke(*args: str):
    return CliRunner().invoke(main.main, ["repo", *args], catch_exceptions=False)


@pytest.mark.parametrize("code", [0, 1, 2])
def test_the_exit_code_is_the_scripts(ran, code):
    calls, result = ran
    result["code"] = code
    outcome = invoke("cleanup")
    assert outcome.exit_code == code
    argv, _env = calls[0]
    assert argv[-1] == "cleanup"


def test_every_argument_after_repo_reaches_the_script_in_order(ran):
    calls, _result = ran
    invoke("--repo", "tldrack-abc123", "absorbed", "--yes", "--json")
    assert calls[0][0][-5:] == ["--repo", "tldrack-abc123", "absorbed", "--yes", "--json"]


def test_help_is_the_scripts_own(ran):
    calls, _result = ran
    invoke("--help")
    assert calls[0][0][-1] == "--help"


def test_the_status_port_reaches_the_script_wherever_it_is_written(ran, monkeypatch):
    calls, _result = ran
    invoke("--status-port", "7791", "status")
    invoke("status", "--status-port", "7792")
    monkeypatch.setenv("TLDRACK_STATUS_PORT", "7793")
    invoke("status")
    monkeypatch.delenv("TLDRACK_STATUS_PORT")
    invoke("status")
    urls = [env["TLDRACK_STATUS_URL"] for _argv, env in calls]
    assert urls == ["http://127.0.0.1:7791", "http://127.0.0.1:7792", "http://127.0.0.1:7793", "http://127.0.0.1:7682"]
    assert all(argv[-1] == "status" for argv, _env in calls)


def test_a_refusal_runs_nothing_and_exits_2(ran, monkeypatch):
    calls, _result = ran

    def too_old() -> str:
        raise repo_cli.RepoCliError("node 20.0.0 is too old: tldrack repo needs Node.js 22.18 or newer.")

    monkeypatch.setattr(repo_cli, "find_node", too_old)
    outcome = CliRunner().invoke(main.main, ["repo", "status"])
    assert outcome.exit_code == 2
    assert "too old" in outcome.output
    assert calls == []
