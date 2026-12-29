/**
 * What the rack holds of the bridge's plans: a light row for each, and one plan whole, the one the opened row follows.
 *
 * WHY. A rack with a library of plans was sent every body when any of them moved, and read, compared and kept them all to draw
 * one card. A row that is closed has no card, so nobody asks for its plan's body.
 *
 * TWO READS. The list is polled (`?list=1`). The body is asked for (`?key=`) as soon as another plan is the opened one, and again
 * when the list says that plan moved. A poll reads both before it says anything, so a plan that moved is one repaint. How
 * they are asked and what an older bridge answers: owned by `plan-reads.ts` — see the note there.
 *
 * WHICH BODY IS SHOWN. One, and only while its plan is the opened one: another plan opened drops it, so no row ever shows the last
 * row's plan, and an answer that lands for a plan or a revision that is no longer wanted is thrown away. Until the body is there
 * the card has the plan's row (`RackPlans`), which says how much is done and never what. While a newer revision is on its way the
 * one before it stays; when that read fails it goes, because the list has said that it is old.
 *
 * EVERY PLAN WHOLE is still a rack's plans: a host may send that in its payload, and an older bridge answers so. It is passed on
 * as it came, and nothing is asked for.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import type { PlansState, SyncedPlan } from '@tldrack/schemas/plan.ts';
import { fetch_plan_detail, fetch_plan_list, type PlanDetailRead, type PlanListRow } from './plan-reads.ts';
import { create_plugin_poller, poller_io, type PluginPoller } from './plugin-poller.ts';
import type { BaseUrl, FetchImpl, PollerIoDeps } from './worktree-client.ts';

const PLANS_POLL_MS = 4000;

/** Every plan in part, and the opened one whole. A row is a summary: it has no step, and is never passed on as a plan. */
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

export interface PlansPollerDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    wanted: () => boolean;
    /** The key of the plan the opened row follows, or null (`plan-client.ts` `followed_key`). */
    opened: (plans: RackPlans) => string | null;
    poll_interval_ms?: number;
}

export interface PlansPoller extends PluginPoller<RackPlans> {
    /** Another row may be the opened one, or follow another plan: the plan to show is asked for at once. Call it whenever what
     *  `opened` reads may have moved, then draw `state()`: what is there now is taken as drawn, and only the body that lands
     *  calls `on_change`. */
    look: () => void;
}

/** A body, and the row that it answers. Its own revision may be newer than that row's: the list then catches up with it. */
interface Held {
    key: string;
    row: string | null;
    revision: string | null;
    plan: SyncedPlan;
}

export function create_plans_poller(deps: PlansPollerDeps): PlansPoller {
    const { do_fetch } = poller_io(deps);
    /** The last list, kept while the bridge does not answer: it may say that nothing moved since. */
    let list: { revision: string; rows: PlanListRow[] } | null = null;
    let full: PlansState | null = null;
    let reachable = false;
    let opened_key: string | null = null;
    let held: Held | null = null;
    /** The row whose body did not come. Only the next poll asks again: a repaint does not. */
    let failed: PlanListRow | null = null;
    /** Reads on their way, by plan and revision, so a row opened twice is asked for once. */
    const reads = new Map<string, Promise<void>>();
    /** Who follows which plan: the handoff rows, and which plan a row follows. Of an older bridge's answer, all of it. */
    let followed = '';
    /** `visible()` when the rack last drew. */
    let shown = '';

    function state(): RackPlans | null {
        if (!reachable) return null;
        if (full) return full;
        return list && { plans: list.rows, opened: held?.plan ?? null, opened_failed: failed !== null };
    }

    /** What the rack can SEE, as `signature` in `plugin-poller.ts`. A plan that nobody opened may move without a repaint: only
     *  who follows it shows. The opened one is told by its body, and by its row until that is here. */
    function visible(): string {
        if (!reachable) return '';
        const body = held && `body ${held.revision ?? held.plan.synced_at}`;
        const row = full ? '' : (body ?? list?.rows.find(({ key }) => key === opened_key)?.revision ?? '');
        return [followed, opened_key, row, failed !== null].join('\n');
    }

    function show(): void {
        const now = visible();
        if (now === shown) return;
        shown = now;
        deps.on_change();
    }

    /** Take what `opened` says now, and drop what is held of any other plan. */
    function turn_to_opened(): void {
        const plans = state();
        if (!plans) return; // the bridge is away: which plan is opened is not known, and what is held may still be the one
        opened_key = deps.opened(plans);
        if (held?.key !== opened_key) held = null;
        if (failed?.key !== opened_key) failed = null;
    }

    /** The row of the opened plan when its body is not here, or is older than the row. */
    function unread(): PlanListRow | null {
        const row = full || !reachable ? undefined : list?.rows.find(({ key }) => key === opened_key);
        return row && !(held && (held.row === row.revision || held.revision === row.revision)) ? row : null;
    }

    function take(row: PlanListRow, before: Held | null, read: PlanDetailRead | null): void {
        if (read?.kind === 'plan') held = { key: row.key, row: row.revision, revision: read.revision, plan: read.plan };
        else if (read?.kind === 'unchanged' && before) held = { ...before, row: row.revision };
        else held = null;
        failed = read === null ? row : null;
        // The plan went after the list was read. The next list says so too: a plan that goes moves its revision.
        if (read?.kind === 'gone' && list) list = { ...list, rows: list.rows.filter(({ key }) => key !== row.key) };
    }

    /** Ask for the body of `row`, unless it is on its way. Resolves once it was taken or thrown away. */
    function read_body(row: PlanListRow, fetch_impl: FetchImpl): Promise<void> {
        const id = `${row.key} ${row.revision}`;
        const on_its_way = reads.get(id);
        if (on_its_way) return on_its_way;
        const before = held;
        const read = fetch_plan_detail(deps.base_url, row.key, before?.revision, fetch_impl)
            .then((answer) => {
                const now = unread();
                if (now?.key === row.key && now.revision === row.revision) take(row, before, answer);
            })
            .finally(() => reads.delete(id));
        reads.set(id, read);
        return read;
    }

    async function read_list(fetch_impl: FetchImpl): Promise<void> {
        const read = await fetch_plan_list(deps.base_url, list?.revision, fetch_impl);
        reachable = read !== null;
        if (read?.kind === 'list') {
            [list, full] = [{ revision: read.revision, rows: read.plans }, null];
            // Sorted: the bridge lists the newest push first, and no row shows that order.
            followed = JSON.stringify(read.plans.map(({ key, followers }) => [key, ...[...followers].sort()].join()).sort());
        }
        if (read?.kind === 'full') {
            [list, full, held, failed] = [null, read.state, null, null];
            followed = JSON.stringify(read.state);
        }
    }

    // It keeps the time and one poll at a time. What is drawn is told by `show`, because a body also lands between two polls.
    const poller = create_plugin_poller<null>({
        ...deps,
        fetch: async (fetch_impl) => {
            await read_list(fetch_impl);
            turn_to_opened();
            const row = unread();
            if (row) await read_body(row, fetch_impl);
            show();
            return null;
        },
        signature: () => '',
        poll_interval_ms: deps.poll_interval_ms ?? PLANS_POLL_MS,
    });

    return {
        ...poller,
        state,
        look: () => {
            turn_to_opened();
            shown = visible();
            const row = unread();
            if (row && row !== failed && deps.wanted()) void read_body(row, do_fetch).then(show);
        },
    };
}
