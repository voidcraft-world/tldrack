"""scripts/ci_release_assets.py: the release workflow's publication creates a new tag's release with its
tarballs (a prerelease for an `-rc` tag) or replaces the files of one already there, and exits as `gh` did.

    uvx --from pytest==9.2.0 pytest -q tests/test_ci_release_assets.py

Nothing here reaches GitHub. `gh` is a recorder placed first on PATH: it writes each call's argv, working
directory and token to a file, prints a line to each stream, and answers `release view` as the case says
(the release exists, or not) and `create` and `upload` with the status the case asks for. The Bash block the
script replaced is kept below, word for word, and runs in GitHub's own `bash` beside the script on the same
fixture: the two must agree on every `gh` call in order, on stdout, on stderr and on the exit status.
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
SCRIPT = ROOT / "scripts" / "ci_release_assets.py"
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import ci_release_assets  # noqa: E402
import test_workflows  # noqa: E402

STEP = "Publish the release"
#: release.yml's `Publish the release` step before scripts/ci_release_assets.py, as it ran there: the parity
#: reference. A revert of the commit that switched the workflow puts exactly this back in it.
OLD_PUBLISH_BLOCK = """\
if gh release view "$TAG" >/dev/null 2>&1; then
  # A re-run of this job: replace the files, keep the release and its notes.
  gh release upload "$TAG" "$OUT"/tldrack-*.tgz --clobber
else
  flags=(--verify-tag --title "tldrack ${TAG#v}" --generate-notes)
  case "$TAG" in *-*) flags+=(--prerelease) ;; esac
  gh release create "$TAG" "$OUT"/tldrack-*.tgz "${flags[@]}"
fi
"""
#: GitHub's own `shell: bash` on a Linux runner, the shell the old step ran in.
GITHUB_BASH = ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c"]
TOKEN = "fake-token"

#: What pack.py writes, and more: three tarballs whose byte order is not the order they were written in.
TARBALLS = ("tldrack-ui-0.1.0.tgz", "tldrack-schemas-0.1.0.tgz", "tldrack-Zeta-0.1.0.tgz")
#: Beside them and never published: the checksums, other names, other endings, a tarball one level down.
BESIDE = ("SHA256SUMS", "other-0.1.0.tgz", "tldrack-ui-0.1.0.tgz.part", "tldrack-ui-0.1.0.tar.gz", "sub/tldrack-x.tgz")


def make_out(root: Path, names: tuple[str, ...]) -> Path:
    """The pack's output directory, under a runner temp whose path holds a space."""
    out = root / "runner temp" / "release"
    out.mkdir(parents=True)
    for name in names:
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(name.encode())
    return out


def make_gh(root: Path, exists: bool, status: int) -> tuple[Path, Path]:
    """A recording `gh` in `<root>/bin`: one JSON line per call to `record`, a line on stdout and one on stderr,
    then 0 or 1 for `release view` (as `exists` says) and `status` for anything else."""
    bin_dir = root / "bin"
    bin_dir.mkdir(parents=True)
    record = root / "record.jsonl"
    gh = bin_dir / "gh"
    gh.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        f"with open({str(record)!r}, 'a') as out:\n"
        "    out.write(json.dumps({'argv': args, 'cwd': os.getcwd(), 'token': os.environ.get('GH_TOKEN')}) + '\\n')\n"
        "verb = ' '.join(args[:2])\n"
        "print(f'gh {verb}: out', flush=True)\n"
        "print(f'gh {verb}: err', file=sys.stderr, flush=True)\n"
        f"sys.exit(({0 if exists else 1}) if args[:2] == ['release', 'view'] else {status})\n"
    )
    gh.chmod(0o755)
    return gh, record


