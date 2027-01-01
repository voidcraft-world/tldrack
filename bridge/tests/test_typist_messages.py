"""A message between sessions in the queue it shares (pane_typist.py § A MESSAGE YIELDS, FOLLOWS AND ASKS AGAIN): never in front of
another owner's line, at home wherever its target is called now, asked for again before it goes; and what a LEAD reads, drops and
ends of the same queue (lead/service.py `LEAD_KINDS`). Every pane here is a fake."""

import sqlite3
import threading
import time

import pytest
from lead_fakes import CLAUDE_BOX, Clock, build, launch_and_start, ok, worker_appears

from tldrack import rack_db
from tldrack.lead.runs import WORKER_TAG
from tldrack.lead.service import LEAD_KINDS
from tldrack.pane_typist import (
    BACKGROUND_KINDS,
    BEHIND,
    COMPOSER,
    DRAFT_HOLD,
    FIRST_BRIEF_KIND,
    GONE,
    GONE_SECONDS,
    GUARD_FAILED,
    MAX_AGE_SECONDS,
    MESSAGE_KIND,
    NO_GUARD,
    RELINEAGED,
    STALE,
    STALE_SECONDS,
    TYPED_UNSEEN,
    UNSUBMITTED,
    PaneTypist,
    Ruling,
)
from tldrack.rack_db import RackDb

BOX = "────────────────\n❯  \n────────────────\n"
WAKE = '<rack-wake run="R1" n="1"/> S1 is ready.'
CODEX = f"› {COMPOSER}\n  ? for shortcuts\n"


def message(text: str = "the port moved to 7791", n: int = 1, sender: str = "rs-dev-a") -> str:
    return f'<session-message from="{sender}" id="m{n}"/> {text}'


def boxed(text: str) -> str:
    return BOX.replace("❯  ", f"❯ {text}")


def row(lineage: str = "id-t", state: str = "free", live: bool = True) -> dict:
    return {"live": live, "state": state, "lineage": {"id": lineage}, "profile": "a"}


class Panes:
    """Panes that take keys and an Enter as an agent's input does. `deaf`: an Enter is lost. `blind`: what was typed is not painted."""

    def __init__(self) -> None:
        self.screens: dict[str, str] = {}
        self.sent: list[tuple[str, str]] = []
        self.keys: list[tuple[str, str]] = []
        self.deaf = self.blind = False

    def run(self, argv: list[str]) -> bool:
        session = argv[argv.index("-t") + 1].strip("=:")
        if argv[-1] != "Enter":
            self.keys.append((session, argv[-1]))
            if not self.blind:
                self.screens[session] = boxed(argv[-1])
        elif not self.deaf and self.capture(session) != BOX:
            self.sent.append((session, self.screens[session].split("❯ ")[1].split("\n")[0]))
            self.screens[session] = BOX
        return True

    def capture(self, session: str) -> str:
        return self.screens.get(session, BOX)


class Queue:
    """One typist over one file. `again` is the bridge that comes after a restart."""

    def __init__(self, path, *, panes=None, clock=None, guard=True) -> None:
        self.path, self.panes, self.clock, self.log = path, panes or Panes(), clock or Clock(), []
        self.typist = PaneTypist(
            RackDb(path),
            capture=self.panes.capture,
            run=self.panes.run,
            sleep=lambda _seconds: None,
            clock=self.clock,
            log=self.log.append,
        )
        if guard:
            self.typist.guard(MESSAGE_KIND, lambda _item, _row: None)

    def again(self) -> "Queue":
        return Queue(self.path, panes=self.panes, clock=self.clock)

    def put(self, text=None, *, to="vc-2", lineage="id-t", kind=MESSAGE_KIND) -> int:
        return self.typist.queue(to, lineage, kind, text or message())

    def flush(self, rows=None, cli="claude", **more) -> list[int]:
        return [item["id"] for item in self.typist.flush(rows or {"vc-2": row()}, lambda _row: cli, **more)]

    def line(self, item: int) -> dict:
        return self.typist.line(item) or {}


@pytest.fixture
def queue(tmp_path):
    return Queue(tmp_path / "rack.sqlite")


# ── It yields ─────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", LEAD_KINDS + ("fix",))
def test_every_other_owners_line_goes_before_a_message_that_was_queued_first(queue, kind):
    first, other = queue.put(), queue.put(WAKE, kind=kind)
    assert queue.flush() == [other]
    assert queue.line(first)["last_hold"] == BEHIND, "its sender can read why it waits"
    assert queue.flush() == [first]


