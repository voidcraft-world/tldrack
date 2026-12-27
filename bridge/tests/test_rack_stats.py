"""rack_stats.py and `GET /stats`: what TLDRack itself uses, counted once, with no text kept."""

import json
import sqlite3
import stat
import subprocess
import time
from datetime import datetime
from pathlib import Path

import pytest

from tldrack import rack_stats
from tldrack.claude_cli import AgentRefused, PlanLedger, run_agent
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.rack_load import LoadSampler
from tldrack.rack_stats import HOUR, ModelCall, PartLoad, RackStats, read_result
from tldrack.session_costs import SessionCostStore
from tldrack.settings import Settings
from dev_page import DEV_SETTINGS

FIXTURE = Path(__file__).parents[2] / "schemas/tests/fixtures/stats.json"
NOON = datetime(2026, 12, 5, 12).timestamp()
RESULT = {
    "type": "result",
    "is_error": False,
    "result": "SECRET",
    "usage": {"input_tokens": 50, "cache_creation_input_tokens": 1500, "cache_read_input_tokens": 100, "output_tokens": 95},
    "modelUsage": {"claude-opus-5-6[1m]": {}},
    "total_cost_usd": 0.0125,
    "duration_ms": 2100,
}


@pytest.fixture
def clock():
    return [NOON]


@pytest.fixture
def stats(tmp_path, clock):
    store = RackStats(tmp_path / "state" / "rack-stats.sqlite", clock=lambda: clock[0])
    rack_stats.configure(store)
    yield store
    rack_stats.configure(None)


def part(name="bridge", cpu_s=3.0, rss=100):
    return PartLoad(name, cpu_s=cpu_s, wall_s=60.0, rss_bytes=rss, processes=1)


def test_a_result_is_read_for_its_counts_alone():
    call = read_result("briefs", "claude", "opus", RESULT)
    assert call == ModelCall("briefs", "claude", "claude-opus-5-6", True, 1650, 95, 0.0125, 2100)
    assert read_result("briefs", "claude", "opus", RESULT, {"model": "claude-haiku-5-5"}).model == "claude-haiku-5-5"
    assert read_result("briefs", "claude", "opus", None) == ModelCall("briefs", "claude", "opus", False)
    odd = {"is_error": True, "usage": {"input_tokens": -4, "output_tokens": "9"}, "total_cost_usd": True}
    assert read_result("briefs", "claude", "opus", odd) == ModelCall("briefs", "claude", "opus", False)


def test_calls_are_summed_per_day_feature_account_and_model(stats, clock):
    stats.add_call(read_result("names", "claude", "opus", RESULT))
    stats.add_call(ModelCall("names", "claude", "claude-opus-5-6", False))
    stats.add_call(ModelCall("names", "claude-b", "claude-opus-5-6", False))
    first, second = stats.calls(7)
    assert (first["day"], first["calls"], first["failed"], first["list_usd"]) == ("2026-12-05", 2, 1, 0.0125)
    assert second["profile"] == "claude-b" and second["list_usd"] is None, "nothing reported is not zero"
    clock[0] += 7 * 86400
    assert stats.calls(7) == [] and len(stats.calls(8)) == 2
    assert stats.since() == NOON
    assert stat.S_IMODE(stats.path.stat().st_mode) == 0o600
    assert b"SECRET" not in b"".join(path.read_bytes() for path in stats.path.parent.iterdir())


