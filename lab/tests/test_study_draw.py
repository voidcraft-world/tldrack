"""`laya-lab study draw`: what the pool leaves out, that a seed alone decides the draw, and that it happens once.
Every text here is invented."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from datetime import datetime, timezone

import pytest

from laya_lab import cli, open_work_data, study_draw, teacher_local
from laya_lab.open_work_data import build_set, judged_key, raw_state
from laya_bridge import label_budget, review_data, review_log, rows, study
from laya_bridge.ledger import Ledger
from laya_bridge.wire import clean_request
from tldrack import open_work
from tldrack.ledger import store as ledger_store
from tldrack.ledger.addressee import Addressees

from conftest import SURFACE, in_half, synthetic

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
#: A hand-off past Laya's window: exported whole, judged as its fitted state.
LONG = "The migration is written and the first table moved.\n\n" + "".join(
    f"Step {i}: checked the schema, the indexes and the rows of table {i}.\n" for i in range(60)
)
#: The state Laya judged for it, with no request known.
FITTED = raw_state({"hand_off": LONG})


def record(lab, text, p=0.9, parts=None, at=datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc), **tag):
    book = Ledger(lambda: lab.base, clock=lambda: at)
    request = clean_request({"state": text, "questions": {"q": open_work.OPEN_WORK_QUESTION}}, frozenset({"english"}))
    told = {"surface": SURFACE, "threshold": 0.7, "question_version": 1, **({"parts": parts} if parts else {}), **tag}
    return book.record_decision(told, request, {"answers": {"q": {"noul": p}}}, "english", None, None, 5)


def nobody(agent=()):
    """A session ledger that linked every verdict, and only `agent` were written for another agent."""

    class Everyone(frozenset):
        def __contains__(self, _decision_id):
            return True

    answer = Addressees(stamp=("test", tuple(agent)), agent=frozenset(agent), operator=Everyone(), workers=frozenset())
    return lambda: answer


@pytest.fixture
def said():
    return []


def draw(lab, said, n=5, **options):
    options.setdefault("addressees", nobody())
    options.setdefault("seed", "seed-1")
    lab.path("data/x")
    return study_draw.draw(lab.base, n=n, now=NOW, say=said.append, **options)


def payload_of(lab, draw_id="main"):
    return json.loads(study.draw_path(lab.base, draw_id).read_text())


def drawn(lab):
    return study.read(lab.base, SURFACE)


def test_one_seed_draws_one_list_and_the_file_says_how(lab, said, umask_022):
    keys = [rows.state_key(text) for text in synthetic("live", 40)]
    for text in synthetic("live", 40):
        record(lab, text)
    assert draw(lab, said, 12) == 0 and draw(lab, said, 12, draw_id="again-not-held", dry_run=True) == 0
    path = study.draw_path(lab.base, "main")
    payload = json.loads(path.read_text())
    assert [turn["key"] for turn in payload["turns"]] == study.ordered(keys, "seed-1")[:12]
    assert (payload["n"], payload["pool"], payload["seed"], payload["drawn_at"]) == (12, 40, "seed-1", "2026-12-01T12:00:00Z")
    assert payload["left_out"] == dict.fromkeys(study_draw.RULES, 0)
    assert path.stat().st_mode & 0o777 == 0o600 and path.parent.stat().st_mode & 0o777 == 0o700
    assert [entry.name for entry in path.parent.iterdir()] == ["draw-main.json"], "no scratch file is left"
    assert not any(key in line or "synthetic closing" in line for line in said for key in keys), "counts only"


def test_the_draw_reads_no_p(lab, said, tmp_path_factory):
    """The same texts under other verdicts give the same list: nothing a model said has a say in it."""
    from conftest import Lab

    lists = []
    for flip in (False, True):
        other = Lab(tmp_path_factory.mktemp("store") / "laya")
        other.base.mkdir()
        for i, text in enumerate(synthetic("p", 30)):
            record(other, text, p=0.05 if (i % 2 == 0) != flip else 0.95)
        assert draw(other, said, 10) == 0
        lists.append(list(drawn(other).turns))
    assert lists[0] == lists[1]


def test_a_second_draw_under_one_id_is_refused_and_another_id_takes_other_turns(lab, said):
    for text in synthetic("twice", 20):
        record(lab, text)
    assert draw(lab, said, 8) == 0
    before = study.draw_path(lab.base, "main").read_bytes()
    assert draw(lab, said, 8, seed="other") == study_draw.REFUSED and "exists" in said[-1]
    assert study.draw_path(lab.base, "main").read_bytes() == before
    assert draw(lab, said, 8, draw_id="second") == 0
    found = drawn(lab)
    assert len(found.turns) == 16, "no turn is in both"
    assert json.loads(study.draw_path(lab.base, "second").read_text())["left_out"]["drawn"] == 8
    assert draw(lab, said, 8, draw_id="third") == study_draw.REFUSED and "smaller" in said[-1]
    assert not study.draw_path(lab.base, "third").exists()


def test_the_pool_leaves_out_what_was_graded_trained_on_golden_or_written_for_an_agent(lab, said, public_golden):
    graded, skipped, trained, agent, free, other = synthetic("rule", 6)
    golden = "Phase C is not started."  # `public_golden`'s own case
    ids = {text: record(lab, text) for text in (graded, skipped, trained, agent, free, other, golden)}
    lab.operator(rows.state_key(graded))
    lab.operator(rows.state_key(skipped), "skip")
    lab.checkpoint(train_texts=[trained])
    assert draw(lab, said, 2, addressees=nobody([ids[agent]])) == 0
    assert set(drawn(lab).turns) == {rows.state_key(free), rows.state_key(other)}
    left_out = payload_of(lab)["left_out"]
    assert left_out == {**dict.fromkeys(study_draw.RULES, 0), "graded": 2, "golden": 1, "trained": 1, "agent": 1}


def test_a_turn_is_known_by_both_its_keys(lab, said):
    """Graded under the export's key, live under its fitted state's: one turn, and it was graded."""
    [export] = lab.unlabelled([LONG])
    judged = rows.state_key(FITTED)
    assert judged == judged_key(LONG) != export
    record(lab, FITTED)
    for text in synthetic("both", 3):
        record(lab, text)
    log = lab.path("data/agent-open-work-operator.jsonl")
    lab.operator(export)
    assert draw(lab, said, 4) == study_draw.REFUSED, "three turns are left"
    log.unlink()
    assert draw(lab, said, 4) == 0
    assert drawn(lab).turns[judged].also == (export,) and export in drawn(lab).held


@pytest.mark.parametrize("version", [3, 5])
def test_a_message_whose_request_nobody_recorded_is_still_found(lab, said, version):
    """The live state opens with the request; the export does not know it, so no rebuilt state matches."""
    [export] = lab.unlabelled([LONG])
    state = open_work.decide_state(LONG, "move the tables", version=version)
    record(lab, state, parts=open_work.state_spans(state, version), question_version=version, closing_chars=len(LONG))
    assert judged_key(LONG) != rows.state_key(state)
    assert draw(lab, said, 1) == 0
    assert drawn(lab).turns[rows.state_key(state)].also == (export,)


def test_a_turn_judged_whole_and_fitted_is_drawn_once(lab, said):
    [export] = lab.unlabelled([LONG])
    record(lab, LONG)
    record(lab, FITTED)
    assert draw(lab, said, 2) == study_draw.REFUSED and "smaller" in said[-1]
    assert draw(lab, said, 1) == 0 and export in drawn(lab).held


def test_no_word_on_who_a_turn_was_for_is_a_refusal(lab, said):
    for text in synthetic("who", 6):
        record(lab, text)
    assert draw(lab, said, 5, addressees=lambda: None) == study_draw.REFUSED and "session ledger" in said[-1]
    assert not study.study_dir(lab.base).exists()
    assert review_data.addressees_now() is None, "the hook is put back"


def test_this_machines_own_session_ledger_is_what_it_asks(lab, said):
    """No `addressees` given: the bridge's index over the ledger directory, which is empty here."""
    for text in synthetic("own", 6):
        record(lab, text)
    assert draw(lab, said, 5, addressees=None) == study_draw.REFUSED and "session ledger" in said[-1]


