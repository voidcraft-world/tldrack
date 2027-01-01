"""update.py: the checkout against its remote, the staged page build, the run and its routes.

git is real here (a remote, a clone, commits), because what the module must get right is what git
does with a branch, an edit and a fast-forward. npm, uv, the preflight and the restart are fakes.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tldrack import main, paths, update
from tldrack.features import AUTO_UPDATE, UPDATE_CHECK, FeatureSwitches
from tldrack.icons import SessionIconStore
from tldrack.locked_deps import Drift
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.own_python import restart_argv
from tldrack.update import GitState, Updater
from test_freshness import monitor_for, tree, write  # noqa: F401
from test_memory_routes import build_rack
from test_session_routes import Recorder, _with_body
from dev_page import DEV_OPERATOR, DEV_PAGE, DEV_SECRET, DEV_SETTINGS, NOT_THE_OPERATOR, NOT_THE_OPERATOR_IDS

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "t@example.test",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "t@example.test",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def commit(repo: Path, path: str, text: str, message: str) -> None:
    write(repo / path, text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


class Rack:
    """A remote, the operator's checkout of it, and a second clone that plays "a pull request merged"."""

    def __init__(self, tmp: Path) -> None:
        self.origin = tmp / "origin.git"
        git(tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.upstream = tmp / "upstream"
        git(tmp, "clone", "-q", str(self.origin), str(self.upstream))
        for path, text in {
            "ui/package.json": '{"scripts": {"build": "vite build"}}\n',
            "ui/package-lock.json": "{}\n",
            "ui/src/app.ts": "export const page = 1;\n",
            "schemas/index.ts": "export {};\n",
            "bridge/uv.lock": "version = 1\n",
            "bridge/tldrack/code.py": "VALUE = 1\n",
        }.items():
            write(self.upstream / path, text)
        git(self.upstream, "add", "-A")
        git(self.upstream, "commit", "-q", "-m", "first")
        git(self.upstream, "push", "-q", "origin", "main")
        self.root = tmp / "checkout"
        git(tmp, "clone", "-q", str(self.origin), str(self.root))
        git(self.root, "remote", "set-head", "origin", "main")
        # An installed checkout: dependencies in place, and a page somebody built with no stamp.
        write(self.root / "ui" / "node_modules" / ".package-lock.json", "{}\n")
        write(self.root / "ui" / "dist" / "index.html", "<html>old page</html>\n")
        self.calls: list[list[str]] = []
        self.build_exit = 0
        self.stale = False
        self.preflight = ("ok", None)
        self.busy: list[str] = []
        self.can_restart = True
        self.restarts = 0
        #: What the environment lacks of the lock, and what uv does about it.
        self.drift: list[Drift] = []
        self.uv_exit = 0
        self.uv_mends = True
        self.uv: str | None = "uv"
        self.project_venv = True
        self.checked_unchanged = 0
        #: The clock a refused restart is counted on.
        self.mono = 1000.0

    def land(self, path: str, text: str, message: str) -> None:
        """A commit reaches the remote's main branch."""
        commit(self.upstream, path, text, message)
        git(self.upstream, "push", "-q", "origin", "main")

    def run(self, argv: list[str], cwd: Path, timeout: float) -> tuple[int, str]:
        self.calls.append(argv)
        if argv[0] == "npm" and argv[1:3] == ["run", "build"]:
            if self.build_exit:
                return self.build_exit, "error TS2304: cannot find name"
            out = Path(argv[argv.index("--outDir") + 1])
            write(out / "index.html", f"<html>{(cwd / 'src' / 'app.ts').read_text()}</html>\n")
            return 0, "built"
        if argv[0] == "uv":
            if self.uv_exit == 0 and self.uv_mends and argv[1] != "export":
                self.drift = []
            return self.uv_exit, "error: no such package" if self.uv_exit else ""
        if argv[0] == "npm":
            return 0, ""
        done = subprocess.run(argv, cwd=cwd, env=GIT_ENV, capture_output=True, text=True, check=False)
        return done.returncode, done.stdout + done.stderr

    def ran(self, *head: str) -> bool:
        return any(call[: len(head)] == list(head) for call in self.calls)

    def restart(self) -> bool:
        self.restarts += 1
        return self.can_restart

    def check_tree(self, always: bool) -> tuple[bool, str | None, str | None]:
        self.checked_unchanged += always and not self.stale
        return (self.stale, *self.preflight) if self.stale or always else (False, None, None)

    def updater(self, switches: FeatureSwitches, *, bound: bool = True) -> Updater:
        updater = Updater(
            self.root,
            switches=switches,
            find_ui=lambda: self.root / "ui" / "dist" if (self.root / "ui" / "dist" / "index.html").is_file() else None,
            run=self.run,
            which=lambda name: self.uv if name == "uv" else name,
            project_venv=lambda root: self.project_venv,
            drift=lambda root: list(self.drift),
            monotonic=lambda: self.mono,
        )
        if bound:
            updater.bind(
                stale=lambda: self.stale,
                preflight=self.check_tree,
                busy=lambda: list(self.busy),
                restart=self.restart,
            )
        return updater

    def head(self) -> str:
        return git(self.root, "rev-parse", "HEAD")


@pytest.fixture
def rack(tmp_path):
    return Rack(tmp_path)


@pytest.fixture
def switches(tmp_path):
    return FeatureSwitches(tmp_path / "features.json")


# --- reading the checkout -----------------------------------------------------


def test_a_checkout_level_with_its_remote_has_nothing_to_do(rack, switches):
    updater = rack.updater(switches)
    updater.check()
    view = updater.view()
    assert view["supported"] is True and view["reason"] is None
    assert view["branch"] == "main" and view["upstream"] == "origin/main"
    assert view["behind"] == 0 and view["ahead"] == 0 and view["dirty"] == 0 and view["incoming"] == []
    assert view["head"] == view["target"] and view["blocked"] is None
    assert view["available"] is False and view["phase"] == "idle" and view["error"] is None
    assert view["checked_at"] is not None and view["check_error"] is None
    assert view["page"]["source"] == "unknown"  # a build nobody stamped asks for nothing
    assert json.dumps(view)


def test_a_commit_on_the_remote_is_seen_by_the_next_check_not_before(rack, switches):
    updater = rack.updater(switches)
    updater.check()
    rack.land("ui/src/app.ts", "export const page = 2;\n", "A new page")
    assert updater.view()["behind"] == 0  # a view is the last look, never a fetch
    updater.check()
    view = updater.view()
    assert view["behind"] == 1 and view["available"] is True and view["blocked"] is None
    assert view["incoming"] == [{"sha": view["target"], "subject": "A new page"}]
    assert view["head"] != view["target"]


def test_the_first_view_reads_the_checkout_with_no_fetch(rack, switches):
    view = rack.updater(switches).view()
    assert view["branch"] == "main" and view["checked_at"] is None
    assert not rack.ran("git", "fetch")


def test_a_remote_that_cannot_be_reached_is_said_and_the_checkout_is_still_read(rack, switches):
    git(rack.root, "remote", "set-url", "origin", str(rack.root.parent / "gone.git"))
    updater = rack.updater(switches)
    updater.check()
    view = updater.view()
    assert view["check_error"].startswith("could not reach `origin`") and view["branch"] == "main"
    assert view["phase"] == "idle"


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (GitState(branch="main", upstream="origin/main", behind=0, dirty=3), None),
        (GitState(branch="main", upstream="origin/main", behind=2), None),
        (GitState(branch="docs/x", upstream="origin/main", behind=2), "the checkout is on branch `docs/x`, not `main`"),
        (GitState(branch=None, upstream="origin/main", behind=2), "the checkout is on a detached commit, not `main`"),
        (GitState(branch="main", upstream="origin/main", behind=2, dirty=1), "1 uncommitted change in the checkout"),
        (GitState(branch="main", upstream="origin/main", behind=2, dirty=2), "2 uncommitted changes in the checkout"),
        (GitState(branch="main", upstream="origin/main", behind=2, ahead=1), "1 local commit not on `origin/main`"),
        (GitState(branch="main", upstream=None, behind=2), "the checkout has no `origin` remote branch to follow"),
    ],
)
def test_why_a_pull_is_blocked(state, expected):
    assert update.why_blocked(state) == expected


