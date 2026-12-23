"""Reading a file whose word is only taken when nobody but this user can have written or read it.

A regular file, not a link, owned by this user, of mode 0600 and no larger than its caller says. Anything else is refused
with a reason that quotes nothing of it, and left as it is. Its callers: `review_login.py`, `review_clients.py`. Written with
`atomic_store.py` `replace_file`, which makes it 0600.
"""

from __future__ import annotations

import os
import stat
from contextlib import suppress
from pathlib import Path


class PrivateFileRefused(Exception):
    """The file is not one to use. The message says why."""


def read_private_file(path: Path, most: int) -> bytes | None:
    """The file's bytes; None when there is none. What is checked is the open file, so it cannot be swapped in between."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError:
        raise PrivateFileRefused("it is a link, or it cannot be opened") from None
    try:
        found = os.fstat(fd)
        if not stat.S_ISREG(found.st_mode):
            raise PrivateFileRefused("it is not a regular file")
        if found.st_uid != os.geteuid():
            raise PrivateFileRefused("another user owns it")
        if stat.S_IMODE(found.st_mode) != 0o600:
            raise PrivateFileRefused(f"its mode is {stat.S_IMODE(found.st_mode):04o}, not 0600, so others may have used it")
        raw = os.read(fd, most + 1)
    except OSError:
        raise PrivateFileRefused("it cannot be read") from None
    finally:
        with suppress(OSError):
            os.close(fd)
    if len(raw) > most:
        raise PrivateFileRefused("it is too large")
    return raw
