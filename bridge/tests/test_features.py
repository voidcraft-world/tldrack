"""features.py: the operator's feature switches, their file, the loops that read them and the routes."""

import json
import re
import subprocess
from pathlib import Path

import pytest
from voidcraft_world_bridge.plugins import PluginContext, load_plugins

from tldrack import doctor, features, main, plugin_sources
from tldrack.agents_cli import PublicEntry, PublicStatus
from tldrack.features import (
    AUTO_CLEANUP,
    ADVERSARIAL_REVIEW,
    LEAD_LESSONS,
    AUTO_PR,
    AUTO_REVIEWS,
    PLAYBOOKS,
    PROJECT_MAP,
    AUTO_UPDATE,
    BRIDGE_FEATURES,
    CLOUD_HOSTS,
    CODE_WATCH,
    UPDATE_CHECK,
    LEDGER_INGEST,
    PUBLIC_STATUS,
    INCIDENT_CAPTURE,
    QUIET_TURNS,
    SCRIPT_RUNNER,
    SESSION_TELL,
    SHARED_MEMORY,
    TEST_GATE,
    FeatureSwitches,
    enable_key,
    mountable,
    plugin_key,
)
from tldrack.ledger.scheduler import LedgerScheduler
from tldrack.plugin_context import RackPluginContext
from tldrack.plugin_states import MountPlan
from tldrack.settings import load_settings
from test_agents_cli import ROOT, SID, Clock, _private
from test_freshness import monitor_for, tree, write  # noqa: F401
from test_session_routes import _with_body, spawner  # noqa: F401
from dev_page import DEV_OPERATOR, DEV_SETTINGS, NOT_THE_OPERATOR, NOT_THE_OPERATOR_IDS


def store(tmp_path: Path, *plugins: str) -> FeatureSwitches:
    return FeatureSwitches(tmp_path / "features.json", plugins)


#: A plugin the core's loader takes. `{name!r}` is its PLUGIN_NAME.
PLUGIN_SOURCE = (
    "PLUGIN_NAME = {name!r}\n"
    "class P:\n"
    "    name = PLUGIN_NAME\n"
    "    def routes(self): return []\n"
    "    def handle_get(self, subpath, query): return 404, {{}}\n"
    "    def handle_post(self, subpath, query, body): return 404, {{}}\n"
    "def create_plugin(context):\n"
    "    return P()\n"
)


def checkout(tmp_path: Path, *names: str) -> Path:
    """A checkout's `plugins/` holding one loadable plugin per name."""
    root = tmp_path / "checkout-plugins"
    root.mkdir(exist_ok=True)
    for name in names:
        write(root / name / "bridge_plugin.py", PLUGIN_SOURCE.format(name=name))
    return root


def rows_of(switches: FeatureSwitches) -> dict[str, dict]:
    return {row["key"]: row for row in switches.view()["features"]}


# --- the store ----------------------------------------------------------------


def test_no_file_runs_everything(tmp_path):
    switches = store(tmp_path, "laya")
    rows = switches.view()["features"]
    assert all(row["on"] is row["default"] and not row["pending"] for row in rows)
    # Everything runs, except the three parts that reach off this machine or act on it with no click, and the
    # experimental ones.
    assert [row["key"] for row in rows if not row["on"]] == [
        UPDATE_CHECK,
        AUTO_UPDATE,
        AUTO_PR,
        SHARED_MEMORY,
        INCIDENT_CAPTURE,
        SCRIPT_RUNNER,
        QUIET_TURNS,
        SESSION_TELL,
        ADVERSARIAL_REVIEW,
        AUTO_REVIEWS,
        LEAD_LESSONS,
        PLAYBOOKS,
        PROJECT_MAP,
        TEST_GATE,
        CLOUD_HOSTS,
        AUTO_CLEANUP,
    ]
    assert switches.view()["error"] is None and switches.off_keys() == []
    assert not switches.path.exists()  # reading never writes


def test_every_line_of_a_part_fits_what_the_page_reads():
    """`ui/src/settings/features-client.ts` takes at most 600 characters for each, and drops the whole row past that."""
    for feature in BRIDGE_FEATURES:
        for line in (feature.does, feature.cost, feature.without):
            assert 0 < len(line) <= 600, feature.key


def test_automatic_reviews_are_a_yes_of_their_own_beside_the_reviewer(tmp_path):
    """Pausing them leaves REVIEW as it is, and one press can switch on all that they need."""
    switches = store(tmp_path)
    keys = [feature.key for feature in BRIDGE_FEATURES]
    assert keys.index(AUTO_REVIEWS) == keys.index(ADVERSARIAL_REVIEW) + 1
    row = rows_of(switches)[AUTO_REVIEWS]
    assert (row["title"], row["default"], row["lite"], row["applies"]) == ("Automatic reviews", False, True, "now")
    switches.save({"set": {AUTO_REVIEWS: True, ADVERSARIAL_REVIEW: True, SHARED_MEMORY: True}})
    assert all(switches.on(key) for key in (AUTO_REVIEWS, ADVERSARIAL_REVIEW, SHARED_MEMORY))
    switches.save({"set": {AUTO_REVIEWS: False}})
    assert [switches.on(key) for key in (AUTO_REVIEWS, ADVERSARIAL_REVIEW, SHARED_MEMORY)] == [False, True, True]


def test_what_these_three_say_of_each_other_is_so(tmp_path):
    """Read where the operator decides: what may be billed, what still starts, and what stays on the findings page."""
    rows = rows_of(store(tmp_path))
    assert "billed if extra usage is on" in rows[AUTO_REVIEWS]["cost"]
    assert "a LEAD run still are" in rows[AUTO_REVIEWS]["without"], "`lead/reviews.py` starts them whatever this switch says"
    without = rows[SHARED_MEMORY]["without"]
    assert "no MEMORY" in without and "FINDINGS stays only for the reports while Adversarial review is on" in without


def test_a_missing_file_is_made_by_the_first_save_with_nothing_else_in_it(tmp_path):
    switches = FeatureSwitches(tmp_path / "not-made-yet" / "features.json", ["laya"])
    assert not switches.path.parent.exists()
    switches.save({"set": {plugin_key("laya"): False}})
    assert json.loads(switches.path.read_text()) == {"version": 1, "off": ["plugin:laya"]}
    assert [path.name for path in switches.path.parent.iterdir()] == ["features.json"], "no temp file is left beside it"


def test_a_part_that_is_off_by_default_is_listed_only_once_switched_on(tmp_path):
    switches = store(tmp_path)
    assert switches.on(AUTO_UPDATE) is False and switches.on(UPDATE_CHECK) is False and switches.on(CODE_WATCH) is True
    switches.save({"set": {AUTO_UPDATE: True, CODE_WATCH: False}})
    assert json.loads(switches.path.read_text()) == {"version": 1, "off": [CODE_WATCH], "on": [AUTO_UPDATE]}
    again = store(tmp_path)
    assert again.on(AUTO_UPDATE) is True and again.off_keys() == [CODE_WATCH]
    again.save({"set": {AUTO_UPDATE: False}})
    assert json.loads(switches.path.read_text()) == {"version": 1, "off": [CODE_WATCH]}
    assert store(tmp_path).on(AUTO_UPDATE) is False and store(tmp_path).off_keys() == [CODE_WATCH]


