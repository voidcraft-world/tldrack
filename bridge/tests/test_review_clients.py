"""A new Claude Code release: `tldrack review prove`, the file it keeps, and what is started because of it. The client is
the bench's double (`test_reviewer.py`), every credential is invented, and nothing here makes a real call."""

from __future__ import annotations

import json
import os
import re
from dataclasses import replace
from pathlib import Path

import pytest
from click.testing import CliRunner
from test_reviewer import TOKEN, Bench, NoSandbox, Unheld, _full_plan, ended, stream

from tldrack import doctor, review_cli, review_prove
from tldrack import main as main_module
from tldrack.main import main
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.review_clients import (
    CLIENTS_MAX,
    ClientsRefused,
    ProvenClient,
    clients_path,
    file_digest,
    read_clients,
    record_client,
)
from tldrack.review_login import login_path, write_login
from tldrack.review_prove import PROVE_CALL, Installed, installed_client, prove_client
from tldrack.sandboxed_call import PROVEN_CLIENTS, CallLogin, CallSetup

NEW = "9.9.9"
RIGHT = {"word": "kettle"}
CALLED = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {}}]}}


class Release(Bench):
    """A client that updated itself to NEW, and the operator who runs `tldrack review prove` on it."""

    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        self.changed: dict = {}
        self.calls = tmp_path / "calls"
        self.answers(stream(RIGHT))

    def answers(self, text: str, version: str = NEW, then: str = "") -> None:
        note = f"open({str(self.calls)!r}, 'a').write(json.dumps([sys.argv[1:], packet]) + chr(10))"
        self.does(f"{note}\n{then}\nout({text!r})", version=version)

    def call_setup(self) -> CallSetup:
        given = CallSetup(
            client=str(self.client),
            login=CallLogin("one", TOKEN),
            plans=self.plans,
            usage=lambda _account: self.usage,
            isolation=Unheld(),
            canary=lambda _isolation: True,
        )
        return replace(given, **self.changed)

    def made(self) -> list:
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []


@pytest.fixture
def release(tmp_path: Path, monkeypatch) -> Release:
    made = Release(tmp_path)
    monkeypatch.setattr(review_cli, "_call_setup", made.call_setup)
    return made


def prove(*args: str, stdin: str = "") -> tuple[int, str]:
    result = CliRunner().invoke(main, ["review", "prove", *args], input=stdin)
    said = result.output + (result.stderr if result.stderr_bytes else "")
    assert "invented" not in said.replace("invented text", ""), "no command prints any of a token"
    return result.exit_code, said


def record_of(release: Release, version: str = NEW) -> ProvenClient:
    return ProvenClient(version, file_digest(str(release.client)), 1_700_000_000)


# ── The command ───────────────────────────────────────────────────────────────────────────────────────────────


def test_one_command_makes_reviews_available_again(release: Release) -> None:
    assert ended(release.run()) == ("incomplete", "client_version", False)
    code, said = prove("--yes")
    assert code == 0 and f"Claude Code {NEW} is proven" in said and "0.40 USD" in said
    assert [(one.version, one.sha256) for one in read_clients()] == [(NEW, file_digest(str(release.client)))]
    assert clients_path().stat().st_mode & 0o777 == 0o600
    assert release.run().reason == "invalid_answer", "the review is sent now; this double only knows the proof's answer"


def test_the_call_is_small_and_carries_nothing_of_the_operators(release: Release) -> None:
    assert prove("--yes")[0] == 0
    ((argv, packet),) = release.made()
    given = dict(zip(argv, argv[1:]))
    assert packet == {"note": "The green kettle is on the shelf."}
    assert (given["--max-budget-usd"], given["--model"], given["--tools"]) == ("0.4", "haiku", "")
    assert given["--system-prompt"] == PROVE_CALL.instruction


def test_a_proven_release_is_not_called_again(release: Release) -> None:
    assert prove("--yes")[0] == 0
    code, said = prove("--yes")
    assert code == 0 and "proven already" in said and len(release.made()) == 1
    release.answers(stream(RIGHT), version=PROVEN_CLIENTS[0])
    assert "proven already" in prove("--yes")[1] and len(release.made()) == 1


