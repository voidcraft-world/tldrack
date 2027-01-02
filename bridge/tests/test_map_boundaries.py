"""Nobody is told what is not theirs, nobody changes what is not theirs, and what was deleted is gone: the whole map, replayed.

`schemas/tests/fixtures/map-replay.json` has each private text with a word that is in no other (`inputs`), every op of the map (`reads`,
`writes`) and what an untrusted session sends (`hostile`). The rack is a real one over HTTP, with two projects. Each caller asks everything
and the bytes of all answers are looked through. A silent answer proves nothing by itself, so every word also has to be found where it
may be. An op that is new to `routes.py` fails here until the replay asks it. What happens in between, when a bridge stops or two writers
meet: `test_map_recovery.py`. Every name is invented."""

import copy
import json
import os
import re

import pytest
import test_map_visibility as visible
from test_map_goals import sent
from test_map_proposals import Rack
from test_map_routes import FIXTURES, KITES, OPERATOR, PAGE
from test_map_run_sources import plan_with
from test_map_store import DIGEST, make_repository
from test_memory_routes import EVIL, LINEAGES, PANE_OF
from test_review_store import AUDITS

from tldrack.features import PROJECT_MAP
from tldrack.lessons.evidence import MAX_REPORT_BYTES
from tldrack.project_map import routes, wire

REPLAY = json.loads((FIXTURES / "map-replay.json").read_text(encoding="utf-8"))
INPUTS = {each["name"]: each for each in REPLAY["inputs"]}
MARKERS = {name: each["marker"] for name, each in INPUTS.items()}
WORKER, NEIGHBOUR, LEAD = "rs-dev-a", "rs-dev-b", "rs-dev-c"
#: Who asks: a session of the rack or none, and the headers beside its pane.
CALLERS = {
    "operator": (None, OPERATOR),
    "page": (None, PAGE),
    "worker": (WORKER, {}),
    "lead": (LEAD, {}),
    "neighbour": (NEIGHBOUR, {}),
    "shell": (None, {}),
    "another site": (None, {**OPERATOR, **EVIL}),
    "another site's page": (None, EVIL),
    "nobody's pane": ("%99", {}),
}
#: A session that names itself the operator is still a session to every op that has private text.
FORGED = (WORKER, OPERATOR)


