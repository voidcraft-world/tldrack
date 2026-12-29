"""The workflow layout, held to the letter: docs/TESTING.md § The layout owns every rule and its why.

    uvx --from pytest==9.2.0 pytest -q tests/test_workflows.py

This file is the gate's own guard. A mistake in `ci.yml` either lets every pull request through (a kind
missing from `ci-ok`'s `needs`, `ci-ok` skipped) or blocks them all, and neither shows until it bites. So the
shape is read here, on every pull request, by the `purity` job.

It reads the files as text, the way `schemas/tests/twins.test.ts` reads Python: the root's tests run before
anything is installed, so there is no YAML library. `outline` reads the one subset the workflows use, block
mappings by indentation; every rule below reads the structure it gives, never a line by its number.
"""

from __future__ import annotations

import re
import sys
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import full_run
import projects
import select_checks

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
GATE = "ci.yml"
FULL = "full.yml"
RELEASE = "release.yml"
RELEASE_INSTALL = "release-install"
#: Every kind with a file of its own. A new kind is a new name here, a stanza in `ci.yml` and a row in
#: docs/TESTING.md, together.
KINDS = ("android", "install", "zizmor", "osv", "codeql", "size", "release-install", "journeys", "maintenance")
#: The one permission a kind adds, and the one kind that adds it.
EXTRA_PERMISSIONS = {"codeql": {"contents": "read", "security-events": "write"}}
#: The ceiling of the gate's wall-clock, held per job (docs/TESTING.md § Budgets).
CEILING_MINUTES = 10
#: The gate's own jobs that wait for nothing: the selection, and the two that run whatever it says.
UNCONDITIONAL = ("select", "purity", "lint")
#: The one action that may upload, how long its evidence may be kept, and the roots a path may start from
#: (docs/TESTING.md § The layout, the rule on files between jobs).
UPLOAD = "actions/upload-artifact"
MAX_RETENTION_DAYS = 7
JOB_ROOTS = ("${{ runner.temp }}", "${{ github.workspace }}")
HOME_RE = re.compile(r"^~|\$\{?HOME\b|\benv\.HOME\b|^/(?:home|Users|root)(?:/|$)")
CLI_DOWNLOAD_RE = re.compile(r"\bgh\s+run\s+download\b")
#: A `runner.` context inside an expression: it exists only once a job is on its runner, so in a workflow's or
#: a job's `env:` GitHub rejects the whole file (docs/TESTING.md § The layout).
RUNNER_CONTEXT_RE = re.compile(r"\$\{\{(?:(?!\}\}).)*\brunner\.")
#: What makes a step an apt step, and the one way it may install (docs/TESTING.md § The layout, the rule on
#: apt). Its own limit is under its job's, or under CEILING_MINUTES where the job sets none.
APT_STEP_RE = re.compile(r"\bapt-get\b|\bapt\s+install\b|--install-line\b|--with-deps\b")
APT_CALL_RE = re.compile(r"\bapt-get\b|\bapt\s+install\b")
APT_GUARD_RE = re.compile(r"scripts/ci_apt\.py[\"']?\s+run\b")

ACTION_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?@([0-9a-f]{40})")
VERSION_COMMENT_RE = re.compile(r"#\s*v\d")
LOCAL_RE = re.compile(r"\./\.github/workflows/([a-z0-9-]+)\.yml")
COMMENT_RE = re.compile(r"\s+#.*$")
SCALAR_BLOCKS = ("|", ">", "|-", ">-")


@dataclass
class Node:
    """One key of a block mapping: its inline value (after the colon) and its children."""

    value: str
    line: int
    children: dict[str, Node] = field(default_factory=dict)
    items: list[str] = field(default_factory=list)  # a block list's `- x` items, or a scalar block's lines


def strip(text: str) -> str:
    """A value without its trailing comment or the pair of quotes around it: a plain value may end in a quote of its own."""
    value = COMMENT_RE.sub("", text).strip()
    return value[1:-1] if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"" else value


def outline(text: str) -> dict[str, Node]:
    """The block-mapping tree of a workflow file. Lists of mappings (steps) are kept as items only
    (`steps` reads them); a scalar block (`run: |`) keeps its lines as items and is never read as keys.
    Enough for every rule here, and no more."""
    root: dict[str, Node] = {}
    stack: list[tuple[int, dict[str, Node], Node | None]] = [(-1, root, None)]
    block: tuple[int, Node] | None = None
    for number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if block is not None:
            if indent > block[0]:
                block[1].items.append(raw.strip())
                continue
            block = None
        while stack[-1][0] >= indent:
            stack.pop()
        body = raw.strip()
        owner = stack[-1][2]
        if body.startswith("- "):
            if owner is not None:
                owner.items.append(strip(body[2:]))
            continue
        key, colon, rest = body.partition(":")
        if not colon:
            continue
        node = Node(value=strip(rest), line=number)
        stack[-1][1][key.strip().strip("'\"")] = node
        if node.value in SCALAR_BLOCKS:
            block = (indent, node)
            continue
        stack.append((indent, node.children, node))
    return root


def workflow(name: str) -> dict[str, Node]:
    return outline((WORKFLOWS / name).read_text())


def all_workflows() -> list[Path]:
    return sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])


def listed(node: Node) -> list[str]:
    """A list written either way: `[a, b]` inline, or `- a` items below (a scalar block's lines, for an
    input such as `path:` that takes one entry per line)."""
    if node.value in SCALAR_BLOCKS:
        return node.items
    if node.value.startswith("["):
        return [strip(item) for item in node.value.strip("[]").split(",") if strip(item)]
    if node.value:
        return [node.value]
    return node.items


