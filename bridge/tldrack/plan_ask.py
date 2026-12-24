"""NEW PLAN and IMPORT PLAN: a request the rack writes for the operator and hands to an agent.

Writing or converting a plan is file work, and the bridge reads no file an agent or a page named
(`plans.py` owns why). So the rack's two plan buttons do not do the work. They ask an agent to, through
one of two doors, and in both nothing runs that the operator did not send:

- **A live session.** The bridge composes one line and puts it in that session's input WITHOUT
  pressing Enter (`pane_typist.draft_line`). The operator reads it, changes it if they like, and
  sends it there.
- **A NEW SESSION**, the page's default (`new_session_of`). Writing a plan reads a lot of code, and
  that reading belongs in a context of its own, not on top of whatever another session was doing.
  The line becomes the new session's FIRST PROMPT, so it is sent as the session starts: the press that
  starts it is the operator's send, which is why the page arms it (two presses, like LEAD THIS PLAN).
  The bridge picks everything else, none of it from the request: the account by AUTO among the CLIs
  that take a first prompt (`profiles.PROMPT_KINDS`), the directory from the operator's saved launch
  directories (`launch_directories.py`; the request may name one of those, never another), the
  permission mode the profile's own default, and a generated `vc-N` name (`session_names.py`
  `next_generated_name`), so the rack labels the session from that first prompt. A line too long
  for a first prompt (`main.SPAWN_PROMPT_MAX`; in practice a very long IMPORT path) is refused with the line,
  to send in a live session instead.

DESCRIBE IT on the PLAYBOOKS page (`playbooks/ask.py`) goes through the second door for the same reasons, and has no other:
it shares `worded` below and `main.py` `start_asked_session`. Its templates are its own.

The line is built HERE, from a closed set of templates and one field, never taken whole from the
request. A page on an allowed origin can therefore ask for one of these two requests and nothing
else; what it cannot do is put arbitrary text in an agent's input.

A LONG REQUEST IS A FILE, AND THE LINE NAMES IT. What a plan is for is often a few paragraphs, and every
door here carries ONE line: `send-keys -l` types a newline as Enter (`pane_typist.one_line`), and a first
prompt is one bounded line (`main.spawn_prompt_error`). So NEW PLAN takes up to `ABOUT_MAX` characters,
line breaks and all, and only a request that is one short typeable line (`ABOUT_LINE_MAX`) is written
into the line itself. Anything else is kept whole and word for word in `<state>/plan-asks/<hash>.md`
(`keep_brief`), and the line names that file, with the request's first words (`gist`) so the operator
knows the draft and the rack can label the session. It is `error_fix.py`'s shape: the keyboard gets
fixed text and a path the BRIDGE made, never the page's text. The file is named by its content, so the
same request asked twice is one file, and one older than `BRIEF_KEEP_SECONDS` goes at the next write.

`keep_exact` is the one writer of such a file, and a LEAD's long `lead tell` uses it too (lead/service.py
§ A LONG TELL IS A FILE). It keeps the bytes it is given and nothing else, in a folder only this account
can enter, as a file only this account can read; it replaces the file atomically, reads it back, and
RAISES when any of that fails. A line that names a file the rack could not keep would point the agent at
nothing, or at an older file under the same name, so a failure is a refusal, never a warning.

A PATH IN A PROMPT IS A PATH IN A SHELL. The agent that reads the line will run the command in it, so a
path written into a prompt is held to an allow-list (`path_for_prompt`): letters, digits, spaces and
` . _ / + @ % , = ~ - `, and nothing else. No quote, `$`, backslash, backtick, `;`, `&`, `|`, bracket or
newline can be in it, so inside the single quotes the templates put round it, it is only ever a path.
A refused path costs a sentence; an accepted `$(…)` would cost a shell. The LEAD's launch prompt names a
plan's path the same way and uses this one rule (`lead/service.py` `verb_launch`).

Every request tells the agent to run `tldrack plan guide` first. That is what makes the buttons work
in any repository: a session outside the tldrack checkout has no plan skill, but it has the CLI.

NEW PLAN ASKS BEFORE IT WRITES. The request orders the work: read the code, ask the operator everything
that is theirs in one round, wait, and only then write a step. ASK FIRST: owned by `plan_guide.py` — see
the note there. The request only names it, and says "wait" twice on purpose: once for the answers, once
for the finished plan. The words are counted: a request of one typed line (`ABOUT_LINE_MAX`) must still
start a session (`main.SPAWN_PROMPT_MAX`), and `tests/test_plan_access.py` holds the template to it.
IMPORT asks nothing: it converts decisions someone already made.

A lead does not write files (`lead/` denies it the edit tools), so NEW PLAN is refused for a lead's
session: `refusal_for_lead`. IMPORT is the lead's to run, because `tldrack lead start` on a Markdown
step plan converts it anyway (`lead/cli.py`).
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import time
import unicodedata
from pathlib import Path

from tldrack import paths
from tldrack.plan_doc import PlanError

KINDS = ("new", "import")
#: The most NEW PLAN takes, and the most of it the line itself carries (module note § A LONG REQUEST).
ABOUT_MAX = 20_000
ABOUT_LINE_MAX = 400
#: How much of a long request's first line the line quotes.
GIST_MAX = 120
#: The route's body cap: JSON spends at most six bytes on one character of `about`.
BODY_MAX_BYTES = 6 * ABOUT_MAX + 4096
BRIEFS_DIRNAME = "plan-asks"
BRIEF_KEEP_SECONDS = 30 * 24 * 3600
#: With the template around it twice, a path this long still fits one typed line (`pane_typist.LINE_MAX`); a
#: long tell's pointer names one once (lead/service.py § A LONG TELL IS A FILE).
PATH_MAX = 512
#: Beside letters and digits, the only characters a path written into a prompt may hold (module note).
_PATH_SAFE = frozenset(" ._/+@%,=~-")

_NEW_STEPS = (
    "Read the code the plan would change. Before you write a step, ask me every question that is mine to answer "
    "(ASK FIRST in the guide), all in one round with your pick first, and wait for my answers. Then save the plan "
    'under docs/plans/ in this repository (`tldrack plan new docs/plans/<name>.html --title "…"`), fill in its steps, '
    "and run `tldrack plan check` and `tldrack plan draw`. Show me the plan and wait: do not start any of its steps."
)
NEW = (
    "Write a tldrack plan for this: {about} — First run `tldrack plan guide` and follow it; it has the whole format. "
    + _NEW_STEPS
)
NEW_FROM_BRIEF = (
    "Write a tldrack plan for the request in this file: '{path}' (it begins: {gist}) — Read the whole file first: it is "
    "my request, in my own words. Then run `tldrack plan guide` and follow it; it has the whole format. " + _NEW_STEPS
)
IMPORT = (
    "Convert this plan document into a tldrack plan: {path} — First run `tldrack plan guide`. Then run "
    "`tldrack plan import '{path}' --out <the same folder>/<its name>.plan.html`. If it says the document has no steps "
    "to read, write the plan by hand instead (`tldrack plan new`), keeping every step, what each follows and whether it "
    "is done. Run `tldrack plan check` and `tldrack plan draw`, tell me what you counted, and wait: do not start any step."
)


def _about(value: object, what: str) -> str:
    """What the operator asks for (`what`, in words), as they wrote it: line ends made `\n`, trailing blanks and the blank
    lines at either end dropped, and nothing else touched. A control character other than a line break
    or a tab is refused: nothing an operator types or pastes as prose holds one."""
    if not isinstance(value, str):
        raise PlanError(f"{what} is required")
    text = "\n".join(line.rstrip() for line in value.replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip("\n")
    if not text.strip():
        raise PlanError(f"{what} is required")
    if len(text) > ABOUT_MAX:
        raise PlanError(f"{what} must be at most {ABOUT_MAX} characters, and this is {len(text)}")
    if any(unicodedata.category(char) == "Cc" and char not in "\n\t" for char in text):
        raise PlanError(f"{what} must be plain text: line breaks and tabs, no other control characters")
    return text


def _typed(text: str) -> str | None:
    """`text` as the line itself may carry it, or None when it has to be kept as a file (module note)."""
    flat = " ".join(text.split())
    return flat if "\n" not in text and len(flat) <= ABOUT_LINE_MAX and flat.isprintable() else None


def gist(text: str, limit: int = GIST_MAX) -> str:
    """The start of a long text's first line that has words, as a typed line quotes it: typeable characters only."""
    first = next((line for line in text.splitlines() if line.strip()), "")
    kept = "".join(char for char in " ".join(first.split()) if char.isprintable())
    return kept if len(kept) <= limit else kept[: limit - 1].rstrip() + "…"


