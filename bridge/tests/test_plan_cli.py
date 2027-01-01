"""`tldrack plan`: each verb on a real file, what reaches the rack, and the lock under 24 writers.

No bridge runs here. `rack` stands in for it and records what the CLI would have sent; the lock test
starts real processes pointed at a port nothing listens on.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import click
import pytest
from ports import free_port
from click.testing import CliRunner

from tldrack import plan_cli, plan_doc, plan_file, plan_page
from tldrack.mission_cli import TmuxSilent
from tldrack.plan_guide import GUIDE

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/plan-vectors.json").read_text(encoding="utf-8")
)


class Rack:
    """The bridge, as the CLI sees it: every call recorded, each route's answer settable, or down."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.answers: dict[str, dict] = {"/plan": {"ok": True}, "/plan/mine": {"path": None}, "/plan/led": {"led": False}}
        self.down = False

    def __call__(self, path: str, body: dict | None = None, **_kwargs: object) -> dict:
        if self.down:
            raise click.ClickException("bridge not reachable: refused")
        self.calls.append((path, body or {}))
        return self.answers[path]

    def pushes(self) -> list[dict]:
        return [body for path, body in self.calls if path == "/plan"]


@pytest.fixture
def rack(monkeypatch) -> Rack:
    stand_in = Rack()
    monkeypatch.setattr(plan_cli, "bridge_call", stand_in)
    monkeypatch.setattr(plan_cli, "own_session", lambda: "wt-test")
    monkeypatch.delenv(plan_cli.PLAN_ENV, raising=False)
    return stand_in


@pytest.fixture
def plan_path(tmp_path) -> Path:
    path = tmp_path / "plan.html"
    path.write_text(plan_page.new_page(copy.deepcopy(VECTORS["base"])), encoding="utf-8")
    return path


def run(*args: object):
    return CliRunner().invoke(plan_cli.plan, [str(arg) for arg in args], catch_exceptions=False)


def on_disk(path: Path) -> dict:
    return plan_doc.read_island(path.read_text(encoding="utf-8"))


# ── writing ─────────────────────────────────────────────────────────────────


def test_new_writes_a_valid_plan_and_will_not_replace_one(tmp_path, rack):
    path = tmp_path / "docs" / "plans" / "load.html"
    result = run("new", path, "--title", "A faster load")
    assert result.exit_code == 0 and f"wrote {path}" in result.output and "tldrack plan draw" in result.output
    assert plan_doc.validate(on_disk(path)) == [] and on_disk(path)["title"] == "A faster load"
    assert rack.pushes() == []  # a template is not a plan anyone follows yet
    again = run("new", path, "--title", "Other")
    assert again.exit_code == 1 and "--force replaces it" in again.output and on_disk(path)["title"] == "A faster load"


def test_a_new_plan_starts_the_section_that_keeps_what_was_asked(tmp_path, rack):
    path = tmp_path / "load.html"
    run("new", path, "--title", "A faster load")
    (section,) = on_disk(path)["sections"]
    assert section["id"] == plan_doc.DECIDED_SECTION
    head, rule, *rows = section["markdown"].splitlines()
    assert head == "| # | Question | Answer | Decided by | Shapes |" and set(rule) == {"|", "-"}
    assert [row.split("|")[4].strip() for row in rows] == ["operator", "author"]  # one asked, one a default taken


def test_check_says_ok_or_lists_every_problem(plan_path, rack):
    assert run("check", "--plan", plan_path).output == "ok: 4 steps in 2 phases, 3 waves\n"
    plan = on_disk(plan_path)
    plan["steps"][2]["after"] = ["9.9"]
    plan["steps"][3]["model"] = "haiku"
    plan_path.write_text(plan_doc.write_island(plan_path.read_text(encoding="utf-8"), plan), encoding="utf-8")
    result = run("check", "--plan", plan_path)
    assert result.exit_code == 1 and "2 problem(s)" in result.output
    assert 'steps[2].after: unknown step "9.9"' in result.output and 'steps[3].model: unknown model "haiku"' in result.output


@pytest.mark.parametrize("base", ["main", "feat/collect"])
def test_check_warns_about_losing_a_custom_base_without_contacting_the_host(plan_path, rack, base):
    plan = on_disk(plan_path)
    plan["run"] = {"base": base}
    plan_path.write_text(plan_page.new_page(plan), encoding="utf-8")
    result = run("check", "--plan", plan_path)
    assert result.exit_code == 0 and result.stdout == "ok: 4 steps in 2 phases, 3 waves\n"
    if base == "main":
        assert result.stderr == ""
    else:
        assert f"origin/{base}" in result.stderr
        assert "deletes head branches on merge" in result.stderr and "deletes head branches on merge" in GUIDE
    assert rack.calls == [] and on_disk(plan_path) == plan


