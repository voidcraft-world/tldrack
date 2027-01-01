"""What a trial of the map collects (`project_map/metrics.py`, `reply_sample.py`, `trial_routes.py`): the exchange that the browser reads
too, what is kept with which consent, what takes it away, and that nobody else is told.

The turns really run in the rack of `test_map_card_links.py` (`Talk`), and the ledger is the one that `ledger/ingest.py` makes of their
transcript, so what an agent typed is known the way it is on a real rack. What makes a batch is `test_map_trial.py`'s."""

import ast
import copy
import json
import re
import shutil
import sqlite3
import threading
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from test_map_card_links import OTHER, Talk, iso
from test_map_routes import KITES, OPERATOR, PAGE
from test_map_run_sources import MERGED, PR
from test_memory_routes import PANE_OF
from test_turn_result import CONVERSATION, uuid

from tldrack import transcript
from tldrack.features import PROJECT_MAP
from tldrack.ledger import reader
from tldrack.ledger.store import DB_NAME, connect, ledger_dir
from tldrack.project_map import metrics, reply_sample, trial, trial_routes, wire
from tldrack.project_map.reply_sample import kind_of
from tldrack.rack_db import RackDb

REPO = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((REPO / "schemas/tests/fixtures/map-trial.json").read_text(encoding="utf-8"))
EXCHANGE = {step["note"]: step for step in FIXTURE["exchange"]}
TABLES = ("map_trial_readings", "map_trial_ratings", "map_trial_consents", "map_trial_followups")
#: Words that only the operator's later reply has.
WORDS = "walrus-varnish"


# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────────


def check_reply(op, status, reply):
    return trial_routes.OPS[op].check(reply) if status == 200 else wire.check_error_reply(reply)


def checked(case):
    step = EXCHANGE[case["step"]]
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
        return trial_routes.check_trial_request(root["it"])
    return check_reply(step["request"]["op"], step["status"], root["it"])


@pytest.mark.parametrize("step", FIXTURE["exchange"], ids=lambda step: step["note"])
def test_reads_the_exchange(step):
    assert trial_routes.check_trial_request(copy.deepcopy(step["request"])) == step["request"]
    assert check_reply(step["request"]["op"], step["status"], copy.deepcopy(step["reply"])) == step["reply"]
    assert step["status"] == (200 if "code" not in step["reply"] else wire.MAP_REFUSALS[step["reply"]["code"]])


@pytest.mark.parametrize("case", FIXTURE["accepted"], ids=lambda case: case["why"])
def test_accepts(case):
    assert checked(case)


@pytest.mark.parametrize("case", FIXTURE["refused"], ids=lambda case: case["why"])
def test_refuses_at_the_same_place(case):
    with pytest.raises(wire.MapInvalid) as refused:
        checked(case)
    assert refused.value.at == case["refused_at"]


# ── A rack ────────────────────────────────────────────────────────────────────────────────────────────────────────