def triggers(tree: dict[str, Node]) -> set[str]:
    on = tree.get("on") or tree.get("true")  # YAML 1.1 reads a bare `on` as true; GitHub does not
    assert on is not None, "a workflow with no `on`"
    return set(on.children) or set(listed(on))


def uses_lines(path: Path) -> list[tuple[int, str]]:
    """Every `uses:` line, job-level or step-level, with its comment kept."""
    found = []
    for number, raw in enumerate(path.read_text().splitlines(), 1):
        match = re.match(r"\s*(?:-\s+)?uses:\s*(.+)$", raw)
        if match:
            found.append((number, match.group(1).strip()))
    return found


@dataclass
class Step:
    """One step of one job: where it starts, and its own block-mapping tree."""

    job: str
    line: int
    tree: dict[str, Node]


def steps(text: str) -> list[Step]:
    """Every step of every job, each read by `outline` on its own: the outline keeps a list of mappings as
    items only, so a step's `with:` is reached by cutting the step out and reading it alone."""
    lines = text.splitlines()
    jobs = outline(text).get("jobs")
    if jobs is None:
        return []
    found = []
    for job, node in jobs.children.items():
        job_indent = len(lines[node.line - 1]) - len(lines[node.line - 1].lstrip())
        start = node.line
        # The search stops at the job's end: a job with no `steps:` (one that `uses:` a workflow) never
        # claims the next job's.
        while start < len(lines) and not re.match(r"\s+steps:\s*(#.*)?$", lines[start]):
            raw = lines[start]
            if raw.strip() and not raw.lstrip().startswith("#") and len(raw) - len(raw.lstrip()) <= job_indent:
                break
            start += 1
        if start == len(lines) or not re.match(r"\s+steps:", lines[start]):
            continue
        steps_indent = len(lines[start]) - len(lines[start].lstrip())
        chunks: list[tuple[int, list[str]]] = []
        item_indent: int | None = None  # the indent of the first `- `: a step starts at exactly that
        for number in range(start + 1, len(lines)):
            raw = lines[number]
            if not raw.strip():
                continue
            indent = len(raw) - len(raw.lstrip())
            if indent <= steps_indent and not raw.lstrip().startswith("#"):
                break
            if raw.lstrip().startswith("- ") and indent == (item_indent if item_indent is not None else indent):
                item_indent = indent
                chunks.append((number + 1, [raw.replace("- ", "  ", 1)]))
            elif chunks:
                chunks[-1][1].append(raw)
        found += [Step(job, line, outline(textwrap.dedent("\n".join(body)))) for line, body in chunks]
    return found


def unwrapped(expression: str) -> str:
    """`${{ x }}` and `x` alike, as an `if:` reads either."""
    match = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", expression)
    return match.group(1) if match else expression


def path_findings(entry: str) -> str | None:
    """Why one `path:` entry of an upload may not go up, or None. Only what the job's runner made in the job:
    a path relative to the workspace, or under one of JOB_ROOTS, never climbing out and never a home."""
    path = entry.lstrip("!").strip()
    if HOME_RE.search(path):
        return f"`{entry}` names a home directory"
    if any(segment == ".." for segment in re.split(r"[\\/]", path)):
        return f"`{entry}` climbs out of the job's workspace"
    if path.startswith(JOB_ROOTS):
        return None
    if path.startswith("/") or re.match(r"[A-Za-z]:[\\/]", path):
        return f"`{entry}` is absolute outside {' or '.join(JOB_ROOTS)}"
    if path.startswith("$"):
        return f"`{entry}` starts from a variable, not the workspace or one of {' / '.join(JOB_ROOTS)}"
    return None


def file_findings(name: str, text: str) -> list[str]:
    """Every break of the rule on files between jobs in one workflow file (docs/TESTING.md § The layout owns
    it): nothing downloads an artifact, and an upload is evidence of its own job's failure, in one shape."""
    found = []
    for number, raw in enumerate(text.splitlines(), 1):
        match = re.match(r"\s*(?:-\s+)?uses:\s*(.+)$", raw)
        action = strip(match.group(1)).split("@", 1)[0] if match else ""
        lowered = action.lower()
        if "artifact" in lowered and "download" in lowered or CLI_DOWNLOAD_RE.search(raw):
            found.append(f"{name}:{number}: downloads an artifact: no job reads files another job made")
        elif "artifact" in lowered and action != UPLOAD:
            found.append(f"{name}:{number}: {action} is not {UPLOAD}, the one action that may upload evidence")
    for step in steps(text):
        uses = step.tree.get("uses")
        if uses is None or strip(uses.value).split("@", 1)[0] != UPLOAD:
            continue
        where = f"{name}:{step.line}: the upload in job `{step.job}`"
        given = step.tree["with"].children if "with" in step.tree else {}
        condition = step.tree.get("if")
        if condition is None or unwrapped(condition.value) != "failure()":
            found.append(f"{where} runs without `if: failure()`: only a failing job leaves evidence")
        days = given.get("retention-days")
        if days is None:
            found.append(f"{where} has no retention-days: evidence is kept {MAX_RETENTION_DAYS} days or less")
        elif not days.value.isdigit() or not 1 <= int(days.value) <= MAX_RETENTION_DAYS:
            found.append(f"{where} keeps it {days.value} days, past {MAX_RETENTION_DAYS}")
        if "name" not in given or step.job not in given["name"].value:
            found.append(f"{where} has a name that does not hold the job's name `{step.job}`")
        paths = listed(given["path"]) if "path" in given else []
        if not paths:
            found.append(f"{where} names no path")
        found += [f"{where}: {why}" for why in filter(None, map(path_findings, paths))]
    return found


