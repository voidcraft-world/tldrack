"""A Claude Code that is a script, and the bridge's door to it: what the tests of `tldrack/subscription_calls.py` share with those
of a plugin that asks through it (`plugins/laya/tests/test_opus_on_the_bridge.py`). No test makes a real call."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from tldrack.claude_cli import PlanLedger
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.subscription_calls import SubscriptionCalls

CLI = """#!{python}
import json, os, signal, subprocess, sys, time
home = os.path.dirname(os.path.abspath(__file__))
mode = json.load(open(os.path.join(home, "mode.json")))
def note(kind, **said):
    with open(os.path.join(home, "starts.jsonl"), "a") as out:
        out.write(json.dumps({{"kind": kind, "pid": os.getpid(), **said}}) + "\\n")
if sys.argv[1:] == ["auth", "status"]:
    note("auth")
    print(json.dumps(mode["auth"]))
    sys.exit(0 if mode["auth"].get("loggedIn") else 1)
prompt = sys.stdin.read()
child = None
if mode.get("hang"):
    if mode["hang"] == "stubborn":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"]).pid
note("ask", argv=sys.argv[1:], env=dict(os.environ), prompt=prompt, cwd=os.listdir("."), child=child)
if mode.get("hang"):
    time.sleep(600)
items = json.loads(prompt.partition("\\n\\n")[2])["items"] if "\\n\\n" in prompt else []
answer = {{"votes": [{{"id": item["id"], "p": 0.2}} for item in items]}}
events = [
    {{"type": "system", "subtype": "init", "apiKeySource": mode.get("source", "none"), "model": mode.get("model", "claude-opus-5-6"),
      "tools": mode.get("tools", ["StructuredOutput"]), "mcp_servers": []}},
    {{"type": "rate_limit_event", "rate_limit_info": {{
        "status": mode.get("status", "allowed"), "isUsingOverage": mode.get("overage", False),
        "unifiedWindows": {{"five_hour": {{"utilization": mode.get("five", 0.1), "resetsAt": mode.get("resets")}},
                            "seven_day": {{"utilization": 0.2, "resetsAt": None}}}}}}}},
    {{"type": "result", "subtype": "success", "is_error": "error" in mode, "result": mode.get("error", json.dumps(answer)),
      **({{}} if "error" in mode else {{"structured_output": answer}}), "total_cost_usd": 0.1,
      "usage": {{"input_tokens": 5, "output_tokens": 7}}}},
]
print("\\n".join(map(json.dumps, events)))
"""

SUBSCRIPTION = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max"}
API_KEY = {"loggedIn": True, "authMethod": "api_key", "apiProvider": "firstParty"}


class Cli:
    def __init__(self, folder: Path) -> None:
        self.folder, self.path = folder, folder / "claude"
        self.path.write_text(CLI.format(python=sys.executable))
        self.path.chmod(0o755)
        self.mode()

    def mode(self, **said) -> None:
        (self.folder / "mode.json").write_text(json.dumps({"auth": SUBSCRIPTION, **said}))

    def starts(self, kind: str | None = None) -> list[dict]:
        log = self.folder / "starts.jsonl"
        rows = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return [row for row in rows if kind in (None, row["kind"])]


def fake_cli(home: Path, monkeypatch) -> Cli:
    for name in ("ANTHROPIC_API_KEY", "TMUX", "TMUX_PANE"):
        monkeypatch.delenv(name, raising=False)
    folder = home / "bin"
    folder.mkdir()
    return Cli(folder)


def door(cli: Cli, plans: PlanLedger, home: Path) -> SubscriptionCalls:
    """The bridge's door, with one Claude login that runs `cli`."""
    login = home / "login"
    login.mkdir()
    registry = ProfileRegistry(
        [Profile("one", "ONE", "claude", str(login), True), Profile("shell", "SHELL", "shell", None, False)],
        "one",
        home=home,
        source="file",
        which=lambda name: str(cli.path) if name == "claude" else None,
    )
    return SubscriptionCalls(registry, plans)


def until(check, seconds=15.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(0.01)
    raise AssertionError("it did not happen in time")


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def usage(five: float, week: float, age: float = 10.0) -> dict:
    return {"five_hour": {"used_percentage": five}, "seven_day": {"used_percentage": week}, "age_seconds": age}
