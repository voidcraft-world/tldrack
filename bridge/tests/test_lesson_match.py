"""Which lessons fit a step (`tldrack/lessons/match.py`). Every step, lesson and repository here is invented."""

import itertools
import json
from pathlib import Path

import pytest

from tldrack import plan_doc
from tldrack.lessons import match
from tldrack.lessons.match import Match, PathMatch, breadth, matches, pick, step_facts

HERE, ELSEWHERE = "recipe-box-0123abcd", "seed-shop-89abcdef"
RULES = "- **Order.** Never defrost the walrus freezer. See `docs/rules/freezer.md`."


def lesson(paths=(), terms=(), *, id="L-00000001", at=100, repository=HERE):
    return {"id": id, "repository": repository, "at": at, "scope": {"paths": list(paths), "terms": list(terms)}}


def plan_brief(
    *, files=("store/pantry.py", "store/tests/test_pantry.py"), change="Count each jar once.", rules=RULES, short=False
):
    """A brief as the rack stores one: `plan_doc.brief_text` writes it, so a change of its format fails here."""
    plan = json.loads(
        (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/plan-vectors.json").read_text(encoding="utf-8")
    )["base"]
    step = plan["steps"][0]
    step.update(
        files=list(files), change=change, test="Weigh the turnip.", done_when="The marmot sleeps.", notes="Ask the heron."
    )
    plan["rules"] = rules
    assert plan_doc.validate(plan) == []
    return plan_doc.brief_text(plan, step["id"], "/srv/recipe-box/docs/plans/pantry.html", led=True, rules=not short)


def facts_of(brief=None, title="Label the pantry", repository=HERE):
    return step_facts({"title": title, "brief": plan_brief() if brief is None else brief}, repository)


# ── What fits ─────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("why", "scope", "expected"),
    [
        ("a path alone", (["store/*.py"], []), Match((PathMatch("store/*.py", "store/pantry.py"),), (), 1)),
        (
            "a path, and one term said beside it",
            (["store/**"], ["jar", "spoon"]),
            Match((PathMatch("store/**", "store/pantry.py"),), ("jar",), 1),
        ),
        ("two terms, one of the title", ([], ["Jar", "PANTRY"]), Match((), ("Jar", "PANTRY"), 0)),
        ("the only term", ([], ["each  jar"]), Match((), ("each  jar",), 0)),
        ("the only term, in two spellings", ([], ["Jar", "jar"]), Match((), ("Jar",), 0)),
        ("one term of two", ([], ["jar", "spoon"]), None),
        ("one term of two, in two spellings", ([], ["jar", "JAR", "spoon"]), None),
        ("a part of a word", ([], ["pant", "ount"]), None),
        ("neither", (["cellar/**"], ["spoon", "ladle"]), None),
        ("words of the rules alone", ([], ["walrus", "freezer"]), None),
        ("a path of the rules alone", (["docs/rules/*"], []), None),
        ("words of the test, the done-when and the notes alone", ([], ["turnip", "marmot", "heron"]), None),
        ("a glob of everything", (["**"], []), Match((PathMatch("**", "store/pantry.py"),), (), 0)),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_what_fits_and_why(why, scope, expected):
    assert matches(lesson(*scope), facts_of()) == expected


@pytest.mark.parametrize("repository", [ELSEWHERE, None, ""])
def test_a_step_of_another_repository_or_of_none_gets_nothing(repository):
    everything = lesson(["**"], ["jar"])
    assert matches(everything, facts_of())
    assert matches(everything, facts_of(repository=repository)) is None
    assert matches({**everything, "repository": repository or ""}, facts_of(repository=None)) is None


def test_the_path_named_is_the_one_the_glob_fits_best():
    facts = facts_of(plan_brief(files=["ui/a.ts", "store/b.ts", "store/c.ts"]))
    assert matches(lesson(["**/*.ts", "{ui/x,store}/*.ts"]), facts) == Match(
        (PathMatch("**/*.ts", "ui/a.ts"), PathMatch("{ui/x,store}/*.ts", "store/b.ts")), (), 1
    )


# ── Globs ─────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("glob", "path", "fits"),
    [
        ("store/pantry.py", "store/pantry.py", True),
        ("pantry.py", "store/pantry.py", False),
        ("store", "store/pantry.py", False),
        ("store/*", "store/tests/a.py", False),
        ("store/**", "store/tests/a.py", True),
        ("store/**", "store", True),
        ("store/**", "old/store/a.py", False),
        ("store/**/a.py", "store/a.py", True),
        ("**/a.py", "a.py", True),
        ("**/a.py", "store/deep/a.py", True),
        ("**/tests/**/*.py", "store/tests/deep/er/a.py", True),
        ("**/tests/**/*.py", "store/deep/a.py", False),
        ("Store/*", "store/a.py", False),
        ("store/*", "store/.hidden", True),
        ("store/a?.py", "store/ab.py", True),
        ("store/[ab].py", "store/a.py", True),
        ("store/[!ab].py", "store/a.py", False),
        ("pages/[id].vue", "pages/[id].vue", True),
        ("ui/*.{ts,vue}", "ui/a.vue", True),
        ("ui/*.{ts,vue}", "ui/a.py", False),
        ("{ui,store/{tests,data}}/*", "store/data/a.py", True),
        ("store/{,tests/}a.py", "store/a.py", True),
        ("pages/{id}.vue", "pages/{id}.vue", True),
        ("store/{a,b", "store/a", False),
        ("{a,b}" * 6, "ababab", True),
        ("{a,b}" * 7, "abababa", False),
        ("{a,b}" * 40, "ab" * 20, False),
        ("**/" * 60 + "z", "/".join("a" * 60), False),
    ],
)
def test_a_glob_is_anchored_to_the_root(glob, path, fits):
    facts = match.StepFacts(HERE, (path,), "")
    assert (matches(lesson([glob]), facts) is not None) is fits


# ── What a step is about ──────────────────────────────────────────────────────────────────────────────────────────


def test_a_plans_brief_gives_its_files_and_its_change_part():
    facts = facts_of(plan_brief(change="Count each jar once.\n\nMove `cellar/rack.py` too."))
    assert facts.paths == ("store/pantry.py", "store/tests/test_pantry.py")
    assert facts.words == "label the pantry count each jar once. move `cellar/rack.py` too."


@pytest.mark.parametrize("how", [{}, {"rules": ""}, {"short": True}], ids=["rules", "no rules", "a pointer to the rules"])
def test_without_a_list_the_paths_are_those_the_text_names(how):
    brief = plan_brief(files=[], change="Move cellar/rack.py, then read `store/pantry.py:12`.", **how)
    assert facts_of(brief).paths == ("cellar/rack.py", "store/pantry.py")


@pytest.mark.parametrize(
    ("text", "paths"),
    [
        ("Files:\n  Makefile\n  app/(shop)/$id.tsx\n\nChange: see cellar/a.py", ("Makefile", "app/(shop)/$id.tsx")),
        (
            "Files:\n\n- `store/a.py`: the jars, as in cellar/b.py\n- README.md (one line)\n\nThen c/d.py",
            ("store/a.py", "cellar/b.py", "README.md"),
        ),
        ("**Files:** `store/a.py`, ./ui/{b,c}.ts, d.md.\nThen e/f.py", ("store/a.py", "ui/b.ts", "ui/c.ts", "d.md")),
        ("Files: none yet\n\nStart at store/a.py.", ("store/a.py",)),
        ("Files:\n\nChange: start at store/a.py", ("store/a.py",)),
        ("Files:\r\n  store/a.py\r\n\r\nThen b/c.py", ("store/a.py",)),
        ("See [the page](docs/page.md), store/tests/ and ui/**.", ("docs/page.md", "store/tests", "ui/**")),
        ("Not https://example.com/a/b.py, /etc/hosts, ~/notes/a.md, $HOME/x/y, ../up/z.py or localhost:80/a/b.", ()),
        ("A bare pantry.py does not say where it is.", ()),
        ("", ()),
    ],
)
def test_a_leads_own_brief_is_read_too(text, paths):
    assert facts_of(text).paths == paths


def test_a_leads_own_brief_gives_all_its_words_but_the_rules():
    facts = facts_of("Do it with a ladle.\n\n## Rules for every step\nNo spoon.\n\n### More\nNo fork.")
    assert facts.words == "label the pantry do it with a ladle."


def test_a_long_brief_of_nothing_but_marks_is_read_in_one_pass():
    for mark in ("{", "{,", "a{", "*", "[", "a/", "-.", "Files:\n"):
        facts_of(mark * 6000)


# ── The pick and the breadth ──────────────────────────────────────────────────────────────────────────────────────


def test_the_pick_takes_the_most_specific_then_the_newest_then_the_id():
    ranked = [
        lesson(["store/tests/test_pantry.py"], id="L-00000009", at=1),
        lesson(["store/*.py"], ["jar"], id="L-00000008", at=1),
        lesson(["store/**"], id="L-00000007", at=9),
        lesson(["store/**"], id="L-00000003", at=5),
        lesson(["store/**"], id="L-00000004", at=5),
        lesson(["**"], id="L-00000006", at=9),
        lesson([], ["jar", "count", "pantry"], id="L-00000005", at=1),
        lesson([], ["jar", "count"], id="L-00000002", at=9),
    ]
    misses = [lesson(["cellar/**"]), lesson(["**"], repository=ELSEWHERE)]
    facts = facts_of()
    assert [picked.lesson for picked in pick([*misses, *reversed(ranked)], facts, most=99)] == ranked
    for some in itertools.permutations([*ranked[2:5], misses[0]]):
        first, second = pick(iter(some), facts)
        assert (first.lesson, second.lesson) == (ranked[2], ranked[3])
        assert first.match == matches(ranked[2], facts)
    assert pick(misses, facts) == []


def test_breadth_is_the_share_of_the_given_steps():
    steps = [
        facts_of(),
        facts_of(plan_brief(files=["ui/a.ts"])),
        facts_of(repository=ELSEWHERE),
        facts_of(repository=None),
    ]
    assert breadth(lesson(["**"]), steps) == 0.5
    assert breadth(lesson(["ui/**"]), steps) == 0.25
    assert breadth(lesson(["cellar/**"]), steps) == 0
    assert breadth(lesson(["**"]), []) == 0
