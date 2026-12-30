"""The decision study's finalists on the day's live turns, each night, beside what was served. Off by default.

    laya-lab study shadow on            # the nightly pack also asks the finalists of evals/decisions/finalists-main.json
    laya-lab study shadow off
    laya-lab study shadow-report        # each finalist against served Laya, once enough of those turns are graded

`shadow.py` does this for a @challenger, which may be promoted. A finalist may be Kev, or three models and a cascade, and
nothing promotes it: the answers are evidence for a person to read. They go to a file of their own,
`<laya store>/shadow/decisions.jsonl` (`lab_files.decision_shadow_row`), which no reader of the bridge opens. So they
reach no live request, no card and no notification.

THE SETTING is one key of `<laya store>/lab-settings.json` (owned by `laya_bridge/lab_settings.py`):
`{"decision_shadow": "<id>"}` names the finalists to ask, and null, no key or no file is off. A file that does not read is off too, and `laya-lab status` says so.

THE FINALISTS are `<laya store>/evals/decisions/finalists-<id>.json`, written once by `write_finalists` and never edited:

    {"v": 1, "id": "main", "frozen_at": "…Z", "surface": "agent_open_work", "question_version": 5,
     "voters": [{"name": "laya", "kind": "laya", "model": "<checkpoint folder>", "asked": ["q", "read"],
                 "identity": {"revision": …, "runtime": …, "precision": …, "device": …}}, …],
     "finalists": [{"name": "laya/mean-2q", "rule": "mean", "columns": ["laya:q", "laya:read"], "learned": {},
                    "temperature": null, "cut": 0.31, "fingerprint": "<16 hex>"}, …]}

- A voter is an entry of a study's config (`decisions.py` § THE CONFIG) with the questions it is asked, in order and in one
  request, and the identity it answered with when it was frozen. A hosted voter is refused: a live turn never leaves.
- A finalist combines columns by a `rule` of `decision_ensembles.py` and what that rule `learned` (`restored`). Its p goes
  through its `temperature` when it has one, and a turn under its `cut` is a ✅ (`answers_of`).
- The fingerprint covers all that decides an answer: the rule, what it learned, the temperature, the cut, each voter's
  identity and the wording of its questions. A file whose fingerprints do not add up was edited, and none of it runs.
Any other key is left alone, so the study can keep its test in the same file.

WHICH TURNS. The ledger's states as they were served (`shadow.live_states`), at most `shadow.LOOKBACK_DAYS` back and never
from before `frozen_at`: a finalist may have been fitted on an older turn. A turn drawn for the blind study is left out,
here and in the report, for as long as the study holds it (`laya_bridge/study.py`): its first comparison is the study's own.

A FAILURE COSTS THAT FINALIST ONLY. Voters are asked one after the other, each opened, asked and closed again with the gpu
slot given back, so no two models are in memory. A finalist's rows are written as soon as its last voter has answered. A
voter that will not start, answers as another revision than the frozen one, or fails `STRIKES` turns in a row takes only
the finalists that read it, and what it did answer is kept. The next night asks for what is missing and nothing else.
A cascade's later voters are asked about every turn: the shadow measures what it decides, not what it would save.

THE REPORT reads operator grades, and says "not enough grades" until a finalist's turns hold `decision_stats.
turns_to_prove` open ones (fewer cannot prove anything), a NEEDS YOU one (or half of the limit is unmeasured) and one with
no work left. Then each finalist stands beside served Laya on the same turns by the win rule (lab/README.md), served Laya at
the p and the cut the rack drew that very turn with. Turns that any voter in it, or the served checkpoint, trained on are left
out for all. A grade is found by the state's own key, the one the rack and its live lanes grade under; one given to the exported
copy of a long closing is not counted. Graded turns are the ones the deck dealt, not a random sample, so this is no final test: no winner is named.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from laya_lab import siblings  # noqa: F401  (puts laya_bridge on sys.path)
from laya_lab import data, decision_ensembles, decision_report, decision_stats, decisions, golden, infer, metrics, shadow
from laya_lab import decision_voters as voters
from laya_lab import open_work_data as source
from laya_bridge import files, lab_files, lab_settings, paths, rows, study

REFUSED = 3
SETTING = "decision_shadow"
DEFAULT_ID = "main"
FILE_CAP = 1024 * 1024
FILE_VERSION = 1
#: What the file may hold: past it the oldest rows go. A quarter under what its reader takes, as `shadow.py`'s.
WRITE_BYTES = lab_files.DECISION_SHADOW_CAP_BYTES * 3 // 4
#: A voter that fails this many turns in a row is not asked again tonight. One bad reply is that turn's.
STRIKES = 3
#: The name a voter hears for these rows. It is no public set, so a voter that refuses private rows refuses them.
DATASET = "live"
SURFACE = decisions.WORK.surface


# ── the setting ───────────────────────────────────────────────────────────────


def setting(base: Path) -> tuple[str | None, str | None]:
    """`(the finalists to ask each night, or None for off; why the setting could not be read)`."""
    try:
        chosen = lab_settings.read(base).get(SETTING)
        if chosen is not None and not (isinstance(chosen, str) and study.DRAW_ID.fullmatch(chosen)):
            raise ValueError(f"its {SETTING} names no finalists")
    except (OSError, ValueError, RecursionError, files.SourceError) as error:
        return None, f"{paths.LAB_SETTINGS_FILENAME} does not read: {infer.why_line(error)}"
    return chosen, None


def set_setting(base: Path, chosen: str | None) -> None:
    """Keeps every other key. Raises for a file that does not read: rewriting it would lose them."""
    lab_settings.write(base, SETTING, chosen)


# ── the finalists ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class FrozenVoter:
    name: str
    #: Its entry in a study's config, which `decision_voters.voter_of` opens.
    entry: Mapping[str, str]
    asked: tuple[str, ...]
    identity: Mapping[str, str]

    @property
    def questions(self) -> dict[str, Any]:
        known = decisions.known_questions(DATASET)
        return {name: known[name] for name in self.asked}

    def require_same(self, found: Mapping[str, Any]) -> None:
        """ValueError unless what answers now, `found`, is what was frozen."""
        moved = [key for key in voters.IDENTITY if found[key] != self.identity[key]]
        if moved:
            raise ValueError(f"it answers with another {', '.join(moved)} than when it was frozen")


@dataclass(frozen=True)
class Finalist:
    name: str
    rule: str
    #: `<voter>:<question>`, in the order the rule reads them.
    columns: tuple[str, ...]
    learned: Mapping[str, Any]
    temperature: float | None
    cut: float
    fingerprint: str

    @property
    def voters(self) -> frozenset[str]:
        return frozenset(map(decision_ensembles.voter_of, self.columns))


@dataclass(frozen=True)
class Frozen:
    id: str
    frozen_at: str
    question_version: int
    voters: tuple[FrozenVoter, ...]
    finalists: tuple[Finalist, ...]


#: Each voter's answers about the same turns, by question, as its replies had them.
Replies = Mapping[str, Mapping[str, Sequence[float]]]


def answers_of(finalist: Finalist, replies: Replies) -> list[float]:
    """The finalist's p(open) per turn. A question whose yes means finished is turned round here."""
    pointed = decision_report.open_columns({name: {q: list(ps) for q, ps in said.items()} for name, said in replies.items()})
    ps = decision_ensembles.restored(finalist.rule, finalist.learned)([pointed[column] for column in finalist.columns])
    return [float(p) for p in (ps if finalist.temperature is None else metrics.scale(list(ps), finalist.temperature))]


