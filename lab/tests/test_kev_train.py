"""Kev's fine-tune (laya_lab/kev_train.py): which rows may train, what a finished run leaves, and that a run that does not
finish leaves nothing. Kev's programs are fakes in a fake checkout, run through the real command lines: no test loads a
model, reaches a network or takes the machine's gpu slot. Every text is invented.

`test_kevs_own_loader_reads_the_export` runs Kev's real loader when `TLDRACK_KEV_CHECKOUT` names a checkout at the pin
(`<laya store>/voters/kev`). Without it the fake trainer holds the export to that loader's rules."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from laya_lab import cli, decision_voters, infer, kev_server, kev_train, open_work_data
from laya_lab.data import EVAL_PERCENT, state_bucket
from laya_bridge import label_budget, paths, review_log, rows
from tldrack import open_work

from conftest import SURFACE, in_half
from test_study_draw import nobody, record

CHECKOUT_ENV = "TLDRACK_KEV_CHECKOUT"

#: `FAKE` says how it behaves: `ok`, `edge` (its rows bound no temperature), `crash`, `slow` (never ends), `layers` (runs a hundred layers first) or `drops` (trains on fewer rows than it was given).
FAKE_TRAIN = """
import argparse, collections, json, os, pathlib, sys, time
from . import shared_prefix
def load_records(path):
    records = [json.loads(line) for line in open(path, encoding="utf-8")]
    for record in records:
        assert isinstance(record["state"], str) and record["questions"]
        for question in record["questions"].values():
            assert question["type"] == "noul" and question["instructions"] and type(question["label"]) is bool
    return records
def batch_loss(model, a, batch, *rest):
    value = sum(batch)
    return value, collections.Counter(ce=value)
