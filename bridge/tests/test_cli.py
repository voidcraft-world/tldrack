"""The CLI's doors: `hooks`, `decisions import`, and what a bad configuration file does at entry.
Each runs in the test's own empty directories (conftest.py); none starts a bridge."""

import json

from click.testing import CliRunner

from tldrack import main, paths


def run(*args):
    return CliRunner().invoke(main.main, list(args), catch_exceptions=False)


def write_config(name, body):
    path = paths.config_dir() / name
    path.write_text(body if isinstance(body, str) else json.dumps(body))
    return path


def test_hooks_prints_the_same_json_as_print_hooks():
    printed = run("hooks", "--status-port", "7791")
    assert printed.exit_code == 0
    block = json.loads(printed.output)
    assert "Stop" in block["hooks"] and block == json.loads(run("--status-port", "7791", "--print-hooks").output)
    assert "7791" in json.dumps(block)


def test_hooks_install_names_an_unknown_profile(monkeypatch):
    result = run("hooks", "--install", "--profile", "nope")
    assert result.exit_code == 1 and "no profile 'nope'" in result.output


def test_decisions_import_reads_nothing_until_globs_are_listed(tmp_path):
    result = run("decisions", "import", "--root", str(tmp_path))
    assert result.exit_code != 0 and "decision_docs" in result.output


def test_decisions_import_reads_the_listed_globs_under_the_root(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("Decision (user, 2000-01-02): keep the broad allow rules.\n")
    (tmp_path / "other.md").write_text("Decision (user, 2000-01-03): this file is not listed.\n")
    write_config("settings.json", {"decision_docs": ["docs/**/*.md"]})
    result = run("decisions", "import", "--root", str(tmp_path))
    assert result.exit_code == 0 and "1 new from 1 docs" in result.output
    assert (paths.store_dir("decisions") / "ledger.jsonl").is_file()


def test_a_bad_settings_file_stops_every_command_but_doctor():
    write_config("settings.json", {"sesion_namer": True})
    result = run("hooks")
    assert result.exit_code != 0 and "unknown key 'sesion_namer'" in result.output and "tldrack doctor" in result.output


def test_a_bad_standing_mission_stops_the_start():
    write_config("settings.json", {"standing_missions": [{"key": "Bad Key", "title": "x"}]})
    result = run("hooks")
    assert result.exit_code != 0 and "standing_missions[0]" in result.output


def test_doctor_reports_a_broken_settings_file_instead_of_refusing_to_run(monkeypatch):
    write_config("settings.json", "{not json")
    monkeypatch.setattr(main, "fetch_snapshot", lambda *a, **k: None)
    monkeypatch.setattr(main, "port_holder", lambda port: None)
    result = run("doctor", "--port", "7781", "--status-port", "7791")
    assert "✗ settings" in result.output and "cannot read" in result.output
    assert result.exit_code == 1 and "to fix before the rack starts" in result.output


def test_doctor_json_prints_what_the_settings_page_reads(monkeypatch):
    monkeypatch.setattr(main, "fetch_snapshot", lambda *a, **k: None)
    monkeypatch.setattr(main, "port_holder", lambda port: None)
    write_config("features.json", {"version": 1, "off": ["code_watch", "plugin:not-in-this-checkout"]})
    result = run("doctor", "--json", "--port", "7781", "--status-port", "7791")
    body = json.loads(result.output)
    assert set(body) == {"sections", "exit", "verdict"} and body["exit"] == result.exit_code
    checks = {check["name"]: check for section in body["sections"] for check in section["checks"]}
    assert checks["bridge"]["level"] == "off" and checks["port 7791"]["level"] == "ok"
    # A stored key no offered plugin answers to is not this machine's switch, so it is not listed.
    assert checks["switched off"]["level"] == "off" and "code_watch" in checks["switched off"]["detail"]
    assert "not-in-this-checkout" not in checks["switched off"]["detail"]


def no_zsh(monkeypatch):
    """A machine with tmux and ttyd but no zsh anywhere: the line doctor prints for it."""
    monkeypatch.setattr("tldrack.profiles.SYSTEM_ZSH", paths.config_dir() / "no-zsh")
    monkeypatch.setattr("shutil.which", lambda name, *_a, **_k: None if name == "zsh" else f"/x/{name}")
    monkeypatch.setattr(main, "shed_pane_identity", lambda _env: [])

    def started(_port):  # the start's first step past the tool check: never serve from a test
        raise AssertionError("the start went past the tool check")

    monkeypatch.setattr(main, "port_in_use", started)
    return next(check.line() for check in main.doctor_mod.tool_checks({"tmux": "t", "ttyd": "t"}) if check.name == "zsh")


def test_the_server_refuses_to_start_without_zsh_with_doctors_own_line(monkeypatch):
    line = no_zsh(monkeypatch)
    result = run("--port", "7781", "--status-port", "7791")
    assert result.exit_code == 1 and line in result.output, result.output
    assert "brew" not in result.output or main.sys.platform == "darwin"


def test_a_cmd_override_needs_ttyd_alone(monkeypatch):
    no_zsh(monkeypatch)
    monkeypatch.setattr("shutil.which", lambda name, *_a, **_k: None)
    result = run("--port", "7781", "--status-port", "7791", "--cmd", "true")
    assert result.exit_code == 1 and "✗ ttyd" in result.output and "zsh" not in result.output and "tmux" not in result.output
