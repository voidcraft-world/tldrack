"""Which side of the brief comparison a step gets (`project_map/assignment.py`), inside the claim of its first spawn
(`LeadRuns.note_spawn`), beside the lessons' own draw (`lessons/assign.py`): one side for each step, two of a pair on two sides, no
lookup under the write lock, and no fault of either draw that costs the other, or the worker, anything.

The bridge, its LEAD store and its map are real (`test_map_questions.py` `Rack`)."""

import json
import random
import sqlite3
import threading
import time
from collections import Counter

import pytest
from test_findings import HeldDb
from test_map_questions import COLD, Rack
from test_map_routes import KITES

from tldrack.features import LEAD_LESSONS, PROJECT_MAP
from tldrack.lead.runs import LeadError, LeadRuns
from tldrack.project_map import assignment, near, trial
from tldrack.project_map.access import Caller
from tldrack.project_map.assignment import MapAssignment, assigned_in, compare_briefs, counts_in, stop_comparing
from tldrack.project_map.ops import MapCall
from tldrack.project_map.store import MapRefused
from tldrack.rack_db import RackDb

#: No test waits this long. A busy machine must not turn a slow lookup or thread into another result.
PATIENCE = 60.0
FITS, FITS_NOT = "Files:\n  src/fold.py\n\nChange: Fold it.", "Files:\n  docs/rain.md\n\nChange: Water the fern."


class Field(Rack):
    """Steps that are spawned as the bridge spawns them, in a project whose briefs are compared."""

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.db, self.logged = self.map.store.db, []
        self.draw = lambda: 0.0
        for each in self.runs.first_spawn:
            if isinstance(each, MapAssignment):
                each._wait = PATIENCE
        self.project = self.enroll()["id"]
        self.card = self.write(self.project, "Wax holds", None, scope=COLD)
        with self.db.write() as conn:
            conn.execute("UPDATE lead_runs SET spawn_cap = 999")

    def consent(self, project=None):
        project = project or self.project
        trial.begin_pilot(MapCall(self.map, Caller(not_operator=None), self.map.store.opened(project)))
        compare_briefs(self.map.store, project)

    def hook(self, **more):
        return MapAssignment(self.map, log=self.logged.append, chance=lambda: self.draw(), **{"wait": PATIENCE, **more})

    def leads(self, *others, db=None, hook=None, first=False):
        """The LEAD store of a bridge that starts now. `others` listen too, before the map or after it."""
        hook = hook or self.hook()
        listeners = [hook, *others] if first else [*others, hook]
        return LeadRuns(db or self.db, clock=self.clock, first_spawn=listeners, before_spawn=hook.prepare)

    def pending(self, step, brief=FITS, kind="change", run=None):
        self.runs.add_step(run or self.run_id, step_id=step, title=f"Step {step}", brief=brief, kind=kind)
        return step

    def spawn(self, step, runs=None, *, run=None, state="pending", **more):
        claimed = {"branch": "b", "session": "s", "profile": "a", "follow_up": False, **more}
        return (runs or self.leads()).note_spawn(run or self.run_id, step, expect=(state,), **claimed)

    def given(self, step="S1", run=None):
        with self.db.read() as conn:
            return assigned_in(conn, run or self.run_id, step)

    def side(self, step="S1"):
        found = self.given(step)
        return found.arm if found is not None else None

    def counts(self):
        with self.db.read() as conn:
            return {arm: count for arm, count in counts_in(conn, self.project).items() if count}

    def events_of(self, step):
        return self.sql("SELECT kind, detail FROM lead_events WHERE run_id = ? AND step_id = ? ORDER BY id", self.run_id, step)

    def sql(self, statement, *args):
        with self.db.write() as conn:
            return [tuple(row) for row in conn.execute(statement, args)]


@pytest.fixture
def bare(tmp_path, monkeypatch):
    """Nobody has asked for a comparison."""
    built = Field(tmp_path, monkeypatch)
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


@pytest.fixture
def field(bare):
    bare.consent()
    return bare


