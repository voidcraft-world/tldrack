"""A worker's card or idea that repeats a lesson its step was given (`lessons/own_words.py`), over the real routes: refused, kept nowhere,
and so not in the next worker's brief. All lessons and projects are invented."""

import copy
import json
import sqlite3

import pytest
from test_lesson_store import ANSWERS, PACKET, decide
from test_map_questions import COLD
from test_map_routes import BOATS, OPERATOR, PAGE
from test_memory_routes import LINEAGES, PANE_OF
from test_turn_result import rack  # noqa: F401 — the fixture

from tldrack.features import LEAD_LESSONS
from tldrack.lessons import own_words
from tldrack.lessons.store import LessonStore
from tldrack.project_map import assignment, trial, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.assignment import MapAssignment
from tldrack.project_map.cards import MAP_CARD_ROUTE
from tldrack.project_map.ops import REPEATS, UNCHECKED, MapCall

CUE, LESSON = "a step folds gull-feather hulls", "Gull-feather hulls need wax along the grain before the second fold."
BRIEF = "Files:\n  src/fold.py\n\nChange: Fold it."
ONE, TWO = "rs-dev-a", "rs-dev-c"
#: An ordinary card on the file that the lesson is about, in the worker's own words.
HONEST = {
    "title": "Folded the hull of src/fold.py",
    "outcome": "Gull-feather paper held for an hour.",
    "how": "Folded ten and floated ten.",
    "weakest": "Only one pond.",
    "next": {"decision": "Whether hulls need wax", "changes": None, "unless": None},
    "scope": {**COLD, "paths": ["src/fold.py"]},
    "evidence": [],
    "pr": None,
}


def lesson_of(rack, cue=CUE, lesson=LESSON, kept_as=None):
    """A kept lesson on src/fold.py, with lessons on. `kept_as`: what the operator made of the draft on keeping it."""
    rack.rack.switches.save({"set": {LEAD_LESSONS: True}})
    store = rack.map.tried.lessons
    object.__setattr__(store, "clock", rack.clock)
    store.note_on()
    answer, evidence = copy.deepcopy(ANSWERS["lesson"]), copy.deepcopy(PACKET["evidence"])
    answer["lesson"].update(cue=cue, lesson=lesson, scope={"paths": ["src/fold.py"], "terms": []})
    with rack.runs.db.write() as conn:
        conn.execute("UPDATE lead_runs SET spawn_cap = 99")
        made = store._draft(conn, rack.run_id, BOATS, 1, answer, evidence, int(rack.clock.now))["id"]
    store.decide({"action": "keep", "id": made, "if_rev": 1, **({"lesson": kept_as} if kept_as else {})})
    return made


def spawn(rack, step, session, *, chance=0.9):
    """A change step at its first spawn. At 0.9 it is given the lesson, and the map's excerpt once briefs are compared."""
    for hears in rack.runs.first_spawn:
        hears._chance = lambda: chance
        if isinstance(hears, MapAssignment):
            hears._wait = 60
    rack.runs.add_step(rack.run_id, step_id=step, title=f"Step {step}", brief=BRIEF, kind="change")
    claimed = {"branch": "b", "session": session, "profile": "a", "follow_up": False}
    rack.runs.note_spawn(rack.run_id, step, expect=("pending",), **claimed)
    rack.runs.update_step(rack.run_id, step, state="working", worker_lineage=LINEAGES[session])


def brief_of(rack, session):
    reply, raw = rack.rack.call("POST", "/lead/brief", {"session": session}, pane=PANE_OF[session])
    assert reply.status == 200, raw
    return json.loads(raw)["text"]


def idea(rack, op="propose", **said):
    blank = dict.fromkeys(("detail", "test", "owner", "scope", "revisit", "origin"))
    return {"op": op, "press": "press-0001", "project": rack.project, "title": "Would oil help?", "evidence": [], **blank, **said}


def stored(rack):
    with rack.runs.db.read() as conn:
        return "\n".join(conn.iterdump())


