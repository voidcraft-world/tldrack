"""doctor.py: every line `tldrack doctor` can print, from invented facts. Nothing here reads the machine."""

from pathlib import Path

from tldrack import doctor
from tldrack.doctor import FAIL, OFF, OK, WARN, Facts

ALL_TOOLS = {
    "tmux": "/bin/tmux",
    "ttyd": "/bin/ttyd",
    "zsh": "/bin/zsh",
    "node": "/bin/node",
    "uv": "/bin/uv",
    "claude": "/bin/claude",
    "codex": None,
    "npm": "/bin/npm",
}
PATHS = {
    "config": {"dir": "/h/.config/tldrack", "source": "default"},
    "state": {"dir": "/h/.local/state/tldrack", "source": "default"},
    "data": {"dir": "/big/tldrack", "source": "paths.json"},
    "stores": {
        "ledger": {"dir": "/archive/agent-ledger", "source": "paths.json"},
        "rack": {"dir": "/big/tldrack/agent-rack", "source": "data"},
    },
}
PARTS = {"session namer": False, "live marks": False, "supervisor": False, "extra origins": False}


def facts(**over) -> Facts:
    base = dict(
        tools=ALL_TOOLS,
        paths=PATHS,
        settings=PARTS,
        profiles=[("claude", "claude", True, True), ("shell", "shell", True, None)],
        ports={7681: None, 7682: None},
        status_port=7682,
        snapshot=None,
        ui_dist=Path("/repo/ui/dist"),
        system="darwin",
    )
    return Facts(**{**base, **over})


def levels(sections) -> dict[str, str]:
    return {check.name: check.level for _, checks in sections for check in checks}


def test_a_ready_machine_with_nothing_running():
    sections = doctor.run_checks(facts())
    got = levels(sections)
    assert got["tmux"] == got["ttyd"] == got["zsh"] == got["agent CLI"] == got["port 7682"] == got["hooks claude"] == OK
    assert got["bridge"] == OFF and got["session namer"] == OFF and got["phone pushes"] == OFF
    assert "hooks shell" not in got, "a plain shell has no hooks"
    assert got["store ledger"] == OK and "store rack" not in got, "only a mapped store is worth a line"
    assert doctor.verdict(sections) == (0, "ready")


def test_missing_tmux_or_ttyd_stops_the_rack_and_names_the_fix():
    sections = doctor.run_checks(facts(tools={**ALL_TOOLS, "tmux": None, "ttyd": None}))
    assert levels(sections)["tmux"] == FAIL
    code, closing = doctor.verdict(sections)
    assert code == 1 and closing.startswith("2 problems")
    line = next(check.line() for _, checks in sections for check in checks if check.name == "ttyd")
    assert "✗ ttyd" in line and "→ brew install ttyd" in line


def test_a_missing_zsh_stops_the_rack_and_says_why():
    """Every pane starts through zsh (profiles.py): a machine without it starts the bridge and then
    no pane, so doctor must not call it ready."""
    sections = doctor.run_checks(facts(tools={**ALL_TOOLS, "zsh": None}, system="linux"))
    assert levels(sections)["zsh"] == FAIL
    assert doctor.verdict(sections) == (1, "1 problem to fix before the rack starts")
    line = next(check.line() for _, checks in sections for check in checks if check.name == "zsh")
    assert "✗ zsh" in line and "every pane" in line and "sudo apt-get install -y zsh" in line


def test_a_present_zsh_prints_its_path():
    zsh = next(check for check in doctor.tool_checks(ALL_TOOLS, "linux") if check.name == "zsh")
    assert zsh.level == OK and zsh.line().split() == ["✓", "zsh", "/bin/zsh"]


def test_find_tools_asks_the_bridges_own_shell_resolver(monkeypatch):
    asked = []
    monkeypatch.setattr(doctor, "resolve_cli", lambda kind, home, which: asked.append(kind) or "/x/zsh")
    tools = doctor.find_tools(lambda name: f"/w/{name}")
    assert asked == ["shell"] and tools["zsh"] == "/x/zsh" and tools["ttyd"] == "/w/ttyd"


def test_missing_required_is_doctors_failing_tool_lines_alone(monkeypatch):
    monkeypatch.setattr(doctor, "resolve_cli", lambda kind, home, which: which("zsh"))
    found = {"tmux": "/x/tmux", "node": None}
    failed = doctor.missing_required(which=found.get, system="linux")
    assert [check.name for check in failed] == ["ttyd", "zsh"], "a missing optional tool is not a refusal"
    assert failed == [check for check in doctor.tool_checks(doctor.find_tools(found.get), "linux") if check.level == FAIL]
    assert [check.name for check in doctor.missing_required(("ttyd",), found.get)] == ["ttyd"]


