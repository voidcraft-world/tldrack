"""A session's branch, or its last finished turn, pinned: what can be reviewed, the packet a reviewer gets, and whether the
work moved since.

THE WIRE is `schemas/src/reviews.ts`: the target, the offer, the packet, its omissions, the freshness and every bound.
The constants below are its Python twin, pinned by `schemas/tests/twins.test.ts` (what other review modules need too:
owned by `review_wire.py`); `schemas/tests/fixtures/reviews.json` is replayed against `packet_issue`, `clean_target` and
`evidence_digest`. This module owns the evidence and nothing after it: no launch, no store, no route.

A PULL REQUEST of the session is the third thing there is to review, and the only one that outlives its checkout: owned by
`review_pulls.py` — see the note there.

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

THE BRANCH. The review a session gets by default is of all it did: what a pull request of its branch would show, against
everything it was asked. It is offered beside the last turn when the checkout is on a branch that is no base branch, has work of
this session since it left the base, and no other live session works there. In every other case the last turn is all there is.
  · THE CHANGE is one difference per file, from where the branch left its base to the file as it is now (`review_branch.py`: the
    fork, a branch that landed, who made a commit). An uncommitted file is shown as far as this conversation's own record
    explains it; the rest of it, and any other, is named. A commit that this session is not known to have made (from before it,
    from another checkout, picked or merged from one) adds only the lines the conversation's record has too.
  · THE CLAIMS are the checklist's items, or one: that it does what the operator asked, as their later messages left it. Every
    message they typed is evidence, numbered, also one typed during a turn, an answer to a question and the words of a refusal.
    The rack's and a lead's have their own label; another agent's are only named, and so are messages that cannot be read.
  · WHAT DOES NOT FIT is left out by name, the largest files first, and the offer says all of it before anything is sent.

NOTHING FOREIGN GOES IN. Where another session wrote in the same file, only the changed lines are shown, with no context,
and in a commit only the hunks this conversation wrote. In a shared checkout every file of a commit is held to that,
claimed by somebody or not: a session whose transcript is not read claims nothing. Nor is a Bash command's diff proof while
such a session, another session's subagent, or a command of its that had not ended, may have been writing: the diff is of
the files, not of the command. The rest is an omission with a path and no text.

WHAT IS READ. The session's own transcript (inside `transcript.py`'s fence; a Codex session's rollout inside `codex_rollout.py`'s,
put in the same entries by `review_codex.py`), its checklist, git objects of its checkout,
and files this turn wrote, inside that checkout, opened part by part with no link followed. No request names a path. A
file that keeps secrets is never read into a packet, and text that looks like one is replaced before anything is cut,
counted or digested: the reviewer's sandbox is not trusted to keep it. A file that has the lines of one, because it was renamed
or copied, is left out of a branch too, also one that git ignores: those files are read to be compared, and nothing of them goes
anywhere (`KnownSecrets`). When one cannot be read, whatever may be a copy of it is held back.

NOTHING IS CUT SILENTLY. Every part has a cap, and a cut or a missing part is an omission the reviewer is told of. A turn
that does not fit whole is offered in parts; a part that does not fit is `evidence_too_large`. The transcript's counts
(`turn_trace`) are hints: they can add an omission, never evidence.

WHAT WAS NOT CHANGED. A file nobody touched has no evidence, so the packet says what its list of changed files is worth, and
the reviewer may read an absence only then. The list is every path that a `change`, `test` or `artifact` of the packet names,
shown or left out. `changed_files` has three words of it, made by `pack` for every kind of review and never from what an agent
says:
  · `over`: a pull request, a session's branch, a turn, a commit, a LEAD step's delivery or a LEAD run.
  · `complete`: the list names every file changed in that span. Anything that may hide one makes it false (`_Part.hides`): an
    omission that names no file, a name that was cut or had a secret in it, a folded list, git that did not answer, a HEAD
    that moved by more than this turn's own commits, a subagent, a command with no recorded end, and outside git any tool
    that is not known to write nothing. A shell command is no doubt by itself: what it changed in a checkout, git says.
  · `whole_work`: nothing of the work can be from before the span. A turn is all of it only when it opened its conversation, on
    a base branch, in a checkout with no older change and with no older checklist. A commit never is. A branch is only when
    nothing that was asked can have been done anywhere else (`_BranchWork.whole`): all of it was asked after the branch was cut
    from its base, in a conversation read from its beginning, every commit is that conversation's, it made none that the branch
    does not have, and no part of the branch landed before.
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
from collections import Counter, deque
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any, BinaryIO

from tldrack.checklists import ITEM_ID, LINEAGE, WRITTEN_MARK, ChecklistStore
from tldrack.checkouts import checkout_root
from tldrack.findings import FINDING_REVISION_RE, FINDING_STAMP_RE, compact_json, utf8_bytes
from tldrack.ledger import claude_fold
from tldrack.ledger.claude_fold import block_text
from tldrack.ledger.relay import rack_tag
from tldrack.open_work import turn_request
from tldrack.pane_typist import RACK_TAGS
from tldrack.permission_ledger import REDACTED, REJECT_MARKER
from tldrack.review_branch import (
    BASE_REFS,
    Branch,
    BranchCommit,
    GitRunner,
    Move,
    branch_of,
    commits_between,
    made_in,
    reflog,
    whole_branch,
)
from tldrack.review_codex import Rollout, read_rollout
from tldrack.review_wire import (
    REVIEW_DIGEST_RE,
    REVIEW_PACKET_MAX_BYTES,
    REVIEW_PULL_TURN_RE,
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
REVIEW_SCOPES = ("pull_request", "branch", "turn", "commit", "artifact", "reply")
REVIEW_EVIDENCE_KINDS = ("request", "tasks", "reply", "change", "test", "test_result", "artifact")
REVIEW_OMISSION_REASONS = ("missing", "truncated", "too_large", "secret", "unrelated", "unreadable")
REVIEW_CHANGED_OVER = ("pull_request", "branch", "turn", "commit", "step", "run")
REVIEW_CHANGED_FIELDS = ("over", "complete", "whole_work")
REVIEW_NO_OFFER_REASONS = ("busy", "no_turn", "no_transcript", "unsupported_client", "ambiguous")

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
#: UTF-8 bytes of all the messages of a session's branch: the first and the newest stay.
MESSAGES_MAX_BYTES = 96 * 1024
#: Files that keep secrets whose lines are looked for in what a branch would show.
SECRET_FILES_MAX = 128
IGNORED_LOOK_MAX = 20_000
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
    on every call. `conversation_of` is the conversation a session's hooks named (its session record). `kind_of` is the
    client a row's `profile` launches (`ProfileRegistry.kind_of`), None when nothing says. `rollout_of` is where a Codex
    profile keeps a conversation, inside its fence."""

    rows: Callable[[], Iterable[Mapping[str, Any]]]
    conversation_of: Callable[[str], object]
    transcripts: TranscriptTracker
    checklists: ChecklistStore | None = None
    git: GitRunner = run_git
    clock: Callable[[], float] = time.time
    kind_of: Callable[[object], str | None] = lambda _profile: None
    rollout_of: Callable[[object, str], str | None] = lambda _profile, _conversation: None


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
    #: The entry that opened its current turn.
    opening: Mapping[str, Any]
    #: A Codex session's conversation, and whether its start was left out. None: `transcript` is Claude Code's.
    rollout: tuple[Rollout, bool] | None = None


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
    # Another client's session is told so, and not that its file is broken: waiting or another turn never changes it. An
    # unknown client is judged by its transcript, as before.
    kind = sources.kind_of(row.get("profile"))
    if kind not in (None, "claude", "codex"):
        raise _NoTurn("unsupported_client")
    if kind == "codex":
        return _codex_session(sources, row, lineage)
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
    return _Session(name, lineage, str(conversation), str(turn), path, root, git, over, opening)


def _codex_session(sources: ReviewSources, row: Mapping[str, Any], lineage: str) -> _Session:
    """`_session_of` for Codex. No tracker follows its rollout, so the rollout itself says what the current turn is."""
    if row.get("fresh"):
        raise _NoTurn("no_turn")
    path, rollout, clipped = _rollout_of(sources, row)
    opening = rollout.opening
    if opening is None:
        # In a part of the file with no prompt in it, the turn began before that part.
        raise _NoTurn("no_transcript" if clipped else "no_turn")
    if not _stamp(opening["uuid"]):
        raise _NoTurn("no_transcript")
    root, git = _workspace(row)
    # After a restart of the bridge a Codex row is `unknown` until its next hook, and its rollout still says the turn ended.
    over = row.get("state") in ("free", "unknown") and not rollout.running
    conversation = opening["sessionId"]
    return _Session(
        row["session"], lineage, conversation, opening["uuid"], path, root, git, over, opening, rollout=(rollout, clipped)
    )


