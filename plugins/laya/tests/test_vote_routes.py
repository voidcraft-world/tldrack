"""`GET` and `POST /votes` and `GET /review/votes`: both voters' statuses and switches, one list, its count, its score and
its grades. The voters are fakes: nothing here starts a process or makes a call. Every turn, vote and grade is invented."""

from __future__ import annotations

import json
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

from laya_bridge import files, kev_live, lab_files, lab_jobs, paths, review, review_data, review_log, rows, voters, votes
from laya_bridge.envelope import Refusal
from laya_bridge.plugin import LayaPlugin

from test_contract import SCHEMAS
from test_kev_live import NOON, P, pair, plugin, rig, until  # noqa: F401
from test_review_data import SURFACE, FakeAddressees, operator, pick_where, public_golden, record  # noqa: F401
from test_review_routes import DECK, LOOPBACK, assert_refusal, get, post
from test_study import drawn

SINCE = "2026-12-30T12:00:00.000000Z"
OPUS_P = {True: 0.07, False: 0.93}


def opus(tree, text, minute, laya, opus, *, in_ledger=True, **more) -> str:
    """Opus's row of the turn that ended `minute` after noon, and its ledger decision unless Kev's `pair` wrote it; its key."""
    at = NOON + timedelta(minutes=minute)
    decision_id = f"20261230T{at:%H%M%S}-{minute:012x}"
    if in_ledger:
        decision_id = record(tree, text, P[laya], clock=lambda: at, done_threshold=0.3, subject="vc-1")
    row = lab_files.opus_vote_row(
        decision_id=decision_id,
        key=rows.state_key(text),
        at=rows.utc_stamp(at),
        question_version=1,
        served_model="english",
        served_checkpoint=None,
        served_p=P[laya],
        served_done_threshold=0.3,
        model=votes.OPUS_MODEL,
        prompt="0123456789ab",
        p=OPUS_P[opus],
        scored_at=rows.utc_stamp(at),
        ms=420,
    )
    tree.append_jsonl("shadow/opus-votes.jsonl", {**row, **more})
    return rows.state_key(text)


def switched(tree, *on: str) -> None:
    held = {}
    for voter in on:
        held |= {votes.SETTINGS[voter]: True, votes.since_key(voter): SINCE}
    paths.lab_settings_path(tree.base).write_text(json.dumps(held))


def listed(plugin, **query) -> dict:  # noqa: F811
    status, body = get(plugin, "/review/votes", **query)
    assert status == 200, body
    return body


def ungraded(plugin) -> int | None:  # noqa: F811
    status, body = get(plugin, "/votes")
    assert status == 200, body
    return body["ungraded"]


def grade(plugin, row, answer, **more):  # noqa: F811
    body = {"surface": SURFACE, "key": row["key"], "answer": answer, "reference_open": row["reference_open"], "via": "votes"}
    return post(plugin, "/review/answer", {**body, **more})


class FakeVoter:
    """The owner of one switch, as `voters.Voter` asks for it: it writes the setting and starts nothing."""

    def __init__(self, voter: str, base) -> None:
        self.voter, self.base = voter, base
        self.presses: list[bool] = []
        self.calls: list[str] = []
        self.refusal: Refusal | None = None

    def mount(self) -> None:
        self.calls.append("mount")

    def close(self) -> None:
        self.calls.append("close")

    def press(self, on: bool) -> None:
        self.presses.append(on)
        if self.refusal is not None:
            raise self.refusal
        voters.write_switch(self.base, self.voter, on)

    def voter_status(self, last_vote_at):
        switch = votes.switch_of(self.base, self.voter)
        return votes.status(
            self.voter, "waiting_for_batch" if switch.on else "off", switch.why, switch=switch, last_vote_at=last_vote_at
        )


@pytest.fixture
def fakes(tree) -> dict[str, FakeVoter]:
    return {voter: FakeVoter(voter, tree.base) for voter in votes.VOTERS}


class Host:
    """A bridge's context. `press`: why a request is not the operator's own, None when it is."""

    def __init__(self, press=None) -> None:
        self.operator_refusal = lambda headers: press


@pytest.fixture
def both(tree, fake_runtime, fakes) -> LayaPlugin:
    tree.path("data/x")
    return LayaPlugin(context=Host(), runtime=fake_runtime, params_dir=lambda: tree.base, kev=fakes["kev"], opus=fakes["opus"])


# ── the list, the count and the score ──


