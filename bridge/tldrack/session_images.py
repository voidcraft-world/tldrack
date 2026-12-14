"""Which picture is `[Image #3]`: the images an operator put in a session's prompts.

An agent CLI draws a pasted image as the text `[Image #N]` and nothing more: a terminal has no
pixels. The picture and its number are both on disk, in the conversation's own record:

- Claude Code: a `user` entry whose `message.content` holds the `image` blocks, and whose
  `imagePasteIds` names each block's N, in order. The numbers run across the whole conversation.
- Codex: a user `response_item` whose `input_image` follows the `input_text` that names it,
  `<image name=[Image #N]>`. The numbers start again in every message.

So the pairing is read, never guessed, and it covers a picture that reached the CLI by any road,
not only the rack's own upload (`images.py`). `GET /session-images` lists a session's pictures and
`GET /session-images/file` serves one (`main.py`); the canvas pane draws them.

── WHAT A READ COSTS ──────────────────────────────────────────────────────────
A record with pictures in it is megabytes a line, and it is polled. So the file is tailed from a
byte offset like every other transcript read here, a line is parsed only when it holds an image
marker, and what is kept per picture is a POSITION (the line's offset and length), never its
bytes: serving one reads that single line again. One pass reads at most `SCAN_PASS_BYTES`, and
the answer says `more` when the file has not been read to its end, so the first look at a huge
record never holds a request thread. A line longer than `LINE_MAX_BYTES` is walked past unparsed.

── WHAT IS SERVED ─────────────────────────────────────────────────────────────
Only a picture this module indexed, by an id it minted: a hash of the picture's position and its
bytes, so an id names one picture for good and a rewritten file answers 404, never another
picture. The bytes are checked by signature again on the way out (`images.image_extension`), and
the type sent is the one the bytes have, never the one the record claims. The file read is the
session's own record, found by the bridge (`SessionImages.source`), never a path from a request.

── A DRAFT ────────────────────────────────────────────────────────────────────
A picture is in the record only once its prompt is sent. Before that the rack's upload is the one
place that holds it, so `POST /images` names its session and the picture is listed as a draft,
with no number: the CLI gives it one, and a guess would be wrong whenever a picture arrived
another way. A draft goes when its session submits a prompt (it was sent, or the operator took
it out), when a newer picture lands in the record, when its file is gone, or after
`DRAFT_MAX_AGE_SECONDS`. In memory only: a draft the bridge forgot is one thumbnail fewer.

── A DRAFT TAKEN OUT ──────────────────────────────────────────────────────────
A picture the operator pasted and then deleted from the prompt is no draft, and no hook says so:
its thumbnail stayed until the next prompt, over an empty input (2026-12-13). What says so is the
pane. Claude Code draws a draft picture as `[Image #N]` in its input, one backspace takes the whole
mark out, an undo puts it back, and a number is never given twice: delete #2 and the next paste is
#3 (measured on 2.1.346). So a draft is PAIRED with the mark drawn for it, and listed only while
that mark is on the pane (`Prompt`, read by `SessionImages`' `look`, which the bridge points at
tmux; asked only while the session holds a draft).

- The pairing is read off the pane, and the one thing assumed is that marks come in the order of
  the uploads. An upload looks at the pane BEFORE the page pastes, so every number known then is
  not its own: its mark is at least one above them all (`least`). A mark nobody has goes to the
  newest unpaired draft whose `least` it reaches (`pair`), which is what tells a second paste from
  a first one that was deleted before anyone looked.
- A mark is looked for on the whole pane, not only in the input, so a prompt queued behind a
  running turn still holds its pictures wherever the CLI draws it. A number the record already
  holds is never a draft's: that is a sent picture still on screen, or one the operator typed to
  point at it.
- Taken out is a reading, never a deletion: a paired draft that is not on the pane is not listed,
  and is listed again when an undo brings its mark back. A draft that never got a mark is dropped
  for good once the paste has had `DRAFT_SETTLE_SECONDS` to be drawn.
- When the pane cannot say, the draft stays listed: no input box on screen (a dialog, a menu), a
  box scrolled past its start (a mark above the fold is not on the pane), or a CLI nobody measured
  (`PROMPT_READERS`: Codex starts its numbers again in every prompt, and what its composer draws
  for a deleted picture is not measured). A path the CLI left as text counts as its picture too.

Only the operator's own pictures: a subagent's entry and a tool result's image are never listed.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, BinaryIO

from tldrack.codex_rollout import fenced_rollout
from tldrack.images import MAX_IMAGE_BYTES, image_extension
from tldrack.pane_typist import input_box, plain
from tldrack.restore import find_transcript
from tldrack.transcript import entry_epoch, json_object, normalize_transcript_path

#: The newest pictures kept per session, and drafts per session; sessions holding a draft.
MAX_IMAGES = 64
MAX_DRAFTS = 12
MAX_DRAFT_SESSIONS = 64
DRAFT_MAX_AGE_SECONDS = 6 * 3600.0
#: How long a paste may take to be drawn as its mark: the page pastes after the upload answers, and
#: the CLI reads the file before it draws anything.
DRAFT_SETTLE_SECONDS = 5.0
#: One prompt can carry several pictures of `images.MAX_IMAGE_BYTES` each, as base64.
LINE_MAX_BYTES = 64 * 1024 * 1024
SCAN_PASS_BYTES = 64 * 1024 * 1024
#: A session with no record on disk yet is looked for again this often, not on every poll.
FIND_AGAIN_SECONDS = 10.0
IMAGE_ID = re.compile(r"[a-f0-9]{24}")
DRAFT_ID = re.compile(r"draft-[a-f0-9]{16}")
MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
#: What a line must hold to be parsed at all, per CLI.
MARKERS = {"claude": (b'"type":"image"', b'"type": "image"'), "codex": (b'"input_image"',)}
_CLAUDE_MARK = re.compile(r"\[Image #(\d{1,4})\]")
_CODEX_OPENER = re.compile(r"<image name=\[Image #(\d{1,4})\]")
_DATA_URL = re.compile(r"data:image/[a-z0-9.+-]{1,20};base64,")
#: A mark as a pane draws it: the input wraps at the space when the pane is narrow.
_PANE_MARK = re.compile(r"\[Image\s+#(\d{1,4})\]")

#: One picture as a record holds it: the CLI's number (None when it gave none) and the base64 text.
Found = tuple[int | None, str]


@dataclass(frozen=True)
class Source:
    """A session's record, already held to its fence: `kind` is the CLI that wrote it."""

    kind: str
    path: str


