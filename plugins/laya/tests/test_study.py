"""The blind study: what a draw is, what its card may say, and every path a drawn turn leaves. Synthetic trees only."""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import datetime, timezone

import pytest

from laya_bridge import files, lab_files, label_budget, paths, review_data, review_log, rows, signals, study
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
    payload = study.draw_payload(draw_id, SURFACE, seed, drawn_at, len(live), {"graded": 0}, turns)
    tree.path(f"study/draw-{draw_id}.json").write_text(json.dumps(payload))
    return keys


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
    assert held.code == files.REFUSED and not held.held
    assert review_data.sources(snap(tree))["study"] == files.REFUSED, "the deck says the file did not read"


def test_no_study_is_not_a_missing_source(tree):
    assert study.read(tree.base, SURFACE) == study.NONE
    assert "study" not in review_data.sources(snap(tree)) and review_data.study_stats(snap(tree)) is None


def test_a_draw_whose_name_is_not_its_id_is_refused(tree):
    [text] = pick_where("named", 1)
    record(tree, text, 0.9)
    drawn(tree, [text])
    study.draw_path(tree.base, "first").rename(study.draw_path(tree.base, "second"))
    assert study.read(tree.base, SURFACE).code == files.REFUSED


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
    assert view.items.study.turn_of(twin) is view.items.study.turn_of(key) is not None
    assert view.items.study.turn_of("f" * 16) is None
    assert review_data.study_card(view, "f" * 16) is None


def test_the_first_lane_is_the_study():
    assert review_data.STRATA[0] == review_data.STUDY_STRATUM
    assert review_data.STUDY_STRATUM not in review_data.TO_REVIEW, "a study is not a backlog to clear"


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
        drawn(other, [text])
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
    assert not review_log.operator_path(tree.base, SURFACE).exists(), "nothing was recorded"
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
    assert before["study"] == {"total": 5, "graded": 0, "skipped": 0, "remaining": 5, "last_answer_id": None}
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


def test_a_text_two_cases_share_is_asked_once_and_its_request_makes_it_another(public_golden):  # noqa: F811
    first, second, third = suite(3)
    second["state"] = dict(first["state"])
    third["state"] = {**first["state"], "request": "Write the notes"}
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
    write_suite(suite() + suite(5, "batch-2", prefix="other-case"))
    card = blind_queue(tree, plugin)["signoffs"][0]
    claim = {name: card[name] for name in ("surface", "case_id", "signal", "proposed")}
    out = post(plugin, "/review/signoff", {**claim, "answer": "flip"})[1]
    assert [batch["state"] for batch in out["stats"]["signoff"]["batches"]] == ["rejected", "pending"]
    assert out["stats"]["signoff"]["remaining"] == 39 + 5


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


def test_a_settled_batch_is_accepted_by_its_file_and_a_malformed_case_makes_no_claim(tree, plugin, public_golden):  # noqa: F811
    good = suite(4, provisional=False)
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
    assert batch.state == "accepted" and batch.size == 4 * len(signals.SIGNALS)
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
    assert [row["op"] for row in log] == ["study", "study", "signoff", "undo"]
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
                "operator": log,
            },
            "refuse": {
                "queue": [{**queue, "studies": [{**queue["studies"][0], name: 0.9}]} for name in ("p", "laya", "stratum")],
                "study_request": [{**grade, "needs": "read"}, {**grade, "answer": "agree"}],
                "operator": [
                    {**log[0], "blind": False},
                    {**log[0], "against": {"by": "english", "open": True}},
                    {**log[2], "answer": "skip"},
                ],
            },
        }
    )
    assert out["failures"] == [] and out["refused"] == [True] * 8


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


def test_a_turn_says_what_its_reply_was(tree):
    """What laya-lab compares a message exported later by (`open_work_data.message_end`)."""
    whole = study.Turn("first", "0" * 16, (), "d", "2026-12-01T00:00:00Z", None, None, "All done.", None)
    split = {"request": "Move it", "facts": None, "reply": "Moved."}
    parts = study.Turn("first", "0" * 16, (), "d", "2026-12-01T00:00:00Z", None, None, "Request: …", split)
    assert (whole.reply, parts.reply) == ("All done.", "Moved.")


def test_a_study_that_cannot_be_asked_holds_nothing_and_says_so(plugin):
    def boom():
        raise RuntimeError("no folder")

    said = []
    plugin._params_dir, plugin._log = boom, said.append
    assert plugin.study_holds(["0" * 64]) == frozenset()
    assert said == ["[laya] the study draws could not be read (RuntimeError)"]
