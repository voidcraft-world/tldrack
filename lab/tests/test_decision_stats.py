"""The win rule's statistics, on small cases worked by hand. Every number here is invented."""

from __future__ import annotations

import itertools
import random

from dataclasses import replace

import pytest

from laya_lab import decision_stats as ds
from laya_lab import gate, metrics
from tldrack import open_work

T, F = True, False


def rows(probabilities, expected, needs=None, groups=None, cut=None) -> ds.Rows:
    n = len(probabilities)
    made = ds.Rows(probabilities, expected, needs or [F] * n, groups or list(range(n)))
    return made if cut is None else made.at(cut)


def marks(misses: int, opened: int, checked: int, skippable: int) -> ds.Rows:
    """A system that draws ✅ on `misses` of `opened` open turns and on `checked` of `skippable` others, cut 0.5."""
    ps = [0.1] * misses + [0.9] * (opened - misses) + [0.1] * checked + [0.9] * (skippable - checked)
    return rows(ps, [T] * opened + [F] * skippable, cut=0.5)


# ── rows ──


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (([0.1, 0.2], [T], [F, F], [1, 2]), "columns"),
        (([1.2], [T], [F], [1]), "probability"),
        (([float("nan")], [T], [F], [1]), "probability"),
        (([0.1], [F], [T], [1]), "NEEDS YOU"),
        (([0.1], [F], [F], [1], []), "columns"),
    ],
)
def test_rows_refuse_what_cannot_be_scored(args, why):
    with pytest.raises(ValueError, match=why):
        ds.Rows(*args)


def test_a_verdict_needs_a_cut():
    with pytest.raises(ValueError, match="no ✅ cut"):
        ds.skip_verdict(rows([0.1], [T]))
    with pytest.raises(ValueError, match="no ✅ cut"):
        ds.costs_under(rows([0.1], [T]), 0.7)


# ── exact intervals ──


def test_the_exact_interval_against_closed_forms_and_the_published_table():
    # none of n: the bound solves (1 − p)^n = tail
    assert ds.upper_bound(0, 59) == pytest.approx(1 - 0.05 ** (1 / 59), abs=1e-12)
    assert ds.exact_interval(0, 10) == (0.0, pytest.approx(1 - 0.025 ** (1 / 10), abs=1e-12))
    assert ds.exact_interval(10, 10) == (pytest.approx(0.025 ** (1 / 10), abs=1e-12), 1.0)
    # Clopper–Pearson at 95%, as every table prints them
    assert ds.exact_interval(1, 10) == (pytest.approx(0.0025, abs=1e-4), pytest.approx(0.4450, abs=1e-4))
    assert ds.exact_interval(5, 10) == (pytest.approx(0.1871, abs=1e-4), pytest.approx(0.8129, abs=1e-4))
    # one of two: P(X ≤ 1) = 1 − p², so the one-sided bound is √0.95
    assert ds.upper_bound(1, 2) == pytest.approx(0.95**0.5, abs=1e-12)


def test_a_large_n_neither_overflows_nor_vanishes():
    # 0.95^20000 is under the smallest double; the normal interval there is 0.0470 to 0.0530
    assert ds.exact_interval(1_000, 20_000) == (pytest.approx(0.0470, abs=2e-4), pytest.approx(0.0531, abs=2e-4))


def test_a_bound_of_nothing_is_refused():
    for count, n in ((0, 0), (3, 2), (-1, 2)):
        with pytest.raises(ValueError):
            ds.upper_bound(count, n)


def test_a_share_is_per_100_and_prints_through_the_lab_s_one_format():
    found = ds.share(1, 10)
    assert found == {"count": 1, "n": 10, "value": 10.0, "lo": 0.25, "hi": 44.5}
    assert metrics.fmt_rate(found, "/100") == "10/100 [0.25, 44.5] (1 of 10)"
    assert metrics.fmt_rate(ds.share(0, 0)) == "0 of 0, no rate"


# ── the win rule ──