def claude_images(entry: dict) -> list[Found]:
    """The pictures the operator put in one Claude Code prompt, numbered. Pure."""
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if entry.get("type") != "user" or entry.get("isSidechain") or not isinstance(content, list):
        return []
    blocks = [block for block in content if isinstance(block, dict)]
    sources = [block.get("source") for block in blocks if block.get("type") == "image"]
    datas = [
        source["data"]
        for source in sources
        if isinstance(source, dict) and source.get("type") == "base64" and isinstance(source.get("data"), str)
    ]
    ids = entry.get("imagePasteIds")
    if not isinstance(ids, list) or not all(type(number) is int and 0 < number < 10_000 for number in ids):
        # An older CLI names them only in the prompt's text; a mention said twice is one picture.
        text = "\n".join(block["text"] for block in blocks if block.get("type") == "text" and isinstance(block.get("text"), str))
        ids = list(dict.fromkeys(int(number) for number in _CLAUDE_MARK.findall(text)))
    numbers: list[int | None] = list(ids) if len(ids) == len(datas) else [None] * len(datas)
    return list(zip(numbers, datas))


def codex_images(entry: dict) -> list[Found]:
    """The pictures the operator put in one Codex prompt, numbered. Pure."""
    payload = entry.get("payload")
    if entry.get("type") != "response_item" or not isinstance(payload, dict):
        return []
    content = payload.get("content")
    if payload.get("type") != "message" or payload.get("role") != "user" or not isinstance(content, list):
        return []
    found: list[Found] = []
    number: int | None = None
    for block in content:
        if not isinstance(block, dict):
            continue
        text, url = block.get("text"), block.get("image_url")
        if block.get("type") == "input_text" and isinstance(text, str):
            openers = _CODEX_OPENER.findall(text)
            number = int(openers[-1]) if openers else None
        elif block.get("type") == "input_image" and isinstance(url, str):
            prefix = _DATA_URL.match(url)
            if prefix is not None:
                found.append((number, url[prefix.end() :]))
            number = None
    return found


