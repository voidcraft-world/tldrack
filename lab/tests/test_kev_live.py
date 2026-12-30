"""Kev as a quiet reader of live turns (laya_lab/kev_live.py): which turns it answers, when it gives way, and what is left when
it ends. Every text and number is invented. A fake `kev.serve` answers, through the real command line, `BOOTSTRAP` and
voter, so the processes here are real and no model runs."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone

import pytest

from laya_lab import cli, decision_shadow, decision_voters, infer, kev_live, kev_server, lease, shadow, siblings
from laya_bridge import kev_votes, lab_files, paths, study
from laya_bridge.ledger import Ledger

from conftest import decide, synthetic
from test_kev_server import FAKE_SERVE, FAKE_UVICORN, gone

CHECKPOINT = "voters/kev-invented"
#: The fake's p for a text: any fixed function of it that the test can repeat.
P_OF = "(sum(body['state'].encode()) % 97 + 1) / 100"
WEIGHTS = [0.4, 1.3]


def p_of(state: str) -> float:
    return float(eval(P_OF, {"body": {"state": state}, "sum": sum}))  # noqa: S307  (the constant above)


@pytest.fixture(autouse=True)
def sealed(lab, tmp_path, monkeypatch):
    """This test's store is the one the gpu lock is in, and the machine has room."""
    monkeypatch.setenv(paths.DATA_ENV, str(tmp_path / "data"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setattr(infer, "HELD", {})
    monkeypatch.setattr(infer.GpuGuard, "TAKEN", {})
    monkeypatch.setattr(kev_server, "free_disk_gb", lambda _path: 100.0)
    monkeypatch.setattr(kev_server, "available_memory_gb", lambda: 64.0)
    monkeypatch.setattr(kev_server, "STOP_TIMEOUT_S", 1.0)
    monkeypatch.setattr(kev_server, "ensure_checkout", lambda base, _say=print, **_how: kev_server.checkout_dir(base))


@pytest.fixture
def frozen(lab) -> decision_shadow.Finalist:
    """A frozen `kev-0.8b-tuned` over an invented checkpoint, and all that a start needs on disk."""
    size = kev_server.SIZES["0.8b"]
    lab.path(f"{CHECKPOINT}/head.pt").write_bytes(b"invented")
    lab.path(f"{CHECKPOINT}/adapter_config.json").write_text(json.dumps({"base_model_name_or_path": size.base}))
    weights = kev_server._snapshot(size.base, size.base_revision)
    weights.mkdir(parents=True)
    (weights / "a.safetensors").touch()
    (weights / "model.safetensors.index.json").write_text(json.dumps({"weight_map": {"x": "a.safetensors"}}))
    checkout = kev_server.checkout_dir(lab.base)
    for path in (checkout / "kev" / "__init__.py", checkout / ".venv" / "bin" / "x"):
        path.parent.mkdir(parents=True)
        path.touch()
    (checkout / ".venv" / "bin" / "python").symlink_to(sys.executable)
    (checkout / "kev" / "serve.py").write_text(FAKE_SERVE.replace('"noul": 0.9', f'"noul": {P_OF}'), encoding="utf-8")
    (checkout / "uvicorn.py").write_text(FAKE_UVICORN, encoding="utf-8")
    fake(lab, "ok")
    unsaid = decision_voters.UNSTATED
    identity = {
        "revision": decision_voters.folder_digest(lab.base / CHECKPOINT),
        "runtime": f"kev-{unsaid}@{kev_server.KEV_COMMIT[:12]}",
        "precision": unsaid,
        "device": unsaid,
    }
    decision_shadow.write_finalists(
        lab.base,
        kev_votes.FINALISTS_ID,
        frozen_voters=[{"name": "tuned", "kind": "kev", "folder": CHECKPOINT, "asked": ["q"], "identity": identity}],
        finalists=[
            {
                "name": kev_votes.FINALIST,
                "rule": "stack",
                "columns": ["tuned:q"],
                "learned": {"weights": WEIGHTS},
                "temperature": None,
                "cut": 0.5,
            }
        ],
    )
    [finalist] = decision_shadow.read_finalists(lab.base, kev_votes.FINALISTS_ID).finalists
    return finalist


def fake(lab, mode: str) -> None:
    (kev_server.checkout_dir(lab.base) / "FAKE").write_text(mode, encoding="utf-8")


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


Open = Callable[[], kev_live.Reader]


@pytest.fixture
def opened(lab, frozen) -> Iterator[Open]:
    """`opened()` is a reader whose first look has loaded Kev. Whatever a test leaves in memory is stopped after it."""
    made: list[kev_live.Reader] = []

    def make() -> kev_live.Reader:
        made.append(kev_live.Reader(lab.base, kev_live.Ending(), clock=Clock()))
        made[-1].tick()
        return made[-1]

    yield make
    for reader in made:
        reader.unload()


def pairs(lab) -> list[dict]:
    found, code = lab_files.read_kev_live(lab.base)
    assert code in ("ok", "missing")
    return found


def status(lab) -> tuple[str, str | None]:
    found = lab_files.read_kev_status(lab.base)
    assert found is not None
    return found["state"], found["why"]


def pid_of(reader: kev_live.Reader) -> int:
    assert reader.client is not None
    [pid] = reader.client.pids()
    return pid


def ticks(reader: kev_live.Reader, n: int = 6) -> None:
    for _ in range(n):
        reader.tick()


# ── which turns, and what is written ──────────────────────────────────────────


def test_a_new_turn_gives_one_row_and_an_old_one_none(lab, opened):
    decide(lab, synthetic("before", 3))
    reader = opened()
    ticks(reader)
    assert pairs(lab) == [] and status(lab) == ("on", None)
    [new] = decide(lab, synthetic("after", 1))
    ticks(reader)
    [row] = pairs(lab)
    assert row["decision_id"] == new and (row["served_p"], row["served_done_threshold"]) == (0.8, 0.3)
    assert row["finalist"] == kev_votes.FINALIST and row["cut"] == 0.5 and row["ms"] >= 0
    written = paths.kev_live_path(lab.base).read_text() + paths.kev_live_status_path(lab.base).read_text()
    assert "synthetic closing" not in written, "no text"


def test_the_frozen_finalists_answer_is_the_same_through_this_path(lab, frozen, opened):
    reader = opened()
    texts = synthetic("turn", 3)
    decide(lab, texts)
    states = {live.decision_id: live.state for live in shadow.live_states(lab.base, decision_shadow.decisions.WORK, None)[0]}
    ticks(reader)
    found = {row["decision_id"]: row["p"] for row in pairs(lab)}
    straight = decision_shadow.answers_of(frozen, {"tuned": {"q": [p_of(state) for state in states.values()]}})
    assert found == dict(zip(states, straight, strict=True)) and len(set(straight)) > 1
    assert straight != [p_of(state) for state in states.values()], "the rule learned something, so skipping it would show"


def test_a_burst_keeps_the_newest(lab, opened):
    reader = opened()
    ids = decide(lab, synthetic("burst", kev_live.QUEUE_MAX + 5))
    ticks(reader, kev_live.QUEUE_MAX + 5)
    # One second holds the whole burst, and `live_states` orders a second by id.
    assert [row["decision_id"] for row in pairs(lab)] == sorted(ids)[-kev_live.QUEUE_MAX :]


def test_a_row_that_lands_after_a_later_one_is_still_read(lab, opened):
    reader = opened()
    reader._floor -= timedelta(minutes=5)
    reader._since = reader._floor
    late = Ledger(lambda: lab.base, clock=lambda: datetime.now(timezone.utc) - timedelta(seconds=20))
    decide(lab, synthetic("later", 1))
    ticks(reader)
    decide(lab, synthetic("earlier", 1), book=late)
    ticks(reader)
    assert len(pairs(lab)) == 2


def test_a_turn_the_blind_study_holds_is_not_asked(lab, opened, monkeypatch):
    reader = opened()
    decide(lab, synthetic("drawn", 1))
    [live] = shadow.live_states(lab.base, decision_shadow.decisions.WORK, None)[0]
    monkeypatch.setattr(kev_live.source, "require_study", lambda *_a: study.Study(held=frozenset({live.key})))
    monkeypatch.setattr(decision_shadow, "reply_of", lambda *_a: pytest.fail("it was asked"))
    ticks(reader)
    assert pairs(lab) == []


def test_it_says_so_when_the_rack_asks_another_question(lab, opened):
    reader = opened()
    decide(lab, synthetic("turn", 1), question_version=5)
    ticks(reader)
    state, why = status(lab)
    assert pairs(lab) == [] and state == "on" and "another question" in str(why)


def test_the_oldest_pairs_go_when_the_file_is_full(lab, opened, monkeypatch):
    reader = opened()
    monkeypatch.setattr(lab_files, "KEV_LIVE_CAP_BYTES", 2000)  # three quarters are written, and a half is kept
    ids: list[str] = []
    # A second each: turns of one second have no order.
    start = datetime.now(timezone.utc)
    book = Ledger(lambda: lab.base, clock=lambda: start + timedelta(seconds=len(ids)))
    for i in range(6):
        ids += decide(lab, synthetic(f"turn {i}", 1), book=book)
        ticks(reader, 2)
    held = {row["decision_id"] for row in pairs(lab)}
    assert ids[-1] in held and ids[0] not in held and paths.kev_live_path(lab.base).stat().st_size <= 1500


def test_a_pair_file_that_is_a_link_is_left_alone(lab, opened):
    reader = opened()
    target = lab.path("elsewhere.jsonl")
    target.write_text("kept\n")
    paths.kev_live_path(lab.base).symlink_to(target)
    decide(lab, synthetic("turn", 1))
    ticks(reader)
    assert target.read_text() == "kept\n" and status(lab)[0] == "failed"


# ── giving way ────────────────────────────────────────────────────────────────


def other_process(code: str, **env: str) -> subprocess.Popen[str]:
    path = os.pathsep.join([str(siblings.REPO / "lab"), str(siblings.REPO / "lab" / "tests")])
    return subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": path, **env},
    )


#: A lab job: it takes the gpu slot, says whether Kev (argv 1) was gone by then, and keeps the slot until stdin closes.
JOB = """
import os, sys
from laya_lab import infer
infer.KEV_LEAVES_S = 20
infer.hold_device("mps")
try: os.kill({pid}, 0); gone = False
except ProcessLookupError: gone = True
print(gone, flush=True)
sys.stdin.read()
"""


@pytest.mark.parametrize("leased", [False, True])
def test_a_lab_job_finds_kevs_memory_free_and_kev_comes_back_after(lab, opened, tmp_path, leased):
    from test_lease_hold import INVENTED_LEASE

    reader = opened()
    pid = pid_of(reader)
    (tmp_path / "invented_lease.py").write_text(INVENTED_LEASE)
    env = {lease.MODULE_ENV: str(tmp_path / "invented_lease.py")} if leased else {}
    with other_process(JOB.format(pid=pid), **env) as job:
        assert job.stdin is not None and job.stdout is not None
        deadline = time.monotonic() + 20
        while reader.client is not None and time.monotonic() < deadline:
            reader.tick()
            time.sleep(0.05)
        assert job.stdout.readline() == "True\n", "Kev was gone before the job could measure the memory"
        assert gone(pid) and status(lab) == ("paused", None)
        decide(lab, synthetic("while paused", 2))
        ticks(reader)
        assert reader.client is None and pairs(lab) == []
        job.stdin.close()
        job.wait(20)
    ticks(reader)
    assert status(lab) == ("asleep", None) and pairs(lab) == [], "what ended meanwhile is never caught up"
    [new] = decide(lab, synthetic("after", 1))
    ticks(reader)
    assert [row["decision_id"] for row in pairs(lab)] == [new] and status(lab) == ("on", None)


def test_a_job_that_comes_while_kev_loads_stops_the_load(lab, frozen, opened, monkeypatch):
    fake(lab, "slow")  # never ready
    looks = iter([False, False, False])
    monkeypatch.setattr(infer, "gpu_is_taken", lambda _base: next(looks, True))
    started = []
    real = kev_server.start
    monkeypatch.setattr(kev_server, "start", lambda *args: started.append(real(*args)) or started[-1])
    reader = opened()
    assert gone(started[0].proc.pid) and reader.client is None and status(lab) == ("paused", None)
    assert not infer.FileLock.is_held(lab.base / infer.KEV_LOCK_NAME)


def test_it_never_holds_the_gpu_slot(lab, opened):
    opened()
    assert infer.HELD == {} and not infer.gpu_is_taken(lab.base)
    assert infer.FileLock.is_held(lab.base / infer.KEV_LOCK_NAME)


def test_a_reader_that_does_not_leave_costs_a_job_a_wait_only(lab, opened, monkeypatch, capsys):
    opened()
    monkeypatch.setattr(infer, "KEV_LEAVES_S", 0.0)
    assert infer.hold_device("mps").release()
    assert "still in memory: kev-live.lock is held by Kev beside Laya" in capsys.readouterr().err


def test_nothing_is_asked_while_the_live_rack_wants_the_gpu(lab, opened):
    reader = opened()
    reader.pressure = lambda: (infer.IN_FLIGHT, "a live verdict is in flight")
    decide(lab, synthetic("turn", 1))
    ticks(reader)
    assert pairs(lab) == []
    reader.pressure = lambda: None
    ticks(reader)
    assert len(pairs(lab)) == 1


def test_it_unloads_after_no_turns_and_loads_on_the_next(lab, opened):
    reader = opened()
    pid = pid_of(reader)
    reader.clock.now = kev_live.IDLE_S - 1
    reader.tick()
    assert not gone(pid)
    reader.clock.now = kev_live.IDLE_S
    reader.tick()
    found = lab_files.read_kev_status(lab.base)
    assert gone(pid) and found is not None and (found["state"], found["memory_bytes"]) == ("asleep", 0)
    decide(lab, synthetic("turn", 1))
    ticks(reader)
    assert len(pairs(lab)) == 1 and pid_of(reader) != pid


def test_short_of_memory_says_so_and_tries_once_a_turn(lab, opened, monkeypatch):
    tries = []
    monkeypatch.setattr(kev_server, "available_memory_gb", lambda: tries.append(1) or 4.0)
    reader = opened()
    ticks(reader)
    state, why = status(lab)
    assert state == "short_of_memory" and "2.0 GB short" in str(why) and len(tries) == 1
    decide(lab, synthetic("turn", 3))
    ticks(reader)
    assert len(tries) == 2 and pairs(lab) == [], "one burst, one try"
    monkeypatch.setattr(kev_server, "available_memory_gb", lambda: 64.0)
    ticks(reader)
    assert reader.client is None, "free memory alone starts nothing"
    decide(lab, synthetic("later", 1))
    ticks(reader)
    assert status(lab) == ("on", None) and len(pairs(lab)) == 1


def test_a_kev_that_ends_by_itself_is_started_by_the_next_turn(lab, opened):
    reader = opened()
    os.kill(pid_of(reader), signal.SIGKILL)
    assert reader.client is not None
    reader.client.server.proc.wait(10)
    reader.tick()
    assert status(lab) == ("failed", "Kev ended by itself")
    decide(lab, synthetic("turn", 1))
    ticks(reader)
    assert status(lab) == ("on", None) and len(pairs(lab)) == 1


def test_a_kev_that_does_not_answer_is_given_up(lab, opened, monkeypatch):
    reader = opened()
    monkeypatch.setattr(reader.client, "predict", lambda *_a: {"answers": {}})
    decide(lab, synthetic("turn", kev_live.STRIKES))
    ticks(reader)
    assert reader.client is None and status(lab)[0] == "failed" and pairs(lab) == []


# ── only the frozen one ───────────────────────────────────────────────────────


def test_a_changed_checkpoint_is_refused_before_anything_starts(lab, frozen, monkeypatch):
    lab.path(f"{CHECKPOINT}/head.pt").write_bytes(b"another")
    monkeypatch.setattr(kev_server, "start", lambda *_a: pytest.fail("it started"))
    with pytest.raises(kev_live.Refused, match="not the one that was frozen"):
        kev_live.Reader(lab.base, kev_live.Ending())


def test_a_server_of_another_identity_is_stopped_and_refused(lab, frozen, opened, monkeypatch):
    monkeypatch.setattr(kev_server, "KEV_COMMIT", "0" * 40)
    seen = []
    real = kev_server.start
    monkeypatch.setattr(kev_server, "start", lambda *args: seen.append(real(*args)) or seen[-1])
    with pytest.raises(kev_live.Refused, match="another runtime"):
        opened()
    assert gone(seen[0].proc.pid)


def test_what_would_have_to_be_downloaded_is_refused(lab, frozen, opened, monkeypatch):
    monkeypatch.setattr(kev_server, "weights_cached", lambda _target: False)
    monkeypatch.setattr(kev_server, "ensure_checkout", lambda *_a, **_k: pytest.fail("it fetched"))
    with pytest.raises(kev_live.Refused, match="not on this machine whole"):
        opened()


def test_the_command_line_reaches_it(monkeypatch):
    monkeypatch.setattr(kev_live, "run", lambda _base: 0)
    monkeypatch.setattr(kev_server, "run", lambda *_a: pytest.fail("`live` is no target"))
    assert cli.main(list(kev_votes.READER_ARGS)) == 0


# ── the end ───────────────────────────────────────────────────────────────────

#: The real command in a process of its own, with this file's stand-ins for the machine.
COMMAND = """
import sys
from laya_lab import cli, kev_server, latency
kev_server.free_disk_gb = lambda _path: 100.0
kev_server.available_memory_gb = lambda: 64.0
kev_server.ensure_checkout = lambda base, _say=print, **_how: kev_server.checkout_dir(base)
latency.serve_pids = list
sys.exit(cli.main(["kev", "live"]))
"""
#: What the plugin is to it: a parent that holds its stdin.
PARENT = f"""
import subprocess, sys, time
reader = subprocess.Popen([sys.executable, "-c", {COMMAND!r}], stdin=subprocess.PIPE)
print(reader.pid, flush=True)
time.sleep(60)
"""


def until(what: Callable[[], object], seconds: float = 30.0) -> None:
    deadline = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.05)


