"""One text of the map, erased in every version (`project_map/erase.py`, `erased.py`, `erase_routes.py` and `MapStore.erase_text`).

The rack is the one of `test_map_boundaries.py`, where each private text has a word that is in no other. Each kind of text is erased over HTTP.
Then every op is asked by every caller, now and at each earlier moment, and the bytes of the file are looked through. The exchange that the
browser reads too is at the end. Every name is invented."""

import calendar
import copy
import dataclasses
import json
import random
import re
import resource
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from test_map_boundaries import BLANK, CALLERS, FORGED, MARKERS, REPLAY, WORKER, Replay, markers_in, replay, untaught  # noqa: F401
from test_map_followup import approved as noted  # noqa: F401
from test_map_followup import board, drafted  # noqa: F401
from test_map_goals import OPERATORS_PAGE, Shop, sent
from test_map_next_goal import _no_runs, desk as _desk  # noqa: F401
from test_map_proposals import OURS, bench, desk, rack  # noqa: F401
from test_map_questions import COLD
from test_map_recovery import THE_OPERATOR, Stopped, at_once, restarted, restored, saved, stops_at
from test_map_revisit import world as shop  # noqa: F401
from test_map_store import idea, pin, read, source
from test_memory_routes import LINEAGES, PANE_OF

from tldrack import rack_db
from tldrack.features import PROJECT_MAP
from tldrack.lead.runs import LeadRuns
from tldrack.project_map import erase, erase_routes, erased, hints, recall, store, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.coverage import KIND as READINGS
from tldrack.project_map.erased import Cover, erasure_of
from tldrack.project_map.ops import MapCall, MapRack
from tldrack.project_map.routes import MapRoutes
from tldrack.rack_db import BUSY_TIMEOUT

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-erase.json"
#: Each kind of text that somebody writes: whose it is, the part and the field. The name is its word in the replay, or a text of `words_of`.
KINDS = {
    "draft_title": ("$draft", None, "title"),
    "draft": ("$draft", None, "detail"),
    "second_hand": ("$second_hand", None, "detail"),
    "pin": ("$pin", None, "detail"),
    "parked": ("$parked", None, "reason"),
    "answer": ("$decision", None, "answer"),
    "goal": ("$goal", None, "title"),
    "reading": ("$case", None, "reason"),
    "approved": ("$proposal", None, "text"),
    "card": ("$card", None, "how"),
    "second_card": ("$second_card", None, "outcome"),
    "run": ("$run", None, "title"),
    "step": ("$result", None, "title"),
    "asked": ("$decision", None, "title"),
    "case": ("$goal", "$case", "title"),
    "test": ("$question", None, "test"),
    "next": ("$card", None, "decision"),
    "feature": ("$feature", None, "name"),
}
#: The words of those that are no input of the replay.
WORDS = MARKERS | {
    "run": "Fold the boats",
    "step": "Fold a hull",
    "asked": "Which paper now?",
    "case": "A boat stays dry",
    "test": "Glue one of two",
    "next": "What to fold next",
    "feature": "Hulls and their wax",
}
#: Each of them as it is written. The long ones have the same word in each part of them, and begin with it.
TEXTS = dict(WORDS)
#: How long a long one is: all that its field takes, or more where the source has more room than the map.
LENGTHS = dict.fromkeys(KINDS, 2000) | dict.fromkeys(("draft_title", "goal", "case", "feature", "reading"), 200)
LENGTHS |= {"run": 700, "step": 700, "asked": 700, "answer": 5000, "approved": 1500}
#: What the rack keeps in tables of its own as well, in the same file.
KEPT_BY_THE_RACK = {"answer", "run", "step", "asked"}
#: The ways that `recall` can be asked. One that a later version has is a line more.
RECALLS = ({},)


def long_text(name):
    """A word that is in no other text, as often as there is room, and behind the first ones of a run, a step and a decision a secret."""
    parts = [f"{WORDS[name]}{number}" for number in range(LENGTHS[name])]
    if name in ("run", "step", "asked"):
        parts[2:2] = ["gh" + "p_" + "a1B2" * 9, "keel"]  # and a word of a path, which `near` finds it by
    return " ".join(parts)[: LENGTHS[name]].rstrip()


class Long(Replay):
    """The same two projects with a long form of each text. What the rack's own stores have is longer than the map has room for."""

    def begin(self):
        """A second step of the same name is being worked on, which `near` tells straight from the rack's row."""
        self.step("S9", "Fold on", session=WORKER, lineage=LINEAGES[WORKER])
        with self.runs.db.write() as conn:
            conn.execute("UPDATE lead_runs SET title = ? WHERE id = ?", (TEXTS["run"], self.run_id))
            conn.execute("UPDATE lead_steps SET title = ? WHERE run_id = ?", (TEXTS["step"], self.run_id))
            conn.execute("UPDATE decisions SET title = ? WHERE run_id = ?", (TEXTS["asked"], self.run_id))
        project = super().begin()
        self.goal["cases"][0]["title"] = TEXTS["case"]
        return project

    def keep(self, *args, **more):
        return super().keep(*args, **(more | ({"test": TEXTS["test"]} if "test" in more else {})))

    def write(self, *args, **more):
        if "card" in more:
            more["card"]["next"]["decision"] = TEXTS["next"]
        return super().write(*args, **more)


@pytest.fixture(params=["short", "long"])
def either(request, tmp_path, monkeypatch):
    """The replay with the texts that it has, and with long ones."""
    if request.param == "short":
        yield request.getfixturevalue("replay")
        return
    for name in KINDS:
        monkeypatch.setitem(WORDS, name, f"zq{name.replace('_', '')}x")
        monkeypatch.setitem(TEXTS, name, long_text(name))
        if name in MARKERS:
            monkeypatch.setitem(MARKERS, name, TEXTS[name])
    by_a_word = {"op": "near", "path": "src/keel.py"}
    monkeypatch.setitem(REPLAY, "reads", [*REPLAY["reads"], by_a_word])
    built = Long(tmp_path, monkeypatch)
    try:
        built.set_out(monkeypatch, tmp_path)
        built.lesson(built.names["$finding"])
        assert WORDS["step"] in built.says(by_a_word, CALLERS["worker"])[1].decode("utf-8")
        yield built
    finally:
        built.httpd.shutdown()
        built.httpd.server_close()


def chosen(replay, ref, part, name, rev=None):  # noqa: F811
    return {"ref": replay.names.get(ref, ref), "part": replay.names.get(part, part), "rev": rev, "field": name}


def shown(replay, *of, **more):  # noqa: F811
    return replay.map_op("preview_erase", **chosen(replay, *of, **more))


def press(replay, *of, press="press-erase-1", others=None, seen=None, status=200, **more):  # noqa: F811
    seen = seen or shown(replay, *of, **more)
    said = {"press": press, **chosen(replay, *of, **more), "key": seen["key"], "others": others}
    return replay.map_op("erase_text", **said, status=status)


def moments(replay):  # noqa: F811
    with replay.runs.db.read() as conn:
        rows = conn.execute("SELECT rev, observed_at FROM map_events WHERE project = ?", (replay.names["$project"],)).fetchall()
    return [row["rev"] for row in rows], sorted({row["observed_at"] for row in rows})


def heard_before(replay, caller):  # noqa: F811
    """Every answer that can be asked of an earlier moment, at each of them. Who is refused at the first is refused at all of them: who may
    ask is decided before anything is read (`routes.py`)."""
    revs, times = moments(replay)
    said = []
    for request in REPLAY["reads"]:
        for name, when in (("known_at", times), ("rev", revs), ("cutoff", times)):
            for each in when if name in request else ():
                status, text = replay.says({**request, name: each}, caller)
                said.append(text)
                if status == 403:
                    break
    return b"\n".join(said).decode("utf-8")


def on_disk(replay):  # noqa: F811
    path = replay.runs.db.path
    return b"".join(side.read_bytes() for side in sorted(path.parent.glob(f"{path.name}*")))


def told(replay, *, before=False):  # noqa: F811
    """Each of WORDS that any op tells anybody about any project, with who is told. `before`: at each earlier moment too."""
    found = set()
    for name, caller in CALLERS.items():
        said = [replay.heard(caller, project)[0] for project in (replay.names["$project"], replay.kites)]
        text = "".join([*said, heard_before(replay, caller) if before else ""])
        found |= {(name, each) for each, word in WORDS.items() if word in text}
    return found


def kept(replay):  # noqa: F811
    """Each of WORDS that a row of the map has."""
    rows = json.dumps(replay.stored(), default=str)
    return {name for name, word in WORDS.items() if word in rows}


def bones(value, name=""):
    """An answer without its words and without the digests that are made of words: each id, state, number and order of it."""
    if isinstance(value, dict):
        return {key: bones(each, key) for key, each in value.items() if key not in ("read_at", "bytes")}
    if isinstance(value, list):
        return [bones(each, name) for each in value]
    if isinstance(value, str) and (
        name in erased.TEXT_FIELDS or not re.fullmatch(r"[a-z]+(-[a-z]+)*(-[0-9a-f]{12,16})?|[a-z_]+", value)
    ):
        return "words"
    return value


def standing(replay):  # noqa: F811
    """What every op tells the operator but for the words. A search finds the words and the older texts are words alone, so neither is asked."""
    asked = [each for each in REPLAY["reads"] if each["op"] not in ("search", "recall", "near", "older_texts")]
    return [(each, bones(json.loads(replay.says(each, CALLERS["operator"])[1]))) for each in asked]


def with_a_feature(replay):  # noqa: F811
    asked = {"features": [{"id": "new-1", "name": TEXTS["feature"], "globs": ["src/**"]}], "overrides": []}
    kept = replay.map_op("commit_features", press="press-feature", if_version=0, **asked)
    replay.names |= {"$feature": kept["features"][0]["id"], "$question": replay.names["$question"]}
    return replay


# ── Each kind of text ─────────────────────────────────────────────────────────────────────────────────────────────


def test_an_erased_text_is_in_no_answer_no_log_and_no_file(either, capsys):
    """Each kind in turn, and then one look at all of them: by every caller, at every earlier moment, after a restart, with a new index and
    with the run read again."""
    replay = either
    with_a_feature(replay)
    replay.names["$question"] = replay.names["$question"]["id"]
    first, owners, ids = told(replay), replay.owners(), [row[:3] for row in replay.ids()]
    assert {name for _who, name in first} >= KINDS.keys(), "each is told to somebody before"
    capsys.readouterr()
    pressed, stood = {}, standing(replay)
    for name, of in KINDS.items():
        had, seen = kept(replay), shown(replay, *of)
        assert WORDS[name] in seen["text"] and seen["things"][0]["own"] and seen["everywhere"], name
        assert name in had and WORDS[name].encode() in on_disk(replay)
        receipt = press(replay, *of, seen=seen, press=f"press-erase-{name}")
        assert (receipt["replayed"], receipt["file"], receipt["everywhere"]) == (False, "clean", True)
        assert receipt["places"] == sum(each["places"] for each in seen["things"]) == len(seen["places"])
        assert kept(replay) == had - {name}, "it went, and no other text"
        assert name in KEPT_BY_THE_RACK or WORDS[name].encode() not in on_disk(replay), name
        pressed[name] = seen, receipt
        for (request, was), (_request, now) in zip(stood, standing(replay), strict=True):
            assert was == now, (name, request)
    gone = {(who, name) for who, name in first if name in KINDS}
    assert told(replay) == first - gone

    for name, (seen, receipt) in pressed.items():
        again = press(replay, *KINDS[name], seen=seen, press=f"press-erase-{name}")
        assert again == {**receipt, "replayed": True}, "the same press erases once"
    restarted(replay).rack.store.rebuild_index(replay.names["$project"])
    replay.map.store._covers.forget()
    replay.ask_map({"op": "select", "project": replay.names["$project"], "ref": replay.names["$run"], "known_at": None})
    assert not {name for _who, name in told(replay, before=True)} & KINDS.keys() and not kept(replay) & KINDS.keys()
    assert [row[:3] for row in replay.ids()][: len(ids)] == ids and replay.owners() == owners
    heard = capsys.readouterr()
    said = heard.out + heard.err + json.dumps([receipt for _seen, receipt in pressed.values()])
    assert not {name for name in KINDS if WORDS[name] in said}


