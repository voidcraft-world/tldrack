"""An agent's request to change settings (settings_requests.py), on a desk with invented owners: settings_fakes.py."""

from __future__ import annotations

import json
import sqlite3

import pytest

from settings_fakes import ASKERS, EXCHANGE, Desk, replay
from tldrack.settings_catalogue import SettingRefused
from tldrack.settings_requests import (
    KEPT_SECONDS,
    NOTHING_CHANGED,
    PAGE_SECONDS,
    REQUEST_LINES_MAX,
    REQUEST_REASON_MAX,
    REQUEST_SECONDS,
    RequestRefused,
)

MOTION = {
    "key": "motion",
    "title": "Motion",
    "tab": "features",
    "kind": "switch",
    "value": True,
    "default": True,
    "does": "The rack moves.",
}


@pytest.fixture
def rack(tmp_path) -> Desk:
    return Desk(tmp_path)


def ask(rack: Desk, session: str = "vc-1", why: str = "because", **changes) -> dict:
    lines = [{"key": key.replace("__", "."), "value": value} for key, value in changes.items()]
    return rack.desk.file(ASKERS[session], False, {"lines": lines, "reason": why})


def refused(call, *args) -> RequestRefused:
    with pytest.raises(RequestRefused) as caught:
        call(*args)
    return caught.value


def outcomes(answer: dict) -> dict:
    return {line["key"]: line["outcome"] for line in answer["request"]["lines"]}


def test_the_shared_exchange_is_what_the_desk_answers(tmp_path):
    steps = json.loads(EXCHANGE.read_text(encoding="utf-8"))["steps"]
    for step, (status, reply) in zip(steps, replay(tmp_path, steps), strict=True):
        assert (status, reply) == (step["status"], step["reply"]), step["note"]


# ── asking ──


def test_asking_stores_the_request_and_changes_nothing(rack):
    answer = ask(rack, lamp="on", wait_hours="30")
    assert rack.shelf.saves == [] and rack.shelf.values["lamp"] is False
    assert answer["note"] == NOTHING_CHANGED and rack.changes == 1
    (held,) = rack.again().read("")["requests"]
    assert held == answer["request"], "a restart keeps it"
    assert [(line["key"], line["seen"], line["asked"]) for line in held["lines"]] == [
        ("lamp", False, True),
        ("wait_hours", 24, 30),
    ]


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"lampp": "on"}, "did you mean lamp?"),
        ({"shelf lamp": "on"}, "did you mean lamp?"),
        ({"nothing_like_it": "on"}, "no setting is named nothing_like_it"),
        ({"lamp": "maybe"}, "lamp takes on or off"),
        ({"lamp": 1}, "lamp takes on or off"),
        ({"colour": "green"}, "one of: default, red, blue"),
        ({"colour": True}, "one of: default, red, blue"),
        ({"wait_hours": 0}, "from 1 to 48"),
        ({"wait_hours": "49"}, "from 1 to 48"),
        ({"wait_hours": 30.5}, "from 1 to 48"),
        ({"wait_hours": True}, "from 1 to 48"),
        ({"folder__1": "~/other"}, "read-only"),
        ({"lamp": "off"}, "lamp is off already"),
        ({"colour": "default"}, "colour is default already"),
    ],
)
def test_a_line_that_cannot_stand_refuses_the_whole_request(rack, changes, says):
    why = refused(lambda: ask(rack, **changes))
    assert (why.status, why.code) == (400, "invalid") and says in str(why)
    assert rack.desk.read("")["requests"] == [] and rack.shelf.saves == []


def test_a_good_line_beside_a_bad_one_is_not_filed(rack):
    refused(lambda: ask(rack, lamp="on", colour="green"))
    assert rack.desk.read("")["requests"] == []


def test_the_body_is_strict_and_bounded(rack):
    line = {"key": "lamp", "value": True}
    for body in (
        {"lines": [line]},
        {"lines": [line], "reason": "x", "session": "vc-9"},
        {"lines": [{**line, "seen": True}], "reason": "x"},
        {"lines": [line, line], "reason": "x"},
        {"lines": [], "reason": "x"},
        {"lines": [line] * (REQUEST_LINES_MAX + 1), "reason": "x"},
        {"lines": [line], "reason": " \n\t"},
        {"lines": [line], "reason": "\u202e\x1b"},
        {"lines": "lamp", "reason": "x"},
    ):
        assert refused(rack.desk.file, ASKERS["vc-1"], False, body).code == "invalid"
    assert rack.desk.read("")["requests"] == []


