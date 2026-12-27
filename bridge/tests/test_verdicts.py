"""The verdict kept across a bridge restart (verdicts.py). The whole path, Stop → file → restart →
row, is in test_open_work.py; this covers the file and the restore rule on their own."""

from __future__ import annotations

import json

from tldrack.codex_closing import CodexTurn
from tldrack.open_work import state_sha
from tldrack.verdicts import (
    SessionVerdictStore,
    clean_verdict,
    parse_verdict_file,
    restorable,
)

CONVERSATION = "0b6d6c1e-2f3a-4b5c-8d9e-0123456789ab"
STATE = "Phase C is not started."


def verdict(**over):
    return {
        "p": 0.9,
        "v": 2,
        "model": "tldrack-agent-open-work",
        "at": 0.7,
        "done_at": 0.4,
        "decision_id": "20261104T090002-000000000003",
        "model_id": "laya-local/x@y",
        "checkpoint": "tldrack-agent-open-work-20240101-1200",
        "state_sha": state_sha(STATE),
        "asked": False,
        "read": False,
        **over,
    }


def kept(**over):
    return {"verdict": verdict(**over), "transcript_path": "/x/s.jsonl", "agent_session_id": CONVERSATION}


def test_a_kept_verdict_round_trips_through_the_file(tmp_path):
    path = tmp_path / "verdicts.json"
    store = SessionVerdictStore(path)
    assert store.set("vc-1", verdict(), "/x/s.jsonl", CONVERSATION)
    assert SessionVerdictStore(path).get("vc-1") == kept()
    assert STATE not in path.read_text()  # a hash, never the closing text


def test_nothing_is_kept_without_a_conversation_or_with_a_bad_verdict(tmp_path):
    store = SessionVerdictStore(tmp_path / "verdicts.json")
    assert not store.set("vc-1", verdict(), "/x/s.jsonl", None)
    assert not store.set("vc-1", verdict(p=1.5), "/x/s.jsonl", CONVERSATION)
    assert not store.set("vc-1", verdict(state_sha="nope"), "/x/s.jsonl", CONVERSATION)
    assert store.get("vc-1") is None


def test_one_bad_entry_is_dropped_and_the_rest_load():
    text = json.dumps(
        {
            "version": 1,
            "sessions": {
                "vc-1": kept(),
                "vc-2": kept(checkpoint="../../etc"),
                "bad name!": kept(),
            },
        }
    )
    assert list(parse_verdict_file(text)) == ["vc-1"]


def test_the_answer_to_read_stamps_are_kept_and_an_old_verdict_reads_as_asking_nothing():
    """open_work.py § An answer to read: a read answer must not come back unread after a restart."""
    old = {key: value for key, value in verdict().items() if key not in ("asked", "read")}
    assert (clean_verdict(old)["asked"], clean_verdict(old)["read"]) == (False, False)
    assert clean_verdict(verdict(asked=True))["asked"] is True
    assert "ended_at" not in clean_verdict(old) and clean_verdict(verdict(ended_at=5.5))["ended_at"] == 5.5
    assert clean_verdict(verdict(ended_at="5")) is None and clean_verdict(verdict(ended_at=-1.0)) is None
    assert clean_verdict(verdict(asked="yes")) is None and clean_verdict(verdict(read=1)) is None


def test_laya_s_intent_answer_is_kept_and_a_bad_one_refuses_the_verdict():
    assert clean_verdict(verdict(asked_p=0.8))["asked_p"] == 0.8
    assert "asked_p" not in clean_verdict(verdict())
    for bad in (1.5, -0.1, True, "0.8"):
        assert clean_verdict(verdict(asked_p=bad)) is None


def test_mark_read_stamps_the_kept_copy_once_and_persists_it(tmp_path):
    path = tmp_path / "verdicts.json"
    store = SessionVerdictStore(path)
    assert not store.mark_read("vc-1"), "nothing kept"
    store.set("vc-1", verdict(asked=True), "/x/s.jsonl", CONVERSATION)
    assert store.mark_read("vc-1") and not store.mark_read("vc-1")
    assert SessionVerdictStore(path).get("vc-1")["verdict"]["read"] is True


