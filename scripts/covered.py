"""Coverage of every project, held to a per-file count of missed lines that only goes down.

A missed line is a statement no test ran. `tests/coverage-baseline.json` records how many each source
file has, and a file whose count rises is named with its new count. The grain (missed lines per source
file, slack zero), what counts as source and why tests never count: owned by `docs/TESTING.md`
§ Numbers — see the note there. The baseline's shape and its flags: owned by `scripts/ratchet.py`
— see the note there.

The tools are driven the way `scripts/typecheck.py` drives mypy, with their versions written here:

- Python: `coverage run -m pytest -q` in the project, the version below, then `coverage json`. Source is
  what `typecheck.py` points mypy at (`targets`); every other top-level entry of the project is omitted.
  A project with shards (`scripts/projects.py`) runs them side by side in this one job and combines what they
  measured: a file's count is of the whole suite, and no job may read another job's files (docs/TESTING.md
  § The layout).
- Node: the project's own `test` script, run with Node's built-in coverage written as lcov. Node's
  coverage reads `.ts` by line and never counts `.vue`; only the project's own files count, so a file
  of `schemas` run by the `ui` suite is never counted twice.

**One run gives the result and the coverage.** CI runs no suite a second time to count it: its `python` and `node`
jobs run every suite through this file. `--tests` makes the run answer for the tests, with their exit code and their
time budget, and `--save` keeps what it measured; a second step of the same job judges that with `--saved`. They are
two steps because they are two kinds: a failed test is a gate, and a risen count is a report (docs/TESTING.md).

**A suite split over jobs is added up by line.** One part's count says nothing, because the other part may run the lines
it missed: a line is missed when every part missed it. Each part hands its missed lines on as a job output, a string, since
no job reads another's files (docs/TESTING.md § The layout, rule 7). A part that is not there is an error, never a count.

`--routes` also reads the bridge's route tables (`GET_ROUTES`, `POST_ROUTES` in `bridge/tldrack/main.py`)
as text and lists every route whose handler no test runs. Not named `coverage.py`: a script of that name
beside the others shadows the module.

The output is Markdown, so CI appends it to the run summary as it is; the tests' own output goes to stderr,
with one `covered-counts` line per project that a later `--from-run` reads back.

**A baseline is recorded from the gate's own run**, never from a laptop: a file's count is a fact of the
platform that measures it (Mac-only code is unrun on the Linux runner, and the reverse), so a number taken
anywhere else is a rise or a drop nobody made. `--record --from-run <id>` reads every `python (…)` and `node (…)`
job of that run through `gh`, and refuses a run whose commit differs from HEAD in anything but the
baseline itself, and one that did not measure every project: take a run of the full set (`full.yml`). A file two
logs measured differently is named, and the higher count is kept.

**A file whose count moves between runs of one tree is not judged** (`UNSTABLE`): the grain holds only
what repeats, and a count that moves on its own would fail a pull request that never touched it. Each is
held out by name with its reason, printed in every summary as `not judged: unstable`, never silently. Its
count is still measured and recorded; `--tighten` never banks it, because a low draw is luck. The fix is
in the file's tests, and the name leaves this list with it.

    python3 scripts/covered.py --check                # every project against the baseline (exit 1 on a rise)
    python3 scripts/covered.py --run bridge --check   # one project
    python3 scripts/covered.py --run bridge --routes  # the bridge, and every route whose handler no test runs
    python3 scripts/covered.py --run lab --tests --budget 240 --save F   # CI's test run: the tests' own answer
    python3 scripts/covered.py --run lab --saved F --check               # CI's report on what that run measured
    python3 scripts/covered.py --run bridge --part 1/2 --tests --save F  # one job of a suite CI splits over several
    python3 scripts/covered.py --saved F --as-output                     # that part's missed lines, as a job output
    python3 scripts/covered.py --parts --check                           # the parts in $PARTS added up, and judged
    python3 scripts/covered.py --tighten              # bank every drop into the baseline
    python3 scripts/covered.py --record               # write today's counts as they are (a rise too: say why in the commit)
    python3 scripts/covered.py --record --from-run ID # the same, from the counts a full run's jobs printed
"""