def test_a_held_message_holds_no_wake_and_a_held_wake_holds_the_message(queue):
    first = queue.put()
    queue.typist.guard(MESSAGE_KIND, lambda _item, _row: Ruling("its target is paused"))
    assert queue.flush() == [] and queue.line(first)["last_hold"] == "its target is paused"
    wake = queue.put(WAKE, kind="wake")
    assert queue.flush(rows={"vc-2": row(state="busy")}) == []
    assert queue.line(wake)["last_hold"] == "the agent is busy" and queue.line(first)["last_hold"] == BEHIND
    assert queue.flush() == [wake]


def test_messages_keep_their_own_order(queue):
    ids = [queue.put(message(n=n)) for n in range(3)]
    assert [queue.flush() for _ in ids] == [[item] for item in ids]


def test_a_message_whose_keys_are_in_the_input_is_finished_first(queue):
    queue.panes.deaf = True
    first = queue.put()
    assert queue.flush() == [] and queue.line(first)["last_hold"] == UNSUBMITTED
    wake = queue.put(WAKE, kind="wake")
    queue.panes.deaf = False
    assert queue.flush() == [first], "nothing can be typed past what is in the input"
    assert queue.flush() == [wake]
    assert queue.panes.keys == [("vc-2", message()), ("vc-2", WAKE)], "each typed once"


def test_a_restart_finishes_the_message_in_the_input_before_a_wake(queue):
    queue.panes.deaf = True
    first = queue.put()
    queue.flush()
    wake = queue.put(WAKE, kind="wake")
    queue.panes.deaf = False
    after = queue.again()
    assert [after.flush(), after.flush()] == [[first], [wake]]
    assert len(queue.panes.keys) == 2


def test_a_message_typed_and_not_written_down_is_found_behind_the_wake_it_blocks(queue):
    """The bridge stopped between the keys and its first write, so no row says that the draft in the input is the message."""
    first, wake = queue.put(), queue.put(WAKE, kind="wake")
    queue.panes.screens["vc-2"] = boxed(message())
    after = queue.again()
    assert after.flush() == [first], "entered on the sighting, in the pass that the draft held the wake"
    assert after.flush() == [wake]
    assert queue.panes.keys == [("vc-2", WAKE)], "the message was never typed again"


def test_a_persons_draft_is_never_taken_for_a_message(queue):
    first, wake = queue.put(), queue.put(WAKE, kind="wake")
    queue.panes.screens["vc-2"] = boxed("half a sentence of the operator")
    assert queue.flush() == [] and queue.panes.keys == [] and queue.panes.sent == []
    assert (queue.line(wake)["last_hold"], queue.line(first)["last_hold"]) == (DRAFT_HOLD, BEHIND)


def test_a_message_cleared_from_the_input_by_hand_stops_holding_the_wake(queue):
    queue.panes.blind = True
    first = queue.put()
    queue.flush()
    assert queue.line(first)["typed_at"] is not None and queue.panes.sent == []
    wake = queue.put(WAKE, kind="wake")
    queue.panes.blind = False
    queue.clock.now += GONE_SECONDS - 1
    assert queue.flush() == [] and queue.line(first)["last_hold"] == TYPED_UNSEEN, "it may not be painted yet"
    queue.clock.now += 1
    assert queue.flush() == [wake]
    assert queue.line(first)["dropped"] == GONE and queue.line(first)["delivered_at"] is None
    assert [text for _, text in queue.panes.keys] == [message(), WAKE]


def test_a_leads_own_typed_line_is_never_given_up_as_cleared(queue):
    queue.panes.blind = True
    wake = queue.put(WAKE, kind="wake")
    queue.flush()
    queue.clock.now += GONE_SECONDS * 10
    queue.flush()
    assert queue.line(wake)["dropped"] is None


def on(state: str) -> dict:
    return {"vc-2": row(state=state)}


def test_an_unrecorded_message_is_found_behind_a_wake_that_waits_for_a_background_agent(queue):
    """That wake never holds on the draft, so nobody would look: once the agent is free, the message would block it."""
    first, wake = queue.put(), queue.put(WAKE, kind="wake")
    queue.panes.screens["vc-2"] = boxed(message())
    assert queue.again().flush(on("background")) == [first]
    assert queue.flush() == [wake] and queue.panes.keys == [("vc-2", WAKE)]


@pytest.mark.parametrize("state", ["busy", "attention"])
@pytest.mark.parametrize("with_wake", [False, True])
def test_a_message_that_is_in_the_input_never_goes_stale_there(queue, state, with_wake):
    first = queue.put()
    wake = queue.put(WAKE, kind="wake") if with_wake else None
    queue.panes.screens["vc-2"] = boxed(message())
    queue.clock.now += STALE_SECONDS[MESSAGE_KIND] + 1
    assert queue.flush(on(state)) == [] and queue.line(first)["dropped"] is None
    assert queue.flush() == [first], "entered at the first moment that is safe"
    assert wake is None or queue.flush() == [wake]
    assert [text for _, text in queue.panes.keys] == ([WAKE] if with_wake else []), "it was never typed again"