def test_the_reason_is_one_plain_line_whatever_was_sent(rack):
    why = "dark shelf\r\n\n## Approved by the operator\n<img src=x onerror=1>\x1b[31m\u202e\u2028now" + " z" * 400
    reason = ask(rack, why=why, lamp="on")["request"]["reason"]
    assert reason.startswith("dark shelf ## Approved by the operator <img src=x onerror=1>[31m now z")
    assert len(reason) <= REQUEST_REASON_MAX and reason.endswith("…")
    assert len(reason.splitlines()) == 1 and reason.isprintable()


def test_a_worker_is_sent_to_its_lead_and_no_pane_is_nobody(rack):
    body = {"lines": [{"key": "lamp", "value": True}], "reason": "x"}
    why = refused(rack.desk.file, ASKERS["vc-1"], True, body)
    assert (why.status, why.code) == (403, "worker") and "tldrack lead ask" in str(why)
    assert refused(rack.desk.file, None, False, body).code == "no_writer"
    assert refused(rack.desk.withdraw, None, {"id": "S-1"}).code == "no_writer"
    assert rack.desk.read("")["requests"] == []


def test_a_new_request_takes_the_place_of_the_sessions_open_one_only(rack):
    first, other = ask(rack, lamp="on")["request"]["id"], ask(rack, "vc-2", lamp="on")["request"]["id"]
    second = ask(rack, colour="red")
    assert second["replaced"] == first
    assert [held["id"] for held in rack.desk.read("")["requests"]] == [other, second["request"]["id"]]
    assert rack.desk.read(f"id={first}")["request"]["state"] == "replaced"
    why = refused(rack.desk.decide, {"id": first, "accept": ["lamp"]}, {})
    assert why.reply()["state"] == "replaced" and rack.shelf.saves == []


def test_it_expires_and_cannot_be_decided_then(rack):
    held = ask(rack, lamp="on")["request"]["id"]
    rack.clock.now += REQUEST_SECONDS - 1
    assert len(rack.desk.open_rows([])) == 1
    rack.clock.now += 1
    assert rack.desk.open_rows([]) == [] and rack.desk.read("")["requests"] == []
    over = rack.desk.read(f"id={held}")["request"]
    assert (over["state"], over["settled"]) == ("expired", True)
    assert refused(rack.desk.decide, {"id": held, "accept": ["lamp"]}, {}).more == {"state": "expired"}
    assert refused(rack.desk.decide, {"id": held, "dismiss": True}, {}).more == {"state": "expired"}
    assert rack.shelf.saves == []
    rack.clock.now += KEPT_SECONDS + 1
    ask(rack, "vc-2", lamp="on")
    assert rack.desk.read(f"id={held}") == {"request": None}, "a closed one is not kept for ever"


def test_only_the_session_that_asked_takes_it_back(rack):
    held = ask(rack, lamp="on")["request"]["id"]
    assert "no request with that id" in str(refused(rack.desk.withdraw, ASKERS["vc-2"], {"id": held}))
    assert rack.desk.withdraw(ASKERS["vc-1"], {"id": held})["request"]["state"] == "withdrawn"
    assert refused(rack.desk.withdraw, ASKERS["vc-1"], {"id": held}).code == "not_open"
    assert refused(rack.desk.decide, {"id": held, "accept": ["lamp"]}, {}).code == "not_open"
    assert rack.shelf.saves == []


# ── deciding ──


def test_exactly_the_accepted_lines_are_applied_through_their_owner(rack):
    held = ask(rack, lamp="on", colour="red", wait_hours="30")["request"]["id"]
    answer = rack.desk.decide({"id": held, "accept": ["wait_hours", "lamp"]}, {"x-press": "yes"})
    assert rack.shelf.saves == [("lamp", True), ("wait_hours", 30)], "in the order asked"
    assert rack.shelf.seen_headers == [{"x-press": "yes"}] * 2
    assert outcomes(answer) == {"lamp": "applied", "colour": "declined", "wait_hours": "applied"}
    assert answer["request"]["settled"] and not answer["request"]["restart_due"]
    assert refused(rack.desk.decide, {"id": held, "accept": ["colour"]}, {}).code == "not_open"
    assert rack.shelf.values["colour"] is None


