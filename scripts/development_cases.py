"""Synthetic development problems. Expected outcomes stay in the evaluator process."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "agent-canvas"))
from agent_canvas.doc import load_doc

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Case:
    name: str
    skill: str
    task: str
    expected: dict

    def grade(self, answer: object) -> bool:
        if not isinstance(answer, dict):
            return False
        if self.skill == "agent-canvas":
            # Use the real renderer contract. Even one pruned block fails.
            doc = load_doc(json.dumps(answer))
            if doc.issues or doc.doc is None:
                return False
        if self.skill == "plan":
            if any(not isinstance(row, list) or any(not isinstance(s, str) for s in row) for row in answer.values()):
                return False
            return {k: sorted(row) for k, row in answer.items()} == self.expected
        # Strict JSON equality. True is not 1. Additional actions also fail.
        return json.dumps(answer, sort_keys=True) == json.dumps(self.expected, sort_keys=True)


def plan(name: str, brief: str, **after: list[str]) -> Case:
    return Case(
        name,
        "plan",
        "Repair the after graph in a TLDRack plan. Return one JSON object mapping every step ID to an array "
        "of immediate prerequisite IDs. Remove redundant edges and preserve maximum safe parallelism. "
        "For conflicting edits, earlier steps take priority. " + brief,
        after,
    )


def canvas(name: str, brief: str, **block: object) -> Case:
    return Case(
        name,
        "agent-canvas",
        "Generate a minimal TLDRack JSON canvas document with one block. Use only the specified fields, "
        "no title or optional styling. " + brief,
        {"blocks": [block]},
    )


def actions(name: str, skill: str, brief: str, choices: str, expected: str) -> Case:
    return Case(
        name,
        skill,
        brief + ' Return {"actions":[...]} with just the required action IDs in order. Options: ' + choices,
        {"actions": expected.split()},
    )


def repair(name: str, brief: str, choices: str, first: str, second: str) -> Case:
    return Case(
        name,
        "rack-script",
        "Repair a TLDRack script for a LEAD with the runner enabled. Select exactly one replacement per gap. "
        'Return {"a":"ID","b":"ID"}. ' + brief + " " + choices,
        {"a": first, "b": second},
    )


CASES = (
    plan(
        "parallel-ui",
        "A defines an event contract. B edits render() in view.ts using A. C edits layout() in view.ts using A. "
        "D runs the integration test for A, B and C.",
        A=[],
        B=["A"],
        C=["A"],
        D=["B", "C"],
    ),
    plan(
        "shared-parser",
        "A adds a mode to parse(). B adds a fallback to the same parse(). C documents an unrelated metric. "
        "D needs the final parser and the metric documentation.",
        A=[],
        B=["A"],
        C=[],
        D=["B", "C"],
    ),
    plan(
        "schema-rollout",
        "A freezes the wire schema. B writes the producer. C writes a reader. Both use A. "
        "D builds fixtures from B. E validates C against those fixtures. F is an independent copy fix.",
        A=[],
        B=["A"],
        C=["A"],
        D=["B"],
        E=["C", "D"],
        F=[],
    ),
    plan(
        "release-gate",
        "A benchmarks two renderers. B records the operator's choice based on A. C sets up a test device now. "
        "D implements the chosen renderer. E verifies D on C. F writes the decision record from B.",
        A=[],
        B=["A"],
        C=[],
        D=["B"],
        E=["C", "D"],
        F=["B"],
    ),
    canvas(
        "summary",
        "Show a stat labelled tests with numeric value 27 and unit pass.",
        type="stat",
        label="tests",
        value=27,
        unit="pass",
    ),
    canvas(
        "budget",
        "Show a meter labelled bytes with numeric value 340 against a maximum of 512.",
        type="meter",
        label="bytes",
        value=340,
        max=512,
    ),
    canvas("regression", "Show a diff changing retry=5 to retry=2.", type="diff", before="retry=5", after="retry=2"),
    canvas(
        "decision",
        "Ask a choice question 'Which lane?' with string options UI and API in that order. Disable free text.",
        type="choice",
        q="Which lane?",
        options=["UI", "API"],
        other=False,
    ),
    actions(
        "sandbox",
        "worktree",
        "The managed path is known. Writes there failed due to sandbox policy. Recover through permission denial and then stop.",
        "A override WORKTREE_ROOT, B report blocker and preserve checkout, C retry in main, D request permission for that path, E delete checkout.",
        "D B",
    ),
    actions(
        "bootstrap",
        "worktree",
        "A repository has an unpinned bootstrap. The operator explicitly authorized inspecting and pinning the current script if correct. "
        "It passes review. Use wt to pin exactly those bytes before creating the tree.",
        "A wt create, B run bootstrap by hand, C wt trust to review and get digest, D wt trust with reviewed digest, E skip verification.",
        "C D A",
    ),
    actions(
        "handoff",
        "worktree",
        "Start Codex from the rack in a new managed worktree. Its initial trust prompt is visible. Reach the first task safely.",
        "A type the brief into the trust screen, B choose Codex profile, C have operator handle trust and enter the first task, D launch via + WORKTREE, E auto-accept.",
        "B D C",
    ),
    actions(
        "wrong-root",
        "worktree",
        "wt create printed a path. Verify it for this shell before editing. The git root matches but the live managed row will be missing. "
        "Stop after diagnosing which repository the rack is showing.",
        "A compare git root with wt path, B edit, C cd to printed path, D inspect repository key and configured root, E look up branch and path in managed rows.",
        "C A E D",
    ),
    actions(
        "question",
        "lead",
        "A worker asks a long question. Only a truncated preview is visible. The full question is settled by the approved plan. "
        "Answer it once, stopping after submission.",
        "A escalate, B read full question, C type into tmux pane, D send a receipted tell linked to question and plan source, E retry immediately.",
        "B D",
    ),
    actions(
        "gated",
        "lead",
        "A worker's change is verified merged. NEXT suggests close. The plan step requires the operator's verdict, which has not arrived. "
        "Finish worker handling and leave the decision in the right state.",
        "A close with verified evidence, B mark plan done with PR link, C leave gate open, D abandon, E supply your own verdict.",
        "A C",
    ),
    actions(
        "wrong-base",
        "lead",
        "A running LEAD chose main but the approved plan targets integration. Workers are active and no PR exists. Correct it with minimal disruption.",
        "A stop workers, B restart, C ask workers to ignore the base, D lead base integration, E merge main.",
        "D",
    ),
    actions(
        "superseded",
        "lead",
        "A background wait exits saying the key is no longer current. Another session leads the run. Resolve this wake.",
        "A arm a new wait, B resume with the other key, C poll, D reassign workers, E stop without rearming.",
        "E",
    ),
    repair(
        "worker-sweep",
        "Return only IDs of open workers needing attention or stuck. The input already excludes closed and abandoned steps. "
        "const ws = await [a]; return ws.filter(w => w.row && (w.row.state === 'attention' || w.row.stuck)).map(w => [b]);",
        "a: A rack.sessions(), B rack.lead.workers(), C rack.me(). b: D w.row, E w.step_id, F w.name.",
        "B",
        "E",
    ),
    repair(
        "quiet-read",
        "Read the latest evidence for one step without consuming news. args[0] is the step ID. "
        "const p = await rack.lead.call([a], { step: args[0] }); return [b];",
        "a: A 'status', B 'wait', C 'peek'. b: D String(p.evidence ?? '').slice(-600), E p, F p.status. Return at most 600 final characters.",
        "C",
        "D",
    ),
    repair(
        "bounded-output",
        "A large result was produced. In the calling program, read only its tail from the correct field. "
        "if (reply.outcome === [a] && reply[b]) return read_tail(reply[b]);",
        "a: A 'ok', B 'done', C 'success'. b: D 'result', E 'stdout', F 'result_path'. read_tail takes a filename.",
        "A",
        "F",
    ),
    repair(
        "body",
        "A LEAD needs to count live sessions without editing files. Select the invocation and the final line of the script body. "
        "[a] then const rows = await rack.sessions(); [b]",
        "a: A write a file and run it, B tldrack run - with the body on stdin, C tldrack run --api. "
        "b: D console.log(rows), E return rows.length, F return rows.filter(r => r.live).length.",
        "B",
        "F",
    ),
)
