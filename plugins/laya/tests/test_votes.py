"""The votes beside Laya: the Opus row, both status files, the two switches, the list's order and the score. The cases are
`schemas/tests/fixtures/votes.json`, which `schemas/tests/votes.test.ts` reads too. Every turn is invented."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from laya_bridge import files, lab_files, paths, review_log, votes

REPO = Path(__file__).resolve().parents[3]
FIXTURE = json.loads((REPO / "schemas/tests/fixtures/votes.json").read_text(encoding="utf-8"))
GOOD, BAD, SET = FIXTURE["opus_rows"]["good"], FIXTURE["opus_rows"]["bad"], FIXTURE["set"]
ROWS = {"kev": SET["kev"], "opus": SET["opus"]}
SWITCHES = {voter: votes.Switch(on=True, since=since) for voter, since in SET["switches"].items()}
#: The operator log's halves behind each grade.
OPEN = {"done": False, "read": False, "running": True, "you": True}
LABELS = {key: {"open": OPEN[grade]} for key, grade in SET["grades"].items() if grade != "skip"}
NOW = datetime(2026, 12, 30, 17, 0, 0, 250_000, tzinfo=timezone.utc)


@pytest.fixture
def base(tmp_path: Path) -> Path:
    (tmp_path / paths.SHADOW_DIRNAME).mkdir()
    return tmp_path


def lines(rows: list[dict]) -> bytes:
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def no_v(row: dict) -> dict:
    return {key: value for key, value in row.items() if key != "v"}


def answered(key: str) -> bool:
    return key in SET["grades"]


def keys(turns) -> list[str]:
    return [turn.key for turn in turns]


# ── the Opus row ──


def test_the_builder_writes_the_shared_row_and_the_reader_takes_it_back(base):
    assert lab_files.opus_vote_row(**no_v(GOOD[0])) == GOOD[0]
    paths.opus_votes_path(base).write_bytes(lines(GOOD))
    assert lab_files.read_votes(base, "opus") == (GOOD, files.OK)
    assert lab_files.votes_follower(base, "opus").read() == (files.OK, True, GOOD)


@pytest.mark.parametrize("case", BAD, ids=[case["why"] for case in BAD])
def test_a_broken_or_oversized_row_is_dropped_and_its_neighbours_stay(base, case):
    paths.opus_votes_path(base).write_bytes(lines([GOOD[0], case["row"], GOOD[1]]))
    assert lab_files.read_votes(base, "opus") == (GOOD[:2], files.OK)
    with pytest.raises(ValueError):
        lab_files.add_votes(base, "opus", [case["row"]])


def test_each_voter_has_a_file_of_its_own_and_none_is_the_benchs_or_a_surfaces(base):
    ours = [paths.kev_live_path(base), paths.opus_votes_path(base)]
    others = [lab_files.decision_shadow_path(base), paths.data_file(base, "agent-open-work", "votes")]
    assert len({*ours, *others}) == 4
    assert paths.SURFACE_NAME.fullmatch(paths.OPUS_VOTES_STEM) is None
    lab_files.add_votes(base, "opus", GOOD)
    assert lab_files.read_votes(base, "kev") == ([], files.MISSING)
    with pytest.raises(ValueError):
        lab_files.read_votes(base, "laya")


@pytest.mark.parametrize("voter", votes.VOTERS)
def test_a_full_file_drops_its_oldest_rows_and_keeps_the_new_ones(base, monkeypatch, voter):
    rows, path = ROWS[voter][1:13], lab_files._votes_file(base, voter)[0]
    size = len(files.jsonl_line(rows[0]))
    cap = "KEV_LIVE_CAP_BYTES" if voter == "kev" else "OPUS_VOTES_CAP_BYTES"
    monkeypatch.setattr(lab_files, cap, size * 8 + 80)  # six rows are kept without a rewrite, and a rewrite keeps four
    for row in rows[:6]:
        lab_files.add_votes(base, voter, [row])
    assert lab_files.read_votes(base, voter) == (rows[:6], files.OK)
    lab_files.add_votes(base, voter, rows[6:8])
    assert lab_files.read_votes(base, voter) == (rows[4:8], files.OK)
    assert path.stat().st_mode & 0o077 == 0


def test_a_file_that_does_not_read_is_never_written_over(base, monkeypatch):
    path = paths.opus_votes_path(base)
    path.write_bytes(lines(GOOD))
    before = path.read_bytes()
    monkeypatch.setattr(lab_files, "OPUS_VOTES_CAP_BYTES", len(before) - 1)
    assert lab_files.read_votes(base, "opus") == ([], files.TOO_LARGE)
    with pytest.raises(ValueError):
        lab_files.add_votes(base, "opus", GOOD[:1])
    assert path.read_bytes() == before


# ── the status files ──


def status_path(base: Path, voter: str) -> Path:
    return paths.kev_live_status_path(base) if voter == "kev" else paths.opus_votes_status_path(base)


@pytest.mark.parametrize("voter", votes.VOTERS)
def test_a_voters_status_comes_back_and_a_broken_one_says_nothing(base, voter):
    good, path = FIXTURE["status_files"][voter]["good"], status_path(base, voter)
    assert lab_files.read_voter_status(base, voter) is None
    assert lab_files.voter_status(voter, **no_v(good)) == good
    files.replace_whole(path, json.dumps(good).encode())
    assert lab_files.read_voter_status(base, voter) == no_v(good)
    for case in FIXTURE["status_files"][voter]["bad"]:
        files.replace_whole(path, json.dumps(case["file"]).encode())
        assert lab_files.read_voter_status(base, voter) is None, case["why"]
    for body in (b"", b"[]", b"{"):
        files.replace_whole(path, body)
        assert lab_files.read_voter_status(base, voter) is None


@pytest.mark.parametrize("voter", votes.VOTERS)
def test_a_status_its_reader_would_not_take_is_not_written(voter):
    good = no_v(FIXTURE["status_files"][voter]["good"])
    assert files.utf16_len(lab_files.voter_status(voter, **{**good, "why": "😀" * 300})["why"]) <= lab_files.KEV_WHY_MAX
    for change in ({"state": "off"}, {"waiting": -1}, {"at": ""}, {"state": "asleep"}):
        with pytest.raises(ValueError):
            lab_files.voter_status(voter, **{**good, **change})


def test_the_old_and_the_new_reader_are_understood_on_both_routes(base):
    """Kev's reader learns to wait for a batch in one change, and the page to draw it in another."""
    path, good = paths.kev_live_status_path(base), FIXTURE["status_files"]["kev"]["good"]
    for state in lab_files.KEV_READER_STATES:
        old = lab_files.kev_live_status(state=state, why=None, memory_bytes=7, pid=1, at=good["at"])
        files.replace_whole(path, json.dumps(old).encode())
        assert lab_files.read_kev_status(base) == no_v(old)
        found = lab_files.read_voter_status(base, "kev")
        assert found is not None and found["state"] in lab_files.KEV_SAYS
        assert (found["waiting"], found["dropped"], found["memory_bytes"]) == (None, None, 7)
    shown = {}
    for state in lab_files.KEV_SAYS:
        files.replace_whole(path, json.dumps({**good, "state": state}).encode())
        found = lab_files.read_kev_status(base)
        assert found is not None and (found["why"], found["pid"]) == (good["why"], good["pid"])
        shown[state] = found["state"]
    assert shown == {"waiting_for_batch": "asleep", "waiting_for_mac": "paused", "voting": "on", "failed": "failed"}


