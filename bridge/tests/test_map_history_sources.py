"""One open project with local evidence from the rack's own stores. No network, plugin writes or transcript reads."""

from dataclasses import replace
from pathlib import Path

import pytest
from test_map_merge_scope import Repo, merged_step
from test_map_routes import BOATS, KITES
from test_map_run_sources import PLAN, PR, plan_with
from test_map_store import make_repository
from test_map_visibility import MARKER, Rack
from test_playbook_store import agent, body_of, save, started

from tldrack.decisions import DecisionLedger
from tldrack.findings import FindingDecision, FindingLink
from tldrack.fixes.finishes import FixFinishes
from tldrack.fixes.store import Asked, FixStore
from tldrack.playbooks.store import PlaybookStore
from tldrack.project_map import history_sources, merge_scope
from tldrack.project_map.access import Caller
from tldrack.project_map.history_sources import HistoryOwners, history_records
from tldrack.project_map.ops import MapCall
from tldrack.project_map.run_sources import NONE_RECORDED, REMOVED, UNREADABLE
from tldrack.project_map.store import MapRefused


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    built.project = built.enroll()["id"]
    built.call = MapCall(built.map, Caller(None), built.map.store.opened(built.project))
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


def rows(history, kind):
    return [row for row in history.records if row.kind == kind]


def test_claims_proofs_plans_and_missing_sources(rack):
    original = rack.events()
    rack.step("S3", state="published")
    rack.runs.update_step(rack.run_id, "S3", observed={"stage": "ready", "head": "c" * 40, "pr_url": PR})
    rack.step("S4", plan_step="1.4")
    rack.close("S4", merge="open")
    plan = plan_with("1.1", "1.2", "1.3")
    plan["steps"][-1]["files"] = ["src/boat.py", "/root", "../escape"]
    rack.plans.put(PLAN, plan)
    result = history_records(rack.call)
    assert {row.proof for row in result.records if row.work} == {"merge", "report"}
    assert {row.repo for row in result.records} == {BOATS}
    claim = next(row for row in rows(result, "step") if row.locator["step"] == "S3")
    assert (claim.revision, claim.link, claim.work) == ("c" * 40, PR, None)
    pending = next(row for row in rows(result, "merge") if row.locator["step"] == "S4")
    assert (pending.state, pending.coverage, pending.proof) == ("claim", NONE_RECORDED, None)
    planned = {row.locator["step"]: row for row in rows(result, "plan_step")}
    assert planned["1.3"].planned == ("src/boat.py",)
    assert planned["1.3"].paths == () and planned["1.3"].work is None
    assert planned["1.4"].coverage == NONE_RECORDED
    decision = next(row for row in rows(result, "decision") if row.state == "answered")
    assert decision.detail == "Left" and len(decision.about) == 2
    assert decision.effective_at <= result.read_at
    (rack.folder / "S1.md").unlink()
    rack.plans.forget(rack.plans.plan_for_path(PLAN)["key"])
    latest = history_records(rack.call)
    (report,) = rows(latest, "report")
    assert report.coverage == REMOVED and report.work is None
    assert latest.coverage["plan_step"] == UNREADABLE
    assert rack.events() == original


def test_same_delivery_keeps_both_steps_one_work_key_and_only_local_paths(rack, monkeypatch):
    commit = Repo(rack.rows[0]["path"]).merge("src/sail.py", "test/sail.py")
    for step in ("S3", "S4"):
        merged_step(rack, step, commit)
    calls = []
    read = merge_scope.read_bounded

    def local(argv, **kwargs):
        assert argv[:4] == ["git", "--no-pager", "--no-replace-objects", "-C"]
        assert argv[4:6] == [rack.rows[0]["path"], "diff-tree"]
        assert kwargs["env"]["GIT_ALLOW_PROTOCOL"] == "none"
        calls.append(kwargs["given"].decode().splitlines())
        return read(argv, **kwargs)

    monkeypatch.setattr(merge_scope, "read_bounded", local)
    history = history_records(rack.call)
    one, two = [row for row in rows(history, "merge") if row.revision == commit]
    assert one.id != two.id and one.about != two.about
    assert one.work == two.work == (BOATS, commit)
    assert one.paths == two.paths == ("src/sail.py", "test/sail.py")
    assert len(calls) == 1 and calls[0].count(commit) == 1


