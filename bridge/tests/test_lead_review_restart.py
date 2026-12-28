"""A run's reviews from its launch to its end, when the bridge dies on the way, and beside a run that has none.

Two claims, for chosen steps, for the final review and for both, under AUTO-MERGE and MANUAL-MERGE:

- **Opting in changes no authority.** The same path is walked by a run with reviews and by one without: every refusal, merge,
  close and end is the same, and what the first adds is only its own words. The run without makes no call.
- **A death loses no call and repeats none.** The bridge dies at each moment of a review, before and after it was sent. The next
  one starts from the file as it was at that moment, and the review that is there is the one it uses.

A DEATH IS A COPY OF THE FILE (`Rack.photo`), taken while the first bridge is in the middle of its work. The next bridge is
built anew on the copy: nothing in memory comes with it, and nothing the first one still writes reaches it. The world stays:
the sessions, GitHub, the checkouts and the lead's key on disk.

The reviewer is a script made here that counts its launches (`test_lead_step_review.py` `CLIENT`). Git and GitHub's outcomes are
`lead_fakes.py`. No model, no login and no other host: nothing here says that a review finds anything.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from lead_fakes import build, ok
from test_lead_review_policy import PRIVATE, WAIT
from test_lead_step_review import CLIENT, FAILING, Steps, evidence, in_background
from test_reviewer import Unheld, stream
from tldrack import main as main_module
from tldrack.findings import FindingStore
from tldrack.lead.final_review import FinalReview
from tldrack.profiles import SHED_ENV
from tldrack.rack_db import RackDb
from tldrack.review_login import write_login
from tldrack.reviewer import ReviewLogin

#: The operator's choice in each mode. `steps`: a change step and a report step.
MODES: dict[str, dict] = {
    "steps": {"steps": ["1.2", "1.3"], "final": False},
    "final": {"steps": [], "final": True},
    "both": {"steps": ["1.2", "1.3"], "final": True},
}
CALLS = {"steps": 2, "final": 1, "both": 3}
#: What an answer may carry only because its run has reviews.
ADDED = ("review", "final_review", "note")
#: In the delivered change and the saved report, and nowhere else: evidence, which only a reviewer may be sent.
EVIDENCE = "heron_signal"

#: `Rack.die`, on a thread of the bridge.
pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
every_mode = pytest.mark.parametrize("mode", MODES)


class Died(SystemExit):
    """The bridge stopped here. A thread that raises it ends without a word, as one of a dead process."""


class Rack(Steps):
    """Both modes on one bridge, as main.py builds them, in a world that outlives it."""

    def __init__(self, tmp_path: Path) -> None:
        tmp_path.mkdir(exist_ok=True)
        self.reviewers: list = []
        self.frozen, self.over = threading.Event(), threading.Event()
        self.checkout = ""
        super().__init__(tmp_path)

    def open(self) -> None:
        super().open()
        reviews = self.reviews  # this bridge's own, also once another one has started
        self.final = FinalReview(
            self.service.runs,
            lambda: reviews,
            self.reviewer.store,
            FindingStore(self.service.runs.db),
            plan_of=lambda key: self.plan if self.plan and key == self.plan["key"] else None,
            findings_on=lambda: False,
            checkout=lambda _run, _fetch: self.checkout,
            clock=self.clock,
        )
        reviews.plug(end=self.final.at_end)
        self.reviewers.append(self.reviewer)

    # ── A death, and the bridge after it ──

    def photo(self) -> None:
        """The file as a bridge that dies now leaves it."""
        self.left = self.folder / f"left-{len(self.reviewers)}.sqlite"
        with closing(sqlite3.connect(self.service.runs.db.path)) as now, closing(sqlite3.connect(self.left)) as copy:
            now.backup(copy)

    def die(self, *_args, **_named) -> bool:
        self.photo()
        raise Died

    def freeze(self) -> bool:
        """`die` on a thread that others wait for: they too do nothing more until the test is over (`close_all`)."""
        self.photo()
        self.frozen.set()
        self.over.wait(WAIT)
        raise Died

    def next_bridge(self) -> None:
        self.service, _, _ = build(self.folder, self.clock, fake=self.fake, db=RackDb(self.left))
        self.service.bridge = replace(self.service.bridge, plan_for_path=self.mirrored)
        self.restart()

    def close_all(self) -> None:
        self.hold(False)
        self.over.set()
        for reviewer in self.reviewers:
            reviewer.stop()

    # ── The run ──

    def begun(self, mode: str | None, merge: str = "auto", **choice) -> tuple[str, str]:
        """A run launched in this mode, or the launch every plan always had."""
        if mode is None:
            lead = ok(self.launch())["session"]
            run_id = self.start(lead)["run"]
        else:
            lead, run_id = self.run(**{**MODES[mode], **choice})
        ok(self.service.handle("merge-mode", {"lead": lead, "merge": merge}, None))
        return lead, run_id

    def delivering(self, lead: str, run_id: str) -> tuple[str, str]:
        """The worker of S1, which delivers 1.2, and the commit it made."""
        worker = self.spawned(lead, run_id)
        self.checkout = str(self.tree(run_id))
        return worker, self.commit(run_id, text=f"one\n{EVIDENCE}\nthree\n")

    def merged_by_the_operator(self, run_id: str, head: str) -> None:
        self.fake.worktree.worker(self.branch(run_id)).update(pr_state="merged", pr_head=head)
        self.fake.gh.pr.update(state="MERGED", headRefOid=head)

    def summaries(self, run_id: str) -> list[dict]:
        return self.view(run_id)["summaries"]


@pytest.fixture
def racks(tmp_path, monkeypatch):
    """Makes a world of its own at each call."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    made: list[Rack] = []

    def another() -> Rack:
        made.append(Rack(tmp_path / f"world-{len(made)}"))
        return made[-1]

    yield another
    for rack in made:
        rack.close_all()


