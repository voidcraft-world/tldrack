"""One Claude Code transcript → a `Fold` (sessions, turns, messages, events, tool calls). Pure.

── WHERE THE HUMAN DECISIONS ARE ───────────────────────────────────────────────
Measured on Claude Code 2.1.31x transcripts; every field is read defensively, an older or newer
shape degrades to fewer rows, never to an exception:

- A typed prompt is a `user` entry with text content. `turnOrigin` (newer builds) says who wrote
  it: `human`, `task_notification`, `peer`, `sdk`; without it the text's own prefix decides
  (`origin_of`). `isMeta` entries are system-injected and skipped.
- `[Request interrupted by user]` (… `for tool use`) is an interrupt.
- `<command-name>/x</command-name>` is a slash command the operator typed; its
  `<local-command-stdout>` echo is not a prompt.
- Every `tool_result` entry carries Claude's own `permissionDecision`
  `{decision, source, reasonType, grantScope}`. `source: user_*` is a HUMAN pick
  (`user_temporary` once/session, `user_permanent` a new rule, `user_reject`); `config` is the
  machine — a rule, the mode, or the auto-mode classifier. `toolDenialKind` says why a call was
  refused (`user-rejected`, `automode-blocked`, `permission-rule`) and `userFeedback`, or the text
  after "the user said:", is what the operator typed with a rejection.
- `AskUserQuestion`'s result carries `toolUseResult.{questions, answers, annotations}`;
  `ExitPlanMode` is approved unless its result is the rejection text.

── A VALUE OF THE WRONG SHAPE ──────────────────────────────────────────────────
A file can hold any JSON under any key: a crash mid-write, a truncation, a format change. The ingest
re-folds a transcript whole on every change, so a fold that raises on one file fails every pass that
reaches it. Each kind of value is read one way, at every site, and a wrong shape is not counted:

- a token count is `transcript._add_usage`'s rule (an int at or above zero), shared, never copied,
  and a total stops short of SQLite's 64-bit INTEGER (`SQLITE_INTEGER_MAX`);
- a text is a string or it is skipped, and a list is a list or it is empty;
- a cost is a finite number at or above zero (`cost_of`);
- a transcript value bound for an index column is a string or None (`text_or_none`): SQLite
  refuses a list or an object.

No guard is a bare `except`: each names the shape it refuses.

── WHAT IS SKIPPED UNPARSED ────────────────────────────────────────────────────
`api-request` / `api-request-blob` lines are the full request bodies Claude now logs — most of a
transcript's bytes and none of its decisions. `SKIP_HEADS` drops them by their first bytes, before
JSON decoding, which is what makes re-folding a whole 200 MB transcript on every change affordable.
The raw archive still keeps them.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from tldrack.ledger.fold import Fold, clip, dumps
from tldrack.ledger.relay import rack_tag
from tldrack.pane_typist import RACK_TAGS
from tldrack.permission_ledger import FEEDBACK_MARKER, REJECT_MARKER, machine_denied, redact, summarize, tool_pattern
from tldrack.transcript import _add_usage, _zero_usage, json_object

SKIP_HEADS = (b'"type":"api-request', b'"type":"file-history', b'"type":"queue-operation"', b'"type":"attachment"')
HEAD_BYTES = 96

_COMMAND_NAME = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.DOTALL)
_COMMAND_ARGS = re.compile(r"<command-args>\s*(.*?)\s*</command-args>", re.DOTALL)
_LOCAL_OUTPUT = ("<local-command-stdout>", "<local-command-stderr>", "<local-command-caveat>")
INTERRUPT_PREFIX = "[Request interrupted by user"
#: The rack's own typed lines (pane_typist.py `RACK_TAGS`) count as an agent's message too: taken from there, so that a new
#: one is never the operator's prompt to the live row and the rack's to the ledger.
PEER_TAGS = ("<teammate-message", "<peer-message", "<agent-message", *RACK_TAGS)

#: `tldrack lead wait`, the background command a LEAD's harness blocks on, and the tool-use id a task notification
#: names. Why the turn that command wakes is no `task` turn: owned by addressee.py — see "THE LEAD'S OWN WAIT".
LEAD_WAIT = re.compile(r"\blead\s+wait\b")
_NOTIFIED_TOOL_USE = re.compile(r"<tool-use-id>\s*([^<\s]+)\s*</tool-use-id>")
NOTIFICATION_HEAD_CHARS = 600

#: `turnOrigin` → the ledger's origin. Unknown values pass through, so a new kind is visible.
ORIGINS = {"human": "human", "task_notification": "task", "peer": "peer", "sdk": "sdk"}
#: Message role for a turn origin.
ROLE_FOR_ORIGIN = {
    "human": "human",
    "command": "human",
    "task": "machine",
    "system": "machine",
    "sdk": "machine",
    "peer": "peer",
    "parent": "parent",
}

TMUX_TYPING = ("send-keys", "paste-buffer")
#: A shell command that types into a pane, or holds a heredoc a later command can type. Its `tool_calls` row is
#: long enough to hold that text, so `relay.py` can match it to the prompt it became. An EVENT's summary stays
#: short for a heredoc: events are exported, a heredoc can be a whole config file, and `redact` is best effort.
CARRIES_TEXT = (*TMUX_TYPING, "<<")
CARRIED_SUMMARY_MAX = 1_000

QUESTION_TOOL = "AskUserQuestion"
PLAN_TOOL = "ExitPlanMode"
PLAN_MAX = 8_000

#: The largest integer an SQLite INTEGER column holds; binding a larger one raises OverflowError.
SQLITE_INTEGER_MAX = 2**63 - 1
#: A usage key → the session column its total lands in.
TOTAL_COLUMNS = {
    "input_tokens": "input_tokens",
    "output_tokens": "output_tokens",
    "cache_read_input_tokens": "cache_read_tokens",
    "cache_creation_input_tokens": "cache_write_tokens",
}


def iso_epoch(value: object) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):  # not an ISO time, or one the platform clock cannot place
        return None


def text_or_none(value: object) -> str | None:
    return value if isinstance(value, str) else None


def cost_of(value: object) -> float | None:
    """A cost in dollars: a finite number at or above zero. A bool, NaN, an infinity or an int too large
    for a float is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        cost = float(value)
    except OverflowError:
        return None
    return cost if math.isfinite(cost) and cost >= 0 else None


