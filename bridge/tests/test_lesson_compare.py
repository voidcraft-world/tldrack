"""The comparison of the two arms (`tldrack/lessons/compare.py`): how often its rule claims an effect that is not there and finds
one that is, that a look before the planned number of steps says no difference, that the number and the result are fixed once,
and which steps count.

Every run, step, lesson and repository here is invented."""

from __future__ import annotations

import json
import random
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest
from test_lesson_store import FOREIGN, HERE, NEXT, RUN, T0, THERE, Rack, full, give, press

from tldrack import rack_db
from tldrack.lessons import compare, evidence
from tldrack.lessons.compare import (
    DRAWS,
    GIVEN,
    HELD_OUT,
    NOT_STARTED,
    OUT_OF_REACH,
    REACHED,
    TOO_FEW,
    WEEK,
    Report,
    Step,
    Tally,
    by_runs,
    interval,
    look,
    report_of,
    steps_for,
    target_of,
)

DAY = 24 * 3600.0
CLEAN, CORRECTED, UNKNOWN = "clean", "corrected", "unknown"


def arms(rng: random.Random) -> Iterator[str]:
    """One of every three held out, as `assign.py` draws them."""
    while True:
        three = [GIVEN, GIVEN, HELD_OUT]
        rng.shuffle(three)
        yield from three


def steps(n: int, ends: Callable[[int, str], str], *, seed: int = 1, a_run: int = 8, a_day: float = 20) -> list[Step]:
    """`n` closed steps in the order they closed, `ends` saying how each did."""
    drawn = arms(random.Random(seed))
    return [Step(f"R{i // a_run:04}", f"S{i}", arm, ends(i, arm), T0 + i * DAY / a_day) for i, arm in zip(range(n), drawn)]


def by_chance(seed: int, held_out: float, given: float) -> Callable[[int, str], str]:
    rng = random.Random(seed)
    share = {GIVEN: given, HELD_OUT: held_out}
    return lambda _, arm: CLEAN if rng.random() < share[arm] else CORRECTED


def claims_nothing(report: Report) -> bool:
    said = report["words"].lower()
    silent = not any(word in said for word in ("interval", "helped", "harm", "effect", "%"))
    return report["result"] is None and silent


# ── How often the rule is right ───────────────────────────────────────────────────────────────────────────────────


def claimed(tries: int, held_out: float, given: float) -> tuple[float, float]:
    """The share of tries whose interval is above zero, and the share below it. The whole rule each time: the number is fixed
    from the try's own first steps."""
    up = down = 0
    for seed in range(tries):
        report = report_of(HERE, T0, steps(300, by_chance(seed, held_out, given), seed=seed))
        assert report["state"] == REACHED and report["target"] and report["counted"] == report["target"]["steps"]
        result = report["result"]
        assert result and result["low"] is not None and result["high"] is not None
        up, down = up + (result["low"] > 0), down + (result["high"] < 0)
    return up / tries, down / tries


@pytest.fixture
def no_draws(monkeypatch) -> None:
    """Without the second interval, which decides nothing and takes most of the time."""
    monkeypatch.setattr(compare, "by_runs", lambda counted: {"runs": 0, "low": None, "high": None})


@pytest.mark.parametrize("share", [0.56, 0.85])
def test_with_no_effect_about_one_try_in_twenty_claims_one(no_draws, share):
    up, down = claimed(1000, share, share)
    assert 0.03 <= up + down <= 0.07


def test_an_effect_of_twenty_points_is_found_in_about_four_tries_of_five(no_draws):
    up, down = claimed(1000, 0.56, 0.76)
    assert 0.76 <= up <= 0.88 and down == 0


def test_harm_of_twenty_points_is_found_as_often(no_draws):
    up, down = claimed(400, 0.56, 0.36)
    assert 0.74 <= down <= 0.90 and up == 0


# ── The arithmetic ────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_number_of_steps_comes_from_the_held_out_share():
    assert (steps_for(0.25, 0.20), steps_for(0.25, 0.10)) == (221, 883)
    first = [Step("R1", f"S{i}", HELD_OUT, CLEAN if i < 17 else CORRECTED, float(i)) for i in range(30)]
    assert target_of(first[:29]) is None
    target = target_of(first)
    assert target and (target["steps"], target["steps_smaller"], target["held_out_clean"], target["at"]) == (217, 880, 17, 29.0)


