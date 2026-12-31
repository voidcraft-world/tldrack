"""scheduled_prompts.py — which prompts a session scheduled for itself, and who wrote the one that arrives."""

import json

from tldrack.scheduled_prompts import KEY_CHARS, SCHEDULED, ScheduledPromptStore, prompt_key, scheduled_keys

TICK = "Check-in: is the build green?"


def stop(*prompts):
    return {"session_crons": [{"id": str(i), "schedule": "* * * * *", "prompt": p} for i, p in enumerate(prompts)]}


def test_a_scheduled_prompt_is_known_after_a_restart_and_gone_once_the_list_says_so(tmp_path):
    path = tmp_path / "scheduled.json"
    store = ScheduledPromptStore(path)
    assert store.origin("vc-1", TICK) == "human"
    assert store.note_stop("vc-1", stop(TICK, "another")) is True
    assert store.note_stop("vc-1", stop("another", TICK)) is False, "the same list in another order is no write"
    store = ScheduledPromptStore(path)
    assert store.origin("vc-1", TICK) == SCHEDULED
    assert store.origin("vc-1", f"{TICK}\n") == SCHEDULED
    assert store.origin("vc-1", "is the build green?") == "human"
    assert store.origin("vc-2", TICK) == "human", "one session's schedule says nothing of another's"
    assert store.note_stop("vc-1", stop()) is True
    assert store.origin("vc-1", TICK) == "human"
    assert json.loads(path.read_text())["sessions"] == {}


def test_a_stop_that_names_no_schedule_changes_nothing(tmp_path):
    store = ScheduledPromptStore(tmp_path / "scheduled.json")
    store.note_stop("vc-1", stop(TICK))
    for payload in ({}, {"session_crons": None}, {"session_crons": "none"}):
        assert store.note_stop("vc-1", payload) is False
    assert store.origin("vc-1", TICK) == SCHEDULED


def test_a_prompt_the_stop_hook_cut_is_still_the_prompt_that_fires(tmp_path):
    store = ScheduledPromptStore(tmp_path / "scheduled.json")
    for whole in ("word " * 400, "\U0001f6a6" * 900):  # the second is two UTF-16 units a character
        cut = whole.encode("utf-16-le")[:2000].decode("utf-16-le")
        store.note_stop("vc-1", stop(f"{cut}… [+{len(whole)} chars]"))
        assert store.origin("vc-1", whole) == SCHEDULED
    assert store.origin("vc-1", "\U0001f6a6" * (KEY_CHARS - 1)) == "human"


def test_text_that_already_names_its_writer_keeps_it(tmp_path):
    store = ScheduledPromptStore(tmp_path / "scheduled.json")
    woken = "<task-notification><summary>done</summary></task-notification>"
    store.note_stop("vc-1", stop(woken))
    assert store.origin("vc-1", woken) == "task"
    assert store.origin("vc-1", None) == "human"


def test_the_schedule_follows_a_rename_and_no_prompt_text_reaches_the_disk(tmp_path):
    path = tmp_path / "scheduled.json"
    store = ScheduledPromptStore(path)
    store.note_stop("vc-1", stop(TICK))
    assert TICK not in path.read_text()
    store.rename("vc-1", "kernel")
    assert (store.origin("vc-1", TICK), store.origin("kernel", TICK)) == ("human", SCHEDULED)
    store.forget("kernel")
    assert store.origin("kernel", TICK) == "human"


def test_damaged_entries_are_dropped_and_the_rest_stand(tmp_path):
    path = tmp_path / "scheduled.json"
    good = prompt_key(TICK)
    path.write_text(json.dumps({"version": 1, "sessions": {"a": [good, 7, "short"], "b": "x", "c": [], "bad name": [good]}}))
    store = ScheduledPromptStore(path)
    assert store.origin("a", TICK) == SCHEDULED
    assert store.origin("b", TICK) == "human"
    assert scheduled_keys({"session_crons": [7, {}, {"prompt": "  "}, {"prompt": TICK}]}) == [good]