def calls(record: Path) -> list[dict]:
    return [json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []


def env_for(bin_dir: Path, **extra: str) -> dict[str, str]:
    # LC_ALL=C: Bash's glob sorts by the locale; the runner's C.UTF-8 and C both give byte order.
    return {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "GH_TOKEN": TOKEN, "LC_ALL": "C", **extra}


def run_old(cwd: Path, bin_dir: Path, tag: str, out: Path) -> subprocess.CompletedProcess[str]:
    env = env_for(bin_dir, TAG=tag, OUT=str(out))
    return subprocess.run([*GITHUB_BASH, OLD_PUBLISH_BLOCK], cwd=cwd, env=env, capture_output=True, text=True, check=False)


def run_new(cwd: Path, bin_dir: Path, tag: str, out: Path) -> subprocess.CompletedProcess[str]:
    argv = [sys.executable, str(SCRIPT), f"--tag={tag}", "--dir", str(out)]
    return subprocess.run(argv, cwd=cwd, env=env_for(bin_dir), capture_output=True, text=True, check=False)


def both(tmp_path: Path, tag: str, names: tuple[str, ...], exists: bool, status: int):
    """The old block and the script on one output directory, from one workspace, each with a fresh `gh`:
    (result, gh calls) each."""
    out = make_out(tmp_path, names)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    results = []
    for name, runner in (("old", run_old), ("new", run_new)):
        gh, record = make_gh(tmp_path / name, exists, status)
        results.append((runner(workspace, gh.parent, tag, out), calls(record)))
    return out, workspace, results


needs_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="the old block is Bash")

CASES = [
    pytest.param("v0.1.0", False, 0, id="new-final"),
    pytest.param("v0.1.0-rc.1", False, 0, id="new-rc"),
    pytest.param("v0.1.0", True, 0, id="rerun-final"),
    pytest.param("v0.1.0-rc.2", True, 0, id="rerun-rc"),
    pytest.param("v0.1.0", False, 1, id="create-failed"),
    pytest.param("v0.1.0-rc.1", True, 4, id="upload-failed"),
]


@needs_bash
@pytest.mark.parametrize(("tag", "exists", "status"), CASES)
def test_the_script_calls_gh_as_the_old_block_did_and_exits_as_gh_did(tmp_path, tag, exists, status):
    out, workspace, ((old, old_calls), (new, new_calls)) = both(tmp_path, tag, TARBALLS + BESIDE, exists, status)
    assert (new.returncode, new.stdout, new.stderr, new_calls) == (old.returncode, old.stdout, old.stderr, old_calls)
    assert new.returncode == status
    files = [str(out / name) for name in sorted(TARBALLS, key=str.encode)]
    assert files[0].endswith("tldrack-Zeta-0.1.0.tgz"), "byte order: an upper-case name first"
    if exists:
        publish = ["release", "upload", tag, *files, "--clobber"]
    else:
        flags = ["--verify-tag", "--title", f"tldrack {tag[1:]}", "--generate-notes"]
        publish = ["release", "create", tag, *files, *flags, *(["--prerelease"] if "-" in tag else [])]
    assert [call["argv"] for call in new_calls] == [["release", "view", tag], publish], "a view, then one publish"
    assert {(call["cwd"], call["token"]) for call in new_calls} == {(os.path.realpath(workspace), TOKEN)}
    verb = " ".join(publish[:2])
    assert (new.stdout, new.stderr) == (f"gh {verb}: out\n", f"gh {verb}: err\n"), "the view's output is dropped"


@needs_bash
def test_one_tarball_alone_is_published_alone(tmp_path):
    out, _, ((old, old_calls), (new, new_calls)) = both(tmp_path, "v1.2.3", ("tldrack-ui-1.2.3.tgz",), False, 0)
    assert (new.returncode, new.stdout, new.stderr, new_calls) == (old.returncode, old.stdout, old.stderr, old_calls)
    assert new_calls[1]["argv"][:5] == ["release", "create", "v1.2.3", str(out / "tldrack-ui-1.2.3.tgz"), "--verify-tag"]


