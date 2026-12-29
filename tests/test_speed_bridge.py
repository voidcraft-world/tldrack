"""scripts/speed_bridge.py: whose CPU is whose, what a look at the children misses, how a read is cut, and what a stale answer is.
No rack is started: the bridge is a small server in this process, patched as `speed_probe.py` patches the real one."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import speed
import speed_bridge
import speed_cases
import speed_fixture
import speed_probe
from speed_bridge import Accounts, Change, Changes, Meter, Read, Timeline, timeline

MS = 1_000_000


def python(code: str, *arguments: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", code, *arguments], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)


# -- the kernel's accounts --------------------------------------------------------------

BURN = "import time\nend = time.process_time() + {}\nwhile time.process_time() < end: pass\n"
PARENT = """\
import subprocess, sys
print("up", flush=True)
for line in sys.stdin:
    for _ in range(int(line)):
        subprocess.run([sys.executable, "-c", sys.argv[1]])
    print("done", flush=True)
"""


def test_a_childs_cpu_is_in_childrens_account_when_it_has_ended_and_never_in_the_bridges():
    accounts = Accounts()
    parent = python(PARENT, BURN.format(0.3))
    try:
        assert parent.stdout.readline() == "up\n"
        own, below = accounts.of(parent.pid).own, accounts.spent_below(parent.pid)
        parent.stdin.write("1\n")
        parent.stdin.flush()
        assert parent.stdout.readline() == "done\n"
        assert accounts.children(parent.pid) == []  # nothing is left to look at, and nothing was lost
        assert 0.28 <= accounts.spent_below(parent.pid) - below < 1.5
        assert accounts.of(parent.pid).own - own < 0.2
        assert accounts.of(parent.pid).rss > 1_000_000
    finally:
        parent.kill()
        parent.wait()
    assert accounts.of(parent.pid) is None


def test_a_meter_counts_a_burst_of_children_that_live_and_only_a_lower_bound_of_those_that_do_not():
    for code, exact in (("import time; time.sleep(0.4)", True), ("pass", False)):
        parent = python(PARENT, code)
        try:
            assert parent.stdout.readline() == "up\n"
            with Meter(parent.pid, None, look=0.005) as spent:
                parent.stdin.write("4\n")
                parent.stdin.flush()
                assert parent.stdout.readline() == "done\n"
        finally:
            parent.kill()
            parent.wait()
        seen = spent.launches.total()
        assert seen == 4 if exact else seen <= 4
        assert spent.children > 0 and spent.tmux == 0 and spent.bridge_rss > 1_000_000
        assert 0 <= spent.sampler < spent.seconds


def test_a_bridge_that_dies_in_a_window_fails_the_measure():
    parent = python(PARENT, "pass")
    assert parent.stdout.readline() == "up\n"
    with pytest.raises(speed.SpeedError, match="went away"), Meter(parent.pid, None):
        parent.kill()
        parent.wait()


@pytest.mark.parametrize(
    ("name", "kind"), [("git status", "git"), ("tmux", "tmux"), ("ps", "ps"), ("python", "other"), ("", "unnamed")]
)
def test_a_launch_is_counted_under_its_program(name, kind):
    assert speed_bridge.kind_of(name) == kind


# -- a read, and its pieces ---------------------------------------------------------------


@pytest.fixture
def served(tmp_path):
    """A small bridge under the probe: `(port, probe, what it is told to do)`."""
    told = SimpleNamespace(build=0.0, etag=None, cut=0)
    probe = speed_probe.Probe(tmp_path / speed_probe.FOLDER)
    probe.folder.mkdir()
    encode = speed_probe.wrapped(probe, json.dumps, "json.dumps", "encode")

    def plans():
        time.sleep(told.build)
        return {"plans": ["x" * 300_000]}

    build_plans = speed_probe.wrapped(probe, plans, "PlanStore.view", "build")

    class Handler(BaseHTTPRequestHandler):
        GET_ROUTES = {"/plans": "_handle_plans", "/lead/state": "_handle_lead_state", "/plugin/worktree/state": "_state"}
        POST_ROUTES: dict[str, str] = {}

        def log_message(self, *_args):
            pass

        def snapshot_payload(self):
            return {"sessions": []}

        def _handle_lead_state(self):
            return {"runs": []}

        def _handle_plans(self):
            return build_plans()

        def _state(self):
            return {"worktrees": []}

        def do_GET(self):
            body = encode(self.snapshot_payload() if self.path == "/snapshot" else getattr(self, self.GET_ROUTES[self.path])())
            held = told.etag is not None and self.headers.get("If-None-Match") == told.etag
            self.send_response(304 if held else 200)
            if told.etag:
                self.send_header("ETag", told.etag)
            if not held:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not held:
                self.wfile.write(body.encode()[: len(body) - told.cut])

        def do_POST(self):
            raise AssertionError

    server = ThreadingHTTPServer(("127.0.0.1", 0), speed_probe.patch_handler(probe, Handler))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1], probe, told
    server.shutdown()
    server.server_close()


def noted(probe: speed_probe.Probe, number: str) -> dict:
    """The bridge's record of a read. It is written after the answer has gone, so it can be a moment behind."""

    def look():
        probe.flush()
        path = probe.folder / speed_probe.READS
        records = map(json.loads, path.read_text().splitlines()) if path.is_file() else []
        return next((record for record in records if record["read"] == number), None)

    return speed_fixture.until("the record", look, 10)


