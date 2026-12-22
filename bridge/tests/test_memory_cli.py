"""`tldrack memory`: what an agent's pane sends, what it prints, and that a stale write is never retried.

Most tests run the CLI against a real `/memory` route (`test_memory_routes.build_rack`: no tmux, a pane map, fixed
lineages), so the pane header is what decides who writes. The ones that pin the request itself record it instead.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

import pytest
from click.testing import CliRunner

from tldrack import main as main_module
from tldrack import memory_cli
from tldrack.features import SHARED_MEMORY
from tldrack.findings import (
    FINDING_EVIDENCE_MAX_BYTES,
    FINDING_ID_RE,
    FINDING_REFUSALS,
    FINDING_SUBMISSION_ID_RE,
    FINDING_SUBMISSION_MAX_BYTES,
    FindingDetailRead,
    FindingRefused,
)
from tldrack.memory_cli import EXIT_STALE, FINDING_EXAMPLE, FINDING_NEXT, HANDOFF, OBSERVATIONS_PREFIX, memory
from test_memory_routes import PANE_OF, build_rack


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built, httpd = build_rack(tmp_path, monkeypatch)
    yield built
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def off_rack(tmp_path, monkeypatch):
    built, httpd = build_rack(tmp_path, monkeypatch, on=False)
    yield built
    httpd.shutdown()
    httpd.server_close()


class Calls:
    """Every bridge call the CLI makes, passed through to the real one."""

    def __init__(self, monkeypatch) -> None:
        self.made: list[tuple[str, object]] = []
        real = memory_cli.call

        def counted(path, body=None, **kwargs):
            self.made.append((path, body))
            return real(path, body, **kwargs)

        monkeypatch.setattr(memory_cli, "call", counted)

    def posts(self) -> list[object]:
        return [body for _path, body in self.made if body is not None]


def run(rack, session: str | None, *args: str, stdin: str | None = None):
    env = {"TLDRACK_STATUS_PORT": str(rack.port), "TMUX_PANE": PANE_OF[session] if session else None}
    return CliRunner().invoke(memory, list(args), env=env, input=stdin)


def envelope(stderr: str) -> dict:
    """The refusal's HTTP envelope: the last line of stderr."""
    return json.loads(stderr.strip().splitlines()[-1])


# ── dispatch and the request ────────────────────────────────────────────────────────────────────────────────


def test_memory_is_a_tldrack_subcommand_with_its_six_verbs():
    assert main_module.main.commands["memory"] is memory
    assert set(memory.commands) == {"get", "list", "set", "rm", "observe", "finding"}
    result = CliRunner().invoke(main_module.main, ["memory", "--help"], catch_exceptions=False)
    assert result.exit_code == 0
    for verb in ("get", "list", "set", "rm", "observe", "finding"):
        assert verb in result.stdout


class Recorded:
    def __init__(self) -> None:
        self.requests: list = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        raise OSError("recorded, not sent")


@pytest.mark.parametrize(
    "args",
    [
        ["get", "notes/a"],
        ["list"],
        ["set", "notes/a", "1", "--if-rev", "0"],
        ["rm", "notes/a", "--if-rev", "4"],
        ["observe", "the cache is per account"],
    ],
)
def test_every_verb_names_its_pane_defaults_to_the_rack_scope_and_never_says_who_writes(monkeypatch, args):
    recorded = Recorded()
    monkeypatch.setattr("urllib.request.urlopen", recorded)
    result = CliRunner().invoke(memory, args, env={"TMUX_PANE": "%7", "TLDRACK_STATUS_PORT": "7791"})
    assert result.exit_code != 0 and "bridge not reachable" in result.stderr
    (request,) = recorded.requests
    assert request.get_header("X-vc-pane") == "%7"
    assert request.full_url.startswith("http://127.0.0.1:7791/memory")
    if request.data is None:
        assert "scope=rack" in request.full_url and "author" not in request.full_url
        return
    body = json.loads(request.data)
    assert body["scope"] == "rack"
    assert not {"author", "session", "scope_id", "lineage"} & set(body)


def test_a_scope_is_passed_as_named(rack):
    assert run(rack, "rs-dev-a", "set", "mine", '"own"', "--if-rev", "0", "--scope", "session").exit_code == 0
    assert run(rack, "rs-dev-a", "get", "mine").exit_code == 1  # the rack scope has no such key
    got = run(rack, "rs-dev-a", "get", "mine", "--scope", "session")
    assert got.exit_code == 0 and got.stdout.splitlines()[1] == "own"