def test_a_checkpoint_with_no_training_record_is_named(lab, said):
    record(lab, "one turn that is long enough to be drawn")
    lab.checkpoint(train_texts=None)
    assert draw(lab, said, 1) == 0
    assert any("no training record" in line for line in said)


def test_a_draw_that_would_not_read_back_is_never_written(lab, said, monkeypatch):
    record(lab, "one turn that is long enough to be drawn")
    monkeypatch.setattr(study, "parse_draw", lambda raw: None)
    assert draw(lab, said, 1) == study_draw.REFUSED and "read back" in said[-1]
    assert list(study.study_dir(lab.base).iterdir()) == [], "neither the draw nor its scratch file"


def test_a_file_that_appears_while_drawing_is_never_replaced(lab, said):
    """The name was free when the draw began: the write itself is what may not replace a file."""
    record(lab, "one turn that is long enough to be drawn")

    def meanwhile():
        lab.path("study/draw-main.json").write_text("somebody else's")
        return nobody()()

    assert draw(lab, said, 1, addressees=meanwhile) == study_draw.REFUSED and "exists" in said[-1]
    assert [entry.read_text() for entry in study.study_dir(lab.base).iterdir()] == ["somebody else's"]


@pytest.mark.parametrize("options", [{"n": 0}, {"n": study.DRAW_MAX + 1}, {"draw_id": "../up"}, {"seed": "a b"}])
def test_a_bad_request_writes_nothing(lab, said, options):
    record(lab, "one turn that is long enough to be drawn")
    assert draw(lab, said, **{"n": 1, **options}) == study_draw.REFUSED
    assert not study.study_dir(lab.base).exists()


