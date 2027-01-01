import { z } from 'zod';

export { DECISION_SECRET_HEADER, decision_secret_response_schema } from './decision-secret.ts';
import { PLAN_ID, type SyncedPlan, synced_plan_schema } from './plan.ts';
import {
    REVIEW_DIGEST_RE,
    REVIEW_INCOMPLETE_REASONS,
    REVIEW_LIST_USD_MAX,
    REVIEW_UNAVAILABLE_REASONS,
    review_counts_schema,
    review_id_schema,
    review_incomplete_reason_schema,
    review_list_usd_schema,
    review_model_schema,
} from './review-summary.ts';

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

const commit_schema = z.string().regex(/^[0-9a-f]{40}$/);

/** The part of bridge/tldrack/lead/close.py merge_proof the canvas reads. A by-hand close may
 *  have only the URL for its PR number. A malformed record must never cost the rack the whole run. */
const merge_proof_schema = z.object({
    url: z
        .string()
        .max(2048)
        .regex(/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/pull\/[1-9]\d*$/),
    head: commit_schema,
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

// ── A run's reviews ─────────────────────────────────────────────────────────

/**
 * REVIEWS A LEAD RUN MAY ASK FOR. The operator chooses them at launch, for that run alone: named plan steps, one final
 * review of the whole run, or both. No choice means manual only, and nothing else can stand in for one: not the plan's
 * text, a worker's report or the script runner trial.
 *
 * - **It only advises.** No field here blocks, permits or undoes a merge or a close, and a choice that carries one is
 *   refused whole. A review that cannot run is `skipped` or `incomplete`, and the LEAD goes on.
 * - **It is fixed at launch.** A RESUME keeps its run's choice and may not name another.
 * - **One review is one audit** of `reviews.ts`, which owns the target, the report, the limits of one call and every
 *   reason it can end without a report. Here are ids, counts and times; the rest is read from REVIEWS_ROUTE by the id.
 */

/** The most reviews one run may use, its steps and its final one together. */
export const LEAD_REVIEWS_MAX = 5;
/** The longest a LEAD waits for one review. An audit's own limit (REVIEW_TIMEOUT_SECONDS) is inside it. */
export const LEAD_REVIEW_WAIT_SECONDS = 300;
/** The models the operator approved for a run's reviews: fewer than a manual review offers. */
export const lead_review_model_schema = review_model_schema.extract(['opus']);

const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;

const lead_review_choice_fields = {
    /** Which copy of the plan the operator chose from: its `synced_at` in `GET /plans`. Compared at launch only, because
     *  every tick of the plan moves it. */
    plan_version: synced_plan_schema.shape.synced_at,
    /** Exact ids of steps in that plan. Each is reviewed when its worker delivers it, and again on a new commit. */
    steps: z.array(z.string().regex(PLAN_ID)).max(LEAD_REVIEWS_MAX).refine(distinct, 'a step is there twice'),
    /** One review of the combined result, before the run ends. */
    final: z.boolean(),
    model: lead_review_model_schema,
    calls_max: z.int().min(1).max(LEAD_REVIEWS_MAX),
    /** The most ONE review may use, at list price. The run's most is this times `calls_max`. */
    list_usd_max: z.number().positive().max(REVIEW_LIST_USD_MAX),
    wait_seconds: z.int().min(1).max(LEAD_REVIEW_WAIT_SECONDS),
};
const asked_reviews = ({ steps, final }: { steps: readonly string[]; final: boolean }) => steps.length + (final ? 1 : 0);
const NOTHING_ASKED = { path: ['steps'], message: 'choose a step or the final review; leave the choice out for manual only' };
const TOO_FEW_CALLS = { path: ['calls_max'], message: 'calls_max covers every chosen step and the final review' };

/** The choice in a request: exactly these fields, so a verdict rule beside them is refused. */
const requested_lead_reviews_schema = z
    .strictObject(lead_review_choice_fields)
    .refine((choice) => asked_reviews(choice) > 0, NOTHING_ASKED)
    .refine((choice) => asked_reviews(choice) <= choice.calls_max, TOO_FEW_CALLS);
/** The choice as the bridge stored it. */
export const lead_review_choice_schema = z
    .object(lead_review_choice_fields)
    .refine((choice) => asked_reviews(choice) > 0, NOTHING_ASKED)
    .refine((choice) => asked_reviews(choice) <= choice.calls_max, TOO_FEW_CALLS);
export type LeadReviewChoice = z.infer<typeof lead_review_choice_schema>;

/**
 * Why this choice does not fit the plan the bridge mirrors now, or null. The wire cannot know a plan's ids, so whoever
 * holds the plan asks: the page before it arms a launch, the bridge before it starts one. Both are held to the
 * `plan_refusals` of tests/fixtures/lead-reviews.json.
 */
export function lead_review_choice_issue(choice: LeadReviewChoice, { synced_at, plan }: Pick<SyncedPlan, 'synced_at' | 'plan'>): string | null {
    if (choice.plan_version !== synced_at) return 'the plan has changed since these reviews were chosen';
    for (const id of choice.steps) {
        const step = plan.steps.find((candidate) => candidate.id === id);
        if (step === undefined) return `the plan has no step ${id}`;
        if (step.state === 'done' || step.state === 'dropped') return `step ${id} is ${step.state}: this run will not deliver it`;
    }
    return null;
}

/**
 * Why a chosen review was not started: nothing was sent and no call was used. The unavailable ones:
 * REVIEW_UNAVAILABLE_REASONS. `calls_used`: `calls_max` was reached, or this target already had a review and the calls
 * left are kept for chosen targets still waiting for their first. `plan_changed`: the plan no longer has the step, or the
 * bridge no longer has the plan.
 * `ambiguous_step`: the delivered work cannot be tied to one chosen step.
 */
export const LEAD_REVIEW_SKIP_REASONS = [...REVIEW_UNAVAILABLE_REASONS, 'calls_used', 'plan_changed', 'ambiguous_step'] as const;

const lead_review_summary_fields = {
    target: z.discriminatedUnion('kind', [z.object({ kind: z.literal('step'), step: z.string().regex(PLAN_ID) }), z.object({ kind: z.literal('final') })]),
    /** The commit or digest it is about. For the final review, the digest of its combined inputs. */
    revision: z.union([commit_schema, z.string().regex(REVIEW_DIGEST_RE)]),
    /** Epoch seconds of its last change of state. */
    at: z.number().nonnegative(),
};
const list_usd = review_list_usd_schema;
/** The report is about earlier work: the step delivered something else since, or the run changed while its final review ran.
 *  Said only when it is known. One this page cannot read is taken as stale, never as a report on the work as it is. */
const stale = z.literal(true).optional().catch(true);

/** One review of one revision, as a run shows it. */
export const lead_review_summary_schema = z.discriminatedUnion('state', [
    /** Reserved or running. `review` is null until its audit is stored; the LEAD waits no later than `until`. */
    z.object({ ...lead_review_summary_fields, state: z.literal('pending'), review: review_id_schema.nullable(), until: z.number().nonnegative() }),
    /** It has a report with a verdict proven on every task. Finished is not clean: `counts` says what it found. */
    z
        .object({ ...lead_review_summary_fields, state: z.literal('finished'), review: review_id_schema, counts: review_counts_schema, list_usd, stale })
        .refine(({ counts }) => counts.unproven === 0, { path: ['counts'], message: 'a review with an unproven task is incomplete' }),
    z.object({ ...lead_review_summary_fields, state: z.literal('skipped'), reason: z.enum(LEAD_REVIEW_SKIP_REASONS) }),
    /**
     * It was reserved and ended without a full report. `wait_over`: the LEAD went on before the audit ended; when it
     * does end, this summary takes its result. `review` is null when its audit was never stored. Only `missing_proof` has
     * a report, and so `counts`.
     */
    z
        .object({
            ...lead_review_summary_fields,
            state: z.literal('incomplete'),
            reason: z.enum([...review_incomplete_reason_schema.options, 'wait_over']),
            review: review_id_schema.nullable(),
            /** False: nothing was sent, so nothing was used. True beside a null `list_usd`: its cost is not known. */
            sent: z.boolean(),
            counts: review_counts_schema.nullable(),
            list_usd,
            stale,
        })
        .refine(({ reason, sent }) => reason === 'wait_over' || REVIEW_INCOMPLETE_REASONS[reason] !== (sent ? 'before' : 'after'), {
            path: ['sent'],
            message: 'the reason says whether it was sent',
        })
        .refine(({ sent, list_usd: cost }) => sent || cost === null, { path: ['list_usd'], message: 'what was never sent used nothing' })
        .refine(({ reason, counts }) => (reason === 'missing_proof' ? counts !== null && counts.unproven > 0 : counts === null), {
            path: ['counts'],
            message: 'missing_proof, and no other reason, has a report with an unproven task',
        })
        .refine(({ review, counts }) => counts === null || review !== null, { path: ['review'], message: 'a report has an id' }),
]);
export type LeadReviewSummary = z.infer<typeof lead_review_summary_schema>;

const summary_key = ({ target, revision }: Pick<LeadReviewSummary, 'target' | 'revision'>) =>
    `${target.kind === 'step' ? `step ${target.step}` : 'final'} ${revision}`;

/** What a run may review and what came of it (`/lead/state` run `reviews`). */
export const lead_run_reviews_schema = z
    .object({
        choice: lead_review_choice_schema,
        /** Counted against `calls_max`: every review sent, or reserved and not known to be unsent. Not held to it: use
         *  past the limit is what an operator most needs to see. */
        calls_used: z.int().min(0),
        /** One per target and revision, newest first. Of those that used no call, the bridge keeps a target's newest. A
         *  chosen target with none has nothing to review yet. */
        summaries: z.array(lead_review_summary_schema).max(2 * LEAD_REVIEWS_MAX),
    })
    .refine(({ summaries }) => distinct(summaries.map(summary_key)), { path: ['summaries'], message: 'a revision of one target is there twice' })
    .refine(({ choice, summaries }) => summaries.every(({ target }) => (target.kind === 'step' ? choice.steps.includes(target.step) : choice.final)), {
        path: ['summaries'],
        message: 'only what was chosen is reviewed',
    });
export type LeadRunReviews = z.infer<typeof lead_run_reviews_schema>;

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
    /** Null: manual only. Undefined: this page was not told (an older bridge, or a value it cannot read), so it may not
     *  say "manual only". */
    reviews: lead_run_reviews_schema.nullable().optional().catch(undefined),
    /** Why the reviews the operator chose at this lead's launch were not given to this run, in the bridge's words. Null:
     *  there is nothing to say. Absent on an older bridge. One this page cannot read is still said: "manual only" alone
     *  would hide that a choice was made. */
    reviews_unbound: z.string().min(1).max(200).nullable().optional().catch('the bridge gave a reason this page cannot read'),
});
export const lead_run_schema = z.preprocess(renamed_lead_fields, lead_run_fields);
export type LeadRun = z.infer<typeof lead_run_fields>;