def test_draw_adopts_a_page_that_has_only_the_block_and_tells_the_rack(tmp_path, rack):
    path = tmp_path / "bare.html"
    block = json.dumps(VECTORS["base"])
    path.write_text(
        f"<html><head></head><body>\n{plan_doc.ISLAND_OPEN}{block}{plan_doc.ISLAND_CLOSE}\n<p>mine</p></body></html>",
        encoding="utf-8",
    )
    assert run("draw", "--plan", path).output == f"drew {path}\n"
    page = path.read_text(encoding="utf-8")
    assert plan_page.STYLE_OPEN in page and plan_page.SCRIPT_OPEN in page and "<p>mine</p>" in page
    assert plan_page.stamp(page, on_disk(path)) == page
    (push,) = rack.pushes()
    assert push["path"] == str(path) and push["page"] == page and push["plan"] == on_disk(path) and push["session"] == "wt-test"


def test_draw_refuses_a_plan_that_is_not_valid_and_leaves_the_file(plan_path, rack):
    plan = on_disk(plan_path)
    plan["steps"][0]["after"] = ["2.2"]
    broken = plan_doc.write_island(plan_path.read_text(encoding="utf-8"), plan)
    plan_path.write_text(broken, encoding="utf-8")
    result = run("draw", "--plan", plan_path)
    assert result.exit_code == 1 and "a loop in after" in result.output
    assert plan_path.read_text(encoding="utf-8") == broken and rack.pushes() == []


# ── reading ─────────────────────────────────────────────────────────────────


def test_status_next_and_brief_read_without_calling_the_rack(plan_path, rack):
    status = run("status", "--plan", plan_path)
    assert status.output.startswith("A faster first load — 1 / 4 done") and status.output.endswith(f"\n{plan_path}\n")
    assert (
        run("next", "--plan", plan_path).output
        == f"2.1 · Move parsing to a worker · Opus · L\n    tldrack plan brief 2.1 --plan {plan_path}\n"
    )
    brief = run("brief", "2.1", "--plan", plan_path)
    assert (
        brief.output.startswith("# Step 2.1 · Move parsing to a worker   [READY]") and "## Rules for every step" in brief.output
    )
    assert run("brief", "7.7", "--plan", plan_path).exit_code == 1
    assert rack.calls == []


# ── changing ────────────────────────────────────────────────────────────────


def test_claim_then_done_moves_the_file_and_the_rack(plan_path, rack):
    assert run("claim", "2.1", "--plan", plan_path).output == f"claimed 2.1 for wt-test in {plan_path}\n"
    assert on_disk(plan_path)["steps"][2]["claim"]["by"] == "wt-test"
    assert run("claim", "2.1", "--plan", plan_path).output == f"already holds 2.1 for wt-test in {plan_path}\n"
    assert run("claim", "2.1", "--as", "wt-other", "--plan", plan_path).exit_code == 1

    run("done", "1.2", "PR #2", "--plan", plan_path)
    result = run("done", "2.1", "PR #3", "--plan", plan_path)
    assert result.output == f"done 2.1 · PR #3 in {plan_path}\nnow ready: 2.2\n"
    step = on_disk(plan_path)["steps"][2]
    assert step["state"] == "done" and step["done"]["note"] == "PR #3" and "claim" not in step
    # Every verb that ran pushed, the claim that changed nothing included: a push is also a re-sync.
    assert [push["plan"]["steps"][2]["state"] for push in rack.pushes()] == ["doing", "doing", "doing", "done"]
    assert rack.pushes()[-1]["page"] == plan_path.read_text(encoding="utf-8")


def test_a_refused_change_leaves_every_byte(plan_path, rack):
    before = plan_path.read_bytes()
    result = run("done", "2.2", "PR #9", "--plan", plan_path)
    assert result.exit_code == 1 and "2.2 follows 1.2, 2.1, which is not done" in result.output
    assert plan_path.read_bytes() == before and rack.pushes() == []


def test_drop_and_reopen(plan_path, rack):
    assert run("drop", "2.1", "--reason", "folded into 1.2", "--plan", plan_path).exit_code == 0
    assert on_disk(plan_path)["steps"][2]["state"] == "dropped" and "folded into 1.2" in on_disk(plan_path)["steps"][2]["notes"]
    assert run("reopen", "2.1", "--plan", plan_path).output == f"reopened 2.1 in {plan_path}\n"
    assert on_disk(plan_path)["steps"][2]["state"] == "todo"