def add_usage_totals(totals: dict[str, int], usage: object) -> None:
    """One message's `usage` into the running totals, by `transcript._add_usage`'s rule; a count that would
    carry a total past `SQLITE_INTEGER_MAX` is not counted."""
    counted = _zero_usage()
    _add_usage(counted, usage)
    for key, value in counted.items():
        if totals[key] + value <= SQLITE_INTEGER_MAX:
            totals[key] += value


def block_text(content: object) -> str:
    """A message's or tool result's text: a plain string, or its text blocks joined."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(p for p in parts if isinstance(p, str))
    return ""


def session_shape(path: str, meta: dict | None) -> dict[str, Any]:
    """What the file's PLACE says: main thread, subagent or workflow agent, and whose child."""
    parts = path.replace("\\", "/").split("/")
    shape: dict[str, Any] = {"source": "claude", "kind": "main", "agent_id": None, "parent_session_id": None, "agent_name": None}
    if "subagents" in parts:
        i = parts.index("subagents")
        shape["parent_session_id"] = parts[i - 1] if i > 0 else None
        stem = parts[-1].rsplit(".jsonl", 1)[0]
        shape["agent_id"] = stem.removeprefix("agent-")
        shape["kind"] = "workflow" if "workflows" in parts[i + 1 : -1] else "subagent"
    if isinstance(meta, dict):
        name = meta.get("name") or meta.get("description")
        shape["agent_name"] = clip(name, 200) if isinstance(name, str) else None
        if meta.get("agentType") == "workflow-subagent":
            shape["kind"] = "workflow"
    return shape


def opens_turn(entry: dict, content: object) -> bool:
    """Does this `user` entry open a turn in the fold below: a prompt or a slash command, not a meta
    line, a compaction summary, a tool result, an interrupt or a command's echo? The same tests, in the
    same order, as the user-entry branch of `fold_claude`; `ledger/rack_calls.py` counts turns with it,
    and `tests/test_trial_arms.py` holds the two to the same count."""
    if entry.get("isMeta") or entry.get("isVisibleInTranscriptOnly") or entry.get("isCompactSummary"):
        return False
    if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return False
    text = block_text(content).strip()
    return bool(text) and not text.startswith(INTERRUPT_PREFIX) and not text.startswith(_LOCAL_OUTPUT)


