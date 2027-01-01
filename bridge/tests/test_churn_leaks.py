"""An agent that came and went leaves nothing behind in the bridge.

`scripts/soak.py`'s churn found it on a Linux host: the bridge's memory climbed about 11 MiB an hour
while every count it can see held flat. Each fake agent there is spawned, sends one turn of hooks, is
renamed and is killed, and the same life runs here through the real routes, against a stand-in tmux
that holds what the routes did to it. A store keyed by session name that a rename does not carry and
a kill does not forget grows by one entry per agent, forever: the turn-end binding `judged_from`
(`main.py` `judge_turn_end`) did, because a `Stop` binds it under the name the turn ran as and
`/rename-session` moved every other per-session store but that one.

Each test churns past `ENDED_ROWS_MAX` first, so every bounded store is full, then churns as many
again and asks that nothing grew.
"""

import gc
import io
import json
import re
import subprocess
import tracemalloc
from collections.abc import Callable

import pytest

from dev_page import DEV_SETTINGS
from tldrack import main as main_module
from tldrack.closed_sessions import ClosedSessionStore
from tldrack.icons import SessionIconStore
from tldrack.main import ENDED_ROWS_MAX, ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.session_names import SessionNameStore
from tldrack.session_records import SessionRecordStore
from tldrack.stars import SessionStarStore

# Past the ended rows' bound, so each bounded store is full before anything is measured.
WARMUP = ENDED_ROWS_MAX + 10
CYCLES = 120


class StandInTmux:
    """The tmux server the routes talk to: `new-session`, `rename-session` and `kill-session` move
    names in and out of `live`, and every other call succeeds with nothing to say."""

    def __init__(self) -> None:
        self.live: set[str] = set()

    def run(self, argv, **_kwargs):
        argv = list(argv)
        if argv[:1] == ["tmux"] and "new-session" in argv:
            self.live.add(argv[argv.index("-s") + 1])
        elif argv[:2] == ["tmux", "rename-session"]:
            old = argv[argv.index("-t") + 1].removeprefix("=")
            self.live.discard(old)
            self.live.add(argv[-1])
        elif argv[:2] == ["tmux", "kill-session"]:
            self.live.discard(argv[argv.index("-t") + 1].removeprefix("="))
        return subprocess.CompletedProcess(argv, 0, "", "")

    def sessions(self) -> dict[str, dict]:
        return {name: {"title": None, "attached": False, "cwd": None, "profile": "shell"} for name in self.live}


class Recorder:
    def __init__(self) -> None:
        self.status = None
        self.body = None


@pytest.fixture
def rack(tmp_path, monkeypatch):
    """A handler with the stores `start_status_server` hands it, behind a stand-in tmux."""
    tmux = StandInTmux()
    monkeypatch.setattr(subprocess, "run", tmux.run)
    monkeypatch.setattr(main_module, "list_tmux_sessions", tmux.sessions)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    registry = ProfileRegistry(
        [Profile("shell", "SH", "shell", None, False)],
        "shell",
        home=tmp_path,
        source="file",
        which=lambda name: f"/usr/bin/{name}",
    )
    cls = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1234, "status_port": 7682, "started_at": 0},
        control=ShutdownControl("status-only"),
        start_dir=str(tmp_path),
        profiles=registry,
        records=SessionRecordStore(tmp_path / "records.json"),
        closed=ClosedSessionStore(tmp_path / "closed.json"),
        auto_names=SessionNameStore(tmp_path / "names.json"),
        stars=SessionStarStore(tmp_path / "stars.json"),
        settings=DEV_SETTINGS,
    )
    h = object.__new__(cls)
    h.recorded = Recorder()

    def _send_json(status, body):
        h.recorded.status, h.recorded.body = status, body

    h._send_json = _send_json
    h.tmux = tmux
    return h


def _post(h, path: str, body: object = None) -> int:
    raw = json.dumps(body).encode() if body is not None else b""
    h.path = path
    h.headers = {"Origin": "http://127.0.0.1:5173", "Content-Length": str(len(raw))}
    h.rfile = io.BytesIO(raw)
    return h.recorded.status


