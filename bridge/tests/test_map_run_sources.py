"""One LEAD run as the project map reads it (`tldrack/project_map/run_sources.py` and `links.py`): replays what a run can come to,
through the stores that a real one is kept in, and holds every page of it to the wire."""

import json
import os
import subprocess

import pytest
from lead_fakes import H1, H2, build, launch_and_start, ok, publish, worker_appears

from tldrack.lead.plan_link import plan_step_of
from tldrack.plans import PlanStore, plan_key
from tldrack.project_map import run_sources, wire
from tldrack.project_map.links import areas, exact_links, step_view, to_store
from tldrack.project_map.run_sources import run_records
from tldrack.project_map.store import MapEvent, MapStore, what_was_read

PROJECT = "prj-0123456789ab"
REPO = "repo-1"
PLAN = "/work/app/docs/plan.html"
WORKER = "22222222-2222-4222-8222-222222222222"
ANSWERED_FROM = "http://localhost:7682"
PR = "https://github.com/o/r/pull/7"
MERGED = {"pr": 7, "url": PR, "head": H1, "commit": "d" * 40, "by": "close"}


def plan_with(*ids, imported_from=None):
    step = {"phase": "1", "model": "opus", "after": [], "change": "Do it.", "state": "todo"}
    plan = {
        "format": "tldrack-plan/1",
        "title": "Demo",
        "summary": "A demo.",
        "models": [{"id": "opus", "label": "Opus", "use": "all"}],
        "phases": [{"id": "1", "title": "One", "delivers": "it"}],
        "steps": [{**step, "id": each, "title": f"Plan work {each}"} for each in ids],
    }
    return plan | ({"imported_from": imported_from} if imported_from else {})


class World:
    """One run in a store of its own. Each helper leaves a step as the rack would."""

    def __init__(self, tmp_path):
        self.service, self.fake, self.clock = build(tmp_path)
        self.runs, self.inbox = self.service.runs, self.service.inbox
        self.plans = PlanStore(tmp_path / "plans", clock=self.clock)
        self.folder = tmp_path / "reports"
        self.run_id = self.start("Demo run")

    def start(self, title, repo=REPO, plan_path=PLAN):
        identity = f"{len(self.runs.runs(open_only=False)):08d}-1111-4111-8111-111111111111"
        run = self.runs.start(
            lead_identity=identity,
            lead_session="lead-demo",
            profile="a",
            title=title,
            plan_path=plan_path,
            plan_text="# a plan",
            run_dir=lambda run_id: self.folder / run_id,
            repo=repo,
        )
        return run["id"]

    def step(self, step_id, title="Some work", kind="change", *, state="working", lineage=WORKER, session="wt-demo", **more):
        self.clock.now += 60
        self.runs.add_step(self.run_id, step_id=step_id, title=title, brief="Do it.", kind=kind, **more)
        self.runs.event(self.run_id, "spawned", step_id, {"session": session})
        self.runs.update_step(self.run_id, step_id, state=state, worker_session=session, worker_lineage=lineage)

    def close(self, step_id, merged=None, **facts):
        self.clock.now += 60
        at = self.clock.now
        kind = self.runs.step(self.run_id, step_id)["kind"]
        record = {"claim": H1, "killed": True, "at": at, "kind": kind, "delivered": "ready", "pr": PR, "merge": "merged", **facts}
        proof = {"merged": {"at": at, **merged}} if merged else {}
        self.runs.update_step(self.run_id, step_id, state="closed", closed_at=at, close_facts=record, **proof)

    def report(self, step_id, text="What was found.", title="Look into it", **more):
        self.step(step_id, title, "report", **more)
        self.runs.save_report(self.run_id, step_id, text, self.folder)
        self.close(step_id, claim=None, delivered="report")
        return self.folder / f"{step_id}.md"

    def ask(self, title, *steps, answer=None, **more):
        self.clock.now += 60
        asked = {"source": "lead", "detail": "Which one?", "blocking": True, "session": "lead-demo", "run_id": self.run_id}
        key = self.inbox.ask(**{**asked, "title": title, "steps": steps, "session_lineage": WORKER, **more})["key"]
        if answer is not None:
            self.clock.now += 60
            self.inbox.answer(key, "text", answer, via=ANSWERED_FROM)
        return key

    def read(self, run_id=None, **more):
        asked = {"project": PROJECT, "repo": REPO, "run_id": run_id or self.run_id, "clock": self.clock, **more}
        return run_records(self.runs, self.plans, **asked)

    def look(self, run_id=None, **more):
        read = self.read(run_id, **more)
        links = exact_links(read)
        return Look(read, links)


