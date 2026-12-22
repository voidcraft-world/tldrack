"""`GET` and `POST /memory` over real HTTP: who a request speaks for, which scope it reaches, and what it may not say.

The store's own rules (revisions, caps, one transaction per write) are `test_shared_memory.py`'s. Here the routes
resolve the caller from its pane: no tmux runs, `live` stands in for the tmux listing (so a session has the lineage a
test gives it), the pane map is a dict, and a session's LEAD run is the role the test hands `role_of`.
"""

from __future__ import annotations

import copy
import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

import pytest

from tldrack import main as main_module
from tldrack.decision_secret import DecisionSecret
from tldrack.features import SHARED_MEMORY, FeatureSwitches
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.rack_db import RackDb
from tldrack.shared_memory import MEMORY_BODY_MAX_BYTES, MEMORY_VALUE_MAX_BYTES, MemoryScope, MemoryStore
from tldrack.snapshot import PaneSessionCache

EXCHANGE = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/shared-memory-exchange.json").read_text(encoding="utf-8")
)
A, B = EXCHANGE["authors"]["rs-dev-a"]["lineage"], EXCHANGE["authors"]["rs-dev-b"]["lineage"]
C = "c0c0c0c0-0000-4000-8000-00000000000c"
RUN, OTHER_RUN = "R1211-0a0a", "R1211-0b0b"
#: rs-dev-a and rs-dev-b work in one run, rs-dev-c in another, rs-dev-d in none, and rs-dev-e has no lineage.
PANES = {"%1": "rs-dev-a", "%2": "rs-dev-b", "%3": "rs-dev-c", "%4": "rs-dev-d", "%5": "rs-dev-e"}
PANE_OF = {session: pane for pane, session in PANES.items()}
LINEAGES = {"rs-dev-a": A, "rs-dev-b": B, "rs-dev-c": C, "rs-dev-d": "d0d0d0d0-0000-4000-8000-00000000000d"}
ROLES = {"rs-dev-a": ("worker", RUN, "S1"), "rs-dev-b": ("lead", RUN), "rs-dev-c": ("worker", OTHER_RUN, "S1")}
EVIL = {"Origin": "https://evil.example"}


def live_rows(tmp_path: Path) -> dict[str, dict]:
    rows = {}
    for session in PANES.values():
        row: dict = {"title": None, "attached": False, "cwd": str(tmp_path), "profile": None, "pane_id": PANE_OF[session]}
        if session in LINEAGES:
            row["lineage"] = {"id": LINEAGES[session]}
        rows[session] = row
    return rows


