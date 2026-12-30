"""THE VOTES BESIDE LAYA: the contract Kev, Opus, their switches, the list and the page share. Rules only: nothing here starts
a process, makes a call or serves a route.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

WHAT IT IS. Two more models may answer the agent turns that finish, each behind its own switch: `kev`, the decision study's
frozen Kev on this machine, and `opus`, on the operator's Claude subscription. Laya stays in charge: nothing here reaches
`/decide`, a mark, a cut, a label or a notification. The page lists the turns where the three disagree, the operator grades
them like any other card, and a running score says who was right. What is Kev's alone: owned by `kev_votes.py`.

A VOTE IS NEVER A LABEL. No trainer, label export, golden set or cut sweep reads a vote. Only the operator's grades are labels
(tests/test_votes.py pins who opens the two files).

THE CHECKMARK IS ALL THAT IS COMPARED. Under its cut an answer is a ✅, anything else is "not ✅". Laya's is the one served
that moment, at the cut of that moment; a turn served with no ✅ cut drew no ✅. Kev's cut is the one it was tested at, and
each row carries it. Opus has none that was tuned: `OPUS_CUT` is the plain midpoint, and an even 0.5 is no ✅.

THE SWITCHES are two keys of lab-settings.json (`SETTINGS`), each true or false, each with the moment it was switched on in a
`_since` key beside it. Off with no file, no key, or one that does not read. A voter answers only turns that finished at or
after that moment (`asks`). Off forgets it, so off and on again starts afresh; a press for what is on already moves nothing. A
switch left on by a version that wrote no moment stays on, answers nothing until it has one, and gets it from the first
`started`, which whoever starts a voter calls. `started` never switches anything on.

A TURN IN THE LIST (`Turn`) is one text: a text judged twice has one label. It has Laya's answer, from the newest verdict that
any voter recorded, and each voter's newest answer on that text, at least one. It DIFFERS when the answers present are not all
the same. A voter with no answer yet is `waiting`, never agreeing; one that was off when the turn finished, or is off now, is
not asked, and is neither. So the list works with one voter on.

WHAT COUNTS (`compared`). One voter is one identity: only the rows of its newest row's (`IDENTITY`), so two frozen Kevs, or
two prompts, are never added up. And never a key in `left_out`, which is for the caller to fill: always every turn a blind
study holds, open or abandoned (`study.py` `Study.held`), and any turn the deck does not deal. Those are in no list, no count
and no score.

THE AGREED SAMPLE. Models can be wrong together, and a list of differences would never show it. So the turns are put in the
order of a hash of their key (`study.ordered`), which reads no p, label or time, and the shortest start of that order is drawn
which holds one agreed turn for every `DIFFER_PER_AGREED` differing ones. What is agreed in there is listed too. The draw does
not ask who agreed, so for any comparison the turns it holds on which THAT comparison agrees are a uniform sample of all of
them, also where the third model says otherwise. As turns arrive, one near its edge can leave it, and takes its grade along.

THE ORDER (`listed`). Ungraded turns first: those where Laya said ✅ and Opus did not (`missed`), since the rack showed that ✅
and it may be work nobody saw; then the other differing ones, the agreed sample mixed in. Graded turns last. Each of the three
newest first. Kev has no say in `missed`, whether it said ✅, said "not ✅", is waiting or was not asked: the operator saw
Laya's ✅ all the same, and a late vote of Kev's moves no turn out of it.

THE SCORE (`score`) reads operator labels only, in three lines: Laya and Kev, Laya and Opus, and all three. A line
counts only the turns that every voter in it answered, so with one voter on, its own line still counts. DONE and READ make a ✅ right, RUNNING and NEEDS YOU make "not ✅" right, and a SKIP counts for
nobody. The answers are in sight while the operator grades, and the turns were picked for being hard, so it is a guide and no
proof. That is also why a grade given here says so in the log (`review_log.py`: VIA).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path
from typing import Any

from laya_bridge import files, lab_files, lab_settings, study
from laya_bridge.paths import LAB_SETTINGS_FILENAME

VOTERS = lab_files.VOTERS
#: The switch of each voter in lab-settings.json.
SETTINGS = {"kev": "kev_live", "opus": "opus_votes"}
#: The one model asked, by its full id.
OPUS_MODEL = "claude-opus-5-6"
#: Opus says ✅ under this. A plain midpoint, and no tuned cut.
OPUS_CUT = 0.5
#: What makes two rows the same voter's.
IDENTITY = {"kev": ("fingerprint",), "opus": ("model", "prompt", "question_version")}
#: Why a turn is in the list, which is also its order.
GROUPS = ("missed", "differ", "agreed")
DIFFER_PER_AGREED = 4
SAMPLE_SEED = "kev-live-agreed"

#: A `lab_files.kev_live_row` or `opus_vote_row`.
Row = Mapping[str, Any]
#: The operator's by key (`review_log.py` `Fold.labels`).
Labels = Mapping[str, Mapping[str, Any]]


# ── the switches ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Switch:
    """`since`: when it was switched on, None while off or not recorded. `why`: why the setting could not be read."""

    on: bool = False
    since: str | None = None
    why: str | None = None


def since_key(voter: str) -> str:
    return f"{SETTINGS[voter]}_since"


def moment(value: object) -> datetime | None:
    """A UTC stamp of ours, None for anything else."""
    if not isinstance(value, str) or not value.endswith("Z"):
        return None
    try:
        found = datetime.fromisoformat(value[:-1])
    except ValueError:
        return None
    return found if found.tzinfo is None else None


def _switch(held: Mapping[str, Any], voter: str) -> Switch:
    chosen, since = held.get(SETTINGS[voter]), held.get(since_key(voter))
    if chosen is not None and not isinstance(chosen, bool):
        return Switch(why=f"{SETTINGS[voter]} in {LAB_SETTINGS_FILENAME} is neither true nor false")
    return Switch(on=True, since=since if moment(since) is not None else None) if chosen else Switch()


def switch_of(base: Path, voter: str) -> Switch:
    try:
        return _switch(lab_settings.read(base), voter)
    except (OSError, ValueError, RecursionError, files.SourceError):
        return Switch(why=f"{LAB_SETTINGS_FILENAME} does not read")


def _on_since(held: dict[str, Any], voter: str, now: datetime | None) -> dict[str, Any]:
    if _switch(held, voter).since is not None:
        return held
    # To the microsecond: a turn that ended earlier in this very second is from before the switch.
    at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return {**held, SETTINGS[voter]: True, since_key(voter): f"{at:%Y-%m-%dT%H:%M:%S.%fZ}"}


def press(base: Path, voter: str, on: bool, now: datetime | None = None) -> Switch:
    """The operator's press. It keeps every other key, the other voter's among them. Raises what `lab_settings.change` raises."""

    def edit(held: dict[str, Any]) -> dict[str, Any]:
        if on:
            return _on_since(held, voter, now)
        return {key: value for key, value in held.items() if key != since_key(voter)} | {SETTINGS[voter]: False}

    return _switch(lab_settings.change(base, edit), voter)


def started(base: Path, voter: str, now: datetime | None = None) -> Switch:
    """The switch as it is, its moment recorded when it is on without one. Raises what `lab_settings.change` raises."""
    found = switch_of(base, voter)
    if not found.on or found.since is not None:
        return found
    # Asked again under the lock: it may have been switched off since.
    return _switch(
        lab_settings.change(base, lambda held: _on_since(held, voter, now) if _switch(held, voter).on else held), voter
    )


def asks(switch: Switch, at: str) -> bool:
    """Whether a voter answers a turn that finished `at`. No for a time that does not read."""
    since, ended = moment(switch.since), moment(at)
    return switch.on and since is not None and ended is not None and ended >= since


# ── the turns ─────────────────────────────────────────────────────────────────


def laya_checked(row: Row) -> bool:
    cut = row["served_done_threshold"]
    return cut is not None and row["served_p"] < cut


def cut_of(voter: str, row: Row) -> float:
    return row["cut"] if voter == "kev" else OPUS_CUT


def checked(voter: str, row: Row) -> bool:
    return row["p"] < cut_of(voter, row)


@dataclass(frozen=True)
class Turn:
    """A TURN IN THE LIST of the module note. `served`: the row Laya's answer, the decision and the time are read from."""

    served: Row
    #: Each voter that answered → its row.
    votes: Mapping[str, Row]

    @property
    def key(self) -> str:
        return self.served["key"]

    @cached_property
    def said(self) -> dict[str, bool]:
        """Laya, and each voter that answered → whether it was a ✅."""
        return {"laya": laya_checked(self.served), **{voter: checked(voter, row) for voter, row in self.votes.items()}}

    @property
    def differs(self) -> bool:
        return len(set(self.said.values())) > 1

    @property
    def group(self) -> str:
        """One of GROUPS."""
        if self.said["laya"] and self.said.get("opus") is False:  # Kev is not asked: THE ORDER of the module note
            return "missed"
        return "differ" if self.differs else "agreed"


