"""scripts/speed_freshness.py: what a change's verdict is, which clock its times are on, and which failure is whose. No rack and
no browser is started: `speed.py --case freshness` is the run that has both."""

from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import speed_cases
import speed_freshness
from speed_cases import Trial, TrialResult
from speed_freshness import BROKEN, CASE, FRESH, MISDIRECTED, MISSING, MS, SOURCES, STALE, Answer, Change, Clock, judge

SECOND = 1_000_000_000
START = 5 * SECOND


def change(source: str = "agent", scenario: str = "foreground", **more) -> Change:
    """A change that went well: made, observed 10 ms on, sent at 30 ms, painted at 40 ms and watched for ten seconds."""
    good = {
        "made": START,
        "observed": START + 10 * MS,
        "sent": START + 30 * MS,
        "way": "stream",
        "paints": [(START + 40 * MS, True)],
        "watched_until": START + 10 * SECOND,
    }
    return Change("fz-000", source, "row", "marker", scenario, **{**good, **more})


# -- the verdict ---------------------------------------------------------------


def test_a_change_that_came_and_stayed_is_fresh_and_its_times_add_up() -> None:
    good = change()
    assert judge(good) == (FRESH, "")
    assert speed_freshness.stages(good) == {"discovery": 10, "delivery": 20, "render": 10, "total": 40, "settled": 40}


@pytest.mark.parametrize("sent", [None, START + 30 * MS])
def test_a_change_that_never_arrives_is_missing_also_when_the_page_was_sent_it(sent) -> None:
    """An answer of 200, or a matching event, is not a painted row."""
    verdict, why = judge(change(sent=sent, paints=[]))
    assert verdict == MISSING
    assert ("though the page was sent it" in why) == (sent is not None)


def test_an_older_answer_drawn_over_a_newer_one_is_stale_also_after_it_was_mended() -> None:
    first, lost, again = START + 40 * MS, START + 900 * MS, START + 3 * SECOND
    mended = change(paints=[(first, True), (lost, False), (again, True)])
    assert judge(mended)[0] == STALE
    assert speed_freshness.stages(mended)["settled"] == 3000
    assert speed_freshness.stages(mended)["total"] == 40
    stayed = change(paints=[(first, True), (lost, False)])
    assert judge(stayed) == (STALE, "something older was drawn over it, and stayed")
    assert "settled" not in speed_freshness.stages(stayed)


def test_a_marker_on_another_row_is_misdirected_whether_or_not_its_own_row_shows_it() -> None:
    assert judge(change(elsewhere=START + 40 * MS))[0] == MISDIRECTED
    assert judge(change(elsewhere=START + 40 * MS, paints=[]))[0] == MISDIRECTED


@pytest.mark.parametrize(
    ("source", "verdict"), [("pr", MISDIRECTED), ("playbook", MISDIRECTED), ("agent", BROKEN), ("plan", BROKEN)]
)
def test_a_row_that_shows_a_change_before_it_was_made(source, verdict) -> None:
    """A place that turned early shows another place's change. A text nobody had written yet can only be a wrong clock."""
    assert judge(change(source, paints=[(START - 20 * MS, True)], sent=START - 25 * MS))[0] == verdict


@pytest.mark.parametrize(
    "broken",
    [
        {"sent": None},
        {"sent": START + 60 * MS},
        {"sent": START - 20 * MS},
        {"watched_until": None},
        {"watched_until": START + SECOND},
    ],
)
def test_marks_that_contradict_each_other_are_the_probes_failure(broken) -> None:
    assert judge(change(**broken))[0] == BROKEN


def test_two_moments_closer_than_the_clocks_can_tell_are_in_order_and_never_below_zero() -> None:
    close = change(observed=START + 31 * MS, sent=START + 30 * MS, paints=[(START + 28 * MS, True)])
    assert judge(close) == (FRESH, "")
    assert speed_freshness.stages(close) == {"discovery": 30, "delivery": 0, "render": 0, "total": 28, "settled": 28}


# -- the clock and the phase -----------------------------------------------------


