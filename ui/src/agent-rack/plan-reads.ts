/**
 * How a page asks the bridge for its plans: all of them whole, the light list, or one plan by its key.
 *
 * What each answer holds, what a `revision` is and why the page sends it back instead of the browser: owned by
 * `bridge/tldrack/plans.py` (§ the smaller answers) — see the note there. The wire: `schemas/src/plan.ts`.
 *
 * AN OLDER BRIDGE ignores the parameters and answers every question with every plan whole. A body with no `format` is that
 * answer, and each reader here takes what it was asked for out of it. A summary is never passed on as a plan.
 *
 * A read is null when the bridge did not answer, or answered what this page cannot read. That is never "no such plan":
 * `gone` is, and only a bridge that was asked for the key and knows it has none says so.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import {
    PLAN_DETAIL_FORMAT,
    PLAN_LIST_FORMAT,
    PLANS_MAX,
    plan_detail_schema,
    plan_list_schema,
    plan_revision_schema,
    plan_summary_schema,
    plans_unchanged_schema,
    synced_plan_schema,
    type PlanSummary,
    type PlansState,
    type SyncedPlan,
} from '@tldrack/schemas/plan.ts';
import { fetch_plugin_state } from './plugin-poller.ts';
import type { BaseUrl, FetchImpl } from './worktree-client.ts';

type Fields = Record<string, unknown>;
const fields = (body: unknown): Fields => (typeof body === 'object' && body !== null ? (body as Fields) : {});

/** The rows this page can read: one it cannot is dropped alone. */
function readable<T>(rows: unknown, schema: { safeParse: (row: unknown) => { success: true; data: T } | { success: false } }): T[] | null {
    if (!Array.isArray(rows)) return null;
    return rows.slice(0, PLANS_MAX).flatMap((row) => {
        const parsed = schema.safeParse(row);
        return parsed.success ? [parsed.data] : [];
    });
}

/** Every plan whole: `/plans`'s own body, or null when it is not one. */
export function parse_plans_state(body: unknown): PlansState | null {
    const { format, plans } = fields(body);
    const read = format === undefined ? readable(plans, synced_plan_schema) : null;
    return read && { plans: read };
}

/** The body's revision, or null: an older bridge gives none. */
function revision_of(body: unknown): string | null {
    const parsed = plan_revision_schema.safeParse(fields(body).revision);
    return parsed.success ? parsed.data : null;
}

/** Is this the short answer to `known`? One about another revision is no answer to it. */
function says_unchanged(body: unknown, known: string | null | undefined): known is string {
    const parsed = plans_unchanged_schema.safeParse(body);
    return parsed.success && parsed.data.revision === known;
}

function plans_path(asked: Record<string, string | null | undefined>): string {
    const query = new URLSearchParams(Object.entries(asked).filter((pair): pair is [string, string] => typeof pair[1] === 'string'));
    return query.size > 0 ? `/plans?${query.toString()}` : '/plans';
}

// ── every plan, whole ───────────────────────────────────────────────────────

/** One page's reads of every plan, whole. Each gives the last plans it was sent, or null when the bridge did not answer. */
export type PlansReader = (fetch_impl?: FetchImpl) => Promise<PlansState | null>;

/**
 * Reads that send megabytes only when a plan moved. While nothing did, the SAME object comes back, so a caller can tell by
 * identity that there is nothing to draw. Of two reads in flight at once, the one asked later wins, whichever lands last.
 */
export function create_plans_reader(base_url: BaseUrl): PlansReader {
    let held: { revision: string | null; state: PlansState } | null = null;
    let asked = 0;
    let landed = 0;
    return async (fetch_impl) => {
        const before = held;
        const turn = (asked += 1);
        const known = before?.revision;
        const read = await fetch_plugin_state(
            base_url,
            plans_path({ known }),
            (body) => {
                if (before && says_unchanged(body, known)) return before;
                const state = parse_plans_state(body);
                return state && { revision: revision_of(body), state };
            },
            fetch_impl
        );
        if (read === null) return null;
        if (turn < landed) return (held ?? read).state;
        landed = turn;
        held = read;
        return read.state;
    };
}

// ── the light list ──────────────────────────────────────────────────────────

