"""Answers require the per-launch secret (decision_secret.py), over real HTTP, and no agent door answers."""

import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest

from tldrack.decision_secret import DecisionSecret, answer_refusal, from_local_shell, secret_refusal
from tldrack.icons import SessionIconStore
from tldrack.lead.cli import lead as lead_cli
from tldrack.lead.service import LEAD_VERBS
from tldrack.main import ShutdownControl, StatusStore, build_status_handler, origin_allowed
from tldrack.models import SessionModelStore
from tldrack.rack_db import RackDb
from dev_page import DEV_PAGES, DEV_SETTINGS

SECRET = "s" * 43
BROWSER = {"Origin": "http://localhost:5173", "Sec-Fetch-Site": "cross-site"}


def test_only_a_direct_loopback_request_is_eligible_for_the_shell_exception():
    local = {"Host": "localhost"}
    assert from_local_shell(local, "127.0.0.1")
    assert from_local_shell(local, "::1")
    for peer in (None, "unknown", "192.0.2.1"):
        assert not from_local_shell(local, peer)
    for name in ("Forwarded", "Via", "X-Real-IP", "X-Forwarded-For", "x-forwarded-host", "host"):
        assert not from_local_shell({**local, name: ""}, "127.0.0.1")


@pytest.fixture
def server(tmp_path):
    handler = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        rack_db=RackDb(tmp_path / "rack.sqlite"),
        decision_secret=DecisionSecret(SECRET),
        settings=DEV_SETTINGS,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], handler.inbox
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, body=None, headers=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(
        method,
        path,
        body=json.dumps(body) if body is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    response = conn.getresponse()
    payload = json.loads(response.read())
    conn.close()
    return response.status, payload


def test_the_secret_goes_to_a_browser_fetch_only(server):
    port, _ = server
    assert call(port, "GET", "/decision-secret")[0] == 403, "curl: no Origin"
    assert call(port, "GET", "/decision-secret", headers={"Origin": "http://localhost:5173"})[0] == 403, (
        "an Origin without Sec-Fetch-Site is not a browser fetch"
    )
    assert call(port, "GET", "/decision-secret", headers={**BROWSER, "Origin": "https://evil.example"})[0] == 403
    status, body = call(port, "GET", "/decision-secret", headers=BROWSER)
    assert status == 200 and body["secret"] == SECRET


def test_the_page_served_under_the_tailnet_name_gets_the_secret_and_its_press_passes(server, monkeypatch):
    """`tailscale serve` in front of the bridge: the page's own GET carries no Origin, only what the browser says of it."""
    port, _ = server
    host = "mymac.tail1234.ts.net:8443"
    monkeypatch.setenv("VOIDCRAFT_BRIDGE_ALLOWED_HOSTS", "mymac.tail1234.ts.net")
    status, body = call(port, "GET", "/decision-secret", headers={"Host": host, "Sec-Fetch-Site": "same-origin"})
    assert status == 200 and body["secret"] == SECRET
    for site in ("cross-site", "same-site", "none", ""):
        assert call(port, "GET", "/decision-secret", headers={"Host": host, "Sec-Fetch-Site": site})[0] == 403, site
    evil = {"Host": "evil.example", "Sec-Fetch-Site": "same-origin"}
    assert call(port, "GET", "/decision-secret", headers=evil)[0] == 403, "a name nobody listed for this bridge"


def test_every_operator_verb_needs_the_secret_and_a_browser_origin(server):
    port, inbox = server
    key = inbox.ask(source="lead", title="Q", detail="", blocking=True)["key"]
    answer = {"key": key, "kind": "text", "answer": "yes"}
    assert call(port, "POST", "/inbox/answer", answer, BROWSER)[0] == 403, "no secret"
    assert call(port, "POST", "/inbox/answer", answer, {**BROWSER, "X-VC-Decision-Secret": "wrong"})[0] == 403
    assert call(port, "POST", "/inbox/answer", answer, {"X-VC-Decision-Secret": SECRET})[0] == 403, (
        "the secret alone, from a shell with no Origin, is refused"
    )
    assert inbox.get(key)["state"] == "open"
    status, body = call(port, "POST", "/inbox/answer", answer, {**BROWSER, "X-VC-Decision-Secret": SECRET})
    assert status == 200 and body["ok"] and body["decision"]["state"] == "answered"
    for verb, extra in (("defer", {"until": 2_000_000_000}), ("dismiss", {"reason": "x"})):
        other = inbox.ask(source="lead", title=f"Q {verb}", detail="", blocking=True)["key"]
        assert call(port, "POST", f"/inbox/{verb}", {"key": other, **extra}, BROWSER)[0] == 403
    status, listing = call(port, "GET", "/inbox")
    assert status == 200 and len(listing["decisions"]) == 2


def test_the_preflight_allows_the_secret_header_on_operator_verbs_only(server):
    port, _ = server

    def allowed(path):
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("OPTIONS", path, headers={"Origin": "http://localhost:5173"})
        response = conn.getresponse()
        response.read()
        conn.close()
        return response.status, response.getheader("Access-Control-Allow-Headers") or ""

    status, headers = allowed("/inbox/answer")
    assert status == 204 and "X-VC-Decision-Secret" in headers and "Content-Type" in headers
    assert "X-VC-Decision-Secret" in allowed("/plugin/laya/votes")[1], "a rack page on an allowed origin turns a voter on"
    for path in ("/plugin/devices/cloud/start", "/plugin/devices/cloud/stop"):
        assert "X-VC-Decision-Secret" in allowed(path)[1]
    for path in (
        "/spawn",
        "/plugin/laya/kev",
        "/plugin/laya/votes/x",
        "/plugin/devices/cloud/start/x",
        "/plugin/devices/cloud/status",
    ):
        assert "X-VC-Decision-Secret" not in allowed(path)[1], path


def test_no_agent_door_answers():
    assert not {"answer", "defer", "dismiss"} & set(LEAD_VERBS)
    assert not {"answer", "defer", "dismiss"} & set(lead_cli.commands)


def test_refusal_helpers_are_pure():
    secret = DecisionSecret(SECRET)

    def served(origin):
        return origin_allowed(origin, DEV_PAGES)

    assert secret_refusal(BROWSER, served) is None
    assert secret_refusal(BROWSER, origin_allowed) is not None, "a local page nobody listed gets no secret"
    assert answer_refusal({**BROWSER, "x-vc-decision-secret": SECRET}, secret, served) is None
    assert answer_refusal({"Origin": "null", "X-VC-Decision-Secret": SECRET}, secret, served) is not None
    assert DecisionSecret().value != DecisionSecret().value, "minted per launch"


def test_canvas_tasks_arrive_without_laya_and_only_the_browser_ticks(server, monkeypatch):
    from tldrack import main
    from tldrack.for_you import HINT

    port, _ = server
    monkeypatch.setattr(main.PaneSessionCache, "session_of", lambda self, pane: "one")
    monkeypatch.setattr(main, "list_tmux_sessions", dict)
    monkeypatch.setattr(main, "list_tmux_clients", dict)
    pane = {"X-VC-Pane": "%7"}
    prompt = {"session_id": "abc", "prompt": "fix it"}
    post = "/hook?event=UserPromptSubmit"
    assert call(port, "POST", post, prompt, pane)[1]["hookSpecificOutput"]["additionalContext"] == HINT
    assert call(port, "POST", post, prompt, pane)[1] == {"ok": True}
    call(port, "POST", "/hook?event=SessionStart", {"source": "compact"}, pane)
    assert HINT in call(port, "POST", post, prompt, pane)[1]["hookSpecificOutput"]["additionalContext"]

    tasks = "/inbox/tasks"
    stop = "/hook?event=Stop"
    reply = {"session_id": "abc", "last_assistant_message": "Ready\n### FOR YOU\n- [ ] Open the site"}
    assert call(port, "POST", stop, {**reply, "agent_id": "child"}, pane)[0] == 200
    assert call(port, "POST", stop, {}, pane)[0] == 200
    assert call(port, "GET", tasks)[1]["items"] == []
    assert call(port, "POST", stop, reply, pane)[0] == 200
    (item,) = call(port, "GET", tasks)[1]["items"]
    assert item["text"] == "Open the site" and item["context"] == "Ready"
    tick = {"id": item["id"], "done": True}
    assert call(port, "POST", tasks, tick, BROWSER)[0] == 403
    allowed = {**BROWSER, "X-VC-Decision-Secret": SECRET}
    for bad in (True, -1, "1", [], 2**63):
        assert call(port, "POST", tasks, {"id": bad}, allowed)[0] == 400
    assert call(port, "POST", tasks, {**tick, "done": "yes"}, allowed)[0] == 400
    assert call(port, "POST", tasks, tick, allowed) == (200, {"ok": True, "changed": True})
    assert call(port, "POST", tasks, tick, allowed)[1]["changed"] is False
    assert call(port, "GET", tasks)[1]["items"][0]["done"] is not None
    assert call(port, "POST", tasks, {**tick, "done": False}, allowed)[1]["changed"] is True
    assert call(port, "GET", tasks)[1]["items"][0]["done"] is None
    for bad in (None, [], [True], ["1"], [0], list(range(1, 1002))):
        assert call(port, "POST", tasks, {"ids": bad, "done": True}, allowed)[0] == 400
    assert call(port, "POST", tasks, {"ids": [item["id"]], "done": True}, BROWSER)[0] == 403
    assert call(port, "POST", tasks, {"ids": [item["id"]], "done": True}, allowed)[1]["changed"] is True
    assert call(port, "GET", tasks)[1]["items"][0]["done"] is not None
    assert call(port, "GET", "/inbox")[1]["decisions"] == []


def test_reveal_requires_an_operator_and_an_open_decision_mentioning_the_file(server, tmp_path, monkeypatch):
    from unittest.mock import Mock

    from tldrack import decision_files

    port, inbox = server
    target = tmp_path / "A report; final.md"
    target.touch()
    monkeypatch.setenv("HOME", str(tmp_path))
    path = f"~/{target.name}"
    key = inbox.ask(source="lead", title="Read this?", detail=f"See `{path}` and ./report.md", blocking=True)["key"]
    allowed = {**BROWSER, "X-VC-Decision-Secret": SECRET}
    command = Mock()
    monkeypatch.setattr(decision_files.subprocess, "run", command)

    def show(value, headers=allowed):
        return call(port, "POST", "/inbox/reveal", {"key": key, "path": value}, headers)

    assert show(path, BROWSER)[0] == 403
    assert show(path, {"X-VC-Decision-Secret": SECRET})[0] == 403
    for bad in (None, [], "", "~/other.md", "./report", "report.md", "bad\x00"):
        assert show(bad)[0] == 400
    monkeypatch.setattr(decision_files.sys, "platform", "linux")
    assert show(path)[0] == 501
    monkeypatch.setattr(decision_files.sys, "platform", "darwin")
    assert show("./report.md")[0] == 409
    command.assert_not_called()
    assert show(path) == (200, {"ok": True})
    command.assert_called_once_with(["/usr/bin/open", "-R", str(target.resolve())], check=True, capture_output=True, timeout=3)
    assert inbox.get(key)["state"] == "open"
    command.side_effect = OSError
    assert show(path)[0] == 503
    target.unlink()
    assert show(path)[0] == 422
    inbox.answer(key, "text", "done")
    assert show(path)[0] == 409


def test_reveal_uses_the_run_checkout_and_refuses_relative_escapes(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from lead_fakes import build, launch_and_start, repo_row
    from tldrack import decision_files
    from tldrack.inbox import InboxError

    service, fake, _ = build(tmp_path)
    repo = tmp_path / "checkout"
    repo.mkdir()
    fake.worktree.repos = [repo_row("project", str(repo), default=True)]
    _, run = launch_and_start(service, fake)
    (repo / "notes.md").touch()
    (repo / "escape").symlink_to(tmp_path)
    key = service.inbox.ask(
        source="lead",
        run_id=run,
        title="Read notes.md:4:3?",
        detail="escape/ and ../checkout/",
        blocking=False,
        assumption=str(repo),
        options=["./notes.md", "Later"],
    )["key"]
    command = Mock()
    monkeypatch.setattr(decision_files.sys, "platform", "darwin")
    monkeypatch.setattr(decision_files.subprocess, "run", command)
    for path in ("escape/", "../checkout/"):
        with pytest.raises(InboxError):
            decision_files.reveal(service.inbox, service, key, path)
    command.assert_not_called()
    for path in ("notes.md", "./notes.md", str(repo)):
        decision_files.reveal(service.inbox, service, key, path)
        assert command.call_args.args[0] == ["/usr/bin/open", "-R", str((repo / path).resolve())]
    stale = service.inbox.ask(source="lead", run_id="gone", title="Use notes.md?", detail="", blocking=True)
    with pytest.raises(InboxError, match="Run no longer available"):
        decision_files.reveal(service.inbox, service, stale["key"], "notes.md")
