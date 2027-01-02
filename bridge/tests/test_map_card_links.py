"""What a card rests on once it is opened: what settles it, the other cards of its conversation, and who may read what was said.

A turn is one that really runs in the rack of `test_turn_result.py`, and the session ledger is the one that `ledger/ingest.py` makes of
its transcript. The shapes are `schemas/tests/fixtures/map-cards.json`'s, which that file replays."""

import json
import shutil
import time

import pytest
from lead_fakes import H1, H2
from test_map_routes import BOATS, KITES, OPERATOR, PAGE
from test_map_run_sources import MERGED
from test_memory_routes import LINEAGES, PANE_OF
from test_turn_result import CONVERSATION, FIXTURE, Rack, uuid

from tldrack import transcript
from tldrack.ledger import reader
from tldrack.ledger.ingest import Root, ingest
from tldrack.ledger.store import connect, ledger_dir
from tldrack.project_map import card_links, cards, wire
from tldrack.project_map.ops import MapRack
from tldrack.project_map.routes import MapRoutes
from tldrack.project_map.store import MapRefused, MapStore

OTHER = "c0c0c0c0-0000-4000-8000-0000000000b2"
CHECKS = {"session": cards.check_session_reply, "words": cards.check_words_reply, "cards": cards.check_cards_reply}
CLOSING = "The narrow hull leaks at the bow."


def iso(at):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(at))


class Talk(Rack):
    """A rack whose turns are said in full, and a ledger to read them from."""

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.root = tmp_path

    def write(self, text, number, **more):
        super().write(text, number, timestamp=iso(self.clock.now), cwd="/boats", entrypoint="cli", promptSource="typed", **more)

    def append(self, *entries, to=None):
        with (to or self.transcript).open("a", encoding="utf-8") as file:
            file.writelines(json.dumps(entry) + "\n" for entry in entries)

    def answers(self, text=CLOSING):
        self.clock.now += 30
        said = {
            "id": f"m{self.turns}",
            "model": "claude-opus-5-5",
            "role": "assistant",
            "content": [{"type": "text", "text": text}],
        }
        self.append({"type": "assistant", "timestamp": iso(self.clock.now), "sessionId": CONVERSATION, "message": said})

    def ends(self):
        self.append({"type": "system", "subtype": "turn_duration", "timestamp": iso(self.clock.now), "sessionId": CONVERSATION})

    def leaves(self, title="Which hull floats longest", *, text="Fold a boat", over=True, **said):
        """A whole turn that leaves a card."""
        self.clock.now += 60
        self.turn(text=text)
        ref = self.send(title=title, press=f"card-{self.turns:016d}", **said)["card"]
        self.answers()
        if over:
            self.ends()
        self.hook("Stop", **self.prompt)
        return ref

    def codex_leaves(self, turn_id, session, conversation, *, closing=CLOSING):
        """The same of Codex, whose rollout names its turns."""
        self.clock.now += 60
        self.codex(turn_id, session, session_id=conversation)
        ref = self.send(session=session, press=f"card-{turn_id}-000000000")["card"]
        day = self.root / ".codex" / "sessions" / "2030" / "03" / "17"
        day.mkdir(parents=True, exist_ok=True)

        def row(kind, **payload):
            return {"timestamp": iso(self.clock.now), "type": kind, "payload": payload}

        def says(role, kind, text):
            return row("response_item", type="message", role=role, content=[{"type": kind, "text": text}])

        head = {"id": conversation, "cwd": "/kites", "cli_version": "0.165.0", "source": "cli", "thread_source": "user"}
        self.append(
            row("session_meta", **head),
            row("event_msg", type="task_started", turn_id=turn_id),
            says("user", "input_text", "Fold a boat"),
            says("assistant", "output_text", closing),
            row("event_msg", type="task_complete", turn_id=turn_id, last_agent_message=closing),
            to=day / f"rollout-2030-03-17T17-46-40-{conversation}.jsonl",
        )
        return ref

    def index(self):
        roots = [
            Root("claude", "claude-a", self.root / ".claude-a", ("projects",)),
            Root("codex", "codex", self.root / ".codex", ("sessions", "archived_sessions")),
        ]
        ingest(ledger_dir(), roots=roots, side=[], settle_seconds=0)

    def op(self, op, *, session=None, headers=None, status=200, project=None, **asked):
        body = {"op": op, "project": project or self.project, **asked}
        headers = headers if headers is not None else ({} if session else PAGE)
        response, text = self.rack.call("POST", "/map", body, pane=PANE_OF.get(session or ""), headers=headers)
        assert response.status == status, text
        return CHECKS[op](json.loads(text)) if status == 200 else json.loads(text)

    def open(self, ref, **more):
        return self.op("session", card=ref, **more)

    def ending(self, ref):
        return self.open(ref)["ending"]

    def waits(self, ref):
        ending = self.ending(ref)
        assert ending["standing"] == "provisional" == self.card(ref)["card"]["card"]["standing"]
        return ending["wait"]

    def list(self, **asked):
        blank = {"title": None, "evidence": None, "since": None, "until": None}
        return self.op("cards", **{**blank, **asked})

    def works_on(self, step="S1", kind="change"):
        self.step(step, "Fold the hulls", kind, session="rs-dev-a", lineage=LINEAGES["rs-dev-a"])


