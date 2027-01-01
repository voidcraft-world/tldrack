"""No word of a filed card in the activity: `activity.py` § A COMMAND THAT CARRIES WORDS, alone and over real HTTP.

Each form is posted as the relays post it, and `/snapshot`, `/activity` and every frame of `/events` are read whole. Each word here is
invented."""

import json
import time
from http.client import HTTPConnection

import pytest
from test_events import Stream
from test_memory_routes import PANE_OF, build_rack

from tldrack.activity import WORDED_COMMANDS, classify_activity, worded_names
from tldrack.permission_ledger import PermissionLedger

CARD = '{"title": "Walrus kites", "outcome": "The marzipan flew", "next": null}'
WORDS = ("walrus", "marzipan", "kites")
NAME = "bash: tldrack turn result"
SESSION = "rs-dev-a"

#: How a shell line can file a card.
FORMS = {
    "heredoc": f"tldrack turn result <<'JSON'\n{CARD}\nJSON",
    "heredoc with no space": f"tldrack turn result<<JSON\n{CARD}\nJSON",
    "here string": f"tldrack turn result <<< '{CARD}'",
    "words as arguments": "tldrack turn result Walrus kites marzipan",
    "a path before it": f"/opt/rack/.venv/bin/tldrack turn result <<'JSON'\n{CARD}\nJSON",
    "a quoted path": f"\"$HOME/my bin/tldrack\" turn result <<< '{CARD}'",
    "uv run": f"uv run --project bridge tldrack turn result <<< '{CARD}'",
    "a module": f"uv run python -m tldrack.main turn result <<< '{CARD}'",
    "an environment": f"env TITLE='Walrus kites' TLDRACK_PORT=7781 tldrack turn result <<< '{CARD}'",
    "options": f"tldrack --start-dir '/tmp/a b' --port=7781 turn result <<< '{CARD}'",
    "an option with a separator in it": f"tldrack --cmd 'cd a; b && c' turn result <<< '{CARD}'",
    "a redirection first": f"tldrack 2>/dev/null turn result <<< '{CARD}'",
    "after &&": f"cd bridge && tldrack turn result <<'JSON'\n{CARD}\nJSON",
    "after ;": f"CARD='{CARD}'; tldrack turn result <<< \"$CARD\"",
    "after a file is written": f"cat > /tmp/card.json <<'JSON'\n{CARD}\nJSON\ntldrack turn result < /tmp/card.json",
    "through a pipe": f"echo '{CARD}' | tldrack turn result",
    "before another command": "tldrack turn result Walrus && git status",
    "a substitution": f"echo \"$(tldrack turn result <<< '{CARD}')\"",
    "a process substitution": "cat <(tldrack turn result Walrus kites)",
    "a subshell": "(tldrack turn result Walrus kites)",
    "another shell": f"bash -lc 'tldrack turn result <<< \"{CARD}\"'",
    "a name held in a variable": f"T=tldrack; $T turn result <<< '{CARD}'",
    "a name looked up": f"\"$(command -v tldrack)\" turn result <<< '{CARD}'",
    "a continued line": f"tldrack \\\n  turn \\\n  result <<< '{CARD}'",
    "quoted verbs": f"tldrack \"turn\" 're'sult <<< '{CARD}'",
    "an open quote": 'tldrack turn result <<< \'{"title": "Walrus kites',
    "an open quote before it": "echo 'Walrus kites; tldrack turn result",
    "an apostrophe in the words": 'tldrack turn result <<JSON\n{"title": "The walrus\'s kites"}\nJSON',
    "a comment before it": f"# The walrus's kites\ntldrack turn result <<< '{CARD}'",
    "a script": f"python3 - <<'PY'\nimport subprocess\nsubprocess.run(['tldrack', 'turn', 'result'], input='{CARD}')\nPY",
}


@pytest.mark.parametrize("command", FORMS.values(), ids=FORMS)
def test_only_the_name_is_left_of_every_form(command):
    assert classify_activity("Bash", {"command": command})["detail"] == NAME


def test_a_command_that_comes_as_a_list_is_read_too():
    activity = classify_activity("Bash", {"command": ["bash", "-lc", f"tldrack turn result <<< '{CARD}'"]})
    assert activity["detail"] == NAME