def fingerprint(finalist: Mapping[str, Any], frozen_voters: Sequence[FrozenVoter], question_version: int) -> str:
    """What makes a finalist answer as it does (THE FINALISTS of the module note)."""
    read = {decision_ensembles.voter_of(column) for column in finalist["columns"]}
    said = [
        [voter.name, voter.entry["kind"], dict(voter.identity), list(voter.questions.items())]
        for voter in frozen_voters
        if voter.name in read
    ]
    parts = [finalist[key] for key in ("rule", "columns", "learned", "temperature", "cut")]
    return decisions.digest([question_version, parts, said])[:16]


def finalists_path(base: Path, chosen: str) -> Path:
    if not study.DRAW_ID.fullmatch(chosen):
        raise ValueError("the finalists' id is lower-case letters, digits and dashes, 32 at most")
    return paths.decision_finalists_path(base, chosen)


def _need(ok: object, what: str) -> None:
    if not ok:
        raise ValueError(f"finalists: {what}")


def _voter(raw: Any) -> FrozenVoter:
    _need(isinstance(raw, dict), "a voter is an object")
    entry = {key: value for key, value in raw.items() if key not in ("asked", "identity")}
    decisions.check_voter(entry)
    name, asked, identity = entry["name"], raw.get("asked"), raw.get("identity")
    _need(entry["kind"] != "hosted", f"{name} is hosted, and a live turn never leaves this machine")
    known = decisions.known_questions(DATASET)
    _need(
        isinstance(asked, list)
        and asked
        and all(isinstance(q, str) and q in known for q in asked)
        and len({*asked}) == len(asked),
        f"{name} is asked no list of different known questions",
    )
    _need(asked == ["q"] or not decisions.KINDS[entry["kind"]].one_question, f"{name} answers the served question alone")
    _need(
        isinstance(identity, dict)
        and identity.keys() == set(voters.IDENTITY)
        and all(isinstance(value, str) and value for value in identity.values()),
        f"{name} has no identity: {', '.join(voters.IDENTITY)}",
    )
    return FrozenVoter(name, entry, tuple(asked), identity)


