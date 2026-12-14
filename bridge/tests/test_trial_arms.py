"""The runner trial's comparison: the arm log (`rack_script/trial_arms.py`), its fold into the ledger with
the cost store (`ledger/side_ledgers.py`), and the two arms side by side (`ledger/trial_arms.py`).

Every conversation below is invented, and every byte figure is counted by hand in its comment. The
ledger is a real ingest of real files: the arm log and the cost store are the bridge's own files."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from test_rack_calls import BASE, bash, codex_rows, entry, result, write
from tldrack.ledger import ingest as ingest_module
from tldrack.ledger.cli import ledger_group
from tldrack.ledger.ingest import Root, ingest
from tldrack.ledger.rack_calls import measure_claude
from tldrack.ledger.reader import read_trial_arms
from tldrack.ledger.side_ledgers import SESSION_COSTS_SOURCE, SideLedger, side_ledgers
from tldrack.ledger.store import connect
from tldrack.ledger.trial_arms import compare, render
from tldrack.rack_script.trial_arms import SIDE_LEDGER_SOURCE, TrialArmLog
from tldrack.session_costs import FORGET_SESSION_SECONDS, SessionCostStore


@pytest.fixture(autouse=True)
def settled_at_once(monkeypatch):
    """Fresh files are ingested at once: `test_ledger.py` § settled_at_once owns why."""
    monkeypatch.setattr(ingest_module, "SETTLE_SECONDS", 0)


class Clock:
    def __init__(self, at: float) -> None:
        self.at = at

    def __call__(self) -> float:
        return self.at


# ── the arm log ─────────────────────────────────────────────────────────────


def test_a_conversation_is_logged_once_per_arm_and_the_file_is_read_back(tmp_path: Path):
    path = tmp_path / "trial-arms.jsonl"
    log = TrialArmLog(path, clock=Clock(BASE))
    assert log.note("conv-alpha-1", "on", "rs-dev-a") is True
    assert log.note("conv-alpha-1", "on", "rs-dev-a-renamed") is False  # a rename is the same conversation
    assert log.note("conv-beta-22", "off", "rs-dev-b") is True
    # Seen in the other arm (it should not happen): logged, so the report can count it as crossed.
    assert log.note("conv-alpha-1", "off", "rs-dev-a") is True
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert lines[0] == {"at": BASE, "session_id": "conv-alpha-1", "arm": "on", "tmux": "rs-dev-a"}
    assert len(lines) == 3
    # A restarted bridge reads what it already wrote and adds nothing twice.
    again = TrialArmLog(path)
    assert again.note("conv-alpha-1", "on", "rs-dev-a") is False
    assert again.note("conv-beta-22", "off", None) is False


@pytest.mark.parametrize(
    "conversation, arm, session",
    [
        (None, "on", "rs-dev-a"),
        ("short", "on", "rs-dev-a"),  # not a conversation id's shape
        ("conv/../../x", "on", "rs-dev-a"),
        ("conv-alpha-1", "maybe", "rs-dev-a"),
        ("conv-alpha-1", None, "rs-dev-a"),
    ],
)
def test_the_log_takes_a_conversation_id_and_an_arm_word_and_nothing_else(tmp_path: Path, conversation, arm, session):
    path = tmp_path / "trial-arms.jsonl"
    assert TrialArmLog(path).note(conversation, arm, session) is False
    assert not path.exists()


def test_a_session_name_that_is_not_one_is_logged_as_none(tmp_path: Path):
    path = tmp_path / "trial-arms.jsonl"
    TrialArmLog(path).note("conv-alpha-1", "on", "not a name; rm -rf")
    assert json.loads(path.read_text())["tmux"] is None


def test_the_arm_log_is_one_of_the_ledgers_side_sources(tmp_path: Path, monkeypatch):
    path = tmp_path / "arms.jsonl"
    monkeypatch.setenv("TLDRACK_TRIAL_ARMS_PATH", str(path))
    assert SIDE_LEDGER_SOURCE not in {s.source for s in side_ledgers([], [])}  # absent until written
    TrialArmLog(path).note("conv-alpha-1", "on", "rs-dev-a")
    assert SideLedger(SIDE_LEDGER_SOURCE, path) in side_ledgers([], [])


# ── the ledger ──────────────────────────────────────────────────────────────

ON_LEAD = [
    entry("user", "n1", 200, '<rack-wake launch="lead"/> go', session="conv-on-lead"),  # 29 · turn 1
    entry("assistant", "n2", 201, [bash("r1", "tldrack lead status")], session="conv-on-lead"),  # 33
    entry("user", "n3", 202, [result("r1", "A" * 10)], session="conv-on-lead"),  # 10
    entry("assistant", "n4", 203, [bash("r2", "tldrack run fanout.mjs")], session="conv-on-lead"),  # 12+22+2 = 36
    entry("user", "n5", 204, [result("r2", "R" * 20)], session="conv-on-lead"),  # 20
    entry("user", "n6", 205, "next", session="conv-on-lead"),  # 4 · turn 2
    entry(
        "user", "n6m", 205, "<local-command-caveat>meta</local-command-caveat>", session="conv-on-lead", isMeta=True
    ),  # 22+4+23 = 49, no turn
    entry("assistant", "n7", 206, [{"type": "text", "text": "ok"}], session="conv-on-lead"),  # 2
]
#: 29+33+10+36+20+4+49+2
ON_LEAD_OBSERVED = 183
#: The resume: a new file and conversation id, the thread's history copied in (its entries still carry the
#: old conversation id), then one more turn.
ON_LEAD_RESUME = [
    *ON_LEAD,  # copied: counted once, in the first file
    entry("user", "n20", 300, "more", session="conv-on-lead-2"),  # 4 · turn 3
    entry("assistant", "n21", 301, [bash("r3", "tldrack lead status")], session="conv-on-lead-2"),  # 33
    entry("user", "n22", 302, [result("r3", "B" * 5)], session="conv-on-lead-2"),  # 5
]
OFF_WORK = [
    entry("user", "f1", 210, '<lead-message from="lead" run="R1" step="S1"/> brief', session="conv-off-work"),  # turn 1
    entry("assistant", "f2", 211, [bash("w1", "tldrack lead brief")], session="conv-off-work"),
    entry("user", "f3", 212, [result("w1", "W" * 40)], session="conv-off-work"),  # 40
]
OFF_PLAIN = [
    entry("user", "p1", 220, "hello there", session="conv-off-plain"),  # turn 1
    entry("assistant", "p2", 221, [bash("h1", "curl -s http://127.0.0.1:7682/snapshot")], session="conv-off-plain"),
    entry("user", "p3", 222, [result("h1", "P" * 7)], session="conv-off-plain"),  # 7
    entry("user", "p4", 223, [result("h9", "no call")], session="conv-off-plain"),  # a stray result: no turn
]
OFF_QUIET = [entry("user", "q1", 230, "just chat", session="conv-off-quiet")]
PRE_TRIAL = [entry("user", "o1", 0, "before the trial", session="conv-pre-trial")]
UNASSIGNED = [entry("user", "x1", 500, "after, never answered", session="conv-unassigned")]
CROSSED = [entry("user", "c1", 240, "both arms", session="conv-crossed")]


def make_trial_ledger(tmp_path: Path) -> tuple[Path, Path, Path]:
    """(ledger, arm log, cost store). The first arm is logged at BASE+100, after PRE_TRIAL started."""
    claude = tmp_path / ".claude"
    project = claude / "projects" / "-repo"
    for name, rows in (
        ("conv-on-lead", ON_LEAD),
        ("conv-on-lead-2", ON_LEAD_RESUME),
        ("conv-off-work", OFF_WORK),
        ("conv-off-plain", OFF_PLAIN),
        ("conv-off-quiet", OFF_QUIET),
        ("conv-pre-trial", PRE_TRIAL),
        ("conv-unassigned", UNASSIGNED),
        ("conv-crossed", CROSSED),
    ):
        write(project / f"{name}.jsonl", rows)

    arms_path = tmp_path / "state" / "trial-arms.jsonl"
    clock = Clock(BASE + 100)
    arms = TrialArmLog(arms_path, clock=clock)
    for conversation, arm, session in (
        ("conv-on-lead", "on", "rs-dev-a"),
        ("conv-on-lead-2", "on", "rs-dev-a"),
        ("conv-off-work", "off", "rs-dev-b"),
        ("conv-off-plain", "off", "rs-dev-c"),
        ("conv-off-quiet", "off", "rs-dev-d"),
        ("conv-crossed", "on", "rs-dev-e"),
        ("conv-crossed", "off", "rs-dev-e"),
        ("conv-not-yet", "on", "rs-dev-f"),  # logged, never ingested
    ):
        assert arms.note(conversation, arm, session)
        clock.at += 1

    costs_path = tmp_path / "state" / "session-costs.json"
    costs = SessionCostStore(costs_path, clock=Clock(BASE + 400))
    costs.record("conv-on-lead", 1.5, "rs-dev-a")
    costs.record("conv-on-lead-2", 0.5, "rs-dev-a")
    costs.record("conv-off-plain", 2.0, "rs-dev-c")
    costs.rename("rs-dev-c", "rs-dev-c2")  # a rename: the conversation id is still the key
    costs.record("conv-pre-trial", 9.0, "rs-old")  # an old row: a cost, and no arm
    # conv-off-work never reported a cost.

    ledger = tmp_path / "agent-ledger"
    roots = [Root("claude", "claude", claude, ("projects",))]
    totals = ingest(ledger, roots=roots, side=[SideLedger(SIDE_LEDGER_SOURCE, arms_path)], costs=costs_path)
    assert totals["errors"] == 0 and totals["cost_rows"] == 4
    return ledger, arms_path, costs_path


def report(ledger: Path, **kwargs) -> dict:
    conn = connect(ledger, readonly=True)
    try:
        return compare(conn, **kwargs)
    finally:
        conn.close()


def test_codex_runner_conversations_include_their_turns(tmp_path: Path):
    root = tmp_path / ".codex"
    rows = codex_rows("plain question")
    rows[0]["payload"]["id"] = "conv-codex"
    write(root / "sessions" / "2026" / "11" / "01" / "rollout-conv-codex.jsonl", rows)
    ledger = tmp_path / "ledger"
    arms = tmp_path / "arms.jsonl"
    assert TrialArmLog(arms).note("conv-codex", "on", "rs-dev-c")
    ingest(ledger, roots=[Root("codex", "codex", root, ("sessions",))], side=[SideLedger(SIDE_LEDGER_SOURCE, arms)])
    on = report(ledger)["arms"]["on"]
    assert on["conversations"] == on["turns"] == 1


def test_the_two_arms_on_the_baselines_rules_with_every_conversation_accounted_for(tmp_path: Path):
    ledger, _, _ = make_trial_ledger(tmp_path)
    got = report(ledger)
    on, off = got["arms"]["on"], got["arms"]["off"]

    # ON: the LEAD thread is ONE conversation across its two conversation ids.
    assert on["conversations"] == 1 and on["by_cohort"] == {"lead": 1, "worker": 0, "plain": 0}
    assert on["files_by_origin"] == {"source": 2}
    # 183, plus the resume's new 4 + 33 + 5 (its copied entries counted once)
    assert on["rack"]["observed_bytes"] == ON_LEAD_OBSERVED + 42
    assert (on["rack"]["calls"], on["rack"]["matched"], on["rack"]["unmatched"]) == (3, 3, 0)
    assert on["rack"]["rack_bytes"] == {"lower": 35, "estimate": 35, "upper": 35}  # 10 + 20 + 5
    assert on["rack"]["share"]["estimate"] == pytest.approx(35 / 225)
    assert on["turns"] == 3  # "go", "next", "more": the meta line and the copies open none
    assert on["cost"] == {"costed": 1, "missing": 0, "partial": 0, "usd": 2.0}  # 1.5 + 0.5, both ids
    assert on["runner"] == {"conversations": 1, "calls": 1}
    assert on["per_conversation"] == {"rack_calls": 3.0, "rack_bytes": 35.0, "turns": 3.0, "usd": 2.0}
    # Logged, never read: the ledger has not met it, and it is counted as such, not as zero.
    assert (on["ids_not_in_ledger"], on["ids_outside_window"]) == (1, 0)

    # OFF: the worker and the plain session with a rack call; the quiet one is outside the sample.
    assert off["conversations"] == 2 and off["by_cohort"] == {"lead": 0, "worker": 1, "plain": 1}
    assert off["outside_sample"] == 1
    assert off["rack"]["rack_bytes"]["estimate"] == 47  # 40 + 7
    assert off["turns"] == 2
    # The worker never reported a cost: missing, and out of the total and the mean.
    assert off["cost"] == {"costed": 1, "missing": 1, "partial": 0, "usd": 2.0}
    assert off["per_conversation"]["usd"] == 2.0 and off["per_conversation"]["rack_calls"] == 1.0
    assert off["runner"] == {"conversations": 0, "calls": 0}

    # Neither arm: the pre-trial row, the unanswered one, the crossed one.
    assert (got["pre_trial"], got["unassigned"], got["crossed"]) == (1, 1, 1)
    assert got["trial_start"] == BASE + 100 and got["logged_conversations"] == 7
    assert got["reconcile"] == {"conversations": 7, "accounted": 7, "ok": True}


def test_the_all_sample_keeps_the_quiet_conversation(tmp_path: Path):
    ledger, _, _ = make_trial_ledger(tmp_path)
    off = report(ledger, sample="all")["arms"]["off"]
    assert (off["conversations"], off["outside_sample"]) == (3, 0)
    assert off["cost"]["missing"] == 2 and off["turns"] == 3
    with pytest.raises(ValueError):
        report(ledger, sample="best")


def test_a_resume_without_a_cost_of_its_own_is_partial_and_out_of_the_total(tmp_path: Path):
    ledger, _, costs_path = make_trial_ledger(tmp_path)
    conn = connect(ledger)
    conn.execute("DELETE FROM bridge_rows WHERE source = ? AND row_key = 'conv-on-lead-2'", (SESSION_COSTS_SOURCE,))
    conn.commit()
    conn.close()
    on = report(ledger)["arms"]["on"]
    assert on["cost"] == {"costed": 0, "missing": 0, "partial": 1, "usd": 0}
    assert on["per_conversation"]["usd"] is None


def test_the_cost_rows_follow_the_store_and_outlive_it(tmp_path: Path):
    ledger, arms_path, costs_path = make_trial_ledger(tmp_path)
    roots = [Root("claude", "claude", tmp_path / ".claude", ("projects",))]
    side = [SideLedger(SIDE_LEDGER_SOURCE, arms_path)]
    # Nothing moved: nothing rewritten.
    assert ingest(ledger, roots=roots, side=side, costs=costs_path)["cost_rows"] == 0
    # The worker reports at last, and the plain session spends more: one new row, one updated in place.
    later = SessionCostStore(costs_path, clock=Clock(BASE + 900))
    later.record("conv-off-work", 0.25, "rs-dev-b")
    later.record("conv-off-plain", 3.0, "rs-dev-c2")
    assert ingest(ledger, roots=roots, side=side, costs=costs_path)["cost_rows"] == 2
    off = report(ledger)["arms"]["off"]
    assert off["cost"] == {"costed": 2, "missing": 0, "partial": 0, "usd": 3.25}
    # The store forgets them; the ledger keeps the last total it held.
    gone = SessionCostStore(costs_path, clock=Clock(BASE + 900 + FORGET_SESSION_SECONDS + 1))
    gone.record("conv-unrelated-1", 0.1, None)
    assert "conv-off-plain" not in gone.conversations()
    ingest(ledger, roots=roots, side=side, costs=costs_path)
    assert report(ledger)["arms"]["off"]["cost"]["usd"] == 3.25
    conn = connect(ledger, readonly=True)
    try:
        (count,) = conn.execute(
            "SELECT COUNT(*) FROM bridge_rows WHERE source = ? AND row_key = 'conv-off-plain'", (SESSION_COSTS_SOURCE,)
        ).fetchone()
    finally:
        conn.close()
    assert count == 1


def test_a_window_that_leaves_an_arm_conversation_out_says_so(tmp_path: Path):
    ledger, _, _ = make_trial_ledger(tmp_path)
    # A window that ends before the trial started: only the pre-trial row is in it.
    got = report(ledger, days=1, until=BASE + 50)
    assert got["pre_trial"] == 1 and got["arms"]["on"]["conversations"] == 0
    # Ids, not conversations: the LEAD thread's two files are two logged ids.
    assert got["arms"]["on"]["ids_outside_window"] == 2 and got["arms"]["on"]["ids_not_in_ledger"] == 1
    assert got["arms"]["off"]["ids_outside_window"] == 3
    assert got["reconcile"]["ok"]


def test_no_arm_logged_yet_is_said_plainly(tmp_path: Path):
    claude = tmp_path / ".claude"
    write(claude / "projects" / "-repo" / "conv-pre-trial.jsonl", PRE_TRIAL)
    ledger = tmp_path / "agent-ledger"
    ingest(ledger, roots=[Root("claude", "claude", claude, ("projects",))], side=[], costs=tmp_path / "none.json")
    got = report(ledger)
    assert got["trial_start"] is None and got["pre_trial"] == 1
    assert "none yet" in "\n".join(render(got))


def test_the_turn_count_is_the_folds(tmp_path: Path):
    """`claude_fold.opens_turn` restates the fold's user-entry rules: the two must count the same turns."""
    ledger, _, _ = make_trial_ledger(tmp_path)
    conn = connect(ledger, readonly=True)
    try:
        folded = dict(conn.execute("SELECT session_id, turns FROM sessions").fetchall())
    finally:
        conn.close()
    for name, rows in (("conv-on-lead", ON_LEAD), ("conv-off-work", OFF_WORK), ("conv-off-plain", OFF_PLAIN)):
        measured = measure_claude([json.dumps(r).encode() for r in rows]).turns
        assert measured == folded[name], name


