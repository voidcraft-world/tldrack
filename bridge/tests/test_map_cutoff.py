"""Timeline reads through the guarded route on a temporary rack and local repository."""

import json
from pathlib import Path

import pytest
from test_map_direction import accept, ask, rack as rack
from test_map_merge_scope import Repo
from test_map_run_sources import MERGED
from test_memory_routes import PANE_OF

from tldrack.project_map import timeline, wire


def cut(rack, **more):
    defaults = dict(feature=None, cutoff=None, known_at=None, ref=None, file=None)
    reply = ask(rack, "timeline_at", **{**defaults, **more})
    return reply if "error" in reply else timeline.check_reply(reply)


def landed(rack, step, commit, by="lead merge"):
    number = int(step[1:]) + 10
    url = f"https://github.com/o/r/pull/{number}"
    rack.close(step, {**MERGED, "commit": commit, "by": by, "pr": number, "url": url}, pr=url)


def change(rack, repo, step, title, path):
    rack.step(step, title)
    landed(rack, step, repo.merge(path))
    return int(rack.clock.now)


def test_scrub_back_before_the_confirmation_and_its_test(rack):
    repo = Repo(rack.rows[0]["path"])
    (feature,) = accept(rack, Canvas=["canvas/**"])
    early = change(rack, repo, "S3", "Redraw", "canvas/paint.py")
    late = change(rack, repo, "S4", "Confirm erase", "canvas/test_confirm.py")
    rack.ask("Confirm before clearing?", "S3", "S4", answer="Always confirm")
    rack.select(rack.project, rack.run_ref(rack.project))
    selected = dict(feature=feature, cutoff=early)
    (first,) = cut(rack, **selected)["events"]
    assert first["source"]["title"] == "Redraw"
    assert first["recorded"] and first["observed_at"] > early
    assert not cut(rack, **selected, known_at=early)["events"]
    latest = cut(rack, feature=feature)
    decision = next(event for event in latest["events"] if event["detail"] == "Always confirm")
    now = int(rack.clock.now)
    known = cut(rack, feature=feature, known_at=now, ref=decision["record"])
    assert decision in known["events"]
    assert "Always confirm" in json.dumps(cut(rack, feature=feature, ref=first["record"])["tree"])
    second, again = cut(rack, feature=feature, cutoff=late)["events"]
    assert again == first
    (test,) = second["files"]
    assert test["path"] == "canvas/test_confirm.py"
    lookup = dict(feature=feature, ref=second["record"], file=test["id"])
    assert cut(rack, **lookup)["excerpt"]["text"] == "canvas/test_confirm.py: Change 2."
    assert cut(rack, **lookup, cutoff=early, status=422)["code"] == "unknown_ref"
    assert cut(rack, **lookup, path="../elsewhere", status=400)["code"] == "invalid"
    assert cut(rack, **selected, ref=first["record"], file=test["id"], status=422)["code"] == "unknown_ref"
    before = cut(rack, **selected, ref=first["record"])
    assert before["tree"]["page"]["selection"]["ref"] == first["record"]
    assert "confirm" not in json.dumps(before).lower()
    Path(repo.path, test["path"]).unlink()
    assert cut(rack, **lookup, cutoff=late)["excerpt"] is None
    repo.merge("notes")
    assert cut(rack, **lookup, cutoff=late)["excerpt"] is None


def test_report_only_and_a_removed_report_even_at_an_old_date(rack):
    held = rack.report("S3", title="Canvas study")
    rack.select(rack.project, rack.run_ref(rack.project))
    when = int(rack.clock.now)
    rack.clock.now += 60
    report = next(row for row in cut(rack, known_at=when)["events"] if row["source"]["title"] == "Canvas study")
    assert report["source"]["proof"] and report["files"] == []
    assert cut(rack, ref=report["record"], cutoff=when)["tree"]["page"]["records"]
    held.unlink()
    assert "Canvas study" not in json.dumps(cut(rack, cutoff=when, known_at=when))
    assert cut(rack, cutoff=when, ref=report["record"], status=422)["code"] == "unknown_ref"