def test_the_verdict_counts_misses_needs_you_misses_and_checked_turns():
    found = ds.skip_verdict(
        rows(
            [0.1, 0.2, 0.3, 0.9, 0.1, 0.4, 0.8],
            [T, T, T, T, F, F, F],
            needs=[T, F, None, T, F, F, F],
            groups=["a", "a", "b", "b", "c", "c", "c"],
            cut=0.4,
        )
    )
    assert (found["misses"]["count"], found["misses"]["n"], found["misses"]["value"]) == (3, 4, 75.0)
    assert (found["needs_misses"]["count"], found["needs_misses"]["n"]) == (1, 2)
    assert found["unsplit_misses"] == 1
    assert (found["checked"]["count"], found["checked"]["n"]) == (1, 3)  # 0.4 is not under a cut of 0.4
    assert found["groups"] == 3 and not found["inside_limit"] and not found["proven"]


def test_inside_reads_the_measured_rate_and_proven_reads_the_upper_bound():
    at_limit = ds.skip_verdict(marks(1, 20, 5, 10))  # 5 per 100 exactly: at the limit is inside it
    assert at_limit["inside_limit"] and not at_limit["proven"]
    assert not ds.skip_verdict(marks(2, 39, 5, 10))["inside_limit"]
    # with no miss the bound first reaches 5 per 100 at 59 open turns; with one, at 93
    assert not ds.skip_verdict(marks(0, 58, 1, 1))["proven"]
    assert ds.skip_verdict(marks(0, 59, 1, 1))["proven"]
    assert not ds.skip_verdict(marks(1, 92, 1, 1))["proven"]
    assert ds.skip_verdict(marks(1, 93, 1, 1))["proven"]


def test_a_constant_always_done_predictor_fails_the_limit():
    always_done = ds.skip_verdict(rows([0.0] * 100, [T] * 40 + [F] * 60, cut=0.4))
    assert always_done["checked"]["value"] == 100.0 and always_done["misses"]["value"] == 100.0
    assert not always_done["inside_limit"] and not always_done["proven"]


def test_no_open_turn_measures_nothing():
    found = ds.skip_verdict(rows([0.1], [F], cut=0.5))
    assert found["misses"]["value"] is None and found["miss_upper"] is None
    assert found["inside_limit"] is False and found["proven"] is False


def test_more_needs_you_misses_than_served_laya_is_outside():
    expected, needs = [T] * 20 + [F], [T] * 10 + [F] * 11
    served = rows([0.9] * 10 + [0.1] + [0.9] * 10, expected, needs, cut=0.5)  # its one miss is RUNNING
    system = rows([0.1] + [0.9] * 19 + [0.1], expected, needs, cut=0.5)  # one miss too, but NEEDS YOU
    assert ds.skip_verdict(system)["inside_limit"] and ds.skip_verdict(system)["needs_inside"] is None
    against = ds.skip_verdict(system, served=served)
    assert against["needs_inside"] is False and not against["inside_limit"]
    assert ds.skip_verdict(served, served=served)["inside_limit"]
    with pytest.raises(ValueError, match="different turns"):
        ds.skip_verdict(system, served=rows([0.1], [T], cut=0.5))


def verdict_of(system: ds.Rows) -> dict:
    return ds.skip_verdict(system, served=system)


def test_the_winner_checks_the_most_among_those_inside():
    found = {
        "timid": verdict_of(marks(0, 40, 3, 50)),
        "bold": verdict_of(marks(2, 40, 20, 50)),
        "same": verdict_of(marks(1, 40, 20, 50)),
        "reckless": verdict_of(marks(3, 40, 50, 50)),
    }
    assert ds.winner(found) == "same"  # as many checked as bold, one miss fewer
    assert ds.winner({"reckless": found["reckless"]}) is None
    assert ds.winner({}) is None


