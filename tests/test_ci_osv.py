"""scripts/ci_osv.py: the osv workflow's scan finds every tracked lockfile, root and nested, reports each,
hands them all to one scanner call in git's order, refuses an empty set and exits with the scanner's status.

    uvx --from pytest==9.2.0 pytest -q tests/test_ci_osv.py

Nothing here downloads or runs osv-scanner. Each case builds a throwaway repository (`git init` and `git add`
only: an index, no commit), and the scanner is a recorder that writes the argv it was given and exits with
the status the case asks for. The Bash block the script replaced is kept below, word for word, and runs on
the same fixture beside the script: the two must agree on stdout, the scanner's argv and the exit status.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci_osv.py"
WORKFLOW = ROOT / ".github" / "workflows" / "osv.yml"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import ci_osv  # noqa: E402
import test_workflows  # noqa: E402

#: The osv workflow's `Scan every tracked lockfile` step before scripts/ci_osv.py, as it ran there: the parity
#: reference. A revert of the commit that switched the workflow puts exactly this back in it.
OLD_SCAN_BLOCK = """\
LOCKFILES=(uv.lock poetry.lock pdm.lock Pipfile.lock pylock.toml 'requirements*.txt'
           package-lock.json npm-shrinkwrap.json pnpm-lock.yaml yarn.lock bun.lock
           gradle.lockfile verification-metadata.xml Cargo.lock go.mod Gemfile.lock composer.lock)
specs=()
for name in "${LOCKFILES[@]}"; do specs+=(":(glob)$name" ":(glob)**/$name"); done
args=()
while IFS= read -r file; do
  echo "scanning $file"
  args+=(--lockfile "$file")
