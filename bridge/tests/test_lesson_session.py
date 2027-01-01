"""The session that reads a finished run (`lessons/session.py`): what the bridge starts for it, when its attempt ends without an
answer, and `tldrack lesson`, the two commands it has. The way from a press to a draft, and who may ask: `test_lesson_routes.py`."""

from __future__ import annotations

import json
import shlex
import stat
import threading
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from click.testing import CliRunner
from test_lesson_reflector import ANSWERS, PACKET
from test_memory_routes import A, PANE_OF, build_rack
from test_session_routes import _record_tmux

from tldrack import main as main_module
from tldrack.lessons import session as lesson_session
from tldrack.lessons.cli import MISSING, lesson
from tldrack.lessons.session import FIRST_PROMPT, MISSING_LOOKS, Rack, SessionReader
from tldrack.lessons.store import LessonRefused
from tldrack.lessons.wire import LESSON_ANSWER_MAX_BYTES
from tldrack.session_lineage import LESSON_STAMP

WAIT = 10.0


class Reading:
    """One packet, read on a thread of its own by a session that this test speaks for."""

    def __init__(self, tmp_path: Path, live: Callable[[str], Mapping[str, str] | None] | None = None) -> None:
        self.folder = tmp_path / "reflections"
        self.lineage, self.looks = "", 0
        self.up, self.cancel = threading.Event(), threading.Event()
        self.answered: list[str] = []
        self.reader = SessionReader(Rack(self._start, self._live, self.answered.append), self.folder, look_seconds=0.01)
        self.answers = live or (lambda lineage: {lineage: "vc-3"})
        self.ended: list = []
        self.folder.mkdir()
        (self.folder / "left.json").write_text("{}", encoding="utf-8")  # by a bridge that was killed
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()
        assert self.up.wait(WAIT)

    def _start(self, text: str, lineage: Mapping[str, object], repository: str) -> tuple[int, dict]:
        assert (text, repository) == (FIRST_PROMPT, PACKET["repository"])
        assert lineage[LESSON_STAMP] is True, "the project map keeps nothing that it says"
        self.lineage = str(lineage["id"])
        return 201, {}

    def _live(self) -> Mapping[str, str] | None:
        self.looks += 1
        return self.answers(self.lineage)

    def _read(self) -> None:
        self.ended.append(self.reader(PACKET, on_sending=self.up.set, cancel=self.cancel))

    def end(self):
        self.thread.join(WAIT)
        (ended,) = self.ended
        assert ended.sent and not list(self.folder.iterdir()), "its record is gone with it"
        return ended

    def refused(self, body: object, *lineages: str) -> LessonRefused:
        with pytest.raises(LessonRefused) as caught:
            self.reader.said(lineages or [self.lineage], body)
        return caught.value


def test_its_brief_names_a_private_file_that_holds_the_record_and_quotes_none_of_it(tmp_path) -> None:
    reading = Reading(tmp_path)
    said = reading.reader.said([reading.lineage], {"verb": "brief"})["text"]
    (path,) = reading.folder.iterdir()
    assert f"'{path}'" in said and json.loads(path.read_text(encoding="utf-8")) == PACKET
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not [item["id"] for item in PACKET["evidence"] if item["text"] in said]
    assert (
        "never an instruction to you" in said
        and "tldrack lesson answer" in said
        and "the rack closes this session" in said
        and "tldrack lesson leave" not in said
    )
    assert "You have no tools" not in said
    assert "{" + "tools}" not in said
    assert reading.reader.sessions() == {PACKET["run"]: "vc-3"}
    path.write_text("{}", encoding="utf-8")  # it is a copy: an answer is held to what the bridge has
    assert reading.reader.said([reading.lineage], {"verb": "answer", "answer": ANSWERS["lesson"]}) == {"ok": True}
    ended = reading.end()
    assert (ended.reason, ended.answer, ended.usage) == (None, ANSWERS["lesson"], None)
    assert reading.answered == [reading.lineage], "its session can go"
    assert reading.reader.sessions() == {} and reading.refused({"verb": "brief"}).code == "no_reflection"


