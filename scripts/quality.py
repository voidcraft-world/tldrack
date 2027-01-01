"""Structured results for the extra verification levels. Only explicit baseline commands write source files."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

import ratchet
from projects import ROOT, find_projects
from scan_tables import Report, badge
from typecheck import targets

SHELLCHECK = "shellcheck-py==0.12.0.1"
ACTIONLINT = "actionlint-py==1.7.12.25"
DEPTRY = "deptry@0.25.1"
TYPOS = "typos@1.53.0"
MUTMUT = "mutmut@3.10.0"
BASELINE = ROOT / "tests/suppressions-baseline.json"


def command(argv, cwd=ROOT, codes=(0,), timeout=150):
    proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=timeout, check=False)
    if proc.returncode not in codes:
        detail = (proc.stderr or proc.stdout).strip()[-1200:]
        raise RuntimeError(f"{argv[0]} exited {proc.returncode}\n{detail}")
    return proc


def files(*patterns):
    names = command(["git", "ls-files", "-z", "--", *patterns]).stdout.split("\0")
    return [p for p in names if p and (ROOT / p).is_file() and not (ROOT / p).is_symlink() and "/vendor/" not in p]


def group(check, rows, *, status=None, note=""):
    if rows is None:
        return dict(check=check, status="SKIPPED", rows=[], note=note or "Missing prerequisite")
    return dict(check=check, status=status or ("REPORT" if rows else "PASS"), rows=rows, note=note)


def workflow():
    steps = [
        ("Actions", ["uvx", "--with", SHELLCHECK, "--from", ACTIONLINT, "actionlint", "-format", "{{json .}}"], "filepath"),
        (
            "Shell",
            ["uvx", "--from", SHELLCHECK, "shellcheck", "--format=json", *files("*.sh", "plugins/worktree/scripts/wt")],
            "file",
        ),
    ]
    results = []
    for name, argv, key in steps:
        proc = command(argv, codes=(0, 1))
        findings = json.loads(proc.stdout)
        if not isinstance(findings, list) or bool(proc.returncode) != bool(findings):
            raise ValueError(f"Invalid {name} lint report")
        rows = [(f"{item[key]}:{item['line']}", item["message"]) for item in findings]
        results.append(group(name, rows, status="FAIL" if rows else "PASS"))
    return results


def dependency_kind(project, code, module, locked):
    # Local package search paths are owned by lab/laya_lab/siblings.py.
    if code == "DEP001" and project == "lab" and module in {"tldrack", "coordinator", "laya_bridge"}:
        return None
    if code == "DEP001" and module.lower().replace("_", "-") in locked:
        return "DEP003"
    return code


def dependencies():
    labels = {
        "DEP001": "Missing dependencies",
        "DEP002": "Unused dependencies",
        "DEP003": "Transitive imports",
        "DEP004": "Dev imports",
    }
    issues = {name: [] for name in labels.values()}
    with tempfile.TemporaryDirectory() as temp:
        for project in find_projects():
            if project.kind != "python" or not targets(project.path):
                continue
            prefix = project.path.relative_to(ROOT)
            dest = Path(temp) / ("-".join(prefix.parts) + ".json")
            proc = command(["uvx", DEPTRY, ".", "--no-ansi", "--json-output", str(dest)], project.path, (0, 1))
            if not dest.exists():
                raise RuntimeError(proc.stderr[-600:] or "No Deptry report")
            data = json.loads(dest.read_text())
            if not isinstance(data, list) or bool(data) != bool(proc.returncode):
                raise ValueError("Invalid Deptry report")
            lock = project.path / "uv.lock"
            locked = set(re.findall(r'^name = "([^"]+)"', lock.read_text(), re.MULTILINE)) if lock.exists() else set()
            for item in data:
                loc, err = item["location"], item["error"]
                code = dependency_kind(str(prefix), err["code"], item["module"], locked)
                if code is None:
                    continue
                label = labels.get(code, code)
                if code == "DEP003":
                    err["message"] = f"{item['module']} is indirect · declare it in pyproject.toml"
                issues.setdefault(label, []).append((f"{prefix}/{loc['file']}:{loc['line']}", err["message"]))
    return [group(name, rows, status="FAIL" if rows and name == labels["DEP001"] else None) for name, rows in issues.items()]


def prose():
    docs = files("*.md")
    words = command(
        ["uvx", TYPOS, "--format", "json", *docs, *files("*.py", "*.ts", "*.vue", "*.kt", "*.css", "*.sh")], codes=(0, 2)
    )
    spelling = []
    for line in words.stdout.splitlines():
        item = json.loads(line)
        if item["type"] == "typo":
            spelling.append(
                (f"{item['path']}:{item['line_num']}", f"{item['typo']} → {', '.join(item['corrections']) or 'review'}")
            )
        elif item["type"] == "error":
            raise ValueError("Typos could not read a source file")
    if bool(words.returncode) != bool(spelling):
        raise ValueError("Missing spelling results")
    md = command(["node_modules/.bin/markdownlint-cli2", *docs], codes=(0, 1))
    text = md.stdout + "\n" + md.stderr
    markdown = re.findall(r"^(.+?:\d+(?::\d+)?) error (MD\d+/[^\n\[]+)", text, re.MULTILINE)
    count = re.search(r"Summary: (\d+) (?:error|issue)", text)
    if not count or int(count[1]) != len(markdown) or bool(md.returncode) != bool(markdown):
        raise RuntimeError("Invalid Markdown report: " + text[-300:])
    return [group("Spelling", spelling), group("Markdown", markdown)]


def suppressions(write=None):
    from verify import RUFF

    proc = command(["uvx", RUFF, "check", ".", "--extend-select", "RUF100", "--output-format", "json", "--exit-zero"])
    rows = []
    counts = Counter()
    for item in json.loads(proc.stdout):
        if item["code"] == "RUF100":
            path = str(Path(item["filename"]).relative_to(ROOT))
            rows.append((f"{path}:{item['location']['row']}", item["message"]))
            counts[path] += 1
    old = ratchet.load(BASELINE)
    if write:
        old = dict(counts) if write == "record" else ratchet.tighten(counts, old)
        ratchet.save(BASELINE, old)
    return [group("Unused suppressions", rows), *changes("Suppressions", counts, old)]


def changes(name, current, baseline):
    risen, dropped = ratchet.compare(current, baseline)
    result = []
    for keys, state in ((risen, "REGRESSION"), (dropped, "IMPROVED")):
        if keys:
            result.append(group(name, [(k, f"{baseline.get(k, 0)} → {current.get(k, 0)}") for k in keys], status=state))
    return result or [group(name, [], note="At baseline")]


def type_health():
    import typecheck

    counts = {}
    unused = []
    for project in find_projects():
        if project.kind != "python":
            continue
        errors = typecheck.check(project.path)
        if errors is None:
            raise RuntimeError(f"mypy failed for {project.path.name}")
        for name, lines in errors.items():
            counts[name] = len(lines)
            unused.extend((name, line.split(": error:")[0].split(":")[-1]) for line in lines if "[unused-ignore]" in line)
    return [group("Unused type ignores", unused), *changes("Type errors", counts, ratchet.load(typecheck.BASELINE))]


def tool_versions():
    # The request contains only a public tool name. Checksum-pinned executables need separate review.
    pins = {}
    for path in [*files("scripts/*.py"), ".github/workflows/ci.yml", ".github/workflows/zizmor.yml"]:
        source = (ROOT / path).read_text()
        for name, version in re.findall(
            r"\b(actionlint-py|coverage|deptry|mutmut|mypy|pytest|ruff|shellcheck-py|typos|zizmor)(?:@|==)([0-9]+(?:\.[0-9]+){2,3})",
            source,
        ):
            pins.setdefault(name, set()).add(version)
    if not pins:
        raise ValueError("No tool pins found")
    updates = []
    missing = []
    for name, versions in sorted(pins.items()):
        try:
            with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/json", timeout=5) as response:
                latest = json.load(response)["info"]["version"]
            if not isinstance(latest, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,3}", latest):
                raise ValueError("Unexpected release number")
        except (OSError, ValueError, KeyError, TypeError):
            missing.append(name)
            continue
        if versions != {latest}:
            updates.append((name, f"{', '.join(sorted(versions))} · PyPI {latest}"))
    result = []
    if len(missing) < len(pins):
        result.append(group("Tool versions", updates, note=f"{len(pins) - len(missing)} tools checked"))
    if missing:
        result.append(group("PyPI unavailable", None, note=", ".join(missing)))
    return result


def mutations():
    # mutmut instruments a disposable module. Keep its generated code and imports outside the checkout.
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        (tmp / "tests").mkdir()
        shutil.copy(ROOT / "scripts/ratchet.py", tmp)
        shutil.copy(ROOT / "tests/test_ratchet.py", tmp / "tests")
        (tmp / "pyproject.toml").write_text('[tool.mutmut]\nsource_paths = ["ratchet.py"]\n')
        command(["uvx", "--python", "3.12", MUTMUT, "run", "--max-children", "2", "*compare*"], tmp, timeout=240)
        data = json.loads((tmp / "mutants/ratchet.py.meta").read_text())["exit_code_by_key"]
    tested = {k: v for k, v in data.items() if k.startswith("ratchet.x_compare__")}
    if not tested or any(code not in (0, 1) for code in tested.values()):
        raise RuntimeError("Incomplete mutation run")
    return [
        group(
            "Baseline comparison",
            [(key, "Survived") for key, code in tested.items() if not code],
            note=f"{len(tested)} mutations",
        )
    ]


def repeat_tests():
    runs = []
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "results.xml"
        for _ in range(3):
            proc = command(
                [
                    "uvx",
                    "--from",
                    "pytest==9.2.0",
                    "pytest",
                    "-q",
                    "tests/test_verify.py",
                    "tests/test_ratchet.py",
                    "tests/test_repository_scan.py",
                    f"--junitxml={xml}",
                ],
                codes=(0, 1),
            )
            sample = {}
            for case in ElementTree.parse(xml).iter("testcase"):
                key = case.attrib["classname"] + "." + case.attrib["name"]
                sample[key] = next((tag for tag in ("failure", "error", "skipped") if case.find(tag) is not None), "pass")
            if not sample or (proc.returncode and not set(sample.values()) & {"failure", "error"}):
                raise ValueError("Missing test outcomes")
            runs.append(sample)
            xml.unlink()
    return stability(runs)


def stability(runs):
    outcomes = {k: [r.get(k, "absent") for r in runs] for k in sorted(set().union(*runs))}
    flaky = [(k, " → ".join(v)) for k, v in outcomes.items() if len(set(v)) > 1]
    failed = [(k, v[0]) for k, v in outcomes.items() if len(set(v)) == 1 and v[0] in ("failure", "error")]
    return [
        group("Inconsistent tests", flaky, note=f"{len(outcomes)} tests × {len(runs)}"),
        group("Repeated failures", failed, status="FAIL" if failed else "PASS"),
    ]


def android():
    project = ROOT / "android"
    if not (os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT") or (project / "local.properties").exists()):
        return [group("Android lint", None, note="Set ANDROID_HOME")]
    proc = command(["./gradlew", "lintDebug", "--no-daemon"], project, (0, 1), timeout=480)
    xml = project / "app/build/reports/lint-results-debug.xml"
    if proc.returncode and "Lint found" not in proc.stdout + proc.stderr:
        # Gradle ends with generic help. The dependency or task that failed sits above it.
        output = proc.stderr.strip() or proc.stdout.strip()
        _, marker, cause = output.partition("* What went wrong:")
        detail = cause.partition("* Try:")[0].strip() if marker else output
        raise RuntimeError(f"Gradle lintDebug exited {proc.returncode}\n{detail[:3000]}")
    rows = []
    for issue in ElementTree.parse(xml).iter("issue"):
        loc = issue.find("location")
        path = loc.get("file", "").removeprefix(str(ROOT) + "/") + ":" + loc.get("line", "") if loc is not None else "app"
        rows.append((path, issue.attrib["id"] + " · " + issue.attrib["message"]))
    if proc.returncode and not rows:
        raise RuntimeError("Android lint did not produce its findings")
    return [group("Android lint", rows)]


def ui_check(coverage, *, run=True):
    ui = ROOT / "ui"
    if coverage:
        command(["npm", "run", "test:components"], ui, timeout=240)
        data = json.loads((ui / "coverage/coverage-summary.json").read_text())
        lines = data.pop("total")["lines"]
        rows = []
        for file, metrics in sorted(data.items(), key=lambda item: item[1]["lines"]["pct"]):
            info = metrics["lines"]
            label = f"{info['covered']} / {info['total']} lines · {info['pct']}%" if info["total"] else "No executable lines"
            rows.append((str(Path(file).relative_to(ui / "src")), label))
        if not rows:
            raise ValueError("No component coverage")
        return [group("Vue coverage", rows, status="PASS", note=f"{lines['covered']} / {lines['total']} lines · {lines['pct']}%")]
    if run:
        command(["npm", "run", "test:accessibility"], ui, timeout=300)
    screens = json.loads((ui / "output/accessibility.json").read_text())
    if not isinstance(screens, list) or len(screens) != 6:
        raise RuntimeError("Expected six accessibility screens")
    rows = [
        (screen["screen"], f"{v['impact']} · {v['rule']} × {v['count']} · {v['help']}")
        for screen in screens
        for v in screen["violations"]
    ]
    return [group("Accessibility", rows, note=f"{len(screens)} screens")]


def inventory(kind):
    if kind == "architecture":
        import architecture as module
    else:
        import maintenance as module
    return [
        group(label, rows, status="FAIL" if label in {"Python boundaries", "Laya wire contracts"} and rows else None)
        for label, rows in module.inventory(ROOT).items()
    ]


SCANS = {
    "workflow-lint": workflow,
    "dependencies": dependencies,
    "prose": prose,
    "suppressions": suppressions,
    "type-health": type_health,
    "maintenance": lambda: inventory("maintenance"),
    "architecture": lambda: inventory("architecture"),
    "mutation": mutations,
    "tool-versions": tool_versions,
    "repeat-tests": repeat_tests,
    "android-lint": android,
    "components": lambda: ui_check(True),
    "accessibility": lambda: ui_check(False),
    "axe-report": lambda: ui_check(False, run=False),
}

ORDER = ("FAIL", "REGRESSION", "REPORT", "SKIPPED", "IMPROVED", "PASS")


def verdict(groups):
    return min((g["status"] for g in groups), key=ORDER.index)


def render(report, title, groups, details):
    def row(item):
        n = len(item["rows"])
        example = item["rows"][0][0] if n else ""
        return badge(item["status"]), item["check"], n, item["note"] or report.path(example) or "—"

    report.table(title, ("Result", "Check", "Items", "Scope / example"), [row(g) for g in groups], right=(2,))
    if details:
        for g in groups:
            if g["rows"]:
                report.table(g["check"], ("Location", "Coverage" if g["check"] == "Vue coverage" else "Finding"), g["rows"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scan", choices=SCANS)
    parser.add_argument("--json", action="store_true")
    ratchet.add_flags(parser.add_mutually_exclusive_group())
    args = parser.parse_args()
    write = "record" if args.record else "tighten" if args.tighten else None
    if write and args.scan != "suppressions":
        parser.error("Only suppressions accepts baseline flags")
    groups = suppressions(write) if write else SCANS[args.scan]()
    if args.json:
        print(json.dumps(groups))
    else:
        render(Report(), args.scan, groups, True)
    return int(verdict(groups) == "FAIL")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Scanner failed: {exc}")