class Look:
    """A read with its links, by the names a test uses."""

    def __init__(self, read, links):
        self.read, self.links = read, links
        self.results = {self.of(record): record for record in read.records if record["kind"] == "result"}
        self.decisions = {record["title"]: record for record in read.records if record["kind"] == "decision"}

    def of(self, record):
        return self.read.sources[record["evidence"][0]]["locator"]["step"]

    def source(self, kind, **named):
        return self.read.sources[self.read.ref(kind, **named)]

    def named(self, ref):
        locator = {**self.read.sources, **self.links.sources}[ref]["locator"]
        return locator.get("step") or locator.get("decision") or locator["run"]

    def joined(self, relation, start_kind, start):
        ref = self.read.ref(start_kind, **({"decision": start} if start_kind == "decision" else {"step": start}))
        edges = [edge for edge in self.links.edges if edge["relation"] == relation and edge["from_id"] == ref]
        return [(self.named(edge["to_id"]), edge["standing"], edge["basis"]) for edge in edges]

    def delivers(self, step):
        return self.joined("delivers", "step", step)

    def unplanned(self, step):
        return self.links.unplanned.get(self.read.ref("step", step=step))


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def page(read, links, view=None):
    """The reply of `select` that this makes, as strict as a page is about it."""
    sources = view.sources if view else [*read.sources.values(), *links.sources.values()]
    records = view.records if view else read.records
    reply = {
        "project": {"id": PROJECT, "label": "Demo"},
        "selection": {"project": PROJECT, "ref": None, "known_at": None},
        "rev": len(read.records) + len(links.edges),
        "read_at": read.read_at,
        "records": sorted(records, key=lambda record: -record["rev"]),
        "sources": list(sources),
        "edges": list(view.edges if view else links.edges),
        "absent": [],
        "coverage": areas(read, links),
        "next_before": None,
    }
    return wire.check_select_reply(json.loads(json.dumps(reply)))


def said(look):
    """All that a read says itself."""
    stamped = ("rev", "observed_at")
    return [{name: value for name, value in item.items() if name not in stamped} for item in to_store(look.read, look.links)]


# ── A proven step and its exact sources ───────────────────────────────────────────────────────────────────────────


def test_a_proven_step_leads_to_its_exact_sources_and_to_no_other_steps(world):
    world.plans.put(PLAN, plan_with("1.1", "1.2"))
    world.report("S1", plan_step="1.1")
    world.step("S2", "Build it", plan_step="1.2")
    world.close("S2", MERGED)
    world.ask("Which way?", "S1", answer="The short one")
    look = world.look()
    page(look.read, look.links)
    view = step_view(look.read, look.links, "S1")
    page(look.read, look.links, view)
    kinds = sorted(source["locator"]["kind"] for source in view.sources)
    assert kinds == ["decision", "plan_step", "report", "run", "step"]
    assert {edge["standing"] for edge in view.edges} == {"exact"}
    assert [record["kind"] for record in view.records] == ["result", "decision"]
    assert [each["title"] for each in view.sources if each["locator"]["kind"] == "plan_step"] == ["Plan work 1.1"]
    assert step_view(look.read, look.links, "S9") is None


def test_the_plans_step_and_the_runs_step_keep_ids_of_their_own(world):
    world.plans.put(PLAN, plan_with("S1", "S2"))
    world.step("S1", plan_step="S2")
    look = world.look()
    assert look.delivers("S1") == [("S2", "exact", "stored_id")]
    (planned,) = look.links.sources.values()
    assert planned["locator"] == {"kind": "plan_step", "plan": plan_key(PLAN), "step": "S2"}
    assert planned["id"] != look.read.ref("step", step="S2") and planned["revision"] is None, "a mirror pins nothing"


