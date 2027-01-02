"""The bridge's typist (pane_typist.py): it types only into a free agent's empty input, and a queued
line is pinned to the agent it was meant for."""

import json
import sqlite3
import textwrap
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest
from dev_page import DEV_SETTINGS
from lead_fakes import Clock

from tldrack import main as main_module
from tldrack.decision_secret import DecisionSecret
from tldrack.icons import SessionIconStore

from tldrack.ledger.claude_fold import PEER_TAGS, origin_of
from tldrack.pane_typist import (
    COMPOSER,
    DRAFT_HOLDS,
    KEYS_REFUSED,
    LINE_MAX,
    MAX_AGE_SECONDS,
    ORPHANED,
    RACK_TAGS,
    STALE,
    STALE_SECONDS,
    SUBMIT_TRIES,
    TYPED_UNSEEN,
    UNSUBMITTED,
    PaneTypist,
    claude_draft,
    claude_ready,
    decide_typing,
    input_box,
    one_line,
    plain,
    holds_draft,
    still_drafted,
    submit,
    submitted,
    type_line,
    typed_intact,
    undimmed,
)
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.rack_db import MIGRATIONS, RackDb

BOX = "────────────────\n❯  \n────────────────\n"


@pytest.mark.parametrize(
    "cli, state, pane, held",
    [
        ("claude", "free", BOX, False),
        ("claude", "busy", BOX, True),
        ("claude", "background", BOX, True),
        ("claude", "attention", BOX, True),
        ("claude", None, BOX, True),
        ("claude", "free", BOX.replace("❯  ", "❯ a draft"), True),
        ("claude", "free", "user@mac ~ % ", True),
        ("claude", "free", "", True),
        ("codex", "free", f"› {COMPOSER}", False),
        ("codex", "free", "› half typed", True),
        ("codex", "free", f"Do you trust the files in this folder?\n{COMPOSER}", True),
        ("shell", "free", BOX, True),
    ],
)
def test_decide_typing(cli, state, pane, held):
    assert (decide_typing(cli, state, pane) is not None) is held


def test_draft_reader_and_one_line():
    assert claude_draft(BOX) == ""
    assert claude_draft(BOX.replace("❯  ", "❯ fix the\nnav bar")) == "fix the nav bar", "a multi-line draft"
    assert one_line("a\nb\n\nc") == "a b c" and len(one_line("x" * 5000)) == 2000


@pytest.mark.parametrize(
    ("line", "intact"),
    [
        ("<lead-message/> use 410", True),
        ("<lead-message/> пиши 410 ✓", True),
        ("<lead-message/> " + "x" * (LINE_MAX - 16), True),  # exactly LINE_MAX, marker included
        ("<lead-message/> " + "x" * (LINE_MAX - 15), False),  # one over: one_line would cut it
        ("<lead-message/> two\nlines", False),
        ("<lead-message/> two  spaces", False),
        ("<lead-message/> a\ttab", False),
        ("<lead-message/> ends in a space ", False),
        ("<lead-message/> \x1b[2J", False),  # an escape: a key, not a character
    ],
)
def test_typed_intact_is_a_line_the_typist_types_exactly_as_written(line, intact):
    assert typed_intact(line) is intact
    assert (one_line(line) == line) is intact or not line.isprintable()


def test_flush_types_once_and_drops_a_line_meant_for_another_agent(tmp_path):
    typed = []
    panes = {"wt-a": BOX, "wt-b": BOX}
    typist = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=panes.get, send=lambda s, cli, text: typed.append((s, text)))
    typist.queue("wt-a", "id-a", "tell", "<lead-message/> one")
    typist.queue("wt-a", "id-a", "tell", "<lead-message/> two")
    typist.queue("wt-b", "id-b", "tell", "<lead-message/> for b")
    rows = {
        "wt-a": {"live": True, "state": "free", "lineage": {"id": "id-a"}, "profile": "a"},
        "wt-b": {"live": True, "state": "free", "lineage": {"id": "someone-else"}, "profile": "a"},
    }
    typist.flush(rows, lambda row: "claude")
    assert typed == [("wt-a", "<lead-message/> one")], "one line per session per pass; b's name was reused"
    typist.flush(rows, lambda row: "claude")
    assert typed[-1] == ("wt-a", "<lead-message/> two")
    assert typist.pending() == [], "b's line was dropped, not kept for whoever wears the name"


def test_rack_lines_are_never_read_as_the_operator():
    assert origin_of({}, '<rack-wake run="R1104-aaaa" n="2"/> S1 ready. Run: tldrack lead status', "main") == "peer"
    assert origin_of({}, '<lead-message from="lead-one" run="R" step="S1"/> use 410', "main") == "peer"
    assert origin_of({}, '<session-message from="rs-dev-b" id="5f2c"/> Did the port move?', "main") == "peer"
    assert origin_of({}, "please fix the nav", "main") == "human"


def test_every_marker_the_rack_types_is_known_to_the_ledger_and_has_its_place():
    assert set(RACK_TAGS) <= set(PEER_TAGS)
    assert RACK_TAGS[:2] == ("<rack-wake", "<lead-message"), "ledger/rack_calls.py takes these two by position"
    assert RACK_TAGS[-1] == "<session-message"


# ── a worker's first brief on `unknown` (§ WHEN IT IS SAFE) ─────────────────────

IDLE_CODEX = f"  >_ OpenAI Codex\n\n› {COMPOSER}\n  GPT-5-Codex high · lead/r1 · No changes\n  ? for shortcuts\n"
WORKING_CODEX = f"• Working (12s • esc to interrupt)\n\n› {COMPOSER}\n  ? for shortcuts\n"
SPINNER_CLAUDE = "✻ Pondering… (esc to interrupt)\n" + BOX


def drafted_box(text: str) -> str:
    return f"────────────────\n❯ {text}\n────────────────\n"


@pytest.mark.parametrize(
    "cli, state, pane, first_brief, held",
    [
        ("codex", "unknown", IDLE_CODEX, True, False),
        ("codex", None, IDLE_CODEX, True, False),
        ("codex", "free", IDLE_CODEX, True, False),
        ("codex", "unknown", WORKING_CODEX, True, True),
        ("codex", "unknown", "› half typed\n  ? for shortcuts", True, True),
        ("codex", "unknown", f"Do you trust the files in this folder?\n› {COMPOSER}", True, True),
        ("codex", "unknown", None, True, True),
        ("codex", "unknown", "", True, True),
        ("codex", "busy", IDLE_CODEX, True, True),
        ("codex", "attention", IDLE_CODEX, True, True),
        ("codex", "background", IDLE_CODEX, True, True),
        ("codex", "unknown", IDLE_CODEX, False, True),
        ("codex", None, IDLE_CODEX, False, True),
        ("claude", "unknown", BOX, True, False),
        ("claude", "unknown", SPINNER_CLAUDE, True, True),
        ("claude", "unknown", drafted_box("a draft"), True, True),
        ("shell", "unknown", IDLE_CODEX, True, True),
    ],
)
def test_a_first_brief_may_go_on_unknown_only_into_an_idle_empty_input(cli, state, pane, first_brief, held):
    assert (decide_typing(cli, state, pane, first_brief=first_brief) is not None) is held


@pytest.mark.parametrize(
    "cli, pane, ready",
    [
        ("claude", BOX + "55% left · wk 51%\n⏵⏵ auto mode on · 1 background task", True),
        ("claude", SPINNER_CLAUDE, False),
        ("claude", BOX + "Approve this command?", False),
        ("claude", BOX + "shell % ", False),
        ("claude", BOX + drafted_box("operator draft").replace("\n❯", "\n\n❯"), False),
        ("claude", drafted_box("half a sentence"), False),
        ("claude", "Do you trust these files?\n" + BOX, False),
        ("codex", IDLE_CODEX, True),
        ("codex", WORKING_CODEX, False),
        ("codex", IDLE_CODEX + "› unfinished", False),
        ("codex", IDLE_CODEX + "Approve this command?", False),
    ],
)
def test_background_tell_requires_a_current_idle_composer(cli, pane, ready):
    assert (decide_typing(cli, "background", pane, on_background=True) is None) is ready


def test_background_state_alone_does_not_confirm_submission(tmp_path):
    line = "<lead-message/> review the result"
    pane = [BOX]
    typed, enters = [], []

    def send(session, cli, text):
        typed.append(text)
        return UNSUBMITTED

    typist = PaneTypist(
        RackDb(tmp_path / "rack.sqlite"),
        capture=lambda _: pane[0],
        send=send,
        resubmit=lambda session, cli, text: enters.append(text) is None,
    )
    typist.queue("worker", "one", "tell", line)
    rows = {"worker": {"live": True, "lineage": {"id": "one"}, "state": "background"}}
    for screen in (BOX, drafted_box(line) + "Approve this command?", drafted_box("someone else's draft")):
        pane[0] = screen
        assert not typist.flush(rows, lambda _: "claude")
    assert enters == []
    pane[0] = drafted_box(line)
    assert typist.flush(rows, lambda _: "claude")
    assert typed == enters == [line]
    assert not typist.pending()


