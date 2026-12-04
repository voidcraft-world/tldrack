"""The weekly checks, in one command: upstream drift here, and speed, the long random property run and the
soak on a Linux host. None of them ever runs on a pull request (docs/TESTING.md § The kinds says why each
is weekly); this is what runs them, in this order, and folds them into one verdict.

    python3 scripts/weekly.py                       # every check; exit 1 unless every one passed
    python3 scripts/weekly.py --only drift          # one check (repeat --only for more)
    python3 scripts/weekly.py --only soak --soak-hours 1
    python3 scripts/weekly.py --only speed --record # write the host's first speed numbers on purpose
    python3 scripts/weekly.py --install             # the weekly job for this system, and the one command that installs it

THE CHECKS, in the order they run (the soak last: it holds the host for hours):

- `drift`, HERE: `scripts/drift.py --cli claude`, then `--cli codex`. It needs a logged-in CLI, and no login
  ever leaves this machine. Each spends one short turn of the operator's usage.
- `speed`, ON THE HOST: `scripts/speed.py` under the host's own generic `--machine` label (`speed.machine_label`
  there, never a host name), with `--json`. The numbers come back here and are held to THIS checkout's
  `tests/speed-baseline.json` by speed.py's own `judge`, which is what its `--check` runs. Judged here and not
  there because the host's tree is a copy the next run overwrites: a `--record` on the host would write a file
  nobody commits. A label the baseline lacks compares nothing, so it fails until `--record` banks it, which a
  scheduled run never does on its own: only `--record` writes the tree.
- `property`, ON THE HOST: the bridge's `test_property_*.py` with `HYPOTHESIS_PROFILE=long`, and `ui`'s
  `property-*.test.ts` and the sanitizer journey with `PROPERTY_RUNS=5000`, both on a random seed
  (`TLDRACK_PROPERTY_SEED=random`, which each suite prints first; docs/TESTING.md § Names owns that contract).
  A failure's seed and shrunk counterexample are lifted out of the log into the verdict (`evidence`). A seed set
  here in `TLDRACK_PROPERTY_SEED` is sent instead, which is how a weekly failure is replayed.
- `soak`, ON THE HOST: `scripts/soak.py --hours <--soak-hours> --json`, 12 by default. The summary is soak.py's own
  verdict line (`soak.verdict_line`, one owner of its wording), drawn from that JSON. Under it, pass or fail, one
  line per judged series, its slope per hour, standard error and tolerance (the bridge's memory, file handles and
  threads first, then the rack's series, then the other processes'), and the series not judged, by name: a flat
  line names no slope, and a flat run's numbers are what tell next week's drift from noise. `last.json` keeps
  them as numbers (`figures`). Output that is not soak.py's JSON fails the check, with its first line. A figure
  that does not read, a slope, error or tolerance that is not a finite number, fails it too: it is named on a
  detail line, soak.py's line stays the summary (a run too short says so there), and the figures that read print.

THE HOST. `TLDRACK_REMOTE_RUN` names, split like a shell line, the command that runs something on the Linux
host (`remote_command`). This tree never names the tool or the host: the operator sets the variable, outside
the tree. Its contract: given one argv appended to it, run from this checkout's root, it runs that argv on the
host in an up-to-date copy of this checkout, at the copy's root, streams the output back, and exits with the
argv's exit code. What runs there is this same file (`--on-host <check>`), which readies the copy's own
dependencies (`uv sync`, and `npm ci` where the lockfile moved) and reports one `weekly-result:` line back.
Unset, every host check reads "not configured", and that counts as failed: a check that did not run never
reads as one that passed.

WHAT GOES TO THE HOST. Nothing of this machine's environment rides along by default. The variables the host
needs are set explicitly, with `env NAME=VALUE` inside the argv, so no tool's own forwarding is relied on:
`host_env` starts from the check's fixed values, adds only the names in `HOST_PASS` that are set here, and then
drops any name or value that looks like a credential (`looks_like_credential`), even one the allow-list names.
That second filter is redundant on purpose: an allow-list is edited, and the filter is what still holds then.

WHAT IS KEPT. Each run's whole output goes to its own directory, `<state>/weekly/runs/<UTC time>/<check>.log`,
in the rack's state directory (`bridge/tldrack/paths.py` resolves it, read by file so nothing is installed),
never the tree: docs/TESTING.md § Numbers owns where raw reports go. The verdict is also written as JSON to
`<state>/weekly/last.json`.

THE JOB (decision f of the test-kinds plan): a launchd agent on macOS, Sunday at 22:00; a crontab line on
Linux. `--install` prints it and the one command that installs it; the operator runs that command, never an
agent. `--job` prints the job file alone, which is what the command pipes into place.

Stdlib only, like the scripts it runs: it starts before any project is installed.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import platform
import plistlib
import re
import shlex
import subprocess
import sys
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import soak  # noqa: E402
import speed  # noqa: E402
from ratchet import load, save  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).resolve()
BRIDGE = ROOT / "bridge"
UI = ROOT / "ui"
SCHEMAS = ROOT / "schemas"
PATHS_PY = BRIDGE / "tldrack" / "paths.py"

#: In the order they run.
CHECKS = ("drift", "speed", "property", "soak")
HOST_CHECKS = ("speed", "property", "soak")
DRIFT_CLIS = ("claude", "codex")

REMOTE_ENV = "TLDRACK_REMOTE_RUN"
PASS, FAIL, NOT_CONFIGURED = "pass", "FAIL", "not configured"

#: What the long property run sets on the host. A name in `HOST_PASS` set here overrides it.
PROPERTY_ENV = {"HYPOTHESIS_PROFILE": "long", "PROPERTY_RUNS": "5000", "TLDRACK_PROPERTY_SEED": "random"}
#: The only names of this machine's environment that may reach the host: a seed to replay, a run count, and the
#: host's own browser for the sanitizer journey (ui/tests/e2e/harness.ts `BROWSER_ENV`), a path ON the host.
HOST_PASS = ("TLDRACK_PROPERTY_SEED", "PROPERTY_RUNS", "TLDRACK_E2E_BROWSER")

#: A name that says it carries a secret.
CREDENTIAL_NAME = re.compile(
    r"TOKEN|SECRET|PASSW|PASSPHRASE|CREDENTIAL|AUTH|API_?KEY|PRIVATE|COOKIE|SESSION|_KEY$", re.IGNORECASE
)
#: A value shaped like one: a long run of key characters with no path separator or space.
CREDENTIAL_VALUE = re.compile(r"[A-Za-z0-9_+=-]{32,}|-----BEGIN ")

#: The one line a host run reports back: `weekly-result: {json}`.
RESULT_MARK = "weekly-result: "
#: Lines a failure is read back from, at most this many; each cut at `EVIDENCE_CHARS`.
EVIDENCE_LINES = 80
EVIDENCE_CHARS = 400
#: Output lines held in memory per check, for the result line and the evidence. The log keeps every line.
TAIL_LINES = 5000

JOB_LABEL = "world.voidcraft.tldrack.weekly"
CRON_MARK = "# tldrack-weekly"
#: Sunday at 22:00, local time: the soak then holds the host overnight.
JOB_WEEKDAY, JOB_HOUR = 0, 22


@dataclass
class Result:
    """One check's outcome: `status` is PASS, FAIL or NOT_CONFIGURED; `details` are the lines a reader needs;
    `figures` are the numbers behind them that `last.json` keeps (the soak's slopes)."""

    name: str
    status: str
    summary: str
    details: list[str] = field(default_factory=list)
    figures: dict = field(default_factory=dict)


# -- the host ------------------------------------------------------------------------------------------------


def remote_command(env: Mapping[str, str]) -> list[str] | None:
    """The command that runs an argv on the Linux host (module docstring § THE HOST), or None when it is unset,
    blank or not a shell line."""
    text = env.get(REMOTE_ENV, "").strip()
    if not text:
        return None
    try:
        words = shlex.split(text)
    except ValueError:
        return None
    return words or None


def looks_like_credential(name: str, value: str) -> bool:
    return bool(CREDENTIAL_NAME.search(name) or CREDENTIAL_VALUE.search(value))


def host_env(
    env: Mapping[str, str], fixed: Mapping[str, str], allowed: Iterable[str] = HOST_PASS
) -> tuple[dict[str, str], list[str]]:
    """The variables sent to the host, and the names refused: `fixed`, then each allowed name set in `env`, minus
    anything that looks like a credential (module docstring § WHAT GOES TO THE HOST)."""
    given = {name: env[name] for name in allowed if env.get(name, "").strip()}
    refused = {name for name, value in given.items() if looks_like_credential(name, value)}
    chosen = {**fixed, **{name: value for name, value in given.items() if name not in refused}}
    # A refused override leaves the check's own value standing; the fixed values pass the same filter.
    refused |= {name for name, value in chosen.items() if looks_like_credential(name, value)}
    sent = {name: value for name, value in chosen.items() if not looks_like_credential(name, value)}
    return sent, sorted(refused)


def host_argv(remote: Sequence[str], check: str, variables: Mapping[str, str], extra: Sequence[str] = ()) -> list[str]:
    """`remote` running this file's host half of `check` under exactly `variables`."""
    pairs = [f"{name}={value}" for name, value in sorted(variables.items())]
    return [*remote, "env", *pairs, "python3", "scripts/weekly.py", "--on-host", check, *extra]


def read_result(lines: Iterable[str]) -> dict | None:
    """The last `weekly-result:` line a host run printed, or None."""
    found = None
    for line in lines:
        at = line.find(RESULT_MARK)
        if at < 0:
            continue
        try:
            body = json.loads(line[at + len(RESULT_MARK) :])
        except json.JSONDecodeError:
            continue
        if isinstance(body, dict):
            found = body
    return found


# -- reading a failure ---------------------------------------------------------------------------------------

#: A line that names a seed, a failure or how to replay one, in either suite's words: the headers `property seed:`
#: (bridge/tests/conftest.py, in pytest's report header) and `property: seed` (ui/tests/property.ts); pytest's
#: `FAILED <test>` summary and Hypothesis's `@reproduce_failure`; node's `not ok`, and fast-check's
#: `Property failed`, `seed:`, `Counterexample:` and `Shrunk`.
EVIDENCE_LINE = re.compile(
    r"property seed:|property: seed|^FAILED |reproduce_failure|^\s*not ok |Property failed|\bseed: ?-?\d|Counterexample|Shrunk \d"
)
#: The line that opens Hypothesis's shrunk example: `Falsifying example:` in older releases, `Failing test case:` since.
EXAMPLE_OPENS = ("Falsifying example", "Failing test case")


def _bare(line: str) -> str:
    """A line without pytest's `E` prefix on an exception's notes."""
    return line.strip().removeprefix("E").strip()


def evidence(lines: Sequence[str]) -> list[str]:
    """The seed, the failing tests and each shrunk counterexample of a failed property run, in log order. A
    Hypothesis example spans lines until its closing parenthesis, so the block is kept whole, with the error
    line just above it, which says what the example broke."""
    kept: list[str] = []
    block = False
    previous, previous_kept = "", False
    for raw in lines:
        line = raw.rstrip()
        count = len(kept)
        if any(mark in line for mark in EXAMPLE_OPENS):
            if previous.startswith("E ") and _bare(previous) and not previous_kept:
                kept.append(previous)
            block = not line.endswith(")")
            kept.append(line)
        elif block:
            kept.append(line)
            block = _bare(line) != ")"
        elif EVIDENCE_LINE.search(line):
            kept.append(line)
        previous, previous_kept = line, len(kept) > count
    return [line[:EVIDENCE_CHARS] for line in kept][:EVIDENCE_LINES]


# -- running and logging -------------------------------------------------------------------------------------


def run_logged(
    argv: Sequence[str], log: Path | None, *, cwd: Path = ROOT, env: Mapping[str, str] | None = None
) -> tuple[int, list[str]]:
    """Run `argv`, echoing each line as it comes and appending it to `log`; its exit code and the last lines."""
    tail: deque[str] = deque(maxlen=TAIL_LINES)
    marks: list[str] = []
    child_env = {**(os.environ if env is None else env), "PYTHONUNBUFFERED": "1"}
    if log is not None:
        log.parent.mkdir(parents=True, exist_ok=True)
    sink = log.open("a", encoding="utf-8") if log is not None else None
    try:
        if sink is not None:
            sink.write(f"$ {shlex.join(argv)}\n")
        try:
            proc = subprocess.Popen(
                list(argv), cwd=cwd, env=child_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace"
            )
        except OSError as exc:
            line = f"weekly: could not start {argv[0]}: {exc}"
            print(line, flush=True)
            return 127, [line]
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            if sink is not None:
                sink.write(line)
            tail.append(line.rstrip("\n"))
            if RESULT_MARK in line:  # never pushed out of the tail by a long run's later lines
                marks.append(line.rstrip("\n"))
        return proc.wait(), [*tail, *marks]
    finally:
        if sink is not None:
            sink.close()


# -- the checks ----------------------------------------------------------------------------------------------


def drift_details(lines: Iterable[str]) -> list[str]:
    """What a drift run found: its DRIFT, LEAK and FAIL lines and a refusal."""
    return [line for line in lines if line.startswith(("DRIFT", "LEAK", "FAIL", "drift: refused"))]


def run_drift(*, log_dir: Path | None = None, runner: Callable[..., tuple[int, list[str]]] = run_logged) -> Result:
    """Both CLIs, here (module docstring § THE CHECKS)."""
    passed: list[str] = []
    failed: list[str] = []
    details: list[str] = []
    for cli in DRIFT_CLIS:
        log = log_dir / f"drift-{cli}.log" if log_dir else None
        code, lines = runner([sys.executable, str(ROOT / "scripts" / "drift.py"), "--cli", cli], log)
        if code == 0:
            passed.append(cli)
            continue
        why = "refused" if code == 2 else f"exit {code}"
        failed.append(f"{cli} ({why})")
        details += [f"{cli}: {line}" for line in drift_details(lines)] or [f"{cli}: exited {code}"]
    if failed:
        return Result("drift", FAIL, f"drift in {', '.join(failed)}", details)
    return Result("drift", PASS, f"{' and '.join(passed)}: no drift")


def not_configured(name: str) -> Result:
    return Result(name, NOT_CONFIGURED, f"{REMOTE_ENV} is not set: nothing ran on a Linux host")


def on_host(
    name: str,
    remote: Sequence[str] | None,
    fixed: Mapping[str, str],
    extra: Sequence[str] = (),
    *,
    env: Mapping[str, str] = os.environ,
    log_dir: Path | None = None,
    runner: Callable[..., tuple[int, list[str]]] = run_logged,
) -> tuple[Result | None, dict]:
    """Run `name`'s host half; (a Result when it could not report, else None; the reported result)."""
    if remote is None:
        return not_configured(name), {}
    variables, refused = host_env(env, fixed)
    for variable in refused:
        print(f"weekly: {variable} is not sent to the host: it looks like a credential", flush=True)
    code, lines = runner(host_argv(remote, name, variables, extra), log_dir / f"{name}.log" if log_dir else None)
    reported = read_result(lines)
    if reported is None:
        tail = [line for line in lines if line.strip()][-5:]
        return Result(name, FAIL, f"the host run exited {code} and reported no result", tail), {}
    return None, reported


def from_report(name: str, reported: Mapping) -> Result:
    status = PASS if reported.get("ok") else FAIL
    details = [str(line) for line in reported.get("details") or []]
    return Result(name, status, str(reported.get("summary") or ""), details)


def run_speed(
    remote: Sequence[str] | None,
    *,
    record: bool = False,
    baseline: Path = speed.BASELINE,
    env: Mapping[str, str] = os.environ,
    log_dir: Path | None = None,
    runner: Callable[..., tuple[int, list[str]]] = run_logged,
) -> Result:
    """speed.py on the host under its own label; judged here against this checkout's baseline (module docstring)."""
    failed, reported = on_host("speed", remote, {}, env=env, log_dir=log_dir, runner=runner)
    if failed is not None:
        return failed
    if not reported.get("ok"):
        return from_report("speed", reported)
    label, results = str(reported.get("machine") or ""), reported.get("results") or {}
    try:
        label = speed.check_label(label, hosts=set())
    except ValueError as exc:
        return Result("speed", FAIL, f"the host reported an unusable label: {exc}")
    counts = speed.counts_for(label, results)
    written, lines, code = speed.judge(label, counts, load(baseline), tighten_drops=False, record=record)
    if written is not None and not record:
        return Result(
            "speed",
            FAIL,
            f"{label} has no baseline yet: nothing compared. Bank it with --only speed --record",
            [f"{key}: {value:.2f} ms" for key, value in counts.items()],
        )
    if written is not None:
        save(baseline, written)
    summary = lines[-1] if lines else f"speed: {label}"
    return Result("speed", PASS if code == 0 else FAIL, summary, lines[:-1])


def run_property(
    remote: Sequence[str] | None,
    *,
    env: Mapping[str, str] = os.environ,
    log_dir: Path | None = None,
    runner: Callable[..., tuple[int, list[str]]] = run_logged,
) -> Result:
    """The long random property run on the host (module docstring § THE CHECKS)."""
    failed, reported = on_host("property", remote, PROPERTY_ENV, env=env, log_dir=log_dir, runner=runner)
    return failed or from_report("property", reported)


def run_soak(
    remote: Sequence[str] | None,
    hours: float,
    *,
    env: Mapping[str, str] = os.environ,
    log_dir: Path | None = None,
    runner: Callable[..., tuple[int, list[str]]] = run_logged,
) -> Result:
    """soak.py on the host for `hours`: its verdict line, and its slopes as detail lines (module docstring § THE
    CHECKS). The host's figures are read again here: a result line is data from another machine."""
    failed, reported = on_host("soak", remote, {}, ["--soak-hours", str(hours)], env=env, log_dir=log_dir, runner=runner)
    if failed is not None:
        return failed
    result = from_report("soak", reported)
    if "figures" not in reported:  # soak.py printed no JSON: the summary already says so
        return result
    figures = read_figures(reported["figures"])
    status = FAIL if figures["unreadable"] else result.status
    return Result("soak", status, result.summary, [*slope_lines(figures), *result.details], figures)


# -- the soak's slopes ---------------------------------------------------------------------------------------

#: The verdict lists the bridge's series first, then the rack's, then the other processes'; within each, the kinds
#: in soak.py's own order.
SOAK_OWNERS = ("bridge", "rack", *(name for name in soak.PROCESSES if name != "bridge"))
SOAK_KINDS = tuple(soak.TOLERANCE_PER_HOUR)


def soak_order(name: str) -> tuple[int, int, str]:
    owner, _, kind = name.rpartition(".")
    return (
        SOAK_OWNERS.index(owner) if owner in SOAK_OWNERS else len(SOAK_OWNERS),
        SOAK_KINDS.index(kind) if kind in SOAK_KINDS else len(SOAK_KINDS),
        name,
    )


def _number(name: str, key: str, value: object) -> float:
    """A finite number. json.loads reads NaN and Infinity as floats, and a NaN slope compares false with every
    tolerance, so it would read as flat: a figure that is not finite is unreadable."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} has no number for {key}: {value!r}"[:EVIDENCE_CHARS])
    if not math.isfinite(value):
        raise ValueError(f"{name} has a {key} that is not finite: {value!r}")
    return float(value)


def _flag(name: str, key: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} has no true or false for {key}: {value!r}"[:EVIDENCE_CHARS])
    return value


def slope_of(name: str, line: Mapping) -> dict:
    """One series' slope per hour, its standard error, its tolerance and whether it grows, checked to be numbers."""
    return {
        "slope": _number(name, "slope", line["slope"]),
        "stderr": _number(name, "stderr", line["stderr"]),
        "tolerance": _number(name, "tolerance", line["tolerance"]),
        "grows": _flag(name, "grows", line["grows"]),
    }


#: What reading one series can raise: a figure of the wrong type, a missing key, a value that is no mapping.
SERIES_ERRORS = (ValueError, TypeError, KeyError, AttributeError)


def _why(name: str, exc: Exception) -> str:
    """Why a series did not read: `_number` and `_flag` name it themselves; anything else is named here."""
    text = str(exc) if type(exc) is ValueError else f"{name} did not read ({type(exc).__name__}: {exc})"
    return text[:EVIDENCE_CHARS]


def read_slopes(lines: Mapping) -> tuple[dict[str, dict], list[str]]:
    """Each series' slope (`slope_of`) in verdict order, and why each series that did not read failed. One series
    that does not read never hides the others."""
    slopes: dict[str, dict] = {}
    unreadable: list[str] = []
    for name in sorted(lines, key=soak_order):
        try:
            slopes[name] = slope_of(name, lines[name])
        except SERIES_ERRORS as exc:
            unreadable.append(_why(name, exc))
    return slopes, unreadable


def soak_figures(fits: Mapping) -> dict:
    """soak.py's `fits` as the figures a host reports: each judged series' slope, in verdict order, the series not
    judged by name (soak.py's module docstring § A LONG WINDOW), and why each series that did not read failed: a
    run too short leaves 2-point lines whose standard error is Infinity."""
    judged: dict[str, object] = {}
    not_judged: list[str] = []
    unreadable: list[str] = []
    for name in sorted(fits, key=soak_order):
        try:
            if _flag(name, "judged", fits[name]["judged"]):
                judged[name] = fits[name]
            else:
                not_judged.append(name)
        except SERIES_ERRORS as exc:
            unreadable.append(_why(name, exc))
    slopes, failed = read_slopes(judged)
    return {"slopes": slopes, "not_judged": not_judged, "unreadable": [*unreadable, *failed]}


def read_figures(raw: object) -> dict:
    """A host's reported figures, read as untrusted, in `soak_figures`' shape. Never raises: whatever does not read
    is a reason in `unreadable`, which fails the check."""
    body = raw if isinstance(raw, dict) else {}
    unreadable: list[str] = [] if isinstance(raw, dict) else ["the host reported no figures"]
    said = body.get("unreadable", [])
    if isinstance(said, list) and all(isinstance(why, str) for why in said):
        unreadable += [why[:EVIDENCE_CHARS] for why in said]
    else:
        unreadable.append("the host's list of figures that did not read is not a list of lines")
    lines = body.get("slopes", {})
    if not isinstance(lines, dict):
        unreadable.append("the host's slopes are not one per series")
        lines = {}
    names = body.get("not_judged", [])
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        unreadable.append("the host's series not judged are not a list of names")
        names = []
    slopes, failed = read_slopes(lines)
    return {"slopes": slopes, "not_judged": sorted(names, key=soak_order), "unreadable": [*unreadable, *failed]}


def slope_lines(figures: Mapping) -> list[str]:
    """The detail lines under the soak's verdict: what did not read first, then one per judged series, then the
    series not judged."""
    lines = [f"unreadable: {why}" for why in figures["unreadable"]]
    for name, line in figures["slopes"].items():
        text = f"{name} {line['slope']:+,.1f}/h ± {line['stderr']:,.1f} (flat within {line['tolerance']:,.1f}/h)"
        lines.append(text + (": GROWS" if line["grows"] else ""))
    if figures["not_judged"]:
        lines.append(f"not judged, the window is too short: {', '.join(figures['not_judged'])}")
    return lines


def soak_report(code: int, stdout: str) -> dict:
    """What the host reports of one `soak.py --json` run that exited `code` and printed `stdout`: soak.py's own
    verdict line and the figures, or a failure that quotes the output's first line when it is not soak.py's JSON
    (`soak: could not run: …` is printed as text). The verdict line is read apart from the figures: a figure that
    does not read fails the check beside it and never takes its place."""
    first = next((line.strip() for line in stdout.splitlines() if line.strip()), "nothing")[:EVIDENCE_CHARS]
    try:
        result = json.loads(stdout)
    except json.JSONDecodeError:
        return {"ok": False, "summary": f"soak.py exited {code} and printed no JSON: {first}"}
    try:
        summary = soak.verdict_line(result)  # reads `fits` as a mapping, which soak_figures relies on
        flat = result["flat"] is True
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError) as exc:
        why = f"{type(exc).__name__}: {exc}"[:EVIDENCE_CHARS]
        return {"ok": False, "summary": f"soak.py exited {code} and its JSON is not a soak result ({why})"}
    figures = soak_figures(result["fits"])
    return {"ok": code == 0 and flat and not figures["unreadable"], "summary": summary, "figures": figures}