def test_the_same_run_reads_the_same_twice(world):
    world.plans.put(PLAN, plan_with("1.1"))
    world.report("S1", plan_step="1.1")
    world.step("S2")
    world.ask("Which way?", "S2")
    first = world.look()
    world.clock.now += 3600
    again = world.look()
    assert said(first) == said(again), "but for what the store says, so it keeps nothing twice"


def test_what_is_kept_names_only_what_comes_before_it(world):
    world.plans.put(PLAN, plan_with("1.1"))
    world.report("S1", plan_step="1.1")
    world.step("S2", "1.1 Demo")
    world.close("S2", MERGED)
    world.ask("Which way?", "S1", "S2", answer="Left")
    world.ask("How far?")
    look = world.look()
    items = to_store(look.read, look.links)
    held = set()
    for item in items:
        named = {*item.get("evidence", ()), *(item[end] for end in ("from_id", "to_id") if end in item)}
        assert named <= held
        held.add(item["id"])
    assert (
        len(held) == len(items) == len({*look.read.sources, *look.links.sources}) + len(look.read.records) + len(look.links.edges)
    )
    came = [record["effective_at"] for record in look.read.records]
    assert came == sorted(came)


def test_what_the_store_says_is_a_placeholder_made_in_one_place(world, monkeypatch):
    world.report("S1")
    monkeypatch.setattr(run_sources, "unstored", lambda item, read_at, place=None: pytest.fail("made here"))
    with pytest.raises(pytest.fail.Exception, match="made here"):
        world.read()
    monkeypatch.undo()
    look = world.look()
    items = to_store(look.read, look.links)
    assert {item["observed_at"] for item in items} == {look.read.read_at}
    assert [item["rev"] for item in items if "rev" in item] == list(range(1, len(look.read.records) + len(look.links.edges) + 1))


# ── What the project's store makes of a read ──────────────────────────────────────────────────────────────────────


@pytest.fixture
def kept(world, tmp_path):
    """The store of the same file as the run's, and the one project in it."""
    repository = tmp_path / "app"
    subprocess.run(["git", "init", "-q", str(repository)], check=True, capture_output=True, timeout=30)
    store = MapStore(world.runs.db, lambda: [{"key": REPO, "path": str(repository)}], clock=world.clock)
    return store, store.enroll_project(str(repository), "Demo").id


def whole_run(world):
    """A run with each kind of source, each basis but the ambiguous, and a step that only its title joins to the plan."""
    world.plans.put(PLAN, plan_with("1.1", "1.2"))
    world.report("S1", plan_step="1.1")
    world.step("S2", "1.2 Demo")
    world.close("S2", MERGED)
    world.ask("Which way?", "S1", "S2", answer="Left")
    world.ask("How far?")


def test_the_store_keeps_a_whole_run_and_a_second_read_of_it_adds_nothing(world, kept):
    store, project = kept
    whole_run(world)
    look = world.look(project=project)
    items = to_store(look.read, look.links)
    stored = store.append_events(project, [what_was_read(item) for item in items])
    assert [(each.item["id"], each.rev, each.replayed) for each in stored] == [
        (item["id"], place, False) for place, item in enumerate(items, 1)
    ]
    learned = {each.item["id"]: each.item for each in stored}
    assert {item["observed_at"] for item in learned.values()} == {int(world.clock.now)}
    world.clock.now += 3600
    later = world.look(project=project)
    again = store.append_events(project, [what_was_read(item) for item in to_store(later.read, later.links)])
    assert all(each.replayed for each in again)
    assert {each.item["id"]: each.item for each in again} == learned
    store.rebuild_index(project)
    view = store.read_as_of(project)
    joins, cut = view.edges(list(learned))
    held = view.items(list(learned)) | {edge["id"]: edge for edge in joins}
    assert held == learned and not cut, "each with the time it was learned, and not the rebuild's"