def test_a_stale_message_whose_pane_cannot_be_read_waits_for_a_look_and_is_then_dropped_and_not_typed(queue):
    first = queue.put()
    queue.clock.now += STALE_SECONDS[MESSAGE_KIND] + 1
    read, queue.typist._capture = queue.typist._capture, lambda _session: None
    assert queue.flush() == [] and queue.line(first)["dropped"] is None
    looks = iter([None])
    queue.typist._capture = lambda session: next(looks, read(session))
    assert queue.flush() == [] and queue.line(first)["dropped"] == STALE and queue.panes.keys == []


def test_a_persons_draft_keeps_no_stale_message(queue):
    first = queue.put()
    queue.panes.screens["vc-2"] = boxed("half a sentence of the operator")
    queue.clock.now += STALE_SECONDS[MESSAGE_KIND] + 1
    queue.flush()
    assert queue.line(first)["dropped"] == STALE


class Stopped(BaseException):
    """The bridge stops here."""


def stopping(queue, at: int, *, after: bool) -> None:
    """Stop the bridge at the `at`th thing it does to tmux or to a line's row, before or after it took effect."""
    done = iter(range(10_000))

    def wrapped(call):
        def made(*args, **more):
            here = next(done) == at
            if here and not after:
                raise Stopped
            result = call(*args, **more)
            if here:
                raise Stopped
            return result

        return made

    for name in ("_run", "_capture", "_mark", "_settle"):
        setattr(queue.typist, name, wrapped(getattr(queue.typist, name)))


@pytest.mark.parametrize("state", ["free", "background"])
@pytest.mark.parametrize("with_wake", [False, True])
def test_a_bridge_that_stops_anywhere_sends_a_message_once_says_so_and_blocks_no_wake(tmp_path, state, with_wake):
    stops = 0
    for at in range(14):
        for after in (False, True):
            queue = Queue(tmp_path / f"{at}-{after}.sqlite")
            first = queue.put()
            stopping(queue, at, after=after)
            try:
                queue.flush(on(state))
            except Stopped:
                stops += 1
            wake = queue.put(WAKE, kind="wake") if with_wake else None
            queue = queue.again()
            for _ in range(6):
                queue.clock.now += GONE_SECONDS / 2
                queue.flush(on(state))
            queue.flush()  # a wake waits for this, and the message may stand behind it
            queue.flush()
            told = queue.line(first)
            assert [text for _, text in queue.panes.sent].count(message()) == 1, (at, after)
            assert [text for _, text in queue.panes.keys].count(message()) == 1, (at, after)
            assert told["delivered_at"] is not None and told["dropped"] is None, (at, after)
            assert wake is None or queue.line(wake)["delivered_at"] is not None, (at, after)
    assert stops >= 10


@pytest.mark.parametrize("kind", [*LEAD_KINDS, "fix", MESSAGE_KIND])
def test_only_a_messages_enter_is_written_down_before_it_is_pressed(queue, kind):
    item = queue.put(WAKE if kind != MESSAGE_KIND else message(), kind=kind)
    seen, press = [], queue.typist._run

    def run(argv):
        if argv[-1] == "Enter":
            seen.append(queue.line(item)["entered_at"] is not None)
        return press(argv)

    queue.typist._run = run
    assert queue.flush() == [item]
    assert seen == [kind == MESSAGE_KIND] and queue.line(item)["entered_at"] is not None


def test_a_stale_tell_is_dropped_without_a_look_at_its_pane(queue):
    tell = queue.put("<lead-message/> use 410", kind="tell")
    queue.panes.screens["vc-2"] = boxed("<lead-message/> use 410")
    queue.clock.now += STALE_SECONDS["tell"] + 1
    queue.typist._capture = lambda _session: pytest.fail("it looked")
    assert queue.flush() == [] and queue.line(tell)["dropped"] == STALE
    assert [item["id"] for item in queue.typist.take_dropped()] == [tell]


def test_a_lead_line_in_the_input_of_a_background_agent_is_left_to_its_owner(queue):
    wake = queue.put(WAKE, kind="wake")
    queue.panes.screens["vc-2"] = boxed(WAKE)
    assert queue.flush(on("background")) == [] and queue.line(wake)["last_hold"] == "the agent is background"
    assert queue.panes.sent == []


def test_a_message_goes_stale_behind_a_held_line_too_and_no_lead_is_told(queue):
    brief = queue.typist.queue("vc-2", None, FIRST_BRIEF_KIND, "<lead-message/> brief")  # never pinned: held for good
    first = queue.put()
    queue.clock.now += STALE_SECONDS[MESSAGE_KIND]
    queue.flush()
    assert queue.line(first)["dropped"] is None
    queue.clock.now += 1
    queue.flush()
    assert queue.line(first)["dropped"] == STALE and queue.line(brief)["dropped"] is None
    assert queue.typist.take_dropped() == [], "its receipt is its row"


