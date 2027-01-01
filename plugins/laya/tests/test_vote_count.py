"""The count of waiting turns on `GET /votes` and `GET /kev`: the list's own number, with no deck built. Every turn, vote and
grade is invented."""

from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

import pytest

from laya_bridge import files, lab_files, ledger, paths, review_data, review_log, rows, turns, vote_count, votes
from laya_bridge.review_surfaces import REVIEW_SURFACES

from test_kev_live import NOON, pair, plugin  # noqa: F401
from test_vote_routes import opus
from test_review_data import SURFACE, FakeAddressees, operator, public_golden, record, snap  # noqa: F401
from test_review_routes import get
from test_study import drawn

ACTIVE = f"ledger/{SURFACE}.jsonl"


def listed(tree, view=votes.VOTERS) -> int:
    return review_data.votes_side(snap(tree), tree.base, view).ungraded


def ungraded(base) -> int | None:
    return vote_count.count(base).ungraded


def test_the_status_builds_no_deck_also_right_after_a_ledger_write(tree, plugin, monkeypatch):  # noqa: F811
    pair(tree, "the first invented turn, long enough", 0, laya=True, kev=False)
    assert listed(tree) == 1

    def built(*_, **__):
        raise AssertionError("a deck was built")

    monkeypatch.setattr(review_data, "snapshot", built)
    monkeypatch.setattr(review_data, "_build_items", built)
    assert get(plugin, "/kev")[1]["ungraded"] == get(plugin, "/votes")[1]["ungraded"] == 1
    pair(tree, "the second invented turn, long enough", 1, laya=False, kev=True)
    opus(tree, "the third invented turn, long enough", 2, laya=True, opus=False)
    assert get(plugin, "/kev")[1]["ungraded"] == 2
    status, body = get(plugin, "/votes")
    assert status == 200 and body["ungraded"] == 3


#: Each route of this plugin that every open rack page asks by itself, without its mount: `ui/tests/unit/rack-polled-routes.test.ts`.
POLLED = [
    route.removeprefix("/plugin/laya")
    for kind in json.loads(
        (Path(__file__).resolve().parents[3] / "schemas/tests/fixtures/rack-polled-routes.json").read_text(encoding="utf-8")
    ).values()
    for route in kind
    if route.startswith("/plugin/laya/")
]


@pytest.mark.parametrize("route", POLLED)
def test_a_route_that_every_rack_polls_reads_no_turn_again_after_a_ledger_write(tree, plugin, route):  # noqa: F811
    """Function calls and no clock. The deck is built whole after such a write, some hundreds for each turn it holds."""

    def calls_after_a_write(held: int) -> int:
        for i in range(written[0], held):
            pair(tree, f"invented turn {i}, long enough to read", i, laya=True, kev=False)
        assert get(plugin, route)[0] == 200
        pair(tree, f"invented turn {held}, long enough to read", held, laya=True, kev=False)
        written[0] = held + 1
        made = []
        sys.setprofile(lambda _frame, event, _arg: made.append(event) if event in ("call", "c_call") else None)
        try:
            assert get(plugin, route)[0] == 200
        finally:
            sys.setprofile(None)
        return len(made)

    written = [0]
    few, many = calls_after_a_write(5), calls_after_a_write(45)
    assert (many - few) / 40 < 40, "calls for each turn: count from the stored rows, and build no deck"


def test_only_what_was_appended_is_looked_at_again(tree, monkeypatch):
    for i in range(5):
        pair(tree, f"invented turn {i}, long enough to read", i, laya=True, kev=False)
    assert ungraded(tree.base) == 5
    looked = []
    monkeypatch.setattr(review_data, "has_verdict", lambda row, _spec: looked.append(row["decision_id"]) or True)
    assert ungraded(tree.base) == 5 and looked == []
    pair(tree, "one more invented turn, long enough", 6, laya=True, kev=False)
    assert ungraded(tree.base) == 6 and len(looked) == 1
    asked = []
    turn_of = votes.turn_of
    monkeypatch.setattr(votes, "turn_of", lambda said: asked.append(said) or turn_of(said))
    opus(tree, "invented turn 1, long enough to read", 1, laya=True, opus=True, in_ledger=False)
    assert ungraded(tree.base) == 6 and len(asked) == len(vote_count.VIEWS), "one turn, once a view"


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

    def opus_turn(self, **more) -> None:
        """A turn only Opus answered."""
        self.minute += 1
        text = f"invented turn {self.minute} of a walk, long enough to read"
        self.texts.append(text)
        self.pairs.append(opus(self.tree, text, self.minute, laya=self.flip(), opus=self.flip(), **more))

    def opus_later(self) -> None:
        """Opus answers a turn that is there already: on the very decision, or on what that text was judged at since."""
        path = paths.kev_live_path(self.tree.base)
        if path.exists() and (held := [json.loads(line) for line in path.read_text().splitlines()]):
            row = self.random.choice(held)
            served = {name: value for name, value in row.items() if name not in ("v", "finalist", "fingerprint", "cut", "p")}
            vote = lab_files.opus_vote_row(
                **{**served, "p": self.random.choice([0.07, 0.5, 0.93]), "model": votes.OPUS_MODEL, "prompt": "0123456789ab"}
            )
            self.tree.append_jsonl("shadow/opus-votes.jsonl", vote)

    def another_prompt(self) -> None:
        self.opus_turn(prompt=self.random.choice(["0123456789ab", "ba9876543210"]))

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
        path = self.random.choice([paths.kev_live_path, paths.opus_votes_path])(self.tree.base)
        if path.exists():
            files.replace_whole(path, b"".join(path.read_bytes().splitlines(keepends=True)[2:]))

    def opus_file_gone(self) -> None:
        if self.random.random() < 0.3:
            paths.opus_votes_path(self.tree.base).unlink(missing_ok=True)


