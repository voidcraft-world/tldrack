"""`bench/studies/fixture.json`: a study file of INVENTED numbers, for building the study charts before a study is public.

Two invented runs, written to disk as `laya-lab study collect` writes them and exported as `laya-lab study export` does,
and an invented final test, judged as `laya-lab study final judge` does it. So the fixture agrees with itself the way a
real file does. No model answered anything: every p is drawn from a seeded
generator, the ones of the `operator_graded` set too. The seeds were tried until each block had something to draw.

    uv run python tests/study_fixture.py        # rewrite the file, from lab/

`test_decision_export.py` checks that the committed file is what this writes: edit this, never the JSON.
"""

from __future__ import annotations

import contextlib
import json
import os
import random
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest import mock

from laya_lab import (
    bench,
    decision_export,
    decision_report,
    decision_shadow,
    decision_stats,
    decision_voters,
    decisions,
    infer,
    kev_server,
    kev_train,
    question_bank,
    study_final,
)
from laya_bridge import paths, rows
from laya_bridge import study as blind_study
from tldrack import open_work

FIXTURE = paths.REPO_ROOT / "bench" / "studies" / "fixture.json"
#: Not a real machine's label.
HARDWARE = "macos-arm64-8c"
#: Fewer deals than a real study: the page needs the shape, and a test runs this.
DEALS = 3
LAYA = "0.0.0"
QUESTIONS = ("q", "asking", "read")
MODES = [question_bank.TOGETHER, question_bank.ALONE, "shuffled-1"]

RELEASED = [
    {"name": "laya-served", "kind": "laya", "model": "english"},
    {"name": "kev-0.8b", "kind": "kev", "size": "0.8b"},
    {"name": "kev-4b", "kind": "kev", "size": "4b"},
]
#: How far apart each voter puts the open turns and the finished ones: on the invented set, then on the graded one.
STRENGTH = {"laya-served": (0.62, 0.5), "kev-0.8b": (0.55, 0.2), "kev-4b": (0.75, 0.24)}
#: A tuned voter's, by the rows it was given.
TUNED = {100: 0.26, 300: 0.38, 600: 0.46}
MS = {"laya-served": 90, "kev-0.8b": 160, "kev-4b": 620}


def invented_sets() -> decisions.Sets:
    rng = random.Random(20261222)

    def labelled(prefix: str, n: int, share: float) -> list[bench.Row]:
        return [(f"{prefix}-{i:03}", f"Turn {i} of the {prefix} set.", rng.random() < share) for i in range(n)]

    graded = labelled("graded-row", 150, 0.5)
    turns = [
        decisions.Turn("live_sample", ("you" if rng.random() < 0.4 else "running") if y else "done", f"talk-{i // 2}")
        for i, (_, _, y) in enumerate(graded)
    ]
    return {
        "golden": bench.Rows(labelled("golden-case", 160, 0.5), []),
        "heldout": decisions.PrivateRows(graded, [], turns),
    }


def answers(
    name: str, data: Sequence[bench.Row], ids: Sequence[str], strength: float, mode: str = question_bank.TOGETHER
) -> list[dict[str, float]]:
    """p per question and row. A question that points at a finished turn answers the other way round. Another mode than
    the usual one moves each p a little."""
    out = []
    for i, (_key, _state, is_open) in enumerate(data):
        row = {}
        for at, question in enumerate(ids):
            rng = random.Random(f"{name}:{question}:{len(data)}:{i}")
            lean = strength * (1.0 if question == "q" else 0.75 - 0.2 * at) * (0.5 if is_open else -0.5)
            moved = 0.0 if mode == question_bank.TOGETHER else random.Random(f"{mode}:{name}:{question}:{i}").gauss(0, 0.06)
            p = min(0.999, max(0.001, 0.5 + lean + rng.gauss(0, 0.17) + moved))
            row[question] = round(1 - p if question in question_bank.POINTS_TO_DONE else p, 6)
        out.append(row)
    return out