def test_an_unreadable_draw_stops_every_command_that_reads_the_sources(lab, said):
    lab.path("study/draw-main.json").write_text("{}")
    for call in (lambda: open_work_data.require_sources(lab.base), lambda: draw(lab, said, 1, draw_id="next")):
        with pytest.raises(SystemExit, match="refusing"):
            call()


# -- one turn, several keys ------------------------------------------------------------

TALK = "0f9d1c1e-0000-4000-8000-0000000000{:02d}"


def asked(request, reply):
    return f"Request: {request}\n\nReply: {reply}"


def left_out(lab):
    return payload_of(lab)["left_out"]


def test_one_closing_judged_at_two_versions_with_no_export_is_one_turn(lab, said):
    [reply] = synthetic("twice judged", 1)
    whole = asked("move the tables", reply)
    record(lab, reply, conversation=TALK.format(1), question_version=2)
    record(lab, whole, conversation=TALK.format(1), question_version=5)
    assert draw(lab, said, 2) == study_draw.REFUSED and "smaller" in said[-1]
    assert draw(lab, said, 1) == 0
    found = drawn(lab)
    assert found.held == {rows.state_key(reply), rows.state_key(whole)} and left_out(lab)["doubled"] == 1


def test_turns_that_only_share_an_ending_are_all_in_the_pool(lab, said):
    """A signature, a table, a standard last paragraph: the end of a message is not the message."""
    ending = "Everything else is unchanged, and the usual checks ran. " * 12
    texts = [f"Part {i} is finished. {ending}" for i in range(6)]
    for i, text in enumerate(texts):
        record(lab, text, conversation=TALK.format(i), question_version=2, closing_chars=len(text))
    lab.unlabelled(texts)
    assert draw(lab, said, 6) == 0
    assert set(drawn(lab).turns) == set(map(rows.state_key, texts)) and left_out(lab)["doubled"] == 0


def test_one_graded_short_closing_leaves_the_others_in_the_pool(lab, said):
    """Six conversations each answered "Done." to their own request; the operator graded one of them."""
    short = "Done, and the checks pass."
    for i in range(5):
        record(lab, asked(f"ask number {i}", short), conversation=TALK.format(i), question_version=5)
    record(lab, short, conversation=TALK.format(9), question_version=2)
    lab.unlabelled([short])
    lab.operator(rows.state_key(short))
    assert draw(lab, said, 5) == 0
    assert left_out(lab)["graded"] == 1 and left_out(lab)["doubled"] == 0


def test_a_short_row_without_its_parts_still_finds_its_export(lab, said):
    """A row from before `parts`: its request is in the state, and its export is the reply alone."""
    [reply] = synthetic("no parts", 1)
    [export] = lab.unlabelled([reply])
    lab.labels({export: True})
    state = asked("move the tables", reply)
    record(lab, state, question_version=3)
    assert draw(lab, said, 1) == 0
    assert drawn(lab).turns[rows.state_key(state)].also == (export,)


def test_a_turn_nobody_can_attribute_is_left_out_and_counted(lab, said):
    known, unknown = synthetic("whose", 2)
    kept = record(lab, known)
    record(lab, unknown)
    only = Addressees(stamp=("some",), agent=frozenset(), operator=frozenset([kept]), workers=frozenset())
    assert draw(lab, said, 1, addressees=lambda: only) == 0
    assert set(drawn(lab).turns) == {rows.state_key(known)} and left_out(lab)["unattributed"] == 1


def test_a_turn_answered_and_undone_was_seen(lab, said):
    seen, free = synthetic("undone", 2)
    record(lab, seen)
    record(lab, free)
    lab.undo(lab.operator(rows.state_key(seen))["answer_id"])
    assert draw(lab, said, 1) == 0
    assert set(drawn(lab).turns) == {rows.state_key(free)} and left_out(lab)["seen"] == 1


def test_only_turns_a_day_old_are_drawn_and_the_file_says_so(lab, said):
    """A turn still on the rack would be graded with its mark in mind."""
    old, fresh = synthetic("age", 2)
    record(lab, old, at=datetime(2026, 11, 30, 11, 59, tzinfo=timezone.utc))
    record(lab, fresh, at=datetime(2026, 11, 30, 12, 1, tzinfo=timezone.utc))
    assert draw(lab, said, 2) == study_draw.REFUSED and "smaller" in said[-1]
    assert draw(lab, said, 1) == 0
    payload = payload_of(lab)
    assert set(drawn(lab).turns) == {rows.state_key(old)}
    assert payload["ended_before"] == "2026-11-30T12:00:00Z" and payload["left_out"]["fresh"] == 1