class Rack:
    def __init__(self, port: int, store: MemoryStore, switches: FeatureSwitches, handler) -> None:
        self.port, self.store, self.switches, self.handler = port, store, switches, handler

    def call(self, method: str, path: str, body: object = None, *, pane: str | None = None, headers=None, raw=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        sent = {"Content-Type": "application/json", **({"X-VC-Pane": pane} if pane is not None else {}), **(headers or {})}
        data = raw if raw is not None else (json.dumps(body) if body is not None else None)
        conn.request(method, path, body=data, headers=sent)
        response = conn.getresponse()
        text = response.read()
        conn.close()
        return response, text

    def post(self, body: object, session: str | None = None, **kwargs):
        response, text = self.call("POST", "/memory", body, pane=PANE_OF.get(session or ""), **kwargs)
        return response.status, json.loads(text)

    def get(self, query: str, session: str | None = None, **kwargs):
        response, text = self.call("GET", f"/memory?{query}", pane=PANE_OF.get(session or ""), **kwargs)
        return response.status, json.loads(text)

    def stored(self) -> int:
        with self.store.db.read() as conn:
            return conn.execute("SELECT COUNT(*) FROM memory_records").fetchone()[0]


def build_rack(tmp_path: Path, monkeypatch, *, on: bool = True, db: RackDb | None = None, **parts):
    """A handler on a real port, and its server. `parts` are more of `build_status_handler`'s own."""
    live = live_rows(tmp_path)
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(live))
    (tmp_path / ".claude-a").mkdir(exist_ok=True)
    registry = ProfileRegistry(
        [Profile("a", "A", "claude", str(tmp_path / ".claude-a"), True)],
        "a",
        home=tmp_path,
        source="file",
        which=lambda name: f"/usr/bin/{name}",
    )
    switches = FeatureSwitches(tmp_path / "config" / "features.json")
    if on:
        switches.save({"set": {SHARED_MEMORY: True}})
    db = db or RackDb(tmp_path / "rack.sqlite")
    handler = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        # The dev rack's ports: the bridge's own page is an origin on one of them (page_origins.py).
        bridge_info={"pid": 1, "started_at": 0, "port": 7781, "status_port": 7791},
        control=ShutdownControl("status-only"),
        rack_db=db,
        profiles=registry,
        pane_sessions=PaneSessionCache(read=lambda: dict(PANES)),
        features=switches,
        **{"decision_secret": DecisionSecret("s" * 43), **parts},
    )
    # A session's run is what the LEAD service's roles say (lead/service.py `role_of`); the test hands them over.
    monkeypatch.setattr(handler.lead, "role_of", lambda session: ROLES.get(session))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()  # a short poll: `shutdown` waits one
    return Rack(httpd.server_address[1], MemoryStore(db), switches, handler), httpd


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built, httpd = build_rack(tmp_path, monkeypatch)
    yield built
    httpd.shutdown()
    httpd.server_close()


def setv(scope: str, key: str, value: object, if_rev: int = 0) -> dict:
    return {"op": "set", "scope": scope, "key": key, "if_rev": if_rev, "value": value}


def without_time(reply: dict) -> dict:
    """A reply with every `updated_at` and the error text set aside: the exchange fixture pins everything else."""
    reply = copy.deepcopy(reply)
    reply.pop("error", None)
    for record in [reply.get("record"), reply.get("current"), *(reply.get("records") or [])]:
        if isinstance(record, dict):
            record.pop("updated_at", None)
    return reply


# ── the two-agent exchange, replayed ────────────────────────────────────────────────────────────────────────


def test_the_two_agent_exchange_replays_over_http_status_for_status_and_reply_for_reply(rack):
    """schemas/tests/fixtures/shared-memory-exchange.json: two panes share a rack key, race, update, delete stale,
    recreate and page. Every status and reply matches apart from error text and updated_at."""
    for step in EXCHANGE["steps"]:
        session = step["pane"]
        if "post" in step:
            status, reply = rack.post(step["post"], session)
        else:
            status, reply = rack.get(step["get"], session)
        assert status == step["status"], step["note"]
        assert without_time(reply) == without_time(step["reply"]), step["note"]
        if status >= 400:
            assert isinstance(reply["error"], str) and reply["error"], step["note"]


# ── scopes ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_one_key_in_rack_run_and_session_scope_is_three_records(rack):
    for scope, value in (("rack", "for everyone"), ("run", "for the run"), ("session", "for me")):
        status, reply = rack.post(setv(scope, "notes/x", value), "rs-dev-a")
        assert status == 200 and reply["record"]["rev"] == 1 and reply["record"]["scope"] == scope
    for scope, value in (("rack", "for everyone"), ("run", "for the run"), ("session", "for me")):
        assert rack.get(f"scope={scope}&key=notes%2Fx", "rs-dev-a")[1]["record"]["value"] == value
    assert rack.stored() == 3