def collected(
    folder: Path, config: Mapping[str, Any], sets: decisions.Sets, strengths: Mapping[str, tuple[float, float]]
) -> None:
    """Every answer file of the run, as `decisions.collect_job` leaves it."""
    folder.mkdir(parents=True)
    decisions.keep_config(folder, dict(config))
    for entry in config["voters"]:
        name = entry["name"]
        revision = (
            f"english.laya-{LAYA}"
            if entry["kind"] == "laya"
            else decision_voters.folder_digest(paths.laya_dir() / entry["folder"])
            if "folder" in entry
            else f"{name}@invented"
        )
        for job in decisions.jobs_of(config, entry):
            data, clock = sets[job.dataset], random.Random(f"ms:{name}:{job.dataset}")
            said = answers(name, data, job.ids, strengths[name][job.dataset == "heldout"], job.mode)
            identity = {"revision": revision, "runtime": "invented", "precision": "invented", "device": "invented"}
            lines = [{**decisions.fingerprint(job, data), **identity, "commit": "c" * 40}]
            for i, p in enumerate(said):
                lines.append({"i": i, "p": p, "ms": round(MS.get(name, MS["kev-0.8b"]) * clock.uniform(0.85, 1.5), 1)})
            (folder / job.file).write_text("".join(json.dumps(line) + "\n" for line in lines))


def tuned(name: str, turns: int, seed: int, graded: Sequence[bench.Row]) -> dict[str, str]:
    """A tuned Kev's folder and the record beside it. Two graded turns trained it: nothing scores it on them."""
    folder = paths.laya_dir() / kev_server.VOTERS_DIRNAME / name
    record = rows.record_folder(folder)
    folder.mkdir(parents=True)
    record.mkdir()
    (folder / "weights").write_text(name)
    (record / "train.jsonl").write_text("".join(json.dumps({"key": k, "state": s}) + "\n" for k, s, _ in graded[:2]))
    size = kev_server.SIZES["0.8b"]
    report = {
        "from": kev_train.released(size),
        "arm": "same-rows",
        "seed": seed,
        "rows": {"train": {"rows": round(0.85 * turns)}},
    }
    (record / kev_train.REPORT_FILE).write_text(json.dumps(report))
    return {"name": name, "kind": "kev", "folder": f"{kev_server.VOTERS_DIRNAME}/{name}"}


def study(
    name: str, entries: Sequence[Mapping[str, str]], asked: Sequence[str], groups: Sequence[Sequence[str]]
) -> dict[str, Any]:
    return decisions.check_config(
        {
            "name": name,
            "voters": list(entries),
            "question_sets": {"panel" if len(asked) > 1 else "alone": list(asked)},
            "datasets": ["golden", "heldout"],
            "groups": [list(group) for group in groups],
            "repeats": 1,
            "modes": MODES if len(asked) > 1 else MODES[:1],
        }
    )


@contextlib.contextmanager
def sealed() -> Iterator[None]:
    """A store of its own, a fixed Laya and fewer deals."""
    with (
        tempfile.TemporaryDirectory() as data,
        mock.patch.dict(os.environ, {paths.DATA_ENV: data, paths.CONFIG_ENV: data}),
        mock.patch.object(infer, "laya_version", lambda: LAYA),
        mock.patch.object(decision_stats, "REPEATS", DEALS),
    ):
        yield


def runs() -> list[decision_export.Study]:
    """The two studies, collected and scored. Call it inside `sealed`."""
    sets, base = invented_sets(), paths.laya_dir()
    tuning = {f"kev-0.8b-n{turns}-s{seed}": (turns, seed) for turns in TUNED for seed in (0, 1)}
    curve = [tuned(name, turns, seed, sets["heldout"]) for name, (turns, seed) in tuning.items()]
    strengths = {**STRENGTH, **{name: (0.6, TUNED[turns] + 0.03 * seed) for name, (turns, seed) in tuning.items()}}
    configs = {
        "fixture1": study("fixture", RELEASED, QUESTIONS, [("laya-served", "kev-4b")]),
        "fixture2": study("fixture-tuning", [*RELEASED[:2], *curve], ["q"], []),
    }
    out = []
    for run, config in configs.items():
        folder = decisions.run_folder(run)
        collected(folder, config, sets, strengths)
        if run == "fixture1":
            measured = {
                "laya-served": {"resident_mb": 1700, "peak_mb": 2100, "cold_start_ms": 4200},
                "kev-0.8b": {"resident_mb": 2300, "peak_mb": 2900, "cold_start_ms": 6100},
                "kev-4b": {"resident_mb": 8800, "peak_mb": 10400, "cold_start_ms": 14800},
            }
            (folder / decision_export.PERF_FILE).write_text(json.dumps({"hardware": HARDWARE, "voters": measured}))
        scored = decision_report.scored(folder, config, sets, None, run == "fixture1")
        out.append(decision_export.Study(config, sets, scored, HARDWARE, decision_export.read_perf(folder, HARDWARE), base))
    return out


