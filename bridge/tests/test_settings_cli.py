"""`tldrack settings`: what an agent's pane sends and prints, against the real routes (test_settings_routes.Bridge)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from dev_page import DEV_OPERATOR
from test_memory_routes import PANE_OF
from test_settings_routes import Bridge
from tldrack import main as main_module, settings_cli
from tldrack.mission_cli import BridgeUnreachable
from tldrack.settings_cli import settings
from tldrack.settings_requests import NOTHING_CHANGED

BRIDGE_LOG = ("  settings: ", "  next-step: ", "  features: ")


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    made = Bridge(tmp_path, monkeypatch)
    yield made
    made.httpd.shutdown()
    made.httpd.server_close()


def run(bridge: Bridge, *args: str, session: str = "rs-dev-d"):
    env = {"TLDRACK_STATUS_PORT": str(bridge.rack.port), "TMUX_PANE": PANE_OF[session]}
    result = CliRunner().invoke(settings, list(args), env=env)
    # The bridge runs in this process, so the runner caught its log too.
    printed = [line for line in result.stdout.splitlines() if not line.startswith(BRIDGE_LOG)]
    return SimpleNamespace(exit_code=result.exit_code, stdout="\n".join(printed), stderr=result.stderr, output=result.output)


def filed(bridge: Bridge, *changes: str) -> str:
    result = run(bridge, "request", *changes, "--why", "a test")
    assert result.exit_code == 0, result.output
    return result.stdout.splitlines()[0]


def test_it_is_a_subcommand_and_no_verb_of_it_decides():
    assert main_module.main.commands["settings"] is settings
    assert set(settings.commands) == {"find", "get", "request", "status", "withdraw", "wait"}


def test_the_list_is_by_tab_with_a_mark_on_what_differs(bridge):
    bridge.metrics.configure({"enabled": False})
    out = run(bridge).stdout
    assert out.index("PROFILES") < out.index("FEATURES") < out.index("VOTES")
    (metrics,) = [line for line in out.splitlines() if "rack_metrics" in line]
    (steps,) = [line for line in out.splitlines() if " next_step " in line]
    assert metrics.startswith("* rack_metrics") and " off " in metrics and steps.startswith("  next_step")
    assert "Only the operator changes one" in out and "No browser has said" in out


def test_a_word_searches_and_json_is_the_wire(bridge):
    found = json.loads(run(bridge, "find", "PUSH", "--json").stdout)["settings"]
    assert "phone_pushes" in [row["key"] for row in found]
    assert "phone_pushes" in run(bridge, "push").stdout and "rack_metrics" not in run(bridge, "push").stdout
    assert len(json.loads(run(bridge, "--json").stdout)["settings"]) > len(found)
    nothing = run(bridge, "zzz")
    assert nothing.exit_code == 1 and "no setting holds the word" in nothing.stderr


def test_get_says_what_a_setting_takes_and_a_typo_names_the_nearest(bridge):
    out = run(bridge, "get", "next_step").stdout
    assert "now: off" in out and "live: " in out and "applies: at once" in out
    assert json.loads(run(bridge, "get", "next_step", "--json").stdout)["kind"] == "choice"
    assert "spends your plan or money" in run(bridge, "get", "shelf.votes").stdout
    typo = run(bridge, "get", "next_stp")
    assert typo.exit_code == 1 and "did you mean next_step?" in typo.stderr


def test_a_request_prints_its_id_first_and_that_nothing_changed(bridge):
    result = run(bridge, "request", "next_step=shadow", "shelf.votes=on", "--why", "to compare")
    first, *rest = result.stdout.splitlines()
    assert first.startswith("S-") and NOTHING_CHANGED in rest[-1] and f"wait {first}" in rest[-1]
    assert "  next_step: off → shadow" in rest
    assert bridge.step_mode() == "off" and bridge.presses == []
    again = run(bridge, "request", "next_step=live", "--why", "rather")
    assert f"It takes the place of {first}" in again.stdout
    assert run(bridge, "status", first).stdout.startswith(f"{first}: replaced")


def test_a_refused_request_exits_1_and_a_change_needs_a_value_and_a_reason(bridge):
    result = run(bridge, "request", "next_step=loud", "--why", "x")
    assert result.exit_code == 1 and "one of: off, shadow, live" in result.stderr
    assert run(bridge, "request", "next_step", "--why", "x").exit_code == 2
    assert run(bridge, "request", "next_step=live").exit_code == 2
    worker = run(bridge, "request", "next_step=live", "--why", "x", session="rs-dev-a")
    assert worker.exit_code == 1 and "tldrack lead ask" in worker.stderr
    assert bridge.call("GET", "/settings/requests")[1] == {"requests": []}


def test_status_and_withdraw(bridge):
    held = filed(bridge, "next_step=shadow")
    assert NOTHING_CHANGED in run(bridge, "status", held).stdout
    assert json.loads(run(bridge, "status", held, "--json").stdout)["state"] == "open"
    assert run(bridge, "withdraw", held, session="rs-dev-b").exit_code == 1
    assert "Nothing was changed" in run(bridge, "withdraw", held).stdout
    assert "withdrawn" in run(bridge, "status", held).stdout
    assert run(bridge, "status", "S-none").exit_code == 1


def test_wait_returns_when_the_operator_has_decided_also_past_a_restart(bridge, monkeypatch):
    held = filed(bridge, "next_step=shadow", "shelf.votes=on")
    real, naps, down = settings_cli.call, [], [True]

    def flaky(*args, **kwargs):
        if len(naps) == 1 and down:
            down.pop()
            raise BridgeUnreachable("it restarts")
        return real(*args, **kwargs)

    def nap(_seconds):
        naps.append(1)
        assert len(naps) < 5
        if len(naps) == 2:
            assert bridge.decide(held, "next_step")[0] == 200

    monkeypatch.setattr(settings_cli, "call", flaky)
    monkeypatch.setattr(settings_cli.time, "sleep", nap)
    result = run(bridge, "wait", held)
    assert result.exit_code == 0 and len(naps) == 2 and not down
    assert "next_step: off → shadow: applied" in result.stdout and "shelf.votes: off → on: not accepted" in result.stdout


def test_a_dismissal_and_a_due_restart_are_said(bridge):
    held = filed(bridge, "next_step=shadow")
    bridge.call("POST", "/settings/decide", {"id": held, "dismiss": True}, headers=DEV_OPERATOR)
    assert "Nothing was changed." in run(bridge, "wait", held).stdout
    bridge.rack.switches.offer_plugins(["laya"])
    held = filed(bridge, "plugin:laya=off")
    bridge.decide(held, "plugin:laya")
    out = run(bridge, "status", held).stdout
    assert "(restart): applied" in out and "A restart of the bridge is due" in out
