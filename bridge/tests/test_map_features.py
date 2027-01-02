"""The features of a project (`project_map/features.py`, `feature_routes.py`) and the glob dialect under them (`path_globs.py`).

The exchange that the browser reads too is what a store here answers, step by step. `World` is `test_map_store.py`'s. Who may ask is
proved over real HTTP on `test_map_routes.py`'s rack. Every name is invented."""

import copy
import itertools
import json
import random
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from test_map_routes import KITES, OPERATOR
from test_map_routes import World as Rack
from test_map_store import World, edge, idea, make_repository, pin, read, refusal, result, source
from test_memory_routes import PANE_OF

from tldrack.path_globs import ALTERNATIVES_MAX, GlobSet, alternatives, segments_match
from tldrack.project_map import feature_routes, features, routes, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.features import (
    MAP_DRAFT_MAX,
    MAP_FEATURES_MAX,
    FeatureRules,
    commit_rules,
    draft_features,
    features_for_path,
    observed,
    place,
    rules_of,
    slots_of,
)
from tldrack.project_map.ops import MapRack
from tldrack.project_map.store import MapEvent
from tldrack.rack_db import RackDb

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-features.json"
FIXTURE = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
EXCHANGE = {step["note"]: step for step in FIXTURE["exchange"]}
PAGE = Caller(not_operator=None, page=True)


# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────────


def check_reply(op, status, reply):
    return feature_routes.OPS[op].check(reply) if status == 200 else feature_routes.check_features_error(reply)


def chain_of(length, top=None):
    """New features, each under the one before it."""
    return [new(n, f"Fold {n}", parent=f"new-{n - 1}" if n > 1 else top) for n in range(1, length + 1)]