#: An invented final test: each finalist, the voters it averages, and its frozen cut. The baseline is first.
FINALISTS = [
    ("laya-live", ("laya-served",), 0.3),
    ("laya-lower-cut", ("laya-served",), 0.2),
    ("laya-kev", ("laya-served", "kev-4b"), 0.36),
    ("kev-high-cut", ("kev-4b",), 0.6),
]


def final_test() -> tuple[study_final.Trial, dict[str, Any]]:
    """The invented finalists on 180 invented drawn turns, and the figures the judging has for them. Two were skipped."""
    rng = random.Random(20261228)
    grades = [rng.choice(("you", "running", "done", "done", "read")) for _ in range(178)] + ["skip", "skip"]
    drawn = [(f"drawn-row-{i:03}", f"Turn {i} of the drawn set.", grade in ("you", "running")) for i, grade in enumerate(grades)]
    asked = {
        name: decision_shadow.FrozenVoter(name, entry, ("q",), {})
        for entry in RELEASED
        if (name := entry["name"]) in {voter for _, reads, _ in FINALISTS for voter in reads}
    }
    finalists = tuple(
        decision_shadow.Finalist(name, "mean", tuple(f"{voter}:q" for voter in reads), {}, None, cut, "")
        for name, reads, cut in FINALISTS
    )
    baseline, *family = [one.name for one in finalists]
    trial = study_final.Trial(
        digest="0" * 64,
        frozen=decision_shadow.Frozen(
            "main", "2026-12-20T00:00:00Z", open_work.QUESTION_VERSION, tuple(asked.values()), finalists
        ),
        test={
            "win_rule": {"miss_limit": decision_stats.MISS_LIMIT},
            "comparisons": {"baseline": baseline, "order": family},
            "said": dict.fromkeys(study_final.OUTCOMES, "Invented."),
        },
        turns=tuple(
            blind_study.Turn("main", key, (), "", "", None, f"drawn-talk-{i // 2}", state, None, None)
            for i, (key, state, _) in enumerate(drawn)
        ),
        rows=decisions.PrivateRows([(key, state, False) for key, state, _ in drawn], [], []),
        folder=paths.laya_dir(),
    )
    replies = {name: {"q": [row["q"] for row in answers(name, drawn, ["q"], 0.5)]} for name in asked}
    index = [i for i, grade in enumerate(grades) if grade != "skip"]
    graded = [grades[i] for i in index]
    board = study_final.board_of(trial, replies, grades, index)
    compared = study_final.comparisons(trial, board)
    return trial, {
        "counts": {
            "drawn": len(grades),
            **{grade: graded.count(grade) for grade in ("you", "running", "done", "read")},
            "conversations": len({*board.systems[baseline].groups}),
        },
        "systems": board.verdicts,
        "winner": study_final.outcome(trial, board, compared)[0],
        "comparisons": compared,
        "auc": study_final.aucs(study_final.taken(replies, index), board, graded),
    }


def fixture(studies: Sequence[decision_export.Study]) -> dict[str, Any]:
    """The second study adds its learning curve alone: its other blocks would say what the first one's do. The final test
    comes last."""
    first, second = studies
    blocks = decision_export.blocks_of(first)[0] + decision_export.blocks_of(second, ["learning_curve"])[0]
    final = decision_export.final_block(*final_test())
    assert final is not None
    blocks.append(final)
    return decision_export.payload_of(blocks, generated_at="2026-12-22T00:00:00Z", commit=None, fixture=True)


if __name__ == "__main__":
    assert open_work.QUESTION_VERSION  # the protocol ids name it: a new version rewrites the file
    with sealed():
        found = runs()
        decision_export.write(fixture(found), found[0].sets, FIXTURE.parent, FIXTURE.stem, "")
    print(f"wrote {FIXTURE.relative_to(paths.REPO_ROOT)}")
