"""The project map: what a project's work led to, who decided what about it, and which questions are open.

The rule this package follows: the map says only what a source shows. What is missing, what could not be read and what
nobody has answered are three different things, and each is said.

Who owns what here:

- `wire.py`: the sources, the records, the edges between them, every request and every reply, checked, with the rules of
  what may be said of them. The Python twin of `schemas/src/project-map.ts`, which owns the shapes, the bounds and the why.
  It reads no file and no database.
- `scope.py`: which repository a project is, and whether it still is that one. It guesses nothing.
- `store.py`: the projects, every event of each, and the index made of them, in rack.sqlite. What a view of the past holds.
- `run_sources.py`: one LEAD run as sources and records, read from what the rack stored about it. It only reads.
- `merge_scope.py`: which files a merged result changed, asked of the project's own repository with git.
- `links.py`: how those sources join, each link with how it is known, and what one step leads to.
- `tree.py`: a selection as a tree of decisions, with where each branch stands.
- `visibility.py`: who may be shown a finding, a review or a lesson, and how the rest is left out before anything is made of it.
- `review_sources.py`: those of one result, for the operator. `tried_wire.py`: their wire, the twin of `schemas/src/map-tried.ts`.
- `run_index.py`: which LEAD runs are a project's, and which of them an id is of.
- `access.py`: who may ask, and what of a project one selection shows.
- `return_point.py`: where the operator left a project, kept apart from what the project says. `return_routes.py`: its ops, and the
  Python twin of `schemas/src/map-return.ts`.
- `digest.py`: which cards are worth reading and how many of them a day shows. `digest_routes.py`: its ops, and the Python twin of
  `schemas/src/map-digest.ts`.
- `catch_up.py`: changes between two revisions and the history of each run. `catch_up_routes.py`: the twin of `schemas/src/map-catch-up.ts`.
- `questions.py`: which open question could change what the operator does, and what is left out. `question_routes.py`: its op, and the
  Python twin of `schemas/src/map-questions.ts`.
- `hints.py`: suggested relationships and operator corrections. `hint_routes.py`: the twin of `schemas/src/map-links.ts`.
- `near.py`: evidence for one repository path. `near_routes.py`: the twin of `schemas/src/map-near.ts`. `cli.py`: `tldrack map`.
- `trial.py`: the trial of the map in one project, and the finished work that it is judged by. `metrics.py`: what the operator's reading in
  it comes to. `reply_sample.py`: what was typed after a turn, with a consent of its own. `comparison.py`: the aggregate evidence.
  `trial_routes.py`: the trial ops, the twin of `schemas/src/map-trial.ts`.
- `assignment.py`: which worker briefs the trial compares, and the side that each step got. `brief.py`: what was actually shown.
- `features.py`: the parts of a project that the operator names, the place that each keeps, and what belongs to it or to none.
  `feature_routes.py`: its ops, and the Python twin of `schemas/src/map-features.ts`.
- `history_sources.py`: what every other owner on this machine has on a project, read afresh and kept nowhere.
- `direction.py`: how many features the work went into, and how far into each question. `direction_routes.py`: its ops, and the Python
  twin of `schemas/src/map-direction.ts`.
- `goals.py`: what the operator wants of a project, in which order, and what was wanted at another time. `goal_routes.py`: its ops, for the
  operator alone, and the Python twin of `schemas/src/map-goals.ts`.
- `coverage.py`: which cases of a goal something shows, and what the operator made of each record. `case_routes.py`: its ops, for the
  operator alone, and the Python twin of `schemas/src/map-cases.ts`.
- `revisit.py`: which closed branches something contrary came against since, and what the operator dismissed of that. `revisit_routes.py`:
  its ops, for the operator alone, and the Python twin of `schemas/src/map-revisit.ts`.
- `proposals.py`: one follow-up of a goal as a text that the operator can hand on, what of it a worker may see, and whether an approved one
  still holds. `proposal_routes.py`: its ops, for the operator alone, and the Python twin of `schemas/src/map-proposals.ts`.
- `handoff.py`: how an approved text gets to its plan step: what the operator is shown, what the CLI is given and what holds at the write.
  The Python twin of `schemas/src/map-handoff.ts`.
- `followup.py`: what came of an approved text, beside the question that it was for, and what is still open. It keeps nothing.
  `followup_routes.py`: its op, for the operator alone, and the Python twin of `schemas/src/map-followup.ts`.
- `erase.py`: what the operator erases for good, in every version, and what that does not reach. `erase_routes.py`: its ops, for the operator
  alone, and the Python twin of `schemas/src/map-erase.ts`. `erased.py`: how an erased text is known again without its words.
  `older.py`: the texts that only an earlier version has, to choose one to erase. The Python twin of `schemas/src/map-older.ts`.
- `ideas.py`: an idea that the operator or a session keeps, and each decision about it.
- `ops.py`: what an op is. `enrollment.py`, `reads.py` and `idea_routes.py`: the ops there are.
- `cards.py`: what a turn says came of its own work, and how that is kept. `card_routes.py`: who may say it, and how one is read. The
  twin of `schemas/src/map-cards.ts`. Which turn asks: `tldrack/turn_witness.py`.
- `card_links.py`: when a card is settled, which other cards its conversation left, and what was said in its turn.
- `card_prompt.py`: when a worker or an ordinary turn is asked for a result.
- `routes.py`: `/map`, what is asked of every request, and the table of all parts, those still to come too.

A new module adds its line here.
"""
