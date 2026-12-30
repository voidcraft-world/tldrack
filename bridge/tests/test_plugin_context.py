"""plugin_context.py: the host-side context carries the operator's plugin objects and origins, in the
shape the plugins read them (plugins/README.md § What the context carries)."""

import json
import sys
from pathlib import Path

import pytest

import tldrack.main as main
from tldrack.claude_cli import PlanLedger
from tldrack.decision_secret import NO_OPERATOR_PROOF, DecisionSecret
from tldrack.events import ChangeRelay
from tldrack.features import TEST_GATE, FeatureSwitches
from tldrack.plugin_context import RackPluginContext, unclaimed_settings
from tldrack.settings import Settings, load_settings, parse_settings
from tldrack.subscription_calls import SubscriptionCalls

PLUGIN = """
PLUGIN_NAME = "probe"
SEEN = {}

class Probe:
    name = PLUGIN_NAME
    def routes(self): return []
    def handle_get(self, subpath, query): return 404, {}
    def handle_post(self, subpath, query, body): return 404, {}

def create_plugin(context):
    reader = getattr(context, "plugin_settings", None)
    SEEN["settings"] = reader(PLUGIN_NAME) if callable(reader) else None
    SEEN["origins"] = getattr(context, "allowed_origins", None)
    return Probe()
"""


def settings(tmp_path: Path) -> Settings:
    return parse_settings(
        {"allowed_origins": ["https://rack.example"], "plugins": {"probe": {"enabled": True}, "ghost": {}}},
        tmp_path / "settings.json",
    )


def test_a_bare_context_reads_as_every_default():
    context = RackPluginContext(status_port=7682, log=lambda _m: None)
    assert context.plugin_settings("probe") == {} and context.allowed_origins == frozenset()


def test_a_mounted_plugin_reads_its_own_object_and_the_operator_origins(tmp_path, monkeypatch, capsys):
    plugin_dir = tmp_path / "probe"
    plugin_dir.mkdir()
    (plugin_dir / "bridge_plugin.py").write_text(PLUGIN)
    monkeypatch.setenv(main.PLUGINS_ENV, str(plugin_dir))
    registry, _dirs = main.load_rack_plugins(7681, 7682, "test", str(tmp_path), None, settings(tmp_path))
    assert "probe" in registry
    seen = sys.modules[type(registry["probe"]).__module__].SEEN
    assert seen["settings"] == {"enabled": True}
    assert seen["origins"] == frozenset({"https://rack.example"}), "loopback is never added"
    err = capsys.readouterr().err
    assert "plugins.ghost" in err and "plugins.probe" not in err, "only the unclaimed name is echoed"


def test_a_plugin_reads_the_bridges_switches_as_they_are_now(tmp_path, monkeypatch):
    assert RackPluginContext(status_port=7682, log=lambda _m: None).feature_on(TEST_GATE) is False
    plugin_dir = tmp_path / "probe"
    plugin_dir.mkdir()
    (plugin_dir / "bridge_plugin.py").write_text(
        PLUGIN.replace('SEEN["origins"]', 'SEEN["feature_on"] = context.feature_on\n    SEEN["origins"]')
    )
    monkeypatch.setenv(main.PLUGINS_ENV, str(plugin_dir))
    switches = FeatureSwitches(tmp_path / "features.json")
    registry, _dirs = main.load_rack_plugins(7681, 7682, "test", str(tmp_path), None, settings(tmp_path), switches)
    feature_on = sys.modules[type(registry["probe"]).__module__].SEEN["feature_on"]
    assert feature_on(TEST_GATE) is False
    switches.save({"set": {TEST_GATE: True}})
    assert feature_on(TEST_GATE) is True


def test_a_plugin_hints_through_the_relay_it_was_handed(tmp_path, monkeypatch):
    assert RackPluginContext(status_port=7682, log=lambda _m: None).changed("worktree") is None
    plugin_dir = tmp_path / "probe"
    plugin_dir.mkdir()
    (plugin_dir / "bridge_plugin.py").write_text(
        PLUGIN.replace('SEEN["origins"]', 'SEEN["changed"] = context.changed\n    SEEN["origins"]')
    )
    monkeypatch.setenv(main.PLUGINS_ENV, str(plugin_dir))
    relay, heard = ChangeRelay(), []
    registry, _dirs = main.load_rack_plugins(7681, 7682, "test", str(tmp_path), None, settings(tmp_path), changed=relay)
    relay.bind(heard.append)  # the handler comes after the plugins
    sys.modules[type(registry["probe"]).__module__].SEEN["changed"]("worktree")
    assert heard == ["worktree"]