def test_simultaneous_changes_share_an_inclusive_stop(rack):
    repo = Repo(rack.rows[0]["path"])
    (feature,) = accept(rack, Canvas=["canvas/**"])
    when = change(rack, repo, "S3", "First", "canvas/a")
    rack.clock.now -= 120
    assert when == change(rack, repo, "S4", "Other", "canvas/b")
    assert not cut(rack, feature=feature, cutoff=when - 1)["events"]
    rows = cut(rack, feature=feature, cutoff=when)["events"]
    assert len(rows) == 2
    assert rows == sorted(rows, key=lambda row: row["source"]["ref"])
    assert cut(rack, cutoff=when + 1, status=409)["code"] == "ahead"
    assert cut(rack, feature="feature-111111111111", status=422)["code"] == "unknown_ref"
    assert cut(rack, pane=PANE_OF["rs-dev-a"], status=403)["code"] == "not_operator"
    assert cut(rack, file="file-000000000000", status=400)["code"] == "invalid"
    bad = cut(rack, feature=feature, cutoff=when)
    bad["events"][0]["source"]["at"] += 1
    with pytest.raises(wire.MapInvalid):
        timeline.check_reply(bad)


def test_undated_merge_is_unknown_and_never_placed_by_observation(rack):
    repo = Repo(rack.rows[0]["path"])
    (feature,) = accept(rack, Canvas=["canvas/**"])
    rack.step("S3", "Redraw")
    landed(rack, "S3", repo.merge("canvas/ink.py"), by="close")
    (row,) = cut(rack, feature=feature)["events"]
    assert row["source"]["at"] is None
    page = cut(rack, feature=feature, ref=row["record"])["tree"]["page"]
    assert next(r for r in page["records"] if r["id"] == row["record"])["effective_at"] is None
    past = cut(rack, feature=feature, cutoff=int(rack.clock.now))
    assert not past["events"] and "Unknown dates omitted" in past["gaps"]


def test_file_preview_is_pinned_and_skips_links_and_binary_data(rack):
    repo = Repo(rack.rows[0]["path"])
    (feature,) = accept(rack, Canvas=["canvas/**"])
    rack.step("S3", "Draw")
    root = Path(repo.path) / "canvas"

    def other_files():
        (root / "link").symlink_to("paint")
        (root / "data").write_bytes(b"bytes\0")

    commit = repo.merge("canvas/paint", change=other_files)
    landed(rack, "S3", commit)
    repo.merge("canvas/paint")
    (event,) = cut(rack, feature=feature)["events"]
    seen = {f["path"]: cut(rack, feature=feature, ref=event["record"], file=f["id"])["excerpt"] for f in event["files"]}
    assert seen == {"canvas/link": None, "canvas/data": None, "canvas/paint": {"text": "canvas/paint: Change 1.", "cut": False}}


def test_an_idea_that_was_settled_later_stands_as_it_did_at_the_cutoff(rack):
    (feature,) = accept(rack, Canvas=["canvas/**"])
    of = {"paths": ["canvas/paint.py"], "revision": None, "conditions": None}
    idea = rack.pin(rack.project, scope=of)["idea"]
    opened = int(rack.clock.now)
    rack.clock.now += 60
    parked = rack.decide(idea, "park", press="press-0201", reason="Not now")
    rack.clock.now += 60
    back = rack.decide(parked, "reopen", press="press-0202")
    again = int(rack.clock.now)
    rack.clock.now += 60
    rack.decide(back, "decline", press="press-0203", reason="It costs too much")

    def states(**more):
        return [(event["source"]["state"], event["detail"]) for event in cut(rack, feature=feature, **more)["events"]]

    assert states() == [("declined", "It costs too much"), ("parked", "Not now")]
    assert states(cutoff=again + 59) == [("open", None), ("parked", "Not now")]
    assert states(cutoff=opened + 59) == [("open", None)] == states(cutoff=opened + 59, known_at=opened + 59)
    assert states(cutoff=opened - 1) == [], "it was not there yet"
