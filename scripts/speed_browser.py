"""The browser as the operator has it: opening, typing and scrolling in Chrome on a busy rack, one tab alone and two together.

    python3 scripts/speed.py --machine <label> --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case browser

What a case is: owned by `speed_cases.py`, see the note there. This file gives the rack what the journeys need beyond the busy
fixture, starts `ui/tests/e2e/speed-browser.ts` on it with the hook traffic on, and keeps what that says. How a wait is timed,
and what makes two tabs two tabs: owned by that file, see the note there. How a trace is read: `ui/tests/e2e/speed-trace.ts`.

THE LAYOUTS. Each metric has one name for each: `alone`, the rack and nothing else; `pair`, the rack with PLAYBOOKS in tab two,
opened by its button. `3d` has the rack's 3D view on, as an operator has it by default: those are the numbers to accept a change by.
`flat` has it off, and says what the scene costs. The driver states both and looks for the scene in the page. The rack is in front for every
journey, and then each tab in turn while nobody touches it (`tabs_*` the rack, `tabs_board_*` PLAYBOOKS).

THE JOURNEYS, from the operator's own input to the frame after what they asked for is drawn:

- `load_*`: a cold navigation (empty cache and storage) and a warm reload, to all 50 rows; the terminal's first right content;
- `cards_*`: a press on a row, to its focus and to its own terminal's content;
- `plans_*`: the LEAD's PLAN card; the PLANS button to the whole list; one plan's page; and what one refresh of that list
  costs: its duration, its script time, its answers and their size, as they were sent;
- `rack_plan_*`: a plan is pushed while the LEAD's row is open: that row's own, and one that no row follows. What the rack
  runs for it on the main thread once the answers are parsed, and their size, over one poll;
- `lead_card`: the LEAD's DECISIONS card, from the same press as the PLAN card;
- `typing_echo`: a key to its character in the terminal, at a typist's pace;
- `scroll_*`: the gaps between frames while the wheel turns the list, and a turn in the terminal to what it shows then;
- `*_blocked`: what the main thread's tasks took past 50 ms each, added up over the journeys of that name. 0 is an observation.

TRACES are never on while a number that counts is taken. After those, three layouts are gone through once more, shorter, with a trace
for each workload. Its numbers are `traced_*`, only to say what tracing costs, and `part_*`: where a wait went. Each
trace stays in the private store, whole and gzipped, with what was read from it beside it. Chrome's Performance panel opens it.

THE BROWSER is the installed Chrome, or the executable `TLDRACK_E2E_BROWSER` names. It runs headless, on the real GPU where Chrome
says so: the renderer is a condition of the result, so a software one never passes for this Mac's. Nothing is drawn on the
operator's screen, and what a display itself adds is not in a number.

Stdlib only.
"""

from __future__ import annotations

import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import speed
import speed_fixture
from speed_cases import Case, CaseError, Metric, Trial
from speed_fixture import PREFIX, BusyRack

UI = speed.ROOT / "ui"
DRIVER = UI / "tests" / "e2e" / "speed-browser.ts"
BROWSER_ENV = "TLDRACK_E2E_BROWSER"

#: What may pass between two findings. The wait for the browser itself is not held to it: a machine may let one start at a time.
QUIET_SECONDS = 240.0
START_SECONDS = 3600.0
#: The line of a Node failure that says what it was, past the source line it quotes first.
ERROR_LINE = re.compile(r"[\w.]*(Error|error)\b.*:")

LAYOUTS = ("alone_3d", "alone_flat", "pair_3d", "pair_flat")
TRACED_LAYOUTS = ("alone_3d", "alone_flat", "pair_3d")
WORKLOADS = ("load", "cards", "plans", "lead", "typing", "scroll", "tabs")
PARTS = ("network", "script", "vue", "three", "parse", "layout", "paint", "busy")