@pytest.fixture
def talk(tmp_path, monkeypatch):
    built = Talk(tmp_path, monkeypatch)
    transcript.configure_transcript_roots([str(tmp_path / ".claude-a")])
    yield built
    transcript.configure_transcript_roots(())
    built.httpd.shutdown()
    built.httpd.server_close()


# ── An ordinary turn ──────────────────────────────────────────────────────────────────────────────────────────────


def test_a_card_settles_once_the_ledger_has_the_end_of_its_turn(talk):
    ref = talk.leaves(over=False)
    before = talk.card(ref)["card"]
    assert talk.waits(ref) == "ledger", "there is no ledger yet"
    shutil.copy(talk.transcript, whole := talk.root / "whole.jsonl")
    talk.transcript.write_text("", encoding="utf-8")
    talk.index()
    assert talk.waits(ref) == "unindexed", "there is one, and it has not come to this turn"
    shutil.copy(whole, talk.transcript)
    talk.index()
    assert talk.waits(ref) == "turn", "a last message is not an end"
    ended_at = int(talk.clock.now)
    talk.ends()
    talk.clock.now += 600
    talk.index()
    reply = talk.open(ref)
    assert reply["ending"] == {"standing": "settled", "by": "turn", "source": before["evidence"][0], "wait": None, "doubt": None}
    assert (reply["turns"], reply["place"], reply["resumed"], reply["ended_at"]) == (1, 1, 0, ended_at)
    after = talk.card(ref)["card"]
    assert after["effective_at"] == ended_at == reply["source"]["effective_at"]
    assert after["proof"] == before["proof"] and after["evidence"] == before["evidence"], "it is a claim as before"
    assert {**after["card"], "standing": "provisional"} == before["card"] and after["outcome"] == before["outcome"]
    history = talk.ask_map({"op": "history", "project": talk.project, "record": ref, "limit": 10})["records"]
    assert [record["card"]["standing"] for record in history] == ["settled", "provisional"]
    events = talk.events()
    assert talk.ending(ref) == reply["ending"] and talk.events() == events, "a second look writes nothing"


def test_a_turn_that_another_one_followed_is_over(talk):
    first, second = talk.leaves(over=False), talk.leaves("Which paper holds", over=False)
    talk.index()
    assert talk.ending(first)["by"] == "turn" and talk.waits(second) == "turn"


def test_a_settled_card_is_no_longer_its_session_s_to_change(talk):
    ref = talk.leaves()
    talk.index()
    assert talk.ending(ref)["standing"] == "settled"
    talk.runs_command(**talk.prompt)
    talk.send(outcome="It sank after all.", press="card-0000000000000099", status=wire.MAP_REFUSALS["not_operator"])
    assert talk.card(ref)["card"]["outcome"] == FIXTURE["values"]["write_done"]["outcome"]


