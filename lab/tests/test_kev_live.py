"""Kev in batches (laya_lab/kev_live.py): which turns wait, when a batch starts, when it gives way, and what is left when it
ends. Every text, time and reading is invented. A fake `kev.serve` answers, through the real command line, `BOOTSTRAP` and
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
from laya_lab.machine_usage import Room
from laya_bridge import files, kev_votes, lab_files, paths, study, votes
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


#: What most tests take for a batch, so that they need few turns.
BATCH = 3
ROOMY = Room(free_gb=12.0, pressure=1, load=0.8)


class World:
    """An invented Mac with an invented clock. Kev has been switched on for as long as it exists."""

    def __init__(self, lab) -> None:
        self.lab, self.seconds, self.reads = lab, 0.0, ROOMY
        self.start = datetime.now(timezone.utc) - timedelta(minutes=5)
        self.book = Ledger(lambda: lab.base, clock=self.now)
        self.made: list[kev_live.Reader] = []
        votes.press(lab.base, "kev", True, self.start)

    def clock(self) -> float:
        return self.seconds

    def now(self) -> datetime:
        return self.start + timedelta(seconds=self.seconds)

    def later(self, **how_long: float) -> None:
        self.seconds += timedelta(**how_long).total_seconds()

    def end(self, prefix: str, n: int = 1, **row) -> list[str]:
        """`n` turns end, a second apart: the turns of one second have no order."""
        ids = []
        for text in synthetic(prefix, n):
            self.later(seconds=1)
            ids += decide(self.lab, [text], book=self.book, **row)
        return ids

    def reader(self) -> kev_live.Reader:
        """A reader that has not looked yet."""
        made = kev_live.Reader(self.lab.base, kev_live.Ending(), clock=self.clock, now=self.now, room=lambda: self.reads)
        self.made.append(made)
        return made

    def ticks(self, reader: kev_live.Reader, n: int = 12) -> None:
        """Time passes as the reader asks for."""
        for _ in range(n):
            self.seconds += reader.tick()

    def until_loaded(self, reader: kev_live.Reader) -> int:
        """Kev's pid, once a batch has it in memory and before its first turn is asked."""
        self.ticks(reader, 1)
        return pid_of(reader)


@pytest.fixture
def world(lab, frozen, monkeypatch) -> Iterator[World]:
    """Whatever a test leaves in memory is stopped after it."""
    monkeypatch.setattr(kev_live, "BATCH_TURNS", BATCH)
    found = World(lab)
    yield found
    for reader in found.made:
        reader.unload()


@pytest.fixture
def loads(monkeypatch) -> list[kev_server.KevServer]:
    """Every start of Kev."""
    seen: list[kev_server.KevServer] = []
    real = kev_server.start
    monkeypatch.setattr(kev_server, "start", lambda *args: seen.append(real(*args)) or seen[-1])
    return seen


def answered(lab) -> list[str]:
    """The decisions Kev answered, in the order it did."""
    found, code = lab_files.read_kev_live(lab.base)
    assert code in ("ok", "missing")
    return [row["decision_id"] for row in found]


def said(lab) -> dict:
    found = lab_files.read_voter_status(lab.base, "kev")
    assert found is not None
    return found


def status(lab) -> tuple[str, str | None]:
    return said(lab)["state"], said(lab)["why"]


def pid_of(reader: kev_live.Reader) -> int:
    assert reader.client is not None
    [pid] = reader.client.pids()
    return pid


# ── when a batch starts, and what is written ──────────────────────────────────


def test_nothing_loads_before_the_batch_is_full(lab, world, loads):
    reader = world.reader()
    world.ticks(reader)
    assert status(lab) == ("waiting_for_batch", None) and said(lab)["waiting"] == 0
    first = world.end("turn", BATCH - 1)
    world.ticks(reader)
    assert loads == [] and answered(lab) == [] and said(lab)["waiting"] == BATCH - 1
    ids = first + world.end("one more")
    world.ticks(reader)
    assert answered(lab) == ids, "oldest first"
    assert len(loads) == 1 and gone(loads[0].proc.pid) and reader.client is None
    last = said(lab)
    assert (last["state"], last["why"], last["waiting"], last["memory_bytes"]) == ("waiting_for_batch", None, 0, 0)
    assert last["last_vote_at"] is not None
    assert not infer.FileLock.is_held(lab.base / infer.KEV_LOCK_NAME)