def test_what_a_page_is_sent_is_the_shared_reply():
    [_off, _none, _idle, waits, *_] = FIXTURE["status_replies"]
    for voter in votes.VOTERS:
        said, want = FIXTURE["status_files"][voter]["good"], waits["voters"][voter]
        assert votes.status(voter, said["state"], said["why"], switch=SWITCHES[voter], said=said, today="2026-12-30") == want
    off = {voter: votes.status(voter, "off", switch=votes.Switch()) for voter in votes.VOTERS}
    assert off == FIXTURE["status_replies"][0]["voters"]
    assert list(lab_files.VOTER_STATES) == FIXTURE["states"] and list(votes.GROUPS) == FIXTURE["groups"]


def test_a_voter_that_is_off_shows_no_old_figure_as_the_current_one():
    kev = votes.status("kev", "off", switch=votes.Switch(), said={**FIXTURE["status_files"]["kev"]["good"], "memory_bytes": 9})
    assert (kev["waiting"], kev["dropped"], kev["memory_bytes"]) == (None, None, None) and kev["last_vote_at"]
    said = FIXTURE["status_files"]["opus"]["good"]
    today, tomorrow = (votes.status("opus", "off", switch=votes.Switch(), said=said, today=f"2026-12-{day}") for day in (30, 31))
    assert (today["calls_today"], today["votes_today"]) == (3, 71), "asked today, and off since"
    assert (tomorrow["calls_today"], tomorrow["votes_today"]) == (0, 0)
    with pytest.raises(ValueError):
        votes.status("kev", "asleep", switch=votes.Switch())


