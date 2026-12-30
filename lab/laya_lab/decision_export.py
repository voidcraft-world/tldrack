"""A study's figures as one public file, `bench/studies/<date>.json`: aggregates, in blocks.

    laya-lab study export --run <run>                          # the public sets alone
    laya-lab study export --run <a> --run <b> --blocks models,routing --private

The shape, and why it is not a results file: owned by schemas/src/study-results.ts (`studyResultsSchema`). Each `*_block`
here writes one of its blocks out of what `decision_report.scored` prints, so a figure is computed in one place.

WHERE EACH BLOCK COMES FROM, for every set of turns and question set of a run:
- `models`: each voter's own answer to the served question, at the ✅ cut it is drawn at.
- `ensembles`: the ranking, single answers included. `routing`: its cascades, each beside its first voter alone and
  beside every voter asked about every turn. `questions`: its single answers of voters asked several, with what the
  searches kept, and what the report says of each question where the study has that.
- `gap`: a voter's `models` figures on an invented set beside the same on an operator-graded one.
- `learning_curve`: the tuned Kev voters of the config, by the record `laya-lab kev-train` keeps beside each, and the
  released one they started from.
- `resources`: the request times of the run, and what `perf.json` in its folder measured (`read_perf`).
What a block cannot say is left out and named on the terminal, never guessed.

THE BLIND FINAL TEST (`study_final.py`) is exported by the name of its folder and with `--private`, or not at all:

    laya-lab study export --run final-main-<first 12 of the digest> --private

It is one `ensembles` block (`final_block`), a row per frozen finalist, out of the figures the first judging kept in
`judged.json`. Nothing is asked, scored or judged here, so an export is no judging and adds no run to that record. The
judging kept no latency, no AUC over all open turns and no Brier score, so those are null. Its AUCs are by the grade of the
open turns (`auc_by_grade`), and only this block has them and `miss_upper`. `requests` is every voter a finalist reads, a
cascade's later ones included: the test asked each about every turn.

WHOSE TURNS (`KINDS_OF`). A set is `invented` or `operator_graded`. One that is neither, such as the set Sonnet labelled
in part, has no block. A set nobody named as either has none.

WHAT NEVER LEAVES. `refuse` reads the finished file: a key it does not know, a string that is not an id (a protocol's
description aside), or a block without its protocol or row counts stops the export. Then `bench.write_results` asks for
the ids and texts of the rows (`bench.leaked`) and the operator's notes (`bench.leaked_notes`), and writes all or nothing.
Revisions, row positions and reasons stay in the report. The public sets are the default; `--private` adds the
operator's in aggregate, and only they decide whether such a file is committed.

HARDWARE. The lab's store never leaves its machine, so the machine that exports is the one that timed the run. Its label
is generic. A hosted voter's time is `hosted`: the network and somebody else's machine.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

from laya_lab import bench, decision_report, decision_shadow, decision_stats, decisions, infer, kev_server, question_bank
from laya_lab import open_work_data as source
from laya_lab import decision_voters, study_final
from laya_bridge import files, paths, rows
from laya_bridge import study as blind_study
from tldrack import open_work

VERSION = 1
STUDIES_DIR = ("bench", "studies")
BLOCKS = ("models", "ensembles", "questions", "routing", "gap", "learning_curve", "resources")
INVENTED, GRADED = "invented", "operator_graded"
#: WHOSE TURNS of the module note. Every public set is invented.
KINDS_OF = {**dict.fromkeys(decision_voters.PUBLIC_SETS, INVENTED), "heldout": GRADED, study_final.DATASET: GRADED}
#: The folder of a final test, as `study_final.open_trial` names it. No run of `study collect` may have a dash.
FINAL_RUN = re.compile(rf"final-({blind_study.DRAW_ID.pattern})-([0-9a-f]{{12}})")
PERF_FILE = "perf.json"
PERF_CAP = 1024 * 1024
HOSTED = "hosted"

Block = dict[str, Any]
Found = Mapping[str, Any]


class Study(NamedTuple):
    """One run, scored."""

    config: Mapping[str, Any]
    sets: decisions.Sets
    #: `decision_report.scored` of it.
    scored: Mapping[str, Found]
    hardware: str
    #: `read_perf` of its folder.
    perf: Mapping[str, Any]
    base: Path

    def kind_of(self, voter: str) -> str:
        return decisions.voter_entry(self.config, voter)["kind"]


class Part(NamedTuple):
    """One set of turns under one question set: what every block but `gap` is made of."""

    study: Study
    dataset: str
    question_set: str
    rows: Sequence[bench.Row]
    found: Found

    @property
    def asked(self) -> dict[str, Any]:
        """The questions of the set, by id, as they were put. A study of one-question voters alone asked the served one."""
        jobs = [job for one in self.study.config["voters"] for job in decisions.jobs_of(self.study.config, one, [self.dataset])]
        return next((job for job in jobs if job.questions == self.question_set), jobs[0]).asked()


# ── the machine ───────────────────────────────────────────────────────────────


def machine_label() -> str:
    """This machine's generic label: the form is owned by docs/TESTING.md § Numbers, and scripts/speed.py spells it too."""
    system = platform.system().lower()
    return f"{'macos' if system == 'darwin' else system}-{platform.machine().lower()}-{os.cpu_count() or 1}c"


