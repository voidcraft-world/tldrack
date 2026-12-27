"""One call to a model that can read what it is given, answer in one shape, and do nothing else.

A CALLER BRINGS WHAT IS ASKED, THIS MODULE HOW. A caller gives its `CallKind` (the instruction and the answer's schema), the
packet as bytes, a validator, its own switch and its limits. Everything that makes the call safe is here, once: the
capability, the room, the budget, the login's token, the deadline, the cancel, the reading of the stream, the plan ledger
and the checks on what came back. Its callers: `reviewer.py` and `lessons/reflector.py`. The process it runs in: owned by
`review_sandbox.py` — see the note there.

ONE PATH, NO FALLBACK. `run_call` asks `proven_client` again before each launch: the switch, the platform, the login, its
bill, the plan's room, the client's release and the canary. Any one missing ends the call with that reason and nothing sent.
There is no way to ask for a call without the sandbox. `claude_cli.run_agent` is not used, because it starts the client with
the operator's full access and takes plain text where a structured answer was asked for. Its models, limits and plan
readings are.

EACH CALLER HAS ITS OWN SWITCH. `on` has no default and is no part of `CallSetup`, so one caller's setup never carries
another's consent. It is asked with the rest of the capability and once more just before the client starts.

THE PACKET IS DATA. The instruction is on the command line, which other programs can read, and it is written before any
packet exists: `CallKind` is a constant of its caller, and no word of a packet ever goes in one. The packet goes in on stdin.
Whatever a text in it asks for, the model has no tool to do it with, and an answer from a session that offered or called one
is refused whole. What a packet must hold, and how large it may be, its caller checks before it asks.

ERRORS ARE CODES. A `CallRun` that failed carries a reason and no text: not the client's stderr, not its message, not the
answer that was refused. Nothing here logs.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from tldrack import headless, rack_stats
from tldrack.claude_cli import (
    CALL_TIMEOUT_SECONDS,
    MAX_TURN_BUDGET_USD,
    MODEL_ALIASES,
    MODEL_ID_RE,
    SUBSCRIPTION_KEY_SOURCE,
    PlanLedger,
    parse_stream,
    plan_of,
)
from tldrack.review_clients import recorded_client
from tldrack.review_plan import FiveHourLimit, Usage, nothing_said, plan_room
from tldrack.review_sandbox import Isolation, Room, Seatbelt, canary_holds
from tldrack.shared_memory import MEMORY_REV_MAX

T = TypeVar("T")

#: The releases a pull request proved to be held by the sandbox. The client updates itself, so a new one is
#: `client_version` until it is here or the operator proves it on this machine: owned by `review_prove.py` — see the note
#: there.
PROVEN_CLIENTS = ("2.1.355",)
#: What `claude setup-token` makes, on a subscription. An API key has another prefix, and is refused before it is used.
SUBSCRIPTION_TOKEN_RE = re.compile(r"sk-ant-oat[0-9]{2}-[A-Za-z0-9_-]{16,512}")
#: What the client lists under `--tools ""` with a schema: the way an answer comes back, and a name that does nothing.
ANSWER_TOOLS = frozenset({"StructuredOutput", "DeferredToolPlaceholder"})

CALL_STDOUT_MAX_BYTES = 1024 * 1024
CALL_STDERR_MAX_BYTES = 64 * 1024

_VERSION_SECONDS = 10
_VERSION_OUTPUT_MAX = 4 * 1024
_CLIENT_ENV = {
    "MAX_THINKING_TOKENS": "0",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "CLAUDE_CODE_MAX_RETRIES": "2",
}
_LIMIT_SUBTYPES = ("error_max_turns", "error_max_budget_usd")
_NO_ANSWER_SUBTYPES = ("error_max_structured_output_retries",)
_WINDOWS = ("five_hour", "seven_day")


# ── What the caller supplies ──────────────────────────────────────────────────────────────────────────────────────


class AnswerRefused(ValueError):
    """What a validator raises for an answer that does not hold. The message names a rule and never quotes the answer."""


@dataclass(frozen=True)
class CallKind:
    """What one kind of report asks, the same for every packet: a constant of the caller's module. `schema` is what the
    client holds the reply to, so a model can correct itself within its turns; the validator is the check that counts.
    `feature` is who asks, for the rack's own usage (`rack_stats.FEATURES`)."""

    instruction: str
    schema: Mapping[str, Any]
    feature: str


