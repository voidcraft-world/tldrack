"""How much of an agent's context is rack call output: the baseline a script runner is measured against.

── THE QUESTION ────────────────────────────────────────────────────────────────
An agent reaches the rack two ways: the `tldrack` CLI in a shell, and HTTP to a local bridge port. Each
answer lands in the agent's context whole. A runner that executes a script against the rack and hands
back only a bounded result would save those bytes, so it is worth a trial only if they are a real share
of what the agent reads. This module measures that share from the ledger, the same way every time, so
a later comparison (with the runner on) reads the same numbers.

── THE PROTOCOL ────────────────────────────────────────────────────────────────
- **Sample**: conversations started in the window (default the 30 days ending at the ledger's newest
  session start). A conversation is a thread's main files (a resume is a new file that copies its
  thread's history: `laya_links.thread_files` owns the join, and a copied entry is counted once) plus
  the subagent and workflow files they spawned. Headless calls and Codex auto-review threads are machine
  calls with no rack of their own: left out, and counted as left out.
- **Cohorts**, by the rack markers in the main files' prompts (`relay.rack_tag`): `lead` holds a
  `<rack-wake` (a LEAD launch, wake or resume), `worker` holds a `<lead-message` and no wake, `plain`
  holds neither. Every lead and every worker conversation is in the sample; a plain one only when it made
  at least one rack call.
- **What counts as context** ("observed context bytes"): the UTF-8 bytes of what the transcript records
  the model reading or writing in the conversation, each once: user and assistant text, tool call inputs
  (Claude's `tool_use` input as compact JSON, Codex's arguments as written) and tool results. Left out,
  on both sides of the ratio alike: the system prompt and tool definitions (never in the transcript),
  thinking and reasoning (stored encrypted or empty), Claude's attachment and request-copy lines, Codex
  developer messages and compaction replays. Images are counted, never measured: their bytes are not
  what the model reads.
- **A rack call** is a shell command (any tool input with a `command` string; Codex's shell and exec
  tools) with `tldrack` in command position, or a loopback URL on a bridge port handed to an HTTP
  client. `classify_command` reads the shell's own structure: quotes, `$(…)`, heredocs and comments, so
  a commit message or a body file that mentions `tldrack` is not a call.
- **Its output** is its tool result, matched by the tool call's own id, measured on the same basis as
  the denominator. A call run in the background answers "running" at once; its real output arrives
  later as a `<task-notification>` naming the same tool-use id, or as a read of its output file. Those
  are counted as DEFERRED output of the same call.
- **Missing output is never zero.** A call with no matching result is UNMATCHED: left out of the share
  and out of coverage (matched / calls). A background call whose later output never shows up is
  DEFERRED-UNSEEN: its first answer is counted, and the count of them is reported beside it.
- A call that also ran other commands (`tldrack lead close S1; gh pr view 3`) is MIXED: the transcript
  holds one output for the whole command, so its rack share cannot be read off. Each cohort reports
  three figures: LOWER counts no mixed byte, UPPER every one, ESTIMATE the smaller of a mixed call's
  output and the median output of the same verb's pure calls (`_cohort`). Filters of a rack call's own
  output (`| head`), silent commands (`rm`, `mkdir`) and writes to a file (`cat > f <<EOF`) never make a
  call mixed: they put nothing else in front of the agent.

── WHAT LEAVES THIS MODULE ─────────────────────────────────────────────────────
Counts, byte totals and rack verbs (`lead status`, `/snapshot`) only: never a command line, a result,
a path or a conversation id. The sample rows (`--sample`) name a file id and a tool-call id, which are
keys into the operator's own ledger and stay on this machine.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import statistics
from collections import Counter, defaultdict
from collections.abc import Container, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tldrack.ledger import archive
from tldrack.ledger.claude_fold import HEAD_BYTES, SKIP_HEADS, opens_turn
from tldrack.ledger.relay import rack_tag
from tldrack.pane_typist import RACK_TAGS

WINDOW_DAYS = 30.0
#: The bridge's ports: ttyd and the status listener, live (7681/7682) and the dev rack's (7781/7791).
BRIDGE_PORTS = frozenset({7681, 7682, 7781, 7791})
#: The kinds of conversation file that belong to a session. Headless and auto-review are machine calls.
SESSION_KINDS = ("main", "subagent", "workflow")
COHORTS = ("lead", "worker", "plain")
#: The operator's go threshold for a runner trial (plan 2.1, decision D-2b5b210d): rack output at least
#: this share of observed context bytes in either cohort. Only compared against, never decided here.
GO_SHARE = 0.05

LEAD_TAG, WORKER_TAG = RACK_TAGS[:2]  # "<rack-wake", "<lead-message"


# ── the classifier ──────────────────────────────────────────────────────────


@dataclass
class Segment:
    """One simple command: its words, and the heredoc bodies fed to it."""

    words: list[str] = field(default_factory=list)
    heredocs: list[str] = field(default_factory=list)
    #: It reads the previous command's output through a pipe.
    piped: bool = False


_OPERATORS = ("&&", "||", ";;", "|&", ";", "|", "&", "(", ")")
_HEREDOC = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")


def split_command(text: str) -> list[Segment]:
    """Split shell text into simple commands, quote- and heredoc-aware, recursing into `$(…)` and backticks.

    Not a shell: it never expands anything. It only has to know where a command word stands, so a word
    inside quotes or a heredoc body is never one."""
    segments: list[Segment] = []
    current = Segment()
    word: list[str] = []
    in_word = False
    pending_heredocs: list[tuple[str, bool, Segment]] = []
    i, n = 0, len(text)

    def end_word() -> None:
        nonlocal word, in_word
        if in_word:
            current.words.append("".join(word))
        word, in_word = [], False

    def end_segment(operator: str = "") -> None:
        nonlocal current
        end_word()
        if current.words or current.heredocs:
            segments.append(current)
            current = Segment()
        current.piped = operator in ("|", "|&")

    def take_substitution(start: int, closer: str) -> int:
        """Return the index after the matching closer, adding the inner command's segments."""
        depth, j = 1, start
        quote = None
        while j < n:
            ch = text[j]
            if quote:
                if ch == "\\" and quote == '"':
                    j += 2
                    continue
                if ch == quote:
                    quote = None
            elif ch in "'\"":
                quote = ch
            elif closer == ")" and text.startswith("$(", j):
                depth += 1
                j += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    segments.extend(split_command(text[start:j]))
                    return j + 1
            j += 1
        segments.extend(split_command(text[start:]))
        return n

    while i < n:
        ch = text[i]
        if ch == "\n":
            end_segment()
            i += 1
            for delimiter, strip_tabs, owner in pending_heredocs:
                body: list[str] = []
                while i < n:
                    eol = text.find("\n", i)
                    line = text[i:] if eol < 0 else text[i:eol]
                    i = n if eol < 0 else eol + 1
                    if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                        break
                    body.append(line)
                owner.heredocs.append("\n".join(body))
            pending_heredocs = []
            continue
        if ch in " \t\r":
            end_word()
            i += 1
            continue
        if ch == "#" and not in_word:
            eol = text.find("\n", i)
            i = n if eol < 0 else eol
            continue
        if ch == "\\":
            if i + 1 < n and text[i + 1] == "\n":
                i += 2
                continue
            word.append(text[i + 1 : i + 2])
            in_word = True
            i += 2
            continue
        if ch == "'":
            close = text.find("'", i + 1)
            close = n if close < 0 else close
            word.append(text[i + 1 : close])
            in_word = True
            i = close + 1
            continue
        if ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                if text[j] == "\\":
                    word.append(text[j + 1 : j + 2])
                    j += 2
                    continue
                if text.startswith("$(", j):
                    j = take_substitution(j + 2, ")")
                    continue
                if text[j] == "`":
                    j = take_substitution(j + 1, "`")
                    continue
                word.append(text[j])
                j += 1
            in_word = True
            i = j + 1
            continue
        if text.startswith("$(", i) and not text.startswith("$((", i):
            i = take_substitution(i + 2, ")")
            in_word = True
            continue
        if ch == "`":
            i = take_substitution(i + 1, "`")
            in_word = True
            continue
        if ch == "<" and text.startswith("<<", i) and not text.startswith("<<<", i):
            match = _HEREDOC.match(text, i)
            if match:
                end_word()
                pending_heredocs.append((match.group(3), match.group(1) == "-", current))
                i = match.end()
                continue
        if ch == "&" and (text.startswith("&>", i) or (word and word[-1] in "<>")):
            word.append(ch)  # a redirection: `2>&1`, `&>file`
            in_word = True
            i += 1
            continue
        operator = next((op for op in _OPERATORS if text.startswith(op, i)), None)
        if operator:
            end_segment(operator)
            i += len(operator)
            continue
        word.append(ch)
        in_word = True
        i += 1
    end_segment()
    return segments