class Trial(Talk):
    """The operator's page on a rack whose turns run, and where every turn that may be drawn is."""

    presses = 0

    def asks(self, op, *, status=200, headers=OPERATOR, session=None, project=None, **asked):
        body = {"op": op, "project": project or self.project, **asked}
        response, text = self.rack.call("POST", "/map", body, pane=PANE_OF.get(session or ""), headers=headers)
        assert response.status == status, text
        assert response.getheader("Cache-Control") == "no-store"
        reply = json.loads(text)
        check_reply(op, status, copy.deepcopy(reply))
        return reply

    def refuses(self, code, op, **more):
        reply = self.asks(op, status=wire.MAP_REFUSALS[code], **more)
        assert reply["code"] == code, reply

    def press(self):
        self.presses += 1
        return f"press-{self.presses:08d}"

    def reads(self, case, view="card", *, begun=1, **more):
        said = {"press": self.press(), "seconds": 60, "opens": 1, "chosen_after": None, **more}
        return self.asks("record_exposure", begun=begun, case=case, view=view, **said)

    def rates(self, record, rating="useful", changed=None, *, begun=1, **more):
        return self.asks(
            "rate_result",
            **{"begun": begun, "press": self.press(), "record": record, "rating": rating, "changed": changed, **more},
        )

    def consents(self):
        self.asks("begin_trial")
        self.asks("allow_replies", on=True)

    def looks(self, **more):
        return self.asks("sample_followup", **{"begun": 1, **more})

    def says(self, text, *, ends=True, **more):
        """A turn that left no card, opened by `text`."""
        self.clock.now += 60
        self.turn(run=False, text=text)
        self.answers("Done.")
        if ends:
            self.ends()

    def table(self, name):
        with self.map.store.db.read() as conn:
            return [dict(row) for row in conn.execute(f"SELECT * FROM {name}")]

    def kinds(self):
        return {row["card"]: row["kind"] for row in self.table("map_trial_followups")}

    def collected(self):
        return sum(len(self.table(name)) for name in TABLES)

    def kept(self):
        return self.asks("trial")["kept"]

    def batch(self):
        """Three decisions and a quiet case, with the map on."""
        for number in (1, 2, 3):
            look, build = f"S{number}0", f"S{number}1"
            self.report(look, f"Found {number}.", f"Look into {number}")
            self.step(build, f"Build {number}")
            self.ask(f"Which way for {number}?", look, build, answer="Left" if number < 3 else None)
            self.clock.now += 60
            self.merges(build, number)
        self.step("S9", "Tidy the shelf")
        self.merges("S9", 9)
        return self.asks("begin_trial")

    def merges(self, step, number):
        url, head = PR.replace("/7", f"/{number}"), f"{number:040x}"
        self.close(step, {**MERGED, "pr": number, "url": url, "head": head}, claim=head)


@pytest.fixture
def rack(tmp_path, monkeypatch):
    monkeypatch.setattr(reply_sample, "ONE_IN", 1)
    built = Trial(tmp_path, monkeypatch)
    transcript.configure_transcript_roots([str(tmp_path / ".claude-a")])
    yield built
    transcript.configure_transcript_roots(())
    built.httpd.shutdown()
    built.httpd.server_close()


# ── Nothing without a consent ─────────────────────────────────────────────────────────────────────────────────────


def test_nothing_is_collected_before_a_trial_or_after_it(rack):
    card = rack.leaves()
    rack.says("Are you sure?")
    rack.index()
    before = rack.asks("trial")
    assert (before["begun"], before["rules"], before["batch"]) == (0, None, None)
    for begun in (1, 2):
        rack.refuses(
            "off",
            "record_exposure",
            begun=begun,
            press=rack.press(),
            case=card,
            view="card",
            seconds=1,
            opens=0,
            chosen_after=None,
        )
        rack.refuses("off", "rate_result", begun=begun, press=rack.press(), record=card, rating="useful", changed=None)
        rack.refuses("off", "sample_followup", begun=begun)
        rack.refuses("off", "allow_replies", on=True)
        assert rack.collected() == 0
        if begun == 1:
            rack.asks("begin_trial")
            rack.asks("withdraw_trial")
    after = rack.asks("trial")
    assert after == {**before, "begun": 1}


def test_the_file_itself_takes_no_row_without_the_consent(rack):
    rows = {
        "map_trial_readings": ("p", "result-000000000001", 1, "card", 0, 1, 0, None, 1),
        "map_trial_ratings": ("p", "result-000000000001", 1, "useful", None, 1),
        "map_trial_consents": ("t", 1),
        "map_trial_followups": ("result-000000000001", 1, None, None, None, None),
    }

    def insert(name):
        said = (rack.project, *rows[name])
        with rack.map.store.db.write() as conn:
            conn.execute(f"INSERT INTO {name} VALUES ({', '.join('?' * len(said))})", said)

    for name in TABLES:
        with pytest.raises(sqlite3.IntegrityError):
            insert(name)
    rack.asks("begin_trial")
    with pytest.raises(sqlite3.IntegrityError):
        insert("map_trial_followups")
    for name in TABLES:
        insert(name)
    rack.asks("withdraw_trial")
    assert rack.collected() == 0


