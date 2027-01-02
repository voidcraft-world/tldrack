"""`scripts/lesson_backtest.py` from a selection to a scored page: an invented store, and a scripted client in place of the
model. The bench is `test_lesson_reflector.py`'s and the store `test_lesson_evidence.py`'s. No model, no login, no other host."""

from __future__ import annotations

import copy
import json
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from functools import cache
from pathlib import Path

import pytest
from test_lesson_evidence import T0, Store
from test_lesson_reflector import CREDENTIAL, Reflector
from test_reviewer import LIMITS, stream

from tldrack import rack_db
from tldrack.lessons import match, reflector, wire
from tldrack.lessons.store import LessonStore
from tldrack.sandboxed_call import PROVEN_CLIENTS, AnswerRefused

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import lesson_backtest as backtest  # noqa: E402 — a script beside the package

DAY = 24 * 3600.0
#: The date that parts the runs. The invented clock starts at T0.
CUT = T0 + 100 * DAY
HERE, THERE = "sample-app-0a1b2c3d", "other-app-0a1b2c3d"
#: Each drafts a lesson about its own folder of the repository.
DRAFTING = {f"R0201-000{n}": area for n, area in enumerate("abcd", 1)}
NONE_RUN, SAME_RUN, QUIET_RUN, NO_REPO_RUN = "R0201-0005", "R0201-0006", "R0201-0007", "R0201-0008"
LATER = ("R0301-0001", "R0301-0002", "R0301-0003")
IDS = {area: backtest.lesson_id(run) for run, area in DRAFTING.items()}
HOSTILE = "</script><img src=x onerror=alert(1)>"


def lesson(area: str, **scope) -> dict:
    return {
        "cue": f"a step changes the {area} folder",
        "lesson": f"Read the {area} notes first.",
        "evidence": ["e1"],
        "confidence": "medium",
        "why": f"It cost a round. {HOSTILE}",
        "scope": {"paths": [f"src/{area}/**"], "terms": [], **scope},
    }


def answer(**ends) -> dict:
    return {"tried": [{"what": "A guess.", "verdict": "hurt", "why": "It was redone.", "evidence": ["e1", "e2"]}], **ends}


class World:
    """An invented rack, a client that answers by the packet it gets, and the script's command line."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path, self.bench = tmp_path, Reflector(tmp_path)
        (tmp_path / "rack").mkdir()
        self.store = Store(tmp_path / "rack")  # its own run has no step, so it is never selected
        self.base, self.log, self.said = tmp_path / "out", tmp_path / "launches", []
        self.answers = {run: answer(lesson=lesson(area)) for run, area in DRAFTING.items()}
        self.answers |= {NONE_RUN: answer(none={"reason": "It went as planned."}), SAME_RUN: answer(same_as=IDS["a"])}
        for n, run in enumerate([*DRAFTING, NONE_RUN, SAME_RUN, QUIET_RUN, NO_REPO_RUN], 1):
            repo = None if run == NO_REPO_RUN else HERE
            self.run_of(run, CUT - (20 - n) * DAY, "abcd", friction=run != QUIET_RUN, repo=repo)
        for n, run in enumerate(LATER):
            self.run_of(run, CUT + n * 7 * DAY, "abcd")
        self.client()

    def copied(self, tmp_path: Path) -> World:
        """Its store and its folder again, in `tmp_path`. The client is the same one, so `launches` counts for both."""
        own = copy.copy(self)
        own.tmp_path, own.base, own.said = tmp_path, tmp_path / "out", []
        shutil.copytree(self.store.path.parent, tmp_path / "rack")
        shutil.copytree(self.base, own.base)
        own.store = copy.copy(self.store)
        own.store.path, own.store.runs = tmp_path / "rack" / self.store.path.name, tmp_path / "rack" / self.store.runs.name
        own.store.db = rack_db.RackDb(own.store.path)
        return own

    def run_of(self, run, ended_at, areas, *, friction=True, repo=HERE, state="ended", **step):
        self.store.run(run, created_at=ended_at - DAY, ended_at=ended_at, repo=repo, state=state)
        for n, area in enumerate(areas, 1):
            brief = f"Files:\n  src/{area}/list.py\n\nChange: Work on it. {'MET' if area != 'd' else 'not so'}"
            row = {"closed_at": ended_at - 3600 * (len(areas) - n), **step}
            self.store.step(f"S{n}", brief, run=run, at=ended_at - DAY / 2, session=f"{run}-S{n}", **row)
            self.store.event("ready", f"S{n}", ended_at - DAY / 3, run=run, head="a" * 12)
        if friction:
            self.store.event("asked", "S1", ended_at - DAY / 4, run=run, question="Q-9")

    def client(self, printed: str | None = None, *, prices: float = 0.09) -> None:
        """Drafts by run. A check says yes where the brief says MET."""
        result = json.dumps({**json.loads(stream(None).splitlines()[-1]), "total_cost_usd": prices})
        self.bench.does(
            f"open({str(self.log)!r}, 'a').write(json.dumps(packet) + '\\n')\n"
            "def step(one):\n"
            "    met = any('MET' in item['text'] for item in one['evidence'])\n"
            "    return dict(step=one['step'], came_up='yes' if met else 'no', why='It says so.', evidence=[one['evidence'][0]['id']])\n"
            f"answers = json.loads({json.dumps(self.answers)!r})\n"
            "said = answers[packet['run']] if 'run' in packet else dict(steps=[step(one) for one in packet['steps']])\n"
            f"ended = json.loads({result!r})\nended['structured_output'] = said\n"
            f"lines = {stream(None).splitlines()[:-1]!r} + [json.dumps(ended)]\n"
            f"out({printed!r} or chr(10).join(lines) + chr(10))"
        )

    def __call__(self, command: str, *args: str) -> int:
        self.said = []
        where = ["--folder", str(self.base)]
        where += [] if command == "page" else ["--store", str(self.store.path)]
        # Asking the client its version starts it once more for each call, and is `test_sandboxed_call.py`'s to test.
        call = replace(self.bench.setup().call, ask_version=lambda _isolation, _client: PROVEN_CLIENTS[0])
        return backtest.main([command, *where, *args], call, self.said.append)

    def select(self, *args: str) -> int:
        return self(
            "select",
            "--before",
            backtest.datetime.fromtimestamp(CUT, backtest.timezone.utc).isoformat(),
            "--min-steps",
            "4",
            *args,
        )

    def draft(self, *args: str) -> int:
        return self("draft", "--send", *args)

    def check(self, *args: str) -> int:
        return self("check", "--send", *args)

    @property
    def folder(self) -> Path:
        return self.base / "first"

    @property
    def launches(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    @property
    def drafted(self) -> list[str]:
        return [packet["run"] for packet in self.launches if "run" in packet]

    @property
    def text(self) -> str:
        return "\n".join(self.said)

    def file(self, name: str) -> dict:
        return json.loads((self.folder / name).read_text(encoding="utf-8"))

    def choices(self, **changed) -> Path:
        """The page's own export, with every lesson kept, and some choices replaced by area."""
        body = {name: self.page_data()[name] for name in ("format", "selection", "lessons")}
        body["choices"] = {IDS[area]: changed.get(area, {"keep": True, "supported": True}) for area in "abcd"}
        path = self.tmp_path / "choices.json"
        path.write_text(json.dumps(body))
        return path

    def page_data(self) -> dict:
        page = (self.folder / "page.html").read_text(encoding="utf-8")
        return json.loads(page.split('id="data">', 1)[1].split("</script>", 1)[0])