def is_lead_wait(name: object, tool_input: Any) -> bool:
    """A shell call that runs `lead wait`, by its command and never by its description. Pure."""
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return name == "Bash" and isinstance(command, str) and LEAD_WAIT.search(command) is not None


def woken_by(text: str, calls: set[str]) -> bool:
    """Does this task notification report one of `calls` (tool-use ids)? Pure."""
    named = _NOTIFIED_TOOL_USE.search(text[:NOTIFICATION_HEAD_CHARS])
    return named is not None and named.group(1) in calls


def origin_of(entry: dict, text: str, kind: str) -> str:
    if kind in ("subagent", "workflow"):
        # A subagent's prompts come from the agent that spawned it, never from a keyboard.
        return "parent"
    turn_origin = entry.get("turnOrigin")
    if isinstance(turn_origin, str) and turn_origin:
        return ORIGINS.get(turn_origin, turn_origin)
    stripped = text.lstrip()
    if stripped.startswith("<task-notification>"):
        return "task"
    # SendMessage between sessions arrives as `Another Claude session sent a message: <teammate-message …>`.
    if any(tag in stripped[:300] for tag in PEER_TAGS):
        return "peer"
    if entry.get("promptSource") == "system":
        return "system"
    if str(entry.get("entrypoint") or "").startswith("sdk"):
        return "sdk"
    return "human"


def feedback_of(entry: dict, text: str) -> str | None:
    feedback = entry.get("userFeedback")
    if isinstance(feedback, str) and feedback.strip():
        return clip(feedback.strip())
    at = text.find(FEEDBACK_MARKER)
    if at >= 0:
        rest = text[at + len(FEEDBACK_MARKER) :].strip()
        return clip(rest) if rest else None
    return None


def _question_rows(questions: object) -> list[dict]:
    rows = []
    for q in questions if isinstance(questions, list) else ():
        if not isinstance(q, dict):
            continue
        offered = q.get("options")
        options = [o.get("label") for o in offered if isinstance(o, dict)] if isinstance(offered, list) else []
        rows.append(
            {
                "question": clip(q.get("question"), 2_000),
                "header": q.get("header"),
                "options": [o for o in options if isinstance(o, str)],
                "multi": bool(q.get("multiSelect")),
            }
        )
    return rows


def _answer_line(answers: dict) -> str:
    return "\n".join(f"{clip(q, 300)} → {clip(a, 1_000)}" for q, a in answers.items())


