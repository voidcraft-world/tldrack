"""A decision study: the same questions put to many voters, collected so that it resumes, and scored offline.

    laya-lab study collect --run <run> --voter <name> [--study <name>] [--private]
    laya-lab study status --run <run>
    laya-lab study report --run <run> [--private]          # decision_report.py
    python -m laya_lab.decisions <voter> | report          # the first study's own command, on the same code

THE CONFIG is `lab/studies/<name>.json`, public: `voters` (`KINDS`, each entry's keys in `VOTER_KEYS`), `question_sets`
(ids of `known_questions`, in the order asked), `datasets` (`DATASETS`) and `repeats` (each question asked together again
that many times). `modes` may name how a set reaches the model (`question_bank.py` § MODES), `together` first: left out,
it is that alone, one request per set. Another mode is asked once, and only of a set with more than one question. `groups` may name the voters to combine, a list each, the smallest first
(`decision_ensembles.systems_for`); left out, they are `GROUPS`. `hosted_path` may name another OpenRouter path than
`decision_voters.HOSTED_PATH`; it is part of a hosted file's fingerprint, in `runtime`. The intent set always asks its own one question, and a voter that answers one question only (the
floor, the rules) is asked that one, and never the signals set, which has no label for it. A path in place of the name reads a config that names something of this machine,
such as a local checkpoint. A run keeps its config and the config's digest in `study.json`, so another one is refused
under the same run. A run without one is the first study's (`FIRST`).

THE FILES are `<laya store>/evals/decisions/<run>/<voter>-<dataset>.<question set>.r<repeat>.jsonl`, private, with the mode
before the repeat when it is not `together`. The first line is the fingerprint: who answered (`decision_voters.IDENTITY`),
what was asked (`asked`: the questions in order) and in which `mode` (a file without one was asked together), of which rows in which order (`inputs`; for a voter that reads the raw states, those parts too), and the code's commit. Then one line per answered row, written as it is answered:
`{"i": row, "p": {question: p}, "ms": time}`, where a row asked in several requests has their times added up. No text, key or label is in it.

ONE REVISION. All of a voter's files in a run come from one revision of it, across datasets and repeats: a repeat measures
how far one model's answer moves, not one model against the next. A reply from another revision is refused before it is
written. A Laya voter has one for the open-work sets and one for the intent set, which its base model answers.

RESUMING. A second collect keeps every answered row and asks only the rest, so a killed run ends in the file one run
writes. A line torn by the kill is dropped and its row asked again. A fingerprint that differs is refused, never mixed:
collect under a new run name. The commit is the one part that may differ, because the questions and the rendered rows
are already digested: a resume at another commit adds a `{"commit": …}` line where it took over.

The first study wrote one `<voter>-<dataset>.json` per set, whole, with one digest. Those files are read as they are.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import functools
import hashlib
import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from laya_lab import bench, data, golden, infer, kev_server, question_bank, siblings
from laya_lab import open_work_data as source
from laya_lab import decision_voters as voters
from laya_bridge import files, lab_files, paths, review_data, signals

WORK = voters.WORK
INTENT = golden.SUITES["agent-turn-intent"]
MATCHED = golden.SUITES["agent-open-work-matched"]
#: The six the first study asked beside the served question.
PANEL = {
    name: question_bank.BY_ID[name].asked["instructions"]
    for name in ("approval", "failed", "promised", "asking", "read", "blocked")
}
#: The set whose rows are labelled for every signal and not for open work.
SIGNALS_SET = "signals"
# Pin the actual ordered, rendered public inputs. A modified fixture or state builder requires review before egress.
PUBLIC = "ff1035c97b62f48cebcd895ca96f602536fc3eefdde9d4c9ba548fa70c73c228"
Sets = dict[str, list[bench.Row]]

STUDIES = siblings.REPO / "lab" / "studies"
FIRST = "first"
#: Each private set's label source (`heldout.labels_of`): the operator's own, or Sonnet's with the operator's on top.
PRIVATE_SETS = {"heldout": "operator", "merged": "merged"}
DATASETS = (*voters.PUBLIC_SETS, *PRIVATE_SETS)
#: The question set a one-question voter's file and the intent set's file are named for. No config may use them.
ONE, INTENT_SET = "q", "intent"
KINDS: dict[str, type[voters.Voter]] = {
    "laya": voters.Laya,
    "kev": voters.Kev,
    "hosted": voters.Hosted,
    "endpoint": voters.Loopback,
    "floor": voters.Floor,
    "rules": voters.Rules,
}
#: What an entry of each kind must hold beside `name` and `kind`, as alternatives.
VOTER_KEYS: dict[str, tuple[frozenset[str], ...]] = {
    "laya": (frozenset({"model"}),),
    "kev": (frozenset({"size"}), frozenset({"folder"})),
    "hosted": (frozenset({"model"}), frozenset({"model_env"})),
    "endpoint": (frozenset({"url", "revision"}),),
    "floor": (frozenset(),),
    "rules": (frozenset(),),
}
OPTIONAL_KEYS = {"endpoint": frozenset({"model", "runtime", "precision", "device", "record"})}
NAME = re.compile(r"[a-z0-9][a-z0-9.-]{0,39}")
SET_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
RUN = re.compile(r"[A-Za-z0-9]{1,64}")
HOSTED_PATH = re.compile(r"/api/[a-z0-9]{1,16}/decisions")
REPEATS_MAX = 20
#: What a study without `groups` combines, of the voters it has.
GROUPS = (
    ("laya-served", "kev-0.8b"),
    ("laya-served", "kev-4b"),
    ("kev-0.8b", "kev-4b"),
    ("laya-served", "kev-0.8b", "kev-4b"),
    ("laya-served", "kev-4b", "hosted"),
)
ANOTHER_CONFIG = "this run was started under another config, choose a new --run"
CONFIG_CAP = 256 * 1024
SHEET_CAP = 32 * 1024 * 1024
#: The parts of a fingerprint that must match for a row to be kept.
SAME = ("voter", "dataset", "questions", "mode", "repeat", *voters.IDENTITY, "asked", "inputs", "rows")


def questions(name: str) -> dict[str, Any]:
    """What the first study asked of the set `name`, in its order."""
    if name == "intent":
        return {"q": INTENT.question}
    return {"q": WORK.question, **{k: {"type": "noul", "instructions": v} for k, v in PANEL.items()}}


def known_questions(name: str) -> dict[str, Any]:
    """Every question the set `name` may be asked: the bank, except that the intent set has its own one."""
    return questions(name) if name == "intent" else {**{q.id: q.asked for q in question_bank.BANK}, **questions(name)}


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


# ── the rows ──────────────────────────────────────────────────────────────────


class Turn(NamedTuple):
    """What the store knows of a private row beside its text and label. None where it does not know."""

    #: How the operator's card for it was drawn (`review_data`'s strata).
    stratum: str | None
    #: The operator's four-way grade: done · read · running · you.
    needs: str | None
    #: A hash of the conversation it came from (`open_work_data.ledger_sessions`).
    session: str | None
    #: When the operator last answered its card.
    labelled_at: str | None = None


class PrivateRows(bench.Rows):
    """A private set's rows, with each one's `Turn` in the same order. `sessions` is the ledger's, by key: it names
    conversations, so it stays in memory."""

    def __init__(
        self,
        rows: Sequence[bench.Row],
        raws: Sequence[Any],
        turns: Sequence[Turn],
        excluded: Mapping[str, int] | None = None,
        sessions: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(rows, raws, excluded)
        self.turns = list(turns)
        self.sessions = sessions or {}


class SuiteRows(bench.Rows):
    """A public suite's rows, the provisional cases included: a study says that they are, and is no headline."""

    def __init__(self, cases: Sequence[Mapping[str, Any]], suite: golden.Suite) -> None:
        # A case labelled for signals has no open label. Its place holds False, which nothing reads (`SIGNALS_SET`), so
        # mending a signal's label leaves the answers standing.
        super().__init__(
            [(case["id"], suite.build_state(case["state"]), case.get("expected", False)) for case in cases],
            [case["state"] for case in cases],
        )
        self.provisional = sum(map(lab_files.is_provisional, cases))
        #: One mapping per row, signal to label. None for a suite labelled for open work.
        self.labels = [case["labels"] for case in cases] if cases and "labels" in cases[0] else None
        #: Which cases tell of one thing, so that no fold splits them: a pair's two lengths, a scenario's two turns.
        self.groups = [next((t for t in case["tags"] if t.startswith(("pair-", "scenario-"))), case["id"]) for case in cases]


