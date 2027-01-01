"""`/snapshot` only grows and no route path goes away (the root CLAUDE.md § Durable rack facts), held here
against the one list both languages read: `schemas/tests/fixtures/snapshot-keys.json`.

The list pins every key `/snapshot` may carry at each level (`envelope`, `bridge`, `row`), each `always` or
with the condition it is sent on, and every path of `GET_ROUTES` and `POST_ROUTES`. It only grows. A key the
bridge starts sending fails here until its line is appended, because a key nobody pinned is a key nobody
protects; a pinned `always` key the bridge stops sending fails, and so does a pinned route that stops
answering. The page's half, the keys it reads off a row, is `ui/tests/unit/snapshot-contract.test.ts`.

The bridge is a real one: `serve_status` on a free port, every store wired as `tldrack` wires it, sealed in
its own directories. Only its inputs from outside are faked: tmux (a file the test writes, so no tmux
server is ever asked) and `claude agents --json` (switched off, its reading invented). The conditional
keys are reached through the bridge's own doors, `/hook`, `/usage`, `/presence` and the rest, with
invented sessions and transcripts. `UNPRIMED` names the few this harness cannot reach and why.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from ports import free_port
from test_standalone import RUNNER, request

import tldrack.main as main
from tldrack import paths
from tldrack.icons import SessionIconStore
from tldrack.models import SessionModelStore
from tldrack.playbooks.store import PlaybookStore
from tldrack.playbooks.wire import PLAYBOOK_FORMAT, check_body
from tldrack.rack_db import RackDb, resolve_rack_db_path
from tldrack.session_records import SessionRecordStore, resolve_records_path
from tldrack.settings_requests import Asker, Line, SettingsRequestStore

PINNED = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/snapshot-keys.json").read_text(encoding="utf-8")
)
LEVELS = ("envelope", "bridge", "row")

#: Pinned conditional keys this harness does not reach, each for a reason. Everything else conditional
#: must appear, so priming that rots fails as rot instead of passing as coverage.
UNPRIMED = {
    "open_work_seen": "needs a Laya verdict, and Laya is a plugin this sealed bridge does not mount",
    "open_work_repeat": "needs a Laya verdict",
    "open_work_graded": "needs a Laya verdict",
    "open_work_held": "needs a Laya verdict the blind study drew",
    "open_work_labelled": "needs a Laya verdict",
    "lead": "needs a LEAD run, which needs a pane the bridge resolves through tmux",
    "worker": "needs a LEAD run",
    # Legacy (step 6.8): `worker` was `crew` before 0.1.0, and the row still writes both for one release.
    "crew": "needs a LEAD run",
    "next_step": "the row's key needs the suggester's model; the envelope's is primed",
    "plan": "needs a LEAD run or a synced checklist",
    "plan_run": "needs a claim pushed by a session the bridge resolves through tmux (test_plans.py reaches it)",
    "quiet": "needs a declaration from a pane the bridge resolves through tmux (test_quiet_turns.py reaches it)",
}

#: Prepended to test_standalone's RUNNER: the two inputs a sealed bridge must not read from this machine.
#: tmux is a file the test writes (`main` reads it through these two names only), and the public agent
#: index read is switched off in features.json, its health an invented reading.
SEALED = """
import json as _json, os as _os
from pathlib import Path as _Path
from tldrack import agents_cli as _agents_cli, main as _main
_TMUX = _Path(_os.environ["CONTRACT_TMUX"])
_main.list_tmux_sessions = lambda: _json.loads(_TMUX.read_text())["panes"]
_main.list_tmux_clients = lambda: _json.loads(_TMUX.read_text())["clients"]
_agents_cli.PublicStatus.health = lambda self: _json.loads(_os.environ["CONTRACT_SOURCES"])
"""

# Invented, every one: names, ids, paths, titles.
PARENT_ID = "0b1c2d3e-4f50-4a61-8b72-9c8d7e6f5a41"
CHILD_ID = "1c2d3e4f-5061-4b72-8c83-ad9e8f7a6b52"
CUT_OFF_ID = "2d3e4f50-6172-4c83-9d94-bea09f8b7c63"
CIRCLING_ID = "3e4f5061-7283-4d94-aea5-cfb1a09c8d74"
CLOSING_ID = "4f506172-8394-4ea5-bfb6-d0c2b1a09e85"
STEP_ID = "50617283-94a5-4fb6-80c7-e1d3c2b1af96"
OPEN_STEP_ID = "61728394-a5b6-4c7d-91d8-f2e4d3c2ba07"
SOURCES = {"/fixture/agents-root": {"mode": "private", "checked_at": 1764300000.0, "agrees": True, "detail": None}}


def tmux_state(cwd: Path, tree: Path, *, with_closing: bool) -> dict:
    """The fake tmux: every pane field the row merge can carry, and one session that closes later."""
    pane = {"title": "fixture pane", "attached": False, "cwd": str(cwd), "profile": None}
    panes = {
        "vc-1": {
            **pane,
            "attached": True,
            "cwd": str(tree),
            "profile": "claude-a",
            "lineage": {"id": PARENT_ID},
            "launch_permission_mode": "auto",
            "launch_model": "opus",
            "subagent_model": "haiku",
            "created_at": 1764300000,
            "runner_trial": True,
        },
        "vc-2": {**pane, "profile": "claude-a", "lineage": {"id": CHILD_ID, "parent_id": PARENT_ID, "parent_name": "vc-1"}},
        "vc-4": {**pane, "profile": "claude-a"},
        "vc-5": dict(pane),
        "vc-6": {**pane, "profile": "claude-a"},
        "vc-7": {**pane, "profile": "claude-a", "lineage": {"id": STEP_ID, "purpose": "playbook"}},
        "vc-10": {**pane, "profile": "claude-a", "lineage": {"id": OPEN_STEP_ID, "purpose": "playbook"}},
        "vc-8": {**pane, "job_command": True, "exited": True, "exit_code": 3},
    }
    if with_closing:
        panes["vc-9"] = {**pane, "profile": "shell"}
    return {"panes": panes, "clients": {"vc-1": ["/dev/ttys-fixture"]}}


def entry(kind: str, *, at: str, **fields) -> dict:
    return {"type": kind, "timestamp": at, "isSidechain": False, **fields}


def write_transcripts(root: Path) -> dict[str, Path]:
    """Two invented Claude transcripts: a turn an API error cut off, and an empty one `circle` fills."""
    project = root / "projects" / "fixture-project"
    project.mkdir(parents=True)
    cut_off = project / f"{CUT_OFF_ID}.jsonl"
    cut_off.write_text(
        json.dumps(
            entry(
                "assistant",
                at="2026-11-30T10:00:00Z",
                isApiErrorMessage=True,
                error="rate_limit",
                apiErrorParams={"rate_limit_info": {"rateLimitType": "five_hour", "resetsAt": 1764310000}},
                message={"role": "assistant", "model": "<synthetic>", "content": [{"type": "text", "text": "Limit reached"}]},
            )
        )
        + "\n"
        + "".join(
            json.dumps(
                {"type": "pr-link", "prNumber": n, "prRepository": "o/shelf", "prUrl": f"https://github.com/o/shelf/pull/{n}"}
            )
            + "\n"
            for n in (4, 5)
        )
    )
    circling = project / f"{CIRCLING_ID}.jsonl"
    circling.write_text("")
    return {"cut_off": cut_off, "circling": circling}


def circle(transcript: Path) -> None:
    """One Bash command failing five times, stamped after the prompt that opened the turn: stuck.py counts
    only this turn's calls, and a timestamp is whole seconds, so each lands at least a second later."""
    now = time.time()
    lines = []
    for n in range(5):
        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + 1 + n))
        use = {"type": "tool_use", "id": f"toolu_fixture_{n}", "name": "Bash", "input": {"command": "make shelf"}}
        result = {"type": "tool_result", "tool_use_id": f"toolu_fixture_{n}", "is_error": True, "content": "exit 2"}
        lines.append(entry("assistant", at=at, message={"role": "assistant", "content": [use]}))
        lines.append(entry("user", at=at, message={"role": "user", "content": [result]}))
    with transcript.open("a") as handle:
        handle.write("".join(json.dumps(line) + "\n" for line in lines))