def test_an_export_is_told_apart_by_the_request_it_answered(lab, said):
    """The export knows no conversation. Its request says which "Done." was graded."""
    short = "Done, and the checks pass."
    for i in range(3):
        record(lab, asked(f"ask number {i}", short), conversation=TALK.format(i), question_version=5)
    [export] = lab.unlabelled([short])
    lab.write_jsonl("data/agent-open-work-requests.jsonl", [{"key": export, "request": "ask number 1"}])
    lab.operator(export)
    assert draw(lab, said, 2) == 0
    assert left_out(lab)["graded"] == 1 and rows.state_key(asked("ask number 1", short)) not in drawn(lab).turns


def test_a_rule_is_asked_of_every_key_of_the_turn(lab, said):
    """An agent's turn, a fresh one and one a checkpoint trained on, each known by its other verdict only."""
    agent, fresh, trained, free = synthetic("every key", 4)
    old, new = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc), datetime(2026, 12, 1, 11, 0, tzinfo=timezone.utc)
    ids = {}
    for i, text in enumerate((agent, fresh, trained, free)):
        talk = {"conversation": TALK.format(i)}
        ids[text] = record(lab, text, question_version=2, at=old, **talk)
        record(lab, asked("move it", text), question_version=5, at=new if text is fresh else old, **talk)
    lab.checkpoint(train_texts=[asked("move it", trained)])
    assert draw(lab, said, 1, addressees=nobody([ids[agent]])) == 0
    assert left_out(lab) == {**dict.fromkeys(study_draw.RULES, 0), "agent": 1, "fresh": 1, "trained": 1, "doubled": 4}


def test_a_turn_trained_on_at_a_version_it_was_never_judged_at_is_known_by_its_export(lab, said):
    """The training row is the export's text at another question version: no key of it is in the ledger."""
    [reply] = synthetic("trained elsewhere", 1)
    [export] = lab.unlabelled([reply])
    lab.write_jsonl("data/agent-open-work-requests.jsonl", [{"key": export, "request": "move the tables"}])
    record(lab, reply, question_version=2)
    lab.checkpoint(train_texts=[open_work.decide_state(reply, "move the tables", version=5)])
    assert draw(lab, said, 1) == study_draw.REFUSED and "1 trained" in said[-2]


@pytest.mark.parametrize("version", [3, 5, 6])
def test_a_trained_turn_is_known_when_its_own_conversation_is(lab, said, version):
    """Judged live in a known conversation, the export's key is the live one and adds no text of its own. What it was
    trained on at another version is still this turn."""
    texts = synthetic("trained in a talk", 3)
    exports = lab.unlabelled(texts)
    asks = [{"key": key, "request": f"ask number {i}"} for i, key in enumerate(exports)]
    lab.write_jsonl("data/agent-open-work-requests.jsonl", asks)
    for i, text in enumerate(texts):
        record(lab, text, conversation=TALK.format(i), question_version=2)
    lab.checkpoint(train_texts=[open_work.decide_state(t, f"ask number {i}", version=version) for i, t in enumerate(texts)])
    assert draw(lab, said, 1) == study_draw.REFUSED and "3 trained" in said[-2]


def test_a_trained_turn_is_known_though_another_turn_said_the_same_words(lab, said):
    """The export of "Done." has the key of another conversation's verdict, and the request of this one."""
    short = "Done, and the checks pass."
    [export] = lab.unlabelled([short])
    lab.write_jsonl("data/agent-open-work-requests.jsonl", [{"key": export, "request": "move the tables"}])
    record(lab, short, conversation=TALK.format(1), question_version=2)
    record(lab, asked("move the tables", short), conversation=TALK.format(2), question_version=5)
    lab.checkpoint(train_texts=[open_work.decide_state(short, "move the tables", version=6)])
    assert draw(lab, said, 1) == study_draw.REFUSED and "2 trained" in said[-2]


def test_four_requests_answered_with_one_sentence_are_four_turns(lab, said):
    short = "Done, and the checks pass."
    for i in range(4):
        record(lab, asked(f"ask number {i}", short), conversation=TALK.format(1), question_version=5)
    assert draw(lab, said, 4) == 0
    assert len(drawn(lab).turns) == 4 and left_out(lab)["doubled"] == 0


def link(verdicts):
    """A session ledger that linked each decision to a message: `{decision_id: (seq, turn)}`, None for no link."""
    conn = ledger_store.connect(ledger_store.ledger_dir())
    conn.execute("INSERT INTO files (id, path, source, role, first_seen) VALUES (1, 'a.jsonl', 'claude', 'transcript', 0)")
    for seq in sorted({seq for seq in verdicts.values() if seq is not None}):
        conn.execute(
            "INSERT INTO messages (file_id, seq, role, turn_idx, ts, text) VALUES (1, ?, 'agent', 0, ?, 'x')", (seq, seq)
        )
    for decision_id, seq in verdicts.items():
        conn.execute(
            "INSERT INTO laya_links (decision_id, file_id, seq, method) VALUES (?, ?, ?, ?)",
            (decision_id, 1 if seq is not None else None, seq, "id" if seq is not None else "none"),
        )
    conn.commit()
    conn.close()