def test_kev_only_opus_only_and_both_come_back_in_one_list_with_the_missed_ones_first(tree, plugin):  # noqa: F811
    only_kev, only_opus, all_three, missed, agreed = pick_where("a turn", 5, unflagged=None)
    keys = {
        "missed": pair(tree, missed, 0, laya=True, kev=True),
        "all": pair(tree, all_three, 1, laya=False, kev=True),
        "kev": pair(tree, only_kev, 2, laya=True, kev=False),
        "opus": opus(tree, only_opus, 3, laya=False, opus=True),
        "agreed": pair(tree, agreed, 4, laya=True, kev=True),
    }
    newest = {row["key"]: row["decision_id"] for row in lab_files.read_votes(tree.base, "kev")[0]}
    opus(tree, missed, 0, laya=True, opus=False, in_ledger=False, decision_id=newest[keys["missed"]])
    opus(tree, all_three, 1, laya=False, opus=True, in_ledger=False, decision_id=newest[keys["all"]])
    opus(tree, agreed, 4, laya=True, opus=True, in_ledger=False, decision_id=newest[keys["agreed"]])
    switched(tree, "opus")
    body = listed(plugin)
    by_key = {row["key"]: row for row in body["rows"]}
    assert [row["key"] for row in body["rows"]] == [keys[name] for name in ("missed", "agreed", "opus", "kev", "all")]
    assert [row["group"] for row in body["rows"]] == ["missed", "agreed", "differ", "differ", "differ"]
    assert body["total"] == 5 and ungraded(plugin) == 4, "the agreed one is not counted"
    assert (body["sources"]["kev_live"], body["sources"]["opus_votes"], body["sources"]["ledger"]) == ("ok", "ok", "ok")
    kev_row, opus_row = by_key[keys["kev"]], by_key[keys["opus"]]
    assert kev_row["opus"] is None and kev_row["waiting"] == ["opus"], "Opus is on and has not answered it yet"
    assert opus_row["kev"] is None and opus_row["waiting"] == [], "Kev is off, so it was not asked"
    assert opus_row["opus"] == {"model": "claude-opus-5-6", "p": 0.07, "cut": 0.5, "checked": True, "ms": 420}
    assert (opus_row["text"], opus_row["subject"], opus_row["p"], opus_row["laya_checked"]) == (only_opus, "vc-1", 0.64, False)
    assert (body["score"]["kev"]["turns"], body["score"]["all"]["turns"]) == (4, 3)
    assert listed(plugin, limit="2")["rows"] == body["rows"][:2] and listed(plugin, limit="2")["total"] == 5
    for bad in ("0", "201", "x", "-1"):
        assert_refusal(get(plugin, "/review/votes", limit=bad), 400, "bad_query")
    assert_refusal(get(plugin, "/review/votes", surface=SURFACE), 400, "bad_query")


def test_a_late_opus_vote_turns_an_agreed_turn_into_a_differing_one(tree, plugin):  # noqa: F811
    first, second = pick_where("late", 2, unflagged=None)
    pair(tree, first, 0, laya=True, kev=True)
    pair(tree, second, 1, laya=False, kev=False)
    assert listed(plugin)["rows"] == [] and ungraded(plugin) == 0
    [row, _other] = lab_files.read_votes(tree.base, "kev")[0]
    opus(tree, first, 0, laya=True, opus=False, in_ledger=False, decision_id=row["decision_id"])
    body = listed(plugin)
    assert (body["rows"][0]["key"], body["rows"][0]["group"]) == (rows.state_key(first), "missed")
    assert ungraded(plugin) == 1
    assert get(plugin, "/review/kev")[1]["rows"] == [] and get(plugin, "/kev")[1]["ungraded"] == 0, "Kev and Laya still agree"


