"""The turn beside its closing (open_work_data.py § the turn beside its closing): the closings file the export writes,
the session ledger read read-only, and `TurnSides.raw`, the one raw state every voter and training row is built from.
Every text here is invented."""

from __future__ import annotations

import json
import os
import sqlite3

import pytest

from laya_lab import open_work_data, question
from laya_lab.golden import SUITES, stored_states
from laya_lab.open_work_data import (
    TurnSides,
    export,
    judged_key,
    ledger_turns,
    ledger_wholes,
    raw_closing,
    raw_state,
    read_closings_file,
    read_opening,
    read_sides,
    stored_opening,
    text_key,
)
from laya_bridge import rows
from tldrack import open_work
from tldrack.ledger import fold, store
from tldrack.transcript import CLOSING_OPENING_MAX_CHARS, CLOSING_TEXT_MAX_CHARS, closing_of

from conftest import CHECKPOINT

#: A closing past the tail the bridge keeps, its verdict in its first line: what versions 2 to 4 never saw.
LONG = "Phase two is NOT done: the migration failed on the second table.\n\n" + "".join(
    f"Step {i}: checked the schema, the indexes and the rows that moved.\n" for i in range(80)
)
TAIL = closing_of(LONG).tail
SHORT = "All done: every test passes and the migration ran clean."


def say(message_id, text):
    return {"type": "assistant", "message": {"id": message_id, "content": [{"type": "text", "text": text}]}}


def prompt(text):
    return {"type": "user", "message": {"content": text}}


def test_the_long_closing_is_past_the_tail_and_its_verdict_is_only_in_its_opening():
    assert len(LONG) > CLOSING_TEXT_MAX_CHARS and "NOT done" not in TAIL and len(TAIL) == CLOSING_TEXT_MAX_CHARS


def test_only_a_closing_longer_than_its_tail_keeps_an_opening():
    assert stored_opening(closing_of("All done.")) is None
    assert stored_opening(closing_of(LONG)) == {"opening": LONG[:CLOSING_OPENING_MAX_CHARS], "chars": len(LONG)}


def test_a_raw_state_s_closing_is_rebuilt_from_its_kept_opening_and_nothing_else():
    kept = stored_opening(closing_of(LONG))
    assert raw_closing({"hand_off": TAIL, **kept}) == closing_of(LONG)
    assert raw_closing({"hand_off": TAIL}) == closing_of(TAIL), "no opening kept: the tail reads as the whole message"
    assert raw_closing({"hand_off": "All done.", **kept}) == closing_of("All done."), "a short text is whole already"
    for bad in (
        {"opening": "x" * (CLOSING_OPENING_MAX_CHARS + 1), "chars": len(LONG)},
        {"opening": kept["opening"], "chars": CLOSING_TEXT_MAX_CHARS},
        {"opening": kept["opening"], "chars": True},
        {"opening": "", "chars": len(LONG)},
        {"opening": 7, "chars": len(LONG)},
    ):
        assert read_opening(bad) is None and raw_closing({"hand_off": TAIL, **bad}) == closing_of(TAIL)


def test_the_served_version_reads_the_tail_and_v5_reads_the_true_opening():
    raw = {"hand_off": TAIL, "request": "Run the migration.", **stored_opening(closing_of(LONG))}
    assert raw_state(raw) == open_work.decide_state(TAIL), "v2 never reads the request nor the opening"
    v5 = raw_state(raw, 5)
    assert v5.startswith(open_work.REQUEST_LABEL + "Run the migration.") and "NOT done" in v5
    assert "NOT done" not in raw_state({**raw, "opening": None}, 5)
    assert SUITES["agent-open-work"].build_state_at(raw, 6) == open_work.decide_state(closing_of(LONG), raw["request"], version=6)


