"""An invented list of settings whose owners are a dict, and a desk over it: what the desk's tests and the wire's share.

`EXCHANGE` (`schemas/tests/fixtures/settings-exchange.json`) is one session's request from asking to deciding, as the routes
carry it. `replay` runs its steps on a real desk. `schemas/tests/settings.test.ts` reads the same file. After a change of the
wire, `uv run python tests/settings_fakes.py` writes the replies again: read the diff.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from tldrack import settings_requests
from tldrack.rack_db import RackDb
from tldrack.settings_catalogue import BrowserReports, Choice, Setting, SettingRefused
from tldrack.settings_requests import Asker, RequestRefused, SettingsDesk, SettingsRequestStore

EXCHANGE = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/settings-exchange.json"
START = 1_800_000_000.0


class Clock:
    def __init__(self, now: float = START) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class Shelf:
    """Four owners. `saves` is what their presses ran, in order; a key in `broken` refuses."""

    def __init__(self) -> None:
        self.values: dict[str, Any] = {"lamp": False, "colour": None, "wait_hours": 24, "loader": False}
        self.saves: list[tuple[str, Any]] = []
        self.broken: dict[str, Exception] = {}
        self.deaf: set[str] = set()
        self.seen_headers: list[dict] = []

    def _press(self, key: str):
        def press(value: Any, headers: Any) -> None:
            self.seen_headers.append(dict(headers))
            if key in self.broken:
                raise self.broken[key]
            self.saves.append((key, value))
            if key not in self.deaf:
                self.values[key] = value

        return press

    def entries(self) -> list[Setting]:
        now = self.values
        return [
            Setting(
                key="lamp",
                title="Shelf lamp",
                tab="features",
                kind="switch",
                value=now["lamp"],
                default=False,
                does="Lights the shelf.",
                cost="One call to a lamp maker for each book.",
                marks=("spends", "sends"),
                apply=self._press("lamp"),
            ),
            Setting(
                key="colour",
                title="Shelf colour",
                tab="layout",
                kind="choice",
                value=now["colour"],
                default=None,
                does="Paints the shelf.",
                choices=(Choice(None, "default", "The wood as it is"), Choice("red", "red"), Choice("blue", "blue")),
                apply=self._press("colour"),
            ),
            Setting(
                key="wait_hours",
                title="Hours before a book goes back",
                tab="features",
                kind="number",
                value=now["wait_hours"],
                default=24,
                minimum=1,
                maximum=48,
                does="How long a book may lie on the table.",
                marks=("acts",),
                apply=self._press("wait_hours"),
                ordinary=lambda held, asked: asked >= held,
            ),
            Setting(
                key="plugin:loader",
                title="loader",
                tab="plugins",
                kind="switch",
                value=now["loader"],
                default=False,
                does="Loads the shelf.",
                applies="restart",
                pending=now["loader"],
                apply=self._press("loader"),
            ),
            Setting(
                key="folder.1",
                title="Launch folder: shelf",
                tab="directories",
                kind="text",
                value="~/shelf",
                default="~/shelf",
                does="A saved folder.",
                read_only="the operator edits them",
            ),
        ]


class Desk:
    """A desk, and everything a test may look at or turn."""

    def __init__(self, folder: Path) -> None:
        self.shelf, self.clock, self.log = Shelf(), Clock(), []
        self.changes = 0
        #: Lineage → what its session is called now.
        self.live: dict[str, str] | None = {}
        self.starts = 0
        self.db = RackDb(folder / "rack.sqlite")
        self.reports = BrowserReports(self.clock)
        self.desk = self.again()

    def again(self) -> SettingsDesk:
        """The desk of a bridge that starts now, over the same file."""

        def changed() -> None:
            self.changes += 1

        store = SettingsRequestStore(self.db, self.clock)
        self.starts += 1
        self.desk = SettingsDesk(
            entries=self.shelf.entries,
            store=store,
            reports=self.reports,
            log=self.log.append,
            changed=changed,
            live=lambda: self.live,
            process=f"bridge-{self.starts}",
            clock=self.clock,
        )
        return self.desk


ASKERS = {"vc-1": Asker("lineage-one", "vc-1"), "vc-2": Asker("lineage-two", "vc-2")}


def answer(rack: Desk, step: dict) -> tuple[int, dict]:
    """What a step's route answers, as `main.py` calls the desk."""
    desk, body, asker = rack.desk, step.get("body"), ASKERS.get(step.get("session", ""))
    calls = {
        "/settings": desk.catalogue,
        "/settings/requests": lambda: desk.read(step.get("query", "")),
        "/settings/request": lambda: desk.file(asker, step.get("worker", False), body),
        "/settings/withdraw": lambda: desk.withdraw(asker, body),
        "/settings/decide": lambda: desk.decide(body, {}),
        "/settings/browser": lambda: desk.browser(body),
    }
    try:
        return 200, json.loads(json.dumps(calls[step["route"]]()))
    except RequestRefused as refused:
        return refused.status, refused.reply()


def replay(folder: Path, steps: list[dict]) -> list[tuple[int, dict]]:
    """Every step's answer. Ids are counted, and `moved` in a step is a value that somebody changed before it."""
    rack, made = Desk(folder), iter(range(1, 100))
    real = settings_requests.secrets.token_hex
    settings_requests.secrets.token_hex = lambda _bytes: f"{next(made):010x}"
    try:
        found = []
        for step in steps:
            rack.clock.now += 1
            rack.shelf.values.update(step.get("moved", {}))
            if "broken" in step:
                rack.shelf.broken[step["broken"]] = SettingRefused("the disk is full")
            found.append(answer(rack, step))
        return found
    finally:
        settings_requests.secrets.token_hex = real


if __name__ == "__main__":
    held = json.loads(EXCHANGE.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as scratch:
        for told, (status, reply) in zip(held["steps"], replay(Path(scratch), held["steps"])):
            told["status"], told["reply"] = status, reply
    EXCHANGE.write_text(json.dumps(held, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
