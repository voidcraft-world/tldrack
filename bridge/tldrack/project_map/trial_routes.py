"""The trial of the map in one project, as its ops: what is asked, what answers it, and the checks of both.

THE WIRE is `schemas/src/map-trial.ts`, which owns every shape and when a page sends what: see the notes there. This is its Python twin.
`schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-trial.json`. What makes a
batch is owned by `trial.py`, what the operator's reading comes to by `metrics.py`, and what was typed after a turn by `reply_sample.py`:
see the notes there.

THE OPERATOR'S ALONE. Which case is read in which view is the comparison itself, and a session that learned of it could no longer be a
fair part of it. So every op takes the decision secret, and no session's pane is answered, whatever else it carries.

TO WITHDRAW WAITS FOR NOTHING: `withdraw_trial` and turning `allow_replies` off work in a project that is off or that moved. With the
whole map off they are refused like every op, and nothing is collected then either.

Only pilot_summary counts the kinds of follow-ups. No reply associates one with a turn.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict
from types import MappingProxyType
from typing import Any, Literal, TypedDict, cast

from tldrack.findings import FINDING_SUBMISSION_ID_RE
from tldrack.project_map import assignment, comparison, metrics, reply_sample, trial, wire
from tldrack.project_map.cards import card_id
from tldrack.project_map.catch_up import Batch
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.run_sources import record_id
from tldrack.turn_witness import RunningTurn

MAP_TRIAL_CHOICES = ("waiting", "answered", "deferred", "stopped")
MAP_TRIAL_LACKS = ("choice", "investigation", "outcome", "own_outcome")
MAP_TRIAL_SINCE = ("gone", "decided", "changed", "asked", "contradicted", "replaced")
MAP_TRIAL_SECONDS_MAX = 86400
MAP_TRIAL_OPENS_MAX = 1000
MAP_TRIAL_OPS: Mapping[str, str] = MappingProxyType(
    {
        "pilot_summary": "operator",
        "compare_briefs": "operator",
        "trial": "operator",
        "begin_trial": "operator",
        "trial_batch": "operator",
        "withdraw_trial": "operator",
        "allow_replies": "operator",
        "record_exposure": "operator",
        "rate_result": "operator",
        "sample_followup": "operator",
    }
)
NOT_A_SESSION = "the trial of a project is the operator's: no session's pane is told"


class TrialRequest(TypedDict):
    op: str
    project: str


class SettingsRequest(TrialRequest, total=False):
    begun: int


class AllowRequest(SettingsRequest):
    on: bool


class CompareRequest(TypedDict):
    op: str
    project: str
    begun: int
    on: bool


class ExposureRequest(TypedDict):
    op: str
    project: str
    begun: int
    press: str
    case: str
    view: str
    seconds: int
    opens: int
    chosen_after: int | None


class RatingRequest(TypedDict):
    op: str
    project: str
    begun: int
    press: str
    record: str
    rating: str | None
    changed: bool | None


class SampleRequest(TypedDict):
    op: str
    project: str
    begun: int


class Rules(TypedDict):
    version: int
    decisions: int
    quiet: int
    views: list[str]
    seconds: int


class Found(TypedDict):
    decisions: int
    quiet: int


class Lack(TypedDict):
    what: str
    have: int
    need: int


class Workers(TypedDict):
    counted: int
    recorded: int


class Case(TypedDict):
    id: str
    rev: int
    counts: bool
    choice: str | None
    investigations: list[list[Any]]
    outcomes: list[list[Any]]
    missing: list[str]
    same_as: str | None


class Place(TypedDict):
    run: str | None
    title: str | None
    step: str | None
    name: str | None
    session: str | None
    at: int


CasePlace = Place | Literal["multiple"]
Places = dict[str, CasePlace]


class Turn(TypedDict):
    case: str
    view: str


class Inventory(TypedDict):
    rev: int
    gap: bool
    found: Found
    missing: list[Lack]
    workers: Workers
    decisions: list[Case]
    left_out: int
    quiet: list[list[Any]]
    reading: list[Turn]


class Since(TypedDict):
    id: str
    what: str
    rev: int | None


class Kept(TypedDict):
    readings: int
    sampled: int
    ratings: int
    drawn: int
    replied: int


class CompareReply(TypedDict):
    ok: bool


class ViewTotals(TypedDict):
    view: str
    replay: bool
    quiet: bool
    assigned: int
    read: int
    seconds: int
    opens: int
    chosen: int
    choice_seconds: int
    matched: int
    matched_seconds: int
    matched_choices: int


class RatingTotals(TypedDict):
    useful: int
    already_answered: int
    too_vague: int
    missed: int
    unrated: int
    changed: int
    answered: int


class ReplyTotals(TypedDict):
    continuation: int
    doubt: int
    correction: int
    direction: int
    unknown: int
    missing: int


class ExposureTotals(TypedDict):
    sized: int
    bytes: int
    lookup: int


class ArmTotals(TypedDict):
    assigned: int
    observed: int
    questions: int
    known: int
    corrected: int
    checked: int
    repeated: int
    timed: int
    seconds: int
    reviews: int
    priced: int
    micro_usd: int
    problems: int
    exposure: ExposureTotals | None
    missing: int


class Difference(TypedDict):
    points: int
    low: int
    high: int
    runs: int
    usable: int
    least: int | None
    most: int | None


class SummaryReply(TypedDict):
    project: wire.ProjectRef
    begun: int
    reviewed: int
    repeats: int
    other: int
    over: int
    views: list[ViewTotals]
    ratings: RatingTotals
    replies: ReplyTotals
    findings_on: bool
    reviews_on: bool
    no_match: int
    failed: int
    brief: ArmTotals
    excerpt: ArmTotals
    difference: Difference | None


class TrialReply(TypedDict):
    places: Places
    project: wire.ProjectRef
    begun: int
    began_rev: int | None
    rules: Rules | None
    batch: Inventory | None
    replies_since: int | None
    comparing: bool
    kept: Kept


class BatchReply(TypedDict):
    places: Places
    project: wire.ProjectRef
    begun: int
    began_rev: int
    rules: Rules
    ready: bool
    inventory: Inventory
    later: list[Since]


class WithdrawnReply(TypedDict):
    ok: bool
    begun: int


class AllowReply(TypedDict):
    ok: bool
    since: int | None


class ExposureReply(TypedDict):
    ok: bool
    case: str
    place: int
    sampled: bool
    replayed: bool


class RatingReply(TypedDict):
    ok: bool
    record: str
    replayed: bool


class SampleReply(TypedDict):
    ok: bool
    coverage: wire.Coverage
    drawn: int
    new_replies: int


_fields, _match, _whole, _bool, _one_of = wire._fields, wire._match, wire._whole, wire._bool, wire._one_of
_count, _ok, _object, _items, _distinct = wire._count, wire._ok, wire._object, wire._items, wire._distinct


# ── A request ─────────────────────────────────────────────────────────────────────────────────────────────────────

_REQUESTS: Mapping[str, type] = MappingProxyType(
    {
        "compare_briefs": CompareRequest,
        "pilot_summary": SampleRequest,
        "begin_trial": SettingsRequest,
        "trial_batch": SettingsRequest,
        "withdraw_trial": SettingsRequest,
        "allow_replies": AllowRequest,
        "record_exposure": ExposureRequest,
        "rate_result": RatingRequest,
        "sample_followup": SampleRequest,
    }
)


def check_trial_request(value: object) -> Mapping[str, Any]:
    at = "request"
    said = _object(at, value)
    op = _one_of(f"{at}.op", said.get("op"), tuple(MAP_TRIAL_OPS))
    shape = _REQUESTS.get(op, TrialRequest)
    asked = _fields(at, said, shape, ("begun",) if shape in (SettingsRequest, AllowRequest) else ())
    _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    if op in ("allow_replies", "compare_briefs"):
        _bool(f"{at}.on", asked["on"])
    if "begun" in asked:
        _whole(f"{at}.begun", asked["begun"], 0 if op == "begin_trial" else 1, wire.MAP_REV_MAX)
    if "press" in asked:
        _match(f"{at}.press", asked["press"], FINDING_SUBMISSION_ID_RE)
    if op == "record_exposure":
        _match(f"{at}.case", asked["case"], wire.MAP_RECORD_ID_RE)
        _one_of(f"{at}.view", asked["view"], trial.VIEWS)
        _whole(f"{at}.seconds", asked["seconds"], 0, MAP_TRIAL_SECONDS_MAX)
        _whole(f"{at}.opens", asked["opens"], 0, MAP_TRIAL_OPENS_MAX)
        if asked["chosen_after"] is not None:
            _whole(f"{at}.chosen_after", asked["chosen_after"], 0, MAP_TRIAL_SECONDS_MAX)
            if asked["chosen_after"] > asked["seconds"]:
                raise wire.MapInvalid(f"{at}.chosen_after", "is within the reading")
    if op == "rate_result":
        _match(f"{at}.record", asked["record"], wire.MAP_RECORD_ID_RE)
        if asked["rating"] is not None:
            _one_of(f"{at}.rating", asked["rating"], metrics.RATINGS)
        if asked["changed"] is not None:
            _bool(f"{at}.changed", asked["changed"])
    return asked


# ── The replies ───────────────────────────────────────────────────────────────────────────────────────────────────


def check_compare_reply(value: object) -> CompareReply:
    reply = _fields("reply", value, CompareReply)
    _ok(reply)
    return cast(CompareReply, reply)


def check_summary_reply(value: object) -> SummaryReply:
    reply = _fields("reply", value, SummaryReply)
    wire.check_project(reply["project"], "reply.project")
    _whole("reply.begun", reply["begun"], 1, wire.MAP_REV_MAX)
    for name in ("reviews_on", "findings_on"):
        _bool(f"reply.{name}", reply[name])
    for name in ("reviewed", "repeats", "other", "over", "no_match", "failed"):
        _count(f"reply.{name}", reply[name])
    for name, shape in (("brief", ArmTotals), ("excerpt", ArmTotals), ("ratings", RatingTotals), ("replies", ReplyTotals)):
        group = _fields(f"reply.{name}", reply[name], shape)
        for key, count in group.items():
            if key != "exposure":
                _count(f"reply.{name}.{key}", count)
    for side in assignment.SIDES:
        arm = reply[side]
        if (
            arm["missing"] + arm["known"] != arm["assigned"]
            or not arm["corrected"] <= arm["known"] <= arm["observed"] <= arm["assigned"]
        ):
            raise wire.MapInvalid(f"reply.{side}.known", "counts only observed outcomes")
        if arm["exposure"] is not None:
            path = f"reply.{side}.exposure"
            exposure = _fields(path, arm["exposure"], ExposureTotals)
            for key, count in exposure.items():
                _count(f"{path}.{key}", count)
            if max(exposure["sized"], exposure["lookup"]) > arm["assigned"]:
                raise wire.MapInvalid(path, "counts steps once")
    for at, item in _items("reply.views", reply["views"], most=len(trial.VIEWS) * 4):
        row = _fields(at, item, ViewTotals)
        _one_of(f"{at}.view", row["view"], trial.VIEWS)
        for key in ("replay", "quiet"):
            _bool(f"{at}.{key}", row[key])
        for key in row.keys() - {"view", "replay", "quiet"}:
            _count(f"{at}.{key}", row[key])
        if not row["matched_choices"] <= row["matched"] <= row["read"] <= row["assigned"] or row["chosen"] > row["read"]:
            raise wire.MapInvalid(f"{at}.read", "counts only assigned readings")
    if (reply["difference"] is not None) != bool(reply["brief"]["known"] and reply["excerpt"]["known"]):
        raise wire.MapInvalid("reply.difference", "needs two denominators")
    if reply["difference"] is not None:
        diff = _fields("reply.difference", reply["difference"], Difference)
        for key in ("runs", "usable"):
            _count(f"reply.difference.{key}", diff[key])
        for key in ("points", "low", "high", "least", "most"):
            if key in ("least", "most") and diff[key] is None:
                continue
            _whole(f"reply.difference.{key}", diff[key], -10000, 10000)
        if not diff["low"] <= diff["points"] <= diff["high"] or diff["usable"] > diff["runs"]:
            raise wire.MapInvalid("reply.difference", "has ordered bounds and at most one omission per run")
    return cast(SummaryReply, reply)


def check_trial_reply(value: object) -> TrialReply:
    reply = _fields("reply", value, TrialReply)
    _places(reply["places"])
    wire.check_project(reply["project"], "reply.project")
    _count("reply.begun", reply["begun"])
    if reply["began_rev"] is not None:
        _count("reply.began_rev", reply["began_rev"])
    if reply["rules"] is not None:
        _rules("reply.rules", reply["rules"])
    if reply["batch"] is not None:
        _inventory("reply.batch", reply["batch"])
    if reply["replies_since"] is not None:
        _count("reply.replies_since", reply["replies_since"])
    _bool("reply.comparing", reply["comparing"])
    kept = _fields("reply.kept", reply["kept"], Kept)
    for name in Kept.__annotations__:
        _count(f"reply.kept.{name}", kept[name])
    if (reply["rules"] is None) != (reply["began_rev"] is None):
        raise wire.MapInvalid("reply.began_rev", "is there while a trial is on")
    if reply["rules"] is not None and reply["begun"] == 0:
        raise wire.MapInvalid("reply.begun", "counts the trial that is on")
    if reply["rules"] is None and (
        reply["comparing"] or reply["batch"] is not None or reply["replies_since"] is not None or any(kept.values())
    ):
        raise wire.MapInvalid("reply.rules", "are there when anything is kept")
    if kept["sampled"] > kept["readings"]:
        raise wire.MapInvalid("reply.kept.sampled", "are some of the readings")
    if kept["replied"] > kept["drawn"]:
        raise wire.MapInvalid("reply.kept.replied", "are some of those that were drawn")
    return cast(TrialReply, reply)


def check_batch_reply(value: object) -> BatchReply:
    reply = _fields("reply", value, BatchReply)
    _places(reply["places"])
    wire.check_project(reply["project"], "reply.project")
    _whole("reply.begun", reply["begun"], 1, wire.MAP_REV_MAX)
    _count("reply.began_rev", reply["began_rev"])
    _rules("reply.rules", reply["rules"])
    _bool("reply.ready", reply["ready"])
    inventory = _inventory("reply.inventory", reply["inventory"])
    for at, item in _items("reply.later", reply["later"]):
        since = _fields(at, item, Since)
        _match(f"{at}.id", since["id"], wire.MAP_RECORD_ID_RE)
        _one_of(f"{at}.what", since["what"], MAP_TRIAL_SINCE)
        if since["rev"] is not None:
            _count(f"{at}.rev", since["rev"])
    if reply["ready"] == bool(inventory["missing"]):
        raise wire.MapInvalid("reply.ready", "says that nothing is missing")
    if reply["ready"] != bool(inventory["reading"]):
        raise wire.MapInvalid("reply.inventory.reading", "is there once there is a batch")
    return cast(BatchReply, reply)


def _rules(at: str, value: object) -> None:
    rules = _fields(at, value, Rules)
    for name in ("version", "decisions", "quiet", "seconds"):
        _whole(f"{at}.{name}", rules[name], 1, wire.MAP_REV_MAX)
    for place, view in _items(f"{at}.views", rules["views"], least=1):
        _one_of(place, view, trial.VIEWS)


def _inventory(at: str, value: object) -> Inventory:
    found = _fields(at, value, Inventory)
    _count(f"{at}.rev", found["rev"])
    _bool(f"{at}.gap", found["gap"])
    for name, shape in (("found", Found), ("workers", Workers)):
        counts = _fields(f"{at}.{name}", found[name], shape)
        for each in shape.__annotations__:
            _count(f"{at}.{name}.{each}", counts[each])
    for place, item in _items(f"{at}.missing", found["missing"]):
        lack = _fields(place, item, Lack)
        _one_of(f"{place}.what", lack["what"], tuple(Found.__annotations__))
        _count(f"{place}.have", lack["have"])
        _count(f"{place}.need", lack["need"])
    for place, item in _items(f"{at}.decisions", found["decisions"]):
        _case(place, item)
    _count(f"{at}.left_out", found["left_out"])
    _pins(f"{at}.quiet", found["quiet"])
    for place, item in _items(f"{at}.reading", found["reading"]):
        turn = _fields(place, item, Turn)
        _match(f"{place}.case", turn["case"], wire.MAP_RECORD_ID_RE)
        _one_of(f"{place}.view", turn["view"], trial.VIEWS)
    _distinct(f"{at}.reading", [turn["case"] for turn in found["reading"]])
    return cast(Inventory, found)


def _places(value: object) -> None:
    for ref, item in _object("reply.places", value).items():
        _match("reply.places", ref, wire.MAP_RECORD_ID_RE)
        if item != "multiple":
            _place(f"reply.places.{ref}", item)


def _place(at: str, value: object) -> None:
    here = _fields(at, value, Place)
    wire._at(f"{at}.at", here["at"])
    for key, pattern in (("run", wire.RUN_ID_RE), ("step", wire.STEP_ID_RE)):
        if here[key] is not None:
            _match(f"{at}.{key}", here[key], pattern)
    for key in ("title", "name", "session"):
        if here[key] is not None:
            wire._line(f"{at}.{key}", here[key], wire.MAP_LINE_MAX)
    if (here["step"] is None) != (here["name"] is None) or (
        here["run"] is None and (here["title"] or here["step"] or not here["session"])
    ):
        raise wire.MapInvalid(at, "names a run or session and keeps a step with its run")


def _case(at: str, value: object) -> None:
    case = _fields(at, value, Case)
    _match(f"{at}.id", case["id"], wire.MAP_RECORD_ID_RE)
    _count(f"{at}.rev", case["rev"])
    _bool(f"{at}.counts", case["counts"])
    if case["choice"] is not None:
        _one_of(f"{at}.choice", case["choice"], MAP_TRIAL_CHOICES)
    _pins(f"{at}.investigations", case["investigations"])
    _pins(f"{at}.outcomes", case["outcomes"])
    for place, lack in _items(f"{at}.missing", case["missing"]):
        _one_of(place, lack, MAP_TRIAL_LACKS)
    if case["same_as"] is not None:
        _match(f"{at}.same_as", case["same_as"], wire.MAP_RECORD_ID_RE)
    if case["counts"] != (not case["missing"] and case["same_as"] is None):
        raise wire.MapInvalid(f"{at}.counts", "is so when nothing is missing and it is no repeat")


def _pins(at: str, value: object) -> None:
    """Records at the revision that was read."""
    for place, pin in _items(at, value):
        _items(place, pin, least=2, most=2)
        _match(f"{place}.0", pin[0], wire.MAP_RECORD_ID_RE)
        _count(f"{place}.1", pin[1])


def check_withdrawn_reply(value: object) -> WithdrawnReply:
    reply = _fields("reply", value, WithdrawnReply)
    _ok(reply)
    _count("reply.begun", reply["begun"])
    return cast(WithdrawnReply, reply)


def check_allow_reply(value: object) -> AllowReply:
    reply = _fields("reply", value, AllowReply)
    _ok(reply)
    if reply["since"] is not None:
        _count("reply.since", reply["since"])
    return cast(AllowReply, reply)


def check_exposure_reply(value: object) -> ExposureReply:
    reply = _fields("reply", value, ExposureReply)
    _ok(reply)
    _match("reply.case", reply["case"], wire.MAP_RECORD_ID_RE)
    _whole("reply.place", reply["place"], 1, wire.MAP_REV_MAX)
    _bool("reply.sampled", reply["sampled"])
    _bool("reply.replayed", reply["replayed"])
    if reply["sampled"] and reply["place"] != 1:
        raise wire.MapInvalid("reply.sampled", "is the first reading of a case")
    return cast(ExposureReply, reply)


def check_rating_reply(value: object) -> RatingReply:
    reply = _fields("reply", value, RatingReply)
    _ok(reply)
    _match("reply.record", reply["record"], wire.MAP_RECORD_ID_RE)
    _bool("reply.replayed", reply["replayed"])
    return cast(RatingReply, reply)


def check_sample_reply(value: object) -> SampleReply:
    reply = _fields("reply", value, SampleReply)
    _ok(reply)
    wire._coverage("reply.coverage", reply["coverage"])
    _count("reply.drawn", reply["drawn"])
    _count("reply.new_replies", reply["new_replies"])
    return cast(SampleReply, reply)


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _trial(call: MapCall, _asked: TrialRequest) -> TrialReply:
    """The trial as it is kept. It reads no run, so a page may ask it to draw itself."""
    store, project = call.rack.store, call.project.id
    reply_sample.drop_what_is_gone(call)
    with store.db.read() as conn:
        conn.execute("BEGIN")  # all of it at one moment: a trial that is withdrawn meanwhile is whole or gone
        pilot = trial.pilot_in(conn, project)
        begun = trial.begun_in(conn, project)
        comparing = assignment.comparing_in(conn, project)
        consent = reply_sample.consent_in(conn, project)
        readings, ratings = metrics.readings_in(conn, project), metrics.ratings_in(conn, project)
        drawn = reply_sample.follow_ups_in(conn, project)
        conn.execute("COMMIT")
    return {
        "project": call.project.wire(),
        "begun": begun,
        "began_rev": pilot.began_rev if pilot is not None else None,
        "rules": cast(Rules, dict(pilot.rules)) if pilot is not None else None,
        "batch": _listed(pilot.batch) if pilot is not None and pilot.batch is not None else None,
        "places": _case_places(call, pilot.batch if pilot else None),
        "replies_since": consent.since if consent is not None else None,
        "comparing": comparing,
        "kept": {
            "readings": len(readings),
            "sampled": sum(each.sampled for each in readings),
            "ratings": len(ratings),
            "drawn": len(drawn),
            "replied": sum(each.kind is not None for each in drawn),
        },
    }


def _begin_trial(call: MapCall, asked: SettingsRequest) -> BatchReply:
    return _batch_reply(call, trial.begin_pilot(call, begun=asked.get("begun")))


def _trial_batch(call: MapCall, asked: SettingsRequest) -> BatchReply:
    return _batch_reply(call, trial.batch_ready(call, begun=asked.get("begun")))


def _batch_reply(call: MapCall, answer: Mapping[str, Any]) -> BatchReply:
    rules = cast(Rules, {**answer["rules"], "views": list(answer["rules"]["views"])})
    said = {
        **answer,
        "rules": rules,
        "inventory": _listed(answer["inventory"]),
        "places": _case_places(call, answer["inventory"]),
    }
    return cast(BatchReply, {"project": call.project.wire(), **said})


def _listed(inventory: Mapping[str, Any]) -> Inventory:
    """An inventory that is no batch yet has no order of reading."""
    return cast(Inventory, {"reading": [], **inventory})


def _case_places(call: MapCall, inventory: Mapping[str, Any] | None) -> Places:
    """Only the reply gets names. Resolve them in the current project projection even for an old draw."""
    if not inventory or not inventory.get("reading"):
        return {}
    batch = Batch(call, call.rack.store.read_as_of(call.project.id))
    outcomes = {row["id"]: row["outcomes"] for row in inventory.get("decisions", [])}
    places: Places = {}
    for turn in inventory["reading"]:
        ref = turn["case"]
        here: CasePlace | None = _case_place(batch, ref)
        if not here and ref in outcomes and ref in batch.items and not batch.items[ref].get("origin"):
            here = _outcome_place(batch, outcomes[ref])
        if here:
            places[ref] = here
    call.check_on()
    return places


def _outcome_place(batch: Batch, outcomes: list[list[Any]]) -> CasePlace | None:
    """Every visible result pinned in the draw must lead to the same step. A later result cannot locate an old case."""
    place = None
    for ref, _ in outcomes:
        if ref not in batch.items:
            continue
        here = _case_place(batch, ref)
        if not here or not here["step"]:
            return None
        if place and (place["run"], place["step"]) != (here["run"], here["step"]):
            return "multiple"
        place = here
    return place


def _case_place(batch: Batch, ref: str) -> Place | None:
    """Use the source of the work, never a question, card or idea title. Only a run and a step can supply titles."""
    items = batch.items
    record = items.get(ref)
    if not record:
        return None
    origin = items.get(record.get("origin") or "", {})
    locator = origin.get("locator", {})
    if locator.get("kind") == "turn":
        record = items.get(card_id(batch.project, RunningTurn(locator["conversation"], locator["turn"])), record)
    elif locator.get("kind") == "decision":
        record = items.get(record_id("decision", batch.project, locator["decision"]), record)

    # A card may cite another worker's step. Only its own worker can locate it there.
    card = record.get("card")
    refs = [record["origin"]] if record.get("origin") else record["evidence"]
    if card:
        refs = refs[1:2]
    for source in refs:
        where = items.get(source, {}).get("locator", {})
        if "run" not in where:
            continue
        run, step = where["run"], where.get("step")
        whole = items.get(wire.source_id(batch.project, {"kind": "run", "run": run}), {})
        part = items.get(batch.lines.get(source, ""), {})
        close = items.get(record_id("result", batch.project, run, step), {}) if step else {}
        if card and close.get("actor", {}).get("lineage") != record["actor"].get("lineage"):
            continue
        at = next(
            value
            for value in (close.get("effective_at"), origin.get("effective_at"), record["effective_at"], record["observed_at"])
            if value is not None
        )
        return Place(
            run=run,
            title=whole.get("title"),
            step=step,
            name=part.get("title", step),
            session=close.get("actor", {}).get("name"),
            at=at,
        )
    if card and record["actor"]["kind"] == "session":
        return Place(
            run=None,
            title=None,
            step=None,
            name=None,
            session=record["actor"]["name"],
            at=record["effective_at"] if record["effective_at"] is not None else record["observed_at"],
        )
    return None


def _withdraw_trial(call: MapCall, asked: SettingsRequest) -> WithdrawnReply:
    store, project = call.rack.store, asked["project"]
    trial.withdraw_pilot(store, project, begun=asked.get("begun"))
    with store.db.read() as conn:
        return {"ok": True, "begun": trial.begun_in(conn, project)}


def _allow_replies(call: MapCall, asked: AllowRequest) -> AllowReply:
    store, project = call.rack.store, asked["project"]
    if not asked["on"]:
        reply_sample.forbid_replies(store, project, begun=asked.get("begun"))
        return {"ok": True, "since": None}
    return {"ok": True, "since": reply_sample.allow_replies(store, store.opened(project).id, begun=asked.get("begun")).since}


def _summary(call: MapCall, asked: SampleRequest) -> Mapping[str, Any]:
    return comparison.pilot_summary(call, asked["begun"])


def _compare(call: MapCall, asked: CompareRequest) -> CompareReply:
    store, project = call.rack.store, asked["project"]
    if asked["on"]:
        assignment.compare_briefs(store, store.opened(project).id, begun=asked["begun"])
    else:
        assignment.stop_comparing(store, project, begun=asked["begun"])
    return {"ok": True}


def _record_exposure(call: MapCall, asked: ExposureRequest) -> ExposureReply:
    kept, replayed = metrics.record_exposure(call, asked)
    return {"ok": True, "case": kept.record, "place": kept.place, "sampled": kept.sampled, "replayed": replayed}


def _rate_result(call: MapCall, asked: RatingRequest) -> RatingReply:
    return {"ok": True, "record": asked["record"], "replayed": metrics.rate_result(call, asked)}


def _sample_followup(call: MapCall, asked: SampleRequest) -> SampleReply:
    return cast(SampleReply, {"ok": True, **asdict(reply_sample.sample_followup(call, asked["begun"]))})


_ANSWERS: Mapping[str, tuple[Callable[[MapCall, Any], object], Callable[[object], object]]] = MappingProxyType(
    {
        "pilot_summary": (_summary, check_summary_reply),
        "compare_briefs": (_compare, check_compare_reply),
        "trial": (_trial, check_trial_reply),
        "begin_trial": (_begin_trial, check_batch_reply),
        "trial_batch": (_trial_batch, check_batch_reply),
        "withdraw_trial": (_withdraw_trial, check_withdrawn_reply),
        "allow_replies": (_allow_replies, check_allow_reply),
        "record_exposure": (_record_exposure, check_exposure_reply),
        "rate_result": (_rate_result, check_rating_reply),
        "sample_followup": (_sample_followup, check_sample_reply),
    }
)
#: What takes something back is of no open project (module note), so each asks itself what it needs.
_UNSCOPED = ("withdraw_trial", "allow_replies", "compare_briefs")
OPS: Mapping[str, Op] = MappingProxyType(
    {
        name: Op(
            MAP_TRIAL_OPS[name], check_trial_request, for_no_session(answer, NOT_A_SESSION), check, scoped=name not in _UNSCOPED
        )
        for name, (answer, check) in _ANSWERS.items()
    }
)