def test_the_winner_refuses_verdicts_it_cannot_compare():
    with pytest.raises(ValueError, match="different turns"):
        ds.winner({"a": verdict_of(marks(0, 40, 3, 50)), "b": verdict_of(marks(0, 41, 3, 50))})
    with pytest.raises(ValueError, match="NEEDS YOU"):
        ds.winner({"a": ds.skip_verdict(marks(0, 40, 3, 50))})


def test_the_check_cut_is_the_highest_one_inside_the_limit():
    opened = [0.2, 0.3] + [0.6 + i / 100 for i in range(18)]  # 20 open: one miss allowed
    dev = rows([*opened, 0.1, 0.25, 0.29, 0.31], [T] * 20 + [F] * 4)
    cut = ds.pick_check_cut(dev)
    assert cut == 0.3
    found = ds.skip_verdict(dev.at(cut))
    assert found["inside_limit"] and found["misses"]["count"] == 1 and found["checked"]["count"] == 3
    assert not ds.skip_verdict(dev.at(0.3000001))["inside_limit"]
    assert ds.pick_check_cut(dev, 0.0) == 0.2
    assert ds.pick_check_cut(dev, 1.0) == ds.ABOVE_ALL
    assert ds.pick_check_cut(dev, ceiling=0.27) == 0.27
    assert ds.pick_check_cut(rows([0.1], [F])) is None


def test_tied_open_turns_never_push_the_cut_past_the_limit():
    dev = rows([0.2] * 5 + [0.9] * 15 + [0.1], [T] * 20 + [F])
    assert ds.pick_check_cut(dev) == 0.2 and ds.skip_verdict(dev.at(0.2))["misses"]["count"] == 0


def test_the_check_cut_is_held_to_served_laya_s_needs_you_misses():
    expected, needs = [T] * 20 + [F], [T] + [F] * 20
    dev = rows([0.2, 0.3] + [0.8] * 18 + [0.1], expected, needs)
    served = rows([0.9] * 21, expected, needs, cut=0.5)  # misses nothing
    assert ds.pick_check_cut(dev) == 0.3
    assert ds.pick_check_cut(dev, served=served) == 0.2


def test_the_coverage_curve_by_hand():
    found = ds.coverage_curve(rows([0.3, 0.7, 0.1, 0.5, 0.9], [T, T, F, F, F]))
    assert [(at["allowed"], at["cut"], at["misses"], at["checked"]["count"]) for at in found["by_misses"]] == [
        (0, 0.3, 0, 1),
        (1, 0.7, 1, 2),
        (2, ds.ABOVE_ALL, 2, 3),
    ]
    assert [(at["allowed"], at["cut"], at["false_warnings"], at["caught"]["count"]) for at in found["by_warnings"]] == [
        (0, ds.ABOVE_ALL, 0, 0),
        (1, 0.7, 1, 1),
        (2, 0.3, 2, 2),
        (3, 0.1, 3, 2),
    ]


# ── the figures that come after ──


def test_the_scores_by_hand():
    ps, expected = [0.9, 0.8, 0.6, 0.2, 0.3, 0.1], [T, F, T, T, F, F]
    found = ds.decision_scores(rows(ps, expected, cut=0.4), 0.7)
    assert found["confusion"] == {"tp": 1, "fp": 1, "fn": 2, "tn": 2}
    assert (found["precision"]["value"], found["recall"]["value"], found["f1"]) == (50.0, 33.33, 0.4)
    assert (found["false_warnings"]["value"], found["missed_open"]["value"]) == (16.67, 33.33)  # of all six turns
    assert (found["false_done"]["count"], found["false_done"]["n"]) == (1, 3)
    for name in ("auc", "pr_auc", "brier", "ece", "log_loss"):
        assert found[name] == getattr(metrics, name)(ps, expected)
    # house weights: ⚠️ 2·1 + 2, ✅ 3·1 + one done turn (0.8) left without its ✅
    house = {"false_warning": open_work.FALSE_WARNING_COST, "false_done": open_work.FALSE_DONE_COST}
    assert found["costs"] == [{**house, "warning_cost": 4.0, "done_cost": 4.0}]


