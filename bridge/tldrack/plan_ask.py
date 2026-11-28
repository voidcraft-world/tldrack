"""NEW PLAN and IMPORT PLAN: a request the rack writes for the operator and puts in an agent's draft.

Writing or converting a plan is file work, and the bridge reads no file an agent or a page named
(`plans.py` owns why). So the rack's two plan buttons do not do the work. They ask an agent to: the
bridge composes one line and puts it in the chosen session's input WITHOUT pressing Enter
(`pane_typist.draft_line`). The operator reads it, changes it if they like, and sends it. Nothing
runs that they did not send.

The line is built HERE, from a closed set of templates and two short fields, never taken whole from
the request. A page on an allowed origin can therefore ask for one of these two requests and nothing
else; what it cannot do is put arbitrary text in an agent's input.

A PATH IN A PROMPT IS A PATH IN A SHELL. The agent that reads the line will run the command in it, so a
path written into a prompt is held to an allow-list (`path_for_prompt`): letters, digits, spaces and
` . _ / + @ % , = ~ - `, and nothing else. No quote, `$`, backslash, backtick, `;`, `&`, `|`, bracket or
newline can be in it, so inside the single quotes the templates put round it, it is only ever a path.
A refused path costs a sentence; an accepted `$(…)` would cost a shell. The LEAD's launch prompt names a
plan's path the same way and uses this one rule (`lead/service.py` `verb_launch`).

Every request tells the agent to run `tldrack plan guide` first. That is what makes the buttons work
in any repository: a session outside the tldrack checkout has no plan skill, but it has the CLI.

A lead does not write files (`lead/` denies it the edit tools), so NEW PLAN is refused for a lead's
session: `refusal_for_lead`. IMPORT is the lead's to run, because `tldrack lead start` on a Markdown
step plan converts it anyway (`lead/cli.py`).
"""

from __future__ import annotations

from tldrack.plan_doc import PlanError

KINDS = ("new", "import")
ABOUT_MAX = 400
#: With the template around it twice, a path this long still fits one typed line (`pane_typist.LINE_MAX`).
PATH_MAX = 512
#: Beside letters and digits, the only characters a path written into a prompt may hold (module note).
_PATH_SAFE = frozenset(" ._/+@%,=~-")

NEW = (
    "Write a tldrack plan for this: {about} — First run `tldrack plan guide` and follow it; it has the whole format. "
    "Read the code the plan would change before you write a step. Save the plan under docs/plans/ in this repository "
    '(`tldrack plan new docs/plans/<name>.html --title "…"`), fill in its steps, then run `tldrack plan check` and '
    "`tldrack plan draw`. Show me the plan and wait: do not start any of its steps."
)
IMPORT = (
    "Convert this plan document into a tldrack plan: {path} — First run `tldrack plan guide`. Then run "
    "`tldrack plan import '{path}' --out <the same folder>/<its name>.plan.html`. If it says the document has no steps "
    "to read, write the plan by hand instead (`tldrack plan new`), keeping every step, what each follows and whether it "
    "is done. Run `tldrack plan check` and `tldrack plan draw`, tell me what you counted, and wait: do not start any step."
)


def _one_line(value: object, limit: int, what: str) -> str:
    if not isinstance(value, str):
        raise PlanError(f"{what} is required")
    flat = " ".join(value.split())
    if not flat or len(flat) > limit or not flat.isprintable():
        raise PlanError(f"{what} must be one line of at most {limit} printable characters")
    return flat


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


def request_text(kind: object, *, about: object = None, path: object = None) -> str:
    """The line for one button press. Refuses, with a sentence, a kind or a field it will not write (module note)."""
    if kind == "new":
        return NEW.format(about=_one_line(about, ABOUT_MAX, "what the plan is for").rstrip("."))
    if kind == "import":
        return IMPORT.format(path=path_for_prompt(path, PATH_MAX, "the plan document's path"))
    raise PlanError(f"kind must be one of {', '.join(KINDS)}")


def refusal_for_lead(kind: object, is_lead: bool) -> str | None:
    """Why this request does not go to a lead's session, or None (module note)."""
    if is_lead and kind == "new":
        return "a lead does not write files: ask a regular session to write the plan, then give it to this lead"
    return None