# -- the host's half -----------------------------------------------------------------------------------------


def report(body: Mapping) -> None:
    print(RESULT_MARK + json.dumps(body, separators=(",", ":")), flush=True)


def ready_bridge() -> tuple[bool, str]:
    """The copy's bridge environment, synced to its lockfile (`uv` makes it no-op when nothing moved)."""
    code, lines = run_logged(["uv", "sync", "--frozen", "--quiet"], None, cwd=BRIDGE)
    return code == 0, f"uv sync in bridge/ exited {code}: {lines[-1] if lines else ''}"


def ready_node(project: Path) -> tuple[bool, str]:
    """`npm ci` in `project` when it has no install, or its lockfile is newer than the install's own record."""
    installed = project / "node_modules" / ".package-lock.json"
    lock = project / "package-lock.json"
    if installed.is_file() and installed.stat().st_mtime >= lock.stat().st_mtime:
        return True, ""
    code, lines = run_logged(["npm", "ci", "--no-audit", "--no-fund"], None, cwd=project)
    return code == 0, f"npm ci in {project.name}/ exited {code}: {lines[-1] if lines else ''}"


def host_speed() -> dict:
    ok, why = ready_bridge()
    if not ok:
        return {"ok": False, "summary": why}
    label = speed.machine_label()
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "speed.py"), "--machine", label, "--json"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return {"ok": False, "summary": f"speed.py exited {proc.returncode} on {label}"}
    try:
        body = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "summary": f"speed.py printed no JSON on {label}"}
    return {"ok": True, "summary": f"measured on {label}", "machine": body.get("machine"), "results": body.get("results")}


