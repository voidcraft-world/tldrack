"""How well the matcher tells a known bug from a new one, and what the store asks of it.

The measure is a filing: a rack that holds one report of every problem, and an agent about to file another. RIGHT is a strong
match with its own problem, WRONG a strong match with any other. Every report has its turn as the one that is held. The
reports are invented: `finding_match_reports.py`.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest
from finding_match_reports import HELD_OUT, NEAR, TUNING
from test_findings import A, B, report, store_at

from tldrack import finding_match
from tldrack.finding_match import STRONG, STRONG_SHARED, WEAK, closest, terms_of
from tldrack.findings import (
    FINDING_MATCHES_MAX,
    FINDING_STORE_MAX,
    FindingDecision,
    FindingFixClaim,
    FindingLink,
    FindingMatchRequest,
    FindingStore,
)
from tldrack.rack_db import RackDb

BOTH = {**TUNING, **HELD_OUT}


@dataclass
class Measured:
    asked: int = 0
    right: int = 0
    wrong: int = 0

    @property
    def precision(self) -> float:
        return self.right / (self.right + self.wrong)

    @property
    def recall(self) -> float:
        return self.right / self.asked


def measure(reports: Mapping[str, tuple[str, ...]]) -> Measured:
    said = Measured()
    for turn in range(max(map(len, reports.values()))):
        held = {problem: texts[turn % len(texts)] for problem, texts in reports.items()}
        for problem, texts in reports.items():
            if turn >= len(texts):
                continue  # each of its reports has been the one that is held
            for text in texts:
                if text == held[problem]:
                    continue
                strong = [found.problem for found in closest(text, list(held.items()), FINDING_MATCHES_MAX) if found.strong]
                said.asked += 1
                said.right += problem in strong
                said.wrong += any(other != problem for other in strong)
    return said


def test_the_reports_are_enough_to_say_anything():
    assert sum(map(len, TUNING.values())) >= 40 and len(TUNING) >= 12 and len(NEAR) >= 12
    assert not TUNING.keys() & HELD_OUT.keys()


@pytest.mark.parametrize("reports, recall", [(TUNING, 0.80), (HELD_OUT, 0.40), (BOTH, 0.70)], ids=["tuning", "held out", "both"])
def test_no_report_is_stopped_for_another_bug_and_most_known_ones_are(reports, recall):
    """The held-out recall is the honest one: about half the reports that no cut was chosen on. The rest are filed, as today."""
    said = measure(reports)
    assert said.wrong == 0 and said.precision == 1.0
    assert said.recall >= recall, said


@pytest.mark.parametrize("one, other", NEAR, ids=lambda problem: problem)
def test_two_bugs_in_one_place_are_never_a_strong_match(one, other):
    for text in BOTH[one]:
        for held in BOTH[other]:
            for asked, known in ((text, held), (held, text)):
                assert not any(found.strong for found in closest(asked, [("f", known)], 5)), (asked, known)


def test_the_same_words_are_the_same_bug_however_few_or_common():
    for text in ("It does not work", "Crash", "  the list\nflickers "):
        assert closest(" ".join(text.split()), [("f", text)], 5) == [finding_match.Alike("f", 1.0, strong=True)]
    assert closest("It does not work", [("f", "It never works")], 5) == []
    assert closest("anything", [], 5) == []


def test_one_word_in_common_is_no_match_and_two_are_too_few_to_stop_a_report():
    assert closest("The orchard gate", [("f", "An orchard burns")], 5) == []
    (found,) = closest("Orchard gate rusts", [("f", "The orchard gate squeaks")], 5)
    assert found.score >= STRONG and STRONG_SHARED > 2 and not found.strong


def test_reports_that_name_two_tests_are_about_two_tests():
    said = "{} fails near midnight UTC because it reads the wall clock"
    one, other = said.format("test_invoice_date"), said.format("test_reminder_hour")
    assert not closest(one, [("f", other)], 5)[0].strong
    assert closest(one, [("f", said.format("tests/test_billing.py::test_invoice_date"))], 5)[0].strong


def test_a_rare_word_counts_more_than_a_common_one():
    others = [(f"f-{n}", f"The board shows a stale number {n}") for n in range(30)]
    known = [*others, ("board", "The board keeps its colour"), ("quince", "The quince keeps its colour")]
    ranked = {found.problem: found.score for found in closest("A board and a quince keep their colour", known, 40)}
    assert ranked["quince"] > ranked["board"] > 0


def test_a_problems_own_repeats_do_not_make_its_words_common():
    texts = TUNING["webhook-retry"]
    once = closest(texts[1], [("f", texts[0])], 5)[0].score
    often = closest(texts[1], [("f", texts[0])] * 60, 5)[0].score
    assert once == often


def test_strong_comes_first_then_the_closest_each_problem_once():
    known = [(problem, text) for problem, texts in TUNING.items() for text in texts]
    found = closest(TUNING["map-leak"][0], known, 5)
    assert found[0].problem == "map-leak" and found[0].strong and len({each.problem for each in found}) == len(found) <= 5
    assert found == sorted(found, key=lambda each: (not each.strong, -each.score))
    assert all(each.score >= WEAK for each in found)


def test_code_is_read_as_places_and_names():
    said = terms_of(
        "See parcel/export/csv_writer.py:12:4. Then `write_row` and TrackingMap, with --dry-run and datetime.now() in sync.lock."
    )
    assert said.places == {"csv_writer.py", "sync.lock"} and said.names == {"write_row", "trackingmap", "--dry-run"}
    assert {"csv", "writer", "row", "track", "map", "dry"} <= said.words
    assert terms_of("tests/test_labels.py::test_labels_are_sorted").tests() == {"test_labels_are_sorted"}
    assert terms_of("drops dropped dropping").words == {"drop"}
    assert "münch" in terms_of("Münche").words, "letters of any script"


def test_a_pasted_blob_is_as_cheap_as_prose():
    for unit in ("a", "a/", "a.", "aB", "a_", "-", "a:", "::"):
        started = time.perf_counter()
        closest(unit * 4096, [("f", unit * 4095 + "b")], 5)
        assert time.perf_counter() - started < 1.0, unit


def test_the_terms_of_a_full_store_stay_read():
    assert terms_of.cache_info().maxsize > FINDING_STORE_MAX


# ── The store's match ─────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def store(tmp_path: Path) -> FindingStore:
    return store_at(tmp_path / "rack.sqlite")


def file(store: FindingStore, description: str, submission_id: str, producer=A) -> str:
    return store.capture(report(submission_id, description=description), producer).id


def test_a_problem_answers_by_its_head_with_where_it_stands(store):
    first, second = TUNING["webhook-retry"][:2]
    head, member = file(store, first, "sub-hook-01"), file(store, "Deliveries pile up", "sub-hook-02", B)
    store.link(FindingLink(member, 1, "repeat", head))
    (found,) = store.match(FindingMatchRequest("Deliveries pile up"))
    assert found.wire() == {"id": head, "description": first, "state": "open", "fix": None, "strength": "strong"}

    store.claim(FindingFixClaim("fix-hook-01", member, "https://example.com/pull/7"), B)
    (found,) = store.match(FindingMatchRequest(second))
    assert (found.id, found.strength, found.problem.fix["ref"]) == (head, "strong", "https://example.com/pull/7")

    store.transition(FindingDecision("dismiss", head, 1, "By design"))
    store.transition(FindingDecision("dismiss", member, 3, "By design"))
    assert store.match(FindingMatchRequest(second))[0].problem.state == "dismissed", "every state answers"


def test_a_repeats_own_words_are_not_compared(store):
    head = file(store, "The label is lost", "sub-hook-01")
    store.capture(report("sub-hook-02", description="Renamed boards turn blank", repeats=head), B)
    assert store.match(FindingMatchRequest("Renamed boards turn blank")) == ()


def test_the_descriptions_are_read_in_one_statement_whatever_the_store_holds(tmp_path):
    """The number of statements does not grow with the store, nor with what matches."""
    ran: list[str] = []

    class Traced(RackDb):
        def _open(self):
            conn = super()._open()
            conn.set_trace_callback(ran.append)
            return conn

    path = tmp_path / "rack.sqlite"
    store = store_at(path, Traced(path))
    counted = []
    for n in range(3):
        file(store, f"The orchard gate squeaks at dawn {n}", f"sub-gate-0{n}")
        ran.clear()
        assert len(store.match(FindingMatchRequest("The orchard gate squeaks at dawn"))) == n + 1
        counted.append(sum(said.lstrip().startswith("SELECT") for said in ran))
    assert counted[0] > 0 and len(set(counted)) == 1
