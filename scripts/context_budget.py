"""The bytes of text the rack puts into an agent's context, held to a baseline that only goes down.

An agent's context is the one thing every session spends on every turn, and the rack's own words in it
(a guide, a skill's description, a hook's answer, a first prompt) grow one sentence at a time, each one
reasonable. Nobody sees the sum. This counts it: UTF-8 bytes per text, each under its own key, so a
change that makes one longer fails until its commit records the rise and says why.

WHAT IS COUNTED. Only text this tree writes, in the form an agent receives it:

- `guide.*`: the agent guides, whole. The root's is read by every session in this tree, a nested one
  by a session that works under its directory.
- `skill.<name>.frontmatter`: what a session carries for a skill it has not opened, its name and
  description. `skill.<name>.body` is the rest of `SKILL.md`, read when the skill is used. A new skill
  is two new keys, and a key the baseline does not name must be 0: adding one takes a `--record`.
- `hook.*`: what the bridge or a plugin answers a hook with, so it lands beside the prompt or the tool
  call. `deny.*`: the reason a refused tool call carries.
- `prompt.*`: a first line the rack types into a session, or hands it at launch.
- `cli.*`: fixed text a command prints for an agent to read.

WHAT IS NOT. Text that is the operator's or another agent's (a tell, a canvas answer, a mission's
brief), a command's answer about live state (`lead status`, `memory get`), and a test or check report:
none is the rack's own wording, and each already has its own cap where it is built. What one script run
prints is counted per run, as `context_bytes`: owned by `bridge/tldrack/rack_script/cli.py` — see the
note there.

HOW A BUILT TEXT IS MEASURED. A hook's answer and a prompt are built by the bridge's and the plugins'
own functions, so those are what is called, never a copy of their words: `RENDERED` names each one. A
template is filled with the fixed values of `FIXTURE`. The lead skill and canvas directory are pinned
before import. The canvas hook derives its registration command from its own file, so we count the
script path relative to the checkout. The functions run in the bridge's own environment
(`uv run --project bridge`), because that is the one place all of them import.

The number is exact: the same tree always gives the same bytes, so the slack is zero (`docs/TESTING.md`
§ Numbers). The baseline's shape and its flags: owned by `scripts/ratchet.py` — see the note there.

The output is Markdown, so CI appends it to the run summary as it is.

    python3 scripts/context_budget.py --check      # every text against the baseline (exit 1 on a rise)
    python3 scripts/context_budget.py --tighten    # bank every drop into the baseline
    python3 scripts/context_budget.py --record     # write today's bytes as they are (a rise too: say why in the commit)
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from projects import ROOT
from ratchet import add_flags, markdown, report, settle

BASELINE = ROOT / "tests" / "context-baseline.json"
SKILLS = Path(".claude") / "skills"
#: The guides an agent is handed whole, by key. `AGENTS.md` beside each is a symlink to it.
GUIDES = {"guide.root": Path("CLAUDE.md"), "guide.bridge": Path("bridge") / "CLAUDE.md"}
#: Fixed text a command prints from a file of the tree.
PRINTED = {"cli.run-api": Path("bridge") / "tldrack" / "rack_script" / "rack.d.ts"}
#: Where the built texts' functions are imported from, besides the bridge's own environment.
PLUGIN_PATHS = (Path("bridge"), Path("plugins") / "agent-canvas")
#: Paths configured through the environment.
PINNED = {"TLDRACK_LEAD_SKILL": "skills/lead/SKILL.md", "AGENT_CANVAS_DIR": "canvas"}
#: The values a template is filled with. Short and fixed: what is held is the template around them.
FIXTURE: dict[str, Any] = {
    "run": {"id": "r0101-0000", "lead_session": "lead-1"},
    "step": {"step_id": "s1", "title": "a step", "kind": "change"},
    "report": {"step_id": "s1", "title": "a step", "kind": "report"},
    "plan": "plan.html",
    "about": "a plan",
    "brief": "brief.md",
    "canvas": "1-1",
    "made": "a new directory, src/",
    "question": "q1",
    "playbook": {
        "playbook": "a playbook",
        "title": "a step",
        "instruction": "a job",
        "skills": ["a-skill"],
        "ask_first": True,
        "caveats": ["a caveat"],
        "usual": ["a part"],
        "run_note": "a note",
        "note": "a note",
        "before": [{"title": "a step", "state": "done", "result": "a line"}],
        "attempt": 2,
        "sub_steps": [{"n": 1, "text": "a part", "state": "todo"}],
        "met": [{"text": "a caveat", "again": False}],
    },
    "fix": {
        "job": "FIX-00000001",
        "problem": {
            "reports": [
                {
                    "at": 0,
                    "description": "a bug",
                    "impact": "a cost",
                    "evidence": [{"text": "a line", "link": "https://example.org/1"}],
                    "next_check": "a check",
                }
            ],
            "left_out": 1,
            "fix": {"ref": "https://example.org/1"},
        },
    },
    #: What a report of `fix` has besides, when a reviewer made it of a pull request.
    "fix_pull": {"url": "https://example.org/1", "revision": "0" * 40},
    "fix_lesson": {
        "job": "FIX-00000001",
        "lesson": {
            "lesson": {
                "cue": "a case",
                "lesson": "a line",
                "scope": {"paths": ["src/**"], "terms": ["a term"]},
                "evidence": ["e1"],
                "confidence": "medium",
                "why": "a reason",
                "again": 1,
            },
            "source": {
                "tried": [{"what": "a try", "verdict": "hurt", "why": "a reason", "evidence": ["e1"]}],
                "cited": [{"id": "e1", "kind": "ci", "at": 0, "text": "a line", "cut": True}],
            },
            "history": [{"kind": "claimed", "rev": 2, "at": 0, "link": "https://example.org/1"}],
            "given": [{"title": "a step", "at": 0, "match": {"paths": [], "terms": ["a term"]}}],
        },
    },
    #: What `fix_lesson` has besides, once the lesson was applied and came back.
    "came_back": {
        "applied": {"link": "https://example.org/1", "at": 0},
        "came_back": {"runs": 1, "at": 0},
        "came_back_problems": {"problems": 1, "at": 0},
        "back": "applied_came_back",
    },
}
#: When an agent receives each family, for the summary: the first part of a key names its family.
WHEN = {
    "guide": "every session in its directory",
    "skill": "frontmatter: every session; body: when the skill is used",
    "hook": "beside a prompt or a tool call",
    "deny": "with a refused tool call",
    "prompt": "once, as a session's first line",
    "cli": "when an agent runs the command",
}


def _of(module: str) -> Any:
    """A module of the bridge or a plugin, imported when its text is built (`render` owns why)."""
    return importlib.import_module(module)


def _fix_again(f: Mapping[str, Any]) -> str:
    about = f["fix_lesson"]["lesson"]
    since = {"reports": f["fix"]["problem"]["reports"], "left_out": 1}
    again = {**about, "lesson": {**about["lesson"], **f["came_back"]}, "since": since}
    return _of("tldrack.fixes.brief").brief_text({**f["fix_lesson"], "lesson": again})


def _fix_pull(f: Mapping[str, Any]) -> str:
    problem = f["fix"]["problem"]
    reports = [{**one, "pull": f["fix_pull"]} for one in problem["reports"]]
    return _of("tldrack.fixes.brief").brief_text({**f["fix"], "problem": {**problem, "reports": reports}})


def _canvas_start(f: Mapping[str, Any]) -> str:
    start = _of("agent_canvas.session_start")
    script = start.REGISTER_SCRIPT
    return start.session_start_text(f["canvas"]).replace(str(script), script.relative_to(ROOT).as_posix())


#: Every built text: its key, and the call that builds it from the fixture, as the tree itself does.
RENDERED: dict[str, Callable[[Mapping[str, Any]], str]] = {
    "hook.result": lambda f: _of("tldrack.project_map.card_prompt").result_hint(),
    "prompt.result-change": lambda f: _of("tldrack.project_map.card_prompt").result_hint(f["step"]["kind"]) + " ",
    "prompt.result-report": lambda f: _of("tldrack.project_map.card_prompt").result_hint(f["report"]["kind"]) + " ",
    "hook.for-you": lambda f: _of("tldrack.for_you").HINT,
    "hook.finding": lambda f: _of("tldrack.memory_cli").FINDING_CUE,
    "hook.tell": lambda f: _of("tldrack.session_tell").TELL_CUE,
    "hook.pr-ask": lambda f: _of("tldrack.pr_ask").ASK,
    "hook.pr-hint": lambda f: _of("tldrack.pr_ask").HINT,
    "hook.lead": lambda f: _of("tldrack.lead.brief").lead_context(f["run"]["id"]),
    "hook.worker": lambda f: _of("tldrack.lead.brief").worker_context(f["run"]["id"], f["step"]["step_id"]),
    "hook.mission-rules": lambda f: _of("tldrack.missions")._RULES,
    "hook.script-runner": lambda f: _of("tldrack.rack_script.access").RUNNER_PROMPT,
    "hook.canvas-start": _canvas_start,
    "hook.canvas-nudge": lambda f: _of("agent_canvas.nudge").reminder(f["made"], f["canvas"]),
    "deny.lead-edit": lambda f: _of("tldrack.lead.brief").EDIT_DENIAL,
    "deny.lead-fork": lambda f: _of("tldrack.lead.brief").FORK_DENIAL,
    "deny.lead-ask": lambda f: _of("tldrack.lead.brief").ask_denial(f["question"]),
    "prompt.lead": lambda f: _of("tldrack.lead.brief").launch_prompt(None),
    "prompt.lead-plan": lambda f: _of("tldrack.lead.brief").launch_prompt(None, f["plan"]),
    "prompt.lead-resume": lambda f: _of("tldrack.lead.brief").launch_prompt(f["run"]["id"]),
    "prompt.worker-change": lambda f: _of("tldrack.lead.brief").worker_prompt(f["run"], f["step"]),
    "prompt.worker-report": lambda f: _of("tldrack.lead.brief").worker_prompt(f["run"], f["report"]),
    "prompt.plan-new": lambda f: _of("tldrack.plan_ask").request_text("new", about=f["about"]),
    "prompt.plan-import": lambda f: _of("tldrack.plan_ask").request_text("import", path=f["plan"]),
    "prompt.playbook-step": lambda f: _of("tldrack.playbooks.engine").FIRST_PROMPT,
    "prompt.fix": lambda f: _of("tldrack.fixes.engine").FIRST_LINE,
    "prompt.error-fix": lambda f: _of("tldrack.error_fix").build_prompt(Path(f["brief"])),
    "prompt.canvas-draw": lambda f: _of("agent_canvas.draw").draw_request(f["canvas"]),
    "cli.brief-lessons": lambda f: _of("tldrack.lead.brief").LESSONS_HEAD,
    "cli.brief-map": lambda f: _of("tldrack.project_map.brief").HEAD,
    "cli.fix-brief": lambda f: _of("tldrack.fixes.brief").brief_text(f["fix"]),
    "cli.fix-brief-pull": _fix_pull,
    "cli.fix-brief-lesson": lambda f: _of("tldrack.fixes.brief").brief_text(f["fix_lesson"]),
    "cli.fix-brief-lesson-again": _fix_again,
    "cli.playbook-brief": lambda f: _of("tldrack.playbooks.brief").brief_text(f["playbook"]),
    "cli.playbook-guide": lambda f: _of("tldrack.playbooks.guide").GUIDE,
    "cli.plan-guide": lambda f: _of("tldrack.plan_guide").GUIDE,
}


def size(text: str) -> int:
    return len(text.encode())


def split_skill(text: str) -> tuple[str, str]:
    """`(frontmatter, body)` of a `SKILL.md`: the block between its first two `---` lines, fences
    included, and everything after. A file with no such block is all body."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return "", text
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return "".join(lines[: index + 1]), "".join(lines[index + 1 :])
    return "", text