def read_perf(folder: Path, hardware: str) -> dict[str, Any]:
    """What `perf.json` of a run's folder measured, by voter: `{}` without one. `study perf` writes it (`decision_perf.py`). Its shape:
    `{"hardware": label, "voters": {name: {"resident_mb", "peak_mb", "cold_start_ms", "latency": {question set:
    {"mean_ms", "p50_ms", "p90_ms", "p99_ms"}}}}}`, every number optional. Another machine's file is a ValueError."""
    raw = files.read_capped(folder / PERF_FILE, PERF_CAP)
    if raw is None:
        return {}
    found = files.loads(raw)
    if not isinstance(found, dict) or found.keys() != {"hardware", "voters"} or not isinstance(found["voters"], dict):
        raise ValueError(f"{PERF_FILE}: not hardware and voters")
    if found["hardware"] != hardware:
        raise ValueError(f"{PERF_FILE}: measured on {found['hardware']!r}, and this machine is {hardware!r}")
    for voter, measured in found["voters"].items():
        timed = measured.get("latency", {}) if isinstance(measured, dict) else None
        if not isinstance(timed, dict) or not all(isinstance(one, dict) for one in timed.values()):
            raise ValueError(f"{PERF_FILE}: {voter!r} is not figures by name")
        numbers = [value for key, value in measured.items() if key != "latency"]
        numbers += [value for one in timed.values() for value in one.values()]
        if not all(files.is_number(value) and value >= 0 for value in numbers):
            raise ValueError(f"{PERF_FILE}: {voter!r} has a figure that is no measurement")
    return found["voters"]


def hardware_of(study: Study, voters: Iterable[str]) -> str:
    where = {study.kind_of(voter) == HOSTED for voter in voters}
    return HOSTED if where == {True} else f"{study.hardware}+{HOSTED}" if True in where else study.hardware


def latency_entry(hardware: str, ms: Mapping[str, float | None] | None) -> dict[str, Any] | None:
    """`ms` has `p50` and `p90`, and may have `mean` and `p99`. None when nothing was timed."""
    if not ms or ms.get("p50") is None:
        return None
    return {"hardware": hardware, **{f"{key}_ms": ms.get(key) for key in ("mean", "p50", "p90", "p99")}}


# ── what every block says of itself ───────────────────────────────────────────


def kind_of_set(name: str) -> str | None:
    return KINDS_OF.get(name)


def dataset_entry(name: str, data: Sequence[bench.Row]) -> dict[str, Any]:
    read = decision_report.win_rows(data, [0.0] * len(data), 0.0)
    told = [need for need, is_open in zip(read.needs, read.expected) if is_open and need is not None]
    signals = getattr(data, "labels", None) is not None  # its rows have no open label
    opened = None if signals else sum(map(bool, read.expected))
    return {
        "name": name,
        "kind": kind_of_set(name),
        "turns": len(data),
        "open": opened,
        "done": None if opened is None else len(data) - opened,
        "needs_you": sum(told) if told and not signals else None,
        "conversations": len(set(read.groups)),
        "provisional": getattr(data, "provisional", None),
    }


def interval_entry(**more: Any) -> dict[str, Any]:
    return {
        "level": decision_stats.LEVEL,
        "counts": "clopper_pearson",
        "scores": "conversation_bootstrap",
        "resamples": decision_stats.RESAMPLES,
        "seed": decision_stats.SEED,
        **more,
    }


OWN, OTHERS = "own", "other_conversations"
CUT_SAID = {
    OWN: "each voter's answers with its ✅ at the cut it is drawn at",
    OTHERS: "every system with a ✅ cut, and all else it fits, taken from other conversations than the ones it is scored on; "
    "served Laya is also there at its live cut",
}
WHOSE = {INVENTED: "invented", GRADED: "operator-graded"}


def protocol_entry(parts: Sequence[Part], label: str, cut: str, turns: Sequence[int], ranked: Any = None) -> dict[str, Any]:
    """`turns` is how many of each part's turns the block is on. `ranked` is what else decides the figures of a ranking."""
    first = parts[0]
    deals = decision_stats.REPEATS if cut == OTHERS else 1
    made_of = [
        [bench.set_digest(part.rows, 64) for part in parts],
        list(first.asked.items()),
        [cut, deals, decision_stats.MISS_LIMIT, interval_entry()],
        ranked,
    ]
    of = " and ".join(f"{n} {WHOSE[kind_of_set(p.dataset) or '']} turns ({p.dataset})" for n, p in zip(turns, parts))
    return {
        "id": f"study.{label}.q{open_work.QUESTION_VERSION}.{decisions.digest(made_of)[:12]}",
        "study": first.study.config["name"],
        "question_version": open_work.QUESTION_VERSION,
        "question_set": first.question_set,
        "asked": list(first.asked),
        "cut": cut,
        "deals": deals,
        "miss_limit": round(100 * decision_stats.MISS_LIMIT),
        "description": f"How well each question finds its own signal, on {of}."
        if first.dataset == decisions.SIGNALS_SET
        else f"Whether a finished agent turn still has open work, on {of}: {CUT_SAID[cut]}.",
    }