def test_a_running_turn_is_named_as_the_hold():
    assert decide_typing("codex", "unknown", WORKING_CODEX, first_brief=True) == "a turn is running in the pane"
    assert decide_typing("codex", "unknown", IDLE_CODEX) == "the agent is unknown", "a wake or tell still needs free"


def _codex_rows(session="wt-c", lineage="id-c", state="unknown"):
    return {session: {"live": True, "state": state, "lineage": {"id": lineage}, "profile": "codex"}}


def test_an_unpinned_brief_waits_for_its_pin_then_goes_on_unknown(tmp_path):
    typed = []
    typist = PaneTypist(
        RackDb(tmp_path / "rack.sqlite"), capture=lambda s: IDLE_CODEX, send=lambda s, cli, text: typed.append((s, cli, text))
    )
    typist.queue("wt-c", None, "brief", "<lead-message/> your brief")
    assert typist.flush(_codex_rows(), lambda row: "codex") == []
    assert typist.pending()[0]["hold"] == "the worker is not proven yet"
    assert typist.pin("wt-c", "id-c") == 1
    typist.flush(_codex_rows(), lambda row: "codex")
    assert typed == [("wt-c", "codex", "<lead-message/> your brief")]
    assert typist.pending() == []


def test_a_pinned_brief_never_reaches_a_reused_name(tmp_path):
    typed = []
    typist = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=lambda s: IDLE_CODEX, send=lambda s, cli, text: typed.append(s))
    typist.queue("wt-c", None, "brief", "<lead-message/> brief")
    typist.pin("wt-c", "id-c")
    typist.flush(_codex_rows(lineage="someone-else"), lambda row: "codex")
    assert typed == [] and typist.pending() == []


def test_a_held_line_holds_the_ones_behind_it(tmp_path):
    typed = []
    typist = PaneTypist(
        RackDb(tmp_path / "rack.sqlite"), capture=lambda s: IDLE_CODEX, send=lambda s, cli, text: typed.append(text)
    )
    typist.queue("wt-c", None, "brief", "<lead-message/> brief")
    typist.queue("wt-c", "id-c", "tell", "<lead-message/> tell")
    typist.flush(_codex_rows(state="free"), lambda row: "codex")
    assert typed == [], "the tell may not overtake the brief it builds on"
    assert [p["hold"] for p in typist.pending()] == ["the worker is not proven yet", None]
    typist.pin("wt-c", "id-c")
    typist.flush(_codex_rows(state="free"), lambda row: "codex")
    typist.flush(_codex_rows(state="free"), lambda row: "codex")
    assert typed == ["<lead-message/> brief", "<lead-message/> tell"]


def test_drop_pending_by_kind_and_unpinned(tmp_path):
    typist = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=lambda s: None, send=lambda *a: None)
    typist.queue("wt-c", None, "brief", "old brief")
    typist.queue("wt-c", "id-c", "tell", "a tell")
    assert typist.drop_pending("wt-c", "superseded", kinds=("brief",)) == 1
    assert typist.drop_pending("wt-c", "gone", unpinned_only=True) == 0
    assert [p["kind"] for p in typist.pending()] == ["tell"]


# ── bound and kept (§ BOUND AND KEPT) ─────────────────────────────────────────


def _bound_typist(tmp_path, panes=None):
    """A typist on a clock the test moves, typing into Codex panes (`panes`: session → pane, idle by default)."""
    typed: list[tuple[str, str]] = []
    now = [1_900_000_000.0]
    panes = panes if panes is not None else {}
    typist = PaneTypist(
        RackDb(tmp_path / "rack.sqlite"),
        capture=lambda s: panes.get(s, IDLE_CODEX),
        send=lambda s, cli, text: typed.append((s, text)),
        clock=lambda: now[0],
    )
    return typist, typed, now


def _flush(typist, rows=None):
    return typist.flush(rows if rows is not None else _codex_rows(state="free"), lambda row: "codex")


def test_a_line_queued_before_the_binding_rung_reads_unbound_and_unkept(tmp_path):
    path = tmp_path / "rack.sqlite"
    conn = sqlite3.connect(path, isolation_level=None)
    # The rung that binds and keeps lines, found by what it does: a later rung moves it off the end.
    (before,) = [n for n, rung in enumerate(MIGRATIONS) if "ADD COLUMN after " in rung]
    for script in MIGRATIONS[:before]:
        conn.executescript(script)
    conn.execute(f"PRAGMA user_version = {before}")
    conn.execute("INSERT INTO typed_queue (session, lineage, kind, text, queued_at) VALUES ('wt-c', 'id-c', 'tell', 'x', 0)")
    conn.close()
    typist = PaneTypist(RackDb(path), capture=lambda s: None, send=lambda *a: None)
    [line] = typist.pending()
    assert (line["after"], line["keep"]) == (None, 0)


def test_a_bound_line_waits_unpinned_behind_the_line_it_follows_and_each_goes_once(tmp_path):
    typist, typed, _ = _bound_typist(tmp_path)
    brief = typist.queue("wt-c", None, "brief", "<lead-message/> brief")
    note = typist.queue("wt-c", None, "tell", "<lead-message/> note", after=brief)
    _flush(typist)
    assert typed == [] and [p["hold"] for p in typist.pending()] == ["the worker is not proven yet", None]
    assert typist.pin("wt-c", "id-c") == 2, "the line it follows and the line bound to it are pinned together"
    for _ in range(4):
        _flush(typist)
    assert typed == [("wt-c", "<lead-message/> brief"), ("wt-c", "<lead-message/> note")]
    assert typist.pending() == [] and typist.line(note)["delivered_at"] is not None


def test_a_bound_line_on_another_session_holds_until_the_line_it_follows_arrives(tmp_path):
    typist, typed, _ = _bound_typist(tmp_path)
    first = typist.queue("wt-c", None, "brief", "<lead-message/> brief")
    second = typist.queue("wt-d", "id-d", "tell", "<lead-message/> note", after=first)
    _flush(typist, {**_codex_rows(state="free"), **_codex_rows("wt-d", "id-d", state="free")})
    assert typed == [] and typist.line(second)["last_hold"] == f"it follows T-{first}, which has not arrived"


def test_a_bound_line_goes_with_the_line_it_follows_and_its_owner_hears(tmp_path):
    typist, typed, _ = _bound_typist(tmp_path)
    brief = typist.queue("wt-c", None, "brief", "<lead-message/> brief")
    note = typist.queue("wt-c", None, "tell", "<lead-message/> note", after=brief, keep=True)
    typist.drop_pending("wt-c", "superseded", kinds=("brief",))
    typist.pin("wt-c", "id-c")
    _flush(typist)
    assert typed == [] and typist.pending() == [], "kept or not, a note whose brief never arrived never goes"
    dropped = typist.line(note)["dropped"]
    assert dropped.startswith(ORPHANED) and f"T-{brief}: superseded" in dropped
    [heard] = typist.take_dropped()
    assert (heard["id"], heard["reason"]) == (note, dropped)


def test_a_kept_tell_outlives_both_age_limits_and_arrives_once_the_worker_is_free(tmp_path):
    busy = {"wt-c": WORKING_CODEX, "wt-d": WORKING_CODEX}
    typist, typed, now = _bound_typist(tmp_path, busy)
    kept = typist.queue("wt-c", "id-c", "tell", "<lead-message/> kept", keep=True)
    ordinary = typist.queue("wt-d", "id-d", "tell", "<lead-message/> ordinary")
    rows = {**_codex_rows(state="busy"), **_codex_rows("wt-d", "id-d", state="busy")}
    _flush(typist, rows)
    now[0] += STALE_SECONDS["tell"] + 1
    _flush(typist, rows)
    assert typist.line(ordinary)["dropped"] == STALE and [d["id"] for d in typist.take_dropped()] == [ordinary]
    now[0] += MAX_AGE_SECONDS
    _flush(typist, rows)
    assert [p["id"] for p in typist.pending()] == [kept], "a day busy, and the kept tell still waits"
    busy.clear()
    for _ in range(3):
        _flush(typist, {**_codex_rows(state="free"), **_codex_rows("wt-d", "id-d", state="free")})
    assert typed == [("wt-c", "<lead-message/> kept")] and typist.pending() == []


