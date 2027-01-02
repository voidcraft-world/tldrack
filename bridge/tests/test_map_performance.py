"""The read side of a busy map. Run with pytest -s for costs, assert work counts independent of machine speed."""

import json
from contextlib import contextmanager
from functools import partial
from time import perf_counter

from test_map_store import SESSION, World, idea, make_repository, read, source

from tldrack.project_map import store as store_module
from tldrack.project_map.run_sources import SavedReport, saved_reports
from tldrack.project_map.store import KEPT_HIDDEN, MapEvent, in_batches


def busy_project(root, count=128, versions=12):
    world = World(root)
    store = world.store()
    boats, kites = [store.enroll_project(str(world.serve(make_repository(root / name))), name) for name in ("Boats", "Kites")]
    files, reports = [], []
    with store.db.write() as conn:
        for n in range(count * 9):
            run = f"R0101-{n:04x}"
            project = boats if n < count else kites
            path = root / "runs" / run / "reports" / "S1"
            conn.execute(
                "INSERT INTO lead_runs(id, title, lead_identity, parallel_max, spawn_cap, state, created_at, repo)"
                " VALUES (?, 'Fold', 'lead', 1, 1, 'ended', ?, ?)",
                (run, world.now, project.repository.key),
            )
            conn.execute(
                "INSERT INTO lead_steps(run_id, step_id, ord, title, brief, kind, lane, after, state, report_path)"
                " VALUES (?, 'S1', 1, 'Fold', '', 'report', 'any', '[]', 'closed', ?)",
                (run, str(path)),
            )
            if project == boats:
                path.parent.mkdir(parents=True)
                path.write_text("Fold")
                files.append(path)
                reports.append(source(boats.id, {"kind": "report", "run": run, "step": "S1"}))
    events = [read("source", {**report, "title": f"Fold {v}"}) for v in range(versions) for report in reports]
    for n in range(count):
        refs = [r["id"] for r in (reports + reports)[n : n + 8]]
        events.append(
            MapEvent(
                "idea",
                idea("Fold", evidence=refs, actor=SESSION, state="proposed", detail="Fold twice"),
                SESSION,
                press=f"press-{n:04}",
            )
        )
    for batch in in_batches(events):
        store.append_events(boats.id, batch)
    store.saved = partial(saved_reports, store.db)
    return world, store, boats.id, files


def test_busy_project(tmp_path, monkeypatch):
    world, store, project, files = busy_project(tmp_path)
    probes, locks, queries = [], [], []
    original = SavedReport.is_there
    write = store.db.write

    def counted(report):
        probes.append(report.path)
        return original(report)

    @contextmanager
    def timed_write():
        with write() as conn:
            start = perf_counter()
            yield conn
        locks.append((perf_counter() - start) * 1000)

    monkeypatch.setattr(SavedReport, "is_there", counted)
    monkeypatch.setattr(store.db, "write", timed_write)

    def measure(stage):
        probes.clear()
        locks.clear()
        queries.clear()
        with store.db.read() as conn:
            conn.set_trace_callback(lambda sql: queries.append(sql.split()[0]))
        start = perf_counter()
        view = store.read_as_of(project)
        elapsed = (perf_counter() - start) * 1000
        with store.db.read() as conn:
            conn.set_trace_callback(None)
        print(stage, "ms", round(elapsed, 3), "write_ms", round(sum(locks), 3), "probes", len(probes), "queries", len(queries))
        assert sorted(probes) == sorted(files)
        return view

    assert not measure("present").hidden
    assert queries and not locks
    for path in files:
        path.unlink()
    assert len(measure("deleted").hidden) == len(files)
    assert len(measure("hidden").hidden) == len(files)
    assert 0 < len(queries) < 10 and not locks, "one traversal for all missing reports"
    world.now += KEPT_HIDDEN
    assert not measure("purged").hidden
    assert not measure("again").hidden
    assert 0 < len(queries) < 10 and not locks, "a purge with nothing left must not take the writer"


def test_a_check_never_decodes_old_covered_versions_or_lists_the_other_project(tmp_path, monkeypatch):
    _, store, project, files = busy_project(tmp_path, count=8)
    assert sorted(report.path for report in saved_reports(store.db, project)) == sorted(files)
    decoded = []
    loads = json.loads

    def observed(text, *args, **kwargs):
        item = loads(text, *args, **kwargs)
        if isinstance(item, dict) and "locator" in item:
            decoded.append(item["title"])
        return item

    monkeypatch.setattr(store_module.json, "loads", observed)
    store.read_as_of(project)
    assert decoded == []
    files[0].unlink()
    assert len(store.read_as_of(project).hidden) == len(files)
    assert decoded and set(decoded) == {"Fold 11"}
    files[0].write_text("Fold")
    assert not store.read_as_of(project).hidden
    assert set(decoded) == {"Fold 11"}