def test_a_resumed_conversation_is_one_and_counts_the_turns_that_left_nothing(talk):
    first = talk.leaves()
    talk.clock.now += 60
    talk.turn(run=False, text="And a small one")
    talk.answers()
    talk.ends()
    resumed = talk.transcript.with_name(f"{OTHER}.jsonl")
    # Each file names its own conversation, in what it copied too.
    resumed.write_text(talk.transcript.read_text(encoding="utf-8").replace(CONVERSATION, OTHER), encoding="utf-8")
    talk.transcript = resumed
    talk.clock.now += 60
    talk.turns += 1
    prompt = {"prompt_id": uuid(talk.turns, "9b9b9b9b"), "session_id": OTHER}
    talk.write("Go on", talk.turns, sessionId=OTHER)
    talk.hook("UserPromptSubmit", prompt="Go on", **prompt)
    talk.runs_command(**prompt)
    last = talk.send(title="Which paper holds", press="card-0000000000000050")["card"]
    talk.ends()
    talk.index()
    for ref, place in ((first, 1), (last, 3)):
        reply = talk.open(ref)
        assert (reply["turns"], reply["place"], reply["resumed"]) == (3, place, 1)
        assert [row["id"] for row in reply["cards"]] == [first, last], "both, in the order of their turns"


def test_a_conversation_that_only_opens_alike_is_another_one(talk):
    ref = talk.leaves()
    copied = [json.loads(line) for line in talk.transcript.read_text(encoding="utf-8").splitlines()]
    for number, entry in enumerate(copied):
        entry.update(sessionId=OTHER, timestamp=iso(talk.clock.now + 600 + number))
        if "uuid" in entry:
            entry["uuid"] = uuid(900 + number)
    talk.append(*copied, to=talk.transcript.with_name(f"{OTHER}.jsonl"))
    talk.index()
    reply = talk.open(ref)
    assert (reply["turns"], reply["resumed"]) == (1, 0) and [row["id"] for row in reply["cards"]] == [ref]


def test_two_projects_whose_turns_end_with_the_same_words_keep_their_own_cards(talk):
    kites = talk.enroll(KITES, "Kite shop")["id"]
    boat, kite = talk.leaves(), talk.codex_leaves("t-kite-1", "rs-dev-b", OTHER)
    talk.index()
    of_kite = talk.open(kite, project=kites)
    assert of_kite["ending"]["by"] == "turn" and of_kite["project"]["id"] == kites
    assert of_kite["source"]["locator"] == {"kind": "turn", "conversation": OTHER, "turn": "t-kite-1"}
    assert [row["id"] for row in of_kite["cards"]] == [kite]
    assert [row["id"] for row in talk.open(boat)["cards"]] == [boat]
    talk.op("session", card=kite, status=wire.MAP_REFUSALS["unknown_ref"])
    talk.open(kite, session="rs-dev-a", project=kites, status=wire.MAP_REFUSALS["unknown_project"])


def test_a_conversation_that_went_on_in_another_project_does_not_name_its_card_there(talk):
    kites = talk.enroll(KITES, "Kite shop")["id"]
    boat = talk.leaves()
    talk.live["rs-dev-a"]["cwd"] = talk.rows[1]["path"]
    talk.clock.now += 60
    talk.turn(run=False, text="Now a kite")
    talk.runs_command(cwd=talk.rows[1]["path"], **talk.prompt)
    kite = talk.send(title="Which kite flies", press="card-0000000000000060")["card"]
    talk.ends()
    talk.index()
    assert [row["id"] for row in talk.open(boat)["cards"]] == [boat]
    reply = talk.open(kite, project=kites)
    assert [row["id"] for row in reply["cards"]] == [kite] and reply["turns"] == 2


# ── The ledger cannot say ─────────────────────────────────────────────────────────────────────────────────────────


def test_a_ledger_that_cannot_be_read_leaves_the_card_as_it_is_and_says_so(talk, monkeypatch):
    ref = talk.leaves()
    talk.index()
    with monkeypatch.context() as broken:

        def busy(_root):
            raise reader.LedgerBusy(reader.LEDGER_BUSY)

        broken.setattr(card_links, "ledger_read", busy)
        reply = talk.open(ref)
    assert (reply["coverage"], reply["ending"]["wait"]) == ({"state": "unavailable", "reason": "unreadable"}, "ledger")
    assert (reply["place"], [row["id"] for row in reply["cards"]]) == (None, [ref])
    assert talk.ending(ref)["standing"] == "settled"


