"""An existing Markdown step plan, read once into a tldrack plan.

Plans written before the format existed are Markdown with a page drawn from it. The page carries no
data; the Markdown does, in a shape regular enough to read mechanically. This converts that shape, so
moving a 40-step plan across is a command and not a rewrite, and no tick or pull-request note is
retyped by hand.

What it reads:

| In the Markdown | Becomes |
|---|---|
| `# Title`, then the first paragraph | `title`, `summary` |
| `## … Phase 24 · Name` (a dash or colon also separates) and its `**Delivers:**` line | a phase |
| `### [ ] 24.2 · Title` or `### [x] …` | a step, `todo` or `done` |
| the step's bullets, `- **Key:** value`, several keys on one bullet joined by ` · ` | the step's fields |
| a table whose first column is headed `Model` | `models` |
| the section titled `Rules for every step` | `rules` |
| every other `##` section | a `sections` entry, kept as Markdown |

The keys: `Model` (or `Lane` when no model is given), `After`, `Size`, `Gate` (any gate becomes
`operator`), `Risk`, `Done` (`2026-11-27 · PR #399`), `Files`, `Change`, `Test`, `Done when`. `After`
takes step ids, a range of them (`27.1–27.6`), `Phase 02` for every step of that phase, and a range
of phases (`Phase 25–29`). Any other key, and any prose under a step, lands in the step's `notes`, so
nothing is dropped. What had to be cut to fit the format is returned as a warning, never done silently.

One way, once per plan: after it the Markdown is stale and the new file is the plan. It does not
check the result: the caller runs `plan_doc.validate`, and writes nothing when that refuses.
"""

from __future__ import annotations

import re

from tldrack import plan_doc
from tldrack.plan_doc import PlanError

_PHASE = re.compile(r"^##\s+(?:[^·\s]+\s+·\s+)?Phase\s+([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:·|—|–|-|:)\s*(.+?)\s*$")
_SECTION = re.compile(r"^##\s+(?:\d+\s+·\s+)?(.+?)\s*$")
_STEP = re.compile(r"^###\s+\[( |x|X)\]\s+(\S+)\s+·\s+(.+?)\s*$")
_BULLET = re.compile(r"^[-*]\s+(.*)$")
_PAIR = re.compile(r"^\*\*([A-Za-z][A-Za-z ]*?):\*\*\s*(.*)$", re.DOTALL)
_PAIR_SPLIT = re.compile(r"\s+·\s+(?=\*\*[A-Za-z][A-Za-z ]*?:\*\*)")
_PHASE_REF = re.compile(r"^Phases?\s+(.+)$", re.IGNORECASE)
_RANGE = re.compile(r"^(\S+?)\s*(?:–|—|\.\.|\s+to\s+)\s*(\S+)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{3,}")
_NOTHING = {"", "-", "—", "–", "none", "nothing", "n/a"}
_SKIP_PREAMBLE = ("last substantive update", "styled html twin")


def slug(text: str, limit: int) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].strip("-")


def _model_id(label: str) -> str:
    made = slug(label, 32) or "model"
    return made if made[0].isalpha() else f"m-{made}"[:32]


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _clip(text: str, limit: int, what: str, warnings: list[str]) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    warnings.append(f"{what}: {len(text)} characters, cut to {limit}")
    return text[: limit - 1].rstrip() + "…"


def _bullets(lines: list[str]) -> tuple[list[str], str]:
    """A step's body as its top-level bullets (each with its continuation lines, dedented) and the prose
    that is not a bullet. An indented line continues the bullet above it, across a blank line too."""
    bullets: list[list[str]] = []
    prose: list[str] = []
    in_bullet = False
    fenced = False
    for line in lines:
        fence = line.startswith("```")
        if fence:
            fenced, in_bullet = not fenced, False
        match = None if fenced or fence else _BULLET.match(line)
        if match:
            bullets.append([match.group(1)])
            in_bullet = True
        elif in_bullet and line.strip() and line[:1] in (" ", "\t"):
            bullets[-1].append(line[2:] if line.startswith("  ") else line.lstrip())
        elif not line.strip():
            if not in_bullet:
                prose.append(line)
        else:
            in_bullet = False
            prose.append(line)
    return ["\n".join(bullet) for bullet in bullets], "\n".join(prose).strip()


