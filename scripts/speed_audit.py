"""Short, reversible isolations on the busy fixture. See docs/performance/rack-audit.md for the readings.

Each trial holds a control, an identical repeat for noise, and one change per question. A fresh
interpreter per memory reading keeps the previous allocation out of the next RSS. The browser
replays only the reads of a visible return. It measures neither a tab switch nor paint.
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import speed_bridge
import speed_browser
import speed_fixture
from speed_cases import Block, Case, CaseError, Metric, Trial, percentile

MIB = 1024 * 1024
MESSAGES = 320
ARMS = ("control", "repeat", "isolated")
PRIMARY = ("tail_rss", "mirror_rss", "snapshot")
MEASURES = {
    "tail_rss": ("resident growth after folding the live tails", "MiB"),
    "tail_cpu": ("CPU to search the same chat again", "ms"),
    "mirror_loaded": ("resident growth immediately after loading the mirror", "MiB"),
    "mirror_rss": ("resident growth after loading and updating the mirror", "MiB"),
    "mirror_cpu": ("CPU to change one plan", "ms"),
    "mirror_wall": ("time to change one plan", "ms"),
    "mirror_size": ("written to disk by one change", "MiB"),
    "snapshot": ("return to parsed snapshot", "ms"),
    "all_reads": ("return to all four reads complete", "ms"),
    "queue": ("snapshot before requestStart, including connect", "ms"),
    "transfer": ("snapshot responseStart to responseEnd", "ms"),
}


def order(number: int) -> tuple[str, ...]:
    return ARMS if number % 2 else tuple(reversed(ARMS))


def rss() -> int:
    account = speed_bridge.Accounts().of(os.getpid())
    if account is None:
        raise CaseError("no RSS for the reader")
    return account.rss


def mirror_cost(root: Path, count: int) -> dict[str, list[float]]:
    """Only the number of untouched plans varies. Load a synthetic store, one file for each plan, then update one plan using the
    real store. The files are there before the measuring starts: the move from an older bridge's one index is not in a number."""
    from tldrack.plans import PlanStore, plan_key, stored_plan

    if count < 1:
        raise CaseError("the mirror needs a plan to update")
    plan = speed_fixture.make_plan(1, speed_fixture.Spec(), "")
    paths = [str(root / f"plan-{n}.html") for n in range(count)]
    root.mkdir()
    # Serialize before measuring. A reload must create distinct Python objects even for identical text.
    for n, path in enumerate(paths):
        row = {"path": path, "directory": str(root), "synced_at": n, "followers": [], "completed_at": None, "plan": plan}
        (root / f"{plan_key(path)}.json").write_text(stored_plan(row), encoding="utf-8")

    def on_disk() -> dict[str, tuple[int, int, int]]:
        looks = {file.name: file.stat() for file in root.iterdir()}
        return {name: (look.st_ino, look.st_mtime_ns, look.st_size) for name, look in looks.items()}

    before = rss()
    store = PlanStore(root)
    loaded = rss() - before
    wall, cpu = [], []
    for n in range(3):
        title = f"Updated {n}"
        held = on_disk()
        start, began = time.monotonic(), time.process_time()
        store.put(paths[0], {**plan, "title": title})
        cpu.append(1000 * (time.process_time() - began))
        wall.append(1000 * (time.monotonic() - start))
        written = sum(look[2] for name, look in on_disk().items() if held.get(name) != look)
    growth = rss() - before
    restored = PlanStore(root).answer(version="1")
    if len(restored["plans"]) != count or speed_bridge.title_in(restored, paths[0]) != title:
        raise CaseError("the mirror dropped a plan or lost the last update")
    return {
        "mirror_loaded": [loaded / MIB],
        "mirror_rss": [growth / MIB],
        "mirror_cpu": cpu,
        "mirror_wall": wall,
        "mirror_size": [written / MIB],
    }


def tail_cost(paths: list[str], discard: bool) -> dict[str, list[float]]:
    """Exercise the product's fold twice with the same input. Discarding a row after use bounds the best possible saving."""
    from tldrack.ledger.rack_search import LiveTails

    tails = LiveTails()

    def read() -> int:
        hits = 0
        for path in paths:
            hits += sum("audit" in m.lowered for m in tails.messages(path, "claude", 0))
            if discard:
                tails.retain(())
        return hits

    before = rss()
    first = read()
    growth = rss() - before
    cpu = time.process_time()
    if read() != first or first != len(paths) * MESSAGES:
        raise CaseError("the two searches did not find the planted messages")
    return {"tail_rss": [growth / MIB], "tail_cpu": [1000 * (time.process_time() - cpu)]}


