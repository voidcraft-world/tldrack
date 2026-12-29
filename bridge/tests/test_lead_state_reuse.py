"""What one `GET /lead/state` reuses, and that nothing of it reaches the next one (`lead/state_reuse.py`).

Each answer is held to `plain`, the same view with every plan looked for on the disk anew, as the route did before it
reused anything. One input is changed at a time, and the read right after it must show the change.
"""

from __future__ import annotations

import copy
import json
import os
from collections import Counter
from dataclasses import replace

import pytest
from lead_fakes import H1, H2, build, launch_and_start, ok, publish, worker_appears
from test_lead_plan import base
from test_lead_review_policy import Policy
from test_memory_routes import build_rack

from tldrack.inbox import WITHDRAWN_SHOWN_SECONDS
from tldrack.lead import plan_link
from tldrack.lead.state_reuse import Once
from tldrack.plans import PlanStore


def plan_with(*more: str) -> dict:
    """The vectors' plan, with a step for each id of `more`."""
    plan = base()
    plan["steps"] += [{**plan["steps"][-1], "id": step, "title": f"Step {step}", "after": [], "state": "todo"} for step in more]
    for step in plan["steps"][-len(more) :] if more else []:
        step.pop("done", None), step.pop("claim", None)
    return plan


def looked_for(store: PlanStore, path: object) -> dict | None:
    """`plan_for_path` as it was: every path resolved for every question."""
    if not isinstance(path, str) or not path:
        return None

    def same(left: str) -> bool:
        return left == path or os.path.realpath(left) == os.path.realpath(path)

    rows = store.view()["plans"]
    order = {key: n for n, key in enumerate(store._plans)}
    rows.sort(key=lambda row: order[row["key"]])
    found = next((row for row in rows if same(row["path"])), None)
    imported = [row for row in rows if row["plan"].get("imported_from") and same(row["plan"]["imported_from"])]
    return found or max(imported, key=lambda row: row["synced_at"], default=None)


def leads_plan(service, run_id: str, path: str) -> None:
    with service.runs.db.write() as conn:
        conn.execute("UPDATE lead_runs SET plan_path = ? WHERE id = ?", (path, run_id))


class World:
    """One run on a mirrored plan, its step S1 with a live worker and S2 not started."""

    def __init__(self, tmp_path) -> None:
        self.folder = tmp_path
        self.path = str(tmp_path / "plans" / "load.html")
        (tmp_path / "plans").mkdir()
        self.service, self.fake, self.clock = build(tmp_path)
        self.store = PlanStore(tmp_path / "mirror", clock=self.clock)
        self.service.bridge = replace(self.service.bridge, plan_for_path=self.store.plan_for_path)
        self.store.put(self.path, plan_with())
        self.lead = ok(self.service.handle("launch", {"profile": "auto"}, None))["session"]
        body = {"title": "Load", "plan_path": self.path, "plan_text": json.dumps(plan_with()), "whole_plan": True}
        self.run_id = ok(self.service.handle("start", body, self.lead))["run"]
        steps = [
            {"id": "S1", "title": "Move parsing", "brief": "b", "plan_step": "2.1"},
            {"id": "S2", "title": "9.9 Later", "brief": "b"},
        ]
        self.verb("step", steps=steps)
        self.verb("spawn", step="S1")
        self.worker = worker_appears(self.service, self.fake, self.lead, "S1", self.run_id)
        self.branch = self.service.runs.step(self.run_id, "S1")["branch"]

    def verb(self, verb: str, **body) -> dict:
        return ok(self.service.handle(verb, body, self.lead))

    def read(self) -> dict:
        """The route's own two calls, held to the plain answer at the same moment."""
        look = self.store.look()
        answer = plan_link.annotate(self.service.state_view(look), look)
        plain = lambda path: looked_for(self.store, path)  # noqa: E731
        assert answer == plan_link.annotate(self.service.state_view(plain), plain)
        return answer

    def run(self) -> dict:
        return next(run for run in self.read()["runs"] if run["id"] == self.run_id)

    def step(self, step_id: str = "S1") -> dict:
        return next(step for step in self.run()["steps"] if step["step_id"] == step_id)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


# ── the same answer, cold, warm and changed ──────────────────────────────────


def test_an_unchanged_run_reads_the_same_again(world):
    cold = world.read()
    assert world.read() == cold
    assert cold["runs"][0]["plan_key"] and world.step()["plan_step"] == "2.1"


def test_a_pushed_plan_shows_in_the_next_read(world):
    limit = world.run()["step_limit"]
    assert world.step("S2")["plan_step"] is None
    world.store.put(world.path, plan_with("9.9", *(f"8.{n}" for n in range(40))))
    assert world.step("S2")["plan_step"] == "9.9" and world.run()["step_limit"] > limit
    world.store.forget(world.run()["plan_key"])
    assert world.run()["plan_key"] is None and world.run()["step_limit"] == limit