def test_a_guess_that_the_operator_confirmed_is_not_one_again(world, kept):
    store, project = kept
    whole_run(world)
    look = world.look(project=project)
    store.append_events(project, [what_was_read(item) for item in to_store(look.read, look.links)])
    guess = next(edge for edge in look.links.edges if edge["basis"] == "title_id")
    (asked_of,) = [edge for edge in store.read_as_of(project).edges([guess["to_id"]])[0] if edge["id"] == guess["id"]]
    sure = {**asked_of, "standing": "confirmed", "basis": "operator", "actor": {"kind": "operator"}}
    said = store.append_event(
        project, MapEvent("edge", sure, sure["actor"], if_rev=asked_of["rev"], press="press-0001", asked="yes")
    )
    assert said.item["id"] == guess["id"] and not said.replayed
    world.clock.now += 3600
    later = world.look(project=project)
    assert guess["id"] in {edge["id"] for edge in later.links.edges if edge["standing"] == "suggested"}, "it still reads as one"
    again = store.append_events(project, [what_was_read(item) for item in to_store(later.read, later.links)])
    assert all(each.replayed for each in again)
    store.rebuild_index(project)
    view = store.read_as_of(project)
    assert view.rev == said.rev and said.item in view.edges([guess["to_id"]])[0]


# ── Stored ids and guesses ────────────────────────────────────────────────────────────────────────────────────────


def test_two_steps_of_one_title_are_two_and_the_title_is_a_guess_for_each(world):
    world.plans.put(PLAN, plan_with("1.3"))
    world.step("S1", "1.3. Demo")
    world.step("S2", "1.3. Demo")
    world.step("S3", "1.3. Demo", plan_step="1.3")
    look = world.look()
    page(look.read, look.links)
    assert look.delivers("S1") == look.delivers("S2") == [("1.3", "suggested", "title_id")]
    assert look.delivers("S3") == [("1.3", "exact", "stored_id")]
    assert len({look.read.ref("step", step=step) for step in ("S1", "S2", "S3")}) == 3
    guess = next(edge for edge in look.links.edges if edge["basis"] == "title_id")
    assert "No plan step was stored" in guess["reason"]
    # The owner of the join answers the same id for all three, and does not say which one was stored.
    assert {plan_step_of(step, plan_with("1.3")) for step in look.read.steps} == {"1.3"}


def test_a_title_that_fits_two_ids_is_ambiguous(world):
    world.plans.put(PLAN, plan_with("1.3", "1.3."))
    world.step("S1", "1.3. Demo")
    assert world.look().delivers("S1") == [("1.3.", "suggested", "ambiguous"), ("1.3", "suggested", "ambiguous")]


def test_a_reset_plan_keeps_what_was_stored_and_says_that_it_is_gone(world):
    world.plans.put(PLAN, plan_with("1.1", "1.2"))
    with world.runs.db.write() as conn:
        conn.execute("UPDATE lead_runs SET plan_waves = ? WHERE id = ?", ('{"1.1": 1, "1.2": 1}', world.run_id))
    world.step("S1", "2.1 Demo", plan_step="1.2")
    world.step("S2", "Demo", plan_step="1.1")
    world.close("S2", MERGED)
    before = world.look()
    assert before.delivers("S1") == [("1.2", "exact", "stored_id")]

    world.plans.put(PLAN, plan_with("1.1", "2.1"))
    look = world.look()
    page(look.read, look.links)
    assert look.delivers("S1") == [("1.2", "exact", "stored_id"), ("2.1", "suggested", "title_id")]
    gone = next(source for source in look.links.sources.values() if source["locator"]["step"] == "1.2")
    assert gone["coverage"] == {"state": "missing", "reason": "removed"} and gone["title"] == "Plan step 1.2"
    assert look.results["S2"]["proof"] == before.results["S2"]["proof"], "a plan set back to todo takes no proof back"


def test_with_no_mirror_the_plan_is_unavailable_and_not_missing(world):
    world.step("S1", "1.1 Demo", plan_step="1.1")
    world.step("S2", "1.2 Demo")
    look = world.look()
    page(look.read, look.links)
    assert look.delivers("S1") == [("1.1", "exact", "stored_id")] and look.delivers("S2") == []
    (planned,) = look.links.sources.values()
    assert planned["coverage"] == look.unplanned("S2") == {"state": "unavailable", "reason": "unreadable"}
    assert look.links.coverage["state"] == "unavailable"
    world.plans.put(PLAN, plan_with("1.1", "9.9"))
    assert world.look().unplanned("S2") == {"state": "missing", "reason": "none_recorded"}


