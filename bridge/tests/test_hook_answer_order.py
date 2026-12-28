"""`/hook` answers before it repaints the rack (`main.py` `_answer_hook` owns why)."""

from __future__ import annotations

import io
import json

import pytest

import tldrack.main as main_module
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore


@pytest.fixture
def rack(tmp_path, monkeypatch):
    order: list[str] = []
    broker = main_module.EventBroker()
    broker.register()  # a page is watching, so every hook repaints
    broker.broadcast = lambda event, _data: order.append(event)
    monkeypatch.setattr(main_module, "EventBroker", lambda: broker)
    monkeypatch.setattr(main_module, "list_tmux_sessions", dict)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    handler = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1234, "started_at": 0.0},
        control=ShutdownControl("status-only"),
    )

    def hook(event, hangs_up=False, **payload):
        def answer(_status, _body):
            order.append("answer")
            if hangs_up:
                raise BrokenPipeError

        raw = json.dumps(payload).encode()
        h = object.__new__(handler)
        h.headers = {"Content-Length": str(len(raw))}
        h.rfile = io.BytesIO(raw)
        h.path = f"/hook?event={event}&session=vc-1"
        h._send_json = answer
        h._handle_hook()

    return hook, order


@pytest.mark.parametrize("payload", [{}, {"agent_id": "sub-1"}], ids=["main thread", "subagent"])
def test_the_answer_leaves_before_the_snapshot_is_built(rack, payload):
    hook, order = rack
    hook("PreToolUse", tool_name="Bash", tool_input={"command": "ls"}, **payload)
    assert order.count("answer") == 1 and order.count("snapshot") == 1
    assert order.index("answer") < order.index("snapshot")


def test_an_agent_that_hung_up_still_gets_its_row_repainted(rack):
    hook, order = rack
    with pytest.raises(BrokenPipeError):
        hook("UserPromptSubmit", hangs_up=True, prompt="hi")
    assert order[-2:] == ["answer", "snapshot"]
