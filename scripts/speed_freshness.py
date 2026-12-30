"""The freshness case: how long a change takes from where it is made to the row that shows it, and whether that row stays right.

    python3 scripts/speed.py --machine <label> --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case freshness

FIVE SOURCES, each changed as it really is, on the busy rack of `speed_fixture.py`:

- `agent`: an agent's turn ends. Its transcript names a model of its own and its `Stop` goes to `/hook`. Shown by the row's mark;
- `pr`: a pull request is merged on GitHub, which is the `gh` double of `review_double.py`. Shown by the row's worktree mark;
- `plan`: a plan file is edited and `tldrack plan sync` is run. Shown by that step's chip on the PLAN card;
- `decision`: a LEAD asks the operator, through `/lead/escalate`. Shown on the DECISIONS card of that run;
- `playbook`: a step of a run is done. Shown by that step on the PLAYBOOKS board, a page and window of its own.

EVERY CHANGE CARRIES A MARKER of its own, and only its own row may show it. An answer of 200 or an event proves nothing here: a
change counts from what `ui/tests/e2e/speed-freshness.ts` reads on the page. A merge and a playbook step have no text to carry
one. Theirs is the branch and the step, and a row that turns before its own change was made is told apart (`judge`).

THE FIVE MOMENTS of a change, and the times between them:

    made ─ discovery ─ observed ─ delivery ─ sent ─ render ─ painted …… settled

- made: just before the source is changed;
- observed: the bridge has it. For a merge this is when `gh` answered with it, for a plan the bridge's own `synced_at`, for
  the rest the answer to the write. A page can be sent a change before that answer is back, and then observed is sent;
- sent: the first body or stream frame that holds it on the right row reached the page's script;
- painted: the first frame that shows it, visible, on the right row. `total` is made to painted;
- settled: the last time it turned right. It is `painted` unless something older was drawn over it meanwhile.

So DISCOVERY LAG is the bridge not knowing yet, and DELIVERY LAG is the page not having been told. No change of the page can
mend the first.

ONE CLOCK. Everything is put on this process's `time.monotonic_ns`, which on one machine every process shares, so the `gh`
double's own stamps need nothing. A page's `performance.now()` is tied to it by round trips, for each document: of
`CLOCK_TRIPS` the shortest is kept, and the page's reading is taken to be from its middle, so it is wrong by half of it at
most. It is done again at the end, and the drift is added. More than `CLOCK_ERROR_MAX_MS` in all is a failure of the probe.

THE PHASE. A time is only worth something if the change was not made at a lucky moment, and what a lucky moment is depends on
how the change came in. So each timed change is one of two, by what the page itself recorded (`was_told`):

- TOLD: a frame of the stream brought it, or a read that began right after a hint of its domain (`HINT_READ_NS`), and that hint
  came after the change. A read that was on its way, or due, before the hint is no work of the hint's;
- POLLED: any other read brought it.

A polled change made just after a poll waits a whole interval, and one made just before it none. So polled changes must fall in
every quarter (`QUARTERS`) of the time between the two reads around them, reads that a hint began left out. A told change waits
for no read, and falls at the same place between two of them each time, which says nothing. What could make it lucky is a beat of
something else: a tick of the bridge, the rest between two pushed frames, another source whose change has just made the page
read. So told changes must fall in every quarter of each beat that the product has (`BEATS_S`), and of the time between two
changes of each other source. A way in is judged when more than a quarter of the source's changes used it, and fewer than
`LEAST` of them are too few to tell. All of this is measured, not assumed, and falling short of it is a failure of the probe.

A WAY IN THAT IS NOT USED ANY MORE FAILS ITS SOURCE. Were the hints to stop, the page would find everything by its polls, spread
well and seconds late. So a bridge that counts its changes in `/snapshot` (`changes`) is one that tells, and there at least
`TOLD_LEAST` of the changes of EVERY source must be told: `agent` by a frame, `plan`, `decision`, `playbook` and `pr` by a hint. The
rest is what a page's own read brings first now and then. Falling short of that is the product's failure and not the probe's. A
bridge without those counts is an older one: its polled changes are judged as polled, and nothing more is asked of it.

`pr` IS TIMED BY AN INTERVAL ALL THE SAME: the bridge finds a merge by looking. So its changes must fall in every quarter between
two answers of GitHub, however the page then heard of it, and the hint that must bring it is one after that answer.

WHAT ELSE IS GOING ON MATTERS TO `agent`. The page believes that a turn is over once it was told so twice. While the other sources
change, the next frame is never far. On a quiet rack the page asks for itself half a second later, and an older one waited for its
next poll. So the turns that end alone are a metric of their own, `agent_quiet_total`.

ONE ANSWER IS ONE OBSERVATION. Two changes that came in one body were drawn by one frame: that is one `render`. Two that the
bridge also learned at one moment, as it does all the merges between two looks, have one `delivery` too. Each change has its own
discovery and its own total.

A PULL REQUEST HAS TWO WAYS IN, and both are taken (`worktree/plugin.py` `_maybe_refresh_prs`): the open list, while a row's own
pull request is open, and the whole list, read again when a fetch made it old. The open list is asked for once a minute, and
looked at for news about every ten seconds between (`worktree/open_look.py`). A look that finds the same list leaves no line in the
double's log, but while there are merges each look finds a new one. An older bridge only asks once a minute. `gh`'s answers say
which list found each merge. The first is what `pr_*` times. The second is `pr_index_total`: a few samples, and no tail.

A trial takes minutes for that reason: the merges are spread over a whole minute, which is one interval of an older bridge and
six looks of this one, and the whole list is read again only once it is a minute old.

THE FAULTS, after the timed changes, each with changes of its own: pages that are hidden while things change and then come
back, a burst while a read is pending, an old answer that arrives after a newer one was painted, an event that never comes,
a stream that says nothing any more, and a bridge that restarts. Their times are kept in the trial's private file. They are
not in the metrics, except `refocus`.

WHOSE FAILURE. A change ends in exactly one verdict (`judge`), and one without is `unaccounted`:

- of the PRODUCT: `missing`, it was never right on the page, which fails the trial; `stale`, it was right and then something
  older was drawn over it; `misdirected`, another row showed it. The last two are counted and reported, and do not fail the
  trial: they are what a later step has to bring to zero;
- of the PROBE: `broken`, the marks contradict each other or a clock is off. It fails the trial, because its numbers mean nothing.

Two more failures are of a source and not of one change: a way in that is not used, the product's, and changes made at lucky
moments, the probe's (§ THE PHASE).

THE HINTS, `changed` on `/events`, are counted as each page got them, faults included (`bridge/tldrack/events.py` `ChangeHints`):
`hints`; `hints_repeated`, those whose count was not above one the page had already in that life of the bridge; and
`overlapping_reads`, the reads of a route in `ONE_READER` that began while the same page still had one on its way. The faults that
a page has to recover from are in `RECOVERIES`, and a change of theirs that was not right on its row is a `stale_recoveries`.
A stream that is lost, and an event that is dropped, take the hints with them.

THREE PLANTS in each trial prove that the verdicts can be reached: an old answer given to the page once more after the new
one was painted (it must be found `stale`), a change that is never made (`missing`), and one made on another row
(`misdirected`). A plant that is not caught fails the trial.

WHAT THE PROBE COSTS is in the block too: the recorder's own time on the page, and the browser's processes, memory and CPU.
They run beside the rack and are part of what these numbers were measured under.

Stdlib only.
"""

