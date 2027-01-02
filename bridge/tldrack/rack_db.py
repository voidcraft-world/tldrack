"""rack.sqlite — the decision inbox, the LEAD runs, shared memory, findings, fix jobs, reviews, lessons, playbooks and the project
map, in one file.

ONE FILE ON PURPOSE. Answering a decision and reopening the steps built on its assumption must
commit together (inbox.py `answer`): two files would leave a window where the operator's answer is
stored and the work it contradicts still reads as verified. So `decisions` (rung 2's inbox) and the
`lead_*` tables (lead/runs.py) share this database and its migration ladder. Promoting a memory note
to a finding reads the one and writes the other in the same way (findings.py `promote`).

WHERE. `rack.sqlite` in the `rack` store (paths.py), because these rows are the operator's decisions
and the operator's plans: kept data, never state. `TLDRACK_RACK_DB` points tests at a scratch file.

HOW. One connection per operation, never shared while it is in use, and kept for the next operation
(§ KEPT CONNECTIONS). WAL, a short timeout, the schema versioned by `PRAGMA user_version`
(ledger/store.py's ladder), the file 0600 inside a 0700 directory. Writes go through `write()`, which
takes a process lock and `BEGIN IMMEDIATE`, so a read-modify-write never interleaves with another thread's.

KEPT CONNECTIONS. A new connection's first statement reads the whole schema, about 1 ms of CPU against
0.004 ms on a kept one (measured 2026-12-28). One `GET /lead/state` runs over a hundred operations, so
opening was two thirds of its cost. An operation still sees what it saw when each opened its own:
- nothing half done is handed on. An open transaction is rolled back, and a cursor left half read is
  closed, so no operation starts inside an earlier one's snapshot (`_Kept.settle`);
- a file that was replaced is opened again (`_file_id`);
- the main file is whole after every write (`wal_autocheckpoint`), so a copy of it alone misses nothing.
  Closing the last connection used to do that.

WATCHED WRITES. `watch` has a callback called after each commit that moved a value somebody shows. SQLite itself says so,
through triggers that only this process's connections have (`TEMP`), so the file holds none of it and no writer has to
remember to tell. Which columns those are: owned by lead/shown.py — see the note there.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
import weakref
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from tldrack import paths

PATH_ENV = "TLDRACK_RACK_DB"
DB_NAME = "rack.sqlite"

_SCHEMA_V1 = """
CREATE TABLE decisions (
    key TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    session TEXT,
    session_lineage TEXT,
    run_id TEXT,
    title TEXT NOT NULL,
    detail TEXT NOT NULL,
    options TEXT,
    opened_at REAL NOT NULL,
    defer_until REAL,
    blocking INTEGER NOT NULL,
    assumption TEXT,
    state TEXT NOT NULL,
    answer TEXT,
    answer_kind TEXT,
    contradicts INTEGER,
    answered_at REAL,
    answered_via TEXT,
    resurfaced_at REAL,
    fingerprint TEXT NOT NULL
);
CREATE INDEX decisions_state ON decisions(state, run_id);
CREATE INDEX decisions_fingerprint ON decisions(run_id, fingerprint);
CREATE TABLE decision_steps (
    decision_key TEXT NOT NULL,
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    PRIMARY KEY (decision_key, step_id)
);
CREATE TABLE lead_runs (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    plan_path TEXT,
    plan_sha256 TEXT,
    lead_identity TEXT NOT NULL,
    lead_session TEXT,
    profile TEXT,
    group_id TEXT,
    start_sha TEXT,
    parallel_max INTEGER NOT NULL,
    spawn_cap INTEGER NOT NULL,
    spawns INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL,
    created_at REAL NOT NULL,
    ended_at REAL,
    report TEXT
);
CREATE TABLE lead_steps (
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    ord INTEGER NOT NULL,
    title TEXT NOT NULL,
    brief TEXT NOT NULL,
    kind TEXT NOT NULL,
    lane TEXT NOT NULL,
    after TEXT NOT NULL,
    state TEXT NOT NULL,
    branch TEXT,
    -- crew_session, crew_lineage: renamed by V3 (step 6.8)
    crew_session TEXT,
    crew_lineage TEXT,
    profile TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    report_path TEXT,
    report_sha256 TEXT,
    observed TEXT NOT NULL DEFAULT '{}',
    closed_at REAL,
    close_facts TEXT,
    PRIMARY KEY (run_id, step_id)
);
-- renamed by V3 (step 6.8)
CREATE TABLE crew_questions (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    session TEXT,
    text TEXT NOT NULL,
    blocking INTEGER NOT NULL,
    assumption TEXT,
    opened_at REAL NOT NULL,
    state TEXT NOT NULL,
    resolution TEXT,
    source TEXT,
    decision_key TEXT
);
CREATE TABLE lead_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    at REAL NOT NULL,
    kind TEXT NOT NULL,
    step_id TEXT,
    detail TEXT NOT NULL,
    wakes INTEGER NOT NULL,
    woken_at REAL,
    delivered_at REAL
);
CREATE TABLE lead_sessions (
    identity TEXT PRIMARY KEY,
    session TEXT NOT NULL,
    profile TEXT,
    launched_at REAL NOT NULL
);
CREATE INDEX lead_events_pending ON lead_events(run_id, delivered_at);
CREATE TABLE typed_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,
    lineage TEXT,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    queued_at REAL NOT NULL,
    delivered_at REAL,
    dropped TEXT
);
"""

#: The pair a run started with: owned by lead/models.py — see the note there. Renamed by V3 (step 6.8).
_SCHEMA_V2 = """
ALTER TABLE lead_runs ADD COLUMN lead_model TEXT;
ALTER TABLE lead_runs ADD COLUMN crew_model TEXT;
"""

#: The rack's words (step 6.8): a worker's columns, its questions' table and the step kinds take the names people
#: read. V1 and V2 above keep the names they shipped with, because a ladder replays history. The `observed` facts
#: (lead/watcher.py) are a JSON object whose keys carry the same prefix; `close_facts` is a record and stays as written.
_SCHEMA_V3 = """
ALTER TABLE lead_steps RENAME COLUMN crew_session TO worker_session;
ALTER TABLE lead_steps RENAME COLUMN crew_lineage TO worker_lineage;
ALTER TABLE lead_runs RENAME COLUMN crew_model TO worker_model;
ALTER TABLE crew_questions RENAME TO worker_questions;
-- step 6.8: the stored kinds and the observed facts' keys
UPDATE lead_steps SET kind = 'change' WHERE kind = 'ship';
UPDATE lead_steps SET kind = 'report' WHERE kind = 'scout';
UPDATE lead_steps SET observed = replace(observed, '"crew_', '"worker_');
"""

#: The repository a run leads: owned by lead/service.py `_resolve_repo` — see the note there. NULL (a run started
#: before V4) reads as the worktree plugin's first repository, which is what every such run used.
_SCHEMA_V4 = """
ALTER TABLE lead_runs ADD COLUMN repo TEXT;
"""

#: Index i holds the script that takes the schema from version i to i + 1.
_SCHEMA_V5 = """
ALTER TABLE lead_runs ADD COLUMN base TEXT NOT NULL DEFAULT 'main';
"""

#: The step of the run's plan a run step delivers: owned by lead/plan_link.py — see the note there. NULL (a step
#: added before V6, or with no `--plan-step`) is read off the step's title instead.
_SCHEMA_V6 = """
ALTER TABLE lead_steps ADD COLUMN plan_step TEXT;
"""

#: A lead's merge setting (`auto` | `manual`, and when the operator last set it), and the merge the bridge made
#: for a step: owned by lead/runs.py § THE MERGE SETTING — see the note there. A lead launched before V7 reads
#: `manual`, which is what every lead did then.
_SCHEMA_V7 = """
ALTER TABLE lead_sessions ADD COLUMN merge TEXT NOT NULL DEFAULT 'manual';
ALTER TABLE lead_sessions ADD COLUMN merge_set_at REAL;
ALTER TABLE lead_steps ADD COLUMN merged TEXT;
"""

#: A typed line's durable trail (`typed_at` the keys went in, `entered_at` an Enter followed a sighting, `receipt` what
#: proved it sent, `last_hold` / `held_at` why it last waited and since when): owned by pane_typist.py § SUBMITTED —
#: see the note there. And which wake line covers a lead event (`wake_id`, a `typed_queue` id): owned by
#: lead/service.py § THE WAKE — see the note there. NULL everywhere for a row written before V8, which reads as it
#: did then.
_SCHEMA_V8 = """
ALTER TABLE typed_queue ADD COLUMN typed_at REAL;
ALTER TABLE typed_queue ADD COLUMN entered_at REAL;
ALTER TABLE typed_queue ADD COLUMN receipt TEXT;
ALTER TABLE typed_queue ADD COLUMN last_hold TEXT;
ALTER TABLE typed_queue ADD COLUMN held_at REAL;
ALTER TABLE lead_events ADD COLUMN wake_id INTEGER;
"""

#: Every `lead tell` a lead was allowed to make, refused ones too, keyed by its `typed_queue` id (the T-id): what the
#: tell answered, why, and the worker question it resolved until its line was dropped. Owned by lead/tells.py — see
#: the note there.
_SCHEMA_V9 = """
CREATE TABLE lead_tells (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    at REAL NOT NULL,
    outcome TEXT NOT NULL,
    reason TEXT,
    question TEXT,
    question_settled INTEGER NOT NULL DEFAULT 0,
    source TEXT,
    superseded INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX lead_tells_run ON lead_tells(run_id);
CREATE INDEX lead_tells_settled ON lead_tells(question_settled);
"""

#: A lead's key, as its SHA-256 only, with the conversation it was issued to: owned by lead/keys.py — see the note
#: there. A lead launched before the `lead_keys` table existed has no row; its CLI gets one through a verified
#: rebind (`lead bind`).
_SCHEMA_V10 = """
CREATE TABLE lead_keys (
    identity TEXT PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    conversation TEXT,
    generation INTEGER NOT NULL,
    issued_at REAL NOT NULL,
    revoked_at REAL,
    why TEXT
);
CREATE INDEX lead_keys_conversation ON lead_keys(conversation);
"""

#: A lead's worker ceiling (and when the operator last set it): owned by lead/runs.py § THE WORKER CEILING — see
#: the note there. NULL until the operator sets one: the lead reads the last ceiling set on any lead, else 3.
_SCHEMA_V11 = """
ALTER TABLE lead_sessions ADD COLUMN ceiling INTEGER;
ALTER TABLE lead_sessions ADD COLUMN ceiling_set_at REAL;
"""

#: The operator's boundary for a run, the plan's waves it was resolved against, the inbox question that asks
#: for it, and why a step is work outside the plan: owned by lead/runs.py § THE OPERATOR'S BOUNDARY — see the
#: note there. A run started before these columns has NULL `scope`, read as unrecorded, never guessed.
_SCHEMA_V12 = """
ALTER TABLE lead_runs ADD COLUMN scope TEXT;
ALTER TABLE lead_runs ADD COLUMN plan_waves TEXT;
ALTER TABLE lead_runs ADD COLUMN scope_asked TEXT;
ALTER TABLE lead_steps ADD COLUMN outside_plan TEXT;
"""

#: A lead harness's checkpoint in its run's `lead_events`: the newest event a background `lead wait` handed to it
#: (`cursor`), when (`acked_at`), and whether the lead has been seen awake since (`awake_due`). Owned by
#: lead/service.py § THE BACKGROUND WAIT — see the note there. A run with no row has handed nothing off yet.
_SCHEMA_V13 = """
CREATE TABLE lead_waits (
    run_id TEXT PRIMARY KEY,
    cursor INTEGER NOT NULL,
    acked_at REAL NOT NULL,
    awake_due INTEGER NOT NULL DEFAULT 0
);
"""

#: A queued line bound behind another (`after`, the `typed_queue` id it follows: a worker's brief, for a tell sent while
#: its worker spawns) and one its lead asked to keep until delivered (`keep`, past the stale and age limits): owned by
#: pane_typist.py § BOUND AND KEPT — see the note there. NULL and 0 for a row written before this rung, which reads as it
#: did. And when a step's current spawn attempt began (`spawned_at`, written by `note_spawn`), so the spawn's grace and
#: the brief a tell binds to are read off the step's own record, never a bounded scan of a long run's events
#: (lead/service.py § A TELL WHILE ITS WORKER SPAWNS); a step spawned before this rung takes its last `spawned` event.
_SCHEMA_V14 = """
ALTER TABLE typed_queue ADD COLUMN after INTEGER;
ALTER TABLE typed_queue ADD COLUMN keep INTEGER NOT NULL DEFAULT 0;
ALTER TABLE lead_steps ADD COLUMN spawned_at REAL;
UPDATE lead_steps SET spawned_at = (
    SELECT MAX(e.at) FROM lead_events e
    WHERE e.run_id = lead_steps.run_id AND e.step_id = lead_steps.step_id AND e.kind = 'spawned'
);
"""

#: An intentional hold on a run, `{at, by, reason}` as JSON, NULL while the run is not held: owned by
#: lead/runs.py § A HELD RUN — see the note there.
_SCHEMA_V15 = """
ALTER TABLE lead_runs ADD COLUMN hold TEXT;
"""

#: Shared memory: one row per scope that ever took a write, holding its revision counter (`last_rev`, never lowered
#: and never deleted, so a key removed and made again gets a rev past every rev it had), and the records keyed by
#: scope and key, one rev per record unique within its scope. Owned by shared_memory.py — see the note there.
_SCHEMA_V16 = """
CREATE TABLE memory_scopes (
    kind TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    last_rev INTEGER NOT NULL CHECK (last_rev >= 0),
    PRIMARY KEY (kind, scope_id)
);
CREATE TABLE memory_records (
    kind TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    bytes INTEGER NOT NULL CHECK (bytes >= 0),
    rev INTEGER NOT NULL CHECK (rev > 0),
    author_lineage TEXT NOT NULL,
    author_name TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (kind, scope_id, key)
);
CREATE UNIQUE INDEX memory_records_rev ON memory_records(kind, scope_id, rev);
"""

#: A session's own checklist and its items, keyed by the owner's lineage id: owned by checklists.py — see the note
#: there. `file_state` is what the Markdown said at the last sync, so a resync keeps a tick the file never heard of.
_SCHEMA_V17 = """
CREATE TABLE checklists (
    lineage TEXT PRIMARY KEY,
    session TEXT,
    title TEXT NOT NULL,
    source TEXT,
    synced_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX checklists_updated ON checklists(updated_at);
CREATE TABLE checklist_items (
    lineage TEXT NOT NULL,
    item_id TEXT NOT NULL,
    ord INTEGER NOT NULL,
    text TEXT NOT NULL,
    state TEXT NOT NULL,
    file_state TEXT NOT NULL,
    updated_at REAL NOT NULL,
    updated_by TEXT,
    PRIMARY KEY (lineage, item_id)
);
"""

#: Whether a lead was launched into the script runner trial (1) or not (0). Nothing reads or writes it since the trial ended
#: (rack_script/access.py): the column stays as the record of the leads that were.
_SCHEMA_V18 = """
ALTER TABLE lead_sessions ADD COLUMN runner_trial INTEGER NOT NULL DEFAULT 0;
"""

_SCHEMA_V19 = """
CREATE TABLE operator_tasks (
    id INTEGER PRIMARY KEY,
    scope TEXT NOT NULL,
    mark TEXT NOT NULL,
    turn TEXT NOT NULL,
    session TEXT NOT NULL,
    lineage TEXT,
    text TEXT NOT NULL,
    context TEXT NOT NULL,
    asked REAL NOT NULL,
    done REAL
);
CREATE INDEX operator_tasks_source ON operator_tasks(scope, mark, id);
CREATE INDEX operator_tasks_done ON operator_tasks(done);
"""

#: Findings, and the entries of their history: owned by findings.py — see the note there. A finding's columns are its
#: head (`state`, `rev`, `repeats`, `updated_at`), which moves, and what it was made with, which never does. `bytes` on
#: an entry is what it added to the store. The triggers hold what the contract promises whatever the code above them
#: does: nothing removes a finding, and nothing edits what was reported or decided.
_SCHEMA_V20 = """
CREATE TABLE findings (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL CHECK (state IN ('open', 'deferred', 'resolved', 'dismissed')),
    rev INTEGER NOT NULL CHECK (rev > 0),
    repeats INTEGER NOT NULL CHECK (repeats >= 0),
    source_lineage TEXT NOT NULL,
    note_key TEXT,
    note_rev INTEGER,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    made TEXT NOT NULL
);
CREATE INDEX findings_state ON findings(state, seq);
CREATE INDEX findings_source ON findings(source_lineage, seq, state);
CREATE UNIQUE INDEX findings_note ON findings(note_key, note_rev);
CREATE TABLE finding_entries (
    finding INTEGER NOT NULL REFERENCES findings(seq),
    rev INTEGER NOT NULL CHECK (rev > 0),
    at REAL NOT NULL,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    producer_kind TEXT,
    producer TEXT,
    submission_id TEXT,
    digest TEXT,
    entry TEXT NOT NULL,
    PRIMARY KEY (finding, rev)
);
CREATE UNIQUE INDEX finding_entries_submission ON finding_entries(producer_kind, producer, submission_id);
CREATE INDEX finding_entries_bytes ON finding_entries(bytes);
CREATE TRIGGER findings_never_removed BEFORE DELETE ON findings
BEGIN SELECT RAISE(ABORT, 'a finding is never removed'); END;
CREATE TRIGGER findings_made_once BEFORE UPDATE OF seq, id, source_lineage, note_key, note_rev, created_at, made ON findings
BEGIN SELECT RAISE(ABORT, 'what a finding was made with never changes'); END;
CREATE TRIGGER finding_entries_never_removed BEFORE DELETE ON finding_entries
BEGIN SELECT RAISE(ABORT, 'a history entry is never removed'); END;
CREATE TRIGGER finding_entries_never_edited BEFORE UPDATE ON finding_entries
BEGIN SELECT RAISE(ABORT, 'a history entry is never edited'); END;
"""

#: Reviews: one row per audit, which is one attempt at one target, and the report it ended with in a table of its own, so
#: a list or a poll never reads one. Owned by review_store.py — see the note there. The two unique indexes are the key
#: (a target's attempts are numbered) and the promise that one target never has two attempts alive. The triggers hold
#: the rest: nothing removes an audit, what was asked for never changes, the evidence is pinned once, and an attempt
#: that is over stays as it ended. Only `freshness` and `saves` move after that.
_SCHEMA_V21 = """
CREATE TABLE review_audits (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    lineage TEXT NOT NULL,
    conversation TEXT NOT NULL,
    turn TEXT NOT NULL,
    scope TEXT NOT NULL,
    revision TEXT NOT NULL,
    label TEXT NOT NULL,
    attempt INTEGER NOT NULL CHECK (attempt > 0),
    rerun_of TEXT,
    model TEXT NOT NULL,
    evidence_digest TEXT,
    requested_at REAL NOT NULL,
    sent_at REAL,
    ended_at REAL,
    state TEXT NOT NULL CHECK (state IN ('reserved', 'running', 'complete', 'incomplete')),
    reason TEXT,
    usage TEXT,
    counts TEXT,
    freshness TEXT NOT NULL,
    saves TEXT NOT NULL,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    CHECK ((attempt = 1) = (rerun_of IS NULL)),
    CHECK ((ended_at IS NOT NULL) = (state IN ('complete', 'incomplete'))),
    CHECK ((reason IS NOT NULL) = (state = 'incomplete')),
    CHECK (state = 'incomplete' OR (sent_at IS NOT NULL) = (state != 'reserved')),
    CHECK (sent_at IS NULL OR evidence_digest IS NOT NULL)
);
CREATE UNIQUE INDEX review_audits_attempt ON review_audits(lineage, conversation, turn, scope, revision, attempt);
CREATE UNIQUE INDEX review_audits_active ON review_audits(lineage, conversation, turn, scope, revision)
    WHERE state IN ('reserved', 'running');
CREATE INDEX review_audits_lineage ON review_audits(lineage, seq);
CREATE INDEX review_audits_bytes ON review_audits(bytes);
CREATE TABLE review_reports (
    audit INTEGER PRIMARY KEY REFERENCES review_audits(seq),
    report TEXT NOT NULL
);
CREATE TRIGGER review_audits_never_removed BEFORE DELETE ON review_audits
BEGIN SELECT RAISE(ABORT, 'an audit is never removed'); END;
CREATE TRIGGER review_audits_asked_once
BEFORE UPDATE OF seq, id, lineage, conversation, turn, scope, revision, label, attempt, rerun_of, model, requested_at ON review_audits
BEGIN SELECT RAISE(ABORT, 'what an audit was asked never changes'); END;
CREATE TRIGGER review_audits_pinned_once BEFORE UPDATE OF evidence_digest ON review_audits
WHEN OLD.evidence_digest IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'pinned evidence never changes'); END;
CREATE TRIGGER review_audits_end_once
BEFORE UPDATE OF evidence_digest, sent_at, ended_at, state, reason, usage, counts, bytes ON review_audits
WHEN OLD.state IN ('complete', 'incomplete')
BEGIN SELECT RAISE(ABORT, 'an attempt that is over never changes'); END;
CREATE TRIGGER review_reports_never_removed BEFORE DELETE ON review_reports
BEGIN SELECT RAISE(ABORT, 'a report is never removed'); END;
CREATE TRIGGER review_reports_never_edited BEFORE UPDATE ON review_reports
BEGIN SELECT RAISE(ABORT, 'a report is never edited'); END;
"""

#: The reviews an operator allowed one LEAD run, and what became of each: owned by lead/review_choice.py (the approval on
#: the launched lead, then on its run) and lead/reviews.py (one row for each target and revision, and how a row counts
#: against the approval) — see the notes there. NULL is manual only, which is what every lead and run before this rung was.
#: A row in state `bound` says the rest through its audit, so the two can never disagree. The triggers hold what must be
#: true whatever the code above them does: an approval never changes, and a row is settled once and never removed.
_SCHEMA_V22 = """
ALTER TABLE lead_sessions ADD COLUMN reviews TEXT;
ALTER TABLE lead_runs ADD COLUMN reviews TEXT;
CREATE TABLE lead_reviews (
    seq INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES lead_runs(id),
    target TEXT NOT NULL CHECK (target = 'final' OR target GLOB 'step:?*'),
    revision TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('reserved', 'bound', 'skipped', 'ended')),
    reason TEXT,
    audit TEXT REFERENCES review_audits(id),
    own INTEGER NOT NULL DEFAULT 1 CHECK (own IN (0, 1)),
    at REAL NOT NULL,
    until REAL NOT NULL,
    CHECK ((reason IS NOT NULL) = (state IN ('skipped', 'ended'))),
    CHECK ((audit IS NOT NULL) = (state = 'bound'))
);
CREATE UNIQUE INDEX lead_reviews_target ON lead_reviews(run_id, target, revision);
CREATE UNIQUE INDEX lead_reviews_audit ON lead_reviews(audit) WHERE own = 1;
CREATE TRIGGER lead_sessions_reviews_once BEFORE UPDATE OF reviews ON lead_sessions
BEGIN SELECT RAISE(ABORT, 'the reviews of a launch never change'); END;
CREATE TRIGGER lead_runs_reviews_once BEFORE UPDATE OF reviews ON lead_runs
BEGIN SELECT RAISE(ABORT, 'the reviews of a run never change'); END;
CREATE TRIGGER lead_reviews_never_removed BEFORE DELETE ON lead_reviews
BEGIN SELECT RAISE(ABORT, 'a review of a run is never removed'); END;
CREATE TRIGGER lead_reviews_settled_once BEFORE UPDATE ON lead_reviews WHEN OLD.state <> 'reserved'
BEGIN SELECT RAISE(ABORT, 'a review of a run is settled once'); END;
CREATE TRIGGER lead_reviews_target_fixed BEFORE UPDATE OF seq, run_id, target, revision, until ON lead_reviews
BEGIN SELECT RAISE(ABORT, 'a review of a run stays what it was reserved for'); END;
"""

#: Lessons: what reading one finished run gave, the lesson it drafted, every decision and report about that lesson, and
#: which steps were given it. Owned by lessons/store.py — see the note there. No table refers to a `lead_*` one, so
#: nothing here can hold back a write of a run. `lesson_switch` is one row: when lessons were first on, and how many
#: steps started with no assignment because storing it failed. The unique indexes promise that a run is read by one attempt
#: at a time, is not read again once it was, and drafts one lesson, and that a step's report of the same words is one
#: report. The triggers hold the rest whatever the code above them does: nothing is removed, no entry is edited, an attempt
#: that is over stays as it ended, and what a step was given never changes.
_SCHEMA_V23 = """
CREATE TABLE lesson_switch (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    first_on REAL NOT NULL,
    unassigned INTEGER NOT NULL DEFAULT 0 CHECK (unassigned >= 0)
);
CREATE TABLE lessons (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    repository TEXT NOT NULL,
    run_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('draft', 'kept', 'paused', 'dropped', 'retired')),
    rev INTEGER NOT NULL CHECK (rev > 0),
    expires_at INTEGER,
    words TEXT NOT NULL,
    again INTEGER NOT NULL DEFAULT 0 CHECK (again >= 0),
    reports INTEGER NOT NULL DEFAULT 0 CHECK (reports >= 0),
    wrong TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    made TEXT NOT NULL,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    CHECK ((state = 'draft') = (rev = 1)),
    CHECK ((state IN ('draft', 'dropped')) = (expires_at IS NULL)),
    CHECK ((reports > 0) = (wrong IS NOT NULL)),
    CHECK (state <> 'paused' OR reports > 0)
);
CREATE UNIQUE INDEX lessons_run ON lessons(run_id);
CREATE INDEX lessons_state ON lessons(state, expires_at);
CREATE INDEX lessons_repository ON lessons(repository, seq);
CREATE INDEX lessons_bytes ON lessons(bytes);
CREATE TABLE lesson_entries (
    lesson INTEGER NOT NULL REFERENCES lessons(seq),
    rev INTEGER NOT NULL CHECK (rev > 0),
    at INTEGER NOT NULL,
    run_id TEXT,
    step_id TEXT,
    digest TEXT,
    entry TEXT NOT NULL,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    PRIMARY KEY (lesson, rev)
);
CREATE UNIQUE INDEX lesson_entries_report ON lesson_entries(lesson, run_id, step_id, digest);
CREATE INDEX lesson_entries_bytes ON lesson_entries(bytes);
CREATE TABLE lesson_reflections (
    seq INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    attempt INTEGER NOT NULL CHECK (attempt > 0),
    state TEXT NOT NULL CHECK (state IN ('running', 'lesson', 'same_as', 'none', 'failed')),
    reason TEXT,
    said TEXT,
    lesson TEXT REFERENCES lessons(id),
    packet_digest TEXT,
    started_at INTEGER NOT NULL,
    sent_at INTEGER,
    ended_at INTEGER,
    usage TEXT,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    CHECK ((state = 'running') = (ended_at IS NULL)),
    CHECK ((state IN ('lesson', 'same_as')) = (lesson IS NOT NULL)),
    CHECK ((state IN ('none', 'failed')) = (reason IS NOT NULL)),
    CHECK ((reason IS 'nothing_new') = (said IS NOT NULL)),
    CHECK (sent_at IS NULL OR packet_digest IS NOT NULL),
    CHECK (usage IS NULL OR sent_at IS NOT NULL),
    CHECK (usage IS NOT NULL OR NOT (lesson IS NOT NULL OR said IS NOT NULL))
);
CREATE UNIQUE INDEX lesson_reflections_attempt ON lesson_reflections(run_id, attempt);
CREATE UNIQUE INDEX lesson_reflections_running ON lesson_reflections(run_id) WHERE state = 'running';
CREATE UNIQUE INDEX lesson_reflections_read ON lesson_reflections(run_id) WHERE state IN ('lesson', 'same_as', 'none');
CREATE INDEX lesson_reflections_bytes ON lesson_reflections(bytes);
CREATE TABLE lesson_assignments (
    seq INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    title TEXT NOT NULL,
    repository TEXT NOT NULL,
    at INTEGER NOT NULL,
    arm TEXT NOT NULL CHECK (arm IN ('given', 'held_out', 'no_match')),
    lessons TEXT NOT NULL,
    read_at INTEGER,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    CHECK ((arm = 'no_match') = (lessons = '[]')),
    CHECK (read_at IS NULL OR arm = 'given')
);
CREATE UNIQUE INDEX lesson_assignments_step ON lesson_assignments(run_id, step_id);
CREATE INDEX lesson_assignments_repository ON lesson_assignments(repository, seq);
CREATE INDEX lesson_assignments_bytes ON lesson_assignments(bytes);
CREATE TRIGGER lesson_switch_never_removed BEFORE DELETE ON lesson_switch
BEGIN SELECT RAISE(ABORT, 'when lessons were first on is never removed'); END;
CREATE TRIGGER lesson_switch_on_once BEFORE UPDATE OF id, first_on ON lesson_switch
BEGIN SELECT RAISE(ABORT, 'when lessons were first on never changes'); END;
CREATE TRIGGER lessons_never_removed BEFORE DELETE ON lessons
BEGIN SELECT RAISE(ABORT, 'a lesson is never removed'); END;
CREATE TRIGGER lessons_made_once BEFORE UPDATE OF seq, id, repository, run_id, created_at, made, bytes ON lessons
BEGIN SELECT RAISE(ABORT, 'what a lesson was made with never changes'); END;
CREATE TRIGGER lesson_entries_never_removed BEFORE DELETE ON lesson_entries
BEGIN SELECT RAISE(ABORT, 'a history entry is never removed'); END;
CREATE TRIGGER lesson_entries_never_edited BEFORE UPDATE ON lesson_entries
BEGIN SELECT RAISE(ABORT, 'a history entry is never edited'); END;
CREATE TRIGGER lesson_reflections_never_removed BEFORE DELETE ON lesson_reflections
BEGIN SELECT RAISE(ABORT, 'an attempt is never removed'); END;
CREATE TRIGGER lesson_reflections_asked_once BEFORE UPDATE OF seq, run_id, attempt, started_at ON lesson_reflections
BEGIN SELECT RAISE(ABORT, 'what an attempt was asked never changes'); END;
CREATE TRIGGER lesson_reflections_sent_once BEFORE UPDATE OF packet_digest, sent_at ON lesson_reflections
WHEN OLD.sent_at IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'an attempt is sent once'); END;
CREATE TRIGGER lesson_reflections_end_once BEFORE UPDATE ON lesson_reflections WHEN OLD.state <> 'running'
BEGIN SELECT RAISE(ABORT, 'an attempt that is over never changes'); END;
CREATE TRIGGER lesson_assignments_never_removed BEFORE DELETE ON lesson_assignments
BEGIN SELECT RAISE(ABORT, 'an assignment is never removed'); END;
CREATE TRIGGER lesson_assignments_made_once
BEFORE UPDATE OF seq, run_id, step_id, title, repository, at, arm, lessons, bytes ON lesson_assignments
BEGIN SELECT RAISE(ABORT, 'what a step was given never changes'); END;
CREATE TRIGGER lesson_assignments_read_once BEFORE UPDATE OF read_at ON lesson_assignments WHEN OLD.read_at IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'when a brief first showed them never changes'); END;
"""

#: Whether lessons help, for each repository: how many steps the comparison takes, fixed once, and what it said when it had
#: them, said once. Both are JSON of `lessons/compare.py`, which owns the rule — see the note there. The triggers hold
#: "once": a number that could be fixed again, or a result that could be made again, could be chosen.
_SCHEMA_V24 = """
CREATE TABLE lesson_comparisons (
    repository TEXT PRIMARY KEY,
    target TEXT NOT NULL,
    result TEXT
);
CREATE TRIGGER lesson_comparisons_never_removed BEFORE DELETE ON lesson_comparisons
BEGIN SELECT RAISE(ABORT, 'a comparison is never removed'); END;
CREATE TRIGGER lesson_comparisons_fixed_once BEFORE UPDATE OF repository, target ON lesson_comparisons
BEGIN SELECT RAISE(ABORT, 'the steps a comparison takes never change'); END;
CREATE TRIGGER lesson_comparisons_said_once BEFORE UPDATE OF result ON lesson_comparisons WHEN OLD.result IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'the result of a comparison never changes'); END;
"""

#: Playbooks: the head of each, its versions, its runs, and what a run's steps came to. Owned by playbooks/store.py, see
#: the note there. A run holds a copy of its body and points at the version it ran, so that version can never give way to a
#: later save. `holds` is the real path of the directory a step works in, while it does: one unique index on it is what
#: keeps two steps out of one directory, also across runs, and another keeps a playbook at one open run. The triggers hold
#: the rest whatever the code above them does: a version is never edited, only the newest plain save gives way to the next
#: one, a run that is over never changes, and a step moves only as `PLAYBOOK_STEP_CHANGES` says (playbooks/wire.py).
_SCHEMA_V25 = """
CREATE TABLE playbooks (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    rev INTEGER NOT NULL CHECK (rev > 0),
    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    FOREIGN KEY (seq, rev) REFERENCES playbook_revisions(playbook, rev) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE playbook_revisions (
    playbook INTEGER NOT NULL REFERENCES playbooks(seq),
    rev INTEGER NOT NULL CHECK (rev > 0),
    at INTEGER NOT NULL,
    made_by TEXT NOT NULL CHECK (made_by IN ('operator', 'run', 'draft')),
    run TEXT REFERENCES playbook_runs(id),
    back_to INTEGER,
    previous INTEGER,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    changes TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (playbook, rev),
    CHECK (previous IS NULL OR previous < rev),
    CHECK (back_to IS NULL OR (back_to < rev AND made_by = 'operator' AND run IS NULL)),
    CHECK (made_by <> 'run' OR run IS NOT NULL),
    CHECK (made_by <> 'draft' OR run IS NULL)
);
CREATE INDEX playbook_revisions_run ON playbook_revisions(run) WHERE run IS NOT NULL;
CREATE INDEX playbook_revisions_bytes ON playbook_revisions(bytes);
CREATE TABLE playbook_runs (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    playbook INTEGER NOT NULL,
    playbook_rev INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('open', 'done', 'stopped')),
    started_at INTEGER NOT NULL,
    ended_at INTEGER,
    note TEXT,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    body TEXT NOT NULL,
    FOREIGN KEY (playbook, playbook_rev) REFERENCES playbook_revisions(playbook, rev),
    CHECK ((state = 'open') = (ended_at IS NULL))
);
CREATE UNIQUE INDEX playbook_runs_open ON playbook_runs(playbook) WHERE state = 'open';
CREATE INDEX playbook_runs_playbook ON playbook_runs(playbook, seq);
CREATE INDEX playbook_runs_version ON playbook_runs(playbook, playbook_rev);
CREATE INDEX playbook_runs_bytes ON playbook_runs(bytes);
CREATE TABLE playbook_run_steps (
    run INTEGER NOT NULL REFERENCES playbook_runs(seq),
    ord INTEGER NOT NULL,
    step TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('waiting', 'ready', 'starting', 'running', 'done', 'skipped')),
    rev INTEGER NOT NULL DEFAULT 1 CHECK (rev > 0),
    attempt INTEGER NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    lineage TEXT,
    holds TEXT,
    started_at INTEGER,
    ended_at INTEGER,
    settled_by TEXT CHECK (settled_by IN ('agent', 'operator')),
    result TEXT,
    note TEXT,
    PRIMARY KEY (run, ord),
    CHECK ((state IN ('done', 'skipped')) = (ended_at IS NOT NULL)),
    CHECK ((ended_at IS NULL) = (settled_by IS NULL)),
    CHECK (settled_by IS NOT 'agent' OR (state = 'done' AND result IS NOT NULL)),
    CHECK (result IS NULL OR state = 'done'),
    CHECK ((lineage IS NULL) = (started_at IS NULL)),
    CHECK (lineage IS NULL OR attempt > 0),
    CHECK (state NOT IN ('starting', 'running') OR lineage IS NOT NULL),
    CHECK (state NOT IN ('waiting', 'ready') OR lineage IS NULL),
    CHECK (holds IS NULL OR state IN ('starting', 'running'))
);
CREATE UNIQUE INDEX playbook_run_steps_step ON playbook_run_steps(run, step);
CREATE UNIQUE INDEX playbook_run_steps_holds ON playbook_run_steps(holds) WHERE holds IS NOT NULL;
CREATE UNIQUE INDEX playbook_run_steps_session ON playbook_run_steps(lineage) WHERE holds IS NOT NULL;
CREATE INDEX playbook_run_steps_lineage ON playbook_run_steps(lineage, run) WHERE lineage IS NOT NULL;
CREATE TABLE playbook_sub_steps (
    run INTEGER NOT NULL,
    ord INTEGER NOT NULL,
    n INTEGER NOT NULL CHECK (n > 0),
    state TEXT NOT NULL CHECK (state IN ('todo', 'doing', 'done')),
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    text TEXT NOT NULL,
    PRIMARY KEY (run, ord, n),
    UNIQUE (run, ord, text),
    FOREIGN KEY (run, ord) REFERENCES playbook_run_steps(run, ord)
);
-- jscpd:ignore-start
-- Two kinds of line of one step, each a table as it stood at this rung: a rung is never edited, so nothing is shared.
CREATE TABLE playbook_caveats (
    run INTEGER NOT NULL,
    ord INTEGER NOT NULL,
    n INTEGER NOT NULL CHECK (n > 0),
    again INTEGER NOT NULL CHECK (again IN (0, 1)),
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    text TEXT NOT NULL,
    PRIMARY KEY (run, ord, n),
    UNIQUE (run, ord, text),
    FOREIGN KEY (run, ord) REFERENCES playbook_run_steps(run, ord)
);
-- jscpd:ignore-end
CREATE TRIGGER playbooks_never_removed BEFORE DELETE ON playbooks
BEGIN SELECT RAISE(ABORT, 'a playbook is never removed'); END;
CREATE TRIGGER playbooks_made_once BEFORE UPDATE OF seq, id ON playbooks
BEGIN SELECT RAISE(ABORT, 'a playbook keeps its id'); END;
CREATE TRIGGER playbook_revisions_never_edited BEFORE UPDATE ON playbook_revisions
BEGIN SELECT RAISE(ABORT, 'a saved version is never edited'); END;
CREATE TRIGGER playbook_revisions_give_way BEFORE DELETE ON playbook_revisions
WHEN OLD.made_by <> 'operator' OR OLD.run IS NOT NULL OR OLD.back_to IS NOT NULL
    OR EXISTS (SELECT 1 FROM playbook_revisions WHERE playbook = OLD.playbook AND rev > OLD.rev)
