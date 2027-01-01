"""Who may use the script runner: a LEAD, while the operator has the runner on for this rack.

TWO FACTS, BOTH ASKED AT EXECUTION. The runner is experimental (the package docstring), so a session uses it
only while BOTH hold:

1. the rack's switch, `script_runner` (`features.py`), off on every install until the operator turns it on for
   their own rack; and
2. the session leads (`lead/service.py` `is_lead`). Nothing is chosen at a launch and nothing is stamped on a
   session: the role is the whole answer, so a RESUME, an adoption, a rename and a restore need no rule here.

Neither is remembered as "on": switching the rack off refuses a lead's next run and its next prompt stops naming
the runner, with no restart and no session touched; switching it on reaches the leads that already run.

WHY A LEAD AND NOBODY ELSE. What the runner saves is the output of rack calls, and a lead is the session that makes
them: it reads many workers at once. A worker or a plain session makes a few, and would carry `RUNNER_PROMPT` on
every prompt for nothing.

It was a trial first: a launch opted one session in, and the rack compared it with the sessions beside it. The
operator ended that on 2026-12-31, because nearly every lead was opted in and too few were left to compare. What it
recorded is kept and can still be read: `trial_arms.py`.

WHAT A LEAD HEARS. The runner is advertised in exactly one place: the answer to a pane-resolved `UserPromptSubmit`,
and only while `RunnerSwitch.session_on` says yes (`RUNNER_PROMPT`). `tldrack run` (and `--api`, which prints the
API's types) asks the bridge the same question first (`GET /script-runs/access`) and runs or prints nothing on a no.
"""

from __future__ import annotations

from collections.abc import Callable

#: What a lead's prompt carries while the rack's switch is on (module docstring § What a lead hears). Short: it
#: rides every prompt.
RUNNER_PROMPT = (
    "Script runner (experimental, on for this session): `tldrack run FILE` (or a script on stdin) runs one "
    "Node script holding `rack`, a typed API over the rack's routes, and prints one small JSON envelope. "
    "`tldrack run --api` prints the API's types. Reach for it when several rack calls would each put "
    "their whole output in your context and you need only what they add up to."
)


class RunnerSwitch:
    """The production `RunnerAccess` (`script_runs.py`): the rack's switch, then the session's role. Both are
    callables, asked every time."""

    def __init__(self, rack_on: Callable[[], bool], is_lead: Callable[[str], bool]) -> None:
        self._rack_on = rack_on
        self._is_lead = is_lead

    def rack_on(self) -> bool:
        return bool(self._rack_on())

    def session_on(self, session: str) -> bool:
        # The switch first: off, nothing of the session is asked at all.
        return self.rack_on() and self._is_lead(session)