def test_a_bridge_that_is_down_never_fails_a_tick(plan_path, rack):
    rack.down = True
    result = run("claim", "2.1", "--plan", plan_path)
    assert result.exit_code == 0 and "claimed 2.1" in result.output
    assert "the rack was not told (bridge not reachable: refused)" in result.output and "tldrack plan sync" in result.output
    assert on_disk(plan_path)["steps"][2]["state"] == "doing"


def test_a_slow_tmux_never_fails_a_change_that_is_written(plan_path, rack, monkeypatch):
    def slow():
        raise TmuxSilent("tmux did not answer")

    monkeypatch.setattr(plan_cli, "own_session", slow)
    result = run("drop", "2.1", "--reason", "folded into 1.2", "--plan", plan_path)
    assert result.exit_code == 0 and "the rack was not told (tmux did not answer)" in result.output, result.output
    assert on_disk(plan_path)["steps"][2]["state"] == "dropped"


def test_sync_pushes_what_the_file_says_and_needs_the_bridge(plan_path, rack):
    before = plan_path.read_bytes()
    assert run("sync", "--plan", plan_path).output == f"synced {plan_path}\n"
    assert rack.pushes()[0]["plan"] == on_disk(plan_path) and plan_path.read_bytes() == before
    rack.down = True
    assert run("sync", "--plan", plan_path).exit_code == 1


def test_a_step_a_lead_run_delivers_is_not_ticked_by_hand(plan_path, rack):
    rack.answers["/plan/led"] = {"led": True, "run": "R1128-a592", "run_step": "S3"}
    before = plan_path.read_bytes()
    result = run("done", "2.1", "PR #3", "--plan", plan_path)
    assert result.exit_code == 1 and "step S3 of LEAD run R1128-a592" in result.output and "tldrack lead ready" in result.output
    assert plan_path.read_bytes() == before
    assert rack.calls == [("/plan/led", {"session": "wt-test", "path": str(plan_path), "step": "2.1"})]


# ── which file ──────────────────────────────────────────────────────────────


def test_with_no_plan_named_the_rack_says_which_one_this_session_follows(plan_path, rack):
    rack.answers["/plan/mine"] = {"path": str(plan_path)}
    assert run("status").output.endswith(f"\n{plan_path}\n")
    rack.answers["/plan/mine"] = {"path": None}
    result = run("status")
    assert result.exit_code == 1 and "name the plan: --plan <file>" in result.output


def test_the_environment_names_the_plan(plan_path, rack, monkeypatch):
    monkeypatch.setenv(plan_cli.PLAN_ENV, str(plan_path))
    assert run("check").exit_code == 0 and rack.calls == []


def linked_tree(tmp_path: Path) -> tuple[Path, Path]:
    """A main checkout and a linked worktree of it, as git lays them out on disk (`checkouts.py` § the files)."""
    main, tree = tmp_path / "repo", tmp_path / "trees" / "step"
    private = main / ".git" / "worktrees" / "step"
    private.mkdir(parents=True)
    (private / "commondir").write_text("../..\n", encoding="utf-8")
    (private / "HEAD").write_text("ref: refs/heads/step\n", encoding="utf-8")
    tree.mkdir(parents=True)
    (tree / ".git").write_text(f"gitdir: {private}\n", encoding="utf-8")
    return main, tree


def test_a_path_in_a_linked_worktree_means_the_main_checkouts_copy(tmp_path, rack):
    main, tree = linked_tree(tmp_path)
    page = plan_page.new_page(copy.deepcopy(VECTORS["base"]))
    for root in (main, tree):
        (root / "docs").mkdir()
        (root / "docs" / "plan.html").write_text(page, encoding="utf-8")
    result = run("claim", "2.1", "--plan", tree / "docs" / "plan.html")
    assert result.exit_code == 0 and str(main.resolve() / "docs" / "plan.html") in result.output
    assert on_disk(main / "docs" / "plan.html")["steps"][2]["state"] == "doing"
    assert (tree / "docs" / "plan.html").read_text(encoding="utf-8") == page