def _file_items(value: str) -> list[str]:
    """A `Files` value as its items: cut at commas, semicolons and line ends that are outside backticks and
    brackets, so `a.ts` (`load`, `save`) stays one item. An item that is one quoted path loses its quotes;
    a phrase keeps them, and the page draws it as text with code in it."""
    items: list[str] = []
    current, depth, quoted = "", 0, False
    for char in value:
        if char == "`":
            quoted = not quoted
        elif not quoted and char in "([":
            depth += 1
        elif not quoted and char in ")]":
            depth = max(0, depth - 1)
        if char in ",;\n" and not quoted and depth == 0:
            items.append(current)
            current = ""
        else:
            current += char
    items.append(current)
    cleaned = [item.strip().rstrip(".").strip() for item in items]
    return [item[1:-1] if re.fullmatch(r"`[^`]+`", item) else item for item in cleaned if item]


def _pairs(bullet: str) -> list[tuple[str, str]] | None:
    """`**Key:** value · **Key:** value` as pairs, or None for a bullet that is not one."""
    parts = _PAIR_SPLIT.split(bullet)
    found = [_PAIR.match(part.strip()) for part in parts]
    if not all(found):
        return None
    return [(match.group(1).strip().lower(), match.group(2).strip()) for match in found if match]


def _step(
    step_id: str, title: str, ticked: bool, phase: str, body: list[str], warnings: list[str]
) -> tuple[dict, list[str], str]:
    """One step from its heading and body. Also: its raw `After` tokens, and its model's label."""
    at = f"step {step_id}"
    step: dict = {
        "id": step_id,
        "phase": phase,
        "title": _clip(title, 160, f"{at} title", warnings),
        "state": "done" if ticked else "todo",
    }
    after: list[str] = []
    model, lane = "", ""
    notes: list[str] = []
    bullets, prose = _bullets(body)
    for bullet in bullets:
        pairs = _pairs(bullet)
        if pairs is None:
            notes.append(f"- {bullet}")
            continue
        for key, value in pairs:
            if key == "model":
                model = "" if value.lower() in _NOTHING else value
            elif key == "lane":
                lane = "" if value.lower() in _NOTHING else value
            elif key == "after":
                after = [token.strip() for token in value.split(",") if token.strip().lower() not in _NOTHING]
            elif key == "size":
                if value.upper() in plan_doc.SIZES:
                    step["size"] = value.upper()
                else:
                    notes.append(f"Size: {value}")
            elif key == "gate":
                step["gate"] = "operator"
            elif key == "risk":
                if value.lower() == "high":
                    step["risk"] = "high"
                else:
                    notes.append(f"Risk: {value}")
            elif key == "done":
                when, _, note = value.partition("·")
                step["done"] = {"at": when.strip()[:40], "note": _clip(" ".join(note.split()), 400, f"{at} done note", warnings)}
            elif key == "files":
                step["files"] = [_clip(item, 300, f"{at} file", warnings) for item in _file_items(value)][:40]
            elif key in ("change", "test"):
                step[key] = _clip(value, 6000, f"{at} {key}", warnings)
            elif key == "done when":
                step["done_when"] = _clip(value, 2000, f"{at} done when", warnings)
            else:
                notes.append(f"{key.capitalize()}: {value}")
    if prose:
        notes.append(prose)
    if model and lane and _model_id(model) != _model_id(lane):
        notes.insert(0, f"Lane: {lane}")
    if ticked and "done" not in step:
        step["done"] = {"at": "", "note": "ticked before the import"}
    if not ticked and "done" in step:
        notes.append(f"Done line on an unticked step: {step.pop('done')}")
    if notes:
        step["notes"] = _clip("\n".join(notes), 2000, f"{at} notes", warnings)
    return step, after, model or lane


