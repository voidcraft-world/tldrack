"""scripts/review_double.py runs only inside the seal of a dev rack. No rack is started here: the double behind the real
routes is `bridge/tests/test_review_routes.py`'s."""

from __future__ import annotations

import json
import os
import pty
import re
import select
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dev_rack
import review_double

SCRIPTS = Path(review_double.__file__).parent


@pytest.fixture
def seal():
    """A sealed rack's record and environment, as `start` leaves them, with no bridge."""
    root = dev_rack._short_root("review-double-test-") / "rack"
    env = dev_rack.sealed_env(root, base={"PATH": os.environ["PATH"], "HOME": str(root)})
    dev_rack.Rack(str(root.resolve()), dev_rack.DEV_PORT, dev_rack.DEV_STATUS_PORT, ["tldrack"], None).save()
    yield root.resolve(), env
    dev_rack.shutil.rmtree(root.parent, ignore_errors=True)


def test_inside_the_seal_it_finds_the_racks_root(seal):
    root, env = seal
    assert review_double.sealed_root(env) == root


@pytest.mark.parametrize(
    "changed",
    [
        {"TLDRACK_CONFIG_DIR": None},
        {"TLDRACK_CONFIG_DIR": "/nowhere/config"},
        {"TLDRACK_STATE_DIR": "/nowhere/state"},
        {"TLDRACK_DATA_DIR": None},
        {"TMUX_TMPDIR": "/nowhere/tmux"},
        {"TLDRACK_PORT": "7681"},
        {"TLDRACK_STATUS_PORT": None},
    ],
    ids=str,
)
def test_an_environment_that_is_not_the_seals_is_refused(seal, changed):
    env = {name: value for name, value in {**seal[1], **changed}.items() if value is not None}
    with pytest.raises(dev_rack.RackError):
        review_double.sealed_root(env)


def test_a_record_that_names_the_live_ports_is_refused(seal):
    root, env = seal
    dev_rack.Rack(str(root), *dev_rack.LIVE_PORTS, ["tldrack"], None).save()
    live = {**env, "TLDRACK_PORT": str(dev_rack.LIVE_PORTS[0]), "TLDRACK_STATUS_PORT": str(dev_rack.LIVE_PORTS[1])}
    with pytest.raises(dev_rack.RackError):
        review_double.sealed_root(live)


def test_a_port_on_the_command_line_is_the_seals_too(seal):
    env = seal[1]
    review_double.refuse_other_ports(["up", "--port", "7781", "--status-port=7791"], env)
    for argv in (["--port", "7681"], ["--status-port=7682"], ["up", "--port", "7781", "--port", "9000"], ["--port"]):
        with pytest.raises(dev_rack.RackError):
            review_double.refuse_other_ports(argv, env)


def test_with_no_answer_of_a_tests_own_it_answers_the_packet_it_got(tmp_path):
    (tmp_path / "packets").mkdir()
    client = tmp_path / "claude"
    client.write_text(review_double.CLIENT.format(python=sys.executable, version="1", here=str(tmp_path)), encoding="utf-8")
    sent = {"tasks": [{"id": "t1"}], "evidence": [{"id": "e7"}]}
    argv = [sys.executable, str(client), "--session-id", "one"]
    ran = subprocess.run(argv, input=json.dumps(sent), capture_output=True, text=True, timeout=30)
    answer = json.loads(ran.stdout.splitlines()[-1])["structured_output"]
    assert set(answer) == {"coverage", "concerns"}
    assert [row["evidence"] for row in answer["coverage"]] == [["e7"]]
    assert json.loads((tmp_path / "packets" / "one.json").read_text(encoding="utf-8")) == sent


@pytest.fixture
def workers(tmp_path) -> dict[str, str]:
    """The environment of a pane whose agent CLIs are the double's. A `tmux` that knows one session stands beside them."""
    env = review_double.double_workers(tmp_path, {"PATH": os.environ["PATH"]})
    programs = tmp_path / review_double.FOLDER / "bin"
    review_double.write_program(programs / "tmux", "#!/bin/sh\necho wt-one\n")
    review_double.write_program(programs / "tldrack", '#!/bin/sh\necho "the brief of $*"\n')
    return {**env, "TMUX_PANE": "%1", "TLDRACK_STATUS_PORT": "9"}  # nothing listens there: a hook is lost