def test_everything_else_stays_byte_for_byte(replay):  # noqa: F811
    """Only the words change, and the size of their row."""
    replay.map_op(
        "pin", press="press-beside", **{**BLANK, "title": "Ask the other shop", "detail": "Ask it on a Monday, and by phone."}
    )
    before = replay.stored()
    receipt = press(replay, "$pin", None, "detail")
    after = replay.stored()
    assert len(after.pop("map_erasures")) == 1 and before.pop("map_erasures") == []
    changed = [
        (table, one, other) for table in before for one, other in zip(before[table], after[table], strict=True) if one != other
    ]
    assert len(changed) == receipt["places"] == 1
    ((table, one, other),) = changed
    moved = [pair for pair in zip(one, other, strict=True) if pair[0] != pair[1]]
    ((text, now),) = [pair for pair in moved if isinstance(pair[0], str)]
    ((size, then),) = [pair for pair in moved if isinstance(pair[0], int)]
    assert table == "map_events" and text.replace(MARKERS["pin"], receipt["marker"]) == now
    assert then - size == len(receipt["marker"]) - len(MARKERS["pin"])


# ── What is taken and what is left ────────────────────────────────────────────────────────────────────────────────

COMMON = "Nobody in the shop has asked for this yet"


def pinned(replay, number, **more):  # noqa: F811
    status = more.pop("status", 200)
    said = {**BLANK, "title": f"Idea number {number} of the shop", **more}
    reply = replay.map_op("pin", press=f"press-pinned-{number}", **said, status=status)
    return reply["idea"] if status == 200 else reply


def row_of(replay, ref):  # noqa: F811
    return [row for row in replay.ids() if row[2] == ref]


def test_a_thing_that_was_left_out_keeps_every_byte_and_is_still_told(replay):  # noqa: F811
    one, two, three = (pinned(replay, number, detail=COMMON) for number in (1, 2, 3))
    seen = shown(replay, one["id"], None, "detail")
    assert [(each["ref"], each["own"]) for each in seen["things"]] == [
        (one["id"], True),
        (three["id"], False),
        (two["id"], False),
    ]
    assert [each["title"] for each in seen["things"]] == [each["title"] for each in (one, three, two)]
    left = row_of(replay, two["id"])
    refused = press(replay, one["id"], None, "detail", seen=seen, others=[replay.names["$pin"]], status=422)
    assert refused["error"] == erase.NOT_SHOWN and COMMON in json.dumps(row_of(replay, one["id"]))
    receipt = press(replay, one["id"], None, "detail", seen=seen, others=[three["id"]])
    assert receipt["everywhere"] is False and receipt["places"] == 2
    assert row_of(replay, two["id"]) == left
    now = {
        each["id"]: each["detail"]
        for each in replay.map.store.read_as_of(replay.project).items([one["id"], two["id"], three["id"]]).values()
    }
    assert now == {one["id"]: receipt["marker"], two["id"]: COMMON, three["id"]: receipt["marker"]}
    answer = replay.map_op("select", ref=two["id"], known_at=None)
    assert [each["detail"] for each in answer["records"] if each["id"] == two["id"]] == [COMMON]
    assert pinned(replay, 4, detail=COMMON)["detail"] == COMMON, "and somebody may say it of something else"
    edit = {"idea": one["id"], "if_rev": one["rev"], "changes": {"detail": COMMON}}
    assert replay.map_op("edit", press="press-back", **edit, status=400)["code"] == "invalid", (
        "but not of what it was erased from"
    )


def test_a_short_text_goes_where_it_was_shown_and_is_no_rule_for_later(replay):  # noqa: F811
    why = {"reason": "Not now.", "scope": None, "revisit": None, "evidence": []}
    ideas = [pinned(replay, number) for number in (1, 2, 3)]
    for number, each in enumerate(ideas[:2]):
        replay.map_op("decide", press=f"press-not-{number}", idea=each["id"], if_rev=each["rev"], decision="decline", **why)
    seen = shown(replay, ideas[0]["id"], None, "reason")
    assert seen["everywhere"] is False and len(seen["things"]) == 2
    marker = press(replay, ideas[0]["id"], None, "reason", seen=seen)["marker"]
    last = ideas[2]
    replay.map_op("decide", press="press-not-3", idea=last["id"], if_rev=last["rev"], decision="decline", **why)
    now = replay.map.store.read_as_of(replay.project).items([each["id"] for each in ideas])
    assert [now[each["id"]]["reason"] for each in ideas] == [marker, marker, "Not now."]
    assert {each["state"] for each in now.values()} == {"declined"}, "a reason that was erased is still one"


def test_the_rest_of_a_long_list_is_counted_and_stays(replay, monkeypatch):  # noqa: F811
    monkeypatch.setattr(erase, "MAP_ERASE_THINGS_MAX", 1)
    one, two, three = (pinned(replay, number, detail=COMMON) for number in (1, 2, 3))
    seen = shown(replay, one["id"], None, "detail")
    assert ([each["ref"] for each in seen["things"]], seen["unlisted"], seen["everywhere"]) == (
        [one["id"], three["id"]],
        1,
        False,
    )
    assert press(replay, one["id"], None, "detail", seen=seen)["places"] == 2
    assert COMMON in json.dumps(row_of(replay, two["id"])), "nothing that nobody was shown is erased"


# ── A copy that was cut ───────────────────────────────────────────────────────────────────────────────────────────

WHOLE = "Kestrel wax keeps the third hull dry for a day. " + " ".join(f"kestrel{number}" for number in range(60))
LINES = f"{WHOLE}\nAnd a second line, kestrel after kestrel."
CUTS = {
    "the map cut it": WHOLE[:199] + "…",
    "something else cut it": WHOLE[:90] + "...",
    "it is the first line": "Kestrel wax keeps the third hull dry for a day",
    "it is the first sentence": "Kestrel wax keeps the third hull dry for a day.",
    "it is inside of another": f"So: {WHOLE[:120]}… and more",
}


@pytest.mark.parametrize("cut", CUTS)
@pytest.mark.parametrize("where", ["the same thing", "another thing"])
def test_a_cut_copy_goes_with_its_text(replay, cut, where):  # noqa: F811
    detail = LINES if cut != "it is the first line" else LINES.replace("for a day. ", "for a day\n", 1)
    if where == "the same thing":
        one = two = pinned(replay, 1, title=CUTS[cut], detail=detail)
    else:
        one, two = pinned(replay, 1, detail=detail), pinned(replay, 2, title=CUTS[cut])
    seen = shown(replay, one["id"], None, "detail")
    assert {(each["ref"], each["own"]) for each in seen["things"]} == {(one["id"], True), (two["id"], one is two)}
    assert sorted(each["field"] for each in seen["places"]) == ["detail", "title"]
    marker = press(replay, one["id"], None, "detail", seen=seen)["marker"]
    now = replay.map.store.read_as_of(replay.project).items([one["id"], two["id"]])
    assert now[one["id"]]["detail"] == marker
    title = now[two["id"]]["title"]
    assert marker[:-1] + "." in title and "estrel" not in title, (
        "it has a marker of its own, so the two are not taken for one text"
    )
    assert "estrel" not in json.dumps(replay.stored(), default=str) and b"estrel" not in on_disk(replay)
    assert pinned(replay, 3, title=CUTS[cut], status=400)["code"] == "invalid"


def test_a_copy_that_was_cut_in_its_first_words_can_stay_and_the_preview_says_so(replay):  # noqa: F811
    one, two = pinned(replay, 1, detail=WHOLE), pinned(replay, 2, title="Kestrel wax…")
    seen = shown(replay, one["id"], None, "detail")
    assert [each["ref"] for each in seen["things"]] == [one["id"]] and {"place": "parts", "has": None} in seen["left"]
    press(replay, one["id"], None, "detail", seen=seen)
    assert replay.map.store.read_as_of(replay.project).items([two["id"]])[two["id"]]["title"] == two["title"]


def test_what_begins_alike_is_another_thing_and_can_be_left_out(replay):  # noqa: F811
    """With an ellipsis it may be a copy, so it is shown. Without one it is none."""
    one = pinned(replay, 1, detail=WHOLE)
    alike = pinned(replay, 2, title=f"{' '.join(WHOLE.split()[:20])} and something else…")
    pinned(replay, 3, title="Kestrel wax keeps the third hull dry for a day in a row, or so")
    pinned(replay, 4, title="Kestrel wax keeps a third hull dry…")
    seen = shown(replay, one["id"], None, "detail")
    assert [(each["ref"], each["own"]) for each in seen["things"]] == [(one["id"], True), (alike["id"], False)]
    press(replay, one["id"], None, "detail", seen=seen, others=[])
    answer = replay.map_op("select", ref=alike["id"], known_at=None)
    assert alike["title"] in [each["title"] for each in answer["records"]]


def test_a_text_that_was_cut_is_found_in_the_whole_one(replay):  # noqa: F811
    """The title is what is erased, and the detail has all of it and goes on."""
    one = pinned(replay, 1, title=CUTS["the map cut it"], detail=WHOLE)
    last = WHOLE.split()[len(CUTS["the map cut it"].split()) - 1]
    marker = press(replay, one["id"], None, "title")["marker"]
    now = replay.map.store.read_as_of(replay.project).items([one["id"]])[one["id"]]
    assert now["title"] == marker and now["detail"].startswith(marker[:-1] + ".")
    assert "wax" not in now["detail"] and last not in now["detail"].split(), "nor the word that it was cut in"
    assert pinned(replay, 2, detail=WHOLE, status=400)["code"] == "invalid"


@pytest.mark.parametrize("known", [False, True])
def test_a_text_that_goes_on_behind_the_cut_of_a_source(replay, known):  # noqa: F811
    """The rack's row has it after so many other words that the map shows only its first three. It is known before, or comes later."""
    one = pinned(replay, 1, detail=WHOLE)

    def renamed():
        with replay.runs.db.write() as conn:
            conn.execute("UPDATE lead_runs SET title = ? WHERE id = ?", ("boats " * 30 + WHOLE, replay.run_id))
            conn.execute("UPDATE decisions SET answer = ? WHERE run_id = ?", ("boats " * 330 + WHOLE, replay.run_id))
        replay.clock.now += 60
        replay.ask_map({"op": "select", "project": replay.project, "ref": replay.names["$run"], "known_at": None})

    if known:
        renamed()
    press(replay, one["id"], None, "detail")
    if not known:
        renamed()
    for caller in CALLERS.values():
        assert "estrel" not in replay.heard(caller)[0]
    (now,) = replay.map.store.read_as_of(replay.project).items([replay.names["$run"]]).values()
    assert now["title"].startswith("boats boats") and "estrel" not in now["title"]


