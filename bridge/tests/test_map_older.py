"""The texts that only an earlier version has (`project_map/older.py`), each one to be erased.

Whatever this read lists, a preview takes: `listed` asks for both, so no test here passes with an address that leads nowhere. The exchange
that the browser reads too is at the end. Who is told what is in `test_map_boundaries.py`, which asks this op like any other. Every name is invented."""

import calendar
import copy
import json
from pathlib import Path

import pytest
from test_map_boundaries import CALLERS, FORGED, MARKERS, replay, untaught  # noqa: F401
from test_map_goals import OPERATORS_PAGE, Shop, case, says
from test_map_store import edge, idea, pin, read, result, source

from tldrack.lead.runs import LeadRuns
from tldrack.project_map import older, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.coverage import KIND as READINGS
from tldrack.project_map.features import FeatureRules, commit_rules, rules_of
from tldrack.project_map.ops import MapRack
from tldrack.project_map.proposals import KIND as APPROVALS
from tldrack.project_map.routes import MapRoutes

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-older.json"
SOLD = "Marta Quill sold the harbour shed"


class Desk(Shop):
    """A shop whose every op can be asked, and whose clock goes on by a minute for each thing that is said."""

    def __init__(self, root):
        super().__init__(root)
        self.now = float(calendar.timegm((2027, 1, 2, 14, 5, 0)))
        self.heard = []
        self.asks = MapRoutes(MapRack(self.kept, LeadRuns(self.kept.db), self.plans, lambda: True), log=self.heard.append)

    def answers(self, asked, status=200, caller=OPERATORS_PAGE):
        answered, reply = self.asks.answer(asked, lambda: caller)
        assert answered == status, reply
        return json.loads(json.dumps(reply))

    def older(self, *refs, **more):
        return self.answers({"op": "older_texts", "project": more.pop("project", self.boats), "refs": list(refs)}, **more)

    def preview(self, row, **more):
        return self.answers(
            {"op": "preview_erase", "project": self.boats, **{name: row[name] for name in ("ref", "part", "rev", "field")}},
            **more,
        )

    def erase(self, row):
        named = {name: row[name] for name in ("ref", "part", "rev", "field")}
        press = {"press": f"press-erase-{next(self.pressed)}", "key": self.preview(row)["key"], "others": None}
        return self.answers({"op": "erase_text", "project": self.boats, **named, **press})

    def listed(self, *refs):
        """The part, the field and the text of each, newest first. A preview of each has that text."""
        rows = self.older(*refs)["texts"]
        for row in rows:
            seen = self.preview(row)
            assert seen["text"] == row["text"] and seen["things"][0]["own"]
            assert (row["rev"], row["at"]) in {(place["rev"], place["at"]) for place in seen["places"]}
        return [(row["part"], row["field"], row["text"]) for row in rows]

    def says(self, event):
        self.now += 60
        return self.kept.append_event(self.boats, event)

    def owns(self, kind, said):
        self.now += 60
        press = f"press-own-{next(self.pressed)}"
        return self.kept.change_own(self.boats, kind, lambda _held: said, press=press, asked=press)[0][-1].rev

    def thinks(self, number, **more):
        return self.says(pin(idea(**more), press=f"press-keep-{number}", asked=str(number))).item

    def edits(self, item, **changes):
        self.now += 60
        asked = {"op": "edit", "press": f"press-edit-{next(self.pressed)}", "project": self.boats}
        return self.answers({**asked, "idea": item["id"], "if_rev": item["rev"], "changes": changes})["idea"]


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path)


# ── What is older ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_words_that_were_edited_away_are_listed_until_they_are_erased(desk):
    item = desk.thinks(1, title="A pin", detail=SOLD)
    assert desk.listed(item["id"]) == [], "the newest version has them all"
    desk.edits(item, detail="Somebody")
    assert desk.listed(item["id"]) == [(None, "detail", SOLD)]
    (row,) = desk.older(item["id"])["texts"]
    assert row["rev"] == item["rev"]
    desk.erase(row)
    assert desk.listed(item["id"]) == []
    assert SOLD not in json.dumps(desk.events()) and "Somebody" in json.dumps(desk.events())


