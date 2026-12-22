import { z } from 'zod';

/**
 * The LEAD launch's wire contract: runs, steps and decisions (rung 2's inbox).
 * Python owns every rule (`bridge/tldrack/lead/`, `inbox.py`); this file only
 * validates what crosses into the browser.
 */

/** Largest run allowed by `bridge/tldrack/lead/runs.py` `step_limit`. */
export const MAX_RUN_STEPS = 800;

export const LEAD_STEP_STATES = [
    'pending',
    'spawning',
    'working',
    'ready',
    'published',
    'reported',
    'closed',
    'reopened',
    'failed',
    'abandoned',
] as const;

/**
 * Legacy (step 6.8): what a bridge one release behind still sends. A step's kind was `ship` / `scout` and a worker's
 * keys started `crew_`; each reads as its new name here, so the rest of the page sees one shape.
 */
const LEGACY_STEP_KINDS: Readonly<Record<string, string>> = { ship: 'change', scout: 'report' };
const LEGACY_KEYS: Readonly<Record<string, string>> = {
    crew_session: 'worker_session',
    crew_live: 'worker_live',
    crew_model: 'worker_model',
};

/** `raw` with each legacy key under its new name (a new key that is also present wins) and a legacy kind renamed. */
export function renamed_lead_fields(raw: unknown): unknown {
    if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return raw;
    const out: Record<string, unknown> = { ...(raw as Record<string, unknown>) };
    for (const [old, now] of Object.entries(LEGACY_KEYS)) {
        if (old in out && !(now in out)) out[now] = out[old];
        delete out[old];
    }
    if (typeof out.kind === 'string' && Object.hasOwn(LEGACY_STEP_KINDS, out.kind)) out.kind = LEGACY_STEP_KINDS[out.kind];
    return out;
}

export const LEAD_STEP_KINDS = ['change', 'report'] as const;

/** The part of bridge/tldrack/lead/close.py merge_proof the canvas reads. A by-hand close may
 *  have only the URL for its PR number. A malformed record must never cost the rack the whole run. */
const merge_proof_schema = z.object({
    url: z
        .string()
        .max(2048)
        .regex(/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/pull\/[1-9]\d*$/),
    head: z.string().regex(/^[0-9a-f]{40}$/),
    at: z.number().nonnegative().max(8.64e12).nullable(),
});

const lead_step_fields = z.object({
    step_id: z.string().min(1).max(40),
    title: z.string().max(200),
    /** A `change` step delivers a branch, a PR or a merge; a `report` step a write-up (bridge `lead/runs.py` `KINDS`). */
    kind: z.enum(LEAD_STEP_KINDS),
    /** The agent family a step runs on: `claude`, `any`, or another the bridge names (`lead/runs.py` LANES owns the list). */
    lane: z.string().regex(/^[a-z][a-z0-9-]{0,31}$/),
    state: z.enum(LEAD_STEP_STATES),
    parked: z.boolean(),
    worker_session: z.string().nullable(),
    worker_live: z.boolean(),
    profile: z.string().nullable(),
    branch: z.string().nullable(),
    pr_url: z.string().nullable(),
    merge_proof: merge_proof_schema.nullable().optional().catch(null),
    ci: z.enum(['pending', 'passing', 'failing', 'none']).nullable(),
    /** The step of the run's tldrack plan this step delivers (`plan.ts`), or null. Absent on an older bridge. */
    plan_step: z.string().max(16).nullable().optional(),
});
export const lead_step_schema = z.preprocess(renamed_lead_fields, lead_step_fields);
export type LeadStep = z.infer<typeof lead_step_fields>;

export const decision_schema = z.object({
    key: z.string().min(1).max(80),
    source: z.string().min(1).max(40),
    session: z.string().nullable(),
    run_id: z.string().nullable(),
    title: z.string().min(1).max(200),
    detail: z.string().max(2000),
    options: z.array(z.string().min(1).max(60)).max(6).nullable(),
    opened_at: z.number(),
    defer_until: z.number().nullable(),
    /** True while `defer_until` is still in the future: the row is hidden from the open list. */
    deferred: z.boolean(),
    blocking: z.boolean(),
    assumption: z.string().max(400).nullable(),
    state: z.enum(['open', 'answered', 'dismissed', 'withdrawn']),
    steps: z.array(z.string()).max(64),
});
export type Decision = z.infer<typeof decision_schema>;

/**
 * The oldest event a run's lead has not heard, and why its wake has not landed (`/lead/state` run `wake`).
 * Owned by `bridge/tldrack/lead/stall.py` `outstanding` — see the note there.
 */