def test_an_excerpt_that_ends_in_an_erased_text(replay):  # noqa: F811
    """A report is no part of the map, and what an answer has of it is cut without a mark."""
    text = "boats " * ((wire.MAP_EXCERPT_MAX - 20) // 6) + WHOLE
    replay.report("S8", text, "Look again", lineage=LINEAGES[WORKER], session=WORKER)
    replay.ask_map({"op": "select", "project": replay.project, "ref": replay.names["$run"], "known_at": None})
    asked = {"op": "source", "project": replay.project, "source": replay.ref(replay.project, "report", "S8")}
    assert "Kestrel" in replay.ask_map(asked)["excerpt"]["text"]
    one = pinned(replay, 1, detail=WHOLE)
    press(replay, one["id"], None, "detail")
    excerpt = replay.ask_map(asked)["excerpt"]
    assert "estrel" not in excerpt["text"] and excerpt["cut"] and excerpt["text"].startswith("boats boats")


# ── What a reviewer planted ───────────────────────────────────────────────────────────────────────────────────────


def planted(name):
    """A text of more than one line, with an accent, an emoji and a mark, and a word that is in no other."""
    return f"zq{name} leaves the café on Friday 🔥 with\nthe old ledger"


def on_a_line(name):
    return " ".join(planted(name).split())


def everywhere_planted(replay):  # noqa: F811
    """A text of its own in each field that takes one, by its name: the ref, the part, the field and the revision that it is read at."""
    scope = {"paths": ["src/fold.py"], "revision": None}
    lines, texts = ("title", "owner"), ("detail", "test", "revisit")

    def said(tag, names=(*lines, *texts)):
        return {name: (on_a_line if name in lines else planted)(tag + name) for name in names}

    first = pinned(replay, "a", **said("old"), scope={**scope, "conditions": planted("oldconditions")})
    of = {"idea": first["id"], "evidence": []}
    second = replay.map_op("edit", press="press-edit", idea=first["id"], if_rev=first["rev"], changes=said("new"))["idea"]
    why = {"reason": planted("endreason"), "scope": {**scope, "conditions": planted("endconditions")}}
    third = replay.map_op(
        "decide", press="press-end", **of, if_rev=second["rev"], decision="settle", revisit=planted("endrevisit"), **why
    )["idea"]
    places = {f"old{name}": (first["id"], None, name, first["rev"]) for name in (*lines, *texts, "conditions")}
    places |= {f"new{name}": (first["id"], None, name, second["rev"]) for name in (*lines, *texts)}
    places |= {f"end{name}": (first["id"], None, name, third["rev"]) for name in ("reason", "conditions", "revisit")}

    after = {name: planted(f"card{name}") for name in ("decision", "changes", "unless")}
    card = {"standing": "provisional", "how": planted("cardhow"), "next": after}
    told = {name: planted(f"card{name}") for name in ("outcome", "limits", "revisit")}
    where = {**scope, "conditions": planted("cardconditions")}
    result = Replay.write(replay, replay.project, on_a_line("cardtitle"), card=card, scope=where, **told)
    places |= {f"card{name}": (result, None, name, None) for name in ("title", "how", "conditions", *after, *told)}

    case = {"id": "new-1", "title": on_a_line("casetitle"), "conditions": on_a_line("caseconditions")}
    parts = {"cases": [case], "exclusions": [{"title": on_a_line("exclusion"), "case": None, "feature": None}]}
    says = {"title": on_a_line("goaltitle"), "intent": planted("goalintent"), "owner": on_a_line("goalowner"), **parts}
    says |= {"revisit": planted("goalrevisit"), "features": [], "decisions": [], "plans": []}
    asked = {"press": "press-goal-z", "state": "active", "reason": on_a_line("goalreason"), "says": says}
    goal = next(each for each in replay.map_op("create_goal", **asked)["goals"] if each["title"] == says["title"])
    named = goal["cases"][0]["id"]
    places |= {f"goal{name}": (goal["id"], None, name, None) for name in ("title", "intent", "owner", "revisit", "reason")}
    places |= {f"case{name}": (goal["id"], named, name, None) for name in ("title", "conditions")}
    places["exclusion"] = (goal["id"], "exclusion-0", "title", None)
    read_as = {name: on_a_line(f"reading{name}") for name in ("reason", "conditions")}
    about = {"goal": goal["id"], "goal_rev": goal["rev"], "case": named, "ref": result, "if_read": 0}
    replay.map_op("read_case", press="press-read-z", **about, verdict="supports", **read_as)
    places |= {f"reading{name}": (named, None, name, None) for name in read_as}

    feature = {"id": "new-1", "globs": ["src/**"]}
    for version, name in enumerate(("featureold", "featurenew")):
        rules = {"features": [{**feature, "name": on_a_line(name)}], "overrides": []}
        kept = replay.map_op("commit_features", press=f"press-{name}", if_version=version, **rules)
        feature["id"] = kept["features"][0]["id"]
        places[name] = (feature["id"], None, "name", version + 1)
    gave_up = {"at": 1, "reason": planted("stepreason")}
    step = source(
        replay.project, {"kind": "step", "run": replay.run_id, "step": "S77"}, title=on_a_line("steptitle"), abandoned=gave_up
    )
    replay.map.store.append_events(replay.project, [read("source", step)])
    return places | {f"step{name}": (step["id"], None, name, None) for name in ("title", "reason")}


def rows_of(replay, project):  # noqa: F811
    """Each row of each table that is of one project."""
    with replay.runs.db.read() as conn:
        tables = [name for name in replay.stored() if "project" in {row[1] for row in conn.execute(f"PRAGMA table_info({name})")}]
        return {
            name: [tuple(row) for row in conn.execute(f"SELECT * FROM {name} WHERE project = ?", (project,))] for name in tables
        }


def test_each_field_and_version_is_erased_and_the_other_project_keeps_the_same_words(replay, capsys):  # noqa: F811
    """What KINDS has is each kind of thing. This is each field of them, also in a version that was edited away."""
    places, ours = everywhere_planted(replay), replay.project
    assert {name for _ref, _part, name, _rev in places.values()} | {"answer", "question", "check", "stop", "text"} == set(
        erase_routes.MAP_ERASE_FIELDS
    )
    replay.project = replay.kites
    for name in places:
        pinned(replay, f"twin-{name}", title=on_a_line(name), detail=planted(name))
    replay.project, theirs = ours, rows_of(replay, replay.kites)
    capsys.readouterr()
    for number, (name, of) in enumerate(places.items()):
        ref, part, field, rev = of
        seen = shown(replay, ref, part, field, rev=rev)
        assert f"zq{name} " in seen["text"], name
        receipt = press(replay, ref, part, field, rev=rev, seen=seen, press=f"press-erase-{number}")
        assert receipt["file"] == "clean" and f"zq{name} " not in json.dumps(rows_of(replay, ours)), name
    assert rows_of(replay, replay.kites) == theirs, "byte for byte"
    answers = "".join(replay.heard(caller, ours)[0] for caller in CALLERS.values())
    disk, logged = on_disk(replay), "".join(capsys.readouterr())
    for name in places:
        assert f"zq{name}" not in answers + logged, name
        assert disk.count(f"zq{name} ".encode()) == 2, "the two fields of the other project"


#: Nearly the same words, which are another text. The guide says so: docs/PROJECT_MAP.md § What stays.
NEARLY = {
    "accents left out": ("Zoë leaves the harbour on Friday", "Zoe leaves the harbour on Friday"),
    "other quotation marks": ("Kestrel's hull isn't dry", "Kestrel’s hull isn’t dry"),
    "formatting": ("Kestrel leaves the harbour", "**Kestrel** leaves the harbour"),
    "its second sentence": ("The wax is old. Kestrel leaves the harbour.", "Kestrel leaves the harbour."),
}


@pytest.mark.parametrize("why", NEARLY)
def test_nearly_the_same_words_stay_and_are_not_listed(replay, why):  # noqa: F811
    text, nearly = NEARLY[why]
    one, two = pinned(replay, 1, detail=text), pinned(replay, 2, detail=nearly)
    seen = shown(replay, one["id"], None, "detail")
    assert [each["ref"] for each in seen["things"]] == [one["id"]]
    press(replay, one["id"], None, "detail", seen=seen)
    assert replay.map.store.read_as_of(replay.project).items([two["id"]])[two["id"]]["detail"] == nearly


def test_a_backup_that_is_put_back_has_the_words_and_no_erase(replay, tmp_path):  # noqa: F811
    saved(replay, tmp_path / "before.sqlite")
    press(replay, *KINDS["pin"])
    restored(replay, tmp_path / "before.sqlite")
    asked = {"op": "history", "project": replay.project, "record": replay.names["$pin"]}
    _status, reply = restarted(replay).answer(asked, lambda: THE_OPERATOR)
    assert WORDS["pin"] in json.dumps(reply) and not replay.stored()["map_erasures"]


# ── What is said later ────────────────────────────────────────────────────────────────────────────────────────────


def test_what_is_written_later_with_an_erased_text_is_refused_with_the_time(replay, capsys):  # noqa: F811
    """An old tab, a draft and a card that is sent again, a goal, a reading and a feature. None is changed without a word, and none is kept."""
    with_a_feature(replay)
    names = replay.names
    for number, name in enumerate(("draft", "pin", "goal", "reading", "feature", "second_card")):
        receipt = press(replay, *KINDS[name], press=f"press-erase-{number}")
    before, when = replay.stored(), receipt["marker"][len("[erased ") :].split(" #")[0]
    rev = {ref: item["rev"] for ref, item in replay.map.store.read_as_of(replay.project).items([names["$pin"]]).items()}
    goal = replay.map_op("goals")["goals"][0]
    case, last = goal["cases"][0]["id"], replay.map.store.read_as_of(replay.project).own(READINGS)[-1]
    reading = {"ref": names["$result"], "if_read": last.rev, "verdict": "supports", "conditions": None}
    of_goal = {"goal": goal["id"], "goal_rev": goal["rev"]}
    revised = {"goal": goal["id"], "if_rev": goal["rev"], "state": "active", "reason": None}
    refused = [
        replay.map_op("pin", press="press-l-1", **{**BLANK, "title": f"Once more, {MARKERS['pin']}"}, status=400),
        replay.map_op(
            "edit",
            press="press-l-2",
            idea=names["$pin"],
            if_rev=rev[names["$pin"]],
            changes={"detail": MARKERS["pin"]},
            status=400,
        ),
        replay.map_op("revise_goal", press="press-l-3", **revised, says={**sent(goal), "title": MARKERS["goal"]}, status=400),
        replay.map_op(
            "read_case", press="press-l-6", **of_goal, case=case, **reading, reason=f"So: {MARKERS['reading']}", status=400
        ),
        replay.map_op(
            "commit_features",
            press="press-l-4",
            if_version=1,
            features=[{"id": names["$feature"], "name": WORDS["feature"], "globs": ["src/**"]}],
            overrides=[],
            status=400,
        ),
    ]
    session = {
        "op": "propose",
        "press": "press-l-5",
        "project": names["$project"],
        **BLANK,
        "title": "Again",
        "detail": MARKERS["draft"],
    }
    refused.append(replay.ask_map(session, session=WORKER, status=400))
    with pytest.raises(store.MapRefused) as card:
        replay.write(replay.project, "It was folded once more", outcome=MARKERS["second_card"])
    refused.append({"code": card.value.code, "error": str(card.value)})
    for each in refused:
        assert each["code"] == "invalid" and when in each["error"] and not markers_in(each["error"]), each
    assert replay.stored() == before
    assert not markers_in("".join(capsys.readouterr()))


def test_what_a_source_says_later_gets_the_marker(replay):  # noqa: F811
    """The run has a new title with the words in it. Nobody wrote that into the map, so it is read, without them."""
    marker = press(replay, "$run", None, "title")["marker"]
    with replay.runs.db.write() as conn:
        conn.execute("UPDATE lead_runs SET title = ? WHERE id = ?", (f"{WORDS['run']}, and paint them", replay.run_id))
    replay.clock.now += 60
    replay.ask_map({"op": "select", "project": replay.project, "ref": replay.names["$run"], "known_at": None})
    (now,) = replay.map.store.read_as_of(replay.project).items([replay.names["$run"]]).values()
    assert now["title"] == f"{marker}, and paint them"


# ── Between the preview and the press ─────────────────────────────────────────────────────────────────────────────


def test_a_preview_that_is_not_of_this_moment_erases_nothing(replay):  # noqa: F811
    one = pinned(replay, 1, detail=COMMON)
    of = (one["id"], None, "detail")
    seen = shown(replay, *of)
    pinned(replay, 2, detail="Something else, which changes nothing here")
    assert shown(replay, *of)["key"] == seen["key"], "what does not hold the words is not in the way"
    pinned(replay, 3, detail=f"{COMMON}, says the shop")
    before = replay.stored()
    refused = press(replay, *of, seen=seen, status=409)
    assert (refused["code"], refused["current"]) == ("stale_rev", {"kind": "erase", "places": 2}) and COMMON not in json.dumps(
        refused
    )
    assert replay.stored() == before
    assert press(replay, *of)["places"] == 2
    late = press(replay, *of, press="press-erase-2", seen=seen, status=409)
    assert late["current"] == {"kind": "erase", "places": 0}, "another tab erased it"
    assert replay.map_op("preview_erase", **chosen(replay, *of), status=422)["code"] == "bad_transition"


def test_an_erase_looks_again_when_something_is_said_while_it_works(replay, monkeypatch):  # noqa: F811
    renamed, said = erase.renamed, []

    def and_says(*args):
        if not said:
            said.append(pinned(replay, 1, detail="Said just then"))
        return renamed(*args)

    monkeypatch.setattr(erase, "renamed", and_says)
    assert press(replay, *KINDS["pin"])["places"] == 1
    assert "pin" not in kept(replay) and "Said just then" in json.dumps(replay.stored(), default=str)


def test_two_tabs_erase_once(replay):  # noqa: F811
    of = KINDS["pin"]
    seen = shown(replay, *of)
    asked = {"op": "erase_text", "project": replay.project, **chosen(replay, *of), "key": seen["key"], "others": None}
    presses = [{**asked, "press": f"press-tab-{number // 2}"} for number in range(8)]
    replies = at_once(*(lambda one=one: restarted(replay).answer(one, lambda: THE_OPERATOR) for one in presses))
    done = [reply for status, reply in replies if status == 200]
    assert sorted(each["replayed"] for each in done) in ([False], [False, True]) and len({each["marker"] for each in done}) == 1
    assert {reply["code"] for status, reply in replies if status != 200} == {"stale_rev"}
    with replay.runs.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM map_erasures").fetchone()[0] == 1
    assert "pin" not in kept(replay)


def test_a_press_is_of_one_request(replay):  # noqa: F811
    press(replay, *KINDS["pin"])
    assert press(replay, *KINDS["draft"], status=409)["code"] == "press_conflict"
    assert "draft" in kept(replay)


# ── A full store, and a bridge that stops ─────────────────────────────────────────────────────────────────────────


def test_a_full_store_can_erase(replay, monkeypatch):  # noqa: F811
    for most in ("MAP_EVENTS_MAX", "MAP_PROJECT_MAX_BYTES", "MAP_STORE_MAX_BYTES", "MAP_OPERATOR_BYTES"):
        monkeypatch.setattr(store, most, 1)
    full = replay.map_op("pin", press="press-full", **{**BLANK, "title": "One more"}, status=507)
    assert full["code"] == "full"
    assert press(replay, *KINDS["pin"])["file"] == "clean" and "pin" not in kept(replay)
    monkeypatch.setattr(store, "MAP_ERASURES_MAX", 1)
    assert press(replay, *KINDS["draft"], press="press-erase-2", status=507)["code"] == "full"


@pytest.mark.parametrize("committed", [False, True])
def test_an_erase_that_a_restart_cut_is_whole_or_was_never_there(replay, tmp_path, monkeypatch, committed):  # noqa: F811
    of, before = KINDS["parked"], tmp_path / "before.sqlite"
    asked = {"op": "erase_text", "press": "press-cut", "project": replay.project, **chosen(replay, *of), "others": None}
    asked["key"] = shown(replay, *of)["key"]
    saved(replay, before)

    def rows():
        """Every row of the map, but for the digest and its salt, which are another at each try."""
        held = replay.stored()
        return held | {"map_erasures": [(*row[:5], *row[10:]) for row in held["map_erasures"]]}

    first = rows()
    assert restarted(replay).answer(asked, lambda: THE_OPERATOR)[0] == 200
    after, cut = rows(), 0
    for number in range(1, 9):
        restored(replay, before)
        with stops_at(number, committed=committed, monkeypatch=monkeypatch) as seen:
            try:
                restarted(replay).answer(asked, lambda: THE_OPERATOR)
                assert len(seen) < number
                break
            except Stopped:
                cut += 1
        now = rows()
        erases = bool(now["map_erasures"])
        assert now == first if not erases else "parked" not in kept(replay), number
        assert restarted(replay).rack.store.clean_erased(), "what the next start does"
        assert not erases or MARKERS["parked"].encode() not in on_disk(replay)
        status, reply = restarted(replay).answer(asked, lambda: THE_OPERATOR)
        assert (status, reply["replayed"], rows()) == (200, erases, after)
    assert cut >= 2


def test_a_file_that_is_in_use_is_owed_and_cleaned_later(replay):  # noqa: F811
    with closing(sqlite3.connect(replay.runs.db.path)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM map_events").fetchone()
        assert press(replay, *KINDS["pin"])["file"] == "owed"
        assert "pin" not in kept(replay), "no answer has it, whatever the file still has"
    assert press(replay, *KINDS["pin"], seen={"key": "sha256:" + "0" * 64}, status=409)["code"] == "press_conflict"
    assert replay.map.store.clean_erased() and MARKERS["pin"].encode() not in on_disk(replay)


@pytest.mark.parametrize("finisher", ["the same press", "the next erase", "the next start"])
def test_a_disk_that_is_full_leaves_it_owed(replay, monkeypatch, finisher):  # noqa: F811
    """VACUUM needs the room of the file again. Here the system really refuses it: no file may grow past 64 KB meanwhile."""
    compact, seen = type(replay.runs.db).compact, shown(replay, *KINDS["pin"])
    refused = []

    def full(db):
        soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
        resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 16, hard))
        try:
            compact(db)
        except sqlite3.OperationalError as error:
            refused.append(error)
            raise
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))

    with monkeypatch.context() as patched:
        patched.setattr(type(replay.runs.db), "compact", full)
        assert press(replay, *KINDS["pin"], seen=seen)["file"] == "owed" and refused
        assert press(replay, *KINDS["pin"], seen=seen)["file"] == "owed", "it says so for as long as it is"
    assert "pin" not in kept(replay), "no answer has it, whatever the file still has"
    if finisher == "the same press":
        again = press(replay, *KINDS["pin"], seen=seen)
        assert (again["file"], again["replayed"]) == ("clean", True)
    elif finisher == "the next erase":
        assert press(replay, *KINDS["draft"], press="press-erase-2")["file"] == "clean"
    else:
        assert restarted(replay).rack.store.clean_erased()
    assert MARKERS["pin"].encode() not in on_disk(replay)
    with replay.runs.db.read() as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