def test_each_text_is_there_once_and_the_newest_first(desk):
    item = desk.thinks(1, title="A pin", detail="One")
    for text in ("Two words", "One", "Three", "Two\n  words", "Four"):
        item = desk.edits(item, detail=text)
    rows = desk.older(item["id"])["texts"]
    assert [row["text"] for row in rows] == ["Two\n  words", "Three", "One"], "blanks do not make another text"
    assert [row["rev"] for row in rows] == sorted((row["rev"] for row in rows), reverse=True)
    desk.edits(item, detail="One", test="Three")
    assert desk.listed(item["id"]) == [(None, "detail", "Four"), (None, "detail", "Two\n  words")], "another field has it now"


def test_other_capitals_and_other_marks_at_the_ends_make_no_older_text(desk):
    item = desk.thinks(1, title="A pin", detail="“Ask Zoë Quill!”")
    for text in ("ask ZOE\u0308 quill", "Sell the shed.", "SELL the shed", "Sell, the shed", "**Sell the shed**"):
        item = desk.edits(item, detail=text)
    found = desk.listed(item["id"])
    assert found == [(None, "detail", "Sell, the shed"), (None, "detail", "ask ZOE\u0308 quill")], "a mark inside is another text"
    desk.erase(desk.older(item["id"])["texts"][1])
    assert desk.listed(item["id"]) == found[:1] and "quill" not in json.dumps(desk.events()).lower(), "one erase took both"


def test_marks_alone_are_a_text_and_a_marker_with_marks_is_none(desk):
    item = desk.thinks(1, title="A pin", detail="?!")
    for text in ("?", SOLD, f"“{SOLD}”.", "Somebody"):
        item = desk.edits(item, detail=text)
    marks = [(None, "detail", "?"), (None, "detail", "?!")]
    assert desk.listed(item["id"]) == [(None, "detail", f"“{SOLD}”."), *marks]
    desk.erase(desk.older(item["id"])["texts"][0])
    assert desk.listed(item["id"]) == marks


def test_a_thing_with_nothing_left_to_say_still_has_what_it_said(desk):
    item = desk.thinks(1, title="Would wax help?", detail=SOLD, reason="Nobody asked for it")
    item = desk.edits(item, title="Would tape help?", detail=None)
    now = {"ref": item["id"], "part": None, "rev": None}
    desk.erase({**now, "field": "title"})
    desk.erase({**now, "field": "reason"})
    assert desk.listed(item["id"]) == [(None, "title", "Would wax help?"), (None, "detail", SOLD)]


def test_what_the_bridge_read_again_had_other_words(desk):
    """A source, a result with its card, a decision and a link."""
    step = {"kind": "step", "run": "R0101-ab12", "step": "S1"}
    first = {"at": None, "reason": "Marta left"}
    ref = desk.says(read("source", source(desk.boats, step, title="Fold a hull", abandoned=first))).item["id"]
    desk.says(read("source", source(desk.boats, step, title="Fold it", abandoned={**first, "reason": "Nobody is there"})))
    assert desk.listed(ref) == [(None, "title", "Fold a hull"), (None, "reason", "Marta left")]

    made = desk.says(read("result", result("It folds", ref, outcome="Marta folded it"))).item
    desk.says(read("result", result("It folds", ref, outcome="Somebody did"), subject=made["id"], if_rev=made["rev"]))
    assert desk.listed(made["id"]) == [(None, "outcome", "Marta folded it")]

    ruled = desk.decides("Which paper?", None, answer="What Marta has", evidence=[ref])
    assert desk.listed(ruled) == []
    desk.decides("Which paper?", None, answer="Any", evidence=[ref])
    other = desk.says(read("result", result("It sinks", ref))).item
    link = desk.says(read("edge", edge("contradicts", other["id"], made["id"], reason="Marta says so"))).item
    desk.says(read("edge", edge("contradicts", other["id"], made["id"], reason="One of them is wet")))
    assert desk.listed(link["id"]) == [(None, "reason", "Marta says so")]
    assert {row["ref"] for row in desk.older(made["id"], link["id"], other["id"])["texts"]} == {made["id"], link["id"]}