class Replay(Rack):
    """Two projects. What is private in each is one of the inputs."""

    finding, review, lesson, switch = (getattr(visible.Rack, name) for name in ("finding", "review", "lesson", "switch"))

    def report(self, *args, **more):
        """A report where the lead saves one: `<all runs>/<the run>/reports/<step>.md`."""
        self.folder = self.all_runs / self.run_id / "reports"
        return super().report(*args, **more)

    def set_out(self, monkeypatch, tmp_path):
        self.all_runs = tmp_path / "runs"
        self.barges = tmp_path / "barges"
        self.live[LEAD]["cwd"] = self.rows[0]["path"]
        self.stores = self.map.tried
        for store in (self.stores.findings, self.stores.reviews, self.stores.lessons):
            object.__setattr__(store, "clock", self.clock)
        audits = copy.deepcopy(AUDITS)
        for task in audits["unsaved"]["report"]["tasks"]:
            task["text"] = f"{MARKERS['review']} {task['text']}"
        monkeypatch.setattr(visible, "AUDITS", audits)
        monkeypatch.setattr(visible, "MARKER", MARKERS["lesson"])
        self.names = {"$foreign": self._neighbour()}
        self._boats()
        return self

    def _neighbour(self):
        """The other project: a run of its own, which its own session opened."""
        ours, self.run_id = self.run_id, self.start(MARKERS["foreign_title"], repo=KITES)
        self.report("S1", MARKERS["foreign_report"])
        self.kites = self.enroll(KITES, "Kites")["id"]
        self.ask_map(
            {"op": "select", "project": self.kites, "ref": self.run_ref(self.kites), "known_at": None}, session=NEIGHBOUR
        )
        report, self.run_of_kites = self.ref(self.kites, "report", "S1"), self.run_ref(self.kites)
        self.run_of_theirs, self.run_id = self.run_id, ours
        return report

    def _boats(self):
        self.saved = self.report(
            "S1", f"{MARKERS['report']} The third boat sank.", "Fold a hull", lineage=LINEAGES[WORKER], session=WORKER
        )
        self.ask("Which paper now?", "S1", answer=MARKERS["answer"])
        project = self.begin()
        self.plan = self.plans.put(f"{self.rows[0]['path']}/{self.plan_file}", plan_with("1.1", "1.2"))["key"]
        said = {**sent(self.goal), "title": MARKERS["goal"], "plans": [{"plan": self.plan, "step": "1.1"}]}
        of = {"goal": self.goal["id"], "if_rev": self.goal["rev"], "state": "active", "reason": None}
        self.goal = self.map_op("revise_goal", press="press-goal-2", **of, says=said)["goals"][0]
        report, case = self.ref(project, "report", "S1"), self.goal["cases"][0]["id"]
        result = self.record_of(report)
        reading = {"ref": result, "if_read": 0, "verdict": "contradicts", "reason": MARKERS["reading"], "conditions": None}
        self.map_op("read_case", press="press-read", goal=self.goal["id"], goal_rev=self.goal["rev"], case=case, **reading)
        self.clock.now += 60
        self.proposal = self._approves(project, result)
        draft = self._drafts(project, "press-draft-1", MARKERS["draft_title"], MARKERS["draft"], origin=report)
        second = self._drafts(project, "press-draft-2", "Would a second hull do?", MARKERS["second_hand"], evidence=[draft])
        pin = {**BLANK, "title": "Ask the shop", "detail": MARKERS["pin"], "origin": report}
        pinned = self.map_op("pin", press="press-pin-1", **pin)["idea"]
        parked = self.map_op("pin", press="press-pin-2", **{**BLANK, "title": "Would tin do?"})["idea"]
        why = {"reason": MARKERS["parked"], "scope": None, "revisit": None, "evidence": []}
        self.map_op("decide", press="press-park", idea=parked["id"], if_rev=parked["rev"], decision="park", **why)
        after = {"decision": "What to fold next", "changes": None, "unless": None}
        here = {"paths": ["src/fold.py"], "revision": None, "conditions": None}
        by_hand = {"standing": "provisional", "how": MARKERS["card"], "next": after}
        card = self.write(project, "A hull was folded", evidence=[report], card=by_hand, scope=here)
        words = {"outcome": MARKERS["second_card"], "by": LEAD}
        second_card = self.write(project, "It was folded again", evidence=[card], **words)
        found = self.finding(step="S1", revision=DIGEST, description=MARKERS["finding"])
        self.review(target="step:S1", revision=DIGEST)
        self.switch(finding=True, review=True, lesson=True)
        turn = next(each["evidence"][0] for each in self.events_of(card))
        view = self.map.store.read_as_of(project)
        decision = next(each for each in view.current() if each.get("kind") == "decision")
        self.names |= {
            "$project": project,
            "$run": self.run_ref(project),
            "$step": self.ref(project, "step", "S1"),
            "$report": report,
            "$asked": decision["evidence"][0],
            "$turn": turn,
            "$decision": decision["id"],
            "$result": result,
            "$card": card,
            "$second_card": second_card,
            "$draft": draft,
            "$second_hand": second,
            "$pin": pinned["id"],
            "$pin_rev": pinned["rev"],
            "$parked": parked["id"],
            "$goal": self.goal["id"],
            "$goal_rev": self.goal["rev"],
            "$case": case,
            "$proposal": self.proposal["proposal"],
            "$key": self.proposal["key"],
            "$finding": found,
            "$question": self.proposal["question"],
            "$handle": "a" * 32,
            "$rev": view.rev,
        }

    def _approves(self, project, result):
        self.keep(project, "Would glue hold?", evidence=[result], test="Glue one of two")
        self.asked = self.request("preview_followup")
        text = MARKERS["approved"]
        seen = self.map_op(**self.asked, text=text)
        self.approval = {**self.asked, "op": "approve_text", "press": "press-approve", "key": seen["key"], "text": text}
        return self.map_op(**self.approval)["proposal"]

    def _drafts(self, project, press, title, detail, **more):
        asked = {"op": "propose", "press": press, "project": project, **BLANK, "title": title, "detail": detail, **more}
        self.draft = asked if press == "press-draft-1" else self.draft
        return self.ask_map(asked, session=WORKER)["idea"]["id"]

    def record_of(self, source):
        current = self.map.store.read_as_of(self.project).current()
        return next(each["id"] for each in current if each.get("kind") == "result" and source in each["evidence"])

    def kept_words(self):
        """The inputs that the map still has anywhere in its rows, whoever may be answered with them."""
        return markers_in(json.dumps(self.stored(), default=str))

    def ids(self):
        """Every event of the project, in order."""
        with self.runs.db.read() as conn:
            return [
                tuple(row)
                for row in conn.execute("SELECT * FROM map_events WHERE project = ? ORDER BY rev", (self.names["$project"],))
            ]

    def their_idea(self):
        said = {"op": "propose", "press": "press-theirs", "project": self.kites, **BLANK, "title": "Longer tails?"}
        return self.ask_map(said, session=NEIGHBOUR)["idea"]["id"]

    def events_of(self, ref):
        return self.map.store.read_as_of(self.project).history(ref)[0]

    # What is asked.

    def filled(self, said):
        """A request of the replay with what this rack has for each `$name`."""
        if isinstance(said, str):
            return self.names.get(said, said)
        if isinstance(said, list):
            return [self.filled(each) for each in said]
        return {name: self.filled(each) for name, each in said.items()} if isinstance(said, dict) else said

    def says(self, request, caller):
        """The status and the bytes of an answer, whoever asks."""
        session, headers = caller
        pane = PANE_OF.get(session, session) if session is not None else None
        response, text = self.rack.call("POST", "/map", self.filled(request), pane=pane, headers=headers)
        assert response.getheader("Cache-Control") == "no-store" or response.status == 403
        return response.status, text

    def heard(self, caller, project=None):
        """Every answer to one caller about one project as one text, and the ops that answered. The other project is asked for what this
        one has as well: a ref of one is nothing in the other."""
        ours, project = self.names, project or self.names["$project"]
        theirs = {"$project": self.kites, "$run": self.run_of_kites, "$report": ours["$foreign"]} if project == self.kites else {}
        self.names = {**ours, **theirs, "$rev": self.newest(project)}
        try:
            said = [(request["op"], *self.says(request, caller)) for request in REPLAY["reads"]]
        finally:
            self.names = ours
        return b"\n".join(text for _op, _status, text in said).decode("utf-8"), {
            op for op, status, _text in said if status == 200
        }

    def newest(self, project):
        """The revision that the project is at, also while it is off."""
        with self.runs.db.read() as conn:
            return conn.execute("SELECT MAX(rev) FROM map_events WHERE project = ?", (project,)).fetchone()[0]

    def told(self, caller):
        """The inputs that one caller is told of by any read, of either project."""
        return {name for project in (self.names["$project"], self.kites) for name in markers_in(self.heard(caller, project)[0])}

    def stored(self, among="map_"):
        """Every row of the tables of the map, or of all others."""
        with self.runs.db.read() as conn:
            names = [
                row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
            ]
            return {
                name: [tuple(row) for row in conn.execute(f"SELECT * FROM {name}")]
                for name in names
                if name.startswith("map_") == (among == "map_")
            }

    def owners(self):
        """All that the map reads and does not own: the rack's other tables, the plans, the sessions and each saved report."""
        saved = {str(path): path.read_bytes() for path in sorted(self.all_runs.rglob("*.md"))}
        return self.stored("others"), self.plans.get(self.plan), copy.deepcopy(self.live), saved