def test_a_grade_its_score_and_its_undo_agree_and_the_log_says_where_it_was_given(tree, plugin):  # noqa: F811
    heard = []
    plugin.watch_labels(heard.extend)
    laya_wrong, laya_right = pick_where("graded", 2, unflagged=None)
    for minute, text in enumerate((laya_wrong, laya_right)):
        pair(tree, text, minute, laya=True, kev=True)
        row = lab_files.read_votes(tree.base, "kev")[0][-1]
        opus(tree, text, minute, laya=True, opus=False, in_ledger=False, decision_id=row["decision_id"])
    right, wrong = listed(plugin)["rows"]
    assert wrong["reference_open"] is False
    flipped = grade(plugin, wrong, "flip", needs="you")
    assert flipped[0] == 200 and grade(plugin, right, "agree")[0] == 200
    assert ungraded(plugin) == 0
    body = listed(plugin)
    assert body["score"]["all"]["differ"] == {"turns": 2, "laya_right": 1, "kev_right": 1, "opus_right": 1}
    assert [row["operator"]["answer"] for row in body["rows"]] == ["agree", "flip"]
    assert [change["open"] for change in heard] == [True, False]
    labels = review_log.read_fold(tree.base, SURFACE)[1].labels
    assert {label["via"] for label in labels.values()} == {"votes"}
    undone = post(plugin, "/review/undo", {"surface": SURFACE, "answer_id": flipped[1]["answer"]["answer_id"]})
    assert undone[0] == 200 and ungraded(plugin) == 1
    body = listed(plugin)
    assert body["score"]["all"]["differ"] == {"turns": 2, "laya_right": 1, "kev_right": 1, "opus_right": 0}
    assert body["rows"][0]["key"] == wrong["key"] and body["rows"][0]["operator"] is None


def test_with_only_opus_on_a_grade_still_shows_in_a_score(tree, plugin):  # noqa: F811
    [text] = pick_where("alone", 1, unflagged=None)
    opus(tree, text, 0, laya=True, opus=False)
    assert grade(plugin, listed(plugin)["rows"][0], "flip", needs="you")[0] == 200
    score = listed(plugin)["score"]
    assert score["opus"]["differ"] == {"turns": 1, "laya_right": 0, "opus_right": 1}
    assert score["kev"]["turns"] == score["all"]["turns"] == 0


@pytest.mark.parametrize("lost", [False, True], ids=["open", "its file lost"])
def test_a_turn_a_blind_study_holds_is_nowhere_whoever_voted_on_it(tree, plugin, lost):  # noqa: F811
    held, free = pick_where("study", 2, unflagged=None)
    key = opus(tree, held, 0, laya=True, opus=False)
    opus(tree, free, 1, laya=True, opus=False)
    assert listed(plugin)["total"] == ungraded(plugin) == 2
    drawn(tree, [held], drawn_at="2027-01-05T00:00:00Z")
    if lost:
        tree.path("study/draw-first.json").unlink()
    body = listed(plugin)
    assert [row["text"] for row in body["rows"]] == [free] and body["total"] == ungraded(plugin) == 1
    assert key not in json.dumps(body)


def test_an_aged_out_text_leaves_the_list_and_stays_in_the_score_and_an_agents_turn_is_in_neither(tree, plugin):  # noqa: F811
    here, gone, relayed = pick_where("aged", 3, unflagged=None)
    for minute, text in enumerate((here, gone, relayed)):
        more = {} if text == here else {"in_ledger": False}
        pair(tree, text, minute, laya=True, kev=False, **more)
        row = lab_files.read_votes(tree.base, "kev")[0][-1]
        opus(tree, text, minute, laya=True, opus=False, in_ledger=False, decision_id=row["decision_id"])
    assert listed(plugin)["score"]["all"]["turns"] == 3
    review_data.use_addressees(lambda: FakeAddressees(agent={f"20261230T120200-{2:012x}"}, workers=set()))
    body = listed(plugin)
    assert [row["text"] for row in body["rows"]] == [here] and body["total"] == ungraded(plugin) == 1
    assert body["score"]["all"]["turns"] == 2


@pytest.mark.parametrize("broken", votes.VOTERS)
def test_votes_that_do_not_read_give_no_score_and_no_count_and_cost_the_other_voter_nothing(tree, plugin, broken):  # noqa: F811
    assert ungraded(plugin) == 0 and listed(plugin)["score"]["all"]["turns"] == 0
    one, two = pick_where("broken", 2, unflagged=None)
    pair(tree, one, 0, laya=True, kev=False)
    opus(tree, two, 1, laya=True, opus=False)
    path = paths.kev_live_path(tree.base) if broken == "kev" else paths.opus_votes_path(tree.base)
    path.rename(tree.base / "elsewhere")
    path.symlink_to(tree.base / "elsewhere")
    body = listed(plugin)
    assert [row["text"] for row in body["rows"]] == [two if broken == "kev" else one]
    assert body["score"] is None and ungraded(plugin) is None
    assert body["sources"][review.VOTE_SOURCES[broken]] == "refused"
    assert get(plugin, "/kev")[1]["ungraded"] == (None if broken == "kev" else 1)


# ── the two switches ──