def child() -> None:
    import review_double

    root = review_double.sealed_root(dict(os.environ))
    config = json.load(sys.stdin)
    if "arm" in config:
        if config["arm"] not in ARMS:
            raise CaseError("unknown mirror experiment")
        result = mirror_cost(root / ("mirror-" + config["arm"]), config["plans"])
    else:
        result = tail_cost([str(root / f"chat-{n}.jsonl") for n in range(config["rows"])], config["discard"])
    print(json.dumps(result))


# A real board with its stream, and the four simultaneous reads from rack-http-transport.ts
# watch_page_return. Repeat the conditional requests even when staging them loses time overall.
PAGE = r"""
import { chromium } from 'playwright';
const config = JSON.parse(process.argv[2]);
const browser = await chromium.launch({...config.browser, timeout: 90000});
try {
    const page = await browser.newPage({viewport: {width: 1600, height: 1000}});
    await page.goto(config.url);
    await page.locator('.vue-flow__node').first().waitFor({timeout: 10000});
    const results = await page.evaluate(async ({arms, rows}) => {
        if (document.hidden) throw Error('background tab');
        const work = '/plugin/worktree/state';
        const etag = (await fetch(work)).headers.get('etag');
        const plans = '/plans?list=1';
        const rev = (await (await fetch(plans)).json()).revision;
        if (!etag || !rev) throw Error('missing validator');
        const result = {};
        for (const arm of arms) {
            const samples = {snapshot: [], all_reads: [], queue: [], transfer: []};
            for (let n = 0; n < 20; n++) {
                performance.clearResourceTimings();
                const start = performance.now();
                async function read(path, headers) {
                    const answer = await fetch(path, {headers, cache:'no-store'});
                    if (answer.status === 304 && path === work) return;
                    if (!answer.ok) throw Error('read failed');
                    return answer.json();
                }
                const first = read('/snapshot').then(body => {
                    samples.snapshot.push(performance.now() - start);
                    if (body.sessions.filter(row => row.live !== false).length !== rows) throw Error('wrong rows');
                });
                if (arm === 'isolated') await first;
                await Promise.all([first, read('/lead/state'), read(plans + '&known=' + rev), read(work, {'If-None-Match':etag})]);
                samples.all_reads.push(performance.now() - start);
                const entry = performance.getEntriesByName(location.origin + '/snapshot').at(-1);
                if (!entry?.requestStart || !entry.responseStart) throw Error('missing resource timing');
                samples.queue.push(entry.requestStart - entry.startTime);
                samples.transfer.push(entry.responseEnd - entry.responseStart);
            }
            result[arm] = samples;
        }
        return result;
    }, config);
    console.log(JSON.stringify({...results, chrome: browser.version()}));
} finally {
    await browser.close();
}
"""


def checked_json(
    argv: list[str], cwd: Path, source: str, env: dict[str, str] | None = None, *, timeout: int = 60
) -> dict[str, Any]:
    ran = subprocess.run(argv, cwd=cwd, input=source, text=True, capture_output=True, env=env, check=False, timeout=timeout)
    if ran.returncode:
        raise CaseError(f"audit helper failed: {ran.stderr[-500:]}")
    return dict(json.loads(ran.stdout))


def check_recovery(busy: speed_fixture.BusyRack) -> None:
    """Ignore the plan event. Race a conditional list read with the push and check both legal orders."""
    client = busy.client
    before = client.need("/snapshot")["changes"]
    path = busy.plan_paths[1]
    old = client.need(speed_bridge.LIST_PATH)
    ask = f"{speed_bridge.LIST_PATH}&known={old['revision']}"
    plan = speed_fixture.make_plan(1, busy.spec, "")
    plan["title"] = "Audit change"
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.need, ask)
        client.need("/plan", {"path": path, "plan": plan})
        raced = pending.result()
    after = client.need("/snapshot")["changes"]
    if before["epoch"] != after["epoch"] or before["revs"]["plans"] >= after["revs"]["plans"]:
        raise CaseError("lost plan event was invisible to the next poll")
    fresh = client.need(ask)
    if fresh["revision"] == old["revision"] or speed_bridge.title_in(fresh, path) != plan["title"]:
        raise CaseError("old validator still accepted after a push")
    if raced.get("unchanged"):
        if raced["revision"] != old["revision"]:
            raise CaseError("unchanged answer with a new revision")
    elif raced["revision"] != fresh["revision"] or speed_bridge.title_in(raced, path) != plan["title"]:
        raise CaseError("mixed revision and rows during the push")


