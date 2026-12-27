"""What a phone push calls a session: the bridge's own readers, from a prompt that arrives to the text a sink is handed.

notify.py's policy is tested on rows the tests write (test_notify.py). These are the rows and the digest main.py builds.
"""

import json

import pytest

from tldrack import main as main_module
from tldrack.notify import NotifyConfig, NotifyDaemon
from tldrack.session_names import SessionNameStore
import test_memory_routes
from test_memory_routes import build_rack

#: A word of the operator's prompt. It is on the rack, and it must be in nothing a push sends.
MARKER = "zanzibar"
PROMPT = f"draft the {MARKER} merger memo"
KEY = "sk-" + "a1B2" * 10


class Sink:
    name = "fake"

    def __init__(self):
        self.sent = []

    def publish(self, **kwargs):
        self.sent.append(kwargs)
        return True


@pytest.fixture
def phone(tmp_path, monkeypatch):
    """A rack with two live sessions, the names it keeps, and `push(state)`: every session is in that state, and the
    daemon main.py built takes one turn. Answers what the sink was handed."""
    built, names, store = {}, SessionNameStore(tmp_path / "names.json"), main_module.StatusStore()

    class Recorded(NotifyDaemon):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            built.update(kwargs)

    monkeypatch.setattr(main_module, "NotifyDaemon", Recorded)
    monkeypatch.setattr(test_memory_routes, "StatusStore", lambda: store)
    _rack, httpd = build_rack(tmp_path, monkeypatch, auto_names=names)
    live = {name: {"attached": 0, "created": 1} for name in ("vc-1", "vc-2")}
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: live)

    class Topic:
        def get(self):
            return NotifyConfig(topic="tldrack-ops-abcdefghijklmnop")

    def push(sessions=("vc-1", "vc-2")):
        for session in sessions:
            store.set(session, "attention", "permission", None)
        sink = Sink()
        daemon = NotifyDaemon(
            config_store=Topic(),
            read_sessions=lambda: [
                {**row, "age_seconds": 999.0} for row in built["read_sessions"]() if row["session"] in sessions
            ],
            read_presence_count=lambda: 0,
            sink_factory=lambda _config: sink,
        )
        assert daemon.tick(now=1000.0).should_send
        return json.dumps(sink.sent, ensure_ascii=False)

    yield names, push, built["read_digest"], store
    httpd.shutdown()
    httpd.server_close()


def test_a_push_never_carries_a_word_of_the_prompt(phone):
    names, push, _digest, _store = phone
    assert names.note_prompt("vc-1", PROMPT) is not None and MARKER in names.get_all()["vc-1"]
    one = push(["vc-1"])
    assert MARKER not in one and "vc-1 needs you" in one
    names.note_prompt("vc-2", PROMPT)
    both = push()
    assert MARKER not in both and "vc-1 · vc-2" in both


def test_a_push_says_a_name_once_there_is_one_and_no_credential_in_it(phone):
    names, push, _digest, _store = phone
    epoch = names.note_prompt("vc-1", PROMPT)
    assert names.settle_topic("vc-1", epoch, "memo-draft") and "memo-draft needs you" in push(["vc-1"])
    assert names.adopt("vc-2", f"key {KEY}", named=True)
    sent = push(["vc-2"])
    assert KEY not in sent and "vc-2 needs you" in sent


def test_the_digest_names_sessions_the_same_way(phone, monkeypatch):
    names, _push, digest, store = phone
    names.note_prompt("vc-1", PROMPT)
    assert names.title("vc-2", "quarter-plan")
    rows = [{"session": name, "state": "free", "open_work": True} for name in ("vc-1", "vc-2")]
    monkeypatch.setattr(store, "list", lambda: rows)
    assert digest(0.0)["open_work"] == ["vc-1", "quarter-plan"]