def runner_in_env_findings(name: str, text: str) -> list[str]:
    """Every `runner.` value in the workflow's `env:` or a job's `env:`, where the context does not exist yet."""
    tree = outline(text)
    blocks = [("the workflow's", tree.get("env"))]
    jobs = tree.get("jobs")
    blocks += [(f"job `{job}`'s", node.children.get("env")) for job, node in (jobs.children if jobs else {}).items()]
    found = []
    for owner, env in blocks:
        for key, node in (env.children if env else {}).items():
            if any(RUNNER_CONTEXT_RE.search(value) for value in [node.value, *node.items]):
                found.append(
                    f"{name}:{node.line}: {owner} env `{key}` reads the runner context, which does not exist "
                    "until a step runs: GitHub fails the whole file as a workflow file issue. Read it in a "
                    "step's `env:`, `with:` or `run:` instead, or as `$RUNNER_TEMP` in the shell"
                )
    return found


def run_lines(step: Step) -> list[str]:
    """A step's `run:`, one shell line per entry, whether written inline or as a block."""
    node = step.tree.get("run")
    if node is None:
        return []
    return node.items if node.value in SCALAR_BLOCKS else [node.value]


def apt_findings(name: str, text: str) -> list[str]:
    """Every break of the rule on apt steps in one workflow file (docs/TESTING.md § The layout owns it): an apt
    step installs through `scripts/ci_apt.py run` and nothing else, and carries a limit of its own under its
    job's."""
    found = []
    jobs = outline(text).get("jobs")
    for step in steps(text):
        lines = run_lines(step)
        if not any(APT_STEP_RE.search(line) for line in lines):
            continue
        where = f"{name}:{step.line}: the apt step in job `{step.job}`"
        bare = [line for line in lines if APT_CALL_RE.search(line) and not APT_GUARD_RE.search(line)]
        if any("--with-deps" in line for line in lines):
            found.append(f"{where} runs Playwright's `--with-deps`, apt outside the guard: the image holds the libraries")
        elif not any(APT_GUARD_RE.search(line) for line in lines):
            found.append(f"{where} does not install through `scripts/ci_apt.py run`, which configures apt and retries")
        elif bare:
            found.append(f"{where} calls apt itself in `{bare[0]}`: every line naming apt-get is the guard's call")
        job = jobs.children[step.job].children.get("timeout-minutes") if jobs else None
        ceiling = int(job.value) if job is not None and job.value.isdigit() else CEILING_MINUTES
        owner = "its job's" if job is not None else "the gate's ceiling of"
        minutes = step.tree.get("timeout-minutes")
        if minutes is None:
            found.append(f"{where} has no timeout-minutes of its own: a slow mirror would hold the job to its ceiling")
        elif not minutes.value.isdigit() or not 1 <= int(minutes.value) < ceiling:
            found.append(f"{where} may run {minutes.value} minutes, not under {owner} {ceiling}")
    return found


def timeout_findings(name: str, text: str) -> list[str]:
    """Every job in one workflow file that runs on a runner and could outlive the gate's ceiling
    (docs/TESTING.md § The layout owns the rule). A stanza that calls a kind file runs nothing itself, and
    GitHub refuses a limit there: the called file's own jobs carry it."""
    found = []
    jobs = outline(text).get("jobs")
    for job, node in (jobs.children if jobs else {}).items():
        if "uses" in node.children:
            continue
        minutes = node.children.get("timeout-minutes")
        where = f"{name}:{node.line}: job `{job}`"
        if minutes is None:
            found.append(f"{where} has no timeout-minutes: a hang would hold it to GitHub's 6 hours")
        elif not minutes.value.isdigit() or not 1 <= int(minutes.value) <= CEILING_MINUTES:
            found.append(f"{where} may run {minutes.value} minutes, past the gate's ceiling of {CEILING_MINUTES}")
    return found


def kind_files() -> dict[str, Path]:
    """Every workflow another can call: the ones that declare `workflow_call`. The gate is one too, for the full set, and
    is no kind."""
    callable_ones = [path for path in all_workflows() if "workflow_call" in triggers(outline(path.read_text()))]
    return {path.stem: path for path in callable_ones if path.name != GATE}


def permissions(node: Node | None) -> dict[str, str] | None:
    if node is None:
        return None
    return {key: child.value for key, child in node.children.items()} if node.children else {"*": node.value}


def job_holds_step(text: str, job: str, step: str) -> bool:
    """Whether the job's block, as text, holds a step of that name."""
    match = re.search(rf"^  {re.escape(job)}:\n(.*?)(?=^  \S|\Z)", text, re.MULTILINE | re.DOTALL)
    return bool(match) and re.search(rf"^\s+- name: {re.escape(step)}$", match.group(1), re.MULTILINE) is not None


# --- the rules -----------------------------------------------------------------------------------


def test_every_uses_is_a_local_kind_file_or_a_pinned_action():
    for path in all_workflows():
        for number, value in uses_lines(path):
            where = f"{path.name}:{number}"
            target = strip(value)
            local = LOCAL_RE.fullmatch(target)
            if target.startswith("./"):
                assert local, f"{where}: a local `uses:` names ./.github/workflows/<kind>.yml, not {target}"
                called = WORKFLOWS / f"{local.group(1)}.yml"
                assert called.is_file(), f"{where}: {called.name} does not exist"
                assert "workflow_call" in triggers(outline(called.read_text())), (
                    f"{where}: {called.name} does not declare workflow_call, so it cannot be called"
                )
                continue
            assert ACTION_RE.fullmatch(target), f"{where}: {target} is not pinned to a 40-character commit SHA"
            assert VERSION_COMMENT_RE.search(value), f"{where}: {target} has no `# vN` comment beside its pin"