def test_the_report_holds_counts_never_text_or_ids(tmp_path: Path):
    ledger, _, _ = make_trial_ledger(tmp_path)
    got = report(ledger)
    text = "\n".join(render(got)) + json.dumps(got)
    for private in ("conv-", "hello there", "rs-dev", "fanout", "/repo", "lead status"):
        assert private not in text
    assert "UNMATCHED 0" in text and "MISSING 1" in text and "reconcile" in text


def test_the_cli_prints_the_comparison(tmp_path: Path, monkeypatch):
    ledger, _, _ = make_trial_ledger(tmp_path)
    monkeypatch.setenv("TLDRACK_LEDGER_DIR", str(ledger))
    out = CliRunner().invoke(ledger_group, ["trial-arms"])
    assert out.exit_code == 0, out.output
    assert "ARM ON · 1 conversations" in out.output and "ARM OFF · 2 conversations" in out.output
    as_json = CliRunner().invoke(ledger_group, ["trial-arms", "--sample", "all", "--json"])
    assert json.loads(as_json.output)["arms"]["off"]["conversations"] == 3


def test_the_route_reads_once_per_ingest_and_refuses_what_is_not_a_sample(tmp_path: Path, monkeypatch):
    ledger, _, _ = make_trial_ledger(tmp_path)
    calls: list[str] = []
    import tldrack.ledger.trial_arms as trial_module

    real = trial_module.compare

    def counting(conn, **kwargs):
        calls.append(kwargs["sample"])
        return real(conn, **kwargs)

    monkeypatch.setattr(trial_module, "compare", counting)
    status, body = read_trial_arms(ledger, {})
    assert status == 200 and body["sample"] == "phase2" and body["arms"]["on"]["conversations"] == 1
    assert read_trial_arms(ledger, {})[0] == 200 and calls == ["phase2"]  # the same ingest: answered from memory
    assert read_trial_arms(ledger, {"sample": ["all"]})[1]["arms"]["off"]["conversations"] == 3
    assert read_trial_arms(ledger, {"sample": ["best"]})[0] == 400
    for days in ("0", "x", "366"):
        assert read_trial_arms(ledger, {"days": [days]})[0] == 400
    assert read_trial_arms(None, {})[0] == 503
    assert read_trial_arms(tmp_path / "no-ledger", {})[0] == 503