def test_a_note_from_a_worktree_lands_in_the_main_copy_once_and_is_pushed(tmp_path, rack):
    main, tree = linked_tree(tmp_path)
    page = plan_page.new_page(copy.deepcopy(VECTORS["base"]))
    for root in (main, tree):
        (root / "docs").mkdir()
        (root / "docs" / "plan.html").write_text(page, encoding="utf-8")
    first = run("note", "2.2", "Keep the old default for a release", "--plan", tree / "docs" / "plan.html")
    assert first.exit_code == 0 and first.output.startswith("noted on 2.2 in " + str(main.resolve()))
    again = run("note", "2.2", "Keep the old default for a release", "--plan", main / "docs" / "plan.html")
    assert again.exit_code == 0 and again.output.startswith("already noted on 2.2")
    written = on_disk(main / "docs" / "plan.html")
    assert written["steps"][3]["notes"] == "Keep the old default for a release"
    assert (tree / "docs" / "plan.html").read_text(encoding="utf-8") == page
    assert rack.pushes()[0]["plan"] == written and rack.pushes()[0]["path"] == str(main.resolve() / "docs" / "plan.html")
    refused = run("note", "1.1", "too late", "--plan", main / "docs" / "plan.html")
    assert refused.exit_code == 1 and "1.1 is done" in refused.output


def test_a_file_only_the_worktree_has_stays_there(tmp_path):
    _main, tree = linked_tree(tmp_path)
    (tree / "new.html").write_text("x", encoding="utf-8")
    assert plan_file.main_copy(tree / "new.html") == (tree / "new.html").resolve()


# ── import ──────────────────────────────────────────────────────────────────

MARKDOWN = """# A small plan

What it is for.

## 01 · Phase 1 · Only

### [x] 1.1 · First
- **Model:** Opus · **After:** — · **Size:** S
- **Done:** 2026-11-20 · PR #1

### [ ] 1.2 · Second
- **Model:** Opus · **After:** 1.1 · **Size:** M
"""


def test_import_writes_the_plan_and_says_what_it_counted(tmp_path, rack):
    source, out = tmp_path / "old.md", tmp_path / "plans" / "new.html"
    source.write_text(MARKDOWN, encoding="utf-8")
    result = run("import", source, "--out", out)
    assert result.exit_code == 0
    assert f"wrote {out}\n2 steps (1 done, 1 not) in 1 phases, 1 models, 0 sections\n" in result.output
    assert f"{source} is now stale" in result.output
    plan = on_disk(out)
    assert plan["imported_from"] == str(source) and plan_doc.validate(plan) == []
    assert rack.pushes()[0]["plan"]["imported_from"] == str(source)
    assert run("import", source, "--out", out).exit_code == 1


def test_an_import_that_does_not_validate_writes_nothing(tmp_path, rack):
    source, out = tmp_path / "old.md", tmp_path / "new.html"
    source.write_text(MARKDOWN.replace("**After:** 1.1", "**After:** 7.7"), encoding="utf-8")
    result = run("import", source, "--out", out)
    assert result.exit_code == 1 and "nothing was written" in result.output and 'unknown step "7.7"' in result.output
    assert not out.exists() and rack.pushes() == []


# ── the guide ───────────────────────────────────────────────────────────────


def test_the_guide_names_every_key_and_verb(rack):
    assert run("guide").output == GUIDE
    for key in (*plan_doc._PLAN_KEYS, *plan_doc._STEP_KEYS):
        assert f"    {key} " in GUIDE, key
    for verb in plan_cli.plan.commands:
        assert verb == "guide" or f"tldrack plan {verb}" in GUIDE, verb


# ── the lock ────────────────────────────────────────────────────────────────


def test_twenty_four_writers_at_once_lose_no_tick(tmp_path):
    plan = copy.deepcopy(VECTORS["base"])
    plan["steps"] = [
        {"id": f"1.{n}", "phase": "1", "title": f"Step {n}", "model": "opus", "after": [], "state": "todo"} for n in range(24)
    ]
    path = tmp_path / "plan.html"
    path.write_text(plan_page.new_page(plan), encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key not in ("TMUX", "TMUX_PANE", plan_cli.PLAN_ENV)}
    env["TLDRACK_STATUS_PORT"] = str(free_port())
    entry = "from tldrack.plan_cli import plan; plan()"
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", entry, "done", f"1.{n}", f"PR #{n}", "--plan", str(path)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for n in range(24)
    ]
    for writer in writers:
        out, err = writer.communicate(timeout=120)
        assert writer.returncode == 0, err.decode()
        assert b"the rack was not told" in err
    written = on_disk(path)
    assert [step["state"] for step in written["steps"]] == ["done"] * 24
    assert sorted(step["done"]["note"] for step in written["steps"]) == sorted(f"PR #{n}" for n in range(24))
    assert path.read_text(encoding="utf-8") == plan_page.new_page(written)
    assert not list(tmp_path.glob("*.tmp")) and not list(tmp_path.glob(".*.tmp"))
