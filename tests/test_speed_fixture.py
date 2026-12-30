"""scripts/speed_fixture.py: what the busy rack is made of, what it refuses to touch, and what it calls a foreign write. No rack is
started: the disposable repository is real Git in a root of its own, and a bridge is a stand-in."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dev_rack
import speed
import speed_fixture as fixture
from speed_fixture import Spec

SMALL = Spec(rows=5, trees=12, nested_trees=2, dirty_trees=4, ahead_trees=3, files=12, commits=3, plans=2, plan_steps=6)
MARK = "0123456789abcdef01234567"


@pytest.fixture(scope="module")
def built():
    """One small repository for every test that only reads it, in a root of its own."""
    root = dev_rack._short_root("speed-test-")
    yield root, fixture.build_repository(root, SMALL)
    shutil.rmtree(root, ignore_errors=True)


def plain_repository(path: Path) -> Path:
    path.mkdir(parents=True)
    env = {name: value for name, value in os.environ.items() if name not in dev_rack.GIT_LOCATION_VARS}
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    for argv in (["init", "-q", "-b", "main"], ["add", "-A"], [*who, "commit", "-q", "--allow-empty", "-m", "Start"]):
        subprocess.run(["git", "-C", str(path), *argv], env=env, check=True, capture_output=True)
    return path


# -- the amounts -----------------------------------------------------------------


def test_the_default_is_the_busy_rack():
    spec = Spec()
    assert (spec.rows, spec.trees, spec.plans) == (50, 250, 40)
    wanted = fixture.expected_counts(spec)
    assert wanted["leads"] == wanted["reviews"] == wanted["playbooks"] == 1 and wanted["lead_steps"] > 1


@pytest.mark.parametrize("wrong", [{"rows": 3}, {"rows": 50, "trees": 59}])
def test_too_few_rows_or_trees_are_refused(wrong):
    with pytest.raises(speed.SpeedError, match="a tree for each row"):
        Spec(**wrong)


def test_each_tree_has_a_branch_of_its_own_and_a_worker_has_its_sessions():
    names = fixture.tree_names(Spec())
    assert len(set(names)) == 250
    assert names[:3] == ["speed-lead-s1", "speed-lead-s2", "speed-lead-s3"]


# -- the repository --------------------------------------------------------------


def test_the_repository_holds_the_trees_that_were_asked_for(built):
    root, made = built
    listed = fixture.git_in(root, made.main, "worktree", "list", "--porcelain").count("worktree ")
    assert listed == SMALL.trees + 1 and len(set(made.trees.values())) == SMALL.trees
    assert all(dev_rack.is_inside(tree, root) and (tree / ".git").is_file() for tree in made.trees.values())
    assert sum(dev_rack.is_inside(tree, made.main) for tree in made.trees.values()) == SMALL.nested_trees
    states = [fixture.git_in(root, tree, "status", "--porcelain") for tree in made.trees.values()]
    assert sum(map(bool, states)) == SMALL.dirty_trees
    assert {line[:2] for state in states for line in state.splitlines()} == {" M", "??", "M ", " D"}
    ahead = [fixture.git_in(root, tree, "log", "-1", "--format=%s") for tree in made.trees.values()]
    assert sum(said.startswith("Work on") for said in ahead) == SMALL.ahead_trees
    assert any("/" in name for name in fixture.git_in(root, made.main, "ls-files").splitlines())
    assert fixture.git_in(root, made.main, "status", "--porcelain") == ""


def contents(root: Path, made: fixture.Repository) -> tuple[str, dict[str, dict[str, bytes]]]:
    """Every branch's commit, and the bytes of each tree's files."""
    heads = fixture.git_in(root, made.main, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")
    files = {
        branch: {
            str(path.relative_to(tree)): path.read_bytes() for path in tree.rglob("*") if path.is_file() and path.name != ".git"
        }
        for branch, tree in made.trees.items()
    }
    return heads, files


def test_two_builds_are_the_same_bytes_wherever_they_are(built):
    root, made = built
    other = dev_rack._short_root("speed-test-")
    try:
        assert contents(other, fixture.build_repository(other, SMALL)) == contents(root, made)
    finally:
        shutil.rmtree(other)


def test_its_origin_reads_as_githubs_and_only_the_directory_beside_it_is_reached(built):
    root, made = built
    assert fixture.git_in(root, made.main, "remote", "get-url", "origin").strip() == fixture.ORIGIN_URL
    assert "refs/heads/main" in fixture.git_in(root, made.main, "ls-remote", str(root / "origin.git"))
    for address in ("https://127.0.0.1:9/x.git", "http://127.0.0.1:9/x.git", "git://127.0.0.1:9/x.git"):
        with pytest.raises(speed.SpeedError, match="not allowed"):
            fixture.git_in(root, made.main, "ls-remote", address)
    # The address goes to the double's `ssh`, which is not there until a rack starts: never to the machine's own.
    with pytest.raises(speed.SpeedError, match="review-double"):
        fixture.git_in(root, made.main, "ls-remote", "origin")


def test_git_is_never_run_in_the_source_checkout_or_outside_the_root(built, tmp_path):
    root, _made = built
    for place in (fixture.ROOT, fixture.ROOT / "scripts", root.parent, tmp_path):
        with pytest.raises(speed.SpeedError, match="outside the rack's root"):
            fixture.git_in(root, place, "status")


def test_a_directory_under_the_root_that_belongs_to_a_repository_elsewhere_is_refused(built, tmp_path):
    root, _made = built
    elsewhere = plain_repository(tmp_path / "elsewhere")
    lost = root / "lost"
    lost.mkdir()
    with pytest.raises(speed.SpeedError, match="belongs to no repository"):
        fixture.git_in(root, lost, "status")
    (lost / ".git").write_text(f"gitdir: {elsewhere / '.git'}\n")
    with pytest.raises(speed.SpeedError, match="belongs to no repository"):
        fixture.git_in(root, lost, "commit", "--allow-empty", "-m", "no")
    (root / "link").symlink_to(elsewhere)
    with pytest.raises(speed.SpeedError, match="outside the rack's root"):
        fixture.git_in(root, root / "link", "status")
    shutil.rmtree(lost)


def test_git_and_the_rack_get_no_login_no_token_and_no_agent(monkeypatch, tmp_path):
    for name in (
        "GH_TOKEN",
        "SSH_AUTH_SOCK",
        "ANTHROPIC_API_KEY",
        "GIT_DIR",
        "GIT_SSH_COMMAND",
        "XDG_CONFIG_HOME",
        "HTTPS_PROXY",
    ):
        monkeypatch.setenv(name, "the-operators")
    env = fixture.git_env(tmp_path)
    assert "the-operators" not in env.values()
    assert dev_rack.is_inside(Path(env["HOME"]), tmp_path) and env["GIT_CONFIG_GLOBAL"] == os.devnull
    seal = fixture.seal_for(tmp_path, fixture.Product("/venv/python", tmp_path / "page", "c", "d", {}, tmp_path / "older"))
    assert seal.plugins_dir == tmp_path / "older" / "plugins"
    assert seal.isolated and seal.start_dir == tmp_path / fixture.REPO
    assert [profile["id"] for profile in seal.profiles] == ["shell", fixture.AGENT_PROFILE]
    assert dev_rack.is_inside(Path(seal.profiles[1]["config_dir"]), tmp_path)


# -- what is pushed ----------------------------------------------------------------


def test_the_plans_are_of_an_ordinary_size_and_each_step_follows_one_that_is_there():
    plans = [fixture.make_plan(n, Spec(), MARK) for n in range(3)]
    assert plans == [fixture.make_plan(n, Spec(), MARK) for n in range(3)]
    for plan in plans:
        assert 30_000 < len(json.dumps(plan)) < 120_000
        seen: set[str] = set()
        for step in plan["steps"]:
            assert set(step["after"]) <= seen
            seen.add(step["id"])
        assert len(seen) == Spec().plan_steps
    assert {step["state"] for step in plans[0]["steps"]} == {"todo"}  # the LEAD's plan has everything to do


def test_a_run_of_the_playbook_waits_for_the_operator_so_it_starts_no_session():
    first, *rest = fixture.make_playbook([Path("/a"), Path("/b")], Spec(), MARK)["steps"]
    assert first["kind"] == "you" and first["after"] == []
    reached = {first["id"]}
    for step in rest:
        assert step["after"] and set(step["after"]) <= reached
        reached.add(step["id"])


def test_a_fixture_is_named_by_its_seed_its_amounts_and_its_commit():
    said = {
        fixture.fixture_digest(SMALL, 1, "a"),
        fixture.fixture_digest(SMALL, 2, "a"),
        fixture.fixture_digest(SMALL, 1, "b"),
        fixture.fixture_digest(Spec(), 1, "a"),
    }
    assert len(said) == 4 and fixture.fixture_digest(SMALL, 1, "a") in said


# -- the product -------------------------------------------------------------------


def fake_bridge(root: Path, package: Path) -> str:
    """A virtualenv under `root` whose Python says that it runs `package`."""
    programs = root / "bridge" / ".venv" / "bin"
    programs.mkdir(parents=True)
    said = json.dumps([str(programs / "python"), str(package / "__init__.py")])
    for name in ("python", "tldrack"):
        (programs / name).write_text(f"#!/bin/sh\necho '{said}'\n")
        (programs / name).chmod(0o755)
    return str(programs / "tldrack")


def test_with_no_cli_named_and_no_virtualenv_it_refuses_and_never_takes_the_installed_one(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda *a, **k: pytest.fail("looked on PATH"))
    with pytest.raises(speed.SpeedError, match="never falls back to the installed CLI"):
        fixture.resolve_python(None, tmp_path)


def test_it_takes_this_checkouts_cli_and_refuses_another_checkouts(tmp_path):
    here, there = tmp_path / "here", tmp_path / "there"
    own = fake_bridge(here, here / "bridge" / "tldrack")
    other = fake_bridge(there, there / "bridge" / "tldrack")
    assert fixture.resolve_python([own], here) == fixture.resolve_python(None, here) == str(Path(own).with_name("python"))
    with pytest.raises(speed.SpeedError, match="another checkout's bridge"):
        fixture.resolve_python([other], here)


def test_a_cli_that_is_not_there_or_runs_nothing_is_refused(tmp_path):
    with pytest.raises(speed.SpeedError, match="there is no"):
        fixture.resolve_python([str(tmp_path / "tldrack")], tmp_path)
    broken = Path(fake_bridge(tmp_path, tmp_path))
    broken.with_name("python").write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(speed.SpeedError, match="does not run a tldrack"):
        fixture.resolve_python([str(broken)], tmp_path)


@pytest.mark.parametrize(
    "named", [["tldrack"], ["uvx", "tldrack"], ["python3", "-m", "tldrack"], ["uv", "tool", "tldrack"], ["true"], []]
)
def test_a_command_whose_checkout_cannot_be_told_is_refused(named):
    with pytest.raises(speed.SpeedError, match="--tldrack"):
        fixture.python_line(named)


def test_the_python_behind_a_command_line():
    run = ["uv", "run", "--project", "/x/bridge", "tldrack"]
    assert fixture.python_line(run) == [*run[:-1], "python"]
    assert fixture.python_line(["/x/bridge/.venv/bin/tldrack"]) == ["/x/bridge/.venv/bin/python"]


def test_the_product_is_what_the_folders_hold_now_and_nothing_else(tmp_path):
    for folder in fixture.PRODUCT_PATHS:
        (tmp_path / "x" / folder).mkdir(parents=True)
        (tmp_path / "x" / folder / "a.py").write_text("1\n")
    source = tmp_path / "source"
    (tmp_path / "x").rename(source)
    subprocess.run(["git", "init", "-q", "-b", "main", str(source)], check=True)
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(source), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(source), *who, "commit", "-q", "-m", "Start"], check=True)
    commit, clean = fixture.product_digest(source)
    (source / "notes.md").write_text("not the product")
    assert fixture.product_digest(source) == (commit, clean)
    (source / "ui" / "a.py").write_text("2\n")
    edited = fixture.product_digest(source)[1]
    (source / "ui" / "new.py").write_text("3\n")
    assert len({clean, edited, fixture.product_digest(source)[1]}) == 3


def test_the_rack_runs_this_checkouts_double_with_the_page_that_was_built(tmp_path):
    made = fixture.Product("/venv/python", tmp_path / "page", "c", "d", {})
    assert made.argv("up") == ["env", f"TLDRACK_UI_DIST={tmp_path / 'page'}", "/venv/python", str(fixture.REVIEW_DOUBLE), "up"]


def test_a_bridge_that_serves_another_page_is_refused(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    client = SimpleNamespace(origin="http://127.0.0.1:9")
    with pytest.raises(speed.SpeedError, match="no scripts"):
        fixture.check_page(client, tmp_path)
    (tmp_path / "assets" / "main.js").write_bytes(b"ours")
    monkeypatch.setattr(fixture.urllib.request, "urlopen", lambda *a, **k: Answer(b"another's"))
    with pytest.raises(speed.SpeedError, match="another page"):
        fixture.check_page(client, tmp_path)
    monkeypatch.setattr(fixture.urllib.request, "urlopen", lambda *a, **k: Answer(b"ours"))
    fixture.check_page(client, tmp_path)


class Answer:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> Answer:
        return self

    def __exit__(self, *_exc: object) -> None:
        pass


def test_a_bridge_not_started_through_the_doubles_is_refused(tmp_path, monkeypatch):
    rack = SimpleNamespace(status_port=9, root=str(tmp_path))
    monkeypatch.setattr(dev_rack, "_listener_pid", lambda port: 5)
    monkeypatch.setattr(dev_rack, "_command_of", lambda pid: "python tldrack")
    with pytest.raises(speed.SpeedError, match="not started through this checkout's doubles"):
        fixture.check_doubles(rack)
    monkeypatch.setattr(dev_rack, "_command_of", lambda pid: f"python {fixture.REVIEW_DOUBLE}")
    with pytest.raises(speed.SpeedError, match="no double of claude, codex, gh, ssh, tldrack"):
        fixture.check_doubles(rack)
    programs = tmp_path / "review-double" / "bin"
    programs.mkdir(parents=True)
    for name in ("claude", "codex", "gh", "ssh", "tldrack"):
        (programs / name).write_text("#!/bin/sh\n")
        (programs / name).chmod(0o755)
    fixture.check_doubles(rack)


# -- the counts ----------------------------------------------------------------------


def test_the_counts_are_the_routes_own_and_a_row_at_rest_is_not_counted(tmp_path):
    main = tmp_path / "main"
    rows = [
        {"session": "a", "state": "busy"},
        {"session": "b", "state": "waiting"},
        {"session": "gone", "state": "busy", "live": False},
    ]
    answers = {
        "/snapshot": {"sessions": rows},
        "/plugin/worktree/state": {"worktree_trees": [{"path": str(main)}, {"path": str(main / "x")}, {"path": str(main / "x")}]},
        "/lead/state": {"runs": [{"state": "open", "steps": [1, 2]}, {"state": "ended", "steps": [1]}]},
        "/plans": {"plans": [{}, {}]},
        "/reviews": {"reviews": [{"state": "complete"}, {"state": "running"}]},
        "/playbooks": {"playbooks": [{}]},
    }
    client = fixture.Client(SimpleNamespace(root=str(tmp_path), status_port=9, url="http://127.0.0.1:9/"))
    client.need = lambda path, *_: answers[path]
    assert fixture.count_rack(client, main) == {
        "rows": 1,
        "live_sessions": 2,
        "trees": 1,
        "plans": 2,
        "leads": 1,
        "lead_steps": 2,
        "reviews": 1,
        "playbooks": 1,
    }


def test_the_traffic_keeps_every_time_and_says_what_was_refused():
    said = iter([200, 500, *[200] * 1000])
    agent = SimpleNamespace(cwd=Path("/x"), hook=lambda event, payload: next(said))
    with fixture.Bursts(SimpleNamespace(agents={"a": agent}), every=0.01, rows=1) as traffic:
        time.sleep(0.1)
    assert traffic.refused == ["PostToolUse: 500"]
    sent = len(traffic.latencies_ms)
    assert sent >= 4 and sent % 2 == 0
    time.sleep(0.05)
    assert len(traffic.latencies_ms) == sent  # and it stopped


# -- a foreign write -------------------------------------------------------------------


@pytest.fixture
def watched(tmp_path, monkeypatch):
    """A home, a checkout and a rack's root that are all this test's, with a watch over them."""
    home, root = tmp_path / "home", tmp_path / "root"
    for folder in (home / ".local/state/tldrack", home / ".config/tldrack", home / ".claude/projects", root):
        folder.mkdir(parents=True)
    for name in ("TLDRACK_CONFIG_DIR", "TLDRACK_STATE_DIR", "TLDRACK_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    sessions = ["the-operators"]
    monkeypatch.setattr(dev_rack, "default_server_sessions", lambda: list(sessions))
    checkout = plain_repository(tmp_path / "checkout")
    watch = fixture.Watch(root, MARK, SMALL, home=home, checkout=checkout)
    return SimpleNamespace(home=home, root=root, checkout=checkout, sessions=sessions, watch=watch)


def test_what_the_operators_own_rack_writes_meanwhile_is_not_foreign(watched):
    (watched.home / ".local/state/tldrack/activity.jsonl").write_text("a row of the operator's own\n")
    (watched.root / "anything").write_text(MARK)
    watched.sessions.append("another-of-theirs")
    assert watched.watch.foreign() == [] and watched.watch.unread == 0


@pytest.mark.parametrize("held", ["mark", "root"])
def test_a_file_of_the_operators_rack_that_names_the_fixture_is_foreign(watched, held):
    said = MARK if held == "mark" else str(watched.root.resolve())
    (watched.home / ".local/state/tldrack/plans").mkdir()
    (watched.home / ".local/state/tldrack/plans/one.json").write_text(json.dumps({"summary": f"x {said} y"}))
    assert watched.watch.foreign() == ["a file of the operator's rack"]


def test_a_file_too_large_to_search_is_counted_and_never_passed_over(watched, monkeypatch):
    monkeypatch.setattr(fixture, "SCAN_MAX_BYTES", 10)
    (watched.home / ".local/state/tldrack/large.db").write_text(MARK)
    assert watched.watch.foreign() == [] and watched.watch.unread == 1


def test_what_is_named_for_the_fixture_in_the_operators_home_is_foreign(watched):
    (watched.home / "worktrees" / fixture.REPO).mkdir(parents=True)
    slug = "".join(letter if letter.isalnum() else "-" for letter in str(watched.root.resolve()))
    (watched.home / ".claude/projects" / f"{slug}-busy-rack").mkdir()
    assert watched.watch.foreign() == ["a directory in the operator's home named for the fixture"] * 2


def test_a_session_on_the_default_server_is_foreign(watched):
    watched.sessions.append("speed-lead")
    assert watched.watch.foreign() == ["a session on the default tmux server"]


def test_a_change_of_the_source_checkout_is_foreign(watched):
    git = ["git", "-C", str(watched.checkout)]
    subprocess.run([*git, "branch", "speed-lead-s1"], check=True)
    subprocess.run([*git, "branch", "the-operators-own"], check=True)
    assert watched.watch.foreign() == ["a branch of this repository"]
    subprocess.run([*git, "worktree", "add", "-q", "--detach", str(watched.root / "tree")], check=True, capture_output=True)
    (watched.checkout / "left-over.txt").write_text("x")
    assert watched.watch.foreign() == [
        "the files of this checkout",
        "a branch of this repository",
        "a worktree of this repository",
    ]


@pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof says what a process holds open")
def test_a_file_that_a_process_under_the_rack_holds_open_for_writing_is_found(tmp_path):
    hold = "import sys, time; a = open(sys.argv[1], 'w'); b = open(sys.argv[2]); print('up', flush=True); time.sleep(60)"
    written, read = tmp_path / "written", tmp_path / "read"
    read.write_text("x")
    parent = subprocess.Popen(
        ["sh", "-c", '"$0" -c "$1" "$2" "$3" & wait', sys.executable, hold, str(written), str(read)], stdout=subprocess.PIPE
    )
    found: list[int] = []
    try:
        assert parent.stdout is not None and parent.stdout.readline() == b"up\n"
        found = fixture.descendants([parent.pid])
        held = {path.resolve() for path in fixture.open_for_writing(found)}
        assert written.resolve() in held and read.resolve() not in held
    finally:
        for pid in reversed(found or [parent.pid]):
            os.kill(pid, 9)
        parent.wait()
        parent.stdout.close()
    assert fixture.open_for_writing([]) == []


def test_a_rack_that_mounts_another_checkouts_plugins_is_never_timed(tmp_path):
    older = tmp_path / "older"
    config = tmp_path / fixture.dev_rack.SEALED_DIRS["TLDRACK_CONFIG_DIR"]
    config.mkdir()
    product = fixture.Product("/venv/python", tmp_path / "page", "c", "d", {}, older)

    def mount(*names: Path, exact: bool = True) -> None:
        (config / "plugins.json").write_text(json.dumps({"exact": exact, "plugins": [str(name) for name in names]}))

    mount(older / "plugins" / "worktree")
    fixture.check_plugins(tmp_path, product)
    mount(older / "plugins" / "worktree", fixture.ROOT / "plugins" / "worktree")
    with pytest.raises(fixture.speed.SpeedError, match="not the product's"):
        fixture.check_plugins(tmp_path, product)
    mount(exact=False)
    with pytest.raises(fixture.speed.SpeedError, match="not the product's: any"):
        fixture.check_plugins(tmp_path, product)
