"""Exercise real git merges with isolated refs and a disposable test adapter. No model or live rack."""

import json
import os
import subprocess
from pathlib import Path

import click
import pytest
from click.testing import CliRunner
from lead_fakes import build, launch_and_start, ok, worker_appears

from tldrack.lead import cli, rehearsal as engine, rehearsal_cli as client


def g(root, *args):
    return subprocess.check_output(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "core.hooksPath=" + os.devnull,
            "-c",
            "user.name=Example",
            "-c",
            "user.email=t@example.test",
            *args,
        ],
        text=True,
    ).strip()


def add(root, name, files, base="main"):
    g(root, "switch", "-q", "-c", name, base)
    for path, text in files.items():
        (root / path).parent.mkdir(exist_ok=True, parents=True)
        if text is None:
            (root / path).unlink()
        else:
            (root / path).write_text(text)
    g(root, "add", "-A")
    g(root, "commit", "-qm", name)
    g(root, "switch", "-q", "main")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    g(tmp_path, "init", "--quiet", "-b", "main")
    (tmp_path / "shared").write_text("first\n")
    g(tmp_path, "add", "shared")
    g(tmp_path, "commit", "-qm", "first")
    g(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    add(tmp_path, "red", {"shared": "red\n"})
    add(tmp_path, "blue", {"shared": "blue\n"})
    add(tmp_path, "solo", {"independent": "solo\n"})
    return tmp_path


def batch(repo, *names):
    return engine.Batch(
        repo,
        engine.pin(repo, "base", "main", base=True),
        tuple(engine.pin(repo, f"S{n}", name) for n, name in enumerate(names, 1)),
        "R0101-abcd",
    )


def run(*args):
    return CliRunner().invoke(cli.lead, ["rehearse", *args])


def test_pairwise_conflicts_and_independent_order_leave_everything_alone(repo):
    (repo / "shared").write_text("uncommitted\n")
    (repo / "new").write_text("not tracked")
    g(repo, "add", "shared")

    def before():
        return g(repo, "show-ref"), g(repo, "status", "--porcelain"), g(repo, "count-objects"), (repo / ".git/index").read_bytes()

    state = before()
    result = run("red", "blue", "solo", "--json", "--affected")
    assert result.exit_code == 1, result.output
    report = json.loads(result.output)
    assert report["order"] == ["solo", "blue"]
    assert not report["ok"] and not report["stale"]
    conflict = report["branches"][0]
    assert conflict["peers"] == [{"step": "blue", "paths": ["shared"]}]
    assert conflict["paths"] == ["shared"] and not conflict["base_paths"]
    assert report["tests"]["state"] == "blocked"
    assert "CONFLICT" in engine.describe(report)
    assert state == before()
    assert (repo / "new").read_text() == "not tracked"
    assert not (repo / "independent").exists()


def test_workers_get_only_the_conflicts_reproduced_with_each_peer(repo):
    add(repo, "both", {"shared": "both", "independent": "both"})
    report = engine.rehearse(batch(repo, "red", "solo", "both"))
    assert report["order"] == ["S1", "S2"]
    messages = client.proposed(report)
    assert "'shared'" in messages["S1"] and "'independent'" not in messages["S1"]
    assert "'independent'" in messages["S2"] and "'shared'" not in messages["S2"]
    assert "S1 at 'shared'" in messages["S3"] and "S2 at 'independent'" in messages["S3"]


def test_base_conflict_and_already_merged_are_distinct(repo):
    g(repo, "update-ref", "refs/remotes/origin/main", "red")
    report = engine.rehearse(batch(repo, "red", "blue", "solo"))
    red, blue, _ = report["branches"]
    assert red["state"] == "included"
    assert blue["base_paths"] == ["shared"] and blue["peers"] == []
    assert report["order"] == ["S3"] and "with base" in engine.describe(report)


def test_chained_commits_and_dirty_whitespace(repo):
    add(repo, "second", {"other": "next\n"}, "red")
    combined = engine.rehearse(batch(repo, "second", "red", "solo"))
    assert combined["ok"] and combined["tests"] == {"state": "not requested"}
    add(repo, "space", {"new": "x  \n"})
    report = engine.rehearse(batch(repo, "space"))
    assert not report["ok"] and report["whitespace"]["state"] == "failed"


@pytest.mark.parametrize("bad", ["--help", "missing", "../sibling", "red~1", "red:shared", "red..blue"])
def test_only_local_named_branches(repo, bad):
    with pytest.raises(click.ClickException):
        engine.pin(repo, "S1", bad)


def test_missing_ambiguous_or_untrusted_options(repo):
    assert run("red", "red").exit_code == 1
    assert run("red", "--notify").exit_code == 2
    assert run("red", "--watch").exit_code == 2
    assert run("--base", "main").exit_code == 2
    assert run("--watch", "--affected").exit_code == 2
    result = run("red", "--affected", "--json")
    assert result.exit_code == 1 and json.loads(result.output)["tests"]["state"] == "unavailable"


@pytest.mark.parametrize(("exit_code", "state"), [(0, "passed"), (1, "failed"), (3, "no tests")])
def test_affected_adapter_gets_both_commits_only_in_detached_checkout(repo, exit_code, state):
    source = (
        """import os, subprocess, sys
from pathlib import Path
assert Path.cwd()==Path(os.environ['TLDRACK_REHEARSAL_ROOT'])
assert Path('shared').read_text().strip()=='red'
assert Path('independent').read_text().strip()=='solo'
assert 'TMUX' not in os.environ
assert subprocess.run(['git','symbolic-ref','-q','HEAD']).returncode==1
assert subprocess.check_output(['git','show',sys.argv[1]+':shared']).strip()==b'first'
Path('marker').touch()
print('test directory',Path.cwd())
"""
        f"sys.exit({exit_code})\n"
    )
    add(repo, "runner", {engine.CHECK_SCRIPT: source})
    selected = batch(repo, "red", "runner", "solo")
    assert engine.rehearse(selected)["tests"]["state"] == "not requested"
    result = engine.rehearse(selected, affected=True)
    assert result["tests"]["state"] == state
    assert "test directory" in result["tests"]["detail"]
    assert not Path(result["tests"]["detail"].split("test directory ")[1]).exists()
    assert not (repo / "marker").exists()
    assert result["ok"] == (exit_code != 1)


def test_timeout_and_disappearing_branch(repo):
    add(repo, "slow", {engine.CHECK_SCRIPT: "import time\ntime.sleep(10)\n"})
    assert engine.rehearse(batch(repo, "slow"), affected=True, timeout=1)["tests"]["state"] == "timeout"
    old = batch(repo, "red")
    g(repo, "branch", "-f", "red", "blue")
    result = engine.rehearse(old, affected=True)
    assert result["stale"] and not result["ok"] and result["tests"]["state"] == "blocked"


def live_run():
    return {
        "id": "R0101-abcd",
        "repo": "repo",
        "base": "main",
        "steps": [
            {
                "kind": "change",
                "state": "working",
                "step_id": "S1",
                "branch": "red",
                "worker_live": True,
                "worker_session": "one",
            },
            {
                "kind": "change",
                "state": "working",
                "step_id": "S2",
                "branch": "blue",
                "worker_live": True,
                "worker_session": "two",
            },
            {"kind": "change", "state": "closed", "step_id": "S3", "branch": "merged", "merge_proof": {"id": 1}},
            {"kind": "report", "state": "working", "step_id": "S4", "branch": "report"},
            {"kind": "change", "state": "pending", "step_id": "S5", "branch": None},
        ],
    }


def test_watcher_rehearses_only_changed_tips_and_delivers_through_tell(repo, monkeypatch):
    active = live_run()
    calls = []

    def post(verb, payload):
        calls.append((verb, payload))
        if verb == "whoami":
            assert payload == {"rehearsal": True}
            return {"run": active.get("id"), "rehearsal": True}
        assert verb == "tell"
        return {"outcome": "queued"}

    def get(path, **kwargs):
        if path == "/plugin/worktree/repos":
            return {"repos": [{"key": "repo", "path": str(repo)}]}
        assert path == "/lead/state"
        return {"runs": [dict(active)]}

    def events():
        yield
        g(repo, "branch", "-f", "blue", "solo")
        yield
        active.pop("id")
        yield

    monkeypatch.setattr(cli, "post", post)
    monkeypatch.setattr(client.mission_cli, "call", get)
    monkeypatch.setattr(client, "changes", events)
    result = run("--watch", "--notify", "--json")
    assert result.exit_code == 0, result.output
    first, second = map(json.loads, result.output.splitlines())
    assert not first["ok"] and second["ok"]
    assert {n["step"] for n in first["notifications"]} == {"S1", "S2"}
    sent = [p for v, p in calls if v == "tell"]
    assert len(sent) == 2 and all("'shared'" in p["text"] and p["rehearsal"]["run"] == first["run"] for p in sent)
    assert all(v not in ("status", "wait") for v, _ in calls)


def test_watcher_changed_run_and_unsafe_names_cannot_send(repo, monkeypatch):
    active = live_run()
    pinned = client.automatic(active, repo)
    monkeypatch.setattr(client, "read_run", lambda: {**active, "id": "different"})
    result = client.pass_once(pinned, active, affected=False, timeout=2, send=True)
    assert result["stale"] and "notifications" not in result
    conflict = next(r for r in result["branches"] if r["state"] == "conflict")
    conflict["paths"] = ["'unsafe'", "x\ny", "$HOME/read"]
    conflict["peers"][0]["paths"] = conflict["paths"]
    assert "unsafe" not in str(client.proposed(result))
    assert "$HOME" not in str(client.proposed(result))
    active["hold"] = {"reason": "pause"}
    assert {n["outcome"] for n in client.notify(pinned, result, active)} == {"skipped"}


def test_bridge_refuses_wrong_targets_and_preview_never_consumes_wake(tmp_path, monkeypatch):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    step = service.runs.step(run_id, "S1")
    monkeypatch.setattr(service, "_lead_acted", lambda *_: pytest.fail("treated rehearsal as lead action"))
    assert ok(service.handle("whoami", {"rehearsal": True}, lead))["run"] == run_id
    target = {"run": run_id, "branch": step["branch"], "worker": worker}
    for key in target:
        assert service.handle("tell", {"step": "S1", "text": "review", "rehearsal": {**target, key: "other"}}, lead)[0] == 409
    result = ok(service.handle("tell", {"step": "S1", "text": "review", "rehearsal": target}, lead))
    assert result["outcome"] in ("queued", "delivered")