def test_a_file_from_before_the_on_list_and_a_bad_on_list(tmp_path):
    path = tmp_path / "features.json"
    path.write_text(json.dumps({"version": 1, "off": [AUTO_UPDATE]}))  # off, said the old way round
    assert store(tmp_path).on(AUTO_UPDATE) is False and store(tmp_path).off_keys() == []
    path.write_text(json.dumps({"version": 1, "off": [], "on": "auto_update"}))
    broken = store(tmp_path)
    assert broken.on(AUTO_UPDATE) is False and "on must be a list" in broken.error


def test_a_switch_is_saved_and_survives_a_restart(tmp_path):
    switches = store(tmp_path)
    view = switches.save({"set": {CODE_WATCH: False}})
    assert [row["key"] for row in view["features"] if row["on"] is not row["default"]] == [CODE_WATCH]
    assert json.loads(switches.path.read_text()) == {"version": 1, "off": [CODE_WATCH]}
    assert store(tmp_path).on(CODE_WATCH) is False and store(tmp_path).on(PUBLIC_STATUS) is True
    switches.save({"set": {CODE_WATCH: True}})
    assert store(tmp_path).off_keys() == []


def test_the_view_carries_what_the_page_draws(tmp_path):
    rows = {row["key"]: row for row in store(tmp_path, "laya", "my-plugin").view()["features"]}
    assert set(rows) == {feature.key for feature in BRIDGE_FEATURES} | {"plugin:laya", "plugin:my-plugin"}
    assert rows[CODE_WATCH]["group"] == "bridge" and rows[CODE_WATCH]["applies"] == "now" and rows[CODE_WATCH]["lite"] is True
    laya = rows["plugin:laya"]
    assert laya["group"] == "plugins" and laya["applies"] == "restart" and laya["lite"] is False and laya["title"] == "laya"
    for row in rows.values():
        assert all(isinstance(row[key], str) and row[key] for key in ("title", "does", "cost", "without"))
    # A plugin directory this build has no words for still gets a switch.
    assert rows["plugin:my-plugin"]["does"] == features.UNKNOWN_PLUGIN[0]
    # A plugin row has the three load fields; a bridge that was not told what it mounted says null.
    assert all(laya[key] is None for key in ("state", "error", "mounted_as"))
    assert "state" not in rows[CODE_WATCH]
    assert store(tmp_path, "laya").view()["builtins"] == []


def test_a_plugin_switch_is_pending_until_the_next_start(tmp_path):
    switches = store(tmp_path, "laya")
    view = switches.save({"set": {"plugin:laya": False, CODE_WATCH: False}})
    rows = {row["key"]: row for row in view["features"]}
    assert rows["plugin:laya"]["pending"] is True and switches.started_on("plugin:laya") is True
    assert rows[CODE_WATCH]["pending"] is False  # a `now` switch is never pending
    restarted = store(tmp_path, "laya")
    assert {row["key"]: row["pending"] for row in restarted.view()["features"]}["plugin:laya"] is False
    assert restarted.started_on("plugin:laya") is False


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"set": {}},
        {"set": [CODE_WATCH]},
        {"set": {"no_such_feature": False}},
        {"set": {"plugin:not-offered": False}},
        {"set": {CODE_WATCH: "off"}},
        {"set": {CODE_WATCH: 0}},
        {"set": {CODE_WATCH: False, "no_such_feature": True}},
        # A plugin is switched by a key this bridge offered. A path, a package or a module is not one.
        {"set": {"plugin:/tmp/evil": True}},
        {"set": {"plugin:../../elsewhere": True}},
        {"set": {"plugin:devices": True}},  # a real plugin's name, on a store that was not offered it
        {"set": {"/tmp/evil": True}},
        {"set": {"some-package==1.0": True}},
        {"set": {CODE_WATCH: False}, "install": "some-package"},
    ],
)
def test_a_bad_request_changes_nothing(tmp_path, body):
    switches = store(tmp_path)
    switches.save({"set": {PUBLIC_STATUS: False}})
    before = switches.path.read_bytes()
    with pytest.raises(ValueError):
        switches.save(body)
    assert switches.path.read_bytes() == before and switches.off_keys() == [PUBLIC_STATUS]


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "[]",
        "{}",
        '{"version": 2, "off": []}',
        '{"version": 1}',
        '{"version": 1, "off": "code_watch"}',
        '{"version": 1, "off": [1]}',
    ],
)
def test_an_unreadable_file_switches_nothing_off_and_says_so(tmp_path, text):
    path = tmp_path / "features.json"
    path.write_text(text)
    switches = FeatureSwitches(path)
    assert switches.off_keys() == [] and switches.on(CODE_WATCH)
    assert "could not be read" in switches.view()["error"] and "features.json" in switches.view()["error"]
    # Saving replaces the file, so the error is gone.
    assert switches.save({"set": {CODE_WATCH: False}})["error"] is None
    assert FeatureSwitches(path).error is None


def test_a_stored_key_this_build_does_not_know_is_kept_and_not_shown(tmp_path):
    path = tmp_path / "features.json"
    path.write_text(json.dumps({"version": 1, "off": ["from_a_newer_build", "plugin:gone"]}))
    switches = FeatureSwitches(path)
    assert switches.error is None and switches.off_keys() == []
    switches.save({"set": {CODE_WATCH: False}})
    assert json.loads(path.read_text())["off"] == [CODE_WATCH, "from_a_newer_build", "plugin:gone"]


def test_a_write_keeps_every_key_it_was_not_asked_to_change(tmp_path):
    path = tmp_path / "features.json"
    kept = {"version": 1, "off": [PUBLIC_STATUS, "from_a_newer_build"], "on": ["plugin:gone"], "note": {"from": "a newer build"}}
    path.write_text(json.dumps(kept))
    switches = FeatureSwitches(path)
    switches.save({"set": {CODE_WATCH: False}})
    assert json.loads(path.read_text()) == {**kept, "off": [CODE_WATCH, "from_a_newer_build", PUBLIC_STATUS]}
    switches.save({"set": {CODE_WATCH: True}})
    assert json.loads(path.read_text()) == {**kept, "off": ["from_a_newer_build", PUBLIC_STATUS]}
    assert FeatureSwitches(path).error is None


def test_a_failed_write_is_raised_and_leaves_memory_and_disk_alone(tmp_path, monkeypatch):
    switches = store(tmp_path)

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr("tldrack.features.os.replace", fail)
    with pytest.raises(OSError):
        switches.save({"set": {CODE_WATCH: False}})
    assert switches.on(CODE_WATCH) and not switches.path.exists()
    assert not list(tmp_path.glob("features-*.tmp"))


# --- plugins: the switches only subtract ----------------------------------------


def test_a_switched_off_plugin_is_not_mounted(tmp_path):
    dirs = [tmp_path / "worktree", tmp_path / "laya", tmp_path / "phone-link"]
    switches = store(tmp_path)
    assert mountable(dirs, switches) == (dirs, [])
    switches.save({"set": {plugin_key("phone-link"): False}})
    assert mountable(dirs, store(tmp_path)) == ([dirs[0], dirs[1]], ["phone-link"])


