"""Property tests for plan JSON: the checker takes anything, and a plan it passes is one every reader can draw.

A plan is a file agents write by hand and the bridge takes over a route, so `validate` must answer any value
with a list of sentences, and its empty list must be a promise: the readers (`waves`, `view`, `status_text`,
`brief_text`) run, the waves are an order, and the canonical text survives a write and a read. The plans are
the shared `base` vector with an arbitrary path set to an arbitrary value; nothing is borrowed from a real plan.

The profiles and the seed: tests/conftest.py § property tests.
"""

import copy
import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from test_property_transcripts import JSON, often

from tldrack import plan_doc

VECTORS = Path(__file__).resolve().parents[2] / "schemas" / "tests" / "fixtures" / "plan-vectors.json"
BASE = json.loads(VECTORS.read_text())["base"]
STEP_IDS = [step["id"] for step in BASE["steps"]]
PHASE_IDS = [phase["id"] for phase in BASE["phases"]]
MODEL_IDS = [model["id"] for model in BASE["models"]]
PAGE = f"<!DOCTYPE html><title>a plan</title>{plan_doc.ISLAND_OPEN}{{}}{plan_doc.ISLAND_CLOSE}<p>after</p>"
PLAN_PATH = "docs/plans/a-plan.html"

# ── strategies ───────────────────────────────────────────────────────────────

TEXT = often(st.text(max_size=24), st.sampled_from(["", "</script><script>x</script>", "<!-- x -->", "a\nb"]))
#: A step id that is one of the base's, or one nobody holds.
STEP_ID = often(st.sampled_from(STEP_IDS), st.sampled_from(["9.9", "S1", "", "a b"]))
#: The value a key's name says it holds, now and then anything at all: enough plans stay valid to reach the readers.
PLAUSIBLE = {
    "after": st.lists(STEP_ID, max_size=3),
    "state": st.sampled_from(plan_doc.STATES),
    "model": often(st.sampled_from(MODEL_IDS), st.sampled_from(["nobody", "Bad Id"])),
    "phase": often(st.sampled_from(PHASE_IDS), st.sampled_from(["9"])),
    "id": STEP_ID,
    "size": st.sampled_from([*plan_doc.SIZES, None]),
    "gate": st.sampled_from(["operator", None]),
    "risk": st.sampled_from(["high", None]),
    "claim": st.none() | st.fixed_dictionaries({"by": st.text(min_size=1, max_size=8), "at": st.text(max_size=8)}),
    "done": st.none() | st.fixed_dictionaries({"at": st.text(max_size=8), "note": st.text(max_size=8)}),
    "files": st.lists(st.text(min_size=1, max_size=12), max_size=3),
}
NEW_STEP = st.fixed_dictionaries(
    {
        "id": STEP_ID,
        "phase": PLAUSIBLE["phase"],
        "title": st.text(min_size=1, max_size=12),
        "model": PLAUSIBLE["model"],
        "after": PLAUSIBLE["after"],
        "state": PLAUSIBLE["state"],
    },
    optional={key: PLAUSIBLE[key] for key in ("size", "gate", "risk", "claim", "done", "files")},
)


def paths_of(value: object, at: tuple = ()) -> list[tuple]:
    """Every path into `value`, and one past the end of each list (an append)."""
    found = [at] if at else []
    if isinstance(value, dict):
        for key, inner in value.items():
            found += paths_of(inner, (*at, key))
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            found += paths_of(inner, (*at, index))
        found.append((*at, len(value)))
    return found


#: Where an edit lands: every path the base holds, plus each optional key a step or the plan lacks. Drawn from a
#: list, not walked key by key, which would favour the first key of every object (Hypothesis draws small first);
#: the steps' paths come first for the same reason.
PATHS = sorted(
    [
        *paths_of(BASE),
        *((key,) for key in plan_doc._PLAN_KEYS if key not in BASE),
        *(("steps", index, key) for index, step in enumerate(BASE["steps"]) for key in plan_doc._STEP_KEYS if key not in step),
    ],
    key=lambda path: path[0] != "steps",
)


def value_for(path: tuple) -> st.SearchStrategy:
    """What to set at `path`: a whole step in the steps list, the plausible value for a known name, else text."""
    key = path[-1]
    plausible = NEW_STEP if path[:1] == ("steps",) and len(path) == 2 else PLAUSIBLE.get(key) if isinstance(key, str) else None
    return often(plausible if plausible is not None else TEXT, JSON)


