/**
 * The rack's side of a tldrack plan: which plan an opened row follows, the PLAN card's model and the
 * operator's verbs.
 *
 * What a plan is, its rules and why its file owns its state: owned by
 * `bridge/tldrack/plan_doc.py` — see the note there. The bridge half is `bridge/tldrack/plans.py`
 * (the mirror) and `lead/plan_link.py` (a LEAD run and its plan); the wire is `schemas/src/plan.ts`.
 *
 * NOTHING HERE DOES THE PLAN'S ARITHMETIC. A step's wave and its status arrive worked out (`view`
 * on each plan), and which plan step a run step delivers arrives on the run step (`plan_step`). This
 * file only joins what the bridge said, so the card cannot disagree with the plan's own page.
 *
 * Which plans the rack holds, and which few of them whole: owned by `plan-poller.ts` — see the note there. How they
 * are asked for: `plan-reads.ts`.
 *
 * A poll, not a snapshot key, like `lead-client.ts`: `GET /plans` on an older bridge answers 404,
 * which grows no card.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import type { LeadRun, LeadState, LeadStep, SessionLead, SessionWorker } from '@tldrack/schemas/lead.ts';
import {
    PLAN_KEY,
    plan_ask_response_schema,
    type PlanAskRequest,
    type PlansState,
    type PlanStepStatus,
    type SyncedPlan,
} from '@tldrack/schemas/plan.ts';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import { run_progress } from './lead-client.ts';
import { MAY_HAVE_LANDED, press_fate } from './press-fate.ts';
import { in_part, type PlanListRow, type RackPlans } from './plan-reads.ts';
import type { BaseUrl, FetchImpl } from './worktree-client.ts';

export type { PlanAskRequest, PlansState, PlanStepStatus, SyncedPlan };

/** The hues a plan's models cycle through, in the order the plan lists its models (the page's `--m0`…). */
const PLAN_HUES = 8;
/** How many steps the card's NOW list names before it says how many more. */
const NOW_SHOWN = 8;

// ── the page of a plan ──────────────────────────────────────────────────────

/**
 * The plan's own page on the bridge (`GET /plan/page`), which serves it confined. `synced_at` rides
 * along so a frame showing an older push reloads when the plan moves; `step` opens at that step.
 */
export function plan_page_url(origin: string, plan: Pick<SyncedPlan, 'key' | 'synced_at'>, step?: string): string {
    const url = new URL('/plan/page', origin);
    url.search = new URLSearchParams({ plan: plan.key, at: String(Math.floor(plan.synced_at)) }).toString();
    if (step) url.hash = `step-${step.replace(/[^A-Za-z0-9]+/g, '-')}`;
    return url.href;
}

// ── the PLANS page's verbs ──────────────────────────────────────────────────

const VERB_TIMEOUT_MS = 8000;
/** 404 has one meaning on this bridge: it predates the route. */
const RESTART_BRIDGE = 'Restart the bridge to use this';

export type PlanAskResult =
    /** `started`: a new session has the request as its first prompt; else it sits in `session`'s input. */
    | { ok: true; session: string; text: string; started: boolean; profile: string | null; cwd: string | null }
    /** `text` is the request the bridge wrote, when it got that far: the page offers it to copy. */
    | { ok: false; error: string; text: string | null };

/**
 * NEW PLAN or IMPORT PLAN: ask the bridge to put its request in a session's input, with no Enter, or to start a
 * session with it as the first prompt. The words, and why only the second door sends: owned by
 * `bridge/tldrack/plan_ask.py` — see the note there.
 */
export async function post_plan_ask(
    base_url: BaseUrl,
    request: PlanAskRequest,
    fetch_impl: FetchImpl = (...args) => local_fetch(...args)
): Promise<PlanAskResult> {
    try {
        const response = await fetch_impl(base_url('/plan/ask'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(request),
            signal: AbortSignal.timeout(VERB_TIMEOUT_MS),
        });
        const parsed = plan_ask_response_schema.safeParse(await response.json().catch(() => null));
        const body = parsed.success ? parsed.data : null;
        // The route's own 404 (no such session) carries the line; a bridge that predates the route carries nothing.
        if (response.status === 404 && !body?.text) return { ok: false, error: RESTART_BRIDGE, text: null };
        if (response.ok && body?.ok && body.session && body.text) {
            return {
                ok: true,
                session: body.session,
                text: body.text,
                started: !!body.started,
                profile: body.profile ?? null,
                cwd: body.cwd ?? null,
            };
        }
        if (press_fate(response.status, !!body?.error) === 'refused') {
            return { ok: false, error: body?.error ?? `bridge responded ${response.status}`, text: body?.text ?? null };
        }
    } catch {
        // No answer is an unknown fate too.
    }
    return { ok: false, error: `${MAY_HAVE_LANDED}. Look for the session on the rack, or in its input, before you press again`, text: null };
}