def test_the_batch_the_brief_asks_for():
    assert kev_live.BATCH_TURNS == 50
    assert timedelta(hours=2) == kev_live.BATCH_WAIT and timedelta(hours=6) == kev_live.LOAD_LAPSES
    assert kev_live.NEED_GB > kev_live.PEAK_GB


def test_one_turn_that_waited_two_hours_is_a_batch(lab, world, loads):
    reader = world.reader()
    [turn] = world.end("turn")
    world.later(hours=1, minutes=59)
    world.ticks(reader, 1)
    assert loads == []
    world.later(minutes=1)
    world.ticks(reader)
    assert answered(lab) == [turn] and gone(loads[0].proc.pid)


def test_a_row_holds_both_answers_and_no_text(lab, world):
    world.end("turn", BATCH)
    world.ticks(world.reader())
    row = lab_files.read_kev_live(lab.base)[0][0]
    assert (row["served_p"], row["served_done_threshold"]) == (0.8, 0.3)
    assert row["finalist"] == kev_votes.FINALIST and row["cut"] == 0.5 and row["ms"] >= 0
    written = paths.kev_live_path(lab.base).read_text() + paths.kev_live_status_path(lab.base).read_text()
    assert "synthetic closing" not in written


def test_the_frozen_finalists_answer_is_the_same_through_this_path(lab, frozen, world):
    world.end("turn", BATCH)
    states = {live.decision_id: live.state for live in shadow.live_states(lab.base, decision_shadow.decisions.WORK, None)[0]}
    world.ticks(world.reader())
    found = {row["decision_id"]: row["p"] for row in lab_files.read_kev_live(lab.base)[0]}
    straight = decision_shadow.answers_of(frozen, {"tuned": {"q": [p_of(state) for state in states.values()]}})
    assert found == dict(zip(states, straight, strict=True)) and len(set(straight)) > 1
    assert straight != [p_of(state) for state in states.values()], "the rule learned something, so skipping it would show"


def test_while_it_votes_the_status_counts_down(lab, world):
    world.end("turn", BATCH)
    reader = world.reader()
    world.until_loaded(reader)
    assert (said(lab)["state"], said(lab)["waiting"]) == ("voting", BATCH) and said(lab)["memory_bytes"] > 0
    world.ticks(reader, 1)
    assert (said(lab)["state"], said(lab)["waiting"]) == ("voting", BATCH - 1)


# ── which turns wait ──────────────────────────────────────────────────────────


def test_a_turn_from_before_the_switch_is_never_answered(lab, world, loads):
    before = Ledger(lambda: lab.base, clock=lambda: world.start - timedelta(seconds=1))
    decide(lab, synthetic("before", BATCH), book=before)
    reader = world.reader()
    world.later(hours=9)
    world.ticks(reader)
    assert loads == [] and said(lab)["waiting"] == 0
    ids = world.end("after", BATCH)
    world.ticks(reader)
    assert answered(lab) == ids


def test_off_and_on_again_starts_afresh(lab, world, loads):
    reader = world.reader()
    world.end("first time on", BATCH - 1)
    world.ticks(reader, 1)
    votes.press(lab.base, "kev", False)
    world.end("while off", BATCH)
    world.ticks(reader)
    assert loads == [] and said(lab)["waiting"] == 0 and status(lab) == ("waiting_for_batch", "Kev is switched off")
    world.later(seconds=1)
    votes.press(lab.base, "kev", True, world.now())
    ids = world.end("on again", BATCH)
    world.ticks(reader)
    assert answered(lab) == ids


@pytest.mark.parametrize("settings", ["{", '{"kev_live": "yes"}', "{}"])
def test_a_switch_that_does_not_read_is_off(lab, world, loads, settings):
    world.end("turn", BATCH)
    paths.lab_settings_path(lab.base).write_text(settings)
    world.ticks(world.reader())
    assert loads == [] and said(lab)["waiting"] == 0
    assert paths.lab_settings_path(lab.base).read_text() == settings


