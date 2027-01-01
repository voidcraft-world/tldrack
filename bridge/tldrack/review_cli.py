"""`tldrack review`: the operator's login for reviews (`review_login.py`), added, shown and removed, and the proof of a new
Claude Code release (`review_prove.py`).

The token is read from a hidden prompt or from stdin, never from an argument or a variable: a command line is in the
shell's history and in the process list. Nothing here prints any of it, and nothing here starts a review or switches
a feature on: those are the Settings page's switches, and REVIEW on the rack. Only `prove` makes a call, after it asked.
"""

from __future__ import annotations

import sys

import click

from tldrack.claude_cli import PlanLedger
from tldrack.features import ADVERSARIAL_REVIEW, AUTO_REVIEWS, FeatureSwitches
from tldrack.profiles import ProfileRegistry, claude_client, claude_five_hour_limit, load_profiles
from tldrack.review_clients import ClientsRefused, clients_path
from tldrack.review_login import LoginRefused, check_token, login_path, read_login, remove_login, write_login
from tldrack.review_prove import PROVE_LIMITS, Installed, installed_client, prove_client, why_not
from tldrack.reviewer import ReviewLogin
from tldrack.sandboxed_call import CallSetup, missing_part
from tldrack.usage import UsageLimitsStore, resolve_usage_path

#: Past any token, so a file piped in by mistake is not read whole.
_STDIN_MAX = 4 * 1024
COST = (
    "Each review is one call to Anthropic on this login. It counts against its plan, at most 2.00 USD at list price.\n"
    "Nothing is sent until Adversarial review is on in Settings and you press REVIEW, or switch on Automatic reviews too.\n"
    "A review past the plan's limit would be billed if extra usage is on in your Claude account: the rack refuses near\n"
    "the limit, and switching extra usage off there is the sure way."
)


@click.group(name="review")
def review() -> None:
    """The login adversarial reviews run on, and the Claude Code release they start."""


@review.command(name="login", context_settings={"ignore_unknown_options": True})
@click.option("--profile", "profile_id", default=None, help="The Claude launch profile the token belongs to.")
@click.argument("extra", nargs=-1, type=click.UNPROCESSED)
def login(profile_id: str | None, extra: tuple[str, ...]) -> None:
    """Keep the token `claude setup-token` printed. Run that first, in a terminal.

    Asks for the token without showing it, or reads it from stdin. It is stored in a file only this user can read."""
    if extra:
        # Not quoted back. It is in the shell's history by now.
        raise click.ClickException(
            "a token is never an argument: the shell's history and other programs can read it. If you typed one, revoke it "
            "and make another. Run `tldrack review login` alone and paste the token when asked"
        )
    if sys.stdin.isatty():
        click.echo("Run `claude setup-token` first, signed in to your Claude subscription. Then paste what it printed.")
    account = _account(load_profiles(log=lambda _message: None), profile_id)
    token = click.prompt("Token", hide_input=True) if sys.stdin.isatty() else sys.stdin.read(_STDIN_MAX)
    try:
        check_token(token.strip())
    except LoginRefused as refused:
        raise click.ClickException(f"nothing was stored: {refused}") from None
    try:
        write_login(ReviewLogin(account, token.strip()))
    except LoginRefused as refused:
        raise click.ClickException(
            f"{login_path()}: {refused}. It was left as it is. `tldrack review logout` removes it"
        ) from None
    except OSError as err:
        raise click.ClickException(f"could not write {login_path()} ({type(err).__name__})") from None
    click.echo(f"Stored for the Claude profile {account}, in {login_path()}. Any program you run can read that file.")
    click.echo(COST)
    if not FeatureSwitches().on(ADVERSARIAL_REVIEW):
        click.echo("Adversarial review is off: switch it on in Settings → Features.")


@review.command(name="status")
def status() -> None:
    """Whether reviews are on, and whether there is a login. Shows nothing of the token."""
    switches = FeatureSwitches()
    for name, key in (("Adversarial review", ADVERSARIAL_REVIEW), ("Automatic reviews", AUTO_REVIEWS)):
        click.echo(f"{name}: {'on' if switches.on(key) else 'off (Settings → Features)'}")
    registry = load_profiles(log=lambda _message: None)
    click.echo(f"Client: {_client_line(installed_client(claude_client(registry)))}")
    try:
        found = read_login()
    except LoginRefused as refused:
        click.echo(f"Login: refused. {login_path()}: {refused}")
        click.echo("It was left as it is. `tldrack review logout` removes it.")
        raise SystemExit(1) from None
    if found is None:
        click.echo("Login: none. Run `claude setup-token`, then `tldrack review login`.")
        return
    gone = "" if registry.kind_of(found.account) == "claude" else " (no Claude profile has that id now)"
    click.echo(f"Login: the Claude profile {found.account}{gone}, in {login_path()}")
    click.echo(COST)