# ── observe ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_two_panes_record_two_findings_under_keys_of_their_own_and_both_read_back(rack):
    first = run(rack, "rs-dev-a", "observe", "tests need npm ci in a fresh worktree")
    second = run(rack, "rs-dev-b", "observe", "the dev bridge listens on 7791")
    assert first.exit_code == 0 and second.exit_code == 0
    key_a, key_b = first.stdout.strip(), second.stdout.strip()
    assert key_a != key_b and key_a.startswith(OBSERVATIONS_PREFIX) and key_b.startswith(OBSERVATIONS_PREFIX)
    assert "rev 1" in first.stderr and f"tldrack memory get {key_a}" in first.stderr

    got = run(rack, "rs-dev-b", "get", key_a)
    assert got.exit_code == 0
    head, value = got.stdout.splitlines()
    assert head.startswith(f"{key_a}  rev 1  by rs-dev-a") and value == "tests need npm ci in a fresh worktree"

    listed = run(rack, None, "list", "--prefix", OBSERVATIONS_PREFIX)  # the operator's pane-free read
    lines = listed.stdout.splitlines()
    assert listed.exit_code == 0 and lines[0].startswith(f"{key_b}  rev 2  by rs-dev-b") and lines[1].startswith(key_a)


def test_an_observation_is_a_string_from_text_or_stdin(rack):
    key = run(rack, "rs-dev-a", "observe", "-", stdin="line one\nline two\n").stdout.strip()
    raw = json.loads(run(rack, "rs-dev-a", "get", key, "--json").stdout)
    assert raw["value"] == "line one\nline two\n" and raw["scope"] == "rack"
    assert run(rack, "rs-dev-a", "observe", "   ").exit_code == 2


def test_a_colliding_fresh_key_takes_another_and_overwrites_nothing(rack, monkeypatch):
    run(rack, "rs-dev-b", "set", "observations/taken", '"first"', "--if-rev", "0")
    keys = iter(["observations/taken", "observations/fresh"])
    monkeypatch.setattr(memory_cli, "observation_key", lambda: next(keys))
    result = run(rack, "rs-dev-a", "observe", "second")
    assert result.exit_code == 0 and result.stdout.strip() == "observations/fresh"
    assert json.loads(run(rack, None, "get", "observations/taken", "--json").stdout)["value"] == "first"


# ── conflicting edits ───────────────────────────────────────────────────────────────────────────────────────


def test_a_stale_set_prints_the_current_rev_and_the_envelope_and_is_never_retried(rack, monkeypatch):
    run(rack, "rs-dev-a", "set", "plan/owner", '{"who": "nobody"}', "--if-rev", "0")
    # Both panes read rev 1; A revises first.
    assert run(rack, "rs-dev-a", "set", "plan/owner", '{"who": "a"}', "--if-rev", "1").stdout.strip() == "plan/owner  rev 2"

    calls = Calls(monkeypatch)
    stale = run(rack, "rs-dev-b", "set", "plan/owner", '{"who": "b"}', "--if-rev", "1")
    assert stale.exit_code == EXIT_STALE and stale.stdout == ""
    assert "plan/owner is at rev 2, not 1" in stale.stderr
    assert "current: rev 2 by rs-dev-a" in stale.stderr
    assert "tldrack memory get plan/owner" in stale.stderr
    sent = envelope(stale.stderr)
    assert sent["code"] == "stale_rev" and sent["ok"] is False and sent["current"]["rev"] == 2
    assert sent["current"]["value"] == {"who": "a"}
    assert len(calls.posts()) == 1  # one write, refused: no second try

    # B rereads, then decides on the rev it now holds.
    reread = run(rack, "rs-dev-b", "get", "plan/owner")
    assert reread.stdout.splitlines()[0].startswith("plan/owner  rev 2  by rs-dev-a")
    assert run(rack, "rs-dev-b", "set", "plan/owner", '{"who": "b"}', "--if-rev", "2").exit_code == 0


