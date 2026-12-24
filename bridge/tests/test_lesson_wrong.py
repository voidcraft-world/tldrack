"""`tldrack lead lesson L-… --wrong "why"`: a worker takes a wrong lesson out of the next briefs, and does nothing else.

Over real HTTP, from the pane of a session (`test_memory_routes.py`'s rack), with runs, steps and lessons as
`test_lesson_assign.py` invents them. What the store does with a report (its caps, two at once, the wire's exchange) is
`test_lesson_store.py`'s. That the lead is answered the same bytes is `test_lesson_assign.py`'s."""

from __future__ import annotations

import json
import re
import shlex
import sqlite3
import threading
from collections.abc import Iterator

import pytest
from click.testing import CliRunner
from test_lesson_assign import FITS_NOT, OPEN, Field
from test_lesson_routes import EVIL
from test_lesson_store import NEXT, RUN, decide, head
from test_memory_routes import LINEAGES, PANE_OF, Rack, build_rack

from tldrack import main as main_module
from tldrack.features import LEAD_LESSONS
from tldrack.lead import cli as lead_cli
from tldrack.lead.brief import CLI, LESSONS_HEAD
from tldrack.lead.keys import BIND_VERB, KEY_HEADER, OPERATOR_VERBS, WORKER_VERBS
from tldrack.lead.keys import LEAD_VERBS as KEYED_VERBS
from tldrack.lead.service import LEAD_VERBS
from tldrack.lessons import service
from tldrack.lessons.store import LessonStore
from tldrack.lessons.wire import LESSON_TEXT_MAX, LESSON_WRONG_ROUTE, LESSONS_ACTION_ROUTE

ONE, TWO, THREE, NOBODY = "rs-dev-a", "rs-dev-b", "rs-dev-c", "rs-dev-e"
WHY = "The quagga jar is counted by a script now."


class Bench:
    """A bridge with lessons on, one kept lesson, and the step `S1` that was given it, in the pane of ONE."""

    def __init__(self, field: Field, rack: Rack) -> None:
        self.field, self.rack = field, rack
        self.lesson = field.kept()
        self.spawned("S1", ONE)

    def spawned(self, step: str, session: str, *, held_out: bool = False, run: str = OPEN, **more) -> None:
        """The step starts, and its worker is live in the pane of `session`."""
        self.field.draw = lambda: 0.0 if held_out else 0.9
        self.field.spawn(self.field.pending(step, run, **more), run, session=session)
        self.write("UPDATE lead_steps SET worker_lineage = ? WHERE step_id = ?", LINEAGES[session], step)

    def write(self, sql: str, *args: object) -> None:
        with self.field.db.write() as conn:
            conn.execute(sql, args)

    def post(self, body: object, session: str | None = ONE, **kwargs) -> tuple[int, dict]:
        response, text = self.rack.call("POST", LESSON_WRONG_ROUTE, body, pane=PANE_OF.get(session or ""), **kwargs)
        assert response.getheader("Cache-Control") == "no-store"
        return response.status, json.loads(text)

    def report(self, session: str | None = ONE, lesson: str | None = None, reason: str = WHY, **kwargs) -> tuple[int, dict]:
        return self.post({"lesson": lesson or self.lesson, "reason": reason}, session, **kwargs)

    def seen(self) -> dict:
        """The lesson as the operator's page reads it."""
        return json.loads(self.rack.call("GET", f"/lessons?id={self.lesson}")[1])

    def refused(self, answer: tuple[int, dict], status: int, code: str) -> dict:
        assert (answer[0], answer[1]["ok"], answer[1]["code"]) == (status, False, code), answer
        assert "quagga" not in answer[1]["error"]
        return answer[1]


@pytest.fixture
def bench(tmp_path, monkeypatch) -> Iterator[Bench]:
    field = Field(tmp_path)
    rack, httpd = build_rack(tmp_path, monkeypatch, on=False)
    rack.switches.save({"set": {LEAD_LESSONS: True}})
    yield Bench(field, rack)
    httpd.shutdown()
    httpd.server_close()


# ── One command ───────────────────────────────────────────────────────────────────────────────────────────────────


