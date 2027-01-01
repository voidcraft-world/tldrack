"""One finished run as a packet (`tldrack/lessons/evidence.py`), read from an invented store at the current schema."""

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from tldrack import plan_ask, plan_doc, rack_db
from tldrack.findings import compact_json, utf8_bytes
from tldrack.lead import brief
from tldrack.lessons import evidence, wire
from tldrack.pane_typist import MESSAGE_KIND
from tldrack.permission_ledger import REDACTED
from tldrack.review_evidence import CUT_MARK

RUN, OTHER = "R0102-ab12", "R0102-cd34"
REPOSITORY = "sample-app-0a1b2c3d"
T0 = 1_900_000_000.0
#: Built here, so that this file holds nothing shaped like a token.
TOKEN = "gh" + "p_" + "a1B2c3D4" * 4
KNOWN = {"id": "L-00000001", "cue": "a list is long", "lesson": "Page it."}
RULES = "Never touch the live store."


class Store:
    """An invented rack: its file, its run folders, and one row at a time."""

    def __init__(self, root: Path) -> None:
        self.path, self.runs = root / "rack.sqlite", root / "runs"
        self.db = rack_db.RackDb(self.path)
        self.run()

    def add(self, table, **row):
        with self.db.write() as conn:
            marks = ",".join("?" * len(row))
            return conn.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({marks})", tuple(row.values())).lastrowid

    def change(self, sql, *args):
        with self.db.write() as conn:
            conn.execute(sql, args)

    def run(self, run_id=RUN, **more):
        row = {"title": "A run", "lead_identity": "i", "lead_session": "lead", "parallel_max": 3, "spawn_cap": 9}
        row |= {"state": "ended", "created_at": T0, "ended_at": T0 + 9000, "repo": REPOSITORY}
        self.add("lead_runs", id=run_id, **(row | more))

    def step(self, step_id, text="Do it.", *, run=RUN, at=T0 + 10, session=None, **more):
        session = session or f"wt-{step_id}"
        row = {"title": f"Step {step_id}", "kind": "change", "lane": "claude", "after": "[]", "state": "closed"}
        self.add(
            "lead_steps",
            run_id=run,
            step_id=step_id,
            ord=int(step_id[1:]),
            brief=text,
            worker_session=session,
            **(row | more),
        )
        self.event("spawned", step_id, at, run=run, session=session)

    def event(self, kind, step, at, *, run=RUN, **detail):
        self.add("lead_events", run_id=run, at=at, kind=kind, step_id=step, detail=json.dumps(detail), wakes=0)

    def question(self, qid, step, at, **more):
        row = {"text": "Which one?", "blocking": 1, "state": "open"}
        self.add("worker_questions", id=qid, run_id=RUN, step_id=step, opened_at=at, **(row | more))

    def line(self, step, text, at, *, delivered=True, dropped=None, session=None, source=None, run=RUN):
        """A tell as the typist queued it, with no receipt."""
        typed = brief.tell_line({"id": run, "lead_session": "lead"}, step, text, source)
        return self.queued(session or f"wt-{step}", typed, at, at + 5 if delivered else None, dropped)

    def queued(self, session, typed, at, delivered_at=None, dropped=None):
        row = {"session": session, "kind": "tell", "text": typed, "queued_at": at}
        return self.add("typed_queue", **row, delivered_at=delivered_at, dropped=dropped)

    def receipt(self, item, step, at, outcome="delivered", **more):
        self.add("lead_tells", id=item, run_id=RUN, step_id=step, at=at, outcome=outcome, **more)

    def tell(self, step, text, at, **more):
        item = self.line(step, text, at, source=more.get("source"))
        self.receipt(item, step, at, **more)
        return f"T-{item}"

    def long_tell(self, step, text, at, **more):
        """A tell the rack kept as a file. Its id and the file."""
        data = text.encode()
        path = plan_ask.keep_exact(self.runs / RUN / "tells", data, "it")
        note = {"path": "/elsewhere/" + path.name, "sha256": hashlib.sha256(data).hexdigest(), "chars": len(text)}
        line = brief.note_line({"id": RUN}, step, note | {"lines": 2, "gist": "It begins"}, None)
        assert brief.note_of(line)
        item = self.queued(f"wt-{step}", line, at, at + 5)
        self.receipt(item, step, at, **more)
        return f"T-{item}", path

    def report(self, step, text, at):
        path = self.runs / RUN / "reports" / f"{step}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        digest = hashlib.sha256(text.encode()).hexdigest()
        self.change("UPDATE lead_steps SET report_path = ?, report_sha256 = ? WHERE step_id = ?", str(path), digest, step)
        self.event("ready", step, at, report=path.name)
        return path

    def packet(self, run_id=RUN, known=()):
        with evidence.open_snapshot(self.path) as conn:
            packet = evidence.collect_run(conn, self.runs, run_id, known)
        assert wire.check_packet(packet) == packet
        return packet


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