# --- the page -----------------------------------------------------------------


def test_the_page_is_current_only_when_its_stamp_is_the_checkouts_source(rack, switches, tmp_path):
    dist = rack.root / "ui" / "dist"
    trees = update.read_git(rack.root, rack.run).trees
    assert trees is not None and update.page_source(dist, dist, trees) == "unknown"  # no stamp
    update.write_stamp(dist, trees)
    assert update.page_source(dist, dist, trees) == "current"
    assert update.page_source(dist, dist, ("other", trees[1])) == "stale"
    assert update.page_source(None, dist, trees) == "stale"  # no page at all: there is one to build
    assert update.page_source(dist, dist, None) == "unknown"  # source with uncommitted edits
    elsewhere = tmp_path / "served"
    write(elsewhere / "index.html", "x")
    update.write_stamp(elsewhere, ("other", "other"))
    assert update.page_source(elsewhere, dist, trees) == "unknown"  # not this checkout's build


def test_an_edit_under_ui_makes_the_source_unknown(rack):
    assert update.read_git(rack.root, rack.run).trees is not None
    write(rack.root / "ui" / "src" / "app.ts", "export const page = 99;\n")
    state = update.read_git(rack.root, rack.run)
    assert state.trees is None and state.dirty == 1
    write(rack.root / "bridge" / "tldrack" / "code.py", "VALUE = 2\n")
    assert update.read_git(rack.root, rack.run).dirty == 2


def test_the_page_id_follows_the_served_html(tmp_path):
    assert update.page_id(None) is None and update.page_id(tmp_path) is None
    write(tmp_path / "index.html", "one")
    first = update.page_id(tmp_path)
    write(tmp_path / "assets" / "app.js", "ignored: the html names its assets")
    assert update.page_id(tmp_path) == first
    write(tmp_path / "settings.html", "two")
    assert update.page_id(tmp_path) != first and len(first) == 16


def test_an_install_is_due_only_when_the_lockfile_is_newer(tmp_path):
    ui = tmp_path / "ui"
    write(ui / "package-lock.json", "{}")
    assert update.install_due(ui)  # nothing installed
    write(ui / "node_modules" / ".package-lock.json", "{}")
    os.utime(ui / "package-lock.json", (1000, 1000))
    os.utime(ui / "node_modules" / ".package-lock.json", (2000, 2000))
    assert not update.install_due(ui)
    os.utime(ui / "package-lock.json", (3000, 3000))
    assert update.install_due(ui)


def test_a_build_made_by_another_door_can_be_stamped(rack):
    update.stamp_build(rack.root, rack.run)
    dist = rack.root / "ui" / "dist"
    assert update.page_source(dist, dist, update.read_git(rack.root, rack.run).trees) == "current"


# --- the run ------------------------------------------------------------------


def test_an_update_pulls_and_rebuilds_the_page_and_leaves_python_alone(rack, switches):
    updater = rack.updater(switches)
    rack.land("ui/src/app.ts", "export const page = 2;\n", "A new page")
    updater.apply()
    view = updater.view()
    assert view["behind"] == 0 and view["head"] == view["target"] and view["error"] is None
    assert rack.head() == git(rack.upstream, "rev-parse", "HEAD")
    dist = rack.root / "ui" / "dist"
    assert "page = 2" in (dist / "index.html").read_text()
    assert view["page"]["source"] == "current" and view["available"] is False and view["phase"] == "idle"
    assert not rack.ran("npm", "ci") and not rack.ran("uv") and rack.restarts == 0
    assert not (rack.root / "ui" / "node_modules" / ".cache" / "tldrack-build").exists()
    assert git(rack.root, "status", "--porcelain", "--untracked-files=no") == ""  # the stamp changes no tracked file


def test_a_pull_that_leaves_the_page_source_alone_does_not_rebuild(rack, switches):
    updater = rack.updater(switches)
    rack.land("README.md", "words\n", "Docs only")
    updater.apply()
    assert updater.view()["behind"] == 0 and not rack.ran("npm")


def test_new_python_is_checked_and_then_the_bridge_restarts(rack, switches):
    updater = rack.updater(switches)
    rack.land("bridge/tldrack/code.py", "VALUE = 2\n", "New code")
    rack.stale = True
    updater.apply()
    assert rack.restarts == 1
    view = updater.view()
    assert view["phase"] == "restarting" and view["error"] is None and view["waiting"] is None
    assert updater.busy_reasons() == []  # the restart itself is not something to wait for