FOLDS: dict[str, Callable[[dict], list[Found]]] = {"claude": claude_images, "codex": codex_images}


def sniffed_type(data: str) -> str | None:
    """The media type the first bytes of base64 `data` have, or None when they are no picture this
    bridge serves. Twelve bytes carry every signature `images.image_extension` reads."""
    try:
        return MEDIA_TYPES[image_extension(base64.b64decode(data[:16], validate=True))]
    except ValueError:
        return None


def image_id(offset: int, position: int, data: str) -> str:
    """The id of the picture at `position` in the line at `offset`: where it is and what it is."""
    return hashlib.sha256(f"{offset}:{position}:".encode() + data.encode("ascii", "replace")).hexdigest()[:24]


def index_line(line: bytes, offset: int, fold: Callable[[dict], list[Found]]) -> list[dict]:
    """The pictures of one record line, each with the position a later read needs."""
    entry = json_object(line)
    if entry is None:
        return []
    at = entry_epoch(entry.get("timestamp"))
    images = []
    for position, (number, data) in enumerate(fold(entry)):
        media_type = sniffed_type(data)
        if media_type is not None:
            images.append(
                {
                    "id": image_id(offset, position, data),
                    "n": number,
                    "media_type": media_type,
                    "bytes": len(data) * 3 // 4 - data[-2:].count("="),
                    "at": at,
                    "offset": offset,
                    "length": len(line),
                    "position": position,
                }
            )
    return images


@dataclass
class Reading:
    """What one session's record has shown so far: `offset` is the first byte not yet read."""

    source: Source
    offset: int = 0
    images: list[dict] = field(default_factory=list)
    more: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)


def skip_line(handle: BinaryIO) -> int | None:
    """Bytes read to the end of a line too long to hold, or None when its writer has not ended it."""
    skipped = 0
    while True:
        rest = handle.readline(LINE_MAX_BYTES)
        skipped += len(rest)
        if rest.endswith(b"\n"):
            return skipped
        if not rest:
            return None


def scan(reading: Reading) -> None:
    """Fold the committed lines past `reading.offset`, one pass's worth (the module note owns the
    bounds). An unreadable file leaves the reading as it was."""
    fold, markers = FOLDS[reading.source.kind], MARKERS[reading.source.kind]
    try:
        size = os.path.getsize(reading.source.path)
        if size < reading.offset:  # rewritten below the cursor: every kept position names nothing now
            reading.offset, reading.images = 0, []
        with open(reading.source.path, "rb") as handle:
            handle.seek(reading.offset)
            spent = 0
            while spent < SCAN_PASS_BYTES:
                start = reading.offset
                line = handle.readline(LINE_MAX_BYTES + 1)
                length = len(line)
                if not line.endswith(b"\n"):
                    rest = skip_line(handle) if length > LINE_MAX_BYTES else None
                    if rest is None:
                        break  # the end of the file, or a record its writer has not committed yet
                    line, length = b"", length + rest
                reading.offset = start + length
                spent += length
                if any(marker in line for marker in markers):
                    reading.images.extend(index_line(line, start, fold))
    except OSError:
        return
    del reading.images[:-MAX_IMAGES]
    reading.more = reading.offset < size