def _rollout_of(sources: ReviewSources, row: Mapping[str, Any]) -> tuple[str, Rollout, bool]:
    """Where a Codex session's conversation is, what it says, and whether its start was left out."""
    conversation = sources.conversation_of(row["session"])
    path = (
        sources.rollout_of(row.get("profile"), conversation) if isinstance(conversation, str) and _stamp(conversation) else None
    )
    if path is None:
        raise _NoTurn("no_transcript")
    try:
        lines, clipped = _tail(path, TRANSCRIPT_MAX_BYTES)
    except OSError:
        raise _NoTurn("no_transcript") from None
    rollout = read_rollout(parse_entries(lines), str(conversation))
    if rollout is None:
        raise _NoTurn("no_transcript")
    return path, rollout, clipped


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
class _Message:
    """One thing the session was told: who said it, when, and its text."""

    who: str
    at: float
    text: str


@dataclass(frozen=True)
class _Conversation:
    """The turn's whole conversation up to its end: what a branch is checked against."""

    #: What the operator, the rack and a lead said, oldest first.
    messages: tuple[_Message, ...]
    commands: tuple[_Command, ...]
    #: When its first entry was written.
    began: float
    #: Why older messages may be missing from it, in the omission's own words. None: it is there from its beginning.
    earlier: str | None
    clipped: bool
    #: Another agent wrote to it. What it said is another session's text, so it is only named.
    others: bool
    #: As in `_Turn`, over all of it.
    untraced: bool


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
    conversation: _Conversation


def _hold_to_regular(mode: int) -> None:
    if not stat.S_ISREG(mode):
        raise (IsADirectoryError if stat.S_ISDIR(mode) else OSError)("not a regular file")


def _open_regular(path: str, dir_fd: int | None = None, *, follow: bool = False) -> BinaryIO:
    """A regular file to read, through a link only when told to. Nothing else is ever opened: to open a pipe, even without
    waiting, wakes whoever waits to write to it, and to close it again breaks their pipe. It is looked at once more when open,
    as it can have been replaced meanwhile, and before it is wrapped: `os.fdopen` refuses a folder and leaves it open."""
    _hold_to_regular(os.stat(path, dir_fd=dir_fd, follow_symlinks=follow).st_mode)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | (0 if follow else os.O_NOFOLLOW), dir_fd=dir_fd)
    try:
        _hold_to_regular(os.fstat(fd).st_mode)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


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


def _entries_of(session: _Session) -> tuple[Sequence[Json], bool]:
    """What was read of a session's conversation, and whether its start was left out."""
    if session.rollout is not None:
        return session.rollout[0].entries, session.rollout[1]
    try:
        lines, clipped = _tail(session.transcript, TRANSCRIPT_MAX_BYTES)
    except OSError:
        raise _NoTurn("no_transcript") from None
    return parse_entries(lines), clipped


def _read_turn(session: _Session, opening: Mapping[str, Any]) -> _Turn:
    """The turn `opening` opened, from its transcript's end. `_NoTurn` when it is not there, or has no final reply."""
    entries, clipped = _entries_of(session)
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
        conversation=_conversation_of(entries[:end], record, opening, clipped=clipped),
    )


#: Who a prompt is from when the rack typed it. Claude Code records one as typed by a person, and `turn_request` believes it.
_RACK_LABELS = dict(
    zip(
        RACK_TAGS,
        ("The rack's message", "The lead's message", "The rack's message", "Another session's message"),
        strict=True,
    )
)
_OPERATOR = "The operator's request"
_OTHER = "another agent"
_CLEAR = "/clear"


def _conversation_of(
    entries: Sequence[Mapping[str, Any]], record: _Record, opening: Mapping[str, Any], *, clipped: bool
) -> _Conversation:
    messages: list[_Message] = []
    earlier = "Messages from before the part of this conversation that was read" if clipped else None
    others = False
    for entry in entries:
        if entry.get("isCompactSummary"):  # what a model wrote of the messages before it
            earlier = earlier or (None if messages else "Messages from before this conversation was summarized")
            continue
        for who, text in _said_in(entry):
            if who == _OPERATOR and text.split()[:1] == [_CLEAR]:
                earlier = earlier or (None if messages else "Messages from before this conversation was cleared")
            elif who == _OTHER:
                others = True
            else:
                messages.append(_Message(who, entry_epoch(entry.get("timestamp")) or 0.0, text))
    if clipped and all(entry.get("uuid") != opening.get("uuid") for entry in entries):
        said = [_Message(who, entry_epoch(opening.get("timestamp")) or 0.0, text) for who, text in _said_in(opening)]
        messages = [one for one in said if one.who != _OTHER] + messages
    stamps = (entry_epoch(entry.get("timestamp")) for entry in entries)
    untraced = bool(record.untraced) or any(
        command.lingers == math.inf or _NEW_CHECKOUT_RE.search(command.command) for command in record.commands
    )
    began = next((stamp for stamp in stamps if stamp is not None), 0.0)
    return _Conversation(tuple(messages), tuple(record.commands), began, earlier, clipped, others, untraced)


def _said_in(entry: Mapping[str, Any]) -> list[tuple[str, str]]:
    """What somebody told the session in one entry: a prompt, one typed while it worked, an answer to a question of its, or the
    words a call was refused with. A finished task, a hook and Claude Code itself tell it nothing."""
    if entry.get("isSidechain"):
        return []
    queued = entry.get("attachment") if entry.get("type") == "attachment" else None
    if isinstance(queued, dict) and queued.get("type") == "queued_command":
        origin, text = queued.get("origin"), block_text(queued.get("prompt")).strip()
        kind = origin.get("kind") if isinstance(origin, dict) else None
        if kind == "task-notification" or queued.get("commandMode") == "task-notification":
            return []
        typed = turn_request({"message": {"content": text}}) if kind in (None, "human") else None
        return _who_said(text, typed, "task" if text.startswith("<task-notification>") else "peer")
    if _is_turn_start(dict(entry)):
        message = entry.get("message")
        text = block_text(message.get("content") if isinstance(message, dict) else None).strip()
        return _who_said(text, turn_request(dict(entry)), claude_fold.origin_of(dict(entry), text, "main"))
    return _answers_in(entry)


def _who_said(text: str, typed: str | None, origin: str) -> list[tuple[str, str]]:
    tag = rack_tag(text)
    if tag is not None:
        return [(_RACK_LABELS[tag], text)]
    if typed is not None:
        return [(_OPERATOR, typed)]
    return [(_OTHER, "")] if text and origin not in ("human", "task", "system") else []


def _answers_in(entry: Mapping[str, Any]) -> list[tuple[str, str]]:
    message, said = entry.get("message"), entry.get("toolUseResult")
    content = message.get("content") if isinstance(message, dict) else None
    if entry.get("type") != "user" or not isinstance(content, list):
        return []
    answers = said.get("answers") if isinstance(said, dict) else None
    if isinstance(answers, dict) and answers:
        return [(_OPERATOR, "\n".join(f"Asked: {asked}\nAnswered: {answer}" for asked, answer in answers.items()))]
    out = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("is_error"):
            text = _result_text(block)
            words = claude_fold.feedback_of(dict(entry), text) if REJECT_MARKER in text else None
            if words:
                out.append((_OPERATOR, f"Refused a call of the agent, and said: {words}"))
    return out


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


@dataclass
class _Others:
    """What other sessions did in this checkout, as far as their own transcripts say: paths and times, never text."""

    #: Another live session works in the same checkout, one wrote there during the turn, or one may have, unseen.
    shared: bool = False
    wrote: dict[str, list[tuple[float, float]]] = field(default_factory=dict)
    commits: list[tuple[float, float]] = field(default_factory=list)
    #: The same of sessions that have ended.
    ended_commits: list[tuple[float, float]] = field(default_factory=list)
    #: Times in which a session of this checkout may have written what no record here shows: it has no transcript, the part
    #: is past what is read, its subagent was at work, or a command of its had not ended.
    unseen: list[tuple[float, float]] = field(default_factory=list)


def _beside(rows: Sequence[Mapping[str, Any]], session: _Session) -> dict[object, float]:
    """The other live sessions of a session's checkout, and since when each is here: before it started it wrote nothing."""
    beside: dict[object, float] = {}
    for row in rows:
        if row.get("live", True) and _lineage_of(row) != session.lineage and _workspace(row)[0] == session.root:
            created = row.get("created_at")
            beside[row.get("session")] = float(created) if isinstance(created, (int, float)) else 0.0
    return beside


