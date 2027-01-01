"""Classify Claude Code hook payloads into architecture-zone activities.

`POST /hook` (main.py) receives each hook's raw stdin JSON — `tool_name` and
`tool_input` for PreToolUse — and this module reduces it to an *activity*:

    {"zone": "aws", "tool": "Bash", "detail": "bash: aws s3 ls"}

The zone drives the agent characters in the rack UI
(ui/src/engine/terminal/agent-zone-logic.ts): the bot for a session glides to the
zone's platform while the tool runs. Zones:

    computer  — local bash execution (anything not classified below)
    codebase  — file reads/edits/searches and git, via tools or bash
    aws       — aws / cdk CLI calls
    web       — WebFetch / WebSearch
    tests     — pytest / playwright / node --test / npm run test:*

("thinking" — busy with no tool yet — is a frontend routing state, not a
bridge zone: it's exactly the absence of an activity while busy.)

Pure functions only (no I/O) — everything here is pytest-covered
(tests/test_activity.py, tests/test_activity_words.py).

── A COMMAND THAT CARRIES WORDS ──
The detail is the start of a shell line, and every session and page may read it: it is in `/snapshot`, `/activity` and `/events`. A
session hands the rack its own words as arguments or stdin of a few commands (`WORDED_COMMANDS`: what they take is read on the project
map, which has rules on who may see it; `WORDED_VERBS`: a message to one other session, session_tell.py). Of a line that runs one, the detail is the command's name and nothing else: what stands around
it may hold the same words (`echo '…' |`, `CARD='…';`, a file written first).

Whether a line runs one is not for this module to prove, so a doubt hides the line. `worded_names` finds a name however it is written,
in a quote, a heredoc or a script too. Only a short line that parses whole, and in which every command just reads (`READERS`), is shown
as it is: a search for the name, or a commit that mentions it. What this cannot see is a line that names no such command, such as one
that only writes a card's file.
"""

from __future__ import annotations

import re
import shlex
from urllib.parse import urlsplit

ZONES = ("computer", "codebase", "aws", "web", "tests")

MAX_DETAIL_LEN = 80

# Sentinel for "this event says nothing about activity — keep what's stored".
# Distinct from None, which means "clear the stored activity".
KEEP_ACTIVITY = object()

# Non-Bash tools with a fixed zone. Anything absent falls back to "computer"
# (the agent is doing *something* locally we can't name better).
TOOL_ZONES = {
    "Read": "codebase",
    "Edit": "codebase",
    "MultiEdit": "codebase",
    "Write": "codebase",
    "NotebookEdit": "codebase",
    "Grep": "codebase",
    "Glob": "codebase",
    "WebFetch": "web",
    "WebSearch": "web",
}

# Bash classification: the first meaningful word of any command segment.
# Priority: aws > tests > codebase — `git pull && cdk deploy` is an AWS story,
# `pytest | grep FAILED` is a test run.
# "aws-cdk" covers `npx -y aws-cdk@latest deploy`.
AWS_COMMANDS = {"aws", "cdk", "aws-cdk"}
TEST_COMMANDS = {"pytest", "playwright", "vitest", "jest"}
CODEBASE_COMMANDS = {"git", "grep", "rg", "ag", "find", "fd", "ls", "cat", "sed", "awk", "head", "tail", "diff", "wc"}
# npm/yarn/pnpm/bun aren't wrappers (`npm run build` is just local compute),
# but a test-ish subcommand makes the segment a test run.
PACKAGE_RUNNERS = {"npm", "yarn", "pnpm", "bun"}
TEST_MARKER_RE = re.compile(r"\btest")
#: A project's own test selector, run under node.
SELECTOR_RE = re.compile(r"\baffected-tests\.mjs\s.*--run\b")

# Tokens that wrap the real command rather than being it. "run" covers
# `uv run pytest` / `uv run aws` (uv is skipped, then run, then the command).
COMMAND_WRAPPERS = {"sudo", "command", "exec", "time", "nohup", "env", "npx", "uv", "uvx", "xargs", "run"}

ENV_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

# Segment separators: pipes, chains, subshell boundaries, newlines. Splitting
# naively is fine — a separator inside a quoted string just yields a segment
# whose first word isn't a known command, which classifies as "computer".
SEGMENT_SPLIT_RE = re.compile(r"[|;&\n]+")