def rows_at(rows: Sequence[bench.Row], index: Sequence[int]) -> Sequence[bench.Row]:
    """The rows at `index`, with all that is known beside each."""
    if len(index) == len(rows):
        return rows
    raws, turns = raws_of(rows), getattr(rows, "turns", None)
    kept, theirs = [rows[i] for i in index], [raws[i] for i in index]
    return bench.Rows(kept, theirs) if turns is None else PrivateRows(kept, theirs, [turns[i] for i in index])


def conversation(session: str) -> str:
    return digest(["study-session", session])[:12]


def turns_of(base: Path, rows: Sequence[bench.Row], sessions: Mapping[str, str]) -> list[Turn]:
    labels = source.operator_fold(base).labels
    out = []
    for key, _state, _is_open in rows:
        label, session = labels.get(key), sessions.get(key)
        out.append(
            Turn(
                label.get("stratum") if label else None,
                review_data.grade_of(label) if label else None,
                conversation(session) if session else None,
                label.get("at") if label else None,
            )
        )
    return out


def datasets(private: bool, hosted: bool, names: Sequence[str] = (*voters.PUBLIC_SETS, "heldout")) -> Sets:
    """The sets of `names` a voter may see, in `DATASETS` order: the public ones, and with `private` the private ones."""
    if hosted and private:
        raise ValueError("OpenRouter is public-only")
    long = bench.long_rows(WORK)
    if not long or not WORK.build_state_at:
        raise ValueError("long cases missing")
    sets: Sets = {
        "golden": bench.golden_rows(WORK.name, WORK),
        "long": bench.Rows([(i, WORK.build_state_at(raw, 5), y) for (i, _, y), raw in zip(long, long.raws)], long.raws),
        "intent": bench.golden_rows(INTENT.name, INTENT),
        "matched": SuiteRows(golden.load_cases(paths.PUBLIC_GOLDEN_DIR / f"{MATCHED.name}.jsonl"), MATCHED),
        SIGNALS_SET: SuiteRows(golden.load_signal_cases(signals.suite_path()), WORK),
    }
    if hosted and digest([sets, known_questions("golden"), known_questions("intent")]) != PUBLIC:
        raise ValueError("review changed public cases before sending")
    sessions: Mapping[str, str] = {}
    for name, labels in PRIVATE_SETS.items():
        if not private or name not in names:
            continue
        base = paths.laya_dir()
        local, why = bench.load_sets(base, WORK.name, WORK, labels=labels)
        if "heldout" not in local:
            raise ValueError(why or "no operator holdout")
        rows = local["heldout"]
        sessions = sessions or source.ledger_sessions()
        turns = turns_of(base, rows, sessions)
        sets[name] = PrivateRows(rows, getattr(rows, "raws", []), turns, getattr(rows, "excluded", None), sessions)
    return {name: rows for name, rows in sets.items() if name in names}