def fold_claude(lines: Iterable[bytes], *, path: str, meta: dict | None = None) -> Fold:
    fold = Fold()
    s = fold.session
    s.update(session_shape(path, meta))
    kind = s["kind"]
    #: tool_use_id → (call row, tool name, tool input)
    pending: dict[str, tuple[dict, str, Any]] = {}
    #: tool-use ids of this transcript's `lead wait` calls
    lead_waits: set[str] = set()
    seen_usage: set[str] = set()
    totals = _zero_usage()
    compactions = 0

    for raw in lines:
        if not raw.strip():
            continue
        head = raw[:HEAD_BYTES]
        if any(marker in head for marker in SKIP_HEADS):
            continue
        entry = json_object(raw)
        if entry is None:
            continue
        etype = entry.get("type")
        ts = iso_epoch(entry.get("timestamp"))
        if ts is not None and s.get("started_at") is None:
            s["started_at"] = ts

        if etype == "ai-title" and isinstance(entry.get("aiTitle"), str):
            s["title"] = clip(entry["aiTitle"], 300)
            continue
        if etype == "summary" and isinstance(entry.get("summary"), str):
            s.setdefault("title", clip(entry["summary"], 300))
            continue
        if etype == "agent-name" and isinstance(entry.get("agentName"), str):
            s["agent_name"] = clip(entry["agentName"], 200)
            continue
        if etype == "pr-link" and isinstance(entry.get("prUrl"), str):
            s["pr_url"] = entry["prUrl"]
            continue
        if etype == "cost-state" and (cost := cost_of(entry.get("totalCostUSD"))) is not None:
            s["cost_usd"] = cost
            continue
        if etype == "system":
            subtype = entry.get("subtype")
            if subtype == "compact_boundary":
                compactions += 1
            elif subtype == "away_summary" and isinstance(entry.get("content"), str):
                fold.add_message(ts, "machine", entry["content"])
            elif subtype == "turn_duration":  # written once the turn is over, after any hook that could send it on
                fold.agent_activity(ts)
                if fold.turn is not None:
                    fold.turn.ended = True
            continue
        if etype not in ("user", "assistant"):
            continue
        if kind == "main" and entry.get("isSidechain"):
            continue  # an old build's inline subagent entry: its own file is the subagent's record
        for key, field in (("sessionId", "session_id"), ("cwd", "cwd"), ("gitBranch", "git_branch")):
            value = entry.get(key)
            if isinstance(value, str) and value and not s.get(field):
                s[field] = value
        if isinstance(entry.get("version"), str):
            s["cli_version"] = entry["version"]
        entrypoint = entry.get("entrypoint")
        if kind == "main" and isinstance(entrypoint, str) and entrypoint.startswith("sdk"):
            s["kind"] = kind = "headless"
        message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
        content = message.get("content")

        if etype == "assistant":
            if fold.turn is not None:
                fold.turn.ended = False
            model = message.get("model")
            if isinstance(model, str) and model and not model.startswith("<"):
                s["model"] = model
            usage = message.get("usage")
            mid = message.get("id")
            if isinstance(usage, dict) and (not isinstance(mid, str) or mid not in seen_usage):
                if isinstance(mid, str):
                    seen_usage.add(mid)
                add_usage_totals(totals, usage)
            for block in content if isinstance(content, list) else ():
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    if isinstance(block.get("text"), str):
                        fold.agent_text(ts, block["text"])
                elif block.get("type") == "tool_use":
                    name = block.get("name") if isinstance(block.get("name"), str) else "?"
                    tool_input = block.get("input")
                    call = {
                        "seq": len(fold.tool_calls),
                        "ts": ts,
                        "turn_idx": fold.turn.idx if fold.turn else None,
                        "tool": name,
                        "pattern": tool_pattern(name, tool_input),
                        "summary": _call_summary(name, tool_input, CARRIES_TEXT),
                        "decision": None,
                        "decision_source": None,
                        "reason_type": None,
                        "denial_kind": None,
                        "is_error": 0,
                    }
                    fold.tool_calls.append(call)
                    if fold.turn is not None:
                        fold.turn.tool_calls += 1
                    if isinstance(block.get("id"), str):
                        pending[block["id"]] = (call, name, tool_input)
                        if is_lead_wait(name, tool_input):
                            lead_waits.add(block["id"])
            if isinstance(content, str):
                fold.agent_text(ts, content)
            fold.agent_activity(ts)
            continue

        # ── user entries ────────────────────────────────────────────────────
        if entry.get("isMeta") or entry.get("isVisibleInTranscriptOnly"):
            continue
        if entry.get("isCompactSummary"):
            fold.add_message(ts, "machine", block_text(content))
            continue
        results = (
            [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"] if isinstance(content, list) else []
        )
        if results:
            for block in results:
                _tool_result(fold, entry, block, ts, pending)
            fold.agent_activity(ts)
            continue
        text = block_text(content).strip()
        if not text:
            continue
        if text.startswith(INTERRUPT_PREFIX):
            fold.human_event("interrupt", ts, text=text, scope="tool" if "for tool use" in text else "turn")
            if fold.turn is not None:
                fold.turn.interrupted = True
            continue
        if text.startswith(_LOCAL_OUTPUT):
            continue
        # A line the rack typed is no command, whatever its text quotes: relay.py files the prompt it is.
        command = None if rack_tag(text) else _COMMAND_NAME.search(text[:500])
        if command and kind == "main":
            args = _COMMAND_ARGS.search(text)
            line = f"{command.group(1)} {args.group(1) if args else ''}".strip()
            event = fold.human_event("command", ts, text=clip(line), tool=command.group(1))
            fold.prompt_turn("command", ts, "human", line, event).turn_id = text_or_none(entry.get("uuid"))
            continue
        origin = origin_of(entry, text, kind)
        if origin == "task" and woken_by(text, lead_waits):
            origin = "relay"
        event = fold.human_event("prompt", ts, text=clip(text)) if origin == "human" else None
        turn = fold.prompt_turn(origin, ts, ROLE_FOR_ORIGIN.get(origin, "machine"), text, event)
        turn.turn_id = text_or_none(entry.get("uuid"))

    s.update({column: totals[key] for key, column in TOTAL_COLUMNS.items()})
    s["compactions"] = compactions
    fold.finish()
    return fold


def _call_summary(name: str, tool_input: Any, kept_long: tuple[str, ...] = TMUX_TYPING) -> str:
    if name == QUESTION_TOOL and isinstance(tool_input, dict):
        rows = _question_rows(tool_input.get("questions"))
        if rows:
            return clip(rows[0]["question"], 160)
    if name == PLAN_TOOL:
        return "plan"
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if name == "Bash" and isinstance(command, str) and any(word in command for word in kept_long):
        return clip(redact(" ".join(command.split())), CARRIED_SUMMARY_MAX)
    return summarize(name, tool_input)


def _tool_result(fold: Fold, entry: dict, block: dict, ts: float | None, pending: dict[str, tuple[dict, str, Any]]) -> None:
    tool_use_id = block.get("tool_use_id")
    call, name, tool_input = pending.pop(tool_use_id, (None, None, None)) if isinstance(tool_use_id, str) else (None, None, None)
    text = block_text(block.get("content"))
    is_error = bool(block.get("is_error"))
    decision = entry.get("permissionDecision") if isinstance(entry.get("permissionDecision"), dict) else {}
    denial = text_or_none(entry.get("toolDenialKind"))
    source = text_or_none(decision.get("source"))
    picked = text_or_none(decision.get("decision"))
    reason_type = text_or_none(decision.get("reasonType"))
    rejected = is_error and REJECT_MARKER in text
    if call is not None:
        call.update(
            decision=picked,
            decision_source=source,
            reason_type=reason_type,
            denial_kind=denial,
            is_error=int(is_error),
        )
    if name is None:
        return
    waited = round(max(0.0, ts - call["ts"]), 3) if ts is not None and call and call["ts"] is not None else None
    feedback = feedback_of(entry, text) if rejected else None
    summary = _call_summary(name, tool_input)
    if machine_denied(entry):
        fold.machine_event(
            "auto_block",
            ts,
            decision="reject",
            tool=name,
            summary=summary,
            data=dumps({"denial": denial, "reason_type": reason_type, "reason_code": decision.get("reasonCode")}),
        )
        return
    if name == QUESTION_TOOL:
        result = entry.get("toolUseResult") if isinstance(entry.get("toolUseResult"), dict) else {}
        asked = tool_input.get("questions") if isinstance(tool_input, dict) else None
        questions = _question_rows(result.get("questions") or asked)
        answers = result.get("answers") if isinstance(result.get("answers"), dict) else {}
        if rejected or not answers:
            fold.human_event(
                "question",
                ts,
                decision="reject",
                tool=name,
                summary=summary,
                text=feedback,
                latency_s=waited,
                data=dumps({"questions": questions}),
            )
        else:
            fold.human_event(
                "question",
                ts,
                decision="answer",
                tool=name,
                summary=summary,
                text=clip(_answer_line(answers)),
                latency_s=waited,
                data=dumps({"questions": questions, "answers": answers, "annotations": result.get("annotations")}),
            )
        return
    if name == PLAN_TOOL:
        plan = (tool_input or {}).get("plan") if isinstance(tool_input, dict) else None
        fold.human_event(
            "plan",
            ts,
            decision="reject" if rejected else "accept",
            tool=name,
            summary=summary,
            text=feedback,
            latency_s=waited,
            data=dumps({"plan": clip(plan, PLAN_MAX)}) if plan else None,
        )
        return
    human_pick = (source or "").startswith("user") or (rejected and denial in (None, "user-rejected"))
    if human_pick:
        fold.human_event(
            "permission",
            ts,
            decision="reject" if rejected else "accept",
            tool=name,
            summary=summary,
            text=feedback,
            latency_s=waited,
            scope=text_or_none(decision.get("grantScope")) or source,
        )
