"""Ensembles, routing and cascades on invented voters whose errors are known. Every number here is invented."""

from __future__ import annotations

import math
import random
from dataclasses import replace

import pytest

from laya_lab import decision_ensembles as de
from laya_lab import decision_stats as ds
from laya_lab import decisions
from laya_lab import decision_report as report

T, F = True, False
TURNS = 160
QUESTIONS = ("q", "asking", "read")


def turns(n: int = TURNS, sessions: int = 40, seed: int = 7) -> tuple[ds.Rows, random.Random]:
    rng = random.Random(seed)
    expected = [rng.random() < 0.4 for _ in range(n)]
    needs = [e and rng.random() < 0.5 for e in expected]
    return ds.Rows([0.0] * n, expected, needs, [i % sessions for i in range(n)]), rng


def voter(rows: ds.Rows, rng: random.Random, strength: float) -> list[float]:
    """p(open) that leans the right way by `strength`; 0 is a voter that knows nothing."""
    return [min(0.99, max(0.01, 0.5 + strength * (0.5 if e else -0.5) + rng.gauss(0, 0.2))) for e in rows.expected]


@pytest.fixture(scope="module")
def panel() -> tuple[ds.Rows, dict[str, list[float]]]:
    """A small voter, a large one, and one that knows nothing, three questions each."""
    rows, rng = turns()
    strengths = {"small": 0.5, "large": 0.9, "coin": 0.0}
    return rows, {f"{name}:{q}": voter(rows, rng, strength) for name, strength in strengths.items() for q in QUESTIONS}


def fold_rows(repeat: ds.Repeat, fold: int) -> tuple[list[int], list[int]]:
    return [i for i, f in enumerate(repeat.folds) if f != fold], [i for i, f in enumerate(repeat.folds) if f == fold]


def at(column: list[float], index: list[int]) -> list[float]:
    return [column[i] for i in index]


# ── each combination by hand ──


def answers(fit: ds.Fit, *new: list[float]) -> list[float]:
    fitted = fit([[0.1, 0.9]] * len(new), [F, T])
    return list(fitted([list(column) for column in new]))


def test_the_rules_that_learn_nothing_by_hand():
    assert answers(de.fit_mean, [0.2, 0.5], [0.6, 0.7]) == pytest.approx([0.4, 0.6])
    assert answers(de.fit_cautious, [0.2, 0.7], [0.6, 0.5]) == [0.6, 0.7]
    # 0.9 is worth 0.8 and 0.4 is worth 0.2: (0.72 + 0.08) / 1.0. Two coin tosses stay one.
    assert answers(de.fit_confidence, [0.9, 0.5], [0.4, 0.5]) == pytest.approx([0.8, 0.5])


def test_the_weighted_mean_shares_out_by_worth(panel):
    rows, columns = panel
    weights = de.pool_weights([columns["large:q"], columns["coin:q"]], rows.expected)
    assert math.fsum(weights) == pytest.approx(1) and min(weights) >= 0 and weights[0] > 0.95
    twins = de.pool_weights([columns["small:q"], columns["small:q"]], rows.expected)
    assert twins == pytest.approx([0.5, 0.5])

    def loss(share: float) -> float:
        mixed = [share * a + (1 - share) * b for a, b in zip(columns["small:q"], columns["large:q"])]
        return -sum(math.log(p if e else 1 - p) for p, e in zip(mixed, rows.expected))

    found = de.pool_weights([columns["small:q"], columns["large:q"]], rows.expected)[0]
    assert loss(found) <= min(loss(step / 100) for step in range(101)) + 1e-3


def test_the_router_takes_the_member_surest_once_calibrated(panel):
    rows, columns = panel
    # Always near 1, whatever the turn: the loudest raw p, and worth nothing.
    loud = [0.97 + 0.0001 * (i % 7) for i in range(TURNS)]
    fitted = de.fit_router([columns["large:q"], loud], rows.expected)
    alone = ds.fit_stack([columns["large:q"]], rows.expected)
    sure = [i for i, p in enumerate(columns["large:q"]) if abs(p - 0.5) > 0.3]
    assert len(sure) > 50
    said = fitted([columns["large:q"], loud])
    assert at(said, sure) == pytest.approx(at(alone([columns["large:q"]]), sure))