def head(block: str, part: Part) -> Block:
    """The start of a block on a whole set, each voter at its own cut."""
    data = dataset_entry(part.dataset, part.rows)
    protocol = protocol_entry([part], part.dataset, OWN, [data["turns"]])
    return {"block": block, "protocol": protocol, "dataset": data, "interval": interval_entry()}


def ranked_head(block: str, part: Part) -> Block:
    """The same on the turns of the ranking, which are fewer when a voter trained on some."""
    board = part.found["ranking"]
    whole, n, opened = dataset_entry(part.dataset, part.rows), board["n"], board["positive"]
    needs = next(iter(board["systems"].values()))["needs_misses"]["n"]
    data = whole | {
        "turns": n,
        "open": opened,
        "done": n - opened,
        "needs_you": needs if board["needs_graded"] else None,
        "conversations": board["conversations"],
        # Which labels are provisional is known of the whole set only.
        "provisional": whole["provisional"] if n == whole["turns"] else None,
    }
    ranked = [sorted(board["voters"]), board["left_out"], board["without_near"]]
    protocol = protocol_entry([part], part.dataset, OTHERS, [n], ranked)
    return {"block": block, "protocol": protocol, "dataset": data, "interval": interval_entry()}


# ── one system ────────────────────────────────────────────────────────────────


def share_entry(found: Mapping[str, Any]) -> dict[str, Any]:
    return {key: found[key] for key in ("count", "n", "value", "lo", "hi")}


def standing_of(misses: Mapping[str, Any], over: bool, measured: bool, proven: bool) -> str | None:
    """THE standing (`STUDY_STANDINGS` of the schema). None without an open turn. `over` is another half of the limit
    broken, `measured` whether NEEDS YOU was, with no miss ungraded."""
    if not misses["n"]:
        return None
    if over or misses["count"] / misses["n"] > decision_stats.MISS_LIMIT:
        return "over"
    return "misses_only" if not measured else "proven" if proven else "inside"


def scored_entry(
    shares: Mapping[str, Any], standing: str, ungraded: int, auc: Mapping[str, Any] | None, rest: Mapping[str, Any]
) -> Block:
    return {
        **{key: share_entry(shares[key]) for key in ("misses", "needs_misses", "checked")},
        "standing": standing,
        "ungraded": ungraded,
        "auc": auc and dict(auc),
        **{key: rest[key] for key in ("pr_auc", "brier", "ece")},
    }


def model_entry(part: Part, voter: str) -> Block | str:
    """A voter's own answer, or why it has no entry."""
    found = part.found["scores"].get(voter)
    if found is None:
        return "it has not answered every turn"
    if "skipped" in found:
        return found["skipped"]
    if "win_rule" not in found:
        return found.get("no_verdict", "no verdict")
    verdict, chosen_here = found["win_rule"], found["cut_chosen_here"]
    unsplit = verdict["unsplit_misses"]
    measured = bool(verdict["needs_graded"]) and verdict["needs_inside"] is not None and not unsplit
    # A cut chosen on these turns proves nothing about them.
    standing = standing_of(
        verdict["misses"], verdict["needs_inside"] is False, measured, bool(verdict["proven"]) and not chosen_here
    )
    if standing is None:
        return "no open turn is left to score it on"
    return {
        "name": voter,
        "kind": part.study.kind_of(voter),
        "cut": {"at": found["check_at"], "chosen_here": chosen_here},
        **{key: found[key] for key in ("left_out", "calibrated_on", "near_training")},
        **scored_entry(verdict, standing, unsplit, found["auc_interval"], found),
    }


def ranked_entry(part: Part, name: str) -> Block:
    """The scored figures of a system of the ranking."""
    board = part.found["ranking"]
    found = board["systems"][name]
    shares = {key: found[key]["share"] for key in ("misses", "needs_misses", "checked")}
    measured = bool(board["needs_graded"] and found["compared"] and found["compared"]["needs"]) and not found["ungraded"]
    flattered = "vs_served" not in found and board["live_cut_chosen_here"]
    standing = standing_of(
        shares["misses"], not decision_report.decision_ensembles.is_inside(found), measured, found["proven"] and not flattered
    )
    assert standing is not None  # a ranking has both classes in every fold
    return scored_entry(shares, standing, found["ungraded"], found["auc"], found)


def points(found: Mapping[str, Any]) -> dict[str, Any] | None:
    """A difference of two shares, in points per 100."""
    if found["delta"] is None:
        return None
    value, lo, hi = (None if found[key] is None else round(100 * found[key], 2) + 0.0 for key in ("delta", "lo", "hi"))
    if value is None or lo is None or hi is None:
        return {"value": value, "lo": None, "hi": None}
    return {"value": value, "lo": min(lo, value), "hi": max(hi, value)}


def ranked_latency(part: Part, name: str) -> dict[str, Any] | None:
    found = part.found["ranking"]["systems"][name]
    return latency_entry(hardware_of(part.study, found["asked"]), found["ms"])


# ── the blocks ────────────────────────────────────────────────────────────────

Say = Callable[[str], None]


def models_block(part: Part, say: Say) -> Block | None:
    systems = []
    for voter in [entry["name"] for entry in part.study.config["voters"]]:
        entry = model_entry(part, voter)
        if isinstance(entry, str):
            say(f"models: {voter}: {entry}")
        else:
            systems.append(entry)
    return head("models", part) | {"systems": systems} if systems else None