class Index:
    def __init__(self, number):
        self.number = number

    def snapshot(self):
        return 100, {
            "same": {
                "number": self.number,
                "state": "merged",
                "merged_at": "2025-02-03T00:00:00Z",
                "head_oid": "b" * 40,
                "url": f"https://github.com/o/r/pull/{self.number}",
            }
        }

    def meta(self):
        return {"truncated": True}


class Plugin:
    enabled = False

    def __init__(self, rack):
        self.calls = []
        self.findings = [
            {"key": "abc:next", "cwd": rack.rows[0]["path"], "branch": "same", "headline": "Try a sail"},
            {"key": "abc:old", "cwd": rack.rows[0]["path"], "dismissed": True},
            {"key": "xyz:next", "cwd": rack.rows[1]["path"], "branch": "same"},
            {"key": "abc:orphan", "branch": "same"},
        ]

    def handle_get(self, path, query):
        self.calls.append((path, query))
        return 200, {"findings": self.findings, "dismissed": 1}


def test_only_saved_state_and_the_right_repository_even_when_the_branch_matches(rack):
    plugin = Plugin(rack)
    owners = HistoryOwners(index=lambda repo: {BOATS: Index(13), KITES: Index(26)}[repo.key], coordinator=plugin)
    disabled = history_records(rack.call, owners)
    assert plugin.calls == [] and disabled.coverage["coordinator"]["reason"] == "off"
    plugin.enabled = True
    for project, number, key in ((rack.project, 13, "abc:next"), (rack.enroll(KITES)["id"], 26, "xyz:next")):
        call = replace(rack.call, opened=rack.map.store.opened(project))
        result = history_records(call, owners)
        (pull,) = rows(result, "pr")
        assert pull.locator == {"number": number}
        assert pull.link == f"https://github.com/o/r/pull/{number}"
        assert pull in result.unknown and pull.about == () and pull.work is None
        assert result.coverage["pr"]["reason"] == "limit"
        (suggestion,) = rows(result, "coordinator")
        assert suggestion.locator == {"key": key} and suggestion.state == "suggestion" and suggestion.work is None
    assert plugin.calls == [("/state", {})] * 2


def test_each_playbook_run_opens_its_own_version_and_skips_other_directories(rack):
    here, there = (row["path"] for row in rack.rows)
    store = PlaybookStore(rack.runs.db, clock=rack.clock)
    owners = HistoryOwners(books=lambda: store)
    first = started(store, body_of(agent("a", here), title="First"))
    book = store.run(first)["playbook"]
    store.stop({"action": "stop", "run": first, "if_rev": 1})
    save(store, book, 1, body_of(agent("a", here), title="Second"))
    second = store.start_run({"action": "run", "id": book, "if_rev": 2}, [here]).run["id"]
    started(store, body_of(agent("a", there)))
    started(store, body_of(agent("a", here), agent("b", there)))
    history = history_records(rack.call, owners)
    runs = rows(history, "playbook")
    assert {row.title: row.locator for row in runs} == {
        "First": {"run": first, "id": book, "rev": 1},
        "Second": {"run": second, "id": book, "rev": 2},
    }
    assert all(row.work is None for row in runs)


def test_decisions_and_unlinked_mirrors_need_a_project_and_inbox_copies_count_once(rack, tmp_path):
    ledger = DecisionLedger(tmp_path / "answers", clock=rack.clock)
    key = rack.ask("How many?", answer="Three")
    ledger.record_inbox({"key": key, "verb": "answer", "title": "How many?", "answer": "Three"})
    ledger.answered(
        "lead-demo",
        {"questions": [{"question": "Ambiguous?", "options": [{"label": "a"}, {"label": "b"}]}], "answers": {"Ambiguous?": "b"}},
        {},
        cwd=rack.rows[0]["path"],
    )
    for row in rack.rows:
        folder = Path(row["path"])
        doc = folder / "decisions.md"
        doc.write_text(f"Decision (user, 2024-02-01): Keep {row['key']} as the name.")
        ledger.import_docs([doc])
        rack.plans.put(str(folder / "plan.html"), plan_with("2.1" if row["key"] == BOATS else "2.2"))
    history = history_records(rack.call, HistoryOwners(ledger=ledger))
    (only,) = rows(history, "ledger")
    assert only.title == f"Keep {BOATS} as the name." and only.effective_at == 1706745600
    assert len([row for row in history.records if row.title == "How many?"]) == 1
    assert {row.locator["step"] for row in rows(history, "plan_step")} == {"1.1", "1.2", "2.1"}
    assert KITES not in repr(history)