def test_the_restarted_bridge_knows_when_the_remote_was_last_asked(rack, switches, monkeypatch):
    monkeypatch.delenv(update.CHECKED_ENV, raising=False)
    updater = rack.updater(switches)
    rack.land("bridge/tldrack/code.py", "VALUE = 2\n", "New code")
    rack.stale = True
    updater.apply()
    checked_at = updater.view()["checked_at"]
    assert os.environ[update.CHECKED_ENV] == repr(checked_at)  # exec carries the environment across
    after = rack.updater(switches)  # the process the restart becomes
    assert after.view()["checked_at"] == checked_at
    assert update.CHECKED_ENV not in os.environ  # read once: no child process inherits it
    # A restart that did not happen hands nothing on, and a value nobody could have written is ignored.
    rack.can_restart = False
    updater = rack.updater(switches)
    updater.apply()
    assert update.CHECKED_ENV not in os.environ
    for bad in ("soon", "-5", "99999999999"):
        assert update.inherited_check_time({update.CHECKED_ENV: bad}) is None


def test_code_that_does_not_start_is_never_restarted_into(rack, switches):
    switches.save({"set": {AUTO_UPDATE: True}})
    updater = rack.updater(switches)
    rack.land("bridge/tldrack/code.py", "VALUE = 2\n", "New code")
    rack.stale, rack.preflight = True, ("failed", "import tldrack.main: SyntaxError")
    updater.apply()
    view = updater.view()
    assert rack.restarts == 0 and view["phase"] == "idle"
    assert view["error"] == "the new code does not start, so the bridge was not restarted: import tldrack.main: SyntaxError"
    assert view["available"] is True  # the code on disk is still not the code running
    # The timer leaves a failure alone until something moves.
    assert updater.auto_due() is False
    rack.land("bridge/tldrack/code.py", "VALUE = 3\n", "The fix")
    rack.preflight = ("ok", None)
    updater.check()
    assert updater.auto_due() is True
    updater.apply()
    assert rack.restarts == 1 and updater.view()["error"] is None


def test_a_busy_plugin_holds_the_restart(rack, switches):
    updater = rack.updater(switches)
    rack.land("bridge/tldrack/code.py", "VALUE = 2\n", "New code")
    rack.stale, rack.busy = True, ["creating worktree feat-x", "updating: checking that the code on disk starts"]
    updater.apply()
    view = updater.view()
    assert rack.restarts == 0 and view["phase"] == "idle" and view["error"] is None
    assert view["waiting"] == "the restart waits for: creating worktree feat-x"  # its own entry is not a reason
    rack.busy = []
    updater.apply()
    assert rack.restarts == 1 and updater.view()["waiting"] is None


def test_a_bridge_that_cannot_restart_itself_says_how(rack, switches):
    switches.save({"set": {AUTO_UPDATE: True}})
    updater = rack.updater(switches)
    rack.land("bridge/tldrack/code.py", "VALUE = 2\n", "New code")
    rack.stale, rack.can_restart = True, False
    updater.apply()
    view = updater.view()
    assert view["waiting"] == update.RESTART_BY_HAND and view["phase"] == "idle"
    assert updater.auto_due() is False  # the timer cannot do it either, so it does not keep trying


OLD_CORE = Drift("the-core", "1.0.0", "2.0.0")
NEW_CORE = Drift("the-core", "3.0.0", "2.0.0")


@pytest.mark.parametrize("project_venv", [True, False])
def test_changed_dependencies_are_installed_where_the_bridge_runs_before_the_check(rack, switches, project_venv):
    """`uv sync` writes bridge/.venv alone, and the Quickstart's bridge does not run there."""
    updater = rack.updater(switches)
    rack.land("bridge/uv.lock", "version = 2\n", "A new dependency")
    rack.stale, rack.drift, rack.project_venv = True, [OLD_CORE], project_venv
    updater.apply()
    uv = [call for call in rack.calls if call[0] == "uv"]
    bridge = str(rack.root / "bridge")
    if project_venv:
        assert uv == [["uv", "sync", "--locked", "--project", bridge]]
    else:
        export, install = uv
        assert export[:5] == ["uv", "export", "--locked", "--project", bridge] and "--no-emit-project" in export
        assert install[:5] == ["uv", "pip", "install", "--python", sys.executable] and "--require-hashes" in install
        assert install[-1] == export[-1] and not Path(export[-1]).exists(), "the export goes when the run does"
    assert rack.restarts == 1


def test_new_packages_under_an_unchanged_tree_are_checked_and_restarted_into(rack, switches):
    updater = rack.updater(switches)
    rack.land("bridge/uv.lock", "version = 2\n", "A new dependency")
    rack.drift = [OLD_CORE]
    updater.apply()
    assert rack.ran("uv", "sync") and rack.checked_unchanged == 1 and rack.restarts == 1
    rack.drift, rack.preflight = [OLD_CORE], ("failed", "ImportError: the-core")
    after = rack.updater(switches)
    after.apply()
    assert "does not start" in after.view()["error"] and rack.restarts == 1
    for press in (after.restart, after.apply):  # nothing is due any more, and what is installed still does not start
        press()
        assert "does not start" in after.view()["error"] and rack.restarts == 1
    rack.preflight = ("ok", None)
    after.apply()
    assert rack.restarts == 2


def test_a_restart_a_plugin_held_after_an_install_is_made_when_it_is_idle(rack, switches):
    switches.save({"set": {AUTO_UPDATE: True}})
    updater = rack.updater(switches)
    rack.drift, rack.busy = [OLD_CORE], ["laya: a job"]
    updater.tick()
    view = updater.view()
    assert rack.ran("uv", "sync") and view["waiting"].startswith(update.RESTART_WAITS) and rack.restarts == 0
    assert view["available"] is True and view["code"] == "stale" and view["packages"] == "current"
    rack.busy = []
    updater.tick()
    assert rack.restarts == 1 and len([call for call in rack.calls if call[0] == "uv"]) == 1


def test_packages_installed_by_hand_are_restarted_into_and_ask_for_no_uv(rack, switches):
    updater = rack.updater(switches)
    rack.drift, rack.uv = [OLD_CORE], None
    updater.restart()
    assert "uv was not found" in updater.view()["error"] and updater.view()["packages"] == "stale"
    rack.drift = []
    updater.restart()
    assert updater.view()["error"] is None and rack.restarts == 1 and rack.checked_unchanged == 1


