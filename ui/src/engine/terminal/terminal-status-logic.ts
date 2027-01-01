/**
 * Pure logic for terminal agent-status: bridge URL/port math, tmux-title state
 * hints, staleness handling, and the per-session state tracker (debounce +
 * seen-bit). No browser dependencies, so it runs under `node --test`
 * (tests/unit/terminal-status-logic.test.ts).
 *
 * State vocabulary matches the tldrack status listener
 * (bridge/tldrack/main.py): busy | background | attention |
 * free | unknown. The tracker adds a client-only display state 'done' — the
 * agent finished while the operator wasn't watching; it persists until mark_seen().
 *
 * THE vocabulary: every other surface's state union is an alias of
 * `TerminalDisplayState`, so the next state is a one-place edit plus the
 * exhaustive switches the compiler then points at.
 */
import { session_lineage_schema, type SessionLineage } from '@tldrack/schemas/session-lineage.ts';
import { next_step_schema, type NextStep, type NextStepMode } from '@tldrack/schemas/next-step.ts';
import {
    playbook_group_schema,
    playbook_session_schema,
    type PlaybookGroup,
    type PlaybookSession,
} from '@tldrack/schemas/playbook-session.ts';
import type { SettingsOpenRequest } from '@tldrack/schemas/settings.ts';
import { session_worker_schema, session_lead_schema, type SessionWorker, type SessionLead } from '@tldrack/schemas/lead.ts';

/** `background`: owned by bridge/tldrack/agent_index.py — see § BACKGROUND WORK there. */
export type TerminalHookState = 'busy' | 'background' | 'attention' | 'free' | 'unknown';
export type TerminalDisplayState = TerminalHookState | 'done';

const HOOK_STATES: readonly TerminalHookState[] = ['busy', 'background', 'attention', 'free', 'unknown'];

/** A state word off the wire → the vocabulary. An unrecognised word (a newer
 *  bridge's state) is `unknown`, explicitly — never cast through, where it would
 *  index every state table to `undefined`. */
export function as_hook_state(raw: unknown): TerminalHookState {
    return HOOK_STATES.find((state) => state === raw) ?? 'unknown';
}

/** The text for a `background` session: `1 background job`, `3 background
 *  jobs`, or `background work` when the bridge has no count (its
 *  `background_jobs` is null — background agents carry no pid to count).
 *  `short` is for tight readouts: `1 bg job`, `3 bg jobs`, `background`. */
export function background_jobs_label(jobs: number | null | undefined, form: 'long' | 'short' = 'long'): string {
    const short = form === 'short';
    if (typeof jobs !== 'number' || !Number.isFinite(jobs) || jobs < 1) return short ? 'background' : 'background work';
    const count = Math.floor(jobs);
    const noun = short ? 'bg job' : 'background job';
    return count === 1 ? `1 ${noun}` : `${count} ${noun}s`;
}

/** What the agent is doing right now, classified by the bridge from the
 *  PreToolUse hook payload (tldrack/activity.py). `zone` is an
 *  architecture-zone key — computer | codebase | aws | web — that says which
 *  part of the machine the agent is working in (the office draws it);
 *  `tool`/`detail` are display-only extras. */
export interface SessionActivity {
    zone: string;
    tool: string | null;
    detail: string | null;
}

/** Cumulative Claude token usage for a session, summed across the transcript's
 *  assistant messages by the bridge (tldrack/transcript.py). */
export interface SessionUsage {
    input_tokens: number;
    output_tokens: number;
    cache_creation_input_tokens: number;
    cache_read_input_tokens: number;
}

