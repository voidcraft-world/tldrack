"""A finished turn, pinned: what can be reviewed of it, the packet a reviewer gets, and whether the work moved since.

THE WIRE is `schemas/src/reviews.ts`: the target, the offer, the packet, its omissions, the freshness and every bound.
The constants below are its Python twin, pinned by `schemas/tests/twins.test.ts` (what other review modules need too:
owned by `review_wire.py`); `schemas/tests/fixtures/reviews.json` is replayed against `packet_issue`, `clean_target` and
`evidence_digest`. This module owns the evidence and nothing after it: no launch, no store, no route.

THREE CALLS. `resolve_target` says what of a session can be reviewed now (the offer). `collect_evidence` takes one
offered target back and pins its packet. `check_freshness` says later whether the work is still what was read. A packet
is plain JSON with its texts in it, so it outlives the session, the checkout and the transcript: nothing reads them
again to show a report. `closed_sessions.py` is an undo list that ages out, so it is no key to anything here.

WHO. A session is its lineage (`session_lineage.py`), never its name. The live row with that stamp, the conversation its
hooks named, the entry that opened its turn and its closing message must agree, and the turn must be over. They are read
again, with everything else, after the capture: `collect_evidence` captures TWICE and pins only what both saw. A session
replaced under its name, a new prompt, a new commit or a changed file in between is a refusal, never a mixed packet.

WHOSE EDIT IS IT. A checkout says what changed and never who did it. Two proofs count:
  · A VERIFIED REVISION: a commit in HEAD's own reflog, made while a `git commit` of this turn ran, still reachable.
    What a command printed is only a hint (most commits here are quiet).
  · PER-TURN EVIDENCE: the hunks Claude Code records on each edit's result, a Bash command's included. They are UNDONE,
    newest first, from the file as it is now. When all of them come off, the difference between what is left and the file
    is exactly this turn's change, whatever anyone else did elsewhere in it. When one does not come off, somebody wrote
    over it, and the file's owner is not certain.
In a checkout another session shares, an uncertain file makes the whole turn uncertain: the offer is `narrow` and the
operator picks a commit, an artifact or the reply. Alone in the checkout, the turn's own hunks go in and the omission
says that they are not all of it. A file that changed during the turn and that no record explains is always named.

NOTHING FOREIGN GOES IN. Where another session wrote in the same file, only the changed lines are shown, with no context,
and in a commit only the hunks this conversation wrote. In a shared checkout every file of a commit is held to that,
claimed by somebody or not: a session whose transcript is not read claims nothing. Nor is a Bash command's diff proof while
such a session, another session's subagent, or a command of its that had not ended, may have been writing: the diff is of
the files, not of the command. The rest is an omission with a path and no text.

WHAT IS READ. The session's own transcript (inside `transcript.py`'s fence), its checklist, git objects of its checkout,
and files this turn wrote, inside that checkout, opened part by part with no link followed. No request names a path. A
file that keeps secrets is never read into a packet, and text that looks like one is replaced before anything is cut,
counted or digested: the reviewer's sandbox is not trusted to keep it.

NOTHING IS CUT SILENTLY. Every part has a cap, and a cut or a missing part is an omission the reviewer is told of. A turn
that does not fit whole is offered in parts; a part that does not fit is `evidence_too_large`. The transcript's counts
(`turn_trace`) are hints: they can add an omission, never evidence.

WHAT WAS NOT CHANGED. A file nobody touched has no evidence, so the packet says what its list of changed files is worth, and
the reviewer may read an absence only then. The list is every path that a `change`, `test` or `artifact` of the packet names,
shown or left out. `changed_files` has three words of it, made by `pack` for every kind of review and never from what an agent
says:
  · `over`: a turn, a commit, a LEAD step's delivery or a LEAD run.
  · `complete`: the list names every file changed in that span. Anything that may hide one makes it false (`_Part.hides`): an
    omission that names no file, a name that was cut or had a secret in it, a folded list, git that did not answer, a HEAD
    that moved by more than this turn's own commits, a subagent, a command with no recorded end, and outside git any tool
    that is not known to write nothing. A shell command is no doubt by itself: what it changed in a checkout, git says.
  · `whole_work`: nothing of the work can be from before the span. A turn is all of it only when it opened its conversation, on
    a base branch, in a checkout with no older change and with no older checklist. A commit never is.
Both are false when in doubt, and a packet with no such field is read as one that says false. The list is of the checkout: what
git ignores and what is outside was never in it, and the instruction says so.

READ ONLY. Nothing here writes a file, types in a pane, re-tails the tracker or takes a git lock. No refusal quotes what
it refused, and nothing logs.
"""

from __future__ import annotations

import difflib
import itertools
import json
import math
import os
import re
import stat
import subprocess
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, BinaryIO

from tldrack.checklists import ITEM_ID, LINEAGE, WRITTEN_MARK, ChecklistStore
from tldrack.checkouts import checkout_root
from tldrack.findings import FINDING_REVISION_RE, FINDING_STAMP_RE, compact_json, utf8_bytes
from tldrack.ledger.claude_fold import block_text
from tldrack.ledger.relay import rack_tag
from tldrack.open_work import turn_request
from tldrack.pane_typist import RACK_TAGS
from tldrack.permission_ledger import REDACTED, REJECT_MARKER
from tldrack.review_wire import (
    REVIEW_DIGEST_RE,
    REVIEW_PACKET_MAX_BYTES,
    REVIEW_TASKS_MAX,
    TARGET_FIELDS,
    digest_of,
)
from tldrack.session_lineage import clean_lineage
from tldrack.transcript import (
    COMMIT_COMMAND_RE,
    EDIT_TOOLS,
    TASK_DONE_RE,
    TASK_ID_RE,
    TASK_NOTIFICATION_RE,
    TEST_COMMAND_RE,
    TranscriptTracker,
    _entry_text,
    _is_turn_start,
    _result_text,
    closing_of,
    entry_epoch,
    json_object,
    normalize_transcript_path,
    parse_entries,
    read_test_result,
)

# ── The twin of schemas/src/reviews.ts ────────────────────────────────────────────────────────────────────────────
# Bounds, patterns, scopes, kinds and reasons: owned by schemas/src/reviews.ts — see the notes there.

REVIEW_EVIDENCE_MAX = 64
REVIEW_OMISSIONS_MAX = 64
REVIEW_CHOICES_MAX = 8
REVIEW_EVIDENCE_ID_RE = re.compile(r"e[1-9][0-9]{0,2}")
REVIEW_SCOPES = ("turn", "commit", "artifact", "reply")
REVIEW_EVIDENCE_KINDS = ("request", "tasks", "reply", "change", "test", "test_result", "artifact")
REVIEW_OMISSION_REASONS = ("missing", "truncated", "too_large", "secret", "unrelated", "unreadable")
REVIEW_CHANGED_OVER = ("turn", "commit", "step", "run")
REVIEW_CHANGED_FIELDS = ("over", "complete", "whole_work")
REVIEW_NO_OFFER_REASONS = ("busy", "no_turn", "no_transcript", "ambiguous")

LINE_MAX = 200

# ── This module's own caps ────────────────────────────────────────────────────────────────────────────────────────

#: How much of a transcript's end is read to find the turn. A longer turn is offered as its reply alone.
TRANSCRIPT_MAX_BYTES = 32 * 1024 * 1024
#: How much of another session's transcript is read for the paths it wrote.
CLAIMS_MAX_BYTES = 8 * 1024 * 1024
#: A file or one git answer larger than this is not evidence.
FILE_MAX_BYTES = 2 * 1024 * 1024
#: How far a file's time may be behind the transcripts' own. Linux takes it from a clock that moves once a kernel tick, at
#: most 10 ms, so a write can carry a time from before an entry written ahead of it. Added to every file time that is
#: compared with an entry's: the error is then to doubt a turn's work, never to miss another session's.
FILE_CLOCK_LAG_SECONDS = 0.015
GIT_TIMEOUT_SECONDS = 15
REFLOG_ENTRIES = 400
#: UTF-8 bytes of one item's text, by kind. Past it the middle is cut, or the start of a test's output.
TEXT_MAX_BYTES: Mapping[str, int] = {
    "request": 32 * 1024,
    "tasks": 96 * 1024,
    "reply": 48 * 1024,
    "change": 64 * 1024,
    "test": 48 * 1024,
    "test_result": 8 * 1024,
    "artifact": 96 * 1024,
}
#: Tests a run named that the turn did not write: at most this many are read from the commit.
NAMED_TESTS_MAX = 4
#: Test commands of a whole conversation: the newest this many are evidence.
CONVERSATION_RUNS_MAX = 12
CONTEXT_LINES = 3
CUT_MARK = "\n[… cut here …]\n"

#: Files the turn delivers as they are, when git does not track them.
ARTIFACT_SUFFIXES = (".md", ".txt", ".html", ".htm", ".csv", ".tsv", ".json")
TEST_PATH_RE = re.compile(
    r"(?:^|/)(?:test_[^/]+\.py|[^/]+_test\.(?:py|go)|[^/]+\.(?:test|spec)\.[cm]?[jt]sx?|[^/]+Tests?\.(?:java|kt|swift))$"
    r"|(?:^|/)(?:tests?|__tests__|spec)/(?:.+/)?[^/]+\.(?:py|[cm]?[jt]sx?|go|rs|rb|java|kt|swift|sh|bats)$"
)

#: Work these start is recorded somewhere else, and may be in another checkout or go on after the turn.
_DELEGATING_TOOLS = frozenset({"Agent", "Task", "Workflow", "SendMessage", "Monitor", "EnterWorktree"})
#: A second checkout, where a shell command can change what this one's git never sees.
_NEW_CHECKOUT_RE = re.compile(r"\bgit\b[^\n;&|]*\bworktree\s+add\b")
#: Tools that change no file. With no git to ask, any other one but an edit may have changed what nobody recorded.
_QUIET_TOOLS = frozenset(
    {"Read", "Glob", "Grep", "LS", "WebFetch", "WebSearch", "ToolSearch", "AskUserQuestion", "EnterPlanMode", "ExitPlanMode"}
    | {"TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet"}
)
#: The branches a piece of work starts from: a commit on none of them is work in progress. The local ones count only where
#: there is no remote one: a commit nobody pushed may be this work's own beginning.
_BASE_REFS = (
    ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master"),
    ("refs/heads/main", "refs/heads/master"),
)

Json = dict[str, Any]


# ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────────