_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_WRAPPERS = frozenset(
    {
        "command",
        "exec",
        "nohup",
        "time",
        "builtin",
        "noglob",
        "caffeinate",
        "!",
        "{",
        "}",
        "if",
        "then",
        "else",
        "elif",
        "do",
        "while",
        "until",
    }
)
#: `uv run` options that take a value; every other `-…` word is a flag.
_UV_VALUE_OPTIONS = frozenset({"--project", "--directory", "--with", "--python", "-p", "--package", "--env-file", "--extra"})
_VERB_WORD = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_HTTP_CLIENTS = frozenset({"curl", "wget", "http", "https", "xh", "httpie", "python", "python3", "node", "bun", "deno"})
#: A loopback URL. The scheme is optional because curl takes `localhost:7682/snapshot` as it is; a
#: script's text is only searched when it is fed to an HTTP client or an interpreter (`classify_command`).
_LOOPBACK_URL = re.compile(r"(?:https?://)?(?:127\.0\.0\.1|localhost|\[::1\]|0\.0\.0\.0):(\d{2,5})(/[A-Za-z0-9_./-]*)?")
#: Command words that move around, print a label, change files silently, or are the shell's own structure:
#: none puts output of its own in front of the agent, so none makes a call mixed.
_NOT_WORK = frozenset(
    {
        *("cd", "pushd", "popd", "true", "false", ":", "sleep", "echo", "printf", "set", "export", "unset", "local"),
        *("for", "case", "esac", "fi", "done", "in", "exit", "return", "wait", "trap", "test", "[", "[[", "]]"),
        *("rm", "mkdir", "touch", "cp", "mv", "ln", "chmod", "rmdir"),
    }
)
#: A stdout redirect to a file (`> f`, `>> f`, `1> f`, `&> f`; not `>&2`): that command's output never reaches the agent.
_TO_FILE = re.compile(r"^(?:1|&)?>>?(?!&)")
_ROUTE_SEGMENT = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,40}$")