def test_the_abstention_says_nothing_only_where_its_members_are_far_apart(panel):
    rows, columns = panel
    pair = [columns["small:q"], columns["large:q"]]
    fitted = de.fit_abstention(pair, rows.expected)
    each = [ds.fit_stack([column], rows.expected)([column]) for column in pair]
    held = fitted.withholds(pair)
    assert held == [abs(a - b) > de.FAR_APART for a, b in zip(*each)] and 0 < sum(held) < TURNS
    assert all((p == de.TOP) == flag for p, flag in zip(fitted(pair), held))
    scored = de.score(de.System("a", ("small:q", "large:q"), de.fit_abstention), columns, rows, repeats=2)
    assert 0 < scored.figures["withheld"] < 1
    for repeat in scored.found:
        for fold, fit in enumerate(repeat.fitted):
            _train, test = fold_rows(repeat, fold)
            checked = at(repeat.rows.checked(), test)
            assert not any(c and h for c, h in zip(checked, fit.withholds([at(column, test) for column in pair])))


# ── agreement ──


def test_agreement_never_checks_a_turn_one_member_calls_open(panel):
    rows, columns = panel
    names = ("small:q", "large:q", "coin:q")
    scored = de.score(de.System("all", names, de.fit_agreement), columns, rows, repeats=2)
    checked = vetoed = 0
    for repeat in scored.found:
        drew = repeat.rows.checked()
        for fold in range(ds.OUTER_FOLDS):
            train, test = fold_rows(repeat, fold)
            learned = replace(rows, probabilities=[0.0] * len(rows)).take(train)
            cuts = {name: ds.pick_check_cut(replace(learned, probabilities=at(columns[name], train))) for name in names}
            for i in test:
                calls_open = [columns[name][i] >= cuts[name] for name in names]
                assert not (drew[i] and any(calls_open))
                checked, vetoed = checked + drew[i], vetoed + (sum(calls_open) == 1)
    assert checked and vetoed, "it checks some turns, and one member alone holds others back"


# ── cascades ──


def test_a_cascade_calls_the_second_model_only_on_unsure_turns(panel):
    rows, columns = panel
    small, large = columns["large:q"], columns["small:q"]  # a first voter good enough to be sure of many turns
    fitted = de.fit_cascade(1)([small, large], rows.expected)
    passed = fitted.passes([small])  # the first stage's column alone decides
    assert passed == fitted.passes([small, large]) and 0 < sum(passed) < TURNS / 2
    # Nothing is read of the second model where it was not asked: any answer there, even none, changes nothing.
    unread = [p if on else math.nan for p, on in zip(large, passed)]
    assert fitted([small, unread]) == fitted([small, large])
    alone = ds.fit_stack([small], rows.expected)([small])
    both = ds.fit_stack([small, large], rows.expected)([small, large])
    assert fitted([small, large]) == pytest.approx([b if on else a for a, b, on in zip(alone, both, passed)])
    # Unsure is one stretch of the first model's p, and outside it that model errs on at most SURE of a class.
    unsure = [p for p, on in zip(alone, passed) if on]
    assert all(on == (min(unsure) <= p <= max(unsure)) for p, on in zip(alone, passed))
    under = sum(p < min(unsure) and e for p, e in zip(alone, rows.expected))
    over = sum(p > max(unsure) and not e for p, e in zip(alone, rows.expected))
    assert under <= de.SURE * sum(rows.expected) and over <= de.SURE * (TURNS - sum(rows.expected))


def test_a_cascade_passes_on_a_turn_its_own_questions_disagree_about():
    # The first question is always right, so its voter is sure of every turn; the second contradicts it on turn 0.
    expected = [i % 2 == 1 for i in range(40)]
    q = [0.9 if e else 0.1 for e in expected]
    read = [0.8 if i == 0 else p for i, p in enumerate(q)]
    fitted = de.fit_cascade(2)([q, read, q], expected)
    assert [i for i, on in enumerate(fitted.passes([q, read])) if on] == [0]
    assert not any(de.fit_cascade(1)([q, q], expected).passes([q]))