@pytest.mark.parametrize("cli", ["claude", "codex"])
def test_a_worker_double_answers_what_the_bridge_asks_before_a_spawn(workers, cli):
    """On a terminal too: a bridge in a pane hands its own on."""
    controller, terminal = pty.openpty()
    said = {}
    for asked in ("--help", "auth status", "login status", "agents --json"):
        argv = [cli, *asked.split()]
        said[asked] = subprocess.run(
            argv, env=workers, stdin=terminal, capture_output=True, text=True, timeout=30, check=True
        ).stdout
    os.close(controller)
    os.close(terminal)
    assert {"--permission-mode", "--approve-for-me", "--no-daemon"} <= {line.split()[0] for line in said["--help"].splitlines()}
    assert json.loads(said["auth status"])["loggedIn"] is True and "ChatGPT" in said["login status"]
    assert said["agents --json"].strip() == ""


def drew(controller: int) -> bytes:
    """What a worker drew next, or a failure: never a wait without end."""
    ready, _, _ = select.select([controller], [], [], 30)
    assert ready, "the worker drew nothing"
    return os.read(controller, 4096)


LEAD_LINE = '<lead-message from="a" run="b" step="c"/> You are a worker. Your brief: run `tldrack lead brief`. Work.'
FIX_LINE = "<rack-fix/> You are the agent of one fix job. Run `tldrack fix brief` and follow what it prints."


@pytest.mark.parametrize(
    ("cli", "empty", "line", "command"),
    [
        ("claude", "\u276f", LEAD_LINE, "lead brief"),
        ("codex", "Ask Codex to do anything", LEAD_LINE, "lead brief"),
        ("claude", "\u276f", FIX_LINE, "fix brief"),
    ],
)
def test_a_worker_double_runs_the_command_its_first_line_names(workers, tmp_path, cli, empty, line, command):
    here = tmp_path / review_double.FOLDER
    controller, terminal = pty.openpty()
    worker = subprocess.Popen([cli], env=workers, stdin=terminal, stdout=terminal, stderr=terminal)
    try:
        drawn = b""
        while empty.encode() not in drawn:
            drawn += drew(controller)
        os.write(controller, line.encode() + b"\r")
        while not (here / "workers" / "wt-one.json").exists():
            drew(controller)
    finally:
        worker.kill()
        worker.wait(timeout=10)
        os.close(controller)
        os.close(terminal)
    ran = json.loads((here / "workers" / "wt-one.json").read_text(encoding="utf-8"))
    assert ran == {"cli": cli, "command": f"tldrack {command}", "status": 0, "said": f"the brief of {command}\n"}


@pytest.mark.parametrize("cli", ["claude", "codex"])
def test_a_speed_cases_key_is_told_with_its_times_and_runs_nothing(workers, tmp_path, cli):
    here = tmp_path / review_double.FOLDER
    record = here / "probes" / "1.jsonl"
    controller, terminal = pty.openpty()
    worker = subprocess.Popen([cli], env=workers, stdin=terminal, stdout=terminal, stderr=terminal)
    try:
        drew(controller)
        drawn = b""
        for nonce in ("0123456789abcdef", "fedcba9876543210"):
            os.write(controller, f"speed-probe {nonce}\r".encode())
            while f"received {nonce}".encode() not in drawn:
                drawn += drew(controller)
    finally:
        worker.kill()
        worker.wait(timeout=10)
        os.close(controller)
        os.close(terminal)
    told = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
    assert [one["nonce"] for one in told] == ["0123456789abcdef", "fedcba9876543210"]
    assert all(0 < one["first"]["monotonic_ns"] <= one["last"]["monotonic_ns"] for one in told)
    assert not (here / "workers" / "wt-one.json").exists()


@pytest.mark.parametrize("cli", ["claude", "codex"])
def test_a_worker_double_runs_what_the_prompt_on_its_command_line_names_then_takes_lines(workers, tmp_path, cli):
    """A playbook step's session starts with its first prompt, and with nothing before it on a CLI that needs no option."""
    ran = tmp_path / "ran"
    review_double.write_program(tmp_path / review_double.FOLDER / "bin" / "tldrack", f'#!/bin/sh\necho "$*" >> {ran}\n')
    controller, terminal = pty.openpty()
    prompt = "You are the agent of one step. Run `tldrack playbook brief` and follow what it prints."
    worker = subprocess.Popen([cli, prompt], env=workers, stdin=terminal, stdout=terminal, stderr=terminal)
    try:
        while not ran.exists():
            drew(controller)
        os.write(controller, b"tldrack playbook done\r")
        while ran.read_text(encoding="utf-8") != "playbook brief\nplaybook done\n":
            drew(controller)
        record = json.loads((tmp_path / review_double.FOLDER / "workers" / "wt-one.json").read_text(encoding="utf-8"))
        assert record == {"cli": cli, "command": "tldrack playbook brief", "status": 0, "said": ""}
    finally:
        worker.kill()
        worker.wait(timeout=10)
        os.close(controller)
        os.close(terminal)