def test_export_writes_a_long_closing_s_opening_beside_its_tail_keyed_like_its_text(tmp_path, umask_022):
    out = tmp_path / "data" / "agent-open-work-unlabelled.jsonl"
    out.parent.mkdir()
    closings_out = out.with_name("agent-open-work-closings.jsonl")
    projects = tmp_path / "claude" / "projects" / "p"
    projects.mkdir(parents=True)
    entries = (prompt("migrate"), say("m1", LONG), prompt("and then?"), say("m2", SHORT))
    (projects / "s.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
    export(out, [tmp_path / "claude"], limit=5, closings_out=closings_out, also_keys=[judged_key(TAIL)])
    exported = {row["hand_off"]: row["key"] for row in map(json.loads, out.read_text().splitlines())}
    assert set(exported) == {TAIL, SHORT}, "the export's text is still the tail"
    found = read_closings_file(closings_out)
    assert found == {exported[TAIL]: stored_opening(closing_of(LONG)), judged_key(TAIL): stored_opening(closing_of(LONG))}
    assert os.stat(closings_out).st_mode & 0o777 == 0o600


# ── the session ledger ───────────────────────────────────────────────────────


def ledger_with(root, turns):
    """A session ledger holding one linked verdict per `(state_key, origin, opener, closing)`; returns its path."""
    conn = store.connect(root)
    conn.execute("INSERT INTO files (id, path, source, role, first_seen) VALUES (1, 'a.jsonl', 'codex', 'transcript', 0)")
    seq = 0
    for idx, (state_key, origin, opener, closing) in enumerate(turns):
        if origin is not None:
            conn.execute("INSERT INTO turns (file_id, idx, origin) VALUES (1, ?, ?)", (idx, origin))
        conn.execute("INSERT INTO messages (file_id, seq, role, turn_idx, text) VALUES (1, ?, 'human', ?, ?)", (seq, idx, opener))
        conn.execute(
            "INSERT INTO messages (file_id, seq, role, turn_idx, text) VALUES (1, ?, 'agent', ?, ?)", (seq + 1, idx, closing)
        )
        conn.execute(
            "INSERT INTO laya_links (decision_id, state_key, file_id, seq, method) VALUES (?, ?, 1, ?, 'id')",
            (f"d{idx}", state_key, seq + 1),
        )
        seq += 2
    conn.execute("INSERT INTO laya_links (decision_id, state_key, method) VALUES ('unlinked', 'f' * 16, 'none')")
    conn.commit()
    conn.close()
    return root / store.DB_NAME


def test_the_ledger_gives_each_linked_turn_its_request_and_its_opening_by_every_key(tmp_path):
    long_key, short_key, task_key, cut_key, unknown_key = (f"{c}" * 16 for c in "abcde")
    db = ledger_with(
        tmp_path,
        [
            (long_key, "human", "Run the\n\nmigration.", LONG),
            (short_key, "command", "/review the parser", "Reviewed: two nits."),
            (task_key, "task", "<task-notification>done</task-notification>", "The background run finished."),
            (cut_key, "human", "Paste it all.", "x" * 30_000 + fold.TRUNCATED),
            (unknown_key, None, "Who opened this?", "A turn with no turn row."),
        ],
    )
    before = (db.stat().st_mtime_ns, db.stat().st_size)
    found = ledger_turns(tmp_path)
    assert found.read and (db.stat().st_mtime_ns, db.stat().st_size) == before, "read-only: the ledger is never written"
    assert found.requests[long_key] == "Run the migration." == found.requests[text_key(TAIL)] == found.requests[judged_key(TAIL)]
    assert found.requests[short_key] == "/review the parser" and found.requests[task_key] is None
    assert cut_key not in found.requests and unknown_key not in found.requests
    assert found.openings == {key: stored_opening(closing_of(LONG)) for key in (long_key, text_key(TAIL), judged_key(TAIL))}


def test_a_closings_file_the_readers_refuse_stops_the_run_and_a_bad_row_is_dropped(tmp_path):
    path = tmp_path / "agent-open-work-closings.jsonl"
    path.symlink_to(tmp_path / "elsewhere.jsonl")
    with pytest.raises(SystemExit, match="refusing"):
        read_closings_file(path)
    path.unlink()
    good = {"key": "a" * 16, **stored_opening(closing_of(LONG))}
    path.write_text("\n".join(json.dumps(row) for row in (good, ["not", "a", "row"], {"key": "b" * 16})) + "\n")
    assert read_closings_file(path) == {"a" * 16: stored_opening(closing_of(LONG))}
    assert read_opening(["not", "a", "row"]) is None


def test_export_open_work_writes_the_closings_file_into_the_store(lab, tmp_path):
    projects = tmp_path / "claude" / "projects" / "p"
    projects.mkdir(parents=True)
    entries = (prompt("migrate"), say("m1", LONG))
    (projects / "s.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
    open_work_data.export_turn_ends(lab.base, [tmp_path / "claude"], limit=5)
    assert open_work_data.read_closings(lab.base) == {text_key(TAIL): stored_opening(closing_of(LONG))}
    assert read_sides(lab.base).raw(None, TAIL)["chars"] == len(LONG)


def test_a_voter_at_another_version_refuses_a_set_without_raw_rows():
    from laya_lab.compare import Voter, voter_states

    voter = Voter("v5", "laya", "x", None, 0.5, "code", restate=lambda raw: raw["hand_off"], question_version=5)
    assert voter_states(voter, ["a"], [{"hand_off": "b"}]) == ["b"]
    with pytest.raises(ValueError, match="question v5"):
        voter_states(voter, ["a"], None)


def test_an_unlinked_message_is_found_by_its_tail_and_never_displaces_a_linked_one(tmp_path):
    """A training record's texts mostly predate the rack's verdicts: the ledger still holds their messages."""
    older = LONG.replace("Phase two", "Phase one") + "One more step, on another day."
    ledger_with(tmp_path, [("a" * 16, "human", "Linked prompt.", LONG)])
    conn = sqlite3.connect(tmp_path / store.DB_NAME)
    for idx, (opener, closing) in enumerate((("Unlinked prompt.", older), ("A rerun.", LONG)), start=10):
        conn.execute("INSERT INTO turns (file_id, idx, origin) VALUES (1, ?, 'human')", (idx,))
        conn.execute(
            "INSERT INTO messages (file_id, seq, role, turn_idx, text) VALUES (1, ?, 'human', ?, ?)", (idx * 2, idx, opener)
        )
        conn.execute(
            "INSERT INTO messages (file_id, seq, role, turn_idx, text) VALUES (1, ?, 'agent', ?, ?)", (idx * 2 + 1, idx, closing)
        )
    conn.commit()
    conn.close()
    found = ledger_turns(tmp_path)
    older_key = text_key(closing_of(older).tail)
    assert found.requests[older_key] == "Unlinked prompt." and found.openings[older_key] == stored_opening(closing_of(older))
    assert found.requests[text_key(TAIL)] == "Linked prompt.", "the linked verdict's own turn wins"


def test_the_ledger_gives_a_wanted_turn_whole_and_never_one_its_index_cut(tmp_path):
    long_key, task_key, cut_key = (f"{c}" * 16 for c in "abc")
    asked = "Run the\n\nmigration, " + "and say which tables moved. " * 60
    db = ledger_with(
        tmp_path,
        [
            (long_key, "human", asked, LONG),
            (task_key, "task", "<task-notification>done</task-notification>", "The background run finished."),
            (cut_key, "human", "Paste it all.", "x" * 30_000 + fold.TRUNCATED),
            ("d" * 16, "human", "Nobody wants this one.", SHORT),
        ],
    )
    before = (db.stat().st_mtime_ns, db.stat().st_size)
    found = ledger_wholes({long_key, text_key(TAIL), task_key, cut_key, "e" * 16}, tmp_path)
    assert (db.stat().st_mtime_ns, db.stat().st_size) == before, "read-only: the ledger is never written"
    assert found == {
        long_key: (LONG, asked.strip()),
        text_key(TAIL): (LONG, asked.strip()),
        task_key: ("The background run finished.", None),
    }
    assert len(found[long_key][1]) > open_work_data.REQUEST_STORE_CHARS, "the request past the head the store keeps"
    assert ledger_wholes({long_key}, tmp_path / "none") == {}


def test_no_ledger_or_one_that_will_not_read_is_nothing(tmp_path):
    assert ledger_turns(tmp_path / "none") == ({}, {}, False)
    (tmp_path / store.DB_NAME).write_bytes(b"not a database")
    assert ledger_turns(tmp_path) == ({}, {}, False)


def test_the_lab_reads_the_bridge_s_ledger_directory_by_default(tmp_path, monkeypatch):
    ledger_with(tmp_path, [("a" * 16, "human", "Migrate it.", LONG)])
    monkeypatch.setenv(store.LEDGER_DIR_ENV, str(tmp_path))
    assert ledger_turns().requests["a" * 16] == "Migrate it."


# ── TurnSides ────────────────────────────────────────────────────────────────


def test_a_raw_state_finds_each_part_by_the_text_s_key_or_its_own_keys():
    sides = TurnSides(
        requests={judged_key(TAIL): "Migrate it."},
        facts={text_key(TAIL): {"ran_tests": True}},
        openings={text_key(TAIL): stored_opening(closing_of(LONG))},
    )
    assert sides.raw("0" * 16, TAIL) == {
        "hand_off": TAIL,
        "request": "Migrate it.",
        "facts": {"ran_tests": True},
        **stored_opening(closing_of(LONG)),
    }
    assert sides.raw(None, "Unknown text.") == {"hand_off": "Unknown text.", "request": None}
    assert sides.request(None, "Unknown text.") == (False, None)


def test_the_export_s_files_win_and_the_ledger_fills_what_they_lack(lab, monkeypatch, tmp_path):
    ledger_with(
        tmp_path,
        [("a" * 16, "human", "From the ledger.", "Codex answered."), ("b" * 16, "human", "Typed in the ledger.", "B.")],
    )
    monkeypatch.setenv(store.LEDGER_DIR_ENV, str(tmp_path))
    lab.write_jsonl(
        "data/agent-open-work-requests.jsonl",
        [{"key": "b" * 16, "request": None}, {"key": "c" * 16, "request": "From the export."}],
    )
    sides = read_sides(lab.base)
    assert sides.requests["a" * 16] == "From the ledger." and sides.requests["c" * 16] == "From the export."
    assert sides.requests["b" * 16] == "Typed in the ledger.", "a typed request wins over None, as in merge_requests"


def test_every_stored_state_of_a_turn_suite_is_built_from_the_turn_and_of_the_intent_suite_from_the_prompt(lab):
    lab.write_jsonl("data/agent-open-work-requests.jsonl", [{"key": text_key(TAIL), "request": "Migrate it."}])
    (state,) = stored_states(lab.base, SUITES["agent-open-work"], [(text_key(TAIL), TAIL)])
    assert state == open_work.decide_state(TAIL), "the served version reads the tail alone"
    assert stored_states(lab.base, SUITES["agent-turn-intent"], [(None, "Why\n\nnow?")]) == ["Why now?"]


def test_a_training_row_and_its_judged_key_are_the_served_state_of_the_turn():
    sides = TurnSides(requests={text_key(TAIL): "Migrate it."})
    (row,) = open_work_data.training_rows(
        [{"key": text_key(TAIL), "hand_off": TAIL}], [{"key": text_key(TAIL), "open": True}], sides=sides
    )
    assert row["state"] == open_work.decide_state(TAIL) and text_key(row["state"]) == judged_key(TAIL)
    assert open_work_data.held_out([text_key(TAIL)], {text_key(TAIL): TAIL}, sides) == {text_key(TAIL), judged_key(TAIL)}


# ── question v5: the rebuild ─────────────────────────────────────────────────


def served_record(lab, train, held):
    record = lambda texts: [  # noqa: E731
        {"key": text_key(text), "state": text, "questions": {}, "expected": {"q": "NOT" in text}} for text in texts
    ]
    lab.trained_on(train)
    lab.write_jsonl(f"checkpoints/{CHECKPOINT}.data/train.jsonl", record(train))
    lab.write_jsonl(f"checkpoints/{CHECKPOINT}.data/eval.jsonl", record(held))
    lab.unlabelled([*train, *held])


def test_a_v5_rebuild_reads_the_true_opening_counts_it_and_trains_at_its_window(lab, monkeypatch, capsys):
    train = [TAIL, *(f"Turn {i} is all done." for i in range(5))]
    held = ["Phase B is not started.", "Every check passes."]
    served_record(lab, train, held)
    lab.write_jsonl("data/agent-open-work-closings.jsonl", [{"key": text_key(TAIL), **stored_opening(closing_of(LONG))}])
    lab.write_jsonl("data/agent-open-work-requests.jsonl", [{"key": text_key(TAIL), "request": "Migrate it."}])

    built = question.rebuild_record(lab.base, 5)
    assert (built.stats["train_openings"], built.stats["train_requests"], built.stats["eval_openings"]) == (1, 1, 0)
    assert "NOT done" in built.train_rows[0]["state"] and built.train_rows[0]["state"] == raw_state(
        {"hand_off": TAIL, "request": "Migrate it.", **stored_opening(closing_of(LONG))}, 5
    )
    assert question.rebuild_record(lab.base, 3).stats["train_openings"] == 0, "v3 fits the tail: it reads no opening"

    monkeypatch.setattr(question, "overflow_line", lambda base, built, window: f"window {window}")
    assert question.run(lab.base, 6, epochs=1, device="cpu", dry_run=True) == 0
    out = capsys.readouterr().out
    assert "6 train (1 with a request, 1 with the closing's true opening) / 2 held-out (0 with a request" in out
    assert "tokens: window 1024" in out


def test_the_dry_run_says_when_it_cannot_count_tokens(lab, monkeypatch):
    def no_tokenizer(base, suite, *, window=None):
        raise LookupError("no snapshot on disk")

    monkeypatch.setattr("laya_lab.latency.open_meter", no_tokenizer)
    built = question.Rebuilt(CHECKPOINT, 5, [{"state": "a"}], [], {})
    assert question.overflow_line(lab.base, built, 512) == "not counted (LookupError)"
    monkeypatch.setattr("laya_lab.latency.open_meter", lambda base, suite, *, window=None: (lambda s: (9, len(s) - 1), {}))
    built = question.Rebuilt(CHECKPOINT, 5, [{"state": "a"}, {"state": "abc"}], [{"state": "ab"}], {})
    assert question.overflow_line(lab.base, built, 512) == "2 of 3 states overflow the 512-token window"


def test_a_question_challenger_trains_at_its_version_s_window(lab, monkeypatch):
    from laya_lab import train

    served_record(lab, [f"Turn {i} is all done." for i in range(60)], [f"Turn {i} is NOT done." for i in range(12)])
    planned = []
    monkeypatch.setattr(train, "fit", lambda base, plan: planned.append(plan) or {"after": {}})
    assert question.run(lab.base, 6, epochs=1, device="cpu") == 0
    assert planned[0].max_len == open_work.STATE_SPECS[6].max_len == 1024
    record = json.loads((planned[0].work / question.QUESTION_FILE).read_text())
    assert record["question_version"] == 6 and record["train_openings"] == 0


@pytest.mark.parametrize("version", sorted(open_work.STATE_SPECS))
def test_every_version_builds_from_a_raw_state_with_every_part(version):
    raw = {"hand_off": TAIL, "request": "Migrate it.", "facts": None, **stored_opening(closing_of(LONG))}
    assert len(raw_state(raw, version)) <= open_work.STATE_SPECS[version].state_chars


def test_the_ledger_read_refuses_nothing_when_its_tables_are_older(tmp_path):
    conn = sqlite3.connect(tmp_path / store.DB_NAME)
    conn.execute("CREATE TABLE files (id INTEGER)")
    conn.commit()
    conn.close()
    assert ledger_turns(tmp_path) == ({}, {}, False), "a ledger from before laya_links reads as none"
    assert rows.state_key("x") == text_key("x")


def test_a_verdict_is_placed_on_the_message_it_judged_whichever_copy_of_the_file_holds_it(tmp_path):
    """A resumed conversation is a second file with the first one's history: the same message, at the same time."""
    from laya_lab.open_work_data import ledger_places

    assert ledger_places(tmp_path) == {}, "no ledger"
    conn = store.connect(tmp_path)
    for file_id in (1, 2):
        conn.execute(
            "INSERT INTO files (id, path, source, role, first_seen) VALUES (?, ?, 'claude', 'transcript', 0)",
            (file_id, f"{file_id}.jsonl"),
        )
        for seq, at in ((file_id, 50.0), (file_id + 5, 60.0 + file_id)):
            conn.execute(
                "INSERT INTO messages (file_id, seq, role, ts, text) VALUES (?, ?, 'agent', ?, 'Done.')", (file_id, seq, at)
            )
            conn.execute(
                "INSERT INTO laya_links (decision_id, file_id, seq, thread, method) VALUES (?, ?, ?, 'first', 'id')",
                (f"{file_id}-{at:g}", file_id, seq),
            )
    conn.execute("INSERT INTO laya_links (decision_id, method) VALUES ('unlinked', 'none')")
    conn.commit()
    conn.close()
    found = ledger_places(tmp_path)
    assert found["1-50"] == found["2-50"] and len({found["1-50"], found["1-61"], found["2-62"]}) == 3 and "unlinked" not in found
    (tmp_path / store.DB_NAME).write_bytes(b"not a database" * 99)
    assert ledger_places(tmp_path) == {}, "one that does not read"
