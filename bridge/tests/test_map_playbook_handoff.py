"""One approved check offered from a project pane. All projects, runs and directories are invented."""

import sqlite3
from dataclasses import replace
from types import SimpleNamespace

import pytest
from click.testing import CliRunner
from test_map_proposals import OURS, _desk, _no_runs, bench, desk  # noqa: F401
from test_playbook_store import agent, body_of, save, saved, you

from tldrack.playbooks.learned import apply_learned
from tldrack.playbooks.store import PlaybookRefused, PlaybookStore
from tldrack.project_map import cli, playbook_handoff as handoff
from tldrack.project_map.access import Caller

OPERATOR = Caller(None, page=True)


class Board:
    def __init__(self, made):
        self.bench = made
        shop = made.desk
        self.project = shop.boats
        self.directory = str(shop.root / "boats")
        self.saved = [self.directory, str(shop.root / "kites")]
        self.store = PlaybookStore(shop.kept.db)
        self.body = body_of(agent("check1", self.directory), you("Read", "check1"))
        self.book = saved(self.store, self.body)
        self.calls = shop.asks
        self.on = True
        self.told = []
        rack = SimpleNamespace(on=lambda: self.on, tell=lambda: self.told.append("changed"))
        routes = SimpleNamespace(engine=SimpleNamespace(store=self.store, rack=rack), saved_directories=lambda: self.saved)
        self.offers = handoff.Handoffs(routes)
        self.calls.rack = replace(self.calls.rack, handoffs=self.offers)
        self.pane = Caller("pane", pane=True, session="sail", lineage="boat-123", directory=self.directory)
        self.seen = made.preview(text=OURS)
        self.kept = made.approve(self.seen)["proposal"]

    def ask(self, op, caller=OPERATOR, status=200, **more):
        code, result = self.calls.answer({"op": op, "project": self.project, **more}, lambda: caller)
        assert code == status, result
        return result

    def choice(self):
        (one,) = self.ask("playbook_choices")["choices"]
        assert one["book"] == self.book and one["rev"] == 1 and one["directory"] == self.directory
        return one["choice"]

    def prepare(self, **more):
        return self.ask("prepare_playbook_draft", proposal=self.kept["proposal"], version=1, choice=self.choice(), **more)

    def send(self, ticket, status=200, **more):
        return self.ask("submit_playbook_draft", self.pane, status, **ticket, **more)

    def drafts(self):
        return self.store.listing({"show": "live"})["drafts"]


@pytest.fixture
def board(bench):  # noqa: F811
    return Board(bench)


def test_operator_then_real_author_and_one_draft_with_an_open_run(board, monkeypatch):
    store = board.store
    run = store.start_run({"id": board.book, "if_rev": 1}, board.saved).run
    live = store.run(run["id"])
    before = store.detail({"id": board.book})
    ticket = board.prepare()
    assert not board.drafts() and not board.told
    assert board.ask("playbook_receipt", **ticket) == {"draft": None}
    seen = []
    propose = PlaybookStore.propose

    def capture(self, said, author, directories):
        seen.append(author)
        return propose(self, said, author, directories)

    monkeypatch.setattr(PlaybookStore, "propose", capture)
    sent = board.send(ticket)
    assert board.send(ticket) == board.ask("playbook_receipt", **ticket) == sent
    assert seen == [{"name": "sail", "lineage": "boat-123"}]
    assert board.told == ["changed"]
    assert board.send(board.prepare()) == sent
    (row,) = board.drafts()
    draft = store.draft(sent["draft"])
    assert row["by"] == seen[0] == draft["by"]
    steps = draft["body"]["steps"]
    assert steps[:-1] == board.body["steps"]
    assert steps[-1]["after"] == ["Read"] and steps[-1]["id"] == "check2"
    assert steps[-1]["instruction"] == OURS and steps[-1]["ask_first"]
    assert steps[-1]["directory"] == board.directory
    assert store.detail({"id": board.book}) == before
    assert store.run(run["id"]) == live
    assert store.learned(live) == []
    assert apply_learned(board.body, store.learned(live)) == (board.body, 0)
    board.ask("submit_playbook_draft", replace(board.pane, lineage="other"), 422, **ticket)
    store.discard({"draft": sent["draft"]})
    board.send(ticket)
    assert not board.drafts()