/** `unknown`: nobody knows whether it landed (`press-fate.ts`). */
export type PlanVerbResult = { ok: boolean; error?: string; unknown?: true };

/** One press on a mirrored plan, named by its key. */
async function post_plan_verb(
    base_url: BaseUrl,
    path: string,
    request: { key: string; completed?: boolean },
    fetch_impl: FetchImpl = (...args) => local_fetch(...args)
): Promise<PlanVerbResult> {
    try {
        const response = await fetch_impl(base_url(path), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(request),
            signal: AbortSignal.timeout(VERB_TIMEOUT_MS),
        });
        const error = ((await response.json().catch(() => null)) as { error?: unknown } | null)?.error;
        const words = typeof error === 'string' ? error.slice(0, 200) : null;
        const fate = press_fate(response.status, words !== null);
        if (fate === 'landed') return { ok: true };
        if (fate === 'refused') return { ok: false, error: words ?? `bridge responded ${response.status}` };
    } catch {
        // No answer is an unknown fate too.
    }
    return { ok: false, unknown: true, error: MAY_HAVE_LANDED };
}

/** FORGET: drop a plan from the rack's list. Its file is not touched, and the next `tldrack plan` verb brings it back. */
export function post_plan_forget(base_url: BaseUrl, key: string, fetch_impl?: FetchImpl): Promise<PlanVerbResult> {
    return post_plan_verb(base_url, '/plan/forget', { key }, fetch_impl);
}

/** One MARK COMPLETE or REOPEN: the state asked for, never a toggle, so a press delivered twice lands on one answer. */
export interface PlanCompleteRequest {
    key: string;
    completed: boolean;
}

/** The `'plan_complete'` action's `value`, or null for anything else: it crossed a transport. */
export function parse_plan_complete(value: unknown): PlanCompleteRequest | null {
    if (typeof value !== 'string') return null;
    try {
        const { key, completed } = (JSON.parse(value) ?? {}) as { key?: unknown; completed?: unknown };
        return typeof key === 'string' && PLAN_KEY.test(key) && typeof completed === 'boolean' ? { key, completed } : null;
    } catch {
        return null;
    }
}

/** MARK COMPLETE and REOPEN: the operator's mark, kept by the bridge. Owned by `bridge/tldrack/plans.py` — see the note there. */
export function post_plan_complete(
    base_url: BaseUrl,
    { key, completed }: PlanCompleteRequest,
    fetch_impl?: FetchImpl
): Promise<PlanVerbResult> {
    return post_plan_verb(base_url, '/plan/complete', { key, completed }, fetch_impl);
}

/** Why a press did not land, or that nobody knows, for the page that sent it. */
export function plan_press_failure(press: 'forget' | PlanCompleteRequest, { error, unknown }: PlanVerbResult): string {
    const [button, undone] =
        press === 'forget'
            ? ['FORGET', 'Not forgotten']
            : press.completed
              ? ['MARK COMPLETE', 'Plan not marked complete']
              : ['REOPEN', 'Plan not reopened'];
    return unknown
        ? `${button}: ${MAY_HAVE_LANDED}. The list shows it once it is read again`
        : `${undone}: ${error ?? 'the bridge refused'}`;
}

/** What a rack payload owner hands `handle_plan_action`. */
export interface PlanActionDeps {
    base_url: BaseUrl;
    launch_notice: { show: (message: string) => void };
    /** Re-read `/plans`, so a press shows at once rather than a poll later. A read that left before the press is not enough
     *  (`plugin-poller.ts` `refresh`). */
    refresh_plans: () => void;
    fetch_impl?: FetchImpl;
}

/** `'plan_complete'`, for any rack payload owner. False for any other action, like `lead-client.ts::handle_lead_action`. */
export function handle_plan_action(action: string, value: unknown, deps: PlanActionDeps): boolean {
    if (action !== 'plan_complete') return false;
    const request = parse_plan_complete(value);
    if (request) {
        void post_plan_complete(deps.base_url, request, deps.fetch_impl).then((result) => {
            if (!result.ok) deps.launch_notice.show(plan_press_failure(request, result));
            deps.refresh_plans();
        });
    }
    return true;
}