export const lead_wake_schema = z.object({
    event: z.number().int(),
    kind: z.string().max(40),
    step_id: z.string().max(40).nullable(),
    /** How many events the lead has not heard. */
    events: z.number().int().min(1),
    /** Epoch seconds: when the oldest of them happened. */
    since: z.number(),
    age: z.number().min(0),
    /** The bridge's own words for why the wake has not landed (a typist hold, no lead, mid-turn …). */
    reason: z.string().max(400),
    /** False until the typist has tried the wake line at least once. */
    tried: z.boolean(),
});
export type LeadWake = z.infer<typeof lead_wake_schema>;

/** The operator's page for a stall: owned by `bridge/tldrack/lead/stall.py` `paged`. */
export const LEAD_STALL_PAGES = ['due', 'sent', 'retrying', 'off', 'held', 'failed'] as const;

/**
 * An open LEAD STALLED episode: a wake overdue past the bridge's threshold, until the lead has heard every event.
 * On a `/snapshot` lead row (`lead.stalled`) and a `/lead/state` run (`stalled`). Owned by
 * `bridge/tldrack/lead/stall.py` `row_view` — see the note there.
 */
export const lead_stalled_schema = z.object({
    /** Epoch seconds the stall's clock started: the oldest unheard event, or when the lead last ended a turn. */
    since: z.number(),
    opened_at: z.number(),
    events: z.number().int().min(1),
    reason: z.string().max(400),
    paged: z.enum(LEAD_STALL_PAGES).catch('due'),
    page_error: z.string().max(200).nullable(),
});
export type LeadStalled = z.infer<typeof lead_stalled_schema>;

/**
 * The operator's hold on a run, and what waits behind it, so a forgotten hold never reads as a quiet, healthy run.
 * On a `/snapshot` lead row (`lead.hold`) and a `/lead/state` run (`hold`). Owned by
 * `bridge/tldrack/lead/runs.py` § A HELD RUN (`hold_view`) — see the note there.
 */
/** The bridge's cut for a hold's reason, in code points: `bridge/tldrack/lead/runs.py` `MAX_HOLD_REASON`. */
export const MAX_HOLD_REASON = 400;

export const lead_hold_schema = z.object({
    /** Epoch seconds the hold was set. */
    at: z.number(),
    /** The lead session that set it, on the operator's word. */
    by: z.string().max(200).nullable(),
    /**
     * The operator's words, as the lead relayed them. The bridge cuts them at 400 CODE POINTS (runs.py
     * `MAX_HOLD_REASON`, Python's `len`), so this bound counts the same unit: zod's `.max` counts UTF-16 units, and
     * a reason of astral characters (an emoji is two) would fail it, read as null and drop the HELD tag silently.
     */
    reason: z.string().refine((text) => [...text].length <= MAX_HOLD_REASON, `at most ${MAX_HOLD_REASON} characters`),
    waiting: z.object({
        /** Events the lead has not heard: they wait for the resume. */
        events: z.number().int().min(0),
        /** Open worker questions, and how many of them block their worker. */
        questions: z.number().int().min(0),
        blocking: z.number().int().min(0),
        /** Decisions open in the operator's inbox for this run. */
        decisions: z.number().int().min(0),
    }),
});
export type LeadHold = z.infer<typeof lead_hold_schema>;

const lead_run_fields = z.object({
    id: z.string().min(1).max(40),
    title: z.string().max(200),
    state: z.enum(['open', 'ended']),
    lead_session: z.string().nullable(),
    /** False when no live session wears the run's lead identity: the row offers RESUME. */
    lead_live: z.boolean(),
    profile: z.string().nullable(),
    base: z.string().min(1).max(255).optional(),
    plan_path: z.string().nullable(),
    /** The key of the tldrack plan this run follows (`plan.ts` `GET /plans`), or null for any other document. */
    plan_key: z.string().max(16).nullable().optional(),
    created_at: z.number(),
    steps: z.array(lead_step_schema).max(MAX_RUN_STEPS),
    /** Registration limit from lead/runs.py `step_limit`. Older bridges omit it. */
    step_limit: z.number().int().positive().max(MAX_RUN_STEPS).optional().catch(undefined),
    /** The model pair this run STARTED with (see `lead_models_schema`). Absent on an older bridge. */
    lead_model: z.string().max(80).nullable().optional(),
    worker_model: z.string().max(80).nullable().optional(),
    /** Open and deferred decisions of this run, newest first. */
    decisions: z.array(decision_schema).max(64),
    /** Null when the lead has heard everything. Absent on an older bridge. */
    wake: lead_wake_schema.nullable().optional().catch(null),
    /** Null while no LEAD STALLED episode is open. Absent on an older bridge. */
    stalled: lead_stalled_schema.nullable().optional().catch(null),
    /** Null while the run is not held. Absent on an older bridge, which reads as never held. */
    hold: lead_hold_schema.nullable().optional().catch(null),
});
export const lead_run_schema = z.preprocess(renamed_lead_fields, lead_run_fields);
export type LeadRun = z.infer<typeof lead_run_fields>;

