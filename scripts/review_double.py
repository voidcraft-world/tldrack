"""The `tldrack` CLI of a sealed dev rack whose reviewer and reflector are a test double, behind the bridge's real routes.

    python3 scripts/dev_rack.py start --tldrack "uv run --project bridge python scripts/review_double.py"

(from the root of the checkout). `tldrack up` in that rack starts its bridge through this file too, and so does a
restart of it. One client answers a review and a lesson's reflection: the bridge launches both the same way, with the same
login (`main.py` `lesson_setup`), and the packet says which it is. What is real: the routes and their guards, the evidence, the store, the findings, the launch in its own
process with a deadline and a cancel, the answer's validation. What is not: the client is the script this file writes, its
login and its plan's use are invented, and it runs with no sandbox and no canary, because it is not the program those hold. It starts no model
and opens no connection. **It proves the transport, never what a model would find.**

WHY A NORMAL BRIDGE CANNOT DO THIS. The package holds no switch for it: no flag, no setting, no variable, no test client.
`tldrack.main.bridge_review_setup` hands over the operator's own login or none, and only this file replaces it, in its own
process. The switches stay the rack's: a test sets `adversarial_review` or `lead_lessons` on, as an operator does. And this
file runs only inside the seal (`sealed_root`): the bridge directories in its environment are the ones of a rack that
`scripts/dev_rack.py` recorded, on the ports of that record, which are never the live ones.

WHAT A TEST CONTROLS, in `<root>/review-double/`:

- `packets/<session id>.json` appears with exactly what the client was sent, once per launch;
- `hold`, while it exists, keeps the client waiting after that: time for a cancel, a close or a restart, or for the
  test to read the packet and write its answer with the packet's own ids;
- `answer.json` is the answer (`review_answer_schema` of schemas/src/reviews.ts, `lesson_answer_schema` of
  schemas/src/lessons.ts, or anything a test wants refused). Absent, a review is clean, every claim held by the first piece
  of evidence, and a run teaches nothing (`none`);
- `unavailable`, while it exists, takes the login away: the capability is `no_login`, as on a normal bridge.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dev_rack  # noqa: E402 — a sibling script, importable once its directory is

FOLDER = "review-double"
#: A subscription token's shape, and nobody's: spelled in parts for the scan that looks for real ones.
INVENTED_TOKEN = "sk-" + "ant-oat01-" + "invented" * 4

CLIENT = """\
#!{python}
import json, os, sys, time

if sys.argv[1:] == ["--version"]:
    print({version!r} + " (Claude Code)")
    sys.exit()
here = {here!r}
packet = json.loads(sys.stdin.buffer.read())
name = os.path.join(here, "packets", sys.argv[sys.argv.index("--session-id") + 1] + ".json")
with open(name + ".part", "w", encoding="utf-8") as file:
    json.dump(packet, file)
os.replace(name + ".part", name)
while os.path.exists(os.path.join(here, "hold")):
    time.sleep(0.02)
try:
    with open(os.path.join(here, "answer.json"), encoding="utf-8") as file:
        answer = json.load(file)
except FileNotFoundError:
    read = [packet["evidence"][0]["id"]]
    looked = "A test double looked"
    if "tasks" in packet:
        held = [dict(task=task["id"], verdict="held", checked=looked, evidence=read) for task in packet["tasks"]]
        answer = dict(coverage=held, concerns=[])
    else:
        tried = [dict(what="What the run did", verdict="no_effect", why=looked, evidence=read)]
        answer = dict(tried=tried, none=dict(reason=looked + " and found nothing new"))
plan = dict(status="allowed", isUsingOverage=False, unifiedWindows=dict())
usage = dict(input_tokens=1, cache_read_input_tokens=0, output_tokens=1)
for event in (
    dict(type="system", subtype="init", apiKeySource="none", model="claude-opus-5-6", tools=["StructuredOutput"], mcp_servers=[]),
    dict(type="rate_limit_event", rate_limit_info=plan),
    dict(type="result", subtype="success", is_error=False, num_turns=1, duration_ms=1, total_cost_usd=0.0, usage=usage,
         structured_output=answer),
):
    print(json.dumps(event), flush=True)