# ── The sides ─────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("draw", "sides"), [(0.0, ["brief", "excerpt"]), (0.4999, ["brief", "excerpt"]), (0.5, ["excerpt", "brief"])]
)
def test_the_first_of_a_pair_has_an_even_chance_and_the_second_gets_the_other_side(field, draw, sides):
    draws = iter([draw])
    field.draw = lambda: next(draws)
    for step in ("S1", "S2"):
        field.spawn(field.pending(step))
    assert [field.side(step) for step in ("S1", "S2")] == sides


def test_every_two_matching_steps_are_on_two_sides_on_a_new_bridge_each_time(field):
    field.draw = random.Random(43).random
    sides = []
    for number in range(1, 41):
        field.spawn(field.pending(f"S{number}"))
        sides.append(field.side(f"S{number}"))
        if number % 7 == 0:
            field.spawn(field.pending(f"S{100 + number}", FITS_NOT))
    pairs = [tuple(sides[at : at + 2]) for at in range(0, 40, 2)]
    assert all(sorted(pair) == ["brief", "excerpt"] for pair in pairs)
    assert min(Counter(pair[0] for pair in pairs).values()) > 4, "and which one is first is not fixed"
    assert field.counts() == {"brief": 20, "excerpt": 20, "no_match": 5}


def test_both_sides_store_the_same_evidence_by_its_ids_and_no_words(field):
    for step in ("S1", "S2"):
        field.spawn(field.pending(step))
    one, two = field.given("S1"), field.given("S2")
    assert one.evidence == two.evidence and one.rev == two.rev == field.map.store.read_as_of(field.project).rev
    assert {(each["path"], each["kind"], each["ref"]) for each in one.evidence} >= {("src/fold.py", "tried", field.card)}
    ((kept,),) = set(field.sql("SELECT evidence FROM map_brief_assignments"))
    assert "Wax" not in kept and "folds" not in kept


def test_what_is_exactly_of_a_file_comes_before_a_hint_of_an_earlier_one(field):
    hint = field.write(field.project, "Dry", None, scope={**COLD, "paths": ["src/a/one.py"]})
    field.spawn(field.pending("S1", "Files:\n  src/a/two.py\n  src/fold.py\n\nChange: Fold it."))
    refs = [each["ref"] for each in field.given().evidence if each["kind"] == "tried"]
    assert refs.index(field.card) < refs.index(hint)


def test_each_project_has_its_own_pairs(field):
    kites = field.enroll(KITES, "Kites")["id"]
    field.write(kites, "Wings", None, by="rs-dev-b", scope=COLD)
    field.consent(kites)
    other = field.start("Fold the kites", repo=KITES)
    field.spawn(field.pending("S1"))
    field.spawn(field.pending("S1", run=other), run=other)
    assert field.side() == "brief" and field.given(run=other).arm == "brief", "the second of one project is no second of another"
    assert field.given(run=other).project == kites


def test_a_step_that_is_being_worked_on_is_no_evidence(field):
    field.step("S8", "Mend the rain gauge", session="wt-other")
    field.read(field.project)
    path = "docs/gauge.md"
    call = MapCall(field.map, Caller(not_operator=None), field.map.store.opened(field.project))
    assert [row["kind"] for row in near.near_path(call, path)] == ["active"]
    field.spawn(field.pending("S1", f"Files:\n  {path}\n\nChange: Fold it."))
    assert field.side() == "no_match"


@pytest.mark.parametrize("brief", [FITS_NOT, "Do it.", "Files:\n  ../outside.py\n\nChange: Look."])
def test_a_step_with_nothing_on_its_files_is_counted_and_takes_no_place_in_a_pair(field, brief):
    field.spawn(field.pending("S1"))
    field.spawn(field.pending("S2", brief))
    field.spawn(field.pending("S3"))
    assert [field.side(step) for step in ("S1", "S2", "S3")] == ["brief", "no_match", "excerpt"]
    assert field.given("S2").evidence == []