def _expand(token: str, steps: list[dict], phases: list[dict], own: str) -> list[str]:
    """One `After` token as step ids: an id, a range of ids, a phase, or a range of phases (module note)."""
    order = [step["id"] for step in steps]
    phase_ref = _PHASE_REF.match(token)
    if phase_ref:
        phase_ids = [phase["id"] for phase in phases]
        span = _RANGE.match(phase_ref.group(1).strip())
        if span and span.group(1) in phase_ids and span.group(2) in phase_ids:
            wanted = phase_ids[phase_ids.index(span.group(1)) : phase_ids.index(span.group(2)) + 1]
        else:
            wanted = [phase_ref.group(1).strip()]
        return [step["id"] for step in steps if step["phase"] in wanted and step["id"] != own]
    span = _RANGE.match(token)
    if span and span.group(1) in order and span.group(2) in order:
        return order[order.index(span.group(1)) : order.index(span.group(2)) + 1]
    return [token.split()[0]]


def _chunks(markdown: str, limit: int) -> list[str]:
    """`markdown` whole, or cut at blank lines into parts that each fit."""
    if len(markdown) <= limit:
        return [markdown]
    parts: list[str] = []
    current = ""
    for block in markdown.split("\n\n"):
        if current and len(current) + len(block) + 2 > limit:
            parts.append(current)
            current = ""
        current = f"{current}\n\n{block}" if current else block[:limit]
    return [*parts, current]