def _finalist(raw: Any, frozen_voters: Sequence[FrozenVoter], question_version: int) -> Finalist:
    keys = {"name", "rule", "columns", "learned", "temperature", "cut", "fingerprint"}
    _need(isinstance(raw, dict) and raw.keys() == keys, f"a finalist has {', '.join(sorted(keys))} and nothing else")
    name, columns, temperature = raw["name"], raw["columns"], raw["temperature"]
    _need(isinstance(name, str) and lab_files.FINALIST_NAME.fullmatch(name), "a finalist's name")
    there = {f"{voter.name}:{question}" for voter in frozen_voters for question in voter.asked}
    _need(isinstance(columns, list) and columns and all(isinstance(c, str) and c in there for c in columns), f"{name}'s columns")
    _need(raw["rule"] in decision_ensembles.RESTORED and isinstance(raw["learned"], dict), f"{name}'s rule")
    _need(temperature is None or (files.is_number(temperature) and temperature > 0), f"{name}'s temperature")
    _need(files.is_p(raw["cut"]), f"{name}'s cut")
    _need(raw["fingerprint"] == fingerprint(raw, frozen_voters, question_version), f"{name} is not what was frozen")
    found = Finalist(**{**raw, "columns": tuple(columns)})
    try:
        asked = {voter.name: dict.fromkeys(voter.asked, [0.3, 0.8]) for voter in frozen_voters}
        said = answers_of(found, asked)
    except (KeyError, TypeError, ValueError, IndexError):
        said = []
    _need(len(said) == 2 and all(map(files.is_p, said)), f"what {name} learned does not fit its rule and columns")
    return found


def parse_finalists(payload: Any) -> Frozen:
    """The file's content, checked whole: one finalist that is not what was frozen refuses them all. A ValueError says why."""
    _need(isinstance(payload, dict) and payload.get("v") == FILE_VERSION, "not a finalists file")
    _need(isinstance(payload.get("id"), str) and study.DRAW_ID.fullmatch(payload["id"]), "its id")
    _need(isinstance(payload.get("frozen_at"), str) and study.AT.fullmatch(payload["frozen_at"]), "when it was frozen")
    _need(payload.get("surface") == SURFACE, f"not for {SURFACE}")
    version = payload.get("question_version")
    _need(files.is_count(version), "its question version")
    _need(
        all(isinstance(payload.get(key), list) and payload[key] for key in ("voters", "finalists")), "no voters or no finalists"
    )
    assert files.is_count(version)
    frozen_voters = tuple(map(_voter, payload["voters"]))
    found = tuple(_finalist(raw, frozen_voters, version) for raw in payload["finalists"])
    for each in ([voter.name for voter in frozen_voters], [f.name for f in found], [f.fingerprint for f in found]):
        _need(len(set(each)) == len(each), "two of them are the same")
    return Frozen(payload["id"], payload["frozen_at"], version, frozen_voters, found)


def read_finalists(base: Path, chosen: str) -> Frozen:
    path = finalists_path(base, chosen)
    try:
        raw = files.read_capped(path, FILE_CAP)
    except files.SourceError as error:
        raise ValueError(f"{path.name} is refused: {infer.why_line(error)}") from None
    if raw is None:
        raise ValueError(f"there is no {path.name} in the laya store: a study freezes its finalists first")
    found = parse_finalists(files.loads(raw))
    _need(found.id == chosen, f"{path.name} names itself {found.id}")
    return found