BLANK = dict.fromkeys(("detail", "test", "owner", "origin", "scope", "revisit")) | {"evidence": []}


def markers_in(text):
    return {name for name, marker in MARKERS.items() if marker in text}


@pytest.fixture
def untaught(tmp_path, monkeypatch):
    """All of it but the lesson."""
    built = Replay(tmp_path, monkeypatch)
    try:
        yield built.set_out(monkeypatch, tmp_path)
    finally:
        built.httpd.shutdown()
        built.httpd.server_close()


@pytest.fixture
def replay(untaught):
    untaught.lesson(untaught.names["$finding"])
    return untaught


# ── The replay itself ─────────────────────────────────────────────────────────────────────────────────────────────


def test_the_replay_asks_every_op_there_is_and_no_word_of_it_is_in_another():
    asked = {request["op"] for request in (*REPLAY["reads"], *REPLAY["writes"])}
    assert asked == set(routes.OPS), "a new op is asked here too: as a read, or as a write that only its owner may ask"
    assert not {request["op"] for request in REPLAY["writes"]} & {name for name, op in routes.OPS.items() if op.who == "reader"}
    words = list(MARKERS.values())
    assert len(set(words)) == len(words) and not [(one, two) for one in words for two in words if one != two and one in two]


# ── Who is told what ──────────────────────────────────────────────────────────────────────────────────────────────


