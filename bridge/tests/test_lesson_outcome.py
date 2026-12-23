"""Whether a step was corrected after its first `ready` (`tldrack/lessons/outcome.py`), from invented records."""

import json
from dataclasses import replace
from itertools import count

import pytest

from tldrack import rack_db
from tldrack.lead import brief
from tldrack.lessons import evidence, outcome
from tldrack.lessons.outcome import CLEAN, CORRECTED, UNKNOWN

RUN = "R0102-ab12"
MAIN = "S2 merged. Merge origin/main into your branch, run the affected tests and run `tldrack lead ready` again."


class Record:
    """One step's record, a row at a time: each comes a minute after the one before."""

    def __init__(self, **step):
        self.step = {"step_id": "S1", "kind": "change", "close_facts": None, "merged": None, **step}
        self.events, self.tells, self._n = [], [], count(1)

    def event(self, kind, step="S1", **detail):
        n = next(self._n)
        self.events.append({"id": n, "at": n * 60.0, "kind": kind, "step_id": step, "detail": detail})
        return n

    def ready(self, head):
        return self.event("ready", head=head * 12)

    def tell(self, text, step="S1", undelivered=None):
        n = next(self._n)
        lost = "missing" if text is None else None
        self.tells.append(evidence.Tell(f"T-{n}", step, n * 60.0, text, lost, undelivered, None, None, False))
        return f"T-{n}"

    def outcome(self):
        return outcome.step_outcome(self.step, self.events, self.tells)

    def said(self):
        return self.outcome()[:2]

    def friction(self):
        return outcome.has_friction(outcome.RunRecord([self.step], self.events, self.tells))


@pytest.fixture
def record():
    return Record()


# ── One step ─────────────────────────────────────────────────────────────────


def test_a_step_whose_first_ready_stood_is_clean(record):
    first = record.ready("a")
    record.event("ci", ci="passing")
    record.event("merged")
    assert record.outcome() == (CLEAN, outcome.FIRST_STOOD, (first,), ())
    assert not record.friction()


def test_an_update_from_main_only_is_clean(record):
    record.ready("a")
    tells = [record.tell(MAIN)]
    second = record.ready("b")
    tells.append(record.tell("PR 12 conflicts with main: bring main in."))
    third = record.ready("c")
    assert record.outcome() == (CLEAN, outcome.ONLY_MAIN, (second, third), tuple(tells))
    assert not record.friction()


def test_a_review_comment_and_then_a_commit_is_a_correction(record):
    record.ready("a")
    tell = record.tell("Reviewed. The empty list is not handled: return [] and add a test.")
    second = record.ready("b")
    assert record.outcome() == (CORRECTED, outcome.LEAD_ASKED, (second,), (tell,))
    assert record.friction()


def test_one_correction_among_updates_is_enough(record):
    record.ready("a")
    record.tell(MAIN)
    record.ready("b")
    tell = record.tell("Rename the flag to --dry-run.")
    third = record.ready("c")
    record.ready("d")
    assert record.outcome() == (CORRECTED, outcome.LEAD_ASKED, (third,), (tell,))


def test_an_update_and_a_fix_in_one_tell_is_a_correction(record):
    record.ready("a")
    record.tell("Merge main in, and fix the off-by-one in the pager.")
    record.ready("b")
    assert record.said() == (CORRECTED, outcome.LEAD_ASKED)


def test_a_red_check_and_then_a_fix_is_a_correction(record):
    record.ready("a")
    red = record.event("ci", ci="failing")
    second = record.ready("b")
    assert record.outcome() == (CORRECTED, outcome.CHECK_FAILED, (red, second), ())
    assert record.friction()


def test_a_red_check_that_only_main_mends_is_clean(record):
    record.ready("a")
    record.event("ci", ci="failing")
    record.tell("Main has moved. " + MAIN)
    record.ready("b")
    assert record.said() == (CLEAN, outcome.ONLY_MAIN)
    assert record.friction()  # the check did fail


def test_a_check_that_fails_after_the_update_is_a_correction(record):
    record.ready("a")
    record.tell(MAIN)
    record.event("ci", ci="failing")
    record.ready("b")
    assert record.said() == (CORRECTED, outcome.CHECK_FAILED)


