"""Reading what names a profile: the envelope of usage and account standing, and the body of a per-profile save."""

from __future__ import annotations

import json
from collections.abc import Container, Iterator

from voidcraft_world_bridge.shape import typed

from tldrack.profiles import PROFILE_ID_RE


def profile_entries(text: str) -> Iterator[tuple[str, dict]]:
    """Reject a malformed envelope. Within it, skip only the malformed accounts."""
    payload = json.loads(text)
    if not isinstance(payload, dict) or not isinstance(payload.get("profiles"), dict):
        raise ValueError('expected {"version": ..., "profiles": {...}}')
    for profile, entry in payload["profiles"].items():
        if isinstance(profile, str) and PROFILE_ID_RE.fullmatch(profile) and isinstance(entry, dict):
            yield profile, entry


def profile_request(body: object, known: Container[str], refusal: str) -> tuple[dict, str]:
    """A save's body and the profile it names. ValueError with the caller's `refusal` when it names none of `known`."""
    data = typed(body, dict, {})
    profile_id = data.get("profile")
    if not isinstance(profile_id, str) or profile_id not in known:
        raise ValueError(refusal)
    return data, profile_id


def serialize_profiles(profiles: dict[str, dict], version: int) -> str:
    body = {"version": version, "profiles": {name: profiles[name] for name in sorted(profiles)}}
    return json.dumps(body, indent=2) + "\n"
