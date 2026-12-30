"""`tldrack playbook` against a real `POST /playbook/step`: the session that the engine started reads its job and ends its step,
known by its pane alone, and everybody else gets a sentence.

The rack is `test_memory_routes.build_rack`'s, with a stand-in tmux that the engine starts its sessions in. The words of a
brief are `test_playbook_brief.py`'s, and what a verb does to a step is `test_playbook_store.py`'s.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from click.testing import CliRunner

from tldrack import main as main_module
from tldrack import playbook_cli
from tldrack.features import PLAYBOOKS
from tldrack.mission_cli import BridgeRefused, BridgeUnreachable
from tldrack.playbook_cli import playbook
from tldrack.playbooks.brief import brief_text
from tldrack.playbooks.engine import FIRST_PROMPT
from tldrack.playbooks.step_routes import NO_STORE, NO_TMUX, OFF
from tldrack.playbooks.store import PlaybookRefused, run_row
from tldrack.playbooks.wire import PLAYBOOK_CAVEATS_MAX, PLAYBOOK_SUB_STEPS_MAX

from test_memory_routes import EVIL, PANE_OF, Rack, build_rack
from test_playbook_brief import brief_of
from test_playbook_store import agent, body_of, directories, press, saved, states

NO_STEP = "this session holds no step of a playbook run"


class Steps:
    """A rack whose playbook sessions are in tmux by name, each in the pane of that name (`test_memory_routes.PANES`)."""

    def __init__(self, rack: Rack, root: Path) -> None:
        self.rack, self.root, self.engine = rack, root, rack.handler.playbooks
        self.store = self.engine.store
        self.live: dict[str, dict] = {}
        self.names = iter(("rs-dev-a", "rs-dev-b", "rs-dev-c"))
        self.woken: list[str] = []

    def started(self, start) -> tuple[int, dict]:
        """In place of the bridge's spawn: the stamped session is in tmux from here on."""
        self.live[next(self.names)] = {"title": None, "attached": False, "cwd": start.directory, "lineage": dict(start.lineage)}
        return 201, {"ok": True}

    def run(self, *steps: dict, **asked) -> str:
        body = body_of(*steps)
        playbook_id = saved(self.store, body)
        run = self.store.start_run({"action": "run", "id": playbook_id, "if_rev": 1, **asked}, directories(body)).run["id"]
        self.engine.advance()
        return run

    def says(self, session: str | None, *args: str):
        env = {"TLDRACK_STATUS_PORT": str(self.rack.port), "TMUX_PANE": PANE_OF[session] if session else None}
        return CliRunner().invoke(playbook, list(args), env=env)

    def post(self, body: object, session: str | None = "rs-dev-a", **more) -> tuple[int, dict]:
        response, text = self.rack.call("POST", "/playbook/step", body, pane=PANE_OF.get(session or ""), **more)
        assert response.getheader("Cache-Control") == "no-store"
        return response.status, json.loads(text)


@pytest.fixture
def steps(tmp_path, monkeypatch) -> Iterator[Steps]:
    rack, httpd = build_rack(tmp_path, monkeypatch)
    rack.switches.save({"set": {PLAYBOOKS: True}})
    made = Steps(rack, tmp_path)
    parts = made.engine.rack
    monkeypatch.setattr(main_module, "read_tmux_sessions", lambda: copy.deepcopy(made.live))
    for name, stand_in in {
        "spawn": made.started,
        "pick": lambda _kinds: "a",
        "resolve": lambda directory: directory,
        "changed": lambda: made.woken.append("pages"),
    }.items():
        object.__setattr__(parts, name, stand_in)
    monkeypatch.setattr(made.engine, "wake", lambda: made.woken.append("engine"))
    yield made
    httpd.shutdown()
    httpd.server_close()


def in_directory(steps: Steps, name: str, *after: str, **more) -> dict:
    made = steps.root.resolve() / f"dir-{name}"
    made.mkdir(exist_ok=True)
    return agent(name, str(made), *after, **more)


# ── A step, from its first command to its last ────────────────────────────────────────────────────────────────────