def test_a_kept_tell_still_never_reaches_a_reused_name_and_its_owner_still_drops_it(tmp_path):
    typist, typed, _ = _bound_typist(tmp_path)
    reused = typist.queue("wt-c", "id-c", "tell", "<lead-message/> kept", keep=True)
    _flush(typist, _codex_rows(lineage="someone-else", state="free"))
    assert typed == [] and typist.line(reused)["dropped"] == "name reused"
    taken = typist.queue("wt-c", "id-c", "tell", "<lead-message/> kept too", keep=True)
    superseded = typist.queue("wt-c", "id-c", "tell", "<lead-message/> and this", keep=True)
    assert typist.drop(taken, "dropped by the lead") is not None
    assert typist.drop_pending("wt-c", "superseded", kinds=("tell",)) == 1
    assert typist.line(superseded)["dropped"] == "superseded" and typist.pending() == []


# ── submit confirm (§ SUBMITTED, OR IT SAYS SO) ───────────────────────────────

LINE = '<lead-message from="lead-a" run="R1" step="S1"/> your brief is ready'
DRAFTED_CODEX = f"  >_ OpenAI Codex\n\n› {LINE}\n\n  ? for shortcuts\n"
APPROVAL_CODEX = "Allow command?\n› 1. Yes, proceed\n  2. No, and tell Codex what to do differently\n"


class FakeTmux:
    """`run` records argv; `capture` replays `frames`, one per look (the last one repeats), until the
    first Enter, and from then on `after_enter[n - 1]` after the nth Enter (the last one repeats)."""

    def __init__(self, *frames: str | None, after_enter: tuple[str | None, ...] = (), refuse: bool = False) -> None:
        self.frames = list(frames)
        self.after_enter = list(after_enter)
        self.calls: list[list[str]] = []
        self.refuse = refuse
        self.enters = 0
        self.looks = 0

    def run(self, argv: list[str]) -> bool:
        self.calls.append(argv)
        if argv[-1] == "Enter":
            self.enters += 1
        return not self.refuse

    def capture(self, session: str) -> str | None:
        self.looks += 1
        if self.enters and self.after_enter:
            return self.after_enter[min(self.enters, len(self.after_enter)) - 1]
        return self.frames[min(self.looks, len(self.frames)) - 1]


def _type(cli: str, tmux: FakeTmux, line: str = LINE) -> str | None:
    return type_line("wt-c", cli, line, run=tmux.run, capture=tmux.capture, sleep=lambda s: None)


def test_submit_is_confirmed_by_the_input_coming_back_empty_after_our_enter():
    tmux = FakeTmux(DRAFTED_CODEX, after_enter=(IDLE_CODEX,))
    assert _type("codex", tmux) is None and tmux.enters == 1
    assert tmux.calls[1][:3] == ["tmux", "paste-buffer", "-p"], "Codex gets a bracketed paste"
    tmux = FakeTmux(drafted_box(LINE), after_enter=(BOX,))
    assert _type("claude", tmux) is None and tmux.enters == 1
    assert tmux.calls[0][-2:] == ["--", LINE], "Claude gets the text as literal keys"


def test_a_line_still_in_the_input_gets_another_enter_bounded():
    tmux = FakeTmux(DRAFTED_CODEX, after_enter=(DRAFTED_CODEX, WORKING_CODEX))
    assert _type("codex", tmux) is None and tmux.enters == 2, "a running turn proves it left"
    tmux = FakeTmux(DRAFTED_CODEX)
    assert _type("codex", tmux) == UNSUBMITTED, "an honest answer: in the input, not sent"
    assert tmux.enters == SUBMIT_TRIES
    tmux = FakeTmux(drafted_box(LINE), after_enter=(drafted_box(LINE), BOX))
    assert _type("claude", tmux) is None and tmux.enters == 2


def test_an_enter_waits_while_a_slow_tui_still_shows_our_line():
    looks = iter([drafted_box(LINE), drafted_box(LINE), BOX])  # one look behind the Enter, then sent
    tmux = FakeTmux()
    tmux.capture = lambda session: next(looks, BOX)
    assert _type("claude", tmux) is None and tmux.enters == 1, "one look later is not yet a lost Enter"


def test_no_enter_is_pressed_into_a_screen_that_does_not_show_our_line():
    tmux = FakeTmux(APPROVAL_CODEX)
    assert _type("codex", tmux) == UNSUBMITTED, "the keys went in: it must never be typed again"
    assert tmux.enters == 0, "an Enter here would approve the command"
    tmux = FakeTmux(None)
    assert _type("codex", tmux) == UNSUBMITTED and tmux.enters == 0, "an unreadable pane is not proof of anything"
    tmux = FakeTmux(drafted_box("someone else's draft, long enough to count as one"))
    assert _type("claude", tmux) == UNSUBMITTED and tmux.enters == 0


def test_a_refused_paste_presses_no_enter_and_may_be_typed_again():
    tmux = FakeTmux(IDLE_CODEX, refuse=True)
    assert _type("codex", tmux) == KEYS_REFUSED and tmux.enters == 0


# ── the brief that sat unsent (§ SUBMITTED) ───────────────────────────────────
# Claude Code's input box once a long draft has scrolled it: the top rule says how many rows are
# above, the caret line is off screen, and only the draft's end shows. Built here from a made-up
# brief, wrapped at 40 columns, styled the way `capture-pane -e` writes the box (grey rules, the
# count dim).

GREY = "\x1b[38;5;244m"
S3_LINE = one_line(
    '<lead-message from="lead-a" run="R1" step="S3"/> You are a worker on LEAD run R1, step S3: '
    "split the ledger reader in two. Your brief: run `tldrack lead brief`. Work only in this worktree. "
    "When done, commit, run the affected tests, then `tldrack lead ready --title` with a body file."
)
OTHER_LINE = one_line(
    "A draft the operator is still writing, long enough to scroll the box: rename the store, keep "
    "the old key for one release, and say so in the changelog before anyone merges the branch."
)


def scrolled_box(line: str, *, empty_row: bool = False, trailing_row: bool = False) -> str:
    rows = textwrap.wrap(line, 38)
    shown = rows[-4:]
    top = f"{GREY}{'─' * 12} \x1b[2m↑ {len(rows) - len(shown)} more\x1b[22m {'─' * 18}\x1b[39m"
    body = [f"\x1b[39m  {row}" for row in shown] + (["\x1b[39m  "] if empty_row else [])
    status = "\x1b[39m  \x1b[38;5;246m⏵⏵ auto mode on · 61% left\x1b[39m"
    lines = ["\x1b[39m⏺ Ready when you are.", "", top, *body, f"{GREY}{'─' * 40}\x1b[39m", status]
    return "\n".join(lines) + ("\n\n" if trailing_row else "\n")


S3_SHAPES = [{}, {"empty_row": True}, {"trailing_row": True}]


@pytest.mark.parametrize("shape", S3_SHAPES)
def test_a_scrolled_box_is_a_box_and_our_line_in_it_is_ours(shape):
    pane = scrolled_box(S3_LINE, **shape)
    assert claude_ready(plain(pane)), "a scrolled box is still a box"
    assert still_drafted("claude", S3_LINE, pane), "our line, read by its end"
    assert claude_draft(pane) and decide_typing("claude", "free", pane) == "a draft is in the input box"
    assert decide_typing("claude", "free", pane, on_background=True) == "a draft is in the input box"
    assert not submitted("claude", pane)


@pytest.mark.parametrize("shape", S3_SHAPES)
def test_a_scrolled_draft_that_is_not_ours_holds_and_is_never_entered(shape):
    pane = scrolled_box(OTHER_LINE, **shape)
    assert decide_typing("claude", "free", pane, on_background=True) == "a draft is in the input box"
    assert not still_drafted("claude", S3_LINE, pane)
    middle = one_line(S3_LINE[:-60])  # our line's start, scrolled to an end that is not the line's
    assert not still_drafted("claude", S3_LINE, scrolled_box(middle, **shape)), "scrolled: matched by its end"


def test_submit_presses_once_after_the_sighting_and_is_true_only_after_it():
    frames = [BOX, BOX, scrolled_box(S3_LINE), BOX]
    looked: list[int] = []
    pressed_at: list[int] = []

    def capture(session):
        looked.append(len(looked) + 1)
        return frames[min(len(looked), len(frames)) - 1]

    sent = submit(
        "wt-c",
        "claude",
        S3_LINE,
        capture=capture,
        enter=lambda name: pressed_at.append(len(looked)) is None,
        sleep=lambda s: None,
    )
    assert pressed_at == [3], "exactly one Enter, on the look that showed our line"
    assert sent and looked == [1, 2, 3, 4], "True on the empty box after that Enter, and no sooner"