def test_a_directory_no_plugin_could_be_named_after_is_never_skipped(tmp_path):
    odd = tmp_path / "Not A Plugin Name"
    path = tmp_path / "features.json"
    path.write_text(json.dumps({"version": 1, "off": [plugin_key(odd.name)]}))
    switches = FeatureSwitches(path)
    assert mountable([odd], switches, checkout=tmp_path / "no-checkout") == ([odd], [])
    assert all(row["group"] == "bridge" for row in switches.view()["features"])


# --- plugins: and add only the checkout's own, by name ---------------------------


def test_a_checkout_extra_is_offered_and_off_until_switched_on(tmp_path):
    root = checkout(tmp_path, "worktree", "devices", "coordinator")
    named = [root / "worktree"]
    switches = store(tmp_path)
    assert mountable(named, switches, env={}, checkout=root) == (named, []), "an extra that is off is not 'switched off'"
    rows = rows_of(switches)
    assert [key for key in rows if key.startswith("plugin:")] == ["plugin:worktree", "plugin:coordinator", "plugin:devices"]
    for key in ("plugin:coordinator", "plugin:devices"):
        assert rows[key]["on"] is False and rows[key]["default"] is False and rows[key]["pending"] is False
        assert rows[key]["applies"] == "restart" and rows[key]["lite"] is False
    assert rows["plugin:devices"]["does"] == features.PLUGIN_NOTES["devices"][0]
    assert rows["plugin:worktree"]["default"] is True
    assert switches.off_keys() == [] and not switches.path.exists()
    assert switches.mount_plan == MountPlan((root / "worktree",), (root / "coordinator", root / "devices"), (root / "worktree",))


def test_switching_an_extra_on_is_stored_under_on_and_mounts_it_last(tmp_path):
    root = checkout(tmp_path, "worktree", "laya", "devices", "coordinator")
    named = [root / "worktree", root / "laya"]
    switches = store(tmp_path)
    mountable(named, switches, env={}, checkout=root)
    view = switches.save({"set": {plugin_key("devices"): True, plugin_key("laya"): False}})
    assert json.loads(switches.path.read_text()) == {"version": 1, "off": ["plugin:laya"], "on": ["plugin:devices"]}
    rows = {row["key"]: row for row in view["features"]}
    # Saved, and not running yet: both wait for the next start.
    assert rows["plugin:devices"]["on"] is True and rows["plugin:devices"]["pending"] is True
    assert rows["plugin:laya"]["on"] is False and rows["plugin:laya"]["pending"] is True
    assert switches.started_on(plugin_key("devices")) is False and switches.started_on(plugin_key("laya")) is True

    restarted = store(tmp_path)
    mounting, skipped = mountable(named, restarted, env={}, checkout=root)
    assert mounting == [root / "worktree", root / "devices"], "the source's own first, then the extras"
    assert skipped == ["laya"]
    rows = rows_of(restarted)
    assert rows["plugin:devices"]["on"] is True and rows["plugin:devices"]["pending"] is False
    assert restarted.started_on(plugin_key("devices")) is True
    # Off again: the key leaves the file, and the row waits for the next start.
    view = restarted.save({"set": {plugin_key("devices"): False}})
    assert json.loads(restarted.path.read_text()) == {"version": 1, "off": ["plugin:laya"]}
    assert {row["key"]: row["pending"] for row in view["features"]}["plugin:devices"] is True


def test_the_directory_of_an_extra_comes_from_the_checkout_never_from_the_file(tmp_path):
    root = checkout(tmp_path, "devices")
    path = tmp_path / "features.json"
    # A file edited by hand to name things that are not this checkout's plugins.
    path.write_text(
        json.dumps({"version": 1, "off": [], "on": ["plugin:devices", "plugin:evil", "plugin:/tmp/evil", "/tmp/evil"]})
    )
    switches = FeatureSwitches(path)
    mounting, _skipped = mountable([], switches, env={}, checkout=root)
    assert mounting == [root / "devices"]
    assert [key for key in rows_of(switches) if key.startswith("plugin:")] == ["plugin:devices"]


def test_a_list_the_operator_named_offers_no_extras_whatever_the_file_says(tmp_path):
    root = checkout(tmp_path, "alpha", "devices")
    path = tmp_path / "features.json"
    path.write_text(json.dumps({"version": 1, "off": [], "on": ["plugin:devices"]}))
    switches = FeatureSwitches(path)
    named = [root / "alpha"]
    assert mountable(named, switches, env={"TLDRACK_PLUGINS": str(root / "alpha")}, checkout=root) == (named, [])
    assert [key for key in rows_of(switches) if key.startswith("plugin:")] == ["plugin:alpha"]
    with pytest.raises(ValueError, match="Unknown feature"):
        switches.save({"set": {plugin_key("devices"): True}})
    assert json.loads(path.read_text())["on"] == ["plugin:devices"], "the stored answer is kept for a start that offers it"


def test_a_sealed_dev_rack_stays_sealed(tmp_path):
    """The sealed dev rack's own config (`scripts/dev_rack.py` `write_config`): a `plugins.json`
    that names the plugins with no listener of their own and leaves phone-link out, and a
    `features.json`. No variable is set. Nothing a page sends may mount what the list left out."""
    root = checkout(tmp_path, "worktree", "agent-canvas", "claude-skills", "laya", "phone-link", "coordinator", "devices")
    config = tmp_path / "config"
    config.mkdir()
    sealed = [root / name for name in ("worktree", "agent-canvas", "claude-skills", "laya")]
    (config / "plugins.json").write_text(json.dumps({"version": 1, "exact": True, "plugins": [str(path) for path in sealed]}))
    # A features file that already asks for the left-out ones, as a hostile or stale write would.
    (config / "features.json").write_text(
        json.dumps(
            {
                "version": 1,
                "off": ["ledger_ingest"],
                "on": ["plugin:phone-link", "plugin:devices", "plugin:coordinator", "enabled:devices", "enabled:coordinator"],
            }
        )
    )
    switches = FeatureSwitches(config / "features.json")
    assert mountable(sealed, switches, env={}, checkout=root) == (sealed, [])
    assert switches.mount_plan == MountPlan(tuple(sealed), (), tuple(sealed))
    offered = [key for key in rows_of(switches) if key.startswith("plugin:")]
    assert offered == [plugin_key(path.name) for path in sealed], "/features offers the list, and no extra"
    for left_out in ("phone-link", "devices", "coordinator"):
        for key in (plugin_key(left_out), enable_key(left_out)):
            with pytest.raises(ValueError, match="Unknown feature"):
                switches.save({"set": {key: True}})
    # Switching one of the list off still works: the page subtracts.
    switches.save({"set": {plugin_key("laya"): False}})
    again = FeatureSwitches(config / "features.json")
    assert mountable(sealed, again, env={}, checkout=root) == (sealed[:3], ["laya"])
    # An empty exact list, and a file nobody can parse, take no extras either.
    for body in ('{"version": 1, "exact": true, "plugins": []}', "{not json"):
        (config / "plugins.json").write_text(body)
        bare = FeatureSwitches(config / "features.json")
        assert mountable([], bare, env={}, checkout=root) == ([], [])
        assert not [key for key in rows_of(bare) if key.startswith("plugin:")]