def files(root: Path) -> dict[str, int]:
    """The bytes of every counted text that is a file of the tree. A guide or a printed file that is
    missing is an error: a number measured without it would be a drop nobody made."""
    sizes = {}
    for key, path in {**GUIDES, **PRINTED}.items():
        if not (root / path).is_file():
            raise FileNotFoundError(f"{key}: {path.as_posix()} is not in {root}")
        sizes[key] = size((root / path).read_text(encoding="utf-8"))
    for skill in sorted((root / SKILLS).glob("*/SKILL.md")):
        frontmatter, body = split_skill(skill.read_text(encoding="utf-8"))
        sizes[f"skill.{skill.parent.name}.frontmatter"] = size(frontmatter)
        sizes[f"skill.{skill.parent.name}.body"] = size(body)
    return sizes


def render(root: Path) -> dict[str, int]:
    """The bytes of every built text. Run it in the bridge's environment and in a process of its own:
    the pinned paths are read when a module is first imported."""
    os.environ.update(PINNED)
    sys.path[:0] = [str(root / path) for path in PLUGIN_PATHS]
    return {key: size(str(build(FIXTURE))) for key, build in RENDERED.items()}


def rendered(root: Path) -> dict[str, int]:
    """`render` in the bridge's environment, as its JSON. A run that cannot build a text is an error."""
    command = ["uv", "run", "--quiet", "--project", str(root / "bridge"), "python", str(Path(__file__).resolve()), "--render"]
    result = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise ValueError(f"the built texts did not render:\n{result.stderr.strip()}")
    sizes = json.loads(result.stdout)
    if set(sizes) != set(RENDERED):
        raise ValueError(f"the built texts came back as {sorted(sizes)}, not {sorted(RENDERED)}")
    return sizes


