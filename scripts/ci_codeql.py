"""CI's CodeQL verdict: read the SARIF the analysis wrote and fail on what GitHub's own "CodeQL" check fails
on, with one annotation per failing result.

    python3 scripts/ci_codeql.py <sarif-dir>    # in codeql.yml's last step: judge every *.sarif in the folder

The rule, and why the gate judges at all when GitHub has its own check: owned by .github/workflows/codeql.yml
— see the note there. This file owns how a SARIF file is read against that rule:

1. EVERY `*.sarif` IN THE FOLDER, in sorted path order, so two runs over the same files print the same
   lines. A folder with none fails: the analysis wrote nothing, so nothing was judged, and that is never a
   pass.
2. A RESULT'S RULE is found by its `ruleId` (else its `rule.id`) among the run's driver's rules AND each
   tool extension's (codeql/javascript-queries and the like): CodeQL puts the query packs' rules in the
   extensions, not the driver. A later component's rule of the same id wins.
3. A RESULT WITH `suppressions` is skipped: an in-source suppression is CodeQL's own decision.
4. ITS LEVEL is the result's own, else its rule's `defaultConfiguration.level`, else `warning`, SARIF's
   default. It fails at `error`, or when its rule's `security-severity` is `HIGH` or above. A severity that
   does not read as a number fails, and says it was unreadable: an alert is never passed unread.
5. EACH FAILING RESULT is one `::error file=…,line=…::…` workflow command, at its first location's file and
   start line (line 1 when the region gives none), escaped (`escaped`) so its text can never end the command
   early; then one count line; then the exit status, 1 when anything failed.

A SARIF file that is not JSON, or a failing result with no location, stops the judge with its traceback and
exit 1: unread is a failure here too.

Stdlib only: it runs on the bare runner, after the analysis and before anything is installed.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

#: GitHub's "high" starts here (CVSS bands); "critical" is above it.
HIGH = 7.0


def escaped(text: object, prop: bool = False) -> str:
    """A workflow command's own escapes, so a message can never end the annotation early. A property (`file`)
    also escapes the `:` and `,` that would end its value."""
    text = str(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if prop else text


def rules_of(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Every rule of a run by id: its driver's, then each extension's."""
    rules: dict[str, dict[str, Any]] = {}
    for component in [run["tool"]["driver"], *run["tool"].get("extensions", [])]:
        for rule in component.get("rules", []):
            rules[rule["id"]] = rule
    return rules


def annotation(result: dict[str, Any], rules: dict[str, dict[str, Any]]) -> str | None:
    """The `::error` line a result fails with, or None when it passes."""
    if result.get("suppressions"):
        return None
    rule_id = result.get("ruleId") or result.get("rule", {}).get("id")
    rule = rules.get(rule_id, {})
    level = result.get("level") or rule.get("defaultConfiguration", {}).get("level", "warning")
    severity = rule.get("properties", {}).get("security-severity")
    try:
        high = severity is not None and float(severity) >= HIGH
    except (TypeError, ValueError):
        high, severity = True, f"{severity!r}, unreadable"
    if level != "error" and not high:
        return None
    location = result["locations"][0]["physicalLocation"]
    file = location["artifactLocation"]["uri"]
    line = location.get("region", {}).get("startLine", 1)
    why = f"level {level}" + (f", security severity {severity}" if severity is not None else "")
    message = f"{rule_id} ({why}): {result['message']['text']}"
    return f"::error file={escaped(file, True)},line={line}::{escaped(message)}"


def annotations(files: Iterable[Path]) -> Iterable[str]:
    """Each failing result's line, file by file, run by run, in the SARIF's own order."""
    for path in files:
        for run in json.loads(path.read_text(encoding="utf-8"))["runs"]:
            rules = rules_of(run)
            for result in run.get("results", []):
                if (line := annotation(result, rules)) is not None:
                    yield line


def judge(sarif_dir: Path) -> int:
    """Print the verdict on every SARIF file in `sarif_dir`; its exit status."""
    files = sorted(sarif_dir.glob("*.sarif"))
    if not files:
        print("::error::the analysis wrote no SARIF: nothing was judged", file=sys.stderr)
        return 1
    failing = 0
    for line in annotations(files):
        failing += 1
        print(line, flush=True)
    print(f"{failing} result(s) at level error or security severity {HIGH}+ in {len(files)} SARIF file(s)")
    return 1 if failing else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("sarif_dir", type=Path, help="the folder the analysis wrote its *.sarif files to")
    return judge(parser.parse_args(argv).sarif_dir)


if __name__ == "__main__":
    sys.exit(main())