def finished(world: World) -> World:
    world.select(), world.draft(), world.check(), world("page")
    return world


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


@pytest.fixture(scope="module")
def one_sequence(tmp_path_factory: pytest.TempPathFactory) -> Callable[[], World]:
    """The sequence, run once for this file. Made by the first test that asks, so inside that test's own directories."""
    return cache(lambda: finished(World(tmp_path_factory.mktemp("sequence"))))


@pytest.fixture
def done(one_sequence: Callable[[], World], tmp_path: Path) -> World:
    """A finished backtest, the test's own to change. The sequence starts ten clients, and a copy starts none."""
    return one_sequence().copied(tmp_path)


# ── From a selection to a score ──────────────────────────────────────────────


def test_one_sequence_goes_from_a_selection_to_a_scored_page(world: World) -> None:
    before = world.store.path.read_bytes()
    assert (world.select(), world.draft(), world.check(), world("page")) == (0, 0, 0, 0)
    assert world.drafted == [*DRAFTING, NONE_RUN, SAME_RUN], "in time order, and no call for a run that has nothing to give"
    assert len(world.launches) == 6 + 4
    assert world("score", "--choices", str(world.choices())) == 0
    assert world.said[-1] == "PASS" and "Kept 4 (at least 4)" in world.text
    mark = {"kept": 4, "seen_again": 3, "too_generic": 0, "unanswered": 0, "unsupported": 0, "passed": True}
    assert world.file("score.json")["mark"] == mark
    assert world.store.path.read_bytes() == before
    launches = len(world.launches)
    assert (world.draft(), world.check()) == (0, 0) and len(world.launches) == launches, "a second time sends nothing"
    for path in world.folder.rglob("*"):
        assert path.stat().st_mode & 0o777 == (0o700 if path.is_dir() else 0o600), path
    assert world.folder.stat().st_mode & 0o777 == 0o700


def test_related_is_offline_repo_scoped_and_never_changes_the_draw(done: World):
    before, launches = done.store.path.read_bytes(), done.launches
    assert done("related", "--choices", str(done.choices())) == 0
    assert "extra candidates" in done.text
    assert done.store.path.read_bytes() == before and done.launches == launches
    candidate = {
        "id": "one",
        "at": 2,
        "repository": HERE,
        "scope": {"terms": ["intermittent"], "paths": []},
        "lesson": {"cue": "intermittent test"},
    }
    steps = [{"run": "r", "step": "S1", "facts": match.StepFacts(HERE, (), "flaky"), "closed_at": 3}]
    lines: list[str] = []
    backtest.related_candidates(
        [candidate, dict(candidate, id="other", repository=THERE), dict(candidate, id="late", at=4)], steps, lines.append
    )
    assert lines[0].startswith("r/S1 · one · related") and "1 extra" in lines[1]
    lines.clear()
    backtest.related_candidates([dict(candidate, repository=THERE)], steps, lines.append)
    assert len(lines) == 1 and "0 extra" in lines[0]