def test_fixes_keep_commit_links_and_decisions_without_asserting_a_merge(rack):
    finding = rack.finding()
    commit = Repo(rack.rows[0]["path"]).merge("fix.py")
    rack.stores.findings.link(FindingLink(finding, 1, "fix", commit))
    rack.stores.findings.transition(FindingDecision("resolve", finding, 2, "The new check passed"))
    other = rack.finding(2)
    store = FixStore(rack.runs.db, lambda key: key, clock=rack.clock)
    store.start("press-000001", [Asked(other, 1, BOATS)], [BOATS])
    lineage = store.claim().lineage
    url = f"https://github.com/o/r/commit/{commit}"
    job = store.ready(lineage, "worker", url, commit, already_merged=True, proof="On main").job
    result = history_records(rack.call)
    fixes = rows(result, "fix")
    assert len(fixes) == 2 and all(row.paths == ("fix.py",) for row in fixes)
    assert {row.state: row.work for row in fixes} == {"linked": None, "landed": (BOATS, commit)}
    assert {row.link for row in fixes} == {url, None}
    assert {row.about for row in fixes} == {(other,), (finding,)}
    assert any(row.locator.get("job") == job["id"] for row in fixes)
    assert next(row for row in rows(result, "finding") if row.id == finding).state == "resolved"
    finishes = FixFinishes(store)
    (active,) = finishes.open()
    rack.clock.now += 30
    assert finishes.merged(active) and finishes.settle(active)
    (resolved,) = [row for row in rows(history_records(rack.call), "fix") if row.state == "resolved"]
    assert resolved.effective_at == int(rack.clock.now) and resolved.work == (BOATS, commit)
    rack.switch(finding=False)
    assert not rows(history_records(rack.call), "fix")


def test_stale_review_and_lesson_do_not_move_a_workers_history(rack):
    worker = replace(rack.call, caller=Caller(None, pane=True, session="rs-dev-a"))

    def forbidden(*args):
        pytest.fail("operator sources were consulted")

    owners = HistoryOwners(index=forbidden, books=forbidden)
    before = history_records(worker, owners)
    rack.review(revision="e" * 40)
    rack.lesson()
    history = history_records(rack.call)
    reviews = rows(history, "review")
    assert reviews and all(row.standing == "stale" and not row.work for row in reviews)
    assert MARKER in repr(rows(history, "lesson"))
    after = history_records(worker, owners)
    assert [replace(row, observed_at=0) for row in before.records] == [replace(row, observed_at=0) for row in after.records]
    assert before.coverage == after.coverage
    rack.switch(lesson=False)
    assert MARKER not in repr(history_records(rack.call))


def test_switches_are_checked_again_before_display(rack, monkeypatch):
    def turn_off(*args):
        rack.map.store.change_project(rack.project, if_rev=1, enabled=False)
        return {}

    monkeypatch.setattr(merge_scope, "changed_paths", turn_off)
    with pytest.raises(MapRefused, match="off"):
        history_records(rack.call)


def test_a_mirror_imported_in_another_repository_cannot_supply_words_or_paths(rack):
    rack.plans.forget(rack.plans.plan_for_path(PLAN)["key"])
    plan = plan_with("1.1", imported_from=PLAN)
    plan["steps"][0].update(title="Not for boats", files=["foreign.py"])
    rack.plans.put(str(Path(rack.rows[1]["path"]) / "other.html"), plan)
    history = history_records(rack.call)
    assert history.coverage["plan_step"]["reason"] == "unproven_scope"
    assert "Not for boats" not in repr(history) and "foreign.py" not in repr(history)