def texts(packet, kind, step=...):
    return [item["text"] for item in packet["evidence"] if item["kind"] == kind and step in (..., item["step"])]


def omitted(packet):
    return [(left["kind"], left["step"], left["reason"]) for left in packet["omissions"]]


def refused(store, run_id=RUN):
    with pytest.raises(evidence.NoPacket) as no:
        store.packet(run_id)
    assert no.value.reason in evidence.NO_PACKET_REASONS
    return no.value.reason


def full_run(store):
    """A run with every kind of row."""
    store.step("S1", "Build the list.", at=T0 + 10)
    store.step("S2", "Look into the cache.", at=T0 + 20, kind="report")
    store.question("Q-1", "S1", T0 + 100, state="resolved", resolution="Page it, 50 a page.")
    store.tell("S1", "Page it, 50 a page.", T0 + 110, question="Q-1", question_settled=1)
    store.question("Q-2", "S1", T0 + 120, blocking=0, assumption="keep it", state="escalated", decision_key="D-1")
    decision = {"key": "D-1", "source": "lead", "run_id": RUN, "title": "Keep the old route?", "detail": "Two clients use it."}
    decision |= {"options": '["Keep", "Drop"]', "opened_at": T0 + 130, "blocking": 0, "assumption": "keep it", "fingerprint": "f"}
    store.add("decisions", **decision, state="answered", answer="Drop", contradicts=1, answered_at=T0 + 140)
    store.add("decision_steps", decision_key="D-1", run_id=RUN, step_id="S1")
    store.event("answered", None, T0 + 140, decision="D-1", answer="Drop", reopened=["S1"])
    store.tell("S1", "Drop the old route.", T0 + 150, source="D-1")
    store.event("told", "S1", T0 + 150, tell="T-2")
    store.event("pr", "S1", T0 + 200, pr="https://example.com/pull/1")
    store.event("ci", "S1", T0 + 210, ci="failing")
    store.event("merged", "S1", T0 + 300, pr="https://example.com/pull/1")
    store.report("S2", "# The cache\n\nIt is never read.", T0 + 400)
    store.change("UPDATE lead_runs SET report = 'Both steps landed.'")


# ── A whole run ──────────────────────────────────────────────────────────────


def test_a_run_with_every_kind_of_row(store):
    full_run(store)
    packet = store.packet(known=[KNOWN])
    assert (packet["run"], packet["repository"], packet["known"]) == (RUN, REPOSITORY, [KNOWN])
    assert packet["steps"][1] == {"id": "S2", "title": "Step S2", "kind": "report", "state": "closed"}
    assert [item["id"] for item in packet["evidence"]] == [f"e{n}" for n in range(1, len(packet["evidence"]) + 1)]
    assert [item["at"] for item in packet["evidence"]] == sorted(item["at"] for item in packet["evidence"])
    assert {item["kind"] for item in packet["evidence"]} == set(wire.LESSON_EVIDENCE_KINDS) - {"finding"}
    assert texts(packet, "brief") == ["Build the list.", "Look into the cache."]
    assert texts(packet, "question", "S1") == [
        "Q-1, blocking\nWhich one?",
        "Q-2, meanwhile: keep it, passed to the operator as D-1\nWhich one?",
    ]
    assert texts(packet, "answer") == ["Q-1, answered in T-1\nPage it, 50 a page."]
    assert texts(packet, "tell") == ["T-2, citing D-1\nDrop the old route."]
    assert texts(packet, "decision", "S1") == [
        "D-1, not blocking, answered\nSteps: S1\nKeep the old route?\nTwo clients use it.\nOptions: Keep | Drop\n"
        "Assumed meanwhile: keep it\nAnswer: Drop\nThe answer contradicts what was assumed."
    ]
    assert texts(packet, "ci") == ['ci {"ci": "failing"}']
    assert [text.split()[0] for text in texts(packet, "pr")] == ["pr", "merged"]
    assert "reopened by D-1" in texts(packet, "event", "S1")
    assert not [text for text in texts(packet, "event") if text.startswith(("told", "answered"))]
    assert texts(packet, "report") == ["# The cache\n\nIt is never read.", "The lead's closing report\nBoth steps landed."]
    assert packet["omissions"] == []