BEGIN SELECT RAISE(ABORT, 'only the newest plain save gives way to the next'); END;
CREATE TRIGGER playbook_runs_never_removed BEFORE DELETE ON playbook_runs
BEGIN SELECT RAISE(ABORT, 'a playbook run is never removed'); END;
CREATE TRIGGER playbook_runs_asked_once
BEFORE UPDATE OF seq, id, playbook, playbook_rev, started_at, note, bytes, body ON playbook_runs
BEGIN SELECT RAISE(ABORT, 'what a playbook run was asked never changes'); END;
CREATE TRIGGER playbook_runs_end_once BEFORE UPDATE ON playbook_runs WHEN OLD.state <> 'open'
BEGIN SELECT RAISE(ABORT, 'a playbook run that is over never changes'); END;
CREATE TRIGGER playbook_run_steps_never_removed BEFORE DELETE ON playbook_run_steps
BEGIN SELECT RAISE(ABORT, 'a step of a playbook run is never removed'); END;
CREATE TRIGGER playbook_run_steps_asked_once BEFORE UPDATE OF run, ord, step, note ON playbook_run_steps
BEGIN SELECT RAISE(ABORT, 'what a step was asked never changes'); END;
CREATE TRIGGER playbook_run_steps_added_open BEFORE INSERT ON playbook_run_steps
WHEN (SELECT state FROM playbook_runs WHERE seq = NEW.run) <> 'open'
BEGIN SELECT RAISE(ABORT, 'a playbook run that is over never changes'); END;
CREATE TRIGGER playbook_run_steps_moved_open BEFORE UPDATE ON playbook_run_steps
WHEN (SELECT state FROM playbook_runs WHERE seq = OLD.run) <> 'open'
BEGIN SELECT RAISE(ABORT, 'a playbook run that is over never changes'); END;
CREATE TRIGGER playbook_run_steps_settle_once BEFORE UPDATE ON playbook_run_steps WHEN OLD.state IN ('done', 'skipped')
BEGIN SELECT RAISE(ABORT, 'a settled step never changes'); END;
CREATE TRIGGER playbook_run_steps_move BEFORE UPDATE ON playbook_run_steps
WHEN NEW.state <> OLD.state AND OLD.state || ' ' || NEW.state NOT IN (
    'waiting ready', 'ready starting', 'starting running', 'starting ready', 'ready done', 'running done',
    'waiting skipped', 'ready skipped', 'running skipped', 'running ready'
)
BEGIN SELECT RAISE(ABORT, 'a step does not move so'); END;
CREATE TRIGGER playbook_run_steps_count BEFORE UPDATE ON playbook_run_steps
WHEN NEW.rev <> OLD.rev + (NEW.state <> OLD.state) OR NEW.attempt <> OLD.attempt + (OLD.state = 'ready' AND NEW.state = 'starting')
BEGIN SELECT RAISE(ABORT, 'a step counts its moves and its sessions'); END;
CREATE TRIGGER playbook_sub_steps_never_removed BEFORE DELETE ON playbook_sub_steps
BEGIN SELECT RAISE(ABORT, 'a sub-step is never removed'); END;
CREATE TRIGGER playbook_sub_steps_said_once BEFORE UPDATE OF run, ord, n, bytes, text ON playbook_sub_steps
BEGIN SELECT RAISE(ABORT, 'what a sub-step says never changes'); END;
CREATE TRIGGER playbook_sub_steps_added_open BEFORE INSERT ON playbook_sub_steps
WHEN (SELECT state FROM playbook_runs WHERE seq = NEW.run) <> 'open'
BEGIN SELECT RAISE(ABORT, 'a playbook run that is over never changes'); END;
CREATE TRIGGER playbook_sub_steps_moved_open BEFORE UPDATE ON playbook_sub_steps
WHEN (SELECT state FROM playbook_runs WHERE seq = OLD.run) <> 'open'
BEGIN SELECT RAISE(ABORT, 'a playbook run that is over never changes'); END;
CREATE TRIGGER playbook_caveats_never_removed BEFORE DELETE ON playbook_caveats
BEGIN SELECT RAISE(ABORT, 'a caveat is never removed'); END;
CREATE TRIGGER playbook_caveats_said_once BEFORE UPDATE OF run, ord, n, bytes, text ON playbook_caveats
BEGIN SELECT RAISE(ABORT, 'what a caveat says never changes'); END;
CREATE TRIGGER playbook_caveats_added_open BEFORE INSERT ON playbook_caveats
WHEN (SELECT state FROM playbook_runs WHERE seq = NEW.run) <> 'open'
BEGIN SELECT RAISE(ABORT, 'a playbook run that is over never changes'); END;
CREATE TRIGGER playbook_caveats_moved_open BEFORE UPDATE ON playbook_caveats
WHEN (SELECT state FROM playbook_runs WHERE seq = OLD.run) <> 'open'
BEGIN SELECT RAISE(ABORT, 'a playbook run that is over never changes'); END;
"""

#: Drafts of playbooks, from any rack session. Owned by playbooks/store.py, see the note there. A table of their own, so that
#: nothing which runs a playbook can reach one. `rev` is no foreign key: a plain save may take the place of the version that a
#: draft was written against, and that draft is stale then, never in the way of the save.
_SCHEMA_V26 = """
CREATE TABLE playbook_drafts (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    at INTEGER NOT NULL,
    lineage TEXT NOT NULL,
    name TEXT NOT NULL,
    playbook INTEGER REFERENCES playbooks(seq),
    rev INTEGER NOT NULL CHECK (rev >= 0),
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    body TEXT NOT NULL,
    CHECK ((playbook IS NULL) = (rev = 0))
);
CREATE TRIGGER playbook_drafts_never_edited BEFORE UPDATE ON playbook_drafts
BEGIN SELECT RAISE(ABORT, 'a draft never changes'); END;
"""

#: An answer may not say what it used: a reflection is read by a rack session now (lessons/session.py), and what that costs is
#: the session's own. SQLite cannot drop a CHECK, so V23's table is made again without that one, with the same rows, indexes
#: and triggers. No table refers to it.
_SCHEMA_V27 = """
-- jscpd:ignore-start
-- V23's table, less one CHECK, as it stood at this rung: a rung is never edited, so nothing is shared.
CREATE TABLE lesson_reflections_v27 (
    seq INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    attempt INTEGER NOT NULL CHECK (attempt > 0),
    state TEXT NOT NULL CHECK (state IN ('running', 'lesson', 'same_as', 'none', 'failed')),
    reason TEXT,
    said TEXT,
    lesson TEXT REFERENCES lessons(id),
    packet_digest TEXT,
    started_at INTEGER NOT NULL,
    sent_at INTEGER,
    ended_at INTEGER,
    usage TEXT,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    CHECK ((state = 'running') = (ended_at IS NULL)),
    CHECK ((state IN ('lesson', 'same_as')) = (lesson IS NOT NULL)),
    CHECK ((state IN ('none', 'failed')) = (reason IS NOT NULL)),
    CHECK ((reason IS 'nothing_new') = (said IS NOT NULL)),
    CHECK (sent_at IS NULL OR packet_digest IS NOT NULL),
    CHECK (usage IS NULL OR sent_at IS NOT NULL)
);
INSERT INTO lesson_reflections_v27 SELECT * FROM lesson_reflections;
DROP TABLE lesson_reflections;
ALTER TABLE lesson_reflections_v27 RENAME TO lesson_reflections;
CREATE UNIQUE INDEX lesson_reflections_attempt ON lesson_reflections(run_id, attempt);
CREATE UNIQUE INDEX lesson_reflections_running ON lesson_reflections(run_id) WHERE state = 'running';
CREATE UNIQUE INDEX lesson_reflections_read ON lesson_reflections(run_id) WHERE state IN ('lesson', 'same_as', 'none');
CREATE INDEX lesson_reflections_bytes ON lesson_reflections(bytes);
CREATE TRIGGER lesson_reflections_never_removed BEFORE DELETE ON lesson_reflections
BEGIN SELECT RAISE(ABORT, 'an attempt is never removed'); END;
CREATE TRIGGER lesson_reflections_asked_once BEFORE UPDATE OF seq, run_id, attempt, started_at ON lesson_reflections
BEGIN SELECT RAISE(ABORT, 'what an attempt was asked never changes'); END;
CREATE TRIGGER lesson_reflections_sent_once BEFORE UPDATE OF packet_digest, sent_at ON lesson_reflections
WHEN OLD.sent_at IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'an attempt is sent once'); END;
CREATE TRIGGER lesson_reflections_end_once BEFORE UPDATE ON lesson_reflections WHEN OLD.state <> 'running'
BEGIN SELECT RAISE(ABORT, 'an attempt that is over never changes'); END;
-- jscpd:ignore-end
"""

#: Fix jobs, their moves and the operator's presses (fixes/store.py), which owns what each column says. The CHECKs are the wire's
#: rules between a job's fields, and the triggers its rules of what may change: whatever a later bug here does, one session holds
#: one job, a subject has one job that is not settled, and what was asked, moved or pressed is never rewritten.
_SCHEMA_V28 = """
CREATE TABLE fix_jobs (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    subject TEXT NOT NULL,
    repository TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued', 'starting', 'working', 'ready', 'cannot', 'ended', 'stopped')),
    held TEXT CHECK (held IN ('no_account', 'no_worktrees', 'not_served', 'failed')),
    lineage TEXT UNIQUE,
    session TEXT,
    pr TEXT,
    reason TEXT,
    at INTEGER NOT NULL,
    started_at INTEGER,
    settled_at INTEGER,
    CHECK (held IS NULL OR state = 'queued'),
    CHECK ((lineage IS NULL) = (session IS NULL)),
    CHECK ((lineage IS NULL) = (started_at IS NULL)),
    CHECK (state <> 'queued' OR lineage IS NULL),
    CHECK (state IN ('queued', 'stopped') OR lineage IS NOT NULL),
    CHECK ((state IN ('queued', 'starting', 'working')) = (settled_at IS NULL)),
    CHECK (state <> 'ready' OR pr IS NOT NULL),
    CHECK (pr IS NULL OR state IN ('ready', 'stopped')),
    CHECK ((state = 'cannot') = (reason IS NOT NULL))
);
CREATE UNIQUE INDEX fix_jobs_unsettled ON fix_jobs(subject) WHERE state IN ('queued', 'starting', 'working');
CREATE INDEX fix_jobs_state ON fix_jobs(state, seq);
CREATE INDEX fix_jobs_subject ON fix_jobs(subject, seq);
CREATE TABLE fix_job_moves (
    job INTEGER NOT NULL REFERENCES fix_jobs(seq),
    n INTEGER NOT NULL CHECK (n > 0),
    event TEXT NOT NULL CHECK (event IN ('start', 'claim', 'up', 'lost', 'gone', 'ready', 'cannot', 'stop')),
    state TEXT NOT NULL,
    lineage TEXT,
    at INTEGER NOT NULL,
    PRIMARY KEY (job, n),
    CHECK ((event = 'start') = (n = 1))
);
CREATE TABLE fix_presses (
    press TEXT PRIMARY KEY,
    at INTEGER NOT NULL,
    body TEXT NOT NULL,
    made TEXT NOT NULL
);
CREATE TABLE fix_limit (
    one INTEGER PRIMARY KEY CHECK (one = 1),
    at_once INTEGER NOT NULL CHECK (at_once BETWEEN 1 AND 6)
);
CREATE TRIGGER fix_jobs_never_removed BEFORE DELETE ON fix_jobs
BEGIN SELECT RAISE(ABORT, 'a fix job is never removed'); END;
CREATE TRIGGER fix_jobs_asked_once BEFORE UPDATE OF seq, id, subject, repository, at ON fix_jobs
BEGIN SELECT RAISE(ABORT, 'what a fix job was asked never changes'); END;
CREATE TRIGGER fix_jobs_move BEFORE UPDATE OF state ON fix_jobs
WHEN OLD.state <> NEW.state AND (OLD.state || '>' || NEW.state) NOT IN (
    'queued>starting', 'starting>working', 'starting>queued', 'working>ended', 'working>ready', 'working>cannot',
    'queued>stopped', 'starting>stopped', 'working>stopped', 'ready>stopped'
)
BEGIN SELECT RAISE(ABORT, 'a fix job does not move that way'); END;
CREATE TRIGGER fix_jobs_said_once BEFORE UPDATE OF pr, reason ON fix_jobs
WHEN (OLD.pr IS NOT NULL AND NEW.pr IS NOT OLD.pr) OR (OLD.reason IS NOT NULL AND NEW.reason IS NOT OLD.reason)
BEGIN SELECT RAISE(ABORT, 'what an agent said of its fix job never changes'); END;
CREATE TRIGGER fix_job_moves_never_edited BEFORE UPDATE ON fix_job_moves
BEGIN SELECT RAISE(ABORT, 'a move of a fix job is never edited'); END;
CREATE TRIGGER fix_job_moves_never_removed BEFORE DELETE ON fix_job_moves
BEGIN SELECT RAISE(ABORT, 'a move of a fix job is never removed'); END;
CREATE TRIGGER fix_presses_never_edited BEFORE UPDATE ON fix_presses
BEGIN SELECT RAISE(ABORT, 'a press is never edited'); END;
CREATE TRIGGER fix_presses_never_removed BEFORE DELETE ON fix_presses
BEGIN SELECT RAISE(ABORT, 'a press is never removed'); END;
"""

#: A playbook can be deleted, whole: V25's triggers kept every row of one for good. What belongs to a playbook goes only once
#: the row it belongs to is gone, and the foreign keys, asked at the commit (`defer_foreign_keys`), let that row go only when
#: all of it went. So no statement takes a run, a version or a line out of a playbook that stays. One with an open run stays.
_SCHEMA_V29 = """
DROP TRIGGER playbooks_never_removed;
CREATE TRIGGER playbooks_kept_while_open BEFORE DELETE ON playbooks
WHEN EXISTS (SELECT 1 FROM playbook_runs WHERE playbook = OLD.seq AND state = 'open')
BEGIN SELECT RAISE(ABORT, 'a playbook with an open run is never removed'); END;
DROP TRIGGER playbook_revisions_give_way;
CREATE TRIGGER playbook_revisions_give_way BEFORE DELETE ON playbook_revisions
WHEN EXISTS (SELECT 1 FROM playbooks WHERE seq = OLD.playbook) AND (
    OLD.made_by <> 'operator' OR OLD.run IS NOT NULL OR OLD.back_to IS NOT NULL
    OR EXISTS (SELECT 1 FROM playbook_revisions WHERE playbook = OLD.playbook AND rev > OLD.rev)
)
BEGIN SELECT RAISE(ABORT, 'only the newest plain save gives way to the next'); END;
DROP TRIGGER playbook_runs_never_removed;
CREATE TRIGGER playbook_runs_go_with_their_playbook BEFORE DELETE ON playbook_runs
WHEN EXISTS (SELECT 1 FROM playbooks WHERE seq = OLD.playbook)
BEGIN SELECT RAISE(ABORT, 'a playbook run goes only with its playbook'); END;
DROP TRIGGER playbook_run_steps_never_removed;
CREATE TRIGGER playbook_run_steps_go_with_their_run BEFORE DELETE ON playbook_run_steps
WHEN EXISTS (SELECT 1 FROM playbook_runs WHERE seq = OLD.run)
BEGIN SELECT RAISE(ABORT, 'a step of a playbook run goes only with its run'); END;
DROP TRIGGER playbook_sub_steps_never_removed;
CREATE TRIGGER playbook_sub_steps_go_with_their_step BEFORE DELETE ON playbook_sub_steps
WHEN EXISTS (SELECT 1 FROM playbook_run_steps WHERE run = OLD.run AND ord = OLD.ord)
BEGIN SELECT RAISE(ABORT, 'a sub-step goes only with its step'); END;
DROP TRIGGER playbook_caveats_never_removed;
CREATE TRIGGER playbook_caveats_go_with_their_step BEFORE DELETE ON playbook_caveats
WHEN EXISTS (SELECT 1 FROM playbook_run_steps WHERE run = OLD.run AND ord = OLD.ord)
BEGIN SELECT RAISE(ABORT, 'a caveat goes only with its step'); END;
"""

#: A lesson comes from a run or from a problem (lessons/problem.py): each of `lessons` and `lesson_reflections` says one of the two,
#: and a reading of a problem says the repository it is for, which a run has in its own row. SQLite cannot drop a NOT NULL, so
#: both are made again. So is `lesson_entries`, as it was: it refers to `lessons`, and a table that rows refer to cannot be
#: dropped while foreign keys are held, which no transaction can switch off. Every row, index and trigger is kept.
_SCHEMA_V30 = """
-- jscpd:ignore-start
-- V23's and V27's tables as they stood at this rung: a rung is never edited, so nothing is shared.
CREATE TABLE lessons_v30 (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    repository TEXT NOT NULL,
    run_id TEXT,
    problem TEXT,
    state TEXT NOT NULL CHECK (state IN ('draft', 'kept', 'paused', 'dropped', 'retired')),
    rev INTEGER NOT NULL CHECK (rev > 0),
    expires_at INTEGER,
    words TEXT NOT NULL,
    again INTEGER NOT NULL DEFAULT 0 CHECK (again >= 0),
    reports INTEGER NOT NULL DEFAULT 0 CHECK (reports >= 0),
    wrong TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    made TEXT NOT NULL,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    CHECK ((run_id IS NULL) <> (problem IS NULL)),
    CHECK ((state = 'draft') = (rev = 1)),
    CHECK ((state IN ('draft', 'dropped')) = (expires_at IS NULL)),
    CHECK ((reports > 0) = (wrong IS NOT NULL)),
    CHECK (state <> 'paused' OR reports > 0)
);
CREATE TABLE lesson_entries_v30 (
    lesson INTEGER NOT NULL REFERENCES lessons_v30(seq),
    rev INTEGER NOT NULL CHECK (rev > 0),
    at INTEGER NOT NULL,
    run_id TEXT,
    step_id TEXT,
    digest TEXT,
    entry TEXT NOT NULL,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    PRIMARY KEY (lesson, rev)
);
CREATE TABLE lesson_reflections_v30 (
    seq INTEGER PRIMARY KEY,
    run_id TEXT,
    problem TEXT,
    repository TEXT,
    attempt INTEGER NOT NULL CHECK (attempt > 0),
    state TEXT NOT NULL CHECK (state IN ('running', 'lesson', 'same_as', 'none', 'failed')),
    reason TEXT,
    said TEXT,
    lesson TEXT REFERENCES lessons_v30(id),
    packet_digest TEXT,
    started_at INTEGER NOT NULL,
    sent_at INTEGER,
    ended_at INTEGER,
    usage TEXT,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    CHECK ((run_id IS NULL) <> (problem IS NULL)),
    CHECK ((problem IS NULL) = (repository IS NULL)),
    CHECK ((state = 'running') = (ended_at IS NULL)),
    CHECK ((state IN ('lesson', 'same_as')) = (lesson IS NOT NULL)),
    CHECK ((state IN ('none', 'failed')) = (reason IS NOT NULL)),
    CHECK ((reason IS 'nothing_new') = (said IS NOT NULL)),
    CHECK (sent_at IS NULL OR packet_digest IS NOT NULL),
    CHECK (usage IS NULL OR sent_at IS NOT NULL)
);
INSERT INTO lessons_v30 (
    seq, id, repository, run_id, state, rev, expires_at, words, again, reports, wrong, created_at, updated_at, made,
    bytes
) SELECT
    seq, id, repository, run_id, state, rev, expires_at, words, again, reports, wrong, created_at, updated_at, made,
    bytes