@pytest.mark.parametrize("voter", votes.VOTERS)
def test_one_press_reaches_one_voter_and_leaves_the_others_switch_as_it_is(tree, both, fakes, voter):
    [other] = [each for each in votes.VOTERS if each != voter]
    assert get(both, "/votes")[1]["voters"][voter]["state"] == "off", "off until it is pressed"
    for others_is in (False, True):
        switched(tree, *([other] if others_is else []))
        for on in (True, False):
            status, body = post(both, "/votes", {"voter": voter, "on": on})
            assert status == 200 and body["voters"][voter]["state"] == ("waiting_for_batch" if on else "off")
            assert (body["voters"][voter]["since"] is not None) is on
            assert votes.switch_of(tree.base, other) == (votes.Switch(True, SINCE) if others_is else votes.Switch())
    assert fakes[voter].presses == [True, False] * 2 and fakes[other].presses == []


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"on": True},
        {"voter": "opus"},
        {"voter": "laya", "on": True},
        {"voter": ["kev"], "on": True},
        {"voter": "opus", "on": 1},
        {"voter": "kev", "on": True, "opus": True},
    ],
)
def test_a_press_names_one_voter_and_one_yes_or_no(tree, both, fakes, body):
    refused = post(both, "/votes", body)
    assert_refusal(refused, 400, "bad_body")
    assert refused[1]["voters"] is None and refused[1]["ungraded"] is None
    assert fakes["kev"].presses == fakes["opus"].presses == [] and not paths.lab_settings_path(tree.base).exists()


@pytest.mark.parametrize("context", [None, Host("it carries no secret")])
def test_only_the_operators_own_press_switches_opus_on(tree, fake_runtime, fakes, context):
    made = LayaPlugin(context=context, runtime=fake_runtime, params_dir=lambda: tree.base, kev=fakes["kev"], opus=fakes["opus"])
    refused = post(made, "/votes", {"voter": "opus", "on": True})
    assert_refusal(refused, 403, "not_operator")
    assert refused[1]["voters"] is None and not votes.switch_of(tree.base, "opus").on and fakes["opus"].presses == []
    for body in ({"voter": "opus", "on": False}, {"voter": "kev", "on": True}, {"voter": "kev", "on": False}):
        assert post(made, "/votes", body)[0] == 200
    made.close()


def test_a_refused_press_says_why(both, fakes):
    fakes["opus"].refusal = Refusal(503, "still_running", "A call has not ended")
    refused = post(both, "/votes", {"voter": "opus", "on": False})
    assert_refusal(refused, 503, "still_running")
    assert refused[1]["voters"] is None


@pytest.mark.parametrize("voter", votes.VOTERS)
@pytest.mark.parametrize("on", [True, False])
def test_settings_that_do_not_read_are_never_written_over(tree, both, voter, on):
    path = paths.lab_settings_path(tree.base)
    path.write_text("{")
    assert_refusal(post(both, "/votes", {"voter": voter, "on": on}), 409, "settings_unreadable")
    assert path.read_text() == "{"
    assert [each["state"] for each in get(both, "/votes")[1]["voters"].values()] == ["off", "off"]


def test_a_voter_that_breaks_costs_neither_the_mount_nor_the_other_one(tree, fake_runtime, fakes, monkeypatch):
    def broken():
        raise RuntimeError("a bug")

    monkeypatch.setattr(fakes["kev"], "mount", broken)
    monkeypatch.setattr(fakes["kev"], "close", broken)
    made = LayaPlugin(context=None, runtime=fake_runtime, params_dir=lambda: tree.base, kev=fakes["kev"], opus=fakes["opus"])
    made.close()
    assert fakes["opus"].calls == ["mount", "close"]


def test_an_opus_that_cannot_run_here_is_unavailable_and_can_only_be_switched_off(tree, plugin, monkeypatch):  # noqa: F811
    opus_status = get(plugin, "/votes")[1]["voters"]["opus"]
    assert opus_status["state"] == "unavailable" and opus_status["why"] and opus_status["calls_today"] == 0
    monkeypatch.setattr(plugin, "_context", Host())
    assert_refusal(post(plugin, "/votes", {"voter": "opus", "on": True}), 409, "unavailable")
    assert not paths.lab_settings_path(tree.base).exists()
    switched(tree, "kev", "opus")
    assert post(plugin, "/votes", {"voter": "opus", "on": False})[0] == 200
    assert votes.switch_of(tree.base, "opus") == votes.Switch() and votes.switch_of(tree.base, "kev").since == SINCE