def judged_under(lab, asks, reply="Done, and the checks pass."):
    return [
        record(
            lab,
            asked(ask, reply),
            conversation=TALK.format(1),
            question_version=5,
            at=datetime(2026, 11, 20 + i, tzinfo=timezone.utc),
        )
        for i, ask in enumerate(asks)
    ]


@pytest.mark.parametrize("newer", ["/model", "/effort high", "now the indexes"])
def test_one_reply_judged_under_a_newer_prompt_is_one_turn(lab, said, newer):
    """The session ledger says both verdicts judged one message, so nothing was answered between them."""
    first, again, other = judged_under(lab, ["move the tables", newer, "write the notes"])
    link({first: 3, again: 3, other: 9})
    assert draw(lab, said, 2) == 0 and left_out(lab)["doubled"] == 1
    short = "Done, and the checks pass."
    assert set(drawn(lab).turns) == {rows.state_key(asked(ask, short)) for ask in (newer, "write the notes")}


@pytest.mark.parametrize("linked", [True, False])
def test_a_command_nobody_answers_makes_no_second_turn_without_a_link(lab, said, linked):
    first, _again = judged_under(lab, ["move the tables", "/model"])
    if linked:
        link({first: 3})
    assert draw(lab, said, 1) == 0 and left_out(lab)["doubled"] == 1


@pytest.mark.parametrize(("place", "out"), [(3, True), (None, True), (9, False)])
def test_a_grade_given_under_a_newer_prompt_is_a_grade_of_the_turn(lab, said, place, out):
    """Unless the ledger says it was another message, a verdict the operator graded there was on this reply."""
    first, again = judged_under(lab, ["move the tables", "now the indexes"])
    link({first: 3, again: place})
    answered(lab, rows.state_key(asked("now the indexes", "Done, and the checks pass.")))
    assert draw(lab, said, 1) == (study_draw.REFUSED if out else 0)


@pytest.mark.parametrize("name", ["agent-open-work-operator-1.jsonl", "full.jsonl"])
def test_what_was_graded_in_a_log_moved_aside_is_still_graded(lab, said, name):
    done, seen, free = synthetic("moved answers", 3)
    for text in (done, seen, free):
        record(lab, text)
    answered(lab, rows.state_key(done))
    undone = answered(lab, rows.state_key(seen))
    append(lab, review_log.undo_row(answer_id=undone, at="2026-12-02T00:00:00Z", surface=SURFACE))
    log = lab.path("data/agent-open-work-operator.jsonl")
    log.rename(log.with_name(name))
    assert draw(lab, said, 1) == 0
    assert set(drawn(lab).turns) == {rows.state_key(free)}
    assert (left_out(lab)["graded"], left_out(lab)["seen"]) == (1, 1)


def test_a_draw_in_a_log_moved_aside_keeps_its_turns(lab, said):
    for text in synthetic("moved draw", 4):
        record(lab, text)
    assert draw(lab, said, 2) == 0
    before = set(drawn(lab).turns)
    assert study_draw.abandon(lab.base, "main", ask=lambda _prompt: "main", say=said.append) == 0
    study.draw_path(lab.base, "main").unlink()
    log = lab.path("data/agent-open-work-operator.jsonl")
    log.rename(log.with_name("full.jsonl"))
    assert draw(lab, said, 2, draw_id="next") == 0 and not set(drawn(lab).turns) & before


def test_an_older_log_that_does_not_read_refuses_the_draw(lab, said):
    record(lab, "one turn that is long enough to be drawn")
    lab.path("data/agent-open-work-operator.jsonl.gz").write_bytes(b"\x1f\x8b not json")
    assert draw(lab, said, 1) == study_draw.REFUSED
    assert "agent-open-work-operator.jsonl.gz" in said[-1] and "graded" in said[-1]


@pytest.mark.parametrize("known", ["conversation", "request"])
def test_a_text_that_could_be_either_of_two_turns_absorbs_neither(lab, said, known):
    """The newest verdict knows less than the two before it. It is another key of one of them, and nobody can say of
    which: both turns stay, and it is the one left out."""
    short = "Done, and the checks pass."
    for i in range(2):
        talk = TALK.format(i if known == "conversation" else 1)
        record(lab, asked(f"ask number {i}", short), conversation=talk, question_version=5)
    newer = {"conversation": TALK.format(1)} if known == "request" else {}
    record(lab, short, question_version=2, at=datetime(2026, 11, 25, tzinfo=timezone.utc), **newer)
    assert draw(lab, said, 2) == 0
    assert set(drawn(lab).turns) == {rows.state_key(asked(f"ask number {i}", short)) for i in range(2)}
    assert left_out(lab)["doubled"] == 1 and rows.state_key(short) in drawn(lab).held


def test_the_newest_verdict_of_a_turn_is_the_one_drawn(lab, said):
    [reply] = synthetic("newest", 1)
    record(lab, asked("move it", reply), conversation=TALK.format(1), question_version=5)
    record(lab, reply, conversation=TALK.format(1), question_version=2, at=datetime(2026, 11, 25, tzinfo=timezone.utc))
    assert draw(lab, said, 1) == 0
    assert set(drawn(lab).turns) == {rows.state_key(reply)} and left_out(lab)["doubled"] == 1


