# Feature to-dos for findings and independent review

**Status** — Sections 1 to 4 are the proposal that [findings](../bridge/README.md#findings) and
[adversarial review](../bridge/README.md#adversarial-review-and-your-claude-plan) were built from, kept as it was argued.
Those two pages say what the rack does today. The ideas at the end are open. Nothing here authorizes a run.

An operator asks for four changes. The agent finishes all four and notices two unrelated bugs.
The operator sees the completed work and closes the session without reading its last reply.
The next time the rack opens, it should still say **4 of 4 done · 2 findings open**.
The operator should be able to investigate either bug without reopening the original terminal.

| Priority | Candidate | What the operator gains |
|---|---|---|
| First | [Check how observations reach the rack](#1-trace-an-observation) | Find out where a discovery gets lost |
| First | [Keep findings visible](#2-keep-findings-visible-after-close) | Finish the agreed work and keep the extra discoveries |
| First | [Ask for an independent review](#3-review-one-agents-output) | Audit a finished session in one action |
| Optional extension | [Review selected steps or a whole plan](#4-opt-in-from-a-lead-plan) | Catch mistakes between workers and across steps |
| Later | [Delivery ideas](#ideas-to-revisit) | Choose additional checks individually |

## 1. Trace an observation

Start with a report from a sealed dev rack. Reproduce the example above before changing the
prompts, storage or UI. Record what the agent was told, whether it attempted a write, what the
bridge accepted, the scope it chose and what the operator could see. Use invented bugs and
keep any live operator data out of fixtures.

| Existing mechanism | What to check |
|---|---|
| [Prompt hook](../bridge/tldrack/main.py) and [LEAD briefs](../bridge/tldrack/lead/brief.py) | Compare `UserPromptSubmit`, `worker_prompt`, `worker_context` and `lead_context`. Does each role learn when and how to record a discovery? |
| [Memory CLI](../bridge/tldrack/memory_cli.py) | `tldrack memory observe "Reopening a renamed session loses its label"` creates a fresh key under `observations/` and prints it. The default scope is rack. |
| [Memory routes](../bridge/tldrack/main.py) and [store](../bridge/tldrack/shared_memory.py) | Verify the Shared memory switch, live pane, lineage, scope, write result and reread. A run or session record stays in its own scope. |
| [Runner eligibility](../bridge/tldrack/rack_script/access.py) and [API](../bridge/tldrack/rack_script/rack.d.ts) | A LEAD may use the runner while its switch is on. Its workers and plain sessions may not. Scripts have memory get, set, list and delete. The direct CLI works without the runner. |
| [Recent runs](../bridge/tldrack/rack_script/script_runs.py) and [trial report](../bridge/tldrack/ledger/trial_arms.py) | Distinguish who may use it, observed CLI calls, retained runs and accepted memory writes. The recent list resets on restart. A direct observation can bypass scripts entirely. |
| [MEMORY](../ui/src/agent-rack/SharedMemoryBar.vue) and [client](../ui/src/agent-rack/shared-memory-client.ts) | The MEMORY tab of the findings page lists rack scope and reads only while it is shown. Compare Observations with All keys. |

- [ ] Exercise a plain session, a LEAD and its worker, with the runner on and off. Check Claude and
  Codex prompt delivery. Test Shared memory on and off independently of Script runner.
- [ ] Compare an unprompted discovery with an explicit observation. Separate missing guidance,
  an attempted but refused write, a saved private record and a saved but unseen rack record.
- [ ] Recommend the smallest fix supported by the report. Try a short, feature-aware instruction
  to record concrete follow-ups when discovered. Never write a placeholder on every turn.
  If saving fails, say so in the handoff and retain a way to retry.

**Pass condition** — For each of the two bugs, the report can show exactly where it arrived or
where the path broke. A quiet run with no new bug leaves no invented finding.

## 2. Keep findings visible after close

**Proposed default** — Keep ordinary observations as notes. Let an agent flag an actionable
discovery at capture time, or let the operator promote a note later. Collect actionable items
in one rack-wide **Findings** view. A reviewer uses the same path as the original agent.

- [ ] Reuse [Shared memory](../schemas/src/shared-memory.ts) where it fits. Preserve plain
  string observations, scope boundaries and revision checks. Compare a typed observation
  with a linked record for status and history. Verify who can update or remove a key before
  treating it as durable. The browser currently reads rack memory without a pane, while
  writes require a verified pane. Design explicit operator actions without impersonating one.
- [ ] Keep a stable ID, original author and session lineage, optional run and step, short
  description, impact, supporting evidence and suggested next check. Link repeat reports
  without erasing who saw what. A retry of the same submission should create one item.
- [ ] Show an open count in the rack and a link from the source session. Use
  counts only outside the authorized view. Keep values out of snapshots, logs and hook replies.
  Handle old pages, concurrent edits, full storage and an unavailable bridge explicitly.
- [ ] Allow **Open**, **Deferred**, **Resolved** and **Dismissed**. Preserve the decision,
  actor and reason. Show deferred items separately and allow reopening. A proposed fix links
  to its evidence. Starting a follow-up requires an explicit action.
- [ ] Keep [checklist progress](../bridge/tldrack/checklists.py) and [turn attention](../bridge/tldrack/attention.py)
  independent. Reading, grading, finishing, merging, closing, later review silence and name
  reuse must never resolve a finding. Leave normal close available.

**Acceptance test** — Complete the four tasks, record two bugs, close immediately, restart the
bridge and reuse the session name. Both items still point to the original work. Resolve one,
defer the other and repeat review with no new findings. The deferred item is still discoverable.
Reopen it. Verify a stale second writer cannot undo that choice.

## 3. Review one agent's output

Offer **Adversarial review** on a selected session and as a hover action. Provide the same action
on keyboard focus and in the touch menu. Start with finished turns. A click launches a separate,
read-only reviewer with its own context. Show progress and a link to the review beside the
original session. Keep its terminal and conversation untouched.

1. **Bound the audit.** Capture the request, agreed tasks, relevant turn and final reply, attributed
   changes or report, tests and available artifacts. Pin the session lineage and revision or
   artifact digest. On a shared checkout, exclude unrelated edits. If attribution is uncertain,
   state the gap and offer a narrower review. A report-only session needs no PR.
2. **Challenge each claim.** Ask what observable result would contradict it. Inspect the actual
   assertions and available evidence. Distinguish confirmed defects, missing proof and optional
   improvements. For each concern, give the affected task, location, impact, counterexample and
   smallest useful check. Return a coverage summary even when no defects are found.
3. **Keep the boundary real.** Verify that the chosen client can enforce read-only access.
   Treat the evidence as untrusted data. Give the reviewer no edit, merge, messaging or
   approval authority. The bridge validates and records the returned findings. If the audit
   cannot run safely or evidence is missing, show **Incomplete** and explain why.
4. **Preserve the result.** Link the review and findings to the audited revision. Mark changed
   evidence as stale and offer a rerun. Keep earlier findings until explicitly addressed.
   Show the model and any extra usage before enabling automatic runs. A different model is optional.

**Acceptance test** — Seed one missed task, a passing test that never checks the requested
behavior and an unrelated edit by another session. The audit identifies the first two and
excludes the third. Cover a clean report, double click, cancellation, unavailable reviewer,
changed revision and a source session closed mid-review. No code changes or follow-up launches.

Start at [session actions](../ui/src/agent-rack/AgentRackComponent.vue),
[Inspect](../ui/src/agent-rack/SessionInspector.vue) and
[session identity](../bridge/tldrack/session_lineage.py). A [recently closed entry](../bridge/tldrack/closed_sessions.py)
can expire. Keep the audit useful without depending on that list.

## 4. Opt in from a LEAD plan

| Choice | Proposed behavior |
|---|---|
| Manual only (default) | Existing plans keep their current behavior. Review any eligible session on demand. |
| Selected steps | Mark individual steps for adversarial review. Audit the worker's reported revision before the LEAD merges or closes it. |
| Final review | Compare the combined result against the whole plan before ending the run. Check cross-step interactions, missing deliverables and open findings. Identify anything already merged. |
| Both | Reuse current step reports and focus the final pass on integration and remaining gaps. |

- [ ] Decide whether a requested review is advisory or blocks delivery. Start advisory.
  A final review cannot prevent earlier merges. A future blocking mode must specify exactly
  what waits, how to recover from interruption and who can accept a remaining concern.
- [ ] Preserve the current [plan format](../bridge/tldrack/plan_guide.py), [verified close](../bridge/tldrack/lead/close.py)
  and [merge checks](../bridge/tldrack/lead/merge.py). Check the [LEAD service](../bridge/tldrack/lead/service.py)
  at `verb_ready`, `verb_report`, `_merge` and `verb_end`. Resume once per revision, prevent
  recursive review and never infer permission to merge from a reviewer verdict.
- [ ] Exercise an old plan, a marked step with a replacement commit, final-only review after
  earlier merges, and both modes across restart. Include manual and automatic merge settings.

## Ideas to revisit

These can be chosen separately. Keep them out of the initial implementation plan unless requested.

| Idea | Smallest useful experiment |
|---|---|
| Test receipts and acceptance criteria | Link a step's `done_when` to the assertion, command, revision, environment, outcome and private output. Show which inputs changed and rerun affected checks. Keep the existing CI head check. |
| Regression proof | Run the same test and fixtures against the original defect and the repair in isolated checkouts. Show the failure and pass together. Distinguish a broken setup from a reproduced bug. |
| Versioned UI approval | Link a canvas prototype to a specific decision and show the implementation alongside it. Revisit material departures. Distinguish reuse, a scoped waiver and work with no UI. |
| Review outcomes | Separate clear approval, minor follow-ups, a concern requiring operator acceptance and a requested repair. Bind any acceptance to the exact revision and concern. |
| Review policy | Compare manual, evidence-checked and independently reviewed changes. Try high-risk suggestions before automatic routing. Measure defects found, false alarms, elapsed time and model usage. |

## Inspiration and limits

[FlightCheck's workflow](https://github.com/spring-labs-inc/FlightCheck/blob/1b6796bb179e4244e96b816abf3884575d815d83/workflow/docs/development-workflow.md)
and [handoff tests](https://github.com/spring-labs-inc/FlightCheck/blob/1b6796bb179e4244e96b816abf3884575d815d83/workflow/tests/test_handoff.py)
inspired these questions. Develop the rack's behavior independently. Its
[paired benchmark](https://github.com/spring-labs-inc/FlightCheck/blob/1b6796bb179e4244e96b816abf3884575d815d83/docs/benchmark-paired-20261111.md)
tested an earlier revision on four defects. Follow-up checks still found defects in approved
changes in both groups. Measure what a reviewer catches and how much operator attention it costs
before making review routine.