def test_a_ledger_from_before_turns_had_ids_guesses_nothing(talk):
    ref = talk.leaves()
    talk.index()
    with connect(ledger_dir()) as conn:
        conn.execute("UPDATE turns SET turn_id = NULL, ended = NULL")
    assert talk.waits(ref) == "unindexed"
    with connect(ledger_dir()) as conn:
        conn.execute("ALTER TABLE turns DROP COLUMN turn_id")
    reply = talk.open(ref)
    assert (reply["coverage"]["reason"], reply["ending"]["wait"]) == ("not_checked", "ledger")


# ── A step ────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_report_with_no_commit_settles_its_card_and_a_later_change_of_it_is_a_doubt(talk):
    talk.works_on(kind="report")
    ref = talk.leaves()
    talk.index()
    assert talk.waits(ref) == "step", "its turn is over, and its step is not"
    talk.runs.save_report(talk.run_id, "S1", "What was found.", talk.folder)
    talk.close("S1", claim=None, delivered="report")
    ending = talk.ending(ref)
    card = talk.card(ref)["card"]
    assert ending["by"] == "report" and card["evidence"][-1] == ending["source"] and card["proof"]["kind"] == "claim"
    path = talk.folder / "S1.md"
    path.write_text("Something else.", encoding="utf-8")
    assert talk.ending(ref) == {**ending, "doubt": "changed"}
    assert talk.card(ref)["card"] == card, "the card is as it was"
    path.unlink()
    assert talk.ending(ref) is None, "a deleted report takes the words of its card along (store.py)"
    gone = talk.card(ref)["card"]
    assert (gone["title"], gone["evidence"], gone["proof"]) == (card["title"], card["evidence"], card["proof"])
    assert [gone[name] for name in ("card", "outcome", "limits", "scope")] == [None] * 4


def test_a_card_waits_while_its_step_closed_on_an_open_pull_request(talk):
    talk.works_on()
    ref = talk.leaves()
    talk.close("S1", merge="open")
    assert talk.waits(ref) == "open_pr"
    talk.runs.update_step(talk.run_id, "S1", merged={"at": talk.clock.now, **MERGED})
    ending = talk.ending(ref)
    assert ending["by"] == "merge" and ending["doubt"] is None
    run = talk.select(talk.project, talk.run_ref(talk.project))["records"]
    assert ref in {record["id"] for record in run}, "it is still on the page of its run"


@pytest.mark.parametrize(
    ("claimed", "about", "wait"),
    [(H1, H1, "other_commit"), (H2, H1, "other_commit"), (H2, H2, None), (H2, "d" * 40, None), (H2, None, None)],
)
def test_a_pull_request_that_moved_on_settles_only_a_card_of_the_commit_that_was_merged(talk, claimed, about, wait):
    talk.works_on()
    scope = {"paths": ["folds/hull.md"], "revision": about, "conditions": None}
    ref = talk.leaves(scope=scope)
    talk.close("S1", {**MERGED, "head": H2}, claim=claimed)
    ending = talk.ending(ref)
    assert ending["wait"] == wait and (ending["by"] == "merge") == (wait is None)


def test_a_step_that_came_to_nothing_settles_nothing(talk):
    talk.works_on()
    ref = talk.leaves()
    talk.close("S1", merge="unknown")
    assert talk.waits(ref) == "unproven"
    talk.runs.update_step(talk.run_id, "S1", state="abandoned")
    assert talk.waits(ref) == "abandoned"


def test_a_card_of_a_step_that_somebody_else_took_over_is_of_its_turn(talk):
    talk.works_on()
    ref = talk.leaves()
    talk.runs.update_step(talk.run_id, "S1", worker_lineage=LINEAGES["rs-dev-b"])
    talk.close("S1", MERGED)
    talk.index()
    assert talk.ending(ref)["by"] == "turn", "the merge is another worker's"


def test_a_step_that_a_card_only_cites_does_not_settle_it(talk):
    talk.step("S1", "Fold the hulls", session="rs-dev-b", lineage=LINEAGES["rs-dev-b"])
    talk.close("S1", MERGED)
    cited = wire.source_id(talk.project, {"kind": "step", "run": talk.run_id, "step": "S1"})
    ref = talk.leaves(evidence=[cited], over=False)
    talk.index()
    assert talk.waits(ref) == "turn"
    talk.ends()
    talk.index()
    assert talk.ending(ref)["by"] == "turn"