def start_playbook_runs(directory: Path) -> None:
    """Two playbook runs of one agent step each: the one `STEP_ID` holds is done, the one `OPEN_STEP_ID` holds is at work. No
    step is ready, so the bridge's engine starts nothing for them."""
    start_a_playbook_run(directory, STEP_ID).verb(STEP_ID, {"verb": "done", "text": "Tidied."})
    start_a_playbook_run(directory, OPEN_STEP_ID)  # second: a step at work holds the directory


def start_a_playbook_run(directory: Path, lineage: str) -> PlaybookStore:
    store = PlaybookStore(RackDb(resolve_rack_db_path()), new_lineage=lambda: lineage)
    step = {"id": "shelf", "kind": "agent", "title": "Tidy the shelf", "directory": str(directory), "instruction": "Tidy it."}
    body = check_body({"format": PLAYBOOK_FORMAT, "title": "Morning round", "steps": [step]})
    playbook = store.save({"action": "save", "if_rev": 0, "body": body})["id"]
    run = store.start_run({"action": "run", "id": playbook, "if_rev": 1}, [str(directory)]).run["id"]
    assert store.claim_ready(run, {}) is not None
    store.up(lineage)
    return store


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_worktree(root: Path) -> Path:
    """A repository with one linked worktree: a row standing in it carries `work_tree` and `repo`."""
    repo, tree = root / "shelf-repo", root / "shelf-tree"
    repo.mkdir()
    git("init", "-q", "-b", "main", cwd=repo)
    git("-c", "user.name=fixture", "-c", "user.email=fixture@fixture", "commit", "-q", "--allow-empty", "-m", "one", cwd=repo)
    git("worktree", "add", "-q", "-b", "shelf-step", str(tree), cwd=repo)
    return tree


