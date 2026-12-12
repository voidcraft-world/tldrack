/**
 * The script runner's wire: `GET /script-runs` (the recent runs, with each one's live state and trace totals),
 * `GET /script-runs/trace?run=` (one run and its events) and `GET /script-runs/source?run=` (the script it ran), and
 * the runner's own `POST /script-runs/trace`. The runner is experimental and off on every install; while it is off
 * every one of these answers 403 `runner_off`.
 *
 * This file owns the shapes and their bounds. What a trace is, why it never holds a value, and how the runner reports
 * it: owned by bridge/tldrack/rack_script/run_trace.py — see the note there. Its numbers and words are twins of that
 * file's, pinned in tests/script-runs.test.ts.
 *
 * - **Names, sizes and times.** An event's target holds names only (a session, a memory scope and key, a plugin and its
 *   path, a step or tell id), each held to `SCRIPT_RUN_TARGET_RE`. No value, captured line, tell body, argument or
 *   result is on this wire: the source is the one text, and only on its own read.
 * - **Bounded.** A run keeps its first `SCRIPT_RUN_TRACE_EVENTS_MAX` calls as events; `dropped` counts the rest, and
 *   `totals` counts every call, so a view can say "+N more calls" truthfully.
 * - **Live.** A run still going (`outcome: null`) carries `elapsed_s`, `deadline_at` and `trace.current`, the call it is
 *   inside and `since_at`, when that call started. An ended run that failed names `trace.died_in`.
 */
import { z } from 'zod';

export const SCRIPT_RUNS_ROUTE = '/script-runs';
export const SCRIPT_RUN_TRACE_ROUTE = '/script-runs/trace';
export const SCRIPT_RUN_SOURCE_ROUTE = '/script-runs/source';

// ── Bounds (twins of run_trace.py and script_runs.py) ─────────────────────────────────────────────────────────

/** Finished calls a run keeps as events. */
export const SCRIPT_RUN_TRACE_EVENTS_MAX = 200;
/** Characters of one recorded name. */
export const SCRIPT_RUN_TARGET_MAX = 128;
/** Session names one `wait_any` event records; `more` counts the rest. */
export const SCRIPT_RUN_TARGET_NAMES_MAX = 8;
/** The most of a script the source read returns. */
export const SCRIPT_RUN_SOURCE_MAX_BYTES = 64 * 1024;
/** Runs the ring holds. */
export const SCRIPT_RUNS_RECENT_MAX = 50;

// ── Words ─────────────────────────────────────────────────────────────────────────────────────────────────────

export const SCRIPT_RUN_GROUPS = ['session', 'memory', 'plan', 'lead', 'mission', 'plugin'] as const;
export type ScriptRunGroup = (typeof SCRIPT_RUN_GROUPS)[number];
/** Every verb of the rack API, version 1, by group. `lead.call` is a lead verb the API refused. */
export const SCRIPT_RUN_VERBS = {
  session: ['me', 'sessions', 'status', 'wait', 'wait_any', 'capture'],
  memory: ['get', 'set', 'delete', 'list'],
  plan: ['step', 'get'],
  lead: ['state', 'workers', 'whoami', 'receipt', 'question', 'peek', 'tell', 'call'],
  mission: ['status', 'note'],
  plugin: ['get'],
} as const satisfies Record<ScriptRunGroup, readonly string[]>;
/** How one call ended; `cut` is a call still in flight when its run ended. */
export const SCRIPT_RUN_CALL_OUTCOMES = ['ok', 'refused', 'error', 'timeout', 'cut'] as const;
/** How a run ended (script_runs.py `OUTCOMES` and `LOST`); null while it runs. */
export const SCRIPT_RUN_OUTCOMES = ['ok', 'error', 'timeout', 'killed', 'lost'] as const;
export const SCRIPT_RUN_SOURCES = ['file', 'stdin'] as const;
export const SCRIPT_RUN_REFUSAL_CODES = ['runner_off', 'session_off', 'no_pane', 'busy', 'source_gone', 'source_changed'] as const;

export const SCRIPT_RUN_ID_RE = /^sr-[0-9a-f]{12}$/;
export const SCRIPT_RUN_TARGET_RE = /^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$/;
const code_re = /^[a-z][a-z0-9_]{0,31}$/;

// ── Shapes ────────────────────────────────────────────────────────────────────────────────────────────────────

const count = z.number().int().nonnegative();
const seconds = z.number().nonnegative();
const name = z.string().min(1).max(SCRIPT_RUN_TARGET_MAX).regex(SCRIPT_RUN_TARGET_RE);

export const script_run_target_schema = z
  .strictObject({
    session: name,
    sessions: z.array(name).min(1).max(SCRIPT_RUN_TARGET_NAMES_MAX),
    more: count,
    scope: z.enum(['rack', 'run', 'session']),
    key: name,
    prefix: name,
    mission: name,
    plugin: name,
    path: name,
    step: name,
    tell: name,
    question: name,
    item: name,
    of: name,
  })
  .partial();
export type ScriptRunTarget = z.infer<typeof script_run_target_schema>;

const verb_fits_group = (call: { group: ScriptRunGroup; verb: string }) =>
  (SCRIPT_RUN_VERBS[call.group] as readonly string[]).includes(call.verb);
const call_fields = {
  seq: count.min(1),
  group: z.enum(SCRIPT_RUN_GROUPS),
  verb: z.string(),
  target: script_run_target_schema.nullable(),
  start_ms: count,
};