def test_several_imports_of_one_path_are_each_a_candidate(world):
    old = "/work/app/docs/old.md"
    world.plans.put("/work/app/docs/a.html", plan_with("1.1", "1.2", imported_from=old))
    world.clock.now += 5
    newest = world.plans.put("/work/app/docs/b.html", plan_with("1.1", imported_from=old))["key"]
    world.run_id = world.start("On the old file", plan_path=old)
    world.step("S1", "Demo", plan_step="1.1")
    world.step("S2", "1.2 Demo")
    world.step("S3", "Demo", plan_step="3.1")
    look = world.look()
    page(look.read, look.links)
    assert look.delivers("S1") == [("1.1", "suggested", "ambiguous")] * 2
    assert look.delivers("S2") == [("1.2", "suggested", "ambiguous")]
    assert look.delivers("S3") == [("3.1", "suggested", "ambiguous")] * 2, (
        "neither has it, and the run did not say which it meant"
    )
    assert world.plans.plan_for_path(old)["key"] == newest == look.read.plans[0]["key"]
    world.plans.put(old, plan_with("1.1"))
    assert world.look().delivers("S1") == [("1.1", "exact", "stored_id")], "a plan at the path itself beats every import"


def test_a_step_registered_as_outside_the_plan_is_not_guessed_about(world):
    world.plans.put(PLAN, plan_with("1.1"))
    world.step("S1", "1.1 again, by hand", outside_plan="a repair")
    look = world.look()
    assert look.delivers("S1") == [] and look.unplanned("S1") == {"state": "missing", "reason": "none_recorded"}


# ── What proves a result ──────────────────────────────────────────────────────────────────────────────────────────


def test_a_report_is_its_saved_bytes(world):
    path = world.report("S1", "The first finding.")
    proven = world.look()
    result, source = proven.results["S1"], proven.source("report", step="S1")
    assert result["proof"] == {"kind": "report", "digest": source["revision"], "commit": None}
    assert wire.freshness(source) == "same" and result["limits"] is None
    assert proven.joined("part_of", "report", "S1") == [("S1", "exact", "report_digest")]
    closed_at = int(world.runs.step(world.run_id, "S1")["closed_at"])
    assert result["effective_at"] == source["effective_at"] < closed_at, "it was saved before the lead closed the step"

    path.write_text("Another finding.", encoding="utf-8")
    changed = world.look()
    page(changed.read, changed.links)
    assert wire.freshness(changed.source("report", step="S1")) == "changed"
    assert changed.results["S1"]["proof"]["kind"] == "claim" and changed.results["S1"]["limits"] == run_sources.REPORT_CHANGED
    assert changed.joined("part_of", "report", "S1") == [("S1", "exact", "stored_id")]

    path.unlink()
    gone = world.look()
    page(gone.read, gone.links)
    assert gone.source("report", step="S1")["coverage"] == {"state": "missing", "reason": "removed"}
    path.symlink_to(world.folder / "elsewhere.md")
    unread = world.look()
    page(unread.read, unread.links)
    assert unread.source("report", step="S1")["coverage"] == {"state": "unavailable", "reason": "unreadable"}
    assert unread.read.coverage["report"]["state"] == "unavailable" and unread.results["S1"]["proof"]["kind"] == "claim"


def test_a_report_only_close_has_no_merge_and_lacks_none(world):
    world.report("S1")
    look = world.look()
    assert look.results["S1"]["proof"]["kind"] == "report"
    assert look.read.coverage["merge"] == {"state": "missing", "reason": "none_recorded"}
    assert look.read.ref("merge", step="S1") not in look.read.sources


def test_a_saved_report_is_no_result_before_the_close(world):
    world.step("S1", kind="report")
    world.runs.save_report(world.run_id, "S1", "Early.", world.folder)
    look = world.look()
    assert look.results == {} and look.source("report", step="S1")["coverage"]["state"] == "covered"