def test_a_verdict_with_no_time_is_left_out_and_counted(lab, said):
    old, none, empty, odd, free = synthetic("undated", 5)
    for text in (old, none, empty, odd, free):
        record(lab, text)
    path = lab.path(f"ledger/{SURFACE}.jsonl")
    found = [json.loads(line) for line in path.read_text().splitlines()]
    del found[0]["at"], found[1]["at"]
    found[2]["at"], found[3]["at"] = "", "yesterday"
    path.write_text("".join(json.dumps(row) + "\n" for row in found[1:]))
    path.with_name(f"{SURFACE}-20261121T000000.jsonl").write_text(json.dumps(found[0]) + "\n")
    assert draw(lab, said, 1) == 0
    assert set(drawn(lab).turns) == {rows.state_key(free)} and left_out(lab)["undated"] == 4


# -- the draw's own record ----------------------------------------------------------------


def test_a_draw_is_recorded_in_the_operator_log_with_its_digest_and_every_key(lab, said):
    texts = synthetic("record", 3)
    for text in (*texts, FITTED):
        record(lab, text)
    [export] = lab.unlabelled([LONG])
    assert draw(lab, said, 4) == 0
    kept = review_log.read_fold(lab.base, SURFACE)[1].draws
    data = study.draw_path(lab.base, "main").read_bytes()
    keys = {*map(rows.state_key, texts), rows.state_key(FITTED), export}
    assert kept == {"main": review_log.DrawRecord(study.digest_of(data), frozenset(keys), True)}


def test_a_record_that_cannot_be_written_takes_the_draw_back(lab, said, monkeypatch):
    record(lab, "one turn that is long enough to be drawn")
    monkeypatch.setattr(review_log, "LOG_MAX_ROWS", 0)
    assert draw(lab, said, 1) == study_draw.REFUSED and "full" in said[-1]
    assert list(study.study_dir(lab.base).iterdir()) == []


@pytest.mark.parametrize("harm,why", [("lose", "its file is gone"), ("reorder", "is not the file that was drawn")])
def test_every_command_refuses_a_draw_that_is_not_the_one_recorded(lab, said, harm, why):
    for text in synthetic("harm", 3):
        record(lab, text)
    assert draw(lab, said, 2) == 0
    path = study.draw_path(lab.base, "main")
    if harm == "lose":
        path.unlink()
    else:
        payload = json.loads(path.read_text())
        path.write_text(json.dumps({**payload, "turns": payload["turns"][::-1]}))
    for call in (lambda: open_work_data.require_sources(lab.base), lambda: draw(lab, said, 1, draw_id="next")):
        with pytest.raises(SystemExit, match=f"draw main .*{why}"):
            call()


def many(lab, n=review_log.KEYS_PER_ROW * 2 + 5):
    texts = synthetic("many", n)
    for text in texts:
        record(lab, text)
    return n


def test_a_log_that_fails_part_way_leaves_no_draw_at_all(lab, said, monkeypatch):
    """The disk fills up inside the record: what was written of it is taken back with the file."""
    n, real = many(lab), os.write

    def full(fd, data):
        if b'"op": "draw"' not in bytes(data[:4000]) and b'"digest"' not in bytes(data[:4000]):
            return real(fd, data)
        if len(data) > 2_500:
            return real(fd, data[: len(data) - 2_500])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "write", full)
    assert draw(lab, said, n) == study_draw.REFUSED and "cannot be written" in said[-1]
    monkeypatch.setattr(os, "write", real)
    assert list(study.study_dir(lab.base).iterdir()) == [] and drawn(lab) == study.NONE
    assert draw(lab, said, n) == 0 and len(drawn(lab).turns) == n


@pytest.mark.parametrize("keep", [0, 1, 2])
def test_a_draw_killed_before_its_last_row_says_the_way_out(lab, said, keep):
    """Killed inside the log write: its first rows, one of them torn, and the file."""
    n = many(lab)
    assert draw(lab, said, n) == 0
    path, log = study.draw_path(lab.base, "main"), lab.path("data/agent-open-work-operator.jsonl")
    lines = log.read_text().splitlines(keepends=True)
    assert len(lines) == 3
    log.write_text("".join(lines[:keep]) + lines[keep][:100])
    assert drawn(lab).faults == (("main", study.UNRECORDED),) and len(drawn(lab).held) == n
    assert draw(lab, said, n) == study_draw.REFUSED
    assert f"delete {path}" in said[-1] and "draw again" in said[-1]
    path.unlink()
    assert drawn(lab) == study.NONE, "rows without the last are no draw"
    assert draw(lab, said, n, seed="again") == 0 and not drawn(lab).faults, "and a torn row does not swallow the next one"
    grade(lab, next(iter(drawn(lab).turns)))
    assert drawn(lab).code == "ok" and len(drawn(lab).turns) == n, "and a grade does not bring the old rows back"


