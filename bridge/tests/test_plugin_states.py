"""plugin_states.py: what became of each plugin directory at a start.

The plugins are real directories and the loader is the core's own, because the join this module
makes is with the list that loader writes: a fake of it would test the fake.
"""

from pathlib import Path

from voidcraft_world_bridge.plugins import PluginContext, load_plugins

from tldrack import plugin_sources, plugin_states
from tldrack.plugin_states import FAILED, IDLE, LOADED, OFF, SKIPPED, MountPlan, PluginState, builtin_names, mount_states
from test_freshness import write

GOOD = (
    "PLUGIN_NAME = {name!r}\n"
    "class P:\n"
    "    name = PLUGIN_NAME\n"
    "    def routes(self): return []\n"
    "    def handle_get(self, subpath, query): return 404, {{}}\n"
    "    def handle_post(self, subpath, query, body): return 404, {{}}\n"
    "def create_plugin(context):\n"
    "    return P()\n"
)
BROKEN = "PLUGIN_NAME = 'broken'\ndef create_plugin(context):\n    raise RuntimeError('no model on this machine')\n"
#: A plugin that mounts and does nothing until its own setting is true: it says so with `enabled`.
GATED = GOOD.replace("    name = PLUGIN_NAME\n", "    name = PLUGIN_NAME\n    enabled = {enabled}\n")


class BuiltIn:
    name = "local-llm"

    def routes(self):
        return []


def plugin(root: Path, directory: str, name: str | None = None, body: str = GOOD, enabled: object = None) -> Path:
    write(root / directory / "bridge_plugin.py", body.format(name=name or directory, enabled=enabled))
    return root / directory


def load(dirs: list[Path], preloaded: dict | None = None):
    return load_plugins(dirs, PluginContext(status_port=7791, log=lambda _message: None), preloaded=preloaded)


def plan_of(offered: list[Path], mounting: list[Path], extras: tuple[Path, ...] = ()) -> MountPlan:
    return MountPlan(tuple(offered), tuple(extras), tuple(mounting))


def test_a_directory_that_was_not_handed_over_is_off(tmp_path):
    alpha, beta, extra = plugin(tmp_path, "alpha"), plugin(tmp_path, "beta"), plugin(tmp_path, "extra")
    plan = plan_of([alpha, beta], [alpha], extras=(extra,))
    states = mount_states(plan, load([alpha]))
    assert states == {"alpha": PluginState(LOADED, mounted_as="alpha"), "beta": PluginState(OFF), "extra": PluginState(OFF)}
    assert list(states) == ["alpha", "beta", "extra"], "the source's order, then the extras"


def test_a_loaded_plugin_says_the_name_it_mounted_under(tmp_path):
    # The directory names the switch; the module's PLUGIN_NAME names the mount. They may differ.
    directory = plugin(tmp_path, "my-dir", name="renamed")
    registry = load([directory])
    assert "renamed" in registry
    assert mount_states(plan_of([directory], [directory]), registry) == {"my-dir": PluginState(LOADED, mounted_as="renamed")}


def test_a_mounted_plugin_that_its_own_setting_keeps_off_is_idle_not_loaded(tmp_path):
    gated = plugin(tmp_path, "gated", name="devices-like", body=GATED, enabled=False)
    opened = plugin(tmp_path, "opened", body=GATED, enabled=True)
    odd = plugin(tmp_path, "odd", body=GATED, enabled="'no'")  # not a boolean False: simply loaded
    dirs = [gated, opened, odd]
    registry = load(dirs)
    plan = plan_of(dirs, dirs)
    assert mount_states(plan, registry) == {
        "gated": PluginState(IDLE, mounted_as="devices-like"),  # the name its settings object is under
        "opened": PluginState(LOADED, mounted_as="opened"),
        "odd": PluginState(LOADED, mounted_as="odd"),
    }
    # Idle is still mounted: it is not a built-in, and a core without the list says the same.
    assert builtin_names(plan, registry) == []
    assert mount_states(plan, dict(registry))["gated"] == PluginState(IDLE, mounted_as="devices-like")


def test_the_checkouts_gated_plugins_still_say_enabled():
    """The idle mark reads a plugin's `enabled`. The two plugins of this checkout that keep such a
    setting are not imported here (a bridge test loads no real plugin), so their source is held to
    the name: a rename there would turn their rows into a `loaded` that answers nothing."""
    root = plugin_sources.checkout_plugins_dir()
    setting = "plugins.{PLUGIN_NAME}.enabled"  # as each plugin spells its own hint: the page builds the same key
    for name, attribute, hint in (
        ("coordinator", ("coordinator/plugin.py", "self.enabled = "), "coordinator/plugin.py"),
        ("devices", ("devices_plugin/plugin.py", "def enabled(self) -> bool:"), "devices_plugin/settings.py"),
    ):
        module, anchor = attribute
        assert (root / name / module).read_text().find(anchor) != -1, f"plugins/{name}/{module} no longer defines `enabled`"
        assert (root / name / hint).read_text().find(setting) != -1, (
            f"plugins/{name}: the setting is no longer plugins.<name>.enabled"
        )


def test_an_enabled_that_raises_is_not_believed_either_way(tmp_path):
    good = plugin(tmp_path, "good")
    registry = load([good])

    class Raises:
        name = "good"

        @property
        def enabled(self):
            raise RuntimeError("settings not read yet")

    registry["good"] = Raises()
    assert mount_states(plan_of([good], [good]), registry) == {"good": PluginState(LOADED, mounted_as="good")}


