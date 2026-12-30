"""The audit's pairs, missing evidence, and the two orders of a push and a read. No rack needed."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import speed_audit as audit
import speed_cases
import speed_fixture


def block():
    value = speed_cases.new_block(audit.CASE, "macos-arm64-12c", "a" * 40, "p", {})
    for n in range(1, 6):
        trial = speed_cases.TrialResult(run=n, owned=True, fixture="same", foreign_writes=0)
        # A long tail in one trial cannot outvote four trials with one observation each.
        for name in audit.PRIMARY:
            trial.samples[f"{name}_control"] = [10]
            trial.samples[f"{name}_repeat"] = [11]
            trial.samples[f"{name}_isolated"] = [8] if n < 5 else [20] * 50
        value.trials.append(trial)
    return value


def test_registry_and_alternating_control():
    assert speed_cases.load_case("audit") is audit.CASE
    assert audit.order(1) == ("control", "repeat", "isolated")
    assert audit.order(2) == tuple(reversed(audit.order(1)))
    assert audit.order(3) == audit.order(1)
    lines = speed_cases.block_lines(block(), audit.CASE.headline)
    assert lines[1].startswith("3 independent comparisons with 5 paired runs each and 0 unclassified findings")
    assert lines[1].count("signal, 4/5 lower, median saving 2.00") == 3


def test_each_signal_must_beat_its_own_noise_and_win_four_pairs():
    result = block()
    for trial in result.trials:
        trial.samples["tail_rss_repeat"] = [12]
    result.trials[0].samples["snapshot_isolated"] = [10]
    said = audit.headline(result)
    assert "mirror_rss: signal" in said
    assert "tail_rss: inconclusive, 4/5" in said
    assert "snapshot: inconclusive, 3/5" in said
    assert "0 unclassified" in said
    result.trials.pop()
    assert "signal" not in audit.headline(result)


@pytest.mark.parametrize(
    "field,value",
    [("failure", "stale"), ("owned", False), ("foreign_writes", 1), ("fixture", "other"), ("conditions", {"power": "other"})],
)
def test_one_broken_run_is_never_dropped_from_the_denominator(field, value):
    result = block()
    setattr(result.trials[0], field, value)
    assert "3 unclassified findings" in audit.headline(result)


def test_a_missing_control_is_no_evidence():
    result = block()
    result.trials[0].samples["snapshot_repeat"].clear()
    assert "1 unclassified" in audit.headline(result)
    result.trials.clear()
    assert "3 unclassified" in audit.headline(result)


OLD = {"revision": "old", "unchanged": True}
NEW = {"revision": "new", "plans": [{"path": "two", "title": "Audit change"}]}


def recovery(raced, fresh=NEW, count=2):
    counts = iter((1, count))
    answers = iter((raced, fresh))

    def need(path, body=None):
        if path == "/snapshot":
            return {"changes": {"epoch": "one", "revs": {"plans": next(counts)}}}
        if path == "/plans?list=1":
            return {"revision": "old"}
        if path == "/plan":
            assert body["path"] == "two" and body["plan"]["title"] == "Audit change"
            return {}
        assert path == "/plans?list=1&known=old"
        return next(answers)

    audit.check_recovery(SimpleNamespace(client=SimpleNamespace(need=need), plan_paths=["one", "two"], spec=speed_fixture.Spec()))


def test_a_read_overlapping_a_push_can_be_wholly_before_or_wholly_after():
    recovery(OLD)
    recovery(NEW)


def test_missing_count_stale_poll_and_mixed_answers_fail_independently():
    with pytest.raises(speed_cases.CaseError, match="invisible"):
        recovery(NEW, count=1)
    with pytest.raises(speed_cases.CaseError, match="validator"):
        recovery(NEW, fresh=OLD)
    with pytest.raises(speed_cases.CaseError, match="unchanged"):
        recovery({**OLD, "revision": "new"})
    with pytest.raises(speed_cases.CaseError, match="mixed"):
        recovery({**NEW, "plans": [{"path": "one", "title": "Audit change"}]})


def test_no_helper_reads_input_outside_the_fixture(monkeypatch):
    import dev_rack

    monkeypatch.delenv("TLDRACK_CONFIG_DIR", raising=False)
    with pytest.raises(dev_rack.RackError, match="sealed dev rack"):
        audit.child()


def test_mirror_child_rejects_paths_from_input(monkeypatch, tmp_path):
    import io

    import review_double

    monkeypatch.setattr(review_double, "sealed_root", lambda env: tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"arm": "../elsewhere", "plans": 40}'))
    with pytest.raises(speed_cases.CaseError, match="unknown mirror"):
        audit.child()


@pytest.mark.parametrize("lose", ["", "last_write", "other_row"])
def test_mirror_compares_the_reloaded_store_and_separates_load_from_updates(monkeypatch, tmp_path, lose):
    import json

    def key(path):
        return Path(path).name

    class Mirror:
        def __init__(self, root):
            self.root = root
            self.rows = {row["path"]: row for file in root.iterdir() for row in [json.loads(file.read_text())]}

        def put(self, path, plan):
            if lose == "last_write" and plan["title"] == "Updated 2":
                return
            self.rows[path]["plan"] = plan
            if lose == "other_row":
                for file in list(self.root.iterdir()):
                    file.unlink()
            (self.root / f"{key(path)}.json").write_text(json.dumps(self.rows[path]))

        def answer(self, *, version):
            assert version == "1"
            return {"plans": [{"path": path, "title": row["plan"]["title"]} for path, row in self.rows.items()]}

    module = SimpleNamespace(PlanStore=Mirror, plan_key=key, stored_plan=json.dumps)
    monkeypatch.setitem(sys.modules, "tldrack.plans", module)
    readings = iter([10, 12, 17])
    monkeypatch.setattr(audit, "rss", lambda: next(readings) * audit.MIB)
    if lose:
        with pytest.raises(speed_cases.CaseError, match="dropped a plan or lost"):
            audit.mirror_cost(tmp_path / "store", 2)
    else:
        result = audit.mirror_cost(tmp_path / "store", 2)
        changed = tmp_path / "store" / "plan-0.html.json"
        assert result["mirror_size"] == [changed.stat().st_size / audit.MIB], "the plan that changed, and not the one beside it"
        assert result["mirror_loaded"] == [2]
        assert result["mirror_rss"] == [7]
        assert len(result["mirror_cpu"]) == len(result["mirror_wall"]) == 3
