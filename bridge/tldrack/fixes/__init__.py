"""Fix jobs: one agent on one problem or one kept lesson, from the operator's FIX to its pull request.

The rule this package follows: only the operator starts a job, and a job ends in a pull request. It resolves no finding
and retires no lesson.

Who owns what here:

- `wire.py`: the routes, the bounds, the words and the changes a job can make. The Python twin of `schemas/src/fixes.ts`,
  which owns the shapes and the why.

A new module adds its line here.
"""