done < <(git ls-files -- "${specs[@]}")
[ "${#args[@]}" -gt 0 ] || { echo "::error::no tracked lockfile found: the scan would pass on nothing"; exit 1; }
"$RUNNER_TEMP/osv-scanner" scan source --config osv-scanner.toml "${args[@]}"
"""
#: GitHub's own `shell: bash` on a Linux runner, the shell the old step ran in.
GITHUB_BASH = ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c"]

#: Tracked and under a lockfile name: scanned. Root and nested, every ecosystem the scanner reads here, a
#: directory with a space in its name, and both of the `requirements*.txt` spellings.
TRACKED = (
    "uv.lock",
    "package-lock.json",
    "requirements.txt",
    "requirements-dev.txt",
    "ui/package-lock.json",
    "my project/yarn.lock",
    "bridge/uv.lock",
    "deep/er/still/pnpm-lock.yaml",
    "android/app/gradle.lockfile",
    "android/gradle/verification-metadata.xml",
    "crates/core/Cargo.lock",
    "tools/go.mod",
    "Gemfile.lock",
    "web/bun.lock",
    "php/composer.lock",
    "py/poetry.lock",
    "py/pdm.lock",
    "py/Pipfile.lock",
    "py/pylock.toml",
    "js/npm-shrinkwrap.json",
)
#: Tracked and only like a lockfile: never scanned.
LOOKALIKES = (
    "package-lock.json.bak",
    "my-uv.lock",
    "uv.lock.orig",
    "docs/requirements.md",
    "requirements/notes.txt",
    "android/gradle/libs.versions.toml",
    "go.sum",
)
#: Under a lockfile name but never added: never scanned.
UNTRACKED = ("stray/uv.lock", "ui/node_modules/dep/package-lock.json", "yarn.lock")


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def make_repo(root: Path, tracked: tuple[str, ...], untracked: tuple[str, ...] = ()) -> Path:
    """A throwaway repository whose index holds `tracked`, and `untracked` on disk beside it."""
    repo = root / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    for name in (*tracked, *untracked):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(f"{name}\n")
    if tracked:
        git(repo, "add", "--", *tracked)
    return repo


def make_scanner(root: Path, status: int) -> tuple[Path, Path]:
    """A recording osv-scanner at `<runner temp>/osv-scanner`: one JSON line of its argv per call to `record`,
    a line of output of its own, then `status`."""
    runner = root / "runner"
    runner.mkdir()
    record = root / "record.jsonl"
    scanner = runner / "osv-scanner"
    scanner.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"with open({str(record)!r}, 'a') as out:\n"
        "    out.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "print('scanner: done', flush=True)\n"
        f"sys.exit({status})\n"
    )
    scanner.chmod(0o755)
    return scanner, record


def calls(record: Path) -> list[list[str]]:
    return [json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []


def run_old(repo: Path, scanner: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "RUNNER_TEMP": str(scanner.parent)}
    return subprocess.run([*GITHUB_BASH, OLD_SCAN_BLOCK], cwd=repo, env=env, capture_output=True, text=True, check=False)


def run_new(repo: Path, scanner: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--scanner", str(scanner)], cwd=repo, capture_output=True, text=True, check=False
    )


def both(tmp_path: Path, tracked: tuple[str, ...], untracked: tuple[str, ...], status: int):
    """The old block and the script on one fixture, each with a fresh recorder: (result, scanner calls) each."""
    repo = make_repo(tmp_path, tracked, untracked)
    results = []
    for name, runner in (("old", run_old), ("new", run_new)):
        side = tmp_path / name
        side.mkdir()
        scanner, record = make_scanner(side, status)
        results.append((runner(repo, scanner), calls(record)))
    return results


needs_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="the old block is Bash")


@needs_bash
@pytest.mark.parametrize("status", [0, 1, 127], ids=["clean", "advisories", "scanner-broke"])
def test_the_script_scans_what_the_old_block_scanned_and_exits_as_the_scanner_did(tmp_path, status):
    (old, old_calls), (new, new_calls) = both(tmp_path, TRACKED + LOOKALIKES, UNTRACKED, status)
    assert (new.returncode, new.stdout, new_calls) == (old.returncode, old.stdout, old_calls)
    assert new.returncode == status
    assert len(new_calls) == 1, "one invocation over every file"
    scanned = new_calls[0][5::2]
    assert set(new_calls[0][4::2]) == {"--lockfile"}
    assert sorted(scanned) == sorted(TRACKED), "every tracked lockfile, and no lookalike or untracked file"
    assert scanned == sorted(TRACKED, key=lambda name: name.encode()), "in git's order"
    assert new_calls[0][:4] == ["scan", "source", "--config", "osv-scanner.toml"]
    assert new.stdout.splitlines()[: len(TRACKED)] == [f"scanning {name}" for name in scanned], "each reported first"


@needs_bash
def test_an_empty_set_fails_in_both_and_the_scanner_never_runs(tmp_path):
    (old, old_calls), (new, new_calls) = both(tmp_path, LOOKALIKES, UNTRACKED, status=0)
    assert (new.returncode, new.stdout, new_calls) == (old.returncode, old.stdout, old_calls)
    assert (new.returncode, new_calls) == (1, [])
    assert new.stdout == ci_osv.EMPTY + "\n"


def test_an_empty_index_fails(tmp_path):
    repo = make_repo(tmp_path, ())
    scanner, record = make_scanner(tmp_path, 0)
    result = run_new(repo, scanner)
    assert (result.returncode, result.stdout, calls(record)) == (1, ci_osv.EMPTY + "\n", [])


def test_a_name_git_would_quote_reaches_the_scanner_as_itself(tmp_path):
    """Where the script parts from the old block on purpose: git quotes a path past ASCII in its line output,
    and the old block handed that quoted string, a name no file has, to the scanner."""
    name = "ünï/uv.lock"
    repo = make_repo(tmp_path, (name,))
    scanner, record = make_scanner(tmp_path, 0)
    result = run_new(repo, scanner)
    assert result.returncode == 0
    assert calls(record) == [["scan", "source", "--config", "osv-scanner.toml", "--lockfile", name]]
    assert (repo / name).is_file()


def test_the_pathspecs_cover_each_name_at_the_root_and_below():
    specs = ci_osv.pathspecs()
    assert len(specs) == 2 * len(ci_osv.LOCKFILES)
    for name in ci_osv.LOCKFILES:
        assert {f":(glob){name}", f":(glob)**/{name}"} <= set(specs)


def test_the_script_runs_from_where_it_is_called(tmp_path, monkeypatch):
    """`main` in process, as the workflow's working directory sets it: the root, paths relative to it."""
    repo = make_repo(tmp_path, ("uv.lock", "ui/package-lock.json"))
    scanner, record = make_scanner(tmp_path, 0)
    monkeypatch.chdir(repo)
    assert ci_osv.main(["--scanner", str(scanner)]) == 0
    assert calls(record) == [ci_osv.scanner_argv(str(scanner), ["ui/package-lock.json", "uv.lock"])[1:]]


def workflow_step(name: str) -> test_workflows.Step:
    (step,) = [
        step for step in test_workflows.steps(WORKFLOW.read_text()) if "name" in step.tree and step.tree["name"].value == name
    ]
    return step


def test_the_workflow_scans_through_the_script_with_the_binary_it_checked():
    download = test_workflows.run_lines(workflow_step("osv-scanner 2.7.1, its checksum checked"))
    assert download[0] == 'bin="$RUNNER_TEMP/osv-scanner"'
    assert 'echo "$SHA256  $bin" | sha256sum -c -' in download, "the pinned binary is checked before it runs"
    scan = workflow_step("Scan every tracked lockfile")
    line = 'python3 scripts/ci_osv.py --scanner "$RUNNER_TEMP/osv-scanner"'
    assert test_workflows.run_lines(scan) == [test_workflows.strip(line)], "the scan step runs the script and nothing else"
    assert f"        run: {line}\n" in WORKFLOW.read_text(), "with the path the download step wrote, quoted"
    assert "working-directory" not in scan.tree, "from the root, where `osv-scanner.toml` and every path are"