def test_a_planted_slow_build_is_in_the_build_piece_and_the_pieces_are_the_whole(served):
    port, probe, told = served
    cuts = []
    for number, build in (("1", 0.0), ("2", 0.08)):
        told.build = build
        cut = timeline(speed_bridge.read_route(port, "plans", number), noted(probe, number))
        assert isinstance(cut, Timeline)
        assert set(cut.pieces) == set(speed_bridge.PIECES)
        assert sum(cut.pieces.values()) == pytest.approx(cut.read.total_ms, abs=0.001)
        cuts.append(cut)
    assert cuts[1].pieces["build"] >= 80 > cuts[0].pieces["build"]
    assert all(cuts[1].pieces[name] < 80 for name in ("encode", "send", "unattributed"))
    assert cuts[1].cpu < 80 and cuts[1].span("PlanStore.view") >= 80
    assert cuts[1].pieces["encode"] > 0 and cuts[1].pieces["send"] > 0


def test_a_304_is_read_as_one_and_has_no_body(served):
    port, _probe, told = served
    told.etag = '"one"'
    first = speed_bridge.read_route(port, "plans", "1")
    again = speed_bridge.read_route(port, "plans", "2", first.etag)
    assert (first.status, first.etag, len(first.body) > 300_000) == (200, '"one"', True)
    assert (again.status, again.body) == (304, b"")


def test_an_answer_that_was_cut_short_is_no_read(served):
    port, _probe, told = served
    told.cut = 10
    with pytest.raises(OSError, match="ended after"):
        speed_bridge.read_route(port, "plans", "1")