def test_the_same_marks_under_other_weights_and_per_row_cuts():
    made = ds.Rows([0.9, 0.2, 0.2], [F, T, F], [F, T, F], [1, 2, 3], cuts=[0.4, 0.1, 0.4])  # the open turn's own cut spares it
    found = ds.costs_under(made, 0.7, [ds.Weights(1, 1), ds.Weights(0.5, 10)])
    assert [(at["warning_cost"], at["done_cost"]) for at in found] == [(2, 1), (1.5, 1)]


def test_scores_without_a_warning_or_an_open_turn_have_no_f1():
    found = ds.decision_scores(rows([0.1], [F], cut=0.4), 0.7)
    assert found["f1"] is None and found["precision"]["value"] is None and found["auc"] is None


# ── paired ──


def test_the_bootstrap_redraws_whole_sessions_the_same_for_every_system():
    expected, groups = [T, T, F, T, F, F], ["a", "a", "a", "b", "b", "c"]
    seen: dict[str, list[list]] = {}

    def spy(drawn: ds.Rows) -> float:
        seen.setdefault("first" if drawn.probabilities[0] < 0.5 else "second", []).append(list(drawn.groups))
        return sum(drawn.probabilities) / len(drawn)

    systems = {"first": rows([0.1] * 6, expected, groups=groups), "second": rows([0.6] * 6, expected, groups=groups)}
    found = ds.paired_bootstrap(systems, spy, "first", resamples=200)
    assert seen["first"] == seen["second"]
    for drawn in seen["first"]:
        assert drawn.count("a") % 3 == 0 and drawn.count("b") % 2 == 0
        assert drawn.count("a") / 3 + drawn.count("b") / 2 + drawn.count("c") == 3
    # each system is constant, so every draw differs by exactly 0.5: the paired interval has no width
    assert found["second"]["delta"] == found["second"]["delta_lo"] == found["second"]["delta_hi"] == 0.5
    assert found["first"]["delta"] == 0 and found["first"]["draws"] == 200


def test_the_bootstrap_reads_the_rule_s_own_rates():
    first, second = marks(0, 10, 2, 10), marks(4, 10, 8, 10)
    misses = ds.paired_bootstrap({"a": first, "b": second}, ds.miss_rate, "a", resamples=300)
    assert (misses["a"]["value"], misses["b"]["value"], misses["b"]["delta"]) == (0.0, 0.4, 0.4)
    assert 0 < misses["b"]["delta_lo"] < 0.4 < misses["b"]["delta_hi"] < 1
    checked = ds.paired_bootstrap({"a": first, "b": second}, ds.checked_rate, "a", resamples=300)
    assert checked["b"]["delta"] == 0.6
    assert misses == ds.paired_bootstrap({"a": first, "b": second}, ds.miss_rate, "a", resamples=300)  # seeded


def test_a_draw_without_a_value_is_left_out_for_every_system():
    lone = rows([0.1, 0.9], [T, F], cut=0.5)
    found = ds.paired_bootstrap({"a": lone}, ds.miss_rate, "a", resamples=100)["a"]
    assert found["value"] == 1.0 and 0 < found["draws"] < 100
    nothing = rows([0.1, 0.9], [F, F], cut=0.5)
    found = ds.paired_bootstrap({"a": nothing}, ds.miss_rate, "a", resamples=5)["a"]
    assert found == dict.fromkeys(("value", "lo", "hi", "delta", "delta_lo", "delta_hi")) | {"draws": 0}


def test_the_bootstrap_refuses_one_session_and_other_turns():
    with pytest.raises(ValueError, match="nothing to redraw"):
        ds.paired_bootstrap({"a": rows([0.1, 0.2], [T, F], groups=[1, 1], cut=0.5)}, ds.miss_rate, "a")
    with pytest.raises(ValueError, match="different turns"):
        ds.paired_bootstrap({"a": marks(0, 2, 0, 2), "b": marks(0, 3, 0, 1)}, ds.miss_rate, "a")