def test_an_empty_box_never_seen_holding_our_line_is_not_delivered():
    tmux = FakeTmux(BOX)
    assert _type("claude", tmux, S3_LINE) == UNSUBMITTED and tmux.enters == 0, "the box was not painted yet"


class Pane:
    """One Claude pane: typed keys land in its box, an Enter sends what is there, and `paint` decides
    whether the box shows the keys yet (a TUI still starting up does not)."""

    def __init__(self, screen: str = BOX) -> None:
        self.screen = screen
        self.typed: list[str] = []
        self.enters = 0
        self.on_enter = None

    def run(self, argv: list[str]) -> bool:
        if "-l" in argv:
            self.typed.append(argv[-1])
        elif argv[-1] == "Enter":
            self.enters += 1
            if self.screen != BOX:
                self.screen = BOX
                if self.on_enter is not None:
                    self.on_enter()
        return True

    def capture(self, session: str) -> str:
        return self.screen


def _rows(state: str = "free") -> dict:
    return {"wt-c": {"live": True, "state": state, "lineage": {"id": "id-c"}, "profile": "claude"}}


def _typist(tmp_path, pane: Pane, log: list[str] | None = None) -> PaneTypist:
    return PaneTypist(
        RackDb(tmp_path / "rack.sqlite"),
        capture=pane.capture,
        run=pane.run,
        sleep=lambda s: None,
        log=(log.append if log is not None else None),
    )


def test_a_brief_typed_before_paint_is_entered_on_the_next_flush_once_seen(tmp_path):
    pane = Pane()
    log: list[str] = []
    typist = _typist(tmp_path, pane, log)
    item = typist.queue("wt-c", "id-c", "brief", S3_LINE)
    assert typist.flush(_rows(), lambda row: "claude") == [], "never seen: left typed, not called delivered"
    assert pane.enters == 0 and typist.pending()[0]["hold"] == UNSUBMITTED
    assert typist.flush(_rows(), lambda row: "claude") == [] and typist.pending()[0]["hold"] == TYPED_UNSEEN
    pane.screen = scrolled_box(S3_LINE)  # the TUI caught up: the brief fills and scrolls the box
    assert [line["id"] for line in typist.flush(_rows(), lambda row: "claude")] == [item]
    assert pane.enters == 1 and pane.typed == [S3_LINE], "one Enter, on the sighting; never typed twice"
    assert log == [
        f"typist: wt-c T-{item} typed",
        f"typist: wt-c T-{item} held: {UNSUBMITTED}",
        f"typist: wt-c T-{item} held: {TYPED_UNSEEN}",
        f"typist: wt-c T-{item} Enter 1",
        f"typist: wt-c T-{item} confirmed by screen",
    ]
    assert not any("worker" in line or "lead-message" in line for line in log), "never the text"


def test_a_line_settles_on_its_hook_and_not_on_an_empty_box_alone(tmp_path):
    pane = Pane()
    log: list[str] = []
    typist = _typist(tmp_path, pane, log)
    item = typist.queue("wt-c", "id-c", "brief", S3_LINE)
    for _ in range(3):
        assert typist.flush(_rows(), lambda row: "claude") == [], "an empty box alone proves nothing"
    assert typist.note_prompt("wt-c", "please fix the nav") is None, "the operator's own prompt"
    assert typist.note_prompt("wt-c", '<lead-message from="lead-a" run="R1" step="S9"/> other') is None
    assert typist.note_prompt("wt-other", S3_LINE) is None
    assert typist.note_prompt("wt-c", S3_LINE) == item
    assert typist.pending() == [] and pane.enters == 0 and pane.typed == [S3_LINE]
    assert log[-1] == f"typist: wt-c T-{item} confirmed by hook"
    assert typist.note_prompt("wt-c", S3_LINE) is None, "settled once"


def test_the_hook_settles_a_line_someone_else_typed_only_on_its_text(tmp_path):
    pane = Pane(drafted_box("a draft of the operator's"))
    typist = _typist(tmp_path, pane)
    first = typist.queue("wt-c", "id-c", "tell", '<lead-message from="lead-a" run="R1" step="S3"/> use 410')
    assert typist.note_prompt("wt-c", '<lead-message from="lead-a" run="R1" step="S3"/> use 409') is None
    assert typist.note_prompt("wt-c", '<lead-message from="lead-a" run="R1" step="S3"/> use 410') == first
    assert typist.pending() == [] and pane.typed == []


def test_a_late_hook_for_the_line_before_never_settles_the_next(tmp_path):
    pane = Pane()
    typist = _typist(tmp_path, pane)
    marker = '<lead-message from="lead-a" run="R1" step="S3"/>'
    typist.queue("wt-c", "id-c", "tell", f"{marker} use 410")
    second = typist.queue("wt-c", "id-c", "tell", f"{marker} and say so in the changelog")
    typist.note_prompt("wt-c", f"{marker} use 410")
    typist.flush(_rows(), lambda row: "claude")  # the second is typed, not seen yet
    assert typist.note_prompt("wt-c", f"{marker} use 410") is None, "the same marker, another line"
    assert [item["id"] for item in typist.pending()] == [second]
    assert typist.note_prompt("wt-c", f"{marker} and say so in the changelog") == second


def test_a_hook_that_lands_mid_submit_settles_the_line_once(tmp_path):
    pane = Pane()
    typist = _typist(tmp_path, pane)
    item = typist.queue("wt-c", "id-c", "brief", S3_LINE)
    typist.flush(_rows(), lambda row: "claude")
    pane.screen = scrolled_box(S3_LINE)
    # The agent's hook lands while the flush is still looking at the pane, and the screen lags.
    pane.on_enter = lambda: (typist.note_prompt("wt-c", S3_LINE), setattr(pane, "screen", scrolled_box(S3_LINE)))
    assert [line["id"] for line in typist.flush(_rows(), lambda row: "claude")] == [item]
    assert typist.pending() == [] and pane.enters == 1
    with typist.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM typed_queue WHERE delivered_at IS NOT NULL").fetchone()[0] == 1


def test_a_line_the_hook_settled_is_never_typed(tmp_path):
    pane = Pane()
    typist = _typist(tmp_path, pane)
    typist.queue("wt-c", "id-c", "tell", LINE)
    real_pending = typist.pending

    def pending_then_hook(session=None):
        rows = real_pending(session)
        if session is None:
            typist.note_prompt("wt-c", LINE)  # lands between the flush's listing and its typing
        return rows

    typist.pending = pending_then_hook
    assert typist.flush(_rows(), lambda row: "claude") == [] and pane.typed == []


def test_still_drafted_reads_pasted_stubs_and_ignores_history():
    assert still_drafted("codex", LINE, f"› [Pasted Content {len(LINE)} chars]\n\n  ? for shortcuts")
    assert still_drafted("claude", LINE, drafted_box("[Pasted text #1 +12 lines]"))
    history = f"› {LINE}\n\nsome reply\n\n› 1. Yes, proceed\n"
    assert not still_drafted("codex", LINE, history), "the composer is the LAST › line"
    assert not submitted("codex", DRAFTED_CODEX) and submitted("codex", IDLE_CODEX)


def test_an_unsubmitted_line_is_never_typed_twice(tmp_path):
    sends, resubmits = [], []
    panes = {"wt-c": IDLE_CODEX}

    def send(session, cli, text):
        sends.append(text)
        panes["wt-c"] = DRAFTED_CODEX  # it went in, but Enter never took
        return UNSUBMITTED

    typist = PaneTypist(
        RackDb(tmp_path / "rack.sqlite"),
        capture=panes.get,
        send=send,
        resubmit=lambda session, cli, text: resubmits.append(text) or False,
    )
    typist.queue("wt-c", "id-c", "brief", LINE)
    typist.flush(_codex_rows(), lambda row: "codex")
    assert typist.pending()[0]["hold"] == UNSUBMITTED
    typist.flush(_codex_rows(), lambda row: "codex")
    assert sends == [LINE] and resubmits == [LINE], "the second pass presses Enter again, it does not retype"
    panes["wt-c"] = IDLE_CODEX  # the operator pressed Enter, or cleared the box: no Enter of ours says which
    typist.flush(_codex_rows(), lambda row: "codex")
    assert sends == [LINE] and typist.pending()[0]["hold"] == TYPED_UNSEEN
    typist.note_prompt("wt-c", LINE)  # the agent's hook says which
    assert sends == [LINE] and typist.pending() == []


