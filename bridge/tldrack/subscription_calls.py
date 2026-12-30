"""How a plugin asks Claude something in the background: on the operator's subscription, with room to spare, or not at all.

A plugin cannot import the host, so what it gets is one object on its context (`plugin_context.py` `subscription_calls`):
`missing` (can this machine do it), `room` (which account, now), `ask` (one call) and `scrub`. Its one user is the Laya
plugin's Opus voter (`plugins/laya/laya_bridge/opus_votes.py`), which decides when to ask, how often and what about.

NOTHING HERE IS NEW ABOUT THE BILL. The call is `claude_cli.run_agent`: its three gates prove whose bill it is before and
after. The recipe is `headless.py`'s: no tool, no MCP server, no settings file and so no hook, no saved session, from an empty
directory. The accounts are `claude_cli.subscription_profiles`, freest first as AUTO ranks them. The readings of how full a
plan is are `review_plan.plan_room`'s.

WHAT IS ADDED FOR WORK NOBODY WAITS FOR.
- The caller's own `stops`, far below the plan's limit, so the operator's work always comes first.
- `on`, the caller's switch: asked right before the client starts and several times a second while it runs. A no ends the
  client's whole process group and the call says `stopped`.
- `sending`, called once just before the client starts: whoever counts calls counts there. What it raises is its own, and then
  nothing was sent.
- The login is asked again before each call, not taken from the minute's cache.
- An answer from a session that offered its model a tool or a server is refused.

ERRORS ARE CODES (`CODES`). The text a call was about can come back in the client's own error, so none of it is passed on.
`plan_limit` carries `until`, when the window that refused resets (None: it did not say).
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from collections.abc import Callable, Collection, Mapping
from contextlib import suppress
from typing import Any

from voidcraft_world_bridge.local_llm.agents import AgentRefused

from tldrack import headless, rack_stats
from tldrack.claude_cli import (
    CALL_TIMEOUT_SECONDS,
    PLAN_STOP_UTILIZATION,
    PlanLedger,
    parse_stream,
    run_agent,
    subscription_profiles,
)
from tldrack.profiles import ProfileRegistry, claude_five_hour_limit
from tldrack.review_evidence import scrub
from tldrack.review_plan import Usage, plan_room
from tldrack.sandboxed_call import tools_held

#: `ask`'s ways to end without an answer: `stopped` by the caller's switch, the plan's limit, a call that ran past the plan,
#: one that was not on the subscription, a login that could not be checked, no client, no answer in time, a session with a
#: tool, and any other error of the client's.
CODES = (
    "stopped",
    "plan_limit",
    "plan_overage",
    "not_subscription",
    "login_unknown",
    "cli_missing",
    "timeout",
    "tools_offered",
    "agent_error",
)
#: Between two looks at the switch while a call runs, and how long the client gets to end before it is killed.
LOOK_S = 0.2
END_S = 2.0


class CallStopped(Exception):
    """The caller's switch went off. `sent`: whether the client had started."""

    def __init__(self, sent: bool) -> None:
        super().__init__()
        self.sent = sent


def _end(proc: subprocess.Popen[str]) -> None:
    """End the client and whatever it started, which share its process group."""
    for sign in (signal.SIGTERM, signal.SIGKILL):
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, sign)
        with suppress(subprocess.TimeoutExpired):
            proc.wait(END_S)
    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        with suppress(OSError, ValueError):
            if pipe is not None:
                pipe.close()


class _Watched:
    """`subprocess.run` as `run_agent` calls it, for a process that ends when `on` says no. Keeps what it printed."""

    def __init__(self, on: Callable[[], bool], sending: Callable[[], None]) -> None:
        self._on, self._sending = on, sending
        self.stdout = ""

    def __call__(
        self, argv: list[str], *, input: str, timeout: float, cwd: str, env: Mapping[str, str], **_as_text: Any
    ) -> subprocess.CompletedProcess[str]:
        if not self._on():
            raise CallStopped(sent=False)
        self._sending()
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=cwd,
            env={**env, **headless.CLIENT_ENV},
            start_new_session=True,
        )
        until, prompt = time.monotonic() + timeout, input
        try:
            while True:
                try:
                    out, err = proc.communicate(prompt or None, timeout=LOOK_S)
                    break
                except subprocess.TimeoutExpired:
                    prompt = ""  # it is being written: a second `communicate` takes none
                if not self._on():
                    raise CallStopped(sent=True)
                if time.monotonic() >= until:
                    raise subprocess.TimeoutExpired(argv, timeout)
        finally:
            _end(proc)
        self.stdout = out
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)