def checked_image(data: bytes) -> tuple[bytes, str] | None:
    """`data` with the media type its signature has, or None: the last check before bytes are served."""
    try:
        return data, MEDIA_TYPES[image_extension(data)]
    except ValueError:
        return None


def read_indexed(source: Source, image: Mapping) -> tuple[bytes, str] | None:
    """The bytes of an indexed picture, read from its one line, or None when that line no longer
    holds it."""
    try:
        with open(source.path, "rb") as handle:
            handle.seek(image["offset"])
            line = handle.read(image["length"])
    except OSError:
        return None
    entry = json_object(line)
    found = FOLDS[source.kind](entry) if entry is not None else []
    if image["position"] >= len(found):
        return None
    data = found[image["position"]][1]
    if image_id(image["offset"], image["position"], data) != image["id"]:
        return None
    try:
        return checked_image(base64.b64decode(data, validate=True))
    except ValueError:
        return None


def read_draft(path: str) -> tuple[bytes, str] | None:
    """The bytes of an uploaded picture still on disk, or None. `path` is one `images.save_image` made."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as handle:
            data = handle.read(MAX_IMAGE_BYTES + 1)
    except OSError:
        return None
    return checked_image(data) if len(data) <= MAX_IMAGE_BYTES else None


@dataclass(frozen=True)
class Prompt:
    """What a pane shows of its prompt's pictures (§ A DRAFT TAKEN OUT). `marks` is every `[Image #N]`
    on the pane, `text` the input's own text without whitespace, and `whole` whether the input is
    drawn from its start: only then is a mark that is not on the pane not in the prompt."""

    marks: frozenset[int]
    text: str = ""
    whole: bool = True


def claude_prompt(pane_text: str) -> Prompt | None:
    """Claude Code's pane as a `Prompt`, or None when no input box is drawn: nothing can be said. Pure."""
    box = input_box(pane_text)
    if box is None:
        return None
    marks = frozenset(int(number) for number in _PANE_MARK.findall(plain(pane_text)))
    return Prompt(marks, "".join(box[0].split()), not box[1])


#: The CLIs whose pane is read for a draft taken out, each measured (§ A DRAFT TAKEN OUT).
PROMPT_READERS: dict[str, Callable[[str], Prompt | None]] = {"claude": claude_prompt}


def read_prompt(kind: str | None, capture: Callable[[], str | None]) -> Prompt | None:
    """The `Prompt` of a pane whose CLI is `kind`, or None when it cannot be read. `capture` is asked
    for the pane only when that CLI has a reader, so no other session costs a tmux call."""
    reader = PROMPT_READERS.get(kind or "")
    pane = capture() if reader is not None else None
    return reader(pane) if reader is not None and pane else None


def pair(drafts: list[dict], marks: frozenset[int]) -> None:
    """Give each mark nobody has to the draft it was drawn for, in place (§ A DRAFT TAKEN OUT). `drafts`
    are oldest first. Newest first, a draft takes the highest free mark that reaches its `least` and
    sits under the number of every newer draft, so the pairs keep the order of the uploads."""
    free = sorted(marks - {draft["n"] for draft in drafts})
    ceiling: int | None = None
    for draft in reversed(drafts):
        if draft["n"] is None:
            while free and ceiling is not None and free[-1] >= ceiling:
                free.pop()
            if free and free[-1] >= draft["least"]:
                draft["n"] = free.pop()
        ceiling = draft["n"] if draft["n"] is not None else ceiling


def held(draft: Mapping, prompt: Prompt, now: float) -> bool:
    """Does the prompt still hold this draft, as far as `prompt` can say (§ A DRAFT TAKEN OUT)? An
    unpaired draft is held while its paste may still be on its way to the screen."""
    if not prompt.whole or draft["name"] in prompt.text:
        return True
    if draft["n"] is None:
        return now - draft["at"] < DRAFT_SETTLE_SECONDS
    return draft["n"] in prompt.marks