def host_property() -> dict:
    parts = []
    for ready in (ready_bridge, lambda: ready_node(SCHEMAS), lambda: ready_node(UI)):
        ok, why = ready()
        if not ok:
            return {"ok": False, "summary": why}
    bridge_files = sorted(str(path.relative_to(BRIDGE)) for path in (BRIDGE / "tests").glob("test_property_*.py"))
    ui_files = sorted(str(path.relative_to(UI)) for path in (UI / "tests" / "unit").glob("property-*.test.ts"))
    ui_files.append("tests/e2e/sanitizer.e2e.ts")
    suites = [
        # Not `-q`: it hides the report header, which is where conftest.py prints the seed.
        ("bridge", ["uv", "run", "--frozen", "pytest", *bridge_files], BRIDGE),
        ("ui", ["node", "--import", "./tests/register.mjs", "--test", "--test-concurrency=1", *ui_files], UI),
    ]
    details: list[str] = []
    for name, argv, cwd in suites:
        code, lines = run_logged(argv, None, cwd=cwd)
        parts.append(f"{name} {'passed' if code == 0 else f'FAILED (exit {code})'}")
        if code != 0:
            details += [f"{name}: {line}" for line in evidence(lines)] or [f"{name}: exited {code}, no seed in its output"]
    ok = not details
    runs = os.environ.get("PROPERTY_RUNS", "?")
    return {"ok": ok, "summary": f"{', '.join(parts)} ({runs} runs, random seed)", "details": details}


