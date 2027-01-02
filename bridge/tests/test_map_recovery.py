"""What the map is left with when something goes wrong half way: a bridge that stops inside an action, a reply that never arrived, two
writers at once, an approval that is sent again, a consent that ends, and a session under the name of another.

The rack and its private words are `test_map_boundaries.py`'s. After each fault the map has to be what the same action leaves when nothing
goes wrong, or what it was before: never half of it, never twice, and never with a word back that was deleted. Every name is invented."""

import dataclasses
import itertools
import json
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from functools import partial

import pytest
from test_map_boundaries import BLANK, CALLERS, INPUTS, LEAD, MARKERS, NEIGHBOUR, REPLAY, WORKER, markers_in, replay, untaught  # noqa: F401
from test_map_brief import field  # noqa: F401
from test_map_brief import read as read_brief
from test_map_brief import start as start_step
from test_map_goals import sent
from test_map_metrics import WORDS
from test_map_metrics import rack as pilot  # noqa: F401
from test_map_questions import COLD
from test_map_routes import BOATS
from test_map_store import DIGEST
from test_memory_routes import LINEAGES, PANE_OF, build_rack

from tldrack import main as main_module
from tldrack.lead.runs import LeadRuns
from tldrack.main import StatusStore
from tldrack.project_map.access import Caller
from tldrack.project_map.routes import MapRoutes
from tldrack.project_map.run_sources import saved_reports
from tldrack.project_map.store import KEPT_HIDDEN, MapRefused, MapStore, _Append
from tldrack.rack_db import RackDb

THE_OPERATOR = Caller(not_operator=None, page=True)
GONE = {name for name, each in INPUTS.items() if each["after"] == "gone"}


class Stopped(Exception):
    """The bridge went away here."""


def restarted(replay):  # noqa: F811
    """The map of a bridge that starts now, on the same file. A new record has an id that is no chance, so that two runs compare."""
    count = itertools.count(1)
    db = RackDb(replay.runs.db.path)
    store = MapStore(db, replay.map.store.served, clock=replay.clock, saved=partial(saved_reports, db))
    store.new_id = lambda kind: f"{kind}-{next(count):012x}"
    return MapRoutes(dataclasses.replace(replay.map, store=store, runs=LeadRuns(db)), log=lambda _: None)


def sender(replay, request):  # noqa: F811
    if request["op"] != "propose":
        return THE_OPERATOR
    return Caller("a session", pane=True, session=WORKER, lineage=LINEAGES[WORKER], directory=replay.rows[0]["path"])


@contextmanager
def stops_at(number, *, committed, monkeypatch):
    """The bridge stops in its write of this number: with all of it to lose, or just after it was kept."""
    write, seen = RackDb.write, []

    @contextmanager
    def until(self):
        with write(self) as conn:
            yield conn
            seen.append(1)
            if len(seen) == number and not committed:
                raise Stopped
        if len(seen) == number and committed:
            raise Stopped

    with monkeypatch.context() as patch:
        patch.setattr(RackDb, "write", until)
        yield seen


def saved(replay, path):  # noqa: F811
    with closing(sqlite3.connect(replay.runs.db.path)) as live, closing(sqlite3.connect(path)) as kept:
        live.backup(kept)


def restored(replay, path):  # noqa: F811
    with closing(sqlite3.connect(path)) as kept, closing(sqlite3.connect(replay.runs.db.path)) as live:
        kept.backup(live)


def actions(replay):  # noqa: F811
    """One press of each kind that the map keeps, and the look that finds a report deleted."""
    names = replay.names
    of = {"project": names["$project"]}
    why = {"scope": None, "revisit": None, "evidence": []}
    asked = {name: value for name, value in replay.asked.items() if name not in ("op", "target")}
    return {
        "propose": {
            "op": "propose",
            "press": "press-again",
            **of,
            **BLANK,
            "title": "Dry it first?",
            "evidence": [names["$card"]],
        },
        "pin": {"op": "pin", "press": "press-again", **of, **BLANK, "title": "Buy tape", "origin": names["$report"]},
        "decide": {
            "op": "decide",
            "press": "press-again",
            **of,
            "idea": names["$draft"],
            "if_rev": 0,
            "decision": "accept",
            "reason": "Yes.",
            **why,
        },
        "revise_goal": {"op": "revise_goal", "press": "press-again", **of, "goal": names["$goal"], "if_rev": names["$goal_rev"]}
        | {"state": "active", "reason": None, "says": {**sent(replay.goal), "title": "Another title"}},
        "decline_text": {
            "op": "decline_text",
            "press": "press-again",
            **of,
            **asked,
            "target": replay.asked.get("target"),
            "if_version": 1,
        },
        "select": {"op": "select", **of, "ref": names["$run"], "known_at": None},
    }