def test_to_begin_a_trial_is_no_consent_to_look_at_replies(rack, monkeypatch):
    rack.asks("begin_trial")
    rack.leaves()
    rack.says("Are you sure?")
    rack.index()
    monkeypatch.setattr(reply_sample, "open_ledger", lambda _call: pytest.fail("the ledger was opened"))
    rack.refuses("off", "sample_followup", begun=1)
    assert rack.asks("trial")["replies_since"] is None and rack.table("map_trial_followups") == []


@pytest.mark.parametrize("op", trial_routes.MAP_TRIAL_OPS)
def test_only_the_operator_may_ask_and_no_pane_is_told_even_with_the_secret(rack, op):
    more = next(step["request"] for step in FIXTURE["exchange"] if step["request"]["op"] == op)
    more = {name: value for name, value in more.items() if name not in ("op", "project")}
    rack.refuses("not_operator", op, headers=PAGE, **more)
    rack.refuses("not_operator", op, headers=None, session="rs-dev-a", **more)
    rack.refuses("not_operator", op, headers=OPERATOR, session="rs-dev-a", **more)
    assert rack.collected() == 0 and rack.asks("trial")["begun"] == 0


def test_what_is_taken_back_goes_also_in_a_project_that_is_off_or_moved(rack):
    rack.consents()
    card = rack.leaves()
    rack.says("Are you sure?")
    rack.index()
    rack.looks()
    rack.operate({"op": "configure", "project": rack.project, "if_rev": 1, "label": None, "enabled": False})
    rack.refuses("off", "sample_followup", begun=1)
    rack.refuses("off", "allow_replies", on=True)
    assert rack.kinds() == {card: "doubt"}
    assert rack.asks("allow_replies", on=False) == {"ok": True, "since": None}
    assert rack.table("map_trial_followups") == rack.table("map_trial_consents") == []
    shutil.rmtree(rack.rows[0]["path"])
    assert rack.asks("withdraw_trial") == {"ok": True, "begun": 1}
    rack.refuses("unknown_project", "withdraw_trial", project="prj-00000000000f")


# ── A reading and a rating ────────────────────────────────────────────────────────────────────────────────────────


def test_a_reading_is_sampled_when_it_is_the_first_one_in_the_view_that_the_batch_gave(rack):
    order = rack.batch()["inventory"]["reading"]
    first, second, third = order[:3]
    other = next(view for view in trial.VIEWS if view != second["view"])
    assert rack.reads(first["case"], first["view"])["sampled"]
    again = rack.reads(first["case"], first["view"])
    assert (again["place"], again["sampled"]) == (2, False), "who has read a case knows how it ends"
    assert not rack.reads(second["case"], other)["sampled"]
    assert not rack.reads(second["case"], second["view"])["sampled"], "that came too late"
    assert rack.reads(third["case"], third["view"], seconds=140, opens=2, chosen_after=95)["sampled"]
    row = next(row for row in rack.table("map_trial_readings") if row["record"] == third["case"])
    assert (row["view"], row["seconds"], row["opens"], row["chosen_after"]) == (third["view"], 140, 2, 95)
    assert rack.kept() == {"readings": 5, "sampled": 2, "ratings": 0, "drawn": 0, "replied": 0}


def test_what_was_read_before_there_was_a_batch_is_never_sampled_later(rack):
    rack.asks("begin_trial")
    card = rack.leaves()
    assert not rack.reads(card)["sampled"]
    rack.refuses(
        "unknown_ref",
        "record_exposure",
        begun=1,
        press=rack.press(),
        case="result-00000000000f",
        view="card",
        seconds=1,
        opens=0,
        chosen_after=None,
    )
    rack.refuses("unknown_ref", "rate_result", begun=1, press=rack.press(), record="idea-00000000000f", rating=None, changed=None)


def test_a_press_that_is_sent_twice_counts_once_and_one_that_changed_is_refused(rack):
    rack.asks("begin_trial")
    card = rack.leaves()
    first = rack.reads(card, press="press-twice")
    assert rack.reads(card, press="press-twice") == {**first, "replayed": True}
    rack.refuses(
        "press_conflict",
        "record_exposure",
        begun=1,
        press="press-twice",
        case=card,
        view="card",
        seconds=61,
        opens=1,
        chosen_after=None,
    )
    assert not rack.rates(card, "missed", press="said-twice")["replayed"]
    assert rack.rates(card, "useful", True)["replayed"] is False
    assert rack.rates(card, "missed", press="said-twice")["replayed"], "late, and it changes nothing"
    rack.refuses("press_conflict", "rate_result", begun=1, press="said-twice", record=card, rating="useful", changed=None)
    with rack.map.store.db.read() as conn:
        assert [(each.rating, each.changed) for each in metrics.ratings_in(conn, rack.project)] == [("useful", True)]
        assert len(metrics.readings_in(conn, rack.project)) == 1