def host_soak(hours: float) -> dict:
    ok, why = ready_bridge()
    if not ok:
        return {"ok": False, "summary": why}
    # stdout is the JSON, read whole once the run ends; stderr, the run's progress, streams through as it comes.
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "soak.py"), "--hours", str(hours), "--json"],
        cwd=ROOT,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
        stdout=subprocess.PIPE,
        text=True,
        errors="replace",
        check=False,
    )
    sys.stdout.write(proc.stdout)  # every sample, into this run's soak.log (module docstring § WHAT IS KEPT)
    sys.stdout.flush()
    return soak_report(proc.returncode, proc.stdout)


def run_on_host(check: str, soak_hours: float) -> int:
    try:
        if check == "speed":
            body = host_speed()
        elif check == "property":
            body = host_property()
        else:
            body = host_soak(soak_hours)
    except Exception as exc:  # a host run always reports, or the verdict reads "no result"
        body = {"ok": False, "summary": f"the host run raised {type(exc).__name__}: {exc}"}
    report(body)
    return 0 if body.get("ok") else 1


# -- the verdict ---------------------------------------------------------------------------------------------


def verdict(results: Sequence[Result]) -> tuple[int, str]:
    """One line per check, its detail lines indented under it, then one closing line; exit 0 only if every
    check passed. A check that is not configured did not run, so it counts as failed."""
    width = max((len(r.name) for r in results), default=0)
    lines: list[str] = []
    for result in results:
        lines.append(f"weekly: {result.name:<{width}}  {result.status:<14}  {result.summary}".rstrip())
        lines += [f"weekly:   {line}" for line in result.details]
    passed = sum(r.status == PASS for r in results)
    failed = sum(r.status == FAIL for r in results)
    missing = sum(r.status == NOT_CONFIGURED for r in results)
    if not results:
        lines.append("weekly: no check ran")
        return 1, "\n".join(lines)
    tail = [f"{failed} failed"] if failed else []
    tail += [f"{missing} not configured"] if missing else []
    lines.append(f"weekly: {passed} of {len(results)} checks passed" + (f"; {', '.join(tail)}" if tail else ""))
    return (0 if passed == len(results) else 1), "\n".join(lines)