def briefs_dir() -> Path:
    return paths.state_file(BRIEFS_DIRNAME)


def keep_exact(directory: Path, data: bytes, what: str) -> Path:
    """Keep `data` byte for byte in `directory`, named by its content, and answer the file's path; a PlanError
    naming `what` when it cannot be kept, or does not read back the same (module note § A LONG REQUEST)."""
    path = directory / f"{hashlib.sha256(data).hexdigest()[:16]}.md"
    temp: str | None = None
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)  # also a folder made before this rule, or by a wider umask
        fd, temp = tempfile.mkstemp(dir=directory, prefix=".keep-", suffix=".tmp")  # 0600
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
        temp = None
        if path.read_bytes() != data:
            raise OSError(f"{path.name} did not read back the same")
    except OSError as err:
        raise PlanError(f"the rack could not keep {what} as a file: {err.strerror or err}") from err
    finally:
        if temp is not None:
            try:
                os.unlink(temp)
            except OSError:
                pass
    return path


def keep_brief(text: str, directory: Path | None = None) -> Path:
    """Keep a long request as a file and answer its path (module note § A LONG REQUEST)."""
    directory = directory or briefs_dir()
    try:
        path = keep_exact(directory, (text + "\n").encode("utf-8"), "that request")
    except PlanError as err:
        raise PlanError(
            f"the rack could not keep that request as a file: make it one line of at most {ABOUT_LINE_MAX} characters"
        ) from err
    cutoff = time.time() - BRIEF_KEEP_SECONDS
    for other in directory.glob("*.md"):
        try:
            if other != path and other.stat().st_mtime < cutoff:
                other.unlink()
        except OSError:
            continue
    return path