# ── the switches ──


@pytest.mark.parametrize("voter", votes.VOTERS)
def test_a_switch_is_off_until_it_is_pressed_and_keeps_every_other_key(base, voter):
    path, [other] = paths.lab_settings_path(base), [each for each in votes.VOTERS if each != voter]
    assert votes.switch_of(base, voter) == votes.Switch()
    held = {
        "decision_shadow": "main",
        "another": [1],
        votes.SETTINGS[other]: True,
        votes.since_key(other): "2026-12-01T00:00:00Z",
    }
    path.write_text(json.dumps(held))
    assert votes.switch_of(base, voter) == votes.Switch(), "the other's switch is not this one's"
    since = "2026-12-30T17:00:00.250000Z"
    assert votes.press(base, voter, True, NOW) == votes.Switch(on=True, since=since) == votes.switch_of(base, voter)
    assert json.loads(path.read_text()) == {**held, votes.SETTINGS[voter]: True, votes.since_key(voter): since}
    assert votes.press(base, voter, True, NOW + timedelta(hours=1)).since == since, "it was on already"
    assert votes.press(base, voter, False) == votes.Switch()
    assert json.loads(path.read_text()) == {**held, votes.SETTINGS[voter]: False}
    assert votes.press(base, voter, True, NOW + timedelta(hours=2)).since == "2026-12-30T19:00:00.250000Z", "it starts afresh"


@pytest.mark.parametrize("voter", votes.VOTERS)
def test_a_setting_that_does_not_read_is_off_and_starts_nothing(base, voter):
    path = paths.lab_settings_path(base)
    for body in ("{", "[]", "", '{"decision_shadow": NaN}'):
        path.write_text(body)
        for found in (votes.switch_of(base, voter), votes.started(base, voter)):
            assert not found.on and found.since is None and found.why is not None and "does not read" in found.why
        for on in (True, False):
            with pytest.raises(ValueError):
                votes.press(base, voter, on)
        assert path.read_text() == body
    for value in ("true", 1, {}):
        path.write_text(json.dumps({votes.SETTINGS[voter]: value, votes.since_key(voter): "2026-12-01T00:00:00Z"}))
        found = votes.started(base, voter)
        assert not found.on and "neither true nor false" in str(found.why)


def test_a_switch_left_on_by_an_older_version_stays_on_and_gets_its_moment_once(base):
    path = paths.lab_settings_path(base)
    path.write_text('{"kev_live": true}')
    assert votes.switch_of(base, "kev") == votes.Switch(on=True)
    assert not votes.asks(votes.switch_of(base, "kev"), "2026-12-30T17:00:00Z"), "nobody knows since when"
    assert votes.started(base, "opus", NOW) == votes.Switch()
    assert json.loads(path.read_text()) == {"kev_live": True}, "nothing was switched on"
    first = votes.started(base, "kev", NOW)
    assert first == votes.Switch(on=True, since="2026-12-30T17:00:00.250000Z")
    assert votes.started(base, "kev", NOW + timedelta(days=1)) == first
    path.write_text('{"kev_live": true, "kev_live_since": "yesterday"}')
    assert votes.started(base, "kev", NOW) == first