/** One row of the bridge's GET /snapshot (superset of GET /status). */
export interface SessionStatus {
    lineage?: SessionLineage;
    session: string;
    /** First-prompt display label; session remains the stable transport key. */
    auto_name?: string;
    /** When tmux created the session (`#{session_created}`, epoch seconds). A rename keeps it, and it tells
     *  this session from an older one that held the same `vc-N` name. Absent on older bridges. */
    created_at?: number;
    state: TerminalHookState;
    age_seconds: number | null;
    message: string | null;
    title: string | null;
    attached: boolean;
    /** The active pane's working directory (`#{pane_current_path}`) — the ONLY
     *  field that maps a session to a project/worktree, which is what lets the
     *  rack group sessions into cohorts. Absent on pre-cwd bridges and on the
     *  legacy /status fallback; null when tmux reported an empty path. */
    cwd?: string | null;
    /** The git repo the session's cwd belongs to, resolved BY THE BRIDGE via
     *  `rev-parse --git-common-dir` so linked worktrees fold onto their parent
     *  repo. This is the cohort key — prefer it over `cwd`, which cannot answer
     *  "same project" from path text alone. Absent on pre-repo bridges; null
     *  when the session is not inside a git repo. */
    repo?: string | null;
    /** The linked worktree the session works in, by its cwd or by what its tools did (owned by
     *  `bridge/tldrack/work_trees.py`). Absent on main and on older bridges; validated by `parse_work_tree`. */
    work_tree?: WorkTree;
    /** The pull requests its conversation linked, newest first, sent only at two or more (owned by
     *  `bridge/tldrack/transcript.py` `fold_pr_links`). Validated by `parse_pr_links`. */
    pr_links?: PrLink[];
    /** False when the tmux session no longer exists (the bridge keeps the last reported
     *  state of its most recent ended sessions as "store-only" rows: owned by
     *  `bridge/tldrack/main.py` `ENDED_ROWS_MAX` — see the note there). Absent on
     *  pre-2026-07-12 bridges and on the legacy /status fallback path. */
    live?: boolean;
    /** Absent on pre-activity bridges (< 2026-07-12) and the /status fallback;
     *  null when nothing has been classified for the session yet. */
    activity?: SessionActivity | null;
    /** Running Claude model id (e.g. `claude-opus-4-8`), read from the session's
     *  transcript on each hook. Absent on pre-model bridges / the /status
     *  fallback; null when no Claude session has reported in this tmux session. */
    model?: string | null;
    /** Cumulative token usage for the current Claude session. Same availability
     *  caveats as `model`. */
    usage?: SessionUsage | null;
    /** Percent of the context window still free (0–100), off Claude Code's
     *  status line. Absent when unknown (pre-first-reply, post-/compact, a
     *  non-Claude row, an older bridge). Validate before use (`parse_context_left`). */
    context_left?: number | null;
    /** The session's explicitly picked icon id (POST /session-icon). Absent on pre-icon bridges; null when nothing was picked —
     *  either way, render the shared FNV-1a default for the session name. */
    icon?: string | null;
    /** The launch profile this session runs (`claude-a`, `codex-a`, …): the
     *  tmux `@vc_profile` stamp `POST /spawn` sets, overridden by the profile
     *  whose config root holds the session's transcript. Absent on pre-profile
     *  bridges; null for a session nothing can attribute (a hand-made tmux
     *  shell). Validated by `parse_profile_id` before anything renders it. */
    profile?: string | null;
    /** A long goal's progress, folded by the bridge from the agent's own task
     *  list (TodoWrite / TaskCreate / TaskUpdate — `tldrack/activity.py`).
     *  Absent on older bridges; null while the agent keeps no list. Crossed HTTP,
     *  so validate it before drawing it. */
    tasks?: ProgressWire | null;
    /** A plan's progress on this row: a LEAD's closed steps out of its run's eligible ones, or the session's
     *  own synced checklist (the bridge picks which and adds `title`, the plan's name). Wins over `tasks`
     *  when both are valid: `parse_row_progress` owns the choice. Absent on older bridges and plain rows;
     *  null-or-malformed draws from `tasks` instead. */
    plan?: ProgressWire | null;
    /** The session RUNS a plan: it holds the step in `current`. How far the plan is, in `plan`'s shape. Absent when it holds
     *  none and on older bridges. Owned by `bridge/tldrack/plans.py` `running` — see the note there. */
    plan_run?: ProgressWire | null;
    /** How many background jobs a `background` row is running; null when the
     *  bridge cannot count them. Absent on other rows and older bridges.
     *  Validated by `parse_session_rows`; render with `background_jobs_label`. */
    background_jobs?: number | null;
    /** Laya's turn-end verdict: did the agent's closing message leave planned
     *  work open? The bridge thresholds it (`tldrack/open_work.py` owns
     *  why); null = no verdict (no Laya, a fresh turn, or dismissed). Absent on
     *  older bridges. Validated by `parse_session_row`. */
    open_work?: boolean | null;
    /** The probability behind `open_work` (0–1), for the mark's title. */
    open_work_p?: number | null;
    /** The same verdict's other end: p under the done cut, so ✅ replaces 💬
     *  (`work_done_shown`; the cuts are owned by `open_work.py`). Absent on older
     *  bridges, false on a verdict from before the done band. */
    work_done?: boolean | null;
    /** The ✅'s turn was opened by a question, and the operator has not opened its pane since: an
     *  answer to read. Owned by `bridge/tldrack/open_work.py` — see § An answer to read there.
     *  Absent on older bridges. */
    answer_to_read?: boolean | null;
    /** The same answer once its pane was opened: the 📖 stays beside the check (☑️📖). Owned by
     *  `bridge/tldrack/open_work.py` — see § An answer to read there. Absent on older bridges. */
    answer_read?: boolean | null;
    /** The operator starred this session to come back to it (`POST /session-star`). On EVERY row of a
     *  bridge that keeps stars and absent on an older one, which is how the rack knows whether to
     *  draw the control. Owned by `bridge/tldrack/stars.py` — see the note there. */
    starred?: boolean;
    /** The operator set this session aside (`POST /session-pause`). On EVERY row of a bridge that keeps
     *  pauses and absent on an older one, which is how the rack knows whether to draw the control.
     *  Owned by `bridge/tldrack/pauses.py` — see the note there. */
    paused?: boolean;
    /** When that pause ends by itself, epoch seconds. Absent on a pause that holds until resumed. */
    paused_until?: number;
    /** What this row asks was on screen when the operator paused it or its head, and nothing new has
     *  been asked since. Absent otherwise and on older bridges. Owned by `bridge/tldrack/pauses.py`. */
    pause_seen?: boolean;
    /** How many of this session's live descendants (lineage) are still working, in the
     *  background or at a prompt: its ⚠️ draws as ⏳. Owner: `tldrack/attention.py`
     *  § 1. Absent at 0 and on older bridges. */
    children_running?: number;
    /** The ⚠️'s loop is parked — "seen, not now" (attention.py § 3): draw no ⚠️. */
    open_work_seen?: boolean;
    /** The ⚠️ retells an open loop the operator has not answered (attention.py § 2). */
    open_work_repeat?: boolean;
    /** A ✓ STILL OPEN press left this ⚠️'s turn graded (`POST /open-work/confirm`; the label is the
     *  press's, or one the text already had): the menu offers no second ✓. Absent otherwise and on
     *  older bridges. */
    open_work_graded?: boolean;
    /** The blind study drew this ⚠️'s turn (`bridge/tldrack/open_work.py` `study_held`): the menu offers no grade, which
     *  the plugin would refuse. Absent otherwise and on older bridges. */
    open_work_held?: boolean;
    /** The row's ⚠️ / ✅ / 📖 is the operator's own label from LAYA REVIEW, not Laya's band: owned by
     *  `bridge/tldrack/open_work.py` — see § The operator's label there. Absent otherwise and on older bridges. */
    open_work_labelled?: boolean;
    /** A busy row circling (the same command failed again) or silent (no progress).
     *  Owner: `tldrack/stuck.py`. Validated by `parse_stuck`. */
    stuck?: StuckReading | null;
    /** The turn did not finish — an API error CUT IT OFF (the session or weekly
     *  limit, mostly). Live turn-over rows only; absent otherwise and on older
     *  bridges. Owner: `tldrack/transcript.py` `fold_stop_failure`.
     *  Validated by `parse_stop_failure`. */
    stop_failure?: StopFailure | null;
    /** A new conversation nobody has prompted yet — `free`, but not a reply you
     *  read. Live `free` rows only; absent otherwise and on older bridges.
     *  Owner: `tldrack/main.py` § Fresh sessions. */
    fresh?: boolean;
    /** The turn that just ended carries its agent's own word that it has nothing
     *  for the operator, so it is not a reply to read (`advance_tracker`). Live
     *  turn-over rows only; absent otherwise and on older bridges. It never hides
     *  a ⚠️ or an answer to read. Owner: `tldrack/quiet_turns.py`. */
    quiet?: boolean;
    /** An explicit tmux job without agent evidence. Owned by `bridge/tldrack/snapshot.py`. */
    inferred_job?: true;
    /** The session is live but its pane has ENDED — a plugin job held on screen
     *  for its log. Live rows only; absent while the pane runs and on older
     *  bridges. Owner: `tldrack/snapshot.py` `TMUX_DEAD_FIELD`. */
    exited?: true;
    /** The ended pane's exit status (a signal reads 128 + n); null when tmux gave none. */
    exit_code?: number | null;
    /** The suggested next step, in the bridge's `live` mode only (`tldrack/next_step.py`).
     *  Validated by `parse_session_row` against `schemas/src/next-step.ts`; dropped when malformed. */
    next_step?: NextStep;
    /** A LEAD session: the run it leads and its open decisions (`tldrack/lead/`). Validated by
     *  `parse_session_row` against `schemas/src/lead.ts`; dropped when malformed, absent on other rows. */
    lead?: SessionLead;
    /** A worker session: the run and step it works (`tldrack/lead/`). Same validation as `lead`. */
    worker?: SessionWorker;
    /** The step of a playbook run that this session holds, with the two titles. Validated by `parse_session_row` against
     *  `schemas/src/playbook-session.ts`; dropped when malformed, absent on other rows and with the switch off. */
    playbook?: PlaybookSession;
    /** The playbook it works for, as a step or as a chat about it. */
    playbook_group?: PlaybookGroup;
    /** The run is open and still waits for that step (`bridge/tldrack/playbooks/engine.py` `on_rows`). Never beside `step_done`. */
    step_open?: true;
    /** That step is `done`, and no later turn worked in a linked worktree (`bridge/tldrack/work_trees.py`
     *  `worked_since`): the row no longer waits for the tree of its run. */
    step_done?: true;
}

/** Why a turn was cut off, off Claude Code's own synthetic error entry. */
export interface StopFailure {
    /** Claude Code's word: `rate_limit`, `overloaded`, `authentication_failed`, … */
    error: string;
    /** The limit window for a rate limit (`five_hour`, `seven_day`); null otherwise. */
    limit: string | null;
    /** Epoch seconds the limit lifts — exact, where the notice text rounds. */
    resets_at: number | null;
    /** Claude Code's one-line notice, verbatim ("You've hit your session limit · …"). */
    message: string | null;
}

/** The bridge's words are lowercase tokens; anything else is not one of them. */
const STOP_FAILURE_TOKEN = /^[a-z0-9_]{1,40}$/;

/** Why a busy row looks stuck (`tldrack/stuck.py`): the same command failed
 *  `count` times this turn, or no hook for `seconds`. */
export interface StuckReading {
    kind: 'repeat_failure' | 'no_progress';
    count: number | null;
    seconds: number | null;
}

/** A `stuck` field off the wire, or null when it is not one. Pure. */
export function parse_stuck(value: unknown): StuckReading | null {
    if (typeof value !== 'object' || value === null) return null;
    const raw = value as Record<string, unknown>;
    if (raw.kind !== 'repeat_failure' && raw.kind !== 'no_progress') return null;
    const whole = (n: unknown) => (typeof n === 'number' && Number.isInteger(n) && n >= 0 ? n : null);
    return { kind: raw.kind, count: whole(raw.count), seconds: whole(raw.seconds) };
}

/** The `{done, total, current}` shape both progress sources share: `tasks` is
 *  `bridge/tldrack/tasks.py::task_progress`; `plan` adds an optional `title`. */
export interface ProgressWire {
    done: number;
    total: number;
    current: string | null;
    title?: string | null;
}

/** A row's progress chip, ready to draw: the count (`2/5`) and what it counts. */
export interface RowProgress {
    source: 'plan' | 'tasks';
    done: number;
    total: number;
    /** The open item, first in progress else first pending; null when nothing is open. */
    current: string | null;
    /** The plan's name, on a `plan` source that sent one. */
    title: string | null;
}

/** The largest list a chip counts: past it a figure is noise, not a list an agent keeps. */
const PROGRESS_TOTAL_MAX = 10_000;
/** The longest `current` / `title` read. The bridge clips `current` to 80 (`activity.py::clip`). */
const PROGRESS_TEXT_MAX = 200;

/** A `current` / `title` value: a printable string, or null for none; undefined when malformed. */
function progress_text(value: unknown): string | null | undefined {
    if (value === null || value === undefined || value === '') return null;
    if (typeof value !== 'string' || value.length > PROGRESS_TEXT_MAX || /[\x00-\x1f\x7f]/.test(value)) return undefined;
    return value.trim() || null;
}

