"""Coverage of every project, held to a per-file count of missed lines that only goes down.

A missed line is a statement no test ran. `tests/coverage-baseline.json` records how many each source
file has, and a file whose count rises is named with its new count. The grain (missed lines per source
file, slack zero), what counts as source and why tests never count: owned by `docs/TESTING.md`
§ Numbers — see the note there. The baseline's shape and its flags: owned by `scripts/ratchet.py`
— see the note there.

The tools are driven the way `scripts/typecheck.py` drives mypy, with their versions written here:

- Python: `coverage run -m pytest -q` in the project, the version below, then `coverage json`. Source is
  what `typecheck.py` points mypy at (`targets`); every other top-level entry of the project is omitted.
- Node: the project's own `test` script, run with Node's built-in coverage written as lcov. Node's
  coverage reads `.ts` by line and never counts `.vue`; only the project's own files count, so a file
  of `schemas` run by the `ui` suite is never counted twice.

`--routes` also reads the bridge's route tables (`GET_ROUTES`, `POST_ROUTES` in `bridge/tldrack/main.py`)
as text and lists every route whose handler no test runs. Not named `coverage.py`: a script of that name
beside the others shadows the module.

The output is Markdown, so CI appends it to the run summary as it is; the tests' own output goes to stderr.

    python3 scripts/covered.py --check                # every project against the baseline (exit 1 on a rise)
    python3 scripts/covered.py --run bridge --check   # one project (CI's matrix)
    python3 scripts/covered.py --routes               # the bridge, and every route whose handler no test runs
    python3 scripts/covered.py --tighten              # bank every drop into the baseline
    python3 scripts/covered.py --record               # write today's counts as they are (a rise too: say why in the commit)
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from projects import ROOT, Project, projects_at  # noqa: E402
from projects import find_projects as _find_projects  # noqa: E402
from ratchet import add_flags, compare, load, report, save, tighten  # noqa: E402
from typecheck import NOT_SOURCE, targets  # noqa: E402

COVERAGE = "coverage==7.18.0"
BASELINE = ROOT / "tests" / "coverage-baseline.json"
#: The bridge project and the file whose route tables `--routes` reads.
BRIDGE = ROOT / "bridge"
MAIN = BRIDGE / "tldrack" / "main.py"
ROUTE_TABLES = {"GET_ROUTES": "GET", "POST_ROUTES": "POST"}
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


# ── Python ───────────────────────────────────────────────────────────────────────────────────────


def python_report(project: Path) -> dict:
    """Run the project's suite under coverage and return `coverage json`'s report."""
    rel = project.relative_to(ROOT).as_posix()
    sources = set(targets(project))
    omit = [f"{entry.name}/*" if entry.is_dir() else entry.name for entry in project.iterdir() if entry.name not in sources]
    with tempfile.TemporaryDirectory(prefix="covered-") as scratch:
        data, out = Path(scratch) / "data", Path(scratch) / "report.json"
        env = {"COVERAGE_FILE": str(data)}
        tool = ["uv", "run", "--quiet", "--with", COVERAGE, "coverage"]
        tests = subprocess.run(
            [*tool, "run", "--source=.", f"--omit={','.join(omit)}", "-m", "pytest", "-q"],
            cwd=project,
            env=_env(env),
            stdout=sys.stderr,
            check=False,
        )
        if tests.returncode != 0:
            print(f"covered: {rel}: its tests exited {tests.returncode}; the counts below are of that run", file=sys.stderr)
        made = subprocess.run([*tool, "json", "-q", "-o", str(out)], cwd=project, env=_env(env), stdout=sys.stderr, check=False)
        if made.returncode != 0 or not out.is_file():
            raise RuntimeError(f"{rel}: coverage wrote no report")
        return json.loads(out.read_text())


def parse_python(report: Mapping, prefix: str) -> dict[str, Tally]:
    """`coverage json`'s report as `{file: Tally}`, each file named from the repository root."""
    tallies = {}
    for name, entry in report.get("files", {}).items():
        if name.startswith("/") or name.startswith(".."):
            continue
        summary = entry["summary"]
        tallies[f"{prefix}/{name}"] = Tally(summary["num_statements"], summary["missing_lines"])
    return tallies


