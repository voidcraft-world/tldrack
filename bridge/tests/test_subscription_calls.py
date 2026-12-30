"""The door a plugin asks Claude through (tldrack/subscription_calls.py), over a FAKE CLI: a script that is started and ended for
real, answers `auth status`, and writes down every start, its arguments, its environment and its stdin. No real call is made
and every text is invented. The Laya plugin's Opus voter on top: `plugins/laya/tests/test_opus_on_the_bridge.py`."""

from __future__ import annotations

import threading
import time

import pytest

from tldrack import headless, rack_stats
from tldrack.claude_cli import PlanLedger
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.subscription_calls import SubscriptionCalls

from subscription_fakes import API_KEY, door, fake_cli, gone, until, usage

STOPS = {"five_hour": 0.70, "seven_day": 0.80}
SCHEMA = {"type": "object", "properties": {"votes": {"type": "array"}}, "required": ["votes"]}


@pytest.fixture
def cli(tmp_path, monkeypatch):
    return fake_cli(tmp_path, monkeypatch)


@pytest.fixture
def plans():
    return PlanLedger()


@pytest.fixture
def calls(cli, plans, tmp_path):
    return door(cli, plans, tmp_path)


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
