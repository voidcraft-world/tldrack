/**
 * Everything the PLANS page reads on its own: the plans, the runs, the sessions with the launch profiles, and the runner's switch.
 *
 * EACH READ STANDS ALONE. The list is drawn as soon as it is here, whatever the others do. Each of them has a lane of its own
 * (`plugin-poller.ts` `create_read_lane`), so an older answer never lands on a newer one, and one that did not come leaves what was
 * there: a bridge that is late says nothing about a run.
 *
 * NOT READ IS NOT "NONE". Until `/lead/state` has answered, no plan is known to be without a coordinator, so the page may not
 * offer to start one (`run_known`). The same holds for a plan that is new in the list: the answer about the runs may be older than
 * the plan is, so the runs are read again, and until then that plan's run is not known. One that was forgotten and pushed again is new
 * too: the bridge ties a run to a plan only while it has that plan, so an answer from in between names none. `sessions`, `profiles` and `runner_on` are
 * undefined until they were read. A bridge without the route (a 404) has answered: it has none.
 *
 * ONE STREAM. `rack-ingestor.ts` is the rack's own loop over `/snapshot` and `/events`, and the page runs one: it brings the
 * sessions, the hints of what changed, and the counts that find a hint that got lost. A hint reads its own route at once. The list's
 * timer rests while that loop vouches for the plans. A page that nobody looks at reads nothing and holds no stream, because a
 * browser opens only a few connections to one address and its tabs share them. Looked at again, it reads everything.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import { read_feature_switch } from '../agent-rack/feature-switch.ts';
import { SCRIPT_RUNNER_FEATURE } from '../agent-rack/launch-fork.ts';
import { fetch_lead_state, lead_signature, type LeadState } from '../agent-rack/lead-client.ts';
import type { PlanListRow } from '../agent-rack/plan-reads.ts';
import { create_read_lane, fetch_or_absent, poller_io, type PollerIoDeps } from '../agent-rack/plugin-poller.ts';
import type { BaseUrl } from '../agent-rack/worktree-client.ts';
import { TERMINAL_STATUS_FLAGS } from '../config/terminal-status-flags.ts';
import { create_rack_ingestor } from '../engine/terminal/rack-ingestor.ts';
import type { PortSnapshot } from '../engine/terminal/terminal-status-logic.ts';
import { create_plan_library, type PlanLibraryState } from './plan-library.ts';
import type { PlanSessionRow, RunAsProfile } from './plans-model.ts';

const POLL_MS = 4000;

export interface PlansView {
    /** Null before the first answer. */
    plans: PlanLibraryState | null;
    /** False once the bridge did not answer with its plans. */
    reachable: boolean;
    /** The last answer; null too from a bridge that has no runs, and before the first (`run_known`). */
    lead: LeadState | null;
    /** Is it known which run, if any, is on this plan? */
    run_known: (key: string) => boolean;
    sessions: PlanSessionRow[] | undefined;
    profiles: RunAsProfile[] | undefined;
    runner_on: boolean | undefined;
    /** Epoch seconds, moved on by the poll. */
    now: number;
}

/** The page the feed is on: `document`, or a test's own. */
export interface PageVisibility {
    readonly hidden: boolean;
    addEventListener: (type: 'visibilitychange', listener: () => void) => void;
    removeEventListener: (type: 'visibilitychange', listener: () => void) => void;
}

export interface PlansFeedDeps extends PollerIoDeps {
    base_url: BaseUrl;
    /** What `view` says is another thing now. */
    on_change: () => void;
    page: PageVisibility;
    event_source?: (url: string) => EventSource | null;
}

export interface PlansFeed {
    view: () => PlansView;
    /** The plans whose steps are needed (`plan-library.ts`). */
    open: (keys: ReadonlySet<string>) => void;
    /** The page did something: read what it may have changed. */
    refresh: () => void;
    start: () => void;
    stop: () => void;
}

/** What the page draws of a session. A pushed snapshot that moves none of it is no repaint. */
function session_row({ session, state, auto_name, model, lineage, lead, worker }: PlanSessionRow): PlanSessionRow {
    return { session, state, auto_name, model, lineage, lead, worker };
}