def test_no_job_downloads_and_an_upload_is_only_its_own_failure():
    found = [finding for path in all_workflows() for finding in file_findings(path.name, path.read_text())]
    assert not found, "\n".join(found)


def test_every_apt_step_goes_through_the_guard_under_its_own_limit():
    found = [finding for path in all_workflows() for finding in apt_findings(path.name, path.read_text())]
    assert not found, "\n".join(found)


def test_the_apt_rule_reads_the_steps_that_install_today():
    """A rule that matches nothing proves nothing: the steps that install from apt are read as apt steps."""
    read = [
        (path.name, step.job)
        for path in all_workflows()
        for step in steps(path.read_text())
        if any(APT_STEP_RE.search(line) for line in run_lines(step))
    ]
    assert sorted(read) == [
        ("ci.yml", "python"),
        ("install.yml", "install"),
        ("journeys.yml", "journeys"),
    ], read


def test_no_workflow_or_job_env_reads_the_runner_context():
    found = [finding for path in all_workflows() for finding in runner_in_env_findings(path.name, path.read_text())]
    assert not found, "\n".join(found)


def test_only_the_gate_starts_on_a_pull_request():
    for path in all_workflows():
        on = triggers(outline(path.read_text()))
        assert "pull_request_target" not in on, f"{path.name}: pull_request_target runs a fork's code with secrets"
        if path.name == GATE:
            assert "pull_request" in on, f"{GATE} no longer starts on a pull request: nothing gates one"
        else:
            assert "pull_request" not in on, f"{path.name}: a second workflow on pull_request is a check outside ci-ok"


def test_android_gradle_cache_key_tracks_the_tasks_run_by_ci():
    path = WORKFLOWS / "android.yml"
    (setup,) = [
        step
        for step in steps(path.read_text())
        if step.job == "android" and "uses" in step.tree and step.tree["uses"].value.startswith("actions/setup-java@")
    ]
    inputs = setup.tree["with"].children
    assert inputs["cache"].value == "gradle"
    assert {
        path.relative_to(ROOT).as_posix(),
        "android/gradle/libs.versions.toml",
        "android/gradle/wrapper/gradle-wrapper.properties",
    } <= set(listed(inputs["cache-dependency-path"]))


def test_the_macos_install_leg_runs_with_the_full_set_and_by_hand():
    """docs/TESTING.md § The layout owns why. The leg is left out of the matrix on a pull request and a merge, and
    nothing is excused: no `continue-on-error`, and no `if:` that could skip the linux leg with it."""
    jobs = workflow("install.yml")["jobs"].children
    assert list(jobs) == ["install"], f"install.yml's jobs are {list(jobs)}"
    job = jobs["install"].children
    matrix = job["strategy"].children["matrix"].children
    assert list(matrix) == ["system"], f"the matrix has {list(matrix)}: an `include` would add a leg back"
    assert unwrapped(matrix["system"].value) == ('fromJSON(inputs.macos && \'["linux", "macos"]\' || \'["linux"]\')'), (
        "the legs are linux always, and macos where it is asked for"
    )
    given = {
        event: node.children["inputs"].children["macos"].children["default"].value
        for event, node in workflow("install.yml")["on"].children.items()
    }
    assert given == {"workflow_call": "false", "workflow_dispatch": "true"}, "off in the gate unless it asks, on by hand"
    asked = workflow(GATE)["jobs"].children["install"].children["with"].children["macos"].value
    assert unwrapped(asked) == "inputs.everything != ''", "the gate asks for it with the full set, and never otherwise"
    assert unwrapped(job["runs-on"].value) == "matrix.system == 'macos' && 'macos-latest' || 'ubuntu-latest'"
    assert "if" not in job, "a skipped install counts as passed in ci-ok"
    text = (WORKFLOWS / "install.yml").read_text()
    assert "continue-on-error" not in text, "install.yml is a gate: a red leg must stay red"


def test_ci_ok_needs_every_stanza_and_nothing_else():
    jobs = workflow(GATE)["jobs"].children
    assert "ci-ok" in jobs, f"{GATE} has no ci-ok: the one check to require is gone"
    ci_ok = jobs["ci-ok"].children
    needs = listed(ci_ok["needs"]) if "needs" in ci_ok else []
    stanzas = [name for name in jobs if name != "ci-ok"]
    missing = sorted(set(stanzas) - set(needs))
    extra = sorted(set(needs) - set(stanzas))
    assert not missing, f"ci-ok does not need {missing}: a red {missing[0]} would not stop a merge"
    assert not extra, f"ci-ok needs {extra}, which {GATE} does not run"
    assert len(needs) == len(set(needs)), f"ci-ok needs a job twice: {needs}"
    assert "if" in ci_ok and ci_ok["if"].value == "always()", (
        "ci-ok must run `if: always()`: a skipped required check counts as passed"
    )


def test_every_kind_has_its_file_and_its_stanza():
    files = kind_files()
    assert sorted(files) == sorted(KINDS), (
        f"the callable workflows are {sorted(files)}, the kinds are {sorted(KINDS)}: "
        "a kind is a file, a stanza and a name in KINDS, together"
    )
    jobs = workflow(GATE)["jobs"].children
    for kind in KINDS:
        assert kind in jobs, f"{GATE} has no `{kind}` stanza"
        stanza = jobs[kind].children
        assert "uses" in stanza and strip(stanza["uses"].value) == f"./.github/workflows/{kind}.yml", (
            f"{GATE}'s `{kind}` stanza must be `uses: ./.github/workflows/{kind}.yml`"
        )
        assert listed(stanza["needs"]) == ["select"], f"{GATE}'s `{kind}` stanza needs another job: every kind runs side by side"


