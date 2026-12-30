"""Kev beside Laya: the pair row, the status file, the setting, what counts and the score. The cases are
`schemas/tests/fixtures/kev-votes.json`, which `schemas/tests/kev-votes.test.ts` reads too. Every turn is invented."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from laya_bridge import files, kev_votes, lab_files, lab_settings, paths, votes

FIXTURE = json.loads((Path(__file__).resolve().parents[3] / "schemas/tests/fixtures/kev-votes.json").read_text(encoding="utf-8"))
GOOD, BAD, SCORE = FIXTURE["rows"]["good"], FIXTURE["rows"]["bad"], FIXTURE["score"]
#: The operator log's halves behind each grade.
GRADES = {
    "done": {"open": False},
    "read": {"open": False, "needs": "read"},
    "running": {"open": True, "needs": "running"},
    "you": {"open": True, "needs": "you"},
}


@pytest.fixture
def base(tmp_path: Path) -> Path:
    (tmp_path / paths.SHADOW_DIRNAME).mkdir()
    return tmp_path


def lines(rows: list[dict]) -> bytes:
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def labels() -> dict[str, dict]:
    """The grades as the fold hands them over: a skip is no label."""
    return {key: GRADES[grade] for key, grade in SCORE["grades"].items() if grade != "skip"}


# ── the pair row ──


def test_the_builder_writes_the_shared_row_and_the_reader_takes_it_back(base):
    row = GOOD[0]
    built = lab_files.kev_live_row(**{key: value for key, value in row.items() if key != "v"})
    assert built == row
    paths.kev_live_path(base).write_bytes(lines(GOOD))
    assert lab_files.read_kev_live(base) == (GOOD, files.OK)


@pytest.mark.parametrize("case", BAD, ids=[case["why"] for case in BAD])
def test_a_broken_or_oversized_row_is_dropped_and_its_neighbours_stay(base, case):
    paths.kev_live_path(base).write_bytes(lines([GOOD[0], case["row"], GOOD[1]]))
    assert lab_files.read_kev_live(base) == (GOOD[:2], files.OK)


def test_garbage_and_a_torn_last_line_cost_only_themselves(base):
    path = paths.kev_live_path(base)
    path.write_bytes(lines(GOOD[:1]) + b'{"v": 1, "p": NaN}\n[]\nnot json\n' + lines(GOOD[1:2])[:-9])
    assert lab_files.read_kev_live(base) == (GOOD[:1], files.OK)
    path.write_bytes(path.read_bytes() + lines(GOOD[1:2])[-9:])
    assert lab_files.read_kev_live(base) == (GOOD[:2], files.OK), "the line was finished"
    # The writer drops its oldest rows by replacing the file.
    files.replace_whole(path, lines(GOOD[2:]))
    assert lab_files.read_kev_live(base) == (GOOD[2:], files.OK)


def test_no_file_one_past_its_cap_and_a_link_give_no_rows_and_say_so(base, monkeypatch):
    assert lab_files.read_kev_live(base) == ([], files.MISSING)
    path = paths.kev_live_path(base)
    path.write_bytes(lines(GOOD))
    monkeypatch.setattr(lab_files, "KEV_LIVE_CAP_BYTES", path.stat().st_size - 1)
    assert lab_files.read_kev_live(base) == ([], files.TOO_LARGE)
    path.rename(base / "elsewhere")
    path.symlink_to(base / "elsewhere")
    assert lab_files.read_kev_live(base) == ([], files.REFUSED)


def test_the_nightly_shadow_has_a_file_of_its_own_and_no_surface_can_take_this_one(base):
    assert paths.kev_live_path(base) != lab_files.decision_shadow_path(base)
    assert paths.SURFACE_NAME.fullmatch(paths.KEV_LIVE_STEM) is None
    paths.kev_live_path(base).write_bytes(lines(GOOD))
    assert lab_files.read_decision_shadow(base) == ([], files.MISSING)


# ── the status file ──


def test_the_readers_status_comes_back_and_a_broken_one_says_nothing(base):
    path, good = paths.kev_live_status_path(base), FIXTURE["status_file"]["good"]
    assert lab_files.read_kev_status(base) is None
    built = lab_files.kev_live_status(**{key: value for key, value in good.items() if key != "v"})
    assert built == good
    files.replace_whole(path, json.dumps(built).encode())
    assert lab_files.read_kev_status(base) == {key: value for key, value in good.items() if key != "v"}
    for case in FIXTURE["status_file"]["bad"]:
        files.replace_whole(path, json.dumps(case["file"]).encode())
        assert lab_files.read_kev_status(base) is None, case["why"]
    for body in (b"", b"[]", b"{"):
        files.replace_whole(path, body)
        assert lab_files.read_kev_status(base) is None


def test_a_long_reason_is_cut_and_a_state_of_the_plugins_is_no_readers():
    good = {key: value for key, value in FIXTURE["status_file"]["good"].items() if key != "v"}
    cut = lab_files.kev_live_status(**{**good, "why": "😀" * 300})["why"]
    assert files.utf16_len(cut) <= lab_files.KEV_WHY_MAX and cut.endswith("…")
    with pytest.raises(ValueError):
        lab_files.kev_live_status(**{**good, "state": "off"})
    assert list(kev_votes.STATES) == FIXTURE["states"]


# ── the setting ──


def test_the_switch_is_off_until_it_is_pressed_and_keeps_every_other_key(base):
    path = paths.lab_settings_path(base)
    assert kev_votes.switched_on(base) == (False, None)
    path.write_text('{"decision_shadow": "main", "another": [1]}')
    assert kev_votes.switched_on(base) == (False, None)
    votes.press(base, "kev", True)
    assert kev_votes.switched_on(base) == (True, None)
    since = votes.switch_of(base, "kev").since
    assert since is not None
    others = {"decision_shadow": "main", "another": [1]}
    assert json.loads(path.read_text()) == {**others, "kev_live": True, "kev_live_since": since}
    votes.press(base, "kev", False)
    assert kev_votes.switched_on(base) == (False, None)
    assert json.loads(path.read_text()) == {"decision_shadow": "main", "another": [1], "kev_live": False}
    assert path.stat().st_mode & 0o077 == 0 and not list(base.glob("*.tmp")) and not list(base.glob(".*.tmp"))


@pytest.mark.parametrize("body", ["{", "[]", "", '{"decision_shadow": NaN}'])
def test_a_settings_file_that_does_not_read_is_off_and_is_never_written_over(base, body):
    path = paths.lab_settings_path(base)
    path.write_text(body)
    on, why = kev_votes.switched_on(base)
    assert on is False and why is not None and "does not read" in why
    with pytest.raises(ValueError):
        votes.press(base, "kev", True)
    assert path.read_text() == body


@pytest.mark.parametrize("value", ["true", 1, {}])
def test_a_switch_that_is_neither_true_nor_false_is_off_and_can_be_pressed(base, value):
    paths.lab_settings_path(base).write_text(json.dumps({"kev_live": value}))
    assert kev_votes.switched_on(base) == (False, "kev_live in lab-settings.json is neither true nor false")
    votes.press(base, "kev", True)
    assert kev_votes.switched_on(base) == (True, None)


def test_writers_of_different_keys_lose_none(base):
    def press(name: str) -> None:
        for turn in range(20):
            lab_settings.write(base, name, turn)

    writers = [threading.Thread(target=press, args=(f"key-{i}",)) for i in range(4)]
    for each in writers:
        each.start()
    for each in writers:
        each.join()
    assert lab_settings.read(base) == {f"key-{i}": 19 for i in range(4)}


# ── what counts, and the score ──


def compared(pairs: list[dict], left_out=()) -> votes.Compared:
    """Kev as the only voter: `GET /review/kev`."""
    return votes.compared({"kev": pairs}, left_out)


def score(found: votes.Compared, held: dict) -> dict:
    return votes.score(found, held)["kev"]


def shown(found: votes.Compared, differing: bool) -> list[str]:
    return [turn.key for turn in found.shown if turn.differs is differing]


def test_the_hand_counted_set():
    found = compared(SCORE["pairs"], SCORE["left_out"])
    assert (shown(found, True), shown(found, False)) == (SCORE["differ"], SCORE["agreed"])
    assert score(found, labels()) == SCORE["score"]


def test_an_undone_grade_leaves_the_score_and_a_flipped_one_changes_sides():
    found, held = compared(SCORE["pairs"], SCORE["left_out"]), labels()
    first = SCORE["differ"][-1]  # graded NEEDS YOU, and only Laya drew a checkmark: Kev was right
    before = SCORE["score"]["differ"]
    undone = {key: label for key, label in held.items() if key != first}
    assert score(found, undone)["differ"] == {**before, "kev_right": before["kev_right"] - 1}
    flipped = score(found, {**held, first: GRADES["read"]})["differ"]
    assert flipped == {**before, "kev_right": before["kev_right"] - 1, "laya_right": before["laya_right"] + 1}


def test_a_skip_row_counts_for_nobody():
    skip = {"answer": "skip"}
    found = compared(SCORE["pairs"], SCORE["left_out"])
    nobody = score(found, dict.fromkeys(SCORE["grades"], skip))
    assert nobody["differ"] == {"turns": 7, "laya_right": 0, "kev_right": 0}
    assert nobody["agreed"] == {"turns": 2, "both_right": 0, "both_wrong": 0}


def test_nothing_gives_an_empty_score():
    empty = score(compared([]), {})
    assert empty == {
        "turns": 0,
        "differ": {"turns": 0, "laya_right": 0, "kev_right": 0},
        "agreed": {"turns": 0, "both_right": 0, "both_wrong": 0},
    }


def test_the_checkmark_is_under_the_cut_and_a_turn_served_without_one_drew_none():
    pair = {**GOOD[0], "served_p": 0.3, "served_done_threshold": 0.3, "p": 0.21, "cut": 0.21}
    assert not votes.laya_checked(pair) and not votes.checked("kev", pair), "at the cut is not under it"
    assert votes.laya_checked({**pair, "served_p": 0.299}) and votes.checked("kev", {**pair, "p": 0.209})
    assert not votes.laya_checked({**pair, "served_p": 0.0, "served_done_threshold": None})


def many(differing: int, agreeing: int, p: float = 0.08) -> list[dict]:
    """`GOOD[0]` differs: Laya's checkmark, not Kev's."""
    return [
        {**GOOD[0], "key": f"{i:016x}", "decision_id": f"20261230T170000-{i:012x}", **({} if i < differing else {"p": p})}
        for i in range(differing + agreeing)
    ]


@pytest.mark.parametrize(
    ("differing", "agreeing", "sampled"), [(0, 50, 0), (1, 50, 1), (4, 50, 1), (5, 50, 2), (40, 50, 10), (40, 3, 3)]
)
def test_about_one_agreed_turn_is_sampled_for_every_four_that_differ(differing, agreeing, sampled):
    found = compared(many(differing, agreeing))
    counts = (len(found.turns), len(shown(found, True)), len(shown(found, False)))
    assert counts == (differing + agreeing, differing, sampled)


def test_the_sample_reads_the_key_and_no_p():
    drawn = {tuple(shown(compared(many(40, 200, p)), False)) for p in (0.0, 0.08, 0.2)}
    assert len(drawn) == 1