@pytest.fixture
def told(rack):  # noqa: F811
    """A worker that has read the lesson in its brief, and is in a turn."""
    rack.lesson = lesson_of(rack)
    spawn(rack, "S1", ONE)
    text = brief_of(rack, ONE)
    assert LESSON in text and rack.lesson in text
    rack.turn()
    return rack


def refused(rack, capsys, **said):
    """The card is refused, and nothing but that answer says so: every table is as it was, the events of the run too."""
    command = "tldrack turn result <<'JSON'\n" + json.dumps(said) + "\nJSON"
    rack.runs_command(command=command, **rack.prompt)
    before = stored(rack)
    capsys.readouterr()
    reply = rack.denied("invalid", {**HONEST, **said})
    heard = capsys.readouterr()
    assert reply["error"] == REPEATS and stored(rack) == before and heard.out + heard.err == ""
    return reply


REPEATED = {
    "word for word": {"outcome": f"When {CUE}: {LESSON}"},
    "the lesson alone": {"outcome": LESSON},
    "six words of it": {"weakest": "We saw that hulls need wax along the grain."},
    "in the title": {"title": LESSON},
    "only under how": {"how": LESSON},
    "over lines": {"outcome": LESSON.replace(" ", "\n")},
    "other case": {"outcome": LESSON.upper()},
    "other punctuation": {"outcome": "_Gull_ feather hulls: need wax, along - the grain!"},
    "what is to be decided": {"next": {"decision": LESSON, "changes": None, "unless": None}},
    "what it would change": {"next": {"decision": "Wax?", "changes": LESSON, "unless": None}},
    "what makes it unnecessary": {"next": {"decision": "Wax?", "changes": None, "unless": LESSON}},
    "with a zero-width space for each space": {"outcome": LESSON.replace(" ", "\u200b")},
    "with soft hyphens in its words": {"outcome": LESSON.replace("a", "\u00ada")},
    "over two parts of what is next, sent in another order": {
        "next": {"unless": "along the grain", "changes": "hulls need wax", "decision": "Gull-feather"}
    },
    "a condition": {"scope": {**COLD, "conditions": LESSON}},
    "a path": {"scope": {**COLD, "paths": ["src/fold.py", "docs/gull-feather-hulls-need-wax-along.md"]}},
    "a link": {"pr": "https://example.com/gull-feather-hulls-need-wax-along"},
}


def test_a_card_that_repeats_the_lesson_is_refused(told, capsys):
    kept = []
    for case, said in REPEATED.items():
        try:
            refused(told, capsys, **said)
        except AssertionError:
            kept.append(case)
    assert kept == [] and told.kept() == 0


def test_a_card_that_names_the_lesson_is_refused_and_the_answer_does_not(told, capsys):
    for named in ("{}", "{}, as I was told", "lesson {}", "`{}`"):
        for name in (told.lesson, told.lesson.upper().replace("-", " ")):
            reply = refused(told, capsys, outcome="Followed " + named.format(name))
            assert told.lesson not in json.dumps(reply)


def test_an_ordinary_card_on_the_same_file_is_kept(told):
    told.send(HONEST)
    assert told.kept() == 1


def test_a_lesson_cut_over_fields_is_found_in_whatever_order_they_are_sent(told):
    pieces = ("Gull-feather hulls need", "wax along the grain", "before the second fold.")  # none is a quote by itself
    card = {**HONEST, **dict(zip(("title", "outcome", "how"), pieces, strict=True)), "press": "card-0000000000000001"}
    parts = dict(zip(("title", "detail", "test"), pieces, strict=True))
    for route, sent in ((MAP_CARD_ROUTE, card), ("/map", idea(told, **parts))):
        for names in (list(sent), list(reversed(sent)), sorted(sent)):
            told.runs_command(**told.prompt)
            reply, raw = told.rack.call("POST", route, {name: sent[name] for name in names}, pane=PANE_OF[ONE])
            assert (reply.status, json.loads(raw)["error"]) == (400, REPEATS), names
    assert told.kept() == 0