def test_a_moved_lock_is_remembered_through_a_page_build_that_failed(rack, switches):
    updater = rack.updater(switches)
    rack.land("bridge/uv.lock", "version = 2\n", "Back to the release before it")
    rack.land("ui/src/app.ts", "export const page = 2;\n", "And a new page")
    rack.stale, rack.drift, rack.build_exit = True, [NEW_CORE], 2
    updater.apply()
    assert "the page build failed" in updater.view()["error"] and not rack.ran("uv")
    rack.build_exit = 0
    updater.apply()
    assert rack.ran("uv", "sync") and rack.restarts == 1


def test_an_install_that_failed_is_due_again_at_the_next_press_and_never_restarts_without_it(rack, switches):
    updater = rack.updater(switches)
    rack.land("bridge/uv.lock", "version = 2\n", "A new dependency")
    rack.stale, rack.drift, rack.uv_exit = True, [OLD_CORE], 2
    updater.apply()
    view = updater.view()
    assert "`uv sync` failed" in view["error"] and "no such package" in view["error"]
    assert rack.restarts == 0 and view["available"] is True
    updater.restart()
    assert "`uv sync` failed" in updater.view()["error"] and rack.restarts == 0, "a pressed restart starts on them too"
    rack.uv_exit = 0
    updater.apply()  # nothing is pulled this time
    assert updater.view()["error"] is None and rack.restarts == 1


def test_a_missing_uv_is_said_and_nothing_restarts(rack, switches):
    updater = rack.updater(switches)
    rack.land("bridge/uv.lock", "version = 2\n", "A new dependency")
    rack.stale, rack.drift, rack.uv = True, [OLD_CORE], None
    updater.apply()
    view = updater.view()
    assert "uv was not found" in view["error"] and "the-core 1.0.0 (the lock has 2.0.0)" in view["error"]
    assert rack.restarts == 0 and view["phase"] == "idle"


def test_an_install_that_changed_nothing_is_not_called_one(rack, switches):
    updater = rack.updater(switches)
    rack.drift, rack.uv_mends = [OLD_CORE], False
    updater.apply()
    assert "still does not have what its lock pins" in updater.view()["error"] and rack.restarts == 0


def test_a_later_version_than_the_lock_waits_for_a_pull_that_moves_it(rack, switches):
    """What a fresh install resolves (locked_deps.py): no dot, no install, no restart, until the lock itself moves."""
    updater = rack.updater(switches)
    rack.drift = [NEW_CORE]
    assert updater.view()["available"] is False
    updater.apply()
    updater.restart()
    assert not rack.ran("uv") and rack.restarts == 1, "the press alone"
    after = rack.updater(switches)
    rack.land("bridge/uv.lock", "version = 2\n", "Back to the release before it")
    rack.uv_exit = 2
    after.apply()
    assert rack.ran("uv", "sync") and after.view()["available"] is True and rack.restarts == 1
    rack.uv_exit = 0
    after.apply()
    assert rack.drift == [] and rack.restarts == 2


def test_a_changed_lockfile_reinstalls_the_page_dependencies(rack, switches):
    updater = rack.updater(switches)
    os.utime(rack.root / "ui" / "node_modules" / ".package-lock.json", (1000, 1000))
    rack.land("ui/package-lock.json", '{"v": 2}\n', "A new page dependency")
    updater.apply()
    assert rack.ran("npm", "ci") and rack.ran("npm", "run", "build")


def test_a_failed_build_leaves_the_served_page_alone(rack, switches):
    updater = rack.updater(switches)
    rack.land("ui/src/app.ts", "export const page = 2;\n", "A new page")
    rack.build_exit = 2
    updater.apply()
    view = updater.view()
    assert "the page build failed, so the old page is still served" in view["error"] and "TS2304" in view["error"]
    assert (rack.root / "ui" / "dist" / "index.html").read_text() == "<html>old page</html>\n"
    assert view["behind"] == 0 and view["phase"] == "idle"  # the pull landed; the page is what is owed
    assert not (rack.root / "ui" / "node_modules" / ".cache" / "tldrack-build").exists()


@pytest.mark.parametrize("how", ["branch", "edit", "local commit"])
def test_a_checkout_in_use_is_never_pulled_over(rack, switches, how):
    if how == "branch":
        git(rack.root, "switch", "-q", "-c", "docs/x")
    elif how == "edit":
        write(rack.root / "bridge" / "tldrack" / "code.py", "VALUE = 'mine'\n")
    else:
        commit(rack.root, "notes.md", "mine\n", "A local commit")
    before = rack.head()
    updater = rack.updater(switches)
    rack.land("ui/src/app.ts", "export const page = 2;\n", "A new page")
    updater.apply()
    view = updater.view()
    assert rack.head() == before and view["behind"] == 1 and view["blocked"] and view["available"] is False
    assert not rack.ran("git", "merge") and not rack.ran("npm") and view["error"] is None
    if how == "edit":
        assert (rack.root / "bridge" / "tldrack" / "code.py").read_text() == "VALUE = 'mine'\n"


def test_a_second_request_joins_the_run_in_flight(rack, switches):
    updater = rack.updater(switches)
    assert updater._begin(update.BUILDING)
    status, view = updater.request("apply")
    assert status == 202 and view["phase"] == "building" and not rack.ran("git", "fetch")
    assert updater.busy_reasons() == ["updating: building the page"]


def test_a_request_takes_three_words_and_nothing_else(rack, switches):
    updater = rack.updater(switches)
    for action in ("pull", None, ["apply"], "origin/evil", "restart now", ["restart"], {"restart": True}, "RESTART"):
        status, body = updater.request(action)
        assert status == 400 and "action" in body["error"]
    assert rack.calls == [] and rack.restarts == 0


def test_an_install_with_no_checkout_cannot_update_and_says_so(switches):
    updater = Updater(None, switches=switches)
    view = updater.view()
    assert view["supported"] is False and "not running from a git checkout" in view["reason"]
    assert view["available"] is False and view["page"]["source"] == "unknown" and json.dumps(view)
    assert updater.request("apply")[0] == 409
    updater.tick()  # and the timer is a no-op


def test_this_checkout_is_found_from_the_package():
    root = update.checkout_root()
    assert root is None or (root / "bridge" / "tldrack" / "update.py").is_file()


# --- the timer ----------------------------------------------------------------


def test_a_rack_nobody_configured_asks_the_remote_nothing(rack, switches):
    updater = rack.updater(switches)
    rack.land("ui/src/app.ts", "export const page = 2;\n", "A new page")
    updater.tick()
    assert rack.calls == []  # no fetch, no git at all: the timer is off until a switch says otherwise
    view = updater.view()
    assert view["checks"] is False and view["auto"] is False and not rack.ran("git", "fetch")
    updater.apply()  # a press still works
    assert updater.view()["behind"] == 0


