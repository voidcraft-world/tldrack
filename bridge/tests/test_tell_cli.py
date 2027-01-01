"""`tldrack tell`: what it prints, its exit codes, and that an answer which got lost never becomes a second message. Most of these
run the command against the real route (test_session_tell_routes.py); the lost answers stand in for the bridge's."""

from __future__ import annotations

import json
import urllib.error
from http.client import RemoteDisconnected

import pytest
from click.testing import CliRunner
from test_session_tell_routes import A, B, TellsRack

from tldrack import main as main_module, tell_cli
from tldrack.mission_cli import BridgeRefused, BridgeUnreachable, MissingRoute


@pytest.fixture
def tells(tmp_path, monkeypatch):
    made = TellsRack(tmp_path, monkeypatch)
    monkeypatch.setenv("TLDRACK_STATUS_PORT", str(made.rack.port))
    monkeypatch.setenv("TMUX_PANE", "%1")
    yield made
    made.httpd.shutdown()
    made.httpd.server_close()


def run(*args: str, stdin: str | bytes | None = None):
    return CliRunner().invoke(main_module.main, ["tell", *args], input=stdin)


def said(result) -> list[str]:
    """The command's own lines: the bridge of these tests runs in this process, and indents each line that it logs."""
    return [line for line in result.stdout.splitlines() if not line.startswith("  ")]


def test_a_delivered_message_names_its_target_and_the_sender_the_bridge_took(tells):
    done = run(B, "the port moved to 5180")
    assert done.exit_code == 0 and said(done) == [f"M-1 delivered to {B}", f"sent as {A}"]
    again = run(B, "the port moved to 5180")
    assert said(again)[0] == f"M-1 delivered to {B} (sent before, and not again)" and len(tells.panes.sent) == 1


def test_a_message_that_waits_says_why_and_how_to_ask_after_it(tells):
    tells.does(B, "busy")
    done = run(B, "hello")
    assert done.exit_code == 0 and said(done) == [
        f"M-1 queued for {B}, and waits: the session is in a turn",
        f"sent as {A}",
        "The rack types it by itself. What became of it: tldrack tell --receipt M-1",
    ]
    for asked in ("M-1", "m-1", "1"):
        assert said(run("--receipt", asked)) == [f"M-1 queued for {B}, and waits: the session is in a turn"]
    tells.does(B, "free")
    tells.flush()
    assert said(run("--receipt", "1")) == [f"M-1 delivered to {B}"]


def test_the_list_has_whom_it_can_reach(tells):
    done = run("--list")
    assert done.exit_code == 0 and said(done)[0] == f"{B}  ·  claude  ·  no repository  ·  free"
    assert A not in done.stdout and "rs-dev-f" not in done.stdout
    assert [one["session"] for one in json.loads(said(run("--list", "--json"))[0])["sessions"]] == [B, "rs-dev-c", "rs-dev-d"]


def test_the_text_comes_from_stdin_whole(tells):
    assert run(B, "-", stdin="one\ntwo\n").exit_code == 0
    assert tells.log()["tells"][0]["text"] == "one\ntwo"
    broken = run(B, "-", stdin=b"\xff\xfe")
    assert broken.exit_code == 1 and "not UTF-8" in broken.stderr and len(tells.log()["tells"]) == 1


def test_a_refusal_is_the_bridges_sentence_on_stderr_and_exit_1(tells):
    done = run("rs-dev-f", "hello")
    assert done.exit_code == 1 and done.stderr == "Error: rs-dev-f does not take messages from other sessions\n"
    done = run("rs-dev-f", "hello", "--json")
    assert done.exit_code == 1 and json.loads(said(done)[0])["code"] == "closed"
    assert run("--receipt", "M-99").exit_code == 1
    tells.switch(False)
    done = run(B, "hello")
    assert done.exit_code == 1 and "Session messages" in done.stderr and "NOT CONFIRMED" not in done.stderr


@pytest.mark.parametrize(
    "args",
    [
        (),
        (B,),
        ("--list", B, "x"),
        ("--list", "--receipt", "1"),
        ("--receipt", "one"),
        ("--receipt", "0"),
        ("--press", "press-001"),
    ],
    ids=" ".join,
)
def test_what_is_no_command_reaches_no_bridge(monkeypatch, args):
    monkeypatch.setattr(tell_cli, "call", lambda *_args, **_more: pytest.fail("it asked the bridge"))
    assert run(*args).exit_code == 2


# ── A lost answer ─────────────────────────────────────────────────────────────────────────────────────────────────


def unreachable(cause: Exception) -> BridgeUnreachable:
    error = BridgeUnreachable("the bridge did not answer")
    error.__cause__ = cause
    return error


LOST = {
    "a timeout": unreachable(TimeoutError()),
    "cut off": unreachable(RemoteDisconnected()),
    "a 500 of a database": BridgeRefused("the database did not answer", 500, {"ok": False, "code": "failed"}),
    "a 500 of nobody": BridgeRefused("internal error", 500, {"error": "internal error"}),
}
NOTHING_SENT = {
    "nobody listens": unreachable(urllib.error.URLError(ConnectionRefusedError())),
    "off": BridgeRefused("session messages are off", 503, {"ok": False, "code": "off"}),
    "an older bridge": MissingRoute("restart it"),
}


@pytest.mark.parametrize("error", LOST.values(), ids=LOST)
def test_a_lost_answer_is_not_confirmed_and_the_same_command_again_sends_nothing_twice(tells, monkeypatch, error):
    real = tell_cli.call

    def lost(*args, **more):
        real(*args, **more)
        raise error

    with monkeypatch.context() as patched:
        patched.setattr(tell_cli, "call", lost)
        done = run(B, "hello")
    assert done.exit_code == 1 and "NOT CONFIRMED" in done.stderr and len(tells.panes.sent) == 1
    press = done.stderr.split("--press ")[1].split("`")[0]
    for again in (run(B, "hello"), run(B, "hello", "--press", press)):
        assert again.exit_code == 0 and said(again)[0].endswith("(sent before, and not again)")
    assert len(tells.panes.sent) == 1


@pytest.mark.parametrize("error", NOTHING_SENT.values(), ids=NOTHING_SENT)
def test_what_surely_sent_nothing_is_no_lost_answer(monkeypatch, error):
    def refuse(*_args, **_more):
        raise error

    monkeypatch.setattr(tell_cli, "call", refuse)
    done = run(B, "hello")
    assert done.exit_code == 1 and "NOT CONFIRMED" not in done.stderr


def test_a_dropped_message_is_exit_1(monkeypatch):
    told = {"id": "M-3", "at": 1, "to": B, "state": "dropped", "reason": "the session is gone", "delivered_at": None}
    monkeypatch.setattr(
        tell_cli, "call", lambda *_a, **_m: {"ok": True, "tell": told, "sender": {"session": A}, "replayed": False}
    )
    done = run(B, "hello")
    assert done.exit_code == 1 and said(done)[0] == f"M-3 not delivered to {B}: the session is gone"