@dataclass(frozen=True)
class _Claims:
    """What was read of another session's transcript."""

    record: _Record
    clipped: bool
    first: float


def _others(sources: ReviewSources, reading: _Reading, turn: _Turn, *, ever: bool) -> _Others:
    """`ever`: also what a session did that was over before `turn` began."""
    rows, session, read = reading.rows, reading.session, reading.claims
    others, began, root = _Others(), turn.began, session.root
    if root is None:
        return others
    beside = _beside(rows, session)
    paths = sources.transcripts.paths()
    others.unseen += [(since, math.inf) for name, since in beside.items() if name not in paths]
    # A session that has ended is in no live row and may still have written here during the turn; before it, too, when the
    # turn committed what it found.
    committed = ever or any(COMMIT_COMMAND_RE.search(command.command) for command in turn.commands)
    for name, path in paths.items():
        # Under a Codex session's own name the tracker can hold a Claude Code conversation that ended in the same pane.
        if path != session.transcript and (name != session.name or session.rollout is not None):
            _other(others, path, root, beside.get(name), began, read, committed=committed)
    others.shared |= bool(beside) or any(until > began for _, until in others.unseen)
    return others


def _claims_in(path: str, marks: Sequence[bytes]) -> _Claims:
    lines, clipped = _tail(path, CLAIMS_MAX_BYTES)
    record = _record_of(parse_entries([line for line in lines if any(mark in line for mark in marks)]))
    stamps = (entry_epoch(entry.get("timestamp")) for entry in map(json_object, lines if clipped else ()) if entry)
    return _Claims(record, clipped, next((stamp for stamp in stamps if stamp is not None), math.inf))


def _other(
    others: _Others, path: str, root: str, since: float | None, began: float, read: dict[str, _Claims], *, committed: bool
) -> None:
    """One other session's transcript, folded into `others`. `since`: when a live session of this checkout started."""
    here = json.dumps(root, ensure_ascii=False)[1:-1].encode("utf-8")
    needles = (here + b'"', here + b"/")
    try:
        until = math.inf if since is not None else os.stat(path).st_mtime + FILE_CLOCK_LAG_SECONDS
        if since is None and not _mentions(path, needles):
            return  # it never was in this checkout
        # A result names the file; the call it answers may hold only a relative command.
        marks = (here, b'"tool_use"', b'"tool_result"', b"<task-notification>")
        claims = read[path] = read.get(path) or _claims_in(path, marks)
    except FileNotFoundError:
        if since is not None:
            others.unseen.append((since, math.inf))
        return  # else cleaned up, long after it was written
    except OSError:
        others.unseen.append((since or 0.0, math.inf))
        return
    record = claims.record
    others.unseen += [(c.began, c.lingers) for c in record.commands if c.lingers is not None]
    if until < began and not committed:
        return  # over before the turn: only a command it left running can matter
    if claims.clipped:
        others.unseen.append((0.0, min(until, claims.first)))
    for edit in record.edits:
        rel = _inside(root, edit.path)
        if rel is not None:
            others.wrote.setdefault(rel, []).append((edit.began, edit.ended))
            others.shared |= edit.ended >= began
    others.unseen += [(start, until) for start in record.delegated]
    made = [(c.began, c.ended) for c in record.commands if COMMIT_COMMAND_RE.search(c.command)]
    (others.commits if since is not None else others.ended_commits).extend(made)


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

    def leave_outside(self, files: int) -> None:
        """Files that were changed outside the checkout: git never sees them, so no list of its files is complete."""
        if files:
            count = f"{files} files" if files > 1 else "A file"
            self.leave_out("change", f"{count} outside this session's workspace", "unreadable")
            self.hides = True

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


@dataclass
class _Reading:
    """A finished turn as its transcript has it, before anything is asked of the checkout."""

    rows: Sequence[Mapping[str, Any]]
    session: _Session
    turn: _Turn
    reply: _Part
    #: Other sessions' transcripts, by path (`_others`).
    claims: dict[str, _Claims] = field(default_factory=dict)


def _read(sources: ReviewSources, lineage: str, turn_id: str | None = None) -> _Reading:
    """A session's finished turn: the current one, or an older one by its id (`check_freshness`)."""
    rows = list(sources.rows())
    session = _session_of(sources, _live_row(rows, lineage), lineage)
    if turn_id is None or turn_id == session.turn:
        if not session.over:
            raise _NoTurn("busy")
        turn = _read_turn(session, session.opening)
        # The tracker read this turn at its last hook. Another opening or another closing now: it is moving. A rollout was read
        # once, for the session and its turn alike.
        tracked = session.rollout is None
        if turn.later or (tracked and closing_of(turn.reply) != sources.transcripts.closing(session.name)):
            raise _NoTurn("busy")
    else:
        turn = replace(_read_turn(session, {"uuid": turn_id}), later=True)
        if turn.partial:
            raise _NoTurn("no_transcript")
        session = replace(session, turn=turn_id)
    reply = _Part()
    reply.add("reply", "Final reply", turn.reply, {"from": "transcript", "entry": turn.reply_entry}, digest_of(turn.reply))
    if turn.reply_cut:
        reply.leave_out("reply", "Final reply", "truncated")
    if not reply.items:
        raise _NoTurn("no_turn")
    return _Reading(rows, session, turn, reply)


def _capture(sources: ReviewSources, reading: _Reading, strict: bool | None = None) -> _Capture:
    """The turn's own work, one whole reading of it."""
    session, turn = reading.session, reading.turn
    asked, tasks = _request_and_tasks(sources, session, turn)
    capture = _Capture(session, turn.later, turn.partial, asked, tasks, reading.reply)
    if not turn.partial:
        _Work(sources, reading, turn, capture, strict).collect()
        _hints(sources, session, turn, capture)
        capture.whole &= turn.first and not _agreed_before(sources, session, turn.began)
    capture.loose.hides |= turn.partial or turn.untraced or (turn.unlisted and not session.git) or session.root is None
    return capture


def _agreed_before(sources: ReviewSources, session: _Session, began: float) -> bool:
    """Whether the checklist holds an item from before `began`: another conversation of this session may have done it."""
    since = sources.checklists.oldest_item(session.lineage) if sources.checklists is not None else None
    return since is not None and since < began


def _request_and_tasks(sources: ReviewSources, session: _Session, turn: _Turn) -> tuple[_Part, list[tuple[str, str]]]:
    part = _Part()
    message = turn.opening.get("message")
    raw = block_text(message.get("content") if isinstance(message, dict) else None)
    tag = rack_tag(raw)
    typed = None if tag else turn_request(dict(turn.opening))
    label = _RACK_LABELS[tag] if tag else "The message that opened the turn" if typed is None else _OPERATOR
    # A background task that ended opens a turn too, and asks for nothing: what the work is for is what was asked last.
    asked = None
    if tag is None and typed is None:
        asked = next((one for one in reversed(turn.conversation.messages) if one.text.strip()), None)
    if asked is not None:
        part.add("request", f"{asked.who}, the last before this turn", asked.text, {"from": "transcript", "at": asked.at})
    part.add("request", label, typed or raw, {"from": "transcript", "entry": session.turn})
    claim = asked.text if asked is not None else typed or raw
    return part, _claims(sources, session, part) or [("request", one_line(scrub(claim)))]


def _claims(sources: ReviewSources, session: _Session, part: _Part) -> list[tuple[str, str]]:
    """The checklist's items, with the list itself put in `part`; none without a checklist."""
    view = sources.checklists.get(session.lineage) if sources.checklists is not None else None
    if view is None or not view["items"]:
        return []
    text = "\n".join(f"- [{WRITTEN_MARK[item['state']]}] {item['text']}" for item in view["items"])
    source = {"from": "checklist", "lineage": session.lineage, "updated_at": view["updated_at"]}
    part.add("tasks", one_line(scrub(view["title"])) or "Checklist", text, source)
    return [(item["id"], one_line(scrub(item["text"]))) for item in view["items"]]


def _trace_of(sources: ReviewSources, session: _Session, turn: _Turn) -> Json | None:
    """The tracker's counts of the current turn. It follows no rollout: what it has under a Codex session's name is older."""
    return None if turn.later or session.rollout is not None else sources.transcripts.turn_trace(session.name)


def _hints(sources: ReviewSources, session: _Session, turn: _Turn, capture: _Capture) -> None:
    """The tracker's counts against what was read: tests it saw run and this reading did not are named, and prove nothing."""
    trace = _trace_of(sources, session, turn)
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


