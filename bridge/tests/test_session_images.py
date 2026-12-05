"""Which picture is `[Image #N]`: the folds, the tailing index, the drafts, and both routes over real HTTP.

No tmux runs: `live` stands in for the tmux listing, and a hook binds each session to its record.
"""

from __future__ import annotations

import base64
import copy
import json
import subprocess
import threading
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tldrack import main as main_module
from tldrack import session_images
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.session_images import SessionImages, Source, claude_images, codex_images
from tldrack.session_records import SessionRecordStore

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=")
JPEG = b"\xff\xd8\xff\xe0" + b"jpeg-bytes-for-a-test"
GIF = b"GIF89a" + b"gif-bytes-for-a-test"
CLAUDE_ID = "aaaaaaaa-0000-4000-8000-000000000001"
CODEX_ID = "bbbbbbbb-0000-4000-8000-000000000002"


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def image_block(data: bytes) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64(data)}}


def claude_entry(pictures: list[bytes], ids: object = None, text: str = "look", **extra) -> dict:
    """One Claude Code prompt as its transcript holds it: the text, then each picture."""
    entry = {
        "type": "user",
        "isSidechain": False,
        "timestamp": "2026-12-04T10:00:00.000Z",
        "message": {"role": "user", "content": [{"type": "text", "text": text}, *map(image_block, pictures)]},
        **extra,
    }
    if ids is not None:
        entry["imagePasteIds"] = ids
    return entry


def codex_entry(pictures: list[tuple[int | None, bytes]], role: str = "user") -> dict:
    """One Codex prompt as its rollout holds it: each picture between its opener and `</image>`."""
    content: list[dict] = []
    for number, data in pictures:
        if number is not None:
            content.append({"type": "input_text", "text": f"<image name=[Image #{number}]>"})
        content.append({"type": "input_image", "image_url": f"data:image/png;base64,{b64(data)}", "detail": "original"})
        content.append({"type": "input_text", "text": "</image>"})
    content.append({"type": "input_text", "text": "what is [Image #1]?"})
    return {
        "timestamp": "2026-12-04T10:00:05.000Z",
        "type": "response_item",
        "payload": {"type": "message", "role": role, "content": content},
    }


def write_lines(path: Path, *entries: dict, tail: str = "", mode: str = "w") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode) as handle:
        handle.write("".join(json.dumps(entry, separators=(",", ":")) + "\n" for entry in entries) + tail)