def test_the_update_check_only_looks(rack, switches):
    switches.save({"set": {UPDATE_CHECK: True}})
    updater = rack.updater(switches)
    rack.land("ui/src/app.ts", "export const page = 2;\n", "A new page")
    before = rack.head()
    updater.tick()
    view = updater.view()
    assert view["behind"] == 1 and view["checks"] is True and view["auto"] is False and rack.head() == before


def test_auto_update_brings_its_own_check(rack, switches):
    switches.save({"set": {AUTO_UPDATE: True}})  # one switch, not two
    updater = rack.updater(switches)
    rack.land("ui/src/app.ts", "export const page = 2;\n", "A new page")
    before = rack.head()
    updater.tick()
    view = updater.view()
    assert view["behind"] == 0 and view["checks"] is True and view["auto"] is True and rack.head() != before


def test_auto_never_acts_on_a_checkout_with_an_edit_in_it(rack, switches):
    switches.save({"set": {AUTO_UPDATE: True}})
    updater = rack.updater(switches)
    write(rack.root / "bridge" / "tldrack" / "code.py", "VALUE = 'mid-edit'\n")
    rack.stale = True  # the code on disk differs from the code running, and it starts
    updater.tick()
    assert rack.restarts == 0 and updater.view()["available"] is True
    updater.apply()  # the operator's own press is their call
    assert rack.restarts == 1


def test_auto_brings_a_hand_pulled_checkout_the_rest_of_the_way(rack, switches):
    switches.save({"set": {AUTO_UPDATE: True}})
    update.stamp_build(rack.root, rack.run)
    updater = rack.updater(switches)
    rack.land("ui/src/app.ts", "export const page = 2;\n", "A new page")
    git(rack.root, "pull", "-q", "--ff-only")  # the operator pulls, and stops there
    updater.tick()
    assert updater.view()["page"]["source"] == "current"
    assert "page = 2" in (rack.root / "ui" / "dist" / "index.html").read_text()


# --- the code watch's half ----------------------------------------------------


def test_the_code_watch_answers_an_update_even_while_switched_off(tree):  # noqa: F811
    ran: list[int] = []

    def preflight(spec, py_files):
        ran.append(len(py_files))
        return "ok", None

    monitor = monitor_for(tree, preflight=preflight, enabled=lambda: False)
    assert monitor.is_stale() is None and monitor.preflight_now() == (False, None, None) and ran == []
    write(tree["pkg"] / "main.py", "VALUE = 2\n")
    assert monitor.preflight_now() == (True, "ok", None) and len(ran) == 1


def test_the_code_watch_says_stale_without_a_busy_round(tree):  # noqa: F811
    monitor = monitor_for(tree)
    assert monitor.is_stale() is False
    write(tree["pkg"] / "main.py", "VALUE = 2\n")
    monitor.check()
    assert monitor.is_stale() is True and monitor.busy_now() == []


# --- the restart --------------------------------------------------------------


def test_only_a_bridge_that_owns_its_ttyd_restarts_in_place():
    full = ShutdownControl("full")
    assert full.trigger_restart() is True and full.restart and full.requested and full.event.is_set()
    beside = ShutdownControl("status-only")
    assert beside.trigger_restart() is False and not beside.restart and not beside.requested


def test_restart_in_place_re_executes_this_command_line_and_only_when_asked(monkeypatch):
    calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(main.os, "execv", lambda path, argv: calls.append((path, argv)))
    control = ShutdownControl("full")
    main.restart_in_place(control)
    assert calls == []  # an ordinary exit stays an exit
    control.trigger_restart()
    main.restart_in_place(control)
    assert calls == [(sys.executable, restart_argv(sys.executable, sys.orig_argv))]


# --- a restart the operator pressed --------------------------------------------


def test_a_pressed_restart_restarts_code_that_has_not_changed(rack, switches):
    updater = rack.updater(switches)
    assert rack.stale is False
    updater.restart()
    view = updater.view()
    assert rack.restarts == 1 and view["phase"] == "restarting" and view["error"] is None and view["waiting"] is None
    # It is step 3 alone: nothing is asked of the remote, pulled or built.
    assert not rack.ran("git", "fetch") and not rack.ran("git", "merge") and not rack.ran("npm") and not rack.ran("uv")


def test_a_pressed_restart_needs_no_checkout(switches):
    restarts = []
    updater = Updater(None, switches=switches)
    assert updater.supported() is not None and updater.request("apply")[0] == 409
    updater.bind(
        stale=lambda: False, preflight=lambda _always: (False, None, None), busy=list, restart=lambda: restarts.append(1) or True
    )
    updater.restart()
    view = updater.view()
    assert restarts == [1] and view["phase"] == "restarting" and view["supported"] is False and json.dumps(view)


def test_a_pressed_restart_never_goes_into_code_that_does_not_start(rack, switches):
    updater = rack.updater(switches)
    rack.stale, rack.preflight = True, ("failed", "import tldrack.main: SyntaxError")
    updater.restart()
    view = updater.view()
    assert rack.restarts == 0 and view["phase"] == "idle" and view["waiting"] is None
    assert view["error"] == "the code on disk does not start, so the bridge was not restarted: import tldrack.main: SyntaxError"
    # Changed code that does start is restarted into.
    rack.preflight = ("ok", None)
    updater.restart()
    assert rack.restarts == 1 and updater.view()["error"] is None


def test_a_busy_plugin_holds_a_pressed_restart_and_the_timer_does_not_retry_it(rack, switches):
    switches.save({"set": {AUTO_UPDATE: True}})
    updater = rack.updater(switches)
    rack.busy = ["creating worktree feat-x", "updating: checking that the code on disk starts"]
    updater.restart()
    view = updater.view()
    assert rack.restarts == 0 and view["phase"] == "idle" and view["error"] is None
    assert view["waiting"] == "the bridge was not restarted, because it is busy: creating worktree feat-x"
    # The timer's fast retry is keyed on `RESTART_WAITS`: a pressed restart must not look like one.
    assert not view["waiting"].startswith(update.RESTART_WAITS)
    assert not update.RESTART_HELD.startswith(update.RESTART_WAITS) and not update.RESTART_NOT_IN_PLACE.startswith(
        update.RESTART_WAITS
    )
    # And the timer's memory is as it was: a press is not something the timer began.
    assert updater._settled_at is None and updater.auto_due() is False
    assert not rack.ran("git", "fetch") and not rack.ran("git", "merge")
    rack.busy = []
    updater.restart()
    assert rack.restarts == 1 and updater.view()["waiting"] is None