def test_a_stale_rm_and_a_write_on_a_removed_key_name_what_stands(rack):
    run(rack, "rs-dev-a", "set", "k", "1", "--if-rev", "0")
    run(rack, "rs-dev-a", "set", "k", "2", "--if-rev", "1")
    stale = run(rack, "rs-dev-b", "rm", "k", "--if-rev", "1")
    assert stale.exit_code == EXIT_STALE and envelope(stale.stderr)["current"]["rev"] == 2
    assert run(rack, "rs-dev-a", "rm", "k", "--if-rev", "2").stdout.strip() == "removed k (was rev 2)"
    gone = run(rack, "rs-dev-b", "set", "k", "3", "--if-rev", "2", "--scope", "rack")
    assert gone.exit_code == EXIT_STALE and "current: no record" in gone.stderr and envelope(gone.stderr)["current"] is None


def test_every_write_needs_the_rev_it_read(rack):
    result = run(rack, "rs-dev-a", "set", "k", "1")
    assert result.exit_code == 2 and "--if-rev" in result.stderr


# ── values, reads and refusals ──────────────────────────────────────────────────────────────────────────────


def test_a_value_is_json_unless_it_says_text(rack):
    assert run(rack, "rs-dev-a", "set", "k", "not json", "--if-rev", "0").exit_code == 2
    assert run(rack, "rs-dev-a", "set", "k", "not json", "--if-rev", "0", "--text").exit_code == 0
    assert run(rack, "rs-dev-a", "set", "n", "-", "--if-rev", "0", stdin='{"a": [1, 2]}').exit_code == 0
    assert json.loads(run(rack, "rs-dev-a", "get", "n", "--json").stdout)["value"] == {"a": [1, 2]}
    assert run(rack, "rs-dev-a", "get", "k").stdout.splitlines()[1] == "not json"


def test_an_absent_key_exits_one_and_says_how_to_create_it(rack):
    result = run(rack, "rs-dev-a", "get", "nothing/here")
    assert result.exit_code == 1 and "--if-rev 0" in result.stderr
    raw = run(rack, "rs-dev-a", "get", "nothing/here", "--json")
    assert raw.exit_code == 1 and raw.stdout.strip() == "null"


def test_list_pages_with_the_cursor_it_prints(rack):
    for n in range(3):
        run(rack, "rs-dev-a", "set", f"k{n}", str(n), "--if-rev", "0")
    first = run(rack, "rs-dev-a", "list", "--limit", "2")
    assert [line.split()[0] for line in first.stdout.splitlines()[:2]] == ["k2", "k1"]
    assert first.stdout.splitlines()[-1] == "more: --before 2"
    rest = run(rack, "rs-dev-a", "list", "--limit", "2", "--before", "2")
    assert rest.stdout.splitlines()[0].startswith("k0") and "more:" not in rest.stdout
    assert run(rack, "rs-dev-a", "list", "--scope", "session").stdout.strip() == "no keys in the session scope"


def test_a_refusal_prints_the_bridges_sentence_and_envelope_and_exits_one(rack):
    no_run = run(rack, "rs-dev-d", "observe", "x", "--scope", "run")  # rs-dev-d is in no LEAD run
    assert no_run.exit_code == 1 and "is in no LEAD run" in no_run.stderr and envelope(no_run.stderr)["code"] == "no_scope"
    no_pane = run(rack, None, "observe", "x")
    assert no_pane.exit_code == 1 and envelope(no_pane.stderr)["code"] == "no_writer"


def test_a_switched_off_store_prints_how_to_switch_it_on_and_stores_nothing(off_rack):
    result = run(off_rack, "rs-dev-a", "observe", "x")
    assert result.exit_code == 1 and result.stdout == ""
    assert result.stderr.splitlines()[0].startswith("shared memory is off: switch on Shared memory")
    assert envelope(result.stderr)["feature"] == "shared_memory"
    assert off_rack.stored() == 0


# ── finding ─────────────────────────────────────────────────────────────────────────────────────────────────

REPORT = {
    "description": "Renaming a board drops its label",
    "impact": "The board's row is empty",
    "evidence": [{"text": "Empty after a reload"}],
    "next_check": "Rename one",
}


def submit(rack, *args: str, report: object = REPORT, session: str | None = "rs-dev-a", raw: str | None = None):
    return run(rack, session, "finding", *args, stdin=raw if raw is not None else json.dumps(report))


def found(rack) -> int:
    with rack.store.db.read() as conn:
        return conn.execute("SELECT COUNT(*) FROM finding_entries").fetchone()[0]


def retry_id(result) -> str:
    """The first line of stderr: said before anything is sent."""
    said = re.fullmatch(r"retry id: (\S+)", result.stderr.splitlines()[0])
    assert said is not None and FINDING_SUBMISSION_ID_RE.fullmatch(said[1])
    return said[1]