/**
 * The standing model pair a NEW lead launches with: the lead's model, and the one, never stronger, its workers
 * and its own subagents run on. `null` worker model = no split; `null` model = the account's own. The rules
 * and the default: owned by `bridge/tldrack/lead/models.py` — see the note there.
 */
const lead_models_fields = z.object({
    model: z.string().min(1).max(80).nullable(),
    worker_model: z.string().min(1).max(80).nullable(),
    /** Model families, weakest first: what a worker model may be chosen from. */
    families: z.array(z.string().min(1).max(20)).max(8),
});
export const lead_models_schema = z.preprocess(renamed_lead_fields, lead_models_fields);
export type LeadModels = z.infer<typeof lead_models_fields>;
/** Either half of the pair, as a request names it: absent = leave it, `null` = clear it. */
const model_pair_fields = {
    model: z.string().min(1).max(80).nullable().optional(),
    worker_model: z.string().min(1).max(80).nullable().optional(),
};
/** `POST /lead/models` → 200 with the stored pair. Only the keys sent change. */
export const lead_models_request_schema = z.object(model_pair_fields);

/** `GET /lead/state`. Absent on an older bridge (404): the surfaces grow nothing. */
export const lead_state_schema = z.object({
    runs: z.array(lead_run_schema).max(32),
    /** Absent on a bridge that keeps no pair. */
    models: lead_models_schema.optional(),
});
export type LeadState = z.infer<typeof lead_state_schema>;

/**
 * `POST /lead/launch {profile, resume?, model?, worker_model?, runner_trial?}` → 201. `profile` is `"auto"` or a
 * Claude profile id. `model` / `worker_model` override the standing pair for this one launch; a
 * RESUME ignores them and takes its run's.
 */
export const lead_launch_request_schema = z.object({
    profile: z.string().min(1).max(40),
    resume: z.string().min(1).max(40).optional(),
    /** LEAD THIS PLAN: the key of a plan the bridge mirrors (`plan.ts`). The lead starts on it instead of asking.
     *  A key, never a path: only the bridge's own mirror names the file (`lead/plan_link.py` `picked_plan`). */
    plan: z
        .string()
        .regex(/^[0-9a-f]{16}$/)
        .optional(),
    /** LEAD+RUNNER: the lead starts in the script runner trial, its workers never. Only ever asked, so only `true`;
     *  a RESUME keeps its run's choice. Owned by `bridge/tldrack/lead/runs.py` § THE SCRIPT RUNNER TRIAL. */
    runner_trial: z.literal(true).optional(),
    ...model_pair_fields,
});
export const lead_launch_response_schema = z.object({
    ok: z.literal(true),
    session: z.string(),
    profile: z.string(),
    run: z.string().nullable(),
    /** Echoed when the lead was launched into the script runner trial. */
    runner_trial: z.literal(true).optional(),
});

/** The operator's verbs. Every one carries `X-VC-Decision-Secret` (`GET /decision-secret`). */
export const decision_answer_request_schema = z.object({
    key: z.string().min(1).max(80),
    kind: z.enum(['keep', 'option', 'text']),
    answer: z.string().max(2000).optional(),
});
export const decision_defer_request_schema = z.object({
    key: z.string().min(1).max(80),
    /** Epoch seconds, in the future, at most 30 days out. */
    until: z.number(),
});
export const decision_dismiss_request_schema = z.object({
    key: z.string().min(1).max(80),
    reason: z.string().min(1).max(400),
});
export const decision_secret_response_schema = z.object({ secret: z.string().min(32).max(128) });
/** `POST /inbox/answer` → 200. `reopened` names the steps the answer moved to `reopened` (a contradicted assumption). */
export const decision_answer_response_schema = z.object({
    ok: z.literal(true),
    reopened: z.array(z.string().max(40)).max(64),
});

/** Additive `/snapshot` row fields: `lead` on a lead session, `worker` on a worker session. Absent on any other row. */
export const session_lead_schema = z.object({
    run: z.string().min(1).max(40).nullable(),
    open_decisions: z.number().int().min(0),
    /** LEAD STALLED, or null. Absent on an older bridge, which reads as never stalled; one this page cannot read
     *  is null, never a reason to drop the whole lead row. */
    stalled: lead_stalled_schema.nullable().optional().catch(null),
    /** HELD, or null. Absent on an older bridge, which reads as never held; one this page cannot read is null. */
    hold: lead_hold_schema.nullable().optional().catch(null),
});
export type SessionLead = z.infer<typeof session_lead_schema>;
export const session_worker_schema = z.object({
    run: z.string().min(1).max(40),
    step: z.string().min(1).max(40),
});
export type SessionWorker = z.infer<typeof session_worker_schema>;

export const DECISION_SECRET_HEADER = 'X-VC-Decision-Secret';