def test_a_review_with_findings_and_then_a_commit_is_a_correction(record):
    record.ready("a")
    found = record.event("reviewed", defects=1, unproven=0)
    second = record.ready("b")
    assert record.outcome() == (CORRECTED, outcome.REVIEW_FOUND, (found, second), ())


def test_a_tell_after_the_last_commit_changed_nothing(record):
    record.ready("a")
    record.tell("Fix the typo in the title.")
    assert record.said() == (CLEAN, outcome.FIRST_STOOD)
    assert record.friction()  # it is still a correction the run saw


def test_a_tell_before_the_first_ready_is_part_of_the_work(record):
    record.tell("Use a set instead.")
    record.ready("a")
    assert record.said() == (CLEAN, outcome.FIRST_STOOD)


def test_a_change_asked_for_just_before_a_ready_is_answered_by_the_next(record):
    record.ready("a")
    tell = record.tell("Fix the title.")
    second = record.ready("b")
    record.events[-1]["at"] = record.tells[-1].at + outcome.CHANGE_TAKES_SECONDS - 1
    assert record.outcome() == (UNKNOWN, outcome.NOTHING_RECORDED, (second,), ())
    third = record.ready("c")
    assert record.outcome() == (CORRECTED, outcome.LEAD_ASKED, (third,), (tell,))
    record.tells.append(replace(record.tells[0], id="T-9", text=MAIN, at=record.events[-1]["at"] - 1))
    assert record.said() == (UNKNOWN, outcome.NOTHING_RECORDED)  # `b` is still unexplained, and `c` only brought in main


def test_a_tell_that_asks_for_ready_again_is_answered_however_quick(record):
    record.ready("a")
    tell = record.tell("Rename the button, then `tldrack lead ready`.")
    second = record.ready("b")
    record.events[-1]["at"] = record.tells[-1].at + 1
    assert record.outcome() == (CORRECTED, outcome.LEAD_ASKED, (second,), (tell,))


def test_a_red_check_that_is_not_the_steps_is_no_correction(record):
    record.ready("a")
    record.event("ci", ci="failing")
    record.tell("The red check is not your code. Push one empty commit for a new run.")
    record.ready("b")
    assert record.said() == (CLEAN, outcome.ONLY_MAIN)


def test_the_same_head_twice_is_one_commit(record):
    record.ready("a")
    tell = record.tell("Fix the title.")
    record.ready("a")
    assert record.said() == (CLEAN, outcome.FIRST_STOOD)
    record.ready("b")  # the tell came before the repeat, and this is what answers it
    assert (record.said(), record.outcome().tells) == ((CORRECTED, outcome.LEAD_ASKED), (tell,))


def test_a_requirement_the_operator_changed_is_a_correction(record):
    record.ready("a")
    record.event("answered", step=None, decision="D-1", reopened=["S2"])
    answer = record.event("answered", step=None, decision="D-2", reopened=["S1"])
    second = record.ready("b")
    assert record.outcome() == (CORRECTED, outcome.REQUIREMENT_CHANGED, (answer, second), ())


def test_an_answer_that_reopened_another_step_is_not_this_ones(record):
    record.ready("a")
    record.event("answered", step=None, decision="D-1", reopened=["S2"])
    record.tell(MAIN)
    record.ready("b")
    assert record.said() == (CLEAN, outcome.ONLY_MAIN)


def test_work_delivered_by_hand_is_unknown():
    record = Record(close_facts={"delivered": "by hand"})
    closed = record.event("closed", delivered="by hand")
    assert record.outcome() == (UNKNOWN, outcome.DELIVERED_BY_HAND, (closed,), ())
    record = Record(merged={"head": "b" * 40})
    record.ready("a")
    assert record.said() == (UNKNOWN, outcome.OTHER_HEAD)
    record.step["merged"] = {"head": "a" * 40}
    assert record.said() == (CLEAN, outcome.FIRST_STOOD)


def test_a_step_that_never_said_ready_is_unknown(record):
    record.event("spawned")
    record.event("abandoned")
    assert record.said() == (UNKNOWN, outcome.NEVER_READY)


def test_a_commit_that_nothing_explains_is_unknown(record):
    record.ready("a")
    second = record.ready("b")
    assert record.outcome() == (UNKNOWN, outcome.NOTHING_RECORDED, (second,), ())
    record.tell("Fix the title.", step="S2")
    record.tell("Fix the title.", undelivered="superseded")
    record.ready("c")
    assert record.said() == (UNKNOWN, outcome.NOTHING_RECORDED)