def a_read(
    route: str = "plans", *, at: int = 0, took: int = 100 * MS, status: int = 200, body: object = None, number="1"
) -> Read:
    return Read(number, route, at, at + took // 2, at + took, status, None, json.dumps(body).encode())


def a_record(began: int = 10 * MS, ended: int = 90 * MS, **pieces: int) -> dict:
    return {
        "read": "1",
        "began_ns": began,
        "ended_ns": ended,
        "cpu_ns": 5 * MS,
        "groups": {},
        "pieces": pieces,
        "spans": {},
        "statements": {},
        "launches": {},
    }


def test_what_no_span_covers_has_a_label_of_its_own():
    cut = timeline(a_read(), a_record(build=50 * MS, encode=10 * MS, send=5 * MS))
    assert cut.pieces == {"arrive": 10, "build": 50, "encode": 10, "send": 5, "unattributed": 15, "deliver": 10}


@pytest.mark.parametrize(
    ("record", "why"),
    [
        (a_record(ended=120 * MS), "not inside"),
        (a_record(began=95 * MS), "not inside"),
        (a_record(build=70 * MS, send=20 * MS), "longer than the handler"),
    ],
)
def test_a_read_whose_marks_do_not_fit_is_a_gap_and_gets_no_pieces(record, why):
    assert why in timeline(a_read(), record)


# -- a stale answer ---------------------------------------------------------------------------


def changes_with(change: Change) -> Changes:
    found = Changes.__new__(Changes)
    found.pending, found.stale = {change.route: change}, []
    return found


def test_an_answer_without_the_change_is_stale_only_once_it_must_have_it():
    change = Change("plans", 1_000, lambda body: body == "new")
    held = changes_with(change)
    held.check(a_read(at=500, body="old"))  # it may still lag
    held.check(a_read("snapshot", at=2_000, body="old"))  # another route
    assert held.pending and not held.stale
    held.check(a_read(at=2_000, body="old"))
    assert len(held.stale) == 1 and not held.pending
    seen = changes_with(change)
    seen.check(a_read(at=2_000, body="new"))
    assert not seen.stale and not seen.pending


# -- the light list ------------------------------------------------------------------------------


def whole_plan(**more: object) -> dict:
    fields = {name: name for name in ("path", "directory", "synced_at", "followers", "has_page", "completed_at")}
    return {"key": "k1", **fields, "plan": {"title": "Soup"}, "view": {"progress": {"done": 1}}, **more}


def light(**more: object) -> dict:
    row = {name: value for name, value in whole_plan().items() if name not in ("plan", "view")}
    return {**row, "title": "Soup", "progress": {"done": 1}, **more}


@pytest.mark.parametrize(
    ("rows", "mapped", "lost", "bodies"),
    [
        ([light()], 1, 0, 0),
        ([light(followers=["other"], title="Stew")], 1, 2, 0),
        ([{name: value for name, value in light().items() if name != "completed_at"}], 1, 1, 0),
        ([], 0, len(speed_bridge.LIST_FIELDS), 0),
        ([whole_plan()], 1, 0, 1),  # a bridge from before the list
    ],
)
def test_the_light_list_is_held_to_the_plans_whole(rows, mapped, lost, bodies):
    assert speed_bridge.map_list({"plans": [whole_plan()]}, {"plans": rows}) == {
        "plans_mapped": mapped,
        "plan_fields_lost": lost,
        "plan_full_bodies": bodies,
    }


def test_a_title_is_found_in_either_answer_and_in_an_unchanged_one_there_is_none():
    assert [speed_bridge.title_in({"plans": [row]}, "path") for row in (light(), whole_plan())] == ["Soup", "Soup"]
    assert speed_bridge.title_in({"unchanged": True}, "path") is None


# -- the case, off a rack ------------------------------------------------------------------------


def a_trial(tmp_path: Path) -> speed_cases.Trial:
    return speed_cases.Trial(speed_bridge.CASE, 1, None, tmp_path / "private")  # type: ignore[arg-type]


def test_the_case_declares_the_four_routes_in_each_window_and_fails_on_a_gap_or_a_stale_read():
    names = {metric.name for metric in speed_bridge.CASE.metrics if metric.primary}
    assert {f"{route}_{window}" for route in speed_bridge.ROUTES for window in ("idle", "busy", "mutation")} <= names
    assert {f"{who}_cpu_{window}" for who in ("bridge", "children", "tmux") for window in speed_bridge.WINDOWS} <= names
    assert speed_bridge.CASE.must_be_zero == ("unlabelled_gaps", "stale_reads")
    assert speed_bridge.WINDOW_SECONDS == 40
    assert speed_cases.load_case("bridge") is speed_bridge.CASE


def profiled_page() -> tuple[SimpleNamespace, dict[str, dict]]:
    reads = [a_read(route, number=str(n)) for n, route in enumerate(speed_bridge.ROUTES)]
    revalidated = [a_read("worktree_state", status=304, number="9")]
    records = {read.number: a_record(build=50 * MS) for read in [*reads, *revalidated]}
    records["3"]["spans"] = {speed_bridge.CACHE_MISS: [1, 20 * MS, 20 * MS, MS]}
    records["1"]["spans"] = {"state_view": [1, 45 * MS, 5 * MS, 5 * MS]}
    page = SimpleNamespace(
        reads=reads,
        raw=[],
        revalidated=revalidated,
        listed=[],
        unchanged=[],
        of=lambda route: [read for read in reads if read.route == route],
    )
    return page, records


def spent_in(seconds: float, **launches: int) -> speed_bridge.Spent:
    spent = speed_bridge.Spent(seconds=seconds, bridge=2.0, children=6.0, tmux=1.0)
    spent.launches.update(launches)
    return spent


def test_the_profile_names_the_functions_tells_a_cold_read_and_says_what_sampling_missed(tmp_path):
    trial = a_trial(tmp_path)
    page, records = profiled_page()
    gained = {"GET /lead/state": {"launches": {"git status": 6, "tmux": 2, "ps": 1, "node": 1}, "cpu_ns": 1}}
    speed_bridge.report_profile(trial, page, spent_in(40, git=3, other=1), records, gained, 44)
    assert trial.counters["unlabelled_gaps"] == 0
    assert trial.samples["prof_state_view"] == [45.0]
    assert (trial.samples["worktree_state_cold"], trial.samples["worktree_state_unchanged"]) == ([50.0], [50.0])
    assert (trial.counters["worktree_reads"], trial.counters["worktree_misses"]) == (2, 1)
    assert [trial.counters[f"launched_{kind}"] for kind in speed_bridge.KINDS] == [6, 2, 1, 1]
    assert trial.counters["launched_by_sweep"] == 0
    assert trial.samples["launch_coverage"] == [pytest.approx(44.0)]  # 4 in 40 s, of 10 in 44 s
    assert all(len(trial.samples[f"{route}_{piece}"]) == 1 for route in speed_bridge.ROUTES for piece in speed_bridge.PIECES)


def test_a_read_the_bridge_never_noted_fails_the_run(tmp_path):
    trial = a_trial(tmp_path)
    page, records = profiled_page()
    del records["2"]
    speed_bridge.report_profile(trial, page, spent_in(40), records, {}, 40)
    assert trial.counters["unlabelled_gaps"] == 1
    assert any("unlabelled_gaps must be 0" in problem for problem in trial.problems())


def test_a_route_is_timed_only_with_its_reads_in_each_window_and_all_its_pieces():
    samples = {f"{route}_{window}": [1.0] * 20 for route in speed_bridge.ROUTES for window in speed_bridge.READ_WINDOWS}
    assert speed_bridge.routes_timed(samples) == 0
    samples |= {f"{route}_{piece}": [1.0] for route in speed_bridge.ROUTES for piece in speed_bridge.PIECES}
    assert speed_bridge.routes_timed(samples) == 4
    assert speed_bridge.routes_timed({**samples, "plans_busy": [1.0] * 19}) == 3
    assert speed_bridge.routes_timed({**samples, "snapshot_send": []}) == 3


def test_a_contract_nobody_counts_yet_is_not_reported_and_never_zero(tmp_path):
    counters = a_trial(tmp_path).counters
    assert all(counters[name] is None for name in speed_bridge.CONTRACT_COUNTERS)
    assert set(speed_probe.CONTRACTS) <= set(speed_bridge.CONTRACT_COUNTERS)


def test_only_what_came_between_two_totals_is_a_windows():
    def totals(git: int, calls: int) -> dict:
        notes = {"launches": {"git": git}, "statements": {}, "spans": {"tick": [calls, calls, calls, calls]}, "cpu_ns": calls}
        return {"contexts": {"lead-watcher": notes}}

    gained = speed_bridge.between(totals(5, 2), totals(9, 3))
    assert gained == {"lead-watcher": {"launches": {"git": 4}, "statements": {}, "spans": {"tick": [1, 1, 1, 1]}, "cpu_ns": 1}}
    assert speed_bridge.between(totals(5, 2), totals(5, 2)) == {}
    assert speed_bridge.between({"contexts": {}}, totals(5, 2))["lead-watcher"]["launches"] == {"git": 5}


def test_the_probe_goes_in_front_of_the_double_and_the_seal_stays():
    argv = speed_fixture.Product("/p/python", Path("/page"), "c", "d", {}).argv("up")
    assert speed_bridge.probed_argv(argv) == [*argv[:3], str(speed_bridge.PROBE), str(speed_fixture.REVIEW_DOUBLE), "up"]


def test_each_estimate_is_held_to_what_was_measured_and_one_without_a_number_says_so(tmp_path):
    samples = {"lead_state_busy": [100.0, 200.0, 300.0], "plans_bytes": [2_500_000.0], "bridge_cpu_busy": [250.0]}
    samples |= {"children_cpu_busy": [500.0], "noted_seconds": [50.0]}
    counters = {f"launched_{kind}": n for kind, n in zip(speed_bridge.KINDS, (60, 20, 10, 5))}
    block = speed_cases.new_block(speed_bridge.CASE, "linux-x86_64-8c", "a" * 40, "p", {})
    block.trials.append(speed_cases.TrialResult(run=1, samples=samples, counters=counters))
    lines = "\n".join(speed_bridge.estimate_lines(block))
    assert "/lead/state, time: 340 ms, worst 1900 -> 200.00 ms" in lines
    assert "/plans, size: 2300 KB -> 2500.00 KB" in lines
    assert "about 400 ms/s -> 750.00 ms/s" in lines
    assert "at least 128 -> 76.00" in lines and "git in 40 s: 50 -> 48.00" in lines
    assert "/snapshot, time: 50 ms -> not measured" in lines


def test_the_attribution_names_who_launched_what(tmp_path):
    trial = a_trial(tmp_path)
    page, records = profiled_page()
    gained = {"lead-watcher": {"launches": {"git status": 8}, "statements": {}, "spans": {}, "cpu_ns": 4_000_000_000}}
    gained["worktree-dirty"] = {"launches": {"git status": 250}, "statements": {}, "spans": {}, "cpu_ns": 0}
    speed_bridge.report_profile(trial, page, spent_in(40), records, gained, 40)
    assert (trial.counters["launched_by_sweep"], trial.counters["launched_git"]) == (250, 258)
    run = json.loads((tmp_path / "private" / "run-1-attribution.json").read_text())
    lines = "\n".join(speed_bridge.attribution_lines([run, run]))
    assert "lead-watcher: git status 8.0" in lines and "lead-watcher: 100.00 ms/s" in lines
    assert "state_view: 5.00 ms of its own (5.00 CPU), 45.00 with what it calls, 1.0 calls" in lines