def test_a_switch_left_on_by_an_older_version_counts_from_now(lab, world, loads):
    world.end("before", BATCH)
    paths.lab_settings_path(lab.base).write_text('{"kev_live": true, "decision_shadow": "main"}')
    world.ticks(world.reader())
    held = json.loads(paths.lab_settings_path(lab.base).read_text())
    assert held["kev_live"] is True and held["decision_shadow"] == "main" and "kev_live_since" in held
    assert loads == [] and said(lab)["waiting"] == 0


def test_a_restart_loses_no_turn_and_repeats_none(lab, world, loads):
    ids = world.end("turn", BATCH + 2)
    first = world.reader()
    world.until_loaded(first)
    world.ticks(first, 2)
    assert answered(lab) == ids[:2]
    first.unload()
    ids += world.end("while it was down")
    world.ticks(world.reader())
    assert answered(lab) == ids and len(loads) == 2


def test_a_row_of_another_kev_is_no_answer_of_this_one(lab, frozen, world):
    ids = world.end("turn", BATCH)
    world.ticks(world.reader())
    path = paths.kev_live_path(lab.base)
    files.replace_whole(path, path.read_bytes().replace(frozen.fingerprint.encode(), b"0" * 16))
    world.ticks(world.reader())
    assert answered(lab) == ids + ids


def test_a_turn_that_lands_after_a_later_one_still_waits(lab, world):
    reader = world.reader()
    ids = world.end("later", BATCH - 1)
    world.ticks(reader, 1)
    late = Ledger(lambda: lab.base, clock=lambda: world.start + timedelta(seconds=1))
    [earlier] = decide(lab, synthetic("earlier", 1), book=late)
    world.ticks(reader)
    assert sorted(answered(lab)) == sorted([*ids, earlier])


def forget(lab, ids: list[str]) -> None:
    """The ledger drops its oldest rows."""
    path = lab.base / paths.LEDGER_DIRNAME / "agent_open_work.jsonl"
    lines = path.read_text().splitlines(keepends=True)
    path.write_text("".join(line for line in lines if not any(turn in line for turn in ids)))


def test_a_turn_whose_text_aged_out_is_counted_and_let_go(lab, world):
    reader = world.reader()
    old, kept = world.end("old", 2), world.end("kept", 2)
    world.reads = ROOMY._replace(free_gb=1.0)
    world.ticks(reader, 1)
    assert said(lab)["waiting"] == 4
    forget(lab, old)
    world.ticks(reader, 1)
    assert (said(lab)["waiting"], said(lab)["dropped"]) == (2, 2)
    # The count outlives the reader, and not the switch.
    again = world.reader()
    world.ticks(again, 1)
    assert said(lab)["dropped"] == 2
    world.reads = ROOMY
    world.later(hours=2)
    world.ticks(again)
    assert answered(lab) == kept and said(lab)["dropped"] == 2
    votes.press(lab.base, "kev", False)
    votes.press(lab.base, "kev", True, datetime.now(timezone.utc) + timedelta(seconds=2))
    world.ticks(again, 1)
    assert said(lab)["dropped"] == 0


def test_a_ledger_that_does_not_read_for_a_moment_drops_nothing(lab, world):
    reader = world.reader()
    world.end("turn", BATCH - 1)
    world.ticks(reader, 1)
    path = lab.base / paths.LEDGER_DIRNAME / "agent_open_work.jsonl"
    whole = path.read_text()
    path.write_text("")
    world.ticks(reader, 1)
    assert (said(lab)["waiting"], said(lab)["dropped"]) == (BATCH - 1, 0)
    path.write_text(whole)
    world.ticks(reader, 1)
    assert (said(lab)["waiting"], said(lab)["dropped"]) == (BATCH - 1, 0)


