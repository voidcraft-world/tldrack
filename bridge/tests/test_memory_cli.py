"""`tldrack memory`: what an agent's pane sends, what it prints, and that a stale write is never retried.

Most tests run the CLI against a real `/memory` route (`test_memory_routes.build_rack`: no tmux, a pane map, fixed
lineages), so the pane header is what decides who writes. The ones that pin the request itself record it instead.
"""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from tldrack import main as main_module
from tldrack import memory_cli
from tldrack.memory_cli import EXIT_STALE, OBSERVATIONS_PREFIX, memory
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


def test_memory_is_a_tldrack_subcommand_with_its_five_verbs():
    assert main_module.main.commands["memory"] is memory
    assert set(memory.commands) == {"get", "list", "set", "rm", "observe"}
    result = CliRunner().invoke(main_module.main, ["memory", "--help"], catch_exceptions=False)
    assert result.exit_code == 0
    for verb in ("get", "list", "set", "rm", "observe"):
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
