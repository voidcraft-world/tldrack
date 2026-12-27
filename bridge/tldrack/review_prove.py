"""Proving that a new Claude Code release is held as the last one was: what `tldrack review prove` runs.

WHY IT EXISTS. Claude Code updates itself, and a release nobody proved is refused (`client_version`). The operator chose to
prove one on their own machine, with one command, instead of waiting for a pull request.

IN THIS ORDER, AND NOTHING IS RECORDED UNLESS ALL OF IT HOLDS. The sandbox's canary. The client says its release inside the
sandbox, and it is the one the operator was asked about. One call, by `sandboxed_call.py` `run_call` with every check any
call has: a right answer, no tool offered beyond `ANSWER_TOOLS`, the subscription as the payer. Then the client's file is
still the one that was hashed before the first of these. The call is held to that digest too, so the proof and the record are
of one file.

THE ONE CALL TO AN UNPROVEN CLIENT. It carries invented text and the review login, and nothing of the operator's work. The
sandbox is the same as for every call. A release that does not pass is not used: the profile is never loosened for it.

IT IS THE OPERATOR'S. It spends on their plan and adds to what may read their work, so no agent runs it, as for
`tldrack review login`. The switch of reviews has no say: the answer to the command's question is the consent to this call.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from tldrack.review_clients import (
    CLIENT_VERSION_RE,
    ClientsRefused,
    ProvenClient,
    file_digest,
    read_clients,
    record_client,
)
from tldrack.review_sandbox import Isolation, Seatbelt
from tldrack.sandboxed_call import (
    PROVEN_CLIENTS,
    AnswerRefused,
    CallKind,
    CallLimits,
    CallSetup,
    client_version,
    is_proven,
    run_call,
)

PROVE_MODEL = "haiku"
PROVE_LIMITS = CallLimits(seconds=90, turns=3, list_usd=0.40)
_NOTE, _WORD = "The green kettle is on the shelf.", "kettle"
PROVE_CALL = CallKind(
    "The input is a JSON object with one note. Give the thing the note is about, in one lowercase word without its color.",
    {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"], "additionalProperties": False},
    "reviews",
)

#: Why a release was not proven, by a call's reason. `sandboxed_call.py` owns when each is given.
_WHY = {
    "platform": "the sandbox: this machine has none the rack trusts, or its room could not be made",
    "canary_failed": "the canary: the sandbox did not hold",
    "client_version": "the release: the client did not say the same one in the sandbox, or its file changed",
    "login_refused": "the login: its file is refused (`tldrack review status` says why)",
    "no_login": "the login: there is none. Run `claude setup-token`, then `tldrack review login`",
    "not_subscription": "the payer: it is not a subscription",
    "plan_window": "the plan: it is at its limit, or the call was past it",
    "plan_unknown": "the plan: there is no recent reading of it, as right after its five-hour window resets. Send a message in a "
    "rack session on that Claude profile (`tldrack review status` names it), then try again. If its plan has no "
    'five-hour window at all, say so with `"five_hour_limit": false` on the profile in profiles.json',
    "invalid_answer": "the answer: it was wrong, or the model asked for a tool",
    "no_answer": "the answer: there was none",
    "limit_reached": "the answer: the call used all it may use first",
    "timeout": "the answer: none came in time",
    "output_too_large": "the answer: the client printed too much",
    "client_error": "the client: it failed, or said something the rack cannot read",
}
_TOOLS = "the tools: the client offered the model one it must not have"


@dataclass(frozen=True)
class Installed:
    """The client as it is found now. `version` is empty when it does not say one. `refused` is why the file of recorded
    releases is not used, which is told only of a release that needs it."""

    version: str
    proven: bool
    refused: str | None = None


def installed_client(
    client: str | None,
    isolation: Isolation | None = None,
    ask_version: Callable[[Isolation, str], str] = client_version,
) -> Installed | None:
    """What `status`, `doctor` and `prove` name. None: there is no client. It is asked inside the sandbox, without a login."""
    if client is None:
        return None
    isolation = Seatbelt() if isolation is None else isolation
    path = os.path.realpath(client)
    version = ask_version(isolation, path) if isolation.available() else ""
    if CLIENT_VERSION_RE.fullmatch(version) is None:
        return Installed("", False)
    refused = None
    if version not in PROVEN_CLIENTS:
        try:
            read_clients()
        except ClientsRefused as why:
            refused = str(why)
    return Installed(version, is_proven(path, version), refused)


@dataclass(frozen=True)
class Proof:
    """`failed` is the check that did not hold, for a person; None exactly when the release was recorded."""

    failed: str | None
    sent: bool = False
    list_usd: float | None = None


def why_not(reason: str | None) -> str:
    return _WHY.get(reason or "", _WHY["client_error"])


def prove_client(setup: CallSetup, version: str) -> Proof:
    """Prove the release the operator was asked about, and record it. Raises ClientsRefused and OSError when it held and
    could not be recorded."""
    if setup.client is None:
        return Proof(why_not("client_version"))
    client = os.path.realpath(setup.client)
    try:
        digest = file_digest(client)
    except OSError:
        return Proof(why_not("client_version"))

    def same(path: str, said: str) -> bool:
        try:
            return (path, said) == (client, version) and file_digest(path) == digest
        except OSError:
            return False

    # run_call asks for the canary and then the release, in that order, before anything is sent.
    run = run_call(
        PROVE_CALL,
        json.dumps({"note": _NOTE}).encode(),
        _right_answer,
        PROVE_MODEL,
        replace(setup, client=client, proven=same),
        on=lambda: True,
        limits=PROVE_LIMITS,
        session_id=str(uuid.uuid4()),
    )
    used = run.usage["list_usd"] if run.usage is not None else None
    if run.tools_held is False and run.reason == "client_error":  # whose bill it was comes first, as in run_call
        return Proof(_TOOLS, run.sent, used)
    if run.answer is None or run.tools_held is not True:
        return Proof(why_not(run.reason), run.sent, used)
    if not same(client, version):
        return Proof(why_not("client_version"), run.sent, used)
    record_client(ProvenClient(version, digest, int(setup.clock())))
    return Proof(None, run.sent, used)


def _right_answer(answer: Any) -> str:
    if not isinstance(answer, dict) or answer.keys() != {"word"} or answer["word"] != _WORD:
        raise AnswerRefused("the word the note is about")
    return _WORD
