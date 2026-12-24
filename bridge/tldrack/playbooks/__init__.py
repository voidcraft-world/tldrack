"""Playbooks: procedures the operator repeats, drawn once as steps on a board and run again with a note.

The rule this package follows: only the operator's RUN starts a playbook run, and a step is done when its agent or the
operator says so, never because a turn ended.

Who owns what here:

- `wire.py`: the playbook, the playbook run, the draft and every request, checked, with the rules between their states. The
  Python twin of `schemas/src/playbooks.ts`, which owns the shapes, the bounds and the why. It reads no file and no
  database, and it starts nothing.
- `store.py`: the playbooks, their versions, the drafts, the runs and what each step came to, in rack.sqlite. It owns the claim that
  starts a step once. It starts nothing itself.
- `learned.py`: what a run that is over offers its playbook, and the one way such a line is added to a body.
- `engine.py`: the one thing that starts a step's session, when its turn has come, what a step waits for (`needs`), and
  which sessions of a run that is over may be closed.
- `questions.py`: what the agents of steps ask right now, in memory: who may say it, and when it is over.
- `step_routes.py`: what a session is answered, known by its pane: a step's agent, and any session that proposes a draft.
  `tldrack playbook` (`playbook_cli.py`) is the door of both.
- `brief.py`: the words of a step's brief, and the rules in it. They are words, not a lock.
- `guide.py`: the words of `tldrack playbook guide`, the format as the agent that writes a draft reads it.
- `ask.py`: the words of DESCRIBE IT, the first prompt of a session that writes a draft.
- `skills.py`: the skills a session in a saved directory would have, read from disk: the directory's own and the accounts'.
- `routes.py`: what the operator's page reads and does, `GET /playbooks`, `GET /playbooks/skills` and `POST /playbooks/action`.
  DESCRIBE IT is the one press that starts a session here, and that session holds no step.

A new module adds its line here.
"""
