"""The list of settings (settings_catalogue.py): what an entry may be, what a plugin and a browser may add, and the marks."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from settings_fakes import Shelf
from tldrack.auto_reviews import AutoReviewStore
from tldrack.features import ACTS, PLUGIN_NOTES, SENDS, SPENDS, FeatureSwitches, enable_key
from tldrack.rack_db import RackDb
from tldrack.settings_catalogue import (
    REPORT_BROWSERS_MAX,
    REPORT_SECONDS,
    SETTING_KEY_RE,
    SETTING_MARKS,
    SETTING_TABS,
    SETTING_TEXT_MAX,
    SETTING_TITLE_MAX,
    BrowserReports,
    SettingOffers,
    auto_review_limit_settings,
    feature_settings,
    in_tab_order,
    plain_line,
    unknown_key_among,
)

GOOD = {"key": "lamp", "title": "Lamp", "tab": "votes", "kind": "switch", "value": False, "default": False, "does": "Lights."}


def offered(*rows: dict) -> tuple[list, list[str]]:
    log: list[str] = []
    offers = SettingOffers(log.append)
    offers.offer("shelf", lambda: [{"apply": lambda _value, _headers: None, **row} for row in rows])
    return offers.entries(), log


def test_the_marks_are_the_wires():
    assert (SPENDS, SENDS, ACTS) == SETTING_MARKS


def test_every_feature_and_plugin_switch_is_an_entry_in_its_owners_words(tmp_path):
    switches = FeatureSwitches(tmp_path / "features.json")
    switches.offer_plugins(["worktree", "laya"], ["coordinator", "devices", "somebody-elses"])
    entries = {entry.key: entry for entry in feature_settings(switches, switches.save)}
    assert set(entries) == {feature.key for feature in switches.known()} | {enable_key("coordinator"), enable_key("devices")}
    for feature in switches.known():
        entry = entries[feature.key]
        assert (entry.title, entry.cost, entry.default) == (feature.title, feature.cost, feature.default)
        assert feature.does in entry.does and feature.without in entry.does
    for entry in entries.values():
        assert SETTING_KEY_RE.fullmatch(entry.key) and entry.tab in SETTING_TABS
        assert len(entry.does) <= SETTING_TEXT_MAX and len(entry.title) <= SETTING_TITLE_MAX
    assert entries["plugin:somebody-elses"].marks == SETTING_MARKS, "nobody knows what it does, so every mark"
    assert entries["auto_pr"].marks == SETTING_MARKS and entries["auto_cleanup"].marks == (ACTS,)
    assert entries["plugin:coordinator"].marks == entries[enable_key("coordinator")].marks == (SPENDS, SENDS)
    assert "coordinator" in PLUGIN_NOTES


def test_a_gated_plugins_second_yes_is_set_and_waits_for_a_restart(tmp_path):
    switches = FeatureSwitches(tmp_path / "features.json")
    switches.offer_plugins([], ["devices"])

    def entry():
        return {entry.key: entry for entry in feature_settings(switches, switches.save)}[enable_key("devices")]

    assert (entry().value, entry().pending, entry().read_only) == (False, False, None)
    entry().apply(True, {})
    assert (entry().value, entry().pending) == (True, True)
    (tmp_path / "settings.json").write_text('{"plugins": {"devices": {"enabled": false}}}')
    assert entry().value is False and "that file wins" in entry().read_only
    (tmp_path / "settings.json").write_text("{")
    assert "does not read" in entry().read_only


def test_a_plugins_entries_carry_its_name_and_a_bad_one_is_left_out():
    entries, log = offered(GOOD, {**GOOD, "key": "two", "tab": "nowhere"}, {**GOOD, "key": "three", "value": 3})
    assert [entry.key for entry in entries] == ["shelf.lamp"]
    assert len(log) == 1 and "shelf" in log[0], "said once"


@pytest.mark.parametrize(
    "more",
    [
        {"key": "a b"},
        {"title": "x" * (SETTING_TITLE_MAX + 1)},
        {"does": "two\nlines"},
        {"kind": "slider"},
        {"marks": "acts"},
        {"applies": "soon"},
        {"kind": "number", "value": 1, "default": 1},
        {"kind": "number", "value": 9, "default": 1, "min": 1, "max": 5},
        {"kind": "choice", "value": "a", "default": "a"},
        {"kind": "choice", "value": "a", "default": "a", "choices": [{"value": "b", "label": "b"}]},
        {"apply": None},
        {"surprise": 1},
    ],
)
def test_an_entry_that_does_not_hold_up_is_not_listed(more):
    entries, log = offered({**GOOD, **more})
    assert entries == [] and len(log) == 1


def test_a_plugin_that_fails_costs_only_its_own():
    log: list[str] = []
    offers = SettingOffers(log.append)

    def broken():
        raise RuntimeError("private words")

    offers.offer("broken", broken)
    offers.offer("shelf", lambda: [{**GOOD, "apply": lambda _value, _headers: None}])
    assert [entry.key for entry in offers.entries()] == ["shelf.lamp"]
    assert "RuntimeError" in log[0] and "private words" not in log[0]


def test_only_the_last_browsers_are_kept_and_not_for_ever():
    now = [1000.0]
    reports = BrowserReports(lambda: now[0])
    for number in range(REPORT_BROWSERS_MAX + 2):
        reports.take({"client": f"tab-{number}", "device": "Chrome", "settings": []})
    assert len(reports.all()) == REPORT_BROWSERS_MAX and reports.of("tab-0") is None
    assert reports.all()[0].client == f"tab-{REPORT_BROWSERS_MAX + 1}"
    now[0] += REPORT_SECONDS
    assert reports.all() == [] and reports.entries() == []


def test_the_list_is_by_tab_and_the_first_of_two_with_one_key_stands():
    shelf = Shelf()
    entries = in_tab_order([*shelf.entries(), *Shelf().entries()])
    assert [entry.key for entry in entries] == ["folder.1", "colour", "lamp", "wait_hours", "plugin:loader"]


def test_a_typo_names_the_nearest_key_and_never_breaks_the_line():
    titles = {"profile.a.effort": "A: effort of new sessions", "auto_cleanup": "Automatic cleanup"}
    assert unknown_key_among("auto-cleanup", titles).endswith("did you mean auto_cleanup?")
    assert unknown_key_among("efort", titles).endswith("did you mean profile.a.effort?")
    assert "\n" not in unknown_key_among("x\ny", titles)


def test_a_plain_line_has_nothing_that_is_not_drawn():
    assert plain_line("a\u200b\u202eb\x00\x1b[1m\tc\u2029d", 40) == "ab[1m c d"
    assert plain_line("abcdef", 4) == "abc…"


def test_fewer_automatic_reviews_cost_nothing_and_more_do(tmp_path):
    store = AutoReviewStore(RackDb(tmp_path / "rack.sqlite"))
    (entry,) = auto_review_limit_settings(SimpleNamespace(store=store, set_limit=store.set_limit))
    assert (entry.value, entry.default, entry.minimum, entry.maximum) == (40, 40, 1, 200)
    assert entry.marks_for(39) == () and set(entry.marks_for(41)) == {"spends", "sends"}
    entry.apply(25, {})
    assert store.limit() == 25