def test_a_started_session_reads_its_job_and_ends_it_and_the_next_one_hears_what_it_said(steps):
    first = in_directory(steps, "soups", instruction="Sort the soups.", skills=["tidy"])
    run = steps.run(first, in_directory(steps, "notes", "soups"), note="Leave the lids.")
    read = steps.says("rs-dev-a", "brief")
    assert read.exit_code == 0 and read.stderr == ""
    assert "> Sort the soups." in read.stdout and "> /tidy" in read.stdout and "> Leave the lids." in read.stdout
    ended = steps.says("rs-dev-a", "done", " Nine soups are sorted. ")
    assert (ended.exit_code, ended.stdout) == (0, "done: Nine soups are sorted.\n")
    assert states(steps.store, run) == {"soups": "done", "notes": "ready"}
    steps.engine.advance()
    assert "> - Step soups (done): Nine soups are sorted." in steps.says("rs-dev-b", "brief").stdout


def test_artifact_holds_the_step_until_its_session_delivers_once(steps, monkeypatch):
    run = steps.run(in_directory(steps, "report", artifact="Comparison"), in_directory(steps, "look", "report"))
    session = "rs-dev-a"
    brief = steps.says(session, "brief").stdout
    assert "> Comparison" in brief and "playbook done --artifact FILE -" in brief
    assert "--artifact FILE" in steps.says(session, "done", "ready").stderr
    assert steps.post({"verb": "done", "text": "ready", "artifact": "https://example.org"})[0] == 400
    receipt = {"key": "12-1234", "id": "a" * 24, "revision": "b" * 64}
    calls = []

    class Canvas:
        def deliver_artifact(self, name, path, headers):
            calls.append((name, path))
            if not Path(path).exists():
                return 400, {"error": "file missing"}
            return 200, {"key": receipt["key"], "artifact": {**receipt, "path": path}}

    monkeypatch.setattr(steps.rack.handler, "plugins", {"agent-canvas": Canvas()})
    source = steps.root / "my report.html"
    args = ("done", "--artifact", str(source), "ready")
    assert "file missing" in steps.says(session, *args).stderr
    assert states(steps.store, run) == {"report": "running", "look": "waiting"}
    source.write_text("file")
    done = steps.says(session, *args)
    assert done.exit_code == 0, done.output
    source.unlink()
    assert "done already" in steps.says(session, *args).stdout
    assert calls == [(session, str(source))] * 2
    assert states(steps.store, run) == {"report": "done", "look": "ready"}
    saved_run = steps.store.run(run)
    assert saved_run["steps"][0]["result"] == "ready"
    assert saved_run["steps"][0]["delivery"] == receipt
    steps.engine.advance()
    assert steps.says("rs-dev-b", "done", "reviewed").exit_code == 0
    steps.live.clear()
    history = steps.store.past_runs({"runs": saved_run["playbook"], "limit": 1})
    row = history["runs"][0]["steps"][0]
    assert row["artifact"] == "Comparison" and row["delivery"] == receipt


def test_only_declared_files_and_valid_canvas_receipts_can_finish(steps, monkeypatch):
    run = steps.run(in_directory(steps, "report", artifact="Comparison"), in_directory(steps, "other"))
    monkeypatch.setattr(steps.rack.handler, "plugins", {})
    args = ("done", "--artifact", "out.html", "ready")
    assert "Agent Canvas" in steps.says("rs-dev-a", *args).stderr
    assert "no planned artifact" in steps.says("rs-dev-b", *args).stderr

    class Broken:
        def deliver_artifact(self, name, path, headers):
            return 200, {"key": "invalid", "artifact": {"id": "outside"}}

    monkeypatch.setattr(steps.rack.handler, "plugins", {"agent-canvas": Broken()})
    assert "invalid Canvas" in steps.says("rs-dev-a", *args).stderr
    assert states(steps.store, run) == {"report": "running", "other": "running"}


def test_another_round_from_a_step_that_ends_no_loop_is_refused_before_its_file_is_read(steps, monkeypatch):
    run = steps.run(in_directory(steps, "report", artifact="Comparison"))

    class Canvas:
        def deliver_artifact(self, name, path, headers):
            raise AssertionError("a refused verb delivers nothing")

    monkeypatch.setattr(steps.rack.handler, "plugins", {"agent-canvas": Canvas()})
    for more in ({}, {"artifact": "/srv/out.html"}):
        status, reply = steps.post({"verb": "done", "text": "not yet", "again": True, **more})
        assert (status, reply["code"]) == (422, "bad_state") and "without `--again`" in reply["error"]
    assert states(steps.store, run) == {"report": "running"}