from __future__ import annotations

import contextlib
import json
import queue
import re
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import speed
import speed_fixture
from speed_cases import P95_SAMPLES_MIN, Block, Case, Metric, Trial
from speed_fixture import PREFIX, until

UI = speed.ROOT / "ui"
OBSERVER = "tests/e2e/speed-freshness.ts"

SOURCES = ("agent", "pr", "plan", "decision", "playbook")
#: The page that shows each source, and the route that brings it there.
SHOWN_BY = {
    "agent": ("rack", "/snapshot"),
    "pr": ("rack", "/plugin/worktree/state"),
    "plan": ("rack", "/plans"),
    "decision": ("rack", "/lead/state"),
    "playbook": ("board", "/playbooks"),
}
#: Whose marker is a place and not a text (module docstring § EVERY CHANGE CARRIES A MARKER).
MARKED_BY_PLACE = ("pr", "playbook")

#: The faults after which a page has missed something and must find it by itself (module docstring § THE HINTS).
RECOVERIES = ("background", "dropped", "lost", "restart")
#: The routes that a page may have one read of at a time: `ui/src/agent-rack/plugin-poller.ts` reads them, for a hint too.
ONE_READER = ("/plans", "/lead/state", "/plugin/worktree/state")

#: Timed changes of each source in a trial: enough for a p95, and some over.
CHANGES = P95_SAMPLES_MIN + 4
#: Seconds between two changes of one source. None keeps step with a beat of `BEATS_S`, and no two are alike: one beat for all
#: would put each change just after the same other one. The merges take a minute together, `PR_WATCH_S`.
PACE_S = {"agent": 2.9, "pr": 2.6, "plan": 2.7, "decision": 3.1, "playbook": 2.3}
#: Of the four quarters between two reads, those that a source's polled changes must fall in. An older board reads when it hears
#: of anything, so the time between two of its reads is no one length.
QUARTERS = {"agent": 4, "pr": 4, "plan": 4, "decision": 4, "playbook": 3}
#: The beats of the product, in seconds: the page's polls (3, 4 and 5) and the bridge's ticks and looks (1, 2, 5 and 10).
BEATS_S = (1, 2, 3, 4, 5, 10)
#: Changes that say where a source's fall: with fewer, a quarter is left out by luck.
LEAST = 12
#: The part of a source's changes that must be told where the bridge tells (module docstring § A WAY IN THAT IS NOT USED).
TOLD_LEAST = 0.75
#: The domain of the hint that tells of each source. A frame tells of `agent`.
DOMAINS = {"pr": "worktree", "plan": "plans", "decision": "lead", "playbook": "playbooks"}
#: A read that began within this time after a hint is that hint's: the page may have to end another read of the route first. A read
#: that was due anyway falls in it one time in sixteen at a poll of 4 seconds, which is far from `TOLD_LEAST`.
HINT_READ_NS = 250_000_000
#: Two reads closer than this are one: the board asks for its list and its run together.
ONE_READ_NS = 250_000_000
#: `plugins/worktree/worktree/harbor.py` `PR_OPEN_WATCH_SECONDS`: the longest that a merge waits for the open list, also when
#: GitHub had the looks between stand back.
PR_WATCH_S = 60.0
#: Merges that only the whole list finds (module docstring § A PULL REQUEST HAS TWO WAYS IN).
INDEX_MERGES = 4
#: How long a painted change is watched for something older to be drawn over it: longer than the slowest poll of a page, 5
#: seconds. The plans' own rests for a minute where the bridge tells of them, and what is read meanwhile a change began.
STABLE_S = 5.5
#: A change that is not on the page by then never came.
NEVER_S = 15.0
PR_NEVER_S = PR_WATCH_S + 20.0
#: An answer is held for less than the page's own time limit on a read, 2.5 seconds.
HOLD_S = 2.0
BURST = 8
#: Turns that end while nothing else happens, and the seconds between two: more than a poll of the rack, for an older page that
#: needed its next one to believe the first.
QUIET = 6
QUIET_PACE_S = 4.1

CLOCK_TRIPS = 25
CLOCK_ERROR_MAX_MS = 5.0
#: This Mac may run one test browser at a time, and a launch waits for its turn.
BROWSER_SECONDS = 620.0

MS = 1_000_000
FRESH, STALE, MISDIRECTED, MISSING, BROKEN = "fresh", "stale", "misdirected", "missing", "broken"


# -- a change, and its verdict -------------------------------------------------


@dataclass
class Change:
    """One change of one source, and what came of it. Every time is `time.monotonic_ns`. `paints`: each time the right row began
    (True) or stopped (False) to show it."""

    token: str
    source: str
    key: str
    marker: str
    scenario: str
    made: int | None = None
    observed: int | None = None
    #: When the read that brought it began. None: a frame did.
    asked: int | None = None
    sent: int | None = None
    way: str | None = None
    paints: list[tuple[int, bool]] = field(default_factory=list)
    elsewhere: int | None = None
    watched_until: int | None = None

    @property
    def painted(self) -> int | None:
        return next((at for at, ok in self.paints if ok), None)

    @property
    def settled(self) -> int | None:
        """The last time it turned right, or None while it is not right."""
        return self.paints[-1][0] if self.paints and self.paints[-1][1] else None


def judge(change: Change, slack_ns: int = int(CLOCK_ERROR_MAX_MS * MS)) -> tuple[str, str]:
    """The one verdict of a change that is no longer watched, and why (module docstring § WHOSE FAILURE). `slack_ns`: how far
    two clocks may be apart before their order says something."""
    painted, until_ = change.painted, change.watched_until
    if until_ is None:
        return BROKEN, "it is watched still"
    if change.elsewhere is not None:
        return MISDIRECTED, "another row shows its marker"
    if painted is None:
        return MISSING, "never painted" + ("" if change.sent is None else ", though the page was sent it")
    if change.made is None or painted + slack_ns < change.made:
        early = "painted before it was made"
        return (MISDIRECTED if change.source in MARKED_BY_PLACE else BROKEN), early
    if change.sent is None:
        return BROKEN, "painted, and no answer that holds it was seen"
    if painted + slack_ns < change.sent:
        return BROKEN, "painted before the page was sent it"
    if change.sent + slack_ns < change.made:
        return BROKEN, "sent before it was made"
    if not all(ok for _at, ok in change.paints):
        return STALE, "something older was drawn over it" + ("" if change.settled else ", and stayed")
    if until_ - painted < STABLE_S * 1e9:
        return BROKEN, "not watched for long enough after it was painted"
    return FRESH, ""


def stages(change: Change) -> dict[str, float]:
    """The times between the moments of a change that was painted, in ms. Two clocks can put two moments of one instant the
    wrong way round by less than their error, and that is 0."""
    made, sent, painted = change.made, change.sent, change.painted
    if made is None or sent is None or painted is None:
        raise ValueError(f"{change.token} has no times")
    observed = min(sent, change.observed if change.observed is not None else sent)
    spans = {"discovery": (made, observed), "delivery": (observed, sent), "render": (sent, painted), "total": (made, painted)}
    if change.settled is not None:
        spans["settled"] = (made, change.settled)
    return {name: max(0, end - start) / MS for name, (start, end) in spans.items()}


