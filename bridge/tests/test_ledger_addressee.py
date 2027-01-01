"""Who a judged turn was for (ledger/addressee.py), and the rack marker a paste wraps (ledger/relay.py)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from tldrack.fixes.engine import FIRST_LINE
from tldrack.ledger.addressee import AGENT, OPERATOR, AddresseeIndex, Addressees, addressee_of, addressees, worker_sessions
from tldrack.ledger.laya_links import link_laya_decisions
from tldrack.ledger.relay import mark_relayed_prompts, rack_tag
from tldrack.ledger.store import connect
from tldrack.open_work import decide_state
from tldrack.rack_db import RackDb

from test_laya_links import add_decision, add_file, add_message

NOW = float(int(time.time()) - 86_400)
WORKER = "5e551011-0000-4000-8000-00000000b001"
LEAD = "5e551011-0000-4000-8000-00000000b002"
MINE = "5e551011-0000-4000-8000-00000000b003"
BRIEF = '<pasted_content id="7e89">\n<lead-message from="lead-x" run="R1" step="S1"/> Build the export retry fix.'


@pytest.mark.parametrize(
    ("text", "tag"),
    [
        ("<lead-message from=x/> go", "<lead-message"),
        ("  <rack-wake run=R1/>", "<rack-wake"),
        ('<pasted_content id="942b">\n<lead-message from=x/> long brief', "<lead-message"),
        ("<pasted_content id='1'><rack-wake/>", "<rack-wake"),
        ('<session-message from="rs-dev-b" id="5f2c"/> the port moved', "<session-message"),
        ('<pasted_content id="7">\n<session-message from="rs-dev-b" id="5f2c"/> a long one', "<session-message"),
        ('why did I get <session-message from="rs-dev-b" id="5f2c"/>?', None),
        ('<pasted_content id="1">\nplease read <lead-message from=x/> in this log', None),  # quoted, not typed
        ("an operator prompt about <lead-message tags", None),
        (None, None),
    ],
)
def test_rack_tag_unwraps_one_paste(text, tag):
    assert rack_tag(text) == tag


@pytest.mark.parametrize(
    ("origin", "who"),
    [
        ("human", OPERATOR),
        ("command", OPERATOR),
        ("peer", AGENT),
        ("relay", AGENT),
        ("task", None),
        ("parent", None),
        (None, None),
    ],
)
def test_addressee_of(origin, who):
    assert addressee_of(origin) == who


def opener_of(turns: list[tuple[str, str, str]]) -> str:
    return turns[0][1]


def judged(conn, file_id: int, conversation: str, turns: list[tuple[str, str, str]]) -> list[str]:
    """One conversation of `(origin, opener, closing)` turns, each closing judged by Laya; the decision ids."""
    start = NOW + 1_000 * file_id  # distinct starts: files sharing one are a resume chain (laya_links.thread_files)
    add_file(conn, file_id, conversation, start, start + 100 * len(turns), first_prompt=opener_of(turns))
    ids = []
    for idx, (origin, opener, closing) in enumerate(turns):
        at = start + 100 * idx
        conn.execute("INSERT INTO turns (file_id, idx, origin, prompt_ts) VALUES (?, ?, ?, ?)", (file_id, idx, origin, at))
        role = {"task": "machine", "peer": "peer"}.get(origin, "human")
        add_message(conn, file_id, 10 * idx, at, role, opener, turn=idx)
        add_message(conn, file_id, 10 * idx + 1, at + 5, "agent", closing, turn=idx)
        ids.append(add_decision(conn, at + 6, decide_state(closing), conversation=conversation))
    return ids


@pytest.fixture
def ledger(tmp_path: Path):
    root = tmp_path / "ledger"
    conn = connect(root)
    worker = judged(
        conn,
        1,
        WORKER,
        [
            ("relay", BRIEF, "Step S1 is ready on its branch."),
            ("task", "<task-notification>tests done</task-notification>", "Tests pass; waiting on the lead."),
            ("human", "why is this taking so long?", "The suite is slow; it is nearly done."),
        ],
    )
    lead = judged(
        conn, 2, LEAD, [("human", "lead the plan", "Spawned S1."), ("relay", "<rack-wake run=R1/>", "S1 closed: merge?")]
    )
    mine = judged(conn, 3, MINE, [("command", "/effort", "Effort is high."), ("peer", "<teammate-message/>", "Sent it.")])
    link_laya_decisions(conn, NOW + 10_000)
    conn.commit()
    conn.close()
    return root, worker, lead, mine


def test_every_linked_verdict_gets_the_addressee_of_the_prompt_that_opened_its_turn(ledger):
    root, worker, lead, mine = ledger
    conn = connect(root, readonly=True)
    found = addressees(conn)
    conn.close()
    # The worker answers its lead, and a task turn inherits that; the operator stepping in is theirs again.
    assert [found[d] for d in worker] == [AGENT, AGENT, OPERATOR]
    # A LEAD answers the operator's own prompt; woken by the rack ("S1 closed"), it works its run's loop.
    assert [found[d] for d in lead] == [OPERATOR, AGENT]
    assert [found[d] for d in mine] == [OPERATOR, AGENT]


@pytest.mark.parametrize(("origin", "wrapper"), [("relay", ""), ("peer", '<pasted_content id="1">\n')])
def test_a_fix_answers_the_operator_until_another_agent_takes_over(tmp_path, origin, wrapper):
    root = tmp_path / "ledger"
    conn = connect(root)
    ids = judged(
        conn,
        1,
        MINE,
        [
            (origin, wrapper + FIRST_LINE, "I opened the pull request."),
            ("task", "<task-notification>checks finished</task-notification>", "One check still needs your decision."),
            ("relay", BRIEF, "I sent the result to the lead."),
            ("peer", "Please explain <rack-fix/> in the log.", "I explained it."),
            ("human", "Did the check pass?", "Yes."),
        ],
    )
    link_laya_decisions(conn, NOW + 10_000)
    conn.commit()
    conn.close()
    index = AddresseeIndex(lambda: root)()
    assert [index.of(d) for d in ids] == [OPERATOR, OPERATOR, AGENT, AGENT, OPERATOR]


def test_the_index_rereads_only_after_a_write_and_falls_back_to_worker_sessions(ledger, tmp_path):
    root, worker, _lead, mine = ledger
    names = {"now": ["wt-step"]}
    index = AddresseeIndex(lambda: root, workers=lambda: names["now"])
    first = index()
    assert isinstance(first, Addressees) and index() is first  # nothing changed: the same answer
    assert first.of(worker[0]) == AGENT and first.of(mine[0]) == OPERATOR
    # Not linked yet (the next ingest will): a LEAD worker's session says agent, anyone else's is unknown.
    assert first.of("20991231T000000-unlinked", "wt-step") == AGENT
    assert first.of("20991231T000000-unlinked", "vc-1") is None
    names["now"] = []
    assert index() is not first and index().of("20991231T000000-unlinked", "wt-step") is None

    def broken():
        raise OSError("rack db gone")

    assert AddresseeIndex(lambda: root, workers=broken)().of(worker[0]) == AGENT  # the ledger still answers
    assert AddresseeIndex(lambda: None)() is None
    assert AddresseeIndex(lambda: tmp_path / "no-ledger")() is None


def test_worker_sessions_reads_every_step_worker_and_never_creates_the_file(tmp_path):
    path = tmp_path / "rack" / "rack.sqlite"
    assert worker_sessions(path) == frozenset() and not path.exists()
    db = RackDb(path)
    with db.write() as conn:
        conn.execute(
            "INSERT INTO lead_runs (id, title, lead_identity, state, created_at, parallel_max, spawn_cap) "
            "VALUES ('R1', 't', 'L', 'open', 0, 2, 4)"
        )
        for step, session in (("S1", "wt-a"), ("S2", None)):
            conn.execute(
                "INSERT INTO lead_steps (run_id, step_id, ord, title, brief, kind, lane, after, state, worker_session) "
                "VALUES ('R1', ?, 0, 't', 'b', 'change', 'l', '[]', 'working', ?)",
                (step, session),
            )
    assert worker_sessions(path) == frozenset({"wt-a"})


def test_a_pasted_lead_message_is_marked_machine_typed(tmp_path: Path):
    """Claude Code folds a long typed line into a paste: the marker after the wrapper is still the rack's."""
    conn = connect(tmp_path / "ledger")
    add_file(conn, 1, WORKER, NOW, NOW + 10)
    for idx, text in enumerate((BRIEF, '<pasted_content id="2">\nmy own long paste of a log')):
        conn.execute("INSERT INTO turns (file_id, idx, origin, prompt_ts) VALUES (1, ?, 'human', ?)", (idx, NOW + idx))
        conn.execute(
            "INSERT INTO events (file_id, ts, actor, kind, turn_idx, text) VALUES (1, ?, 'human', 'prompt', ?, ?)",
            (NOW + idx, idx, text),
        )
    assert mark_relayed_prompts(conn) == 1
    assert [row[0] for row in conn.execute("SELECT origin FROM turns ORDER BY idx")] == ["relay", "human"]
    assert [row[0] for row in conn.execute("SELECT actor FROM events ORDER BY ts")] == ["machine", "human"]
    conn.close()