def state_dir() -> Path:
    """The rack's state directory, by the bridge's own resolver, loaded by file (module docstring § WHAT IS KEPT)."""
    spec = importlib.util.spec_from_file_location("tldrack_paths_for_weekly", PATHS_PY)
    assert spec is not None and spec.loader is not None
    paths = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(paths)
    return Path(paths.state_dir())


def write_verdict(path: Path, results: Sequence[Result], code: int, log_dir: Path | None) -> None:
    body = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "code": code,
        "checks": [asdict(r) for r in results],
        "logs": str(log_dir) if log_dir else None,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


# -- the job -------------------------------------------------------------------------------------------------


def job_env(env: Mapping[str, str]) -> dict[str, str]:
    """What the job runs with: the PATH that finds the CLIs, and the host command when one is set. A job runs
    with an almost empty environment, so these are written into it."""
    chosen = {"PATH": env.get("PATH", "/usr/bin:/bin")}
    if env.get(REMOTE_ENV, "").strip():
        chosen[REMOTE_ENV] = env[REMOTE_ENV]
    return chosen


def launchd_job(env: Mapping[str, str], log: Path, python: str = sys.executable) -> bytes:
    return plistlib.dumps(
        {
            "Label": JOB_LABEL,
            "ProgramArguments": [python, str(SCRIPT)],
            "WorkingDirectory": str(ROOT),
            "EnvironmentVariables": job_env(env),
            "StartCalendarInterval": {"Weekday": JOB_WEEKDAY, "Hour": JOB_HOUR, "Minute": 0},
            "StandardOutPath": str(log),
            "StandardErrorPath": str(log),
            "ProcessType": "Background",
        }
    )