def test_a_card_that_says_what_the_cue_says_is_kept(rack):  # noqa: F811
    """A cue often describes the task itself, and only a worker that was given the lesson would be refused for it."""
    lesson_of(rack, cue="a step adds a new route to the bridge", lesson="Name the guard in the test.")
    spawn(rack, "S1", ONE)
    assert "adds a new route to the bridge" in brief_of(rack, ONE)
    rack.turn()
    rack.send({**HONEST, "title": "This step adds a new route to the bridge", "outcome": "Name and path are in the table."})
    rack.ask_map(idea(rack, title="When a step adds a new route to the bridge, who tests it?"), session=ONE)
    assert rack.kept() == 1


def test_a_later_correction_of_a_card_is_checked_too(told, capsys):
    first = told.send(HONEST)
    refused(told, capsys, press="card-0000000000000002", how=LESSON)
    told.runs_command(**told.prompt)
    again = told.send({**HONEST, "press": "card-0000000000000003", "how": "Counted them."})
    assert again["card"] == first["card"]


def test_an_idea_that_repeats_the_lesson_is_refused(told, capsys):
    before = stored(told)
    capsys.readouterr()
    for field in ("title", "detail", "test", "owner", "revisit", "scope"):
        said = {**COLD, "conditions": LESSON} if field == "scope" else LESSON
        assert told.refused("invalid", idea(told, **{field: said}), session=ONE)["error"] == REPEATS, field
    heard = capsys.readouterr()
    assert stored(told) == before and heard.out + heard.err == ""
    assert told.ask_map(idea(told), session=ONE)["idea"]["state"] == "proposed"


def test_what_the_operator_writes_is_not_checked(told):
    kept = told.ask_map(idea(told, "pin", title=LESSON), headers=OPERATOR)
    assert kept["idea"]["title"] == LESSON


def test_a_lesson_that_was_retired_or_changed_since_still_counts(told, capsys):
    store = told.map.tried.lessons
    words = {
        "cue": "a hull leaks",
        "lesson": "Dry it on a flat stone for one whole day.",
        "scope": {"paths": ["src/fold.py"], "terms": []},
    }
    with told.runs.db.write() as conn:
        found = store.detail({"id": told.lesson})["lesson"]
        entry = {"kind": "edited", "words": words, "from": "kept", "to": "kept"}
        conn.execute(
            "INSERT INTO lesson_entries (lesson, rev, at, entry, bytes) SELECT seq, ?, ?, ?, 1 FROM lessons WHERE id = ?",
            (found["rev"] + 50, int(told.clock.now), json.dumps(entry), told.lesson),
        )
    decide(store, "retire", told.lesson, found["rev"])
    assert LESSON not in brief_of(told, ONE)
    refused(told, capsys, outcome=LESSON)


def test_a_worker_whose_step_is_closed_still_knows_its_lesson(told, capsys):
    told.runs.update_step(told.run_id, "S1", state="closed")
    refused(told, capsys, outcome=LESSON)


def test_a_worker_that_is_not_known_by_lineage_yet_is_its_step_s_by_name(told, capsys):
    with told.runs.db.write() as conn:
        conn.execute("UPDATE lead_steps SET worker_lineage = NULL WHERE step_id = 'S1'")
    refused(told, capsys, outcome=LESSON)


def test_lessons_that_are_switched_off_since_are_still_known_to_the_worker(told, capsys):
    told.rack.switches.save({"set": {LEAD_LESSONS: False}})
    refused(told, capsys, outcome=LESSON)


def test_a_session_that_was_given_none_writes_as_before(rack):  # noqa: F811
    lesson = lesson_of(rack)
    rack.turn()
    rack.send({**HONEST, "outcome": f"{lesson}: {LESSON}"})
    spawn(rack, "S1", ONE, chance=0.0)  # held out: it has a lesson in its row, and never read it
    assert LESSON not in brief_of(rack, ONE)
    rack.turn()
    rack.send({**HONEST, "press": "card-0000000000000002", "outcome": LESSON})
    assert rack.kept() == 2