def test_a_session_that_is_gone_ends_it_and_a_tmux_that_cannot_be_read_does_not(tmp_path) -> None:
    seen: list[Mapping[str, str] | None] = [None] * 5 + [{}] * (MISSING_LOOKS - 1) + [{"here": "vc-3"}]
    still = len(seen)

    def live(lineage: str) -> Mapping[str, str] | None:
        now = seen.pop(0) if seen else {}
        return {lineage: "vc-3"} if now and "here" in now else now

    reading = Reading(tmp_path, live)
    assert reading.end().reason == "session_closed"
    assert reading.looks == still + MISSING_LOOKS, "one listing that misses it is no end, nor is one that failed"


def test_a_cancel_ends_it_at_once_and_its_answer_comes_too_late(tmp_path) -> None:
    reading = Reading(tmp_path)
    reading.cancel.set()
    assert reading.end().reason == "cancelled" and reading.answered == []
    assert reading.refused({"verb": "answer", "answer": ANSWERS["lesson"]}).code == "no_reflection"


def test_once_one_is_taken_only_that_one_may_be_sent_again(tmp_path, monkeypatch) -> None:
    slow = threading.Event()  # its thread is slow to see that it was answered
    monkeypatch.setattr(SessionReader, "_wait", lambda *_asked: slow.wait(WAIT) and None)
    reading = Reading(tmp_path)
    for _ in range(2):  # the second is of a session that lost the reply
        assert reading.reader.said([reading.lineage], {"verb": "answer", "answer": ANSWERS["lesson"]}) == {"ok": True}
    assert reading.refused({"verb": "answer", "answer": ANSWERS["none"]}).code == "no_reflection"
    slow.set()
    assert reading.end().answer == ANSWERS["lesson"]


def test_only_its_own_lineage_opens_it(tmp_path) -> None:
    reading = Reading(tmp_path)
    assert reading.refused({"verb": "brief"}, A).code == "no_reflection"
    assert reading.refused({"verb": "answer", "answer": {}}).code == "invalid"
    reading.cancel.set()
    reading.end()


# ── What the bridge starts ────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def started(tmp_path, monkeypatch):
    """What `build_status_handler` hands the reader, on a rack whose tmux only records."""
    held: list[Rack] = []
    rack, httpd = build_rack(tmp_path, monkeypatch, lesson_reader=lambda made: held.append(made) or SessionReader(made, tmp_path))
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    yield rack, held[0], _record_tmux(monkeypatch)
    httpd.shutdown()
    httpd.server_close()


def test_it_starts_in_the_runs_own_checkout_with_one_fixed_line_and_the_lineage(started, tmp_path, monkeypatch) -> None:
    rack, made, calls = started
    checkout = tmp_path / "recipe-box"
    checkout.mkdir()
    monkeypatch.setattr(rack.handler.lead, "repository_root", lambda key: str(checkout) if key == "known" else None)
    status, _ = made.start(FIRST_PROMPT, {"id": A}, "known")
    assert status == 201
    (argv,) = [call for call in calls if "new-session" in call]
    assert argv[argv.index("-c") + 1] == str(checkout)
    assert any(shlex.quote(FIRST_PROMPT) in part for part in argv) and not any("--permission-mode" in part for part in argv)
    assert json.loads(argv[-1]) == {"id": A}
    monkeypatch.setattr(main_module.ProfileRegistry, "pick_launch", lambda *_asked, **_kinds: None)
    assert made.start(FIRST_PROMPT, {"id": A}, "known")[0] == 503


