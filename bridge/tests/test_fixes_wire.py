"""The names of a fix job (`tldrack/fixes/wire.py`) against the exchange that a store will replay,
`schemas/tests/fixtures/fixes-exchange.json`. `schemas/tests/twins.test.ts` holds each constant to the TypeScript owner.
Here: that the patterns read a link in Python as they do there, and that the words agree with the rest of the bridge."""

import json
from pathlib import Path

import pytest

from tldrack import findings
from tldrack.features import BRIDGE_FEATURES
from tldrack.fixes import wire
from tldrack.lessons import wire as lessons

EXCHANGE = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/fixes-exchange.json").read_text(encoding="utf-8")
)
STEPS = [step for scenario in EXCHANGE["scenarios"] for step in scenario["steps"]]


@pytest.mark.parametrize("link", EXCHANGE["links"], ids=lambda link: link["ref"])
def test_a_link_names_the_same_change_as_in_the_browser(link):
    pull, commit = wire.FIX_PULL_RE.fullmatch(link["ref"]), wire.FIX_COMMIT_RE.fullmatch(link["ref"])
    change = link["change"] if isinstance(link["change"], dict) else {}
    on_github = change.get("repository") is not None
    assert bool(pull) == (change.get("kind") == "pull")
    assert bool(commit) == (on_github and change["kind"] == "commit")
    if pull:
        owner, name, number = pull.groups()
        assert (f"{owner}/{name}", int(number)) == (change["repository"], change["number"])
        assert link["pull_request"] == f"https://github.com/{owner}/{name}/pull/{number}"
    if commit:
        owner, name, digest = commit.groups()
        assert (f"{owner}/{name}", digest) == (change["repository"], change["commit"])


def test_every_refusal_of_the_exchange_has_the_status_of_its_code():
    own = [step for step in STEPS if {"act", "verb", "read", "count"} & step.keys()]
    refused = [step for step in [*own, *EXCHANGE["others"]] if step["reply"].get("code")]
    assert {step["reply"]["code"] for step in refused} == set(wire.FIX_REFUSALS)
    for step in refused:
        assert step["status"] == wire.FIX_REFUSALS[step["reply"]["code"]], step["note"]


def test_a_change_moves_a_job_between_states_there_are():
    for moves in wire.FIX_CHANGES.values():
        assert {*moves, *moves.values()} <= set(wire.FIX_STATES)
    leaves = {state for moves in wire.FIX_CHANGES.values() for state in moves}
    assert set(wire.FIX_AT_WORK) < set(wire.FIX_UNSETTLED) < leaves


def test_a_job_uses_the_words_of_what_it_is_about():
    standings = {*lessons.LESSON_STATES, *lessons.LESSON_BACKS, "came_back", "fix_waits", "open", *findings.FINDING_STATES}
    assert set(wire.FIX_READY_HOLDS) < set(wire.FIX_STARTS) <= standings
    assert wire.FIXES_FEATURE in {feature.key for feature in BRIDGE_FEATURES}
    assert wire.FIX_REASON_MAX_BYTES == findings.FINDING_NOTE_MAX_BYTES
    # A job's id is the `submission_id` of its claim on a finding.
    assert findings.FINDING_SUBMISSION_ID_RE.fullmatch("FIX-0a1b2c3d") and wire.FIX_JOB_RE.fullmatch("FIX-0a1b2c3d")