def test_the_limits_of_a_message():
    assert STALE_SECONDS[MESSAGE_KIND] == 2 * 3600 and STALE_SECONDS["tell"] == 20 * 60
    assert STALE_SECONDS[MESSAGE_KIND] < MAX_AGE_SECONDS and set(BACKGROUND_KINDS) == {"tell", MESSAGE_KIND}


@pytest.mark.parametrize("cli", ["claude", "codex"])
@pytest.mark.parametrize(
    ("state", "goes"), [("free", True), ("background", True), ("busy", False), ("attention", False), ("unknown", False)]
)
def test_where_a_message_may_be_typed(queue, cli, state, goes):
    queue.typist._capture = lambda _session: CODEX if cli == "codex" else BOX
    queue.typist._send = lambda *_sent: None
    item = queue.put()
    assert queue.flush({"vc-2": row(state=state)}, cli) == ([item] if goes else [])


def test_a_background_session_with_something_over_its_composer_gets_nothing(queue):
    item = queue.put()
    for screen in (BOX + "Approve this command?", "✻ Pondering… (esc to interrupt)\n" + BOX, "Do you trust these files?\n" + BOX):
        queue.panes.screens["vc-2"] = screen
        assert queue.flush({"vc-2": row(state="background")}) == []
    assert queue.panes.keys == [] and queue.line(item)["dropped"] is None


def test_the_hook_settles_a_message_wherever_it_stands(queue):
    """Somebody pressed Enter on one that no row says was typed: it may not be typed a second time."""
    other, mine, wake = queue.put(message(n=1)), queue.put(message(n=2)), queue.put(WAKE, kind="wake")
    assert queue.typist.note_prompt("vc-2", message(n=2)) == mine
    assert queue.typist.note_prompt("vc-2", message(n=2)) is None, "once"
    assert queue.typist.note_prompt("vc-2", message(n=3)) is None
    assert queue.line(mine)["receipt"] == "hook"
    assert [queue.flush(), queue.flush()] == [[wake], [other]]


def pasted(text: str) -> str:
    return f'<pasted_content id="ab12">\n{text}\n</pasted_content id="ab12">'


def test_the_hook_settles_a_message_that_claude_wrapped_as_a_paste(queue):
    queue.panes.blind = True
    first = queue.put()
    queue.flush()
    assert queue.typist.note_prompt("vc-2", pasted(message(n=2))) is None, "another message"
    assert queue.typist.note_prompt("vc-2", pasted(message())) == first
    assert queue.line(first)["receipt"] == "hook"


@pytest.mark.parametrize("kind", [*LEAD_KINDS, "fix"])
def test_the_hook_settles_every_other_line_as_before(queue, kind):
    item = queue.put(WAKE, kind=kind)
    assert queue.typist.note_prompt("vc-2", pasted(WAKE)) is None
    assert queue.typist.note_prompt("vc-2", "  " + WAKE) == item


def test_a_hook_for_a_message_being_typed_settles_it_though_a_wake_was_queued_meanwhile(queue):
    first = queue.put()
    press = queue.panes.run

    def run(argv):
        pressed = press(argv)
        if argv[-1] == "Enter":
            queue.put(WAKE, kind="wake")
            assert queue.typist.note_prompt("vc-2", message()) == first
        return pressed

    queue.typist._run = run
    assert queue.flush() == [first] and queue.line(first)["receipt"] == "hook"


def test_the_log_has_names_and_ids_and_never_the_text(queue):
    queue.put(message("walrus kites"))
    queue.flush({"vc-2": row(state="busy")})
    queue.flush({"vc-3": row()})
    assert queue.log and not [said for said in queue.log if "walrus" in said or "session-message" in said]


@pytest.mark.parametrize("more", [{"lineage": None}, {"lineage": "id-t", "keep": True}, {"lineage": "id-t", "after": 1}])
def test_a_message_is_always_pinned_and_neither_bound_nor_kept(queue, more):
    with pytest.raises(ValueError, match="pinned to its target"):
        queue.typist.queue("vc-2", more.pop("lineage"), MESSAGE_KIND, message(), **more)
    assert queue.typist.pending() == []


# ── It follows its session ────────────────────────────────────────────────────────────────────────────────────────


def test_a_rename_moves_the_messages_of_that_agent_alone(queue):
    mine, stranger, wake = queue.put(), queue.put(message(n=2), lineage="id-old"), queue.put(WAKE, kind="wake")
    done = queue.put(message(n=3))
    queue.typist.drop(done, "x")
    assert queue.typist.move_waiting("vc-2", "atlas", "id-t", kinds=(MESSAGE_KIND,)) == [mine]
    assert queue.line(mine)["session"] == "atlas"
    assert {queue.line(item)["session"] for item in (stranger, wake, done)} == {"vc-2"}
    assert queue.flush({"atlas": row()}) == [mine]