def test_operator_can_skip_a_missing_artifact_but_cannot_mark_it_done(steps):
    run = steps.run(in_directory(steps, "report", artifact="Comparison"), in_directory(steps, "look", "report"))
    rev = steps.store.run(run)["steps"][0]["rev"]
    with pytest.raises(PlaybookRefused, match="missing artifact"):
        steps.store.settle(press("done", run, "report", rev))
    steps.store.settle(press("skip", run, "report", rev))
    assert states(steps.store, run) == {"report": "skipped", "look": "ready"}
    assert "delivery" not in run_row(steps.store.run(run))["steps"][0]


def test_the_first_prompt_names_a_command_that_is_there():
    assert main_module.main.commands["playbook"] is playbook and set(playbook.commands) == {
        "brief",
        "sub",
        "caveat",
        "ask",
        "done",
        "guide",
        "check",
        "show",
        "propose",
    }
    result = CliRunner().invoke(main_module.main, ["playbook", "--help"], catch_exceptions=False)
    assert "No command here starts one" in " ".join(result.stdout.split())
    assert "`tldrack playbook brief`" in FIRST_PROMPT


def test_a_second_done_keeps_the_first_result_and_wakes_nobody(steps):
    run = steps.run(in_directory(steps, "soups"))
    steps.says("rs-dev-a", "done", "Sorted.")
    assert steps.woken[-2:] == ["pages", "engine"]
    before, woken = steps.store.run(run), list(steps.woken)
    again = steps.says("rs-dev-a", "done", "Sorted twice.")
    assert (again.exit_code, again.stdout) == (0, "done already, and this line was not stored: Sorted.\n")
    assert steps.store.run(run) == before and steps.woken == woken


def test_a_result_can_begin_with_a_dash(steps):
    steps.run(in_directory(steps, "soups"))
    assert steps.says("rs-dev-a", "done", "-3 soups since May").stdout == "done: -3 soups since May\n"


@pytest.mark.parametrize("verb", ["sub", "caveat", "ask", "done"])
def test_the_briefs_own_command_runs_nothing_that_its_line_names(tmp_path, verb):
    """The command as the brief shows it, in a real shell, with a line that an agent would write."""
    line = 'May I run `touch ran` or $(touch ran), Jo\'s "way"?'
    brief = brief_text(brief_of()).splitlines()
    at = brief.index(f"tldrack playbook {verb} - <<'EOF'")
    assert brief[at + 2] == "EOF"
    seen = "tldrack() { printf '%s|' \"$@\"; cat; }\n"
    ran = subprocess.run(
        ["sh", "-c", seen + "\n".join([brief[at], line, "EOF"])], cwd=tmp_path, capture_output=True, text=True, check=True
    )
    assert ran.stdout == f"playbook|{verb}|-|{line}\n" and list(tmp_path.iterdir()) == []


def test_a_line_on_stdin_arrives_as_it_is(monkeypatch):
    sent = []
    monkeypatch.setattr(playbook_cli, "call", lambda _route, body, **_more: sent.append(body) or {"result": body["text"]})
    line = "Ran `make tidy` for $5, Jo's way"
    for verb in ("ask", "done"):
        assert CliRunner().invoke(playbook, [verb, "-"], input=f"{line}\n").exit_code == 0
        assert CliRunner().invoke(playbook, [verb, "-"], input="one\ntwo\n").exit_code == 2
    assert sent == [{"verb": "ask", "text": line}, {"verb": "done", "text": line}]


def test_done_names_the_sub_steps_that_are_open(steps):
    run = steps.run(in_directory(steps, "soups"))
    for args in (("Sort the lids",), ("Sort the jars",), ("Sort the pans",), ("1", "--done"), ("2", "--doing")):
        assert steps.says("rs-dev-a", "sub", *args).exit_code == 0
    left = "left open: 2. Sort the jars\nleft open: 3. Sort the pans\n"
    assert steps.says("rs-dev-a", "done", "Sorted.").stdout == f"done: Sorted.\n{left}"
    assert states(steps.store, run) == {"soups": "done"}


# ── The parts of a step, and what it ran into ─────────────────────────────────────────────────────────────────────


def recorded(steps: Steps, run: str) -> tuple[list[dict], list[dict]]:
    step = steps.store.run(run)["steps"][0]
    return step["sub_steps"], step["caveats"]


