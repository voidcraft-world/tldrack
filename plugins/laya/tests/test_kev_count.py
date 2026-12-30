"""`GET /kev`'s count of waiting turns: the list's own number, with no deck built. Every turn and grade is invented."""

from __future__ import annotations

import json
import random

import pytest

from laya_bridge import files, kev_count, ledger, paths, review_data, review_log, turns
from laya_bridge.review_surfaces import REVIEW_SURFACES

from test_kev_live import NOON, pair, plugin  # noqa: F401
from test_review_data import SURFACE, FakeAddressees, operator, public_golden, record, snap  # noqa: F401
from test_review_routes import get
from test_study import drawn

ACTIVE = f"ledger/{SURFACE}.jsonl"


def listed(tree) -> int:
    return review_data.kev_side(snap(tree), tree.base).ungraded


def test_the_status_builds_no_deck_also_right_after_a_ledger_write(tree, plugin, monkeypatch):  # noqa: F811
    pair(tree, "the first invented turn, long enough", 0, laya=True, kev=False)
    assert listed(tree) == 1

    def built(*_, **__):
        raise AssertionError("a deck was built")

    monkeypatch.setattr(review_data, "snapshot", built)
    monkeypatch.setattr(review_data, "_build_items", built)
    assert get(plugin, "/kev")[1]["ungraded"] == 1
    pair(tree, "the second invented turn, long enough", 1, laya=False, kev=True)
    status, body = get(plugin, "/kev")
    assert status == 200 and body["ungraded"] == 2


def test_only_what_was_appended_is_looked_at_again(tree, monkeypatch):
    for i in range(5):
        pair(tree, f"invented turn {i}, long enough to read", i, laya=True, kev=False)
    assert kev_count.ungraded(tree.base) == 5
    looked = []
    monkeypatch.setattr(review_data, "has_verdict", lambda row, _spec: looked.append(row["decision_id"]) or True)
    assert kev_count.ungraded(tree.base) == 5 and looked == []
    pair(tree, "one more invented turn, long enough", 6, laya=True, kev=False)
    assert kev_count.ungraded(tree.base) == 6 and len(looked) == 1


class Walk:
    """A store that changes one random way at a time."""

    def __init__(self, tree, seed: int) -> None:
        self.tree, self.random, self.minute = tree, random.Random(seed), 0
        self.texts: list[str] = []
        self.pairs: list[str] = []
        self.agent: set[str] = set()
        self.study = False
        review_data.use_addressees(lambda: FakeAddressees(agent=self.agent, workers={"wt-step"}, stamp=len(self.agent)))

    def flip(self) -> bool:
        return self.random.random() < 0.5

    def turn(self, **more) -> None:
        self.minute += 1
        text = f"invented turn {self.minute} of a walk, long enough to read"
        self.texts.append(text)
        subject = {"subject": self.random.choice(["vc-1", "vc-2", "wt-step"])} if more.get("in_ledger", True) else {}
        self.pairs.append(pair(self.tree, text, self.minute, laya=self.flip(), kev=self.flip(), **subject, **more))

    def aged_out(self) -> None:
        self.turn(in_ledger=False)

    def another_kev(self) -> None:
        self.turn(fingerprint=self.random.choice(["00112233445566aa", "ffffffffffffffff"]))

    def refused_text(self) -> None:
        """A notice the surface takes for no hand-off."""
        self.minute += 1
        [notice] = [text for text in NOTICES if not REVIEW_SURFACES[SURFACE].admits(text)][:1]
        self.pairs.append(pair(self.tree, notice, self.minute, laya=True, kev=False))

    def judged_again(self) -> None:
        if self.texts:
            self.minute += 1
            text = self.random.choice(self.texts)
            if self.flip():
                pair(self.tree, text, self.minute, laya=self.flip(), kev=self.flip())
            else:
                record(self.tree, text, 0.9, clock=lambda: NOON.replace(day=31), subject=self.random.choice(["vc-9", "wt-step"]))

    def abstained(self) -> None:
        """The newest verdict on a text says nothing, so no live lane has a card for it."""
        if self.texts and (path := self.tree.path(ACTIVE)).exists():
            row = json.loads(path.read_text().splitlines()[-1])
            if row["kind"] == "decision":
                self.minute += 1
                again = {"decision_id": f"20261231T230000-{self.minute:012x}", "at": f"2027-01-01T00:{self.minute % 60:02}:00Z"}
                self.tree.append_jsonl(ACTIVE, {**row, **again, "decisions": [{**row["decisions"][0], "abstain": True}]})

    def text_dropped(self) -> None:
        """The ledger kept a verdict and not its text."""
        self.turn()
        path = self.tree.path(ACTIVE)
        *before, last = path.read_text().splitlines()
        files.replace_whole(
            path, "".join(f"{line}\n" for line in [*before, json.dumps({**json.loads(last), "state": None})]).encode()
        )

    def exported(self) -> None:
        some = self.random.sample(self.texts, min(4, len(self.texts)))
        keys = self.tree.unlabelled(some)
        self.tree.labels({key: self.flip() for key in keys if self.flip()})

    def graded(self) -> None:
        if self.pairs:
            operator(self.tree, self.random.choice(self.pairs), self.random.choice(["agree", "flip", "skip"]))

    def undone(self) -> None:
        live = list(review_log.read_fold(self.tree.base, SURFACE)[1].live)
        if live:
            row = review_log.undo_row(answer_id=self.random.choice(live), at="2026-12-31T00:00:00Z", surface=SURFACE)
            self.tree.append_jsonl("data/agent-open-work-operator.jsonl", row)

    def linked_to_an_agent(self) -> None:
        verdicts = list(snap(self.tree).items.verdicts)
        if verdicts:
            self.agent.add(self.random.choice(verdicts))

    def held(self) -> None:
        recent = snap(self.tree).items.recent
        if recent and not self.study:
            self.study = True
            drawn(self.tree, [self.random.choice(recent)[1]["text"]], drawn_at="2027-01-05T00:00:00Z")

    def rotated(self) -> None:
        path = self.tree.path(ACTIVE)
        if path.exists():
            path.rename(path.with_name(f"{SURFACE}-20270101T{self.minute // 60:02}{self.minute % 60:02}00.jsonl"))

    def oldest_pairs_dropped(self) -> None:
        path = paths.kev_live_path(self.tree.base)
        if path.exists():
            files.replace_whole(path, b"".join(path.read_bytes().splitlines(keepends=True)[2:]))


