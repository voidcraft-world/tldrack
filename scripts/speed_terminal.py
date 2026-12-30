"""The blank terminal: from a press in the rack to the right session on the screen, and to the first key that its process read.

    python3 scripts/speed.py --machine <label> --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case terminals

What a case is: owned by `speed_cases.py`, see the note there. This file names what is measured, gives the browser its panes, and
puts the rack back after each launch. How a press, a painted screen and an accepted key are told: owned by
`ui/tests/e2e/speed-terminal.ts`, see the note there. The pane that answers for each key: `ui/tests/e2e/speed_keys.py`.

THE PATHS. Each is the operator's own press, on the busy rack:

- `switch`: a row of the list. `switch_cold` is the first time a page opens that session, `switch_return` the next time;
- `new`: an account's chip, then HERE. The press that is timed is HERE;
- `tree`: the same chip, then the island, which makes a worktree on a branch of its own and starts the session there.

WHAT EACH GIVES, from that press, once with the rack's 3D view on (`_3d`, which is the default) and once with it off (`_flat`):

- `shown`: the right session's own screen is painted. `key`: its process read the first key that reached it. These two are the case's
  answer. `reply`: what that process made of the key is painted;
- what `shown` is made of, one after another: `answer`, until the bridge answered the launch; `checkout`, until the last file of the
  new tree was there; `aim`, until the page pointed the terminal at the session; `frame`, until ttyd's page was loaded there;
  `content`, until the session's screen was painted. The last holds the start of the CLI on a launch;
- what `key` is made of after `frame`: `focus`, until the terminal had the keyboard, and `accept`, until the process read a key.

`key_step` is how coarse `key` is, and `clock_error` how far a page's time can be off a process's.

THE KEYS are counted: `keys_sent`; `keys_early`, typed before the first one that was read, which nobody read; `keys_lost`, typed after it
and never read; and `keys_wrong_pane`, read by another session's process, which must be 0.

NOT IN ANY NUMBER: the CLI is a stand-in, so what a real one takes to start, and a model to answer, is not here. The browser is
headless on this machine's own GPU, as `speed_browser.py` says, so what a display adds is not either.

THE COST OF THE PROBE is in every number, on both sides of a comparison: a key each `key_ms` from the press on, a look at the terminal's
own buffer in each of its frames, and a page that says what happened as it happens. Fewer keys (`COUNTS`) say what the typing adds.

THE FIXTURE IS PUT BACK after each launch (`forget`): its session and its tree and branch go, and the next one starts once the
bridge lists what it listed before. The row of a session that ended stays with the bridge, on both sides of a comparison.

Stdlib only.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import dev_rack
import speed
from speed_browser import browser_choice, findings, keep, power_mode
from speed_cases import Block, Case, CaseError, Metric, Trial
from speed_fixture import PREFIX, BusyRack, git_in

UI = speed.ROOT / "ui"
DRIVER = UI / "tests" / "e2e" / "speed-terminal.ts"

SCENES = ("3d", "flat")
LAUNCHES = ("new", "tree")
PATHS = ("switch_cold", "switch_return", *LAUNCHES)
WHAT = {
    "switch_cold": "a press on a row this page has not opened yet",
    "switch_return": "a press on a row this page has opened before",
    "new": "a press on HERE",
    "tree": "a press on the island",
}
PARTS = {
    "shown": "until the right session is painted",
    "key": "until its process read the first key",
    "reply": "until its answer to that key is painted",
    "answer": "until the bridge answered the launch",
    "checkout": "from there until the last file of the new tree was there",
    "aim": "from there until the page pointed the terminal at the session",
    "frame": "from there until ttyd's page was loaded",
    "content": "from there until the session was painted",
    "focus": "from the loaded page until the terminal had the keyboard",
    "accept": "from there until the process read a key",
}
#: The parts that only a launch has.
OF_A_LAUNCH = {"answer": LAUNCHES, "checkout": ("tree",)}

SCENE_CHECK = "on in every _3d number and off in every _flat one, each looked for in the page"

#: The row every wait starts from, and the ones that are switched to.
HOME = f"{PREFIX}00"
TARGETS = tuple(f"{PREFIX}{n:02d}" for n in range(1, 11))
#: `speed-terminal.ts` `Counts`: twenty switches of each kind in each scene, which is what a tail is read from.
COUNTS = {"rounds": 2, "launches": 3, "key_ms": 20}


def metrics() -> tuple[Metric, ...]:
    found = [
        Metric(f"{path}_{part}_{scene}", f"{WHAT[path]}: {what}")
        for path in PATHS
        for part, what in PARTS.items()
        if path in OF_A_LAUNCH.get(part, PATHS)
        for scene in SCENES
    ]
    return (
        *found,
        Metric("key_step", "between the first key that was read and the one before it"),
        Metric("clock_error", "how far a page's time can be off a process's"),
    )


def forget(busy: BusyRack, session: str, tree: str | None) -> None:
    """Take a launch back: its session, and the tree and the branch that were made for it."""
    busy.client.need(f"/kill-session?session={session}", {})
    if tree is None:
        return
    path, main = Path(tree).expanduser().resolve(), busy.repository.main
    if path in {one.resolve() for one in busy.repository.trees.values()} or not dev_rack.is_inside(path, busy.root / "trees"):
        raise CaseError("the tree to take back is not one that a launch made")
    branch = git_in(busy.root, path, "branch", "--show-current").strip()
    git_in(busy.root, main, "worktree", "remove", "--force", str(path))
    git_in(busy.root, main, "branch", "-D", branch)


def take(trial: Trial, found: Mapping[str, Any], lost: str | None = None) -> None:
    """One finding of the driver, or the launch it asks to have taken back. `lost`: the counter that a press which reached no right
    terminal goes to, for a case that holds two products to each other and wants the older one's failures told, not refused."""
    if found["kind"] == "miss" and lost is not None:
        trial.count(lost)
        with trial.private_file("presses-lost.txt").open("a", encoding="utf-8") as file:
            file.write(f"{found['metric']}: {found['why']}\n")
    elif found["kind"] == "launched":
        forget(trial.busy, str(found["session"]), found["tree"])
    else:
        keep(trial, found)