@pytest.mark.parametrize(
    ("at", "asked"),
    [
        ("2026-12-30T17:00:00.250000Z", True),
        ("2026-12-30T17:00:01Z", True),
        ("2026-12-30T17:00:00.249999Z", False),
        ("2026-12-30T17:00:00Z", False),  # a stamp of whole seconds may be from before the press
        ("2026-12-29T23:00:00Z", False),
        ("later", False),
        ("laterZ", False),
        ("", False),
    ],
)
def test_a_voter_answers_only_turns_that_finished_since_its_switch_went_on(at, asked):
    assert votes.asks(votes.Switch(on=True, since="2026-12-30T17:00:00.250000Z"), at) is asked
    assert not votes.asks(votes.Switch(since="2026-12-30T17:00:00.250000Z"), at)


# ── the list, on the hand-counted set ──


@pytest.fixture
def found() -> votes.Compared:
    return votes.compared(ROWS, SET["left_out"])


def test_the_hand_counted_set(found):
    assert sorted(found.drawn) == SET["drawn"]
    listed = votes.listed(found, answered)
    assert keys(listed) == SET["listed"]
    assert [turn.key for turn in listed if turn.group == "missed"] == SET["missed"]
    assert votes.ungraded(listed, answered) == SET["ungraded"]
    waits = {turn.key: votes.waiting(turn, SWITCHES) for turn in listed}
    assert {key: who for key, who in waits.items() if who} == SET["waiting"]
    assert votes.score(found, LABELS) == SET["score"]


def test_a_missing_vote_never_agrees_and_its_voter_is_not_blamed(found):
    turns = {turn.key: turn for turn in found.turns}
    only_opus = turns[f"{5:016x}"]
    assert only_opus.said == {"laya": False, "opus": True} and only_opus.differs
    assert votes.answers(only_opus, SWITCHES)["kev"] is None and votes.waiting(only_opus, SWITCHES) == ["kev"]
    off = {voter: votes.Switch() for voter in votes.VOTERS}
    assert votes.waiting(only_opus, off) == [], "a voter that is off answers nothing later"


def test_a_late_opus_vote_turns_an_agreed_turn_into_a_missed_one(found):
    key = f"{12:016x}"
    [before] = [turn for turn in found.turns if turn.key == key]
    assert before.group == "agreed"
    late = {**SET["opus"][1], **{name: before.served[name] for name in ("key", "decision_id", "at", "served_p")}}
    after = votes.compared({**ROWS, "opus": [*SET["opus"], late]}, SET["left_out"])
    assert keys(votes.listed(after, answered))[0] == key
    assert votes.ungraded(after.turns, answered) == SET["ungraded"] + 1


def test_no_vote_of_kevs_moves_a_turn_into_or_out_of_the_missed_ones():
    missed, laya_open = f"{2:016x}", f"{5:016x}"  # Laya ✅ and Opus not; Laya not ✅ and Opus ✅
    alone = {turn.key: turn for turn in votes.compared({"opus": SET["opus"]}, SET["left_out"]).turns}
    on, off = SWITCHES | {"kev": votes.Switch(on=True, since="2026-12-30T17:00:00.000000Z")}, SWITCHES | {"kev": votes.Switch()}
    assert votes.waiting(alone[missed], on) == ["kev"] and votes.waiting(alone[missed], off) == []
    for switches in (on, off):
        assert votes.answers(alone[missed], switches)["group"] == "missed"
        assert votes.answers(alone[laya_open], switches)["group"] == "differ"
    for p, kev_said in ((0.08, True), (0.71, False)):
        late = [
            {**SET["kev"][0], "p": p, **{name: alone[key].served[name] for name in ("key", "decision_id", "at", "served_p")}}
            for key in (missed, laya_open)
        ]
        after = votes.compared({"kev": late, "opus": SET["opus"]}, SET["left_out"])
        turns = {turn.key: turn for turn in after.turns}
        assert [turns[key].said["kev"] for key in (missed, laya_open)] == [kev_said] * 2
        assert (turns[missed].group, turns[laya_open].group) == ("missed", "differ")
        assert keys(votes.listed(after, lambda _key: False))[:7] == [f"{key:016x}" for key in (9, 8, 7, 6, 2, 1, 20)]