def test_a_run_is_shared_by_its_lead_and_workers_and_by_nobody_else(rack):
    assert rack.post(setv("run", "plan/state", {"wave": 3}), "rs-dev-a")[0] == 200
    status, reply = rack.get("scope=run&key=plan%2Fstate", "rs-dev-b")  # the lead of the same run
    assert status == 200 and reply["record"]["value"] == {"wave": 3} and reply["record"]["author"]["lineage"] == A
    assert rack.get("scope=run&key=plan%2Fstate", "rs-dev-c") == (200, {"record": None})  # another run's worker
    status, reply = rack.post(setv("run", "plan/state", {"wave": 9}), "rs-dev-c")
    assert status == 200 and reply["record"]["rev"] == 1, "another run's same key is a record of its own"
    status, reply = rack.get("scope=run", "rs-dev-d")  # in no run
    assert status == 422 and reply["code"] == "no_scope"
    status, reply = rack.post(setv("run", "plan/state", 1), "rs-dev-d")
    assert status == 422 and reply["code"] == "no_scope"
    assert rack.store.get(MemoryScope.run(RUN), "plan/state").value == {"wave": 3}


def test_a_session_scope_is_its_own_and_follows_its_lineage(rack):
    rack.post(setv("session", "scratch", "a's"), "rs-dev-a")
    rack.post(setv("session", "scratch", "b's"), "rs-dev-b")
    assert rack.get("scope=session&key=scratch", "rs-dev-a")[1]["record"]["value"] == "a's"
    assert rack.get("scope=session&key=scratch", "rs-dev-b")[1]["record"]["value"] == "b's"
    assert rack.get("scope=session&key=scratch", "rs-dev-d") == (200, {"record": None})
    assert rack.store.get(MemoryScope.session(A), "scratch").author.name == "rs-dev-a"
    # The scope's id is the lineage, never the name: a rename keeps the pane's session scope.
    assert rack.store.get(MemoryScope.session(B), "scratch").value == "b's"


def test_the_operator_reads_the_rack_scope_with_no_pane_and_nothing_else(rack):
    rack.post(setv("rack", "notes/a", 1), "rs-dev-a")
    response, text = rack.call("GET", "/memory?scope=rack")
    assert response.status == 200 and [r["key"] for r in json.loads(text)["records"]] == ["notes/a"]
    assert response.getheader("Cache-Control") == "no-store"
    for scope in ("run", "session"):
        status, reply = rack.get(f"scope={scope}")
        assert status == 403 and reply["code"] == "no_writer"
    status, reply = rack.post(setv("rack", "notes/b", 1))
    assert status == 403 and reply["code"] == "no_writer" and rack.stored() == 1


# ── who is asking ───────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("pane", ["%99", "not-a-pane", "%1 %2"])
def test_a_pane_that_names_no_live_session_is_refused_for_reads_and_writes(rack, pane):
    rack.post(setv("rack", "notes/a", 1), "rs-dev-a")
    for method, path, body in (
        ("POST", "/memory", setv("rack", "notes/b", 1)),
        ("GET", "/memory?scope=rack", None),
        ("GET", "/memory?scope=rack&key=notes%2Fa", None),
    ):
        response, text = rack.call(method, path, body, pane=pane)
        reply = json.loads(text)
        assert response.status == 403 and reply["code"] == "no_writer", (method, path)
        assert "records" not in reply and "record" not in reply
    assert rack.stored() == 1


def test_a_session_with_no_lineage_cannot_write_or_own_a_session_scope(rack):
    status, reply = rack.post(setv("rack", "notes/a", 1), "rs-dev-e")
    assert status == 403 and reply["code"] == "no_writer"
    status, reply = rack.get("scope=session", "rs-dev-e")
    assert status == 422 and reply["code"] == "no_scope"
    assert rack.get("scope=rack", "rs-dev-e")[0] == 200, "it may still read the rack's notes"
    assert rack.stored() == 0