def phase_of(at: int, polls: Sequence[int]) -> float | None:
    """Where `at` fell between the two polls around it, 0 up to 1. None: there were no two."""
    polls = [poll for n, poll in enumerate(polls) if n == 0 or poll - polls[n - 1] >= ONE_READ_NS]
    before = max((poll for poll in polls if poll <= at), default=None)
    after = min((poll for poll in polls if poll > at), default=None)
    return None if before is None or after is None else (at - before) / (after - before)


def quarters(phases: Iterable[float | None]) -> set[int]:
    """The quarters of the interval that these phases fell in (module docstring § THE PHASE)."""
    return {int(phase * 4) for phase in phases if phase is not None}


def was_told(change: Change, hints: Iterable[int], slack_ns: int = int(CLOCK_ERROR_MAX_MS * MS)) -> bool:
    """Did a frame bring this change, or a read that a hint began? `hints`: when its page heard one of its domain. The change
    and the hint are on two clocks, the hint and the read on one (module docstring § THE PHASE)."""
    if change.way == "stream":
        return True
    since = change.observed if change.source == "pr" else change.made
    if change.asked is None or since is None:
        return False
    return any(since - slack_ns <= hint <= change.asked < hint + HINT_READ_NS for hint in hints)


def misfits(
    source: str,
    changes: Sequence[Change],
    reads: Sequence[int],
    hints: Sequence[int],
    others: Mapping[str, Sequence[int]],
    tells: bool,
) -> tuple[str, list[str]]:
    """What the product did wrong with the way in of these changes of `source`, or "", and why their times say nothing (module
    docstring § THE PHASE). `reads`: when its route was read, for `pr` when GitHub was. `others`: when each other source was
    changed. `tells`: the bridge counts its changes. One that never came is `judge`'s to tell."""
    came = [change for change in changes if change.made is not None and change.sent is not None]
    if len(came) < LEAST:
        return "", [f"{len(came)} of its changes came, which are too few to tell where they fall"]
    told: list[Change] = []
    polled: list[Change] = []
    for change in came:
        (told if was_told(change, hints) else polled).append(change)
    if tells and len(told) < TOLD_LEAST * len(came):
        by = f"a hint of {DOMAINS[source]!r}" if source in DOMAINS else "a frame of the stream"
        return f"{len(told)} of {len(came)} changes were brought by {by}, and the page found the rest by itself", []
    if source == "pr":
        return "", _uneven(came, reads, QUARTERS[source], "two answers of GitHub")
    found = []
    if len(polled) * 4 > len(came):
        own = [read for read in reads if not any(0 <= read - hint < HINT_READ_NS for hint in hints)]
        found += _uneven(polled, own, QUARTERS[source], "two reads")
    if len(told) * 4 > len(came):
        for beat in BEATS_S:
            ns = beat * 1_000_000_000
            fell = quarters((change.made or 0) % ns / ns for change in told)
            if len(told) >= LEAST and len(fell) < 4:
                found.append(f"its told changes fell in {len(fell)} of the 4 quarters of a beat of {beat} s")
        for other, times in others.items():
            found += _uneven(told, times, 4, f"two changes of {other}")
    return "", found


def _uneven(changes: Iterable[Change], marks: Sequence[int], least: int, between: str) -> list[str]:
    """What is wrong with where these fell between the two `marks` around each."""
    phases = [phase for change in changes if (phase := phase_of(change.made or 0, marks)) is not None]
    if len(phases) < LEAST:
        return [f"{len(phases)} of its changes fell between {between}, which are too few to tell"]
    fell = quarters(phases)
    return [f"its changes fell in {len(fell)} of the 4 quarters between {between}"] if len(fell) < least else []


# -- the clock -----------------------------------------------------------------


@dataclass(frozen=True)
class Clock:
    """A document's `performance.now()` on this process's monotonic clock (module docstring § ONE CLOCK)."""

    offset_ns: float
    error_ns: float

    def at(self, page_ms: float) -> int:
        return round(page_ms * MS + self.offset_ns)


def clock_from(trips: Iterable[tuple[int, float, int]]) -> Clock:
    """The clock that round trips give: when each was sent, what the page read, when it was back."""
    sent, read_ms, back = min(trips, key=lambda trip: trip[2] - trip[0])
    return Clock((sent + back) / 2 - read_ms * MS, (back - sent) / 2)


def clock_error_ms(first: Clock, last: Clock) -> float:
    """How far off a time between these two readings of one document's clock can be."""
    return (max(first.error_ns, last.error_ns) + abs(last.offset_ns - first.offset_ns)) / MS


def repeated(hints: Iterable[Mapping[str, Any]]) -> int:
    """How many of these told a page nothing: it had as high a count of that domain already, in that life of the bridge."""
    highest: dict[tuple[Any, ...], int] = {}
    found = 0
    for hint in hints:
        about = tuple(hint[name] for name in ("page", "doc", "epoch", "domain"))
        found += hint["rev"] <= highest.get(about, 0)
        highest[about] = max(hint["rev"], highest.get(about, 0))
    return found


# -- GitHub, as the double says it ---------------------------------------------


@dataclass(frozen=True)
class Answer:
    """One list that `gh` gave: when, `open` or `all`, and the state of each pull request in it."""

    at: int
    asked: str
    states: Mapping[str, str]


def read_answers(path: Path) -> list[Answer]:
    if not path.is_file():
        return []
    lines = [line for line in path.read_text(encoding="utf-8").splitlines(keepends=True) if line.endswith("\n")]
    return [Answer(row["monotonic_ns"], row["asked"], row["states"]) for row in map(json.loads, lines)]


def found_by(number: int, answers: Sequence[Answer]) -> tuple[int, str] | None:
    """When the bridge was first told that `number` is merged, and what made it ask: `watch`, the open list that no longer had
    it, or `index`, the whole list on its own (module docstring § A PULL REQUEST HAS TWO WAYS IN)."""
    for n, answer in enumerate(answers):
        if answer.asked == "all" and answer.states.get(str(number)) == "MERGED":
            before = answers[n - 1] if n else None
            watched = before is not None and before.asked == "open" and str(number) not in before.states
            return answer.at, "watch" if watched else "index"
    return None