@pytest.mark.parametrize("op", ["propose", "pin", "decide", "revise_goal", "decline_text", "select"])
def test_an_action_that_a_restart_cut_is_whole_or_was_never_there(replay, tmp_path, monkeypatch, op):  # noqa: F811
    request, before = actions(replay)[op], tmp_path / "before.sqlite"
    if op == "decide":
        draft = request["idea"]
        request["if_rev"] = replay.map.store.read_as_of(replay.names["$project"]).items([draft])[draft]["rev"]
    if op == "select":
        replay.saved.unlink()
    saved(replay, before)
    first, owners, caller = replay.stored(), replay.owners(), lambda: sender(replay, request)
    status, whole = restarted(replay).answer(request, caller)
    assert status == 200, whole
    after = replay.stored()
    assert after != first
    writes = 0
    for committed in (False, True):
        for number in range(1, 20):
            restored(replay, before)
            assert replay.stored() == first
            with stops_at(number, committed=committed, monkeypatch=monkeypatch) as seen:
                try:
                    restarted(replay).answer(request, caller)
                    assert len(seen) < number
                    break
                except Stopped:
                    writes += 1
            status, again = restarted(replay).answer(request, caller)
            assert status == 200, again
            assert replay.stored() == after and replay.owners() == owners, (number, committed)
    assert writes >= 2, "both ends of at least one write were tried"
    status, _again = restarted(replay).answer(request, caller)
    assert status == 200 and replay.stored() == after, "a press that is sent once more changes nothing"


# ── At the same time ──────────────────────────────────────────────────────────────────────────────────────────────