def import_markdown(text: str) -> tuple[dict, list[str]]:
    """The plan a Markdown step plan describes, and what was cut to fit (module note)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    warnings: list[str] = []
    title = next((line[2:].strip() for line in lines if line.startswith("# ")), "")
    if not title:
        raise PlanError("no `# Title` line: not a Markdown plan")

    # Cut the file into its `##` sections; what is before the first one is the preamble.
    sections: list[tuple[str, list[str]]] = []
    preamble: list[str] = []
    fenced = False
    for line in lines:
        if line.startswith("```"):
            fenced = not fenced
        if not fenced and line.startswith("## "):
            sections.append((line, []))
        elif sections:
            sections[-1][1].append(line)
        elif not line.startswith("# "):
            preamble.append(line)

    paragraphs = [" ".join(part.split()) for part in "\n".join(preamble).split("\n\n")]
    # The first paragraph that is prose: a status or twin-page line is the old page's bookkeeping, not the plan.
    summary = next((part for part in paragraphs if part and not any(mark in part.lower() for mark in _SKIP_PREAMBLE)), "")

    phases: list[dict] = []
    steps: list[dict] = []
    raw_after: dict[str, list[str]] = {}
    labels: dict[str, str] = {}
    models: list[dict] = []
    rules = ""
    prose_sections: list[tuple[str, str]] = []

    for heading, body in sections:
        phase_match = _PHASE.match(heading)
        if phase_match is None:
            name = _SECTION.match(heading).group(1)  # type: ignore[union-attr]
            markdown = "\n".join(body).strip()
            table = [index for index, line in enumerate(body) if line.strip().startswith("|")]
            is_models = bool(table) and _cells(body[table[0]])[0].lower() == "model" and not models
            if is_models:
                for index in table[2:] if len(table) > 1 and _TABLE_RULE.match(body[table[1]]) else table[1:]:
                    cells = _cells(body[index])
                    if cells and cells[0]:
                        models.append(
                            {
                                "id": _model_id(cells[0]),
                                "label": cells[0][:40],
                                "use": _clip(" ".join(cells[1:2]), 300, f"model {cells[0]}", warnings),
                            }
                        )
            elif name.lower() == "rules for every step":
                rules = _clip(markdown, 12_000, "rules", warnings)
            elif markdown:
                prose_sections.append((name, markdown))
            continue

        phase_id, phase_title = phase_match.group(1), phase_match.group(2)
        phase: dict = {"id": phase_id, "title": _clip(phase_title, 160, f"phase {phase_id} title", warnings)}
        phases.append(phase)
        # The phase's own prose runs to its first step; each step runs to the next `###`.
        blocks: list[tuple[re.Match[str] | None, list[str]]] = [(None, [])]
        fenced = False
        for line in body:
            if line.startswith("```"):
                fenced = not fenced
            step_match = None if fenced else _STEP.match(line)
            if step_match:
                blocks.append((step_match, []))
            else:
                blocks[-1][1].append(line)
        lead = "\n".join(blocks[0][1]).strip()
        delivers = re.match(r"^\*\*Delivers:\*\*\s*(.+?)(?:\n\n|$)", lead, re.DOTALL)
        if delivers:
            phase["delivers"] = _clip(" ".join(delivers.group(1).split()), 1200, f"phase {phase_id} delivers", warnings)
            lead = lead[delivers.end() :].strip()
        if lead:
            prose_sections.append((f"Phase {phase_id} · {phase_title}: notes", lead))
        for step_match, step_body in blocks[1:]:
            assert step_match is not None
            step, after, label = _step(
                step_match.group(2), step_match.group(3), step_match.group(1) != " ", phase_id, step_body, warnings
            )
            steps.append(step)
            raw_after[step["id"]] = after
            labels[step["id"]] = label

    if not steps:
        raise PlanError("no steps found: a step is a `### [ ] 1.1 · Title` heading under a `## … Phase 1 · Name` section")

    # Models: the table's, plus any a step names that the table does not.
    known = {model["id"] for model in models}
    had_table = bool(models)
    for step in steps:
        label = labels[step["id"]] or "unassigned"
        model_id = _model_id(label)
        if model_id not in known:
            known.add(model_id)
            models.append({"id": model_id, "label": label[:40]})
            if not labels[step["id"]]:
                warnings.append(f"step {step['id']} names no model; set to {model_id}")
            elif had_table:
                warnings.append(f"model {label}: named by step {step['id']} but not in a Model table; added")
        step["model"] = model_id

    for step in steps:
        after = [dep for token in raw_after[step["id"]] for dep in _expand(token, steps, phases, step["id"])]
        step["after"] = list(dict.fromkeys(after))
        if len(step["after"]) > 24:
            warnings.append(f"step {step['id']}: follows {len(step['after'])} steps, more than the 24 a step may name")

    plan: dict = {
        "format": plan_doc.FORMAT,
        "title": _clip(title, 160, "title", warnings),
        "models": models,
        "phases": phases,
        "steps": steps,
    }
    if summary:
        plan["summary"] = _clip(summary, 1200, "summary", warnings)
    if rules:
        plan["rules"] = rules
    out: list[dict] = []
    used: set[str] = set()
    for name, markdown in prose_sections:
        parts = _chunks(markdown, 40_000)
        for number, part in enumerate(parts, start=1):
            part_title = name if len(parts) == 1 else f"{name} ({number} of {len(parts)})"
            base = slug(part_title, 36) or "section"
            section_id, extra = base, 2
            while section_id in used:
                section_id, extra = f"{base}-{extra}", extra + 1
            used.add(section_id)
            out.append({"id": section_id, "title": _clip(part_title, 160, "section title", warnings), "markdown": part[:40_000]})
    if len(out) > 24:
        warnings.append(f"{len(out)} sections: the last {len(out) - 23} are joined into one")
        tail = "\n\n".join(f"### {section['title']}\n\n{section['markdown']}" for section in out[23:])
        out = [*out[:23], {"id": "more", "title": "More", "markdown": _clip(tail, 40_000, "joined sections", warnings)}]
    if out:
        plan["sections"] = out
    return plan, warnings