def board_of(part: Part, say: Say) -> Mapping[str, Any] | None:
    board = part.found.get("ranking", {"skipped": "nothing was ranked"})
    if "skipped" in board:
        say(f"no ranking: {board['skipped']}")
        return None
    return board


def ensembles_block(part: Part, say: Say) -> Block | None:
    if (board := board_of(part, say)) is None:
        return None
    for voter, why in board["off"].items():
        say(f"ensembles: {voter}: {why}")
    systems = []
    for name, found in board["systems"].items():
        versus = found.get("vs_served")
        systems.append(
            {
                "name": name,
                "voters": list(found["asked"]),
                "deals": {"inside": found["inside_limit"], "of": found["repeats"]},
                "requests": found["requests"],
                "latency": ranked_latency(part, name),
                "withheld": found.get("withheld", 0.0),
                "vs_served": versus
                and {
                    "misses": points(versus["misses"]),
                    "checked": points(versus["checked"]),
                    "p_holm": round(versus["checked"]["p_holm"], 6),
                },
                **ranked_entry(part, name),
            }
        )
    return ranked_head("ensembles", part) | {
        "left_out": board["left_out"],
        "without_near": board["without_near"],
        "winner": board["winner"],
        "systems": systems,
    }


def routing_block(part: Part, say: Say) -> Block | None:
    if (board := part.found.get("ranking", {})).get("systems") is None:
        return None

    def beside(name: str) -> Block | None:
        if name not in board["systems"]:
            return None
        entry = ranked_entry(part, name)
        return {"name": name, "misses": entry["misses"], "checked": entry["checked"], "latency": ranked_latency(part, name)}

    systems = []
    for name, found in board["systems"].items():
        if "first_stage" not in found:
            continue
        first, voters = found["first_stage"], list(found["asked"])
        systems.append(
            {
                "name": name,
                "first": first,
                "later": [voter for voter in voters if voter not in first],
                "passed_on": found["to_large"],
                "requests": found["requests"],
                "latency": ranked_latency(part, name),
                "first_alone": beside(f"{first[0]}:q"),
                "everyone": beside(f"{'+'.join(voters)}/stack"),
                **ranked_entry(part, name),
            }
        )
    return ranked_head("routing", part) | {"systems": systems} if systems else None


def questions_block(part: Part, say: Say) -> Block | None:
    """A voter that was asked one question has none to compare. Where there is a ranking, its rows are the block's, so a
    voter it left out has no entry."""
    board, said = part.found.get("ranking", {}).get("systems", {}), part.found.get("questions", {})
    asked, systems = part.asked, []
    if len(asked) < 2:
        return None
    for voter in [entry["name"] for entry in part.study.config["voters"]]:
        told = said.get(voter, {}).get("questions", {})
        grown, cut_down = (board.get(f"{voter}/{search}") for search in ("forward", "drop-question"))
        for question in asked:
            name, about = f"{voter}:{question}", told.get(question, {})
            if name not in (board or [name] * bool(about)):
                continue
            alone = ranked_entry(part, name) if board else None
            systems.append(
                {
                    "voter": voter,
                    "question": question,
                    "opens": question not in question_bank.POINTS_TO_DONE,
                    "signal": about.get("signal"),
                    "target": about.get("target", "open"),
                    "finds": alone["auc"] and alone["auc"]["value"] if alone else about["auc"],
                    "alone": alone,
                    "kept": {"grown": grown["kept"][question], "cut_down": cut_down["kept"][question], "fits": grown["fits"]}
                    if grown and cut_down
                    else None,
                    **{key: about.get(key) for key in ("wording", "order", "company")},
                    "correlation": [{"question": other, "rho": rho} for other, rho in about.get("correlation", {}).items()],
                }
            )
    if not systems:
        return None
    return (ranked_head if board else head)("questions", part) | {"systems": systems}