// ── which plan a row follows ────────────────────────────────────────────────

/** What the card needs of an opened row. */
export interface PlanRow {
    lineage?: { id: string } | null;
    lead?: SessionLead | null;
    worker?: SessionWorker | null;
}

export interface FollowedPlan {
    /** The run the row leads or works in. Null for a session following a plan on its own. */
    run: LeadRun | null;
    /** The run step a worker row works. */
    own_step: string | null;
    /** The tldrack plan, or null when the run's document is not one, and while it is not here (`unread`). */
    plan: SyncedPlan | null;
    /** The plan's row in the list, while its body is not here. It is a summary: it draws the card's head and no step. */
    unread?: { row: PlanListRow; failed: boolean } | null;
    /** With no run on the plan, the ended one whose reviews to show (`ended_reviews`). */
    reviewed?: ReviewedRun | null;
}

/** An ended run's reports stay on its plan until another run is on it. The bridge sends the newest first. */
export function ended_reviews(lead: LeadState | null | undefined, plan_key: string): ReviewedRun | null {
    if (lead?.runs.some((run) => run.state === 'open' && run.plan_key === plan_key)) return null;
    return lead?.ended_runs?.find((run) => run.plan_key === plan_key) ?? null;
}

/** The run an opened row leads or works in, or null. */
function run_of_row(lead: LeadState | null | undefined, row: PlanRow): LeadRun | null {
    const id = row.lead?.run ?? row.worker?.run ?? null;
    return id ? (lead?.runs.find((candidate) => candidate.id === id) ?? null) : null;
}

/**
 * The key of the plan an opened row follows, when the bridge has it: a LEAD and its workers follow their run's plan
 * (`run.plan_key`); any other session the plan it last pushed (its lineage id in `followers`).
 */
export function followed_key(plans: RackPlans | null | undefined, lead: LeadState | null | undefined, row: PlanRow): string | null {
    const rows: readonly Pick<PlanListRow, 'key' | 'followers'>[] = plans?.plans ?? [];
    const run = run_of_row(lead, row);
    const lineage = row.lineage?.id;
    if (run) return rows.find(({ key }) => key === run.plan_key)?.key ?? null;
    return lineage ? (rows.find(({ followers }) => followers.includes(lineage))?.key ?? null) : null;
}

/** The keys of the plans that the live rows follow, each once, by the row that reported last. */
export function followed_by_live(
    plans: RackPlans,
    lead: LeadState | null | undefined,
    rows: readonly (PlanRow & { live?: boolean; age_seconds: number | null })[]
): string[] {
    const live = rows.filter((row) => row.live !== false);
    const age = (row: { age_seconds: number | null }): number => row.age_seconds ?? Number.MAX_VALUE;
    live.sort((a, b) => age(a) - age(b));
    return [...new Set(live.map((row) => followed_key(plans, lead, row)))].filter((key) => key !== null);
}

/** What an opened row follows. Null for a row in no run that follows no plan. */
export function followed_plan(plans: RackPlans | null | undefined, lead: LeadState | null | undefined, row: PlanRow): FollowedPlan | null {
    const run = run_of_row(lead, row);
    const key = followed_key(plans, lead, row);
    if (!run && key === null) return null;
    const followed: FollowedPlan = { run, own_step: run ? (row.worker?.step ?? null) : null, plan: null };
    if (!run && key !== null) followed.reviewed = ended_reviews(lead, key);
    if (!plans || key === null) return followed;
    if (!in_part(plans)) return { ...followed, plan: plans.plans.find((plan) => plan.key === key) ?? null };
    // The body of another plan is never this one's: a payload may be older than the row that is opened now.
    if (plans.opened?.key === key) return { ...followed, plan: plans.opened };
    const listed = plans.plans.find((plan) => plan.key === key);
    return { ...followed, unread: listed ? { row: listed, failed: plans.opened_failed } : null };
}

// ── the card ────────────────────────────────────────────────────────────────

/** A run step as the card shows it: who is on it and what the PR says. */
export interface CardRunStep {
    step_id: string;
    title: string;
    state: LeadStep['state'];
    parked: boolean;
    worker_session: string | null;
    pr_url: string | null;
    ci: LeadStep['ci'];
    /** The opened row is this step's worker. */
    own: boolean;
}