def assert_unsaved(result, said: str = "unsaved") -> str:
    """A failed run: nothing on stdout, exit 1, and one line that says so. Returns all of stderr."""
    assert result.exit_code == 1 and result.stdout == ""
    assert any(line.startswith(f"{said}: ") for line in result.stderr.splitlines()), result.stderr
    assert envelope(result.stderr)["ok"] is False
    return result.stderr


class Wire:
    """`urlopen` with an answer that goes missing, or that somebody else wrote, after the bridge did its work."""

    def __init__(self, monkeypatch) -> None:
        self.sent: list[dict] = []
        self.lose = False
        real = urllib.request.urlopen

        def urlopen(request, timeout=None):
            self.sent.append(json.loads(request.data))
            answer = real(request, timeout=timeout)
            if self.lose:
                answer.close()
                raise ConnectionResetError("the bridge went away")
            return answer

        monkeypatch.setattr("urllib.request.urlopen", urlopen)


def test_a_finding_is_one_report_on_stdin_and_its_id_is_all_of_stdout(rack):
    result = submit(rack)
    assert result.exit_code == 0 and FINDING_ID_RE.fullmatch(result.stdout.strip())
    assert result.stderr.splitlines() == [f"retry id: {retry_id(result)}", "saved"]
    kept = rack.handler.findings.store.detail(FindingDetailRead(result.stdout.strip())).finding.wire()
    assert {name: kept[name] for name in REPORT} == REPORT and kept["author"]["name"] == "rs-dev-a"
    assert rack.stored() == 0, "a finding is no memory value"


def test_a_lost_answer_is_not_confirmed_and_the_same_report_is_recovered_once(rack, monkeypatch):
    wire = Wire(monkeypatch)
    wire.lose = True
    lost = submit(rack)
    told = assert_unsaved(lost, "not confirmed")
    assert len(wire.sent) == 1 and found(rack) == 1, "it landed, and the command did not send it again by itself"
    assert f"tldrack memory finding --retry-id {retry_id(lost)}" in told and HANDOFF in told

    wire.lose = False
    again = submit(rack, "--retry-id", retry_id(lost))
    assert again.exit_code == 0 and "saved already" in again.stderr and found(rack) == 1
    # The id is the report's own: a run that lost the printed one, spaced and ordered another way, still finds it.
    reordered = submit(rack, raw=json.dumps(dict(reversed(REPORT.items())), indent=3))
    assert reordered.stdout == again.stdout and retry_id(reordered) == retry_id(lost) and found(rack) == 1


def test_a_reworded_retry_names_the_finding_the_first_try_saved(rack):
    first = submit(rack)
    second = submit(rack, "--retry-id", retry_id(first), report={**REPORT, "impact": "An empty row"})
    told = assert_unsaved(second)
    assert first.stdout.strip() in told and envelope(second.stderr)["code"] == "submission_conflict"
    assert "RETRY" not in told and "SAVED_ID" not in told and found(rack) == 1


def test_another_report_is_another_finding_and_a_repeat_answers_with_the_one_it_names(rack):
    first, other = submit(rack), submit(rack, report={**REPORT, "description": "Another"})
    assert first.stdout != other.stdout and retry_id(first) != retry_id(other)
    seen = submit(rack, report={**REPORT, "repeats": first.stdout.strip()}, session="rs-dev-b")
    assert seen.exit_code == 0 and seen.stdout == first.stdout
    unknown = submit(rack, report={**REPORT, "repeats": "f-000000000000"})
    assert '"repeats" names no finding' in assert_unsaved(unknown) and found(rack) == 3