@pytest.mark.parametrize(
    ("changed", "named"),
    [
        ({"canary": lambda _isolation: False}, "the canary"),
        ({"isolation": NoSandbox()}, "the sandbox"),
        ({"client": None}, "the release"),
        ({"client": "/nonexistent/claude"}, "the release"),
        ({"login": None}, "the login"),
        ({"login_refused": True}, "the login"),
        ({"login": CallLogin("one", "sk-" + "ant-api03-" + "invented" * 4)}, "the payer"),
        ({"plans": _full_plan()}, "the plan"),
        ({"usage": lambda _account: None}, "the plan"),
    ],
)
def test_what_fails_before_the_call_sends_and_records_nothing(release: Release, changed: dict, named: str) -> None:
    release.changed = changed
    code, said = prove("--yes")
    assert code == 1 and f"is {named}" in said and "othing was sent" in said
    assert not release.made() and not clients_path().exists()


@pytest.mark.parametrize(
    ("printed", "named"),
    [
        (stream({"word": "teapot"}), "the answer"),
        (stream({"word": "kettle", "more": 1}), "the answer"),
        (stream(None), "the answer"),
        (stream(RIGHT, extra=[CALLED]), "the answer"),
        (stream(RIGHT, init={"tools": ["StructuredOutput", "Bash"]}), "the tools"),
        (stream(RIGHT, init={"mcp_servers": [{"name": "rack"}]}), "the tools"),
        (stream(RIGHT, init={"apiKeySource": "ANTHROPIC_API_KEY"}), "the payer"),
        (stream(RIGHT, init={"apiKeySource": "ANTHROPIC_API_KEY", "tools": ["Bash"]}), "the payer"),
        (stream(RIGHT).replace('"isUsingOverage": false', '"isUsingOverage": true'), "the plan"),
        (stream(RIGHT, result={"is_error": True}), "the client"),
        ("not a stream", "the client"),
    ],
)
def test_a_call_that_fails_a_check_records_nothing_and_names_it(release: Release, printed: str, named: str) -> None:
    release.answers(printed)
    code, said = prove("--yes")
    assert code == 1 and f"What failed is {named}" in said and "One call was made" in said
    assert len(release.made()) == 1 and not clients_path().exists()


def test_a_client_that_changes_during_its_proof_is_not_recorded(release: Release) -> None:
    release.answers(stream(RIGHT), then="open(sys.argv[0], 'a').write('# another program' + chr(10))")
    code, said = prove("--yes")
    assert code == 1 and "What failed is the release" in said and not clients_path().exists()


def test_a_client_that_names_another_release_the_second_time_is_not_called(release: Release) -> None:
    said_so_far = iter([NEW, "9.9.10"])
    release.changed = {"ask_version": lambda _isolation, _client: next(said_so_far)}
    code, said = prove("--yes")
    assert code == 1 and "What failed is the release" in said
    assert not release.made() and not clients_path().exists()


def test_without_a_terminal_it_refuses_unless_told_yes(release: Release) -> None:
    for stdin in ("", "y\n"):
        code, said = prove(stdin=stdin)
        assert code == 1 and "--yes" in said and not release.made() and not clients_path().exists()


def test_at_a_terminal_it_asks_after_it_said_what_it_does(release: Release, monkeypatch) -> None:
    monkeypatch.setattr(review_cli, "_at_terminal", lambda: True)
    for no in ("n\n", "\n"):
        code, said = prove(stdin=no)
        assert code == 1 and said.index(NEW) < said.index("0.40 USD") < said.index("Make the call?")
        assert not release.made() and not clients_path().exists()
    assert prove(stdin="y\n")[0] == 0 and len(release.made()) == 1 and len(read_clients()) == 1


def test_a_refused_file_is_found_before_the_call_and_left_as_it_is(release: Release) -> None:
    record_client(record_of(release, "9.9.8"))
    clients_path().chmod(0o644)
    code, said = prove("--yes")
    assert code == 1 and "0644" in said and not release.made() and clients_path().stat().st_mode & 0o777 == 0o644


def test_a_record_that_cannot_be_written_is_said(release: Release, monkeypatch) -> None:
    def full(_proven: object) -> None:
        raise OSError("no space")

    monkeypatch.setattr(review_prove, "record_client", full)
    code, said = prove("--yes")
    assert code == 1 and "could not be written" in said and not clients_path().exists()


def test_a_file_that_stops_being_private_during_the_proof_is_not_added_to(release: Release) -> None:
    record_client(record_of(release, "9.9.8"))
    before = clients_path().read_bytes()
    release.answers(stream(RIGHT), then=f"os.chmod({str(clients_path())!r}, 0o644)")
    code, said = prove("--yes")
    assert code == 1 and "every check held" in said and "0644" in said and clients_path().read_bytes() == before