def named_list(tmp_path: Path, *named: Path, body: dict | None = None) -> Path:
    """A config directory whose `plugins.json` names `named`: the operator's own list."""
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    (config / "plugins.json").write_text(json.dumps({"version": 1, "plugins": [str(path) for path in named], **(body or {})}))
    return config


def test_a_discovered_but_unnamed_plugin_is_added_with_only_its_own_entry(tmp_path):
    """The first switch-on of a plugin the operator's `plugins.json` does not name: a row, off, and
    one press. The answer is one key in `features.json`; the operator's list is not touched."""
    root = checkout(tmp_path, "worktree", "laya", "beta", "devices")
    mine = tmp_path / "mine" / "my-plugin"
    write(mine / "bridge_plugin.py", PLUGIN_SOURCE.format(name="my-plugin"))
    named = [mine, root / "worktree"]
    config = named_list(tmp_path, *named)
    plugins_before = (config / "plugins.json").read_bytes()
    stored = {"version": 1, "off": [CODE_WATCH, "plugin:gone"], "on": [AUTO_UPDATE], "note": "kept"}
    (config / "features.json").write_text(json.dumps(stored))

    switches = FeatureSwitches(config / "features.json")
    assert mountable(named, switches, env={}, checkout=root) == (named, [])
    rows = rows_of(switches)
    offered = [key for key in rows if key.startswith("plugin:")]
    assert offered == ["plugin:my-plugin", "plugin:worktree", "plugin:beta", "plugin:devices", "plugin:laya"]
    for key in ("plugin:beta", "plugin:devices", "plugin:laya"):
        assert rows[key]["on"] is False and rows[key]["default"] is False, "found, and marked off"

    view = switches.save({"set": {plugin_key("beta"): True}})
    assert json.loads((config / "features.json").read_text()) == {**stored, "on": [AUTO_UPDATE, "plugin:beta"]}
    assert (config / "plugins.json").read_bytes() == plugins_before, "the operator's list is never written"
    assert sorted(path.name for path in config.iterdir()) == ["features.json", "plugins.json"], "no other file, no temp file"
    after = {row["key"]: row for row in view["features"]}
    assert after["plugin:beta"]["on"] is True and after["plugin:beta"]["pending"] is True
    assert [key for key, row in after.items() if row["on"] is not rows[key]["on"]] == ["plugin:beta"], "no other switch moved"

    restarted = FeatureSwitches(config / "features.json")
    mounting, skipped = mountable(named, restarted, env={}, checkout=root)
    assert mounting == [*named, root / "beta"] and skipped == []
    assert root / "beta" in restarted.mount_plan.extras, "the directory is the one the bridge found, by name"
    # Off again: its entry leaves the file, and nothing else does.
    restarted.save({"set": {plugin_key("beta"): False}})
    assert json.loads((config / "features.json").read_text()) == stored
    assert (config / "plugins.json").read_bytes() == plugins_before


def test_an_undiscovered_plugin_id_is_refused(tmp_path):
    """A switch flips only a plugin the bridge found itself or the list names. Anything else is a
    400 at the route, whatever the name: a plugin kept somewhere the bridge does not walk, a
    package, a name that only looks like the checkout's."""
    root = checkout(tmp_path, "worktree", "beta")
    neighbour = tmp_path / "mine" / "a-neighbour"  # beside a named plugin, and outside the checkout
    for directory in (tmp_path / "mine" / "my-plugin", neighbour):
        write(directory / "bridge_plugin.py", PLUGIN_SOURCE.format(name=directory.name))
    (root / "no-entry-module").mkdir()  # in the checkout, and not a plugin
    named = [tmp_path / "mine" / "my-plugin"]
    config = named_list(tmp_path, *named)
    switches = FeatureSwitches(config / "features.json")
    mountable(named, switches, env={}, checkout=root)
    for unknown in ("a-neighbour", "no-entry-module", "devices", "not-anywhere", "some-package", "beta2", "bet"):
        for key in (plugin_key(unknown), enable_key(unknown)):
            with pytest.raises(ValueError, match="Unknown feature"):
                switches.save({"set": {key: True}})
        # Refused whole: a good key beside it is not written either.
        with pytest.raises(ValueError, match="Unknown feature"):
            switches.save({"set": {plugin_key("beta"): True, plugin_key(unknown): True}})
    assert not switches.path.exists(), "a refused write makes no file"
    # A file edited by hand to ask for them mounts none of them either.
    switches.path.write_text(
        json.dumps({"version": 1, "off": [], "on": ["plugin:a-neighbour", "plugin:not-anywhere", str(neighbour)]})
    )
    again = FeatureSwitches(switches.path)
    assert mountable(named, again, env={}, checkout=root) == (named, [])


@pytest.mark.parametrize(
    "plugin_id",
    [
        "../beta",
        "./beta",
        "beta/",
        "beta/..",
        "beta/../beta",
        "checkout-plugins/beta",
        "/beta",
        "~/beta",
        "..",
        ".",
        "",
        "beta\\..\\beta",
        "beta\x00",
        "beta\n",
        " beta",
        "beta.py",
        "beta:beta",
        "Beta",
        "%2e%2e%2fbeta",
        "file:///beta",
    ],
)
def test_a_plugin_id_with_path_characters_is_refused(tmp_path, plugin_id):
    """The request carries a name out of the bridge's own list. A string that would be a path to
    the very directory that IS offered is still not that name, and is refused before any disk is read."""
    root = checkout(tmp_path, "beta")
    config = named_list(tmp_path)
    switches = FeatureSwitches(config / "features.json")
    mountable([], switches, env={}, checkout=root)
    assert plugin_key("beta") in rows_of(switches), "the plugin itself is offered"
    absolute = str(root / "beta")
    for key in (plugin_key(plugin_id), plugin_key(absolute), absolute, enable_key(plugin_id), plugin_id):
        with pytest.raises(ValueError):
            switches.save({"set": {key: True}})
    assert not switches.path.exists()
    assert switches.mount_plan == MountPlan((), (root / "beta",), ())


def test_a_directory_whose_name_is_no_plugin_name_is_never_offered(tmp_path):
    root = checkout(tmp_path, "beta", "Not A Plugin", "..hidden", "under_score")
    config = named_list(tmp_path)
    switches = FeatureSwitches(config / "features.json")
    assert mountable([], switches, env={}, checkout=root) == ([], [])
    assert [key for key in rows_of(switches) if key.startswith("plugin:")] == ["plugin:beta"]


# --- a gated plugin's second yes -------------------------------------------------