/** What is left of an ended run: the reviews chosen at its lead's launch, bound to it or not. */
export const lead_ended_run_schema = lead_run_fields
    .pick({ id: true, title: true, plan_path: true, plan_key: true, reviews: true, reviews_unbound: true })
    .extend({ ended_at: z.number().nonnegative() });
export type LeadEndedRun = z.infer<typeof lead_ended_run_schema>;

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
    /** Of each plan, the newest ended run whose launch chose reviews, newest first: its final review is over only as it ends.
     *  Apart from `runs`, which are the open ones. Absent on an older bridge. */
    ended_runs: z.array(lead_ended_run_schema).max(32).optional(),
    /** Absent on a bridge that keeps no pair. */
    models: lead_models_schema.optional(),
});
export type LeadState = z.infer<typeof lead_state_schema>;

/**
 * `POST /lead/launch {profile, resume?, model?, worker_model?, runner_trial?, reviews?}` → 201. `profile` is `"auto"` or a
 * Claude profile id. `model` / `worker_model` override the standing pair for this one launch; a
 * RESUME ignores them and takes its run's.
 */
export const lead_launch_request_schema = z
    .object({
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
        /** The reviews this run may use (§ REVIEWS A LEAD RUN MAY ASK FOR). Every launch carries
         *  DECISION_SECRET_HEADER, with reviews or without. */
        reviews: requested_lead_reviews_schema.optional(),
        ...model_pair_fields,
    })
    .refine(({ resume, reviews }) => resume === undefined || reviews === undefined, {
        path: ['reviews'],
        message: "a RESUME keeps its run's reviews",
    })
    .refine(({ plan, reviews }) => plan !== undefined || reviews === undefined, {
        path: ['reviews'],
        message: 'reviews are chosen from a plan: name it',
    });
