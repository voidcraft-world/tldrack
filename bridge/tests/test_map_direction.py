"""How wide and how deep the work of a project went (`project_map/direction.py`, `direction_routes.py`).

What is counted is checked by hand on rows that are written out here, each as `history_sources.py` makes it. The exchange that the
browser reads too is what those rows come to. The last part runs on a real rack over HTTP. Every name is invented."""

import copy
import json
from dataclasses import replace
from pathlib import Path
import subprocess

import pytest
from test_map_features import PAGE, Shop, new, under
from test_map_ideas import WHY
from test_map_merge_scope import Repo, merged_step
from test_map_routes import BOATS, OPERATOR
from test_map_store import OPERATOR as THE_OPERATOR, edge, read
from test_map_visibility import Rack
from test_memory_routes import PANE_OF
from test_playbook_store import agent, body_of, started

from tldrack.features import PLAYBOOKS
from tldrack.playbooks.store import PlaybookStore
from tldrack.project_map import direction, direction_routes, merge_scope, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.direction import (
    DAY_SECONDS,
    MAP_EVIDENCE_KINDS,
    Evidence,
    Mapped,
    Windows,
    body_of as entries_of,
    places_of,
)
from tldrack.project_map.features import FeatureRules
from tldrack.project_map.history_sources import HistoryRecord
from tldrack.project_map.merge_scope import landing_commits
from tldrack.project_map.run_sources import COVERED, NONE_RECORDED, record_id
from tldrack.project_map.store import MapEvent

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-direction.json"
RUN = "R1231-00aa"
REPO = "boats-0a0a0a0a"
PR = "https://github.com/o/boats/pull/"
#: The clock of every hand-written case, in days and in seconds.
TODAY = 100
NOW = TODAY * DAY_SECONDS


def day(number):
    """Noon of a day. With windows of 14 days, 86 to 99 is this one and 72 to 85 the one before."""
    return number * DAY_SECONDS + DAY_SECONDS // 2


# ── Rows by hand ──────────────────────────────────────────────────────────────────────────────────────────────────


class Book:
    """The evidence of one project, written out row by row."""

    def __init__(self, project):
        self.project = project
        self.rows = [self._row("run", {"kind": "run", "run": RUN}, "Fold the boats", at=day(1))]
        self.coverage = dict.fromkeys(MAP_EVIDENCE_KINDS, COVERED)

    def _row(self, kind, locator, title, *, at=None, state="", ref=None, **more):
        ref = ref or (
            wire.source_id(self.project, locator) if "kind" in locator else record_id(kind, self.project, json.dumps(locator))
        )
        given = {"repo": REPO, "observed_at": NOW, "coverage": COVERED, **more}
        return HistoryRecord(id=ref, kind=kind, locator=locator, title=title, state=state, effective_at=at, **given)

    def add(self, kind, locator, title, **more):
        row = self._row(kind, locator, title, **more)
        self.rows.append(row)
        return row.id

    def of_step(self, kind, step):
        return {"kind": kind, "run": RUN, "step": step}

    def step(self, name, title=None, *, plan=(), at=None, state="closed"):
        return self.add("step", self.of_step("step", name), title or f"Step {name}", about=plan, at=at, state=state)

    def merge(self, name, *paths, at, commit=None, pr=None, title=None, plan=()):
        """A step with a merge that was verified."""
        step = self.step(name, title, plan=plan)
        said = {"revision": commit or f"{len(self.rows):040x}", "link": PR + str(pr) if pr else None, "paths": paths}
        return self.add(
            "merge",
            self.of_step("merge", name),
            title or f"Step {name}",
            at=at,
            state="merge",
            proof="merge",
            about=(step,),
            **said,
        )

    def report(self, name, *, at, digest=None, title=None, plan=()):
        step = self.step(name, title, plan=plan)
        said = {"revision": f"sha256:{digest or len(self.rows):064x}", "proof": "report", "state": "report"}
        return self.add("report", self.of_step("report", name), title or f"Step {name}", at=at, about=(step,), **said)

    def decision(self, key, *steps, at, state="answered", title=None):
        about = tuple(wire.source_id(self.project, self.of_step("step", step)) for step in steps)
        locator = {"kind": "decision", "decision": key}
        return self.add("decision", locator, title or f"Which of {key}?", at=at, state=state, about=about)

    def plan(self, step, *paths, state="todo", at=None):
        locator = {"kind": "plan_step", "plan": "0" * 16, "step": step}
        return self.add("plan_step", locator, f"Plan {step}", planned=paths, state=state, at=at)

    def pull(self, number, *paths, at, state="merged", steps=()):
        about = tuple(wire.source_id(self.project, self.of_step("step", step)) for step in steps)
        said = {"link": PR + str(number), "paths": paths, "about": about}
        return self.add("pr", {"number": number}, f"Pull request {number}", at=at, state=state, **said)

    def fix(self, number, *, at, state="landed", pr=None, commit=None, about=(), paths=()):
        said = {"link": PR + str(pr) if pr else None, "revision": commit, "proof": "landed" if state != "claimed" else None}
        return self.add("fix", {"job": f"job-{number}"}, f"Fix {number}", at=at, state=state, about=about, paths=paths, **said)

    def review(self, number, step, *verdicts, at, standing="current"):
        about = (wire.source_id(self.project, self.of_step("step", step)),)
        for place, verdict in enumerate(verdicts):
            row = {"at": at, "state": verdict, "standing": standing, "about": about}
            self.add("review", {"review": f"audit-{number}"}, f"Task {place}", ref=f"review-{number:04}{place}", **row)

    def evidence(self):
        return Evidence(self.project, NOW, tuple(self.rows), self.coverage)

    def mapped(self, rules, *, cutoff=NOW, days=14):
        return Mapped(entries_of(self.evidence(), cutoff), rules, Windows(cutoff, days))


NAMES = ("hull", "sail", "mast", "flag", "shop", "dock")


def rules_for(*names, version=1, overrides=(), **globs):
    """Features that each own the directory of their name."""
    features = tuple(
        {"id": feature(name), "name": name.title(), "globs": globs.get(name, [f"{name}/**"])} for name in names or NAMES
    )
    return FeatureRules(version, day(1), features, tuple(overrides))


def feature(name):
    return f"feature-{NAMES.index(name) + 1:012x}"


def override(features, *, path=None, record=None):
    return {"path": path, "record": record, "features": [feature(name) for name in features]}


def tree_of(rules, **parents):
    """The same features, each under the one that is named."""
    above = {feature(name): feature(parent) for name, parent in parents.items()}
    return replace(rules, features=tuple(under(each, above.get(each["id"])) for each in rules.features))


def worked_out(mapped):
    return direction.project_direction(mapped, {feature(name): place for place, name in enumerate(NAMES, 1)})


def by_name(reply):
    return {row["name"].lower(): row for row in reply["features"]}


def breadth(reply):
    return {name: reply["breadth"][name] for name in ("current", "prior", "of")}


def merges(row):
    """Those of a feature that nothing proves, in this window and the one before."""
    return row["current"]["unproven_merges"], row["prior"]["unproven_merges"]


def counts(cell):
    return tuple(cell[name] for name in ("changes", "decisions", "experiments", "verifications", "further"))


@pytest.fixture
def book():
    return Book("prj-0a0a0a0a0a0a")


