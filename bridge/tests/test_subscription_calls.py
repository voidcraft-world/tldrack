"""The door a plugin asks Claude through (tldrack/subscription_calls.py), over a FAKE CLI: a script that is started and ended for
real, answers `auth status`, and writes down every start, its arguments, its environment and its stdin. No real call is made
and every text is invented. The last tests put the Laya plugin's Opus voter on top."""

from __future__ import annotations

import importlib
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from tldrack import headless, main, rack_stats
from tldrack.claude_cli import PlanLedger
from tldrack.decision_secret import SECRET_HEADER, DecisionSecret
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.subscription_calls import SubscriptionCalls

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "laya"
STOPS = {"five_hour": 0.70, "seven_day": 0.80}
SCHEMA = {"type": "object", "properties": {"votes": {"type": "array"}}, "required": ["votes"]}

CLI = """#!{python}
import json, os, signal, subprocess, sys, time
home = os.path.dirname(os.path.abspath(__file__))
mode = json.load(open(os.path.join(home, "mode.json")))
def note(kind, **said):
    with open(os.path.join(home, "starts.jsonl"), "a") as out:
        out.write(json.dumps({{"kind": kind, "pid": os.getpid(), **said}}) + "\\n")
if sys.argv[1:] == ["auth", "status"]:
    note("auth")
    print(json.dumps(mode["auth"]))
    sys.exit(0 if mode["auth"].get("loggedIn") else 1)
prompt = sys.stdin.read()
child = None
if mode.get("hang"):
    if mode["hang"] == "stubborn":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"]).pid
note("ask", argv=sys.argv[1:], env=dict(os.environ), prompt=prompt, cwd=os.listdir("."), child=child)
if mode.get("hang"):
    time.sleep(600)
items = json.loads(prompt.partition("\\n\\n")[2])["items"] if "\\n\\n" in prompt else []
answer = {{"votes": [{{"id": item["id"], "p": 0.2}} for item in items]}}
events = [
    {{"type": "system", "subtype": "init", "apiKeySource": mode.get("source", "none"), "model": mode.get("model", "claude-opus-5-6"),
      "tools": mode.get("tools", ["StructuredOutput"]), "mcp_servers": []}},
    {{"type": "rate_limit_event", "rate_limit_info": {{
        "status": mode.get("status", "allowed"), "isUsingOverage": mode.get("overage", False),
        "unifiedWindows": {{"five_hour": {{"utilization": mode.get("five", 0.1), "resetsAt": mode.get("resets")}},
                            "seven_day": {{"utilization": 0.2, "resetsAt": None}}}}}}}},
    {{"type": "result", "subtype": "success", "is_error": "error" in mode, "result": mode.get("error", json.dumps(answer)),
      **({{}} if "error" in mode else {{"structured_output": answer}}), "total_cost_usd": 0.1,
      "usage": {{"input_tokens": 5, "output_tokens": 7}}}},
]
print("\\n".join(map(json.dumps, events)))
"""

SUBSCRIPTION = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max"}
API_KEY = {"loggedIn": True, "authMethod": "api_key", "apiProvider": "firstParty"}


class Cli:
    def __init__(self, folder: Path) -> None:
        self.folder, self.path = folder, folder / "claude"
        self.path.write_text(CLI.format(python=sys.executable))
        self.path.chmod(0o755)
        self.mode()

    def mode(self, **said) -> None:
        (self.folder / "mode.json").write_text(json.dumps({"auth": SUBSCRIPTION, **said}))

    def starts(self, kind: str | None = None) -> list[dict]:
        log = self.folder / "starts.jsonl"
        rows = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return [row for row in rows if kind in (None, row["kind"])]


@pytest.fixture
def cli(tmp_path, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "TMUX", "TMUX_PANE"):
        monkeypatch.delenv(name, raising=False)
    folder = tmp_path / "bin"
    folder.mkdir()
    return Cli(folder)


@pytest.fixture
def plans():
    return PlanLedger()


@pytest.fixture
def calls(cli, plans, tmp_path):
    login = tmp_path / "login"
    login.mkdir()
    registry = ProfileRegistry(
        [Profile("one", "ONE", "claude", str(login), True), Profile("shell", "SHELL", "shell", None, False)],
        "one",
        home=tmp_path,
        source="file",
        which=lambda name: str(cli.path) if name == "claude" else None,
    )
    return SubscriptionCalls(registry, plans)


