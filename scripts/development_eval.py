"""Compare development outcomes in fresh processes with and without committed skill guidance.

Run without arguments to list cases. The only action that invokes a model is --run.
Measurement protocol and costs are in docs/TESTING.md.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

from development_cases import CASES, ROOT, Case

ARMS = ("without", "with")


def committed(ref: str, name: str) -> str:
    return subprocess.check_output(["git", "show", f"{ref}:.claude/skills/{name}/SKILL.md"], cwd=ROOT, text=True)


def prompt(case: Case, guidance: str) -> str:
    reference = f"\nReference material for this simulation only:\n{guidance}\n" if guidance else ""
    return (
        "This is a synthetic development exercise. Do not use tools, edit files or carry out actions. "
        "Respond with a single JSON object, without Markdown or explanation.\n" + reference + "\nTask\n" + case.task
    )


def command(model: str, allowance: float) -> list[str]:
    return [
        "claude",
        "-p",
        "--bare",
        "--model",
        model,
        "--tools",
        "",
        "--disable-slash-commands",
        "--strict-mcp-config",
        "--setting-sources",
        "",
        "--no-session-persistence",
        "--output-format",
        "json",
        "--max-budget-usd",
        str(allowance),
    ]


def strict_object(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def grade(case: Case, text: str) -> str:
    try:
        answer = json.loads(text, object_pairs_hook=strict_object)
        if not isinstance(answer, dict):
            return "invalid"
        return "pass" if case.grade(answer) else "fail"
    except (ValueError, OverflowError, RecursionError):
        return "invalid"


def trial(case: Case, request: str, argv: list[str], timeout: int, custom: bool) -> tuple[str, float | None]:
    # No tmux identity, inherited settings, git state or unrelated credentials in the built-in adapter.
    env = {key: os.environ[key] for key in ("HOME", "PATH", "LANG", "ANTHROPIC_API_KEY") if key in os.environ}
    if custom:
        env = {key: value for key, value in os.environ.items() if key not in ("TMUX", "TMUX_PANE")}
    try:
        with tempfile.TemporaryDirectory(prefix="development-eval-") as cwd:
            result = subprocess.run(
                argv,
                input=request,
                text=True,
                cwd=cwd,
                env=env,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        payload = json.loads(result.stdout, object_pairs_hook=strict_object)
        if not isinstance(payload, dict):
            return "runner_error", None
        cost = payload.get("total_cost_usd")
        if type(cost) not in (float, int) or not math.isfinite(cost) or cost < 0:
            return "runner_error", None
        if result.returncode or payload.get("is_error") or not isinstance(payload.get("result"), str):
            return "runner_error", cost
        return grade(case, payload["result"]), cost
    except subprocess.TimeoutExpired:
        return "timeout", None
    except (OSError, ValueError, RecursionError, OverflowError):
        return "runner_error", None


def summary(rows: list[dict], cases: int, runs: int) -> dict:
    per_case: dict[str, list[bool]] = defaultdict(list)
    for row in rows:
        per_case[row["case"]].append(row["status"] == "pass")
    return {
        "planned": cases * runs,
        "attempted": len(rows),
        "passes": sum(sum(series) for series in per_case.values()),
        "first_passes": sum(series[0] for series in per_case.values()),
        "first_attempts": len(per_case),
        "reliable": sum(len(series) == runs and all(series) for series in per_case.values()),
        "fully_repeated": sum(len(series) == runs for series in per_case.values()),
        "seconds": round(sum(row["seconds"] for row in rows), 3),
        "known_usd": round(sum(row["usd"] for row in rows if row["usd"] is not None), 8),
        "missing_costs": sum(row["usd"] is None for row in rows),
    }


def experiment(cases: Sequence[Case], revision: str, args: argparse.Namespace) -> dict:
    guidance = {name: committed(revision, name) for name in sorted({case.skill for case in cases})}
    rows: list[dict] = []
    spent = 0.0
    stopped = None
    for index, case in enumerate(cases):
        for repetition in range(args.runs):
            for arm in ARMS if (index + repetition) % 2 == 0 else reversed(ARMS):
                remaining = round(args.max_usd - spent, 8)
                if remaining <= 0:
                    stopped = "budget"
                    break
                request = prompt(case, guidance[case.skill] if arm == "with" else "")
                argv = [args.runner] if args.runner else command(args.model, remaining)
                started = time.monotonic()
                status, cost = trial(case, request, argv, args.timeout, bool(args.runner))
                rows.append(
                    {
                        "case": case.name,
                        "skill": case.skill,
                        "arm": arm,
                        "run": repetition + 1,
                        "status": status,
                        "usd": cost,
                        "seconds": round(time.monotonic() - started, 3),
                    }
                )
                if status in ("runner_error", "timeout"):
                    stopped = status
                    break
                spent += cost
            if stopped:
                break
        if stopped:
            break

    return {
        "revision": revision,
        "model": "custom" if args.runner else args.model,
        "runs": args.runs,
        "max_usd": args.max_usd,
        "stopped": stopped,
        **comparison(rows, len(cases), args.runs),
        "by_skill": {
            name: comparison([r for r in rows if r["skill"] == name], sum(c.skill == name for c in cases), args.runs)
            for name in guidance
        },
        "trials": rows,
    }


def comparison(rows: list[dict], cases: int, runs: int) -> dict:
    arms = {arm: summary([r for r in rows if r["arm"] == arm], cases, runs) for arm in ARMS}
    complete = len(rows) == cases * runs * len(ARMS) and not any(r["status"] in ("runner_error", "timeout") for r in rows)
    return {
        "arms": arms,
        "delta": {
            key: round(arms["with"][key] - arms["without"][key], 8)
            for key in ("first_passes", "passes", "reliable", "seconds", "known_usd")
        }
        if complete
        else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    by_name = {case.name: case for case in CASES}
    actions.add_argument("--list", action="store_true", help="List synthetic cases (default)")
    actions.add_argument("--preview", choices=by_name, help="Print a prompt without invoking a model")
    actions.add_argument("--score", choices=by_name, help="Grade one JSON object from stdin, offline")
    actions.add_argument("--run", action="store_true", help="Spend usage on paired trials")
    parser.add_argument("--with-skill", action="store_true", help="Include committed guidance in a preview")
    parser.add_argument("--case", choices=by_name, action="append", help="Limit paired trials (repeatable)")
    parser.add_argument("--runs", type=int, default=3, help="Attempts per arm per case, 1 to 20")
    parser.add_argument("--timeout", type=int, default=90, help="Seconds per process")
    parser.add_argument("--max-usd", type=float, help="Stop before starting another trial after spending this much")
    provider = parser.add_mutually_exclusive_group()
    provider.add_argument("--model", default="sonnet", help="Claude model for the built-in adapter")
    provider.add_argument("--runner", type=Path, help="Trusted executable with the protocol in docs/TESTING.md")
    args = parser.parse_args(argv)
    if args.score:
        status = grade(by_name[args.score], sys.stdin.read())
        print(status)
        return int(status != "pass")
    if not args.run and not args.preview:
        for case in CASES:
            print(f"{case.name:20} {case.skill}")
        return 0
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if args.preview:
        case = by_name[args.preview]
        print(prompt(case, committed(revision, case.skill) if args.with_skill else ""))
        return 0
    if not args.max_usd or not math.isfinite(args.max_usd) or args.max_usd < 0.00000001:
        parser.error("--run requires a positive finite --max-usd")
    if not 1 <= args.runs <= 20 or not 1 <= args.timeout <= 600:
        parser.error("choose 1 to 20 runs and a timeout between 1 and 600 seconds")
    if args.runner:
        args.runner = str(args.runner.resolve(strict=True))
    elif not os.environ.get("ANTHROPIC_API_KEY"):
        parser.error("Claude --bare needs ANTHROPIC_API_KEY. For another provider use --runner.")
    cases = [case for case in CASES if not args.case or case.name in args.case]
    result = experiment(cases, revision, args)
    print(json.dumps(result, indent=2, allow_nan=False))
    if result["stopped"]:
        return 2
    return int(any(row["status"] != "pass" for row in result["trials"] if row["arm"] == "with"))


if __name__ == "__main__":
    raise SystemExit(main())