def test_a_cascade_reports_what_it_passed_on_and_is_charged_for_no_more(panel):
    rows, columns = panel
    ms = {"large": [math.nan] + [100.0] * (TURNS - 1), "small": [math.nan] + [1000.0] * (TURNS - 1)}
    found = de.score(de.cascade("c", ["large:q"], ["small:q"]), columns, rows, ms=ms, repeats=2)
    share = found.figures["to_large"]
    assert 0 < share < 0.6 and found.figures["asked"] == {"large": 1, "small": share}
    assert found.figures["requests"] == pytest.approx(1 + share)
    assert found.figures["ms"]["mean"] == pytest.approx(100 + 1000 * share, abs=10)  # turn 0 is not timed
    assert found.figures["ms"]["p50"] in (100, 1100)
    passed = [de.asked_in(de.cascade("c", ["large:q"], ["small:q"]), repeat, columns)["small"] for repeat in found.found]
    assert sum(map(sum, passed)) / (2 * TURNS) == pytest.approx(share, abs=1e-4)
    whole = de.score(de.System("m", ("large:q", "small:q"), de.fit_mean), columns, rows, ms=ms, repeats=1).figures
    assert whole["to_large"] == 1 and whole["ms"] == {"mean": 1100, "p50": 1100, "p90": 1100}
    with pytest.raises(ValueError, match="asked again"):
        de.cascade("c", ["small:q"], ["small:read"])


def test_a_cost_adds_up_the_measured_parts_by_hand():
    ms = {"a": [math.nan, 10, 20, 30], "b": [math.nan, 100, 200, 300]}
    asked = [{"a": [T, T, T, T], "b": [T, F, F, T]}]
    found = de.cost_of(["a", "b"], asked, ms)
    assert found["asked"] == {"a": 1, "b": 0.5} and found["to_large"] == 0.5 and found["requests"] == 1.5
    assert found["ms"] == {"mean": 120, "p50": 20, "p90": 268}
    assert de.cost_of(["a", "b"], asked, {"a": ms["a"]})["ms"] is None, "a voter nobody timed"
    assert de.cost_of(["a"], [{"a": [T] * 4}], None) == {"asked": {"a": 1}, "to_large": None, "requests": 1, "ms": None}


# ── selection and ablation ──


def test_a_useless_model_is_dropped_by_ablation(panel):
    rows, columns = panel
    systems = {
        system.name: system
        for system in de.systems_for(dict.fromkeys(("small", "large", "coin"), QUESTIONS), [("small", "large", "coin")])
    }
    found = de.score(systems["small+large+coin/drop-model"], columns, rows, repeats=2).figures
    assert found["fits"] == 10 and found["kept"]["large"] == 10
    assert found["kept"]["coin"] <= 2 and found["asked"]["coin"] <= 0.2 and found["to_large"] == found["asked"]["coin"]


def test_a_useless_question_is_dropped_and_never_added():
    rows, rng = turns()
    columns = {f"{v}:q": voter(rows, rng, 0.7) for v in ("a", "b")} | {f"{v}:noise": voter(rows, rng, 0) for v in ("a", "b")}
    systems = {system.name: system for system in de.systems_for(dict.fromkeys(("a", "b"), ("q", "noise")), [("a", "b")])}
    for search in ("forward", "drop-question"):
        kept = de.score(systems[f"a+b/{search}"], columns, rows, repeats=2).figures["kept"]
        assert kept["q"] == 10 and kept["noise"] <= 2, search


# ── nothing sees what it is scored on ──


def every_system(names=("small", "large", "coin")) -> list[de.System]:
    return de.systems_for(dict.fromkeys(names, QUESTIONS), [names[:2], names])


