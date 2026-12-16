/**
 * Branch Harbor — the ONE poller behind every harbor surface, and the ONE door
 * for its write actions.
 *
 * Shape: a ref-counted `subscribe` that replays the last feed, an in-flight
 * guard per route and a subscriber-aware `reset`, crossed with
 * `agent-rack/worktree-client.ts::create_worktree_poller` (an adaptive cadence
 * whose timer is re-armed ONLY on a cadence change, and a serialized-change
 * compare so an unchanged poll emits nothing).
 *
 * Two POLLED routes, two timers:
 *
 * - `/plugin/worktree/branches` at `HARBOR_FLAGS.poll_busy_ms` while
 *   `has_active_harbor_job` (warming, a fetch, a create) or a CLEANUP walk is
 *   running, else `poll_idle_ms`;
 * - `/plugin/coordinator/live` at `live_poll_ms`, flat — the route is a glob of
 *   ~20 small files and never does work.
 *
 * And one PULLED read with no timer at all: `changes()`, which walks a whole
 * working tree and is wanted only while someone has the CHANGES block open.
 * It never enters the feed, so none of the signature machinery below applies
 * to it.
 *
 * ── What "changed" means ───────────────────────────────────────────────────
 * `generated_at` and `age_seconds` tick on every poll by construction, so the
 * branches document is compared under a STABLE serialization that strips both
 * (`stable_branches_signature`). The surface then compares `harbor_signature`
 * (`harbor-logic.ts`) on top, which also drops agent ages — two layers, each cheap, so a poll that
 * changed nothing rebuilds nothing. The freshest document is still kept on the
 * feed silently (`get_feed()` never lies about age); it is only the EMIT that
 * is gated.
 *
 * ── Degradation ────────────────────────────────────────────────────────────
 * A null document (bridge down, plugin absent, timeout) keeps the last one and
 * flips `reachable` false — never blank a harbor the operator is reading. A
 * surface uses reachability for its first draw and its STALE tag.
 *
 * ── Ownership ──────────────────────────────────────────────────────────────
 * There is no module singleton. Whoever owns the rack's transport creates the
 * service and hands it the bridge's `base_url` and `fetch_impl` — both
 * required, so nothing here knows a port or picks a fetch.
 *
 * Alias-free and dep-injected so bare `node --test` drives it with a fake
 * fetch and fake timers (`tests/unit/harbor-service.test.ts`).
 */

import { HARBOR_FLAGS } from '../../config/harbor-flags.ts';
import {
    adopt_worktree as post_adopt,
    catch_up_branch as post_catch_up,
    create_worktree,
    delete_branch as post_delete_branch,
    forget_archived as post_forget_archived,
    restore_branch as post_restore_branch,
    scuttle_remote as post_scuttle_remote,
    fetch_branches,
    has_active_harbor_job,
    open_pr as post_open_pr,
    prune_worktrees as post_prune_worktrees,
    remove_landed_worktree as post_remove_landed_worktree,
    fetch_adopt_plan,
    fetch_worktree_changes,
    remove_worktree as post_remove_worktree,
    start_brief as post_start_brief,
    start_fetch as post_start_fetch,
    type ActionResult,
    type BaseUrl,
    type FetchImpl,
    type AdoptPlan,
    type HarborState,
    type WorktreeChanges,
} from '../../agent-rack/worktree-client.ts';
import { fetch_live_agents, type LiveAgent } from './live-agents-client.ts';
import type { CleanupStep, HarborActionOutcome, HarborPlanProgress, HarborStepOutcome, ScuttleStep } from './harbor-types.ts';

export interface HarborFeed {
    /** The last `/branches` document, kept across an outage. Null until one lands. */
    branches: HarborState | null;
    /** `/live` rows; null = the coordinator plugin is absent (tmux is the only agent source). */
    agents: LiveAgent[] | null;
    reachable: boolean;
    /** `inject_fake` is holding the document — polling is frozen. */
    faked: boolean;
}

export type HarborFeedCallback = (feed: HarborFeed) => void;

/** The cadence knobs the service reads at call time, so a console tweak lands on the next tick. */
export interface HarborCadence {
    poll_idle_ms: number;
    poll_busy_ms: number;
    live_poll_ms: number;
}

export interface HarborServiceDeps {
    /** The bridge status port's URL builder; the transport's owner supplies it. */
    base_url: BaseUrl;
    /** The transport's fetch (the loopback gate in a browser, a fake in a test). */
    fetch_impl: FetchImpl;
    set_interval?: (fn: () => void, ms: number) => unknown;
    clear_interval?: (handle: unknown) => void;
    /** Read on every arm; defaults to the live `HARBOR_FLAGS`. */
    cadence?: () => HarborCadence;
}