# ── Who is in it ──────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("why", ["a report", "no repository", "another repository", "map off", "project off", "stopped"])
def test_nothing_is_stored_and_the_map_is_not_asked(field, monkeypatch, why):
    monkeypatch.setattr(near, "load_near", lambda *_args: pytest.fail("the map was asked"))
    if why in ("no repository", "another repository"):
        field.sql("UPDATE lead_runs SET repo = ?", None if why == "no repository" else KITES)
    if why == "map off":
        field.rack.switches.save({"set": {PROJECT_MAP: False}})
    if why == "project off":
        field.operate({"op": "configure", "project": field.project, "if_rev": 1, "enabled": False, "label": None})
    if why == "stopped":
        stop_comparing(field.map.store, field.project)
    field.pending("S1", kind="report" if why == "a report" else "change")
    assert field.spawn("S1")["state"] == "spawning"
    assert field.given() is None and field.counts() == {} and field.logged == []


def test_nothing_is_compared_until_the_operator_says_so_and_only_in_a_trial(bare):
    bare.spawn(bare.pending("S1"))
    with pytest.raises(MapRefused) as refused:
        compare_briefs(bare.map.store, bare.project)
    assert refused.value.code == "off"
    trial.begin_pilot(MapCall(bare.map, Caller(not_operator=None), bare.map.store.opened(bare.project)))
    bare.spawn(bare.pending("S2"))
    assert bare.counts() == {}, "a trial alone is no consent to compare briefs"
    compare_briefs(bare.map.store, bare.project)
    bare.spawn(bare.pending("S3"))
    assert [bare.side(step) for step in ("S1", "S2", "S3")] == [None, None, "brief"]


def test_to_stop_keeps_the_sides_and_to_withdraw_the_trial_removes_them(field):
    store = field.map.store
    field.spawn(field.pending("S1"))
    stop_comparing(store, field.project)
    field.spawn(field.pending("S2"))
    compare_briefs(store, field.project)
    field.spawn(field.pending("S3"))
    assert [field.side(step) for step in ("S1", "S2", "S3")] == ["brief", None, "excerpt"], "the pair goes on"
    trial.withdraw_pilot(store, field.project)
    assert field.counts() == {} and field.sql("SELECT * FROM map_brief_comparisons") == []
    trial.begin_pilot(MapCall(field.map, Caller(not_operator=None), store.opened(field.project)))
    field.spawn(field.pending("S4"))
    assert field.side("S4") is None, "a new trial needs the operator's word again"


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE map_brief_assignments SET arm = 'excerpt'",
        "DELETE FROM map_brief_assignments",
        "INSERT INTO map_brief_assignments (project, run_id, step_id, arm, rev, evidence, at)"
        " SELECT project, run_id, step_id, 'no_match', 1, '[]', 1 FROM map_brief_assignments",
    ],
)
def test_the_file_keeps_the_first_side(field, statement):
    field.spawn(field.pending("S1"))
    with pytest.raises(sqlite3.IntegrityError):
        field.sql(statement)
    assert field.side() == "brief"


def test_the_file_takes_no_step_without_consent(field):
    add = (
        "INSERT INTO map_brief_assignments (project, run_id, step_id, arm, evidence, at) VALUES (?, 'R', 'S', 'failed', '[]', 1)"
    )
    stop_comparing(field.map.store, field.project)
    with pytest.raises(sqlite3.IntegrityError, match="without consent"):
        field.sql(add, field.project)
    trial.withdraw_pilot(field.map.store, field.project)
    with pytest.raises(sqlite3.IntegrityError, match="without a trial"):
        field.sql("INSERT INTO map_brief_comparisons (project, since) VALUES (?, 1)", field.project)


# ── Once ──────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("follow_up", [False, True], ids=["a respawn", "a follow-up"])
@pytest.mark.parametrize("first", ["matched", "no match", "failed", "off"])
def test_a_later_spawn_on_a_new_bridge_keeps_the_first_answer(field, monkeypatch, first, follow_up):
    if first == "off":
        stop_comparing(field.map.store, field.project)
    slow = field.leads(hook=field.hook(wait=0)) if first == "failed" else None
    if slow:
        slow.before_spawn = None
    field.spawn(field.pending("S1", FITS_NOT if first == "no match" else FITS), slow)
    before = field.given()
    assert (before.arm if before else None) == {"matched": "brief", "no match": "no_match", "failed": "failed", "off": None}[
        first
    ]
    compare_briefs(field.map.store, field.project)
    field.write(field.project, "Rain", None, scope={**COLD, "paths": ["docs/rain.md"]})
    monkeypatch.setattr(near, "load_near", lambda *_args: pytest.fail("a later spawn asks nothing"))
    field.draw = lambda: 0.9
    assert field.spawn("S1", state="spawning", follow_up=follow_up)["attempts"] == 2
    assert field.given() == before and sum(field.counts().values()) == (before is not None)