def test_what_was_not_said_stays_unsaid_and_a_rating_can_be_taken_back(rack):
    rack.asks("begin_trial")
    card = rack.leaves()

    def stands():
        with rack.map.store.db.read() as conn:
            return [(each.rating, each.changed) for each in metrics.ratings_in(conn, rack.project)]

    assert stands() == []
    rack.rates(card, None, False)
    assert stands() == [(None, False)]
    rack.rates(card, None, None)
    assert stands() == [] and rack.kept()["ratings"] == 0


def test_a_page_of_a_trial_that_is_over_adds_nothing_to_the_next_one(rack):
    rack.asks("begin_trial")
    card = rack.leaves()
    rack.reads(card)
    rack.asks("withdraw_trial")
    rack.asks("begin_trial")
    rack.refuses(
        "off", "record_exposure", begun=1, press=rack.press(), case=card, view="card", seconds=1, opens=0, chosen_after=None
    )
    rack.refuses("off", "rate_result", begun=1, press=rack.press(), record=card, rating="useful", changed=None)
    assert rack.collected() == 0
    assert rack.reads(card, begun=2)["place"] == 1


def test_a_full_trial_says_so_and_drops_nothing(rack, monkeypatch):
    monkeypatch.setattr(metrics, "ROWS_MAX", 2)
    rack.asks("begin_trial")
    card = rack.leaves()
    for _ in range(2):
        rack.reads(card)
        rack.rates(card)
    rack.refuses(
        "full", "record_exposure", begun=1, press=rack.press(), case=card, view="card", seconds=1, opens=0, chosen_after=None
    )
    rack.refuses("full", "rate_result", begun=1, press=rack.press(), record=card, rating="useful", changed=None)
    assert rack.collected() == 4


def test_a_trial_of_one_project_says_nothing_of_another(rack):
    kites = rack.enroll(KITES, "Kite shop")["id"]
    rack.consents()
    rack.reads(rack.leaves())
    assert rack.asks("trial", project=kites)["begun"] == 0
    rack.asks("begin_trial", project=kites)
    assert rack.asks("trial", project=kites)["kept"]["readings"] == 0
    rack.asks("withdraw_trial", project=kites)
    assert rack.kept()["readings"] == 1 and rack.asks("trial")["replies_since"] is not None


# ── What was typed after a turn ───────────────────────────────────────────────────────────────────────────────────


def test_the_next_thing_that_the_operator_typed_is_kept_as_one_word(rack):
    rack.consents()
    card = rack.leaves()
    rack.says(f"Are you sure about the {WORDS}?")
    rack.index()
    assert rack.looks() == {"ok": True, "coverage": {"state": "covered", "reason": None}, "drawn": 1, "new_replies": 1}
    (row,) = rack.table("map_trial_followups")
    assert (row["card"], row["kind"], row["between_turns"]) == (card, "doubt", 0)
    assert rack.looks()["new_replies"] == 0 and rack.table("map_trial_followups") == [row], "looked at twice, it is one"
    for path in (rack.map.store.db.path, Path(f"{rack.map.store.db.path}-wal")):
        assert not path.exists() or WORDS.encode() not in path.read_bytes()
    assert not any(WORDS in json.dumps(rack.asks(op)) for op in ("trial", "trial_batch"))


def test_silence_is_no_answer(rack):
    rack.consents()
    card = rack.leaves()
    rack.index()
    assert rack.looks()["drawn"] == 1
    rack.clock.now += 86400 * 30
    assert rack.looks() == {"ok": True, "coverage": {"state": "covered", "reason": None}, "drawn": 0, "new_replies": 0}
    assert rack.kinds() == {card: None}
    assert (rack.kept()["drawn"], rack.kept()["replied"]) == (1, 0)
    rack.says("Go on")
    rack.index()
    assert rack.looks()["new_replies"] == 1 and rack.kinds() == {card: "continuation"}


