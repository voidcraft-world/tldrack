"""A quiet turn: the agent's own word that the turn it is ending has nothing for the operator.

THE PROBLEM. A rack that works by itself ends turns nobody asked for: a LEAD woken by a worker's
close, a session woken by its own background task, a worker answering its lead. Each one ends like
a reply to the operator, so the row is marked as a reply to read (💬), and a mark on every turn end
of a working rack is wallpaper (`attention.py` measured the same of ⚠️). The rack cannot tell such a
turn from one that matters by its length or its words. The agent can: it knows whether it changed
anything the operator has to read, decide or act on.

THE DECLARATION IS A COMMAND, NOT A PHRASE. `tldrack turn quiet`, run by the agent before its last
message. A marker in the reply ("nothing to report") would have to be matched as text, and a model
writes a sentence where an exact token is asked for; a command either ran or did not. The caller is
its pane (`X-VC-Pane`), never an argument, like every agent command.

── WHICH TURNS MAY BE QUIET ──────────────────────────────────────────────────
Only a turn the operator did not start. A turn that holds a human prompt has a reader by
definition: they asked. So the bridge follows each session's turn through its hooks (`after`):

- a `UserPromptSubmit` the operator typed makes the turn theirs (`OPERATOR`), whatever it was;
- one that is a rack wake, a task notification or a peer's message (`attention.prompt_origin`)
  opens a turn that may be declared (`OPEN`), unless the operator's prompt is already in it;
- `declare` moves `OPEN` to `DECLARED` and refuses everything else, with a sentence;
- `Stop` turns `DECLARED` into `ENDED`, which is what the row shows, and forgets anything else;
- a turn that fails, is interrupted or loses its session is never quiet: something happened.

A turn the bridge did not see start (it restarted meanwhile) is refused like the operator's own:
when in doubt the reply stays marked.

── WHAT QUIET CHANGES, AND WHAT IT NEVER DOES ────────────────────────────────
A row whose turn ended quiet carries `quiet: true` until its next turn. The rack does not mark that
turn end as a reply to read, and the phone digest does not list it as done work.

It never hides open work. Laya judges a quiet turn like any other, and a ⚠️ or an answer to read is
drawn as always: the declaration is the agent's opinion of its own turn, and the reason Laya exists
is that an agent's opinion of its own turn is not enough. A quiet turn Laya calls open is the
disagreement worth reading.

── WHO IS TOLD ───────────────────────────────────────────────────────────────
Nobody until the operator switches Quiet turns on (`features.py` `quiet_turns`, experimental, off by
default). On, `HINT` rides the hook answer of every prompt the operator did not type, and only
those: a turn they started cannot be quiet, so naming the command there would be bytes for nothing.
Off, the route refuses and no session hears of it. The turn is followed either way, so switching it
on takes effect at the next prompt.
"""

from __future__ import annotations

#: `POST`: the caller's pane declares its running turn quiet. No body.
QUIET_ROUTE = "/turn/quiet"

#: The running turn holds the operator's prompt · may be declared · was declared · ended quiet.
OPERATOR, OPEN, DECLARED, ENDED = "operator", "open", "declared", "ended"

#: Hooks after which no turn of this session is quiet or can be: it failed, was cut short, or the
#: conversation began or ended.
RESETS = frozenset({"SessionStart", "SessionEnd", "StopFailure", "Interrupt"})

#: What a session hears on a prompt the operator did not type (module note § WHO IS TOLD).
HINT = (
    "The operator did not start this turn. If it ends with nothing they need to read, decide or act on, run "
    "`tldrack turn quiet` before your last message, and the rack will not mark the turn as a reply to read. "
    "Open work is flagged either way."
)

#: Why a declaration was refused, by code: the sentence the caller reads.
REFUSALS = {
    "operator_turn": "the operator started this turn, or the rack did not see it start: its reply stays marked for them",
    "no_turn": "no turn is running in this session: there is nothing to declare",
}


def after(value: str | None, event: str | None, state: str, origin: str | None = None) -> str | None:
    """A session's quiet value after one write of its state. Pure.

    `event` is the hook that wrote it, None for a write no hook made (the state arbiter's correction,
    a legacy status report). `origin` is the prompt's (`attention.prompt_origin`), read only on a
    `UserPromptSubmit`."""
    if event in RESETS:
        return None
    if event == "UserPromptSubmit":
        if origin == "human" or value == OPERATOR:
            return OPERATOR
        return DECLARED if value == DECLARED else OPEN
    if event == "Stop":
        return ENDED if value == DECLARED else None
    if value == ENDED:
        return None if state == "busy" else ENDED  # a turn began with no prompt hook: the quiet one is over
    # A turn the arbiter saw end with no Stop is over, undeclared: a missed hook is never a quiet turn.
    return None if event is None and state == "free" else value


def declare(value: str | None) -> tuple[str | None, str | None]:
    """`(the value after a declaration, the refusal's code or None)`. Pure, and safe to repeat."""
    if value in (OPEN, DECLARED):
        return DECLARED, None
    return value, "no_turn" if value == ENDED else "operator_turn"


def shown(value: str | None) -> bool:
    """Whether a row with this value carries `quiet`."""
    return value == ENDED