FROM lessons;
INSERT INTO lesson_entries_v30 SELECT * FROM lesson_entries;
INSERT INTO lesson_reflections_v30 (
    seq, run_id, attempt, state, reason, said, lesson, packet_digest, started_at, sent_at, ended_at, usage, bytes
) SELECT
    seq, run_id, attempt, state, reason, said, lesson, packet_digest, started_at, sent_at, ended_at, usage, bytes
FROM lesson_reflections;
DROP TABLE lesson_entries;
DROP TABLE lesson_reflections;
DROP TABLE lessons;
ALTER TABLE lessons_v30 RENAME TO lessons;
ALTER TABLE lesson_entries_v30 RENAME TO lesson_entries;
ALTER TABLE lesson_reflections_v30 RENAME TO lesson_reflections;
CREATE UNIQUE INDEX lessons_run ON lessons(run_id);
CREATE UNIQUE INDEX lessons_problem ON lessons(problem);
CREATE INDEX lessons_state ON lessons(state, expires_at);
CREATE INDEX lessons_repository ON lessons(repository, seq);
CREATE INDEX lessons_bytes ON lessons(bytes);
CREATE TRIGGER lessons_never_removed BEFORE DELETE ON lessons
BEGIN SELECT RAISE(ABORT, 'a lesson is never removed'); END;
CREATE TRIGGER lessons_made_once BEFORE UPDATE OF seq, id, repository, run_id, problem, created_at, made, bytes ON lessons
BEGIN SELECT RAISE(ABORT, 'what a lesson was made with never changes'); END;
CREATE UNIQUE INDEX lesson_entries_report ON lesson_entries(lesson, run_id, step_id, digest);
CREATE INDEX lesson_entries_bytes ON lesson_entries(bytes);
CREATE TRIGGER lesson_entries_never_removed BEFORE DELETE ON lesson_entries
BEGIN SELECT RAISE(ABORT, 'a history entry is never removed'); END;
CREATE TRIGGER lesson_entries_never_edited BEFORE UPDATE ON lesson_entries
BEGIN SELECT RAISE(ABORT, 'a history entry is never edited'); END;
CREATE UNIQUE INDEX lesson_reflections_attempt ON lesson_reflections(run_id, attempt);
CREATE UNIQUE INDEX lesson_reflections_problem_attempt ON lesson_reflections(problem, attempt);
CREATE UNIQUE INDEX lesson_reflections_running ON lesson_reflections(run_id) WHERE state = 'running';
CREATE UNIQUE INDEX lesson_reflections_problem_running ON lesson_reflections(problem) WHERE state = 'running';
CREATE UNIQUE INDEX lesson_reflections_read ON lesson_reflections(run_id) WHERE state IN ('lesson', 'same_as', 'none');
CREATE UNIQUE INDEX lesson_reflections_problem_read ON lesson_reflections(problem) WHERE state IN ('lesson', 'same_as', 'none');
CREATE INDEX lesson_reflections_bytes ON lesson_reflections(bytes);
CREATE TRIGGER lesson_reflections_never_removed BEFORE DELETE ON lesson_reflections
BEGIN SELECT RAISE(ABORT, 'an attempt is never removed'); END;
CREATE TRIGGER lesson_reflections_asked_once
BEFORE UPDATE OF seq, run_id, problem, repository, attempt, started_at ON lesson_reflections
BEGIN SELECT RAISE(ABORT, 'what an attempt was asked never changes'); END;
CREATE TRIGGER lesson_reflections_sent_once BEFORE UPDATE OF packet_digest, sent_at ON lesson_reflections
WHEN OLD.sent_at IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'an attempt is sent once'); END;
CREATE TRIGGER lesson_reflections_end_once BEFORE UPDATE ON lesson_reflections WHEN OLD.state <> 'running'
BEGIN SELECT RAISE(ABORT, 'an attempt that is over never changes'); END;
-- jscpd:ignore-end
"""

#: The stage a report step's worker told its lead, as JSON (lead/runs.py § A REPORT STEP'S STAGE).
_SCHEMA_V31 = """
ALTER TABLE lead_steps ADD COLUMN progress TEXT;
"""

#: Fix jobs that finish by themselves (fixes/finishes.py): what the operator asked for, the commit that each `ready` stood for,
#: what was sent to GitHub and what came of it. A row for each problem's job that said `ready` or was asked to finish; one without
#: `asked_at` finishes nothing. `waits` names no words here: they are the wire's (`FIX_WAITS`), and a new one needs no rung.
_SCHEMA_V32 = """
CREATE TABLE fix_finishes (
    job INTEGER PRIMARY KEY REFERENCES fix_jobs(seq),
    asked_at INTEGER,
    head TEXT,
    ready_at REAL,
    problem TEXT,
    repairs INTEGER NOT NULL DEFAULT 0 CHECK (repairs BETWEEN 0 AND 2),
    repair TEXT CHECK (repair IN ('failing', 'conflict')),
    repaired_at REAL,
    sent_head TEXT,
    flight TEXT CHECK (flight IN ('sent', 'taken')),
    waits TEXT,
    merged_at INTEGER,
    over_at INTEGER,
    closed_at INTEGER,
    CHECK (head IS NULL OR (ready_at IS NOT NULL AND problem IS NOT NULL)),
    CHECK ((repairs = 0) = (repair IS NULL) AND (repairs = 0) = (repaired_at IS NULL)),
    CHECK (flight IS NULL OR (sent_head IS NOT NULL AND asked_at IS NOT NULL AND merged_at IS NULL)),
    CHECK (merged_at IS NULL OR (sent_head IS NOT NULL AND asked_at IS NOT NULL)),
    CHECK (over_at IS NULL OR merged_at IS NOT NULL OR waits IS NOT NULL),
    CHECK (closed_at IS NULL OR over_at IS NOT NULL)
);
CREATE TABLE fix_finish_moves (
    job INTEGER NOT NULL REFERENCES fix_jobs(seq),
    n INTEGER NOT NULL CHECK (n > 0),
    event TEXT NOT NULL CHECK (event IN (
        'asked', 'withdrawn', 'ready', 'repair', 'sent', 'taken', 'not_merged', 'merged', 'resolved', 'left', 'closed'
    )),
    detail TEXT,
    at INTEGER NOT NULL,
    PRIMARY KEY (job, n)
);
CREATE TRIGGER fix_finishes_never_removed BEFORE DELETE ON fix_finishes
BEGIN SELECT RAISE(ABORT, 'how a fix job finished is never removed'); END;
CREATE TRIGGER fix_finishes_merged_once BEFORE UPDATE ON fix_finishes
WHEN OLD.merged_at IS NOT NULL AND (
    NEW.merged_at IS NOT OLD.merged_at OR NEW.sent_head IS NOT OLD.sent_head OR NEW.asked_at IS NOT OLD.asked_at
    OR (OLD.over_at IS NOT NULL AND (NEW.over_at IS NOT OLD.over_at OR NEW.waits IS NOT OLD.waits))
)
BEGIN SELECT RAISE(ABORT, 'a merge that was proven never changes'); END;
CREATE TRIGGER fix_finishes_repairs_count_up BEFORE UPDATE OF repairs ON fix_finishes WHEN NEW.repairs < OLD.repairs
BEGIN SELECT RAISE(ABORT, 'a repair that was asked for stays counted'); END;
CREATE TRIGGER fix_finish_moves_never_edited BEFORE UPDATE ON fix_finish_moves
BEGIN SELECT RAISE(ABORT, 'a move of a fix job is never edited'); END;
CREATE TRIGGER fix_finish_moves_never_removed BEFORE DELETE ON fix_finish_moves
BEGIN SELECT RAISE(ABORT, 'a move of a fix job is never removed'); END;
"""

#: The operator adds steps to a run while it is open (playbooks/store.py `join`). Its body and its size only grow, `added` says
#: which steps came so, `saved_as` which step of the playbook such a one is, and what else it was asked still never changes. That a run which is over never changes is V25's.
_SCHEMA_V33 = """
ALTER TABLE playbook_run_steps ADD COLUMN added INTEGER NOT NULL DEFAULT 0 CHECK (added IN (0, 1));
ALTER TABLE playbook_run_steps ADD COLUMN saved_as TEXT CHECK (saved_as IS NULL OR added = 1);
DROP TRIGGER playbook_runs_asked_once;
CREATE TRIGGER playbook_runs_asked_once
BEFORE UPDATE OF seq, id, playbook, playbook_rev, started_at, note ON playbook_runs
BEGIN SELECT RAISE(ABORT, 'what a playbook run was asked never changes'); END;
CREATE TRIGGER playbook_runs_only_grow BEFORE UPDATE OF bytes, body ON playbook_runs
WHEN NEW.bytes <= OLD.bytes OR length(NEW.body) <= length(OLD.body)
BEGIN SELECT RAISE(ABORT, 'the steps of a playbook run are only added to'); END;
CREATE TRIGGER playbook_run_steps_added_once BEFORE UPDATE OF added, saved_as ON playbook_run_steps
WHEN NEW.added <> OLD.added OR OLD.saved_as IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'how a step came to its run never changes'); END;
"""

#: A PR that was merged at the first ready can only be verified, never sent for merge or repair.
_SCHEMA_V34 = """
ALTER TABLE fix_finishes ADD COLUMN already_merged INTEGER NOT NULL DEFAULT 0
    CHECK (already_merged = 0 OR (already_merged = 1 AND flight IS NULL AND repairs = 0));
