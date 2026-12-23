"""`laya-lab study draw` and `study abandon`: the blind study's one writer, and `study status`, which counts what the
operator has done of it and of the batch sign-offs. What a draw is, and why: owned by
`laya_bridge/study.py` — see the note there.

THE POOL is every live turn the ledger still holds with a verdict and a text, once each, less the ones a rule names. In
the order a turn is counted, under the first rule that does:
- `graded`: the operator already answered or skipped it. A second look is the retest's business, and the first one saw
  a model's answer;
- `seen`: it was answered and the answer undone, or it was kept as a great example. There is no label, and its verdict
  was seen all the same;
- `golden`: a case of either golden suite;
- `trained`: a checkpoint of the fine-tune trained on it. Its p is memory, not judgement;
- `agent`: written for another agent (`tldrack/ledger/addressee.py`), so not the operator's to grade;
- `unattributed`: the session ledger does not say who it was for. It may be another agent's, so it is not drawn;
- `undated`: its verdict has no readable time, so nobody can say it is old enough;
- `fresh`: it ended less than `study.MIN_AGE_HOURS` before the draw (`laya_bridge/study.py` owns why);
- `doubled`: another key of a turn already counted here;
- `drawn`: an earlier draw holds it, whether that one is open, broken or given up.

A TURN, NOT A KEY. Every rule is asked of all the keys the turn goes by (`laya_bridge/turns.py`: which texts are one
turn), since a turn is graded under one and judged under another. Of a turn's live keys the newest verdict's is the one
that can be drawn, and the others are counted as `doubled`: one is always kept, so two keys never drop each other. A
text that could be either of two different turns is no turn of its own and stands for neither (`one_each`).

ONE REPLY UNDER TWO PROMPTS. A turn judged again after another prompt was typed carries that prompt, so its texts look
like two turns. The session ledger knows which message each verdict judged (`open_work_data.ledger_places`): on one
message nothing was answered between them, and they are one turn. Without that, only a bare command (`/model`), which
nothing answers, is taken for no request. And what the operator saw under either prompt counts for both, unless the
ledger says they were two messages.

AN OLDER LOG. What was graded in an operator log since moved aside was still seen beside its verdict, so every older log
in `data/` is read too (`review_log.py` `older_logs`); one that does not read refuses the draw.

TRAINED ON is asked of more keys than the ledger has: a training row is the export's text at one question version, and
that may be a version nobody ever judged live. So each exported text is worked out at every version, and a turn that
goes by one of those keys goes by them all (`judged_keys`).

NOTHING ELSE LEAVES IT. No p, band, stratum or length is read, because a rule on any of them would make the sample
about that rule. `ordered` then takes the first `n` by hash.

ONCE. The list is written whole or not at all, and never over another: a draw taken again until it looked right would
be a choice. A second draw under the same id is refused, and `main` is every draw's id unless another is given, so the
plain command cannot quietly draw twice. The pool is read and the file written under the operator log's own lock, so no
grade lands on a turn between the two. The same lock covers its record in that log (`review_log.py`: DRAW), written
after the file: a draw cut short between them is a file nobody recorded, which deals nothing, can hold no grade and can
be deleted and drawn again, and the refusal says so. A record that cannot be written takes the file back.

GIVING UP (`abandon`) is for a draw whose file cannot be put back, which would stop every lab command for good. It is
said out loud, by typing the draw's name after reading how many blind grades it has. It frees the lab, not the turns
(`laya_bridge/study.py`: GIVING ONE UP), and the name stays used.

WHAT IT REFUSES. A source it cannot read (`require_sources`), a pool smaller than `n`, and a session ledger that
cannot say who a turn was for: the plugin then keeps every turn, which is right for a deck one can skip a card in,
and wrong for a list written once. It prints counts, the seed and the file's name; never a key or a text.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from laya_lab import siblings  # noqa: F401  (puts tldrack and laya_bridge on sys.path)
from laya_lab import golden
from laya_lab import open_work_data as source
from laya_lab.data import make_private_dirs, open_private
from laya_bridge import files, lab_files, ledger, paths, review_data, review_log, rows, signals, study, turns
from laya_bridge.envelope import Refusal
from tldrack import open_work

SURFACE = source.SURFACE
DEFAULT_N = 200
DEFAULT_ID = "main"
#: The rules that keep a turn out of the pool (the module note).
RULES = ("graded", "seen", "golden", "trained", "agent", "unattributed", "undated", "fresh", "doubled", "drawn")
REFUSED = 3


@dataclass(frozen=True)
class Pool:
    """What can be drawn: key → (its live verdict's RECENT meta, its other keys), and how many each rule left out."""

    turns: Mapping[str, tuple[Mapping[str, Any], tuple[str, ...]]]
    left_out: Mapping[str, int]
    #: Checkpoints with no training record: what they trained on is not in `trained`.
    unrecorded: tuple[str, ...]


def session_ledger() -> Callable[[], Any]:
    """The bridge's own answer to who a turn was for, read from this machine's session ledger as the bridge reads it."""
    from tldrack.ledger.addressee import AddresseeIndex, worker_sessions
    from tldrack.ledger.store import ledger_dir
    from tldrack.rack_db import resolve_rack_db_path

    return AddresseeIndex(ledger_dir, workers=lambda: worker_sessions(resolve_rack_db_path()))


def stored_turns(base: Path) -> turns.Index:
    """Every text of the store as the turn it is of: the ledger's states, the export and the golden cases. An exported
    text knows no conversation, so it carries the request it answered where the store knows that."""
    sides, found = source.read_sides(base), turns.Index()
    exported = review_data.unlabelled_texts(base, source.SPEC)[1]
    for said in turns.Store(base, SURFACE).fresh():
        text = exported.get(said.key) if said.decision_id is None else None
        found.add(said if text is None else replace(said, request=sides.request(said.key, text)[1]))
    for text, request in source.golden_texts(base):
        found.add(turns.said_text(rows.state_key(text), text, request=request))
    return found


def judged_keys(base: Path) -> dict[str, set[str]]:
    """Of each key an exported text goes by, all of them: its own and its state's at every question version. A training
    record names the text by one of these, which may be a version the ledger never asked."""
    sides, out = source.read_sides(base), dict[str, set[str]]()
    for key, text in review_data.unlabelled_texts(base, source.SPEC)[1].items():
        raw = sides.raw(key, text)
        keys = {key, *(rows.state_key(source.raw_state(raw, each)) for each in open_work.STATE_VERSIONS)}
        for each in keys:
            out.setdefault(each, set()).update(keys)
    return out


#: A command with nothing after it. Most of them (`/model`, `/clear`) are answered by nothing.
BARE_COMMAND = re.compile(r"/[\w:.-]+")
#: Which message a verdict judged (`open_work_data.ledger_places`), by its decision id.
Places = Mapping[str, tuple[Any, float]]


def _bare(said: turns.Said) -> bool:
    return said.request is not None and BARE_COMMAND.fullmatch(said.request.strip()) is not None


def _place(said: turns.Said, places: Places) -> tuple[Any, float] | None:
    return places.get(said.decision_id) if said.decision_id is not None else None


def _two_messages(one: turns.Said, other: turns.Said, places: Places) -> bool:
    here, there = _place(one, places), _place(other, places)
    return here is not None and there is not None and here != there


def _one_turn(one: turns.Said, other: turns.Said, places: Places) -> bool:
    """Of two texts with one reply (`turns.same` with `hold`): one turn (the module note: ONE REPLY UNDER TWO PROMPTS)?"""
    here = _place(one, places)
    if turns.same(one, other) or (here is not None and here == _place(other, places)):
        return True
    return (_bare(one) or _bare(other)) and not _two_messages(one, other, places)


def one_each(live: Mapping[str, turns.Said], places: Places) -> list[list[str]]:
    """The live keys as turns, newest first within each; `live` is newest first. The texts that know most (whose
    conversation, which request) come first and stand for a turn each; one that knows less joins the turn it matches. One
    that matches several could be any of them, so it is in no list: standing for one, it would take the others along."""
    turn_of, known, found = turns.Index(), {key: at for at, key in enumerate(live)}, {}

    def unknowns(said: turns.Said) -> int:
        return (said.conversation is None) + (said.request is None or _bare(said))

    for key in sorted(live, key=lambda key: unknowns(live[key])):
        near = [said for said in turn_of.matches(live[key], hold=True) if _one_turn(live[key], said, places)]
        here = _place(live[key], places)
        leaders = {said.key for said in near if here is not None and here == _place(said, places)} or {said.key for said in near}
        if not leaders:
            turn_of.add(live[key])
            found[key] = [key]
        elif len(leaders) == 1:
            found[leaders.pop()].append(key)
    return sorted((sorted(keys, key=known.__getitem__) for keys in found.values()), key=lambda keys: known[keys[0]])


def undated_rows(base: Path) -> frozenset[str]:
    """The keys of ledger verdicts that carry no time at all: the ledger's own readers skip such a row."""
    folder = base / paths.LEDGER_DIRNAME
    found = ledger.iter_folder_rows(folder, SURFACE, _timeless, _is_timeless)
    return frozenset(key for row in found if (key := turns.decision_key(row, SURFACE)) is not None)


def _is_timeless(row: Mapping[str, Any]) -> bool:
    return row.get("kind") == "decision" and not isinstance(row.get("at"), str)


def _timeless(data: bytes) -> list[dict[str, Any]]:
    return [row for row in files.parse_jsonl(data)[0] if _is_timeless(row)]


def moved_aside(base: Path) -> list[review_log.OperatorFold]:
    """The operator logs moved aside (the module note: AN OLDER LOG), or a refusal naming one that does not read."""
    found = review_log.older_logs(base, SURFACE)
    for path, code, _fold in found:
        if code != files.OK:
            raise Refusal(
                409,
                "older_log",
                f"{path.parent.name}/{path.name} looks like an older operator log and does not read ({code}), so nobody can "
                f"say what was graded in it: unpack it, or move it out of {path.parent.name}/ if it is no log",
            )
    return [fold for _path, _code, fold in found]


def read_pool(base: Path, addressees: Callable[[], Any], ended: str) -> Pool:
    """The pool now (the module note), from what the deck itself would call a live turn. `ended`: `study.ended_before`."""
    fold = source.require_sources(base)
    told = addressees()
    if told is None:
        raise Refusal(503, "no_ledger", "the session ledger cannot say who each turn was for: run `tldrack ledger ingest` first")
    items = review_data.snapshot(base, SURFACE).items
    trained, unrecorded = rows.trained_keys(base, source.SPEC.fine_tune)
    logs = [fold, *moved_aside(base)]
    named = {
        "graded": {key for log in logs for key in (*log.labels, *log.skipped, *log.studies)},
        "seen": {key for log in logs for key in log.seen},
        "golden": source.golden_held(base),
        "trained": trained,
        "drawn": {key for log in logs for record in log.draws.values() for key in record.keys},
    }
    places = source.ledger_places()
    stored, versions = stored_turns(base), judged_keys(base)
    metas: dict[str, Mapping[str, Any]] = dict(items.recent)
    live = {}
    for key, meta in metas.items():
        judged = next((said for said in stored.of.get(key, ()) if said.decision_id == meta["decision_id"]), None)
        live[key] = judged or turns.said_text(key, meta["text"], conversation=meta["conversation"])

    def rule_for(found: list[turns.Said]) -> str | None:
        keys = {said.key for said in found}
        keys = keys.union(*(versions.get(each, ()) for each in keys))
        for name, held in named.items():
            if not keys.isdisjoint(held):
                return name
        who = {told.of(said.decision_id, said.subject) for said in found if said.decision_id is not None}
        if review_data.AGENT_ADDRESSEE in who:
            return "agent"
        if not who - {None}:
            return "unattributed"
        times = [said.at for said in found if said.decision_id is not None]
        if not all(at is not None and study.AT.fullmatch(at) for at in times):
            return "undated"
        return "fresh" if any(str(at)[:19] > ended[:19] for at in times) else None

    left_out = dict.fromkeys(RULES, 0)
    left_out["drawn"] = len(review_data.ledger_keys(base, SURFACE) & items.study.held)
    left_out["undated"] = len(undated_rows(base) - metas.keys() - items.study.held)
    drawable: dict[str, set[str]] = {}
    found = one_each(live, places)
    left_out["doubled"] = len(live) - len(found)
    for keys in found:
        texts = [live[key] for key in keys]
        for one in texts[:]:
            near = stored.matches(one, hold=True)
            texts += [said for said in near if turns.same(one, said) or not _two_messages(one, said, places)]
        rule = rule_for(texts)
        if rule is not None:
            left_out[rule] += 1
        else:
            drawable[keys[0]] = {said.key for said in texts}
    # A key that is drawn itself is no other turn's second one, though two turns may well share a third.
    pool = {key: (metas[key], tuple(sorted(also - drawable.keys()))) for key, also in drawable.items()}
    return Pool(pool, left_out, unrecorded)


def write_once(path: Path, payload: Mapping[str, Any]) -> str:
    """The whole file, 0600, or nothing: written beside its name and linked to it, and a link never replaces a file.
    Its digest."""
    make_private_dirs(path.parent)
    scratch = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    try:
        with open_private(scratch, "w") as handle:
            json.dump(payload, handle, ensure_ascii=False, allow_nan=False, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        written = scratch.read_bytes()
        if study.parse_draw(written) is None:
            raise Refusal(500, "bad_draw", "the draw would not read back: nothing was written")
        os.link(scratch, path)
        return study.digest_of(written)
    except FileExistsError:
        raise Refusal(409, "drawn_already", f"{path.name} exists: a draw is made once (--id names another)") from None
    finally:
        scratch.unlink(missing_ok=True)


def record(base: Path, path: Path, payload: Mapping[str, Any], digest: str) -> None:
    """The draw's rows in the operator log (call inside `review_log.writing`), or the file goes too: unless the log has
    all of them after all, and then the draw was made."""
    keys = [key for turn in payload["turns"] for key in (turn["key"], *turn["also"])]
    written = review_log.draw_rows(at=payload["drawn_at"], surface=SURFACE, draw=payload["id"], digest=digest, keys=keys)
    try:
        review_log.append_many(base, SURFACE, written, source.operator_fold(base))
    except BaseException:
        if payload["id"] not in review_log.read_draws(base, SURFACE)[1]:
            path.unlink()
        raise


def graded_blind(base: Path, draw_id: str) -> int:
    """How many turns of that draw the operator graded or skipped, blind."""
    return sum(1 for row in source.operator_fold(base).studies.values() if row["draw"] == draw_id)


def refuse_used(base: Path, path: Path, draw_id: str) -> None:
    """A draw is made once: refuse a name that has a file or a record, and say the way out of a file with no record."""
    if draw_id in source.operator_fold(base).draws:
        raise Refusal(409, "drawn_already", f"draw {draw_id} exists: a draw is made once (--id names another)")
    if os.path.lexists(path):
        raise Refusal(
            409,
            "drawn_already",
            f"{path.name} exists and the operator log has no record of it: "
            f"{source.study_way_out(base, draw_id, study.UNRECORDED)}",
        )


def counted(left_out: Mapping[str, int]) -> str:
    return ", ".join(f"{count} {name}" for name, count in left_out.items())


def told(refusal: Refusal) -> str:
    return f"{refusal}: {refusal.hint}" if refusal.hint else str(refusal)


def draw(
    base: Path,
    *,
    n: int = DEFAULT_N,
    draw_id: str = DEFAULT_ID,
    seed: str | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
    addressees: Callable[[], Any] | None = None,
    say: Callable[[str], None] = print,
) -> int:
    """`laya-lab study draw`: 0 once written (or counted, with `dry_run`), 3 refused."""
    if not 1 <= n <= study.DRAW_MAX:
        say(f"[laya-lab] study draw: --n is 1 to {study.DRAW_MAX}")
        return REFUSED
    seed = secrets.token_hex(8) if seed is None else seed
    now = datetime.now(timezone.utc) if now is None else now
    ended = study.ended_before(now)
    if not study.DRAW_ID.fullmatch(draw_id) or not study.SEED.fullmatch(seed):
        say("[laya-lab] study draw: an id is lower-case letters, digits and dashes; a seed letters, digits, dots and dashes")
        return REFUSED
    path = study.draw_path(base, draw_id)
    try:
        with review_log.writing(base, SURFACE):
            if not dry_run:
                refuse_used(base, path, draw_id)
            pool = read_pool(base, addressees or session_ledger(), ended)
            for name in pool.unrecorded:
                say(f"[laya-lab] study draw: {name} has no training record: a turn it trained on may be drawn")
            say(
                f"[laya-lab] study draw: {len(pool.turns)} live turns that ended by {ended} to draw from · left out: {counted(pool.left_out)}"
            )
            if len(pool.turns) < n:
                raise Refusal(409, "small_pool", f"the pool is smaller than --n {n}: nothing was written")
            if dry_run:
                say(f"[laya-lab] study draw: dry run, nothing was written (--n {n} fits)")
                return 0
            payload = payload_of(pool, n, draw_id, seed, rows.utc_stamp(now), ended)
            record(base, path, payload, write_once(path, payload))
    except Refusal as refusal:
        say(f"[laya-lab] study draw: refusing: {told(refusal)}")
        return REFUSED
    say(f"[laya-lab] study draw: {n} turns → {study.study_dir(base).name}/{path.name} · seed {seed}")
    say("[laya-lab] study draw: they left every lane, label, fit and sweep; grade them at LAYA REVIEW › BLIND STUDY")
    return 0


def abandon(base: Path, draw_id: str, *, ask: Callable[[str], str] | None = None, say: Callable[[str], None] = print) -> int:
    """`laya-lab study abandon <id>`: 0 once written, 3 refused (the module note: GIVING UP). The question is asked
    outside the log's lock, which a rack in use needs."""

    def recorded() -> review_log.DrawRecord | None:
        return source.operator_fold(base).draws.get(draw_id)

    def held_now() -> frozenset[str]:
        record = recorded()
        if record is not None and record.abandoned:
            raise Refusal(409, "abandoned_already", f"draw {draw_id} is given up already")
        if record is None and not os.path.lexists(study.draw_path(base, draw_id)):
            raise Refusal(404, "no_draw", f"there is no draw {draw_id}")
        keys = study.keys_of_draw(base, SURFACE, draw_id)
        if not keys:
            name = study.draw_path(base, draw_id).name
            raise Refusal(
                409,
                "no_turns",
                f"{name} does not read and the operator log has no record of it, so nobody can say which turns to keep held. "
                f"Move it out of {study.study_dir(base).name}/ once you know it is no draw",
            )
        return keys

    try:
        if not study.DRAW_ID.fullmatch(draw_id):
            raise Refusal(400, "bad_id", "a draw's name is lower-case letters, digits and dashes")
        held_now()
        graded = graded_blind(base, draw_id)
        say(
            f"[laya-lab] study abandon: draw {draw_id} has {graded} blind grade{'' if graded == 1 else 's'}, kept in the operator log"
        )
        found = study.read(base, SURFACE)
        dealt = [key for key, turn in found.turns.items() if turn.draw == draw_id]
        if dealt:
            say(
                f"[laya-lab] study abandon: nothing is wrong with draw {draw_id}: {len(dealt) - graded} of its {len(dealt)} turns "
                "are not graded yet, and LAYA REVIEW › BLIND STUDY still deals them"
            )
        if recorded() is None:
            say("[laya-lab] study abandon: that log has no record of the draw: if it was moved aside, the grades moved with it")
        say(
            "[laya-lab] study abandon: no more of it is dealt, and its turns stay out of every lane, label, fit and sweep for good. "
            "There is no undo"
        )
        try:
            typed = (ask or input)(f"Type {draw_id} to give it up: ").strip()
        except EOFError:
            typed = ""
        if typed != draw_id:
            raise Refusal(409, "not_typed", "the name was not typed: nothing was written")
        with review_log.writing(base, SURFACE):
            at = rows.utc_stamp(datetime.now(timezone.utc))
            written = review_log.abandon_rows(at=at, surface=SURFACE, draw=draw_id, keys=held_now())
            review_log.append_many(base, SURFACE, written, source.operator_fold(base))
    except Refusal as refusal:
        say(f"[laya-lab] study abandon: refusing: {told(refusal)}")
        return REFUSED
    say(f"[laya-lab] study abandon: draw {draw_id} is given up")
    return 0


def status(base: Path, *, say: Callable[[str], None] = print) -> int:
    """`study status` with no run: the blind grades given, then every batch the REVIEW deck signs off and where it stands
    (`lab_files.BATCH_TAG` and `signals.py` own the rules). Counts only: never a key or a text."""
    snap = review_data.snapshot(base, SURFACE)
    if snap.operator_code not in (files.OK, files.MISSING):
        say(f"[laya-lab] study status: the operator log is {snap.operator_code}, so nothing can be counted")
        return REFUSED
    blind = review_data.study_stats(snap)
    if blind is None:
        say("[laya-lab] blind study: none drawn")
    else:
        say(f"[laya-lab] blind study: {blind['graded']} of {blind['total']} graded · {blind['skipped']} skipped")
        for fault in blind["faults"]:
            say(f"  draw {fault['draw']} cannot be dealt: {fault['code']}")
    states: list[str] = []
    lines: list[str] = []
    for name in (snap.spec.golden_suite, *snap.spec.signoff_suites):
        suite, said = golden.SUITES[name], snap.fold.of_suite(name)
        cases = snap.items.golden_public[name]
        states += [held["state"] for held in lab_files.batch_standing(cases, said.labels, said.skipped).values()]
        lines += [f"  {name}", *(f"  {line}" for line in golden.batch_lines(base, suite, cases))]
    claims = review_data.signoff_standing(snap)
    states += [batch.state for batch in claims]
    lines.append(f"  {signals.SUITE}")
    lines += [
        f"    {batch.batch}: {batch.size} claims · sample {batch.agreed}/{len(batch.sample)} agreed · {batch.state.upper()}"
        for batch in claims
    ]
    say(
        f"[laya-lab] sign-offs: {states.count('accepted')} accepted, {states.count('rejected')} rejected, of {len(states)} batches"
    )
    for line in lines:
        say(line)
    return 0


def payload_of(pool: Pool, n: int, draw_id: str, seed: str, drawn_at: str, ended: str) -> dict[str, Any]:
    """The draw file over `pool`: the first `n` by hash, in that order. Pure."""
    taken: Iterable[str] = study.ordered(pool.turns, seed)[:n]
    drawn = [study.drawn_turn(key, *pool.turns[key]) for key in taken]
    return study.draw_payload(draw_id, SURFACE, seed, drawn_at, ended, len(pool.turns), pool.left_out, drawn)