def test_mcnemar_counts_discordant_misses():
    found = ds.mcnemar(marks(3, 10, 0, 5), marks(0, 10, 5, 5))
    assert found["more"]["discordant"] == 3 and found["more"]["p"] == 0.125  # 1/2³
    assert found["fewer"]["p"] == 1.0 and found["p"] == 0.25
    checked = ds.mcnemar(marks(3, 10, 0, 5), marks(0, 10, 5, 5), on="checked")
    assert checked["more"]["p"] == 1.0 and checked["fewer"]["p"] == 0.03125 and checked["p"] == 0.0625
    assert ds.mcnemar(marks(1, 4, 0, 1), marks(1, 4, 0, 1))["p"] == 1.0
    with pytest.raises(ValueError, match="not misses"):
        ds.mcnemar(marks(1, 4, 0, 1), marks(1, 4, 0, 1), on="auc")


def test_holm_holds_the_smaller_p_to_half_alpha_and_steps_down():
    assert ds.holm([0.03, 0.04], 0.05) == [(False, 0.025), (False, 0.05)]  # 0.03 ≥ α/2 ends it
    assert ds.holm([0.01, 0.04], 0.05) == [(True, 0.025), (True, 0.05)]
    assert ds.holm([0.04, 0.01], 0.05) == [(True, 0.05), (True, 0.025)]  # in input order
    assert ds.holm([0.01, 0.06], 0.05) == [(True, 0.025), (False, 0.05)]
    assert gate.holm is ds.holm  # one owner


# ── nested ──


def study(turns: int = 160, sessions: int = 40, seed: int = 7) -> tuple[list[bool], list[bool], list[int], random.Random]:
    rng = random.Random(seed)
    expected = [rng.random() < 0.4 for _ in range(turns)]
    needs = [e and rng.random() < 0.5 for e in expected]
    return expected, needs, [i % sessions for i in range(turns)], rng


def signal(expected: list[bool], rng: random.Random, strength: float) -> list[float]:
    return [min(0.99, max(0.01, 0.5 + strength * (0.5 if e else -0.5) + rng.gauss(0, 0.2))) for e in expected]


def test_a_session_never_spans_two_folds():
    expected, _needs, groups, _rng = study(turns=173, sessions=23)
    for seed in range(20):
        folds = ds.group_folds(groups, expected, 5, seed)
        assert set(folds) == set(range(5))
        for group in set(groups):
            assert len({f for f, g in zip(folds, groups) if g == group}) == 1
        opened = [sum(e for e, f in zip(expected, folds) if f == fold) for fold in range(5)]
        assert max(opened) - min(opened) <= 6
    assert ds.group_folds(groups, expected, 5, 1) == ds.group_folds(groups, expected, 5, 1)
    assert ds.group_folds(groups, expected, 5, 1) != ds.group_folds(groups, expected, 5, 2)
    with pytest.raises(ValueError, match="3 sessions cannot fill 5 folds"):
        ds.group_folds([1, 2, 3], [T, F, T], 5, 0)


def test_every_fit_is_blind_to_the_sessions_it_scores():
    expected, needs, groups, rng = study()
    # The column names its row, so a fit can report which rows it was shown and which it answered.
    column = [i / 1000 for i in range(len(expected))]
    calls: list[tuple[set[int], set[int]]] = []

    def spying(columns, labels):
        shown = {round(p * 1000) for p in columns[0]}
        assert [expected[round(p * 1000)] for p in columns[0]] == list(labels)

        def predict(new):
            calls.append((shown, {round(p * 1000) for p in new[0]}))
            return [0.5 + p / 10 for p in new[0]]

        return predict

    found = ds.nested_cv({"row": column}, expected, needs, groups, candidates=[["row"]], fit=spying, repeats=2)
    assert len(calls) == 2 * 5 * (4 + 1)
    for shown, answered in calls:
        assert not {groups[i] for i in shown} & {groups[i] for i in answered}
    # and the outer fold is absent from its own inner fits: the 4 inner fits and the refit see no row of it
    for repeat in range(2):
        for fold in range(5):
            held = {i for i, f in enumerate(found[repeat].folds) if f == fold}
            block = calls[(repeat * 5 + fold) * 5 : (repeat * 5 + fold + 1) * 5]
            assert all(not shown & held for shown, _answered in block)
            assert block[-1][1] == held and all(not answered & held for _shown, answered in block[:-1])
    assert found[0].folds != found[1].folds