class EvidenceRefused(Exception):
    """No packet. `code` is the route's refusal before an audit is stored (REVIEW_REFUSALS), `reason` why a stored one is
    Incomplete (REVIEW_INCOMPLETE_REASONS), `offer` what can be reviewed instead: the operator picks again, never a
    client. None when no such session is live. The message says nothing of the evidence."""

    def __init__(self, code: str, reason: str, message: str, offer: Json | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.reason = reason
        self.offer = offer


class _NoTurn(Exception):
    """Nothing to review: `reason` is the offer's own word."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _TooLarge(Exception):
    """The parts do not fit one packet."""


class _NotOurs(Exception):
    """An edit of the turn does not come off the file as it is: somebody wrote over it."""


# ── Text: lines, digests, secrets ─────────────────────────────────────────────────────────────────────────────────


def evidence_digest(evidence: Iterable[Mapping[str, Any]]) -> str:
    """The digest of a packet's evidence: over each item's own, in order (`review_evidence_digest_input`)."""
    return digest_of("\n".join(item["digest"] for item in evidence))


def _units(text: str) -> int:
    """A string's length as the wire counts it: UTF-16 units."""
    return len(text) + sum(ord(char) > 0xFFFF for char in text)


def one_line(text: str, longest: int = LINE_MAX) -> str:
    """`text` as the wire's label: one trimmed line with no control character, cut with an ellipsis. May be empty."""
    flat = " ".join(re.sub(r"[\x00-\x1f\x7f\ufeff]", " ", text.encode("utf-8", "replace").decode("utf-8")).split())
    if _units(flat) <= longest:
        return flat
    while _units(flat) > longest - 1:
        flat = flat[: longest - 1] if len(flat) > longest - 1 else flat[:-1]
    return flat.rstrip() + "…"


# Every pattern is linear in the text: a file may be FILE_MAX_BYTES of anything, and it is scrubbed before it is cut. A
# repeat that can fail is bounded, or can start in one place only.
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY[A-Z ]{0,40}-----.*?(?:-----END [A-Z ]+-----|\Z)", re.DOTALL)
_USERINFO = re.compile(r"(\b[a-z][a-z0-9+.-]{0,20}://)([^/\s:@]*:[^@\s/]+)@", re.IGNORECASE)
_KNOWN_TOKEN = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|glpat-[\w-]{16,}|sk-[A-Za-z0-9_-]{16,}"
    r"|xox[a-z]-[\w-]{10,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}|npm_[A-Za-z0-9]{30,}|hf_[A-Za-z0-9]{20,}"
    r"|tskey-[\w-]{16,}|(?<!-)eyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*)?|\d{8,10}:AA[\w-]{33})"
)
_BEARER = re.compile(r"\b((?:bearer|basic)\s+)(?=[A-Za-z._~+/=-]*\d)([A-Za-z0-9._~+/=-]{12,})", re.IGNORECASE)
_KEY = r"(?:token|secret|api[_-]?key|access[_-]?key|private[_-]?key|credential|auth(?!or))"
_NAMED = r"[\w.-]{0,64}(?:\\{0,3}[\"'])?\s{0,20}(?:=>|[:=])\s{0,20}"
_QUOTED = r"\\{1,3}[\"'][^\"'\n]{5,}[\"']|\"(?:\\.|[^\"\\\n]){5,}\"|'(?:\\.|[^'\\\n]){5,}'"
# A name is found by the word itself, never by what stands before it: `AUTH_PASSWORD` is a password.
_WORD = r"(?:passw(?:or)?d|passphrase)"
_PASSWORD_QUOTED = re.compile(rf"({_WORD}{_NAMED})({_QUOTED})", re.IGNORECASE)
_PASSWORD_BARE = re.compile(rf"({_WORD}{_NAMED})([^\s\"'`,;(){{}}\[\]<>\\]{{6,}})", re.IGNORECASE)
_KEY_QUOTED = re.compile(rf"({_KEY}{_NAMED})({_QUOTED})", re.IGNORECASE)
_KEY_BARE = re.compile(rf"({_KEY}{_NAMED})([A-Za-z0-9_+/=-]{{16,}})", re.IGNORECASE)
#: A value that is only a place for one: `${NAME}`, `<your password>`, `{{ name }}`, `%(name)s`.
_TEMPLATE = re.compile(r"\$\{?\w+\}?|<[^<>]+>|\{\{[^{}]*\}\}|\{\w*\}|%\(\w+\)s|%\w+%|%s")
#: A value read from somewhere else: `config.password2`, `process.env.DB_PASSWORD_1`.
_LOOKUP = re.compile(r"(?:process|os|self|this|config|settings|options|opts|env|req|request|args|props)(?:\.\w+)+")
_LONG = re.compile(r"(?<![\w+/=.-])[A-Za-z0-9+/_=-]{32,}(?![\w+/=-])")
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
_HEX = re.compile(r"[0-9a-f]+", re.IGNORECASE)
#: Random base64 of 32 characters has about 4.6 bits a character; most identifiers have under 4.2.
_RANDOM_BITS = 4.2


def _bits(text: str) -> float:
    return -sum(n / len(text) * math.log2(n / len(text)) for n in Counter(text).values())


def _is_password(match: re.Match[str]) -> bool:
    value = match.group(2)
    called = match.string[match.end() : match.end() + 1] in ("(", "[")
    return not (called or _TEMPLATE.fullmatch(value) or _LOOKUP.fullmatch(value) or re.fullmatch(r"[A-Za-z_.]+", value))


def _is_bare_key(match: re.Match[str]) -> bool:
    value, after = match.group(2), match.string[match.end() : match.end() + 2]
    code = after[:1] in ("(", "[") or re.match(r"\.\w", after)
    return not code and re.search(r"\d", value) is not None and re.search(r"[A-Za-z]", value) is not None


def _is_long_key(match: re.Match[str]) -> bool:
    value = match.group()
    if _UUID.fullmatch(value):
        return False
    if _HEX.fullmatch(value):
        # A commit id, and a digest that says it is one, are evidence. Any other long hex may be a key.
        labelled = match.string[max(0, match.start() - 7) : match.start()].endswith(("sha256:", "sha512:"))
        return len(value) != 40 and not labelled
    mixed = re.search(r"[a-z]", value) and re.search(r"[A-Z]", value) and len(re.findall(r"\d", value)) >= 2
    return bool(mixed) and _bits(value) >= _RANDOM_BITS and not _reads_as_words(value)


def _reads_as_words(text: str) -> bool:
    """Whether a long run is a path or an identifier: words and small numbers, joined."""
    parts = re.sub(r"[/_=+-]", "", text)
    return sum(map(len, re.findall(r"[A-Z]?[a-z]{2,}|[A-Z]{2,}|\d{1,4}", parts))) >= 0.9 * len(parts)


class _Redaction:
    """What of one text goes. Every pattern reads the text as it was given and marks its own part, and the parts are
    replaced together, once: no pattern reads what another left, so none can hide a neighbour from the next."""

    def __init__(self, text: str) -> None:
        self.text = text
        #: One byte a character: 1 stays, 0 goes.
        self.stays = bytearray(b"\1") * len(text)

    def take(self, start: int, end: int) -> None:
        self.stays[start:end] = bytes(end - start)

    def values(self, pattern: re.Pattern[str], group: int, is_secret: Callable[[re.Match[str]], bool] | None = None) -> None:
        """What `group` holds in every match that `is_secret`."""
        for match in pattern.finditer(self.text):
            if is_secret is None or is_secret(match):
                self.take(*match.span(group))

    def quoted(self, pattern: re.Pattern[str], *, words: bool) -> None:
        """What a name's quotes hold. `words`: more than one word is prose, and stays.

        Which mark opens and which closes cannot be told: in `label="Auth:" token="…"` the first closing mark reads as the
        opening of a value. So the search goes on from inside every value, taken or not, and no pairing steps over the next
        one. Still linear: a value ends at the next mark of its own kind, so a character is in at most one of each kind."""
        found, at = [], 0
        while match := pattern.search(self.text, at):
            value, at = match.group(2), match.start(2) + 1
            mark = len(value) - len(value.lstrip("\\")) + 1
            found.append((match.start(2) + mark, match.end() - 1 - (len(value[:-1]) - len(value[:-1].rstrip("\\")))))
        for start, end in reversed(found):  # the inner ones first: what they take is no word of a sentence around them
            inner = self.text[start:end]
            rest = "".join(itertools.compress(inner, self.stays[start:end])).replace(REDACTED, "").strip()
            prose = words and any(char.isspace() for char in rest)
            if not (prose or _TEMPLATE.fullmatch(inner) or rest.lower() in ("", "bearer", "basic", "token")):
                self.take(start, end)

    def result(self) -> str:
        out, at = [], 0
        for gone in re.finditer(rb"\0+", self.stays):
            out += [self.text[at : gone.start()], REDACTED]
            at = gone.end()
        return "".join([*out, self.text[at:]])


def scrub(text: str) -> str:
    """`text` without what looks like a credential. Pure, and idempotent on its own output. `permission_ledger.redact`
    is for a one-line summary and takes every long word; this one is for code a reviewer must still be able to read, so
    `token = next_token()` stays and a literal value goes."""
    gone = _Redaction(text)
    gone.values(_PRIVATE_KEY, 0)
    gone.values(_USERINFO, 2)
    gone.values(_KNOWN_TOKEN, 0)
    gone.values(_BEARER, 2)
    gone.values(_PASSWORD_BARE, 2, _is_password)
    gone.values(_KEY_BARE, 2, _is_bare_key)
    gone.values(_LONG, 0, _is_long_key)
    gone.quoted(_PASSWORD_QUOTED, words=False)
    gone.quoted(_KEY_QUOTED, words=True)
    return gone.result()


_SECRET_PATH = re.compile(
    r"(?:^|/)(?:\.ssh|\.aws|\.gnupg)/"
    r"|(?:^|/)(?:\.env(?!\.(?:example|sample|template)$)(?:\.[^/]*)?|\.netrc|\.npmrc|\.pypirc|\.git-credentials|\.htpasswd"
    r"|id_(?:rsa|dsa|ecdsa|ed25519)|credentials(?:\.[^/]*)?|secrets?\.(?:json|ya?ml|toml|env|txt)"
    r"|[^/]+\.(?:pem|key|p12|pfx|jks|keystore|mobileprovision))$",
    re.IGNORECASE,
)


def keeps_secrets(path: str) -> bool:
    """Whether a file of this name is never read into a packet, whatever it holds."""
    return _SECRET_PATH.search(path) is not None


def _plain(text: str) -> str:
    """`text` as valid Unicode with no NUL: a transcript can hold half a character."""
    return text.replace("\0", "\ufffd").encode("utf-8", "replace").decode("utf-8")


def _cut(text: str, most: int, *, tail_only: bool) -> tuple[str, bool]:
    """`text` in at most `most` bytes, and whether anything went. The end of a test's output is its summary; of anything
    else both ends stay."""
    raw = text.encode("utf-8")
    if len(raw) <= most:
        return text, False
    room = most - len(CUT_MARK.encode("utf-8"))
    head = 0 if tail_only else room * 2 // 3
    start, end = raw[:head].decode("utf-8", "ignore"), raw[len(raw) - (room - head) :].decode("utf-8", "ignore")
    return (start + CUT_MARK + end).lstrip("\n"), True


# ── What the bridge hands in ──────────────────────────────────────────────────────────────────────────────────────

GitRunner = Callable[..., "bytes | None"]


def run_git(root: str, *args: str, limit: int = FILE_MAX_BYTES) -> bytes | None:
    """One read of git in `root`: its output, or None when it failed, timed out or printed more than `limit`. It takes no
    lock, asks nobody, and runs no program the repository's configuration names for a diff or a file watch."""
    env = {name: os.environ[name] for name in ("HOME", "XDG_CONFIG_HOME") if name in os.environ}
    env |= {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0"}
    env |= {"GIT_OPTIONAL_LOCKS": "0", "GIT_LITERAL_PATHSPECS": "1", "GIT_NO_LAZY_FETCH": "1"}
    argv = ["git", "--no-pager", "-c", "core.fsmonitor=false", "-C", root, *args]
    try:
        with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env) as done:
            timer = threading.Timer(GIT_TIMEOUT_SECONDS, done.kill)
            timer.start()
            try:
                assert done.stdout is not None
                out = done.stdout.read(limit + 1)
                if len(out) > limit:
                    done.kill()
                done.wait()
            finally:
                timer.cancel()
    except OSError:
        return None
    return out if done.returncode == 0 and len(out) <= limit else None


@dataclass(frozen=True)
class ReviewSources:
    """Where the evidence comes from, all of it the bridge's own: nothing here is read from a request.

    `rows` are `/snapshot`'s session rows (`session`, `live`, `state`, `fresh`, `cwd`, `work_tree`, `lineage`), read anew
    on every call. `conversation_of` is the conversation a session's hooks named (its session record)."""

    rows: Callable[[], Iterable[Mapping[str, Any]]]
    conversation_of: Callable[[str], object]
    transcripts: TranscriptTracker
    checklists: ChecklistStore | None = None
    git: GitRunner = run_git
    clock: Callable[[], float] = time.time


@dataclass(frozen=True)
class PinnedEvidence:
    """A captured packet. `packet` is the wire's own JSON; `digest` is of its evidence; `provenance` says for each
    evidence id where the bridge read it (an entry, a call, a commit, a file and its digest), and never leaves it."""

    packet: Json
    digest: str
    provenance: Mapping[str, Mapping[str, Any]]
    captured_at: float


