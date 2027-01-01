"""`tldrack turn result`, from its wire to the card: `turn_witness.py`, `project_map/cards.py` and `POST /turn/result` over real HTTP.

A hook is posted as the relay posts it, with its pane, and a transcript is written as Claude writes one. The rack, its runs and its
repositories are `test_map_routes.py`'s. `schemas/tests/map-cards.test.ts` replays the same fixture."""

import copy
import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from test_map_routes import BOATS, KITES, PAGE, World
from test_map_run_sources import PLAN
from test_memory_routes import EVIL, LINEAGES, PANE_OF
from tldrack import mission_cli, transcript, turn_cli
from tldrack.features import PROJECT_MAP, QUIET_TURNS
from tldrack.project_map import cards, wire
from tldrack.project_map.store import MapEvent, MapRefused
from tldrack.quiet_turns import QUIET_ROUTE
from tldrack.turn_witness import NAMES_COMMAND, PANES_MAX, REFUSALS, NoTurn, RunningTurn, TurnWitness

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-cards.json").read_text(encoding="utf-8"))
CHECKS = {
    "write": cards.check_write,
    "write_done": cards.check_write,
    "receipt": cards.check_receipt,
    "error": cards.check_error,
    "error_unplaced": cards.check_error,
    "request": cards.check_request,
    "reply": cards.check_reply,
    "session_request": cards.check_session_request,
    "session_reply": cards.check_session_reply,
    "words_request": cards.check_words_request,
    "words_reply": cards.check_words_reply,
    "cards_request": cards.check_cards_request,
    "cards_reply": cards.check_cards_reply,
}
CONVERSATION = "c0c0c0c0-0000-4000-8000-0000000000a1"
COMMAND = "tldrack turn result <<'JSON'\n{}\nJSON"
SAID = {**FIXTURE["values"]["write_done"], "press": "card-0000000000000001"}


def uuid(number, kind="7a7a7a7a"):
    return f"{kind}-0000-4000-8000-{number:012d}"


# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────────