#: The commands of `tldrack` whose words can come to be read on the project map (module note). One that takes such words joins here.
WORDED_COMMANDS = (
    ("turn", "result"),
    ("lead", "ask"),
    ("lead", "escalate"),
    ("lead", "scope"),
    ("lead", "start"),
    ("lead", "step"),
    ("lead", "abandon"),
    ("lead", "report"),
    ("lead", "lesson"),
    ("lesson", "answer"),
    ("memory", "finding"),
)
#: The same, for a command of one word. A group's own verb of that name is another command (`OTHER_COMMANDS`).
WORDED_VERBS = ("tell",)
OTHER_COMMANDS = (("lead", "tell"),)
#: The bridge's routes that take the same words, for a line that posts them itself. An idea has no command, only its `op` on `/map`.
WORDED_ROUTE_RE = re.compile(
    r"(?:127\.0\.0\.1|localhost|\[::1\]|0\.0\.0\.0|\$[\w{}]{1,60})(?::[^\s/]{1,60})?(/turn/result|/map|/tells)(?![\w./-])"
)
MAP_OP_RE = re.compile(r"\bop\s*:")
#: Commands that run nothing they are given. `echo` is none: what it writes may be the card.
READERS = {"git", "gh", "grep", "rg", "ag", "cat", "sed", "head", "tail", "wc", "ls", "diff", "cd"}
#: The longest line that is parsed to be shown as it is: a hook is waited for.
MAX_PARSED_LEN = 4000

#: A quoted part, to the end of the line when it is left open: an optional last quote never makes the match start over, so a hook's
#: whole body is read once.
QUOTED_RE = re.compile(r"'[^']*'?|\"(?:\\.|[^\"])*\"?", re.DOTALL)
QUOTING = str.maketrans("", "", "'\"\\")
#: A line without its quotes: an end of a command, a redirection, or a word.
WORD_RE = re.compile(r"&?\d*[<>]+&?|[;|&\n]|[^\s,()\[\]`;|&<>]+")
#: The word that runs the CLI: by any path, as a module, or held in a variable.
RACK_WORD_RE = re.compile(r"(?:^|[^\w.-])tldrack(?:\.main)?(?:@[\w.]+)?$|^\$", re.IGNORECASE)
VERB_RE = re.compile(r"[\w-]+")


def first_command_word(segment: str) -> str | None:
    """The command a shell segment actually runs: skips env-var assignments,
    flags, and wrappers (sudo/npx/…); strips any path prefix (`/usr/bin/git` →
    `git`) and any npm version suffix (`aws-cdk@latest` → `aws-cdk`)."""
    for token in segment.split():
        if ENV_ASSIGNMENT_RE.match(token) or token.startswith("-"):
            continue
        word = token.rsplit("/", 1)[-1].split("@", 1)[0]
        if word in COMMAND_WRAPPERS:
            continue
        return word
    return None


def _is_test_segment(word: str | None, segment: str) -> bool:
    if word in TEST_COMMANDS:
        return True
    if word in PACKAGE_RUNNERS and TEST_MARKER_RE.search(segment):
        return True  # npm run test:e2e, yarn test, …
    return word == "node" and ("--test" in segment or SELECTOR_RE.search(segment) is not None)


def classify_bash_zone(command: str) -> str:
    """Zone for a Bash tool call, from the command words of every segment."""
    words: set[str] = set()
    has_tests = False
    for segment in SEGMENT_SPLIT_RE.split(command):
        word = first_command_word(segment)
        has_tests = has_tests or _is_test_segment(word, segment)
        if word is not None:
            words.add(word)
    if words & AWS_COMMANDS:
        return "aws"
    if has_tests:
        return "tests"
    if words & CODEBASE_COMMANDS:
        return "codebase"
    return "computer"


def squash(text: str) -> str:
    return " ".join(text.split())


def clip(text: str) -> str:
    return text if len(text) <= MAX_DETAIL_LEN else text[: MAX_DETAIL_LEN - 1] + "…"


def worded_names(command: str) -> list[str]:
    """The `WORDED_COMMANDS`, `WORDED_VERBS` and routes that `command` names anywhere, quoted or not, each once (module note)."""
    # An end of a command that stands in a quote ends none: it may be in the value of an option.
    line = QUOTED_RE.sub(lambda quoted: SEGMENT_SPLIT_RE.sub(" ", quoted.group()), command.replace("\\\n", ""))
    bare = line.translate(QUOTING)
    names = []
    if "tldrack" in bare.lower():
        # `near`: the CLI was just named, so a verb may follow. `options`: one of its options was met, whose value can be any words.
        near = options = False
        before = ""
        for word in WORD_RE.findall(bare):
            verb = VERB_RE.match(word)
            pair = (before, verb.group() if verb else "")
            before = ""
            if word in ";|&\n":
                near = options = False
            elif RACK_WORD_RE.search(word):
                near, options = True, False
            elif near and pair in WORDED_COMMANDS:
                names.append(" ".join(("tldrack", *pair)))
                near = False
            elif near and pair[1] in WORDED_VERBS and pair not in OTHER_COMMANDS:
                names.append(f"tldrack {pair[1]}")
                near = False
            elif near:
                options = options or word.startswith("-") or "<" in word or ">" in word
                near = options or (not pair[0] and any(pair[1] == group for group, _ in WORDED_COMMANDS))
                before = pair[1]
    names += [f"POST {route}" for route in _worded_routes(bare)]
    return list(dict.fromkeys(names))


