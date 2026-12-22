"""`tldrack review`: the operator's login for reviews (`review_login.py`), added, shown and removed.

The token is read from a hidden prompt or from stdin, never from an argument or a variable: a command line is in the
shell's history and in the process list. Nothing here prints any of it, and nothing here starts a review or switches
the feature on: that is the Settings page's switch, and REVIEW on the rack.
"""

from __future__ import annotations

import sys

import click

from tldrack.features import ADVERSARIAL_REVIEW, FeatureSwitches
from tldrack.profiles import ProfileRegistry, load_profiles
from tldrack.review_login import LoginRefused, check_token, login_path, read_login, remove_login, write_login
from tldrack.reviewer import ReviewLogin

#: Past any token, so a file piped in by mistake is not read whole.
_STDIN_MAX = 4 * 1024
COST = (
    "Each review is one call to Anthropic on this login. It counts against its plan, at most 2.00 USD at list price.\n"
    "Nothing is sent until Adversarial review is on in Settings and you press REVIEW.\n"
    "A review past the plan's limit would be billed if extra usage is on in your Claude account: the rack refuses near\n"
    "the limit, and switching extra usage off there is the sure way."
)


@click.group(name="review")
def review() -> None:
    """The login adversarial reviews run on."""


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
    click.echo(f"Adversarial review: {'on' if FeatureSwitches().on(ADVERSARIAL_REVIEW) else 'off (Settings → Features)'}")
    try:
        found = read_login()
    except LoginRefused as refused:
        click.echo(f"Login: refused. {login_path()}: {refused}")
        click.echo("It was left as it is. `tldrack review logout` removes it.")
        raise SystemExit(1) from None
    if found is None:
        click.echo("Login: none. Run `claude setup-token`, then `tldrack review login`.")
        return
    registry = load_profiles(log=lambda _message: None)
    gone = "" if registry.kind_of(found.account) == "claude" else " (no Claude profile has that id now)"
    click.echo(f"Login: the Claude profile {found.account}{gone}, in {login_path()}")
    click.echo(COST)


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