def test_what_a_full_file_dropped_is_not_answered_again(lab, world, monkeypatch):
    monkeypatch.setattr(lab_files, "KEV_LIVE_CAP_BYTES", 4000)  # it is cut to a half at three quarters
    reader = world.reader()
    ids = []
    for i in range(4):
        ids += world.end(f"batch {i}", BATCH)
        world.ticks(reader)
    held = answered(lab)
    assert held == ids[-len(held) :] and len(held) < len(ids) and paths.kev_live_path(lab.base).stat().st_size <= 3000
    for again in (reader, world.reader()):
        world.later(hours=9)
        world.ticks(again)
        assert answered(lab) == held and said(lab)["waiting"] == 0


def test_a_turn_the_blind_study_holds_is_in_no_count_and_not_asked(lab, world, monkeypatch):
    ids = world.end("turn", BATCH + 1)
    [held, *_] = shadow.live_states(lab.base, decision_shadow.decisions.WORK, None)[0]
    monkeypatch.setattr(kev_live.source, "require_study", lambda *_a: study.Study(held=frozenset({held.key})))
    reader = world.reader()
    world.until_loaded(reader)
    assert said(lab)["waiting"] == BATCH
    world.ticks(reader)
    assert answered(lab) == ids[1:]


def test_a_turn_drawn_into_a_study_during_the_batch_is_not_asked(lab, world, monkeypatch):
    ids = world.end("turn", BATCH)
    reader = world.reader()
    world.until_loaded(reader)
    last = shadow.live_states(lab.base, decision_shadow.decisions.WORK, None)[0][-1]
    monkeypatch.setattr(kev_live.source, "require_study", lambda *_a: study.Study(held=frozenset({last.key})))
    world.ticks(reader)
    assert answered(lab) == ids[:-1] and reader.client is None


def test_a_study_that_cannot_be_read_stops_every_question(lab, world, loads, monkeypatch):
    def refuse(*_a):
        raise SystemExit("invented")

    monkeypatch.setattr(kev_live.source, "require_study", refuse)
    world.end("turn", BATCH)
    world.ticks(world.reader())
    assert loads == [] and said(lab)["waiting"] == 0 and "blind study" in str(status(lab)[1])


def test_it_says_so_when_the_rack_asks_another_question(lab, world, loads):
    world.end("turn", BATCH, question_version=5)
    world.ticks(world.reader())
    state, why = status(lab)
    assert loads == [] and state == "waiting_for_batch" and "another question" in str(why)


def test_answers_that_cannot_be_read_end_it(lab, world, loads):
    target = lab.path("elsewhere.jsonl")
    target.write_text("kept\n")
    paths.kev_live_path(lab.base).parent.mkdir(exist_ok=True)
    paths.kev_live_path(lab.base).symlink_to(target)
    world.end("turn", BATCH)
    with pytest.raises(kev_live.Refused, match="cannot be kept"):
        world.ticks(world.reader())
    assert target.read_text() == "kept\n" and loads == []


# ── room on the Mac ───────────────────────────────────────────────────────────


def test_a_full_mac_waits_for_as_long_as_it_is_full_and_then_catches_up(lab, world, loads):
    world.reads = ROOMY._replace(free_gb=4.5)
    ids = world.end("turn", BATCH)
    reader = world.reader()
    world.ticks(reader)
    assert status(lab) == ("waiting_for_mac", "Kev needs 8.0 GB of memory and 4.5 GB is free")
    world.later(days=3)
    ids += world.end("days later", 2)
    world.ticks(reader)
    assert loads == [] and (said(lab)["state"], said(lab)["waiting"]) == ("waiting_for_mac", BATCH + 2)
    world.reads = ROOMY
    world.ticks(reader)
    assert answered(lab) == ids and len(loads) == 1 and gone(loads[0].proc.pid)


@pytest.mark.parametrize(
    ("reads", "why"),
    [
        (ROOMY._replace(pressure=2), "This Mac is short of memory"),
        (ROOMY._replace(free_gb=None), "This Mac's free memory cannot be read"),
        (ROOMY._replace(pressure=None), "This Mac's free memory cannot be read"),
    ],
)
def test_memory_in_trouble_or_not_known_never_lapses(lab, world, loads, reads, why):
    world.reads = reads
    world.end("turn", BATCH)
    reader = world.reader()
    world.later(days=3)
    world.ticks(reader)
    assert loads == [] and status(lab) == ("waiting_for_mac", why)