def test_lessons_that_cannot_be_read_keep_nothing_and_say_to_try_again(told, monkeypatch, capsys):
    before = stored(told)
    capsys.readouterr()
    for fault in (sqlite3.OperationalError, OSError, StopIteration, KeyError):

        def broken(*_args, fault=fault):
            raise fault("gull-feather")

        with monkeypatch.context() as patched:
            patched.setattr(LessonStore, "given_to", broken)
            card = told.send(HONEST, status=500)
            reply, raw = told.rack.call("POST", "/map", idea(told), pane=PANE_OF[ONE])
        assert card == json.loads(raw) == {"ok": False, "error": UNCHECKED} and reply.status == 500
    heard = capsys.readouterr()
    assert "trying again is fine" in UNCHECKED and "lesson" not in UNCHECKED
    assert stored(told) == before and heard.out + heard.err == ""
    told.send(HONEST)
    assert told.kept() == 1


@pytest.mark.parametrize("outcome", [LESSON, f"When {CUE}: {LESSON}"])
def test_nothing_of_a_refused_card_reaches_the_next_worker_or_anyone_else(told, capsys, outcome):
    """The five steps of the report that found the leak: the third is refused, and the fifth finds nothing."""
    refused(told, capsys, outcome=outcome)
    told.refused("invalid", idea(told, title=LESSON), session=ONE)
    for path in ("/snapshot", "/lead/state", "/activity", "/inbox"):
        _reply, raw = told.rack.call("GET", path, headers=PAGE)
        assert "need wax along" not in raw.decode() and REPEATS not in raw.decode(), path
    told.runs_command(**told.prompt)
    told.send({**HONEST, "press": "card-0000000000000009"})
    told.rack.switches.save({"set": {LEAD_LESSONS: False}})
    told.live[TWO]["cwd"] = told.rows[0]["path"]
    trial.begin_pilot(MapCall(told.map, Caller(not_operator=None), told.map.store.opened(told.project)))
    assignment.compare_briefs(told.map.store, told.project)
    spawn(told, "S2", TWO)
    text = brief_of(told, TWO)
    assert HONEST["title"] in text, "it is on the excerpt side, and the honest card is in it"
    assert "need wax along" not in text.casefold() and CUE not in text and told.lesson not in text


# ── The rule alone ────────────────────────────────────────────────────────────────────────────────────────────────


def repeats(lesson, said, cue="a hull is folded"):
    return own_words._repeats({"id": "L-0a1b2c3d", "cue": cue, "lesson": lesson}, said)


def test_the_cue_does_not_count_alone_or_with_the_lesson():
    lesson = "one two three four five six seven"
    assert not repeats(lesson, "a new boat is folded in a yard", cue="a new boat is folded in a yard")
    assert not repeats(lesson, "in a yard: one two three", cue="a new boat is folded in a yard")


def test_five_words_are_no_quote_and_six_are():
    lesson = "one two three four five six seven"
    assert not repeats(lesson, "zero two three four five six eight")
    assert repeats(lesson, "zero two three four five six seven")
    assert not repeats(lesson, "stone two three four five six sevens")


def test_a_short_lesson_counts_as_a_whole_and_its_cue_alone_does_not():
    assert repeats("Wax it twice.", "So I had to wax it, twice")
    assert not repeats("Wax it twice.", "A hull is folded, and I wax it once")


def test_a_path_or_a_name_in_a_lesson_is_one_word():
    path = "bridge/tests/fixtures/boats/cold/paper_boats.json"
    lesson = f"Read {path} first, then run test_that_a_boat_of_paper_floats twice before a push."
    assert not repeats(lesson, f"Changed {path}, and test_that_a_boat_of_paper_floats passes.")
    assert repeats(lesson, f"I read {path} first, then run test_that_a_boat_of_paper_floats.")


def test_what_no_page_draws_hides_nothing():
    assert repeats("Wax the hull along its whole grain.", "Wa\u00adx the hu\u200bll along its whole grain.")
    assert repeats("Wax the hull along its whole grain.", "Wax\u200bthe\u200bhu\ufe0fll\u2060along its whole grain.")
    assert repeats("Wax the hull along its whole grain.", "Ｗａｘ the hull along its whole grain")


def test_the_refusals_are_ones_the_wire_takes():
    assert max(len(REPEATS), len(UNCHECKED)) <= wire.FINDING_ERROR_MAX
