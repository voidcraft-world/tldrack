"""The LEAD launch: a rack session that runs a planned feature through worker sessions.

The rule this package follows: the bridge keeps the state and does the watching; a coordinator
never polls and never keeps state only in its conversation.

Who owns what here:

- `runs.py` — runs, steps, worker questions and events in rack.sqlite, the step state machine, NEXT,
  the reaction to an operator's answer (reopen, unpark), which commits with the answer, a lead's
  merge setting (§ THE MERGE SETTING), and the operator's hold on a run (§ A HELD RUN).
- `shadow.py` — opt-in measurement of the first routine choice on a merge wake.
- `advance.py` — which NEXT actions a lead may batch and when a wake needs judgment.
- `close.py` — the verified close: the truth table a worker session must pass before the bridge
  kills it, and the one way a step published by hand still closes. Pure; the facts are gathered by the service.
- `watcher.py` — the zero-token watcher: live facts in, events out, one wake line per batch; it also
  names the worker that never started.
- `merge.py` — `lead merge`: the checks the bridge runs before it merges a step's PR under AUTO-MERGE, the
  repository's merge method, and why merge comes before close.
- `brief.py` — every text an agent reads: the worker prompt, the launch prompt, `lead status`, the wake.
- `review_choice.py` — the reviews the operator allowed at a launch: the choice, and whether a run may take it.
- `reviews.py` — the reviews a run reserves against that choice: one per target and revision, inside its calls.
- `step_review.py` — the review of a chosen step: what of it is sent, and how long a merge or a close waits for it.
- `final_review.py` — what a whole run came to, reviewed against its plan before the run ends.
- `routing.py` (core, `tldrack/routing.py`) — which profile a worker step runs on (rung 7).
- `subscription.py` — subscription logins only.
- `models.py` — the model a lead runs on and the one, never stronger, its workers and subagents run on.
- `service.py` — the routes' logic, wired to the bridge by main.py; the two wakes, typed into the lead's pane
  (§ THE WAKE) and handed to its harness by a background `lead wait` (§ THE BACKGROUND WAIT).
- `state_reuse.py` — what one `GET /lead/state` may reuse, and why the next one reuses none of it.
- `keys.py` — a lead's key: what authorizes a LEAD verb wherever the lead's conversation runs, and how it is
  issued at launch, rotated on RESUME and adoption, revoked at the end and re-bound from the lead's pane.
- `names.py` — a lead's tmux name, built and recognised in one place (it wears a topic label, never a rename).
- `rehearsal.py` and `rehearsal_cli.py` — disposable integration merges, affected checks and optional worker notices.
- `cli.py` — `tldrack lead …`, the only door agents use.
"""
