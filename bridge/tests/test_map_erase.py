"""One text of the map, erased in every version (`project_map/erase.py`, `erased.py`, `erase_routes.py` and `MapStore.erase_text`).

The rack is the one of `test_map_boundaries.py`, where each private text has a word that is in no other. Each kind of text is erased over HTTP.
Then every op is asked by every caller, now and at each earlier moment, and the bytes of the file are looked through. The exchange that the
browser reads too is at the end. Every name is invented."""

import calendar
import copy
import dataclasses
import json
import re
import resource
import sqlite3
import subprocess
import sys
import threading
import time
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
    "asked": "Which paper?",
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
    """What every op tells the operator but for the words. A search finds the words, so it is not asked."""
    asked = [each for each in REPLAY["reads"] if each["op"] not in ("search", "recall", "near")]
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
    "other capitals": ("Kestrel leaves the harbour on Friday", "kestrel leaves the harbour on friday"),
    "an accent in two characters": ("The café keeps the third hull", "The cafe\u0301 keeps the third hull"),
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


@pytest.mark.parametrize("left_out", [False, True])
def test_a_common_first_sentence_reaches_others_until_it_is_left_out(replay, left_out):  # noqa: F811
    """It is listed, so the operator can keep it. Then the map knows the erased text only where it was."""
    common = "All tests pass."
    text = f"{common} Kestrel leaves the harbour on Friday."
    one, two = pinned(replay, 1, detail=text), pinned(replay, 2, title=common)
    seen = shown(replay, one["id"], None, "detail")
    assert [(each["ref"], each["own"]) for each in seen["things"]] == [(one["id"], True), (two["id"], False)]
    receipt = press(replay, one["id"], None, "detail", seen=seen, others=[] if left_out else None)
    title = replay.map.store.read_as_of(replay.project).items([two["id"]])[two["id"]]["title"]
    assert receipt["everywhere"] != left_out and (title == common) == left_out
    for number, again in enumerate((common, text), 3):
        kept = pinned(replay, number, title=again, status=200 if left_out else 400)
        assert kept["title"] == again if left_out else receipt["marker"][8:24] in kept["error"], "it says when"


def test_words_of_an_older_version_are_found_from_a_new_pin(replay):  # noqa: F811
    """What the guide tells an operator to do when no page offers that version."""
    words = "Kestrel sold the harbour shed"
    old = pinned(replay, 1, detail=words)
    replay.map_op("edit", press="press-edit", idea=old["id"], if_rev=old["rev"], changes={"detail": "Somebody"})
    again = pinned(replay, 2, detail=words)
    seen = shown(replay, again["id"], None, "detail")
    assert {(each["ref"], each["own"]) for each in seen["things"]} == {(again["id"], True), (old["id"], False)}
    press(replay, again["id"], None, "detail", seen=seen)
    assert words.encode() not in on_disk(replay)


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
        ("wax the third hull", None),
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
    assert len(made) == 200 and made.startswith(FIRST) and made.endswith("…")


def test_an_answer_says_of_what_each_part_is():
    """`refs` is where it was erased, and `spared` what the operator left out, whatever else a part names."""
    some = cover("Not now", everywhere=False, refs=frozenset({"idea-" + "1" * 12}), spared=frozenset({"idea-" + "2" * 12}))
    one, two, other = ({"id": f"idea-{each * 12}", "reason": "Not now"} for each in "123")
    reply = some.reply({"rows": [one, two, other], "link": {"ref": two["id"], "of": {"said": "Not now"}}, "said": "Not now"})
    assert [each["reason"] for each in reply["rows"]] == [FIRST, "Not now", "Not now"]
    assert reply["link"]["of"]["said"] == reply["said"] == "Not now"
    assert some.reply({"source": one, "excerpt": {"text": "Not now"}})["excerpt"]["text"] == FIRST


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
