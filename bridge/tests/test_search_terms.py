"""The search box's grammar against the vectors the page reads too, in both forms a text is searched in."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tldrack.ledger.search_terms import find_term, find_term_utf8, query_terms

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/search-vectors.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", VECTORS["queries"], ids=lambda case: case["why"])
def test_a_query_is_these_terms(case):
    assert query_terms(case["query"]) == case["terms"]


@pytest.mark.parametrize("case", VECTORS["texts"], ids=lambda case: case["why"])
def test_a_text_says_every_term_or_not(case):
    lowered = case["text"].lower()
    # The bytes lie between others that would complete the match, which must not count.
    before, inside, after = "merge ".encode(), lowered.encode(), " plan".encode()
    block, start, end = before + inside + after, len(before), len(before) + len(inside)
    says = []
    for term in query_terms(case["query"]):
        at, byte = find_term(lowered, term), find_term_utf8(block, term, start, end)
        assert byte == (start + len(lowered[:at].encode()) if at >= 0 else -1)
        says.append(at >= 0)
    assert all(says) is case["says"]