def test_a_claim_that_is_refused_stores_nothing_and_the_next_one_draws(field):
    field.pending("S1")
    field.sql("UPDATE lead_runs SET spawn_cap = 0")
    with pytest.raises(LeadError):
        field.spawn("S1")
    assert field.given() is None
    field.sql("UPDATE lead_runs SET spawn_cap = 9")
    field.draw = lambda: 0.9
    field.spawn("S1")
    assert field.side() == "excerpt"


def at_once(field, *steps):
    """Two bridges claim: the first stops just before its COMMIT, and the second has to wait for it."""
    held, results = HeldDb(field.db.path), {}

    def claim(place, runs):
        try:
            results[place] = field.spawn(steps[place], runs)
        except LeadError as refused:
            results[place] = refused

    one = threading.Thread(target=claim, args=(0, field.leads(db=held)))
    two = threading.Thread(target=claim, args=(1, field.leads(db=RackDb(field.db.path))))
    one.start()
    assert held.inside.wait(PATIENCE)
    two.start()
    two.join(0.3)
    assert two.is_alive()
    held.release.set()
    one.join(PATIENCE)
    two.join(PATIENCE)
    return results[0], results[1]


def test_two_steps_at_once_are_a_pair(field):
    at_once(field, field.pending("S1"), field.pending("S2"))
    assert [field.side(step) for step in ("S1", "S2")] == ["brief", "excerpt"]


def test_one_step_claimed_twice_at_once_has_one_side_and_one_worker(field):
    field.pending("S1")
    claimed, refused = at_once(field, "S1", "S1")
    assert claimed["state"] == "spawning" and refused.status == 409
    assert field.counts() == {"brief": 1}


# ── The map is asked before the claim ─────────────────────────────────────────────────────────────────────────────


def test_the_map_is_asked_while_nobody_holds_the_write_lock_and_never_after(field, monkeypatch):
    asked, original, claim = [], near.load_near, LeadRuns._claim_spawn

    def looks(call):
        with RackDb(field.db.path).write():  # waits, and then fails, while a claim is open
            asked.append(call.project.id)
        return original(call)

    def claims(*args, **more):
        monkeypatch.setattr(near, "load_near", lambda *_args: pytest.fail("the map was asked inside the claim"))
        return claim(*args, **more)

    monkeypatch.setattr(near, "load_near", looks)
    monkeypatch.setattr(LeadRuns, "_claim_spawn", claims)
    field.spawn(field.pending("S1"))
    assert asked == [field.project] and field.side() == "brief"


def test_the_project_is_read_once_however_many_files_a_step_names(field, monkeypatch):
    reads, matched, load, match = [], [], near.load_near, near.match_near
    monkeypatch.setattr(near, "load_near", lambda call: reads.append(call.project.id) or load(call))
    monkeypatch.setattr(near, "match_near", lambda loaded, path: matched.append(path) or match(loaded, path))
    files = ["docs/rain.md", *(f"docs/rain{number}.md" for number in range(assignment.PATHS_MAX)), "src/fold.py"]
    field.spawn(field.pending("S1", "Files:\n  src/fold.py\n" + "".join(f"  {path}\n" for path in files) + "\nChange: Fold it."))
    assert reads == [field.project] and matched == ["src/fold.py", *files[: assignment.PATHS_MAX - 1]]
    assert field.side() == "brief"


def moves(field, monkeypatch):
    """The project learns something between the answer and the claim."""
    return {"after": lambda: field.write(field.project, "Later", None, scope=COLD)}


def ages(field, monkeypatch):
    ticks = iter([0.0, assignment.FRESH_SECONDS + 1])
    return {"hook": {"elapsed": lambda: next(ticks)}}


def raises(field, monkeypatch):
    def fails(*_args):
        raise OSError("walrus-ledger")

    monkeypatch.setattr(near, "load_near", fails)
    return {"logged": "OSError"}


