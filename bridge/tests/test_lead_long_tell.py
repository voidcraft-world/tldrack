"""A long `lead tell` arrives whole (lead/service.py § A LONG TELL IS A FILE): a tell whose marked line would
not type exactly as written is kept byte for byte in the run's private folder, and the typed line names
that file. The worker reads back the lead's very bytes, its last line included; the receipt names the
file; a restart types the pointer like any line; a tell the rack cannot keep is refused, never cut."""

import hashlib
import stat

import pytest

from lead_fakes import CLAUDE_BOX, build, launch_and_start, ok, worker_appears

from tldrack.lead import brief
from tldrack.lead.service import REFUSED_COPY_CHARS, TELL_MAX
from tldrack.lead.tells import DELIVERED, QUEUED, REFUSED, receipt_text
from tldrack.pane_typist import LINE_MAX, PaneTypist, one_line, typed_intact

DRAFT = CLAUDE_BOX.replace("\n❯", "\n❯ the operator is typing", 1)

#: A review note as a lead writes one: paragraphs, a list, a code block, several scripts, indentation, a
#: double space, and a last line with no line break after it. Exactly 3,000 characters.
_PARTS = (
    "Review of S7 — three findings, one blocker.\n\n",
    "1. `verb_tell` flattens the text:  two spaces become one.\n",
    "2. Ünïcödé survives: 日本語のメモ, русский текст, emoji 🚀✅, math ∑∫√.\n",
    "\t3. A tab-indented line stays tab-indented.\n\n",
    "```python\ndef f(x):\n    return x  # indentation is content\n```\n\n",
)
_HEAD = "".join(_PARTS)
_LAST = "FINAL LINE: merge only after the three fixes land — ✓ end."
NOTE = _HEAD + ("Filler paragraph, kept word for word. " * 200)[: 3000 - len(_HEAD) - len(_LAST) - 1] + "\n" + _LAST
assert len(NOTE) == 3000 and NOTE.endswith(_LAST) and not NOTE.endswith("\n")