def test_a_gated_plugin_says_whether_its_own_setting_is_on_disk(tmp_path):
    root = checkout(tmp_path, "worktree", "devices", "coordinator")
    switches = store(tmp_path)
    mountable([root / "worktree"], switches, env={}, checkout=root)
    rows = rows_of(switches)
    # No settings file: both gated plugins would mount idle, and say so before any restart.
    assert rows["plugin:devices"]["needs_setting"] is True and rows["plugin:coordinator"]["needs_setting"] is True
    assert rows["plugin:worktree"]["needs_setting"] is None, "a plugin with no setting of its own is not asked"
    assert "needs_setting" not in rows[CODE_WATCH] and "enable_key" not in rows[CODE_WATCH]
    # The file is silent, so the page may say the yes itself; a plugin with no such setting has no key.
    assert rows["plugin:devices"]["enable_key"] == "enabled:devices" and rows["plugin:worktree"]["enable_key"] is None
    assert rows["plugin:devices"]["setting_said"] == "silent" and rows["plugin:worktree"]["setting_said"] is None
    # The operator adds the line by hand; the next view reads the file as it is now.
    switches.settings_file.write_text(json.dumps({"plugins": {"devices": {"enabled": True}, "coordinator": {"enabled": "yes"}}}))
    rows = rows_of(switches)
    assert rows["plugin:devices"]["needs_setting"] is False
    assert rows["plugin:coordinator"]["needs_setting"] is True, "only a JSON true turns it on"
    # The file has spoken for both, so the page is offered no key for either: the hand wins.
    assert rows["plugin:devices"]["enable_key"] is None and rows["plugin:coordinator"]["enable_key"] is None
    # The row says WHAT the file said, so the page never asks for a line that is already there.
    assert (rows["plugin:devices"]["setting_said"], rows["plugin:coordinator"]["setting_said"]) == ("yes", "no")
    # A file that cannot be read turns nothing on, and is not silence.
    switches.settings_file.write_text("{not json")
    row = rows_of(switches)["plugin:devices"]
    assert row["needs_setting"] is True and row["enable_key"] is None and row["setting_said"] == "unreadable"
    # This module reads that file and never writes it.
    switches.save({"set": {plugin_key("devices"): True}})
    assert switches.settings_file.read_text() == "{not json"


def test_the_pages_yes_stands_in_for_a_gated_plugins_setting(tmp_path):
    """Coordinator and devices without a hand edit: the row's `enable_key`, written true by the
    same route, is the second yes. It is stored in `features.json` and nowhere else."""
    root = checkout(tmp_path, "worktree", "devices", "coordinator")
    switches = store(tmp_path)
    mountable([root / "worktree"], switches, env={}, checkout=root)
    # One write: mount it, and run it.
    view = switches.save({"set": {plugin_key("devices"): True, enable_key("devices"): True}})
    assert json.loads(switches.path.read_text()) == {"version": 1, "off": [], "on": ["enabled:devices", "plugin:devices"]}
    rows = {row["key"]: row for row in view["features"]}
    assert "enabled:devices" not in rows, "the yes is not a switch of its own: no preset can send it"
    devices = rows["plugin:devices"]
    assert (devices["on"], devices["pending"], devices["needs_setting"], devices["enable_key"]) == (
        True,
        True,
        False,
        "enabled:devices",
    )
    assert rows["plugin:coordinator"]["needs_setting"] is True, "one plugin's yes is not another's"
    assert features.page_enabled(switches.path) == frozenset({"devices"})
    assert not switches.settings_file.exists(), "settings.json is never written"
    # The mount switch alone is not the yes: on, and still asking.
    switches.save({"set": {plugin_key("coordinator"): True}})
    assert rows_of(switches)["plugin:coordinator"]["needs_setting"] is True
    assert features.page_enabled(switches.path) == frozenset({"devices"})
    # Switching the plugin off takes its yes back, with nothing more said: both entries leave the file.
    switches.save({"set": {plugin_key("devices"): False}})
    assert json.loads(switches.path.read_text()) == {"version": 1, "off": [], "on": ["plugin:coordinator"]}
    assert features.page_enabled(switches.path) == frozenset()
    # So does a write that says both at once, whichever way round, and a yes alone can be taken back too.
    switches.save({"set": {enable_key("coordinator"): True, plugin_key("coordinator"): False}})
    assert json.loads(switches.path.read_text()) == {"version": 1, "off": []}
    switches.save({"set": {enable_key("coordinator"): True}})
    switches.save({"set": {enable_key("coordinator"): False}})
    assert json.loads(switches.path.read_text()) == {"version": 1, "off": []}


def test_the_pages_yes_covers_a_gated_plugin_the_operator_named(tmp_path):
    # Named in the operator's own list, so its mount switch is on by default, and it mounts idle.
    root = checkout(tmp_path, "devices")
    config = named_list(tmp_path, root / "devices")
    switches = FeatureSwitches(config / "features.json")
    mountable([root / "devices"], switches, env={}, checkout=root)
    row = rows_of(switches)["plugin:devices"]
    assert (row["on"], row["default"], row["needs_setting"], row["enable_key"]) == (True, True, True, "enabled:devices")
    # A preset writes every switch to its default. That is not the operator saying "run it".
    switches.save({"set": {row["key"]: row["default"] for row in switches.view()["features"]}})
    assert rows_of(switches)["plugin:devices"]["needs_setting"] is True and features.page_enabled(switches.path) == frozenset()
    switches.save({"set": {enable_key("devices"): True}})
    assert json.loads(switches.path.read_text()) == {"version": 1, "off": [], "on": ["enabled:devices"]}
    assert rows_of(switches)["plugin:devices"]["needs_setting"] is False
    # The hand wins: a settings file that says no keeps it idle, and the page's key is withdrawn.
    switches.settings_file.write_text(json.dumps({"plugins": {"devices": {"enabled": False}}}))
    row = rows_of(switches)["plugin:devices"]
    assert row["needs_setting"] is True and row["enable_key"] is None


@pytest.mark.parametrize("said", [False, True, "yes", None])
def test_a_yes_the_row_does_not_offer_is_refused_while_the_file_has_spoken(tmp_path, said):
    """The write is held to what the row offers: once settings.json says anything about
    `plugins.devices.enabled`, no request stores a yes for it, and nothing is written."""
    root = checkout(tmp_path, "devices")
    config = named_list(tmp_path, root / "devices")
    switches = FeatureSwitches(config / "features.json")
    mountable([root / "devices"], switches, env={}, checkout=root)
    switches.settings_file.write_text(json.dumps({"plugins": {"devices": {"enabled": said}}}))
    assert rows_of(switches)["plugin:devices"]["enable_key"] is None
    with pytest.raises(ValueError, match="settings.json already says plugins.devices.enabled"):
        switches.save({"set": {enable_key("devices"): True}})
    assert not switches.path.exists() and features.page_enabled(switches.path) == frozenset()
    # Deleting the line later finds no yes waiting: the plugin stays idle until a row is pressed.
    switches.settings_file.unlink()
    assert rows_of(switches)["plugin:devices"]["needs_setting"] is True


def test_a_file_that_cannot_be_read_is_not_silence_for_a_write_either(tmp_path):
    root = checkout(tmp_path, "devices")
    switches = store(tmp_path)
    mountable([], switches, env={}, checkout=root)
    switches.settings_file.write_text("{not json")
    with pytest.raises(ValueError, match="settings.json already says"):
        switches.save({"set": {plugin_key("devices"): True, enable_key("devices"): True}})
    assert not switches.path.exists(), "a refused write is refused whole: the mount switch did not land either"