def test_a_link_that_moves_with_no_push_is_followed_in_the_next_read(world):
    """Why no resolved path outlives its request: nothing tells the bridge that this happened."""
    other = str(world.folder / "plans" / "other.html")
    world.store.put(other, plan_with("9.9"))
    link = world.folder / "current.html"
    link.symlink_to(world.path)
    leads_plan(world.service, world.run_id, str(link))
    first = world.run()
    link.unlink()
    link.symlink_to(other)
    assert first["plan_key"] and world.run()["plan_key"] not in (None, first["plan_key"])
    assert world.step("S2")["plan_step"] == "9.9"


def test_the_newest_plan_imported_from_a_path_is_the_one_and_a_plan_at_it_beats_both(world):
    old = str(world.folder / "old.md")
    leads_plan(world.service, world.run_id, old)
    assert world.run()["plan_key"] is None
    keys = []
    for name in ("a", "b"):
        world.clock.now += 1
        keys.append(world.store.put(str(world.folder / f"{name}.html"), {**plan_with(), "imported_from": old})["key"])
        assert world.run()["plan_key"] == keys[-1]
    assert world.store.plan_for_path(old)["key"] == keys[-1]
    at_it = world.store.put(old, plan_with())["key"]
    assert world.run()["plan_key"] == at_it == world.store.plan_for_path(old)["key"]


def test_a_plan_that_was_imported_from_nothing_is_not_the_plan_of_the_bridges_own_folder(world):
    """An empty path resolves to the working directory, which every plan with no import then seemed to come from."""
    assert world.store.plan_for_path(os.getcwd()) is None and world.store.look()(os.getcwd()) is None


@pytest.mark.parametrize("path", [None, "", 7, ["x"]])
def test_what_names_no_path_names_no_plan(world, path):
    assert world.store.look()(path) is None and world.store.plan_for_path(path) is None


def test_a_dead_worker_and_a_dead_lead_show_in_the_next_read(world):
    assert world.step()["worker_live"] and world.run()["lead_live"]
    world.fake.drop(world.worker)
    assert not world.step()["worker_live"] and world.run()["lead_live"]
    world.fake.drop(world.lead)
    assert not world.run()["lead_live"]


def test_a_worker_name_that_came_back_on_another_agent_is_not_live(world):
    world.fake.row(world.worker, "another-lineage")
    assert not world.step()["worker_live"]


def test_ci_and_a_merge_show_in_the_next_read(world):
    assert world.step()["pr_url"] is None
    publish(world.fake, world.branch, ci="pending")
    assert world.step()["ci"] == "pending"
    publish(world.fake, world.branch)
    assert world.step()["ci"] == "passing" and world.step()["merge_proof"] is None
    proof = {"pr": 7, "url": "https://github.com/o/r/pull/7", "head": H1, "by": "lead merge"}
    world.service.runs.update_step(world.run_id, "S1", state="closed", merged=proof)
    assert (world.step()["state"], world.step()["merge_proof"]["url"]) == ("closed", proof["url"])


def test_a_decision_parks_and_its_withdrawal_ages_out_by_the_clock_alone(world):
    asked = world.verb("escalate", title="Which cache?", blocking=True, steps=["S2"])["key"]
    assert world.step("S2")["parked"] and [row["key"] for row in world.run()["decisions"]] == [asked]
    world.verb("escalate", withdraw=asked, reason="settled")
    assert not world.step("S2")["parked"] and [row["key"] for row in world.run()["withdrawn"]] == [asked]
    world.clock.now += WITHDRAWN_SHOWN_SECONDS + 1
    assert world.run()["withdrawn"] == []


def test_a_wake_ages_and_ends_and_a_hold_is_drawn_and_lifted(world):
    world.service.runs.event(world.run_id, "ready", "S1", {})
    first = world.run()["wake"]
    world.clock.now += 90
    assert world.run()["wake"]["age"] == first["age"] + 90
    world.verb("hold", reason="operator: stop here")
    assert world.run()["hold"]["reason"] == "operator: stop here"
    world.verb("resume", operator_said="go on")
    assert world.run()["hold"] is None
    world.verb("status")
    assert world.run()["wake"] is None


def test_the_merge_setting_a_new_step_and_the_end_show_in_the_next_read(world):
    before = world.run()["merge"]
    after = {"auto": "manual", "manual": "auto"}[before]
    ok(world.service.handle("merge-mode", {"lead": world.lead, "merge": after}, None))
    assert world.run()["merge"] == after
    world.verb("step", steps=[{"id": "S3", "title": "More", "brief": "b"}])
    assert [step["step_id"] for step in world.run()["steps"]] == ["S1", "S2", "S3"]
    with world.service.runs.db.write() as conn:
        conn.execute("UPDATE lead_runs SET state = 'ended', ended_at = 1 WHERE id = ?", (world.run_id,))
    assert world.read()["runs"] == []