class Clock:
    def __init__(self, now: float = 1_796_400_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


# ── the folds ───────────────────────────────────────────────────────────────


def test_a_claude_prompt_pairs_each_picture_with_the_number_the_cli_gave_it():
    assert claude_images(claude_entry([PNG, JPEG], ids=[6, 7])) == [(6, b64(PNG)), (7, b64(JPEG))]
    older_cli = claude_entry([PNG, JPEG], text="[Image #2] and [Image #3], [Image #2] again")
    assert claude_images(older_cli) == [(2, b64(PNG)), (3, b64(JPEG))], "numbered from the text; a repeat is one picture"
    for unpaired in (claude_entry([PNG, JPEG], ids=[1]), claude_entry([PNG], ids=[True]), claude_entry([PNG], ids=[0])):
        assert [number for number, _ in claude_images(unpaired)] == [None] * len(claude_images(unpaired))
        assert claude_images(unpaired), "a picture with no usable number is still listed"


def test_only_the_operators_own_pictures_are_read_from_a_claude_transcript():
    tool_result = {
        "type": "user",
        "message": {"content": [{"type": "tool_result", "content": [image_block(PNG)]}]},
    }
    assert claude_images(tool_result) == [], "a tool's screenshot is not the operator's"
    assert claude_images(claude_entry([PNG], ids=[1], isSidechain=True)) == [], "nor a subagent's prompt"
    assert claude_images({**claude_entry([PNG], ids=[1]), "type": "assistant"}) == []
    assert claude_images({"type": "user", "message": "plain text"}) == []
    assert claude_images({"type": "user", "message": {"content": "plain text"}}) == []
    odd = {"type": "user", "message": {"content": ["text", {"type": "image", "source": {"type": "url", "url": "x"}}]}}
    assert claude_images(odd) == [], "only an inline picture has bytes to show"


def test_a_codex_prompt_pairs_each_picture_with_the_opener_before_it():
    assert codex_images(codex_entry([(1, PNG), (2, JPEG)])) == [(1, b64(PNG)), (2, b64(JPEG))]
    assert codex_images(codex_entry([(None, PNG)])) == [(None, b64(PNG))], "no opener: listed without a number"
    carried = codex_entry([(4, PNG), (None, JPEG)])
    assert codex_images(carried) == [(4, b64(PNG)), (None, b64(JPEG))], "an opener names one picture, not the next"
    assert codex_images(codex_entry([(1, PNG)], role="assistant")) == []
    assert codex_images({"type": "event_msg", "payload": {"type": "message", "role": "user", "content": []}}) == []
    assert codex_images({"type": "response_item", "payload": "text"}) == []
    assert codex_images({"type": "response_item", "payload": {"type": "message", "role": "user", "content": "text"}}) == []
    remote = {"type": "input_image", "image_url": "https://example.test/picture.png"}
    odd = {"type": "response_item", "payload": {"type": "message", "role": "user", "content": ["text", remote]}}
    assert codex_images(odd) == [], "a picture that is an address has no bytes here"


# ── the index ───────────────────────────────────────────────────────────────


def listed(images: SessionImages, source: Source, session: str = "vc-1") -> list[tuple[int | None, str, int]]:
    return [(image["n"], image["media_type"], image["bytes"]) for image in images.listing(session, source)["images"]]


def test_a_record_is_tailed_and_each_picture_is_served_from_its_one_line(tmp_path):
    path = tmp_path / "t.jsonl"
    source, images = Source("claude", str(path)), SessionImages()
    write_lines(path, {"type": "assistant", "message": {}}, claude_entry([PNG, JPEG], ids=[1, 2]))
    assert listed(images, source) == [(1, "image/png", len(PNG)), (2, "image/jpeg", len(JPEG))]
    first = images.listing("vc-1", source)
    assert first["more"] is False and first["drafts"] == []
    assert first["images"][0]["at"] == pytest.approx(1796378400.0) and set(first["images"][0]) == {
        "id",
        "n",
        "media_type",
        "bytes",
        "at",
    }

    write_lines(path, claude_entry([GIF], ids=[3]), tail='{"type":"user","message":{"content":[{"type":"image"', mode="a")
    again = images.listing("vc-1", source)
    assert [image["n"] for image in again["images"]] == [1, 2, 3], "only the new lines were read: nothing is listed twice"
    assert again["images"][:2] == first["images"] and again["more"] is True, "the uncommitted line is still to read"

    by_number = {image["n"]: image["id"] for image in again["images"]}
    assert images.read("vc-1", by_number[1], source) == (PNG, "image/png")
    assert images.read("vc-1", by_number[2], source) == (JPEG, "image/jpeg"), "the type the bytes have, not the record's claim"
    assert images.read("vc-1", by_number[3], source) == (GIF, "image/gif")
    assert SessionImages().read("vc-1", by_number[3], source) == (GIF, "image/gif"), "asked before any listing: read first"
    for unknown in ("0" * 24, "not-an-id", "", "draft-" + "0" * 16):
        assert images.read("vc-1", unknown, source) is None
    assert images.read("vc-1", by_number[1], None) is None and images.listing("vc-1", None)["images"] == []


def test_a_codex_rollout_is_read_the_same_way(tmp_path):
    path = tmp_path / "rollout.jsonl"
    source, images = Source("codex", str(path)), SessionImages()
    write_lines(path, {"type": "turn_context", "payload": {}}, codex_entry([(1, PNG)]), codex_entry([(1, JPEG)]))
    assert listed(images, source) == [(1, "image/png", len(PNG)), (1, "image/jpeg", len(JPEG))], "numbers restart per prompt"
    first, second = images.listing("vc-1", source)["images"]
    assert first["id"] != second["id"]
    assert images.read("vc-1", second["id"], source) == (JPEG, "image/jpeg")


def test_what_is_not_a_picture_is_never_listed(tmp_path):
    path = tmp_path / "t.jsonl"
    source, images = Source("claude", str(path)), SessionImages()
    svg = claude_entry([b"<svg onload=alert(1)>"], ids=[1])
    tiny = claude_entry([b"\x89PNG"], ids=[2])
    path.write_text(json.dumps(svg) + "\n" + json.dumps(tiny) + "\n" + '{"type":"image" broken\n' + "[1,2]\n")
    assert listed(images, source) == []


def test_one_pass_reads_a_bounded_amount_and_says_there_is_more(tmp_path, monkeypatch):
    path = tmp_path / "t.jsonl"
    source, images = Source("claude", str(path)), SessionImages()
    write_lines(path, *(claude_entry([PNG], ids=[number]) for number in range(1, 6)))
    monkeypatch.setattr(session_images, "SCAN_PASS_BYTES", path.stat().st_size // 5 + 1)
    numbers: list[list[int]] = []
    while True:
        answer = images.listing("vc-1", source)
        numbers.append([image["n"] for image in answer["images"]])
        if not answer["more"]:
            break
    assert numbers[0] == [1, 2] and numbers[-1] == [1, 2, 3, 4, 5] and len(numbers) == 3


def test_a_line_too_long_to_hold_is_walked_past(tmp_path, monkeypatch):
    path = tmp_path / "t.jsonl"
    source, images = Source("claude", str(path)), SessionImages()
    huge = claude_entry([PNG], ids=[1], text="x" * 5000)
    write_lines(path, huge, claude_entry([PNG], ids=[2]))
    monkeypatch.setattr(session_images, "LINE_MAX_BYTES", 1024)
    assert [image["n"] for image in images.listing("vc-1", source)["images"]] == [2]

    write_lines(path, tail=json.dumps(huge), mode="a")  # its writer is still on this one
    waiting = images.listing("vc-1", source)
    assert [image["n"] for image in waiting["images"]] == [2] and waiting["more"] is True
    write_lines(path, claude_entry([PNG], ids=[3]), tail="", mode="a")  # which ends that line and adds one
    assert [image["n"] for image in images.listing("vc-1", source)["images"]] == [2], "the long line swallowed its neighbour"
    write_lines(path, claude_entry([PNG], ids=[4]), mode="a")
    done = images.listing("vc-1", source)
    assert [image["n"] for image in done["images"]] == [2, 4] and done["more"] is False


def test_a_record_rewritten_shorter_is_read_again_from_the_top_and_the_newest_pictures_are_kept(tmp_path, monkeypatch):
    path = tmp_path / "t.jsonl"
    source, images = Source("claude", str(path)), SessionImages()
    write_lines(path, *(claude_entry([PNG], ids=[number]) for number in (1, 2, 3)))
    assert [image["n"] for image in images.listing("vc-1", source)["images"]] == [1, 2, 3]
    write_lines(path, claude_entry([JPEG], ids=[9]))
    assert listed(images, source) == [(9, "image/jpeg", len(JPEG))], "every kept position named the old file"

    monkeypatch.setattr(session_images, "MAX_IMAGES", 2)
    write_lines(path, *(claude_entry([PNG], ids=[number]) for number in range(10, 14)), mode="a")
    assert [image["n"] for image in images.listing("vc-1", source)["images"]] == [12, 13]


def test_a_rewritten_or_missing_record_never_serves_another_picture(tmp_path):
    path = tmp_path / "t.jsonl"
    source, images = Source("claude", str(path)), SessionImages()
    write_lines(path, claude_entry([PNG], ids=[1]))
    (image,) = images.listing("vc-1", source)["images"]
    size = path.stat().st_size

    write_lines(path, claude_entry([PNG[:-4] + b"\x00\x00\x00\x01"], ids=[1]))
    assert path.stat().st_size == size, "the same length, so the cursor sees no change"
    assert images.read("vc-1", image["id"], source) is None, "the id named the bytes that were there"

    write_lines(path, {"type": "user", "message": {"content": "x" * (size - 47)}})
    assert images.read("vc-1", image["id"], source) is None, "that line holds no picture now"
    path.write_text("{" * size)
    assert images.read("vc-1", image["id"], source) is None, "nor is it a record at all"

    path.unlink()
    assert images.read("vc-1", image["id"], source) is None
    assert [kept["id"] for kept in images.listing("vc-1", source)["images"]] == [image["id"]], (
        "an unreadable file keeps the last reading"
    )


def test_bytes_are_checked_again_on_the_way_out(tmp_path):
    path = tmp_path / "t.jsonl"
    source, images = Source("claude", str(path)), SessionImages()
    entry = claude_entry([PNG], ids=[1])
    entry["message"]["content"][1]["source"]["data"] = b64(PNG) + "!!!!"  # a picture's head, then not base64
    write_lines(path, entry)
    (image,) = images.listing("vc-1", source)["images"]
    assert images.read("vc-1", image["id"], source) is None
    assert session_images.checked_image(b"<svg>") is None and session_images.checked_image(PNG) == (PNG, "image/png")


def test_another_conversation_in_the_session_starts_its_own_index(tmp_path):
    images = SessionImages()
    write_lines(tmp_path / "a.jsonl", claude_entry([PNG], ids=[1]))
    write_lines(tmp_path / "b.jsonl", claude_entry([JPEG], ids=[1]), claude_entry([GIF], ids=[2]))
    assert listed(images, Source("claude", str(tmp_path / "a.jsonl"))) == [(1, "image/png", len(PNG))]
    assert [n for n, _, _ in listed(images, Source("claude", str(tmp_path / "b.jsonl")))] == [1, 2]


# ── drafts ──────────────────────────────────────────────────────────────────


def upload(tmp_path: Path, name: str, data: bytes = PNG) -> str:
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def test_an_upload_is_a_draft_until_its_prompt_is_sent(tmp_path):
    clock = Clock()
    images, source = SessionImages(clock=clock), Source("claude", str(tmp_path / "t.jsonl"))
    write_lines(tmp_path / "t.jsonl", claude_entry([JPEG], ids=[1]))  # sent long before (10:00 that day)
    assert images.note_draft("vc-1", upload(tmp_path, "not-a-picture.png", b"#!/bin/sh")) is None
    assert images.note_draft("vc-1", str(tmp_path / "missing.png")) is None
    draft = images.note_draft("vc-1", upload(tmp_path, "a.png"))
    assert session_images.DRAFT_ID.fullmatch(draft)
    answer = images.listing("vc-1", source)
    assert answer["drafts"] == [{"id": draft, "media_type": "image/png", "bytes": len(PNG), "at": clock.now}]
    assert [image["n"] for image in answer["images"]] == [1], "an older sent picture retires nothing"
    assert images.read("vc-1", draft, None) == (PNG, "image/png"), "a draft needs no record"
    assert images.read("other", draft, None) is None, "and belongs to its own session"

    assert images.clear_drafts("vc-1") is True and images.clear_drafts("vc-1") is False
    assert images.listing("vc-1", source)["drafts"] == [] and images.read("vc-1", draft, None) is None


def test_a_draft_goes_when_a_newer_picture_lands_when_its_file_goes_and_with_age(tmp_path, monkeypatch):
    clock = Clock(1_796_300_000.0)  # before the record's 10:00 entry
    images, source = SessionImages(clock=clock), Source("claude", str(tmp_path / "t.jsonl"))
    images.note_draft("vc-1", upload(tmp_path, "a.png"))
    assert len(images.listing("vc-1", source)["drafts"]) == 1
    write_lines(tmp_path / "t.jsonl", claude_entry([PNG], ids=[1]))
    assert images.listing("vc-1", source)["drafts"] == [], "its prompt was sent: the record holds a newer picture"

    clock.now = 1_796_500_000.0
    kept = images.note_draft("vc-1", upload(tmp_path, "b.png"))
    gone = images.note_draft("vc-1", upload(tmp_path, "c.png"))
    (tmp_path / "c.png").unlink()
    assert [draft["id"] for draft in images.listing("vc-1", source)["drafts"]] == [kept]
    assert images.read("vc-1", gone, None) is None
    clock.now += session_images.DRAFT_MAX_AGE_SECONDS + 1
    assert images.listing("vc-1", source)["drafts"] == []

    monkeypatch.setattr(session_images, "MAX_IMAGE_BYTES", len(PNG) - 1)
    assert images.note_draft("vc-1", upload(tmp_path, "big.png")) is None, "larger than an upload can be"


def test_drafts_are_bounded_per_session_and_across_sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(session_images, "MAX_DRAFTS", 2)
    monkeypatch.setattr(session_images, "MAX_DRAFT_SESSIONS", 2)
    images, path = SessionImages(), upload(tmp_path, "a.png")
    ids = [images.note_draft("vc-1", path) for _ in range(3)]
    assert [draft["id"] for draft in images.listing("vc-1", None)["drafts"]] == ids[1:]
    images.note_draft("vc-2", path)
    images.note_draft("vc-3", path)
    assert images.listing("vc-1", None)["drafts"] == [], "the session that drafted longest ago made room"
    assert len(images.listing("vc-2", None)["drafts"]) == len(images.listing("vc-3", None)["drafts"]) == 1


def test_a_rename_moves_everything_and_an_end_drops_it(tmp_path):
    images, source = SessionImages(), Source("claude", str(tmp_path / "t.jsonl"))
    write_lines(tmp_path / "t.jsonl", claude_entry([PNG], ids=[1], timestamp="2020-01-01T00:00:00Z"))
    draft = images.note_draft("old", upload(tmp_path, "a.png"))
    (image,) = images.listing("old", source)["images"]
    images.rename("old", "new")
    images.rename("absent", "elsewhere")
    assert images.listing("old", None) == {"images": [], "drafts": [], "more": False}
    assert images.read("new", draft, None) == (PNG, "image/png")
    assert [kept["id"] for kept in images.listing("new", source)["images"]] == [image["id"]]
    images.forget("new")
    assert images.read("new", draft, None) is None and images.listing("new", None)["drafts"] == []


# ── which record a session writes ───────────────────────────────────────────


class FakeProfiles:
    """The three questions `SessionImages.source` asks a ProfileRegistry."""

    def __init__(self, kinds: dict[str, tuple[str, str | None]]) -> None:
        self.kinds = kinds

    def get(self, profile: object) -> object:
        return self.kinds.get(profile) if isinstance(profile, str) else None

    def kind_of(self, profile: str) -> str:
        return self.kinds[profile][0]

    def describe(self, profile: str) -> dict:
        return {"config_dir": self.kinds[profile][1]}


def test_the_record_is_the_bound_transcript_else_the_conversation_the_session_record_names(tmp_path, monkeypatch):
    claude_root, codex_root = tmp_path / "claude", tmp_path / "codex"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_root))
    transcript = claude_root / "projects" / "p" / f"{CLAUDE_ID}.jsonl"
    rollout = codex_root / "sessions" / "2026" / "12" / "04" / f"rollout-2026-12-04T10-00-00-{CODEX_ID}.jsonl"
    write_lines(transcript, claude_entry([PNG], ids=[1]))
    write_lines(rollout, codex_entry([(1, PNG)]))
    profiles = FakeProfiles({"one": ("claude", str(claude_root)), "cx": ("codex", str(codex_root)), "sh": ("shell", None)})
    clock = Clock()
    images = SessionImages(clock=clock)

    assert images.source("vc-1", "/bound/t.jsonl", None, None) == Source("claude", "/bound/t.jsonl")
    assert images.source("vc-1", None, None, profiles) is None
    assert images.source("vc-1", None, {"agent_session_id": CLAUDE_ID, "profile": "one"}, None) is None
    for record in (
        {"agent_session_id": None, "profile": "one"},
        {"agent_session_id": CLAUDE_ID, "profile": None},
        {"agent_session_id": CLAUDE_ID, "profile": "unknown"},
        {"agent_session_id": CLAUDE_ID, "profile": "sh"},
    ):
        assert images.source("vc-1", None, record, profiles) is None

    claude_record = {"agent_session_id": CLAUDE_ID, "profile": "one"}
    assert images.source("vc-1", None, claude_record, profiles) == Source("claude", str(transcript.resolve()))
    codex_record = {"agent_session_id": CODEX_ID, "profile": "cx"}
    assert images.source("vc-2", None, codex_record, profiles) == Source("codex", str(rollout.resolve()))

    finds: list[str] = []
    real_find = session_images.find_source

    def counted(kind, conversation, config_dir):
        finds.append(conversation)
        return real_find(kind, conversation, config_dir)

    monkeypatch.setattr(session_images, "find_source", counted)
    assert images.source("vc-2", None, codex_record, profiles) == Source("codex", str(rollout.resolve()))
    assert finds == [], "found once per conversation: a poll walks no directory"
    rollout.unlink()
    assert images.source("vc-2", None, codex_record, profiles) is None and finds == [CODEX_ID]
    assert images.source("vc-2", None, codex_record, profiles) is None and finds == [CODEX_ID], "not looked for on every poll"
    write_lines(rollout, codex_entry([(1, PNG)]))
    clock.now += session_images.FIND_AGAIN_SECONDS
    assert images.source("vc-2", None, codex_record, profiles) == Source("codex", str(rollout.resolve()))
    assert images.source("vc-2", None, claude_record, profiles) == Source("claude", str(transcript.resolve())), (
        "another conversation"
    )