def test_a_job_of_the_gate_runs_exactly_when_it_was_chosen():
    """Both halves: a job the selection does not know would never be held to it, and one whose `if:` reads another
    job's name, or nothing, would run or be skipped against it."""
    jobs = {name: node.children for name, node in workflow(GATE)["jobs"].children.items()}
    assert sorted(jobs) == sorted(["select", "ci-ok", *select_checks.JOBS]), "ci.yml and select_checks.JOBS name the same jobs"
    for name in UNCONDITIONAL:
        assert "needs" not in jobs[name] and "if" not in jobs[name], f"`{name}` runs always and waits for nothing"
    assert set(select_checks.ALWAYS) == set(UNCONDITIONAL) - {"select"}
    for name in jobs.keys() - {*UNCONDITIONAL, "ci-ok"}:
        # The one job that waits for another: it adds up what the parts of a split suite missed.
        assert listed(jobs[name]["needs"]) == (["select", "python"] if name == "coverage" else ["select"]), name
        key = f".{name}" if "-" not in name else f"['{name}']"
        assert unwrapped(jobs[name]["if"].value) == f"fromJSON(needs.select.outputs.run){key}", name


def test_ci_ok_holds_the_run_to_the_selection():
    (step,) = [s for s in steps((WORKFLOWS / GATE).read_text()) if s.job == "ci-ok" and "run" in s.tree]
    assert run_lines(step) == ["python3 scripts/select_checks.py --verdict"]
    env = {name: unwrapped(node.value) for name, node in step.tree["env"].children.items()}
    assert env == {"NEEDS": "toJSON(needs)", "RUN": "needs.select.outputs.run"}


def test_the_full_set_is_the_gate_with_everything_every_night_and_by_hand():
    tree = workflow(FULL)
    assert triggers(tree) == {"schedule", "workflow_dispatch", "push"}
    gate = tree["jobs"].children[full_run.GATE].children
    assert strip(gate["uses"].value) == f"./.github/workflows/{GATE}"
    assert gate["with"].children["everything"].value, "an empty reason selects by what changed"
    assert f"{full_run.GATE} / ci-ok" == full_run.GATE_OK and full_run.WORKFLOW == FULL
    assert permissions(tree["permissions"]) == {"contents": "read"}
    granted = {job: permissions(node.children.get("permissions")) for job, node in tree["jobs"].children.items()}
    assert {job: given for job, given in granted.items() if given} == {"gate": EXTRA_PERMISSIONS["codeql"]}
    report = tree["jobs"].children["report"].children
    assert listed(report["needs"]) == ["due", "gate"]
    assert report["if"].value == "always() && needs.gate.result != 'success' && needs.gate.result != 'skipped'"


def test_no_merge_on_main_cancels_the_run_of_another():
    group = workflow(GATE)["concurrency"].children
    assert "github.event_name == 'pull_request' && github.ref || github.run_id" in group["group"].value
    assert unwrapped(group["cancel-in-progress"].value) == "github.event_name == 'pull_request'"


def test_every_kind_file_has_the_kind_shape():
    for path in kind_files().values():
        text = path.read_text()
        tree = outline(text)
        on = triggers(tree)
        assert {"workflow_call", "workflow_dispatch"} <= on, f"{path.name} declares {sorted(on)}"
        assert permissions(tree.get("permissions")) == {"contents": "read"}, (
            f"{path.name}: the top level grants exactly `contents: read`"
        )
        assert "concurrency" not in tree, (
            f"{path.name}: a called workflow's group is its caller's, so its own concurrency cancels the gate"
        )
        header = text.split("\nname:", 1)[0]
        assert re.search(r"^# Planted break: ", header, re.MULTILINE), f"{path.name}'s header names no planted break"


def test_every_job_on_a_runner_ends_within_the_gates_ceiling():
    found = [finding for path in all_workflows() for finding in timeout_findings(path.name, path.read_text())]
    assert not found, "\n".join(found)


def test_the_timeout_rule_reads_every_job_that_runs_today():
    """A rule that matches nothing proves nothing: the gate's own jobs and the release's are read, and a
    stanza that calls a kind file is not."""
    read = {
        (path.name, job)
        for path in all_workflows()
        for job, node in outline(path.read_text())["jobs"].children.items()
        if "uses" not in node.children
    }
    gate = {(GATE, job) for job in ("select", "purity", "lint", "python", "coverage", "newest", "node", "ci-ok")}
    assert gate | {(RELEASE, "release")} <= read, sorted(read)
    assert not {(GATE, kind) for kind in KINDS} & read, "a kind's stanza in the gate runs nothing itself"


def test_every_test_job_of_the_gate_holds_its_budget_under_its_own_limit_under_the_jobs():
    """docs/TESTING.md § Budgets owns the numbers' why: the budget names a slow suite, the step's limit a hung one,
    and both come before the job's, which cancels and keeps no log."""
    text = (WORKFLOWS / GATE).read_text()
    named = {"Test", "The root's own tests"}
    tests = {step.job: step for step in steps(text) if "name" in step.tree and step.tree["name"].value in named}
    assert sorted(tests) == ["newest", "node", "purity", "python"]
    for job, step in tests.items():
        budget = re.search(r"--budget (\d+)\b", " ".join(run_lines(step)))
        assert budget, f"{GATE}: `{job}`'s tests run with no --budget: nothing says they are growing"
        limit = int(step.tree["timeout-minutes"].value)
        ceiling = int(workflow(GATE)["jobs"].children[job].children["timeout-minutes"].value)
        assert int(budget.group(1)) < limit * 60 < ceiling * 60