NOTICES = ("You've hit your session limit · resets 3pm", "You've hit your limit · resets 3pm", "[Request interrupted by user]")
STEPS = [name for name, step in vars(Walk).items() if callable(step) and not name.startswith("_") and name != "flip"]


@pytest.mark.parametrize("seed", range(12))
def test_the_count_is_the_lists_after_every_kind_of_change(tree, seed):
    walk, seen = Walk(tree, seed), set()
    for _ in range(60):
        step = walk.random.choice([*STEPS, *["turn"] * 12])
        getattr(walk, step)()
        seen.add(count := listed(tree))
        assert kev_count.ungraded(tree.base) == count, step
    assert len(seen) > 3, "the walk went somewhere"


def test_a_store_that_is_not_there_waits_for_nothing(tmp_path):
    assert kev_count.ungraded(None) == 0 and kev_count.ungraded(tmp_path / "none") == 0


# ── the followers ──


def test_a_follower_gives_each_row_once_and_says_when_the_file_is_another(tmp_path):
    path = tmp_path / "rows.jsonl"
    follower = files.Follower(files.JsonlTail(path, 1000))
    assert follower.read() == (files.MISSING, True, [])
    path.write_text('{"n": 1}\n{"n": 2}\n')
    assert follower.read() == (files.OK, True, [{"n": 1}, {"n": 2}])
    assert follower.read() == (files.OK, False, [])
    with path.open("a") as out:
        out.write('{"n": 3}\n')
    assert follower.read() == (files.OK, False, [{"n": 3}])
    files.replace_whole(path, b'{"n": 2}\n{"n": 3}\n{"n": 4}\n')
    assert follower.read() == (files.OK, True, [{"n": 2}, {"n": 3}, {"n": 4}]), "same length and more: still another file"
    path.unlink()
    assert follower.read() == (files.MISSING, True, [])


def test_the_ledgers_follower_gives_what_a_whole_read_gives(tree):
    follower, kept = ledger.Follower(tree.base, SURFACE), []

    def take() -> bool:
        anew, rows = follower.read()
        kept[:] = [*([] if anew else kept), *rows]
        assert kept == list(ledger.iter_rows(tree.base, SURFACE))
        return anew

    assert take() is True and kept == []
    record(tree, "an invented turn, long enough to read", 0.2)
    take()
    record(tree, "another invented turn, long enough", 0.2)
    assert take() is False and len(kept) == 2
    path = tree.path(ACTIVE)
    path.rename(path.with_name(f"{SURFACE}-20270101T000000.jsonl"))
    record(tree, "a third invented turn, long enough", 0.2)
    assert take() is True and len(kept) == 3
    assert take() is False


def test_a_pass_over_the_turns_that_was_not_finished_loses_none(tree):
    """A held turn missed once would be missed for good (`study.py`: IT FAILS CLOSED)."""
    for i in range(3):
        record(tree, f"invented turn {i}, long enough to read", 0.2)
    store = turns.Store(tree.base, SURFACE)
    first = next(iter(store.fresh()))
    rest = list(store.fresh())
    assert len({first.key, *(said.key for said in rest)}) == 3 and list(store.fresh()) == []