def changed(case):
    root = {"it": copy.deepcopy(FIXTURE["values"][case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    if case.get("absent"):
        del parent[last]
    else:
        parent[last] = case["repeat"][0] * case["repeat"][1] if "repeat" in case else case["value"]
    return root["it"]


@pytest.mark.parametrize("of", FIXTURE["values"])
def test_reads_every_whole_value(of):
    value = FIXTURE["values"][of]
    assert CHECKS[of](copy.deepcopy(value)) == value


@pytest.mark.parametrize("case", FIXTURE["accepted"], ids=lambda case: case["why"])
def test_accepts(case):
    assert CHECKS[case["of"]](changed(case))


@pytest.mark.parametrize("case", FIXTURE["refused"], ids=lambda case: case["why"])
def test_refuses_at_the_same_place(case):
    with pytest.raises(wire.MapInvalid) as refused:
        CHECKS[case["of"]](changed(case))
    # The checks name a whole value `request` or `reply`; the fixture names it as it does itself.
    whole = "request" if case["of"].startswith("write") or case["of"].endswith("request") else "reply"
    assert refused.value.at == whole + case["refused_at"].removeprefix(case["of"])


# ── The rack ──────────────────────────────────────────────────────────────────────────────────────────────────────


class Rack(World):
    """The map's rack, with turns that run in its sessions."""

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.transcript = tmp_path / ".claude-a" / "projects" / "boats" / f"{CONVERSATION}.jsonl"
        self.transcript.parent.mkdir(parents=True)
        self.project = self.enroll()["id"]
        self.turns = 0

    def write(self, text, number, **more):
        entry = {
            "type": "user",
            "uuid": uuid(number),
            "promptId": uuid(number, "9b9b9b9b"),
            "sessionId": CONVERSATION,
            "message": {"role": "user", "content": text},
            **more,
        }
        with self.transcript.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry) + "\n")

    def hook(self, event, session="rs-dev-a", *, pane=True, **body):
        payload = {"hook_event_name": event, "session_id": CONVERSATION, "transcript_path": str(self.transcript), **body}
        named = "" if pane else f"&session={session}"
        response, text = self.rack.call(
            "POST",
            f"/hook?event={event}{named}",
            {k: v for k, v in payload.items() if v is not None},
            pane=PANE_OF[session] if pane else None,
        )
        assert response.status == 200, text
        return json.loads(text)

    def runs_command(self, session="rs-dev-a", command=COMMAND, **body):
        self.hook("PreToolUse", session, tool_name="Bash", tool_input={"command": command}, **body)

    def turn(self, *, run=True, text="Fold a boat"):
        """A new Claude turn, and in it the command."""
        self.turns += 1
        self.prompt = {"prompt_id": uuid(self.turns, "9b9b9b9b")}
        self.write(text, self.turns)
        self.hook("UserPromptSubmit", prompt=text, **self.prompt)
        if run:
            self.runs_command(**self.prompt)
        return uuid(self.turns)

    def codex(self, turn_id, session="rs-dev-a", **body):
        """A turn of Codex, whose transcript the rack does not read as Claude's."""
        named = {"turn_id": turn_id, "transcript_path": None, **body}
        self.hook("UserPromptSubmit", session, prompt="Fold a boat", **named)
        self.runs_command(session, **named)

    def send(self, said=None, session="rs-dev-a", *, status=200, pane=None, headers=None, **more):
        body = {**SAID, **(said or {}), **more}
        response, text = self.rack.call(
            "POST", cards.MAP_CARD_ROUTE, body, pane=pane or PANE_OF.get(session or ""), headers=headers
        )
        reply = json.loads(text)
        assert response.status == status, reply
        assert response.getheader("Cache-Control") == "no-store"
        return cards.check_receipt(reply) if status == 200 else reply

    def denied(self, code, *args, **more):
        before = self.events()
        reply = cards.check_error(self.send(*args, status=cards.REFUSALS[code], **more))
        assert reply["code"] == code, reply
        assert self.events() == before, "a refusal stores nothing"
        return reply

    def card(self, ref, *, session=None):
        response, text = self.rack.call(
            "POST",
            "/map",
            {"op": "card", "project": self.project, "card": ref},
            pane=PANE_OF.get(session or ""),
            headers=PAGE if session is None else None,
        )
        assert response.status == 200, text
        return cards.check_reply(json.loads(text))

    def kept(self):
        with self.map.store.db.read() as conn:
            return conn.execute("SELECT COUNT(*) FROM map_events WHERE kind = 'result'").fetchone()[0]


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    transcript.configure_transcript_roots([str(tmp_path / ".claude-a")])
    yield built
    transcript.configure_transcript_roots(())
    built.httpd.shutdown()
    built.httpd.server_close()


# ── One turn leaves one card ──────────────────────────────────────────────────────────────────────────────────────


def test_a_running_turn_leaves_one_card_that_says_whose_it_is(rack):
    turn = rack.turn()
    written = FIXTURE["values"]["write"]
    receipt = rack.send(written, evidence=[])
    assert (receipt["project"]["id"], receipt["replayed"]) == (rack.project, False)
    reply = rack.card(receipt["card"])
    card = reply["card"]
    assert card["actor"] == {"kind": "session", "lineage": LINEAGES["rs-dev-a"], "name": "rs-dev-a"}
    assert (card["title"], card["outcome"], card["limits"]) == (written["title"], written["outcome"], written["weakest"])
    assert card["card"] == {"standing": "provisional", "how": written["how"], "next": written["next"]}
    assert card["proof"] == {"kind": "claim", "pr": written["pr"]} and card["scope"] == written["scope"]
    (source,) = reply["sources"]
    assert source["locator"] == {"kind": "turn", "conversation": CONVERSATION, "turn": turn}
    assert card["evidence"] == [source["id"]] and reply["absent"] == []
    assert rack.card(receipt["card"], session="rs-dev-a") == reply
    assert not wire.can_settle(card), "a claim closes nothing"


def test_nothing_left_to_decide_is_an_answer(rack):
    rack.turn()
    assert rack.card(rack.send(next=None)["card"])["card"]["card"]["next"] is None


def test_the_same_turn_changes_its_card_and_its_history_keeps_what_it_said(rack):
    rack.turn()
    first = rack.send()
    rack.runs_command(**rack.prompt)
    second = rack.send(press="card-0000000000000002", outcome="It sank after all.")
    assert second["card"] == first["card"] and second["rev"] > first["rev"]
    assert rack.card(first["card"])["card"]["outcome"] == "It sank after all."
    rack.runs_command(**rack.prompt)
    same = rack.send(press="card-0000000000000003", outcome="It sank after all.")
    assert (same["rev"], same["replayed"]) == (second["rev"], True)
    assert rack.kept() == 2


def test_each_turn_has_a_card_of_its_own(rack):
    rack.turn()
    first = rack.send()
    rack.hook("Stop", **rack.prompt)
    rack.turn()
    second = rack.send(press="card-0000000000000002", outcome="Another thing.")
    assert second["card"] != first["card"]
    assert rack.card(first["card"])["card"]["outcome"] == SAID["outcome"]


def test_a_codex_turn_is_named_by_its_hook(rack):
    rack.codex("turn-0001")
    (source,) = rack.card(rack.send()["card"])["sources"]
    assert source["locator"] == {"kind": "turn", "conversation": CONVERSATION, "turn": "turn-0001"}


def test_a_worker_s_card_rests_on_its_step_and_is_on_the_page_of_its_run(rack):
    rack.step("S1", "Fold the hulls", session="rs-dev-a", lineage=LINEAGES["rs-dev-a"])
    rack.turn()
    ref = rack.send()["card"]
    assert [source["locator"]["kind"] for source in rack.card(ref)["sources"]] == ["turn", "step"]
    assert ref in {record["id"] for record in rack.select(rack.project, rack.run_ref(rack.project))["records"]}


def test_a_step_that_another_session_of_the_name_had_is_not_the_card_s(rack):
    rack.step("S1", "Fold the hulls", session="rs-dev-a", lineage=LINEAGES["rs-dev-b"])
    rack.turn()
    assert [source["locator"]["kind"] for source in rack.card(rack.send()["card"])["sources"]] == ["turn"]


def test_a_lead_s_card_rests_on_its_run_and_one_of_a_run_with_no_repository_on_the_turn_alone(rack):
    def leads(repo):
        run = rack.runs.start(
            lead_identity=LINEAGES["rs-dev-a"],
            lead_session="rs-dev-a",
            profile="a",
            title="Fold more boats",
            plan_path=PLAN,
            plan_text="# a plan",
            run_dir=lambda run_id: rack.folder / run_id,
            repo=repo,
        )
        rack.turn()
        reply = rack.card(rack.send(press=f"card-{rack.turns:016d}")["card"])
        rack.hook("Stop", **rack.prompt)
        rack.runs.end(run["id"], "Done.")
        return [source["locator"]["kind"] for source in reply["sources"]]

    assert leads(BOATS) == ["turn", "run"]
    assert leads(None) == ["turn"]


def test_a_step_whose_session_is_not_known_yet_is_not_claimed(rack):
    rack.step("S1", "Fold the hulls", session="rs-dev-a", lineage=None)
    rack.turn()
    assert [source["locator"]["kind"] for source in rack.card(rack.send()["card"])["sources"]] == ["turn"]


def test_a_card_that_is_not_there_is_an_unknown_ref(rack):
    rack.refused("unknown_ref", {"op": "card", "project": rack.project, "card": "result-0123456789ab"})


def test_a_search_finds_the_words_of_a_card(rack):
    rack.turn()
    ref = rack.send(how="Counted with a sandglass.")["card"]
    found = rack.ask_map({"op": "search", "project": rack.project, "text": "sandglass", "known_at": None})
    assert ref in json.dumps(found)


# ── Who may not ───────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_pane_that_is_nobody_s_or_somebody_else_s_leaves_no_card(rack):
    rack.turn()
    rack.denied("no_session", session=None)
    rack.denied("no_session", pane="%99")
    rack.denied("no_session", session="rs-dev-e")  # a live session with no lineage
    rack.live["rs-dev-b"]["cwd"] = rack.rows[0]["path"]
    rack.denied("no_turn", session="rs-dev-b")


@pytest.mark.parametrize("field", ["session", "project", "conversation", "turn", "actor"])
def test_a_request_that_says_who_asks_is_refused(rack, field):
    rack.turn()
    rack.denied("invalid", {field: "rs-dev-b"})


def test_another_site_s_page_is_refused(rack):
    rack.turn()
    response, _text = rack.rack.call("POST", cards.MAP_CARD_ROUTE, SAID, pane=PANE_OF["rs-dev-a"], headers=EVIL)
    assert response.status == 403 and rack.kept() == 0


def test_a_turn_that_is_over_leaves_nothing_however_it_ended(rack):
    for event in ("Stop", "StopFailure", "SessionEnd"):
        rack.turn()
        rack.hook(event, **rack.prompt)
        rack.denied("no_turn")


def test_a_canceled_turn_leaves_nothing_though_no_hook_said_so(rack):
    rack.turn()
    rack.write("[Request interrupted by user]", 900, promptId=None)
    rack.denied("no_turn")


def test_a_codex_interrupt_ends_the_turn(rack):
    rack.codex("turn-0001")
    rack.hook("Interrupt", turn_id="turn-0001", transcript_path=None)
    assert rack.send(status=409)["code"] in ("no_turn", "unproven_turn")
    assert rack.kept() == 0


def test_a_command_left_by_an_old_turn_is_not_the_new_one_s(rack):
    rack.turn()
    old = rack.send()
    rack.hook("Stop", **rack.prompt)
    rack.turn(run=False)
    rack.denied("unproven_turn")
    rack.denied("unproven_turn", press="card-0000000000000002")
    rack.runs_command(**rack.prompt)
    rack.denied("press_conflict")  # the old press, sent again out of the new turn
    assert rack.card(old["card"])["card"]["rev"] == old["rev"]


def test_a_transcript_that_still_ends_in_the_turn_before_proves_nothing(rack):
    rack.turn()
    rack.hook("Stop", **rack.prompt)
    late = {"prompt_id": uuid(2, "9b9b9b9b")}
    rack.hook("UserPromptSubmit", prompt="Fold another", **late)
    rack.runs_command(**late)
    rack.denied("unproven_turn")
    rack.write("Fold another", 2)
    assert rack.send()["replayed"] is False


def test_an_older_claude_that_names_no_prompt_is_held_to_the_turn_that_ended(rack):
    rack.turn(run=False)
    rack.runs_command()
    first = rack.send()
    rack.hook("Stop")
    rack.hook("UserPromptSubmit", prompt="Fold another")
    rack.runs_command()
    rack.denied("unproven_turn", press="card-0000000000000002")
    rack.write("Fold another", 2, promptId=None)
    assert rack.send(press="card-0000000000000002")["card"] != first["card"]


def test_a_subagent_of_the_conversation_does_not_speak_for_it(rack):
    rack.turn(run=False)
    rack.runs_command(agent_id="a1", **rack.prompt)
    rack.denied("not_main")
    rack.runs_command(**rack.prompt)
    rack.runs_command(agent_id="a1", **rack.prompt)
    rack.denied("not_main")
    rack.runs_command(**rack.prompt)
    assert rack.send()


@pytest.mark.parametrize("turn_id", [None, "", 7, "a turn\nof two lines"])
def test_a_codex_turn_with_no_usable_id_is_refused(rack, turn_id):
    rack.codex(turn_id)
    rack.denied("unproven_turn")


def test_a_hook_that_only_names_its_session_is_no_witness(rack):
    rack.turn(run=False)
    rack.hook("PreToolUse", pane=False, tool_name="Bash", tool_input={"command": COMMAND}, **rack.prompt)
    rack.denied("unproven_turn")


def test_one_run_of_the_command_is_one_request(rack):
    rack.turn()
    rack.send()
    rack.denied("unproven_turn", press="card-0000000000000002")


def test_a_bridge_that_started_since_asks_for_the_command_again():
    witness = TurnWitness(opening=lambda _s: None, reread=lambda _s: None, running=lambda _s: True)
    with pytest.raises(NoTurn) as refused:
        witness.witnessed("rs-dev-a", "%1", "card-1")
    assert refused.value.code == "unproven_turn"


# ── Where ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_session_in_no_enrolled_repository_leaves_nothing(rack):
    rack.turn()
    rack.live["rs-dev-a"]["cwd"] = rack.rows[1]["path"]
    rack.hook("PreToolUse", tool_name="Bash", tool_input={"command": COMMAND}, cwd=rack.rows[1]["path"], **rack.prompt)
    rack.denied("unknown_project")


def test_a_worker_in_another_repository_than_its_run_s_leaves_nothing_in_either(rack):
    rack.enroll(KITES, "Kite shop")
    rack.step("S1", "Fold the hulls", session="rs-dev-a", lineage=LINEAGES["rs-dev-a"])
    rack.live["rs-dev-a"]["cwd"] = rack.rows[1]["path"]
    rack.turn()
    rack.hook("PreToolUse", tool_name="Bash", tool_input={"command": COMMAND}, cwd=rack.rows[1]["path"], **rack.prompt)
    rack.denied("unknown_project")


def test_a_repository_that_cannot_be_asked_about_keeps_nothing(rack, monkeypatch):
    rack.turn()
    found = rack.map.store.project_at(rack.rows[0]["path"])
    rack.rows = None
    rack.denied("unknown_project")
    monkeypatch.setattr(rack.map.store, "project_at", lambda _path: found)  # it went right after it was found
    assert rack.denied("unplaced")["reason"] == "unavailable"


def test_off_is_off_for_the_rack_and_for_the_project(rack):
    rack.turn()
    rack.operate({"op": "configure", "project": rack.project, "if_rev": 1, "label": None, "enabled": False})
    rack.denied("off")
    rack.rack.switches.save({"set": {PROJECT_MAP: False}})
    rack.denied("off")


# ── What it says ──────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "pr", ["javascript:alert(1)", "http://example.com/7", "https://user:word@example.com/7", 'https://e.example/"><b>']
)
def test_a_link_that_is_no_plain_https_one_is_refused_and_never_quoted(rack, pr):
    rack.turn()
    assert rack.denied("invalid", pr=pr)["error"] == "request.pr is a plain https link"


