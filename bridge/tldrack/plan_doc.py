"""The tldrack plan: what the format is, and the only code that reads or changes its data.

A plan is ONE self-contained `.html` file. Its data is one JSON block,
`<script type="application/json" id="tldrack-plan">`, and everything else on the page is drawn from
that block by a renderer the file carries (`plan_page/`). So the page the operator reads, the card on
the rack and the step a worker is briefed on are one set of facts, and none of them is scraped out of
headings or markup.

Why the file, and not the bridge, owns a plan's state:

- it is in the repository, so git keeps it and a reviewer reads it with the work it describes;
- it opens from disk on a machine with no bridge;
- the bridge only ever holds the last copy the CLI pushed (`plans.py`), so losing the bridge loses nothing.

The rules, each enforced by `validate` and by nothing else:

- A step is `todo`, `doing`, `done` or `dropped`. `done` carries its record (`done: {at, note}`), and
  only a done step carries one. A step is done only after every step it follows is done or dropped.
- A **wave** is never written. It is a step's depth in the `after` graph, so every step of one wave can
  run at the same time, and adding a dependency can never leave a stale number behind.
- An unknown key is a problem, not a shrug: an author who typed `done-when` hears about it. The
  browser's schema (`schemas/src/plan.ts`) drops the key instead, because an older page must still
  draw a newer plan. Both read `schemas/tests/fixtures/plan-vectors.json`.

`dumps` is canonical (one key order, short lists on one line), so ticking a step changes two lines and
a diff of a plan reads as what changed. It also keeps the block closed: `</` is written `<\\/` and
`<!--` as `\\u003c!--`, the two sequences that could end or swallow a script element.

Pure: no file, no clock, no bridge. `plan_file.py` owns the file and its lock, `plan_cli.py` the verbs.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping

FORMAT = "tldrack-plan/1"
STATES = ("todo", "doing", "done", "dropped")
SIZES = ("XS", "S", "M", "L")
#: A step this state never blocks what follows it.
SETTLED = ("done", "dropped")
PLAN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,15}")
MODEL_ID = re.compile(r"[a-z][a-z0-9-]{0,31}")
SECTION_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
#: `run.base`: a branch name's safe shape. Whether git takes it and origin has it: `lead/base.py`.
BASE_BRANCH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/+#@-]{0,199}")
#: The most workers one LEAD run may have live at once, whoever sets it.
MAX_PARALLEL = 8

ISLAND_OPEN = '<script type="application/json" id="tldrack-plan">'
ISLAND_CLOSE = "</script>"
_ISLAND = re.compile(re.escape(ISLAND_OPEN) + r"(.*?)" + re.escape(ISLAND_CLOSE), re.DOTALL)

#: The largest plan block a file may carry, and the bridge will take.
MAX_PLAN_BYTES = 512 * 1024
MAX_PLAN_STEPS = 200
#: A step's notes, as `validate` caps them: `add_note` refuses past it rather than cut what is already said.
MAX_NOTES = 2000
#: How a brief opens a step's notes. `lead/plan_link.py` `notes_to_add` reads a stored brief by it.
NOTES_LEAD = "Notes: "


class PlanError(ValueError):
    """A sentence for whoever asked: a file that is not a plan, a step that cannot move."""


# ── the block in the file ───────────────────────────────────────────────────


def read_island(html: str) -> dict:
    """The plan a file carries. Refuses a file with no block, two blocks, or a block that is not an object."""
    found = _ISLAND.findall(html)
    if not found:
        raise PlanError(f"not a tldrack plan: no {ISLAND_OPEN} block. `tldrack plan new` writes one")
    if len(found) > 1:
        raise PlanError("a plan file holds exactly one tldrack-plan block; this one holds more")
    if len(found[0].encode()) > MAX_PLAN_BYTES:
        raise PlanError(f"the plan block is over {MAX_PLAN_BYTES // 1024} KiB: split the plan")
    try:
        plan = json.loads(found[0])
    except (ValueError, RecursionError) as err:  # RecursionError: nesting past the decoder's depth
        raise PlanError(f"the tldrack-plan block is not JSON: {err}") from err
    if not isinstance(plan, dict):
        raise PlanError("the tldrack-plan block must be a JSON object")
    return plan


def write_island(html: str, plan: Mapping) -> str:
    """`html` with its block replaced by `plan`, canonical. Everything outside the block is untouched."""
    read_island(html)  # exactly one block, or a sentence
    block = f"{ISLAND_OPEN}\n{dumps(plan)}\n{ISLAND_CLOSE}"
    return _ISLAND.sub(lambda _match: block, html, count=1)


# ── canonical JSON ──────────────────────────────────────────────────────────

_PLAN_KEYS = ("format", "title", "summary", "imported_from", "run", "models", "rules", "phases", "steps", "sections")
_STEP_KEYS = (
    "id",
    "phase",
    "title",
    "model",
    "after",
    "size",
    "gate",
    "risk",
    "files",
    "change",
    "test",
    "done_when",
    "checks",
    "notes",
    "state",
    "claim",
    "done",
)
_INLINE_WIDTH = 96


def _ordered(value: Mapping, keys: Iterable[str]) -> dict:
    """`value` in the format's key order; a key the order does not name keeps its place at the end."""
    known = [key for key in keys if key in value]
    return {key: value[key] for key in [*known, *(key for key in value if key not in known)]}