def test_the_systems_a_study_compares():
    names = [system.name for system in every_system()]
    assert len(set(names)) == len(names)
    for expected in (
        "small:read",
        "small/cautious-2q",
        "small+large/cascade",
        "small+large+coin/cascade-2q",
        "small+large/router",
    ):
        assert expected in names
    assert {f"small+large/{rule}" for rule in de.RULES} < set(names)
    first = {system.name: system.first for system in every_system() if system.first}
    assert first["small+large+coin/cascade"] == 1 and first["small+large+coin/cascade-2q"] == 2
    # One question each: no second question, no question to choose. A group with a voter that is not here is left out.
    few = [system.name for system in de.systems_for({"rules": ["q"], "floor": ["q"]}, [("rules", "floor"), ("rules", "gone")])]
    assert few == [
        "rules:q",
        "floor:q",
        *(f"rules+floor/{rule}" for rule in de.RULES),
        "rules+floor/cascade",
        "rules+floor/drop-model",
    ]


@pytest.mark.parametrize("system", [s for s in every_system() if s.voters == ["small", "large"]], ids=lambda system: system.name)
def test_no_fitted_system_sees_its_test_fold(panel, system):
    rows, columns = panel
    # Each p names its turn, whatever columns a search picks.
    marked = {name: [p + (at * TURNS + i) * 1e-9 for i, p in enumerate(columns[name])] for at, name in enumerate(system.columns)}
    row_of = {p: i for column in marked.values() for i, p in enumerate(column)}
    assert len(row_of) == TURNS * len(system.columns)
    calls = []

    def spying(shown, labels):
        learned = [row_of[p] for p in shown[0]]
        assert labels == [rows.expected[i] for i in learned]
        fitted = system.fit(shown, labels)

        def answer(new):
            calls.append((learned, [row_of[p] for p in new[0]]))
            return fitted(new)

        return answer

    found = de.score(replace(system, fit=spying), marked, rows, repeats=1).found[0]
    assert len(calls) >= ds.OUTER_FOLDS * (ds.INNER_FOLDS + 1)
    for learned, answered in calls:
        assert not {rows.groups[i] for i in learned} & {rows.groups[i] for i in answered}
    finals = [(learned, answered) for learned, answered in calls if len(learned) + len(answered) == TURNS]
    assert [sorted(answered) for _learned, answered in finals] == [fold_rows(found, fold)[1] for fold in range(ds.OUTER_FOLDS)]


# ── the ranking ──


def figures(inside, checked, misses, ms=None, repeats=10):
    return {
        "inside_limit": inside,
        "repeats": repeats,
        "checked": {"median": checked},
        "misses": {"median": misses},
        "ms": ms and {"mean": ms},
    }


def test_the_order_is_the_win_rule_s():
    found = {
        "over, more": figures(5, 60, 4),
        "over, fewer": figures(0, 10, 3),
        "slow": figures(6, 40, 1, 900),
        "quick": figures(6, 40, 1, 90),
        "misses more": figures(6, 40, 2, 1),
        "best": figures(6, 41, 2),
        "untimed": figures(10, 40, 1),
    }
    order = sorted(found, key=lambda name: de.by_win_rule(name, found[name]))
    assert order == ["best", "quick", "slow", "untimed", "misses more", "over, fewer", "over, more"]