@pytest.mark.parametrize(
    "extra",
    [
        {"author": {"lineage": B, "name": "rs-dev-b"}},
        {"author_lineage": B},
        {"scope_id": RUN},
        {"id": OTHER_RUN},
        {"session": "rs-dev-b"},
        {"lineage": B},
    ],
)
def test_a_write_that_names_its_author_or_scope_id_is_refused_whole(rack, extra):
    status, reply = rack.post({**setv("run", "notes/a", "x"), **extra}, "rs-dev-c")
    assert status == 400 and reply["code"] == "invalid"
    status, reply = rack.post({"op": "rm", "scope": "rack", "key": "notes/a", "if_rev": 1, **extra}, "rs-dev-c")
    assert status == 400 and reply["code"] == "invalid"
    assert rack.stored() == 0


def test_the_author_is_the_pane_s_session_whatever_else_the_request_says(rack):
    # A pane-free body naming a session is no writer; a pane's write is stamped with that pane's session.
    status, _ = rack.post(setv("rack", "notes/a", 1), None, headers={"X-VC-Session": "rs-dev-b"})
    assert status == 403
    status, reply = rack.post(setv("rack", "notes/a", 1), "rs-dev-a", headers={"X-VC-Session": "rs-dev-b"})
    assert status == 200 and reply["record"]["author"] == {"lineage": A, "name": "rs-dev-a"}
    # A query that names a session, or a scope id, is no read either.
    for query in ("scope=run&session=rs-dev-c", f"scope=run&run={OTHER_RUN}", f"scope=session&lineage={B}"):
        status, reply = rack.get(query, "rs-dev-a")
        assert status == 400 and reply["code"] == "invalid", query


# ── what a request may say ──────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "query",
    [
        "",
        "scope=everyone",
        "scope=rack&key=..%2Fetc",
        "scope=rack&key=-rf",
        "scope=rack&key=a&limit=1",
        "scope=rack&key=a&key=b",
        "scope=rack&scope=run",
        "scope=rack&limit=0",
        "scope=rack&limit=01",
        "scope=rack&limit=201",
        "scope=rack&limit=-1",
        "scope=rack&limit=1.5",
        "scope=rack&before=0",
        "scope=rack&before=99999999999999999",
        "scope=rack&prefix=%2F",
        "scope=rack&prefix=a%25",
        "scope=rack&key=" + "k" * 129,
        "scope=rack&a=1&b=2&c=3&d=4&e=5&f=6",
    ],
)
def test_a_read_that_does_not_parse_is_a_400(rack, query):
    status, reply = rack.get(query, "rs-dev-a")
    assert status == 400 and reply == {"ok": False, "code": "invalid", "error": reply["error"]} and reply["error"]


@pytest.mark.parametrize(
    "body",
    [
        [],
        "set",
        {},
        {"op": "put", "scope": "rack", "key": "a", "if_rev": 0, "value": 1},
        {"op": "set", "scope": "rack", "key": "a", "if_rev": 0},
        {"op": "set", "scope": "rack", "key": "a", "value": 1},
        {"op": "set", "scope": "team", "key": "a", "if_rev": 0, "value": 1},
        {"op": "set", "scope": "rack", "key": "a/../b", "if_rev": 0, "value": 1},
        {"op": "set", "scope": "rack", "key": "a", "if_rev": -1, "value": 1},
        {"op": "set", "scope": "rack", "key": "a", "if_rev": True, "value": 1},
        {"op": "set", "scope": "rack", "key": "a", "if_rev": "0", "value": 1},
        {"op": "set", "scope": "rack", "key": "a", "if_rev": 2**53, "value": 1},
        {"op": "set", "scope": "rack", "key": "a", "if_rev": 0, "value": "x" * (MEMORY_VALUE_MAX_BYTES + 1)},
        {"op": "set", "scope": "rack", "key": "a", "if_rev": 0, "value": json.loads("[" * 40 + "]" * 40)},
        {"op": "rm", "scope": "rack", "key": "a", "if_rev": 0},
        {"op": "rm", "scope": "rack", "key": "a", "if_rev": 1, "value": 1},
    ],
)
def test_a_write_that_does_not_parse_is_a_400_and_stores_nothing(rack, body):
    status, reply = rack.post(body, "rs-dev-a")
    assert status == 400 and reply["error"]
    # A body that is no object is the core's refusal, `{error}` alone (the wire's `code` is optional); every other
    # refusal is the route's own and says which.
    assert reply.get("code") == ("invalid" if isinstance(body, dict) else None)
    assert rack.stored() == 0