def agent(h, seq: int) -> None:
    """One fake agent's whole life, as `scripts/soak.py` `fake_agent` lives it."""
    name = f"churn-{seq}"
    _post(h, "/spawn", {"name": name, "profile": "shell"})
    h._handle_spawn()
    assert h.recorded.status == 201, h.recorded.body
    turn = [("SessionStart", {"source": "startup"}), ("UserPromptSubmit", {"prompt": f"task {seq}"})]
    turn += [("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "ls"}}), ("PostToolUse", {"tool_name": "Bash"})] * 3
    turn.append(("Stop", {}))
    for event, payload in turn:
        _post(
            h, f"/hook?session={name}&event={event}", {"session_id": f"{name}-conversation", "hook_event_name": event, **payload}
        )
        h._handle_hook()
        assert h.recorded.status == 200, (event, h.recorded.body)
    _post(h, "/rename-session", {"session": name, "name": f"{name}-r"})
    h._handle_rename_session()
    assert h.recorded.status == 200, h.recorded.body
    _post(h, f"/kill-session?session={name}-r")
    h._handle_kill_session()
    assert h.recorded.body == {"ok": True, "killed": True}


def churn(h, start: int, count: int) -> int:
    for seq in range(start, start + count):
        agent(h, seq)
    h.snapshot_payload()  # a pass reads what is left, as the page's poll does
    return start + count


def test_the_turn_end_binding_follows_a_rename_and_goes_with_the_row(rack):
    seq = churn(rack, 0, WARMUP)
    held = len(rack.judged_from)
    assert held <= ENDED_ROWS_MAX
    churn(rack, seq, CYCLES)
    assert len(rack.judged_from) == held, sorted(rack.judged_from)[:5]
    assert all(name.endswith("-r") for name in rack.judged_from)  # never the name the turn ran under


def test_a_rename_carries_the_binding_to_the_new_name(rack):
    agent_name = "solo"
    _post(rack, "/spawn", {"name": agent_name, "profile": "shell"})
    rack._handle_spawn()
    _post(rack, f"/hook?session={agent_name}&event=Stop", {"session_id": "conv-1", "hook_event_name": "Stop"})
    rack._handle_hook()
    assert rack.judged_from[agent_name][2] == "conv-1"

    _post(rack, "/rename-session", {"session": agent_name, "name": "solo-2"})
    rack._handle_rename_session()

    assert agent_name not in rack.judged_from
    assert rack.judged_from["solo-2"][2] == "conv-1"  # the next step still reads the turn it judged


# Deep enough to see that an allocation came through `os.fdopen`, from the bridge's code.
FRAMES = 12
BYTES_AN_AGENT = 100


def held() -> tracemalloc.Snapshot:
    """What the bridge holds now, less the interpreter's own: each text-mode `os.fdopen` (every
    store's atomic write) leaves a 59-byte block in a cache CPython keeps, which filled over the first
    thousand agents here and then stopped (+195, +49, +29, +45, +33, +2 blocks a 200 agents). A
    leak never stops, so excluding that one site hides none.

    `re`'s caches start empty at every measurement. They are bounded, but each is a dict whose table is built anew at some
    insert, 18 KiB at the 341st: when that fell between two measurements, the two tables alone read as 307 bytes an agent,
    and any new pattern anywhere in the bridge moved when. Purged and not filtered out: `re.match` makes its Match inside
    `re/__init__.py`, so a filter on that file would hide a store that keeps them."""
    re.purge()
    gc.collect()
    return tracemalloc.take_snapshot().filter_traces(
        [
            tracemalloc.Filter(False, "<frozen os>"),
            tracemalloc.Filter(False, tracemalloc.__file__),
            # Only coverage's own allocations. A store called under coverage still counts in full.
            tracemalloc.Filter(False, "*/coverage/*.py"),
        ]
    )


def assert_nothing_stays(h, leave: Callable[[int], object] = lambda _seq: None) -> None:
    """Every store at once, by what the interpreter still holds after another CYCLES agents. Traced
    from the start, and measured only after a first CYCLES past the warm-up: a bounded ring that turns
    over swaps untraced entries for traced ones, and a table's first resize happens once, and both
    would read as growth. The leak this file names held 249 bytes an agent here and the bridge without
    it 36; one entry per agent in any store is more than the budget. `leave` is what a test adds to
    each agent of the second CYCLES."""
    tracemalloc.start(FRAMES)
    try:
        seq = churn(h, 0, WARMUP + CYCLES)
        before = held()
        for each in range(seq, churn(h, seq, CYCLES)):
            leave(each)
        after = held()
    finally:
        tracemalloc.stop()
    grown = sum(stat.size_diff for stat in after.compare_to(before, "filename"))
    assert grown / CYCLES < BYTES_AN_AGENT, f"{grown / CYCLES:.0f} bytes an agent: " + "; ".join(
        str(stat) for stat in after.compare_to(before, "lineno")[:3]
    )


def test_a_churned_agent_leaves_no_python_memory_behind(rack):
    assert_nothing_stays(rack)


def test_patterns_that_fill_the_regex_caches_are_not_a_leak(rack):
    """More new patterns than either cache holds, so both tables are rebuilt between the measurements."""
    assert_nothing_stays(rack, lambda seq: [re.compile(f"agent {seq} part {part}") for part in range(5)])


@pytest.mark.parametrize(
    "entry", [lambda name: f"{name}-conversation", lambda name: re.match("churn", name)], ids=["text", "match"]
)
def test_one_entry_an_agent_is_a_leak(rack, entry):
    """The budget still catches what this file is for, an entry made inside `re` included."""
    store = {}
    with pytest.raises(AssertionError, match="bytes an agent"):
        assert_nothing_stays(rack, lambda seq: store.update({f"churn-{seq}-r": entry(f"churn-{seq}-r")}))
    assert len(store) == CYCLES