@dataclass(frozen=True)
class CallLimits:
    """The most one call can use. Lower is fine; past what any call may use is refused here."""

    seconds: int = CALL_TIMEOUT_SECONDS
    turns: int = headless.STRUCTURED_MAX_TURNS
    list_usd: float = MAX_TURN_BUDGET_USD
    stdout_bytes: int = CALL_STDOUT_MAX_BYTES
    stderr_bytes: int = CALL_STDERR_MAX_BYTES

    def __post_init__(self) -> None:
        if not (
            1 <= self.seconds <= CALL_TIMEOUT_SECONDS
            and 1 <= self.turns <= headless.STRUCTURED_MAX_TURNS
            and 0 < self.list_usd <= MAX_TURN_BUDGET_USD
            and 1 <= self.stdout_bytes <= CALL_STDOUT_MAX_BYTES
            and 1 <= self.stderr_bytes <= CALL_STDERR_MAX_BYTES
        ):
            raise ValueError("a call's limits are above zero and within what any call may use")


@dataclass(frozen=True)
class CallLogin:
    """The login a call runs on. `account` names its plan in the ledger: the launch profile it belongs to, so a call and
    that profile's others stop at the same window."""

    account: str
    token: str = field(repr=False)


def client_version(isolation: Isolation, client: str, make_room: Callable[[Isolation], Room] = Room) -> str:
    """What the client says it is, asked inside the sandbox and without the login. Empty when it does not say."""
    try:
        with make_room(isolation) as room:
            said = room.run(
                client, ["--version"], seconds=_VERSION_SECONDS, stdout_max=_VERSION_OUTPUT_MAX, stderr_max=_VERSION_OUTPUT_MAX
            )
    except OSError:
        return ""
    words = said.stdout.split() if said.stopped is None and said.code == 0 else []
    return words[0].decode("ascii", "replace") if words else ""


def is_proven(client: str, version: str) -> bool:
    """Whether the file at `client`, which says it is `version`, may be started with a packet."""
    return version in PROVEN_CLIENTS or recorded_client(client, version)


@dataclass(frozen=True)
class CallSetup:
    """What this machine calls with. `client` is the CLI as it was found, a link or not. `login_refused`: there is a login
    file, and it is not one to use. `plans` and `usage` are the two readings of how full the login's plan is
    (`review_plan.py`), and `five_hour_limit` is what its profile says of the plan. `proven` is asked of
    the file about to be launched; only `review_prove.py` brings another. The rest is what a test replaces."""

    client: str | None
    login: CallLogin | None = None
    login_refused: bool = False
    plans: PlanLedger = field(default_factory=PlanLedger)
    usage: Usage = lambda _account: None
    five_hour_limit: FiveHourLimit = nothing_said
    isolation: Isolation = field(default_factory=Seatbelt)
    canary: Callable[[Isolation], bool] = canary_holds
    clock: Callable[[], float] = time.time
    make_room: Callable[[Isolation], Room] = Room
    ask_version: Callable[[Isolation, str], str] = client_version
    proven: Callable[[str, str], bool] = is_proven


@dataclass(frozen=True)
class CallRun(Generic[T]):
    """How one call ended. `reason` is None exactly when `answer` is what the validator returned. `sent` is whether the
    client was started with the packet: only then can `usage` be anything, and None then means it is not known.
    `tools_held` is whether the client offered no tool beyond ANSWER_TOOLS; None when it did not say."""

    reason: str | None
    sent: bool
    usage: dict[str, Any] | None = None
    answer: T | None = None
    tools_held: bool | None = None


# ── Capability ────────────────────────────────────────────────────────────────────────────────────────────────────


def missing_part(setup: CallSetup) -> str | None:
    """Why nothing can be sent, of what can be told without starting a program, or None."""
    if not setup.isolation.available():
        return "platform"
    if setup.client is None:
        return "client_version"
    if setup.login_refused:
        return "login_refused"
    if setup.login is None:
        return "no_login"
    if SUBSCRIPTION_TOKEN_RE.fullmatch(setup.login.token) is None:
        return "not_subscription"
    return plan_room(setup.login.account, setup.plans, setup.usage, setup.clock(), setup.five_hour_limit).reason


def proven_client(setup: CallSetup, on: Callable[[], bool]) -> tuple[str | None, str]:
    """The client's real path and its release, or None and why nothing can be sent. What costs nothing is asked first."""
    if not on():
        return None, "off"
    missing = missing_part(setup)
    if missing is not None:
        return None, missing
    assert setup.client is not None  # missing_part: no client, nothing to send with
    if not setup.canary(setup.isolation):
        return None, "canary_failed"
    # Resolved once, and this path is what is launched: an update that moves the link does not change it.
    client = os.path.realpath(setup.client)
    version = setup.ask_version(setup.isolation, client)
    return (client, version) if setup.proven(client, version) else (None, "client_version")