@pytest.mark.skipif(shutil.which("zsh") is None, reason="an agent's pane runs zsh")
def test_a_worker_starts_where_anyone_may_write_to_a_completion_directory(workers, tmp_path):
    """GitHub's Ubuntu runner. Its /etc/zsh/zshrc cannot be put here, so its last lines stand in the next file zsh reads."""
    loose = tmp_path / "loose"
    loose.mkdir()
    loose.chmod(0o777)
    ubuntu = f'fpath=({loose} $fpath)\nif [[ -z "$skip_global_compinit" ]]; then\n  autoload -U compinit\n  compinit -D\nfi\n'
    (Path(workers["ZDOTDIR"]) / ".zshrc").write_text(ubuntu, encoding="utf-8")
    controller, terminal = pty.openpty()
    pane = {**workers, "HOME": str(tmp_path), "TERM": "xterm-256color"}
    argv = ["zsh", "-lic", "claude --permission-mode auto"]
    worker = subprocess.Popen(argv, env=pane, stdin=terminal, stdout=terminal, stderr=terminal, start_new_session=True)
    drawn = b""
    try:
        while "\u276f".encode() not in drawn:
            assert b"insecure directories" not in drawn, "zsh asks before the worker starts"
            drawn += drew(controller)
    finally:
        worker.kill()
        worker.wait(timeout=10)
        os.close(controller)
        os.close(terminal)


def test_the_draw_is_named_before_the_command_alone():
    assert review_double.take_draw(["--lesson-draw", "0.9", "up", "--port", "1"]) == (["up", "--port", "1"], 0.9)
    assert review_double.take_draw(["up", "--lesson-draw", "0.9"]) == (["up", "--lesson-draw", "0.9"], None)
    for argv in (
        ["--lesson-draw"],
        ["--lesson-draw", "1"],
        ["--lesson-draw", "-0.1"],
        ["--lesson-draw", "nan"],
        ["--lesson-draw", "up"],
    ):
        with pytest.raises(dev_rack.RackError):
            review_double.take_draw(argv)


def test_run_as_a_plain_cli_it_starts_nothing():
    env = {"PATH": os.environ["PATH"], "HOME": "/nowhere"}
    ran = subprocess.run(
        [sys.executable, str(SCRIPTS / "review_double.py"), "status"], env=env, capture_output=True, text=True, timeout=30
    )
    assert ran.returncode == 1 and ran.stdout == "" and "only inside a sealed dev rack" in ran.stderr


def test_the_shipped_bridge_names_the_double_nowhere_but_in_one_note():
    """No flag, setting or variable of the package reaches it."""
    package = SCRIPTS.parent / "bridge" / "tldrack"
    named = {path.name: path.read_text(encoding="utf-8").count("review_double") for path in package.rglob("*.py")}
    assert {name: count for name, count in named.items() if count} == {"main.py": 1}


def gh(env: dict[str, str], *argv: str) -> tuple[int, str]:
    ran = subprocess.run(["gh", *argv], env=env, capture_output=True, text=True, timeout=30)
    return ran.returncode, ran.stdout


def merge(number: int = 12, head: str = "a" * 40, *more: str) -> list[str]:
    return ["pr", "merge", str(number), "--repo", "example/shop", "--squash", "--match-head-commit", head, *more]


def test_its_github_opens_nothing_and_merges_nothing_that_no_test_described(workers, tmp_path):
    pulls = {
        12: {"state": "open", "branch": "FIX-00000001", "head": "a" * 40, "checks": "red"},
        13: {"state": "closed", "branch": "FIX-00000001", "head": "a" * 40},
        14: "open",
    }
    known = {f"https://github.com/example/shop/pull/{number}": one for number, one in pulls.items()}
    for said in ({}, known):
        (tmp_path / review_double.FOLDER / "pulls.json").write_text(json.dumps(said), encoding="utf-8")
        for argv in (merge(12), merge(13), merge(14), merge(15), ["pr", "create"], ["pr", "view"], ["api", "user"], ["api"], []):
            assert gh(workers, *argv) == (1, ""), argv


def test_its_github_merges_one_that_a_test_described_once_and_at_its_commit(workers, tmp_path):
    link = "https://github.com/example/shop/pull/12"
    file = tmp_path / review_double.FOLDER / "pulls.json"
    file.write_text(json.dumps({link: {"state": "open", "branch": "FIX-00000001", "head": "a" * 40}}), encoding="utf-8")
    view = ["pr", "view", "12", "--repo", "example/shop", "--json", "state"]
    assert json.loads(gh(workers, *view)[1])["statusCheckRollup"][0]["conclusion"] == "SUCCESS"
    for refused in (merge(head="b" * 40), merge(12, "a" * 40, "--admin"), merge(12, "a" * 40, "--auto")):
        assert gh(workers, *refused) == (1, ""), refused
    assert gh(workers, *merge())[0] == 0 and json.loads(gh(workers, *view)[1])["state"] == "MERGED"
    assert gh(workers, *merge()) == (1, "")