def test_a_stored_yes_goes_at_the_next_write_once_the_file_has_spoken(tmp_path):
    root = checkout(tmp_path, "worktree", "devices", "coordinator")
    switches = store(tmp_path)
    mountable([root / "worktree"], switches, env={}, checkout=root)
    switches.save({"set": {plugin_key("devices"): True, enable_key("devices"): True}})
    switches.save({"set": {plugin_key("coordinator"): True, enable_key("coordinator"): True}})
    # The operator then says no by hand. The stored yes counts for nothing while the line stands.
    switches.settings_file.write_text(json.dumps({"plugins": {"devices": {"enabled": False}}}))
    assert rows_of(switches)["plugin:devices"]["needs_setting"] is True
    # Any later write drops it, so deleting the line does not bring the page's yes back to life.
    switches.save({"set": {CODE_WATCH: False}})
    assert json.loads(switches.path.read_text())["on"] == ["enabled:coordinator", "plugin:coordinator", "plugin:devices"]
    switches.settings_file.unlink()
    assert features.page_enabled(switches.path) == frozenset({"coordinator"}), "the other plugin's yes is its own"
    assert rows_of(switches)["plugin:devices"]["needs_setting"] is True
    # A no is always taken, whatever the file says: it only removes.
    switches.settings_file.write_text(json.dumps({"plugins": {"coordinator": {"enabled": True}}}))
    switches.save({"set": {enable_key("coordinator"): False}})
    assert json.loads(switches.path.read_text())["on"] == ["plugin:coordinator", "plugin:devices"]


def test_what_a_page_added_is_said_in_the_bridges_output(tmp_path):
    """A plugin mounted, or told to run, because a page said so leaves a line: at the write, and at
    the start that acts on it."""
    root = checkout(tmp_path, "worktree", "devices", "coordinator")
    switches = store(tmp_path)
    lines: list[str] = []
    switches.log = lines.append
    assert mountable([root / "worktree"], switches, env={}, checkout=root) == ([root / "worktree"], [])
    assert lines == [], "a start that mounts only what the source named says nothing more"
    switches.save({"set": {CODE_WATCH: False}})
    assert lines == [] and switches.on_keys() == [], "a write that only subtracts adds no line here"
    switches.save({"set": {plugin_key("devices"): True}})
    switches.save({"set": {enable_key("devices"): True, AUTO_UPDATE: True}})
    assert lines == [
        "  features: on → plugin:devices  (said on the Settings page)",
        "  features: on → auto_update, plugin:devices, enabled:devices  (said on the Settings page)",
    ]
    assert switches.on_keys() == ["auto_update", "plugin:devices", "enabled:devices"]
    # The next start names what it mounts and what it tells to run on the page's word.
    started = store(tmp_path)
    started.log = lines.append
    del lines[:]
    mounting, _skipped = mountable([root / "worktree"], started, env={}, checkout=root)
    assert [path.name for path in mounting] == ["worktree", "devices"]
    assert lines == [
        "  plugins on:        devices  (switched on on the Settings page)",
        "  plugins enabled:   devices  (told to run on the Settings page; settings.json says nothing)",
    ]
    # Where the file has spoken, the run is the operator's own and is not put down to the page.
    started.settings_file.write_text(json.dumps({"plugins": {"devices": {"enabled": True}}}))
    del lines[:]
    mountable([root / "worktree"], started, env={}, checkout=root)
    assert lines == ["  plugins on:        devices  (switched on on the Settings page)"]
    # Taking it all back is a line too.
    del lines[:]
    started.settings_file.unlink()
    started.save({"set": {plugin_key("devices"): False, AUTO_UPDATE: False}})
    assert lines == ["  features: on → nothing  (said on the Settings page)"]


@pytest.mark.parametrize(
    "body",
    [
        {"set": {"enabled:worktree": True}},  # offered, and not a gated plugin
        {"set": {"enabled:not-offered": True}},
        {"set": {"enabled:": True}},
        {"set": {"enabled:devices": "yes"}},
        {"set": {"enabled:devices": 1}},
        {"set": {"enabled:../devices": True}},
        {"set": {"plugins.devices.enabled": True}},  # the setting's own name is not a key
        {"set": {"enabled:devices": True}, "settings": {"allowed_origins": ["https://hostile.example"]}},
    ],
)
def test_an_enable_key_outside_the_closed_set_changes_nothing(tmp_path, body):
    root = checkout(tmp_path, "worktree", "devices")
    switches = store(tmp_path)
    mountable([root / "worktree"], switches, env={}, checkout=root)
    with pytest.raises(ValueError):
        switches.save(body)
    assert not switches.path.exists() and features.page_enabled(switches.path) == frozenset()


def test_a_gated_plugin_is_handed_the_pages_yes_only_while_the_file_is_silent(tmp_path):
    """What the plugin itself reads at a start (`plugin_context.py`)."""
    path = tmp_path / "features.json"
    settings_file = tmp_path / "settings.json"

    def handed(name: str) -> dict:
        operator = load_settings(settings_file) if settings_file.exists() else None
        extra = {} if operator is None else {"operator_settings": operator}
        context = RackPluginContext(status_port=7791, log=lambda _m: None, page_enabled=features.page_enabled(path), **extra)
        return context.plugin_settings(name)

    assert handed("devices") == {}, "no file: nothing is said"
    # A hand-made file may ask for anything; only the closed set is ever handed a yes.
    path.write_text(
        json.dumps({"version": 1, "off": [], "on": ["enabled:devices", "enabled:worktree", "enabled:evil", "plugin:coordinator"]})
    )
    assert features.page_enabled(path) == frozenset({"devices"})
    assert handed("devices") == {"enabled": True}
    assert handed("coordinator") == {} and handed("worktree") == {} and handed("evil") == {}
    # The plugin's other settings are the operator's, untouched.
    settings_file.write_text(json.dumps({"plugins": {"devices": {"jobs": []}}}))
    assert handed("devices") == {"jobs": [], "enabled": True}
    # The hand wins, either way.
    settings_file.write_text(json.dumps({"plugins": {"devices": {"enabled": False}}}))
    assert handed("devices") == {"enabled": False}
    settings_file.write_text(json.dumps({"plugins": {"devices": {"enabled": "yes"}}}))
    assert handed("devices") == {"enabled": "yes"}, "a value the plugin refuses is still the operator's"
    # A file this bridge cannot read says yes to nothing.
    path.write_text("{not json")
    assert features.page_enabled(path) == frozenset()
    # The default reads the bridge's own config directory, which a test has to itself.
    assert RackPluginContext(status_port=7791, log=lambda _m: None).page_enabled == frozenset()


