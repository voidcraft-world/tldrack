"""Is this checkout behind its remote, and can the bridge bring itself up to date?

tldrack installs from a clone and runs that working tree. So "updating" is three separate things,
and an operator who does one of them by hand still sees the old rack:

1. the checkout moves (`git merge --ff-only` to the remote's main branch);
2. the page is rebuilt from it (`ui/dist`, served per request: a reload shows it);
3. the bridge runs the new Python (a restart: the process imported its code once).

This module watches all three, serves what it sees as `GET /update` (the ⚙ button's dot and the
Settings page's UPDATE card), and on `POST /update {"action": "apply"}` does whichever are due, in
that order. Nothing here runs on a timer until the operator switches it on: `update_check` asks
the remote every five minutes (the dot), and `auto_update` asks and then does the same run with
no click.

── Every restart the bridge makes of itself is made here ──────────────────
`POST /update {"action": "restart"}` is step 3 and its packages alone, pressed: the Settings page's PLUGINS tab
offers it when a saved plugin switch waits for the next start (`features.py`). It pulls nothing
and builds nothing, so it needs no checkout and no git; the packages the lock pins it installs
when they are behind, because it is about to start on them. It is the same restart an update ends
with, under the same three rules below (checked first, held while something is busy, in place), which
is why it is an action of this route and not a route of its own. Two differences, both because a
person pressed it: it restarts whether or not the code on disk changed, and a restart that is
held is never retried by the timer (`RESTART_HELD`): the operator presses again.

A PRESS IS NEVER DROPPED. One run goes at a time, and the page that pressed may be looking at a
view minutes old, so a press can land while the timer's check or an update is going. It is kept
(`_restart_asked`) and made the moment that run ends without a restart of its own. A press during
a pressed restart is that restart, not a second one.

WHOSE VERDICT IT IS (`last_run`). `error` and `waiting` are one pair of fields for both kinds of
run, so the view says which kind wrote them: `update` or `restart`. Without it a restart that a
busy plugin held reads as "update waiting" on every surface that draws the pair. A hold that
nothing retries, a pressed restart's or an update's with auto-update off, is also only true while
something is busy, so its sentence is dropped once nothing is (`_held_passed`): the dot must not
stay amber for a reason that has passed.

WHO PRESSES. The operator's page, or an agent's shell on this machine (`decision_secret.py` owns the gate). To this
module the two are one press.

── What it will not do ────────────────────────────────────────────────────
It only ever FAST-FORWARDS the remote's default branch, and only when the checkout is on that
branch, has no uncommitted change to a tracked file, and has no commit the remote lacks. Anything
else is `blocked` with the reason in words: a checkout is where the operator and their agents
work, and an updater that switches a branch or merges over an edit destroys that work. It names
no remote, branch, path or command from a request: `origin` and its default branch are read from
the checkout, and the request carries one of three fixed words.

── Why the restart is in place ────────────────────────────────────────────
A bridge may run under a supervisor app, in tmux (`tldrack up`), or in the operator's own
terminal. Only the first has anything that would start it again. So the bridge re-executes
itself (`main.py` `restart_in_place`): the normal exit path runs first (ttyd stopped, plugins
closed), then the same pid becomes the new code. Whoever started it sees a process that never
exited. tmux sessions and their agents are not children of the bridge and keep running.

── Why a restart is checked first ─────────────────────────────────────────
A restart into code that does not import is a bridge that does not come back, with nobody at a
terminal. `freshness.py`'s preflight imports the tree in a child process first; a failure leaves
the old process running and says why. A plugin with a job in flight, or a review that was sent,
holds the restart (`busy_reasons()`): `waiting` says which, and the next tick tries again (an
update's restart; a pressed one waits for the next press). A tree that is the tree already running
needs no check: it started. The same goes for the one file a start refuses to run without: a `settings.json` that cannot be
read stops the next start with a message in a terminal nobody is watching (`settings.py`), and
the Settings page tells the operator to edit that file and then restart. So it is read first
(`settings_problem`), and a file that does not parse leaves the old process running.

── What starts by itself makes room ───────────────────────────────────────
Something that starts by itself and holds a restart (`auto_reviews.py`) would hold it again and
again, and the operator has to find the moment between two of them. So it asks `restart_held()`
first. ONE HOLD begins when a restart is refused, and a retry of the timer that is refused again is
the same one: only a press, or a refusal after HOLD_GAP_SECONDS with none, begins another. It asks
for room while something is busy and ROOM_SECONDS after, and never longer than HOLD_SECONDS from
its beginning: a plugin can be busy for hours, and what waits behind it would be lost. Once it has
ended it stays so, whatever is busy later, and whatever sentence still stands.

THE LAST LOOK IS ONE OF TWO. A run says that it is leaving, then reads what is busy. A review says
that it is busy, then asks whether the bridge is leaving (`leaving`, `review_service.py`). So one of
them always sees the other, and nothing is sent, and paid for, that the restart would cut off.

── The dependencies ───────────────────────────────────────────────────────
A pull can move `bridge/uv.lock`, and new code over old packages is a bridge nobody tested. So
before any restart the run asks what is installed (`locked_deps.py`, which owns how) and installs
the lock when a package is missing or older, or when this pull moved the lock at all. It is asked
of the environment, so an install that failed is due again at the next press, and one made by hand
is not. No install, no restart: a missing `uv` and a failed install both stop the run and say so.
New packages are new code even when tldrack's own files stand still: they are checked, and the
bridge restarts to load them. Until it has, every run checks them again and the view says the running
code is stale, so a restart that a plugin held or a check refused is not forgotten.

── The page's stamp ───────────────────────────────────────────────────────
A build made here writes `tldrack-build.json` into the build: the git tree ids of `ui/` and
`schemas/` it was built from. Tree ids, because "is the page current" is "same source bytes",
which a commit time or an mtime cannot say after a pull. A build with no stamp (`npm run build`
by hand, another tool) is `unknown`, never stale: unknown asks for nothing. `page.id` is a hash
of the served HTML, which names its hashed assets, so it changes with any build by anyone: a page
compares it with the one it loaded to know a reload would show something newer.

── Auto ───────────────────────────────────────────────────────────────────
Off by default, like the timed check (`features.py` owns why both start off). It acts only
on a checkout with no uncommitted tracked change at all, so an operator editing tldrack in place
is never restarted under their hands. A run that failed is not retried until the checkout or the
remote moves: a broken build must not loop every five minutes.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass, replace
from pathlib import Path

from tldrack import locked_deps
from tldrack.features import AUTO_UPDATE, UPDATE_CHECK, FeatureSwitches
from tldrack.settings import SettingsError, load_settings

#: The timed check. The first one waits for the bridge to finish starting.
CHECK_SECONDS = 300.0
FIRST_CHECK_SECONDS = 20.0
#: How soon an auto-update held by a busy plugin is tried again.
RETRY_SECONDS = 30.0
#: Module docstring § What starts by itself makes room.
ROOM_SECONDS = 300.0
HOLD_SECONDS = 15 * 60.0
HOLD_GAP_SECONDS = 2 * CHECK_SECONDS
GIT_TIMEOUT_SECONDS = 20.0
FETCH_TIMEOUT_SECONDS = 45.0
BUILD_TIMEOUT_SECONDS = 600.0
SYNC_TIMEOUT_SECONDS = 300.0
INCOMING_CAP = 8
SUBJECT_CHARS = 120
ERROR_CHARS = 400
REMOTE = "origin"
STAMP_FILE = "tldrack-build.json"
#: Where a build is staged: ignored by git, and on the same volume as `ui/dist` so the swap is a rename.
STAGE_PARTS = ("node_modules", ".cache", "tldrack-build")

IDLE, CHECKING, PULLING, BUILDING, SYNCING, VERIFYING, RESTARTING = (
    "idle",
    "checking",
    "pulling",
    "building",
    "syncing",
    "verifying",
    "restarting",
)
#: The phases a supervisor must not restart the bridge under (`busy_reasons`), in its words.
WORKING = {
    PULLING: "pulling new commits",
    BUILDING: "building the page",
    SYNCING: "installing bridge dependencies",
    VERIFYING: "checking that the code on disk starts",
}
ACTIONS = ("check", "apply", "restart")
#: The view's `last_run`: which kind of run wrote `error` and `waiting` (module docstring § Whose verdict).
UPDATE_RUN, RESTART_RUN = "update", "restart"
CURRENT, STALE, UNKNOWN = "current", "stale", "unknown"

RESTART_BY_HAND = "the new code is on disk; restart the bridge to run it: `tldrack kill`, then `tldrack up`"
RESTART_WAITS = "the restart waits for:"
#: A PRESSED restart that a plugin's job or a sent review held. It must not start with
#: `RESTART_WAITS`: the timer retries on that prefix every `RETRY_SECONDS`, and a restart somebody
#: pressed is not the timer's to press again (nor a reason for it to fetch).
RESTART_HELD = "the bridge was not restarted, because it is busy:"
#: A pressed restart on a bridge that cannot restart itself (status-only mode, where the ttyd is
#: somebody else's, or a bridge with no code watch to check the tree first).
RESTART_NOT_IN_PLACE = "this bridge cannot restart itself; run `tldrack kill`, then `tldrack up`"
#: How this module's own entry in the busy list starts.
OWN_BUSY = "updating:"
#: When the remote was last asked, handed across a restart in place (exec keeps the environment).
#: Without it the process an update just started would say "never checked" about the very check
#: that update began with. Read once and removed, so no child process inherits it.
CHECKED_ENV = "TLDRACK_UPDATE_CHECKED_AT"


def inherited_check_time(environ: MutableMapping[str, str]) -> float | None:
    """Take `CHECKED_ENV` out of the environment: a past unix time, or None."""
    raw = environ.pop(CHECKED_ENV, None)
    try:
        value = float(raw) if raw is not None else None
    except ValueError:
        return None
    return value if value is not None and 0 < value <= time.time() else None


#: `(whether to check a tree that has not changed too) -> (stale, status, problem)`: `freshness.py` `preflight_now`.
Preflight = Callable[[bool], tuple[bool, str | None, str | None]]
#: `(argv, cwd, timeout seconds) -> (exit code, output)`: the one seam every command goes through.
Run = Callable[[list[str], Path, float], tuple[int, str]]


class UpdateFailed(Exception):
    """A step that stopped the run. Its text is the view's `error`."""


