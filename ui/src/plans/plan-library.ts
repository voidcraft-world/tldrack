/**
 * What the PLANS page holds of the bridge's plans: a light row for each, and the whole of the few it was asked to open.
 *
 * WHY. The page drew every plan's chart, so it was sent, checked and kept every plan whole, for a list that needs a title, a count
 * and a path. A row says those. A plan's steps are read when the operator opens them, or opens the reviews a new run may use, and
 * dropped when that is closed. How they are asked for and what an older bridge answers: owned by `agent-rack/plan-reads.ts` — see
 * the note there.
 *
 * WHICH BODY IS CURRENT. One that was asked for because of the row as it is now, or that says the row's own revision. A row that
 * moved asks again, and until that lands the body is `reading`: it may still be drawn, and nothing may be confirmed on it. An
 * answer for a row that has moved since, or for a plan nobody has open, is thrown away. One that did not come (`failed`) is asked
 * for again at the next `read`.
 *
 * THE LIST NEVER WAITS FOR A BODY. `on_change` is called as soon as the list is here and a body has to be read for it, so a
 * confirmation on the older steps is taken back then, and again when the bodies have come or failed.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import type { PlansState, SyncedPlan } from '@tldrack/schemas/plan.ts';
import { create_body_reader, fetch_plan_list, is_of_row, type PlanDetailRead, type PlanListRow } from '../agent-rack/plan-reads.ts';
import type { BaseUrl, FetchImpl } from '../agent-rack/worktree-client.ts';

export interface PlanBody {
    /** The last one read, or null before the first. While not `current` it is older than the list. */
    plan: SyncedPlan | null;
    /** What a confirmation is bound to. Null from an older bridge, whose plan has only its `synced_at`. */
    revision: string | null;
    state: 'current' | 'reading' | 'failed';
}

export interface PlanLibraryState {
    rows: readonly PlanListRow[];
    /** The opened ones that are in the list, by key. */
    bodies: ReadonlyMap<string, PlanBody>;
}

export interface PlanLibrary {
    /** Read the list, then every opened plan that moved. False: the bridge did not answer, and what is held stays. */
    read: () => Promise<boolean>;
    /** The plans that are open now. A new one is asked for at once. */
    open: (keys: ReadonlySet<string>) => void;
    /** Null before the first answer. */
    state: () => PlanLibraryState | null;
}

/** `row`: the revision of the row it was read for (`plan-reads.ts` `is_of_row`). */
interface Held {
    row: string | null;
    revision: string | null;
    plan: SyncedPlan | null;
    failed: boolean;
}

export function create_plan_library({
    base_url,
    on_change,
    fetch_impl,
}: {
    base_url: BaseUrl;
    on_change: () => void;
    fetch_impl?: FetchImpl;
}): PlanLibrary {
    let list: { revision: string | null; rows: PlanListRow[] } | null = null;
    /** Every plan, from a bridge that knows no smaller answer. */
    let full: PlansState | null = null;
    let opened: ReadonlySet<string> = new Set();
    const held = new Map<string, Held>();
    const body_reader = create_body_reader(base_url, fetch_impl);
    let asked = 0;
    let landed = 0;

    const row_of = (key: string): PlanListRow | undefined => list?.rows.find((row) => row.key === key);
    const is_current = (row: PlanListRow, body: Held | undefined): boolean => !!body?.plan && !body.failed && is_of_row(row, body);

    function take(row: PlanListRow, answer: PlanDetailRead | null): void {
        const before = held.get(row.key);
        if (answer?.kind === 'plan') held.set(row.key, { row: row.revision, revision: answer.revision, plan: answer.plan, failed: false });
        else if (answer?.kind === 'unchanged' && before?.plan) held.set(row.key, { ...before, row: row.revision, failed: false });
        else held.set(row.key, { row: row.revision, revision: before?.revision ?? null, plan: before?.plan ?? null, failed: true });
    }

    function read_body(row: PlanListRow): Promise<void> {
        const before = held.get(row.key);
        return body_reader(row, before?.plan ? before.revision : null, (answer) => {
            if (opened.has(row.key) && !full && row_of(row.key)?.revision === row.revision) take(row, answer);
        });
    }

    async function read_bodies(keys: Iterable<string>): Promise<void> {
        if (full) return;
        const rows = [...keys].flatMap((key) => row_of(key) ?? []).filter((row) => !is_current(row, held.get(row.key)));
        if (rows.length === 0) return;
        on_change();
        await Promise.all(rows.map(read_body));
        on_change();
    }

    return {
        read: async () => {
            const turn = (asked += 1);
            const answer = await fetch_plan_list(base_url, list?.revision, fetch_impl);
            if (answer === null) return false;
            // Of two reads at once the one asked later wins, whichever lands last.
            if (turn < landed) return true;
            landed = turn;
            if (answer.kind !== 'unchanged') {
                // The bridge was upgraded: what is open stays, as an older reading, until its own is here.
                if (answer.kind === 'list' && full)
                    for (const plan of full.plans)
                        if (opened.has(plan.key)) held.set(plan.key, { row: null, revision: null, plan, failed: false });
                full = answer.kind === 'full' ? answer.state : null;
                list = { revision: answer.kind === 'list' ? answer.revision : null, rows: answer.plans };
            }
            await read_bodies(opened);
            return true;
        },
        open: (keys) => {
            const fresh = [...keys].filter((key) => !opened.has(key));
            opened = new Set(keys);
            for (const key of held.keys()) if (!opened.has(key)) held.delete(key);
            void read_bodies(fresh);
        },
        state: () => {
            if (!list) return null;
            const bodies = new Map<string, PlanBody>();
            for (const row of list.rows) {
                if (!opened.has(row.key)) continue;
                const body = held.get(row.key);
                const whole = full?.plans.find((plan) => plan.key === row.key);
                if (whole) bodies.set(row.key, { plan: whole, revision: null, state: 'current' });
                else {
                    const state = is_current(row, body) ? 'current' : body?.failed ? 'failed' : 'reading';
                    bodies.set(row.key, { plan: body?.plan ?? null, revision: body?.revision ?? null, state });
                }
            }
            return { rows: list.rows, bodies };
        },
    };
}