def canonical(plan: Mapping) -> dict:
    """The plan with every object in the format's key order and no null left where absence says the same."""
    out = _ordered(plan, _PLAN_KEYS)
    if isinstance(out.get("steps"), list):
        out["steps"] = [
            {key: value for key, value in _ordered(step, _STEP_KEYS).items() if value is not None}
            if isinstance(step, Mapping)
            else step
            for step in out["steps"]
        ]
    return out


def _scalar(value: object) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _encode(value: object, indent: int) -> str:
    """JSON with two-space indents, where a short list or object of plain values stays on one line."""
    pad, inner = "  " * indent, "  " * (indent + 1)
    if isinstance(value, Mapping):
        if not value:
            return "{}"
        flat = "{ " + ", ".join(f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in value.items()) + " }"
        if all(_scalar(v) for v in value.values()) and len(flat) + len(pad) <= _INLINE_WIDTH and "\\n" not in flat:
            return flat
        rows = [f"{inner}{json.dumps(key)}: {_encode(item, indent + 1)}" for key, item in value.items()]
        return "{\n" + ",\n".join(rows) + f"\n{pad}}}"
    if isinstance(value, (list, tuple)):
        if not value:
            return "[]"
        flat = "[" + ", ".join(json.dumps(item, ensure_ascii=False) for item in value) + "]"
        if all(_scalar(item) for item in value) and len(flat) + len(pad) <= _INLINE_WIDTH:
            return flat
        return "[\n" + ",\n".join(f"{inner}{_encode(item, indent + 1)}" for item in value) + f"\n{pad}]"
    return json.dumps(value, ensure_ascii=False)


def dumps(plan: Mapping) -> str:
    """The canonical text of a plan, safe inside a script element (module note: the two escapes)."""
    return _encode(canonical(plan), 0).replace("</", "<\\/").replace("<!--", "\\u003c!--")


# ── the checker ─────────────────────────────────────────────────────────────

Check = Callable[[object, str, list[str]], None]


def _text(low: int, high: int) -> Check:
    def check(value: object, path: str, problems: list[str]) -> None:
        if not isinstance(value, str) or not low <= len(value) <= high:
            few = f"{low} to {high}" if low else f"at most {high}"
            problems.append(f"{path}: must be text of {few} characters")

    return check


def _matching(pattern: re.Pattern[str], what: str) -> Check:
    def check(value: object, path: str, problems: list[str]) -> None:
        if not isinstance(value, str) or not pattern.fullmatch(value):
            problems.append(f"{path}: must be {what}")

    return check


def _one_of(*values: str) -> Check:
    def check(value: object, path: str, problems: list[str]) -> None:
        if value not in values:
            problems.append(f"{path}: must be one of {', '.join(values)}")

    return check


def _whole(low: int, high: int) -> Check:
    def check(value: object, path: str, problems: list[str]) -> None:
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            problems.append(f"{path}: must be a whole number from {low} to {high}")

    return check


def _or_null(inner: Check) -> Check:
    def check(value: object, path: str, problems: list[str]) -> None:
        if value is not None:
            inner(value, path, problems)

    return check


