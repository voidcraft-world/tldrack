"""WHO RUNS A VOTER: what the plugin asks of the owner behind each switch, and the press both owners share.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

ONE OWNER A VOTER (`Voter`), and the plugin holds one of each by name. It mounts and closes them all, hands `POST /votes` to
the one that is named and to no other, and asks each for its status. So neither switch can reach the other voter, and one
that breaks costs the other nothing. Kev's owner is `kev_live.KevLive`. What a voter is, its switch and its status: owned by
votes.py — see the note there.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from laya_bridge import files, lab_files, votes
from laya_bridge.envelope import Refusal
from laya_bridge.paths import LAB_SETTINGS_FILENAME


class Voter(Protocol):
    def mount(self) -> None:
        """The bridge started: start what its switch was left on for, and nothing otherwise."""

    def press(self, on: bool) -> None:
        """The operator's press. `Refusal`: 409 `unavailable` for on where it cannot run, those of `write_switch`, and 503
        `still_running` when off left something running."""

    def voter_status(self, last_vote_at: str | None) -> dict[str, Any]:
        """`votes.status`. It starts nothing and waits for nothing. `last_vote_at`: as its rows say it."""

    def close(self) -> None:
        """The bridge is closing: end what runs. The switch stays."""


def clean_switch(body: object) -> tuple[str, bool]:
    """`votesSwitchRequestSchema`: `(voter, on)`. `Refusal`: bad_body."""
    if not isinstance(body, dict) or set(body) != {"voter", "on"}:
        raise Refusal(400, "bad_body", "the body must hold exactly voter and on")
    voter, on = body["voter"], body["on"]
    if not isinstance(voter, str) or voter not in votes.VOTERS:
        raise Refusal(400, "bad_body", f"voter must be {' or '.join(votes.VOTERS)}")
    if not isinstance(on, bool):
        raise Refusal(400, "bad_body", "on must be true or false")
    return voter, on


def write_switch(base: Path | None, voter: str, on: bool) -> None:
    """`votes.press`, its failures as the page is told them. With no store there is nothing to switch off."""
    if base is None or not files.is_real_dir(base):
        return
    try:
        votes.press(base, voter, on)
    except (ValueError, RecursionError, files.SourceError):
        raise Refusal(
            409, "settings_unreadable", f"{LAB_SETTINGS_FILENAME} does not read: nothing was changed", "repair or move it"
        ) from None
    except OSError:
        raise Refusal(503, "settings_unwritable", f"{LAB_SETTINGS_FILENAME} could not be written: nothing was changed") from None


class NotHere:
    """The owner of a voter this plugin cannot run: it says why, starts nothing, and can only be switched off."""

    def __init__(self, voter: str, why: str, params_dir: Callable[[], Path | None]) -> None:
        self._voter, self._why, self._params_dir = voter, why, params_dir

    def mount(self) -> None:
        return

    def close(self) -> None:
        return

    def press(self, on: bool) -> None:
        if on:
            raise Refusal(409, "unavailable", self._why)
        write_switch(self._params_dir(), self._voter, on)

    def voter_status(self, last_vote_at: str | None) -> dict[str, Any]:
        base = self._params_dir()
        there = base is not None and files.is_real_dir(base)
        return votes.status(
            self._voter,
            "unavailable",
            self._why,
            switch=votes.switch_of(base, self._voter) if there and base is not None else votes.Switch(),
            said=lab_files.read_voter_status(base, self._voter) if there and base is not None else None,
            last_vote_at=last_vote_at,
        )