def test_a_pressed_restarts_hold_is_dropped_once_nothing_is_busy(rack, switches):
    # Nothing retries a pressed restart, so its hold must not outlive the reason for it.
    updater = rack.updater(switches)
    rack.busy = ["creating worktree feat-x"]
    updater.restart()
    assert updater.view()["waiting"].startswith(update.RESTART_HELD) and updater.view()["last_run"] == "restart"
    rack.busy = []
    view = updater.view()
    assert view["waiting"] is None and view["error"] is None and view["last_run"] == "restart" and rack.restarts == 0
    # An UPDATE's hold is the timer's to retry, and stands until it does. With auto-update off nobody does.
    switches.save({"set": {AUTO_UPDATE: True}})
    rack.land("bridge/tldrack/code.py", "VALUE = 2\n", "New code")
    rack.stale, rack.busy = True, ["creating worktree feat-y"]
    updater.apply()
    rack.busy = []
    view = updater.view()
    assert view["waiting"].startswith(update.RESTART_WAITS) and view["last_run"] == "update"
    switches.save({"set": {AUTO_UPDATE: False}})
    view = updater.view()
    assert view["waiting"] is None and view["available"] is True, "the update is still offered"

    def explode() -> list[str]:
        raise RuntimeError("probe died")

    # A busy list that cannot be read keeps the sentence, and the view is still served.
    held = rack.updater(switches)
    rack.stale, rack.busy = False, ["creating worktree feat-z"]
    held.restart()
    held.bind(stale=lambda: False, preflight=lambda _always: (False, None, None), busy=explode, restart=rack.restart)
    assert held.view()["waiting"].startswith(update.RESTART_HELD)


def held_for(rack, updater, *, every: float = 30.0, looks: int = 200) -> float:
    """How long from now `restart_held` says yes, asked as often as an engine does. It never says yes again after a no."""
    began, said = rack.mono, []
    for _ in range(looks):
        said.append(updater.restart_held())
        rack.mono += every
    assert said == sorted(said, reverse=True)
    rack.mono = began + looks * every
    return sum(said) * every


def test_a_refused_restart_is_given_room_while_something_is_busy_and_a_while_after(rack, switches):
    updater = rack.updater(switches)
    rack.busy = ["creating worktree feat-x"]
    assert not updater.restart_held(), "busy, and nobody wants a restart"
    updater.restart()
    rack.mono += 120
    assert updater.restart_held()
    rack.busy = []
    assert held_for(rack, updater, looks=12) == update.ROOM_SECONDS
    rack.busy = ["reviewing pull request #12"]
    assert not updater.restart_held(), "it is over, whatever is busy later"
    updater._begin(update.CHECKING)
    updater._run_steps(lambda: (f"{update.RESTART_WAITS} a review", False), what=update.UPDATE_RUN, settles=True, pressed=False)
    assert not updater.restart_held(), "and the timer does not bring it back"


def test_a_refused_restart_is_given_room_for_so_long_and_no_longer(rack, switches):
    updater = rack.updater(switches)
    rack.busy = ["answer queued for s"]
    updater.restart()
    assert held_for(rack, updater) == update.HOLD_SECONDS
    assert updater.view()["waiting"].startswith(update.RESTART_HELD), "the sentence is true, and stands"
    updater.restart()
    assert held_for(rack, updater) == update.HOLD_SECONDS, "a press begins anew"


def test_the_timers_retries_are_one_hold(rack, switches):
    switches.save({"set": {AUTO_UPDATE: True}})
    updater = rack.updater(switches)
    rack.land("bridge/tldrack/code.py", "VALUE = 2\n", "New code")
    rack.stale, rack.busy = True, ["answer queued for s"]
    said = []
    for _ in range(12):
        updater.tick()
        assert updater.view()["waiting"].startswith(update.RESTART_WAITS)
        said.append(updater.restart_held())
        rack.mono += 100
    assert said == [True] * 9 + [False] * 3
    updater.apply()  # UPDATE, pressed
    assert updater.restart_held()
    rack.mono += update.HOLD_SECONDS
    assert not updater.restart_held()
    rack.mono += update.HOLD_GAP_SECONDS + 1
    updater.tick()
    assert updater.restart_held(), "nobody was refused for so long that this is another"


def test_a_refusal_nobody_looked_at_asks_for_no_room_later(rack, switches):
    updater = rack.updater(switches)
    rack.busy = ["creating worktree feat-x"]
    updater.restart()
    rack.busy = []
    rack.mono += 3600
    assert not updater.restart_held() and updater._waiting is None


def test_a_run_that_ends_in_another_way_ends_the_hold(rack, switches):
    updater = rack.updater(switches)
    rack.busy = ["creating worktree feat-x"]
    updater.restart()
    rack.stale, rack.preflight = True, ("failed", "import tldrack.main: SyntaxError")
    updater.restart()
    assert updater.view()["error"] is not None and not updater.restart_held(), "no restart is coming"
    rack.preflight, rack.busy = ("ok", None), []
    updater.restart()
    assert updater.view()["phase"] == "restarting" and updater.restart_held()


def test_a_run_says_that_it_is_leaving_before_it_reads_what_is_busy(rack, switches):
    """And what begins meanwhile asks that after it said that it is busy, so one of them sees the other."""
    updater, seen = rack.updater(switches), []

    def busy() -> list[str]:
        seen.append(updater.leaving())
        return list(rack.busy)

    updater.bind(stale=lambda: False, preflight=rack.check_tree, busy=busy, restart=rack.restart)
    assert not updater.leaving()
    rack.busy = ["reviewing pull request #12"]
    updater.restart()
    assert seen == [True] and not updater.leaving() and rack.restarts == 0
    rack.busy, rack.can_restart = [], False
    updater.restart()
    assert not updater.leaving(), "it could not"
    rack.can_restart = True
    updater.restart()
    assert updater.leaving() and updater.view()["phase"] == "restarting"


