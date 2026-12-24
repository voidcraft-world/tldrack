"""`laya-lab study perf` (laya_lab/decision_perf.py) on a fake server with planted delays. No model loads, nothing takes the
gpu slot, and every text, time and price is invented. Times are only ever held to be at least what was planted: a busy
runner may add to them."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from laya_lab import cli, decision_export, decision_voters, infer, latency, machine_usage
from laya_lab import decision_perf as perf
from laya_bridge import rows
from tldrack import open_work

SECRET = "the operator's own words"
QUICK_S, SLOW_S = 0.005, 0.03


class Server:
    """A `/v1/systemone` server that answers one request at a time, `delay_s` after it is that one's turn."""

    def __init__(self, delay_s: float = QUICK_S) -> None:
        self.delay_s, self.states, self.asked, self.broken = delay_s, [], [], False
        turn, fake = threading.Lock(), self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with turn:
                    time.sleep(fake.delay_s)
                    fake.states.append(body["state"])
                    fake.asked.append(list(body["questions"]))
                data = json.dumps({"answers": {} if fake.broken else {q: {"noul": 0.4} for q in body["questions"]}}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        class Quiet(ThreadingHTTPServer):
            request_queue_size = 64
            daemon_threads = True

        self.http = Quiet(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()

    def entry(self, name: str) -> dict[str, str]:
        return {"name": name, "kind": "endpoint", "url": self.url, "revision": "invented"}

    def asks(self, *questions: str):
        known = perf.decisions.known_questions(perf.DATASET)
        return [(perf.Member(decision_voters.Loopback(self.entry("fake"))), {q: known[q] for q in questions or ("q",)})]


@pytest.fixture
def server():
    made = []

    def make(delay_s: float = QUICK_S) -> Server:
        made.append(Server(delay_s))
        return made[-1]

    yield make
    for one in made:
        one.http.shutdown()
        one.http.server_close()


class Planted:
    """A `Machine` whose counters are lists: each read takes the next figure, and the last one stays."""

    def __init__(self, usages=(None,), joules=(None,), busy=(None,), idle_w=None) -> None:
        self._usages, self._joules, self._busy, self.idle_w = list(usages), list(joules), list(busy), idle_w

    @staticmethod
    def _next(left):
        return left.pop(0) if len(left) > 1 else left[0]

    def usage(self, _pids):
        return self._next(self._usages)

    def gpu_joules(self):
        return self._next(self._joules)

    def gpu_busy(self):
        return self._next(self._busy)

    def load(self):
        return 0.25

    def free_gb(self):
        return 12.0

    def read_idle(self):
        pass


def texts(n: int) -> list[perf.Text]:
    return [perf.Text(f"Invented turn {i}.", None) for i in range(n)]


def config(server: Server, **over) -> dict:
    return {
        "name": "invented",
        "voters": [server.entry("small"), server.entry("large")],
        "question_sets": {"alone": ["q"], "pair": ["q", "read"]},
        "systems": [
            {"name": "one", "asks": [["small", "alone"]], "win_rule": {"invented": {"misses": [1, 20], "checked": [7.5, 30]}}},
            {"name": "both", "asks": [["small", "alone"], ["large", "pair"]], "passes_on": 0.5},
        ],
        "requests": 4,
        "starts": 1,
        "arrivals": 3,
        **over,
    }


# ── figures ───────────────────────────────────────────────────────────────────


def test_percentiles():
    found = perf.spread([*range(100, 0, -1), 1000])
    assert found == {"n": 101, "mean_ms": 59.9, "p50_ms": 51.0, "p90_ms": 91.0, "p99_ms": 100.0, "max_ms": 1000.0}
    assert perf.spread([])["p99_ms"] is None and perf.spread([7.0])["p99_ms"] == 7.0


def test_a_request_is_timed_whole_and_the_warm_ones_are_not(server):
    slow = server(SLOW_S)
    found = perf.unloaded(perf.asking(slow.asks()), texts(5), Planted(), [])
    assert (found["load_per_core"], found["free_gb"]) == (0.25, 12.0)
    assert found["n"] == 5 and len(slow.states) == 5 + perf.WARM
    assert found["p50_ms"] >= 1000 * SLOW_S and found["max_ms"] >= found["p99_ms"] >= found["p90_ms"] >= found["p50_ms"]
    again = perf.repeated(perf.asking(slow.asks()), texts(2))
    assert again["n"] == 2 and slow.states[-4:] == ["Invented turn 0."] * 2 + ["Invented turn 1."] * 2


def test_two_models_cost_their_sum_in_turn_and_the_slower_one_at_once(server):
    small, large = server(SLOW_S), server(3 * SLOW_S)
    asks = [*small.asks(), *large.asks("q", "read")]
    in_turn = perf.unloaded(perf.asking(asks), texts(3), Planted(), [])
    with perf.ThreadPoolExecutor(2) as pool:
        began = time.perf_counter()
        perf.ask_at_once(pool, asks, texts(1)[0])
        at_once = time.perf_counter() - began
    assert in_turn["p50_ms"] >= 4000 * SLOW_S and at_once >= 3 * SLOW_S
    assert large.asked[-1] == ["q", "read"]


def test_a_cascade_sends_its_share_of_turns_on(server):
    small, large = server(), server()
    whole = perf.passing(10, 0.3)
    assert sum(whole) == 3 and whole == perf.passing(10, 0.3)
    perf.unloaded(perf.asking([*small.asks(), *large.asks()], [False] * 4), texts(4), Planted(), [])
    assert len(small.states) == 4 + perf.WARM and not large.states


def test_energy_is_the_process_and_the_gpu_above_idle():
    before, after = machine_usage.Usage(10, 20, 1.0, 5.0), machine_usage.Usage(12, 30, 3.0, 9.0)
    with perf.metered(Planted([before, after], [100.0, 150.0], [0.5], idle_w=0.0), [1]) as used:
        time.sleep(0.02)
    assert used["joules"] == 54.0 and used["gpu_busy"] == 0.5 and used["cpu_cores"] > 0
    with perf.metered(Planted([before, after], [100.0, 100.1], [None], idle_w=1000.0), [1]) as used:
        time.sleep(0.02)
    assert used["joules"] == 4.0 and used["gpu_busy"] is None, "less than idle is nothing, never a refund"


@pytest.mark.parametrize(
    "machine",
    [
        Planted([None], [1.0, 2.0], idle_w=0.0),
        Planted([machine_usage.Usage(1, 1, 1, None)], [1.0, 2.0], idle_w=0.0),
        Planted([machine_usage.Usage(1, 1, 1, 1.0)], [None], idle_w=0.0),
        Planted([machine_usage.Usage(1, 1, 1, 1.0)], [1.0, 2.0], idle_w=None),
    ],
)
def test_energy_that_is_not_reported_is_none(machine):
    with perf.metered(machine, [1]) as used:
        pass
    assert used["joules"] is None


def test_the_memory_of_a_real_process_and_of_none():
    hold = "import sys; held = bytearray(b'x') * 60_000_000; print('ready', flush=True); sys.stdin.read()"
    proc = subprocess.Popen([sys.executable, "-c", hold], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert proc.stdout.readline().strip() == b"ready"
        found = machine_usage.usage_of([proc.pid])
        assert found.peak_mb >= found.memory_mb * 0.99 and 60 <= found.memory_mb < 1000 and found.cpu_s > 0
        both = machine_usage.usage_of([proc.pid, os.getpid()])
        assert both.memory_mb > found.memory_mb
    finally:
        proc.communicate(b"")
    assert machine_usage.usage_of([proc.pid]) is None and machine_usage.usage_of([]) is None
    assert perf.memory_of(perf.Machine(), []) == {}


# ── the texts and the arrivals ────────────────────────────────────────────────


def decided(at: str, chars: int, ms: int = 100, **more) -> dict:
    state = (SECRET * 60)[:chars]
    question = {"id": "q", "choice": "yes", "p": 0.5, "alternatives": []}
    return {
        "v": 1,
        "kind": "decision",
        "id": f"{at[:10].replace('-', '')}T{at[11:19].replace(':', '')}-{chars:012x}",
        "at": at,
        "ms": ms,
        "state": state,
        "state_hash": rows.state_digest(state),
        "decisions": [question],
        **more,
    }


@pytest.fixture
def ledger_rows(lab, monkeypatch):
    """Four decisions: two far apart, then two a second apart."""
    found = [
        decided(at, chars) for at, chars in
        (("2026-12-20T10:00:00Z", 100), ("2026-12-20T11:00:00Z", 200), ("2026-12-20T11:00:01Z", 300), ("2026-12-20T11:00:21Z", 50))
    ]  # fmt: skip
    monkeypatch.setattr(latency.ledger, "surfaces", lambda _base: ("agent_open_work",))
    monkeypatch.setattr(latency.ledger, "iter_rows", lambda _base, _surface, since=None: iter(found))
    return lab.base


def test_the_replay_reads_times_and_lengths_and_no_text(ledger_rows):
    found = perf.arrivals_of(ledger_rows, datetime(2026, 12, 21, tzinfo=timezone.utc))
    assert [one.chars for one in found] == [100, 200, 300, 50]
    assert all(isinstance(value, (int, float)) for one in found for value in one)
    came = perf.busiest(found, 3)
    assert [one.at_s for one in came] == [0.0, 1.0, 1.0 + perf.GAP_CAP_S], "the busiest stretch, its long gap cut"
    assert [one.chars for one in came] == [200, 300, 50]
    assert perf.busiest(found, 100)[0].chars == 100 and perf.busiest([], 5) == []


def test_a_text_is_picked_by_length_and_not_twice_while_others_are_left():
    pool = [perf.Text("x" * n, None) for n in (10, 20, 1000)]
    assert [len(text.state) for text in perf.texts_like(pool, [12, 12, 12, 900])] == [10, 20, 1000, 1000]
    drawn = perf.lengths_like([5, 1, 9, 7], 8)
    assert sorted(drawn) == [1, 1, 5, 5, 7, 7, 9, 9] and drawn == perf.lengths_like([5, 1, 9, 7], 8)


# ── the replay ────────────────────────────────────────────────────────────────


def arriving(n: int, every_s: float = 0.0) -> list[perf.Arrival]:
    return [perf.Arrival(i * every_s, 10) for i in range(n)]


def test_turns_that_come_together_wait_in_line(server):
    slow = server(SLOW_S)
    found = perf.replay(perf.asking(slow.asks()), arriving(5), texts(5), lambda: None)
    assert (found["n"], found["of"], found["stopped"]) == (5, 5, None)
    assert found["max_ms"] >= 5000 * SLOW_S, "the last of five waited for the other four"


def test_a_slow_live_rack_stops_the_replay_and_a_busy_one_does_not(server):
    fake, looks = server(), []

    def pressure():
        looks.append(1)
        return ("slow", "live verdicts take 900 ms, past 300 ms") if len(looks) > 3 else (infer.IN_FLIGHT, "one in flight")

    found = perf.replay(perf.asking(fake.asks()), arriving(400, 0.02), texts(400), pressure, poll_s=0.05)
    assert found["stopped"] == "live verdicts take 900 ms, past 300 ms"
    assert 0 < found["n"] < found["of"] == 400 and len(fake.states) == found["n"], "what was asked is answered, no more is"


def test_a_failed_answer_is_not_a_time(server):
    fake = server()
    fake.broken = True
    with pytest.raises(ValueError, match="incomplete answer set"):
        perf.replay(perf.asking(fake.asks()), arriving(1), texts(1), lambda: None)


# ── the config ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"extra": 1}, "nothing else"),
        ({"requests": 0}, "requests is 1 to"),
        ({"voters": []}, "no voters"),
        ({"voters": [{"name": "away", "kind": "hosted", "model": "example/m"}]}, "away is hosted"),
        ({"question_sets": {"alone": ["nope"]}}, "not a list of known questions"),
        ({"question_sets": {"alone": ["q", "q"]}}, "asks a question twice"),
        ({"systems": []}, "no systems"),
        ({"systems": [{"name": "x", "asks": [["small", "other"]]}]}, "pairs of this config"),
        ({"systems": [{"name": "x", "asks": [["small", "alone"], ["small", "pair"]]}]}, "asks a voter twice"),
        ({"systems": [{"name": "x", "asks": [["small", "alone"]], "passes_on": 0.5}]}, "a share of its turns"),
        ({"systems": [{"name": "x", "asks": [["small", "alone"]], "win_rule": {"b": {"misses": 3}}}]}, "each \\[count, of\\]"),
    ],
)
def test_a_config_says_what_is_wrong_with_it(server, change, error):
    with pytest.raises(ValueError, match=error):
        perf.check_config(config(server(), **change))


def test_a_voter_and_a_question_set_are_the_runs_own(server):
    fake = server()
    good = config(fake)
    assert [system.name for system in perf.check_config(good, good)["systems"]] == ["one", "both"]
    with pytest.raises(ValueError, match="small is another voter"):
        perf.check_config(good, {**good, "voters": [{**fake.entry("small"), "revision": "other"}]})
    with pytest.raises(ValueError, match="alone is another set"):
        perf.check_config(good, {**good, "question_sets": {"alone": ["read"]}})
    rules = {"voters": [{"name": "rules", "kind": "rules"}], "systems": [{"name": "x", "asks": [["rules", "pair"]]}]}
    with pytest.raises(ValueError, match="more than the served question"):
        perf.check_config({**good, **rules})


# ── the command ───────────────────────────────────────────────────────────────


@pytest.fixture
def study(server, lab, monkeypatch, tmp_path):
    """`laya-lab study perf` on fake servers, with its units in real processes. However busy the runner is, it is quiet here."""
    monkeypatch.setattr(perf, "QUIET_LOAD", 1000.0)
    monkeypatch.setenv(perf.paths.DATA_ENV, str(lab.base.parent))
    fake = server()
    path = tmp_path / "finalists.json"

    def go(*argv: str, **over) -> int:
        path.write_text(json.dumps(config(fake, **over)))
        return cli.main(["study", "perf", "--run", "invented1", "--config", str(path), *argv])

    return SimpleNamespace(go=go, server=fake, folder=lab.base / "evals" / "decisions" / "invented1")


def test_the_command_measures_each_unit_writes_both_files_and_goes_on_where_it_stopped(study, capsys):
    assert study.go() == 0
    out = capsys.readouterr().out
    assert "| one | 1/20, 7.5/30 |" in out and "| both | – |" in out
    report = json.loads((study.folder / perf.REPORT_FILE).read_text())
    assert [name.split(" ")[0] for name in report["units"]] == ["small", "large", "system"]
    both = report["systems"]["both"]
    assert both["unloaded"]["n"] == both["at_once"]["n"] == 4 and both["cold_start"]["ms"] > 0
    assert both["cost"]["100000"]["machine_s"] == pytest.approx(both["unloaded"]["mean_ms"] * 100, abs=0.1)
    assert both["memory"] == {} and both["unloaded"]["joules_each"] is None, "a server that cannot be read is not measured"

    public = decision_export.read_perf(study.folder, decision_export.machine_label())
    assert set(public) == {"small", "large"} and set(public["large"]["latency"]) == {"alone", "pair"}
    assert set(public["small"]["latency"]["alone"]) == {"mean_ms", "p50_ms", "p90_ms", "p99_ms"}

    asked = len(study.server.states)
    assert study.go() == 0 and len(study.server.states) == asked, "a finished study asks nothing"
    study.server.broken = True
    assert study.go(requests=5) == perf.FAILED, "another plan is measured again, and a failure is said"
    assert "not measured: incomplete answer set" in capsys.readouterr().out
    study.server.broken = False
    assert study.go(requests=5) == 0, "and tried again"


def timed_at(load: float | None, **more) -> dict:
    new = {**perf.spread([10.0]), "load_per_core": load, "free_gb": 9.0}
    start = {"cold_start_ms": 5000.0, "load_per_core": load, "free_gb": 9.0}
    return {"voters": {"small": start}, "sets": {"alone": {"new": new}}, "systems": {}, "memory": {}, **more}


def test_a_busy_latency_is_marked_kept_from_the_public_file_and_taken_again(study, monkeypatch, capsys):
    monkeypatch.setattr(perf, "QUIET_LOAD", 0.5)
    plan = {"voters": [study.server.entry("small")], "systems": [{"name": "one", "asks": [["small", "alone"]]}]}
    plan["question_sets"] = {"alone": ["q"]}
    key = json.dumps([[["small", "alone"]], 1.0])
    answers = [timed_at(load, systems={key: {}}) for load in (1.5, 2.0)] + [
        {"failed": "no room"},
        timed_at(0.2, systems={key: {}}),
    ]
    monkeypatch.setattr(perf, "run_unit", lambda _unit, _device: answers.pop(0))

    def now() -> tuple[float, dict]:
        public = json.loads((study.folder / "perf.json").read_text())["voters"]["small"]["latency"]
        return json.loads((study.folder / perf.REPORT_FILE).read_text())["systems"]["one"]["unloaded"]["load_per_core"], public

    assert study.go(**plan) == 0 and now() == (1.5, {}) and "10.0 * | 10.0 * | 1.50, 9.0" in capsys.readouterr().out
    assert study.go(**plan) == 0 and len(answers) == 3, "a busy result is a result, until it is asked for again"
    assert study.go("--busy", **plan) == 0 and now()[0] == 1.5, "a busier one does not replace it"
    assert study.go("--busy", **plan) == 0 and now()[0] == 1.5, "nor does a failure"
    assert study.go("--busy", **plan) == 0 and now()[0] == 0.2 and set(now()[1]) == {"alone"}
    assert study.go("--busy", **plan) == 0 and not answers, "a quiet one is done"


def test_every_figure_has_its_own_mark_and_an_unknown_load_is_not_a_quiet_one(monkeypatch):
    monkeypatch.setattr(perf, "QUIET_LOAD", 0.5)
    config = {"systems": [perf.System("one", [["small", "alone"]], 1.0, {})]}
    parts = {config["systems"][0].key: {"loaded": {**perf.spread([700.0]), "of": 1, "stopped": None, "load_per_core": 0.9}}}
    quiet, unknown = timed_at(0.2, systems=parts), timed_at(None)
    row = perf.table_lines(perf.summary_of(config, {"small": quiet, "small · start 1": unknown}), {})[2]
    assert "| 10.0 | 10.0 | 0.20, 9.0 | – | 700, 700 * |" in row and "| 5.0 |" in row, (
        "a quiet start is there, so it alone counts"
    )
    assert perf.load_of(quiet) == 0.9 and perf.load_of(unknown) == float("inf")
    assert perf.is_better(quiet, unknown) and not perf.is_better(unknown, quiet)
    only = perf.table_lines(perf.summary_of(config, {"small": {**unknown, "systems": parts}}), {})[2]
    assert "| 10.0 * | 10.0 * | –, 9.0 |" in only and "| 5.0 * |" in only
    voters = {"voters": [{"name": "small"}]}
    assert "cold_start_ms" not in perf.public_part(voters, {"small": unknown}, "here")["voters"]["small"]


def test_models_that_do_not_fit_together_are_not_loaded(monkeypatch):
    small, large = ({"name": f"kev-{size}", "kind": "kev", "size": size} for size in ("0.8b", "4b"))
    unit = perf.Unit([{"name": "laya", "kind": "laya", "model": "served"}, small, large], None, {})
    assert perf.room_for(unit) == pytest.approx(6.0 + 13.0 + 1.6)
    monkeypatch.setattr(perf.kev_server, "available_memory_gb", lambda: 14.0)
    monkeypatch.setattr(perf, "opened", lambda *_args: pytest.fail("a model was loaded"))
    with pytest.raises(perf.kev_server.KevRefused, match="needs 20.6 GB of memory and 14.0 is available: 6.6 GB short"):
        perf.measure(unit, None, "auto", machine=Planted(), pressure=lambda: None, say=print)


def test_the_gpu_is_given_back_between_voters(study, monkeypatch):
    """Two starts and the voter itself are one turn, and the next voter waits its own."""
    seen = []
    laya = [{"name": name, "kind": "laya", "model": "english"} for name in ("first", "second")]
    monkeypatch.setattr(infer, "HELD", {})
    monkeypatch.setattr(perf, "GIVE_WAY_S", 0.0)
    monkeypatch.setattr(perf, "run_unit", lambda unit, _device: seen.append(infer.HELD["gpu"].lock) or {"failed": "invented"})
    systems = [{"name": "one", "asks": [["first", "alone"]]}]
    assert study.go(voters=laya, systems=systems, starts=2) == perf.FAILED
    assert len(seen) == 4 and seen[0] is seen[1] and seen[2] is seen[3] and seen[1] is not seen[2] and "gpu" not in infer.HELD


def test_the_ledgers_texts_reach_no_model_and_no_file(study, ledger_rows, monkeypatch):
    monkeypatch.setattr(
        perf, "arrivals_of", lambda base, real=perf.arrivals_of: real(base, datetime(2026, 12, 21, tzinfo=timezone.utc))
    )
    assert study.go() == 0
    report = (study.folder / perf.REPORT_FILE).read_text()
    assert json.loads(report)["systems"]["one"]["loaded"]["of"] == 3
    assert SECRET not in report and not any(SECRET in json.dumps(state) for state in study.server.states)


def test_what_stops_the_command_is_said(study, capsys):
    assert study.go(systems=[]) == perf.FAILED
    assert "study perf: perf config: no systems" in capsys.readouterr().out
    assert cli.main(["study", "perf", "--run", "invented1", "--config", "/nowhere.json"]) == perf.FAILED
    study.folder.mkdir(parents=True)
    (study.folder / perf.REPORT_FILE).write_text('{"hardware": "another-1c", "units": {}}')
    assert study.go() == perf.FAILED and "was measured on 'another-1c'" in capsys.readouterr().out


def test_a_unit_ends_with_the_process_that_started_it(server):
    slow = server(5.0)
    unit = perf.Unit([slow.entry("fake")])
    out, into = os.pipe()
    argv = [sys.executable, "-m", "laya_lab.decision_perf", "-1", str(into), "cpu"]
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, pass_fds=[into])
    os.close(into)
    proc.stdin.write(json.dumps(unit._asdict()).encode() + b"\n")
    proc.stdin.close()
    assert proc.wait(30) == perf.FAILED
    with os.fdopen(out) as said:
        assert said.read() == ""


