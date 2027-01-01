"""A status that every open rack page asks by itself stays cheap however much is stored: it is counted from the stored rows, and
never builds the list that it counts. Each of the bridge's own `counts` in `rack-polled-routes.json` is weighed here over the same
filled rack, so a new one is weighed without a test of its own; a part with a store of its own adds its rows to `stored`. What
puts a route in that file: `ui/tests/unit/rack-polled-routes.test.ts`."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from test_finding_routes import report
from test_lesson_routes import PAGE, Lessons, fresh  # noqa: F401 — a fixture
from test_memory_routes import PANE_OF, bare  # noqa: F401 — a fixture

from tldrack.features import ADVERSARIAL_REVIEW, LEAD_LESSONS, SHARED_MEMORY

POLLED = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/rack-polled-routes.json").read_text(encoding="utf-8")
)
COUNTS = [route for route in POLLED["counts"] if not route.startswith("/plugin/")]
#: These say what is switched on or can be sent, and no number of stored rows. Every other count has to move with what `stored`
#: adds: weighed over a store that it does not read, a route that builds the whole list weighs nothing.
NUMBERLESS = {"/decision-secret", "/features", "/reviews/capability"}
FEW, MANY = 5, 45
#: Function calls for each stored row. To fold a row into a number takes up to 14; to read the cheapest list beside it, 30; to open
#: each row, hundreds.
CALLS_A_ROW = 22


def stored(rack: Lessons, first: int, last: int) -> None:
    for n in range(first, last):
        said = rack.rack.call("POST", "/findings", report(f"sub-many-{n:04d}"), pane=PANE_OF["rs-dev-a"])[0]
        assert said.status == 200
        rack.ended(f"R0102-{n:04x}", ago=-n)


def weigh(rack: Lessons, route: str) -> tuple[int, object]:
    """What the bridge's thread calls for one read, and what it said: no clock, so a busy machine changes nothing."""
    made: list[str] = []
    threading.setprofile(lambda _frame, event, _arg: made.append(event) if event in ("call", "c_call") else None)
    try:
        said, body = rack.rack.call("GET", route, headers={"Origin": PAGE, "Sec-Fetch-Site": "same-origin"})
    finally:
        threading.setprofile(None)  # type: ignore[arg-type]
    assert said.status == 200 and made, route
    return len(made), body


def test_a_status_is_counted_from_the_stored_rows(fresh: Lessons) -> None:  # noqa: F811
    for feature in (SHARED_MEMORY, LEAD_LESSONS, ADVERSARIAL_REVIEW):
        fresh.switch(True, feature)
    stored(fresh, 0, FEW)
    few = {route: weigh(fresh, route) for route in COUNTS}
    stored(fresh, FEW, MANY)
    many = {route: weigh(fresh, route) for route in COUNTS}
    unmoved = {route for route in COUNTS if few[route][1] == many[route][1]}
    assert unmoved == NUMBERLESS, "weighed over rows that it does not count: add some of its own to `stored`"
    a_row = {route: round((many[route][0] - few[route][0]) / (MANY - FEW)) for route in COUNTS}
    assert fresh.ask("GET", "/lessons/counts")[1]["waiting"] == fresh.ask("GET", "/findings/counts")[1]["open"] == MANY
    heavy = {route: calls for route, calls in a_row.items() if calls > CALLS_A_ROW}
    assert not heavy, "calls for each stored row: count them in the store, and build no list"