def test_with_no_store_both_answer_and_the_list_says_so(fake_runtime):
    made = LayaPlugin(context=None, runtime=fake_runtime, params_dir=lambda: None)
    status, body = get(made, "/votes")
    assert status == 200 and body["ungraded"] == 0
    assert {each["state"] for each in body["voters"].values()} == {"unavailable"}
    assert post(made, "/votes", {"voter": "opus", "on": False})[0] == 200
    assert_refusal(get(made, "/review/votes"), 503, "params_unavailable")


# ── Kev's own owner behind the new switch ──


def test_kevs_reader_is_told_in_the_new_words_and_the_old_route_keeps_its_own(rig):  # noqa: F811
    made = rig.plugin()

    def kev() -> dict:
        return get(made, "/votes")[1]["voters"]["kev"]

    assert (kev()["state"], kev()["since"]) == ("off", None)
    assert post(made, "/votes", {"voter": "kev", "on": True})[0] == 200
    until(lambda: get(made, "/kev")[1]["status"]["state"] == "on")
    found = kev()
    assert (found["state"], found["memory_bytes"], found["waiting"]) == ("voting", 7, None) and found["since"] is not None
    path, [(reader, _kev)] = paths.kev_live_status_path(rig.base), rig.starts()
    said = {"why": "Kev needs 6 GB", "waiting": 52, "dropped": 1, "last_vote_at": "2026-12-30T17:00:00Z", "memory_bytes": 0}
    for pid, state, waiting in ((reader, "waiting_for_mac", 52), (reader + 1, "waiting_for_batch", None)):
        status = lab_files.voter_status("kev", state="waiting_for_mac", pid=pid, at="2026-12-30T17:11:00Z", **said)
        files.replace_whole(path, json.dumps(status).encode())
        assert (kev()["state"], kev()["waiting"]) == (state, waiting), "another process is not believed"
    assert post(made, "/votes", {"voter": "kev", "on": False})[1]["voters"]["kev"]["state"] == "off"
    assert not kev_live.processes().get(reader)


def test_a_switch_an_older_version_left_on_gets_its_moment_when_the_bridge_starts_kev(rig):  # noqa: F811
    paths.lab_settings_path(rig.base).write_text('{"kev_live": true}')
    made = rig.plugin()
    assert get(made, "/votes")[1]["voters"]["kev"]["since"] is not None
    until(rig.starts)
    held = json.loads(paths.lab_settings_path(rig.base).read_text())
    assert held["kev_live"] is True and set(held) == {"kev_live", "kev_live_since"}


def test_a_moment_that_cannot_be_written_is_said_and_kev_still_comes_back(rig, monkeypatch):  # noqa: F811
    paths.lab_settings_path(rig.base).write_text('{"kev_live": true}')

    def full(*_):
        raise OSError("no space left")

    monkeypatch.setattr(votes, "started", full)
    rig.plugin()
    until(rig.starts)
    assert any("could not be recorded (OSError)" in line for line in rig.logged)


# ── who may ask, and what asking starts ──


@pytest.mark.parametrize(
    ("method", "subpath", "body"),
    [("GET", "/votes", None), ("POST", "/votes", {"voter": "opus", "on": True}), ("GET", "/review/votes", None)],
)
def test_a_foreign_page_learns_nothing_and_presses_nothing(tree, both, fakes, method, subpath, body):
    for headers, code in (
        ({**DECK, "origin": "https://evil.example"}, "origin_refused"),
        ({**DECK, "host": "evil.example"}, "host_refused"),
        ({**LOOPBACK, "sec-fetch-site": "cross-site"}, "no_cors_refused"),
    ):
        assert_refusal(both.handle_request(method, subpath, {}, body, headers), 403, code)
    in_process = both.handle_get(subpath, {}) if method == "GET" else both.handle_post(subpath, {}, body)
    assert_refusal(in_process, 403, "host_too_old")
    assert fakes["opus"].presses == [] and not paths.lab_settings_path(tree.base).exists()
    assert f"/plugin/laya{subpath}" in both.routes()


def test_the_switch_needs_a_json_body(both, fakes):
    plain = {**DECK, "content-type": "text/plain"}
    assert_refusal(post(both, "/votes", {"voter": "opus", "on": True}, plain), 415, "unsupported_media_type")
    assert fakes["opus"].presses == []


