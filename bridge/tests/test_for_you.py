"""Operator tasks from final replies, including retries, two sessions and a new local day."""

import time

import pytest

from tldrack.for_you import OperatorTasks, parse_tasks
from tldrack.rack_db import RackDb

REPLY = "Two things left.\n\n### FOR YOU\n- [ ] Pull main\n- [ ] Restart the server"


@pytest.mark.parametrize(
    "reply",
    [
        "- [ ] My own plan",
        "FOR YOU\n1. Consider a restart",
        "### FOR YOU\n- [x] Done",
        f"```md\n{REPLY}\n```",
        f"~~~~\n{REPLY}",
        "> FOR YOU\n> - [ ] Quoted",
        f"{REPLY}\n## Optional\n- [ ] Extra",
        "### FOR YOU\n- [ ] " + "x" * 1001,
    ],
)
def test_examples_and_non_requests_are_not_work(reply):
    assert parse_tasks(reply) == ("", [])


def test_only_the_last_list_and_unchecked_lines():
    assert parse_tasks(REPLY) == ("Two things left.", ["Pull main", "Restart the server"])
    assert parse_tasks(REPLY + "\n**For you:**\n1. [ ]  Check   this\n- [X] Done")[1] == ["Check this"]
    assert parse_tasks("~~~\nexample\n~~~\n" + REPLY)[1] == ["Pull main", "Restart the server"]


def test_persistent_counts_replay_and_repeated_requests(tmp_path):
    db = RackDb(tmp_path / "rack.sqlite")
    now = time.time()
    tasks = OperatorTasks(db, lambda: now)
    rev = tasks.revision()
    assert not tasks.capture("one", "a", "turn", "Nothing to do", lambda: pytest.fail("unneeded lookup"))
    assert tasks.revision() == rev
    assert tasks.capture("one", "a", "1", REPLY, lambda: "stamp")
    assert tasks.revision() != rev
    assert not tasks.capture("renamed", "a", "2", REPLY.upper(), lambda: "stamp")
    assert tasks.capture("two", "b", "1", REPLY, lambda: None)
    assert tasks.view()["requested"] == 4
    first, second, *_ = tasks.view()["items"]
    assert first["text"] == "Pull main" and first["lineage"] == "stamp"
    assert tasks.set_done(first["id"], True)
    assert not tasks.set_done(first["id"], True)
    tasks = OperatorTasks(db, lambda: now)
    assert not tasks.capture("renamed", "a", "2", REPLY, lambda: "stamp")
    before = tasks.revision()
    now += 26 * 3600
    assert before != tasks.revision()
    assert tasks.view()["requested"] == 0
    assert len(tasks.view()["items"]) == 3
    assert tasks.set_done(second["id"], True)
    assert tasks.capture("renamed", "a", "3", REPLY, lambda: "stamp")
    assert tasks.view()["requested"] == 2
    assert [i["id"] for i in tasks.view()["items"] if i["done"]] == [second["id"]]
    assert not tasks.set_done(second["id"], False)


def test_undo_moves_the_task_back_without_counting_it_twice(tmp_path):
    tasks = OperatorTasks(RackDb(tmp_path / "rack.sqlite"))
    tasks.capture("one", "a", "1", REPLY, lambda: None)
    original = tasks.view()
    item = original["items"][0]["id"]
    assert tasks.set_done(item, True)
    assert tasks.set_done(item, False)
    assert tasks.view() == original


def test_a_session_tick_closes_only_the_ids_sent_in_one_write(tmp_path):
    tasks = OperatorTasks(RackDb(tmp_path / "rack.sqlite"))
    tasks.capture("one", "a", "1", REPLY, lambda: None)
    shown = [item["id"] for item in tasks.view()["items"]]
    tasks.capture("one", "a", "2", REPLY + "\n- [ ] Arrived after the read", lambda: None)
    rev = tasks.revision()
    assert tasks.set_done(shown, True)
    assert tasks.revision() != rev
    assert [i["text"] for i in tasks.view()["items"] if i["done"] is None] == ["Arrived after the read"]
    assert not tasks.set_done(shown, True)
    assert tasks.set_done(shown[:1], False)