@pytest.fixture(scope="module")
def primed_snapshot(tmp_path_factory) -> dict:
    """One `/snapshot` of a sealed real bridge whose stores were primed through its own doors."""
    tmp = tmp_path_factory.mktemp("contract")
    home = tmp / "home"
    roles = {role: tmp / role for role in paths.ROLES}
    for directory in (home, *roles.values()):
        directory.mkdir()
    claude_root = home / ".claude"
    transcripts = write_transcripts(claude_root)
    tree = make_worktree(tmp)
    (roles["config"] / "profiles.json").write_text(
        json.dumps(
            {
                "version": 1,
                "default": "claude-a",
                "profiles": [{"id": "claude-a", "label": "A", "kind": "claude", "config_dir": "~/.claude"}],
            }
        )
    )
    # Nothing on a timer reaches past this bridge's own directories: no agent CLI, no ledger walk. The script
    # runner is on, so a row launched into its trial says so, and so are playbooks, for the row that holds a step.
    (roles["config"] / "features.json").write_text(
        json.dumps({"version": 1, "off": ["public_status", "ledger_ingest"], "on": ["script_runner", "playbooks"]})
    )
    tmux_file = tmp / "tmux.json"
    tmux_file.write_text(json.dumps(tmux_state(tmp, tree, with_closing=True)))
    env = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", ""),
        "TMUX_TMPDIR": str(tmp),
        "CONTRACT_TMUX": str(tmux_file),
        "CONTRACT_SOURCES": json.dumps(SOURCES),
        **{paths.ROLE_ENV[role]: str(directory) for role, directory in roles.items()},
    }
    # A session recorded before this bridge started and not live now: what RESTORE offers after a reboot.
    previous = dict(os.environ)
    os.environ.update({paths.ROLE_ENV[role]: str(directory) for role, directory in roles.items()})
    try:
        SessionRecordStore(resolve_records_path()).observe_live(
            [{"session": "vc-3", "live": True, "cwd": str(tmp), "profile": "shell"}], lambda _profile: "shell"
        )
        start_playbook_runs(tmp)
        # A session asks for a change of a setting, and nobody decides: `settings_requests`.
        SettingsRequestStore(RackDb(resolve_rack_db_path())).file(
            Asker("fixture-lineage", "vc-1"), "an invented reason", (Line("auto_cleanup", False, True),)
        )
    finally:
        os.environ.clear()
        os.environ.update(previous)
    status_port = free_port()
    proc = subprocess.Popen(
        [sys.executable, "-c", SEALED + RUNNER, str(free_port()), str(status_port), str(tmp)],
        env=env,
        cwd=tmp,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

    def get() -> dict:
        status, _, raw = request(status_port, "GET", "/snapshot")
        assert status == 200, raw[:300]
        return json.loads(raw)

    def post(path: str, body: dict) -> None:
        status, _, raw = request(status_port, "POST", path, body=body)
        assert status == 200, f"{path}: {status} {raw[:300]!r}"

    def hook(session: str, event: str, body: dict) -> None:
        post(f"/hook?session={session}&event={event}", {"hook_event_name": event, **body})

    try:
        deadline = time.monotonic() + 30
        while True:
            if proc.poll() is not None:
                pytest.fail(f"the bridge exited {proc.returncode}: {proc.stdout.read().decode()[-2000:]}")
            try:
                get()
                break
            except OSError:
                assert time.monotonic() < deadline, "no /snapshot within 30 s"
                time.sleep(0.2)
        # vc-1, the parent, finished its turn; vc-2, its child, still works and circles on one command.
        hook("vc-1", "Stop", {})
        hook("vc-2", "UserPromptSubmit", {"prompt": "tidy the invented shelf", "transcript_path": str(transcripts["circling"])})
        circle(transcripts["circling"])
        hook(
            "vc-2",
            "PreToolUse",
            {"tool_name": "Bash", "tool_input": {"command": "make shelf"}, "transcript_path": str(transcripts["circling"])},
        )
        # vc-4 opened and nobody has prompted it; vc-5's turn is over with work still running.
        hook("vc-4", "SessionStart", {"source": "startup"})
        # A subagent's hook after the main thread's Stop turns the finished turn into `background`.
        hook("vc-5", "Stop", {})
        # vc-7's turn ended on a question: `asking` (asks.py).
        hook("vc-7", "Stop", {"last_assistant_message": "Which shelf comes first?"})
        hook("vc-5", "PreToolUse", {"agent_id": "fixture-agent", "tool_name": "Read", "tool_input": {"file_path": "/fixture/a"}})
        # vc-6's turn was cut off by a limit, and its statusline reports the context left.
        hook("vc-6", "Stop", {"transcript_path": str(transcripts["cut_off"])})
        post(
            "/usage",
            {
                "transcript_path": str(transcripts["cut_off"]),
                "context_window": {"remaining_percentage": 41.0},
                # A window that has not reset yet: a past `resets_at` reads as no report at all.
                "rate_limits": {"five_hour": {"used_percentage": 12, "resets_at": int(time.time()) + 3600}},
            },
        )
        post("/presence", {"client_id": "fixture-tab", "kind": "rack", "rack_open": True})
        # vc-4 is set aside for three days: `paused_until` (pauses.py).
        post("/session-pause", {"session": "vc-4", "paused": True, "until": time.time() + 3 * 86400})
        post("/next-step/settings", {"mode": "shadow"})
        # A pass with vc-9 live, then vc-9 gone while the others stay: a close made outside the bridge,
        # listed because its conversation can be resumed.
        hook("vc-9", "SessionStart", {"source": "startup", "session_id": CLOSING_ID})
        get()
        tmux_file.write_text(json.dumps(tmux_state(tmp, tree, with_closing=False)))
        snapshot = get()
    finally:
        try:
            request(status_port, "POST", "/shutdown", body={})
            proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait(timeout=10)
    return snapshot


def sent_keys(snapshot: dict) -> dict[str, set[str]]:
    rows = snapshot["sessions"]
    return {
        "envelope": set(snapshot),
        "bridge": set(snapshot["bridge"]),
        "row": set().union(*(set(row) for row in rows)) if rows else set(),
    }


def append_line(level: str, key: str) -> str:
    return f'{level}: "{key}": "<the condition it is sent on, or always>"'


def test_every_key_the_bridge_sends_is_pinned(primed_snapshot):
    """A NEW key fails until its line is appended to the list. To make this a warning instead, print the
    lines and drop the assert: the list then protects only what someone remembered to pin."""
    unpinned = [
        append_line(level, key) for level in LEVELS for key in sorted(sent_keys(primed_snapshot)[level] - set(PINNED[level]))
    ]
    assert not unpinned, (
        "/snapshot sends a key the contract does not pin; append to schemas/tests/fixtures/snapshot-keys.json:\n"
        + "\n".join(unpinned)
    )


def test_every_always_key_is_sent(primed_snapshot):
    """A removed or renamed key fails: the wire only grows."""
    sent = sent_keys(primed_snapshot)
    missing = [
        f"{level}: {key}"
        for level in LEVELS
        for key, when in PINNED[level].items()
        if when == "always" and key not in sent[level]
    ]
    assert not missing, "always key missing from /snapshot (a key is never removed or renamed):\n" + "\n".join(missing)
    # And per row: an always row key is on EVERY row, not only on one of them.
    for row in primed_snapshot["sessions"]:
        gaps = [key for key, when in PINNED["row"].items() if when == "always" and key not in row]
        assert not gaps, f"always key missing from row {row['session']}: {gaps}"


def test_the_priming_reaches_every_conditional_key_it_claims(primed_snapshot):
    """Coverage, not a contract: a conditional key this harness primes and no longer sees means the
    priming rotted (or the bridge stopped sending it). Either way the pin above stopped testing it."""
    sent = sent_keys(primed_snapshot)
    unreached = [
        f"{level}: {key} ({when})"
        for level in LEVELS
        for key, when in PINNED[level].items()
        if when != "always" and key not in sent[level] and not (level == "row" and key in UNPRIMED)
    ]
    assert not unreached, "primed but not sent:\n" + "\n".join(unreached)
    assert set(UNPRIMED) <= set(PINNED["row"]), "UNPRIMED names a key the list does not pin"


def test_a_tmux_row_and_a_store_row_carry_the_same_keys():
    """`merge_snapshot`'s promise, one key set on every row whichever source it came from, held at last.
    A tmux-only row, a store-only row and a row in both, with no optional pane field."""
    pane = {"title": "fixture pane", "attached": False, "cwd": "/fixture/shelf"}
    store_entry = {"session": "", "state": "free", "age_seconds": 1.0, "message": None}
    rows = main.merge_snapshot(
        {"only-tmux": pane, "both": pane},
        [{**store_entry, "session": "only-store"}, {**store_entry, "session": "both"}],
    )
    shapes = {row["session"]: set(row) for row in rows}
    assert shapes["only-tmux"] == shapes["only-store"] == shapes["both"], shapes
    always = {key for key, when in PINNED["row"].items() if when == "always"}
    assert shapes["both"] == always, f"merge_snapshot's own keys are not the pinned always set: {shapes['both'] ^ always}"


def test_every_pinned_route_still_answers(tmp_path):
    """A route may be added, never removed: each pinned path is still in the handler's tables. A new
    route not yet pinned fails too, with the line to append."""
    handler = main.build_status_handler(
        store=main.StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="fixture",
        bridge_info={"pid": 1, "started_at": 0.0},
        control=main.ShutdownControl("status-only"),
    )
    tables = {"GET": handler.GET_ROUTES, "POST": handler.POST_ROUTES}
    gone = [f"{method} {path}" for method, table in tables.items() for path in PINNED["routes"][method] if path not in table]
    assert not gone, "pinned route no longer in the handler's tables (a route path never goes away):\n" + "\n".join(gone)
    new = [f'{method}: "{path}"' for method, table in tables.items() for path in table if path not in PINNED["routes"][method]]
    assert not new, "a route the contract does not pin; append to schemas/tests/fixtures/snapshot-keys.json:\n" + "\n".join(new)
