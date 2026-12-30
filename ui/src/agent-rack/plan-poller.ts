/**
 * What the rack holds of the bridge's plans: a light row for each, and whole the few that its live rows follow.
 *
 * WHY. A rack with a library of plans was sent every body when any of them moved, and read, compared and kept them all to draw
 * one card. A plan that no live row follows has no card on this page, so nobody asks for its body until one is opened.
 *
 * READ AHEAD. The click that opens a row also starts its terminal's page on this page's own main thread, so a body asked for by
 * the click is back in milliseconds and drawn long after. So the bodies are here before it: of the plans that live rows follow
 * (`followed`), `HELD_MAX` at most, the opened one first and then the most recently active. They are read one at a time while the
 * page is idle, each once for a revision that the list names. A body goes when no live row follows its plan, or more active ones
 * need its place. When there are more plans than places, who gets one is settled at each poll and not at each repaint: rows trade
 * places all the time.
 *
 * THE OPENED ONE WAITS FOR NOTHING. Its body is asked for at once when it is not here (`look`), whatever else is being read, and
 * a poll that finds it moved reads it before it says anything: the change is one repaint.
 *
 * WHICH BODY IS SHOWN. The opened plan's own, or none: until it is here the card has the plan's row (`RackPlans`), which says how
 * much is done and never what. While a newer revision is on its way the one before it stays. When that read fails it goes, because
 * the list has said that it is old, and so does the body of a plan that the bridge forgot. An answer about another revision than
 * the list names now is thrown away. How the reads are asked and what an older bridge answers: owned by `plan-reads.ts` — see
 * the note there.
 *
 * EVERY PLAN WHOLE is still a rack's plans: a host may send that in its payload, and an older bridge answers so. It is passed on
 * as it came, and nothing is asked for.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import type { PlansState, SyncedPlan } from '@tldrack/schemas/plan.ts';
import { fetch_plan_detail, fetch_plan_list, type PlanDetailRead, type PlanListRow } from './plan-reads.ts';
import { create_read_lane, poller_io, type PluginPoller, type PollerIoDeps } from './plugin-poller.ts';
import type { BaseUrl } from './worktree-client.ts';

const PLANS_POLL_MS = 4000;
/** Bodies held at most, the opened one among them. */
export const HELD_MAX = 8;
/** A page that is never idle still reads ahead, this long after it wanted to. */
const IDLE_WITHIN_MS = 1000;

/** Every plan in part, and the opened one whole. The others that are held whole are not in it: no row draws them. A plan's row is a summary: it has no step, and is never passed on as a plan. */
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
    /** The keys of the plans that live rows follow, the most recently active first. Null when that is not known now. */
    followed: (plans: RackPlans) => readonly string[] | null;
    /** Run this when the page has nothing better to do. Default: the browser's own idea of that, where it has one. */
    when_idle?: (run: () => void) => void;
    poll_interval_ms?: number;
}

export interface PlansPoller extends PluginPoller<RackPlans> {
    /** Another row may be the opened one, or follow another plan: the plan to show is asked for at once. Call it whenever what
     *  `opened` reads may have moved, then draw `state()`: what is there now is taken as drawn, and only the body that lands
     *  calls `on_change`. */
    look: () => void;
}

function browser_idle(run: () => void): void {
    if (typeof requestIdleCallback === 'function') requestIdleCallback(run, { timeout: IDLE_WITHIN_MS });
    else setTimeout(run, 0);
}

/** A body, and the row that it answers. Its own revision may be newer than that row's: the list then catches up with it. */
interface Held {
    row: string | null;
    revision: string | null;
    plan: SyncedPlan;
}