def test_a_secret_is_taken_out_of_the_words_and_refused_where_it_would_name_something_else(rack):
    secret = "ghp_" + "a1B2" * 9
    rack.turn()
    for said in ({"pr": f"https://example.com/{secret}"}, {"scope": {"paths": [secret], "revision": None, "conditions": None}}):
        assert secret not in rack.denied("invalid", said)["error"]
    kept = rack.card(rack.send(how=f"Asked with {secret}.")["card"])
    assert secret not in json.dumps(kept) and kept["card"]["card"]["how"].startswith("Asked with ")


def test_a_conversation_with_no_id_of_its_own_is_refused(rack):
    rack.codex("turn-0001", session_id="a thread")
    rack.denied("invalid")


def test_a_session_cannot_say_that_its_card_is_settled(rack):
    rack.turn()
    card = rack.card(rack.send()["card"])["card"]
    said = {name: value for name, value in card.items() if name not in ("id", "project", "rev", "observed_at")}
    said["card"] = {**said["card"], "standing": "settled"}
    event = MapEvent("result", said, card["actor"], subject=card["id"], if_rev=card["rev"], press="card-0000000000000009")
    with pytest.raises(wire.MapInvalid, match="provisional"):
        rack.map.store.append_events(rack.project, [event])


def test_evidence_that_this_project_does_not_have_is_refused(rack):
    rack.turn()
    rack.denied("unknown_ref", evidence=["result-0123456789ab"])