def test_with_kev_alone_no_turn_is_a_missed_one_and_only_its_own_line_counts():
    alone = votes.compared({"kev": SET["kev"]}, SET["left_out"])
    assert not any(turn.group == "missed" for turn in alone.turns), "that takes an Opus that did not say it"
    score = votes.score(alone, LABELS)
    assert score["kev"]["turns"] > 0 and score["opus"]["turns"] == score["all"]["turns"] == 0


def test_with_opus_alone_the_list_works_and_only_its_own_line_counts():
    alone = votes.compared({"opus": SET["opus"]}, SET["left_out"])
    shown = votes.listed(alone, lambda _key: False)
    # Laya's answer of minute 20 is no ✅, so 20 differs and is not `missed`. 13, 11 and 10 are the sample.
    assert [int(key, 16) for key in keys(shown)] == [9, 8, 7, 6, 2, 1, 20, 13, 11, 10, 5, 4]
    score = votes.score(alone, LABELS)
    assert score["opus"] == {
        "turns": 13,
        "differ": {"turns": 9, "laya_right": 2, "opus_right": 4},  # 7 and 20; 2, 4, 6 and 9
        "agreed": {"turns": 3, "both_right": 1, "both_wrong": 1},  # 10; 11
    }
    assert score["kev"]["turns"] == score["all"]["turns"] == 0


def test_no_votes_give_an_empty_list():
    empty = votes.compared({}, ())
    assert votes.listed(empty, answered) == () and empty.drawn == frozenset()
    assert votes.score(empty, {})["all"] == {
        "turns": 0,
        "differ": {"turns": 0, "laya_right": 0, "kev_right": 0, "opus_right": 0},
        "agreed": {"turns": 0, "all_right": 0, "all_wrong": 0},
    }


def test_the_rows_a_page_is_sent_carry_the_shared_answers(found):
    turns = {turn.key: turn for turn in found.turns}
    ours = ("laya_checked", "kev", "opus", "waiting", "group")
    for row in FIXTURE["list_reply"]["rows"]:
        assert votes.answers(turns[row["key"]], SWITCHES) == {name: row[name] for name in ours}


# ── the grade ──


def test_a_grade_of_this_list_says_so_in_the_log():
    row = FIXTURE["answer"]["row"]
    built = {key: value for key, value in row.items() if key not in ("v", "op", "by", "open")}
    assert review_log.answer_row(**built) == row
    assert "via" not in review_log.answer_row(**{**built, "via": None})
    assert review_log.fold([row]).labels[row["key"]]["via"] == "votes"
    for via in FIXTURE["answer"]["bad_vias"]:
        assert review_log.fold([{**row, "via": via}]).labels == {}


# ── a vote is never a label ──

#: Who may name the two files: their owner, the rules, and what draws the list. A trainer, an export, a golden set or a cut
#: sweep is none of these, so a module that joins them says here why it reads votes.
READERS = {"paths", "lab_files", "votes", "kev_votes", "kev_live", "vote_count", "review_data", "review", "opus_votes"}
OPENS: Callable[[str], object] = re.compile(
    r"\b(read_votes|votes_follower|read_kev_live|kev_live_path|opus_votes_path|KEV_LIVE_STEM|OPUS_VOTES_STEM)\b"
    r"|kev-live\.jsonl|opus-votes\.jsonl"
).search


def test_no_trainer_label_export_golden_set_or_sweep_opens_a_votes_file():
    sources = [*(REPO / "plugins/laya/laya_bridge").glob("*.py"), *(REPO / "lab/laya_lab").glob("*.py")]
    # `claude_voter.read_votes` is the bench's own, of its own file.
    opening = {path.stem for path in sources if OPENS(path.read_text(encoding="utf-8")) and path.stem != "claude_voter"}
    assert opening <= READERS
    assert "opus_votes_path" not in (REPO / "lab/laya_lab/claude_voter.py").read_text(encoding="utf-8")