def cron_job(env: Mapping[str, str], log: Path, python: str = sys.executable) -> str:
    assignments = " ".join(f"{name}={shlex.quote(value)}" for name, value in job_env(env).items())
    command = f"cd {shlex.quote(str(ROOT))} && {assignments} {shlex.quote(python)} {shlex.quote(str(SCRIPT))}"
    return f"0 {JOB_HOUR} * * {JOB_WEEKDAY} {command} >> {shlex.quote(str(log))} 2>&1 {CRON_MARK}\n"


def job_text(system: str, env: Mapping[str, str], log: Path) -> str:
    if system == "Darwin":
        return launchd_job(env, log).decode()
    if system == "Linux":
        return cron_job(env, log)
    raise ValueError(f"no weekly job is written for {system}: run `python3 scripts/weekly.py` by hand")


def install_command(system: str) -> str:
    """The one command the operator runs: idempotent, so running it again replaces the job."""
    me = f"{shlex.quote(sys.executable)} {shlex.quote(str(SCRIPT))} --job"
    if system == "Darwin":
        plist = f"$HOME/Library/LaunchAgents/{JOB_LABEL}.plist"
        domain = "gui/$(id -u)"
        return (
            f'launchctl bootout {domain}/{JOB_LABEL} 2>/dev/null; mkdir -p "$HOME/Library/LaunchAgents" && '
            f'{me} > "{plist}" && launchctl bootstrap {domain} "{plist}"'
        )
    return f"(crontab -l 2>/dev/null | grep -v '{CRON_MARK}'; {me}) | crontab -"