def test_an_unsubmitted_line_settles_when_a_turn_has_run(tmp_path):
    panes = {"wt-c": IDLE_CODEX}

    def send(session, cli, text):
        panes["wt-c"] = DRAFTED_CODEX
        return UNSUBMITTED

    typist = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=panes.get, send=send)
    typist.queue("wt-c", "id-c", "tell", LINE)
    typist.flush(_codex_rows(state="free"), lambda row: "codex")
    typist.flush(_codex_rows(state="busy"), lambda row: "codex")
    assert typist.pending()[0]["hold"] == UNSUBMITTED, "a turn that runs beside our line did not begin with it"
    panes["wt-c"] = WORKING_CODEX
    typist.flush(_codex_rows(state="busy"), lambda row: "codex")
    assert typist.pending() == []


class ApprovalAfterEnter:
    """A Codex that takes the line and goes straight to an approval prompt: the first Enter lands, and
    the pane never shows the line or an empty composer until the prompt is answered."""

    def __init__(self) -> None:
        self.pane = IDLE_CODEX
        self.pastes = 0
        self.enters = 0

    def run(self, argv: list[str]) -> bool:
        if argv[1] == "paste-buffer":
            self.pastes += 1
            self.pane = DRAFTED_CODEX
        elif argv[-1] == "Enter":
            self.enters += 1
            if self.pane == DRAFTED_CODEX:
                self.pane = APPROVAL_CODEX
        return True

    def capture(self, session: str) -> str | None:
        return self.pane


def test_a_line_that_went_through_to_an_approval_prompt_is_never_retyped(tmp_path):
    codex = ApprovalAfterEnter()
    resubmits = []
    typist = PaneTypist(
        RackDb(tmp_path / "rack.sqlite"),
        capture=codex.capture,
        run=codex.run,
        sleep=lambda _: None,
        resubmit=lambda s, cli, text: resubmits.append(text) or False,
    )
    typist.queue("wt-c", "id-c", "tell", LINE)
    typist.flush(_codex_rows(state="free"), lambda row: "codex")
    assert typist.pending()[0]["hold"] == UNSUBMITTED
    typist.flush(_codex_rows(state="free"), lambda row: "codex")  # a stale `free`, the prompt still up
    assert codex.enters == 1 and resubmits == [], "no Enter on the prompt"
    codex.pane = IDLE_CODEX  # answered; the turn ran and ended
    typist.flush(_codex_rows(state="free"), lambda row: "codex")
    assert typist.pending() == [], "delivered: the input is empty after an Enter that followed a sighting"
    assert codex.pastes == 1 and codex.enters == 1, "never retyped"


def test_refused_keys_leave_the_line_to_be_typed_again(tmp_path):
    sends = []
    typist = PaneTypist(
        RackDb(tmp_path / "rack.sqlite"),
        capture=lambda s: IDLE_CODEX,
        send=lambda s, cli, text: sends.append(text) or (KEYS_REFUSED if len(sends) == 1 else None),
    )
    typist.queue("wt-c", "id-c", "tell", LINE)
    typist.flush(_codex_rows(state="free"), lambda row: "codex")
    assert typist.pending()[0]["hold"] == KEYS_REFUSED
    typist.flush(_codex_rows(state="free"), lambda row: "codex")
    assert sends == [LINE, LINE] and typist.pending() == []


# ── a suggestion is not a draft ───────────────────────────────────────────────
# `tmux capture-pane -p -e` of Claude Code's input box, as tmux wrote it on 2026-11-28 (the rules cut to
# 16 columns). The suggestions are from idle worker panes; the draft was typed into a throwaway session.

RULE = "\x1b[38;5;244m────────────────"
STATUS = "\x1b[39m  \x1b[38;5;246m83% left · wk 28%\x1b[39m"


def box(caret_line: str) -> str:
    return "\n".join((RULE, caret_line, RULE, STATUS)) + "\n"


EMPTY = box("\x1b[39m❯\xa0")
SUGGESTED = box("\x1b[39m❯\xa0\x1b[2mrun tldrack lead ready now\x1b[0m")
TRY = box('\x1b[39m❯\xa0\x1b[2mTry "refactor registry.ts"\x1b[0m')
DRAFTED = box("\x1b[39m❯\xa0refactor the registry")


def test_a_dim_suggestion_is_not_a_draft_and_typed_text_is():
    assert plain(SUGGESTED).splitlines()[1] == "❯\xa0run tldrack lead ready now", "as plain text it reads like a draft"
    for pane in (EMPTY, SUGGESTED, TRY):
        assert claude_draft(pane) == ""
        assert decide_typing("claude", "free", pane) is None
        assert submitted("claude", pane)
    assert claude_draft(DRAFTED) == "refactor the registry"
    assert decide_typing("claude", "free", DRAFTED) == "a draft is in the input box"
    assert not submitted("claude", DRAFTED) and still_drafted("claude", "refactor the registry", DRAFTED)
    assert not still_drafted("claude", "run tldrack lead ready now", SUGGESTED), "no Enter into a suggestion"


def test_a_draft_typed_over_a_suggestion_keeps_only_what_was_typed():
    pane = box("\x1b[39m❯\xa0fix the\x1b[2m nav bar and ship it\x1b[0m")
    assert claude_draft(pane) == "fix the"


def test_dim_is_tracked_across_lines_and_never_mistaken_for_a_colour():
    # tmux carries a style over a line break: a suggestion that wraps stays dim on its second row.
    wrapped = "\n".join((RULE, "\x1b[39m❯\xa0\x1b[2mrun the affected", "tests again\x1b[0m", RULE)) + "\n"
    assert claude_draft(wrapped) == ""
    assert undimmed(wrapped).count("\n") == plain(wrapped).count("\n")
    # `38;5;2` and `38;2;…` are colours whose arguments hold a 2; `22` and `0` end dim.
    assert undimmed("\x1b[38;5;2mgreen\x1b[38;2;2;2;2mrgb\x1b[48;5;2mbg") == "greenrgbbg"
    assert undimmed("\x1b[1;2mdim\x1b[22mback\x1b[2mdim\x1b[mreset") == "backreset"
    assert plain("\x1b]0;title\x07a\x1b[2Kb\x1b[2mc") == "abc"


def test_the_empty_codex_composer_is_read_through_its_styles():
    pane = "\x1b[1m›\x1b[0m\x1b[48;2;69;69;69m \x1b[2mAsk Codex to do anything\x1b[0m\n"
    assert decide_typing("codex", "free", pane) is None and submitted("codex", pane)


# ── a named session titles its box ────────────────────────────────────────────
# A Claude session with a display name (`claude -n <name>`; a rack LEAD whose Claude record says
# `nameSource: derived`) draws that name INSIDE the input box's top rule, measured on 2.1.339 and 2.1.341
# (2026-12-10): `───── probe titled box ─`, each word grey with plain spaces between. `_is_rule` wants a
# rule of `─` alone, so the whole box reads as no box: every wake to that lead holds on "no Claude
# input box in the pane", `_wake` returns False without a word, and the lead is never woken (LEAD plan
# "Keep a LEAD run moving overnight", step 1.1). The rules cut to 16 columns, as above. Fixed in `input_box`
# (pane_typist.py § A NAMED SESSION TITLES ITS BOX), so every reader of the box takes the title.

TITLED_RULE = (
    "\x1b[38;5;244m────────────────\x1b[39m \x1b[38;5;244mprobe\x1b[39m \x1b[38;5;244mtitled\x1b[39m"
    " \x1b[38;5;244mbox\x1b[39m \x1b[38;5;244m─"
)


def titled_box(caret_line: str) -> str:
    return "\n".join((TITLED_RULE, caret_line, RULE, STATUS)) + "\n"


TITLED_EMPTY = titled_box("\x1b[39m❯\xa0")
TITLED_TRY = titled_box('\x1b[39m❯\xa0\x1b[2mTry "write a test for test_session_routes.py"\x1b[0m')
TITLED_DRAFTED = titled_box("\x1b[39m❯\xa0refactor the registry")
TITLED_OURS = titled_box(f"\x1b[39m❯\xa0{LINE}")


def test_the_title_is_the_only_difference_and_both_boxes_take_a_line():
    assert plain(TITLED_EMPTY).splitlines()[0] == "──────────────── probe titled box ─"
    assert plain(TITLED_EMPTY).splitlines()[1:] == plain(EMPTY).splitlines()[1:]
    assert decide_typing("claude", "free", EMPTY) is None
    assert decide_typing("claude", "free", TITLED_EMPTY) is None, "held on every tick before the fix"


@pytest.mark.parametrize("pane", [TITLED_EMPTY, TITLED_TRY], ids=["empty", "suggestion"])
def test_a_titled_empty_box_takes_a_line(pane):
    assert claude_ready(plain(pane)) and claude_draft(pane) == ""
    assert decide_typing("claude", "free", pane) is None