def test_a_card_can_cite_what_a_run_led_to_before_anybody_opened_that_run(rack):
    rack.fill()
    (row,) = rack.ask_map({"op": "runs", "project": rack.project})["runs"]
    assert row["read"] is False
    rack.turn()
    ref = rack.send(evidence=[row["record"]["id"]])["card"]
    assert rack.card(ref)["absent"] == [{"id": row["record"]["id"], "state": "elsewhere", "reason": None}]


def test_a_purge_takes_the_words_of_a_card_at_every_version(rack):
    rack.turn()
    written = FIXTURE["values"]["write"]
    ref = rack.send(written, evidence=[])["card"]
    rack.map.store.purge_quotes(rack.project)
    card = rack.card(ref)["card"]
    assert [card[name] for name in ("card", "outcome", "limits", "scope")] == [None] * 4
    history = rack.ask_map({"op": "history", "project": rack.project, "record": ref})
    assert written["how"] not in json.dumps(history) and written["scope"]["conditions"] not in json.dumps(history)


def test_a_card_can_cite_another_card(rack):
    rack.turn()
    first = rack.send()["card"]
    rack.hook("Stop", **rack.prompt)
    rack.turn()
    reply = rack.card(rack.send(press="card-0000000000000002", evidence=[first])["card"])
    assert reply["absent"] == [{"id": first, "state": "elsewhere", "reason": None}]