def run_command(argv: list[str], cwd: Path, timeout: float) -> tuple[int, str]:
    """Run to completion with no terminal: a git that wants a password fails instead of waiting on
    a prompt nobody can see. And with no optional locks: a timed `git status` must never hold the
    index lock at the moment the operator's own git command wants it."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout:g} s"
    except OSError as exc:
        return 127, str(exc)
    return proc.returncode, proc.stdout or ""


def settings_problem() -> str | None:
    """Why the next start would stop at `settings.json`, or None (module docstring § Why a restart
    is checked first). A missing file is every default, and is fine."""
    try:
        load_settings()
    except SettingsError as exc:
        return str(exc)
    return None


def checkout_root() -> Path | None:
    """The git checkout this bridge is running from, or None for an install that has none (a
    wheel): there is nothing to pull and nothing to build."""
    package = Path(__file__).resolve().parent
    root = package.parent.parent
    return root if (root / ".git").exists() and (root / "bridge" / "tldrack") == package else None


def tail(output: str) -> str:
    """The end of a command's output as one line: where a failing tool says why."""
    return " ".join(output.split())[-ERROR_CHARS:]


@dataclass(frozen=True)
class GitState:
    """The checkout against the remote's default branch, as of the last look."""

    branch: str | None = None  # None on a detached commit
    upstream: str | None = None  # `origin/main`; None when the checkout has no such remote branch
    head: str | None = None
    target: str | None = None
    behind: int = 0
    ahead: int = 0
    dirty: int = 0  # tracked files with an uncommitted change
    incoming: tuple[tuple[str, str], ...] = ()
    #: `(tree of ui/, tree of schemas/)` at HEAD, or None while either has an uncommitted change.
    trees: tuple[str, str] | None = None