@pytest.fixture
def rack(racks) -> Rack:
    return racks()


# ── Opting in changes no authority ───────────────────────────────────────────


def walk(rack: Rack, mode: str | None, merge: str) -> tuple[str, str, list, dict]:
    """A run from its launch to its end, past every refusal on the way: its lead, its id, each (verb, status, answer), and
    what became of the work."""
    lead, run_id = rack.begun(mode, merge)
    said: list[tuple[str, int, dict]] = []

    def ask(verb: str, step: str | None = None) -> None:
        said.append((verb, *rack.service.handle(verb, {"step": step} if step else {}, lead)))

    worker, head = rack.delivering(lead, run_id)
    for verb in ("merge", "close"):  # nothing is delivered yet
        ask(verb, "S1")
    ask("end")
    rack.ready(run_id, worker, head)
    green, rack.fake.gh.pr["statusCheckRollup"] = rack.fake.gh.pr["statusCheckRollup"], FAILING
    for verb in ("merge", "close"):
        ask(verb, "S1")
    rack.fake.gh.pr["statusCheckRollup"] = green
    rack.fake.git.clean = False
    ask("close", "S1")
    rack.fake.git.clean = True
    ask("merge", "S1")
    if merge == "manual":  # refused: the operator merges it
        rack.merged_by_the_operator(run_id, head)
    ask("close", "S1")
    ask("close", "S1")
    writer = rack.spawned(lead, run_id, "S2", plan_step="1.3", kind="report")
    ask("close", "S2")
    ok(rack.service.handle("report", {"text": f"# Found\n\nThe label is kept: {EVIDENCE}.\n"}, writer))
    ask("close", "S2")
    ask("end")
    ask("end")
    rack.settle()
    became = {
        "merges": len(rack.fake.gh.merges()),
        "killed": rack.fake.killed,
        "steps": [
            [step[name] for name in ("step_id", "state", "close_facts", "merged")] for step in rack.service.runs.steps(run_id)
        ],
        "run": rack.service.runs.run(run_id)["state"],
        "plan": rack.plan["plan"],
        "spawned": [spawn["name"] for spawn in rack.fake.spawned],
        "worktrees": len(rack.fake.worktree.creates),
    }
    return lead, run_id, said, became