def run_audit(trial: Trial) -> None:
    busy = trial.busy
    arms = order(trial.number)
    trial.condition("power", speed_browser.power_mode())
    check_recovery(busy)

    def helper(**options: Any) -> dict[str, Any]:
        return checked_json([busy.product.python, str(Path(__file__).resolve())], busy.root, json.dumps(options), busy.rack.env())

    rows = busy.spec.rows
    line = json.dumps({"type": "user", "timestamp": "2026-01-01T00:00:00Z", "message": {"content": "Audit " + "a" * 8192}})
    # One file on disk. The search keeps a distinct fold for every path, even for identical bytes.
    source = busy.root / "history.jsonl"
    source.write_text((line + "\n") * MESSAGES, encoding="utf-8")
    for index in range(rows):
        (busy.root / f"chat-{index}.jsonl").hardlink_to(source)
    chat = {arm: helper(rows=rows, discard=arm == "isolated") for arm in arms}
    mirror = {arm: helper(arm=arm, plans=busy.spec.plans if arm == "isolated" else 200) for arm in arms}
    config = {
        "arms": arms,
        "rows": rows,
        "browser": speed_browser.browser_choice(os.environ),
        "url": f"{busy.client.origin}/playbooks.html#playbook={busy.playbook['id']}",
    }
    meter = speed_bridge.Meter(speed_bridge.bridge_pid(busy.rack), speed_bridge.tmux_pid(busy))
    with busy.bursts() as traffic, meter as spent:
        page = checked_json(["node", "--input-type=module", "-", json.dumps(config)], speed_browser.UI, PAGE, timeout=120)
    trial.observe("bridge_cpu", spent.rate("bridge"))
    trial.observe("bridge_rss", spent.bridge_rss / MIB)
    trial.observe("sampler_cpu", spent.rate("sampler"))
    trial.condition("chrome", page["chrome"])
    trial.count("hooks_refused", len(traffic.refused))
    trial.count("late_bursts", traffic.late)
    for arm in arms:
        for group in (chat, mirror, page):
            for name, values in group[arm].items():
                for value in values:
                    trial.observe(f"{name}_{arm}", value)

    # Include git_in's repository ownership check in this upper bound. The fixture owns the new checkout.
    start = time.monotonic()
    speed_fixture.git_in(
        busy.root, busy.repository.main, "worktree", "add", "-q", "-b", "audit-local", str(busy.root / "checkout")
    )
    trial.observe("checkout", 1000 * (time.monotonic() - start))


def headline(block: Block) -> str:
    """Only complete, owned pairs count. A measured null is a classification. A missing pair is not."""
    lines = []
    for name in PRIMARY:
        pairs = [
            [statistics.median(run.samples[f"{name}_{arm}"]) for arm in ARMS]
            for run in block.trials
            if run.whole and all(run.samples.get(f"{name}_{arm}") for arm in ARMS)
        ]
        if (
            len(pairs) != len(block.trials)
            or not pairs
            or len({run.fixture for run in block.trials}) != 1
            or any(run.conditions != block.trials[0].conditions for run in block.trials)
        ):
            continue
        savings = [a - b for a, _, b in pairs]
        noise = percentile([abs(a - repeat) for a, repeat, _ in pairs], 95)
        wins = sum(delta > 0 for delta in savings)
        median = statistics.median(savings)
        signal = len(pairs) >= 5 and wins * 5 >= len(pairs) * 4 and median > noise
        lines.append(
            f"  {name}: {'signal' if signal else 'inconclusive'}, {wins}/{len(pairs)} lower, median saving {median:.2f} {MEASURES[name][1]}, A/A bound {noise:.2f}"
        )
    count = len(lines)
    summary = f"{count} independent comparisons with {len(block.trials) if count else 0} paired runs each and {len(PRIMARY) - count} unclassified findings"
    return "\n".join([summary, *lines])


CASE = Case(
    name="audit",
    run=run_audit,
    headline=headline,
    metrics=(
        Metric("checkout", "local worktree add including the guard"),
        Metric("bridge_cpu", "bridge during the page replay", "ms/s"),
        Metric("bridge_rss", "bridge peak sampled RSS", "MiB"),
        Metric("sampler_cpu", "accounting overhead during the page replay", "ms/s"),
        *(Metric(f"{name}_{arm}", what, unit) for name, (what, unit) in MEASURES.items() for arm in ARMS),
    ),
    counters=("late_bursts",),
    must_be_zero=("hooks_refused",),
    files=("scripts/speed_bridge.py", "scripts/speed_browser.py"),
)

if __name__ == "__main__":
    child()