def crawls(field, monkeypatch):
    release, load = threading.Event(), near.load_near
    monkeypatch.setattr(near, "load_near", lambda call: release.wait(PATIENCE) and load(call))
    return {"hook": {"wait": 0.05}, "release": release}


def leaves(field, monkeypatch):
    """The repository is not where the project has it."""
    field.rows.clear()
    return {"logged": "ScopeRefused"}


@pytest.mark.parametrize("fault", [moves, ages, raises, crawls, leaves])
def test_an_answer_that_is_late_old_or_missing_is_a_failure_and_the_worker_starts(field, monkeypatch, fault):
    field.spawn(field.pending("S1"))
    field.pending("S2")
    case = fault(field, monkeypatch)
    hook = field.hook(**case.get("hook", {}))
    runs = field.leads(hook=hook)
    if "after" in case:
        runs.before_spawn = lambda run, step: (hook.prepare(run, step), case["after"]())
    began = time.monotonic()
    step = field.spawn("S2", runs)
    if "release" in case:
        assert time.monotonic() - began < PATIENCE / 2
        case["release"].set()
    assert (step["state"], step["attempts"]) == ("spawning", 1)
    assert field.given("S2").arm == "failed" and field.given("S2").rev is None
    assert field.counts() == {"brief": 1, "failed": 1}
    assert [line.rpartition(" ")[2] for line in field.logged] == ([case["logged"]] if "logged" in case else [])


def test_an_answer_for_another_brief_is_not_used(field):
    """The claim may bring the plan's newer brief (lead/plan_link.py), and that is the one that is looked up."""
    field.spawn(field.pending("S1", FITS_NOT), brief=FITS)
    assert field.side("S1") == "brief"
    hook = field.hook()
    runs = field.leads(hook=hook)
    runs.before_spawn = lambda run, step: hook.prepare(run, {**step, "brief": FITS_NOT})
    field.spawn(field.pending("S2"), runs)
    assert field.side("S2") == "failed"


def test_a_fault_before_the_claim_costs_no_worker(field):
    runs = field.leads()

    def breaks(_run, _step):
        raise RuntimeError("planted")

    runs.before_spawn = breaks
    assert field.spawn(field.pending("S1"), runs)["state"] == "spawning"
    assert field.side() == "failed"


# ── Two draws ─────────────────────────────────────────────────────────────────────────────────────────────────────


class Lessons:
    """The bridge's own lessons, and how often they were asked."""

    def __init__(self, field):
        field.rack.switches.save({"set": {LEAD_LESSONS: True}})
        self.real = next(each for each in field.handler.lead.runs.first_spawn if not isinstance(each, MapAssignment))
        self.calls = Counter()

    def chosen(self, *args):
        self.calls["chosen"] += 1
        self.real.chosen(*args)

    def missed(self, *args):
        self.calls["missed"] += 1
        self.real.missed(*args)


class Throws:
    """A listener that writes where it has no business, and then fails at all it is asked."""

    def chosen(self, conn, _run, _step):
        conn.execute("UPDATE lead_runs SET title = 'changed'")
        conn.execute("DELETE FROM lesson_switch WHERE 0")
        raise RuntimeError("planted")

    missed = chosen


def lesson_arms(field):
    return dict(field.sql("SELECT step_id, arm FROM lesson_assignments"))


@pytest.mark.parametrize("place", [0, 1, 2])
def test_a_listener_that_throws_costs_neither_draw_wherever_it_stands(field, place):
    lessons, hook = Lessons(field), field.hook()
    listeners = [lessons, hook]
    listeners.insert(place, Throws())
    runs = field.leads(hook=hook)
    runs.first_spawn = listeners
    assert field.spawn(field.pending("S1"), runs)["state"] == "spawning"
    assert lessons.calls == {"chosen": 1}
    assert lesson_arms(field) == {"S1": "no_match"} and field.side() == "brief"
    assert field.runs.run(field.run_id)["title"] == "Fold the boats"