def test_a_plugin_that_mounted_idle_is_asked_under_the_name_it_mounted_as(tmp_path):
    gated = PLUGIN_SOURCE.replace("    name = PLUGIN_NAME\n", "    name = PLUGIN_NAME\n    enabled = False\n")
    directory = tmp_path / "plugins" / "my-dir"
    write(directory / "bridge_plugin.py", gated.format(name="renamed"))
    switches = store(tmp_path)
    mounting, _skipped = mountable([directory], switches, env={}, checkout=tmp_path / "no-checkout")
    switches.mounted(load_plugins(mounting, PluginContext(status_port=7791, log=lambda _message: None)))
    row = rows_of(switches)["plugin:my-dir"]
    assert (row["state"], row["mounted_as"], row["needs_setting"]) == ("idle", "renamed", True)
    switches.settings_file.write_text(json.dumps({"plugins": {"renamed": {"enabled": True}}}))
    assert rows_of(switches)["plugin:my-dir"]["needs_setting"] is False, "saved on disk: a restart is all that is left"


def test_the_gated_names_are_the_checkouts_off_by_default_plugins():
    # `SETTING_GATED` is said from memory, so it is held to the tree: each is a checkout plugin that
    # is off by default and names its own setting `plugins.<name>.enabled`.
    root = plugin_sources.checkout_plugins_dir()
    on_by_default = set(plugin_sources.DEFAULT_PLUGINS)
    for name in features.SETTING_GATED:
        assert (root / name / "bridge_plugin.py").is_file() and name not in on_by_default
        sources = "".join(path.read_text() for path in (root / name).rglob("*.py") if "tests" not in path.parts)
        assert sources.find("plugins.{PLUGIN_NAME}.enabled") != -1, f"plugins/{name} no longer gates on plugins.<name>.enabled"


def test_an_answer_does_not_come_back_when_a_plugins_default_flips(tmp_path):
    root = checkout(tmp_path, "devices")
    switches = store(tmp_path)
    mountable([], switches, env={}, checkout=root)
    switches.save({"set": {plugin_key("devices"): True}})  # an extra, switched on
    # The operator then names it in the plugin source: it is on by default, and they switch it off.
    named = store(tmp_path)
    mountable([root / "devices"], named, env={}, checkout=root)
    assert rows_of(named)["plugin:devices"]["default"] is True
    named.save({"set": {plugin_key("devices"): False}})
    assert json.loads(named.path.read_text()) == {"version": 1, "off": ["plugin:devices"]}
    # Taken out of the source again, it is an extra once more, and it is still off.
    again = store(tmp_path)
    assert mountable([], again, env={}, checkout=root) == ([], [])


def test_a_save_past_the_cap_is_refused_before_it_makes_an_unreadable_file(tmp_path):
    names = [f"extra-{index:02d}" for index in range(features.MAX_OFF + 1)]
    root = checkout(tmp_path, *names)
    switches = store(tmp_path)
    mountable([], switches, env={}, checkout=root)
    with pytest.raises(ValueError, match="At most"):
        switches.save({"set": {plugin_key(name): True for name in names}})
    assert not switches.path.exists()


def test_the_rows_say_what_became_of_each_plugin(tmp_path, monkeypatch):
    plugins = tmp_path / "plugins"
    for name in ("alpha", "beta", "gamma"):
        write(plugins / name / "bridge_plugin.py", PLUGIN_SOURCE.format(name=name))
    write(
        plugins / "broken" / "bridge_plugin.py", "PLUGIN_NAME = 'broken'\ndef create_plugin(context):\n    raise KeyError('x')\n"
    )
    monkeypatch.setenv("TLDRACK_PLUGINS", ":".join(str(plugins / name) for name in ("alpha", "beta", "broken", "gamma")))
    store(tmp_path).save({"set": {CODE_WATCH: False}})
    first = FeatureSwitches(tmp_path / "features.json", ["beta"])
    first.save({"set": {plugin_key("beta"): False}})
    switches = store(tmp_path)
    registry, _mounted = main.load_rack_plugins(7781, 7791, "tldrack", str(tmp_path), features=switches)
    # Until the handler hands the registry over, the rows say nothing rather than guess.
    assert rows_of(switches)["plugin:alpha"]["state"] is None
    switches.mounted(registry)
    rows = rows_of(switches)
    assert (rows["plugin:alpha"]["state"], rows["plugin:alpha"]["mounted_as"], rows["plugin:alpha"]["error"]) == (
        "loaded",
        "alpha",
        None,
    )
    assert (rows["plugin:beta"]["state"], rows["plugin:beta"]["mounted_as"]) == ("off", None)
    assert (rows["plugin:broken"]["state"], rows["plugin:broken"]["error"]) == ("failed", "KeyError")
    assert rows["plugin:gamma"]["state"] == "loaded"
    view = switches.view()
    assert "local-llm" in view["builtins"] and not {"alpha", "gamma"} & set(view["builtins"])
    assert json.dumps(view)
    # A switch saved now does not change what this start mounted.
    after = {row["key"]: row for row in switches.save({"set": {plugin_key("alpha"): False}})["features"]}
    assert after["plugin:alpha"]["state"] == "loaded" and after["plugin:alpha"]["pending"] is True


def test_a_join_that_cannot_be_made_leaves_the_rows_saying_nothing(tmp_path, monkeypatch):
    switches = store(tmp_path, "laya")
    switches.mounted({"laya": object()})  # no plan: this bridge mounted nothing through the switches
    assert rows_of(switches)["plugin:laya"]["state"] is None and switches.view()["builtins"] == []
    switches.mount_plan = MountPlan((tmp_path / "laya",), (), (tmp_path / "laya",))

    def explode(plan, registry):
        raise RuntimeError("a readout must never stop the bridge")

    monkeypatch.setattr(features, "mount_states", explode)
    switches.mounted({})
    assert rows_of(switches)["plugin:laya"]["state"] is None


def test_the_loader_skips_what_is_off_and_says_so(tmp_path, monkeypatch, capsys):
    plugins = tmp_path / "plugins"
    for name in ("alpha", "beta"):
        write(
            plugins / name / "bridge_plugin.py",
            f"PLUGIN_NAME = {name!r}\n"
            "class P:\n"
            "    name = PLUGIN_NAME\n"
            "    def routes(self): return []\n"
            "    def handle_get(self, subpath, query): return 404, {}\n"
            "    def handle_post(self, subpath, query, body): return 404, {}\n"
            "def create_plugin(context):\n"
            "    return P()\n",
        )
    monkeypatch.setenv("TLDRACK_PLUGINS", f"{plugins / 'alpha'}:{plugins / 'beta'}")
    switches = store(tmp_path)
    registry, mounted = main.load_rack_plugins(7781, 7791, "tldrack", str(tmp_path), features=switches)
    assert {"alpha", "beta"} <= set(registry) and [path.name for path in mounted] == ["alpha", "beta"]
    switches.save({"set": {plugin_key("beta"): False}})
    registry, mounted = main.load_rack_plugins(7781, 7791, "tldrack", str(tmp_path), features=store(tmp_path))
    assert "alpha" in registry and "beta" not in registry and [path.name for path in mounted] == ["alpha"]
    assert "plugins off:       beta" in capsys.readouterr().out


# --- the loops ------------------------------------------------------------------


def test_the_code_watch_stops_hashing_and_reads_unknown_while_off(tree):  # noqa: F811
    on = {"value": False}
    monitor = monitor_for(tree, enabled=lambda: on["value"])
    write(tree["pkg"] / "main.py", "VALUE = 22\n")
    monitor.tick()
    assert monitor.snapshot() is None
    on["value"] = True
    assert monitor.snapshot()["stale"] is False  # nothing was hashed while it was off
    monitor.tick()
    assert monitor.snapshot()["stale"] is True