#: Each journey's metrics, before a layout's name: what, unit, and whether a run without it is not whole.
MEASURES: dict[str, tuple[str, str]] = {
    "load_cold": ("a cold navigation to every row", "ms"),
    "load_warm": ("a reload to every row", "ms"),
    "load_terminal": ("a cold navigation to the terminal's own content", "ms"),
    "load_blocked": ("main-thread time past 50 ms a task, in one load", "ms"),
    "load_script_kb": ("JavaScript of a cold load, unpacked", "KB"),
    "load_transfer_kb": ("all bytes of a cold load, as sent", "KB"),
    "cards_row": ("a press on a row to its focus", "ms"),
    "cards_terminal": ("a press on a row to its own terminal's content", "ms"),
    "cards_blocked": ("main-thread time past 50 ms a task, over all the presses", "ms"),
    "plans_card": ("a press on the LEAD's row to its PLAN card", "ms"),
    "rack_plan_opened_script": ("what the rack runs when the opened row's plan moved: validation and the update", "ms"),
    "rack_plan_opened_kb": ("the answers it reads for that, as sent", "KB"),
    "rack_plan_closed_script": ("the same when a plan moved that no row follows", "ms"),
    "rack_plan_closed_kb": ("the answers it reads for that, as sent", "KB"),
    "plans_list": ("a press on PLANS to the whole list", "ms"),
    "plans_body": ("a press on a plan to its page", "ms"),
    "plans_update": ("one refresh of PLANS, from its first request to the frame after it", "ms"),
    "plans_script": ("what one refresh of PLANS runs once its answers are parsed: their validation and the update", "ms"),
    "plans_payloads": ("answers that one refresh of PLANS reads", "answers"),
    "plans_payload_kb": ("those answers, as sent", "KB"),
    "plans_gap": ("between two frames while PLANS scrolls", "ms"),
    "plans_blocked": ("main-thread time past 50 ms a task, over two refreshes and the scroll", "ms"),
    "lead_card": ("a press on the LEAD's row to its DECISIONS card", "ms"),
    "typing_echo": ("a key to its character in the terminal", "ms"),
    "typing_blocked": ("main-thread time past 50 ms a task, over all the keys", "ms"),
    "scroll_gap": ("between two frames while the list of rows scrolls", "ms"),
    "scroll_terminal": ("a turn of the wheel in the terminal to what it shows then", "ms"),
    "scroll_blocked": ("main-thread time past 50 ms a task, while the list scrolls", "ms"),
    "tabs_gap": ("between two frames of the rack while nobody touches it", "ms"),
    "tabs_main_thread": ("main-thread time of every tab, the rack in front", "ms/s"),
    "tabs_gpu_process": ("CPU time of Chrome's GPU process, the rack in front", "ms/s"),
    "memory_processes": ("the most that Chrome's pages and its GPU process held", "MB"),
    "memory_heap": ("the most that the rack page's JavaScript heap held", "MB"),
}
#: Not in every layout, or not in every run: a run without one of these is still whole.
SCENE_MEASURES: dict[str, tuple[str, str]] = {"load_scene": ("a cold navigation to the 3D view's canvas", "ms")}
OPENED_MEASURES: dict[str, tuple[str, str]] = {"board_open": ("a press on PLAYBOOKS to its first card", "ms")}
#: Those of the tab that only a pair has.
BOARD_MEASURES: dict[str, tuple[str, str]] = {
    "tabs_board_gap": ("between two frames of PLAYBOOKS while nobody touches it", "ms"),
    "tabs_board_main_thread": ("main-thread time of both tabs, PLAYBOOKS in front", "ms/s"),
    "tabs_board_gpu_process": ("CPU time of Chrome's GPU process, PLAYBOOKS in front", "ms/s"),
}
#: What the traced passes repeat: `speed-browser.ts` `TRACED`.
TRACED = (
    "load_cold",
    "load_warm",
    "cards_row",
    "cards_terminal",
    "plans_card",
    "lead_card",
    "plans_list",
    "plans_update",
    "typing_echo",
    "scroll_gap",
    "tabs_gap",
)

COUNTS = {
    "cold": 3,
    "warm": 3,
    "presses": 20,
    "keys": 50,
    "plans": 3,
    "turns": 30,
    "moves": 2,
    "watch_ms": 5_000,
    "refreshes": 2,
    "boards": 1,
}
TRACED_COUNTS = {
    "cold": 1,
    "warm": 1,
    "presses": 4,
    "keys": 25,
    "plans": 1,
    "turns": 15,
    "moves": 0,
    "watch_ms": 3_000,
    "refreshes": 2,
    "boards": 1,
}

#: Rows that are pressed in turn, then the one that is typed in and the one that is scrolled.
PRESSED = tuple(f"{PREFIX}{n:02d}" for n in range(6))
TYPIST, SCROLLED = f"{PREFIX}06", f"{PREFIX}07"
LEAD = f"{PREFIX}lead"
DECISION = "Which of the two stores keeps the amber ledger"