"""

# Only a compact Canvas reference belongs to the run. Existing steps have no planned artifact.
_SCHEMA_V35 = """
ALTER TABLE playbook_run_steps ADD COLUMN delivery TEXT
    CHECK (delivery IS NULL OR (state = 'done' AND settled_by = 'agent' AND length(delivery) <= 160));
"""

# Parallel runs opt in on both frozen bodies. Keep the directory guard across playbooks and within a run.
_SCHEMA_V36 = """
ALTER TABLE playbook_runs ADD COLUMN request_id TEXT;
CREATE TRIGGER playbook_runs_request_once BEFORE UPDATE OF request_id ON playbook_runs
BEGIN SELECT RAISE(ABORT, 'a run request never changes'); END;
DROP INDEX playbook_runs_open;
CREATE UNIQUE INDEX playbook_runs_open ON playbook_runs(playbook, IFNULL(request_id, '')) WHERE state = 'open';
CREATE TRIGGER playbook_runs_exclusive BEFORE INSERT ON playbook_runs
WHEN NEW.state = 'open' AND EXISTS (
    SELECT 1 FROM playbook_runs r WHERE r.playbook = NEW.playbook AND r.state = 'open'
    AND (json_extract(NEW.body, '$.parallel') IS NOT 1 OR json_extract(r.body, '$.parallel') IS NOT 1)
)
BEGIN SELECT RAISE(ABORT, 'the playbook has an open run'); END;
DROP INDEX playbook_run_steps_holds;
CREATE UNIQUE INDEX playbook_run_steps_holds ON playbook_run_steps(holds, run) WHERE holds IS NOT NULL;
CREATE TRIGGER playbook_directory_claim BEFORE INSERT ON playbook_run_steps WHEN NEW.holds IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'a step holds a directory only after it is claimed'); END;
CREATE TRIGGER playbook_directory_exclusive BEFORE UPDATE OF holds ON playbook_run_steps
WHEN NEW.holds IS NOT NULL AND EXISTS (
    SELECT 1 FROM playbook_run_steps s JOIN playbook_runs r ON s.run = r.seq
    WHERE s.holds = NEW.holds AND r.playbook <> (SELECT playbook FROM playbook_runs WHERE seq = NEW.run)
)
BEGIN SELECT RAISE(ABORT, 'another playbook holds the directory'); END;
"""

#: A fix that landed with no pull request (fixes/store.py `ready`): `pr` is then the link of its commit, and `proof` the agent's
#: words for why it fixes the problem.
_SCHEMA_V37 = """
ALTER TABLE fix_jobs ADD COLUMN proof TEXT CHECK (proof IS NULL OR pr IS NOT NULL);
CREATE TRIGGER fix_jobs_proved_once BEFORE UPDATE OF proof ON fix_jobs
WHEN OLD.pr IS NOT NULL AND NEW.proof IS NOT OLD.proof
BEGIN SELECT RAISE(ABORT, 'what an agent said of its fix job never changes'); END;
"""

#: A playbook run repeats the steps of a loop (playbooks/store.py, A NEXT ROUND IS ONE TRANSACTION). `playbook_rounds` keeps what
#: a step came to in a round that is over, with its sub-steps and caveats as JSON, under the `rev` the step had as it ended. Only
#: with that row there does a settled step go back to `waiting`, and only a line that it holds leaves the step's own. So no
#: statement starts another round that forgets the one before. `spent`: the last round there could be asked for another.
_SCHEMA_V38 = """
ALTER TABLE playbook_run_steps ADD COLUMN spent INTEGER
    CHECK (spent IS NULL OR (spent = 1 AND state = 'done' AND settled_by = 'agent'));