def test_a_planted_leak_does_not_raise_the_score():
    """The label itself on one outer fold's turns, noise on every turn that fold's system is built from. Each fold in
    turn is the leaked one, and only its turns are scored."""
    expected, needs, groups, rng = study()
    laya, noise = signal(expected, rng, 0.5), [rng.random() for _ in expected]
    folds = ds.group_folds(groups, expected, ds.OUTER_FOLDS, (ds.SEED, 0))  # the first repeat's own deal

    def scored(extra: list[float] | None) -> ds.Repeat:
        columns = {"laya": laya} | ({} if extra is None else {"extra": extra})
        return ds.nested_cv(columns, expected, needs, groups, repeats=1)[0]

    clean, noisy = scored(None), scored(noise)
    assert clean.folds == noisy.folds == folds
    answers = [0.0] * len(expected)
    cuts = [0.0] * len(expected)
    for fold in range(ds.OUTER_FOLDS):
        leaked = scored([float(e) if f == fold else p for e, f, p in zip(expected, folds, noise)])
        # Exact, whatever the noise does: what was chosen for this fold does not depend on its own turns.
        assert leaked.picks[fold] == noisy.picks[fold]
        for i, f in enumerate(folds):
            if f == fold:
                answers[i], cuts[i] = leaked.rows.probabilities[i], leaked.picks[fold].cut
    planted = ds.Rows(answers, expected, needs, groups, cuts)
    assert metrics.auc(planted.probabilities, expected) <= metrics.auc(clean.rows.probabilities, expected) < 1
    assert ds.skip_verdict(planted)["checked"]["count"] <= ds.skip_verdict(clean.rows)["checked"]["count"] < expected.count(F)


def test_forward_selection_takes_the_signal_and_leaves_the_noise():
    expected, needs, groups, rng = study()
    columns = {"noise": [rng.random() for _ in expected], "good": signal(expected, rng, 0.6), "also": signal(expected, rng, 0.5)}
    found = ds.nested_cv(columns, expected, needs, groups, repeats=2)
    summary = ds.nested_summary(found)
    assert summary["picked"]["good"] == summary["fits"] == 10
    assert summary["picked"].get("noise", 0) < summary["picked"]["also"]
    assert summary["repeats"] == 2 and summary["checked"]["n"] == expected.count(F)
    assert summary["misses"]["min"] <= summary["misses"]["median"] <= summary["misses"]["max"]
    assert found == ds.nested_cv(columns, expected, needs, groups, repeats=2)  # seeded


def test_named_candidates_are_the_only_choice():
    expected, needs, groups, rng = study()
    columns = {"noise": [rng.random() for _ in expected], "good": signal(expected, rng, 0.8)}
    found = ds.nested_cv(columns, expected, needs, groups, candidates=[["noise"], ["good"]], repeats=1)[0]
    assert {pick.columns for pick in found.picks} == {("good",)}
    assert all(found.rows.cuts[i] == found.picks[f].cut for i, f in enumerate(found.folds))


