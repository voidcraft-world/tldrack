"""Run TLDRack's local checks and report every failure. See docs/TESTING.md.

No arguments selects the full local run. Only --fix rewrites source.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import dev_rack
import quality
from projects import ROOT, find_projects, matrix
from repository_scan import CONTEXT, LABELS, show_findings
from scan_tables import BAD, GOOD, WARN, Report, badge, cell, clean

RUFF = "ruff@0.17.7"
PY = sys.executable
GUIDE = "docs/TESTING.md § Local verification"
#: What scripts/ratchet.py says of a count above its baseline: one line per file.
RISEN = ", the baseline allows "
#: Where an Android SDK sits when the shell and android/local.properties name none: Android Studio's
#: on macOS and Linux, then the Homebrew command-line tools on Apple silicon and Intel.
ANDROID_SDKS = (
    "~/Library/Android/sdk",
    "~/Android/Sdk",
    "/opt/homebrew/share/android-commandlinetools",
    "/usr/local/share/android-commandlinetools",
)
#: The JDK android/README.md names, and macOS's own finder for an installed one.
ANDROID_JDK = "21"
JAVA_HOME_FINDER = "/usr/libexec/java_home"


@dataclass(frozen=True)
class Check:
    """`needs` are programs no pinned runner fetches, looked up on PATH before the check starts.
    `after` are earlier checks whose output this one reads: it is SKIPPED once one of them fails."""

    name: str
    argv: tuple[str, ...]
    cwd: str = "."
    report: bool = False
    needs: tuple[str, ...] = ()
    after: tuple[str, ...] = ()


@dataclass(frozen=True)
class Result:
    """`note` is the one line the summary shows in place of a pointer to the diagnostics."""

    name: str
    status: str
    seconds: float
    output: str
    note: str = ""


def audit(name):
    return Check(name, (PY, "scripts/quality.py", name, "--json"), report=True)


def maintenance():
    return [audit(name) for name in ("maintenance", "prose", "suppressions")]


def weekly():
    return [audit("mutation"), audit("repeat-tests"), audit("tool-versions")]


def scans() -> list[Check]:
    return [
        audit("dependencies"),
        Check("gitleaks", (PY, "scripts/scan_secrets.py"), needs=("gitleaks",)),
        Check("repository", (PY, "scripts/repository_scan.py", "--history", "--strict-links", "--json"), report=True),
        *[
            Check(
                f"knip-{project}",
                (
                    "node_modules/.bin/knip",
                    "--directory",
                    project,
                    "--config",
                    str(ROOT / "scripts" / f"knip-{project}.json"),
                    "--include",
                    "files,exports,types,dependencies,cycles",
                    "--no-progress",
                    "--reporter",
                    "json",
                ),
                report=True,
            )
            for project in ("ui", "schemas")
        ],
    ]


def source_checks() -> list[Check]:
    return [
        Check("ruff", ("uvx", RUFF, "check", ".")),
        Check("ruff-format", ("uvx", RUFF, "format", "--check", ".")),
        Check("oxlint", ("npm", "run", "lint")),
        Check("oxlint-types", ("npm", "run", "lint:types")),
        Check("vue", ("npm", "run", "lint:vue")),
        Check("prettier", ("npm", "run", "format:check")),
        audit("workflow-lint"),
        audit("architecture"),
        *scans(),
        Check("duplicates", (PY, "scripts/duplication.py", "--strict")),
        Check("context", (PY, "scripts/context_budget.py", "--check")),
        Check("url-checks", (PY, "scripts/url_checks.py")),
    ]


def fixes() -> list[Check]:
    # Do not auto-remove Vue imports. A module can have side effects at import time.
    return [
        Check("ruff-fix", ("uvx", RUFF, "check", "--fix-only", "--no-unsafe-fixes", ".")),
        Check("ruff-layout", ("uvx", RUFF, "format", ".")),
        Check("prettier-write", ("npm", "run", "format:write")),
    ]


def plan(mode: str, project: str | None = None) -> list[list[Check]]:
    """Each batch runs in parallel. Separate writers, shared environments and the sealed rack."""
    lint = source_checks()
    if mode == "maintenance":
        return [maintenance()]
    if mode == "architecture":
        return [[audit("architecture")]]
    if mode == "weekly":
        return [weekly()]
    if mode == "deep":
        return [weekly(), [audit("type-health"), audit("android-lint")], [audit("components")], [audit("accessibility")]]
    if mode == "scans":
        return [scans()]
    if mode == "dupes":
        return [[step for step in lint if step.name == "duplicates"]]
    if mode == "source":
        return [lint]
    purity = Check("purity", (PY, "tests/test_purity.py"))
    if mode == "quick":
        return [[purity, *(step for step in lint if step.name in {"ruff", "ruff-format", "oxlint"})]]
    workflow = Check("zizmor", ("uvx", "zizmor@1.33.1", "--config", ".github/zizmor.yml", ".github/"))
    if mode == "lint":
        return [[*lint, workflow]]

    projects = matrix(find_projects())
    if project and project != "." and not any(project in paths for paths in projects.values()):
        raise ValueError(f"unknown project {project!r} (see scripts/projects.py)")
    unit = []
    if project in (None, "."):
        unit.append(Check("root", ("uvx", "--from", "pytest==9.2.0", "pytest", "-q", "tests")))
    for kind, paths in projects.items():
        for path in paths:
            if project is None or project == path:
                unit.append(Check(f"test {path}", (PY, "scripts/projects.py", "--run", path, "--kind", kind)))
    if mode == "tests" and project:
        return [unit]
    unit.append(Check("android", ("./gradlew", "testDebugUnitTest", "--no-daemon"), "android"))
    counts = Check("android-count", (PY, "scripts/ci_android.py"), after=("android",))
    if mode == "tests":
        return [unit, [counts]]

    types = [Check("mypy", (PY, "scripts/typecheck.py"))]
    types.extend(Check(f"types {path}", ("npm", "run", "typecheck", "--if-present"), path) for path in projects["node"])
    coverage = [
        Check(
            f"coverage {path}",
            (PY, "scripts/covered.py", "--run", path, "--check", *(["--routes"] if path == "bridge" else [])),
            report=True,
        )
        for paths in projects.values()
        for path in paths
    ]
    return [
        [purity, *lint, workflow, Check("osv", (PY, "scripts/ci_osv.py", "--scanner", "osv-scanner"), needs=("osv-scanner",))],
        [*maintenance(), *weekly()],
        unit,
        [counts, *types],
        [audit("android-lint"), audit("components")],
        coverage,
        [Check("install", (PY, "scripts/first_run.py", "--root", "{install}"))],
        [Check("dev-rack", (PY, "scripts/dev_rack.py", "selftest", "--tldrack", "{cli}"), after=("install",))],
        [Check("journeys", ("npm", "run", "test:e2e"), "ui", report=True)],
        [
            Check(
                "sanitize",
                ("node", "--import", "./tests/register.mjs", "--test", "tests/unit/markdown-sanitize.test.ts"),
                "ui",
                report=True,
            )
        ],
        [
            audit("axe-report"),
            Check("journey-count", (PY, "scripts/ci_journeys.py", "ran")),
            Check("journey-verdict", (PY, "scripts/ci_journeys.py", "verdict"), report=True),
        ],
        [Check("pack", (PY, "scripts/pack.py", "--skip-install", "--out", "{release}"))],
        [
            Check("size", (PY, "scripts/bundle_size.py", "--check")),
            Check("archive-drift", (PY, "scripts/architecture.py", "--archives", "{release}"), after=("pack",)),
            Check("release-install", (PY, "scripts/install_check.py", "{release}"), after=("pack",)),
        ],
    ]


def fresh_checkout(target: Path) -> None:
    """First-run needs an absent ui/dist. Copy tracked working bytes, leaving local builds alone."""
    listing = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
    for raw in listing.split(b"\0"):
        if not raw:
            continue
        path = Path(os.fsdecode(raw))
        source = ROOT / path
        if source.is_file() and not source.is_symlink():
            (target / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target / path)


def android_toolchain(env: dict[str, str], root: Path = ROOT) -> str:
    """Point Gradle at an SDK and JDK the way android/README.md does by hand, when the shell names
    neither. A worktree has no local.properties (it is never committed), so a machine that builds from
    its main checkout would fail here on the SDK alone. Returns what is missing, or an empty string."""
    properties = root / "android" / "local.properties"
    named = properties.is_file() and any(line.startswith("sdk.dir") for line in properties.read_text().splitlines())
    if not (named or env.get("ANDROID_HOME") or env.get("ANDROID_SDK_ROOT")):
        found = [sdk for sdk in map(os.path.expanduser, ANDROID_SDKS) if os.path.isdir(os.path.join(sdk, "platform-tools"))]
        if not found:
            return "No Android SDK found. Set ANDROID_HOME, or sdk.dir in android/local.properties (android/README.md)"
        env["ANDROID_HOME"] = found[0]
    if not env.get("JAVA_HOME") and os.path.exists(JAVA_HOME_FINDER):
        jdk = subprocess.run([JAVA_HOME_FINDER, "-F", "-v", ANDROID_JDK], capture_output=True, text=True, check=False)
        if jdk.returncode == 0 and jdk.stdout.strip():
            env["JAVA_HOME"] = jdk.stdout.strip()
    return ""


def execute(check: Check, temp: Path) -> Result:
    start = time.monotonic()
    cwd = ROOT / check.cwd
    missing = [tool for tool in check.needs if not shutil.which(tool)]
    if missing:
        note = f"{', '.join(missing)} not on PATH"
        return Result(check.name, "FAIL", 0, f"{note}. Install it and run again: {GUIDE}.", note)
    paths = {
        "{release}": str(temp / "release"),
        "{install}": str(temp / "install"),
        "{cli}": shlex.quote(str(temp / "install/uv-bin/tldrack")),
    }
    argv = [paths.get(arg, arg) for arg in check.argv]
    env = os.environ.copy()
    if check.name in ("journeys", "sanitize"):
        env["NODE_OPTIONS"] = (
            "--test-reporter=spec --test-reporter-destination=stdout "
            "--test-reporter=junit --test-reporter-destination=" + shlex.quote(str(temp / (check.name + ".xml")))
        )
    if check.name.startswith("journey-"):
        env.update(RESULTS=str(temp), GITHUB_STEP_SUMMARY=str(temp / (check.name + ".md")))
    if check.name == "android-count":
        env["GITHUB_STEP_SUMMARY"] = str(temp / (check.name + ".md"))
    # The lint audit reads the same toolchain from its environment and reports its own skip without one.
    if check.name in ("android", "android-lint") and (gap := android_toolchain(env)) and check.name == "android":
        return Result(check.name, "FAIL", 0, gap + ".", gap.split(".")[0])
    try:
        if check.name == "install":
            cwd = temp / "checkout"
            fresh_checkout(cwd)
        structured = check.name in quality.SCANS or check.name == "repository" or check.name.startswith("knip-")
        proc = subprocess.run(
            argv,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE if structured else subprocess.STDOUT,
            text=True,
            errors="replace",
            check=False,
        )
        if check.name in ("journeys", "sanitize"):
            (temp / (check.name + ".exit")).write_text(str(proc.returncode))
        output = proc.stdout or proc.stderr or ""
        status = "PASS" if proc.returncode == 0 else "REPORT" if check.report and proc.returncode == 1 else "FAIL"
        data = scan_data(Result(check.name, status, 0, output)) if structured else None
        if check.name in quality.SCANS and data is not None:
            status = quality.verdict(data)
            if (status == "FAIL") != bool(proc.returncode):
                return Result(check.name, "FAIL", time.monotonic() - start, "Scanner exit code disagrees with report")
        elif structured and data is None:
            status = "FAIL"
            output = proc.stderr or (output if not output.lstrip().startswith(("{", "[")) else "") or "No valid scan report."
    except (OSError, subprocess.SubprocessError) as exc:
        status, output = "FAIL", str(exc)
    return Result(check.name, status, time.monotonic() - start, output)


def scan_data(result):
    if result.name not in quality.SCANS and result.name != "repository" and not result.name.startswith("knip-"):
        return None
    try:
        data = json.loads(result.output)
    except ValueError:
        return None
    if result.name in quality.SCANS:
        if not isinstance(data, list) or not data:
            return None
        for g in data:
            if (
                not isinstance(g, dict)
                or g.get("status") not in quality.ORDER
                or not isinstance(g.get("check"), str)
                or not isinstance(g.get("note"), str)
            ):
                return None
            if not isinstance(g.get("rows"), list) or not all(
                isinstance(r, list) and len(r) == 2 and all(isinstance(v, str) for v in r) for r in g["rows"]
            ):
                return None
        return data
    if not isinstance(data, dict):
        return None
    if result.name == "repository":
        return data if "broken-link" in data and all(k in LABELS and isinstance(v, list) for k, v in data.items()) else None
    return data if isinstance(data.get("issues"), list) else None


def knip_groups(data):
    groups = {}
    labels = {
        "exports": "Exports",
        "types": "Exported types",
        "files": "Unused files",
        "cycles": "Import cycles",
        "dependencies": "Dependencies",
        "devDependencies": "Dev dependencies",
        "optionalPeerDependencies": "Optional peer dependencies",
    }
    for row in data["issues"]:
        for key, values in row.items():
            if key not in labels or not values:
                continue
            if key == "cycles":
                names = []
                for cycle in values:
                    if cycle:
                        steps = [f"{edge['name']}:{edge['line']}" if edge.get("line") else edge["name"] for edge in cycle]
                        names.append(" → ".join([*steps, cycle[0]["name"]]))
            else:
                names = [item.get("name", "") if isinstance(item, dict) else str(item) for item in values]
            groups.setdefault(labels[key], []).append((row["file"], names))
    return groups


def summary(result, data):
    if result.note:
        return result.note
    if data is not None:
        if result.name in quality.SCANS:
            n = sum(len(g["rows"]) for g in data)
            if len(data) == 1 and data[0]["note"]:
                suffix = (" · 1 finding" if n == 1 else f" · {n} findings") if n and result.status != "PASS" else ""
                return data[0]["note"] + suffix
            return f"{n} items · {len(data)} checks"
        if result.name == "repository":
            found = [rows for kind, rows in data.items() if rows and kind not in CONTEXT]
            return f"{sum(map(len, found))} findings in {len(found)} categories" if found else "No findings"
        return (
            "  ·  ".join(f"{sum(len(names) for _, names in rows)} {label.lower()}" for label, rows in knip_groups(data).items())
            or "No findings"
        )
    lines = result.output.strip().splitlines()
    if result.name == "gitleaks" and lines:
        return lines[-1].removeprefix("Gitleaks checked ")
    if result.status == "FAIL":
        return "See diagnostics" if lines else "Exited with an error"
    if result.name == "duplicates" and result.status == "PASS":
        return "No new duplicates"
    if result.name.startswith("coverage ") and (risen := sum(RISEN in line for line in lines)):
        return f"{risen} {'file' if risen == 1 else 'files'} above the baseline"
    return "See details" if result.status == "REPORT" else "—"


def show_knip(report, name, data, details):
    groups = knip_groups(data)
    totals = []
    for label in ("Unused files", "Exports", "Exported types", "Dependencies", "Import cycles"):
        groups.setdefault(label, [])
    for label, files in groups.items():
        count = sum(len(names) for _, names in files)
        files.sort(key=lambda item: (-len(item[1]), item[0]))
        row = (label, cell(count, WARN if count else GOOD), len(files))
        example = f"{report.path(files[0][0])} ({len(files[0][1])})" if files else "—"
        totals.append(row if report.narrow else (*row, example))
    headings = ("Finding", "Items", "Files")
    report.table(
        f"{name}  /  Unused code and imports", headings if report.narrow else (*headings, "Most findings"), totals, right=(1, 2)
    )
    if details:
        for label, files in groups.items():
            report.table(
                f"{name}  ·  {label}",
                ("File", "Count", "Items"),
                [(path, len(names), ", ".join(names)) for path, names in files],
                right=(1,),
            )


def show_diagnostics(report, result, verbose):
    lines = [clean(line) for line in result.output.splitlines() if line.strip()]
    if not lines:
        return
    if result.name == "gitleaks" and result.status == "FAIL":
        rows = []
        for line in lines:
            if line.startswith("Gitleaks ["):
                rule, path, number = json.loads(line.removeprefix("Gitleaks "))
                rows.append((rule, f"{path}:{number}"))
        if rows:
            report.table("Gitleaks", ("Rule", "Location"), rows, style=BAD)
            return
    if not verbose and len(lines) > 12:
        lines = [*lines[:4], f"… {len(lines) - 11} lines hidden · use --verbose …", *lines[-7:]]
    report.table("", (f"{result.name}  ·  diagnostics",), [(line,) for line in lines])


def run(batches: list[list[Check]], temp: Path, jobs: int, verbose: bool, details: bool = False) -> int:
    report = Report()
    total = sum(map(len, batches))
    start = time.monotonic()
    results = []
    with report.busy(f"Starting {total} checks…") as update, ThreadPoolExecutor(max_workers=jobs) as pool:
        for batch in batches:
            # A check that reads what an earlier one made proves nothing once that one failed: it would
            # fail on a missing file, or pass on what an older run left behind.
            broke = {r.name for r in results if r.status in ("FAIL", "SKIPPED")}
            pending = {}
            for check in batch:
                broken = [name for name in check.after if name in broke]
                if broken:
                    note = f"Not run: {', '.join(broken)} did not pass"
                    pending[pool.submit(Result, check.name, "SKIPPED", 0, "", note)] = check.name
                else:
                    pending[pool.submit(execute, check, temp)] = check.name
            order = list(pending)
            finished = {}
            update(f"{len(results)}/{total} complete  ·  {', '.join(list(pending.values())[:jobs])}")
            for future in as_completed(pending):
                pending.pop(future)
                finished[future] = future.result()
                update(f"{len(results) + len(finished)}/{total} complete  ·  {', '.join(list(pending.values())[:jobs])}")
            results.extend(finished[future] for future in order)

    failed = [r.name for r in results if r.status == "FAIL"]
    if summary_file := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(summary_file).open("a") as out:
            out.write("### Verification\n\n|Check|Result|Items|\n|---|---|---:|\n")
            for r in results:
                groups = scan_data(r) if r.name in quality.SCANS else None
                if groups:
                    out.writelines(f"|{g['check']}|{g['status']}|{len(g['rows'])}|\n" for g in groups)
                else:
                    out.write(f"|{r.name}|{r.status}|—|\n")
            out.write("\n")
    passed = sum(r.status == "PASS" for r in results)
    reports = sum(r.status in ("REPORT", "REGRESSION") for r in results)
    extra = "".join(
        f", {count} {status.lower()}" for status in ("IMPROVED", "SKIPPED") if (count := sum(r.status == status for r in results))
    )
    report.title(f"TLDRack  /  Verification  ·  {time.monotonic() - start:.1f}s")
    results.sort(key=lambda result: quality.ORDER.index(result.status))
    entries = [(r, scan_data(r)) for r in results]
    report.table(
        f"{passed} passed, {len(failed)} failed, {reports} advisory{extra}",
        ("Result", "Check", "Time", "Summary"),
        [(badge(r.status), cell(r.name, "bold"), f"{r.seconds:.1f}s", summary(r, data)) for r, data in entries],
        right=(2,),
        style=BAD if failed else WARN if reports else GOOD,
    )
    if failed:
        report.line("Failed: " + ", ".join(failed), BAD)
    for result, data in entries:
        if data is not None and result.name in quality.SCANS:
            quality.render(report, result.name, data, details or verbose)
        elif data is not None and result.name == "repository":
            show_findings(report, data, True, details or verbose)
        elif data is not None:
            show_knip(report, result.name, data, details or verbose)
        elif result.status != "PASS" or verbose:
            show_diagnostics(report, result, verbose)
    if not (details or verbose) and any(data and r.status in ("REPORT", "REGRESSION", "FAIL", "IMPROVED") for r, data in entries):
        report.line("Use --details for every file, line and symbol.", "cyan")
    return int(bool(failed))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    selector = parser.add_mutually_exclusive_group()
    for mode, description in {
        "quick": "purity, Ruff and standard Oxlint",
        "lint": "all source checks and the workflow audit",
        "source": "source checks only (the CI lint job)",
        "scans": "Gitleaks, documentation, Python, Git history, Deptry and Knip",
        "architecture": "import boundaries, cycles, shared contracts, public API and release contents",
        "maintenance": "source and documentation drift, suppressions, spelling and Markdown",
        "deep": "weekly checks plus type baseline health, Android lint, Vue coverage and accessibility",
        "weekly": "mutation, repeated tests and tool versions for scheduled CI",
        "dupes": "the three duplication scans",
        "tests": "root, project and Android unit tests",
        "all": "all local checks (default unless --fix)",
    }.items():
        selector.add_argument("--" + mode, dest="mode", action="store_const", const=mode, help=description)
    parser.add_argument("--project", help="limit --tests to one project path or . for root")
    parser.add_argument("--fix", action="store_true", help="apply safe Ruff fixes and format, then run lint")
    parser.add_argument("--list", action="store_true", help="print the plan without running anything")
    parser.add_argument("--jobs", type=int, default=2, help="parallel checks (default 2)")
    parser.add_argument("--details", action="store_true", help="show every scan finding")
    parser.add_argument("--verbose", action="store_true", help="show complete diagnostics, including passing checks")
    args = parser.parse_args(argv)
    mode = args.mode or ("lint" if args.fix else "all")
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.project is not None and (not args.project or mode != "tests"):
        parser.error("--project requires --tests and a project path")
    if args.fix and mode not in ("lint", "source", "all"):
        parser.error("--fix requires a lint or full run")
    try:
        batches = plan(mode, args.project)
    except ValueError as exc:
        parser.error(str(exc))
    if args.fix:
        batches = [[step] for step in fixes()] + batches
    if mode == "all":
        print("CodeQL and the cross-platform matrix run in GitHub Actions only.")
    if args.list:
        report = Report()
        report.title("TLDRack  /  Check plan")
        rows = [
            (number, step.name, step.cwd, shlex.join(step.argv).replace(str(ROOT) + "/", ""))
            for number, batch in enumerate(batches, 1)
            for step in batch
        ]
        report.table("", ("Batch", "Check", "Path", "Command"), rows, right=(0,))
        return 0
    # The sealed rack keeps its tmux socket under this root, and a socket path has a hard limit that
    # macOS's own temp directory already spends: owned by scripts/dev_rack.py — see the note there.
    temp = dev_rack._short_root("verify-")
    try:
        return run(batches, temp, args.jobs, args.verbose, args.details)
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