def at_once(*calls):
    """Each call in a thread of its own, all let go together. What each gave."""
    gate, found = threading.Barrier(len(calls)), [None] * len(calls)

    def run(number, call):
        gate.wait()
        found[number] = call()

    threads = [threading.Thread(target=run, args=each) for each in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert None not in found
    return found


def test_two_tabs_settle_an_idea_once_and_the_second_is_told(replay):  # noqa: F811
    request, names = actions(replay)["decide"], replay.names
    request |= {"idea": names["$pin"], "if_rev": names["$pin_rev"]}
    others = [
        {**request, "press": f"press-tab-{number}", "decision": way} for number, way in enumerate(("accept", "decline") * 4)
    ]
    bridges = [restarted(replay) for _ in others]
    replies = at_once(*(partial(one.answer, each, lambda: THE_OPERATOR) for one, each in zip(bridges, others, strict=True)))
    codes = sorted((status, reply.get("code")) for status, reply in replies)
    assert (
        codes == [(200, None)] + [(409, "stale_rev")] * 7
        or codes[0][0] == 200
        and [status for status, _code in codes].count(200) == 1
    )
    (winner,) = [each for each, (status, _reply) in zip(others, replies, strict=True) if status == 200]
    kept = replay.map.store.read_as_of(names["$project"]).items([names["$pin"]])[names["$pin"]]
    assert kept["state"] == {"accept": "open", "decline": "declined"}[winner["decision"]] or kept["state"] != "proposed"
    assert kept["detail"] == MARKERS["pin"], "the operator's words of it stay"


def test_one_press_from_many_hands_is_one_event(replay):  # noqa: F811
    request, before = actions(replay)["propose"], len(replay.ids())
    bridges = [restarted(replay) for _ in range(8)]
    replies = at_once(*(partial(one.answer, request, lambda: sender(replay, request)) for one in bridges))
    assert {status for status, _reply in replies} == {200} and len({reply["idea"]["id"] for _status, reply in replies}) == 1
    assert len(replay.ids()) == before + 1


def test_nobody_reads_a_deleted_word_while_others_ask_and_write(replay):  # noqa: F811
    """The report goes, and everybody asks at once. Whoever is first takes its words away, and no later one sees them."""
    names, draft = replay.names, actions(replay)["propose"]
    replay.saved.unlink()
    asks = [{"op": "card", "project": names["$project"], "card": names["$card"]}] * 3
    asks += [{"op": "search", "project": names["$project"], "text": "heron", "known_at": None}] * 3
    writes = [{**draft, "press": f"press-late-{number}", "detail": "Plain."} for number in range(3)]
    sent_all = [*asks, *writes]
    replies = at_once(*(partial(restarted(replay).answer, each, partial(sender, replay, each)) for each in sent_all))
    assert {status for status, _reply in replies} == {200}
    assert not markers_in(json.dumps(replies)) & GONE
    replay.clock.now += KEPT_HIDDEN
    at_once(*(partial(restarted(replay).answer, each, partial(sender, replay, each)) for each in asks))
    assert not replay.kept_words() & GONE


# ── Hidden at once, and removed a day after ───────────────────────────────────────────────────────────────────────


#: What the operator is told of the project once its report is gone. The other project has words of its own.
STAY = {name for name, each in INPUTS.items() if each["after"] != "gone" and "neighbour" not in each["sees"]}
WORDS_OF_IT = GONE - {"report"}


@pytest.fixture
def deleted(replay):  # noqa: F811
    """The report is gone, and somebody asked a moment later."""
    replay.saved_text = replay.saved.read_bytes()
    replay.saved.unlink()
    assert looks(replay) == STAY
    return replay


def looks(replay):  # noqa: F811
    """What the operator is told of the project by a bridge that starts now."""
    routes, replay.names["$rev"] = restarted(replay), replay.newest(replay.names["$project"])
    replies = [routes.answer(replay.filled(request), lambda: THE_OPERATOR) for request in REPLAY["reads"]]
    return markers_in(json.dumps(replies))


def test_the_words_are_removed_by_the_first_look_a_day_after_the_report_was_found_gone(deleted):
    """One second before, they can still come back. Nobody is told of them on either side, and each look is a bridge that just started."""
    deleted.clock.now += KEPT_HIDDEN - 1
    assert looks(deleted) == STAY and deleted.kept_words() >= WORDS_OF_IT
    events = deleted.ids()
    deleted.clock.now += 1
    assert deleted.kept_words() >= WORDS_OF_IT, "no timer: it takes a look"
    assert looks(deleted) == STAY and not deleted.kept_words() & WORDS_OF_IT
    assert deleted.ids() == events and deleted.kept_words() >= STAY - {"finding", "review", "lesson"}
    deleted.saved.write_bytes(deleted.saved_text)
    assert looks(deleted) == STAY | {"report"}, "too late for what was made of it"


def test_a_report_that_was_back_in_between_starts_its_day_again(deleted):
    deleted.clock.now += KEPT_HIDDEN - 60
    deleted.saved.write_bytes(deleted.saved_text)
    assert looks(deleted) == STAY | GONE
    deleted.saved.unlink()
    deleted.clock.now += 60
    assert looks(deleted) == STAY
    deleted.clock.now += KEPT_HIDDEN - 1
    assert looks(deleted) == STAY and deleted.kept_words() >= WORDS_OF_IT, "a day after the first time is not enough"
    deleted.clock.now += 1
    assert looks(deleted) == STAY and not deleted.kept_words() & WORDS_OF_IT


def test_a_clock_that_was_set_back_removes_nothing_early(deleted):
    found = deleted.clock.now
    for now in (found - 3 * KEPT_HIDDEN, found - 1, found + KEPT_HIDDEN - 1):
        deleted.clock.now = now
        assert looks(deleted) == STAY and deleted.kept_words() >= WORDS_OF_IT, now - found
    deleted.clock.now = found + KEPT_HIDDEN
    assert looks(deleted) == STAY and not deleted.kept_words() & WORDS_OF_IT


@pytest.mark.parametrize("away", ["the folder of all runs", "a folder that is shut", "a file that is shut"])
def test_what_cannot_be_looked_at_shows_nothing_that_was_hidden_and_removes_nothing(deleted, away):
    runs, elsewhere = deleted.all_runs, deleted.all_runs.with_name("away")
    if away == "the folder of all runs":
        runs.rename(elsewhere)
    elif away == "a folder that is shut":
        deleted.folder.chmod(0o000)
    else:
        deleted.saved.write_bytes(deleted.saved_text)
        deleted.saved.chmod(0o000)
    try:
        for _ in range(2):
            deleted.clock.now += 2 * KEPT_HIDDEN
            assert looks(deleted) == STAY and deleted.kept_words() >= WORDS_OF_IT
    finally:
        if away == "the folder of all runs":
            elsewhere.rename(runs)
        elif away == "a folder that is shut":
            deleted.folder.chmod(0o700)
        else:
            deleted.saved.chmod(0o600)
            deleted.saved.unlink()
    looks(deleted)
    deleted.clock.now += KEPT_HIDDEN
    assert looks(deleted) == STAY and not deleted.kept_words() & WORDS_OF_IT, "and then it goes as any other"


def test_what_is_written_over_hidden_words_neither_shows_nor_loses_them(deleted):
    """The operator parks a draft whose detail they cannot see, and a second tab is refused. The detail is there again with the report."""
    names = deleted.names
    draft = restarted(deleted).rack.store.read_as_of(names["$project"]).items([names["$draft"]])[names["$draft"]]
    assert draft["detail"] is None
    request = actions(deleted)["decide"] | {"if_rev": draft["rev"], "decision": "park", "reason": "Too wet."}
    status, text = deleted.says(request, CALLERS["operator"])
    assert status == 200 and not markers_in(text.decode()) & GONE
    status, text = deleted.says({**request, "press": "press-tab"}, CALLERS["operator"])
    assert status == 409 and not markers_in(text.decode()) & GONE, "a refusal has the draft as it is, and not its words"
    deleted.saved.write_bytes(deleted.saved_text)
    now = restarted(deleted).rack.store.read_as_of(names["$project"]).items([names["$draft"]])[names["$draft"]]
    assert (now["state"], now["reason"], now["detail"]) == ("parked", "Too wet.", MARKERS["draft"])


def test_a_map_that_is_full_hides_them_all_the_same(replay, monkeypatch):  # noqa: F811
    """That the report is gone could not be kept, so it is found anew each time, and nothing is removed for good."""

    def full(*_args):
        raise MapRefused("full", "no room")

    monkeypatch.setattr(_Append, "_make_room", full)
    events = replay.ids()
    replay.saved.unlink()
    for _ in range(2):
        assert looks(replay) == STAY and replay.ids() == events
        replay.clock.now += 2 * KEPT_HIDDEN
    assert replay.kept_words() >= WORDS_OF_IT


# ── Approved before, and sent again ───────────────────────────────────────────────────────────────────────────────


def test_an_approval_that_is_sent_again_is_the_same_one(replay):  # noqa: F811
    before, owners = replay.stored(), replay.owners()
    again = replay.map_op(**replay.approval)["proposal"]
    assert (again["proposal"], again["version"]) == (replay.proposal["proposal"], replay.proposal["version"])
    assert (replay.stored(), replay.owners()) == (before, owners)
    for other in ({"text": "Another text"}, {"key": "sha256:" + "0" * 64}):
        status, text = replay.says({"project": "$project", **replay.approval, **other}, CALLERS["operator"])
        assert status in (409, 422) and not markers_in(text.decode())
    assert replay.stored() == before


def test_a_draft_that_is_sent_again_brings_no_word_back(replay):  # noqa: F811
    """The session has its words still, and its press was good. The draft that they made is there without them."""
    replay.saved.unlink()
    status, text = replay.says(replay.draft, CALLERS["worker"])
    assert status == 200 and json.loads(text)["idea"]["id"] == replay.names["$draft"] and not markers_in(text.decode()) & GONE


@pytest.mark.parametrize("when", ["the same press", "a new press"])
def test_an_approval_from_before_a_deletion_brings_no_word_back(replay, when):  # noqa: F811
    """The page still has the text and its key. What it was approved on is gone, so nothing of it is kept or handed on."""
    replay.saved.unlink()
    approval = replay.approval if when == "the same press" else {**replay.approval, "press": "press-later"}
    status, text = replay.says({"project": "$project", **approval}, CALLERS["operator"])
    assert status in (200, 409, 422) and MARKERS["approved"].encode() not in text
    replay.clock.now += KEPT_HIDDEN
    status, text = replay.says({"project": "$project", **approval}, CALLERS["operator"])
    assert MARKERS["approved"].encode() not in text and "approved" not in replay.kept_words()
    note = {"op": "take_note", "ref": replay.proposal["key"]}
    status, text = replay.says(note, CALLERS["worker"])
    assert status in (409, 422) and not markers_in(text.decode())


def test_a_brief_has_no_claim_whose_report_was_deleted(field):  # noqa: F811
    """The excerpt is drawn when the step is spawned, and the report goes before the worker asks for its brief."""
    path = field.report("S7", "It held.")
    page = {"op": "select", "project": field.project, "ref": field.run_ref(field.project), "known_at": None}
    found = [
        each["id"]
        for each in field.ask_map(page)["sources"]
        if each["locator"].get("step") == "S7" and each["locator"]["kind"] == "report"
    ]
    card = field.write(field.project, "Resin holds", None, scope=COLD, evidence=found, outcome=MARKERS["card"])
    start_step(field)
    assert card in read_brief(field) and MARKERS["card"] in read_brief(field)
    path.unlink()
    text = read_brief(field)
    assert card not in text and MARKERS["card"] not in text
    path.write_text("It held.", encoding="utf-8")
    assert MARKERS["card"] in read_brief(field)


# ── A consent that ended ──────────────────────────────────────────────────────────────────────────────────────────


def test_a_consent_that_was_taken_back_leaves_nothing_of_a_reply_even_once_it_is_given_again(pilot):  # noqa: F811
    """A second consent is for what comes after it. What the first one let in is gone from the file, and no restart finds it."""
    pilot.consents()
    card = pilot.leaves()
    pilot.says(f"Are you sure about the {WORDS}?")
    pilot.index()
    pilot.looks()
    assert set(pilot.kinds()) == {card}
    pilot.rates(card)
    events = pilot.events()
    pilot.asks("withdraw_trial")
    assert pilot.collected() == 0 and pilot.events() == events, "what was collected goes, and the history stays"
    with closing(sqlite3.connect(pilot.map.store.db.path)) as conn:
        assert WORDS not in "\n".join(conn.iterdump())
    pilot.refuses("off", "sample_followup", begun=1)
    pilot.clock.now += 60
    pilot.consents()
    pilot.looks(begun=2)
    assert pilot.kinds() == {}


# ── Somebody else's ───────────────────────────────────────────────────────────────────────────────────────────────


def test_a_review_of_the_other_project_is_on_no_branch_here(replay):  # noqa: F811
    """A review has no project: it is of a session, a revision and a run. One of the other project, at the same step and revision, is not
    this project's, however it came to be."""
    tried = {"op": "tried", "project": "$project", "ref": "$result", "known_at": None, "rev": "$rev"}
    before = replay.says(tried, CALLERS["operator"])[1]
    now, ours = replay.clock.now, replay.run_id
    replay.review(target="step:S1", revision=DIGEST, lineage=LINEAGES[NEIGHBOUR], bound=False)
    replay.run_id = replay.run_of_theirs
    replay.review(target="step:S1", revision=DIGEST, lineage=LINEAGES[LEAD])
    replay.run_id, replay.clock.now = ours, now
    assert MARKERS["review"].encode() in before
    after = replay.says(tried, CALLERS["operator"])[1]
    ids = [{row["id"] for row in json.loads(text)["rows"] if row["kind"] == "review"} for text in (before, after)]
    assert ids[0] == ids[1]


def test_an_enrollment_anew_starts_with_nothing_of_the_one_before(replay):  # noqa: F811
    old = replay.names["$project"]
    with replay.runs.db.write() as conn:
        conn.execute("UPDATE map_projects SET mark = 'another directory' WHERE id = ?", (old,))
    status, text = replay.says({"op": "enroll", "repository": BOATS, "label": "Boats again", "anew": True}, CALLERS["operator"])
    assert status == 200, text
    fresh = json.loads(text)["project"]["id"]
    assert fresh != old
    for who in (WORKER, LEAD):
        listed = json.loads(replay.says({"op": "projects"}, (who, {}))[1])["projects"]
        assert [each["id"] for each in listed] == [fresh]
        assert not markers_in(replay.heard((who, {}))[0]), "the map of before is not a session's any more"
    replay.names = {**replay.names, "$project": fresh}
    own = {name for name in replay.told(CALLERS["worker"])}
    assert not own & (GONE - {"report"}), "what was drafted in the map of before is not in the new one"


# ── The name of another ───────────────────────────────────────────────────────────────────────────────────────────


def test_a_name_that_is_used_again_reads_nothing_by_the_directory_of_the_one_before(replay):  # noqa: F811
    """The hook of the first session said where it works. The next one of its name was made without /spawn, in the other repository."""
    pane = PANE_OF[WORKER]
    told = {
        "hook_event_name": "UserPromptSubmit",
        "session_id": "0e0e0e0e-0000-4000-8000-00000000000e",
        "cwd": replay.rows[0]["path"],
    }
    response, _text = replay.rack.call("POST", "/hook?event=UserPromptSubmit", {**told, "prompt": "Fold it"}, pane=pane)
    assert response.status == 200
    replay.live[WORKER] |= {"cwd": str(replay.barges), "created_at": int(time.time()) - 60}
    assert "draft" in replay.told(CALLERS["worker"]), "a session is where its hook says"
    fresh = {"cwd": replay.rows[1]["path"], "created_at": int(time.time()) + 1}
    replay.live[WORKER] = {**replay.live[WORKER], **fresh, "lineage": {"id": "0f0f0f0f-0000-4000-8000-00000000000f"}}
    assert replay.told(CALLERS["worker"]) == {"foreign_title", "foreign_report"}


def test_a_session_whose_start_is_not_known_gets_no_map_by_what_a_hook_said(replay):  # noqa: F811
    pane = PANE_OF[WORKER]
    hook = {"hook_event_name": "Stop", "session_id": "0e0e0e0e-0000-4000-8000-00000000000e", "cwd": replay.rows[0]["path"]}
    assert replay.rack.call("POST", "/hook?event=Stop", hook, pane=pane)[0].status == 200
    assert "draft" in replay.told(CALLERS["worker"]), "the hook and the pane say the same"
    replay.live[WORKER]["cwd"] = replay.rows[1]["path"]
    assert "created_at" not in replay.live[WORKER] and replay.told(CALLERS["worker"]) == set()


def test_an_ordinary_session_keeps_its_map_over_a_restart_of_the_bridge(replay, tmp_path, monkeypatch):  # noqa: F811
    """The new bridge has heard no hook yet. Then the session's next one says where it works, in a folder that its pane is not in."""
    replay.live[WORKER]["created_at"] = int(time.time()) - 3600
    before = replay.told(CALLERS["worker"])
    live = replay.live
    again, httpd = build_rack(tmp_path, monkeypatch, plans=replay.plans)
    try:
        for name in ("list_tmux_sessions", "read_tmux_sessions"):
            monkeypatch.setattr(main_module, name, lambda: live)
        monkeypatch.setattr(again.handler.lead, "_repos", lambda: replay.rows)
        again.handler.project_map.rack.store.clock = replay.clock
        replay.rack = again
        assert "draft" in before and replay.told(CALLERS["worker"]) == before
        live[WORKER]["cwd"] = str(tmp_path)
        assert replay.told(CALLERS["worker"]) == set()
        hook = {"hook_event_name": "Stop", "session_id": "0e0e0e0e-0000-4000-8000-00000000000e", "cwd": replay.rows[0]["path"]}
        assert again.call("POST", "/hook?event=Stop", hook, pane=PANE_OF[WORKER])[0].status == 200
        assert replay.told(CALLERS["worker"]) == before
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_only_a_directory_from_before_the_session_is_forgotten():
    store, now = StatusStore(), time.time()
    for name in ("old", "new", "same second", "no time", "no directory"):
        store.set(name, "busy", message=None, cwd=None if name == "no directory" else "/somewhere")
    made = {"old": now + 60, "new": now - 60, "same second": int(now), "no time": None, "no directory": now + 60, "unheard": now}
    store.drop_older_cwds({name: {"created_at": None if at is None else int(at)} for name, at in made.items()})
    kept = {row["session"]: row.get("cwd") for row in store.list()}
    assert kept == {"old": None, "new": "/somewhere", "same second": None, "no time": "/somewhere", "no directory": None}