# ── The launch ────────────────────────────────────────────────────────────────────────────────────────────────────


def run_call(
    kind: CallKind,
    packet: bytes,
    validate: Callable[[object], T],
    model: str,
    setup: CallSetup,
    *,
    on: Callable[[], bool],
    limits: CallLimits,
    session_id: str,
    on_sending: Callable[[], None] = lambda: None,
    cancel: threading.Event | None = None,
) -> CallRun[T]:
    """`_run_call`, whose note says what each argument is, and one row of the rack's own usage when anything was sent."""
    ended = _run_call(
        kind, packet, validate, model, setup, on=on, limits=limits, session_id=session_id, on_sending=on_sending, cancel=cancel
    )
    if ended.sent and setup.login is not None:
        rack_stats.note_used(kind.feature, setup.login.account, model, ended.usage, ok=ended.reason is None)
    return ended


def _run_call(
    kind: CallKind,
    packet: bytes,
    validate: Callable[[object], T],
    model: str,
    setup: CallSetup,
    *,
    on: Callable[[], bool],
    limits: CallLimits,
    session_id: str,
    on_sending: Callable[[], None] = lambda: None,
    cancel: threading.Event | None = None,
) -> CallRun[T]:
    """One call, start to end, on the calling thread. Every failure is a `CallRun` with its reason.

    `validate` gets the structured answer and returns what the caller keeps of it, or raises `AnswerRefused`. `model` is one
    of the client's aliases. `session_id` is a UUID the caller minted, so a hook that carries it can be told from a
    session's. `on` is the caller's own switch, asked and never remembered. `on_sending` is called once, just before the
    client is started with the packet: what it raises is the caller's own, and then nothing is sent. Set `cancel` from
    another thread to end the call; the client is gone when this returns."""
    if model not in MODEL_ALIASES:
        raise ValueError("a call's model is one of the client's aliases")
    if str(uuid.UUID(session_id)) != session_id:
        raise ValueError("a call's session id is a UUID")
    cancel = cancel or threading.Event()
    if cancel.is_set():
        return CallRun("cancelled", sent=False)
    client, found = proven_client(setup, on)
    if client is None:
        return CallRun(found, sent=False)
    login = setup.login
    assert login is not None  # proven_client: no login, no client
    args = headless.build_argv(
        client,
        system_prompt=kind.instruction,
        model=model,
        budget_usd=limits.list_usd,
        json_schema=kind.schema,
        stream=True,
        max_turns=limits.turns,
    )[1:]
    try:
        room = setup.make_room(setup.isolation)
    except OSError:
        return CallRun("platform", sent=False)
    with room:
        if cancel.is_set():
            return CallRun("cancelled", sent=False)
        if not on():
            return CallRun("off", sent=False)  # switched off since: the canary takes a moment
        on_sending()
        ended = room.run(
            client,
            [*args, "--session-id", session_id],
            stdin=packet,
            env={**_CLIENT_ENV, "CLAUDE_CODE_OAUTH_TOKEN": login.token},
            seconds=limits.seconds,
            stdout_max=limits.stdout_bytes,
            stderr_max=limits.stderr_bytes,
            cancel=cancel,
        )
    try:
        events = _read_events(ended.stdout)
    except (ValueError, RecursionError, OverflowError):
        # Not UTF-8, or nested or sized to break the reader. A stop the bridge made cuts a line short, and says more.
        return CallRun(_stop_reason(ended.stopped) or "client_error", sent=True)
    setup.plans.set(login.account, events.plan)
    reason = _stop_reason(ended.stopped) or events.refusal(ended.code)
    if login.token.encode() in ended.stdout:
        # Any text of its answer may hold the token, the model's name in `usage` too. So nothing it said is passed on.
        return CallRun(reason or "invalid_answer", sent=True)
    if reason is not None or events.usage is None:
        return CallRun(reason or "client_error", sent=True, usage=events.usage, tools_held=events.tools_held)
    try:
        answer = validate(events.answer)
    except AnswerRefused:
        return CallRun("invalid_answer", sent=True, usage=events.usage, tools_held=events.tools_held)
    return CallRun(None, sent=True, usage=events.usage, answer=answer, tools_held=events.tools_held)


