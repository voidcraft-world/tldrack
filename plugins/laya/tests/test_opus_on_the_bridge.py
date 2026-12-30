"""Opus's voter over the bridge's own door to Claude (`bridge/tldrack/subscription_calls.py`), with a Claude Code that is a
script, and its switch behind the bridge's own proof of who presses. Every turn is invented.

These are here and not in the bridge's suite, so an edit to this plugin does not run that one. `tldrack.main`, which mounts a
plugin, needs packages this venv has not: what it hands over is held by `bridge/tests/test_plugin_context.py`."""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

from laya_bridge import lab_files, opus_votes
from laya_bridge.ledger import Ledger
from laya_bridge.opus_votes import OpusVotes
from laya_bridge.plugin import LayaPlugin
from laya_bridge.wire import clean_request

BRIDGE = Path(__file__).resolve().parents[3] / "bridge"
sys.path.append(str(BRIDGE))

from tldrack import page_origins, paths  # noqa: E402
from tldrack.claude_cli import PlanLedger  # noqa: E402
from tldrack.decision_secret import SECRET_HEADER, DecisionSecret, answer_refusal  # noqa: E402

# By its path: scripts/project_reads.py then knows that a change to it runs this suite.
_spec = importlib.util.spec_from_file_location("subscription_fakes", BRIDGE / "tests" / "subscription_fakes.py")
assert _spec is not None and _spec.loader is not None
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

SECRET = "the invented secret"


class Host:
    """What of the bridge's context Opus needs, as `load_rack_plugins` in `bridge/tldrack/main.py` fills it."""

    port, status_port, allowed_origins = 7681, 7682, ()

    def __init__(self, calls) -> None:
        self.subscription_calls = calls

    def operator_refusal(self, headers):
        served = page_origins.served_origins((self.port, self.status_port), self.allowed_origins)
        return answer_refusal(headers, DecisionSecret(SECRET), lambda origin: page_origins.origin_served(origin, served))


@pytest.fixture
def cli(tmp_path, monkeypatch):
    for role, name in paths.ROLE_ENV.items():
        monkeypatch.setenv(name, str(tmp_path / "bridge-home" / role))
    monkeypatch.setenv(paths.PATHS_FILE_ENV, str(tmp_path / "bridge-home" / paths.PATHS_FILE))
    return fakes.fake_cli(tmp_path, monkeypatch)


@pytest.fixture
def calls(cli, tmp_path):
    return fakes.door(cli, PlanLedger(), tmp_path)


@pytest.fixture
def turn(tree):
    def judged(text: str) -> None:
        surface = opus_votes.SURFACE
        question = {"type": surface.question_type, "instructions": surface.question}
        cleaned = clean_request({"state": text, "questions": {"q": question}}, frozenset({"english"}))
        tag = {"surface": surface.name, "threshold": 0.7, "done_threshold": 0.4, "question_version": 2}
        book = Ledger(lambda: tree.base)
        assert book.record_decision(tag, cleaned, {"answers": {"q": {"noul": 0.1}}}, "english", None, None, 5)

    return judged


def test_with_the_switch_on_invented_turns_get_opus_rows_and_with_it_off_nothing_leaves(tree, calls, cli, turn):
    voted = lambda: lab_files.read_votes(tree.base, "opus")[0]  # noqa: E731
    calls.bind(lambda _account: fakes.usage(5.0, 5.0))
    voter = OpusVotes(lambda: tree.base, calls, look=0.01)
    voter.mount()
    for number in range(25):
        turn(f"Invented and finished, number {number}.")
    time.sleep(0.1)
    assert not cli.starts() and voter.voter_status(None)["state"] == "off"

    voter.press(True)
    time.sleep(1.1)  # the ledger's stamps are whole seconds, the switch's are not
    for number in range(50):
        turn(f"Invented after the switch, number {number}.")
    fakes.until(lambda: len(voted()) == 50)
    asked = cli.starts("ask")
    assert len(asked) == 2 and not any("and finished" in call["prompt"] for call in asked)
    assert {row["model"] for row in voted()} == {"claude-opus-5-6"}

    voter.press(False)
    started = len(cli.starts())
    for number in range(25):
        turn(f"Invented after it went off, number {number}.")
    restarted = OpusVotes(lambda: tree.base, calls, look=0.01)
    restarted.mount()
    time.sleep(0.1)
    assert len(cli.starts()) == started and len(voted()) == 50
    assert restarted.voter_status(None)["calls_today"] == 2


def test_off_in_mid_batch_ends_the_client_and_saves_no_vote(tree, calls, cli, turn):
    cli.mode(hang=True)
    calls.bind(lambda _account: fakes.usage(5.0, 5.0))
    voter = OpusVotes(lambda: tree.base, calls, look=0.01)
    voter.press(True)
    time.sleep(1.1)
    for number in range(25):
        turn(f"Invented, number {number}.")
    [seen] = fakes.until(lambda: cli.starts("ask"))
    voter.press(False)
    assert fakes.until(lambda: fakes.gone(seen["pid"]) and fakes.gone(seen["child"]))
    assert lab_files.read_votes(tree.base, "opus")[0] == []


def press_opus(plugin, on: bool, **headers) -> tuple[int, dict]:
    sent = {"host": "127.0.0.1:7682", "origin": "http://127.0.0.1:7682", "content-type": "application/json", **headers}
    status, body = plugin.handle_request("POST", "/votes", {}, {"voter": "opus", "on": on}, sent)
    return status, body


def test_only_the_operators_secret_switches_opus_on_and_off_needs_none(tree, fake_runtime, calls, cli):
    laya = LayaPlugin(context=Host(calls), runtime=fake_runtime, params_dir=lambda: tree.base)
    header = SECRET_HEADER.lower()
    for proof in ({}, {header: "a wrong one"}, {header: ""}):
        status, body = press_opus(laya, True, **proof)
        assert (status, body["code"]) == (403, "not_operator")
        told = json.dumps(body).lower()
        assert not any(word in told for word in ("secret", "header", "x-vc", "/", "origin")), "it names nothing that lifts it"
    assert press_opus(laya, False)[1]["voters"]["opus"]["state"] == "off" and not cli.starts()

    status, body = press_opus(laya, True, **{header: SECRET})
    assert status == 200 and body["voters"]["opus"]["state"] == "waiting_for_batch"
    assert press_opus(laya, True)[0] == 403, "also while it is on"
    status, body = press_opus(laya, False)
    assert status == 200 and body["voters"]["opus"]["state"] == "off"
    laya.close()
