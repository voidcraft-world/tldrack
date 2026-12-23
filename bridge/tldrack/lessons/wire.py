"""The packet of one run, the reflector's answer to it and the lesson in that answer: their shapes, checked.

THE WIRE is `schemas/src/lessons.ts`, which owns every shape, bound and rule: see the notes there. This is its Python
twin. `schemas/tests/twins.test.ts` pins the constants and the fields, and both languages replay
`schemas/tests/fixtures/lesson-drafts.json`, down to the place each refusal names.

Each `check_…` takes any JSON value and gives it back typed, unchanged, or raises `LessonInvalid`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, TypedDict, cast

from tldrack.findings import compact_json, utf8_bytes
from tldrack.lead.runs import KINDS, RUN_ID_RE, STATES, STEP_ID_RE
from tldrack.review_wire import REVIEW_DIGEST_RE, digest_of
from tldrack.shared_memory import MEMORY_REV_MAX

LESSON_PACKET_MAX_BYTES = 256 * 1024
LESSON_TITLE_MAX = 200
LESSON_TRIED_MAX = 40
LESSON_CITED_MAX = 8
LESSON_TEXT_MAX = 1000
LESSON_DRAFT_MAX = 400
LESSON_PATHS_MAX = 6
LESSON_PATH_MAX = 200
LESSON_TERMS_MAX = 8
LESSON_TERM_MAX = 60

LESSON_REPOSITORY_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{8}")
LESSON_ID_RE = re.compile(r"L-[0-9a-f]{8}")
LESSON_EVIDENCE_ID_RE = re.compile(r"e[1-9][0-9]{0,3}")
LESSON_LINE_RE = re.compile(r"[^\x00-\x1f\x7f-\x9f\u2028\u2029\ufeff]+")
LESSON_PATH_RE = re.compile(r"(?!~|[A-Za-z]:)(?!.*\\)(?!(?:.*/)?\.{0,2}(?:/|$)).+")

LESSON_EVIDENCE_KINDS = ("brief", "question", "answer", "decision", "tell", "event", "ci", "pr", "report")
LESSON_OMISSION_REASONS = ("missing", "truncated", "too_large", "secret", "unreadable")
LESSON_VERDICTS = ("helped", "hurt", "no_effect", "confounded")
LESSON_CONFIDENCES = ("high", "medium", "low")
LESSON_OUTCOMES = ("lesson", "same_as", "none")

#: What the wire calls blank.
_BLANK = " \t\r\n"


# ── The shapes ────────────────────────────────────────────────────────────────────────────────────────────────────


class Step(TypedDict):
    id: str
    title: str
    kind: str
    state: str


class Evidence(TypedDict):
    id: str
    kind: str
    step: str | None
    at: int
    text: str
    digest: str


class Omission(TypedDict):
    kind: str
    step: str | None
    reason: str


class Known(TypedDict):
    id: str
    cue: str
    lesson: str


class Packet(TypedDict):
    run: str
    repository: str
    steps: list[Step]
    evidence: list[Evidence]
    omissions: list[Omission]
    known: list[Known]


class Tried(TypedDict):
    what: str
    verdict: str
    why: str
    evidence: list[str]


class Scope(TypedDict):
    paths: list[str]
    terms: list[str]


class Lesson(TypedDict):
    cue: str
    lesson: str
    evidence: list[str]
    confidence: str
    why: str
    scope: Scope


class NoLesson(TypedDict):
    reason: str


class Answer(TypedDict, total=False):
    """`tried`, and exactly one of the other three."""

    tried: list[Tried]
    lesson: Lesson
    same_as: str
    none: NoLesson


class LessonInvalid(ValueError):
    """Not what the wire takes. `at` is the place, such as `answer.lesson.cue`. The message adds the rule, and never
    quotes the value: it is a run's text, or a model's."""

    def __init__(self, at: str, rule: str) -> None:
        super().__init__(f"{at} {rule}")
        self.at = at


# ── The checks ────────────────────────────────────────────────────────────────────────────────────────────────────


def check_packet(value: object) -> Packet:
    """A packet the reflector may be sent. The one check the browser's schema cannot make is here: each digest is of its text."""
    packet = _fields("packet", value, Packet)
    _match("packet.run", packet["run"], RUN_ID_RE)
    _match("packet.repository", packet["repository"], LESSON_REPOSITORY_RE)
    steps = [_step(at, item) for at, item in _items("packet.steps", packet["steps"], least=1)]
    evidence = [_evidence(at, item) for at, item in _items("packet.evidence", packet["evidence"], least=1)]
    omissions = [_omission(at, item) for at, item in _items("packet.omissions", packet["omissions"])]
    known = [_known(at, item) for at, item in _items("packet.known", packet["known"])]
    _distinct("packet.steps", (step["id"] for step in steps))
    _distinct("packet.evidence", (item["id"] for item in evidence))
    _distinct("packet.known", (lesson["id"] for lesson in known))
    ids = {step["id"] for step in steps}
    for name, belongs in (("evidence", [item["step"] for item in evidence]), ("omissions", [item["step"] for item in omissions])):
        for place, step in enumerate(belongs):
            if step is not None and step not in ids:
                raise LessonInvalid(f"packet.{name}.{place}.step", "is a step of the packet, or null")
    if utf8_bytes(compact_json(packet)) > LESSON_PACKET_MAX_BYTES:
        raise LessonInvalid("packet", f"is at most {LESSON_PACKET_MAX_BYTES} bytes of compact JSON")
    return cast(Packet, packet)