from __future__ import annotations

import argparse
import ast
import base64
import json
import os
import shlex
import subprocess
import sys
import re
import tempfile
import time
import zlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from projects import PROJECT_PYTEST, ROOT, SLOWEST, Project, Shard, over_budget, projects_at, side_by_side
from projects import find_projects as _find_projects
from ratchet import compare, load, project_parser, report, save, tighten
from typecheck import NOT_SOURCE, targets

import pack

COVERAGE = "coverage==7.18.0"
BASELINE = ROOT / "tests" / "coverage-baseline.json"
#: The bridge project and the file whose route tables `--routes` reads.
BRIDGE = ROOT / "bridge"
MAIN = BRIDGE / "tldrack" / "main.py"
ROUTE_TABLES = {"GET_ROUTES": "GET", "POST_ROUTES": "POST"}
#: Files whose count moves between runs of one tree, each with the reason: held out of judgement.
UNSTABLE = {
    "bridge/tldrack/ttyd_front.py": "20 or 22 missed lines in two runs of one tree on the Linux runner",
    "plugins/phone-link/phone_link/link_server.py": "27 or 28 missed lines in two runs of one tree on the Linux runner",
    "plugins/worktree/worktree/create.py": "13 to 18 missed lines over runs of one tree: its tests reach the real tmux server",
}
#: The line each run leaves in its log for `--from-run`: `covered-counts <project> <json>`.
COUNTS_LINE = re.compile(r"covered-counts (?P<project>\S+) (?P<tallies>\{.*\})\s*$")
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
#: The jobs that measured coverage, by name: `python (lab)` of a `ci` run, `gate / python (lab)` of a full one, and the
#: `coverage` job that adds up a suite split over several.
COVERAGE_JOBS = re.compile(r"(?:.* / )?(?:(?:python|node) \(.+\)|coverage)")
#: The flags that turn a plain `node --test` run into one that also writes lcov to a file.
NODE_COVERAGE = ("--experimental-test-coverage", "--test-reporter=dot", "--test-reporter-destination=stdout")


class Tally(NamedTuple):
    """One source file: its measured lines, and how many of them no test ran."""

    lines: int
    missed: int


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    handler: str
    ran: bool


@dataclass(frozen=True)
class Suite:
    """One run of a project's suite: what it measured, the exit code of its tests and how long they took."""

    tallies: dict[str, Tally]
    code: int
    seconds: float
    routes: list[Route] | None = None
    missed: dict[str, list[int]] | None = None
    """Which lines, for a suite that is one part of several."""


# ── Python ───────────────────────────────────────────────────────────────────────────────────────


def warn_test_exit(project: str, code: int) -> None:
    if code:
        print(f"covered: {project}: its tests exited {code}; the counts below are of that run", file=sys.stderr)


def run_shards(
    project: Path, tool: Sequence[str], flags: Sequence[str], data: Path, slowest: int = 0, part: Shard | None = None
) -> tuple[int, float]:
    """The project's suite under `coverage run`, its shards side by side, and what each measured combined in `data`.
    Returns the tests' exit code, the first that is not 0, and their seconds."""
    whole = Project("python", project)
    rel = whole.rel(ROOT)
    report_slowest = [f"--durations={slowest}"] if slowest else []
    runs = [
        (
            str(shard or rel),
            [*tool, "run", *flags, "-m", *PROJECT_PYTEST, *report_slowest],
            {"COVERAGE_FILE": str(data.with_name(f"{data.name}-{shard.index if shard else 0}")), **(shard.env if shard else {})},
        )
        for shard in whole.shards(part) or [None]
    ]
    began = time.monotonic()
    codes = side_by_side(runs, project, os.environ, sys.stderr)
    took = time.monotonic() - began
    for (label, _, _), code in zip(runs, codes, strict=True):
        warn_test_exit(rel if label == rel else f"{rel} {label}", code)
    parts = [own["COVERAGE_FILE"] for _, _, own in runs if Path(own["COVERAGE_FILE"]).is_file()]
    if len(parts) != len(runs):
        raise RuntimeError(f"{rel}: {len(runs) - len(parts)} of {len(runs)} runs left no coverage data")
    env = _env({"COVERAGE_FILE": str(data)})
    if subprocess.run([*tool, "combine", "-q", *parts], cwd=project, env=env, stdout=sys.stderr, check=False).returncode:
        raise RuntimeError(f"{rel}: coverage could not combine its {len(parts)} runs")
    return next((code for code in codes if code), 0), took