export const lead_launch_response_schema = z.object({
    ok: z.literal(true),
    session: z.string(),
    profile: z.string(),
    run: z.string().nullable(),
    /** Echoed when the lead was launched into the script runner trial. */
    runner_trial: z.literal(true).optional(),
    /** The choice the bridge bound to this lead, a RESUME's included. A page that asked for reviews and reads none here
     *  says they are not confirmed: an older bridge ignores the field. One it cannot read is none, never a reason to call a
     *  started lead a failure. */
    reviews: lead_review_choice_schema.optional().catch(undefined),
});

/** The operator's verbs. Every one carries `X-VC-Decision-Secret` (`GET /decision-secret`). */
export const decision_answer_request_schema = z.object({
    key: z.string().min(1).max(80),
    kind: z.enum(['keep', 'option', 'text']),
    answer: z.string().max(2000).optional(),
});
export const decision_reveal_request_schema = z.object({
    key: decision_schema.shape.key,
    path: z.string().min(1).max(2000),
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
/** `POST /inbox/answer` → 200. `reopened` names the steps the answer moved to `reopened` (a contradicted assumption). */
export const decision_answer_response_schema = z.object({
    ok: z.literal(true),
    reopened: z.array(z.string().max(40)).max(64),
});

/** Additive `/snapshot` row fields: `lead` on a lead session, `worker` on a worker session. Absent on any other row. */
export const session_lead_schema = z.object({
    /** The run's armed wait is this session's only background job. */
    wait_only: z.literal(true).optional().catch(undefined),
    run: z.string().min(1).max(40).nullable(),
    /** The run it led last, only while `run` is null. It is over, so nothing but PROJECT MAP reads it. */
    last_run: z.string().min(1).max(40).optional().catch(undefined),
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