@review.command(name="prove")
@click.option("--yes", is_flag=True, help="Do not ask. Needed without a terminal.")
def prove(yes: bool) -> None:
    """Prove the installed Claude Code release, so reviews can use it. For the operator, never for an agent.

    Checks the sandbox, then makes one real call with invented text on the review login. The release is recorded only when
    every check held."""
    if not yes and not _at_terminal():
        raise click.ClickException("this makes a real call, so it asks first, and here is no terminal to ask in. --yes says yes")
    setup = _call_setup()
    missing = missing_part(setup)
    if missing is not None:
        raise click.ClickException(f"nothing was sent or recorded. What is missing is {why_not(missing)}")
    found = installed_client(setup.client, setup.isolation, setup.ask_version)
    if found is None or not found.version:
        raise click.ClickException(f"nothing was sent or recorded. What failed is {why_not('client_version')}")
    if found.proven:
        click.echo(f"Claude Code {found.version} is proven already. Nothing was sent.")
        return
    if found.refused is not None:
        raise click.ClickException(f"nothing was sent or recorded. {_refused_clients(found.refused)}")
    click.echo(f"Installed: Claude Code {found.version}, not proven.")
    click.echo(
        f"To prove it, the rack makes one real call with invented text, at most {PROVE_LIMITS.list_usd:.2f} USD at list price, "
        "on the review login. It counts against that login's plan."
    )
    if not yes:
        click.confirm("Make the call?", abort=True)
    try:
        proof = prove_client(setup, found.version)
    except ClientsRefused as refused:
        raise click.ClickException(f"every check held, but nothing was recorded. {_refused_clients(str(refused))}") from None
    except OSError as err:
        raise click.ClickException(
            f"every check held, but {clients_path()} could not be written ({type(err).__name__})"
        ) from None
    spent = "" if proof.list_usd is None else f", {proof.list_usd:.2f} USD at list price"
    sent = f"One call was made{spent}." if proof.sent else "Nothing was sent."
    if proof.failed is not None:
        raise click.ClickException(
            f"Claude Code {found.version} is not proven, and nothing was recorded. {sent} What failed is {proof.failed}"
        )
    click.echo(f"Claude Code {found.version} is proven, in {clients_path()}. {sent}")


@review.command(name="logout")
def logout() -> None:
    """Remove the login from this machine. No review can run after it."""
    try:
        there = remove_login()
    except OSError as err:
        raise click.ClickException(f"could not remove {login_path()} ({type(err).__name__})") from None
    if not there:
        click.echo("There was no login.")
        return
    click.echo(f"Removed {login_path()}. The token itself still works until it expires or you revoke it in your Claude account.")


def _at_terminal() -> bool:
    return sys.stdin.isatty()


def _call_setup() -> CallSetup:
    """What `prove` calls with: the operator's review login and client, and the plan's use as the bridge last wrote it."""
    login, refused = None, False
    try:
        login = read_login()
    except LoginRefused:
        refused = True
    profiles = load_profiles(log=lambda _message: None)
    return CallSetup(
        client=claude_client(profiles),
        login=login,
        login_refused=refused,
        plans=PlanLedger(),
        usage=UsageLimitsStore(resolve_usage_path()).highest,
        five_hour_limit=lambda account: claude_five_hour_limit(profiles, account),
    )


def _client_line(found: Installed | None) -> str:
    if found is None:
        return "Claude Code was not found"
    if not found.version:
        return "the installed Claude Code did not say its release inside the sandbox"
    if found.proven:
        return f"Claude Code {found.version}, proven"
    how = _refused_clients(found.refused) if found.refused is not None else "Prove it with `tldrack review prove`."
    return f"Claude Code {found.version}, not proven, so no review can run. {how}"


def _refused_clients(why: str) -> str:
    return f"{clients_path()} is refused: {why}. It was left as it is. Remove it, then run `tldrack review prove` again"


def _account(registry: ProfileRegistry, asked: str | None) -> str:
    """The Claude profile the token belongs to: the one named, the only one, or the operator's answer."""
    claude = [profile_id for profile_id in registry.ids() if registry.kind_of(profile_id) == "claude"]
    if not claude:
        raise click.ClickException("there is no Claude launch profile, so there is nothing to review with")
    if asked is not None:
        if asked not in claude:
            raise click.ClickException(f"--profile is one of {', '.join(claude)}")
        return asked
    if len(claude) == 1:
        return claude[0]
    if not sys.stdin.isatty():
        raise click.ClickException(f"say which Claude profile the token belongs to: --profile {' | '.join(claude)}")
    return click.prompt("Which Claude profile does it belong to?", type=click.Choice(claude))