def test_a_plugin_that_failed_says_the_exception_class_and_nothing_longer(tmp_path):
    good, broken = plugin(tmp_path, "good"), plugin(tmp_path, "broken", body=BROKEN)
    missing = tmp_path / "no-entry-module"
    missing.mkdir()
    dirs = [broken, good, missing]
    states = mount_states(plan_of(dirs, dirs), load(dirs))
    assert states["broken"] == PluginState(FAILED, error="RuntimeError")
    assert states["no-entry-module"] == PluginState(FAILED, error="FileNotFoundError")
    assert states["good"].state == LOADED
    # The exception's own words stay in the bridge's log: they may name a path.
    assert "no model" not in repr(states)


def test_a_second_directory_under_a_taken_name_is_skipped_and_says_which(tmp_path):
    first, second = plugin(tmp_path, "first", name="same"), plugin(tmp_path, "second", name="same")
    dirs = [first, second]
    states = mount_states(plan_of(dirs, dirs), load(dirs))
    assert states == {"first": PluginState(LOADED, mounted_as="same"), "second": PluginState(SKIPPED, error="same")}


def test_a_directory_listed_twice_is_still_the_plugin_that_mounted(tmp_path):
    # A plugin list that names one directory twice: the loader mounts it once and skips the repeat.
    alpha, beta = plugin(tmp_path, "alpha"), plugin(tmp_path, "beta")
    dirs = [alpha, beta, alpha]
    registry = load(dirs)
    assert [entry["state"] for entry in registry.diagnostics] == ["loaded", "loaded", "skipped"]
    plan = plan_of(dirs, dirs)
    assert mount_states(plan, registry) == {
        "alpha": PluginState(LOADED, mounted_as="alpha"),  # not `skipped`: the repeat says nothing new
        "beta": PluginState(LOADED, mounted_as="beta"),
    }
    assert builtin_names(plan, registry) == [], "a mounted directory is never listed again as a built-in"
    # The same for one that failed both times: the first failure is the row's.
    broken = plugin(tmp_path, "broken", body=BROKEN)
    twice = [broken, broken]
    assert mount_states(plan_of(twice, twice), load(twice)) == {"broken": PluginState(FAILED, error="RuntimeError")}


def test_a_built_in_is_a_name_no_directory_accounts_for(tmp_path):
    alpha, shadow = plugin(tmp_path, "alpha"), plugin(tmp_path, "shadow", name="local-llm")
    dirs = [alpha, shadow]
    registry = load(dirs, preloaded={"local-llm": BuiltIn()})
    plan = plan_of(dirs, dirs)
    assert builtin_names(plan, registry) == ["local-llm"]
    # A directory that asked for the built-in's name lost it, and is not the built-in.
    assert mount_states(plan, registry)["shadow"] == PluginState(SKIPPED, error="local-llm")
    assert builtin_names(plan_of([], []), {}) == []


def test_a_core_without_the_list_falls_back_to_the_registry(tmp_path):
    good, broken, off = plugin(tmp_path, "good"), plugin(tmp_path, "broken", body=BROKEN), plugin(tmp_path, "off")
    dirs = [good, broken]
    registry = dict(load(dirs))  # a plain mapping: what a 0.1.4 core hands back
    assert not hasattr(registry, "diagnostics")
    plan = plan_of([good, broken, off], dirs)
    assert mount_states(plan, registry) == {
        "good": PluginState(LOADED, mounted_as="good"),
        "broken": PluginState(FAILED),  # failed, and nothing trustworthy to say why
        "off": PluginState(OFF),
    }
    assert builtin_names(plan, {**registry, "local-llm": BuiltIn()}) == ["local-llm"]


def test_a_list_that_does_not_line_up_is_not_believed(tmp_path):
    good, broken = plugin(tmp_path, "good"), plugin(tmp_path, "broken", body=BROKEN)
    dirs = [good, broken]
    plan = plan_of(dirs, dirs)
    expected = {"good": PluginState(LOADED, mounted_as="good"), "broken": PluginState(FAILED)}

    short = load(dirs)
    short.diagnostics.pop()  # another length
    assert mount_states(plan, short) == expected

    swapped = load(dirs)
    swapped.diagnostics.reverse()  # the right length, the wrong directories
    assert mount_states(plan, swapped) == expected

    renamed = load(dirs)
    renamed.diagnostics[0] = {"plugin": "somebody-else", "state": "loaded"}
    assert mount_states(plan, renamed) == expected

    odd = load(dirs)
    odd.diagnostics[1] = {"entry": "broken", "state": "a state from a newer core"}
    assert mount_states(plan, odd) == expected

    garbage = load(dirs)
    garbage.diagnostics[0] = "loaded"
    assert mount_states(plan, garbage) == expected


def test_a_loaded_entry_whose_plugin_is_not_in_the_registry_is_not_believed(tmp_path):
    good = plugin(tmp_path, "good")
    registry = load([good])
    del registry["good"]
    assert mount_states(plan_of([good], [good]), registry) == {"good": PluginState(FAILED)}


def test_a_long_error_is_cut(tmp_path):
    broken = plugin(tmp_path, "broken", body=BROKEN)
    registry = load([broken])
    registry.diagnostics[0]["error"] = "E" * 500
    error = mount_states(plan_of([broken], [broken]), registry)["broken"].error
    assert error == "E" * plugin_states.ERROR_CHARS


def test_two_directories_of_one_name_share_the_first_ones_state(tmp_path):
    first, second = plugin(tmp_path / "a", "twin", name="one"), plugin(tmp_path / "b", "twin", name="two")
    dirs = [first, second]
    registry = load(dirs)
    plan = plan_of(dirs, dirs)
    assert mount_states(plan, registry) == {"twin": PluginState(LOADED, mounted_as="one")}
    assert builtin_names(plan, registry) == [], "the second twin is loaded too, so it is nobody's built-in"