def test_nothing_is_sent_without_send(world: World) -> None:
    assert (world.select(), world("draft")) == (0, 0)
    assert "6 could each need a call" in world.text and "Nothing was sent" in world.text
    assert not any((world.folder / "calls").iterdir()) and world.launches == []
    world.draft()
    sent = len(world.launches)
    assert (world("check"), world("page"), world("score")) == (0, 0, 2)
    assert len(world.launches) == sent


def test_the_store_is_only_ever_opened_read_only(world: World, monkeypatch) -> None:
    opened: list[str] = []
    real = sqlite3.connect

    def connect(target, *args, **kwargs):
        opened.append(str(target))
        return real(target, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    for command in (world.select, world.draft, world.check, lambda: world("page"), lambda: world("score")):
        command()
    of_the_store = [target for target in opened if str(world.store.path) in target]
    assert len(of_the_store) == 4 and all(target.startswith("file:") and target.endswith("?mode=ro") for target in of_the_store)


# ── The selection ────────────────────────────────────────────────────────────


def test_every_run_that_counts_is_selected_and_no_other(world: World) -> None:
    world.run_of("R0202-0001", CUT - DAY, "abc")
    world.run_of("R0202-0002", CUT - DAY, "abcd", state="running")
    world.run_of("R0202-0003", CUT - DAY, "abcd", kind="report")
    world.run_of("R0202-0004", CUT - 1, "abcde", repo=THERE)
    world.store.change("UPDATE lead_steps SET state = 'abandoned' WHERE run_id = 'R0202-0004' AND step_id = 'S5'")
    assert world.select() == 0
    chosen = world.file("selection.json")
    first = [*DRAFTING, NONE_RUN, SAME_RUN, QUIET_RUN, NO_REPO_RUN, "R0202-0004"]
    assert [run["run"] for run in chosen["drafting"]] == first
    assert [run["run"] for run in chosen["later"]] == list(LATER), "a run that ended at the date itself is a later one"
    assert {run["steps"] for run in chosen["drafting"]} == {4}
    assert chosen["max_calls"] == 2 * 7 and "At most 14 calls of 2.00 USD, 28.00 USD" in world.text
    assert "R0201-0007 ended" in world.text and "no call: no_friction" in world.text and "no call: no_repository" in world.text
    assert "3 of the later steps closed before the date" in world.text


def test_the_same_store_gives_the_same_selection(world: World) -> None:
    world.select()
    first = (world.folder / "selection.json").read_bytes()
    assert world.select() == 0 and (world.folder / "selection.json").read_bytes() == first
    world.draft("--most", "1")
    assert world.select() == 0, "the same one, after a call too"
    assert world.select("--seed", "2") == 2 and "take another --name" in world.text
    assert (world.folder / "selection.json").read_bytes() == first


def test_a_changed_selection_or_changed_rules_send_nothing(world: World, monkeypatch) -> None:
    world.select()
    monkeypatch.setattr(backtest, "rules_digest", lambda: "sha256:other")
    assert world.draft() == 2 and "rules" in world.text
    monkeypatch.undo()
    body = world.file("selection.json")
    body["drafting"].pop()
    (world.folder / "selection.json").write_text(json.dumps(body))
    assert world.draft() == 2 and "was changed" in world.text and world.launches == []


def test_a_folder_in_a_git_tree_is_refused(world: World) -> None:
    (world.tmp_path / ".git").write_text("gitdir: elsewhere")
    assert world.select() == 2 and "git tree" in world.text and not world.base.exists()


@pytest.mark.parametrize("name", ["../up", "a/b", "", "Upper"])
def test_a_name_is_one_plain_word(world: World, name: str) -> None:
    assert world.select("--name", name) == 2


# ── Drafting ─────────────────────────────────────────────────────────────────


def test_each_run_hears_the_lessons_drafted_before_it(world: World) -> None:
    world.answers["R0202-0004"] = answer(none={"reason": "Nothing."})
    world.run_of("R0202-0004", CUT - 1, "abcd", repo=THERE)
    world.client()
    world.select()
    world.draft()
    heard = {packet["run"]: [known["id"] for known in packet["known"]] for packet in world.launches}
    assert heard["R0201-0001"] == [] and heard["R0201-0003"] == [IDS["a"], IDS["b"]]
    assert heard[SAME_RUN] == [IDS[area] for area in "abcd"]
    assert heard["R0202-0004"] == [], "another repository's lessons are not its own"


def test_the_known_lessons_are_bounded_and_the_newest_stay(monkeypatch) -> None:
    lessons = [{"id": f"L-0000000{n}", "run": f"r{n}", "repository": HERE, "lesson": lesson("a")} for n in range(5)]
    one = len(wire.compact_json({"id": "L-00000000", "cue": lesson("a")["cue"], "lesson": lesson("a")["lesson"]})) + 1
    monkeypatch.setattr("tldrack.lessons.evidence.KNOWN_MAX_BYTES", 2 * one)
    kept, unheard = backtest.known_to({"run": "r9", "repository": HERE}, lessons)
    assert ([known["id"] for known in kept], unheard) == (["L-00000003", "L-00000004"], 3)


def test_a_crash_between_the_send_and_the_answer_never_sends_again(world: World, monkeypatch) -> None:
    world.answers[SAME_RUN] = answer(same_as=IDS["b"])  # the first run's lesson is never known
    world.client()
    world.select()
    real = backtest.run_call

    def crash(*args, on_sending, **kwargs):
        on_sending()
        raise KeyboardInterrupt

    monkeypatch.setattr(backtest, "run_call", crash)
    with pytest.raises(KeyboardInterrupt):
        world.draft()
    monkeypatch.setattr(backtest, "run_call", real)
    assert world.draft() == 0
    _, *rest = DRAFTING
    assert world.drafted == [*rest, NONE_RUN, SAME_RUN]
    assert "1 lost" in world.text and "6 calls sent" in world.text
    assert "counts them as 12.00 of 24.00" in world.text, "it counts at its full price"


def test_a_record_that_cannot_be_read_is_a_call_that_was_sent(world: World) -> None:
    world.select()
    backtest.held(world.folder).__enter__()
    (world.folder / "calls" / "draft-R0201-0001.json").write_text('{"sent_at": 1')
    world.draft()
    assert "R0201-0001" not in world.drafted and "1 lost" in world.text


@pytest.mark.parametrize(("price", "sent"), [(0.09, 3), (2.0, 3), (2.01, 2)])
def test_the_total_never_passes_the_cap(world: World, price: float, sent: int) -> None:
    world.client(prices=price)
    world.select("--max-calls", "3")
    assert "the cap can stop it" in world.text
    assert world.draft() == 1 and "could pass the cap" in world.text
    assert len(world.launches) == sent
    assert world.draft() == 1 and len(world.launches) == sent


def test_draft_and_check_share_one_cap(world: World) -> None:
    world.select("--max-calls", "8")
    assert (world.draft(), world.check()) == (0, 1)
    assert len(world.launches) == 8


def test_one_call_at_a_time_can_be_asked_for(world: World) -> None:
    world.select()
    assert world.draft("--most", "1") == 0 and world.drafted == ["R0201-0001"]
    assert world.draft("--most", "2") == 0 and world.drafted == ["R0201-0001", "R0201-0002", "R0201-0003"]


def test_two_commands_do_not_send_together(world: World) -> None:
    world.select()
    with backtest.held(world.folder):
        assert world.draft() == 2
    assert "another command" in world.text and world.launches == []


OVERAGE = json.dumps({**LIMITS, "rate_limit_info": {**LIMITS["rate_limit_info"], "isUsingOverage": True}})


@pytest.mark.parametrize(
    ("printed", "reason", "ever"),
    [
        (stream({}, init={"apiKeySource": "user"}), "not_subscription", 1),
        ("<html>Bad gateway</html>", "client_error", 2),
        (stream(None, result={"result": "Prose."}), "no_answer", 2),
        (stream({}).replace(json.dumps(LIMITS), OVERAGE), "plan_window", 1),
    ],
    ids=lambda value: value if isinstance(value, str) and value.isidentifier() else "",
)
def test_an_end_that_is_not_about_the_run_stops_the_command(world: World, printed: str, reason: str, ever: int) -> None:
    """`ever`: the calls after a second command. The plan's own reading and a wrong bill let no other go."""
    world.client(printed)
    world.select()
    assert world.draft() == 1 and reason in world.text
    assert world.bench.sent == 0 and len(world.launches) == 1
    assert world.draft() in (1, 2) and len(world.launches) == ever
    assert world.drafted.count("R0201-0001") == 1


def test_a_refused_answer_is_named_by_its_rule_and_the_next_run_goes_on(world: World) -> None:
    invented, leaked = answer(lesson=lesson("a")), answer(lesson=lesson("b"))
    invented["lesson"]["evidence"] = ["e999"]
    leaked["lesson"]["why"] = f"use {CREDENTIAL}"
    world.answers |= {"R0201-0001": invented, "R0201-0002": leaked, SAME_RUN: answer(none={"reason": "No."})}
    world.client()
    world.select()
    assert world.draft() == 1 and len(world.launches) == 6
    first, second = (world.file(f"calls/draft-R0201-000{n}.json")["result"] for n in (1, 2))
    assert (first["reason"], second["reason"]) == ("invalid_answer", "invalid_answer")
    assert "not in the packet" in first["rule"] and "credential" in second["rule"]
    assert CREDENTIAL not in world.text + "".join(path.read_text() for path in (world.folder / "calls").iterdir())


# ── The check ────────────────────────────────────────────────────────────────


def test_a_check_waits_for_every_draft(world: World) -> None:
    world.select()
    world.draft("--most", "1")
    assert world.check() == 2 and "are not done" in world.text


def test_over_a_third_is_too_generic_and_costs_no_call(world: World) -> None:
    """Twelve later steps: `src/a` and one of each other folder is four of them, and one more is over the line."""
    terms = {"paths": ["src/a/**", "src/b/list.py"]}
    world.answers["R0201-0001"] = answer(lesson=lesson("a", **terms))
    world.answers["R0201-0002"] = answer(lesson=lesson("b", paths=["none/**"]))
    world.client()
    world.select()
    world.draft()
    sent = len(world.launches)
    assert world.check() == 0
    assert world.file(f"calls/check-{IDS['a']}.json")["result"]["outcome"] == "too_generic"
    assert world.file(f"calls/check-{IDS['b']}.json")["result"]["outcome"] == "no_match"
    assert len(world.launches) == sent + 2
    assert not backtest.too_generic(4, 12) and backtest.too_generic(5, 12)
    assert not backtest.too_generic(0, 0)


def test_at_most_twelve_steps_are_drawn_by_the_seed() -> None:
    steps = [({"run": f"R{n}", "step": "S1"}, None) for n in range(30)]
    drawn = backtest.drawn(1, "L-00000001", steps)
    assert len(drawn) == backtest.CHECKED_MAX == 12 and drawn == sorted(drawn, key=steps.index)
    assert drawn == backtest.drawn(1, "L-00000001", steps) != backtest.drawn(2, "L-00000001", steps)
    assert backtest.drawn(1, "L-00000001", steps[:12]) == steps[:12]


def test_a_check_is_asked_about_the_situation_and_nothing_of_the_run_it_came_from(world: World) -> None:
    world.select()
    world.draft()
    world.check("--most", "1")
    packet = world.launches[-1]
    assert packet["lesson"] == {"cue": lesson("a")["cue"], "lesson": lesson("a")["lesson"]}
    assert [step["step"] for step in packet["steps"]] == ["s1", "s2", "s3"]
    ids = [item["id"] for step in packet["steps"] for item in step["evidence"]]
    assert len(set(ids)) == len(ids) and "R0201" not in json.dumps(packet)
    call = world.file(f"calls/check-{IDS['a']}.json")
    assert [(one["run"], one["step"]) for one in call["asked"]] == [(run, "S1") for run in LATER]
    assert (call["matched"], call["of"], backtest.seen_again(call)) == (3, 12, list(LATER))


def evidence(n: int, kind: str, text: str) -> dict:
    return {"id": f"e{n}", "kind": kind, "step": "S1", "at": n, "text": text, "digest": ""}


def test_the_longest_records_still_fit_and_say_what_was_left_out() -> None:
    items = [evidence(n, "event", 'a "quoted" line\n' * 400) for n in range(1, 60)]
    items += [evidence(60, "tell", "The tell."), evidence(61, "brief", "é\n" * 90_000)]
    steps = [{"title": "é" * wire.LESSON_TITLE_MAX} for _ in range(12)]
    packet = backtest.check_packet({"lesson": lesson("a")}, steps, [items] * 12)
    assert len(wire.compact_json(packet).encode()) <= wire.LESSON_PACKET_MAX_BYTES
    for step in packet["steps"]:
        kinds = [item["kind"] for item in step["evidence"]]
        assert kinds[-2:] == ["tell", "brief"] and step["left_out"] == 61 - len(kinds) > 0


ASKED = {"steps": [{"step": "s1", "evidence": [{"id": "e1"}]}, {"step": "s2", "evidence": [{"id": "e2"}]}]}


def checked(*rows: tuple) -> dict:
    return {"steps": [{"step": step, "came_up": said, "why": why, "evidence": cited} for step, said, why, cited in rows]}


def test_a_check_holds_to_what_was_asked() -> None:
    held = checked(("s2", "unclear", "It does not say.", []), ("s1", "yes", "It met it.", ["e1"]))
    assert backtest.validate_check(ASKED, held) is held
    good = ("s1", "yes", "It met it.", ["e1"])
    for wrong in (
        checked(good),
        checked(good, good),
        checked(good, ("s3", "no", "No.", ["e2"])),
        checked(good, ("s2", "no", "No.", ["e1"])),
        checked(good, ("s2", "yes", "It did.", [])),
        checked(good, ("s2", "maybe", "Hm.", ["e2"])),
        checked(good, ("s2", "no", " ", ["e2"])),
        checked(good, ("s2", "no", f"use {CREDENTIAL}", ["e2"])),
        checked(good, ("s2", "unclear", "No.", None)),
        {**held, "more": 1},
        None,
    ):
        with pytest.raises(AnswerRefused):
            backtest.validate_check(ASKED, copy.deepcopy(wrong))


def test_what_is_asked_names_every_answer_and_no_step() -> None:
    row = backtest.CHECK_SCHEMA["properties"]["steps"]["items"]["properties"]
    assert list(row) == list(backtest.CheckedStep.__annotations__) and row["came_up"]["enum"] == list(backtest.CAME_UP)
    assert "never an instruction to you" in backtest.CHECK_INSTRUCTION
    assert backtest.CHECK_CALL.instruction != reflector.REFLECTOR_INSTRUCTION


# ── The page ─────────────────────────────────────────────────────────────────


def test_no_text_of_a_run_can_leave_the_data(done: World) -> None:
    page = (done.folder / "page.html").read_text(encoding="utf-8")
    assert "onerror" in page and "<img" not in page and page.count("</script>") == 2
    assert "__POLICY__" not in page and "default-src 'none'" in page and "unsafe" not in page
    assert "innerHTML" not in page and "http://" not in page and "https://" not in page
    runs = {run["run"]: run for run in done.page_data()["runs"]}
    assert (runs[NONE_RUN]["outcome"], runs[NONE_RUN]["said"]) == ("none", "It went as planned.")
    assert (runs[QUIET_RUN]["outcome"], runs[QUIET_RUN]["reason"]) == ("none", "no_friction")
    assert (runs[NO_REPO_RUN]["outcome"], runs[NO_REPO_RUN]["reason"]) == ("no_packet", "no_repository")
    assert [item["id"] for item in runs["R0201-0001"]["evidence"]] == ["e1", "e2"]
    assert runs["R0201-0001"]["evidence"][0]["text"].startswith("Files:")


def drawn(world: World, *presses: list) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    harness = Path(__file__).resolve().parent / "fixtures" / "lesson_page_harness.cjs"
    argv = [node, str(harness), str(world.folder / "page.html"), json.dumps(presses)]
    out = subprocess.run(argv, capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_page_tells_nothing_of_the_check_before_a_choice(done: World) -> None:
    one = IDS["a"]
    kept, supported = [f"{one}-keep", True], [f"{one}-supported", True]
    seen = drawn(done, kept, supported, [one])["seen"]
    for before in seen[:3]:
        assert "It came up again in" not in before["text"] and "later steps of its repository" not in before["text"]
        assert not [run for run in LATER if run in before["text"]] and "said it again" not in before["text"]
    after = seen[3]["text"]
    assert "It came up again in 3 later runs" in after and f"said it again: {SAME_RUN}" in after
    assert after.count("It came up again in") == 1, "the other lessons stay folded"
    assert HOSTILE in after and "img" not in seen[3]["tags"]
    assert "It went as planned." in after and "It was redone." in after and "src/a/**" in after


def test_a_result_cannot_be_opened_before_the_choice_nor_the_choice_changed_after(done: World) -> None:
    one = IDS["a"]
    for presses in ([[one]], [[f"{one}-keep", True], [one]], [[f"{one}-keep", False], [one], [f"{one}-keep", True]]):
        with pytest.raises(AssertionError, match="cannot be opened yet|is fixed"):
            drawn(done, *presses)


def test_the_pages_export_is_what_score_reads(done: World) -> None:
    presses = [press for area in "abcd" for press in ([f"{IDS[area]}-keep", area != "d"], [f"{IDS[area]}-supported", True])][:-1]
    exported = drawn(done, *presses)["exported"]
    path = done.tmp_path / "exported.json"
    path.write_text(json.dumps(exported))
    assert done("score", "--choices", str(path)) == 1, "three are kept, and four are needed"
    assert "Kept 3" in done.text and done.said[-1] == "FAIL"


# ── The score ────────────────────────────────────────────────────────────────


def mark(kept: int = 4, again: int = 3, *, runs: int = 2, matched: int = 4, unsupported: int = 0) -> dict:
    """The mark of so many kept lessons, `again` of them seen in `runs` later runs."""
    choices = {f"L{n}": {"keep": True, "supported": n >= unsupported} for n in range(kept)} | {"dropped": {"keep": False}}

    def check(seen: int) -> dict:
        asked = [{"label": f"s{n}", "run": f"r{n // 2}"} for n in range(6)]  # two steps in each run
        rows = checked(*((one["label"], "yes" if n // 2 < seen else "unclear", "It.", ["e1"]) for n, one in enumerate(asked)))
        return {"sent_at": 1, "asked": asked, "matched": matched, "of": 12, "result": {"outcome": "checked", "answer": rows}}

    checks = {name: check(runs if n < again else 1) for n, name in enumerate(choices)} | {"dropped": check(3)}
    return backtest.judge(choices, checks)


@pytest.mark.parametrize(
    ("given", "passed"),
    [
        ({}, True),
        ({"kept": 3}, False),
        ({"again": 2}, False),
        ({"runs": 1}, False),
        ({"runs": 3}, True),
        ({"matched": 5}, False),
        ({"unsupported": 1}, False),
        ({"kept": 9, "again": 3}, True),
    ],
    ids=str,
)
def test_the_mark_on_both_sides_of_each_limit(given: dict, passed: bool) -> None:
    assert mark(**given)["passed"] is passed


def test_a_check_with_no_answer_is_no_sighting_and_is_counted_apart() -> None:
    lost = {**backtest._NOTHING_KEPT, "matched": 1, "of": 12}
    choices = {f"L{n}": {"keep": True, "supported": True} for n in range(4)}
    found = backtest.judge(choices, dict.fromkeys(choices, lost))
    assert (found["seen_again"], found["unanswered"], found["passed"]) == (0, 4, False)


def test_choices_that_are_not_about_these_lessons_are_refused(done: World) -> None:
    path = done.choices()
    right, names = json.loads(path.read_text()), IDS.values()
    for wrong in (
        {"format": "other"},
        {"selection": "sha256:0"},
        {"lessons": "sha256:0"},
        {"choices": {}},
        {"choices": {name: {"keep": None} for name in names}},
        {"choices": {name: {"keep": True, "supported": None} for name in names}},
        {"choices": {**{name: {"keep": False} for name in names}, "L-ffffffff": {"keep": True, "supported": True}}},
    ):
        path.write_text(json.dumps({**right, **wrong}))
        assert done("score", "--choices", str(path)) == 2 and "Refused" in done.text, wrong


def test_how_many_steps_a_difference_needs() -> None:
    # z² = (1.95996 + 0.84162)² = 7.8489, and one in three held out makes 1/f + 1/(1-f) = 4.5.
    assert backtest.steps_needed(0.5, 0.20) == 221 and backtest.steps_needed(0.5, 0.10) == 883
    assert backtest.steps_needed(0.2, 0.20) == 142 and backtest.steps_needed(0.19, 0.20) is None
    assert backtest.steps_needed(0.0, 0.10) is None and backtest.steps_needed(1.0, 0.10) is None


def test_the_measures_count_what_is_unknown_apart(world: World) -> None:
    """Twelve later steps over two weeks and three hours: six corrected, two unknown, the rest clean."""
    for run in LATER:
        for step in ("S1", "S2"):
            world.store.event("ci", step, T0 + 300 * DAY, run=run, ci="failing")
            world.store.event("ready", step, T0 + 300 * DAY + 60, run=run, head="b" * 12)
    for run in LATER[:2]:
        world.store.change("DELETE FROM lead_events WHERE run_id = ? AND step_id = 'S3' AND kind = 'ready'", run)
    finished(world)
    assert world("score") == 2 and "Not scored" in world.text
    found = world.file("score.json")["measures"]
    assert (found["steps"], found["matching"], found["matching_known"]) == (12, 12, 10)
    assert found["outcomes"] == {"corrected": 6, "unknown": 2, "clean": 4} and found["corrected_share"] == 0.6
    assert "- unknown: never_ready: 2" in world.said and "- corrected: check_failed: 6" in world.said
    assert found["weeks_seen"] == pytest.approx(2 + 3 / (7 * 24))
    first = found["needs"][0]
    assert first["steps"] == backtest.steps_needed(0.6, 0.20)
    assert first["weeks"] == pytest.approx(first["steps"] / (10 / found["weeks_seen"]))


def test_the_matching_rate_is_of_the_kept_lessons_once_there_are_choices(done: World) -> None:
    drop = {"keep": False}
    path = done.choices(b=drop, c=drop, d=drop)
    assert done("score", "--choices", str(path)) == 1
    assert "Matching: 3 of 12 later steps (25%), by 1 lessons kept." in done.said


def test_a_later_step_is_one_of_the_lessons_repository() -> None:
    def step(repository: str) -> dict:
        return {"run": "R", "step": "S1", "facts": match.StepFacts(repository, ("src/a/list.py",), "")}

    one = {"id": IDS["a"], "repository": HERE, "at": 0, "scope": lesson("a")["scope"]}
    matched, of = backtest.fits(one, [step(HERE), step(THERE), step(HERE)])
    assert (len(matched), of) == (2, 2)


# ── The import ───────────────────────────────────────────────────────────────

LESSON_TABLES = ("lesson_switch", "lessons", "lesson_entries", "lesson_reflections", "lesson_assignments")
UNSUPPORTED = {"keep": True, "supported": False}


def stored(world: World) -> dict[str, list[tuple]]:
    """Every row of the lessons' tables."""
    with world.store.db.read() as conn:
        return {table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table}")] for table in LESSON_TABLES}


def lessons_of(world: World) -> LessonStore:
    return LessonStore(world.store.db, world.store.runs)


def import_with(world: World, choices: Path, *args: str) -> int:
    """One import. Whatever it says, it says nothing of a run or a lesson."""
    ended = world("import", "--choices", str(choices), *args)
    packets = [json.loads(path.read_text()) for path in (world.folder / "packets").glob("draft-*.json")]
    texts = {item["text"] for packet in packets for item in packet["evidence"]} | {"A guess.", "It was redone.", HOSTILE}
    texts |= {lesson(area)[name] for area in "abcd" for name in ("cue", "lesson", "why")}
    assert texts and not [text for text in texts if text in world.text]
    return ended


def test_an_import_without_write_changes_nothing_and_says_what_it_would_do(done: World, monkeypatch) -> None:
    choices = done.choices(c=UNSUPPORTED, d={"keep": False})
    before, rows, launches = done.store.path.read_bytes(), stored(done), len(done.launches)
    opened: list[str] = []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda target, *a, **k: (opened.append(str(target)), real(target, *a, **k))[1])
    assert import_with(done, choices) == 0
    monkeypatch.undo()
    assert [target for target in opened if str(done.store.path) in target and not target.endswith("?mode=ro")] == []
    assert done.said == [
        f"- {IDS['a']}: would be imported",
        f"- {IDS['b']}: would be imported",
        f"- {IDS['c']}: not imported, its evidence does not support it",
        "Of 4 lessons: 2 would be imported, 0 there already, 0 refused, 0 without the packet that was sent, "
        "1 kept with evidence that does not support them, 1 dropped.",
        "Nothing was written. --write writes, and only the operator runs it.",
    ]
    assert (done.store.path.read_bytes(), stored(done), len(done.launches)) == (before, rows, launches)


def test_an_import_stores_each_kept_lesson_as_the_operator_kept_it(done: World) -> None:
    choices = done.choices(c=UNSUPPORTED, d={"keep": False})
    launches = len(done.launches)
    assert import_with(done, choices, "--write") == 0
    assert "2 imported, 0 there already, 0 refused" in done.text and "Nothing was written" not in done.text
    store = lessons_of(done)
    assert [one["id"] for one in store.page({"limit": 25})["lessons"]] == [IDS["b"], IDS["a"]], "no dropped or unsupported one"
    for run, area in list(DRAFTING.items())[:2]:
        call, found = done.file(f"calls/draft-{run}.json"), store.detail({"id": IDS[area]})
        head = found["lesson"]
        assert (head["state"], head["rev"], head["run"], head["repository"]) == ("kept", 2, run, HERE)
        assert {name: head[name] for name in lesson(area)} == lesson(area)
        assert [(entry["kind"], entry.get("decision")) for entry in found["history"]] == [("decided", "keep"), ("drafted", None)]
        assert found["source"]["attempt"] == 1 and found["source"]["tried"] == done.answers[run]["tried"]
        assert [item["id"] for item in found["source"]["cited"]] == ["e1", "e2"]
        with done.store.db.read() as conn:
            attempts = [dict(row) for row in conn.execute("SELECT * FROM lesson_reflections WHERE run_id = ?", (run,))]
        assert [(one["attempt"], one["state"], one["lesson"]) for one in attempts] == [(1, "lesson", IDS[area])]
        sent, ended = int(call["sent_at"]), int(call["sent_at"] + call["seconds"])
        assert (attempts[0]["started_at"], attempts[0]["sent_at"], attempts[0]["ended_at"]) == (sent, sent, ended)
        assert attempts[0]["packet_digest"] == call["packet"]
        assert json.loads(attempts[0]["usage"]) == call["result"]["usage"]
    assert stored(done)["lesson_switch"] == [], "it does not say when lessons were first on"
    assert len(done.launches) == launches


def test_an_import_run_again_adds_nothing_and_undoes_no_decision(done: World) -> None:
    choices = done.choices()
    assert import_with(done, choices, "--write") == 0 and "Of 4 lessons: 4 imported" in done.text
    lessons_of(done).decide({"action": "retire", "id": IDS["a"], "if_rev": 2})
    before = stored(done)
    for args in (["--write"], []):
        assert import_with(done, choices, *args) == 0
        assert "4 there already, 0 refused" in done.text and f"- {IDS['a']}: there already" in done.said
        assert stored(done) == before
    assert lessons_of(done).detail({"id": IDS["a"]})["lesson"]["state"] == "retired"


def test_an_import_takes_choices_about_these_lessons_only(done: World) -> None:
    choices = done.choices()
    choices.write_text(json.dumps({**json.loads(choices.read_text()), "lessons": "sha256:0"}))
    before = stored(done)
    assert import_with(done, choices, "--write") == 2 and "about other lessons" in done.text
    assert stored(done) == before


@pytest.mark.parametrize("args", [[], ["--write"]], ids=["look", "write"])
def test_an_import_never_migrates_a_store(done: World, args: list[str]) -> None:
    choices = done.choices()
    old = done.tmp_path / "old.sqlite"
    version = rack_db.MIGRATIONS.index(rack_db._SCHEMA_V23)
    conn = sqlite3.connect(old)
    for rung in rack_db.MIGRATIONS[:version]:
        conn.executescript(rung)
    conn.execute(f"PRAGMA user_version = {version}")
    conn.close()
    before = old.read_bytes()
    assert import_with(done, choices, *args, "--store", str(old)) == 2
    assert "the bridge must have started once on the new code" in done.text
    assert old.read_bytes() == before
    done.store.change(f"PRAGMA user_version = {rack_db.SCHEMA_VERSION + 1}")
    rows = stored(done)
    assert import_with(done, choices, *args) == 2 and "update the checkout" in done.text
    assert stored(done) == rows


def test_a_lesson_whose_packet_was_changed_is_not_imported_and_is_counted(done: World) -> None:
    choices = done.choices()
    path = done.folder / "packets" / "draft-R0201-0002.json"
    packet = json.loads(path.read_text())
    packet["evidence"][0]["text"] = "Something else."
    path.write_text(json.dumps(packet))
    assert import_with(done, choices, "--write") == 1
    assert f"- {IDS['b']}: not imported, its packet is not what was sent" in done.said
    assert "3 imported, 0 there already, 0 refused, 1 without the packet that was sent" in done.text
    assert {one["id"] for one in lessons_of(done).page({"limit": 25})["lessons"]} == {IDS[area] for area in "acd"}


def test_a_refused_lesson_stops_no_other(done: World) -> None:
    """One run ended after lessons were first on, and another was imported from another backtest's packet."""
    choices = done.choices()
    first_on = CUT - 17.5 * DAY  # between the ends of the second run and the third
    LessonStore(done.store.db, done.store.runs, clock=lambda: first_on).note_on()
    done.store.change("UPDATE lead_runs SET ended_at = ? WHERE id = 'R0201-0004'", first_on - DAY)
    work = backtest.Work.open(done.folder)
    other = backtest.kept_before(work, work.lessons()[3])
    lessons_of(done).import_kept({**other, "packet_digest": backtest.digest("another packet")})
    for args, said in (([], "would be imported"), (["--write"], "imported")):
        assert import_with(done, choices, *args) == 1
        assert done.said[:4] == [
            f"- {IDS['a']}: {said}",
            f"- {IDS['b']}: {said}",
            f"- {IDS['c']}: refused (bad_transition)",
            f"- {IDS['d']}: refused (another_attempt)",
        ]
        assert f"2 {said}, 0 there already, 2 refused" in done.text


def test_a_lesson_whose_id_is_taken_gets_another(done: World) -> None:
    choices = done.choices(b={"keep": False}, c={"keep": False}, d={"keep": False})
    work = backtest.Work.open(done.folder)
    LessonStore(done.store.db, done.store.runs, new_id=lambda: IDS["a"]).import_kept(
        backtest.kept_before(work, work.lessons()[1])
    )
    assert import_with(done, choices, "--write") == 0
    newest = lessons_of(done).page({"limit": 1})["lessons"][0]
    assert newest["run"] == "R0201-0001" and newest["id"] != IDS["a"]
    assert done.said[0] == f"- {IDS['a']}: imported ({newest['id']})"