def test_every_system_is_ranked_beside_served_laya_and_its_own_best_member(panel):
    rows, columns = panel
    live = replace(rows, probabilities=columns["small:q"]).at(0.2)
    pair = [system for system in every_system() if system.name in ("small+large/mean", "small+large/cascade")]
    found = de.rank(pair, columns, rows, served=("small", live), repeats=2)
    assert set(found) == {"small:q", "large:q", "small+large/mean", "small+large/cascade", "small (live)"}
    order = [de.by_win_rule(name, system) for name, system in found.items()]
    assert order == sorted(order)
    whole = ds.skip_verdict(live, served=live)
    assert found["small (live)"]["misses"]["share"] == whole["misses"] and "vs_served" not in found["small (live)"]
    assert found["small (live)"]["inside_limit"] == whole["inside_limit"] and found["small (live)"]["repeats"] == 1
    places = list(found)
    best = min(("small:q", "large:q"), key=places.index)
    for name in ("small+large/mean", "small+large/cascade"):
        assert found[name]["vs_best"]["member"] == best and set(found[name]["vs_served"]) == {"misses", "checked"}
        assert found[name]["vs_best"]["checked"]["p_holm"] is found[name]["vs_served"]["misses"]["p_holm"] is None
        assert found[name]["vs_served"]["checked"]["p_holm"] >= found[name]["vs_served"]["checked"]["p"]
        assert found[name]["vs_served"]["checked"]["holm"] in (T, F) and found[name]["compared"]["rows"] == TURNS
    assert "vs_best" not in found["large:q"] and found["large:q"]["vs_served"]["checked"]["delta"] > 0
    # Not held to NEEDS YOU: still compared with served Laya, with only the first half of the limit read.
    loose = de.rank(pair, columns, rows, served=("small", live), hold=False, repeats=1)
    assert loose["large:q"]["compared"] is None and loose["large:q"]["vs_served"]


def test_a_median_between_two_counts_is_read_against_the_system():
    expected = [T] * 4 + [F] * 4
    deals = [
        ds.Repeat(ds.Rows(ps, expected, [F] * 8, range(8), [0.5] * 8), [], [])
        for ps in (
            [0.1, 0.9, 0.9, 0.9] + [0.1] * 4,
            [0.9, 0.9, 0.9, 0.9] + [0.1] * 3 + [0.9],
        )
    ]
    found = de.figures_of(deals, None)
    assert found["misses"]["median"] == 0.5 and found["misses"]["share"]["count"] == 1
    assert found["checked"]["median"] == 3.5 and found["checked"]["share"]["count"] == 3
    assert found["inside_limit"] == 1 and not de.is_inside(found) and not found["proven"]
    assert de.marks_of(deals) == [0.5, 0, 0, 0, 1, 1, 1, 0.5]


# ── the report ──