/** What `lead-review-view.ts` reads of a run. */
export type ReviewedRun = Pick<LeadRun, 'id' | 'reviews' | 'reviews_unbound'>;

export interface CardStep {
    id: string;
    title: string;
    model: string;
    /** Index into the plan's model hues, `0` to `PLAN_HUES - 1`. */
    hue: number;
    wave: number;
    status: PlanStepStatus;
    gate: boolean;
    /** Who holds it, or its proof: one short line for the tooltip and the NOW list. */
    note: string;
    run: CardRunStep | null;
    /** Where its newest review is, in two words; null while it has none. What it says is on the card (`PlanReviews.vue`). */
    review: string | null;
}

interface CardPhase {
    id: string;
    title: string;
    /** The phase's steps, one list per wave, `waves` long: a wave the phase has no step in is empty. */
    waves: CardStep[][];
}

export interface PlanCardModel {
    kind: 'plan';
    plan: SyncedPlan;
    title: string;
    done: number;
    owed: number;
    /** Every step in file order: the bar's segments. */
    steps: CardStep[];
    waves: number;
    phases: CardPhase[];
    /** What is moving: every step being worked, then what is ready. */
    now: CardStep[];
    /** Steps `now` left out. */
    more: number;
    run: { id: string; title: string; closed: number; total: number } | null;
    /** The run whose reviews the card shows (`PlanReviews.vue`); null when there is none. */
    reviewed: ReviewedRun | null;
    /** Epoch seconds of the operator's MARK COMPLETE, or null. */
    completed_at: number | null;
    /** What the card's button asks for: true MARK COMPLETE, false REOPEN. Null draws none: a bridge that keeps no
     *  mark, or a plan whose every step is done already. */
    offers_completed: boolean | null;
}

/** Every step the plan owes is done. */
export function steps_done({ view: { progress } }: { view: Pick<SyncedPlan['view'], 'progress'> }): boolean {
    return progress.owed > 0 && progress.done >= progress.owed;
}

/** The head of a plan's card, from the plan or from its row in the list: they say the same. */
type PlanHead = Pick<PlanCardModel, 'title' | 'done' | 'owed' | 'run' | 'reviewed' | 'completed_at' | 'offers_completed'>;

/** The opened row's plan while its body is on its way: the head, and no step. Never a `PlanCardModel` with an empty chart, which
 *  would say that the plan has none. */
export interface UnreadCardModel extends PlanHead {
    kind: 'unread';
    plan: Pick<SyncedPlan, 'key' | 'path' | 'synced_at' | 'has_page'>;
    /** The last read gave no body. The rack asks again on its own. */
    failed: boolean;
}

/** A LEAD whose document is not a tldrack plan: the run's own steps, and how to get the chart. */
export interface RunCardModel {
    kind: 'run';
    run: { id: string; title: string; closed: number; total: number; plan_path: string | null };
    steps: CardRunStep[];
    reviewed: ReviewedRun;
}

export type PlanCard = PlanCardModel | UnreadCardModel | RunCardModel;

function card_run_step(step: LeadStep, own_step: string | null): CardRunStep {
    return {
        step_id: step.step_id,
        title: step.title,
        state: step.state,
        parked: step.parked,
        worker_session: step.worker_session,
        pr_url: step.pr_url,
        ci: step.ci,
        own: step.step_id === own_step,
    };
}

/** The bridge keeps a target's summaries newest first. */
function newest_review(run: ReviewedRun | null, step: string): string | null {
    const newest = run?.reviews?.summaries.find(({ target }) => target.kind === 'step' && target.step === step);
    if (!newest) return null;
    if ('stale' in newest && newest.stale) return 'about earlier work';
    return newest.state === 'finished' && newest.counts.defects > 0 ? 'found defects' : newest.state;
}

function plan_head(
    { title, progress, completed_at }: Pick<PlanListRow, 'title' | 'progress' | 'completed_at'>,
    { run, reviewed }: FollowedPlan
): PlanHead {
    const of_run = run && run_progress(run);
    const marked = (completed_at ?? null) !== null;
    return {
        title,
        done: progress.done,
        owed: progress.owed,
        run: run && of_run ? { id: run.id, title: run.title, closed: of_run.closed, total: of_run.total } : null,
        reviewed: reviewed ?? run,
        completed_at: completed_at ?? null,
        offers_completed: marked ? false : completed_at === undefined || steps_done({ view: { progress } }) ? null : true,
    };
}