def set_at(plan: dict, path: tuple, value: object) -> None:
    """Set `path` to `value`, appending one past a list's end; a path an earlier edit took away is skipped."""
    node: object = plan
    for key in path[:-1]:
        if isinstance(node, dict):
            held = key in node
        else:
            held = isinstance(node, list) and isinstance(key, int) and key < len(node)
        if not held:
            return
        node = node[key]
    key = path[-1]
    if isinstance(node, dict) and isinstance(key, str):
        node[key] = value
    elif isinstance(node, list) and isinstance(key, int) and key <= len(node):
        node[key : key + 1] = [value]


#: A step's `after` rewired to steps the plan holds, itself included: how a hand edit makes a loop.
REWIRE = st.tuples(
    st.sampled_from(range(len(STEP_IDS))).map(lambda index: ("steps", index, "after")),
    st.lists(st.sampled_from(STEP_IDS), min_size=1, max_size=2),
)
#: Any path set to a value for it, now and then a key nobody knows.
EDIT = often(
    st.sampled_from(PATHS),
    st.tuples(st.sampled_from(PATHS), st.text(max_size=6)).map(lambda pair: (*pair[0], pair[1])),
).flatmap(lambda path: st.tuples(st.just(path), value_for(path)))


@st.composite
def edited_plans(draw) -> dict:
    """The base plan with one or two edits: a path set to a value, or a step's `after` rewired."""
    plan = copy.deepcopy(BASE)
    for _ in range(draw(st.integers(min_value=1, max_value=2))):
        path, value = draw(EDIT | REWIRE)
        set_at(plan, path, value)
    return plan


# ── the checker and the readers ──────────────────────────────────────────────


@given(edited_plans())
def test_a_plan_the_checker_passes_is_one_every_reader_draws(plan):
    problems = plan_doc.validate(plan)
    assert isinstance(problems, list) and all(isinstance(problem, str) and problem for problem in problems)
    if problems:
        return
    wave = plan_doc.waves(plan)
    for step in plan["steps"]:
        for dep in step["after"]:
            assert wave[step["id"]] > wave[dep], f"{step['id']} follows {dep}, but its wave is not later"
    plan_doc.view(plan)
    plan_doc.status_text(plan)
    for step in plan["steps"]:
        plan_doc.brief_text(plan, step["id"], PLAN_PATH)
    canonical = plan_doc.canonical(plan)
    assert plan_doc.canonical(canonical) == canonical
    assert plan_doc.read_island(plan_doc.write_island(PAGE, plan)) == canonical


@given(JSON)
def test_the_checker_answers_any_value_with_sentences(value):
    problems = plan_doc.validate(value)
    assert problems and all(isinstance(problem, str) for problem in problems)


#: Blocks a hand-edited or hostile file can carry: past the int-parse limit, past the decoder's depth, two, none.
HOSTILE_BLOCKS = (
    f"{plan_doc.ISLAND_OPEN}{'[' * 200_000}{plan_doc.ISLAND_CLOSE}",
    f'{plan_doc.ISLAND_OPEN}{{"a": 1{"7" * 5000}}}{plan_doc.ISLAND_CLOSE}',
    f"{plan_doc.ISLAND_OPEN}{{}}{plan_doc.ISLAND_CLOSE}" * 2,
    plan_doc.ISLAND_OPEN,
)
ISLAND_TEXT = st.one_of(
    st.builds(lambda body: f"{plan_doc.ISLAND_OPEN}{body}{plan_doc.ISLAND_CLOSE}", TEXT | JSON.map(json.dumps)),
    st.sampled_from(HOSTILE_BLOCKS),
    st.text(max_size=40),
)


@given(st.tuples(st.text(max_size=12), ISLAND_TEXT, st.text(max_size=12)).map("".join))
def test_reading_a_block_out_of_any_text_says_why_or_gives_an_object(text):
    try:
        plan = plan_doc.read_island(text)
    except plan_doc.PlanError:
        return
    assert isinstance(plan, dict)


def test_a_block_nested_past_the_decoder_is_refused_in_a_sentence():
    """Shrunk by the property above: nesting past the decoder's depth raised RecursionError, not PlanError."""
    with pytest.raises(plan_doc.PlanError):
        plan_doc.read_island(HOSTILE_BLOCKS[0])