/** One progress source off the wire, or null when it is not one. A count needs a whole `total` of at least
 *  one (an empty list draws no chip) and a whole `done` no larger; a `current` or `title` of the wrong shape
 *  sinks the whole source rather than drawing a count beside a missing reason. Pure. */
export function parse_progress(value: unknown, source: RowProgress['source']): RowProgress | null {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
    const raw = value as Record<string, unknown>;
    const { done, total } = raw;
    if (typeof total !== 'number' || !Number.isInteger(total) || total < 1 || total > PROGRESS_TOTAL_MAX) return null;
    if (typeof done !== 'number' || !Number.isInteger(done) || done < 0 || done > total) return null;
    const current = progress_text(raw.current);
    const title = source === 'plan' ? progress_text(raw.title) : null;
    if (current === undefined || title === undefined) return null;
    return { source, done, total, current, title };
}

/** The progress a row's chip draws: a valid `plan`, else valid `tasks`, else none. The plan wins because it
 *  is the operator's unit of work (a LEAD's steps, a synced checklist); the agent's own task list is the
 *  finer grain under it. Pure. */
export function parse_row_progress(row: { plan?: unknown; tasks?: unknown }): RowProgress | null {
    return parse_progress(row.plan, 'plan') ?? parse_progress(row.tasks, 'tasks');
}

/** A parsed source back in its wire shape, for the row that carries it; null stays null. */
function progress_wire(progress: RowProgress | null): ProgressWire | null {
    if (!progress) return null;
    const { done, total, current, title } = progress;
    return progress.source === 'plan' ? { done, total, current, title } : { done, total, current };
}

/** The chip's text: `2/5`. */
export function progress_label(progress: RowProgress): string {
    return `${progress.done}/${progress.total}`;
}

/** The chip's sentence, for `title` and `aria-label`: what is open first, then the count it belongs to. */
export function progress_title(progress: RowProgress): string {
    const unit = progress.source === 'plan' ? 'steps' : 'tasks';
    const of = progress.title ? ` of ${progress.title}` : '';
    const count = `${progress.done} of ${progress.total} ${unit}${of} done`;
    return progress.current ? `Now: ${progress.current} · ${count}` : count;
}

/** A `stop_failure` field off the wire, or null when it is not one. Pure. */
export function parse_stop_failure(value: unknown): StopFailure | null {
    if (typeof value !== 'object' || value === null) return null;
    const raw = value as Record<string, unknown>;
    if (typeof raw.error !== 'string' || !STOP_FAILURE_TOKEN.test(raw.error)) return null;
    const resets = raw.resets_at;
    return {
        error: raw.error,
        limit: typeof raw.limit === 'string' && STOP_FAILURE_TOKEN.test(raw.limit) ? raw.limit : null,
        resets_at: typeof resets === 'number' && Number.isFinite(resets) && resets > 0 ? resets : null,
        message: typeof raw.message === 'string' && raw.message ? raw.message.slice(0, 300) : null,
    };
}

/**
 * Where a session WORKS, as the bridge resolved it off git's own files: the linked worktree its cwd stands in
 * (`by: 'cwd'`), or the one its tools act in while it stands elsewhere (`added`, `edited`, `cd`). Owned by
 * `bridge/tldrack/work_trees.py` — see the note there. Absolute paths; `branch` null for a detached head.
 */
export interface WorkTree {
    path: string;
    branch: string | null;
    main: string;
    by: 'cwd' | 'added' | 'edited' | 'cd';
}

const WORK_TREE_BY = new Set(['cwd', 'added', 'edited', 'cd']);
const ABSOLUTE_PATH = /^\/[^\x00-\x1f\x7f]{0,4095}$/;

/** A row's `work_tree`, or null when any field is the wrong shape: an absolute `path` and `main`, a branch
 *  name or null, and a known `by`. A malformed one draws no island rather than a wrong one. */
export function parse_work_tree(value: unknown): WorkTree | null {
    if (typeof value !== 'object' || value === null) return null;
    const raw = value as Record<string, unknown>;
    const { path, main, branch, by } = raw;
    if (typeof path !== 'string' || !ABSOLUTE_PATH.test(path)) return null;
    if (typeof main !== 'string' || !ABSOLUTE_PATH.test(main)) return null;
    if (branch !== null && (typeof branch !== 'string' || branch.length === 0 || branch.length > 255 || /[\x00-\x1f\x7f]/.test(branch)))
        return null;
    if (typeof by !== 'string' || !WORK_TREE_BY.has(by)) return null;
    return { path, main, branch, by: by as WorkTree['by'] };
}

/** One pull request a session's conversation linked. `repo` is `owner/name`. */
export interface PrLink {
    url: string;
    number: number;
    repo: string;
}

const MAX_PR_LINKS = 20;

/** A row's `pr_links`, each bad one dropped. Https only: the rack opens the address. */
export function parse_pr_links(value: unknown): PrLink[] {
    if (!Array.isArray(value)) return [];
    const links: PrLink[] = [];
    for (const raw of value.slice(0, MAX_PR_LINKS)) {
        if (typeof raw !== 'object' || raw === null) continue;
        const { url, number, repo } = raw as Record<string, unknown>;
        if (typeof url !== 'string' || url.length > 2048 || !URL.canParse(url) || new URL(url).protocol !== 'https:') continue;
        if (typeof number !== 'number' || !Number.isSafeInteger(number) || number <= 0) continue;
        if (typeof repo !== 'string' || repo === '' || repo.length > 2048) continue;
        links.push({ url, number, repo });
    }
    return links;
}

/** What a link in the list says: `#12`, with the repository in front only when the list spans several. */
export function pr_link_label(link: PrLink, links: readonly PrLink[]): string {
    const several = links.some((other) => other.repo !== link.repo);
    return several ? `${link.repo.split('/').at(-1)}#${link.number}` : `#${link.number}`;
}

/**
 * One `/snapshot` row (poll, SSE frame, or a legacy `/status` body), checked at
 * the boundary. Null for anything that is not an object with a session name.
 * `state` goes through `as_hook_state`, so nothing downstream ever sees a word
 * outside the vocabulary; `background_jobs` is a whole count or null. The rest
 * of the row passes through — its consumers validate the fields they draw.
 */