def test_a_record_outside_its_clis_fence_is_never_a_source(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    write_lines(elsewhere / "projects" / "p" / f"{CLAUDE_ID}.jsonl", claude_entry([PNG], ids=[1]))
    assert session_images.find_source("claude", CLAUDE_ID, str(elsewhere)) is None, "not under a configured Claude root"

    outside = tmp_path / "outside"
    write_lines(outside / "2026" / "12" / "04" / f"rollout-x-{CODEX_ID}.jsonl", codex_entry([(1, PNG)]))
    (tmp_path / "codex").mkdir()
    (tmp_path / "codex" / "sessions").symlink_to(outside, target_is_directory=True)
    assert session_images.find_source("codex", CODEX_ID, str(tmp_path / "codex")) is None, "a link cannot widen the root"
    assert session_images.find_source("codex", CODEX_ID, str(tmp_path / "nowhere")) is None


# ── the routes ──────────────────────────────────────────────────────────────


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    """A real handler on a real port: two live sessions, one Claude and one Codex, and no tmux."""
    claude_root, codex_root = tmp_path / "claude", tmp_path / "codex"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_root))
    monkeypatch.setattr("tldrack.images.tempfile.tempdir", str(tmp_path))
    live = {
        "vc-1": {"title": None, "attached": False, "cwd": str(tmp_path), "profile": "one"},
        "vc-2": {"title": None, "attached": False, "cwd": str(tmp_path), "profile": "cx"},
    }
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(live))
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, "", ""))
    registry = ProfileRegistry(
        [Profile("one", "ONE", "claude", str(claude_root), True), Profile("cx", "CX", "codex", str(codex_root), True)],
        "one",
        home=tmp_path,
        source="file",
        which=lambda name: f"/usr/bin/{name}",
    )
    # Bound first: the handler's own pages are the ones on its status port, which it must be told.
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    httpd.RequestHandlerClass = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0, "status_port": httpd.server_address[1]},
        control=ShutdownControl("status-only"),
        profiles=registry,
        records=SessionRecordStore(tmp_path / "records.json"),
    )
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], claude_root, codex_root
    httpd.shutdown()
    httpd.server_close()