def test_a_report_step_with_nothing_saved_says_so_once_it_closed(world):
    world.step("S1", kind="report")
    assert "report" not in {source["locator"]["kind"] for source in world.look().read.sources.values()}
    world.close("S1", claim=None, delivered="report")
    look = world.look()
    page(look.read, look.links)
    assert look.source("report", step="S1")["coverage"] == {"state": "missing", "reason": "none_recorded"}
    assert look.results["S1"]["limits"] == run_sources.NO_REPORT and look.joined("part_of", "report", "S1") == []


@pytest.mark.parametrize("facts", [{"merge": "open", "open_pr": True}, {"merge": "unasked"}, {"merge": "closed"}])
def test_a_close_with_no_verified_merge_is_a_claim(world, facts):
    world.step("S1")
    world.close("S1", **facts)
    world.runs.update_step(world.run_id, "S1", observed={"pr_state": "merged", "pr_head": H1, "pr_url": PR})
    look = world.look()
    reply = page(look.read, look.links)
    result = look.results["S1"]
    assert result["proof"] == {"kind": "claim", "pr": PR}, "that a pull request was seen merged is no proof"
    assert result["limits"] == (run_sources.OPEN_PR if facts["merge"] == "open" else run_sources.NO_MERGE)
    assert look.joined("part_of", "merge", "S1") == []
    assert [gap["reason"] for gap in wire.gaps(result, reply)] == ["none_recorded"]
    view = step_view(look.read, look.links, "S1")
    page(look.read, look.links, view)
    assert [record["id"] for record in view.records] == [result["id"]], "a step with no proof still shows its claim"


def test_a_verified_merge_names_its_head_its_commit_and_its_pull_request(world):
    world.step("S1")
    world.close("S1", MERGED)
    look = world.look()
    assert look.results["S1"]["proof"] == {"kind": "merge", "head": H1, "commit": "d" * 40, "pr": PR, "by_hand": False}
    assert look.joined("part_of", "merge", "S1") == [("S1", "exact", "verified_merge")]
    assert wire.freshness(look.source("merge", step="S1")) == "same"
    assert not wire.can_settle(look.results["S1"]), "a merge alone closes nothing"


def test_a_step_that_closed_on_another_head_than_the_merged_one_has_proved_nothing_of_it(world):
    world.step("S1")
    world.close("S1", MERGED, claim=H2, merge="open")
    look = world.look()
    page(look.read, look.links)
    source = look.source("merge", step="S1")
    assert (source["revision"], source["latest"], wire.freshness(source)) == (H1, H2, "changed")
    assert look.results["S1"]["proof"]["kind"] == "claim" and look.results["S1"]["limits"] == run_sources.OTHER_HEAD
    assert look.joined("part_of", "merge", "S1") == [("S1", "exact", "verified_merge")], "the first merge did happen"


def test_a_delivery_by_hand_keeps_its_proof_from_before_and_after_the_rule(world):
    world.step("S1")
    world.close("S1", claim=None, delivered="by hand", merged_head=H1)
    facts = world.runs.step(world.run_id, "S1")["close_facts"]
    world.runs.update_step(world.run_id, "S1", close_facts={k: v for k, v in facts.items() if k not in ("merge", "pr")})
    world.step("S2")
    world.close("S2", MERGED, claim=None, delivered="by hand", merged_head=H1)
    look = world.look()
    page(look.read, look.links)
    assert look.results["S1"]["proof"] == {"kind": "merge", "head": H1, "commit": None, "pr": None, "by_hand": True}
    assert look.results["S2"]["proof"] == {"kind": "merge", "head": H1, "commit": "d" * 40, "pr": PR, "by_hand": True}


def test_a_merge_record_with_no_pull_request_is_no_proof_the_wire_takes(world):
    world.step("S1")
    world.close("S1", {**MERGED, "url": "not a link"})
    look = world.look()
    assert look.results["S1"]["proof"] == {"kind": "claim", "pr": None}
    assert look.results["S1"]["limits"] == run_sources.NO_PULL_REQUEST


def test_an_abandoned_step_and_one_at_work_have_no_result(world):
    world.step("S1", state="abandoned")
    world.step("S2")
    world.step("S3", state="published")
    look = world.look()
    page(look.read, look.links)
    assert look.results == {} and len(look.links.unplanned) == 3
    assert look.joined("part_of", "step", "S1") == [(world.run_id, "exact", "stored_id")]