def named_steps(job: str) -> dict[str, Step]:
    return {
        step.tree["name"].value: step for step in steps((WORKFLOWS / GATE).read_text()) if step.job == job and "name" in step.tree
    }


@pytest.mark.parametrize("job", ["python", "node"])
def test_a_suite_runs_once_whole_and_its_count_is_only_a_report(job):
    """One `covered.py --tests` run, with no `--shard` that would leave a part out: it runs every shard itself."""
    matrix = workflow(GATE)["jobs"].children[job].children["strategy"].children["matrix"].children
    dealt = {"python": "include", "node": "project"}[job]
    assert {name: unwrapped(node.value) for name, node in matrix.items()} == {dealt: f"fromJSON(needs.select.outputs.{job})"}
    found = named_steps(job)
    run = " ".join(run_lines(found["Test"]))
    assert 'scripts/covered.py --run "$PROJECT"' in run and "--tests" in run and "--shard" not in run
    assert "continue-on-error" not in found["Test"].tree, "a failed test is a gate"
    judged = found["Missed lines against the baseline"]
    assert "--saved" in " ".join(run_lines(judged)) and judged.tree["continue-on-error"].value == "true"
    order = list(found)
    assert order.index("Install") < order.index("Every tracked file is unread") < order.index("Test")
    assert order.index("Test") < order.index("The tests read only what the selection knows"), "what a suite opened is held"


def test_every_part_of_a_split_suite_runs_and_reaches_the_coverage_job():
    """A part with no output of its own would leave the count out, and a second split suite would write over the first."""
    split = [project.parts() for project in projects.find_projects() if project.kind == "python" and project.parts()]
    assert len(split) == 1, "one suite is split: a second needs output names of its own in ci.yml"
    job = workflow(GATE)["jobs"].children["python"].children
    given = {name: unwrapped(node.value) for name, node in job["outputs"].children.items()}
    assert given == {f"part_{part.index}": f"steps.part.outputs.part_{part.index}" for part in split[0]}
    found = named_steps("python")
    assert '--part "$PART"' in " ".join(run_lines(found["Test"]))
    assert found["The lines this part missed, for the coverage job"].tree["if"].value == "matrix.part != ''"
    assert found["Missed lines against the baseline"].tree["if"].value == "matrix.part == ''"
    added = named_steps("coverage")["Missed lines against the baseline"]
    assert added.tree["continue-on-error"].value == "true" and "--parts --check" in " ".join(run_lines(added))
    assert unwrapped(added.tree["env"].children["PARTS"].value) == "toJSON(needs.python.outputs)"


def test_a_python_projects_install_is_not_timed_as_its_tests():
    for job in ("python", "newest"):
        install = " ".join(run_lines(named_steps(job)["Install"]))
        assert "--prepare" in install and "UV_NO_SYNC=1" in install, "or `uv run` downloads what was left out, on the tests' time"


def test_no_job_gains_a_permission_but_codeql():
    tree = workflow(GATE)
    assert permissions(tree.get("permissions")) == {"contents": "read"}, f"{GATE}'s top level grants `contents: read`"
    for job, node in tree["jobs"].children.items():
        granted = permissions(node.children.get("permissions"))
        assert granted == EXTRA_PERMISSIONS.get(job), (
            f"{GATE}: job `{job}` grants {granted}, expected {EXTRA_PERMISSIONS.get(job)}"
        )


def test_no_workflow_hands_every_secret_on():
    for path in all_workflows():
        for number, raw in enumerate(path.read_text().splitlines(), 1):
            assert not re.match(r"\s*secrets:\s*inherit\b", raw), f"{path.name}:{number}: pass a secret by name"


def install_calls(jobs: dict[str, Node]) -> dict[str, str]:
    """Each job that calls the release install, and the `mode` it passes."""
    calls = {}
    for name, node in jobs.items():
        if strip(node.children.get("uses", Node("", 0)).value) == f"./.github/workflows/{RELEASE_INSTALL}.yml":
            given = node.children.get("with", Node("", 0)).children
            calls[name] = given["mode"].value if "mode" in given else ""
    return calls


def test_the_gate_installs_a_local_pack():
    calls = install_calls(workflow(GATE)["jobs"].children)
    assert calls == {RELEASE_INSTALL: "local"}, f"{GATE} calls {RELEASE_INSTALL}.yml as {calls}, not once with `mode: local`"


def test_the_release_installs_a_local_pack_before_it_publishes_and_the_release_after():
    jobs = workflow(RELEASE)["jobs"].children
    calls = install_calls(jobs)
    local = [name for name, mode in calls.items() if mode == "local"]
    released = [name for name, mode in calls.items() if mode == "released"]
    assert len(calls) == 2 and len(local) == 1 and len(released) == 1, (
        f"{RELEASE} calls {RELEASE_INSTALL}.yml as {calls}: once with `mode: local`, once with `mode: released`"
    )
    assert "tag" in jobs[released[0]].children["with"].children, f"{RELEASE}: `{released[0]}` names no `tag:`"
    text = (WORKFLOWS / RELEASE).read_text()
    publisher = [name for name in jobs if job_holds_step(text, name, "Publish the release")]
    checker = [name for name in jobs if job_holds_step(text, name, "The uploaded files are the checked files")]
    assert len(publisher) == 1 and publisher == checker, (
        f"{RELEASE}: one job publishes and checks the upload, found {publisher}, {checker}"
    )
    needs = jobs[publisher[0]].children.get("needs")
    assert needs is not None and local[0] in listed(needs), (
        f"{RELEASE}: `{publisher[0]}` must need `{local[0]}`, so a failed install publishes nothing"
    )
    after = jobs[released[0]].children.get("needs")
    assert after is not None and publisher[0] in listed(after), (
        f"{RELEASE}: `{released[0]}` must need `{publisher[0]}`: the released files exist only after it"
    )