def call(port: int, method: str, path: str, body: object = None, headers: dict | None = None):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(
        method,
        path,
        body=json.dumps(body) if body is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    return response, raw


def images_of(port: int, session: str) -> dict:
    response, raw = call(port, "GET", f"/session-images?session={session}")
    assert response.status == 200 and response.getheader("Cache-Control") == "no-store"
    return json.loads(raw)


def test_the_routes_list_and_serve_a_claude_sessions_pictures(bridge):
    port, claude_root, _ = bridge
    transcript = claude_root / "projects" / "p" / f"{CLAUDE_ID}.jsonl"
    write_lines(transcript, claude_entry([PNG, JPEG], ids=[1, 2]))
    assert images_of(port, "vc-1") == {"session": "vc-1", "images": [], "drafts": [], "more": False}, "no record bound yet"
    hook = {"transcript_path": str(transcript), "session_id": CLAUDE_ID}
    assert call(port, "POST", "/hook?event=Stop&session=vc-1", hook)[0].status == 200
    answer = images_of(port, "vc-1")
    assert [(image["n"], image["media_type"]) for image in answer["images"]] == [(1, "image/png"), (2, "image/jpeg")]

    response, raw = call(port, "GET", f"/session-images/file?session=vc-1&id={answer['images'][1]['id']}")
    assert (response.status, raw, response.getheader("Content-Type")) == (200, JPEG, "image/jpeg")
    assert response.getheader("Cache-Control") == "private, max-age=31536000, immutable"
    assert response.getheader("X-Content-Type-Options") == "nosniff"
    assert response.getheader("Cross-Origin-Resource-Policy") == "same-origin"
    assert "frame-ancestors" in response.getheader("Content-Security-Policy")

    assert call(port, "GET", "/session-images/file?session=vc-1&id=" + "0" * 24)[0].status == 404
    assert call(port, "GET", "/session-images/file?session=vc-1")[0].status == 404
    for path in ("/session-images?session=bad%20name", "/session-images", "/session-images/file?session=..&id=x"):
        assert call(port, "GET", path)[0].status == 400


def test_another_sites_page_reads_neither_route_and_the_bridges_own_page_reads_both(bridge, monkeypatch):
    port, _, _ = bridge
    for site in ("cross-site", "same-site"):
        for path in ("/session-images?session=vc-1", "/session-images/file?session=vc-1&id=" + "0" * 24):
            assert call(port, "GET", path, headers={"Sec-Fetch-Site": site})[0].status == 403, "an <img> on another site"
    assert call(port, "GET", "/session-images?session=vc-1", headers={"Origin": "https://evil.example"})[0].status == 403
    assert call(port, "GET", "/session-images?session=vc-1", headers={"Host": "rebind.evil.example"})[0].status == 403
    for site in ("same-origin", "none"):
        assert call(port, "GET", "/session-images?session=vc-1", headers={"Sec-Fetch-Site": site})[0].status == 200
    # Behind a proxy the page's read names no origin the bridge can infer (own_page.py): it still passes here.
    monkeypatch.setenv("VOIDCRAFT_BRIDGE_ALLOWED_HOSTS", "mac.tail.example")
    proxied = {"Sec-Fetch-Site": "same-origin", "Host": "mac.tail.example"}
    assert call(port, "GET", "/session-images?session=vc-1", headers=proxied)[0].status == 200
    assert call(port, "GET", "/session-images?session=vc-1", headers={**proxied, "Sec-Fetch-Site": "cross-site"})[0].status == 403


def test_a_codex_session_is_found_through_its_session_record(bridge):
    port, _, codex_root = bridge
    rollout = codex_root / "sessions" / "2026" / "12" / "04" / f"rollout-2026-12-04T10-00-00-{CODEX_ID}.jsonl"
    write_lines(rollout, codex_entry([(1, GIF)]))
    assert call(port, "GET", "/snapshot")[0].status == 200  # the pass that records each live session
    hook = {"transcript_path": str(rollout), "session_id": CODEX_ID}
    assert call(port, "POST", "/hook?event=Stop&session=vc-2", hook)[0].status == 200
    (image,) = images_of(port, "vc-2")["images"]
    assert (image["n"], image["media_type"]) == (1, "image/gif")
    response, raw = call(port, "GET", f"/session-images/file?session=vc-2&id={image['id']}")
    assert (response.status, raw) == (200, GIF)


def test_an_upload_that_names_its_session_is_a_draft_until_that_session_is_prompted(bridge):
    port, _, _ = bridge
    data = b64(PNG)
    assert call(port, "POST", "/images", {"data": data})[0].status == 201
    assert call(port, "POST", "/images", {"data": data, "session": "bad name"})[0].status == 201
    assert call(port, "POST", "/images", {"data": data, "session": 7})[0].status == 201
    assert images_of(port, "vc-1")["drafts"] == [], "an upload that names no session is nobody's draft"
    response, raw = call(port, "POST", "/images", {"data": data, "session": "vc-1"})
    assert response.status == 201 and set(json.loads(raw)) == {"path", "paste"}
    (draft,) = images_of(port, "vc-1")["drafts"]
    assert draft["media_type"] == "image/png" and images_of(port, "vc-2")["drafts"] == []

    response, raw = call(port, "GET", f"/session-images/file?session=vc-1&id={draft['id']}")
    assert (response.status, raw, response.getheader("Cache-Control")) == (200, PNG, "no-store")
    assert call(port, "GET", f"/session-images/file?session=vc-2&id={draft['id']}")[0].status == 404

    assert call(port, "POST", "/hook?event=UserPromptSubmit&session=vc-1", {"prompt": "what is this?"})[0].status == 200
    assert images_of(port, "vc-1")["drafts"] == [], "sent with that prompt, or taken out of it"


def test_a_rename_carries_the_drafts_and_a_kill_drops_them(bridge):
    port, _, _ = bridge
    assert call(port, "POST", "/images", {"data": b64(PNG), "session": "vc-1"})[0].status == 201
    response, raw = call(port, "POST", "/rename-session", {"session": "vc-1", "name": "screens"})
    assert response.status == 200, raw
    assert images_of(port, "vc-1")["drafts"] == [] and len(images_of(port, "screens")["drafts"]) == 1
    response, raw = call(port, "POST", "/kill-session?session=screens")
    assert response.status == 200, raw
    assert images_of(port, "screens")["drafts"] == []