@pytest.mark.parametrize(
    "command",
    [
        "tldrack tell vc-2 'Walrus kites'",
        "tldrack tell --json vc-2 'Walrus kites'",
        "tldrack --port=7781 tell vc-2 'Walrus kites'",
        "echo 'Walrus kites' | tldrack tell vc-2 -",
        "tldrack tell vc-2 - <<'EOF'\nWalrus; kites\nEOF",
        "cd bridge && uv run tldrack tell \"Marzipan title\" 'turn result of the walrus'",
        "bash -lc \"tldrack tell vc-2 'Walrus kites'\"",
        "for s in vc-2 vc-3; do tldrack tell $s 'Walrus kites'; done",
        "tldrack tell vc-2 'Walrus kites",
    ],
)
def test_a_message_to_another_session_keeps_its_name_alone(command):
    """A verb of one word: no group stands before it (`WORDED_VERBS`)."""
    assert classify_activity("Bash", {"command": command})["detail"] == "bash: tldrack tell"


@pytest.mark.parametrize("pair", WORDED_COMMANDS, ids=" ".join)
def test_every_listed_command_keeps_its_name_alone(pair):
    name = " ".join(("tldrack", *pair))
    assert classify_activity("Bash", {"command": f"{name} --title 'Walrus kites'"})["detail"] == f"bash: {name}"


def test_a_line_with_two_of_them_names_both_once():
    command = "tldrack lead ask 'Walrus?' --blocking; tldrack turn result Kites; tldrack lead ask 'Marzipan?'"
    assert worded_names(command) == ["tldrack lead ask", "tldrack turn result"]


@pytest.mark.parametrize(
    ("command", "name"),
    [
        (f"curl -s -X POST http://127.0.0.1:7682/turn/result -d '{CARD}'", "POST /turn/result"),
        ('curl -d \'{"op": "propose", "title": "Walrus"}\' "http://localhost:$PORT/map"', "POST /map"),
        ('curl http://127.0.0.1:7682/tells -d \'{"op": "send", "text": "Walrus"}\'', "POST /tells"),
        ('B=http://127.0.0.1:7682; curl "$B/map" -d \'{"op": "propose", "title": "Walrus"}\'', "POST /map"),
    ],
)
def test_the_routes_that_take_the_same_words(command, name):
    assert classify_activity("Bash", {"command": command})["detail"] == f"bash: {name}"


@pytest.mark.parametrize(
    "command",
    [
        "git   status\n  --short",
        "tldrack turn quiet",
        "tldrack lead status --json",
        "tldrack lead ready --title 'Fold the kites' --body-file /tmp/body.md",
        "tldrack plan note 2.1 'the kites are folded'",
        "tldrack map near src/kites.py",
        "tldrack lead tell S2 'fold the kites'",
        "tldrack plan note 2.1 'tell the walrus'",
        "mytldrack tell vc-2 kites",
        "tldrack tells kites",
        "grep -rn 'tldrack tell' docs",
        "mytldrack turn result kites",
        "tldrack turn results kites",
        # These name one and do not run it.
        "grep -rn 'tldrack turn result' docs | head -5",
        "rg 'tldrack lead ask' bridge 2>/dev/null",
        "git commit -m 'Explain tldrack turn result' && git log -1",
        "PAGER=cat git log --grep='tldrack turn result'",
        "grep -rn '127.0.0.1:7682/turn/result' docs",
        # A directory of that name, and the words of a verb elsewhere on the line.
        "cd ~/code/tldrack && uv run pytest -k 'lead ask'",
        "npm --prefix ~/code/tldrack test -- 'turn result'",
        "curl http://localhost:5173/map",
        "tldrack status\nuv run pytest -k 'turn result'",
    ],
)
def test_every_other_command_is_as_it_was(command):
    shown = "bash: " + " ".join(command.split())
    assert classify_activity("Bash", {"command": command})["detail"] == (shown if len(shown) <= 80 else shown[:79] + "…")


def test_the_zone_does_not_change():
    assert classify_activity("Bash", {"command": "git pull && tldrack turn result Walrus"})["zone"] == "codebase"


def test_a_very_long_line_is_not_read_to_be_shown():
    """Only a short line is looked at for being harmless (`_only_reads`): the hook is waited for."""
    assert classify_activity("Bash", {"command": "grep 'tldrack turn result' " + "a " * 5000})["detail"] == NAME