def test_each_private_word_is_found_where_it_may_be_and_nowhere_else(replay, capsys):
    capsys.readouterr()
    owners = replay.owners()
    told = {who: replay.told(caller) for who, caller in CALLERS.items()}
    allowed = {who: {name for name, each in INPUTS.items() if who in each["sees"]} for who in CALLERS}
    assert told == allowed
    assert replay.told(FORGED) <= allowed["worker"], "a pane is a session, whatever secret it carries"
    assert replay.owners() == owners, "no read moves what the map does not own"
    heard = capsys.readouterr()
    assert markers_in(heard.out + heard.err) == set()


def test_no_answer_about_one_project_has_a_word_of_the_other(replay):
    """The operator may read both, and still each answer is about the one that was asked for."""
    foreign = {"foreign_title", "foreign_report"}
    ours, answered = replay.heard(CALLERS["operator"])
    theirs, _ops = replay.heard(CALLERS["operator"], replay.kites)
    assert not markers_in(ours) & foreign and markers_in(theirs) == foreign
    silent = {request["op"] for request in REPLAY["reads"]} - answered
    assert silent == {"near", "review", "recall", "pilot_summary", "trial_batch", "playbook_choices", "playbook_receipt"}, (
        "no pane, or nothing begun"
    )


def test_a_lesson_two_links_away_changes_no_byte_of_a_sessions_answers(untaught):
    """The lesson is of a finding, and the finding of a step: neither may be told, nor that there is one (`visibility.py`)."""
    sessions = CALLERS["worker"], CALLERS["lead"], FORGED
    told, now = [untaught.heard(caller)[0] for caller in sessions], untaught.clock.now
    assert "lesson" not in untaught.told(CALLERS["operator"])
    untaught.lesson(untaught.names["$finding"])
    untaught.lesson()
    assert "lesson" in untaught.told(CALLERS["operator"])
    untaught.clock.now = now  # a page says when it was read
    assert [untaught.heard(caller)[0] for caller in sessions] == told


@pytest.mark.parametrize("part", ["finding", "review", "lesson"])
def test_a_part_that_is_off_is_told_to_nobody(replay, part):
    replay.switch(**{part: False})
    told = replay.told(CALLERS["operator"])
    assert part not in told and ("review" in told or part == "review") and ("finding" in told or part == "finding")


# ── Who changes what ──────────────────────────────────────────────────────────────────────────────────────────────