def test_what_a_machine_or_another_agent_opened_is_gone_over(rack):
    rack.consents()
    card = rack.leaves()
    rack.says("<task-notification>\n<status>completed</status>\n</task-notification>")
    rack.says('<teammate-message teammate_id="lead">No, that is wrong.</teammate-message>')
    rack.says('<lead-message from="lead-a"/> Are you sure?')
    rack.index()
    assert rack.looks()["drawn"] == 1 and rack.kinds() == {card: None}
    rack.says("Now test the hull")
    rack.index()
    rack.looks()
    (row,) = rack.table("map_trial_followups")
    assert (row["kind"], row["between_turns"]) == ("direction", 3)


def test_what_an_agent_typed_into_the_pane_is_not_the_operator_s(rack):
    """No marker says so: the ledger finds it in the transcript of the session that typed it."""
    rack.consents()
    card = rack.leaves()
    rack.says("No, that is wrong: wax the other hull first")
    typed = {
        "type": "tool_use",
        "id": "t1",
        "name": "Bash",
        "input": {"command": "tmux send-keys -t rs-dev-a 'No, that is wrong: wax the other hull first' Enter"},
    }
    at = iso(rack.clock.now - 31)
    opened = {
        "type": "user",
        "uuid": uuid(800),
        "sessionId": OTHER,
        "timestamp": at,
        "cwd": "/kites",
        "message": {"role": "user", "content": "Tell them"},
    }
    said = {
        "type": "assistant",
        "sessionId": OTHER,
        "timestamp": at,
        "message": {"id": "m800", "role": "assistant", "content": [typed]},
    }
    rack.append(opened, said, to=rack.transcript.with_name(f"{OTHER}.jsonl"))
    rack.index()
    rack.looks()
    assert rack.kinds() == {card: None}


def test_a_later_conversation_is_not_a_reply_even_when_it_opens_alike(rack):
    rack.consents()
    card = rack.leaves()
    copied = [json.loads(line) for line in rack.transcript.read_text(encoding="utf-8").splitlines()]
    for number, entry in enumerate(copied):
        entry.update(sessionId=OTHER, timestamp=iso(rack.clock.now + 600 + number))
        if "uuid" in entry:
            entry["uuid"] = uuid(900 + number)
    asks = {
        **copied[0],
        "uuid": uuid(950),
        "timestamp": iso(rack.clock.now + 900),
        "message": {"role": "user", "content": "No, that is wrong"},
    }
    rack.append(*copied, asks, to=rack.transcript.with_name(f"{OTHER}.jsonl"))
    rack.index()
    assert rack.looks()["drawn"] == 1 and rack.kinds() == {card: None}


def test_a_resume_copies_the_history_and_the_reply_in_it_counts_once(rack):
    rack.consents()
    card = rack.leaves()
    whole = rack.transcript.read_text(encoding="utf-8")
    resumed = rack.transcript.with_name(f"{OTHER}.jsonl")
    resumed.write_text(whole.replace(CONVERSATION, OTHER), encoding="utf-8")
    rack.clock.now += 60
    rack.turns += 1
    rack.transcript, first = resumed, rack.transcript
    rack.write("Are you sure?", rack.turns, sessionId=OTHER)
    rack.index()
    rack.looks()
    assert rack.kinds() == {card: "doubt"}, "it was typed in the resume, and the first file has no reply"
    # And it was copied once more, and the first one went on too, later.
    third = resumed.with_name(f"{OTHER[:-1]}3.jsonl")
    third.write_text(resumed.read_text(encoding="utf-8").replace(OTHER, third.stem), encoding="utf-8")
    rack.transcript = first
    rack.says("Go on")
    rack.index()
    assert rack.looks()["new_replies"] == 0
    assert rack.kinds() == {card: "doubt"} and rack.kept()["drawn"] == 1