#: Another program of the rack, with the rack's own class: it writes as soon as the file is being made again, and says how long it waited.
WRITER = """
import sys, time
from pathlib import Path
from tldrack.rack_db import RackDb
db, began = RackDb(Path(sys.argv[1])), Path(sys.argv[2])
with db.read() as conn:
    conn.execute("SELECT COUNT(*) FROM said_meanwhile").fetchone()
print("ready", flush=True)
while not began.exists():
    time.sleep(0.002)
start = time.monotonic()
with db.write() as conn:
    conn.execute("INSERT INTO said_meanwhile VALUES ('another program')")
print(time.monotonic() - start, flush=True)
"""


def test_every_other_writer_waits_for_the_file_and_loses_nothing(replay, tmp_path, monkeypatch):  # noqa: F811
    """The file is the whole rack's. VACUUM is held for longer than it takes on a full store."""
    db, began, held = replay.runs.db, tmp_path / "began", 1.5
    with db.write() as conn:
        conn.execute("CREATE TABLE said_meanwhile (who TEXT)")
    compact, waited, seen = type(db).compact, {}, shown(replay, *KINDS["pin"])

    def hold():
        """SQLite calls this from inside of the VACUUM."""
        if not began.exists():
            began.touch()
            time.sleep(held)
        return 0

    def slowly(self):
        given = self._connection

        @contextmanager
        def held_up():
            with given() as conn:
                conn.set_progress_handler(hold, 1000)
                try:
                    yield conn
                finally:
                    conn.set_progress_handler(None, 0)

        with monkeypatch.context() as patched:
            patched.setattr(self, "_connection", held_up)
            compact(self)

    def here():
        while not began.exists():
            time.sleep(0.002)
        start = time.monotonic()
        with db.write() as conn:
            conn.execute("INSERT INTO said_meanwhile VALUES ('this bridge')")
        waited["this bridge"] = time.monotonic() - start

    monkeypatch.setattr(type(db), "compact", slowly)
    command = [sys.executable, "-c", WRITER, str(db.path), str(began)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as other:
        assert other.stdout.readline() == "ready\n"
        thread = threading.Thread(target=here)
        thread.start()
        receipt = press(replay, *KINDS["pin"], seen=seen)
        thread.join(timeout=10)
        waited["another program"] = float(other.communicate(timeout=10)[0])
    assert other.returncode == 0 and receipt["ok"]
    assert all(held / 2 < each < BUSY_TIMEOUT for each in waited.values()) and len(waited) == 2, waited
    with db.read() as conn:
        assert {row[0] for row in conn.execute("SELECT who FROM said_meanwhile")} == set(waited)
    monkeypatch.undo()
    assert replay.map.store.clean_erased() and MARKERS["pin"].encode() not in on_disk(replay)


# ── Who may ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_nobody_but_the_operator_asks_either(replay, capsys):  # noqa: F811
    of = chosen(replay, *KINDS["pin"])
    key = shown(replay, *KINDS["pin"])["key"]
    asks = [
        {"op": "preview_erase", "project": "$project", **of},
        {"op": "erase_text", "project": "$project", "press": "press-theirs", **of, "key": key, "others": None},
    ]
    before = replay.stored()
    capsys.readouterr()
    for name, caller in [*CALLERS.items(), ("forged", FORGED)]:
        for asked in asks if name != "operator" else ():
            status, text = replay.says(asked, caller)
            assert status == 403 and not markers_in(text.decode("utf-8")), (name, asked["op"])
    assert replay.stored() == before and not markers_in("".join(capsys.readouterr()))


@pytest.mark.parametrize("off", ["the project", "the map", "another repository"])
def test_nothing_is_erased_where_nothing_is_read(replay, off):  # noqa: F811
    seen = shown(replay, *KINDS["pin"])
    if off == "the project":
        replay.map.store.change_project(replay.project, if_rev=1, enabled=False)
    elif off == "the map":
        replay.switch(finding=True)
        replay.rack.switches.save({"set": {PROJECT_MAP: False}})
    else:
        replay.rows[0]["path"], replay.rows[1]["path"] = replay.rows[1]["path"], replay.rows[0]["path"]
    before = replay.stored()
    status = 409 if off == "another repository" else 503
    assert replay.map_op("preview_erase", **chosen(replay, *KINDS["pin"]), status=status)["code"] in ("off", "unplaced")
    assert press(replay, *KINDS["pin"], seen=seen, status=status)["code"] in ("off", "unplaced")
    assert replay.stored() == before


@pytest.mark.parametrize(
    "of",
    [
        ("idea-" + "0" * 12, None, "title"),
        ("$pin", None, "reason"),
        ("$pin", None, "name"),
        ("$pin", "$case", "title"),
        ("$goal", "exclusion-7", "title"),
        ("$foreign", None, "title"),
    ],
)
def test_what_is_not_written_cannot_be_chosen(replay, of):  # noqa: F811
    assert replay.map_op("preview_erase", **chosen(replay, *of), status=422)["code"] == "unknown_ref"


# ── What the erase does not reach ─────────────────────────────────────────────────────────────────────────────────


def test_the_preview_says_what_keeps_the_words(replay):  # noqa: F811
    def has(*of):
        return {each["place"]: each["has"] for each in shown(replay, *of)["left"]}

    assert has(*KINDS["pin"]) == {**dict.fromkeys(erase.MAP_ERASE_LEFT), "label": False, "paths": False, "runs": False}
    assert has(*KINDS["run"])["runs"] and has(*KINDS["answer"])["runs"]


# ── Recall ────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("more", RECALLS)
@pytest.mark.parametrize("when", ["before", "while it scores"])
def test_recall_has_none_of_an_erased_text(either, monkeypatch, more, when):
    """A pane asks by the title. An erase that lands while the answer is made is in the answer as well."""
    replay = either
    asked = {"op": "recall", "text": "second card folded again", "kind": "all", "related": True, **more}
    session = CALLERS["worker"]
    status, text = replay.says(asked, session)
    assert status == 200 and WORDS["second_card"] in text.decode("utf-8")
    if when == "before":
        press(replay, *KINDS["second_card"])
    else:
        scored = recall.recall

        def and_erases(*args):
            found = scored(*args)
            press(replay, *KINDS["second_card"])
            return found

        monkeypatch.setattr(recall, "recall", and_erases)
    status, text = replay.says(asked, session)
    assert (
        status == 200
        and WORDS["second_card"] not in text.decode("utf-8")
        and replay.names["$second_card"] in text.decode("utf-8")
    )


# ── What the operator made of things ──────────────────────────────────────────────────────────────────────────────


def gone(world, ref, field, number):
    """Erase one field as the page does."""
    of = {"ref": ref, "part": None, "rev": None, "field": field}
    seen = world.map_op("preview_erase", **of)
    return world.map_op("erase_text", press=f"press-gone-{number}", **of, key=seen["key"], others=None)


def test_a_dismissed_notice_stays_dismissed_and_a_standing_one_stays(shop):  # noqa: F811
    """Each name of the evidence is made of the words of the result, and the reason of the branch is in the notice."""

    def stands():
        return bones(shop.map_op("revisits"))

    rain = shop.wet("Wax keeps the rain out of it", shop.parked, "in rain")
    _asked, reply = shop.invited()
    shop.dismiss(reply["revisits"]["notices"][0])
    before = stands()
    assert [each["dismissed"] for each in before["notices"]] == [True]
    for number, (ref, field) in enumerate([(rain, "title"), (shop.parked, "title"), (shop.parked, "reason")]):
        gone(shop, ref, field, number)
        assert stands() == before, (ref, field)
    snow = shop.wet("Wax keeps the snow out of it", shop.parked, "in snow")
    before = stands()
    assert [each["dismissed"] for each in before["notices"]] == [False], "something new is still heard"
    gone(shop, snow, "title", 9)
    assert stands() == before


@pytest.mark.parametrize(("action", "standing"), [("confirm", "confirmed"), ("reject", "rejected"), ("hide", "hidden")])
def test_a_corrected_link_stays_corrected(shop, action, standing):  # noqa: F811
    here = {**COLD, "paths": ["src/wax.py"]}
    one, two = (
        shop.write(shop.project, title, scope=here) for title in ("The hinge was made of tape", "A wing was waxed by hand today")
    )

    def links(ref, standing):
        found = shop.map_op("links", record=ref, dismissed=standing in ("hidden", "rejected"))["links"]
        return [each for each in found if each["standing"] == standing and {each["from_id"], each["to_id"]} == {one, two}]

    (row,) = links(one, "suggested")
    event = shop.map_op("correct_link", record=one, link=row["link"], action=action, press="press-link-1", if_event=row["event"])[
        "event"
    ]
    for number, ref in enumerate((one, two)):
        gone(shop, ref, "title", number)
        for each in (one, two):
            (now,) = links(each, standing)
            assert now["event"] == event and not links(each, "suggested"), "by either end"
    shop.map_op("correct_link", record=two, link=now["link"], action="undo", press="press-link-2", if_event=event)
    assert links(one, "suggested") and not links(one, standing), "and the operator can still take it back"


def test_an_approved_text_still_holds_and_is_the_same_version(replay):  # noqa: F811
    """What it rests on, the question and the text itself go one after the other."""
    (before,) = replay.map_op("proposals")["proposals"]
    assert before["broken"] == []
    question = replay.names["$question"]["id"]
    of = [
        (question, "title"),
        ("$result", "title"),
        (question, "test"),
        ("$case", "reason"),
        ("$goal", "title"),
        ("$proposal", "text"),
    ]
    for number, (ref, field) in enumerate(of):
        press(replay, ref, None, field, press=f"press-held-{number}")
        (now,) = replay.map_op("proposals")["proposals"]
        assert bones(now) == bones(before) and now["broken"] == [], (ref, field)
    held = replay.map_op("show_note", proposal=before["proposal"])["proposal"]
    assert (held["version"], held["act"]) == (before["version"], "approve")


def test_an_erased_approval_is_still_followed(noted):  # noqa: F811
    """Its plan step has the words still, and they are its note as before."""
    noted.report("S2", "Ten endings came within a second.", "Push to one phone", plan_step="1.1")
    noted.clock.now += 60
    noted.read(noted.project)
    before, (was,) = bones(noted.map_op("trace_followup")), noted.map_op("proposals")["proposals"]
    assert before["trail"]["work"] and was["there"]
    marker = gone(noted, noted.kept["proposal"], "text", 1)["marker"]
    assert bones(noted.map_op("trace_followup")) == before
    (held,) = noted.map_op("proposals")["proposals"]
    assert held["says"]["text"] == marker and bones(held) == bones(was)


def test_a_plan_step_with_an_erased_title_is_still_the_one_in_the_plan(noted):  # noqa: F811
    """Suggested links look whether the plan still has the step as it was read, and the plan has the words."""
    noted.report("S2", "Ten endings came within a second.", "Push to one phone", plan_step="1.1")
    noted.clock.now += 60
    noted.read(noted.project)
    step = wire.source_id(noted.project, {"kind": "plan_step", "plan": noted.plan, "step": "1.1"})

    def loaded():
        call = MapCall(noted.map, THE_OPERATOR, noted.map.store.opened(noted.project))
        return hints._load(call).items

    before = loaded()
    marker = gone(noted, step, "title", 1)["marker"]
    after = loaded()
    assert step in before and after.keys() == before.keys() and after[step]["title"] == marker


def test_an_erased_approval_is_never_handed_on(rack):  # noqa: F811
    """It still holds, but what is left of it is no text to give a worker."""

    def taken(ref):
        _response, text = rack.rack.call("POST", "/map", {"op": "take_note", "ref": ref}, pane=PANE_OF[WORKER])
        return json.loads(text)

    asked = rack.request("preview_followup", target={"plan": rack.plan, "step": "1.1"})
    said = {"press": "press-note", "key": rack.map_op(**asked, text=OURS)["key"], "text": OURS}
    kept_text = rack.map_op(**{**asked, "op": "approve_text", **said})["proposal"]
    assert taken(kept_text["key"])["text"] == OURS
    gone(rack, kept_text["proposal"], "text", 1)
    (held,) = rack.map_op("proposals")["proposals"]
    assert held["broken"] == [] and taken(held["key"])["text"] is None
    assert taken(kept_text["key"])["code"] == "unknown_ref", "the command of before names a text that is gone"


def test_an_erased_approval_is_still_found_in_its_playbook(board):  # noqa: F811
    drafted(board)
    (book,) = board.trail.follow()["books"]
    (kept_text,) = board.trail.desk.kept.read_as_of(board.trail.desk.boats).own("proposals")
    desk, of = board.trail.desk, {"part": None, "rev": None, "field": "text", "ref": kept_text.said["proposal"]}
    call = MapCall(board.calls.rack, THE_OPERATOR, desk.kept.opened(desk.boats))
    seen = erase.preview(call, of)
    made = erase.erase_text(call, of, None, key=seen.key, press="press-gone-1", asked="a" * 64)
    assert made.marker == desk.kept.read_as_of(desk.boats).own("proposals")[0].said["says"]["text"]
    assert board.trail.follow()["books"] == [book]
    with pytest.raises(AssertionError, match="no longer holds"):
        board.prepare()


def test_a_card_that_was_seen_is_not_shown_again(replay):  # noqa: F811
    digest = replay.map_op("allocate_slots")
    card = digest["entries"][0]["card"]
    replay.map_op("mark_seen", card=card["id"], rev=card["rev"])
    before = bones(replay.map_op("digest"))
    for number, field in enumerate(("title", "how", "decision")):
        press(replay, card["id"], None, field, press=f"press-seen-{number}")
        assert bones(replay.map_op("digest")) == before and bones(replay.map_op("allocate_slots")) == before


# ── What it costs ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_project_with_nothing_erased_asks_the_file_nothing_more(replay, monkeypatch):  # noqa: F811
    replay.heard(CALLERS["operator"])
    asked, execute = [], rack_db._Kept.execute
    monkeypatch.setattr(rack_db._Kept, "execute", lambda conn, sql, *args: asked.append(sql) or execute(conn, sql, *args))
    replay.map_op("select", ref=None, known_at=None)
    replay.map_op("project_direction")
    assert asked and not [sql for sql in asked if "map_eras" in sql]


# ── How a text is known again ─────────────────────────────────────────────────────────────────────────────────────


def cover(*texts, **more):
    made = [erasure_of(text, number=number, at=0, salt="salt") for number, text in enumerate(texts, 1)]
    return Cover([dataclasses.replace(each, hints=frozenset(), row=(), **more) for each in made])


FIRST, SECOND = ("[erased 1970-01-01 00:00 UTC #1]", "[erased 1970-01-01 00:00 UTC #2]")


@pytest.mark.parametrize(
    ("text", "then"),
    [
        ("Wax the third hull", FIRST),
        ("Wax  the\nthird hull", FIRST),
        ("So: Wax the third hull, and dry it.", f"So: {FIRST}, and dry it."),
        ("Wax the third hull Wax the third hull", f"{FIRST} {FIRST}"),
        ("wax the third hull", f"{FIRST[:-1]}.4]"),
        ("Wax the third hulls", None),
        ("Wax the third", None),
        ("", None),
    ],
)
def test_a_text_is_its_words_in_a_row(text, then):
    assert cover("Wax the third hull").text(text) == (text if then is None else then)


def test_a_later_erase_may_have_the_marker_of_an_earlier_one_in_it():
    both = cover("third hull", f"Wax the {FIRST} twice", everywhere=True)
    assert both.text("Wax the third hull twice") == SECOND and both.text("Wax the third hull") == f"Wax the {FIRST}"


def test_a_marker_never_makes_a_field_too_long():
    made = cover("Wax", everywhere=True).text("Wax " + "a" * 195)
    assert made == erased.MAP_ERASED_SHORT + " " + "a" * 195


def test_an_answer_says_of_what_each_part_is():
    """`refs` is where it was erased, and `spared` what the operator left out, whatever else a part names."""
    some = cover("Not now", everywhere=False, refs=frozenset({"idea-" + "1" * 12}), spared=frozenset({"idea-" + "2" * 12}))
    one, two, other = ({"id": f"idea-{each * 12}", "reason": "Not now"} for each in "123")
    reply = some.reply({"rows": [one, two, other], "link": {"ref": two["id"], "of": {"said": "Not now"}}, "said": "Not now"})
    assert [each["reason"] for each in reply["rows"]] == [FIRST, "Not now", "Not now"]
    assert reply["link"]["of"]["said"] == reply["said"] == "Not now"
    assert some.reply({"source": one, "excerpt": {"text": "Not now"}})["excerpt"]["text"] == FIRST


# ── Near copies, and all the other words ──────────────────────────────────────────────────────────────────────────

QUILL = "Marta Quill leaves on Friday"
MARKED = [
    (QUILL, f"{QUILL}."),
    (f"{QUILL}.", QUILL),
    (f"“{QUILL}”", f"({QUILL}?)"),
    (f"- {QUILL}:", f"**{QUILL}** …"),
    (f"_{QUILL}_", f"# {QUILL} —"),
    (f"{QUILL}...", f"`{QUILL}`,"),
    ("Jose\u0301 Quill leaves on Friday", "José Quill leaves on Friday."),
    ("José Quill leaves on Friday", "- Jose\u0301 Quill leaves on Friday"),
    (QUILL, "Marta\u00a0Quill\u2003leaves \u200bon\u3000Friday"),
]


@pytest.mark.parametrize(("text", "copy"), MARKED)
def test_marks_at_its_ends_make_no_other_text(replay, text, copy):  # noqa: F811
    """The same thing and another one have the copy, and a later one is refused."""
    one, two = pinned(replay, 1, title=copy.strip(), detail=text), pinned(replay, 2, detail=f"So: {copy} and the boats stay")
    seen = shown(replay, one["id"], None, "detail")
    assert sorted((each["ref"], each["field"]) for each in seen["places"]) == sorted(
        [(one["id"], "detail"), (one["id"], "title"), (two["id"], "detail")]
    )
    assert press(replay, one["id"], None, "detail", seen=seen)["everywhere"]
    now = replay.map.store.read_as_of(replay.project).items([one["id"], two["id"]])
    assert erased.is_erased(now[one["id"]]["title"]) and erased.is_erased(now[one["id"]]["detail"])
    assert now[two["id"]]["detail"].startswith("So: ") and now[two["id"]]["detail"].endswith("and the boats stay")
    assert "Quill" not in json.dumps(replay.stored(), default=str) and b"Quill" not in on_disk(replay)
    for number, again in enumerate((text, copy.strip()), 3):
        assert pinned(replay, number, title=again, status=400)["code"] == "invalid"
    for name in ("title", "detail"):
        of = chosen(replay, one["id"], None, name)
        assert replay.map_op("preview_erase", **of, status=422)["code"] == "bad_transition", "and nothing is left to erase"


@pytest.mark.parametrize("title", ["Kestrel wax keeps the third hull dry", "“Kestrel wax keeps the third hull dry!”"])
@pytest.mark.parametrize("ends", [". And then it rains.", ": \nAnd then it rains.", "?” And then it rains."])
def test_a_first_line_or_sentence_without_its_marks_is_a_copy(replay, title, ends):  # noqa: F811
    one = pinned(replay, 1, title=title, detail=f"Kestrel wax keeps the third hull dry{ends}")
    press(replay, one["id"], None, "detail")
    assert "estrel" not in json.dumps(replay.stored(), default=str)
    assert pinned(replay, 2, title=title, status=400)["code"] == "invalid"


@pytest.mark.parametrize(
    "cut", ["“Kestrel wax keeps the third hull dry, …”", "* Kestrel wax keeps the third hull dry [...]", "Kestrel wax ke…"]
)
def test_a_beginning_with_other_marks_is_a_copy(replay, cut):  # noqa: F811
    one, two = pinned(replay, 1, detail=f"({WHOLE})"), pinned(replay, 2, title=cut)
    press(replay, one["id"], None, "detail")
    assert erased.is_erased(replay.map.store.read_as_of(replay.project).items([two["id"]])[two["id"]]["title"])


ACCENTED = [
    ("Trần Quỳnhviệt leaves on Friday", "Trần Quỳnhvie\u0323\u0302t leaves on Friday", "Trần Quỳnhviê\u0323t leaves on Friday"),
    ("Kelvinstone leaves on Friday", "\u212aelvinstone leaves on Friday", "“\u212aelvinstone leaves on Friday”"),
    ("Ångströmsen leaves on Friday", "\u212bngströmsen leaves on Friday", "A\u030angstro\u0308msen leaves on Friday."),
    ("한국어 이름 하나", "\u1112\u1161\u11ab국어 이름 하나", "“한\u1100\u116e\u11a8어 이름 하나”"),
    ("ガラスの 船 です", "カ\u3099ラスの 船 です", "“カ\u3099ラスの 船 です”"),
    ("সম\u09df আজ রাতে", "সম\u09af\u09bc আজ রাতে", "“সম\u09af\u09bc আজ রাতে”"),
    ("स\u095eर कल सुबह", "स\u092b\u093cर कल सुबह", "“स\u092b\u093cर कल सुबह”"),
    ("\u0622خر يوم هنا", "\u0627\u0653خر يوم هنا", "“\u0627\u0653خر يوم هنا”"),
]


@pytest.mark.parametrize("ways", [(*each[at:], *each[:at]) for each in ACCENTED for at in range(3)])
def test_each_way_to_write_an_accent_is_found(replay, ways):  # noqa: F811
    """The file looks for a part of a word first, and that may leave no copy out, also one that is composed in part."""
    first, *others = ways
    one = pinned(replay, 1, detail=first)
    rest = [pinned(replay, number, detail=f"So: {text} again") for number, text in enumerate(others, 2)]
    assert press(replay, one["id"], None, "detail")["places"] == 3
    now = replay.map.store.read_as_of(replay.project).items([each["id"] for each in rest])
    assert all(erased.is_erased(each["detail"][4:-6]) for each in now.values())
    assert [pinned(replay, number, title=text, status=400)["code"] for number, text in enumerate(ways, 4)] == ["invalid"] * 3


@pytest.mark.parametrize(
    "ways",
    [
        ("Marta Quill", "marta quill", "MARTA QUILL"),
        ("Élodie Straße leaves", "e\u0301lodie strasse leaves", "ÉLODIE STRASSE LEAVES"),
        ("Марта Йовкова уезжает", "марта йовкова уезжает", "МАРТА И\u0306ОВКОВА УЕЗЖАЕТ"),
        ("Σοφία Ωμέγας φεύγει", "σοφία ωμέγας φεύγει", "ΣΟΦΊΑ \u2126ΜΈΓΑΣ ΦΕΎΓΕΙ"),
        ("Kiss of ﬁre", "kiss of fire", "\u212aI\u017fS OF FIRE"),
    ],
)
def test_other_capitals_make_no_other_text(replay, ways):  # noqa: F811
    """Each way in turn is the erased one. The others are listed like any other copy, and have a marker of their own."""
    for turn in range(3):
        texts = [f"{text} {turn}" for text in (*ways[turn:], *ways[:turn])]
        kept_ideas = [pinned(replay, 10 * turn + number, detail=text) for number, text in enumerate(texts)]
        ids = [each["id"] for each in kept_ideas]
        seen = shown(replay, ids[0], None, "detail")
        assert {each["ref"]: each["whole"] for each in seen["things"]} == dict.fromkeys(ids, True)
        marker = press(replay, ids[0], None, "detail", seen=seen, press=f"press-case-{turn}")["marker"]
        now = replay.map.store.read_as_of(replay.project).items(ids)
        count = len(texts[0].split())
        assert [now[ref]["detail"] for ref in ids] == [marker, *[f"{marker[:-1]}.{count}]"] * 2]
        for number, text in enumerate(texts, 5):
            assert pinned(replay, 10 * turn + number, title=text, status=400)["code"] == "invalid"


def test_a_text_that_begins_with_a_marker_can_be_erased(replay):  # noqa: F811
    one = pinned(replay, 1, detail=QUILL)
    marker = press(replay, one["id"], None, "detail")["marker"]
    two = pinned(replay, 2, detail=f"{marker} And Pat Rowe stays")
    press(replay, two["id"], None, "detail", press="press-erase-2")
    assert "Rowe" not in json.dumps(replay.stored(), default=str)


def test_a_copy_that_is_written_while_the_press_works_is_never_missed(replay, monkeypatch):  # noqa: F811
    """The press reads only the rows that it just found, so what came after that has to stop it."""
    one, renamed, said = pinned(replay, 1, detail=QUILL), erase.renamed, []
    seen = shown(replay, one["id"], None, "detail")

    def and_says_it(*args):
        if not said:
            said.append(pinned(replay, 2, detail=f"So: {QUILL.upper()}"))
        return renamed(*args)

    monkeypatch.setattr(erase, "renamed", and_says_it)
    refused = press(replay, one["id"], None, "detail", seen=seen, status=409)
    assert said and (refused["code"], refused["current"]["places"]) == ("stale_rev", 2)
    assert QUILL in json.dumps(replay.stored(), default=str), "nothing is erased before the operator has seen that"
    assert press(replay, one["id"], None, "detail", press="press-erase-2")["places"] == 2
    assert "quill" not in json.dumps(replay.stored(), default=str).lower()


def test_marks_alone_are_still_a_text():
    marks = cover("?!", everywhere=True)
    assert marks.text("So?!") == f"So{FIRST}" and marks.text("So? Yes!") == "So? Yes!"


def test_two_texts_that_differ_in_marks_still_differ():
    """A comparison of two versions comes out as before."""
    texts = [QUILL, f"{QUILL}.", f"{QUILL}!", f"({QUILL})", f"{QUILL}…", f"{' '.join(QUILL.split()[:4])}…", f"{QUILL}. Or not"]
    erasing = Cover([erasure_of(f"{QUILL}.", number=1, at=0, salt="salt")])
    assert len({erasing.text(each) for each in texts}) == len(texts)


def test_an_erase_of_before_goes_on_as_it_is():
    """A row of an older bridge has the digest with the marks, and says nothing of the text without them."""
    old = ["Marta", "Quill", "leaves", "on", "Friday", "."]
    made = erased.Erasure(1, 0, "salt", erased._digest("salt", old), len(old), erased._opens("salt", old[:2]), True)
    both = Cover([made, *(dataclasses.replace(each, number=2) for each in cover("_Wax the third hull_").erasures)])
    assert both.text(f"So: {QUILL}. And") == f"So: {FIRST} And"
    for other in (f"{QUILL}, and more", f"{QUILL.lower()}."):
        assert both.text(other) == other
    assert both.text("Wax the third hull").startswith(SECOND[:-1])
    assert store._begins_of({"starts": [], "heads": [], "stem": None}) == erased.Begins()


def sized(size, copies, where, text="Marta Quill"):
    """So many copies in a text of exactly this size, and the words that are none of them."""
    words, left = [], size - copies * (len(text) + 1)
    while left > 1:
        words.append(f"w{len(words)}"[: left - 1] if left < 8 else f"w{len(words)}")
        left -= len(words[-1]) + 1
    at = {"start": 0, "middle": len(words) // 2, "end": len(words)}[where]
    made = " ".join([*words[:at], *[text] * copies, *words[at:]])
    return made + "." * (size - len(made)), words


@pytest.mark.parametrize("where", ["start", "middle", "end"])
@pytest.mark.parametrize("limit", [200, 2000, 8000])
def test_every_other_word_stays_and_the_field_fits(limit, where):
    for size in (limit - 40, limit - 21, limit - 1, limit):
        for copies in (1, 2, 7, (limit - 40) // 12):
            text, words = sized(size, copies, where)
            assert len(text) == size
            made = cover("Marta Quill", everywhere=True).text(text)
            assert len(made) <= limit and "Quill" not in made
            marker = FIRST if FIRST in made else erased.MAP_ERASED_SHORT
            assert made == text.replace("Marta Quill", marker), (size, copies)
            assert cover("Marta Quill", "erased", "UTC", everywhere=True).text(made) == made, "no form is erased again"
            assert erased._tokens(made.replace(marker, " ").rstrip("."))[:3] == words[:3]


def test_a_full_field_keeps_its_last_words_in_every_version(replay):  # noqa: F811
    full, _words = sized(191, 1, "start")
    last, body = full[-30:], "x" * 1985
    one = pinned(replay, 1, title=full, detail=f"{body} Marta Quill")
    edit = {"idea": one["id"], "if_rev": one["rev"], "changes": {"title": f"{full} more"}}
    replay.map_op("edit", press="press-fuller", **edit)
    seen = shown(replay, one["id"], None, "title")
    asked = pinned(replay, 2, title="Marta Quill")
    seen = shown(replay, asked["id"], None, "title")
    press(replay, asked["id"], None, "title", seen=seen, others=[one["id"]])
    short = erased.MAP_ERASED_SHORT
    for rev, title in ((one["rev"], full), (None, f"{full} more")):
        item = replay.map.store.read_as_of(replay.project, rev=rev).items([one["id"]])[one["id"]]
        assert item["title"] == title.replace("Marta Quill", short) and last in item["title"]
        assert item["detail"] == f"{body} {short}"
    replay.map_op("select", ref=one["id"], known_at=None)


def test_a_marker_is_never_erased_again_or_taken_for_words(replay):  # noqa: F811
    one, two = pinned(replay, 1, detail=QUILL), pinned(replay, 2, detail="2027")
    marker = press(replay, one["id"], None, "detail")["marker"]
    three = pinned(replay, 3, detail=f"UTC and {marker}")
    for number, ref in enumerate((two["id"], three["id"])):
        seen = shown(replay, ref, None, "detail")
        press(replay, ref, None, "detail", seen=seen, press=f"press-again-{number}")
    assert replay.map.store.read_as_of(replay.project).items([one["id"]])[one["id"]]["detail"] == marker
    for text in (marker, erased.MAP_ERASED_SHORT, f"({erased.MAP_ERASED_SHORT}).", f"“{marker}”"):
        assert erased.is_erased(text)
    for text in ("", "...", "erased", f"{marker} boats", f"{erased.MAP_ERASED_SHORT} x"):
        assert not erased.is_erased(text)


def test_a_cut_text_takes_only_the_word_that_it_was_cut_in(replay):  # noqa: F811
    one = pinned(replay, 1, title="Glue the hull now ple…", detail="Glue the hull now for good")
    press(replay, one["id"], None, "title")
    detail = replay.map.store.read_as_of(replay.project).items([one["id"]])[one["id"]]["detail"]
    assert detail.endswith(" for good") and "Glue" not in detail


@pytest.mark.parametrize(
    "text",
    [
        "Marta Ⓜ\ufe0f Arbat at nine",
        "Ⓐ Ⓑ",
        "ⓐ Ⓑ",
        "شيئًا عن أحمد اليوم",
        "أَحمد يغادر يوم الجمعة",
        "1\ufe0f\u20e3 wax the hull",
        "a \u2260 b and c",
        "\u0149\u0327 \u00df\u0302",
        "a =\u0338 b and c",
    ],
)
def test_a_text_can_always_be_erased_itself(replay, text):  # noqa: F811
    one = pinned(replay, 1, detail=text)
    marker = press(replay, one["id"], None, "detail")["marker"]
    assert replay.map.store.read_as_of(replay.project).items([one["id"]])[one["id"]]["detail"] == marker


@pytest.mark.parametrize(
    ("text", "other"),
    [
        ("सीता कल जाएगी", "सीता कल जाएगा और राम भी"),
        ("राम", "रामायण"),
        ("राम", "राम\u093e और"),
        ("கமல", "கமலா வந்தாள்"),
        ("மலர் கமலி", "மலர் கமலா வந்தாள்"),
        ("มา", "ม\u0e35 นา"),
        ("กา", "กา\u0e48 ดำ"),
        ("کتاب", "کتاب\u200cها را"),
        ("Har", "Har\u00adbour lights"),
        ("e", "e\u0301 alone"),
    ],
)
def test_a_marker_never_begins_or_ends_inside_a_word(replay, text, other):  # noqa: F811
    one, two = pinned(replay, 1, detail=text), pinned(replay, 2, detail=other)
    assert press(replay, one["id"], None, "detail")["places"] == 1
    assert replay.map.store.read_as_of(replay.project).items([two["id"]])[two["id"]]["detail"] == other


def test_every_combining_mark_belongs_to_its_word():
    for char in map(chr, range(sys.maxunicode + 1)):
        if unicodedata.category(char)[0] == "M":
            assert erased._read(f"a{char}b c")[0][0].group() == f"a{char}b", hex(ord(char))
        else:
            assert not unicodedata.combining(char), hex(ord(char))


SOLD = "Marta Quill leaves the harbour on Friday with the old ledger and two boats that Cy had sold to her in May last year"
AFTER_A_CUT = [
    ("Marta Quill leaves the harbour on Friday… Pay Pat Rowe…", " Pay Pat Rowe…"),
    ("Marta Quill leaves the harbour on… Pay Pat Rowe… And Cy…", " Pay Pat Rowe… And Cy…"),
    ("Marta Quill leaves the harbour on Fri... Pay Pat Rowe... And Cy...", " Pay Pat Rowe... And Cy..."),
    (f"{SOLD[:90]}… Pay Pat Rowe… And Cy…", " Pay Pat Rowe… And Cy…"),
    ("Marta Quill leaves the harbour on [...] Pay Pat Rowe [...]", "] Pay Pat Rowe [...]"),
]


@pytest.mark.parametrize(("copy", "rest"), AFTER_A_CUT)
def test_the_words_after_a_cut_copy_stay(replay, copy, rest):  # noqa: F811
    one, two = pinned(replay, 1, detail=SOLD), pinned(replay, 2, detail=copy)
    press(replay, one["id"], None, "detail")
    now = replay.map.store.read_as_of(replay.project).items([two["id"]])[two["id"]]["detail"]
    assert now.endswith(rest) and erased.is_erased(now.removesuffix(rest))
    later = cover(SOLD).text(copy)
    assert later.endswith(rest) and erased.is_erased(later.removesuffix(rest)), "and with digests alone"


@pytest.mark.parametrize("dots", ["…", "..."])
@pytest.mark.parametrize(
    "text", ["Marta Quill leaves the harbour on Friday", "Marta Quill leaves", "“Marta Quill leaves the harbour on Friday.”"]
)
def test_a_copy_that_was_cut_in_its_last_word_is_found(replay, text, dots):  # noqa: F811
    bare = text.strip("“.”")
    one, two = (
        pinned(replay, 1, detail=text, title=f"{bare[:-3]}{dots}"),
        pinned(replay, 2, detail=f"So: {bare[:-3]}{dots} Pay Pat Rowe{dots}"),
    )
    others = [pinned(replay, 3, detail=f"{bare[:-3]}{dots[:-1]} or not"), pinned(replay, 4, detail=f"Marta Quill left{dots}")]
    assert press(replay, one["id"], None, "detail")["places"] == 3
    now = replay.map.store.read_as_of(replay.project).items([each["id"] for each in (one, two, *others)])
    assert erased.is_erased(now[one["id"]]["title"])
    said = now[two["id"]]["detail"]
    assert said.startswith("So: [erased") and said.endswith(f"] Pay Pat Rowe{dots}")
    assert [now[each["id"]]["detail"] for each in others] == [each["detail"] for each in others]


@pytest.mark.parametrize(
    "marker", ["[erased 1970-01-01 00:00 UTC #3]", "[erased 1970-01-01 00:00 UTC #4.9]", erased.MAP_ERASED_SHORT]
)
def test_a_cut_copy_never_goes_over_a_marker_that_it_cannot_have(marker):
    """What was erased is read again with the same erase, and the words around its marker are no copy of it. An earlier marker can be in one."""
    made = erasure_of(SOLD, number=3, at=0, salt="salt")
    for each in (made, made.later()):
        text = f"Marta Quill leaves the harbour on Sunday {marker} Pay Pat Rowe… Then Cy…"
        assert Cover([each]).text(text) == text
    for earlier in (FIRST, erased.MAP_ERASED_SHORT):
        had = erasure_of(SOLD.replace("Friday", earlier), number=3, at=0, salt="salt")
        cut = f"Marta Quill leaves the harbour on {earlier} with the o…"
        assert erased.is_erased(Cover([had]).text(cut))
        assert erased.is_erased(Cover([had.later()]).text(cut)) == (earlier == FIRST), "the short one tells nobody whose it is"


@pytest.mark.parametrize("whole", [SOLD, SOLD.replace("Friday", "Kestrel Wax")])
def test_a_line_with_the_marker_of_an_earlier_erase_is_listed(replay, whole):  # noqa: F811
    """The preview looks with the number that the erase will have, so it lists what the erase then reads as a copy."""
    name = pinned(replay, 1, detail="Kestrel Wax")
    one, cut = (
        pinned(replay, 2, detail=whole),
        pinned(replay, 3, detail="Marta Quill leaves the harbour on Kestrel Wax with the o…"),
    )
    things = [each["ref"] for each in shown(replay, name["id"], None, "detail")["things"] if each["ref"] != name["id"]]
    assert press(replay, name["id"], None, "detail", others=things)["marker"].endswith("#1]")
    seen = shown(replay, one["id"], None, "detail")
    assert {each["ref"] for each in seen["things"]} == {one["id"], cut["id"]}
    press(replay, one["id"], None, "detail", seen=seen, press="press-erase-2")
    assert erased.is_erased(replay.map.store.read_as_of(replay.project).items([cut["id"]])[cut["id"]]["detail"])


@pytest.mark.parametrize("digits", ["9" * 5000, "9" * 10, "3." + "9" * 10, "\u0669" * 5000, "\u0669"])
def test_a_marker_that_somebody_made_up_stops_nothing(digits):
    text = f"Marta Quill leaves the harbour on Sunday [erased 2027-01-02 10:00 UTC #{digits}] Pay Pat…"
    made = erasure_of(SOLD, number=3, at=0, salt="salt")
    assert Cover([made]).text(text) == Cover([made.later()]).text(text) == text
    assert erased.forms_in(text, made) == (False, set())
    assert not erased.is_erased(f"[erased 2027-01-02 10:00 UTC #{digits}]"), "the schema and the page know no such marker either"
    assert erased.is_erased("[erased 2027-01-02 10:00 UTC #" + "9" * 9 + "." + "9" * 9 + "]")


def test_a_row_that_is_longer_than_the_text_is_no_cut_of_it():
    whole = ["marta", "quill", "leaves"]
    assert erased._is_cut_from(["marta", "quill", "lea"], whole) and erased._is_cut_from([*whole, ",", "("], whole)
    for more in ("on", "l"):
        made = erasure_of("Marta Quill leaves", number=1, at=0, salt="salt")
        assert Cover([made]).text(f"Marta Quill leaves {more}…") == f"{FIRST} {more}…"
        assert Cover([made]).text(f"Marta Quill lea {more}…") == f"Marta Quill lea {more}…"


def test_a_cut_copy_of_a_text_with_an_ellipsis_goes_to_its_own_end():
    """Later only the digests are left, and then the first ellipsis that fits is its end: no other word goes."""
    text = "Marta Quill leaves the harbour on… well, Friday with the old ledger and two boats"
    copy = "Marta Quill leaves the harbour on… well, Friday with the o… Pay Pat Rowe…"
    made = erasure_of(text, number=1, at=0, salt="salt")
    assert Cover([made]).text(copy) == f"{FIRST[:-1]}.13] Pay Pat Rowe…"
    assert Cover([made.later()]).text(copy) == f"{FIRST[:-1]}.6] well, Friday with the o… Pay Pat Rowe…"


SCRIPTS = {
    "latin": ((0x41, 0x17F), (0x300, 0x36F)),
    "greek": ((0x386, 0x3FF), (0x1F00, 0x1FFC), (0x300, 0x345)),
    "cyrillic": ((0x400, 0x52F), (0x300, 0x308)),
    "hebrew": ((0x591, 0x5EA),),
    "arabic": ((0x610, 0x6D3),),
    "devanagari": ((0x900, 0x97F),),
    "bengali": ((0x980, 0x9FE),),
    "tamil": ((0xB82, 0xBD7),),
    "sinhala": ((0xD81, 0xDF3),),
    "thai": ((0xE01, 0xE4E),),
    "tibetan": ((0xF40, 0xFBC),),
    "burmese": ((0x1000, 0x109D),),
    "khmer": ((0x1780, 0x17D3),),
    "kana": ((0x3041, 0x30FF),),
    "hangul": ((0xAC00, 0xAC40), (0x1100, 0x1112), (0x1161, 0x1175), (0x11A8, 0x11C2)),
}


def alike(word):
    """Two words are one when this is the same, whatever the map does to find that."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", word).casefold())


@pytest.mark.parametrize("script", SCRIPTS)
def test_every_word_that_is_in_no_copy_stays_in_every_script(replay, script):  # noqa: F811
    """The rule of an erase, with words that differ in one sign: a text is always found itself, in each way to write it, and nothing else goes."""
    some, chars = random.Random(script), [chr(code) for a, b in SCRIPTS[script] for code in range(a, b + 1)]
    letters, marks = ([c for c in chars if unicodedata.category(c)[0] == kind] for kind in "LM")
    words = ["".join([some.choice(letters), *some.choices([*letters, *(marks * 4)], k=2)]) for _ in range(4)]
    words += [f"{word}{some.choice(marks or letters)}" for word in words]
    texts = [" ".join(some.choices(words, k=size)) for size in (1, 2, 2, 3, 4, 5)]
    said = [*texts, *(unicodedata.normalize("NFD", f"{some.choice(words)} {text} {some.choice(words)}") for text in texts)]
    ids = [pinned(replay, number, detail=text)["id"] for number, text in enumerate(said)]
    for number, text in enumerate(texts):
        before = {ref: item["detail"] for ref, item in replay.map.store.read_as_of(replay.project).items(ids).items()}
        if "[erased" in before[ids[number]]:  # an earlier text was in it
            continue
        seen = shown(replay, ids[number], None, "detail")
        press(replay, ids[number], None, "detail", seen=seen, press=f"press-script-{number}")
        now = replay.map.store.read_as_of(replay.project).items(ids)
        row, listed = [alike(word) for word in text.split()], {each["ref"] for each in seen["things"]}
        for ref, old in before.items():
            had, kept, at = old.split(), [], 0
            while at < len(had):
                copy = [alike(word) for word in had[at : at + len(row)]] == row
                assert not copy or ref in listed, (text, old)
                kept += [] if copy else [had[at]]
                at += len(row) if copy else 1
            left = re.sub(r"\[erased [^]]*\]|␡", " ", now[ref]["detail"]).split()
            assert left == re.sub(r"\[erased [^]]*\]|␡", " ", " ".join(kept)).split(), (text, old)


# ── A plain first sentence, and what is left out ──────────────────────────────────────────────────────────────────

PLAIN = f"All tests pass. {WHOLE}"


def test_a_plain_first_sentence_is_erased_where_it_is_listed_and_is_no_rule_for_later(replay):  # noqa: F811
    one, two, three = pinned(replay, 1, detail=PLAIN), *(pinned(replay, each, title="All tests pass") for each in (2, 3))
    seen = shown(replay, one["id"], None, "detail")
    assert {each["ref"]: each["whole"] for each in seen["things"]} == {one["id"]: True, two["id"]: False, three["id"]: False}
    receipt = press(replay, one["id"], None, "detail", seen=seen, others=[two["id"]])
    assert seen["everywhere"] and receipt["everywhere"] and receipt["places"] == 2
    assert pinned(replay, 4, title="All tests pass.")["title"] == "All tests pass."
    now = replay.map.store.read_as_of(replay.project).items([two["id"], three["id"]])
    assert erased.is_erased(now[two["id"]]["title"]) and now[three["id"]]["title"] == "All tests pass"
    answer = replay.map_op("select", ref=three["id"], known_at=None)
    assert "All tests pass" in [each["title"] for each in answer["records"]]
    for number, again in enumerate((PLAIN, f"So: {PLAIN}", f"{PLAIN[:150]}…"), 5):
        assert pinned(replay, number, detail=again, status=400)["code"] == "invalid", "the whole is never taken again"


def test_a_cut_copy_that_was_left_out_keeps_only_its_own_beginning(replay):  # noqa: F811
    words = WHOLE.split()
    one, two = pinned(replay, 1, detail=WHOLE), pinned(replay, 2, title=f"{' '.join(words[:14])}…")
    receipt = press(replay, one["id"], None, "detail", others=[])
    assert receipt["everywhere"]
    answer = replay.map_op("select", ref=two["id"], known_at=None)
    assert two["title"] in [each["title"] for each in answer["records"]]
    edit = {"idea": two["id"], "if_rev": two["rev"], "changes": {"detail": "Beside it"}}
    replay.map_op("edit", press="press-beside-it", **edit)
    assert pinned(replay, 3, title=f"{' '.join(words[:9])}…")
    assert pinned(replay, 4, detail=f"{' '.join(words[:30])}…", status=400)["code"] == "invalid", "a longer one is known"
    assert pinned(replay, 5, detail=WHOLE, status=400)["code"] == "invalid"


def test_a_thing_with_the_whole_text_that_was_left_out_is_as_before(replay):  # noqa: F811
    one, two = pinned(replay, 1, detail=PLAIN), pinned(replay, 2, title="All tests pass", detail=f"So: {PLAIN}")
    seen = shown(replay, one["id"], None, "detail")
    assert all(each["whole"] for each in seen["things"])
    assert press(replay, one["id"], None, "detail", seen=seen, others=[])["everywhere"] is False
    assert pinned(replay, 3, detail=PLAIN)["detail"] == PLAIN
    now = replay.map.store.read_as_of(replay.project).items([two["id"]])[two["id"]]
    assert (now["title"], now["detail"]) == (two["title"], two["detail"])


def test_a_plan_step_with_a_plain_erased_title_is_still_the_one_in_the_plan(noted):  # noqa: F811
    """The plan says it again, and nothing later is hidden because of it. What was erased from the map stays so."""
    noted.report("S2", "Ten endings came within a second.", "Push to one phone", plan_step="1.1")
    noted.clock.now += 60
    noted.read(noted.project)
    step = wire.source_id(noted.project, {"kind": "plan_step", "plan": noted.plan, "step": "1.1"})
    title = noted.map.store.read_as_of(noted.project).items([step])[step]["title"]
    assert erased._words_in(erased._tokens(title)) < erased.KEPT_HEAD_WORDS
    idea_of_it = noted.map_op("pin", press="press-plain", **{**BLANK, "title": "Ask again", "detail": f"{title}. {WHOLE}"})[
        "idea"
    ]
    marker = gone(noted, idea_of_it["id"], "detail", 1)["marker"]
    loaded = hints._load(MapCall(noted.map, THE_OPERATOR, noted.map.store.opened(noted.project))).items
    assert loaded[step]["title"].startswith(marker[:-1] + ".") and erased.is_erased(loaded[step]["title"])


def test_the_refusal_names_the_erase_and_the_page_lets_it_through(replay):  # noqa: F811
    """`ui/src/project-map/client.ts` shows that one sentence and no other text of the bridge."""
    press(replay, *KINDS["pin"])
    one = pinned(replay, 1, detail=QUILL)
    marker = press(replay, one["id"], None, "detail", press="press-erase-2")["marker"]
    refused = pinned(replay, 2, title=QUILL, status=400)["error"]
    when, number = re.fullmatch(r"\[erased (.+) (#2)\]", marker).groups()
    assert f"erased on {when} ({number})" in refused and "Quill" not in refused
    client = (FIXTURE_PATH.parents[3] / "ui/src/project-map/client.ts").read_text(encoding="utf-8")
    (allowed,) = re.findall(r"/(\^a text in this was erased .+\$)/", client)
    assert re.fullmatch(allowed, refused) and not re.fullmatch(allowed, f"{refused} {QUILL}")


# ── The exchange ──────────────────────────────────────────────────────────────────────────────────────────────────


def fixture():
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def check_reply(op, status, reply):
    return erase_routes.OPS[op].check(reply) if status == 200 else erase_routes.check_erase_refusal(reply)


def exchange_of(root):
    """Every step of the fixture, as a store answers it now."""
    desk, steps = Shop(root), []
    desk.now = float(calendar.timegm((2027, 1, 2, 14, 5, 0)))
    desk.asks = MapRoutes(MapRack(desk.kept, LeadRuns(desk.kept.db), desk.plans, lambda: True), log=lambda _line: None)
    desk.kept.salt_of = lambda _project: "5a17" * 8

    def keeps(number, title, **more):
        event = pin(idea(title, **more), press=f"press-keep-{number}", asked=title)
        return desk.kept.append_event(desk.boats, event).item["id"]

    def step(note, asked, status=200, caller=OPERATORS_PAGE):
        answered, reply = desk.asks.answer(asked, lambda: caller)
        assert answered == status, reply
        check_reply(asked["op"], status, copy.deepcopy(reply))
        steps.append({"note": note, "request": asked, "status": status, "reply": json.loads(json.dumps(reply))})
        return reply

    waxed = keeps(1, "Would wax help?", reason="Nobody in the shop has asked for this yet")
    keeps(2, "Would tape help?", detail="Nobody in the shop has asked for this yet, says the shop.")
    of = {"project": desk.boats, "ref": waxed, "part": None, "rev": None, "field": "reason"}
    seen = step("A text that another idea has as well", {"op": "preview_erase", **of})
    third = keeps(3, "Would glue help?", detail="Nobody in the shop has asked for this yet")
    step(
        "Something more has it since",
        {"op": "erase_text", "press": "press-erase-1", **of, "key": seen["key"], "others": None},
        409,
    )
    seen = step("The preview again", {"op": "preview_erase", **of})
    asked = {"op": "erase_text", "press": "press-erase-2", **of, "key": seen["key"], "others": [third]}
    step("One of the two others goes too", asked)
    step("The same press again", asked)
    step("It is erased already", {"op": "preview_erase", **of}, 422)
    step("Another tab is late", {**asked, "press": "press-erase-3"}, 409)
    step("All that has a title", asked := {"op": "preview_erase", **of, "field": "title"})
    title = {**asked, "op": "erase_text", "press": "press-erase-4", "key": steps[-1]["reply"]["key"], "others": None}
    step("Everywhere from now on", title)
    step("Nothing is written there", {"op": "preview_erase", **of, "field": "detail"}, 422)
    session = Caller(not_operator="this needs the operator", pane=True, session="boats-1", lineage="a", directory="/srv/boats")
    step("A session asks", {"op": "preview_erase", **of, "ref": third, "field": "title"}, 403, session)
    return steps


def test_the_exchange_is_what_a_store_answers(tmp_path):
    assert exchange_of(tmp_path) == fixture()["exchange"]


def test_reads_the_exchange():
    for step in fixture()["exchange"]:
        assert erase_routes.check_erase_request(copy.deepcopy(step["request"])) == step["request"]
        assert check_reply(step["request"]["op"], step["status"], copy.deepcopy(step["reply"])) == step["reply"], step["note"]


@pytest.mark.parametrize("case", fixture()["refused"] if FIXTURE_PATH.exists() else [], ids=lambda case: case["why"])
def test_refuses_where_the_browser_does(case):
    step = next(each for each in fixture()["exchange"] if each["note"] == case["step"])
    root = {"it": copy.deepcopy(step[case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    parent[last] = case["value"]
    with pytest.raises(wire.MapInvalid) as refused:
        if case["of"] == "request":
            erase_routes.check_erase_request(root["it"])
        else:
            check_reply(step["request"]["op"], step["status"], root["it"])
    assert str(refused.value).split(" ")[0] == case["refused_at"]