def python_report(project: Path, slowest: int = 0, part: Shard | None = None) -> tuple[dict, int, float]:
    """Run the project's suite under coverage: `coverage json`'s report, the tests' exit code and their seconds."""
    rel = project.relative_to(ROOT).as_posix()
    sources = set(targets(project))
    omit = [f"{entry.name}/*" if entry.is_dir() else entry.name for entry in project.iterdir() if entry.name not in sources]
    # The interpreter its tests run on: a project tested at its floor is measured there, by the same run.
    floor = Project("python", project).python_floor()
    with tempfile.TemporaryDirectory(prefix="covered-") as scratch:
        data, out = Path(scratch) / "data", Path(scratch) / "report.json"
        env = {"COVERAGE_FILE": str(data)}
        tool = ["uv", "run", "--quiet", *(["--python", floor] if floor else []), "--with", COVERAGE, "coverage"]
        code, took = run_shards(project, tool, ["--source=.", f"--omit={','.join(omit)}"], data, slowest, part)
        made = subprocess.run([*tool, "json", "-q", "-o", str(out)], cwd=project, env=_env(env), stdout=sys.stderr, check=False)
        if made.returncode != 0 or not out.is_file():
            raise RuntimeError(f"{rel}: coverage wrote no report")
        return json.loads(out.read_text()), code, took


def parse_python(report: Mapping, prefix: str) -> dict[str, Tally]:
    """`coverage json`'s report as `{file: Tally}`, each file named from the repository root."""
    tallies = {}
    for name, entry in report.get("files", {}).items():
        if name.startswith("/") or name.startswith(".."):
            continue
        summary = entry["summary"]
        tallies[f"{prefix}/{name}"] = Tally(summary["num_statements"], summary["missing_lines"])
    return tallies


def missed_lines(report: Mapping, tallies: Mapping[str, Tally], prefix: str) -> dict[str, list[int]]:
    """Which lines no test ran, of each file `parse_python` counts."""
    return {name: list(report["files"][name.removeprefix(f"{prefix}/")]["missing_lines"]) for name in tallies}


def run_python(project: Path, slowest: int = 0, with_routes: bool = False, part: Shard | None = None) -> Suite:
    raw, code, took = python_report(project, slowest, part)
    route_list = None
    if with_routes:
        entry = raw.get("files", {}).get(MAIN.relative_to(BRIDGE).as_posix(), {})
        route_list = routes(entry, MAIN.read_text(), package_root=BRIDGE)
    rel = project.relative_to(ROOT).as_posix()
    tallies = parse_python(raw, rel)
    return Suite(tallies, code, took, route_list, missed_lines(raw, tallies, rel) if part else None)


# ── Node ─────────────────────────────────────────────────────────────────────────────────────────


def node_command(project: Path, lcov: Path) -> list[str]:
    """The project's own `test` script with Node's coverage turned on and written to `lcov`.

    Only a script that is one `node` command can be widened this way; anything else is refused, so a
    project that moves to another runner is a change to this file, never a silent zero."""
    script = json.loads((project / "package.json").read_text()).get("scripts", {}).get("test")
    words = shlex.split(script) if isinstance(script, str) else []
    if not words or words[0] != "node" or any(word in {"&&", "||", ";", "|"} for word in words):
        raise RuntimeError(f"{project.name}: its test script is not one node command: {script!r}")
    return ["node", *NODE_COVERAGE, "--test-reporter=lcov", f"--test-reporter-destination={lcov}", *words[1:]]


