"""One repeatable busy rack: the same rows, trees, plans, LEAD run and playbook for every speed case, sealed and invented.

`busy_rack(product, options)` starts a sealed rack for one trial, fills it and hands over a `BusyRack`; on the way out it stops
the rack and removes its root. What a case is and where its result goes: owned by `speed_cases.py`, see the note there.

WHAT IS IN IT (`Spec`), all of it from one seed, so two runs hold the same bytes (`fixture_digest`):

- a disposable Git repository of nested folders under the rack's root, with 250 real linked worktrees. Most are where the
  worktree plugin makes its own, some sit inside the main checkout as an agent CLI's do, some are dirty in each way a file can
  be, some have commits of their own;
- 50 live rows, each a shell on the sealed tmux server working in one of those trees, with a transcript and a prompt of an
  ordinary size, all busy. Three of them are a LEAD and the two workers it has left;
- 40 plans in the rack's mirror, pushed as `tldrack plan` pushes them;
- one LEAD run of six steps that is still open: one closed after its review, two at work, the rest to come;
- one playbook on the PLAYBOOKS board, with a run that waits for the operator, so it starts no session of its own.

`Bursts` is the traffic: hooks of tool calls, some rows at a time, at a fixed pace for as long as a case measures.

NO MODEL AND NO NETWORK. The rack's CLI is `scripts/review_double.py`, which owns the doubles: `claude`, `codex`, `gh`, `ssh` and the
reviewer. The rack is isolated (`dev_rack.py` § THE TIGHTER SEAL): its programs get a home directory of its own and no login, token or
SSH agent of the operator's. The repository's `origin` reads as one on GitHub and is a directory beside it, reached by the
double's `ssh`; its own configuration allows git no other transport. The second launch profile, `AGENT_PROFILE`, is the
double's `claude`. It draws an input box and answers `speed-probe <nonce>` without running anything, so it can be started both
in a directory (`launch_here`) and in a new worktree (`launch_tree`).

WHICH PRODUCT (`built_product`). A case times this checkout and refuses every other: no `--tldrack` and no virtualenv here is
a refusal, never the installed CLI. The CLI named is asked for the interpreter and the package it runs, which must be
`bridge/tldrack` of this checkout. The rack is then started with that interpreter, so no wrapper is in a number. The page is
built from this checkout into a directory of the run, and the bridge must serve those very bytes. The one exception is named:
`speed.py --base` gives the root of an older checkout, and then the same rules hold for that one, its plugins included. The harness stays this one.

NO GIT COMMAND MAY REACH THE SOURCE CHECKOUT (`git_in`). Each runs in the isolated environment, in a directory under the rack's
root whose own git directory is under that root too, or it does not run.

WHAT A FOREIGN WRITE IS (`Watch`). Each run has a random mark in its prompts, plans and playbook, printed nowhere. After the trial these are
looked at, and each hit counts one:

- a file of the operator's three tldrack directories that changed since the start and holds the mark or the rack's root. One over
  `SCAN_MAX_BYTES` is not read, for a ledger can be gigabytes and the scan would load the machine that is measured: it is
  counted, and the run says how many there were;
- a worktree directory or a transcript folder in the operator's home that is named for the fixture;
- a fixture session on the default tmux server;
- a change of this checkout's files, its commit, its worktree list or its branches that comes from the fixture;
- a file outside the root that a process of the rack holds open for writing.

What it does not see is a write that names nothing of the fixture and was closed before the look. The isolated home is what
holds those. Nothing that is read for this is kept or printed: only the kind of a hit and the count.

Stdlib only.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import mmap
import os
import random
import re
import secrets
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

import dev_rack
import speed
from speed_cases import P95_SAMPLES_MIN, Case, Metric, Trial

ROOT = speed.ROOT
REVIEW_DOUBLE = ROOT / "scripts" / "review_double.py"
LEAD_DOUBLE = ROOT / "ui" / "tests" / "e2e" / "lead_double.py"
VITE = Path("ui") / "node_modules" / "vite" / "bin" / "vite.js"

#: Raised by any change to what the fixture holds: two versions are never compared.
VERSION = 1
SEED = 20251229

REPO = "busy-rack"
ORIGIN_URL = "git@github.com:invented/busy-rack.git"
AGENT_PROFILE = "invented"
PREFIX = speed.SESSION_PREFIX
#: `scripts/review_double.py` `WORKER` answers this line and writes when it came: see the note there.
PROBE = "speed-probe"

#: The largest file of the operator's that is searched for the mark.
SCAN_MAX_BYTES = 64 * 1024 * 1024

SETTLE_SECONDS = 30.0
REVIEW_SECONDS = 60.0
LAUNCH_SECONDS = 60.0
#: How many trees are filled at once, before anything is timed: a few, so other work on this machine is not starved.
TREES_AT_ONCE = 4
COMMIT_DATE = "2026-12-01T12:00:00+00:00"


@dataclass(frozen=True)
class Spec:
    """How much of each thing. The defaults are the busy rack; a smaller one is for a test."""

    rows: int = 50
    trees: int = 250
    nested_trees: int = 10
    dirty_trees: int = 40
    ahead_trees: int = 60
    files: int = 120
    commits: int = 12
    plans: int = 40
    plan_steps: int = 24
    lead_steps: int = 6
    lead_workers: int = 3
    playbook_steps: int = 12
    transcript_turns: int = 24

    def __post_init__(self) -> None:
        if self.rows < 1 + self.lead_workers or self.trees < self.rows + self.nested_trees:
            raise speed.SpeedError("a fixture needs a row for the LEAD and each worker, and a tree for each row")


WORDS = re.findall(
    "[a-z]+",
    "amber anchor apron arch basil beacon bench birch bolt brass brook cedar chalk cider clay clover copper coral crate delta "
    "drift ember fern flint frost garnet glade grain harbor hazel heron inlet iron ivy jade juniper kelp kiln lantern larch "
    "ledge linen loom maple marsh meadow mica mint moss north oak ochre olive onyx orchard otter pebble pine plum quartz quill "
    "raven reed ridge river saddle sage shale shore slate spruce stone thistle tide timber topaz umber vale violet walnut "
    "willow winter wren yarrow",
)


def words(rng: random.Random, characters: int) -> str:
    """Invented prose of about `characters`: sentences, so it wraps and parses as text does."""
    out: list[str] = []
    length = 0
    while length < characters:
        sentence = " ".join(rng.choice(WORDS) for _ in range(rng.randint(6, 14))).capitalize() + "."
        out.append(sentence)
        length += len(sentence) + 1
    return " ".join(out)[:characters].rstrip()


def named(rng: random.Random, count: int = 3) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(count))


# -- the product under test -----------------------------------------------------


@dataclass(frozen=True)
class Product:
    """The checkout that is timed, and how its CLI is run (module docstring § WHICH PRODUCT)."""

    python: str
    page: Path
    commit: str
    digest: str
    tools: dict[str, str]
    root: Path = ROOT

    def argv(self, *arguments: str) -> list[str]:
        """The rack's CLI: the double around this checkout's bridge. The page rides inside the line, after the seal, which
        sheds the caller's `TLDRACK_*`: `ui/tests/e2e/harness.ts` § THE RACK does the same."""
        return ["env", f"TLDRACK_UI_DIST={self.page}", self.python, str(REVIEW_DOUBLE), *arguments]