def plain(rack: Rack, run_id: str, said: object) -> str:
    """Without what differs between two worlds: a run's id, a commit's and the directory."""
    text = json.dumps(said, default=str, indent=1).replace(str(rack.folder), "DIR")
    return re.sub(r"\b[0-9a-f]{7,40}\b", "SHA", text.replace(run_id, "RUN").replace(run_id.lower(), "RUN"))


@pytest.mark.parametrize("merge", ["auto", "manual"])
@every_mode
def test_a_run_with_reviews_is_refused_merged_closed_and_ended_as_one_without(racks, mode, merge):
    control, rack = racks(), racks()
    _lead, plain_run, wanted, wanted_end = walk(control, None, merge)
    assert (control.launches, control.asked, control.rows()) == ([], 0, []), (
        "no reviews chosen: nobody even asks whether one can run"
    )
    assert not any(name in body for _verb, _status, body in wanted for name in ADDED)
    assert control.service.state_view()["ended_runs"] == [], "and an ended run has nothing to show"

    rack.finds()  # every report says there is a defect
    lead, run_id, said, end = walk(rack, mode, merge)
    bare = [(verb, status, {name: body[name] for name in body if name not in ADDED}) for verb, status, body in said]
    assert plain(rack, run_id, bare) == plain(control, plain_run, wanted)
    assert plain(rack, run_id, end) == plain(control, plain_run, wanted_end)
    assert end["merges"] == (1 if merge == "auto" else 0) and end["run"] == "ended"
    assert [status for verb, status, _body in said if verb == "end"] == [409, 200, 403], "its key went with the run"

    view = rack.view(run_id)
    assert len(rack.launches) == view["calls_used"] == len(view["summaries"]) == CALLS[mode]
    assert {one["target"]["kind"] for one in view["summaries"]} == {"steps": {"step"}, "final": {"final"}}.get(
        mode, {"step", "final"}
    )
    for one in view["summaries"]:
        assert (one["state"], one["counts"]["defects"], one["list_usd"]) == ("finished", 1, 0.09), (
            "what it found and what it used"
        )
    assert rack.log == []


@every_mode
def test_no_word_of_the_evidence_or_the_report_leaves_the_reviews_own_route(rack, mode):
    rack.finds()
    lead, run_id, said, _end = walk(rack, mode, "auto")
    assert len(rack.packets) == CALLS[mode] and all(EVIDENCE in json.dumps(packet) for packet in rack.packets)
    for one in rack.summaries(run_id):
        assert PRIVATE in json.dumps(rack.reviewer.store.detail(one["review"]).report)
    with rack.service.runs.db.read() as conn:
        names = [
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
        ]
        kept = [tuple(row) for name in names if name != "review_reports" for row in conn.execute(f"SELECT * FROM {name}")]
    told = [said, rack.service.state_view(), rack.service.runs.history(run_id, 200), rack.service.hook_prompt(lead), rack.log]
    typed = [rack.fake.typed, rack.fake.pushes, rack.fake.pages, rack.fake.spawned, rack.fake.worktree.reports]
    for text in (json.dumps(told, default=str), repr(typed), repr(kept)):
        assert PRIVATE not in text and EVIDENCE not in text


@every_mode
def test_a_review_starts_no_other(rack, mode):
    """The reviewer has no session and no approval, and a report with a defect asks for no second look."""
    rack.finds()
    walk(rack, mode, "auto")
    for _ in range(3):
        rack.service.tick()
    rack.settle()
    assert len(rack.launches) == CALLS[mode] and len(rack.fake.spawned) == 1 and len(rack.service.runs.runs(open_only=False)) == 1
    with rack.service.runs.db.read() as conn:
        (approved,) = conn.execute("SELECT COUNT(*) FROM lead_sessions WHERE reviews IS NOT NULL").fetchone()
    assert approved == 1


# ── No switch or no login: no call, whatever the environment holds ───────────