export interface HarborService {
    /** Replays the last feed immediately when there is one; polling starts with the first subscriber. */
    subscribe(cb: HarborFeedCallback): () => void;
    /** Stop timers and drop the feed (the surface closed). Subscriber-aware: a no-op while anyone still listens. */
    reset(): void;
    /** One immediate tick of both routes (called after every action). */
    refresh(): Promise<void>;
    get_feed(): HarborFeed | null;
    /** DEV TOOL — freeze polling and emit a fabricated document; null resumes polling. */
    inject_fake(state: HarborState | null): void;
    start_fetch(): Promise<HarborActionOutcome>;
    /** One branch, or (null) every one with no brief or a stale one. */
    start_brief(branch: string | null): Promise<HarborActionOutcome>;
    /** Maps a 409 `needs_force` body to `{ok:false, needs_force:true, ahead}`. */
    delete_branch(branch: string, force: boolean): Promise<HarborActionOutcome>;
    /** `git push <remote> --delete <branch>`. No `force`: the plugin gates it
     *  on a predicate, so there is nothing a flag could unlock. */
    scuttle_remote(remote: string, branch: string): Promise<HarborActionOutcome>;
    /** `POST /restore-branch` — an archived tip back as a branch. */
    restore_archived(branch: string): Promise<HarborActionOutcome>;
    /** `POST /forget-archived` — drop the pin the row showed (`oid`), and only that one. */
    forget_archived(branch: string, oid: string): Promise<HarborActionOutcome>;
    /** `POST /create` with `existing: true` — check out a branch that already exists. */
    create_existing(branch: string, prompt?: string): Promise<HarborActionOutcome>;
    remove_worktree(branch: string, force: boolean): Promise<HarborActionOutcome>;
    /**
     * `GET /changes` — the uncommitted work in a branch's worktree, and with
     * `path` that one file's patch.
     *
     * Deliberately NOT on a timer and deliberately not merged into the feed:
     * this walks a whole working tree, and the answer is only wanted while a
     * reader has the CHANGES block open. Every other read here is polled; this
     * one is pulled, which is why it takes no part in the signature machinery
     * and why a stale answer is impossible — there is nothing to go stale.
     */
    changes(branch: string, path?: string): Promise<WorktreeChanges>;
    /**
     * `GET /adopt-plan` — what ADOPT would do, per file. PULLED like
     * `changes()` and for the same reason: it snapshots a whole working tree
     * and merges it, which is not a thing to do twelve times a minute.
     */
    adopt_plan(branch: string): Promise<AdoptPlan>;
    /** `POST /adopt` — a 409 maps to `{ok:false, needs_force|blocked}`. */
    adopt(branch: string, force: boolean): Promise<HarborActionOutcome>;
    /** `POST /catch-up` — a 409 maps to `{ok:false, needs_rebase|needs_adopt}`. */
    catch_up(branch: string): Promise<HarborActionOutcome>;
    open_pr(branch: string): Promise<HarborActionOutcome>;
    /**
     * Walk a `CleanupPlan.steps` list in order — `remove_worktree` →
     * `remove_outside` → `delete_branch` → `prune` — one POST at a time, never
     * parallel, and `force` only where the STEP carries it (DELETE ABSORBED's
     * deletes, which the plugin pins first; CLEANUP's never do). A failed remove of either kind SKIPS that
     * branch's later delete (the branch is still checked out, so `-d` would
     * 409 with the same story): one failure recorded, both steps counted done.
     * `progress.failures[].label` is the failed STEP's label, which is what
     * the panel prints. `on_step`'s second argument is what that step came to.
     */
    run_cleanup(
        steps: readonly CleanupStep[],
        on_step: (progress: HarborPlanProgress, outcome: HarborStepOutcome, step: CleanupStep) => void
    ): Promise<HarborPlanProgress>;
    /** SCUTTLE ALL's walk — the same one-at-a-time contract as `run_cleanup`. */
    run_scuttle(steps: readonly ScuttleStep[], on_step: (progress: HarborPlanProgress) => void): Promise<HarborPlanProgress>;
}

/**
 * The document with its two ticking fields removed, as one string. Sorting
 * is not needed: the plugin emits rows in a fixed order, and a reorder IS a
 * change worth drawing.
 */
export function stable_branches_signature(state: HarborState | null): string {
    if (!state) return '';
    const { generated_at: _generated_at, age_seconds: _age_seconds, ...rest } = state;
    return JSON.stringify(rest);
}