def write_finalists(
    base: Path,
    chosen: str,
    *,
    frozen_voters: Sequence[Mapping[str, Any]],
    finalists: Sequence[Mapping[str, Any]],
    now: datetime | None = None,
    **more: Any,
) -> Path:
    """Freezes them: adds each fingerprint, checks the whole and writes the file, never over another one. `more` is what the
    study keeps beside them."""
    path, version = finalists_path(base, chosen), decisions.WORK.question_version
    checked = list(map(_voter, frozen_voters))
    payload = {
        **more,
        "v": FILE_VERSION,
        "id": chosen,
        "frozen_at": rows.utc_stamp(now),
        "surface": SURFACE,
        "question_version": version,
        "voters": [dict(voter) for voter in frozen_voters],
        "finalists": [{**raw, "fingerprint": fingerprint(raw, checked, version)} for raw in finalists],
    }
    parse_finalists(json.loads(json.dumps(payload, allow_nan=False)))
    data.make_private_dirs(path.parent)
    with decisions.run_lock(path.parent):
        _need(not path.exists() and not path.is_symlink(), f"{path.name} exists, and finalists are frozen once")
        data.atomic_write_text(path, json.dumps(payload, indent=2, allow_nan=False) + "\n")
    return path


# ── asking them ───────────────────────────────────────────────────────────────

#: A voter's reply per decision id, p by question id.
Heard = dict[str, dict[str, float]]


def reply_of(client: voters.Voter, voter: FrozenVoter, live: shadow.LiveState) -> dict[str, float]:
    """What an open `client` of `voter` says of one state, p by question id. ValueError for a reply that is not whole."""
    asked = voter.questions
    # The rules read the closing's last line, and every question version's state ends on the closing.
    return decisions.unpack(client.predict(DATASET, live.state, asked, {"hand_off": live.state}), asked)


def ask(voter: FrozenVoter, lives: Sequence[shadow.LiveState], base: Path, device: str) -> tuple[Heard, str | None]:
    """What `voter` says of each state, and why some are missing, None when none is. Never raises but for the keyboard
    (A FAILURE COSTS THAT FINALIST ONLY of the module note)."""
    heard: Heard = {}
    why, strikes = None, 0
    try:
        client = voters.voter_of(voter.entry, device=device, base=base)
        try:
            voter.require_same(client.identity(DATASET, voter.questions))
            for live in lives:
                infer.yield_point()
                try:
                    heard[live.decision_id] = reply_of(client, voter, live)
                    strikes = 0
                except ValueError as error:
                    why, strikes = infer.why_line(error), strikes + 1
                    if strikes == STRIKES:
                        break
        finally:
            client.close()
    except (Exception, SystemExit) as error:  # noqa: BLE001  (torch, Kev and the lease each raise their own)
        why = infer.why_line(error) if str(error) != str(infer.LEASE_REFUSED_EXIT) else "the gpu slot is held"
    finally:
        infer.release_slots()
    return heard, None if why is None else f"{voter.name}: {why}"


def pair_of(finalist: Finalist, live: shadow.LiveState, p: float, at: str) -> dict[str, Any]:
    """One turn's two answers, as `lab_files.decision_shadow_row` and `kev_live_row` take them."""
    return {
        "decision_id": live.decision_id,
        "key": live.key,
        "at": live.at,
        "question_version": live.question_version,
        "served_model": live.served_model,
        "served_checkpoint": live.served_checkpoint,
        "served_p": live.served_p,
        "served_done_threshold": live.served_done_threshold,
        "finalist": finalist.name,
        "fingerprint": finalist.fingerprint,
        "p": p,
        "cut": finalist.cut,
        "scored_at": at,
    }


def shadow_rows(finalist: Finalist, lives: Sequence[shadow.LiveState], heard: Mapping[str, Heard], at: str) -> list[dict]:
    """The finalist's rows for the states every voter of it answered."""
    whole = [live for live in lives if all(live.decision_id in heard[name] for name in finalist.voters)]
    if not whole:
        return []
    replies = {
        name: {q: [heard[name][live.decision_id][q] for live in whole] for q in heard[name][whole[0].decision_id]}
        for name in finalist.voters
    }
    return [
        lab_files.decision_shadow_row(**pair_of(finalist, live, p, at))
        for live, p in zip(whole, answers_of(finalist, replies), strict=True)
    ]