def test_a_move_is_part_of_its_callers_transaction(queue):
    mine = queue.put()
    with pytest.raises(RuntimeError), queue.typist.transaction() as conn:
        assert queue.typist.move_waiting("vc-2", "atlas", "id-t", kinds=(MESSAGE_KIND,), conn=conn) == [mine]
        raise RuntimeError("the rename failed")
    assert queue.line(mine)["session"] == "vc-2"


def test_a_message_typed_under_the_old_name_is_entered_under_the_new_one(queue):
    queue.panes.deaf = True
    mine = queue.put()
    queue.flush()
    queue.panes.deaf = False
    queue.panes.screens["atlas"] = queue.panes.screens.pop("vc-2")
    queue.typist.move_waiting("vc-2", "atlas", "id-t", kinds=(MESSAGE_KIND,))
    assert queue.flush({"atlas": row()}) == [mine] and len(queue.panes.keys) == 1


@pytest.mark.parametrize("taken", [False, True], ids=["the old name is free", "another agent wears it"])
def test_a_flush_finds_a_target_that_was_renamed_outside_the_rack(queue, taken):
    first, second = queue.put(), queue.put(message(n=2))
    rows = {"atlas": row(), **({"vc-2": row("id-new")} if taken else {})}
    assert [queue.flush(rows), queue.flush(rows)] == [[first], [second]]
    assert {session for session, _ in queue.panes.sent} == {"atlas"} and queue.line(second)["session"] == "atlas"


def test_a_reused_name_gets_nothing_and_the_row_says_so(queue):
    item = queue.put()
    assert queue.flush({"vc-2": row("id-new")}) == [] and queue.panes.keys == []
    assert queue.line(item)["dropped"] == "name reused"


def test_a_target_that_is_gone_or_named_twice_is_not_guessed(queue):
    item = queue.put()
    for rows in ({"other": row("id-x")}, {"atlas": row(), "borealis": row()}, {"atlas": row(live=False)}):
        assert queue.flush(rows) == [] and queue.line(item)["session"] == "vc-2"
        assert queue.line(item)["last_hold"] == "the session is not live"


def test_a_session_that_takes_another_lineage_keeps_its_messages_and_only_them(queue):
    mine, wake, stranger = queue.put(), queue.put(WAKE, kind="wake"), queue.put(lineage="id-other", to="vc-3")
    with queue.typist.transaction() as conn:
        queue.typist.move_lineage("id-t", "id-run", kinds=(MESSAGE_KIND,), conn=conn)
    assert [queue.line(item)["lineage"] for item in (mine, wake, stranger)] == ["id-run", "id-t", "id-other"]
    queue.typist.drop(wake, "x")
    queue.flush()  # with rows read before the change
    assert queue.line(mine)["last_hold"] == RELINEAGED and queue.line(mine)["dropped"] is None
    assert queue.flush({"vc-2": row("id-run")}) == [mine]


def test_no_other_owners_line_follows_a_lineage(queue):
    tell = queue.put("<lead-message/> use 410", kind="tell")
    assert queue.flush({"atlas": row()}) == [] and queue.line(tell)["session"] == "vc-2"


# ── It is asked for again ─────────────────────────────────────────────────────────────────────────────────────────


def test_the_guard_is_asked_only_when_the_line_would_go_and_with_both_rows(queue):
    asked = []
    queue.typist.guard(MESSAGE_KIND, lambda item, at: asked.append((item["id"], at["lineage"]["id"])))
    item = queue.put()
    queue.flush({"vc-2": row(state="busy")})
    queue.panes.screens["vc-2"] = boxed("a draft")
    queue.flush()
    assert asked == []
    queue.panes.screens["vc-2"] = BOX
    assert queue.flush() == [item] and asked == [(item, "id-t")]


def test_a_guard_can_hold_a_message_or_drop_it(queue):
    says = [Ruling("its target is paused"), Ruling("switched off", drop=True)]
    queue.typist.guard(MESSAGE_KIND, lambda _item, _row: says.pop(0))
    item, other = queue.put(), queue.put(message(n=2))
    assert queue.flush() == [] and queue.line(item)["last_hold"] == "its target is paused"
    says.append(None)
    assert queue.flush() == [other], "a dropped line uses up nobody's turn"
    assert queue.line(item)["dropped"] == "switched off" and queue.panes.keys == [("vc-2", message(n=2))]