def test_a_turn_from_before_the_consent_is_never_looked_at(rack):
    early = rack.leaves()
    rack.clock.now += 5
    rack.consents()
    rack.says("No, that is wrong")
    late = rack.leaves("Which paper holds")
    rack.index()
    rack.open(early)  # settles it, so the map learned something of it since
    assert rack.looks()["drawn"] == 1 and set(rack.kinds()) == {late}


def test_a_turn_that_runs_or_was_cut_off_is_not_drawn(rack):
    rack.consents()
    rack.leaves(over=False)
    rack.index()
    assert rack.looks()["drawn"] == 0
    rack.append(
        {
            "type": "user",
            "uuid": uuid(700),
            "sessionId": CONVERSATION,
            "timestamp": iso(rack.clock.now),
            "interruptedMessageId": "m1",
            "message": {"role": "user", "content": "[Request interrupted by user]"},
        }
    )
    rack.says("No, the other one")
    rack.index()
    assert rack.looks()["drawn"] == 0 and rack.kinds() == {}


def test_who_is_drawn_does_not_depend_on_how_often_one_presses_or_on_the_reply(rack, monkeypatch):
    monkeypatch.setattr(reply_sample, "ONE_IN", 2)
    rack.consents()
    cards = [rack.leaves(f"Hull {number}") for number in range(12)]
    rack.index()
    drawn = rack.looks()["drawn"]
    assert rack.looks()["drawn"] == rack.looks()["drawn"] == 0
    assert 0 < drawn < len(cards) and len(rack.kinds()) == drawn


def test_a_project_keeps_no_more_turns_than_it_may(rack, monkeypatch):
    monkeypatch.setattr(reply_sample, "SAMPLES_MAX", 2)
    rack.consents()
    for number in range(4):
        rack.leaves(f"Hull {number}")
    rack.index()
    assert rack.looks()["drawn"] == 2 and rack.looks()["drawn"] == 0


# ── The ledger ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_ledger_that_is_off_gives_nothing_and_takes_nothing(rack, monkeypatch):
    rack.consents()
    card = rack.leaves()
    rack.says("Are you sure?")
    rack.index()
    rack.looks()
    rack.leaves("Which paper holds")
    rack.index()
    off = object.__new__(type(rack.map))
    off.__dict__.update({**rack.map.__dict__, "ledger": lambda: None})
    monkeypatch.setattr(rack.handler.project_map, "rack", off)
    reply = rack.looks()
    assert (reply["coverage"]["state"], reply["drawn"], reply["new_replies"]) == ("unavailable", 0, 0)
    assert rack.kinds() == {card: "doubt"}


def test_a_ledger_that_is_busy_gives_nothing_and_takes_nothing(rack, monkeypatch):
    rack.consents()
    card = rack.leaves()
    rack.says("Are you sure?")
    rack.index()
    rack.looks()
    monkeypatch.setattr(reader, "_READ_SLOTS", threading.BoundedSemaphore(1))
    with reader.ledger_read(ledger_dir()):
        assert rack.looks()["coverage"] == {"state": "unavailable", "reason": "unreadable"}
        assert rack.kept()["replied"] == 1
    assert rack.kinds() == {card: "doubt"}


def test_a_ledger_in_the_middle_of_a_pass_is_not_read(rack):
    rack.consents()
    card = rack.leaves()
    rack.says("Are you sure?")
    rack.index()
    with closing(connect(ledger_dir())) as conn:
        conn.execute("INSERT INTO ingest_runs (started_at) VALUES (1)")
        conn.commit()
    reply = rack.looks()
    assert (reply["coverage"]["state"], reply["drawn"]) == ("unavailable", 0) and rack.kinds() == {}
    rack.index()
    assert rack.looks()["new_replies"] == 1 and rack.kinds() == {card: "doubt"}


def test_a_source_that_was_removed_takes_what_came_of_it(rack):
    rack.consents()
    cards = [rack.leaves(), rack.leaves("Which paper holds")]
    rack.says("Are you sure?")
    rack.index()
    rack.looks()
    assert rack.kinds() == {cards[0]: "unknown", cards[1]: "doubt"}
    with closing(connect(ledger_dir())) as conn:  # only the reply is gone
        conn.execute("DELETE FROM turns WHERE origin = 'human' AND idx = 2")
        conn.commit()
    assert rack.kept()["replied"] == 1, "a look at the page is enough"
    assert rack.kinds() == {cards[0]: "unknown", cards[1]: None}
    with closing(connect(ledger_dir())) as conn:
        conn.execute("DELETE FROM files")
        conn.commit()
    assert rack.kept()["drawn"] == 0 and rack.kinds() == {}