# -- the CLI -------------------------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="The weekly checks: drift here; speed, the long property run and the soak on a Linux host.",
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--only", action="append", choices=CHECKS, help="run this check only; repeat for more")
    parser.add_argument("--soak-hours", type=float, default=12.0, help="how long the soak runs (default %(default)s)")
    parser.add_argument("--record", action="store_true", help="write the host's speed numbers into the baseline on purpose")
    parser.add_argument(
        "--install", action="store_true", help="print the weekly job for this system and the command that installs it"
    )
    parser.add_argument("--job", action="store_true", help="print the weekly job file alone (what --install's command writes)")
    parser.add_argument("--on-host", choices=HOST_CHECKS, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.soak_hours <= 0:
        parser.error("--soak-hours must be above zero")
    if args.on_host:
        return run_on_host(args.on_host, args.soak_hours)

    system = platform.system()
    if args.install or args.job:
        log = state_dir() / "weekly" / "job.log"
        try:
            text = job_text(system, os.environ, log)
        except ValueError as exc:
            print(f"weekly: {exc}", file=sys.stderr)
            return 1
        if args.job:
            sys.stdout.write(text)
            return 0
        print(text)
        if remote_command(os.environ) is None:
            print(f"# {REMOTE_ENV} is not set here, so the job's host checks will read 'not configured'.")
            print("# Set it in this shell first, then install: the job keeps the value it had then.")
        print("# Install it (runs Sunday at 22:00; run the same line again to replace it):")
        print(install_command(system))
        return 0

    chosen = [check for check in CHECKS if not args.only or check in args.only]
    remote = remote_command(os.environ)
    if os.environ.get(REMOTE_ENV, "").strip() and remote is None:
        print(f"weekly: {REMOTE_ENV} is not a shell line; the host checks are not configured", flush=True)
    state = state_dir() / "weekly"
    log_dir = state / "runs" / time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    results: list[Result] = []
    for check in chosen:
        print(f"weekly: {check} …", flush=True)
        if check == "drift":
            results.append(run_drift(log_dir=log_dir))
        elif check == "speed":
            results.append(run_speed(remote, record=args.record, log_dir=log_dir))
        elif check == "property":
            results.append(run_property(remote, log_dir=log_dir))
        else:
            results.append(run_soak(remote, args.soak_hours, log_dir=log_dir))
    code, text = verdict(results)
    print(text)
    write_verdict(state / "last.json", results, code, log_dir if log_dir.exists() else None)
    return code


if __name__ == "__main__":
    sys.exit(main())
