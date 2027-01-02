"""POST /kill-session and POST /rename-session actually answer.

Both routes carried a `NameError` in their SUCCESS branch — an f-string
interpolating `origin`, a local that stopped existing when the Origin guard was
extracted into `_origin_allowed`. `/shutdown` re-bound it under a new name and
kept working; these two did not, so tmux did the work and the caller got a 500,
with `notifier.forget` / `notify_snapshot` / the 200 all skipped.

It survived 391 passing tests because every one of them targets a pure function.
Nothing in this suite had ever built the HTTP handler, so no test could reach a
handler body at all — which is the real gap, and the reason this file exists
rather than a narrower assertion about one name.
"""

import io
import json
import os
import subprocess
import time

import pytest

from tldrack.icons import SessionIconStore
from tldrack.main import (
    ShutdownControl,
    StatusStore,
    build_status_handler,
)
from tldrack.models import SessionModelStore
from tldrack.session_names import SessionNameStore
from dev_page import DEV_SECRET, DEV_SETTINGS


class Recorder:
    """Captures what the handler sent instead of writing to a socket."""

    def __init__(self):
        self.status = None
        self.body = None


@pytest.fixture
def handler(tmp_path):
    """A real handler instance with no socket behind it.

    `object.__new__` skips `BaseHTTPRequestHandler.__init__`, which would try to
    read and answer a request off a connection. Every attribute the routes under
    test touch is set by hand below; anything else missing surfaces as an
    AttributeError, which is the honest failure for "this route needs more than
    the harness gives it".
    """
    cls = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1234, "started_at": 0},
        control=ShutdownControl("status-only"),
        auto_names=SessionNameStore(tmp_path / "names.json"),
        settings=DEV_SETTINGS,
    )
    h = object.__new__(cls)
    h.headers = {}
    h.path = "/"
    rec = Recorder()

    def _send_json(status, body):
        rec.status, rec.body = status, body

    h._send_json = _send_json
    h.recorded = rec
    # The dev page the handler's settings list (dev_page.py), so the guard passes
    # and the tests exercise the success branch rather than the 403.
    h.headers = {"Origin": "http://127.0.0.1:5173"}
    return h


def _tmux_ok(monkeypatch, stdout="", stderr=""):
    """Make every tmux call report success."""
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 0, stdout, stderr),
    )


def test_kill_session_answers_200(handler, monkeypatch):
    _tmux_ok(monkeypatch)
    handler.path = "/kill-session?session=tldrack"

    handler._handle_kill_session()

    assert handler.recorded.status == 200, handler.recorded.body
    assert handler.recorded.body == {"ok": True, "killed": True}


def _with_body(handler, payload):
    """Give the handler a real request body — `_read_json_object` reads the socket."""
    raw = json.dumps(payload).encode()
    handler.headers = {**handler.headers, "Content-Length": str(len(raw))}
    handler.rfile = io.BytesIO(raw)
    return handler


def test_rename_session_answers_200(handler, monkeypatch):
    _tmux_ok(monkeypatch)
    handler.path = "/rename-session"
    _with_body(handler, {"session": "tldrack", "name": "renamed"})

    handler._handle_rename_session()

    assert handler.recorded.status == 200, handler.recorded.body
    assert handler.recorded.body["ok"] is True
    assert handler.recorded.body["session"] == "renamed"


def test_rename_into_a_machinery_name_is_refused_before_tmux(handler, monkeypatch):
    """`laya-limits` would file an agent under SERVICES, where the page offers no rename back (service_names.py)."""
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("tmux must not run"))
    _with_body(handler, {"session": "tldrack", "name": "laya-limits"})

    handler._handle_rename_session()

    assert handler.recorded.status == 400
    assert "'laya-'" in handler.recorded.body["error"]


def test_rename_out_of_a_machinery_name_stays_open(handler, monkeypatch):
    """The way back for a session that already carries one."""
    _tmux_ok(monkeypatch)
    _with_body(handler, {"session": "laya-limits", "name": "limits"})

    handler._handle_rename_session()

    assert handler.recorded.status == 200, handler.recorded.body
    assert handler.recorded.body["session"] == "limits"


def test_origin_is_logged_not_crashed(handler, monkeypatch, capsys):
    """The log line that carried the bug still reports the caller's origin."""
    _tmux_ok(monkeypatch)
    handler.path = "/kill-session?session=tldrack"

    handler._handle_kill_session()

    assert "127.0.0.1:5173" in capsys.readouterr().out


def test_requesting_origin_reports_none_when_absent(handler):
    """A native client sends no Origin; the accessor must return None, not raise."""
    handler.headers = {}
    assert handler._requesting_origin() is None


# ── POST /spawn and the launch profiles ────────────────────────────────────

from tldrack import main as main_module  # noqa: E402
from tldrack.permission_ledger import PermissionLedger  # noqa: E402
from tldrack.snapshot import PaneSessionCache  # noqa: E402
from tldrack.profiles import PROMPT_KINDS, Profile, ProfileRegistry  # noqa: E402


@pytest.fixture
def spawner(tmp_path):
    """A handler WITH a profile registry, plus the stores behind it."""
    (tmp_path / ".claude-a").mkdir()
    registry = ProfileRegistry(
        [
            Profile("claude-a", "A", "claude", str(tmp_path / ".claude-a"), True),
            Profile("codex", "CODEX", "codex", str(tmp_path / ".codex"), False, ("-m", "gpt-5-codex"), "gpt-5-codex"),
            Profile("shell", "SH", "shell", None, False),
        ],
        "claude-a",
        home=tmp_path,
        source="file",
        which=lambda name: None if name == "codex" else f"/usr/bin/{name}",
    )
    store = StatusStore()
    model_store = SessionModelStore(tmp_path / "models.json")
    cls = build_status_handler(
        store=store,
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=model_store,
        default_session="tldrack",
        bridge_info={"pid": 1234, "status_port": 7682, "started_at": 0},
        control=ShutdownControl("status-only"),
        start_dir=str(tmp_path),
        profiles=registry,
        permissions=PermissionLedger(None),
        pane_sessions=PaneSessionCache(read=lambda: {"%7": "vc-2"}),
        settings=DEV_SETTINGS,
        decision_secret=DEV_SECRET,
    )
    h = object.__new__(cls)
    rec = Recorder()

    def _send_json(status, body):
        rec.status, rec.body = status, body

    h._send_json = _send_json
    h.recorded = rec
    h.headers = {"Origin": "http://127.0.0.1:5173"}
    h.path = "/spawn"
    h.store, h.model_store, h.tmp = store, model_store, tmp_path
    return h


def _record_tmux(monkeypatch, live=(), returncode=0, stderr=""):
    calls = []
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: {name: {} for name in live})

    def fake_run(argv, **_kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, returncode, "", stderr)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


@pytest.mark.parametrize("name", ["laya-limits", "svc-notes"])
def test_spawn_refuses_a_machinery_name_before_tmux(spawner, monkeypatch, name):
    calls = _record_tmux(monkeypatch)
    _with_body(spawner, {"name": name, "profile": "claude-a"})

    spawner._handle_spawn()

    assert spawner.recorded.status == 400 and calls == []
    assert "services and jobs" in spawner.recorded.body["error"]