def test_switched_off_mid_turn_is_unsaved_and_the_same_retry_id_works_once_it_is_on(rack):
    rack.switches.save({"set": {SHARED_MEMORY: False}})
    off = submit(rack)
    told = assert_unsaved(off)
    assert "only the operator switches it on" in told and HANDOFF in told and envelope(off.stderr)["code"] == "off"
    assert found(rack) == 0
    rack.switches.save({"set": {SHARED_MEMORY: True}})
    assert submit(rack, "--retry-id", retry_id(off)).exit_code == 0 and found(rack) == 1


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "not json",
        "[]",
        "null",
        "[" * 20_000,
        json.dumps({**REPORT, "evidence": []}),
        json.dumps({**REPORT, "impact": "  "}),
        json.dumps({**REPORT, "state": "resolved"}),
        json.dumps({**REPORT, "repeats": None}),
        json.dumps({**REPORT, "submission_id": "sub-label-01"}),
        json.dumps({**REPORT, "evidence": [{"text": "x", "link": "http://example.test/"}]}),
        json.dumps({**REPORT, "evidence": [{"text": "x" * FINDING_EVIDENCE_MAX_BYTES}] * 5}),
        '"' + "x" * 40_000 + '"',
        json.dumps({name: said for name, said in REPORT.items() if name != "next_check"}),
        json.dumps({**REPORT, "impact": "\ud800"}),
    ],
)
def test_an_invalid_report_is_unsaved_and_never_sent(rack, monkeypatch, raw):
    calls = Calls(monkeypatch)
    result = submit(rack, raw=raw)
    assert_unsaved(result)
    assert "retry id: " not in result.stderr and calls.made == [] and found(rack) == 0


def test_a_retry_id_nobody_printed_is_held_to_the_wire_s_form(rack):
    assert "submission_id is 8 to 80" in assert_unsaved(submit(rack, "--retry-id", "x y"))


def test_the_example_a_refusal_shows_is_a_report_that_saves(rack):
    assert submit(rack, raw=FINDING_EXAMPLE).exit_code == 0


def test_a_report_at_the_cap_is_taken_in_any_script(rack):
    """A `\\u` escape is three times a Cyrillic letter: sent that way, a report within its cap would pass the route's."""
    letters = (FINDING_SUBMISSION_MAX_BYTES - 600) // 8
    raw = json.dumps({**REPORT, "evidence": [{"text": "ж" * letters}] * 4}, ensure_ascii=False)
    assert submit(rack, raw=raw).exit_code == 0


def test_every_refusal_says_unsaved_and_what_is_safe_next(rack, monkeypatch):
    for code in FINDING_REFUSALS:

        def refuse(_author, _body, code=code):
            raise FindingRefused(code, "the bridge said no", {"id": "f-0123456789ab"})

        monkeypatch.setattr(rack.handler.findings, "submit", refuse)
        result = submit(rack)
        told = assert_unsaved(result)
        assert "unsaved: the bridge said no" in told and envelope(result.stderr)["code"] == code
        assert HANDOFF in told or code in ("invalid", "unknown_finding", "submission_conflict"), code
    assert set(FINDING_NEXT) <= set(FINDING_REFUSALS)


def test_no_pane_is_unsaved(rack):
    assert "own pane" in assert_unsaved(submit(rack, session=None))


def test_a_bridge_with_no_findings_route_is_unsaved(rack, monkeypatch):
    monkeypatch.delitem(rack.handler.POST_ROUTES, "/findings")
    told = assert_unsaved(submit(rack))
    assert "older than findings" in told and HANDOFF in told


def test_an_offline_bridge_and_an_answer_that_is_no_receipt_are_not_confirmed(rack, monkeypatch):
    for answer in ({"ok": True}, {"ok": True, "id": "elsewhere"}, [], {"ok": False, "id": "f-0123456789ab"}):
        monkeypatch.setattr(memory_cli, "call", lambda *_args, answer=answer, **_kwargs: answer)
        assert "not a receipt" in assert_unsaved(submit(rack), "not confirmed")
    monkeypatch.undo()
    recorded = Recorded()
    monkeypatch.setattr("urllib.request.urlopen", recorded)
    told = assert_unsaved(submit(rack), "not confirmed")
    assert "bridge not reachable" in told and "--retry-id" in told and len(recorded.requests) == 1


def test_with_no_bridge_listening_it_is_unsaved_and_the_retry_id_still_holds(rack, monkeypatch):
    def refuse(_request, timeout=None):
        raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))

    with monkeypatch.context() as patch:
        patch.setattr("urllib.request.urlopen", refuse)
        down = submit(rack)
    told = assert_unsaved(down)
    assert "nothing was sent" in told and HANDOFF in told
    assert submit(rack, "--retry-id", retry_id(down)).exit_code == 0 and found(rack) == 1


def test_a_bridge_that_broke_while_answering_is_not_confirmed(rack, monkeypatch):
    def broke(*_args, **_kwargs):
        raise memory_cli.BridgeRefused("bridge answered 500", 500, {})

    monkeypatch.setattr(memory_cli, "call", broke)
    assert "--retry-id" in assert_unsaved(submit(rack), "not confirmed")