# ── the config ────────────────────────────────────────────────────────────────


def check_voter(entry: Any) -> None:
    if not isinstance(entry, dict) or not all(isinstance(value, str) and value for value in entry.values()):
        raise ValueError("study config: a voter is an object of strings")
    name, kind = entry.get("name", ""), entry.get("kind", "")
    keys = entry.keys() - {"name", "kind"} - OPTIONAL_KEYS.get(kind, frozenset())
    if not NAME.fullmatch(name) or keys not in VOTER_KEYS.get(kind, ()):
        raise ValueError(f"study config: voter {name!r} is not a {' | '.join(KINDS)} entry with that kind's keys")
    if kind == "endpoint" and not infer.is_loopback_url(entry["url"]):
        raise ValueError(f"study config: voter {name!r} is not on this machine")
    if "size" in entry and entry["size"] not in kev_server.SIZES:
        raise ValueError(f"study config: voter {name!r} is not a Kev size: {', '.join(kev_server.SIZES)}")
    for key in entry.keys() & {"folder", "record"}:
        if Path(entry[key]).is_absolute() or ".." in Path(entry[key]).parts:
            raise ValueError(f"study config: voter {name!r} names its {key} inside the laya store")


def check_config(config: Any) -> dict[str, Any]:
    """The config, or a ValueError that says what is wrong with it."""
    if not isinstance(config, dict) or config.keys() - {"about", "groups", "hosted_path", "modes"} != {
        "name",
        "voters",
        "question_sets",
        "datasets",
        "repeats",
    }:
        raise ValueError(
            "study config: name, voters, question_sets, datasets and repeats, and nothing else but about, groups, hosted_path and modes"
        )
    if not isinstance(config["name"], str) or not SET_NAME.fullmatch(config["name"]):
        raise ValueError("study config: a name of a-z, 0-9 and -")
    if not isinstance(path := config.get("hosted_path", voters.HOSTED_PATH), str) or not HOSTED_PATH.fullmatch(path):
        raise ValueError("study config: hosted_path is /api/<version>/decisions")
    if not isinstance(config["voters"], list) or not config["voters"]:
        raise ValueError("study config: no voters")
    for entry in config["voters"]:
        check_voter(entry)
    names = [entry["name"] for entry in config["voters"]]
    if len(set(names)) != len(names):
        raise ValueError("study config: two voters share a name")
    groups = config.get("groups", [])
    if not isinstance(groups, list) or not all(
        isinstance(group, list) and len(group) > 1 and all(v in names for v in group) and len(set(group)) == len(group)
        for group in groups
    ):
        raise ValueError("study config: groups are lists of two or more of its voters, each named once")
    known, sets = question_bank.BY_ID, config["question_sets"]
    if not isinstance(sets, dict) or not sets:
        raise ValueError("study config: no question sets")
    for name, ids in sets.items():
        if not SET_NAME.fullmatch(name) or name in (ONE, INTENT_SET):
            raise ValueError(f"study config: {name!r} cannot name a question set")
        if not isinstance(ids, list) or not ids or any(i not in known for i in ids) or len(set(ids)) != len(ids):
            raise ValueError(f"study config: question set {name!r} is not a list of different known questions")
    modes = config.get("modes", [question_bank.TOGETHER])
    if (
        not isinstance(modes, list)
        or not all(map(question_bank.is_mode, modes))
        or modes[:1] != [question_bank.TOGETHER]
        or len(set(modes)) != len(modes)
    ):
        raise ValueError("study config: modes are together, then any of alone and shuffled-<seed>, each named once")
    chosen = config["datasets"]
    if not isinstance(chosen, list) or not chosen or any(name not in DATASETS for name in chosen):
        raise ValueError(f"study config: datasets are {', '.join(DATASETS)}")
    if not files.is_count(config["repeats"]) or not 1 <= config["repeats"] <= REPEATS_MAX:
        raise ValueError(f"study config: repeats is 1 to {REPEATS_MAX}")
    return config


