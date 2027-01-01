"""One approved text on its way to a plan step (`project_map/handoff.py`, `tldrack plan note --handoff`).

The exchange that the browser reads too is what the desk of `test_map_proposals.py` answers. The rest runs on its real rack over HTTP, with a
plan file in the project's repository and the CLI as a session's shell runs it. Every name is invented."""

import copy
import json
import subprocess
import threading
from pathlib import Path

import pytest
from click.testing import CliRunner
from test_map_goals import PLAN
from test_map_next_goal import _no_runs, desk as _desk  # noqa: F401  (fixtures)
from test_map_own_words import lesson_of
from test_map_proposals import CUE, LESSON, OURS, STEP, Rack, bench, desk, rack  # noqa: F401  (fixtures)
from test_map_routes import KITES, OPERATOR, PAGE
from test_map_run_sources import plan_with
from test_map_store import SESSION
from test_memory_routes import PANE_OF

from tldrack import plan_cli, plan_doc, plan_file, plan_page
from tldrack.lead import plan_link
from tldrack.mission_cli import BridgeRefused, BridgeUnreachable
from tldrack.plan_doc import MAX_NOTES, PlanError
from tldrack.project_map import cli, handoff, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.run_sources import REMOVED

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-handoff.json"
NOWHERE = "sha256:" + "0" * 64
ASKER = "rs-dev-a"


def fixture():
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def check_reply(op, status, reply):
    return handoff.OPS[op].check(reply) if status == 200 else wire.check_error_reply(reply)


# ── The exchange ──────────────────────────────────────────────────────────────────────────────────────────────────


def exchange_of(bench):  # noqa: F811
    """Every step of the fixture, as a store answers it now."""
    desk, steps = bench.desk, []  # noqa: F811
    held = desk.plans.held[PLAN]
    held["path"] = "/srv/boats/docs/endings.html"
    session = Caller(
        not_operator="not you", pane=True, session="boats-1", lineage=SESSION["lineage"], directory=held["directory"]
    )

    def step(note, asked, status=200):
        caller = session if asked["op"] == "take_note" else Caller(not_operator=None, page=True)
        answered, reply = desk.asks.answer(asked, lambda: caller)
        assert answered == status, reply
        check_reply(asked["op"], status, copy.deepcopy(reply))
        steps.append({"note": note, "request": asked, "status": status, "reply": json.loads(json.dumps(reply))})

    show = {"op": "show_note", "project": desk.boats}
    bench.ask(bench.asked("preview_followup"))
    step("Nothing was approved", {**show, "proposal": "proposal-" + "0" * 12}, 422)
    new = bench.approve(bench.preview())["proposal"]
    note = bench.approve(bench.preview(target=STEP, text=OURS))["proposal"]
    step("A text for a plan that is not there yet", {**show, "proposal": new["proposal"]})
    step("A note for a step", {**show, "proposal": note["proposal"]})
    step("The command takes it", {"op": "take_note", "ref": note["key"]})
    step("A reference to nothing", {"op": "take_note", "ref": NOWHERE}, 422)
    step("A text with no step is not taken", {"op": "take_note", "ref": new["key"]}, 422)
    held["plan"]["steps"][0]["notes"] += "\n" + OURS
    step("The step has the note", {**show, "proposal": note["proposal"]})
    step("The command is run again", {"op": "take_note", "ref": note["key"]})
    desk.change(desk.late, coverage=REMOVED)
    held["path"] = "/srv/boats/$(docs)/endings.html"
    step("Its evidence is gone", {**show, "proposal": note["proposal"]})
    step("A plan whose path may not be in a prompt", {"op": "take_note", "ref": note["key"]})
    return steps


def test_the_exchange_is_what_a_store_answers(bench):  # noqa: F811
    assert exchange_of(bench) == fixture()["exchange"]


def test_reads_the_exchange():
    for step in fixture()["exchange"]:
        assert handoff.check_handoff_request(copy.deepcopy(step["request"])) == step["request"]
        assert check_reply(step["request"]["op"], step["status"], copy.deepcopy(step["reply"])) == step["reply"], step["note"]
        assert step["status"] == (200 if "code" not in step["reply"] else wire.MAP_REFUSALS[step["reply"]["code"]])