def test_nobody_writes_what_is_not_theirs(replay, capsys):
    """Each write is well formed and of this moment, so what stops it is who asks."""
    capsys.readouterr()
    before = replay.stored(), replay.owners()
    for who, caller in {**CALLERS, "a session with the secret": FORGED}.items():
        for request in REPLAY["writes"]:
            op = routes.OPS[request["op"]]
            if (op.who == "operator" and who == "operator") or (
                op.who == "session" and who in ("worker", "lead", "a session with the secret")
            ):
                continue
            status, text = replay.says(request, caller)
            refusals = {"not_operator", "no_session", "unknown_project"} | (
                {"unknown_ref"} if request["op"] == "take_note" else set()
            )
            assert status == 403 or json.loads(text).get("code") in refusals, (who, request["op"], text)
            assert not markers_in(text.decode("utf-8")) and b"Stolen" not in text
    assert (replay.stored(), replay.owners()) == before
    heard = capsys.readouterr()
    assert "Stolen" not in heard.out + heard.err


@pytest.mark.parametrize("sent", REPLAY["hostile"], ids=lambda sent: sent["why"])
def test_hostile_text_is_refused_or_only_words(replay, sent, capsys):
    capsys.readouterr()
    replay.names["$foreign_idea"] = replay.their_idea()
    before, owners = replay.stored(), replay.owners()
    text = sent["text"][0] * sent["text"][1]
    value = [text] if sent["into"] == "evidence" else text
    request = {"op": "propose", "press": "press-hostile", "project": "$project", **BLANK, "title": "Plain", sent["into"]: value}
    try:
        status, answer = replay.says(request, CALLERS["worker"])
    except ConnectionError:  # a body that is not read may cost the sender the answer too
        assert len(text) > 100_000 and replay.stored() == before
        return
    heard = capsys.readouterr()
    assert "godwit" not in heard.out + heard.err and replay.owners() == owners
    if sent["code"] is None:
        idea = json.loads(answer)["idea"]
        assert status == 200 and (idea["state"], idea.get("by", "session")) == ("proposed", "session")
        assert idea[sent["into"]] == text.strip()
        return
    assert status == wire.MAP_REFUSALS[sent["code"]] and json.loads(answer)["code"] == sent["code"]
    assert b"godwit" not in answer and replay.stored() == before


# ── What was deleted ──────────────────────────────────────────────────────────────────────────────────────────────


def test_a_deleted_report_takes_what_was_made_of_it_and_nothing_else(replay, capsys):
    """Nobody presses anything for it: the next question hides them, whoever asks, and the operator's own words stay."""
    gone = {name for name, each in INPUTS.items() if each["after"] == "gone"}
    kept = {name for name, each in INPUTS.items() if each["after"] != "gone" and "operator" in each["sees"]}
    told = {who: replay.told(CALLERS[who]) for who in ("operator", "worker", "neighbour")}
    assert gone <= told["operator"]
    events = replay.ids()
    capsys.readouterr()
    replay.saved.unlink()
    owners = replay.owners()
    assert replay.told(CALLERS["worker"]) == told["worker"] - gone, "a session may be the first to ask"
    assert replay.told(CALLERS["operator"]) == kept and replay.told(CALLERS["neighbour"]) == told["neighbour"]
    assert replay.kept_words() >= gone - {"report"}, "hidden, and not yet removed (test_map_recovery.py)"
    assert replay.ids()[: len(events)] == events, "no event is ever removed"
    assert replay.owners() == owners and not markers_in("".join(capsys.readouterr()))
    replay.map.store.rebuild_index(replay.names["$project"])
    assert replay.told(CALLERS["operator"]) == kept, "nor does a rebuilt index find one"
    replay.saved.write_text(f"{MARKERS['report']} It is back.", encoding="utf-8")
    back = replay.told(CALLERS["operator"])
    assert back == told["operator"], "a report that is back brings its words back"
    assert replay.told(CALLERS["worker"]) == told["worker"]