"""


def sealed_root(environ: dict[str, str]) -> Path:
    """The root of the sealed rack this environment is inside, or RackError. The record is dev_rack.py's, and every
    directory and port must be the ones it makes for that root."""
    config = environ.get("TLDRACK_CONFIG_DIR")
    if not config:
        raise dev_rack.RackError("a review double runs only inside a sealed dev rack (scripts/dev_rack.py)")
    rack = next((dev_rack.Rack.load(root) for root in Path(config).parents if (root / dev_rack.RECORD_FILE).is_file()), None)
    if rack is None:
        raise dev_rack.RackError(f"{config} belongs to no sealed dev rack: no {dev_rack.RECORD_FILE} above it")
    dev_rack.refuse_live_ports(rack.port, rack.status_port)
    wanted = {name: str(path) for name, path in dev_rack.sealed_dirs(Path(rack.root)).items()}
    wanted |= {"TLDRACK_PORT": str(rack.port), "TLDRACK_STATUS_PORT": str(rack.status_port)}
    unsealed = sorted(name for name, value in wanted.items() if environ.get(name) != value)
    if unsealed:
        raise dev_rack.RackError(f"not inside the seal of {rack.root}: {', '.join(unsealed)}")
    return Path(rack.root)


def refuse_other_ports(argv: list[str], environ: dict[str, str]) -> None:
    """A port named on the command line is the seal's too: the CLI believes it over the environment."""
    for flag, name in (("--port", "TLDRACK_PORT"), ("--status-port", "TLDRACK_STATUS_PORT")):
        given = [(arg.partition("="), after) for arg, after in zip(argv, [*argv[1:], ""], strict=True)]
        named = [value if equals else after for (said, equals, value), after in given if said == flag]
        if any(value != environ[name] for value in named):
            raise dev_rack.RackError(f"{flag} is not this sealed rack's {environ[name]}")


class NoSandbox:
    """The double is not a program to hold in: this file wrote it."""

    def available(self) -> bool:
        return True

    def argv(self, client: str, scratch: str, port: int) -> list[str]:
        return [client]


def double_setup(root: Path, plans: Any) -> Any:
    """The `ReviewSetup` of the double at `root`, its client written on the way."""
    from tldrack.reviewer import PROVEN_CLIENTS, ReviewLogin, ReviewSetup
    from tldrack.usage import USAGE_WINDOWS

    here = root / FOLDER
    (here / "packets").mkdir(parents=True, exist_ok=True)
    client = here / "claude"
    text = CLIENT.format(python=sys.executable, version=PROVEN_CLIENTS[0], here=str(here))
    if not client.exists() or client.read_text(encoding="utf-8") != text:
        part = client.with_suffix(".part")
        part.write_text(text, encoding="utf-8")
        part.chmod(0o700)
        part.replace(client)
    return ReviewSetup(
        client=str(client),
        login=None if (here / "unavailable").exists() else ReviewLogin("review-double", INVENTED_TOKEN),
        plans=plans,
        usage=lambda _account: {**{name: {"used_percentage": 1.0} for name in USAGE_WINDOWS}, "age_seconds": 0.0},
        isolation=NoSandbox(),
        canary=lambda _isolation: True,
    )


def main() -> None:
    environ = dict(os.environ)
    try:
        root = sealed_root(environ)
        refuse_other_ports(sys.argv[1:], environ)
    except dev_rack.RackError as refused:
        sys.exit(f"review-double: {refused}")
    from tldrack import ensure
    from tldrack import main as bridge

    real_argv = ensure.bridge_argv

    def bridge_argv(python: str, *rest: Any) -> list[str]:
        """`up` starts the bridge through this file, with the arguments it would have had."""
        _python, _dash_m, _module, *given = real_argv(python, *rest)
        return [python, str(Path(__file__).resolve()), *given]

    ensure.bridge_argv = bridge_argv
    # The worktree plugin lists the trees under its own root alone, and that is in the operator's home unless it is named.
    os.environ["WORKTREE_ROOT"] = str(root / "trees")
    bridge.bridge_review_setup = lambda _profiles, plans, _usage: double_setup(root, plans)
    bridge.main()


if __name__ == "__main__":
    main()