@pytest.fixture
def rack(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    service.tick()  # the brief goes
    assert service.typist.pending(worker) == []
    return service, fake, lead, run_id, worker


def receipt(service, lead, tell):
    return ok(service.handle("receipt", {"tell": tell}, lead))


def worker_reads(line: str) -> bytes:
    """What the worker does with the line it was typed: open the one single-quoted path and read it."""
    note = brief.note_of(line)
    assert note is not None, line
    with open(note["path"], "rb") as handle:
        return handle.read()


def marker_len(service, run_id, source=None) -> int:
    """The marked line's length around an empty text: the overhead a tell's text shares LINE_MAX with."""
    return len(brief._marked(service.runs.run(run_id), "S1", "", source))


# ── the whole note arrives ────────────────────────────────────────────────────


def test_a_3000_character_multiline_unicode_note_reaches_the_worker_byte_for_byte(rack):
    service, fake, lead, run_id, worker = rack
    status, body = service.handle("tell", {"step": "S1", "text": NOTE, "from": "review"}, lead)
    assert status == 202 and body["outcome"] == DELIVERED
    session, line = fake.typed[-1]
    assert session == worker and typed_intact(line) and len(line) <= LINE_MAX
    assert line.startswith(f'<lead-message from="{lead}" run="{run_id}" step="S1" from="review"/> ')
    assert worker_reads(line) == NOTE.encode("utf-8"), "the lead's bytes, final line and all"
    assert "(3000 characters, " in line and "It begins: Review of S7 — three findings, one blocker." in line
    # The answer and the stored receipt both name the delivery: the file and its digest.
    digest = hashlib.sha256(NOTE.encode("utf-8")).hexdigest()
    assert body["note"] == brief.note_of(line) and body["note"]["sha256"] == digest
    stored = receipt(service, lead, body["id"])
    assert stored["receipt"]["note"] == body["note"] and stored["receipt"]["now"] == DELIVERED
    assert f"kept as a file: '{body['note']['path']}'" in stored["text"]


def test_the_note_is_private_and_kept_with_the_run(rack):
    service, fake, lead, run_id, _ = rack
    _, body = service.handle("tell", {"step": "S1", "text": NOTE}, lead)
    path = body["note"]["path"]
    folder = service.run_root / run_id / "tells"
    assert path.startswith(str(folder) + "/")
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE((folder / path.rsplit("/", 1)[1]).stat().st_mode) == 0o600
    assert [p.name for p in folder.iterdir()] == [path.rsplit("/", 1)[1]], "no temporary file is left behind"


def test_a_short_tell_is_still_typed_whole_and_names_no_file(rack):
    service, fake, lead, run_id, _ = rack
    _, body = service.handle("tell", {"step": "S1", "text": "use 410"}, lead)
    assert body["outcome"] == DELIVERED and "note" not in body
    assert fake.typed[-1][1].endswith("/> use 410")
    assert receipt(service, lead, body["id"])["receipt"]["note"] is None
    assert not (service.run_root / run_id / "tells").exists()


@pytest.mark.parametrize("text", ["two\nlines", "two  spaces", "a\ttab", " leading space", "trailing space "])
def test_whitespace_the_typist_would_change_sends_the_tell_as_a_file(rack, text):
    service, fake, lead, _, _ = rack
    _, body = service.handle("tell", {"step": "S1", "text": text}, lead)
    assert body["outcome"] == DELIVERED and worker_reads(fake.typed[-1][1]) == text.encode("utf-8")


# ── the measure is the whole marked line ──────────────────────────────────────


def test_the_exact_boundary_counts_the_marker(rack):
    service, fake, lead, run_id, _ = rack
    room = LINE_MAX - marker_len(service, run_id)
    _, fits = service.handle("tell", {"step": "S1", "text": "x" * room}, lead)
    assert "note" not in fits and len(fake.typed[-1][1]) == LINE_MAX and fake.typed[-1][1].endswith("x" * room)
    _, over = service.handle("tell", {"step": "S1", "text": "y" * (room + 1)}, lead)
    assert over["note"] and worker_reads(fake.typed[-1][1]) == b"y" * (room + 1)


def test_a_text_of_line_max_alone_no_longer_loses_its_end_to_the_marker(rack):
    service, fake, lead, _, _ = rack
    text = "z" * (LINE_MAX - 1) + "!"
    _, body = service.handle("tell", {"step": "S1", "text": text}, lead)
    assert body["note"] and worker_reads(fake.typed[-1][1]).endswith(b"!")


def test_a_from_attribute_is_marker_overhead_too(rack):
    service, fake, lead, run_id, _ = rack
    text = "w" * (LINE_MAX - marker_len(service, run_id))
    source = "plan §3"
    assert len(text) > LINE_MAX - marker_len(service, run_id, source)
    _, body = service.handle("tell", {"step": "S1", "text": text, "from": source}, lead)
    assert body["note"], "the same text fits without `from=` and not with it"
    assert worker_reads(fake.typed[-1][1]) == text.encode("utf-8")


# ── a restart, and what cannot be kept ────────────────────────────────────────


def test_a_queued_long_tell_survives_a_restart_and_arrives_whole(rack):
    service, fake, lead, run_id, worker = rack
    fake.panes[worker] = DRAFT
    _, held = service.handle("tell", {"step": "S1", "text": NOTE}, lead)
    assert held["outcome"] == QUEUED and held["note"]
    fake.panes[worker] = CLAUDE_BOX
    typist = PaneTypist(
        service.typist.db,
        capture=lambda s: fake.panes.get(s),
        clock=service._clock,
        send=lambda s, cli, text: fake.typed.append((s, text)),
    )
    restarted = type(service)(  # the CLI's door, as the fixture's service is: a lead verb carries its key
        runs=service.runs,
        inbox=service.inbox,
        typist=typist,
        gate=service.gate,
        bridge=service.bridge,
        run_root=service.run_root,
        routing_table=dict,
        clock=service._clock,
        keys=service.keys,  # the same rack.sqlite and key directory
    )
    restarted.fake = service.fake
    restarted.tick()
    session, line = fake.typed[-1]
    assert session == worker and worker_reads(line) == NOTE.encode("utf-8")
    after = receipt(restarted, lead, held["id"])["receipt"]
    assert after["now"] == DELIVERED and after["note"] == held["note"]


def test_a_note_the_rack_cannot_store_refuses_the_tell_and_types_nothing(rack):
    service, fake, lead, run_id, worker = rack
    (service.run_root / run_id).mkdir(parents=True, exist_ok=True)
    (service.run_root / run_id / "tells").write_text("a file where the folder would be", encoding="utf-8")
    typed = len(fake.typed)
    status, body = service.handle("tell", {"step": "S1", "text": NOTE}, lead)
    assert status == 503 and body["outcome"] == REFUSED and body["id"].startswith("T-")
    assert "could not keep this long tell as a file" in body["reason"] and "nor a cut copy" in body["reason"]
    assert len(fake.typed) == typed and service.typist.pending(worker) == []
    stored = receipt(service, lead, body["id"])["receipt"]
    assert stored["outcome"] == REFUSED and stored["note"] is None


def test_a_folder_a_prompt_cannot_name_refuses_the_tell(rack, tmp_path):
    service, fake, lead, _, worker = rack
    service.run_root = tmp_path / "it's $(here)"
    typed = len(fake.typed)
    status, body = service.handle("tell", {"step": "S1", "text": NOTE}, lead)
    assert status == 503 and body["outcome"] == REFUSED and "may hold only" in body["reason"]
    assert len(fake.typed) == typed and service.typist.pending(worker) == []


def test_a_note_that_is_not_text_is_refused(rack):
    service, fake, lead, _, worker = rack
    status, body = service.handle("tell", {"step": "S1", "text": "half a pair \ud800\nof lines"}, lead)
    assert status == 400 and body["outcome"] == REFUSED and "UTF-8" in body["reason"]
    assert service.typist.pending(worker) == []


def stored_text(service, tell: str) -> str:
    with service.typist.db.read() as conn:
        return conn.execute("SELECT text FROM typed_queue WHERE id = ?", (int(tell[2:]),)).fetchone()["text"]


def test_a_tell_past_the_cap_is_refused_and_its_row_keeps_only_its_start_and_length(rack):
    service, _, lead, _, _ = rack
    text = "start of it " + "x" * TELL_MAX
    status, body = service.handle("tell", {"step": "S1", "text": text}, lead)
    assert status == 413 and body["outcome"] == REFUSED and str(len(text)) in body["reason"]
    kept = stored_text(service, body["id"])
    assert kept == f"{text[:REFUSED_COPY_CHARS]}… ({len(text)} characters)" and len(kept) < 600


def test_a_long_tell_refused_inside_its_queue_transaction_keeps_a_bounded_row_too(rack):
    service, fake, lead, run_id, worker = rack
    qid = service.runs.ask(run_id, "S1", worker, "410 or 404?", blocking=True)["id"]
    ok(service.handle("tell", {"step": "S1", "text": "use 410", "question": qid}, lead))
    status, body = service.handle("tell", {"step": "S1", "text": NOTE, "question": qid}, lead)
    assert status == 409 and body["outcome"] == REFUSED, "a second answer, refused by `accept`"
    # The row holds the copy as the typist stores any line: one line (pane_typist `one_line`).
    assert stored_text(service, body["id"]) == one_line(f"{NOTE[:REFUSED_COPY_CHARS]}… (3000 characters)")


def test_a_short_refused_tell_keeps_its_whole_text(rack):
    service, fake, lead, _, worker = rack
    fake.drop(worker)
    _, body = service.handle("tell", {"step": "S1", "text": "use 410"}, lead)
    assert body["outcome"] == REFUSED and stored_text(service, body["id"]) == "use 410"


def test_a_receipt_reads_the_note_only_from_a_line_the_rack_wrote():
    lead_line = '<lead-message from="l" run="R" step="S1"/> use 410'
    assert brief.note_of(lead_line) is None
    receipt = {"id": "T-3", "step_id": "S1", "outcome": DELIVERED, "reason": None, "now": DELIVERED, "dropped": None}
    assert "kept as a file" not in receipt_text({**receipt, "note": None})