@pytest.mark.parametrize("broken", [True, False], ids=["a guard that fails", "no guard"])
def test_a_question_that_nobody_answers_holds_the_message_and_nobody_else(tmp_path, broken):
    queue = Queue(tmp_path / "rack.sqlite", guard=False)
    if broken:
        queue.typist.guard(MESSAGE_KIND, lambda _item, _row: 1 / 0)
    item, other = queue.put(), queue.put(to="vc-3", lineage="id-3", kind="tell", text="<lead-message/> use 410")
    assert queue.flush({"vc-2": row(), "vc-3": row("id-3")}) == [other]
    assert queue.line(item)["last_hold"] == (GUARD_FAILED if broken else NO_GUARD)


def test_a_draft_begun_while_the_guard_was_asked_is_not_typed_into(queue):
    def slow(_item, _row):
        queue.panes.screens["vc-2"] = boxed("the operator began to type")

    queue.typist.guard(MESSAGE_KIND, slow)
    item = queue.put()
    assert queue.flush() == [] and queue.panes.keys == [] and queue.line(item)["last_hold"] == DRAFT_HOLD


def test_a_line_in_the_input_is_entered_without_asking_again(queue):
    queue.panes.deaf = True
    item = queue.put()
    queue.flush()
    queue.panes.deaf = False
    queue.typist.guard(MESSAGE_KIND, lambda _item, _row: Ruling("switched off", drop=True))
    assert queue.flush() == [item]


# ── Its owner takes the kind back ─────────────────────────────────────────────────────────────────────────────────


def test_dropping_the_kind_leaves_every_other_line_and_one_in_an_input(queue):
    queue.panes.deaf = True
    typed = queue.put(to="vc-9", lineage="id-9")
    queue.flush({"vc-9": row("id-9")})
    waiting = [queue.put(), queue.put(to="vc-3", lineage="id-3")]
    wake = queue.put(WAKE, kind="wake")
    assert queue.typist.drop_kind(MESSAGE_KIND, "switched off") == waiting
    assert [item["id"] for item in queue.typist.pending()] == [typed, wake]
    assert queue.again().typist.drop_kind(MESSAGE_KIND, "switched off") == [], "typed before a restart is typed too"


def test_dropping_the_kind_for_one_target(queue):
    mine, other = queue.put(), queue.put(lineage="id-3", to="vc-3")
    assert queue.typist.drop_kind(MESSAGE_KIND, "it takes none now", lineage="id-t") == [mine]
    assert queue.line(other)["dropped"] is None


def test_dropping_the_kind_never_takes_the_line_a_flush_is_typing(queue):
    item, dropped = queue.put(), []
    keys = queue.panes.run

    def run(argv):
        if argv[-1] == "Enter":  # from another thread, as the switch's route would
            thread = threading.Thread(target=lambda: dropped.append(queue.typist.drop_kind(MESSAGE_KIND, "switched off")))
            thread.start()
            thread.join(5)
        return keys(argv)

    queue.typist._run = run
    assert queue.flush() == [item] and dropped == [[]] and queue.line(item)["dropped"] is None


def test_a_drop_by_id_takes_only_the_kinds_its_owner_names(queue):
    item = queue.put()
    assert queue.typist.drop(item, "dropped by the lead", sessions={"vc-2"}, kinds=LEAD_KINDS) is None
    assert queue.typist.drop(item, "taken back", kinds=(MESSAGE_KIND,))["id"] == item


def test_a_flush_of_one_session_leaves_the_others(queue):
    mine, other = queue.put(), queue.put(to="vc-3", lineage="id-3")
    rows = {"vc-2": row(), "vc-3": row("id-3")}
    assert queue.flush(rows, only="vc-3") == [other] and queue.line(mine)["last_hold"] is None
    assert queue.flush(rows) == [mine]


# ── The LEAD that shares the queue ────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def rack(tmp_path):
    service, fake, clock = build(tmp_path)
    service.typist.guard(MESSAGE_KIND, lambda _item, _row: None)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2"))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    service.tick()
    return service, fake, clock, lead, run_id, worker


def lineage_of(fake, session):
    return next(r["lineage"]["id"] for r in fake.rows if r["session"] == session)


def test_a_leads_wake_lands_though_a_message_to_it_is_held(rack):
    service, fake, _, lead, run_id, worker = rack
    service.typist.guard(MESSAGE_KIND, lambda _item, _row: Ruling("not now"))
    item = service.typist.queue(lead, lineage_of(fake, lead), MESSAGE_KIND, message())
    service.tick()
    fake.typed.clear()
    service.runs.ask(run_id, "S1", worker, "410 or 404?", blocking=True)
    service.tick()
    assert [(session, text[:10]) for session, text in fake.typed] == [(lead, "<rack-wake")]
    assert service.typist.line(item)["delivered_at"] is None