def parse_lcov(text: str, project: Path) -> dict[str, Tally]:
    """An lcov report as `{file: Tally}`: only the project's own source files, each named from the
    repository root. A line counts once, however many records name it."""
    project = project.resolve()
    prefix = project.relative_to(ROOT).as_posix()
    seen: dict[str, dict[int, bool]] = {}
    current: dict[int, bool] | None = None
    for line in text.splitlines():
        if line.startswith("SF:"):
            current = _own_file(project, prefix, line[3:], seen)
        elif line.startswith("DA:") and current is not None:
            number, hits = line[3:].split(",")[:2]
            current[int(number)] = current.get(int(number), False) or int(hits) > 0
        elif line == "end_of_record":
            current = None
    return {name: Tally(len(lines), sum(not ran for ran in lines.values())) for name, lines in seen.items()}


def _own_file(project: Path, prefix: str, named: str, seen: dict[str, dict[int, bool]]) -> dict[int, bool] | None:
    path = (project / named).resolve()
    if project not in path.parents:
        return None
    rel = path.relative_to(project)
    if rel.parts[0] in NOT_SOURCE or rel.parts[0].startswith("."):
        return None
    return seen.setdefault(f"{prefix}/{rel.as_posix()}", {})


def run_node(project: Path) -> Suite:
    with tempfile.TemporaryDirectory(prefix="covered-") as scratch:
        lcov = Path(scratch) / "lcov.info"
        began = time.monotonic()
        tests = subprocess.run(node_command(project, lcov), cwd=project, stdout=sys.stderr, check=False)
        took = time.monotonic() - began
        warn_test_exit(project.name, tests.returncode)
        if not lcov.is_file():
            raise RuntimeError(f"{project.name}: node wrote no coverage")
        return Suite(parse_lcov(lcov.read_text(), project), tests.returncode, took)


# ── Routes ───────────────────────────────────────────────────────────────────────────────────────


def routes(report: Mapping, source: str, package_root: Path | None = None) -> list[Route]:
    """Every path of the route tables in `source`, marked by whether any line of its handler ran.

    `report` is `coverage json`'s entry for that file (its `executed_lines`). A table entry is a plain
    `"path": "handler"` pair or a `**{f"…{verb}": "handler" for verb in VERBS}` comprehension, whose
    `VERBS` is a literal, a constant of `source`, or one imported from a module below `package_root`.
    A handler is a function of `source`; its `def` line runs when the class is built, so only its body
    counts."""
    tree = ast.parse(source)
    executed = set(report.get("executed_lines", ()))
    bodies = {
        node.name: range(node.body[0].lineno, (node.end_lineno or node.body[0].lineno) + 1)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Dict):
            continue
        method = next((ROUTE_TABLES[t.id] for t in node.targets if isinstance(t, ast.Name) and t.id in ROUTE_TABLES), None)
        if method is None:
            continue
        for path, handler in _table(node.value, tree, package_root):
            if handler not in bodies:
                raise ValueError(f"{method} {path}: its handler {handler} is not a function of this file")
            found.append(Route(method, path, handler, any(line in executed for line in bodies[handler])))
    if not found:
        raise ValueError("no route table found")
    return found


def _table(table: ast.Dict, tree: ast.Module, package_root: Path | None) -> Iterable[tuple[str, str]]:
    for key, value in zip(table.keys, table.values, strict=True):
        if key is not None:
            yield ast.literal_eval(key), ast.literal_eval(value)
            continue
        if not isinstance(value, ast.DictComp) or len(value.generators) != 1:
            raise ValueError(f"line {value.lineno}: a spread in a route table must be one dict comprehension")
        loop = value.generators[0]
        if not isinstance(loop.target, ast.Name):
            raise ValueError(f"line {value.lineno}: a route comprehension loops over one name")
        handler = ast.literal_eval(value.value)
        for item in _strings(loop.iter, tree, package_root):
            yield _render(value.key, loop.target.id, item), handler