def test_a_sub_step_is_added_once_and_moved_by_its_number(steps):
    run = steps.run(in_directory(steps, "soups"))
    said = [
        steps.says("rs-dev-a", "sub", *args).stdout
        for args in (
            ("Sort the lids",),
            ("- the jars",),
            (" Sort the lids ",),
            ("1", "--doing"),
            ("--done", "1"),
            ("Sort the lids",),
        )
    ]
    assert said == [
        "1. Sort the lids (todo)\n",
        "2. - the jars (todo)\n",
        "1. Sort the lids (todo)\n",
        "1. Sort the lids (doing)\n",
        "1. Sort the lids (done)\n",
        "1. Sort the lids (done)\n",
    ]
    lids, jars = {"n": 1, "text": "Sort the lids", "state": "done"}, {"n": 2, "text": "- the jars", "state": "todo"}
    assert recorded(steps, run) == ([lids, jars], [])
    assert "> 1. Sort the lids (done)\n> 2. - the jars (todo)\n" in steps.says("rs-dev-a", "brief").stdout


def test_a_sub_step_starts_no_session(steps):
    steps.run(in_directory(steps, "soups"))
    steps.says("rs-dev-a", "sub", "Sort the lids")
    steps.says("rs-dev-a", "sub", "1", "--doing")
    steps.engine.advance()
    assert list(steps.live) == ["rs-dev-a"]


def test_a_caveat_is_recorded_once_and_again_stays(steps):
    run = steps.run(in_directory(steps, "soups"))
    said = [
        steps.says("rs-dev-a", "caveat", *args).stdout
        for args in (("The oven drips",), ("--again", "The oven drips"), ("The oven drips",))
    ]
    for_the_next = "caveat recorded, for the next run too: The oven drips\n"
    assert said == ["caveat recorded: The oven drips\n", for_the_next, for_the_next]
    assert recorded(steps, run) == ([], [{"text": "The oven drips", "again": True}])
    assert "> - The oven drips\n" in steps.says("rs-dev-a", "brief").stdout


@pytest.mark.parametrize(
    ("verb", "most", "called"), [("sub", PLAYBOOK_SUB_STEPS_MAX, "sub-steps"), ("caveat", PLAYBOOK_CAVEATS_MAX, "caveats")]
)
def test_a_step_takes_so_many_and_no_more(steps, verb, most, called):
    run = steps.run(in_directory(steps, "soups"))
    for n in range(most):
        assert steps.post({"verb": verb, "text": f"Jar {n}"})[0] == 200
    said = steps.says("rs-dev-a", verb, "One jar more")
    assert (said.exit_code, said.stderr) == (1, f"Error: the step has {most} {called}, the most it may\n")
    assert steps.says("rs-dev-a", verb, "Jar 0").exit_code == 0, "one that is there needs no room"
    assert sorted(map(len, recorded(steps, run))) == [0, most]


@pytest.mark.parametrize("args", [("sub", "Sort the pans"), ("sub", "1", "--done"), ("caveat", "The oven drips")])
def test_a_settled_step_takes_nothing_more(steps, args):
    run = steps.run(in_directory(steps, "soups"), in_directory(steps, "notes", "soups"))
    steps.says("rs-dev-a", "sub", "Sort the lids")
    steps.says("rs-dev-a", "done", "Sorted.")
    before = steps.store.run(run)
    said = steps.says("rs-dev-a", *args)
    assert (said.exit_code, said.stdout, said.stderr) == (1, "", "Error: the step is settled\n")
    assert steps.store.run(run) == before


def test_a_number_that_is_not_there_is_refused(steps):
    steps.run(in_directory(steps, "soups"))
    said = steps.says("rs-dev-a", "sub", "3", "--done")
    assert (said.exit_code, said.stderr) == (1, "Error: the step has no sub-step of that number\n")


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (("sub", "Sort the lids", "--done"), "is the number of a sub-step"),
        (("sub", "-", "--done"), "is the number of a sub-step"),
        (("sub", "3"), "add --doing or --done"),
        (("sub", "one\ntwo"), "one line of 1 to 500 characters"),
        (("caveat", "x" * 501), "one line of 1 to 500 characters"),
        (("caveat", "The oven drips", "--agian"), "unexpected extra argument"),
    ],
)
def test_a_line_that_cannot_be_meant_is_never_sent(monkeypatch, args, why):
    monkeypatch.setattr(playbook_cli, "call", lambda *_a, **_k: pytest.fail("nothing is sent"))
    said = CliRunner().invoke(playbook, list(args))
    assert said.exit_code == 2 and why in " ".join(said.stderr.split())


def test_each_session_has_its_own_step_and_two_have_one_each(steps):
    steps.run(in_directory(steps, "soups"), in_directory(steps, "lids"))
    briefs = [steps.post({"verb": "brief"}, session)[1]["step"] for session in ("rs-dev-a", "rs-dev-b")]
    assert briefs == ["soups", "lids"]


