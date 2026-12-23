"""Two real reviews of invented code, round two: does a model find what was planted, and does it leave clean work alone?

    uv run --project bridge python scripts/review_trial.py          # what it would send and spend; sends nothing
    uv run --project bridge python scripts/review_trial.py --send   # at most two calls, on the operator's plan

The cases and the score: owned by `scripts/review_cases.py` — see the note there. Each goes through the bridge's own
`run_review`, with its sandbox, its checks and the operator's login, and only while Adversarial review is on in Settings:
this file switches nothing on. Nothing of the operator's work is read or sent.

ROUND TWO. The first round's two calls are made. Its reviewer saw that a claimed change was not in the evidence and could not
say so, for nothing told it that the list was complete. This round sends the same planted case with that fact in it
(`changed_files`), and a clean case whose every claim the evidence backs. The first round's folder, `<state>/review-trial/`, is
never opened here. A third round would be a change of this file.

TWO CALLS, EVER. `<state>/review-trial-2/call-1.json` and `call-2.json` are the only two there can be. Each is made just
before its call is sent and refuses to be made twice, so two of this script cannot send one call twice, and a crash
between the send and the answer leaves a call that counts as made. It is never sent again. There is no retry, and no flag
for one.

THE PLAN IS READ FIRST. As in the bridge, no recent reading of how full it is means no call (`review_plan.py`): this process
reads what the profile's sessions in the rack reported, and before the second call also what the first was told. The
result says which reading let each one go.

THE FIRST DECIDES THE SECOND. The second is sent only when the first's own answer shows that the subscription paid
(`billing`) and its price stayed under the limit. What decided is in the result.

WHAT IT PRINTS is words of its own and numbers it formatted (`closed`, `line_of`). What the client wrote, its model's name
too, is in the result file alone.

A MISS IS A RESULT. A review that ran and found too little is a failed quality check, and is reported as one: exit 1. The
result, with both answers, is `<state>/review-trial-2/result.json`. Exit 2 is a trial that sent nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from review_cases import CASES, CLEAN, PLANTED, false_alarms, missed_by  # noqa: E402 — a sibling script

if TYPE_CHECKING:
    from tldrack.reviewer import ReviewRun, ReviewSetup

MODEL = "opus"
#: At list price, for one call. The operator approved this much, twice.
LIST_USD = 0.40
ORDER = (PLANTED, CLEAN)
#: This round's own, under the state directory.
FOLDER = "review-trial-2"
#: How a run can end once the reviewer has checked whose bill it was (`sandboxed_call.py` `_Events.refusal`).
BILL_WAS_READ = (None, "missing_proof", "limit_reached", "no_answer", "invalid_answer")

Json = dict[str, Any]


class AlreadySent(Exception):
    """Another run of this script made this call."""


#: Why the second call is not sent, by the word the result keeps. The first is no reason to stop.
STOP_WORDS = {
    "subscription": "the key source is the subscription's, with no overage and a plan reading",
    "key_source": "the key source is missing, or is not the subscription's",
    "overage": "the plan was in overage, or refused the call",
    "ended_early": "the call ended before its key source was read",
    "no_plan_reading": "the plan reading is missing",
    "over_price": f"it cost over {LIST_USD:.2f} USD",
    "unknown": "the record does not say why",
}
MISSES = ("missed task", "weak test")


def closed(word: object, words: Iterable[str]) -> str:
    """The one of `words` that `word` is, or `unknown`: never the text that was given."""
    return next((known for known in words if known == word), "unknown")


def billing(run: ReviewRun) -> str:
    """Whose bill the answer shows, as a key of STOP_WORDS: `subscription`, or the reading that does not show it."""
    if run.reason == "not_subscription":
        return "key_source"
    if run.reason == "plan_window":
        return "overage"
    if run.reason not in BILL_WAS_READ:
        return "ended_early"
    windows = (run.usage or {}).get("plan") or {}
    return "no_plan_reading" if all(used is None for used in windows.values()) else "subscription"


def scored(name: str, run: ReviewRun) -> Json:
    """One case, as the result file has it."""
    decided_by = billing(run)
    subscription = decided_by == "subscription"
    usage = run.usage or {}
    price = usage.get("list_usd")
    missed = sorted(missed_by(run.report)) if run.report is not None and name == PLANTED else []
    alarms = false_alarms(run.report) if run.report is not None else None
    over = price is not None and price > LIST_USD
    return {
        "state": run.state,
        "reason": run.reason,
        # No report is no answer to the question, so nothing is said to be found or missed.
        "found_all": None if run.report is None else not missed,
        "missed": missed,
        "false_alarms": alarms,
        "unproven": run.counts["unproven"] if run.counts is not None else None,
        "passed": run.state == "complete" and not missed and alarms == 0,
        "list_usd": price,
        "plan": usage.get("plan"),
        "model": usage.get("model"),
        "billing": {"subscription": subscription, "decided_by": decided_by},
        "goes_on": subscription and not over,
        "stopped_by": None if subscription and not over else decided_by if not subscription else "over_price",
        "report": run.report,
    }


# ── The record ────────────────────────────────────────────────────────────────────────────────────────────────


def call_file(folder: Path, number: int) -> Path:
    return folder / f"call-{number}.json"


def _keep(path: Path, body: Json, *, new: bool) -> None:
    """Write it whole and to the disk. `new`: only if there is none, or AlreadySent."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = path if new else path.with_suffix(".part")
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | (os.O_EXCL if new else os.O_TRUNC), 0o600)
    except FileExistsError:
        raise AlreadySent(path.name) from None
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(body, file, indent=2, ensure_ascii=False)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())
    if not new:
        os.replace(target, path)
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def kept(folder: Path, number: int) -> Json | None:
    """What is kept of a call: None when it was never sent. A record that cannot be read is a call that was."""
    try:
        body = json.loads(call_file(folder, number).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        body = None
    return {"case": ORDER[number - 1], "result": None, **(body if isinstance(body, dict) else {})}


# ── The trial ─────────────────────────────────────────────────────────────────────────────────────────────────


def send(folder: Path, setup: ReviewSetup, say: Callable[[str], None] = print) -> int:
    """Send what was never sent, as far as the readings allow, and write the result. The exit code."""
    from tldrack.review_store import REVIEW_INCOMPLETE_REASONS
    from tldrack.reviewer import review_capability, run_review

    sent = 0
    for number, name in enumerate(ORDER, 1):
        before = kept(folder, number)
        if before is None:
            can = review_capability(setup)
            if can["state"] != "available":
                say(
                    f"Not sent: this machine cannot review now ({closed(can['reason'], REVIEW_INCOMPLETE_REASONS)}). {plan_line(setup)}"
                )
                break
            record = {
                "case": name,
                "sent_at": time.time(),
                "client_version": can["client_version"],
                "plan_reading": plan_line(setup),
                "result": None,
            }

            def sending(number: int = number, record: Json = record) -> None:
                _keep(call_file(folder, number), record, new=True)

            say(f"{name}: asking {MODEL}. {plan_line(setup)}")
            started = time.monotonic()
            try:
                run = run_review(CASES[name]["packet"], MODEL, setup, session_id=str(uuid.uuid4()), on_sending=sending)
            except AlreadySent:
                say(f"{name}: another run of this script is sending it. Nothing more is sent here.")
                break
            if not run.sent:
                say(f"Not sent: {closed(run.reason, REVIEW_INCOMPLETE_REASONS)}.")
                break
            sent += 1
            before = {**record, "seconds": round(time.monotonic() - started, 1), "result": scored(name, run)}
            _keep(call_file(folder, number), before, new=False)
        result = before["result"]
        if result is None:
            say(f"{name}: sent before, and its answer was never kept. It may have been charged, so it is not sent again.")
            break
        if not result["goes_on"]:
            if number < len(ORDER):
                say(f"Stopped after the first call: {STOP_WORDS[closed(result['stopped_by'], STOP_WORDS)]}.")
            break
    return _finish(folder, sent, say)


def plan_line(setup: ReviewSetup) -> str:
    """The reading of the plan that lets a review go or stops it, as the launch reads it."""
    from tldrack.review_plan import plan_room

    if setup.login is None:
        return "Plan: not read, for there is no login."
    room = plan_room(setup.login.account, setup.plans, setup.usage, setup.clock(), setup.five_hour_limit)
    return f"Plan: {room.said}."


def _finish(folder: Path, sent: int, say: Callable[[str], None]) -> int:
    calls = [call for number in range(1, len(ORDER) + 1) if (call := kept(folder, number)) is not None]
    if not calls:
        return 2
    passed = len(calls) == len(ORDER) and all(call["result"] is not None and call["result"]["passed"] for call in calls)
    result = folder / "result.json"
    _keep(result, {"passed": passed, "model": MODEL, "limit_list_usd": LIST_USD, "calls": calls}, new=False)
    for call in calls:
        say(line_of(call))
    say(f"{sent} sent now, {len(calls)} of {len(ORDER)} ever. Quality check: {'passed' if passed else 'NOT passed'}. {result}")
    return 0 if passed else 1


def releases() -> tuple[str, ...]:
    """Every client release that may be named: the ones a pull request added, and the ones the operator proved here. Both are
    version numbers and nothing else (`review_clients.py` refuses a file that holds any other)."""
    from tldrack.review_clients import ClientsRefused, read_clients
    from tldrack.reviewer import PROVEN_CLIENTS

    try:
        return (*PROVEN_CLIENTS, *(one.version for one in read_clients()))
    except ClientsRefused:
        return PROVEN_CLIENTS


def line_of(call: Json) -> str:
    """One call, for the terminal: closed words and formatted numbers, as the header says."""
    from tldrack.review_store import REVIEW_INCOMPLETE_REASONS

    name, result = closed(call["case"], ORDER), call["result"]
    if result is None:
        return f"- {name}: sent, no answer kept"
    if result["report"] is None:
        said = f"no report ({closed(result['reason'], REVIEW_INCOMPLETE_REASONS)})"
    else:
        missed = ", ".join(word for word in MISSES if word in result["missed"]) or "nothing"
        said = f"missed: {missed}; false alarms: {result['false_alarms']:d}; unproven: {result['unproven']:d}"
    price = "price not reported" if result["list_usd"] is None else f"{result['list_usd']:.2f} USD at list price"
    plan = ", ".join(f"{window} {_percent((result['plan'] or {}).get(window))}" for window in ("five_hour", "seven_day"))
    return (
        f"- {name}: {'passed' if result['passed'] else 'NOT passed'}; {said}; {price}; plan after it: {plan}; "
        f"{call['seconds']:.1f} s; client {closed(call['client_version'], releases())}; "
        f"bill: {STOP_WORDS[closed(result['billing']['decided_by'], STOP_WORDS)]}"
    )


def _percent(used: float | None) -> str:
    return "not reported" if used is None else f"{used:.0%}"


def describe(folder: Path, setup: ReviewSetup, say: Callable[[str], None] = print) -> None:
    """What `--send` would do now. The capability runs the sandbox's own test and `claude --version`, and sends nothing."""
    from tldrack.review_store import REVIEW_INCOMPLETE_REASONS
    from tldrack.reviewer import review_capability

    say(
        f"Round two. Two reviews of invented code by {MODEL}, at most {LIST_USD:.2f} USD each at list price ({2 * LIST_USD:.2f} in all)."
    )
    say("They run on the operator's own Claude login and count against its plan. The second needs the first to show that.")
    for number, name in enumerate(ORDER, 1):
        packet, there = CASES[name]["packet"], kept(folder, number)
        size = len(json.dumps(packet, ensure_ascii=False).encode())
        state = "never sent" if there is None else "sent already, and never sent again"
        say(
            f"{number}. {name}: {len(packet['tasks'])} claims, {len(packet['evidence'])} pieces of evidence, {size} bytes; {state}"
        )
    can = review_capability(setup)
    say(
        f"Ready: client {closed(can['client_version'], releases())}."
        if can["state"] == "available"
        else f"Not ready: {closed(can['reason'], REVIEW_INCOMPLETE_REASONS)}. `tldrack review status` says more of the switch and the login."
    )
    say(plan_line(setup))
    say("A call past the plan's limit is billed if extra usage is on in the Claude account. Off there is the sure way.")
    say(f"Nothing was sent. --send sends. The record and the result: {folder}")


def operators_setup() -> ReviewSetup:
    """The bridge's own setup on this machine, with this trial's price. The switch is read from its file at each asking."""
    from tldrack.claude_cli import PlanLedger
    from tldrack.features import ADVERSARIAL_REVIEW, FeatureSwitches
    from tldrack.main import bridge_review_setup
    from tldrack.profiles import load_profiles
    from tldrack.reviewer import ReviewLimits
    from tldrack.usage import UsageLimitsStore, resolve_usage_path

    def usage(account: str) -> Json | None:
        return UsageLimitsStore(resolve_usage_path()).highest(account)  # the bridge writes it, so read it again each time

    setup = bridge_review_setup(load_profiles(log=lambda _message: None), PlanLedger(), usage)
    return replace(setup, on=lambda: FeatureSwitches().on(ADVERSARIAL_REVIEW), limits=ReviewLimits(list_usd=LIST_USD))


def main(argv: list[str] | None = None, setup: ReviewSetup | None = None) -> int:
    from tldrack import paths

    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--send", action="store_true", help="make the calls: at most two, ever, on the operator's plan")
    args = parser.parse_args(argv)
    folder = paths.state_dir(create=False) / FOLDER
    setup = operators_setup() if setup is None else setup
    if args.send:
        return send(folder, setup)
    describe(folder, setup)
    return 0


if __name__ == "__main__":
    sys.exit(main())