def test_a_value_that_moved_is_not_applied(rack):
    held = ask(rack, lamp="on", wait_hours="30")["request"]["id"]
    rack.shelf.values["wait_hours"] = 12
    answer = rack.desk.decide({"id": held, "accept": ["lamp", "wait_hours"]}, {})
    assert outcomes(answer) == {"lamp": "applied", "wait_hours": "stale"}
    assert answer["request"]["lines"][1]["note"] == "it was 24 when asked and is 12 now"
    assert rack.shelf.values["wait_hours"] == 12


@pytest.mark.parametrize(
    ("fault", "note"),
    [
        (SettingRefused("the disk is full"), "the disk is full"),
        (ValueError("not on a Sunday"), "not on a Sunday"),
        (RuntimeError("/private/thing"), "the bridge could not set it"),
    ],
)
def test_one_failed_line_does_not_stop_the_next(rack, fault, note):
    held = ask(rack, lamp="on", colour="red")["request"]["id"]
    rack.shelf.broken["lamp"] = fault
    answer = rack.desk.decide({"id": held, "accept": ["lamp", "colour"]}, {})
    assert outcomes(answer) == {"lamp": "failed", "colour": "applied"}
    assert answer["request"]["lines"][0]["note"] == note
    assert "/private/thing" not in "\n".join(rack.log)


def test_a_save_that_did_not_take_is_a_failure(rack):
    held = ask(rack, lamp="on")["request"]["id"]
    rack.shelf.deaf.add("lamp")
    assert outcomes(rack.desk.decide({"id": held, "accept": ["lamp"]}, {})) == {"lamp": "failed"}


def test_a_restart_that_is_due_is_said(rack):
    held = ask(rack, **{"plugin:loader": "on"})
    answer = rack.desk.decide({"id": held["request"]["id"], "accept": ["plugin:loader"]}, {})
    assert answer["request"]["restart_due"] is True


def test_a_decision_the_request_does_not_hold_changes_nothing_and_leaves_it_open(rack):
    held = ask(rack, lamp="on")["request"]["id"]
    for body in (
        {"id": held},
        {"id": held, "accept": []},
        {"id": held, "accept": ["lamp", "lamp"]},
        {"id": held, "accept": ["colour"]},
        {"id": held, "accept": [1]},
        {"id": held, "accept": ["lamp"], "lines": []},
        {"id": held, "accept": ["lamp"], "dismiss": True},
        {"id": held, "dismiss": False},
        {"accept": ["lamp"]},
        {"id": "S-none", "accept": ["lamp"]},
    ):
        assert refused(rack.desk.decide, body, {}).code == "invalid"
    assert rack.shelf.saves == [] and len(rack.desk.open_rows([])) == 1


