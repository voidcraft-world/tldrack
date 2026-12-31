"""The `/settings` routes over real HTTP, and each kind of setting applied through its own owner.

What a request may hold and what a decision does with a line: test_settings_requests.py. Here a real handler reads who asks
from the pane (`test_memory_routes.build_rack`) and who decides from the decision secret, over the bridge's real owners.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import pytest

from dev_page import DEV_OPERATOR, DEV_PAGE, DEV_SECRET, DEV_SETTINGS, NOT_THE_OPERATOR, NOT_THE_OPERATOR_IDS
from test_memory_routes import PANE_OF, build_rack
from tldrack import main as main_module
from tldrack.features import SHARED_MEMORY, FeatureSwitches
from tldrack.rack_metrics import RackMetrics
from tldrack.settings_catalogue import SettingOffers
from tldrack.settings_requests import ASK_INSTEAD, SETTINGS_BODY_MAX_BYTES

TOPIC = "invented-topic-0123456789-abcdef"


class Bridge:
    """A bridge with every owner, and what an agent and the operator do to it."""

    def __init__(self, tmp_path, monkeypatch, *, on: bool = False) -> None:
        monkeypatch.setenv("TLDRACK_NTFY_TOPIC", TOPIC)
        self.metrics = RackMetrics(tmp_path / "metrics.sqlite")
        self.offers = SettingOffers()
        self.presses: list[tuple] = []
        self.offers.offer("shelf", self._offered)
        self.votes = False
        self.rack, self.httpd = build_rack(
            tmp_path,
            monkeypatch,
            on=on,
            settings=DEV_SETTINGS,
            decision_secret=DEV_SECRET,
            rack_metrics=self.metrics,
            next_step_paths=(tmp_path / "next.json", tmp_path / "next.jsonl"),
            setting_offers=self.offers,
        )

    def _offered(self) -> list[dict]:
        def press(on, headers):
            self.presses.append((on, headers.get("x-vc-decision-secret")))
            self.votes = on

        words = {"title": "Votes", "tab": "votes", "does": "Votes.", "kind": "switch", "default": False}
        return [{"key": "votes", "value": self.votes, "marks": ["spends"], "apply": press, **words}]

    def call(self, method, path, body=None, session=None, **headers):
        response, text = self.rack.call(method, path, body, pane=PANE_OF.get(session or ""), headers=headers.get("headers"))
        return response.status, json.loads(text)

    def ask(self, session="rs-dev-d", **changes):
        lines = [{"key": key, "value": value} for key, value in changes.items()]
        return self.call("POST", "/settings/request", {"lines": lines, "reason": "a test"}, session)

    def decide(self, request: str, *accept: str, **more):
        return self.call("POST", "/settings/decide", {"id": request, "accept": list(accept), **more}, headers=DEV_OPERATOR)

    def step_mode(self) -> str:
        return self.call("GET", "/next-step")[1]["mode"]

    def settings(self) -> dict:
        return {row["key"]: row for row in self.call("GET", "/settings")[1]["settings"]}


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    made = Bridge(tmp_path, monkeypatch)
    yield made
    made.httpd.shutdown()
    made.httpd.server_close()


# ── who may ─────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("headers", NOT_THE_OPERATOR, ids=NOT_THE_OPERATOR_IDS)
def test_no_one_but_the_operators_page_decides_or_reports(bridge, headers):
    _status, asked = bridge.ask(shared_memory="on", next_step="shadow")
    held = asked["request"]["id"]
    report = {"op": "report", "client": "tab-a", "device": "Chrome", "settings": []}
    for path, body in (
        ("/settings/decide", {"id": held, "accept": ["shared_memory", "next_step"]}),
        ("/settings/decide", {"id": held, "dismiss": True}),
        ("/settings/browser", report),
    ):
        for session in (None, "rs-dev-d"):
            status, answer = bridge.call("POST", path, body, session, headers=headers)
            assert status == 403 and answer.get("ok") is not True
    assert not bridge.rack.switches.on(SHARED_MEMORY) and bridge.step_mode() == "off"
    _status, now = bridge.call("GET", f"/settings/requests?id={held}")
    assert now["request"]["state"] == "open"
    assert bridge.call("GET", "/settings")[1]["browsers"] == []


def test_another_site_reads_and_asks_nothing(bridge):
    evil = {"Origin": "https://hostile.example"}
    body = {"lines": [{"key": "next_step", "value": "shadow"}], "reason": "x"}
    for method, path, sent in (
        ("GET", "/settings", None),
        ("GET", "/settings/requests", None),
        ("POST", "/settings/request", body),
        ("POST", "/settings/withdraw", {"id": "S-1"}),
    ):
        assert bridge.call(method, path, sent, "rs-dev-d", headers=evil)[0] == 403, path
    assert bridge.call("GET", "/settings/requests")[1]["requests"] == []


def test_the_pane_is_who_asks(bridge):
    status, asked = bridge.ask(next_step="shadow")
    assert status == 200 and asked["request"]["session"] == "rs-dev-d"
    assert bridge.ask(None, next_step="live")[1]["code"] == "no_writer"
    assert bridge.ask("rs-dev-e", next_step="live")[1]["code"] == "no_writer", "a session with no lineage"
    _status, spoken = bridge.call("POST", "/settings/withdraw", {"id": asked["request"]["id"]}, "rs-dev-b")
    assert spoken["code"] == "invalid", "another session's"


def test_a_worker_may_read_and_is_told_to_ask_its_lead(bridge):
    status, answer = bridge.ask("rs-dev-a", next_step="shadow")
    assert (status, answer["code"]) == (403, "worker") and "lead ask" in answer["error"]
    assert bridge.call("GET", "/settings", None, "rs-dev-a")[0] == 200
    assert bridge.ask("rs-dev-b", next_step="shadow")[0] == 200, "its lead may"


def test_a_body_past_the_cap_is_refused(bridge):
    response, _text = bridge.rack.call("POST", "/settings/request", raw="x" * (SETTINGS_BODY_MAX_BYTES + 1), pane="%4")
    assert response.status in (400, 413)


def test_the_answers_are_never_stored_by_a_cache_and_the_page_may_send_the_secret(bridge):
    response, _text = bridge.rack.call("GET", "/settings")
    assert "no-store" in response.getheader("Cache-Control")
    asks = {"Origin": DEV_PAGE, "Access-Control-Request-Method": "POST"}
    for path, may in (("/settings/decide", True), ("/settings/browser", True), ("/settings/request", False)):
        response, _text = bridge.rack.call("OPTIONS", path, headers=asks)
        assert ("X-VC-Decision-Secret" in (response.getheader("Access-Control-Allow-Headers") or "")) is may, path


def test_a_refused_switch_says_how_to_ask(bridge):
    status, answer = bridge.call("POST", "/features", {"set": {SHARED_MEMORY: True}})
    assert status == 403 and ASK_INSTEAD in answer["error"]
    assert not bridge.rack.switches.on(SHARED_MEMORY)


# ── each kind, through its owner ────────────────────────────────────────────────────────────────────────────


def test_every_owner_is_listed_and_nothing_private_is(bridge):
    rows = bridge.settings()
    assert {"auto_cleanup", "phone_pushes", "next_step", "rack_metrics", "profile.a.paused", "profile.a.model"} <= set(rows)
    assert {"profile.a.effort", "launch_folder.1", "shelf.votes"} <= set(rows)
    assert rows["launch_folder.1"]["read_only"]
    assert {feature.key for feature in bridge.rack.switches.known()} <= set(rows)
    text = json.dumps(rows)
    assert TOPIC not in text and DEV_SECRET.value not in text


@pytest.mark.parametrize(
    ("key", "word", "read"),
    [
        ("shared_memory", "on", lambda b: b.rack.switches.on(SHARED_MEMORY)),
        ("next_step", "shadow", lambda b: b.step_mode() == "shadow"),
        ("rack_metrics", "off", lambda b: not b.metrics.enabled()),
        ("phone_pushes", "off", lambda b: b.call("GET", "/notify")[1]["enabled"] is False),
        ("profile.a.paused", "on", lambda b: b.call("GET", "/profile-availability")[1]["paused"] == ["a"]),
        ("profile.a.model", "opus", lambda b: b.call("GET", "/profile-launch-settings")[1]["profiles"][0]["model"] == "opus"),
        ("shelf.votes", "on", lambda b: b.presses == [(True, DEV_SECRET.value)]),
    ],
)
def test_a_kind_of_setting_is_set_by_its_owner_and_only_when_accepted(bridge, key, word, read):
    status, asked = bridge.ask(**{key: word})
    assert status == 200, asked
    assert not read(bridge), "asking changed nothing"
    status, answer = bridge.decide(asked["request"]["id"], key)
    (line,) = answer["request"]["lines"]
    assert (status, line["outcome"], line["note"]) == (200, "applied", None)
    assert read(bridge)


def test_a_model_and_an_effort_of_one_profile_keep_each_other(bridge):
    _status, asked = bridge.ask(**{"profile.a.model": "opus", "profile.a.effort": "high"})
    assert bridge.decide(asked["request"]["id"], "profile.a.model", "profile.a.effort")[0] == 200
    row = bridge.call("GET", "/profile-launch-settings")[1]["profiles"][0]
    assert (row["model"], row["reasoning_effort"]) == ("opus", "high")
    _status, asked = bridge.ask(**{"profile.a.model": "default"})
    bridge.decide(asked["request"]["id"], "profile.a.model")
    row = bridge.call("GET", "/profile-launch-settings")[1]["profiles"][0]
    assert (row["model"], row["reasoning_effort"]) == (None, "high")


def test_a_switch_has_the_side_effects_of_its_own_press(bridge, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(type(bridge.rack.switches), "save", _counted(FeatureSwitches.save, seen))
    _status, asked = bridge.ask(rack_stats="off", next_step="live")
    capsys.readouterr()
    bridge.decide(asked["request"]["id"], "rack_stats", "next_step")
    said = capsys.readouterr().out
    assert seen == [{"set": {"rack_stats": False}}]
    assert "features: off → rack_stats" in said and "next-step: mode → live" in said
    assert "asked by rs-dev-d" in said


def _counted(real, seen):
    def save(self, body):
        seen.append(body)
        return real(self, body)

    return save


def test_an_unset_topic_makes_the_pushes_read_only(tmp_path, monkeypatch):
    monkeypatch.delenv("TLDRACK_NTFY_TOPIC", raising=False)
    rack, httpd = build_rack(tmp_path, monkeypatch, on=False, settings=DEV_SETTINGS, decision_secret=DEV_SECRET)
    try:
        response, text = rack.call("GET", "/settings")
        (row,) = [row for row in json.loads(text)["settings"] if row["key"] == "phone_pushes"]
        assert response.status == 200 and row["value"] is False and "not configured" in row["read_only"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_two_presses_at_once_apply_a_line_once(bridge):
    _status, asked = bridge.ask(**{"shelf.votes": "on"})
    answers = []

    def press() -> None:
        answers.append(bridge.decide(asked["request"]["id"], "shelf.votes")[0])

    threads = [threading.Thread(target=press) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(answers) == [200, 409, 409, 409, 409, 409] and len(bridge.presses) == 1


def test_the_snapshot_names_the_open_requests_and_nothing_of_the_reason(bridge):
    assert "settings_requests" not in bridge.call("GET", "/snapshot")[1]
    _status, asked = bridge.ask(next_step="shadow")
    (row,) = bridge.call("GET", "/snapshot")[1]["settings_requests"]
    assert (row["id"], row["session"], row["lines"]) == (asked["request"]["id"], "rs-dev-d", 1)
    assert set(row) == {"id", "session", "lineage", "lines", "created_at"}
    bridge.call("POST", "/settings/decide", {"id": row["id"], "dismiss": True}, headers=DEV_OPERATOR)
    assert "settings_requests" not in bridge.call("GET", "/snapshot")[1]


def test_one_owner_that_cannot_be_read_does_not_cost_the_list(bridge, monkeypatch):
    def broken(*_args):
        raise OSError("gone")

    monkeypatch.setattr(main_module, "rack_metrics_setting", broken)
    rows = bridge.settings()
    assert "rack_metrics" not in rows and "next_step" in rows


def test_a_disk_that_refuses_fails_the_line_and_changes_nothing(bridge, monkeypatch):
    def full(*_args):
        raise OSError(28, "No space left", "/invented/private/path")

    _status, asked = bridge.ask(shared_memory="on", next_step="shadow")
    monkeypatch.setattr(type(bridge.rack.switches), "save", full)
    _status, answer = bridge.decide(asked["request"]["id"], "shared_memory", "next_step")
    first, second = answer["request"]["lines"]
    assert (first["outcome"], first["note"]) == ("failed", "it could not be saved to disk")
    assert second["outcome"] == "applied" and not bridge.rack.switches.on(SHARED_MEMORY)


# ── the keys the page's controls name ───────────────────────────────────────────────────────────────────────

KEYS = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/settings-keys.json").read_text(encoding="utf-8"))
#: What a machine's own profiles, folders and plugins fill in.
VARIES = re.compile(r"^(plugin:|enabled:|profile\.|launch_folder\.)[^.]+")


def test_the_list_holds_the_keys_that_the_pages_completeness_test_reads(bridge):
    """`ui/tests/unit/settings-complete.test.ts` holds each control of the Settings page to these. A plugin's own are held to
    the same file by its tests."""
    bridge.rack.switches.offer_plugins(["worktree"], ["devices"])
    listed = {VARIES.sub(r"\1*", key) for key in bridge.settings() if not key.startswith("shelf.")}
    assert sorted(listed) == KEYS["bridge"]


def test_every_switch_that_the_features_route_sends_is_in_the_list(bridge):
    bridge.rack.switches.offer_plugins(["worktree"], ["devices"])
    rows = bridge.call("GET", "/features")[1]["features"]
    sent = {row["key"] for row in rows} | {row["enable_key"] for row in rows if row.get("enable_key")}
    assert sent and sent <= set(bridge.settings())
