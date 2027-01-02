---
name: plan
description: Write, convert or run a tldrack HTML plan with phases, dependencies, checks and models. Use for implementation planning across sessions or a brief naming tldrack plan.
---

# Plan — one file that is the plan

A tldrack plan is ONE self-contained `.html` file. Its data is a JSON block; the page, the rack's PLAN
card and every step's brief are drawn from that block. The format has one owner:

```bash
tldrack plan guide        # every key, the text subset, every verb
```

Read it before writing a plan. This skill is the method around it. The why of each rule:
`bridge/tldrack/plan_doc.py`.

## Writing a plan

1. **Ground it first.** Read the code the plan changes. Name what exists to reuse, with its path. A
   step that rests on something nobody measured says so, or a measuring step comes first.
2. **Ask first, everything, once.** Before a step exists, ask the operator every question that is
   theirs, in one round with your pick first, and end the turn. What to ask, how, and where each
   answer is kept: owned by `tldrack plan guide` § ASK FIRST — see the note there. On the rack:
   - **With an agent canvas, ask there**: one `choice` per question (your pick as the first option,
     what each answer changes as its `hint`), a `table` of what you decided without asking, and one
     SEND for all of it. `.claude/skills/agent-canvas/SKILL.md` § Asking owns the blocks.
   - **With no canvas**, AskUserQuestion, four questions a call, calls back to back until every
     question is out. Never both for one round.
   - Ten questions the operator answers in one sitting are the job done well. Three, with the
     rest guessed, is the failure this step exists for.
3. `tldrack plan new docs/plans/<name>.html --title "What it delivers"`, then fill in the block,
   its `decided` section first.
   The branch it lands on and the most sessions at once go in `run`, which a lead starts with, never only in `rules`.
4. **Steps are one session each**, sized `XS` to `L`; split anything larger. A step names its files,
   the exact change by function, the test, and one `done_when` line an observer can check. Whoever
   runs it has only its brief. For a committed change, add `checks` where a file or a named CI
   job proves an outcome. The list and limits are in `tldrack plan guide`. Preview with
   `tldrack plan verify 1.2` after committing. Keep operator decisions gated.
5. **A model per step, by what the step decides.** The strongest model gets a step that designs a
   contract, a format or a schema other steps build on. A step that follows a written contract goes
   to a cheaper one. If every step is on the strongest model, the contracts are not written yet.
6. **`after` holds only real dependencies.** A wave is never written: it is a step's depth in the
   `after` graph, so each extra entry moves the step one wave right. Two steps that edit the same
   function depend on each other; two that edit different functions of one file do not.
7. **What could not be asked today is a step**: `"gate": "operator"`, with the decision written as a
   question and your pick first. Only for a decision that waits on something the plan measures or
   builds; one that could be answered now belonged in step 2.
8. `tldrack plan check --plan <file>`, fix every line it prints, then `tldrack plan draw --plan <file>`.
9. Open the file and read the chart at 100% in both themes. Then register it on the artifact shelf:
   `.claude/skills/agent-canvas/SKILL.md` § Generated files owns that.

Write the block and your own prose only. The style and script between the marker comments are stamped
by `draw`; a hand edit there is lost on the next one.

## Running a plan

```bash
tldrack plan next                 # what can start now, and the model each step wants
tldrack plan brief 1.2            # one step and the rules: never load the whole plan to run one step
tldrack plan claim 1.2            # this session holds it
tldrack plan done 1.2 "PR #7"     # done, with its proof
```

- Every verb takes `--plan <file>`; without it the rack says which plan this session follows.
- **The plan's state lives in the main checkout's copy.** A path inside a worktree means that copy, each
  change holds a lock, and a step's pull request never carries the plan. Never tick a step by editing
  the file.
- `done` is refused while a step it follows is not done. That is the plan's order, not a bug.

## From the rack

The operator reaches plans without a command. **PLANS** (beside TRAINING in the canvas pane) lists every
plan the rack knows, opens each one's page and starts a lead on one. Its **NEW PLAN** and **IMPORT PLAN**
buttons can start a new session with the request after two presses, or leave a draft in a live
session for the operator to send. A NEW PLAN request has two waits in it: "ask me … and wait for my answers" before
you write a step, and "show me the plan and wait" at the end. Do both. Do not start a step.

## Under a LEAD

Add with `tldrack lead step add S1 --plan-step 1.2`. Workers report, never tick. Verified work
ticks ungated steps. At an operator gate only the operator's words let the lead run
`tldrack plan done 1.2 "<verdict>"` after close with proof.

## An existing Markdown plan

`tldrack plan import docs/old-plan.md --out docs/plans/<name>.html` converts `### [ ] 1.1 · Title`
steps and their `- **Key:** value` bullets once, and prints what it counted and what it had to cut.
After it the Markdown is stale. A run already started on that Markdown follows the new plan.
`tldrack lead start --plan old-plan.md` runs the same conversion by itself, beside the original.

## Pitfalls

- **A plan written before its questions were answered** argues for itself: the operator then
  reviews a chart, not a decision. Ask, wait, then write.
- **One question a turn** spends the operator's attention once per question. One round, all of it.
- **A list of steps with no real `after` edges** draws one tall wave and tells nobody what can start.
- **Planning is not building.** Writing the plan changes no application code; a fix noticed on the
  way becomes a step.
- **A new dependency, vendor, credential or recurring cost** is a gated step with its cost stated,
  never a line inside another step's `change`.
