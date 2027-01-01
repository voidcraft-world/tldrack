"""OPUS'S VOTER: the one owner of the questions that leave this Mac. It saves finished turns up, asks `claude-opus-5-6` about a
batch of them on the operator's Claude subscription, and keeps its answers. What a vote is, its switch and its rows: owned by
votes.py. How a call is made and whose bill it is: owned by the bridge (`bridge/tldrack/subscription_calls.py`), which this
plugin gets as `context.subscription_calls` (`Calls`) and never works around.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

WHAT LEAVES. Per turn its closing message as Laya read it (`live_turns.py` `closing`), after the rack's own pass for
credentials (`Calls.scrub`), under a number that means nothing outside the call. Around them Laya's question
(`claude_votes.py`). Never the request, the facts, a key, a path, a session, a grade or a note.

WHICH TURNS. Those that finished since the switch went on (`votes.asks`), have no row in the votes file, and are held by no
blind study. A study that does not read holds every turn. One text is asked once, however often it was judged. The queue is the
ledger itself, so it outlives a restart and nothing is written twice.

A TURN WRITTEN FOR ANOTHER AGENT is never sent: the deck deals no card for it, so its vote would be in no list and no score. It
is counted neither as waiting nor as dropped. Who a turn was for is asked at every look and right before a send, of the text's
newest verdict, and one nobody can place is sent, as the deck keeps it: owned by review_data.py (`for_agent`) — see the note
there.

WHEN. A batch is BATCH turns, the oldest first. It is sent when BATCH wait or the oldest has waited BATCH_WAIT_S, one call at a
time, and at most CALLS_A_DAY in a local day. A turn that waited longer than TURN_AGE_S, or whose text left the ledger, is
dropped and counted. A turn Opus was asked about and gave no answer for waits for the next batch once more, then it is dropped.

THE CLAUDE PLAN COMES FIRST (`STOPS`): no call while the freest account is past either stop. With no reading from the last hour
one call in UNKNOWN_S is allowed, and its reply brings the reading. An account that says it is at its limit is left alone until
its window resets, or REST_S when it does not say when.

WHAT HOLDS ACROSS A RESTART is `kept` in the status file (`lab_files.OPUS_KEPT`) beside the day's count of calls. A call is
counted there BEFORE it is sent, and one that cannot be counted is not sent. A status file that is there and does not read
counts as a full day, and so does none at all beside a vote of today.

OFF MEANS OFF. The setting is read before each look, right before each send and while the call runs. Off ends the client, keeps
nothing of its answer and ends the thread, and `press` returns only when it has ended. While off there is no thread, no process
and no look at the login.

A FAILURE is a call that brought no vote. The next one waits, longer each time (PAUSES_S), and one failure more than there are
pauses is the last: `failed` says why until the switch is pressed again. What must never happen twice is `failed` at once
(`FATAL`): another model, a call that was not on the subscription or ran past the plan, or votes that cannot be saved.

ONE THREAD while on. It alone reads the ledger and writes the files. The log gets counts and codes, never a text.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol

from laya_bridge import claude_votes, files, lab_files, ledger, review_data, rows, study, voters, votes
from laya_bridge.envelope import Refusal
from laya_bridge.live_turns import LiveState, live_state
from laya_bridge.paths import LAB_SETTINGS_FILENAME, opus_votes_path, opus_votes_status_path
from laya_bridge.review_surfaces import REVIEW_SURFACES
from laya_bridge.turns import decision_key

SURFACE = REVIEW_SURFACES[study.RACK_SURFACE]
BATCH = 25
HOUR_S = 3600.0
BATCH_WAIT_S = 2 * HOUR_S
TURN_AGE_S = 7 * 24 * HOUR_S
CALLS_A_DAY = 60
#: How full each window of the plan may be before Opus waits.
STOPS = {"five_hour": 0.70, "seven_day": 0.80}
UNKNOWN_S = HOUR_S
REST_S = 5 * HOUR_S
#: How often a turn is asked about at most.
ASKED_MOST = 2
PAUSES_S = (5 * 60.0, 30 * 60.0, 2 * HOUR_S)
#: Between two looks at the ledger, and between two looks at the plan while it is what a batch waits for.
LOOK_S, PLAN_LOOK_S = 30.0, 5 * 60.0
#: How long a press or a closing bridge waits for the client to be gone.
END_S = 15.0
MAX_TOKENS = 4_000
CALL_BUDGET_USD = 2.0

WINDOWS = {"five_hour": "5 hours", "seven_day": "week"}
NO_SUBSCRIPTION = "No Claude subscription is signed in here"
STUDY_UNREAD = "A blind study's files do not read, so no turn is sent"
#: The calls that end the voter at once, as the page is told.
FATAL = {
    "plan_overage": "The last call ran past the Claude plan. Switch Opus off and on to try again",
    "not_subscription": "The last call was not on the Claude subscription. Switch Opus off and on to try again",
    "tools_offered": "Claude Code offered the model tools, so its answer was not kept",
    "other_model": f"Another model than {votes.OPUS_MODEL} answered, so its answer was not kept",
    "unsaved": "The votes could not be saved. Switch Opus off and on to try again",
}
FAILED = {
    "login_unknown": "Claude Code did not say who is signed in",
    "cli_missing": "Claude Code did not start",
    "timeout": "Claude did not answer in time",
    "agent_error": "Claude Code ended with an error",
    "no_votes": "Claude answered without a single vote",
    "unread": "The files of Laya's turns could not be read or written",
}


class Calls(Protocol):
    """`bridge/tldrack/subscription_calls.py` `SubscriptionCalls`, whose docstrings are the contract."""

    def missing(self) -> str | None: ...

    def room(self, stops: Mapping[str, float], resting: Collection[str] = ()) -> dict[str, Any]: ...

    def scrub(self, text: str) -> str: ...

    def ask(self, **call: Any) -> dict[str, Any]: ...


class _Uncounted(Exception):
    """The call could not be counted, so it is not sent. Not an OSError: the bridge reads that as a client that is missing."""


@dataclass
class _Waiting:
    live: LiveState
    #: When the first turn with this text finished: how long it has waited.
    since: datetime
    #: The newest ledger decision on this text, which says who it was for.
    newest: Mapping[str, Any]


@dataclass
class _Run:
    """One switch-on."""

    base: Path
    switched_on: str
    follower: ledger.Follower
    end: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    waiting: dict[str, _Waiting] = field(default_factory=dict)
    voted: set[str] = field(default_factory=set)
    #: key → how often it was asked about and not answered.
    unanswered: dict[str, int] = field(default_factory=dict)
    #: account → when it may be asked again, epoch seconds.
    resting: dict[str, float] = field(default_factory=dict)
    dropped: int = 0
    #: Turns that finished before this were dropped for their age, and counted.
    dropped_before: datetime | None = None
    day: str = ""
    calls_today: int = 0
    votes_today: int = 0
    last_call_at: float | None = None
    last_vote_at: str | None = None
    failures: int = 0
    #: Epoch seconds before which no call is made, and why.
    not_before: float = 0.0
    held_up: tuple[str, str | None] = ("waiting_for_batch", None)
    failed: str | None = None
    #: Whether what holds across a restart was read.
    recalled: bool = False
    #: The status file as it was last written.
    said: dict[str, Any] | None = None


def why_full(full: Mapping[str, float]) -> str:
    for window, used in full.items():
        return f"The Claude plan is at {round(100 * used)}% of its {WINDOWS.get(window, window)}"
    return "The Claude plan is at its limit"


class OpusVotes:
    """`voters.Voter` for Opus (the module note). `clock`, `look`, `pauses` and `plan_look` are for tests."""

    def __init__(
        self,
        params_dir: Callable[[], Path | None],
        calls: Calls | None,
        log: Callable[[str], None] = lambda _message: None,
        *,
        clock: Callable[[], float] = time.time,
        look: float = LOOK_S,
        plan_look: float = PLAN_LOOK_S,
        pauses: Sequence[float] = PAUSES_S,
    ) -> None:
        self._params_dir, self._calls, self._log = params_dir, calls, log
        self._clock, self._look, self._plan_look, self._pauses = clock, look, plan_look, pauses
        self._question = ledger.question_hash({"type": SURFACE.question_type, "instructions": SURFACE.question})
        self._system = claude_votes.question_prompt(SURFACE.question)
        self._prompt = claude_votes.digest_of(self._system)
        self._switching = threading.Lock()
        self._run: _Run | None = None
        self._closed = False

    # -- voters.Voter ---------------------------------------------------------
    def mount(self) -> None:
        base = self._params_dir()
        if base is None or not votes.switch_of(base, "opus").on:
            return
        missing = self._missing(base)
        if missing is not None:
            self._log(f"[laya] Opus is switched on and was not started: {missing}")
            return
        try:
            votes.started(base, "opus")
        except (OSError, ValueError, RecursionError, files.SourceError) as error:
            self._log(f"[laya] when Opus was switched on could not be recorded ({type(error).__name__})")
        with self._switching:
            self._start(base)

    def press(self, on: bool) -> None:
        base = self._params_dir()
        with self._switching:
            missing = self._missing(base) if on else None
            if missing is not None:
                raise Refusal(409, "unavailable", missing)
            voters.write_switch(base, "opus", on)
            if on and base is not None:
                run = self._run
                if run is not None and run.failed is None and not run.end.is_set() and _alive(run):
                    return
                if not self._stop():
                    raise Refusal(503, "still_running", "The last call has not ended yet: try again in a moment")
                self._start(base)
            elif not self._stop():
                raise Refusal(503, "still_running", "The call did not end: Opus is off, and off again tries once more")

    def voter_status(self, last_vote_at: str | None) -> dict[str, Any]:
        base, run = self._params_dir(), self._run
        there = base is not None and files.is_real_dir(base)
        switch = votes.switch_of(base, "opus") if there and base is not None else votes.Switch()
        said = lab_files.read_voter_status(base, "opus") if there and base is not None else None
        if switch.on and run is not None and (_alive(run) or run.failed is not None):
            said = run.said or said
            state, why = ("failed", run.failed) if run.failed is not None else self._state_of(run)
        else:
            missing = self._missing(base)
            state, why = ("unavailable", missing) if missing is not None else ("off", switch.why)
            if state == "off" and switch.on:
                why = f"{LAB_SETTINGS_FILENAME} has it on, but it was not started: switch it on here"
        return votes.status("opus", state, why, switch=switch, said=said, last_vote_at=last_vote_at, today=self._today())

    def close(self) -> None:
        self._closed = True
        with self._switching:
            self._stop()

    # -- the thread -------------------------------------------------------------
    def _missing(self, base: Path | None) -> str | None:
        if base is None or not files.is_real_dir(base):
            return "Laya has no data folder here yet"
        if self._calls is None:
            return "This bridge cannot ask Claude: update it and start it again"
        return self._calls.missing()

    @staticmethod
    def _state_of(run: _Run) -> tuple[str, str | None]:
        return (run.said["state"], run.said["why"]) if run.said is not None else ("waiting_for_batch", None)

    def _start(self, base: Path) -> None:
        run = self._opened(base)
        if run is None:
            return
        run.thread = threading.Thread(target=self._work, args=(run,), name="laya-opus-votes", daemon=True)
        self._run = run
        run.thread.start()

    def _opened(self, base: Path) -> _Run | None:
        switch = votes.switch_of(base, "opus")
        if self._closed or not switch.on or switch.since is None:
            return None
        return _Run(base, switch.since, ledger.Follower(base, SURFACE.name))

    def _stop(self) -> bool:
        run = self._run
        if run is None:
            return True
        run.end.set()
        if run.thread is not None:
            run.thread.join(END_S)
            if run.thread.is_alive():
                return False
        self._run = None
        return True

    def _on(self, run: _Run) -> bool:
        """Whether this very switch-on still stands."""
        return not run.end.is_set() and votes.switch_of(run.base, "opus").since == run.switched_on

    def _work(self, run: _Run) -> None:
        while self._on(run) and self._step(run):
            run.end.wait(self._look)

    def _step(self, run: _Run) -> bool:
        """One look, whatever a file does. False once it has failed for good."""
        try:
            if not run.recalled:
                self._recall(run)
                run.recalled = True
            if run.failed is None:
                self._tick(run)
        except Exception as error:  # noqa: BLE001 — it is said on the page, and tried again after a pause
            self._log(f"[laya] Opus could not look at the turns ({type(error).__name__})")
            self._failed(run, "unread")
        if run.failed is None:
            return True
        with suppress(OSError, ValueError):
            self._say(run, "failed", run.failed)
        return False

    # -- what holds across a restart ----------------------------------------------
    def _today(self) -> str:
        return f"{datetime.fromtimestamp(self._clock()):%Y-%m-%d}"

    @staticmethod
    def _day_of(stamp: str) -> str | None:
        at = votes.moment(stamp)
        return None if at is None else f"{at.replace(tzinfo=timezone.utc).astimezone():%Y-%m-%d}"

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), timezone.utc).replace(tzinfo=None)

    def _recall(self, run: _Run) -> None:
        opus_votes_path(run.base).parent.mkdir(mode=0o700, exist_ok=True)
        run.day, run.dropped_before = self._today(), votes.moment(run.switched_on)
        said = lab_files.read_voter_status(run.base, "opus")
        if said is not None:
            run.day, run.calls_today, run.votes_today = said["day"], said["calls_today"], said["votes_today"]
            run.last_vote_at = said["last_vote_at"]
            self._recall_kept(run, said)
        elif os.path.lexists(opus_votes_status_path(run.base)):
            run.calls_today = CALLS_A_DAY
        held, code = lab_files.read_votes(run.base, "opus")
        if said is None and any(self._day_of(row["scored_at"]) == run.day for row in held):
            run.calls_today = CALLS_A_DAY
        run.voted = {row["key"] for row in held}
        if code not in (files.OK, files.MISSING):
            run.failed = FATAL["unsaved"]

    @staticmethod
    def _recall_kept(run: _Run, said: Mapping[str, Any]) -> None:
        kept = said.get("kept")
        if kept is None:
            return
        run.last_call_at, run.resting = kept["last_call_at"], dict(kept["resting"])
        if kept["since"] == run.switched_on:
            run.dropped, run.unanswered = said["dropped"], dict(kept["unanswered"])
            run.dropped_before = votes.moment(kept["dropped_before"])

    def _say(self, run: _Run, state: str, why: str | None = None) -> None:
        """Write the status file when it would say something new. OSError when it cannot."""
        before = run.dropped_before
        said = lab_files.voter_status(
            "opus",
            state=state,
            why=why,
            waiting=len(self._askable(run)),
            dropped=run.dropped,
            last_vote_at=run.last_vote_at,
            day=run.day,
            calls_today=run.calls_today,
            votes_today=run.votes_today,
            kept={
                "since": run.switched_on,
                "dropped_before": f"{before:%Y-%m-%dT%H:%M:%S.%f}Z" if before is not None else run.switched_on,
                "last_call_at": run.last_call_at,
                "resting": run.resting,
                "unanswered": dict(list(run.unanswered.items())[-lab_files.OPUS_UNANSWERED_MAX :]),
            },
            pid=os.getpid(),
            at=rows.utc_stamp(datetime.fromtimestamp(self._clock(), timezone.utc)),
        )
        if run.said is not None and {**said, "at": None} == {**run.said, "at": None}:
            return
        files.replace_whole(opus_votes_status_path(run.base), files.jsonl_line(said))
        run.said = said

    # -- one look -------------------------------------------------------------------
    def _askable(self, run: _Run) -> list[_Waiting]:
        """The turns that wait, oldest first, without the ones a blind study holds or that were written for another agent."""
        held = study.read(run.base, SURFACE.name)
        if held.code not in (files.OK, files.MISSING):
            return []
        addressees = review_data.addressees_now()
        return sorted(
            (
                each
                for key, each in run.waiting.items()
                if key not in held.held and not review_data.for_agent(addressees, each.newest)
            ),
            key=lambda each: (each.since, each.live.decision_id),
        )

    def _collect(self, run: _Run) -> None:
        switch = votes.switch_of(run.base, "opus")
        now = self._now()
        oldest, before = now - timedelta(seconds=TURN_AGE_S), run.dropped_before
        study_held = study.read(run.base, SURFACE.name).held
        anew, found = run.follower.read()
        had, run.waiting = (run.waiting, {}) if anew else ({}, run.waiting)
        for row in found:
            if row["kind"] != "decision":
                continue
            again = run.waiting.get(decision_key(row, SURFACE.name) or "")
            if again is not None:  # also when this one cannot be asked about
                again.newest = row
            if not votes.asks(switch, row["at"]):
                continue
            live, ended = live_state(row, self._question), votes.moment(row["at"])
            if isinstance(live, str) or ended is None or (before is not None and ended < before):
                continue
            if live.closing is None or not live.closing.strip() or not SURFACE.admits(live.closing):
                continue
            if live.key in run.voted or run.unanswered.get(live.key, 0) >= ASKED_MOST:
                continue
            known = run.waiting.get(live.key)
            run.waiting[live.key] = _Waiting(live, min(known.since, ended) if known is not None else ended, row)
        left = {key: each for key, each in had.items() if key not in run.waiting}
        left |= {key: each for key, each in run.waiting.items() if each.since < oldest}
        for key in left:
            run.waiting.pop(key, None)
        addressees = review_data.addressees_now()
        run.dropped += sum(
            key not in study_held and not review_data.for_agent(addressees, each.newest) for key, each in left.items()
        )
        if before is None or oldest > before:
            run.dropped_before = oldest

    def _tick(self, run: _Run) -> None:
        now, today = self._clock(), self._today()
        if run.day != today:
            run.day, run.calls_today, run.votes_today = today, 0, 0
        run.resting = {account: until for account, until in run.resting.items() if until > now}
        if study.read(run.base, SURFACE.name).code not in (files.OK, files.MISSING):
            self._say(run, "waiting_for_batch", STUDY_UNREAD)
            return
        self._collect(run)
        askable = self._askable(run)
        ready = len(askable) >= BATCH or (bool(askable) and self._now() - askable[0].since >= timedelta(seconds=BATCH_WAIT_S))
        if now < run.not_before:
            self._say(run, *run.held_up)
        elif not ready:
            self._say(run, "waiting_for_batch")
        elif run.calls_today >= CALLS_A_DAY:
            self._say(run, "waiting_for_plan", f"Today's {CALLS_A_DAY} calls are used: the next one is tomorrow")
        else:
            self._send(run)

    def _wait(self, run: _Run, seconds: float, state: str, why: str) -> None:
        run.not_before, run.held_up = self._clock() + seconds, (state, why)
        self._say(run, state, why)

    def _failed(self, run: _Run, code: str) -> None:
        run.failures += 1
        if run.failures > len(self._pauses):
            run.failed = f"{FAILED[code]}, {run.failures} times in a row. Switch Opus off and on to try again"
            return
        pause = self._pauses[run.failures - 1]
        again = datetime.fromtimestamp(self._clock() + pause)
        run.not_before = self._clock() + pause
        run.held_up = ("waiting_for_batch", f"{FAILED[code]}. The next try is at {again:%H:%M}")
        with suppress(OSError, ValueError):
            self._say(run, *run.held_up)

    # -- one call ---------------------------------------------------------------------
    def _account(self, run: _Run, calls: Calls) -> str | None:
        """The account to ask on now. None: the plan comes first, and the page is told why."""
        room = calls.room(STOPS, frozenset(run.resting))
        account, reason, now = room["profile"], room["reason"], self._clock()
        if account is None or reason == "no_subscription":
            why = NO_SUBSCRIPTION
        elif reason == "plan_window":
            why = why_full(room["full"])
        elif reason is not None and run.last_call_at is not None and 0 <= now - run.last_call_at < UNKNOWN_S:
            why = "Nobody has read the Claude plan lately, so it is one call an hour"
        else:
            return account
        self._wait(run, self._plan_look, "waiting_for_plan", why)
        return None

    def _send(self, run: _Run) -> None:
        calls = self._calls
        account = self._account(run, calls) if calls is not None and self._on(run) else None
        batch = self._askable(run)[:BATCH]  # looked up again: a study may have drawn one since
        if calls is None or account is None or not batch:
            return
        named = {str(place): each.live for place, each in enumerate(batch, 1)}
        prompt = claude_votes.batch_prompt(
            claude_votes.message(name, calls.scrub(live.closing or "")) for name, live in named.items()
        )
        sent = False

        def sending() -> None:
            nonlocal sent
            before = run.calls_today, run.last_call_at
            run.calls_today, run.last_call_at = run.calls_today + 1, self._clock()
            try:
                self._say(run, "voting")
            except (OSError, ValueError) as error:
                run.calls_today, run.last_call_at = before
                raise _Uncounted from error
            sent = True

        began = time.monotonic()
        try:
            answer = calls.ask(
                profile=account,
                feature="votes",
                model=votes.OPUS_MODEL,
                system_prompt=self._system,
                prompt=prompt,
                schema=claude_votes.VOTE_SCHEMA,
                max_tokens=MAX_TOKENS,
                budget_usd=CALL_BUDGET_USD,
                on=lambda: self._on(run),
                sending=sending,
            )
        except _Uncounted:
            self._log("[laya] Opus was not asked: the call could not be counted")
            self._failed(run, "unread")
            return
        took = time.monotonic() - began
        if answer["code"] == "stopped" or not self._on(run):
            return
        if answer["code"] is not None:
            self._unheard(run, account, answer["code"], answer.get("until"), sent)
        else:
            self._heard(run, named, answer, took)

    def _unheard(self, run: _Run, account: str, code: str, until: float | None, sent: bool) -> None:
        self._log(f"[laya] Opus gave no answer ({code})")
        if code == "plan_limit":
            now = self._clock()
            run.resting[account] = until if until is not None and until > now else now + REST_S
            self._say(run, "waiting_for_plan", why_full({}))  # the next look finds another account, or waits
        elif code == "not_subscription" and not sent:
            self._wait(run, self._plan_look, "waiting_for_plan", NO_SUBSCRIPTION)
        elif code in FATAL:
            run.failed = FATAL[code]
        else:
            self._failed(run, code if code in FAILED else "agent_error")

    def _heard(self, run: _Run, named: Mapping[str, LiveState], answer: Mapping[str, Any], took: float) -> None:
        model = str(answer.get("model") or "").partition("[")[0]  # "…[1m]" names the window, not another model
        if model != votes.OPUS_MODEL:
            self._log("[laya] another model than the pinned one answered")
            run.failed = FATAL["other_model"]
            return
        given = claude_votes.read_reply(str(answer.get("text") or ""), named)
        held = study.read(run.base, SURFACE.name)
        scored_at = rows.utc_stamp(datetime.fromtimestamp(self._clock(), timezone.utc))
        new, readable = [], held.code in (files.OK, files.MISSING)
        for name, live in named.items():
            if not readable or live.key in held.held:
                continue
            if name in given:
                new.append(
                    lab_files.opus_vote_row(
                        model=model,
                        prompt=self._prompt,
                        p=given[name],
                        scored_at=scored_at,
                        ms=round(1000 * took / len(named)),
                        decision_id=live.decision_id,
                        key=live.key,
                        at=live.at,
                        question_version=live.question_version,
                        served_model=live.served_model,
                        served_checkpoint=live.served_checkpoint,
                        served_p=live.served_p,
                        served_done_threshold=live.served_done_threshold,
                    )
                )
                continue
            asked = run.unanswered.pop(live.key, 0) + 1
            run.unanswered[live.key] = asked
            if asked >= ASKED_MOST and (gone := run.waiting.pop(live.key, None)) is not None:
                run.dropped += not review_data.for_agent(review_data.addressees_now(), gone.newest)
        try:
            lab_files.add_votes(run.base, "opus", new)
        except (OSError, ValueError, files.SourceError) as error:
            self._log(f"[laya] Opus's votes could not be saved ({type(error).__name__})")
            run.failed = FATAL["unsaved"]
            return
        for row in new:
            run.voted.add(row["key"])
            run.waiting.pop(row["key"], None)
            run.unanswered.pop(row["key"], None)
        self._log(f"[laya] Opus answered {len(given)} of {len(named)} turns in {took:.0f} s")
        if not given:
            self._failed(run, "no_votes")
            return
        run.failures, run.votes_today, run.last_vote_at = 0, run.votes_today + len(new), scored_at if new else run.last_vote_at
        self._say(run, "waiting_for_batch")


def _alive(run: _Run) -> bool:
    return run.thread is not None and run.thread.is_alive()