def check_answer(value: object, packet: Packet) -> Answer:
    """An answer to `packet`: its shape, then that everything it cites is in there."""
    answer = _fields("answer", value, Answer, optional=LESSON_OUTCOMES)
    supplied = {item["id"] for item in packet["evidence"]}
    for at, item in _items("answer.tried", answer["tried"], least=1, most=LESSON_TRIED_MAX):
        _tried(at, item)
        _supplied(at, item["evidence"], supplied)
    if sum(name in answer for name in LESSON_OUTCOMES) != 1:
        raise LessonInvalid("answer", f"has exactly one of {', '.join(LESSON_OUTCOMES)}")
    if "lesson" in answer:
        _supplied("answer.lesson", check_lesson(answer["lesson"], "answer.lesson")["evidence"], supplied)
    elif "same_as" in answer:
        _match("answer.same_as", answer["same_as"], LESSON_ID_RE)
        if answer["same_as"] not in {lesson["id"] for lesson in packet["known"]}:
            raise LessonInvalid("answer.same_as", "is no known lesson of the packet")
    else:
        _text("answer.none.reason", _fields("answer.none", answer["none"], NoLesson)["reason"], LESSON_TEXT_MAX)
    return cast(Answer, answer)


def check_lesson(value: object, at: str = "lesson") -> Lesson:
    """A lesson's shape alone. Whether a packet holds the evidence it cites is `check_answer`'s to ask."""
    lesson = _fields(at, value, Lesson)
    _words(at, lesson)
    _cited(f"{at}.evidence", lesson["evidence"])
    _one_of(f"{at}.confidence", lesson["confidence"], LESSON_CONFIDENCES)
    _text(f"{at}.why", lesson["why"], LESSON_TEXT_MAX)
    _scope(f"{at}.scope", lesson["scope"])
    return cast(Lesson, lesson)


def _step(at: str, value: object) -> Step:
    step = _fields(at, value, Step)
    _match(f"{at}.id", step["id"], STEP_ID_RE)
    _line(f"{at}.title", step["title"], LESSON_TITLE_MAX)
    _one_of(f"{at}.kind", step["kind"], KINDS)
    _one_of(f"{at}.state", step["state"], STATES)
    return cast(Step, step)


def _evidence(at: str, value: object) -> Evidence:
    item = _fields(at, value, Evidence)
    _match(f"{at}.id", item["id"], LESSON_EVIDENCE_ID_RE)
    _one_of(f"{at}.kind", item["kind"], LESSON_EVIDENCE_KINDS)
    _of_step(f"{at}.step", item["step"])
    when = item["at"]
    if not isinstance(when, int) or isinstance(when, bool) or not 0 <= when <= MEMORY_REV_MAX:
        raise LessonInvalid(f"{at}.at", "is whole seconds since the epoch")
    _text(f"{at}.text", item["text"], LESSON_PACKET_MAX_BYTES)
    _match(f"{at}.digest", item["digest"], REVIEW_DIGEST_RE)
    if digest_of(item["text"]) != item["digest"]:
        raise LessonInvalid(f"{at}.digest", "is not of its text")
    return cast(Evidence, item)


def _omission(at: str, value: object) -> Omission:
    left = _fields(at, value, Omission)
    _one_of(f"{at}.kind", left["kind"], LESSON_EVIDENCE_KINDS)
    _of_step(f"{at}.step", left["step"])
    _one_of(f"{at}.reason", left["reason"], LESSON_OMISSION_REASONS)
    return cast(Omission, left)


def _known(at: str, value: object) -> Known:
    known = _fields(at, value, Known)
    _match(f"{at}.id", known["id"], LESSON_ID_RE)
    _words(at, known)
    return cast(Known, known)