def _command_words(words: list[str]) -> list[str]:
    """The words from the command word on: assignments and wrappers (`env`, `timeout 5`, `uv run …`) dropped."""
    i = 0
    while i < len(words):
        w = words[i]
        base = os.path.basename(w)
        if _ASSIGNMENT.match(w) or base in _WRAPPERS:
            i += 1
        elif base == "env":
            i += 1
            while i < len(words) and (words[i].startswith("-") or _ASSIGNMENT.match(words[i])):
                i += 1
        elif base in ("timeout", "gtimeout"):
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
            i += 1  # the duration
        elif base == "uv" and i + 1 < len(words) and words[i + 1] == "run":
            i += 2
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in _UV_VALUE_OPTIONS else 1
        else:
            return words[i:]
    return []


def _cli_verb(words: list[str]) -> str | None:
    """`lead status` for `tldrack lead status --json`; None when the words are not a tldrack call."""
    if not words:
        return None
    head = os.path.basename(words[0])
    rest: list[str]
    if head == "tldrack":
        rest = words[1:]
    elif head.startswith("python") and len(words) > 2 and words[1] == "-m" and words[2].split(".")[0] == "tldrack":
        rest = words[3:]
    else:
        return None
    verb = []
    for w in rest[:2]:
        if not _VERB_WORD.match(w):
            break
        verb.append(w)
    return " ".join(verb) or "(bare)"


def _route(path: str | None) -> str:
    """A bridge route's shape, never its query: `/lead/state`, `/plugin/laya/status`."""
    parts = [p for p in (path or "/").split("/") if p]
    keep = 3 if parts[:1] == ["plugin"] else 2
    shaped = []
    for p in parts[:keep]:
        if not _ROUTE_SEGMENT.match(p):
            break
        shaped.append(p)
    return "/" + "/".join(shaped)


@dataclass
class Classified:
    """What one shell command did to the rack: its rack calls, as verbs, and whether it did anything else."""

    verbs: list[str] = field(default_factory=list)
    other: bool = False

    @property
    def rack(self) -> bool:
        return bool(self.verbs)


def classify_command(text: str, ports: frozenset[int] = BRIDGE_PORTS, rack_tasks: Container[str] = ()) -> Classified:
    """Every rack call in one shell command: `cli:lead status`, `http:/snapshot`. `rack_tasks` are background
    rack calls' task ids: reading one's output file (`cat …/tasks/<id>.output`) reads rack output."""
    out = Classified()
    #: The previous command was a rack call, or a filter of one: a pipe after it only trims its output.
    feeding = False
    for segment in split_command(text):
        words = _command_words(segment.words)
        if not words:
            continue
        verb = _cli_verb(words)
        if verb is not None:
            out.verbs.append(f"cli:{verb}")
            feeding = True
            continue
        if segment.piped and feeding:
            continue
        feeding = False
        base = os.path.basename(words[0])
        if base in _HTTP_CLIENTS or base.startswith("python"):
            hits = [
                _route(m.group(2))
                for chunk in (*words[1:], *segment.heredocs)
                for m in _LOOPBACK_URL.finditer(chunk)
                if int(m.group(1)) in ports
            ]
            if hits:
                out.verbs.extend(f"http:{route}" for route in hits[:1])
                feeding = True
                continue
        if base in _NOT_WORK or any(_TO_FILE.match(w) for w in segment.words):
            continue
        if any((hit := _OUTPUT_FILE.search(w)) and hit.group(1) in rack_tasks for w in segment.words):
            feeding = True
            continue
        out.other = True
    return out


# ── reading a conversation file ─────────────────────────────────────────────


def utf8_len(text: object) -> int:
    return len(text.encode("utf-8", "surrogatepass")) if isinstance(text, str) else 0