def why_blocked(state: GitState) -> str | None:
    """Why a pull cannot run, or None. Pure. Asked only when there is something to pull."""
    if state.behind <= 0:
        return None
    if state.upstream is None:
        return f"the checkout has no `{REMOTE}` remote branch to follow"
    main = state.upstream.split("/", 1)[-1]
    if state.branch is None:
        return f"the checkout is on a detached commit, not `{main}`"
    if state.branch != main:
        return f"the checkout is on branch `{state.branch}`, not `{main}`"
    if state.dirty:
        return f"{state.dirty} uncommitted change{'s' if state.dirty != 1 else ''} in the checkout"
    if state.ahead:
        return f"{state.ahead} local commit{'s' if state.ahead != 1 else ''} not on `{state.upstream}`"
    return None


def read_git(root: Path, run: Run) -> GitState:
    """What git says about the checkout right now. Reads only; a command that fails leaves its
    field at the default, so a half-readable checkout reads as nothing to do, never as an update."""

    def git(*args: str) -> str | None:
        code, output = run(["git", *args], root, GIT_TIMEOUT_SECONDS)
        # Trailing space only: a porcelain status line may START with a space, and its columns count.
        return output.rstrip() if code == 0 else None

    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    upstream = git("symbolic-ref", "--quiet", "--short", f"refs/remotes/{REMOTE}/HEAD")
    if upstream is None and git("rev-parse", "--verify", "--quiet", f"refs/remotes/{REMOTE}/main") is not None:
        upstream = f"{REMOTE}/main"
    behind = ahead = 0
    target = None
    incoming: list[tuple[str, str]] = []
    if upstream is not None:
        target = git("rev-parse", "--short", upstream)
        counts = (git("rev-list", "--left-right", "--count", f"HEAD...{upstream}") or "").split()
        if len(counts) == 2 and all(part.isdigit() for part in counts):
            ahead, behind = int(counts[0]), int(counts[1])
        for line in (git("log", "--format=%h%x1f%s", "-n", str(INCOMING_CAP), f"HEAD..{upstream}") or "").splitlines():
            sha, _, subject = line.partition("\x1f")
            if sha:
                incoming.append((sha, subject[:SUBJECT_CHARS]))
    status = git("status", "--porcelain", "--untracked-files=no")
    changed = [line[3:] for line in (status or "").splitlines() if line.strip()]
    trees = None
    if status is not None and not any(path.startswith(("ui/", "schemas/")) for path in changed):
        ids = (git("rev-parse", "HEAD:ui", "HEAD:schemas") or "").split()
        trees = (ids[0], ids[1]) if len(ids) == 2 else None
    return GitState(
        branch=None if branch in (None, "HEAD") else branch,
        upstream=upstream,
        head=git("rev-parse", "--short", "HEAD"),
        target=target,
        behind=behind,
        ahead=ahead,
        dirty=len(changed),
        incoming=tuple(incoming),
        trees=trees,
    )