def is_on(lab, pid: int) -> bool:
    found = lab_files.read_kev_status(lab.base)
    return found is not None and (found["state"], found["pid"]) == ("on", pid)


def kev_pid(lab) -> int:
    """The fake server's own word for who it is."""
    env = json.loads((kev_server.checkout_dir(lab.base) / "env.json").read_text())
    return int(env["FAKE_PID"])


@pytest.fixture
def says_its_pid(lab, frozen) -> None:
    serve = kev_server.checkout_dir(lab.base) / "kev" / "serve.py"
    serve.write_text(serve.read_text().replace("json.dumps(dict(os.environ))", "json.dumps({'FAKE_PID': os.getpid()})"))


@pytest.mark.parametrize("how", ["stdin", "SIGTERM"])
def test_told_to_end_it_stops_kev_and_exits_with_0(lab, says_its_pid, how):
    with other_process(COMMAND) as reader:
        until(lambda: is_on(lab, reader.pid))
        [new] = decide(lab, synthetic("turn", 1))
        until(lambda: pairs(lab))
        kev = kev_pid(lab)
        assert [row["decision_id"] for row in pairs(lab)] == [new] and not gone(kev)
        if how == "stdin":
            assert reader.stdin is not None
            reader.stdin.close()
        else:
            reader.send_signal(signal.SIGTERM)
        assert reader.wait(20) == 0 and gone(kev)