def test_unclaimed_names_are_the_ones_no_plugin_answers_to(tmp_path):
    assert unclaimed_settings(settings(tmp_path), {"probe": object()}) == ["ghost"]
    assert unclaimed_settings(Settings(), {"probe": object()}) == []


def test_settings_json_round_trip_reaches_the_context(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"plugins": {"claude-skills": {"run": {"ci-sweep": True}}}}))

    context = RackPluginContext(status_port=7682, log=lambda _m: None, operator_settings=load_settings(path))
    assert context.plugin_settings("claude-skills") == {"run": {"ci-sweep": True}}


def test_a_plugin_tells_the_operators_press_by_the_pages_secret(tmp_path, monkeypatch):
    plugin_dir = tmp_path / "probe"
    plugin_dir.mkdir()
    (plugin_dir / "bridge_plugin.py").write_text(
        PLUGIN.replace('SEEN["origins"]', 'SEEN["refusal"] = context.operator_refusal\n    SEEN["origins"]')
    )
    monkeypatch.setenv(main.PLUGINS_ENV, str(plugin_dir))

    def loaded(secret):
        registry, _dirs = main.load_rack_plugins(
            7681, 7682, "test", str(tmp_path), settings=settings(tmp_path), decision_secret=secret
        )
        return sys.modules[type(registry["probe"]).__module__].SEEN["refusal"]

    refusal = loaded(DecisionSecret("s" * 43))
    press = {"origin": "https://rack.example", "x-vc-decision-secret": "s" * 43}  # the core hands names lowercased
    assert refusal(press) is None
    assert refusal({**press, "origin": "http://127.0.0.1:7682"}) is None, "the bridge's own page"
    for wrong in (
        {},
        {"origin": press["origin"]},
        {**press, "origin": "https://evil.example"},
        {**press, "x-vc-decision-secret": "x"},
    ):
        assert refusal(wrong) is not None
    del press["origin"]
    assert refusal(press) is not None, "a shell that has the secret and names no page"
    # Without a secret nobody is the operator, on a loaded bridge and on a bare context.
    everything = {"origin": "https://rack.example", "x-vc-decision-secret": ""}
    assert loaded(None)(everything) == NO_OPERATOR_PROOF
    assert RackPluginContext(status_port=7682, log=lambda _m: None).operator_refusal(everything) == NO_OPERATOR_PROOF


def test_the_plugins_check_the_secret_the_page_is_handed(tmp_path, monkeypatch):
    seen = {}

    def loaded(*args):
        seen["plugins"] = next(arg for arg in args if isinstance(arg, DecisionSecret))
        return {}, []

    def started(*_args, **kwargs):
        seen["page"] = kwargs["decision_secret"]
        raise OSError("the port is taken")

    monkeypatch.setattr(main, "load_rack_plugins", loaded)
    monkeypatch.setattr(main, "start_status_server", started)
    monkeypatch.setattr(main, "start_freshness", lambda *_a, **_k: None)
    with pytest.raises(OSError):
        main.serve_status(7681, 7682, "test", str(tmp_path), {}, main.ShutdownControl("status-only"))
    assert seen["plugins"] is seen["page"]


def test_a_plugin_gets_the_bridges_door_to_claude_and_none_from_a_bridge_without_it(tmp_path, monkeypatch):
    assert RackPluginContext(status_port=7682, log=lambda _m: None).subscription_calls is None
    plugin_dir = tmp_path / "probe"
    plugin_dir.mkdir()
    (plugin_dir / "bridge_plugin.py").write_text(
        PLUGIN.replace('SEEN["origins"]', 'SEEN["calls"] = context.subscription_calls\n    SEEN["origins"]')
    )
    monkeypatch.setenv(main.PLUGINS_ENV, str(plugin_dir))
    door = SubscriptionCalls(None, PlanLedger())
    registry, _dirs = main.load_rack_plugins(7681, 7682, "test", str(tmp_path), None, settings(tmp_path), subscription_calls=door)
    assert sys.modules[type(registry["probe"]).__module__].SEEN["calls"] is door


def test_the_status_server_binds_the_door_to_the_sessions_usage_readings(tmp_path, monkeypatch):
    bound = []
    door = SubscriptionCalls(None, PlanLedger())
    monkeypatch.setattr(door, "bind", bound.append)

    class Stop(Exception):
        pass

    def stop(*_args, **_kw):
        raise Stop

    monkeypatch.setattr(main, "build_status_handler", stop)
    with pytest.raises(Stop):
        main.start_status_server(0, "test", {}, None, subscription_calls=door)
    assert [read("nobody") for read in bound] == [None]