# ── Wide, and deep ────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_broad_change_is_one_change_in_five_features_and_no_depth(book):
    book.merge("S1", *(f"{name}/plan.md" for name in NAMES[:5]), "hull/again.md", at=day(90))
    reply = worked_out(book.mapped(rules_for()))
    assert breadth(reply) == {"current": 5, "prior": 0, "of": 6}
    assert counts(reply["totals"]["current"]) == (1, 0, 0, 0, 0)
    rows = by_name(reply)
    assert [counts(rows[name]["current"]) for name in NAMES] == [(1, 0, 0, 0, 0)] * 5 + [(0, 0, 0, 0, 0)]
    (entry,) = {ref for row in rows.values() for ref in row["current"]["entries"]}
    assert entry.startswith("entry-") and rows["dock"]["touch"] is None
    assert {row["touch"] for name, row in rows.items() if name != "dock"} == {"new"}


def test_five_dated_tests_on_one_question_are_depth_in_one_feature_and_no_breadth(book):
    for number in (3, 1, 5, 2, 4):
        book.report(f"S{number}", at=day(86 + number))
    book.decision("fold", *(f"S{number}" for number in range(1, 6)), at=day(86), state="asked")
    asked = record_id("decision", book.project, "fold")
    mapped = book.mapped(rules_for(overrides=[override(["hull"], record=asked)]))
    reply = worked_out(mapped)
    assert breadth(reply) == {"current": 0, "prior": 0, "of": 6}
    hull = by_name(reply)["hull"]
    assert counts(hull["current"]) == (0, 0, 5, 0, 4) and hull["touch"] is None
    tests = [entry for entry in mapped.body.entries if entry.id in hull["current"]["entries"]]
    assert [entry.at for entry in tests] == [day(86 + number) for number in range(1, 6)]
    question = wire.source_id(book.project, {"kind": "decision", "decision": "fold"})
    assert [(entry.questions, mapped.body.places[entry.id, question]) for entry in tests] == [
        ((question,), n) for n in range(1, 6)
    ]
    # An asked question is nobody's decision, so it is in the feature and does not count.
    assert hull["exceptions"] == 1 and reply["exceptions"] == [{"reason": "unsettled", "entries": 1}]


def test_the_same_totals_read_apart_when_one_spreads_and_the_other_deepens(book):
    other = Book(book.project)
    for number, name in enumerate(NAMES[:3], 1):
        book.merge(f"S{number}", f"{name}/a", at=day(90 + number))
        other.merge(f"S{number}", "hull/a", at=day(90 + number))
    wide, narrow = (worked_out(each.mapped(rules_for())) for each in (book, other))
    assert wide["totals"] == narrow["totals"]
    assert (wide["breadth"]["current"], narrow["breadth"]["current"]) == (3, 1)


def test_a_refactor_for_two_goals_is_one_change_on_both(book):
    plans = [book.plan("1.1"), book.plan("1.2")]
    for number, plan in enumerate(plans, 1):
        book.merge(f"S{number}", "hull/a", "sail/b", at=day(90), commit="c" * 40, plan=(plan,))
    decided = [book.decision(f"goal-{number}", f"S{number}", at=day(80 + number)) for number in (1, 2)]
    mapped = book.mapped(rules_for())
    reply = worked_out(mapped)
    assert counts(reply["totals"]["current"]) == (1, 0, 0, 0, 0) and reply["breadth"]["current"] == 2
    (change,) = mapped.counted("current")
    assert set(change.questions) == {*plans, *decided}
    assert sorted(row.locator["step"] for row in change.rows if row.kind == "merge") == ["S1", "S2"]
    # Each decision is about work in both features, and neither of them is counted twice in the total.
    assert counts(reply["totals"]["prior"]) == (0, 2, 0, 0, 0)
    assert [counts(by_name(reply)[name]["prior"]) for name in ("hull", "sail")] == [(0, 2, 0, 0, 0)] * 2
    assert by_name(reply)["hull"]["touch"] == "continuing"


def test_one_delivery_that_many_records_cite_counts_once(book):
    finding = book.add("finding", {"finding": "f-000000000001"}, "It leaks", at=day(87), state="resolved", ref="f-000000000001")
    book.merge("S1", "hull/a", at=day(92), commit="a" * 40, pr=7)
    book.fix(1, at=day(93), pr=7, about=(finding,))
    book.fix(2, at=day(94), commit="a" * 40)
    book.fix(3, at=day(89), pr=7, state="claimed")
    book.pull(7, at=day(91))
    for name in ("S2", "S3"):
        book.report(name, at=day(95), digest=77)
    mapped = book.mapped(rules_for())
    assert [entry.kind for entry in mapped.counted("current")] == ["change", "experiment"]
    change, experiment = mapped.counted("current")
    assert change.at == day(91), "the index says when it was merged, and the claim before it proves nothing"
    assert [row.kind for row in change.rows] == ["merge", "fix", "fix", "step", "pr", "fix"] and finding in change.questions
    assert len([row for row in experiment.rows if row.kind == "report"]) == 2


def test_two_fixes_are_joined_by_a_merge_that_names_what_each_does(book):
    book.fix(1, at=day(90), pr=8)
    book.fix(2, at=day(91), commit="b" * 40)
    assert len(book.mapped(rules_for()).counted("current")) == 2
    book.merge("S1", "hull/a", at=day(92), commit="b" * 40, pr=8)
    (change,) = book.mapped(rules_for()).counted("current")
    assert change.at == day(90)


# ── What does not count ───────────────────────────────────────────────────────────────────────────────────────────


def test_a_plan_is_no_work_even_when_it_is_ticked(book):
    book.plan("1.1", "hull/a", "sail/b")
    book.plan("1.2", "hull/c", state="done", at=day(95))
    mapped = book.mapped(rules_for())
    reply = worked_out(mapped)
    assert breadth(reply) == {"current": 0, "prior": 0, "of": 6}
    assert counts(reply["totals"]["current"]) == (0,) * 5
    assert reply["exceptions"] == [{"reason": "planned", "entries": 2}]
    assert [by_name(reply)[name]["exceptions"] for name in ("hull", "sail", "mast")] == [2, 1, 0]
    assert {by for entry in mapped.within(feature("hull")) for by in mapped.places[entry.id].features.values()} == {"planned"}


def test_what_a_plan_names_places_nothing_that_was_done_for_it(book):
    plan = book.plan("1.1", "hull/a")
    book.report("S1", at=day(90), plan=(plan,))
    mapped = book.mapped(rules_for())
    (report,) = mapped.counted("current")
    assert report.questions == (plan,) and mapped.places[report.id] == ({}, "unknown")


def test_no_time_is_unknown_and_never_the_day_it_was_seen(book):
    book.merge("S1", "hull/a", at=None)
    book.merge("S2", "hull/b", at=day(90))
    book.merge("S3", "sail/b", at=day(90))
    reply = worked_out(book.mapped(rules_for()))
    assert counts(reply["totals"]["current"]) == (2, 0, 0, 0, 0)
    assert reply["exceptions"] == [{"reason": "undated", "entries": 1}]
    rows = by_name(reply)
    assert (rows["hull"]["touch"], rows["sail"]["touch"]) == ("unknown", "new"), "the undated one may have been the first"


def test_a_pull_request_nothing_proves_is_a_claim_and_one_with_no_time_is_nobodys(book):
    book.pull(1, at=day(90))
    book.pull(2, at=None, state="open")
    book.step("S1", at=day(91), state="working")
    book.add("merge", book.of_step("merge", "S2"), "Step S2", at=day(92), state="claim", coverage=NONE_RECORDED)
    book.step("S2", at=day(92))
    book.fix(1, at=day(93), pr=9, state="claimed")
    mapped = book.mapped(rules_for())
    assert not mapped.counted("current")
    assert sorted((entry.kind, entry.exception, len(entry.rows)) for entry in mapped.body.entries) == [
        ("activity", "unproven", 1),
        ("change", "unproven", 1),
        ("change", "unproven", 1),
        ("change", "unproven", 2),
        ("change", "unscoped", 1),
    ]