def test_a_search_adds_and_drops_whole_units():
    expected, needs, groups, rng = study()
    columns = {"good": signal(expected, rng, 0.6), "also": signal(expected, rng, 0.5), "x": [rng.random() for _ in expected]}
    columns["y"] = [rng.random() for _ in expected]
    units = [("good", "also"), ("x", "y")]
    for ablate in (False, True):
        found = ds.nested_cv(columns, expected, needs, groups, units=units, ablate=ablate, repeats=1)[0]
        assert {pick.columns for pick in found.picks} == {("good", "also")}, ablate
        assert len(found.fitted) == ds.OUTER_FOLDS
    alone = ds.nested_cv(columns, expected, needs, groups, ablate=True, repeats=1)[0]  # a unit is a column by default
    assert all("good" in pick.columns and not {"x", "y"} <= set(pick.columns) for pick in alone.picks)
    for wrong in ({"candidates": [["good"]], "ablate": True}, {"units": [[]]}, {"units": []}):
        with pytest.raises(ValueError, match="nested_cv: "):
            ds.nested_cv(columns, expected, needs, groups, **wrong)


def test_paired_rates_are_the_paired_bootstrap_of_many_pairs():
    expected, needs, groups, rng = study(turns=60, sessions=12)
    mine, theirs = (rows(signal(expected, rng, s), expected, needs, groups, cut=0.4) for s in (0.3, 0.6))
    rates = ds.PairedRates(mine, resamples=300)
    found = rates([float(c) for c in mine.checked()], [float(c) for c in theirs.checked()])
    for name, statistic in (("misses", ds.miss_rate), ("checked", ds.checked_rate)):
        slow = ds.paired_bootstrap({"mine": mine, "theirs": theirs}, statistic, "theirs", resamples=300)["mine"]
        figures = {key: value for key, value in found[name].items() if key != "p"}
        assert figures == pytest.approx(
            {"delta": slow["delta"], "lo": slow["delta_lo"], "hi": slow["delta_hi"], "draws": slow["draws"]}
        )
    assert rates([0.5] * 60, [0.0] * 60, deals=2)["checked"]["delta"] == 0.5
    # Ten deals of the same marks are the same evidence as one.
    once, tenfold = ([float(c) for c in system.checked()] for system in (mine, theirs))
    assert rates(once, tenfold, deals=10) == found
    with pytest.raises(ValueError, match="share of 3 deals"):
        rates([0.5] * 60, [0.0] * 60, deals=3)
    assert ds.PairedRates(rows([0.1, 0.2], [F, F]), resamples=9)([1, 1], [0, 0])["misses"]["delta"] is None
    with pytest.raises(ValueError, match="nothing to redraw"):
        ds.PairedRates(rows([0.1, 0.2], [T, F], groups=[1, 1]))


def test_the_sign_flip_by_hand_and_against_every_pattern():
    assert ds.sign_flip([]) == ds.sign_flip([0, 0]) == 1
    assert ds.sign_flip([3]) == 1, "one conversation proves nothing"
    assert ds.sign_flip([1] * 6) == ds.sign_flip([-4] * 6 + [0] * 9) == 2 / 2**6
    assert ds.sign_flip([1] * 20) == 2 / 2**20, "far under any level Holm asks for"
    rng = random.Random(5)
    for _ in range(20):
        gaps = [rng.randint(-6, 6) for _ in range(9)]
        flips = [sum(sign * gap for sign, gap in zip(signs, gaps)) for signs in itertools.product((1, -1), repeat=9)]
        assert ds.sign_flip(gaps) == pytest.approx(sum(abs(total) >= abs(sum(gaps)) for total in flips) / 2**9)