def _order(row: Mapping[str, Any]) -> tuple[str, ...]:
    return row["at"], row["decision_id"], row["finalist"]


def _held(base: Path) -> list[dict]:
    """The rows on disk. A file its reader refuses is never written over."""
    found, code = lab_files.read_decision_shadow(base)
    if code not in (files.OK, files.MISSING):
        raise ValueError(f"the finalists' shadow file is {code}; it is left as it is")
    return found


def run(name: str, base: Path, chosen: str, *, device: str = "mps", now: datetime | None = None) -> dict[str, Any]:
    """Every finalist on the states it has no row for. `{finalists: {name: {new, rows, why}}, states, study_held, skipped,
    id}`; `why` is None for one that answered all it was asked. Raises before anything is asked when the finalists, the
    study or the shadow file cannot be trusted."""
    frozen, suite = read_finalists(base, chosen), golden.SUITES[name]
    _need(suite.surface == SURFACE, f"not for {suite.surface}")
    _need(frozen.question_version == suite.question_version, f"frozen at question version {frozen.question_version}")
    now = now or datetime.now(timezone.utc)
    since = max(frozen.frozen_at, rows.utc_stamp(now - timedelta(days=shadow.LOOKBACK_DAYS)))
    drawn = source.require_study(base, SURFACE).held
    kept = _held(base)
    found, skipped = shadow.live_states(base, suite, since)
    lives = [live for live in found if live.key not in drawn]
    seen = {lab_files.decision_shadow_key(row) for row in kept}
    todo = {
        finalist.name: [live for live in lives if (live.decision_id, finalist.fingerprint) not in seen]
        for finalist in frozen.finalists
    }
    heard: dict[str, Heard] = {}
    failed: dict[str, str] = {}
    fresh: dict[str, int] = {}
    for voter in frozen.voters:
        mine = [finalist for finalist in frozen.finalists if voter.name in finalist.voters]
        # Not the turns another voter of the same finalist has already failed: nothing would come of them tonight.
        wanted = {
            live.decision_id
            for finalist in mine
            for live in todo[finalist.name]
            if all(live.decision_id in heard[other] for other in finalist.voters & heard.keys())
        }
        heard[voter.name], why = ask(voter, [e for e in lives if e.decision_id in wanted], base, device) if wanted else ({}, None)
        if why is not None:
            failed[voter.name] = why
        ready = [finalist for finalist in mine if finalist.voters <= heard.keys()]
        new = [row for f in ready for row in shadow_rows(f, todo[f.name], heard, rows.utc_stamp(now))]
        fresh |= {finalist.name: sum(row["finalist"] == finalist.name for row in new) for finalist in ready}
        if new:
            kept = shadow.write_newest(lab_files.decision_shadow_path(base), [*kept, *new], WRITE_BYTES, _order)
    held = [row["fingerprint"] for row in kept]
    return {
        "id": chosen,
        "states": len(lives),
        "study_held": len(found) - len(lives),
        "skipped": dict(skipped),
        "finalists": {
            finalist.name: {
                "new": fresh.get(finalist.name, 0),
                "rows": held.count(finalist.fingerprint),
                "why": "; ".join(failed[name] for name in sorted(finalist.voters & failed.keys())) or None,
            }
            for finalist in frozen.finalists
        },
    }


def nightly(name: str, base: Path, *, device: str) -> dict[str, Any]:
    """The pack's step. It fails only when no finalist answered whole: one that did not is named, and costs itself."""
    chosen, _why = setting(base)
    if chosen is None or golden.SUITES[name].surface != SURFACE:
        return {"state": "skipped", "why": "off" if chosen is None else f"the finalists are for {SURFACE}"}
    summary = run(name, base, chosen, device=device)
    whys = [each["why"] for each in summary["finalists"].values()]
    if all(whys):
        return {"state": "failed", "why": whys[0], **summary}
    return {"state": "ran" if any(each["new"] for each in summary["finalists"].values()) else "reused", **summary}