# ── The session ───────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Session:
    name: str
    lineage: str
    conversation: str
    turn: str
    transcript: str
    #: The directory evidence may come from: its git checkout, or without git the directory it stands in.
    root: str | None
    git: bool
    over: bool


def _lineage_of(row: Mapping[str, Any]) -> str | None:
    lineage = clean_lineage(row.get("lineage"))
    return lineage["id"] if lineage else None


def _workspace(row: Mapping[str, Any]) -> tuple[str | None, bool]:
    """Where a session works, resolved: the worktree its tools act in, else where it stands (`work_trees.py`)."""
    tree = row.get("work_tree")
    place = tree.get("path") if isinstance(tree, Mapping) else None
    place = place if isinstance(place, str) and place else row.get("cwd")
    if not isinstance(place, str) or not os.path.isabs(place) or "\0" in place:
        return None, False
    real = os.path.realpath(place)
    checkout = checkout_root(real)
    return (checkout, True) if checkout is not None else (real if os.path.isdir(real) else None, False)


def _live_row(rows: Sequence[Mapping[str, Any]], lineage: str) -> Mapping[str, Any]:
    found = [row for row in rows if row.get("live", True) and _lineage_of(row) == lineage]
    if len(found) != 1 or not isinstance(found[0].get("session"), str):
        raise EvidenceRefused("unknown_session", "evidence_missing", "No live session has that lineage")
    return found[0]


def _session_of(sources: ReviewSources, row: Mapping[str, Any], lineage: str) -> _Session:
    """The row's conversation and its current turn, or `_NoTurn`. `over` is left to the caller to require: a later turn
    may run while an older one's freshness is asked."""
    name = row["session"]
    path = normalize_transcript_path(sources.transcripts.paths().get(name))
    if row.get("fresh"):
        raise _NoTurn("no_turn")
    if path is None:
        raise _NoTurn("no_transcript")
    opening = sources.transcripts.turn_opening(name)
    if opening is None:
        raise _NoTurn("no_turn")
    turn, conversation = opening.get("uuid"), sources.conversation_of(name)
    # The last transcript read must be the conversation the hooks name: a reused name keeps neither.
    if not (_stamp(turn) and _stamp(conversation)) or opening.get("sessionId") != conversation:
        raise _NoTurn("no_transcript")
    root, git = _workspace(row)
    over = row.get("state") == "free" and sources.transcripts.open_agents(name) == 0
    return _Session(name, lineage, str(conversation), str(turn), path, root, git, over)


def _stamp(value: object) -> bool:
    return isinstance(value, str) and FINDING_STAMP_RE.fullmatch(value) is not None


# ── The transcript ────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Hunk:
    start: int
    old: tuple[str, ...]
    new: tuple[str, ...]
    lines: tuple[str, ...]


@dataclass(frozen=True)
class _Edit:
    """One file one tool call changed. `hunks` is None when the record does not say how."""

    path: str
    at: int
    call: str
    began: float
    ended: float
    hunks: tuple[_Hunk, ...] | None
    created: bool = False
    bash: bool = False


@dataclass(frozen=True)
class _Command:
    """One Bash call and what it printed. `text` is None when it was refused or no result came back."""

    command: str
    at: int
    call: str
    began: float
    ended: float
    text: str | None
    errored: bool = False
    partial: bool = False
    #: It ran on after its result, or has none: until when it may have written. Infinite when no end is recorded. None: an
    #: ordinary command, over by `ended`.
    lingers: float | None = None


@dataclass
class _Record:
    """What a transcript's main thread did, in order; `at` is an entry's index in it."""

    edits: list[_Edit] = field(default_factory=list)
    commands: list[_Command] = field(default_factory=list)
    #: When it started a subagent: what one writes is in a transcript of its own, and it may outlive the call.
    delegated: list[float] = field(default_factory=list)
    #: Background task → its place in `commands`, until its end is read.
    background: dict[str, int] = field(default_factory=dict)
    #: Where a call may have changed a file that no record here names.
    untraced: list[int] = field(default_factory=list)
    #: Where a call ran that only git can say the changes of.
    unlisted: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class _Turn:
    opening: Mapping[str, Any]
    began: float
    reply: str
    reply_entry: str
    reply_cut: bool
    edits: tuple[_Edit, ...]
    commands: tuple[_Command, ...]
    #: Every edit of the conversation up to the turn's end: whose hunk is this one, in a commit of older work.
    conversation_edits: tuple[_Edit, ...]
    #: A later prompt is in the transcript.
    later: bool
    #: The turn's start is past what was read: its request and its reply are known, its work is not.
    partial: bool
    #: It opened its conversation: no turn, no `/clear` and no summary of older turns stands before it.
    first: bool
    #: A call of it may have changed a file that no record names; or that only git can name.
    untraced: bool
    unlisted: bool


def _open_regular(path: str, dir_fd: int | None = None) -> BinaryIO:
    """A regular file to read, never through a link and never waiting on a pipe."""
    handle = os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd), "rb")
    if stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
        return handle
    handle.close()
    raise OSError("not a regular file")


def _mentions(path: str, needles: Sequence[bytes]) -> bool:
    """Whether a file holds one of `needles`, read a piece at a time."""
    longest, held = max(map(len, needles)), b""
    with _open_regular(path) as handle:
        while piece := handle.read(1024 * 1024):
            held += piece
            if any(needle in held for needle in needles):
                return True
            held = held[-longest:]
    return False


def _tail(path: str, most: int) -> tuple[list[bytes], bool]:
    """A transcript's last complete lines, and whether its start was left out."""
    with _open_regular(path) as handle:
        start = max(0, handle.seek(0, os.SEEK_END) - most)
        handle.seek(start)
        data = handle.read(most)
    data = data[: data.rfind(b"\n") + 1]
    lines = data.splitlines()
    return (lines[1:] if start else lines), start > 0


def _hunks_of(raw: object) -> tuple[_Hunk, ...] | None:
    if not isinstance(raw, list):
        return None
    out = []
    for hunk in raw:
        lines, start = (hunk.get("lines"), hunk.get("newStart")) if isinstance(hunk, dict) else (None, None)
        if not isinstance(lines, list) or not isinstance(start, int) or not all(isinstance(line, str) for line in lines):
            return None
        old = tuple(line[1:] for line in lines if line[:1] in (" ", "-"))
        new = tuple(line[1:] for line in lines if line[:1] in (" ", "+"))
        out.append(_Hunk(start, old, new, tuple(lines)))
    return tuple(out)


def _created_hunk(content: str) -> tuple[_Hunk, ...]:
    lines = content.replace("\r\n", "\n").removesuffix("\n").split("\n")
    return (_Hunk(1, (), tuple(lines), tuple("+" + line for line in lines)),)


def _record_of(entries: Sequence[Mapping[str, Any]]) -> _Record:
    """Every edit and Bash call of the main thread, joined to its result. Pure. A subagent's own calls are in another
    transcript: what it changed is a change nobody here explains, and is named as one."""
    record, calls, seen = _Record(), {}, set()
    for at, entry in enumerate(entries):
        _fold_ends(record, entry)
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        # Claude Code also logs what it sent to the model: an entry of another type that repeats the messages.
        if entry.get("type") not in ("assistant", "user") or entry.get("isSidechain") or not isinstance(content, list):
            continue
        when = entry_epoch(entry.get("timestamp")) or 0.0
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and isinstance(block.get("id"), str) and block["id"] not in seen:
                seen.add(block["id"])
                if block.get("name") in ("Agent", "Task"):
                    record.delegated.append(when)
                if block.get("name") in _DELEGATING_TOOLS:
                    record.untraced.append(at)
                elif block.get("name") not in EDIT_TOOLS | _QUIET_TOOLS:
                    record.unlisted.append(at)
                given = block.get("input")
                calls[block["id"]] = (at, block.get("name"), given if isinstance(given, dict) else {}, when)
            elif block.get("type") == "tool_result" and isinstance(block.get("tool_use_id"), str):
                call = calls.pop(block["tool_use_id"], None)
                if call is not None:
                    _fold_result(record, block, entry.get("toolUseResult"), call, when)
    for call_id, (at, name, given, began) in calls.items():
        if name == "Bash" and isinstance(given.get("command"), str):
            record.commands.append(_Command(_shell(given["command"]), at, call_id, began, began, None, lingers=math.inf))
        elif name in EDIT_TOOLS:
            record.untraced.append(at)
    record.commands.sort(key=lambda command: command.at)
    return record


def _own_notice(entry: Mapping[str, Any]) -> str:
    """The text of a task notification Claude Code itself recorded, else nothing. Its origin says so: `turnOrigin` where it
    opened a turn, the attachment's own where it came during one. A prompt or an output that quotes a notification has
    another origin or none, and a queue entry says nothing of who wrote it."""
    if entry.get("isSidechain"):
        return ""
    if entry.get("type") == "user" and entry.get("turnOrigin") == "task_notification":
        return _entry_text(dict(entry)).lstrip()
    queued = entry.get("attachment") if entry.get("type") == "attachment" else None
    if not isinstance(queued, dict) or queued.get("type") != "queued_command":
        return ""
    origin, text = queued.get("origin"), queued.get("prompt")
    own = isinstance(origin, dict) and origin.get("kind") == "task-notification" and isinstance(text, str)
    return str(text).lstrip() if own else ""


def _fold_ends(record: _Record, entry: Mapping[str, Any]) -> None:
    """The background command this entry says is over, at the notification's own time."""
    said = TASK_NOTIFICATION_RE.match(_own_notice(entry)) if record.background else None
    when = entry_epoch(entry.get("timestamp"))
    task = TASK_ID_RE.search(said.group(1)) if said and TASK_DONE_RE.search(said.group(1)) else None
    place = record.background.pop(task.group(1), None) if task and when is not None else None
    if place is not None:
        record.commands[place] = replace(record.commands[place], lingers=when)


_HERE = re.compile(r"<<-?[ \t]{0,8}([\"']?)(\w{1,64})\1")


def _shell(command: str) -> str:
    """A command without the bodies of its here-documents: text it writes, where a `git commit` or a test runner is only
    a word."""
    lines, out, at = command.split("\n"), [], 0
    ends = {line.strip(" \t"): number for number, line in enumerate(lines)}  # the last place each line stands
    while at < len(lines):
        out.append(lines[at])
        at += 1
        opened = _HERE.search(out[-1])
        if opened and ends.get(opened.group(2), -1) >= at:
            while lines[at].strip(" \t") != opened.group(2):
                at += 1
            out += ["[…]", lines[at]]
            at += 1
    return "\n".join(out)


def _fold_result(
    record: _Record, block: Mapping[str, Any], result: object, call: tuple[int, Any, Json, float], ended: float
) -> None:
    at, name, given, began = call
    call_id, errored = block["tool_use_id"], bool(block.get("is_error"))
    said = result if isinstance(result, dict) else {}

    def edited(path: object, hunks: tuple[_Hunk, ...] | None, *, created: bool = False) -> None:
        if isinstance(path, str) and os.path.isabs(path) and "\0" not in path:
            record.edits.append(_Edit(path, at, call_id, began, ended, hunks, created, name == "Bash"))
        else:
            record.untraced.append(at)

    if name in EDIT_TOOLS:
        if errored:
            return
        path = said.get("filePath") or given.get("file_path") or given.get("notebook_path")
        if said.get("type") == "create" and isinstance(said.get("content"), str):
            edited(path, _created_hunk(said["content"]), created=True)
        else:
            edited(path, _hunks_of(said.get("structuredPatch")))
        return
    if name != "Bash" or not isinstance(given.get("command"), str):
        return
    text = _result_text(dict(block))
    command = _shell(given["command"])
    if errored and REJECT_MARKER in text:
        record.commands.append(_Command(command, at, call_id, began, ended, None))  # it never ran
        return
    partial = isinstance(said.get("persistedOutputPath"), str)
    task = said.get("backgroundTaskId")  # also of a command nobody sent there: one that ran past its time limit
    lingers = math.inf if isinstance(task, str) or (given.get("run_in_background") is True and not errored) else None
    if isinstance(task, str):
        record.background[task] = len(record.commands)
    record.commands.append(_Command(command, at, call_id, began, ended, text, errored, partial, lingers))
    diff = said.get("bashEditDiff")
    if not isinstance(diff, dict):
        return
    if diff.get("moreFiles"):
        record.untraced.append(at)
    shown = set()
    files, changed = diff.get("files"), diff.get("changedFiles")
    for file in files if isinstance(files, list) else []:
        if isinstance(file, dict) and isinstance(file.get("filePath"), str):
            shown.add(file["filePath"])
            created = file.get("created") is True or file["filePath"] in (diff.get("createdFiles") or ())
            edited(file["filePath"], _hunks_of(file.get("hunks")), created=created)
    for path in changed if isinstance(changed, list) else []:
        if isinstance(path, str) and path not in shown:
            edited(path, None, created=path in (diff.get("createdFiles") or ()))