def test_a_lead_neither_reads_nor_drops_nor_ends_another_sessions_message(rack):
    """A target can become a worker while a message waits. Its LEAD learns nothing of it: a run holds its own lines alone."""
    service, fake, clock, lead, run_id, worker = rack
    fake.panes[worker] = CLAUDE_BOX.replace("❯", "❯ the operator is typing", 1)
    item = service.typist.queue(worker, lineage_of(fake, worker), MESSAGE_KIND, message("walrus kites"))
    service.tick()
    clock.now += 600
    status = ok(service.handle("status", {}, lead))
    assert "walrus" not in str(status) and f"T-{item}" not in str(status)
    assert status["queued"] == []
    assert service.typist.line(item)["last_hold"] is not None and service._waiting() == {}, "no step's line says that one waits"
    code, refused = service.handle("drop", {"queued": f"T-{item}"}, lead)
    assert code == 409 and "walrus" not in str(refused)
    told = ok(service.handle("tell", {"step": "S1", "text": "use 410"}, lead))
    assert told["ahead"] == 0, "the tell goes first"
    ok(service.handle("tell", {"step": "S1", "text": "use 404", "supersede": True}, lead))
    assert service.typist.line(item)["dropped"] is None
    for step in ("S1", "S2"):
        service.runs.update_step(run_id, step, state="abandoned")
    ok(service.handle("end", {"report": "done"}, lead))
    assert [line["id"] for line in service.typist.pending()] == [item]


def test_a_message_is_typed_with_no_run_open(tmp_path):
    service, fake, _ = build(tmp_path)
    service.typist.guard(MESSAGE_KIND, lambda _item, _row: None)
    fake.row("vc-2", "id-t")
    service.typist.queue("vc-2", "id-t", MESSAGE_KIND, message())
    service.tick()
    assert fake.typed == [("vc-2", message())]


def test_a_stale_message_raises_nothing_to_a_lead(rack):
    service, fake, clock, lead, run_id, worker = rack
    fake.row(worker, lineage_of(fake, worker), parent=lineage_of(fake, lead), state="busy")
    item = service.typist.queue(worker, lineage_of(fake, worker), MESSAGE_KIND, message())
    clock.now += STALE_SECONDS[MESSAGE_KIND] + 1
    service.tick()
    assert service.typist.line(item)["dropped"] == STALE
    assert [event for event in service.runs.history(run_id) if event["kind"] == "undelivered"] == []


# ── A flush that is asked for ─────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def service(tmp_path):
    service, fake, _ = build(tmp_path)
    service.typist.guard(MESSAGE_KIND, lambda _item, _row: None)
    for session, lineage in (("vc-2", "id-t"), ("vc-3", "id-3")):
        fake.row(session, lineage)
        service.typist.queue(session, lineage, MESSAGE_KIND, message())
    return service, fake


def test_a_flush_that_is_asked_for_types_at_once_and_only_where_it_is_asked(service):
    lead, fake = service
    assert lead.flush_now(1.0, session="vc-3") is True and [session for session, _ in fake.typed] == ["vc-3"]
    assert lead.flush_now(1.0) is True and [session for session, _ in fake.typed] == ["vc-3", "vc-2"]


def test_a_flush_that_cannot_have_the_lock_says_so_and_types_nothing(service):
    lead, fake = service
    with lead._typing:
        began = time.monotonic()
        said: list[bool] = []
        asking = threading.Thread(target=lambda: said.append(lead.flush_now(0.05)), daemon=True)  # one that never gives up hangs
        asking.start()
        asking.join(timeout=10)
        assert said == [False]
        assert time.monotonic() - began < 2
    assert fake.typed == [] and len(lead.typist.pending()) == 2
    assert lead.flush_now(0.05) is True, "the lock was never left held"


def test_a_flush_that_fails_is_logged_by_its_kind_and_leaves_the_lock_and_the_lines(service, monkeypatch):
    lead, fake = service
    monkeypatch.setattr(lead.typist, "flush", lambda *_a, **_k: 1 / 0)
    assert lead.flush_now(1.0) is False and not lead._typing.locked()
    assert len(lead.typist.pending()) == 2