def test_pr_only_joins_its_tested_head_and_a_fix_keeps_all_citations(rack):
    index = Index(7)
    owners = HistoryOwners(index=lambda repo: index)
    (first,) = rows(history_records(rack.call, owners), "pr")
    assert first.about == ()
    rack.step("S3", state="published")
    rack.runs.update_step(rack.run_id, "S3", observed={"head": "b" * 40, "pr_url": PR})
    finding = rack.finding()
    rack.stores.findings.link(FindingLink(finding, 1, "fix", PR))
    result = history_records(rack.call, owners)
    (pull,) = rows(result, "pr")
    (fix,) = rows(result, "fix")
    assert pull.about == (rack.step_ref(rack.project, "S3"),)
    assert set(fix.about) == {pull.id, finding, rack.step_ref(rack.project, "S2"), *pull.about, rows(result, "merge")[0].id}
    assert not pull.work and not fix.work


def test_unavailable_index_and_plugin_keep_the_rest_of_history(rack, monkeypatch):
    index = Index(7)
    monkeypatch.setattr(
        index, "snapshot", lambda: (None, {"a": {"number": 7, "state": "closed", "url": PR + "0"}, "b": {"state": "open"}})
    )
    plugin = Plugin(rack)
    plugin.enabled = True
    monkeypatch.setattr(plugin, "handle_get", lambda path, query: (503, {}))
    result = history_records(rack.call, HistoryOwners(index=lambda repo: index, coordinator=plugin))
    assert result.coverage["pr"] == result.coverage["coordinator"] == UNREADABLE
    (pull,) = rows(result, "pr")
    assert pull.link is None and pull.coverage == UNREADABLE
    assert rows(result, "merge")[0].work


def test_a_switch_moving_mid_read_cannot_expose_saved_recommendations(rack, monkeypatch):
    plugin = Plugin(rack)
    plugin.enabled = True
    saved = plugin.handle_get

    def disabled(path, query):
        plugin.enabled = False
        return saved(path, query)

    monkeypatch.setattr(plugin, "handle_get", disabled)
    with pytest.raises(MapRefused, match="available sources changed"):
        history_records(rack.call, HistoryOwners(coordinator=plugin))


def test_lesson_job_and_links_follow_both_switches(rack, monkeypatch):
    lesson = rack.lesson()
    rack.stores.lessons.decide({"action": "keep", "id": lesson, "if_rev": 1})
    store = FixStore(rack.runs.db, lambda job: job, clock=rack.clock, lessons_on=lambda: True)
    store.start("press-lesson", [Asked(lesson, 2, BOATS)], [BOATS])
    lineage = store.claim().lineage
    job = store.ready(lineage, "worker", PR).job
    (fix,) = rows(history_records(rack.call), "fix")
    assert fix.locator == {"job": job["id"], "subject": lesson}
    assert fix.work is None
    rack.switch(lesson=False)
    assert not rows(history_records(rack.call), "fix")
    rack.switch(lesson=True, finding=False)
    assert not rows(history_records(rack.call), "fix")
    rack.switch(finding=True)
    read = type(rack.stores.lessons).detail

    def dropped(self, asked):
        held = read(self, asked)
        return {**held, "lesson": None}

    monkeypatch.setattr(type(rack.stores.lessons), "detail", dropped)
    assert not rows(history_records(rack.call), "fix")


def test_unavailable_owners_leave_a_gap_and_do_not_substitute_the_latest_version(rack, monkeypatch):
    here = rack.rows[0]["path"]
    store = PlaybookStore(rack.runs.db, clock=rack.clock)
    old = started(store, body_of(agent("a", here), title="Previous"))
    started(store, body_of(agent("b", here)))
    rack.plans.put(str(Path(here) / "new.html"), plan_with("2.1"))
    monkeypatch.setattr(rack.plans, "get", lambda key: None)
    read = PlaybookStore.run
    monkeypatch.setattr(PlaybookStore, "run", lambda self, key: read(self, key) if key == old else None)
    monkeypatch.setattr(PlaybookStore, "version", lambda self, asked: {"version": None})
    result = history_records(rack.call, HistoryOwners(books=lambda: store))
    (run,) = rows(result, "playbook")
    assert run.title == "Previous" and run.coverage == REMOVED
    assert result.coverage["playbook"] == result.coverage["plan_step"] == REMOVED