def test_the_store_is_not_written_and_the_same_run_gives_the_same_packet(store):
    full_run(store)
    held = sqlite3.connect(store.path)  # a bridge is running: the last write may still be in the WAL
    held.execute("SELECT count(*) FROM lead_runs").fetchone()
    store.change("PRAGMA user_version = 99")  # a newer rack's

    def on_disk():
        return [Path(f"{store.path}{end}").read_bytes() for end in ("", "-wal")]

    before = on_disk()
    first, second = store.packet(), store.packet()
    assert compact_json(first) == compact_json(second)
    assert on_disk() == before
    assert held.execute("PRAGMA user_version").fetchone()[0] == 99
    held.close()


def test_a_snapshot_is_a_private_copy_at_the_current_schema(tmp_path):
    old = tmp_path / "old.sqlite"
    with sqlite3.connect(old) as conn:
        conn.executescript(rack_db.MIGRATIONS[0] + "PRAGMA user_version = 1;")
    conn.close()
    before = old.read_bytes()
    with evidence.open_snapshot(old) as copy:
        assert copy.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
        assert copy.execute("SELECT count(*) FROM lead_tells").fetchone()[0] == 0
        file = Path(copy.execute("PRAGMA database_list").fetchone()["file"])
        assert (file.stat().st_mode & 0o777, file.parent.stat().st_mode & 0o777) == (0o600, 0o700)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            copy.execute("DELETE FROM lead_runs")
    assert not file.parent.exists()
    assert old.read_bytes() == before


def test_a_store_that_is_not_there_is_not_made(tmp_path):
    with pytest.raises(sqlite3.OperationalError), evidence.open_snapshot(tmp_path / "none.sqlite"):
        pass
    assert not list(tmp_path.iterdir())


def test_a_run_that_has_no_packet_says_why(store):
    assert refused(store, "R0102-ffff") == "no_run"
    assert refused(store) == "no_steps"
    store.run(OTHER, state="open", ended_at=None)
    assert refused(store, OTHER) == "not_ended"
    store.change("UPDATE lead_runs SET repo = NULL")
    assert refused(store) == "no_repository"


# ── What is taken out ────────────────────────────────────────────────────────


def test_a_secret_and_the_home_folder_never_reach_the_packet(store, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "ana"))
    store.step("S1", f"Read {tmp_path}/ana/app/x.py, not {tmp_path}/anabel/x.py", title=f"In {tmp_path}/ana\u2028now \x85")
    store.tell("S1", f"Use {TOKEN} to log in.", T0 + 100)
    packet = store.packet()
    assert TOKEN not in compact_json(packet)
    assert texts(packet, "tell") == [f"T-1\nUse {REDACTED} to log in."]
    assert omitted(packet) == [("tell", "S1", "secret")]
    assert texts(packet, "brief") == [f"Read ~/app/x.py, not {tmp_path}/anabel/x.py"]
    assert packet["steps"][0]["title"] == "In ~ now"


# ── Tells and files ──────────────────────────────────────────────────────────


def test_a_long_tell_is_read_from_the_runs_own_folder(store):
    store.step("S1")
    tell, path = store.long_tell("S1", "First.\n\nSecond.", T0 + 100)
    assert texts(store.packet(), "tell") == [f"{tell}\nFirst.\n\nSecond."]
    path.write_text("Something else.")
    assert omitted(store.packet()) == [("tell", "S1", "missing")]
    path.unlink()
    packet = store.packet()
    assert (texts(packet, "tell"), omitted(packet)) == ([], [("tell", "S1", "missing")])
    target = path.with_name("target")
    target.write_text("First.\n\nSecond.")
    path.symlink_to(target)
    assert omitted(store.packet()) == [("tell", "S1", "unreadable")]