def _listing(item: Check, low: int, high: int, what: str) -> Check:
    def check(value: object, path: str, problems: list[str]) -> None:
        if not isinstance(value, list) or not low <= len(value) <= high:
            problems.append(f"{path}: must be a list of {low} to {high} {what}")
            return
        for index, entry in enumerate(value):
            item(entry, f"{path}[{index}]", problems)

    return check


def _record(required: Mapping[str, Check], optional: Mapping[str, Check]) -> Check:
    def check(value: object, path: str, problems: list[str]) -> None:
        if not isinstance(value, dict):
            problems.append(f"{path}: must be an object")
            return
        at = f"{path}." if path else ""
        for key in value:
            if key not in required and key not in optional:
                problems.append(f'{path or "plan"}: unknown key "{key}"')
        for key, inner in required.items():
            if key not in value:
                problems.append(f"{at}{key}: is required")
            else:
                inner(value[key], f"{at}{key}", problems)
        for key, inner in optional.items():
            if key in value:
                inner(value[key], f"{at}{key}", problems)

    return check


_ID = _matching(PLAN_ID, "an id such as 24.2 or S3: a letter or digit, then letters, digits, dots, dashes; at most 16")
_MODEL = _matching(MODEL_ID, "a model id such as opus: lowercase letters, digits and dashes")


def _format(value: object, path: str, problems: list[str]) -> None:
    if value != FORMAT:
        problems.append(f'{path}: must be "{FORMAT}"')


_CHECK_PATH = _matching(
    re.compile(r"(?=.{1,300}\Z)(?!.*(?:^|/)\.{1,2}(?:/|$))[A-Za-z0-9_@.+-]+(?:/[A-Za-z0-9_@.+-]+)*"),
    "a relative file path without . or .. components",
)
_CHECK_KINDS = {
    "file": {"path": _CHECK_PATH},
    "contains": {"path": _CHECK_PATH, "text": _text(1, 300)},
    "github": {"name": _matching(re.compile(r"[ -~]{1,120}"), "a printable GitHub Actions check name")},
}


def _check_spec(value: object, path: str, problems: list[str]) -> None:
    kind = value.get("kind") if isinstance(value, dict) else None
    if not isinstance(kind, str) or kind not in _CHECK_KINDS:
        problems.append(f"{path}.kind: must be one of {', '.join(_CHECK_KINDS)}")
        return
    _record({"kind": _one_of(kind), **_CHECK_KINDS[kind]}, {})(value, path, problems)