def test_install_hints_fit_the_system():
    linux = {check.name: check.fix for check in doctor.tool_checks({}, "linux")}
    mac = {check.name: check.fix for check in doctor.tool_checks({}, "darwin")}
    assert "brew" not in linux["ttyd"] and "sudo apt-get install -y ttyd" in linux["ttyd"]
    assert "https://github.com/tsl0922/ttyd" in linux["ttyd"], "the project link stays"
    assert "package manager" in linux["ttyd"], "apt is the example, not a claim that every Linux is Debian"
    assert mac["ttyd"].startswith("brew install ttyd") and mac["tmux"] == "brew install tmux"
    assert not any("brew" in fix for fix in linux.values())
    assert "apt-get" not in linux["uv"], "no distribution packages uv: its page is the hint"


def test_no_agent_cli_and_no_node_are_warnings_not_failures():
    sections = doctor.run_checks(facts(tools={**ALL_TOOLS, "claude": None, "node": None}, ui_dist=None))
    got = levels(sections)
    assert got["agent CLI"] == WARN and got["node"] == WARN and got["page"] == WARN
    assert doctor.verdict(sections) == (0, "ready, with 3 parts missing")


def test_hooks_not_installed_names_the_command():
    checks = doctor.hook_checks([("claude", "claude", True, False), ("codex", "codex", False, False)])
    assert checks[0].level == WARN and checks[0].fix == "tldrack hooks --install"
    assert checks[1].level == OFF, "a CLI that is not installed has nothing to install hooks into"


def test_a_port_held_by_another_program_is_named():
    held = {7681: (55, "/usr/bin/python3 -m http.server 7681"), 7682: None}
    check = doctor.port_checks(held, 7682, None)[0]
    assert check.level == FAIL and "pid 55" in check.detail and "--port" in check.fix


def test_a_running_rack_holding_its_own_ports_is_ok():
    held = {7681: (10, "ttyd -p 7681"), 7682: (11, "python -m tldrack.main")}
    sections = doctor.run_checks(facts(ports=held, snapshot={"plugins": {"worktree": {}, "laya": {}}}))
    got = levels(sections)
    assert got["port 7681"] == got["port 7682"] == got["bridge"] == got["plugins"] == OK
    detail = next(c.detail for _, cs in sections for c in cs if c.name == "plugins")
    assert detail == "laya, worktree"


def test_a_status_port_that_is_held_but_silent_is_a_failure():
    check = doctor.port_checks({7682: (11, "python -m tldrack.main")}, 7682, None)[0]
    assert check.level == FAIL and "tldrack kill && tldrack up" in check.fix


def test_a_broken_configuration_file_is_reported_not_raised():
    sections = doctor.run_checks(
        facts(paths={"error": "paths.json: unknown key 'cache'"}, settings="settings.json: unknown key 'x'")
    )
    got = levels(sections)
    assert got["paths"] == FAIL and got["settings"] == FAIL and doctor.verdict(sections)[0] == 1


def test_optional_parts_say_how_to_turn_each_on():
    checks = doctor.optional_checks(facts(settings={**PARTS, "session namer": True}, next_step_mode="shadow"))
    by_name = {check.name: check for check in checks}
    assert by_name["session namer"].level == OK and by_name["next step"].level == OK
    assert "tldrack notify --init" in by_name["phone pushes"].detail


def test_plugin_settings_name_what_is_configured_and_what_did_not_mount():
    def check(**over):
        return {c.name: c for c in doctor.optional_checks(facts(**over))}["plugin settings"]

    assert check().level == OFF and '"plugins"' in check().detail
    assert check(plugin_settings=("laya", "coordinator")).level == OK, "bridge down: nothing to compare"
    up = {"plugins": {"laya": {}, "coordinator": {}}}
    assert check(plugin_settings=("laya", "coordinator"), snapshot=up).level == OK
    stray = check(plugin_settings=("laya", "devcies"), snapshot=up)
    assert stray.level == WARN and "not mounted: devcies" in stray.detail


def test_a_worktree_repo_the_plugin_does_not_serve_is_named_with_its_fix():
    def check(**over):
        return {c.name: c for c in doctor.optional_checks(facts(**over))}.get("worktree repos")

    tree = {"path": "/h/worktrees/side/x", "branch": "feat/x", "main": "/h/code/side", "by": "added"}
    up = {"sessions": [{"session": "vc-1", "live": True, "work_tree": tree}, {"session": "vc-2", "live": True}]}
    assert check(snapshot=up) is None, "no plugin answered: nothing to compare"
    assert check(worktree_repos=("/h/code/main",)) is None, "bridge down: nothing to compare"
    unlisted = check(snapshot=up, worktree_repos=("/h/code/main",))
    assert unlisted.level == WARN and "/h/code/side" in unlisted.detail
    assert unlisted.fix == 'add "/h/code/side" to settings.json plugins.worktree.repos, then restart the bridge'
    served = check(snapshot=up, worktree_repos=("/h/code/main", "/h/code/side"))
    assert served.level == OK and served.detail == "2 served, 1 in use"
    gone = {"sessions": [{"session": "vc-1", "live": False, "work_tree": tree}]}
    assert check(snapshot=gone, worktree_repos=("/h/code/main",)).level == OK, "a gone row works nowhere"
    assert doctor.verdict(doctor.run_checks(facts(snapshot=up, worktree_repos=())))[0] == 0, "a warning, never a stop"