@pytest.mark.parametrize("end", [CLEAN, CORRECTED])
def test_a_share_at_the_edge_does_not_make_the_number_small(end):
    target = target_of([Step("R1", f"S{i}", HELD_OUT, end, float(i)) for i in range(30)])
    assert target and target["steps"] == 142


def test_the_number_is_never_less_than_the_steps_it_was_made_from():
    many = [Step("R1", f"S{i}", HELD_OUT if i % 10 == 9 else GIVEN, CLEAN, float(i)) for i in range(400)]
    target = target_of(many)
    assert target and target["steps"] == 300


def test_the_interval_is_newcombes():
    """56 of 70 against 48 of 80: example (a) of the 1998 paper's table for method 10."""
    low, high = interval(Tally(56, 70, 48, 80))
    assert (round(low, 4), round(high, 4)) == (0.0524, 0.3339)


def test_steps_of_a_run_that_are_alike_make_the_second_interval_wider():
    """Each run helps or harms as a whole: the first interval cannot see that."""
    rng = random.Random(3)
    good = {f"R{n:04}": rng.random() < 0.5 for n in range(40)}
    alike = steps(240, lambda i, arm: CLEAN if (arm == GIVEN) == good[f"R{i // 8:04}"] else CORRECTED)
    low, high = interval(compare.tally(alike))
    runs = by_runs(alike)
    assert runs["low"] is not None and runs["high"] is not None
    assert runs["high"] - runs["low"] > 1.5 * (high - low)
    assert by_runs(alike) == runs, "the draws have a fixed seed"


# ── What it may say ───────────────────────────────────────────────────────────────────────────────────────────────


def test_a_look_before_the_number_never_says_a_difference():
    """Every look on the way, at the strongest effect there can be."""
    every = steps(260, lambda _, arm: CLEAN if arm == GIVEN else CORRECTED)
    target = target_of(every)
    assert target
    for n in range(target["steps"]):
        report = report_of(HERE, T0, every[:n])
        assert report["state"] == TOO_FEW and claims_nothing(report), n
        assert "Not enough steps yet" in report["words"]
    assert report_of(HERE, T0, every[: target["steps"]])["state"] == REACHED


def test_the_result_is_of_the_steps_up_to_the_number_and_none_after():
    every = steps(400, by_chance(5, 0.5, 0.75))
    target = target_of(every)
    assert target
    first = report_of(HERE, T0, every[: target["steps"]])
    turned = [*every[: target["steps"]], *steps(400, lambda _, arm: CORRECTED if arm == GIVEN else CLEAN)[target["steps"] :]]
    after = report_of(HERE, T0, reversed(turned))
    assert after == {**first, "later": 400 - target["steps"]}


def test_the_words_of_a_result():
    helped = report_of(HERE, T0, steps(260, by_chance(2, 0.4, 0.8)))
    assert "Lessons helped." in helped["words"] and "With lessons" in helped["words"]
    harmed = report_of(HERE, T0, steps(260, by_chance(2, 0.8, 0.4)))
    assert "Lessons did harm." in harmed["words"]
    alike = report_of(HERE, T0, steps(260, lambda i, _: CLEAN if i % 2 else CORRECTED))
    assert "shows no effect, which is not proof that there is none" in alike["words"]
    assert "helped" not in alike["words"] and "harm" not in alike["words"]


def test_an_effect_that_a_few_runs_carry_is_said_to_be():
    """Three runs of forty where only the given steps are clean, and one that says a little of the other in all the rest."""

    def ends(i: int, arm: str) -> str:
        if i < 120:
            return CLEAN if arm == GIVEN else CORRECTED
        return CLEAN if (arm == HELD_OUT) == (i % 5 < 3) else CORRECTED

    every = [Step(f"R{i // 40 if i < 120 else i:04}", s.step, s.arm, s.end, s.at) for i, s in enumerate(steps(260, ends))]
    report = report_of(HERE, T0, every)
    result = report["result"]
    assert result and result["low"] is not None and result["low"] > 0
    assert result["by_runs"]["low"] is not None and result["by_runs"]["low"] <= 0
    assert "a few runs may carry the effect" in report["words"]


def test_an_empty_arm_gives_no_difference():
    only = [Step(f"R{i // 8:04}", f"S{i}", HELD_OUT, CLEAN if i % 2 else CORRECTED, T0 + i * DAY) for i in range(300)]
    report = report_of(HERE, T0, only)
    assert report["state"] == REACHED and report["result"] and report["result"]["difference"] is None
    assert report["words"].startswith("The number of steps was reached, but no step with lessons has a known outcome")
    assert claims_nothing(report_of(HERE, T0, [Step("R1", "S1", GIVEN, CLEAN, T0 + 1.0)]))
    assert claims_nothing(report_of(HERE, T0, []))