@needs_bash
def test_an_empty_set_publishes_nothing(tmp_path):
    """Where the script parts from the old block on purpose: the block's unmatched glob stayed a literal path,
    so it viewed and then failed inside `gh create` on a file no one wrote. The script never calls `gh`."""
    out, _, ((old, old_calls), (new, new_calls)) = both(tmp_path, "v0.1.0", BESIDE, False, 1)
    assert [call["argv"][:2] for call in old_calls] == [["release", "view"], ["release", "create"]]
    assert old_calls[1]["argv"][3] == f"{out}/tldrack-*.tgz"
    assert (new.returncode, new.stdout, new.stderr, new_calls) == (1, ci_release_assets.EMPTY.format(dir=out) + "\n", "", [])


@pytest.mark.parametrize(
    ("tag", "version", "prerelease"),
    [
        ("v0.1.0", "0.1.0", False),
        ("v0.1.0-rc.1", "0.1.0-rc.1", True),
        ("v10.0.0-beta", "10.0.0-beta", True),
        ("vv1", "v1", False),
    ],
)
def test_the_title_and_the_prerelease_flag_read_the_tag(tag, version, prerelease):
    argv = ci_release_assets.create_argv(tag, ["a.tgz"])
    assert argv[:5] == ["gh", "release", "create", tag, "a.tgz"]
    assert argv[5:9] == ["--verify-tag", "--title", f"tldrack {version}", "--generate-notes"]
    assert ("--prerelease" in argv) is prerelease


def test_a_tag_that_looks_like_a_flag_stays_the_tag(tmp_path, monkeypatch):
    """`--tag=` binds the value whatever it starts with; the workflow passes it that way."""
    out = make_out(tmp_path, TARBALLS)
    gh, record = make_gh(tmp_path, exists=True, status=0)
    monkeypatch.setenv("PATH", f"{gh.parent}{os.pathsep}{os.environ['PATH']}")
    assert ci_release_assets.main(["--tag=--clobber", "--dir", str(out)]) == 0
    assert calls(record)[0]["argv"] == ["release", "view", "--clobber"]


def test_the_script_runs_in_process_with_a_relative_dir(tmp_path, monkeypatch):
    """`main` in process, from the workspace: a relative `--dir` reaches `gh` as relative paths, as the glob gave."""
    make_out(tmp_path, TARBALLS + BESIDE)
    gh, record = make_gh(tmp_path, exists=False, status=0)
    monkeypatch.setenv("PATH", f"{gh.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.chdir(tmp_path)
    assert ci_release_assets.main(["--tag=v0.1.0", "--dir", "runner temp/release"]) == 0
    expected = [os.path.join("runner temp/release", name) for name in sorted(TARBALLS, key=str.encode)]
    assert calls(record)[1]["argv"][3:6] == expected


def workflow_step(name: str) -> test_workflows.Step:
    (step,) = [
        step for step in test_workflows.steps(WORKFLOW.read_text()) if "name" in step.tree and step.tree["name"].value == name
    ]
    return step


def test_the_workflow_publishes_through_the_script_with_the_tag_from_env():
    publish = workflow_step(STEP)
    line = 'python3 scripts/ci_release_assets.py --tag="$TAG" --dir "$OUT"'
    assert test_workflows.run_lines(publish) == [test_workflows.strip(line)], "the step runs the script and nothing else"
    assert f"        run: {line}\n" in WORKFLOW.read_text(), "the tag and the directory from env, quoted, the tag bound by `=`"
    assert publish.tree["env"].children["GH_TOKEN"].value == "${{ github.token }}", "gh's token, set on this step only"
    assert "working-directory" not in publish.tree, "from the checkout's root, where scripts/ is"
    text = WORKFLOW.read_text()
    assert "TAG: ${{ github.ref_name }}" in text, "the tag reaches the step through the job's env"
    names = [step.tree["name"].value for step in test_workflows.steps(text) if "name" in step.tree]
    assert names.index("Build, pack and check both packages") < names.index(STEP), "the pack writes $OUT first"
    assert names.index(STEP) + 1 == names.index("The uploaded files are the checked files"), "then the checksum"