# ── A request that is sent again ──────────────────────────────────────────────────────────────────────────────────


def test_a_retry_after_a_lost_answer_is_the_same_card(rack):
    rack.turn()
    first = rack.send()
    again = rack.send()
    assert (again["card"], again["rev"], again["replayed"]) == (first["card"], first["rev"], True)
    assert rack.kept() == 1
    rack.denied("press_conflict", outcome="Another thing.")


def test_the_command_leaves_the_card_of_the_pane_it_runs_in(rack, monkeypatch):
    rack.turn()
    monkeypatch.setenv("TLDRACK_STATUS_PORT", str(rack.rack.port))
    monkeypatch.setenv("TMUX_PANE", PANE_OF["rs-dev-a"])
    said = {name: SAID[name] for name in ("title", "outcome", "how", "weakest", "next")}
    done = CliRunner().invoke(turn_cli.turn, ["result"], input=json.dumps(said))
    assert done.exit_code == 0, done.output
    ref = cards.card_id(rack.project, RunningTurn(CONVERSATION, uuid(1)))
    assert done.output == f"result: {ref} is on the map of Paper boats, provisional until this work is over\n"
    assert rack.card(ref)["card"]["outcome"] == SAID["outcome"]


@pytest.mark.parametrize("lost", [1, cards.TRIES])
def test_a_write_that_another_one_overtook_is_made_anew_and_not_for_ever(rack, monkeypatch, lost):
    append, tried = rack.map.store.append_events, []

    def overtaken(*args, **named):
        tried.append(args)
        if len(tried) <= lost:
            raise MapRefused("stale_rev", "it moved on")
        return append(*args, **named)

    monkeypatch.setattr(rack.map.store, "append_events", overtaken)
    rack.turn()
    if lost < cards.TRIES:
        assert rack.send()["replayed"] is False
    else:
        rack.denied("stale_rev")
    assert len(tried) == min(lost + 1, cards.TRIES)


