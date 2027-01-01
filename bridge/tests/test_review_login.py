"""The login of reviews: its file, and `tldrack review`. Every token here is invented, and no client is started."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner
from test_reviewer import TOKEN

from tldrack import doctor, review_cli
from tldrack.atomic_store import replace_file
from tldrack.features import ADVERSARIAL_REVIEW, AUTO_REVIEWS, FeatureSwitches
from tldrack.main import main
from tldrack.profiles import SHED_ENV, Profile, ProfileRegistry
from tldrack.review_login import LoginRefused, login_path, login_state, read_login, remove_login, write_login
from tldrack.reviewer import ReviewLogin

API_KEY = "sk-" + "ant-api03-" + "invented" * 4
LOGIN = ReviewLogin("one", TOKEN)


@pytest.fixture(autouse=True)
def profiles(monkeypatch, tmp_path: Path) -> list[Profile]:
    """The launch profiles `tldrack review` finds: one Claude account and a shell, unless a test adds one."""
    found = [
        Profile("one", "One", "claude", str(tmp_path / "account-one"), True),
        Profile("shell", "Shell", "shell", None, False),
    ]
    monkeypatch.setattr(
        review_cli,
        "load_profiles",
        lambda log: ProfileRegistry(found, "one", home=tmp_path, source="file", which=lambda _name: None),
    )
    return found


def run(*args: str, stdin: str = "") -> tuple[int, str]:
    result = CliRunner().invoke(main, ["review", *args], input=stdin)
    said = result.output + (result.stderr if result.stderr_bytes else "")
    assert "invented" not in said, "no command prints any of a token"
    return result.exit_code, said


# ── The file ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_login_is_kept_whole_and_private() -> None:
    assert read_login() is None and login_state() == "none"
    write_login(LOGIN)
    assert read_login() == LOGIN and login_state() == "ready"
    assert login_path().stat().st_mode & 0o777 == 0o600
    write_login(ReviewLogin("two", TOKEN))
    assert read_login() == ReviewLogin("two", TOKEN)
    assert [path.name for path in login_path().parent.iterdir()] == [login_path().name], "no other file is left beside it"
    assert (remove_login(), remove_login(), read_login()) == (True, False, None)


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o660, 0o700, 0o400])
def test_a_file_of_another_mode_is_refused_and_left_as_it_is(mode: int) -> None:
    write_login(LOGIN)
    login_path().chmod(mode)
    before = login_path().read_bytes()
    for use in (read_login, lambda: write_login(ReviewLogin("two", TOKEN))):
        with pytest.raises(LoginRefused, match=f"{mode:04o}"):
            use()
    assert login_path().stat().st_mode & 0o777 == mode and login_path().read_bytes() == before


def test_a_file_that_is_not_the_users_own_is_refused(monkeypatch) -> None:
    write_login(LOGIN)
    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
    with pytest.raises(LoginRefused, match="another user"):
        read_login()


def test_what_is_no_regular_file_is_refused(tmp_path: Path) -> None:
    write_login(LOGIN)
    elsewhere = tmp_path / "elsewhere.json"
    login_path().rename(elsewhere)
    login_path().symlink_to(elsewhere)
    with pytest.raises(LoginRefused, match="link"):
        read_login()
    assert remove_login() and elsewhere.exists(), "of a link only the link goes"
    login_path().mkdir()
    with pytest.raises(LoginRefused, match="regular"):
        read_login()
    login_path().rmdir()
    os.mkfifo(login_path(), 0o600)  # nobody writes to it, and nobody waits for that
    with pytest.raises(LoginRefused, match="regular"):
        read_login()


@pytest.mark.parametrize(
    "text",
    [
        "",
        TOKEN,
        "[]",
        json.dumps({"account": "one", "token": TOKEN}),
        json.dumps({"version": 2, "account": "one", "token": TOKEN}),
        json.dumps({"version": 1, "account": "../one", "token": TOKEN}),
        json.dumps({"version": 1, "account": "one", "token": [TOKEN]}),
        json.dumps({"version": 1, "account": "one", "token": API_KEY}),
        json.dumps({"version": 1, "account": "one", "token": TOKEN, "more": 1}),
        json.dumps({"version": 1, "account": "one", "token": TOKEN}) + " " * 5000,
    ],
)
def test_a_file_that_is_not_whole_is_refused_without_a_word_of_it(text: str) -> None:
    replace_file(login_path(), text)
    with pytest.raises(LoginRefused) as refused:
        read_login()
    said = refused.value
    assert "invented" not in str(said) and (said.__context__ is None or said.__suppress_context__), "a parse error holds the text"


def test_a_write_that_fails_keeps_the_login_there(monkeypatch) -> None:
    write_login(LOGIN)

    def full(*_args: object) -> None:
        raise OSError("no space")

    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(OSError, match="no space"):
        write_login(ReviewLogin("two", TOKEN))
    assert read_login() == LOGIN and [path.name for path in login_path().parent.iterdir()] == [login_path().name]


# ── The command ───────────────────────────────────────────────────────────────────────────────────────────────


def test_a_login_is_added_shown_and_removed() -> None:
    assert run("status")[1].count("none") == 1
    code, said = run("login", stdin=f"{TOKEN}\n")
    assert code == 0 and read_login() == LOGIN
    assert "2.00 USD" in said and "is off" in said, "what one costs, and that the switch is still to be set"
    assert not FeatureSwitches().on(ADVERSARIAL_REVIEW), "a login switches nothing on"
    code, said = run("status")
    assert code == 0 and "profile one" in said
    assert run("logout")[0] == 0 and read_login() is None
    assert run("logout") == (0, "There was no login.\n")


@pytest.mark.parametrize("args", [(TOKEN,), ("--token", TOKEN), (f"--token={TOKEN}",), (API_KEY, "x")])
def test_a_token_on_the_command_line_is_refused_and_not_repeated(args: tuple[str, ...]) -> None:
    code, said = run("login", *args, stdin=TOKEN)
    assert code == 1 and "never an argument" in said and read_login() is None


@pytest.mark.parametrize(("given", "why"), [(API_KEY, "API key"), ("", "not a token"), (TOKEN + "\n" + TOKEN, "not a token")])
def test_what_is_no_subscriptions_token_is_not_stored(given: str, why: str) -> None:
    code, said = run("login", stdin=given)
    assert code == 1 and why in said and not login_path().exists()


def test_no_variable_is_a_login(monkeypatch) -> None:
    for name in (*SHED_ENV, "TLDRACK_REVIEW_TOKEN"):
        monkeypatch.setenv(name, TOKEN)
    assert read_login() is None and "Login: none" in run("status")[1]
    assert run("login")[0] == 1 and read_login() is None


def test_with_two_claude_profiles_the_operator_says_which(profiles: list[Profile], tmp_path: Path) -> None:
    profiles.append(Profile("two", "Two", "claude", str(tmp_path / "account-two"), True))
    code, said = run("login", stdin=TOKEN)
    assert code == 1 and "--profile one | two" in said and read_login() is None
    assert run("login", "--profile", "shell", stdin=TOKEN)[0] == 1
    assert run("login", "--profile", "two", stdin=TOKEN)[0] == 0 and read_login() == ReviewLogin("two", TOKEN)
    profiles.pop()
    assert "no Claude profile has that id now" in run("status")[1]


def test_a_refused_file_is_named_and_only_logout_takes_it_away() -> None:
    write_login(LOGIN)
    login_path().chmod(0o644)
    code, said = run("status")
    assert code == 1 and "0644" in said
    code, said = run("login", stdin=TOKEN)
    assert code == 1 and "left as it is" in said and login_path().stat().st_mode & 0o777 == 0o644
    assert run("logout")[0] == 0 and not login_path().exists()


def test_doctor_says_which_half_is_missing() -> None:
    off, on = (lambda login: doctor.review_check(False, login)), (lambda login: doctor.review_check(True, login))
    assert (off("none").level, off(None).level, on("ready").level) == (doctor.OFF, doctor.OFF, doctor.OK)
    assert "logout" in off("ready").detail and "logout" not in off("none").detail
    assert (on("none").level, on("its mode is 0644").level) == (doctor.WARN, doctor.WARN)
    assert "0644" in on("its mode is 0644").detail
    assert "pull request" in doctor.review_check(True, "ready", auto=True).detail and "pull request" not in on("ready").detail


def test_doctor_asks_no_login_for_lessons() -> None:
    lessons = doctor.lessons_check
    assert [lessons(False).level, lessons(True).level] == [doctor.OFF, doctor.OK]
    assert "REFLECT" in lessons(True).detail


def test_the_status_says_whether_new_pull_requests_get_one_too() -> None:
    assert "Automatic reviews: off" in run("status")[1]
    FeatureSwitches().save({"set": {AUTO_REVIEWS: True}})
    said = run("status")[1]
    assert "Automatic reviews: on" in said and "Adversarial review: off" in said
