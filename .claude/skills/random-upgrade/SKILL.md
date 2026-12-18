---
name: random-upgrade
description: Propose a mix of TLDRack improvements for “random upgrade”, “grab bag” or “surprise me”. Show up to five quick fixes, one experiment and two larger changes. Wait for approval before editing.
---

# Random upgrade

Use this in the TLDRack checkout. An optional path narrows the draw. A mix like `3/1/1`
sets the quick-fix ceiling, experiment count and larger change count, respectively.
The quick-fix ceiling never exceeds five.

## Find candidates without editing

Read `.claude/upgrade-slates.md` first. Exclude previous picks, including rejections,
unless the operator reopens one. Check current worktrees and plans for overlaps.
Leave assigned or pinned work alone.

Aim for 25 distinct candidates across these sources, fewer in a narrow scope.
Confirm each against the code. A warning alone is not a reason to change a file.

- `python3 scripts/quality.py maintenance` reports drift, growth and possible unused assets.
- `python3 scripts/duplication.py` finds repeated code, diagnostics and comments when
  the root Node tools are installed. Skip unavailable tools and say which ones.
- Compare operator instructions with current UI labels and CLI help. Read two or three
  less familiar areas, including tests. Check `docs/FEATURE_TODOS.md` for proposals.

## Draw and pause

Sample within each tier. Favor areas absent from the last two draws and different
projects. Keep picks in separate files. Drop weak candidates and disclose any shortfall.

1. **Zero to five quick fixes.** Each is obvious in one file and leaves behavior intact.
   Show only worthwhile fixes. If safety needs investigation, move the idea up a tier.
2. **One experiment.** Name the comparison, evidence and stopping point. A negative
   result is useful. Evaluate without installing or adopting anything.
3. **Two larger changes.** Prefer one refactor and one visible improvement. Each
   should be reversible and small enough for this session.

Show the date and pool size, then one numbered line per pick grouped by tier.
Include a path and the benefit. Number consecutively across tiers, even when a tier
is empty. Offer `approve`, `swap N` (one pick) and `reroll tier N` (one group).
Redraw from the unused pool and keep the other picks. **Stop before any edit**,
including the ledger, until the operator approves the selection.

For “plan first”, collect the remaining decisions with the slate, then follow
`.claude/skills/plan/SKILL.md`. Approval to plan alone does not authorize implementation.

## After approval

Follow the checkout guide for worktrees, affected tests, purity and pull requests.
Start with the approved quick fixes. Stop the experiment at its agreed limit and
record ADOPT, REJECTED or INCONCLUSIVE with the evidence. Ask before adding a
dependency, service or cost.

Append the dated draw and one outcome per pick to `.claude/upgrade-slates.md`.
Mark explicit rejections with `REJECTED`. Keep only public evidence and repository
paths. Include the ledger in the change. Report checks, any rebuild needs and what
the operator can verify.