def lead_lesson(bench: Bench, monkeypatch, *args: str, session: str | None = ONE):
    """`tldrack lead lesson …` in the pane of `session`, or outside tmux."""
    with monkeypatch.context() as patch:
        patch.setenv("TLDRACK_STATUS_PORT", str(bench.rack.port))
        if session is None:
            patch.delenv("TMUX_PANE", raising=False)
        else:
            patch.setenv("TMUX_PANE", PANE_OF[session])
            patch.setattr(lead_cli, "require_session", lambda: session)
        return CliRunner().invoke(lead_cli.lead, ["lesson", *args])


def test_one_command_takes_it_out_of_new_briefs_and_shows_the_operator_why(bench, monkeypatch):
    done = lead_lesson(bench, monkeypatch, bench.lesson, "--wrong", WHY)
    assert done.exit_code == 0 and f"{bench.lesson}: reported wrong" in done.output, done.output
    seen = bench.seen()
    assert (seen["lesson"]["state"], seen["lesson"]["reports"]) == ("paused", 1)
    assert {**seen["lesson"]["wrong"], "at": 0} == {"run": OPEN, "step": "S1", "reason": WHY, "at": 0}
    entry = seen["history"][0]
    assert [entry[name] for name in ("kind", "from", "to", "run", "step", "reason")] == [
        *("reported", "kept", "paused"),
        *(OPEN, "S1", WHY),
    ]
    bench.spawned("S2", TWO)
    assert bench.field.given("S2") == ("no_match", []), "the next spawn does not pick it"

    again = lead_lesson(bench, monkeypatch, bench.lesson, "--wrong", WHY)
    assert again.exit_code == 0 and "reported this already" in again.output
    assert bench.seen() == seen


def test_the_command_the_brief_names_is_the_one_that_works(bench, monkeypatch):
    """Taken from `LESSONS_HEAD` and run as a shell would split it, so neither side can change alone."""
    brief = json.loads(bench.rack.call("POST", "/lead/brief", {}, pane=PANE_OF[ONE])[1])["text"]
    assert LESSONS_HEAD in brief and bench.lesson in brief
    (command,) = re.findall(r"`([^`]*)`", LESSONS_HEAD)
    words = shlex.split(command)
    assert words[:3] == [*CLI.split(), "lesson"] and words.count("<id>") == words.count("why") == 1, command
    typed = [{"<id>": bench.lesson, "why": WHY}.get(word, word) for word in words[3:]]
    done = lead_lesson(bench, monkeypatch, *typed)
    assert done.exit_code == 0, done.output
    lesson = bench.seen()["lesson"]
    assert (lesson["state"], lesson["wrong"]["reason"]) == ("paused", WHY)


def test_the_command_says_why_it_was_refused(bench, monkeypatch):
    before = bench.field.rows()
    for args, session, said in (
        ((bench.lesson, "--wrong", WHY), TWO, "a worker in an open run"),
        (("L-0badcafe", "--wrong", WHY), ONE, "no such lesson"),
        ((bench.lesson, "--wrong", " "), ONE, "not blank"),
        ((bench.lesson, "--wrong", "x" * (LESSON_TEXT_MAX + 1)), ONE, f"at most {LESSON_TEXT_MAX} characters"),
        ((bench.lesson,), ONE, "--wrong"),
    ):
        done = lead_lesson(bench, monkeypatch, *args, session=session)
        assert done.exit_code != 0 and said in done.output, done.output
    assert "not inside a tmux session" in lead_lesson(bench, monkeypatch, bench.lesson, "--wrong", WHY, session=None).output
    assert bench.field.rows() == before


def test_the_leads_own_help_does_not_name_it():
    assert "lesson" not in CliRunner().invoke(lead_cli.lead, ["--help"]).output
    assert "is wrong" in CliRunner().invoke(lead_cli.lead, ["lesson", "--help"]).output


# ── Who may report what ───────────────────────────────────────────────────────────────────────────────────────────