# ── the report ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Graded:
    """The graded turns of one finalist: its rows, one a turn, and each one's operator label."""

    rows: list[dict]
    labels: Mapping[str, Mapping[str, Any]]

    def needed(self) -> dict[str, int]:
        """How many more graded turns of each kind the comparison waits for; empty when it waits for none."""
        labels = [self.labels[row["key"]] for row in self.rows]
        opened = sum(label["open"] for label in labels)
        you = sum(label["open"] and label.get("needs") == "you" for label in labels)
        short = {
            "open": decision_stats.turns_to_prove() - opened,
            "NEEDS YOU": 1 - you,
            "finished": 1 - (len(labels) - opened),
        }
        return {kind: n for kind, n in short.items() if n > 0}


def _newest(shadowed: Sequence[dict]) -> list[dict]:
    """One row a text: a text judged twice has one label, and its newest verdict is the one that stood."""
    newest: dict[str, dict] = {}
    for row in sorted(shadowed, key=_order):
        newest[row["key"]] = row
    return list(newest.values())


def trained_keys(base: Path, frozen: Frozen, shadowed: Sequence[dict]) -> tuple[frozenset[str], dict[str, str]]:
    """`(the keys any voter or a served checkpoint trained on, the voters whose record is missing)`."""
    keys: set[str] = set()
    missing: dict[str, str] = {}
    for voter in frozen.voters:
        try:
            record = voters.trained_on(voter.entry, voter.identity["revision"], base)
        except (ValueError, SystemExit):  # its folder or its alias is gone
            record = None
        if record is None:
            missing[voter.name] = f"{voter.name}: training record missing"
        else:
            keys |= record.trained
    for checkpoint in {row["served_checkpoint"] for row in shadowed} - {None}:
        keys |= rows.checkpoint_keys(base, checkpoint) or frozenset()
    return frozenset(keys), missing


def compared(graded: Graded, base: Path, sessions: Mapping[str, str]) -> dict[str, Any]:
    """The finalist and served Laya on the same turns, by the win rule, and the paired difference between them."""
    listed = [(row["key"], None, bool(graded.labels[row["key"]]["open"])) for row in graded.rows]
    known = decisions.PrivateRows(listed, [], decisions.turns_of(base, listed, sessions))

    def said(p: str, cut: str) -> decision_stats.Rows:
        """No ✅ cut was served with a turn: it drew no ✅."""
        drawn = decision_report.win_rows(known, [row[p] for row in graded.rows], 0.0)
        return decision_stats.Rows(
            drawn.probabilities, drawn.expected, drawn.needs, drawn.groups, [row[cut] or 0.0 for row in graded.rows]
        )

    mine, served = said("p", "cut"), said("served_p", "served_done_threshold")
    out: dict[str, Any] = {
        "win_rule": decision_stats.skip_verdict(mine, served=served),
        "served": decision_stats.skip_verdict(served, served=served),
        "served_checkpoints": len({row["served_checkpoint"] for row in graded.rows}),
        "vs_served": None,
    }
    if len(set(mine.groups)) > 1:
        drew, served_drew = ([float(c) for c in system.checked()] for system in (mine, served))
        out["vs_served"] = decision_stats.PairedRates(mine)(drew, served_drew)
    return out


def report(base: Path, chosen: str) -> dict[str, Any]:
    """THE REPORT of the module note. Counts and rates only."""
    frozen, drawn = read_finalists(base, chosen), source.require_study(base, SURFACE).held
    labels = source.operator_fold(base, SURFACE).labels
    prints = {finalist.fingerprint for finalist in frozen.finalists}
    shadowed = [row for row in _held(base) if row["fingerprint"] in prints and row["key"] not in drawn]
    trained, missing = trained_keys(base, frozen, shadowed)
    out: dict[str, Any] = {"id": chosen, "frozen_at": frozen.frozen_at, "finalists": {}}
    sessions: Mapping[str, str] | None = None
    for finalist in frozen.finalists:
        turns = _newest([row for row in shadowed if row["fingerprint"] == finalist.fingerprint])
        judged = [row for row in turns if row["key"] in labels]
        graded = Graded([row for row in judged if row["key"] not in trained], labels)
        found: dict[str, Any] = {
            "turns": len(turns),
            "graded": len(graded.rows),
            "trained_on": len(judged) - len(graded.rows),
            "needed": graded.needed(),
        }
        out["finalists"][finalist.name] = found
        if gone := [missing[name] for name in sorted(finalist.voters & missing.keys())]:
            found["skipped"] = "; ".join(gone)
        elif not found["needed"]:
            sessions = source.ledger_sessions() if sessions is None else sessions
            found |= compared(graded, base, sessions)
    against = [found["vs_served"]["checked"] for found in out["finalists"].values() if found.get("vs_served")]
    for checked, p in zip(against, decision_stats.holm_p([checked["p"] for checked in against]), strict=True):
        checked["p_holm"] = p
    return out


