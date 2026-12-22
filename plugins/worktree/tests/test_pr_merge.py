"""What an open pull request waits for: the request, the words, and how long an answer stands."""

import json

import pytest

from worktree.pr_merge import NUMBERS_MAX, STALE_SECONDS, MergeWords, build_merge_command, merge_word, parse_merge_words


def pr(number: int = 1, *, checks: str | None = "SUCCESS", **fields) -> dict:
    rollup = {"state": checks} if checks else None
    return {
        "number": number,
        "state": "OPEN",
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "reviewDecision": None,
        "commits": {"nodes": [{"commit": {"statusCheckRollup": rollup}}]},
        **fields,
    }


def answer(*prs: object, **extra) -> str:
    return json.dumps({"data": {"repository": {f"p{i}": row for i, row in enumerate(prs)}}, **extra})


@pytest.mark.parametrize(
    ("row", "word"),
    [
        (pr(), "ready"),
        (pr(checks=None), "ready"),
        (pr(mergeStateStatus="HAS_HOOKS"), "ready"),
        (pr(mergeable="CONFLICTING", mergeStateStatus="DIRTY", checks="FAILURE", isDraft=True), "conflict"),
        (pr(checks="FAILURE", mergeStateStatus="UNSTABLE"), "failing"),
        (pr(checks="ERROR", mergeStateStatus="BLOCKED"), "failing"),
        (pr(reviewDecision="CHANGES_REQUESTED", mergeStateStatus="BLOCKED"), "changes"),
        (pr(isDraft=True, checks="PENDING", mergeStateStatus="DRAFT"), "draft"),
        (pr(checks="PENDING", mergeStateStatus="UNSTABLE"), "running"),
        (pr(reviewDecision="REVIEW_REQUIRED", mergeStateStatus="BLOCKED"), "review"),
        (pr(mergeStateStatus="BEHIND"), "behind"),
        (pr(mergeStateStatus="BLOCKED"), "blocked"),
        # GitHub is still working it out: unknown, and never "ready".
        (pr(mergeable="UNKNOWN", mergeStateStatus="UNKNOWN"), None),
        # A red check is red whatever the merge half says.
        (pr(mergeable="UNKNOWN", mergeStateStatus="UNKNOWN", checks="FAILURE"), "failing"),
    ],
)
def test_the_word_is_the_worst_thing_it_waits_for(row, word):
    assert merge_word(row) == word


def test_one_request_names_every_pr_once():
    command = build_merge_command([12, 7, 12])
    assert command[:3] == ["gh", "api", "graphql"] and "owner={owner}" in command and "name={repo}" in command
    query = command[-1]
    assert query.count("...m}") == 2 and query.index("number:7)") < query.index("number:12)")
    assert build_merge_command(range(1, NUMBERS_MAX + 50))[-1].count("...m}") == NUMBERS_MAX


def test_the_prs_still_open_are_read_beside_one_that_is_gone():
    text = answer(pr(3), None, pr(4, state="MERGED"), pr(5, checks="FAILURE"), errors=[{"type": "NOT_FOUND"}])
    assert parse_merge_words(text) == {3: "ready", 5: "failing"}


@pytest.mark.parametrize("text", [None, "", "not json", "[]", "{}", '{"data": null}', '{"data": {"repository": null}}'])
def test_what_is_no_answer_is_none_and_not_nothing_open(text):
    assert parse_merge_words(text) is None


def test_an_answer_replaces_the_last_and_goes_stale():
    now = [100.0]
    words = MergeWords(clock=lambda: now[0])
    assert words.get(3) is None
    words.replace({3: "ready", 4: "conflict"})
    assert (words.get(3), words.get(4), words.get(None)) == ("ready", "conflict", None)
    words.replace({4: "ready"})
    assert (words.get(3), words.get(4)) == (None, "ready")
    now[0] += STALE_SECONDS + 1
    assert words.get(4) is None
