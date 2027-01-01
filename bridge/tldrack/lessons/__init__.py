"""LEAD lessons: what one finished run, or one problem that keeps being reported, can teach the next worker in the same repository.

The rule this package follows: a lesson is a hypothesis with its evidence. A model drafts it, the operator decides, and
code alone picks who reads it.

Who owns what here:

- `wire.py`: the packet, the answer, the lesson and every request, checked, with the rules between a lesson's states. The
  Python twin of `schemas/src/lessons.ts`, which owns the shapes, the bounds and the why. It reads no file and no
  database, and it calls no model.
- `evidence.py`: one finished run, read from the rack's store and the run's folder into a packet. It only reads.
- `problem.py`: one problem of the findings, read into a packet the same way.
- `session.py`: the rack session that a press starts, what it is told, and how it answers. `cli.py` is its two commands.
- `reflector.py`: what a reader is asked, the check of what it answered, and the sandboxed call that the backtest drafts with.
- `outcome.py`: whether a step was corrected after its first `ready`, and whether a run has anything to learn from.
- `store.py`: the attempts, the lessons, their history and what each step was given, in rack.sqlite. A fix job that turns a
  lesson into code (`tldrack/fixes/`) reads and claims it there.
- `service.py`: a press, from the attempt it stores to the end it gets, and what `/lessons` answers.
- `match.py`: which lessons fit a step, by fixed rules, and what matched. It owns the glob dialect.
- `assign.py`: what a step is given at its first spawn, and which steps go without, for the comparison.
- `own_words.py`: whether a session repeats a lesson that its step was given, asked before the map keeps its card or its idea.
- `compare.py`: whether lessons help, by a rule written before any result. Its docstring is the protocol.

A new module adds its line here.
"""