export function parse_session_row(value: unknown): SessionStatus | null {
    if (typeof value !== 'object' || value === null) return null;
    const raw = value as Record<string, unknown>;
    if (typeof raw.session !== 'string') return null;
    const row: SessionStatus = { ...(raw as unknown as SessionStatus), state: as_hook_state(raw.state) };
    if (raw.lineage !== undefined) {
        const parsed = session_lineage_schema.safeParse(raw.lineage);
        if (parsed.success) row.lineage = parsed.data;
        else delete row.lineage;
    }
    if (raw.auto_name !== undefined) {
        const title = raw.auto_name;
        if (typeof title === 'string' && title.length > 0 && title.length <= 56 && !/[\x00-\x1f\x7f]/.test(title)) {
            row.auto_name = title;
        } else delete row.auto_name;
    }
    if (raw.created_at !== undefined) {
        const at = raw.created_at;
        if (typeof at === 'number' && Number.isInteger(at) && at > 0) row.created_at = at;
        else delete row.created_at;
    }
    if (raw.work_tree !== undefined) {
        const tree = parse_work_tree(raw.work_tree);
        if (tree) row.work_tree = tree;
        else delete row.work_tree;
    }
    if (raw.pr_links !== undefined) {
        const links = parse_pr_links(raw.pr_links);
        if (links.length > 1) row.pr_links = links;
        else delete row.pr_links;
    }
    if (raw.background_jobs !== undefined) {
        const jobs = raw.background_jobs;
        row.background_jobs = typeof jobs === 'number' && Number.isInteger(jobs) && jobs >= 0 ? jobs : null;
    }
    if (raw.open_work !== undefined) row.open_work = typeof raw.open_work === 'boolean' ? raw.open_work : null;
    if (raw.work_done !== undefined) row.work_done = typeof raw.work_done === 'boolean' ? raw.work_done : null;
    if (raw.answer_to_read !== undefined) row.answer_to_read = typeof raw.answer_to_read === 'boolean' ? raw.answer_to_read : null;
    if (raw.answer_read !== undefined) row.answer_read = typeof raw.answer_read === 'boolean' ? raw.answer_read : null;
    if (raw.starred !== undefined && typeof raw.starred !== 'boolean') delete row.starred;
    if (raw.paused !== undefined && typeof raw.paused !== 'boolean') delete row.paused;
    if (
        raw.paused_until !== undefined &&
        !(typeof raw.paused_until === 'number' && Number.isFinite(raw.paused_until) && raw.paused_until > 0)
    )
        delete row.paused_until;
    if (raw.pause_seen !== undefined && raw.pause_seen !== true) delete row.pause_seen;
    if (raw.open_work_p !== undefined) {
        const p = raw.open_work_p;
        row.open_work_p = typeof p === 'number' && Number.isFinite(p) && p >= 0 && p <= 1 ? p : null;
    }
    if (raw.stop_failure !== undefined) row.stop_failure = parse_stop_failure(raw.stop_failure);
    if (raw.fresh !== undefined) row.fresh = raw.fresh === true;
    if (raw.quiet !== undefined) row.quiet = raw.quiet === true;
    if (raw.next_step !== undefined) {
        const parsed = next_step_schema.safeParse(raw.next_step);
        if (parsed.success) row.next_step = parsed.data;
        else delete row.next_step;
    }
    if (raw.lead !== undefined) {
        const parsed = session_lead_schema.safeParse(raw.lead);
        if (parsed.success) row.lead = parsed.data;
        else delete row.lead;
    }
    // Legacy (step 6.8): a bridge one release behind names this block `crew`; one writing both, `worker` wins.
    const worker = raw.worker !== undefined ? raw.worker : raw.crew;
    delete (row as unknown as Record<string, unknown>).crew;
    if (worker !== undefined) {
        const parsed = session_worker_schema.safeParse(worker);
        if (parsed.success) row.worker = parsed.data;
        else delete row.worker;
    }
    if (raw.playbook !== undefined) {
        const parsed = playbook_session_schema.safeParse(raw.playbook);
        if (parsed.success) row.playbook = parsed.data;
        else delete row.playbook;
    }
    if (raw.playbook_group !== undefined) {
        const parsed = playbook_group_schema.safeParse(raw.playbook_group);
        if (parsed.success) row.playbook_group = parsed.data;
        else delete row.playbook_group;
    }
    if (raw.step_open !== undefined && raw.step_open !== true) delete row.step_open;
    if (raw.step_done !== undefined && raw.step_done !== true) delete row.step_done;
    if (raw.children_running !== undefined) {
        const n = raw.children_running;
        if (typeof n === 'number' && Number.isInteger(n) && n > 0) row.children_running = n;
        else delete row.children_running;
    }
    if (raw.open_work_seen !== undefined) row.open_work_seen = raw.open_work_seen === true;
    if (raw.open_work_repeat !== undefined) row.open_work_repeat = raw.open_work_repeat === true;
    if (raw.open_work_graded !== undefined) row.open_work_graded = raw.open_work_graded === true;
    if (raw.open_work_held !== undefined) row.open_work_held = raw.open_work_held === true;
    if (raw.open_work_labelled !== undefined) row.open_work_labelled = raw.open_work_labelled === true;
    if (raw.stuck !== undefined) row.stuck = parse_stuck(raw.stuck);
    // Progress crossed HTTP: a malformed source reads as none, so `parse_row_progress` falls through it.
    if (raw.tasks !== undefined) row.tasks = progress_wire(parse_progress(raw.tasks, 'tasks'));
    if (raw.plan !== undefined) row.plan = progress_wire(parse_progress(raw.plan, 'plan'));
    if (raw.plan_run !== undefined) row.plan_run = progress_wire(parse_progress(raw.plan_run, 'plan'));
    if (raw.inferred_job !== true) delete row.inferred_job;
    delete row.exited;
    delete row.exit_code;
    if (raw.exited === true) {
        row.exited = true;
        const code = raw.exit_code;
        row.exit_code = typeof code === 'number' && Number.isInteger(code) && code >= 0 && code <= 255 ? code : null;
    }
    return row;
}

/** The snapshot's `sessions` list: malformed rows dropped (`parse_session_row`),
 *  a non-list read as empty. The bridge keys rows by session name and the page
 *  does too, so a repeated name keeps its first row, as `parse_profiles` keeps
 *  a repeated id's first entry. */
export function parse_session_rows(value: unknown): SessionStatus[] {
    if (!Array.isArray(value)) return [];
    const rows: SessionStatus[] = [];
    const seen = new Set<string>();
    for (const entry of value) {
        const row = parse_session_row(entry);
        if (!row || seen.has(row.session)) continue;
        seen.add(row.session);
        rows.push(row);
    }
    return rows;
}

/** Does the row's tmux session currently exist? Absent `live` (older bridge /
 *  legacy path) counts as alive — never hide sessions on missing data. */
export function is_live(status: SessionStatus): boolean {
    return status.live !== false;
}

// ── account usage limits (the /usage screen data) ───────────────────────────

/** One rate-limit window from the bridge's `usage_limits` (5-hour or weekly). */
export interface UsageWindow {
    /** 0–100. */
    used_percentage: number;
    /** Epoch seconds when the window resets; null when the bridge had none. */
    resets_at: number | null;
}

/** Additive top-level `usage_limits` key of GET /snapshot — the account's
 *  Claude usage windows, forwarded from Claude Code's statusline (see
 *  tldrack statusline.py). Absent until the first statusline report. */
export interface UsageLimits {
    five_hour?: UsageWindow;
    seven_day?: UsageWindow;
    /** Seconds since the bridge last received a report — grey out stale bars. */
    age_seconds: number;
}

/** Malformed/absent → null; windows are individually optional but at least one
 *  must be present (an empty report is treated as absent). */
export function parse_usage_limits(value: unknown): UsageLimits | null {
    if (typeof value !== 'object' || value === null) return null;
    const raw = value as Record<string, unknown>;
    if (typeof raw.age_seconds !== 'number') return null;
    const result: UsageLimits = { age_seconds: raw.age_seconds };
    for (const key of ['five_hour', 'seven_day'] as const) {
        const window = raw[key];
        if (typeof window !== 'object' || window === null) continue;
        const used = (window as Record<string, unknown>).used_percentage;
        if (typeof used !== 'number') continue;
        const resets = (window as Record<string, unknown>).resets_at;
        result[key] = { used_percentage: used, resets_at: typeof resets === 'number' ? resets : null };
    }
    return result.five_hour || result.seven_day ? result : null;
}

// ── launch profiles (the additive `profiles` key of GET /snapshot) ──────────

/** Which CLI a profile launches. `antigravity` is Google's `agy` (the GEMINI chip). */
export type ProfileKind = 'claude' | 'codex' | 'antigravity' | 'shell';

/**
 * One launch profile, as the bridge reports it.
 *
 * The bridge OWNS profiles (`~/.config/tldrack/profiles.json`, or its
 * detected defaults) because they are machine-local paths and binaries; the
 * rack only picks one and draws it. The key's PRESENCE is the capability
 * signal for `POST /spawn` — an older bridge sends no `profiles` and the rack
 * keeps the legacy `+ NEW`, the same structural gating `worktrees` uses.
 */
export interface ProfileInfo {
    id: string;
    /** ≤10 chars, drawn on the LAUNCH chip and the row chip. */
    label: string;
    kind: ProfileKind;
    /** The profile `+ NEW` falls back to before the user has picked one. */
    default: boolean;
    /** Are the bridge's status hooks merged into this profile's config? Null
     *  where hooks do not apply (`shell`). False → amber `!` on the chip. */
    hooks_ok: boolean | null;
    /** Retained for existing sessions, excluded from new launches. */
    paused?: boolean;
    /** Did the bridge find this profile's CLI? False → the chip is disabled. */
    cli_found: boolean;
    /** Display model for a kind whose model the bridge cannot read. */
    model_label: string | null;
    subscription?: string;
    capacity?: number;
    five_hour_limit?: boolean;
    /** This profile's OWN account usage — two Claude accounts no longer share
     *  one last-writer-wins slot. Null for antigravity/shell, or before a report. */
    usage: UsageLimits | null;
    /** Set while the account cannot run a turn at all; `usage` may still hold its last windows,
     *  and they are then history. Null on a healthy account and on a bridge that does not say. */
    standing: ProfileStanding | null;
}

/**
 * An account that is OUT: its plan lapsed or its login died, so no turn runs there until the
 * operator fixes it. The bridge decides (`tldrack/account_standing.py` owns the evidence and
 * what clears it); a surface only draws it, in place of the usage reading.
 */
export interface ProfileStanding {
    state: 'out';
    /** Claude Code's error token: `billing_error` | `authentication_failed`. */
    error: string;
    /** The CLI's own notice, for a tooltip. */
    message: string | null;
    /** Epoch seconds of the turn that failed. */
    since: number | null;
}