CREATE TABLE playbook_rounds (
    run INTEGER NOT NULL,
    ord INTEGER NOT NULL,
    round INTEGER NOT NULL CHECK (round > 0),
    rev INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('done', 'skipped')),
    attempt INTEGER NOT NULL,
    lineage TEXT,
    started_at INTEGER,
    ended_at INTEGER NOT NULL,
    result TEXT,
    delivery TEXT,
    bytes INTEGER NOT NULL CHECK (bytes >= 0),
    sub_steps TEXT NOT NULL,
    caveats TEXT NOT NULL,
    PRIMARY KEY (run, ord, round),
    FOREIGN KEY (run, ord) REFERENCES playbook_run_steps(run, ord)
);
CREATE INDEX playbook_rounds_lineage ON playbook_rounds(lineage) WHERE lineage IS NOT NULL;
CREATE INDEX playbook_rounds_bytes ON playbook_rounds(bytes);
CREATE TRIGGER playbook_rounds_never_edited BEFORE UPDATE ON playbook_rounds
BEGIN SELECT RAISE(ABORT, 'a round that is over never changes'); END;
CREATE TRIGGER playbook_rounds_go_with_their_step BEFORE DELETE ON playbook_rounds
WHEN EXISTS (SELECT 1 FROM playbook_run_steps WHERE run = OLD.run AND ord = OLD.ord)
BEGIN SELECT RAISE(ABORT, 'a round goes only with its step'); END;
CREATE TRIGGER playbook_rounds_kept_as_they_ended BEFORE INSERT ON playbook_rounds
WHEN NEW.round <> 1 + (SELECT COUNT(*) FROM playbook_rounds WHERE run = NEW.run AND ord = NEW.ord) OR NOT EXISTS (
    SELECT 1 FROM playbook_run_steps s JOIN playbook_runs r ON r.seq = s.run
    WHERE s.run = NEW.run AND s.ord = NEW.ord AND r.state = 'open' AND s.rev = NEW.rev AND s.state = NEW.state
    AND s.attempt = NEW.attempt AND s.lineage IS NEW.lineage AND s.started_at IS NEW.started_at
    AND s.ended_at = NEW.ended_at AND s.result IS NEW.result AND s.delivery IS NEW.delivery
)
BEGIN SELECT RAISE(ABORT, 'a round is kept as its step ended'); END;
DROP TRIGGER playbook_run_steps_settle_once;
CREATE TRIGGER playbook_run_steps_settle_once BEFORE UPDATE ON playbook_run_steps
WHEN OLD.state IN ('done', 'skipped') AND (NEW.state <> 'waiting' OR NOT EXISTS (
    SELECT 1 FROM playbook_rounds WHERE run = OLD.run AND ord = OLD.ord AND rev = OLD.rev
))
BEGIN SELECT RAISE(ABORT, 'a settled step never changes, but for a next round'); END;
DROP TRIGGER playbook_run_steps_move;
CREATE TRIGGER playbook_run_steps_move BEFORE UPDATE ON playbook_run_steps
WHEN NEW.state <> OLD.state AND OLD.state || ' ' || NEW.state NOT IN (
    'waiting ready', 'waiting skipped',
    'ready starting', 'ready done', 'ready skipped',
    'starting running', 'starting ready',
    'running done', 'running skipped', 'running ready',
    'done waiting', 'skipped waiting'
)
BEGIN SELECT RAISE(ABORT, 'a step does not move so'); END;
DROP TRIGGER playbook_sub_steps_go_with_their_step;
CREATE TRIGGER playbook_sub_steps_go_with_their_step BEFORE DELETE ON playbook_sub_steps
WHEN EXISTS (SELECT 1 FROM playbook_run_steps WHERE run = OLD.run AND ord = OLD.ord) AND NOT EXISTS (
    SELECT 1 FROM playbook_run_steps s JOIN playbook_rounds r ON r.run = s.run AND r.ord = s.ord AND r.rev = s.rev
    JOIN json_each(r.sub_steps) line WHERE s.run = OLD.run AND s.ord = OLD.ord
    AND json_extract(line.value, '$.text') = OLD.text AND json_extract(line.value, '$.state') = OLD.state
)
BEGIN SELECT RAISE(ABORT, 'a sub-step goes only with its step, or once its round is kept'); END;
DROP TRIGGER playbook_caveats_go_with_their_step;
CREATE TRIGGER playbook_caveats_go_with_their_step BEFORE DELETE ON playbook_caveats
WHEN EXISTS (SELECT 1 FROM playbook_run_steps WHERE run = OLD.run AND ord = OLD.ord) AND NOT EXISTS (
    SELECT 1 FROM playbook_run_steps s JOIN playbook_rounds r ON r.run = s.run AND r.ord = s.ord AND r.rev = s.rev
    JOIN json_each(r.caveats) line WHERE s.run = OLD.run AND s.ord = OLD.ord
    AND json_extract(line.value, '$.text') = OLD.text AND json_extract(line.value, '$.again') = OLD.again
)
BEGIN SELECT RAISE(ABORT, 'a caveat goes only with its step, or once its round is kept'); END;
"""

#: An agent's request to change settings (settings_requests.py): one open one per session, and what became of its lines.
_SCHEMA_V39 = """
CREATE TABLE settings_requests (
    id TEXT PRIMARY KEY,
    lineage TEXT NOT NULL,
    session TEXT NOT NULL,
    reason TEXT NOT NULL,
    lines TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    state TEXT NOT NULL,
    closed_at REAL
);
CREATE UNIQUE INDEX settings_requests_one_open ON settings_requests(lineage) WHERE state = 'open';
"""

#: The project map: owned by project_map/store.py — see the note there. What was said (`map_projects`, `map_bindings`,
#: `map_events`) is kept for good, and the triggers hold that, but for the words that an erase takes (V54). `map_quotes` is what an event quotes of its source, and may be
#: removed. The three `map_index…` tables are made of the events and may be made again: nothing is only there. A `kind` of
#: event names no words here: they are the wire's, and a new one needs no rung. `map_index` has a rowid on purpose: SQLite takes a
#: project for ten rows, and WITHOUT ROWID it then reads all of them rather than ask the index on `subject`.
_SCHEMA_V40 = """
CREATE TABLE map_projects (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    rev INTEGER NOT NULL CHECK (rev > 0),
    repo_key TEXT UNIQUE,
    root TEXT,
    identity TEXT UNIQUE,
    mark TEXT,
    enrolled_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    CHECK ((repo_key IS NULL) = (root IS NULL) AND (repo_key IS NULL) = (identity IS NULL) AND (repo_key IS NULL) = (mark IS NULL))
);
CREATE TRIGGER map_projects_never_removed BEFORE DELETE ON map_projects
BEGIN SELECT RAISE(ABORT, 'a project of the map is never removed'); END;
CREATE TRIGGER map_projects_made_once BEFORE UPDATE OF id, enrolled_at ON map_projects
BEGIN SELECT RAISE(ABORT, 'the id of a project never changes'); END;
CREATE TABLE map_bindings (
    seq INTEGER PRIMARY KEY,
    project TEXT NOT NULL REFERENCES map_projects(id),
    repo_key TEXT NOT NULL,
    root TEXT NOT NULL,
    at INTEGER NOT NULL,
    left_at INTEGER CHECK (left_at >= at)
);
CREATE INDEX map_bindings_key ON map_bindings(repo_key, seq);
CREATE UNIQUE INDEX map_bindings_held ON map_bindings(project) WHERE left_at IS NULL;
CREATE TRIGGER map_bindings_never_removed BEFORE DELETE ON map_bindings
BEGIN SELECT RAISE(ABORT, 'which repository a project was is never removed'); END;
CREATE TRIGGER map_bindings_never_edited BEFORE UPDATE ON map_bindings
WHEN OLD.left_at IS NOT NULL OR NEW.left_at IS NULL OR NEW.seq <> OLD.seq OR NEW.project <> OLD.project
    OR NEW.repo_key <> OLD.repo_key OR NEW.root <> OLD.root OR NEW.at <> OLD.at