def test_the_command_says_that_it_does_not_know_when_no_answer_comes_twice(monkeypatch):
    def call(*_args, **_kwargs):
        raise mission_cli.BridgeUnreachable("bridge not reachable: cut short")

    monkeypatch.setattr(turn_cli, "call", call)
    said = {name: SAID[name] for name in ("title", "outcome", "how", "weakest", "next")}
    done = CliRunner().invoke(turn_cli.turn, ["result"], input=json.dumps(said))
    assert done.exit_code == 1 and "may be kept or not" in done.output and turn_cli.GO_ON in done.output


def test_the_command_sends_once_more_with_the_same_press_when_no_answer_came(monkeypatch):
    sent = []

    def call(route, body, *, missing):
        sent.append((route, body))
        if len(sent) == 1:
            raise mission_cli.BridgeUnreachable("bridge not reachable: cut short")
        return {"card": "result-1", "project": {"label": "Paper boats"}}

    monkeypatch.setattr(turn_cli, "call", call)
    said = {name: SAID[name] for name in ("title", "outcome", "how", "weakest", "next")}
    done = CliRunner().invoke(turn_cli.turn, ["result"], input=json.dumps(said))
    assert done.exit_code == 0 and "Paper boats" in done.output
    assert len(sent) == 2 and sent[0] == sent[1]
    assert cards.check_write(sent[0][1])["evidence"] == []


@pytest.mark.parametrize(
    "said", ["", "[]", "{", json.dumps({**SAID, "press": "card-0000000000000001"}), json.dumps({"title": "x"}), " " * 70_000]
)
def test_the_command_sends_nothing_that_is_wrong_and_holds_no_turn_open(monkeypatch, said):
    monkeypatch.setattr(turn_cli, "call", lambda *_a, **_k: pytest.fail("it was sent"))
    done = CliRunner().invoke(turn_cli.turn, ["result"], input=said)
    assert done.exit_code == 1 and turn_cli.GO_ON in done.output