/** The opened row's card, or null for a row that follows nothing. */
export function plan_card(followed: FollowedPlan | null): PlanCard | null {
    if (!followed) return null;
    const { run, own_step, plan, unread } = followed;
    if (!plan && unread) {
        const { key, path, synced_at, has_page } = unread.row;
        return { kind: 'unread', plan: { key, path, synced_at, has_page }, failed: unread.failed, ...plan_head(unread.row, followed) };
    }
    if (!plan) {
        if (!run) return null;
        const progress = run_progress(run);
        return {
            kind: 'run',
            run: { id: run.id, title: run.title, closed: progress.closed, total: progress.total, plan_path: run.plan_path },
            steps: run.steps.map((step) => card_run_step(step, own_step)),
            reviewed: run,
        };
    }
    const head = plan_head({ title: plan.plan.title, progress: plan.view.progress, completed_at: plan.completed_at }, followed);
    const hue_of = new Map(plan.plan.models.map((model, index) => [model.id, index % PLAN_HUES]));
    const label_of = new Map(plan.plan.models.map((model) => [model.id, model.label || model.id]));
    // The run step that delivers each plan step; a finished one loses to one still in flight.
    const run_of = new Map<string, LeadStep>();
    for (const step of run?.steps ?? []) {
        if (!step.plan_step) continue;
        const held = run_of.get(step.plan_step);
        if (!held || held.state === 'closed' || held.state === 'abandoned') run_of.set(step.plan_step, step);
    }
    const steps: CardStep[] = plan.plan.steps.map((step) => {
        const delivered = run_of.get(step.id);
        const note = step.state === 'done' ? [step.done?.at, step.done?.note].filter(Boolean).join(' · ') : (step.claim?.by ?? '');
        return {
            id: step.id,
            title: step.title,
            model: label_of.get(step.model) ?? step.model,
            hue: hue_of.get(step.model) ?? 0,
            wave: plan.view.wave[step.id] ?? 1,
            status: plan.view.status[step.id] ?? 'waiting',
            gate: step.gate === 'operator',
            note,
            run: delivered ? card_run_step(delivered, own_step) : null,
            review: newest_review(head.reviewed, step.id),
        };
    });
    const waves = Math.max(1, ...steps.map((step) => step.wave));
    const phases: CardPhase[] = plan.plan.phases.flatMap((phase) => {
        const mine = steps.filter((_, index) => plan.plan.steps[index].phase === phase.id);
        if (mine.length === 0) return [];
        return [
            {
                id: phase.id,
                title: phase.title,
                waves: Array.from({ length: waves }, (_, index) => mine.filter((step) => step.wave === index + 1)),
            },
        ];
    });
    // What is moving, the opened worker's own step first; then what could start.
    const moving = steps.filter(
        (step) =>
            step.status === 'doing' || (step.run && step.run.state !== 'closed' && step.run.state !== 'abandoned' && step.status !== 'done')
    );
    // Nothing is left to start on a plan the operator called complete; work still moving on it is shown.
    const ready = head.completed_at !== null ? [] : steps.filter((step) => step.status === 'ready' && !moving.includes(step));
    const ordered = [...moving.filter((step) => step.run?.own), ...moving.filter((step) => !step.run?.own), ...ready];
    return {
        kind: 'plan',
        plan,
        ...head,
        steps,
        waves,
        phases,
        now: ordered.slice(0, NOW_SHOWN),
        more: Math.max(0, ordered.length - NOW_SHOWN),
    };
}

export const STATUS_MARKS: Readonly<Record<PlanStepStatus, string>> = { done: '✓', doing: '◐', ready: '▶', waiting: '·', dropped: '✕' };

/** One step in words, for a chip's tooltip. */
export function step_tooltip(step: CardStep): string {
    const run = step.run ? `${step.run.step_id} ${step.run.state}${step.run.parked ? ' (parked)' : ''}` : '';
    return [
        `${step.id} · ${step.title}`,
        step.model,
        `wave ${step.wave}`,
        step.gate ? 'with the operator' : '',
        step.status,
        step.note,
        run,
        step.review ? `review: ${step.review}` : '',
    ]
        .filter(Boolean)
        .join(' · ');
}

/** `owner/repo#12` out of a pull request's URL, or the URL's last path part. */
export function pr_label(url: string): string {
    const match = /\/pull\/(\d+)/.exec(url);
    return match ? `PR #${match[1]}` : (url.split('/').filter(Boolean).pop() ?? url);
}
