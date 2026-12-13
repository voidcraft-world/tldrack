"""Who may use the script runner: the rack's switch, and one session's explicit opt-in to the trial.

TWO YESES, BOTH ASKED AT EXECUTION. The runner is experimental (the package docstring), so a session
uses it only while BOTH hold:

1. the rack's switch, `script_runner` (`features.py`), off on every install until the operator turns
   it on for their own rack; and
2. the session's own opt-in, chosen at its launch and stamped on its tmux session in the same invocation
   that starts it (`profiles.spawn_argv`). Two launches take it, both on the same rules and through the
   same spawn (main.py `spawn_session_now`): `/spawn {"runner_trial": true}` (the rack's RUNNER: a plain
   session) and `/lead/launch {"runner_trial": true}` (LEAD+RUNNER: a LEAD, whose run then keeps the
   choice for a RESUME: lead/runs.py § THE SCRIPT RUNNER TRIAL).

Neither is remembered as "on": `RunnerSwitch` reads both at every ask, so switching the rack off
refuses an opted-in session's next run and its next prompt stops naming the runner, with no restart and
no session touched. A session is never opted in by default, by a preset, by its parent or by a name: a
trial LEAD's workers are not in the trial (lead/service.py `_spawn` sends the worktree plugin no opt-in,
and that plugin's `/create` forwards none), so its comparison is of the lead's own conversations.

THE OPT-IN IS BOUND TO LINEAGE, NOT TO A NAME. The stamp (`RUNNER_TRIAL_OPTION`) holds the id of the
lineage it was granted to (`session_lineage.py`), and counts only while it equals the session's own
`@vc_lineage` id. So:

- a rename keeps it (tmux options and the lineage move with the session);
- a new session under a reused name has neither stamp, so it starts out of the trial;
- a restore or reopen replays it only for the record whose lineage it names, under that same lineage
  (`restore.py` `trial_bound`), so a record that predates the field, or whose lineage moved, comes back
  out of the trial;
- a stamp copied onto another session by hand names a lineage that is not that session's, and counts
  for nothing.

The stamp's name, its kinds and its cleaner live in `profiles.py` beside the other spawn stamps, so the
spawn, the snapshot and the records read one definition; what they mean is this file's.

CLAUDE ONLY, FOR THE COMPARISON. The trial compares Claude sessions with and without the runner, so
every other kind stays out: `/spawn` refuses the opt-in on another kind (AUTO picks among Claude
accounts only; a LEAD is always Claude), and `RunnerSwitch` refuses a session whose stamped profile, or
whose transcript's account, is not one of `RUNNER_KINDS`.

WHAT AN OPTED-IN SESSION HEARS. The runner is advertised in exactly one place: the answer to a Claude
`UserPromptSubmit` on the `http` relay (the only relay whose answer reaches the agent), and only while
`RunnerSwitch.session_on` says yes (`RUNNER_PROMPT`). `tldrack run` (and `--api`, which prints the API's
types) asks the bridge the same question first (`GET /script-runs/access`) and runs or prints nothing on
a no. So with the switch off no session learns of the runner, and no session in the other arm does.

WHICH ARM. While the switch is on, every eligible Claude session is in one of two arms: `on` (opted in)
or `off` (launched without the opt-in), and `RunnerSwitch.arm` says which. A session of another kind,
or any session while the switch is off, is in neither: it is not part of the comparison. The arm each
conversation was in when its prompt was answered is logged by `trial_arms.py`, the comparison's only
record of who was in which arm.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping

from tldrack.profiles import PROFILE_OPTION, RUNNER_KIND_REFUSAL, RUNNER_KINDS, RUNNER_TRIAL_OPTION, clean_runner_trial
from tldrack.session_lineage import LINEAGE_OPTION, parse_lineage

#: The trial's two arms (module docstring § Which arm).
ARM_ON, ARM_OFF = "on", "off"
ARMS = (ARM_ON, ARM_OFF)

#: The one read of a live session's stamps: lineage, opt-in, profile, joined like the snapshot's fields.
TRIAL_FIELD_SEP = "\x1f"
TMUX_TIMEOUT_SECONDS = 2

#: What an opted-in session's prompt carries while the rack's switch is on (module docstring § What an
#: opted-in session hears). Short: it rides every prompt.
RUNNER_PROMPT = (
    "Script runner (experimental, on for this session): `tldrack run FILE` (or a script on stdin) runs one "
    "Node script holding `rack`, a typed API over the rack's routes, and prints one small JSON envelope. "
    "`tldrack run --api` prints the API's types. Reach for it when several rack calls would each put "
    "their whole output in your context and you need only what they add up to."
)


#: The refusal of an opt-in while the rack's switch is off: `/spawn`'s and `/lead/launch`'s, in the same words.
SPAWN_RUNNER_OFF = "the script runner is off for this rack: switch it on in Settings first"


def kind_refusal(kind: object) -> str | None:
    """Why a session of `kind` cannot be in the trial, or None when it can."""
    return None if kind in RUNNER_KINDS else RUNNER_KIND_REFUSAL


def trial_bound(stamp: object, lineage: object) -> bool:
    """Is `stamp` an opt-in granted to `lineage` (a parsed `@vc_lineage`, or a record's)? Pure."""
    lineage_id = lineage.get("id") if isinstance(lineage, Mapping) else None
    return clean_runner_trial(stamp) is not None and stamp == lineage_id


#: `(lineage, opt-in stamp, profile id)` of a live session, or None when tmux cannot say.
TrialStamps = tuple[dict | None, str, str]


def read_stamps(session: str) -> TrialStamps | None:
    """One `tmux display-message` for the three stamps. None when the session is gone or tmux failed."""
    fields = TRIAL_FIELD_SEP.join(("#{" + LINEAGE_OPTION + "}", "#{" + RUNNER_TRIAL_OPTION + "}", "#{" + PROFILE_OPTION + "}"))
    try:
        done = subprocess.run(
            ["tmux", "display-message", "-p", "-t", f"={session}:", fields],
            capture_output=True,
            text=True,
            timeout=TMUX_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    parts = done.stdout.rstrip("\n").split(TRIAL_FIELD_SEP)
    if done.returncode != 0 or len(parts) != 3:
        return None
    return parse_lineage(parts[0]), parts[1], parts[2]


class RunnerSwitch:
    """The production `RunnerAccess` (`script_runs.py`): the rack's switch, then the session's opt-in.

    `rack_on` is the switch, asked every time. `kind_of` maps a profile id to its CLI kind (the profile
    registry's). `hinted_profile` is the profile the session's transcript belongs to, when a hook said
    (it beats the stamp: the stamp records what was spawned, the shell can run anything after).
    `stamps` reads a session's stamps (`read_stamps` when None, looked up at each ask)."""

    def __init__(
        self,
        rack_on: Callable[[], bool],
        kind_of: Callable[[object], str | None],
        *,
        hinted_profile: Callable[[str], object] = lambda _session: None,
        stamps: Callable[[str], TrialStamps | None] | None = None,
    ) -> None:
        self._rack_on = rack_on
        self._kind_of = kind_of
        self._hinted_profile = hinted_profile
        self._stamps = stamps

    def rack_on(self) -> bool:
        return bool(self._rack_on())

    def session_on(self, session: str) -> bool:
        return self.arm(session) == ARM_ON

    def arm(self, session: str) -> str | None:
        """Which arm of the trial `session` is in right now: `ARM_ON` (opted in), `ARM_OFF` (an eligible
        Claude session launched without the opt-in), or None: the switch is off, tmux cannot say, or the
        session is of a kind the trial leaves out (module docstring § Which arm)."""
        # The switch first: off, nothing of the session is read at all.
        if not self.rack_on():
            return None
        stamped = (self._stamps or read_stamps)(session)
        if stamped is None:
            return None
        lineage, stamp, profile = stamped
        if kind_refusal(self._kind_of(profile)) is not None:
            return None
        hinted = self._hinted_profile(session)
        if hinted is not None and kind_refusal(self._kind_of(hinted)) is not None:
            return None
        return ARM_ON if trial_bound(stamp, lineage) else ARM_OFF