@pytest.mark.parametrize("piece", ["'", '"', '"\\', "$a:", "localhost:", "<>", "-x ", "tldrack "])
def test_a_hostile_line_is_read_once(piece):
    """A pattern that starts over at each character takes minutes here, and an agent waits for its hook."""
    began = time.monotonic()
    worded_names("tldrack -x " + piece * (400_000 // len(piece)))
    assert time.monotonic() - began < 5


# ── The three readouts ────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    rack, httpd = build_rack(tmp_path, monkeypatch)
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def ask(port, method, path, body=None, headers=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path, None if body is None else json.dumps(body), headers or {})
    answer = conn.getresponse()
    text = answer.read().decode()
    conn.close()
    assert answer.status == 200, text
    return text


def claude(port, event, **body):
    """Claude's relay: an http hook that names its pane."""
    return ask(port, "POST", f"/hook?event={event}", {"hook_event_name": event, **body}, {"X-VC-Pane": PANE_OF[SESSION]})


def subagent(port, event, **body):
    return claude(port, event, agent_id="a1", agent_type="general-purpose", **body)


def codex(port, event, **body):
    """Codex's relay: curl, which names the session."""
    payload = {"hook_event_name": event, "turn_id": "turn-1", "model": "model-a", **body}
    return ask(port, "POST", f"/hook?session={SESSION}&event={event}", payload)


def antigravity(port, event, **body):
    """Antigravity's relay names the tool after it ran, in its own words."""
    if event != "PreToolUse":
        return None
    call = {"toolCall": {"name": "run_command", "args": {"CommandLine": body["tool_input"]["command"]}}}
    return ask(port, "POST", f"/hook?session={SESSION}&event=PostToolUse&agent=antigravity", call)


def readouts(port, lane, command):
    """What the three say of a session that runs `command`, and the activity in each."""
    lane(port, "UserPromptSubmit", prompt="Fold a boat")
    stream = Stream(port)
    assert stream.frame()[0] == "snapshot"
    lane(port, "PreToolUse", tool_name="Bash", tool_input={"command": command})
    frames = []
    while {event for event, _ in frames} < {"activity", "snapshot"}:
        frames.append(stream.frame())
    stream.close()
    snapshot, ticker = ask(port, "GET", "/snapshot"), ask(port, "GET", "/activity")
    rows = [
        *json.loads(snapshot)["sessions"],
        *(row for event, sent in frames if event == "snapshot" for row in sent["sessions"]),
    ]
    shown = [row["activity"] for row in rows if row["session"] == SESSION]
    shown += [json.loads(ticker)["entries"][0]["activity"], *(sent["activity"] for event, sent in frames if event == "activity")]
    return snapshot + ticker + json.dumps(frames), [activity["detail"] for activity in shown if activity]


LANES = [claude, subagent, codex, antigravity]


@pytest.mark.parametrize("lane", LANES, ids=lambda lane: lane.__name__)
@pytest.mark.parametrize("command", FORMS.values(), ids=FORMS)
def test_no_word_of_a_card_is_in_any_of_the_three(bridge, lane, command):
    said, details = readouts(bridge, lane, command)
    assert not [word for word in WORDS if word in said.lower()]
    assert len(details) >= 3 and set(details) == {NAME}


@pytest.mark.parametrize("lane", LANES, ids=lambda lane: lane.__name__)
def test_another_command_is_in_all_three_as_it_was(bridge, lane):
    _, details = readouts(bridge, lane, "git log --grep 'walrus kites'")
    assert len(details) >= 3 and set(details) == {"bash: git log --grep 'walrus kites'"}


# ── The permission ledger ─────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("command", FORMS.values(), ids=FORMS)
def test_no_word_of_a_card_is_in_the_permission_ledger(tmp_path, command):
    path = tmp_path / "ledger.jsonl"
    payload = {"tool_name": "Bash", "tool_input": {"command": command, "description": "File the card"}}
    PermissionLedger(path).request(SESSION, payload, profile=None, kind="claude", tool_events=None)
    stored = path.read_text()
    row = json.loads(stored)
    assert (row["summary"], row["pattern"]) == ("tldrack turn result", "Bash tldrack")
    assert not [word for word in WORDS if word in stored.lower()]


def test_the_ledger_keeps_a_search_for_the_name_as_it_was(tmp_path):
    path = tmp_path / "ledger.jsonl"
    payload = {"tool_name": "Bash", "tool_input": {"command": "grep -rn 'tldrack turn result' docs"}}
    PermissionLedger(path).request(SESSION, payload, profile=None, kind="claude", tool_events=None)
    row = json.loads(path.read_text())
    assert (row["summary"], row["pattern"]) == ("grep -rn 'tldrack turn result' docs", "Bash grep")