def run_python(project: Path) -> dict[str, Tally]:
    return parse_python(python_report(project), project.relative_to(ROOT).as_posix())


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


def run_node(project: Path) -> dict[str, Tally]:
    with tempfile.TemporaryDirectory(prefix="covered-") as scratch:
        lcov = Path(scratch) / "lcov.info"
        tests = subprocess.run(node_command(project, lcov), cwd=project, stdout=sys.stderr, check=False)
        if tests.returncode != 0:
            print(
                f"covered: {project.name}: its tests exited {tests.returncode}; the counts below are of that run", file=sys.stderr
            )
        if not lcov.is_file():
            raise RuntimeError(f"{project.name}: node wrote no coverage")
        return parse_lcov(lcov.read_text(), project)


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


# ── Report ───────────────────────────────────────────────────────────────────────────────────────


def summary(
    measured: Mapping[str, Mapping[str, Tally]],
    baseline: Mapping[str, float],
    risen: Sequence[str] = (),
    dropped: Sequence[str] = (),
    route_list: Sequence[Route] | None = None,
) -> str:
    """The run summary in Markdown: one row per project (files, lines, uncovered), every file that rose
    against the baseline with its count, and the routes whose handler no test runs."""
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
    if route_list is not None:
        untested = [route for route in route_list if not route.ran]
        lines += ["", f"**Routes whose handler no test runs** ({len(untested)} of {len(route_list)})", ""]
        lines += [f"- `{route.method} {route.path}` ({route.handler})" for route in untested] or ["- none"]
    return "\n".join(lines)


# ── Main ─────────────────────────────────────────────────────────────────────────────────────────


def find_projects() -> list[Project]:
    """Every project that has tests: a project with none (a pinned environment) measures nothing."""
    return [project for project in _find_projects() if project.has_tests()]


def measure(project: Project) -> dict[str, Tally]:
    return run_python(project.path) if project.kind == "python" else run_node(project.path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", type=Path, metavar="DIR", help="measure only the project at DIR")
    parser.add_argument(
        "--routes", action="store_true", help="measure the bridge and list every route whose handler no test runs"
    )
    parser.add_argument("--check", action="store_true", help="exit 1 when a file's missed lines rise over the baseline")
    add_flags(parser)
    args = parser.parse_args(argv)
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
    try:
        for project in chosen:
            if args.routes and project.path == BRIDGE and project.kind == "python":
                raw = python_report(project.path)
                measured.setdefault(project.rel(), {}).update(parse_python(raw, project.rel()))
                entry = raw.get("files", {}).get(MAIN.relative_to(BRIDGE).as_posix(), {})
                route_list = routes(entry, MAIN.read_text(), package_root=BRIDGE)
            else:
                # A directory with both manifests is one project per kind: its files are one table row.
                measured.setdefault(project.rel(), {}).update(measure(project))
    except (RuntimeError, ValueError, OSError) as error:
        print(f"covered: {error}", file=sys.stderr)
        return 2
    if args.routes and route_list is None:
        parser.error("--routes measures the bridge: drop --run, or name bridge")
    counts = {name: tally.missed for tallies in measured.values() for name, tally in tallies.items()}
    inside = tuple(f"{rel}/" for rel in measured)
    baseline = load(BASELINE)
    scoped = {name: allowed for name, allowed in baseline.items() if name.startswith(inside)}
    risen, dropped = compare(counts, scoped)
    if args.tighten or args.record:
        kept = {name: allowed for name, allowed in baseline.items() if not name.startswith(inside)}
        kept.update({name: count for name, count in counts.items() if count} if args.record else tighten(counts, scoped))
        save(BASELINE, kept)
        print(f"covered: baseline is {sum(kept.values())} missed lines in {len(kept)} files\n")
        if args.record:
            risen, dropped, scoped = [], [], {name: allowed for name, allowed in kept.items() if name.startswith(inside)}
    print(summary(measured, scoped, risen, [] if args.tighten else dropped, route_list))
    return 1 if args.check and risen else 0


def _env(extra: Mapping[str, str]) -> dict[str, str]:
    return {**os.environ, **extra}


if __name__ == "__main__":
    sys.exit(main())