def test_a_non_finite_number_and_an_oversized_body_are_refused(rack):
    response, text = rack.call(
        "POST", "/memory", raw='{"op": "set", "scope": "rack", "key": "a", "if_rev": 0, "value": NaN}', pane="%1"
    )
    assert response.status == 400 and json.loads(text)["code"] == "invalid"
    big = json.dumps(setv("rack", "a", "x" * 100)).replace(" ", " " * MEMORY_BODY_MAX_BYTES, 1)
    response, text = rack.call("POST", "/memory", raw=big, pane="%1")
    assert response.status == 400 and rack.stored() == 0
    response, _ = rack.call("POST", "/memory", raw="{nope", pane="%1")
    assert response.status == 400 and rack.stored() == 0


def test_a_stale_revision_is_a_409_with_the_record_as_it_stands(rack):
    rack.post(setv("rack", "notes/a", "first"), "rs-dev-a")
    rack.post(setv("rack", "notes/a", "second", 1), "rs-dev-a")
    status, reply = rack.post(setv("rack", "notes/a", "lost update", 1), "rs-dev-b")
    assert status == 409 and reply["code"] == "stale_rev" and reply["current"]["value"] == "second"
    assert reply["current"]["rev"] == 2 and reply["current"]["author"]["name"] == "rs-dev-a"
    status, reply = rack.post({"op": "rm", "scope": "rack", "key": "notes/a", "if_rev": 1}, "rs-dev-b")
    assert status == 409 and reply["current"]["rev"] == 2
    status, reply = rack.post({"op": "rm", "scope": "rack", "key": "notes/gone", "if_rev": 1}, "rs-dev-b")
    assert status == 409 and reply["current"] is None
    assert rack.store.get(MemoryScope.rack(), "notes/a").value == "second"


def test_a_full_scope_is_a_507_and_keeps_what_it_holds(rack, monkeypatch):
    monkeypatch.setattr("tldrack.shared_memory.MEMORY_SCOPE_MAX_KEYS", 1)
    assert rack.post(setv("rack", "a", 1), "rs-dev-a")[0] == 200
    status, reply = rack.post(setv("rack", "b", 1), "rs-dev-a")
    assert status == 507 and reply["code"] == "full" and rack.stored() == 1


# ── the guards ──────────────────────────────────────────────────────────────────────────────────────────────


def test_another_site_reaches_neither_route(rack):
    rack.post(setv("rack", "notes/a", "kept"), "rs-dev-a")
    response, text = rack.call("POST", "/memory", setv("rack", "notes/b", 1), pane="%1", headers=EVIL)
    assert response.status == 403 and rack.stored() == 1
    response, text = rack.call("GET", "/memory?scope=rack", pane="%1", headers=EVIL)
    assert response.status == 403 and b"kept" not in text
    response, text = rack.call("GET", "/memory?scope=rack", headers={"Host": "rebound.example"})
    assert response.status == 403 and b"kept" not in text
    response, _ = rack.call("OPTIONS", "/memory", headers={**EVIL, "Access-Control-Request-Method": "POST"})
    assert response.status == 403


def test_the_rack_s_own_page_reads_the_rack_scope(rack):
    rack.post(setv("rack", "notes/a", "kept"), "rs-dev-a")
    for headers in ({"Origin": "http://127.0.0.1:7791"}, {"Sec-Fetch-Site": "same-origin", "Host": "127.0.0.1:7791"}):
        response, text = rack.call("GET", "/memory?scope=rack", headers=headers)
        assert response.status == 200 and json.loads(text)["records"][0]["value"] == "kept", headers


# ── the switch ──────────────────────────────────────────────────────────────────────────────────────────────