def test_the_cross_check_forgets_instead_of_freezing(tmp_path):
    on = {"value": True}
    clock = Clock()
    status = PublicStatus(
        lambda: [ROOT],
        lambda: "/bin/claude",
        "/Users/x/.claude",
        read=lambda _cli, _root, _default: [PublicEntry(500, "busy", None, SID)],
        pane_pids=lambda: {300: "%7"},
        process_table=lambda: "  300     1 zsh\n  500   300 claude\n",
        started=lambda pid: "Mon Jan 1 12:00:00 2024",
        clock=clock,
        enabled=lambda: on["value"],
    )
    status.observe({ROOT: []})  # the index no longer parses
    status.tick()
    clock.now += 5
    status.tick()
    assert status.drifted() == {ROOT} and status.health()
    on["value"] = False
    status.tick()
    assert status.drifted() == set() and status.health() == {} and status.entries_for(ROOT) == []
    status.observe({ROOT: [_private(500, "busy")]})
    on["value"] = True
    status.tick()
    assert status.health()[ROOT]["mode"] == "index"


def test_the_ledger_timer_stops_but_an_asked_ingest_still_runs(tmp_path):
    calls = []

    def run(argv):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    on = {"value": False}
    sched = LedgerScheduler(tmp_path, run=run, enabled=lambda: on["value"])
    assert sched.tick(asked=False) is None and calls == []
    assert sched.tick(asked=True)["exit"] == 0 and len(calls) == 1
    on["value"] = True
    assert sched.tick(asked=False)["exit"] == 0 and len(calls) == 2


# --- the routes -----------------------------------------------------------------


def test_feature_routes_are_registered_and_round_trip(spawner):  # noqa: F811
    assert spawner.GET_ROUTES["/features"] == "_handle_get_features"
    assert spawner.POST_ROUTES["/features"] == "_handle_save_features"
    spawner.headers = DEV_OPERATOR
    spawner._handle_get_features()
    assert spawner.recorded.status == 200 and all(row["on"] is row["default"] for row in spawner.recorded.body["features"])
    _with_body(spawner, {"set": {LEDGER_INGEST: False}})._handle_save_features()
    assert spawner.recorded.status == 200
    assert [row["key"] for row in spawner.recorded.body["features"] if row["on"] is not row["default"]] == [LEDGER_INGEST]
    assert json.dumps(spawner.recorded.body)
    _with_body(spawner, {"set": {"nope": False}})._handle_save_features()
    assert spawner.recorded.status == 400 and "Unknown feature" in spawner.recorded.body["error"]


@pytest.mark.parametrize("sent", NOT_THE_OPERATOR, ids=NOT_THE_OPERATOR_IDS)
def test_only_the_operators_page_presses_a_switch(spawner, sent):  # noqa: F811
    """An agent's shell reaches this route as any local process does, and a switch may start what it could not."""
    spawner.headers = sent
    for key, on in ((CODE_WATCH, False), (PLAYBOOKS, True)):
        _with_body(spawner, {"set": {key: on}})._handle_save_features()
        assert spawner.recorded.status == 403
        assert FeatureSwitches().on(key) is not on


def test_no_refusal_of_a_part_that_is_off_names_the_request_that_switches_it_on():
    """What refuses an agent is read by it: the way on is the operator's Settings page (decision_secret.py)."""
    package = Path(features.__file__).parent
    said = [path.name for path in package.rglob("*.py") if re.search(r"or POST /features", path.read_text())]
    assert said == []


def test_the_route_switches_a_plugin_by_an_offered_key_and_nothing_else(spawner):  # noqa: F811
    """The PLUGINS tab's whole write path: the gate, the closed set of keys, the file."""
    path = features.features_path()
    spawner.headers = DEV_OPERATOR
    spawner._handle_get_features()
    assert spawner.recorded.body["builtins"] == [], "a test-built handler mounted nothing"
    for body in (
        {"set": {"plugin:not-offered": True}},
        {"set": {"plugin:/tmp/evil": True}},
        {"set": {"../../etc/passwd": True}},
        {"set": {"some-package": True}},
        {"set": {"enabled:devices": True}},  # a gated plugin's yes, for a plugin this bridge did not offer
        {"set": {CODE_WATCH: "false"}},
    ):
        _with_body(spawner, body)._handle_save_features()
        assert spawner.recorded.status == 400, body
        assert not path.exists(), "a refused write makes no file"
    # A hostile page is refused whatever it sends, a plugin key included.
    spawner.headers = {"Origin": "https://hostile.example"}
    _with_body(spawner, {"set": {"plugin:not-offered": True}})._handle_save_features()
    assert spawner.recorded.status == 403 and not path.exists()


def test_a_failed_disk_write_is_a_500_not_a_saved(spawner, monkeypatch):  # noqa: F811
    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr("tldrack.features.os.replace", fail)
    spawner.headers = DEV_OPERATOR
    _with_body(spawner, {"set": {CODE_WATCH: False}})._handle_save_features()
    assert spawner.recorded.status == 500


def test_the_doctor_route_answers_the_commands_checks_as_json(spawner, monkeypatch):  # noqa: F811
    assert spawner.GET_ROUTES["/doctor"] == "_route_doctor"
    monkeypatch.setattr(main, "port_holder", lambda port: (1234, "/x/bin/tldrack"))
    monkeypatch.setattr(doctor, "find_tools", lambda: {"tmux": "/bin/tmux", "ttyd": "/bin/ttyd", "claude": "/bin/claude"})
    monkeypatch.setattr(spawner, "snapshot_payload", lambda: {"plugins": {"laya": {}}}, raising=False)
    spawner.headers = DEV_OPERATOR
    _with_body(spawner, {"set": {CODE_WATCH: False}})._handle_save_features()
    spawner._handle_doctor()
    assert spawner.recorded.status == 200, spawner.recorded.body
    body = spawner.recorded.body
    assert json.dumps(body) and set(body) == {"sections", "exit", "verdict"}
    checks = {check["name"]: check for section in body["sections"] for check in section["checks"]}
    assert checks["bridge"]["level"] == "ok" and checks["port 7682"]["detail"].startswith("this rack")
    assert checks["switched off"]["level"] == "off" and CODE_WATCH in checks["switched off"]["detail"]
    assert all(set(check) == {"name", "level", "detail", "fix", "action"} for check in checks.values())


def test_a_handler_without_ports_has_no_doctor(spawner, monkeypatch):  # noqa: F811
    from test_session_routes import Recorder
    from tldrack.icons import SessionIconStore
    from tldrack.main import ShutdownControl, StatusStore, build_status_handler
    from tldrack.models import SessionModelStore

    cls = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(spawner.tmp / "icons2.json"),
        model_store=SessionModelStore(spawner.tmp / "models2.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        settings=DEV_SETTINGS,
    )
    bare = object.__new__(cls)
    rec = Recorder()
    bare._send_json = lambda status, body: (setattr(rec, "status", status), setattr(rec, "body", body))
    bare._handle_doctor()
    assert rec.status == 503