def find_source(kind: str, conversation: str, config_dir: str | None) -> Source | None:
    """Where the record of `conversation` is, held to its CLI's fence, or None when it is not on disk."""
    found = find_transcript(config_dir, conversation, kind)
    if found is None:
        return None
    if kind == "codex":
        rollout = fenced_rollout(found, config_dir or "~/.codex", conversation)
        return Source(kind, str(rollout)) if rollout is not None else None
    allowed = normalize_transcript_path(found)
    return Source(kind, allowed) if allowed is not None else None


def record_kind(record: Mapping | None, profiles) -> str | None:
    """The CLI a session record says its session runs, or None. `profiles` is the ProfileRegistry."""
    if record is None or profiles is None:
        return None
    profile = record.get("profile")
    return profiles.kind_of(profile) if profiles.get(profile) is not None else None


class SessionImages:
    """Every session's pictures: the index of each record, and the drafts not sent yet. Thread-safe;
    a scan holds only its own session's lock, so one long first read never blocks another pane."""

    def __init__(
        self, *, clock: Callable[[], float] = time.time, look: Callable[[str], Prompt | None] = lambda session: None
    ) -> None:
        self._clock = clock
        # session -> what its pane shows of its prompt's pictures, or None (§ A DRAFT TAKEN OUT). It may
        # shell out, so it is never called under `_lock`.
        self._look = look
        self._lock = threading.Lock()
        self._readings: dict[str, Reading] = {}
        self._drafts: dict[str, list[dict]] = {}
        # session -> ((kind, conversation), its source or None, when it was looked for)
        self._found: dict[str, tuple[tuple[str, str], Source | None, float]] = {}

    def source(self, session: str, bound: str | None, record: Mapping | None, profiles) -> Source | None:
        """The record `session` is writing: the transcript its hooks bound (`TranscriptTracker.paths`,
        allow-listed there), else the conversation its session record names, found on disk. `profiles`
        is the ProfileRegistry. The find is kept per conversation, so a poll costs no directory walk."""
        if bound is not None:
            return Source("claude", bound)
        if record is None or profiles is None:
            return None
        conversation, kind = record.get("agent_session_id"), record_kind(record, profiles)
        if not isinstance(conversation, str) or kind not in FOLDS:
            return None
        key, now = (kind, conversation), self._clock()
        with self._lock:
            kept = self._found.get(session)
        if kept is not None and kept[0] == key:
            if kept[1] is not None and os.path.isfile(kept[1].path):
                return kept[1]
            if kept[1] is None and now - kept[2] < FIND_AGAIN_SECONDS:
                return None
        source = find_source(kind, conversation, profiles.describe(record.get("profile"))["config_dir"])
        with self._lock:
            self._found[session] = (key, source, now)
        return source

    def listing(self, session: str, source: Source | None) -> dict:
        """`{images, drafts, more}` for `GET /session-images`: sent pictures oldest first, then the
        drafts, and whether the record has more to read (ask again)."""
        images, more = self._sent(session, source)
        newest = max((image["at"] or 0.0 for image in images), default=0.0)
        drafts = self._live_drafts(session, newest, max((image["n"] or 0 for image in images), default=0))
        return {
            "images": [{key: image[key] for key in ("id", "n", "media_type", "bytes", "at")} for image in images],
            "drafts": [{key: draft[key] for key in ("id", "media_type", "bytes", "at")} for draft in drafts],
            "more": more,
        }

    def read(self, session: str, wanted: str, source: Source | None) -> tuple[bytes, str] | None:
        """`(bytes, media type)` of one listed picture or draft, or None: the caller's 404."""
        if DRAFT_ID.fullmatch(wanted):
            with self._lock:
                path = next((draft["path"] for draft in self._drafts.get(session, ()) if draft["id"] == wanted), None)
            return read_draft(path) if path is not None else None
        reading = self._reading(session, source) if IMAGE_ID.fullmatch(wanted) else None
        if reading is None:
            return None
        with reading.lock:
            if not any(image["id"] == wanted for image in reading.images):
                scan(reading)  # a page that outlived a bridge restart asks for a picture before any listing
            image = next((image for image in reading.images if image["id"] == wanted), None)
        return read_indexed(reading.source, image) if image is not None else None

    def note_draft(self, session: str, path: str) -> str | None:
        """An upload for `session`'s prompt: listed as a draft from now. The id, or None when the file
        is not a picture this bridge serves."""
        shown = read_draft(path)
        if shown is None:
            return None
        draft_id = f"draft-{secrets.token_hex(8)}"
        # Before the page pastes: every number known now is another picture's (§ A DRAFT TAKEN OUT).
        prompt = self._look(session)
        with self._lock:
            drafts = self._drafts.pop(session, [])
            reading = self._readings.get(session)
            known = [image["n"] or 0 for image in tuple(reading.images)] if reading is not None else []
            if prompt is not None:
                pair(drafts, frozenset(mark for mark in prompt.marks if mark > max(known, default=0)))
                known.extend(prompt.marks)
            known.extend(kept["least"] if kept["n"] is None else kept["n"] for kept in drafts)
            draft = {
                "id": draft_id,
                "path": path,
                "name": os.path.basename(path),
                "media_type": shown[1],
                "bytes": len(shown[0]),
                "at": self._clock(),
                "n": None,
                "least": max(known, default=0) + 1,
            }
            self._drafts[session] = [*drafts, draft][-MAX_DRAFTS:]
            while len(self._drafts) > MAX_DRAFT_SESSIONS:
                del self._drafts[next(iter(self._drafts))]  # the session that drafted longest ago
        return draft_id

    def clear_drafts(self, session: str) -> bool:
        """The session submitted a prompt: every draft was sent with it or taken out. True if any went."""
        with self._lock:
            return bool(self._drafts.pop(session, None))

    def rename(self, old: str, new: str) -> None:
        """Move everything held under `old` onto `new`, after a `tmux rename-session`."""
        with self._lock:
            for held in self._held():
                if old in held:
                    held[new] = held.pop(old)

    def forget(self, session: str) -> None:
        """Drop everything held under a name that ended or is being reused."""
        with self._lock:
            for held in self._held():
                held.pop(session, None)

    def _held(self) -> tuple[dict[str, Any], ...]:
        """Every table keyed by session name: what a rename moves and an end drops."""
        return self._readings, self._drafts, self._found

    def _reading(self, session: str, source: Source | None) -> Reading | None:
        with self._lock:
            if source is None:
                self._readings.pop(session, None)
                return None
            reading = self._readings.get(session)
            if reading is None or reading.source != source:  # another conversation in this session
                reading = self._readings[session] = Reading(source)
            return reading

    def _sent(self, session: str, source: Source | None) -> tuple[list[dict], bool]:
        reading = self._reading(session, source)
        if reading is None:
            return [], False
        with reading.lock:
            scan(reading)
            return list(reading.images), reading.more

    def _live_drafts(self, session: str, sent_at: float, sent_top: int) -> list[dict]:
        """The drafts still worth drawing (the module note owns the rules); the rest are dropped here,
        but for a paired draft taken out of its prompt, which is kept and not drawn. `sent_top` is the
        highest number the record holds."""
        with self._lock:
            if not self._drafts.get(session):
                return []
        prompt = self._look(session)
        with self._lock:
            drafts = self._drafts.get(session)
            if not drafts:
                return []
            now = self._clock()
            oldest = now - DRAFT_MAX_AGE_SECONDS
            live = [draft for draft in drafts if draft["at"] > max(sent_at, oldest) and os.path.isfile(draft["path"])]
            drawn = live
            if prompt is not None:
                pair(live, frozenset(mark for mark in prompt.marks if mark > sent_top))
                live = [draft for draft in live if draft["n"] is not None or held(draft, prompt, now)]
                drawn = [draft for draft in live if held(draft, prompt, now)]
            if live:
                self._drafts[session] = live
            else:
                del self._drafts[session]
            return list(drawn)