def measure(root: Path = ROOT, built: Callable[[Path], Mapping[str, int]] = rendered) -> dict[str, int]:
    """`{key: bytes}` for every counted text, sorted by key."""
    return dict(sorted({**files(root), **built(root)}.items()))


def summary(sizes: Mapping[str, int], baseline: Mapping[str, float], risen: Sequence[str], dropped: Sequence[str]) -> str:
    """The run summary in Markdown: each text against its baseline, a total per family, and what rose."""
    families = ["", "| family | bytes | an agent receives it |", "|---|--:|---|"]
    for family, when in WHEN.items():
        total = sum(count for name, count in sizes.items() if name.split(".")[0] == family)
        families.append(f"| {family} | {total:,} | {when} |")
    said = report(risen, dropped, sizes, baseline, name="context_budget", unit="bytes", keys="texts")
    title = "Context budget: bytes of the rack's own text in an agent's context"
    return markdown(title, "text", "bytes", sizes, baseline, risen, said, families)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when a text is longer than its baseline")
    parser.add_argument("--render", action="store_true", help="print the built texts' bytes as JSON (the bridge's environment)")
    add_flags(parser)
    args = parser.parse_args(argv)
    if args.render:
        print(json.dumps(render(ROOT)))
        return 0
    try:
        sizes = measure()
    except (OSError, ValueError) as error:
        print(f"context_budget: {error}", file=sys.stderr)
        return 2
    baseline, risen, dropped = settle(BASELINE, sizes, args)
    if args.tighten or args.record:
        print(f"context_budget: baseline holds {len(baseline)} texts, {sum(baseline.values()):,.0f} bytes\n")
    print(summary(sizes, baseline, risen, dropped))
    return 1 if args.check and risen else 0


if __name__ == "__main__":
    sys.exit(main())