def _worded_routes(bare: str) -> list[str]:
    return [route for route in WORDED_ROUTE_RE.findall(bare) if route != "/map" or MAP_OP_RE.search(bare)]


def _only_reads(command: str) -> bool:
    """Whether `command` parses whole and each command in it is one of `READERS`. Any doubt is a no."""
    if len(command) > MAX_PARSED_LEN or any(mark in command for mark in ("$(", "`", "<<")):
        return False
    lexer = shlex.shlex(command.replace("\\\n", ""), posix=True, punctuation_chars=";|&()<>\n")
    lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
    try:
        words = list(lexer)
    except ValueError:  # a quote is left open
        return False
    starts = True
    for word in words:
        if not word.strip(";|&()<>\n"):  # operators: a new command, unless it is a redirection (`2>&1`)
            starts = starts or bool(word.strip("<>&")) or not word.strip("&")
        elif starts and not (ENV_ASSIGNMENT_RE.match(word) and "tldrack" not in word):
            if word.rsplit("/", 1)[-1] not in READERS:
                return False
            starts = False
    return True


def hidden_names(command: str) -> list[str]:
    """The names to show in place of `command`, or none where it may be shown as it is (module note)."""
    names = worded_names(command)
    return names if names and not _only_reads(command) else []


def shown_command(command: str) -> str:
    return "; ".join(hidden_names(command)) or squash(command)


def _detail(tool_name: str, tool_input: dict) -> str:
    """Short human string for tooltips/logs — never load-bearing, best-effort."""
    if tool_name == "Bash":
        command = str(tool_input.get("command") or "")
        return clip(f"bash: {shown_command(command)}".strip().rstrip(":"))
    file_path = tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path")
    if isinstance(file_path, str) and file_path:
        return clip(f"{tool_name.lower()}: {file_path.rsplit('/', 1)[-1]}")
    pattern = tool_input.get("pattern") or tool_input.get("query")
    if isinstance(pattern, str) and pattern:
        return clip(f"{tool_name.lower()}: {squash(pattern)}")
    url = tool_input.get("url")
    if isinstance(url, str) and url:
        try:
            host = urlsplit(url).hostname or url
        except ValueError:
            host = url
        return clip(f"{tool_name.lower()}: {host}")
    return tool_name.lower()


def classify_activity(tool_name: str | None, tool_input: dict) -> dict | None:
    """PreToolUse payload → activity dict, or None when there's no tool to name."""
    if not isinstance(tool_name, str) or not tool_name:
        return None
    if tool_name == "Bash":
        zone = classify_bash_zone(str(tool_input.get("command") or ""))
    else:
        zone = TOOL_ZONES.get(tool_name, "computer")
    return {"zone": zone, "tool": tool_name, "detail": _detail(tool_name, tool_input)}


def activity_update_for_event(event: str, payload: dict) -> dict | None | object:
    """What POST /hook should do to the stored activity for this event:
    a dict (set it), None (clear it), or KEEP_ACTIVITY (leave it unchanged).

    PreToolUse sets (and the activity persists while the tool runs — there is
    no PostToolUse hook, the next event overwrites). UserPromptSubmit clears
    (busy with no tool yet = "thinking at the desk"). Stop/SessionStart/
    SessionEnd clear. Notification keeps — attention outranks zone anyway.
    Codex's `Interrupt` (Esc mid-turn) and Claude's `StopFailure` (an API error
    ended the turn) clear like Stop: the turn is over.
    """
    if event == "PreToolUse":
        tool_input = payload.get("tool_input")
        return classify_activity(payload.get("tool_name"), tool_input if isinstance(tool_input, dict) else {})
    if event in ("UserPromptSubmit", "Stop", "StopFailure", "SessionStart", "SessionEnd", "Interrupt"):
        return None
    return KEEP_ACTIVITY
