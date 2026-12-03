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
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
GATE = "ci.yml"
RELEASE = "release.yml"
RELEASE_INSTALL = "release-install"
#: Every kind with a file of its own. A new kind is a new name here, a stanza in `ci.yml` and a row in
#: docs/TESTING.md, together.
KINDS = ("android", "install", "zizmor", "osv", "codeql", "coverage", "size", "release-install", "journeys")
#: The one permission a kind adds, and the one kind that adds it.
EXTRA_PERMISSIONS = {"codeql": {"contents": "read", "security-events": "write"}}
#: The ceiling of the gate's wall-clock, held per job (docs/TESTING.md § Budgets).
CEILING_MINUTES = 10

ACTION_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?@([0-9a-f]{40})")
VERSION_COMMENT_RE = re.compile(r"#\s*v\d")
LOCAL_RE = re.compile(r"\./\.github/workflows/([a-z0-9-]+)\.yml")
COMMENT_RE = re.compile(r"\s+#.*$")


@dataclass
class Node:
    """One key of a block mapping: its inline value (after the colon) and its children."""

    value: str
    line: int
    children: dict[str, Node] = field(default_factory=dict)
    items: list[str] = field(default_factory=list)  # a block list's `- x` items, comments dropped


def strip(text: str) -> str:
    """A value without its trailing comment or its quotes."""
    return COMMENT_RE.sub("", text).strip().strip("'\"")


def outline(text: str) -> dict[str, Node]:
    """The block-mapping tree of a workflow file. Lists of mappings (steps) are kept as items only;
    a scalar block (`run: |`) is skipped whole. Enough for every rule here, and no more."""
    root: dict[str, Node] = {}
    stack: list[tuple[int, dict[str, Node], Node | None]] = [(-1, root, None)]
    block_indent: int | None = None
    for number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None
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
        if node.value in ("|", ">", "|-", ">-"):
            block_indent = indent
            continue
        stack.append((indent, node.children, node))
    return root


def workflow(name: str) -> dict[str, Node]:
    return outline((WORKFLOWS / name).read_text())


def all_workflows() -> list[Path]:
    return sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])


def listed(node: Node) -> list[str]:
    """A list written either way: `[a, b]` inline, or `- a` items below."""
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


def kind_files() -> dict[str, Path]:
    """Every workflow another can call: the ones that declare `workflow_call`."""
    return {path.stem: path for path in all_workflows() if "workflow_call" in triggers(outline(path.read_text()))}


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


def test_no_workflow_hands_files_between_runners():
    for path in all_workflows():
        for number, value in uses_lines(path):
            name = strip(value).split("@", 1)[0]
            assert "artifact" not in name.lower(), (
                f"{path.name}:{number}: {name} hands files between runners; a kind does its own work on its own "
                "runner (the release install's `mode: local` packs for itself)"
            )


def test_only_the_gate_starts_on_a_pull_request():
    for path in all_workflows():
        on = triggers(outline(path.read_text()))
        assert "pull_request_target" not in on, f"{path.name}: pull_request_target runs a fork's code with secrets"
        if path.name == GATE:
            assert "pull_request" in on, f"{GATE} no longer starts on a pull request: nothing gates one"
        else:
            assert "pull_request" not in on, f"{path.name}: a second workflow on pull_request is a check outside ci-ok"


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
        assert "needs" not in stanza, f"{GATE}'s `{kind}` stanza needs another job: every kind runs side by side"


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
        for job, node in tree["jobs"].children.items():
            minutes = node.children.get("timeout-minutes")
            assert minutes is not None, f"{path.name}: job `{job}` has no timeout-minutes (the ceiling is per job)"
            assert minutes.value.isdigit() and int(minutes.value) <= CEILING_MINUTES, (
                f"{path.name}: job `{job}` may run {minutes.value} minutes, past the gate's ceiling of {CEILING_MINUTES}"
            )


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


# --- the reader itself ---------------------------------------------------------------------------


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