def read_stamp(dist: Path) -> tuple[str, str] | None:
    """The trees a build here was made from (module docstring § The page's stamp), or None."""
    try:
        data = json.loads((dist / STAMP_FILE).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    ui, schemas = data.get("ui"), data.get("schemas")
    return (ui, schemas) if isinstance(ui, str) and isinstance(schemas, str) else None


def write_stamp(dist: Path, trees: tuple[str, str]) -> None:
    (dist / STAMP_FILE).write_text(json.dumps({"ui": trees[0], "schemas": trees[1]}) + "\n")


def stamp_build(root: Path, run: Run = run_command) -> None:
    """Stamp a build another door just made from this checkout (`tldrack up` builds the page when
    there is none). Best effort: an unstamped build is only `unknown`."""
    trees = read_git(root, run).trees
    dist = root / "ui" / "dist"
    if trees is not None and dist.is_dir():
        try:
            write_stamp(dist, trees)
        except OSError:
            pass


def page_id(dist: Path | None) -> str | None:
    """A short hash of the served HTML: it changes with every build, whoever made it."""
    if dist is None:
        return None
    digest = hashlib.sha256()
    try:
        pages = sorted(path for path in dist.iterdir() if path.suffix == ".html" and path.is_file())
        for path in pages:
            digest.update(path.name.encode())
            digest.update(path.read_bytes())
    except OSError:
        return None
    return digest.hexdigest()[:16] if pages else None


def page_source(dist: Path | None, checkout_dist: Path, trees: tuple[str, str] | None) -> str:
    """Is the served page built from the checkout's current source? Pure apart from the stamp read.

    No build at all is stale: there is a page to make. A build served from somewhere else, source
    with uncommitted edits, and a build with no stamp are all unknown."""
    if dist is None:
        return STALE
    if dist.resolve() != checkout_dist.resolve() or trees is None:
        return UNKNOWN
    stamp = read_stamp(dist)
    if stamp is None:
        return UNKNOWN
    return CURRENT if stamp == trees else STALE


def install_due(ui_dir: Path) -> bool:
    """Whether `npm ci` must run before a build: nothing installed yet, or the lockfile is newer
    than the last install (npm rewrites `node_modules/.package-lock.json` on each one)."""
    try:
        installed = (ui_dir / "node_modules" / ".package-lock.json").stat().st_mtime
        return (ui_dir / "package-lock.json").stat().st_mtime > installed
    except OSError:
        return True


def build_page(root: Path, run: Run, npm: str, trees: tuple[str, str] | None) -> None:
    """Build `ui/dist`, staged: the served page is replaced only by a build that finished, so a
    failed one leaves the rack as it was. Raises `UpdateFailed`."""
    ui_dir = root / "ui"
    if install_due(ui_dir):
        code, output = run([npm, "ci", "--no-audit", "--no-fund"], ui_dir, BUILD_TIMEOUT_SECONDS)
        if code != 0:
            raise UpdateFailed(f"`npm ci` failed, so the page was not rebuilt: {tail(output)}")
    stage = ui_dir.joinpath(*STAGE_PARTS)
    shutil.rmtree(stage, ignore_errors=True)
    built = stage / "dist"
    try:
        stage.mkdir(parents=True)
        code, output = run([npm, "run", "build", "--", "--outDir", str(built), "--emptyOutDir"], ui_dir, BUILD_TIMEOUT_SECONDS)
        if code != 0:
            raise UpdateFailed(f"the page build failed, so the old page is still served: {tail(output)}")
        try:
            empty = (built / "index.html").stat().st_size == 0
        except OSError:
            empty = True
        if empty:
            raise UpdateFailed("the page build produced no rack page, so the old page is still served")
        if trees is not None:
            write_stamp(built, trees)
        dist, previous = ui_dir / "dist", stage / "previous"
        had = dist.exists()
        if had:
            dist.rename(previous)
        try:
            built.rename(dist)
        except OSError as exc:
            if had:
                previous.rename(dist)
            raise UpdateFailed(f"the new page could not be put in place: {exc}") from exc
    except OSError as exc:
        raise UpdateFailed(f"the page build could not run: {exc}") from exc
    finally:
        shutil.rmtree(stage, ignore_errors=True)


@dataclass(frozen=True)
class _Hold:
    """One refused restart (module docstring § What starts by itself makes room), in monotonic time."""

    began: float
    #: When it was last refused, and when something was last seen busy.
    refused: float
    busy: float
    over: bool = False


class Updater:
    """The watch and the run. Thread-safe: `view()` from request threads, `tick()` from its own
    thread, one run at a time."""

    def __init__(
        self,
        root: Path | None,
        *,
        switches: FeatureSwitches,
        find_ui: Callable[[], Path | None] = lambda: None,
        run: Run = run_command,
        which: Callable[[str], str | None] = shutil.which,
        log: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        project_venv: Callable[[Path], bool] = locked_deps.runs_project_venv,
        drift: Callable[[Path], list[locked_deps.Drift]] = locked_deps.drift,
        config_problem: Callable[[], str | None] = settings_problem,
    ) -> None:
        self.root = root
        self._switches = switches
        self._find_ui = find_ui
        self._run = run
        self._which = which
        self._log = log or (lambda _message: None)
        self._clock = clock
        self._monotonic = monotonic
        self._project_venv = project_venv
        self._drift = drift
        #: An install that was due and has not happened yet (module docstring § The dependencies).
        self._install_owed = False
        #: Packages were replaced under this process, which still runs the ones it imported. Only a new process clears it.
        self._packages_new = False
        self._config_problem = config_problem
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._phase = IDLE
        self._git = GitState()
        self._looked = False
        self._checked_at: float | None = inherited_check_time(os.environ)
        self._check_error: str | None = None
        self._error: str | None = None
        self._waiting: str | None = None
        #: Which kind of run wrote those two: `UPDATE_RUN`, `RESTART_RUN`, or None before the first.
        self._last_run: str | None = None
        #: A restart pressed while another run was going: made when that run ends (`_end_run`).
        self._restart_asked = False
        #: The run in flight is a pressed restart.
        self._pressed = False
        self._hold: _Hold | None = None
        #: The bridge is about to restart (module docstring § What starts by itself makes room, THE LAST LOOK).
        self._leaving = False
        #: The checkout and the remote as they were when a run ended with nothing more the timer can
        #: do (module docstring § Auto).
        self._settled_at: tuple[str | None, str | None] | None = None
        # exec keeps the pid, so the pid alone would not change across a restart in place.
        self._boot_id = f"{os.getpid()}-{int(clock())}"
        self._stale: Callable[[], bool | None] = lambda: None
        self._preflight: Preflight | None = None
        self._busy: Callable[[], list[str]] = list
        self._restart: Callable[[], bool] = lambda: False

    def bind(
        self,
        *,
        stale: Callable[[], bool | None],
        preflight: Preflight,
        busy: Callable[[], list[str]],
        restart: Callable[[], bool],
    ) -> None:
        """The bridge's own half, known only once it is serving: is the running code stale, does
        the tree on disk start (`freshness.py`), which plugins hold a job, and the restart itself."""
        self._stale, self._preflight, self._busy, self._restart = stale, preflight, busy, restart

    # -- the wire ---------------------------------------------------------------
    def supported(self) -> str | None:
        """None when this bridge can update itself, else why not."""
        if self.root is None:
            return "this bridge is not running from a git checkout, so there is nothing to pull"
        if self._which("git") is None:
            return "git was not found, so the checkout cannot be read"
        return None

    def view(self) -> dict:
        reason = self.supported()
        self._held_passed()
        with self._lock:
            state, looked = self._git, self._looked
            phase, error, waiting, last_run = self._phase, self._error, self._waiting, self._last_run
            checked_at, check_error = self._checked_at, self._check_error
        if reason is None and not looked and phase == IDLE:
            # The first reader before the first check: what the checkout says now, with no fetch.
            state = self._look()
        source = UNKNOWN if reason else self._page_source(state)
        packages_behind = reason is None and bool(self._install_due())
        stale = None if reason else (self._packages_new or self._stale())
        code = UNKNOWN if stale is None else (STALE if stale else CURRENT)
        blocked = None if reason else why_blocked(state)
        return {
            "supported": reason is None,
            "reason": reason,
            "branch": state.branch,
            "upstream": state.upstream,
            "head": state.head,
            "target": state.target,
            "behind": state.behind,
            "ahead": state.ahead,
            "dirty": state.dirty,
            "incoming": [{"sha": sha, "subject": subject} for sha, subject in state.incoming],
            "blocked": blocked,
            "page": {"id": page_id(self._find_ui()), "source": source},
            "code": code,
            "packages": UNKNOWN if reason else (STALE if packages_behind else CURRENT),
            "available": reason is None
            and ((state.behind > 0 and blocked is None) or source == STALE or code == STALE or packages_behind),
            "phase": phase,
            "waiting": waiting,
            "error": error,
            "last_run": last_run,
            "check_error": check_error,
            "checked_at": checked_at,
            "auto": self._switches.on(AUTO_UPDATE),
            "checks": self.timed(),
            "boot_id": self._boot_id,
        }

    def request(self, action: object) -> tuple[int, dict]:
        """`POST /update`: start a check or a run on its own thread and answer at once. A run
        already in flight is the answer to a second press, not an error; a restart pressed during
        one is kept for its end (module docstring § A press is never dropped)."""
        if action not in ACTIONS:
            return 400, {"error": 'Send {"action": "check"}, {"action": "apply"} or {"action": "restart"}'}
        if action == "restart":
            # Before `supported()`: a restart reads no checkout, so a bridge with none can still make one.
            if self._begin_restart():
                threading.Thread(target=self._restart_run, daemon=True, name="update-restart").start()
            return 202, self.view()
        reason = self.supported()
        if reason is not None:
            return 409, {"error": reason}
        if self._begin(CHECKING):
            target = self._check_run if action == "check" else self._apply_run
            threading.Thread(target=target, daemon=True, name=f"update-{action}").start()
        return 202, self.view()

    def busy_reasons(self) -> list[str]:
        """For `freshness.py`'s busy seam: a supervisor must not restart the bridge mid-update."""
        with self._lock:
            words = WORKING.get(self._phase)
        return [f"{OWN_BUSY} {words}"] if words else []

    # -- one run at a time ------------------------------------------------------
    def _begin(self, phase: str) -> bool:
        with self._lock:
            if self._phase != IDLE:
                return False
            self._phase = phase
            return True

    def _begin_restart(self) -> bool:
        """A pressed restart: True when the caller is to run it now. While another run is going the
        press is kept instead, and that run's end makes it (`_end_run`)."""
        with self._lock:
            if self._phase == IDLE:
                self._phase, self._pressed = VERIFYING, True
                return True
            if not self._pressed:
                self._restart_asked = True
            return False

    def _end_run(self) -> None:
        """A run ended and this process goes on. The phase goes idle, unless a restart was pressed
        while the run was going: then that restart is the next run, on this thread."""
        with self._lock:
            asked = self._restart_asked and not self._pressed
            self._restart_asked, self._pressed = False, asked
            self._phase = VERIFYING if asked else IDLE
        if asked:
            self._restart_run()

    def _set_phase(self, phase: str) -> None:
        with self._lock:
            self._phase = phase

    def _others_busy(self) -> list[str]:
        """What has a job in flight, a plugin or a review that was sent, without this module's own entry."""
        return [reason for reason in self._busy() if not reason.startswith(OWN_BUSY)]

    def leaving(self) -> bool:
        """Whether a restart is being let through: nothing may begin that it would cut off. It reads one flag and asks nobody."""
        with self._lock:
            return self._leaving

    def restart_held(self) -> bool:
        """Whether what starts by itself is to leave room for a restart (module docstring § What starts by itself makes room)."""
        with self._lock:
            if self._phase in (VERIFYING, RESTARTING):
                return True
        self._held_passed()
        with self._lock:
            return self._hold is not None and not self._hold.over

    def _held_passed(self) -> None:
        """Look at a refused restart once more: whether its hold is over, and whether its sentence is to go (module docstring
        § Whose verdict). What is busy is asked only while there is one. A busy list that cannot be read counts as busy."""
        retried = self._switches.on(AUTO_UPDATE)
        with self._lock:
            standing = self._hold is not None and not self._hold.over
            dropped = (RESTART_HELD,) if retried else (RESTART_HELD, RESTART_WAITS)
            said = self._waiting if self._phase == IDLE and (self._waiting or "").startswith(dropped) else None
        if not standing and said is None:
            return
        try:
            busy = bool(self._others_busy())
        except Exception:  # noqa: BLE001 — a plugin's `busy_reasons` is not this module's code, and a view must still be served
            busy = True
        with self._lock:
            if self._hold is not None:
                self._hold = self._seen(self._hold, busy)
            if not busy and self._waiting == said:
                self._waiting = None

    def _seen(self, hold: _Hold, busy: bool) -> _Hold:
        now = self._monotonic()
        last = now if busy else hold.busy
        return replace(hold, busy=last, over=hold.over or now >= min(hold.began + HOLD_SECONDS, last + ROOM_SECONDS))

    def _hold_after(self, waiting: str | None, *, pressed: bool) -> _Hold | None:
        """The hold once a run ended with this. The caller has the lock."""
        if not (waiting or "").startswith((RESTART_WAITS, RESTART_HELD)):
            return None
        now, kept = self._monotonic(), self._hold
        if kept is None or pressed or now - kept.refused > HOLD_GAP_SECONDS:
            return _Hold(now, now, now)
        return self._seen(replace(kept, refused=now), busy=True)

    def _look(self) -> GitState:
        assert self.root is not None
        state = read_git(self.root, self._run)
        with self._lock:
            self._git, self._looked = state, True
        return state

    def _fetch(self) -> GitState:
        """Ask the remote, then look. A remote that cannot be reached is `check_error`, and the
        look still happens: the checkout can be read offline."""
        assert self.root is not None
        state = self._look()
        error = None
        if state.upstream is not None:
            branch = state.upstream.split("/", 1)[-1]
            refspec = f"+refs/heads/{branch}:refs/remotes/{REMOTE}/{branch}"
            code, output = self._run(["git", "fetch", "--quiet", "--no-tags", REMOTE, refspec], self.root, FETCH_TIMEOUT_SECONDS)
            if code != 0:
                error = f"could not reach `{REMOTE}`: {tail(output) or f'git fetch exited {code}'}"
            state = self._look()
        with self._lock:
            self._checked_at, self._check_error = self._clock(), error
        return state

    def _page_source(self, state: GitState) -> str:
        assert self.root is not None
        return page_source(self._find_ui(), self.root / "ui" / "dist", state.trees)

    # -- check ------------------------------------------------------------------
    def check(self) -> None:
        """One look at the remote. A no-op while a run is in flight."""
        if self.supported() is None and self._begin(CHECKING):
            self._check_run()

    def _check_run(self) -> None:
        try:
            self._fetch()
        except Exception as exc:  # noqa: BLE001 — a check that cannot run is a line on the card, never a dead thread
            with self._lock:
                self._check_error = f"the check could not run: {type(exc).__name__}: {exc}"
        finally:
            self._end_run()

    # -- apply ------------------------------------------------------------------
    def apply(self, *, pressed: bool = True) -> None:
        """Do whatever is due: pull, build, restart. A no-op while a run is in flight. `pressed`: the timer does not."""
        if self.supported() is None and self._begin(CHECKING):
            self._apply_run(pressed=pressed)

    def _apply_run(self, *, pressed: bool = True) -> None:
        self._run_steps(self._apply_steps, what=UPDATE_RUN, settles=True, pressed=pressed)

    def _run_steps(self, steps: Callable[[], tuple[str | None, bool]], *, what: str, settles: bool, pressed: bool = True) -> None:
        """One run, an update or a pressed restart, from its first step to the verdict on the card.
        `settles` is the timer's memory (module docstring § Auto), which only an update writes: a
        pressed restart is not something the timer began, and must not change what it does next.
        `pressed`: whether somebody asked for this run, or the timer did."""
        error = None
        waiting: str | None = None
        restarting = False
        with self._lock:
            # The last run's verdict is about the last run: a card must not show it beside this one.
            self._error = self._waiting = None
            self._last_run = what
        try:
            waiting, restarting = steps()
        except UpdateFailed as exc:
            error = str(exc)
        except Exception as exc:  # noqa: BLE001 — the same: a crash is a sentence on the card
            error = f"the {what} could not finish: {type(exc).__name__}: {exc}"
        with self._lock:
            state = self._git
            self._error, self._waiting = error, waiting
            self._hold, self._leaving = self._hold_after(waiting, pressed=pressed), restarting
            if settles:
                # Nothing more the timer can do here until something moves: a failure, or a restart
                # only the operator can make. A restart held by a busy plugin is tried again.
                settled = error is not None or waiting == RESTART_BY_HAND
                self._settled_at = (state.head, state.target) if settled else None
        if error:
            self._log(f"  {what}: FAILED — {error}")
        if not restarting:
            self._end_run()

    def _apply_steps(self) -> tuple[str | None, bool]:
        """The run → `(what it is waiting for, whether the bridge is about to restart)`. While it
        restarts the phase stays `restarting`: the process is on its way out."""
        assert self.root is not None
        root = self.root
        state = self._fetch()
        before = state
        pulled = False
        if state.behind > 0 and why_blocked(state) is None:
            self._set_phase(PULLING)
            code, output = self._run(["git", "merge", "--ff-only", "--quiet", str(state.upstream)], root, GIT_TIMEOUT_SECONDS)
            if code != 0:
                raise UpdateFailed(f"the pull failed and the checkout is as it was: {tail(output)}")
            pulled = True
            state = self._look()
            if self._lock_moved(before, state) and self._drift(root):
                self._install_owed = True  # noted before the page build, which may end this run
            self._log(
                f"  update: pulled {before.head} → {state.head} ({before.behind} commit{'s' if before.behind != 1 else ''})"
            )

        source = self._page_source(state)
        moved = pulled and state.trees is not None and state.trees != before.trees
        if source == STALE or (source == UNKNOWN and moved):
            npm = self._which("npm")
            if npm is None:
                raise UpdateFailed("npm was not found, so the page was not rebuilt: install Node.js, then press UPDATE again")
            self._set_phase(BUILDING)
            build_page(root, self._run, npm, state.trees)
            self._log("  update: rebuilt the page")

        return self._verify_and_restart(pressed=False, pulled=pulled, new_packages=self._sync())

    def _install_due(self) -> list[locked_deps.Drift]:
        """What an install is due for; empty when none is (module docstring § The dependencies)."""
        assert self.root is not None
        wrong = self._drift(self.root)
        if self._install_owed and not wrong:  # somebody made it by hand, under this process
            self._install_owed, self._packages_new = False, True
        return wrong if self._install_owed or any(package.behind for package in wrong) else []

    def _sync(self) -> bool:
        """Install what the lock pins when it is due (module docstring § The dependencies): whether this process runs
        older packages than are installed now, by this run or by an earlier one whose restart did not happen."""
        root = self.root
        if root is None:
            return False
        wrong = self._install_due()
        if not wrong:
            return self._packages_new
        self._install_owed = True
        self._set_phase(SYNCING)
        said = "; ".join(str(package) for package in wrong[:3])
        uv = self._which("uv")
        if uv is None:
            raise UpdateFailed(f"uv was not found, so the bridge was not restarted: install uv, then press again. Due: {said}")
        with tempfile.TemporaryDirectory(prefix="tldrack-deps-") as scratch:
            commands = locked_deps.sync_commands(
                uv, root, project_venv=self._project_venv(root), exported=Path(scratch) / "requirements.txt"
            )
            for argv in commands:
                code, output = self._run(argv, root, SYNC_TIMEOUT_SECONDS)
                if code != 0:
                    ran = " ".join(["uv", *argv[1:3]] if argv[1] == "pip" else ["uv", argv[1]])
                    raise UpdateFailed(f"`{ran}` failed, so the bridge was not restarted: {tail(output)}")
        left = self._drift(root)
        if left:
            raise UpdateFailed(
                f"uv finished and the bridge still does not have what its lock pins: {'; '.join(map(str, left[:3]))}"
            )
        self._install_owed, self._packages_new = False, True
        self._log(f"  update: installed the bridge's dependencies ({said})")
        return True

    def _verify_and_restart(self, *, pressed: bool, pulled: bool = False, new_packages: bool = False) -> tuple[str | None, bool]:
        """The last step of every run → the same pair as `_apply_steps`. The three rules are the module docstring's: the
        tree is checked first, what is busy holds the restart, and the restart is in place. `pressed` is a restart the
        operator asked for by name: it restarts a tree that has not changed too (a tree that is the
        one running has already started, so there is nothing to check), and it speaks in its own
        sentences, which the timer does not act on. `new_packages` (`_sync`): the same tree would start
        on other packages, so it is checked and restarted into as a changed one is."""
        by_hand = RESTART_NOT_IN_PLACE if pressed else RESTART_BY_HAND
        self._set_phase(VERIFYING)
        if self._preflight is None:
            return (by_hand if pressed or pulled or new_packages else None), False
        stale, status, problem = self._preflight(new_packages)
        stale = stale or new_packages
        if not stale and not pressed:
            return None, False
        if stale and status != "ok":
            what = "code on disk" if pressed else "new code"
            raise UpdateFailed(f"the {what} does not start, so the bridge was not restarted: {problem or status}")
        unreadable = self._config_problem()
        if unreadable is not None:
            raise UpdateFailed(f"the next start would stop at the settings file, so the bridge was not restarted: {unreadable}")
        with self._lock:
            self._leaving = True  # before what is busy is read: THE LAST LOOK IS ONE OF TWO
        busy = self._others_busy()  # not this run itself
        if busy:
            return f"{RESTART_HELD if pressed else RESTART_WAITS} {'; '.join(busy[:3])}", False
        self._set_phase(RESTARTING)
        self._log("  update: restarting, as pressed" if pressed else "  update: restarting to run the new code")
        with self._lock:
            checked_at = self._checked_at
        if checked_at is not None:
            os.environ[CHECKED_ENV] = repr(checked_at)
        if self._restart():
            return None, True
        os.environ.pop(CHECKED_ENV, None)
        return by_hand, False

    # -- restart, pressed -------------------------------------------------------
    def restart(self) -> None:
        """Restart the bridge in place because the operator pressed it (module docstring). While a
        run is in flight it is kept, and made when that run ends."""
        if self._begin_restart():
            self._restart_run()

    def _restart_run(self) -> None:
        self._run_steps(self._restart_steps, what=RESTART_RUN, settles=False)

    def _restart_steps(self) -> tuple[str | None, bool]:
        return self._verify_and_restart(pressed=True, new_packages=self._sync())

    def _lock_moved(self, before: GitState, after: GitState) -> bool:
        """Whether a pull changed the bridge's dependencies."""
        assert self.root is not None
        code, _output = self._run(
            ["git", "diff", "--quiet", str(before.head), str(after.head), "--", "bridge/uv.lock", "bridge/pyproject.toml"],
            self.root,
            GIT_TIMEOUT_SECONDS,
        )
        return code == 1

    # -- the timer --------------------------------------------------------------
    def auto_due(self) -> bool:
        """Whether the timer should run an update now (module docstring § Auto)."""
        if not self._switches.on(AUTO_UPDATE) or self.supported() is not None:
            return False
        view = self.view()
        with self._lock:
            settled = self._settled_at
        if view["dirty"] or not view["available"] or view["phase"] != IDLE:
            return False
        return settled != (view["head"], view["target"])

    def timed(self) -> bool:
        """Whether the timer asks the remote: either switch is on. Auto-update is a check that also
        acts, so it brings its own; the operator switches one thing on, not two."""
        return self._switches.on(UPDATE_CHECK) or self._switches.on(AUTO_UPDATE)

    def tick(self) -> None:
        """One turn of the timer: the check when either switch is on, then an update when auto is.
        With both off (a bridge with no file) the timer makes no request at all."""
        if not self.timed():
            return
        self.check()
        if self.auto_due():
            self.apply(pressed=False)

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="update-watch").start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        wait = FIRST_CHECK_SECONDS
        while not self._stop.wait(wait):
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 — the timer must never take the bridge down
                self._log(f"  update: check failed — {type(exc).__name__}: {exc}")
            with self._lock:
                held = (self._waiting or "").startswith(RESTART_WAITS)
            wait = RETRY_SECONDS if held and self._switches.on(AUTO_UPDATE) else CHECK_SECONDS
