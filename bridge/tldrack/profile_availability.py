"""Launch pauses and display order, separate from profile identity and credentials.

A paused profile stays in the registry so running sessions retain their account labels and
transcript roots. Only new launches and AUTO exclude it. The sidecar is shared by clients and
survives restarts; a failed save never changes memory. Unreadable settings fail closed until
an operator explicitly resumes profiles, rather than spending an unavailable subscription.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Container
from pathlib import Path
from threading import RLock

from voidcraft_world_bridge.shape import typed

from tldrack import paths


#: A pause in words, for `settings_catalogue.py`.
SETTING_TITLE = "paused"
SETTING_DOES = "A paused profile starts no new session, and AUTO passes it over. Its running sessions go on."
SETTING_COST = "Resumed, new sessions and AUTO use this account's plan again."


POSITION_DOES = "Places this profile in the saved display order. Paused profiles are numbered after active ones. Auto and the default stay the same."


def chosen_profile(body: object, known: Container[str], refusal: str) -> tuple[dict, str]:
    """A saved setting's request and the profile it names, which is one of `known`."""
    data = typed(body, dict, {})
    profile_id = data.get("profile")
    if not isinstance(profile_id, str) or profile_id not in known:
        raise ValueError(refusal)
    return data, profile_id


class ProfileAvailability:
    def __init__(self, ids: list[str], path: Path | None = None, *, fixed: tuple[str, ...] = ()):
        self.path = path or paths.config_file("profile-availability.json")
        self.ids = frozenset(ids)
        self.default_order = tuple(item for item in ids if item not in fixed)
        self._order = list(self.default_order)
        self._lock = RLock()
        self._paused: set[str] = set()
        self.error: str | None = None
        try:
            data = typed(json.loads(self.path.read_text()), dict, {})
            paused = data.get("paused")
            if not isinstance(paused, list) or any(not isinstance(item, str) for item in paused):
                raise ValueError("Invalid paused profiles")
            self._paused = set(paused) & self.ids
            # Order is cosmetic. A stale or malformed list must never change which accounts may launch.
            order = typed(data.get("order"), list, [])
            kept = [item for item in order if isinstance(item, str) and item in self.default_order]
            self._order = list(dict.fromkeys([*kept, *self.default_order]))
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            self._paused = set(self.ids)
            self.error = "Could not read profile availability. Profiles are paused; resume the ones you want to use."

    def paused(self, profile_id: str) -> bool:
        with self._lock:
            return profile_id in self._paused

    def view(self) -> dict:
        with self._lock:
            return {"paused": sorted(self._paused), "order": self._order.copy(), "error": self.error}

    def save(self, body: object) -> dict:
        data, profile_id = chosen_profile(body, self.ids, "Choose a known profile")
        with self._lock:
            updated, order = self._paused.copy(), self._order.copy()
            if "position" in data:
                position = data["position"]
                if (
                    self.error
                    or "paused" in data
                    or profile_id not in order
                    or type(position) is not int
                    or not 1 <= position <= len(order)
                ):
                    raise ValueError("Choose a valid profile position")
                order.remove(profile_id)
                order.insert(position - 1, profile_id)
            elif isinstance(data.get("paused"), bool):
                if data["paused"]:
                    updated.add(profile_id)
                else:
                    updated.discard(profile_id)
            else:
                raise ValueError("Choose a boolean paused value")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            name = None
            try:
                fd, name = tempfile.mkstemp(dir=self.path.parent, prefix="profile-availability-", suffix=".tmp")
                with os.fdopen(fd, "w") as handle:
                    saved = {"paused": sorted(updated)}
                    if tuple(order) != self.default_order:
                        saved["order"] = order
                    json.dump(saved, handle)
                    handle.write("\n")
                os.replace(name, self.path)
            finally:
                if name is not None:
                    Path(name).unlink(missing_ok=True)
            self._paused, self._order = updated, order
            self.error = None
            return self.view()