def test_only_what_the_step_was_given_and_every_refusal_reads_the_same(bench):
    """A held-out step must not learn that it is one, nor any step that another's lesson exists."""
    other = bench.field.kept(NEXT, {"paths": [], "terms": ["fern"]})
    bench.spawned("S2", TWO, held_out=True)
    bench.spawned("S3", THREE, brief=FITS_NOT)
    assert [bench.field.given(step) for step in ("S1", "S2", "S3")] == [
        ("given", [bench.lesson]),
        ("held_out", [bench.lesson]),
        ("given", [other]),
    ]
    before = bench.field.rows()
    answers = [
        bench.report(TWO),
        bench.report(THREE),
        bench.report(ONE, other),
        bench.report(ONE, "L-0badcafe"),
    ]
    for answer in answers:
        bench.refused(answer, 422, "not_assigned")
    assert all(answer == answers[0] for answer in answers)
    assert bench.field.rows() == before


@pytest.mark.parametrize(
    "who", ["the lead", "no worker", "no pane", "a pane that is gone", "an ended run", "a closed step", "a reused name"]
)
def test_only_the_pane_of_a_worker_in_an_open_run(bench, who):
    session: str | None = ONE
    if who == "the lead":
        session = TWO
        bench.write("UPDATE lead_runs SET lead_identity = ?, lead_session = ? WHERE id = ?", LINEAGES[TWO], TWO, OPEN)
    if who == "no worker":
        session = NOBODY
    if who == "no pane":
        session = None
    if who == "an ended run":
        bench.write("UPDATE lead_runs SET state = 'ended', ended_at = 1 WHERE id = ?", OPEN)
    if who == "a closed step":
        bench.write("UPDATE lead_steps SET state = 'closed' WHERE step_id = 'S1'")
    if who == "a reused name":
        bench.write("UPDATE lead_steps SET worker_lineage = ? WHERE step_id = 'S1'", LINEAGES[TWO])
    before = bench.field.rows()
    headers = {"X-VC-Pane": "%99"} if who == "a pane that is gone" else None
    bench.refused(bench.report(None if headers else session, headers=headers), 403, "no_worker")
    assert bench.field.rows() == before


def test_a_leads_key_and_another_site_reach_nothing(bench):
    before = bench.field.rows()
    status, reply = bench.report(headers={KEY_HEADER: "k" * 43})
    assert status == 403 and "a worker's verb" in reply["error"]
    assert bench.report(headers=EVIL)[0] == 403
    assert bench.field.rows() == before


def test_a_name_in_the_body_is_refused_and_proves_nothing(bench):
    before = bench.field.rows()
    named = {"lesson": bench.lesson, "reason": WHY, "session": ONE}
    bench.refused(bench.post(named), 400, "invalid")
    bench.refused(bench.post(named, None), 403, "no_worker")
    assert bench.field.rows() == before


def test_a_worker_can_only_report(bench):
    """Every door of the operator refuses its pane, and the verb takes no decision, edit or state."""
    before = bench.field.rows()
    for action in ("keep", "drop", "renew", "retire"):
        body = {"action": action, "id": bench.lesson, "if_rev": 2}
        response, text = bench.rack.call("POST", LESSONS_ACTION_ROUTE, body, pane=PANE_OF[ONE])
        assert (response.status, json.loads(text)["code"]) == (403, "not_operator")
    for more in ({"action": "retire"}, {"state": "retired"}, {"cue": "never"}, {"run": RUN, "step": "S9"}):
        bench.refused(bench.post({"lesson": bench.lesson, "reason": WHY, **more}), 400, "invalid")
    assert bench.field.rows() == before


def test_each_verb_is_one_callers():
    roles = (KEYED_VERBS, WORKER_VERBS, OPERATOR_VERBS, frozenset({BIND_VERB}))
    assert sorted(verb for role in roles for verb in role) == sorted(LEAD_VERBS)


# ── What is sent ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_reason_is_text_within_its_bound(bench):
    before = bench.field.rows()
    bad = ["", " \n\t", None, 7, ["quagga"], "\ud800", "quagga " * LESSON_TEXT_MAX]
    for body in (*({"lesson": bench.lesson, "reason": reason} for reason in bad), {"lesson": bench.lesson}, {"reason": WHY}):
        bench.refused(bench.post(body), 400, "invalid")
    bench.refused(bench.report(lesson="L-1"), 400, "invalid")
    assert bench.field.rows() == before
    assert bench.report(reason="ß" * LESSON_TEXT_MAX)[0] == 200, "characters are counted, and not bytes"