function agents_signature(agents: LiveAgent[] | null): string {
    return agents === null ? '' : JSON.stringify(agents);
}

/** `ActionResult` → the harbor's outcome shape, undefined keys dropped so a
 *  serialized outcome never carries `"error": undefined`. */
function outcome_of(
    result: ActionResult & {
        needs_force?: boolean;
        ahead?: number;
        blocked?: string[];
        conflicts?: string[];
        adopted?: string[];
        needs_rebase?: boolean;
        needs_adopt?: boolean;
        advanced?: number;
        autostashed?: boolean;
    }
): HarborActionOutcome {
    const outcome: HarborActionOutcome = { ok: result.ok };
    if (result.error !== undefined) outcome.error = result.error;
    if (result.status !== undefined) outcome.status = result.status;
    if (result.needs_force === true) outcome.needs_force = true;
    if (result.ahead !== undefined) outcome.ahead = result.ahead;
    if (result.blocked !== undefined) outcome.blocked = result.blocked;
    if (result.conflicts !== undefined) outcome.conflicts = result.conflicts;
    if (result.adopted !== undefined) outcome.adopted = result.adopted;
    if (result.needs_rebase === true) outcome.needs_rebase = true;
    if (result.needs_adopt === true) outcome.needs_adopt = true;
    if (result.advanced !== undefined) outcome.advanced = result.advanced;
    if (result.autostashed !== undefined) outcome.autostashed = result.autostashed;
    return outcome;
}

