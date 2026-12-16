"""The profile envelope shared by usage and account standing."""

from __future__ import annotations

import json
from collections.abc import Iterator

from tldrack.profiles import PROFILE_ID_RE


def profile_entries(text: str) -> Iterator[tuple[str, dict]]:
    """Reject a malformed envelope. Within it, skip only the malformed accounts."""
    payload = json.loads(text)
    if not isinstance(payload, dict) or not isinstance(payload.get("profiles"), dict):
        raise ValueError('expected {"version": ..., "profiles": {...}}')
    for profile, entry in payload["profiles"].items():
        if isinstance(profile, str) and PROFILE_ID_RE.fullmatch(profile) and isinstance(entry, dict):
            yield profile, entry


def serialize_profiles(profiles: dict[str, dict], version: int) -> str:
    body = {"version": version, "profiles": {name: profiles[name] for name in sorted(profiles)}}
    return json.dumps(body, indent=2) + "\n"