/** A profile's `standing` off the wire, or null: anything but a well-formed OUT is "fine". */
export function parse_profile_standing(value: unknown): ProfileStanding | null {
    if (typeof value !== 'object' || value === null) return null;
    const raw = value as Record<string, unknown>;
    if (raw.state !== 'out') return null;
    return {
        state: 'out',
        error: typeof raw.error === 'string' && /^[a-z0-9_]{1,40}$/.test(raw.error) ? raw.error : 'unknown',
        message: typeof raw.message === 'string' && raw.message.trim() !== '' ? raw.message.trim().slice(0, 300) : null,
        since: typeof raw.since === 'number' && Number.isFinite(raw.since) && raw.since > 0 ? raw.since : null,
    };
}

/** What an OUT account is, in two words: the one phrase every surface prints for it. */
export function standing_reason(standing: ProfileStanding): string {
    if (standing.error === 'billing_error') return 'plan ended';
    if (standing.error === 'authentication_failed') return 'signed out';
    return 'account out';
}

const PROFILE_ID_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;
const PROFILE_KINDS: readonly ProfileKind[] = ['claude', 'codex', 'antigravity', 'shell'];
/** Longer labels are clipped rather than dropped — a label is display text. */
export const PROFILE_LABEL_MAX = 10;

/** A profile id off the wire, or null. Mirrors the bridge's `PROFILE_ID_RE`. */
export function parse_profile_id(value: unknown): string | null {
    return typeof value === 'string' && PROFILE_ID_RE.test(value) ? value : null;
}

/**
 * The bridge's `profiles` list, or null when the key is absent / not a list
 * (an older bridge — see `ProfileInfo`).
 *
 * TOTAL: it crosses HTTP, a postMessage and a BroadcastChannel, so nothing
 * about its shape survives the type system. A malformed entry is DROPPED (never
 * coerced into a profile that would launch something unintended), a duplicate
 * id keeps its first occurrence, and at most one entry stays `default`.
 */
export function parse_profiles(value: unknown): ProfileInfo[] | null {
    if (!Array.isArray(value)) return null;
    const out: ProfileInfo[] = [];
    const seen = new Set<string>();
    let has_default = false;
    for (const entry of value) {
        if (typeof entry !== 'object' || entry === null) continue;
        const raw = entry as Record<string, unknown>;
        const id = parse_profile_id(raw.id);
        if (id === null || seen.has(id)) continue;
        const kind = PROFILE_KINDS.find((k) => k === raw.kind);
        if (!kind) continue;
        const label =
            typeof raw.label === 'string' && raw.label.trim() !== ''
                ? raw.label.trim().slice(0, PROFILE_LABEL_MAX)
                : id.slice(0, PROFILE_LABEL_MAX).toUpperCase();
        const is_default: boolean = raw.default === true && !has_default;
        has_default = has_default || is_default;
        seen.add(id);
        out.push({
            id,
            label,
            kind,
            default: is_default,
            hooks_ok: typeof raw.hooks_ok === 'boolean' ? raw.hooks_ok : null,
            // Absent counts as found: never disable a launch on missing data.
            cli_found: raw.cli_found !== false,
            model_label: typeof raw.model_label === 'string' && raw.model_label.trim() !== '' ? raw.model_label.trim().slice(0, 40) : null,
            ...(typeof raw.subscription === 'string' && /^(?:[a-z]{1,24}|max (?:5|20)x|ultra 10x weekly)$/.test(raw.subscription)
                ? { subscription: raw.subscription }
                : {}),
            ...(typeof raw.capacity === 'number' && raw.capacity > 0 && raw.capacity <= 10 ? { capacity: raw.capacity } : {}),
            ...(typeof raw.five_hour_limit === 'boolean' ? { five_hour_limit: raw.five_hour_limit } : {}),
            usage: parse_usage_limits(raw.usage),
            standing: parse_profile_standing(raw.standing),
            ...(typeof raw.paused === 'boolean' ? { paused: raw.paused } : {}),
        });
    }
    return out;
}

/** A plugin's name: a lowercase kebab token (`plugins/README.md` § The contract). */
const PLUGIN_NAME_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;

/**
 * The names under `/snapshot`'s `plugins` key, or null when the key is absent or not an object.
 *
 * A mounted plugin advertises its routes there, and a plugin that is off advertises none
 * (`plugins/README.md`), so a name here is the capability signal for a section that must not
 * poll to find out whether it exists (`RackPayload.devices`). Names only: the routes are the
 * plugin's own business. A name that is not a plugin token is dropped.
 */
export function parse_plugin_names(value: unknown): string[] | null {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
    return Object.keys(value)
        .filter((name) => PLUGIN_NAME_RE.test(name))
        .sort();
}

/** The `profile` a client sends for "the freest account". Never a profile of
 *  its own: the bridge resolves it at click time (`tldrack/launch_pick.py`). */
export const AUTO_PROFILE_ID = 'auto';

/** The bridge's `launch_pick` — where AUTO would launch right now. Display
 *  only: `POST /spawn` re-picks when the click lands. Its PRESENCE is the
 *  capability for `profile: "auto"`, the same structural gate as `profiles`. */
export interface LaunchPick {
    /** The profile AUTO resolves to, or null when nothing is launchable. */
    id: string | null;
    label: string | null;
    /** One short mono line — the AUTO chip's title. */
    reason: string;
    /** Every candidate is spent; `id` is the one that resets first. */
    spent: boolean;
}

/** `launch_pick` off the wire, or null when absent / malformed (an older bridge). */
export function parse_launch_pick(value: unknown): LaunchPick | null {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
    const raw = value as Record<string, unknown>;
    const id = raw.id === null ? null : parse_profile_id(raw.id);
    if (id === null && raw.id !== null) return null;
    return {
        id,
        label: typeof raw.label === 'string' && raw.label.trim() !== '' ? raw.label.trim().slice(0, PROFILE_LABEL_MAX) : null,
        reason: typeof raw.reason === 'string' ? raw.reason.slice(0, 120) : '',
        spent: raw.spent === true,
    };
}

/** The profile `+ NEW` should launch: `wanted` when it is offered and its CLI
 *  exists; otherwise AUTO when the bridge can pick one (also the answer for an
 *  explicit `wanted === 'auto'`), else the bridge's default, else the first
 *  launchable one. A stored manual pick therefore still wins over AUTO. */
export function resolve_launch_profile(
    profiles: readonly ProfileInfo[],
    wanted: string | null,
    launch_pick: LaunchPick | null = null
): string | null {
    const launchable = profiles.filter((p) => p.cli_found);
    if (wanted && wanted !== AUTO_PROFILE_ID && launchable.some((p) => p.id === wanted)) return wanted;
    if (launch_pick?.id) return AUTO_PROFILE_ID;
    return (launchable.find((p) => p.default) ?? launchable[0])?.id ?? null;
}

// ── rack rollup + activity ticker ──────────────────────────────────────────

/** Sessions-by-display-state rollup, for a surface that summarises the rack. */
export type DisplayCounts = Record<TerminalDisplayState, number>;

export function count_by_display(rows: { display: TerminalDisplayState }[]): DisplayCounts {
    const counts: DisplayCounts = { busy: 0, background: 0, attention: 0, done: 0, free: 0, unknown: 0 };
    // Own-key check, not a bare index: a word outside the vocabulary would add
    // `undefined + 1` and paint NaN on the chip.
    for (const row of rows) counts[Object.hasOwn(counts, row.display) ? row.display : 'unknown'] += 1;
    return counts;
}

/** The rollup's order and words — attention first (most urgent), then work
 *  still running, then what is finished or waiting. */
const SUMMARY_TERMS: { state: TerminalDisplayState; word: string }[] = [
    { state: 'attention', word: 'needs you' },
    { state: 'busy', word: 'busy' },
    { state: 'background', word: 'background' },
    { state: 'done', word: 'awaiting review' },
    { state: 'free', word: 'free' },
];

/** The rollup as segments, for a surface that dots each one.
 *  Zero counts are dropped; unknown shows only when it's all there is. */
export function rack_summary_segments(counts: DisplayCounts): { state: TerminalDisplayState; text: string }[] {
    const segments = SUMMARY_TERMS.filter(({ state }) => counts[state] > 0).map(({ state, word }) => ({
        state,
        text: `${counts[state]} ${word}`,
    }));
    if (segments.length === 0 && counts.unknown > 0) segments.push({ state: 'unknown', text: `${counts.unknown} unknown` });
    return segments;
}

/** '1 needs you · 2 busy · 3 free'. Empty string for an empty rack. */
export function format_rack_summary(counts: DisplayCounts): string {
    return rack_summary_segments(counts)
        .map((segment) => segment.text)
        .join(' · ');
}