class GitHub:
    """The list of pull requests that the rack's `gh` reads: one for each branch it is given, all open."""

    def __init__(self, folder: Path, heads: Mapping[str, str]) -> None:
        self.path, self.log = folder / "index.json", folder / "index-answers.jsonl"
        self._lock = threading.Lock()
        self.numbers = {branch: 401 + n for n, branch in enumerate(sorted(heads))}
        self.rows = {branch: self._row(branch, head) for branch, head in heads.items()}
        self._write()

    def _row(self, branch: str, head: str) -> dict[str, Any]:
        number = self.numbers[branch]
        return {
            "number": number,
            "headRefName": branch,
            "headRefOid": head,
            "baseRefName": "main",
            "state": "OPEN",
            "url": f"https://github.com/invented/busy-rack/pull/{number}",
            "isDraft": False,
            "mergedAt": None,
            "updatedAt": "2026-12-01T00:00:00Z",
        }

    def _write(self) -> None:
        part = self.path.with_suffix(".part")
        part.write_text(json.dumps(list(self.rows.values())), encoding="utf-8")
        part.replace(self.path)  # `gh` reads the list before or after a merge, never half of one

    def merge(self, branch: str) -> None:
        with self._lock:
            self.rows[branch] |= {"state": "MERGED", "mergedAt": "2026-12-02T00:00:00Z", "updatedAt": "2026-12-02T00:00:00Z"}
            self._write()

    def answers(self) -> list[Answer]:
        return read_answers(self.log)


# -- the browser ---------------------------------------------------------------


class ProbeError(speed.SpeedError):
    """The observer did not do what it was asked. Never the product's failure."""


class Observer:
    """The browser process (`ui/tests/e2e/speed-freshness.ts`): asks it, and files what its pages say under each change."""

    def __init__(self, origin: str, raw: Path) -> None:
        argv = ["node", "--import", "./tests/register.mjs", OBSERVER, origin, f"{PREFIX}lead"]
        self._raw = raw.open("w", encoding="utf-8")
        self.process = subprocess.Popen(
            argv, cwd=UI, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )  # what it says on stderr is for whoever waits: a launch can stand in a queue for minutes
        self._lock = threading.Lock()
        self._asked = 0
        self._answers: dict[int, queue.Queue[dict[str, Any]]] = {}
        self.changes: dict[str, Change] = {}
        self.clocks: dict[tuple[str, float], Clock] = {}
        self.events: list[dict[str, Any]] = []
        self.polls: dict[tuple[str, str], list[int]] = {}
        self.hints: list[dict[str, Any]] = []
        self.hinted: dict[tuple[str, str], list[int]] = {}
        self.overlapping = 0
        self.problems: list[str] = []
        self.version = ""
        self._ready = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()

    # What it says. One thread reads, so a change is written from one place.

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self._raw.write(line)
            said = json.loads(line)
            if "id" in said:
                self._answers[said["id"]].put(said)
            elif said["kind"] == "ready":
                self._ready.set()
            elif said["kind"] == "browser":
                self.version = said["version"]
            elif said["kind"] == "pageerror":
                self.problems.append(f"the {said['page']} page threw: {said['text']}")
            else:
                self._file(said)
        self._ready.set()  # it is over: whoever waits finds out why

    def _file(self, said: dict[str, Any]) -> None:
        if said["kind"] == "hint":
            self.hints.append(said)  # each is counted, and timed once the page's clock is tied
            if (said["page"], said["doc"]) in self.clocks:
                at = self.clocks[said["page"], said["doc"]].at(said["at"])
                self.hinted.setdefault((said["page"], said["domain"]), []).append(at)
            return
        if said["kind"] == "poll" and said["path"] in ONE_READER and said["during"]:
            self.overlapping += 1
        clock = self.clocks.get((said["page"], said["doc"]))
        if clock is None:
            if said["kind"] != "poll":  # a page reads before its clock is tied, and nothing is watched yet
                self.problems.append(f"the {said['page']} page was loaded again: its clock is not known")
            return
        at = clock.at(said["at"])
        if said["kind"] == "poll":
            self.polls.setdefault((said["page"], said["path"]), []).append(at)
            return
        change = self.changes.get(said.get("token", ""))
        if change is None:
            self.events.append({**said, "at": at})
        elif said["kind"] == "paint":
            change.paints.append((at, said["ok"]))
        elif said["kind"] == "elsewhere":
            change.elsewhere = at
        elif said["kind"] == "sent":
            change.sent, change.way = at, said["way"]
            change.asked = clock.at(said["began"]) if "began" in said else None
            if "synced_at" in said:  # the bridge's wall clock, which on this machine is ours
                change.observed = round(said["synced_at"] * 1e9) - (time.time_ns() - time.monotonic_ns())

    def ready(self) -> None:
        if not self._ready.wait(BROWSER_SECONDS) or self.process.poll() is not None:
            raise ProbeError("the browser did not start (npm ci in ui/, and a Google Chrome or TLDRACK_E2E_BROWSER=bundled)")

    def ask(self, verb: str, *, seconds: float = 60.0, **given: Any) -> dict[str, Any]:
        with self._lock:
            self._asked += 1
            number = self._asked
            box = self._answers[number] = queue.Queue(1)
            assert self.process.stdin is not None
            try:
                self.process.stdin.write(json.dumps({"id": number, "verb": verb, **given}) + "\n")
                self.process.stdin.flush()
            except OSError as exc:
                raise ProbeError(f"the browser is gone: {exc}") from exc
        try:
            said = box.get(timeout=seconds)
        except queue.Empty:
            raise ProbeError(f"the browser did not answer {verb} within {seconds:.0f} s") from None
        finally:
            del self._answers[number]
        if not said["ok"]:
            raise ProbeError(f"the browser could not {verb}: {said['error']}")
        return said

    def tell(self, page: str, method: str, *given: Any) -> Any:
        return self.ask("tell", page=page, method=method, given=list(given))["said"]

    def tie_clock(self, page: str) -> tuple[float, Clock]:
        trips: list[tuple[int, float, int]] = []
        doc = 0.0
        for _ in range(CLOCK_TRIPS):
            sent = time.monotonic_ns()
            said = self.ask("clock", page=page)
            trips.append((sent, said["at"], time.monotonic_ns()))
            doc = said["doc"]
        return doc, clock_from(trips)

    def open(self, run: str) -> None:
        self.ask("open", run=run)
        for page in ("rack", "board"):
            doc, clock = self.tie_clock(page)
            self.clocks[page, doc] = clock

    def clock_errors(self) -> list[float]:
        """Read each page's clock again: how far off its times can be, in ms."""
        found = []
        for page in ("rack", "board"):
            doc, last = self.tie_clock(page)
            first = self.clocks.get((page, doc))
            if first is None:
                raise ProbeError(f"the {page} page was loaded again")
            found.append(clock_error_ms(first, last))
        return found

    def watch(self, change: Change) -> None:
        self.changes[change.token] = change
        page = SHOWN_BY[change.source][0]
        item = {name: getattr(change, name) for name in ("token", "source", "key", "marker")}
        self.tell(page, "watch", [item])

    def forget(self, changes: Iterable[Change]) -> None:
        """Watch these no more. What the page saw of them up to now is filed when this returns."""
        ours = list(changes)
        for page in ("rack", "board"):
            tokens = [change.token for change in ours if SHOWN_BY[change.source][0] == page]
            if tokens:
                self.tell(page, "forget", tokens)
        now = time.monotonic_ns()
        for change in ours:
            change.watched_until = now

    def event(self, kind: str, since: int, seconds: float = 6.0, **match: Any) -> dict[str, Any]:
        """The first `kind` after `since`. A fault that did not happen is the probe's failure."""

        def look() -> dict[str, Any] | None:
            wanted = {"kind": kind, **match}
            return next((e for e in self.events if e["at"] >= since and all(e.get(k) == v for k, v in wanted.items())), None)

        try:
            return until(kind, look, seconds)
        except speed.SpeedError:
            raise ProbeError(f"the page said no {kind!r} within {seconds:.0f} s") from None

    def cost(self) -> dict[str, float]:
        """What the browser has used so far."""
        pids = speed_fixture.descendants([self.process.pid])
        table = speed_fixture.said_by(["ps", "-o", "rss=,time=", "-p", ",".join(map(str, pids))])
        rows = [line.split() for line in table.splitlines() if line.strip()]
        return {
            "observer_processes": float(len(rows)),
            "observer_rss": sum(int(rss) for rss, _ in rows) / 1024,
            "observer_cpu": sum(cpu_seconds(spent) for _, spent in rows),
        }

    def close(self) -> None:
        with contextlib.suppress(speed.SpeedError):
            self.ask("close", seconds=15)
        assert self.process.stdin is not None
        with contextlib.suppress(OSError):
            self.process.stdin.close()  # which also ends it
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(10)
        self._raw.close()