def keyed(rack: Rack, monkeypatch) -> None:
    """What a real bridge reviews with (main.py `bridge_review_setup`), on a machine whose shell holds every paid key."""
    for name in SHED_ENV:
        monkeypatch.setenv(name, "sk-" + "ant-api03-" + "invented" * 4)

    class Profiles:
        default_of_kind = staticmethod(lambda _kind: "one")
        cli_path = staticmethod(lambda _profile: str(rack.bench.client))

    def setup():
        real = main_module.bridge_review_setup(Profiles(), rack.bench.plans, lambda _account: rack.bench.usage)
        return replace(real, isolation=Unheld(), canary=lambda _isolation: True)

    rack.setup = setup


@pytest.mark.parametrize("missing", ["the login", "the switch"])
@every_mode
def test_with_no_login_or_no_switch_a_paid_key_in_the_environment_makes_no_call(rack, monkeypatch, mode, missing):
    keyed(rack, monkeypatch)
    if missing == "the switch":
        write_login(ReviewLogin("one", rack.bench.setup().login.token))
        launch = rack.launch

        def switched_off_after(**more):
            answered = launch(**more)
            rack.on = False
            return answered

        rack.launch = switched_off_after
    _lead, run_id, said, end = walk(rack, mode, "auto")
    assert end["run"] == "ended" and end["merges"] == 1, "it holds nobody"
    view = rack.view(run_id)
    reason = "no_login" if missing == "the login" else "off"
    assert {(one["state"], one["reason"]) for one in view["summaries"]} == {("skipped", reason)}
    assert len(view["summaries"]) == CALLS[mode] and view["calls_used"] == 0
    assert rack.launches == [] and rack.reviewer.store.history(None, limit=5).reviews == ()
    if missing == "the switch":
        assert rack.launch(reviews={**view["choice"]})[0] == 503, "and no launch may choose any"


def test_with_the_operators_login_the_same_bridge_does_call_and_hands_no_key_on(rack, monkeypatch):
    """The control of the test above: only the login was missing."""
    keyed(rack, monkeypatch)
    write_login(ReviewLogin("one", rack.bench.setup().login.token))
    seen = f"open({str(rack.folder / 'env')!r}, 'w').write(json.dumps(sorted(os.environ)))\n"
    rack.bench.does(seen + CLIENT.format(here=str(rack.folder), private=PRIVATE, printed=stream("ANSWER")))
    _lead, run_id, _said, _end = walk(rack, "final", "auto")
    assert len(rack.launches) == 1 and rack.summaries(run_id)[0]["state"] == "finished"
    assert "ANTHROPIC_API_KEY" not in json.loads((rack.folder / "env").read_text())


# ── The bridge dies ──────────────────────────────────────────────────────────

#: The moment of a review, and what the next bridge has of it: (state, reason, sent), the calls it used, and the launches the
#: reviewer ever had.
MOMENTS = {
    "before it is reserved": (("finished", None, None), 1, 1),
    "reserved": (("incomplete", "interrupted", False), 0, 0),
    "its audit made": (("incomplete", "interrupted", False), 0, 0),
    "sent": (("incomplete", "interrupted", True), 1, 1),
    "answered": (("finished", None, None), 1, 1),
}
every_moment = pytest.mark.parametrize("moment", MOMENTS)


def dies_when(rack: Rack, mode: object, moment: str) -> None:
    """Break the bridge at a moment before the dispatch. `mode` is the object that gathers the evidence."""
    gather = mode._evidence
    if moment == "reserved":
        mode._evidence = rack.die
    elif moment == "its audit made":
        mode._evidence = lambda *args: replace(gather(*args), moved=rack.freeze)


def reading(one: dict) -> tuple:
    return one["state"], one.get("reason"), one.get("sent")