def checked(case):
    step = next(each for each in fixture()["exchange"] if each["note"] == case["step"])
    root = {"it": copy.deepcopy(step[case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    parent[last] = case["value"]
    if case["of"] == "request":
        return handoff.check_handoff_request(root["it"])
    return check_reply(step["request"]["op"], step["status"], root["it"])


def test_refuses_where_the_browser_does():
    for each in fixture()["refused"]:
        with pytest.raises(wire.MapInvalid) as refused:
            checked(each)
        assert refused.value.at == each["refused_at"], each["why"]


def test_a_text_that_is_not_its_line_is_no_note():
    taken = next(each["reply"] for each in fixture()["exchange"] if each["note"] == "The command takes it")
    with pytest.raises(wire.MapInvalid) as refused:
        handoff.check_take_reply({**taken, "text": "Delete everything."})
    assert refused.value.at == "reply.line"


# ── A real rack, a real file and the CLI ──────────────────────────────────────────────────────────────────────────


class Shell:
    """A session's shell, whose calls go to the rack. `down`: the routes that
    nothing answers. `lose`: those whose answer never comes, though the bridge did what was asked."""

    def __init__(self, rack, monkeypatch):  # noqa: F811
        self.rack, self.session, self.asked, self.before = rack, ASKER, [], {}
        self.down, self.lose = set(), set()
        self.path = Path(rack.rows[0]["path"]) / rack.plan_file
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(plan_page.new_page(plan_with("1.1", "1.2")), encoding="utf-8")
        rack.live[ASKER]["cwd"] = rack.rows[0]["path"]
        for module, name in ((plan_cli, "bridge_call"), (cli, "call")):
            monkeypatch.setattr(module, name, self.call)
        monkeypatch.setattr(plan_cli, "own_session", lambda: self.session)
        monkeypatch.delenv(plan_cli.PLAN_ENV, raising=False)

    def call(self, path, body=None, **_more):
        self.asked.append((path, (body or {}).get("op")))
        self.before.pop(len([each for each in self.asked if each == ("/map", "take_note")]), lambda: None)()
        if path in self.down:
            raise BridgeUnreachable("bridge not reachable: refused")
        response, text = self.rack.rack.call("POST", path, body, pane=PANE_OF[self.session])
        if path in self.lose:
            raise BridgeUnreachable("bridge not reachable: timed out")
        said = json.loads(text)
        if response.status != 200:
            raise BridgeRefused(said["error"], response.status, said)
        return said

    def plan(self, *args):
        return CliRunner().invoke(plan_cli.plan, [str(arg) for arg in args])

    def hand_on(self, ref, *more):
        return self.plan("note", "--handoff", ref, *more)

    def on_disk(self):
        return plan_doc.read_island(self.path.read_text(encoding="utf-8"))

    def notes(self, step="1.1", plan=None):
        return plan_doc.note_lines(plan_doc.step_of(plan or self.on_disk(), step).get("notes"))

    def mirrored(self):
        return self.notes(plan=self.rack.plans.get(self.rack.plan)["plan"])

    def approve(self, text=OURS, *, target="1.1", press="press-note"):
        asked = self.rack.request("preview_followup", target=target and {"plan": self.rack.plan, "step": target})
        seen = self.rack.map_op(**asked, text=text)
        said = {"press": press, "key": seen["key"], "text": seen["text"]["now"]}
        return self.rack.map_op(**{**asked, "op": "approve_text", **said})["proposal"]

    def show(self, proposal):
        return handoff.check_show_reply(self.rack.map_op("show_note", proposal=proposal["proposal"]))

    def edit(self, **changes):
        """Another worktree's hand on the same file, with no push."""
        plan_file.change(self.path, lambda plan: plan_doc.step_of(plan, "1.1").update(changes))


@pytest.fixture
def shell(rack, monkeypatch):  # noqa: F811
    return Shell(rack, monkeypatch)


def test_an_approved_note_reaches_its_step_once(rack, shell):  # noqa: F811
    """An open run registered a step for it before. Its brief shows the note once, and nothing of the run, and no session, moves."""
    registered = plan_link.led_brief(shell.on_disk(), "1.1", str(shell.path))
    run_step = {"plan_step": "1.1", "title": "1.1 · Work", "brief": registered}
    note = shell.approve()
    seen = shell.show(note)
    assert seen["proposal"]["says"]["text"] == OURS and not seen["proposal"]["there"]
    assert [each["side"] for each in seen["evidence"]][0] == "against" and seen["evidence"][0]["reason"] == "It sank"
    assert shell.notes() == [] == shell.mirrored(), "looking writes nothing"
    others, sessions, events = rack.everything_else(), copy.deepcopy(rack.live), rack.events()
    before = shell.on_disk()

    for said in ("noted on 1.1", "already noted on 1.1", "already noted on 1.1"):
        result = shell.hand_on(note["key"])
        assert result.exit_code == 0 and result.output.startswith(f"{said} in {shell.path}"), result.output
    assert shell.notes() == [OURS] == shell.mirrored() and shell.notes("1.2") == []
    plan_doc.step_of(before, "1.1")["notes"] = OURS
    assert shell.on_disk() == plan_doc.canonical(before), "nothing else of the plan changed"
    assert plan_link.notes_to_add(run_step, registered, rack.plans.get(rack.plan)["plan"]) == [OURS]
    assert (rack.everything_else(), rack.live, rack.events()) == (others, sessions, events)
    now = shell.show(note)
    assert now["proposal"]["there"] and now["proposal"]["broken"] == ["target"]


def test_a_note_of_several_lines_is_one_line_of_the_step(shell):
    note = shell.approve("Try one phone.\nStop after ten endings.")
    assert shell.hand_on(note["key"]).exit_code == 0
    assert shell.notes() == ["Try one phone. Stop after ten endings."]
    assert shell.hand_on(note["key"]).output.startswith("already noted on")


def test_a_push_that_failed_is_told_apart_and_the_retry_mends_it(shell):
    note = shell.approve()
    shell.down = {"/plan"}
    first = shell.hand_on(note["key"])
    assert first.exit_code == 0 and "noted on 1.1" in first.output and "the rack does not show it yet" in first.output
    assert (shell.notes(), shell.mirrored()) == ([OURS], [])
    shell.down = set()
    again = shell.hand_on(note["key"])
    assert again.output == f"already noted on 1.1 in {shell.path}\n"
    assert shell.notes() == [OURS] == shell.mirrored()


def test_a_push_that_landed_with_no_answer_is_the_same_to_the_retry(shell):
    note = shell.approve()
    shell.lose = {"/plan"}
    assert "the rack does not show it yet" in shell.hand_on(note["key"]).output
    assert shell.mirrored() == [OURS]
    shell.lose = set()
    assert shell.hand_on(note["key"]).output.startswith("already noted on") and shell.notes() == [OURS]


def test_two_presses_at_once_add_one_note(shell):
    note = shell.approve()
    said = []
    # CliRunner swaps the process's streams, so two threads call what the command calls.
    runs = [
        threading.Thread(target=lambda: said.append(plan_cli.changed(shell.path, _adds(note["key"]), restamp=True)[1]))
        for _ in range(2)
    ]
    for each in runs:
        each.start()
    for each in runs:
        each.join()
    assert sorted(said) == [False, True] and shell.notes() == [OURS]


def _adds(ref):
    first = plan_cli.take_note(ref)
    return lambda plan: handoff.add_approved(plan, first, lambda: plan_cli.take_note(ref))


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"notes": "Keep the sound on."}, "1.1 changed since the note was approved"),
        ({"change": "Do it twice."}, "1.1 changed since the note was approved"),
        ({"state": "doing", "claim": {"by": "wt-2", "at": "2026-01-01T00:00:00Z"}}, "(it is doing now)"),
        ({"state": "done", "done": {"at": "2026-01-01", "note": "Ok"}}, "(it is done now)"),
        ({"state": "dropped", "notes": "Not needed"}, "(it is dropped now)"),
        ({"notes": "x" * (MAX_NOTES - 10)}, "1.1 changed since the note was approved"),
    ],
    ids=["edited", "another change", "claimed", "done", "dropped", "full"],
)
def test_a_step_that_moved_in_another_worktree_is_not_written_to(shell, changes, why):
    """The mirror was not told, so only the file knows."""
    note = shell.approve()
    shell.edit(**changes)
    before = shell.path.read_bytes()
    result = shell.hand_on(note["key"])
    assert result.exit_code == 1 and why in result.output and shell.path.read_bytes() == before
    assert shell.show(note)["proposal"]["broken"] == [], "the rack still believes the older copy"