def test_spawn_answers_201_and_runs_the_profiles_stamped_argv(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    _with_body(spawner, {"name": "vc-2", "profile": "claude-a"})

    spawner._handle_spawn()

    assert spawner.recorded.status == 201, spawner.recorded.body
    assert spawner.recorded.body == {"ok": True, "session": "vc-2", "profile": "claude-a"}
    (argv,) = calls
    assert argv[:7] == ["tmux", "new-session", "-d", "-s", "vc-2", "-c", str(spawner.tmp)]
    assert argv[18:24] == [";", "set-option", "-t", "=vc-2:", "@vc_profile", "claude-a"]
    assert f"CLAUDE_CONFIG_DIR={spawner.tmp}/.claude-a" in argv[17]


def test_spawn_hands_a_prompt_to_the_cli_as_its_first_message(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    _with_body(spawner, {"name": "codex-0", "profile": "claude-a", "prompt": "Read /tmp/01.txt and follow it; it's your task."})

    spawner._handle_spawn()

    assert spawner.recorded.status == 201, spawner.recorded.body
    assert spawner.recorded.body["prompt"] is True
    (argv,) = calls
    inner = argv[17]
    assert """'Read /tmp/01.txt and follow it; it'"'"'s your task.'; echo;""" in inner


def test_spawn_takes_a_launch_model_and_refuses_a_pair_that_would_not_hold(spawner, monkeypatch):
    # profiles.py § LAUNCH MODELS owns the rules; this is the route handing them through.
    calls = _record_tmux(monkeypatch)
    _with_body(spawner, {"name": "vc-2", "profile": "claude-a", "model": "opus"})
    spawner._handle_spawn()
    assert spawner.recorded.status == 201, spawner.recorded.body
    assert spawner.recorded.body["model"] == "opus"
    (argv,) = calls
    assert " --model opus;" in argv[17] and argv[argv.index("@vc_model") + 1] == "opus"

    for body, why in (
        ({"model": "opus", "subagent_model": "fable"}, "is stronger"),
        ({"model": "gpt-5-codex"}, "unknown launch model"),
    ):
        _with_body(spawner, {"name": "vc-3", "profile": "claude-a", **body})
        spawner._handle_spawn()
        assert spawner.recorded.status == 400 and why in spawner.recorded.body["error"]
    assert len(calls) == 1, "a refused pair starts nothing"


def test_spawn_carries_explicit_parent_to_the_child_stamp(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    lineage = {
        "id": "00000000-0000-0000-0000-000000000002",
        "parent_id": "00000000-0000-0000-0000-000000000001",
        "parent_name": "parent",
    }
    parents = []
    monkeypatch.setattr(ProfileRegistry, "prepare_lineage", lambda self, parent: parents.append(parent) or lineage)
    _with_body(spawner, {"name": "child", "profile": "shell", "parent_session": "parent"})
    spawner._handle_spawn()
    assert spawner.recorded.status == 201
    assert parents == ["parent"]
    assert json.loads(calls[0][-1]) == lineage


def test_bad_parent_does_not_start_or_clear_a_session(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    spawner.store.set("child", "attention", "old")
    _with_body(spawner, {"name": "child", "profile": "shell", "parent_session": "bad;name"})
    spawner._handle_spawn()
    assert spawner.recorded.status == 400
    assert calls == []
    assert spawner.store.get("child")["state"] == "attention"


@pytest.mark.parametrize(
    "body",
    [
        {"name": "vc-2", "profile": "claude-a", "prompt": "--dangerously-skip-permissions"},
        {"name": "vc-2", "profile": "claude-a", "prompt": "line one\nline two"},
        {"name": "vc-2", "profile": "claude-a", "prompt": "x" * 1001},
        {"name": "vc-2", "profile": "claude-a", "prompt": "   "},
        {"name": "vc-2", "profile": "claude-a", "prompt": 7},
        {"name": "vc-2", "profile": "shell", "prompt": "hello"},
    ],
)
def test_spawn_refuses_a_bad_prompt_with_400(spawner, monkeypatch, body):
    calls = _record_tmux(monkeypatch)
    _with_body(spawner, body)
    spawner._handle_spawn()
    assert spawner.recorded.status == 400, spawner.recorded.body
    assert calls == []


def test_spawn_on_a_taken_name_is_409_and_runs_nothing(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch, live=["vc-2"])
    _with_body(spawner, {"name": "vc-2", "profile": "shell"})
    spawner._handle_spawn()
    assert spawner.recorded.status == 409
    assert calls == []


def test_spawn_losing_tmuxs_own_race_is_409_too(spawner, monkeypatch):
    _record_tmux(monkeypatch, returncode=1, stderr="duplicate session: vc-2")
    _with_body(spawner, {"name": "vc-2", "profile": "shell"})
    spawner._handle_spawn()
    assert spawner.recorded.status == 409


@pytest.mark.parametrize(
    "body",
    [
        {"name": "bad name", "profile": "shell"},
        {"name": "vc-2", "profile": "Nope!"},
        {"name": "vc-2", "profile": "unknown-profile"},
        {"name": "vc-2"},
    ],
)
def test_spawn_refuses_a_bad_body_with_400(spawner, monkeypatch, body):
    calls = _record_tmux(monkeypatch)
    _with_body(spawner, body)
    spawner._handle_spawn()
    assert spawner.recorded.status == 400
    assert calls == []


def test_spawn_without_the_cli_is_503(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    _with_body(spawner, {"name": "vc-2", "profile": "codex"})  # `which` finds no codex
    monkeypatch.setattr(main_module, "list_tmux_sessions", dict)
    import tldrack.profiles as profiles_module

    monkeypatch.setattr(profiles_module, "CLI_PROBE_DIRS", ())
    spawner._handle_spawn()
    assert spawner.recorded.status == 503
    assert calls == []


def test_spawn_from_a_foreign_origin_is_403(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    spawner.headers = {"Origin": "https://evil.example"}
    _with_body(spawner, {"name": "vc-2", "profile": "shell"})
    spawner._handle_spawn()
    assert spawner.recorded.status == 403
    assert calls == []


def test_a_reused_name_does_not_inherit_its_predecessor(spawner, monkeypatch):
    # `vc-3` last ran Opus; a fresh agent spawned under the freed name must not
    # open wearing that label (merge_snapshot's disk fallback) or that state.
    spawner.store.set("vc-3", "attention", "old question")
    spawner.model_store.set("vc-3", "claude-opus-4-8")
    _record_tmux(monkeypatch)
    _with_body(spawner, {"name": "vc-3", "profile": "shell"})

    spawner._handle_spawn()

    assert spawner.recorded.status == 201
    assert spawner.store.get("vc-3")["state"] == "unknown"
    assert "vc-3" not in spawner.model_store.get_all()


def test_spawn_starts_in_the_asked_permission_mode_or_refuses_before_tmux(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    _with_body(spawner, {"name": "vc-2", "profile": "claude-a", "permission_mode": "yolo"})
    spawner._handle_spawn()
    assert spawner.recorded.status == 400 and "unknown permission mode" in spawner.recorded.body["error"]
    _with_body(spawner, {"name": "vc-2", "profile": "shell", "permission_mode": "auto"})
    spawner._handle_spawn()
    assert spawner.recorded.status == 400 and "has no 'auto' mode" in spawner.recorded.body["error"]
    assert calls == []

    from tldrack.profiles import ProfileRegistry

    monkeypatch.setattr(ProfileRegistry, "permission_refusal", lambda *_args, **_kwargs: None)
    _with_body(spawner, {"name": "vc-2", "profile": "claude-a", "permission_mode": "auto"})
    spawner._handle_spawn()
    assert spawner.recorded.status == 201, spawner.recorded.body
    assert spawner.recorded.body["permission_mode"] == "auto"
    (argv,) = calls
    assert "--permission-mode auto" in " ".join(argv)


def test_a_bridge_without_profiles_answers_spawn_with_503(handler, monkeypatch):
    _record_tmux(monkeypatch)
    handler.path = "/spawn"
    _with_body(handler, {"name": "vc-2", "profile": "shell"})
    handler._handle_spawn()
    assert handler.recorded.status == 503


# ── AUTO: "profile": "auto" is the freest account, picked at click time ─────


def test_snapshot_carries_the_launch_pick_beside_the_profiles(spawner, monkeypatch):
    _record_tmux(monkeypatch)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    import tldrack.profiles as profiles_module

    monkeypatch.setattr(profiles_module, "CLI_PROBE_DIRS", ())  # this Mac's real codex
    pick = spawner.snapshot_payload()["launch_pick"]
    # codex's CLI is missing and a shell is never a candidate.
    assert pick["id"] == "claude-a"
    assert [row["id"] for row in pick["ranking"]] == ["claude-a"]


def test_spawn_auto_launches_the_picked_profile_and_stamps_the_real_id(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    _with_body(spawner, {"name": "vc-2", "profile": "auto"})

    spawner._handle_spawn()

    assert spawner.recorded.status == 201, spawner.recorded.body
    assert spawner.recorded.body == {"ok": True, "session": "vc-2", "profile": "claude-a", "auto": True}
    (argv,) = calls
    assert argv[18:24] == [";", "set-option", "-t", "=vc-2:", "@vc_profile", "claude-a"]


def _auto_listings(h, monkeypatch, live, *, after_pick=lambda: None):
    """POST /spawn on AUTO as `vc-2`, with `live()` as tmux's answer: how often tmux was listed. `after_pick` runs between
    the pick and the name check."""
    calls, listings = _record_tmux(monkeypatch), []
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    monkeypatch.setattr(
        main_module,
        "list_tmux_sessions",
        lambda: listings.append(1) or {name: {"title": "t", "attached": False} for name in live()},
    )
    pick = ProfileRegistry.pick_launch

    def picked(self, *asked, **kinds):
        found = pick(self, *asked, **kinds)
        after_pick()
        return found

    monkeypatch.setattr(ProfileRegistry, "pick_launch", picked)
    _with_body(h, {"name": "vc-2", "profile": "auto"})._handle_spawn()
    return len(listings), [argv for argv in calls if argv[:2] == ["tmux", "new-session"]]


def test_spawn_auto_lists_tmux_once_for_the_pick_and_the_name_check(spawner, monkeypatch):
    spawner.store.set("vc-2", "attention", "old question")
    listings, spawned = _auto_listings(spawner, monkeypatch, lambda: ["vc-1"])
    assert spawner.recorded.status == 201 and listings == 1 and len(spawned) == 1
    assert spawner.store.get("vc-2")["state"] == "unknown"  # the earlier occupant is still forgotten


def test_spawn_auto_on_a_taken_name_is_409_and_forgets_nothing(spawner, monkeypatch):
    spawner.store.set("vc-2", "attention", "a live question")
    listings, spawned = _auto_listings(spawner, monkeypatch, lambda: ["vc-2"])
    assert spawner.recorded.status == 409 and listings == 1 and spawned == []
    assert spawner.store.get("vc-2")["state"] == "attention"


def test_spawn_auto_lists_again_when_the_picks_listing_got_old(spawner, monkeypatch):
    live = ["vc-1"]
    monkeypatch.setattr(main_module, "PICK_LISTING_SECONDS", -1)
    listings, spawned = _auto_listings(spawner, monkeypatch, lambda: live, after_pick=lambda: live.append("vc-2"))
    assert spawner.recorded.status == 409 and listings == 2 and spawned == []


def test_a_picks_listing_never_answers_a_later_request_on_its_thread(spawner, monkeypatch):
    _auto_listings(spawner, monkeypatch, lambda: ["vc-1"])
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: {"vc-2": {}})
    # A pick that read nothing, and a named account: each lists tmux itself, and finds the name taken.
    monkeypatch.setattr(ProfileRegistry, "pick_launch", lambda self, *_asked, **_kinds: "claude-a")
    for profile in ("auto", "claude-a"):
        _with_body(spawner, {"name": "vc-2", "profile": profile})._handle_spawn()
        assert spawner.recorded.status == 409, profile


def test_spawn_auto_with_a_first_prompt_picks_among_the_clis_that_take_one(spawner, monkeypatch):
    _record_tmux(monkeypatch)
    asked = []
    monkeypatch.setattr(ProfileRegistry, "pick_launch", lambda self, *_models, **kinds: asked.append(kinds) or "claude-a")
    _with_body(spawner, {"name": "vc-2", "profile": "auto", "prompt": "hello"})._handle_spawn()
    _with_body(spawner, {"name": "vc-3", "profile": "auto"})._handle_spawn()
    assert asked == [{"kinds": PROMPT_KINDS}, {}]


def test_spawn_auto_with_nothing_launchable_is_503_and_runs_nothing(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    monkeypatch.setattr(ProfileRegistry, "pick_launch", lambda self, *_asked: None)
    _with_body(spawner, {"name": "vc-2", "profile": "auto"})
    spawner._handle_spawn()
    assert spawner.recorded.status == 503
    assert calls == []


# ── POST /hook: Codex events, the profile hint ─────────────────────────────


def _hook(h, event, payload, session="vc-2"):
    raw = json.dumps(payload).encode()
    h.path = f"/hook?session={session}&event={event}"
    h.headers = {**h.headers, "Content-Length": str(len(raw))}
    h.rfile = io.BytesIO(raw)
    h._handle_hook()
    return h.recorded.status


def _http_hook(h, event, payload, pane):
    raw = json.dumps(payload).encode()
    h.path = f"/hook?event={event}"
    h.headers = {**h.headers, "Content-Length": str(len(raw)), "X-VC-Pane": pane}
    h.rfile = io.BytesIO(raw)
    h._handle_hook()
    return h.recorded


def test_an_http_relay_names_its_pane_and_lands_on_that_session(spawner):
    assert _http_hook(spawner, "UserPromptSubmit", {"prompt": "go"}, "%7").status == 200
    assert spawner.store.get("vc-2")["state"] == "busy"


@pytest.mark.parametrize("pane", ["", "%99", "not-a-pane"])
def test_an_http_relay_outside_tmux_is_ignored_not_filed_under_the_default(spawner, pane):
    recorded = _http_hook(spawner, "UserPromptSubmit", {"prompt": "go"}, pane)
    assert (recorded.status, recorded.body.get("ignored")) == (200, "no tmux session")
    assert spawner.store.get("tldrack")["state"] == "unknown"
    assert spawner.rfile.read() == b""  # the body was drained


def test_the_installed_claude_hooks_are_http_and_codexs_stay_command():
    claude = main_module.build_hooks_settings(7682)["hooks"]["Stop"][0]["hooks"][0]
    assert (claude["type"], claude["url"], claude["headers"]) == (
        "http",
        "http://127.0.0.1:7682/hook?event=Stop",
        {"X-VC-Pane": "$TMUX_PANE"},
    )
    assert claude["allowedEnvVars"] == ["TMUX_PANE"]
    codex = main_module.build_hooks_settings(7682, ("Stop",), kind="codex")["hooks"]["Stop"][0]["hooks"][0]
    assert codex["type"] == "command" and "curl" in codex["command"]


@pytest.mark.parametrize("kind", ["claude", "codex"])
def test_claudes_session_start_is_a_command_relay_and_the_rest_keep_their_form(kind):
    # Claude Code runs no http hook on SessionStart (profiles.py CLAUDE_COMMAND_EVENTS): an http entry
    # there was skipped at every start, so `fresh` never arrived. Codex has no http hooks at all.
    events = main_module.HOOK_EVENTS_BY_KIND[kind]
    hooks = main_module.build_hooks_settings(7682, events, kind=kind)["hooks"]
    assert list(hooks) == list(events)
    forms = {event: groups[0]["hooks"][0]["type"] for event, groups in hooks.items()}
    if kind == "claude":
        assert forms == {event: "command" if event == "SessionStart" else "http" for event in events}
        start = hooks["SessionStart"][0]["hooks"][0]
        assert start["command"] == main_module.hook_command(7682, "SessionStart")
        assert start["timeout"] == main_module.CLAUDE_COMMAND_RELAY_TIMEOUT
    else:
        assert set(forms.values()) == {"command"}
    assert (
        main_module.build_hooks_settings(7682)["hooks"]
        == main_module.build_hooks_settings(7682, main_module.HOOK_EVENTS_BY_KIND["claude"])["hooks"]
    )  # --print-hooks prints what an install writes


def test_a_pinned_session_relay_names_its_session_and_needs_no_tmux():
    # scripts/drift.py's sealed turn: no pane, so the relay names the session itself.
    start = main_module.claude_relay_entry(7791, "SessionStart", session="drift-claude")
    assert "$TMUX" not in start["command"] and "tmux" not in start["command"]
    assert "'http://127.0.0.1:7791/hook?session=drift-claude&event=SessionStart'" in start["command"]
    stop = main_module.claude_relay_entry(7791, "Stop", session="drift-claude")
    assert stop["url"] == "http://127.0.0.1:7791/hook?event=Stop&session=drift-claude"
    assert main_module.claude_relay_entry(7791, "Stop") == main_module.hook_http_entry(7791, "Stop")
    # It still always exits 0 and prints nothing, with nothing listening (port 1 refuses).
    refused = main_module.claude_relay_entry(1, "SessionStart", session="drift-claude")
    ran = subprocess.run(
        ["sh", "-c", refused["command"]], input="{}", capture_output=True, text=True, timeout=10, env={"PATH": os.environ["PATH"]}
    )
    assert (ran.returncode, ran.stdout, ran.stderr) == (0, "", "")


def test_permission_requests_land_in_the_ledger_and_its_routes(spawner):
    transcript = str(spawner.tmp / ".codex" / "sessions" / "rollout.jsonl")
    _hook(
        spawner,
        "PermissionRequest",
        {"tool_name": "shell", "tool_input": {"command": "git push"}, "transcript_path": transcript, "model": "gpt-5-codex"},
    )
    _hook(spawner, "PostToolUse", {"tool_name": "shell", "transcript_path": transcript})
    spawner.path = "/permission/ledger"
    spawner._handle_permission_ledger()
    [row] = spawner.recorded.body["rows"]
    assert (row["session"], row["kind"], row["profile"], row["outcome"], row["pattern"]) == (
        "vc-2",
        "codex",
        "codex",
        "approved",
        "shell",
    )
    spawner.path = "/permission/stats?since=0"
    spawner._handle_permission_stats()
    assert (spawner.recorded.body["requests"], spawner.recorded.body["approve_rate"]) == (1, 1.0)


def test_a_codex_permission_request_is_attention_and_names_its_model(spawner):
    status = _hook(
        spawner,
        "PermissionRequest",
        {
            "model": "gpt-5-codex",
            "transcript_path": str(spawner.tmp / ".codex" / "sessions" / "rollout.jsonl"),
        },
    )
    assert status == 200
    row = spawner.store.get("vc-2")
    assert row["state"] == "attention"
    assert row["model"] == "gpt-5-codex"
    assert row["profile"] == "codex"  # its transcript sits under the codex profile's CODEX_HOME


def test_post_tool_use_flips_codex_back_to_busy(spawner):
    _hook(spawner, "PermissionRequest", {})
    _hook(spawner, "PostToolUse", {})
    assert spawner.store.get("vc-2")["state"] == "busy"


@pytest.mark.parametrize(
    "kind, before, source, after",
    [
        ("codex", "UserPromptSubmit", "compact", "busy"),
        ("codex", "PermissionRequest", "compact", "attention"),
        ("codex", "Stop", "compact", "free"),
        ("codex", "UserPromptSubmit", "startup", "free"),
        ("codex", "UserPromptSubmit", "resume", "free"),
        ("codex", "UserPromptSubmit", None, "free"),
        ("claude-a", "UserPromptSubmit", "compact", "free"),
    ],
)
def test_a_codex_that_compacts_in_its_turn_stays_in_it(spawner, kind, before, source, after):
    path = spawner.tmp / (".codex/sessions/rollout.jsonl" if kind == "codex" else ".claude-a/projects/p/s.jsonl")
    payload = {"transcript_path": str(path), "session_id": "one"}
    _hook(spawner, before, payload)
    _hook(spawner, "SessionStart", payload | ({"source": source} if source else {}))
    assert spawner.store.get("vc-2")["state"] == after
    _hook(spawner, "Stop", payload)
    assert spawner.store.get("vc-2")["state"] == "free", "the turn's own end still frees it"


@pytest.mark.parametrize("profile", ["codex", "claude-a", "unknown"])
def test_worktree_cwd_survives_codex_turn_hooks_but_claude_can_change_directory(spawner, profile, monkeypatch):
    root = spawner.tmp / {"codex": ".codex", "claude-a": ".claude-a", "unknown": ".other"}[profile]
    path = root / ("sessions/rollout.jsonl" if profile == "codex" else "projects/p/s.jsonl")
    home = str(spawner.tmp / "main")
    tree = str(spawner.tmp / "worktree")
    payload = {"transcript_path": str(path), "cwd": home}
    monkeypatch.setattr(
        main_module,
        "list_tmux_sessions",
        lambda: {
            "vc-2": {"title": None, "attached": False, "cwd": home, "profile": profile},
        },
    )
    _hook(spawner, "SessionStart", payload)
    # Codex local-tool hooks name the execution cwd; turn hooks name the launch cwd.
    _hook(spawner, "PreToolUse", {**payload, "cwd": tree, "tool_name": "Bash"})
    _hook(spawner, "PostToolUse", {**payload, "cwd": tree, "tool_name": "Bash"})
    for event in ("Stop", "UserPromptSubmit", "Interrupt"):
        _hook(spawner, event, payload)
        assert spawner.store.get("vc-2")["cwd"] == (tree if profile == "codex" else home)
        row = next(row for row in spawner.snapshot_payload()["sessions"] if row["session"] == "vc-2")
        assert row["cwd"] == (tree if profile == "codex" else home)
    # An actual command back in main is authoritative for both agents.
    _hook(spawner, "PreToolUse", {**payload, "tool_name": "Bash"})
    assert spawner.store.get("vc-2")["cwd"] == home
    _hook(spawner, "SessionEnd", payload)
    assert spawner.store.get("vc-2")["cwd"] is None


def test_codex_turn_cwd_initializes_missing_state_and_session_start_resets_it(spawner):
    payload = {"transcript_path": str(spawner.tmp / ".codex/sessions/rollout.jsonl"), "cwd": str(spawner.tmp / "main")}
    _hook(spawner, "UserPromptSubmit", payload)
    assert spawner.store.get("vc-2")["cwd"] == payload["cwd"]
    _hook(spawner, "PreToolUse", {**payload, "cwd": str(spawner.tmp / "worktree"), "tool_name": "Bash"})
    _hook(spawner, "SessionStart", payload)
    assert spawner.store.get("vc-2")["cwd"] == payload["cwd"]


@pytest.mark.parametrize(
    "reviewer,tool,turn,state",
    [
        ("auto_review", "Bash", "current", "busy"),
        ("auto_review", "apply_patch", "current", "busy"),
        ("user", "Bash", "current", "attention"),
        (None, "Bash", "current", "attention"),
        ("auto_review", "Bash", "previous", "attention"),
        ("auto_review", "mcp__app__write", "current", "attention"),
    ],
)
def test_codex_automatic_review_does_not_raise_a_human_question(spawner, reviewer, tool, turn, state):
    session_id = "dddddddd-0000-4000-8000-000000000004"
    transcript = spawner.tmp / ".codex" / "sessions" / f"rollout-date-{session_id}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        json.dumps(
            {
                "type": "turn_context",
                "payload": {
                    "turn_id": turn,
                    "approvals_reviewer": reviewer,
                },
            }
        )
        + "\n"
    )
    assert (
        _hook(
            spawner,
            "PermissionRequest",
            {
                "session_id": session_id,
                "turn_id": "current",
                "tool_name": tool,
                "transcript_path": str(transcript),
                "model": "gpt-5-codex",
            },
        )
        == 200
    )
    assert spawner.store.get("vc-2")["state"] == state
    # Classification only: the request remains pending, never auto-approved here.
    spawner.path = "/permission/ledger"
    spawner._handle_permission_ledger()
    [row] = spawner.recorded.body["rows"]
    assert row.get("outcome") is None


def test_task_progress_rides_the_hook_and_outlives_the_turn(spawner):
    _hook(spawner, "PreToolUse", {"tool_name": "TaskCreate", "tool_input": {"subject": "Plan"}})
    _hook(spawner, "PreToolUse", {"tool_name": "TaskCreate", "tool_input": {"subject": "Build"}})
    _hook(spawner, "PreToolUse", {"tool_name": "TaskUpdate", "tool_input": {"taskId": "1", "status": "completed"}})
    _hook(spawner, "Stop", {})
    assert spawner.store.get("vc-2")["tasks"] == {"done": 1, "total": 2, "current": "Build"}
    _hook(spawner, "SessionEnd", {})
    assert spawner.store.get("vc-2")["tasks"] is None


SUBAGENT = {"agent_id": "a7f3", "agent_type": "general-purpose"}


def test_a_subagents_tool_call_cannot_answer_the_main_threads_question(spawner):
    # The 2026-10-15 timeline (main.py § Subagent hooks), through the real route.
    _hook(spawner, "PreToolUse", {"tool_name": "AskUserQuestion", "tool_input": {}})
    _hook(spawner, "Notification", {"message": "Claude needs your input"})
    for _ in range(3):
        assert (
            _hook(spawner, "PreToolUse", {**SUBAGENT, "tool_name": "WebFetch", "tool_input": {"url": "https://example.com"}})
            == 200
        )
    row = spawner.store.get("vc-2")
    assert row["state"] == "attention"
    assert row["activity"]["tool"] == "AskUserQuestion"  # still says what it asked with
    # The answer arrives as the MAIN thread's next tool call.
    _hook(spawner, "PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "ls"}})
    assert spawner.store.get("vc-2")["state"] == "busy"


def test_a_subagent_still_working_after_the_turn_is_background(spawner):
    _hook(spawner, "Stop", {})
    _hook(
        spawner,
        "PreToolUse",
        {**SUBAGENT, "tool_name": "Grep", "tool_input": {"pattern": "x"}, "cwd": str(spawner.tmp / "worktree")},
    )
    row = spawner.store.get("vc-2")
    assert row["state"] == "background"
    assert row["cwd"] is None  # a worktree subagent's checkout is not where the session is


def test_an_unknown_event_is_still_400(spawner):
    assert _hook(spawner, "PreCompact", {}) == 400


def test_a_claude_transcript_hints_its_account_and_session_end_clears_it(spawner):
    path = spawner.tmp / ".claude-a" / "projects" / "p" / "s.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("")
    _hook(spawner, "SessionStart", {"transcript_path": str(path)})
    assert spawner.store.get("vc-2")["profile"] == "claude-a"
    _hook(spawner, "SessionEnd", {"transcript_path": str(path)})
    assert spawner.store.get("vc-2")["profile"] is None


def test_print_hooks_is_unchanged_by_the_codex_table():
    # A Claude settings.json must not grow events Claude does not have.
    # (PermissionRequest IS Claude's too, since 2.0.45; these two are Codex-only.)
    hooks = main_module.build_hooks_settings(7682)["hooks"]
    assert list(hooks) == [*main_module.HOOK_STATES, *main_module.CLAUDE_MATCHED_HOOKS, "InstructionsLoaded"]
    assert "Interrupt" not in hooks
    # PostToolUse IS Claude's, but relayed for AskUserQuestion only (decisions.py): never every tool call.
    (group,) = hooks["PostToolUse"]
    assert group["matcher"] == "AskUserQuestion"
    assert all("matcher" not in g for event, groups in hooks.items() if event != "PostToolUse" for g in groups)


def test_permission_request_is_attention_and_task_events_are_busy():
    assert main_module.hook_state("PermissionRequest", {}) == "attention"
    assert main_module.hook_state("TaskCreated", {"task_id": "1"}) == "busy"
    assert main_module.hook_state("TaskCompleted", {"task_id": "1"}) == "busy"


# ── POST /profiles/install-hooks ───────────────────────────────────────────


def test_install_hooks_route_merges_into_the_profiles_settings(spawner):
    spawner.path = "/profiles/install-hooks"
    _with_body(spawner, {"profile": "claude-a"})
    spawner._handle_install_hooks()
    assert spawner.recorded.status == 200, spawner.recorded.body
    assert spawner.recorded.body["changed"] is True
    written = json.loads((spawner.tmp / ".claude-a" / "settings.json").read_text())
    assert set(main_module.HOOK_STATES) <= set(written["hooks"])
    assert written["env"]["CLAUDE_CODE_ENABLE_TODO_TOOLS"] == "1"

    _with_body(spawner, {"profile": "claude-a"})
    spawner._handle_install_hooks()
    assert spawner.recorded.body["changed"] is False


@pytest.mark.parametrize("body", [{"profile": "shell"}, {"profile": "nope"}, {"profile": 3}, {}])
def test_install_hooks_route_refuses_a_shell_or_unknown_profile(spawner, body):
    spawner.path = "/profiles/install-hooks"
    _with_body(spawner, body)
    spawner._handle_install_hooks()
    assert spawner.recorded.status == 400


def test_install_hooks_route_refuses_a_foreign_origin(spawner):
    spawner.path = "/profiles/install-hooks"
    spawner.headers = {"Origin": "https://evil.example"}
    _with_body(spawner, {"profile": "claude-a"})
    spawner._handle_install_hooks()
    assert not (spawner.tmp / ".claude-a" / "settings.json").exists()


# ── session records + POST /restore ────────────────────────────────────────

from tldrack.closed_sessions import ClosedSessionStore  # noqa: E402
from tldrack.session_records import SessionRecordStore  # noqa: E402
from tldrack.stars import SessionStarStore  # noqa: E402
from tldrack.pauses import SessionPauseStore  # noqa: E402
from tldrack.scheduled_prompts import ScheduledPromptStore  # noqa: E402

SID = "6f1c2a3b-0000-4000-8000-1234567890ab"


@pytest.fixture
def restorer(tmp_path):
    """A profiled handler WITH a session-record store (start_status_server's shape)."""
    (tmp_path / ".claude-a" / "projects" / "p").mkdir(parents=True)
    registry = ProfileRegistry(
        [
            Profile("claude-a", "A", "claude", str(tmp_path / ".claude-a"), True),
            Profile("shell", "SH", "shell", None, False),
        ],
        "claude-a",
        home=tmp_path,
        source="file",
        which=lambda name: f"/usr/bin/{name}",
    )
    records = SessionRecordStore(tmp_path / "records.json")
    closed = ClosedSessionStore(tmp_path / "closed.json")
    names = SessionNameStore(tmp_path / "names.json")
    stars = SessionStarStore(tmp_path / "stars.json")
    pauses = SessionPauseStore(tmp_path / "pauses.json")
    store = StatusStore()
    model_store = SessionModelStore(tmp_path / "models.json")
    cls = build_status_handler(
        store=store,
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=model_store,
        default_session="tldrack",
        bridge_info={"pid": 1234, "status_port": 7682, "started_at": 0},
        control=ShutdownControl("status-only"),
        start_dir=str(tmp_path),
        profiles=registry,
        records=records,
        closed=closed,
        auto_names=names,
        stars=stars,
        pauses=pauses,
        scheduled=ScheduledPromptStore(tmp_path / "scheduled.json"),
        settings=DEV_SETTINGS,
    )
    h = object.__new__(cls)
    rec = Recorder()

    def _send_json(status, body):
        rec.status, rec.body = status, body

    h._send_json = _send_json
    h.recorded = rec
    h.headers = {"Origin": "http://127.0.0.1:5173"}
    h.path = "/"
    h.records, h.closed, h.names, h.stars, h.pauses, h.tmp = records, closed, names, stars, pauses, tmp_path
    h.registry = registry
    h.store, h.model_store = store, model_store
    return h


def _record_live(h, monkeypatch, name, cwd):
    """One snapshot pass that sees `name` live in `cwd` — how a record is born."""
    monkeypatch.setattr(
        main_module, "list_tmux_sessions", lambda: {name: {"title": None, "attached": False, "cwd": cwd, "profile": "claude-a"}}
    )
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    h.snapshot_payload()


def test_spawn_auto_lists_again_when_a_name_moved_after_the_pick(restorer, monkeypatch):
    live = ["vc-1"]

    def renamed():
        with restorer.records.moving_names():
            live[:] = ["vc-2"]

    restorer.path = "/spawn"
    listings, spawned = _auto_listings(restorer, monkeypatch, lambda: live, after_pick=renamed)
    assert restorer.recorded.status == 409 and listings == 2 and spawned == []


def _another(h, body):
    """A second request to the same bridge, as another connection would make it: its handler, not yet run."""
    other = object.__new__(type(h))
    other.recorded = Recorder()

    def _send_json(status, answer):
        other.recorded.status, other.recorded.body = status, answer

    other._send_json = _send_json
    other.headers, other.path = {"Origin": h.headers["Origin"]}, "/spawn"
    return _with_body(other, body)


def _settle_in(h, name):
    """What the stores learn of a session that has just begun."""
    h.store.set(name, "busy", "the first prompt")
    h.stars.set(name, True)
    h.names.adopt(name, "first-title", named=True)
    h.model_store.set(name, "claude-opus-4-8")
    h.records.observe_live([{"session": name, "live": True, "cwd": str(h.tmp), "profile": "claude-a"}], lambda _p: "claude")


def _known(h, name):
    return (
        h.store.get(name)["state"],
        name in h.stars.get_all(),
        h.names.get_all().get(name),
        h.model_store.get_all().get(name) is not None,
        h.records.get(name) is not None,
    )


SETTLED = ("busy", True, "first-title", True, True)


@pytest.mark.parametrize("door", ["spawn", "plugin"])
def test_a_launch_that_took_the_name_after_the_pick_is_kept_whole(restorer, monkeypatch, door):
    live = ["vc-1"]

    def first():
        if door == "spawn":
            other = _another(restorer, {"name": "vc-2", "profile": "claude-a"})
            other._handle_spawn()
            assert other.recorded.status == 201
        else:  # a plugin runs tmux itself: the bridge sees only that it asked for the command
            restorer.registry.spawn_argv("claude-a", "vc-2", str(restorer.tmp))
        live.append("vc-2")
        _settle_in(restorer, "vc-2")

    _listings, spawned = _auto_listings(restorer, monkeypatch, lambda: live, after_pick=first)
    assert restorer.recorded.status == 409
    assert len(spawned) == (1 if door == "spawn" else 0), "only the first launch reached tmux"
    assert _known(restorer, "vc-2") == SETTLED


@pytest.mark.parametrize("profile", ["auto", "claude-a"])
def test_a_launch_of_a_name_that_is_starting_is_409_and_forgets_nothing(restorer, monkeypatch, profile):
    # tmux does not list the first session yet, so no listing could say that the name is taken.
    second = _another(restorer, {"name": "vc-2", "profile": profile})
    _record_tmux(monkeypatch)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    ran = []

    def tmux(argv, **_kwargs):
        ran.append(argv)
        if len(ran) == 1:
            _settle_in(restorer, "vc-2")
            second._handle_spawn()
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", tmux)
    _another(restorer, {"name": "vc-2", "profile": "claude-a"})._handle_spawn()
    assert second.recorded.status == 409 and len(ran) == 1
    assert _known(restorer, "vc-2") == SETTLED


def test_a_start_of_another_name_leaves_the_picks_listing_good(restorer, monkeypatch):
    def another():
        restorer.registry.spawn_argv("claude-a", "vc-9", str(restorer.tmp))

    listings, spawned = _auto_listings(restorer, monkeypatch, lambda: ["vc-1"], after_pick=another)
    assert restorer.recorded.status == 201 and listings == 1 and len(spawned) == 1


def test_a_hook_records_the_conversation_and_only_a_user_exit_clears_it(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    _hook(restorer, "UserPromptSubmit", {"session_id": SID})
    assert restorer.records.get("vc-2")["agent_session_id"] == SID
    _hook(restorer, "SessionEnd", {"session_id": SID, "reason": "other"})  # e.g. SIGHUP at reboot
    assert restorer.records.get("vc-2")["agent_session_id"] == SID
    _hook(restorer, "SessionEnd", {"session_id": SID, "reason": "prompt_input_exit"})
    assert restorer.records.get("vc-2")["agent_session_id"] is None


def _rebooted(restorer, monkeypatch, name="wt-nav", cwd=None):
    """A record for `name`, then a tmux server with nothing in it."""
    _record_live(restorer, monkeypatch, name, cwd or str(restorer.tmp))
    restorer.records.note_agent_session(name, SID)
    return _record_tmux(monkeypatch)  # live=() — the reboot


def test_snapshot_advertises_how_many_sessions_can_come_back(restorer, monkeypatch):
    _rebooted(restorer, monkeypatch)
    assert restorer.snapshot_payload()["restorable"] == 1


def test_a_restorable_row_carries_the_name_the_rack_showed(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    _hook(restorer, "UserPromptSubmit", {"session_id": SID, "prompt": "fix the nav sidebar"}, session="vc-2")
    _record_tmux(monkeypatch)  # the reboot
    restorer.path = "/restorable"
    restorer._handle_restorable()
    (row,) = restorer.recorded.body["sessions"]
    assert row["session"] == "vc-2" and row["label"] == "fix the nav sidebar"


def test_restorable_lists_rows_without_the_conversation_id(restorer, monkeypatch):
    _rebooted(restorer, monkeypatch)
    restorer.path = "/restorable"
    restorer._handle_restorable()
    assert restorer.recorded.status == 200
    (row,) = restorer.recorded.body["sessions"]
    assert row["session"] == "wt-nav" and row["ok"] is True
    assert SID not in json.dumps(restorer.recorded.body)


def test_restore_all_resumes_the_conversation_under_the_old_name(restorer, monkeypatch):
    calls = _rebooted(restorer, monkeypatch)
    (restorer.tmp / ".claude-a" / "projects" / "p" / f"{SID}.jsonl").write_text("")
    _with_body(restorer, {})
    restorer._handle_restore()
    assert restorer.recorded.status == 200, restorer.recorded.body
    assert restorer.recorded.body["results"] == [{"session": "wt-nav", "restored": True, "resumed": True}]
    (argv,) = calls
    assert argv[:7] == ["tmux", "new-session", "-d", "-s", "wt-nav", "-c", str(restorer.tmp)]
    assert f"--resume={SID}" in argv[17]


def test_restore_replays_saved_family_identity(restorer, monkeypatch):
    calls = _rebooted(restorer, monkeypatch)
    lineage = {
        "id": "00000000-0000-0000-0000-000000000002",
        "parent_id": "00000000-0000-0000-0000-000000000001",
        "parent_name": "parent",
    }
    restorer.records.observe_live([{"session": "wt-nav", "live": True, "lineage": lineage}], lambda _: "claude")
    _with_body(restorer, {})
    restorer._handle_restore()
    assert restorer.recorded.body["results"][0]["restored"]
    assert json.loads(calls[0][-1]) == lineage


def test_restore_never_relocates_a_gone_cwd(restorer, monkeypatch):
    gone = restorer.tmp / "removed-worktree"
    gone.mkdir()
    calls = _rebooted(restorer, monkeypatch, cwd=str(gone))
    gone.rmdir()
    _with_body(restorer, {"sessions": ["wt-nav"]})
    restorer._handle_restore()
    (result,) = restorer.recorded.body["results"]
    assert result == {"session": "wt-nav", "restored": False, "reason": f"cwd gone: {gone}"}
    assert calls == []


def test_restore_from_a_foreign_origin_is_403(restorer, monkeypatch):
    calls = _rebooted(restorer, monkeypatch)
    restorer.headers = {"Origin": "https://evil.example"}
    _with_body(restorer, {})
    restorer._handle_restore()
    assert restorer.recorded.status == 403
    assert calls == []


def test_restore_refuses_a_live_name_and_a_bad_body(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "wt-nav", str(restorer.tmp))
    calls = _record_tmux(monkeypatch, live=["wt-nav"])
    _with_body(restorer, {"sessions": ["wt-nav"]})
    restorer._handle_restore()
    assert restorer.recorded.body["results"] == [{"session": "wt-nav", "restored": False, "reason": "already running"}]
    _with_body(restorer, {"sessions": ["bad name"]})
    restorer._handle_restore()
    assert restorer.recorded.status == 400
    assert calls == []


def test_restore_forget_drops_the_offer(restorer, monkeypatch):
    _rebooted(restorer, monkeypatch)
    _with_body(restorer, {"sessions": ["wt-nav", "never-recorded"]})
    restorer._handle_restore_forget()
    assert restorer.recorded.body == {"ok": True, "forgotten": ["wt-nav"]}
    assert "restorable" not in restorer.snapshot_payload()


def test_a_killed_session_is_not_offered_back(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    _tmux_ok(monkeypatch)
    restorer.path = "/kill-session?session=vc-2"
    restorer._handle_kill_session()
    assert restorer.records.get("vc-2") is None


# ── the undo list: GET /closed + POST /reopen ──────────────────────────────


def _killed(restorer, monkeypatch, name="vc-2", cwd=None):
    """A live `name` running conversation SID, labelled by its first prompt, then ✕."""
    _record_live(restorer, monkeypatch, name, cwd or str(restorer.tmp))
    _hook(restorer, "UserPromptSubmit", {"session_id": SID, "prompt": "fix the nav sidebar"}, session=name)
    (restorer.tmp / ".claude-a" / "projects" / "p" / f"{SID}.jsonl").write_text("")
    _tmux_ok(monkeypatch)
    restorer.path = f"/kill-session?session={name}"
    restorer._handle_kill_session()
    assert restorer.recorded.body == {"ok": True, "killed": True}


def _closed_rows(restorer):
    restorer.path = "/closed"
    restorer._handle_closed()
    assert restorer.recorded.status == 200, restorer.recorded.body
    return restorer.recorded.body["sessions"]


def _reopen(restorer, closed_id):
    _with_body(restorer, {"id": closed_id})
    restorer._handle_reopen()
    return restorer.recorded


def test_a_killed_session_lands_on_the_closed_list_with_its_label(restorer, monkeypatch):
    _killed(restorer, monkeypatch)
    _record_tmux(monkeypatch)
    (row,) = _closed_rows(restorer)
    assert row["session"] == "vc-2" and row["label"] == "fix the nav sidebar"
    assert row["how"] == "killed" and row["ok"] is True and row["resumable"] is True
    assert SID not in json.dumps(restorer.recorded.body)
    assert restorer.snapshot_payload()["closed"] == 1


@pytest.mark.parametrize("read", ["get_all", "named_labels"])
def test_a_topic_that_lands_during_a_close_never_files_the_prompt_as_a_name(restorer, monkeypatch, read):
    """The namer answers on its own thread. Whichever of the store's reads the close makes first, it lands after it."""
    names, lands = restorer.names, []
    real = getattr(names, read)

    def then_the_topic():
        said = real()
        if lands:
            names.adopt("vc-2", lands.pop(), named=True)
        return said

    monkeypatch.setattr(names, read, then_the_topic)
    note = names.note_prompt
    monkeypatch.setattr(names, "note_prompt", lambda *said: (note(*said), lands.append("nav-fix"))[0])
    _killed(restorer, monkeypatch)
    ((_id, entry),) = restorer.closed.entries()
    assert (entry["label"], entry.get("label_named", False)) != ("fix the nav sidebar", True)


def test_reopen_resumes_the_conversation_under_the_old_name(restorer, monkeypatch):
    _killed(restorer, monkeypatch)
    calls = _record_tmux(monkeypatch)
    (row,) = _closed_rows(restorer)
    recorded = _reopen(restorer, row["id"])
    assert recorded.status == 200, recorded.body
    assert recorded.body == {"ok": True, "session": "vc-2", "profile": "claude-a", "resumed": True}
    (argv,) = calls
    assert argv[:7] == ["tmux", "new-session", "-d", "-s", "vc-2", "-c", str(restorer.tmp)]
    assert f"--resume={SID}" in argv[17]
    # Taken, and the rack row gets its name back.
    assert restorer.closed.entries() == []
    assert restorer.names.get_all()["vc-2"] == "fix the nav sidebar"


def test_reopen_on_a_reused_generated_name_takes_the_next_free_one(restorer, monkeypatch):
    _killed(restorer, monkeypatch)
    calls = _record_tmux(monkeypatch, live=["vc-2"])
    (row,) = _closed_rows(restorer)
    recorded = _reopen(restorer, row["id"])
    assert recorded.body == {"ok": True, "session": "vc-1", "profile": "claude-a", "resumed": True}
    assert calls[0][4] == "vc-1"


def test_a_double_click_reopens_once(restorer, monkeypatch):
    _killed(restorer, monkeypatch)
    calls = _record_tmux(monkeypatch)
    (row,) = _closed_rows(restorer)
    assert _reopen(restorer, row["id"]).status == 200
    assert _reopen(restorer, row["id"]).status == 404
    assert len(calls) == 1


def test_a_session_closed_by_hand_is_on_the_list_too(restorer, monkeypatch):
    def tmux(*names):
        monkeypatch.setattr(
            main_module,
            "list_tmux_sessions",
            lambda: {name: {"title": None, "attached": False, "cwd": str(restorer.tmp), "profile": "claude-a"} for name in names},
        )

    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    tmux("vc-2", "vc-9", "deploy-dev")
    restorer.snapshot_payload()
    restorer.records.note_agent_session("vc-2", SID)
    tmux("vc-9")  # `tmux kill-session -t vc-2` in some other terminal; the deploy shell ended
    assert restorer.snapshot_payload()["closed"] == 1
    (row,) = _closed_rows(restorer)
    assert row["session"] == "vc-2" and row["how"] == "gone"  # the shell is not a close


def test_a_removed_worktree_is_left_off_the_list(restorer, monkeypatch):
    gone = restorer.tmp / "removed-worktree"
    gone.mkdir()
    _killed(restorer, monkeypatch, cwd=str(gone))
    gone.rmdir()
    _record_tmux(monkeypatch)
    assert _closed_rows(restorer) == []
    assert "closed" not in restorer.snapshot_payload()


# ── ended rows: kept, and bounded (main.py `ENDED_ROWS_MAX`) ──────────────


def _store_names(h):
    return {row["session"] for row in h.store.list()}


def _kill(h, monkeypatch, name, *, gone=False, live=()):
    """✕ on `name`; tmux lists `live` afterwards. `gone`: tmux no longer had it."""
    _record_tmux(monkeypatch, live=live, returncode=1 if gone else 0, stderr=f"can't find session: {name}" if gone else "")
    h.path = f"/kill-session?session={name}"
    h._handle_kill_session()
    assert h.recorded.status == 200, h.recorded.body


def _end_many(h, monkeypatch, count, *, live=()):
    """`count` hooked sessions, each killed: as many ends."""
    for n in range(count):
        name = f"vc-{n + 100}"
        _hook(h, "UserPromptSubmit", {"session_id": SID}, session=name)
        _kill(h, monkeypatch, name, live=live)


def test_a_killed_session_keeps_its_last_row(restorer, monkeypatch):
    _killed(restorer, monkeypatch)
    _record_tmux(monkeypatch)
    (row,) = (row for row in restorer.snapshot_payload()["sessions"] if row["session"] == "vc-2")
    assert row["live"] is False


def test_the_store_keeps_only_the_newest_ended_rows(restorer, monkeypatch):
    _hook(restorer, "UserPromptSubmit", {"session_id": SID}, session="keeper")  # never ended
    extra = 5
    total = main_module.ENDED_ROWS_MAX + extra
    for n in range(total):
        restorer.model_store.set(f"vc-{n + 100}", "claude-opus-5")
    _end_many(restorer, monkeypatch, total)
    newest = {f"vc-{n + 100}" for n in range(extra, total)}
    assert _store_names(restorer) == newest | {"keeper"}
    # What the store forgot for a name goes at the same moment: its model reading too.
    assert restorer.model_store.get_all().keys() == newest


def test_an_already_gone_kill_is_an_end_too(restorer, monkeypatch):
    _hook(restorer, "UserPromptSubmit", {"session_id": SID}, session="vc-2")
    _kill(restorer, monkeypatch, "vc-2", gone=True)
    assert restorer.recorded.body["killed"] is False and "vc-2" in _store_names(restorer)
    _end_many(restorer, monkeypatch, main_module.ENDED_ROWS_MAX)
    assert "vc-2" not in _store_names(restorer)


def _tmux_lists(h, monkeypatch, *names):
    monkeypatch.setattr(
        main_module,
        "list_tmux_sessions",
        lambda: {name: {"title": None, "attached": False, "cwd": str(h.tmp), "profile": "claude-a"} for name in names},
    )
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    h.snapshot_payload()


def _end_by_itself(h, monkeypatch, names, *, keep=("keeper",)):
    """Each of `names` appears in tmux, reports, and its shell exits while `keep` stays live."""
    for name in names:
        _tmux_lists(h, monkeypatch, *keep, name)
        _hook(h, "UserPromptSubmit", {"session_id": SID}, session=name)
        _tmux_lists(h, monkeypatch, *keep)


def test_sessions_that_ended_by_themselves_count_the_same_way(restorer, monkeypatch):
    _hook(restorer, "UserPromptSubmit", {"session_id": SID}, session="keeper")
    extra = 3
    names = [f"vc-{n + 100}" for n in range(main_module.ENDED_ROWS_MAX + extra)]
    _end_by_itself(restorer, monkeypatch, names)
    assert _store_names(restorer) == set(names[extra:]) | {"keeper"}


def test_a_reboot_is_not_an_end(restorer, monkeypatch):
    _tmux_lists(restorer, monkeypatch, "vc-3", "vc-9")
    _hook(restorer, "UserPromptSubmit", {"session_id": SID}, session="vc-3")
    _tmux_lists(restorer, monkeypatch)  # the tmux server died: nothing ended
    _end_many(restorer, monkeypatch, main_module.ENDED_ROWS_MAX)
    assert "vc-3" in _store_names(restorer)


def test_a_respawned_name_opens_clean_and_is_counted_once(restorer, monkeypatch):
    _hook(restorer, "PermissionRequest", {"session_id": SID, "tool_name": "Bash"}, session="vc-2")
    _kill(restorer, monkeypatch, "vc-2")
    _record_tmux(monkeypatch)
    _with_body(restorer, {"name": "vc-2", "profile": "claude-a"})
    restorer._handle_spawn()
    assert restorer.recorded.status == 201, restorer.recorded.body
    assert restorer.store.get("vc-2")["state"] == "unknown"  # nothing of its predecessor
    _hook(restorer, "UserPromptSubmit", {"session_id": SID}, session="vc-2")
    _kill(restorer, monkeypatch, "vc-2")  # its second end: one slot, not two
    _end_many(restorer, monkeypatch, main_module.ENDED_ROWS_MAX - 1)
    assert len(_store_names(restorer)) == main_module.ENDED_ROWS_MAX and "vc-2" in _store_names(restorer)
    _hook(restorer, "UserPromptSubmit", {"session_id": SID}, session="vc-999")
    _kill(restorer, monkeypatch, "vc-999")
    assert "vc-2" not in _store_names(restorer)  # it was the oldest end


def test_an_evicted_name_holding_a_live_session_again_keeps_its_row(restorer, monkeypatch):
    _hook(restorer, "UserPromptSubmit", {"session_id": SID}, session="vc-2")
    _kill(restorer, monkeypatch, "vc-2")
    # Re-created outside /spawn (a shell, an attach-or-create URL), and reporting again.
    _hook(restorer, "UserPromptSubmit", {"session_id": SID}, session="vc-2")
    _end_many(restorer, monkeypatch, main_module.ENDED_ROWS_MAX, live=("vc-2",))
    assert "vc-2" in _store_names(restorer)


@pytest.mark.parametrize("rounds", [1, 3])
def test_the_store_returns_to_live_plus_the_bound_however_many_churn(restorer, monkeypatch, rounds):
    live = ("keeper", "lead", "worker")
    for name in live:
        _hook(restorer, "UserPromptSubmit", {"session_id": SID}, session=name)
    killed = [f"vc-{n + 100}" for n in range(rounds * main_module.ENDED_ROWS_MAX)]
    for name in killed:
        _hook(restorer, "UserPromptSubmit", {"session_id": SID}, session=name)
        _kill(restorer, monkeypatch, name, live=live)
    _end_by_itself(restorer, monkeypatch, [f"wt-{n}" for n in range(rounds * 7)], keep=live)
    assert len(restorer.store.list()) == len(live) + main_module.ENDED_ROWS_MAX


# ── a rename racing the snapshot pass (session_records.py § A RENAME IS NEVER AN END) ──


def _live_listing(h, names):
    return {name: {"title": None, "attached": False, "cwd": str(h.tmp), "profile": "claude-a"} for name in names}


EARLIER_ENDS = 5
OTHER_SID = "6f1c2a3b-0000-4000-8000-1234567890ac"


def _starred_worker(h, monkeypatch, name="vc-2"):
    """A live, starred `name` running conversation SID, beside a `keeper`, with a pass that saw both,
    after EARLIER_ENDS ended sessions (so a slot taken by the rename would sit inside the bound)."""
    for n in range(EARLIER_ENDS):
        _hook(h, "UserPromptSubmit", {"session_id": SID}, session=f"wt-{n}")
        _kill(h, monkeypatch, f"wt-{n}", live=("keeper", name))
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: _live_listing(h, ["keeper", name]))
    h.snapshot_payload()
    _hook(h, "UserPromptSubmit", {"session_id": SID, "prompt": "fix the nav sidebar"}, session=name)
    _star(h, name)


def _rename(h, old, new):
    h.path = "/rename-session"
    _with_body(h, {"session": old, "name": new})
    h._handle_rename_session()
    assert h.recorded.status == 200, h.recorded.body


def _assert_renamed_whole(h, monkeypatch, old, new):
    """Nothing filed the rename as an end: the session is whole under `new`, `old` holds nothing."""
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: _live_listing(h, ["keeper", new]))
    payload = h.snapshot_payload()  # the next, settled pass
    assert _closed_rows(h) == [] and "closed" not in payload
    rows = {row["session"]: row for row in payload["sessions"]}
    assert old not in rows
    assert rows[new]["live"] is True and rows[new]["state"] == "busy" and rows[new]["starred"] is True
    assert h.records.get(old) is None and h.records.get(new)["agent_session_id"] == SID
    # No ended slot went to `old`: the bound, full again, holds ENDED_ROWS_MAX rows. A slot `old`
    # took would sit inside it, rowless, and the newest earlier end would be pushed out for it.
    _end_many(h, monkeypatch, main_module.ENDED_ROWS_MAX - 1, live=("keeper", new))
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: _live_listing(h, ["keeper", new]))
    ended = [row for row in h.snapshot_payload()["sessions"] if not row["live"]]
    assert len(ended) == main_module.ENDED_ROWS_MAX


def test_a_pass_between_tmuxs_rename_and_the_stores_move_files_no_end(restorer, monkeypatch):
    """The pass lands after `tmux rename-session` and before the route moves a store: tmux says
    `nav-fix`, every store still says `vc-2`. It must not read `vc-2` as a session that went away."""
    _starred_worker(restorer, monkeypatch)

    def tmux(argv, **_kwargs):
        if argv[:2] == ["tmux", "rename-session"]:
            monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: _live_listing(restorer, ["keeper", "nav-fix"]))
            restorer.snapshot_payload()  # another request's pass, mid-rename
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", tmux)
    _rename(restorer, "vc-2", "nav-fix")
    _assert_renamed_whole(restorer, monkeypatch, "vc-2", "nav-fix")


def test_a_pass_that_listed_tmux_before_the_rename_files_no_end(restorer, monkeypatch):
    """The other order: a pass lists tmux (`vc-2` live), the whole rename runs, and only then does
    the pass reach the records, which now say `nav-fix`. Its listing is stale, not evidence."""
    _starred_worker(restorer, monkeypatch)
    _tmux_ok(monkeypatch)
    renamed = []

    def listing():
        before = _live_listing(restorer, ["keeper", "vc-2"])
        if not renamed:
            renamed.append(True)
            monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: before)  # the route's own check
            _rename(restorer, "vc-2", "nav-fix")
            monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: _live_listing(restorer, ["keeper", "nav-fix"]))
        return before

    monkeypatch.setattr(main_module, "list_tmux_sessions", listing)
    restorer.snapshot_payload()
    assert renamed
    _assert_renamed_whole(restorer, monkeypatch, "vc-2", "nav-fix")


def test_a_pass_between_tmuxs_kill_and_the_records_files_the_kill_once(restorer, monkeypatch):
    """The same two steps in a ✕: the close is the operator's `killed`, never a `gone` the pass saw."""
    _starred_worker(restorer, monkeypatch)

    def tmux(argv, **_kwargs):
        if argv[:2] == ["tmux", "kill-session"]:
            monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: _live_listing(restorer, ["keeper"]))
            restorer.snapshot_payload()  # another request's pass, mid-kill
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", tmux)
    restorer.path = "/kill-session?session=vc-2"
    restorer._handle_kill_session()
    assert restorer.recorded.body == {"ok": True, "killed": True}
    (row,) = _closed_rows(restorer)
    assert row["session"] == "vc-2" and row["how"] == "killed" and row["starred"] is True


def test_an_older_listing_observed_after_a_newer_one_drops_nothing(restorer, monkeypatch):
    """Two passes on two threads: the first lists tmux, a session spawns, the second lists and
    observes, and only then does the first observe. Its listing never saw the spawn: not an end."""
    _starred_worker(restorer, monkeypatch)
    newer = []

    def listing():
        before = _live_listing(restorer, ["keeper", "vc-2"])
        if not newer:
            newer.append(True)
            monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: _live_listing(restorer, ["keeper", "vc-2", "vc-7"]))
            restorer.snapshot_payload()  # the second pass, run to the end inside the first
            restorer.records.note_agent_session("vc-7", OTHER_SID)  # its first hook, now that it has a record
        return before

    monkeypatch.setattr(main_module, "list_tmux_sessions", listing)
    restorer.snapshot_payload()
    assert newer and _closed_rows(restorer) == []
    assert restorer.records.get("vc-7")["agent_session_id"] == OTHER_SID


def test_a_kill_keeps_the_undo_entry_and_what_a_reopen_reads(restorer, monkeypatch):
    restorer.model_store.set("vc-2", "claude-opus-5")
    _killed(restorer, monkeypatch)
    _record_tmux(monkeypatch)
    (row,) = _closed_rows(restorer)  # filed before anything is forgotten, with the label the rack showed
    assert row["session"] == "vc-2" and row["label"] == "fix the nav sidebar" and row["resumable"] is True
    # The reopen resumes the same conversation, and `_respawn` keeps this reading for it.
    assert restorer.model_store.get_all()["vc-2"]["model"] == "claude-opus-5"
    assert _reopen(restorer, row["id"]).body["resumed"] is True


def test_a_judgement_in_flight_for_a_forgotten_name_never_lands_on_the_next_occupant():
    store = StatusStore()
    store.set("vc-2", "free", None)
    stale = store.begin_open_work("vc-2")  # the judge starts reading the dead session's last turn
    store.forget("vc-2")
    store.set("vc-2", "free", None)  # a new agent under the freed name ends its first turn
    fresh = store.begin_open_work("vc-2")
    assert stale != fresh
    assert store.set_open_work("vc-2", stale, {"p": 0.9}) is False
    assert store.get("vc-2").get("open_work") is None


def test_reopen_refuses_a_foreign_origin_a_bad_id_and_an_unknown_one(restorer, monkeypatch):
    _killed(restorer, monkeypatch)
    calls = _record_tmux(monkeypatch)
    (row,) = _closed_rows(restorer)
    restorer.headers = {"Origin": "https://evil.example"}
    assert _reopen(restorer, row["id"]).status == 403
    restorer.headers = {"Origin": "http://127.0.0.1:5173"}
    assert _reopen(restorer, "--resume").status == 400
    assert _reopen(restorer, "0123456789ab").status == 404
    assert calls == []


# ── stars: POST /session-star, and what a close and a reopen do to one (stars.py) ──


def _star(h, session, starred=True):
    h.path = "/session-star"
    _with_body(h, {"session": session, "starred": starred})
    h._handle_session_star()
    return h.recorded


def _star_row(h, session):
    return next(row for row in h.snapshot_payload()["sessions"] if row["session"] == session)


def test_a_star_rides_the_row_and_every_row_says_whether_it_has_one(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    assert _star_row(restorer, "vc-2")["starred"] is False
    assert _star(restorer, "vc-2").body == {"ok": True, "session": "vc-2", "starred": True}
    assert _star_row(restorer, "vc-2")["starred"] is True
    first = restorer.stars.get_all()["vc-2"]
    # A second press is not a new star: its time stands.
    assert _star(restorer, "vc-2").status == 200
    assert restorer.stars.get_all() == {"vc-2": first}
    assert _star(restorer, "vc-2", False).status == 200
    assert _star_row(restorer, "vc-2")["starred"] is False


def test_a_star_needs_a_session_a_boolean_and_a_known_origin(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    assert _star(restorer, "vc-9").status == 404
    assert _star(restorer, "vc-2", "yes").status == 400
    assert _star(restorer, "bad name").status == 400
    restorer.headers = {"Origin": "https://evil.example"}
    assert _star(restorer, "vc-2").status == 403
    assert restorer.stars.get_all() == {}


def test_a_stale_star_can_always_be_cleared(restorer, monkeypatch):
    _record_tmux(monkeypatch)
    restorer.stars.adopt("vc-9", 5.0)
    assert _star(restorer, "vc-9", False).status == 200
    assert restorer.stars.get_all() == {}


def test_a_bridge_without_stars_answers_503_and_its_rows_carry_no_field(spawner, monkeypatch):
    monkeypatch.setattr(
        main_module, "list_tmux_sessions", lambda: {"vc-2": {"title": None, "attached": False, "cwd": str(spawner.tmp)}}
    )
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    assert _star(spawner, "vc-2").status == 503
    assert all("starred" not in row for row in spawner.snapshot_payload()["sessions"])


def test_a_rename_moves_the_star(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    _star(restorer, "vc-2")
    _tmux_ok(monkeypatch)
    restorer.path = "/rename-session"
    _with_body(restorer, {"session": "vc-2", "name": "nav-fix"})
    restorer._handle_rename_session()
    assert restorer.recorded.status == 200, restorer.recorded.body
    assert list(restorer.stars.get_all()) == ["nav-fix"]


def test_a_close_takes_the_star_and_a_reopen_hands_it_back(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    _star(restorer, "vc-2")
    starred_at = restorer.stars.get_all()["vc-2"]
    _killed(restorer, monkeypatch)
    # The star left with the conversation: a `+ NEW` that reuses `vc-2` opens without it.
    assert restorer.stars.get_all() == {}
    _record_tmux(monkeypatch)
    (row,) = _closed_rows(restorer)
    assert row["starred"] is True
    assert _reopen(restorer, row["id"]).status == 200
    assert restorer.stars.get_all() == {"vc-2": starred_at}


def test_an_unstarred_close_says_nothing_about_stars(restorer, monkeypatch):
    _killed(restorer, monkeypatch)
    _record_tmux(monkeypatch)
    (row,) = _closed_rows(restorer)
    assert "starred" not in row


def test_a_spawn_under_a_reused_name_opens_without_the_old_star(restorer, monkeypatch):
    # A star nothing took (its session ended while the bridge was down) must not land on a new agent.
    restorer.stars.adopt("vc-2", 5.0)
    _record_tmux(monkeypatch)
    _with_body(restorer, {"name": "vc-2", "profile": "claude-a"})
    restorer._handle_spawn()
    assert restorer.recorded.status == 201, restorer.recorded.body
    assert restorer.stars.get_all() == {}


# ── pauses: POST /session-pause, and what a prompt, a close and a reopen do to one (pauses.py) ──


def _pause(h, session, paused=True, **extra):
    h.path = "/session-pause"
    _with_body(h, {"session": session, "paused": paused, **extra})
    h._handle_session_pause()
    return h.recorded


def test_a_pause_rides_the_row_and_every_row_says_whether_it_has_one(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    assert _star_row(restorer, "vc-2")["paused"] is False
    assert _pause(restorer, "vc-2").body == {"ok": True, "session": "vc-2", "paused": True, "until": None}
    row = _star_row(restorer, "vc-2")
    assert row["paused"] is True and "paused_until" not in row
    assert _pause(restorer, "vc-2", False).status == 200
    assert _star_row(restorer, "vc-2")["paused"] is False


def test_a_timed_pause_carries_its_end_and_reads_over_once_it_passes(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    until = time.time() + 3 * 86400
    assert _pause(restorer, "vc-2", until=until).body["until"] == until
    assert _star_row(restorer, "vc-2")["paused_until"] == until
    monkeypatch.setattr(restorer.pauses, "_clock", lambda: until + 1)
    row = _star_row(restorer, "vc-2")
    assert row["paused"] is False and "paused_until" not in row


def test_a_pause_needs_a_session_a_boolean_a_sane_end_and_a_known_origin(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    assert _pause(restorer, "vc-9").status == 404
    assert _pause(restorer, "vc-2", "yes").status == 400
    assert _pause(restorer, "bad name").status == 400
    assert _pause(restorer, "vc-2", until=time.time() - 5).status == 400
    assert _pause(restorer, "vc-2", until=time.time() + 400 * 86400).status == 400
    assert _pause(restorer, "vc-2", until="friday").status == 400
    restorer.headers = {"Origin": "https://evil.example"}
    assert _pause(restorer, "vc-2").status == 403
    assert restorer.pauses.active() == {}


def test_a_stale_pause_can_always_be_resumed(restorer, monkeypatch):
    _record_tmux(monkeypatch)
    restorer.pauses.set("vc-9", True)
    assert _pause(restorer, "vc-9", False).status == 200
    assert restorer.pauses.active() == {}


def test_a_human_prompt_resumes_a_paused_session_and_a_machine_line_does_not(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    _pause(restorer, "vc-2")
    woken = "<task-notification>\n<summary>Background command completed</summary>\n</task-notification>"
    _hook(restorer, "UserPromptSubmit", {"prompt": woken})
    assert list(restorer.pauses.active()) == ["vc-2"]
    _hook(restorer, "UserPromptSubmit", {"prompt": "pick the kernel work back up"})
    assert restorer.pauses.active() == {}


def test_a_scheduled_prompt_leaves_a_pause_and_the_same_session_typed_to_does_not(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    check_in = "Check-in: is the weekly limit back?"
    _hook(restorer, "Stop", {"session_crons": [{"id": "c1", "schedule": "7 9 31 12 *", "recurring": False, "prompt": check_in}]})
    _pause(restorer, "vc-2")
    _hook(restorer, "UserPromptSubmit", {"prompt": check_in})
    assert list(restorer.pauses.active()) == ["vc-2"]
    # The turn it woke ends with nothing scheduled: from here the same words are the operator's.
    _hook(restorer, "Stop", {"session_crons": []})
    assert list(restorer.pauses.active()) == ["vc-2"]
    _hook(restorer, "UserPromptSubmit", {"prompt": check_in})
    assert restorer.pauses.active() == {}


def test_a_subagents_stop_says_nothing_about_the_sessions_schedule(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    _hook(restorer, "Stop", {"session_crons": [{"prompt": "tick"}]})
    _hook(restorer, "Stop", {"session_crons": [], "agent_id": "a1"})
    _pause(restorer, "vc-2")
    _hook(restorer, "UserPromptSubmit", {"prompt": "tick"})
    assert list(restorer.pauses.active()) == ["vc-2"]


def _family_live(monkeypatch, tmp):
    """`lead` with its child `worker` and grandchild `helper`, and `other` on its own."""
    parents = {"lead": None, "worker": "lead", "helper": "worker", "other": None}
    panes = {
        name: {
            "title": None,
            "attached": False,
            "cwd": str(tmp),
            "lineage": {"id": f"id-{name}", **({"parent_id": f"id-{parent}"} if parent else {})},
        }
        for name, parent in parents.items()
    }
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: panes)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)


def _pause_seen(h):
    return sorted(row["session"] for row in h.snapshot_payload()["sessions"] if row.get("pause_seen"))


def test_a_pause_answers_what_its_family_asks_now_and_nothing_it_asks_later(restorer, monkeypatch):
    _family_live(monkeypatch, restorer.tmp)
    for name in ("lead", "worker", "other"):
        _hook(restorer, "Stop", {}, session=name)
    _hook(restorer, "UserPromptSubmit", {"prompt": "go"}, session="helper")
    assert _pause_seen(restorer) == []
    _pause(restorer, "lead")
    assert _pause_seen(restorer) == ["lead", "worker"], "a turn still running has shown nothing yet"
    # The LEAD's watcher shell ending, or a second Stop, is no new ask.
    _hook(restorer, "Stop", {}, session="lead")
    assert _pause_seen(restorer) == ["lead", "worker"]
    # A machine wakes it: the pause stands, and what the turn ends on is new.
    _hook(restorer, "UserPromptSubmit", {"prompt": "<task-notification>\n</task-notification>"}, session="lead")
    _hook(restorer, "Stop", {}, session="lead")
    assert _star_row(restorer, "lead")["paused"] is True
    assert _pause_seen(restorer) == ["worker"]
    _hook(restorer, "PermissionRequest", {"tool_name": "Bash"}, session="worker")
    assert _pause_seen(restorer) == []


def test_a_turn_only_the_index_saw_is_new_too(restorer, monkeypatch):
    _family_live(monkeypatch, restorer.tmp)
    _hook(restorer, "Stop", {}, session="lead")
    _pause(restorer, "lead")
    assert "lead" in _pause_seen(restorer)
    seq = restorer.store.versions()["lead"]["seq"]
    restorer.store.correct("lead", seq, "background", None)
    assert "lead" in _pause_seen(restorer)
    restorer.store.correct("lead", restorer.store.versions()["lead"]["seq"], "busy", None)
    assert "lead" not in _pause_seen(restorer)


def test_a_bridge_without_pauses_answers_503_and_its_rows_carry_no_field(spawner, monkeypatch):
    monkeypatch.setattr(
        main_module, "list_tmux_sessions", lambda: {"vc-2": {"title": None, "attached": False, "cwd": str(spawner.tmp)}}
    )
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    assert _pause(spawner, "vc-2").status == 503
    assert all("paused" not in row for row in spawner.snapshot_payload()["sessions"])


def test_a_rename_moves_the_pause(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    _pause(restorer, "vc-2")
    _tmux_ok(monkeypatch)
    restorer.path = "/rename-session"
    _with_body(restorer, {"session": "vc-2", "name": "nav-fix"})
    restorer._handle_rename_session()
    assert restorer.recorded.status == 200, restorer.recorded.body
    assert list(restorer.pauses.active()) == ["nav-fix"]


def test_a_close_drops_the_pause_and_a_reopen_comes_back_unpaused(restorer, monkeypatch):
    _record_live(restorer, monkeypatch, "vc-2", str(restorer.tmp))
    _pause(restorer, "vc-2")
    _killed(restorer, monkeypatch)
    assert restorer.pauses.active() == {}
    _record_tmux(monkeypatch)
    (row,) = _closed_rows(restorer)
    assert _reopen(restorer, row["id"]).status == 200
    assert restorer.pauses.active() == {}


def test_a_spawn_under_a_reused_name_opens_without_the_old_pause(restorer, monkeypatch):
    restorer.pauses.set("vc-2", True)
    _record_tmux(monkeypatch)
    _with_body(restorer, {"name": "vc-2", "profile": "claude-a"})
    restorer._handle_spawn()
    assert restorer.recorded.status == 201, restorer.recorded.body
    assert restorer.pauses.active() == {}


def test_a_bridge_without_the_closed_list_answers_503(spawner, monkeypatch):
    _record_tmux(monkeypatch)
    spawner.path = "/closed"
    spawner._handle_closed()
    assert spawner.recorded.status == 503
    _with_body(spawner, {"id": "0123456789ab"})
    spawner._handle_reopen()
    assert spawner.recorded.status == 503


def test_a_bridge_without_records_answers_restore_with_503(spawner, monkeypatch):
    _record_tmux(monkeypatch)
    _with_body(spawner, {})
    spawner._handle_restore()
    assert spawner.recorded.status == 503


# ── POST /usage → per-row context_left ─────────────────────────────────────


def _usage(h, payload):
    raw = json.dumps(payload).encode()
    h.path = "/usage"
    h.headers = {**h.headers, "Content-Length": str(len(raw))}
    h.rfile = io.BytesIO(raw)
    h._handle_usage()
    return h.recorded.status


def _row(h, monkeypatch, name="vc-2"):
    monkeypatch.setattr(
        main_module,
        "list_tmux_sessions",
        lambda: {name: {"title": None, "attached": False, "cwd": str(h.tmp), "profile": "claude-a"}},
    )
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    return next(row for row in h.snapshot_payload()["sessions"] if row["session"] == name)


def test_context_left_rides_the_row_and_a_compact_clears_it(restorer, monkeypatch):
    from tldrack import transcript

    path = restorer.tmp / ".claude-a" / "projects" / "p" / "ctx.jsonl"
    path.write_text("")
    # start_status_server allowlists each profile's root at startup; the fixture
    # builds the handler directly, so do it here (and undo it — module state).
    transcript.configure_transcript_roots([str(restorer.tmp / ".claude-a")])
    try:
        _context_left_round_trip(restorer, monkeypatch, path)
    finally:
        transcript.configure_transcript_roots(())


def _context_left_round_trip(restorer, monkeypatch, path):
    _hook(restorer, "SessionStart", {"transcript_path": str(path)})  # binds vc-2 ↔ transcript
    assert _usage(restorer, {"transcript_path": str(path), "context_window": {"remaining_percentage": 37.4}}) == 200
    assert _row(restorer, monkeypatch)["context_left"] == 37
    # Right after /compact Claude Code sends nulls: a stale "37%" must not survive it.
    _usage(restorer, {"transcript_path": str(path), "context_window": {"remaining_percentage": None}})
    assert "context_left" not in _row(restorer, monkeypatch)


# ── POST /usage → GET /costs (session_costs.py) ────────────────────────────


def test_usage_books_cost_against_the_bound_session(tmp_path):
    from tldrack import transcript
    from tldrack.session_costs import SessionCostStore

    root = tmp_path / ".claude"
    (root / "projects" / "p").mkdir(parents=True)
    path = root / "projects" / "p" / "cost.jsonl"
    path.write_text("")
    cls = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        costs=SessionCostStore(tmp_path / "costs.json"),
        settings=DEV_SETTINGS,
    )
    h = object.__new__(cls)
    rec = Recorder()

    def _send_json(status, body):
        rec.status, rec.body = status, body

    h._send_json = _send_json
    h.recorded = rec
    h.headers = {"Origin": "http://127.0.0.1:5173"}
    transcript.configure_transcript_roots([str(root)])
    try:
        _hook(h, "SessionStart", {"transcript_path": str(path)}, session="deploy-fix")
        sid = "0123abcd-4567-89ef-0123-456789abcdef"
        assert _usage(h, {"transcript_path": str(path), "session_id": sid, "cost": {"total_cost_usd": 0.75}}) == 200
        assert _usage(h, {"transcript_path": str(path), "session_id": sid, "cost": {"total_cost_usd": 1.25}}) == 200
        # A malformed cost never fails the post.
        assert _usage(h, {"transcript_path": str(path), "session_id": sid, "cost": {"total_cost_usd": "x"}}) == 200
    finally:
        transcript.configure_transcript_roots(())
    h.path = "/costs"
    h._handle_get_costs()
    assert rec.status == 200
    assert rec.body["today_usd"] == 1.25
    assert rec.body["sessions"][0]["session"] == "deploy-fix"
    assert rec.body["fixers"]["today_usd"] == 1.25


def test_a_session_at_work_keeps_a_steady_plan_reading_young(tmp_path):
    """The reading a review is let go on: a post that spent since the last one is of a new response, an idle one is not."""
    from tldrack import transcript
    from tldrack.session_costs import SessionCostStore
    from tldrack.usage import UsageLimitsStore

    now = [1_000_000.0]
    root = tmp_path / ".claude"
    (root / "projects" / "p").mkdir(parents=True)
    path = root / "projects" / "p" / "plan.jsonl"
    path.write_text("")
    usage = UsageLimitsStore(clock=lambda: now[0])
    account = Profile("one", "One", "claude", str(root), True)
    cls = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        costs=SessionCostStore(tmp_path / "costs.json", clock=lambda: now[0]),
        usage_limits=usage,
        profiles=ProfileRegistry([account], "one", home=tmp_path, source="file", which=lambda _name: None),
        settings=DEV_SETTINGS,
    )
    h = object.__new__(cls)
    h.recorded = Recorder()
    h._send_json = lambda status, body: setattr(h.recorded, "status", status)
    h.headers = {"Origin": "http://127.0.0.1:5173"}
    windows = {
        "five_hour": {"used_percentage": 1, "resets_at": now[0] + 17_000},
        "seven_day": {"used_percentage": 70, "resets_at": now[0] + 90_000},
    }

    def post(total: float) -> float:
        said = {"session_id": "0123abcd-4567-89ef-0123-456789abcdef", "cost": {"total_cost_usd": total}}
        assert _usage(h, {"transcript_path": str(path), "rate_limits": windows, **said}) == 200
        return usage.highest("one")["age_seconds"]

    transcript.configure_transcript_roots([str(root)])
    try:
        assert post(1.0) == 0.0
        now[0] += 7_200
        assert post(1.0) == 7_200.0, "an idle pane"
        now[0] += 5
        assert post(1.1) == 5.0, "a new response, no older than the post before it"
    finally:
        transcript.configure_transcript_roots(())


def test_costs_without_a_store_is_503(handler):
    handler.path = "/costs"
    handler._handle_get_costs()
    assert handler.recorded.status == 503


# ── a turn the session limit cut off → per-row stop_failure ───────────────

LIMIT_ENTRY = {
    "type": "assistant",
    "isSidechain": False,
    "isApiErrorMessage": True,
    "error": "rate_limit",
    "apiErrorParams": {"rate_limit_info": {"resetsAt": 1700003600, "rateLimitType": "five_hour"}},
    "message": {
        "id": "e1",
        "model": "<synthetic>",
        "content": [{"type": "text", "text": "You've hit your session limit · resets 3:00pm"}],
    },
}


@pytest.fixture
def limited(restorer):
    """`restorer` with vc-2 bound to a transcript under its profile's allowlisted root."""
    from tldrack import transcript

    path = restorer.tmp / ".claude-a" / "projects" / "p" / "limit.jsonl"
    path.write_text("")
    transcript.configure_transcript_roots([str(restorer.tmp / ".claude-a")])
    restorer.transcript_file = path
    _hook(restorer, "SessionStart", {"transcript_path": str(path)})
    _hook(restorer, "UserPromptSubmit", {"transcript_path": str(path)})
    yield restorer
    transcript.configure_transcript_roots(())


def _append(path, entry):
    with path.open("a") as handle:
        handle.write(json.dumps(entry) + "\n")


def test_stop_failure_ends_the_turn_and_the_row_says_why(limited, monkeypatch):
    path = limited.transcript_file
    assert "stop_failure" not in _row(limited, monkeypatch)  # busy: nothing to say
    _append(path, LIMIT_ENTRY)
    assert _hook(limited, "StopFailure", {"transcript_path": str(path), "error": "rate_limit"}) == 200
    row = _row(limited, monkeypatch)
    assert (row["state"], row["activity"]) == ("free", None)
    assert row["stop_failure"] == {
        "error": "rate_limit",
        "limit": "five_hour",
        "resets_at": 1700003600,
        "message": "You've hit your session limit · resets 3:00pm",
        "at": None,
    }


def _profile_summary(h, monkeypatch, profile="claude-a"):
    _row(h, monkeypatch)  # the snapshot is what reads the rows' cut-offs
    return next(entry for entry in h.snapshot_payload()["profiles"] if entry["id"] == profile)


def test_a_lapsed_account_marks_its_profile_out_until_a_turn_finishes(limited, monkeypatch):
    path = limited.transcript_file
    assert _profile_summary(limited, monkeypatch)["standing"] is None
    lapsed = {
        **LIMIT_ENTRY,
        "error": "billing_error",
        "apiErrorParams": None,
        "timestamp": "2026-11-19T20:00:00.000Z",
        "message": {"id": "e2", "model": "<synthetic>", "content": [{"type": "text", "text": "Your plan has ended"}]},
    }
    _append(path, lapsed)
    _hook(limited, "StopFailure", {"transcript_path": str(path), "error": "billing_error"})
    summary = _profile_summary(limited, monkeypatch)
    assert summary["standing"] == {
        "state": "out",
        "error": "billing_error",
        "message": "Your plan has ended",
        "since": pytest.approx(1795118400.0),
    }
    pick = limited.snapshot_payload()["launch_pick"]
    assert next(entry for entry in pick["ranking"] if entry["id"] == "claude-a")["out"] is True
    # The operator renews, prompts again, and the turn finishes: the next real reply ends the
    # cut-off, and the Stop hook is the account's proof of life.
    _hook(limited, "UserPromptSubmit", {"transcript_path": str(path)})
    _append(path, {"type": "assistant", "isSidechain": False, "message": {"id": "m9", "content": []}})
    _hook(limited, "Stop", {"transcript_path": str(path)})
    assert _profile_summary(limited, monkeypatch)["standing"] is None


def test_a_rate_limit_is_not_the_accounts_standing(limited, monkeypatch):
    path = limited.transcript_file
    _append(path, LIMIT_ENTRY)
    _hook(limited, "StopFailure", {"transcript_path": str(path), "error": "rate_limit"})
    assert _profile_summary(limited, monkeypatch)["standing"] is None


def test_the_arbiter_tick_finds_a_cut_off_turn_with_no_hook(limited, monkeypatch):
    # An account whose relay predates StopFailure: the turn ends silently, the
    # arbiter corrects busy → free, and the error entry lands after any hook.
    path = limited.transcript_file
    _hook(limited, "Stop", {"transcript_path": str(path)})
    _append(path, LIMIT_ENTRY)
    assert "stop_failure" not in _row(limited, monkeypatch)
    limited.arbiter.tick()
    assert _row(limited, monkeypatch)["stop_failure"]["error"] == "rate_limit"


def test_a_new_conversation_in_the_pane_drops_it(limited, monkeypatch):
    path = limited.transcript_file
    _append(path, LIMIT_ENTRY)
    _hook(limited, "StopFailure", {"transcript_path": str(path)})
    _hook(limited, "SessionStart", {"transcript_path": str(path)})  # e.g. `claude --resume`
    assert "stop_failure" not in _row(limited, monkeypatch)


@pytest.fixture
def no_ntfy_topic(tmp_path, monkeypatch):
    """No topic anywhere, so the handler's notifier is unconfigured whatever this Mac has."""
    monkeypatch.setenv("TLDRACK_NOTIFY_PATH", str(tmp_path / "notify.json"))
    monkeypatch.delenv("TLDRACK_NTFY_TOPIC", raising=False)


def test_notify_send_refuses_a_malformed_body(no_ntfy_topic, handler):
    for payload in (
        {"body": "b"},
        {"title": " ", "body": "b"},
        {"title": "t", "body": 3},
        {"title": "t", "body": "b", "tags": 1},
    ):
        _with_body(handler, payload)
        handler._handle_notify_send()
        assert handler.recorded.status == 400, payload


def test_notify_send_reports_an_unsent_event_as_an_outcome_not_an_error(no_ntfy_topic, handler):
    _with_body(handler, {"title": "Batch: step 1/2 done", "body": "run A finished before run B"})
    handler._handle_notify_send()
    assert handler.recorded.status == 200
    assert handler.recorded.body["sent"] is False and handler.recorded.body["reason"] == "unconfigured"
    assert "topic" not in handler.recorded.body, "the topic is a secret and never answered"


def test_first_prompt_label_survives_followups_and_manual_rename_wins(handler, monkeypatch, tmp_path):
    handler.tmp = tmp_path
    _hook(handler, "UserPromptSubmit", {"prompt": "Please fix rack resizing"})
    assert _row(handler, monkeypatch)["auto_name"] == "fix rack resizing"
    _hook(handler, "UserPromptSubmit", {"prompt": "Now change the colors"})
    assert _row(handler, monkeypatch)["auto_name"] == "fix rack resizing"
    _tmux_ok(monkeypatch)
    _with_body(handler, {"session": "vc-2", "name": "rack-fix"})
    handler._handle_rename_session()
    assert handler.recorded.status == 200
    _hook(handler, "UserPromptSubmit", {"prompt": "Do more"}, session="rack-fix")
    assert "auto_name" not in _row(handler, monkeypatch, "rack-fix")


def test_a_first_prompt_gets_a_topic_label_unique_against_the_rack(tmp_path, monkeypatch):
    """The hook writes the placeholder, the topic job replaces it, and `taken`
    carries a custom tmux name so the label never collides with it."""
    from tldrack.session_topics import TopicResult, pick_unique

    asked = []

    def topic_ask(prompt, taken, directories):
        asked.append((prompt, list(taken), directories))
        return TopicResult(label=pick_unique(["tldrack", "docs-voice", "docs-voice-lines"], taken, directories))

    names = SessionNameStore(tmp_path / "names.json")
    cls = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1234, "started_at": 0},
        control=ShutdownControl("status-only"),
        auto_names=names,
        topic_ask=topic_ask,
        settings=DEV_SETTINGS,
    )
    monkeypatch.setattr(
        main_module, "list_tmux_sessions", lambda: {"docs-voice": {}, "vc-2": {"cwd": "/work/tldrack"}, "vc-3": {}}
    )
    h = object.__new__(cls)
    h.headers = {"Origin": "http://127.0.0.1:5173"}
    h.recorded = Recorder()
    h._send_json = lambda status, body: setattr(h.recorded, "status", status)
    names.adopt("vc-9", "old-replays", named=True)  # a session that ended by itself: its label is not in the rack

    assert _hook(h, "UserPromptSubmit", {"prompt": '<rack-wake run="R1" n="1"/> 1 event'}) == 200
    assert cls.topics.drain() == 0, "a line the rack typed asks for nothing"
    assert _hook(h, "UserPromptSubmit", {"prompt": "Fix the voice lines in the docs"}) == 200
    assert names.get_all() == {"vc-2": "Fix the voice lines in the docs", "vc-9": "old-replays"}
    assert cls.topics.drain() == 1
    assert asked == [("Fix the voice lines in the docs", ["docs-voice"], ["tldrack"])]
    assert names.get_all()["vc-2"] == "docs-voice-lines"


def test_instruction_hook_does_not_move_the_session_or_read_a_path(spawner, monkeypatch):
    calls = []
    monkeypatch.setattr(main_module.instruction_context.Loads, "note", lambda _, data: calls.append(data["load_reason"]))
    data = {"session_id": "test", "load_reason": "session_start", "file_path": "private"}
    assert _http_hook(spawner, "InstructionsLoaded", data, "%7").status == 200
    assert _http_hook(spawner, "InstructionsLoaded", {**data, "agent_id": "worker"}, "%7").status == 200
    assert _hook(spawner, "InstructionsLoaded", data) == 200
    assert calls == ["session_start"]
    assert spawner.store.get("vc-2")["state"] == "unknown"


def test_instruction_counts_follow_the_live_conversation_even_before_session_start(restorer, monkeypatch):
    h = restorer
    _record_live(h, monkeypatch, "vc-2", str(h.tmp))
    monkeypatch.setattr(PaneSessionCache, "session_of", lambda self, pane: "vc-2")

    def counts():
        h.path = "/diagnostics?session=vc-2"
        h._handle_diagnostics()
        assert h.recorded.status == 200
        assert "sensitive-name" not in json.dumps(h.recorded.body)
        return h.recorded.body["instructions"]

    body = {"session_id": SID, "load_reason": "session_start", "file_path": "sensitive-name"}
    assert _http_hook(h, "InstructionsLoaded", body, "%7").status == 200
    assert _http_hook(h, "UserPromptSubmit", {"session_id": SID}, "%7").status == 200
    assert counts() == [{"reason": "Session start", "count": 1}]
    assert _http_hook(h, "UserPromptSubmit", {"session_id": OTHER_SID}, "%7").status == 200
    assert counts() == []