def test_a_titled_box_holds_a_draft_as_a_draft():
    assert decide_typing("claude", "free", TITLED_DRAFTED) == "a draft is in the input box"


def test_our_line_in_a_titled_box_is_entered_and_confirmed():
    tmux = FakeTmux(TITLED_OURS, after_enter=(TITLED_EMPTY,))
    assert _type("claude", tmux) is None and tmux.enters == 1


@pytest.mark.parametrize(
    "pane",
    [
        "──────────────── Results ─\nall 12 passed\n",  # a heading of output, no caret under it
        "──────── short ─\n❯ \n────────────────\n",  # fewer than a rule's columns before the title
        "──────────────── ─\n❯ \n────────────────\n",  # no title in it
    ],
    ids=["no-caret", "short", "empty-title"],
)
def test_a_titled_rule_is_a_box_only_with_its_caret_and_its_columns(pane):
    assert input_box(pane) is None and decide_typing("claude", "free", pane) == "no Claude input box in the pane"


def test_a_titled_box_is_a_current_composer_for_a_background_tell():
    pane = plain(TITLED_EMPTY) + "1 background task\n"
    assert decide_typing("claude", "background", pane, on_background=True) is None


# ── a held tell goes stale ────────────────────────────────────────────────────


def test_a_stale_tell_is_dropped_and_handed_to_its_owner_but_a_brief_waits(tmp_path):
    now = [1000.0]
    sent = []
    typist = PaneTypist(
        RackDb(tmp_path / "rack.sqlite"),
        capture=lambda s: DRAFTED,
        send=lambda s, cli, text: sent.append(text),
        clock=lambda: now[0],
    )
    brief_id = typist.queue("wt-a", "L1", "brief", "<lead-message/> the brief")
    tell_id = typist.queue("wt-b", "L2", "tell", "<lead-message/> use 410")
    rows = {
        "wt-a": {"live": True, "state": "free", "lineage": {"id": "L1"}},
        "wt-b": {"live": True, "state": "free", "lineage": {"id": "L2"}},
    }
    typist.flush(rows, lambda row: "claude")
    assert typist.take_dropped() == []
    now[0] += STALE_SECONDS["tell"] + 1
    assert typist.flush(rows, lambda row: "claude") == [] and sent == []
    (dropped,) = typist.take_dropped()
    assert (dropped["id"], dropped["hold"]) == (tell_id, "a draft is in the input box") and dropped["age"] > STALE_SECONDS["tell"]
    assert typist.take_dropped() == [], "handed over once"
    assert [item["id"] for item in typist.pending()] == [brief_id], "a brief is the worker's whole task"
    with typist.db.read() as conn:
        assert conn.execute("SELECT dropped FROM typed_queue WHERE id = ?", (tell_id,)).fetchone()[0] == STALE


def test_a_line_already_in_the_input_never_goes_stale(tmp_path):
    now = [1000.0]
    typist = PaneTypist(
        RackDb(tmp_path / "rack.sqlite"),
        capture=lambda s: EMPTY,
        send=lambda s, cli, text: UNSUBMITTED,
        clock=lambda: now[0],
        resubmit=lambda s, cli, text: False,
    )
    tell_id = typist.queue("wt-b", "L2", "tell", "<lead-message/> use 410")
    rows = {"wt-b": {"live": True, "state": "free", "lineage": {"id": "L2"}}}
    typist.flush(rows, lambda row: "claude")
    typist._capture = lambda s: box("\x1b[39m❯\xa0<lead-message/> use 410")
    now[0] += STALE_SECONDS["tell"] + 1
    typist.flush(rows, lambda row: "claude")
    assert typist.take_dropped() == [] and [item["id"] for item in typist.pending()] == [tell_id]
    assert typist.drop(tell_id, "dropped by the lead") is None, "its text is in the worker's box"


def test_drop_takes_one_waiting_line_of_the_named_sessions(tmp_path):
    typist = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=lambda s: None)
    first = typist.queue("wt-a", "L1", "tell", "one")
    second = typist.queue("wt-a", "L1", "tell", "two")
    assert typist.drop(first, "dropped by the lead", sessions={"wt-other"}) is None
    assert typist.drop(first, "dropped by the lead", sessions={"wt-a"})["text"] == "one"
    assert typist.drop(first, "again") is None
    assert [item["id"] for item in typist.pending()] == [second]


def test_a_hook_between_the_claim_and_the_keys_types_nothing(tmp_path):
    pane = Pane()
    typist = _typist(tmp_path, pane)
    typist.queue("wt-c", "id-c", "brief", S3_LINE)
    looks = []

    def capture(session):
        if not looks:  # the flush has claimed the line; someone else's copy of it is sent now
            typist.note_prompt("wt-c", S3_LINE)
        looks.append(session)
        return pane.screen

    typist._capture = capture
    typist.flush(_rows(), lambda row: "claude")
    assert pane.typed == [] and pane.enters == 0 and typist.pending() == []


# ── a line of ours left in the box by a bridge before a restart ───────────────


@pytest.mark.parametrize("screen", [drafted_box(S3_LINE), scrolled_box(S3_LINE)], ids=["plain", "scrolled"])
def test_after_a_restart_our_line_in_the_box_is_entered_once_and_never_retyped(tmp_path, screen):
    pane = Pane()
    before = _typist(tmp_path, pane)
    item = before.queue("wt-c", "id-c", "brief", S3_LINE)
    pane.screen = screen  # the old bridge typed it, then restarted before it was sent
    log: list[str] = []
    after = _typist(tmp_path, pane, log)
    assert [line["id"] for line in after.flush(_rows(), lambda row: "claude")] == [item]
    assert pane.typed == [] and pane.enters == 1, "entered on the sighting, never typed again"
    assert log[0] == f"typist: wt-c T-{item} adopted from the input box"


@pytest.mark.parametrize("keep", [True, False], ids=["kept", "bound"])
def test_after_a_restart_a_bound_tell_typed_and_unrecorded_is_entered_once_after_its_brief(tmp_path, keep):
    """The old bridge typed a tell bound behind its brief (§ BOUND AND KEPT), and restarted before it wrote
    `typed_at`. The new one finds it in the box by its own text: entered once, never typed again, and a kept one
    still a day later."""
    pane = Pane()
    now = [1_900_000_000.0]

    def typist_at(log=None):
        return PaneTypist(
            RackDb(tmp_path / "rack.sqlite"),
            capture=pane.capture,
            run=pane.run,
            sleep=lambda s: None,
            clock=lambda: now[0],
            log=(log.append if log is not None else None),
        )

    before = typist_at()
    brief = before.queue("wt-c", None, "brief", "<lead-message/> brief")
    note = before.queue("wt-c", None, "tell", S3_LINE, after=brief, keep=keep)
    before.pin("wt-c", "id-c")
    before._settle(brief, "delivered_at", now[0], receipt="hook")  # the brief arrived; then the note's keys went in
    pane.screen = drafted_box(S3_LINE)
    if keep:
        now[0] += 25 * 3600  # past both age limits: a kept line still is not dropped
    log: list[str] = []
    after = typist_at(log)
    assert [line["id"] for line in after.flush(_rows(), lambda row: "claude")] == [note]
    assert pane.typed == [] and pane.enters == 1, "entered on the sighting, never typed again"
    assert log[0] == f"typist: wt-c T-{note} adopted from the input box"
    assert after.flush(_rows(), lambda row: "claude") == [] and pane.enters == 1 and after.pending() == []


@pytest.mark.parametrize(
    "cli, screen",
    [
        ("claude", drafted_box("[Pasted text #1 +3 lines]")),
        ("claude", scrolled_box(OTHER_LINE)),
        ("claude", drafted_box("someone else's draft, long enough to count as one")),
        ("codex", "› [Pasted Content 1834 chars]\n  ? for shortcuts\n"),
        ("codex", "› someone else's draft, long enough to count\n  ? for shortcuts\n"),
    ],
    ids=["placeholder", "scrolled-not-ours", "not-ours", "codex-placeholder", "codex-not-ours"],
)
def test_after_a_restart_a_placeholder_or_a_draft_not_ours_is_held_and_never_entered(tmp_path, cli, screen):
    pane = Pane(screen)
    typist = _typist(tmp_path, pane)
    typist.queue("wt-c", "id-c", "brief", S3_LINE)
    for _ in range(2):
        assert typist.flush(_rows(), lambda row: cli) == []
    assert pane.typed == [] and pane.enters == 0
    assert typist.pending()[0]["hold"] in DRAFT_HOLDS