def test_off_by_default_both_routes_refuse_and_nothing_is_stored(tmp_path, monkeypatch):
    built, httpd = build_rack(tmp_path, monkeypatch, on=False)
    try:
        assert built.switches.on(SHARED_MEMORY) is False, "a stranger's rack starts with shared memory off"
        for status, reply in (
            built.post(setv("rack", "notes/a", 1), "rs-dev-a"),
            built.get("scope=rack", "rs-dev-a"),
            built.get("scope=rack"),
            built.get("scope=rack&key=notes%2Fa", "rs-dev-a"),
            built.post({"op": "rm", "scope": "rack", "key": "notes/a", "if_rev": 1}, "rs-dev-a"),
        ):
            assert status == 503 and reply["feature"] == SHARED_MEMORY
            assert reply["error"].startswith("shared memory is off") and "Settings" in reply["error"]
        assert built.stored() == 0
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_switching_it_off_stops_the_next_request_and_keeps_what_was_stored(rack):
    assert rack.post(setv("rack", "notes/a", "kept"), "rs-dev-a")[0] == 200
    rack.switches.save({"set": {SHARED_MEMORY: False}})
    status, reply = rack.get("scope=rack&key=notes%2Fa", "rs-dev-a")
    assert status == 503 and "record" not in reply
    assert rack.post(setv("rack", "notes/b", 1), "rs-dev-a")[0] == 503
    rack.switches.save({"set": {SHARED_MEMORY: True}})
    assert rack.get("scope=rack&key=notes%2Fa", "rs-dev-a")[1]["record"]["value"] == "kept"
    assert rack.stored() == 1


@pytest.fixture
def bare(tmp_path):
    """A bridge built with no rack database, with the switch on."""
    switches = FeatureSwitches(tmp_path / "features.json")
    switches.save({"set": {SHARED_MEMORY: True}})
    handler = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        features=switches,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()  # a short poll: `shutdown` waits one
    yield Rack(httpd.server_address[1], None, switches, handler)  # type: ignore[arg-type]
    httpd.shutdown()
    httpd.server_close()


def test_a_bridge_with_no_rack_database_answers_503(bare):
    assert bare.get("scope=rack")[0] == 503
    assert bare.post(setv("rack", "a", 1))[0] == 503


# ── values stay on their route ──────────────────────────────────────────────────────────────────────────────


def test_a_canary_is_served_by_get_memory_and_by_nothing_else(rack, capsys):
    canary = "canary-7f3a1c-never-leaves-memory"
    key = "canary/key-9b2e"
    for scope in ("rack", "run", "session"):
        assert rack.post(setv(scope, key, {"note": canary}), "rs-dev-a")[0] == 200
    assert canary in rack.call("GET", f"/memory?scope=rack&key={quote(key, safe='')}")[1].decode()
    # Every hook the pane's agent sends gets its answer back without the value or the key.
    for event, payload in (
        ("SessionStart", {"session_id": "11111111-1111-4111-8111-111111111111", "source": "startup"}),
        ("UserPromptSubmit", {"session_id": "11111111-1111-4111-8111-111111111111", "prompt": "what is stored?"}),
        ("PreToolUse", {"session_id": "11111111-1111-4111-8111-111111111111", "tool_name": "Bash", "tool_input": {}}),
        ("Stop", {"session_id": "11111111-1111-4111-8111-111111111111"}),
    ):
        for pane in ("%1", "%4"):
            response, text = rack.call("POST", f"/hook?event={event}", payload, pane=pane)
            assert response.status == 200, (event, pane)
            assert canary.encode() not in text and key.encode() not in text, (event, pane)
    for path in ("/snapshot", "/activity", "/features", "/lead/state"):
        response, text = rack.call("GET", path)
        assert canary.encode() not in text and key.encode() not in text, path
    printed = capsys.readouterr()
    assert canary not in printed.out + printed.err and key not in printed.out + printed.err