def read_config(study: str) -> dict[str, Any]:
    """The checked config `lab/studies/<study>.json`, or the file at a path that ends in `.json`."""
    path = Path(study) if study.endswith(".json") else STUDIES / f"{study}.json"
    raw = files.read_capped(path, CONFIG_CAP) if study.endswith(".json") or SET_NAME.fullmatch(study) else None
    if raw is None:
        raise ValueError(f"no study config {study!r}")
    config = check_config(files.loads(raw))
    if path.stem != config["name"]:
        raise ValueError(f"study config: {path.name} names itself {config['name']!r}")
    return config


def run_folder(run: str) -> Path:
    if not RUN.fullmatch(run):
        raise ValueError("use an alphanumeric run name")
    return paths.laya_dir() / "evals" / "decisions" / run


def run_config(folder: Path, study: str | None = None) -> dict[str, Any]:
    """The run's config: the one it kept, else `study`, else the first study's. `study` must be the one it kept."""
    raw = files.read_capped(folder / "study.json", CONFIG_CAP)
    if raw is None:
        return read_config(study or FIRST)
    kept = files.loads(raw)
    config = check_config(kept.get("config") if isinstance(kept, dict) else None)
    if digest(config) != kept.get("digest"):
        raise ValueError("the run's study.json was edited: its config is not the one its digest names")
    if study is not None and digest(read_config(study)) != kept["digest"]:
        raise ValueError(ANOTHER_CONFIG)
    return config