BEGIN SELECT RAISE(ABORT, 'which repository a project was is never edited'); END;
CREATE TABLE map_events (
    project TEXT NOT NULL REFERENCES map_projects(id),
    rev INTEGER NOT NULL CHECK (rev > 0),
    subject TEXT NOT NULL,
    kind TEXT NOT NULL,
    observed_at INTEGER NOT NULL,
    producer TEXT NOT NULL,
    press TEXT,
    asked TEXT,
    said TEXT NOT NULL,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    body TEXT NOT NULL,
    PRIMARY KEY (project, rev),
    CHECK ((press IS NULL) = (asked IS NULL))
);
CREATE INDEX map_events_subject ON map_events(project, subject, rev);
CREATE INDEX map_events_time ON map_events(project, observed_at, rev);
CREATE INDEX map_events_producer ON map_events(project, producer);
CREATE INDEX map_events_bytes ON map_events(project, bytes);
CREATE UNIQUE INDEX map_events_press ON map_events(project, producer, press) WHERE press IS NOT NULL;
CREATE TRIGGER map_events_never_removed BEFORE DELETE ON map_events
BEGIN SELECT RAISE(ABORT, 'an event of the map is never removed'); END;
CREATE TRIGGER map_events_never_edited BEFORE UPDATE ON map_events
BEGIN SELECT RAISE(ABORT, 'an event of the map is never edited'); END;
CREATE TABLE map_quotes (
    project TEXT NOT NULL,
    rev INTEGER NOT NULL,
    bytes INTEGER NOT NULL CHECK (bytes > 0),
    quotes TEXT NOT NULL,
    PRIMARY KEY (project, rev),
    FOREIGN KEY (project, rev) REFERENCES map_events(project, rev)
);
CREATE INDEX map_quotes_bytes ON map_quotes(project, bytes);
CREATE TRIGGER map_quotes_never_edited BEFORE UPDATE ON map_quotes
BEGIN SELECT RAISE(ABORT, 'a quote is removed, never edited'); END;
CREATE TABLE map_index_state (
    project TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    rev INTEGER NOT NULL
);
CREATE TABLE map_index (
    project TEXT NOT NULL,
    rev INTEGER NOT NULL,
    subject TEXT NOT NULL,
    kind TEXT NOT NULL,
    until INTEGER,
    relation TEXT,
    from_id TEXT,
    to_id TEXT,
    known INTEGER,
    PRIMARY KEY (project, rev)
);
CREATE UNIQUE INDEX map_index_live ON map_index(project, subject) WHERE until IS NULL;
CREATE INDEX map_index_subject ON map_index(project, subject, rev);
CREATE INDEX map_index_from ON map_index(project, from_id) WHERE from_id IS NOT NULL;
CREATE INDEX map_index_to ON map_index(project, to_id) WHERE to_id IS NOT NULL;
CREATE TABLE map_index_cites (
    project TEXT NOT NULL,
    ref TEXT NOT NULL,
    rev INTEGER NOT NULL,
    PRIMARY KEY (project, ref, rev)
) WITHOUT ROWID;
"""

#: Where the operator left a project of the map: owned by project_map/return_point.py — see the note there. The `rev` of a point
#: outlives what it held, so a request from before a `forget` never fits again.
_SCHEMA_V41 = """
CREATE TABLE map_return_points (
    project TEXT NOT NULL REFERENCES map_projects(id),
    point TEXT NOT NULL,
    rev INTEGER NOT NULL CHECK (rev > 0),
    held TEXT,
    before TEXT,
    can_undo INTEGER NOT NULL CHECK (can_undo IN (0, 1)),
    lost INTEGER NOT NULL CHECK (lost IN (0, 1)),
    PRIMARY KEY (project, point),
    CHECK (before IS NULL OR can_undo = 1),
    CHECK (held IS NULL OR lost = 0)
) WITHOUT ROWID;
CREATE TRIGGER map_return_points_never_removed BEFORE DELETE ON map_return_points
BEGIN SELECT RAISE(ABORT, 'a return point is emptied, never removed'); END;
CREATE TRIGGER map_return_points_never_go_back BEFORE UPDATE ON map_return_points
WHEN NEW.rev < OLD.rev OR NEW.project <> OLD.project OR NEW.point <> OLD.point
BEGIN SELECT RAISE(ABORT, 'the revision of a return point never goes back'); END;
"""

#: What of a project was shown as worth reading, and how many things were on each day: owned by project_map/digest.py — see the note
#: there. `map_digest_days` is the one table of these that every project shares, and it has a date and a number. A receipt has no word
#: of what it is of. Its `slot` is the place among all that were shown on that day, whatever project they are of.
_SCHEMA_V42 = """
CREATE TABLE map_digest_limit (
    one INTEGER PRIMARY KEY CHECK (one = 1),
    slots INTEGER NOT NULL CHECK (slots >= 0)
);
CREATE TABLE map_digest_days (
    day TEXT PRIMARY KEY,
    used INTEGER NOT NULL CHECK (used > 0)
) WITHOUT ROWID;
CREATE TRIGGER map_digest_days_never_removed BEFORE DELETE ON map_digest_days
BEGIN SELECT RAISE(ABORT, 'what a day used is never given back'); END;
CREATE TRIGGER map_digest_days_never_go_back BEFORE UPDATE ON map_digest_days
WHEN NEW.used < OLD.used OR NEW.day <> OLD.day
BEGIN SELECT RAISE(ABORT, 'what a day used is never given back'); END;
CREATE TABLE map_digest_receipts (
    project TEXT NOT NULL REFERENCES map_projects(id),
    outcome TEXT NOT NULL,
    card TEXT NOT NULL,
    day TEXT,
    slot INTEGER CHECK (slot > 0),
    at INTEGER,
    seen_at INTEGER,
    PRIMARY KEY (project, outcome),
    CHECK ((day IS NULL) = (at IS NULL)),
    CHECK (slot IS NULL OR day IS NOT NULL),
    CHECK (day IS NOT NULL OR seen_at IS NOT NULL)
) WITHOUT ROWID;
CREATE UNIQUE INDEX map_digest_receipts_slot ON map_digest_receipts(day, slot) WHERE slot IS NOT NULL;
"""

#: The trial of the map in a project: owned by project_map/trial.py — see the note there. `rules` and `batch` are fixed once they are
#: there, and go together when it is withdrawn. `begun` outlives them, so a trial that was begun again shows that.
_SCHEMA_V43 = """
CREATE TABLE map_pilots (
    project TEXT PRIMARY KEY REFERENCES map_projects(id),
    begun INTEGER NOT NULL CHECK (begun > 0),
    began_rev INTEGER,
    rules TEXT,
    batch TEXT,
    CHECK ((began_rev IS NULL) = (rules IS NULL)),
    CHECK (batch IS NULL OR rules IS NOT NULL)
) WITHOUT ROWID;
CREATE TRIGGER map_pilots_never_removed BEFORE DELETE ON map_pilots
BEGIN SELECT RAISE(ABORT, 'a trial is withdrawn, never removed'); END;
CREATE TRIGGER map_pilots_never_edited BEFORE UPDATE ON map_pilots
WHEN NEW.project <> OLD.project
  OR NEW.begun <> OLD.begun + (OLD.rules IS NULL AND NEW.rules IS NOT NULL)
  OR (OLD.rules IS NOT NULL AND NEW.rules IS NOT NULL AND (
    NEW.rules <> OLD.rules OR NEW.began_rev <> OLD.began_rev OR (OLD.batch IS NOT NULL AND NEW.batch IS NOT OLD.batch)
  ))
BEGIN SELECT RAISE(ABORT, 'the rules and the batch of a trial are never edited'); END;
"""

#: What a trial of the map collects: owned by project_map/metrics.py and, for the consent and the follow-ups, project_map/reply_sample.py
#: — see the notes there. THE FILE HOLDS WHO CONSENTED: no row goes in without a trial that is on, and no follow-up without the consent
#: to look at replies. To withdraw either removes what rested on it in the same write, and so does removing what a card quotes. No
#: column has words of anybody: a `kind` is one of five, and `reply` is a digest of which prompt it was.
_SCHEMA_V44 = """
CREATE TABLE map_trial_readings (
    project TEXT NOT NULL REFERENCES map_projects(id),
    press TEXT NOT NULL,
    record TEXT NOT NULL,
    place INTEGER NOT NULL CHECK (place > 0),
    view TEXT NOT NULL,
    sampled INTEGER NOT NULL CHECK (sampled IN (0, 1)),
    seconds INTEGER NOT NULL CHECK (seconds >= 0),
    opens INTEGER NOT NULL CHECK (opens >= 0),
    chosen_after INTEGER CHECK (chosen_after BETWEEN 0 AND seconds),
    at INTEGER NOT NULL,
    PRIMARY KEY (project, press),
    CHECK (sampled = 0 OR place = 1)
) WITHOUT ROWID;
CREATE UNIQUE INDEX map_trial_readings_place ON map_trial_readings(project, record, place);
CREATE TABLE map_trial_ratings (
    project TEXT NOT NULL REFERENCES map_projects(id),
    press TEXT NOT NULL,
    record TEXT NOT NULL,
    place INTEGER NOT NULL CHECK (place > 0),
    rating TEXT,
    changed INTEGER CHECK (changed IN (0, 1)),
    at INTEGER NOT NULL,
    PRIMARY KEY (project, press)
) WITHOUT ROWID;
CREATE UNIQUE INDEX map_trial_ratings_place ON map_trial_ratings(project, record, place);
CREATE TABLE map_trial_consents (
    project TEXT PRIMARY KEY REFERENCES map_projects(id),
    token TEXT NOT NULL,
    since INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE map_trial_followups (
    project TEXT NOT NULL REFERENCES map_projects(id),
    card TEXT NOT NULL,
    drawn_at INTEGER NOT NULL,
    kind TEXT CHECK (kind IN ('continuation', 'doubt', 'correction', 'direction', 'unknown')),
    reply TEXT,
    between_turns INTEGER CHECK (between_turns >= 0),
    rules INTEGER,
    PRIMARY KEY (project, card),
    CHECK ((kind IS NULL) = (reply IS NULL) AND (kind IS NULL) = (between_turns IS NULL) AND (kind IS NULL) = (rules IS NULL))
) WITHOUT ROWID;
CREATE TRIGGER map_trial_readings_consented BEFORE INSERT ON map_trial_readings
WHEN NOT EXISTS (SELECT 1 FROM map_pilots WHERE project = NEW.project AND rules IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'nothing is collected without a trial'); END;
CREATE TRIGGER map_trial_ratings_consented BEFORE INSERT ON map_trial_ratings
WHEN NOT EXISTS (SELECT 1 FROM map_pilots WHERE project = NEW.project AND rules IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'nothing is collected without a trial'); END;
CREATE TRIGGER map_trial_consents_consented BEFORE INSERT ON map_trial_consents
WHEN NOT EXISTS (SELECT 1 FROM map_pilots WHERE project = NEW.project AND rules IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'nothing is collected without a trial'); END;
CREATE TRIGGER map_trial_followups_consented BEFORE INSERT ON map_trial_followups
WHEN NOT EXISTS (SELECT 1 FROM map_trial_consents WHERE project = NEW.project)
BEGIN SELECT RAISE(ABORT, 'no reply is looked at without consent'); END;
CREATE TRIGGER map_trial_withdrawn AFTER UPDATE ON map_pilots WHEN NEW.rules IS NULL
BEGIN
    DELETE FROM map_trial_readings WHERE project = NEW.project;
    DELETE FROM map_trial_ratings WHERE project = NEW.project;
    DELETE FROM map_trial_consents WHERE project = NEW.project;
END;
CREATE TRIGGER map_trial_consent_withdrawn AFTER DELETE ON map_trial_consents
BEGIN DELETE FROM map_trial_followups WHERE project = OLD.project; END;
CREATE TRIGGER map_trial_source_removed AFTER DELETE ON map_quotes
BEGIN
    DELETE FROM map_trial_followups WHERE project = OLD.project
      AND card = (SELECT subject FROM map_events WHERE project = OLD.project AND rev = OLD.rev);
END;
"""

#: Which steps of a project are in the comparison of worker briefs, and which side each got: owned by project_map/assignment.py — see
#: the note there. THE FILE HOLDS THE CONSENT: no comparison without a trial that is on, and no step without a comparison that is on. To
#: withdraw the trial removes both in the same write. Ids and paths are all that is kept, never words of the map.
_SCHEMA_V45 = """
CREATE TABLE map_brief_comparisons (
    project TEXT PRIMARY KEY REFERENCES map_projects(id),
    since INTEGER NOT NULL,
    stopped_at INTEGER
) WITHOUT ROWID;
CREATE TABLE map_brief_assignments (
    seq INTEGER PRIMARY KEY,
    project TEXT NOT NULL REFERENCES map_projects(id),
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    arm TEXT NOT NULL CHECK (arm IN ('brief', 'excerpt', 'no_match', 'failed')),
    rev INTEGER,
    evidence TEXT NOT NULL,
    at INTEGER NOT NULL,
    CHECK ((arm = 'failed') = (rev IS NULL)),
    CHECK ((arm IN ('brief', 'excerpt')) = (evidence <> '[]'))
);
CREATE UNIQUE INDEX map_brief_assignments_step ON map_brief_assignments(run_id, step_id);
CREATE INDEX map_brief_assignments_project ON map_brief_assignments(project, arm, seq);
CREATE TRIGGER map_brief_comparisons_consented BEFORE INSERT ON map_brief_comparisons
WHEN NOT EXISTS (SELECT 1 FROM map_pilots WHERE project = NEW.project AND rules IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'no briefs are compared without a trial'); END;
CREATE TRIGGER map_brief_assignments_consented BEFORE INSERT ON map_brief_assignments
WHEN NOT EXISTS (SELECT 1 FROM map_brief_comparisons WHERE project = NEW.project AND stopped_at IS NULL)
BEGIN SELECT RAISE(ABORT, 'no step is drawn without consent'); END;
CREATE TRIGGER map_brief_assignments_made_once BEFORE UPDATE ON map_brief_assignments
BEGIN SELECT RAISE(ABORT, 'the side of a step never changes'); END;
CREATE TRIGGER map_brief_assignments_go_together BEFORE DELETE ON map_brief_assignments
WHEN EXISTS (SELECT 1 FROM map_brief_comparisons WHERE project = OLD.project)
BEGIN SELECT RAISE(ABORT, 'a step leaves only with the whole comparison'); END;
CREATE TRIGGER map_brief_comparisons_removed AFTER DELETE ON map_brief_comparisons
BEGIN DELETE FROM map_brief_assignments WHERE project = OLD.project; END;
CREATE TRIGGER map_brief_comparisons_withdrawn AFTER UPDATE ON map_pilots WHEN NEW.rules IS NULL
BEGIN DELETE FROM map_brief_comparisons WHERE project = NEW.project; END;
"""

#: First delivery and first CLI lookup per step, removed with its assignment. Owned by project_map/brief.py.
_SCHEMA_V46 = """
CREATE TABLE map_brief_exposures (
    assignment INTEGER NOT NULL REFERENCES map_brief_assignments(seq) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('delivery', 'lookup')),
    at INTEGER NOT NULL,
    PRIMARY KEY (assignment, kind)
) WITHOUT ROWID;
"""

#: V46 never measured its deliveries. Leave their sizes unknown and require a size from the next delivery on.
_SCHEMA_V47 = """
ALTER TABLE map_brief_exposures ADD COLUMN bytes INTEGER
    CHECK (bytes IS NULL OR (kind = 'delivery' AND typeof(bytes) = 'integer' AND bytes BETWEEN 1 AND 800));
