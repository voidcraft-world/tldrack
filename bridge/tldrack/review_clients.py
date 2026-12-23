"""The Claude Code releases the operator proved on this machine: one private file, `<config>/review-clients.json`.

WHAT IT ADDS. `sandboxed_call.py` starts a release of its `PROVEN_CLIENTS`, or one recorded here. A record is the release,
the SHA-256 of the client's file and when it was proven. It speaks for that one file: `recorded_client` hashes the file that
is about to be launched, so another program that says the same release is not proven.

ONE WRITER. Only `review_prove.py` records, after every check held, and only `tldrack review prove` calls that. The bridge has
no route for it.

THE FILE IS PRIVATE AND WHOLE, OR NOTHING IN IT COUNTS: `private_file.py`, then the exact shape. A refused file is left as it
is, and no release is added to it.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from tldrack import paths
from tldrack.atomic_store import replace_file
from tldrack.private_file import PrivateFileRefused, read_private_file

CLIENTS_FILE = "review-clients.json"
VERSION = 1
#: Twin of schemas/src/reviews.ts REVIEW_CLIENT_VERSION_RE: a release that is recorded can be named on the wire.
CLIENT_VERSION_RE = re.compile(r"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}")
#: The newest are kept. An old one matters only to somebody who went back to it.
CLIENTS_MAX = 16
_DIGEST_RE = re.compile(r"[0-9a-f]{64}")
_FILE_MAX_BYTES = 8 * 1024
_NOT_WHOLE = "it is not a file of proven releases"


class ClientsRefused(Exception):
    """The file is not one to use. The message says why."""


@dataclass(frozen=True)
class ProvenClient:
    """`sha256` is of the client's file, in hex. `at` is in seconds since 1970."""

    version: str
    sha256: str
    at: int


def clients_path() -> Path:
    return paths.config_file(CLIENTS_FILE)


def file_digest(client: str) -> str:
    """The SHA-256 of the file at `client`. Raises OSError."""
    digest = hashlib.sha256()
    with open(client, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def read_clients() -> tuple[ProvenClient, ...]:
    """The recorded releases, oldest first. Raises ClientsRefused."""
    try:
        raw = read_private_file(clients_path(), _FILE_MAX_BYTES)
    except PrivateFileRefused as refused:
        raise ClientsRefused(str(refused)) from None
    if raw is None:
        return ()
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        raise ClientsRefused(_NOT_WHOLE) from None
    if not isinstance(body, dict) or body.keys() != {"version", "clients"} or body["version"] != VERSION:
        raise ClientsRefused(_NOT_WHOLE)
    listed = body["clients"]
    if not isinstance(listed, list) or len(listed) > CLIENTS_MAX:
        raise ClientsRefused(_NOT_WHOLE)
    clients = tuple(_client(entry) for entry in listed)
    if len({client.version for client in clients}) != len(clients):
        raise ClientsRefused(_NOT_WHOLE)
    return clients


def _client(entry: object) -> ProvenClient:
    if not isinstance(entry, dict) or entry.keys() != {"version", "sha256", "at"}:
        raise ClientsRefused(_NOT_WHOLE)
    version, sha256, at = entry["version"], entry["sha256"], entry["at"]
    if (
        not isinstance(version, str)
        or CLIENT_VERSION_RE.fullmatch(version) is None
        or not isinstance(sha256, str)
        or _DIGEST_RE.fullmatch(sha256) is None
        or type(at) is not int
        or at < 0
    ):
        raise ClientsRefused(_NOT_WHOLE)
    return ProvenClient(version, sha256, at)


def recorded_client(client: str, version: str) -> bool:
    """Whether `version` is recorded with the digest the file at `client` has now."""
    try:
        recorded = next((one for one in read_clients() if one.version == version), None)
        return recorded is not None and file_digest(client) == recorded.sha256
    except (ClientsRefused, OSError):
        return False


def record_client(proven: ProvenClient) -> None:
    """Add `proven`, in place of the record of the same release. For `review_prove.py` alone. Raises ClientsRefused and
    OSError, and then the file is as it was."""
    _client(asdict(proven))
    kept = [one for one in read_clients() if one.version != proven.version]
    listed = [asdict(one) for one in [*kept, proven][-CLIENTS_MAX:]]
    replace_file(clients_path(), json.dumps({"version": VERSION, "clients": listed}) + "\n")