def test_a_tell_whose_text_is_gone_or_says_nothing_clear_is_unknown(record):
    record.ready("a")
    gone = record.tell(None)
    second = record.ready("b")
    assert record.outcome() == (UNKNOWN, outcome.TEXT_GONE, (second,), (gone,))
    other = Record()
    other.ready("a")
    other.tell("Option two.")
    other.ready("b")
    assert other.said() == (UNKNOWN, outcome.UNCLEAR_WORDS)


def test_a_report_saved_again_is_a_later_commit():
    record = Record(kind="report")
    record.event("ready", report="S1.md")
    record.tell("The second question is missing an answer.")
    record.event("ready", report="S1.md", revised=True)
    assert record.said() == (CORRECTED, outcome.LEAD_ASKED)


# ── A tell's words ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "asks"),
    [
        (MAIN, "main"),
        ("Main moved: rebase, resolve the conflict in the changelog, then report ready again. Nothing else to do.", "main"),
        ("Your branch is behind. Update it from origin/main.", "main"),
        ("Merge main in. The route must also refuse a missing Origin.", "change"),
        ("PR 12 conflicts with main: merge main in, keep both rows and fix anything the two break together.", "main"),
        ("Three things before I merge: the name, the default, the log line. Then merge main in.", "change"),
        ("Fix the default. Merge main in only if you need it.", "change"),
        ("Sort the rows by date, use the shared clock, then merge main in and report ready.", "change"),
        ("S3 merged ahead of yours: merge main in, its table must stay above yours.", "main"),
        ("The red check is not your code. Push one empty commit for a new run.", "main"),
        ("The push was refused. Reset to the published head, merge main in; the diff to your old tip must be empty.", "main"),
        ("S3 is on main. Merge main in. Rename the column to match.", "change"),
        ("Sort the rows by date. No need to merge main.", "unclear"),
        ("Sort the rows by date, then report ready.", "change"),
        ("Yes, proceed as you propose.", "nothing"),
        ("The red check is not yours. Nothing more is owed.", "nothing"),
        ("Update main.py: the exit code is wrong.", "change"),
        ("The lint check is red.", "change"),
        ("Looks good, thanks.", "nothing"),
        ("Go with the second.", "unclear"),
    ],
)
def test_what_a_tell_asks(text, asks):
    assert outcome.asks_of(text) == asks


# ── A run ────────────────────────────────────────────────────────────────────


def test_a_question_is_friction(record):
    record.event("asked", question="Q-1", blocking=True)
    assert record.friction()


def test_a_run_is_read_from_the_store(tmp_path):
    db = rack_db.RackDb(tmp_path / "rack.sqlite")
    typed = brief.tell_line({"id": RUN, "lead_session": "lead"}, "S1", "Fix the title.", None)
    run = (RUN, "A run", "i", "lead", 3, 9, "ended", 1.0)
    with db.write() as conn:
        conn.execute(
            "INSERT INTO lead_runs (id, title, lead_identity, lead_session, parallel_max, spawn_cap, state, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            run,
        )
        conn.execute(
            "INSERT INTO lead_steps (run_id, step_id, ord, title, brief, kind, lane, after, state, worker_session, close_facts) "
            "VALUES (?, 'S1', 1, 'One', 'Do it.', 'change', 'claude', '[]', 'closed', 'wt-S1', 'not json')",
            (RUN,),
        )
        for at, kind, detail in (
            (5.0, "spawned", {"session": "wt-S1"}),
            (10.0, "ready", {"head": "a" * 12}),
            (90.0, "ready", {"head": "b" * 12}),
        ):
            row = (RUN, at, kind, "S1", json.dumps(detail))
            conn.execute("INSERT INTO lead_events (run_id, at, kind, step_id, detail, wakes) VALUES (?,?,?,?,?,0)", row)
        conn.execute(
            "INSERT INTO typed_queue (session, kind, text, queued_at, delivered_at) VALUES ('wt-S1', 'tell', ?, 20.0, 21.0)",
            (typed,),
        )
    with evidence.open_snapshot(tmp_path / "rack.sqlite") as conn:
        read = outcome.read_run(conn, tmp_path / "runs", RUN)
    assert read.outcomes() == {"S1": (CORRECTED, outcome.LEAD_ASKED, (3,), ("T-1",))}
    assert outcome.has_friction(read)