def test_what_was_seen_or_suggested_is_said_and_not_counted(book):
    book.add("finding", {"finding": "f-1"}, "It leaks", at=day(90), state="open")
    book.add("lesson", {"lesson": "L-1"}, "Wax first", at=day(90), state="helped")
    book.add("coordinator", {"key": "abc:next"}, "Try a sail", at=day(90), state="suggestion")
    book.add("playbook", {"run": "r", "id": "b", "rev": 1}, "Fold ten", at=day(90), state="done")
    book.add("ledger", {"entry": "ledger-1"}, "Which paper?", at=day(90), state="answered")
    mapped = book.mapped(rules_for())
    said = {(entry.rows[0].kind, entry.kind, entry.exception) for entry in mapped.body.entries}
    assert said == {
        ("finding", "activity", "observation"),
        ("lesson", "activity", "observation"),
        ("coordinator", "activity", "advice"),
        ("playbook", "activity", "unproven"),
        ("ledger", "decision", None),
    }


def test_a_review_counts_once_and_only_for_what_it_settled_of_what_was_delivered(book):
    for number in range(1, 5):
        book.merge(f"S{number}", "hull/a", at=day(88))
    book.review(1, "S1", "held", "refuted", "unproven", at=day(90))
    book.review(2, "S2", "held", at=day(90), standing="stale")
    book.review(3, "S3", "unproven", at=day(90))
    book.review(4, "S4", "held", at=day(90), standing="unknown")
    mapped = book.mapped(rules_for())
    reviews = [entry for entry in mapped.body.entries if entry.kind == "verification"]
    assert sorted((entry.state, entry.exception or "") for entry in reviews) == [
        ("held", "stale"),
        ("held", "unproven"),
        ("refuted", ""),
        ("unproven", "unproven"),
    ]
    hull = by_name(worked_out(mapped))["hull"]
    assert counts(hull["current"]) == (4, 0, 0, 1, 1), "it came after the change that it is a check of"
    assert hull["exceptions"] == 3


# ── Merges that nothing proves ────────────────────────────────────────────────────────────────────────────────────


def test_a_project_with_no_runs_says_what_was_merged_and_still_counts_none_of_it(book):
    del book.rows[:]
    book.pull(1, "hull/a", "sail/a", at=day(90))
    book.pull(2, "hull/b", at=day(91))
    book.pull(3, "hull/c", at=day(80))
    book.pull(4, at=day(92))
    book.pull(5, "elsewhere/a", at=day(75))
    book.pull(6, "mast/a", at=day(93), state="open")
    book.pull(7, "flag/a", at=day(93), state="closed")
    book.pull(8, "shop/a", at=None)
    book.pull(9, "dock/a", at=day(20))
    reply = worked_out(book.mapped(rules_for()))
    assert breadth(reply) == {"current": 0, "prior": 0, "of": 6}
    assert reply["breadth"]["unproven_only"] == {"current": 2, "prior": 1}
    rows = by_name(reply)
    assert {name: merges(row) for name, row in rows.items()} == {
        "hull": (2, 1),
        "sail": (1, 0),
        **dict.fromkeys(("mast", "flag", "shop", "dock"), (0, 0)),
    }
    assert merges(reply["unassigned"]) == (1, 1)
    assert {row["touch"] for row in rows.values()} == {None}
    assert all(counts(reply["totals"][window]) == (0,) * 5 for window in ("current", "prior"))
    assert reply["exceptions"] == [{"reason": "unproven", "entries": 8}, {"reason": "unscoped", "entries": 1}]


def test_proven_work_and_merges_that_nothing_proves_are_told_apart_by_feature(book):
    book.merge("S1", "hull/a", at=day(90), pr=1)
    book.pull(1, "hull/a", at=day(90))
    book.report("S2", at=day(91))
    book.decision("fold", "S2", at=day(70), state="asked")
    book.pull(2, "hull/b", "sail/b", at=day(91))
    book.pull(3, "mast/a", at=day(92))
    book.pull(4, "flag/a", at=day(93))
    asked = override(["flag"], record=record_id("decision", book.project, "fold"))
    mapped = book.mapped(rules_for(overrides=[asked]))
    reply = worked_out(mapped)
    rows = by_name(reply)
    assert {name: merges(rows[name])[0] for name in NAMES} == {"hull": 1, "sail": 1, "mast": 1, "flag": 1, "shop": 0, "dock": 0}
    assert breadth(reply) == {"current": 1, "prior": 0, "of": 6}
    assert reply["breadth"]["unproven_only"] == {"current": 2, "prior": 0}, (
        "the flag has a test that counts, though in no breadth"
    )
    assert [rows[name]["touch"] for name in ("hull", "sail")] == ["new", None]
    # Each of them can be opened in its feature.
    assert [entry.title for entry in mapped.within(feature("mast"))] == ["Pull request 3"]


def test_a_merge_that_a_step_proves_is_not_counted_again_when_its_record_has_no_link(book):
    book.merge("S1", "hull/a", at=None)
    book.pull(1, "sail/a", at=day(90), steps=["S1"])
    mapped = book.mapped(rules_for())
    (change,) = mapped.counted("current")
    assert change.at == day(90) and mapped.places[change.id].features == {feature("hull"): "path"}
    assert worked_out(mapped)["breadth"]["unproven_only"] == {"current": 0, "prior": 0}


def test_a_step_and_its_merge_that_nothing_proves_are_one_where_and_when_it_was_merged(book):
    step = book.step("S1", at=day(70), state="working")
    book.rows[-1] = replace(book.rows[-1], paths=("dock/a",))
    book.pull(1, "sail/a", at=day(90), steps=["S1"])
    mapped = book.mapped(rules_for())
    (entry,) = mapped.body.entries
    assert (entry.kind, entry.exception, entry.at) == ("change", "unproven", day(90)) and step in {row.id for row in entry.rows}
    assert mapped.places[entry.id].features == {feature("sail"): "path"}, "a step tested only the last commit of its branch"


def test_with_no_index_the_merges_are_unknown_and_not_none(book):
    book.merge("S1", "hull/a", at=day(90))
    book.coverage["pr"] = wire.Coverage(state="unavailable", reason="off")
    reply = worked_out(book.mapped(rules_for()))
    assert reply["breadth"]["unproven_only"] == {"current": None, "prior": None}
    assert {merges(row) for row in (*reply["features"], reply["unassigned"])} == {(None, None)}
    book.pull(1, "sail/a", at=day(90))
    book.coverage["pr"] = wire.Coverage(state="unavailable", reason="unreadable")
    assert worked_out(book.mapped(rules_for()))["breadth"]["unproven_only"] == {"current": 1, "prior": 0}, (
        "what an old list has is known"
    )


# ── Where ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_zero_denominator_is_said_and_nothing_is_lost(book):
    book.merge("S1", "hull/a", at=day(90))
    for rules in (FeatureRules(), rules_for("hull", hull=[])):
        reply = worked_out(book.mapped(rules))
        assert breadth(reply) == {"current": 0, "prior": 0, "of": 0}
        assert counts(reply["unassigned"]["current"]) == counts(reply["totals"]["current"]) == (1, 0, 0, 0, 0)
        assert [row["mapped"] for row in reply["features"]] == [False] * len(rules.features)


def test_a_feature_with_no_glob_is_in_the_denominator_once_an_override_names_it(book):
    rules = rules_for("hull", "sail", hull=[], overrides=[override(["hull"], path="README.md")])
    assert worked_out(book.mapped(rules))["breadth"]["of"] == 2