def _render(template: ast.expr, name: str, item: str) -> str:
    """The path an f-string key makes for one `item` of the loop over `name`."""
    if isinstance(template, ast.Constant):
        return str(template.value)
    if not isinstance(template, ast.JoinedStr):
        raise ValueError(f"line {template.lineno}: a route key is a string or an f-string")
    parts = []
    for part in template.values:
        if isinstance(part, ast.Constant):
            parts.append(str(part.value))
        elif isinstance(part, ast.FormattedValue) and isinstance(part.value, ast.Name) and part.value.id == name:
            parts.append(item)
        else:
            raise ValueError(f"line {template.lineno}: a route key may name only its loop's variable")
    return "".join(parts)


def _strings(node: ast.expr, tree: ast.Module, package_root: Path | None) -> list[str]:
    """The strings a route loop iterates: a literal, or a module constant found by name."""
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return [ast.literal_eval(item) for item in node.elts]
    if not isinstance(node, ast.Name):
        raise ValueError(f"line {node.lineno}: a route loop iterates a literal or a name")
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and any(isinstance(t, ast.Name) and t.id == node.id for t in statement.targets):
            return _strings(statement.value, tree, package_root)
        if isinstance(statement, ast.ImportFrom) and statement.module and package_root is not None:
            for alias in statement.names:
                if (alias.asname or alias.name) == node.id:
                    module = package_root / Path(*statement.module.split("."))
                    path = module.with_suffix(".py") if module.with_suffix(".py").is_file() else module / "__init__.py"
                    other = ast.parse(path.read_text())
                    return _strings(ast.Name(id=alias.name, lineno=node.lineno), other, package_root)
    raise ValueError(f"line {node.lineno}: {node.id} is neither a constant of this file nor one it imports")


# ── A run's counts ──────────────────────────────────────────────────────────────────────────────


def counts_line(project: str, tallies: Mapping[str, Tally]) -> str:
    """One project's tallies as the one line its log keeps for `--from-run`."""
    return f"covered-counts {project} {json.dumps({name: list(t) for name, t in sorted(tallies.items())}, separators=(',', ':'))}"


def parse_logs(logs: Iterable[str]) -> tuple[dict[str, dict[str, Tally]], dict[str, list[int]]]:
    """`(measured, unstable)` from job logs: every project's tallies, and each file two logs measured
    differently (a project measured twice) with every count it got. The higher count is kept."""
    measured: dict[str, dict[str, Tally]] = {}
    seen: dict[str, set[int]] = {}
    for log in logs:
        for line in ANSI.sub("", log).splitlines():
            match = COUNTS_LINE.search(line)
            if match is None:
                continue
            tallies = measured.setdefault(match["project"], {})
            for name, (lines, missed) in json.loads(match["tallies"]).items():
                seen.setdefault(name, set()).add(missed)
                if name not in tallies or missed > tallies[name].missed:
                    tallies[name] = Tally(lines, missed)
    unstable = {name: sorted(counts) for name, counts in seen.items() if len(counts) > 1}
    return measured, unstable


def run_logs(run: str) -> list[str]:
    """The logs of every job of a run that measured coverage, after checking that the run measured this tree."""
    sha = _gh("api", f"repos/{pack.REPO_SLUG}/actions/runs/{run}", "--jq", ".head_sha").strip()
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    if sha != head:
        moved = subprocess.run(["git", "diff", "--name-only", sha, head], cwd=ROOT, capture_output=True, text=True, check=False)
        if moved.returncode != 0:
            raise RuntimeError(f"run {run} measured {sha[:12]}, which this checkout does not hold")
        other = sorted(set(moved.stdout.split()) - {BASELINE.relative_to(ROOT).as_posix()})
        if other:
            raise RuntimeError(f"run {run} measured {sha[:12]}, and HEAD differs from it in {', '.join(other[:5])}")
    # One compact object per line, whatever the page count.
    listing = _gh(
        "api", "--paginate", f"repos/{pack.REPO_SLUG}/actions/runs/{run}/jobs", "--jq", ".jobs[] | {id, name, conclusion}"
    )
    jobs = [json.loads(line) for line in listing.splitlines() if line.strip()]
    mine = [job for job in jobs if COVERAGE_JOBS.fullmatch(job["name"])]
    if not mine or any(job["conclusion"] != "success" for job in mine):
        raise RuntimeError(f"run {run}: its test jobs did not all pass: {[(j['name'], j['conclusion']) for j in mine]}")
    # A job log carries the runner's colour codes, which `gh` passes on only when told to.
    return [_gh("api", "--allow-escape-sequences", f"repos/{pack.REPO_SLUG}/actions/jobs/{job['id']}/logs") for job in mine]