def test_a_ledger_that_was_removed_takes_all_of_it(rack):
    rack.consents()
    rack.leaves()
    rack.says("Are you sure?")
    rack.index()
    rack.looks()
    for path in ledger_dir().glob(f"{DB_NAME}*"):
        path.unlink()
    assert rack.kept()["drawn"] == 0 and rack.kinds() == {}


def test_a_card_whose_words_were_removed_takes_its_follow_up_in_the_same_write(rack):
    rack.consents()
    gone, stays = rack.leaves(), rack.leaves("Which paper holds")
    rack.says("Are you sure?")
    rack.index()
    rack.looks()
    rack.map.store.purge_quotes(rack.project, rack.card(gone)["card"]["evidence"][0])
    assert set(rack.kinds()) == {stays}
    assert rack.looks()["drawn"] == 0 and set(rack.kinds()) == {stays}, "and it is not drawn again"


# ── A consent that ends half way ──────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("end", ["allow_replies", "withdraw_trial", "the map", "the project", "again"])
@pytest.mark.parametrize("step", ["before the turn is opened", "after the reply was read"])
def test_a_consent_that_ends_during_a_look_keeps_nothing_of_it(rack, monkeypatch, end, step):
    rack.consents()
    rack.leaves()
    rack.says(f"Are you sure about the {WORDS}?")
    rack.index()
    ended, read = [], []

    def ends():
        if ended:
            return
        ended.append(end)
        if end == "the map":
            rack.rack.switches.save({"set": {PROJECT_MAP: False}})
        elif end == "the project":
            rack.map.store.change_project(rack.project, if_rev=1, enabled=False)
        elif end == "withdraw_trial":
            trial.withdraw_pilot(rack.map.store, rack.project)
        else:
            reply_sample.forbid_replies(rack.map.store, rack.project)
            if end == "again":
                reply_sample.allow_replies(rack.map.store, rack.project)

    find, opening = reply_sample._Look.again, reply_sample._opening

    def before(look, **more):
        if step == "before the turn is opened":
            ends()
        return find(look, **more)

    def after(conn, prompt):
        words = opening(conn, prompt)
        read.append(words)
        ends()
        return words

    monkeypatch.setattr(reply_sample._Look, "again", before)
    monkeypatch.setattr(reply_sample, "_opening", after)
    rack.refuses("off", "sample_followup", begun=1)
    assert ended and bool(read) == (step == "after the reply was read")
    assert all(kind is None for kind in rack.kinds().values())
    if end not in ("the map", "the project"):
        assert rack.kinds() == {}


# ── Nobody else is told ───────────────────────────────────────────────────────────────────────────────────────────


def importers(*names):
    """The modules of the rack that import one of these parts of the map."""
    found = set()
    for folder in ("bridge/tldrack", "plugins", "lab", "scripts"):
        for path in (REPO / folder).rglob("*.py"):
            if any(part in (".venv", "node_modules", "tests") for part in path.parts):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                named = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    named = [node.module, *(f"{node.module}.{each.name}" for each in node.names)]
                elif isinstance(node, ast.Import):
                    named = [each.name for each in node.names]
                if any(name == f"tldrack.project_map.{part}" for name in named for part in names):
                    found.add(path.name)
    return found


def test_only_the_trial_itself_imports_what_is_collected_or_names_its_tables():
    assert importers("metrics") == {"reply_sample.py", "trial_routes.py"}
    assert importers("reply_sample") == {"trial_routes.py"}
    assert importers("trial_routes") == {"routes.py"}
    naming = {
        path.name
        for folder in ("bridge/tldrack", "plugins", "lab", "scripts")
        for path in (REPO / folder).rglob("*.py")
        if not {".venv", "node_modules", "tests"} & set(path.parts) and re.search("map_trial_", path.read_text(encoding="utf-8"))
    }
    assert naming == {"rack_db.py", "metrics.py", "reply_sample.py"}