def metrics() -> tuple[Metric, ...]:
    """Every metric of the case, one for each layout it is taken in."""
    found = [Metric(f"{name}_{layout}", what, unit) for name, (what, unit) in MEASURES.items() for layout in LAYOUTS]
    found += [
        Metric(f"{name}_{layout}", what, unit)
        for name, (what, unit) in BOARD_MEASURES.items()
        for layout in LAYOUTS
        if layout.startswith("pair")
    ]
    found += [
        Metric(f"{name}_{layout}", what, unit, primary=False)
        for measures, holds in ((SCENE_MEASURES, "_3d"), (OPENED_MEASURES, "pair_"))
        for name, (what, unit) in measures.items()
        for layout in LAYOUTS
        if holds in layout
    ]
    found += [
        Metric(f"traced_{name}_{layout}", f"{MEASURES[name][0]}, with a trace on", MEASURES[name][1], primary=False)
        for name in TRACED
        for layout in TRACED_LAYOUTS
    ]
    found += [
        Metric(
            f"part_{workload}_{part}_{layout}",
            f"{part} within one {workload} wait",
            "ms/s" if workload in ("scroll", "tabs") else "ms",
            primary=False,
        )
        for workload in WORKLOADS
        for part in PARTS
        for layout in TRACED_LAYOUTS
    ]
    return tuple(found)


# -- what the journeys find on the rack ------------------------------------------


def shell(busy: BusyRack, session: str, line: str) -> None:
    busy.tmux("send-keys", "-t", f"={session}:", "-l", line)
    busy.tmux("send-keys", "-t", f"={session}:", "Enter")