def test_the_load_is_one_row_an_hour_and_a_day_over_a_long_range(stats, clock):
    stats.add_load([part(), part("laya", 6.0, 40)])
    stats.add_load([part(cpu_s=9.0, rss=300)])
    clock[0] += HOUR
    stats.add_load([part(cpu_s=0.0)])
    hours = stats.load(7)
    assert hours["step"] == HOUR
    assert [(p["at"], p["part"], p["cpu_percent"], p["rss_bytes"], p["rss_max_bytes"]) for p in hours["points"]] == [
        (NOON, "bridge", 10.0, 200, 300),
        (NOON, "laya", 10.0, 40, 40),
        (NOON + HOUR, "bridge", 0.0, 100, 100),
    ]
    days = stats.load(30)
    assert days["step"] == 24 * HOUR
    midnight = datetime(2026, 12, 5).timestamp()
    assert [(p["at"], p["part"], p["cpu_percent"]) for p in days["points"]] == [
        (midnight, "bridge", 6.67),
        (midnight, "laya", 10.0),
    ]


def test_what_is_older_than_the_range_kept_goes(stats, clock):
    stats.add_call(ModelCall("names", "claude", "m", True))
    stats.add_load([part()])
    clock[0] += 91 * 86400
    stats.add_load([part()])
    assert stats.since() == clock[0]


def test_the_switch_stops_new_calls_and_keeps_the_old_ones(tmp_path):
    on = [True]
    store = RackStats(tmp_path / "s.sqlite", enabled=lambda: on[0])
    call = ModelCall("names", "claude", "m", True)
    assert store.add_call(call) is True
    on[0] = False
    assert store.add_call(call) is False
    assert store.calls(1)[0]["calls"] == 1


def test_a_note_without_a_store_or_with_a_broken_one_is_dropped(tmp_path):
    call = ModelCall("names", "claude", "m", True)
    rack_stats.configure(None)
    rack_stats.note(call)
    (tmp_path / "s.sqlite").write_text("not a database, and long enough to be refused as one" * 40)
    rack_stats.configure(RackStats(tmp_path / "s.sqlite"))
    try:
        rack_stats.note(call)
    finally:
        rack_stats.configure(None)
    with pytest.raises(ValueError, match="unknown feature"):
        RackStats(tmp_path / "t.sqlite").add_call(ModelCall("mystery", "claude", "m", True))


class Profiles:
    def auth_info(self, profile):
        return {"profile": profile, "billing": "subscription", "signed_in": True}

    def headless_call(self, profile, **_kwargs):
        return {"profile": profile, "argv": ["claude", "-p"], "env": {}}


def request(**agent):
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "SECRET"}]
    return {"agent": {"profile": "claude", "budget_usd": 0.1, **agent}, "messages": messages, "model": "opus", "max_tokens": 9}


def test_every_way_an_agent_call_ends_is_one_row(stats):
    def ends(stdout):
        return lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")

    def slow(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 1)

    init = json.dumps({"type": "system", "subtype": "init", "apiKeySource": "none", "model": "claude-opus-5-6"})
    run_agent(request(feature="names"), Profiles(), PlanLedger(), run=ends(f"{init}\n{json.dumps(RESULT)}"))
    for run in (slow, ends(init)):
        with pytest.raises(AgentRefused):
            run_agent(request(), Profiles(), PlanLedger(), run=run)
    agents, names = stats.calls(1)[:-1], stats.calls(1)[-1]
    assert (names["feature"], names["model"], names["calls"], names["failed"]) == ("names", "claude-opus-5-6", 1, 0)
    assert {row["feature"] for row in agents} == {"agents"} and sum(row["failed"] for row in agents) == 2


def test_a_plugin_reports_its_own_call(tmp_path, stats):
    from tldrack.profiles import Profile, ProfileRegistry

    registry = ProfileRegistry([Profile("claude", "ONE", "claude", None, False)], "claude", home=tmp_path, source="file")
    call = {"profile": "claude", "argv": ["claude", "-p", "--model", "haiku", "--tools", ""]}
    registry.note_call("briefs", call, json.dumps(RESULT))
    registry.note_call("ranking", call, None)
    registry.note_call("ranking", {}, "not json")
    rows = stats.calls(1)
    assert [(row["feature"], row["profile"], row["model"], row["failed"]) for row in rows] == [
        ("briefs", "claude", "claude-opus-5-6", 0),
        ("ranking", "None", "unknown", 1),
        ("ranking", "claude", "haiku", 1),
    ]