class _Checkout:
    """A session's checkout, read against what one turn of it did, or its whole conversation."""

    def __init__(
        self, sources: ReviewSources, reading: _Reading, turn: _Turn, strict: bool | None = None, *, ever: bool = False
    ) -> None:
        self.session, self.turn = reading.session, turn
        self.root = self.session.root or ""
        self._git = sources.git
        self.others = _others(sources, reading, turn, ever=ever)
        self.head = self._ask("rev-parse", "--verify", "HEAD")
        #: Path → its two status letters. None: git could not say.
        self.dirty = _status_of(self._git, self.root) if self.session.git else {}
        #: Git did not list what it was asked for.
        self.blind = False
        #: Whether a commit's files are held to what this conversation wrote (module note § NOTHING FOREIGN GOES IN).
        self.strict = (self.others.shared or bool(self.others.unseen)) if strict is None else strict
        self._own: dict[str, tuple[set[str], set[str]]] | None = None

    def _ask(self, *args: str) -> str | None:
        out = self._git(self.root, *args) if self.session.git else None
        return None if out is None else out.decode("utf-8", "replace").strip()

    def _paths(self, *args: str) -> list[str]:
        out = self._git(self.root, *args) if self.session.git else None
        self.blind |= self.session.git and out is None
        return [os.fsdecode(path) for path in (out or b"").split(b"\0") if path]

    def _moves(self) -> list[Move]:
        """Every move of HEAD its reflog keeps, oldest first."""
        return reflog(self._git, self.root, "HEAD") if self.session.git else []

    def _mixed(self, path: str, edit: _Edit) -> bool:
        """Claude Code compares the files around a Bash call: another session's write in that time is in there too, and
        one that nobody recorded cannot be told from the command's own."""
        times = (*self.others.wrote.get(path, ()), *self.others.unseen)
        return edit.bash and any(a <= edit.ended and b >= edit.began for a, b in times)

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

    def _edits(self) -> tuple[dict[str, list[_Edit]], int]:
        """The turn's edits by their path in the checkout, and how many files it changed outside."""
        edits: dict[str, list[_Edit]] = {}
        outside = set()
        for edit in self.turn.edits:
            rel = _inside(self.session.root, edit.path)
            if rel is None:
                outside.add(edit.path)
            else:
                edits.setdefault(rel, []).append(edit)
        return edits, len(outside)

    def _own_lines(self, path: str) -> tuple[set[str], set[str]]:
        """Every line this conversation is known to have put in a file, and to have taken out of it."""
        if self._own is None:
            self._own = {}
            for edit in self.turn.conversation_edits:
                rel = _inside(self.session.root, edit.path)
                if edit.hunks is None or rel is None or self._mixed(rel, edit):
                    continue
                added, removed = self._own.setdefault(rel, (set(), set()))
                for own in edit.hunks:
                    added |= {line[1:] for line in own.lines if line[:1] == "+"}
                    removed |= {line[1:] for line in own.lines if line[:1] == "-"}
        return self._own.get(path, (set(), set()))

    def _wrote(self, path: str, hunk: str) -> bool:
        """Whether this conversation wrote every changed line of a hunk in a file others wrote in too."""
        return _is_of(hunk, *self._own_lines(path))

    def _named_tests(self, commands: Iterable[str], at: str) -> list[str]:
        """The tests that some commands named, as they are in one commit. A passing run proves what its tests assert, so they
        are evidence even when nobody changed them. Read from the commit, never the disk: only a committed test is nobody's
        work in progress."""
        words = {word.split("::")[0].removeprefix("./") for command in commands for word in re.findall(r"[\w./:@+-]+", command)}
        words = {word for word in words if TEST_PATH_RE.search(word) and ".." not in word}
        if not words:
            return []
        files = self._paths("ls-tree", "-r", "-z", "--name-only", "--full-tree", at)
        # As the command wrote it from the root, else from a directory below it.
        below = tuple("/" + word for word in words - set(files))
        return [path for path in files if path in words or (below and path.endswith(below))]

    def _add_test(self, part: _Part, path: str, at: str) -> None:
        text = _text_of(self._git(self.root, "cat-file", "blob", f"{at}:{path}"))
        if text is None or keeps_secrets(path):
            part.leave_out("test", path_label(path), "unreadable")
        else:
            part.add("test", path_label(path), text, {"from": "commit", "commit": at, "path": path})


class _Work(_Checkout):
    """What one turn changed, tested and delivered (module note § WHOSE EDIT IS IT)."""

    def __init__(
        self, sources: ReviewSources, reading: _Reading, turn: _Turn, into: _Capture, strict: bool | None = None
    ) -> None:
        super().__init__(sources, reading, turn, strict)
        self.into = into
        self.unclear_commit = False
        #: The checkout held changes from before the turn.
        self.older = False

    def collect(self) -> None:
        edits, outside = self._edits()
        self.into.loose.leave_outside(outside)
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

    def _moved_otherwise(self, moves: list[Move], commits: list[_Commit]) -> bool:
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

    def _from_a_base(self, moves: list[Move]) -> bool:
        """Whether the turn started at a commit of a base branch: on any other, the work may be older than the turn."""
        start = next((move.sha for move in reversed(moves) if move.at < math.floor(self.turn.began)), None)
        if start is None:
            return False
        asked = ("for-each-ref", "--count=1", "--format=%(refname)")
        base = next((refs for refs in BASE_REFS if self._ask(*asked, *refs)), ())
        return bool(base) and bool(self._ask(*asked, f"--contains={start}", *base))

    def _commits(self, moves: list[Move]) -> list[_Commit]:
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

    # -- tests -----------------------------------------------------------------

    def _tests(self, commits: list[_Commit]) -> None:
        """The last run of each test command with the output that answered it, and the tests those runs named."""
        runs = _test_runs(self.turn.commands)
        _add_runs(self.into.runs, runs, self.turn.edits, "turn")
        at = commits[-1].sha if commits else self.head
        named = self._named_tests([ran[-1].command for ran in runs.values()], at) if at is not None else []
        have = {item.source.get("path") for part in (self.into.loose, *(p for _, p in self.into.commits)) for item in part.items}
        named = [path for path in named if path not in have]
        for path in named[NAMED_TESTS_MAX:]:
            self.into.runs.leave_out("test", path_label(path), "too_large")
        for path in named[:NAMED_TESTS_MAX]:
            swept = self.strict and any(path in commit.files for commit in commits)
            if swept or path in self.others.wrote or path in (self.dirty or ()):
                # Not what ran, or not ours to show: the committed text may hold what another session wrote.
                self.into.runs.leave_out("test", path_label(path), "unrelated" if self.others.shared else "missing")
            else:
                self._add_test(self.into.runs, path, at or "")


def _is_of(hunk: str, added: Container[str], removed: Container[str]) -> bool:
    """Whether every changed line of a hunk is one of these."""
    lines = hunk.split("\n")[1:]
    return all(line[1:] in added for line in lines if line[:1] == "+") and all(
        line[1:] in removed for line in lines if line[:1] == "-"
    )


def _kind(path: str) -> str:
    return "test" if TEST_PATH_RE.search(path) else "change"


# ── A session's branch ────────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class _BranchCapture:
    """What a session's branch would show in a pull request, and what it was asked for (module note § THE BRANCH)."""

    session: _Session
    later: bool
    branch: Branch
    asked: _Part
    tasks: list[tuple[str, str]]
    reply: _Part
    change: _Part
    runs: _Part
    #: How many files differ, shown or not.
    files: int
    revision: str
    #: This session has work on it, committed or not.
    worked: bool
    whole: bool


def _asked_of_branch(conversation: _Conversation) -> tuple[_Part, bool]:
    """Everything the session was told, oldest first, and whether that is all of it and none of it cut. Each speaker has items
    of its own, and every message its number, so the order between them is not lost."""
    part, messages = _Part(), conversation.messages
    texts = []
    for message in messages:
        text = _plain(message.text)
        texts.append(scrub(text))  # each alone: what looks like the start of a key in one must not take the next
        if texts[-1] != text:
            part.leave_out("request", message.who, "secret")
    sizes = [min(len(text.encode("utf-8")), TEXT_MAX_BYTES["request"]) for text in texts]
    kept, room = {0}, MESSAGES_MAX_BYTES - sum(sizes[:1])
    for number in range(len(texts) - 1, 0, -1):
        room -= sizes[number]
        if room < 0:
            break
        kept.add(number)
    if conversation.earlier is not None:
        part.leave_out("request", conversation.earlier, "missing")
    if len(kept) < len(texts):
        part.leave_out("request", f"{len(texts) - len(kept)} older messages, after the first", "too_large")
    if conversation.others:
        part.leave_out("request", "Messages from other agents", "unrelated")
    told = len(part.omissions)
    for who in sorted({message.who for message in messages}, key=lambda who: who != _OPERATOR):
        held: list[int] = []
        for number in [n for n in range(len(texts)) if n in kept and messages[n].who == who]:
            if held and sum(sizes[n] + 32 for n in (*held, number)) > TEXT_MAX_BYTES["request"]:
                _add_messages(part, who, held, texts)
                held = []
            held.append(number)
        _add_messages(part, who, held, texts)
    return part, conversation.earlier is None and len(kept) == len(texts) and len(part.omissions) == told