def test_no_fallback_from_another_project_when_the_run_vanishes(rack, monkeypatch):
    monkeypatch.setattr(history_sources, "run_records", lambda *a, **k: None)
    result = history_records(rack.call)
    assert result.records == () and result.coverage["run"] == REMOVED
    stale = replace(rack.call, opened=replace(rack.call.project, repository=None))
    with pytest.raises(MapRefused, match="repository changed"):
        history_records(stale)


def test_untrusted_metadata_and_a_cut_ledger(rack, tmp_path, monkeypatch):
    plugin = Plugin(rack)
    plugin.enabled = True
    plugin.findings.extend([{"key": "<script>", "last_active": "invalid"}, {"last_active": "2025-01-01T00:00:00"}])
    ledger = DecisionLedger(tmp_path / "answers")
    monkeypatch.setattr(history_sources, "MAX_READ_ROWS", 1)
    monkeypatch.setattr(ledger, "read", lambda: [{"source": "doc", "doc": "/invalid\0/path"}])
    history = history_records(rack.call, HistoryOwners(ledger=ledger, coordinator=plugin))
    assert history.coverage["ledger"]["reason"] == "limit"
    assert len(rows(history, "coordinator")) == 1
    assert "<script>" not in repr(history)


@pytest.mark.parametrize("owner", ["pr", "playbook", "version", "after paths"])
def test_revocation_stops_reads_at_owner_boundaries(rack, monkeypatch, owner):
    live = True
    book = PlaybookStore(rack.runs.db, clock=rack.clock)
    started(book, body_of(agent("a", rack.rows[0]["path"])))
    owners = HistoryOwners(books=lambda: book if live else None, index=lambda repo: Index(7) if live else None)

    def revoke(*args):
        nonlocal live
        live = False
        return {}

    if owner == "after paths":
        monkeypatch.setattr(merge_scope, "changed_paths", revoke)
    elif owner == "version":
        read = PlaybookStore.run

        def opened(self, key):
            revoke()
            return read(self, key)

        monkeypatch.setattr(PlaybookStore, "run", opened)
        monkeypatch.setattr(PlaybookStore, "version", lambda *args: pytest.fail("book is off"))
    else:

        def revoke_owner(*args):
            if not live:
                return None
            revoke()
            return Index(7) if owner == "pr" else book

        owners = HistoryOwners(index=revoke_owner) if owner == "pr" else HistoryOwners(books=revoke_owner)
    with pytest.raises(MapRefused, match="available sources changed"):
        history_records(rack.call, owners)


def test_records_from_before_a_repository_rebinding_are_not_reassigned(rack):
    finding = rack.finding()
    store = FixStore(rack.runs.db, lambda job: job, clock=rack.clock)
    store.start("press-before", [Asked(finding, 1, BOATS)], [BOATS])
    store.ready(store.claim().lineage, "worker", PR)
    rack.clock.now += 60
    folder = Path(rack.rows[0]["path"])
    folder.rename(folder.with_name("previous"))
    make_repository(folder)
    project = rack.map.store.enroll_project(rack.rows[0]["path"], "New boats", anew=True)
    call = replace(rack.call, opened=project)
    result = history_records(call, HistoryOwners(index=lambda repo: Index(7)))
    assert not rows(result, "fix") and not rows(result, "pr") and not rows(result, "run")


def test_review_sources_recheck_run_ownership_before_reading_private_evidence(rack, monkeypatch):
    rack.finding()
    index = type(rack.map.index)
    original = index.runs_of

    def once(self, project):
        monkeypatch.setattr(index, "runs_of", lambda self, project: [])
        return original(self, project)

    monkeypatch.setattr(index, "runs_of", once)
    history = history_records(rack.call)
    assert history.coverage["run"]["reason"] == "unproven_scope"
    assert not rows(history, "finding")