def checked(case):
    step = EXCHANGE[case["step"]]
    root = {"it": copy.deepcopy(step[case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    if case.get("absent"):
        del parent[last]
    else:
        parent[last] = chain_of(**case["chain"]) if "chain" in case else case["value"]
    if case["of"] == "request":
        return feature_routes.check_feature_request(root["it"])
    return check_reply(step["request"]["op"], step["status"], root["it"])


@pytest.mark.parametrize("step", FIXTURE["exchange"], ids=lambda step: step["note"])
def test_reads_the_exchange(step):
    asked = feature_routes.check_feature_request(copy.deepcopy(step["request"]))
    assert asked == ({"limit": 25, **step["request"]} if step["request"]["op"] != "commit_features" else step["request"])
    assert check_reply(step["request"]["op"], step["status"], copy.deepcopy(step["reply"])) == step["reply"]
    assert step["status"] == (200 if "code" not in step["reply"] else wire.MAP_REFUSALS[step["reply"]["code"]])


@pytest.mark.parametrize("case", FIXTURE["accepted"], ids=lambda case: case["why"])
def test_accepts(case):
    assert checked(case)


@pytest.mark.parametrize("case", FIXTURE["refused"], ids=lambda case: case["why"])
def test_refuses_at_the_same_place(case):
    with pytest.raises(wire.MapInvalid) as refused:
        checked(case)
    assert refused.value.at == case["refused_at"]


# ── A store ───────────────────────────────────────────────────────────────────────────────────────────────────────


class Shop(World):
    """A project whose ids and clock are the same every time, asked as the operator's page does."""

    def __init__(self, root):
        super().__init__(root)
        self.now = 1000.0
        made = itertools.count(1)
        ids = {"prj": iter(["prj-0a0a0a0a0a0a", "prj-0b0b0b0b0b0b"])}
        self.kept = self.store(new_id=lambda kind: next(ids[kind]) if kind in ids else f"{kind}-{next(made):012x}")
        self.logged = []
        self.ask_of = routes.MapRoutes(MapRack(self.kept, None, None, lambda: True), log=self.logged.append)
        self.pressed = itertools.count(1)
        self.boats = self.enroll("boats", "Paper boats")

    def enroll(self, name, label):
        self.serve(make_repository(self.root / name))
        return self.kept.enroll_project(str(self.root / name), label).id

    def says(self, project, title, *paths, files=(), rev=None, subject=None, **more):
        """A merge that changed these paths and cites these files. Its id."""
        cited = [source(project, {"kind": "file", "path": path}, title=path) for path in files]
        for each in cited:
            self.kept.append_event(project, read("source", each))
        scope = {"paths": list(paths), "revision": None, "conditions": None} if paths else None
        said = result(title, *(each["id"] for each in cited), scope=scope, **{"proof": {"kind": "claim", "pr": None}, **more})
        return self.kept.append_event(project, read("result", said, subject=subject)).item["id"]

    def ask(self, asked, *, status=200, caller=PAGE):
        answered, reply = self.ask_of.answer(asked, lambda: caller)
        assert answered == status, reply
        check_reply(asked["op"], status, copy.deepcopy(reply))
        return json.loads(json.dumps(reply))

    def list(self, project=None, **more):
        return self.ask({"op": "features", "project": project or self.boats, **more})

    def preview(self, wanted, overrides=(), *, project=None, version=None, **more):
        project = project or self.boats
        version = self.list(project)["latest"] if version is None else version
        asked = {"op": "preview_features", "project": project, "if_version": version}
        return self.ask({**asked, "features": wanted, "overrides": list(overrides), **more})

    def commit(self, wanted, overrides=(), *, project=None, version=None, press=None, status=200):
        project = project or self.boats
        version = self.list(project)["latest"] if version is None else version
        asked = {"op": "commit_features", "press": press or f"press-{next(self.pressed):04}", "project": project}
        return self.ask({**asked, "if_version": version, "features": wanted, "overrides": list(overrides)}, status=status)

    def table(self, name):
        with closing(sqlite3.connect(self.path)) as conn:
            return conn.execute(f"SELECT * FROM {name}").fetchall()


@pytest.fixture
def shop(tmp_path):
    return Shop(tmp_path)


def new(number, name, *globs, parent=None):
    return under({"id": f"new-{number}", "name": name, "globs": list(globs)}, parent)


def under(feature, parent):
    """The feature with this parent, or at the top, as a page that knows of parents sends it."""
    return {**feature, "parent": parent}


def unsaid(wanted):
    """The list as a page sends it that does not know of parents."""
    return [{name: said for name, said in each.items() if name != "parent"} for each in wanted]


def sent(reply):
    """The features of a reply as they would be sent again."""
    return [{name: each[name] for name in ("id", "name", "globs", "parent")} for each in reply["features"]]


def on(features, *, path=None, record=None):
    return {"path": path, "record": record, "features": list(features)}


def rules(*wanted, overrides=()):
    return FeatureRules(features=wanted, overrides=tuple(overrides))


def homes(shop, project=None):
    """Where each record is, by the names of features."""
    project = project or shop.boats
    held, _latest = rules_of(shop.kept, project)
    names = {each["id"]: each["name"] for each in held.features}
    placed = place(held, observed(shop.kept.read_as_of(project)))
    return {record: [names[each] for each in found] for record, found in placed.records.items()}


def fill(shop):
    """What the exchange is about: two folds of boats, a shop, and a note that no glob explains."""
    shop.says(shop.boats, "The hull folds", "folds/hull/wide.md", "folds/hull/narrow.md")
    shop.now += 60
    shop.says(shop.boats, "The sail folds", "folds/sail.md", "README.md")
    shop.now += 60
    shop.says(shop.boats, "The till adds up", "shop/till.py", files=["shop/prices.toml"])
    shop.now += 60
    shop.kept.append_event(shop.boats, pin(idea("Would wax help?"), press="press-wax1"))
    shop.now += 60


def test_the_exchange_is_what_a_store_answers(shop):
    fill(shop)
    for step in FIXTURE["exchange"]:
        assert shop.ask(step["request"], status=step["status"]) == step["reply"], step["note"]
        shop.now += 60


# ── Globs ─────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("glob", "fits", "fits_not"),
    [
        ("ui/**", ["ui", "ui/a.ts", "ui/src/deep/er/a.ts"], ["uix/a.ts", "src/ui/a.ts"]),
        ("ui/*", ["ui/a.ts", "ui/.env"], ["ui", "ui/src/a.ts"]),
        ("*", ["README.md", ".gitignore"], ["docs/README.md"]),
        ("**/README.md", ["README.md", "a/b/README.md"], ["README.md/x"]),
        ("**/tests/**/*.py", ["tests/a.py", "a/tests/b/c.py"], ["tests/a.ts", "testss/a.py"]),
        ("src/{a,b{c,d}}/x?.py", ["src/a/x1.py", "src/bc/x2.py", "src/bd/x3.py"], ["src/b/x1.py", "src/a/x.py"]),
        ("pages/[id].vue", ["pages/[id].vue", "pages/i.vue"], ["pages/x.vue"]),
        ("a/**/**/b", ["a/b", "a/x/y/b"], ["a/x", "b"]),
        ("Docs/a", ["Docs/a"], ["docs/a"]),
    ],
)
def test_a_glob_is_of_the_whole_path_from_the_top(glob, fits, fits_not):
    held = rules(new(1, "It", glob))
    for path in (*fits, *fits_not):
        assert bool(features_for_path(held, path)) is (path in fits), path


def test_many_globs_at_once_say_what_each_says_alone():
    draw = random.Random(7)
    parts = ["a", "b", "ab", "*", "**", "a*", "?", "[ab]", "{a,b}", "*b"]
    for _ in range(300):
        globs = ["/".join(draw.choices(parts, k=draw.randint(1, 4))) for _ in range(6)]
        held = GlobSet()
        for owner, glob in enumerate(globs):
            held.add(glob, owner)
        for _ in range(10):
            path = "/".join(draw.choices(["a", "b", "ab", "ba", "c"], k=draw.randint(1, 5)))
            alone = {
                owner
                for owner, glob in enumerate(globs)
                if any(segments_match(each.split("/"), path.split("/")) for each in alternatives(glob))
            }
            assert held.owners(path) == alone, (globs, path)


def test_an_explosion_of_braces_is_refused_and_never_built(shop):
    assert len(alternatives("{a,b}" * 6)) == ALTERNATIVES_MAX
    assert alternatives("{a,b}" * 7) == alternatives("{a,b,c,d}" * 90) == []
    for globs in (["{a,b}" * 7], ["{" + "a," * 150 + "b}"]):
        asked = {"op": "preview_features", "project": shop.boats, "if_version": 0, "overrides": []}
        reply = shop.ask({**asked, "features": [new(1, "Many", *globs)]}, status=400)
        assert reply["error"].startswith("request.features.0.globs.0 ")
    # Each of these is small enough alone.
    wide = [new(n, f"Wide {n}", "x{a,b}" * 6) for n in range(1, 17)]
    assert shop.commit(wide, version=0, status=400)["error"].startswith("request.features ")
    assert shop.table("map_feature_versions") == []


@pytest.mark.parametrize(
    "glob", ["/etc/**", "../x", "a/../b", "{..,a}/x", "{,a}/x", "a/{,b}", "~/x", "C:/x", "a\\b", "./a", "a//b", "a/"]
)
def test_a_glob_that_could_leave_the_repository_is_refused(shop, glob):
    assert shop.commit([new(1, "Out", glob)], version=0, status=400)["code"] == "invalid"
    assert shop.commit([new(1, "Out")], [on(["new-1"], path="../x")], version=0, status=400)["code"] == "invalid"
    assert shop.table("map_features") == []


# ── A home that stays ─────────────────────────────────────────────────────────────────────────────────────────────


def test_a_renamed_feature_keeps_its_id_its_place_and_what_it_has(shop):
    fill(shop)
    first = shop.commit([new(1, "Folds", "folds/**"), new(2, "Shop", "shop/**")])
    folds, till = sent(first)
    assert [each["slot"] for each in first["features"]] == [1, 2]
    before = homes(shop)
    again = shop.commit([{**folds, "name": "Paper"}, till])
    assert [(each["id"], each["slot"]) for each in again["features"]] == [
        (each["id"], each["slot"]) for each in first["features"]
    ]
    assert homes(shop) == {record: ["Paper" if name == "Folds" else name for name in names] for record, names in before.items()}


def test_neither_the_order_nor_a_neighbour_that_goes_moves_a_feature_and_one_that_comes_back_is_itself(shop):
    one, two, three = sent(shop.commit([new(n, f"F{n}", f"f{n}/**") for n in (1, 2, 3)]))
    places = {each["id"]: each["slot"] for each in shop.list()["features"]}
    shop.commit([three, one])
    assert [each["slot"] for each in shop.list()["features"]] == [3, 1]
    four = shop.commit([three, one, new(1, "F4")])["features"][2]
    assert four["slot"] == 4, "the place of one that is gone is never given away"
    shop.commit([one, two])
    assert {each["id"]: each["slot"] for each in shop.list()["features"]} == {one["id"]: 1, two["id"]: 2}
    assert places.items() <= slots_of(shop.kept, shop.boats).items()


def test_the_file_itself_keeps_a_place_and_a_version(shop):
    shop.commit([new(1, "Folds")])
    for statement in (
        "UPDATE map_features SET slot = 9",
        "DELETE FROM map_features",
        "UPDATE map_feature_versions SET rules = '{}'",
        "DELETE FROM map_feature_versions",
    ):
        with pytest.raises(sqlite3.IntegrityError), RackDb(shop.path).write() as conn:
            conn.execute(statement)


def test_what_two_features_match_is_in_both_and_what_none_matches_stays_in_sight(shop):
    fill(shop)
    shop.commit([new(1, "Folds", "folds/**"), new(2, "Hulls", "folds/hull/**"), new(3, "Later")])
    reply = shop.list()
    assert [(each["name"], each["holds"]) for each in reply["features"]] == [
        ("Folds", {"paths": 3, "records": 2}),
        ("Hulls", {"paths": 2, "records": 1}),
        ("Later", {"paths": 0, "records": 0}),
    ]
    assert reply["unassigned"] == {"paths": 3, "records": 2}, "the shop, and the idea that names no path"
    assert reply["paths"] == ["README.md", "shop/prices.toml", "shop/till.py"]


def test_the_paths_that_are_unassigned_come_in_pages_of_one_revision(shop):
    shop.says(shop.boats, "Many", *(f"d/{n}.md" for n in range(7)))
    first = shop.list(limit=3)
    shop.says(shop.boats, "Later", "d/0a.md")
    found, page = first["paths"], first
    while page["next_after"] is not None:
        page = shop.list(limit=3, rev=first["rev"], after=page["next_after"])
        found += page["paths"]
    assert found == [f"d/{n}.md" for n in range(7)]
    assert shop.list()["unassigned"]["paths"] == 8


def test_a_file_that_was_renamed_is_where_either_name_is(shop):
    moved = shop.says(shop.boats, "Moved", "old/hull.md", "folds/hull.md")  # a merge names both (merge_scope.py)
    before = shop.says(shop.boats, "Before", "old/hull.md")
    shop.commit([new(1, "Folds", "folds/**")])
    assert homes(shop) == {moved: ["Folds"], before: []}
    assert shop.list()["paths"] == ["old/hull.md"]
    (folds,) = sent(shop.list())
    shop.commit([{**folds, "globs": ["folds/**", "old/hull.md"]}])
    assert homes(shop) == {moved: ["Folds"], before: ["Folds"]}


def test_a_directory_that_a_merge_was_folded_into_is_not_given_to_what_is_deeper(shop):
    wide = shop.says(shop.boats, "Wide", "ui/src")
    shop.commit([new(1, "Map", "ui/src/map/**"), new(2, "Page", "ui/**")])
    assert homes(shop) == {wide: ["Page"]}


def test_an_override_takes_the_place_of_the_globs_for_a_path_and_for_a_record(shop):
    fill(shop)
    wax = next(each for each in homes(shop) if each.startswith("idea-"))
    hull = next(reversed(homes(shop)))
    shop.commit(
        [new(1, "Folds", "folds/**"), new(2, "Research")],
        [on(["new-2", "new-1"], record=wax), on(["new-2"], path="folds/sail.md"), on([], record=hull)],
    )
    assert homes(shop)[wax] == ["Folds", "Research"], "in the order of the list"
    assert homes(shop)[hull] == [], "nowhere, on purpose"
    held, _latest = rules_of(shop.kept, shop.boats)
    research = held.features[1]["id"]
    assert features_for_path(held, "folds/sail.md") == (research,)
    assert features_for_path(held, "folds/hull/wide.md") == (held.features[0]["id"],), "of the record, not of its paths"
    reply = shop.list()
    assert shop.commit(sent(reply), reply["overrides"])["replayed"], "what is listed can be sent back as it is"


def test_a_quote_that_is_purged_takes_its_paths_with_it_and_leaves_the_record(shop):
    shop.commit([new(1, "Folds", "folds/**")])
    draft = idea(
        actor={"kind": "session", "lineage": "01234567-89ab-4cde-8f01-23456789abcd", "name": "boats-1"}, state="proposed"
    )
    draft["scope"] = {"paths": ["folds/wax.md"], "revision": None, "conditions": None}
    kept = shop.kept.append_event(shop.boats, MapEvent("idea", draft, draft["actor"], press="press-draft", asked="it"))
    assert homes(shop) == {kept.item["id"]: ["Folds"]}
    shop.kept.purge_quotes(shop.boats)
    assert homes(shop) == {kept.item["id"]: []}
    assert shop.list()["unassigned"] == {"paths": 0, "records": 1}


def test_a_link_is_no_record_and_a_file_that_could_not_be_read_is_no_path(shop):
    first = shop.says(shop.boats, "One", "a/1")
    second = shop.says(shop.boats, "Two", "a/2")
    shop.kept.append_event(shop.boats, read("edge", edge("contradicts", first, second)))
    gone = {"state": "missing", "reason": "removed"}
    lost = source(shop.boats, {"kind": "file", "path": "lost.md"}, title="Lost", coverage=gone)
    shop.kept.append_event(shop.boats, read("source", lost))
    seen = observed(shop.kept.read_as_of(shop.boats))
    assert [each.id for each in seen.records] == [second, first]
    assert seen.paths == ("a/1", "a/2")


# ── A tree ────────────────────────────────────────────────────────────────────────────────────────────────────────


def parents(reply):
    """The parent of each feature, by their names."""
    names = {each["id"]: each["name"] for each in [*reply["features"], *reply.get("removed", ())]}
    return {each["name"]: names[each["parent"]] if each["parent"] else None for each in reply["features"]}


def boatyard(shop):
    """Yard > Boats > Hulls > Keels, and Shop beside them."""
    wanted = [new(1, "Yard"), new(2, "Boats", parent="new-1"), new(3, "Hulls", "folds/**", parent="new-2")]
    return sent(shop.commit([*wanted, new(4, "Keels", "keels/**", parent="new-3"), new(5, "Shop", "shop/**")]))


def test_a_feature_that_goes_under_another_keeps_its_id_its_place_and_what_it_has(shop):
    fill(shop)
    shop.commit([new(1, "Folds", "folds/**"), new(2, "Shop", "shop/**")])
    flat, before = shop.list(), homes(shop)
    folds, till = sent(flat)
    asked = [under(folds, "new-1"), till, new(1, "Yard")]
    previewed = shop.preview(asked)
    assert parents(previewed) == {"Folds": "Yard", "Shop": None, "Yard": None}
    assert [each["before"]["parent"] for each in previewed["features"][:2]] == [None, None]
    assert (previewed["moved"], previewed["renamed"]) == (0, 0), "a parent says nothing of where a record belongs"
    shop.commit(asked)
    tree = shop.list()
    assert parents(tree) == parents(previewed)
    assert [(each["id"], each["slot"], each["holds"]) for each in tree["features"][:2]] == [
        (each["id"], each["slot"], each["holds"]) for each in flat["features"]
    ]
    assert tree["features"][2]["holds"] == {"paths": 0, "records": 0}, "a parent does not take what its children have"
    assert homes(shop) == before
    shop.commit(sent(shop.list(version=1)))
    assert shop.list()["features"] == flat["features"], "the older list, sent again, is flat as it was"
    shop.commit(sent(shop.list(version=2)))
    assert shop.list()["features"] == tree["features"], "and so is the tree brought back"


def test_the_children_of_a_parent_that_leaves_go_up_to_what_stays_and_the_preview_says_so_first(shop):
    yard, boats, hulls, keels, till = boatyard(shop)
    for wanted, expected in (
        ([yard, boats, keels, till], {"Yard": None, "Boats": "Yard", "Keels": "Boats", "Shop": None}),
        ([keels, yard, till], {"Keels": "Yard", "Yard": None, "Shop": None}),
        ([hulls, keels, till], {"Hulls": None, "Keels": "Hulls", "Shop": None}),
        ([keels], {"Keels": None}),
        ([yard, boats, under(keels, till["id"]), till], {"Yard": None, "Boats": "Yard", "Keels": "Shop", "Shop": None}),
        ([yard, boats, under(keels, None), till], {"Yard": None, "Boats": "Yard", "Keels": None, "Shop": None}),
    ):
        reply = shop.preview(wanted)
        assert parents(reply) == expected
        gone = {each["id"] for each in reply["removed"]}
        children = {each["name"]: each for each in reply["features"] if each["before"]["parent"] in gone}
        assert children.keys() == {"Hulls"} if hulls in wanted else {"Keels"}
        shop.commit(wanted)
        assert parents(shop.list()) == expected, "what the preview said"
        shop.commit([yard, boats, hulls, keels, till])


def test_a_parent_that_cannot_be_is_refused_in_its_own_words_and_nothing_is_kept(shop):
    yard, boats, hulls, keels, till = boatyard(shop)
    shop.commit([yard, boats, hulls, keels])
    before = shop.table("map_features"), shop.table("map_feature_versions")
    said = {}
    for why, wanted in {
        "itself": [under(yard, yard["id"]), boats],
        "a new one that is not there": [under(yard, "new-7")],
        "one that left before": [under(yard, till["id"])],
        "one that leaves, and was not the parent": [yard, under(keels, boats["id"])],
        "one that was never there": [under(yard, "feature-" + "f" * 12)],
        "one below it": [under(yard, keels["id"]), boats, hulls, keels],
        "one that comes below it as a parent leaves": [under(boats, keels["id"]), keels],
    }.items():
        for refused in (shop.commit(wanted, status=400), shop.ask(asking(shop, wanted), status=400)):
            assert refused["code"] == "invalid"
            at, rule = refused["error"].split(" ", 1)
            assert at == ("request.features.1.parent" if "was not" in why else "request.features.0.parent"), why
            said[why] = rule
    assert len(set(said.values())) == 3, "itself, not in the list, and a loop"
    assert (shop.table("map_features"), shop.table("map_feature_versions")) == before


def asking(shop, wanted):
    latest = shop.list()["latest"]
    return {"op": "preview_features", "project": shop.boats, "if_version": latest, "features": wanted, "overrides": []}


def test_a_list_from_before_the_parent_left_is_stale_and_not_wrong(shop):
    yard, boats, hulls, keels, till = boatyard(shop)
    first = shop.commit([yard, boats, keels, till], press="press-gone")
    assert shop.commit([yard, boats, keels, till], version=1, press="press-gone") == {**first, "replayed": True}
    assert shop.commit([yard, boats, keels, till], version=1, status=409)["code"] == "stale_rev"
    assert shop.commit(sent(first))["replayed"], "what it became is what there is"


def test_a_chain_as_long_as_a_list_may_be_is_kept_and_goes_up_all_the_way(shop):
    chain = sent(shop.commit(chain_of(MAP_FEATURES_MAX)))
    assert [each["parent"] for each in chain] == [None, *(each["id"] for each in chain[:-1])]
    assert parents(shop.preview([chain[0], chain[-1]])) == {"Fold 1": None, "Fold 100": "Fold 1"}
    loop = shop.commit([under(chain[0], chain[-1]["id"]), *chain[1:]], status=400)
    assert loop["error"].startswith("request.features.0.parent ")
    assert shop.commit([under(each, None) for each in chain])["version"] == 2


def test_a_page_that_does_not_know_of_parents_never_flattens_a_tree_in_silence(shop):
    yard, boats, hulls, keels, till = tree = boatyard(shop)
    shop.commit([under(each, None) for each in tree])
    assert shop.commit(unsaid(tree))["replayed"], "without a parent anywhere it is the list that there is"
    shop.commit([{**each, "name": f"{each['name']}s"} for each in unsaid(tree)])
    assert set(parents(shop.list()).values()) == {None}, "and may change it, as it always could"
    shop.commit(tree)
    before = shop.table("map_features"), shop.table("map_feature_versions")
    for wanted in (unsaid(tree), unsaid([till]), unsaid([*tree, new(1, "More")])):
        for refused in (shop.commit(wanted, status=422), shop.ask(asking(shop, wanted), status=422)):
            assert (refused["code"], refused["error"]) == ("bad_transition", features.NO_PARENTS)
    for wanted in ([yard, *unsaid([boats])], [*unsaid([yard]), boats]):
        refused = shop.commit(wanted, status=400)["error"]
        assert refused.startswith(f"request.features.{int('parent' in wanted[0])}.parent "), "all of them, or none"
    assert (shop.table("map_features"), shop.table("map_feature_versions")) == before
    assert shop.commit(unsaid(tree), version=1, status=409)["code"] == "stale_rev", "an old list is late first"
    shop.commit([])
    assert shop.list()["features"] == [], "an empty list leaves no feature that could lose its parent"


def test_a_list_from_before_there_were_parents_is_read_with_null_and_undoes_a_tree(shop):
    shop.commit(unsaid([new(1, "Folds", "folds/**"), new(2, "Shop")]), [on([], path="tmp/x")])
    folds, till = (each["id"] for each in shop.list()["features"])
    (row,) = shop.table("map_feature_versions")
    assert json.loads(row[-1]) == {
        "features": [{"id": folds, "name": "Folds", "globs": ["folds/**"]}, {"id": till, "name": "Shop", "globs": []}],
        "overrides": [{"path": "tmp/x", "record": None, "features": []}],
    }, "the file holds a flat list as it did before there were any"
    flat = shop.list()
    assert [each["parent"] for each in flat["features"]] == [None, None]
    shop.commit([under(sent(flat)[0], till), sent(flat)[1]], flat["overrides"])
    older = shop.list(version=1)
    shop.commit(sent(older), older["overrides"])
    assert shop.list()["features"] == flat["features"]


# ── Versions ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_an_older_version_gives_what_it_gave_also_once_the_index_is_made_again(shop):
    fill(shop)
    (folds,) = sent(shop.commit([new(1, "Folds", "folds/**")]))
    rev, then = shop.list()["rev"], shop.list()
    shop.commit([{**folds, "name": "Hulls", "globs": ["folds/hull/**"]}, new(1, "Sails", "folds/sail.md")])
    now = shop.list()
    shop.says(shop.boats, "Later", "folds/late.md")
    shop.kept.rebuild_index(shop.boats)
    fresh = Shop.__new__(Shop)
    fresh.__dict__ = {**shop.__dict__, "kept": shop.store()}  # a bridge that starts again
    fresh.ask_of = routes.MapRoutes(MapRack(fresh.kept, None, None, lambda: True), log=shop.logged.append)
    old = fresh.list(version=1, rev=rev)
    assert old == {**then, "latest": 2, "draft": []}
    assert fresh.list(version=2, rev=rev) == {**now, "draft": now["draft"]}
    assert shop.ask({"op": "features", "project": shop.boats, "version": 3}, status=409)["code"] == "ahead"


def test_a_list_is_accepted_at_the_version_that_it_was_made_from_and_a_press_counts_once(shop):
    first = shop.commit([new(1, "Folds", "folds/**")], press="press-aaaa")
    assert shop.commit([new(1, "Folds", "folds/**")], version=0, press="press-aaaa") == {**first, "replayed": True}
    assert shop.commit([new(1, "Other")], version=1, press="press-aaaa", status=409)["code"] == "press_conflict"
    stale = shop.commit([new(1, "Other")], version=0, status=409)
    assert (stale["code"], stale["current"]) == ("stale_rev", {"kind": "features", "version": 1})
    asked = {"op": "preview_features", "project": shop.boats, "if_version": 0, "features": [], "overrides": []}
    assert shop.ask(asked, status=409)["current"] == stale["current"], "a preview of an old list is refused the same"
    assert shop.commit(sent(first))["replayed"], "what there is already makes no version"
    assert len(shop.table("map_feature_versions")) == len(shop.table("map_features")) == 1


def test_all_of_a_list_is_kept_or_nothing(shop, monkeypatch):
    shop.commit([new(1, "Folds")])
    before = shop.table("map_features"), shop.table("map_feature_versions")
    reply = shop.commit([new(1, "New"), under({"id": "feature-" + "f" * 12, "name": "Never", "globs": []}, None)], status=422)
    assert reply["code"] == "unknown_ref"
    assert shop.commit([new(1, "New")], [on(["new-1"], record="result-" + "f" * 12)], status=422)["code"] == "unknown_ref"
    monkeypatch.setattr(features, "MAP_FEATURE_VERSIONS_MAX", 1)
    assert shop.commit([new(1, "New")], status=507)["code"] == "full"
    assert (shop.table("map_features"), shop.table("map_feature_versions")) == before


def test_an_id_is_never_made_twice(shop):
    first = shop.commit([new(1, "Folds")])["features"][0]
    made = iter([first["id"], "feature-" + "e" * 12])
    shop.kept.new_id = lambda _kind: next(made)
    shop.commit([new(1, "Shop")])
    assert slots_of(shop.kept, shop.boats) == {first["id"]: 1, "feature-" + "e" * 12: 2}


def test_a_project_that_is_off_takes_no_list(shop):
    shop.kept.change_project(shop.boats, if_rev=1, enabled=False)
    asked = FeatureRules(features=(new(1, "Folds"),))
    assert refusal(commit_rules, shop.kept, shop.boats, asked, if_version=0, press="press-0001", asked={}).code == "off"
    assert shop.table("map_features") == []


# ── A preview ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_preview_names_each_record_that_a_split_and_a_rename_touch_and_keeps_nothing(shop):
    fill(shop)
    folds, till = sent(shop.commit([new(1, "Folds", "folds/**"), new(2, "Shop", "shop/**")]))
    kept = shop.path.read_bytes(), shop.table("map_feature_versions"), shop.table("map_events")
    reply = shop.preview([{**till, "name": "Till"}, {**folds, "globs": ["folds/hull/**"]}, new(1, "Sails", "folds/sail.md")])
    assert [(each["title"], each["change"], each["before"], each["after"]) for each in reply["affected"]] == [
        ("The till adds up", "renamed", [till["id"]], [till["id"]]),
        ("The sail folds", "moved", [folds["id"]], ["new-1"]),
    ]
    assert (reply["moved"], reply["renamed"], reply["removed"]) == (1, 1, [])
    assert [(each["slot"], each["before"] and each["before"]["name"]) for each in reply["features"]] == [
        (2, "Shop"),
        (1, "Folds"),
        (None, None),
    ]
    gone = shop.preview([till])
    assert [(each["id"], each["holds"]["records"]) for each in gone["removed"]] == [(folds["id"], 2)]
    assert (gone["unassigned"]["before"]["records"], gone["unassigned"]["after"]["records"]) == (1, 3)
    assert shop.preview([till, folds])["affected"] == [], "another order changes nothing of a record"
    assert (shop.table("map_feature_versions"), shop.table("map_events")) == kept[1:]


def test_what_a_preview_says_is_what_the_commit_does(shop):
    fill(shop)
    folds, till = sent(shop.commit([new(1, "Folds", "folds/**"), new(2, "Shop", "shop/**")]))
    wanted = [{**folds, "globs": ["folds/hull/**"]}, new(1, "Sails", "folds/sail.md", "README.md"), till]
    previewed = shop.preview(wanted)
    shop.commit(wanted)
    now = shop.list()
    assert [each["holds"] for each in now["features"]] == [each["holds"] for each in previewed["features"]]
    assert now["unassigned"] == previewed["unassigned"]["after"]


def test_a_preview_has_pages_of_one_revision(shop):
    made = [shop.says(shop.boats, f"Fold {n}", "folds/a.md") for n in range(5)]
    first = shop.preview([new(1, "Folds", "folds/**")], limit=2)
    shop.says(shop.boats, "Later", "folds/b.md")
    found, page = first["affected"], first
    while page["next_before"] is not None:
        page = shop.preview([new(1, "Folds", "folds/**")], limit=2, rev=first["rev"], before=page["next_before"])
        found += page["affected"]
    assert [each["record"] for each in found] == made[::-1]
    assert page["moved"] == 5


# ── Two projects ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_two_projects_laid_out_alike_never_change_each_other(shop):
    kites = shop.enroll("kites", "Kite shop")
    for project in (shop.boats, kites):
        shop.says(project, "The same", "folds/a.md", "shop/till.py")
        shop.commit([new(1, "Folds", "folds/**"), new(2, "Shop", "shop/**")], project=project)
    other = shop.list(kites)
    boats, _till = mine = sent(shop.list())
    assert not {each["id"] for each in mine} & {each["id"] for each in other["features"]}
    assert [each["slot"] for each in other["features"]] == [1, 2], "each counts its own places"
    shop.commit([{**boats, "name": "Hulls", "globs": ["none/**"]}])
    shop.says(shop.boats, "More", "folds/b.md")
    assert shop.list(kites) == other
    theirs = sent(other)
    assert shop.commit(theirs, status=422)["code"] == "unknown_ref", "an id of another project is one that never was"
    record = next(iter(homes(shop, kites)))
    assert shop.commit([boats], [on([boats["id"]], record=record)], status=422)["code"] == "unknown_ref"
    # The same press in another project is another press.
    assert not shop.commit([*theirs, new(1, "Third")], project=kites, press="press-0001x")["replayed"]
    assert not shop.commit([boats, new(1, "Third")], press="press-0001x")["replayed"]


# ── A draft ───────────────────────────────────────────────────────────────────────────────────────────────────────


def drafted(paths, *wanted, overrides=()):
    return {each["name"]: each["globs"] for each in draft_features(rules(*wanted, overrides=overrides), paths)}


def test_a_draft_follows_the_directories_and_opens_the_wide_ones():
    paths = [*(f"ui/src/map/{n}.vue" for n in range(9)), *(f"ui/src/rack/{n}.vue" for n in range(8)), "ui/package.json"]
    assert drafted([*paths, "docs/a.md", "README.md", "LICENSE"]) == {
        "Files at the top": ["LICENSE", "README.md"],
        "docs": ["docs/**"],
        "Files in ui": ["ui/package.json"],
        "ui/src/map": ["ui/src/map/**"],
        "ui/src/rack": ["ui/src/rack/**"],
    }
    assert drafted(["src/app/a.py", "src/app/b.py"]) == {"src": ["src/**"]}, "what would only be longer is not opened"
    assert drafted([]) == {}


def test_a_draft_is_the_same_every_time_bounded_and_explains_what_it_can():
    draw = random.Random(3)
    for _ in range(40):
        paths = sorted({"/".join(draw.choices("abcdefg", k=draw.randint(1, 5))) for _ in range(draw.randint(1, 200))})
        found = draft_features(FeatureRules(), paths)
        draw.shuffle(paths)
        assert draft_features(FeatureRules(), paths) == found
        assert len(found) <= MAP_DRAFT_MAX
        assert [each["id"] for each in found] == [f"new-{n + 1}" for n in range(len(found))]
        feature_routes._proposed("draft", found, only_new=True)
        held = rules(*found)
        assert all(any(each["id"] in features_for_path(held, path) for path in paths) for each in found)


def test_a_draft_leaves_alone_what_has_a_home_and_what_the_operator_put_nowhere():
    paths = ["ui/map/a.vue", "ui/map/b.vue", "ui/rack/a.vue", "ui/rack/b.vue", "tmp/x"]
    found = drafted(paths, new(1, "ui/rack", "ui/map/**"), overrides=[on([], path="tmp/x")])
    assert found == {"ui/rack (2)": ["ui/rack/**"]}, "not all of ui, and not a name that is taken"


def test_a_draft_can_name_files_with_signs_of_a_glob_in_them():
    odd = ["pages/[id].vue", "pages/what?.md", "pages/{a,b}.ts", "pages/sub/x", "*.md"]
    held = rules(*draft_features(FeatureRules(), odd))
    for path in odd:
        assert features_for_path(held, path), path
    assert not features_for_path(held, "notes.md"), "a star in a name is a star"


def test_more_files_than_a_feature_can_name_stay_in_sight():
    top = [f"{n}.md" for n in range(30)]
    assert drafted([*top, "docs/a"]) == {"docs": ["docs/**"]}


def test_a_draft_of_the_bridge_can_be_accepted_as_it_is(shop):
    fill(shop)
    first = shop.list()
    assert first["draft"] and first["features"] == [] and first["unassigned"]["records"] == 4
    assert shop.list() == first, "a draft is kept nowhere"
    shop.commit(first["draft"])
    now = shop.list()
    assert (now["unassigned"], now["draft"]) == ({"paths": 0, "records": 1}, [])


# ── Who may ─────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


def over_http(rack, asked, *, status=200, **more):
    session = more.pop("session", None)
    headers = more.pop("headers", {} if session else OPERATOR)
    response, text = rack.rack.call("POST", "/map", asked, pane=PANE_OF.get(session or ""), headers=headers)
    assert response.status == status, text
    assert response.getheader("Cache-Control") == "no-store"
    reply = json.loads(text)
    check_reply(asked["op"], status, copy.deepcopy(reply))
    return reply


def test_a_draft_of_an_agent_moves_nothing_whatever_it_sends(rack):
    boats, kites = rack.enroll()["id"], rack.enroll(KITES, "Kites")["id"]
    commit = {"op": "commit_features", "press": "press-0001", "project": boats, "if_version": 0}
    commit |= {"features": [new(1, "Folds", "folds/**")], "overrides": []}
    accepted = over_http(rack, commit)
    (folds,) = sent(accepted)
    of = {"op": "features", "project": boats}
    before = over_http(rack, of)
    wanted = {"if_version": 1, "features": [{**folds, "name": "Mine", "globs": ["**"]}], "overrides": []}
    tried = over_http(rack, {"op": "preview_features", "project": boats, **wanted}, session="rs-dev-a")
    assert tried["features"][0]["name"] == "Mine"
    mine = {"op": "commit_features", "press": "press-0002", "project": boats, **wanted}
    for headers in ({}, OPERATOR):  # the pane says that it is a session, whatever secret it found
        assert over_http(rack, mine, session="rs-dev-a", headers=headers, status=403)["code"] == "not_operator"
    assert over_http(rack, mine, headers={"Origin": OPERATOR["Origin"]}, status=403)["code"] == "not_operator"
    assert over_http(rack, of) == over_http(rack, of, session="rs-dev-a") == before
    assert over_http(rack, {**of, "project": kites}, session="rs-dev-a", status=422)["code"] == "unknown_project"


def test_the_features_are_no_event_of_the_project_and_touch_no_file(rack):
    boats = rack.enroll()["id"]
    folder = Path(rack.rows[0]["path"])
    files = sorted(folder.rglob("*"))
    commit = {"op": "commit_features", "press": "press-0001", "project": boats, "if_version": 0}
    over_http(rack, {**commit, "features": [new(1, "Folds", "folds/**")], "overrides": []})
    assert rack.events() == 0
    assert sorted(folder.rglob("*")) == files
