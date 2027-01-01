"""What the operator is shown beside a tree, and that nobody else can tell it is there (`tldrack/project_map/visibility.py`,
`review_sources.py`, `tried_wire.py`), over real HTTP on runs, findings, reviews and lessons that their own stores keep.

THE FIRST TEST IS THE RULE: every op that a worker and a LEAD can ask answers the same bytes with a lesson and without it. A lesson has
MARKER in every text of it, so a word that got out would be found, too. `Ideas` is `test_map_ideas.py`'s."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_findings import report
from test_lesson_store import ANSWERS, PACKET
from test_map_ideas import Ideas
from test_map_routes import BOATS, KITES, OPERATOR, PAGE
from test_map_run_sources import MERGED
from test_memory_routes import C, LINEAGES, PANE_OF
from test_review_store import AUDITS, DIGEST

from tldrack.features import ADVERSARIAL_REVIEW, LEAD_LESSONS, PROJECT_MAP, SHARED_MEMORY
from tldrack.findings import FindingDecision, FindingObserver, FindingProducer
from tldrack.lessons.store import LessonStore
from tldrack.project_map import tried_wire, wire
from tldrack.project_map.access import FOR_A_LESSON, Caller
from tldrack.project_map.visibility import WORKER, Traced, audience_of, audience_projection
from tldrack.review_store import ReportEnd
from tldrack.session_lineage import LESSON_STAMP, clean_lineage, prepare_lineage

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-tried.json").read_text(encoding="utf-8"))
EXCHANGE = {step["note"]: step for step in FIXTURE["exchange"]}
MARKER = "gull-feather"
WORKER_LINEAGE, LEAD_LINEAGE = LINEAGES["rs-dev-a"], C
HEAD = MERGED["head"]
SWITCHES = {"finding": SHARED_MEMORY, "review": ADVERSARIAL_REVIEW, "lesson": LEAD_LESSONS}


# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────────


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
    check = tried_wire.check_tried_request if case["of"] == "request" else tried_wire.check_tried_reply
    return check(root["it"])


@pytest.mark.parametrize("step", FIXTURE["exchange"], ids=lambda step: step["note"])
def test_reads_the_exchange(step):
    assert tried_wire.check_tried_request(copy.deepcopy(step["request"])) == step["request"]
    check = tried_wire.check_tried_reply if step["status"] == 200 else wire.check_error_reply
    assert check(copy.deepcopy(step["reply"])) == step["reply"]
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


class Rack(Ideas):
    """A run with a worker and a LEAD in the project's repository, and the three stores of the operator's evidence."""

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.live["rs-dev-c"]["cwd"] = self.rows[0]["path"]
        self.stores = self.map.tried
        for store in (self.stores.findings, self.stores.reviews, self.stores.lessons):
            object.__setattr__(store, "clock", self.clock)
        with self.runs.db.write() as conn:
            conn.execute("UPDATE lead_runs SET lead_identity = ? WHERE id = ?", (LEAD_LINEAGE, self.run_id))
        self.fill()
        with self.runs.db.write() as conn:
            conn.execute("UPDATE lead_steps SET worker_lineage = ? WHERE step_id = 'S2'", (WORKER_LINEAGE,))
        self.switch(finding=True, review=True, lesson=True)

    def switch(self, **on):
        self.rack.switches.save({"set": {SWITCHES[kind]: value for kind, value in on.items()}})

    # What the tests seed.

    def finding(self, number=1, *, lineage=WORKER_LINEAGE, step="S2", run=None, revision=HEAD, **said):
        self.clock.now += 60
        by = FindingProducer(FindingObserver("agent", lineage, "x"), lineage, "x", run or self.run_id, step, None, revision)
        return self.stores.findings.capture(report(f"sub-boats-{number:02}", **said), by).id

    def review(self, *, target="step:1.2", revision=HEAD, lineage=WORKER_LINEAGE, bound=True):
        """The audit of a step that ended with a report. `bound`: the run asked for it. Else the operator pressed for it."""
        self.clock.now += 60
        about = {**AUDITS["unsaved"]["review"]["target"], "lineage": lineage, "revision": revision}
        store, held = self.stores.reviews, AUDITS["unsaved"]
        audit = store.reserve(about, label="x", model="opus").review.id
        store.pin(audit, DIGEST)
        store.send(audit)
        store.finish(audit, ReportEnd({**held["report"], "target": about}, held["review"]["counts"], held["review"]["usage"]))
        if bound:
            with self.runs.db.write() as conn:
                conn.execute(
                    "INSERT INTO lead_reviews (run_id, target, revision, state, audit, at, until) VALUES (?, ?, ?, 'bound', ?, 0, 0)",
                    (self.run_id, target, revision, audit),
                )
        return audit

    def lesson(self, subject=None, *, repository=BOATS):
        """The draft that a reading of the run, or of the problem of a finding, came to."""
        self.clock.now += 60
        answer, evidence = copy.deepcopy(ANSWERS["lesson"]), copy.deepcopy(PACKET["evidence"])
        for part in (*answer["tried"], answer["lesson"]):
            part.update({name: f"{MARKER} {part[name]}" for name in ("what", "why", "cue", "lesson") if name in part})
        for item in evidence:
            item["text"] = f"{MARKER} {item['text']}"
        with self.runs.db.write() as conn:
            made = self.stores.lessons._draft(conn, subject or self.run_id, repository, 1, answer, evidence, int(self.clock.now))
        return made["id"]

    # What they ask.

    def result(self, project):
        return self.ask_map({"op": "runs", "project": project})["runs"][0]["record"]["id"]

    def tree(self, project, **more):
        return self.ask_map({"op": "tree", "project": project, "ref": self.result(project), "known_at": None, **more})

    def tried(self, project, *, known_at=None, headers=OPERATOR, status=200, **more):
        page = self.tree(project)["page"]
        asked = {"op": "tried", "project": project, "ref": page["selection"]["ref"], "known_at": known_at, "rev": page["rev"]}
        response, text = self.rack.call("POST", "/map", {**asked, **more}, headers=headers)
        assert response.status == status, text
        assert response.getheader("Cache-Control") == "no-store"
        reply = json.loads(text)
        return tried_wire.check_tried_reply(reply) if status == 200 else reply

    def step_ref(self, project, step):
        return wire.source_id(project, {"kind": "step", "run": self.run_id, "step": step})

    def everything_for(self, project, session):
        """The bytes of every answer that a session, or the page with no secret, can have of the project."""
        ref, run = self.result(project), self.run_ref(project)
        of = {"project": project}
        asked = [
            {"op": "projects"},
            {"op": "runs", **of},
            {"op": "tree", **of, "ref": ref, "known_at": None},
            *({"op": "select", **of, "ref": each, "known_at": None} for each in (None, run, ref)),
            {"op": "select", **of, "ref": run, "known_at": None, "limit": 1},
            *(
                {"op": "source", **of, "source": each}
                for each in (run, self.step_ref(project, "S1"), self.step_ref(project, "S2"))
            ),
            *({"op": "search", **of, "text": text, "known_at": None} for text in ("which", MARKER, "lesson")),
            {"op": "history", **of, "record": ref},
            {"op": "card", **of, "card": ref},
            {"op": "tried", **of, "ref": ref, "known_at": None, "rev": 1},
            *({"op": op, **of} for op in ("digest", "allocate_slots")),
            {"op": "mark_seen", **of, "card": ref, "rev": 1},
            {"op": "digest_limit", "limit": 0},
            {"op": "next_questions", **of},
            {"op": "near", "path": "which.py"},
            {"op": "features", **of},
            {"op": "preview_features", **of, "if_version": 0, "features": [], "overrides": []},
            {"op": "project_direction", **of},
            {"op": "feature_history", **of, "feature": None},
            {"op": "timeline_at", **of, "feature": None, "cutoff": None, "known_at": None, "ref": None, "file": None},
            {"op": "goals", **of},
            {"op": "cases_at", **of},
            {"op": "revisits", **of},
            {"op": "proposals", **of},
            {"op": "trace_followup", **of},
            {"op": "show_note", **of, "proposal": "proposal-" + "0" * 12},
            {"op": "take_note", "ref": "sha256:" + "0" * 64},
        ]
        headers = {} if session else PAGE
        said = []
        for request in asked:
            response, text = self.rack.call("POST", "/map", request, pane=PANE_OF.get(session or ""), headers=headers)
            said.append((request["op"], response.status, text))
        return said


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


@pytest.fixture
def boats(rack):
    return rack.enroll()["id"]


def kinds(reply):
    return [row["kind"] for row in reply["rows"]]


def areas(reply):
    return {area["kind"]: (area["state"], area["reason"]) for area in reply["coverage"]}


# ── Nobody else can tell ──────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("session", ["rs-dev-a", "rs-dev-c", None], ids=["worker", "lead", "a page with no secret"])
@pytest.mark.parametrize("case", ["as it is", "a stale audit", "lessons are off", "a repository that is not proven"])
def test_every_answer_is_the_same_bytes_with_the_lesson_and_without_it(rack, boats, session, case):
    """The lesson is behind a finding, beside a review, and of the run that an idea of the operator was found in."""
    found = rack.finding()
    rack.review(revision="e" * 40 if case == "a stale audit" else HEAD)
    rack.select(boats, rack.run_ref(boats))
    rack.pin(boats, origin=rack.run_ref(boats), evidence=[rack.step_ref(boats, "S2")])
    before = rack.everything_for(boats, session)
    assert {op for op, status, _text in before if status == 200} == {
        *("projects", "runs", "tree", "select", "source", "search", "history", "card", "features", "preview_features"),
        *(["near"] if session else []),
    }
    now, events = rack.clock.now, rack.events()

    repository = KITES if case == "a repository that is not proven" else BOATS
    rack.lesson(repository=repository)
    rack.lesson(found, repository=repository)
    rack.switch(lesson=case != "lessons are off")
    rack.clock.now = now
    if case in ("as it is", "a stale audit"):  # and it is there: the operator has it, before anybody else asks again
        assert MARKER in json.dumps(rack.tried(boats))
    after = rack.everything_for(boats, session)
    assert after == before
    assert MARKER.encode() not in b"".join(text for _op, _status, text in after)
    assert rack.events() == events


def test_a_finding_and_a_review_change_no_answer_either(rack, boats):
    rack.everything_for(boats, None)
    before = {who: rack.everything_for(boats, who) for who in ("rs-dev-a", "rs-dev-c", None)}
    now = rack.clock.now
    rack.finding(description="The sheet tears")
    rack.review()
    rack.clock.now = now
    assert len(rack.tried(boats)["rows"]) == 3
    assert {who: rack.everything_for(boats, who) for who in before} == before


def test_the_next_question_is_the_same_with_a_lesson_and_without_it_for_the_operator_too(rack, boats):
    rack.select(boats, rack.run_ref(boats))
    rack.pin(boats, title="Would wax help?", test="Wax one of two", origin=rack.run_ref(boats))
    asked = {"op": "next_questions", "project": boats}
    before = rack.rack.call("POST", "/map", asked, headers=OPERATOR)[1]
    now = rack.clock.now
    rack.lesson()
    rack.clock.now = now
    after = rack.rack.call("POST", "/map", asked, headers=OPERATOR)[1]
    assert json.loads(after)["questions"] and after == before


@pytest.mark.parametrize("session", ["rs-dev-a", "rs-dev-c"])
def test_no_pane_is_told_even_with_the_operators_secret(rack, boats, session):
    rack.lesson()
    page = rack.tree(boats)["page"]
    asked = {"op": "tried", "project": boats, "ref": page["selection"]["ref"], "known_at": None, "rev": page["rev"]}
    for headers in ({}, OPERATOR):
        response, text = rack.rack.call("POST", "/map", asked, pane=PANE_OF[session], headers=headers)
        assert (response.status, json.loads(text)["code"]) == (403, "not_operator")
    assert rack.tried(boats, headers=PAGE, status=403)["code"] == "not_operator"


@pytest.mark.parametrize("what", ["a card", "an idea"])
def test_a_session_that_works_for_a_lesson_keeps_nothing_on_the_map(rack, boats, what):
    rack.live["rs-dev-a"]["lineage"][LESSON_STAMP] = True
    events = rack.events()
    if what == "an idea":
        said = rack.ask_map(rack.keep(boats, op="propose"), session="rs-dev-a", status=403)
    else:
        card = {"press": "press-boats-1", "title": MARKER, "outcome": "It holds.", "how": "By hand.", "weakest": "One sheet."}
        body = {**card, "next": None, "scope": None, "pr": None, "evidence": []}
        response, text = rack.rack.call("POST", "/turn/result", body, pane=PANE_OF["rs-dev-a"])
        assert response.status == 403
        said = json.loads(text)
    assert (said["code"], said["error"]) == ("no_session", FOR_A_LESSON)
    assert rack.events() == events
    assert rack.ask_map({"op": "projects"}, session="rs-dev-a")["projects"], "it reads like any other"


def test_no_row_of_the_rack_says_that_a_session_works_for_a_lesson_and_a_restore_still_knows(rack):
    before = rack.rack.call("GET", "/snapshot")[1]
    rack.live["rs-dev-a"]["lineage"][LESSON_STAMP] = True
    after = rack.rack.call("GET", "/snapshot")[1]
    rows = [
        {row["session"]: row["lineage"] for row in json.loads(text)["sessions"] if "lineage" in row} for text in (before, after)
    ]
    assert rows[0] == rows[1] and rows[1]["rs-dev-a"] == {"id": WORKER_LINEAGE}


def test_a_session_that_such_a_one_starts_is_marked_too(monkeypatch):
    stamped = json.dumps({"id": WORKER_LINEAGE, "purpose": "fix", LESSON_STAMP: True})
    monkeypatch.setattr(
        "tldrack.session_lineage.subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout=stamped)
    )
    child = prepare_lineage("rs-dev-a")
    assert child[LESSON_STAMP] is True and "purpose" not in child


def test_the_stamp_of_such_a_session_survives_a_restore_and_no_other_value_is_one():
    lineage = {"id": WORKER_LINEAGE, LESSON_STAMP: True}
    assert clean_lineage(lineage) == lineage
    for value in (1, "true", False, None):
        assert LESSON_STAMP not in clean_lineage({**lineage, LESSON_STAMP: value})


def test_the_store_of_the_map_takes_none_of_the_operators_kinds():
    assert not set(tried_wire.MAP_TRIED_KINDS) & {*wire.MAP_SOURCE_KINDS, *wire.MAP_NODE_KINDS}
    for ref in ("f-000000000001", "audit-000000000001", "L-00000001"):
        with pytest.raises(wire.MapInvalid):
            wire._ref("evidence", ref)


# ── The projection ────────────────────────────────────────────────────────────────────────────────────────────────


def traced(name, origins="", names=""):
    return Traced(name, frozenset(origins.split()), frozenset(names.split()))


def shown(things, audience):
    return [each.id for each in audience_projection(things, audience)]


STEP, GOAL = traced("step", "step"), traced("goal", names="step lesson")
LESSON = traced("lesson", "lesson", "finding")


def test_what_is_made_of_a_hidden_thing_goes_with_it_and_the_order_stays():
    kept = [STEP, traced("idea", "step", "step"), traced("count", names="idea step")]
    hidden = [traced("finding", "finding", "step"), LESSON, GOAL, traced("rank", names="goal idea")]
    mixed = [hidden[3], kept[0], hidden[0], kept[1], hidden[2], hidden[1], kept[2]]
    assert shown(mixed, WORKER) == shown(kept, WORKER) == ["step", "idea", "count"]
    everything = audience_of(Caller(None, page=True), lambda _kind: True)
    assert shown(mixed, everything) == [each.id for each in mixed]


@pytest.mark.parametrize("off", ["finding", "lesson"])
def test_a_lesson_that_was_reached_through_a_finding_needs_both(off):
    audience = audience_of(Caller(None, page=True), lambda kind: kind != off)
    left = shown([STEP, traced("finding", "finding", "step"), LESSON, GOAL], audience)
    assert "lesson" not in left and "goal" not in left and "step" in left


def test_one_open_way_to_a_thing_is_enough_and_an_unknown_one_is_none():
    audience = audience_of(Caller(None, page=True), lambda kind: kind == "finding")
    ways = [traced("finding", "finding", "audit"), traced("finding", "finding", "step"), STEP]
    assert shown(ways, audience) == ["finding", "step"]
    assert shown([traced("idea", "step", "nobody-traced-it"), traced("from-nowhere")], audience) == []


def test_a_worker_is_never_asked_which_switches_are_on():
    def asked(_kind):
        pytest.fail("a worker's view depends on no switch")

    for caller in (Caller("no secret", page=True), Caller("no secret", pane=True), Caller(None, pane=True)):
        assert audience_of(caller, asked) == WORKER


# ── The operator ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_operator_sees_what_was_tried_with_its_verdict_its_reason_and_what_that_rests_on(rack, boats):
    lesson = rack.lesson()
    reply = rack.tried(boats)
    assert kinds(reply) == ["lesson"] * 3
    assert [row["verdict"] for row in reply["rows"]] == ["hurt", "helped", "confounded"]
    first, _second, last = reply["rows"]
    tried = ANSWERS["lesson"]["tried"][0]
    assert (first["what"], first["reason"]) == (f"{MARKER} {tried['what']}", f"{MARKER} {tried['why']}")
    assert (first["id"], first["about"], last["about"]) == (lesson, rack.step_ref(boats, "S1"), rack.run_ref(boats))
    assert [cited["label"] for cited in first["citations"]] == ["brief", "ci", "tell"]
    assert all(cited["text"].startswith(MARKER) and cited["source"] == first["about"] for cited in first["citations"])
    assert [cited["source"] for cited in last["citations"]] == [rack.step_ref(boats, "S2"), None]
    assert not {"given", "held_out", "assignments"} & set(json.dumps(reply).replace('"', " ").split())
    on_tree = {source["id"] for source in rack.tree(boats)["page"]["sources"]}
    assert {row["about"] for row in reply["rows"]} <= on_tree


def test_a_finding_is_as_the_operator_left_it_and_of_the_step_that_reported_it(rack, boats):
    rack.tree(boats)
    found = rack.finding(description="The sheet tears")
    rack.finding(2, step=None, lineage=LEAD_LINEAGE, revision=None, description="The press is loud")
    rack.finding(3, run="R0101-0a0a", description="Of another run")
    rack.finding(4, step="S9", description="Of a step that is not on the tree")
    early = int(rack.clock.now)
    rack.clock.now += 60
    rack.stores.findings.transition(FindingDecision(decision="dismiss", id=found, if_rev=1, reason="Only wet sheets tear"))
    rows = {row["what"]: row for row in rack.tried(boats)["rows"]}
    assert set(rows) == {"The sheet tears", "The press is loud"}
    tears, loud = rows["The sheet tears"], rows["The press is loud"]
    assert (tears["verdict"], tears["reason"]) == ("dismissed", "Only wet sheets tear")
    assert (tears["about"], tears["standing"]) == (rack.step_ref(boats, "S2"), "current")
    assert (loud["verdict"], loud["reason"], loud["about"]) == ("open", None, rack.run_ref(boats))
    assert loud["standing"] == "unknown"
    then = next(row for row in rack.tried(boats, known_at=early)["rows"] if row["id"] == found)
    assert (then["verdict"], then["reason"]) == ("open", None)


def test_a_review_of_an_earlier_head_stays_and_says_so(rack, boats):
    merged, earlier = rack.review(), rack.review(revision="e" * 40)
    rack.review(lineage=LINEAGES["rs-dev-b"], target="step:9.9")
    pressed = rack.review(revision=HEAD, target="final", bound=False)
    rack.review(revision="f" * 40, bound=False)  # the operator's own, of what the step never delivered
    standing = {row["id"]: row["standing"] for row in rack.tried(boats)["rows"]}
    assert pressed == merged, "one target has one audit"
    assert standing == {merged: "current", earlier: "stale"}
    rack.stores.reviews.mark_freshness(merged, {"state": "stale", "checked_at": rack.clock.now + 1})
    rows = [row for row in rack.tried(boats)["rows"] if row["id"] == merged]
    assert {row["standing"] for row in rows} == {"stale"}
    report_of = AUDITS["unsaved"]["report"]
    assert [row["what"] for row in rows] == [task["text"] for task in report_of["tasks"]]
    assert [(row["verdict"], row["reason"]) for row in rows] == [
        (said["verdict"], said["checked"]) for said in report_of["coverage"]
    ]


def test_a_defect_that_a_review_was_saved_as_goes_when_either_of_them_is_off(rack, boats):
    audit = rack.review(target="final", revision="sha256:" + "a" * 64)
    by = FindingProducer(FindingObserver("reviewer", audit, "R"), WORKER_LINEAGE, "x", None, None, "turn-a-4", HEAD)
    saved = rack.stores.findings.capture(report("sub-of-a-review"), by).id
    rack.stores.reviews.mark_saved(audit, "concern-1", finding=saved, rev=1)
    rack.lesson(saved)
    reply = rack.tried(boats)
    assert sorted(set(kinds(reply))) == ["finding", "lesson", "review"]
    assert {row["about"] for row in reply["rows"]} == {rack.run_ref(boats)}
    rack.switch(review=False)
    reply = rack.tried(boats)
    assert reply["rows"] == [] and areas(reply) == {
        "finding": ("unavailable", "not_checked"),
        "review": ("unavailable", "off"),
        "lesson": ("missing", "none_recorded"),
    }
    rack.switch(review=True, finding=False)
    reply = rack.tried(boats)
    assert set(kinds(reply)) == {"review"} and areas(reply)["lesson"] == ("unavailable", "not_checked")


def test_what_is_off_is_not_read(rack, boats, monkeypatch):
    rack.finding(), rack.review(), rack.lesson()
    for kind, stores in (("finding", "findings"), ("review", "reviews"), ("lesson", "lessons")):
        rack.switch(finding=True, review=True, lesson=True)
        rack.switch(**{kind: False})
        with monkeypatch.context() as patch:
            store = type(getattr(rack.stores, stores))
            for name in {"detail", "page", "history"} & set(vars(store)):
                patch.setattr(store, name, lambda *_a, **_k: pytest.fail("it is off"))
            reply = rack.tried(boats)
        assert kind not in kinds(reply) and len(set(kinds(reply))) == 2 and areas(reply)[kind] == ("unavailable", "off")


def test_a_switch_that_is_turned_off_half_way_leaves_nothing_of_that_kind(rack, boats, monkeypatch):
    rack.lesson()
    read = LessonStore.detail

    def then_off(store, asked):
        rack.switch(lesson=False)
        return read(store, asked)

    monkeypatch.setattr(LessonStore, "detail", then_off)
    reply = rack.tried(boats)
    assert reply["rows"] == [] and areas(reply)["lesson"] == ("unavailable", "off")
    rack.switch(lesson=True)
    page = rack.tree(boats)["page"]

    def map_off(store, asked):
        rack.rack.switches.save({"set": {PROJECT_MAP: False}})
        return read(store, asked)

    monkeypatch.setattr(LessonStore, "detail", map_off)
    asked = {"op": "tried", "project": boats, "ref": page["selection"]["ref"], "known_at": None, "rev": page["rev"]}
    assert MARKER not in json.dumps(rack.ask_map(asked, headers=OPERATOR, status=503))


def test_a_lesson_of_another_repository_and_a_dropped_one_are_no_evidence(rack, boats):
    lesson = rack.lesson(repository=KITES)
    reply = rack.tried(boats)
    assert reply["rows"] == [] and areas(reply)["lesson"] == ("unavailable", "unproven_scope")
    assert MARKER not in json.dumps(reply)
    found = rack.finding()
    kept = rack.lesson(found)
    assert {row["id"] for row in rack.tried(boats)["rows"]} == {found, kept}
    rack.stores.lessons.decide({"action": "drop", "id": kept, "if_rev": 1})
    assert {row["id"] for row in rack.tried(boats)["rows"]} == {found}
    assert lesson != kept


def test_a_run_that_is_not_proven_to_be_the_projects_gives_nothing(rack, boats, monkeypatch):
    rack.finding(), rack.review(), rack.lesson()
    page = rack.tree(boats)["page"]
    monkeypatch.setattr("tldrack.project_map.run_index.RunIndex.runs_of", lambda *_asked: [])
    asked = {"op": "tried", "project": boats, "ref": page["selection"]["ref"], "known_at": None, "rev": page["rev"]}
    reply = tried_wire.check_tried_reply(json.loads(rack.rack.call("POST", "/map", asked, headers=OPERATOR)[1]))
    assert reply["rows"] == [] and set(areas(reply).values()) == {("unavailable", "unproven_scope")}


def test_a_session_with_more_than_is_looked_through_says_so(rack, boats, monkeypatch):
    for name in ("FINDINGS_LOOKED", "REVIEWS_LOOKED"):
        monkeypatch.setattr(f"tldrack.project_map.review_sources.{name}", 1)
    rack.finding(), rack.review(), rack.review(revision="e" * 40, bound=False)
    newest = rack.finding(2)
    reply = rack.tried(boats)
    assert [row["id"] for row in reply["rows"] if row["kind"] == "finding"] == [newest]
    assert areas(reply)["finding"] == areas(reply)["review"] == ("partial", "limit")


def test_a_view_of_the_past_has_only_what_was_there_and_the_reply_is_bounded(rack, boats, monkeypatch):
    rack.tree(boats)
    then = int(rack.clock.now)
    rack.finding(), rack.review(), rack.lesson()
    past = rack.tried(boats, known_at=then)
    assert past["rows"] == [] and set(areas(past).values()) == {("missing", "none_recorded")}
    whole = rack.tried(boats)
    monkeypatch.setattr("tldrack.project_map.review_sources.MAP_TRIED_MAX", 4)
    cut = rack.tried(boats)
    assert cut["rows"] == whole["rows"][:4] and cut["cut"] and not whole["cut"]
    assert areas(cut) == {"finding": ("partial", "limit"), "review": ("partial", "limit"), "lesson": ("covered", None)}


def test_a_secret_in_a_text_is_not_shown_and_a_long_one_is_cut(rack, boats):
    token = "ghp_" + "a1B2" * 9
    rack.finding(description=f"The press printed {token} " + "word " * 600)
    (row,) = rack.tried(boats)["rows"]
    assert token not in json.dumps(row) and len(row["what"]) <= wire.MAP_TEXT_MAX


def test_it_opens_no_run_and_is_of_a_tree_that_is_there(rack, boats, monkeypatch):
    page = rack.tree(boats)["page"]
    asked = {"op": "tried", "project": boats, "ref": page["selection"]["ref"], "known_at": None, "rev": page["rev"]}
    events = rack.events()
    monkeypatch.setattr("tldrack.project_map.reads.open_run", lambda *_args: pytest.fail("a run was opened"))
    assert rack.rack.call("POST", "/map", asked, headers=OPERATOR)[0].status == 200
    assert rack.events() == events
    for code, change in (("ahead", {"rev": page["rev"] + 1}), ("unknown_ref", {"ref": "result-aaaaaaaaaaaa"})):
        rack.refused(code, {**asked, **change}, headers=OPERATOR)
    rack.refused("invalid", {"op": "tried", "project": boats, "ref": asked["ref"], "known_at": None}, headers=OPERATOR)