def _gh(*args: str) -> str:
    result = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"gh {args[1] if len(args) > 1 else ''}: {result.stderr.strip()[:300]}")
    return result.stdout


# ── Report ───────────────────────────────────────────────────────────────────────────────────────


def summary(
    measured: Mapping[str, Mapping[str, Tally]],
    baseline: Mapping[str, float],
    risen: Sequence[str] = (),
    dropped: Sequence[str] = (),
    route_list: Sequence[Route] | None = None,
    held: Mapping[str, str] | None = None,
) -> str:
    """The run summary in Markdown: one row per project (files, lines, uncovered), every file that rose
    against the baseline with its count, every file not judged and why, and the routes whose handler no
    test runs."""
    lines = [
        "### Coverage: missed lines per source file",
        "",
        "| project | files | lines | uncovered | risen |",
        "|---|--:|--:|--:|--:|",
    ]
    for project, tallies in measured.items():
        mine = [name for name in risen if name.startswith(f"{project}/")]
        lines.append(
            f"| {project} | {len(tallies)} | {sum(t.lines for t in tallies.values())} | "
            f"{sum(t.missed for t in tallies.values())} | {len(mine)} |"
        )
    counts = {name: tally.missed for tallies in measured.values() for name, tally in tallies.items()}
    said = report(risen, dropped, counts, baseline, name="covered", unit="missed lines", keys="files")
    if said:
        lines += ["", "**Against the baseline**", "", "```", said, "```"]
    if held:
        lines += ["", "**Not judged: unstable**", ""]
        lines += [
            f"- `{name}`: {counts.get(name, 0)} missed lines, the baseline holds {baseline.get(name, 0):g}. {why}"
            for name, why in sorted(held.items())
        ]
    if route_list is not None:
        untested = [route for route in route_list if not route.ran]
        lines += ["", f"**Routes whose handler no test runs** ({len(untested)} of {len(route_list)})", ""]
        lines += [f"- `{route.method} {route.path}` ({route.handler})" for route in untested] or ["- none"]
    return "\n".join(lines)


# ── Main ─────────────────────────────────────────────────────────────────────────────────────────


def find_projects() -> list[Project]:
    """Every project that has tests: a project with none (a pinned environment) measures nothing."""
    return [project for project in _find_projects() if project.has_tests()]


def measure(project: Project, slowest: int = 0, with_routes: bool = False, part: Shard | None = None) -> Suite:
    if project.kind == "python":
        return run_python(project.path, slowest, with_routes, part)
    if part:
        raise ValueError(f"{project.rel()}: only a Python project runs in parts")
    return run_node(project.path)


def save_measured(
    path: Path,
    measured: Mapping[str, Mapping[str, Tally]],
    route_list: Sequence[Route] | None,
    part: Shard | None = None,
    missed: Mapping[str, Sequence[int]] | None = None,
) -> None:
    """What a `--tests` run measured, for the step after it. Its job's own file, never another job's."""
    path.parent.mkdir(parents=True, exist_ok=True)
    listed = None if route_list is None else [[r.method, r.path, r.handler, r.ran] for r in route_list]
    own = {"part": str(part), "missed": missed} if part else {}
    path.write_text(json.dumps({"measured": measured, "routes": listed, **own}))


def as_output(path: Path) -> str:
    """One part as the line `$GITHUB_OUTPUT` takes. Packed: it is read back from one variable, and Linux holds a
    variable to 128 KiB."""
    text = path.read_text()
    part = Shard.parse(json.loads(text)["part"])
    return f"part_{part.index}={base64.b64encode(zlib.compress(text.encode(), 9)).decode()}"