def _read_turn(path: str, opening: Mapping[str, Any]) -> _Turn:
    """The turn `opening` opened, from its transcript's end. `_NoTurn` when it is not there, or has no final reply."""
    try:
        lines, clipped = _tail(path, TRANSCRIPT_MAX_BYTES)
    except OSError:
        raise _NoTurn("no_transcript") from None
    entries = parse_entries(lines)
    at = next((i for i in range(len(entries) - 1, -1, -1) if entries[i].get("uuid") == opening["uuid"]), None)
    if at is None and not clipped:
        raise _NoTurn("no_transcript")
    opening = opening if at is None else entries[at]
    first = -1 if at is None else at
    end = next((i for i in range(first + 1, len(entries)) if _is_turn_start(entries[i])), len(entries))
    if at is None and end < len(entries):
        raise _NoTurn("no_transcript")  # which turn this is cannot be said
    reply, entry, cut = _final_reply(entries[first + 1 : end])
    record = _record_of(entries[:end])
    return _Turn(
        opening=opening,
        began=entry_epoch(opening.get("timestamp")) or 0.0,
        reply=reply,
        reply_entry=entry,
        reply_cut=cut,
        edits=tuple(edit for edit in record.edits if edit.at > first),
        commands=tuple(command for command in record.commands if command.at > first),
        conversation_edits=tuple(record.edits),
        later=end < len(entries),
        partial=at is None,
        first=not clipped
        and not opening.get("isCompactSummary")
        and not any(_is_turn_start(entry) for entry in entries[: max(first, 0)]),
        untraced=any(at > first for at in record.untraced)
        or any(
            command.lingers == math.inf or (command.at > first and _NEW_CHECKOUT_RE.search(command.command))
            for command in record.commands
        ),
        unlisted=any(at > first for at in record.unlisted),
    )