# --- each rule, proven red on an invented workflow -----------------------------------------------

EVIDENCE = """\
jobs:
  smoke:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{sha}  # v1
      - name: Evidence
{step}
"""
SHA = "0" * 40
GOOD_UPLOAD = f"""\
        if: failure()
        uses: actions/upload-artifact@{SHA}  # v7
        with:
          name: smoke-output
          path: |
            output/
            ${{{{ runner.temp }}}}/smoke/*.log
          retention-days: 7"""


def evidence(step: str) -> list[str]:
    return file_findings("invented.yml", EVIDENCE.format(sha=SHA, step=step))


def test_the_rule_passes_an_upload_in_its_shape():
    assert evidence(GOOD_UPLOAD) == []
    assert evidence(GOOD_UPLOAD.replace("if: failure()", "if: ${{ failure() }}")) == []


@pytest.mark.parametrize(
    ("step", "message"),
    [
        (f"        uses: actions/download-artifact@{SHA}  # v8", "downloads an artifact"),
        (f"        uses: someone/action-download-artifact@{SHA}  # v9", "downloads an artifact"),
        ("        run: gh run download 42 --name smoke-output", "downloads an artifact"),
        (GOOD_UPLOAD.replace("actions/upload-artifact@", "someone/upload-artifact@"), "is not actions/upload-artifact"),
        (GOOD_UPLOAD.replace("actions/upload-artifact@", "actions/upload-artifact/merge@"), "is not actions/upload"),
        (GOOD_UPLOAD.replace("        if: failure()\n", ""), "runs without `if: failure()`"),
        (GOOD_UPLOAD.replace("if: failure()", "if: always()"), "runs without `if: failure()`"),
        (GOOD_UPLOAD.replace("          retention-days: 7", ""), "has no retention-days"),
        (GOOD_UPLOAD.replace("retention-days: 7", "retention-days: 30"), "keeps it 30 days, past 7"),
        (GOOD_UPLOAD.replace("output/\n", "/etc/passwd\n"), "`/etc/passwd` is absolute outside"),
        (GOOD_UPLOAD.replace("output/\n", "~/.config/tldrack\n"), "`~/.config/tldrack` names a home directory"),
        (GOOD_UPLOAD.replace("output/\n", "/Users/someone/x\n"), "names a home directory"),
        (GOOD_UPLOAD.replace("output/\n", "${{ env.HOME }}/x\n"), "names a home directory"),
        (GOOD_UPLOAD.replace("output/\n", "${{ runner.temp }}/../x\n"), "climbs out of the job's workspace"),
        (GOOD_UPLOAD.replace("output/\n", "$RUNNER_TEMP/x\n"), "starts from a variable"),
        (GOOD_UPLOAD.replace("name: smoke-output", "name: output"), "does not hold the job's name `smoke`"),
    ],
    ids=[
        "download",
        "download-any-owner",
        "download-by-cli",
        "foreign-upload",
        "merge",
        "no-if",
        "if-always",
        "no-retention",
        "retention-30",
        "absolute",
        "home-tilde",
        "home-absolute",
        "home-expression",
        "climbs",
        "variable",
        "name",
    ],
)
def test_each_break_of_the_rule_fails_with_its_message(step, message):
    found = evidence(step)
    assert len(found) == 1 and message in found[0], found


RUNNER_IN_ENV = """\
env:
  {top}
jobs:
  smoke:
    runs-on: ubuntu-latest
    env:
      {job}
    steps:
      - name: Step-level is fine
        env:
          OUT: ${{{{ runner.temp }}}}/out
        run: echo "$OUT ${{{{ runner.os }}}}"
"""


@pytest.mark.parametrize(
    ("top", "job", "owner"),
    [
        ("OUT: ${{ runner.temp }}/out", "CI: '1'", "the workflow's env `OUT`"),
        ("CI: '1'", "OUT: ${{ runner.temp }}/out", "job `smoke`'s env `OUT`"),
        ("CI: '1'", "OS: ${{ format('{0}', runner.os) }}", "job `smoke`'s env `OS`"),
    ],
    ids=["workflow-env", "job-env", "inside-a-call"],
)
def test_a_runner_context_in_a_workflow_or_job_env_fails_with_where_it_may_go(top, job, owner):
    found = runner_in_env_findings("invented.yml", RUNNER_IN_ENV.format(top=top, job=job))
    assert len(found) == 1 and owner in found[0] and "a step's `env:`, `with:` or `run:`" in found[0], found


def test_a_runner_context_in_a_step_passes():
    assert runner_in_env_findings("invented.yml", RUNNER_IN_ENV.format(top="CI: '1'", job="CI: '1'")) == []


def test_steps_reads_a_step_on_its_own():
    text = EVIDENCE.format(sha=SHA, step=GOOD_UPLOAD)
    read = steps(text)
    assert [step.job for step in read] == ["smoke", "smoke"]
    upload = read[1].tree
    assert upload["if"].value == "failure()" and upload["with"].children["retention-days"].value == "7"
    assert listed(upload["with"].children["path"]) == ["output/", "${{ runner.temp }}/smoke/*.log"]
    assert read[1].line == text.splitlines().index("      - name: Evidence") + 1


