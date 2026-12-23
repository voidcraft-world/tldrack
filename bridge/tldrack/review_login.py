"""The operator's login for reviews: one private file, `<config>/review-login.json`, written only by `tldrack review login`.

WHY A LOGIN OF ITS OWN. The sandbox a review runs in closes the Keychain (`review_sandbox.py`), so the client cannot use
the login the operator's sessions use. This one is what `claude setup-token` makes, on a subscription.

NOTHING ELSE IS EVER A REVIEW LOGIN. No variable is read for one: not `ANTHROPIC_API_KEY`, not `CLAUDE_CODE_OAUTH_TOKEN`,
nothing of `profiles.py` `SHED_ENV`. A machine with a paid key in its shell and no such file sends nothing.

THE FILE IS PRIVATE OR IT IS NOT USED. A regular file, owned by this user, of mode 0600. Anything else is refused with a
reason and left as it is: whoever changed it may have read it, and that is the operator's to know. Any program that runs
as the same user can read it. The operator accepted that.

THE TOKEN IS SHOWN NOWHERE. No refusal, no reading for `status` or `doctor` and no `repr` holds any of it.
"""

from __future__ import annotations

import json
import os
import re
import stat
from contextlib import suppress
from pathlib import Path

from tldrack import paths
from tldrack.atomic_store import replace_file
from tldrack.reviewer import ReviewLogin
from tldrack.sandboxed_call import SUBSCRIPTION_TOKEN_RE

LOGIN_FILE = "review-login.json"
VERSION = 1
#: `account` is a launch profile's id.
ACCOUNT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_FILE_MAX_BYTES = 4 * 1024


class LoginRefused(Exception):
    """The file or the token is not one to use. The message says why, and quotes nothing of either."""


def login_path() -> Path:
    return paths.config_file(LOGIN_FILE)


def check_token(token: str) -> None:
    """Raises LoginRefused for what is not a subscription's token."""
    if SUBSCRIPTION_TOKEN_RE.fullmatch(token) is not None:
        return
    if token.startswith("sk-ant-api"):
        raise LoginRefused("that is an API key, which is billed per token. A review runs only on a subscription's token")
    raise LoginRefused("that is not a token `claude setup-token` makes")


def read_login(path: Path | None = None) -> ReviewLogin | None:
    """The login, or None when there is no file. Raises LoginRefused for a file that is not private or not whole."""
    raw = _read_private(login_path() if path is None else path)
    if raw is None:
        return None
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        raise LoginRefused("it is not a login file") from None
    if not isinstance(body, dict) or body.keys() != {"version", "account", "token"} or body["version"] != VERSION:
        raise LoginRefused("it is not a login file")
    account, token = body["account"], body["token"]
    if not isinstance(account, str) or ACCOUNT_RE.fullmatch(account) is None or not isinstance(token, str):
        raise LoginRefused("it is not a login file")
    check_token(token)
    return ReviewLogin(account, token)


def login_state() -> str:
    """`none`, `ready`, or why the file is refused: what `doctor` shows."""
    try:
        return "none" if read_login() is None else "ready"
    except LoginRefused as refused:
        return str(refused)


def write_login(login: ReviewLogin, path: Path | None = None) -> None:
    """Keep `login`, in place of the one there. Raises LoginRefused, also when what is there is no private file, and OSError."""
    check_token(login.token)
    if ACCOUNT_RE.fullmatch(login.account) is None:
        raise LoginRefused("a login names the Claude profile it belongs to")
    path = login_path() if path is None else path
    _read_private(path)
    replace_file(path, json.dumps({"version": VERSION, "account": login.account, "token": login.token}) + "\n")


def remove_login(path: Path | None = None) -> bool:
    """Whether there was one. A file that would be refused goes too, and of a link only the link. Raises OSError."""
    try:
        (login_path() if path is None else path).unlink()
    except FileNotFoundError:
        return False
    return True


def _read_private(path: Path) -> bytes | None:
    """The file's bytes; None when there is none. What is checked is the open file, so it cannot be swapped in between."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError:
        raise LoginRefused("it is a link, or it cannot be opened") from None
    try:
        found = os.fstat(fd)
        if not stat.S_ISREG(found.st_mode):
            raise LoginRefused("it is not a regular file")
        if found.st_uid != os.geteuid():
            raise LoginRefused("another user owns it")
        if stat.S_IMODE(found.st_mode) != 0o600:
            raise LoginRefused(f"its mode is {stat.S_IMODE(found.st_mode):04o}, not 0600, so others may have read it")
        raw = os.read(fd, _FILE_MAX_BYTES + 1)
    except OSError:
        raise LoginRefused("it cannot be read") from None
    finally:
        with suppress(OSError):
            os.close(fd)
    if len(raw) > _FILE_MAX_BYTES:
        raise LoginRefused("it is not a login file")
    return raw