def private(n: int = 120, needs=("you", "running")) -> decisions.PrivateRows:
    """Private rows, every third one open, two turns a conversation."""
    rows = [(str(i), "s", i % 3 == 0) for i in range(n)]
    turns = [decisions.Turn(None, needs[i // 3 % len(needs)] if y else "done", f"s{i // 2}") for i, (_, _, y) in enumerate(rows)]
    return decisions.PrivateRows(rows, [None] * n, turns)


def study_votes(rows, *names):
    rng = random.Random(3)
    lean = {name: 0.6 + 0.1 * at for at, name in enumerate(names)}
    made = {}
    for name in names:
        ps = [min(0.99, max(0.01, 0.5 + lean[name] * (0.5 if y else -0.5) + rng.gauss(0, 0.15))) for _, _, y in rows]
        made[name] = {"q": ps, "read": [1 - p for p in ps]}
    return made


@pytest.fixture
def one_deal(monkeypatch):
    monkeypatch.setattr(ds, "REPEATS", 1)


def test_the_report_ranks_every_system_on_the_same_rows(one_deal):
    rows = private()
    votes = study_votes(rows, "laya-served", "kev-4b", "old", "new")
    seen = {
        "laya-served": report.Seen(frozenset([0])),
        "kev-4b": report.Seen(frozenset([1, 2])),
        "old": report.Seen(frozenset(range(70))),
        "new": None,
    }
    ms = {name: [math.nan] + [100.0] * 119 for name in votes}
    board = report.ranking(rows, votes, [("laya-served", "kev-4b"), ("laya-served", "old")], None, seen, ms)
    assert board["n"] == 117 and board["left_out"] == 3 and board["positive"] == 39
    assert board["off"] == {"old": "it trained on 70 of 120 rows", "new": "training record missing"}
    systems = board["systems"]
    assert {system["misses"]["n"] for system in systems.values()} == {39} and "laya-served (live)" in systems
    assert "laya-served+kev-4b/cascade-2q" in systems and not any("old" in name for name in systems)
    # `read` points at done: turned round, it is the served question again.
    assert systems["kev-4b:read"]["misses"] == systems["kev-4b:q"]["misses"]
    assert board["winner"] == board["first"] == next(iter(systems)) and board["ungraded"] == 0
    text = report.ranking_lines(board)
    lines = {line.split()[1]: line for line in text if line[2:7].strip().isdigit()}
    assert [line.split()[0] for line in lines.values()] == [str(place + 1) for place in range(len(systems))]
    assert "117 turns, 39 open" in text[1] and any("3 rows left out" in line for line in text)
    assert "best member" in lines["laya-served+kev-4b/mean"] and " 100% " in lines["laya-served+kev-4b/mean"]
    assert "kept laya-served " in lines["laya-served+kev-4b/drop-model"] and " 200      200 " in lines["laya-served+kev-4b/mean"]
    assert any("not ranked, new: training record missing" in line for line in text)
    assert any(f"first by the win rule: {board['winner']}" in line for line in text)


def test_no_winner_where_needs_you_was_not_measured(one_deal):
    rows = private(needs=(None,))
    votes = study_votes(rows, "laya-served", "kev-4b")
    board = report.ranking(rows, votes, decisions.GROUPS)
    text = "\n".join(report.ranking_lines(board))
    assert board["winner"] is None and "NEEDS YOU not measured" in text and "first by" not in text and "proven" not in text
    assert "inside on misses" in text and board["systems"]["kev-4b:q"]["vs_served"], "the turns can still be compared"
    # No NEEDS YOU turn that served Laya may be scored on: its half of the limit is unread.
    apart = private(needs=("running",))
    board = report.ranking(apart, votes, decisions.GROUPS)
    assert board["winner"] is None and report.UNCOMPARED in "\n".join(report.ranking_lines(board))
    alone = report.ranking(private(), {"kev-4b": votes["kev-4b"]}, decisions.GROUPS)
    text = "\n".join(report.ranking_lines(alone))
    assert alone["winner"] is None and "served Laya is not here to compare" in text


def test_rows_that_cannot_be_ranked_say_why(one_deal):
    votes = study_votes(private(12), "kev-4b")
    few = report.ranking(
        decisions.PrivateRows(
            [(str(i), "s", i % 3 == 0) for i in range(12)], [None] * 12, [decisions.Turn(None, None, "one")] * 12
        ),
        votes,
        [],
    )
    assert "sessions cannot fill" in few["skipped"]
    nobody = report.ranking(private(12), votes, [], None, {"kev-4b": None})
    assert "ranking skipped: no voter" in report.ranking_lines(nobody)[1] and nobody["off"]


def test_the_ranking_says_what_its_verdicts_rest_on(one_deal):
    partly = private(needs=("you", None))
    votes = study_votes(partly, "laya-served")
    votes["laya-served"]["q"][3] = 0.05  # an open turn nobody split, drawn ✅ at the live cut
    swept = report.Cut(0.3, "", True, None, "operator")
    text = report.ranking_lines(report.ranking(partly, votes, [], {"laya-served": swept}))
    live = next(line for line in text if "(live)" in line)
    assert "inside so far at its live cut, 1 miss ungraded" in live and "proven" not in live
    assert "Only the p of the checked turns against served Laya is adjusted" in report.RANKING_HEAD
    assert any("live cut was chosen on these rows" in line for line in text)
    assert report.change_text({"delta": None, "lo": None, "hi": None}) == "-"


def test_a_voter_never_asked_the_served_question_joins_no_group():
    systems = de.systems_for({"a": ["q"], "b": ["read"]}, [("a", "b")])
    assert [system.name for system in systems] == ["a:q", "b:read"]
    with pytest.raises(ValueError, match="open turn"):
        de.fit_agreement([[0.1, 0.2]], [F, F])


def test_no_winner_while_a_miss_of_it_is_ungraded(one_deal):
    # One open turn in four is split, so half of the limit is measured, and the leader hides turns nobody split.
    rows = private(240, needs=("you", None, None, None))
    votes = study_votes(rows, "laya-served", "kev-4b")
    for i in (3, 6, 15):
        votes["kev-4b"]["q"][i] = 0.01
        votes["kev-4b"]["read"][i] = 0.99
        votes["laya-served"]["q"][i] = 0.01
        votes["laya-served"]["read"][i] = 0.99
    board = report.ranking(rows, votes, [("laya-served", "kev-4b")])
    first = board["first"]
    assert first == next(iter(board["systems"])) and board["winner"] is None
    assert board["ungraded"] == board["systems"][first]["ungraded"] > 0 and not board["systems"][first]["proven"]
    text = "\n".join(report.ranking_lines(board))
    assert f"first so far, {board['ungraded']} misses ungraded: {first}." in text and "first by the win rule" not in text


def test_an_ungraded_miss_in_any_deal_counts():
    expected, needs = [T] * 30 + [F] * 10, [T, None] + [F] * 28 + [F] * 10
    served = ds.Rows([0.9] * 30 + [0.1] * 10, expected, needs, range(40), [0.5] * 40)
    miss = replace(served, probabilities=[0.9, 0.1] + [0.9] * 28 + [0.1] * 10)
    found = de.figures_of([ds.Repeat(rows, [], []) for rows in (served, served, served, miss)], served)
    assert found["ungraded"] == 1 and found["misses"]["median"] == 0 and not found["proven"]


def test_the_ranking_counts_rows_near_training_and_can_go_without_them(one_deal):
    rows = private(240)
    votes = study_votes(rows, "laya-served", "kev-4b")
    seen = {
        "laya-served": report.Seen(calibrated=None),
        "kev-4b": report.Seen(frozenset([0]), frozenset(range(100, 140)), frozenset(range(1, 90))),
    }
    groups = [("laya-served", "kev-4b")]
    board = report.ranking(rows, votes, groups, None, seen)
    assert board["voters"]["kev-4b"] == {"left_out": 1, "calibrated_on": 40, "near_training": 89}
    assert board["voters"]["laya-served"] == {"left_out": 0, "calibrated_on": None, "near_training": 0}
    text = "\n".join(report.ranking_lines(board))
    line = next(line for line in text.splitlines() if line.startswith("  kev-4b ·"))
    assert "40 rows used to calibrate" in line and "at least 89 rows share a conversation" in line
    assert "1 row left out" in line and "  laya-served · rows used to calibrate: unknown" in text
    apart = report.ranking(rows, votes, groups, None, seen, without_near=True)
    assert apart["n"] == 150 and apart["left_out"] == 90 and apart["voters"]["kev-4b"]["near_training"] == 0
    assert "of a conversation trained on" in "\n".join(report.ranking_lines(apart))
    more = {**seen, "kev-4b": report.Seen(frozenset([0]), frozenset(), frozenset(range(1, 130)))}
    off = report.ranking(rows, votes, groups, None, more, without_near=True)["off"]
    assert off == {"kev-4b": "it trained on, or shares a conversation with its training on, 130 of 240 rows"}


def test_voters_that_empty_the_set_together_are_named(one_deal):
    rows = private(240)
    votes = study_votes(rows, "laya-served", "a", "b", "c")
    trained = {"laya-served": range(100), "a": range(60, 130), "b": range(130, 210), "c": range(200, 215)}
    seen = {voter: report.Seen(frozenset(index)) for voter, index in trained.items()}
    board = report.ranking(rows, votes, [("laya-served", "c")], None, seen)
    # Each leaves more than half alone; all of them leave 25. `b` frees the most, then `a`; served Laya is kept.
    assert list(board["voters"]) == ["laya-served", "c"] and board["n"] == 125
    assert board["off"] == {
        "b": "together the voters left 25 of 240 rows; it trained on 80, and without it 95 are left",
        "a": "together the voters left 95 of 240 rows; it trained on 70, and without it 125 are left",
    }
    assert "not ranked, b: together the voters left 25 of 240 rows" in "\n".join(report.ranking_lines(board))