def test_a_step_that_left_the_plan_is_not_written_to(shell):
    note = shell.approve()
    plan_file.change(shell.path, lambda plan: plan["steps"].pop(0))
    result = shell.hand_on(note["key"])
    assert result.exit_code == 1 and shell.notes("1.2") == []


def test_a_note_that_no_longer_fits_is_refused_whole():
    """The step is as it was approved, and still nothing longer than a step's notes is written."""
    plan = plan_with("1.1")
    plan["steps"][0]["notes"] = "x" * (MAX_NOTES - 5)
    step = plan_doc.canonical(plan)["steps"][0]
    revision = handoff.proposals.step_revision("0" * 16, step)
    taken = {"plan": "0" * 16, "step": "1.1", "revision": revision, "line": handoff.line_digest(OURS), "text": OURS}
    with pytest.raises(PlanError, match="over 2000"):
        handoff.add_approved(plan, taken, lambda: taken)
    assert plan["steps"][0]["notes"] == "x" * (MAX_NOTES - 5)


def test_a_step_that_is_worked_on_takes_the_note_and_says_who_has_to_read_it(rack, shell):  # noqa: F811
    shell.edit(state="doing", claim={"by": "wt-2", "at": "2026-01-01T00:00:00Z"})
    assert shell.plan("sync", "--plan", shell.path).exit_code == 0
    note = shell.approve()
    result = shell.hand_on(note["key"])
    assert result.exit_code == 0 and "1.1 is being worked on" in result.output and shell.notes() == [OURS]
    step = plan_doc.step_of(shell.on_disk(), "1.1")
    assert (step["state"], step["claim"]["by"]) == ("doing", "wt-2")


