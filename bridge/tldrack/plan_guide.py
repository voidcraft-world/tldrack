"""`tldrack plan guide`: the format, for whoever writes a plan.

Printed by the CLI so an agent in any repository has it, with or without a skill installed. It
describes the format and decides nothing about it. The rules it states: owned by `plan_doc.py` — see
the note there, and `tests/test_plan_cli.py` fails when a key the checker accepts is missing from this
text.

ASK FIRST is the one part that is method, and this file owns it, because this text is the only one a
session in any repository is sure to have. The why: a plan is run by sessions that cannot reach the
operator. A lead answers its workers from the plan, so a question the plan never asked comes back as a
parked step in the middle of a run, or as a guess that every later step is built on. Asked before the
first step is written, the same question costs the operator one line. So the round is asked ONCE, with
everything in it, after the code is read (a question the repository answers is noise that buries the
real ones) and before any step exists (a written plan argues for itself). The answers are kept in the
plan, as the `decided` section `plan_doc.empty_plan` starts, so a lead and a reviewer read what was
settled and by whom. The NEW PLAN request names this section (`plan_ask.py`); in the tldrack checkout
`.claude/skills/plan/SKILL.md` adds where the rack asks.
"""

GUIDE = """\
A TLDRACK PLAN

One self-contained .html file. Its data is one JSON block:

    <script type="application/json" id="tldrack-plan"> { … } </script>

Everything on the page is drawn from that block. Write the block; never the drawn parts.

START
    … read the code the plan changes …
    … ask the operator everything that is theirs, once, and wait: ASK FIRST, below …
    tldrack plan new docs/plans/<name>.html --title "What it delivers"
    … fill in the block …
    tldrack plan check --plan <file>      every problem, as path: what is wrong
    tldrack plan draw  --plan <file>      tidy the block, stamp the current page, tell the rack

ASK FIRST
    The sessions that run a plan cannot ask the operator. A question the plan did not ask comes
    back as a parked step in the middle of the run, or as a guess every later step is built on.
    So every question that is the operator's is asked before the first step is written, in ONE
    round, and nothing is written until it is answered.

    Read the code first: a question the repository answers is never asked. Then go down this
    list and ask every line the request left open. When in doubt, ask: a line now is cheaper than
    a wrong phase.

      outcome     what the operator sees when it is finished, and the check that proves it
      edges       what is out of scope, and how far "finished" goes: a first slice, or all of it
      forks       each place the code allows two designs: name both, with their paths
      kept        what must not change: a wire format, a stored file, a public name, a behaviour
      cost        a new dependency, vendor, credential, migration or recurring cost
      theirs      what only they know: a name, a string, an account, a document, and what was
                  already tried and turned down
      order       what lands first if the run is cut short, and any date that matters
      run         the branch the work lands on, how many steps may run side by side, on which models,
                  and who merges

    How to ask:
      - Number the questions. Give each two to four answers, YOUR PICK FIRST with its reason,
        and say what each answer changes in the plan: "adds a phase", "drops the migration step".
      - Under them, list what you decided without asking, one line each, so the operator can
        overturn one by naming it.
      - Send all of it together: on your agent canvas when the rack gave the session one, else
        with the question tool your CLI has (as many calls in a row as it takes), else as one
        numbered message. Never one question a turn.
      - Then stop and wait. Write no step, and no plan file, before the answers. "Your call" is
        your pick, recorded as yours.
      - A second round only for what the answers opened.

    Keep every answer in the plan, in the section with id "decided" that `tldrack plan new`
    starts: the question, the answer, who decided (operator, or author for a default you took)
    and the steps it shaped. A step's brief holds only that step and the rules, so an answer
    one step needs is also written in that step's change or notes, and an answer that binds
    every step is written in the rules.

    Reserve "gate": "operator" for decisions that need evidence from the plan.

THE BLOCK
    format          "tldrack-plan/1"
    title           what the plan delivers, in one line
    summary         two or three sentences: the pain, what is true today, what changes
    run             {"base":"main","parallel":2} sets LEAD's origin base for branches and PRs
                    and worker cap (1–8). Defaults: main and operator cap. Rules set neither.
                    If the host deletes head branches on merge, merge the base last.
    models          the only models a step may name, in legend order:
                    [{ "id": "opus", "label": "Opus", "use": "follows a written contract" }]
    rules           Markdown, printed in every step's brief: branch, tests, what stops a step
    phases          [{ "id": "1", "title": "Measure", "delivers": "what the operator can see" }]
    steps           one object each, below
    sections        optional background, [{ "id": "what-is-true", "title": "…", "markdown": "…" }];
                    the one with id "decided" holds what ASK FIRST settled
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
    checks      optional list of 1–8 required checks on a committed change. Examples:
                [{"kind":"file","path":"readme.md"},{"kind":"contains","path":"app.ts","text":"ready"},
                 {"kind":"github","name":"ci-ok"}]
                Regular files from the repository root. Literal text in files up to 1 MiB.
                github needs one successful GitHub Actions check with that name on origin.
                Check HEAD before handoff. A LEAD verifies the merged PR head, never a report.
                Completion repeats the checks and saves the commit and run ids in done.evidence.
                Reopen before editing checks. Other commits need their own verification.
    notes       anything else the session must know
    state       "todo". The CLI moves it to "doing", "done" or "dropped"
    claim       { "by", "at" }  written by `claim`
    done        { "at", "note" } day and proof or verdict

WAVES
    Waves are computed. Each step sits one wave past the last step it follows. Steps in one wave
    can run together, so list only real dependencies in after.

TEXT
    rules, change, test, done_when, notes and a section's markdown are drawn with a small Markdown
    subset: paragraphs, - and 1. lists (one level of nesting), | tables |, ``` fenced code,
    `inline code`, **bold** and [links](https://…). Anything else shows as plain text.
    Your own HTML may sit anywhere in the file outside the marked blocks; `draw` leaves it alone.

RUNNING A PLAN
    tldrack plan status              the chart in the terminal
    tldrack plan next                what can start now, with the model each step wants
    tldrack plan brief 1.2           one step and the rules
    tldrack plan verify 1.2          preview checks on HEAD or --revision <full commit id>, optional --json
    tldrack plan claim 1.2           this session holds the step (doing)
    tldrack plan done 1.2 "PR #7"    record proof once dependencies settle
    tldrack plan drop 1.2 --reason … the plan no longer owes it
    tldrack plan note 1.2 "…"        one line for whoever runs the step later; its brief carries it,
                                     also a brief a LEAD registered before the note
    tldrack plan reopen 1.2          back to todo
    tldrack plan sync                after a hand edit: tell the rack

    A LEAD run ticks ungated steps on a closed report or verified merge. At an operator gate
    it saves proof in notes. Only on the operator's own words after close with proof may the
    lead run tldrack plan done <id> "<verdict>". A merge alone never decides.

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