@dataclass(frozen=True)
class Compared:
    """Every turn that counts, newest first, and the keys THE AGREED SAMPLE drew."""

    turns: tuple[Turn, ...]
    drawn: frozenset[str]

    @property
    def shown(self) -> tuple[Turn, ...]:
        """The differing turns and the agreed sample."""
        return tuple(turn for turn in self.turns if turn.differs or turn.key in self.drawn)


order_of = lab_files.vote_order


def identity_of(voter: str, row: Row) -> tuple:
    return tuple(row[name] for name in IDENTITY[voter])


def turn_of(said: Mapping[str, Row]) -> Turn:
    """One text's turn, from the newest row of each voter that answered it, in the order of VOTERS."""
    return Turn(max(said.values(), key=order_of), said)


def _newest(voter: str, rows: Iterable[Row]) -> dict[str, Row]:
    """key → its newest row, of the newest row's identity."""

    ordered = sorted(rows, key=order_of)  # stable: of two rows for one decision, the later line wins below
    if not ordered:
        return {}
    ours = identity_of(voter, ordered[-1])
    return {row["key"]: row for row in ordered if identity_of(voter, row) == ours}


def _drawn(turns: Sequence[Turn]) -> frozenset[str]:
    agreed = {turn.key for turn in turns if not turn.differs}
    wanted = -(-(len(turns) - len(agreed)) // DIFFER_PER_AGREED)  # rounded up, so the first difference already brings one
    drawn = []
    for key in study.ordered((turn.key for turn in turns), SAMPLE_SEED) if wanted else ():
        drawn.append(key)
        wanted -= key in agreed
        if not wanted:
            break
    return frozenset(drawn)


def compared(rows: Mapping[str, Iterable[Row]], left_out: Collection[str]) -> Compared:
    """WHAT COUNTS and THE AGREED SAMPLE of the module note. `rows`: voter → its rows, as `lab_files.read_votes` gives them."""
    newest = {voter: _newest(voter, rows.get(voter, ())) for voter in VOTERS}
    turns = []
    for key in dict.fromkeys(key for found in newest.values() for key in found):
        if key not in left_out:
            turns.append(turn_of({voter: found[key] for voter, found in newest.items() if key in found}))
    turns.sort(key=lambda turn: order_of(turn.served), reverse=True)
    return Compared(tuple(turns), _drawn(turns))


def waiting(turn: Turn, switches: Mapping[str, Switch]) -> list[str]:
    """The voters that will still answer this turn. One that is in neither this nor `votes` is not asked."""
    return [voter for voter in VOTERS if voter not in turn.votes and asks(switches[voter], turn.served["at"])]


def listed(found: Compared, answered: Callable[[str], bool]) -> tuple[Turn, ...]:
    """THE ORDER of the module note. `answered`: whether the operator answered a key, a skip included. Whether a turn's text
    is still there to grade is the caller's to ask."""

    def place(turn: Turn) -> int:
        return 2 if answered(turn.key) else int(turn.group != "missed")

    return tuple(sorted(found.shown, key=place))  # stable: each part stays newest first


def ungraded(turns: Iterable[Turn], answered: Callable[[str], bool]) -> int:
    """The differing turns that wait for a grade: the number beside the button. The agreed sample is not in it."""
    return sum(turn.differs and not answered(turn.key) for turn in turns)


# ── the score ─────────────────────────────────────────────────────────────────


def score_line(found: Compared, voters: Sequence[str], labels: Labels) -> dict[str, Any]:
    """One line of THE SCORE: Laya against `voters`. `turns` counts turns, graded or not; the rest counts graded ones."""
    names, every = ("laya", *voters), "both" if len(voters) == 1 else "all"
    counted = [turn for turn in found.turns if all(voter in turn.votes for voter in voters)]
    differ, agreed = [], []
    for turn in counted:
        if len({turn.said[name] for name in names}) > 1:
            differ.append(turn)
        elif turn.key in found.drawn:
            agreed.append(turn)

    def right(turns: Iterable[Turn]) -> list[dict[str, bool]]:
        graded = [(turn, (labels.get(turn.key) or {}).get("open")) for turn in turns]
        return [{name: turn.said[name] != is_open for name in names} for turn, is_open in graded if isinstance(is_open, bool)]

    apart, together = right(differ), right(agreed)
    return {
        "turns": len(counted),
        "differ": {"turns": len(differ), **{f"{name}_right": sum(each[name] for each in apart) for name in names}},
        "agreed": {
            "turns": len(agreed),
            f"{every}_right": sum(each["laya"] for each in together),
            f"{every}_wrong": sum(not each["laya"] for each in together),
        },
    }


def score(found: Compared, labels: Labels) -> dict[str, Any]:
    """`votesScoreSchema`."""
    return {**{voter: score_line(found, (voter,), labels) for voter in VOTERS}, "all": score_line(found, VOTERS, labels)}


# ── what a page is sent ───────────────────────────────────────────────────────


def answers(turn: Turn, switches: Mapping[str, Switch]) -> dict[str, Any]:
    """What a `votesRowSchema` row has beside a RECENT row's keys."""

    def answer(voter: str, name: str) -> dict[str, Any] | None:
        row = turn.votes.get(voter)
        if row is None:
            return None
        return {name: row[name], "p": row["p"], "cut": cut_of(voter, row), "checked": checked(voter, row), "ms": row["ms"]}

    return {
        "laya_checked": turn.said["laya"],
        "kev": answer("kev", "finalist"),
        "opus": answer("opus", "model"),
        "waiting": waiting(turn, switches),
        "group": turn.group,
    }


def status(
    voter: str,
    state: str,
    why: str | None = None,
    *,
    switch: Switch,
    said: Mapping[str, Any] | None = None,
    last_vote_at: str | None = None,
    today: str | None = None,
) -> dict[str, Any]:
    """`kevVoterStatusSchema` or `opusVoterStatusSchema`. `said`: `lab_files.read_voter_status`. `last_vote_at`: the newest
    row's `scored_at`, for a voter whose status file does not say. `today`: this machine's local day, for tests.

    How many turns wait and what Kev holds are known only while a voter runs. What Opus was asked today also when it is off."""
    if state not in lab_files.VOTER_STATES:
        raise ValueError(f"not a state: {state!r}")
    said = said or {}
    runs = state not in ("unavailable", "off")
    found = {
        "state": state,
        "why": None if why is None else files.clip(why, lab_files.KEV_WHY_MAX),
        "since": switch.since,
        "waiting": said.get("waiting") if runs else None,
        "dropped": said.get("dropped") if runs else None,
        "last_vote_at": said.get("last_vote_at") or last_vote_at,
    }
    if voter == "kev":
        return {**found, "memory_bytes": said.get("memory_bytes") if runs else None}
    counts = said if said.get("day") == (today or f"{datetime.now():%Y-%m-%d}") else {}
    return {**found, "calls_today": counts.get("calls_today", 0), "votes_today": counts.get("votes_today", 0)}
