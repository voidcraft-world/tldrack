"""Reveal a literal path from a waiting decision on the bridge Mac, only on an operator press."""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from tldrack.inbox import KEY_RE, MAX_DETAIL, Inbox, InboxError
from tldrack.lead.runs import LeadError

if TYPE_CHECKING:
    from tldrack.lead.service import LeadService


def _target(raw: str, checkout: str | None) -> Path:
    # Absolute references can name a worker's checkout or a report outside git. A relative
    # reference belongs only to this run's checkout, even if a symlink leads elsewhere.
    absolute = raw.startswith(("/", "~/"))
    if not absolute and not checkout:
        raise InboxError("No checkout for this decision", 409)
    try:
        repo = Path(checkout).resolve() if checkout else None
        if absolute:
            path = Path(raw).expanduser()
            roots = [Path.home(), Path("/tmp"), Path(tempfile.gettempdir())]
            if repo:
                roots.append(repo)
        else:
            assert repo is not None
            path, roots = repo / raw, [repo]
        target = path.resolve(strict=True)
        if any(target.is_relative_to(root.resolve()) for root in roots) and (target.is_file() or target.is_dir()):
            return target
    except (OSError, RuntimeError, ValueError) as err:
        raise InboxError("File or folder unavailable", 422) from err
    raise InboxError("Path outside the allowed folders", 422)


def reveal(inbox: Inbox, lead: LeadService | None, key: str, path: str) -> None:
    if not KEY_RE.fullmatch(key) or not path or len(path) > MAX_DETAIL or not path.isprintable():
        raise InboxError("Invalid decision or path")
    row = inbox.get(key)
    if not row or row["state"] != "open" or row["deferred"]:
        raise InboxError("Decision is no longer waiting", 409)
    fields = [row["title"], row["detail"], row["assumption"], *(row["options"] or [])]
    token = re.compile(r"""(?:^|[\s([{`'"“‘])""" + re.escape(path) + r"""(?=(?::\d+(?::\d+)?)?[.,;:!?]*(?:$|[\s)\]}`'"”’]))""")
    if ".." in Path(path).parts or path.startswith("//") or not any(token.search(text) for text in fields if text):
        raise InboxError("Expected a path mentioned in this decision")
    if sys.platform != "darwin":
        raise InboxError("Finder requires a macOS bridge", 501)
    checkout = None
    if lead and row["run_id"]:
        try:
            checkout = lead.checkout_of(lead.runs.run(row["run_id"]), fetch=False)
        except LeadError as err:
            raise InboxError("Run no longer available", 409) from err
    target = _target(path, checkout)
    try:
        subprocess.run(["/usr/bin/open", "-R", str(target)], check=True, capture_output=True, timeout=3)
    except (OSError, subprocess.SubprocessError) as err:
        raise InboxError("Finder could not reveal this item", 503) from err