# ── Whoever is not a step's agent ─────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("session", [None, "rs-dev-d"], ids=["no pane", "a session with no step"])
@pytest.mark.parametrize(
    "args", [("brief",), ("sub", "Sort the lids"), ("caveat", "It drips"), ("done", "Sorted.")], ids=lambda args: args[0]
)
def test_a_pane_with_no_step_gets_a_sentence(steps, session, args):
    run = steps.run(in_directory(steps, "soups"))
    said = steps.says(session, *args)
    assert (said.exit_code, said.stdout, said.stderr) == (1, "", f"Error: {NO_STEP}\n")
    assert states(steps.store, run) == {"soups": "running"}


def test_a_lineage_with_another_purpose_holds_no_step(steps):
    steps.run(in_directory(steps, "soups"))
    steps.live["rs-dev-a"]["lineage"]["purpose"] = "plan"
    status, reply = steps.post({"verb": "brief"})
    assert (status, reply) == (403, {"ok": False, "code": "no_step", "error": NO_STEP})


@pytest.mark.parametrize("claim", ["step", "run", "session", "lineage"])
def test_a_request_cannot_say_which_step_it_is_for(steps, claim):
    run = steps.run(in_directory(steps, "soups"))
    status, reply = steps.post({"verb": "done", "text": "Sorted.", claim: "soups"})
    assert (status, reply["code"]) == (400, "invalid")
    assert states(steps.store, run) == {"soups": "running"}


def test_another_site_cannot_end_a_step(steps):
    run = steps.run(in_directory(steps, "soups"))
    assert steps.post({"verb": "done", "text": "Sorted."}, headers=EVIL)[0] == 403
    assert states(steps.store, run) == {"soups": "running"}


# ── What cannot be answered ───────────────────────────────────────────────────────────────────────────────────────


def test_with_the_switch_off_the_step_stays_as_it_is(steps):
    run = steps.run(in_directory(steps, "soups"))
    steps.rack.switches.save({"set": {PLAYBOOKS: False}})
    status, reply = steps.post({"verb": "done", "text": "Sorted."})
    assert (status, reply) == (503, {"ok": False, "code": "off", "error": OFF, "feature": PLAYBOOKS})
    said = steps.says("rs-dev-a", "done", "Sorted.")
    assert (said.exit_code, said.stderr) == (1, f"Error: {OFF}\n")
    assert states(steps.store, run) == {"soups": "running"}


def test_tmux_that_cannot_be_read_is_not_a_session_with_no_step(steps, monkeypatch):
    steps.run(in_directory(steps, "soups"))
    monkeypatch.setattr(main_module, "read_tmux_sessions", lambda: None)
    assert steps.post({"verb": "brief"}) == (503, {"ok": False, "error": NO_TMUX})


def test_a_store_that_fails_is_not_confirmed_and_says_what_is_safe(steps, monkeypatch):
    steps.run(in_directory(steps, "soups"))

    def broken(*_asked):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(type(steps.store), "verb", broken)
    said = steps.says("rs-dev-a", "done", "Sorted.")
    assert said.exit_code == 1 and said.stderr == f"Error: not confirmed: {NO_STORE}. {playbook_cli.AGAIN}\n"


@pytest.mark.parametrize(
    ("error", "confirmed"),
    [
        (BridgeUnreachable("bridge not reachable: timed out"), False),
        (BridgeRefused("bridge answered 500", 500, {}), False),
        (BridgeRefused("the playbook run is over", 422, {"code": "run_over"}), True),
    ],
)
def test_only_a_lost_answer_asks_for_the_same_command_again(monkeypatch, error, confirmed):
    def fails(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(playbook_cli, "call", fails)
    said = CliRunner().invoke(playbook, ["done", "Sorted."])
    assert said.exit_code == 1 and (playbook_cli.AGAIN not in said.stderr) is confirmed


@pytest.mark.parametrize("text", ["", "  ", "one\ntwo", "x" * 501])
def test_a_result_that_is_not_one_line_is_never_sent(monkeypatch, text):
    monkeypatch.setattr(playbook_cli, "call", lambda *_a, **_k: pytest.fail("nothing is sent"))
    said = CliRunner().invoke(playbook, ["done", text])
    assert said.exit_code == 2 and "one line of 1 to 500 characters" in said.stderr
