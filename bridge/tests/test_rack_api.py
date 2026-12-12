"""The rack API a `tldrack run` script holds (rack_script/rack.mjs), under real Node.

Two halves:

- **The mapping.** `runner.mjs` runs a script against a FAKE bridge that records every request and answers
  from a table, so each API call is held to the one request it makes (method, path, query, body, the pane
  and key headers), every refusal to the code it throws, and the calls that must make no request at all
  (a LEAD's waits, a verb or path outside the surface, a wait with no time left, the LEAD group from anyone
  but the lead) to an empty record. A LEAD's keyed verbs go through a real relay (lead_relay.py), and a
  script that hunts for the key finds nothing.
- **The door.** `tldrack run` end to end against the real handler, as test_script_runner.py does: `args`
  arrive, a body script returns, the context leaves the environment before the script runs, and `--api`
  prints the types without asking any bridge.

Node is required: without one these tests skip on a workstation and fail under CI (test_script_runner.py
says why).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from tldrack.rack_script import node_supported, node_version
from tldrack.rack_script.cli import CONTEXT_ENV, RACK_TYPES, RUNNER
from tldrack.rack_script.lead_relay import LeadRelay
from tldrack.rack_script.script_runs import ScriptRuns

NODE = shutil.which("node")
PANE = "%7"
KEY = "k" * 43


@pytest.fixture(autouse=True)
def needs_node():
    if NODE is None or not node_supported(node_version(NODE)):
        if os.environ.get("CI"):
            pytest.fail("CI must install node for the script runner's tests")
        pytest.skip("no supported node on PATH")


# ── a fake bridge ───────────────────────────────────────────────────────────

ROW_A = {
    "session": "rs-dev-a",
    "state": "busy",
    "live": True,
    "age_seconds": 3.5,
    "message": "the agent's own words, never in a trimmed row",
    "cwd": "/somewhere/private",
    "usage": {"input_tokens": 1},
    "profile": "claude-primary",
    "model": "claude-opus-5-5",
    "context_left": 70,
    "work_tree": {"path": "/somewhere/private", "branch": "lead/r1-s1", "main": "/x", "by": "cwd"},
    "lineage": {"id": "a58abf1a-8173-472b-9986-ee22e46f41c8", "parent_id": "b8f9c735-ce07-44ec-a83a-e660aa4bc3bb"},
    "worker": {"run": "R1", "step": "S1"},
    "tasks": {"done": 1, "total": 3, "current": "write it"},
    "stuck": {"reason": "no_progress"},
}
ROW_B = {"session": "rs-dev-b", "state": "free", "live": True, "lead": {"run": "R1", "open_decisions": 0}}
LEAD_STATE = {
    "runs": [
        {
            "id": "R1",
            "steps": [
                {
                    "step_id": "S1",
                    "title": "one",
                    "kind": "change",
                    "state": "running",
                    "worker_session": "rs-dev-a",
                    "branch": "lead/r1-s1",
                    "pr_url": None,
                    "ci": None,
                },
                {
                    "step_id": "S2",
                    "title": "two",
                    "kind": "report",
                    "state": "closed",
                    "worker_session": "gone-c",
                    "branch": None,
                    "pr_url": "https://example.invalid/pr/2",
                    "ci": "pass",
                },
            ],
        }
    ]
}
RECORD = {
    "scope": "rack",
    "key": "claims/x",
    "value": {"by": "a"},
    "rev": 4,
    "author": {"lineage": ROW_A["lineage"]["id"], "name": "rs-dev-a"},
    "updated_at": 1.0,
}
CHECKLIST = {
    "owner": ROW_A["lineage"]["id"],
    "session": "rs-dev-a",
    "title": "t",
    "items": [],
    "progress": {"done": 0, "total": 0, "current": None, "title": "t"},
}


def answers() -> dict:
    """(method, path) → (status, body): what the fake bridge says to each route a script may call."""
    return {
        ("GET", "/snapshot"): (200, {"sessions": [ROW_A, ROW_B]}),
        ("GET", "/status"): (200, {"session": "rs-dev-b", "state": "free", "age_seconds": 1, "message": None}),
        ("GET", "/capture"): (200, {"session": "rs-dev-b", "lines": ["$"], "live": True}),
        ("GET", "/wait"): (
            200,
            {"session": "rs-dev-b", "state": "free", "matched": True, "replaced": False, "timed_out": False, "waited_ms": 1},
        ),
        ("GET", "/wait-any"): (
            200,
            {
                "session": "rs-dev-b",
                "state": "free",
                "matched": True,
                "replaced": False,
                "timed_out": False,
                "waited_ms": 1,
                "sessions": [],
            },
        ),
        ("GET", "/memory"): (200, {"record": RECORD}),
        ("POST", "/memory"): (200, {"ok": True, "record": RECORD}),
        ("POST", "/checklist/tick"): (200, {"ok": True, "checklist": CHECKLIST}),
        ("POST", "/checklist/mine"): (200, {"ok": True, "checklist": CHECKLIST}),
        ("GET", "/lead/state"): (200, LEAD_STATE),
        ("GET", "/missions"): (200, {"missions": [{"id": "m-1", "members": [{"session": "rs-dev-a"}]}]}),
        ("POST", "/missions"): (200, {"ok": True}),
        ("GET", "/plugin/worktree/state"): (200, {"repos": []}),
        ("POST", "/script-runs/trace"): (200, {"ok": True}),
        **{
            ("POST", f"/lead/{verb}"): (200, {"ok": True})
            for verb in ("whoami", "receipt", "question", "peek", "tell", "brief", "ask", "progress")
        },
    }


class FakeBridge:
    def __init__(self, table: dict) -> None:
        self.table = table
        self.seen: list[dict] = []
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def _answer(self) -> None:
                url = urlparse(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                bridge.seen.append(
                    {
                        "method": self.command,
                        "path": url.path,
                        "query": {k: v[0] for k, v in parse_qs(url.query).items()},
                        "body": json.loads(raw) if raw else None,
                        "pane": self.headers.get("X-VC-Pane"),
                        "key": self.headers.get("X-VC-Lead-Key"),
                        "fetch_site": self.headers.get("Sec-Fetch-Site"),
                    }
                )
                status, body = bridge.table.get((self.command, url.path), (404, {"error": f"unknown path {url.path}"}))
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _answer

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def bridge():
    fake = FakeBridge(answers())
    yield fake
    fake.close()


def run(bridge: FakeBridge, script: str, tmp_path: Path, lead_key: str | None = None, **context) -> dict:
    """Run `script` under runner.mjs against `bridge`; `{ok, result}` or `{ok: False, error}`. With `lead_key`,
    a real relay holds it, as `tldrack run` does for a lead, and the script gets only the relay's socket."""
    with LeadRelay(lead_key, bridge.port, PANE) if lead_key else _no_relay() as relay:
        return _run(bridge, script, tmp_path, lead_socket=relay.socket_path if relay else None, **context)