def python_line(tldrack: Sequence[str]) -> list[str]:
    """The command that runs the Python behind a `tldrack` command line: `uv run … tldrack` and `<venv>/bin/tldrack` are
    the two whose Python can be named. Pure."""
    program = Path(tldrack[-1]) if tldrack else Path()
    if program.name != "tldrack":
        raise speed.SpeedError(f"--tldrack must end in the tldrack command, not {program.name!r}: its checkout cannot be told")
    if len(tldrack) == 1 and program.is_absolute():
        return [str(program.with_name("python"))]
    if len(tldrack) > 2 and Path(tldrack[0]).name == "uv" and tldrack[1] == "run" and str(program) == "tldrack":
        return [*tldrack[:-1], "python"]
    raise speed.SpeedError(
        "a case times this checkout alone: --tldrack is `uv run --project <checkout>/bridge tldrack` or an absolute "
        f"<checkout>/bridge/.venv/bin/tldrack, not {shlex.join(tldrack)!r}"
    )


def resolve_python(tldrack: Sequence[str] | None, root: Path = ROOT) -> str:
    """The interpreter of `root`'s own bridge behind `tldrack`, or a refusal (module docstring § WHICH PRODUCT)."""
    if not tldrack:
        own = root / "bridge" / ".venv" / "bin" / "tldrack"
        if not own.is_file():
            raise speed.SpeedError(
                "no --tldrack, and this checkout has no virtualenv: a case never falls back to the installed CLI. "
                f'Name it: --tldrack "uv run --project {root}/bridge tldrack"'
            )
        tldrack = [str(own)]
    line = python_line(tldrack)
    if shutil.which(line[0]) is None:
        raise speed.SpeedError(f"there is no {line[0]} to run")
    ask = "import json, sys, tldrack; print(json.dumps([sys.executable, tldrack.__file__]))"
    env = {name: value for name, value in os.environ.items() if name != "PYTHONPATH"}
    try:
        # `-I` and a neutral directory: the package must be the one installed there, not one that lies about.
        ran = subprocess.run([*line, "-I", "-c", ask], capture_output=True, text=True, timeout=300, cwd="/", env=env, check=False)
        python, package = json.loads(ran.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as exc:
        raise speed.SpeedError(f"{shlex.join(tldrack)} does not run a tldrack: {exc}") from exc
    if Path(package).resolve().parent != (root / "bridge" / "tldrack").resolve():
        raise speed.SpeedError(f"{shlex.join(tldrack)} runs another checkout's bridge, not the one of {root}: nothing was timed")
    return str(python)


def said_by(argv: Sequence[str], *, cwd: Path | None = None) -> str:
    try:
        ran = subprocess.run(list(argv), capture_output=True, text=True, timeout=60, cwd=cwd, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise speed.SpeedError(f"{argv[0]} did not run: {exc}") from exc
    if ran.returncode != 0:
        raise speed.SpeedError(f"{shlex.join(argv[:3])} failed: {(ran.stderr or ran.stdout).strip()[-300:]}")
    return ran.stdout


PRODUCT_PATHS = ("bridge", "plugins", "schemas", "ui")


def product_digest(root: Path = ROOT) -> tuple[str, str]:
    """`(commit, digest)` of what is measured: the product's folders as this checkout holds them now, edits and new files
    included, so an edited checkout never passes for its commit."""

    def git(*arguments: str) -> str:
        return said_by(["git", "-C", str(root), *arguments])

    commit = git("rev-parse", "HEAD").strip()
    found = hashlib.sha256()
    for folder in PRODUCT_PATHS:
        found.update(git("rev-parse", f"HEAD:{folder}").encode())
    found.update(git("diff", "HEAD", "--binary", "--no-ext-diff", "--no-textconv", "--", *PRODUCT_PATHS).encode())
    for name in sorted(filter(None, git("ls-files", "-z", "--others", "--exclude-standard", "--", *PRODUCT_PATHS).split("\0"))):
        path = root / name
        found.update(name.encode() + b"\0" + (path.read_bytes() if path.is_file() else b""))
    return commit, found.hexdigest()


def build_page(out: Path, root: Path = ROOT) -> Path:
    """The page of the checkout `root`, built into `out` and never into `ui/dist`, which a live rack may be serving."""
    node = shutil.which("node")
    if node is None or not (root / VITE).is_file():
        raise speed.SpeedError(f"the page cannot be built: `npm ci --ignore-scripts` in {root}/ui first (and node on PATH)")
    argv = [node, str(root / VITE), "build", "--outDir", str(out), "--emptyOutDir", "--logLevel", "error"]
    try:
        ran = subprocess.run(argv, cwd=root / "ui", capture_output=True, text=True, timeout=300, check=False)
    except subprocess.TimeoutExpired as exc:
        raise speed.SpeedError(f"the page build took over {exc.timeout:.0f} s") from exc
    if ran.returncode != 0 or not (out / "index.html").is_file():
        raise speed.SpeedError(f"the page build failed: {(ran.stderr or ran.stdout).strip()[-400:]}")
    return out


@contextlib.contextmanager
def built_product(tldrack: Sequence[str] | None, *, root: Path = ROOT, say: Callable[[str], None] = print) -> Iterator[Product]:
    """The product of the checkout `root`, checked and built once for all the runs of an invocation."""
    python = resolve_python(tldrack, root)
    missing = [name for name in ("tmux", "ttyd", "git", "lsof", "ps") if shutil.which(name) is None]
    if missing:
        raise speed.SpeedError(f"not on PATH: {', '.join(missing)}")
    commit, digest = product_digest(root)
    tools = {
        "python": said_by([python, "-c", "import platform; print(platform.python_version())"]).strip(),
        "git": said_by(["git", "--version"]).strip().removeprefix("git version "),
        "tmux": said_by(["tmux", "-V"]).strip().removeprefix("tmux "),
        "node": said_by(["node", "--version"]).strip() if shutil.which("node") else "none",
    }
    with tempfile.TemporaryDirectory(prefix="speed-page-") as folder:
        say(f"speed: building the page of {commit[:12]}")
        page = build_page(Path(folder).resolve() / "page", root)
        yield Product(python, page, commit, digest, tools, root)
        if product_digest(root) != (commit, digest):
            raise speed.SpeedError("the checkout was edited during the runs: they did not time one product")


# -- git, inside the root alone --------------------------------------------------


NOBODY = ("user.name=t", "user.email=t@example.com", "commit.gpgsign=false", "maintenance.auto=false", "gc.auto=0")


def git_env(root: Path) -> dict[str, str]:
    base = dev_rack.isolated_base(root, os.environ)
    dates = {"GIT_AUTHOR_DATE": COMMIT_DATE, "GIT_COMMITTER_DATE": COMMIT_DATE}
    return {
        **base,
        **dates,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CEILING_DIRECTORIES": str(root.parent),
        "GIT_OPTIONAL_LOCKS": "0",
    }


def git_in(root: Path, cwd: Path, *arguments: str, init: bool = False) -> str:
    """`git` in `cwd`, which must lie under the rack's `root` and belong to a repository that does too (module docstring § NO
    GIT COMMAND MAY REACH THE SOURCE CHECKOUT). `init`: there is no repository yet, and `arguments` make one."""
    root = root.resolve()
    if not dev_rack.is_inside(cwd, root):
        raise speed.SpeedError(f"git is not run outside the rack's root: {cwd}")
    env = git_env(root)
    head = ["git", *(part for one in NOBODY for part in ("-c", one)), "-C", str(cwd)]
    if not init:
        # A linked tree's `.git` is a file that names another place, so the directory alone proves nothing.
        asked = [*head, "rev-parse", "--path-format=absolute", "--git-common-dir"]
        where = subprocess.run(asked, capture_output=True, text=True, env=env, timeout=60, check=False)
        if where.returncode != 0 or not dev_rack.is_inside(Path(where.stdout.strip()), root):
            raise speed.SpeedError(f"{cwd} belongs to no repository under the rack's root: git was not run")
    ran = subprocess.run([*head, *arguments], capture_output=True, text=True, env=env, timeout=120, check=False)
    if ran.returncode != 0:
        raise speed.SpeedError(f"git {arguments[0]} failed in the fixture: {ran.stderr.strip()[-300:]}")
    return ran.stdout


@dataclass(frozen=True)
class Repository:
    """The disposable repository of one rack. `trees`: every linked worktree by its branch, in the order they were made."""

    main: Path
    head: str
    trees: dict[str, Path]


def tree_names(spec: Spec, seed: int = SEED) -> list[str]:
    """The branches of the linked trees: a worker's has its session's name, as a spawned worker's has. Pure."""
    rng = random.Random(f"{seed}/trees")
    workers = [f"{PREFIX}lead-s{n}" for n in range(1, spec.lead_workers + 1)]
    kinds = ("feat", "fix", "docs", "chore")
    rest = [f"{rng.choice(kinds)}/{named(rng, 2).replace(' ', '-')}-{n:03d}" for n in range(spec.trees - len(workers))]
    return [*workers, *rest]


def build_repository(root: Path, spec: Spec, seed: int = SEED) -> Repository:
    """The repository and its trees, before the rack starts: its bridge serves the repository it starts in."""
    rng = random.Random(f"{seed}/repository")
    main = root / REPO
    main.mkdir(parents=True)
    git_in(root, main, "init", "-q", "-b", "main", init=True)
    folders = [
        "",
        *(f"{a}/" for a in ("app", "docs", "lib")),
        "app/views/",
        "app/views/cards/",
        "lib/store/wire/v1/",
        "docs/notes/2025/",
    ]
    names = [
        f"{rng.choice(folders)}{named(rng, 2).replace(' ', '_')}_{n:03d}.{rng.choice(('py', 'ts', 'md'))}"
        for n in range(spec.files)
    ]
    (main / ".gitignore").write_text(".claude/\nbuild/\n", encoding="utf-8")
    for name in names:
        path = main / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(words(rng, 72) for _ in range(rng.randint(8, 60))) + "\n", encoding="utf-8")
    git_in(root, main, "add", "-A")
    git_in(root, main, "commit", "-q", "-m", "Start")
    for n in range(1, spec.commits):
        with (main / rng.choice(names)).open("a", encoding="utf-8") as file:
            file.write(words(rng, 200) + "\n")
        git_in(root, main, "commit", "-q", "-a", "-m", f"Change {n}: {named(rng)}")

    origin = root / "origin.git"
    git_in(root, main, "clone", "-q", "--bare", str(main), str(origin))
    git_in(root, main, "remote", "add", "origin", ORIGIN_URL)
    for key, value in (
        ("core.sshCommand", str(root / "review-double" / "bin" / "ssh")),
        ("protocol.allow", "never"),
        ("protocol.file.allow", "always"),
        ("protocol.ssh.allow", "always"),  # by `core.sshCommand` alone, which reaches `origin.git` and no other machine
    ):
        git_in(root, main, "config", key, value)
    git_in(root, main, "fetch", "-q", str(origin), "+refs/heads/*:refs/remotes/origin/*")
    head = git_in(root, main, "rev-parse", "HEAD").strip()

    branches = tree_names(spec, seed)
    managed = root / "trees" / REPO  # `scripts/review_double.py` names the first folder, the worktree plugin the second
    changed = branches[spec.lead_workers :]
    ahead = set(rng.sample(changed, spec.ahead_trees))
    dirty = {branch: n for n, branch in enumerate(rng.sample(changed, spec.dirty_trees))}
    nested = set(branches[len(branches) - spec.nested_trees :])

    own = {
        branch: random.Random(f"{seed}/tree/{branch}") for branch in branches
    }  # so the order they are filled in changes no byte
    trees = {
        branch: (main / ".claude" / "worktrees" if branch in nested else managed) / branch.replace("/", "-")
        for branch in branches
    }
    # One after another: `worktree add` reads the record of every other tree, and fails on one that is half written.
    for branch, tree in trees.items():
        base = f"HEAD~{own[branch].randrange(spec.commits)}"
        git_in(root, main, "worktree", "add", "-q", "--no-checkout", "--no-track", "-b", branch, str(tree), base)

    def fill_tree(branch: str) -> None:
        tree, rng = trees[branch], own[branch]
        git_in(root, tree, "reset", "-q", "--hard")  # as `worktree add` does itself when it checks out
        if branch in ahead:
            (tree / f"{branch.replace('/', '-')}.md").write_text(words(rng, 900) + "\n", encoding="utf-8")
            git_in(root, tree, "add", "-A")
            git_in(root, tree, "commit", "-q", "-m", f"Work on {branch}")
        if branch in dirty:
            make_dirty(root, tree, dirty[branch], rng)

    with ThreadPoolExecutor(TREES_AT_ONCE) as pool:
        list(pool.map(fill_tree, branches))
    return Repository(main, head, trees)


def make_dirty(root: Path, tree: Path, n: int, rng: random.Random) -> None:
    """Leave `tree` uncommitted, each in turn: a file edited in place, a new one in a new folder, one staged, one removed."""
    tracked = sorted(p for p in tree.rglob("*.*") if p.is_file() and p.name not in (".git", ".gitignore"))
    one = rng.choice(tracked)
    if n % 4 == 1:
        (tree / "app" / "draft" / "deep").mkdir(parents=True, exist_ok=True)
        (tree / "app" / "draft" / "deep" / "note.md").write_text(words(rng, 400) + "\n", encoding="utf-8")
        return
    if n % 4 == 3:
        one.unlink()
        return
    with one.open("a", encoding="utf-8") as file:
        file.write(words(rng, 300) + "\n")
    if n % 4 == 2:
        git_in(root, tree, "add", "-A")


# -- what is pushed into the rack ------------------------------------------------


def make_plan(n: int, spec: Spec, mark: str, seed: int = SEED) -> dict[str, Any]:
    """Plan `n`: phases, a chain of steps with prose of an ordinary length, the first done, some at work. Pure."""
    rng = random.Random(f"{seed}/plan/{n}")
    phases = [{"id": str(p), "title": named(rng).capitalize(), "delivers": words(rng, 160)} for p in range(1, 5)]
    settled = rng.randrange(spec.plan_steps) if n else 0  # the LEAD's plan has everything to do
    steps: list[dict[str, Any]] = []
    for k in range(spec.plan_steps):
        phase = 1 + k * len(phases) // spec.plan_steps
        step = {
            "id": f"{phase}.{k + 1}",
            "phase": str(phase),
            "title": named(rng, 5).capitalize(),
            "model": rng.choice(("fable", "opus")),
            "after": [steps[k - back]["id"] for back in (1, 3) if k >= back and rng.random() < 0.6],
            "size": rng.choice(("XS", "S", "M", "L")),
            "files": [f"app/{named(rng, 2).replace(' ', '_')}.py" for _ in range(3)],
            "change": words(rng, 900),
            "test": words(rng, 450),
            "done_when": words(rng, 160),
            "notes": words(rng, 260),
            "state": "done" if k < settled else "todo",
        }
        if k < settled:
            step["done"] = {"at": "2026-12-01", "note": f"PR #{100 + k}"}
        elif n and k == settled and all(before["state"] == "done" for before in steps if before["id"] in step["after"]):
            step |= {"state": "doing", "claim": {"by": f"{PREFIX}{n:02d}", "at": "2026-12-02T09:00:00Z"}}
        steps.append(step)
    return {
        "format": "tldrack-plan/1",
        "title": f"{named(rng, 4).capitalize()} {n:02d}",
        "summary": f"{words(rng, 400)} {mark}",
        "models": [{"id": "fable", "label": "Fable", "use": "contracts"}, {"id": "opus", "label": "Opus", "use": "the rest"}],
        "rules": words(rng, 1800),
        "phases": phases,
        "steps": steps,
        "sections": [{"id": "why", "title": "Why", "markdown": words(rng, 2400)}],
    }


def make_playbook(directories: Sequence[Path], spec: Spec, mark: str, seed: int = SEED) -> dict[str, Any]:
    """The playbook on the board. Its first step is the operator's and every other follows it, so a run of it waits. Pure."""
    rng = random.Random(f"{seed}/playbook")
    steps: list[dict[str, Any]] = [
        {"kind": "you", "id": "S1", "title": "Say that it may start", "after": [], "position": {"x": 0, "y": 0}}
    ]
    for n in range(2, spec.playbook_steps + 1):
        steps.append(
            {
                "kind": "agent",
                "id": f"S{n}",
                "title": named(rng, 4).capitalize(),
                "after": ["S1"] if n < 5 else [f"S{n - 3}"],
                "position": {"x": 320 * ((n + 1) // 3), "y": 160 * ((n + 1) % 3)},
                "directory": str(directories[n % len(directories)]),
                "instruction": words(rng, 700),
                "skills": [],
                "ask_first": False,
                "caveats": [words(rng, 120)],
                "usual": [words(rng, 120)],
            }
        )
    summary = f"{words(rng, 300)} {mark}"
    return {"format": "tldrack-playbook/1", "title": "The busy round", "summary": summary, "learn": "ask", "steps": steps}


def tool_pair(rng: random.Random, cwd: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """The hooks around one tool call: what it was asked, then that with what it answered, as long as a file or a log is."""
    name = f"{cwd}/{named(rng, 2).replace(' ', '_')}.py"
    asked: dict[str, Any] = rng.choice(
        (
            {"tool_name": "Read", "tool_input": {"file_path": name}},
            {
                "tool_name": "Edit",
                "tool_input": {"file_path": name, "old_string": words(rng, 240), "new_string": words(rng, 320)},
            },
            {"tool_name": "Bash", "tool_input": {"command": f"pytest -q {name}", "description": words(rng, 60)}},
        )
    )
    return asked, {**asked, "tool_response": {"stdout": words(rng, rng.choice((400, 2_000, 9_000)))}}


def fixture_digest(spec: Spec, seed: int, head: str) -> str:
    """What makes two runs' fixtures one: the version, the seed, the amounts, the repository's commit and the text of what is
    pushed, its mark and the rack's root left out."""
    pushed = [make_plan(n, spec, "", seed) for n in range(spec.plans)]
    said = [VERSION, seed, asdict(spec), head, tree_names(spec, seed), pushed, make_playbook([Path("/x")], spec, "", seed)]
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()


# -- the rack's routes -----------------------------------------------------------


class Client:
    """The rack's HTTP API, as its page and its agents use it."""

    def __init__(self, rack: dev_rack.Rack) -> None:
        self.rack = rack
        self.origin = f"http://127.0.0.1:{rack.status_port}"
        self._panes: dict[str, str] = {}

    def ask(
        self, path: str, body: object = None, headers: Mapping[str, str] | None = None, *, timeout: float = 60
    ) -> tuple[int, Any]:
        """The status and the JSON of a GET, or of a POST when there is a body."""
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.origin + path, data, {"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as answer:
                return answer.status, json.loads(answer.read())
        except urllib.error.HTTPError as exc:
            said = exc.read()
            try:
                return exc.code, json.loads(said)
            except ValueError:
                return exc.code, {"error": said.decode("utf-8", "replace")[:200]}
        except (OSError, ValueError) as exc:
            raise speed.SpeedError(f"{path.partition('?')[0]} did not answer: {exc}") from exc

    def need(self, path: str, body: object = None, headers: Mapping[str, str] | None = None) -> Any:
        """The JSON of an answer that must be a success."""
        status, said = self.ask(path, body, headers)
        if not 200 <= status < 300:
            raise speed.SpeedError(f"{path.partition('?')[0]} answered {status}: {str(said)[:300]}")
        return said

    def operator(self) -> dict[str, str]:
        """The headers of the operator's own page: its origin, and the secret this bridge gives that page alone."""
        page = {"Origin": self.origin, "Sec-Fetch-Site": "same-origin"}
        # The header's name: owned by bridge/tldrack/decision_secret.py — see the note there.
        return {**page, "X-VC-Decision-Secret": str(self.need("/decision-secret", headers=page)["secret"])}

    def pane(self, session: str) -> dict[str, str]:
        """The header that says which pane asks, as each `tldrack` command in it sends."""
        if session not in self._panes:
            found = dev_rack._tmux(self.rack.env(), "list-panes", "-t", f"={session}:", "-F", "#{pane_id}")
            if found.returncode != 0:
                raise speed.SpeedError(f"no pane of {session}: {found.stderr.strip()}")
            self._panes[session] = found.stdout.split()[0]
        return {"X-VC-Pane": self._panes[session]}

    def rows(self) -> dict[str, dict[str, Any]]:
        rows = self.need("/snapshot").get("sessions") or []
        return {str(row["session"]): row for row in rows if isinstance(row, dict) and row.get("live") is not False}


def until(what: str, look: Callable[[], Any], seconds: float = SETTLE_SECONDS) -> Any:
    """The first true answer of `look`, or a failure that names `what`."""
    deadline = time.monotonic() + seconds
    while True:
        found = look()
        if found:
            return found
        if time.monotonic() >= deadline:
            raise speed.SpeedError(f"not within {seconds:.0f} s: {what}")
        time.sleep(0.1)


class Agent:
    """A shell row that says what an agent's session says: hooks, and a transcript in the invented account's directory."""

    def __init__(self, client: Client, session: str, cwd: Path, spec: Spec, mark: str, seed: int = SEED) -> None:
        self.client, self.session, self.cwd, self.mark = client, session, cwd, mark
        self.rng = random.Random(f"{seed}/agent/{session}")
        self.conversation = str(uuid.UUID(int=self.rng.getrandbits(128), version=4))
        folder = Path(client.rack.root) / "claude" / "projects" / "p"
        folder.mkdir(parents=True, exist_ok=True)
        self.transcript = folder / f"{self.conversation}.jsonl"
        for _ in range(spec.transcript_turns):
            self._entry("user", {"content": words(self.rng, 500)})
            self._entry("assistant", {"id": "m", "content": [{"type": "text", "text": words(self.rng, 2_000)}]})

    def _entry(self, kind: str, message: dict[str, Any]) -> None:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + ".000Z"
        entry = {
            "type": kind,
            "uuid": str(uuid.uuid4()),
            "sessionId": self.conversation,
            "timestamp": stamp,
            "cwd": str(self.cwd),
        }
        with self.transcript.open("a", encoding="utf-8") as file:
            file.write(json.dumps({**entry, "message": message}) + "\n")

    def hook(self, event: str, payload: Mapping[str, Any]) -> int:
        whole = {"session_id": self.conversation, "transcript_path": str(self.transcript), "cwd": str(self.cwd), **payload}
        return speed.post_hook(self.client.rack, self.session, event, whole)

    def _must(self, event: str, payload: Mapping[str, Any]) -> None:
        status = self.hook(event, payload)
        if status != 200:
            raise speed.SpeedError(f"the {event} hook of {self.session} answered {status}")

    def ask(self, text: str) -> None:
        self._entry("user", {"content": text})
        self._must("UserPromptSubmit", {"prompt": text})
        time.sleep(0.02)  # a file's clock is coarse: what follows must not read as older than its prompt

    def say(self, text: str) -> None:
        self._entry(
            "assistant", {"id": f"m-{uuid.uuid4()}", "stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}
        )
        self._must("Stop", {"last_assistant_message": text})

    def work(self) -> None:
        """Start a turn and a tool in it: the row is busy until something says otherwise."""
        self.ask(f"{words(self.rng, 600)} {self.mark}")
        self._must("PreToolUse", tool_pair(self.rng, self.cwd)[0])


# -- the LEAD run ----------------------------------------------------------------


def lead_double(rack: dev_rack.Rack, python: str, *arguments: str) -> str:
    argv = [python, str(LEAD_DOUBLE), rack.root, *arguments]
    ran = subprocess.run(argv, capture_output=True, text=True, timeout=60, env=rack.env(), check=False)
    if ran.returncode != 0:
        raise speed.SpeedError(f"the LEAD double failed: {ran.stderr.strip()[-300:]}")
    return ran.stdout.strip()


def lineage_of(client: Client, session: str) -> str:
    row = client.rows().get(session) or {}
    lineage = (row.get("lineage") or {}).get("id")
    if not isinstance(lineage, str):
        raise speed.SpeedError(f"/snapshot gives {session} no lineage")
    return lineage


def open_lead_run(
    client: Client, python: str, plan: Mapping[str, Any], plan_path: str, agents: Mapping[str, Agent], spec: Spec
) -> tuple[str, dict[str, str]]:
    """The LEAD run (module docstring) and the headers its LEAD speaks with: its launch and spawns are `lead_double.py`'s,
    everything after them the bridge's own."""
    lead = f"{PREFIX}lead"
    pages = [step["id"] for step in plan["steps"]]
    key_of_plan = next(row["key"] for row in client.need("/plans")["plans"] if row["path"] == plan_path)
    choice = {"steps": pages[:2], "final": True, "model": "opus", "calls_max": 3, "list_usd_max": 2, "wait_seconds": 60}
    approval = {"plan_key": key_of_plan, "choice": {"plan_version": 1, **choice}}
    key = lead_double(client.rack, python, "launched", lead, lineage_of(client, lead), json.dumps(approval))
    headers = {**client.pane(lead), "X-VC-Lead-Key": key}

    def verb(name: str, body: object) -> Any:
        return client.need(f"/lead/{name}", body, headers)

    run = str(
        verb("start", {"title": "The busy run", "plan_path": plan_path, "plan_text": json.dumps(plan), "whole_plan": True})["run"]
    )
    rng = random.Random(f"{SEED}/lead")
    steps = [
        {
            "id": f"S{n}",
            "title": named(rng, 5).capitalize(),
            "brief": words(rng, 2_400),
            "plan_step": pages[n - 1],
            "kind": "report" if n == 1 else "change",
        }
        for n in range(1, spec.lead_steps + 1)
    ]
    verb("step", {"steps": steps})
    for n in range(1, spec.lead_workers + 1):
        worker = f"{lead}-s{n}"
        lead_double(client.rack, python, "spawned", run, f"S{n}", worker, lineage_of(client, worker))
        agents[worker].ask(f"Take the step. {words(rng, 400)}")
        until(f"{worker} can read its brief", lambda worker=worker: client.ask("/lead/brief", {}, client.pane(worker))[0] == 200)
    first = f"{lead}-s1"
    client.need("/lead/report", {"text": f"# Found\n\n{words(rng, 1_800)}\n"}, client.pane(first))
    until("the first step's review is over", lambda: reviews_of(client) >= 1, REVIEW_SECONDS)
    agents[first].say("The report is saved.")
    refused = ""

    def closed() -> bool:
        nonlocal refused
        status, said = client.ask("/lead/close", {"step": "S1"}, headers)
        refused = f"{status} {str(said)[:200]}"
        return status == 200

    try:
        until("the first step is closed", closed)
    except speed.SpeedError as exc:
        raise speed.SpeedError(f"{exc} ({refused})") from exc
    return run, headers


def reviews_of(client: Client) -> int:
    """How many of the rack's reviews are over with an answer."""
    return sum(row.get("state") == "complete" for row in client.need("/reviews").get("reviews") or [])


# -- the busy rack ---------------------------------------------------------------


@dataclass
class BusyRack:
    """A filled rack, for as long as one trial takes. `counts` are read off the bridge's own routes, never off `spec`."""

    rack: dev_rack.Rack
    product: Product
    spec: Spec
    repository: Repository
    client: Client
    agents: dict[str, Agent]
    digest: str
    counts: dict[str, int] = field(default_factory=dict)
    lead_run: str = ""
    #: What a call of the LEAD's own carries: its pane and its key.
    lead_headers: dict[str, str] = field(default_factory=dict)
    playbook: dict[str, Any] = field(default_factory=dict)
    plan_paths: list[str] = field(default_factory=list)

    @property
    def root(self) -> Path:
        return Path(self.rack.root)

    def require_own(self) -> None:
        """Every number of a trial is this rack's: asked before a case measures and again after it."""
        speed.require_own(self.rack)

    def bursts(self, **pace: Any) -> Bursts:
        return Bursts(self, **pace)

    def tmux(self, *arguments: str) -> str:
        ran = dev_rack._tmux(self.rack.env(), *arguments)
        if ran.returncode != 0:
            raise speed.SpeedError(f"tmux {arguments[0]} failed on the sealed server: {ran.stderr.strip()}")
        return ran.stdout


def count_rack(client: Client, main: Path) -> dict[str, int]:
    """What the rack holds, as its routes answer. `rows` are live and busy: one that rests is not what was asked for."""
    rows = client.rows().values()
    state = client.need("/plugin/worktree/state")
    trees = {str(Path(tree["path"]).expanduser().resolve()) for tree in state["worktree_trees"]}
    lead_runs = [run for run in client.need("/lead/state")["runs"] if run["state"] != "ended"]
    board = client.need("/playbooks")
    return {
        "rows": sum(row.get("state") == "busy" for row in rows),
        "live_sessions": len(client.rows()),
        "trees": len(trees - {str(main.resolve())}),
        "plans": len(client.need("/plans")["plans"]),
        "leads": len(lead_runs),
        "lead_steps": sum(len(run["steps"]) for run in lead_runs),
        "reviews": reviews_of(client),
        "playbooks": len(board["playbooks"]),
    }


def expected_counts(spec: Spec) -> dict[str, int]:
    return {
        "rows": spec.rows,
        "live_sessions": spec.rows,
        "trees": spec.trees,
        "plans": spec.plans,
        "leads": 1,
        "lead_steps": spec.lead_steps,
        "reviews": 1,
        "playbooks": 1,
    }


def fill(rack: dev_rack.Rack, product: Product, repository: Repository, spec: Spec, mark: str) -> BusyRack:
    """Everything in the rack that is not in Git, and the proof that it is all there."""
    client = Client(rack)
    lead = f"{PREFIX}lead"
    workers = [f"{lead}-s{n}" for n in range(1, spec.lead_workers + 1)]
    # The LEAD's close of its first step ends that worker's session, so one row more is started than stays.
    plain = [f"{PREFIX}{n:02d}" for n in range(spec.rows - len(workers))]
    branches = list(repository.trees)
    places = {lead: repository.main, **{name: repository.trees[name] for name in workers}}
    places |= {name: repository.trees[branch] for name, branch in zip(plain, branches[len(workers) :])}

    for key in ("adversarial_review", "playbooks"):
        client.need("/features", {"set": {key: True}}, client.operator())
    for name in places:
        body = {"name": name, "profile": dev_rack.SHELL_PROFILE["id"], **({"parent_session": lead} if name in workers else {})}
        client.need("/spawn", body)
    agents = {name: Agent(client, name, cwd, spec, mark) for name, cwd in places.items()}
    paths = [str(repository.main / "docs" / "plans" / f"plan-{n:02d}.html") for n in range(spec.plans)]
    plans = [make_plan(n, spec, mark) for n in range(spec.plans)]
    for path, plan in zip(paths, plans):
        client.need("/plan", {"path": path, "plan": plan})
    run, lead_headers = open_lead_run(client, product.python, plans[0], paths[0], agents, spec)

    folders = [repository.main, repository.main / "app", repository.main / "docs", repository.main / "lib"]
    saved = [{"label": folder.name, "path": str(folder)} for folder in folders]
    client.need("/launch-directories", {"directories": saved, "default_path": str(folders[0])})
    operator = client.operator()
    playbook = client.need(
        "/playbooks/action", {"action": "save", "if_rev": 0, "body": make_playbook(folders, spec, mark)}, operator
    )["playbook"]
    started = {"action": "run", "id": playbook["id"], "if_rev": playbook["rev"]}
    client.need("/playbooks/action", started, operator)

    del agents[workers[0]]
    for agent in agents.values():
        agent.work()
    digest = fixture_digest(spec, SEED, repository.head)
    busy = BusyRack(rack, product, spec, repository, client, agents, digest, {}, run, lead_headers, playbook, paths)
    wanted = expected_counts(spec)

    def all_there() -> bool:
        busy.counts = count_rack(client, repository.main)
        return busy.counts == wanted

    try:
        until("the rack holds the whole fixture", all_there)
    except speed.SpeedError as exc:
        short = ", ".join(f"{name} {busy.counts.get(name)} of {n}" for name, n in wanted.items() if busy.counts.get(name) != n)
        raise speed.SpeedError(f"{exc} ({short})") from exc
    return busy


def check_page(client: Client, page: Path) -> None:
    """The bridge serves the build of this checkout: its page names the build's own scripts, and gives their very bytes."""
    names = sorted(path.relative_to(page).as_posix() for path in (page / "assets").glob("*.js"))
    if not names:
        raise speed.SpeedError("the built page has no scripts")
    for name in names[:3]:
        try:
            with urllib.request.urlopen(f"{client.origin}/{name}", timeout=30) as answer:
                served = answer.read()
        except OSError as exc:
            raise speed.SpeedError(f"the bridge does not serve the built page: {exc}") from exc
        if served != (page / name).read_bytes():
            raise speed.SpeedError("the bridge serves another page than the one built from this checkout")


def check_plugins(root: Path, product: Product) -> None:
    """The rack at `root` mounts the product's own plugins. Another checkout's under this bridge would be timed as neither."""
    mounted = json.loads((root / dev_rack.SEALED_DIRS["TLDRACK_CONFIG_DIR"] / "plugins.json").read_text(encoding="utf-8"))
    foreign = [name for name in mounted["plugins"] if not dev_rack.is_inside(Path(name), product.root / "plugins")]
    if foreign or not mounted["exact"]:
        raise speed.SpeedError(f"the rack mounts plugins that are not the product's: {', '.join(foreign) or 'any'}")


def check_doubles(rack: dev_rack.Rack) -> None:
    """The processes of this rack run the double's bridge and find the double's programs first, in a pane too."""
    pid = dev_rack._listener_pid(rack.status_port)
    if pid is None or str(REVIEW_DOUBLE) not in dev_rack._command_of(pid):
        raise speed.SpeedError("the bridge that answers was not started through this checkout's doubles")
    programs = Path(rack.root) / "review-double" / "bin"
    missing = [name for name in ("claude", "codex", "gh", "ssh", "tldrack") if not os.access(programs / name, os.X_OK)]
    if missing:
        raise speed.SpeedError(f"the rack has no double of {', '.join(missing)}")


def seal_for(root: Path, product: Product) -> dev_rack.Seal:
    account = root / "claude"
    account.mkdir(exist_ok=True)
    agent = {"id": AGENT_PROFILE, "label": "INVENTED", "kind": "claude", "config_dir": str(account)}
    profiles = (dev_rack.SHELL_PROFILE, agent)
    return dev_rack.Seal(start_dir=root / REPO, profiles=profiles, isolated=True, plugins_dir=product.root / "plugins")


@contextlib.contextmanager
def busy_rack(
    product: Product, options: speed.RackOptions, spec: Spec | None = None, *, say: Callable[[str], None] = print
) -> Iterator[tuple[BusyRack, Watch]]:
    """One trial's rack, filled, and the watch over what it may not touch. `speed.sealed_rack` owns the start and the stop."""
    spec = spec or Spec()
    mark = secrets.token_hex(12)
    built: list[Repository] = []
    watches: list[Watch] = []

    def prepare(root: Path) -> dev_rack.Seal:
        watches.append(Watch(root, mark, spec))
        say(f"speed: building {spec.trees} worktrees")
        built.append(build_repository(root, spec))
        return seal_for(root, product)

    with speed.sealed_rack(replace(options, tldrack=product.argv(), prepare=prepare), say=say) as rack:
        check_doubles(rack)
        check_plugins(Path(rack.root), product)
        client = Client(rack)
        check_page(client, product.page)
        say("speed: filling the rack")
        yield fill(rack, product, built[0], spec, mark), watches[0]


# -- the traffic -----------------------------------------------------------------


class Bursts:
    """Hook traffic at a fixed pace while a `with` block runs: every `every` seconds the next `rows` rows each report a tool
    call, before and after. The pace is the clock's: a slow bridge is given the next burst late, and `late` counts it. `names`: the
    rows that work, all of them unless a case needs some to rest."""

    def __init__(
        self, busy: BusyRack, *, every: float = 0.25, rows: int = 2, names: Sequence[str] | None = None, seed: int = SEED
    ) -> None:
        self.busy, self.every, self.rows, self.names = busy, every, rows, names
        self.rng = random.Random(f"{seed}/bursts")
        self.latencies_ms: list[float] = []
        self.refused: list[str] = []
        self.late = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="speed-bursts")

    def _run(self) -> None:
        names = sorted(self.busy.agents if self.names is None else self.names)
        self.rng.shuffle(names)
        due, at = time.monotonic(), 0
        while not self._stop.is_set():
            for _ in range(self.rows):
                agent = self.busy.agents[names[at % len(names)]]
                at += 1
                before, after = tool_pair(self.rng, agent.cwd)
                for event, payload in (("PreToolUse", before), ("PostToolUse", after)):
                    began = time.perf_counter()
                    try:
                        status = agent.hook(event, payload)
                    except OSError as exc:
                        self.refused.append(f"{event}: {exc}")
                        continue
                    self.latencies_ms.append((time.perf_counter() - began) * 1000)
                    if status != 200:
                        self.refused.append(f"{event}: {status}")
            due += self.every
            wait = due - time.monotonic()
            if wait < 0:
                self.late += 1
                due = time.monotonic()
            self._stop.wait(max(wait, 0))

    def __enter__(self) -> Bursts:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(60)
        if self._thread.is_alive():
            self.refused.append("the traffic did not stop")


# -- the two launch paths ----------------------------------------------------------


def probe_agent(busy: BusyRack, session: str) -> dict[str, Any]:
    """Type a nonce at the stand-in in `session` and wait for its answer: what it wrote of when it came."""
    until(f"{session} draws its input", lambda: "\u276f" in busy.tmux("capture-pane", "-p", "-t", f"={session}:"), LAUNCH_SECONDS)
    pane = busy.client.pane(session)["X-VC-Pane"]
    nonce = secrets.token_hex(8)
    busy.tmux("send-keys", "-t", f"={session}:", "-l", f"{PROBE} {nonce}")
    busy.tmux("send-keys", "-t", f"={session}:", "Enter")
    record = busy.root / "review-double" / "probes" / f"{pane.removeprefix('%')}.jsonl"

    def acknowledged() -> dict[str, Any] | None:
        lines = record.read_text(encoding="utf-8").splitlines() if record.is_file() else []
        return next((one for one in map(json.loads, lines) if one["nonce"] == nonce), None)

    found = until(f"{session} takes a line", acknowledged, LAUNCH_SECONDS)
    until(f"{session} shows its answer", lambda: f"received {nonce}" in busy.tmux("capture-pane", "-p", "-t", f"={session}:"))
    return found


def launch_here(busy: BusyRack, session: str) -> dict[str, Any]:
    """Start the stand-in in the repository itself, as an account's chip and HERE do, and prove that it takes input."""
    busy.client.need("/spawn", {"name": session, "profile": AGENT_PROFILE, "cwd": str(busy.repository.main)})
    return probe_agent(busy, session)


def launch_tree(busy: BusyRack, branch: str) -> dict[str, Any]:
    """Start the stand-in in a new worktree, as an account's chip and a branch name do, and prove that it takes input."""
    made = busy.client.need("/plugin/worktree/create", {"branch": branch, "profile": AGENT_PROFILE})
    session, path = str(made["session"]), Path(made["path"]).expanduser()
    if not dev_rack.is_inside(path, busy.root):
        raise speed.SpeedError("the worktree plugin makes its trees outside the rack's root")
    until(f"{session} is there", lambda: session in busy.client.rows(), LAUNCH_SECONDS)
    return probe_agent(busy, session)


# -- what may not be written ---------------------------------------------------------


def operator_dirs(environ: Mapping[str, str], home: Path) -> list[Path]:
    """The operator's three tldrack directories: `bridge/tldrack/paths.py` owns the defaults and the variables."""
    defaults = {
        "TLDRACK_CONFIG_DIR": ".config/tldrack",
        "TLDRACK_STATE_DIR": ".local/state/tldrack",
        "TLDRACK_DATA_DIR": ".local/share/tldrack",
    }
    found = {home / rest for rest in defaults.values()} | {Path(environ[name]) for name in defaults if environ.get(name)}
    return sorted({path.expanduser().resolve() for path in found if path.is_dir()})


def holds(path: Path, needles: Sequence[bytes]) -> bool:
    """Does the file hold any of `needles`? Mapped, never read whole. One that is gone or empty holds none."""
    try:
        with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as body:
            return any(body.find(needle) >= 0 for needle in needles)
    except (OSError, ValueError):
        return False


def descendants(pids: Sequence[int]) -> list[int]:
    """`pids` and every process under them."""
    table = said_by(["ps", "-axo", "pid=,ppid="])
    children: dict[int, list[int]] = {}
    for line in table.splitlines():
        pid, parent = map(int, line.split())
        children.setdefault(parent, []).append(pid)
    found, todo = [], list(pids)
    while todo:
        pid = todo.pop()
        if pid not in found:
            found.append(pid)
            todo += children.get(pid, [])
    return found


def open_for_writing(pids: Sequence[int]) -> list[Path]:
    """The regular files these processes hold open for writing, by `lsof`'s own fields."""
    if not pids:
        return []
    argv = ["lsof", "-nP", "-w", "-F", "atn", "-p", ",".join(map(str, pids))]
    said = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False).stdout
    found: list[Path] = []
    access = kind = ""
    for line in said.splitlines():
        tag, value = line[:1], line[1:]
        if tag in ("p", "f"):
            access = kind = ""
        elif tag == "a":
            access = value
        elif tag == "t":
            kind = value
        elif tag == "n" and access in ("w", "u") and kind == "REG":
            found.append(Path(value))
    return found


class Watch:
    """What the fixture may not touch, as it was before the rack started (module docstring § WHAT A FOREIGN WRITE IS)."""

    def __init__(self, root: Path, mark: str, spec: Spec, *, home: Path | None = None, checkout: Path = ROOT) -> None:
        self.root, self.home, self.checkout = root.resolve(), home or Path.home(), checkout
        self.needles = [mark.encode(), os.fsencode(self.root)]
        self.branches = set(tree_names(spec))
        self.dirs = operator_dirs(os.environ, self.home)
        self.began = time.time() - 1  # a file's clock is coarse
        self.named = self._named()
        self.source = self._source()
        self.sessions = set(dev_rack.default_server_sessions())
        self.unread = 0

    def _named(self) -> set[Path]:
        """What in the operator's home is named for the fixture."""
        slug = re.sub(r"[^A-Za-z0-9]", "-", str(self.root))
        worktrees = self.home / "worktrees" / REPO
        found = {worktrees} if worktrees.exists() else set()
        return found.union(*(account.glob(f"projects/{slug}*") for account in self.home.glob(".claude*")))

    def _source(self) -> dict[str, str]:
        """This checkout: its commit, its files, and what its repository lists of the fixture."""

        def git(*arguments: str) -> str:
            return said_by(["git", "--no-optional-locks", "-C", str(self.checkout), *arguments])

        refs = {
            line
            for line in git("for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").splitlines()
            if line in self.branches
        }
        trees = [line for line in git("worktree", "list", "--porcelain").splitlines() if str(self.root) in line]
        return {
            "the commit of this checkout": git("rev-parse", "HEAD"),
            "the files of this checkout": git("status", "--porcelain", "--untracked-files=all"),
            "a branch of this repository": "\n".join(sorted(refs)),
            "a worktree of this repository": "\n".join(trees),
        }

    def held_open(self, rack: dev_rack.Rack) -> list[str]:
        """The kind of each file outside the root that a process of `rack`, which is up, holds open for writing."""
        return ["a file outside the root held open for writing" for _ in self._held(rack)]

    def foreign(self) -> list[str]:
        """The kind of each foreign write there is now: asked once the rack is stopped, so what its stop wrote counts too."""
        now = self._source()
        found = [what for what, before in self.source.items() if now[what] != before]
        found += ["a directory in the operator's home named for the fixture" for _ in self._named() - self.named]
        ours = {name for name in dev_rack.default_server_sessions() if name.startswith(PREFIX)}
        found += ["a session on the default tmux server" for _ in ours - self.sessions]
        for folder in self.dirs:
            found += ["a file of the operator's rack" for path in self._changed(folder) if holds(path, self.needles)]
        return found

    def _changed(self, folder: Path) -> Iterator[Path]:
        """The files under `folder` written since the start and small enough to read. The rest of those are counted."""
        todo = [folder]
        while todo:
            with contextlib.suppress(OSError), os.scandir(todo.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        todo.append(Path(entry.path))
                        continue
                    with contextlib.suppress(OSError):
                        found = entry.stat(follow_symlinks=False)
                        if found.st_mtime < self.began or not entry.is_file(follow_symlinks=False):
                            continue
                        if found.st_size > SCAN_MAX_BYTES:
                            self.unread += 1
                        else:
                            yield Path(entry.path)

    def _held(self, rack: dev_rack.Rack) -> list[Path]:
        env = rack.env()
        server = dev_rack._tmux(env, "display-message", "-p", "#{pid}").stdout.strip()
        heads = [pid for pid in (dev_rack.bridge_pane_pid(rack), int(server) if server.isdigit() else None) if pid]
        held = open_for_writing(descendants(heads))
        return [path for path in held if not dev_rack.is_inside(path, self.root) and not str(path).startswith("/dev/")]


# -- the case ----------------------------------------------------------------------


def run_fixture(trial: Trial) -> None:
    """Time the two calls every other case leans on, under the traffic, then start the stand-in on both launch paths. The
    numbers are for repeatability: two blocks of one product say what this machine's noise is."""
    busy = trial.busy
    with busy.bursts() as traffic:
        for _ in range(speed.WARMUP_CALLS):
            speed.get_status(busy.rack.status_port, "/snapshot")
        for _ in range(3 * P95_SAMPLES_MIN):
            began = time.perf_counter()
            status = speed.get_status(busy.rack.status_port, "/snapshot")
            took = (time.perf_counter() - began) * 1000
            if status == 200:
                trial.observe("snapshot", took)
            else:
                trial.miss("snapshot", f"answered {status}")
            time.sleep(0.05)  # a poll, not a flood: the traffic is what makes it busy
    for took in traffic.latencies_ms:
        trial.observe("hook", took)
    for why in traffic.refused:
        trial.miss("hook", why)
    trial.count("late_bursts", traffic.late)
    for launch, name in ((launch_here, f"{PREFIX}here"), (launch_tree, "speed/new-tree")):
        launch(busy, name)
        trial.count("launch_paths")


CASE = Case(
    name="fixture",
    run=run_fixture,
    metrics=(
        Metric("snapshot", "GET /snapshot, one after another, under the traffic"),
        Metric("hook", "POST /hook of a tool call, from the traffic itself", primary=False),
    ),
    counters=("late_bursts", "launch_paths"),
)
