"""Every stored file that holds a limit or keeps rows out of training, under one contract (`limit_files.py`): deleted, cut short,
malformed or half written, it is refused and never read as less, and the way out that the refusal names works.

What the plugin keeps has the same in its own suite: the draws of a blind study (`test_study_draw.py`) and the day's count of
Opus's calls (`test_opus_votes.py`)."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

import pytest

from laya_lab import decision_voters, limit_files
from laya_lab import open_work_data as data

SOURCE = Path(limit_files.__file__).parent
NOW = datetime(2026, 11, 11, 12, tzinfo=timezone.utc)


class Ledger(NamedTuple):
    path: Path
    count_path: Path
    #: What it says is used up, and one more use of it.
    used: Callable[[], float]
    use: Callable[[], object]
    #: A line half written is charged as a whole one, in place of a refusal.
    charges_torn: bool = False


def label_calls(base: Path) -> Ledger:
    def used() -> float:
        return data.WEEKLY_SONNET_LABELS - data.weekly_left(base, NOW)

    def use() -> None:
        data.record_label_call(base, data.LABEL_MODEL, asked=5, labelled=0, now=NOW)

    return Ledger(data.label_calls_path(base), data.label_count_path(base), used, use)


def spend(base: Path) -> Ledger:
    held = decision_voters.Spend(decision_voters.spend_path(base))
    return Ledger(held.path, held.count_path, held.total, lambda: held.hold("m", 0.5), charges_torn=True)


LEDGERS = {"label calls": label_calls, "spend": spend}

DAMAGE: dict[str, Callable[[Ledger], object]] = {
    "deleted": lambda ledger: ledger.path.unlink(),
    "emptied": lambda ledger: ledger.path.write_bytes(b""),
    "cut at a line": lambda ledger: ledger.path.write_bytes(b"".join(ledger.path.read_bytes().splitlines(True)[:-1])),
    "half written": lambda ledger: ledger.path.write_bytes(ledger.path.read_bytes() + b'{"at": "20'),
    "malformed": lambda ledger: ledger.path.write_bytes(b"{bad\n" + ledger.path.read_bytes()),
    "count deleted": lambda ledger: ledger.count_path.unlink(),
    "count malformed": lambda ledger: ledger.count_path.write_text('{"rows": '),
}


@pytest.mark.parametrize("damage", DAMAGE)
@pytest.mark.parametrize("name", LEDGERS)
def test_a_damaged_ledger_is_refused_and_its_way_out_works(tmp_path, name, damage):
    ledger = LEDGERS[name](tmp_path)
    for _ in range(3):
        ledger.use()
    before, whole = ledger.used(), ledger.path.read_bytes()
    DAMAGE[damage](ledger)
    if damage == "half written" and ledger.charges_torn:
        assert ledger.used() > before
        return
    for ask in (ledger.used, ledger.use):
        with pytest.raises((SystemExit, ValueError)) as refused:
            ask()
    text = str(refused.value)
    assert f"Check {ledger.path}" in text and "To recover" in text
    ledger.path.write_bytes(whole)
    count = re.search(r"write ({.*}) to (.*)\.$", text)
    assert count and count[2] == str(ledger.count_path)
    ledger.count_path.write_text(count[1])
    assert ledger.used() == before
    ledger.use()
    assert ledger.used() > before


def test_the_line_that_the_label_refusal_offers_closes_the_week(tmp_path):
    ledger = label_calls(tmp_path)
    ledger.use()
    ledger.path.unlink()
    with pytest.raises(SystemExit) as refused:
        data.weekly_left(tmp_path)
    offered = next(line for line in str(refused.value).splitlines() if line.startswith("{"))
    ledger.path.write_text(offered + "\n")
    ledger.count_path.write_text(data.LABEL_COUNT_AGAIN)
    assert data.weekly_left(tmp_path) == 0


def test_a_ledger_from_before_the_count_is_read_as_it_is_and_counted_from_its_next_call(tmp_path):
    ledger = label_calls(tmp_path)
    ledger.path.parent.mkdir(parents=True)
    old = {"at": "2026-11-10T09:00:00Z", "teacher": data.LABEL_MODEL, "calls": 1, "asked": 10, "labelled": 0}
    ledger.path.write_text(json.dumps(old) + "\n")
    assert ledger.used() == 10 and not ledger.count_path.exists()
    ledger.use()
    assert ledger.used() == 15 and json.loads(ledger.count_path.read_text()) == {"rows": 2, "asked": 15}


@pytest.mark.parametrize("killed_at", [1, 2])
def test_a_kill_between_a_label_call_and_its_count_never_locks_the_ledger(tmp_path, monkeypatch, killed_at):
    ledger, write, writes = label_calls(tmp_path), limit_files.write_count, []

    def killed(path, **held):
        writes.append(held)
        if len(writes) == killed_at:
            raise KeyboardInterrupt
        write(path, **held)

    with monkeypatch.context() as patched, pytest.raises(KeyboardInterrupt):
        patched.setattr(limit_files, "write_count", killed)
        ledger.use()
    assert ledger.used() == (0 if killed_at == 1 else 5)
    ledger.use()
    assert ledger.used() == (5 if killed_at == 1 else 10)


def test_a_call_recorded_while_the_ledger_is_read_is_no_damage(tmp_path, monkeypatch):
    ledger = label_calls(tmp_path)
    ledger.use()
    reads = {name: getattr(limit_files, name) for name in ("whole_rows", "read_count")}
    left = ["one call"]

    def and_then_a_call(name):
        def read(*asked):
            said = reads[name](*asked)
            if left:
                left.pop()
                with monkeypatch.context() as plain:
                    for each, real in reads.items():
                        plain.setattr(limit_files, each, real)
                    ledger.use()
            return said

        return read

    for name in reads:
        monkeypatch.setattr(limit_files, name, and_then_a_call(name))
    assert ledger.used() == 10


@pytest.mark.parametrize("held_out", [None, '{"key": "k1"}', '{"key": "k1"}\n{bad\n', '{"other": 1}\n'])
def test_a_curated_set_whose_held_out_list_does_not_read_trains_on_nothing(tmp_path, held_out):
    folder = tmp_path / data.CURATION_DIRNAME / "routine"
    folder.mkdir(parents=True)
    text = "The invented repair is done and every invented check is green now."
    key = data.text_key(text)
    (folder / "cases.jsonl").write_text(json.dumps({"key": key, "closing_text": text, "open_work": False}) + "\n")
    if held_out is not None:
        (folder / "split-eval.jsonl").write_text(held_out)
    found = data.read_supplements(tmp_path)
    assert (found.texts, found.labels, found.missing) == ({}, [], ("routine",))
    (folder / "split-eval.jsonl").write_text(json.dumps({"key": key}) + "\n")
    found = data.read_supplements(tmp_path)
    assert list(found.texts) == [key] and found.held_out == {key} and not found.missing


#: The readers that skip a line that does not read, each with what a lost line costs. None of them holds a limit or keeps a row
#: out of training: a file that does is read by `limit_files.whole_rows`.
LENIENT = {
    "claude_voter.read_votes": "a vote is asked again",
    "needs_you.run": "it counts the bad lines and refuses",
    "open_work_data.labels_under_notes": "a count that is only shown",
    "open_work_data.read_requests_file": "a text without its request",
    "open_work_data.read_facts_file": "a text without its facts",
    "open_work_data.read_closings_file": "a text without its closing",
    "open_work_data.label_stamps": "a label is asked again, inside the week's cap",
    "open_work_data.read_supplements": "a curated case that does not train",
    "study_draw._timeless": "a count that is only shown",
    "teacher_local.read_answers": "an answer is asked again",
}


def test_every_lenient_reader_says_what_a_lost_line_costs():
    found = set()
    for path in SOURCE.glob("*.py"):
        for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(function, ast.FunctionDef) or path.stem == "limit_files":
                continue
            calls = (node.func for node in ast.walk(function) if isinstance(node, ast.Call))
            names = {getattr(call, "attr", None) or getattr(call, "id", None) for call in calls}
            if names & {"read_jsonl_capped", "parse_jsonl"}:
                found.add(f"{path.stem}.{function.name}")
    assert found == LENIENT.keys()