def test_told_to_end_while_kev_loads_it_does_not_wait_for_it(lab, says_its_pid):
    fake(lab, "slow")
    with other_process(COMMAND) as reader:
        until((kev_server.checkout_dir(lab.base) / "env.json").exists)
        assert reader.stdin is not None
        reader.stdin.close()
        assert reader.wait(20) == 0 and gone(kev_pid(lab))


@pytest.mark.parametrize("killed", ["parent", "reader"])
def test_a_dead_parent_leaves_no_process(lab, says_its_pid, killed):
    with other_process(PARENT) as parent:
        assert parent.stdout is not None
        reader = int(parent.stdout.readline())
        until(lambda: is_on(lab, reader))
        kev = kev_pid(lab)
        assert not gone(kev)
        os.kill(parent.pid if killed == "parent" else reader, signal.SIGKILL)
        until(lambda: gone(kev))
        if killed == "parent":
            until(lambda: gone(reader))
        parent.kill()


def test_a_second_reader_waits_for_the_first_and_gives_up(lab, frozen, monkeypatch):
    held = infer.FileLock.take(lab.base / kev_live.READER_LOCK_NAME, "the first")
    monkeypatch.setattr(kev_live, "READER_WAIT_S", 0.0)
    monkeypatch.setattr(kev_live.Ending, "watch_stdin", lambda _self: None)
    assert kev_live.run(lab.base) == kev_live.FAILED
    held.release()


def test_a_refusal_ends_with_3_and_its_reason_in_the_status(lab, frozen, monkeypatch):
    decision_shadow.finalists_path(lab.base, kev_votes.FINALISTS_ID).unlink()
    monkeypatch.setattr(kev_live.Ending, "watch_stdin", lambda _self: None)
    assert kev_live.run(lab.base) == kev_votes.EXIT_REFUSED
    state, why = status(lab)
    assert state == "failed" and "finalists-main.json" in str(why)