def prepare_rack(busy: BusyRack) -> dict[str, Any]:
    """Give the rack what a journey must recognize, and answer the part of the driver's config that names it."""
    for session in (*PRESSED, TYPIST, SCROLLED, LEAD):
        # A prompt without this machine's name, and the session's own on the screen: another one's never passes for it.
        shell(busy, session, f"PS1='> '; clear; {'seq 1 900; ' if session == SCROLLED else ''}echo pane-{session}")
        speed_fixture.until(
            f"{session} shows its name",
            lambda session=session: f"\npane-{session}\n" in "\n" + busy.tmux("capture-pane", "-p", "-t", f"={session}:"),
        )
    asked = {
        "title": DECISION,
        "detail": "Both are written today and only one is read back.",
        "blocking": False,
        "assume": "the first one",
        "options": ["The first", "The second"],
    }
    busy.client.need("/lead/escalate", asked, busy.lead_headers)
    plans = {row["path"]: row["plan"] for row in busy.client.need("/plans")["plans"]}
    path = busy.plan_paths[-1]
    written = subprocess.run(
        [
            busy.product.python,
            "-c",
            "import json, sys; from tldrack import plan_page; print(plan_page.new_page(json.load(sys.stdin)))",
        ],
        input=json.dumps(plans[path]),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if written.returncode != 0:
        raise CaseError(f"no page for the plan: {written.stderr.strip()[-300:]}")
    busy.client.need("/plan", {"path": path, "plan": plans[path], "page": written.stdout})
    return {
        "url": f"{busy.client.origin}/",
        "expected": {"rows": busy.spec.rows, "plans": busy.spec.plans},
        "rows": list(PRESSED),
        "lead": LEAD,
        "typist": TYPIST,
        "scrolled": SCROLLED,
        "plan_title": plans[busy.plan_paths[0]]["title"],
        "page_title": plans[path]["title"],
        "decision_title": DECISION,
        "moved": {
            "opened": {"path": busy.plan_paths[0], "plan": plans[busy.plan_paths[0]]},
            "closed": {"path": busy.plan_paths[1], "plan": plans[busy.plan_paths[1]]},
        },
    }


def source_maps(page: Path) -> Path:
    """The source maps of the build at `page`, made once for all the runs of an invocation, beside scripts that must be the very
    ones that are served: a map of another build would name the wrong function without a word."""
    maps = page.parent / "maps"
    if maps.is_dir():
        return maps
    node = shutil.which("node")
    argv = [
        str(node),
        str(speed.ROOT / speed_fixture.VITE),
        "build",
        "--sourcemap",
        "hidden",
        "--outDir",
        str(maps),
        "--emptyOutDir",
    ]
    ran = subprocess.run([*argv, "--logLevel", "error"], cwd=UI, capture_output=True, text=True, timeout=300, check=False)
    if ran.returncode != 0:
        raise CaseError(f"the source maps were not built: {(ran.stderr or ran.stdout).strip()[-300:]}")
    for script in (page / "assets").glob("*.js"):
        twin = maps / "assets" / script.name
        if not twin.is_file() or twin.read_bytes() != script.read_bytes():
            shutil.rmtree(maps)
            raise CaseError(f"the build with source maps is not the one that is served: {script.name} differs")
    return maps


# -- the conditions of a result --------------------------------------------------


def power_mode(system: str | None = None) -> str:
    """What decides how fast this machine runs now: its supply, and macOS's low power switch."""
    if (system or platform.system()) != "Darwin":
        return "not asked"

    def said(*arguments: str) -> str:
        return subprocess.run(["pmset", "-g", *arguments], capture_output=True, text=True, timeout=10, check=False).stdout

    supply = "mains" if "AC Power" in said("ps") else "battery"
    low = any(line.split()[:2] == ["lowpowermode", "1"] for line in said().splitlines())
    return f"{supply}, low power {'on' if low else 'off'}"


def browser_choice(environ: Mapping[str, str]) -> dict[str, str]:
    """Playwright's name for the browser: the installed Chrome unless another is named."""
    named = environ.get(BROWSER_ENV)
    return {"executablePath": named} if named else {"channel": "chrome"}


# -- the driver --------------------------------------------------------------------


def findings(
    argv: list[str], *, quiet_seconds: float = QUIET_SECONDS, start_seconds: float = START_SECONDS
) -> Iterator[dict[str, Any]]:
    """Each line that the driver prints, as it comes. A silence, an exit that is not 0 or a line that is no finding raises, and
    the driver never outlives this."""
    process = subprocess.Popen(argv, cwd=UI, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    lines: queue.Queue[str | None] = queue.Queue()
    errors: list[str] = []

    def read_out() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    def read_errors() -> None:
        assert process.stderr is not None
        for line in process.stderr:
            print(line, end="", file=sys.stderr, flush=True)  # who holds the browser, and what a run died of
            errors.append(line)

    readers = [threading.Thread(target=target, daemon=True) for target in (read_out, read_errors)]
    for reader in readers:
        reader.start()
    limit, done = start_seconds, False
    try:
        while True:
            try:
                line = lines.get(timeout=limit)
            except queue.Empty as exc:
                raise CaseError(f"the browser said nothing for {limit:.0f} s") from exc
            if line is None:
                break
            try:
                found = json.loads(line)
                done = found["kind"] == "done"
            except (ValueError, KeyError, TypeError) as exc:
                raise CaseError(f"the browser printed what is no finding: {line.strip()[:200]}") from exc
            limit = quiet_seconds
            yield found
        code = process.wait(30)
        readers[1].join(5)
        if code != 0 or not done:
            said = next((line.strip() for line in errors if ERROR_LINE.match(line)), "".join(errors[-3:]).strip())
            raise CaseError(f"the browser run ended early (exit {code}): {said[:300]}")
    finally:
        if process.poll() is None:
            process.terminate()  # Playwright closes its browser on this
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                process.kill()


def keep(trial: Trial, found: Mapping[str, Any]) -> None:
    """One finding, in the trial's own terms."""
    kind = found["kind"]
    if kind == "sample":
        trial.observe(found["metric"], found["value"])
    elif kind == "miss":
        trial.miss(found["metric"], found["why"])
    elif kind == "count":
        trial.count(found["counter"], found["n"])
    elif kind == "up":
        for name in ("browser", "renderer", "viewport"):
            trial.condition(name, str(found[name]))
    elif kind != "done":
        raise CaseError(f"not a finding: {kind!r}")


def run_browser(trial: Trial, shorter: Mapping[str, Any] | None = None) -> None:
    """The case itself, or a shorter one's share of it: `shorter` replaces keys of the driver's config (`speed-browser.ts` `Config`)."""
    node = shutil.which("node")
    if node is None:
        raise CaseError("no node to drive the browser with")
    busy = trial.busy
    trial.condition("power", power_mode())
    trial.condition("scene", "on in every _3d number and off in every _flat one, each looked for in the page")
    trial.condition("trace", "off for every number but traced_ and part_")
    told = prepare_rack(busy)
    for counter in CASE.must_be_zero:
        trial.count(counter, 0)
    config = {
        **told,
        "keep": str(trial.private_file("trace-")),
        "browser": browser_choice(os.environ),
        "counts": COUNTS,
        "traced": TRACED_COUNTS,
        **(shorter or {}),
    }
    # Only a trace is read by them, and they are of this checkout: an older product has none.
    config["maps"] = str(source_maps(busy.product.page)) if config.get("traced_layouts") != [] else ""
    with tempfile.TemporaryDirectory(prefix="speed-browser-") as folder:
        path = Path(folder) / "config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        argv = [node, "--import", "./tests/register.mjs", str(DRIVER.relative_to(UI)), str(path)]
        time.sleep(1)  # the build of the maps is over: let its heat go before the first number
        with busy.bursts() as traffic:
            for found in findings(argv):
                keep(trial, found)
    trial.count("late_bursts", traffic.late)
    trial.count("refused_hooks", len(traffic.refused))


CASE = Case(
    name="browser",
    run=run_browser,
    metrics=metrics(),
    counters=("runs_alone", "runs_pair", "traces_readable", "late_bursts"),
    must_be_zero=("missing_journeys", "traces_unreadable", "refused_hooks"),
    files=("ui/tests/e2e/speed-browser.ts", "ui/tests/e2e/speed-trace.ts"),
)
