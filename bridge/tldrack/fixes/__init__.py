"""Fix jobs: one agent on one problem or one lesson, from the operator's FIX to its pull request.

The rule this package follows: only the operator starts a job, and a job ends in a pull request. Nothing merges unless the
START that made the job said so (`finish.py`): then the bridge merges it and resolves its problem, never the agent. A verified merge can apply a lesson.

Who owns what here:

- `wire.py`: the routes, the bounds, the words and the changes a job can make. The Python twin of `schemas/src/fixes.ts`,
  which owns the shapes and the why.
- `landed.py`: `POST /fixes/landed`, whether a fix is on its default branch. Asked by the page, the finisher
  and a job that waits.
- `store.py`: the jobs, their moves, the operator's presses and the limit, in rack.sqlite. It starts nothing.
- `engine.py`: the one thing that starts a job's session, and what it says of the sessions that are there.
- `pull_waits.py`: the pull requests that a queued job waits for, when its problem is only there. It asks on a thread of its own.
- `finish.py`: the one thing that merges: what must hold, the pace, the repairs, and what follows the merge.
- `finishes.py`: what is kept of that, so that it survives a stop at any moment.
- `own_checks.py`: whether a pull request changes what its own checks take their verdict from.
- `worktrees.py`: how a job gets its worktree and its session from the worktree plugin.
- `requests.py`: what a request may say.
- `service.py`: what every other route answers: the operator's presses, a page's reads, and a job's session by its pane.
- `repository.py`: which repository a problem is about, or that nobody can tell. A lesson has its own.
- `brief.py`: what a job's agent reads: the reports or the lesson, and its rules.
- `cli.py`: `tldrack fix`, the agent's half.

A new module adds its line here.
"""