def _add_messages(part: _Part, who: str, numbers: Sequence[int], texts: Sequence[str]) -> None:
    of, source = f"of {len(texts)}", {"from": "transcript", "messages": [number + 1 for number in numbers]}
    if len(texts) == 1:
        part.add("request", who, texts[0], source)
    elif len(numbers) == 1:
        part.add("request", f"{who}, message {numbers[0] + 1} {of}", texts[numbers[0]], source)
    elif numbers:
        text = "\n\n".join(f"[message {number + 1} {of}]\n{texts[number]}" for number in numbers)
        part.add("request", f"{who}s, message {numbers[0] + 1} to {numbers[-1] + 1} {of}", text, source)


#: A file of this name that `keeps_secrets` names is a program: a line of it is no value.
_PROGRAM_RE = re.compile(r"\.(?:py|[cm]?[jt]sx?|vue|go|rs|rb|java|kt|swift|php|cs|c|h|cpp|sh)$")
_VALUE_RE = re.compile(r"[^:=]*[:=]\s*[\"']?(.*?)[\"',;]*$")


def _is_value(line: str) -> bool:
    """Whether a line of a file that keeps secrets says one, not only a key every file of its kind has."""
    value = found.group(1) if (found := _VALUE_RE.match(line)) else ""
    return len(value) >= 12 or (len(value) >= 6 and re.search(r"\d", value) is not None) or (not found and len(line) >= 24)


#: What a line that holds a value looks like when there is no secret file to compare it with: in a program a setting in
#: capitals or a quoted word, in prose also a key with one word after it, and one long word alone. In every other file it is
#: whatever `_is_value` says too, and one word with a digit.
_PROGRAM_VALUE = r"(?:export\s+|set\s+)?[A-Z][A-Z0-9_]*\s*=\s*\S.{4,}|.*[:=(]\s*[\"'`][^\s\"'`]{12,}[\"'`].*"
_PROGRAM_VALUE_RE = re.compile(_PROGRAM_VALUE)
_PROSE_VALUE_RE = re.compile(
    _PROGRAM_VALUE + r"|(?:[-*]\s+)?[\"'`]?[\w.-]+[\"'`]?\s*[:=]\s*[\"'`]?[^\s\"'`]{6,}[\"'`,;]*|(?:[-*]\s+)?\S{24,}"
)
_WORD_RE = re.compile(r"(?:[-*]\s+)?(?=\S*\d)\S{12,}")
_PROSE_RE = re.compile(r"\.(?:md|mdx|markdown|rst|adoc)$", re.IGNORECASE)


def _may_be_value(path: str, line: str) -> bool:
    if _PROGRAM_RE.search(path):
        return _PROGRAM_VALUE_RE.fullmatch(line) is not None
    if _PROSE_VALUE_RE.fullmatch(line) is not None:
        return True
    return not _PROSE_RE.search(path) and (_is_value(line) or _WORD_RE.fullmatch(line) is not None)


#: Folders of other people's packages and of caches, which git ignores: no file in them is one the operator keeps secrets in.
_PACKAGE_FOLDERS = frozenset(
    {"node_modules", "site-packages", "__pycache__", ".git", ".tox", ".nox", ".mypy_cache", ".ruff_cache"}
    | {".pytest_cache", ".gradle", ".next", ".nuxt", ".vite", ".turbo", "Pods", "DerivedData"}
)


def _readings_of(data: bytes) -> list[str]:
    """The text of a file that is only compared, in every encoding it can be in: half a text still finds its copy."""
    encodings = ["utf-16"] if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ["utf-8-sig"]
    if b"\0" in data and encodings != ["utf-16"]:
        encodings += ["utf-16-le", "utf-16-be"]  # or one of these, with no mark that says so
    return [data.decode(encoding, "replace").replace("\r\n", "\n") for encoding in encodings]


def _status_of(git: GitRunner, root: str) -> dict[str, str] | None:
    """Every file of a checkout that is not as its last commit has it, and its two status letters. None: git did not say."""
    out = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", "--ignore-submodules=all")
    if out is None:
        return None
    return {os.fsdecode(entry[3:]): entry[:2].decode("ascii", "replace") for entry in out.split(b"\0") if len(entry) > 3}


@dataclass(frozen=True)
class Delivery:
    """What is between two commits, on whatever branch it was."""

    fork: str
    head: str
    commits: tuple[BranchCommit, ...] | None