@pytest.mark.parametrize("gone", [None, "/nonexistent/claude"])
def test_a_client_that_went_away_after_the_question_is_not_proven(release: Release, gone: str | None) -> None:
    proof = prove_client(replace(release.call_setup(), client=gone), NEW)
    assert proof.failed is not None and proof.failed.startswith("the release") and not proof.sent


# ── What a record is worth ────────────────────────────────────────────────────────────────────────────────────


def test_another_file_with_the_same_release_is_refused_until_it_is_proven(release: Release) -> None:
    assert prove("--yes")[0] == 0
    first = read_clients()[0].sha256
    release.answers(stream(RIGHT), then="'another program'")
    assert ended(release.run()) == ("incomplete", "client_version", False)
    assert prove("--yes")[0] == 0 and len(read_clients()) == 1 and read_clients()[0].sha256 != first
    assert release.run().reason != "client_version"


def test_a_release_in_neither_list_is_not_started(release: Release) -> None:
    record_client(record_of(release, "9.9.8"))
    assert ended(release.run()) == ("incomplete", "client_version", False)


def _link(path: Path) -> None:
    path.rename(path.with_name("elsewhere"))
    path.symlink_to(path.with_name("elsewhere"))


@pytest.mark.parametrize(
    ("spoil", "why"),
    [
        (lambda path: path.chmod(0o644), "0644"),
        (lambda path: path.chmod(0o660), "0660"),
        (_link, "link"),
        (lambda path: path.write_text("[]"), "not a file of proven releases"),
        (lambda path: path.write_text("not JSON"), "not a file of proven releases"),
        (lambda path: path.write_text(path.read_text() + " " * 9000), "too large"),
    ],
)
def test_a_file_that_is_not_private_and_whole_proves_nothing(release: Release, spoil, why: str) -> None:
    record_client(record_of(release))
    assert release.run().reason != "client_version"
    spoil(clients_path())
    assert ended(release.run()) == ("incomplete", "client_version", False)
    for use in (read_clients, lambda: record_client(record_of(release))):
        with pytest.raises(ClientsRefused, match=why):
            use()


def test_a_file_that_is_not_the_users_own_is_refused(release: Release, monkeypatch) -> None:
    record_client(record_of(release))
    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
    with pytest.raises(ClientsRefused, match="another user"):
        read_clients()


ENTRY = {"version": NEW, "sha256": "a" * 64, "at": 1}


@pytest.mark.parametrize(
    "body",
    [
        [ENTRY],
        {"clients": [ENTRY]},
        {"version": 2, "clients": [ENTRY]},
        {"version": 1, "clients": ENTRY},
        {"version": 1, "clients": [ENTRY], "more": 1},
        {"version": 1, "clients": [ENTRY, ENTRY]},
        {"version": 1, "clients": [NEW]},
        {"version": 1, "clients": [{"version": NEW, "sha256": "a" * 64}]},
        {"version": 1, "clients": [{**ENTRY, "more": 1}]},
        {"version": 1, "clients": [{**ENTRY, "version": "latest"}]},
        {"version": 1, "clients": [{**ENTRY, "version": None}]},
        {"version": 1, "clients": [{**ENTRY, "sha256": "A" * 64}]},
        {"version": 1, "clients": [{**ENTRY, "sha256": None}]},
        {"version": 1, "clients": [{**ENTRY, "at": True}]},
        {"version": 1, "clients": [{**ENTRY, "at": -1}]},
        {"version": 1, "clients": [{**ENTRY, "version": f"9.9.{n}"} for n in range(CLIENTS_MAX + 1)]},
    ],
)
def test_a_file_of_another_shape_is_refused_whole(body: object) -> None:
    clients_path().parent.mkdir(parents=True, exist_ok=True)
    clients_path().write_text(json.dumps(body), encoding="utf-8")
    clients_path().chmod(0o600)
    with pytest.raises(ClientsRefused, match="not a file of proven releases"):
        read_clients()


def test_the_newest_records_are_kept() -> None:
    assert read_clients() == ()
    for number in range(CLIENTS_MAX + 2):
        record_client(ProvenClient(f"9.9.{number}", "a" * 64, number))
    assert [one.at for one in read_clients()] == list(range(2, CLIENTS_MAX + 2))