def test_a_unit_works_under_the_slot_its_parent_holds(monkeypatch, lab):
    monkeypatch.setenv(perf.paths.DATA_ENV, str(lab.base.parent))
    monkeypatch.setattr(infer, "HELD", {})
    monkeypatch.setattr(infer.GpuGuard, "TAKEN", {})
    held = infer.hold_slot("gpu", "mps", 1.0)
    child = (
        "import sys; from laya_lab import infer; infer.GpuGuard.adopt(int(sys.argv[1]));"
        "taken = infer.hold_slot('gpu', 'mps', 1.0); print(taken.reentered, 'gpu' in infer.HELD, flush=True); sys.stdin.read()"
    )
    argv = [sys.executable, "-c", child, str(held.lock.fileno())]
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, pass_fds=[held.lock.fileno()])
    try:
        assert proc.stdout.readline().split() == [b"True", b"True"], "it neither waits for its parent nor forgets to pause"
        assert held.release()
        with pytest.raises(infer.lease_seam.LeaseRefused):  # the child still runs under it
            infer.FileLock.take(lab.base / infer.GpuGuard.LOCK_NAME, "another", wait_s=0)
    finally:
        proc.communicate(b"")
    assert infer.FileLock.take(lab.base / infer.GpuGuard.LOCK_NAME, "another", wait_s=5).release()


def test_a_hosted_price_is_what_was_billed(tmp_path):
    spend = decision_voters.Spend(decision_voters.spend_path(tmp_path))
    for usd in (0.00001, 0.00003):
        spend.settle(spend.hold("example/m", 0.002), "example/m", usd)
    spend.hold("example/m", 0.002)
    assert perf.hosted_prices(tmp_path) == {"example/m": {"requests": 2, "usd_1000": 0.02, "usd_100000": 2.0}}
    assert perf.hosted_prices(tmp_path / "none") == {}


def test_the_question_it_replays_is_the_served_one():
    assert perf.decisions.WORK.question is open_work.OPEN_WORK_QUESTION