def test_a_codex_turn_marker_cannot_be_dropped_or_substituted():
    marker = state_sha("first completion")
    assert clean_verdict(verdict(codex_turn_sha="bad")) is None
    saved = kept(codex_turn_sha=marker)
    assert restorable(saved, CONVERSATION, STATE) is None
    assert restorable(saved, CONVERSATION, STATE, codex=CodexTurn(turn_sha=state_sha("another completion"))) is None
    assert restorable(saved, CONVERSATION, STATE, codex=CodexTurn(turn_sha=marker)) == saved["verdict"]


def test_pre_fingerprint_codex_decisions_require_a_reply_that_predates_the_grade():
    from tldrack.ledger.claude_fold import iso_epoch

    def restore(stamp):
        turn = CodexTurn(completed_at=iso_epoch(stamp), earlier_reply=True)
        return restorable(kept(), CONVERSATION, STATE, codex=turn)

    assert restore("2026-11-04T09:00:01Z") == verdict()
    assert restore("2026-11-04T09:00:03Z") is None
    assert restore(None) is None


def test_an_operator_label_is_kept_and_a_malformed_one_refuses_the_whole_verdict():
    """A hand-edited label must never paint a row: the verdict goes with it (open_work.py § The operator's label)."""
    assert clean_verdict(verdict(operator={"open": True, "needs": "you"}))["operator"] == {"open": True, "needs": "you"}
    assert "operator" not in clean_verdict(verdict()), "an unlabelled verdict reads as before"
    assert clean_verdict(verdict(operator={"open": True, "needs": "read"})) is None
    assert clean_verdict(verdict(operator={"open": "yes"})) is None
    assert clean_verdict(verdict(operator="open")) is None


def test_label_follows_the_kept_decision_only_and_persists(tmp_path):
    path = tmp_path / "verdicts.json"
    store = SessionVerdictStore(path)
    store.set("vc-1", verdict(), "/x/s.jsonl", CONVERSATION)
    decision = verdict()["decision_id"]
    assert not store.label("vc-1", "20261104T090002-000000000099", {"open": False, "needs": None}), "another turn's"
    assert not store.label("vc-2", decision, {"open": False, "needs": None}), "nothing kept there"
    assert store.label("vc-1", decision, {"open": False, "needs": "read"})
    assert not store.label("vc-1", decision, {"open": False, "needs": "read"}), "nothing changed"
    assert SessionVerdictStore(path).get("vc-1")["verdict"]["operator"] == {"open": False, "needs": "read"}
    assert store.label("vc-1", decision, None)
    assert "operator" not in SessionVerdictStore(path).get("vc-1")["verdict"]


def test_an_old_verdict_from_before_the_done_band_still_parses():
    assert clean_verdict(verdict(done_at=None))["done_at"] is None


def test_restore_needs_the_same_conversation_and_the_same_text():
    assert restorable(kept(), CONVERSATION, STATE) == verdict()
    assert restorable(kept(), "9f9f9f9f-0000-4000-8000-000000000000", STATE) is None
    assert restorable(kept(), None, STATE) is None
    assert restorable(kept(), CONVERSATION, STATE + " Now it is.") is None
    assert restorable(kept(), CONVERSATION, None) is None
    assert restorable(None, CONVERSATION, STATE) is None


def test_rename_and_forget_follow_the_row(tmp_path):
    store = SessionVerdictStore(tmp_path / "verdicts.json")
    store.set("vc-1", verdict(), "/x/s.jsonl", CONVERSATION)
    assert store.rename("vc-1", "docs-voice")
    assert store.get("vc-1") is None and store.get("docs-voice") is not None
    assert store.forget("docs-voice") and store.get("docs-voice") is None