export function create_harbor_service(deps: HarborServiceDeps): HarborService {
    const base_url: BaseUrl = deps.base_url;
    const do_fetch: FetchImpl = deps.fetch_impl;
    const start_timer = deps.set_interval ?? ((fn, ms) => setInterval(fn, ms));
    const stop_timer = deps.clear_interval ?? ((handle) => clearInterval(handle as ReturnType<typeof setInterval>));
    const cadence = deps.cadence ?? (() => HARBOR_FLAGS);

    const subscribers = new Set<HarborFeedCallback>();
    let feed: HarborFeed | null = null;
    let branches_signature = '';
    let live_signature = '';
    let reachable = false;
    /** `/branches` has answered at least once (a null counts) — the first answer always emits. */
    let answered = false;
    /** The next `/branches` landing emits regardless — set when a fake is lifted. */
    let force_emit = false;
    let fake: HarborState | null = null;
    let branches_in_flight: Promise<void> | null = null;
    let live_in_flight: Promise<void> | null = null;
    let branches_timer: unknown = null;
    let branches_timer_ms = 0;
    let live_timer: unknown = null;
    let polling = false;
    /** A CLEANUP plan is walking — fast cadence so the atolls vanish as it goes. */
    let bulk_running = false;
    /** > 0 while a `refresh` / first poll holds both routes in flight: their two
     *  landings collapse into ONE emit at the end instead of two a tick apart. */
    let batch_depth = 0;
    let batch_pending = false;
    /** Bumped by `reset()`. A fetch captures it on take-off and lands only if
     *  it still matches — an answer from before the surface closed (up to
     *  STATE_TIMEOUT_MS in flight, and every action fires a refresh right
     *  before the operator can leave) would otherwise repopulate the dropped
     *  feed and replay a stale document to the next surface's first subscriber. */
    let generation = 0;

    function emit(): void {
        if (!feed) return;
        if (batch_depth > 0) {
            batch_pending = true;
            return;
        }
        const snapshot = feed;
        subscribers.forEach((cb) => cb(snapshot));
    }

    async function batched(run: () => Promise<void>): Promise<void> {
        batch_depth++;
        try {
            await run();
        } finally {
            batch_depth--;
            if (batch_depth === 0 && batch_pending) {
                batch_pending = false;
                emit();
            }
        }
    }

    function desired_branches_ms(): number {
        const flags = cadence();
        return bulk_running || has_active_harbor_job(feed?.branches ?? null) ? flags.poll_busy_ms : flags.poll_idle_ms;
    }

    /** Re-arm only on a real cadence change — the `create_worktree_poller` rule. */
    function sync_branches_timer(): void {
        if (!polling) return;
        const next_ms = desired_branches_ms();
        if (branches_timer !== null && next_ms === branches_timer_ms) return;
        if (branches_timer !== null) stop_timer(branches_timer);
        branches_timer_ms = next_ms;
        branches_timer = start_timer(() => void tick_branches(), next_ms);
    }

    function ensure_live_timer(): void {
        if (!polling || live_timer !== null) return;
        live_timer = start_timer(() => void tick_live(), cadence().live_poll_ms);
    }

    function stop_timers(): void {
        if (branches_timer !== null) stop_timer(branches_timer);
        branches_timer = null;
        branches_timer_ms = 0;
        if (live_timer !== null) stop_timer(live_timer);
        live_timer = null;
    }

    /** Merge one `/branches` answer into the feed; emit on a stable change or a reachability flip. */
    function land_branches(next: HarborState | null): void {
        const was_reachable = reachable;
        const first = !answered;
        answered = true;
        const forced = force_emit;
        force_emit = false;
        if (next === null) {
            reachable = false;
            // Keep the last document. Reachability is the only thing that moved.
            feed = { branches: feed?.branches ?? null, agents: feed?.agents ?? null, reachable: false, faked: false };
            sync_branches_timer();
            if (was_reachable || first || forced) emit();
            return;
        }
        reachable = true;
        const signature = stable_branches_signature(next);
        const changed = signature !== branches_signature || !was_reachable;
        branches_signature = signature;
        feed = { branches: next, agents: feed?.agents ?? null, reachable: true, faked: false };
        sync_branches_timer();
        if (changed || forced) emit();
    }

    function land_live(next: LiveAgent[] | null): void {
        const signature = agents_signature(next);
        const changed = signature !== live_signature;
        live_signature = signature;
        if (!answered) {
            // `/live` answered before `/branches` ever did: hold the rows, say
            // nothing — a feed with no document is not a harbor yet, and the
            // first `/branches` landing emits whatever it finds here.
            feed = { branches: null, agents: next, reachable: false, faked: false };
            return;
        }
        if (!changed || !feed) return;
        feed = { ...feed, agents: next };
        emit();
    }

    function tick_branches(): Promise<void> {
        if (fake) return Promise.resolve();
        if (branches_in_flight) return branches_in_flight;
        const mine = generation;
        branches_in_flight = (async () => {
            try {
                const next = await fetch_branches(base_url, do_fetch);
                if (mine === generation) land_branches(next);
            } finally {
                branches_in_flight = null;
            }
        })();
        return branches_in_flight;
    }

    function tick_live(): Promise<void> {
        if (fake) return Promise.resolve();
        if (live_in_flight) return live_in_flight;
        const mine = generation;
        live_in_flight = (async () => {
            try {
                const next = await fetch_live_agents(base_url, do_fetch);
                if (mine === generation) land_live(next);
            } finally {
                live_in_flight = null;
            }
        })();
        return live_in_flight;
    }

    function tick_both(): Promise<void> {
        return batched(async () => {
            await Promise.all([tick_branches(), tick_live()]);
        });
    }

    function start_polling(): void {
        if (polling) return;
        polling = true;
        void tick_both();
        sync_branches_timer();
        ensure_live_timer();
    }

    function stop_polling(): void {
        polling = false;
        stop_timers();
    }

    /**
     * One step of a cleanup walk; null = skipped (nothing was posted). A
     * branch kind with no branch is a malformed plan and counts as a failure
     * rather than a silent skip — the redundant check the security rule asks for.
     */
    async function run_cleanup_step(step: CleanupStep, still_checked_out: Set<string>): Promise<ActionResult | null> {
        switch (step.kind) {
            case 'remove_worktree':
            case 'remove_outside': {
                if (step.branch === null) return { ok: false, error: 'no branch on the step' };
                // Two routes, one rule: `/remove` is the managed root's (and
                // has a forced form this walk never uses), the outside route
                // has no force at all and re-runs its refusal table fresh.
                const result =
                    step.kind === 'remove_worktree'
                        ? await post_remove_worktree(base_url, step.branch, false, do_fetch)
                        : await post_remove_landed_worktree(base_url, step.branch, do_fetch);
                if (!result.ok) still_checked_out.add(step.branch);
                return result;
            }
            case 'delete_branch':
                if (step.branch === null) return { ok: false, error: 'no branch on the step' };
                if (still_checked_out.has(step.branch)) return null;
                return post_delete_branch(base_url, step.branch, step.force === true, do_fetch);
            case 'prune':
                return post_prune_worktrees(base_url, do_fetch);
            default:
                return { ok: false, error: 'unknown cleanup step' };
        }
    }

    /**
     * One bulk plan, one POST at a time, never parallel — the loop CLEANUP and
     * SCUTTLE ALL share.
     *
     * `run` answering null means the step was SKIPPED and nothing was posted;
     * it still counts as done, because the plan promised N items and the
     * progress bar is a promise about that N. A refusal mid-walk is a line in
     * `failures`, never a reason to escalate to a forced verb.
     */
    async function walk_plan<S extends { kind: string; label: string }>(
        steps: readonly S[],
        on_step: (progress: HarborPlanProgress, outcome: HarborStepOutcome, step: S) => void,
        run: (step: S) => Promise<ActionResult | null>
    ): Promise<HarborPlanProgress> {
        const progress: HarborPlanProgress = { done: 0, total: steps.length, failures: [] };
        bulk_running = true;
        sync_branches_timer();
        try {
            for (const step of steps) {
                const result = await run(step);
                const outcome: HarborStepOutcome = result === null ? 'skipped' : result.ok ? 'ok' : 'failed';
                if (result !== null && !result.ok) {
                    progress.failures.push({ label: step.label, error: result.error ?? `${step.kind} failed` });
                }
                progress.done++;
                on_step({ done: progress.done, total: progress.total, failures: [...progress.failures] }, outcome, step);
            }
        } finally {
            bulk_running = false;
            sync_branches_timer();
        }
        return progress;
    }

    return {
        subscribe(cb) {
            subscribers.add(cb);
            if (feed) cb(feed);
            start_polling();
            return () => {
                subscribers.delete(cb);
                if (subscribers.size === 0) stop_polling();
            };
        },

        reset() {
            if (subscribers.size > 0) return;
            stop_polling();
            generation++;
            feed = null;
            branches_signature = '';
            live_signature = '';
            reachable = false;
            answered = false;
            force_emit = false;
            fake = null;
            bulk_running = false;
        },

        refresh: () => tick_both(),

        get_feed: () => feed,

        inject_fake(state) {
            fake = state;
            if (state) {
                // Frozen: the timers keep firing and every tick returns at the
                // gate above, so resuming is one assignment away.
                branches_signature = stable_branches_signature(state);
                reachable = true;
                feed = { branches: state, agents: feed?.agents ?? null, reachable: true, faked: true };
                emit();
                return;
            }
            // Resume: the next real landing — a document OR an outage — must
            // emit even if nothing else moved, because `faked` has to clear.
            force_emit = true;
            void tick_both();
        },

        async start_fetch() {
            return outcome_of(await post_start_fetch(base_url, do_fetch));
        },

        async start_brief(branch) {
            return outcome_of(await post_start_brief(base_url, branch, do_fetch));
        },

        async delete_branch(branch, force) {
            return outcome_of(await post_delete_branch(base_url, branch, force, do_fetch));
        },

        async scuttle_remote(remote, branch) {
            return outcome_of(await post_scuttle_remote(base_url, remote, branch, do_fetch));
        },

        async restore_archived(branch) {
            return outcome_of(await post_restore_branch(base_url, branch, do_fetch));
        },

        async forget_archived(branch, oid) {
            return outcome_of(await post_forget_archived(base_url, branch, oid, do_fetch));
        },

        async create_existing(branch, prompt) {
            const request = prompt !== undefined && prompt !== '' ? { branch, prompt, existing: true } : { branch, existing: true };
            return outcome_of(await create_worktree(base_url, request, do_fetch));
        },

        async remove_worktree(branch, force) {
            return outcome_of(await post_remove_worktree(base_url, branch, force, do_fetch));
        },

        async changes(branch, path) {
            return fetch_worktree_changes(base_url, do_fetch, branch, path);
        },

        async adopt_plan(branch) {
            return fetch_adopt_plan(base_url, do_fetch, branch);
        },

        async adopt(branch, force) {
            return outcome_of(await post_adopt(base_url, branch, force, do_fetch));
        },

        async catch_up(branch) {
            return outcome_of(await post_catch_up(base_url, branch, do_fetch));
        },

        async open_pr(branch) {
            return outcome_of(await post_open_pr(base_url, branch, do_fetch));
        },

        async run_cleanup(steps, on_step) {
            /** Branches whose worktree remove failed — their delete step is skipped, not attempted. */
            const still_checked_out = new Set<string>();
            return walk_plan(steps, on_step, (step) => run_cleanup_step(step, still_checked_out));
        },

        async run_scuttle(steps, on_step) {
            // Its own walk, not a fourth CleanupStep kind. CLEANUP is local
            // bookkeeping the reflog can undo; this writes to a server other
            // people pull from, and one confirm covering both would make the
            // safer half carry the riskier half's weight.
            return walk_plan(steps, on_step, (step) => post_scuttle_remote(base_url, step.remote, step.branch, do_fetch));
        },
    };
}