def test_a_busy_processor_waits_for_six_hours_and_no_longer(lab, world, loads):
    world.reads = ROOMY._replace(load=2.2)
    ids = world.end("turn", BATCH)
    reader = world.reader()
    world.ticks(reader)
    assert loads == [] and status(lab) == (
        "waiting_for_mac",
        "The processor is busy: a load of 2.2 per core, and Kev waits for 1.5",
    )
    world.later(hours=5, minutes=50)
    world.ticks(reader, 1)
    assert loads == []
    world.later(minutes=10)
    world.ticks(reader)
    assert answered(lab) == ids


def test_a_short_disk_waits_too(lab, world, loads, monkeypatch):
    monkeypatch.setattr(kev_server, "free_disk_gb", lambda _path: 1.0)
    world.end("turn", BATCH)
    world.ticks(world.reader())
    assert loads == [] and status(lab)[0] == "waiting_for_mac" and "free disk" in str(status(lab)[1])


def test_memory_taken_between_the_look_and_the_load_is_waited_for(lab, world, loads, monkeypatch):
    monkeypatch.setattr(kev_server, "available_memory_gb", lambda: 4.0)
    ids = world.end("turn", BATCH)
    reader = world.reader()
    world.ticks(reader)
    assert loads == [] and status(lab)[0] == "waiting_for_mac" and "2.0 GB short" in str(status(lab)[1])
    monkeypatch.setattr(kev_server, "available_memory_gb", lambda: 64.0)
    world.ticks(reader)
    assert answered(lab) == ids


def test_a_mac_that_runs_short_during_a_batch_gets_kevs_memory_back(lab, world, loads):
    ids = world.end("turn", BATCH)
    reader = world.reader()
    world.until_loaded(reader)
    world.ticks(reader, 1)
    world.reads = ROOMY._replace(pressure=2)
    world.ticks(reader, 1)
    assert gone(loads[0].proc.pid) and status(lab) == ("waiting_for_mac", "This Mac is short of memory")
    world.reads = ROOMY
    world.ticks(reader, 3)
    assert len(loads) == 1, "Kev may have been what was too much: not again at once"
    world.later(seconds=kev_live.SHORT_S)
    world.ticks(reader)
    assert answered(lab) == ids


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
def test_a_lab_job_finds_kevs_memory_free_and_the_batch_goes_on_after(lab, world, loads, tmp_path, leased):
    from test_lease_hold import INVENTED_LEASE

    ids = world.end("turn", BATCH + 1)
    reader = world.reader()
    pid = world.until_loaded(reader)
    world.ticks(reader, 2)
    (tmp_path / "invented_lease.py").write_text(INVENTED_LEASE)
    env = {lease.MODULE_ENV: str(tmp_path / "invented_lease.py")} if leased else {}
    quiet, reader.pressure = reader.pressure, lambda: (infer.IN_FLIGHT, "so that the job comes before the batch is over")
    with other_process(JOB.format(pid=pid), **env) as job:
        assert job.stdin is not None and job.stdout is not None
        deadline = time.monotonic() + 20
        while reader.client is not None and time.monotonic() < deadline:
            reader.tick()  # and the invented clock stands still
            time.sleep(0.05)
        assert job.stdout.readline() == "True\n", "Kev was gone before the job could measure the memory"
        reader.pressure = quiet
        assert gone(pid) and status(lab) == ("waiting_for_mac", "A lab job has the GPU")
        ids += world.end("while the job runs")
        world.ticks(reader)
        assert reader.client is None and answered(lab) == ids[:2] and said(lab)["waiting"] == BATCH
        job.stdin.close()
        job.wait(20)
    world.ticks(reader)
    assert answered(lab) == ids and len(loads) == 2 and gone(loads[1].proc.pid)
    assert status(lab) == ("waiting_for_batch", None)


