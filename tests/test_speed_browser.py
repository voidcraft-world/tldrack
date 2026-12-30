"""scripts/speed_browser.py: what the `browser` case declares, and how it reads its driver. No browser and no rack is started here:
the driver is a few lines of Python. The way a wait is timed is held by `ui/tests/e2e/typing.e2e.ts` and `page-loads.e2e.ts`."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import speed_browser
import speed_cases
from speed_cases import CaseError

ROOT = Path(__file__).resolve().parents[1]
DRIVER = speed_browser.DRIVER.read_text(encoding="utf-8")
READER = (ROOT / "ui/tests/e2e/speed-trace.ts").read_text(encoding="utf-8")


def quoted(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"'([^']+)'", text))


def one(pattern: str, text: str) -> str:
    found = re.findall(pattern, text, re.DOTALL)
    assert len(found) == 1, f"{pattern}: {len(found)} times"
    return found[0]


def driver(tmp_path: Path, body: str) -> list[str]:
    path = tmp_path / "driver.py"
    path.write_text(f"import json, sys, time\ndef say(**found): print(json.dumps(found), flush=True)\n{body}\n", encoding="utf-8")
    return [sys.executable, str(path)]


# -- what the case declares --------------------------------------------------------


def test_the_registry_finds_the_case_and_it_covers_every_journey_in_every_layout():
    case = speed_browser.CASE
    assert speed_cases.REGISTRY["browser"][0] == "speed_browser"
    named = {metric.name: metric for metric in case.metrics}
    for journey in (
        "load_cold",
        "load_warm",
        "cards_row",
        "plans_card",
        "plans_list",
        "plans_body",
        "lead_card",
        "typing_echo",
        "scroll_gap",
        "tabs_gap",
    ):
        for layout in speed_browser.LAYOUTS:
            assert named[f"{journey}_{layout}"].primary, f"a run without {journey} in {layout} would pass as whole"
    assert [name for name in named if name.startswith("tabs_board_gap")] == ["tabs_board_gap_pair_3d", "tabs_board_gap_pair_flat"]


def test_no_number_of_a_traced_pass_is_one_that_a_comparison_rests_on():
    traced = [metric for metric in speed_browser.CASE.metrics if metric.name.startswith(("traced_", "part_"))]
    assert traced and not any(metric.primary for metric in traced)


def test_the_driver_and_the_case_name_the_same_metrics_and_parts():
    assert quoted(one(r"const TRACED = new Set\(\[(.*?)\]\)", DRIVER)) == speed_browser.TRACED
    assert quoted(one(r"export const PARTS = \[(.*?)\]", READER)) == speed_browser.PARTS
    assert (
        tuple(re.findall(r"^    (\w+): \[", one(r"const PART_OF[^{]*\{(.*?)\n\};", DRIVER), re.MULTILINE))
        == speed_browser.WORKLOADS
    )
    sampled = set(re.findall(r"this\.sample\('(\w+)'", DRIVER))
    declared = {
        name
        for measures in ("MEASURES", "BOARD_MEASURES", "SCENE_MEASURES", "OPENED_MEASURES")
        for name in getattr(speed_browser, measures)
    }
    assert sampled <= declared
    # The rest go by a variable: a load's two names, the two scrolls, and the watched tabs.
    for name in declared - sampled:
        stem = name.replace("tabs_board", "tabs")
        assert f"'{name}'" in DRIVER or f"`${{metric}}_{stem.removeprefix('tabs_')}`" in DRIVER, name


def test_the_counts_are_the_drivers_and_a_run_has_a_tail_to_read():
    declared = re.findall(r"^    (\w+): number;", one(r"interface Counts \{(.*?)\n\}", DRIVER), re.MULTILINE)
    assert sorted(declared) == sorted(speed_browser.COUNTS) == sorted(speed_browser.TRACED_COUNTS)
    assert min(speed_browser.COUNTS[name] for name in ("presses", "keys", "turns")) >= speed_cases.P95_SAMPLES_MIN


def test_both_states_of_the_scene_are_stated_and_looked_for_in_the_page():
    assert "JSON.stringify({ office: scene === '3d' })" in DRIVER
    assert DRIVER.count("newContext(") == 1, "a context that leaves the 3D view to a default"
    run = one(r"    async run\(\): Promise<void> \{(.*?)\n    \}\n", DRIVER)
    assert run.index("check_scene(") < run.index("for (const [name, part] of parts)") < run.rindex("check_scene(")


# -- its driver ----------------------------------------------------------------------


def test_each_line_is_a_finding_and_an_end_that_says_done_is_the_only_good_one(tmp_path):
    argv = driver(tmp_path, "say(kind='sample', metric='a', value=1.5)\nsay(kind='done')")
    assert list(speed_browser.findings(argv)) == [{"kind": "sample", "metric": "a", "value": 1.5}, {"kind": "done"}]


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ("say(kind='count', counter='a', n=1)", "ended early (exit 0)"),
        ("say(kind='done'); sys.exit(3)", "ended early (exit 3)"),
        (
            "sys.stderr.write('x.ts:3\\n    throw new Error(what);\\n\\nError: no Chrome here\\n    at launch\\n'); sys.exit(1)",
            "(exit 1): Error: no Chrome here",
        ),
        ("print('not json', flush=True)", "what is no finding: not json"),
        ("print('[1]', flush=True)", "what is no finding"),
    ],
)
def test_an_end_that_is_not_whole_fails_the_run_and_says_why(tmp_path, body, said):
    with pytest.raises(CaseError, match=re.escape(said)):
        list(speed_browser.findings(driver(tmp_path, body)))


def test_a_silent_driver_is_stopped_and_the_wait_for_a_browser_has_a_limit_of_its_own(tmp_path):
    marker = tmp_path / "outlived"
    body = f"time.sleep(0.5); say(kind='up')\ntime.sleep(4); open({str(marker)!r}, 'w')"
    seen = []
    with pytest.raises(CaseError, match="said nothing"):
        for found in speed_browser.findings(driver(tmp_path, body), quiet_seconds=0.3, start_seconds=20):
            seen.append(found["kind"])
    assert seen == ["up"], "the first line had the longer limit"
    assert not marker.exists()


def test_a_driver_that_is_left_early_does_not_outlive_its_reader(tmp_path, monkeypatch):
    started: list[Any] = []
    real = subprocess.Popen
    monkeypatch.setattr(speed_browser.subprocess, "Popen", lambda *a, **k: started.append(real(*a, **k)) or started[-1])
    reading = speed_browser.findings(driver(tmp_path, "say(kind='up')\ntime.sleep(60)"))
    next(reading)
    reading.close()
    assert started[0].poll() is not None


def test_a_finding_is_kept_as_what_it_is():
    calls: list[tuple[Any, ...]] = []
    trial: Any = SimpleNamespace(
        **{name: (lambda *given, name=name: calls.append((name, *given))) for name in ("observe", "miss", "count", "condition")}
    )
    for found in (
        {"kind": "up", "browser": "159", "renderer": "a GPU", "viewport": "1600x1000"},
        {"kind": "sample", "metric": "load_cold_alone_3d", "value": 2},
        {"kind": "miss", "metric": "load_cold_alone_3d", "why": "late"},
        {"kind": "count", "counter": "missing_journeys", "n": 1},
        {"kind": "done"},
    ):
        speed_browser.keep(trial, found)
    assert calls == [
        ("condition", "browser", "159"),
        ("condition", "renderer", "a GPU"),
        ("condition", "viewport", "1600x1000"),
        ("observe", "load_cold_alone_3d", 2),
        ("miss", "load_cold_alone_3d", "late"),
        ("count", "missing_journeys", 1),
    ]
    with pytest.raises(CaseError, match="not a finding"):
        speed_browser.keep(trial, {"kind": "rumour"})


# -- the conditions --------------------------------------------------------------------


def test_the_browser_is_the_installed_chrome_unless_another_is_named():
    assert speed_browser.browser_choice({}) == {"channel": "chrome"}
    assert speed_browser.browser_choice({"TLDRACK_E2E_BROWSER": "/opt/chrome"}) == {"executablePath": "/opt/chrome"}


@pytest.mark.parametrize(
    ("supply", "settings", "said"),
    [
        ("Now drawing from 'AC Power'\n", " lowpowermode         0\n", "mains, low power off"),
        ("Now drawing from 'Battery Power'\n", " sleep 1\n lowpowermode         1\n", "battery, low power on"),
    ],
)
def test_the_power_mode_is_the_supply_and_the_low_power_switch(monkeypatch, supply, settings, said):
    answer = lambda argv, **_: SimpleNamespace(stdout=supply if argv[-1] == "ps" else settings)
    monkeypatch.setattr(speed_browser.subprocess, "run", answer)
    assert speed_browser.power_mode("Darwin") == said
    assert speed_browser.power_mode("Linux") == "not asked"


# -- the maps ----------------------------------------------------------------------------


def test_the_maps_are_of_the_very_build_that_is_served_and_are_made_once(tmp_path, monkeypatch):
    page = tmp_path / "page"
    (page / "assets").mkdir(parents=True)
    (page / "assets" / "a.js").write_text("served")
    built: list[str] = []

    def build(argv, **_):
        maps = Path(argv[argv.index("--outDir") + 1])
        (maps / "assets").mkdir(parents=True)
        (maps / "assets" / "a.js").write_text("served" if len(built) else "another")
        built.append(str(maps))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(speed_browser.subprocess, "run", build)
    with pytest.raises(CaseError, match=r"not the one that is served: a\.js"):
        speed_browser.source_maps(page)
    assert not (tmp_path / "maps").exists(), "a wrong build is not kept for the next run"
    assert speed_browser.source_maps(page) == speed_browser.source_maps(page) == tmp_path / "maps"
    assert len(built) == 2


def test_the_rack_is_told_what_each_journey_looks_for(monkeypatch):
    """The config names only what `prepare_rack` made sure of, and the decision is raised as the LEAD itself raises one."""
    asked: list[tuple[str, Any, Any]] = []
    screens: dict[str, str] = {}

    def tmux(verb, _flag, *rest):
        if verb == "send-keys" and rest[-1] != "Enter":
            screens[rest[0]] = rest[-1].rsplit(" ", 1)[1]
        return f"> {screens.get(rest[-1], '')}\n{screens.get(rest[-1], '')}\n" if verb == "capture-pane" else ""

    def need(path, body=None, headers=None):
        asked.append((path, body, headers))
        return {"plans": [{"path": f"/p{n}", "plan": {"title": f"Plan {n}"}} for n in range(3)]}

    busy: Any = SimpleNamespace(
        tmux=lambda verb, *rest: tmux(verb, *(rest if verb == "send-keys" else ("-t", rest[-1]))),
        client=SimpleNamespace(need=need, origin="http://127.0.0.1:1"),
        lead_headers={"X-VC-Lead-Key": "k"},
        plan_paths=["/p0", "/p1", "/p2"],
        product=SimpleNamespace(python="python"),
        spec=SimpleNamespace(rows=50, plans=3),
    )
    monkeypatch.setattr(
        speed_browser.subprocess, "run", lambda *_, **__: SimpleNamespace(returncode=0, stdout="<html>", stderr="")
    )
    told = speed_browser.prepare_rack(busy)
    assert ("/lead/escalate", {"X-VC-Lead-Key": "k"}) in [(path, headers) for path, _, headers in asked]
    assert asked[-1][0:2] == ("/plan", {"path": "/p2", "plan": {"title": "Plan 2"}, "page": "<html>"})
    assert (told["plan_title"], told["page_title"], told["expected"]) == ("Plan 0", "Plan 2", {"rows": 50, "plans": 3})
    config = one(r"interface Config \{(.*?)\n\}", DRIVER)
    named = set(re.findall(r"^    (\w+)\??:", config, re.MULTILINE))
    shorter = {"layouts", "traced_layouts", "parts"}  # what `speed_compare.py` leaves out, and this case never names
    assert {*told, "maps", "keep", "browser", "counts", "traced", *shorter} == named
    json.dumps(told)