// ── coalesced rack notifications ──────────────────────────────────────────
//
// One summary of everything currently outstanding, NOT one alert per session.
// With a real rack, three agents blocking at once produced three racing
// banners, which is how a signal gets trained into noise. Modeled on
// AltanS/collie's NotificationCoordinator: a single tag so renders replace
// rather than stack, the named agent when exactly one wants you, a count when
// several do, and retraction once the last one is resolved.

/** A rendered notification, or null when there is nothing outstanding (which is
 *  the caller's cue to RETRACT whatever is on screen). */
export interface RackNotice {
    title: string;
    body: string;
    /** In-page snackbar text. Separate from title+body because the snackbar is already
     *  inside the page: concatenating the OS-notification title would read
     *  "tldrack — agent needs input — api — allow Bash?". */
    toast: string;
    /** Stable across renders so the platform replaces instead of stacking. */
    tag: string;
    /** Identity of the current outstanding set — unchanged means don't re-render
     *  (re-firing an identical notification re-alerts for no new information). */
    key: string;
    /** The outstanding sessions themselves. The renderer needs the membership,
     *  not just its hash, to tell a set that GAINED an agent (alert) from one
     *  that merely shrank (update quietly — nothing new is wrong). */
    members: string[];
}

export const ATTENTION_NOTICE_TAG = 'tldrack-attention';

/** Sorted, so a set that merely reordered between polls is the SAME key. */
function notice_key(sessions: string[]): string {
    return [...sessions].sort().join(' ');
}

/**
 * The "needs you" summary for every session currently blocked.
 *
 * Takes the full outstanding set rather than an edge, because retraction and
 * de-duplication both need current state: an agent that blocks and then
 * unblocks on its own simply never appears in a set, so it never reaches you.
 */
export function summarize_rack_attention(entries: { session: string; message: string | null }[]): RackNotice | null {
    if (entries.length === 0) return null;
    const members = entries.map((entry) => entry.session);
    const key = notice_key(members);
    if (entries.length === 1) {
        const only = entries[0];
        return {
            title: 'tldrack — agent needs input',
            // The message is the whole reason you're being summoned, so it stays
            // in the body verbatim when there is exactly one agent to name.
            body: only.message ? `${only.session} — ${only.message}` : `${only.session} needs input`,
            toast: only.message ? `terminal '${only.session}' needs input — ${only.message}` : `terminal '${only.session}' needs input`,
            tag: ATTENTION_NOTICE_TAG,
            key,
            members,
        };
    }
    // Names, not messages: N messages would not fit and would not be read.
    const names = members.join(', ');
    return {
        title: `${entries.length} agents need you`,
        body: names,
        toast: `${entries.length} agents need you — ${names}`,
        tag: ATTENTION_NOTICE_TAG,
        key,
        members,
    };
}

/** One entry of the bridge's transition ring buffer (GET /activity + the
 *  `activity` SSE event) — a state change or a PreToolUse activity change. */
export interface TransitionEntry {
    /** Epoch seconds. */
    ts: number;
    session: string;
    from_state: string;
    to_state: TerminalHookState;
    event: string;
    activity: SessionActivity | null;
}

const text_or_null = (value: unknown): string | null => (typeof value === 'string' ? value : null);

/** Malformed → null (SSE frames and /activity rows are untrusted JSON). */
export function parse_transition_entry(value: unknown): TransitionEntry | null {
    if (typeof value !== 'object' || value === null) return null;
    const raw = value as Record<string, unknown>;
    if (typeof raw.ts !== 'number' || typeof raw.session !== 'string') return null;
    if (typeof raw.from_state !== 'string' || typeof raw.to_state !== 'string') return null;
    const activity = raw.activity;
    return {
        ts: raw.ts,
        session: raw.session,
        from_state: raw.from_state,
        to_state: as_hook_state(raw.to_state),
        event: typeof raw.event === 'string' ? raw.event : '',
        activity:
            typeof activity === 'object' && activity !== null && typeof (activity as SessionActivity).zone === 'string'
                ? {
                      zone: (activity as SessionActivity).zone,
                      tool: text_or_null((activity as SessionActivity).tool),
                      detail: text_or_null((activity as SessionActivity).detail),
                  }
                : null,
    };
}

/** Ticker row text: 'HH:MM  session  busy→free · bash: pytest' (local time). */
export function format_transition_text(entry: TransitionEntry): string {
    const date = new Date(entry.ts * 1000);
    const hh = String(date.getHours()).padStart(2, '0');
    const mm = String(date.getMinutes()).padStart(2, '0');
    const change = entry.from_state === entry.to_state ? entry.to_state : `${entry.from_state}→${entry.to_state}`;
    const detail = entry.activity?.detail ? ` · ${entry.activity.detail}` : '';
    return `${hh}:${mm}  ${entry.session}  ${change}${detail}`;
}

/** ttyd URL → status-listener port (ttyd port + 1 by convention). Null when unparseable. */
export function status_port_for_url(url: string): number | null {
    try {
        const parsed = new URL(url);
        const port = parsed.port ? Number.parseInt(parsed.port, 10) : parsed.protocol === 'https:' ? 443 : 80;
        return Number.isFinite(port) ? port + 1 : null;
    } catch {
        return null;
    }
}

/**
 * Claude Code broadcasts state through its terminal title (readable via tmux
 * `#{pane_title}`): a braille spinner glyph (U+2800–U+28FF) prefix while
 * working, '✳ ' when idle. Mirrors herdr's claude.toml osc_title rules.
 */
export function title_hint_state(title: string | null): 'busy' | 'free' | null {
    if (!title) return null;
    const first = title.codePointAt(0);
    if (first !== undefined && first >= 0x2800 && first <= 0x28ff) return 'busy';
    if (title.startsWith('✳ ')) return 'free';
    return null;
}

/**
 * The state the UI should trust for one poll: downgrade stale 'busy' to
 * unknown, then let the tmux title hint fill in unknowns. Flags are passed in
 * (not imported) to keep this module pure.
 */
export function derive_effective_state(
    status: SessionStatus,
    opts: { busy_stale_after_s: number; title_hint_enabled: boolean }
): TerminalHookState {
    let state = status.state;
    if (state === 'busy' && status.age_seconds !== null && status.age_seconds > opts.busy_stale_after_s) {
        state = 'unknown';
    }
    if (state === 'unknown' && opts.title_hint_enabled) {
        state = title_hint_state(status.title) ?? state;
    }
    return state;
}

/** Attention outranks busy outranks background outranks free outranks unknown
 *  (herdr's rollup ladder, minus done, plus the bridge's background). */
const STATE_PRIORITY: Record<TerminalHookState, number> = {
    attention: 4,
    busy: 3,
    background: 2,
    free: 1,
    unknown: 0,
};

/** States in which the agent still has work in flight — leaving one for
 *  `free` is what "done" means. */
const ACTIVE_STATES: ReadonlySet<TerminalHookState> = new Set(['busy', 'background', 'attention']);

/**
 * Per-session transition tracker. Upgrades (→busy, →attention, →background)
 * commit instantly so short attention windows are never missed; downgrades
 * (busy→free, busy→background etc.) must survive `debounce_polls` consecutive
 * polls — the herdr working→idle flicker guard. The attention notification also
 * fires only once the state has survived `debounce_polls`.
 *
 * `done` fires on the step INTO `free` only. busy→background is a quiet
 * downgrade — the turn ended but the work did not — so a background session
 * notifies once, when its last job ends (background→free), never twice.
 */
export interface SessionTracker {
    committed: TerminalHookState;
    /** Consecutive polls observed at the committed state. */
    committed_polls: number;
    downgrade_candidate: TerminalHookState | null;
    downgrade_polls: number;
    /** busy/background/attention → free happened while the operator wasn't watching. */
    done_pending: boolean;
}

export function new_tracker(): SessionTracker {
    return {
        committed: 'unknown',
        committed_polls: 0,
        downgrade_candidate: null,
        downgrade_polls: 0,
        done_pending: false,
    };
}

export interface TrackerAdvance {
    tracker: SessionTracker;
    /** Notify "agent needs input" (already debounced). */
    fire_attention: boolean;
    /** Notify "agent finished while you weren't looking". */
    fire_done: boolean;
}

