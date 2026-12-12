"""`tldrack plan guide`: the format, for whoever writes a plan.

Printed by the CLI so an agent in any repository has it, with or without a skill installed. It
describes; it decides nothing. The rules it states: owned by `plan_doc.py` — see the note there, and
`tests/test_plan_cli.py` fails when a key the checker accepts is missing from this text.
"""

GUIDE = """\
A TLDRACK PLAN

One self-contained .html file. Its data is one JSON block:

    <script type="application/json" id="tldrack-plan"> { … } </script>

Everything on the page is drawn from that block. Write the block; never the drawn parts.

START
    tldrack plan new docs/plans/<name>.html --title "What it delivers"
    … fill in the block …
    tldrack plan check --plan <file>      every problem, as path: what is wrong
    tldrack plan draw  --plan <file>      tidy the block, stamp the current page, tell the rack

THE BLOCK
    format          "tldrack-plan/1"
    title           what the plan delivers, in one line
    summary         two or three sentences: the pain, what is true today, what changes
    models          the only models a step may name, in legend order:
                    [{ "id": "opus", "label": "Opus", "use": "follows a written contract" }]
    rules           Markdown, printed in every step's brief: branch, tests, what stops a step
    phases          [{ "id": "1", "title": "Measure", "delivers": "what the operator can see" }]
    steps           one object each, below
    sections        optional background, [{ "id": "what-is-true", "title": "…", "markdown": "…" }]
    imported_from   set by `tldrack plan import`; leave it alone

A STEP
    id          "1.2": the phase's id, a dot, a number. Letters, digits, dots, dashes; at most 16
    phase       the id of its phase
    title       the step, named by what it changes
    model       an id from models: the cheapest model that can run the step cold from its brief
    after       the ids of the steps that must be done first: ["1.1"]. Only what it truly needs
    size        "XS", "S", "M" or "L". One session each; anything larger is two steps
    gate        "operator" when the step is the operator's to do or decide; else leave it out
    risk        "high" when a mistake is expensive; else leave it out
    files       the paths it owns: ["src/load.ts"]
    change      the exact change, by function
    test        the test that proves it
    done_when   one line an observer can check
    notes       anything else the session must know
    state       "todo". The CLI moves it to "doing", "done" or "dropped"
    claim       { "by", "at" }  written by `claim`
    done        { "at", "note" } written by `done`: the day, and the PR or branch

WAVES
    A wave is never written. It is a step's depth in the after graph: a step sits one wave past the
    last step it follows, so every step of one wave can run at the same time. Each extra entry in
    after moves a step one wave right, which is why after holds only real dependencies.

TEXT
    rules, change, test, done_when, notes and a section's markdown are drawn with a small Markdown
    subset: paragraphs, - and 1. lists (one level of nesting), | tables |, ``` fenced code,
    `inline code`, **bold** and [links](https://…). Anything else shows as plain text.
    Your own HTML may sit anywhere in the file outside the marked blocks; `draw` leaves it alone.

RUNNING A PLAN
    tldrack plan status              the chart in the terminal
    tldrack plan next                what can start now, with the model each step wants
    tldrack plan brief 1.2           one step and the rules: everything a session needs, nothing else
    tldrack plan claim 1.2           this session holds the step (doing)
    tldrack plan done 1.2 "PR #7"    done, with its proof. Refused while a step it follows is not done
    tldrack plan drop 1.2 --reason … the plan no longer owes it
    tldrack plan note 1.2 "…"        one line for whoever runs the step later; its brief carries it,
                                     also a brief a LEAD registered before the note
    tldrack plan reopen 1.2          back to todo
    tldrack plan sync                after a hand edit: tell the rack

    Every verb takes --plan <file>. Without it: $TLDRACK_PLAN, then the plan the rack says this
    session follows. A path inside a linked worktree means the same file in the main checkout: the
    plan's state lives in that one copy, each change holds a lock, and no step's pull request
    carries the plan.

AN EXISTING MARKDOWN PLAN
    tldrack plan import docs/old-plan.md --out docs/plans/<name>.html
    Converts `### [ ] 1.1 · Title` steps and their `- **Key:** value` bullets once. After it the
    Markdown is stale: the new file is the plan. `tldrack lead start --plan old-plan.md` does the
    same by itself.

A SESSION'S OWN CHECKLIST
    Smaller than a plan: one Markdown file of what this session still owes, its count (2/5) on the
    session's row. Not a plan: no page, not on the PLANS page, and a LEAD's own progress wins on its row.
    tldrack plan sync TODO.md        - [ ] to do, - [~] working, - [x] done; again after each edit
    tldrack plan checklist           every item with its id
    tldrack plan tick 3              done, by number or id (--working, --todo); the owner may, and so
                                     may a session it started (--of <session> names whose list)
    A tick lives on the rack, not in the file, and a resync keeps it until the file says something
    new about that item.

ON THE RACK
    The operator sees every plan on the PLANS page and the one a session follows as its PLAN card.
    A plan is listed from the first `tldrack plan` verb that touches it.
"""