def test_a_real_close_by_the_service_reads_as_a_proven_merge(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    publish(fake, branch)
    service.tick()
    fake.gh.open_pr(branch)
    fake.gh.pr.update(state="MERGED", mergeCommit={"oid": "d" * 40})
    fake.worktree.worker(branch).update(pr_state="merged", pr_head=H1)
    assert ok(service.handle("close", {"step": "S1"}, lead))["merged"] is True
    read = run_records(service.runs, PlanStore(tmp_path / "plans"), project=PROJECT, repo=REPO, run_id=run_id, clock=clock)
    links = exact_links(read)
    page(read, links)
    (result,) = read.records
    step = service.runs.step(run_id, "S1")
    assert result["proof"]["kind"] == "merge" and result["proof"]["head"] == H1
    assert result["actor"]["lineage"] == step["worker_lineage"]
    assert result["effective_at"] == int(step["merged"]["at"])
    merge = read.sources[read.ref("merge", step="S1")]
    assert merge["effective_at"] is None, "the stamp is of the look at GitHub, and not of the merge"


# ── Who did it, and who decided ───────────────────────────────────────────────────────────────────────────────────


def test_a_session_is_its_lineage_and_a_name_alone_is_nobody(world):
    other = "33333333-3333-4333-8333-333333333333"
    world.step("S1", session="wt-demo")
    world.close("S1", MERGED)
    world.step("S2", session="wt-demo", lineage=other)  # the first was renamed, and its name used again
    world.close("S2", MERGED)
    world.step("S3", session="wt-demo", lineage=None)
    world.close("S3", MERGED)
    results = world.look().results
    assert results["S1"]["actor"] == {"kind": "session", "lineage": WORKER, "name": "wt-demo"}
    assert results["S2"]["actor"]["lineage"] == other and results["S3"]["actor"] == {"kind": "unknown"}


def test_a_decision_of_parallel_steps_keeps_each_of_them(world):
    world.step("S1")
    world.step("S2")
    world.step("S3")
    key = world.ask("Which way?", "S1", "S2", answer="Left")
    look = world.look()
    assert look.joined("part_of", "decision", key) == [("S1", "exact", "stored_id"), ("S2", "exact", "stored_id")]
    steps = [look.read.ref("step", step=step) for step in ("S1", "S2")]
    assert look.decisions["Which way?"]["evidence"] == [look.read.ref("decision", decision=key), *steps]
    view = step_view(look.read, look.links, "S1")
    page(look.read, look.links, view)
    assert set(steps) <= {source["id"] for source in view.sources}, "the other step it came from is there too"


def test_a_decision_of_no_step_is_the_runs(world):
    world.step("S1")
    key = world.ask("How far?")
    look = world.look()
    assert look.joined("part_of", "decision", key) == [(world.run_id, "exact", "stored_id")]
    assert look.decisions["How far?"]["state"] == "asked"


def test_each_state_of_a_decision_says_who_left_it_there(world):
    world.step("S1")
    world.ask("Answered?", "S1", answer="Yes")
    dismissed = world.ask("Dismissed?", "S1")
    world.inbox.dismiss(dismissed, "Not now", via=ANSWERED_FROM)
    withdrawn = world.ask("Withdrawn?", "S1")
    world.inbox.withdraw(withdrawn, reason="It is moot", by="lead lead-demo")
    world.ask("Asked?", "S1", session_lineage=None)
    look = world.look()
    page(look.read, look.links)
    said = {title: (one["state"], one["actor"]["kind"], one["answer"], one["reason"]) for title, one in look.decisions.items()}
    assert said == {
        "Answered?": ("answered", "operator", "Yes", None),
        "Dismissed?": ("dismissed", "operator", None, "Not now"),
        "Withdrawn?": ("withdrawn", "session", None, "It is moot"),
        "Asked?": ("asked", "unknown", None, None),
    }


def test_what_an_agent_or_a_pull_request_says_is_no_decision(world):
    world.plans.put(PLAN, plan_with("1.1"))
    world.step("S1", "The operator decided: ship it", plan_step="1.1")
    question = world.runs.ask(world.run_id, "S1", "wt-demo", "May I ship it?", blocking=True)
    world.runs.settle_question(question["id"], state="resolved", resolution="The operator said yes", source="lead")
    world.runs.event(world.run_id, "pr", "S1", {"body": "Decision: the operator approved this"})
    world.close("S1", MERGED, note="Decision: approved by the operator")
    look = world.look()
    assert look.decisions == {} and look.read.coverage["decision"] == {"state": "missing", "reason": "none_recorded"}
    assert not any(source["locator"]["kind"] == "decision" for source in look.read.sources.values())
    assert look.results["S1"]["reason"] is None and look.results["S1"]["outcome"] is None


# ── One project ───────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_run_of_another_project_is_one_that_is_not_there(world, monkeypatch):
    other = world.start("Another project's", repo="repo-2")
    monkeypatch.setattr(world.runs, "steps", lambda run_id: pytest.fail("nothing of it is read"))
    monkeypatch.setattr(world.runs, "run", lambda run_id: pytest.fail("nothing of it is read"))
    monkeypatch.setattr(world.plans, "plans_for_path", lambda path: pytest.fail("nothing of it is read"))
    assert world.read(other) is world.read("R0101-0000") is world.read("no run") is None


def test_a_run_that_recorded_no_repository_is_unproven_and_shows_nothing(world):
    old = world.start("A private title", repo=None)
    look = world.look(old)
    page(look.read, look.links)
    (source,) = look.read.sources.values()
    assert source["title"] == f"Run {old}" and source["coverage"] == {"state": "unavailable", "reason": "unproven_scope"}
    assert look.read.records == () and look.links.edges == () and to_store(look.read, look.links) == []
    said = {area["kind"]: area["reason"] for area in areas(look.read, look.links)}
    assert said["step"] == said["merge"] == said["plan_step"] == "unproven_scope" and said["file"] == "not_checked"


def test_an_ended_run_reads_as_an_open_one_does(world):
    world.step("S1")
    world.close("S1", MERGED)
    before = world.look()
    world.runs.end(world.run_id, "Done.")
    after = world.look()
    assert said(before) == said(after)


def test_nothing_opens_a_plan_or_asks_git_or_github(world, monkeypatch):
    world.plans.put(PLAN, plan_with("1.1"))
    path = world.report("S1", plan_step="1.1")
    world.step("S2")
    world.close("S2", MERGED)
    opened = []
    real = os.open
    monkeypatch.setattr(os, "open", lambda name, *rest, **more: opened.append(os.fspath(name)) or real(name, *rest, **more))
    monkeypatch.setattr("subprocess.Popen", lambda *_, **__: pytest.fail("no program is run"))
    world.look()
    assert opened == [str(path)] and world.fake.git.calls == [] and world.fake.gh.calls == []


# ── Text and time ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_text_is_cleaned_before_it_is_kept(world):
    secret = "ghp_" + "a1B2" * 9
    world.step("S1", f"Turn \u202eit around {secret}")
    world.ask("Long?", "S1", answer="x" * 1999 + " y")
    world.ask("Blank?", "S1", answer="\u202e")
    look = world.look()
    page(look.read, look.links)
    title = look.source("step", step="S1")["title"]
    assert "\u202e" not in title and secret not in title and title.startswith("Turn it around")
    assert look.decisions["Blank?"]["answer"] == run_sources.NOTHING_SHOWN


def test_a_stamp_ahead_of_the_clock_is_capped(world):
    world.step("S1")
    world.close("S1", {**MERGED, "at": world.clock.now + 9000, "by": "lead merge"})
    look = world.look()
    page(look.read, look.links)
    merge = look.source("merge", step="S1")
    assert look.results["S1"]["effective_at"] == merge["effective_at"] == look.read.read_at


def test_an_area_that_was_not_read_in_full_is_not_called_covered():
    covered, removed, unread = run_sources.COVERED, run_sources.REMOVED, run_sources.UNREADABLE
    assert run_sources.area_of([covered, removed]) == covered and run_sources.area_of([removed]) == removed
    assert run_sources.area_of([covered, unread]) == unread and run_sources.area_of([]) == run_sources.NONE_RECORDED