def ask(calls, *, on=lambda: True, sending=lambda: None, prompt="Give p.\n\n" + '{"items": [{"id": "1"}]}', **more):
    asked = {
        "profile": "one",
        "feature": "votes",
        "model": "claude-opus-5-6",
        "system_prompt": "An invented question?",
        "prompt": prompt,
        "schema": SCHEMA,
        "max_tokens": 500,
        "budget_usd": 1.0,
    }
    return calls.ask(**{**asked, **more}, on=on, sending=sending)


def until(check, seconds=15.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(0.01)
    raise AssertionError("it did not happen in time")


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


# ── one call ──────────────────────────────────────────────────────────────────


def test_a_call_answers_with_nothing_to_act_with_and_nothing_kept(calls, cli, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-invented")
    monkeypatch.setenv("TMUX_PANE", "%7")
    counted = []
    answer = ask(calls, sending=lambda: counted.append(len(cli.starts("ask"))))
    assert answer == {"code": None, "text": '{"votes":[{"id":"1","p":0.2}]}', "model": "claude-opus-5-6"}
    assert counted == [0], "counted once, before the client started"
    [seen] = cli.starts("ask")
    argv, env = seen["argv"], seen["env"]
    assert seen["prompt"] == 'Give p.\n\n{"items": [{"id": "1"}]}' and seen["cwd"] == []
    after = {flag: argv[argv.index(flag) + 1] for flag in ("--tools", "--setting-sources", "--model", "--system-prompt")}
    assert after == {
        "--tools": "",
        "--setting-sources": "",
        "--model": "claude-opus-5-6",
        "--system-prompt": "An invented question?",
    }
    assert {"--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"} <= set(argv)
    assert "ANTHROPIC_API_KEY" not in env and "TMUX_PANE" not in env
    assert env.items() >= headless.CLIENT_ENV.items()


def test_an_api_key_login_is_refused_before_anything_is_sent(calls, cli):
    cli.mode(auth=API_KEY)
    assert calls.missing() is None, "nobody has asked yet, and a look starts nothing"
    assert not cli.starts()
    assert calls.room(STOPS) == {"profile": None, "reason": "no_subscription", "full": {}}
    assert ask(calls) == {"code": "not_subscription", "until": None}
    assert not cli.starts("ask")
    assert calls.missing() == "No Claude subscription is signed in here"


def test_the_login_is_asked_again_before_every_call(calls, cli):
    assert calls.room(STOPS)["profile"] == "one"
    cli.mode(auth=API_KEY)
    assert ask(calls)["code"] == "not_subscription" and not cli.starts("ask")


@pytest.mark.parametrize(
    ("mode", "code"),
    [
        ({"source": "ANTHROPIC_API_KEY"}, "not_subscription"),
        ({"overage": True}, "plan_overage"),
        ({"tools": ["Bash"]}, "tools_offered"),
        ({"error": "an invented text of a turn"}, "agent_error"),
    ],
)
def test_a_call_that_went_wrong_is_a_code_and_no_words(calls, cli, mode, code):
    cli.mode(**mode)
    assert ask(calls) == {"code": code, "until": None}


def test_a_limit_the_client_names_says_when_it_resets(calls, cli, plans):
    resets = int(time.time()) + 3000
    cli.mode(error="You've hit your limit", status="rejected", five=1.0, resets=resets)
    assert ask(calls) == {"code": "plan_limit", "until": resets}
    assert calls.room(STOPS)["reason"] == "plan_window"
    assert ask(calls) == {"code": "plan_limit", "until": resets}
    assert len(cli.starts("ask")) == 1, "the second one never started"


def test_no_client_and_no_profile(tmp_path, plans):
    registry = ProfileRegistry(
        [Profile("one", "ONE", "claude", None, False)], "one", home=tmp_path, source="file", which=lambda _n: None
    )
    registry.cli_path = lambda _profile: None
    for calls in (SubscriptionCalls(None, plans), SubscriptionCalls(registry, plans)):
        assert calls.missing() == "Claude Code is not installed here"
        assert ask(calls)["code"] in ("cli_missing", "login_unknown")


# ── the switch ────────────────────────────────────────────────────────────────


def test_a_switch_that_is_off_starts_no_process_at_all(calls, cli):
    sent = []
    assert ask(calls, on=lambda: False, sending=lambda: sent.append(1)) == {"code": "stopped", "until": None}
    assert not cli.starts() and not sent


def test_a_switch_that_goes_off_after_the_login_check_sends_nothing(calls, cli):
    assert ask(calls, on=lambda: not cli.starts("auth"))["code"] == "stopped"
    assert cli.starts("auth") and not cli.starts("ask")


@pytest.mark.parametrize("hang", [True, "stubborn"])
def test_off_while_it_runs_ends_the_client_and_what_it_started(calls, cli, hang):
    cli.mode(hang=hang)
    on, answers = threading.Event(), []
    on.set()
    thread = threading.Thread(target=lambda: answers.append(ask(calls, on=on.is_set)))
    thread.start()
    [seen] = until(lambda: cli.starts("ask"))
    on.clear()
    thread.join(15)
    assert answers == [{"code": "stopped", "until": None}]
    assert until(lambda: gone(seen["pid"]) and gone(seen["child"]))


def test_a_client_that_never_answers_is_ended(calls, cli):
    cli.mode(hang=True)
    assert ask(calls, timeout=1.0) == {"code": "timeout", "until": None}
    [seen] = cli.starts("ask")
    assert until(lambda: gone(seen["pid"]) and gone(seen["child"]))


def test_what_sending_raises_is_its_own_and_nothing_starts(calls, cli):
    class Uncounted(Exception):
        pass

    def sending():
        raise Uncounted

    with pytest.raises(Uncounted):
        ask(calls, sending=sending)
    assert not cli.starts("ask")


# ── room ──────────────────────────────────────────────────────────────────────


def usage(five: float, week: float, age: float = 10.0) -> dict:
    return {"five_hour": {"used_percentage": five}, "seven_day": {"used_percentage": week}, "age_seconds": age}


@pytest.mark.parametrize(
    ("reading", "reason", "full"),
    [
        (usage(69.9, 79.9), None, {}),
        (usage(70.0, 10.0), "plan_window", {"five_hour": 0.70}),
        (usage(10.0, 80.0), "plan_window", {"seven_day": 0.80}),
        (usage(10.0, 10.0, age=3_700), "plan_unknown", {}),
        (None, "plan_unknown", {}),
    ],
)
def test_the_stops_are_the_callers_and_the_readings_the_racks(calls, reading, reason, full):
    calls.bind(lambda account: reading if account == "one" else None)
    assert calls.room(STOPS) == {"profile": "one", "reason": reason, "full": pytest.approx(full)}


def test_an_account_at_rest_is_not_picked(calls):
    calls.bind(lambda _account: usage(1.0, 1.0))
    assert calls.room(STOPS, {"one"}) == {"profile": "one", "reason": "plan_window", "full": {}}


def test_a_calls_own_reading_counts_for_the_next(calls, cli):
    assert calls.room(STOPS)["reason"] == "plan_unknown"
    cli.mode(five=0.71)
    assert ask(calls)["code"] is None
    assert calls.room(STOPS)["reason"] == "plan_window"


def test_credentials_are_taken_out_by_the_racks_own_pass():
    text = "The key is sk-" + "ant-api03-" + "x" * 40 + " and the rest stays."
    assert "x" * 20 not in SubscriptionCalls.scrub(text) and "the rest stays" in SubscriptionCalls.scrub(text)


def test_votes_are_a_feature_of_the_racks_own_usage():
    assert "votes" in rack_stats.FEATURES


# ── the Laya plugin's Opus voter on top ───────────────────────────────────────


@pytest.fixture
def laya(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(PLUGIN))
    names = ("opus_votes", "votes", "lab_files", "ledger", "wire", "study")
    modules = {name: importlib.import_module(f"laya_bridge.{name}") for name in names}
    base = tmp_path / "laya"
    base.mkdir()

    def turn(text: str) -> None:
        surface = modules["opus_votes"].SURFACE
        question = {"type": surface.question_type, "instructions": surface.question}
        cleaned = modules["wire"].clean_request({"state": text, "questions": {"q": question}}, frozenset({"english"}))
        tag = {"surface": surface.name, "threshold": 0.7, "done_threshold": 0.4, "question_version": 2}
        clock = None if not turn.at else (lambda: turn.at)
        book = modules["ledger"].Ledger(lambda: base, **({"clock": clock} if clock else {}))
        assert book.record_decision(tag, cleaned, {"answers": {"q": {"noul": 0.1}}}, "english", None, None, 5)

    turn.at = None
    return modules, base, turn


def test_with_the_switch_on_invented_turns_get_opus_rows_and_with_it_off_nothing_leaves(calls, cli, laya):
    modules, base, turn = laya
    voted = lambda: modules["lab_files"].read_votes(base, "opus")[0]  # noqa: E731
    calls.bind(lambda _account: usage(5.0, 5.0))
    voter = modules["opus_votes"].OpusVotes(lambda: base, calls, look=0.01)
    voter.mount()
    for number in range(25):
        turn(f"Invented and finished, number {number}.")
    time.sleep(0.1)
    assert not cli.starts() and voter.voter_status(None)["state"] == "off"

    voter.press(True)
    time.sleep(1.1)  # the ledger's stamps are whole seconds, the switch's are not
    for number in range(50):
        turn(f"Invented after the switch, number {number}.")
    until(lambda: len(voted()) == 50)
    asked = cli.starts("ask")
    assert len(asked) == 2 and not any("and finished" in call["prompt"] for call in asked)
    assert {row["model"] for row in voted()} == {"claude-opus-5-6"}

    voter.press(False)
    started = len(cli.starts())
    for number in range(25):
        turn(f"Invented after it went off, number {number}.")
    restarted = modules["opus_votes"].OpusVotes(lambda: base, calls, look=0.01)
    restarted.mount()
    time.sleep(0.1)
    assert len(cli.starts()) == started and len(voted()) == 50
    assert restarted.voter_status(None)["calls_today"] == 2


def test_off_in_mid_batch_ends_the_client_and_saves_no_vote(calls, cli, laya):
    modules, base, turn = laya
    cli.mode(hang=True)
    calls.bind(lambda _account: usage(5.0, 5.0))
    voter = modules["opus_votes"].OpusVotes(lambda: base, calls, look=0.01)
    voter.press(True)
    time.sleep(1.1)
    for number in range(25):
        turn(f"Invented, number {number}.")
    [seen] = until(lambda: cli.starts("ask"))
    voter.press(False)
    assert until(lambda: gone(seen["pid"]) and gone(seen["child"]))
    assert modules["lab_files"].read_votes(base, "opus")[0] == []


@pytest.fixture
def mounted(calls, monkeypatch, tmp_path):
    """The Laya plugin as the bridge mounts it, with the bridge's own proof of who presses."""
    plugins = []

    def mount(secret):
        monkeypatch.setenv(main.PLUGINS_ENV, str(PLUGIN))
        found, _dirs = main.load_rack_plugins(
            7681, 7682, "test", str(tmp_path), None, decision_secret=secret, subscription_calls=calls
        )
        plugins.append(found["laya"])
        return found["laya"]

    yield mount
    for plugin in plugins:
        plugin.close()


def press_opus(plugin, on: bool, **headers) -> tuple[int, dict]:
    sent = {"host": "127.0.0.1:7682", "origin": "http://127.0.0.1:7682", "content-type": "application/json", **headers}
    status, body = plugin.handle_request("POST", "/votes", {}, {"voter": "opus", "on": on}, sent)
    return status, body


def test_only_the_operators_secret_switches_opus_on_and_off_needs_none(mounted, cli):
    laya = mounted(DecisionSecret("the invented secret"))
    header = SECRET_HEADER.lower()
    for proof in ({}, {header: "a wrong one"}, {header: ""}):
        status, body = press_opus(laya, True, **proof)
        assert (status, body["code"]) == (403, "not_operator")
        told = json.dumps(body).lower()
        assert not any(word in told for word in ("secret", "header", "x-vc", "/", "origin")), "it names nothing that lifts it"
    assert press_opus(laya, False)[1]["voters"]["opus"]["state"] == "off" and not cli.starts()

    status, body = press_opus(laya, True, **{header: "the invented secret"})
    assert status == 200 and body["voters"]["opus"]["state"] == "waiting_for_batch"
    assert press_opus(laya, True)[0] == 403, "also while it is on"
    status, body = press_opus(laya, False)
    assert status == 200 and body["voters"]["opus"]["state"] == "off"


def test_a_bridge_that_handed_over_no_secret_never_switches_opus_on(mounted):
    laya = mounted(None)
    for proof in ({}, {SECRET_HEADER.lower(): "None"}):
        assert press_opus(laya, True, **proof)[1]["code"] == "not_operator"
    assert press_opus(laya, False)[0] == 200