NOTICES = ("You've hit your session limit · resets 3pm", "You've hit your limit · resets 3pm", "[Request interrupted by user]")
STEPS = [name for name, step in vars(Walk).items() if callable(step) and not name.startswith("_") and name != "flip"]


@pytest.mark.parametrize("seed", range(12))
def test_the_count_is_the_lists_after_every_kind_of_change(tree, seed):
    walk, seen = Walk(tree, seed), set()
    for _ in range(60):
        step = walk.random.choice([*STEPS, *["turn"] * 10, *["opus_later"] * 6])
        getattr(walk, step)()
        seen.add(count := listed(tree))
        assert ungraded(tree.base) == count, step
        assert vote_count.count(tree.base, ("kev",)).ungraded == listed(tree, ("kev",)), step
    assert len(seen) > 3, "the walk went somewhere"


def test_a_store_that_is_not_there_waits_for_nothing(tmp_path):
    assert ungraded(None) == 0 and ungraded(tmp_path / "none") == 0


def test_it_says_when_each_voter_last_answered_by_its_rows(tree):
    assert vote_count.count(tree.base).last_vote_at == {"kev": None, "opus": None}
    pair(tree, "a later invented turn, long enough", 9, laya=True, kev=True)
    pair(tree, "an earlier invented turn, long enough", 3, laya=True, kev=True)
    tree.append_jsonl("shadow/opus-votes.jsonl", {"v": 1, "scored_at": "2026-12-30T12:10:00Z"})  # no vote
    assert vote_count.count(tree.base).last_vote_at == {"kev": "2026-12-30T12:09:00Z", "opus": None}


# ── what it costs ──

LEDGER_ROWS, VOTES_EACH, GRADES = 40_000, 16_000, 2_000


def test_right_after_a_write_it_takes_under_20_ms_on_a_store_of_40000_rows(tree):
    """The best of a few, so a busy machine does not fail it: a pass over the whole store is some twenty times the limit. The
    first write here rotates the ledger, which is such a pass."""
    first = pair(tree, "turn 0 of a large invented store", 0, laya=True, kev=False)
    opus(tree, "turn 0 of a large invented store", 0, laya=True, opus=True, in_ledger=False)
    files_of = {name: tree.path(name) for name in (ACTIVE, "shadow/kev-live.jsonl", "shadow/opus-votes.jsonl")}
    [decision, kev_row, opus_row] = [json.loads(path.read_text().splitlines()[0]) for path in files_of.values()]
    assert kev_row["key"] == first
    lines: dict[str, list[str]] = {name: [] for name in files_of}
    keys = []
    for i in range(1, LEDGER_ROWS):
        text = f"turn {i} of a large invented store"
        digest, at = rows.state_digest(text), f"2026-12-{1 + i // 1440:02}T{i // 60 % 24:02}:{i % 60:02}:00Z"
        same = {"decision_id": f"202612{1 + i // 1440:02}T{i // 60 % 24:02}{i % 60:02}00-{i:012x}", "at": at}
        lines[ACTIVE].append(json.dumps({**decision, **same, "state": text, "state_hash": digest}))
        if i >= LEDGER_ROWS - VOTES_EACH:
            keys.append(digest[:16])
            for name, row, p in (
                ("shadow/kev-live.jsonl", kev_row, 0.6 * (i % 5 == 0)),
                ("shadow/opus-votes.jsonl", opus_row, i % 7 / 7),
            ):
                lines[name].append(json.dumps({**row, **same, "key": digest[:16], "p": p}))
    for name, path in files_of.items():
        files.replace_whole(path, "".join(f"{line}\n" for line in lines[name]).encode())
    for key in keys[:GRADES]:
        operator(tree, key, "agree")
    review_data.use_addressees(lambda: FakeAddressees(agent=set(), workers=set()))
    before = ungraded(tree.base)
    assert before == listed(tree) and before > 5_000
    took = []
    for i in range(8):
        text = f"one more invented turn {i}, long enough"
        if i % 2:
            pair(tree, text, 60 + i, laya=True, kev=False)
        else:
            opus(tree, text, 60 + i, laya=True, opus=False)
        began = time.perf_counter()
        counted = ungraded(tree.base)
        took.append(time.perf_counter() - began)
        assert counted == before + i + 1
    assert min(took) < 0.020, took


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