# ── GET /stats ───────────────────────────────────────────────────────────────


class Laya:
    name = "laya"

    def daily_calls(self, days):
        return [{"day": "2026-12-05", "surface": "agent_open_work", "calls": days, "ms": 210}]


def handler(tmp_path, **kwargs):
    from tldrack.icons import SessionIconStore
    from tldrack.models import SessionModelStore

    cls = build_status_handler(
        StatusStore(),
        SessionIconStore(tmp_path / "icons.json"),
        SessionModelStore(tmp_path / "models.json"),
        "test",
        {},
        ShutdownControl("status-only"),
        settings=kwargs.pop("settings", DEV_SETTINGS),
        **kwargs,
    )
    assert cls.GET_ROUTES["/stats"] == "_handle_get_stats"
    h = object.__new__(cls)
    h.headers = {"Origin": "http://127.0.0.1:5173"}
    h.answers = []
    h._send_json = lambda status, body: h.answers.append((status, body))
    return h


def ask(h, query=""):
    h.path = f"/stats{query}"
    h._handle_get_stats()
    return h.answers[-1]


def shape(value):
    """The keys and the kinds of value, with one row standing for its list."""
    if isinstance(value, dict):
        return {key: shape(item) for key, item in value.items()}
    if isinstance(value, list):
        return [shape(value[0])] if value else []
    return "number" if isinstance(value, (int, float)) and not isinstance(value, bool) else type(value).__name__


def test_the_reply_has_the_shape_the_page_reads(tmp_path, stats):
    from tldrack.profiles import Profile, ProfileRegistry

    stats._clock = time.time
    stats.add_call(read_result("names", "claude", "opus", RESULT))
    stats.add_load([part()])
    costs = SessionCostStore(tmp_path / "costs.json")
    costs.record("0123abcd-4567", 1.25, "vc-1")
    sampler = LoadSampler(lambda parts: None, processes=list)
    sampler.tick()
    sampler.tick()
    h = handler(
        tmp_path,
        rack_stats=stats,
        load_sampler=sampler,
        costs=costs,
        plugins={"laya": Laya()},
        profiles=ProfileRegistry(
            [Profile("claude", "ONE", "claude", None, False), Profile("shell", "SHELL", "shell", None, False)],
            "claude",
            home=tmp_path,
            source="file",
        ),
        settings=Settings(allowed_origins=DEV_SETTINGS.allowed_origins, session_namer="opus"),
    )
    status, body = ask(h)
    want = json.loads(FIXTURE.read_text())
    assert status == 200
    assert [row["id"] for row in body["accounts"]] == ["claude"], "a shell spends no account"
    assert body["accounts"][0]["usage"] is None and body["laya"][0]["calls"] == 7
    want["accounts"], body["accounts"] = [], []
    assert shape(body) == shape(want)


def test_the_range_is_checked_and_a_missing_part_says_so(tmp_path, stats):
    h = handler(tmp_path, rack_stats=stats)
    for query in ("?days=0", "?days=91", "?days=-1", "?days=x", "?days=7.5"):
        assert ask(h, query)[0] == 400, query
    status, body = ask(h, "?days=90")
    assert status == 200 and body["laya"] is None and body["load"]["now"] is None and body["calls"] == []
    assert ask(handler(tmp_path))[0] == 503
    h.headers = {"Sec-Fetch-Site": "cross-site"}
    assert ask(h)[0] == 403, "another site's <img> can start no read of the store"


def test_a_store_that_cannot_be_read_is_a_503(tmp_path, monkeypatch, stats):
    def broken(_days):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(stats, "calls", broken)
    status, body = ask(handler(tmp_path, rack_stats=stats))
    assert status == 503 and "OperationalError" in body["error"]