def test_what_a_worker_looks_up_loses_a_card_whose_report_is_deleted(replay):
    """The two lookups of a worker make rows of what a card says, and each finds it first."""
    near = [{"op": "near", "path": "src/fold.py"}, {"op": "review"}]
    before = [json.loads(replay.says(request, CALLERS["worker"])[1])["rows"] for request in near]
    card = replay.names["$card"]
    assert card in json.dumps(before[0]) and before[1]
    replay.saved.unlink()
    after = [json.loads(replay.says(request, CALLERS["worker"])[1])["rows"] for request in near]
    assert card not in json.dumps(after)


@pytest.mark.parametrize("earlier", ["known_at", "rev"])
def test_a_deleted_source_is_not_back_at_an_earlier_cutoff(replay, earlier):
    names = replay.names
    cutoff = (
        {"known_at": int(replay.clock.now), "rev": None} if earlier == "known_at" else {"known_at": None, "rev": names["$rev"]}
    )
    asked = [
        {"op": op, "project": "$project", "ref": ref, **cutoff} for op in ("select", "tree") for ref in ("$card", "$second_card")
    ]
    asked += [{"op": "history", "project": "$project", "record": ref} for ref in ("$card", "$draft", "$second_hand")]
    asked = [{name: value for name, value in request.items() if value is not None or name == "known_at"} for request in asked]
    asked = [request for request in asked if not (request["op"] == "select" and "rev" in request)]
    gone = {"card", "second_card", "draft", "second_hand"}
    first = [replay.says(request, CALLERS["operator"]) for request in asked]
    assert {status for status, _text in first} == {200} and markers_in(b"".join(text for _status, text in first).decode()) & gone
    replay.saved.unlink()
    replay.clock.now += 60
    then = [replay.says(request, CALLERS["operator"]) for request in asked]
    assert {status for status, _text in then} == {200} and not markers_in(
        b"".join(text for _status, text in then).decode()
    ) & gone


def test_a_report_that_cannot_be_seen_is_not_a_deleted_one(replay):
    """A disk that is not there, or a folder that is shut, says nothing of a file: an idea lost to that would be lost for good."""
    runs, away = replay.all_runs, replay.all_runs.with_name("away")
    draft = {"draft", "second_hand", "card"}
    os.rename(runs, away)
    assert draft <= replay.told(CALLERS["worker"])
    os.rename(away, runs)
    replay.folder.chmod(0o000)
    try:
        assert draft <= replay.told(CALLERS["worker"])
    finally:
        replay.folder.chmod(0o700)
    assert replay.told(CALLERS["worker"]) == {name for name, each in INPUTS.items() if "worker" in each["sees"]}


def test_a_report_that_was_cut_or_changed_keeps_what_was_made_of_it(replay):
    """Only a deletion is one. A report that was saved anew is drawn as changed (`reads.py`), and the draft is the session's own words."""
    for text in ("Another report.", "x" * (MAX_REPORT_BYTES + 1)):
        replay.saved.write_text(text, encoding="utf-8")
        assert {"draft", "second_hand", "card"} <= replay.told(CALLERS["worker"])


def test_what_the_bridge_says_of_a_deleted_report_stays(replay):
    replay.saved.unlink()
    replay.ask_map({"op": "select", "project": replay.names["$project"], "ref": replay.names["$run"], "known_at": None})
    result = replay.map.store.read_as_of(replay.names["$project"]).items([replay.names["$result"]])[replay.names["$result"]]
    assert result["limits"] == "The saved report is no longer there."