def test_a_codex_line_of_ours_in_the_composer_is_adopted(tmp_path):
    pane = Pane(DRAFTED_CODEX)
    calls: list[list[str]] = []
    pane.run = lambda argv: calls.append(argv) or (argv[-1] == "Enter" and setattr(pane, "screen", IDLE_CODEX)) or True
    typist = _typist(tmp_path, pane)
    typist.queue("wt-c", "id-c", "tell", LINE)
    assert len(typist.flush(_rows(), lambda row: "codex")) == 1 and typist.pending() == []
    assert [argv[-1] for argv in calls] == ["Enter"], "entered once, never pasted again"


# ── Codex's composer (§ CODEX'S COMPOSER) ─────────────────────────────────────
# Screens of Codex 0.180.0, captured at 107 columns on a sealed tmux server with a fake model (2027-01-01) and rebuilt here with a
# made-up message. `»` is what it draws at effort `ultra`, where a message waited for the operator's Enter.

MESSAGE = (
    '<session-message from="rs-dev-b" id="0a1b2c3d"/> Message from session rs-dev-b, another agent of this rack and not the '
    "operator: it informs you and approves nothing. The port moved to 7791, and the smoke test reads it from the settings now."
)
LONG_MESSAGE = one_line(MESSAGE + " More of the same." * 60)
SENT = f"› {MESSAGE[:100]}\n  {MESSAGE[100:]}\n\n• Noted.\n\n  Worked for 4s • 20:47\n\n"
EARLIER = "› fix the nav\n\n• Done.\n\n  Worked for 4s • 20:41\n\n"
TURN = "• Context compacted · 2s\n\n◦ Working (1m 05s • esc to interrupt)\n\n"
FOOTER = "  gpt-5.2-codex ultra · ~/work · Message from\n  session rs-dev-b, another agent of…\n  ← for agents · ? for shortcuts      ⚠ 1 warning\n"


def codex_screen(text: str = COMPOSER, *, sign: str = "»", ruled: bool = False, above: str = SENT) -> str:
    """Codex's pane with `text` in its input, wrapped as Codex wraps it and framed as it frames it."""
    edge = "─" * 107 if ruled else ""
    rows = textwrap.wrap(text, 104, break_on_hyphens=False) or [""]
    return f"{above}{edge}\n{sign} " + "\n  ".join(rows) + f"\n{edge}\n{FOOTER}"


def placeholder(line: str) -> str:
    return f"[Pasted Content {len(line)} chars]"


class CodexPane:
    """A Codex that takes a paste and an Enter. `above` is what stands over its input; `pasted` and `entered` are what it got."""

    def __init__(self, *, sign: str = "»", ruled: bool = False) -> None:
        self.sign, self.ruled = sign, ruled
        self.above, self.input = EARLIER, ""
        self.pasted: list[str] = []
        self.entered: list[str] = []
        self._buffer = ""

    def run(self, argv: list[str]) -> bool:
        if argv[1] == "set-buffer":
            self._buffer = argv[-1]
        elif argv[1] == "paste-buffer":
            self.pasted.append(self._buffer)
            self.input += self._buffer if len(self._buffer) <= 1000 else placeholder(self._buffer)
        elif argv[-1] == "Enter":
            self.entered.append(self.input)
            self.input, self.above = "", TURN
        return True

    def capture(self, session: str) -> str:
        return codex_screen(self.input or COMPOSER, sign=self.sign, ruled=self.ruled, above=self.above)


def _messages(tmp_path, pane, line=MESSAGE, log=None) -> PaneTypist:
    typist = _typist(tmp_path, pane, log)
    typist.guard("message", lambda _item, _row: None)
    typist.queue("wt-c", "id-c", "message", line)
    return typist


def _codex_flush(typist, state="free") -> list[dict]:
    return typist.flush(_codex_rows(state=state), lambda row: "codex")


@pytest.mark.parametrize("ruled", [False, True], ids=["blank-frame", "ruled-frame"])
@pytest.mark.parametrize("sign", ["›", "»"])
@pytest.mark.parametrize("line", [MESSAGE, LONG_MESSAGE], ids=["typed-out", "placeholder"])
def test_a_message_into_an_idle_codex_is_entered_once_whatever_its_prompt_sign(tmp_path, line, sign, ruled):
    pane = CodexPane(sign=sign, ruled=ruled)
    typist = _messages(tmp_path, pane, line)
    assert len(_codex_flush(typist)) == 1 and typist.pending() == []
    assert _codex_flush(typist) == [] and pane.pasted == [line] and len(pane.entered) == 1


def test_a_message_waits_while_codex_works_though_its_row_says_free(tmp_path):
    pane = CodexPane()
    pane.above = TURN  # it compacted in the middle of its turn, and a hook said `free`
    typist = _messages(tmp_path, pane)
    assert _codex_flush(typist) == [] and pane.pasted == []
    assert typist.pending()[0]["hold"] == "a turn is running in the pane"
    pane.above = EARLIER
    assert len(_codex_flush(typist)) == 1 and len(pane.entered) == 1


def test_a_turn_that_began_around_our_line_gets_no_enter_and_proves_nothing(tmp_path):
    pane = CodexPane()
    real_run = pane.run

    def run(argv):
        done = real_run(argv)
        if argv[1] == "paste-buffer":
            pane.above = TURN
        return done

    pane.run = run
    typist = _messages(tmp_path, pane)
    for state in ("free", "busy", "attention", "free"):
        assert _codex_flush(typist, state) == [] and pane.entered == []
        assert typist.pending()[0]["hold"] == UNSUBMITTED
    pane.above = EARLIER  # that turn ended
    assert len(_codex_flush(typist)) == 1
    assert pane.pasted == pane.entered == [MESSAGE], "sent once, after the turn, and never typed again"


@pytest.mark.parametrize("line", [MESSAGE, LONG_MESSAGE], ids=["typed-out", "placeholder"])
def test_what_the_operator_wrote_behind_our_line_is_never_sent(tmp_path, line):
    pane = CodexPane()
    real_run = pane.run
    pane.run = lambda argv: (
        real_run(argv) and (argv[1] != "paste-buffer" or setattr(pane, "input", pane.input + " wait,")) or True
    )
    typist = _messages(tmp_path, pane, line)
    for _ in range(3):
        assert _codex_flush(typist) == []
    assert pane.entered == [] and pane.pasted == [line]
    assert typist.note_prompt("wt-c", line + " wait,") is not None and typist.pending() == [], "their own Enter settles it"


@pytest.mark.parametrize(
    "screen",
    [
        codex_screen("rm -r build", sign="!"),
        codex_screen("", sign="!"),
        codex_screen("half a sentence"),
        codex_screen(MESSAGE).replace(FOOTER, f"  and a second paragraph\n\n{FOOTER}"),
        codex_screen(placeholder(LONG_MESSAGE)),
        SENT + "Allow command?\n\n› 1. Yes, proceed\n  2. No\n\n  Press enter to confirm\n",
        SENT + "Some other screen\n",
    ],
    ids=["shell-command", "shell-mode", "draft", "draft-with-an-empty-row", "another-paste", "approval", "no-input"],
)
def test_no_other_codex_screen_reads_as_our_line_or_as_empty(screen):
    """The sent prompt above is our own line word for word: only the input counts."""
    assert not still_drafted("codex", MESSAGE, screen)
    assert decide_typing("codex", "free", screen) is not None and not submitted("codex", screen, MESSAGE)


def test_words_of_the_placeholder_in_the_transcript_are_no_empty_composer():
    quoted = f"• Codex draws “{COMPOSER}” there.\n\n"
    assert decide_typing("codex", "free", codex_screen("half a sentence", above=quoted)) is not None
    assert holds_draft(codex_screen("half a sentence", above=quoted)) and not holds_draft(codex_screen())
    assert decide_typing("codex", "free", codex_screen(above="• Ran the tests\n  └ Working (12s • esc to interrupt)\n\n")) is None


# ── the hook, over HTTP (main.py's `UserPromptSubmit` path) ───────────────────


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    """A real status handler over a rack database, on a loopback port: `(port, db)`."""
    monkeypatch.setattr(main_module, "list_tmux_sessions", dict)
    (tmp_path / ".claude-a").mkdir()
    registry = ProfileRegistry(
        [Profile("claude-a", "A", "claude", str(tmp_path / ".claude-a"), True)],
        "claude-a",
        home=tmp_path,
        source="file",
        which=lambda name: f"/usr/bin/{name}",
    )
    db = RackDb(tmp_path / "rack.sqlite")
    handler = build_status_handler(
        profiles=registry,
        rack_db=db,
        decision_secret=DecisionSecret("a-secret"),
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        settings=DEV_SETTINGS,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], db
    httpd.shutdown()
    httpd.server_close()


