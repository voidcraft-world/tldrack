"""LEAD lessons: what one finished run can teach the next worker in the same repository.

The rule this package follows: a lesson is a hypothesis with its evidence. A model drafts it, the operator decides, and
code alone picks who reads it.

Who owns what here:

- `wire.py`: the packet, the answer and the lesson, checked. The Python twin of `schemas/src/lessons.ts`, which owns
  the shapes, the bounds and the why. It reads no file and no database, and it calls no model.
- `evidence.py`: one finished run, read from the rack's store and the run's folder into a packet. It only reads.

A new module adds its line here.
"""