def test_an_answer_whose_file_is_gone_is_what_its_question_kept(store):
    store.step("S1")
    for n, text in enumerate(("Short.\nTwo lines.", "x" * 2000)):
        qid = f"Q-{n}"
        store.question(qid, "S1", T0 + 100 + n, state="resolved", resolution=text[:1000])
        _, path = store.long_tell("S1", text, T0 + 110 + n, question=qid, question_settled=1)
        path.unlink()
    packet = store.packet()
    assert texts(packet, "answer") == ["Q-0, answered\nShort.\nTwo lines.", f"Q-1, answered\n{'x' * 1000}"]
    assert omitted(packet) == [("answer", "S1", "truncated")]


def test_a_tell_that_never_arrived_says_so(store):
    store.step("S1")
    refused_id = store.queued("", "Not sent.", T0 + 50, dropped="no live worker")
    store.receipt(refused_id, "S9", T0 + 50, "refused", reason="no live worker")
    dropped = store.line("S1", "Too late.", T0 + 60, delivered=False, dropped="superseded")
    store.receipt(dropped, "S1", T0 + 60, "queued")
    packet = store.packet()
    assert texts(packet, "tell", None) == ["T-1, never delivered: no live worker\nNot sent."]
    assert texts(packet, "tell", "S1") == ["T-2, never delivered: superseded\nToo late."]


def test_a_tell_with_no_receipt_belongs_to_the_step_that_had_its_session_then(store):
    store.run(OTHER)
    store.step("S1", at=T0 + 10, session="wt-a")
    store.step("S1", run=OTHER, at=T0 + 500, session="wt-a")
    store.line("S1", "Before the spawn.", T0 + 5, session="wt-a")
    store.line("S1", "Ours.", T0 + 100, session="wt-a")
    store.line("S1", "Marked for the other run.", T0 + 110, session="wt-a", run=OTHER)
    store.line("S1", "Theirs.", T0 + 600, session="wt-a", run=OTHER)
    store.line("S1", "Not a session of a step.", T0 + 100, session="wt-b")
    assert texts(store.packet(), "tell") == ["T-2\nOurs."]
    assert texts(store.packet(OTHER), "tell") == ["T-4\nTheirs."]


def test_a_message_from_another_session_is_no_evidence_of_a_run(store):
    store.step("S1", session="wt-a")
    store.add(
        "typed_queue",
        session="wt-a",
        kind=MESSAGE_KIND,
        text='<session-message from="rs-dev-b" id="5f2c"/> walrus',
        queued_at=T0 + 100,
        delivered_at=T0 + 101,
    )
    store.line("S1", "Ours.", T0 + 110, session="wt-a")
    packet = store.packet()
    assert texts(packet, "tell") == ["T-2\nOurs."] and "walrus" not in json.dumps(packet)


def test_a_step_with_no_recorded_spawn_has_its_sessions_tells(store):
    store.step("S1")
    store.change("DELETE FROM lead_events")
    store.line("S1", "Hello.", T0 + 100)
    store.line("S1", "After the run.", T0 + 9999)
    assert texts(store.packet(), "tell") == ["T-1\nHello."]


def test_a_saved_report_counts_only_while_it_is_the_recorded_one(store):
    store.step("S1", kind="report")
    path = store.report("S1", "Found it.", T0 + 100)
    path.write_text("Changed later.")
    packet = store.packet()
    assert (texts(packet, "report"), omitted(packet)) == ([], [("report", "S1", "missing")])


# ── The size ─────────────────────────────────────────────────────────────────


def planned(size, rules=RULES):
    """A brief as a plan step's: `size` characters of its own (no hex digit: a long run of those reads as a key), then the plan's rules."""
    plan = plan_doc.empty_plan("A plan") | {"rules": rules, "phases": [{"id": "1", "title": "All"}]}
    step = {"id": "1.1", "phase": "1", "title": "A step", "model": plan["models"][0]["id"], "after": [], "state": "todo"}
    return plan_doc.brief_text(plan | {"steps": [step | {"change": "z" * size}]}, "1.1", "/p.html", led=True)


def cut_of(packet, kind):
    return [(left["step"], left["reason"]) for left in packet["omissions"] if left["kind"] == kind]


def test_a_brief_without_its_rules_keeps_its_first_and_last_words():
    brief_text = planned(10)
    shorter = plan_doc.without_rules(brief_text, CUT_MARK)
    assert RULES in brief_text and RULES not in shorter
    assert shorter.startswith("# Step 1.1") and "z" * 10 + CUT_MARK in shorter
    assert shorter.endswith(plan_doc.WHEN_DONE + brief_text.split(plan_doc.WHEN_DONE)[1])
    assert plan_doc.without_rules(shorter, "") == shorter
    assert plan_doc.without_rules(f"Do it.\n\n{plan_doc.RULES_HEADING}\nNever.", "") == "Do it."