def content_bytes(content: object) -> tuple[int, int]:
    """(text bytes, images) of a message or tool-result content: a string, or a list of blocks."""
    if isinstance(content, str):
        return utf8_len(content), 0
    if not isinstance(content, list):
        return 0, 0
    total = images = 0
    for block in content:
        if isinstance(block, str):
            total += utf8_len(block)
        elif isinstance(block, dict):
            kind = block.get("type")
            if kind in ("image", "input_image"):
                images += 1
            elif isinstance(block.get("text"), str):
                total += utf8_len(block["text"])
    return total, images


def input_bytes(value: object) -> int:
    """A tool call's input as the model wrote it: a string as is, an object as compact JSON."""
    if isinstance(value, str):
        return utf8_len(value)
    if value is None:
        return 0
    return utf8_len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


@dataclass
class Call:
    """One rack call, with where its output went."""

    call_id: str
    verbs: list[str]
    mixed: bool
    background: bool = False
    result_bytes: int | None = None  # None: no result was seen
    task_id: str | None = None
    deferred_bytes: int = 0
    deferred_seen: bool = False
    #: The ledger file the call was made in (a key into the operator's own ledger, for `--sample`).
    file_id: int | None = None


@dataclass
class FileMeasure:
    """One conversation's measure, fed file by file: a resume's result can answer a call its thread's
    earlier file made, and a background call's output can arrive in a later file."""

    observed: int = 0
    images: int = 0
    calls: dict[str, Call] = field(default_factory=dict)
    prompts_lead: bool = False
    prompts_worker: bool = False
    #: Main-file turns. Claude skips copied entries across resumes. Codex takes the ledger's count
    #: in measure_thread, where codex_fold has already resolved duplicate prompt representations.
    turns: int = 0
    tool_calls: int = 0
    undecodable_lines: int = 0
    #: The ledger file being read now, stamped on each call it makes.
    file_id: int | None = None
    #: Claude entries already counted: a resume copies its thread's history into the new file.
    copied_entries: int = 0
    seen: set[str] = field(default_factory=set)
    #: background task id → its call
    by_task: dict[str, Call] = field(default_factory=dict)
    #: tool_use_id → the background call whose output that tool reads
    readers: dict[str, Call] = field(default_factory=dict)


_NOTIFICATION = re.compile(r"<task-notification>.*?</task-notification>", re.DOTALL)
_NOTIFIED_TOOL = re.compile(r"<tool-use-id>\s*([A-Za-z0-9_-]+)\s*</tool-use-id>")
_BACKGROUND_ID = re.compile(r"running in background with ID:\s*([A-Za-z0-9_-]+)")
_OUTPUT_FILE = re.compile(r"/tasks/([A-Za-z0-9_-]+)\.output\b")
#: Tools that read a background task's output, and the input key naming the task.
_TASK_READERS = {"BashOutput": "bash_id", "TaskOutput": "task_id"}


def _mark_prompt(measure: FileMeasure, text: str) -> None:
    tag = rack_tag(text[:512])
    if tag == LEAD_TAG:
        measure.prompts_lead = True
    elif tag == WORKER_TAG:
        measure.prompts_worker = True


def measure_claude(
    lines: Iterable[bytes], ports: frozenset[int] = BRIDGE_PORTS, *, into: FileMeasure | None = None, prompts: bool = True
) -> FileMeasure:
    """Add one Claude file to `into` (a new measure by default). `prompts` is False for a subagent's
    file: the prompts that decide a cohort are the main thread's."""
    m = into if into is not None else FileMeasure()
    by_task, readers = m.by_task, m.readers
    for raw in lines:
        if not raw.strip() or any(marker in raw[:HEAD_BYTES] for marker in SKIP_HEADS):
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            m.undecodable_lines += 1
            continue
        if not isinstance(entry, dict) or entry.get("type") not in ("user", "assistant"):
            continue
        uuid = entry.get("uuid")
        if isinstance(uuid, str):
            if uuid in m.seen:
                m.copied_entries += 1
                continue
            m.seen.add(uuid)
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if prompts and entry["type"] == "user" and opens_turn(entry, content):
            m.turns += 1
        blocks: list[Any] = content if isinstance(content, list) else [content] if isinstance(content, str) else []
        for block in blocks:
            if isinstance(block, str):
                size, _ = content_bytes(block)
                m.observed += size
                if entry["type"] == "user":
                    if prompts:
                        _mark_prompt(m, block)
                    _notifications(block, m, by_task)
                continue
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text":
                size, _ = content_bytes([block])
                m.observed += size
                if entry["type"] == "user":
                    if prompts:
                        _mark_prompt(m, block.get("text") or "")
                    _notifications(block.get("text") or "", m, by_task)
            elif kind == "image":
                m.images += 1
            elif kind == "tool_use":
                m.tool_calls += 1
                m.observed += input_bytes(block.get("input"))
                _claude_call(block, m, by_task, readers, ports)
            elif kind == "tool_result":
                size, images = content_bytes(block.get("content"))
                m.observed += size
                m.images += images
                _claude_result(block, entry, size, m, by_task, readers)
    return m