def test_operator_and_pane_are_separate_and_only_own_saved_books_show(board):
    other = agent("elsewhere", board.saved[1])
    saved(board.store, body_of(other))
    saved(board.store, body_of(other, agent("ours", board.directory)))
    board.ask("playbook_choices", board.pane, 403)
    board.prepare(caller=replace(board.pane, not_operator=None), status=403)
    ticket = board.prepare()
    for caller in (
        OPERATOR,
        Caller("no pane"),
        replace(board.pane, lineage=None),
        replace(board.pane, for_lesson=True),
        replace(board.pane, pane=False),
    ):
        board.ask("submit_playbook_draft", caller, 403, **ticket)
    board.ask("submit_playbook_draft", replace(board.pane, directory=board.saved[1]), 422, **ticket)
    board.send(ticket, 400, author="operator")
    board.send(ticket, 400, text="Do something else")
    board.ask("playbook_receipt", board.pane, 403, **ticket)
    board.offers.offers[ticket["handle"]].expires = 0
    board.send(ticket, 422)
    assert not board.drafts()


@pytest.mark.parametrize("change", ["archive", "save", "directory", "off", "map_off", "declined", "broken", "rejected"])
def test_rechecked_on_delivery(board, change, monkeypatch):
    ticket = board.prepare()
    status = 409
    if change == "archive":
        board.store.archive({"id": board.book, "if_rev": 1})
    elif change == "save":
        save(board.store, board.book, 1, {**board.body, "title": "Another title"})
    elif change == "directory":
        board.saved.remove(board.directory)
    elif change == "off":
        board.on, status = False, 422
    elif change == "map_off":
        board.calls.rack = replace(board.calls.rack, on=lambda: False)
        status = 503
    elif change == "declined":
        board.bench.decline(board.seen, 1)
    elif change == "broken":
        board.bench.desk.revise(board.bench.desk.goal, title="Something else")
    else:

        def refuse(*_args):
            raise PlaybookRefused("full", "no more drafts")

        monkeypatch.setattr(PlaybookStore, "propose", refuse)
        status = 422
    refused = board.send(ticket, status)
    assert OURS not in str(refused) and not board.drafts() and not board.told


@pytest.mark.parametrize("changed", ["directory", "decline", "text"])
def test_change_while_checking_the_draft_stops_the_write(board, monkeypatch, changed):
    ticket = board.prepare()
    answer = handoff.answer_draft

    def at_write(engine, draft, author, saved_now):
        if changed == "directory":
            board.saved.clear()
        elif changed == "decline":
            board.bench.decline(board.seen, 1)
        else:
            draft["body"]["steps"][-1]["instruction"] = "Not approved"
        return answer(engine, draft, author, saved_now)

    monkeypatch.setattr(handoff, "answer_draft", at_write)
    board.send(ticket, 409)
    assert not board.drafts()


def test_missing_version_and_no_room_are_refused_without_a_command(board, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(PlaybookStore, "version", lambda *_: {"version": None})
        board.prepare(status=409)
    steps = [agent(f"a{n}", board.directory) for n in range(handoff.books.PLAYBOOK_STEPS_MAX)]
    full = saved(board.store, body_of(*steps))
    choices = board.ask("playbook_choices")["choices"]
    choice = next(row["choice"] for row in choices if row["book"] == full)
    board.ask("prepare_playbook_draft", status=400, proposal=board.kept["proposal"], version=1, choice=choice)
    assert not board.offers.offers


def test_lost_reply_is_confined_to_one_author_and_retries_once(board, monkeypatch):
    ticket = board.prepare()
    with monkeypatch.context() as patch:

        def lost():
            raise sqlite3.OperationalError("after storing")

        patch.setattr(board.offers.routes.engine.rack, "tell", lost)
        board.send(ticket, 500)
    board.ask("submit_playbook_draft", replace(board.pane, lineage="other"), 422, **ticket)
    (kept,) = board.drafts()
    assert board.send(ticket) == {"draft": kept["id"]}
    assert board.drafts() == [kept]


def test_commands_are_bounded_and_expired_ones_free_their_places(board):
    ticket = board.prepare()
    offer = board.offers.offers[ticket["handle"]]
    board.offers.offers.update({str(n): offer for n in range(99)})
    board.prepare(status=507)
    offer.expires = 0
    board.prepare()
    assert len(board.offers.offers) == 1


def test_command_sends_only_the_handle_and_project(board, monkeypatch):
    ticket = board.prepare()

    def deliver(path, request, **_kwargs):
        assert path == "/map" and request == {"op": "submit_playbook_draft", "project": board.project, **ticket}
        return board.send(ticket)

    monkeypatch.setattr(cli, "call", deliver)
    run = CliRunner()
    result = run.invoke(cli.map_group, ["playbook-draft", board.project, ticket["handle"]])
    assert result.exit_code == 0 and board.drafts()[0]["id"] in result.output and OURS not in result.output
    assert run.invoke(cli.map_group, ["playbook-draft", board.project, "wrong"]).exit_code == 1