def criteria_digest(step: Mapping) -> str:
    """Keep the exact checks that passed tied to a tick, even if someone later edits the plan."""
    return hashlib.sha256(json.dumps(step["checks"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()


_EVIDENCE = _record(
    {
        "revision": _matching(re.compile("[0-9a-f]{40}"), "a full git commit id"),
        "criteria": _matching(re.compile("[0-9a-f]{64}"), "a check list digest"),
        "runs": _listing(_matching(re.compile("[1-9][0-9]{0,19}"), "a check run id"), 0, 8, "check run ids"),
    },
    {},
)
_STEP = _record(
    {
        "id": _ID,
        "phase": _ID,
        "title": _text(1, 160),
        "model": _MODEL,
        "after": _listing(_ID, 0, 24, "step ids"),
        "state": _one_of(*STATES),
    },
    {
        "size": _or_null(_one_of(*SIZES)),
        "gate": _or_null(_one_of("operator")),
        "risk": _or_null(_one_of("high")),
        "files": _listing(_text(1, 300), 0, 40, "paths"),
        "change": _text(0, 6000),
        "test": _text(0, 6000),
        "done_when": _text(0, 2000),
        "checks": _listing(_check_spec, 1, 8, "checks"),
        "notes": _text(0, MAX_NOTES),
        "claim": _or_null(_record({"by": _text(1, 120), "at": _text(0, 40)}, {})),
        "done": _or_null(_record({"at": _text(0, 40), "note": _text(0, 400)}, {"evidence": _EVIDENCE})),
    },
)
_PLAN = _record(
    {
        "format": _format,
        "title": _text(1, 160),
        "models": _listing(_record({"id": _MODEL}, {"label": _text(0, 40), "use": _text(0, 300)}), 1, 12, "models"),
        "phases": _listing(_record({"id": _ID, "title": _text(1, 160)}, {"delivers": _text(0, 1200)}), 1, 40, "phases"),
        "steps": _listing(_STEP, 1, MAX_PLAN_STEPS, "steps"),
    },
    {
        "summary": _text(0, 1200),
        "run": _record(
            {},
            {
                "base": _matching(BASE_BRANCH, "a branch name on origin, such as main or feat/new-inbox"),
                "parallel": _whole(1, MAX_PARALLEL),
            },
        ),
        "rules": _text(0, 12_000),
        "imported_from": _text(0, 4096),
        "sections": _listing(
            _record(
                {
                    "id": _matching(SECTION_ID, "a slug such as what-is-true"),
                    "title": _text(1, 160),
                    "markdown": _text(0, 40_000),
                },
                {},
            ),
            0,
            24,
            "sections",
        ),
    },
)


def _duplicates(rows: list, what: str, path: str, problems: list[str]) -> None:
    seen: set[str] = set()
    for index, row in enumerate(rows):
        if row["id"] in seen:
            problems.append(f'{path}[{index}].id: duplicate {what} id "{row["id"]}"')
        seen.add(row["id"])


def _loop(steps: list[dict]) -> list[str] | None:
    """One loop in the `after` graph, as the ids it runs through, or None."""
    after = {step["id"]: [dep for dep in step["after"]] for step in steps}
    settled: set[str] = set()
    for start in after:
        trail: list[str] = []
        stack = [(start, iter(after[start]))]
        on_trail = {start}
        trail.append(start)
        while stack:
            node, deps = stack[-1]
            dep = next(deps, None)
            if dep is None:
                stack.pop()
                on_trail.discard(node)
                settled.add(node)
                trail.pop()
            elif dep in on_trail:
                return [*trail[trail.index(dep) :], dep]
            elif dep in after and dep not in settled:
                stack.append((dep, iter(after[dep])))
                on_trail.add(dep)
                trail.append(dep)
    return None


def validate(plan: object) -> list[str]:
    """Every problem with a plan, as `path: what is wrong`. Empty means it is one. The module note owns the rules."""
    problems: list[str] = []
    _PLAN(plan, "", problems)
    if problems:
        return problems  # the rules below read a shape that is not there
    assert isinstance(plan, dict)
    steps, phases, models = plan["steps"], plan["phases"], plan["models"]
    _duplicates(models, "model", "models", problems)
    _duplicates(phases, "phase", "phases", problems)
    _duplicates(steps, "step", "steps", problems)
    _duplicates(plan.get("sections") or [], "section", "sections", problems)
    by_id = {step["id"]: step for step in steps}
    phase_ids, model_ids = {phase["id"] for phase in phases}, {model["id"] for model in models}
    for index, step in enumerate(steps):
        at = f"steps[{index}]"
        if step["phase"] not in phase_ids:
            problems.append(f'{at}.phase: unknown phase "{step["phase"]}"')
        if step["model"] not in model_ids:
            problems.append(f'{at}.model: unknown model "{step["model"]}"; the plan lists {", ".join(sorted(model_ids))}')
        for dep in step["after"]:
            if dep not in by_id:
                problems.append(f'{at}.after: unknown step "{dep}"')
        if step["state"] == "done" and not step.get("done"):
            problems.append(f"{at}: a done step needs done: {{at, note}}")
        if step.get("done"):
            evidence = step["done"].get("evidence")
            if step.get("checks"):
                runs = sum(check["kind"] == "github" for check in step["checks"])
                if not evidence or evidence["criteria"] != criteria_digest(step) or len(evidence["runs"]) != runs:
                    problems.append(
                        f"{at}.done: missing or stale check evidence. Restore the step and reopen before editing checks"
                    )
            elif evidence:
                problems.append(f"{at}.done: evidence needs checks")
        if step["state"] != "done" and step.get("done"):
            problems.append(f"{at}.done: only a done step carries done")
    if problems:
        return problems
    loop = _loop(steps)
    if loop:
        return [f"steps: a loop in after: {' → '.join(loop)}"]
    for index, step in enumerate(steps):
        if step["state"] == "done":
            late = [dep for dep in step["after"] if by_id[dep]["state"] not in SETTLED]
            if late:
                problems.append(f"steps[{index}]: {step['id']} is done, but {', '.join(late)} is not done")
    return problems


def checked(plan: object) -> dict:
    """`plan` when it is one; else a PlanError listing every problem."""
    problems = validate(plan)
    if problems:
        raise PlanError("not a valid plan:\n" + "\n".join(f"  {problem}" for problem in problems))
    assert isinstance(plan, dict)
    return plan


# ── reading a plan ──────────────────────────────────────────────────────────


def step_of(plan: Mapping, step_id: str) -> dict:
    for step in plan["steps"]:
        if step["id"] == step_id:
            return step
    known = ", ".join(step["id"] for step in plan["steps"])
    raise PlanError(f"no step {step_id} in this plan. Its steps: {known}")


def run_settings(plan: Mapping) -> dict:
    """What a run of this plan starts with, as far as the plan says: `base`, `parallel`, both or neither. The reader:
    `lead start` (`lead/base.py` owns why the plan says it as data)."""
    return dict(plan.get("run") or {})


def waves(plan: Mapping) -> dict[str, int]:
    """Each step's wave: 1 with nothing before it, else one past the latest step it follows."""
    after = {step["id"]: step["after"] for step in plan["steps"]}
    wave: dict[str, int] = {}

    def depth(step_id: str, seen: tuple[str, ...]) -> int:
        if step_id not in wave:
            deps = [dep for dep in after.get(step_id, ()) if dep in after and dep not in seen]
            wave[step_id] = 1 + max((depth(dep, (*seen, step_id)) for dep in deps), default=0)
        return wave[step_id]

    for step_id in after:
        depth(step_id, ())
    return wave


def waits_on(plan: Mapping, step: Mapping) -> list[str]:
    """The steps `step` follows that are neither done nor dropped."""
    state = {row["id"]: row["state"] for row in plan["steps"]}
    return [dep for dep in step["after"] if state.get(dep) not in SETTLED]


def step_status(plan: Mapping, step: Mapping) -> str:
    """What a chip shows: `done`, `doing`, `dropped`, or for a todo step `ready` or `waiting`."""
    if step["state"] != "todo":
        return step["state"]
    return "waiting" if waits_on(plan, step) else "ready"


def ready_steps(plan: Mapping) -> list[dict]:
    return [step for step in plan["steps"] if step_status(plan, step) == "ready"]


def unblocks(plan: Mapping, step_id: str) -> list[str]:
    return [step["id"] for step in plan["steps"] if step_id in step["after"]]


def progress(plan: Mapping) -> dict[str, int]:
    """`done` out of `owed` (a dropped step is not owed), with the other counts a headline needs."""
    count = dict.fromkeys(("done", "doing", "ready", "waiting", "dropped"), 0)
    for step in plan["steps"]:
        count[step_status(plan, step)] += 1
    return {**count, "owed": len(plan["steps"]) - count["dropped"]}


def view(plan: Mapping) -> dict:
    """What the rack draws without computing: each step's wave and status, and the counts."""
    return {
        "wave": waves(plan),
        "status": {step["id"]: step_status(plan, step) for step in plan["steps"]},
        "progress": progress(plan),
    }


# ── changing a plan ─────────────────────────────────────────────────────────


def claim(plan: dict, step_id: str, by: str, at: str, *, force: bool = False) -> bool:
    """Mark a step `doing` for `by`. False when `by` already holds it. `force` is the LEAD reconcile's:
    a worker the bridge says is working outranks the plan's order."""
    step = step_of(plan, step_id)
    if step["state"] == "doing" and (step.get("claim") or {}).get("by") == by:
        return False
    if step["state"] in SETTLED:
        raise PlanError(f"{step_id} is {step['state']}: `tldrack plan reopen {step_id}` first")
    if step["state"] == "doing" and not force:
        holder = (step.get("claim") or {}).get("by") or "someone"
        raise PlanError(f"{step_id} is held by {holder}")
    late = waits_on(plan, step)
    if late and not force:
        raise PlanError(f"{step_id} waits on {', '.join(late)}")
    step["state"], step["claim"] = "doing", {"by": by[:120], "at": at}
    return True


def mark_done(plan: dict, step_id: str, note: str, at: str, *, verify: Callable[[dict], dict] | None = None) -> None:
    """Mark a step done with its proof. Refuses a step whose `after` list is not settled: the order is the plan."""
    step = step_of(plan, step_id)
    if step["state"] == "done":
        raise PlanError(f"{step_id} is already done ({(step.get('done') or {}).get('note') or 'no note'})")
    if step["state"] == "dropped":
        raise PlanError(f"{step_id} is dropped: `tldrack plan reopen {step_id}` first")
    late = waits_on(plan, step)
    if late:
        raise PlanError(f"{step_id} follows {', '.join(late)}, which is not done. Finish or drop that first")
    if step.get("gate") == "operator" and not note.strip():
        raise PlanError(f"{step_id} needs the operator's verdict")
    done: dict = {"at": at, "note": " ".join(note.split())[:400]}
    if step.get("checks"):
        if verify is None:
            raise PlanError(f"{step_id} needs verification at its delivered commit")
        done["evidence"] = verify(step)
    step["state"], step["done"] = "done", done
    step.pop("claim", None)


def drop(plan: dict, step_id: str, reason: str) -> None:
    """The plan no longer owes this step. What followed it no longer waits on it."""
    step = step_of(plan, step_id)
    if step["state"] == "done":
        raise PlanError(f"{step_id} is done: a finished step is not dropped")
    if step["state"] == "dropped":
        raise PlanError(f"{step_id} is already dropped")
    step["state"] = "dropped"
    step.pop("claim", None)
    said = f"Dropped: {' '.join(reason.split())}"
    step["notes"] = f"{step['notes']}\n{said}"[:MAX_NOTES] if step.get("notes") else said[:MAX_NOTES]


def note_lines(notes: object) -> list[str]:
    """A step's notes as its lines, blank ones dropped: one line per note `add_note` appended."""
    return [line.strip() for line in str(notes or "").splitlines() if line.strip()]


def add_note(plan: dict, step_id: str, text: str) -> bool:
    """Append one note to a step a later session is still to run, as one line under what it already says.

    A note is for the session that runs the step next, so a done or dropped step takes none: nobody would
    read it. Whitespace folds to one line, which is what lets a reader see each note whole (`note_lines`)
    and lets `lead/plan_link.py` serve a registered step exactly the notes its stored brief lacks. The
    same note twice is said once (a retried `tldrack plan note`): False, and nothing changes. Past
    `MAX_NOTES` it refuses, because cutting would drop a note someone already relies on."""
    step = step_of(plan, step_id)
    if step["state"] in SETTLED:
        raise PlanError(f"{step_id} is {step['state']}: a note is for a step a session is still to run")
    said = " ".join(text.split())
    if not said:
        raise PlanError("a note needs words")
    if said in note_lines(step.get("notes")):
        return False
    notes = f"{step['notes']}\n{said}" if step.get("notes") else said
    if len(notes) > MAX_NOTES:
        raise PlanError(
            f"{step_id}'s notes would be {len(notes)} characters, over {MAX_NOTES}: shorten this note, or move "
            "what the notes say into the step's change or test"
        )
    step["notes"] = notes
    return True


def reopen(plan: dict, step_id: str) -> None:
    """Back to `todo`. Refused while a done step follows it: that step's proof rests on this one."""
    step = step_of(plan, step_id)
    if step["state"] == "todo":
        raise PlanError(f"{step_id} is already todo")
    built_on = [row["id"] for row in plan["steps"] if step_id in row["after"] and row["state"] == "done"]
    if built_on and step["state"] in SETTLED:
        raise PlanError(f"{', '.join(built_on)} is done and follows {step_id}: reopen that first")
    step["state"] = "todo"
    step.pop("claim", None)
    step.pop("done", None)


# ── a plan as text ──────────────────────────────────────────────────────────

MARKS = {"done": "✓", "doing": "◐", "ready": "▶", "waiting": "·", "dropped": "✕"}


def _label(plan: Mapping, model_id: str) -> str:
    model = next((row for row in plan["models"] if row["id"] == model_id), None)
    return (model or {}).get("label") or model_id


def _headline(plan: Mapping) -> str:
    count = progress(plan)
    parts = [f"{count['done']} / {count['owed']} done"]
    parts += [f"{count[key]} {key}" for key in ("doing", "ready", "waiting", "dropped") if count[key]]
    return f"{plan['title']} — {' · '.join(parts)}"


def _standing(plan: Mapping, step: Mapping) -> str:
    """One step's state in words, for a line or a brief's heading."""
    status = step_status(plan, step)
    if status == "done":
        done = step.get("done") or {}
        return " · ".join(part for part in ("done", done.get("at"), done.get("note")) if part)
    if status == "doing":
        return f"doing · {(step.get('claim') or {}).get('by') or 'unclaimed'}"
    if status == "waiting":
        return f"waits on {', '.join(waits_on(plan, step))}"
    if status == "ready" and step.get("gate") == "operator":
        return "ready · with the operator"
    return status


def status_text(plan: Mapping) -> str:
    """The plan in a terminal: the count, what is ready, then every step under its phase."""
    wave = waves(plan)
    ready = [step for step in ready_steps(plan) if step.get("gate") != "operator"]
    lines = [_headline(plan)]
    if ready:
        lines.append("READY NOW: " + " · ".join(f"{step['id']} ({_label(plan, step['model'])})" for step in ready))
    width = max(len(step["id"]) for step in plan["steps"])
    for phase in plan["phases"]:
        rows = [step for step in plan["steps"] if step["phase"] == phase["id"]]
        if not rows:
            continue
        lines += ["", f"Phase {phase['id']} · {phase['title']}"]
        for step in rows:
            mark = MARKS[step_status(plan, step)]
            facts = f"{_label(plan, step['model'])} · {step.get('size') or '-'} · wave {wave[step['id']]}"
            lines.append(f"  {mark} {step['id']:<{width}}  {step['title']}  [{facts}]  {_standing(plan, step)}")
    return "\n".join(lines)


def next_text(plan: Mapping, plan_path: str) -> str:
    """One line per ready step, with the model it wants and the command that prints its brief."""
    ready = ready_steps(plan)
    if not ready:
        count = progress(plan)
        left = count["doing"] + count["waiting"]
        return "Nothing is ready: " + (
            "every step is done or dropped." if not left else f"{count['doing']} doing, {count['waiting']} waiting."
        )
    lines = []
    for step in sorted(ready, key=lambda row: row.get("gate") == "operator"):
        who = "WITH THE OPERATOR · " if step.get("gate") == "operator" else ""
        size = f" · {step['size']}" if step.get("size") else ""
        lines.append(
            f"{who}{step['id']} · {step['title']} · {_label(plan, step['model'])}{size}\n    tldrack plan brief {step['id']} --plan {plan_path}"
        )
    return "\n".join(lines)


#: Where a brief's rules begin and where they end: `brief_text` writes both, `without_rules` reads them back.
RULES_HEADING = "## Rules for every step"
WHEN_DONE = "When the done-when line holds: "
#: How a LEAD worker's brief ends, by whether its step has an operator gate: `brief_text` writes one, `is_led_brief` reads both.
LED_ENDINGS = {
    gated: f"{WHEN_DONE}finish with `tldrack lead ready`. {instruction}"
    for gated, instruction in (
        (True, "The operator decides. Do not tick it."),
        (False, "Your lead's close ticks the plan; do not tick it."),
    )
}


def brief_text(plan: Mapping, step_id: str, plan_path: str, *, led: bool = False, rules: bool = True) -> str:
    """One step and the plan's rules: everything a session needs to run it cold, and nothing else of the plan.
    `led` tells a LEAD worker to report its work. `rules=False` leaves the rules out and says where they are,
    for a brief that must stay short."""
    step = step_of(plan, step_id)
    phase = next((row for row in plan["phases"] if row["id"] == step["phase"]), {"id": step["phase"], "title": ""})
    state = {row["id"]: row["state"] for row in plan["steps"]}
    after = ", ".join(f"{dep} ({state[dep]})" for dep in step["after"]) or "nothing"
    facts = [f"Model: {_label(plan, step['model'])}", f"Wave {waves(plan)[step_id]}"]
    if step.get("size"):
        facts.insert(1, f"Size: {step['size']}")
    if step.get("risk"):
        facts.append(f"Risk: {step['risk']}")
    gated = step.get("gate") == "operator"
    if gated:
        facts.append("Gate: with the operator")
    lines = [
        f"# Step {step['id']} · {step['title']}   [{_standing(plan, step).upper()}]",
        f"Plan: {plan['title']} ({plan_path})",
        f"Phase {phase['id']} · {phase['title']}   {'   '.join(facts)}",
        f"After: {after}   Unblocks: {', '.join(unblocks(plan, step_id)) or 'nothing'}",
    ]
    base = run_settings(plan).get("base")
    if base and not led:  # a LEAD worker's base is its run's, which may differ: `lead brief` says it
        lines.append(f"Base: branch from origin/{base}, and open the pull request against {base}")
    if step.get("files"):
        lines += ["", "Files:", *(f"  {path}" for path in step["files"])]
    for key, title in (("change", "Change"), ("test", "Test"), ("done_when", "Done when")):
        if step.get(key):
            lines += ["", f"{title}: {step[key]}"]
    if step.get("checks"):
        lines += ["", f"Required checks on the committed revision (tldrack plan verify {step_id}):", json.dumps(step["checks"])]
    if step.get("notes"):
        lines += ["", NOTES_LEAD + step["notes"]]
    if plan.get("rules") and rules:
        lines += ["", RULES_HEADING, plan["rules"]]
    elif plan.get("rules"):
        lines += ["", f"The plan's rules for every step: tldrack plan brief {step['id']} --plan {plan_path}"]
    if led:
        lines += ["", LED_ENDINGS[gated]]
    elif gated:
        lines += [
            "",
            f'{WHEN_DONE}only with the operator’s approval, run tldrack plan done {step_id} "<verdict>" --plan {plan_path}',
        ]
    else:
        lines += ["", f'{WHEN_DONE}tldrack plan done {step["id"]} "<the PR or branch>" --plan {plan_path}']
    return "\n".join(lines)


def is_led_brief(text: str, step_id: str) -> bool:
    """Whether `text` is `brief_text(…, led=True)` of `step_id` as some state of its plan gave it, and not a brief
    somebody wrote or changed the end of."""
    return text.startswith(f"# Step {step_id} · ") and text.endswith(tuple(LED_ENDINGS.values()))


def without_rules(brief: str, instead: str) -> str:
    """A stored `brief_text` with `instead` where the plan's rules were. One that holds no rules comes back as it is."""
    before, heading, after = brief.rpartition(f"\n\n{RULES_HEADING}\n")
    if not heading:
        return brief
    end = after.rfind(f"\n\n{WHEN_DONE}")
    return before + instead + (after[end:] if end >= 0 else "")


#: The section that keeps what the author asked the operator before writing a step, and what came back:
#: owned by `plan_guide.py` — see the note there (ASK FIRST).
DECIDED_SECTION = "decided"
_DECIDED_START = (
    "| # | Question | Answer | Decided by | Shapes |\n"
    "|---|---|---|---|---|\n"
    "| 1 | A question asked before the first step was written | What came back | operator | 1.1 |\n"
    "| 2 | Something decided without asking | The default taken, and why | author | 1.1 |"
)


def empty_plan(title: str) -> dict:
    """What `tldrack plan new` writes: the smallest valid plan, shaped for an author to fill in."""
    return {
        "format": FORMAT,
        "title": title,
        "summary": "Two or three sentences: the pain, what is true today, and what the plan changes.",
        "run": {"base": "main"},
        "models": [
            {"id": "strong", "label": "Strong", "use": "designs a contract other steps build on, or changes a shared core file"},
            {"id": "fast", "label": "Fast", "use": "follows a contract that is already written"},
        ],
        "rules": "A fresh worktree per step, and a pull request. Test only what you touched.",
        "phases": [
            {"id": "1", "title": "The first thing the operator can see", "delivers": "What is visible once this phase lands."}
        ],
        "steps": [
            {
                "id": "1.1",
                "phase": "1",
                "title": "Name the step by what it changes",
                "model": "strong",
                "after": [],
                "size": "M",
                "files": ["path/to/file"],
                "change": "The exact change, by function.",
                "test": "The test that proves it.",
                "done_when": "One line an observer can check.",
                "state": "todo",
            }
        ],
        "sections": [{"id": DECIDED_SECTION, "title": "What was decided before the first step", "markdown": _DECIDED_START}],
    }