def test_why_something_is_in_no_feature(book):
    book.merge("S1", "elsewhere/a", at=day(90))
    book.merge("S2", at=day(91))
    book.merge("S3", "hull/a", at=day(92))
    nowhere = override([], record=record_id("result", book.project, RUN, "S3"))
    mapped = book.mapped(rules_for(overrides=[nowhere]))
    assert [mapped.places[entry.id].unplaced for entry in mapped.counted("current")] == ["unmatched", "unknown", "nowhere"]
    assert len(worked_out(mapped)["unassigned"]["current"]["entries"]) == 3


def test_a_check_is_placed_by_the_change_on_its_question_and_a_change_never_is(book):
    book.report("S1", at=day(88))
    book.merge("S2", "hull/a", at=day(90))
    book.merge("S3", at=day(91))
    book.decision("fold", "S1", "S2", "S3", at=day(92))
    mapped = book.mapped(rules_for())
    where = {entry.title: mapped.places[entry.id] for entry in mapped.body.entries if entry.exception is None}
    assert where["Step S1"] == where["Which of fold?"] == ({feature("hull"): "linked"}, None)
    assert where["Step S2"] == ({feature("hull"): "path"}, None) and where["Step S3"] == ({}, "unknown")
    hull = by_name(worked_out(mapped))["hull"]
    assert counts(hull["current"]) == (1, 1, 1, 0, 1), "the decision came last of the four"


def test_the_operators_word_on_one_record_takes_the_place_of_its_paths(book):
    for name in ("S1", "S2"):
        book.merge(name, "hull/a", at=day(90), commit="c" * 40)
    rules = rules_for(overrides=[override(["flag"], record=record_id("result", book.project, RUN, "S1"))])
    mapped = book.mapped(rules)
    (change,) = mapped.counted("current")
    assert mapped.places[change.id].features == {feature("hull"): "path", feature("flag"): "override"}, "S2 is still where it was"


# ── What is below a feature ───────────────────────────────────────────────────────────────────────────────────────


def figures(row):
    """The five counts and the merges of both windows, this one first, then what does not count."""
    return [(*counts(row[window]), row[window]["unproven_merges"]) for window in ("current", "prior")] + [row["exceptions"]]


def test_both_figures_of_a_mixed_tree_are_what_a_hand_counts(book):
    """The dock holds the hull and the shop, and the hull holds the sail and the mast. The flag is beside them."""
    book.merge("S1", "hull/a", "sail/a", "mast/a", at=day(90), pr=1)  # one change, three times below the dock
    book.merge("S2", "sail/b", "flag/b", at=day(91))  # in two branches
    book.merge("S3", "mast/c", at=day(80))
    book.merge("S4", "dock/a", "sail/c", at=day(81))  # at the top and two below it
    book.report("S5", at=day(92))
    book.decision("fold", "S1", "S5", at=day(93))  # with the test, where the change on their question is
    book.review(1, "S3", "held", at=day(94))
    book.merge("S6", "sail/d", "mast/d", at=None)  # one with no time
    book.pull(7, "sail/e", "mast/e", at=day(95))  # one that nothing proves
    book.pull(8, "hull/e", at=day(82))
    book.pull(9, "flag/e", at=day(83))
    book.merge("S7", "elsewhere/a", at=day(96))
    reply = worked_out(book.mapped(tree_of(rules_for(), hull="dock", shop="dock", sail="hull", mast="hull")))
    rows = by_name(reply)
    # Changes, decisions, experiments, verifications, further, merges that nothing proves. Then the window before, then what does not count.
    own = {
        "dock": [(0, 0, 0, 0, 0, 0), (1, 0, 0, 0, 0, 0), 0],
        "hull": [(1, 1, 1, 0, 2, 0), (0, 0, 0, 0, 0, 1), 1],
        "sail": [(2, 1, 1, 0, 2, 1), (1, 0, 0, 0, 0, 0), 2],
        "mast": [(1, 1, 1, 1, 3, 1), (1, 0, 0, 0, 0, 0), 2],
        "shop": [(0, 0, 0, 0, 0, 0), (0, 0, 0, 0, 0, 0), 0],
        "flag": [(1, 0, 0, 0, 0, 0), (0, 0, 0, 0, 0, 1), 1],
    }
    whole = [(2, 1, 1, 1, 3, 1), (2, 0, 0, 0, 0, 1), 3]
    below = {**{name: own[name] for name in ("sail", "mast", "shop", "flag")}, "hull": whole, "dock": whole}
    assert {name: figures(row) for name, row in rows.items()} == own
    assert {name: figures(row["own_and_below"]) for name, row in rows.items()} == below
    assert counts(reply["totals"]["current"]) == (3, 1, 1, 1, 3), "with the one that is in no feature"
    assert {row[window]["work"] for row in rows.values() for window in ("current", "prior")} == {"own"}
    assert {row["own_and_below"][window]["work"] for row in rows.values() for window in ("current", "prior")} == {"own_and_below"}
    # The dock is not touched now by what was done below it, and no border moved.
    assert rows["dock"]["touch"] is None and breadth(reply) == {"current": 4, "prior": 3, "of": 6}


def test_a_flat_list_says_what_it_said_and_both_figures_are_one(book):
    book.merge("S1", "hull/a", "sail/a", at=day(90))
    book.report("S2", at=day(80))
    book.pull(3, "sail/b", at=day(80))
    flat, tree = (worked_out(book.mapped(rules)) for rules in (rules_for(), tree_of(rules_for(), hull="dock", sail="dock")))
    for row in flat["features"]:
        assert row["parent"] is None and figures(row["own_and_below"]) == figures(row)
    for row, other in zip(flat["features"], tree["features"], strict=True):
        new = ("parent", "own_and_below")
        assert {name: said for name, said in row.items() if name not in new} == {
            name: said for name, said in other.items() if name not in new
        }
    assert {name: said for name, said in flat.items() if name != "features"} == {
        name: said for name, said in tree.items() if name != "features"
    }


def test_at_an_earlier_cutoff_a_branch_has_nothing_of_what_came_later(book):
    book.merge("S1", "hull/a", "sail/a", at=day(80))
    book.merge("S2", "sail/b", at=day(90))
    rules = tree_of(rules_for(), hull="dock", sail="dock")
    dock = by_name(worked_out(book.mapped(rules, cutoff=day(85))))["dock"]["own_and_below"]
    assert figures(dock) == [(1, 0, 0, 0, 0, 0), (0, 0, 0, 0, 0, 0), 0]
    assert figures(by_name(worked_out(book.mapped(rules)))["dock"]["own_and_below"])[0] == (1, 0, 0, 0, 0, 0)


def test_what_is_unknown_or_cut_below_a_feature_shows_in_its_branch_and_in_no_other(book):
    rules = tree_of(rules_for(), hull="dock", sail="hull", flag="shop")
    book.merge("S1", "sail/a", at=day(90))
    book.rows[-1] = replace(book.rows[-1], coverage=wire.Coverage(state="partial", reason="limit"))
    book.plan("1.1", "flag/a")
    book.rows[-1] = replace(book.rows[-1], coverage=wire.Coverage(state="unavailable", reason="unreadable"))
    rows = by_name(worked_out(book.mapped(rules)))
    assert {name for name, row in rows.items() if row["partial"]} == {"sail"}
    assert {name for name, row in rows.items() if row["own_and_below"]["partial"]} == {"sail", "hull", "dock"}, (
        "a plan counts nothing"
    )
    book.coverage["pr"] = wire.Coverage(state="unavailable", reason="off")
    assert {merges(row["own_and_below"]) for row in worked_out(book.mapped(rules))["features"]} == {(None, None)}