class KnownSecrets:
    """What the files that keep secrets hold, to find it in a file of another name. Every change between two commits is held
    to it, a branch's, a pull request's and a LEAD step's."""

    def __init__(
        self, git: GitRunner, root: str, branch: Branch | Delivery, edits: Sequence[_Edit], dirty: Mapping[str, str] | None
    ) -> None:
        self._git, self.root, self.edits, self.dirty = git, root, edits, dirty
        self.fork, self.head, self.commits = branch.fork, branch.head, branch.commits
        #: One of them could not be compared with: what may be a copy of it is held back.
        self.unread = dirty is None or branch.commits is None
        self.known = self._lines()

    def _lines(self) -> list[tuple[frozenset[str], frozenset[str]]]:
        """The lines of every file that keeps secrets and that this checkout, git or this conversation knows, to find them under
        another name: a rename or a copy is a file like any other. For each: all its lines, and those that hold a value. They are
        read to be compared, in here, and none is ever shown. One that cannot be read, or is past the bound, sets `unread`."""
        texts: list[tuple[str, str]] = []
        for edit in self.edits:
            if keeps_secrets(edit.path):
                texts.append((edit.path, "\n".join(line[1:] for hunk in edit.hunks or () for line in hunk.lines)))
                self.unread |= edit.hunks is None and not os.path.isfile(os.path.join(self.root, edit.path))
        named, within = self._ignored()
        blobs, tracked = self._blobs()
        here = [
            path
            for path in dict.fromkeys((*sorted(self.dirty or ()), *named, *self._beside_tracked(tracked)))
            if keeps_secrets(path)
        ]
        room = SECRET_FILES_MAX - len(here) - len(blobs)
        self.unread |= len(within) > room
        for path in (*here, *within[: max(room, 0)])[:SECRET_FILES_MAX]:
            texts += [(path, text) for text in _readings_of(self._kept_here(path))]
        for blob, path in list(blobs.items())[: max(SECRET_FILES_MAX - len(here), 0)]:
            data = self._git(self.root, "cat-file", "blob", blob)
            self.unread |= data is None
            texts += [(path, text) for text in _readings_of(data or b"")]
        found = []
        for path, text in dict.fromkeys(texts):
            lines = frozenset(line.strip() for line in text.split("\n") if len(line.strip()) >= 4)
            values = frozenset() if _PROGRAM_RE.search(path) else frozenset(line for line in lines if _is_value(line))
            if lines:
                found.append((lines, values))
        return found

    def _kept_here(self, path: str) -> bytes:
        """What is in a file that keeps secrets, as it stands. A link is followed, as nothing read here is shown: a worktree's
        `.env` is often one."""
        try:
            with _open_regular(os.path.join(self.root, path), follow=True) as handle:
                data = handle.read(FILE_MAX_BYTES + 1)
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            return b""  # deleted, or a folder of that name: nothing a file could be a copy of
        except OSError:  # a pipe too: a password manager can serve a `.env` through one
            self.unread = True
            return b""
        self.unread |= len(data) > FILE_MAX_BYTES
        return data

    def _ignored(self) -> tuple[list[str], list[str]]:
        """What git ignores here: the files it names, and those that keep secrets in the folders it names, nearest first.
        Packages and caches are passed by. Past `IGNORED_LOOK_MAX` names the rest is unread."""
        out = self._git(self.root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
        self.unread |= out is None
        names = [os.fsdecode(name) for name in (out or b"").split(b"\0") if name]
        found, looked, folders = [], 0, deque(name.rstrip("/") for name in names if name.endswith("/"))
        folders = deque(folder for folder in folders if _PACKAGE_FOLDERS.isdisjoint(folder.split("/")))
        while folders and looked < IGNORED_LOOK_MAX:
            folder = folders.popleft()
            try:
                with os.scandir(os.path.join(self.root, folder)) as entries:
                    for entry in itertools.islice(entries, IGNORED_LOOK_MAX - looked):
                        looked += 1
                        path = f"{folder}/{entry.name}"
                        if entry.is_dir(follow_symlinks=False):
                            folders.extend([path] if entry.name not in _PACKAGE_FOLDERS else [])
                        elif keeps_secrets(path):
                            found.append(path)
            except FileNotFoundError:
                continue  # gone since git named it
            except OSError:
                self.unread = True
        self.unread |= bool(folders) or looked >= IGNORED_LOOK_MAX
        return [name for name in names if not name.endswith("/")], found

    def _beside_tracked(self, tracked: Iterable[str]) -> list[str]:
        """What stands in the folders that hold a file of git's or a changed one, and above them. Git names no pipe."""
        folders = {""}
        for path in (*tracked, *(self.dirty or ())):
            while (path := os.path.dirname(path)) not in folders:
                folders.add(path)
        found = []
        for folder in sorted(folders):
            try:
                found += [os.path.join(folder, name) for name in sorted(os.listdir(os.path.join(self.root, folder)))]
            except (FileNotFoundError, NotADirectoryError):
                continue  # deleted, or a file has its place
            except OSError:
                self.unread = True
        return found

    def _blobs(self) -> tuple[dict[str, str], set[str]]:
        """Every version git has of a file that keeps secrets, on the branch and where it began: its id, and a path of it. And
        every path git has there."""
        blobs: dict[str, str] = {}
        tracked: set[str] = set()
        for tree in dict.fromkeys((self.head, self.fork)):
            out = self._git(self.root, "ls-tree", "-r", "-z", "--full-tree", tree)
            self.unread |= out is None
            for entry in (out or b"").split(b"\0"):
                said, _, name = entry.partition(b"\t")
                tracked |= {path := os.fsdecode(name)} - {""}
                if keeps_secrets(path) and b" blob " in said:
                    blobs.setdefault(said.split()[-1].decode("ascii"), path)
        touched = {path for commit in self.commits or () for path in commit.files if keeps_secrets(path)}
        if touched:  # a version that came and went between the two
            shape = ("-m", "--full-history", "--raw", "--no-abbrev", "--no-renames", "--format=")
            out = self._git(self.root, "log", "-z", *shape, f"{self.fork}..{self.head}", "--", *sorted(touched))
            self.unread |= out is None
            parts = iter((out or b"").split(b"\0"))
            for part in parts:
                if not part.lstrip(b"\n").startswith(b":"):
                    continue
                _, _, before, after, _ = part.decode("ascii", "replace").split()
                path = os.fsdecode(next(parts, b""))
                blobs |= {blob: path for blob in (before, after) if blob.strip("0") and blob not in blobs}
        return blobs, tracked

    def are_in(self, path: str, hunks: Sequence[str]) -> bool:
        """Whether these hunks of a file show what a file that keeps secrets holds, or may."""
        shown = {line[1:].strip() for hunk in hunks for line in hunk.split("\n") if not line.startswith("@@")}
        if self.unread and any(_may_be_value(path, line) for line in shown):
            return True  # it may be a copy of the one that could not be read
        return any(shown & values or 2 * len(shown & lines) >= len(lines) for lines, values in self.known)


class _BranchWork(_Checkout):
    """Everything between where the branch left its base and the files as they are now, one difference per file."""

    def __init__(self, sources: ReviewSources, reading: _Reading, branch: Branch, strict: bool | None = None) -> None:
        said, turn = reading.turn.conversation, reading.turn
        told = replace(turn, edits=turn.conversation_edits, commands=said.commands, began=said.began)
        super().__init__(sources, reading, told, strict, ever=True)
        self.branch, self.said, self.change, self.runs = branch, said, _Part(), _Part()
        self.edits, outside = self._edits()
        self.change.leave_outside(outside)
        committed = _differing(self._git, self.root, branch.fork, branch.head)
        self.listed = committed is not None
        self.committed = frozenset(committed or ())
        self.moves = self._moves()
        row = _live_row(reading.rows, self.session.lineage).get("created_at")
        self.since = math.floor(min(said.began, float(row)) if isinstance(row, (int, float)) else said.began)
        self.ours = self._ours()
        #: Files that a commit nobody here made has touched: another session's, or from before this one.
        self.elsewhere = {path for commit in branch.commits or () if commit.sha not in self.ours for path in commit.files}
        self.secrets = KnownSecrets(self._git, self.root, branch, turn.conversation_edits, self.dirty)
        #: Path → digest, of each uncommitted file that is shown.
        self.digests: dict[str, str] = {}
        #: Something uncommitted is not this conversation's, or is from before it.
        self.mixed = False

    def _ours(self) -> set[str]:
        """The branch's commits that this session made: owned by review_branch.py § WHO MADE A COMMIT. Those of this checkout
        since the session began, and those a `git commit` of this conversation made on the branch in another one."""
        ran = [command for command in self.turn.commands if COMMIT_COMMAND_RE.search(command.command)]
        theirs = [*self.others.commits, *self.others.ended_commits]
        moves = [move for move in self.moves if move.at >= self.since]
        moves += [move for move in self.branch.moves if any(_spans(command, move.at) for command in ran)]
        shas, seconds = made_in(move for move in moves if not any(math.floor(a) <= move.at <= math.ceil(b) for a, b in theirs))
        return {commit.sha for commit in self.branch.commits or () if commit.sha in shas or commit.authored in seconds}

    # -- the files ---------------------------------------------------------------

    def collect(self) -> None:
        names = self.committed | set(self.dirty or ())
        # What this session has no part in comes last: it is the first to have no place left.
        paths = sorted(names, key=lambda path: (path in self.elsewhere or path not in self.edits, path))
        _each_change(self.change, paths, self._show)
        self.change.omissions.sort(key=lambda left: left[2] == "unrelated")
        commands = _add_conversation_runs(self.runs, self.turn.commands, self.turn.edits, clipped=self.said.clipped)
        named = [path for path in self._named_tests(commands, self.branch.head) if path not in names]
        for path in named[NAMED_TESTS_MAX:]:
            self.runs.leave_out("test", path_label(path), "too_large")
        for path in named[:NAMED_TESTS_MAX]:
            self._add_test(self.runs, path, self.branch.head)
        submodules = os.path.lexists(os.path.join(self.root, ".gitmodules"))  # `_status` leaves them out
        self.change.hides |= self.blind or submodules or self.said.untraced or self._committed_elsewhere()

    def _show(self, path: str, kind: str, label: str) -> None:
        edits = self.edits.get(path, [])
        if any(keeps_secrets(edit.path) for edit in edits):
            self.change.leave_out(kind, label, "secret")
        elif path in (self.dirty or ()):
            self._uncommitted(path, kind, label, edits)
        else:
            self._committed(path, kind, label)

    def _held(self, path: str) -> bool:
        """Whether only what this conversation is known to have written may be shown of a file."""
        return self.strict or path in self.others.wrote or path in self.elsewhere

    def _committed(self, path: str, kind: str, label: str) -> None:
        between, held = (self.branch.fork, self.branch.head), self._held(path)
        hunks, unread = _hunks_between(self._git, self.root, between, path, 0 if held else CONTEXT_LINES)
        if unread:
            self.change.leave_out(kind, label, unread)
            return
        source = {"from": "commit", "commit": self.branch.head, "base": self.branch.fork, "path": path}
        self._keep(kind, label, hunks, self._own_lines(path) if held else None, source)

    def _uncommitted(self, path: str, kind: str, label: str, edits: list[_Edit]) -> None:
        """One file that is not as its last commit has it. It is shown as it is now only as far as the conversation's own edits,
        and commits that may be shown, explain it; the rest is named."""
        self.change.hides |= path.endswith("/")  # another repository: git names it and nothing in it
        if not edits:
            self._unexplained(path, kind, label)
            return
        try:
            data = _read_inside(self.root, path)
            before, last = (self._text_at(at, path) for at in (self.branch.fork, self.branch.head))
            now = _text_of(data)
            if data is not None and now is None:
                raise OSError("not text")
        except OSError:
            self.change.leave_out(kind, label, "unreadable")
            self.digests[path] = "unread"
            return
        held, own = self._held(path), self._own_lines(path)
        # Not there before and nobody else here: all of it is new, also what the record leaves out (`_Work._before`).
        fresh = before is None and last is None and edits[0].created and not held
        since = _hunks(line_diff(last or "", now or "", 0))
        explained = [fresh or _is_of(hunk, own[0] | _BLANK, own[1] | _BLANK) for hunk in since]
        if since and not any(explained):
            self._unexplained(path, kind, label)
            return
        self.digests[path] = digest_of(data or b"")
        source = {"from": "file", "path": path, "digest": self.digests[path], "base": self.branch.fork}
        if all(explained) and not held:
            self._keep(kind, label, _hunks(line_diff(before or "", now or "", CONTEXT_LINES)), None, source)
            return
        self.mixed |= not all(explained)
        if not held:  # what is committed may be shown, whoever's record it is in
            for hunk in _hunks(line_diff(before or "", last or "", 0)):
                own = tuple(  # type: ignore[assignment]
                    known | {line[1:] for line in hunk.split("\n")[1:] if line[:1] == mark}
                    for known, mark in zip(own, "+-", strict=True)
                )
        self._keep(kind, label, _hunks(line_diff(before or "", now or "", 0)), own, source)

    def _unexplained(self, path: str, kind: str, label: str) -> None:
        self.mixed |= path in self.others.wrote or self._touched_at(path) < self.said.began
        self.change.leave_out(kind, label, "unrelated")
        if path in self.committed:  # what the branch has of it is no less evidence
            self._committed(path, kind, label)

    def _keep(self, kind: str, label: str, hunks: list[str], own: tuple[set[str], set[str]] | None, source: Json) -> None:
        """Put hunks in the change. `own`: only those of these lines, and that there are others is said."""
        if own is not None:
            kept = [hunk for hunk in hunks if _is_of(hunk, own[0] | _BLANK, own[1] | _BLANK)]
            if len(kept) < len(hunks):
                self.change.leave_out(kind, label, "unrelated")
            hunks = [re.sub(r"^(@@ [^@]* @@).*", r"\1", hunk) for hunk in kept]
        if not hunks:
            return
        if self.secrets.are_in(str(source["path"]), hunks):
            self.change.leave_out(kind, label, "secret")
            return
        self.change.add(kind, label, "\n".join(hunk.rstrip("\n") for hunk in hunks), source)

    def _text_at(self, commit: str, path: str) -> str | None:
        """A file's text in a commit, None when there was no such file. OSError: there was, and it cannot be shown."""
        if self._ask("cat-file", "-t", f"{commit}:{path}") != "blob":
            return None
        text = _text_of(self._git(self.root, "cat-file", "blob", f"{commit}:{path}"))
        if text is None:
            raise OSError("not text")
        return text

    # -- what the list is worth --------------------------------------------------

    def _committed_elsewhere(self) -> bool:
        """Whether a commit this conversation ran is in no reflog of this checkout and branch: there is another one."""
        made = [move.at for move in (*self.moves, *self.branch.moves) if move.subject.startswith("commit")]
        ran = [
            one
            for one in self.turn.commands
            if COMMIT_COMMAND_RE.search(one.command) and one.text is not None and not one.errored
        ]
        return any(not any(_spans(command, at) for at in made) for command in ran)

    def whole(self) -> bool:
        """Whether nothing of what was asked can have been done anywhere but in the branch's own change (module note § WHAT WAS
        NOT CHANGED)."""
        branch, said, commits = self.branch, self.said, self.branch.commits
        if commits is None or branch.cut_at is None or not branch.from_base or not said.messages or self.mixed:
            return False
        if said.earlier is not None or min(message.at for message in said.messages) < branch.cut_at + 1:
            return False  # asked before there was this branch, or in words nobody can read any more
        if any(commit.sha not in self.ours or commit.authored < math.floor(said.began) for commit in commits):
            return False
        there = {commit.sha for commit in commits}, {commit.authored for commit in commits}
        made = [move for move in self.moves if move.made and move.at >= math.floor(said.began)]
        if any(move.sha not in there[0] and move.at not in there[1] for move in made):
            return False  # it made a commit that the branch does not have: on another branch, or landed and dropped since
        ask = partial(self._git, self.root)
        return whole_branch(ask, branch.base_ref, branch.fork, branch.head, self.committed)


#: A line with nothing in it is nobody's.
_BLANK = frozenset({"", " ", "\t"})


def _hunks(diff: str) -> list[str]:
    return [hunk for hunk in re.split(r"^(?=@@ )", diff, flags=re.MULTILINE) if hunk]


def _capture_branch(sources: ReviewSources, reading: _Reading, strict: bool | None = None) -> _BranchCapture | None:
    """The session's branch as it stands. None when its checkout is on no branch of its own."""
    session, turn = reading.session, reading.turn
    branch = branch_of(sources.git, session.root) if session.git and session.root is not None else None
    if branch is None or branch.commits is None:
        return None  # with no list of its commits, nobody can say whose they are
    work = _BranchWork(sources, reading, branch, strict)
    if work.dirty is None or not work.listed or work.head != branch.head:
        return None  # git does not answer, or the branch moves as it is read
    work.collect()
    trace = _trace_of(sources, session, turn)
    work.change.hides |= trace is not None and bool(trace.get("edited_files")) and not turn.edits
    asked, all_asked = _asked_of_branch(turn.conversation)
    if not asked.items:
        asked, _ = _request_and_tasks(sources, session, turn)
        asked.items = asked.items[:1]
    by_operator = any(message.who == _OPERATOR for message in turn.conversation.messages)
    claim = "The branch does what the operator asked for in this session, as their later messages left it"
    if not by_operator:
        claim = "The branch does what it was asked for in this session, as the later messages left it"
    tasks = _claims(sources, session, asked) or [("request", claim)]
    names = [f"{work.digests.get(path, 'named')} {path}" for path in sorted(work.dirty)]
    # Clean, it is its commit; else a digest of that and of every file that is not as the commit has it.
    revision = digest_of("\n".join([branch.head, *names])) if work.dirty else branch.head
    worked = bool(work.ours or work.digests)
    whole = all_asked and work.whole() and not _agreed_before(sources, session, turn.conversation.began)
    files = len(work.committed | set(work.dirty))
    return _BranchCapture(
        session, turn.later, branch, asked, tasks, reading.reply, work.change, work.runs, files, revision, worked, whole
    )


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


def _branch_packet(capture: _BranchCapture) -> tuple[Json, Json]:
    """The branch as the wire's packet. Its largest files are left out by name until it fits (`pack_to_fit`)."""
    change = replace(capture.change, items=list(capture.change.items), omissions=list(capture.change.omissions))
    target = _target(capture.session, "branch", capture.revision)
    parts = [capture.asked, capture.reply, change, capture.runs]
    while change.items and sum(len(part.items) for part in parts) > REVIEW_EVIDENCE_MAX:
        last = change.items.pop()  # the one this session's record says least of (`_BranchWork.collect`)
        change.leave_out(last.kind, last.label, "too_large")
    return pack_to_fit(target, capture.tasks, parts, change, over="branch", whole=capture.whole)


def _branch_offer(capture: _BranchCapture | None, latest: Latest) -> Json | None:
    if capture is None or not capture.worked:
        return None
    try:
        packet, _ = _branch_packet(capture)
    except _TooLarge:
        return None
    if packet_issue(packet) is not None:
        return None
    return {
        "target": packet["target"],
        "name": path_label(capture.branch.name),
        "base": path_label(capture.branch.base),
        "commits": sum(not commit.merge for commit in capture.branch.commits or ()),
        "files": capture.files,
        "tasks": len(packet["tasks"]),
        "leaves_out": packet["omissions"],
        "latest": latest(packet["target"]),
    }


def _offer(sources: ReviewSources, reading: _Reading, latest: Latest) -> Json:
    """What can be reviewed: the turn, whole or in parts, and beside it the session's branch, where it has one to itself."""
    offer = _turn_offer(_capture(sources, reading), latest)
    alone = reading.session.git and not _beside(reading.rows, reading.session)
    branch = _branch_offer(_capture_branch(sources, reading), latest) if alone and offer["state"] != "none" else None
    return offer if branch is None else {**offer, "branch": branch}


def _turn_offer(capture: _Capture, latest: Latest) -> Json:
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
        return _offer(sources, _read(sources, lineage), latest)
    except _NoTurn as nothing:
        return {"state": "none", "reason": nothing.reason}


def _refused(message: str, code: str, reason: str, offer: Json) -> EvidenceRefused:
    return EvidenceRefused(code, reason, message, offer)


def _pin(sources: ReviewSources, target: Json, latest: Latest) -> tuple[Json, Json]:
    """One capture held to one target: its packet, or the refusal that says what is there instead."""
    try:
        reading = _read(sources, target["lineage"])
        if target["scope"] == "branch":
            return _pin_branch(sources, reading, target, latest)
        capture = _capture(sources, reading)
    except _NoTurn as nothing:
        offer = {"state": "none", "reason": nothing.reason}
        if nothing.reason == "busy":
            raise _refused("The turn is not over", "not_finished", "evidence_changed", offer) from None
        raise _refused("The turn cannot be read", "stale_target", "evidence_missing", offer) from None

    def there_is() -> Json:
        return _offer(sources, reading, latest)

    session, scope, revision = capture.session, target["scope"], target["revision"]
    same_turn = target == _target(session, scope, revision)
    if same_turn and scope == "turn" and (capture.ambiguous or capture.partial):
        message = (
            "This turn's edits cannot be told apart from another session's"
            if capture.ambiguous
            else "The turn is too long to read whole"
        )
        raise _refused(message, "needs_scope", "evidence_changed" if capture.ambiguous else "evidence_too_large", there_is())
    there = [(scope_, revision_) for scope_, revision_, _, _ in _narrower(capture)] + [("turn", capture.revision())]
    if not same_turn or (scope, revision) not in there:
        raise _refused("The work has changed since it was offered", "stale_target", "evidence_changed", there_is())
    try:
        packet, provenance = _packet(capture, scope, revision)
    except _TooLarge:
        code = "needs_scope" if scope == "turn" else "stale_target"
        raise _refused("The evidence does not fit one review", code, "evidence_too_large", there_is()) from None
    if packet_issue(packet) is not None:
        raise _refused("The turn has nothing to check", "stale_target", "evidence_missing", there_is())
    return packet, provenance


def _pin_branch(sources: ReviewSources, reading: _Reading, target: Json, latest: Latest) -> tuple[Json, Json]:
    capture = None if _beside(reading.rows, reading.session) else _capture_branch(sources, reading)
    if capture is not None and capture.worked and target == _target(capture.session, "branch", capture.revision):
        try:
            packet, provenance = _branch_packet(capture)
            if packet_issue(packet) is None:
                return packet, provenance
        except _TooLarge:
            pass
    message = "The branch has changed since it was offered"
    raise _refused(message, "stale_target", "evidence_changed", _offer(sources, reading, latest))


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
        reading = _read(sources, wanted["lineage"], wanted["turn"])
        if wanted["scope"] == "branch":
            moved = _branch_moved(sources, reading, wanted, digest)
            return stale(*moved) if moved else {"state": "current", "checked_at": checked_at}
        capture = _capture(sources, reading)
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
    if digest is not None and not _same_evidence(sources, reading, capture, wanted, digest):
        return stale("evidence", revision)
    return {"state": "current", "checked_at": checked_at}


def _branch_moved(sources: ReviewSources, reading: _Reading, target: Json, digest: str | None) -> tuple[str, str | None] | None:
    """What moved of a reviewed branch and where it stands now, or None. `_NoTurn` when its checkout cannot say."""
    root = reading.session.root
    if not reading.session.git or root is None or sources.git(root, "rev-parse", "--verify", "HEAD") is None:
        raise _NoTurn("no_transcript")
    capture = _capture_branch(sources, reading)
    if capture is None:
        return "revision", None  # its checkout is on another branch now, or on none
    if capture.revision != target["revision"]:
        return "revision", capture.revision
    if capture.later:
        return "turn", capture.revision
    # Fewer lines of it are shown while another session may have written here: as in `_same_evidence`, no change of the work.
    for strict in (None, True, False) if digest is not None else ():
        again = capture if strict is None else _capture_branch(sources, reading, strict)
        try:
            if again is not None and evidence_digest(_branch_packet(again)[0]["evidence"]) == digest:
                return None
        except _TooLarge:
            continue
    return ("evidence", capture.revision) if digest is not None else None


def _same_evidence(sources: ReviewSources, reading: _Reading, capture: _Capture, target: Json, digest: str) -> bool:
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
    return any(same(_capture(sources, reading, strict)) for strict in (True, False))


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


def _differing(git: GitRunner, root: str, base: str, head: str) -> list[str] | None:
    """Every file that differs between two commits, in path order."""
    listed = git(root, "diff-tree", "-r", "--name-only", "--no-renames", "-z", base, head)
    return None if listed is None else [os.fsdecode(name) for name in listed.split(b"\0") if name]


def _each_change(part: _Part, paths: Iterable[str], show: Callable[[str, str, str], None]) -> None:
    """One difference per file: `show` puts a path's own in `part`, by its kind and label. A file that keeps secrets, and one
    past what a packet has places for, is only named."""
    for number, path in enumerate(paths):
        kind, label = _kind(path), part.name(path)
        if number >= REVIEW_EVIDENCE_MAX:
            part.leave_out(kind, label, "too_large")
        elif keeps_secrets(path):
            part.leave_out(kind, label, "secret")
        else:
            show(path, kind, label)


def delivered_change(git: GitRunner, root: str, base: str, head: str, edits: Sequence[_Edit] = ()) -> tuple[_Part, list[str]]:
    """Every file that differs between two commits, in path order, and their paths. `edits`: those of the conversation, where it
    is known, which can have written a file that keeps secrets and that git never had."""
    paths, part = _differing(git, root, base, head), _Part()
    if paths is None:
        raise EvidenceRefused("stale_target", "evidence_missing", "The delivered commit cannot be read")
    secrets = KnownSecrets(git, root, Delivery(base, head, commits_between(git, root, base, head)), edits, _status_of(git, root))

    def show(path: str, kind: str, label: str) -> None:
        hunks, unread = _hunks_between(git, root, (base, head), path, CONTEXT_LINES)
        if unread:
            part.leave_out(kind, label, unread)
        elif secrets.are_in(path, hunks):
            part.leave_out(kind, label, "secret")
        else:
            source = {"from": "commit", "commit": head, "base": base, "path": path}
            part.add(kind, label, "".join(hunks).rstrip("\n"), source)

    _each_change(part, paths, show)
    return part, paths


def conversation_runs(sources: ReviewSources, row: Mapping[str, Any]) -> _Part:
    """The newest test runs of a live session's whole conversation, which may still be going on."""
    part = _Part()
    entries: Sequence[Json] = []
    clipped = False
    if sources.kind_of(row.get("profile")) == "codex":
        try:
            _, rollout, clipped = _rollout_of(sources, row)
            entries = rollout.entries
        except _NoTurn:
            clipped = True
    elif (path := normalize_transcript_path(sources.transcripts.paths().get(row["session"]))) is not None:
        try:
            lines, clipped = _tail(path, TRANSCRIPT_MAX_BYTES)
            entries = parse_entries(lines)
        except OSError:
            clipped = True
    record = _record_of(entries)
    _add_conversation_runs(part, record.commands, record.edits, clipped=clipped)
    return part


def _add_conversation_runs(part: _Part, commands: Iterable[_Command], edits: Iterable[_Edit], *, clipped: bool) -> list[str]:
    """The newest test runs of a conversation, and their commands. `clipped`: it was not read from its beginning."""
    runs = _test_runs(commands)
    newest = sorted(runs, key=lambda line: runs[line][-1].at)[-CONVERSATION_RUNS_MAX:]
    _add_runs(part, {line: runs[line] for line in newest}, edits, "conversation")
    if clipped or len(runs) > len(newest):
        part.leave_out("test_result", "Older test runs of this conversation", "too_large")
    if not runs:
        part.leave_out("test_result", "A test run of this conversation", "missing")
    return [runs[line][-1].command for line in newest]


def pack_to_fit(
    target: Json, tasks: Sequence[tuple[str, str]], parts: Sequence[_Part], spare: _Part, *, over: str, whole: bool
) -> tuple[Json, Json]:
    """`pack`, with the largest items of `spare` (one of `parts`) left out by name until it fits: a task whose proof went is
    then unproven, never held. `_TooLarge` when it does not fit without any of them."""
    while True:
        try:
            if sum(len(item.text) for part in parts for item in part.items) > REVIEW_PACKET_MAX_BYTES:
                raise _TooLarge  # its JSON is no shorter
            return pack(target, tasks, parts, over=over, whole=whole)
        except _TooLarge:
            if not spare.items:
                raise
            largest = max(spare.items, key=lambda item: utf8_bytes(item.text))
            spare.items.remove(largest)
            spare.leave_out(largest.kind, largest.label, "too_large")


def pin_delivery(
    target: Json, tasks: Sequence[tuple[str, str]], parts: Sequence[_Part], spare: _Part, captured_at: float, *, whole: bool
) -> PinnedEvidence:
    """The packet of a LEAD step's delivery. `whole`: owned by `pack`. `spare`: owned by `pack_to_fit`."""
    try:
        packet, provenance = pack_to_fit(target, tasks, parts, spare, over="step", whole=whole)
    except _TooLarge:
        raise EvidenceRefused("stale_target", "evidence_too_large", "The delivery does not fit one review") from None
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
    of_commit = scope in ("commit", "pull_request")
    if scope not in ("branch", "turn") and of_commit == (REVIEW_DIGEST_RE.fullmatch(revision) is not None):
        return None
    if (scope == "pull_request") != (REVIEW_PULL_TURN_RE.fullmatch(value["turn"]) is not None):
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