export function advance_tracker(
    tracker: SessionTracker,
    state: TerminalHookState,
    opts: { debounce_polls: number; watching: boolean; quiet?: boolean }
): TrackerAdvance {
    const next: SessionTracker = { ...tracker };
    let fire_attention = false;
    let fire_done = false;

    if (state === next.committed) {
        next.committed_polls += 1;
        next.downgrade_candidate = null;
        next.downgrade_polls = 0;
        if (next.committed === 'attention' && next.committed_polls === opts.debounce_polls) {
            fire_attention = true;
        }
    } else if (STATE_PRIORITY[state] > STATE_PRIORITY[next.committed]) {
        next.committed = state;
        next.committed_polls = 1;
        next.downgrade_candidate = null;
        next.downgrade_polls = 0;
        if (ACTIVE_STATES.has(state)) next.done_pending = false;
        if (state === 'attention' && opts.debounce_polls <= 1) fire_attention = true;
    } else {
        if (state === next.downgrade_candidate) {
            next.downgrade_polls += 1;
        } else {
            next.downgrade_candidate = state;
            next.downgrade_polls = 1;
        }
        if (next.downgrade_polls >= opts.debounce_polls) {
            const was_active = ACTIVE_STATES.has(next.committed);
            next.committed = state;
            next.committed_polls = 1;
            next.downgrade_candidate = null;
            next.downgrade_polls = 0;
            if (was_active && state === 'free') {
                // A turn its agent declared quiet is no reply to read, watched or not (`SessionStatus.quiet`).
                if (opts.watching || opts.quiet === true) {
                    next.done_pending = false;
                } else {
                    next.done_pending = true;
                    fire_done = true;
                }
            }
        }
    }
    return { tracker: next, fire_attention, fire_done };
}

/** The bridge's self-identity (`bridge` key of GET /snapshot): pid, uptime,
 *  and who launched it, so a "windowless" bridge (a launcher app, a background
 *  agent) is traceable from the page. Absent on pre-2026-07-12 bridges. The
 *  bridge also serves a `parent_chain`, omitted here: no page renders it, and
 *  extra keys are harmless. */
export interface BridgeIdentity {
    pid: number;
    started_at: number;
    uptime_seconds: number;
    cwd: string;
    tty: string | null;
    /** 'status-only' = the bridge is a sidecar beside a ttyd it doesn't own. */
    mode: 'full' | 'status-only';
    port: number;
    status_port: number;
    launched_by: { kind: string; label: string };
    ttyd: { pid: number | null; owned: boolean };
}

/** One ingested row: the bridge's raw `SessionStatus` plus the tracker's verdict.
 *
 *  Lives HERE, in the pure module, and not beside an ingestor: the HTTP
 *  transport and a host's own payload owner both produce it, and neither may
 *  import the other, so a type on the boundary between an ingestor and a rack
 *  surface has to be reachable without either. */
export interface PortSnapshotRow extends SessionStatus {
    /** Committed display state after debounce/seen logic ('done' included). */
    display: TerminalDisplayState;
}

/** Everything one bridge port reported on a tick — the unit every rack surface
 *  renders from, whichever ingestor produced it. */
export interface PortSnapshot {
    /** The task list stays out of snapshots. Fetch it on a new revision while Canvas is visible. */
    for_you_rev?: string;
    /** The inspector also offers recent ended sessions, even when the rack hides them. */
    diagnostics?: { mode: 'live' | 'capture' | 'both'; ended: string[] };
    reachable: boolean;
    sessions: PortSnapshotRow[];
    /** Bridge self-identity (pid / uptime / launched-by). Null when the bridge
     *  is unreachable, pre-identity (older bridge), or on the legacy path. */
    bridge: BridgeIdentity | null;
    /** Account usage windows (statusline-fed). Null when the bridge is
     *  unreachable, pre-usage, or nothing has reported yet. */
    usage_limits: UsageLimits | null;
    /** The bridge's launch profiles. ABSENT on a bridge without `POST /spawn`
     *  — that absence is the capability signal, so never default it to `[]`. */
    profiles?: ProfileInfo[];
    /** Where AUTO would launch. ABSENT on a bridge that cannot resolve
     *  `profile: "auto"` — the capability signal, like `profiles`. */
    launch_pick?: LaunchPick;
    /** Recent closes the rack's ↺ CLOSED list can reopen. ABSENT at 0 and on a
     *  bridge without `POST /reopen` — `agent-rack/closed-client.ts`. */
    closed?: number;
    /** Sessions from before a reboot the same list can restore. ABSENT at 0 and on a bridge
     *  without session records — `agent-rack/closed-client.ts`. */
    restorable?: number;
    /** The suggester's mode, ABSENT while it is off or on a bridge without one — the rack's cue to
     *  report its control presses (`RackPayload.next_step_mode`). */
    next_step_mode?: NextStepMode;
    /** The names of the plugins this bridge mounted (`parse_plugin_names`). ABSENT on a bridge
     *  that sent no `plugins` key: unknown, never "none". */
    plugins?: string[];
    /** Agents' requests to change settings that wait for the operator. ABSENT while there is none. */
    settings_requests?: SettingsOpenRequest[];
}

/** Minute-granularity uptime ('up 2h 14m'), coarse on purpose: a surface that
 *  repaints only when the string changes then repaints once a minute. */
export function format_uptime_short(seconds: number): string {
    const s = Math.max(0, Math.floor(seconds));
    if (s < 60) return 'up <1m';
    const m = Math.floor(s / 60);
    if (m < 60) return `up ${m}m`;
    const h = Math.floor(m / 60);
    if (h < 24) return `up ${h}h ${m % 60}m`;
    return `up ${Math.floor(h / 24)}d ${h % 24}h`;
}

/** launched_by.kind → short word for the indicator sublabel. */
export function launched_by_short(kind: string): string {
    switch (kind) {
        case 'menubar':
            return 'menu bar';
        case 'iterm2':
            return 'iTerm2';
        case 'apple-terminal':
            return 'Terminal';
        case 'tmux':
            return 'tmux';
        case 'agent':
            return 'agent';
        default:
            return 'headless';
    }
}

/** BRIDGE indicator sublabel when online: 'pid 41320 · up 2h 14m · iTerm2'. */
export function format_bridge_sublabel(bridge: BridgeIdentity): string {
    return `pid ${bridge.pid} · ${format_uptime_short(bridge.uptime_seconds)} · ${launched_by_short(bridge.launched_by.kind)}`;
}

/** Outcome of POST /shutdown — each case gets its own user-facing next step. */
export type ShutdownResult = 'ok' | 'unsupported' | 'forbidden' | 'error' | 'unreachable';

/** HTTP status → ShutdownResult: 404 = pre-shutdown bridge (route doesn't
 *  exist), 403 = the bridge's Origin guard rejected this page. */
export function classify_shutdown_status(status: number): ShutdownResult {
    if (status >= 200 && status < 300) return 'ok';
    if (status === 404) return 'unsupported';
    if (status === 403) return 'forbidden';
    return 'error';
}

/**
 * Outcome of POST /rename-session.
 *
 * A superset of ShutdownResult rather than a reuse of it, because rename has two
 * failures a user hits by accident and can act on: the name is already taken,
 * and the session died while they were typing. Collapsing either into `error`
 * would leave the rack saying "rename failed" when it knows exactly why.
 */
export type RenameResult = ShutdownResult | 'taken' | 'gone';

/**
 * HTTP status → RenameResult.
 *
 * 409 = a live session already owns that name; 410 = the session being renamed
 * is gone. The bridge deliberately does NOT answer 404 for a missing session —
 * 404 keeps its one meaning across every route here, "this bridge predates the
 * route", which is `unsupported` and tells the user to restart it.
 */
export function classify_rename_status(status: number): RenameResult {
    if (status === 409) return 'taken';
    if (status === 410) return 'gone';
    return classify_shutdown_status(status);
}

/**
 * Why a rename didn't happen, in words, with the next step where there is one.
 *
 * Pure so it is unit-testable and so both rack surfaces can never drift into
 * describing the same failure differently. Every branch names the SESSION —
 * a full rack is exactly where "rename failed" with no subject is
 * useless.
 */
export function rename_failure_message(session: string, name: string, result: RenameResult): string {
    switch (result) {
        case 'taken':
            return `A session named '${name}' already exists — pick another name.`;
        case 'gone':
            return `'${session}' is gone — it ended before the rename landed.`;
        case 'unsupported':
            // 404 means this bridge has no /rename-session at all.
            return `'${session}' was not renamed — this tldrack is too old for the route. Restart it.`;
        case 'forbidden':
            return `The bridge refused this page's origin, so '${session}' was not renamed.`;
        case 'unreachable':
            return `Couldn't reach the tldrack — '${session}' was not renamed.`;
        default:
            return `Couldn't rename '${session}'.`;
    }
}

