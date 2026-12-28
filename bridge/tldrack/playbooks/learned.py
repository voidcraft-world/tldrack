"""What a playbook run that is over teaches its playbook: the lines it offers, and the body with some of them added.

ONE LIST, ONE WRITER, TWO MODES. `learned` says what a run offers and `apply_learned` adds lines to a body. KEEP, the
operator's pick, and `learn: auto`, the run's own end, both go through these two. They differ in who picks (`store.py` `keep`
and `_teach`). Auto takes the `again` items alone, and only of a run that ended as `done`.

WHY SO NARROW. Here an agent's text begins to reach the agents of later runs. So a line is only ever added, as it stands, to
`caveats` or `usual` of the step it came from. No text can change an instruction, an order, a directory, a skill or ASK FIRST,
because nothing here writes those.

THE PLAYBOOK IS THE ONE THERE IS NOW, not the one that was run, so an edit made during the run stays. For that a line the run
was given is no news either: when the operator took it out meanwhile, or undid the version that brought it, an agent that
followed its brief must not put it back. The same goes for "twice in a row": a sub-step counts for the run before only when
that run was not told to do it.

A STEP THAT JOINED THE RUN OFFERS SOMETHING ONLY WHEN THE PLAYBOOK HAS IT, under the id it has in the run. The playbook may have given
that id to another step, which auto would then write into.

This file reads no database and no clock.
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from tldrack.findings import compact_json, utf8_bytes
from tldrack.playbooks.wire import PLAYBOOK_LINES_MAX, PLAYBOOK_MAX_BYTES, Body, KeptItem, Learned, Playbook

if TYPE_CHECKING:
    from tldrack.playbooks.store import StoredRun

#: Where a learned line goes. Nothing else of a step is ever written here.
FIELD_OF: Mapping[str, str] = MappingProxyType({"caveat": "caveats", "usual": "usual"})


def _agent_steps(body: Body) -> dict[str, dict[str, Any]]:
    return {step["id"]: step for step in body["steps"] if step["kind"] == "agent"}


def _news(run: StoredRun) -> list[Learned]:
    """What the agents of a run wrote down that their steps did not list, step by step. `again` as the agent said it."""
    given = _agent_steps(run["body"])
    said = [
        Learned(step=step["step"], kind=kind, text=text, again=again)
        for step in run["steps"]
        for kind, text, again in (
            *(("caveat", one["text"], one["again"]) for one in step["caveats"]),
            *(("usual", one["text"], False) for one in step["sub_steps"]),
        )
    ]
    alone = {one["step"] for one in run.get("added", []) if one["saved_as"] != one["step"]}
    return [
        line for line in said if line["step"] not in alone and line["text"] not in given[line["step"]][FIELD_OF[line["kind"]]]
    ]


def learned(run: StoredRun, playbook: Playbook, before: StoredRun | None) -> list[Learned]:
    """What a run offers its playbook as that is now. `before`: the run before it that ended as `done`."""
    if run["state"] == "open" or playbook["archived"]:
        return []
    now = _agent_steps(playbook["body"])
    twice = {(line["step"], line["text"]) for line in (_news(before) if before is not None else []) if line["kind"] == "usual"}
    return [
        Learned(**{**line, "again": line["again"] or (line["kind"] == "usual" and (line["step"], line["text"]) in twice)})
        for line in _news(run)
        if line["step"] in now and line["text"] not in now[line["step"]][FIELD_OF[line["kind"]]]
    ]


def apply_learned(body: Body, items: Iterable[Learned | KeptItem]) -> tuple[Body, int]:
    """The body with these lines added, each one offered for it by `learned`, and how many of them had no room."""
    body = copy.deepcopy(body)
    steps = _agent_steps(body)
    size, left = utf8_bytes(compact_json(body)), 0
    for item in items:
        lines = steps[item["step"]][FIELD_OF[item["kind"]]]
        grown = size + utf8_bytes(compact_json(item["text"])) + (1 if lines else 0)  # a comma before every line but the first
        if len(lines) >= PLAYBOOK_LINES_MAX or grown > PLAYBOOK_MAX_BYTES:
            left += 1
            continue
        lines.append(item["text"])
        size = grown
    return body, left