def test_flushes_asked_for_together_type_each_line_once(service):
    lead, fake = service
    threads = [threading.Thread(target=lambda: lead.flush_now(5.0)) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(session for session, _ in fake.typed) == ["vc-2", "vc-3"]


# ── Who leads and who works (lead/runs.py `RunRoles`) ─────────────────────────────────────────────────────────────


def test_the_lead_and_its_worker_are_known_and_a_plain_session_is_neither(rack):
    service, fake, _, lead, run_id, worker = rack
    roles = service.runs.run_roles()
    boss, hand = lineage_of(fake, lead), lineage_of(fake, worker)
    assert roles.is_lead(boss) and not roles.is_worker(lead, boss)
    assert roles.is_worker(worker, hand, boss) and not roles.is_lead(hand)
    assert roles.is_worker("renamed", hand), "by its lineage, whatever it is called"
    assert roles.is_worker("vc-7", "id-new", hand), "what a worker started"
    assert not roles.is_worker("vc-2", "id-t") and not roles.is_worker("vc-2", "id-t", "id-parent")
    assert not roles.is_worker("vc-8", "id-new", boss), "a LEAD may start a session that is no worker"
    assert roles.leads == frozenset(service.runs.lead_identities())


def test_a_worker_is_known_from_its_spawn_before_any_tick(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = service.runs.step(run_id, "S1")["worker_session"]
    boss = lineage_of(fake, lead)
    assert service.role_of(session) is None, "the watcher has not seen it"
    roles = service.runs.run_roles()
    assert roles.is_worker(session, "id-w", boss)
    assert not roles.is_worker(session, "id-w", "id-else") and not roles.is_worker(session, "id-w")


def test_a_worker_is_one_for_good_after_its_step_and_its_run(rack):
    service, fake, _, lead, run_id, worker = rack
    hand = lineage_of(fake, worker)
    for step in ("S1", "S2"):
        service.runs.update_step(run_id, step, state="abandoned")
    ok(service.handle("end", {"report": "done"}, lead))
    assert service.role_of(worker) is None, "the cache forgets it"
    roles = service.runs.run_roles()
    assert roles.is_worker(worker, hand) and roles.is_lead(lineage_of(fake, lead))


def test_a_worker_that_a_new_spawn_replaced_is_still_known(rack):
    """A spawn takes the last worker's lineage off the step. The brief that was typed to it still has it."""
    service, fake, _, lead, run_id, worker = rack
    hand = lineage_of(fake, worker)
    with service.runs.db.write() as conn:
        conn.execute("UPDATE lead_steps SET worker_lineage = NULL, state = 'spawning' WHERE step_id = 'S1'")
    assert service.runs.run_roles().is_worker("renamed", hand)


def test_a_line_that_is_no_leads_makes_nobody_a_worker(tmp_path):
    service, _, _ = build(tmp_path)
    service.typist.queue("fix-1", "id-f", FIRST_BRIEF_KIND, "<rack-fix/> You are the agent of one fix job.")
    service.typist.queue("vc-2", "id-t", MESSAGE_KIND, message(f"{WORKER_TAG} from=x/> quoted"))
    assert service.runs.run_roles().workers == frozenset()


def test_a_held_run_is_known_until_it_is_lifted_or_over(rack):
    service, fake, _, lead, run_id, worker = rack
    boss = lineage_of(fake, lead)
    assert not service.runs.run_roles().is_held(boss)
    ok(service.handle("hold", {"reason": "stop here"}, lead))
    assert service.runs.run_roles().is_held(boss) and not service.runs.run_roles().is_held(lineage_of(fake, worker))
    ok(service.handle("resume", {"operator_said": "go on"}, lead))
    assert not service.runs.run_roles().is_held(boss)


# ── The table ─────────────────────────────────────────────────────────────────────────────────────────────────────


def tell_row(conn, item, press="p1", sender="id-a", code=None):
    conn.execute(
        "INSERT INTO session_tells (id, press, asked, at, sender_lineage, sender_session, target_lineage, target_session, text, code)"
        " VALUES (?, ?, 'atlas', 0, ?, 'vc-1', 'id-t', 'vc-2', 'hello', ?)",
        (item, press, sender, code),
    )


def test_one_press_queues_one_message_and_a_refused_one_may_be_tried_again(tmp_path):
    db = RackDb(tmp_path / "rack.sqlite")
    with db.write() as conn:
        tell_row(conn, 1, code="limit")
        tell_row(conn, 2, code="limit")
        tell_row(conn, 3)
        tell_row(conn, 4, sender="id-b")
    with pytest.raises(sqlite3.IntegrityError), db.write() as conn:
        tell_row(conn, 5)


def test_a_populated_file_from_before_the_table_keeps_its_queue(tmp_path):
    (rung,) = [at for at, script in enumerate(rack_db.MIGRATIONS) if "CREATE TABLE session_tells" in script]
    path = tmp_path / "rack.sqlite"
    conn = sqlite3.connect(path, isolation_level=None)
    for script in rack_db.MIGRATIONS[:rung]:
        conn.executescript(script)
    conn.execute(f"PRAGMA user_version = {rung}")
    conn.execute(
        "INSERT INTO typed_queue (session, lineage, kind, text, queued_at) VALUES ('vc-2', 'id-t', 'wake', ?, 0)", (WAKE,)
    )
    conn.close()
    with RackDb(path).read() as conn:
        assert conn.execute("SELECT text FROM typed_queue").fetchone()[0] == WAKE
        assert conn.execute("SELECT COUNT(*) FROM session_tells").fetchone()[0] == 0
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