def test_a_card_that_its_turn_wrote_again_meanwhile_is_left_alone(talk, monkeypatch):
    ref = talk.leaves()
    talk.index()
    find = card_links.find_thread

    def writes_first(call, locator):
        found = find(call, locator)
        monkeypatch.setattr(card_links, "find_thread", find)
        talk.runs_command(**talk.prompt)
        talk.send(outcome="It sank after all.", press="card-0000000000000098")
        return found

    monkeypatch.setattr(card_links, "find_thread", writes_first)
    assert talk.ending(ref)["standing"] == "provisional"
    assert talk.card(ref)["card"]["card"]["standing"] == "provisional"
    assert talk.ending(ref)["standing"] == "settled"


def test_a_run_that_cannot_be_read_neither_settles_a_card_nor_takes_a_settled_one_back(talk, monkeypatch):
    talk.works_on(kind="report")
    ref = talk.leaves()
    with monkeypatch.context() as broken:
        broken.setattr(card_links, "open_run", lambda *_args: None)
        assert talk.waits(ref) == "unread"
    talk.runs.save_report(talk.run_id, "S1", "What was found.", talk.folder)
    talk.close("S1", claim=None, delivered="report")
    ending = talk.ending(ref)
    with monkeypatch.context() as broken:
        broken.setattr(card_links, "open_run", lambda *_args: None)
        assert talk.ending(ref) == {**ending, "doubt": "unreadable"}


def test_a_map_with_no_room_leaves_the_card_open_and_says_so(talk, monkeypatch):
    ref = talk.leaves()
    talk.index()
    with monkeypatch.context() as full:

        def refuses(*_args, **_more):
            raise MapRefused("full", "The map is full.")

        full.setattr(MapStore, "append_events", refuses)
        assert talk.waits(ref) == "full"
    assert talk.ending(ref)["standing"] == "settled"


# ── The tree, and what is kept over a restart ─────────────────────────────────────────────────────────────────────


def test_an_ordinary_session_has_its_tree_after_a_restart(talk):
    ref = talk.leaves()
    talk.index()
    source = talk.open(ref)["source"]["id"]
    pinned = talk.operate(
        {
            "op": "pin",
            "project": talk.project,
            "press": "press-0001",
            "title": "Does tape stop the leak?",
            "detail": None,
            "test": None,
            "owner": None,
            "scope": None,
            "revisit": None,
            "origin": source,
            "evidence": [],
        }
    )["idea"]
    assert pinned["state"] != "settled"
    old = talk.map
    again = MapRack(MapStore(old.store.db, old.store.served, clock=talk.clock), old.runs, old.plans, on=old.on, ledger=old.ledger)
    talk.handler.project_map = MapRoutes(again, log=lambda _line: None)
    tree = talk.ask_map({"op": "tree", "project": talk.project, "ref": ref, "known_at": None})
    assert {record["id"] for record in tree["page"]["records"]} == {ref, pinned["id"]}
    assert [branch["id"] for branch in tree["branches"]] == [pinned["id"]]
    assert talk.ending(ref)["standing"] == "settled"


def test_a_card_whose_words_were_removed_has_no_standing(talk):
    ref = talk.leaves()
    talk.index()
    talk.map.store.purge_quotes(talk.project)
    events = talk.events()
    reply = talk.open(ref)
    assert reply["ending"] is None and reply["cards"][0]["standing"] is None and talk.events() == events


def test_a_result_that_no_turn_wrote_has_no_session(talk):
    talk.fill()
    (row, *_) = talk.ask_map({"op": "runs", "project": talk.project})["runs"]
    talk.select(talk.project, row["source"])
    talk.open(row["record"]["id"], status=wire.MAP_REFUSALS["unknown_ref"])