def test_a_goal_has_each_case_and_exclusion_that_it_had(desk):
    goal = desk.create(
        says("Sell the shed", case(1, "Marta signs", "On a Monday"), case(2, "It is dry"), exclusions=[out("Her boat")])
    )
    (signs, dry), ref = goal["cases"], goal["id"]
    reading = {"ref": "result-" + "1" * 12, "verdict": "supports", "conditions": None, "words": {}, "seen": {}}
    desk.owns(READINGS, {**reading, "case": signs["id"], "reason": "She signed it"})
    desk.owns(READINGS, {**reading, "case": dry["id"], "reason": "It was dry"})
    desk.now += 60
    desk.revise(goal, title="Sell it", cases=[dry], exclusions=[out("The pier")], reason="Shorter")
    assert desk.listed(ref) == [
        (None, "reason", "She signed it"),
        (None, "title", "Sell the shed"),
        (signs["id"], "title", "Marta signs"),
        (signs["id"], "conditions", "On a Monday"),
        ("exclusion-0", "title", "Her boat"),
    ]
    assert desk.older(ref)["texts"][0]["ref"] == signs["id"], "nothing else leads to a case that no goal has"


def out(title):
    return {"title": title, "feature": None, "case": None}


def test_the_last_reading_of_each_record_is_what_a_case_says_now(desk):
    goal = desk.create(says())
    (held,) = goal["cases"]
    one, two = ({"case": held["id"], "ref": f"result-{number:012x}", "verdict": "supports"} for number in (1, 2))
    rest = {"conditions": None, "words": {}, "seen": {}}
    desk.owns(READINGS, {**one, **rest, "reason": "Marta saw it"})
    desk.owns(READINGS, {**two, **rest, "reason": "It stands"})
    assert desk.listed(held["id"]) == []
    desk.owns(READINGS, {**one, **rest, "reason": "Somebody saw it"})
    assert desk.listed(held["id"]) == [(None, "reason", "Marta saw it")]
    assert desk.listed(goal["id"]) == [], "a case that the goal has is opened on its own"


def test_a_feature_has_the_names_that_it_had(desk):
    ref = desk.feature("The shed of Marta")

    def accepts(features):
        desk.now += 60
        now = rules_of(desk.kept, desk.boats)[1]
        press = f"press-rules-{now}"
        commit_rules(desk.kept, desk.boats, FeatureRules(features=features), if_version=now, press=press, asked=press)

    assert desk.listed(ref) == []
    named = {"id": ref, "globs": [], "parent": None}
    accepts(({**named, "name": "Sheds"},))
    assert desk.listed(ref) == [(None, "name", "The shed of Marta")]
    assert desk.older(ref)["texts"][0]["rev"] == 1, "a version of the features"
    accepts(())
    assert desk.listed(ref) == [(None, "name", "Sheds"), (None, "name", "The shed of Marta")]


def test_an_approval_that_was_replaced_or_taken_back_still_has_its_words(desk):
    ref = "proposal-" + "1" * 12

    def approves(version, text, act="approve"):
        words = {
            "question": "Would glue hold?",
            "text": text,
            "check": "Glue one",
            "stop": None,
            "outcomes": [{"text": f"{text}: yes"}],
        }
        said = {"proposal": ref, "version": version, "act": act, "cites": [], "says": words if act == "approve" else None}
        desk.owns(APPROVALS, said)

    approves(1, "Ask Marta")
    assert desk.listed(ref) == []
    approves(2, "Ask the shop")
    assert desk.listed(ref) == [(None, "text", "Ask Marta"), ("outcome-0", "text", "Ask Marta: yes")]
    approves(3, None, "decline")
    assert {text for _part, _field, text in desk.listed(ref)} >= {"Ask the shop", "Ask Marta", "Would glue hold?"}


def test_a_quote_whose_report_is_gone_is_not_shown_here_either(replay):  # noqa: F811
    draft = replay.names["$draft"]
    (item,) = replay.map.store.read_as_of(replay.project).items([draft]).values()
    replay.map_op("edit", press="press-edit", idea=draft, if_rev=item["rev"], changes={"detail": "Somebody"})
    (row,) = [each for each in replay.map_op("older_texts", refs=[draft])["texts"] if each["text"] == MARKERS["draft"]]
    replay.saved.unlink()
    texts = replay.map_op("older_texts", refs=[draft])["texts"]
    named = {name: row[name] for name in ("ref", "part", "rev", "field")}
    hidden = json.loads(replay.says({"op": "preview_erase", "project": "$project", **named}, CALLERS["operator"])[1])
    assert (hidden.get("text") is None) == (row["text"] not in [each["text"] for each in texts]), "both show it, or neither"