def add_up(outputs: Mapping[str, str]) -> tuple[dict[str, dict[str, Tally]], list[Route] | None]:
    """Every part of one suite as the run it would have been (module note)."""
    parts = [json.loads(zlib.decompress(base64.b64decode(value))) for _, value in sorted(outputs.items()) if value]
    came = sorted(Shard.parse(part["part"]) for part in parts)
    if not came or came != [Shard(index, came[0].count) for index in range(1, came[0].count + 1)]:
        raise ValueError(f"the parts that came are {', '.join(map(str, came)) or 'none'}")
    if len(projects := {name for part in parts for name in part["measured"]}) != 1:
        raise ValueError(f"the parts are of {', '.join(sorted(projects))}, and one suite is added up")
    (project,) = projects
    lines: dict[str, int] = {}
    missed: dict[str, set[int]] = {}
    for part in parts:
        for name, (count, _) in part["measured"][project].items():
            here = set(part["missed"][name])
            missed[name] = missed[name] & here if name in missed else here
            lines[name] = max(count, lines.get(name, 0))
    ran: dict[tuple[str, str, str], bool] = {}
    for part in parts:
        for *route, hit in part["routes"] or []:
            ran[tuple(route)] = ran.get(tuple(route), False) or hit
    routed = [Route(*route, hit) for route, hit in ran.items()] if any(part["routes"] is not None for part in parts) else None
    return {project: {name: Tally(lines[name], len(gone)) for name, gone in missed.items()}}, routed


def load_measured(path: Path) -> tuple[dict[str, dict[str, Tally]], list[Route] | None]:
    kept = json.loads(path.read_text())
    if "part" in kept:
        raise ValueError(f"part {kept['part']} of a suite is judged with the others, by --parts")
    measured = {project: {name: Tally(*t) for name, t in tallies.items()} for project, tallies in kept["measured"].items()}
    return measured, None if kept["routes"] is None else [Route(*route) for route in kept["routes"]]


def main(argv: list[str] | None = None) -> int:
    parser = project_parser(__doc__.splitlines()[0])
    parser.add_argument(
        "--routes", action="store_true", help="measure the bridge and list every route whose handler no test runs"
    )
    parser.add_argument("--check", action="store_true", help="exit 1 when a file's missed lines rise over the baseline")
    parser.add_argument("--from-run", metavar="ID", help="take the counts a full run's test jobs printed, measure nothing")
    parser.add_argument("--tests", action="store_true", help="answer for the tests: exit with their code, and judge no count")
    parser.add_argument("--budget", type=float, metavar="SECONDS", help="with --tests: fail a suite that takes longer")
    parser.add_argument("--save", type=Path, metavar="FILE", help="with --tests: keep what was measured, for --saved")
    parser.add_argument("--saved", type=Path, metavar="FILE", help="judge what a --tests run kept, and run nothing")
    parser.add_argument("--part", type=Shard.parse, metavar="K/N", help="with --run and --tests: that job of a split suite")
    parser.add_argument("--as-output", action="store_true", help="with --saved: print a part as its job's output")
    parser.add_argument("--parts", action="store_true", help="judge a split suite from its parts in $PARTS, and run nothing")
    args = parser.parse_args(argv)
    if args.part and not (args.run and args.tests and args.save):
        parser.error("--part goes with --run, --tests and --save: one part's count is no answer by itself")
    if args.parts:
        try:
            measured, route_list = add_up(json.loads(os.environ["PARTS"]))
        except (ValueError, KeyError, TypeError, zlib.error) as error:
            print(f"covered: $PARTS does not hold every part of a suite ({error})", file=sys.stderr)
            return 2
        for project, tallies in measured.items():
            print(counts_line(project, tallies), file=sys.stderr)
        return judge(args, measured, route_list)
    if args.tests and (args.check or args.tighten or args.record or args.saved):
        parser.error("--tests judges no count: save it, and judge it with --saved")
    if args.saved:
        try:
            if args.as_output:
                print(as_output(args.saved))
                return 0
            return judge(args, *load_measured(args.saved))
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"covered: {args.saved}: the test run kept nothing to judge ({error})", file=sys.stderr)
            return 2
    if args.from_run:
        if args.run or args.routes:
            parser.error("--from-run takes every project of the run: drop --run and --routes")
        return from_run(args)
    if args.run:
        chosen = projects_at(args.run.resolve())
        if not chosen:
            parser.error(f"{args.run}: not a project")
    elif args.routes:
        chosen = [project for project in projects_at(BRIDGE) if project.kind == "python"]
    else:
        chosen = find_projects()
    measured: dict[str, dict[str, Tally]] = {}
    route_list = None
    missed: dict[str, list[int]] = {}
    failed = 0
    try:
        for project in chosen:
            with_routes = args.routes and project.path == BRIDGE and project.kind == "python"
            suite = measure(project, SLOWEST if args.budget else 0, with_routes, args.part)
            route_list = suite.routes if with_routes else route_list
            # A directory with both manifests is one project per kind: its files are one table row.
            measured.setdefault(project.rel(), {}).update(suite.tallies)
            missed.update(suite.missed or {})
            if not args.part:  # a part's count is not the suite's: `--from-run` must not find it in a log
                print(counts_line(project.rel(), measured[project.rel()]), file=sys.stderr)
            named = project.rel() + (f" {args.part}" if args.part else "")
            late = args.budget is not None and over_budget(named, suite.seconds, args.budget)
            failed = failed or suite.code or int(late)
    except (RuntimeError, ValueError, OSError) as error:
        print(f"covered: {error}", file=sys.stderr)
        return 2
    if args.routes and route_list is None:
        parser.error("--routes measures the bridge: drop --run, or name bridge")
    if args.tests:
        if args.save:
            save_measured(args.save, measured, route_list, args.part, missed)
        return failed
    return judge(args, measured, route_list)