def test_the_rest_of_a_batch_needs_no_new_start(lab, world, monkeypatch):
    """Two turns are no batch, but they are what is left of one."""
    ids = world.end("turn", BATCH)
    reader = world.reader()
    world.until_loaded(reader)
    world.ticks(reader, 1)
    monkeypatch.setattr(infer, "gpu_is_taken", lambda _base: True)
    world.ticks(reader, 2)
    assert reader.client is None and answered(lab) == ids[:1]
    monkeypatch.setattr(infer, "gpu_is_taken", lambda _base: False)
    world.ticks(reader)
    assert answered(lab) == ids


def test_a_job_that_comes_while_kev_loads_stops_the_load(lab, world, loads, monkeypatch):
    fake(lab, "slow")  # never ready
    looks = iter([False, False, False])
    monkeypatch.setattr(infer, "gpu_is_taken", lambda _base: next(looks, True))
    world.end("turn", BATCH)
    reader = world.reader()
    world.ticks(reader, 1)
    assert gone(loads[0].proc.pid) and reader.client is None and status(lab) == ("waiting_for_mac", "A lab job has the GPU")
    assert not infer.FileLock.is_held(lab.base / infer.KEV_LOCK_NAME)


def test_it_never_holds_the_gpu_slot(lab, world):
    world.end("turn", BATCH)
    world.until_loaded(world.reader())
    assert infer.HELD == {} and not infer.gpu_is_taken(lab.base)
    assert infer.FileLock.is_held(lab.base / infer.KEV_LOCK_NAME)


def test_a_reader_that_does_not_leave_costs_a_job_a_wait_only(lab, world, monkeypatch, capsys):
    world.end("turn", BATCH)
    world.until_loaded(world.reader())
    monkeypatch.setattr(infer, "KEV_LEAVES_S", 0.0)
    assert infer.hold_device("mps").release()
    assert "still in memory: kev-live.lock is held by Kev beside Laya" in capsys.readouterr().err


def test_a_verdict_goes_first_between_two_turns(lab, world, loads):
    ids = world.end("turn", BATCH)
    reader = world.reader()
    world.until_loaded(reader)
    world.ticks(reader, 1)
    quiet, reader.pressure = reader.pressure, lambda: (infer.IN_FLIGHT, "a live verdict is in flight")
    world.ticks(reader, 3)
    assert answered(lab) == ids[:1] and reader.client is not None, "a verdict takes a moment: Kev stays"
    reader.pressure = quiet
    world.ticks(reader)
    assert answered(lab) == ids and len(loads) == 1


def test_no_batch_starts_while_a_verdict_is_answered(lab, world, loads):
    world.end("turn", BATCH)
    reader = world.reader()
    reader.pressure = lambda: (infer.IN_FLIGHT, "a live verdict is in flight")
    world.ticks(reader)
    assert loads == []


def test_kev_does_not_stay_in_memory_while_verdicts_are_slow(lab, world, loads):
    ids = world.end("turn", BATCH)
    reader = world.reader()
    world.until_loaded(reader)
    world.ticks(reader, 1)
    quiet, reader.pressure = reader.pressure, lambda: ("slow", "live verdicts take 900 ms")
    world.ticks(reader, int(kev_live.GIVE_WAY_S / kev_live.POLL_S) + 2)
    assert gone(loads[0].proc.pid) and status(lab) == (
        "waiting_for_mac",
        "The live rack goes first: live verdicts take 900 ms",
    )
    world.ticks(reader)
    assert len(loads) == 1
    reader.pressure = quiet
    world.ticks(reader)
    assert answered(lab) == ids


# ── a Kev that fails ──────────────────────────────────────────────────────────


def end_kev(reader: kev_live.Reader) -> None:
    os.kill(pid_of(reader), signal.SIGKILL)
    assert reader.client is not None
    reader.client.server.proc.wait(10)


def test_a_kev_that_ends_by_itself_is_tried_again_later(lab, world, loads):
    ids = world.end("turn", BATCH)
    reader = world.reader()
    world.until_loaded(reader)
    end_kev(reader)
    world.ticks(reader, 3)
    assert status(lab) == ("waiting_for_mac", "Kev is tried again in 10 minutes: Kev ended by itself") and len(loads) == 1
    world.later(minutes=10)
    world.ticks(reader)
    assert answered(lab) == ids