def test_a_draw_whose_grades_moved_with_the_log_is_not_called_ungraded(lab, said):
    for text in synthetic("moved", 3):
        record(lab, text)
    assert draw(lab, said, 2) == 0
    key = next(iter(drawn(lab).turns))
    grade(lab, key)
    log = lab.path("data/agent-open-work-operator.jsonl")
    moved = log.rename(log.with_name("full.jsonl"))
    with pytest.raises(SystemExit, match="moved aside") as refused:
        open_work_data.require_sources(lab.base)
    assert "blind grades" in str(refused.value)
    command = re.search(r"grep -E '[^']+'", str(refused.value)).group(0)
    found = subprocess.run([*shlex.split(command), str(moved)], capture_output=True, text=True, check=True).stdout
    log.write_text(found)
    assert drawn(lab).code == "ok" and study_draw.graded_blind(lab.base, "main") == 1


# -- giving a draw up ------------------------------------------------------------------


def append(lab, row):
    lab.path("data/x")
    with review_log.writing(lab.base, SURFACE):
        review_log.append(lab.base, SURFACE, row, review_log.read_fold(lab.base, SURFACE)[1])


def answered(lab, key):
    """An ordinary answer to that key's card, beside its verdict."""
    answer_id = review_log.new_answer_id()
    head = {"v": 1, "op": "answer", "answer_id": answer_id, "at": "2026-12-01T00:00:00Z", "by": "operator", "surface": SURFACE}
    against = {"by": "english", "open": True}
    append(lab, {**head, "key": key, "answer": "agree", "open": True, "against": against, "laya": None, "stratum": "disagree"})
    return answer_id


def grade(lab, key, draw_id="main", said=True):
    row = review_log.study_row(
        answer_id=review_log.new_answer_id(),
        at="2026-12-02T00:00:00Z",
        surface=SURFACE,
        key=key,
        draw=draw_id,
        decision_id="20261120T120000-0123456789ab",
        said=said,
        needs="you" if said else None,
    )
    with review_log.writing(lab.base, SURFACE):
        review_log.append(lab.base, SURFACE, row, review_log.read_fold(lab.base, SURFACE)[1])


def lose(path):
    path.unlink()


def spoil(path):
    path.write_text("{")


def reorder(path):
    payload = json.loads(path.read_text())
    path.write_text(json.dumps({**payload, "turns": payload["turns"][::-1]}))


def leave(_path):
    pass


@pytest.mark.parametrize("harm", [lose, spoil, reorder, leave])
def test_an_abandoned_draw_blocks_nothing_and_gives_no_turn_back(lab, said, harm):
    train = in_half(label_budget.TRAIN, "abandon", 5)
    keys = lab.unlabelled(train)
    lab.labels({key: i % 2 == 0 for i, key in enumerate(keys)})
    for text in train[:4]:
        record(lab, text, conversation=TALK.format(1), question_version=2)
    assert draw(lab, said, 2) == 0
    drew = set(drawn(lab).turns)
    grade(lab, sorted(drew)[0])
    harm(study.draw_path(lab.base, "main"))
    record(lab, asked("move it", train[0]), conversation=TALK.format(1), question_version=5)
    held = drawn(lab).held
    assert study_draw.abandon(lab.base, "main", ask=lambda _prompt: "main", say=said.append) == 0
    assert any("1 blind grade" in line for line in said)
    found = drawn(lab)
    assert (found.code, found.faults, dict(found.turns), found.held) == ("ok", (), {}, held)
    open_work_data.require_sources(lab.base)
    assert not {row["key"] for row in build_set(lab.base).rows} & held
    study.draw_path(lab.base, "main").unlink(missing_ok=True)
    assert drawn(lab).held == held, "the log alone holds them"
    assert draw(lab, said, 1) == study_draw.REFUSED and "--id" in said[-1], "its name is used"
    assert draw(lab, said, 1, draw_id="next") == 0 and not set(drawn(lab).turns) & held
    assert study_draw.abandon(lab.base, "main", ask=lambda _prompt: "main", say=said.append) == study_draw.REFUSED
    assert "already" in said[-1]


@pytest.mark.parametrize("typed", ["", "yes", "Main", EOFError()])
def test_a_draw_is_given_up_only_by_typing_its_name(lab, said, typed):
    record(lab, "one turn that is long enough to be drawn")
    assert draw(lab, said, 1) == 0

    def ask(_prompt):
        if isinstance(typed, Exception):
            raise typed
        return typed

    assert study_draw.abandon(lab.base, "main", ask=ask, say=said.append) == study_draw.REFUSED
    assert "nothing was written" in said[-1] and len(drawn(lab).turns) == 1