def _system_line(name: str, verdict: Mapping[str, Any], *more: str) -> str:
    shares = {key: decision_report.share_text(verdict[key]) for key in ("misses", "needs_misses", "checked")}
    said = [f"misses {shares['misses']}", f"NEEDS YOU misses {shares['needs_misses']}", f"checked {shares['checked']}", *more]
    return f"  {name:<40}" + " · ".join(said)


def report_lines(found: Mapping[str, Any]) -> list[str]:
    lines = [
        f"[laya-lab] study shadow-report · finalists-{found['id']}, frozen {found['frozen_at']}",
        "  Operator-graded live turns, the ones the deck dealt and not a random sample. Per 100 with exact 95% intervals.",
    ]
    for name, each in found["finalists"].items():
        have = f"{each['turns']} turns answered, {each['graded']} of them graded"
        have += f", {each['trained_on']} more left out: trained on" if each["trained_on"] else ""
        if "skipped" in each:
            lines.append(f"  {name:<40}no figure: {each['skipped']}")
        elif each["needed"]:
            short = ", ".join(f"{n} more {kind}" for kind, n in each["needed"].items())
            lines.append(f"  {name:<40}not enough grades: {short} · {have}")
        else:
            standing = decision_report.standing({**each["win_rule"], "needs_graded": True})
            lines.append(_system_line(name, each["win_rule"], standing))
            lines.append(_system_line("  served Laya, same turns", each["served"]))
            if gap := each["vs_served"]:
                change = {on: decision_report.change_text(gap[on]) for on in ("misses", "checked")}
                lines.append(
                    f"  {'  difference':<40}misses {change['misses']} · checked {change['checked']}, "
                    f"p {gap['checked']['p_holm']:.3g} after Holm"
                )
            many = f" · served Laya was {each['served_checkpoints']} checkpoints" if each["served_checkpoints"] > 1 else ""
            lines.append(f"  {'':<40}{have}{many}")
    return lines


# ── the commands ──────────────────────────────────────────────────────────────


def status_line(base: Path) -> str:
    """The setting as `laya-lab status` says it, with what it has gathered."""
    chosen, unread = setting(base)
    kept, code = lab_files.read_decision_shadow(base)
    held = f"{len({row['decision_id'] for row in kept})} live turns shadowed"
    held = held if code in (files.OK, files.MISSING) else f"its file is {code}"
    if chosen is None:
        return f"  finalists  nightly shadow off{f': {unread}' if unread else ''} · {held}"
    try:
        said = f"{len(read_finalists(base, chosen).finalists)} finalists of finalists-{chosen}.json"
    except (OSError, ValueError) as error:
        said = f"but nothing will run: {infer.why_line(error)}"
    return f"  finalists  nightly shadow ON · {said} · {held}"


def turn_on(base: Path, chosen: str) -> str:
    frozen = read_finalists(base, chosen)
    set_setting(base, chosen)
    names = ", ".join(finalist.name for finalist in frozen.finalists)
    return f"on: the nightly pack asks {names}"


def turn_off(base: Path, _chosen: str) -> str:
    set_setting(base, None)
    return "off: the nightly pack asks no finalist. The answers so far stay"


SWITCH: dict[str, Callable[[Path, str], str]] = {"on": turn_on, "off": turn_off}


def command(args: argparse.Namespace, base: Path) -> int:
    """`laya-lab study shadow on | off` and `study shadow-report`: 0 done · 3 refused, with the reason."""
    try:
        chosen = args.id or setting(base)[0] or DEFAULT_ID
        if args.study_verb == "shadow":
            print(f"[laya-lab] study shadow {SWITCH[args.switch](base, chosen)}")
            return 0
        found = report(base, chosen)
    except (OSError, ValueError, files.SourceError) as error:
        print(f"[laya-lab] study {args.study_verb}: {infer.why_line(error)}")
        return REFUSED
    print(json.dumps(found, indent=2, allow_nan=False) if args.json else "\n".join(report_lines(found)))
    return 0