def _claude_call(block: dict, m: FileMeasure, by_task: dict[str, Call], readers: dict[str, Call], ports: frozenset[int]) -> None:
    call_id, name, tool_input = block.get("id"), block.get("name"), block.get("input")
    if not isinstance(call_id, str) or not isinstance(tool_input, dict):
        return
    command = tool_input.get("command")
    if isinstance(command, str):
        found = classify_command(command, ports, by_task)
        if found.rack:
            # A rack call that also reads a background rack call's output file: those bytes are in this
            # call's result, so the background call's output was seen, and is counted once, here.
            for read_back in _OUTPUT_FILE.finditer(command):
                if read_back.group(1) in by_task:
                    by_task[read_back.group(1)].deferred_seen = True
            m.calls[call_id] = Call(
                call_id, found.verbs, found.other, background=bool(tool_input.get("run_in_background")), file_id=m.file_id
            )
            return
        task = _OUTPUT_FILE.search(command)
        if task and task.group(1) in by_task:
            readers[call_id] = by_task[task.group(1)]
        return
    if name == "WebFetch" and isinstance(tool_input.get("url"), str):
        url = _LOOPBACK_URL.match(tool_input["url"])  # WebFetch: a URL, scheme and all
        if url and int(url.group(1)) in ports:
            m.calls[call_id] = Call(call_id, [f"http:{_route(url.group(2))}"], False, file_id=m.file_id)
        return
    path = tool_input.get("file_path")
    task_key = _TASK_READERS.get(str(name))
    task_id = tool_input.get(task_key) if task_key else None
    if isinstance(path, str):
        output_file = _OUTPUT_FILE.search(path)
        task_id = output_file.group(1) if output_file else None
    if isinstance(task_id, str) and task_id in by_task:
        readers[call_id] = by_task[task_id]


def _claude_result(
    block: dict, entry: dict, size: int, m: FileMeasure, by_task: dict[str, Call], readers: dict[str, Call]
) -> None:
    tool_use_id = block.get("tool_use_id")
    if not isinstance(tool_use_id, str):
        return
    call = m.calls.get(tool_use_id)
    if call is not None:
        call.result_bytes = (call.result_bytes or 0) + size
        if call.background:
            facts = entry.get("toolUseResult")
            task_id = facts.get("backgroundTaskId") if isinstance(facts, dict) else None
            if not isinstance(task_id, str):
                text = block.get("content")
                hit = _BACKGROUND_ID.search(text if isinstance(text, str) else json.dumps(text))
                task_id = hit.group(1) if hit else None
            if task_id:
                call.task_id = task_id
                by_task[task_id] = call
        return
    reader_of = readers.pop(tool_use_id, None)
    if reader_of is not None:
        reader_of.deferred_bytes += size
        reader_of.deferred_seen = True


def _notifications(text: str, m: FileMeasure, by_task: dict[str, Call]) -> None:
    if "<task-notification>" not in text:
        return
    for note in _NOTIFICATION.finditer(text):
        hit = _NOTIFIED_TOOL.search(note.group(0))
        call = m.calls.get(hit.group(1)) if hit else None
        if call is not None and call.background:
            call.deferred_bytes += utf8_len(note.group(0))
            call.deferred_seen = True


_JS_CMD = re.compile(r"\bcmd\s*:\s*(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`)", re.DOTALL)


def codex_commands(payload: dict) -> list[str]:
    """The shell commands one Codex tool call ran: a `shell` argv, an `exec_command` cmd, or the `cmd:`
    strings of an `exec` script."""
    kind = payload.get("type")
    if kind == "local_shell_call":
        action = payload.get("action")
        argv = action.get("command") if isinstance(action, dict) else None
        return [_argv_text(argv)] if isinstance(argv, list) else []
    if kind == "custom_tool_call":
        script = payload.get("input")
        return [_js_string(m.group(1)) for m in _JS_CMD.finditer(script)] if isinstance(script, str) else []
    if kind != "function_call":
        return []
    try:
        args = json.loads(payload.get("arguments") or "{}")
    except (TypeError, ValueError):
        return []
    if not isinstance(args, dict):
        return []
    command = args.get("cmd", args.get("command"))
    if isinstance(command, list):
        return [_argv_text(command)]
    return [command] if isinstance(command, str) else []


def _argv_text(argv: list) -> str:
    words = [w for w in argv if isinstance(w, str)]
    if len(words) >= 3 and os.path.basename(words[0]) in ("bash", "sh", "zsh") and words[1] in ("-c", "-lc"):
        return words[2]
    return " ".join(words)


def _js_string(literal: str) -> str:
    body = literal[1:-1]
    if literal[0] == '"':
        try:
            return json.loads(literal)
        except ValueError:
            return body
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), body)