def _call(port: int, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path, body=json.dumps(body) if body is not None else None)
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    try:
        return response.status, json.loads(raw)
    except ValueError:
        return response.status, {}


def _prompt(port: int, prompt: str) -> int:
    return _call(port, "POST", "/hook?event=UserPromptSubmit&session=wt-c", {"prompt": prompt})[0]


def test_a_user_prompt_submit_hook_settles_the_line_through_the_route(bridge):
    port, db = bridge
    queue = PaneTypist(db, capture=lambda s: None)
    queue.queue("wt-c", "id-c", "tell", LINE)
    assert _prompt(port, "please fix the nav") == 200 and len(queue.pending()) == 1, "not ours: the line still waits"
    assert _prompt(port, LINE) == 200 and queue.pending() == [], "the agent's own word settles it"


def test_a_failing_hook_confirm_never_costs_the_hook_its_state(bridge, monkeypatch, capsys):
    port, _db = bridge

    def locked(self, session, prompt):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(PaneTypist, "note_prompt", locked)
    assert _prompt(port, LINE) == 200
    status, row = _call(port, "GET", "/status?session=wt-c")
    assert status == 200 and row["state"] == "busy", "the turn's state is recorded all the same"
    assert "typist: wt-c hook confirm failed (OperationalError)" in capsys.readouterr().err


# ── a line's id is its name for good (§ QUEUED) ───────────────────────────────


def test_a_refused_line_takes_an_id_that_no_flush_ever_lists(tmp_path):
    typist = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=lambda s: None)
    refused = typist.refuse("wt-a", "tell", "use 410", "no live worker")
    queued = typist.queue("wt-a", "L1", "tell", "use 404")
    assert queued > refused, "one namespace: a later line never reuses a refused one's id"
    assert [item["id"] for item in typist.pending()] == [queued]
    assert typist.line(refused)["dropped"] == "no live worker" and typist.line(queued)["dropped"] is None
    assert typist.drop(refused, "dropped by the lead") is None


def test_no_drop_takes_a_line_while_a_flush_is_typing_it(tmp_path):
    """The race a receipt would lie about: a `lead drop` or a superseding tell landing between the keys
    and the settle. The line arrives, and the drop says it could not."""
    typist: PaneTypist
    attempts: list = []

    def send(session, cli, text):
        line_id = typist.pending(session)[0]["id"]
        attempts.append(typist.drop(line_id, "dropped by the lead"))
        attempts.append(typist.drop_pending(session, "superseded", kinds=("tell",)))

    typist = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=lambda s: BOX, send=send)
    line_id = typist.queue("wt-a", "L1", "tell", "<lead-message/> use 410")
    typed = typist.flush({"wt-a": {"live": True, "state": "free", "lineage": {"id": "L1"}}}, lambda row: "claude")
    assert [item["id"] for item in typed] == [line_id] and attempts == [None, 0]
    line = typist.line(line_id)
    assert line["delivered_at"] is not None and line["dropped"] is None


def test_superseding_never_drops_a_line_already_in_the_input(tmp_path):
    typist = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=lambda s: BOX, send=lambda s, cli, text: UNSUBMITTED)
    typed = typist.queue("wt-a", "L1", "tell", "<lead-message/> use 410")
    waiting = typist.queue("wt-a", "L1", "tell", "<lead-message/> and say so")
    typist.flush({"wt-a": {"live": True, "state": "free", "lineage": {"id": "L1"}}}, lambda row: "claude")
    assert typist.drop_pending("wt-a", "superseded", kinds=("tell",)) == 1, "only the line nobody has typed yet"
    assert [item["id"] for item in typist.pending()] == [typed] and typist.line(waiting)["dropped"] == "superseded"


def test_the_owners_typed_too_takes_a_typed_line_but_never_one_being_typed(tmp_path):
    """The wake's owner drops a typed line whose pane is no longer the lead's (`typed_too`); no drop, that
    one included, lands while a flush is typing the line."""
    typist: PaneTypist
    attempts: list = []

    def send(session, cli, text):
        attempts.append(typist.drop(typist.pending(session)[0]["id"], "the lead moved", typed_too=True))
        return UNSUBMITTED

    typist = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=lambda s: BOX, send=send)
    line_id = typist.queue("wt-a", "L1", "wake", "<rack-wake/> S1 ready")
    typist.flush({"wt-a": {"live": True, "state": "free", "lineage": {"id": "L1"}}}, lambda row: "claude")
    assert attempts == [None], "mid-type: not even the owner"
    assert typist.drop(line_id, "dropped by the lead") is None, "in the input: not a plain drop"
    assert typist.drop(line_id, "the lead moved", typed_too=True)["id"] == line_id


def test_superseding_skips_a_line_typed_before_a_restart(tmp_path):
    before = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=lambda s: BOX, send=lambda s, cli, text: UNSUBMITTED)
    typed = before.queue("wt-a", "L1", "tell", "<lead-message/> use 410")
    before.flush({"wt-a": {"live": True, "state": "free", "lineage": {"id": "L1"}}}, lambda row: "claude")
    after = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=lambda s: BOX)  # nothing in memory; the row says typed
    assert after.drop_pending("wt-a", "superseded", kinds=("tell",)) == 0
    assert [item["id"] for item in after.pending()] == [typed]


# ── a line's trail survives a restart (§ SUBMITTED) ───────────────────────────


def test_keys_typed_before_a_restart_are_never_typed_again_and_entered_on_the_sighting(tmp_path):
    pane = Pane()  # a TUI still starting: the keys go in, the box does not show them
    before = _typist(tmp_path, pane)
    item = before.queue("wt-c", "id-c", "brief", S3_LINE)
    before.flush(_rows(), lambda row: "claude")
    trail = before.lines([item])[item]
    assert trail["typed_at"] and trail["entered_at"] is None and trail["last_hold"] == UNSUBMITTED
    after = _typist(tmp_path, pane)  # nothing in memory: the row says the keys went in
    assert after.flush(_rows(), lambda row: "claude") == [] and pane.typed == [S3_LINE]
    assert after.pending()[0]["hold"] == TYPED_UNSEEN and after.drop(item, "x") is None, "in the input: never dropped"
    pane.screen = drafted_box(S3_LINE)
    assert [line["id"] for line in after.flush(_rows(), lambda row: "claude")] == [item]
    assert pane.typed == [S3_LINE] and pane.enters == 1
    trail = after.lines([item])[item]
    assert trail["receipt"] == "screen" and trail["entered_at"] and trail["delivered_at"]


def test_an_enter_before_a_restart_still_counts_when_the_box_is_empty_after_it(tmp_path):
    slow = FakeTmux(drafted_box(S3_LINE))  # the TUI never shows it leave while this bridge looks
    before = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=slow.capture, run=slow.run, sleep=lambda s: None)
    item = before.queue("wt-c", "id-c", "brief", S3_LINE)
    before.flush(_rows(), lambda row: "claude")
    assert slow.enters == SUBMIT_TRIES and before.lines([item])[item]["entered_at"]
    empty = FakeTmux(BOX)
    after = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=empty.capture, run=empty.run, sleep=lambda s: None)
    assert [line["id"] for line in after.flush(_rows(), lambda row: "claude")] == [item]
    assert empty.calls == [], "no key and no Enter: the empty box after our Enter is the proof"
    assert after.lines([item])[item]["receipt"] == "screen"


def test_the_hook_is_the_receipt_and_a_hold_is_kept_with_its_start(tmp_path):
    pane = Pane(drafted_box("someone else's draft, long enough to count as one"))
    clock = Clock()
    typist = PaneTypist(RackDb(tmp_path / "rack.sqlite"), capture=pane.capture, run=pane.run, sleep=lambda s: None, clock=clock)
    item = typist.queue("wt-c", "id-c", "brief", S3_LINE)
    typist.flush(_rows(), lambda row: "claude")
    held = clock()
    clock.now += 60
    typist.flush(_rows(), lambda row: "claude")
    trail = typist.lines([item])[item]
    assert (trail["last_hold"], trail["held_at"], trail["typed_at"]) == ("a draft is in the input box", held, None)
    assert typist.note_prompt("wt-c", S3_LINE) == item
    assert typist.lines([item])[item]["receipt"] == "hook"


@pytest.mark.parametrize(
    "pane, held",
    [
        (BOX, False),
        (drafted_box("half a sentence"), True),
        (SUGGESTED, False),
        (IDLE_CODEX, False),
        ("› and the other bed\n  ? for shortcuts", True),
        ("$ make\nall is built\n$ ", False),
        ("", False),
    ],
)
def test_holds_draft_reads_either_agents_input_and_nothing_else(pane, held):
    assert holds_draft(pane) is held