def test_unknown_and_abandoned_steps_are_shown_and_bring_nothing_nearer():
    ends = (UNKNOWN, UNKNOWN, compare.ABANDONED)
    report = report_of(HERE, T0, steps(600, lambda i, _: ends[i % 3]))
    assert report["counted"] == 0 and report["target"] is None and claims_nothing(report)
    assert "0 of the first 30 steps without lessons" in report["words"]
    assert {arm: (of["steps"], of["unknown"] + of["abandoned"]) for arm, of in report["arms"].items()} == {
        GIVEN: (400, 400),
        HELD_OUT: (200, 200),
    }


def test_one_run_that_holds_most_steps_gives_no_second_interval():
    every = steps(260, by_chance(4, 0.5, 0.8))
    most = [Step("R0" if i % 20 else f"R{i}", s.step, GIVEN if i % 20 == 0 else s.arm, s.end, s.at) for i, s in enumerate(every)]
    report = report_of(HERE, T0, most)
    assert report["result"] and report["result"]["low"] is not None
    assert report["result"]["by_runs"]["runs"] >= compare.RUNS_LEAST and report["result"]["by_runs"]["low"] is None
    assert "too few or too uneven" in report["words"]
    few = by_runs([Step(f"R{i % 9}", s.step, s.arm, s.end, s.at) for i, s in enumerate(every)])
    assert few == {"runs": 9, "low": None, "high": None}


def test_a_number_out_of_reach_gives_counts_and_ends_nothing():
    """Three steps a week: the hundred and more that are missing take over half a year."""
    slow = steps(300, by_chance(6, 0.5, 0.9), a_day=3 / 7)
    report = report_of(HERE, T0, slow[:110])
    assert report["state"] == OUT_OF_REACH and claims_nothing(report)
    assert report["words"].startswith("Out of reach: 110 of the ") and report["words"].endswith("Only counts are shown.")
    assert report["weeks"] and report["weeks"] > compare.REACH_WEEKS
    assert report_of(HERE, T0, slow)["state"] == REACHED


def test_the_pace_is_that_of_the_last_weeks():
    quick = steps(100, by_chance(6, 0.5, 0.5), a_day=1)
    late = T0 + 52 * WEEK
    busy = [Step("R9", f"L{i}", GIVEN, CLEAN, late + i * DAY / 10) for i in range(40)]
    before, after = report_of(HERE, T0, quick), report_of(HERE, T0, quick + busy)
    assert before["target"] and before["weeks"] == -(-(before["target"]["steps"] - 100) // 7)
    assert after["weeks"] and after["weeks"] < before["weeks"], "a year with no step before them does not slow it"


# ── The store ─────────────────────────────────────────────────────────────────────────────────────────────────────


class Trial(Rack):
    """An invented rack whose first brief with a lesson was read at T0, or, not `read`, by nobody yet."""

    def __init__(self, root: Path, read: bool = True) -> None:
        super().__init__(root)
        self.db = compare.RackDb(self.path)
        self.placed = 0
        self.place("R0001-ab12", "S1", GIVEN, CLEAN, at=T0 - 600, read_at=T0 if read else None)

    def place(
        self, run: str, step: str, arm: str, end: str = CLEAN, *, at: float, repository: str = HERE, read_at: int | None = None
    ) -> None:
        with self.db.write() as conn:
            self._place(conn, run, step, arm, end, at, repository, read_at)

    def fill(self, n: int, ends: Callable[[int, str], str], *, after: int = 0, a_day: float = 20) -> None:
        """The first `n` steps of one draw, but for the first `after`, which are there."""
        with self.db.write() as conn:
            for i, step in enumerate(steps(n, ends)):
                run = f"R{1000 + i // 8}-ab12"
                if i >= after:
                    self._place(conn, run, f"S{i}", step.arm, step.end, T0 + 60 + i * DAY / a_day, HERE, None)

    def _place(self, conn, run: str, step: str, arm: str, end: str, at: float, repository: str, read_at: int | None) -> None:
        def add(table: str, **row) -> None:
            conn.execute(
                f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))}) ON CONFLICT DO NOTHING",
                (*row.values(),),
            )

        self.placed += 1
        lead = {"title": "A run", "lead_identity": "i", "parallel_max": 3, "spawn_cap": 9, "created_at": at}
        add("lead_runs", id=run, state="open", repo=repository, **lead)
        lessons = "[]" if arm == "no_match" else '[{"id":"L-00000001"}]'
        row = {"title": "A step", "repository": repository, "at": int(at), "arm": arm, "lessons": lessons, "bytes": 1}
        add("lesson_assignments", run_id=run, step_id=step, read_at=read_at, **row)
        state = {"open": "working", "abandoned": "abandoned"}.get(end, "closed")
        head, closed = "a" * 40, at + 7200 if state == "closed" else None
        merged = json.dumps({"head": head, "at": at + 5400}) if state == "closed" else None
        row = {"title": "A step", "brief": "", "kind": "change", "lane": "claude", "after": "[]", "spawned_at": at}
        add("lead_steps", run_id=run, step_id=step, ord=self.placed, state=state, closed_at=closed, merged=merged, **row)
        events: list[tuple[float, str, dict]] = [(0, "spawned", {"session": step})]
        if end == CORRECTED:
            events += [(60, "ready", {"head": "b" * 40}), (120, "ci", {"ci": "failing"}), (180, "ready", {"head": head})]
        elif end == CLEAN:
            events += [(60, "ready", {"head": head}), (120, "ci", {"ci": "passing"})]
        elif end == "abandoned":
            events += [(60, "abandoned", {"reason": "not needed"})]
        for after, kind, detail in events:
            add("lead_events", run_id=run, at=at + after, kind=kind, step_id=step, detail=json.dumps(detail), wakes=0)

    def compare(self, repository: str = HERE) -> Report:
        """As `compare` promises to be used: on a snapshot that nothing can write to."""
        with evidence.open_snapshot(self.path) as conn:
            return compare.compare(conn, self.runs, repository)

    def look(self) -> Report:
        return look(self.db, self.runs, HERE)

    def kept(self) -> list[tuple]:
        with self.db.read() as conn:
            return [tuple(row) for row in conn.execute("SELECT * FROM lesson_comparisons")]