def path_for_prompt(value: object, limit: int, what: str, *, absolute: bool = False) -> str:
    """`value` as a path that may be written into a prompt, or a PlanError saying why not (module note).
    Checked as given, with only the ends trimmed: tidying a path's inner whitespace would name another file."""
    if not isinstance(value, str) or not value.strip():
        raise PlanError(f"{what} is required")
    named = value.strip()
    if len(named) > limit:
        raise PlanError(f"{what} must be at most {limit} characters")
    if not all(char.isalnum() or char in _PATH_SAFE for char in named) or named.startswith("-"):
        raise PlanError(f"{what} may hold only letters, digits, spaces and . _ / + @ % , = ~ -")
    if absolute and not named.startswith("/"):
        raise PlanError(f"{what} must be an absolute path")
    return named


def worded(line: str, from_brief: str, about: object, what: str, **more: str) -> str:
    """The operator's `about` in one of two templates: `line` holds it as {about}, and `from_brief` names the file that keeps it
    whole, as {path} with its {gist} (module note § A LONG REQUEST). `what` names it in a refusal; `more` fills both."""
    text = _about(about, what)
    typed = _typed(text)
    if typed is not None:
        return line.format(about=typed.rstrip("."), **more)
    brief = path_for_prompt(str(keep_brief(text)), PATH_MAX, "the folder the rack keeps a long request in", absolute=True)
    return from_brief.format(path=brief, gist=gist(text), **more)


def request_text(kind: object, *, about: object = None, path: object = None) -> str:
    """The line for one button press. Refuses, with a sentence, a kind or a field it will not write (module note).
    A long NEW PLAN request is kept as a file on the way, which the line names (§ A LONG REQUEST)."""
    if kind == "new":
        return worded(NEW, NEW_FROM_BRIEF, about, "what the plan is for")
    if kind == "import":
        return IMPORT.format(path=path_for_prompt(path, PATH_MAX, "the plan document's path"))
    raise PlanError(f"kind must be one of {', '.join(KINDS)}")


def new_session_of(payload: dict) -> dict | None:
    """The request's `new_session` ({cwd?}) when it asks for one, else None; a PlanError when it is malformed or
    also names a session. `cwd` is only checked for shape here: `launch_directories.resolve` decides (module note)."""
    fresh = payload.get("new_session")
    if fresh is None:
        return None
    if payload.get("session") is not None:
        raise PlanError("name a session or ask for a new one, not both")
    if not isinstance(fresh, dict) or set(fresh) - {"cwd"}:
        raise PlanError("new_session takes only cwd")
    cwd = fresh.get("cwd")
    if cwd is not None and not isinstance(cwd, str):
        raise PlanError("new_session.cwd must be a saved launch directory")
    return {"cwd": cwd}


def refusal_for_lead(kind: object, is_lead: bool) -> str | None:
    """Why this request does not go to a lead's session, or None (module note)."""
    if is_lead and kind == "new":
        return "a lead does not write files: ask a regular session to write the plan, then give it to this lead"
    return None
