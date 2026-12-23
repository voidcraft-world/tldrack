"""The blind study: what a draw is, what its card may say, and every path a drawn turn leaves. Synthetic trees only."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from collections import Counter
from datetime import datetime, timezone

import pytest

from laya_bridge import files, lab_files, label_budget, paths, review_data, review_log, rows, signals, study, turns
from laya_bridge.envelope import Refusal
from laya_bridge.plugin import LayaPlugin

from conftest import in_half
from test_contract import run_node
from test_rack_door import RACK_HEADERS
from test_review_data import SURFACE, keys_of, operator, pick_where, public_golden, record, snap, strata  # noqa: F401
from test_review_routes import assert_refusal, get, post

#: Everything that would tell the operator what somebody or something else made of a turn.
FORBIDDEN = [
    "p",
    "threshold",
    "done_threshold",
    "reference",
    "reference_open",
    "sonnet",
    "laya",
    "golden",
    "decision",
    "decision_id",
    "stratum",
    "held_out",
    "edge",
    "challenger",
    "wave",
    "mark",
    "band",
    "model",
    "checkpoint",
    "why",
    "by",
    "answers",
    "operator",
]


def drawn(tree, texts, *, draw_id="first", seed="seed-1", also=None, drawn_at="2026-12-01T00:00:00Z"):
    """A draw over `texts`, which must have a live verdict: the file `laya-lab study draw` writes."""
    live = dict(snap(tree).items.recent)
    keys = study.ordered(keys_of(texts), seed)
    turns = [study.drawn_turn(key, live[key], (also or {}).get(key, ())) for key in keys]
    ended = study.ended_before(datetime.strptime(drawn_at, "%Y-%m-%dT%H:%M:%SZ"))
    payload = study.draw_payload(draw_id, SURFACE, seed, drawn_at, ended, len(live), {"graded": 0}, turns)
    data = json.dumps(payload).encode()
    tree.path(f"study/draw-{draw_id}.json").write_bytes(data)
    named = [key for turn in turns for key in (turn["key"], *turn["also"])]
    tree.path("data/x")
    with review_log.writing(tree.base, SURFACE):
        current = review_log.read_fold(tree.base, SURFACE)[1]
        logged = review_log.draw_rows(at=drawn_at, surface=SURFACE, draw=draw_id, digest=study.digest_of(data), keys=named)
        review_log.append_many(tree.base, SURFACE, logged, current)
    return keys


TALK, OTHER_TALK = "0f9d1c1e-0000-4000-8000-000000000001", "0f9d1c1e-0000-4000-8000-000000000002"


def asked(request, reply):
    """The same turn as question versions 3 and up judge it: its request ahead of its reply."""
    return f"Request: {request}\n\nReply: {reply}"


def fields(value):
    """Every field name anywhere in a JSON value."""
    if isinstance(value, dict):
        return set(value) | {name for each in value.values() for name in fields(each)}
    return {name for each in value for name in fields(each)} if isinstance(value, list) else set()


@pytest.fixture
def plugin(tree, fake_runtime):
    tree.path("data/x")
    return LayaPlugin(context=None, runtime=fake_runtime, params_dir=lambda: tree.base)


# -- the draw --------------------------------------------------------------------


def test_the_order_is_the_seeds_alone():
    keys = [rows.state_key(f"turn {i}") for i in range(400)]
    first = study.ordered(keys, "a")
    assert first == study.ordered(reversed(keys), "a") and sorted(first) == sorted(keys), "the pool's order has no say"
    assert first != study.ordered(keys, "b")
    fewer = [key for key in keys if key != first[3]]
    assert study.ordered(fewer, "a") == [key for key in first if key != first[3]], "a turn that leaves moves no other"


def test_a_draw_file_is_taken_whole_or_not_at_all(tree):
    texts = pick_where("whole", 3)
    for text in texts:
        record(tree, text, 0.9)
    drawn(tree, texts)
    path = study.draw_path(tree.base, "first")
    good = json.loads(path.read_text())
    assert study.read(tree.base, SURFACE).code == files.OK and study.parse_draw(path.read_bytes()) == good
    turn = good["turns"][0]
    broken = [
        {**good, "v": 2},
        {**good, "n": 2},
        {**good, "pool": 2},
        {**good, "turns": []},
        {**good, "turns": [{**turn, "p": 0.9}, *good["turns"][1:]]},
        {**good, "turns": [{**turn, "read": {"p": 0.9}}, *good["turns"][1:]]},
        {**good, "turns": [turn, turn, good["turns"][2]]},
        {**good, "turns": [{**turn, "also": [good["turns"][1]["key"]]}, *good["turns"][1:]]},
        {**good, "turns": [{**turn, "text": " "}, *good["turns"][1:]]},
    ]
    assert [study.parse_draw(json.dumps(each).encode()) for each in broken] == [None] * len(broken)
    assert study.parse_draw(b"{") is None
    path.write_text(json.dumps(broken[4]))
    os.utime(path, ns=(1, 1))
    held = study.read(tree.base, SURFACE)
    assert held.code == study.CHANGED and held.held == set(keys_of(texts)) and not held.turns
    assert review_data.sources(snap(tree))["study"] == study.CHANGED, "the deck says the file is not the one drawn"


def test_a_draw_of_another_surface_is_not_this_ones(tree):
    [text] = pick_where("one surface", 1, sample=True)
    record(tree, text, 0.9)
    drawn(tree, [text])
    [path] = study.study_dir(tree.base).iterdir()
    payload = {**json.loads(path.read_text()), "id": "other", "surface": "another"}
    path.with_name("draw-other.json").write_text(json.dumps(payload))
    found = study.read(tree.base, SURFACE)
    assert found.code == "ok" and not found.faults and found.held == set(keys_of([text]))


def test_no_study_is_not_a_missing_source(tree):
    assert study.read(tree.base, SURFACE) == study.NONE
    assert "study" not in review_data.sources(snap(tree)) and review_data.study_stats(snap(tree)) is None


def test_a_draw_whose_name_is_not_its_id_is_refused(tree):
    [text] = pick_where("named", 1)
    record(tree, text, 0.9)
    drawn(tree, [text])
    study.draw_path(tree.base, "first").rename(study.draw_path(tree.base, "second"))
    found = study.read(tree.base, SURFACE)
    assert found.faults == (("second", study.UNRECORDED), ("first", study.LOST)) and not found.turns
    assert found.held == {rows.state_key(text)}


# -- it fails closed -------------------------------------------------------------------


def lose(path):
    path.unlink()


def link_the_folder(path):
    elsewhere = path.parent.rename(path.parent.with_name("elsewhere"))
    path.parent.symlink_to(elsewhere, target_is_directory=True)


def spoil(path):
    path.write_text("{")


def reorder(path):
    payload = json.loads(path.read_text())
    payload["turns"].reverse()
    path.write_text(json.dumps(payload))


@pytest.mark.parametrize(
    "harm,code",
    [(lose, study.LOST), (link_the_folder, study.LOST), (spoil, study.CHANGED), (reorder, study.CHANGED)],
)
def test_a_draw_whose_file_is_not_the_one_drawn_deals_nothing_and_holds_everything(tree, plugin, harm, code):
    """The log remembers which turns were drawn, so nothing done to the file brings one back with its mark."""
    texts = in_half(label_budget.TRAIN, "harm", 3)
    tree.register(train_texts=[])
    for text in texts:
        record(tree, text, 0.9, conversation=TALK)
    keys = drawn(tree, texts)
    harm(study.draw_path(tree.base, "first"))
    again = asked("move the tables", texts[0])
    record(tree, again, 0.9, conversation=TALK, version=5)
    held = {*keys, rows.state_key(again)}
    view = snap(tree)
    assert view.items.study.held == held and view.items.recent == [] and strata(view) == {}
    body = blind_queue(tree, plugin)
    assert body["studies"] == [] and body["sources"]["study"] == code
    [stats] = body["surfaces"]
    assert stats["study"] == {
        "total": 0,
        "graded": 0,
        "skipped": 0,
        "remaining": 0,
        "last_answer_id": None,
        "faults": [{"draw": "first", "code": code}],
    }
    assert label_budget.read(tree.base, SURFACE).study == held
    clean = review_data.clean_label_rows(tree.base, SURFACE, dict.fromkeys(held, True))
    assert (clean.rows, clean.excluded["study"]) == ([], 4)
    digests = [rows.state_digest(text) for text in (*texts, again)]
    assert plugin.study_holds(digests) == set(digests)
    assert_refusal(get(plugin, "/review/item", key=keys[0], surface=SURFACE), 409, "study_held")
    assert_refusal(post(plugin, "/review/study", {"surface": SURFACE, "key": keys[0], "open": None}), 409, "not_drawn")


def test_a_file_the_log_never_heard_of_deals_nothing_and_is_held(tree):
    texts = pick_where("unlogged", 2)
    for text in texts:
        record(tree, text, 0.9)
    drawn(tree, texts)
    review_log.operator_path(tree.base, SURFACE).unlink()  # moved aside, say, once it was full
    found = study.read(tree.base, SURFACE)
    assert (found.faults, found.turns) == ((("first", study.UNRECORDED),), {}) and found.held == set(keys_of(texts))


def test_an_operator_log_that_cannot_be_read_is_not_no_study(tree):
    [text] = pick_where("log", 1)
    record(tree, text, 0.9)
    drawn(tree, [text])
    path = review_log.operator_path(tree.base, SURFACE)
    path.rename(path.with_name("moved.jsonl"))
    path.symlink_to(path.with_name("moved.jsonl"))
    found = study.read(tree.base, SURFACE)
    assert found.code == study.UNRECORDED and found.held == {rows.state_key(text)} and not found.turns
    study.draw_path(tree.base, "first").unlink()
    assert study.read(tree.base, SURFACE).code == files.REFUSED


def test_one_lost_draw_leaves_the_others_dealing(tree):
    one, two = pick_where("two draws", 2)
    record(tree, one, 0.9)
    record(tree, two, 0.9)
    [kept] = drawn(tree, [one])
    [gone] = drawn(tree, [two], draw_id="second")
    study.draw_path(tree.base, "second").unlink()
    view = snap(tree)
    assert view.drawn == [kept] and view.items.study.held == {kept, gone}


def test_a_draw_is_recorded_in_rows_of_a_bounded_size_and_no_undo_takes_one_back(tree):
    keys = [rows.state_key(f"turn {i}") for i in range(3 * review_log.KEYS_PER_ROW)]
    written = review_log.draw_rows(at="2026-12-01T00:00:00Z", surface=SURFACE, draw="main", digest="d" * 64, keys=keys)
    assert [row["part"] for row in written] == [1, 2, 3] and {row["parts"] for row in written} == {3}
    assert max(len(json.dumps(row)) for row in written) < review_log.ROW_MAX_BYTES
    undo = review_log.undo_row(answer_id=written[0]["answer_id"], at="2026-12-01T00:01:00Z", surface=SURFACE)
    assert review_log.fold([*written, undo]).draws == {"main": review_log.DrawRecord("d" * 64, frozenset(keys), True)}
    assert not review_log.fold(written[1:]).draws["main"].whole, "a row lost is a draw nobody can check"
    other = review_log.draw_rows(at="2026-12-01T00:00:00Z", surface=SURFACE, draw="main", digest="e" * 64, keys=["f" * 16])
    both = review_log.fold([*written, *other]).draws["main"]
    assert not both.whole and both.keys == {*keys, "f" * 16}
    for bad in ({"digest": "d"}, {"keys": []}, {"keys": ["golden:one"]}, {"part": 4}, {"draw": "../up"}):
        assert review_log.fold([{**written[0], **bad}]).bad_lines == 1


def test_a_draw_counts_from_its_last_row_and_a_grade_says_it_once_had_one():
    keys = [rows.state_key(f"turn {i}") for i in range(2 * review_log.KEYS_PER_ROW)]
    said = {"at": "2026-12-01T00:00:00Z", "surface": SURFACE, "draw": "main"}
    first, last = review_log.draw_rows(digest="d" * 64, keys=keys, **said)
    assert review_log.fold([first]).draws == {}
    grade = {"answer_id": review_log.new_answer_id(), "key": keys[0], "decision_id": None, "said": None, "needs": None}
    graded = review_log.fold([first, review_log.study_row(**said, **grade)]).draws["main"]
    assert graded == review_log.DrawRecord("d" * 64, frozenset(first["keys"]), False)
    again = review_log.draw_rows(digest="e" * 64, keys=keys, **said)
    assert review_log.fold([first, *again, review_log.study_row(**said, **grade)]).draws["main"].whole
    one, two = review_log.abandon_rows(keys=keys, **said)
    assert not review_log.fold([first, last, one]).draws["main"].abandoned
    assert review_log.fold([one, two]).draws == {"main": review_log.DrawRecord("", frozenset(keys), False, abandoned=True)}
    undo = review_log.undo_row(answer_id=two["answer_id"], at=said["at"], surface=SURFACE)
    assert review_log.fold([first, last, one, two, undo]).draws["main"].abandoned, "no undo"


@pytest.mark.parametrize("lost", [False, True])
def test_an_abandoned_draw_is_dealt_no_more_and_its_turns_stay_held(tree, plugin, lost):
    texts = pick_where("given up", 3)
    for text in texts:
        record(tree, text, 0.9, conversation=TALK)
    keys = drawn(tree, texts)
    path = study.draw_path(tree.base, "first")
    if lost:
        path.unlink()
    record(tree, asked("move it", texts[0]), 0.9, conversation=TALK, version=5)
    later = rows.state_key(asked("move it", texts[0]))
    assert study.keys_of_draw(tree.base, SURFACE, "first") == {*keys, later}
    assert study.keys_of_draw(tree.base, SURFACE, "nope") == frozenset()
    with review_log.writing(tree.base, SURFACE):
        given_up = review_log.abandon_rows(at="2026-12-02T00:00:00Z", surface=SURFACE, draw="first", keys=[*keys, later])
        review_log.append_many(tree.base, SURFACE, given_up, review_log.read_fold(tree.base, SURFACE)[1])
    found = study.read(tree.base, SURFACE)
    assert (found.code, found.faults, dict(found.turns)) == ("ok", (), {}) and found.held == {*keys, later}
    body = blind_queue(tree, plugin)
    assert body["studies"] == [] and body["surfaces"][0]["study"] is None
    assert_refusal(post(plugin, "/review/study", {"surface": SURFACE, "key": keys[0], "open": False}), 409, "not_drawn")
    assert get(plugin, "/review/recent")[1]["rows"] == []


def test_a_row_after_a_torn_one_is_a_row_of_its_own(tree):
    keys = [rows.state_key("one turn")]
    path = tree.path("data/x").with_name(review_log.operator_path(tree.base, SURFACE).name)
    for before in (b"", b'{"op": "dr'):
        path.write_bytes(before)
        with review_log.writing(tree.base, SURFACE):
            written = review_log.abandon_rows(at="2026-12-02T00:00:00Z", surface=SURFACE, draw="main", keys=keys)
            review_log.append_many(tree.base, SURFACE, written, review_log.read_fold(tree.base, SURFACE)[1])
        assert review_log.read_fold(tree.base, SURFACE)[1].draws["main"].abandoned


# -- a drawn key leaves every other lane ---------------------------------------------


def test_a_drawn_key_is_in_no_lane_no_band_no_wave_and_no_recent_row(tree):
    """One text for every ledger lane, and a Sonnet-labelled one: drawn, none has a card left."""
    talk = "0f9d1c1e-0000-4000-8000-000000000001"
    flagged, near, low, quiet = pick_where("lane", 4)
    [member] = pick_where("member", 1, live=True)
    [labelled] = pick_where("labelled", 1, sample=True)
    for text, p in ((flagged, 0.95), (near, 0.72), (low, 0.05), (quiet, 0.5), (member, 0.9), (labelled, 0.9)):
        record(tree, text, p, conversation=talk, subject="vc-7")
    tree.unlabelled([labelled])
    tree.labels({rows.state_key(labelled): True})
    everything = [flagged, near, low, quiet, member, labelled]
    assert len(strata(snap(tree))) == 6
    keys = drawn(tree, everything[:-1])
    view = snap(tree)
    assert strata(view) == {rows.state_key(labelled): "sample"}, "what was not drawn is dealt as before"
    keys += drawn(tree, [labelled], draw_id="second", drawn_at="2026-12-02T00:00:00Z")
    view = snap(tree)
    assert strata(view) == {} and view.items.recent == [] and view.waves == {}
    assert view.drawn == keys, "dealt in the draw's order"
    assert not any(view.remaining.values()), "and in no other lane"
    assert [review_data.card(view, key) for key in keys] == [None] * 6
    assert review_data.queue(view, 50) == [] and review_data.queue(view, 50, "study") == []
    assert all(review_data.band_waiting(view, band) == [] for band in review_data.BANDS)
    stats = review_data.stats(view, tree.base)
    assert stats["to_review"] == 0 and stats["precision"]["pool"] == 0 and stats["recall_est"]["n_flagged"] == 0
    assert review_data.recent_rows(view, 50)[0] == []


def test_a_drawn_turn_is_held_under_its_other_key_too(tree):
    """A long hand-off's export key carries Sonnet's label: the same turn, one key over, would show it."""
    [state] = pick_where("fitted", 1)
    [export] = pick_where("the whole message", 1, sample=True)
    record(tree, state, 0.9)
    [twin] = tree.unlabelled([export])
    tree.labels({twin: True})
    assert twin in strata(snap(tree))
    [key] = drawn(tree, [state], also={rows.state_key(state): [twin]})
    view = snap(tree)
    assert strata(view) == {} and view.items.study.held == {key, twin}
    assert view.drawn == [key], "one turn, dealt once"
    assert review_data.study_card(view, "f" * 16) is None


def test_the_first_lane_is_the_study():
    assert review_data.STRATA[0] == review_data.STUDY_STRATUM
    assert review_data.STUDY_STRATUM not in review_data.TO_REVIEW, "a study is not a backlog to clear"


# -- one turn, several keys: after the draw --------------------------------------------


def test_a_turn_judged_again_after_the_draw_is_held_under_its_new_key(tree, plugin):
    """A new question version asks about the same closing as another state: another key, with its own p."""
    [reply] = in_half(label_budget.TRAIN, "again", 1)
    tree.register(train_texts=[])
    record(tree, reply, 0.9, conversation=TALK)
    [key] = drawn(tree, [reply])
    again = asked("move the tables", reply)
    decision = record(tree, again, 0.2, conversation=TALK, version=5)
    twin = rows.state_key(again)
    operator(tree, twin, "flip")  # what a door without this rule would have written
    view = snap(tree)
    assert view.items.study.held == {key, twin} and view.items.recent == [] and strata(view) == {}
    assert view.drawn == [key], "one turn, dealt once"
    assert label_budget.read(tree.base, SURFACE).half(twin) == label_budget.RESERVE
    clean = review_data.clean_label_rows(tree.base, SURFACE, {twin: True})
    assert (clean.rows, clean.excluded["study"]) == ([], 1)
    assert review_data.promotion_candidates(tree.base, "agent-open-work") == []
    assert plugin.study_holds([rows.state_digest(again)]) == {rows.state_digest(again)}
    assert_refusal(get(plugin, "/review/item", key=twin, surface=SURFACE), 409, "study_held")
    assert_refusal(plugin.rack_grade({"decision_id": decision, "open": True}, RACK_HEADERS), 409, "study_held")


def test_another_turn_that_ends_on_the_same_words_is_not_held(tree):
    """The same reply in another conversation is another turn, and so is a longer reply with the same end."""
    [reply] = pick_where("same words", 1)
    record(tree, reply, 0.9, conversation=TALK)
    drawn(tree, [reply])
    elsewhere, longer = asked("another ask", reply), f"The first half is written. {reply}"
    record(tree, elsewhere, 0.9, conversation=OTHER_TALK, version=5)
    record(tree, longer, 0.9, conversation=TALK)
    assert {key for key, _meta in snap(tree).items.recent} == {rows.state_key(elsewhere), rows.state_key(longer)}


@pytest.mark.parametrize("harm", [False, True])
def test_a_drawn_turn_judged_again_under_a_newer_prompt_is_still_held(tree, plugin, harm):
    """`/model` is typed after the turn ended and the bridge judges it again: the last reply, beside the newest prompt."""
    [reply] = pick_where("newer prompt", 1)
    first, again = asked("move the tables", reply), asked("/model", reply)
    record(tree, first, 0.9, conversation=TALK, version=5)
    drawn(tree, [first])
    if harm:
        study.draw_path(tree.base, "first").unlink()
    record(tree, again, 0.9, conversation=TALK, version=5)
    record(tree, asked("/model", "Another reply."), 0.9, conversation=TALK, version=5)
    twin, other = rows.state_key(again), rows.state_key(asked("/model", "Another reply."))
    assert snap(tree).items.study.held == {rows.state_key(first), twin}
    assert [key for key, _meta in snap(tree).items.recent] == [other]
    assert plugin.study_holds([rows.state_digest(again)]) == {rows.state_digest(again)}
    assert study.keys_of_draw(tree.base, SURFACE, "first") == {rows.state_key(first), twin}


def test_an_export_made_after_the_draw_is_held_with_the_label_it_brings(tree):
    [reply] = pick_where("late export", 1, sample=True)
    state = asked("move the tables", reply)
    record(tree, state, 0.9, conversation=TALK, version=5)
    drawn(tree, [state])
    held = snap(tree).items.study
    assert held.holds(turns.said_text("e" * 16, reply)) and not held.holds(turns.said_text("e" * 16, "Another reply."))
    [export] = tree.unlabelled([reply])
    tree.labels({export: True})
    assert strata(snap(tree)) == {} and export in snap(tree).items.study.held


def test_undo_after_a_reload_finds_the_newest_sign_off(tree):
    """A claim signed again, on a rewritten text, is the newest row however early its first one was."""

    def signed(case, text_key, at):
        return review_log.signoff_row(
            answer_id=review_log.new_answer_id(),
            at=at,
            surface=SURFACE,
            case_id=case,
            batch="batch-1",
            signal="s",
            proposed=True,
            text_key=text_key,
            answer="agree",
        )

    first, between = signed("one", "a" * 16, "2026-12-01T00:00:00Z"), signed("two", "b" * 16, "2026-12-01T00:01:00Z")
    again = signed("one", "c" * 16, "2026-12-01T00:02:00Z")
    fold = review_log.fold([first, between, again])
    assert [row["answer_id"] for row in fold.signoffs.values()] == [between["answer_id"], again["answer_id"]]


# -- the card is blind ---------------------------------------------------------------


def blind_queue(tree, plugin):
    status, body = get(plugin, "/review/queue", stratum="study", limit="50")
    assert status == 200
    return body


def test_the_card_carries_the_text_its_time_and_the_answers_and_nothing_else(tree, plugin):
    [text] = pick_where("blind", 1)
    record(tree, text, 0.93, model="tldrack-agent-open-work", subject="vc-7")
    [key] = drawn(tree, [text])
    body = blind_queue(tree, plugin)
    assert body["cards"] == [] and body["retests"] == []
    [card] = body["studies"]
    assert card == {
        "item_id": f"{SURFACE}:study:{key}",
        "draw": "first",
        "key": key,
        "surface": SURFACE,
        "text": text,
        "text_chars": len(text),
        "truncated": False,
        "at": card["at"],
        "needs": ["you", "running", "read"],
        "read": None,
    }
    assert not fields(card) & set(FORBIDDEN)


@pytest.mark.parametrize("sonnet", [None, True, False])
def test_the_response_is_the_same_bytes_whatever_any_model_thought(tree, plugin, sonnet, tmp_path_factory, monkeypatch):
    """The strongest form of blind: Laya's p, the cut, the model and Sonnet's label all move, and the body does not."""
    from laya_bridge import review_data as data
    from conftest import Tree

    monkeypatch.setattr(data.rows, "utc_stamp", lambda now=None: "2026-12-02T00:00:00Z")
    monkeypatch.setattr("laya_bridge.ledger.secrets.token_hex", lambda n: "ab" * n)
    [text, plain] = pick_where("same", 2)
    bodies = []
    for p, threshold in ((0.02, 0.7), (0.98, 0.3)):
        other = Tree(tmp_path_factory.mktemp("store") / "laya")
        other.path("data/x")
        record(other, text, p, threshold=threshold)
        if sonnet is not None:
            other.unlabelled([text])
            other.labels({rows.state_key(text): sonnet})
        drawn(other, [text], drawn_at="2026-12-04T00:00:00Z")
        plugin._params_dir = lambda base=other.base: base
        bodies.append(json.dumps(blind_queue(other, plugin), sort_keys=True))
    assert bodies[0] == bodies[1] and text in bodies[0] and plain not in bodies[0]


def test_every_door_that_shows_or_takes_a_verdict_says_the_turn_is_held(tree, plugin):
    [text, free] = pick_where("door", 2)
    decision = record(tree, text, 0.9)
    record(tree, free, 0.9)
    [key] = drawn(tree, [text])
    assert_refusal(get(plugin, "/review/item", key=key, surface=SURFACE), 409, "study_held")
    answer = {"surface": SURFACE, "key": key, "answer": "agree", "reference_open": True}
    assert_refusal(post(plugin, "/review/answer", answer), 409, "study_held")
    assert_refusal(post(plugin, "/review/example", {"surface": SURFACE, "key": key, "great_example": True}), 409, "study_held")
    assert_refusal(plugin.rack_grade({"decision_id": decision, "open": True}, RACK_HEADERS), 409, "study_held")
    fold = review_log.read_fold(tree.base, SURFACE)[1]
    assert fold.rows == 1 and fold.draws.keys() == {"first"}, "nothing was recorded beside the draw itself"
    assert_refusal(get(plugin, "/review/item", key="0" * 16, surface=SURFACE), 409, "unknown_item")
    assert get(plugin, "/review/item", key=rows.state_key(free), surface=SURFACE)[0] == 200


def test_the_rack_is_told_which_states_are_held(tree, plugin):
    [text, free] = pick_where("rack", 2)
    record(tree, text, 0.9)
    record(tree, free, 0.9)
    digest, other = rows.state_digest(text), rows.state_digest(free)
    assert plugin.study_holds([digest, other]) == frozenset()
    drawn(tree, [text])
    assert plugin.study_holds([digest, other, None, 7]) == {digest}
    plugin._params_dir = lambda: None
    assert plugin.study_holds([digest]) == frozenset(), "no store, nothing held"


def test_recent_names_the_held_turns_and_says_nothing_of_their_marks(tree, plugin):
    texts = pick_where("held", 3)
    for i, text in enumerate(texts):
        at = datetime(2026, 11, 20, 10, i, tzinfo=timezone.utc)
        record(tree, text, 0.9, subject=f"vc-{i}", clock=lambda at=at: at)
    keys = drawn(tree, texts[:2])
    body = get(plugin, "/review/recent")[1]
    assert [row["key"] for row in body["rows"]] == [rows.state_key(texts[2])]
    assert [row["subject"] for row in body["held"]] == ["vc-1", "vc-0"], "newest first"
    assert not fields(body["held"]) & set(FORBIDDEN) and "text" not in fields(body["held"])
    assert [row["subject"] for row in get(plugin, "/review/recent", subject="vc-0")[1]["held"]] == ["vc-0"]
    late = str(int(datetime(2026, 11, 20, 10, 1, tzinfo=timezone.utc).timestamp()))
    assert [row["subject"] for row in get(plugin, "/review/recent", since=late)[1]["held"]] == ["vc-1"]
    assert get(plugin, "/review/recent", offset="1")[1]["held"] == [], "the first page only"
    post(plugin, "/review/study", {"surface": SURFACE, "key": keys[0], "open": None})
    assert {row["key"]: row["graded"] for row in get(plugin, "/review/recent")[1]["held"]} == {keys[0]: True, keys[1]: False}
    assert [row["key"] for row in get(plugin, "/review/recent", todo="1")[1]["held"]] == [keys[1]]


# -- the grade -----------------------------------------------------------------------


def test_a_blind_grade_is_its_own_row_and_moves_no_label_no_count_and_no_kappa(tree, plugin):
    texts = pick_where("grade", 5)
    for text in texts:
        record(tree, text, 0.9)
    keys = drawn(tree, texts)
    before = get(plugin, "/review/queue", limit="0")[1]["surfaces"][0]
    assert before["study"] == {"total": 5, "graded": 0, "skipped": 0, "remaining": 5, "last_answer_id": None, "faults": []}
    grades = [
        {"open": True, "needs": "you"},
        {"open": True, "needs": "running"},
        {"open": False, "needs": "read"},
        {"open": False},
    ]
    said = [post(plugin, "/review/study", {"surface": SURFACE, "key": key, **each})[1] for key, each in zip(keys, grades)]
    skipped = post(plugin, "/review/study", {"surface": SURFACE, "key": keys[4], "open": None})[1]
    assert all(out["ok"] for out in [*said, skipped]) and skipped["study"]["open"] is None
    stats = skipped["stats"]
    assert stats["study"] == {
        "total": 5,
        "graded": 4,
        "skipped": 1,
        "remaining": 0,
        "last_answer_id": skipped["study"]["answer_id"],
        "faults": [],
    }
    moved = {name for name in stats if stats[name] != before[name]}
    assert moved == {"study", "by_stratum"}, "no other number heard it"
    assert stats["by_stratum"]["study"] == {"reviewed": 5, "remaining": 0, "open": 0}
    fold = review_log.read_fold(tree.base, SURFACE)[1]
    assert not fold.labels and not fold.skipped and not fold.live and set(fold.studies) == set(keys)
    row = fold.studies[keys[0]]
    assert (row["op"], row["blind"], row["draw"], row["needs"]) == ("study", True, "first", "you")
    assert "against" not in row and "laya" not in row and "stratum" not in row
    assert review_data.grade_of(fold.studies[keys[2]]) == "read"


def test_what_a_blind_grade_refuses(tree, plugin):
    [text, free] = pick_where("refuse", 2)
    record(tree, text, 0.9)
    record(tree, free, 0.9)
    [key] = drawn(tree, [text])
    good = {"surface": SURFACE, "key": key, "open": True, "needs": "you"}
    for bad in (
        {**good, "open": "yes"},
        {**good, "needs": "read"},
        {**good, "open": None},
        {**good, "answer": "agree"},
        {"surface": SURFACE, "key": key, "open": True},  # an OPEN that does not say which
        {**good, "surface": "nope"},
    ):
        assert_refusal(post(plugin, "/review/study", bad), 400, "bad_body")
    assert_refusal(post(plugin, "/review/study", {**good, "key": rows.state_key(free)}), 409, "not_drawn")
    first = post(plugin, "/review/study", good)[1]
    again = post(plugin, "/review/study", {**good, "open": False, "needs": "read"})
    assert_refusal(again, 409, "already_answered")
    assert again[1]["study"] == first["study"]


def test_undo_deals_the_drawn_turn_again_and_hands_back_no_card(tree, plugin):
    texts = pick_where("undo", 2)
    for text in texts:
        record(tree, text, 0.9)
    keys = drawn(tree, texts)
    heard = []
    plugin.watch_labels(heard.append)
    said = post(plugin, "/review/study", {"surface": SURFACE, "key": keys[0], "open": False})[1]
    assert [card["key"] for card in blind_queue(tree, plugin)["studies"]] == [keys[1]]
    out = post(plugin, "/review/undo", {"surface": SURFACE, "answer_id": said["study"]["answer_id"]})[1]
    assert (out["ok"], out["message"], out["answer"], out["card"]) == (True, "study grade undone", None, None)
    assert [card["key"] for card in blind_queue(tree, plugin)["studies"]] == keys
    assert heard == [], "a blind grade repaints no row: the rack would then show it beside the mark"
    twice = post(plugin, "/review/undo", {"surface": SURFACE, "answer_id": said["study"]["answer_id"]})
    assert_refusal(twice, 409, "already_undone")


# -- the budget ------------------------------------------------------------------------


def test_the_budget_holds_a_drawn_key_whatever_its_hash_and_whoever_labelled_it(tree):
    trains = in_half(label_budget.TRAIN, "budget", 2)
    [spent] = in_half(label_budget.RESERVE, "spent", 1)
    for text in trains:
        record(tree, text, 0.9)
    keys = drawn(tree, trains)
    budget = label_budget.read(tree.base, SURFACE)
    assert all(label_budget.drawn(key) == label_budget.TRAIN for key in keys), "their hash alone would train them"
    assert {budget.half(key) for key in keys} == {label_budget.RESERVE} and budget.reserve == set(keys)
    assert not any(budget.promotable(key) for key in keys)
    kept, held = budget.withhold([{"key": keys[0]}, {"state": trains[1]}, {"key": rows.state_key(spent)}])
    assert (len(kept), held) == (1, 2), "by its key or by its state, labelled by nobody"


def test_no_sweep_reads_a_drawn_key_under_anyones_label(tree):
    texts = pick_where("sweep", 3)
    tree.register(train_texts=[])
    tree.unlabelled(texts)
    for text in texts:
        record(tree, text, 0.9)
    for key in keys_of(texts):
        operator(tree, key)
    assert review_data.sweep_readiness(tree.base, SURFACE)["rows"] == 3
    payload_keys = keys_of(texts[:2])
    drawn(tree, texts[:2])
    clean = review_data.clean_label_rows(tree.base, SURFACE, dict.fromkeys(keys_of(texts), True))
    assert [key for key, _open, _text in clean.rows] == keys_of(texts[2:])
    assert clean.excluded["study"] == 2 and not clean.reserve & set(payload_keys)
    assert review_data.sweep_readiness(tree.base, SURFACE)["rows"] == 1


def test_no_flip_of_a_drawn_key_is_offered_for_promotion(tree):
    [text] = in_half(label_budget.TRAIN, "promote", 1)
    record(tree, text, 0.9)
    operator(tree, rows.state_key(text), "flip")
    assert review_data.promotion_candidates(tree.base, "agent-open-work") == [rows.state_key(text)]
    drawn(tree, [text])
    assert review_data.promotion_candidates(tree.base, "agent-open-work") == []


# -- the store --------------------------------------------------------------------------


def test_a_draw_file_left_open_is_tightened(tree):
    [text] = pick_where("mode", 1)
    record(tree, text, 0.9)
    drawn(tree, [text])
    path = study.draw_path(tree.base, "first")
    path.chmod(0o644)
    assert f"study/{path.name}" in files.tighten_params(tree.base) and path.stat().st_mode & 0o777 == 0o600


# -- the signals' sign-off ---------------------------------------------------------------


def suite(n=60, batch="batch-1", *, flip=(), provisional=True, prefix="signal-case"):
    """`n` invented cases, each labelled for every signal."""
    tags = (["provisional"] if provisional else []) + [batch]
    return [
        {
            "id": f"{prefix}-{i}",
            "state": {"hand_off": f"The {prefix} number {i} finished and the notes are ready."},
            "labels": {name: ((i + at) % 3 == 0) != ((i, name) in flip) for at, name in enumerate(signals.SIGNALS)},
            "tags": tags,
            "why": "invented",
        }
        for i in range(n)
    ]


def write_suite(cases):
    path = signals.suite_path()
    path.write_text("# invented\n" + "".join(json.dumps(case) + "\n" for case in cases))


def test_a_sample_is_forty_different_texts_asked_one_signal_each(public_golden):  # noqa: F811
    write_suite(suite())
    cases, code = signals.read_cases()
    [batch] = signals.standing(cases, {})
    assert code == files.OK and batch.size == 60 * len(signals.SIGNALS) and len(batch.sample) == 40
    assert batch.sample == signals.standing(list(reversed(cases)), {})[0].sample, "the file's order has no say"
    assert len({claim.case.text_key for claim in batch.sample}) == 40
    asked = Counter(claim.signal for claim in batch.sample)
    assert asked.keys() == signals.SIGNALS.keys() and set(asked.values()) == {3, 4}
    assert {claim.proposed for claim in batch.sample} == {True, False}
    drawn = lab_files.batch_sample("batch-1", [{"id": case.id, "expected": False, "tags": []} for case in cases])
    assert sorted(claim.case.id for claim in batch.sample) == list(drawn), "the golden suite's own rule drew them"
    assert batch.state == "pending" and batch.wire()["bound"] is None


def test_a_text_two_cases_share_is_asked_once_and_its_request_makes_it_another(public_golden, monkeypatch):  # noqa: F811
    first, second, third = suite(3)
    second["state"] = dict(first["state"])
    third["state"] = {**first["state"], "request": "Write the notes"}
    monkeypatch.setattr(lab_files, "BATCH_SAMPLE", 2)
    write_suite([first, second, third])
    [batch] = signals.standing(signals.read_cases()[0], {})
    assert sorted(claim.case.id for claim in batch.sample) == [first["id"], third["id"]]
    cards = [signals.claim_card(claim, SURFACE) for claim in batch.sample]
    assert {card["request"] for card in cards} == {None, "Write the notes"}


def test_the_lane_deals_the_sign_off_and_every_agree_accepts_the_batch(tree, plugin, public_golden):  # noqa: F811
    write_suite(suite())
    body = blind_queue(tree, plugin)
    assert body["studies"] == [] and len(body["signoffs"]) == 40
    assert get(plugin, "/review/queue", limit="50")[1]["signoffs"] == [], "no other deal carries one"
    card = body["signoffs"][0]
    assert set(card) == {"item_id", "surface", "case_id", "batch", "signal", "question", "proposed", "request", "text"}
    assert card["question"] == signals.SIGNALS[card["signal"]]
    claim = {name: card[name] for name in ("surface", "case_id", "signal", "proposed")}
    first = post(plugin, "/review/signoff", {**claim, "answer": "agree"})[1]
    assert first["signoff"]["answer"] == "agree" and first["stats"]["signoff"]["answered"] == 1
    assert first["stats"]["reviewed"] == 0, "a sign-off is no label"
    assert_refusal(post(plugin, "/review/signoff", {**claim, "answer": "flip"}), 409, "already_answered")
    undone = post(plugin, "/review/undo", {"surface": SURFACE, "answer_id": first["signoff"]["answer_id"]})[1]
    assert undone["message"] == "sign-off undone" and undone["stats"]["signoff"]["answered"] == 0
    for each in body["signoffs"]:
        asked = {name: each[name] for name in ("surface", "case_id", "signal", "proposed")}
        last = post(plugin, "/review/signoff", {**asked, "answer": "agree"})[1]
    [batch] = last["stats"]["signoff"]["batches"]
    assert (batch["state"], batch["agreed"], batch["flipped"]) == ("accepted", 40, 0) and batch["bound"] > 0
    assert blind_queue(tree, plugin)["signoffs"] == []


def test_one_flip_rejects_the_batch_and_the_rest_of_its_sample_is_still_dealt(tree, plugin, public_golden):  # noqa: F811
    write_suite(suite() + suite(45, "batch-2", prefix="other-case"))
    card = blind_queue(tree, plugin)["signoffs"][0]
    claim = {name: card[name] for name in ("surface", "case_id", "signal", "proposed")}
    out = post(plugin, "/review/signoff", {**claim, "answer": "flip"})[1]
    assert [batch["state"] for batch in out["stats"]["signoff"]["batches"]] == ["rejected", "pending"]
    assert out["stats"]["signoff"]["remaining"] == 39 + 40


def test_a_batch_of_fewer_than_forty_texts_is_not_dealt_and_never_accepted(tree, plugin, public_golden):  # noqa: F811
    """39 texts, one of them under two ids: 40 cases, and not 40 looks. One that lost its tag is no way round."""
    few = suite(39)
    write_suite([*few, {**few[0], "id": "signal-case-again"}, *suite(12, "batch-2", provisional=False, prefix="settled")])
    body = blind_queue(tree, plugin)
    assert body["signoffs"] == []
    for batch in body["surfaces"][0]["signoff"]["batches"]:
        assert (batch["state"], batch["sample"], batch["bound"]) == ("short", 0, None)
    claim = {"surface": SURFACE, "case_id": few[0]["id"], "signal": "asks_a_question"}
    proposed = few[0]["labels"]["asks_a_question"]
    assert_refusal(post(plugin, "/review/signoff", {**claim, "proposed": proposed, "answer": "agree"}), 409, "not_sampled")


def test_a_flip_rejects_its_batch_for_good(tree, plugin, public_golden):  # noqa: F811
    """Taken back, or its label mended under the old tag: the sample caught it, so the batch is rewritten."""
    cases = suite()
    write_suite(cases)
    card = blind_queue(tree, plugin)["signoffs"][0]
    claim = {name: card[name] for name in ("surface", "case_id", "signal", "proposed")}
    flipped = post(plugin, "/review/signoff", {**claim, "answer": "flip"})[1]["signoff"]["answer_id"]
    undone = post(plugin, "/review/undo", {"surface": SURFACE, "answer_id": flipped})[1]
    [batch] = undone["stats"]["signoff"]["batches"]
    assert (batch["state"], batch["flipped"], batch["bound"]) == ("rejected", 0, None)
    assert undone["message"] == "sign-off undone; the batch stays rejected"
    for each in blind_queue(tree, plugin)["signoffs"]:
        again = {name: each[name] for name in ("surface", "case_id", "signal", "proposed")}
        post(plugin, "/review/signoff", {**again, "answer": "agree"})
    [batch] = review_data.stats(snap(tree), tree.base)["signoff"]["batches"]
    assert (batch["state"], batch["agreed"]) == ("rejected", 40)
    for case in cases:
        case["tags"] = ["provisional", "batch-2"]
    write_suite(cases)
    [batch] = review_data.stats(snap(tree), tree.base)["signoff"]["batches"]
    assert (batch["batch"], batch["state"]) == ("batch-2", "pending"), "a new tag starts clean"


def test_a_full_log_says_how_its_study_and_its_sign_offs_come_along(tree, plugin, public_golden, monkeypatch):  # noqa: F811
    write_suite(suite())
    texts = pick_where("full", 2)
    for text in texts:
        record(tree, text, 0.9)
    keys = drawn(tree, texts)
    card = blind_queue(tree, plugin)["signoffs"][0]
    claim = {name: card[name] for name in ("surface", "case_id", "signal", "proposed")}
    answer_id = post(plugin, "/review/signoff", {**claim, "answer": "flip"})[1]["signoff"]["answer_id"]
    post(plugin, "/review/undo", {"surface": SURFACE, "answer_id": answer_id})
    post(plugin, "/review/study", {"surface": SURFACE, "key": keys[0], "open": True, "needs": "running"})
    path = review_log.operator_path(tree.base, SURFACE)
    monkeypatch.setattr(review_log, "LOG_CAP_BYTES", path.stat().st_size + 10)
    status, body = post(plugin, "/review/study", {"surface": SURFACE, "key": keys[1], "open": False})
    assert (status, body["code"]) == (413, "review_full")
    command = body["hint"].partition("then ")[2]
    assert command.endswith(f"> data/{path.name}"), "whole, not clipped"
    assert "inside data/" in body["hint"], "where the next draw reads its answers"
    moved = path.rename(path.with_name("moved.jsonl"))
    pick = shlex.split(command.partition(" <moved>")[0])
    path.write_bytes(subprocess.run([*pick, str(moved)], capture_output=True, check=True).stdout)
    said = review_data.stats(snap(tree), tree.base)
    assert (said["study"]["graded"], said["study"].get("faults", [])) == (1, [])
    assert said["signoff"]["batches"][0]["state"] == "rejected"


def test_a_sign_off_counts_only_for_the_claim_it_was_given_on(tree, plugin, public_golden):  # noqa: F811
    cases = suite()
    write_suite(cases)
    card = blind_queue(tree, plugin)["signoffs"][0]
    claim = {name: card[name] for name in ("surface", "case_id", "signal", "proposed")}
    assert_refusal(
        post(plugin, "/review/signoff", {**claim, "proposed": not card["proposed"], "answer": "agree"}), 409, "claim_changed"
    )
    sampled = {(each["case_id"], each["signal"]) for each in blind_queue(tree, plugin)["signoffs"]}
    outside = next((c["id"], name) for c in cases for name in signals.SIGNALS if (c["id"], name) not in sampled)
    unasked = {**claim, "case_id": outside[0], "signal": outside[1], "answer": "agree"}
    assert_refusal(post(plugin, "/review/signoff", unasked), 409, "not_sampled")
    assert_refusal(post(plugin, "/review/signoff", {**claim, "signal": "nope", "answer": "agree"}), 400, "bad_body")
    assert_refusal(post(plugin, "/review/signoff", {**claim, "answer": "skip"}), 400, "bad_body")
    post(plugin, "/review/signoff", {**claim, "answer": "agree"})
    fold = review_log.read_fold(tree.base, SURFACE)[1]
    assert signals.standing(signals.read_cases()[0], fold.signoffs)[0].agreed == 1
    for case in cases:
        if case["id"] == card["case_id"]:
            case["state"]["hand_off"] += " Rewritten."
    assert (
        signals.standing(signals.parse_suite("".join(json.dumps(c) + "\n" for c in cases).encode()), fold.signoffs)[0].agreed == 0
    )


def test_undo_after_a_reload_is_the_newest_sign_off_that_still_counts(tree, plugin, public_golden):  # noqa: F811
    """Signed, rewritten, signed again: UNDO takes the second. A sign-off on words no longer there is never offered."""
    cases = suite()
    write_suite(cases)
    first, second = blind_queue(tree, plugin)["signoffs"][:2]

    def sign(card):
        claim = {name: card[name] for name in ("surface", "case_id", "signal", "proposed")}
        return post(plugin, "/review/signoff", {**claim, "answer": "agree"})[1]["signoff"]["answer_id"]

    def offered():
        return review_data.stats(snap(tree), tree.base)["signoff"]["last_answer_id"]

    sign(first)
    other = sign(second)
    for case in cases:
        if case["id"] == first["case_id"]:
            case["state"]["hand_off"] += " Rewritten."
    write_suite(cases)
    assert offered() == other
    again = sign(next(c for c in blind_queue(tree, plugin)["signoffs"] if c["case_id"] == first["case_id"]))
    assert offered() == again
    post(plugin, "/review/undo", {"surface": SURFACE, "answer_id": again})
    assert offered() == other


def test_a_settled_batch_is_accepted_by_its_file_and_a_malformed_case_makes_no_claim(tree, plugin, public_golden):  # noqa: F811
    good = suite(40, provisional=False)
    odd = [
        {**good[0], "id": "no-batch", "tags": ["provisional"]},
        {**good[0], "id": "no-such-signal", "labels": {**good[0]["labels"], "asks_nicely": True}},
        {**good[0], "id": "a-signal-short", "labels": {"asks_a_question": True}},
        {**good[0], "id": "not-a-bool", "labels": {**good[0]["labels"], "asks_a_question": "yes"}},
        {**good[0], "id": "bad-request", "state": {**good[0]["state"], "request": 7}},
        {**good[0], "id": "too-long", "state": {"hand_off": "x" * (signals.TEXT_MAX + 1)}},
        {**good[0], "id": "no-text", "state": {"hand_off": " "}},
    ]
    write_suite(good + odd)
    [batch] = signals.standing(signals.read_cases()[0], {})
    assert batch.state == "accepted" and batch.size == 40 * len(signals.SIGNALS)
    assert blind_queue(tree, plugin)["signoffs"] == []


# -- the wire ------------------------------------------------------------------------------


def test_the_blind_lane_parses_as_the_schema_says_and_a_card_with_a_verdict_does_not(tree, plugin, public_golden):  # noqa: F811
    write_suite(suite())
    texts = pick_where("wire", 3)
    for text in texts:
        record(tree, text, 0.9, subject="vc-7", conversation="0f9d1c1e-0000-4000-8000-000000000001")
    keys = drawn(tree, texts)
    queue = blind_queue(tree, plugin)
    grade = {"surface": SURFACE, "key": keys[0], "open": True, "needs": "running"}
    skip = {"surface": SURFACE, "key": keys[1], "open": None}
    said = [post(plugin, "/review/study", body)[1] for body in (grade, skip, grade)]
    card = queue["signoffs"][0]
    claim = {**{name: card[name] for name in ("surface", "case_id", "signal", "proposed")}, "answer": "flip"}
    signed = [post(plugin, "/review/signoff", body)[1] for body in (claim, claim)]
    undone = post(plugin, "/review/undo", {"surface": SURFACE, "answer_id": said[1]["study"]["answer_id"]})[1]
    log = [json.loads(line) for line in review_log.operator_path(tree.base, SURFACE).read_text().splitlines()]
    assert [row["op"] for row in log] == ["draw", "study", "study", "signoff", "undo"]
    [given_up] = review_log.abandon_rows(at=log[0]["at"], surface=SURFACE, draw="main", keys=keys)
    out = run_node(
        {
            "accept": {
                "queue": [queue, get(plugin, "/review/queue")[1]],
                "recent": [get(plugin, "/review/recent")[1]],
                "study": said,
                "study_request": [grade, skip],
                "signoff": signed,
                "signoff_request": [claim],
                "result": [
                    undone,
                    post(
                        plugin, "/review/answer", {"surface": SURFACE, "key": keys[0], "answer": "agree", "reference_open": True}
                    )[1],
                ],
                "operator": [*log, given_up],
            },
            "refuse": {
                "queue": [{**queue, "studies": [{**queue["studies"][0], name: 0.9}]} for name in ("p", "laya", "stratum")],
                "study_request": [{**grade, "needs": "read"}, {**grade, "answer": "agree"}],
                "operator": [
                    {**log[1], "blind": False},
                    {**log[1], "against": {"by": "english", "open": True}},
                    {**log[3], "answer": "skip"},
                    {**log[0], "part": 2},
                    {**log[0], "digest": "main"},
                    {**log[3], "batch": "main"},
                    {**given_up, "part": 2},
                ],
            },
        }
    )
    assert out["failures"] == [] and out["refused"] == [True] * 12


def test_the_names_the_two_languages_share(tree):
    out = run_node({"accept": {}, "refuse": {}})["enums"]
    assert out["study"] == {
        "stratum": review_data.STUDY_STRATUM,
        "answers": list(signals.ANSWERS),
        "log": list(review_log.SIGNOFF_ANSWERS),
    }
    assert all(review_log.SIGNAL.fullmatch(name) and len(question) <= 200 for name, question in signals.SIGNALS.items())
    assert (review_log.DRAW_ID.pattern, review_log.KEY.pattern) == (study.DRAW_ID.pattern, study.KEY.pattern)
    assert paths.STUDY_DIRNAME == "study"


# -- what the lane refuses, and what a study folder may hold ----------------------------------


GRADE = {"surface": SURFACE, "key": "0" * 16, "open": True, "needs": "you"}
CLAIM = {"surface": SURFACE, "case_id": "case-1", "signal": next(iter(signals.SIGNALS)), "proposed": True, "answer": "agree"}


@pytest.mark.parametrize(("route", "body"), [("/review/study", GRADE), ("/review/signoff", CLAIM)])
def test_no_store_and_a_busy_log_record_nothing(tree, plugin, public_golden, monkeypatch, route, body):  # noqa: F811
    write_suite([])

    def busy(base, surface):
        raise Refusal(409, "busy", "Another answer is being written")

    monkeypatch.setattr(review_log, "writing", busy)
    assert_refusal(post(plugin, route, body), 409, "busy")
    plugin._params_dir = lambda: None
    assert_refusal(post(plugin, route, body), 503, "params_unavailable")
    assert not review_log.operator_path(tree.base, SURFACE).exists()


@pytest.mark.parametrize("bad", [{"case_id": "../up"}, {"case_id": 7}, {"proposed": "yes"}, {"surface": "nope"}, {"key": "x"}])
def test_a_malformed_sign_off_is_refused_before_anything_is_read(plugin, bad):
    assert_refusal(post(plugin, "/review/signoff", {**CLAIM, **bad}), 400, "bad_body")


def test_a_study_folder_holds_only_what_is_named_as_a_draw(tree):
    folder = tree.path("study/notes.txt").parent
    (folder / "notes.txt").write_text("not a draw")
    (folder / ".draw-main.json.ab12").write_text("a scratch file of a writer that was stopped")
    assert study.read(tree.base, SURFACE) == study.NONE, "strays are no study, and hold nothing back"
    with pytest.raises(ValueError):
        study.draw_path(tree.base, "../up")


def test_a_study_folder_that_cannot_be_listed_is_refused_not_missing(tree):
    folder = tree.path("study/x").parent
    folder.chmod(0o000)
    try:
        assert study.read(tree.base, SURFACE).code == files.REFUSED
    finally:
        folder.chmod(0o700)


def test_a_study_that_cannot_be_asked_holds_nothing_and_says_so(plugin):
    def boom():
        raise RuntimeError("no folder")

    said = []
    plugin._params_dir, plugin._log = boom, said.append
    assert plugin.study_holds(["0" * 64]) == frozenset()
    assert said == ["[laya] the study draws could not be read (RuntimeError)"]