export function create_plans_feed(deps: PlansFeedDeps): PlansFeed {
    const { base_url, page } = deps;
    const { do_fetch, start_timer, stop_timer } = poller_io(deps);
    const wanted = (): boolean => !page.hidden;

    let stopped = false;
    let now = Date.now() / 1000;
    let sessions: PlanSessionRow[] | undefined;
    let profiles: RunAsProfile[] | undefined;
    let seen = '';
    let runner_on: boolean | undefined;
    let lead: LeadState | null | undefined;
    /** The plans that were in the list when the last answer about the runs was asked for, and are in it since. Null: there was no list yet. */
    let covered: Set<string> | null = null;
    /** The same of the read that is out. */
    let asked: Set<string> | null = null;
    /** The plans of the first list, the same way. The page asked for it and for the runs in one go. */
    let first: Set<string> | null = null;
    let rows: ReadonlyMap<string, PlanListRow> | undefined;
    /** The list that `rows` is of. */
    let taken: readonly PlanListRow[] | undefined;

    function changed(): void {
        if (!stopped) deps.on_change();
    }

    function run_known(key: string): boolean {
        if (lead === undefined || !(covered ?? first)?.has(key)) return false;
        // A run at this plan's path that is on no plan: the answer is from while the plan was gone.
        const path = rows?.get(key)?.path;
        return !lead?.runs.some((run) => run.state === 'open' && !run.plan_key && run.plan_path === path);
    }

    /** The list moved. What is not in it now was not covered, also once it is back. */
    function take_rows(listed: readonly PlanListRow[]): void {
        taken = listed;
        rows = new Map(listed.map((row) => [row.key, row]));
        const keys = new Set(rows.keys());
        first ??= keys;
        for (const plans of [covered, asked, first]) {
            if (plans) for (const key of plans) if (!keys.has(key)) plans.delete(key);
        }
        if (lead !== undefined && listed.some(({ key }) => !run_known(key))) void runs.refresh();
    }

    const runs = create_read_lane({
        read: async () => {
            const listed = (asked = rows ? new Set(rows.keys()) : null);
            return { listed, said: await fetch_or_absent((asking) => fetch_lead_state(base_url, asking), do_fetch) };
        },
        show: ({ listed, said }) => {
            if (said === undefined) return;
            const news =
                lead === undefined ||
                lead_signature(said) !== lead_signature(lead) ||
                [...(rows?.keys() ?? [])].some((key) => !run_known(key));
            lead = said;
            covered = listed;
            if (news) changed();
        },
        wanted,
    });

    const library = create_plan_library({
        base_url,
        fetch_impl: do_fetch,
        wanted,
        told_of_changes: () => rack.vouches('plans'),
        on_change: () => {
            const listed = library.state()?.rows;
            if (listed && listed !== taken) take_rows(listed);
            changed();
        },
    });

    const runner = create_read_lane({
        read: () => fetch_or_absent((asking) => read_feature_switch(base_url, SCRIPT_RUNNER_FEATURE, asking), do_fetch),
        show: (said) => {
            const next = said === undefined ? runner_on : said === true;
            if (next === runner_on) return;
            runner_on = next;
            changed();
        },
        wanted,
    });

    function take_snapshot(snapshot: PortSnapshot): void {
        let news = false;
        if (snapshot.reachable) {
            const next = snapshot.sessions.map(session_row);
            const key = JSON.stringify([next, snapshot.profiles]);
            news = sessions === undefined || key !== seen;
            if (news) [sessions, profiles, seen] = [next, snapshot.profiles ?? [], key];
        }
        // How long ago a plan was pushed is told by the clock alone. Pushes come faster than it needs to move.
        const clock = Date.now() / 1000;
        if (clock - now >= POLL_MS / 1000) [now, news] = [clock, true];
        if (news) changed();
    }

    const hinted: Record<string, { refresh: () => Promise<void> } | undefined> = { plans: library, lead: runs };
    const rack = create_rack_ingestor({
        base_url,
        flags: () => ({ ...TERMINAL_STATUS_FLAGS, poll_interval_ms: POLL_MS }),
        is_watching: () => false,
        tracked_sessions: () => [],
        allow_legacy_fallback: false,
        // No `confirm_turn_ends`: `session_row` takes the bridge's own `state`, never `display`.
        on_snapshot: take_snapshot,
        on_changed: (domain) => void hinted[domain]?.refresh(),
        fetch_impl: do_fetch as typeof fetch,
        event_source: deps.event_source,
        set_interval: deps.set_interval,
        clear_interval: deps.clear_interval,
    });

    /** Shown again, or not any more. */
    function on_visibility(): void {
        if (page.hidden) {
            rack.stop();
            return;
        }
        void library.refresh();
        void runs.refresh();
        void runner.refresh();
        rack.start_polling();
        void rack.tick(); // for a page that never said it was hidden: its poll was not stopped, so it did not begin with a read
    }

    let timer: ReturnType<typeof setInterval> | null = null;
    return {
        view: () => ({
            plans: library.state(),
            reachable: library.reachable(),
            lead: lead ?? null,
            run_known,
            sessions,
            profiles,
            runner_on,
            now,
        }),
        open: library.open,
        refresh: () => {
            void library.demand();
            void runs.demand();
            void rack.tick();
        },
        start: () => {
            // Also on a page that opens in the background: it is there when it is looked at.
            void library.demand();
            void runs.demand();
            void runner.demand();
            if (page.hidden) void rack.tick();
            else rack.start_polling();
            timer = start_timer(() => {
                void library.poll();
                void runs.poll();
                void runner.poll();
            }, POLL_MS);
            page.addEventListener('visibilitychange', on_visibility);
        },
        stop: () => {
            stopped = true;
            page.removeEventListener('visibilitychange', on_visibility);
            if (timer !== null) stop_timer(timer);
            rack.stop();
        },
    };
}