def test_a_sent_review_holds_a_restart_and_the_automatic_ones_hear_of_it(rack, switches, tree, tmp_path, monkeypatch):  # noqa: F811
    monitor, updater = monitor_for(tree), rack.updater(switches)
    updater.bind(stale=lambda: False, preflight=rack.check_tree, busy=monitor.busy_now, restart=rack.restart)
    handler_root = tmp_path / "rack"
    handler_root.mkdir()
    built, httpd = build_rack(handler_root, monkeypatch, freshness=monitor, updater=updater)
    try:
        assert not built.handler.auto_reviews.restart_held()
        built.handler.reviews._sent["audit-1"] = "reviewing pull request #12"
        updater.restart()
        assert rack.restarts == 0 and updater.view()["waiting"].endswith("reviewing pull request #12")
        assert built.handler.auto_reviews.restart_held()
        assert not built.handler.reviews._leaving()
        built.handler.reviews._sent.clear()
        updater.restart()
        assert rack.restarts == 1 and built.handler.reviews._leaving()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_the_view_says_which_kind_of_run_its_verdict_is_about(rack, switches):
    updater = rack.updater(switches)
    assert updater.view()["last_run"] is None, "no run yet: the pair is nobody's"
    rack.land("ui/src/app.ts", "export const page = 2;\n", "A new page")
    rack.build_exit = 2
    updater.apply()
    view = updater.view()
    assert view["error"] is not None and view["last_run"] == "update"
    rack.stale, rack.preflight = True, ("failed", "import tldrack.main: SyntaxError")
    updater.restart()
    view = updater.view()
    assert view["error"].startswith("the code on disk does not start") and view["last_run"] == "restart"


def test_a_restart_never_goes_into_a_settings_file_the_next_start_would_refuse(rack, switches, tmp_path, monkeypatch):
    # The PLUGINS tab tells the operator to edit settings.json and then restart: a slip there must
    # leave the running bridge up, not a bridge that stops at its first line with nobody watching.
    settings_file = tmp_path / "restart-config" / "settings.json"
    monkeypatch.setenv("TLDRACK_CONFIG_DIR", str(settings_file.parent))
    assert paths.config_file("settings.json") == settings_file
    write(settings_file, '{"plugins": {"devices": {"enabled": true}')  # one brace short
    updater = rack.updater(switches)
    updater.restart()
    view = updater.view()
    assert rack.restarts == 0 and view["phase"] == "idle" and view["waiting"] is None
    assert view["error"].startswith("the next start would stop at the settings file, so the bridge was not restarted:")
    # An update's own restart is held to the same rule.
    rack.land("bridge/tldrack/code.py", "VALUE = 2\n", "New code")
    rack.stale = True
    updater.apply()
    assert rack.restarts == 0 and "settings file" in updater.view()["error"]
    write(settings_file, '{"plugins": {"devices": {"enabled": true}}}')
    updater.restart()
    assert rack.restarts == 1 and updater.view()["error"] is None
    # No file at all is every default, and restarts.
    settings_file.unlink()
    assert update.settings_problem() is None


def test_a_bridge_that_cannot_restart_itself_says_what_to_run(rack, switches):
    # Status-only mode: the restart seam answers no (main.py `trigger_restart`).
    updater = rack.updater(switches)
    rack.can_restart = False
    updater.restart()
    view = updater.view()
    assert rack.restarts == 1 and view["phase"] == "idle" and view["error"] is None
    assert view["waiting"] == update.RESTART_NOT_IN_PLACE and "`tldrack kill`, then `tldrack up`" in view["waiting"]
    # A bridge with no code watch bound has nothing to check the tree with, so it does not try.
    unbound = rack.updater(switches, bound=False)
    unbound.restart()
    assert unbound.view()["waiting"] == update.RESTART_NOT_IN_PLACE and rack.restarts == 1


def test_a_pressed_restart_leaves_the_timers_verdict_about_an_update_alone(rack, switches):
    switches.save({"set": {AUTO_UPDATE: True}})
    updater = rack.updater(switches)
    rack.land("bridge/tldrack/code.py", "VALUE = 2\n", "New code")
    rack.stale, rack.preflight = True, ("failed", "import tldrack.main: SyntaxError")
    updater.apply()
    settled = updater._settled_at
    assert settled is not None and updater.auto_due() is False
    updater.restart()  # fails the same check; the update's verdict stands as it was
    assert updater._settled_at == settled and updater.auto_due() is False and rack.restarts == 0


def test_a_restart_that_crashes_is_a_sentence_not_a_dead_thread(rack, switches):
    updater = rack.updater(switches)

    def explode() -> list[str]:
        raise RuntimeError("probe died")

    updater.bind(stale=lambda: False, preflight=lambda _always: (False, None, None), busy=explode, restart=rack.restart)
    updater.restart()
    view = updater.view()
    assert (
        view["phase"] == "idle"
        and view["error"] == "the restart could not finish: RuntimeError: probe died"
        and rack.restarts == 0
    )


def test_a_second_press_does_not_start_a_second_restart(rack, switches, monkeypatch):
    started: list[tuple[str, object]] = []

    class Held:
        def __init__(self, target, daemon, name):
            started.append((name, target))

        def start(self):
            pass

    monkeypatch.setattr(update.threading, "Thread", Held)
    updater = rack.updater(switches)
    status, view = updater.request("restart")
    assert status == 202 and view["phase"] == "verifying" and [name for name, _target in started] == ["update-restart"]
    assert updater.busy_reasons() == ["updating: checking that the code on disk starts"]
    for action in ("restart", "apply", "check"):  # each joins the run in flight
        status, view = updater.request(action)
        assert status == 202 and view["phase"] == "verifying"
    assert len(started) == 1
    updater.restart()  # and so does the direct door
    assert rack.restarts == 0
    started[0][1]()  # the one thread's work
    assert rack.restarts == 1 and updater.view()["phase"] == "restarting"
    assert updater.request("restart")[0] == 202 and len(started) == 1, "on its way out: nothing new starts"


def test_a_restart_pressed_during_a_check_is_made_when_the_check_ends(rack, switches):
    # The page that pressed may hold a view minutes old: the timer's check can be going.
    updater = rack.updater(switches)
    assert updater._begin(update.CHECKING)
    status, view = updater.request("restart")
    assert status == 202 and view["phase"] == "checking" and rack.restarts == 0
    updater._check_run()  # the check's own thread reaches its end
    view = updater.view()
    assert rack.ran("git", "fetch") and rack.restarts == 1
    assert view["phase"] == "restarting" and view["last_run"] == "restart" and view["checked_at"] is not None