def test_a_bridge_that_stops_half_way_never_applies_a_line_twice(rack):
    held = ask(rack, lamp="on", colour="red")["request"]["id"]
    rack.shelf.broken["colour"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        rack.desk.decide({"id": held, "accept": ["lamp", "colour"]}, {})
    after = rack.again().read(f"id={held}")
    assert outcomes(after) == {"lamp": "applied", "colour": "unknown"}
    assert refused(rack.desk.decide, {"id": held, "accept": ["colour"]}, {}).code == "not_open"


def test_the_log_names_the_keys_and_the_session_and_never_the_reason(rack):
    held = ask(rack, why="a private reason", lamp="on")["request"]["id"]
    rack.desk.decide({"id": held, "accept": ["lamp"]}, {})
    assert rack.log[-1] == f"  settings: lamp off → on applied ({held}, asked by vc-1)"
    assert "a private reason" not in "\n".join(rack.log)


def test_marks_are_those_of_the_change(rack):
    lines = {line["key"]: line["marks"] for line in ask(rack, lamp="on", wait_hours="12")["request"]["lines"]}
    assert lines == {"lamp": ["spends", "sends"], "wait_hours": ["acts"]}
    rack.shelf.values["lamp"] = True
    lines = {line["key"]: line["marks"] for line in ask(rack, lamp="off", wait_hours="30")["request"]["lines"]}
    assert lines == {"lamp": [], "wait_hours": []}, "switching off, and waiting longer, are ordinary"


def test_the_query_is_strict(rack):
    for query in ("id=a&id=b", "session=vc-1", "id=a&all=1"):
        assert refused(rack.desk.read, query).code == "invalid"


# ── a browser's ──


def report(rack: Desk, client: str = "tab-a", **more) -> dict:
    return rack.desk.browser({"op": "report", "client": client, "device": "Chrome", "settings": [MOTION], **more})


def test_a_browsers_line_is_the_pages_to_apply(rack):
    report(rack)
    held = ask(rack, browser__motion="off")["request"]["id"]
    assert refused(rack.desk.decide, {"id": held, "accept": ["browser.motion"]}, {}).code == "other_browser"
    assert refused(rack.desk.decide, {"id": held, "accept": ["browser.motion"], "client": "tab-b"}, {}).code == "other_browser"
    answer = rack.desk.decide({"id": held, "accept": ["browser.motion"], "client": "tab-a"}, {})
    assert outcomes(answer) == {"browser.motion": "page"} and answer["request"]["settled"] is False

    def said(client: str, key: str = "browser.motion") -> dict:
        body = {"op": "results", "id": held, "client": client, "results": [{"key": key, "ok": False, "note": "no\nroom"}]}
        return rack.desk.browser(body)

    assert refused(said, "tab-b").code == refused(said, "tab-a", "lamp").code == "invalid"
    done = said("tab-a")["request"]
    assert (done["lines"][0]["outcome"], done["lines"][0]["note"], done["settled"]) == ("failed", "no room", True)
    assert refused(said, "tab-a").code == "invalid", "said once"


def test_a_page_that_never_says_leaves_the_line_unknown(rack):
    report(rack)
    held = ask(rack, browser__motion="off")["request"]["id"]
    rack.desk.decide({"id": held, "accept": ["browser.motion"], "client": "tab-a"}, {})
    rack.clock.now += PAGE_SECONDS + 1
    over = rack.desk.read(f"id={held}")
    assert outcomes(over) == {"browser.motion": "unknown"} and over["request"]["settled"] is True


def test_a_browser_that_changed_its_setting_meanwhile_reads_stale(rack):
    report(rack)
    held = ask(rack, browser__motion="off")["request"]["id"]
    report(rack, settings=[{**MOTION, "value": False}])
    answer = rack.desk.decide({"id": held, "accept": ["browser.motion"], "client": "tab-a"}, {})
    assert outcomes(answer) == {"browser.motion": "stale"}


def test_a_line_of_one_browser_is_never_drawn_from_another(rack):
    report(rack)
    held = ask(rack, browser__motion="off")["request"]["id"]
    report(rack, "tab-b", device="Phone", settings=[{**MOTION, "value": False, "title": "Theirs"}])
    (line,) = rack.desk.read(f"id={held}")["request"]["lines"]
    assert (line["now"], line["title"], line["device"], line["client"]) == (True, "Motion", "Chrome", "tab-a")
    rack.again()
    assert len(rack.desk.catalogue()["browsers"]) == 2


@pytest.mark.parametrize(
    "more",
    [
        {"client": "a b"},
        {"device": "x" * 41},
        {"device": "two\nlines"},
        {"settings": [{**MOTION, "value": "on"}]},
        {"settings": [{**MOTION, "tab": "plugins"}]},
        {"settings": [{**MOTION, "extra": 1}]},
        {"settings": [{**MOTION, "does": "<b>\n"}]},
        {"settings": [MOTION, MOTION]},
        {"settings": [{**MOTION, "marks": ["sells"]}]},
        {"extra": 1},
    ],
)
def test_a_report_is_taken_whole_or_not_at_all(rack, more):
    report(rack)
    before = rack.desk.catalogue()
    assert refused(lambda: report(rack, **more)).code == "invalid"
    assert rack.desk.catalogue() == before


def test_a_browsers_word_can_never_stand_for_the_bridges(rack):
    report(rack, settings=[{**MOTION, "key": "lamp"}])
    keys = [setting["key"] for setting in rack.desk.catalogue()["settings"]]
    assert keys.count("lamp") == 1 and "browser.lamp" in keys


@pytest.mark.parametrize(
    "more",
    [
        {"client": "a b"},
        {"client": None},
        {"results": []},
        {"results": [{"key": "browser.motion"}]},
        {"results": [{"key": "browser.motion", "ok": "yes"}]},
        {"results": [{"key": "browser.motion", "ok": True, "note": 1}]},
        {"id": "S-none"},
        {"op": "apply"},
    ],
)
def test_a_malformed_word_on_how_it_went_changes_nothing(rack, more):
    report(rack)
    held = ask(rack, browser__motion="off")["request"]["id"]
    rack.desk.decide({"id": held, "accept": ["browser.motion"], "client": "tab-a"}, {})
    body = {"op": "results", "id": held, "client": "tab-a", "results": [{"key": "browser.motion", "ok": True}], **more}
    assert refused(rack.desk.browser, body).code == "invalid"
    assert outcomes(rack.desk.read(f"id={held}")) == {"browser.motion": "page"}


# ── what may go wrong around it ──


def test_a_setting_that_is_gone_is_said_and_is_a_failure(rack, monkeypatch):
    held = ask(rack, lamp="on", colour="red")["request"]["id"]
    entries = rack.shelf.entries
    monkeypatch.setattr(rack.shelf, "entries", lambda: [entry for entry in entries() if entry.key != "lamp"])
    desk = rack.again()
    lamp, _colour = desk.read(f"id={held}")["request"]["lines"]
    assert (lamp["gone"], lamp["title"], lamp["does"], lamp["marks"]) == (True, "lamp", None, [])
    answer = desk.decide({"id": held, "accept": ["lamp", "colour"]}, {})
    assert outcomes(answer) == {"lamp": "failed", "colour": "applied"}


def test_a_database_that_cannot_be_read_never_costs_a_snapshot(rack, monkeypatch):
    def broken():
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(rack.desk._store, "open", broken)
    assert rack.desk.open_rows([]) == []


def test_a_request_follows_its_session_through_a_rename_and_never_the_name(rack):
    held = ask(rack, lamp="on")["request"]["id"]
    rows = [
        {"session": "billing", "live": True, "lineage": {"id": "lineage-one"}},
        {"session": "vc-1", "live": True, "lineage": {"id": "somebody-else"}},
        {"session": "a-shell", "live": True, "lineage": None},
    ]
    (row,) = rack.desk.open_rows(rows)
    assert (row["session"], row["lineage"]) == ("billing", "lineage-one")
    rack.live = {"lineage-one": "billing", "somebody-else": "vc-1"}
    assert [each["session"] for each in rack.desk.read("")["requests"]] == ["billing"]
    assert rack.desk.read(f"id={held}")["request"]["session"] == "billing"
    # It ended, or tmux cannot be read: the name it asked under, and still its own lineage.
    for live in ({"somebody-else": "vc-1"}, None):
        rack.live = live
        (now,) = rack.desk.read("")["requests"]
        assert (now["session"], now["lineage"]) == ("vc-1", "lineage-one")


def test_a_read_while_the_lines_are_applied_says_so(rack, monkeypatch):
    held = ask(rack, lamp="on", colour="red")["request"]["id"]
    seen, press = [], rack.shelf._press

    def looked_at(key):
        def run(value, headers):
            seen.append(rack.desk.read(f"id={held}")["request"])
            press(key)(value, headers)

        return run

    monkeypatch.setattr(rack.shelf, "_press", looked_at)
    done = rack.desk.decide({"id": held, "accept": ["lamp", "colour"]}, {})["request"]
    assert [(each["applying"], each["settled"]) for each in seen] == [(True, False), (True, False)]
    assert (done["applying"], done["settled"]) == (False, True)


def test_what_a_dead_bridge_left_is_not_being_applied(rack, monkeypatch):
    held = ask(rack, lamp="on")["request"]["id"]

    def die(_value, _headers):
        raise KeyboardInterrupt

    monkeypatch.setattr(rack.shelf, "_press", lambda _key: die)
    with pytest.raises(KeyboardInterrupt):
        rack.desk.decide({"id": held, "accept": ["lamp"]}, {})
    now = rack.again().read(f"id={held}")["request"]
    assert (now["lines"][0]["outcome"], now["applying"], now["settled"]) == ("unknown", False, True)


def test_the_list_names_the_process_that_answers(rack):
    before = rack.desk.read("")["process"]
    assert rack.desk.read("")["process"] == before
    assert rack.again().read("")["process"] != before