def test_a_kev_that_keeps_failing_ends_the_reader(lab, world, loads):
    fake(lab, "crash")
    world.end("turn", BATCH)
    reader = world.reader()
    with pytest.raises(kev_live.Refused, match="4 times in a row: .*invented crash"):
        for _ in range(10):
            world.ticks(reader, 2)
            world.later(hours=2)
    assert len(loads) == 4


def test_an_answer_forgets_the_failures_before_it(lab, world):
    reader = world.reader()
    for i in range(len(kev_live.AGAIN_S) + 2):
        world.end(f"batch {i}", BATCH)
        world.later(hours=2)
        world.until_loaded(reader)
        world.ticks(reader, 1)
        end_kev(reader)
        world.ticks(reader, 1)
    assert reader.failures == 1


def test_a_turn_kev_does_not_answer_is_asked_twice_and_holds_up_nothing(lab, world, loads, monkeypatch):
    ids = world.end("turn", BATCH)
    real, asked = decision_shadow.reply_of, []

    def reply(client, voter, live):
        asked.append(live.decision_id)
        if live.decision_id == ids[0]:
            raise ValueError("invented")
        return real(client, voter, live)

    monkeypatch.setattr(decision_shadow, "reply_of", reply)
    reader = world.reader()
    world.ticks(reader)
    assert asked == ids and answered(lab) == ids[1:] and gone(loads[0].proc.pid)
    assert said(lab)["waiting"] == 1 and len(loads) == 1, "not again at once"
    world.later(hours=2)
    world.ticks(reader)
    assert asked == [*ids, ids[0]] and said(lab)["waiting"] == 0
    world.later(hours=2)
    world.ticks(reader)
    assert len(loads) == 2
    monkeypatch.setattr(decision_shadow, "reply_of", real)
    world.ticks(world.reader())
    assert answered(lab) == [*ids[1:], ids[0]], "a new reader tries it again"


def test_a_kev_that_answers_nothing_is_given_up(lab, world, loads, monkeypatch):
    world.end("turn", kev_live.STRIKES + 1)
    reader = world.reader()
    world.until_loaded(reader)
    monkeypatch.setattr(reader.client, "predict", lambda *_a: {"answers": {}})
    world.ticks(reader, kev_live.STRIKES)
    assert reader.client is None and gone(loads[0].proc.pid) and answered(lab) == []
    assert "did not answer" in str(status(lab)[1])


def test_an_answer_that_cannot_be_saved_is_not_lost(lab, world, monkeypatch):
    ids = world.end("turn", BATCH)
    reader = world.reader()
    world.until_loaded(reader)

    def full(*_a):
        raise OSError("no space left")

    with monkeypatch.context() as patch:
        patch.setattr(kev_live, "save", full)
        world.ticks(reader, 1)
    assert reader.client is None and "could not be saved" in str(status(lab)[1]) and said(lab)["waiting"] == BATCH
    world.later(minutes=10)
    world.ticks(reader)
    assert answered(lab) == ids


# ── only the frozen one ───────────────────────────────────────────────────────


def test_a_changed_checkpoint_is_refused_before_anything_starts(lab, frozen, loads):
    lab.path(f"{CHECKPOINT}/head.pt").write_bytes(b"another")
    with pytest.raises(kev_live.Refused, match="not the one that was frozen"):
        kev_live.Reader(lab.base, kev_live.Ending())
    assert loads == []


def test_a_server_of_another_identity_is_stopped_and_refused(lab, world, loads, monkeypatch):
    monkeypatch.setattr(kev_server, "KEV_COMMIT", "0" * 40)
    world.end("turn", BATCH)
    with pytest.raises(kev_live.Refused, match="another runtime"):
        world.ticks(world.reader())
    assert gone(loads[0].proc.pid) and answered(lab) == []