def test_nothing_else_of_the_rack_asks_for_the_samples_and_the_map_answers_the_same_bytes(rack, monkeypatch):
    rack.works_on()
    card = rack.leaves()
    rack.clock.now += 5

    def ledger():
        with closing(connect(ledger_dir(), readonly=True)) as conn:
            return list(conn.iterdump())

    def told():
        """What a worker, its LEAD, a page and everything that counts or exports can ask for."""
        answers = {}
        for session in ("rs-dev-a", None):
            for request in (
                {"op": "projects"},
                {"op": "runs", "project": rack.project},
                {"op": "select", "project": rack.project, "ref": card, "known_at": None},
                {"op": "card", "project": rack.project, "card": card},
                {"op": "history", "project": rack.project, "record": card, "limit": 10},
            ):
                headers = None if session else PAGE
                response, text = rack.rack.call("POST", "/map", request, pane=PANE_OF.get(session or ""), headers=headers)
                answers[session, request["op"]] = (response.status, text)
        for path in ("/snapshot", "/rack-metrics", "/stats", "/lead/state", "/missions", "/inbox", "/activity"):
            status = rack.rack.call("GET", path, None, headers=PAGE)[0].status
            assert status in ((200,) if path == "/snapshot" else (200, 503)), (
                path
            )  # 503: a store that this rack was built without
        answers["prompt"] = rack.hook("UserPromptSubmit", prompt="Fold a boat", **rack.prompt)
        return answers

    rack.consents()
    late = rack.leaves("Which paper holds")
    rack.says("Are you sure?")
    rack.index()
    told()  # the first look at a run is kept, so it is before both
    rev, before, kept = rack.map.store.read_as_of(rack.project).rev, told(), ledger()
    said, connection = [], RackDb._connection

    @contextmanager
    def traced(self):
        with connection(self) as conn:
            conn.set_trace_callback(said.append)
            yield conn

    rack.reads(card)
    rack.rates(card, "missed", True)
    rack.looks()
    assert rack.kinds() == {late: "doubt"} and rack.kept()["ratings"] == 1
    with monkeypatch.context() as watched:
        watched.setattr(RackDb, "_connection", traced)
        after = told()
    assert said and not [each for each in said if "map_trial_" in each or "map_pilots" in each]
    for name, answer in before.items():
        assert after[name] == answer, name
    assert rack.map.store.read_as_of(rack.project).rev == rev, "no reader of the map is told"
    assert ledger() == kept, "the ledger, which trains and exports, is only read"


def test_the_brief_of_a_worker_says_nothing_of_a_trial(rack):
    rack.works_on()

    def brief():
        response, text = rack.rack.call("POST", "/lead/brief", {}, pane=PANE_OF["rs-dev-a"])
        assert response.status == 200, text
        return json.loads(text)["text"]

    before = brief()
    assert "Fold the hulls" in before
    rack.consents()
    rack.rates(rack.leaves(), "missed", True)
    rack.says("Are you sure?")
    rack.index()
    assert rack.looks()["new_replies"] == 1
    assert brief() == before


# ── The kind ──────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "words, kind",
    [
        ("Go on", "continuation"),
        ("ok, looks good. Ship it!", "continuation"),
        ("Yes", "continuation"),
        ("Are you sure?", "doubt"),
        ("why is the hull wet", "doubt"),
        ("Did you actually test that on paper?", "doubt"),
        ("No, the other one", "correction"),
        ("That’s wrong: it leaks", "correction"),
        ("The bow still fails in the basin", "correction"),
        ("Now wax the hull and then test it", "unknown"),
        ("Add a second basin", "direction"),
        ("ok, can you please write the results down", "direction"),
        ("No, are you sure?", "unknown"),
        ("The sea is blue", "unknown"),
        ("/compact", "unknown"),
        ("", "unknown"),
        ("Gut, weiter so", "unknown"),
    ],
)
def test_a_kind_is_what_the_opening_fits_and_unknown_when_that_is_not_one(words, kind):
    assert kind_of(words) == kind
    assert kind_of(f'<pasted_content id="1">\n{words}') == kind
    assert kind_of(words, "command") == "unknown"