def test_what_reads_as_githubs_is_fetched_from_the_racks_own_origin(workers, tmp_path):
    """And nothing else goes over its `ssh`."""
    who = ["-c", "user.name=a", "-c", "user.email=a@example.org"]
    subprocess.run(["git", "init", "-q", "-b", "main", tmp_path / "shop"], check=True)
    subprocess.run(["git", *who, "-C", tmp_path / "shop", "commit", "-q", "--allow-empty", "-m", "Start"], check=True)
    subprocess.run(["git", "clone", "-q", "--bare", tmp_path / "shop", tmp_path / "origin.git"], check=True)
    ssh = tmp_path / review_double.FOLDER / "bin" / "ssh"
    listed = ["git", "-c", f"core.sshCommand={ssh}", "ls-remote", "git@github.com:example/shop.git", "refs/heads/main"]
    assert "refs/heads/main" in subprocess.run(listed, env=workers, capture_output=True, text=True, check=True, timeout=30).stdout
    assert subprocess.run(["ssh", "example.org", "ls"], env=workers, capture_output=True, timeout=30).returncode == 255


def test_a_turn_is_judged_done_only_while_a_test_says_so(tmp_path):
    class Store:
        def __init__(self) -> None:
            self.landed: list[tuple] = []

        def begin_open_work(self, _session: str, ended_at: float | None = None) -> int | None:
            return 7

        def turn_ended(self, _session: str, _token: int) -> float:
            return 5.0

        def set_open_work(self, *verdict: object) -> None:
            self.landed.append(verdict)

    flag, store = tmp_path / "checkmark", Store()
    review_double.draw_checkmarks(Store, flag)
    assert store.begin_open_work("wt-one") == 7 and store.landed == []
    flag.touch()
    assert store.begin_open_work("wt-one", 5.0) == 7
    ((session, token, verdict),) = store.landed
    assert (session, token, verdict["ended_at"]) == ("wt-one", 7, 5.0)


def test_its_github_lists_what_a_test_wrote_and_says_when_it_was_asked(workers, tmp_path):
    here = tmp_path / review_double.FOLDER
    listing = ["pr", "list", "--limit", "300", "--json", "number,headRefName", "--state"]
    assert gh(workers, "auth", "status")[0] != 0  # no list, no repository: as every other journey has it
    assert gh(workers, *listing, "open")[0] != 0
    rows = [{"number": 401, "headRefName": "a", "state": "OPEN"}, {"number": 402, "headRefName": "b", "state": "MERGED"}]
    (here / "index.json").write_text(json.dumps(rows), encoding="utf-8")
    before = time.monotonic_ns()
    assert gh(workers, "auth", "status")[0] == 0
    assert json.loads(gh(workers, *listing, "open")[1]) == [{"number": 401, "headRefName": "a"}]
    assert [row["number"] for row in json.loads(gh(workers, *listing, "all")[1])] == [401, 402]
    look = ["api", "-i", "repos/{owner}/{repo}/pulls?state=open"]
    said = gh(workers, *look)[1]
    assert said.startswith("HTTP/2.0 200") and json.loads(said.partition("\n\n")[2]) == [[401, "a", None]]
    tag = re.search('Etag: ("[0-9a-f]+")', said)[1]
    assert gh(workers, *look, "-H", f"If-None-Match: {tag}")[1].startswith("HTTP/2.0 304")
    query = "query=query { repository { p401: pullRequest(number:401) { state } p9: pullRequest(number:9) { state } } }"
    status, said = gh(workers, "api", "graphql", "-f", query)
    repository = json.loads(said)["data"]["repository"]
    assert status == 0 and list(repository) == ["p401"]
    assert (repository["p401"]["state"], repository["p401"]["mergeable"]) == ("OPEN", "MERGEABLE")
    told = [json.loads(line) for line in (here / "index-answers.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(line["asked"], line["states"]) for line in told] == [
        ("open", {"401": "OPEN"}),
        ("all", {"401": "OPEN", "402": "MERGED"}),
        ("open", {"401": "OPEN"}),  # and no line for the 304
    ]
    assert before < told[0]["monotonic_ns"] < told[1]["monotonic_ns"] < time.monotonic_ns()
    assert gh(workers, *merge())[0] != 0  # what else it is asked is `pulls.json`'s, which this test did not write
