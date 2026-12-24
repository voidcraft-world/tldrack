"""DESCRIBE IT: the request the rack writes for the operator, for a session that turns their words into a draft.

It is NEW PLAN's way: closed templates with the operator's words in them, a long description kept whole as a file that the
line names, and the line as the first prompt of a session started for it. Owned by `plan_ask.py`, see the note there. The page
arms the press, because it starts an agent.

WHAT THE SESSION IS TOLD: read the guide, ask everything that is the operator's to answer in one round, wait, propose, and
start nothing. Those are words, not a lock. What holds is elsewhere: a draft cannot run, and no session has a door to
`accept` or RUN (`store.py`, A DRAFT IS NO PLAYBOOK).

A CHANGE NAMES THE PLAYBOOK BY ITS ID, never by its title, which is text that anyone may have written. The session reads the
playbook itself, and a proposal is refused when the playbook was edited since.

Each line has to be short enough for a first prompt (`main.SPAWN_PROMPT_MAX`); `tests/test_playbook_ask.py` holds them to it.
"""

from __future__ import annotations

from tldrack.plan_ask import worded

_WHAT = "what the playbook is for"
_ASK = (
    "Look at what its steps would touch, but do none of its work. Before you write, ask me every question that is mine to "
    "answer, all in one round with your pick first, and wait for my answers. "
)
_PROPOSE = (
    "in a temporary folder, run `tldrack playbook check` and `tldrack playbook propose` on it, tell me that the draft waits on "
    "the PLAYBOOKS page, and stop: start nothing."
)
_NEW = "Run `tldrack playbook guide` first and follow it. " + _ASK + "Then write the JSON file " + _PROPOSE
_CHANGE = (
    "Run `tldrack playbook guide` first and follow it, and read the playbook with `tldrack playbook show {id}`. "
    + _ASK
    + "Then change only what this needs, "
    + _PROPOSE
)
_IN_FILE = "in this file: '{path}' (it begins: {gist}) — Read the whole file: it is my request, in my own words. "

NEW = "Write a tldrack playbook for this: {about} — " + _NEW
NEW_FROM_BRIEF = "Write a tldrack playbook for the request " + _IN_FILE + _NEW
CHANGE = "Change the tldrack playbook {id} like this: {about} — " + _CHANGE
CHANGE_FROM_BRIEF = "Change the tldrack playbook {id} by the request " + _IN_FILE + _CHANGE


def describe_text(about: str, playbook: str | None) -> str:
    """The first prompt of the session that writes the draft. `playbook`: the id of the one to change. A PlanError when the
    words cannot be carried."""
    if playbook is None:
        return worded(NEW, NEW_FROM_BRIEF, about, _WHAT)
    return worded(CHANGE, CHANGE_FROM_BRIEF, about, _WHAT, id=playbook)
