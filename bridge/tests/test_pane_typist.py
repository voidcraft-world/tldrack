"""The bridge's typist (pane_typist.py): it types only into a free agent's empty input, and a queued
line is pinned to the agent it was meant for."""

import pytest

from tldrack.ledger.claude_fold import origin_of
from tldrack.pane_typist import (
    COMPOSER,
    KEYS_REFUSED,
    STALE,
    STALE_SECONDS,
    SUBMIT_TRIES,
    UNSUBMITTED,
    PaneTypist,
    claude_draft,
    decide_typing,
    one_line,
    plain,
    still_drafted,
    submitted,
    type_line,
    undimmed,
)
from tldrack.rack_db import RackDb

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
    assert origin_of({}, "please fix the nav", "main") == "human"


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
    assert (decide_typing(cli, "background", pane, tell=True) is None) is ready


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
    assert typist.drop_pending("wt-c", "superseded", kind="brief") == 1
    assert typist.drop_pending("wt-c", "gone", unpinned_only=True) == 0
    assert [p["kind"] for p in typist.pending()] == ["tell"]


# ── submit confirm (§ SUBMITTED, OR IT SAYS SO) ───────────────────────────────

LINE = '<lead-message from="lead-a" run="R1" step="S1"/> your brief is ready'
DRAFTED_CODEX = f"  >_ OpenAI Codex\n\n› {LINE}\n  ? for shortcuts\n"
APPROVAL_CODEX = "Allow command?\n› 1. Yes, proceed\n  2. No, and tell Codex what to do differently\n"


class FakeTmux:
    """`run` records argv; `capture` replays the panes the agent would draw after each Enter."""

    def __init__(self, *after_enter: str | None, refuse: bool = False) -> None:
        self.after_enter = list(after_enter)
        self.calls: list[list[str]] = []
        self.refuse = refuse
        self.enters = 0

    def run(self, argv: list[str]) -> bool:
        self.calls.append(argv)
        if argv[-1] == "Enter":
            self.enters += 1
        return not self.refuse

    def capture(self, session: str) -> str | None:
        index = min(self.enters, len(self.after_enter)) - 1
        return self.after_enter[index] if index >= 0 else None


def _type(cli: str, tmux: FakeTmux) -> str | None:
    return type_line("wt-c", cli, LINE, run=tmux.run, capture=tmux.capture, sleep=lambda s: None)


def test_submit_is_confirmed_by_the_input_coming_back_empty():
    tmux = FakeTmux(IDLE_CODEX)
    assert _type("codex", tmux) is None and tmux.enters == 1
    assert tmux.calls[1][:3] == ["tmux", "paste-buffer", "-p"], "Codex gets a bracketed paste"
    tmux = FakeTmux(BOX)
    assert _type("claude", tmux) is None and tmux.enters == 1
    assert tmux.calls[0][-2:] == ["--", LINE], "Claude gets the text as literal keys"


def test_a_line_still_in_the_input_gets_another_enter_bounded():
    tmux = FakeTmux(DRAFTED_CODEX, WORKING_CODEX)
    assert _type("codex", tmux) is None and tmux.enters == 2, "a running turn proves it left"
    tmux = FakeTmux(DRAFTED_CODEX)
    assert _type("codex", tmux) == UNSUBMITTED, "an honest answer: in the input, not sent"
    assert tmux.enters == SUBMIT_TRIES
    tmux = FakeTmux(drafted_box(LINE), BOX)
    assert _type("claude", tmux) is None and tmux.enters == 2


def test_no_enter_is_pressed_into_a_screen_that_does_not_show_our_line():
    tmux = FakeTmux(APPROVAL_CODEX)
    assert _type("codex", tmux) == UNSUBMITTED, "the keys went in: it must never be typed again"
    assert tmux.enters == 1, "an Enter here would approve the command"
    tmux = FakeTmux(None)
    assert _type("codex", tmux) == UNSUBMITTED and tmux.enters == 1, "an unreadable pane is not proof of anything"


def test_a_refused_paste_presses_no_enter_and_may_be_typed_again():
    tmux = FakeTmux(IDLE_CODEX, refuse=True)
    assert _type("codex", tmux) == KEYS_REFUSED and tmux.enters == 0


def test_still_drafted_reads_pasted_stubs_and_ignores_history():
    assert still_drafted("codex", LINE, "› [Pasted Content 1834 chars]\n  ? for shortcuts")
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
    panes["wt-c"] = IDLE_CODEX  # the operator pressed Enter
    typist.flush(_codex_rows(), lambda row: "codex")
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
        send=lambda s, cli, text: type_line(s, cli, text, run=codex.run, capture=codex.capture, sleep=lambda _: None),
        resubmit=lambda s, cli, text: resubmits.append(text) or False,
    )
    typist.queue("wt-c", "id-c", "tell", LINE)
    typist.flush(_codex_rows(state="free"), lambda row: "codex")
    assert typist.pending()[0]["hold"] == UNSUBMITTED
    typist.flush(_codex_rows(state="free"), lambda row: "codex")  # a stale `free`, the prompt still up
    assert codex.enters == 1 and resubmits == [], "no Enter on the prompt"
    codex.pane = IDLE_CODEX  # answered; the turn ran and ended
    typist.flush(_codex_rows(state="free"), lambda row: "codex")
    assert typist.pending() == [], "delivered"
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