@every_moment
def test_a_death_during_a_steps_review_costs_no_second_call(rack, moment):
    wanted, used, launches = MOMENTS[moment]
    lead, run_id = rack.begun("steps", steps=["1.2"])
    worker, head = rack.delivering(lead, run_id)
    dies_when(rack, rack.mode, moment)
    if moment == "before it is reserved":
        rack.mode.review_step = rack.die
    rack.hold(moment == "sent")
    ok(rack.service.handle("ready", {"head": head, "title": "t", "body": "b"}, worker))
    if moment == "sent":
        rack.sent()
        rack.photo()
    elif moment == "its audit made":
        assert rack.frozen.wait(WAIT)
    else:
        rack.settle()
    if moment == "answered":
        rack.photo()

    rack.next_bridge()
    rack.pushed(run_id, head)
    assert rack.service.handle("ready", {"head": head, "title": "t", "body": "b"}, worker)[0] == 200, "said again, it is the same"
    rack.settle()
    merged = ok(rack.service.handle("merge", {"step": "S1"}, lead))
    assert f"eview of {head[:10]}" in merged["review"]
    ok(rack.service.handle("close", {"step": "S1"}, lead))
    (one,) = rack.summaries(run_id)
    assert reading(one) == wanted and one["revision"] == head
    assert rack.view(run_id)["calls_used"] == used and len(rack.launches) == launches
    assert len(rack.fake.gh.merges()) == 1 and rack.fake.killed == [worker]

    rack.photo()
    rack.next_bridge()  # and once more, with everything over
    assert rack.summaries(run_id) == [one] and len(rack.launches) == launches
    ok(rack.service.handle("end", {}, lead))
    assert len(rack.launches) == launches, "no final review was chosen"


@every_moment
def test_a_death_during_the_final_review_costs_no_second_call(rack, moment):
    wanted, used, launches = MOMENTS[moment]
    lead, run_id = rack.begun("final")
    worker, head = rack.delivering(lead, run_id)
    rack.ready(run_id, worker, head)
    ok(rack.service.handle("merge", {"step": "S1"}, lead))
    ok(rack.service.handle("close", {"step": "S1"}, lead))
    dies_when(rack, rack.final, moment)
    first = None
    assert rack.service.state_view()["ended_runs"] == []
    if moment == "before it is reserved":
        rack.reviews.plug(end=rack.die)
    elif moment == "answered":
        rack.service.runs.end = rack.die  # the review is over, and nobody heard of it
    if moment in ("sent", "its audit made"):
        rack.hold(moment == "sent")
        service = rack.service
        first, _answers = in_background(lambda: service.handle("end", {}, lead))
        if moment == "sent":
            rack.sent()
            rack.photo()
        else:
            assert rack.frozen.wait(WAIT)
    else:
        with pytest.raises(Died):
            rack.service.handle("end", {}, lead)

    rack.next_bridge()
    assert rack.service.runs.run(run_id)["state"] == "open", "the end that was cut off ended nothing"
    ended = ok(rack.service.handle("end", {}, lead))
    assert ended["state"] == "ended" and reading(ended["final_review"]) == wanted
    assert rack.service.handle("end", {}, lead)[0] == 403, "an end that is repeated reviews nothing"
    (one,) = rack.summaries(run_id)  # the ended run's, as the PLAN card shows it
    assert reading(one) == wanted and rack.view(run_id)["calls_used"] == used and len(rack.launches) == launches
    if first is not None:
        rack.hold(False)
        rack.over.set()
        first.join(WAIT)
        assert not first.is_alive() and len(rack.launches) == launches


@every_moment
def test_a_lead_that_died_with_the_bridge_is_resumed_into_the_same_reviews(rack, moment):
    """Both at once, as after a reboot: the operator's RESUME names no reviews, and the run keeps its own."""
    _wanted, used, launches = MOMENTS[moment]
    lead, run_id = rack.begun("both", steps=["1.2"], calls_max=2)
    worker, head = rack.delivering(lead, run_id)
    choice = rack.view(run_id)["choice"]
    dies_when(rack, rack.mode, moment)
    if moment == "before it is reserved":
        rack.mode.review_step = rack.die
    rack.hold(moment == "sent")
    ok(rack.service.handle("ready", {"head": head, "title": "t", "body": "b"}, worker))
    if moment == "sent":
        rack.sent()
        rack.photo()
    elif moment == "its audit made":
        assert rack.frozen.wait(WAIT)
    else:
        rack.settle()
    if moment == "answered":
        rack.photo()
    rack.fake.drop(lead)

    rack.next_bridge()
    rack.hold(False)
    resumed = ok(rack.launch(resume=run_id))
    assert resumed["reviews"] == choice == rack.view(run_id)["choice"] and rack.unbound(run_id) is None
    lead = resumed["session"]
    rack.pushed(run_id, head)
    ok(rack.service.handle("merge", {"step": "S1"}, lead))
    ok(rack.service.handle("close", {"step": "S1"}, lead))
    assert len(rack.launches) == launches and rack.view(run_id)["calls_used"] == used
    ended = ok(rack.service.handle("end", {}, lead))
    assert ended["final_review"]["state"] == "finished", "the final review still has its call"
    assert len(rack.launches) == launches + 1 and rack.view(run_id)["calls_used"] == used + 1