def tuned_record(study: Study, entry: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The report `laya-lab kev-train` keeps beside a tuned Kev voter's folder."""
    from laya_lab import kev_train

    raw = files.read_capped(rows.record_folder(study.base / entry["folder"]) / kev_train.REPORT_FILE, PERF_CAP)
    record = files.loads(raw) if raw is not None else None
    return record if isinstance(record, dict) and {"from", "arm", "seed", "rows"} <= record.keys() else None


def learning_curve_block(part: Part, say: Say) -> Block | None:
    from laya_lab.kev_train import released

    study, systems = part.study, []
    entries = [entry for entry in study.config["voters"] if entry["kind"] == "kev"]
    starts = {released(kev_server.SIZES[entry["size"]]): entry["name"] for entry in entries if "size" in entry}
    begun: dict[str, Block] = {}
    for entry in entries:
        if "folder" not in entry:
            continue
        voter, record = entry["name"], tuned_record(study, entry)
        if record is None or record["from"] not in starts:
            say(
                f"learning_curve: {voter}: "
                + ("no training report" if record is None else "its released voter is not in the study")
            )
            continue
        begin = starts[record["from"]]
        made = {"arm": record["arm"], "seed": record["seed"], "training_rows": record["rows"]["train"]["rows"]}
        for name, how in ((begin, {"arm": None, "seed": None, "training_rows": 0}), (voter, made)):
            if name in begun:
                continue
            scored = model_entry(part, name)
            if isinstance(scored, str):
                say(f"learning_curve: {name}: {scored}")
                continue
            begun[name] = {"name": name, "from": begin, **how, **{key: scored[key] for key in SCORED_KEYS}}
    systems = sorted(begun.values(), key=lambda one: (one["from"], one["arm"] or "", one["training_rows"], one["seed"] or 0))
    return head("learning_curve", part) | {"systems": systems} if any(one["training_rows"] for one in systems) else None


SCORED_KEYS = ("misses", "needs_misses", "checked", "standing", "ungraded", "auc", "pr_auc", "brier", "ece")


def resources_block(part: Part, say: Say) -> Block | None:
    study, systems = part.study, []
    timed = {
        voter: one["latency"][part.question_set]
        for voter, one in study.perf.items()
        if part.question_set in one.get("latency", {})
    }
    for voter in [entry["name"] for entry in study.config["voters"]]:
        where, measured = hardware_of(study, [voter]), study.perf.get(voter, {})
        # Measured on its own beats timed beside other work, and one block never mixes the two.
        ms = (
            {key.removesuffix("_ms"): value for key, value in timed.get(voter, {}).items()}
            if timed
            else part.found["request_ms"].get(voter)
        )
        memory = None
        if where != HOSTED and {"resident_mb", "peak_mb"} <= measured.keys():
            memory = {"hardware": where, "resident_mb": measured["resident_mb"], "peak_mb": measured["peak_mb"]}
        entry = {"latency": latency_entry(where, ms), "memory": memory, "cold_start_ms": measured.get("cold_start_ms")}
        if any(value is not None for value in entry.values()):
            systems.append({"name": voter, **entry})
    return head("resources", part) | {"systems": systems} if systems else None


def drop_of(invented: Mapping[str, Any], graded: Mapping[str, Any]) -> dict[str, float | None]:
    """`invented − graded` with its interval, from the interval of each: they share no turn. MOVER (Zou and Donner 2008):
    each end adds, in quadrature, how far each estimate may be off in that direction."""
    value = round(invented["value"] - graded["value"], 4) + 0.0
    if None in (invented["lo"], graded["lo"]):
        return {"value": value, "lo": None, "hi": None}
    lo = value - math.hypot(invented["value"] - invented["lo"], graded["hi"] - graded["value"])
    hi = value + math.hypot(invented["hi"] - invented["value"], graded["value"] - graded["lo"])
    return {"value": value, "lo": round(max(-1.0, lo), 4), "hi": round(min(1.0, hi), 4)}


def gap_block(invented: Part, graded: Part) -> Block | None:
    systems = []
    for voter in [entry["name"] for entry in invented.study.config["voters"]]:
        sides = {}
        for kind, part in ((INVENTED, invented), (GRADED, graded)):
            entry = model_entry(part, voter)  # `models` says why one is missing
            if not isinstance(entry, str) and entry["auc"]:
                turns = entry["misses"]["n"] + entry["checked"]["n"]
                sides[kind] = {"turns": turns, **{key: entry[key] for key in ("auc", "misses", "checked")}}
        if len(sides) == 2:
            systems.append({"name": voter, **sides, "auc_drop": drop_of(sides[INVENTED]["auc"], sides[GRADED]["auc"])})
    if not systems:
        return None
    data = {INVENTED: dataset_entry(invented.dataset, invented.rows), GRADED: dataset_entry(graded.dataset, graded.rows)}
    turns = [one["turns"] for one in data.values()]
    return {
        "block": "gap",
        "protocol": protocol_entry([invented, graded], f"{invented.dataset}-{graded.dataset}"[:40], OWN, turns),
        "datasets": data,
        "interval": interval_entry(drops="mover"),
        "systems": systems,
    }


MAKERS: dict[str, Callable[[Part, Say], Block | None]] = {
    "models": models_block,
    "ensembles": ensembles_block,
    "questions": questions_block,
    "routing": routing_block,
    "learning_curve": learning_curve_block,
    "resources": resources_block,
}


def parts_of(study: Study, say: Say) -> list[Part]:
    parts = []
    for key, found in study.scored.items():
        dataset, _, chosen = key.partition("/")
        if dataset == "intent":
            say(f"{dataset}: another question than open work")
        elif kind_of_set(dataset) is None:
            say(f"{dataset}: its labels are not all the operator's, and its turns are not invented")
        else:
            chosen = chosen or next(iter(study.config["question_sets"]))
            parts.append(Part(study, dataset, chosen, study.sets[dataset], found))
    return parts


def sayer(part: Part, left: list[str]) -> Say:
    return lambda why: left.append(f"{part.dataset}/{part.question_set}: {why}")


def blocks_of(study: Study, wanted: Sequence[str] = BLOCKS) -> tuple[list[Block], list[str]]:
    """The blocks of one run, and what was left out of them, each with why."""
    left: list[str] = []
    parts = parts_of(study, left.append)
    blocks = []
    for name in BLOCKS:
        if name not in wanted:
            continue
        if name == "gap":
            pairs = [
                (a, b) for a in parts for b in parts if (kind_of_set(a.dataset), kind_of_set(b.dataset)) == (INVENTED, GRADED)
            ]
            found = [gap_block(a, b) for a, b in pairs if a.question_set == b.question_set]
        else:
            found = [MAKERS[name](part, sayer(part, left)) for part in parts if part.found["scores"] or name == "questions"]
        blocks += [block for block in found if block is not None]
    return blocks, list(dict.fromkeys(left))


# ── the blind final test ──────────────────────────────────────────────────────


def final_head(trial: study_final.Trial, counts: Mapping[str, int]) -> Block:
    name, version = study_final.DATASET, trial.frozen.question_version
    opened, done = (sum(counts[grade] for grade in half) for half in (study_final.OPEN_GRADES, study_final.FINISHED_GRADES))
    interval = interval_entry(resamples=study_final.RESAMPLES, seed=study_final.SEED)
    return {
        "block": "ensembles",
        "protocol": {
            # The digest is of the file that names the draw, the finalists, their cuts and the test.
            "id": f"study.{name}.q{version}.{decisions.digest([trial.digest, interval])[:12]}",
            "study": f"final-{trial.frozen.id}",
            "question_version": version,
            "question_set": "asked",
            "asked": list(dict.fromkeys(question for voter in trial.frozen.voters for question in voter.asked)),
            "cut": OWN,
            "deals": 1,
            "miss_limit": round(100 * trial.limit),
            "description": f"Whether a finished agent turn still has open work, on {opened + done} {WHOSE[GRADED]} turns of the "
            f"{counts['drawn']} drawn for the blind final test ({name}): each finalist at the cut it was frozen with.",
        },
        "dataset": {
            "name": name,
            "kind": kind_of_set(name),
            "turns": opened + done,
            "open": opened,
            "done": done,
            "needs_you": counts["you"],
            "conversations": counts["conversations"],
            "provisional": None,
        },
        "interval": interval,
    }


def final_entry(trial: study_final.Trial, finalist: decision_shadow.Finalist, figures: Mapping[str, Any]) -> Block | None:
    """One finalist as the judging left it. None without an open turn."""
    verdict, compared = figures["systems"][finalist.name], figures["comparisons"].get(finalist.name)
    needs_inside, unsplit = verdict["needs_inside"], verdict["unsplit_misses"]
    measured = verdict["needs_misses"]["n"] > 0 and needs_inside is not None and not unsplit
    standing = standing_of(verdict["misses"], needs_inside is False, measured, verdict["proven"])
    if standing is None:
        return None
    by_grade = figures["auc"][finalist.name]
    return {
        "name": finalist.name,
        "voters": [voter.name for voter in trial.frozen.voters if voter.name in finalist.voters],
        "deals": {"inside": int(verdict["inside_limit"]), "of": 1},
        "requests": len(finalist.voters),
        "latency": None,
        "withheld": 0.0,
        "vs_served": compared
        and {
            "misses": points(compared["misses"]),
            "checked": points(compared["checked"]),
            "p_holm": round(compared["checked"]["p_holm"], 6),
        },
        **scored_entry(verdict, standing, unsplit, None, dict.fromkeys(("pr_auc", "brier", "ece"))),
        "miss_upper": verdict["miss_upper"],
        "auc_by_grade": {"needs_you": by_grade["you"], "running": by_grade["running"]},
    }


def final_block(trial: study_final.Trial, figures: Mapping[str, Any]) -> Block | None:
    """THE BLIND FINAL TEST of the module note, in the finalists' own order: the baseline first."""
    if trial.limit != decision_stats.MISS_LIMIT:
        raise ValueError("the final test was frozen with another miss limit than a study file states")
    systems = [entry for one in trial.frozen.finalists if (entry := final_entry(trial, one, figures)) is not None]
    if not systems:
        return None
    ranked = {"left_out": 0, "without_near": False, "winner": figures["winner"]}
    return final_head(trial, figures["counts"]) | ranked | {"systems": systems}


def blind_checks(system: Block) -> Block:
    """The final chart needs no per-grade scores, comparisons, timings or voter details."""
    return {
        "kind": "checks",
        "name": system["name"],
        "standing": system["standing"],
        "misses": share_entry(system["misses"]),
        "checked": share_entry(system["checked"]),
    }


def blind_gap(final: Block, invented: Block, voter: str, public_auc: Sequence[float], blind_auc: Sequence[float]) -> Block:
    """Compare the served question on two sets from aggregate AUCs alone. The frozen finalists may have
    answered other questions too, so their operating points do not describe this comparison."""
    graded, protocol = final["dataset"], final["protocol"]
    if invented["kind"] != INVENTED or graded["kind"] != GRADED or "q" not in protocol["asked"]:
        raise ValueError("a blind gap needs invented and operator-graded turns and the served question")
    version = protocol["question_version"]
    digest = decisions.digest([protocol["id"], invented, voter, "q"])[:12]

    def side(dataset: Block, estimate: Sequence[float]) -> Block:
        value, lo, hi = estimate
        if not 0 <= lo <= value <= hi <= 1:
            raise ValueError("invalid AUC interval")
        return {"turns": dataset["turns"], "auc": {"value": value, "lo": lo, "hi": hi}}

    return {
        "block": "gap",
        "protocol": {
            "id": f"study.gap.q{version}.{digest}",
            "study": protocol["study"],
            "question_version": version,
            "question_set": "alone",
            "asked": ["q"],
            "cut": OWN,
            "deals": 1,
            "miss_limit": protocol["miss_limit"],
            "description": "The same open-work question on the public invented suite and one operator's blind grades. "
            "AUC measures ranking across cuts.",
        },
        "datasets": {INVENTED: invented, GRADED: graded},
        "interval": final["interval"],
        "systems": [{"kind": "auc", "name": voter, INVENTED: side(invented, public_auc), GRADED: side(graded, blind_auc)}],
    }


def load_final(chosen: str, digest: str) -> tuple[study_final.Trial, Mapping[str, Any]]:
    """The final test whose folder has `digest`, the first 12 of its frozen file's, and the figures its first judging kept."""
    base = paths.laya_dir()
    frozen = files.read_capped(decision_shadow.finalists_path(base, chosen), decision_shadow.FILE_CAP)
    whole = blind_study.digest_of(frozen) if frozen is not None else ""
    if not whole.startswith(digest):
        raise ValueError(f"no finalists {chosen!r} with the digest {digest} in this store")
    trial = study_final.open_trial(base, whole, chosen)
    raw = files.read_capped(trial.folder / study_final.JUDGED_FILE, study_final.JUDGED_CAP)
    if raw is None:
        raise ValueError("the final test is not judged yet: `laya-lab study final judge` does that, once")
    kept = files.loads(raw)
    figures = kept.get("figures") if isinstance(kept, dict) and kept.get("digest") == trial.digest else None
    named = [finalist.name for finalist in trial.frozen.finalists]
    if not isinstance(figures, dict) or not isinstance(figures.get("systems"), dict) or [*figures["systems"]] != named:
        raise ValueError(f"{study_final.JUDGED_FILE} is not the judging of these finalists")
    return trial, figures


def final_blocks(
    chosen: str, digest: str, *, private: bool, wanted: Sequence[str]
) -> tuple[list[Block], list[str], Mapping[str, Sequence[bench.Row]]]:
    """The final test's block, what was left out and why, and the drawn turns, for the check that none of them leaves."""
    if not private:
        return [], [f"{study_final.DATASET}: the operator's turns, and --private was not given"], {}
    if "ensembles" not in wanted:
        return [], [f"{study_final.DATASET}: the final test has an ensembles block and no other"], {}
    trial, figures = load_final(chosen, digest)
    try:
        block = final_block(trial, figures)
    except (KeyError, TypeError, AttributeError):
        raise ValueError(f"{study_final.JUDGED_FILE} does not hold the figures of a judging") from None
    left = [] if block else [f"{study_final.DATASET}: no open turn is graded"]
    return [block] if block else [], left, {study_final.DATASET: trial.rows}


# ── the file ──────────────────────────────────────────────────────────────────

#: Every key a file may carry. The schema owns the shape: a test holds the two together through the fixture.
_KEYS = """
    v fixture generated_at commit blocks block protocol dataset datasets interval systems
    id study question_version question_set asked cut deals miss_limit description
    name kind turns open done needs_you conversations provisional
    level counts scores resamples seed drops
    misses needs_misses checked standing ungraded auc pr_auc brier ece count n value lo hi
    at chosen_here left_out calibrated_on near_training
    voters inside of requests latency withheld vs_served p_holm without_near winner
    hardware mean_ms p50_ms p90_ms p99_ms memory resident_mb peak_mb cold_start_ms
    voter question opens signal target finds alone kept grown cut_down fits wording order company mean most correlation rho
    first later passed_on first_alone everyone
    invented operator_graded auc_drop
    from arm training_rows
    miss_upper auc_by_grade running misses_without_near
"""
KEYS = frozenset(_KEYS.split())
#: What a string may be: an id, a date, a commit or a system's name. Never a sentence.
AN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+:/_-]{0,159}( \(live\))?")
#: The operator's row keys, a conversation's hash, and a decision's id.
A_ROW = re.compile(r"[0-9a-f]{12}|[0-9a-f]{16}|\d{8}T\d{6}-[0-9a-f]{12}")


