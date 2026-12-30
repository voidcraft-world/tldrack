"""KEV BESIDE LAYA: the contract its reader (laya-lab) and its two routes (this plugin) share. Rules only: nothing here
starts a process or serves a route.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

WHAT IT IS. While the operator has it switched on, the decision study's frozen Kev (`FINALIST`) also answers each agent
turn that finishes, some time later and many at once, and the two answers are kept side by side. What is compared, the switch, what counts, the agreed sample
and the score: owned by votes.py — see the note there. Kev was tested at its one ✅ cut and at no ⚠️ cut, so none is shown for
it.

THE READER is `laya-lab kev live` (`READER_ARGS`), started by the plugin and by nothing else (`kev_live.py` owns its life):
- it leads a process group of its own, and the plugin holds its stdin. When stdin closes it stops Kev and ends with 0, so a
  bridge that dies takes it along;
- `EXIT_REFUSED` means that starting it again would change nothing (the finalist, its checkpoint or its identity is not
  what was frozen, or Kev failed again and again): the plugin says why and leaves it. Any other end it was not asked for is a crash;
- a held gpu slot and a short memory are no ends: it stays, says `waiting_for_mac` and what for, and the turns wait;
- it appends one `lab_files.kev_live_row` per turn that ended since the switch went on, in batches, and replaces
  `lab_files.voter_status` whenever something of it changes. When a batch starts: owned by laya-lab `kev_live.py`.

TWO THINGS READ ITS ROWS. The list of all three models (`votes.py`), and `/kev` with `/review/kev`, which stay for a page from
before it: the same rules with Kev as the only voter (`compared`, `score`).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from laya_bridge import lab_files, votes

#: The one voter: this finalist of `paths.decision_finalists_path(base, FINALISTS_ID)`.
FINALISTS_ID = "main"
FINALIST = "kev-0.8b-tuned"
#: What follows `lab_jobs.LAB_BIN` on the reader's command line, and its exit code for "do not start me again".
READER_ARGS = ("kev", "live")
EXIT_REFUSED = 3
#: The live status on `/kev`: `unavailable` (no lab environment, finalist or checkpoint: the page then shows nothing at all)
#: and `off` are the plugin's to say, the others the reader's. TS twin: schemas/src/laya-review.ts KEV_LIVE_STATES.
STATES = ("unavailable", "off", *lab_files.KEV_READER_STATES)
#: Its key in lab-settings.json.
SETTING = votes.SETTINGS["kev"]

Pair = votes.Row
order_of = votes.order_of
laya_checked = votes.laya_checked


def switched_on(base: Path) -> tuple[bool, str | None]:
    """`(is it on, why the setting could not be read)`."""
    found = votes.switch_of(base, "kev")
    return found.on, found.why


def switch(base: Path, on: bool) -> None:
    votes.press(base, "kev", on)


def kev_checked(pair: Pair) -> bool:
    return votes.checked("kev", pair)


def differs(pair: Pair) -> bool:
    return laya_checked(pair) != kev_checked(pair)


@dataclass(frozen=True)
class Compared:
    """The pairs that count, newest first: how many there are, the differing ones, and the agreed sample."""

    found: votes.Compared

    @property
    def turns(self) -> int:
        return len(self.found.turns)

    @property
    def differ(self) -> tuple[Pair, ...]:
        return tuple(turn.served for turn in self.found.shown if turn.differs)

    @property
    def agreed(self) -> tuple[Pair, ...]:
        return tuple(turn.served for turn in self.found.shown if not turn.differs)


def compared(pairs: Iterable[Pair], left_out: Collection[str]) -> Compared:
    return Compared(votes.compared({"kev": pairs}, left_out))


def score(found: Compared, labels: votes.Labels) -> dict[str, Any]:
    """`kevScoreSchema`."""
    return votes.score_line(found.found, ("kev",), labels)