def test_a_review_of_a_replaced_commit_says_so_and_a_new_one_is_shown_first_in_the_next_read(tmp_path):
    policy = Policy(tmp_path)
    try:
        lead, run_id = policy.run()
        policy.worker(lead, run_id)
        branch = policy.service.runs.step(run_id, "S1")["branch"]
        publish(policy.fake, branch)
        policy.review(run_id, "step:1.2", H1)
        (first,) = policy.view(run_id)["summaries"]
        assert first["state"] == "finished" and "stale" not in first
        publish(policy.fake, branch, H2)
        assert policy.view(run_id)["summaries"] == [{**first, "stale": True}]
        policy.review(run_id, "step:1.2", H2)
        assert [said["revision"] for said in policy.view(run_id)["summaries"]] == [H2, H1]
    finally:
        policy.reviewer.stop()


# ── what one answer reads, and how often ─────────────────────────────────────


def test_one_answer_resolves_each_path_once_and_the_next_answer_again(tmp_path, monkeypatch):
    service, fake, clock = build(tmp_path)
    store = PlanStore(tmp_path / "mirror", clock=clock)
    paths = [str(tmp_path / f"plan-{n}.html") for n in range(12)]
    for path in paths:
        store.put(path, base())
    lost = [str(tmp_path / f"lost-{n}.md") for n in range(3)]
    runs = [*paths[-3:], *lost, lost[0]]
    for path in runs:
        _lead, run_id = launch_and_start(service, fake, steps=("S1",))
        leads_plan(service, run_id, path)

    resolved: Counter[str] = Counter()
    steps_read: Counter[str] = Counter()
    real, steps = os.path.realpath, service.runs.steps
    monkeypatch.setattr(os.path, "realpath", lambda path, **more: (resolved.update([str(path)]), real(path, **more))[1])
    monkeypatch.setattr(service.runs, "steps", lambda run_id: (steps_read.update([run_id]), steps(run_id))[1])

    def read() -> dict:
        look = store.look()
        return plan_link.annotate(service.state_view(look), look)

    answer = read()
    assert len([run for run in answer["runs"] if run["plan_key"]]) == 3
    assert set(resolved.values()) == {1} and set(resolved) == {*paths, *lost}
    assert set(steps_read.values()) == {1} and len(steps_read) == len(runs)
    read()
    assert set(resolved.values()) == {2} and set(steps_read.values()) == {2}, "nothing is kept for the next answer"


def test_one_answer_speaks_of_one_push(world):
    """A plan pushed while an answer is built is in it whole or not at all, and is in the next."""
    look = world.store.look()
    state = world.service.state_view(look)
    world.store.put(world.path, plan_with("9.9", *(f"8.{n}" for n in range(40))))
    (run,) = plan_link.annotate(copy.deepcopy(state), look)["runs"]
    assert run["steps"][1]["plan_step"] is None and run["step_limit"] == state["runs"][0]["step_limit"]
    assert world.step("S2")["plan_step"] == "9.9" and world.run()["step_limit"] > run["step_limit"]


def test_a_read_that_failed_is_asked_again():
    answers = iter([OSError("busy"), "found"])

    def read(_key: str) -> str:
        said = next(answers)
        if isinstance(said, Exception):
            raise said
        return said

    once = Once(read)
    with pytest.raises(OSError):
        once("a")
    assert once("a") == once("a") == "found"


# ── over HTTP ────────────────────────────────────────────────────────────────


def test_the_route_shows_a_push_at_once_and_may_not_be_stored(tmp_path, monkeypatch):
    store = PlanStore(tmp_path / "mirror")
    rack, httpd = build_rack(tmp_path, monkeypatch, plans=store)
    try:
        path = str(tmp_path / "load.html")
        with rack.handler.lead.runs.db.write() as conn:
            conn.execute(
                "INSERT INTO lead_runs (id, title, plan_path, lead_identity, parallel_max, spawn_cap, state, created_at)"
                " VALUES ('R0001-abcd', 'Load', ?, 'x', 2, 4, 'open', 0)",
                (path,),
            )

        def read() -> dict:
            response, body = rack.call("GET", "/lead/state", headers={"If-None-Match": "*"})
            assert response.status == 200 and response.getheader("Cache-Control") == "no-store"
            assert response.getheader("ETag") is None
            return json.loads(body)["runs"][0]

        assert read()["plan_key"] is None
        response, body = rack.call("POST", "/plan", {"path": path, "plan": base()})
        assert response.status == 200 and read()["plan_key"] == json.loads(body)["key"]
        store.forget(read()["plan_key"])
        assert read()["plan_key"] is None
        response, body = rack.call("GET", "/lead/state?session=nobody")
        assert response.status == 200 and "runs" not in json.loads(body)
    finally:
        httpd.shutdown()
        httpd.server_close()