def test_only_the_command_records_a_release() -> None:
    """One module calls the writer, one module calls that, and it is the CLI's: so no route and no timer can."""
    sources = {path.name: path.read_text(encoding="utf-8") for path in Path(review_cli.__file__).parent.rglob("*.py")}

    def naming(word: str) -> set[str]:
        return {name for name, text in sources.items() if re.search(rf"\b{word}\b", text)}

    assert naming("record_client") == {"review_clients.py", "review_prove.py"}
    assert naming("prove_client") == {"review_prove.py", "review_cli.py"}
    assert naming("clients_path") == {"review_clients.py", "review_cli.py", "doctor.py"}, "the last two only name it"
    assert naming(re.escape("review-clients.json")) == {"review_clients.py"}


# ── What status and doctor say ────────────────────────────────────────────────────────────────────────────────


def test_status_names_the_release_and_whether_it_is_proven(release: Release, monkeypatch, tmp_path: Path) -> None:
    found = [Profile("one", "One", "claude", str(tmp_path / "account-one"), True)]
    registry = ProfileRegistry(found, "one", home=tmp_path, source="file", which=lambda _name: str(release.client))
    monkeypatch.setattr(review_cli, "load_profiles", lambda log: registry)
    monkeypatch.setattr(review_prove, "Seatbelt", Unheld)

    def client_line() -> str:
        said = CliRunner().invoke(main, ["review", "status"]).output
        return next(line for line in said.splitlines() if line.startswith("Client: "))

    assert client_line().startswith(f"Client: Claude Code {NEW}, not proven") and "tldrack review prove" in client_line()
    record_client(record_of(release))
    assert client_line() == f"Client: Claude Code {NEW}, proven"
    clients_path().chmod(0o644)
    assert "not proven" in client_line() and "0644" in client_line()
    release.does("out('never')", version="")
    assert "did not say its release" in client_line()
    monkeypatch.setattr(review_prove, "Seatbelt", NoSandbox)
    assert "did not say its release" in client_line()


def test_a_client_that_is_not_there_is_not_named() -> None:
    assert installed_client(None) is None


@pytest.mark.parametrize("on", [True, False])
def test_doctor_names_the_release_and_whether_it_is_proven(on: bool) -> None:
    short = doctor.WARN if on else doctor.OFF
    proven = doctor.review_client_check(on, Installed(NEW, True))
    assert (proven.level, proven.detail) == (doctor.OK, f"Claude Code {NEW}, proven")
    not_proven = doctor.review_client_check(on, Installed(NEW, False))
    assert not_proven.level == short and f"{NEW}, not proven" in not_proven.detail
    refused = doctor.review_client_check(on, Installed(NEW, False, "its mode is 0644"))
    assert refused.level == short and "0644" in refused.detail
    assert doctor.review_client_check(on, Installed("", False)).level == short


def test_the_operators_own_setup_is_the_login_and_the_client_that_are_there(monkeypatch, tmp_path: Path) -> None:
    client = tmp_path / "claude"
    found = [Profile("one", "One", "claude", str(tmp_path / "account-one"), True)]
    registry = ProfileRegistry(found, "one", home=tmp_path, source="file", which=lambda _name: str(client))
    monkeypatch.setattr(review_cli, "load_profiles", lambda log: registry)
    assert (review_cli._call_setup().login, review_cli._call_setup().login_refused) == (None, False)
    write_login(CallLogin("one", TOKEN))
    setup = review_cli._call_setup()
    assert (setup.client, setup.login, setup.login_refused) == (str(client), CallLogin("one", TOKEN), False)
    assert setup.usage("one") is None, "no bridge wrote a reading here, so nothing would be sent"
    login_path().chmod(0o644)
    assert (review_cli._call_setup().login, review_cli._call_setup().login_refused) == (None, True)


def test_doctor_asks_the_client_only_where_something_may_use_it(monkeypatch) -> None:
    asked = []
    monkeypatch.setattr(main_module, "installed_client", lambda client: asked.append(client) or Installed(NEW, False))
    monkeypatch.setattr(main_module, "claude_client", lambda _profiles: "/invented/claude")
    monkeypatch.setattr(main_module, "port_holder", lambda _port: None)
    assert main_module.doctor_facts(1, 2, None).review_client is None and not asked
    write_login(CallLogin("one", TOKEN))
    facts = main_module.doctor_facts(1, 2, None)
    assert asked == ["/invented/claude"]
    assert f"Claude Code {NEW}, not proven" in [check.detail for check in doctor.optional_checks(facts)]