@contextlib.contextmanager
def run_lock(folder: Path) -> Iterator[None]:
    """Held for a moment, by whoever writes what the whole run must agree on: its config, a file's first answers."""
    with data.open_private(folder / ".lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def keep_config(folder: Path, config: dict[str, Any]) -> None:
    with run_lock(folder):
        kept = files.read_capped(folder / "study.json", CONFIG_CAP)
        if kept is None:
            data.atomic_write_text(folder / "study.json", data.jsonl_line({"config": config, "digest": digest(config)}))
        elif files.loads(kept).get("digest") != digest(config):
            raise ValueError(ANOTHER_CONFIG)


# ── a voter's file ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Job:
    """One file to collect: a voter's answers to one set of questions about one dataset, once."""

    voter: str
    dataset: str
    #: The question set's name.
    questions: str
    repeat: int
    #: The question ids, in the order asked.
    ids: tuple[str, ...]
    kind: type[voters.Voter]
    #: How they reach the model (`question_bank.py` § MODES).
    mode: str = question_bank.TOGETHER

    @property
    def together(self) -> bool:
        return self.mode == question_bank.TOGETHER

    @property
    def set_name(self) -> str:
        """The question set, with the mode when it is not the usual one."""
        return self.questions if self.together else f"{self.questions}.{self.mode}"

    @property
    def file(self) -> str:
        return f"{self.voter}-{self.dataset}.{self.set_name}.r{self.repeat}.jsonl"

    @property
    def first_file(self) -> str | None:
        """The first study's file of the same answers, when there could be one."""
        asked = questions(self.dataset)
        return f"{self.voter}-{self.dataset}.json" if self.repeat == 1 and self.together and self.ids == tuple(asked) else None

    def asked(self) -> dict[str, Any]:
        known = known_questions(self.dataset)
        return {name: known[name] for name in self.ids}


def jobs_of(config: Mapping[str, Any], entry: Mapping[str, Any], names: Sequence[str] | None = None) -> Iterator[Job]:
    """What `entry` answers in this study, over the datasets of `names` (all of the config's by default)."""
    kind = KINDS[entry["kind"]]
    for dataset in DATASETS:
        if dataset not in (config["datasets"] if names is None else names) or (kind.work_only and dataset == "intent"):
            continue
        if entry["kind"] == "hosted" and dataset in PRIVATE_SETS:
            continue
        if kind.one_question and dataset == SIGNALS_SET:
            continue
        sets = {INTENT_SET: ["q"]} if dataset == "intent" else {ONE: ["q"]} if kind.one_question else config["question_sets"]
        for name, ids in sets.items():
            for repeat in range(1, config["repeats"] + 1):
                yield Job(entry["name"], dataset, name, repeat, tuple(ids), kind)
            for mode in config.get("modes", ())[1:] if len(ids) > 1 else ():
                yield Job(entry["name"], dataset, name, 1, tuple(ids), kind, mode)


class Sheet(NamedTuple):
    """What a voter's file holds."""

    header: dict[str, Any] | None
    #: `(p by question, ms)` per answered row, in row order.
    answers: list[tuple[Any, Any]]
    #: Every commit that wrote to it, in order.
    commits: list[str]
    #: Where its last whole line ends.
    end: int


def read_sheet(path: Path) -> Sheet:
    raw = files.read_capped(path, SHEET_CAP) or b""
    end = raw.rfind(b"\n") + 1
    lines = [files.loads(line) for line in raw[:end].splitlines()]
    if not lines:
        return Sheet(None, [], [], 0)
    if not all(isinstance(line, dict) for line in lines):
        raise ValueError(f"{path.name}: not a study file")
    header = {"mode": question_bank.TOGETHER, **lines[0]}  # a file from before there were modes says none
    answers: list[tuple[Any, Any]] = []
    if any(key not in header for key in (*SAME, "commit")):
        raise ValueError(f"{path.name}: not a study file")
    commits = [str(header["commit"])]
    for line in lines[1:]:
        if line.keys() == {"commit"}:
            commits.append(str(line["commit"]))
        elif line.get("i") == len(answers) and line.keys() == {"i", "p", "ms"}:
            answers.append((line["p"], line["ms"]))
        else:
            raise ValueError(f"{path.name}: its rows are not in order")
    if len(answers) > header["rows"]:
        raise ValueError(f"{path.name}: more answers than rows")
    return Sheet(header, answers, commits, end)


def raws_of(rows: Sequence[bench.Row]) -> Sequence[Any]:
    return getattr(rows, "raws", None) or [None] * len(rows)


def fingerprint(job: Job, rows: Sequence[bench.Row]) -> dict[str, Any]:
    """The part of a file's fingerprint that the study decides; the voter's identity is the rest."""
    read = [job.kind.reads(job.dataset, raw) for raw in raws_of(rows)]
    inputs: Any = rows if all(part is None for part in read) else [rows, read]
    return {
        "voter": job.voter,
        "dataset": job.dataset,
        "questions": job.questions,
        "mode": job.mode,
        "repeat": job.repeat,
        "asked": digest(list(job.asked().items())),
        "inputs": digest(inputs),
        "rows": len(rows),
    }


class OtherInputs(ValueError):
    """A file answers other rows or questions than today's, or came from another voter than the one asked now."""


def refuse_changed(name: str, header: Mapping[str, Any], found: Mapping[str, Any]) -> None:
    changed = [key for key in SAME if key in found and header[key] != found[key]]
    if changed:
        raise OtherInputs(f"{name}: mismatched {', '.join(changed)}; collect under a new --run")


def held_revision(folder: Path, config: Mapping[str, Any], entry: Mapping[str, Any], dataset: str) -> str | None:
    """The one revision this run already holds of what answers `dataset` for a voter; None when it has no answer yet."""
    found = set()
    for job in jobs_of(config, entry):
        if job.kind.own_intent_model and (job.dataset == "intent") != (dataset == "intent"):
            continue
        first = files.read_capped(folder / job.first_file, SHEET_CAP) if job.first_file else None
        header = files.loads(first) if first is not None else read_sheet(folder / job.file).header
        if header is not None:
            found.add(str(header["revision"]))
    if len(found) > 1:
        raise ValueError(f"{entry['name']}: this run holds two revisions of it, {' and '.join(sorted(found))}")
    return found.pop() if found else None


def refuse_another_revision(voter: str, held: str | None, answered: str) -> None:
    if held and answered and held != answered:
        raise ValueError(f"{voter}: mismatched revision, this run holds {held} and {answered} answers; collect under a new --run")


def code_commit() -> str:
    """The checkout's commit, with a digest of what the tracked files changed since."""
    commit = bench.head_commit(siblings.REPO)
    if commit is None:
        return voters.UNSTATED
    command = ["git", "-C", str(siblings.REPO), "diff", "--no-ext-diff", "--binary", "HEAD"]
    changed = subprocess.run(command, capture_output=True, timeout=30, check=True).stdout
    return f"{commit}+{hashlib.sha256(changed).hexdigest()[:12]}" if changed else commit


# ── collecting ────────────────────────────────────────────────────────────────


def probability(p: Any) -> float:
    if not files.is_p(p):
        raise ValueError("expected a finite probability")
    return float(p)


def unpack(reply: Any, asked: Mapping[str, Any]) -> dict[str, float]:
    answers = reply.get("answers") if isinstance(reply, dict) else None
    if not isinstance(answers, dict) or answers.keys() != asked.keys():
        raise ValueError("incomplete answer set")
    return {k: probability(answers[k].get("noul") if isinstance(answers[k], dict) else None) for k in asked}


def first_study_holds(folder: Path, job: Job, rows: Sequence[bench.Row], revision: str) -> bool:
    """Whether the first study's file already answers this job. One that answers something else is refused."""
    raw = files.read_capped(folder / job.first_file, SHEET_CAP) if job.first_file else None
    if raw is None:
        return False
    record = files.loads(raw)
    same = isinstance(record, dict) and record.get("digest") == digest([rows, job.asked()])
    if not same or (revision and record.get("revision") != revision):
        raise ValueError(f"{job.first_file}: mismatched inputs or revision; collect under a new --run")
    return True


Held = Callable[[], str | None]


def requests_of(job: Job, asked: Mapping[str, Any], row: int) -> list[dict[str, Any]]:
    """What the job sends about the row at place `row`: the questions of each request, in order."""
    return [{name: asked[name] for name in ids} for ids in question_bank.requests_of(job.mode, job.ids, row)]


def ask_row(
    client: voters.Voter, job: Job, asked: Mapping[str, Any], row: int, state: Any, raw: Any
) -> tuple[dict[str, float], float]:
    """`(p by question id, ms)` of one row. Each request's reply is read by id, so the order asked never shows in it."""
    found: dict[str, float] = {}
    elapsed = 0.0
    for part in requests_of(job, asked, row):
        infer.yield_point()
        start = time.perf_counter()
        found |= unpack(client.predict(job.dataset, state, part, raw), part)
        elapsed += (time.perf_counter() - start) * 1000
    return {name: found[name] for name in job.ids}, elapsed


def collect_job(client: voters.Voter, job: Job, rows: Sequence[bench.Row], folder: Path, commit: str, held: Held) -> int:
    """Asks every row of the job that has no answer yet, and returns how many it asked. `held` says which revision the
    run's other files came from (ONE REVISION)."""
    asked = job.asked()
    request = requests_of(job, asked, 0)[0]  # a voter's precision may depend on how many questions a request holds
    # A hosted voter's revision is empty until it has answered once.
    known = {key: value for key, value in client.identity(job.dataset, request).items() if value}
    refuse_another_revision(job.voter, held(), known.get("revision", ""))
    if first_study_holds(folder, job, rows, known.get("revision", "")):
        return 0
    found = fingerprint(job, rows)
    raws = raws_of(rows)
    path = folder / job.file
    with data.open_private(path, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(f"{path.name}: another collect is writing it") from None
        sheet = read_sheet(path)
        os.ftruncate(handle.fileno(), sheet.end)
        header, done = sheet.header, len(sheet.answers)

        def write(*lines: Mapping[str, Any]) -> None:
            handle.write("".join(data.jsonl_line(dict(line)) for line in lines))
            handle.flush()

        if header is not None:
            refuse_changed(path.name, header, {**found, **known})
        if done == len(rows):
            return 0
        if done and not isinstance(client, voters.Hosted):
            client.predict(job.dataset, rows[0][1], request, raws[0])  # warm: a resumed row's time is not a cold start
        for i in range(done, len(rows)):
            scores, elapsed = ask_row(client, job, asked, i, rows[i][1], raws[i])
            answered = {"i": i, "p": scores, "ms": round(elapsed, 2)}
            if i > done:
                write(answered)
            else:
                identity = client.identity(job.dataset, request)
                with run_lock(folder):
                    refuse_another_revision(job.voter, held(), identity["revision"])
                    if header is None:
                        write({**found, **identity, "commit": commit}, answered)
                    else:
                        refuse_changed(path.name, header, identity)
                        write(*([] if sheet.commits[-1] == commit else [{"commit": commit}]), answered)
            if (i + 1) % 50 == 0:
                print(job.voter, job.dataset, job.set_name, i + 1, flush=True)
    return len(rows) - done


def voter_entry(config: Mapping[str, Any], voter: str) -> dict[str, Any]:
    for entry in config["voters"]:
        if entry["name"] == voter:
            return entry
    raise ValueError(f"this study has no voter {voter!r}: {', '.join(entry['name'] for entry in config['voters'])}")


def collect(config: dict[str, Any], voter: str, private: bool, device: str, folder: Path) -> None:
    """Every answer `voter` still owes this run."""
    entry = voter_entry(config, voter)
    sets = datasets(private, entry["kind"] == "hosted", config["datasets"])
    keep_config(folder, config)
    commit = code_commit()
    client = voters.voter_of(entry, device=device, hosted_path=config.get("hosted_path", voters.HOSTED_PATH))
    try:
        for job in jobs_of(config, entry, list(sets)):
            held = functools.partial(held_revision, folder, config, entry, job.dataset)
            asked = collect_job(client, job, sets[job.dataset], folder, commit, held)
            of = f"{len(sets[job.dataset])} rows, {asked} asked now, cumulative USD {client.cost:.6f}"
            print(voter, job.dataset, job.set_name, f"r{job.repeat}", of, flush=True)
    finally:
        client.close()


def status_lines(folder: Path, config: Mapping[str, Any]) -> list[str]:
    """How far each file of the run is, and what every hosted request so far has cost. Reads no dataset."""
    lines = [f"study {config['name']} · config {digest(config)[:12]}"]
    for entry in config["voters"]:
        for job in jobs_of(config, entry):
            first = files.read_capped(folder / job.first_file, SHEET_CAP) if job.first_file else None
            if first is not None:
                answered, revision = f"{len(files.loads(first)['results'])} answered", "the first study's file"
            else:
                sheet = read_sheet(folder / job.file)
                if sheet.header is None:
                    continue
                answered, revision = f"{len(sheet.answers)} of {sheet.header['rows']}", sheet.header["revision"]
            lines.append(f"  {job.voter:<16} {job.dataset:<8} {job.set_name:<18} r{job.repeat}  {answered}  {revision}")
    if len(lines) == 1:
        lines.append("  nothing collected yet")
    spent = voters.Spend(voters.spend_path(paths.laya_dir())).total()
    return [*lines, f"  hosted requests, every run: {spent:.4f} of {voters.BUDGET_USD:.2f} USD"]


def command(args: argparse.Namespace) -> int:
    """`laya-lab study collect | report | status`. 0 done · 1 stopped or refused, with the reason · 3 Kev
    was refused · 75 the gpu slot is held (`kev_server.py`)."""
    from laya_lab import decision_report

    try:
        folder = run_folder(args.run)
        config = run_config(folder, getattr(args, "study", None))
        if args.study_verb == "collect":
            collect(config, args.voter, args.private, args.device, folder)
        elif args.study_verb == "status":
            print("\n".join(status_lines(folder, config)))
        else:
            decision_report.study_report(
                folder,
                config,
                private=args.private,
                cut=args.cut,
                as_json=args.json,
                ranked=not args.no_ranking,
                near=not args.without_near,
            )
    except (kev_server.KevError, ValueError, OSError, files.SourceError) as error:
        why = infer.why_line(error)
        if isinstance(error, voters.LedgerRefused):  # its other lines are the way out
            why = str(error).replace(str(Path.home()), "~")
        print(f"[laya-lab] study {args.study_verb}: {why}")
        return error.code if isinstance(error, kev_server.KevError) else 1
    return 0


def main() -> None:
    config = read_config(FIRST)
    parser = argparse.ArgumentParser(description="The first study's own command. The full one: laya-lab study --help")
    parser.add_argument("action", choices=[*sorted(entry["name"] for entry in config["voters"]), "report"])
    parser.add_argument("--private", action="store_true", help="Include operator holdout for local voters only")
    parser.add_argument("--device", default="auto", choices=["auto", "cpu", "mps", "cuda"])
    parser.add_argument("--run", default="first")
    parser.add_argument("--cut", type=float, help="Open-work threshold for the offline report")
    args = parser.parse_args()
    try:
        folder = run_folder(args.run)
    except ValueError as error:
        parser.error(str(error))
    config = run_config(folder)
    if args.action == "report":
        from laya_lab.decision_report import report

        report(folder, config, datasets(args.private, False, config["datasets"]), args.cut)
    else:
        if args.cut is not None:
            parser.error("--cut only applies to report")
        collect(config, args.action, args.private, args.device, folder)


if __name__ == "__main__":
    main()