@pytest.fixture
def trial(tmp_path: Path) -> Trial:
    return Trial(tmp_path)


def test_there_is_nothing_to_compare_before_a_brief_showed_a_lesson(tmp_path):
    rack = Rack(tmp_path)
    report = look(compare.RackDb(rack.path), rack.runs, HERE)
    assert report["state"] == NOT_STARTED and claims_nothing(report)
    assert report["words"] == "No worker has read a lesson yet, so there is nothing to compare."


def test_who_counts_and_from_when(trial):
    after = T0 + 60
    trial.place("R0001-ab12", "S2", GIVEN, at=T0 - 300)  # its brief could show nothing yet
    trial.place("R0001-ab12", "S3", HELD_OUT, at=T0 - 300)
    trial.place("R0002-ab12", "S1", GIVEN, at=after)  # never read, and counted all the same
    trial.place("R0002-ab12", "S2", GIVEN, CORRECTED, at=after, read_at=int(after))
    trial.place("R0002-ab12", "S3", HELD_OUT, at=after)
    trial.place("R0002-ab12", "S4", "no_match", at=after)
    trial.place("R0002-ab12", "S5", HELD_OUT, UNKNOWN, at=after)
    trial.place("R0002-ab12", "S6", GIVEN, "abandoned", at=after)
    trial.place("R0002-ab12", "S7", GIVEN, "open", at=after)
    trial.place("R0003-ab12", "S1", GIVEN, at=after, repository=THERE)
    report = trial.compare()
    assert report["since"] == T0 and report["counted"] == 3
    ends = {arm: {end: n for end, n in of.items() if n} for arm, of in report["arms"].items()}
    assert ends[GIVEN] == {
        "steps": 4,
        "clean": 1,
        "corrected": 1,
        "abandoned": 1,
        "open": 1,
        "hours_to_merge": 1.5,
        "failing": 1,
        "checked": 2,
    }
    assert ends[HELD_OUT] == {"steps": 2, "clean": 1, "unknown": 1, "hours_to_merge": 1.5, "checked": 1}
    assert trial.compare(THERE)["counted"] == 1