# ── How much, and to whom ─────────────────────────────────────────────────────────────────────────────────────────


def test_it_says_how_many_it_left_out(desk, monkeypatch):
    monkeypatch.setattr(older, "MAP_OLDER_TEXTS_MAX", 2)
    item = desk.thinks(1, title="A pin", detail="Text 0")
    for number in range(1, 5):
        item = desk.edits(item, detail=f"Text {number}")
    reply = desk.older(item["id"])
    assert ([row["text"] for row in reply["texts"]], reply["more"]) == (["Text 3", "Text 2"], 2)
    desk.erase(reply["texts"][0])
    reply = desk.older(item["id"])
    assert ([row["text"] for row in reply["texts"]], reply["more"]) == (["Text 2", "Text 1"], 1)


def test_only_the_operator_is_told_and_no_refusal_has_a_word(desk, capsys):
    item = desk.thinks(1, title="A pin", detail=SOLD)
    desk.edits(item, detail="Somebody")
    session = Caller(not_operator="this needs the operator", pane=True, session="boats-1", lineage="a", directory="/srv/boats")
    forged = Caller(not_operator=None, page=True, pane=True, session="boats-1", lineage="a", directory="/srv/boats")
    said = [desk.older(item["id"], status=403, caller=caller) for caller in (session, forged)]
    assert {each["code"] for each in said} == {"not_operator"}
    assert desk.older(item["id"], project=desk.kites)["texts"] == [], "another project has no such thing"
    desk.answers({"op": "configure", "project": desk.boats, "if_rev": 1, "label": "Paper boats", "enabled": False})
    said.append(desk.older(item["id"], status=503))
    heard = capsys.readouterr()
    assert not any(word in json.dumps([said, desk.heard]) + heard.out + heard.err for word in ("Marta", "Somebody"))


def test_no_session_reads_it_over_http_with_the_secret_or_without(replay):  # noqa: F811
    asked = {"op": "older_texts", "project": "$project", "refs": ["$parked"]}
    assert replay.says(asked, CALLERS["operator"])[0] == 200
    callers = [caller for name, caller in CALLERS.items() if name != "operator"] + [FORGED]
    assert {replay.says(asked, caller)[0] for caller in callers} == {403}


# ── The exchange ──────────────────────────────────────────────────────────────────────────────────────────────────


def fixture():
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def exchange_of(root):
    """Every step of the fixture, as a store answers it now."""
    desk, steps = Desk(root), []

    def step(note, *refs, status=200, caller=OPERATORS_PAGE):
        asked = {"op": "older_texts", "project": desk.boats, "refs": list(refs)}
        steps.append({"note": note, "request": asked, "status": status, "reply": desk.answers(asked, status, caller)})

    pinned = desk.thinks(1, title="Who has the shed?", detail=SOLD)
    desk.edits(pinned, detail="Somebody")
    goal = desk.create(says("Sell the shed of Marta", case(1, "She signs"), case(2, "It is dry")))
    desk.now += 60
    desk.revise(goal, title="Sell the shed", cases=goal["cases"][1:])
    step("A pin that was edited and a goal that lost a case", pinned["id"], goal["id"])
    desk.erase({**steps[0]["reply"]["texts"][-1]})
    step("Nothing older is left", pinned["id"])
    session = Caller(not_operator="this needs the operator", pane=True, session="boats-1", lineage="a", directory="/srv/boats")
    step("A session asks", pinned["id"], status=403, caller=session)
    return steps


def test_the_exchange_is_what_a_store_answers(tmp_path):
    assert exchange_of(tmp_path) == fixture()["exchange"]


@pytest.mark.parametrize("case", fixture()["refused"] if FIXTURE_PATH.exists() else [], ids=lambda case: case["why"])
def test_refuses_where_the_browser_does(case):
    root = {"it": copy.deepcopy(fixture()["exchange"][0][case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    parent[last] = case["value"]
    with pytest.raises(wire.MapInvalid) as refused:
        (older.check_request if case["of"] == "request" else older.check_reply)(root["it"])
    assert str(refused.value).split(" ")[0] == case["refused_at"]