def measure_codex(
    lines: Iterable[bytes], ports: frozenset[int] = BRIDGE_PORTS, *, into: FileMeasure | None = None, prompts: bool = True
) -> FileMeasure:
    """Add one Codex rollout to `into`; `prompts` as `measure_claude`'s."""
    m = into if into is not None else FileMeasure()
    for raw in lines:
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            m.undecodable_lines += 1
            continue
        if not isinstance(entry, dict) or entry.get("type") != "response_item":
            continue
        payload = entry.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = payload.get("type")
        if kind == "message":
            if payload.get("role") not in ("user", "assistant"):
                continue
            size, images = content_bytes(payload.get("content"))
            m.observed += size
            m.images += images
            if payload.get("role") == "user" and prompts:
                for block in payload.get("content") or []:
                    if isinstance(block, dict) and isinstance(block.get("text"), str):
                        _mark_prompt(m, block["text"])
        elif kind in ("function_call", "custom_tool_call", "local_shell_call"):
            m.tool_calls += 1
            m.observed += input_bytes(payload.get("arguments", payload.get("input", payload.get("action"))))
            call_id = payload.get("call_id")
            verbs: list[str] = []
            other = False
            for command in codex_commands(payload):
                found = classify_command(command, ports)
                verbs.extend(found.verbs)
                other = other or found.other
            if verbs and isinstance(call_id, str):
                m.calls[call_id] = Call(call_id, verbs, other, file_id=m.file_id)
        elif kind in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
            output = payload.get("output")
            if isinstance(output, dict):  # an older shape: {"content": …}
                output = output.get("content")
            size, images = content_bytes(output)
            m.observed += size
            m.images += images
            call = m.calls.get(payload.get("call_id"))  # type: ignore[arg-type]
            if call is not None:
                call.result_bytes = (call.result_bytes or 0) + size
    return m


# ── the sample ──────────────────────────────────────────────────────────────


@dataclass
class Source:
    """Where a file's bytes were read from, for coverage."""

    lines: list[bytes]
    origin: str  # source | archive | missing


def read_file(row: sqlite3.Row) -> Source:
    """The live transcript when it is still there and at least as long as its archive, else the archive."""
    path = Path(row["path"])
    try:
        if path.is_file() and path.stat().st_size >= (row["archived_bytes"] or 0):
            return Source(path.read_bytes().splitlines(), "source")
    except OSError:
        pass
    if row["archive_path"]:
        try:
            return Source(archive.read_archive(Path(row["archive_path"])).splitlines(), "archive")
        except (OSError, ValueError, RuntimeError):
            pass
    return Source([], "missing")


def window_end(conn: sqlite3.Connection) -> float | None:
    row = conn.execute("SELECT MAX(started_at) FROM sessions").fetchone()
    return row[0] if row else None