# ── When ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_new_returning_and_continuing(book):
    for number, (name, *days) in enumerate(
        (("hull", 90), ("sail", 20, 90), ("mast", 80, 90), ("flag", 20, 80, 90), ("shop", 80))
    ):
        for at in days:
            book.merge(f"S{number}x{at}", f"{name}/a", at=day(at))
    rows = by_name(worked_out(book.mapped(rules_for())))
    touches = {name: row["touch"] for name, row in rows.items()}
    assert touches == {"hull": "new", "sail": "returning", "mast": "continuing", "flag": "continuing", "shop": None, "dock": None}
    assert (rows["sail"]["first_at"], rows["sail"]["last_at"]) == (day(20), day(90))


def test_an_earlier_test_alone_does_not_make_a_change_a_return(book):
    book.report("S1", at=day(20))
    book.merge("S2", "hull/a", at=day(90))
    book.decision("fold", "S1", "S2", at=day(91))
    assert by_name(worked_out(book.mapped(rules_for())))["hull"]["touch"] == "new"


def test_the_windows_meet_at_one_second_and_the_cutoff_is_in_the_last_one(book):
    windows = Windows(NOW, 14)
    assert windows.cutoff - windows.split == windows.split - windows.start == 14 * DAY_SECONDS
    times = (windows.cutoff, windows.split + 1, windows.split, windows.start + 1, windows.start, None)
    assert [windows.of(at) for at in times] == ["current", "current", "prior", "prior", "earlier", None]


def test_an_earlier_cutoff_shows_nothing_of_what_came_later(book):
    book.report("S1", at=day(80))
    book.merge("S2", "hull/a", at=day(90), pr=4)
    book.decision("fold", "S1", "S2", at=day(95))
    mapped = book.mapped(rules_for(), cutoff=day(85))
    assert mapped.body.later == 2
    (report,) = mapped.body.entries
    assert mapped.windows.of(report.at) == "current"
    assert mapped.places[report.id] == ({}, "unknown") and report.questions == (report.rows[1].id,)


def test_what_came_to_cite_a_change_after_the_cutoff_is_left_out(book):
    book.merge("S1", "hull/a", at=day(80), pr=4)
    book.fix(1, at=day(90), pr=4, state="claimed")
    (change,) = book.mapped(rules_for(), cutoff=day(85)).body.entries
    assert [row.kind for row in change.cited(day(85))] == ["merge", "step"]


# ── Moved borders ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_both_windows_are_read_with_one_version_and_another_says_what_only_its_borders_change(book):
    book.merge("S1", "hull/a", at=day(80))
    book.merge("S2", "hull/b", "sail/a", at=day(90))
    before, now = rules_for("hull", hull=["hull/**", "sail/**"]), rules_for("hull", "sail", version=2)
    mapped = book.mapped(now)
    slots = {feature("hull"): 1, feature("sail"): 2}
    assert breadth(worked_out(mapped)) == {"current": 2, "prior": 1, "of": 2}
    said = direction.remapping(mapped, before, slots)
    assert breadth(said) == {"current": 1, "prior": 1, "of": 1}
    (moved,) = said["moved"]
    assert (moved["before"], moved["after"]) == ([feature("hull")], [feature("hull"), feature("sail")])
    assert moved["entry"] == mapped.counted("current")[0].id, "what stayed where it was is not there"
    assert said["version"] == 1 and [each["name"] for each in said["features"]] == ["Hull"]


def test_every_path_group_of_the_first_preview_leads_to_features_or_says_that_it_does_not(book):
    book.merge("S1", "hull/a", "hull/b", "hull/new/c", "README.md", at=day(80))
    book.merge("S2", "hull/a", at=day(90))
    book.merge("S3", at=day(91))
    book.report("S4", at=day(92))
    book.decision("fold", "S2", "S4", at=day(70), state="asked")
    rules = rules_for("hull", "sail", sail=["hull/new/**"], hull=["hull/*"])
    groups = {group["path"]: group for group in worked_out(book.mapped(rules))["groups"]}
    hull, sail = feature("hull"), feature("sail")
    assert list(groups) == ["./README.md", "hull/", None]
    assert groups["hull/"] == {
        "path": "hull/",
        "entries": 2,
        "features": [{"feature": hull, "entries": 2}, {"feature": sail, "entries": 1}],
        "unassigned": 0,
    }
    assert groups["./README.md"] == {"path": "./README.md", "entries": 1, "features": [], "unassigned": 1}
    assert groups[None] == {"path": None, "entries": 2, "features": [{"feature": hull, "entries": 1}], "unassigned": 1}


def test_an_override_takes_a_group_along(book):
    book.merge("S1", "hull/a", at=day(90))
    rules = rules_for(overrides=[override(["flag"], record=record_id("result", book.project, RUN, "S1"))])
    (group,) = worked_out(book.mapped(rules))["groups"]
    assert group["features"] == [{"feature": feature("flag"), "entries": 1}]


def test_the_same_rows_in_any_order_say_the_same(book):
    book.merge("S1", "hull/a", at=day(80), pr=3)
    book.pull(3, at=day(79))
    book.fix(1, at=day(90), pr=3)
    book.report("S2", at=day(80))
    book.decision("fold", "S1", "S2", at=day(80))
    one = book.mapped(rules_for())
    book.rows.reverse()
    two = book.mapped(rules_for())
    assert worked_out(one) == worked_out(two)
    assert places_of(one.body, one.rules) == places_of(two.body, two.rules)


@pytest.mark.parametrize(
    ("area", "partial"),
    [
        (("partial", "limit"), True),
        (("unavailable", "unreadable"), True),
        (("missing", "removed"), True),
        (("missing", "none_recorded"), False),
        (("unavailable", "off"), False),
    ],
)
def test_a_loss_is_said_and_a_part_that_is_off_is_none(book, area, partial):
    lost = wire.Coverage(state=area[0], reason=area[1])
    book.coverage["pr"] = lost
    assert book.evidence().partial is partial
    book.coverage["pr"], book.coverage["plan_step"] = COVERED, lost
    assert book.evidence().partial is False, "a plan gives nothing that counts"


# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────────


class Yard(Shop):
    """A project of `test_map_features.py` whose evidence is a book."""

    def __init__(self, root, monkeypatch):
        super().__init__(root)
        self.book = Book(self.boats)
        monkeypatch.setattr(direction_routes, "evidence_of", lambda *_: self.book.evidence())
        self.now = float(day(60))
        lists = (
            [{"id": "new-1", "name": "Hull", "globs": ["hull/**", "sail/**"]}],
            [
                {"id": "feature-000000000001", "name": "Hull", "globs": ["hull/**"]},
                {"id": "new-1", "name": "Sail", "globs": ["sail/**"]},
                {"id": "new-2", "name": "Flag", "globs": []},
                {"id": "new-3", "name": "Flags", "globs": ["flags/**"]},
            ],
        )
        for at, wanted in zip((60, 95), lists, strict=True):
            self.now = float(day(at))
            self.commit(wanted)
        self.now = float(NOW)

    def ask(self, asked, *, status=200, caller=PAGE):
        answered, reply = self.ask_of.answer(asked, lambda: caller)
        assert answered == status, reply
        return json.loads(json.dumps(reply))

    def fill(self):
        """Folding went on in one place, and then into the sail."""
        plan = self.book.plan("1.1", "sail/a.md")
        self.book.merge("S1", "hull/a.md", at=day(20), title="Fold a hull")
        self.book.report("S2", at=day(75), title="Does it float?")
        self.book.merge("S3", "hull/a.md", "sail/a.md", at=day(80), pr=3, title="Fold a wide hull")
        self.book.report("S4", at=day(88), title="Does a wide one float?")
        self.book.decision("width", "S2", "S3", "S4", at=day(90), title="How wide?")
        self.book.merge("S5", "sail/b.md", at=day(92), plan=(plan,), title="Cut a sail")
        self.book.review(1, "S5", "held", at=day(93))
        self.book.merge("S6", "shop/till.md", at=day(94), title="Open a shop")
        self.book.merge("S7", "hull/b.md", at=None, title="Wax the hull")
        self.book.pull(3, at=day(80))
        self.book.pull(4, "flags/red.md", at=day(91))
        self.book.pull(5, "hull/c.md", at=day(92))
        self.book.coverage["lesson"] = wire.Coverage(state="unavailable", reason="off")

    def grow(self):
        """The boat is over the hull and the sail, and the flags are two below the sail. One pull request of them was cut short."""
        hull, sail, flag, flags = (feature(name) for name in NAMES[:4])
        held = {each["id"]: {name: each[name] for name in ("id", "name", "globs")} for each in self.list()["features"]}
        above = {hull: "new-1", sail: "new-1", flag: sail, flags: flag}
        self.commit([new(1, "Boat"), *(under(held[each], parent) for each, parent in above.items())])
        self.book.pull(6, "flags/blue.md", "sail/c.md", at=day(93))
        self.book.rows[-1] = replace(self.book.rows[-1], coverage=wire.Coverage(state="partial", reason="limit"))