def test_equal_systems_on_turns_that_agree_within_a_conversation_are_seldom_told_apart():
    """The same true rate for both, 40 conversations of 5 turns whose disagreements go together: a test at 0.05 may be
    wrong once in 20. By turns McNemar is wrong far more often."""
    rng = random.Random(1)
    groups = [i // 5 for i in range(200)]
    rates = ds.PairedRates(rows([0.0] * 200, [F] * 200, groups=groups), resamples=1)
    by_turn = by_conversation = 0
    for _ in range(400):
        shared = [rng.random() for _ in range(40)]
        drawn = [shared[group] if rng.random() < 0.9 else rng.random() for group in groups]
        # Under 0.25 only the first system draws ✅, up to 0.5 only the second, past 0.75 both.
        mine, theirs = ([u < 0.25 or u > 0.75 for u in drawn], [0.25 <= u < 0.5 or u > 0.75 for u in drawn])
        pair = [rows([0.1 if c else 0.9 for c in marks], [F] * 200, groups=groups, cut=0.5) for marks in (mine, theirs)]
        by_turn += ds.mcnemar(pair[0], pair[1], on="checked")["p"] < 0.05
        by_conversation += rates(mine, theirs)["checked"]["p"] < 0.05
    assert by_conversation / 400 <= 0.075 and by_turn / 400 >= 0.2


def test_holm_s_adjusted_p_is_under_alpha_where_holm_rejects():
    assert ds.holm_p([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06]) and ds.holm_p([]) == []
    rng = random.Random(2)
    for _ in range(50):
        ps = [rng.random() ** 4 for _ in range(12)]
        assert [p < 0.05 for p in ds.holm_p(ps)] == [rejected for rejected, _level in ds.holm(ps, 0.05)]


def test_the_comparison_reads_only_the_turns_served_laya_may_be_scored_on():
    expected, needs = [T] * 20 + [F], [T] * 20 + [F]
    system = rows([0.1] + [0.9] * 19 + [0.1], expected, needs, cut=0.5)  # one NEEDS YOU miss, on the first turn
    served = rows([0.9] * 21, expected, needs, cut=0.5)
    whole = ds.skip_verdict(system, served=served)
    assert whole["needs_inside"] is False and whole["compared"] == {"rows": 21, "needs": 20, "needs_misses_outside": 0}
    apart = ds.skip_verdict(system, served=replace(served, shared=[F] + [T] * 20))
    assert apart["needs_inside"] is True and apart["compared"] == {"rows": 20, "needs": 19, "needs_misses_outside": 1}
    assert apart["misses"] == whole["misses"], "the first half of the limit reads every turn"
    nothing = ds.skip_verdict(system, served=replace(served, shared=[F] * 20 + [T]))
    assert nothing["needs_inside"] is None and nothing["compared"]["needs"] == 0
    assert ds.skip_verdict(system)["compared"] is None
    # The cut is held to served Laya's misses on those turns only.
    assert ds.pick_check_cut(system, 0.05, served) == 0.1
    assert ds.pick_check_cut(system, 0.05, replace(served, shared=[F] + [T] * 20)) == 0.9
    assert replace(served, shared=[F] + [T] * 20).take([1, 0]).shared == [T, F]
    with pytest.raises(ValueError, match="columns"):
        replace(served, shared=[T])


def test_the_nested_cut_is_held_to_served_laya_s_needs_you_misses():
    expected, needs, groups, rng = study()
    columns = {"laya": signal(expected, rng, 0.4)}
    perfect = rows([float(e) for e in expected], expected, needs, groups, cut=0.5)
    free = ds.nested_cv(columns, expected, needs, groups, repeats=1)[0]
    held = ds.nested_cv(columns, expected, needs, groups, repeats=1, served=perfect)[0]
    assert all(h.cut <= f.cut for h, f in zip(held.picks, free.picks))
    assert any(h.cut < f.cut for h, f in zip(held.picks, free.picks))


def test_nested_cv_refuses_rows_it_cannot_fold():
    expected, needs, groups, _rng = study(turns=20, sessions=10)
    for columns, candidates in (({}, None), ({"a": [0.5] * 20}, []), ({"a": [0.5] * 20}, [[]])):
        with pytest.raises(ValueError, match="no columns"):
            ds.nested_cv(columns, expected, needs, groups, candidates=candidates)
    with pytest.raises(ValueError, match="columns of"):
        ds.nested_cv({"a": [0.5]}, expected, needs, groups)
    with pytest.raises(ValueError, match="one class"):
        ds.nested_cv({"a": [0.5] * 20}, [F] * 20, [F] * 20, groups, inner=2)
    with pytest.raises(ValueError, match="sessions cannot fill"):
        ds.nested_cv({"a": [0.5] * 20}, expected, needs, [1] * 20)