def refuse(payload: Mapping[str, Any]) -> None:
    """WHAT NEVER LEAVES of the module note. A ValueError names the place and never repeats what was there."""

    def walk(value: Any, where: str) -> None:
        if isinstance(value, Mapping):
            for key, inner in value.items():
                if key not in KEYS:
                    raise ValueError(f"{where}: a key no study file has; nothing was written")
                if key != "description":
                    walk(inner, f"{where}.{key}")
        elif isinstance(value, (list, tuple)):
            for at, inner in enumerate(value):
                walk(inner, f"{where}[{at}]")
        elif isinstance(value, str) and (not AN_ID.fullmatch(value) or A_ROW.fullmatch(value)):
            raise ValueError(f"{where}: a text or a row's id, where a name belongs; nothing was written")

    walk(payload, "file")
    for at, block in enumerate(payload["blocks"]):
        where, sets = f"blocks[{at}]", [block["dataset"]] if block.get("dataset") else list(block.get("datasets", {}).values())
        if not (block.get("protocol") or {}).get("id"):
            raise ValueError(f"{where}: no protocol; nothing was written")
        if not sets or not all(files.is_count(one.get("turns")) and one["turns"] and one.get("kind") for one in sets):
            raise ValueError(f"{where}: no row count or dataset kind; nothing was written")
    named = [(block["block"], block["protocol"]["study"], block["protocol"]["id"]) for block in payload["blocks"]]
    if len(set(named)) < len(named):
        raise ValueError("two runs hold the same block of one study: export one of them; nothing was written")


