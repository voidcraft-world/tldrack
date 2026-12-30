"""KEV BESIDE LAYA: the contract its reader (laya-lab), its routes (this plugin) and its page share. Rules only: nothing
here starts a process or serves a route.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

WHAT IT IS. While the operator has it switched on, the decision study's frozen Kev (`FINALIST`) also answers each agent
turn that finishes, and the two answers are kept side by side. Laya stays in charge: nothing here reaches `/decide`, a mark,
a cut, a label or a notification. The page lists the turns where the two differ, the operator grades them like any other
card, and a running score says who was right.

THE CHECKMARK IS ALL THAT IS COMPARED. Under its cut an answer is a ✅, anything else is "not ✅". Kev was tested at that one
cut and at no ⚠️ cut, so none is shown for it. Laya's answer is the one served that moment, at the cut of that moment; a turn
served with no ✅ cut drew no ✅.

THE READER is `laya-lab kev live` (`READER_ARGS`), started by the plugin and by nothing else (`kev_live.py` owns its life):
- it leads a process group of its own, and the plugin holds its stdin. When stdin closes it stops Kev and ends with 0, so a
  bridge that dies takes it along;
- `EXIT_REFUSED` means that starting it again would change nothing (the finalist, its checkpoint or its identity is not
  what was frozen): the plugin says why and leaves it. Any other end it was not asked for is a crash;
- a held gpu slot and a short memory are no ends: it stays and says `paused` or `short_of_memory`;
- it appends one `lab_files.kev_live_row` per turn that ended since it started, and replaces
  `lab_files.kev_live_status` whenever its state changes.

WHAT COUNTS (`compared`). One row a text: a text judged twice has one label, and its newest verdict is the one that stood.
One voter: only the rows of the newest row's fingerprint, so two frozen Kevs are never added up. And never a key in
`left_out`, which is for the caller to fill (`review_data.kev_side`): always every turn a blind study holds, open or abandoned
(`study.py` `Study.held`), and any turn the deck does not deal. Those are in no list, no count and no score.

THE AGREED SAMPLE. Two models can be wrong together, and a list of differences would never show it. So about one agreed turn
for every `DIFFER_PER_AGREED` differing ones is listed too: the first of them in the order of a hash of the turn's key
(`study.ordered`), which reads no p, label or time. It is a uniform sample of the agreed turns at every moment. As turns
arrive, one near its edge can leave it, and takes its grade out of the score with it.

THE SCORE (`score`) reads operator labels only. DONE and READ make a ✅ right, RUNNING and NEEDS YOU make "not ✅" right, and
a SKIP counts for nobody. On a differing turn exactly one of the two is right; on an agreed one both are, or neither. Both
answers are in sight while the operator grades, so it is a guide and no proof.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from laya_bridge import files, lab_files, lab_settings, study
from laya_bridge.paths import LAB_SETTINGS_FILENAME

#: The one voter: this finalist of `paths.decision_finalists_path(base, FINALISTS_ID)`.
FINALISTS_ID = "main"
FINALIST = "kev-0.8b-tuned"
#: What follows `lab_jobs.LAB_BIN` on the reader's command line, and its exit code for "do not start me again".
READER_ARGS = ("kev", "live")
EXIT_REFUSED = 3
#: The live status: `unavailable` (no lab environment, finalist or checkpoint: the page then shows nothing at all) and
#: `off` are the plugin's to say, the others the reader's. TS twin: schemas/src/laya-review.ts KEV_LIVE_STATES.
STATES = ("unavailable", "off", *lab_files.KEV_READER_STATES)
#: Its key in lab-settings.json.
SETTING = "kev_live"
DIFFER_PER_AGREED = 4
SAMPLE_SEED = "kev-live-agreed"

Pair = Mapping[str, Any]


# ── the setting ───────────────────────────────────────────────────────────────


def switched_on(base: Path) -> tuple[bool, str | None]:
    """`(is it on, why the setting could not be read)`. Off with no file, no key or a file that does not read."""
    try:
        chosen = lab_settings.read(base).get(SETTING)
    except (OSError, ValueError, RecursionError, files.SourceError):
        return False, f"{LAB_SETTINGS_FILENAME} does not read"
    if chosen is not None and not isinstance(chosen, bool):
        return False, f"{SETTING} in {LAB_SETTINGS_FILENAME} is neither true nor false"
    return chosen is True, None


def switch(base: Path, on: bool) -> None:
    """Keeps every other key. Raises what `lab_settings.write` raises."""
    lab_settings.write(base, SETTING, on)


# ── the pairs ─────────────────────────────────────────────────────────────────


def laya_checked(pair: Pair) -> bool:
    cut = pair["served_done_threshold"]
    return cut is not None and pair["served_p"] < cut


def kev_checked(pair: Pair) -> bool:
    return pair["p"] < pair["cut"]


def differs(pair: Pair) -> bool:
    return laya_checked(pair) != kev_checked(pair)


@dataclass(frozen=True)
class Compared:
    """The pairs that count, newest first: how many there are, the differing ones, and the agreed sample."""

    turns: int
    differ: tuple[Pair, ...]
    agreed: tuple[Pair, ...]


def order_of(pair: Pair) -> tuple[str, str]:
    """Where a pair stands in time; of two at one place the later line of the file is the newer."""
    return pair["at"], pair["decision_id"]


def compared(pairs: Iterable[Pair], left_out: Collection[str]) -> Compared:
    """WHAT COUNTS and THE AGREED SAMPLE of the module note. `pairs` as `lab_files.read_kev_live` gives them."""
    ordered = sorted(pairs, key=order_of)  # stable: of two rows for one decision, the later line wins below
    newest = {pair["key"]: pair for pair in ordered if pair["fingerprint"] == ordered[-1]["fingerprint"]}
    kept = [pair for pair in newest.values() if pair["key"] not in left_out]
    differ = [pair for pair in kept if differs(pair)]
    agreed = {pair["key"]: pair for pair in kept if not differs(pair)}
    size = -(-len(differ) // DIFFER_PER_AGREED)  # rounded up, so the first difference already brings one
    sample = [agreed[key] for key in study.ordered(agreed, SAMPLE_SEED)[:size]]
    return Compared(
        len(kept), tuple(sorted(differ, key=order_of, reverse=True)), tuple(sorted(sample, key=order_of, reverse=True))
    )


# ── the score ─────────────────────────────────────────────────────────────────


def _right(pairs: Sequence[Pair], labels: Mapping[str, Mapping[str, Any]]) -> list[tuple[bool, bool]]:
    """`(Laya was right, Kev was right)` for each graded pair."""
    graded = [(pair, (labels.get(pair["key"]) or {}).get("open")) for pair in pairs]
    return [
        (laya_checked(pair) != is_open, kev_checked(pair) != is_open) for pair, is_open in graded if isinstance(is_open, bool)
    ]


def score(found: Compared, labels: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """THE SCORE of the module note, `kevScoreSchema`. `labels`: the operator's by key (`review_log.py` `Fold.labels`)."""
    differ, agreed = _right(found.differ, labels), _right(found.agreed, labels)
    return {
        "turns": found.turns,
        "differ": {
            "turns": len(found.differ),
            "laya_right": sum(laya for laya, _kev in differ),
            "kev_right": sum(kev for _laya, kev in differ),
        },
        "agreed": {
            "turns": len(found.agreed),
            "both_right": sum(laya for laya, _kev in agreed),
            "both_wrong": sum(not laya for laya, _kev in agreed),
        },
    }