def test_a_restart_pressed_during_an_update_is_made_once(rack, switches):
    # The update restarts by itself: the press it overtook must not make a second one.
    updater = rack.updater(switches)
    rack.land("bridge/tldrack/code.py", "VALUE = 2\n", "New code")
    rack.stale = True
    assert updater._begin(update.CHECKING)
    assert updater.request("restart")[0] == 202
    updater._apply_run()
    assert rack.restarts == 1 and updater.view()["phase"] == "restarting" and updater.view()["last_run"] == "update"

    # An update that ends with no restart of its own (the code did not change) is followed by the pressed one.
    second = rack.root.parent / "second"
    second.mkdir()
    other = Rack(second)
    updater = other.updater(switches)
    assert updater._begin(update.CHECKING)
    assert updater.request("restart")[0] == 202
    updater._apply_run()
    view = updater.view()
    assert other.restarts == 1 and view["phase"] == "restarting" and view["last_run"] == "restart"


def test_a_kept_press_that_is_held_says_so_and_is_not_kept_twice(rack, switches):
    updater = rack.updater(switches)
    rack.busy = ["creating worktree feat-x"]
    assert updater._begin(update.CHECKING)
    for _press in range(3):
        assert updater.request("restart")[0] == 202
    updater._check_run()
    view = updater.view()
    assert rack.restarts == 0 and view["phase"] == "idle" and view["waiting"].startswith(update.RESTART_HELD)
    # Nothing is left over: the next check ends in no restart.
    rack.busy = []
    updater.check()
    assert rack.restarts == 0 and updater.view()["phase"] == "idle"


# --- the routes ---------------------------------------------------------------


def handler_for(tmp_path: Path, updater: Updater | None):
    cls = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        updater=updater,
        settings=DEV_SETTINGS,
        decision_secret=DEV_SECRET,
    )
    handler = object.__new__(cls)
    handler.recorded = Recorder()
    handler._send_json = lambda status, body: (
        setattr(handler.recorded, "status", status),
        setattr(handler.recorded, "body", body),
    )
    handler.headers = DEV_OPERATOR
    handler.client_address = ("127.0.0.1", 0)
    handler.path = "/update"
    return handler


def test_the_update_routes_answer_the_view_and_start_a_run(rack, switches, tmp_path):
    updater = rack.updater(switches)
    handler = handler_for(tmp_path, updater)
    assert handler.GET_ROUTES["/update"] == "_handle_get_update" and handler.POST_ROUTES["/update"] == "_handle_post_update"
    handler._handle_get_update()
    assert handler.recorded.status == 200 and handler.recorded.body["branch"] == "main"
    assert updater._begin(update.BUILDING)  # a run in flight: the route answers and starts no thread
    _with_body(handler, {"action": "apply"})._handle_post_update()
    assert handler.recorded.status == 202 and handler.recorded.body["phase"] == "building"
    _with_body(handler, {"action": "rm -rf"})._handle_post_update()
    assert handler.recorded.status == 400


@pytest.mark.parametrize("sent", NOT_THE_OPERATOR, ids=NOT_THE_OPERATOR_IDS)
def test_only_the_operators_page_presses_an_update(rack, switches, tmp_path, sent):
    handler = handler_for(tmp_path, rack.updater(switches))
    for action in update.ACTIONS:
        handler.headers = sent
        _with_body(handler, {"action": action})._handle_post_update()
        assert handler.recorded.status == 403 and rack.calls == [] and rack.restarts == 0


@pytest.mark.parametrize("host", ["127.0.0.1:7682", "localhost:7682", "[::1]:7682"])
def test_a_shell_on_this_machine_presses_a_restart_and_nothing_else(rack, switches, tmp_path, host):
    updater = rack.updater(switches)
    handler = handler_for(tmp_path, updater)
    handler.headers = {"Host": host}
    for action in ("check", "apply", "restart --force", ["restart"], None):
        _with_body(handler, {"action": action})._handle_post_update()
        assert handler.recorded.status == 403 and rack.calls == [] and rack.restarts == 0
    assert updater._begin(update.BUILDING)  # a run in flight: the press is kept and starts no thread
    _with_body(handler, {"action": "restart"})._handle_post_update()
    assert handler.recorded.status == 202 and updater._restart_asked


@pytest.mark.parametrize(
    "sent",
    [
        {"Host": "127.0.0.1:7682", "Origin": DEV_PAGE},
        {"Host": "127.0.0.1:7682", "Origin": "null"},
        {"Host": "127.0.0.1:7682", "Sec-Fetch-Site": "cross-site"},
        {"Host": "127.0.0.1:7682", "Sec-Fetch-Site": "same-origin"},
        {"Host": "rack.example.ts.net"},
        {"Host": "127.0.0.1.example.com"},
        {"Host": ""},
        {},
    ],
    ids=["a page", "an opaque page", "another site", "no origin", "another machine", "a lookalike", "empty", "no host"],
)
def test_a_restart_without_the_secret_is_a_local_shells_alone(rack, switches, tmp_path, sent):
    updater = rack.updater(switches)
    handler = handler_for(tmp_path, updater)
    handler.headers = sent
    _with_body(handler, {"action": "restart"})._handle_post_update()
    assert handler.recorded.status == 403 and updater.view()["phase"] == "idle" and rack.restarts == 0


def test_the_restart_action_is_behind_the_same_gate_and_takes_the_word_alone(rack, switches, tmp_path):
    updater = rack.updater(switches)
    handler = handler_for(tmp_path, updater)
    handler.headers = {"Origin": "https://hostile.example"}
    _with_body(handler, {"action": "restart"})._handle_post_update()
    assert handler.recorded.status == 403 and updater.view()["phase"] == "idle" and rack.restarts == 0
    handler.headers = DEV_OPERATOR
    for body in ({"action": "restart --force"}, {"action": ["restart"]}, {"restart": True}):
        _with_body(handler, body)._handle_post_update()
        assert handler.recorded.status == 400 and rack.restarts == 0
    assert updater._begin(update.BUILDING)  # a run in flight: the route answers and starts no thread
    _with_body(handler, {"action": "restart"})._handle_post_update()
    assert handler.recorded.status == 202 and handler.recorded.body["phase"] == "building" and rack.restarts == 0


def test_a_handler_with_no_updater_answers_503(tmp_path):
    handler = handler_for(tmp_path, None)
    handler._handle_get_update()
    assert handler.recorded.status == 503
    _with_body(handler, {"action": "check"})._handle_post_update()
    assert handler.recorded.status == 503