class _no_relay:
    def __enter__(self):
        return None

    def __exit__(self, *_exc):
        return None


def _run(bridge: FakeBridge, script: str, tmp_path: Path, **context) -> dict:
    scratch = tmp_path / f"run-{len(list(tmp_path.iterdir()))}"
    scratch.mkdir()
    (scratch / "script.mjs").write_text(script)
    given = {
        "v": 1,
        "port": bridge.port,
        "pane": PANE,
        "session": "rs-dev-a",
        "role": "other",
        "run": None,
        "lead_socket": None,
        "deadline_ms": int(time.time() * 1000) + 60_000,
        "args": [],
        **context,
    }
    env = {**os.environ, CONTEXT_ENV: json.dumps(given)}
    done = subprocess.run(
        [NODE, str(RUNNER), str(scratch / "script.mjs"), str(scratch / "result.json"), str(scratch / "error.json"), str(scratch)],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if done.returncode == 0:
        return {"ok": True, "result": json.loads((scratch / "result.json").read_text())}
    return {"ok": False, "error": json.loads((scratch / "error.json").read_text()), "stderr": done.stderr}


def caught(call: str) -> str:
    """A body that runs `call` and returns what it threw, as data."""
    return (
        f"try {{ await {call}; return {{ threw: false }} }}"
        " catch (e) { return { threw: true, name: e.name, code: e.code, verb: e.verb, status: e.status, message: e.message, current: e.current ?? null, feature: e.feature ?? null } }"
    )


# ── every call is the one request it documents ──────────────────────────────

MAPPING = [
    ("rack.sessions()", "GET", "/snapshot", {}, None),
    ("rack.status('rs-dev-b')", "GET", "/status", {"session": "rs-dev-b"}, None),
    ("rack.capture('rs-dev-b', 5)", "GET", "/capture", {"session": "rs-dev-b", "lines": "5"}, None),
    ("rack.memory.get('claims/x')", "GET", "/memory", {"scope": "rack", "key": "claims/x"}, None),
    ("rack.memory.get('k', { scope: 'run' })", "GET", "/memory", {"scope": "run", "key": "k"}, None),
    (
        "rack.memory.list({ prefix: 'claims/', limit: 10, before: 9 })",
        "GET",
        "/memory",
        {"scope": "rack", "prefix": "claims/", "limit": "10", "before": "9"},
        None,
    ),
    (
        "rack.memory.set('claims/x', { by: 'a' }, { if_rev: 0 })",
        "POST",
        "/memory",
        {},
        {"op": "set", "scope": "rack", "key": "claims/x", "if_rev": 0, "value": {"by": "a"}},
    ),
    (
        "rack.memory.delete('claims/x', { scope: 'session', if_rev: 4 })",
        "POST",
        "/memory",
        {},
        {"op": "rm", "scope": "session", "key": "claims/x", "if_rev": 4},
    ),
    ("rack.plan.step('c1234567', 'working')", "POST", "/checklist/tick", {}, {"item": "c1234567", "state": "working"}),
    (
        "rack.plan.step('3', undefined, { of: 'rs-dev-b' })",
        "POST",
        "/checklist/tick",
        {},
        {"item": "3", "state": "done", "of": "rs-dev-b"},
    ),
    ("rack.plan.get()", "POST", "/checklist/mine", {}, {}),
    ("rack.plan.get('rs-dev-b')", "POST", "/checklist/mine", {}, {"of": "rs-dev-b"}),
    ("rack.lead.state()", "GET", "/lead/state", {}, None),
    (
        "rack.lead.call('tell', { step: 'S1', text: 'hi' })",
        "POST",
        "/lead/tell",
        {},
        {"session": "rs-dev-a", "step": "S1", "text": "hi"},
    ),
    ("rack.lead.call('peek', { step: 'S1' })", "POST", "/lead/peek", {}, {"session": "rs-dev-a", "step": "S1"}),
    ("rack.mission.note('found it')", "POST", "/missions", {}, {"op": "note", "session": "rs-dev-a", "text": "found it"}),
    ("rack.mission.status('m-9')", "GET", "/missions", {"mission": "m-9"}, None),
    ("rack.plugin('worktree').get('state', { repo: 'r' })", "GET", "/plugin/worktree/state", {"repo": "r"}, None),
    ("rack.plugin('worktree').get('/state')", "GET", "/plugin/worktree/state", {}, None),
]


@pytest.mark.parametrize(("call", "method", "path", "query", "body"), MAPPING, ids=[row[0] for row in MAPPING])
def test_each_call_is_the_one_request_it_documents(bridge, tmp_path, call, method, path, query, body):
    role = "lead" if call.startswith("rack.lead.") else "other"
    got = run(bridge, f"await {call}; return null", tmp_path, lead_key=KEY, role=role)
    assert got["ok"], got
    (seen,) = bridge.seen
    assert (seen["method"], seen["path"], seen["query"], seen["body"]) == (method, path, query, body)
    assert seen["pane"] == PANE, "every call names its pane"
    assert seen["fetch_site"] is None, "never a browser's header: the expensive routes would refuse it"
    keyed = path in ("/lead/tell", "/lead/peek")
    assert seen["key"] == (KEY if keyed else None), "the relay adds a lead's key, only to a lead's verb"


def test_waits_are_clamped_to_the_time_the_run_has_left(bridge, tmp_path):
    got = run(
        bridge,
        "await rack.wait('rs-dev-b', ['free', 'attention'], { timeout_ms: 600000 }); "
        "await rack.wait_any(['rs-dev-a', 'rs-dev-b'], ['free']); return null",
        tmp_path,
        deadline_ms=int(time.time() * 1000) + 6000,
    )
    assert got["ok"], got
    first, second = bridge.seen
    assert (first["path"], first["query"]["session"], first["query"]["for"]) == ("/wait", "rs-dev-b", "free,attention")
    assert (second["path"], second["query"]["sessions"], second["query"]["for"]) == ("/wait-any", "rs-dev-a,rs-dev-b", "free")
    for seen in (first, second):
        assert 0 < int(seen["query"]["timeout_ms"]) <= 4000, "the deadline less the reserve, never the asked 600 s"


def test_a_wait_with_no_time_left_refuses_without_a_request(bridge, tmp_path):
    got = run(bridge, caught("rack.wait('rs-dev-b', ['free'])"), tmp_path, deadline_ms=int(time.time() * 1000) + 1000)
    assert got["result"]["code"] == "no_time" and bridge.seen == []


@pytest.mark.parametrize(
    "call", ["rack.wait('rs-dev-b', ['free'])", "rack.wait_any(['rs-dev-a'], ['free'])", "rack.lead.call('wait', {})"]
)
def test_a_lead_never_waits_and_the_refusal_is_immediate(bridge, tmp_path, call):
    began = time.monotonic()
    got = run(bridge, caught(call), tmp_path, role="lead", lead_key=KEY)
    assert got["result"]["threw"] and got["result"]["name"] == "RackError" and got["result"]["code"] == "lead_never_waits"
    assert bridge.seen == [], "refused before any request"
    assert time.monotonic() - began < 10


@pytest.mark.parametrize(
    "call",
    [
        "rack.lead.call('spawn', { step: 'S9' })",
        "rack.lead.call('merge', { step: 'S1' })",
        "rack.lead.call('status')",
        "rack.lead.call('launch', {})",
        "rack.plugin('worktree').get('../../shutdown')",
        "rack.plugin('worktree').get('a/./b')",
        "Promise.resolve().then(() => rack.plugin('../x'))",
        "rack.lead.call('ask', { text: 'q' })",
        "rack.lead.call('brief', {})",
        "rack.lead.call('escalate', { text: 'x' })",
        "rack.lead.call('end', {})",
        "rack.lead.call('hold', {})",
        "rack.lead.call('close', { step: 'S1' })",
    ],
)
def test_verbs_and_paths_outside_the_surface_never_leave_the_process(bridge, tmp_path, call):
    got = run(bridge, caught(call), tmp_path, role="lead", lead_key=KEY)
    assert got["result"]["threw"] and got["result"]["code"] == "not_allowed", got
    assert bridge.seen == []


def test_an_older_bridge_says_it_predates_each_call(tmp_path):
    old = FakeBridge({})
    try:
        for call, path in [
            ("rack.sessions()", "/snapshot"),
            ("rack.wait_any(['rs-dev-a'], ['free'])", "/wait-any"),
            ("rack.memory.get('k')", "/memory"),
            ("rack.plan.get()", "/checklist/mine"),
            ("rack.lead.call('tell', { step: 'S1', text: 'x' })", "/lead/tell"),
            ("rack.lead.state()", "/lead/state"),
        ]:
            role = "lead" if call.startswith("rack.lead.") else "other"
            got = run(old, caught(call), tmp_path, role=role, lead_key=KEY)["result"]
            assert (got["code"], got["status"]) == ("route_missing", 404), call
            assert f"predates {path}" in got["message"] and "restart" in got["message"]
    finally:
        old.close()


def test_a_route_that_answers_its_own_404_is_a_refusal_and_no_checklist_is_null(tmp_path):
    table = answers()
    table[("POST", "/checklist/mine")] = (404, {"ok": False, "error": "no checklist here or above"})
    table[("POST", "/lead/receipt")] = (404, {"ok": False, "error": "no tell T-1"})
    fake = FakeBridge(table)
    try:
        assert run(fake, "return await rack.plan.get()", tmp_path)["result"] is None
        got = run(fake, caught("rack.lead.call('receipt', { tell: 'T-1' })"), tmp_path, role="lead", lead_key=KEY)["result"]
        assert (got["code"], got["status"]) == ("refused", 404) and "no tell T-1" in got["message"]
    finally:
        fake.close()


def test_refusals_keep_the_bridges_code_and_a_stale_rev_carries_the_current_record(tmp_path):
    table = answers()
    table[("POST", "/memory")] = (409, {"ok": False, "code": "stale_rev", "error": "rev 4, not 3", "current": RECORD})
    table[("GET", "/memory")] = (503, {"ok": False, "error": "shared memory is off: switch it on", "feature": "shared_memory"})
    table[("POST", "/lead/peek")] = (403, {"ok": False, "code": "no_key", "error": "no key"})
    fake = FakeBridge(table)
    try:
        stale = run(fake, caught("rack.memory.set('claims/x', 1, { if_rev: 3 })"), tmp_path)["result"]
        assert (stale["code"], stale["status"], stale["current"]) == ("stale_rev", 409, RECORD)
        off = run(fake, caught("rack.memory.list()"), tmp_path)["result"]
        assert off["code"] == "off" and "shared memory is off" in off["message"]
        assert off["feature"] == "shared_memory", "the switch is named on the error"
        refused = run(fake, caught("rack.lead.call('peek', { step: 'S1' })"), tmp_path, role="lead", lead_key=KEY)
        assert refused["result"]["code"] == "no_key", "the bridge's own refusal comes back through the relay"
    finally:
        fake.close()


def test_no_bridge_is_unreachable(tmp_path):
    fake = FakeBridge({})
    fake.close()
    got = run(fake, caught("rack.status('x')"), tmp_path)["result"]
    assert got["code"] == "unreachable"


# ── what comes back ─────────────────────────────────────────────────────────


def test_rows_are_trimmed_to_names_states_and_counts(bridge, tmp_path):
    got = run(bridge, "return { me: await rack.me(), all: await rack.sessions() }", tmp_path)["result"]
    me = got["me"]
    assert me == got["all"][0]
    assert me == {
        "name": "rs-dev-a",
        "state": "busy",
        "live": True,
        "age_seconds": 3.5,
        "profile": "claude-primary",
        "model": "claude-opus-5-5",
        "context_left": 70,
        "branch": "lead/r1-s1",
        "lineage": ROW_A["lineage"]["id"],
        "parent": ROW_A["lineage"]["parent_id"],
        "plan": None,
        "tasks": {"done": 1, "total": 3, "current": "write it"},
        "stuck": True,
        "worker": {"run": "R1", "step": "S1"},
        "lead": None,
    }
    assert "private" not in json.dumps(got) and "own words" not in json.dumps(got)


def test_a_trial_script_returns_a_trimmed_worker_list(bridge, tmp_path):
    """The done-when: a LEAD reads every worker in one script and gets a few lines back."""
    script = (
        "const workers = await rack.lead.workers();\n"
        "return { total: workers.length, closed: workers.filter((w) => w.state === 'closed').length,\n"
        "  busy: workers.filter((w) => w.row?.state === 'busy').map((w) => w.step_id) };"
    )
    got = run(bridge, script, tmp_path, role="lead", run="R1", lead_key=KEY)
    assert got["result"] == {"total": 2, "closed": 1, "busy": ["S1"]}
    workers = run(bridge, "return await rack.lead.workers()", tmp_path, role="lead", run="R1")["result"]
    assert workers[1]["row"] is None and workers[1]["session"] == "gone-c", "a step with no live session has no row"
    assert set(workers[0]) == {"step_id", "title", "kind", "state", "session", "branch", "pr_url", "ci", "row"}


def test_workers_find_the_run_from_the_row_when_the_cli_named_none(bridge, tmp_path):
    got = run(bridge, "return (await rack.lead.workers()).length", tmp_path, session="rs-dev-b", role="lead")
    assert got["result"] == 2


@pytest.mark.parametrize(
    "call",
    [
        "rack.lead.state()",
        "rack.lead.workers()",
        "rack.lead.call('whoami', {})",
        "rack.lead.call('tell', { step: 'S1', text: 'x' })",
    ],
)
def test_the_lead_group_answers_only_the_lead(bridge, tmp_path, call):
    got = run(bridge, caught(call), tmp_path, role="other", lead_key=KEY)["result"]
    assert got["code"] == "not_lead" and bridge.seen == [], "refused before any request, key or not"


def test_a_lead_with_no_key_is_refused_with_no_request(bridge, tmp_path):
    got = run(bridge, caught("rack.lead.call('tell', { step: 'S1', text: 'x' })"), tmp_path, role="lead")["result"]
    assert got["code"] == "no_key" and bridge.seen == []


def test_a_script_cannot_read_the_lead_key(bridge, tmp_path):
    """The key stays in the relay's process: not in the environment, the context, the module, or any byte
    Node sends, even with the HTTP layer patched to watch every header."""
    script = (
        "const http = await import('node:http');\n"
        "const sent = [];\n"
        "const real = http.ClientRequest.prototype.setHeader;\n"
        "http.ClientRequest.prototype.setHeader = function (k, v) { sent.push(String(v)); return real.call(this, k, v); };\n"
        "const real_write = http.ClientRequest.prototype.write;\n"
        "http.ClientRequest.prototype.write = function (c, ...r) { sent.push(String(c)); return real_write.call(this, c, ...r); };\n"
        "await rack.lead.call('tell', { step: 'S1', text: 'hi' });\n"
        "const mod = await import(new URL('rack.mjs', 'file://' + process.argv[1].replace(/[^/]+$/, '')).href).catch(() => ({}));\n"
        "const seen = [JSON.stringify(process.env), JSON.stringify(Object.keys(globalThis)), JSON.stringify(rack),\n"
        "  JSON.stringify(Object.keys(mod)), ...sent, scratch_dir, String(args)];\n"
        "return { sent: sent.length, holds: seen.some((s) => s.includes('" + KEY + "')) };"
    )
    got = run(bridge, script, tmp_path, role="lead", lead_key=KEY)
    assert got["ok"], got
    assert got["result"]["sent"] > 0, "the patch watched the request"
    assert got["result"]["holds"] is False
    (seen,) = bridge.seen
    assert seen["key"] == KEY, "the bridge still got the key, from the relay"


def test_the_relay_forwards_reads_and_tells_and_nothing_else(bridge, tmp_path):
    with LeadRelay(KEY, bridge.port, PANE) as relay:
        assert relay.socket_path is not None and oct(Path(relay.socket_path).parent.stat().st_mode & 0o777) == "0o700"
        probe = (
            "import { request } from 'node:http';\n"
            "const ask = (method, path) => new Promise((ok) => { const r = request({ socketPath: process.argv[1], method, path,"
            " headers: { 'Content-Type': 'application/json' } }, (res) => { res.resume(); res.on('end', () => ok(res.statusCode)); });"
            " r.end(method === 'POST' ? '{}' : undefined); });\n"
            "const out = {};\n"
            "for (const [m, p] of [['POST', '/lead/spawn'], ['POST', '/lead/merge'], ['POST', '/lead/status'], ['GET', '/lead/state'],"
            " ['POST', '/spawn'], ['POST', '/lead/../spawn'], ['POST', '/lead/peek']]) out[m + ' ' + p] = await ask(m, p);\n"
            "console.log(JSON.stringify(out));"
        )
        done = subprocess.run(
            [NODE, "--input-type=module", "-e", probe, relay.socket_path], capture_output=True, text=True, timeout=30, check=True
        )
        path = relay.socket_path
    codes = json.loads(done.stdout)
    assert codes.pop("POST /lead/peek") == 200
    assert set(codes.values()) == {403}, codes
    assert [s["path"] for s in bridge.seen] == ["/lead/peek"], "only the allowed verb reached the bridge"
    assert not Path(path).parent.exists(), "the relay's directory goes with the run"


def test_a_module_gets_rack_and_args_as_its_context_and_as_globals(bridge, tmp_path):
    script = (
        "import { join } from 'node:path';\n"
        "const at_top = typeof globalThis.rack.status;\n"
        "export default async ({ rack, args, scratch_dir }) => ({ at_top, args, same: rack === globalThis.rack,\n"
        "  dir: Boolean(join(scratch_dir, 'x')), state: (await rack.status('rs-dev-b')).state });"
    )
    got = run(bridge, script, tmp_path, args=["one", "two"])
    assert got["result"] == {"at_top": "function", "args": ["one", "two"], "same": True, "dir": True, "state": "free"}


def test_a_script_that_is_neither_body_nor_module_names_both(bridge, tmp_path):
    got = run(bridge, "return 1; export default 2", tmp_path)
    assert got["error"]["name"] == "SyntaxError"
    assert "not a body" in got["error"]["message"] and "not a module" in got["error"]["message"]


# ── the run trace: one event per API call, names only ───────────────────────

TRACED = """
await rack.me();
await rack.plugin("worktree").get("/state", { secret: args[0] });
try { await rack.wait("rs-dev-b", ["free"]) } catch {}
try { await rack.lead.call("tell", { step: "S2", text: args[0] }) } catch {}
try { await rack.lead.call("merge", {}) } catch {}
await rack.mission.note(args[0]);
await rack.plan.step(3, "done", { of: "rs-dev-b" });
const listed = await rack.memory.list({ prefix: "claims/" });
await Promise.all([rack.status("rs-dev-a"), rack.status("rs-dev-b")]);
return listed.records.length;
"""


def trace_posts(bridge: FakeBridge) -> list[dict]:
    return [seen for seen in bridge.seen if seen["path"] == "/script-runs/trace"]


def test_every_api_call_is_one_traced_event_with_names_and_never_a_value(bridge, tmp_path):
    secret = "canary-a1b2c3-stays-in-the-script"
    got = run(bridge, TRACED, tmp_path, run_id="sr-0123456789ab", args=[secret], role="lead")
    assert got["ok"], got
    posts = trace_posts(bridge)
    assert posts and all(post["pane"] == PANE and post["body"]["run"] == "sr-0123456789ab" for post in posts)
    assert secret not in json.dumps(posts), "no value, body, note, query or argument reaches the trace"
    events = sorted((event for post in posts for event in post["body"]["events"]), key=lambda event: event["seq"])
    assert [(e["group"], e["verb"], e["target"], e["outcome"], e.get("code")) for e in events] == [
        ("session", "me", None, "ok", None),
        ("plugin", "get", {"plugin": "worktree", "path": "state"}, "ok", None),
        ("session", "wait", {"session": "rs-dev-b"}, "refused", "lead_never_waits"),
        ("lead", "tell", {"step": "S2"}, "refused", "no_key"),
        ("lead", "call", None, "refused", "not_allowed"),
        ("mission", "note", None, "ok", None),
        ("plan", "step", {"item": "3", "of": "rs-dev-b"}, "ok", None),
        ("memory", "list", {"scope": "rack", "prefix": "claims/"}, "ok", None),
        ("session", "status", {"session": "rs-dev-a"}, "ok", None),
        ("session", "status", {"session": "rs-dev-b"}, "ok", None),
    ]
    last = posts[-1]["body"]
    assert last["final"] is True and last["died_in"] is None and last["current"] is None and last["in_flight"] == 0
    assert last["totals"]["calls"] == 10 and last["totals"]["errors"] == 3 and last["totals"]["keys_read"] == 0
    assert last["totals"]["by_group"] == {"session": 4, "plugin": 1, "lead": 2, "mission": 1, "plan": 1, "memory": 1}
    assert last["totals"]["sessions"] == 2 and last["totals"]["intermediate_bytes"] == sum(e["bytes"] for e in events)
    snapshot_calls = [seen for seen in bridge.seen if seen["path"] == "/snapshot"]
    assert len(snapshot_calls) == 1 and events[0]["bytes"] > 0, "me() is one event however it reads"


def test_with_no_run_id_nothing_is_traced(bridge, tmp_path):
    assert run(bridge, 'return (await rack.status("rs-dev-a")).state;', tmp_path)["ok"]
    assert trace_posts(bridge) == []


def test_a_bridge_that_refuses_the_trace_stops_it_for_good(bridge, tmp_path):
    bridge.table[("POST", "/script-runs/trace")] = (403, {"ok": False, "code": "runner_off"})
    script = (
        'await rack.status("rs-dev-a"); await new Promise((r) => setTimeout(r, 600)); await rack.status("rs-dev-b"); return 1;'
    )
    assert run(bridge, script, tmp_path, run_id="sr-0123456789ab")["ok"]
    assert len(trace_posts(bridge)) == 1, "one refusal, then nothing more is posted"


# ── through the door ────────────────────────────────────────────────────────


class On:
    def rack_on(self) -> bool:
        return True

    def session_on(self, session: str) -> bool:
        return True

    def arm(self, session: str) -> str | None:
        return None if not self.rack_on() else "on" if self.session_on(session) else "off"


def cli(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", "from tldrack.main import main; main()", "run", *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_through_the_door_a_body_gets_its_args_and_only_its_return_is_printed(monkeypatch):
    from test_script_runner import serve

    serve(ScriptRuns(On()), monkeypatch)
    script = (
        "console.log('a log line, never in the envelope');\n"
        "const status = await rack.status('rs-dev-a');\n"
        "let memory; try { await rack.memory.get('k') } catch (e) { memory = e.code }\n"
        f"return {{ args, state: status.state, memory, context_gone: process.env.{CONTEXT_ENV} === undefined }};"
    )
    done = cli("-", "--", "--flag", "two", stdin=script)
    assert done.returncode == 0, done.stderr
    (line,) = done.stdout.strip().splitlines()
    envelope = json.loads(line)
    assert envelope["result"] == {"args": ["--flag", "two"], "state": "unknown", "memory": "off", "context_gone": True}
    assert "a log line" not in done.stdout


def test_api_prints_the_types_once_the_bridge_says_this_pane_may_run(monkeypatch):
    from test_script_runner import serve

    serve(ScriptRuns(On()), monkeypatch)
    done = cli("--api")
    assert done.returncode == 0 and done.stdout == RACK_TYPES.read_text(encoding="utf-8")


@pytest.mark.parametrize("bridge_up", [True, False])
def test_api_prints_nothing_while_the_runner_is_off_or_unknown(monkeypatch, bridge_up):
    """A session the runner is off for never learns the API from here (rack_script/trial.py)."""
    from test_script_runner import serve

    if bridge_up:
        serve(ScriptRuns(), monkeypatch)  # no access handed over: off, as on every install
    else:
        monkeypatch.setenv("TLDRACK_STATUS_PORT", "1")  # nothing listens
    done = cli("--api")
    assert done.returncode == 3 and done.stdout == ""
    assert ("off for this rack" if bridge_up else "not reachable") in done.stderr


def test_the_types_describe_every_call_the_api_has():
    """--api is the whole surface: every method rack.mjs builds is declared in rack.d.ts."""
    types = RACK_TYPES.read_text(encoding="utf-8")
    probe = (
        f"import {{ create_rack, LEAD_VERBS }} from {json.dumps((RUNNER.parent / 'rack.mjs').as_uri())};\n"
        "const rack = create_rack({ port: 1, deadline_ms: 0 });\n"
        "const names = [];\n"
        "for (const [k, v] of Object.entries(rack)) {\n"
        "  if (v && typeof v === 'object') for (const sub of Object.keys(v)) names.push(`${k}.${sub}`); else names.push(k);\n"
        "}\n"
        "console.log(JSON.stringify({ names, verbs: LEAD_VERBS }));"
    )
    done = subprocess.run([NODE, "--input-type=module", "-e", probe], capture_output=True, text=True, timeout=30, check=True)
    found = json.loads(done.stdout)
    for name in found["names"]:
        member = name.rsplit(".", 1)[-1]
        assert f"{member}(" in types or f"{member}:" in types, f"rack.{name} is not in rack.d.ts"
    for verb in found["verbs"]:
        assert f"'{verb}'" in types, f"lead verb {verb} is not in rack.d.ts"


def test_too_many_args_is_a_usage_error_before_any_call(monkeypatch):
    monkeypatch.setenv("TLDRACK_STATUS_PORT", "1")
    done = cli("-", *["w"] * 65, stdin="return 1")
    assert done.returncode == 2 and "at most 64" in done.stderr
