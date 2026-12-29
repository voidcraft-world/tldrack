"""scripts/full_run.py: which commit had a green full run, and what a red night says."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import full_run
from full_run import GREEN, NONE, RED, RUNNING, Standing


def asking(*runs: dict):
    """A `gh` that knows these full runs, newest first. `gate`: how `gate / ci-ok` ended, None when it never ran."""

    def gh(*args: str) -> str:
        if args[:2] == ("run", "list"):
            assert args[args.index("--workflow") + 1] == "full.yml"
            return json.dumps([{"databaseId": n, **run} for n, run in enumerate(runs)])
        gate = runs[int(args[2])]["gate"]
        return json.dumps({"jobs": [{"name": "gate / ci-ok", "conclusion": gate}] if gate else []})

    return gh


def ended(conclusion: str, gate: str | None, sha: str = "a" * 40) -> dict:
    return {"status": "completed", "conclusion": conclusion, "gate": gate, "headSha": sha}


GOING = {"status": "in_progress", "conclusion": "", "gate": None, "headSha": "a" * 40}


@pytest.mark.parametrize(
    ("runs", "found"),
    [
        ([], Standing(NONE)),
        ([ended("success", "success")], Standing(GREEN, 0)),
        ([ended("success", None)], Standing(NONE)),
        ([ended("success", None), ended("success", "success")], Standing(GREEN, 1)),
        ([ended("failure", "failure"), ended("success", "success")], Standing(RED, 0)),
        ([ended("failure", None)], Standing(RED, 0)),
        ([ended("cancelled", None)], Standing(RED, 0)),
        ([GOING, ended("success", "success")], Standing(RUNNING, 0)),
    ],
    ids=["none", "green", "nothing-to-do", "nothing-to-do-over-green", "red-again", "died-early", "cancelled", "going"],
)
def test_the_newest_run_that_ran_its_gate_decides(runs, found):
    assert full_run.standing(asking(*runs), "a" * 40) == found


def test_the_last_green_run_is_found_past_red_and_empty_nights():
    runs = [ended("failure", "failure", "c" * 40), ended("success", None, "b" * 40), ended("success", "success", "9" * 40)]
    assert full_run.last_green(asking(*runs)) == "9" * 40
    assert full_run.last_green(asking(*runs[:2])) is None


def test_the_name_of_a_red_report_holds_numbers_and_hashes_and_no_other_word_of_a_commit():
    commits = [("aaa", "Merge pull request #12 from o/x"), ("bbb", "$(whoami) pushed"), ("ccc", "A squash (#13)")]
    assert full_run.since("0123456789", commits) == "since 0123456: #12 bbb #13"
    assert full_run.since("0123456789", [(str(n), "") for n in range(10)]).endswith("7 and 2 more")
    assert full_run.since(None, []) == "no full run was green yet"


def test_a_red_report_names_each_failed_job_and_the_commits_and_tells_a_queue_from_a_break():
    jobs = [
        {"name": "gate / python (lab)", "conclusion": "failure", "steps": [{"conclusion": "success"}]},
        {"name": "gate / install / install (macos)", "conclusion": "cancelled", "steps": []},
        {"name": "gate / purity", "conclusion": "success"},
        {"name": "gate / ci-ok", "conclusion": "failure"},
        {"name": "report", "conclusion": None},
    ]
    text = full_run.report(jobs, "0123456789", [("aaa", "Merge pull request #12 from o/x")])
    assert "- **gate / python (lab)**: failure" in text and "- `aaa` Merge pull request #12" in text
    assert "(macos)**: cancelled before it ran: GitHub gave it no runner" in text
    assert "purity" not in text and "ci-ok" not in text


def test_the_commits_since_are_the_merges_and_not_what_they_merged(tmp_path: Path):
    def git(*args: str) -> str:
        who = ("-c", "user.name=x", "-c", "user.email=x@example.com", "-c", "commit.gpgsign=false")
        return subprocess.run(["git", *who, *args], cwd=tmp_path, capture_output=True, text=True, check=True).stdout.strip()

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "green")
    green = git("rev-parse", "HEAD")
    git("checkout", "-qb", "topic")
    git("commit", "-q", "--allow-empty", "-m", "inside")
    git("checkout", "-q", "main")
    git("merge", "-q", "--no-ff", "-m", "Merge pull request #7 from o/topic", "topic")
    assert [subject for _, subject in full_run.commits_since(green, tmp_path)] == ["Merge pull request #7 from o/topic"]


@pytest.mark.parametrize(
    ("event", "state", "due"), [("schedule", GREEN, "no"), ("schedule", RED, "yes"), ("workflow_dispatch", GREEN, "yes")]
)
def test_a_green_commit_is_due_only_by_hand(tmp_path, monkeypatch, event, state, due):
    monkeypatch.setattr(full_run, "standing", lambda *_: Standing(state, 1))
    monkeypatch.setattr(full_run, "last_green", lambda *_: None)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    assert full_run.main(["--due"]) == 0
    assert f"due={due}\n" in (tmp_path / "out").read_text()