export function create_plans_poller(deps: PlansPollerDeps): PlansPoller {
    const { do_fetch, start_timer, stop_timer } = poller_io(deps);
    const when_idle = deps.when_idle ?? browser_idle;
    /** The last list, kept while the bridge does not answer: it may say that nothing moved since. */
    let list: { revision: string; rows: Map<string, PlanListRow> } | null = null;
    let full: PlansState | null = null;
    let reachable = false;
    let opened_key: string | null = null;
    /** The plans of live rows to hold, in the order to read them. */
    let ahead: readonly string[] = [];
    const held = new Map<string, Held>();
    /** The revision whose body did not come, by plan. Only a poll asks again, and only for the opened one. */
    const failed = new Map<string, string | null>();
    /** Reads on their way, by plan and revision, so a body wanted twice is asked for once. */
    const reads = new Map<string, Promise<void>>();
    let reading_ahead = false;
    /** Who follows which plan: the handoff rows, and which plan a row follows. Of an older bridge's answer, all of it. */
    let followed = '';
    /** `visible()` when the rack last drew. */
    let shown = '';

    const shown_body = (): Held | undefined => (opened_key === null ? undefined : held.get(opened_key));

    function state(): RackPlans | null {
        if (!reachable) return null;
        if (full) return full;
        if (!list) return null;
        const opened_failed = opened_key !== null && failed.has(opened_key);
        return { plans: [...list.rows.values()], opened: shown_body()?.plan ?? null, opened_failed };
    }

    /** What the rack can SEE, as `signature` in `plugin-poller.ts`. A plan that is not opened may move without a repaint: only
     *  who follows it shows. The opened one is told by its body, and by its row until that is here. */
    function visible(): string {
        if (!reachable) return '';
        const body = shown_body();
        const row = body ? `body ${body.revision ?? body.plan.synced_at}` : row_of(opened_key)?.revision;
        return [followed, opened_key, row, opened_key !== null && failed.has(opened_key)].join('\n');
    }

    function show(): void {
        const now = visible();
        if (now === shown) return;
        shown = now;
        deps.on_change();
    }

    function row_of(key: string | null): PlanListRow | undefined {
        return full || !reachable || key === null ? undefined : list?.rows.get(key);
    }

    /** The row of the plan `key` when its body is not here, or is older than the row. */
    function unread(key: string | null): PlanListRow | null {
        const row = row_of(key);
        const body = row && held.get(row.key);
        return row && !(body && (body.row === row.revision || body.revision === row.revision)) ? row : null;
    }

    const has_failed = (row: PlanListRow): boolean => failed.has(row.key) && failed.get(row.key) === row.revision;
    const is_wanted = (key: string): boolean => key === opened_key || ahead.includes(key);

    /** Take what `opened` says now. */
    function turn_to_opened(): void {
        const plans = state();
        if (!plans) return; // the bridge is away: which plan is opened is not known, and what is held may still be the one
        const key = deps.opened(plans);
        if (key === opened_key) return;
        if (key !== null) failed.delete(key); // the read ahead of it may have failed: opened, it is asked for again
        opened_key = key;
        drop_unwanted();
    }

    /** Settle which bodies to hold. */
    function turn_to_followed(): void {
        const plans = state();
        if (!plans) return;
        const live = full ? [] : deps.followed(plans);
        if (!live) return;
        const opened = live.filter((key) => key === opened_key);
        // An opened plan that no live row follows takes one of the places.
        const places = HELD_MAX - (opened_key !== null && opened.length === 0 ? 1 : 0);
        ahead = [...opened, ...live.filter((key) => key !== opened_key)].slice(0, places);
        drop_unwanted();
    }

    function drop_unwanted(): void {
        for (const key of [...held.keys(), ...failed.keys()]) {
            if (is_wanted(key) && row_of(key)) continue;
            held.delete(key);
            failed.delete(key);
        }
        // Opened since that was settled, a plan that no live row follows takes the place of the least active.
        if (opened_key !== null && !ahead.includes(opened_key) && ahead.length === HELD_MAX) {
            held.delete(ahead[HELD_MAX - 1]);
            ahead = ahead.slice(0, HELD_MAX - 1);
        }
    }

    function take(row: PlanListRow, before: Held | undefined, read: PlanDetailRead | null): void {
        failed.delete(row.key);
        if (read?.kind === 'plan') held.set(row.key, { row: row.revision, revision: read.revision, plan: read.plan });
        else if (read?.kind === 'unchanged' && before) held.set(row.key, { ...before, row: row.revision });
        else held.delete(row.key);
        if (read === null) failed.set(row.key, row.revision);
        // The plan went after the list was read. The next list says so too: a plan that goes moves its revision.
        if (read?.kind === 'gone') list?.rows.delete(row.key);
        drop_unwanted();
    }

    /** Ask for the body of `row`, unless it is on its way. Resolves once it was taken or thrown away. */
    function read_body(row: PlanListRow): Promise<void> {
        const id = `${row.key} ${row.revision}`;
        const on_its_way = reads.get(id);
        if (on_its_way) return on_its_way;
        const before = held.get(row.key);
        const read = fetch_plan_detail(deps.base_url, row.key, before?.revision, do_fetch)
            .then((answer) => {
                if (is_wanted(row.key) && unread(row.key)?.revision === row.revision) take(row, before, answer);
            })
            .finally(() => reads.delete(id));
        reads.set(id, read);
        return read;
    }

    /** Read the next body that is wanted and not here, once the page is idle, then the one after it. */
    function read_ahead(): void {
        const next = (): PlanListRow | undefined =>
            deps.wanted() ? (ahead.map(unread).find((row) => row !== null && !has_failed(row)) ?? undefined) : undefined;
        if (reading_ahead || !next()) return;
        reading_ahead = true;
        when_idle(() => {
            const row = next(); // what was wanted when this was asked for may be read, or no longer followed
            void Promise.resolve(row && read_body(row)).then(() => {
                reading_ahead = false;
                if (row) show();
                read_ahead();
            });
        });
    }

    async function read_list(): Promise<void> {
        const read = await fetch_plan_list(deps.base_url, list?.revision, do_fetch);
        reachable = read !== null;
        if (read?.kind === 'list') {
            [list, full] = [{ revision: read.revision, rows: new Map(read.plans.map((row) => [row.key, row])) }, null];
            // Sorted: the bridge lists the newest push first, and no row shows that order.
            followed = JSON.stringify(read.plans.map(({ key, followers }) => [key, ...[...followers].sort()].join()).sort());
        }
        if (read?.kind === 'full') {
            [list, full] = [null, read.state];
            followed = JSON.stringify(read.state);
        }
    }

    // One read at a time: owned by `plugin-poller.ts` `create_read_lane` — see the note there. A read here is the list and,
    // when the opened plan moved, its body. A body read between two polls is not on it: it is of a revision, not of now.
    const lane = create_read_lane<void>({
        read: async () => {
            await read_list();
            turn_to_opened();
            turn_to_followed();
            const row = unread(opened_key);
            if (row) await read_body(row);
        },
        show: () => {
            show();
            read_ahead();
        },
        wanted: deps.wanted,
    });
    let timer: ReturnType<typeof setInterval> | null = null;

    return {
        state,
        tick: lane.poll,
        refresh: lane.refresh,
        start: () => {
            if (timer !== null) return;
            void lane.poll();
            timer = start_timer(() => void lane.poll(), deps.poll_interval_ms ?? PLANS_POLL_MS);
        },
        stop: () => {
            if (timer !== null) stop_timer(timer);
            timer = null;
        },
        look: () => {
            turn_to_opened();
            shown = visible();
            const row = unread(opened_key);
            if (row && !has_failed(row) && deps.wanted()) void read_body(row).then(show);
            // While there is a place for each, a row that starts or stops following is taken at once.
            if (ahead.length < HELD_MAX - 1) turn_to_followed();
            read_ahead();
        },
    };
}