# ── What was said ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_only_the_operator_reads_what_was_said_and_it_is_kept_nowhere(talk):
    token = "ghp_" + "a1B2" * 9
    talk.clock.now += 60
    talk.turn(text=f"Fold a walrus with {token}")
    ref = talk.send()["card"]
    talk.answers("The walrus leaks.")
    talk.ends()
    talk.clock.now += 60
    talk.turn(run=False, text="An otter now")
    talk.index()
    opened = talk.open(ref)
    source = opened["source"]["id"]
    for more in (
        {},
        {"session": "rs-dev-a"},
        {"session": "rs-dev-a", "headers": {}},
        {"session": "rs-dev-a", "headers": OPERATOR},
    ):
        refused = talk.op("words", source=source, status=wire.MAP_REFUSALS["not_operator"], **more)
        assert "walrus" not in json.dumps(refused)
    events = talk.events()
    reply = talk.op("words", source=source, headers=OPERATOR)
    assert [message["role"] for message in reply["messages"]] == ["human", "agent"] and not reply["cut"]
    assert "walrus" in reply["messages"][0]["text"] and token not in json.dumps(reply), "with no secret in it"
    assert "otter" not in json.dumps(reply), "one turn, and not the next one"
    assert talk.events() == events
    with talk.map.store.db.read() as conn:
        assert "walrus" not in "\n".join(str(tuple(row)) for row in conn.execute("SELECT body FROM map_events").fetchall())
    for other in (opened, talk.card(ref, session="rs-dev-a"), talk.list()):
        assert "walrus" not in json.dumps(other)


def test_a_long_turn_shows_its_last_messages_and_says_that_there_were_more(talk):
    talk.clock.now += 60
    talk.turn()
    ref = talk.send()["card"]
    for number in range(cards.MAP_TURN_MESSAGES_MAX):
        talk.answers(f"Fold {number}. " + "x" * (wire.MAP_TEXT_MAX if number == 5 else 1))
    talk.index()
    source = talk.open(ref)["source"]["id"]
    reply = talk.op("words", source=source, headers=OPERATOR)
    assert reply["cut"] and len(reply["messages"]) == cards.MAP_TURN_MESSAGES_MAX
    assert [message["cut"] for message in reply["messages"]].count(True) == 1
    step = talk.run_ref(talk.project)
    talk.op("words", source=step, headers=OPERATOR, status=wire.MAP_REFUSALS["unknown_ref"])


# ── The cards of a project ────────────────────────────────────────────────────────────────────────────────────────


def test_the_cards_of_a_project_are_found_by_title_date_and_what_they_cite(talk):
    talk.fill()
    hull = talk.leaves("Which hull floats longest", scope={"paths": [], "revision": H1, "conditions": None})
    between = int(talk.clock.now)
    paper = talk.leaves("Which PAPER holds", evidence=[talk.run_ref(talk.project)])

    def found(**asked):
        return [row["id"] for row in talk.list(**asked)["cards"]]

    assert found() == [paper, hull], "the newest first, and no result of a run"
    assert found(title="paper") == [paper] and found(title="kite") == []
    assert found(until=between) == [hull] and found(since=between) == [paper]
    turn = talk.card(paper)["sources"][0]
    assert found(evidence=turn["id"]) == found(evidence=turn["locator"]["turn"]) == [paper]
    assert found(evidence=CONVERSATION) == [paper, hull]
    assert found(evidence=talk.run_id) == found(evidence=talk.run_ref(talk.project)) == [paper]
    assert found(evidence=hull) == found(evidence=H1[:9].upper()) == [hull]
    assert found(evidence=H1[:4]) == [], "too short to name a commit"
    assert found(title="which", evidence=CONVERSATION, since=between) == [paper]


def test_a_list_of_cards_goes_on_from_the_page_before_it(talk):
    refs = [talk.leaves(f"Hull {number}") for number in range(3)]
    first = talk.list(limit=2)
    assert [row["id"] for row in first["cards"]] == refs[:0:-1]
    talk.leaves("Hull 9")
    rest = talk.list(limit=2, rev=first["rev"], before=first["next_before"])
    assert [row["id"] for row in rest["cards"]] == refs[:1] and rest["next_before"] is None


def test_a_session_reads_the_cards_of_the_one_project_it_works_in(talk):
    kites = talk.enroll(KITES, "Kite shop")["id"]
    ref = talk.leaves()
    asked = {"title": None, "evidence": None, "since": None, "until": None}
    assert [row["id"] for row in talk.op("cards", session="rs-dev-a", **asked)["cards"]] == [ref]
    talk.op("cards", session="rs-dev-a", project=kites, status=wire.MAP_REFUSALS["unknown_project"], **asked)
    assert BOATS not in json.dumps(talk.list())