/** The operator looked at or interacted with the terminal: clear the done highlight. */
export function mark_seen(tracker: SessionTracker): SessionTracker {
    if (!tracker.done_pending) return tracker;
    return { ...tracker, done_pending: false };
}

/** What a surface should render right now. */
export function display_state(tracker: SessionTracker): TerminalDisplayState {
    if (tracker.done_pending && tracker.committed === 'free') return 'done';
    return tracker.committed;
}

// ── model + cost/token labels ───────────────────────────────────────────────
// Pure display helpers for the model label a session carries. Kept in this
// dependency-free module so they run under
// `node --test` alongside the rest of the status logic.

/**
 * Shown when the bridge has no model for this session. NOT a connection state.
 * It read "claude disconnected" until 2026-09-07 and was taken at its word — a
 * session that had merely not replied yet looked like an outage.
 *
 * Three things now produce it, and none is a disconnection: a tmux pane that is
 * a plain SHELL with no Claude in it (the steady-state case — every pane gets a
 * rack row); the sub-second window before the statusline names the model
 * (tldrack/statusline_models.py); hooks or statusline not merged into
 * ~/.claude/settings.json at all. "unknown" is this file's existing word for
 * "alive, but the bridge has nothing on it" — see TerminalHookState — so this
 * reuses the vocabulary rather than minting a second one.
 *
 * Bare "claude" was rejected for the first case: it would claim a Claude is
 * sitting in a pane that only holds a shell.
 *
 * The real disconnections are owned elsewhere and already carry their own
 * marks: an unreachable bridge is the rack's STALE tag / warn empty-state, and
 * a session tmux no longer has is DEAD_SESSION_TEXT (multi-terminal-layout.ts).
 */
export const UNKNOWN_MODEL_LABEL = 'model unknown';

const MODEL_FAMILIES = ['opus', 'sonnet', 'haiku', 'fable', 'mythos'] as const;
type ModelFamily = (typeof MODEL_FAMILIES)[number];

// Family word + the run of `-<1–2 digits>` groups that immediately follow it,
// each bounded by `-`, `[`, or end. That bound keeps an 8-digit yyyymmdd
// snapshot (`-20251001`) and a `[1m]` context suffix out of the version:
// `claude-opus-4-8` → opus 4.8, `claude-opus-4-8[1m]` → opus 4.8.
const MODEL_ID_RE = new RegExp(`(${MODEL_FAMILIES.join('|')})((?:-\\d{1,2}(?=-|\\[|$))*)`);

/** The family and version digits in a Claude model id; null when it names no family. */
function parse_model_id(model: string): { family: ModelFamily; version: number[] } | null {
    const match = model.toLowerCase().match(MODEL_ID_RE);
    if (!match) return null;
    return { family: match[1] as ModelFamily, version: (match[2].match(/\d+/g) ?? []).map(Number) };
}

/**
 * Friendly model name from a Claude model id: `claude-opus-4-8` → "Opus 4.8",
 * `claude-sonnet-5` → "Sonnet 5", `claude-haiku-4-5` → "Haiku 4.5". Strips any
 * `[1m]` / `-fast` / date-snapshot suffix. Returns null for empty/unknown input
 * so callers can fall back to UNKNOWN_MODEL_LABEL; an unrecognized-but-present id is
 * returned verbatim rather than dropped.
 */
export function format_model_name(model: string | null | undefined): string | null {
    if (!model) return null;
    const parsed = parse_model_id(model);
    if (!parsed) return model; // unknown shape — better to show the raw id than nothing
    const title = parsed.family[0].toUpperCase() + parsed.family.slice(1);
    return parsed.version.length ? `${title} ${parsed.version.join('.')}` : title;
}

/** One generation's list rates: USD per 1M tokens, and a cache read as a multiple of input. */
interface ModelRate {
    /** The first version these rates apply to, `[major, minor]`. */
    since: [number, number];
    input: number;
    output: number;
    cache_read: number;
}

/*
 * List prices by family and version, newest first (platform.claude.com/docs/en/about-claude/pricing,
 * read 2026-12-05). A price belongs to a version, not a family: Haiku 5.5 is a tenth of Haiku 4.5,
 * so one row per family mispriced whichever generation it was not written for. A model id resolves
 * to the first row at or below its version; an id with no version (a bare alias) takes the newest.
 * Haiku 5.5 bills 5× these rates on a prompt over 100k tokens; cumulative usage cannot tell, so the
 * base rate is used.
 */
const FABLE_RATES: ModelRate[] = [
    { since: [5, 2], input: 8, output: 40, cache_read: 0.025 },
    { since: [5, 1], input: 10, output: 50, cache_read: 0.025 },
    { since: [0, 0], input: 10, output: 50, cache_read: 0.1 },
];
const MODEL_PRICING: Record<ModelFamily, ModelRate[]> = {
    opus: [
        { since: [5, 5], input: 4, output: 20, cache_read: 0.05 },
        { since: [4, 5], input: 5, output: 25, cache_read: 0.1 },
        { since: [0, 0], input: 15, output: 75, cache_read: 0.1 },
    ],
    sonnet: [
        { since: [5, 5], input: 2, output: 10, cache_read: 0.05 },
        { since: [5, 0], input: 2, output: 10, cache_read: 0.1 },
        { since: [0, 0], input: 3, output: 15, cache_read: 0.1 },
    ],
    haiku: [
        { since: [5, 5], input: 0.1, output: 0.5, cache_read: 0.1 },
        { since: [0, 0], input: 1, output: 5, cache_read: 0.1 },
    ],
    fable: FABLE_RATES,
    mythos: FABLE_RATES,
};
// A cache write is 1.25× input on the 5-minute TTL. Claude Code uses the 1-hour TTL (2×), but the
// wire only carries a single cumulative cache-creation total, so this stays an estimate.
const CACHE_WRITE_MULT = 1.25;

function rate_for(family: ModelFamily, version: number[]): ModelRate {
    const rows = MODEL_PRICING[family];
    if (!version.length) return rows[0];
    const [major, minor = 0] = version;
    return rows.find((row) => major > row.since[0] || (major === row.since[0] && minor >= row.since[1])) ?? rows[0];
}

/**
 * Approximate USD cost of a session from its cumulative token usage. Best-effort:
 * pricing drifts and the cache-write TTL is assumed — always present the result
 * as an estimate. Returns null when the model is unpriced or usage is missing.
 */
export function estimate_session_cost(model: string | null | undefined, usage: SessionUsage | null | undefined): number | null {
    if (!model || !usage) return null;
    const parsed = parse_model_id(model);
    if (!parsed) return null;
    const rate = rate_for(parsed.family, parsed.version);
    const dollars =
        usage.input_tokens * rate.input +
        usage.output_tokens * rate.output +
        usage.cache_creation_input_tokens * rate.input * CACHE_WRITE_MULT +
        usage.cache_read_input_tokens * rate.input * rate.cache_read;
    return dollars / 1_000_000;
}

/** Compact USD: `$1.23`, `$0.05`, `<$0.01` for sub-cent, `$12` for whole dollars. */
export function format_usd(cost: number): string {
    if (cost > 0 && cost < 0.01) return '<$0.01';
    if (cost >= 100) return `$${Math.round(cost)}`;
    return `$${cost.toFixed(2)}`;
}

/** Compact token count: `950`, `22k`, `1.7M`. */
export function format_token_count(tokens: number): string {
    if (tokens < 1000) return String(tokens);
    if (tokens < 1_000_000) return `${(tokens / 1000).toFixed(tokens < 10_000 ? 1 : 0)}k`;
    return `${(tokens / 1_000_000).toFixed(1)}M`;
}

/**
 * Assemble the label: `Opus 4.8 · ~$1.23 · 22k out`, or
 * UNKNOWN_MODEL_LABEL when the bridge has not learned the model yet. `show_cost`/`show_tokens` are passed in (not read from
 * config) so this module stays dependency-free and testable.
 */
export function format_model_label(
    model: string | null | undefined,
    usage: SessionUsage | null | undefined,
    opts: { show_cost: boolean; show_tokens: boolean } = { show_cost: true, show_tokens: true }
): string {
    const name = format_model_name(model);
    if (!name) return UNKNOWN_MODEL_LABEL;
    const parts = [name];
    if (opts.show_cost) {
        const cost = estimate_session_cost(model, usage);
        if (cost !== null) parts.push(`~${format_usd(cost)}`);
    }
    if (opts.show_tokens && usage) parts.push(`${format_token_count(usage.output_tokens)} out`);
    return parts.join(' · ');
}