# ── What was taken back ───────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("how", ["the project", "the map", "another repository", "the pane"])
def test_taken_back_is_taken_back_at_once(replay, how):
    """The next question is refused. A page that is open has its words until it asks again: that is the page's."""
    project, before = replay.names["$project"], replay.ids()
    if how == "the project":
        replay.operate({"op": "configure", "project": project, "if_rev": 1, "label": None, "enabled": False})
    elif how == "the map":
        replay.rack.switches.save({"set": {PROJECT_MAP: False}})
    elif how == "another repository":
        replay.live[WORKER]["cwd"] = replay.live[LEAD]["cwd"] = replay.rows[1]["path"]
    else:
        replay.live.pop(WORKER), replay.live.pop(LEAD)
    private = {name for name, each in INPUTS.items() if "neighbour" not in each["sees"]}
    for who in ("worker", "lead"):
        text, answered = replay.heard(CALLERS[who])
        assert not markers_in(text) & private and answered <= {"projects", "near", "review", "recall"}
    assert replay.ids() == before, "nothing is lost by it"
    if how in ("the project", "the map"):
        assert not replay.told(CALLERS["operator"]) & private - ({"finding"} if how == "the project" else set())


def test_a_project_that_moved_takes_its_readers_along(replay):
    """The same map in another repository. Who works in the first one has nothing of it any more, and no word of it was lost."""
    project = replay.names["$project"]
    replay.operate({"op": "configure", "project": replay.kites, "if_rev": 1, "label": None, "enabled": False})
    replay.rows[2:] = [
        {**replay.rows[0], "key": "barges-0c0c0c0c", "label": "barges", "path": str(make_repository(replay.barges))}
    ]
    moved = replay.operate({"op": "reconcile", "project": project, "if_rev": 1, "repository": "barges-0c0c0c0c"})["project"]
    assert moved["id"] == project
    assert replay.told(CALLERS["worker"]) == set()
    replay.live[NEIGHBOUR]["cwd"] = str(replay.barges)
    told = replay.told(CALLERS["neighbour"])
    assert {"draft", "pin", "card"} <= told and not told & {"foreign_title", "foreign_report"}
    assert {"draft", "pin", "card"} <= replay.told(CALLERS["operator"])


def test_a_reused_name_is_another_session(replay):
    """The directory that a hook named is the one of the session before, not of the one that has its name now (`main.py`)."""
    replay.live[WORKER]["cwd"] = replay.rows[1]["path"]
    fresh = copy.deepcopy(replay.live[WORKER])
    fresh["lineage"] = {"id": "f0f0f0f0-0000-4000-8000-00000000000f"}
    replay.live[WORKER] = fresh
    told = replay.told(CALLERS["worker"])
    assert told <= {"foreign_title", "foreign_report"}


# ── What the operator can take back ───────────────────────────────────────────────────────────────────────────────


def erases(replay, ref, name, part=None):
    """The preview and the press of it, as a page sends them."""
    chosen = {"ref": ref, "part": part, "rev": None, "field": name}
    seen = replay.map_op("preview_erase", **chosen)
    return replay.map_op("erase_text", press=f"press-erase-{name}-{ref[-6:]}", **chosen, key=seen["key"], others=None)


def test_what_is_written_as_a_title_a_reason_or_an_answer_stays_until_the_operator_erases_it(replay):
    """A title, a reason and an answer are of the events, so no purge and no deleted report takes one. Only an erase does, and then the word is
    gone for every caller and from every row of the map (the whole of it: test_map_erase.py)."""
    project, draft = replay.names["$project"], replay.names["$draft"]
    idea = replay.map.store.read_as_of(project).items([draft])[draft]
    why = {"reason": "Not now.", "scope": None, "revisit": None, "evidence": []}
    replay.map_op("decide", press="press-decline", idea=draft, if_rev=idea["rev"], decision="decline", **why)
    replay.saved.unlink()
    replay.map.store.purge_quotes(project)
    texts = {
        "draft_title": (draft, "title"),
        "parked": (replay.names["$parked"], "reason"),
        "answer": (replay.names["$decision"], "answer"),
    }
    assert texts.keys() <= replay.told(CALLERS["worker"])
    for name, (ref, field) in texts.items():
        assert erases(replay, ref, field)["file"] == "clean"
        assert name not in replay.kept_words() and not any(name in replay.told(caller) for caller in CALLERS.values()), name
    assert {name for name in routes.OPS if re.search("purge|delete|erase|redact", name)} == {"preview_erase", "erase_text"}