/** A plan in a list. From an older bridge it has no revision, and may lack what that bridge does not say. */
export type PlanListRow = Omit<PlanSummary, 'revision' | 'directory' | 'completed_at'> &
    Pick<SyncedPlan, 'directory' | 'completed_at'> & { revision: string | null };

export type PlanListRead =
    | { kind: 'list'; revision: string; plans: PlanListRow[] }
    /** Nothing moved since `known`: keep what that read gave. */
    | { kind: 'unchanged' }
    /** An older bridge sent every plan whole: the same rows, and the plans, so none has to be asked for again. */
    | { kind: 'full'; plans: PlanListRow[]; state: PlansState };

function row_of({ plan, view, ...row }: SyncedPlan): PlanListRow {
    return { ...row, revision: null, title: plan.title, progress: view.progress };
}

export function parse_plan_list(body: unknown, known?: string | null): PlanListRead | null {
    const { format, plans } = fields(body);
    if (format === undefined) {
        const state = parse_plans_state(body);
        return state && { kind: 'full', plans: state.plans.map(row_of), state };
    }
    if (format !== PLAN_LIST_FORMAT) return null;
    if (says_unchanged(body, known)) return { kind: 'unchanged' };
    const head = plan_list_schema.omit({ plans: true }).safeParse(body);
    const rows = readable(plans, plan_summary_schema);
    return head.success && rows ? { kind: 'list', revision: head.data.revision, plans: rows } : null;
}

/** `known`: the revision of the list the caller holds. */
export function fetch_plan_list(base_url: BaseUrl, known?: string | null, fetch_impl?: FetchImpl): Promise<PlanListRead | null> {
    return fetch_plugin_state(base_url, plans_path({ list: '1', known }), (body) => parse_plan_list(body, known), fetch_impl);
}

// ── one plan ────────────────────────────────────────────────────────────────

export type PlanDetailRead =
    /** `revision` is this answer's own: it may be newer than the list's row that led here. Null from an older bridge. */
    | { kind: 'plan'; revision: string | null; plan: SyncedPlan }
    | { kind: 'unchanged' }
    /** The bridge has no such plan: the operator forgot it, or the mirror's cap did. */
    | { kind: 'gone' };

export function parse_plan_detail(body: unknown, key: string, known?: string | null): PlanDetailRead | null {
    const told = fields(body);
    if (told.format === undefined) {
        const state = parse_plans_state(body);
        const plan = state?.plans.find((candidate) => candidate.key === key);
        if (plan) return { kind: 'plan', revision: null, plan };
        // A row this page cannot read is there all the same.
        const listed = Array.isArray(told.plans) && told.plans.some((row) => fields(row).key === key);
        return state && !listed ? { kind: 'gone' } : null;
    }
    if (told.format !== PLAN_DETAIL_FORMAT || told.key !== key) return null;
    if (says_unchanged(body, known)) return { kind: 'unchanged' };
    const parsed = plan_detail_schema.safeParse(body);
    if (!parsed.success) return null;
    const { revision, plan } = parsed.data;
    if (plan === null) return { kind: 'gone' };
    return plan.key === key && revision !== null ? { kind: 'plan', revision, plan } : null;
}

/** `known`: the revision of the plan the caller holds. */
export function fetch_plan_detail(
    base_url: BaseUrl,
    key: string,
    known?: string | null,
    fetch_impl?: FetchImpl
): Promise<PlanDetailRead | null> {
    return fetch_plugin_state(base_url, plans_path({ key, known }), (body) => parse_plan_detail(body, key, known), fetch_impl);
}

/** Every plan in part, and the opened one whole. The others that the rack holds whole (`plan-poller.ts`) are not in it: no row
 *  draws them. A plan's row is a summary: it has no step, and is never passed on as a plan. */
export interface PlansInPart {
    plans: PlanListRow[];
    /** Null while no plan is opened, and until the opened one's body is here. */
    opened: SyncedPlan | null;
    /** The last read of the opened plan's body gave none. The next poll asks again. */
    opened_failed: boolean;
}

/** The plans in a rack payload. `opened` tells the two apart. */
export type RackPlans = PlansState | PlansInPart;

export function in_part(plans: RackPlans): plans is PlansInPart {
    return 'opened' in plans;
}