def from_run(args: argparse.Namespace) -> int:
    try:
        measured, unstable = parse_logs(run_logs(args.from_run))
    except (RuntimeError, ValueError, OSError) as error:
        print(f"covered: {error}", file=sys.stderr)
        return 2
    missing = sorted({project.rel() for project in find_projects()} - set(measured))
    if missing:
        print(f"covered: run {args.from_run} measured no {', '.join(missing)}", file=sys.stderr)
        return 2
    for name, counts in sorted(unstable.items()):
        print(f"covered: {name} is not stable: one run's jobs gave {' and '.join(map(str, counts))} missed lines")
    return judge(args, measured, None)


def judge(args: argparse.Namespace, measured: dict[str, dict[str, Tally]], route_list: list[Route] | None) -> int:
    """Compare, bank or record the measured counts, print the summary, and say how the run ended."""
    counts = {name: tally.missed for tallies in measured.values() for name, tally in tallies.items()}
    inside = tuple(f"{rel}/" for rel in measured)
    baseline = load(BASELINE)
    scoped = {name: allowed for name, allowed in baseline.items() if name.startswith(inside)}
    held = {name: why for name, why in UNSTABLE.items() if name.startswith(inside)}
    judged = {name: count for name, count in counts.items() if name not in held}
    judged_scoped = {name: allowed for name, allowed in scoped.items() if name not in held}
    risen, dropped = compare(judged, judged_scoped)
    if args.tighten or args.record:
        kept = {name: allowed for name, allowed in baseline.items() if not name.startswith(inside)}
        if args.record:
            kept.update({name: count for name, count in counts.items() if count})
        else:
            kept.update({name: allowed for name, allowed in scoped.items() if name in held})
            kept.update(tighten(judged, judged_scoped))
        save(BASELINE, kept)
        print(f"covered: baseline is {sum(kept.values())} missed lines in {len(kept)} files\n")
        if args.record:
            risen, dropped, scoped = [], [], {name: allowed for name, allowed in kept.items() if name.startswith(inside)}
    print(summary(measured, scoped, risen, [] if args.tighten else dropped, route_list, held))
    return 1 if args.check and risen else 0


def _env(extra: Mapping[str, str]) -> dict[str, str]:
    return {**os.environ, **extra}


if __name__ == "__main__":
    sys.exit(main())