@pytest.fixture
def yard(tmp_path, monkeypatch):
    return Yard(tmp_path, monkeypatch)


def exchange_of(yard):
    """Every step of the fixture, as a store answers it now."""
    of, sail = {"project": yard.boats}, "feature-000000000002"
    steps = [("Nothing was done yet", {"op": "project_direction", **of}, 200)]
    steps += [
        ("It went on and spread", {"op": "project_direction", **of}, 200),
        (
            "The same before the sail was apart",
            {"op": "project_direction", **of, "version": 1, "against": 2, "cutoff": day(95)},
            200,
        ),
        ("Before there was a feature", {"op": "project_direction", **of, "version": 0, "days": 30}, 200),
        ("One feature", {"op": "feature_history", **of, "feature": "feature-000000000001", "limit": 3}, 200),
        ("What is in none", {"op": "feature_history", **of, "feature": None}, 200),
        ("A cutoff that is still to come", {"op": "project_direction", **of, "cutoff": NOW + 1}, 409),
        ("A feature that version has not", {"op": "feature_history", **of, "feature": sail, "version": 1}, 422),
    ]
    said = []
    for place, (note, request, status) in enumerate(steps):
        if place == 1:
            yard.fill()
        said.append({"note": note, "request": request, "status": status, "reply": yard.ask(request, status=status)})
    first = said[4]["reply"]
    more = {**said[4]["request"], "cutoff": first["cutoff"], "version": first["version"], "after": first["next_after"]}
    said.insert(5, {"note": "The rest of it", "request": more, "status": 200, "reply": yard.ask(more)})
    yard.grow()
    for note, request in (
        ("Once they are a tree", {"op": "project_direction", **of}),
        ("The list from before the tree", {"op": "project_direction", **of, "version": 2}),
    ):
        said.append({"note": note, "request": request, "status": 200, "reply": yard.ask(request)})
    return said


def fixture():
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def check_reply(op, status, reply):
    return direction_routes.OPS[op].check(reply) if status == 200 else wire.check_error_reply(reply)


def test_the_exchange_is_what_these_rows_come_to(yard):
    assert exchange_of(yard) == fixture()["exchange"]


def test_reads_the_exchange():
    for step in fixture()["exchange"]:
        asked = direction_routes.check_direction_request(copy.deepcopy(step["request"]))
        defaults = {"days": 14, **({"limit": 25} if step["request"]["op"] == "feature_history" else {})}
        assert asked == {**defaults, **step["request"]}
        assert check_reply(step["request"]["op"], step["status"], copy.deepcopy(step["reply"])) == step["reply"], step["note"]