def test_giving_up_a_healthy_draw_says_what_is_lost_before_it_asks(lab, said):
    for text in synthetic("healthy", 3):
        record(lab, text)
    assert draw(lab, said, 3) == 0
    grade(lab, sorted(drawn(lab).turns)[0])
    asked_after = []
    assert study_draw.abandon(lab.base, "main", ask=lambda _prompt: asked_after.extend(said) or "", say=said.append)
    told = " ".join(asked_after)
    assert "nothing is wrong with draw main" in told and "2 of its 3 turns are not graded yet" in told and "no undo" in told
    lose(study.draw_path(lab.base, "main"))
    said.clear()
    study_draw.abandon(lab.base, "main", ask=lambda _prompt: "", say=said.append)
    assert "nothing is wrong" not in " ".join(said) and "no undo" in " ".join(said)


def test_a_draw_nobody_recorded_can_be_given_up_and_an_unknown_one_cannot(lab, said):
    texts = synthetic("unrecorded", 2)
    for text in texts:
        record(lab, text)
    assert draw(lab, said, 2) == 0
    lab.path("data/agent-open-work-operator.jsonl").unlink()
    assert study_draw.abandon(lab.base, "main", ask=lambda _prompt: "main", say=said.append) == 0
    assert any("moved aside" in line for line in said), "0 grades here is not 0 grades"
    study.draw_path(lab.base, "main").unlink()
    assert drawn(lab).held == set(map(rows.state_key, texts)) and drawn(lab).code == "ok"
    for name in ("nope", "../up"):
        assert study_draw.abandon(lab.base, name, ask=lambda _prompt, name=name: name, say=said.append) == study_draw.REFUSED
    lab.path("study/draw-junk.json").write_text("{}")
    assert study_draw.abandon(lab.base, "junk", ask=lambda _prompt: "junk", say=said.append) == study_draw.REFUSED
    assert "which turns" in said[-1]


# -- what a drawn turn is kept from ----------------------------------------------------


def test_no_drawn_turn_trains_under_any_key_or_anyones_label(lab, said):
    train = in_half(label_budget.TRAIN, "fit", 6)
    keys = lab.unlabelled([*train, LONG])
    lab.labels({key: i % 2 == 0 for i, key in enumerate(keys)})
    for text in (*train[:3], FITTED):
        record(lab, text)
    before = build_set(lab.base)
    assert before.stats["unique"] == 7
    assert draw(lab, said, 4) == 0
    after = build_set(lab.base)
    assert after.stats["unique"] == 3 and {row["key"] for row in after.rows} == set(keys[3:6])


def test_no_model_labels_a_drawn_turn_even_one_exported_after_the_draw(lab, said):
    texts = synthetic("teach", 3)
    for text in (*texts[:2], FITTED):
        record(lab, text)
    assert draw(lab, said, 3) == 0
    exported = {rows.state_key(text): text for text in (*texts, LONG)}
    assert open_work_data.drawn_exports(lab.base, exported) == {*map(rows.state_key, texts[:2]), rows.state_key(LONG)}
    todo = open_work_data.label_todo(
        exported, {}, open_work_data.drawn_exports(lab.base, exported), teacher="sonnet", question_version=1
    )
    assert [row["key"] for row in todo] == [rows.state_key(texts[2])]


def test_the_local_teacher_is_never_asked_about_a_drawn_turn(lab, said):
    drawn_one, exported, free = synthetic("kappa", 3)
    record(lab, drawn_one)
    record(lab, asked("move it", exported), question_version=5)
    assert draw(lab, said, 2) == 0
    keys = lab.unlabelled([drawn_one, exported, free])
    lab.labels(dict.fromkeys(keys, True))
    lab.operator(keys[0])
    found = teacher_local.select(lab.base)
    assert found.keys == [keys[2]] and found.sonnet.keys() == {keys[2]} and not found.operator


# -- the command -------------------------------------------------------------------------


def test_the_command_draws_and_refuses_with_its_exit_code(lab, monkeypatch, capsys):
    for text in synthetic("cli", 6):
        record(lab, text)
    lab.path("data/x")
    monkeypatch.setattr(study_draw, "session_ledger", nobody)
    monkeypatch.setattr(cli, "base_dir", lambda create=True: lab.base)
    assert cli.main(["study", "draw", "--n", "4", "--dry-run"]) == 0 and not study.study_dir(lab.base).exists()
    assert cli.main(["study", "draw", "--n", "4", "--seed", "s"]) == 0
    assert cli.main(["study", "draw", "--n", "4", "--seed", "s"]) == study_draw.REFUSED
    monkeypatch.setattr("builtins.input", lambda _prompt: "main")
    assert cli.main(["study", "abandon", "main"]) == 0
    monkeypatch.setattr(cli, "base_dir", lambda create=True: None)
    monkeypatch.setattr(cli, "tighten", lambda base: None)
    assert cli.main(["study", "draw", "--dry-run"]) == study_draw.REFUSED, "no store on this machine"
    out = capsys.readouterr().out
    assert "6 live turns that ended by" in out and "4 turns → study/draw-main.json · seed s" in out