def test_reading_starts_no_model_and_no_process(tree, both, fakes, fake_runtime, monkeypatch):
    monkeypatch.setattr(lab_jobs, "lab_ok", lambda *_repo: True)
    pair(tree, "one invented turn, long enough to read", 0, laya=True, kev=False)
    fake_runtime.calls.clear()

    def started(*_args, **_how):
        raise AssertionError("a process was started")

    monkeypatch.setattr(subprocess, "Popen", started)
    for subpath in ("/votes", "/review/votes"):
        assert get(both, subpath)[0] == 200
    assert fake_runtime.calls == [] and fake_runtime.decided == []
    assert fakes["kev"].calls == fakes["opus"].calls == ["mount"]


# ── the shapes ──


def test_the_replies_are_the_shapes_the_page_reads(tree, both, fakes):
    if not (SCHEMAS / "node_modules" / "zod").is_dir():
        pytest.skip("schemas/node_modules has no zod: run `npm ci` in schemas/ to check the Zod contract")
    texts = pick_where("wire", 8, unflagged=None)
    for i, text in enumerate(texts):
        if i % 4:
            pair(tree, text, i, laya=i % 3 == 0, kev=i % 2 == 0)
        else:
            opus(tree, text, i, laya=i % 3 == 0, opus=i % 8 != 0)
    status = [get(both, "/votes")[1]]
    status += [post(both, "/votes", {"voter": voter, "on": on})[1] for voter in votes.VOTERS for on in (True, False)]
    status += [post(both, "/votes", {"voter": "opus", "on": True})[1], post(both, "/votes", {})[1]]
    status.append(get(LayaPlugin(context=None, runtime=both._runtime, params_dir=lambda: tree.base), "/votes")[1])
    assert grade(both, listed(both)["rows"][0], "agree")[0] == 200
    lists = [listed(both), listed(both, limit="1")]
    assert {"kev", "opus"} == {voter for row in lists[0]["rows"] for voter in votes.VOTERS if row[voter]}
    script = """
import { readFileSync } from 'node:fs';
import * as m from './src/laya-review.ts';
const { status, lists } = JSON.parse(readFileSync(0, 'utf8'));
status.forEach((body) => m.votesStatusResultSchema.parse(body));
lists.forEach((body) => m.votesListSchema.parse(body));
console.log(JSON.stringify([m.VOTES_LIST_DEFAULT, m.VOTES_LIST_MAX]));
"""
    done = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=SCHEMAS,
        input=json.dumps({"status": status, "lists": lists}),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [review.VOTES_DEFAULT_LIMIT, review.VOTES_MAX_LIMIT]


# ── the switches in the bridge's list of settings ──


def offered(tree, fake_runtime, fakes, press=None) -> list[dict]:
    """What the plugin offers a bridge that keeps such a list (`bridge/tldrack/settings_catalogue.py`)."""
    host, found = Host(press), []
    host.offer_settings = lambda name, read: found.append((name, read))
    LayaPlugin(context=host, runtime=fake_runtime, params_dir=lambda: tree.base, kev=fakes["kev"], opus=fakes["opus"])
    [(name, read)] = found
    assert name == "laya"
    return read()


def test_both_voters_are_offered_and_a_setting_is_pressed_as_the_route_presses(tree, fake_runtime, fakes):
    tree.path("data/x")
    kev, opus_entry = offered(tree, fake_runtime, fakes)
    assert [(row["key"], row["value"], row["default"]) for row in (kev, opus_entry)] == [
        ("votes.kev", False, False),
        ("votes.opus", False, False),
    ]
    # Named from this file, not from SCHEMAS: scripts/project_reads.py reads one file at a time — see the note there.
    keys = Path(__file__).resolve().parents[3] / "schemas/tests/fixtures/settings-keys.json"
    listed = json.loads(keys.read_text(encoding="utf-8"))["plugins"]
    assert {f"laya.{row['key']}" for row in (kev, opus_entry)} == {key for key in listed if key.startswith("laya.")}
    assert (kev["marks"], opus_entry["marks"]) == ([], ["spends", "sends", "acts"])
    opus_entry["apply"](True, {})
    assert votes.switch_of(tree.base, "opus").on and not votes.switch_of(tree.base, "kev").on
    assert [row["value"] for row in offered(tree, fake_runtime, fakes)] == [False, True]


def test_a_setting_never_gets_round_the_operators_check(tree, fake_runtime, fakes):
    tree.path("data/x")
    _kev, opus_entry = offered(tree, fake_runtime, fakes, press="no secret")
    with pytest.raises(ValueError, match="Only the operator"):
        opus_entry["apply"](True, {})
    assert not votes.switch_of(tree.base, "opus").on