def test_what_would_have_to_be_downloaded_is_refused_at_the_start(lab, world, monkeypatch):
    monkeypatch.setattr(kev_server, "weights_cached", lambda _target: False)
    monkeypatch.setattr(kev_server, "ensure_checkout", lambda *_a, **_k: pytest.fail("it fetched"))
    with pytest.raises(kev_live.Refused, match="not on this machine whole"):
        world.reader()


def test_the_command_line_reaches_it(monkeypatch):
    monkeypatch.setattr(kev_live, "run", lambda _base: 0)
    monkeypatch.setattr(kev_server, "run", lambda *_a: pytest.fail("`live` is no target"))
    assert cli.main(list(kev_votes.READER_ARGS)) == 0


# ── the end ───────────────────────────────────────────────────────────────────

#: The real command in a process of its own, with this file's stand-ins for the machine. One turn is a batch, and the live
#: rack wants the gpu for as long as Kev is in memory, so Kev stays there until the reader is told to end.
COMMAND = """
import sys
from laya_lab import cli, infer, kev_server, latency, machine_usage
machine_usage.room = lambda: machine_usage.Room(12.0, 1, 0.8)
from laya_lab import kev_live
kev_live.BATCH_TURNS, kev_live.LOOK_S, kev_live.GIVE_WAY_S = 1, 0.05, 600.0
class Pressure(latency.LivePressure):
    def __call__(self):
        return (infer.IN_FLIGHT, "invented") if infer.FileLock.is_held(self._base / infer.KEV_LOCK_NAME) else None
latency.LivePressure = Pressure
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


def is_loaded(lab, pid: int) -> bool:
    """Whether reader `pid` has Kev in memory."""
    found = lab_files.read_voter_status(lab.base, "kev")
    return found is not None and (found["state"], found["pid"]) == ("voting", pid) and bool(found["memory_bytes"])


def kev_pid(lab) -> int:
    """The fake server's own word for who it is."""
    env = json.loads((kev_server.checkout_dir(lab.base) / "env.json").read_text())
    return int(env["FAKE_PID"])


@pytest.fixture
def one_waits(lab, frozen) -> None:
    """One turn waits, and the fake says its pid."""
    votes.press(lab.base, "kev", True, datetime.now(timezone.utc) - timedelta(seconds=5))
    decide(lab, synthetic("turn", 1))
    serve = kev_server.checkout_dir(lab.base) / "kev" / "serve.py"
    serve.write_text(serve.read_text().replace("json.dumps(dict(os.environ))", "json.dumps({'FAKE_PID': os.getpid()})"))


@pytest.mark.parametrize("how", ["stdin", "SIGTERM"])
def test_told_to_end_it_stops_kev_and_exits_with_0(lab, one_waits, how):
    with other_process(COMMAND) as reader:
        until(lambda: is_loaded(lab, reader.pid))
        kev = kev_pid(lab)
        assert not gone(kev)
        if how == "stdin":
            assert reader.stdin is not None
            reader.stdin.close()
        else:
            reader.send_signal(signal.SIGTERM)
        assert reader.wait(20) == 0 and gone(kev)


def test_the_real_command_answers_a_batch_and_lets_kev_go(lab, one_waits):
    with other_process(COMMAND.replace("latency.LivePressure = Pressure", "")) as reader:
        until(lambda: answered(lab) and status(lab) == ("waiting_for_batch", None))
        assert gone(kev_pid(lab)) and said(lab)["memory_bytes"] == 0 and reader.poll() is None
        assert reader.stdin is not None
        reader.stdin.close()
        assert reader.wait(20) == 0


def test_told_to_end_while_kev_loads_it_does_not_wait_for_it(lab, one_waits):
    fake(lab, "slow")
    with other_process(COMMAND) as reader:
        until((kev_server.checkout_dir(lab.base) / "env.json").exists)
        assert reader.stdin is not None
        reader.stdin.close()
        assert reader.wait(20) == 0 and gone(kev_pid(lab))


@pytest.mark.parametrize("killed", ["parent", "reader"])
def test_a_dead_parent_leaves_no_process(lab, one_waits, killed):
    with other_process(PARENT) as parent:
        assert parent.stdout is not None
        reader = int(parent.stdout.readline())
        until(lambda: is_loaded(lab, reader))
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