def _tried(at: str, value: object) -> None:
    row = _fields(at, value, Tried)
    _text(f"{at}.what", row["what"], LESSON_TEXT_MAX)
    _one_of(f"{at}.verdict", row["verdict"], LESSON_VERDICTS)
    _text(f"{at}.why", row["why"], LESSON_TEXT_MAX)
    _cited(f"{at}.evidence", row["evidence"])


def _scope(at: str, value: object) -> None:
    scope = _fields(at, value, Scope)
    for place, path in _items(f"{at}.paths", scope["paths"], most=LESSON_PATHS_MAX):
        _line(place, path, LESSON_PATH_MAX)
        _match(place, path, LESSON_PATH_RE)
    for place, term in _items(f"{at}.terms", scope["terms"], most=LESSON_TERMS_MAX):
        _line(place, term, LESSON_TERM_MAX)
    _distinct(f"{at}.paths", scope["paths"])
    _distinct(f"{at}.terms", scope["terms"])
    if not scope["paths"] and not scope["terms"]:
        raise LessonInvalid(at, "has a path or a term")


def _words(at: str, entry: dict[str, Any]) -> None:
    """The cue and the lesson: two lines that fit one entry of a brief."""
    _line(f"{at}.cue", entry["cue"], LESSON_DRAFT_MAX)
    _line(f"{at}.lesson", entry["lesson"], LESSON_DRAFT_MAX)
    if len(entry["cue"]) + len(entry["lesson"]) > LESSON_DRAFT_MAX:
        raise LessonInvalid(at, f"has a cue and a lesson of at most {LESSON_DRAFT_MAX} characters together")


def _cited(at: str, value: object) -> None:
    for place, name in _items(at, value, least=1, most=LESSON_CITED_MAX):
        _match(place, name, LESSON_EVIDENCE_ID_RE)
    _distinct(at, cast("list[str]", value))


def _supplied(at: str, cited: list[str], supplied: set[str]) -> None:
    if not supplied.issuperset(cited):
        raise LessonInvalid(f"{at}.evidence", "cites evidence that is not in the packet")


def _of_step(at: str, value: object) -> None:
    if value is not None:
        _match(at, value, STEP_ID_RE)


# ── Any value ─────────────────────────────────────────────────────────────────────────────────────────────────────


def _fields(at: str, value: object, shape: type, optional: tuple[str, ...] = ()) -> dict[str, Any]:
    """`value` as an object with exactly the fields of `shape`, those of `optional` present or not."""
    if not isinstance(value, dict):
        raise LessonInvalid(at, "is an object")
    names = shape.__annotations__
    for name in names:
        if name not in value and name not in optional:
            raise LessonInvalid(f"{at}.{name}", "is missing")
    if not names.keys() >= value.keys():
        raise LessonInvalid(at, f"has no field but {', '.join(names)}")
    return value


def _items(at: str, value: object, *, least: int = 0, most: int | None = None) -> list[tuple[str, Any]]:
    """A list's items, each with its place."""
    if not isinstance(value, list) or len(value) < least or (most is not None and len(value) > most):
        raise LessonInvalid(at, f"is a list of {least} or more" if most is None else f"is a list of {least} to {most}")
    return [(f"{at}.{place}", item) for place, item in enumerate(value)]


def _distinct(at: str, values: Iterable[str]) -> None:
    seen = list(values)
    if len(set(seen)) != len(seen):
        raise LessonInvalid(at, "names something twice")


def _match(at: str, value: object, shape: re.Pattern[str]) -> None:
    if not isinstance(value, str) or not shape.fullmatch(value):
        raise LessonInvalid(at, "is malformed")


def _one_of(at: str, value: object, allowed: tuple[str, ...]) -> None:
    if not isinstance(value, str) or value not in allowed:
        raise LessonInvalid(at, f"is one of {', '.join(allowed)}")


def _text(at: str, value: object, most: int) -> None:
    if not isinstance(value, str) or not value.strip(_BLANK):
        raise LessonInvalid(at, "is text, and not blank")
    if len(value) > most:
        raise LessonInvalid(at, f"is at most {most} characters")
    try:
        utf8_bytes(value)
    except UnicodeEncodeError:
        raise LessonInvalid(at, "is valid Unicode (no lone surrogates)") from None


def _line(at: str, value: object, most: int) -> None:
    _text(at, value, most)
    if not isinstance(value, str) or not LESSON_LINE_RE.fullmatch(value) or value != value.strip():
        raise LessonInvalid(at, "is one line, trimmed")