def test_steps_gives_a_job_that_calls_a_workflow_no_step_of_the_next():
    text = (
        "jobs:\n"
        "  called:\n"
        "    uses: ./.github/workflows/release-install.yml\n"
        "    # a comment at the job's indent: not its end\n"
        "  built:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - name: One\n"
        "        run: true\n"
    )
    assert [(step.job, step.tree["name"].value) for step in steps(text)] == [("built", "One")]
    release = [(step.job, step.tree["name"].value) for step in steps((WORKFLOWS / RELEASE).read_text()) if "name" in step.tree]
    assert {job for job, _ in release} == {"release"}, "release.yml's install jobs call a workflow and hold no step"


APT = """\
jobs:
  smoke:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - name: Tools
{step}
"""
GOOD_APT = (
    "        timeout-minutes: 5\n"
    "        run: |\n"
    '          line="$(python3 scripts/first_run.py --install-line linux)"\n'
    '          python3 scripts/ci_apt.py run "$line"'
)


def apt(step: str) -> list[str]:
    return apt_findings("invented.yml", APT.format(step=step))


def test_the_apt_rule_passes_a_step_in_its_shape():
    assert apt(GOOD_APT) == []
    inline = (
        '        timeout-minutes: 3\n        run: python3 "$GITHUB_WORKSPACE/scripts/ci_apt.py" run "sudo apt-get install -y zsh"'
    )
    assert apt(inline) == []
    assert apt("        run: npx playwright install chromium") == [], "a step that runs no apt is not one"


@pytest.mark.parametrize(
    ("step", "message"),
    [
        (GOOD_APT.replace("        timeout-minutes: 5\n", ""), "has no timeout-minutes of its own"),
        (GOOD_APT.replace("timeout-minutes: 5", "timeout-minutes: 10"), "may run 10 minutes, not under its job's 10"),
        (GOOD_APT.replace('python3 scripts/ci_apt.py run "$line"', 'eval "$line"'), "does not install through"),
        ("        timeout-minutes: 2\n        run: sudo apt-get install -y zsh", "does not install through"),
        (GOOD_APT + "\n          sudo apt-get install -y jq", "calls apt itself in `sudo apt-get install -y jq`"),
        ("        timeout-minutes: 2\n        run: npx playwright install --with-deps chromium", "`--with-deps`"),
    ],
    ids=["no-timeout", "timeout-at-the-jobs", "eval", "bare-apt", "apt-beside-the-guard", "with-deps"],
)
def test_each_break_of_the_apt_rule_fails_with_its_message(step, message):
    found = apt(step)
    assert len(found) == 1 and message in found[0], found


def test_an_apt_step_in_a_job_with_no_limit_stays_under_the_gates_ceiling():
    unbounded = APT.replace("    timeout-minutes: 10\n", "")
    assert apt_findings("invented.yml", unbounded.format(step=GOOD_APT)) == []
    found = apt_findings("invented.yml", unbounded.format(step=GOOD_APT.replace("minutes: 5", "minutes: 12")))
    assert len(found) == 1 and "not under the gate's ceiling of 10" in found[0], found


TIMEOUT = """\
jobs:
  smoke:
    runs-on: ubuntu-latest
{limit}    steps:
      - run: true
  kind:
    uses: ./.github/workflows/smoke.yml
"""


def test_the_timeout_rule_passes_a_limit_within_the_ceiling_and_a_kind_stanza_with_none():
    assert timeout_findings("invented.yml", TIMEOUT.format(limit="    timeout-minutes: 10\n")) == []


@pytest.mark.parametrize(
    ("limit", "message"),
    [
        ("", "job `smoke` has no timeout-minutes: a hang would hold it to GitHub's 6 hours"),
        ("    timeout-minutes: 11\n", "may run 11 minutes, past the gate's ceiling of 10"),
        ("    timeout-minutes: 0\n", "may run 0 minutes"),
        ("    timeout-minutes: ${{ inputs.minutes }}\n", "may run ${{ inputs.minutes }} minutes"),
    ],
    ids=["none", "past-the-ceiling", "zero", "an-expression"],
)
def test_each_break_of_the_timeout_rule_fails_with_its_message(limit, message):
    found = timeout_findings("invented.yml", TIMEOUT.format(limit=limit))
    assert len(found) == 1 and message in found[0], found


# --- the reader itself ---------------------------------------------------------------------------


def test_the_reader_takes_off_a_pair_of_quotes_and_no_other():
    assert [strip(text) for text in ("'a'", '"a"  # why', 'run --shard "$S"', '"')] == ["a", "a", 'run --shard "$S"', '"']


def test_the_reader_reads_inline_and_block_lists_and_skips_scalar_blocks():
    tree = outline(
        "on:\n  pull_request:\n  push:\n    branches: [main]\n"
        "jobs:\n  a:\n    run: |\n      b:\n        c: no\n    needs:\n      - x  # why\n      - 'y'\n"
        "  b:\n    needs: [x, y]  # c\n"
    )
    assert triggers(tree) == {"pull_request", "push"}
    assert set(tree["jobs"].children) == {"a", "b"}, "a key inside `run: |` is not a job"
    assert listed(tree["jobs"].children["a"].children["needs"]) == ["x", "y"]
    assert listed(tree["jobs"].children["b"].children["needs"]) == ["x", "y"]
    assert triggers(outline("on: [push, pull_request]\n")) == {"push", "pull_request"}