def _stop_reason(stopped: str | None) -> str | None:
    return "client_error" if stopped == "not_started" else stopped


# ── What came back ────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Events:
    init: Mapping[str, Any]
    result: Mapping[str, Any] | None
    plan: dict[str, Any] | None
    usage: dict[str, Any] | None
    called: frozenset[str]

    @property
    def answer(self) -> object:
        return self.result.get("structured_output") if self.result is not None else None

    @property
    def tools_held(self) -> bool | None:
        """Whether the client offered the model no tool beyond ANSWER_TOOLS and no server. None when it never said."""
        if not self.init:
            return None
        tools = self.init.get("tools")
        named = isinstance(tools, list) and all(isinstance(tool, str) and tool in ANSWER_TOOLS for tool in tools)
        return named and not self.init.get("mcp_servers")

    def refusal(self, code: int | None) -> str | None:
        """Why there is no answer to check, or None. Whose bill it was comes first, then what the client was."""
        if self.init and self.init.get("apiKeySource") != SUBSCRIPTION_KEY_SOURCE:
            return "not_subscription"
        if self.plan is not None and self.plan["overage"]:
            return "plan_window"
        if not self.init or self.result is None:
            return "client_error"
        if not self.tools_held:
            return "client_error"  # not the client that was proven
        subtype = self.result.get("subtype")
        if subtype in _LIMIT_SUBTYPES:
            return "limit_reached"
        if subtype in _NO_ANSWER_SUBTYPES:
            return "no_answer"
        if code != 0 or self.result.get("is_error") is not False:
            return "plan_window" if self.plan is not None and self.plan["status"] == "rejected" else "client_error"
        if not self.called <= ANSWER_TOOLS:
            return "invalid_answer"  # refused by the client, but its author was doing something else than what was asked
        return "no_answer" if self.answer is None else None


def _read_events(stdout: bytes) -> _Events:
    """The client's `stream-json`. Raises ValueError, RecursionError or OverflowError on output made to break a reader."""
    text = stdout.decode("utf-8")
    parsed = parse_stream(text)
    init, result = parsed["init"] or {}, parsed["result"]
    plan = _finite(plan_of(parsed["rate_limit"]))
    return _Events(init, result, plan, _usage(init, result, plan), _called_tools(text))


def _called_tools(text: str) -> frozenset[str]:
    """Every tool the model asked for, whether or not the client had it. A call with no name counts as an empty one."""
    names = set()
    for line in text.split("\n"):  # as parse_stream does
        if '"tool_use"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        message = event.get("message") if isinstance(event, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else ():
            if isinstance(block, dict) and block.get("type") == "tool_use":
                name = block.get("name")
                names.add(name if isinstance(name, str) else "")
    return frozenset(names)


def _usage(init: Mapping[str, Any], result: Mapping[str, Any] | None, plan: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """What the call says it used, or None when it does not say enough to be shown."""
    if result is None:
        return None
    # A model id can end in the client's own note of a longer context, in brackets.
    model = re.sub(r"\[[^\]]*\]$", "", str(init.get("model")))
    used = result.get("usage")
    if MODEL_ID_RE.fullmatch(model) is None or not isinstance(used, dict):
        return None
    cost = result.get("total_cost_usd")
    windows = {name: plan[name]["utilization"] for name in _WINDOWS} if plan is not None else None
    # The structured answer is counted as a turn of its own: owned by claude_cli.py `read_answer`.
    turns = _whole(result.get("num_turns")) - int(result.get("structured_output") is not None)
    return {
        "model": model,
        "input_tokens": min(
            MEMORY_REV_MAX,
            sum(_whole(used.get(name)) for name in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
        ),
        "output_tokens": _whole(used.get("output_tokens")),
        "turns": max(1, turns),
        "duration_ms": _whole(result.get("duration_ms")),
        "list_usd": _measure(cost),
        "plan": windows,
    }


def _finite(plan: dict[str, Any] | None) -> dict[str, Any] | None:
    """The plan reading with only numbers a later `plan_block` can compare: the ledger keeps it for the next launch."""
    if plan is not None:
        for name in _WINDOWS:
            plan[name]["utilization"] = _measure(plan[name]["utilization"])
    return plan


def _whole(value: object) -> int:
    return min(MEMORY_REV_MAX, max(0, int(value))) if isinstance(value, (int, float)) else 0


def _measure(value: object) -> float | None:
    """A finite number from 0 up, or None: not reported, which is never zero."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if 0 <= number < float("inf") else None