def measure(
    conn: sqlite3.Connection,
    *,
    days: float = WINDOW_DAYS,
    until: float | None = None,
    ports: frozenset[int] = BRIDGE_PORTS,
    read=read_file,
    sample: int = 0,
) -> dict[str, Any]:
    """The baseline, per cohort. `read` is how a file row becomes lines (tests pass their own)."""
    end = until if until is not None else window_end(conn)
    if end is None:
        return {"window": None, "cohorts": {}, "note": "the ledger holds no sessions"}
    start = end - days * 86400
    rows = window_rows(conn, start, end)
    excluded = Counter(r["kind"] for r in rows if r["kind"] not in SESSION_KINDS)
    threads = _threads([r for r in rows if r["kind"] in SESSION_KINDS])

    cohorts: dict[str, list[Conversation]] = {name: [] for name in COHORTS}
    orphans = 0
    for files in threads:
        orphans += not any(r["kind"] == "main" for r in files)
        conversation = measure_thread(files, ports, read)
        if conversation.in_sample():
            cohorts[conversation.cohort].append(conversation)

    result: dict[str, Any] = {
        "window": {"start": start, "end": end, "days": days},
        "go_share": GO_SHARE,
        "ports": sorted(ports),
        "cohorts": {name: _cohort(convs) for name, convs in cohorts.items()},
        "excluded_files": dict(excluded),
        "conversations_without_main_file": orphans,
    }
    if sample:
        rows_out = [
            {"cohort": name, "file_id": call.file_id, "call_id": call.call_id, "verbs": call.verbs, **_call_bytes(call)}
            for name, convs in cohorts.items()
            for conv in convs
            for call in conv.measure.calls.values()
        ]
        rows_out.sort(key=lambda s: (s["cohort"], s["file_id"] or 0, s["call_id"]))
        step = max(1, len(rows_out) // sample)
        result["sample"] = rows_out[::step][:sample]
    return result


@dataclass
class Conversation:
    measure: FileMeasure
    origins: Counter
    source: str

    @property
    def cohort(self) -> str:
        """`lead`, `worker` or `plain`, by the main files' prompts (module docstring § Cohorts)."""
        return "lead" if self.measure.prompts_lead else "worker" if self.measure.prompts_worker else "plain"

    def in_sample(self) -> bool:
        """Every lead and worker conversation; a plain one only with at least one rack call."""
        return self.cohort != "plain" or bool(self.measure.calls)


def window_rows(conn: sqlite3.Connection, start: float, end: float) -> list[sqlite3.Row]:
    """Every conversation file whose session started in [start, end], with what `_threads` and `read_file` need."""
    return conn.execute(
        """SELECT f.id, f.path, f.archive_path, f.archived_bytes, s.source, s.kind, s.session_id,
                  s.parent_session_id, s.started_at, s.ended_at, s.first_prompt, s.cwd, s.turns
           FROM sessions s JOIN files f ON f.id = s.file_id
           WHERE s.started_at >= ? AND s.started_at <= ?""",
        (start, end),
    ).fetchall()


def measure_thread(files: list[sqlite3.Row], ports: frozenset[int] = BRIDGE_PORTS, read=read_file) -> Conversation:
    """One conversation (a `_threads` entry), every file read into one measure, the thread's own first."""
    conversation = Conversation(FileMeasure(), Counter(), files[0]["source"])
    for r in files:
        src = read(r)
        conversation.measure.file_id = r["id"]
        if r["source"] == "codex" and r["kind"] == "main":
            conversation.measure.turns += r["turns"]
        reader = measure_codex if r["source"] == "codex" else measure_claude
        reader(src.lines, ports, into=conversation.measure, prompts=r["kind"] == "main")
        conversation.origins[src.origin] += 1
    return conversation


def threads(rows: list[sqlite3.Row]) -> list[list[sqlite3.Row]]:
    """The conversations among `rows`, session kinds only: `_threads`, for another protocol's reader."""
    return _threads([r for r in rows if r["kind"] in SESSION_KINDS])


def cohort_numbers(conversations: list[Conversation]) -> dict[str, Any]:
    """`_cohort`'s numbers for any group of conversations, for another protocol's reader (the trial's arms)."""
    return _cohort(conversations)


def _threads(rows: list[sqlite3.Row]) -> list[list[sqlite3.Row]]:
    """Conversations: a thread's main files (a resume shares the start, first prompt and cwd of the file it
    copied: `laya_links.thread_files`), its own first, then the subagent and workflow files they spawned.
    A subagent whose parent started before the window is a conversation of its own."""
    threads: dict[tuple, list[sqlite3.Row]] = defaultdict(list)
    by_session: dict[tuple[str, str | None], tuple] = {}
    mains = sorted((r for r in rows if r["kind"] == "main"), key=lambda r: (r["ended_at"] or 0.0, r["id"]))
    for r in mains:
        key = ("main", r["source"], r["started_at"], r["first_prompt"], r["cwd"])
        threads[key].append(r)
        by_session[(r["source"], r["session_id"])] = key
    for r in sorted((r for r in rows if r["kind"] != "main"), key=lambda r: (r["started_at"] or 0.0, r["id"])):
        parent = (r["source"], r["parent_session_id"] or r["session_id"])
        threads[by_session.get(parent, ("orphan", *parent))].append(r)
    return list(threads.values())


def _call_bytes(call: Call) -> dict[str, Any]:
    return {
        "result_bytes": call.result_bytes,
        "deferred_bytes": call.deferred_bytes if call.background else None,
        "background": call.background,
        "mixed": call.mixed,
    }


def _spent(call: Call) -> int:
    return (call.result_bytes or 0) + call.deferred_bytes


def _cohort(conversations: list[Conversation]) -> dict[str, Any]:
    """One cohort's numbers. A mixed call's rack share is unknowable from the transcript, so three
    figures: LOWER counts none of it, UPPER all of it, ESTIMATE the smaller of its output and the median
    output of the same verb's pure calls in this cohort (all of it when the verb has no pure call)."""
    calls = [call for conv in conversations for call in conv.measure.calls.values()]
    matched = [call for call in calls if call.result_bytes is not None]
    pure_sizes: dict[str, list[int]] = defaultdict(list)
    for call in matched:
        if not call.mixed:
            pure_sizes[call.verbs[0]].append(_spent(call))
    reference = {verb: statistics.median(sizes) for verb, sizes in pure_sizes.items()}

    def estimate(call: Call) -> float:
        spent = _spent(call)
        return min(spent, reference.get(call.verbs[0], spent)) if call.mixed else spent

    observed = sum(conv.measure.observed for conv in conversations)
    upper = sum(_spent(call) for call in matched)
    lower = sum(_spent(call) for call in matched if not call.mixed)
    central = sum(estimate(call) for call in matched)
    by_verb: dict[str, list[float]] = defaultdict(lambda: [0, 0, 0.0])
    for call in matched:
        row = by_verb[call.verbs[0]]
        row[0] += 1
        row[1] += _spent(call)
        row[2] += estimate(call)
    shares = [
        sum(estimate(c) for c in conv.measure.calls.values() if c.result_bytes is not None) / conv.measure.observed
        for conv in conversations
        if conv.measure.observed
    ]
    background = [call for call in matched if call.background]
    origins: Counter = Counter()
    sources: Counter = Counter()
    for conv in conversations:
        origins.update(conv.origins)
        sources[conv.source] += 1
    share = lambda part: part / observed if observed else None  # noqa: E731
    return {
        "conversations": len(conversations),
        "conversations_by_source": dict(sources),
        "files": sum(origins.values()),
        "files_by_origin": dict(origins),
        "observed_bytes": observed,
        "copied_entries_skipped": sum(conv.measure.copied_entries for conv in conversations),
        "images": sum(conv.measure.images for conv in conversations),
        "tool_calls": sum(conv.measure.tool_calls for conv in conversations),
        "undecodable_lines": sum(conv.measure.undecodable_lines for conv in conversations),
        "calls": len(calls),
        "calls_cli": sum(1 for call in calls if call.verbs[0].startswith("cli:")),
        "calls_http": sum(1 for call in calls if call.verbs[0].startswith("http:")),
        "matched": len(matched),
        "unmatched": len(calls) - len(matched),
        "coverage": len(matched) / len(calls) if calls else None,
        "background": len(background),
        "deferred_seen": sum(1 for call in background if call.deferred_seen),
        "deferred_unseen": sum(1 for call in background if not call.deferred_seen),
        "direct_bytes": sum(call.result_bytes or 0 for call in matched),
        "deferred_bytes": sum(call.deferred_bytes for call in matched),
        "mixed_calls": sum(1 for call in matched if call.mixed),
        "rack_bytes": {"lower": lower, "estimate": round(central), "upper": upper},
        "share": {"lower": share(lower), "estimate": share(central), "upper": share(upper)},
        "meets_go_share": {
            name: (None if value is None else value >= GO_SHARE)
            for name, value in (("lower", share(lower)), ("estimate", share(central)), ("upper", share(upper)))
        },
        "median_conversation_share": statistics.median(shares) if shares else None,
        "top_verbs": [
            {"verb": verb, "calls": n, "bytes": b, "estimate": round(e)}
            for verb, (n, b, e) in sorted(by_verb.items(), key=lambda kv: -kv[1][2])[:12]
        ],
    }


# ── the report ──────────────────────────────────────────────────────────────


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.2f}%"