def test_a_packet_at_the_limit_is_whole(store):
    store.step("S1", "x")
    room = wire.LESSON_PACKET_MAX_BYTES - utf8_bytes(compact_json(store.packet()))
    store.change("UPDATE lead_steps SET brief = ?", "x" * (room + 1))
    packet = store.packet()
    assert utf8_bytes(compact_json(packet)) == wire.LESSON_PACKET_MAX_BYTES and packet["omissions"] == []
    store.change("UPDATE lead_steps SET brief = ?", "x" * (room + 2))
    assert cut_of(store.packet(), "brief") == [("S1", "too_large")]


def test_the_rules_go_first_from_the_latest_brief_back(store):
    for n in range(1, 5):
        store.step(f"S{n}", planned(45_000, RULES + "r" * 30_000), at=T0 + n)
    packet = store.packet()
    assert cut_of(packet, "brief") == [("S3", "truncated"), ("S4", "truncated")]
    assert [RULES in text for text in texts(packet, "brief")] == [True, True, False, False]


def test_then_quiet_briefs_then_reports_and_a_message_last(store):
    said = "t" * 30_000
    for n in range(1, 7):
        store.step(f"S{n}", planned(40_000 + n), at=T0 + n, kind="report" if n == 6 else "change")
    store.question("Q-1", "S1", T0 + 100, text="q" * 7000)
    store.long_tell("S2", said, T0 + 110)
    store.event("failed", "S3", T0 + 120, error="it stopped")
    store.report("S6", "# Found\n" + "r" * 60_000, T0 + 130)
    packet = store.packet()
    # S5 and S6 are the longest quiet briefs: without them it fits, so S4's and the report are whole.
    assert cut_of(packet, "brief") == [(f"S{n}", "truncated") for n in range(1, 5)] + [("S5", "too_large"), ("S6", "too_large")]
    assert cut_of(packet, "report") == []

    store.change("UPDATE lead_steps SET brief = brief || ? WHERE step_id IN ('S1', 'S2', 'S3')", "y" * 20_000)
    packet = store.packet()
    assert cut_of(packet, "brief")[3:] == [(f"S{n}", "too_large") for n in (4, 5, 6)]
    assert cut_of(packet, "report") == [("S6", "truncated")]
    (report,) = texts(packet, "report")
    assert report.startswith("# Found") and CUT_MARK in report and utf8_bytes(report) <= evidence.REPORT_KEPT_BYTES
    assert said in texts(packet, "tell")[0]


def test_a_message_is_cut_only_when_no_brief_is_left(store):
    for n in range(1, 5):
        store.step(f"S{n}", at=T0 + n)
        store.long_tell(f"S{n}", str(n) + "t" * 90_000, T0 + 100 + n)
    packet = store.packet()
    assert texts(packet, "brief") == [] and texts(packet, "event") == []
    assert sorted(reason for _, reason in cut_of(packet, "tell")) == ["truncated", "truncated"]
    assert utf8_bytes(compact_json(packet)) <= wire.LESSON_PACKET_MAX_BYTES
    assert packet == store.packet()


def test_a_run_with_very_many_events_is_cut_no_further_than_it_must_be(store):
    store.step("S1")
    with store.db.write() as conn:
        row = "INSERT INTO lead_events (run_id, at, kind, step_id, detail, wakes) VALUES (?, ?, 'ready', 'S1', '{}', 0)"
        conn.executemany(row, [(RUN, T0 + 100 + n) for n in range(3000)])
    packet = store.packet()
    size = utf8_bytes(compact_json(packet))
    assert wire.LESSON_PACKET_MAX_BYTES - evidence._ROW_BYTES < size <= wire.LESSON_PACKET_MAX_BYTES
    assert packet["evidence"][-1]["at"] == int(T0) + 3099


def test_known_lessons_count_and_are_never_cut(store):
    store.step("S1", "x" * 100_000)
    many = [KNOWN | {"id": f"L-{n:08x}", "lesson": "k" * 380} for n in range(500)]
    packet = store.packet(known=many)
    assert packet["known"] == many and cut_of(packet, "brief") == [("S1", "too_large")]
    with pytest.raises(evidence.NoPacket) as no:
        store.packet(known=many * 2)
    assert no.value.reason == "too_large"