@pytest.mark.parametrize("map_first", [True, False])
@pytest.mark.parametrize("broken", ["map_brief_assignments", "lesson_assignments"])
@pytest.mark.parametrize("how", ["ABORT", "ROLLBACK"])
def test_a_fault_of_one_draw_never_erases_the_other(field, map_first, broken, how):
    """ROLLBACK undoes the whole transaction, as a full disk does: the claim and what the other draw wrote as well."""
    lessons = Lessons(field)
    when = "WHEN NEW.arm <> 'failed'" if broken == "map_brief_assignments" else ""
    field.sql(f"CREATE TRIGGER planted AFTER INSERT ON {broken} {when} BEGIN SELECT RAISE({how}, 'planted'); END")
    step = field.spawn(field.pending("S1"), field.leads(lessons, first=map_first))
    assert (step["state"], step["attempts"]) == ("spawning", 1)
    assert field.runs.run(field.run_id)["spawns"] == 1
    assert [kind for kind, _ in field.events_of("S1")] == ["spawned"]
    if broken == "map_brief_assignments":
        assert lesson_arms(field) == {"S1": "no_match"} and field.side() == "failed"
        assert lessons.calls["missed"] == 0
    else:
        assert lesson_arms(field) == {} and field.side() == "brief"
        assert field.sql("SELECT unassigned FROM lesson_switch") == [(1,)]


def test_when_every_part_of_both_undoes_everything_the_worker_still_starts(field):
    lessons = Lessons(field)
    for number, (table, event) in enumerate(
        [
            ("map_brief_assignments", "INSERT"),
            ("lesson_assignments", "INSERT"),
            ("lesson_switch", "INSERT"),
            ("lesson_switch", "UPDATE"),
        ]
    ):
        field.sql(f"CREATE TRIGGER planted{number} AFTER {event} ON {table} BEGIN SELECT RAISE(ROLLBACK, 'planted'); END")
    step = field.spawn(field.pending("S1"), field.leads(lessons))
    assert (step["state"], step["attempts"], field.runs.run(field.run_id)["spawns"]) == ("spawning", 1, 1)
    assert field.given() is None and lesson_arms(field) == {}


def test_the_side_does_not_depend_on_the_lesson_and_no_table_of_lessons_is_read(field):
    seen, hook = [], field.hook()
    field.pending("S1")
    run, step = field.runs.run(field.run_id), field.runs.step(field.run_id, "S1")
    hook.prepare(run, step)
    with field.db.write() as conn:
        conn.set_trace_callback(seen.append)
        hook.chosen(conn, run, step)
        conn.set_trace_callback(None)
    assert seen and not [statement for statement in seen if "lesson" in statement]


# ── Nobody is told ────────────────────────────────────────────────────────────────────────────────────────────────


def test_nothing_but_its_own_table_differs_between_the_two_sides(field):
    told = {}
    for step, side in (("S1", "brief"), ("S2", "excerpt")):
        row = field.spawn(field.pending(step))
        assert field.side(step) == side
        service = field.handler.lead
        run = field.runs.run(field.run_id)
        said = [row, field.events_of(step), service._worker_prompt(run, row)]
        told[side] = json.dumps(said, default=str).replace(step, "STEP").replace(f'"ord": {row["ord"]}', "")
        told[side] = told[side].replace(str(row["spawned_at"]), "")
    assert told["brief"] == told["excerpt"]
    with field.db.read() as conn:
        tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        rest = [
            tuple(row)
            for table in tables
            if not table.startswith(("map_brief", "sqlite"))
            for row in conn.execute(f"SELECT * FROM {table}")
        ]
    assert "excerpt" not in str(rest) and "map_brief" not in str(rest)
    assert field.logged == [] and "excerpt" not in json.dumps(field.handler.lead.state_view(), default=str)


# ── The bridge ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_bridge_has_both_draws_and_asks_their_switches_at_every_spawn(field):
    for step, map_on, lessons_on in (("S1", True, True), ("S2", True, False), ("S3", False, True), ("S4", False, False)):
        field.rack.switches.save({"set": {PROJECT_MAP: map_on, LEAD_LESSONS: lessons_on}})
        field.spawn(field.pending(step), field.runs)
        assert (field.given(step) is not None) == map_on
        assert (step in lesson_arms(field)) == lessons_on
    assert field.counts() == {"brief": 1, "excerpt": 1}