def payload_of(blocks: Sequence[Block], *, generated_at: str, commit: str | None, fixture: bool = False) -> Block:
    marked = {"fixture": True} if fixture else {}
    return {"v": VERSION, **marked, "generated_at": generated_at, "commit": commit, "blocks": list(blocks)}


WIDTH = 150


def compact(value: Any, indent: str = "") -> str:
    """JSON with each object or list on one line when it fits, so that a system is a few lines and not eighty."""
    flat = json.dumps(value, allow_nan=False, ensure_ascii=False)
    if len(indent) + len(flat) <= WIDTH or not isinstance(value, (dict, list)) or not value:
        return flat
    deeper = indent + "  "
    if isinstance(value, dict):
        inner = [f"{deeper}{json.dumps(key, ensure_ascii=False)}: {compact(one, deeper)}" for key, one in value.items()]
    else:
        inner = [deeper + compact(one, deeper) for one in value]
    opening, closing = "{}" if isinstance(value, dict) else "[]"
    return f"{opening}\n" + ",\n".join(inner) + f"\n{indent}{closing}"


def write(payload: Block, sets: Mapping[str, Sequence[bench.Row]], out_dir: Path, day: str, notes: str) -> Path:
    """`<out_dir>/<day>.json`, whole, or a ValueError or RuntimeError and nothing."""
    refuse(payload)
    return bench.write_results(payload, sets, out_dir, day, notes, dump=compact)