# ── A lesson that is no longer kept ───────────────────────────────────────────────────────────────────────────────


def test_a_report_on_a_paused_lesson_is_recorded_and_the_newest_is_shown(bench):
    bench.spawned("S2", TWO)
    assert bench.report()[1]["rev"] == 3
    assert bench.report(TWO, reason="The jar is gone.") == (
        200,
        {"ok": True, "lesson": bench.lesson, "rev": 4, "replayed": False},
    )
    lesson = bench.seen()["lesson"]
    assert (lesson["state"], lesson["reports"], lesson["wrong"]["step"]) == ("paused", 2, "S2")


def test_a_report_on_a_retired_lesson_is_recorded_and_moves_nothing(bench):
    decide(bench.field.lessons, "retire", bench.lesson, 2)
    assert bench.report()[1]["rev"] == 4
    lesson = bench.seen()["lesson"]
    assert (lesson["state"], lesson["wrong"]["reason"]) == ("retired", WHY)


def test_the_same_report_again_undoes_no_decision(bench):
    first = bench.report()[1]
    decide(bench.field.lessons, "keep", bench.lesson, 3)
    assert bench.report() == (200, {**first, "replayed": True})
    assert head(bench.field.lessons, bench.lesson)["state"] == "kept"


def test_the_same_report_twice_at_once_is_one(bench):
    answers: list[tuple[int, dict]] = []
    asking = [threading.Thread(target=lambda: answers.append(bench.report())) for _ in range(8)]
    for thread in asking:
        thread.start()
    for thread in asking:
        thread.join(20)
    assert [status for status, _ in answers] == [200] * 8
    assert sorted(reply["replayed"] for _, reply in answers) == [False, *[True] * 7]
    assert head(bench.field.lessons, bench.lesson)["reports"] == 1


# ── Off, broken, and quiet ────────────────────────────────────────────────────────────────────────────────────────


def test_off_the_answer_names_the_feature_whoever_asks(bench, monkeypatch):
    bench.rack.switches.save({"set": {LEAD_LESSONS: False}})
    before = bench.field.rows()
    off = {"ok": False, "code": "off", "feature": LEAD_LESSONS, "error": service.OFF}
    for answer in (bench.report(), bench.report(NOBODY), bench.report(None), bench.post({"lesson": 1})):
        assert answer == (503, off)
    assert "LEAD lessons are off" in lead_lesson(bench, monkeypatch, bench.lesson, "--wrong", WHY).output
    assert bench.field.rows() == before


def test_a_store_that_cannot_be_written_says_so_without_the_text(bench, monkeypatch):
    def locked(*_args):
        raise sqlite3.OperationalError(f"locked: {WHY}")

    monkeypatch.setattr(LessonStore, "wrong", locked)
    assert bench.report() == (500, {"ok": False, "error": "the lesson store cannot be used right now"})


def test_a_bridge_with_leads_and_no_lessons_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(main_module, "LessonService", lambda *_args, **_kwargs: None)
    rack, httpd = build_rack(tmp_path, monkeypatch, on=False)
    response, text = rack.call("POST", LESSON_WRONG_ROUTE, {"lesson": "L-0badcafe", "reason": WHY}, pane=PANE_OF[ONE])
    assert (response.status, json.loads(text)) == (503, {"ok": False, "error": "no lesson store on this bridge"})
    httpd.shutdown()
    httpd.server_close()


def test_the_reason_stays_out_of_the_snapshot_the_run_and_its_events(bench):
    def run_rows() -> list[tuple]:
        with bench.field.db.read() as conn:
            tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'lead%'")]
            assert {"lead_runs", "lead_steps", "lead_events"} <= set(tables)
            return [tuple(row) for table in tables for row in conn.execute(f"SELECT * FROM {table}")]

    before = run_rows()
    assert bench.report()[0] == 200
    assert run_rows() == before
    for path in ("/snapshot", "/lead/state", "/lessons/counts", "/activity"):
        response, text = bench.rack.call("GET", path)
        assert response.status == 200 and b"quagga" not in text and bench.lesson.encode() not in text, path
