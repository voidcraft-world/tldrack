"""Which plugins a bridge mounts: the env var, then an existing plugins.json, then the checkout's defaults."""

import json
import subprocess
import sys
from pathlib import Path

from click.testing import CliRunner

import tldrack.main as main
from tldrack import doctor, plugin_sources
from tldrack.plugin_sources import DEFAULT_PLUGINS, PLUGINS_ENV, checkout_extras, resolve_plugin_source

#: plugins/README.md's off-by-default plugins.
OFF_BY_DEFAULT = {"coordinator", "devices"}


def fake_checkout(root, names):
    for name in names:
        (root / name).mkdir(parents=True)
        (root / name / "bridge_plugin.py").write_text("PLUGIN_NAME = 'x'\n")
    return root


def test_every_default_plugin_is_in_the_checkout():
    """The list and the tree cannot drift: each default has an entry module under plugins/."""
    root = plugin_sources.checkout_plugins_dir()
    missing = [name for name in DEFAULT_PLUGINS if not (root / name / "bridge_plugin.py").is_file()]
    assert not missing, f"DEFAULT_PLUGINS names plugins the checkout lacks: {missing}"
    assert not OFF_BY_DEFAULT & set(DEFAULT_PLUGINS)
    shipped = {path.parent.name for path in root.glob("*/bridge_plugin.py")}
    assert shipped - set(DEFAULT_PLUGINS) == OFF_BY_DEFAULT, "a new plugin needs a default: add it or list it off"


def test_nothing_configured_mounts_the_checkout_defaults(tmp_path):
    root = fake_checkout(tmp_path / "plugins", ["laya", "worktree", "coordinator"])
    source = resolve_plugin_source({}, tmp_path / "plugins.json", checkout=root)
    assert source.kind == plugin_sources.DEFAULTS
    assert source.dirs == [root / "worktree", root / "laya"], "defaults only, in DEFAULT_PLUGINS order"
    assert "checkout defaults" in source.describe()


def test_no_checkout_mounts_none(tmp_path):
    source = resolve_plugin_source({}, tmp_path / "plugins.json", checkout=tmp_path / "missing")
    assert source.kind == plugin_sources.NONE and source.dirs == []


def test_an_existing_plugins_json_wins_even_when_empty(tmp_path):
    root = fake_checkout(tmp_path / "plugins", DEFAULT_PLUGINS)
    config = tmp_path / "plugins.json"
    config.write_text(json.dumps({"version": 1, "plugins": []}))
    source = resolve_plugin_source({}, config, checkout=root)
    assert source.kind == plugin_sources.FILE and source.dirs == []
    config.write_text("{not json")
    assert resolve_plugin_source({}, config, checkout=root).dirs == [], "a corrupt file is still the operator's"
    config.write_text(json.dumps({"plugins": [str(tmp_path / "mine")]}))
    assert resolve_plugin_source({}, config, checkout=root).dirs == [tmp_path / "mine"]


def test_the_env_var_wins_over_everything(tmp_path):
    config = tmp_path / "plugins.json"
    config.write_text(json.dumps({"plugins": [str(tmp_path / "file")]}))
    source = resolve_plugin_source(
        {PLUGINS_ENV: f"{tmp_path / 'a'}:{tmp_path / 'b'}"}, config, checkout=fake_checkout(tmp_path / "plugins", ["laya"])
    )
    assert source.kind == plugin_sources.ENV and source.dirs == [tmp_path / "a", tmp_path / "b"]
    assert source.describe() == f"env {PLUGINS_ENV}"


# --- extras: the checkout's plugins the source did not name ---------------------


def test_a_fresh_clone_offers_the_plugins_that_are_off_by_default(tmp_path):
    """The real tree: the defaults mount, and exactly the off-by-default ones are extras."""
    root = plugin_sources.checkout_plugins_dir()
    no_file = tmp_path / "plugins.json"
    source = resolve_plugin_source({}, no_file, checkout=root)
    assert {path.name for path in checkout_extras(source.dirs, {}, no_file)} == OFF_BY_DEFAULT


def test_an_extra_is_a_checkout_plugin_the_source_did_not_name(tmp_path):
    root = fake_checkout(tmp_path / "plugins", ["worktree", "laya", "devices", "coordinator"])
    (root / "notes").mkdir()  # no entry module: not a plugin
    (root / "README.md").write_text("not a directory\n")
    fake_checkout(root, ["Not A Plugin"])  # an entry module under a name no plugin could have
    no_file = tmp_path / "plugins.json"
    named = [root / "worktree", root / "laya"]
    assert checkout_extras(named, {}, no_file, root) == [root / "coordinator", root / "devices"], "sorted by name"
    assert checkout_extras([], {}, no_file, root) == [root / "coordinator", root / "devices", root / "laya", root / "worktree"]


def test_a_directory_the_source_named_is_never_an_extra(tmp_path):
    root = fake_checkout(tmp_path / "plugins", ["devices", "laya"])
    no_file = tmp_path / "plugins.json"
    mine = fake_checkout(tmp_path / "mine", ["laya"]) / "laya"  # the operator's own plugin of the same name
    assert checkout_extras([mine], {}, no_file, root) == [root / "devices"], "one name is one switch: the source's"
    link = tmp_path / "link-to-devices"
    link.symlink_to(root / "devices", target_is_directory=True)
    assert checkout_extras([link], {}, no_file, root) == [root / "laya"], "the same directory under another name is still named"