def _mb(n: float) -> str:
    return f"{n / 1e6:.2f} MB"


def render(result: dict[str, Any]) -> Iterator[str]:
    """The report as text lines: counts, bytes and verbs only."""
    from datetime import datetime, timezone

    window = result.get("window")
    if not window:
        yield f"rack calls · {result.get('note')}"
        return

    def day(t: float) -> str:
        return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")

    yield f"rack calls · window {day(window['start'])} → {day(window['end'])} ({window['days']:g} days) · ports {result['ports']}"
    yield f"go bar · rack output ≥ {_pct(result['go_share'])} of observed context bytes in either cohort (plan 2.1)"
    for name in COHORTS:
        c = result["cohorts"][name]
        s, b, meets = c["share"], c["rack_bytes"], c["meets_go_share"]
        yield ""
        yield (
            f"── {name.upper()} · {c['conversations']} conversations {c['conversations_by_source']} · "
            f"{c['files']} files read from {c['files_by_origin']}"
        )
        yield (
            f"share · estimate {_pct(s['estimate'])} · lower {_pct(s['lower'])} · upper {_pct(s['upper'])} · "
            f"median conversation {_pct(c['median_conversation_share'])}"
        )
        yield f"at or above the bar · estimate {meets['estimate']} · lower {meets['lower']} · upper {meets['upper']}"
        yield (
            f"rack output {_mb(b['estimate'])} (lower {_mb(b['lower'])} · upper {_mb(b['upper'])}; "
            f"deferred {_mb(c['deferred_bytes'])}) of {_mb(c['observed_bytes'])} observed"
        )
        yield (
            f"calls {c['calls']} (cli {c['calls_cli']} · http {c['calls_http']}) · matched {c['matched']} · "
            f"UNMATCHED {c['unmatched']} · coverage {_pct(c['coverage'])} · mixed {c['mixed_calls']}"
        )
        yield (
            f"background {c['background']} · deferred output seen {c['deferred_seen']} · DEFERRED-UNSEEN {c['deferred_unseen']}"
        )
        yield (
            f"tool calls {c['tool_calls']} · images {c['images']} (not measured) · undecodable lines "
            f"{c['undecodable_lines']} · copied entries skipped {c['copied_entries_skipped']}"
        )
        for v in c["top_verbs"]:
            yield f"    {v['verb']:<34} {v['calls']:>6} calls  {_mb(v['estimate']):>9} est  {_mb(v['bytes']):>9} upper"
    yield ""
    yield (
        f"left out · {result['excluded_files'] or 'nothing'} · "
        f"subagent conversations whose parent started before the window: {result['conversations_without_main_file']}"
    )