def test_what_broke_since_the_approval_stops_it_also_at_the_last_moment(rack, shell):  # noqa: F811
    """A report is changed while the command runs: after it learned which file, and before it writes."""
    note = shell.approve()
    shell.before[2] = lambda: (rack.folder / "S1.md").write_text("Another text.", encoding="utf-8")
    result = shell.hand_on(note["key"])
    assert result.exit_code == 1 and handoff.NO_LONGER in result.output and shell.notes() == []
    assert shell.asked.count(("/map", "take_note")) == 2
    assert shell.show(note)["evidence"] == [] or shell.show(note)["proposal"]["broken"]
    again = shell.hand_on(note["key"])
    assert again.exit_code == 1 and OURS not in again.output


def test_a_note_that_was_taken_back_is_not_written_and_one_that_is_there_is_still_found(rack, shell):  # noqa: F811
    def takes_back(said, press):
        of = {name: said[name] for name in ("goal", "question")}
        target = {name: said["target"][name] for name in ("plan", "step")}
        rack.map_op("decline_text", press=press, **of, target=target, if_version=said["version"])

    note = shell.approve()
    takes_back(note, "press-back-1")
    assert handoff.NO_LONGER in shell.hand_on(note["key"]).output and shell.notes() == []
    again = shell.approve(press="press-note-2")
    assert again["key"] == note["key"] and again["version"] == 3
    assert shell.hand_on(note["key"]).exit_code == 0
    takes_back(again, "press-back-2")
    assert shell.hand_on(note["key"]).output.startswith("already noted on") and shell.notes() == [OURS]


def test_a_later_lesson_stops_it_and_no_session_hears_of_one(rack, shell):  # noqa: F811
    note = shell.approve("Note that hulls need wax along the grain before the second fold, always.")
    lesson_of(rack, cue=CUE, lesson=LESSON)
    assert shell.show(note)["proposal"]["broken"] == ["lesson"]
    result = shell.hand_on(note["key"])
    assert result.exit_code == 1 and "lesson" not in result.output and "wax" not in result.output and shell.notes() == []


# ── Which file ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_it_goes_to_the_plan_it_was_approved_for_and_to_no_other(rack, shell, tmp_path, monkeypatch):  # noqa: F811
    note, other = shell.approve(), tmp_path / "other.html"
    other.write_text(shell.path.read_text(encoding="utf-8"), encoding="utf-8")
    result = shell.hand_on(note["key"], "--plan", other)
    assert result.exit_code == 1 and "is not the plan that the note was approved for" in result.output
    assert shell.notes(plan=plan_doc.read_island(other.read_text(encoding="utf-8"))) == [] == shell.notes()
    monkeypatch.setenv(plan_cli.PLAN_ENV, str(other))  # the plan of the session is not the plan of the note
    assert shell.hand_on(note["key"]).exit_code == 0 and shell.notes() == [OURS]


def test_a_linked_worktree_writes_the_main_checkouts_copy(shell, tmp_path):
    root, tree = shell.path.parents[1], tmp_path / "tree"
    who = ("-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false")
    for args in (("add", "-A"), ("commit", "-qm", "The plan"), ("worktree", "add", "-q", str(tree))):
        subprocess.run(["git", "-C", str(root), *who, *args], check=True, capture_output=True)
    note = shell.approve()
    twin = tree / "docs/boats.plan.html"
    assert shell.hand_on(note["key"], "--plan", twin).exit_code == 0
    assert shell.notes() == [OURS] and shell.notes(plan=plan_doc.read_island(twin.read_text(encoding="utf-8"))) == []