def test_a_plugin_list_of_the_operators_still_offers_what_it_leaves_out(tmp_path):
    """A `plugins.json` that reads as a plugin list names what mounts; every checkout plugin it
    leaves out is still found, so its first switch-on is a press and not an edit of that file."""
    root = fake_checkout(tmp_path / "plugins", ["worktree", "laya", "devices"])
    mine = fake_checkout(tmp_path / "mine", ["my-plugin"]) / "my-plugin"
    written = tmp_path / "config" / "plugins.json"
    written.parent.mkdir()
    for named, extras in (
        ([mine, root / "laya"], ["devices", "worktree"]),
        ([mine], ["devices", "laya", "worktree"]),
        ([], ["devices", "laya", "worktree"]),  # an empty list mounts nothing, and offers everything found
    ):
        written.write_text(json.dumps({"version": 1, "plugins": [str(path) for path in named]}))
        before = written.read_bytes()
        assert not plugin_sources.exact_list({}, written)
        assert [path.name for path in checkout_extras(named, {}, written, root)] == extras
        assert written.read_bytes() == before, "finding extras never writes the operator's list"
    # Only the checkout's own `plugins/` is walked: a plugin beside one the operator named is not found.
    fake_checkout(tmp_path / "mine", ["a-neighbour"])
    written.write_text(json.dumps({"version": 1, "plugins": [str(mine)]}))
    assert "a-neighbour" not in {path.name for path in checkout_extras([mine], {}, written, root)}
    # `"exact": false` is the same as leaving the key out.
    written.write_text(json.dumps({"version": 1, "exact": False, "plugins": []}))
    assert not plugin_sources.exact_list({}, written)


def test_an_exact_list_and_a_wheel_have_no_extras(tmp_path):
    root = fake_checkout(tmp_path / "plugins", ["devices"])
    no_file = tmp_path / "plugins.json"
    # The variable pins one launch.
    assert checkout_extras([], {PLUGINS_ENV: str(tmp_path / "only-this")}, no_file, root) == []
    assert checkout_extras([], {PLUGINS_ENV: ""}, no_file, root) == [root / "devices"], "an empty variable is no variable"
    assert checkout_extras([], {}, no_file, tmp_path / "no-checkout-here") == []
    assert not plugin_sources.exact_list({}, no_file)
    assert not plugin_sources.exact_list({PLUGINS_ENV: ""}, no_file), "an empty variable is no variable"
    assert plugin_sources.exact_list({PLUGINS_ENV: "/x"}, no_file)
    # A file that says so, and a file nobody can read as a plugin list: what the operator meant is
    # unknown, so nothing is added to it.
    written = tmp_path / "config" / "plugins.json"
    written.parent.mkdir()
    for body in (
        '{"version": 1, "exact": true, "plugins": []}',
        '{"version": 1, "exact": true, "plugins": ["/somewhere/else"]}',
        '{"version": 1, "exact": "yes", "plugins": []}',
        '{"version": 1, "exact": 0, "plugins": []}',
        '{"version": 1, "exact": null, "plugins": []}',
        '{"version": 1}',
        '{"version": 1, "plugins": "/somewhere/else"}',
        '["/somewhere/else"]',
        "{not json",
        "",
    ):
        written.write_text(body)
        assert plugin_sources.exact_list({}, written), body
        assert checkout_extras([], {}, written, root) == [], body
    # A file that is there and cannot be opened is exact too.
    written.unlink()
    written.mkdir()
    assert plugin_sources.exact_list({}, written)


def test_the_sealed_dev_racks_own_list_is_exact():
    """`scripts/dev_rack.py` seals by a `plugins.json` marked exact, never by the variable. This
    holds the two files together: the day the sealed rack stops marking its list, its seal against
    a page mounting phone-link is gone, and this is where it shows."""
    script = (Path(plugin_sources.__file__).resolve().parents[2] / "scripts" / "dev_rack.py").read_text()
    anchor = f'"plugins.json": {{"version": 1, "{plugin_sources.EXACT_KEY}": True, "plugins":'
    assert script.find(anchor) != -1, "the sealed rack no longer writes a plugins.json marked exact"
    assert script.find(PLUGINS_ENV) == -1, "the sealed rack now sets the variable too: say so in plugin_sources.py"


def test_doctor_says_where_the_list_came_from():
    base = dict(tools={}, paths={}, settings={}, ports={}, status_port=7682, ui_dist=None)
    running = doctor.Facts(**base, snapshot={"plugins": {"laya": {}}}, plugin_source="checkout defaults (/x)")
    assert doctor.plugins_check(running).detail == "laya  (from checkout defaults (/x))"
    down = doctor.Facts(**base, snapshot=None, plugin_source="plugins.json (/c)")
    assert doctor.plugins_check(down).detail.endswith("(from plugins.json (/c))")


def test_laya_passes_every_word_through(monkeypatch, tmp_path):
    cli = tmp_path / "laya" / "cli.py"
    cli.parent.mkdir()
    cli.write_text("import sys\nprint(' '.join(sys.argv[1:]))\nraise SystemExit(3)\n")
    monkeypatch.setattr(plugin_sources, "checkout_plugins_dir", lambda: tmp_path)
    calls = []
    real_run = subprocess.run

    def run(argv, **kwargs):
        calls.append(argv)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(main.subprocess, "run", run)
    result = CliRunner().invoke(main.main, ["laya", "install", "--status-port", "7791", "--help"])
    assert result.exit_code == 3
    assert calls == [[sys.executable, str(cli), "install", "--status-port", "7791", "--help"]]


def test_laya_without_a_checkout_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(plugin_sources, "checkout_plugins_dir", lambda: tmp_path)
    result = CliRunner().invoke(main.main, ["laya", "status"])
    assert result.exit_code == 1 and "runs from a checkout" in result.output