def run_terminals(
    trial: Trial,
    *,
    counts: Mapping[str, int] = COUNTS,
    targets: Sequence[str] = TARGETS,
    scenes: Sequence[str] = SCENES,
    lost: str | None = None,
) -> None:
    """The case itself, or a shorter one's share of it: fewer launches, fewer rows, one scene."""
    busy = trial.busy
    for name, value in (("scene", SCENE_CHECK), ("power", power_mode())):
        trial.condition(name, value)
    for counter in (*CASE.counters, *CASE.must_be_zero):
        trial.count(counter, 0)
    config = {
        "url": f"{busy.client.origin}/",
        "root": str(busy.root),
        "python": busy.product.python,
        "browser": browser_choice(os.environ),
        "home": HOME,
        "targets": list(targets),
        "rows": busy.spec.rows,
        "trees": sorted(str(one["path"]) for one in busy.client.need("/plugin/worktree/state")["worktree_trees"]),
        "counts": dict(counts),
        "scenes": list(scenes),
    }
    with tempfile.TemporaryDirectory(prefix="speed-terminal-") as folder:
        path = Path(folder) / "config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        if (node := shutil.which("node")) is None:
            raise CaseError("no node to drive the browser with")
        argv = [node, "--import", "./tests/register.mjs", str(DRIVER.relative_to(UI)), str(path)]
        with busy.bursts() as traffic:
            for found in findings(argv):
                take(trial, found, lost)
    trial.count("late_bursts", traffic.late)
    trial.count("refused_hooks", len(traffic.refused))


def headline(block: Block) -> str:
    """What the block proves: the paths that every run timed to both ends, and the keys that went to another session."""
    runs = len(block.trials)

    def timed(path: str) -> bool:
        kinds = [kind for kind in PATHS if kind.startswith(path)]
        wanted = [f"{kind}_{part}_{scene}" for kind in kinds for part in ("shown", "key") for scene in SCENES]
        return bool(runs) and all(trial.samples.get(name) for trial in block.trials for name in wanted)

    whole = [path for path in ("switch", "new", "tree") if timed(path)]
    wrong = [trial.counters.get("keys_wrong_pane") for trial in block.trials]
    said = "?" if not wrong or any(value is None for value in wrong) else f"{sum(value or 0 for value in wrong):g}"
    return f"  {len(whole)} paths x {runs} runs with both times ({', '.join(whole) or 'none'}), {said} wrong-pane inputs"


CASE = Case(
    name="terminals",
    run=run_terminals,
    metrics=metrics(),
    counters=("keys_sent", "keys_early", "keys_lost", "late_bursts"),
    must_be_zero=("keys_wrong_pane", "refused_hooks"),
    files=(
        "ui/tests/e2e/speed-terminal.ts",
        "ui/tests/e2e/speed_keys.py",
        # Whose helpers this case uses: how a driver is read, which browser it is, and how the 3D view is looked for.
        "scripts/speed_browser.py",
        "ui/tests/e2e/speed-browser.ts",
        "ui/tests/register.mjs",
        "ui/src/config/rack-prefs.ts",
        "ui/package-lock.json",
    ),
    headline=headline,
)