class SubscriptionCalls:
    """What the plugins' context carries. They are built before the store of the sessions' usage readings, so that is bound
    later (`main.py` `start_status_server`); until then only what a call brought back is known."""

    def __init__(self, profiles: ProfileRegistry | None, plans: PlanLedger, *, clock: Callable[[], float] = time.time) -> None:
        self._profiles, self._plans, self._clock = profiles, plans, clock
        self._usage: Usage = lambda _account: None

    def bind(self, usage: Usage) -> None:
        self._usage = usage

    @staticmethod
    def scrub(text: str) -> str:
        """`text` without what looks like a credential: owned by `review_evidence.py` — see the note there."""
        return scrub(text)

    def missing(self) -> str | None:
        """Why no call can be made on this machine, None when one may. It starts no program, so a login nobody has asked
        about yet is no reason."""
        profiles = self._profiles
        found = [] if profiles is None else [each for each in profiles.ids() if profiles.kind_of(each) == "claude"]
        if profiles is None or not any(profiles.cli_found(each) for each in found):
            return "Claude Code is not installed here"
        known = [profiles.billing_seen(each) for each in found]
        return None if None in known or "subscription" in known else "No Claude subscription is signed in here"

    def room(self, stops: Mapping[str, float], resting: Collection[str] = ()) -> dict[str, Any]:
        """`{profile, reason, full}`: the freest account with room, `reason` None. Else the account and reason to wait for:
        `plan_unknown` (nobody has read its plan lately), `plan_window` (`full` is `{window: part used}`, empty when only its
        last call said so) or `no_subscription`. `resting`: accounts the caller knows to be at their limit. It can start the
        client to ask who is signed in."""
        profiles = self._profiles
        waits: dict[str, Any] = {"profile": None, "reason": "no_subscription", "full": {}}
        for account in subscription_profiles(profiles) if profiles is not None else ():
            if profiles is None or account is None or profiles.launch_refusal(account) is not None:
                continue
            found: dict[str, Any] = {"profile": account, "reason": "plan_window", "full": {}}
            if account not in resting:
                room = plan_room(
                    account,
                    self._plans,
                    self._usage,
                    self._clock(),
                    lambda each: claude_five_hour_limit(profiles, each),
                    stops,
                )
                found |= {"reason": room.reason, "full": dict(room.full)}
            if found["reason"] is None:
                return found
            better = waits["profile"] is None or (found["reason"] == "plan_unknown" and waits["reason"] != "plan_unknown")
            waits = found if better else waits
        return waits

    def ask(
        self,
        *,
        profile: str,
        feature: str,
        model: str,
        system_prompt: str,
        prompt: str,
        schema: Mapping[str, Any],
        max_tokens: int,
        budget_usd: float,
        on: Callable[[], bool],
        sending: Callable[[], None],
        timeout: float = CALL_TIMEOUT_SECONDS,
    ) -> dict[str, Any]:
        """One call, start to end, on the calling thread: `{code: None, text, model}`, or `{code, until}` with one of CODES."""
        if self._profiles is None:
            return {"code": "cli_missing", "until": None}
        if not on():
            return {"code": "stopped", "until": None}
        login = self._profiles.auth_info(profile, fresh=True) or {}
        if login.get("billing") == "unknown" and login.get("signed_in") is None:
            return {"code": "login_unknown", "until": None}
        request = {
            "agent": {"profile": profile, "budget_usd": budget_usd, "feature": feature},
            "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": prompt}],
            "model": model,
            "format": dict(schema),
            "max_tokens": max_tokens,
        }
        watched, began = _Watched(on, sending), self._clock()
        try:
            answer = run_agent(request, self._profiles, self._plans, run=watched, clock=self._clock, timeout=timeout)
        except CallStopped as stopped:
            if stopped.sent:
                rack_stats.note(rack_stats.read_result(feature, profile, model, None))
            return {"code": "stopped", "until": None}
        except AgentRefused as refused:
            return self._refused(profile, refused.code, began)
        if tools_held(parse_stream(watched.stdout)["init"] or {}) is not True:
            return {"code": "tools_offered", "until": None}
        return {"code": None, "text": answer["text"], "model": answer["model"]}

    def _refused(self, profile: str, code: str, began: float) -> dict[str, Any]:
        """`run_agent`'s refusal as one of CODES. The client says that a plan is at its limit as an error like any other: its
        rate-limit event tells, when it is this call's."""
        read_at, plan = self._plans.read_at(profile), self._plans.get(profile)
        said = plan if plan is not None and read_at is not None and read_at >= began else None
        if code == "agent_error" and said is not None and said["status"] == "rejected":
            code = "plan_limit"
        if code != "plan_limit":
            return {"code": code if code in CODES else "agent_error", "until": None}
        windows = [window for window in ((plan or {}).get(name) for name in ("five_hour", "seven_day")) if window]
        full = [each["resets_at"] for each in windows if (each["utilization"] or 0) >= PLAN_STOP_UTILIZATION]
        return {"code": code, "until": max((at for at in full if at is not None), default=None)}