def main():
    mode = pathlib.Path("FAKE").read_text()
    ap = argparse.ArgumentParser()
    names = "data out base base_revision init_from epochs lr batch accum weights_dtype checkpointing shared_prefix max_state max_steps device seed"
    for name in names.split(): ap.add_argument("--" + name)
    a = ap.parse_args()
    records, out = load_records(a.data), pathlib.Path(a.out)
    out.mkdir()
    pathlib.Path("env.json").write_text(json.dumps(dict(os.environ)))
    if mode == "crash": print("RuntimeError: invented crash", file=sys.stderr); sys.exit(7)
    if mode == "slow": time.sleep(60)
    if mode == "layers":
        for layer in range(100): shared_prefix._step(layer); time.sleep(0.02)
    if mode == "drops": records = records[1:]
    seen, steps = 0, []
    for _epoch in range(int(a.epochs)):
        for at in range(0, len(records), int(a.batch)):
            if int(a.max_steps) and len(steps) == int(a.max_steps): break
            n = len(records[at:at + int(a.batch)])
            shared_prefix.run(7 + len(steps) * 9, 3)
            batch_loss(None, a, [1.0 / (1 + seen + i) for i in range(n)], "mps"); seen += n
            steps.append(0.5)
    (out / "head.pt").write_bytes(b"invented")
    (out / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": a.base}))
    metrics = {"requested_records": int(a.epochs) * len(records), "step_seconds": steps}
    (out / "training_metrics.json").write_text(json.dumps(metrics))
"""
#: Kev's shared prefix, as far as `TRAIN` changes it: states padded on the left, branches on the right, layers one by one.
#: A tensor is a list of rows. `passes.json` keeps what `_forward` was given, `steps.json` when each layer ran.
FAKE_PREFIX = """
import json, pathlib, time, types
class Rows(list):
    device = "cpu"
    @property
    def shape(self): return (len(self), len(self[0]))
    def to(self, device):
        moved = Rows(self)
        moved.device = device
        return moved
def pad(rows, sides):
    assert rows.device == "cpu", "every true length would be a graph of its own"
    return Rows([0] * sides[0] + row + [0] * sides[1] for row in rows)
F = types.SimpleNamespace(pad=pad)
torch = types.SimpleNamespace(mps=types.SimpleNamespace(synchronize=lambda: ran.append("sync")))
ran, passes = [], []
def _forward(base, s_ids, s_pos, s_real, b_ids, b_pos, b_real, owner):
    assert {part.device for part in (s_ids, s_pos, s_real, b_ids, b_pos, b_real, owner)} == {"mps"}
    passes.append([s_ids, s_pos, s_real, b_ids, b_pos, b_real, owner])
    pathlib.Path("passes.json").write_text(json.dumps(passes))
def _step(layer):
    ran.append(time.monotonic())
    pathlib.Path("steps.json").write_text(json.dumps(ran))
def branch_hidden(lm, splits, pad_id, device):
    part = lambda n: Rows([[1] * n]).to(device)
    [(state, branch)] = splits
    _forward(None, part(state), part(state), part(state), part(branch), part(branch), part(branch), Rows([0]).to(device))
def run(state, branch): branch_hidden(None, [(state, branch)], 0, "mps")
"""
FAKE_BENCHMARK = """
import json, pathlib, sys
at = dict(zip(sys.argv[1::2], sys.argv[2::2]))
rows = [json.loads(line) for line in open(at["--data"])]
assert all(list(row["questions"]) == ["q"] for row in rows)
pathlib.Path(at["--out"]).mkdir()
(pathlib.Path(at["--out"]) / "rows.json").write_text(json.dumps([row["questions"]["q"]["label"] for row in rows]))
"""
FAKE_CALIBRATE = """
import json, pathlib, sys
run, rows = sys.argv[sys.argv.index("--run") + 1], sys.argv[sys.argv.index("--rows") + 1]
assert json.loads(pathlib.Path(rows).read_text())
if "--temperature" in sys.argv:
    assert "--reason" in sys.argv
    value = sys.argv[sys.argv.index("--temperature") + 1]
else:
    assert "--allow-in-distribution" in sys.argv
    value = "0.25" if pathlib.Path("FAKE").read_text() == "edge" else "1.25"
print(f"wrote temperature {float(value):.2f} to {run}/head.pt")
"""


@pytest.fixture(autouse=True)
def quiet_machine(monkeypatch):
    monkeypatch.setattr(infer, "HELD", {})
    monkeypatch.setattr(infer.GpuGuard, "TAKEN", {})
    monkeypatch.setattr(kev_server, "free_disk_gb", lambda _path: 100.0)
    monkeypatch.setattr(kev_server, "available_memory_gb", lambda: 64.0)
    monkeypatch.setattr(kev_server, "weights_cached", lambda _target: True)
    monkeypatch.setattr(kev_train, "POLL_S", 0.05)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """`fake(mode)` puts a fake checkout in `ensure_checkout`'s place and returns its folder."""

    def install(mode: str = "ok") -> Path:
        folder = tmp_path / "checkout"
        for part in ("kev", "scripts", ".venv/bin"):
            (folder / part).mkdir(parents=True)
        (folder / "kev" / "__init__.py").touch()
        (folder / "kev" / "train.py").write_text(FAKE_TRAIN, encoding="utf-8")
        (folder / "kev" / "shared_prefix.py").write_text(FAKE_PREFIX, encoding="utf-8")
        (folder / "kev" / "benchmark.py").write_text(FAKE_BENCHMARK, encoding="utf-8")
        (folder / "scripts" / "calibrate_checkpoint.py").write_text(FAKE_CALIBRATE, encoding="utf-8")
        (folder / "FAKE").write_text(mode, encoding="utf-8")
        (folder / ".venv" / "bin" / "python").symlink_to(sys.executable)
        monkeypatch.setattr(kev_server, "ensure_checkout", lambda _base, _say=print, **_how: folder)
        return folder

    return install


def training_side(texts):
    return [text for text in texts if state_bucket(open_work.decide_state(text)) >= EVAL_PERCENT]


def graded(lab, key, needs, *, was_open=True):
    """The operator's four-way answer on `key`, over a model's `was_open`."""
    is_open = needs in ("you", "running")
    row = review_log.answer_row(
        answer_id=review_log.new_answer_id(),
        at="2026-12-20T01:02:03Z",
        surface=SURFACE,
        key=key,
        stratum="sample",
        answer="agree" if is_open is was_open else "flip",
        against={"by": "claude-sonnet-5-5", "open": was_open},
        laya=None,
        decision_id=None,
        held_out=True,
        needs=needs if needs != "done" else None,
    )
    with lab.path("data/agent-open-work-operator.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


@pytest.fixture
def store(lab, public_golden):
    """60 turns of the training side a Laya trained on: 28 graded by the operator (seven of each grade), the rest
    labelled by a model alone, 16 each way. And the file Laya trains on, built from them."""
    texts = training_side(in_half(label_budget.TRAIN, "a turn", 90))[:60]
    keys = lab.unlabelled(texts)
    lab.labels({key: i % 2 == 0 for i, key in enumerate(keys)})
    for i, key in enumerate(keys[:28]):
        graded(lab, key, ("you", "read", "running", "done")[i % 4], was_open=i % 2 == 0)
    lab.trained_on(texts)
    open_work_data.write_set(lab.base)
    lab.keys, lab.texts = keys, texts
    return lab


def plant(lab, text, key=None, is_open=True):
    """One more row in the training file, as if it had been built with `text`."""
    row = {
        "key": key or rows.state_key(text),
        "state": text,
        "questions": {"q": open_work.OPEN_WORK_QUESTION},
        "expected": {"q": is_open},
    }
    with open_work_data.dataset_path(lab.base).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")


def tune(lab, *flags, arm="same-rows"):
    return kev_train.run(lab.base, "0.8b", arm, **dict(flags))


def voters(lab):
    folder = lab.base / "voters"
    return sorted(path.name for path in folder.iterdir() if path.is_dir()) if folder.is_dir() else []


# ── which rows ────────────────────────────────────────────────────────────────


def test_a_planted_reserve_study_or_golden_turn_stops_the_run(store, fake, capsys):
    fake()
    clean = open_work_data.dataset_path(store.base).read_bytes()

    def refused(reason, text, key=None):
        assert state_bucket(text) >= EVAL_PERCENT
        plant(store, text, key)
        assert tune(store) == kev_server.REFUSED
        said = capsys.readouterr().err
        assert f"1 {reason}" in said and text not in said and rows.state_key(text) not in said
        assert voters(store) == []
        open_work_data.dataset_path(store.base).write_bytes(clean)

    [reserve, other] = training_side(in_half(label_budget.RESERVE, "a reserve turn", 9))[:2]
    store.operator(rows.state_key(reserve))
    refused("reserve", reserve)
    refused("reserve", "a text of another key, on the training side: 3", key=rows.state_key(reserve))

    # The public suite is a fixture: its open case is moved to a text of the training side.
    golden = training_side([f"Phase C{i} is not started." for i in range(20)])[0]
    suite = Path(os.fspath(next(iter((store.base.parent.parent / "public-golden").iterdir()))))
    suite.write_text(suite.read_text().replace("Phase C is not started.", golden))
    refused("golden", golden)

    from laya_lab import study_draw

    assert record(store, other) is not None
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    assert study_draw.draw(store.base, n=1, now=now, seed="seed-1", addressees=nobody(), say=lambda _line: None) == 0
    refused("study", other)


def test_a_turn_the_study_scores_is_left_out_and_the_last_door_refuses_it(store, capsys):
    [fresh] = training_side(in_half(label_budget.TRAIN, "a new turn", 9))[:1]
    key = rows.state_key(fresh)
    store.unlabelled([*store.texts, fresh])
    store.labels({**{k: i % 2 == 0 for i, k in enumerate(store.keys)}, key: True})
    open_work_data.write_set(store.base)
    assert key in open_work_data.dataset_path(store.base).read_text()
    chosen = kev_train.choose(store.base, "same-rows", None, 0)
    assert chosen.counts["scored by the study"] == 1 and chosen.turns == 60
    assert key not in {row["key"] for row in (*chosen.train, *chosen.validation)}
    held = kev_train.read_held(store.base, open_work_data.require_sources(store.base))
    with pytest.raises(kev_server.KevRefused, match="1 evaluation"):
        kev_train.refuse_held([{"key": "0" * 16, "state": fresh}], held, ("evaluation",))


def test_the_held_out_side_never_trains(store):
    chosen = kev_train.choose(store.base, "same-rows", None, 0)
    assert all(state_bucket(row["state"]) >= EVAL_PERCENT for row in (*chosen.train, *chosen.validation))


def test_an_unreadable_golden_suite_is_a_refusal(store, capsys):
    paths.private_golden_path(store.base, "agent-open-work").mkdir(parents=True)
    assert tune(store, ("dry_run", True)) == kev_server.REFUSED
    assert "golden suite does not read" in capsys.readouterr().err


def test_rows_are_turns_nested_by_seed_and_both_sides_hold_both_classes(store):
    def keys(wanted, seed):
        chosen = kev_train.choose(store.base, "same-rows", wanted, seed)
        train, validation = ({row["key"] for row in part} for part in (chosen.train, chosen.validation))
        assert not train & validation and len(train | validation) == wanted
        for part in (chosen.train, chosen.validation):
            assert {row["expected"]["q"] for row in part} == {True, False}
        return train | validation

    assert keys(30, 1) < keys(45, 1) and keys(30, 1) == keys(30, 1) != keys(30, 2)
    with pytest.raises(kev_server.KevRefused, match="60 turns may train"):
        kev_train.choose(store.base, "same-rows", 61, 0)
    with pytest.raises(kev_server.KevRefused, match="needs 20"):
        kev_train.choose(store.base, "same-rows", 10, 0)


def test_only_a_graded_turn_asks_more_than_the_served_question(store):
    chosen = kev_train.choose(store.base, "same-rows", None, 0)
    grades = {key: ("you", "read", "running", "done")[i % 4] for i, key in enumerate(store.keys[:28])}
    for row in chosen.train:
        labels = {name: question["label"] for name, question in row["questions"].items()}
        assert labels == row["expected"]
        if (grade := grades.get(row["key"])) is None:
            assert list(labels) == ["q"]
        else:
            assert labels == {"q": grade in ("you", "running"), "read": grade == "read", "blocked": grade == "you"}
    assert all(list(row["questions"]) == ["q"] for row in chosen.validation)
    assert chosen.counts["graded four ways"] == 28


def test_the_operator_arm_has_the_operators_turns_alone(store):
    chosen = kev_train.choose(store.base, "operator-only", None, 0)
    assert {row["key"] for row in (*chosen.train, *chosen.validation)} == set(store.keys[:28])
    assert chosen.counts["not the operator's"] == 32


def test_a_copy_stays_on_its_turns_side_and_only_in_the_same_rows_arm(store):
    path = open_work_data.dataset_path(store.base)
    built = [json.loads(line) for line in path.read_text().splitlines() if "copy" not in json.loads(line)]
    path.write_text("".join(json.dumps(row) + "\n" for row in (*built, *({**row, "copy": 1} for row in built))))
    for arm, times in (("same-rows", 2), ("operator-only", 1)):
        chosen = kev_train.choose(store.base, arm, None, 0)
        trained = [row["key"] for row in chosen.train]
        assert {trained.count(key) for key in trained} == {times}
        assert not set(trained) & {row["key"] for row in chosen.validation}


def test_a_turn_the_operator_regraded_or_skipped_since_the_build_is_left_out(store):
    graded(store, store.keys[0], "done")  # was `you`
    store.operator(store.keys[40], "skip")
    chosen = kev_train.choose(store.base, "same-rows", None, 0)
    assert chosen.counts["regraded since"] == 2
    assert not {store.keys[0], store.keys[40]} & {row["key"] for row in (*chosen.train, *chosen.validation)}


# ── a run ─────────────────────────────────────────────────────────────────────


def test_a_finished_run_leaves_a_checkpoint_the_study_can_read(store, fake, monkeypatch, capsys, umask_022):
    folder = fake()
    monkeypatch.setenv("INVENTED_TOKEN", "invented")
    assert tune(store, ("wanted", 40), ("seed", 3)) == 0
    said = capsys.readouterr().out
    [name, record_name] = voters(store)
    assert kev_train.TUNED.fullmatch(name) and record_name == f"{name}.data"
    out, work = store.base / "voters" / name, store.base / "voters" / record_name

    train = [json.loads(line) for line in (work / "train.jsonl").read_text().splitlines()]
    validation = [json.loads(line) for line in (work / "validation.jsonl").read_text().splitlines()]
    assert len({row["key"] for row in (*train, *validation)}) == 40
    shaped = decision_voters.trained_on(
        {"kind": "kev", "folder": f"voters/{name}"}, decision_voters.folder_digest(out), store.base
    )
    assert shaped is not None and shaped.trained == {row["key"] for row in train}
    assert shaped.calibrated == {row["key"] for row in validation}

    report = json.loads((work / "report.json").read_text())
    assert report["revision"] == decision_voters.folder_digest(out)
    assert report["rows"]["train"] == {
        "rows": len(train),
        "keys": kev_train.key_digest(train),
        "content": kev_train.digest(train),
    }
    measured = report["measured"]
    assert measured["steps"] == len(measured["loss"]) == 2 * -(-len(train) // 8) and measured["loss"][0] > measured["loss"][-1]
    assert (measured["seconds_per_step"], measured["temperature"]) == (0.5, 1.25)
    for text in (json.dumps(report), said):
        assert not any(key in text for key in store.keys) and "synthetic" not in text
    assert "loss" in said and "falls" in said and f"voters/{name}" in said

    env = json.loads((folder / "env.json").read_text())
    assert "INVENTED_TOKEN" not in env and env["HF_HUB_OFFLINE"] == "1"
    assert all(path.stat().st_mode & 0o077 == 0 for path in (out, *out.iterdir(), work, *work.rglob("*")))
    assert infer.HELD == {} and infer.GpuGuard.TAKEN == {}, "the gpu slot went back"
    assert kev_server.resolve_target(str(out)).local, "laya-lab kev serves it"


def test_a_temperature_no_row_bounds_is_not_kept(store, fake, capsys):
    fake("edge")
    assert tune(store) == 0
    assert "temperature 1.00 (raw logits" in capsys.readouterr().out
    [out] = kev_train.tuned(store.base)
    measured = json.loads((rows.record_folder(out) / "report.json").read_text())["measured"]
    assert (measured["temperature"], measured["temperature_fitted"]) == (1.0, False)


@pytest.mark.parametrize(("mode", "why"), [("crash", "invented crash"), ("drops", "did not train on every row")])
def test_a_failed_trainer_leaves_no_checkpoint_and_no_record(store, fake, capsys, mode, why):
    fake(mode)
    assert tune(store) == kev_server.FAILED
    assert why in capsys.readouterr().err
    assert voters(store) == [] and infer.GpuGuard.TAKEN == {}


def test_every_pass_is_padded_to_a_few_lengths_on_the_side_kev_pads_it(store, fake):
    folder = fake()
    assert tune(store) == 0
    passes = json.loads((folder / "passes.json").read_text())
    assert len(passes) > 5
    for at, (*states, b_ids, b_pos, b_real, owner) in enumerate(passes):
        real = 7 + at * 9
        for part in states:
            [row] = part
            assert len(row) % kev_train.SHAPE_TOKENS == 0 and len(row) - real < kev_train.SHAPE_TOKENS
            assert row == [0] * (len(row) - real) + [1] * real
        for part in (b_ids, b_pos, b_real):
            assert part == [[1] * 3 + [0] * (kev_train.SHAPE_TOKENS - 3)]
        assert owner == [0]


class Slot:
    """The held gpu slot, whose `should_yield` answers from `reasons` and then with the last of them."""

    def __init__(self, *reasons):
        self.reasons = list(reasons)

    def should_yield(self):
        return self.reasons.pop(0) if len(self.reasons) > 1 else self.reasons[0]


def test_the_trainer_stands_still_between_layers_while_a_live_verdict_is_answered(store, fake, monkeypatch, capsys):
    folder = fake("layers")
    monkeypatch.setattr(kev_train, "LOOK_S", 0.02)
    asked = []

    def should_yield(_self):
        ran = folder / "steps.json"
        if ran.exists() and len(asked) < 25:  # half a second of looks, once its layers run
            asked.append(1)
            return infer.IN_FLIGHT, "a live verdict is in flight"
        return None

    monkeypatch.setattr(infer.GpuGuard, "should_yield", should_yield)
    assert tune(store) == 0
    ran = json.loads((folder / "steps.json").read_text())
    assert ran[::2] == ["sync"] * 100, "the GPU has finished a layer before the next one may wait"
    layers = ran[1::2]
    longest = max(after - before for before, after in zip(layers, layers[1:], strict=False))
    [out] = kev_train.tuned(store.base)
    measured = json.loads((rows.record_folder(out) / "report.json").read_text())["measured"]
    assert measured["pauses"] == 1 and measured["paused_seconds"] > 0.4 and longest > 0.4
    assert "paused 1× for the live rack" in capsys.readouterr().out


def test_a_pause_is_for_a_verdict_in_flight_and_never_longer_than_the_bridge_waits(monkeypatch):
    now, (reader, writer) = [0.0], os.pipe()
    monkeypatch.setattr(kev_train.time, "monotonic", lambda: now[0])
    flight, slow = (infer.IN_FLIGHT, "invented"), ("slow", "invented")
    monkeypatch.setattr(infer, "HELD", {"gpu": Slot(slow, flight, flight, flight, flight, None, flight, None)})
    turns = kev_train.Turns(writer)
    for now[0] in (0, 1, 5, 1 + kev_train.PAUSE_MAX_S, 30, 40, 50, 52):
        turns.look()
    assert (turns.pauses, turns.seconds) == (2, kev_train.PAUSE_MAX_S + 2)
    assert os.read(reader, 9) == b"-+-+"
    os.close(reader)
    monkeypatch.setattr(infer, "HELD", {"gpu": Slot(flight)})
    turns.look()  # the trainer has ended: no error of its own
    os.close(writer)
    monkeypatch.setattr(infer, "HELD", {})
    kev_train.Turns(-1).look()


@pytest.mark.parametrize("short", ["free_disk_gb", "available_memory_gb"])
def test_a_machine_that_runs_short_stops_the_trainer_and_takes_the_run_back(store, fake, monkeypatch, capsys, short):
    folder = fake("slow")
    started = []
    real = subprocess.Popen
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: started.append(real(*a, **kw)) or started[-1])
    plenty = getattr(kev_server, short)
    monkeypatch.setattr(kev_server, short, lambda *path: 0.9 if (folder / "env.json").exists() else plenty(*path))
    assert tune(store) == kev_server.FAILED
    assert "kev.train was stopped: 0.9 GB" in capsys.readouterr().err
    assert started and all(proc.returncode is not None for proc in started)
    assert voters(store) == []


def test_it_does_not_start_without_room(store, fake, monkeypatch, capsys):
    fake()
    monkeypatch.setattr(kev_server, "free_disk_gb", lambda _path: 8.5)
    assert tune(store) == kev_server.REFUSED and "GB short" in capsys.readouterr().err
    monkeypatch.setattr(kev_server, "free_disk_gb", lambda _path: 100.0)
    monkeypatch.setattr(kev_server, "available_memory_gb", lambda: 3.0)
    assert tune(store) == kev_server.REFUSED and "of memory" in capsys.readouterr().err
    assert voters(store) == []


def test_the_store_keeps_one_tuned_kev(store, fake, capsys):
    fake()
    beside = store.base / "voters" / "kev"
    beside.mkdir(parents=True)
    assert tune(store, ("wanted", 40)) == 0
    [_checkout, first, first_record] = voters(store)
    assert tune(store, ("wanted", 41)) == kev_server.REFUSED and first in capsys.readouterr().err
    assert tune(store, ("wanted", 41), ("dry_run", True)) == 0, "counting takes nothing"
    assert tune(store, ("wanted", 41), ("replace", True)) == 0
    left = voters(store)
    assert first not in left and first_record in left and "kev" in left
    assert [path.name for path in kev_train.tuned(store.base)] == [
        name for name in left if "-n41-" in name and "data" not in name
    ]


def test_a_failed_replacement_keeps_the_checkpoint_it_was_to_replace(store, fake):
    folder = fake()
    assert tune(store) == 0
    before = voters(store)
    (folder / "FAKE").write_text("crash")
    assert tune(store, ("replace", True), ("seed", 1)) == kev_server.FAILED and voters(store) == before


def test_a_run_never_takes_the_name_of_another(store, fake, monkeypatch, capsys):
    fake()

    class Stopped(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 20, 1, 2, 3, tzinfo=tz)

    monkeypatch.setattr(kev_train, "datetime", Stopped)
    assert tune(store) == 0
    before = voters(store)
    assert tune(store, ("replace", True)) == kev_server.REFUSED and "in the store already" in capsys.readouterr().err
    assert voters(store) == before


@pytest.mark.parametrize(("arm", "questions"), [("same-rows", 1), ("operator-only", 3)])
def test_the_smoke_test_reads_no_store_and_leaves_nothing(lab, fake, capsys, arm, questions):
    fake()
    assert kev_train.run(lab.base, "4b", arm, smoke_test=True) == 0
    said = capsys.readouterr().out
    assert "20 steps · 0.50 s per step" in said and f"{questions} question(s) each" in said
    assert voters(lab) == []


def test_the_command_line_reaches_it(monkeypatch):
    asked = []
    monkeypatch.setattr(kev_train, "run", lambda _base, *args, **kwargs: asked.append((args, kwargs)) or 0)
    line = "kev-train --size 4b --arm operator-only --rows 40 --seed 2 --replace"
    assert cli.main(line.split()) == 0
    expected = {"wanted": 40, "seed": 2, "dry_run": False, "replace": True, "smoke_test": False}
    assert asked == [(("4b", "operator-only"), expected)]


# ── the pieces ────────────────────────────────────────────────────────────────


def test_the_loss_curve_has_one_point_a_step_and_an_epoch_ends_its_last_step_short():
    ones = [(loss, 1) for loss in (1, 3, 5, 0, 2, 4)]
    assert kev_train.loss_curve(ones, records=3, step_records=2) == [2, 5, 1, 4]
    assert kev_train.loss_curve([(4, 2), (5, 1), (2, 2), (4, 1)], records=3, step_records=2) == [2, 5, 1, 4]
    assert kev_train.ends([4, 3, 2, 1]) == (4, 1)


def test_the_peak_memory_of_this_process_is_read():
    peak = kev_train.peak_memory(os.getpid())
    assert peak is None if sys.platform != "darwin" else 1e6 < peak < 1e12


def test_invented_rows_are_as_long_as_a_state_can_be_and_have_every_grade():
    made = kev_train.invented_rows(16, graded=True)
    assert len({row["key"] for row in made}) == 16
    assert all(open_work.STATE_MAX_CHARS - 5 <= len(row["state"]) <= open_work.STATE_MAX_CHARS for row in made)
    assert sum(row["expected"]["blocked"] for row in made) == sum(row["expected"]["read"] for row in made) == 4


@pytest.mark.skipif(not os.environ.get(CHECKOUT_ENV), reason=f"{CHECKOUT_ENV} names no Kev checkout")
def test_kevs_own_loader_reads_the_export(tmp_path):
    made = kev_train.invented_rows(12, graded=True) + kev_train.invented_rows(12, graded=False, seed=1)
    path = tmp_path / "train.jsonl"
    kev_train.write_jsonl(path, made)
    checkout = Path(os.environ[CHECKOUT_ENV])
    program = (
        "import json, sys; from kev.data import load_records, materialize\n"
        "print(json.dumps([[bool(q['label']) for q in materialize(r)['questions']] for r in load_records(sys.argv[1])]))"
    )
    argv = [str(checkout / ".venv" / "bin" / "python"), "-c", program, str(path)]
    done = subprocess.run(argv, cwd=checkout, env=kev_server.child_env(offline=True), capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr[-500:]
    assert json.loads(done.stdout) == [[row["expected"][name] for name in sorted(row["expected"])] for row in made]


def test_4b_recipe_leaves_the_reserve_above_the_full_fit_peak():
    assert kev_train.RECIPES["4b"].memory_gb >= 15.0 + kev_train.MIN_FREE_MEMORY_GB