def test_the_served_repos_are_read_off_the_plugins_repos_body():
    home = str(Path.home())
    assert doctor.served_worktree_repos({"repos": [{"path": "~/code/a"}, {"path": ""}, "x"]}) == (f"{home}/code/a",)
    assert doctor.served_worktree_repos({"error": "nope"}) is None
    assert doctor.served_worktree_repos(None) is None


def test_what_is_switched_off_is_listed_not_warned_about():
    def check(**over):
        return {c.name: c for c in doctor.optional_checks(facts(**over))}["switched off"]

    assert check().level == OK and "every part runs" in check().detail
    off = check(features_off=("code_watch", "plugin:laya"))
    assert off.level == OFF and "code_watch, plugin:laya" in off.detail and "Settings page" in off.detail
    broken = check(features_error="features.json could not be read, so nothing is switched off: x")
    assert broken.level == WARN and "features.json" in broken.fix
    assert doctor.verdict(doctor.run_checks(facts(features_off=("code_watch",)))) == (0, "ready"), "off is a choice"


def test_what_a_page_switched_on_is_listed_too():
    def checks(**over):
        return {c.name: c for c in doctor.optional_checks(facts(**over))}

    assert "switched on" not in checks(), "nothing added: no line"
    on = checks(features_on=("plugin:devices", "enabled:devices"))["switched on"]
    assert on.level == OK and on.detail.startswith("plugin:devices, enabled:devices") and "Settings page" in on.detail
    assert doctor.verdict(doctor.run_checks(facts(features_on=("plugin:devices",)))) == (0, "ready"), "on is a choice"


def test_the_page_reads_the_same_checks_as_json():
    sections = doctor.run_checks(facts(profiles=[("claude", "claude", True, False)], tools={**ALL_TOOLS, "ttyd": None}))
    body = doctor.wire(sections)
    assert [section["title"] for section in body["sections"]] == [title for title, _ in sections]
    assert (body["exit"], body["verdict"]) == doctor.verdict(sections)
    checks = {check["name"]: check for section in body["sections"] for check in section["checks"]}
    assert checks["ttyd"] == {
        "name": "ttyd",
        "level": FAIL,
        "detail": "not found",
        "fix": "brew install ttyd, or https://github.com/tsl0922/ttyd",
        "action": None,
    }
    # The one check a page can fix with a request names the route's kind and its argument.
    assert checks["hooks claude"]["action"] == {"kind": doctor.ACTION_INSTALL_HOOKS, "profile": "claude"}
    assert checks["hooks claude"]["fix"] == "tldrack hooks --install"
    # An OK line carries no fix and no action, whatever the check was built with.
    assert checks["tmux"]["fix"] == "" and checks["tmux"]["action"] is None
    done = doctor.Check("hooks claude", OK, "installed", "tldrack hooks --install", {"kind": doctor.ACTION_INSTALL_HOOKS})
    assert done.wire()["fix"] == "" and done.wire()["action"] is None


def test_the_script_runner_is_off_and_says_which_node_it_would_use():
    got = {check.name: check for _, checks in doctor.run_checks(facts(node_version="v26.1.0")) for check in checks}
    runner = got["script runner"]
    assert runner.level == OFF and "off" in runner.detail and "v26.1.0" in runner.detail and not runner.fix


def test_a_script_runner_without_a_usable_node_is_a_fact_while_off_and_a_part_missing_once_on():
    old = doctor.script_runner_check(False, "v18.20.0")
    assert old.level == OFF and "too old" in old.detail and "20" in old.detail
    assert doctor.script_runner_check(False, None).level == OFF
    missing = doctor.script_runner_check(True, None, "darwin")
    assert missing.level == WARN and "not found" in missing.detail and "brew install node" in missing.fix
    assert doctor.script_runner_check(True, "v22.0.0").level == OK
    assert doctor.verdict(doctor.run_checks(facts(node_version=None)))[0] == 0


def test_packages_behind_the_lock_are_a_warning_that_names_them():
    assert "packages" not in levels(doctor.run_checks(facts())), "no checkout to ask"
    assert levels(doctor.run_checks(facts(packages_behind=())))["packages"] == OK
    behind = doctor.run_checks(facts(packages_behind=("the-core 1.0.0 (the lock has 2.0.0)",)))
    line = next(check for _, checks in behind for check in checks if check.name == "packages")
    assert line.level == WARN and "the-core 1.0.0" in line.detail and "uv" in line.fix and doctor.verdict(behind)[0] == 0