def test_the_final_review_after_a_restart_reads_the_steps_report_and_asks_for_none_again(rack):
    lead, run_id = rack.begun("both", steps=["1.2"])
    rack.finds()
    worker, head = rack.delivering(lead, run_id)
    rack.ready(run_id, worker, head)
    ok(rack.service.handle("merge", {"step": "S1"}, lead))
    (step,) = rack.summaries(run_id)
    rack.photo()
    rack.next_bridge()
    ok(rack.service.handle("close", {"step": "S1"}, lead))
    ok(rack.service.handle("end", {}, lead))
    final, same = rack.summaries(run_id)
    assert same == step and final["target"] == {"kind": "final"} and len(rack.launches) == 2
    read = evidence(rack.packets[1], "artifact")["The review of step S1"]
    assert f"of {head}, before this one." in read and PRIVATE in read
    for one in (final, same):
        assert rack.reviewer.store.detail(one["review"]).report is not None and one["list_usd"] == 0.09


# ── A replaced commit, and the cap ───────────────────────────────────────────


def test_each_replaced_commit_has_one_review_until_the_cap_and_the_final_keeps_its_own(rack):
    """Four commits of one step, a restart after each, and three calls: two for the step, and the final review's."""
    lead, run_id = rack.begun("both", steps=["1.2"], calls_max=3)
    worker, head = rack.delivering(lead, run_id)
    heads = [head]
    for n in range(4):
        if n:
            heads.append(rack.commit(run_id, text=f"one\n{EVIDENCE} {n}\nthree\n"))
        for _ in range(2):  # and each is said twice
            rack.ready(run_id, worker, heads[-1])
            rack.settle()
        rack.photo()
        rack.next_bridge()
    states = [(one["revision"], one["state"], one.get("reason")) for one in reversed(rack.summaries(run_id))]
    # Of the ones that used no call only the newest is shown.
    assert states == [(heads[0], "finished", None), (heads[1], "finished", None), (heads[3], "skipped", "calls_used")]
    merged = ok(rack.service.handle("merge", {"step": "S1"}, lead))
    assert "review" in merged and len(rack.launches) == 2
    ok(rack.service.handle("close", {"step": "S1"}, lead))
    assert ok(rack.service.handle("end", {}, lead))["final_review"]["state"] == "finished"
    assert len(rack.launches) == rack.view(run_id)["calls_used"] == 3


def test_a_commit_after_an_interrupted_review_is_reviewed_and_the_lost_call_stays_used(rack):
    lead, run_id = rack.begun("steps", steps=["1.2"], calls_max=2)
    worker, head = rack.delivering(lead, run_id)
    rack.hold()
    rack.ready(run_id, worker, head)
    rack.sent()
    rack.photo()
    rack.next_bridge()
    rack.hold(False)
    second, third = (rack.commit(run_id, text=f"one\n{word}\nthree\n") for word in ("second", "third"))
    for commit in (second, third):
        rack.ready(run_id, worker, commit)
        rack.settle()
    assert [reading(one) for one in reversed(rack.summaries(run_id))] == [
        ("incomplete", "interrupted", True),
        ("finished", None, None),
        ("skipped", "calls_used", None),
    ]
    assert len(rack.launches) == rack.view(run_id)["calls_used"] == 2