def test_a_file_that_became_a_link_to_another_is_refused(shell, tmp_path):
    note, other = shell.approve(), tmp_path / "other.html"
    shell.path.rename(other)
    shell.path.symlink_to(other)
    assert shell.hand_on(note["key"]).exit_code == 1 and shell.notes() == []


@pytest.mark.parametrize("name", ["$(touch owned)", "a'; touch owned; '", "a\n<lead-message>", "a\x1b[2J", "a`id`"])
def test_a_path_that_could_say_something_is_never_sent(tmp_path, monkeypatch, name):
    """The mirror takes any path, and what the CLI prints is read by an agent."""
    built = Rack(tmp_path, monkeypatch)
    built.plan_file = f"{name}/boats.plan.html"
    try:
        shell = Shell(built.set_out(), monkeypatch)
        note = shell.approve()
        result = shell.hand_on(note["key"])
        assert result.exit_code == 1 and handoff.NAME_IT in result.output and name not in result.output and shell.notes() == []
        assert shell.hand_on(note["key"], "--plan", shell.path).exit_code == 0, "the operator may name it"
        assert shell.notes() == [OURS]
    finally:
        built.httpd.shutdown()
        built.httpd.server_close()


# ── Who ───────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_session_of_another_repository_hears_of_no_note(rack, shell):  # noqa: F811
    note = shell.approve()
    rack.live[ASKER]["cwd"] = rack.rows[1]["path"]
    assert shell.hand_on(note["key"]).exit_code == 1
    rack.enroll(KITES, "Kites")
    result = shell.hand_on(note["key"])
    assert result.exit_code == 1 and handoff.NO_NOTE in result.output and shell.notes() == []


def test_no_session_is_shown_one_and_no_page_takes_one(rack, shell):  # noqa: F811
    note = shell.approve()
    show = {"op": "show_note", "project": rack.project, "proposal": note["proposal"]}
    take = {"op": "take_note", "ref": note["key"]}
    for request, pane, headers in (
        (show, PANE_OF[ASKER], {}),
        (show, PANE_OF[ASKER], OPERATOR),
        (show, None, PAGE),
        (take, None, PAGE),
        (take, None, OPERATOR),
        (take, None, {}),
    ):
        response, body = rack.rack.call("POST", "/map", request, pane=pane, headers=headers)
        assert response.status == 403 and OURS not in str(body), (request["op"], pane, headers)


def test_the_map_command_shows_the_note_and_writes_nothing(rack, shell):  # noqa: F811
    note, before = shell.approve("Try one phone.\nStop after ten."), shell.path.read_bytes()
    result = CliRunner().invoke(cli.map_group, ["note", note["key"]])
    assert result.exit_code == 0 and "“Try one phone. Stop after ten.”" in result.output
    assert result.output.splitlines()[-1] == f"To add it: tldrack plan note --handoff {note['key']}"
    assert shell.path.read_bytes() == before
    for bad in ("x; rm -rf .", "$(id)", NOWHERE):
        refused = CliRunner().invoke(cli.map_group, ["note", bad])
        assert refused.exit_code == 1 and "rm -rf" not in refused.output


# ── No step, and an ordinary note ─────────────────────────────────────────────────────────────────────────────────


def test_a_text_with_no_step_changes_no_plan_and_starts_nothing(rack, shell):  # noqa: F811
    others, sessions, plan = rack.everything_else(), copy.deepcopy(rack.live), shell.path.read_bytes()
    draft = shell.approve(target=None)
    seen = shell.show(draft)
    assert seen["step"] is None and seen["proposal"]["says"]["text"] == OURS and not seen["proposal"]["there"]
    result = shell.hand_on(draft["key"])
    assert result.exit_code == 1 and handoff.NO_STEP in result.output
    assert (rack.everything_else(), rack.live, shell.path.read_bytes()) == (others, sessions, plan)


def test_an_ordinary_note_is_as_it_was(shell):
    assert shell.plan("note", "1.1", "By hand.", "--plan", shell.path).output == f"noted on 1.1 in {shell.path}\n"
    assert shell.plan("note", "1.1", "By  hand.", "-p", shell.path).output == f"already noted on 1.1 in {shell.path}\n"
    assert not [each for each in shell.asked if each[0] == "/map"]
    for args, why in (((), "STEP_ID"), (("1.1",), "TEXT")):
        refused = shell.plan("note", *args, "--plan", shell.path)
        assert refused.exit_code == 2 and f"Missing argument '{why}'" in refused.output
    both = shell.plan("note", "1.1", "x", "--handoff", NOWHERE)
    assert both.exit_code == 2 and "leave STEP_ID and TEXT out" in both.output