def cpu_seconds(said: str) -> float:
    """`ps`'s `time`: `[[days-]hours:]minutes:seconds`."""
    days, _, clock = said.rpartition("-")
    total = 0.0
    for part in clock.split(":"):
        total = total * 60 + float(part)
    return total + 86_400 * float(days or 0)


# -- the five sources ----------------------------------------------------------


def board_body(steps: int) -> dict[str, Any]:
    """A playbook of the operator's own steps, all of them ready at once: a run of it starts no session."""
    return {
        "format": "tldrack-playbook/1",
        "title": "The freshness round",
        "summary": "Each step is one change.",
        "learn": "ask",
        "steps": [
            {
                "kind": "you",
                "id": f"S{n}",
                "title": f"Step S{n}",
                "after": [],
                "position": {"x": 320 * ((n - 1) % 6), "y": 200 * ((n - 1) // 6)},
            }
            for n in range(1, steps + 1)
        ],
    }


class Field:
    """The five sources of one trial, and each change made to them. A method that makes a change returns it, watched."""

    def __init__(self, trial: Trial, observer: Observer) -> None:
        self.trial, self.busy, self.observer = trial, trial.busy, observer
        self.client = self.busy.client
        self.changes: list[Change] = []
        self._lock = threading.Lock()
        plain = [name for name in self.busy.agents if re.fullmatch(rf"{PREFIX}\d+", name)]
        #: Rows whose turn has not ended yet, and those whose pull request is open. A row is used once for each.
        self.idle_rows, self.open_rows = iter(plain), iter(plain)
        self.branches = {str(path): branch for branch, path in self.busy.repository.trees.items()}
        heads = {self.branch_of(name): "" for name in plain}
        for row in self.client.need("/plugin/worktree/state")["worktrees"]:
            if row["branch"] in heads:
                heads[row["branch"]] = row["oid"]
        self.github = GitHub(self.busy.root / "review-double", heads)
        self.plan = Path(self.busy.plan_paths[0])
        self.plan_steps: list[str] = []
        self.decisions: dict[str, str] = {}
        self.board = ""
        self.board_rev = 0
        self.board_steps = iter(range(1, 41))
        self.lead: dict[str, str] = {}

    def branch_of(self, session: str) -> str:
        return self.branches[str(self.busy.agents[session].cwd)]

    # Before the first change.

    def prepare(self) -> None:
        """Give each source what it needs, and restart the bridge: one that already asked `gh`, before there was a list,
        leaves it alone for ten minutes."""
        counts = self.busy.counts
        self._write_plan_file()
        # The one lead of this rack. Its key is where its own CLI finds it: `bridge/tldrack/lead/keys.py`.
        (key,) = (self.busy.root / "state" / "lead-keys").glob("*.key")
        self.lead = {**self.client.pane(f"{PREFIX}lead"), "X-VC-Lead-Key": key.read_text(encoding="utf-8").strip()}
        self.restart()
        for agent in self.busy.agents.values():
            agent.work()  # what a row's agent does is in the bridge's memory alone
        until(
            "every row is at work again",
            lambda: sum(row["state"] == "busy" for row in self.client.rows().values()) == counts["rows"],
        )
        operator = self.client.operator()
        saved = self.client.need("/playbooks/action", {"action": "save", "if_rev": 0, "body": board_body(40)}, operator)[
            "playbook"
        ]
        started = {"action": "run", "id": saved["id"], "if_rev": saved["rev"]}
        run = self.client.need("/playbooks/action", started, operator)["run"]
        self.board, self.board_rev = run["id"], run["rev"]

    def restart(self) -> None:
        before = self.client.need("/update")["boot_id"]
        status, said = self.client.ask("/update", {"action": "restart"}, self.client.operator())
        if status != 202:
            raise speed.SpeedError(f"the bridge did not take the restart: {status} {str(said)[:200]}")

        def back() -> bool:
            try:
                return self.client.need("/update")["boot_id"] != before
            except (OSError, speed.SpeedError):
                return False  # it is down, which is the point

        until("the bridge is back", back)

    # The plan. Its file is written here as a hand edit writes it, and told by the CLI.

    def _cli(self, *arguments: str) -> None:
        argv = [self.busy.product.python, "-m", "tldrack.main", *arguments]
        env = {name: value for name, value in self.busy.rack.env().items() if name not in ("TMUX", "TMUX_PANE")}
        ran = subprocess.run(argv, cwd=self.busy.root, env=env, capture_output=True, text=True, timeout=60, check=False)
        if ran.returncode != 0:
            raise speed.SpeedError(f"tldrack {' '.join(arguments[:2])} failed: {ran.stderr.strip()[-300:]}")

    def _write_plan_file(self) -> None:
        """The fixture pushes its plans and writes none. This one gets the file it would have come from."""
        pushed = next(row["plan"] for row in self.client.need("/plans")["plans"] if row["path"] == str(self.plan))
        self.plan.parent.mkdir(parents=True, exist_ok=True)
        self._cli("plan", "new", str(self.plan), "--title", pushed["title"])
        self._edit_plan(lambda plan: (plan.clear(), plan.update(pushed)))
        self._cli("plan", "sync", "--plan", str(self.plan))
        self.plan_steps = [step["id"] for step in pushed["steps"]]

    def _edit_plan(self, edit: Callable[[dict[str, Any]], object]) -> int:
        """Write the plan's block after `edit`, and say when: just before the file was the new one."""
        page = self.plan.read_text(encoding="utf-8")
        head, start, rest = page.partition('<script type="application/json" id="tldrack-plan">')
        block, end, tail = rest.partition("</script>")
        plan = json.loads(block)
        edit(plan)
        text = json.dumps(plan).replace("</", "<\\/").replace("<!--", "\\u003c!--")
        part = self.plan.with_suffix(".part")
        part.write_text(f"{head}{start}\n{text}\n{end}{tail}", encoding="utf-8")
        at = time.monotonic_ns()
        part.replace(self.plan)
        return at

    # A change of each source.

    def _watched(self, source: str, key: str, marker: str, scenario: str) -> Change:
        with self._lock:
            change = Change(f"fz-{len(self.changes):03d}", source, key, marker, scenario)
            self.changes.append(change)
        self.observer.watch(change)
        return change

    def _number(self) -> str:
        return f"fz-{time.monotonic_ns() // 1000 % 10**10:010d}"

    def finish(self, scenario: str) -> Change:
        """An agent's turn ends."""
        row = next(self.idle_rows)
        change = self._watched("agent", row, f"claude-{self._number()}", scenario)
        self.end_turn(change, row)
        return change

    def end_turn(self, change: Change, row: str) -> None:
        change.made = time.monotonic_ns()
        text = f"The work of {row} is done."
        said = {
            "id": change.token,
            "model": change.marker,
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": text}],
        }
        agent = self.busy.agents[row]
        agent._entry("assistant", said)  # as `Agent.say` does, and it names the model
        status = agent.hook("Stop", {"last_assistant_message": text})
        if status != 200:
            raise speed.SpeedError(f"the Stop hook of {row} answered {status}")
        change.observed = time.monotonic_ns()

    def merge(self, scenario: str) -> Change:
        row = next(self.open_rows)
        change = self._watched("pr", row, self.branch_of(row), scenario)
        change.made = time.monotonic_ns()
        self.github.merge(change.marker)
        return change

    def edit_step(self, n: int, scenario: str) -> Change:
        """Step `n` of the plan gets another title, in its file, and the rack is told."""
        step = self.plan_steps[n % len(self.plan_steps)]
        change = self._watched("plan", step, f"Weigh {self._number()} again", scenario)

        def edit(plan: dict[str, Any]) -> None:
            next(row for row in plan["steps"] if row["id"] == step)["title"] = change.marker

        change.made = self._edit_plan(edit)
        self.sync_plan()
        return change

    def sync_plan(self) -> None:
        self._cli("plan", "sync", "--plan", str(self.plan))

    def escalate(self, scenario: str) -> Change:
        change = self._watched("decision", self.busy.lead_run, f"Which way for {self._number()}", scenario)
        body = {"title": change.marker, "detail": "Both are fine.", "blocking": False, "assume": "the first"}
        change.made = time.monotonic_ns()
        said = self.client.need("/lead/escalate", body, self.lead)
        change.observed = time.monotonic_ns()
        self.decisions[change.token] = said["key"]
        return change

    def withdraw(self, change: Change) -> None:
        """Take a decision back once it is no longer watched: a card that only grows is not what an operator has."""
        body = {"withdraw": self.decisions.pop(change.token), "reason": "it was measured"}
        self.client.need("/lead/escalate", body, self.lead)

    def step_done(self, scenario: str) -> Change:
        step = f"S{next(self.board_steps)}"
        change = self._watched("playbook", self.board, step, scenario)
        body = {"action": "done", "run": self.board, "if_rev": self.board_rev, "step": step}
        operator = self.client.operator()
        change.made = time.monotonic_ns()
        self.board_rev = self.client.need("/playbooks/action", body, operator)["run"]["rev"]
        change.observed = time.monotonic_ns()
        return change

    # And after it.

    def wait_painted(self, changes: Iterable[Change], seconds: float = NEVER_S) -> bool:
        """Until each of these is right on the page. Never a failure here: `judge` says what a change became."""
        ours = list(changes)
        with contextlib.suppress(speed.SpeedError):
            return bool(until("painted", lambda: all(change.settled for change in ours), seconds))
        return False

    def let_settle(self, changes: Iterable[Change], seconds: float = NEVER_S) -> None:
        """Until each is painted and was watched for `STABLE_S` after it, then watch them no more."""
        ours = list(changes)
        self.wait_painted(ours, seconds)
        last = max((change.painted or 0 for change in ours), default=0)
        time.sleep(max(0.0, (last - time.monotonic_ns()) / 1e9 + STABLE_S + 0.1))
        self.observer.forget(ours)


# -- the timed changes ---------------------------------------------------------


def paced(count: int, every: float, make: Callable[[int], Change]) -> list[Change]:
    """`count` changes, one each `every` seconds from now. One that took longer is followed at once, never skipped."""
    start = time.monotonic()
    made = []
    for n in range(count):
        time.sleep(max(0.0, start + n * every - time.monotonic()))
        made.append(make(n))
    return made


def time_changes(field_: Field, count: int = CHANGES, merges_s: float | None = None) -> None:
    """`count` changes of every source at once, the merges at their own pace or spread over `merges_s`. The open pages made the
    bridge ask for the first time a moment ago (`Field.prepare` reads no worktree state), so its minute starts here."""
    until(
        "the bridge asked GitHub for the open pull requests",
        lambda: any(answer.asked == "open" for answer in field_.github.answers()),
        PR_NEVER_S,
    )
    # The restart took nothing away, and the one playbook more is the board of this case.
    wanted = {**field_.busy.counts, "playbooks": field_.busy.counts["playbooks"] + 1}
    until(
        f"the rack is as full as before its restart: {wanted}",
        lambda: speed_fixture.count_rack(field_.client, field_.busy.repository.main) == wanted,
    )
    raised: list[Change] = []

    def escalate(_n: int) -> Change:
        # The one before the last few is past its watch: painted within a poll, then watched for longer than one.
        while len(raised) > 4:
            old = raised.pop(0)
            field_.let_settle([old])
            field_.withdraw(old)
        raised.append(field_.escalate("foreground"))
        return raised[-1]

    makers: list[tuple[float, Callable[[int], Change]]] = [
        (PACE_S["agent"], lambda _n: field_.finish("foreground")),
        (merges_s / count if merges_s else PACE_S["pr"], lambda _n: field_.merge("foreground")),
        (PACE_S["plan"], lambda n: field_.edit_step(n, "foreground")),
        (PACE_S["decision"], escalate),
        (PACE_S["playbook"], lambda _n: field_.step_done("foreground")),
    ]
    with ThreadPoolExecutor(len(makers)) as pool:
        running = [pool.submit(paced, count, every, make) for every, make in makers]
        made = [change for each in running for change in each.result()]
    rest = [change for change in made if change.watched_until is None]
    field_.let_settle(rest, PR_NEVER_S)
    for change in raised:
        field_.withdraw(change)


# -- the faults ----------------------------------------------------------------


@contextlib.contextmanager
def held(field_: Field, path: str) -> Iterator[None]:
    """The page's next answer of `path` is kept from it while this lasts: it says what was so before."""
    observer, since = field_.observer, time.monotonic_ns()
    observer.tell("rack", "fault", {"hold": path})
    observer.event("held", since, path=path)
    try:
        yield
    finally:
        observer.tell("rack", "release")
    observer.event("released", since, path=path)


def hidden_pages(field_: Field) -> None:
    """Everything changes while nobody can see the pages, and then they come back."""
    observer, since = field_.observer, time.monotonic_ns()
    for page in ("rack", "board"):
        observer.tell(page, "hide", True)
    changes = [field_.finish("background"), field_.escalate("background"), field_.step_done("background")]
    changes.append(field_.edit_step(0, "background"))
    time.sleep(1.0)
    back = time.monotonic_ns()
    for page in ("rack", "board"):
        observer.tell(page, "hide", False)
        observer.event("visibility", since, page=page, hidden=True)
    field_.let_settle(changes)
    for change in changes:
        if change.painted is not None and change.painted >= back:
            field_.trial.observe("refocus", (change.painted - back) / MS)
    field_.withdraw(changes[1])


def burst(field_: Field) -> None:
    """Many turns end while one read of the rack is on its way with the answer of before."""
    with held(field_, "/snapshot"):
        changes = [field_.finish("burst") for _ in range(BURST)]
    field_.let_settle(changes)


def late_answer(field_: Field) -> None:
    """The answer of before arrives after a newer one was painted. Then once more on a route that no frame carries, where the news
    waits for the read after it."""
    worker = field_.busy.agents[f"{PREFIX}lead-s2"]
    for _attempt in range(2):  # on a machine that is busy the paint can take longer than an answer may be held
        with held(field_, "/snapshot"):
            turn = field_.finish("late")
            ends = time.monotonic() + HOLD_S
            while not turn.painted and time.monotonic() < ends:
                worker.work()  # another row's news brings the second look that the page waits for
                time.sleep(0.1)
        field_.let_settle([turn])
        if turn.painted is not None and turn.painted < field_.observer.events[-1]["at"]:
            field_.trial.count("late_after_paint")
            break
    else:
        raise ProbeError(f"no turn was painted within the {HOLD_S:g} s that the old answer was held")
    with held(field_, "/lead/state"):
        asked = field_.escalate("late")
        time.sleep(0.5)
    field_.let_settle([asked])
    field_.withdraw(asked)


def dropped_event(field_: Field) -> None:
    """The frames that hold one change never reach the page. Its poll has to bring it."""
    observer, since = field_.observer, time.monotonic_ns()
    row = next(field_.idle_rows)
    change = field_._watched("agent", row, f"claude-{field_._number()}", "dropped")
    observer.tell("rack", "fault", {"drop": change.marker})
    field_.end_turn(change, row)
    observer.event("dropped", since)
    field_.let_settle([change])
    observer.tell("rack", "fault", {"drop": ""})
    if change.way == "stream":
        raise ProbeError("a frame that was to be dropped reached the page")


def lost_stream(field_: Field) -> None:
    """The stream is broken and says nothing more, then it is back."""
    field_.observer.tell("rack", "fault", {"lost": True})
    change = field_.finish("lost")
    field_.let_settle([change])
    field_.observer.tell("rack", "fault", {"lost": False})
    if change.way == "stream":
        raise ProbeError("a stream that was to be lost reached the page")


def restarted(field_: Field) -> None:
    """The bridge restarts under the open pages, and the first things after it still arrive."""
    row = next(field_.idle_rows)
    field_.restart()
    field_.busy.agents[row].work()  # it is at work again as far as this bridge knows
    change = field_._watched("agent", row, f"claude-{field_._number()}", "restart")
    field_.end_turn(change, row)
    asked = field_.escalate("restart")
    field_.let_settle([change, asked])


def quiet_turns(field_: Field, count: int = QUIET) -> None:
    """Turns that end one at a time on a rack where nothing else happens (module docstring § WHAT ELSE IS GOING ON)."""
    field_.let_settle(paced(count, QUIET_PACE_S, lambda _n: field_.finish("quiet")))


def merges_by_index(field_: Field) -> list[Change]:
    """Merges that a fetch makes the whole list be read for. They are painted once that list is a minute old."""
    changes = [field_.merge("index") for _ in range(INDEX_MERGES)]
    main = field_.busy.repository.main
    speed_fixture.git_in(field_.busy.root, main, "fetch", "--quiet", "origin")
    return changes


# -- the plants ----------------------------------------------------------------


def planted(field_: Field) -> list[tuple[str, Change]]:
    """The three plants (module docstring § THREE PLANTS), each with the verdict it must get. None is in `Field.changes` for
    long: they are the probe's own and never the product's."""
    observer = field_.observer
    observer.tell("rack", "keep", "/plans")
    stale = field_.edit_step(1, "plant")
    field_.wait_painted([stale])
    since = time.monotonic_ns()
    observer.tell("rack", "fault", {"repeat": "/plans"})
    # A push of the same plan, so that the page reads: its timer rests while the bridge tells of every change.
    field_.sync_plan()
    observer.event("repeated", since, path="/plans")

    row, other = next(field_.idle_rows), next(field_.idle_rows)
    never = field_._watched("agent", row, f"claude-{field_._number()}", "plant")
    astray = field_._watched("agent", row, f"claude-{field_._number()}", "plant")
    field_.end_turn(astray, other)
    with contextlib.suppress(speed.SpeedError):
        until("the plants were seen", lambda: astray.elsewhere and len(stale.paints) > 1, NEVER_S)
    field_.sync_plan()
    field_.wait_painted([stale])  # that read mends it, and what comes after this trial's plants is not theirs
    observer.forget([stale, never, astray])
    plants = [(STALE, stale), (MISSING, never), (MISDIRECTED, astray)]
    field_.changes = [change for change in field_.changes if change.scenario != "plant"]
    return plants


# -- the trial -----------------------------------------------------------------


def told(change: Change, verdict: str, why: str) -> dict[str, Any]:
    """A change as the private file keeps it: its times in ms from when it was made."""
    zero = change.made or change.watched_until or 0
    times = {
        name: getattr(change, name) for name in ("observed", "asked", "sent", "painted", "settled", "elsewhere", "watched_until")
    }
    return {
        **{name: getattr(change, name) for name in ("token", "source", "key", "marker", "scenario", "way", "made")},
        **{name: None if at is None else round((at - zero) / MS, 3) for name, at in times.items()},
        "paints": [[round((at - zero) / MS, 3), ok] for at, ok in change.paints],
        "verdict": verdict,
        "why": why,
    }


def report(trial: Trial, field_: Field, plants: Sequence[tuple[str, Change]]) -> None:
    """Every change to its one verdict, and the verdicts to the trial (module docstring § WHOSE FAILURE)."""
    answers = field_.github.answers()
    lines = []
    judged = 0
    told_of: set[tuple[Any, ...]] = set()
    for change in field_.changes:
        way_in = None
        if change.source == "pr":
            found = found_by(field_.github.numbers[change.marker], answers)
            if found is not None:
                change.observed, way_in = found
                trial.count(f"pr_by_{way_in}")
        verdict, why = judge(change)
        judged += 1
        lines.append({**told(change, verdict, why), "found_by": way_in})
        timed = change.scenario == "foreground"
        missed = f"{change.scenario} {change.source}: {why}"
        if verdict in (MISSING, BROKEN):
            trial.miss(f"{change.source}_total", missed if verdict == MISSING else f"the probe failed: {missed}")
        if verdict == BROKEN:
            trial.count("probe_failures")
        elif verdict != FRESH:
            trial.count(f"product_{verdict}")
            trial.count("stale_recoveries", int(change.scenario in RECOVERIES))
        if verdict in (FRESH, STALE):
            spans = stages(change)
            if change.settled is None:
                trial.miss(f"{change.source}_settled", missed)
            # Module docstring § ONE ANSWER IS ONE OBSERVATION.
            for name, once in (
                ("render", (change.source, change.sent)),
                ("delivery", (change.source, change.sent, change.observed)),
            ):
                if once in told_of:
                    del spans[name]
                told_of.add(once)
            for name, took in spans.items() if timed else ():
                trial.observe(f"{change.source}_{name}", took)
            if change.scenario in ("index", "quiet"):
                trial.observe(f"{change.source}_{change.scenario}_total", spans["total"])
        trial.count("timed_changes" if timed or change.scenario in ("index", "quiet") else "fault_changes")
    trial.count("hints", len(field_.observer.hints))
    trial.count("hints_repeated", repeated(field_.observer.hints))
    trial.count("overlapping_reads", field_.observer.overlapping)
    trial.count("changes", len(field_.changes))
    trial.count("unaccounted", len(field_.changes) - judged + sum(c.watched_until is None for c in field_.changes))
    for wanted, change in plants:
        verdict, why = judge(change)
        lines.append({**told(change, verdict, why), "wanted": wanted})
        if wanted == STALE:
            trial.count("stale_planted")
            trial.count("stale_caught", int(verdict == wanted))
        trial.count("plants_missed", int(verdict != wanted))
    text = "".join(json.dumps(line) + "\n" for line in lines)
    trial.private_file("changes.jsonl").write_text(text, encoding="utf-8")


def check_phases(trial: Trial, field_: Field, tells: bool) -> None:
    """No source was timed at lucky moments, and each came by the way that the product has for it (module docstring § THE PHASE).
    After `report`, which knows when each merge was found."""
    asked = [answer.at for answer in field_.github.answers() if answer.asked == "open"]
    timed = {source: [c for c in field_.changes if c.source == source and c.scenario == "foreground"] for source in SOURCES}
    made = {source: sorted(c.made for c in changes if c.made is not None) for source, changes in timed.items()}
    for source, changes in timed.items():
        page, route = SHOWN_BY[source]
        reads = asked if source == "pr" else field_.observer.polls.get((page, route), [])
        hints = field_.observer.hinted.get((page, DOMAINS.get(source, "")), [])
        others = {other: times for other, times in made.items() if other != source}
        unused, uneven = misfits(source, changes, reads, hints, others, tells)
        if unused:
            trial.miss(f"{source}_total", unused)
        for why in uneven:
            trial.count("probe_failures")
            trial.miss(f"{source}_total", f"the probe failed: {why}")


def run_freshness(trial: Trial) -> None:
    observer = Observer(trial.busy.client.origin, trial.private_file("pages.jsonl"))
    try:
        observer.ready()
        trial.condition("browser", observer.version)
        trial.condition("background", "told by the probe: a headless page is never hidden")
        field_ = Field(trial, observer)
        field_.prepare()
        observer.open(field_.board)
        tells = "changes" in field_.client.need("/snapshot")
        began, spent = time.monotonic(), sum(observer.tell(page, "spent") for page in ("rack", "board"))
        time_changes(field_)
        used = sum(observer.tell(page, "spent") for page in ("rack", "board")) - spent
        trial.observe("recorder", used / (time.monotonic() - began))

        by_index = merges_by_index(field_)
        quiet_turns(field_)
        for fault in (hidden_pages, burst, late_answer, dropped_event, lost_stream):
            fault(field_)
        plants = planted(field_)
        field_.let_settle(by_index, PR_NEVER_S)
        for error in observer.clock_errors():
            trial.observe("clock_error", error)
            if error > CLOCK_ERROR_MAX_MS:
                trial.count("probe_failures")
                trial.miss("clock_error", f"the probe failed: a page's clock is off by {error:.1f} ms")
        restarted(field_)
        for name, value in observer.cost().items():
            trial.observe(name, value)
        for counter in (*COUNTERS, *MUST_BE_ZERO):
            trial.count(counter, 0)  # only now: a trial that ended before this never said that nothing went wrong
        report(trial, field_, plants)
        check_phases(trial, field_, tells)
        for problem in observer.problems:
            trial.count("probe_failures")
            trial.miss("recorder", f"the probe failed: {problem}")
    finally:
        observer.close()


def headline(block: Block) -> str:
    """What the block proves, in the words of its brief, and after `SHORT` everything it does not. A source counts when every run
    timed it often enough for a tail. A counter that a run never reported is `?`, never 0."""
    timed = [
        source
        for source in SOURCES
        if block.trials and all(len(trial.samples.get(f"{source}_total") or []) >= P95_SAMPLES_MIN for trial in block.trials)
    ]

    def total(name: str) -> str:
        values = [trial.counters.get(name) for trial in block.trials]
        return "?" if not values or any(value is None for value in values) else f"{sum(value or 0 for value in values):g}"

    unaccounted, caught, planted_ = total("unaccounted"), total("stale_caught"), total("stale_planted")
    stale = total("stale_recoveries")
    whole = sum(trial.whole for trial in block.trials)
    short = [f"{source} is not timed in every run" for source in SOURCES if source not in timed]
    if whole < len(block.trials) or not block.trials:
        short.append(f"{whole} of {len(block.trials)} runs are whole")
    if unaccounted != "0":
        short.append("not every change has a verdict")
    if caught != planted_ or caught in ("?", "0"):
        short.append("not every planted stale result was detected")
    said = (
        f"  {len(timed)} sources over {len(block.trials)} runs, {total('changes')} changes, {unaccounted} unaccounted trials, "
        f"{caught} of {planted_} planted stale results detected, {stale} stale recoveries"
    )
    return said + (f". SHORT: {'; '.join(short)}" if short else "")


STAGES = {
    "discovery": "until the bridge has it",
    "delivery": "from there until the page was sent it",
    "render": "from there until its own row shows it",
    "total": "until its own row shows it",
    "settled": "until its own row shows it for good",
}
COUNTERS = (
    "changes",
    "timed_changes",
    "fault_changes",
    "late_after_paint",
    "pr_by_watch",
    "pr_by_index",
    "product_stale",
    "product_misdirected",
    "product_missing",
    "stale_planted",
    "stale_caught",
    "stale_recoveries",
    "hints",
    "hints_repeated",
    "overlapping_reads",
)
MUST_BE_ZERO = ("unaccounted", "probe_failures", "plants_missed")

CASE = Case(
    name="freshness",
    run=run_freshness,
    metrics=(
        *(Metric(f"{source}_{stage}", f"{source}: {what}") for source in SOURCES for stage, what in STAGES.items()),
        Metric("agent_quiet_total", "agent: until its row shows it, when nothing else happens on the rack"),
        Metric("pr_index_total", "pr: until its row shows it, when a fetch makes the bridge ask", primary=False),
        Metric("refocus", "a page that comes back, until it shows what changed meanwhile", primary=False),
        Metric("clock_error", "how far off a page's time can be"),
        Metric("recorder", "the recorder's own time on both pages, in each second", "ms/s"),
        Metric("observer_cpu", "the browser and its driver", "s", primary=False),
        Metric("observer_rss", "the browser and its driver", "MB", primary=False),
        Metric("observer_processes", "the browser and its driver", "processes", primary=False),
    ),
    counters=COUNTERS,
    must_be_zero=MUST_BE_ZERO,
    files=(f"ui/{OBSERVER}", "ui/package-lock.json"),
    headline=headline,
)