CREATE TRIGGER map_brief_delivery_size BEFORE INSERT ON map_brief_exposures
WHEN NEW.kind = 'delivery' AND NEW.bytes IS NULL
BEGIN SELECT RAISE(ABORT, 'a delivery needs its size'); END;
CREATE TRIGGER map_brief_delivery_size_kept BEFORE UPDATE OF kind, bytes ON map_brief_exposures
WHEN NEW.kind = 'delivery' AND NEW.bytes IS NULL AND (OLD.kind <> 'delivery' OR OLD.bytes IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'a delivery needs its size'); END;
"""

#: Automatic reviews, one row for each pull request that was opened while they ran: owned by auto_reviews.py — see the note there.
#: `repo` is in lower case, for the unique index is what keeps a pull request at one review. A row in state `bound` says the rest
#: through its audit, so the two can never disagree, and the triggers hold what must be true whatever the code above them does: a
#: pull request that was skipped, or whose review was sent, is settled for good. One whose attempt ended unsent may wait again.
#: `at` is when the row last moved. `seat` is what was copied of the session while it was live, as JSON (auto_reviews.py § A SEAT), so
#: that a restart loses none. It names places on this machine, so the triggers drop it once nothing will read it: the row was
#: skipped, its review was sent and is over, or the operator cancelled that review. `auto_review_switch` has when they were last
#: switched on (NULL: they are off), and `auto_review_limit` the operator's own number a day.
#:
#: `review_audits.pull` is the link of the pull request an audit is of, for the findings it makes: once the session is closed
#: nothing else says which repository a `pr-<number>` was in. `fix_jobs.held_for` has the reasons of the wire's `held` that came
#: after V28, whose CHECK takes four words and cannot be changed: it names none, so a new one needs no rung. A job has one of the
#: two, and only while it is queued. An older bridge moves and holds jobs without a word of `held_for`: a CHECK would refuse it
#: every one, and its queue would stand still, so a trigger clears the column instead. `start_now` is when the operator said that a
#: job waits for no pull request (`start_now` of fixes.ts).
_SCHEMA_V48 = """
CREATE TABLE auto_reviews (
    seq INTEGER PRIMARY KEY,
    repo TEXT NOT NULL CHECK (repo = lower(repo)),
    number INTEGER NOT NULL CHECK (number > 0),
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    lineage TEXT NOT NULL,
    opened_at REAL NOT NULL,
    seen_at REAL NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('waiting', 'bound', 'skipped')),
    reason TEXT CHECK (reason IN (
        'docs_only', 'reviewed', 'cancelled', 'session_gone', 'unsupported', 'no_evidence', 'too_large', 'too_old', 'day_full',
        'closed', 'gave_up'
    )),
    audit TEXT REFERENCES review_audits(id),
    tries INTEGER NOT NULL DEFAULT 0 CHECK (tries >= 0),
    at REAL NOT NULL,
    seat TEXT CHECK (seat IS NULL OR json_valid(seat)),
    CHECK ((reason IS NOT NULL) = (state = 'skipped')),
    CHECK ((audit IS NOT NULL) = (state = 'bound'))
);
CREATE UNIQUE INDEX auto_reviews_pull ON auto_reviews(repo, number);
CREATE UNIQUE INDEX auto_reviews_audit ON auto_reviews(audit) WHERE audit IS NOT NULL;
CREATE INDEX auto_reviews_state ON auto_reviews(state, seq);
CREATE TABLE auto_review_switch (
    one INTEGER PRIMARY KEY CHECK (one = 1),
    since REAL
);
CREATE TABLE auto_review_limit (
    one INTEGER PRIMARY KEY CHECK (one = 1),
    a_day INTEGER NOT NULL CHECK (a_day BETWEEN 1 AND 200)
);
CREATE TRIGGER auto_reviews_never_removed BEFORE DELETE ON auto_reviews
BEGIN SELECT RAISE(ABORT, 'an automatic review is never removed'); END;
CREATE TRIGGER auto_reviews_pull_fixed BEFORE UPDATE OF seq, repo, number, opened_at, seen_at ON auto_reviews
BEGIN SELECT RAISE(ABORT, 'an automatic review stays of its pull request'); END;
CREATE TRIGGER auto_reviews_skipped_once BEFORE UPDATE OF url, title, lineage, state, reason, audit, tries, at ON auto_reviews
WHEN OLD.state = 'skipped'
BEGIN SELECT RAISE(ABORT, 'a skipped pull request stays skipped'); END;
CREATE TRIGGER auto_reviews_sent_once BEFORE UPDATE OF url, title, lineage, state, reason, audit, tries, at ON auto_reviews
WHEN OLD.state = 'bound' AND EXISTS (
    SELECT 1 FROM review_audits WHERE id = OLD.audit AND (sent_at IS NOT NULL OR state IN ('reserved', 'running'))
)
BEGIN SELECT RAISE(ABORT, 'a pull request whose review was sent gets no other'); END;
CREATE TRIGGER auto_reviews_skipped_seat AFTER UPDATE OF state ON auto_reviews WHEN NEW.state = 'skipped' AND NEW.seat IS NOT NULL
BEGIN UPDATE auto_reviews SET seat = NULL WHERE seq = NEW.seq; END;
CREATE TRIGGER auto_reviews_over_seat AFTER UPDATE OF state ON review_audits
WHEN NEW.ended_at IS NOT NULL AND (NEW.sent_at IS NOT NULL OR NEW.reason = 'cancelled')
BEGIN UPDATE auto_reviews SET seat = NULL WHERE audit = NEW.id AND seat IS NOT NULL; END;
ALTER TABLE review_audits ADD COLUMN pull TEXT CHECK (pull IS NULL OR scope = 'pull_request');
CREATE TRIGGER review_audits_pull_once BEFORE UPDATE OF pull ON review_audits
WHEN OLD.pull IS NOT NULL AND NEW.pull IS NOT OLD.pull
BEGIN SELECT RAISE(ABORT, 'an audit stays of its pull request'); END;
ALTER TABLE fix_jobs ADD COLUMN held_for TEXT;
CREATE TRIGGER fix_jobs_held_for_gives_way AFTER UPDATE ON fix_jobs
WHEN NEW.held_for IS NOT NULL AND (NEW.state <> 'queued' OR NEW.held IS NOT NULL)
BEGIN UPDATE fix_jobs SET held_for = NULL WHERE seq = NEW.seq; END;
ALTER TABLE fix_jobs ADD COLUMN start_now REAL;
"""

#: The features of a project, each with the id and the place that it keeps for good, and every version of the operator's list of them:
#: owned by project_map/features.py — see the note there.
_SCHEMA_V49 = """
CREATE TABLE map_features (
    project TEXT NOT NULL REFERENCES map_projects(id),
    id TEXT NOT NULL,
    slot INTEGER NOT NULL CHECK (slot > 0),
    PRIMARY KEY (project, id)
) WITHOUT ROWID;
CREATE UNIQUE INDEX map_features_slot ON map_features(project, slot);
CREATE TRIGGER map_features_never_removed BEFORE DELETE ON map_features
BEGIN SELECT RAISE(ABORT, 'the place of a feature is never given away'); END;
CREATE TRIGGER map_features_never_moved BEFORE UPDATE ON map_features
BEGIN SELECT RAISE(ABORT, 'a feature keeps its id and its place'); END;
CREATE TABLE map_feature_versions (
    project TEXT NOT NULL REFERENCES map_projects(id),
    version INTEGER NOT NULL CHECK (version > 0),
    at INTEGER NOT NULL,
    press TEXT NOT NULL,
    asked TEXT NOT NULL,
    rules TEXT NOT NULL,
    PRIMARY KEY (project, version)
);
CREATE UNIQUE INDEX map_feature_versions_press ON map_feature_versions(project, press);
CREATE TRIGGER map_feature_versions_never_removed BEFORE DELETE ON map_feature_versions
BEGIN SELECT RAISE(ABORT, 'a version of the features is never removed'); END;
CREATE TRIGGER map_feature_versions_never_edited BEFORE UPDATE ON map_feature_versions
BEGIN SELECT RAISE(ABORT, 'a version of the features is never edited'); END;
"""

#: Operator corrections live apart from the map index: owned by project_map/hints.py — see the note there.
_SCHEMA_V50 = """
CREATE TABLE map_link_events (
    project TEXT NOT NULL REFERENCES map_projects(id),
    event INTEGER NOT NULL,
    at INTEGER NOT NULL,
    press TEXT NOT NULL,
    asked TEXT NOT NULL,
    link TEXT NOT NULL,
    from_id TEXT NOT NULL,
    to_id TEXT NOT NULL,
    basis TEXT NOT NULL,
    map_rev INTEGER NOT NULL,
    previous INTEGER NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('confirm','reject','hide','undo')),
    PRIMARY KEY (project, event),
    UNIQUE (project, press),
    UNIQUE (project, link, previous)
);
CREATE TRIGGER map_link_keep BEFORE DELETE ON map_link_events
BEGIN SELECT RAISE(ABORT, 'a link correction is never removed'); END;
CREATE TRIGGER map_link_preserve BEFORE UPDATE ON map_link_events
BEGIN SELECT RAISE(ABORT, 'a link correction is never edited'); END;
"""

#: The operator's links never move the map revision: owned by project_map/ideas.py — see the note there.
_SCHEMA_V51 = """
CREATE TABLE map_idea_links (
    event INTEGER PRIMARY KEY,
    action TEXT NOT NULL CHECK (action IN ('linked', 'removed')),
    project TEXT NOT NULL REFERENCES map_projects(id),
    idea TEXT NOT NULL,
    target TEXT NOT NULL,
    at INTEGER NOT NULL,
    press TEXT NOT NULL,
    asked TEXT NOT NULL,
    UNIQUE (project, press)
);
CREATE INDEX map_idea_links_pair ON map_idea_links(project, idea, target, event);
CREATE TRIGGER map_idea_links_keep BEFORE DELETE ON map_idea_links
BEGIN SELECT RAISE(ABORT, 'an idea link event is never removed'); END;
CREATE TRIGGER map_idea_links_preserve BEFORE UPDATE ON map_idea_links
BEGIN SELECT RAISE(ABORT, 'an idea link event is never edited'); END;
"""

#: A message from one session to another, keyed by its `typed_queue` id: owned by session_tell.py — see the note there. The
#: line's own row says what became of it (pane_typist.py § SUBMITTED), so nothing here repeats that. `press` is the sender's
#: name for one send and `asked` the target as it was written, so that a send repeated is answered once; `code` is why one was
#: refused, NULL for one that was queued, and a refused press may be tried again. `text` is the whole message, and `file` the
#: name of the file that carried one too long for a line. `times`: how often the same was refused, for its newest row stands for
#: all of them. `session_tell_presses` has the further names of a message: each press that repeated it. Limits are counted here
#: by lineage, so that no restart or rename resets them: a row that a limit still counts is not pruned.
_SCHEMA_V52 = """
CREATE TABLE session_tells (
    id INTEGER PRIMARY KEY,
    press TEXT NOT NULL,
    asked TEXT NOT NULL,
    at REAL NOT NULL,
    sender_lineage TEXT NOT NULL,
    sender_session TEXT NOT NULL,
    target_lineage TEXT NOT NULL,
    target_session TEXT NOT NULL,
    text TEXT NOT NULL,
    gist TEXT,
    file TEXT,
    code TEXT,
    times INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE session_tell_presses (
    sender_lineage TEXT NOT NULL,
    press TEXT NOT NULL,
    asked TEXT NOT NULL,
    tell INTEGER NOT NULL,
    PRIMARY KEY (sender_lineage, press)
);
CREATE INDEX session_tell_presses_tell ON session_tell_presses(tell);
CREATE UNIQUE INDEX session_tells_press ON session_tells(sender_lineage, press) WHERE code IS NULL;
CREATE INDEX session_tells_sender ON session_tells(sender_lineage, at);
CREATE INDEX session_tells_target ON session_tells(target_lineage, at);
CREATE INDEX session_tells_at ON session_tells(at);
"""

#: Aggregate counts only. A run's opt-in and pending comparison live in memory (lead/shadow.py).
_SCHEMA_V53 = """
CREATE TABLE lead_shadow_counts (
    metric TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
"""

#: What the operator erased from the map: owned by project_map/store.py (`erase_text`) — see the note there. `map_erasures` has no word
#: of what it was, only digests to know it again by: `digest` of all of it and `begins` of how it begins (erased.py). THE ONE EXCEPTION
#: TO "NEVER EDITED" IS IN THE FILE: a row of `map_erasing` is there only inside the transaction of an erase, and with it the words of a
#: row may change. Its place, its time, who said it and the press that made it may not, with or without.
_SCHEMA_V54 = """
CREATE TABLE map_erasures (
    project TEXT NOT NULL REFERENCES map_projects(id),
    number INTEGER NOT NULL CHECK (number > 0),
    at INTEGER NOT NULL,
    press TEXT NOT NULL,
    asked TEXT NOT NULL,
    salt TEXT NOT NULL,
    digest TEXT NOT NULL,
    tokens INTEGER NOT NULL CHECK (tokens > 0),
    opens INTEGER NOT NULL,
    begins TEXT NOT NULL,
    everywhere INTEGER NOT NULL CHECK (everywhere IN (0, 1)),
    places INTEGER NOT NULL CHECK (places > 0),
    cleaned INTEGER NOT NULL DEFAULT 0 CHECK (cleaned IN (0, 1)),
    PRIMARY KEY (project, number),
    UNIQUE (project, press)
) WITHOUT ROWID;
CREATE INDEX map_erasures_owed ON map_erasures(cleaned) WHERE cleaned = 0;
CREATE TRIGGER map_erasures_never_removed BEFORE DELETE ON map_erasures
BEGIN SELECT RAISE(ABORT, 'an erase is never undone'); END;
CREATE TRIGGER map_erasures_never_edited BEFORE UPDATE ON map_erasures
WHEN NEW.project <> OLD.project OR NEW.number <> OLD.number OR NEW.at <> OLD.at OR NEW.press <> OLD.press OR NEW.asked <> OLD.asked
    OR NEW.salt <> OLD.salt OR NEW.digest <> OLD.digest OR NEW.tokens <> OLD.tokens OR NEW.opens <> OLD.opens
    OR NEW.begins <> OLD.begins
    OR NEW.everywhere <> OLD.everywhere
    OR NEW.places <> OLD.places OR NEW.cleaned < OLD.cleaned
BEGIN SELECT RAISE(ABORT, 'an erase is never edited'); END;
CREATE TABLE map_erased_refs (
    project TEXT NOT NULL,
    number INTEGER NOT NULL,
    ref TEXT NOT NULL,
    spared INTEGER NOT NULL CHECK (spared IN (0, 1)),
    PRIMARY KEY (project, number, ref),
    FOREIGN KEY (project, number) REFERENCES map_erasures(project, number)
) WITHOUT ROWID;
CREATE TABLE map_erasing (
    project TEXT PRIMARY KEY,
    number INTEGER NOT NULL
) WITHOUT ROWID;
DROP TRIGGER map_events_never_edited;
CREATE TRIGGER map_events_never_edited BEFORE UPDATE ON map_events
WHEN NOT EXISTS (SELECT 1 FROM map_erasing WHERE project = OLD.project)
    OR NEW.project <> OLD.project OR NEW.rev <> OLD.rev OR NEW.subject <> OLD.subject OR NEW.kind <> OLD.kind
    OR NEW.observed_at <> OLD.observed_at OR NEW.producer <> OLD.producer OR NEW.press IS NOT OLD.press
    OR NEW.asked IS NOT OLD.asked OR NEW.said <> OLD.said
BEGIN SELECT RAISE(ABORT, 'an event of the map is never edited'); END;
DROP TRIGGER map_quotes_never_edited;
CREATE TRIGGER map_quotes_never_edited BEFORE UPDATE ON map_quotes
WHEN NOT EXISTS (SELECT 1 FROM map_erasing WHERE project = OLD.project) OR NEW.project <> OLD.project OR NEW.rev <> OLD.rev
BEGIN SELECT RAISE(ABORT, 'a quote is removed, never edited'); END;
DROP TRIGGER map_feature_versions_never_edited;
CREATE TRIGGER map_feature_versions_never_edited BEFORE UPDATE ON map_feature_versions
WHEN NOT EXISTS (SELECT 1 FROM map_erasing WHERE project = OLD.project)
    OR NEW.project <> OLD.project OR NEW.version <> OLD.version OR NEW.at <> OLD.at OR NEW.press <> OLD.press OR NEW.asked <> OLD.asked
BEGIN SELECT RAISE(ABORT, 'a version of the features is never edited'); END;
DROP TRIGGER map_link_preserve;
CREATE TRIGGER map_link_preserve BEFORE UPDATE ON map_link_events
WHEN NOT EXISTS (SELECT 1 FROM map_erasing WHERE project = OLD.project)
    OR NEW.project <> OLD.project OR NEW.event <> OLD.event OR NEW.at <> OLD.at OR NEW.press <> OLD.press OR NEW.asked <> OLD.asked
    OR NEW.from_id <> OLD.from_id OR NEW.to_id <> OLD.to_id OR NEW.basis <> OLD.basis OR NEW.map_rev <> OLD.map_rev
    OR NEW.previous <> OLD.previous OR NEW.action <> OLD.action
BEGIN SELECT RAISE(ABORT, 'a link correction is never edited'); END;
"""

MIGRATIONS: tuple[str, ...] = (
    _SCHEMA_V1,
    _SCHEMA_V2,
    _SCHEMA_V3,
    _SCHEMA_V4,
    _SCHEMA_V5,
    _SCHEMA_V6,
    _SCHEMA_V7,
    _SCHEMA_V8,
    _SCHEMA_V9,
    _SCHEMA_V10,
    _SCHEMA_V11,
    _SCHEMA_V12,
    _SCHEMA_V13,
    _SCHEMA_V14,
    _SCHEMA_V15,
    _SCHEMA_V16,
    _SCHEMA_V17,
    _SCHEMA_V18,
    _SCHEMA_V19,
    _SCHEMA_V20,
    _SCHEMA_V21,
    _SCHEMA_V22,
    _SCHEMA_V23,
    _SCHEMA_V24,
    _SCHEMA_V25,
    _SCHEMA_V26,
    _SCHEMA_V27,
    _SCHEMA_V28,
    _SCHEMA_V29,
    _SCHEMA_V30,
    _SCHEMA_V31,
    _SCHEMA_V32,
    _SCHEMA_V33,
    _SCHEMA_V34,
    _SCHEMA_V35,
    _SCHEMA_V36,
    _SCHEMA_V37,
    _SCHEMA_V38,
    _SCHEMA_V39,
    _SCHEMA_V40,
    _SCHEMA_V41,
    _SCHEMA_V42,
    _SCHEMA_V43,
    _SCHEMA_V44,
    _SCHEMA_V45,
    _SCHEMA_V46,
    _SCHEMA_V47,
    _SCHEMA_V48,
    _SCHEMA_V49,
    _SCHEMA_V50,
    _SCHEMA_V51,
    _SCHEMA_V52,
    _SCHEMA_V53,
    _SCHEMA_V54,
)
SCHEMA_VERSION = len(MIGRATIONS)


def resolve_rack_db_path() -> Path:
    env = os.environ.get(PATH_ENV)
    return Path(env) if env else paths.store_dir("rack") / DB_NAME


#: Seconds a connection waits on another one's lock before it is refused.
BUSY_TIMEOUT = 5.0
#: And how long `compact` waits for another program, in seconds.
COMPACT_WAIT = 0.25

#: Connections kept between operations. More operations than this at once open their own and close them.
KEPT_MAX = 8


def _wal(conn: sqlite3.Connection) -> None:
    """Switch the file to WAL, waiting out another opener the way the busy timeout would.

    On a fresh file the switch needs every other connection gone, and SQLite answers it BUSY at once rather than
    through the busy handler: two openers of a new file (the bridge and a CLI) failed one of them with "database is
    locked". Once the file is WAL (it stays so) the pragma is a no-op read and never waits.
    """
    deadline = time.monotonic() + BUSY_TIMEOUT
    delay = 0.005
    while True:
        try:
            conn.execute("PRAGMA journal_mode = WAL").fetchall()
            return
        except sqlite3.OperationalError as error:
            if "locked" not in str(error) or time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.1)


def _statements(script: str) -> Iterator[str]:
    """A rung's statements, split where SQLite itself says one is complete (a `;` in a string or comment is not)."""
    pending = ""
    for piece in script.split(";"):
        pending += piece + ";"
        if sqlite3.complete_statement(pending):
            if pending.strip(" \n\t;"):
                yield pending
            pending = ""
    if pending.strip(" \n\t;"):
        raise ValueError(f"an incomplete statement ends a migration: {pending.strip()[:60]!r}")


def _roll_back(conn: sqlite3.Connection) -> None:
    """End a transaction that failed. SQLite has ended some itself, one on a full disk above all, and a ROLLBACK of none would
    be the error the caller sees in place of the real one."""
    if conn.in_transaction:
        conn.execute("ROLLBACK")


def migrate(conn: sqlite3.Connection) -> None:
    """Every rung the file lacks, in ONE `BEGIN IMMEDIATE` transaction with the version bumps inside it.

    The version is read again under the write lock: two connections opening a fresh file at once (the bridge and a
    CLI, two processes; two RackDb objects in one) would otherwise both read 0 and both run rung 1, and the loser
    fails on a table the winner made. The lock makes the second wait and then find nothing to do. A rung that fails
    rolls the whole climb back, leaving the file as it was. Not `executescript`: it commits an open transaction first.
    """
    if conn.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for step in range(version, SCHEMA_VERSION):
            for statement in _statements(MIGRATIONS[step]):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {step + 1}")
        conn.execute("COMMIT")
    except BaseException:
        _roll_back(conn)
        raise


def where(*wanted: tuple[str, Any]) -> tuple[str, tuple[Any, ...]]:
    """A paged read's WHERE, with its leading space, and its arguments. Each clause holds one `?`; one whose value is None is
    left out. The clauses are the caller's own SQL, never a request's."""
    held = [(clause, value) for clause, value in wanted if value is not None]
    text = f" WHERE {' AND '.join(clause for clause, _ in held)}" if held else ""
    return text, tuple(value for _, value in held)


#: The SQL function that a watching trigger calls.
_MOVED = "rack_moved"


class _Kept(sqlite3.Connection):
    """A connection the next operation can have (module note, § KEPT CONNECTIONS)."""

    def __init__(self, *args: Any, **options: Any) -> None:
        super().__init__(*args, **options)
        self._cursors: weakref.WeakSet[sqlite3.Cursor] = weakref.WeakSet()
        self.watched = False
        self._moved = False

    def watch(self, triggers: Callable[[str], Iterable[str]]) -> None:
        """Have this connection's own triggers (module note, § WATCHED WRITES), once. Outside a transaction."""
        self.watched = True
        self.create_function(_MOVED, 0, self._note_moved)
        for statement in triggers(_MOVED):
            self.execute(statement)

    def _note_moved(self) -> None:
        self._moved = True

    def take_moved(self) -> bool:
        """Did a watched value move since the last look?"""
        moved, self._moved = self._moved, False
        return moved

    def cursor(self, factory: Callable[[sqlite3.Connection], Any] | None = None) -> Any:
        cursor = super().cursor(factory or sqlite3.Cursor)
        self._cursors.add(cursor)
        return cursor

    def execute(self, *args: Any) -> sqlite3.Cursor:
        """sqlite3's own makes its cursor without calling `cursor()`, so `settle` would never see it."""
        return self.cursor().execute(*args)

    def settle(self) -> None:
        """End what the operation left open, as closing the connection would."""
        for cursor in list(self._cursors):
            cursor.close()
        self._cursors.clear()
        if self.in_transaction:
            self.rollback()


#: The file a connection was opened on: its device and inode.
_FileId = tuple[int, int]


def _close_all(kept: list[tuple[_FileId, sqlite3.Connection]]) -> None:
    while kept:
        kept.pop()[1].close()


class RackDb:
    """The file. `read()` for a query, `write()` for a transaction; each has a connection to itself."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._ready = False
        self._kept: list[tuple[_FileId, sqlite3.Connection]] = []
        self._kept_lock = threading.Lock()
        self._watch: tuple[Callable[[str], Iterable[str]], Callable[[], None]] | None = None
        weakref.finalize(self, _close_all, self._kept)

    def _open(self) -> sqlite3.Connection:
        if not self._ready:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                # Only a file that is not there yet: closing a descriptor of one SQLite has open drops its locks.
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
            except FileExistsError:
                pass
        conn = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT, isolation_level=None, factory=_Kept, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        _wal(conn)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA wal_autocheckpoint = 1")
        if not self._ready:
            with self._lock:
                migrate(conn)
                for suffix in ("", "-wal", "-shm"):
                    side = Path(str(self.path) + suffix)
                    if side.exists():
                        side.chmod(0o600)
                self._ready = True
        return conn

    def _file_id(self) -> _FileId | None:
        try:
            found = os.stat(self.path)
        except OSError:
            return None
        return found.st_dev, found.st_ino

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """A connection nobody else has, kept again only when the operation ended well."""
        current = self._file_id()
        conn: sqlite3.Connection | None = None
        while conn is None:
            with self._kept_lock:
                held = self._kept.pop() if self._kept else None
            if held is None:
                conn = self._open()
                current = self._file_id()
            elif held[0] == current:
                conn = held[1]
            else:
                held[1].close()
        keep = False
        try:
            yield conn
            if isinstance(conn, _Kept):
                conn.settle()
                keep = current is not None
        finally:
            if keep and current is not None:
                with self._kept_lock:
                    keep = len(self._kept) < KEPT_MAX
                    if keep:
                        self._kept.append((current, conn))
            if not keep:
                conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as conn:
            yield conn

    def compact(self) -> None:
        """Make the file again with only what its tables hold, and empty the write-ahead log. Afterwards no byte of what was removed or
        changed before is in either. It copies the whole file, needs as much room again, and nobody writes meanwhile. Raises
        `sqlite3.OperationalError` when another connection is in the way or the disk is full. The file is whole then, and not clean. It waits
        for the other one no longer than COMPACT_WAIT, because every writer waits for it."""
        with self._lock, self._connection() as conn:
            conn.execute(f"PRAGMA busy_timeout = {int(COMPACT_WAIT * 1000)}")
            try:
                conn.execute("VACUUM")
                if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                    raise sqlite3.OperationalError("database is locked")
            finally:
                conn.execute(f"PRAGMA busy_timeout = {int(BUSY_TIMEOUT * 1000)}")

    def watch(self, triggers: Callable[[str], Iterable[str]], changed: Callable[[], None]) -> None:
        """Call `changed` after each commit that ran one of `triggers` (module note, § WATCHED WRITES), with no lock of this
        class held. The writer may hold its own, so `changed` only tells: it never reads what was written. One watcher: a
        second takes the first one's place, so call it before the first write."""
        self._watch = (triggers, changed)

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """One transaction: committed when the block returns, rolled back when it raises."""
        watch, moved = self._watch, False
        with self._lock, self._connection() as conn:
            if watch is not None and isinstance(conn, _Kept):
                if not conn.watched:
                    conn.watch(watch[0])
                conn.take_moved()  # what a transaction that was rolled back left
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                _roll_back(conn)
                raise
            moved = isinstance(conn, _Kept) and conn.take_moved()
        if watch is not None and moved:
            watch[1]()
