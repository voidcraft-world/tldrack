"""`tldrack playbook guide`: the format of a playbook, for the agent that writes one as a draft.

Printed by the CLI, so a session in any repository has it. It describes the format and decides nothing: every bound and rule
is `wire.py`'s, whose numbers are filled in here, and `tests/test_playbook_drafts.py` fails when a field that the wire takes is
missing from this text, or when its example is one the wire refuses.

RUN APPROVES ONLY WHAT IS WRITTEN (`brief.py`), and the operator reads a draft before they accept it. So the guide asks for
instructions that name each change made outside the directory. That is advice to a writer, and nothing checks it.

Its size is held by `scripts/context_budget.py` (`cli.playbook-guide`), so keep each sentence short.
"""

from __future__ import annotations

from tldrack.playbooks.wire import (
    PLAYBOOK_FORMAT,
    PLAYBOOK_INSTRUCTION_MAX,
    PLAYBOOK_LINE_MAX,
    PLAYBOOK_LINES_MAX,
    PLAYBOOK_ROUNDS_MAX,
    PLAYBOOK_ROUNDS_MIN,
    PLAYBOOK_SKILLS_MAX,
    PLAYBOOK_STEPS_MAX,
    PLAYBOOK_SUMMARY_MAX,
    PLAYBOOK_TITLE_MAX,
)

EXAMPLE = f"""\
{{
  "format": "{PLAYBOOK_FORMAT}",
  "title": "Update the recipe box",
  "steps": [
    {{
      "id": "update",
      "kind": "agent",
      "title": "Update what is behind",
      "directory": "/srv/projects/recipe-box",
      "instruction": "List what is behind, update it, run the tests. Commit on a branch and push nothing."
    }},
    {{ "id": "look", "kind": "you", "title": "Read the branch", "after": ["update"] }}
  ]
}}
"""

GUIDE = f"""\
A TLDRACK PLAYBOOK

Propose a repeatable procedure as JSON. It waits on PLAYBOOKS until the operator presses ACCEPT. A draft cannot run.

A NEW ONE
    … ask the operator what only they know: the order, the directories, what needs a yes …
    tldrack playbook check FILE      every problem, with its place in the file; sends nothing
    tldrack playbook propose FILE    checks it, then sends the draft

A CHANGE TO ONE THAT EXISTS
    tldrack playbook show            every playbook with its id
    tldrack playbook show ID > FILE  {{ "id", "if_rev", "body" }}: edit "body" and leave the other two as they are
    tldrack playbook propose FILE    refused when the playbook was edited since: show it again and redo the change

FOR THE OPEN RUN ALONE
    tldrack playbook show ID --run   the newest open run and how each step stands
    The operator can add the new steps of a draft to that run and leave the playbook as it is. So put work for this one time
    in new steps, and change no other step. To put one before a step that still waits, name it in that step's `after`.
    A step under "added" joined the run before. To name one in `after`, put it in your file as `--run` prints it, with the
    same id, title, directory, instruction and artifact to avoid adding it twice

A DRAFT THAT STILL WAITS
    tldrack playbook propose FILE --replaces DRAFT-ID    yours, made over: the new one takes its place

EXAMPLE
{EXAMPLE}
THE PLAYBOOK
    format       "{PLAYBOOK_FORMAT}"
    title        one line, at most {PLAYBOOK_TITLE_MAX} characters
    summary      optional, at most {PLAYBOOK_SUMMARY_MAX} characters
    learn        "ask" (the default): the operator picks what a run adds to the playbook. "auto": a finished run adds the
                 caveats marked for the next run by itself. Choose "auto" only when the operator asked for it
    parallel     optional, false by default. Keep the existing value. Only enable when the operator wants concurrent runs
                 that can work in the same directories
    steps        at most {PLAYBOOK_STEPS_MAX}

EVERY STEP
    id           a letter, then letters, digits, - or _; at most 16. Keep the id of a step you change
    kind         "agent": a session does it. "you": the operator does it, and it has no field but these five
    title        one line, at most {PLAYBOOK_TITLE_MAX} characters
    after        optional: the ids of the steps that must be settled first. Steps that wait for nothing run side by side
    position     leave it out for a new step: the rack lays it out in columns

AN AGENT STEP
    directory    a saved launch directory, as an absolute path. `check` names the saved ones when it is none of them.
                 Within each run, steps in one directory work one at a time
    instruction  the whole job, at most {PLAYBOOK_INSTRUCTION_MAX} characters. The agent reads this step and the result lines
                 of the steps in its `after`, and nothing else. Name each change it makes outside its directory, such as a
                 push or a merge: RUN approves what is written here and nothing more
    skills       optional: at most {PLAYBOOK_SKILLS_MAX} skill names, without the slash. A step has an instruction, a skill or both
    ask_first    optional: true when the agent shows what it is about to do and waits for a yes
    caveats      optional: known traps, at most {PLAYBOOK_LINES_MAX} lines of {PLAYBOOK_LINE_MAX} characters
    usual        optional: the usual sub-steps, as many
    artifact     optional output title (as above). Completion requires a file via playbook done --artifact FILE
    again        optional: {{ "from": step id, "rounds": {PLAYBOOK_ROUNDS_MIN} to {PLAYBOOK_ROUNDS_MAX} }}: see A LOOP

A LOOP
    To repeat until a check is green, put the check in its own step, the fix in another, and `again` on the check, `from` the
    fix. When the check asks for another round, every step from the fix to it runs again, `rounds` times at most with the
    first. `from` is the step itself or one before it. Loops share no step, and a step outside one follows only its last
    step. A question for the operator stays inside the fix step, through `ask`

Any other field is refused. A session cannot accept or run a draft. Tell the operator that it waits, and stop.
"""