def test_the_command_says_why_the_bridge_refused(monkeypatch):
    def call(*_args, **_kwargs):
        raise mission_cli.BridgeRefused(REFUSALS["not_main"], 403, {})

    monkeypatch.setattr(turn_cli, "call", call)
    said = {name: SAID[name] for name in ("title", "outcome", "how", "weakest", "next")}
    done = CliRunner().invoke(turn_cli.turn, ["result"], input=json.dumps(said))
    assert done.exit_code == 1 and REFUSALS["not_main"] in done.output and turn_cli.GO_ON in done.output


# ── What it leaves alone ──────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("quiet", [True, False])
def test_a_card_changes_neither_the_row_nor_whether_the_turn_is_quiet(rack, quiet):
    def row():
        _response, text = rack.rack.call("GET", "/snapshot", headers=PAGE)
        found = next(each for each in json.loads(text)["sessions"] if each["session"] == "rs-dev-a")
        return {name: value for name, value in found.items() if "age" not in name}, text

    rack.rack.switches.save({"set": {QUIET_TURNS: True}})
    wake = "<task-notification><task-id>fixture</task-id><status>completed</status></task-notification>"
    rack.turn(text=wake)
    if quiet:
        response, text = rack.rack.call("POST", QUIET_ROUTE, {}, pane=PANE_OF["rs-dev-a"])
        assert response.status == 200, text
    before, _text = row()
    rack.send(outcome="The walrus floats.")
    after, text = row()
    assert after == before and b"walrus" not in text
    answer = rack.hook("PreToolUse", tool_name="Read", tool_input={}, **rack.prompt)
    assert "walrus" not in json.dumps(answer)
    rack.hook("Stop", **rack.prompt)
    ended, _text = row()
    assert bool(ended.get("quiet")) is quiet
    assert ended.get("open_work") == before.get("open_work")


def test_a_fault_is_logged_by_its_kind_alone(rack, monkeypatch, capsys):
    rack.turn()

    def broken(*_args, **_kwargs):
        raise OSError("walrus")

    monkeypatch.setattr(cards, "save_card", broken)
    reply = rack.send(status=500)
    heard = capsys.readouterr()
    assert "walrus" not in json.dumps(reply) + heard.err + heard.out and "OSError" in heard.err


# ── The witness ───────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("command", "named"),
    [
        (COMMAND, True),
        ("cat card.json | tldrack turn result", True),
        ("tldrack --verbose turn result < card.json", True),
        ("tldrack turn quiet", False),
        ("tldrack turn results", False),
        ("mytldrack turn result", False),
    ],
)
def test_which_command_is_the_one(command, named):
    assert bool(NAMES_COMMAND.search(command)) is named


def test_a_renamed_session_keeps_the_command_it_ran():
    witness = TurnWitness(opening=lambda _s: None, reread=lambda _s: None, running=lambda _s: True)
    asked = {"tool_name": "Bash", "tool_input": {"command": COMMAND}, "session_id": CONVERSATION, "turn_id": "turn-1"}
    witness.note("rs-old", "%1", "PreToolUse", asked, subagent=False)
    assert witness.witnessed("rs-new", "%1", "card-1") == RunningTurn(CONVERSATION, "turn-1")
    witness.note("rs-new", "%1", "Stop", {}, subagent=True)
    assert witness.witnessed("rs-new", "%1", "card-1"), "a subagent's end is not the turn's"
    witness.note("rs-new", "%1", "Stop", {}, subagent=False)
    with pytest.raises(NoTurn):
        witness.witnessed("rs-new", "%1", "card-1")


def test_panes_that_are_long_gone_are_forgotten():
    witness = TurnWitness(opening=lambda _s: None, reread=lambda _s: None, running=lambda _s: True)
    asked = {"tool_name": "Bash", "tool_input": {"command": COMMAND}, "session_id": CONVERSATION, "turn_id": "turn-1"}
    for number in range(PANES_MAX + 1):
        witness.note(f"rs-{number}", f"%{number}", "PreToolUse", asked, subagent=False)
    assert witness.witnessed("rs-1", "%1", "card-1")
    with pytest.raises(NoTurn):
        witness.witnessed("rs-0", "%0", "card-1")