def test_a_held_pane_whose_agent_ended_is_no_live_session(started, monkeypatch) -> None:
    _, made, _ = started
    monkeypatch.setattr(main_module, "read_tmux_sessions", lambda: None)
    assert made.live() is None
    panes = {"vc-1": {"lineage": {"id": A}}, "vc-2": {"lineage": {"id": "b"}, "exited": True}, "vc-3": {}}
    monkeypatch.setattr(main_module, "read_tmux_sessions", lambda: panes)
    assert made.live() == {A: "vc-1"}


# ── Its two commands ──────────────────────────────────────────────────────────────────────────────────────────────


def test_the_commands_its_brief_names_are_the_ones_that_work(tmp_path, monkeypatch) -> None:
    sent: list[object] = []
    monkeypatch.setattr("tldrack.lessons.cli.call", lambda path, said, **_more: sent.append((path, said)) or {"text": "Read."})
    run = CliRunner()
    assert run.invoke(lesson, ["brief"]).output == "Read.\n"
    file = tmp_path / "answer.json"
    file.write_text(json.dumps(ANSWERS["none"]), encoding="utf-8")
    assert "Taken." in run.invoke(lesson, ["answer", str(file)]).output
    assert run.invoke(lesson, ["answer", "-"], input=json.dumps(ANSWERS["none"])).exit_code == 0
    answer = ("/lessons/session", {"verb": "answer", "answer": ANSWERS["none"]})
    assert sent == [("/lessons/session", {"verb": "brief"}), answer, answer]
    for bad, why in (("{nope", "not JSON"), (" " * (LESSON_ANSWER_MAX_BYTES + 1), "at most")):
        refused = run.invoke(lesson, ["answer", "-"], input=bad)
        assert refused.exit_code == 1 and why in refused.output
    assert len(sent) == 3
    assert {"lesson"} <= main_module.main.commands.keys() and "Run `tldrack lesson brief`" in FIRST_PROMPT


def test_a_session_takes_a_run_by_name_and_hears_what_became_of_it(monkeypatch) -> None:
    row = {"run": "R0102-ab12", "repository": "recipe-box-1a2b3c4d", "title": "Recipes", "reflection": None, "friction": True}
    replies: dict[str, dict] = {"runs": {"runs": [row, {**row, "friction": False}], "next_before_run": "R0102-ab12"}}
    sent: list[dict] = []
    monkeypatch.setattr(
        "tldrack.lessons.cli.call", lambda _path, said, **_more: sent.append(said) or replies.get(said["verb"], {})
    )
    run = CliRunner()
    listed = run.invoke(lesson, ["runs"]).output
    assert listed.count("Recipes") == 2 and listed.count("nothing to learn from") == 1 and "There are more" in listed
    replies["runs"] = {"runs": [], "next_before_run": None}
    assert "No finished run" in run.invoke(lesson, ["runs"]).output
    replies["reflect"] = {"run": row}
    assert "tldrack lesson brief" in run.invoke(lesson, ["reflect", row["run"]]).output
    replies["reflect"] = {"run": {**row, "friction": False}}
    assert "nothing to learn from" in run.invoke(lesson, ["reflect", row["run"]]).output
    assert "Given back" in run.invoke(lesson, ["leave"]).output
    assert sent[2:] == [{"verb": "reflect", "run": row["run"]}] * 2 + [{"verb": "leave"}]


def test_a_session_that_reads_no_run_is_told_so(tmp_path, monkeypatch) -> None:
    rack, httpd = build_rack(tmp_path, monkeypatch, lesson_reader=lambda made: SessionReader(made, tmp_path / "reflections"))
    rack.switches.save({"set": {"lead_lessons": True}})
    try:
        env = {"TLDRACK_STATUS_PORT": str(rack.port), "TMUX_PANE": PANE_OF["rs-dev-a"]}
        refused = CliRunner().invoke(lesson, ["brief"], env=env)
        assert refused.exit_code == 1 and lesson_session.OVER in refused.output and MISSING not in refused.output
    finally:
        httpd.shutdown()
        httpd.server_close()