def checked(case):
    step = next(each for each in fixture()["exchange"] if each["note"] == case["step"])
    root = {"it": copy.deepcopy(step[case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    if case.get("absent"):
        del parent[last]
    else:
        parent[last] = case["value"]
    if case["of"] == "request":
        return direction_routes.check_direction_request(root["it"])
    return check_reply(step["request"]["op"], step["status"], root["it"])


def test_accepts_and_refuses_where_the_browser_does():
    cases = fixture()
    for case in cases["accepted"]:
        assert checked(case), case["why"]
    for case in cases["refused"]:
        with pytest.raises(wire.MapInvalid) as refused:
            checked(case)
        assert refused.value.at == case["refused_at"], case["why"]


def test_the_reading_of_the_exchange_by_hand():
    said = {step["note"]: step["reply"] for step in fixture()["exchange"]}
    reply = said["It went on and spread"]
    hull, sail, flag, flags = reply["features"]
    assert reply["breadth"]["unproven_only"] == {"current": 1, "prior": 0} and merges(flags) == merges(hull) == (1, 0)
    assert breadth(reply) == {"current": 2, "prior": 2, "of": 3} and not flag["mapped"]
    assert (hull["touch"], sail["touch"]) == ("continuing", "continuing")
    assert counts(hull["current"]) == (0, 1, 1, 0, 2), "a second test and the answer, both on how wide"
    assert counts(sail["current"]) == (1, 1, 1, 1, 3)
    assert [asked["place"] for entry in reply["entries"] for asked in entry["questions"] if len(entry["questions"]) == 1] == [
        *(1, 2, 3, 4),
        *(1, 2),
        1,
    ]
    assert reply["remapping"]["version"] == 1 and len(reply["remapping"]["moved"]) == 6
    assert said["Before there was a feature"]["breadth"]["of"] == 0
    tree, flat = said["Once they are a tree"], said["The list from before the tree"]
    boat, hull, sail, flag, flags = tree["features"]
    assert figures(boat) == [(0, 0, 0, 0, 0, 0), (0, 0, 0, 0, 0, 0), 0] and boat["touch"] is None and not boat["mapped"]
    # In the window before, the test came first on its question and a change is no depth, so nothing there is further.
    assert figures(hull) == [(0, 1, 1, 0, 2, 1), (1, 0, 1, 0, 0, 0), 2]
    assert figures(sail) == [(1, 1, 1, 1, 3, 1), (1, 0, 1, 0, 0, 0), 2]
    assert figures(flags) == [(0, 0, 0, 0, 0, 2), (0, 0, 0, 0, 0, 0), 2]
    # Pull request 6 is in the sail and in the flags, and the plan's step is in the sail.
    assert figures(sail["own_and_below"]) == [(1, 1, 1, 1, 3, 2), (1, 0, 1, 0, 0, 0), 3]
    assert figures(boat["own_and_below"]) == [(1, 1, 1, 1, 3, 3), (1, 0, 1, 0, 0, 0), 5]
    assert [row["own_and_below"]["partial"] for row in tree["features"]] == [True, False, True, True, True]
    assert [row["partial"] for row in tree["features"]] == [False, False, True, False, True]
    assert tree["breadth"] == flat["breadth"] and tree["totals"] == flat["totals"] and tree["remapping"]["version"] == 1
    assert [figures(row) for row in flat["features"]] == [figures(row) for row in (hull, sail, flag, flags)]
    assert all(row["parent"] is None and figures(row["own_and_below"]) == figures(row) for row in flat["features"])


# ── Pages and refusals ────────────────────────────────────────────────────────────────────────────────────────────


def test_the_pages_of_a_feature_hold_everything_once_with_what_has_no_time_last(yard):
    yard.fill()
    asked = {"op": "feature_history", "project": yard.boats, "feature": "feature-000000000001", "limit": 2}
    seen, reply = [], yard.ask(asked)
    while True:
        seen += reply["entries"]
        if reply["next_after"] is None:
            break
        reply = yard.ask({**asked, "cutoff": reply["cutoff"], "version": reply["version"], "after": reply["next_after"]})
    assert len({entry["id"] for entry in seen}) == len(seen) == reply["total"]
    assert seen[-1]["exception"] == "undated" and reply["counted"] == len(seen) - 2
    whole = yard.ask({"op": "project_direction", "project": yard.boats})
    cells = {ref for window in ("current", "prior") for ref in whole["features"][0][window]["entries"]}
    assert cells <= {entry["id"] for entry in seen}, "each thing that was counted can be opened"
    gone = {**asked, "cutoff": NOW, "version": 2, "after": "entry-" + "0" * 12}
    assert yard.ask(gone, status=422)["code"] == "unknown_ref"


def test_two_windows_that_a_reply_cannot_hold_are_refused_and_not_cut(yard, monkeypatch):
    yard.fill()
    monkeypatch.setattr(wire, "MAP_REPLY_MAX", 3)
    assert yard.ask({"op": "project_direction", "project": yard.boats}, status=507)["code"] == "full"


def test_an_entry_shows_so_many_records_and_paths_and_says_how_many_it_has(yard):
    for number in range(1, 31):
        yard.book.merge(f"S{number}", *(f"hull/{each:02}" for each in range(40)), at=day(90), commit="c" * 40)
    (entry,) = yard.ask({"op": "project_direction", "project": yard.boats})["entries"]
    assert (len(entry["records"]), entry["record_count"]) == (20, 60)
    assert (len(entry["paths"]), entry["path_count"]) == (20, 40)


@pytest.mark.parametrize("op", ["project_direction", "feature_history"])
def test_no_session_is_told_whatever_it_carries(yard, op):
    asked = {"op": op, "project": yard.boats, **({"feature": None} if op == "feature_history" else {})}
    for caller in (Caller("no secret", page=True), Caller(None, pane=True, session="rs-dev-a")):
        assert yard.ask(asked, status=403, caller=caller)["code"] == "not_operator"


# ── A real rack ───────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    built.clock.now = float(NOW)
    built.project = built.enroll()["id"]
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


def ask(rack, op="project_direction", *, pane=None, status=200, **more):
    asked = {"op": op, "project": rack.project, **more}
    response, text = rack.rack.call("POST", "/map", asked, pane=pane, headers=OPERATOR)
    assert response.status == status, text
    assert response.getheader("Cache-Control") == "no-store"
    reply = json.loads(text)
    return direction_routes.OPS[op].check(reply) if status == 200 and op in direction_routes.OPS else reply


def accept(rack, **globs):
    features = [{"id": f"new-{n}", "name": name, "globs": held} for n, (name, held) in enumerate(globs.items(), 1)]
    asked = {"press": "press-0001", "if_version": 0, "features": features, "overrides": []}
    return [each["id"] for each in ask(rack, "commit_features", **asked)["features"]]


def test_runs_ideas_and_owners_of_a_rack_come_to_one_reading_and_nothing_is_kept(rack, monkeypatch):
    (sail,) = accept(rack, Sail=["src/**"])
    commit = Repo(rack.rows[0]["path"]).merge("src/sail.py")
    merged_step(rack, "S3", commit, by="lead merge")
    rack.ask("How wide?", "S1", "S3", answer="Ten")
    rack.select(rack.project, rack.run_ref(rack.project))
    report = rack.ref(rack.project, "report", step="S1")
    idea = rack.pin(rack.project, evidence=[report])["idea"]
    rack.decide(idea, "park")
    before = rack.events()
    reply = ask(rack)
    assert rack.events() == before
    (row,) = reply["features"]
    assert row["id"] == sail
    found = {(entry["kind"], entry["title"]): entry for entry in reply["entries"]}
    change = next(entry for (kind, _), entry in found.items() if kind == "change")
    assert change["paths"] == ["src/sail.py"] and change["features"] == [{"feature": sail, "by": "path"}]
    answer, parked = found["decision", "How wide?"], found["decision", idea["title"]]
    assert answer["features"] == [{"feature": sail, "by": "linked"}]
    assert (parked["state"], parked["records"][0]["locator"]["idea"]) == ("parked", idea["id"])
    (experiment,) = [entry for (kind, _), entry in found.items() if kind == "experiment"]
    assert {asked["ref"] for asked in experiment["questions"]} >= {
        idea["id"],
        rack.ref(rack.project, "decision", decision=answer["records"][0]["locator"]["decision"]),
    }
    assert breadth(reply) == {"current": 1, "prior": 0, "of": 1}
    told = ask(rack, "feature_history", feature=sail)
    assert {entry["id"] for entry in told["entries"]} >= set(row["current"]["entries"])
    assert ask(rack, pane=PANE_OF["rs-dev-a"], status=403)["code"] == "not_operator"


def test_every_reading_of_the_features_takes_a_tree_and_counts_each_by_itself(rack):
    sail, hull = accept(rack, Sail=["src/**"], Hull=["hull/**"])
    commit = Repo(rack.rows[0]["path"]).merge("src/sail.py")
    merged_step(rack, "S3", commit, by="lead merge")
    rack.select(rack.project, rack.run_ref(rack.project))

    def readings():
        day_of = {"feature": hull, "cutoff": None, "known_at": None, "ref": None, "file": None}
        ops = {"project_direction": {}, "feature_history": {"feature": hull}, "timeline_at": day_of}
        found = {op: ask(rack, op, **more) for op, more in ops.items()}
        for reply in found.values():
            reply.pop("rules_version", None), reply.pop("version", None), reply.pop("latest", None)
        return found

    flat = readings()
    assert by_name(flat["project_direction"])["sail"]["current"]["entries"]
    tree = [
        {"id": sail, "name": "Sail", "globs": ["src/**"], "parent": hull},
        {"id": hull, "name": "Hull", "globs": ["hull/**"], "parent": None},
    ]
    ask(rack, "commit_features", press="press-0002", if_version=1, features=tree, overrides=[])
    assert [each["parent"] for each in ask(rack, "features")["features"]] == [hull, None]
    grown = readings()
    below, above = grown["project_direction"]["features"]
    assert below["own_and_below"] == flat["project_direction"]["features"][0]["own_and_below"]
    assert above["own_and_below"] == below["own_and_below"] and not above["current"]["entries"]
    # What is below a feature is in no other reading of it, and in none of its own numbers.
    below["parent"], above["own_and_below"] = None, flat["project_direction"]["features"][1]["own_and_below"]
    assert grown == flat


def test_an_idea_is_a_decision_each_time_it_is_settled_and_a_question_while_it_is_open(rack):
    idea = rack.pin(rack.project)["idea"]
    assert {"reason": "unsettled", "entries": 2} in ask(rack)["exceptions"], "the idea, and a question of the run"
    assert not of_ideas(ask(rack))
    for place, decision in enumerate(("park", "reopen", "decline")):
        rack.clock.now += 60
        idea = rack.decide(idea, decision, press=f"press-02{place:02}", reason=WHY.get(decision))
    edited = {"op": "edit", "press": "press-0300", "project": rack.project, "idea": idea["id"], "if_rev": idea["rev"]}
    rack.operate({**edited, "changes": {"title": "Would two coats help?"}})
    reply = ask(rack)
    settled = of_ideas(reply)
    assert [entry["state"] for entry in settled] == ["parked", "declined"]
    assert {"reason": "unsettled", "entries": 1} in reply["exceptions"]
    assert [entry["questions"] for entry in settled] == [[{"ref": idea["id"], "place": n}] for n in (1, 2)]


def test_a_link_puts_evidence_on_an_idea_once_the_operator_confirmed_it(rack):
    idea = rack.pin(rack.project)["idea"]
    page = rack.select(rack.project, rack.run_ref(rack.project))
    report = rack.ref(rack.project, "report", step="S1")
    found = next(each for each in page["records"] if each["kind"] == "result" and report in each["evidence"])
    guess = edge("raises", found["id"], idea["id"], standing="suggested", basis="shared_terms")
    keep = rack.map.store.append_event

    def questions():
        (experiment,) = [entry for entry in ask(rack)["entries"] if entry["kind"] == "experiment"]
        return {asked["ref"] for asked in experiment["questions"]}

    guessed = keep(rack.project, read("edge", guess))
    assert idea["id"] not in questions()
    sure = {**guess, "standing": "confirmed", "basis": "operator", "actor": THE_OPERATOR}
    keep(rack.project, MapEvent("edge", sure, THE_OPERATOR, press="press-edge", asked="yes", if_rev=guessed.rev))
    assert idea["id"] in questions()


def of_ideas(reply):
    return [entry for entry in reply["entries"] if entry["records"][0]["kind"] == "idea"]


class Index:
    def snapshot(self):
        row = {"number": 31, "state": "merged", "merged_at": "1970-04-05T00:00:00Z", "head_oid": "b" * 40}
        return NOW, {"wax": {**row, "url": "https://github.com/o/r/pull/31"}}

    def meta(self):
        return {"truncated": False}


class Merged(Index):
    """A saved index of what was merged into the main branch of a repository."""

    def __init__(self, path, *commits):
        self.rows = {
            f"work-{number}": {
                "number": number,
                "state": "merged",
                "base_ref": "main",
                "url": PR + str(number),
                "merged_at": "1970-04-05T00:00:00Z",
                "head_oid": said_by_git(path, "rev-parse", f"{commit}^2"),
            }
            for number, commit in enumerate(commits, 41)
        }

    def snapshot(self):
        return NOW, self.rows


def said_by_git(path, *asked):
    return subprocess.run(["git", "-C", path, *asked], check=True, capture_output=True, text=True, timeout=30).stdout.strip()


def test_a_landing_commit_gives_a_merged_pull_request_paths_and_neither_proof_nor_date(rack, monkeypatch):
    (hull,) = accept(rack, Hull=["hull/**"])
    path = rack.rows[0]["path"]
    repo = Repo(path)
    monkeypatch.setenv("GIT_COMMITTER_DATE", "1970-04-05T00:00:00Z")
    index = Merged(path, *(repo.merge(f"hull/{name}.md") for name in ("merged", "undated", "open", "closed")))
    said_by_git(path, "update-ref", "refs/remotes/origin/main", "main")
    _merged, undated, still_open, closed = index.rows.values()
    undated["merged_at"] = None
    still_open.update(state="open", merged_at=None)
    closed.update(state="closed", merged_at=None, updated_at="1970-04-05T00:00:00Z")
    monkeypatch.setattr(merge_scope, "landing_commits", lambda root, pulls: asked.extend(pulls) or landing_commits(root, pulls))
    asked = []
    monkeypatch.setattr(rack.rack.handler, "plugins", {"worktree": Worktrees(index)})
    reply = ask(rack)
    assert {pull.number for pull in asked} == {41}, "only what the index has as merged, with the time of that"
    (row,) = reply["features"]
    assert (merges(row), row["touch"], counts(row["current"])) == ((1, 0), None, (0, 0, 0, 0, 0))
    told = [*ask(rack, "feature_history", feature=hull)["entries"], *ask(rack, "feature_history", feature=None)["entries"]]
    pulls = {each["records"][0]["locator"]["number"]: each for each in told if each["records"][0]["kind"] == "pr"}
    assert {number: (each["exception"], each["at"] is None) for number, each in pulls.items()} == {
        41: ("unproven", False),
        42: ("unscoped", True),
        43: ("unscoped", True),
        44: ("unproven", False),
    }
    assert not any(record["proof"] for each in pulls.values() for record in each["records"])


class Worktrees:
    def __init__(self, index=None):
        self.asked, self.index = [], index or Index()

    def pull_request_index(self, key):
        self.asked.append(key)
        return self.index


def test_what_was_merged_outside_a_run_is_shown_in_the_features_that_it_changed(rack, monkeypatch):
    (hull, sail, mast) = accept(rack, Hull=["hull/**"], Sail=["sail/**"], Mast=["mast/**"])
    path = rack.rows[0]["path"]
    repo = Repo(path)
    monkeypatch.setenv("GIT_COMMITTER_DATE", "1970-04-05T00:00:00Z")
    led, alone = repo.merge("hull/a.md"), repo.merge("sail/a.md")
    said_by_git(path, "update-ref", "refs/remotes/origin/main", "main")
    merged_step(rack, "S3", led, by="lead merge")
    monkeypatch.setattr(rack.rack.handler, "plugins", {"worktree": Worktrees(Merged(path, alone))})
    reply = ask(rack)
    rows = {row["id"]: row for row in reply["features"]}
    assert [merges(rows[each]) for each in (hull, sail, mast)] == [(0, 0), (1, 0), (0, 0)]
    assert breadth(reply) == {"current": 1, "prior": 0, "of": 3}
    assert reply["breadth"]["unproven_only"] == {"current": 1, "prior": 0}
    (told,) = ask(rack, "feature_history", feature=sail)["entries"]
    assert (told["exception"], told["paths"], told["records"][0]["locator"]) == ("unproven", ["sail/a.md"], {"number": 41})


class Audits:
    enabled = False

    def handle_get(self, path, query):
        assert (path, query) == ("/state", {})
        return 200, {"findings": []}


def test_the_owners_outside_the_store_are_asked_while_their_own_part_is_on(rack, monkeypatch):
    def areas():
        return {area["kind"]: (area["state"], area["reason"]) for area in ask(rack)["coverage"]}

    off = ("unavailable", "off")
    alone = areas()
    assert alone["pr"] == alone["coordinator"] == alone["playbook"] == off
    books = PlaybookStore(rack.runs.db, clock=rack.clock)
    started(books, body_of(agent("a", rack.rows[0]["path"])))
    worktrees, audits = Worktrees(), Audits()
    monkeypatch.setattr(rack.rack.handler, "plugins", {"worktree": worktrees, "coordinator": audits})
    assert areas()["coordinator"] == off
    audits.enabled = True
    rack.rack.switches.save({"set": {PLAYBOOKS: True}})
    said = areas()
    assert said["pr"] == said["playbook"] == ("covered", None) and said["coordinator"] == ("missing", "none_recorded")
    assert set(worktrees.asked) == {BOATS}
    told = ask(rack, "feature_history", feature=None)
    (pull,) = [entry for entry in told["entries"] if entry["records"][0]["kind"] == "pr"]
    assert (pull["exception"], pull["kind"]) == ("unproven", "change")


def test_a_worktree_plugin_from_before_it_gave_its_index_reads_as_off(rack, monkeypatch):
    monkeypatch.setattr(rack.rack.handler, "plugins", {"worktree": object()})
    assert {"kind": "pr", "state": "unavailable", "reason": "off"} in ask(rack)["coverage"]


def test_an_idea_is_where_its_scope_says(rack):
    (wax,) = accept(rack, Wax=["wax/**"])
    scope = {"paths": ["wax/recipe.md"], "revision": None, "conditions": None}
    idea = rack.pin(rack.project, scope=scope)["idea"]
    rack.decide(idea, "park")
    (entry,) = of_ideas(ask(rack))
    assert entry["features"] == [{"feature": wax, "by": "path"}]