/** A call the run is inside, or died inside: `since_at` is when it started, epoch seconds (null before a start time). */
export const script_run_call_schema = z
  .strictObject({ ...call_fields, since_at: seconds.nullable() })
  .refine(verb_fits_group, { message: 'verb is not one of its group' });
export type ScriptRunCall = z.infer<typeof script_run_call_schema>;

export const script_run_event_schema = z
  .strictObject({
    ...call_fields,
    ms: count,
    bytes: count,
    outcome: z.enum(SCRIPT_RUN_CALL_OUTCOMES),
    code: z.string().regex(code_re).optional(),
    status: count.max(599).optional(),
    rev: count.optional(),
  })
  .refine(verb_fits_group, { message: 'verb is not one of its group' });
export type ScriptRunEvent = z.infer<typeof script_run_event_schema>;

export const script_run_totals_schema = z.strictObject({
  calls: count,
  errors: count,
  /** UTF-8 bytes of JSON every call handed back to the script: what stayed out of the agent's context. */
  intermediate_bytes: count,
  sessions: count,
  keys_read: count,
  keys_written: count,
  by_group: z.partialRecord(z.enum(SCRIPT_RUN_GROUPS), count),
});
export type ScriptRunTotals = z.infer<typeof script_run_totals_schema>;

export const script_run_trace_summary_schema = z.strictObject({
  totals: script_run_totals_schema,
  /** Events kept; `dropped` more were counted and not kept. */
  events: count.max(SCRIPT_RUN_TRACE_EVENTS_MAX),
  dropped: count,
  current: script_run_call_schema.nullable(),
  in_flight: count,
  died_in: script_run_call_schema.nullable(),
  /** The runner's last word arrived. */
  final: z.boolean(),
});
export type ScriptRunTraceSummary = z.infer<typeof script_run_trace_summary_schema>;

export const script_run_schema = z.strictObject({
  id: z.string().regex(SCRIPT_RUN_ID_RE),
  session: z.string().min(1),
  source: z.enum(SCRIPT_RUN_SOURCES),
  script_bytes: count.min(1),
  /** Null from a CLI older than the trace: such a run's source is never served. */
  script_sha256: z.string().regex(/^[0-9a-f]{64}$/).nullable(),
  /** The file's absolute path; null for stdin. */
  script_path: z.string().startsWith('/').nullable(),
  timeout_s: count.min(1),
  started_at: seconds,
  ended_at: seconds.nullable(),
  outcome: z.enum(SCRIPT_RUN_OUTCOMES).nullable(),
  seconds: seconds.nullable(),
  exit_code: z.number().int().nullable(),
  signal: z.string().nullable(),
  result_bytes: count.nullable(),
  stdout_bytes: count.nullable(),
  stderr_bytes: count.nullable(),
  /** The envelope as printed: what the run put in the agent's context. */
  context_bytes: count.nullable(),
  elapsed_s: seconds,
  deadline_at: seconds,
  /** Null until the runner first reports, and for a run whose runner never did. */
  trace: script_run_trace_summary_schema.nullable(),
});
export type ScriptRun = z.infer<typeof script_run_schema>;

export const script_runs_reply_schema = z.strictObject({
  ok: z.literal(true),
  runs: z.array(script_run_schema).max(SCRIPT_RUNS_RECENT_MAX),
  max: count,
});
export type ScriptRunsReply = z.infer<typeof script_runs_reply_schema>;

export const script_run_trace_reply_schema = z
  .strictObject({
    ok: z.literal(true),
    run: script_run_schema,
    events: z.array(script_run_event_schema).max(SCRIPT_RUN_TRACE_EVENTS_MAX),
  })
  .refine((reply) => reply.events.every((event, i) => i === 0 || reply.events[i - 1]!.seq < event.seq), {
    message: 'events come in start order, each once',
  });
export type ScriptRunTraceReply = z.infer<typeof script_run_trace_reply_schema>;

export const script_run_source_reply_schema = z.strictObject({
  ok: z.literal(true),
  run: z.string().regex(SCRIPT_RUN_ID_RE),
  source: z.enum(SCRIPT_RUN_SOURCES),
  script_path: z.string().nullable(),
  script_sha256: z.string().regex(/^[0-9a-f]{64}$/),
  /** The whole script's size; `text` is at most SCRIPT_RUN_SOURCE_MAX_BYTES of it. */
  bytes: count.min(1),
  truncated: z.boolean(),
  text: z.string(),
});
export type ScriptRunSourceReply = z.infer<typeof script_run_source_reply_schema>;

export const script_run_refusal_schema = z.strictObject({
  ok: z.literal(false),
  code: z.enum(SCRIPT_RUN_REFUSAL_CODES).optional(),
  error: z.string(),
});

/** The runner's report (trace.mjs), as the bridge takes it: the state now, and the events not yet sent. */
export const script_run_trace_post_schema = z.strictObject({
  run: z.string().regex(SCRIPT_RUN_ID_RE),
  t0_ms: z.number().positive(),
  events: z.array(script_run_event_schema).max(SCRIPT_RUN_TRACE_EVENTS_MAX),
  current: z.strictObject(call_fields).refine(verb_fits_group).nullable(),
  in_flight: count,
  dropped: count,
  totals: script_run_totals_schema,
  final: z.boolean().optional(),
  died_in: z.strictObject(call_fields).refine(verb_fits_group).nullable().optional(),
});
export type ScriptRunTracePost = z.infer<typeof script_run_trace_post_schema>;