def test_what_is_shown_beside_with_no_claim(trial):
    at = T0 + 60
    trial.place("R0002-ab12", "S1", GIVEN, at=at)
    trial.place("R0002-ab12", "S2", HELD_OUT, at=at)
    lesson = {"id": "L-00000001", "repository": HERE, "run_id": "R0001-ab12", "state": "draft", "rev": 1, "words": "{}"}
    trial.add("lessons", seq=1, created_at=1, updated_at=1, made="{}", bytes=1, **lesson)
    trial.add("lesson_entries", lesson=1, rev=2, at=1, run_id="R0002-ab12", step_id="S1", digest="d", entry="{}", bytes=1)
    for step in ("S1", "S1", "S2"):
        trial.add("lead_events", run_id="R0002-ab12", at=at + 30, kind="asked", step_id=step, detail="{}", wakes=1)
    given, held_out = (trial.compare()["arms"][arm] for arm in (GIVEN, HELD_OUT))
    assert (given["questions"], given["wrong"]) == (2, 1)
    assert (held_out["questions"], held_out["wrong"]) == (1, None), "a step that was given none has none to report"


def test_the_number_is_stored_once_and_a_changed_record_does_not_move_it(trial):
    trial.fill(100, by_chance(7, 0.5, 0.5))
    before = trial.compare()
    assert before["target"] and not trial.kept(), "comparing stores nothing"
    assert trial.look() == before == trial.compare()
    ((repository, target, result),) = trial.kept()
    assert (repository, json.loads(target), result) == (HERE, before["target"], None)
    with trial.db.write() as conn:  # every step's record now says it was corrected
        conn.execute("UPDATE lead_events SET detail = '{\"ci\":\"failing\"}' WHERE kind = 'ci'")
        conn.execute("UPDATE lead_events SET at = at + 600 WHERE kind = 'ready' AND detail LIKE '%aaaa%'")
        conn.execute('UPDATE lead_steps SET close_facts = \'{"delivered":"by hand"}\' WHERE ord % 2')
    after = trial.look()
    assert after["arms"] != before["arms"] and after["target"] == before["target"]


def test_the_result_is_said_once_with_the_same_words_after(trial):
    trial.fill(300, by_chance(8, 0.45, 0.75))
    first = trial.compare()
    assert first["state"] == REACHED and not trial.kept()
    assert trial.look() == first == trial.look() == trial.compare(), "both were due at the first look"
    trial.place("R0009-ab12", "S1", GIVEN, CORRECTED, at=T0 + 90 * DAY)
    assert trial.look() == {**first, "later": first["later"] + 1}
    with trial.db.write() as conn:
        conn.execute("DELETE FROM lead_events")
    assert trial.look()["words"] == first["words"]


def test_what_is_stored_does_not_depend_on_who_looked_or_when(tmp_path):
    """Two racks that come to hold the same steps: one is looked at every few days and long after, the other once at the end."""
    often, once = (Trial(tmp_path / name) for name in ("often", "once"))
    there, looks = 0, []
    for n in (20, 80, 95, 140, 200, 230, 260, 300):
        often.fill(n, by_chance(8, 0.45, 0.75), after=there)
        there = n
        looks.append((often.look()["state"], often.kept()))
    once.fill(300, by_chance(8, 0.45, 0.75))
    said = once.look()
    assert said["state"] == REACHED and said["later"] > 0
    assert often.look() == said and often.kept() == once.kept()
    assert [state for state, _ in looks].index(REACHED) < len(looks) - 1, "it was reached before the last look"
    assert looks[0] == (TOO_FEW, []) and len({row[1] for _, kept in looks for row in kept}) == 1, "one number all the way"


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE lesson_comparisons SET target = '{}'",
        "UPDATE lesson_comparisons SET result = NULL",
        "DELETE FROM lesson_comparisons",
    ],
)
def test_the_file_itself_holds_once(trial, change):
    trial.fill(300, by_chance(8, 0.45, 0.75))
    trial.look()
    with pytest.raises(sqlite3.IntegrityError, match="never"), trial.db.write() as conn:
        conn.execute(change)


def test_two_looks_at_once_store_one_row_and_say_the_same(trial):
    trial.fill(300, by_chance(8, 0.45, 0.75))
    gate, said = threading.Barrier(2), []

    def one() -> None:
        gate.wait()
        said.append(look(compare.RackDb(trial.path), trial.runs, HERE))

    both = [threading.Thread(target=one) for _ in range(2)]
    for thread in both:
        thread.start()
    for thread in both:
        thread.join(20)
    assert len(said) == 2 and said[0] == said[1] and len(trial.kept()) == 1


