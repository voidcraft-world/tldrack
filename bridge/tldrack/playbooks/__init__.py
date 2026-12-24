"""Playbooks: procedures the operator repeats, drawn once as steps on a board and run again with a note.

The rule this package follows: only the operator's RUN starts a playbook run, and a step is done when its agent or the
operator says so, never because a turn ended.

Who owns what here:

- `wire.py`: the playbook, the playbook run, the draft and every request, checked, with the rules between their states. The
  Python twin of `schemas/src/playbooks.ts`, which owns the shapes, the bounds and the why. It reads no file and no
  database, and it starts nothing.
- `store.py`: the playbooks, their versions, their runs and what each step came to, in rack.sqlite. It owns the claim that
  starts a step once. It starts nothing itself.
- `engine.py`: the one thing that starts a step's session, when its turn has come, and what a step waits for (`needs`).
- `routes.py`: what the operator's page reads and does, `GET /playbooks` and `POST /playbooks/action`. It starts no session.

A new module adds its line here.
"""