def test_the_shortest_round_trip_sets_a_pages_clock() -> None:
    """The page's clock reads 0 at START. Slow trips are asymmetric, which is what makes them wrong."""
    trips = [
        (START + 0, 9.0, START + 10 * MS),
        (START + 20 * MS, 20.5, START + 21 * MS),
        (START + 30 * MS, 31.0, START + 38 * MS),
    ]
    clock = speed_freshness.clock_from(trips)
    assert clock == Clock(offset_ns=START, error_ns=MS / 2)
    assert clock.at(40.25) == START + round(40.25 * MS)


def test_a_clocks_error_is_its_worst_reading_and_the_drift_between_them() -> None:
    assert speed_freshness.clock_error_ms(Clock(0, MS), Clock(-3 * MS, 2 * MS)) == 5


def test_a_phase_is_between_two_polls_or_unknown() -> None:
    polls = [1 * SECOND, 2 * SECOND, 2 * SECOND + 50 * MS, 3 * SECOND]
    assert speed_freshness.phase_of(SECOND * 3 // 2, polls) == 0.5
    assert speed_freshness.phase_of(2 * SECOND, polls) == 0
    assert speed_freshness.phase_of(2 * SECOND + 750 * MS, polls) == 0.75  # the board's two requests at once are one read
    assert speed_freshness.phase_of(SECOND - 1, polls) is None
    assert speed_freshness.phase_of(3 * SECOND, polls) is None
    assert speed_freshness.quarters([0.1, 0.3, None, 0.31, 0.99]) == {0, 1, 3}


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("interval", speed_freshness.BEATS_S)
def test_the_pace_of_a_source_reaches_every_quarter_of_each_beat_from_any_start(source, interval) -> None:
    rng, pace = random.Random(4), speed_freshness.PACE_S[source]
    for _ in range(50):
        start = rng.random() * interval
        phases = [((start + n * pace) % interval) / interval for n in range(speed_freshness.CHANGES)]
        assert speed_freshness.quarters(phases) == {0, 1, 2, 3}
    assert len(set(speed_freshness.PACE_S.values())) == len(speed_freshness.PACE_S)


def test_the_merges_take_a_whole_minute_of_the_watch() -> None:
    assert speed_freshness.CHANGES * speed_freshness.PACE_S["pr"] >= speed_freshness.PR_WATCH_S


# -- whether a source was timed at lucky moments -----------------------------------


POLL = 4 * SECOND
READS = [START + n * POLL for n in range(30)]


def series(source: str = "decision", pace: float | None = None, first: float = 0.7, count: int = 24) -> list[int]:
    """When a source is changed at a steady pace, its own unless another is given."""
    step = speed_freshness.PACE_S[source] if pace is None else pace
    return [START + round((first + n * step) * SECOND) for n in range(count)]


def others_of(source: str = "decision") -> dict[str, list[int]]:
    return {other: series(other, first=0.4 + n / 10) for n, other in enumerate(SOURCES) if other != source}


def polled(made: int, source: str = "decision") -> Change:
    """The first timed read after it brought this change."""
    asked = next(read for read in READS if read > made)
    return change(source, made=made, observed=made + 5 * MS, asked=asked, sent=asked + 20 * MS, way="poll")


def hinted(made: int, source: str = "decision") -> tuple[Change, int]:
    """Its hint was heard 15 ms after it was made, and began the read that brought it."""
    hint = made + 15 * MS
    return change(source, made=made, observed=made + 10 * MS, asked=hint + MS, sent=hint + 20 * MS, way="poll"), hint


def judged(
    changes: list[Change], hints: list[int], *, tells: bool, source: str = "decision", others=None
) -> tuple[str, list[str]]:
    """What the rule says of these, on a page that also reads every four seconds."""
    reads = sorted([*READS, *(one.asked for one in changes if one.asked is not None)])
    return speed_freshness.misfits(source, changes, reads, hints, others_of(source) if others is None else others, tells)


def test_polled_changes_that_fall_everywhere_between_two_reads_are_fit_on_a_bridge_that_never_tells() -> None:
    assert judged([polled(made) for made in series()], [], tells=False) == ("", [])


def test_polled_changes_that_all_fell_just_before_a_read_are_the_probes_failure() -> None:
    unused, uneven = judged([polled(made) for made in series(pace=4.0, first=3.8)], [], tells=False)
    assert unused == "" and uneven == ["its changes fell in 1 of the 4 quarters between two reads"]


@pytest.mark.parametrize("tells", [False, True])
def test_hinted_changes_are_fit_though_each_falls_just_before_its_own_read(tells) -> None:
    changes, hints = map(list, zip(*map(hinted, series()), strict=True))
    phases = [speed_freshness.phase_of(one.made, [read for one in changes for read in (one.asked,)]) for one in changes]
    assert len(speed_freshness.quarters(phases)) == 1  # which the rule of before took for luck
    assert judged(changes, hints, tells=tells) == ("", [])


@pytest.mark.parametrize("tells", [False, True])
def test_pushed_changes_are_fit_with_no_hint(tells) -> None:
    assert judged([change(made=made, way="stream") for made in series("agent")], [], tells=tells, source="agent") == ("", [])


@pytest.mark.parametrize("source", ["agent", "plan", "decision", "playbook", "pr"])
def test_a_telling_that_stopped_fails_its_source_however_well_its_polls_are_spread(source) -> None:
    """The page finds everything by itself, which is right on an older bridge and a silent loss on one that tells."""
    changes = [polled(made, source) for made in series(source)]
    assert judged(changes, [], tells=False, source=source) == ("", [])
    unused, uneven = judged(changes, [], tells=True, source=source)
    assert unused.startswith("0 of 24 changes were brought by a ") and uneven == []


def test_a_hint_that_the_page_does_not_act_on_is_no_way_in() -> None:
    made = series()
    unused, _ = judged([polled(at) for at in made], [at + 15 * MS for at in made], tells=True)
    assert "of 24 changes were brought by a hint of 'lead'" in unused


def test_a_few_changes_that_the_pages_own_read_brought_first_are_no_loss_and_a_third_of_them_is() -> None:
    def mixed(every: int) -> tuple[str, list[str]]:
        made = series()
        first = made[1::every]
        pairs = [hinted(at) for at in made if at not in first]
        return judged([*(polled(at) for at in first), *(one for one, _ in pairs)], [at for _, at in pairs], tells=True)

    assert mixed(6) == ("", [])  # 4 of them
    assert mixed(3)[0].startswith("16 of 24 changes")


def test_a_mix_on_an_older_bridge_is_judged_by_each_way_in() -> None:
    """The polled half has to be spread by itself: the told one says nothing of the poll."""
    pairs = [hinted(made) for made in series()]
    hints = [at for _, at in pairs]
    told = [one for one, _ in pairs]
    spread = [polled(made) for made in series(first=1.9, count=14)]
    late = [polled(made) for made in series(pace=4.0, first=3.8, count=14)]
    assert judged([*told, *spread], hints, tells=False) == ("", [])
    assert judged([*told, *late], hints, tells=False) == ("", ["its changes fell in 1 of the 4 quarters between two reads"])
    few = judged([*told, *spread[:10]], hints, tells=False)
    assert few[0] == "" and few[1][0].endswith("of its changes fell between two reads, which are too few to tell")


def test_too_few_changes_to_tell_are_a_failure_and_never_a_pass() -> None:
    changes, hints = map(list, zip(*map(hinted, series(count=11)), strict=True))
    assert judged(changes, hints, tells=True) == ("", ["11 of its changes came, which are too few to tell where they fall"])
    assert judged([], [], tells=False)[1] and judged([change(sent=None)] * 24, [], tells=False)[1]


def test_told_changes_in_step_with_a_beat_or_with_another_source_are_the_probes_failure() -> None:
    changes, hints = map(list, zip(*map(hinted, series(pace=2.5)), strict=True))
    assert "its told changes fell in 2 of the 4 quarters of a beat of 5 s" in judged(changes, hints, tells=True)[1]
    changes, hints = map(list, zip(*map(hinted, series()), strict=True))
    beside = {**others_of(), "agent": [at - 30 * MS for at in series(count=25)]}
    assert judged(changes, hints, tells=True, others=beside) == (
        "",
        ["its changes fell in 1 of the 4 quarters between two changes of agent"],
    )


@pytest.mark.parametrize(
    ("asked", "hint", "told"),
    [
        (30, 20, True),
        (20, 30, False),  # it was on its way before the hint
        (30, -20, False),  # the hint of an earlier change
        (30, -3, True),  # closer than the two clocks can tell
        (290, 20, False),  # too late to be the hint's
        (None, 20, False),
    ],
)
def test_a_read_is_a_hints_work_only_right_after_a_hint_that_came_after_the_change(asked, hint, told) -> None:
    one = change(way="poll", asked=None if asked is None else START + asked * MS)
    assert speed_freshness.was_told(one, [START + hint * MS]) is told


def test_a_merge_is_told_by_a_hint_after_github_answered_and_its_time_is_still_an_intervals() -> None:
    late = change("pr", way="poll", observed=START + SECOND, asked=START + SECOND + 30 * MS)
    assert not speed_freshness.was_told(late, [START + 900 * MS])
    assert speed_freshness.was_told(late, [START + SECOND + 20 * MS])

    def merges(made: list[int]) -> tuple[str, list[str]]:
        looks = [START + n * 10 * SECOND for n in range(14)]
        found = [next(at for at in looks if at > one) for one in made]
        changes = [
            change("pr", way="poll", made=one, observed=at, asked=at + 9 * MS, sent=at + 20 * MS)
            for one, at in zip(made, found, strict=True)
        ]
        return speed_freshness.misfits("pr", changes, looks, [at + 5 * MS for at in looks], {}, True)

    assert merges(series("pr")) == ("", [])
    assert merges(series(pace=10.0, first=9.0, count=12)) == (
        "",
        ["its changes fell in 1 of the 4 quarters between two answers of GitHub"],
    )


# -- GitHub's answers -------------------------------------------------------------


def test_a_merge_is_found_by_the_open_list_or_by_the_whole_one() -> None:
    before = Answer(1, "all", {"401": "OPEN", "402": "OPEN"})
    still = Answer(2, "open", {"401": "OPEN", "402": "OPEN"})
    gone = Answer(3, "open", {"402": "OPEN"})
    whole = Answer(4, "all", {"401": "MERGED", "402": "OPEN"})
    assert speed_freshness.found_by(401, [before, still, gone, whole]) == (4, "watch")
    assert speed_freshness.found_by(401, [before, still, whole]) == (4, "index")
    assert speed_freshness.found_by(401, [whole]) == (4, "index")
    assert speed_freshness.found_by(402, [before, still, gone, whole]) is None


def test_the_open_list_that_missed_another_pull_request_did_not_find_this_one() -> None:
    """Both were merged when the whole list was read, and only 401's leaving made the bridge read it."""
    answers = [Answer(3, "open", {"402": "OPEN"}), Answer(4, "all", {"401": "MERGED", "402": "MERGED"})]
    assert speed_freshness.found_by(402, answers) == (4, "index")


def test_github_holds_one_open_pull_request_a_branch_and_a_merge_is_written_whole(tmp_path) -> None:
    github = speed_freshness.GitHub(tmp_path, {"b": "2" * 40, "a": "1" * 40})
    assert github.answers() == []
    github.merge("a")
    rows = {row["headRefName"]: row for row in json.loads((tmp_path / "index.json").read_text())}
    assert {name: row["state"] for name, row in rows.items()} == {"a": "MERGED", "b": "OPEN"}
    assert rows["a"]["mergedAt"] and rows["b"]["mergedAt"] is None
    assert len({row["number"] for row in rows.values()}) == 2
    assert [path.name for path in tmp_path.iterdir()] == ["index.json"]


def test_an_answer_that_is_still_being_written_is_not_read(tmp_path) -> None:
    line = json.dumps({"asked": "open", "states": {"401": "OPEN"}, "monotonic_ns": 7}) + "\n"
    (tmp_path / "log").write_text(line + line[:20])
    assert speed_freshness.read_answers(tmp_path / "log") == [Answer(7, "open", {"401": "OPEN"})]


# -- what the page says -----------------------------------------------------------


def observer(**more) -> speed_freshness.Observer:
    made = object.__new__(speed_freshness.Observer)  # no process: only how its lines are filed
    known = {"changes": {}, "clocks": {("rack", 1.0): Clock(START, 0)}, "events": [], "polls": {}, "problems": []}
    known |= {"hints": [], "hinted": {}, "overlapping": 0}
    made.__dict__.update({**known, **more})
    return made


def test_a_pages_lines_are_filed_under_their_change_on_the_one_clock() -> None:
    one = Change("fz-001", "agent", "row", "marker", "foreground")
    seen = observer(changes={"fz-001": one})
    for said in (
        {"kind": "poll", "path": "/snapshot", "at": 1.0, "during": 1},
        {"kind": "sent", "token": "fz-001", "at": 2.0, "way": "poll", "began": 1.0},
        {"kind": "paint", "token": "fz-001", "at": 3.0, "ok": True},
        {"kind": "held", "path": "/snapshot", "at": 4.0},
        {"kind": "elsewhere", "token": "fz-001", "at": 5.0},
    ):
        seen._file({"page": "rack", "doc": 1.0, **said})
    assert seen.polls == {("rack", "/snapshot"): [START + MS]}
    assert (one.sent, one.way, one.paints, one.elsewhere) == (START + 2 * MS, "poll", [(START + 3 * MS, True)], START + 5 * MS)
    assert one.asked == START + MS
    assert [event["kind"] for event in seen.events] == ["held"]
    assert seen.problems == []
    assert seen.overlapping == 0  # the rack's own poll is not one of `ONE_READER`


def test_a_hint_is_counted_and_one_that_told_nothing_new_is_too() -> None:
    seen = observer()
    first, second = "0123456789abcdef", "fedcba9876543210"
    for page, epoch, domain, rev in (
        ("rack", first, "plans", 1),
        ("board", first, "plans", 1),  # another page hears the same one
        ("rack", first, "lead", 1),
        ("rack", first, "plans", 3),
        ("rack", first, "plans", 2),
        ("rack", first, "plans", 3),
        ("rack", second, "plans", 1),  # another life of the bridge
    ):
        seen._file({"page": page, "doc": 9.0, "kind": "hint", "at": 1.0, "domain": domain, "epoch": epoch, "rev": rev})
    assert (len(seen.hints), speed_freshness.repeated(seen.hints), seen.problems) == (7, 2, [])
    assert seen.hinted == {}  # this page's clock is not tied yet
    seen._file({"page": "rack", "doc": 1.0, "kind": "hint", "at": 2.0, "domain": "lead", "epoch": second, "rev": 1})
    assert seen.hinted == {("rack", "lead"): [START + 2 * MS]}


def test_two_reads_of_a_hinted_route_at_a_time_are_counted_also_before_the_clock_is_tied() -> None:
    seen = observer()
    for doc, path, during in ((9.0, "/plans", 1), (1.0, "/plans", 0), (1.0, "/lead/state", 2), (1.0, "/playbooks", 1)):
        seen._file({"page": "rack", "doc": doc, "kind": "poll", "path": path, "at": 1.0, "during": during})
    assert seen.overlapping == 2


def test_a_plans_own_stamp_is_when_the_bridge_had_it() -> None:
    one = Change("fz-001", "plan", "1.1", "marker", "foreground")
    now = time.monotonic_ns()
    said = {"page": "rack", "doc": 1.0, "kind": "sent", "token": "fz-001", "at": 2.0, "way": "poll", "synced_at": time.time() - 2}
    observer(changes={"fz-001": one})._file(said)
    assert one.observed is not None
    assert abs(now - 2 * SECOND - one.observed) < SECOND / 2


def test_a_page_that_was_loaded_again_is_a_problem_and_not_a_time() -> None:
    one = Change("fz-001", "agent", "row", "marker", "foreground")
    seen = observer(changes={"fz-001": one})
    seen._file({"page": "rack", "doc": 2.0, "kind": "poll", "path": "/snapshot", "at": 1.0})
    assert seen.problems == []
    seen._file({"page": "rack", "doc": 2.0, "kind": "paint", "token": "fz-001", "at": 1.0, "ok": True})
    assert len(seen.problems) == 1 and one.paints == []


def test_ps_times_are_seconds() -> None:
    assert speed_freshness.cpu_seconds("1:02.50") == 62.5
    assert speed_freshness.cpu_seconds("1:00:01.00") == 3601
    assert speed_freshness.cpu_seconds("2-00:00:01.00") == 172_801


# -- the trial's report ------------------------------------------------------------


def reported(tmp_path: Path, changes: list[Change], plants: list[tuple[str, Change]]) -> Trial:
    trial = Trial(CASE, 1, None, tmp_path)  # type: ignore[arg-type]
    for counter in (*CASE.counters, *CASE.must_be_zero):
        trial.count(counter, 0)
    for name in ("clock_error", "recorder"):
        trial.observe(name, 1)
    github = SimpleNamespace(
        answers=lambda: [Answer(START, "open", {}), Answer(START + 20 * MS, "all", {"401": "MERGED"})], numbers={"marker": 401}
    )
    seen = SimpleNamespace(hints=[], overlapping=0)
    speed_freshness.report(trial, SimpleNamespace(changes=changes, github=github, observer=seen), plants)  # type: ignore[arg-type]
    return trial


def all_sources() -> list[Change]:
    """One good change of each source, and the one more that a whole trial needs."""
    return [*(change(source, sent=START + (30 + n) * MS) for n, source in enumerate(SOURCES)), change("agent", "quiet")]


def good_plants() -> list[tuple[str, Change]]:
    paints = [(START + 40 * MS, True), (START + SECOND, False), (START + 2 * SECOND, True)]
    return [
        (STALE, change("plan", "plant", paints=paints)),
        (MISSING, change("agent", "plant", made=None, observed=None, sent=None, paints=[])),
        (MISDIRECTED, change("agent", "plant", sent=None, paints=[], elsewhere=START + 40 * MS)),
    ]


def test_a_whole_trial_times_every_source_and_catches_its_plants(tmp_path) -> None:
    trial = reported(tmp_path, all_sources(), good_plants())
    assert trial.problems() == []
    assert (trial.counters["changes"], trial.counters["timed_changes"], trial.counters["fault_changes"]) == (6, 6, 0)
    assert trial.counters["pr_by_watch"] == 1
    assert (trial.counters["stale_planted"], trial.counters["stale_caught"]) == (1, 1)
    assert trial.samples["pr_discovery"] == [20] and trial.samples["pr_delivery"] == [11]
    kept = [json.loads(line) for line in (tmp_path / "run-1-changes.jsonl").read_text().splitlines()]
    assert len(kept) == 9 and kept[0]["painted"] == 40


def test_merges_that_came_in_one_answer_are_one_delivery_and_a_discovery_each(tmp_path) -> None:
    merges = [change("pr", made=START - n * SECOND) for n in range(3)]
    others = [one for one in all_sources() if one.source != "pr"]
    trial = reported(tmp_path, [*merges, *others], good_plants())
    assert trial.problems() == []
    assert trial.samples["pr_discovery"] == [20, 1020, 2020] and trial.samples["pr_total"] == [40, 1040, 2040]
    # The page was sent all three at once. Merges that the bridge also learned at once waited for that together.
    assert trial.samples["pr_delivery"] == [10] and trial.samples["pr_render"] == [10]


def test_two_changes_that_waited_for_one_poll_have_a_wait_each_and_one_frame(tmp_path) -> None:
    waited = [change("plan", observed=START + n * MS) for n in (5, 10)]
    trial = reported(tmp_path, [*waited, *(one for one in all_sources() if one.source != "plan")], good_plants())
    assert trial.samples["plan_delivery"] == [25, 20] and trial.samples["plan_render"] == [10]


@pytest.mark.parametrize("scenario", ["foreground", "burst", "lost", "restart"])
def test_an_update_that_never_arrives_fails_the_trial_by_name(tmp_path, scenario) -> None:
    changes = all_sources() + [change("decision", scenario, sent=None, paints=[])]
    trial = reported(tmp_path, changes, good_plants())
    assert trial.problems() == [f"decision_total: 1 missed, first: {scenario} decision: never painted"]
    assert trial.counters["product_missing"] == 1
    assert trial.counters["probe_failures"] == 0


def test_a_stale_row_is_the_products_and_is_counted_and_a_broken_mark_is_the_probes_and_fails(tmp_path) -> None:
    flash = change("agent", "late", paints=[(START + 40 * MS, True), (START + SECOND, False), (START + 2 * SECOND, True)])
    whole = all_sources()
    trial = reported(tmp_path, [*whole, flash], good_plants())
    assert trial.problems() == []
    assert (trial.counters["product_stale"], trial.counters["fault_changes"]) == (1, 1)
    trial = reported(tmp_path, [*whole, change("agent", "late", sent=None)], good_plants())
    assert trial.counters["probe_failures"] == 1
    assert any("the probe failed" in problem for problem in trial.problems())


def test_a_page_that_is_wrong_after_a_fault_it_should_recover_from_is_a_stale_recovery(tmp_path) -> None:
    flash = [(START + 40 * MS, True), (START + SECOND, False), (START + 2 * SECOND, True)]
    wrong = [change("plan", scenario, paints=flash) for scenario in (*speed_freshness.RECOVERIES, "foreground", "late")]
    trial = reported(tmp_path, [*all_sources(), *wrong], good_plants())
    assert (trial.counters["product_stale"], trial.counters["stale_recoveries"]) == (6, 4)
    never = change("decision", "restart", sent=None, paints=[])
    assert reported(tmp_path, [*all_sources(), never], good_plants()).counters["stale_recoveries"] == 1


@pytest.mark.parametrize("missed", [0, 1, 2])
def test_a_plant_that_is_not_caught_fails_the_trial(tmp_path, missed) -> None:
    plants = good_plants()
    plants[missed] = (plants[missed][0], change("agent", "plant"))
    trial = reported(tmp_path, all_sources(), plants)
    assert trial.problems() == ["plants_missed must be 0 and is 1"]


def test_a_change_that_nobody_stopped_watching_is_unaccounted(tmp_path) -> None:
    trial = reported(tmp_path, [*all_sources(), change(watched_until=None)], good_plants())
    assert trial.counters["unaccounted"] == 1


def test_the_check_reads_each_source_where_it_is_recorded_and_says_whose_failure_it_is(tmp_path) -> None:
    def checked(changes: list[Change], tells: bool) -> Trial:
        trial = Trial(CASE, 1, None, tmp_path)  # type: ignore[arg-type]
        github = SimpleNamespace(answers=lambda: [Answer(at, "open", {}) for at in READS])
        seen = SimpleNamespace(polls=dict.fromkeys(speed_freshness.SHOWN_BY.values(), READS), hinted=heard)
        field = SimpleNamespace(github=github, observer=seen, changes=changes)
        speed_freshness.check_phases(trial, field, tells)  # type: ignore[arg-type]
        return trial

    def missed(trial: Trial) -> list[str]:
        return [name for name, whys in trial.misses.items() if whys]

    heard: dict[tuple[str, str], list[int]] = {}
    spread = [polled(made, source) for source in SOURCES for made in series(source)]
    assert missed(checked(spread, tells=False)) == []
    lost = checked(spread, tells=True)
    assert missed(lost) == [f"{source}_total" for source in SOURCES]
    assert not lost.counters["probe_failures"]  # the product's

    bunched = [one for one in spread if one.source != "plan"] + [polled(at, "plan") for at in series(pace=4.0, first=3.8)]
    trial = checked(bunched, tells=False)
    assert missed(trial) == ["plan_total"] and trial.counters["probe_failures"] == 1
    assert trial.misses["plan_total"][0].startswith("the probe failed: ")

    told = [hinted(made, source) for source in ("plan", "decision", "playbook") for made in series(source)]
    for one, at in told:
        heard.setdefault((speed_freshness.SHOWN_BY[one.source][0], speed_freshness.DOMAINS[one.source]), []).append(at)
    pushed = [change(made=made, way="stream") for made in series("agent")]
    trial = checked([*pushed, *(one for one, _ in told), *(one for one in spread if one.source == "pr")], tells=True)
    assert missed(trial) == ["pr_total"]


# -- the case ----------------------------------------------------------------------


def test_the_case_is_registered_and_asks_for_a_tail_of_every_source() -> None:
    assert speed_cases.load_case("freshness") is CASE
    assert speed_freshness.CHANGES >= speed_cases.P95_SAMPLES_MIN
    assert all((speed_cases.ROOT / name).is_file() for name in CASE.files)
    assert set(CASE.must_be_zero) == {"unaccounted", "probe_failures", "plants_missed"}


def told_block(runs: int = 2) -> speed_cases.Block:
    """A block in which everything went well."""
    samples = {f"{source}_total": [1.0] * speed_cases.P95_SAMPLES_MIN for source in SOURCES}
    counters = {"changes": 9.0, "unaccounted": 0.0, "stale_planted": 1.0, "stale_caught": 1.0, "stale_recoveries": 0.0}
    block = speed_cases.new_block(CASE, "macos-arm64-12c", "a" * 40, "p", {})
    for n in range(1, runs + 1):
        block.trials.append(TrialResult(run=n, owned=True, foreign_writes=0, samples=dict(samples), counters=dict(counters)))
    return block


def test_the_headline_is_the_briefs_sentence_and_the_same_from_a_block_that_was_stored() -> None:
    block = told_block()
    said = "  5 sources over 2 runs, 18 changes, 0 unaccounted trials, 2 of 2 planted stale results detected"
    said += ", 0 stale recoveries"
    assert speed_freshness.headline(block) == said
    assert speed_cases.block_lines(block, CASE.headline)[1] == said
    assert speed_freshness.headline(speed_cases.Block.from_json(block.to_json())) == said


@pytest.mark.parametrize(
    ("spoil", "said"),
    [
        (lambda trial: trial.samples.update(pr_total=[]), "4 sources over 2 runs"),
        (lambda trial: trial.samples.update(pr_total=[1.0] * 19), "SHORT: pr is not timed in every run"),
        (lambda trial: trial.counters.update(stale_recoveries=1.0), "detected, 1 stale recoveries"),
        (lambda trial: trial.counters.update(stale_recoveries=None), "detected, ? stale recoveries"),
        (lambda trial: setattr(trial, "failure", "it broke"), "SHORT: 1 of 2 runs are whole"),
        (lambda trial: trial.counters.update(unaccounted=1.0), "1 unaccounted trials"),
        (lambda trial: trial.counters.update(unaccounted=None), "? unaccounted trials"),
        (lambda trial: trial.counters.update(unaccounted=None), "SHORT: not every change has a verdict"),
        (
            lambda trial: trial.counters.update(stale_caught=0.0),
            "1 of 2 planted stale results detected, 0 stale recoveries. SHORT: not every planted",
        ),
        (
            lambda trial: trial.counters.update(stale_caught=None),
            "? of 2 planted stale results detected, 0 stale recoveries. SHORT: not every planted",
        ),
    ],
)
def test_the_headline_says_a_shortfall_as_plainly(spoil, said) -> None:
    block = told_block()
    spoil(block.trials[1])
    assert said in speed_freshness.headline(block)
    assert speed_freshness.headline(speed_cases.Block.from_json(block.to_json())) == speed_freshness.headline(block)


def test_the_headline_of_runs_that_never_measured_claims_nothing() -> None:
    block = told_block(0)
    block.trials = [TrialResult(run=1, failure="no browser", counters=dict.fromkeys((*CASE.counters, *CASE.must_be_zero)))]
    said = speed_freshness.headline(block)
    assert (
        "0 sources over 1 runs, ? changes, ? unaccounted trials, ? of ? planted stale results detected, ? stale recoveries. SHORT:"
        in said
    )
    assert "0 of 1 runs are whole" in said


def test_a_board_of_the_operators_own_steps_starts_no_session() -> None:
    steps = speed_freshness.board_body(40)["steps"]
    assert len(steps) == 40
    assert {step["kind"] for step in steps} == {"you"} and not any(step["after"] for step in steps)