def test_a_result_that_cannot_be_stored_is_not_said(trial):
    trial.fill(300, by_chance(8, 0.45, 0.75))
    trial.add("lesson_comparisons", repository=THERE, target="{}")
    with trial.db.write() as conn:
        conn.execute("CREATE TRIGGER no_room BEFORE INSERT ON lesson_comparisons BEGIN SELECT RAISE(ABORT, 'full'); END")
    with pytest.raises(sqlite3.IntegrityError, match="full"):
        trial.look()
    assert [row[0] for row in trial.kept()] == [THERE]


# ── The rung ──────────────────────────────────────────────────────────────────────────────────────────────────────

(BEFORE,) = [n for n, rung in enumerate(rack_db.MIGRATIONS) if "CREATE TABLE lesson_comparisons " in rung]


def everything(path: Path) -> tuple[int, dict[str, str], dict[str, list[tuple]]]:
    """The version of a store, what each of its tables, indexes and triggers was made with, and every row. Opened as a file, so
    nothing migrates it."""
    with closing(sqlite3.connect(path)) as conn:
        made = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"))
        tables = [name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        rows = {name: conn.execute(f'SELECT * FROM "{name}"').fetchall() for name in tables}
        return conn.execute("PRAGMA user_version").fetchone()[0], made, rows


NEW = {f"lesson_comparisons{name}" for name in ("", "_never_removed", "_fixed_once", "_said_once")}


def test_a_store_with_lessons_from_before_the_rung_comes_up_with_every_row_as_it_was(tmp_path, monkeypatch):
    rack = Rack(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(rack_db, "MIGRATIONS", rack_db.MIGRATIONS[:BEFORE])
        patch.setattr(rack_db, "SCHEMA_VERSION", BEFORE)
        store = rack.store()
        store.note_on()
        for run, repository in ((RUN, HERE), (NEXT, HERE), (FOREIGN, THERE), ("R0104-ab12", HERE)):
            rack.ended(run, T0 + 10, repository)
        rack.clock.now = T0 + 100
        lesson = full(rack)  # a kept lesson with its history and its attempt, given and read
        press(store, NEXT)  # an attempt that still runs
        give(store, lesson, "S2", arm="held_out")
        give(store, None, "S3", arm="no_match")
        rack.step(RUN, "S1", "A step", "Count each jar.", T0)
    version, made, rows = everything(rack.path)
    assert version == BEFORE == 23 and "lesson_comparisons" not in rows
    assert {name: len(rows[name]) for name in ("lessons", "lesson_reflections", "lesson_assignments")} == {
        "lessons": 1,
        "lesson_reflections": 2,
        "lesson_assignments": 3,
    }
    with rack_db.RackDb(rack.path).read():
        pass
    version, made_after, rows_after = everything(rack.path)
    assert version == rack_db.SCHEMA_VERSION
    later = made_after.keys() - made.keys()
    assert later >= NEW and rows_after.pop("lesson_comparisons") == []
    changed = {name for name in made if made_after[name] != made[name]}
    assert changed == {"lesson_reflections"}, (
        "one table is made again, for a rack session's answer (rack_db.py V27), and no other"
    )
    assert {name: rows_after[name] for name in rows} == rows
    assert look(rack_db.RackDb(rack.path), rack.runs, HERE)["state"] == TOO_FEW


def test_the_rung_adds_one_table_and_its_triggers_and_a_fresh_store_has_them(tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(rack_db, "MIGRATIONS", rack_db.MIGRATIONS[:BEFORE])
        patch.setattr(rack_db, "SCHEMA_VERSION", BEFORE)
        with rack_db.RackDb(tmp_path / "old.sqlite").read():
            pass
        patch.undo()
        patch.setattr(rack_db, "MIGRATIONS", rack_db.MIGRATIONS[: BEFORE + 1])
        patch.setattr(rack_db, "SCHEMA_VERSION", BEFORE + 1)
        with rack_db.RackDb(tmp_path / "new.sqlite").read():
            pass
    _, old, _ = everything(tmp_path / "old.sqlite")
    version, new, _ = everything(tmp_path / "new.sqlite")
    assert version == BEFORE + 1 and new.keys() - old.keys() == NEW and {name: new[name] for name in old} == old


def test_the_draws_are_enough_for_a_steady_interval():
    """Another seed moves an end by less than a point and a half."""
    every = steps(221, by_chance(9, 0.5, 0.7))
    ends = []
    for seed in (1, 2, 3):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(compare, "SEED", seed)
            ends.append(by_runs(every)["low"])
    assert DRAWS == 2000 and max(ends) - min(ends) < 0.015