# ── the command ───────────────────────────────────────────────────────────────


def load(run: str, *, private: bool, wanted: Sequence[str], near: bool) -> Study:
    folder = decisions.run_folder(run)
    if not folder.is_dir():
        raise ValueError(f"no run {run!r} in this store")
    config, hardware = decisions.run_config(folder), machine_label()
    sets = decisions.datasets(private, False, config["datasets"])
    ranked = bool({"ensembles", "questions", "routing"} & set(wanted))
    scored = decision_report.scored(folder, config, sets, None, ranked, near)
    return Study(config, sets, scored, hardware, read_perf(folder, hardware), paths.laya_dir())


def export(
    runs: Sequence[str],
    *,
    private: bool = False,
    wanted: Sequence[str] = BLOCKS,
    near: bool = True,
    out_dir: Path | None = None,
    day: str | None = None,
) -> int:
    """The command. `out_dir` and `day` say where the file goes (default: this checkout's `bench/studies/`, today)."""
    if unknown := set(wanted) - set(BLOCKS):
        raise ValueError(f"no such block: {', '.join(sorted(unknown))}. One of {', '.join(BLOCKS)}")
    blocks: list[Block] = []
    asked: dict[str, Sequence[bench.Row]] = {}
    for run in runs:
        sets: Mapping[str, Sequence[bench.Row]]
        if final := FINAL_RUN.fullmatch(run):
            made, left, sets = final_blocks(final[1], final[2], private=private, wanted=wanted)
        else:
            loaded = load(run, private=private, wanted=wanted, near=near)
            made, left = blocks_of(loaded, wanted)
            sets = loaded.sets
        blocks += made
        asked |= {f"{run}/{name}": data for name, data in sets.items()}
        for line in left:
            print(f"  left out, {run}: {line}")
    if not blocks:
        print("[laya-lab] study export: no block to write; nothing was written")
        return 1
    day, default = day or date.today().isoformat(), paths.REPO_ROOT.joinpath(*STUDIES_DIR)
    out_dir = out_dir or default
    payload = payload_of(blocks, generated_at=rows.utc_stamp(), commit=bench.head_commit(paths.REPO_ROOT))
    write(payload, asked, out_dir, day, source.read_operator_notes(paths.laya_dir()).text)
    for block in blocks:
        on = [block["dataset"]] if "dataset" in block else list(block["datasets"].values())
        turns = " and ".join(f"{one['turns']} {WHOSE[one['kind']]} turns ({one['name']})" for one in on)
        print(f"  {block['block']:<15}{block['protocol']['question_set']:<12}{turns} · {len(block['systems'])} rows")
    # The checkout's own file is named from the checkout: a terminal line is pasted into reports.
    print(f"  study → {'/'.join((*STUDIES_DIR, f'{day}.json')) if out_dir == default else out_dir / f'{day}.json'}")
    if any(GRADED in json.dumps(block) for block in blocks):
        print("  It holds aggregates of the operator's turns: only they decide whether it is committed.")
    return 0


def command(args: argparse.Namespace) -> int:
    """`laya-lab study export`: 0 written · 1 refused or nothing to write, with the reason."""
    try:
        return export(args.run, private=args.private, wanted=args.blocks.split(","), near=not args.without_near)
    except (ValueError, RuntimeError, OSError, files.SourceError) as error:
        print(f"[laya-lab] study export: {infer.why_line(error)}")
        return 1