def _final_reply(entries: Sequence[Mapping[str, Any]]) -> tuple[str, str, bool]:
    """The turn's last main-thread message, whole: `transcript.fold_closing` keeps only its two ends. A message that also
    calls a tool, or Claude Code's own error notice, is not a final reply."""
    message_id, last, calls, cut = None, "", False, False
    chunks: list[str] = []
    for entry in entries:
        message = entry.get("message")
        if entry.get("type") != "assistant" or entry.get("isSidechain") or not isinstance(message, dict):
            continue
        if message.get("id") is None or message.get("id") != message_id:
            message_id, chunks, calls = message.get("id"), [], False
        content = message.get("content")
        blocks = [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
        calls |= any(block.get("type") == "tool_use" for block in blocks) or entry.get("isApiErrorMessage") is True
        text = "\n".join(
            b["text"] for b in blocks if b.get("type") == "text" and isinstance(b.get("text"), str) and b["text"].strip()
        )
        if text:
            chunks.append(text)
        last, cut = str(entry.get("uuid") or ""), message.get("stop_reason") == "max_tokens"
    if calls or not chunks:
        raise _NoTurn("no_turn")
    return "\n".join(chunks), last, cut


# ── Files and the checkout ────────────────────────────────────────────────────────────────────────────────────────


def _inside(root: str | None, path: str) -> str | None:
    """`path` relative to `root` once every link in it is resolved, or None when it leaves it or is git's own."""
    if root is None:
        return None
    real = os.path.realpath(path)
    if not real.startswith(root.rstrip(os.sep) + os.sep):
        return None
    rel = os.path.relpath(real, root)
    return None if ".git" in rel.split(os.sep) else rel


def _read_inside(root: str, rel: str) -> bytes | None:
    """A regular file of the workspace, or None when it is not there. Each part is opened under the one before with no
    link followed, so a link swapped in after `_inside` leads nowhere. OSError: it may not be read, or is too large."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        parts = rel.split(os.sep)
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        with _open_regular(parts[-1], fd) as handle:
            data = handle.read(FILE_MAX_BYTES + 1)
        if len(data) > FILE_MAX_BYTES:
            raise OSError("too large")
        return data
    except FileNotFoundError:
        return None
    finally:
        os.close(fd)


def _text_of(data: bytes | None) -> str | None:
    """A file's text with plain line ends; None when it is not text."""
    if data is None or b"\0" in data:
        return None
    try:
        return data.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return None


def _undone(text: str | None, edit: _Edit) -> str | None:
    """`text` as it was before `edit`, None for a file that was not there. `_NotOurs` when a hunk is not where, or not
    how, the edit left it. A hunk that moved is found by its lines when they are there exactly once."""
    if edit.hunks is None:
        raise _NotOurs
    lines = (text or "").split("\n")
    for hunk in reversed(edit.hunks):
        new = list(hunk.new)
        at = hunk.start - 1 if new else hunk.start
        if at < 0 or at > len(lines) or lines[at : at + len(new)] != new:
            places = [i for i in range(len(lines) - len(new) + 1) if lines[i : i + len(new)] == new] if new else []
            if len(places) != 1:
                raise _NotOurs
            at = places[0]
        lines[at : at + len(new)] = hunk.old
    before = "\n".join(lines)
    if not edit.created:
        return before
    if before.strip("\n"):
        raise _NotOurs
    return None


def line_diff(before: str, after: str, context: int) -> str:
    """The changed lines between two texts as unified hunks. The equal head and tail are taken off first, so a small
    change in a large file costs little."""
    a, b = before.split("\n"), after.split("\n")
    head = 0
    while head < min(len(a), len(b)) and a[head] == b[head]:
        head += 1
    tail = 0
    while tail < min(len(a), len(b)) - head and a[-1 - tail] == b[-1 - tail]:
        tail += 1
    head, tail = max(0, head - context), max(0, tail - context)
    a_mid, b_mid = a[head : len(a) - tail], b[head : len(b) - tail]
    out = []
    for group in difflib.SequenceMatcher(None, a_mid, b_mid).get_grouped_opcodes(context):
        i1, i2, j1, j2 = group[0][1], group[-1][2], group[0][3], group[-1][4]
        out.append(f"@@ -{i1 + head + 1},{i2 - i1} +{j1 + head + 1},{j2 - j1} @@")
        for tag, a1, a2, b1, b2 in group:
            if tag == "equal":
                out += [" " + line for line in a_mid[a1:a2]]
            else:
                out += ["-" + line for line in a_mid[a1:a2]] + ["+" + line for line in b_mid[b1:b2]]
    return "\n".join(out)


#: How a patch is asked for, before git's verb and after it, so that `own_hunks` can read it: the operator's git configuration
#: can change both names in a header.
PATCH_GIT = ("-c", "core.quotePath=false")
PATCH_SHAPE = (
    "-p", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/",
)  # fmt: skip


def own_hunks(patch: str, paths: Iterable[str]) -> dict[str, list[str]]:
    """The hunks of those of `paths` that a patch has any for.

    A PATH ASKED FOR IS NOT THE ONLY ONE ANSWERED. Git takes `config` for a file and for all that is in a folder of that name,
    `config/.env` too, with literal pathspecs as well. So each part is kept by the path its own header names, and any other is
    dropped. Every reader of a patch asks with `PATCH_GIT` and `PATCH_SHAPE` and reads the answer here."""
    asked = {f"diff --git a/{path} b/{path}": path for path in paths}
    found: dict[str, list[str]] = {}
    for part in re.split(r"^(?=diff --git )", patch, flags=re.MULTILINE):
        path = asked.get(part.split("\n", 1)[0])
        hunks = re.split(r"^(?=@@ )", part, flags=re.MULTILINE)[1:]
        if path is not None and hunks:  # a file that became a link has two parts
            found.setdefault(path, []).extend(hunks)
    return found


def _hunks_between(git: GitRunner, root: str, trees: Sequence[str], path: str, context: int) -> tuple[list[str], str]:
    """The hunks of one file in one commit, or between two, and why there are none (an omission's reason)."""
    shape = (*PATCH_SHAPE, f"-U{context}")
    out = git(root, *PATCH_GIT, "diff-tree", "--root", "--no-commit-id", *shape, *trees, "--", path)
    text = _text_of(out)
    if text is None:
        return [], "too_large" if out is None else "unreadable"
    hunks = own_hunks(text, [path]).get(path, [])
    return hunks, "" if hunks else "unreadable"  # none: binary, or only a mode


@dataclass(frozen=True)
class _Commit:
    sha: str
    at: int
    files: tuple[str, ...]


@dataclass(frozen=True)
class _Move:
    """One entry of HEAD's reflog: when, to which commit and how many parents that has, and what git called it."""

    at: int
    sha: str
    parents: int
    subject: str


@dataclass
class _Others:
    """What other sessions did in this checkout, as far as their own transcripts say: paths and times, never text."""

    #: Another live session works in the same checkout, one wrote there during the turn, or one may have, unseen.
    shared: bool = False
    wrote: dict[str, list[tuple[float, float]]] = field(default_factory=dict)
    commits: list[tuple[float, float]] = field(default_factory=list)
    #: Times in which a session of this checkout may have written what no record here shows: it has no transcript, the part
    #: is past what is read, its subagent was at work, or a command of its had not ended.
    unseen: list[tuple[float, float]] = field(default_factory=list)


def _others(sources: ReviewSources, rows: Sequence[Mapping[str, Any]], session: _Session, turn: _Turn) -> _Others:
    others, began, root = _Others(), turn.began, session.root
    if root is None:
        return others
    #: Session → since when it is here. A session that started later wrote nothing before.
    beside: dict[object, float] = {}
    for row in rows:
        if row.get("live", True) and _lineage_of(row) != session.lineage and _workspace(row)[0] == root:
            created = row.get("created_at")
            beside[row.get("session")] = float(created) if isinstance(created, (int, float)) else 0.0
    paths = sources.transcripts.paths()
    others.unseen += [(since, math.inf) for name, since in beside.items() if name not in paths]
    # A session that has ended is in no live row and may still have written here during the turn; before it, too, when the
    # turn committed what it found.
    committed = any(COMMIT_COMMAND_RE.search(command.command) for command in turn.commands)
    for name, path in paths.items():
        if name != session.name and path != session.transcript:
            _other(others, path, root, beside.get(name), began, committed=committed)
    others.shared |= bool(beside) or any(until > began for _, until in others.unseen)
    return others


def _other(others: _Others, path: str, root: str, since: float | None, began: float, *, committed: bool) -> None:
    """One other session's transcript, folded into `others`. `since`: when a live session of this checkout started."""
    here = json.dumps(root, ensure_ascii=False)[1:-1].encode("utf-8")
    needles = (here + b'"', here + b"/")
    try:
        until = math.inf if since is not None else os.stat(path).st_mtime + FILE_CLOCK_LAG_SECONDS
        if since is None and not _mentions(path, needles):
            return  # it never was in this checkout
        lines, clipped = _tail(path, CLAIMS_MAX_BYTES)
    except FileNotFoundError:
        if since is not None:
            others.unseen.append((since, math.inf))
        return  # else cleaned up, long after it was written
    except OSError:
        others.unseen.append((since or 0.0, math.inf))
        return
    # A result names the file; the call it answers may hold only a relative command.
    marks = (here, b'"tool_use"', b'"tool_result"', b"<task-notification>")
    record = _record_of(parse_entries([line for line in lines if any(mark in line for mark in marks)]))
    others.unseen += [(c.began, c.lingers) for c in record.commands if c.lingers is not None]
    if until < began and not committed:
        return  # over before the turn: only a command it left running can matter
    if clipped:
        stamps = (entry_epoch(entry.get("timestamp")) for entry in map(json_object, lines) if entry)
        others.unseen.append((0.0, min(until, next((stamp for stamp in stamps if stamp is not None), math.inf))))
    for edit in record.edits:
        rel = _inside(root, edit.path)
        if rel is not None:
            others.wrote.setdefault(rel, []).append((edit.began, edit.ended))
            others.shared |= edit.ended >= began
    others.unseen += [(start, until) for start in record.delegated]
    if since is not None:
        others.commits += [(c.began, c.ended) for c in record.commands if COMMIT_COMMAND_RE.search(c.command)]


# ── The capture ───────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Item:
    """One piece of evidence before it has an id. `raw` is the digest of the thing itself, `text` what a reviewer gets."""

    kind: str
    label: str
    text: str
    source: Mapping[str, Any]
    raw: str = ""


Omission = tuple[str, str, str]  # kind, label, reason


def path_label(path: str) -> str:
    return one_line(scrub(path)) or "a file"


@dataclass
class _Part:
    """Items that belong together (one commit, the uncommitted edits), and what was left out of them."""

    items: list[_Item] = field(default_factory=list)
    omissions: list[Omission] = field(default_factory=list)
    #: More files than one packet has places for: none was read, and no scope with this part fits.
    crowded: bool = False
    #: A file changed in what this part is of, and neither an item nor an omission may name it (module note § WHAT WAS NOT
    #: CHANGED).
    hides: bool = False

    @property
    def emptied(self) -> bool:
        """Nothing is left of it, and at least one thing was somebody else's."""
        return not self.items and any(reason == "unrelated" for _, _, reason in self.omissions)

    def leave_out(self, kind: str, label: str, reason: str) -> None:
        self.omissions.append((kind, label, reason))

    def name(self, path: str) -> str:
        """The label of a changed file. When it is not the path itself, cut or with a secret out of it, it names no file."""
        label = path_label(path)
        self.hides |= label != path
        return label

    def add(self, kind: str, label: str, text: str, source: Mapping[str, Any], raw: str = "", head: str = "") -> None:
        """Scrub, then cut, then keep: a secret is never half removed. `head` is the bridge's own line or two above the
        text and is never cut away. Blank text is no evidence."""
        whole = head + _plain(text)
        head, clean = scrub(head), scrub(_plain(text))
        if head + clean != whole:
            self.leave_out(kind, label, "secret")
        room = TEXT_MAX_BYTES[kind] - len(head.encode("utf-8"))
        clean, cut = _cut(clean, room, tail_only=kind == "test_result")
        if cut:
            self.leave_out(kind, label, "truncated")
        if (head + clean).strip():
            self.items.append(_Item(kind, label, head + clean, source, raw))
        else:
            self.leave_out(kind, label, "missing")


@dataclass
class _Capture:
    session: _Session
    later: bool
    partial: bool
    asked: _Part
    tasks: list[tuple[str, str]]
    reply: _Part
    commits: list[tuple[_Commit, _Part]] = field(default_factory=list)
    loose: _Part = field(default_factory=_Part)
    artifacts: _Part = field(default_factory=_Part)
    runs: _Part = field(default_factory=_Part)
    #: Another session's work may be in the whole turn's changes, and nothing says which.
    ambiguous: bool = False
    #: Every file of the workspace the uncommitted parts were read from, with its digest.
    files: dict[str, str] = field(default_factory=dict)
    #: Nothing of the work can be from before the turn.
    whole: bool = False

    def revision(self) -> str:
        """The whole turn's: its last commit when that is all it changed, else a digest of what it left."""
        if self.commits and not self.files:
            return self.commits[-1][0].sha
        if not self.files:
            return self.reply.items[0].raw
        if not self.commits and len(self.files) == 1 and self.artifacts.items:
            return self.artifacts.items[0].raw
        lines = [commit.sha for commit, _ in self.commits] + [f"{digest} {path}" for path, digest in sorted(self.files.items())]
        return digest_of("\n".join(lines))


def _capture(sources: ReviewSources, lineage: str, turn_id: str | None = None, strict: bool | None = None) -> _Capture:
    """One whole reading of a session's finished turn: the current one, or an older one by its id (`check_freshness`)."""
    rows = list(sources.rows())
    session = _session_of(sources, _live_row(rows, lineage), lineage)
    opening = sources.transcripts.turn_opening(session.name) or {}
    if turn_id is None or turn_id == session.turn:
        if not session.over:
            raise _NoTurn("busy")
        turn = _read_turn(session.transcript, opening)
        # The tracker read this turn at its last hook. Another opening or another closing now: it is moving.
        if turn.later or closing_of(turn.reply) != sources.transcripts.closing(session.name):
            raise _NoTurn("busy")
    else:
        turn = replace(_read_turn(session.transcript, {"uuid": turn_id}), later=True)
        if turn.partial:
            raise _NoTurn("no_transcript")
        session = replace(session, turn=turn_id)
    asked, tasks = _request_and_tasks(sources, session, turn)
    reply = _Part()
    reply.add("reply", "Final reply", turn.reply, {"from": "transcript", "entry": turn.reply_entry}, digest_of(turn.reply))
    if turn.reply_cut:
        reply.leave_out("reply", "Final reply", "truncated")
    if not reply.items:
        raise _NoTurn("no_turn")
    capture = _Capture(session, turn.later, turn.partial, asked, tasks, reply)
    if not turn.partial:
        _Work(sources, rows, session, turn, capture, strict).collect()
        _hints(sources, session, turn, capture)
        capture.whole &= turn.first and not _agreed_before(sources, session, turn)
    capture.loose.hides |= turn.partial or turn.untraced or (turn.unlisted and not session.git) or session.root is None
    return capture


def _agreed_before(sources: ReviewSources, session: _Session, turn: _Turn) -> bool:
    """Whether the checklist holds an item from before the turn: another conversation of this session may have done it."""
    since = sources.checklists.oldest_item(session.lineage) if sources.checklists is not None else None
    return since is not None and since < turn.began


#: Who a prompt is from when the rack typed it. Claude Code records one as typed by a person, and `turn_request` believes it.
_RACK_LABELS = dict(zip(RACK_TAGS, ("The rack's message", "The lead's message"), strict=True))


def _request_and_tasks(sources: ReviewSources, session: _Session, turn: _Turn) -> tuple[_Part, list[tuple[str, str]]]:
    part = _Part()
    message = turn.opening.get("message")
    raw = block_text(message.get("content") if isinstance(message, dict) else None)
    tag = rack_tag(raw)
    typed = None if tag else turn_request(dict(turn.opening))
    label = _RACK_LABELS[tag] if tag else "The message that opened the turn" if typed is None else "The operator's request"
    part.add("request", label, typed or raw, {"from": "transcript", "entry": session.turn})
    view = sources.checklists.get(session.lineage) if sources.checklists is not None else None
    if view is not None and view["items"]:
        text = "\n".join(f"- [{WRITTEN_MARK[item['state']]}] {item['text']}" for item in view["items"])
        source = {"from": "checklist", "lineage": session.lineage, "updated_at": view["updated_at"]}
        part.add("tasks", one_line(scrub(view["title"])) or "Checklist", text, source)
        return part, [(item["id"], one_line(scrub(item["text"]))) for item in view["items"]]
    return part, [("request", one_line(scrub(typed or raw)))]


def _hints(sources: ReviewSources, session: _Session, turn: _Turn, capture: _Capture) -> None:
    """The tracker's counts against what was read: tests it saw run and this reading did not are named, and prove nothing."""
    trace = None if turn.later else sources.transcripts.turn_trace(session.name)
    if trace is None:
        return
    if trace["ran_tests"] and not turn.commands:
        capture.runs.leave_out("test_result", "A test run of this turn", "missing")
        capture.loose.hides = True  # what else did this reading not see?
    capture.loose.hides |= bool(trace.get("edited_files")) and not turn.edits


def _spans(command: _Command, when: int) -> bool:
    return math.floor(command.began) <= when <= math.ceil(command.ended)


def _test_runs(commands: Iterable[_Command]) -> dict[str, list[_Command]]:
    """Each test command, and its runs in order."""
    runs: dict[str, list[_Command]] = {}
    for command in commands:
        if TEST_COMMAND_RE.search(command.command):
            runs.setdefault(" ".join(command.command.split()), []).append(command)
    return runs


def _add_runs(part: _Part, runs: Mapping[str, list[_Command]], edits: Iterable[_Edit], within: str) -> None:
    """The last run of each command with the output that answered it. `within` is what `edits` and the runs are of."""
    edited = max((edit.at for edit in edits), default=-1)
    for line, ran in runs.items():
        last, label = ran[-1], one_line(scrub(line))
        if last.text is None:
            part.leave_out("test_result", label, "missing")
            continue
        passed = read_test_result(last.text, errored=last.errored)
        whole = _plain(last.command)
        typed = scrub(whole)  # before it is cut
        if typed != whole:
            part.leave_out("test_result", label, "secret")
        head = [f"$ {_cut(typed, 1000, tail_only=False)[0]}"]
        head.append(f"Read as: {'passed' if passed else 'unclear' if passed is None else 'failed'}")
        if len(ran) > 1:
            head.append(f"The last of {len(ran)} runs of this command in the {within}.")
        if last.at < edited:
            head.append(f"The {within} edited files after this run.")
        if last.partial:
            part.leave_out("test_result", label, "truncated")
        source = {"from": "transcript", "call": last.call}
        part.add("test_result", label, last.text, source, head="\n".join(head) + "\n\n")


class _Work:
    """What one turn changed, tested and delivered (module note § WHOSE EDIT IS IT)."""

    def __init__(
        self,
        sources: ReviewSources,
        rows: Sequence[Mapping[str, Any]],
        session: _Session,
        turn: _Turn,
        into: _Capture,
        strict: bool | None = None,
    ) -> None:
        self.session, self.turn, self.into = session, turn, into
        self.root = session.root or ""
        self._git = sources.git
        self.others = _others(sources, rows, session, turn)
        self.head = self._ask("rev-parse", "--verify", "HEAD")
        #: Path → its two status letters. None: git could not say.
        self.dirty = self._status() if session.git else {}
        self.unclear_commit = False
        #: Git did not list what it was asked for.
        self.blind = False
        #: The checkout held changes from before the turn.
        self.older = False
        #: Whether a commit's files are held to what this conversation wrote (module note § NOTHING FOREIGN GOES IN).
        self.strict = (self.others.shared or bool(self.others.unseen)) if strict is None else strict

    def _ask(self, *args: str) -> str | None:
        out = self._git(self.root, *args) if self.session.git else None
        return None if out is None else out.decode("utf-8", "replace").strip()

    def _paths(self, *args: str) -> list[str]:
        out = self._git(self.root, *args) if self.session.git else None
        self.blind |= self.session.git and out is None
        return [os.fsdecode(path) for path in (out or b"").split(b"\0") if path]

    def _status(self) -> dict[str, str] | None:
        out = self._git(
            self.root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", "--ignore-submodules=all"
        )
        if out is None:
            return None
        return {os.fsdecode(entry[3:]): entry[:2].decode("ascii", "replace") for entry in out.split(b"\0") if len(entry) > 3}

    def collect(self) -> None:
        edits: dict[str, list[_Edit]] = {}
        outside = set()
        for edit in self.turn.edits:
            rel = _inside(self.session.root, edit.path)
            if rel is None:
                outside.add(edit.path)
            else:
                edits.setdefault(rel, []).append(edit)
        if outside:
            count = f"{len(outside)} files" if len(outside) > 1 else "A file"
            self.into.loose.leave_out("change", f"{count} outside this session's workspace", "unreadable")
            self.into.loose.hides = True
        moves = self._moves()
        commits = self._commits(moves)
        for commit in commits:
            part = self._commit_part(commit)
            self.into.commits.append((commit, part))
            self.into.ambiguous |= part.emptied  # none of it is known to be this turn's: whose turn is it then?
        loose = {}
        for path, made in edits.items():
            # What a commit of this turn holds is that commit's evidence, not the file's.
            since = max((commit.at for commit in commits if path in commit.files), default=-1)
            left = [edit for edit in made if edit.at > since]
            if left:
                loose[path] = left
        tracked = set(self._paths("ls-files", "-z", "--", *loose)) if loose else set()
        for path in sorted(loose):
            self._loose(path, loose[path], tracked=path in tracked)
        self._unexplained(set(loose))
        if self.unclear_commit:
            self.into.loose.leave_out("change", "A commit this turn ran that its checkout does not show", "missing")
            self.into.ambiguous |= self.others.shared
        self._tests(commits)
        if self.session.git:
            submodules = os.path.lexists(os.path.join(self.root, ".gitmodules"))  # `_status` leaves them out
            unseen = self.unclear_commit or self.blind or submodules or self._moved_otherwise(moves, commits)
            self.into.loose.hides |= unseen
            self.into.whole = not self.older and self._from_a_base(moves)

    # -- commits ---------------------------------------------------------------

    def _moves(self) -> list[_Move]:
        """Every move of HEAD its reflog keeps, oldest first."""
        log = self._ask("log", "-g", f"-n{REFLOG_ENTRIES}", "--date=unix", "--format=%H%x1f%P%x1f%gd%x1f%gs", "HEAD", "--")
        moves = []
        for line in (log or "").split("\n"):
            sha, parents, name, subject = (line.split("\x1f", 3) + [""] * 4)[:4]
            when = re.search(r"@\{(\d+)", name)
            if when:
                moves.append(_Move(int(when.group(1)), sha, len(parents.split()), subject))
        return moves[::-1]

    def _moved_otherwise(self, moves: list[_Move], commits: list[_Commit]) -> bool:
        """Whether HEAD moved during the turn by anything but the turn's own commits: a pull, a rebase, a reset, a commit of
        somebody else's or of a script's. What that brought or took is in no part here. A new branch at the same commit is no
        move, and an amended commit is in the one that took its place."""
        ours, fine = {commit.sha for commit in commits}, False
        for at in range(len(moves) - 1, -1, -1):
            move = moves[at]
            if move.at < math.floor(self.turn.began):
                return False
            stayed = move.subject.startswith("checkout:") and at > 0 and moves[at - 1].sha == move.sha
            replaced = fine and moves[at + 1].subject.startswith("commit (amend)")
            fine = move.sha in ours or stayed or replaced
            if not fine:
                return True
        return True  # where HEAD was before the turn is not known

    def _from_a_base(self, moves: list[_Move]) -> bool:
        """Whether the turn started at a commit of a base branch: on any other, the work may be older than the turn."""
        start = next((move.sha for move in reversed(moves) if move.at < math.floor(self.turn.began)), None)
        if start is None:
            return False
        asked = ("for-each-ref", "--count=1", "--format=%(refname)")
        base = next((refs for refs in _BASE_REFS if self._ask(*asked, *refs)), ())
        return bool(base) and bool(self._ask(*asked, f"--contains={start}", *base))

    def _commits(self, moves: list[_Move]) -> list[_Commit]:
        """The turn's commits, oldest first: HEAD's reflog entries made while one of its `git commit` calls ran."""
        ran = [command for command in self.turn.commands if COMMIT_COMMAND_RE.search(command.command)]
        if not ran or not self.session.git:
            self.unclear_commit = any(command.text is not None and not command.errored for command in ran)
            return []
        entries = [(move.at, move.sha, move.parents) for move in moves if move.subject.startswith("commit")]
        found: list[_Commit] = []
        gone = False
        for number, command in enumerate(ran):
            made = [entry for entry in entries if _spans(command, entry[0])]
            # The reflog counts whole seconds, so two quick commits of this turn stand in each other's window.
            room = len(COMMIT_COMMAND_RE.findall(command.command))
            ours = room + sum(
                len(COMMIT_COMMAND_RE.findall(later.command))
                for later in ran[number + 1 :]
                if any(_spans(later, entry[0]) for entry in made)
            )
            printed = [entry for entry in made if re.search(rf"\b{entry[1][:7]}[0-9a-f]*\b", command.text or "")]
            theirs = any(math.floor(a) <= entry[0] <= math.ceil(b) for entry in made for a, b in self.others.commits)
            mine = printed or ([] if theirs or len(made) > ours else made[:room])
            if not mine and (made or (command.text is not None and not command.errored)):
                self.unclear_commit = True
            entries = [entry for entry in entries if entry not in mine]
            for _, sha, joined in mine:
                if not self._reachable(sha):
                    gone = True  # amended, rebased or thrown away
                    continue
                if joined > 1:
                    self.into.loose.leave_out("change", f"Merge commit {sha[:12]}", "unrelated")
                    continue
                files = self._paths("diff-tree", "-r", "--root", "--no-commit-id", "--name-only", "--no-renames", "-z", sha)
                found.append(_Commit(sha, command.at, tuple(files)))
        self.unclear_commit |= gone and not found  # with another commit there, it is the one that took its place
        return found

    def _reachable(self, sha: str) -> bool:
        if self._ask("merge-base", "--is-ancestor", sha, "HEAD") is not None:
            return True
        return bool(self._ask("for-each-ref", "--count=1", "--format=%(refname)", f"--contains={sha}"))

    def _commit_part(self, commit: _Commit) -> _Part:
        part = _Part(crowded=len(commit.files) > REVIEW_EVIDENCE_MAX)
        for path in () if part.crowded else commit.files:
            kind, label = _kind(path), part.name(path)
            if keeps_secrets(path):
                part.leave_out(kind, label, "secret")
                continue
            foreign = self.strict or path in self.others.wrote
            context = 0 if foreign else CONTEXT_LINES
            hunks, unread = _hunks_between(self._git, self.root, (commit.sha,), path, context)
            if unread:
                part.leave_out(kind, label, unread)
                continue
            if foreign:
                kept = [hunk for hunk in hunks if self._wrote(path, hunk)]
                if len(kept) < len(hunks):
                    part.leave_out(kind, label, "unrelated")
                if not kept:
                    continue
                # git repeats the nearest function's first line after the @@: a line, and maybe not ours.
                hunks = [re.sub(r"^(@@ [^@]* @@).*", r"\1", hunk) for hunk in kept]
            part.add(kind, label, "".join(hunks).rstrip("\n"), {"from": "commit", "commit": commit.sha, "path": path})
        return part

    def _wrote(self, path: str, hunk: str) -> bool:
        """Whether this conversation wrote every changed line of a commit's hunk in a file others wrote in too."""
        added, removed = set(), set()
        for edit in self.turn.conversation_edits:
            if edit.hunks is not None and _inside(self.session.root, edit.path) == path and not self._mixed(path, edit):
                for own in edit.hunks:
                    added |= {line[1:] for line in own.lines if line[:1] == "+"}
                    removed |= {line[1:] for line in own.lines if line[:1] == "-"}
        lines = hunk.split("\n")[1:]
        return all(line[1:] in added for line in lines if line[:1] == "+") and all(
            line[1:] in removed for line in lines if line[:1] == "-"
        )

    # -- what is not in a commit -------------------------------------------------

    def _loose(self, path: str, edits: list[_Edit], *, tracked: bool) -> None:
        """One file the turn edited and did not commit since: an artifact as it is, or the turn's change to it."""
        artifact = not tracked and path.lower().endswith(ARTIFACT_SUFFIXES)
        part = self.into.artifacts if artifact else self.into.loose
        kind, label = ("artifact" if artifact else _kind(path)), part.name(path)
        if keeps_secrets(path) or any(keeps_secrets(edit.path) for edit in edits):
            part.leave_out(kind, label, "secret")
            return
        try:
            data = _read_inside(self.root, path)
        except OSError:
            part.leave_out(kind, label, "unreadable")
            return
        now = _text_of(data)
        if data is not None and now is None:
            part.leave_out(kind, label, "unreadable")
            return
        try:
            before = self._before(path, now, edits)
        except _NotOurs:
            self._not_ours(part, kind, label, path, data, now, edits)
            return
        beside = self._beside(path, before, now)
        self.older |= beside
        if before == now:
            return  # undone within the turn
        foreign = path in self.others.wrote
        if beside or foreign:
            part.leave_out(kind, label, "unrelated" if self.others.shared or foreign else "truncated")
        source = {"from": "file", "path": path, "digest": digest_of(data or b"")}
        if artifact and now is not None and not (before is not None and (foreign or self.others.shared)):
            part.add(kind, label, now, source, digest_of(data or b""))
        else:
            kind = _kind(path) if artifact else kind
            context = 0 if foreign or beside else CONTEXT_LINES
            self.into.loose.add(kind, label, line_diff(before or "", now or "", context), source)
        self.into.files[path] = source["digest"]

    def _before(self, path: str, now: str | None, edits: list[_Edit]) -> str | None:
        if edits[0].created and not self.others.shared and path not in self.others.wrote:
            # Not there before, and nobody else here: all of it is new, also what the record leaves out (the text of a
            # large file, what a command did in the background).
            return None
        for edit in reversed(edits):
            if self._mixed(path, edit):
                raise _NotOurs
            now = _undone(now, edit)
        return now

    def _mixed(self, path: str, edit: _Edit) -> bool:
        """Claude Code compares the files around a Bash call: another session's write in that time is in there too, and
        one that nobody recorded cannot be told from the command's own."""
        times = (*self.others.wrote.get(path, ()), *self.others.unseen)
        return edit.bash and any(a <= edit.ended and b >= edit.began for a, b in times)

    def _beside(self, path: str, before: str | None, now: str | None) -> bool:
        """Whether the file held uncommitted changes that are not this turn's: what is left once the turn's come off is
        not what is committed, and nor is the file."""
        if not self.session.git or before is None:
            return False
        return _text_of(self._git(self.root, "cat-file", "blob", f"HEAD:{path}")) not in (before, now)

    def _not_ours(
        self, part: _Part, kind: str, label: str, path: str, data: bytes | None, now: str | None, edits: list[_Edit]
    ) -> None:
        if now is None:
            part.leave_out(kind, label, "missing")
        elif self.others.shared:
            self.into.ambiguous = True
            part.leave_out(kind, label, "unrelated")
        elif kind == "artifact":  # alone here, and the file is the delivery: what stands there is what is judged
            part.add(kind, label, now, {"from": "file", "path": path, "digest": digest_of(data or b"")}, digest_of(data or b""))
            self.into.files[path] = digest_of(data or b"")
        else:
            shown = ["\n".join(("@@ one edit @@", *hunk.lines)) for edit in edits for hunk in edit.hunks or ()]
            part.leave_out(kind, label, "truncated" if shown else "missing")
            if shown:
                calls = [edit.call for edit in edits]
                part.add(kind, label, "\n".join(shown), {"from": "transcript", "path": path, "calls": calls})
                self.into.files[path] = digest_of(data or b"")

    def _unexplained(self, explained: set[str]) -> None:
        """Every other change that landed in the checkout during the turn: another session's, or nobody's we can name."""
        if self.dirty is None:
            self.into.loose.leave_out("change", "The state of this session's checkout", "unreadable")
            self.into.loose.hides = True
            self.into.ambiguous |= self.others.shared
            return
        for path in sorted(set(self.dirty) - explained):
            self.into.loose.hides |= path.endswith("/")  # another repository: git names it and nothing in it
            if self._touched_at(path) < self.turn.began:
                self.older = True
                continue
            label = self.into.loose.name(path)
            if path in self.others.wrote:
                self.into.loose.leave_out(_kind(path), label, "unrelated")
            else:
                self.into.ambiguous |= self.others.shared
                self.into.loose.leave_out(_kind(path), label, "unrelated" if self.others.shared else "missing")

    def _touched_at(self, path: str) -> float:
        """The latest a path can have changed; of a file that is gone, the nearest directory above it."""
        place = os.path.join(self.root, path)
        while True:
            try:
                return os.lstat(place).st_ctime + FILE_CLOCK_LAG_SECONDS
            except OSError:
                parent = os.path.dirname(place)
                if parent == place:
                    return math.inf
                place = parent

    # -- tests -----------------------------------------------------------------

    def _tests(self, commits: list[_Commit]) -> None:
        """The last run of each test command with the output that answered it, and the tests those runs named."""
        runs = _test_runs(self.turn.commands)
        _add_runs(self.into.runs, runs, self.turn.edits, "turn")
        self._named_tests([ran[-1].command for ran in runs.values()], commits)

    def _named_tests(self, commands: list[str], commits: list[_Commit]) -> None:
        """A passing run proves what its tests assert, so the tests it named are evidence even when the turn left them
        alone. Read from the commit, never the disk: only a committed test is nobody's work in progress."""
        words = {word.split("::")[0].removeprefix("./") for command in commands for word in re.findall(r"[\w./:@+-]+", command)}
        words = {word for word in words if TEST_PATH_RE.search(word) and ".." not in word}
        at = commits[-1].sha if commits else self.head
        if not words or at is None:
            return
        have = {item.source.get("path") for part in (self.into.loose, *(p for _, p in self.into.commits)) for item in part.items}
        files = self._paths("ls-tree", "-r", "-z", "--name-only", "--full-tree", at)
        # As the command wrote it from the root, else from a directory below it.
        below = tuple("/" + word for word in words - set(files))
        named = [path for path in files if path in words or (below and path.endswith(below))]
        named = [path for path in named if path not in have]
        for path in named[NAMED_TESTS_MAX:]:
            self.into.runs.leave_out("test", path_label(path), "too_large")
        for path in named[:NAMED_TESTS_MAX]:
            swept = self.strict and any(path in commit.files for commit in commits)
            if swept or path in self.others.wrote or path in (self.dirty or ()):
                # Not what ran, or not ours to show: the committed text may hold what another session wrote.
                self.into.runs.leave_out("test", path_label(path), "unrelated" if self.others.shared else "missing")
                continue
            text = _text_of(self._git(self.root, "cat-file", "blob", f"{at}:{path}"))
            if text is None or keeps_secrets(path):
                self.into.runs.leave_out("test", path_label(path), "unreadable")
            else:
                self.into.runs.add("test", path_label(path), text, {"from": "commit", "commit": at, "path": path})


def _kind(path: str) -> str:
    return "test" if TEST_PATH_RE.search(path) else "change"


# ── Scopes and packets ────────────────────────────────────────────────────────────────────────────────────────────


def _target(session: _Session, scope: str, revision: str) -> Json:
    return {
        "lineage": session.lineage,
        "conversation": session.conversation,
        "turn": session.turn,
        "scope": scope,
        "revision": revision,
    }


def _parts(capture: _Capture, scope: str, revision: str) -> list[_Part]:
    """What a scope takes of the turn. What it leaves is named: the reviewer is told, not only the operator."""
    asked, reply = capture.asked, capture.reply
    if scope == "turn":
        return [asked, reply, *(part for _, part in capture.commits), capture.loose, capture.runs, capture.artifacts]
    left = _Part()
    if scope == "commit":
        chosen = next(part for commit, part in capture.commits if commit.sha == revision)
        others = [part for commit, part in capture.commits if commit.sha != revision] + [capture.loose, capture.artifacts]
        there = {item.label for item in chosen.items}
        for part in others:
            left.omissions += part.omissions
            left.omissions += [(item.kind, item.label, "missing") for item in part.items if item.label not in there]
        return [asked, reply, chosen, capture.runs, left]
    if scope == "artifact":
        artifacts = capture.artifacts
        first = [item for item in artifacts.items if item.raw == revision]
        rest = [item for item in artifacts.items if item.raw != revision]
        return [asked, _Part(first + rest, artifacts.omissions, hides=True)]
    if capture.commits or capture.loose.items or capture.loose.omissions:
        left.leave_out("change", "Every file change of this turn", "missing")
    if capture.artifacts.items or capture.artifacts.omissions:
        left.leave_out("artifact", "Every file this turn delivered", "missing")
    left.hides = True
    return [asked, reply, left]


#: The packet's order: what was asked, what was said, what was done.
_ORDER = {kind: at for at, kind in enumerate(REVIEW_EVIDENCE_KINDS)}


def _packet(capture: _Capture, scope: str, revision: str) -> tuple[Json, Json]:
    """One scope of the capture as the wire's packet, and where each item came from. `_TooLarge` when it does not fit."""
    over, whole = (
        ("commit", False) if scope == "commit" else ("turn", scope == "turn" and capture.whole and not capture.ambiguous)
    )
    target = _target(capture.session, scope, revision)
    return pack(target, capture.tasks, _parts(capture, scope, revision), over=over, whole=whole)


def pack(target: Json, tasks: Iterable[tuple[str, str]], parts: Sequence[_Part], *, over: str, whole: bool) -> tuple[Json, Json]:
    """Parts as the wire's packet about `target`, and where each item came from. `_TooLarge` when they do not fit. A LEAD
    run brings its own parts: a step's (`pin_delivery`), and its final review's (lead/final_review.py). `over` is what the
    parts are the changed files of, and `whole` whether nothing of the work is from before that."""
    items = sorted((item for part in parts for item in part.items), key=lambda item: _ORDER[item.kind])
    if len(items) > REVIEW_EVIDENCE_MAX or any(part.crowded for part in parts):
        raise _TooLarge
    evidence, provenance = [], {}
    for number, item in enumerate(items, 1):
        evidence.append(
            {"id": f"e{number}", "kind": item.kind, "label": item.label, "digest": digest_of(item.text), "text": item.text}
        )
        provenance[f"e{number}"] = dict(item.source)
    ids = {item["kind"]: item["id"] for item in reversed(evidence)}
    source = ids.get("tasks") or ids.get("request")
    omissions = list(dict.fromkeys(omission for part in parts for omission in part.omissions))
    folded = len(omissions) > REVIEW_OMISSIONS_MAX
    if folded:
        more = len(omissions) - REVIEW_OMISSIONS_MAX + 1
        omissions = [*omissions[: REVIEW_OMISSIONS_MAX - 1], ("change", f"{more} more things left out", "missing")]
    complete = not folded and not any(part.hides for part in parts)
    packet = {
        "target": target,
        "tasks": [{"id": task, "text": text, "source": source} for task, text in tasks],
        "changed_files": {"over": over, "complete": complete, "whole_work": complete and whole},
        "omissions": [{"kind": kind, "label": label, "reason": reason} for kind, label, reason in omissions],
        "evidence": evidence,
    }
    if utf8_bytes(compact_json(packet)) > REVIEW_PACKET_MAX_BYTES:
        raise _TooLarge
    return packet, provenance


def _narrower(capture: _Capture) -> list[tuple[str, str, str, str]]:
    """Every narrower scope of the turn: `(scope, revision, includes, leaves_out)`, the most telling first."""
    shared = "another session works in this checkout" if capture.ambiguous else "the whole turn does not fit one review"
    out = []
    only = len(capture.commits) == 1
    for commit, part in reversed(capture.commits):
        if part.emptied:
            continue  # only its message is this turn's: nothing to review in it
        includes = "The commit this turn made" if only else f"Commit {commit.sha[:12]} of this turn"
        out.append(
            ("commit", commit.sha, includes, f"Uncommitted edits: {shared}" if only else f"The turn's other changes: {shared}")
        )
    for item in capture.artifacts.items:
        out.append(("artifact", item.raw, one_line(f"The file {item.label}"), "The final reply and every code change"))
    out.append(("reply", capture.reply.items[0].raw, "The final reply", "Every file change"))
    seen: set[tuple[str, str]] = set()
    distinct = [one for one in out if not (one[:2] in seen or seen.add(one[:2]))]  # type: ignore[func-returns-value]
    return [*distinct[: REVIEW_CHOICES_MAX - 1], distinct[-1]] if len(distinct) > REVIEW_CHOICES_MAX else distinct


def _fits(capture: _Capture, scope: str, revision: str) -> bool:
    try:
        return packet_issue(_packet(capture, scope, revision)[0]) is None
    except _TooLarge:
        return False


def _whole(capture: _Capture) -> bool:
    return not capture.ambiguous and not capture.partial and _fits(capture, "turn", capture.revision())


Latest = Callable[[Json], "str | None"]


def _offer(capture: _Capture, latest: Latest) -> Json:
    if _whole(capture):
        target = _target(capture.session, "turn", capture.revision())
        return {"state": "ready", "target": target, "tasks": len(capture.tasks), "latest": latest(target)}
    choices = []
    for scope, revision, includes, leaves_out in _narrower(capture):
        if _fits(capture, scope, revision):
            target = _target(capture.session, scope, revision)
            choices.append({"target": target, "includes": includes, "leaves_out": leaves_out, "latest": latest(target)})
    if not choices:
        return {"state": "none", "reason": "ambiguous"}
    return {"state": "narrow", "why": "shared_checkout" if capture.ambiguous else "too_large", "choices": choices}


# ── The three calls ───────────────────────────────────────────────────────────────────────────────────────────────


def _no_latest(_target: Json) -> None:
    return None


def resolve_target(sources: ReviewSources, lineage: str, latest: Latest = _no_latest) -> Json:
    """What of a session can be reviewed now: the offer of `GET /reviews/offer`. `latest` is the newest audit of a
    target, the review store's to know. EvidenceRefused (`unknown_session`) when no live session has that lineage."""
    if not isinstance(lineage, str) or not LINEAGE.fullmatch(lineage):
        raise EvidenceRefused("unknown_session", "evidence_missing", "That is not a lineage id")
    try:
        return _offer(_capture(sources, lineage), latest)
    except _NoTurn as nothing:
        return {"state": "none", "reason": nothing.reason}


def _refused(message: str, code: str, reason: str, offer: Json) -> EvidenceRefused:
    return EvidenceRefused(code, reason, message, offer)


def _pin(sources: ReviewSources, target: Json, latest: Latest) -> tuple[Json, Json]:
    """One capture held to one target: its packet, or the refusal that says what is there instead."""
    try:
        capture = _capture(sources, target["lineage"])
    except _NoTurn as nothing:
        offer = {"state": "none", "reason": nothing.reason}
        if nothing.reason == "busy":
            raise _refused("The turn is not over", "not_finished", "evidence_changed", offer) from None
        raise _refused("The turn cannot be read", "stale_target", "evidence_missing", offer) from None
    session, scope, revision = capture.session, target["scope"], target["revision"]
    same_turn = target == _target(session, scope, revision)
    if same_turn and scope == "turn" and (capture.ambiguous or capture.partial):
        message = (
            "This turn's edits cannot be told apart from another session's"
            if capture.ambiguous
            else "The turn is too long to read whole"
        )
        raise _refused(
            message, "needs_scope", "evidence_changed" if capture.ambiguous else "evidence_too_large", _offer(capture, latest)
        )
    there = [(scope_, revision_) for scope_, revision_, _, _ in _narrower(capture)] + [("turn", capture.revision())]
    if not same_turn or (scope, revision) not in there:
        raise _refused("The work has changed since it was offered", "stale_target", "evidence_changed", _offer(capture, latest))
    try:
        packet, provenance = _packet(capture, scope, revision)
    except _TooLarge:
        code = "needs_scope" if scope == "turn" else "stale_target"
        raise _refused("The evidence does not fit one review", code, "evidence_too_large", _offer(capture, latest)) from None
    if packet_issue(packet) is not None:
        raise _refused("The turn has nothing to check", "stale_target", "evidence_missing", _offer(capture, latest))
    return packet, provenance


def collect_evidence(sources: ReviewSources, target: object, latest: Latest = _no_latest) -> PinnedEvidence:
    """The packet of an offered target, pinned. The whole turn is read twice, the session's identity with it, and the
    packet is kept only when both readings are the same evidence of the same target. EvidenceRefused otherwise."""
    wanted = clean_target(target)
    if wanted is None:
        raise EvidenceRefused("invalid", "evidence_missing", "That is not a review target")
    packet, provenance = _pin(sources, wanted, latest)
    again, _ = _pin(sources, wanted, latest)
    digest = evidence_digest(packet["evidence"])
    if evidence_digest(again["evidence"]) != digest or again["tasks"] != packet["tasks"]:
        offer = resolve_target(sources, wanted["lineage"], latest)
        raise _refused("The work changed while it was read", "stale_target", "evidence_changed", offer)
    for name in ("complete", "whole_work"):  # a doubt of either reading is one
        packet["changed_files"][name] &= again["changed_files"][name]
    return PinnedEvidence(packet, digest, provenance, sources.clock())


def check_freshness(sources: ReviewSources, target: object, digest: str | None = None) -> Json:
    """Whether the work is still what was reviewed (`review_freshness_schema`). `digest` is the packet's own. What moved
    is said in this order: the commit or digest, a later turn, other evidence. `unknown` whenever the source cannot be
    read any more: never `current`."""
    checked_at = sources.clock()
    unknown = {"state": "unknown", "checked_at": checked_at}
    wanted = clean_target(target)
    if wanted is None:
        return unknown
    revision = wanted["revision"]

    def stale(moved: str, now: str | None) -> Json:
        return {"state": "stale", "checked_at": checked_at, "moved": moved, "now": now}

    try:
        session = _session_of(sources, _live_row(list(sources.rows()), wanted["lineage"]), wanted["lineage"])
        if session.conversation != wanted["conversation"]:
            return unknown  # its transcript is no longer the session's: nothing here can say
        capture = _capture(sources, wanted["lineage"], wanted["turn"])
    except (EvidenceRefused, _NoTurn):
        return unknown
    if wanted["scope"] == "artifact":
        there = [item.raw for item in capture.artifacts.items]
        if revision not in there:
            return stale("revision", there[0] if len(there) == 1 else None)
    elif wanted["scope"] != "reply":
        now = _revision_now(sources, capture, wanted["scope"], revision)
        if now != revision:
            return stale("revision", now)
    if capture.later:
        return stale("turn", revision)
    if digest is not None and not _same_evidence(sources, capture, wanted, digest):
        return stale("evidence", revision)
    return {"state": "current", "checked_at": checked_at}


def _same_evidence(sources: ReviewSources, capture: _Capture, target: Json, digest: str) -> bool:
    """Whether the target's packet still has this digest. A commit is shown in fewer lines while another session shares the
    checkout, so one that came or went since is tried both ways: it is not a change of the work."""

    def same(one: _Capture) -> bool:
        try:
            return evidence_digest(_packet(one, target["scope"], target["revision"])[0]["evidence"]) == digest
        except _TooLarge:
            return False

    if same(capture):
        return True
    if not capture.commits:
        return False
    try:
        return any(same(_capture(sources, target["lineage"], target["turn"], strict)) for strict in (True, False))
    except (EvidenceRefused, _NoTurn):
        return False


def _revision_now(sources: ReviewSources, capture: _Capture, scope: str, revision: str) -> str | None:
    """The revision that stands where the target's was: its own while the files of its commit are at HEAD as the commit
    left them, whoever committed since. Else HEAD, or the digest of what the turn's files are now. None: neither."""
    commits = [commit for commit, _ in capture.commits]
    if scope == "turn":
        if capture.revision() != revision:
            return capture.revision()
        if not commits:
            return revision
    else:
        commits = [commit for commit in commits if commit.sha == revision]
    root = capture.session.root or ""
    out = sources.git(root, "rev-parse", "--verify", "HEAD")
    head = (out or b"").decode("ascii", "replace").strip()
    if commits and head:
        last, files = commits[-1].sha, sorted({path for commit in commits for path in commit.files})
        if head == last or sources.git(root, "diff-tree", "-r", "--name-only", "-z", last, head, "--", *files) == b"":
            return revision
    return head if FINDING_REVISION_RE.fullmatch(head) and head != revision else None


# ── What a LEAD step delivered ────────────────────────────────────────────────────────────────────────────────────────
# A step is more than one turn, and what it delivered is a commit or a saved text: neither moves, so nothing here waits for
# the worker's turn to be over and one reading is enough. Which step, and when: owned by lead/step_review.py.


def delivered_change(git: GitRunner, root: str, base: str, head: str) -> tuple[_Part, list[str]]:
    """Every file that differs between two commits, in path order, and their paths."""
    listed = git(root, "diff-tree", "-r", "--name-only", "--no-renames", "-z", base, head)
    if listed is None:
        raise EvidenceRefused("stale_target", "evidence_missing", "The delivered commit cannot be read")
    part, paths = _Part(), [os.fsdecode(name) for name in listed.split(b"\0") if name]
    for number, path in enumerate(paths):
        kind, label = _kind(path), part.name(path)
        if number >= REVIEW_EVIDENCE_MAX:
            part.leave_out(kind, label, "too_large")
            continue
        hunks, unread = ([], "secret") if keeps_secrets(path) else _hunks_between(git, root, (base, head), path, CONTEXT_LINES)
        if unread:
            part.leave_out(kind, label, unread)
        else:
            source = {"from": "commit", "commit": head, "base": base, "path": path}
            part.add(kind, label, "".join(hunks).rstrip("\n"), source)
    return part, paths


def whole_branch(ask: Callable[..., bytes | None], tip: str, fork: str, head: str, files: Iterable[str]) -> bool:
    """Whether `files`, all that differs between `fork` and `head`, is all a branch ever delivered to the base at `tip`. A
    branch that was merged once and went on leaves its base at a commit of its own, not on the base's first-parent line. One
    that was squashed, took the base in again and went on has a commit that touched a file which no longer differs. In both,
    what landed before is in no diff. A change the branch took back reads the same, and is a doubt too."""
    line = ask("rev-list", "--first-parent", f"{fork}..{tip}")
    touched = ask("log", "--no-merges", "--no-renames", "--format=", "--name-only", "-z", f"{fork}..{head}", "--")
    if line is None or touched is None:
        return False
    after = line.decode("ascii", "replace").split()
    left_at = ask("rev-parse", "--verify", f"{after[-1]}^1" if after else f"{tip}^{{commit}}")
    if (left_at or b"").decode("ascii", "replace").strip() != fork:
        return False
    return {os.fsdecode(path) for path in touched.split(b"\0") if path} <= set(files)


def conversation_runs(transcript: str | None) -> _Part:
    """The newest test runs of a whole conversation, which may still be going on."""
    part = _Part()
    try:
        lines, clipped = _tail(transcript, TRANSCRIPT_MAX_BYTES) if transcript is not None else ([], False)
    except OSError:
        lines, clipped = [], True
    record = _record_of(parse_entries(lines))
    runs = _test_runs(record.commands)
    newest = sorted(runs, key=lambda line: runs[line][-1].at)[-CONVERSATION_RUNS_MAX:]
    _add_runs(part, {line: runs[line] for line in newest}, record.edits, "conversation")
    if clipped or len(runs) > len(newest):
        part.leave_out("test_result", "Older test runs of this conversation", "too_large")
    if not runs:
        part.leave_out("test_result", "A test run of this conversation", "missing")
    return part


def pin_delivery(
    target: Json, tasks: Sequence[tuple[str, str]], parts: Sequence[_Part], spare: _Part, captured_at: float, *, whole: bool
) -> PinnedEvidence:
    """The packet of a LEAD step's delivery. `whole`: owned by `pack`. When it does not fit, the largest items of `spare` (one of `parts`) are left out by name until
    it does: a task whose proof went is then unproven, never held."""
    while True:
        try:
            packet, provenance = pack(target, tasks, parts, over="step", whole=whole)
            break
        except _TooLarge:
            if not spare.items:
                raise EvidenceRefused("stale_target", "evidence_too_large", "The delivery does not fit one review") from None
            largest = max(spare.items, key=lambda item: utf8_bytes(item.text))
            spare.items.remove(largest)
            spare.leave_out(largest.kind, largest.label, "too_large")
    if packet_issue(packet) is not None:
        raise EvidenceRefused("stale_target", "evidence_missing", "The delivery has nothing to check")
    return PinnedEvidence(packet, evidence_digest(packet["evidence"]), provenance, captured_at)


# ── The wire's own checks ─────────────────────────────────────────────────────────────────────────────────────────


def clean_target(value: object) -> Json | None:
    """A target exactly as the wire takes it back, or None. A field beside the five is refused: a name or a path in a
    request picks nothing (`requested_target_schema`)."""
    if (
        not isinstance(value, dict)
        or set(value) != set(TARGET_FIELDS)
        or not all(isinstance(value[name], str) for name in TARGET_FIELDS)
    ):
        return None
    scope, revision = value["scope"], value["revision"]
    if not LINEAGE.fullmatch(value["lineage"]) or not _stamp(value["conversation"]) or not _stamp(value["turn"]):
        return None
    if scope not in REVIEW_SCOPES or not FINDING_REVISION_RE.fullmatch(revision):
        return None
    if scope != "turn" and (scope == "commit") == (REVIEW_DIGEST_RE.fullmatch(revision) is not None):
        return None
    return {name: value[name] for name in TARGET_FIELDS}


def _is_line(value: object) -> bool:
    return isinstance(value, str) and value != "" and one_line(value) == value


def _is_changed_files(value: object) -> bool:
    """`review_changed_files_schema`. A packet from before the field has none."""
    if not isinstance(value, dict) or set(value) != set(REVIEW_CHANGED_FIELDS) or value["over"] not in REVIEW_CHANGED_OVER:
        return False
    complete, whole = value["complete"], value["whole_work"]
    return isinstance(complete, bool) and isinstance(whole, bool) and (complete or not whole)


def packet_issue(packet: Mapping[str, Any]) -> str | None:
    """Why this is not a packet (`review_packet_schema`), or None. Asked of every packet before it is offered or pinned,
    so a gap in the capture is a refusal here and never a surprise at the launch. The message quotes nothing."""
    if clean_target(packet["target"]) is None:
        return "the target is not one"
    tasks, evidence, omissions = packet["tasks"], packet["evidence"], packet["omissions"]
    if (
        not 1 <= len(tasks) <= REVIEW_TASKS_MAX
        or not 1 <= len(evidence) <= REVIEW_EVIDENCE_MAX
        or len(omissions) > REVIEW_OMISSIONS_MAX
    ):
        return "a list is empty or too long"
    ids = [item["id"] for item in evidence]
    if len(set(ids)) < len(ids) or len({task["id"] for task in tasks}) < len(tasks):
        return "an id is there twice"
    for item in evidence:
        if (
            not REVIEW_EVIDENCE_ID_RE.fullmatch(item["id"])
            or item["kind"] not in REVIEW_EVIDENCE_KINDS
            or not _is_line(item["label"])
        ):
            return "an evidence item is malformed"
        if not item["text"].strip(" \t\r\n") or digest_of(item["text"]) != item["digest"]:
            return "an evidence digest is not of its text"
    for task in tasks:
        if not ITEM_ID.fullmatch(task["id"]) or not _is_line(task["text"]) or task["source"] not in ids:
            return "a task is malformed, or comes from evidence that is not in the packet"
    for left in omissions:
        if (
            left["kind"] not in REVIEW_EVIDENCE_KINDS
            or left["reason"] not in REVIEW_OMISSION_REASONS
            or not _is_line(left["label"])
        ):
            return "an omission is malformed"
    if "changed_files" in packet and not _is_changed_files(packet["changed_files"]):
        return "what the list of changed files is worth is malformed"
    return "the packet is too large" if utf8_bytes(compact_json(packet)) > REVIEW_PACKET_MAX_BYTES else None
