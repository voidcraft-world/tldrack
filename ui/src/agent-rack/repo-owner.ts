/**
 * The owner that acts on a REPO press: a session-less owner in the shape of `closed-client.ts`'s
 * `create_closed_list`, which every rack payload owner mounts beside its other owners. It takes the
 * rack's `repo` action, holds the harbor poller only while the REPO view is open, and carries the
 * slot the view draws from (`engine/terminal/repo-payload.ts` owns the payload and the request).
 *
 * | verb       | does                                                                         |
 * |------------|------------------------------------------------------------------------------|
 * | `open`     | subscribes to `create_harbor_service`: the poll starts                       |
 * | `close`    | unsubscribes and resets: the poll stops                                      |
 * | `repo`     | switches repository (`worktree-client.ts` `repo_base_url`)                   |
 * | `fetch`    | `service.start_fetch()`                                                      |
 * | `plan`     | publishes the plan for `cleanup` or `absorbed`: the first press shows what goes |
 * | `cleanup`  | walks `plan_cleanup(view).steps` through `service.run_cleanup`               |
 * | `absorbed` | walks `plan_absorbed(view).steps` (forced deletes; the plugin pins each tip) |
 * | `prune`    | CLEANUP's prune step alone                                                   |
 * | `restore`  | `restore_branch(branch)`: the undo for `absorbed`                            |
 *
 * ── The four rules (each held by `tests/unit/repo-owner.test.ts`) ────────────
 *
 * 1. No request before `open`, none after `close`. No timer exists while closed. The service is
 *    created on `open` and dropped on `close`, and every request it makes passes through a fetch
 *    bound to that one opening: once it closes, the bound fetch refuses without touching the
 *    network. A walk still in flight at `close` therefore stops writing at its next step.
 *
 * 2. A destructive verb never walks a plan from memory. CLEANUP and DELETE ABSORBED (and PRUNE)
 *    re-read the repository with `service.refresh()`, again if that only joined a poll already in
 *    flight, so the answer was asked for after the press. They rebuild the view with
 *    `build_harbor_view` from that answer and the live `sessions()`, ask
 *    `island_action_availability` again, and walk the steps of THAT view. The plan the sheet last
 *    drew is a CEILING on the walk, never its source: a step the fresh plan holds and the sheet did
 *    not show is left for the next press, and a step the sheet showed and the fresh plan dropped
 *    is simply not there.
 *
 * 3. One walk at a time. While a walk runs, every other write and every `plan` and `repo` press is
 *    refused with a notice, and the payload draws each verb off.
 *
 * 4. Nothing writes without a `repo` action. `handle_action` is the only door in; there is no
 *    other entry to a POST in this file.
 *
 * CLEANUP and DELETE ABSORBED take two presses: `plan`, then the verb. The verb with no published
 * plan of its own kind is refused. Nothing here runs on a timer, on open, on close or on a poll:
 * a poll READS. The one cleanup nobody presses is the plugin's own and off by default:
 * `plugins/worktree/worktree/auto_cleanup.py`.
 *
 * The plugin still refuses anything unproven at the route (`/delete-branch` re-sweeps fresh), so
 * these checks are the second lock, not the only one.
 */
import { HARBOR_FLAGS } from '../config/harbor-flags.ts';
import { build_harbor_view } from '../engine/terminal/harbor-logic.ts';
import { create_harbor_service, type HarborService } from '../engine/terminal/harbor-service.ts';
import type { CleanupStep, HarborView } from '../engine/terminal/harbor-types.ts';
import {
    build_repo_payload,
    parse_repo_request,
    plan_for_verb,
    repo_verb_availability,
    type RepoPlanVerb,
    type RepoProgress,
    type RepoRequest,
    type RepoSlot,
    type RepoWalkDid,
    type RepoWalkVerb,
} from '../engine/terminal/repo-payload.ts';
import type { PortSnapshotRow } from '../engine/terminal/terminal-status-logic.ts';
import { fetch_worktree_repos, repo_base_url, type BaseUrl, type FetchImpl, type WorktreeRepo } from './worktree-client.ts';

export interface RepoOwnerTimers {
    set_interval: (fn: () => void, ms: number) => unknown;
    clear_interval: (handle: unknown) => void;
}

export interface RepoOwnerDeps {
    /** The bridge status port's URL builder, unbound: the owner binds it to a repository. */
    base_url: BaseUrl;
    fetch_impl: FetchImpl;
    /** The rack's live sessions, read at every view build: a session that appears is an agent on an island. */
    sessions: () => readonly PortSnapshotRow[];
    /** Something the slot draws changed. */
    on_change: () => void;
    /** Milliseconds; defaults to `Date.now`. */
    now?: () => number;
    /** The poller's timers; default the real ones. */
    timers?: RepoOwnerTimers;
}

export interface RepoOwner {
    /** True when `action` is `repo` (handled, even when the value was malformed and ignored). */
    handle_action: (action: string, value?: string | null) => boolean;
    slot: () => RepoSlot;
    dispose: () => void;
}

const VERB_LABEL: Readonly<Record<RepoWalkVerb, string>> = {
    cleanup: 'CLEANUP',
    absorbed: 'DELETE ABSORBED',
    prune: 'PRUNE',
};

const BRANCHES_PATH = '/plugin/worktree/branches';

/**
 * One step that came back ok, into the walk's `did` (`engine/terminal/repo-payload.ts` owns what
 * each kind means). A prune is one step that drops the plan's whole prune list.
 */
function count_did(did: RepoWalkDid, step: CleanupStep, records: number): void {
    switch (step.kind) {
        case 'remove_worktree':
        case 'remove_outside':
            did.worktrees++;
            return;
        case 'delete_branch':
            did.branches++;
            // A forced delete is DELETE ABSORBED's: the plugin pinned the tip before it went.
            if (step.force === true) did.archived++;
            return;
        case 'prune':
            did.records += records;
            return;
    }
}

/** What makes two steps the same step, whatever their label says. */
const step_key = (step: CleanupStep): string => `${step.kind}:${step.branch ?? ''}`;

/** One opening of the view: its service, and the fetch that dies with it. */
interface Opening {
    service: HarborService;
    unsubscribe: () => void;
    /** The repository asked for; null = the plugin's default. */
    repo: string | null;
    /** `/branches` requests this opening has sent: rule 2 reads it to know a re-read is fresh. */
    branches_sent: number;
}

export function create_repo_owner(deps: RepoOwnerDeps): RepoOwner {
    const now = deps.now ?? (() => Date.now());
    let disposed = false;
    let opening: Opening | null = null;
    let repos: WorktreeRepo[] | null = null;
    let plan_verb: RepoPlanVerb | null = null;
    /** The step keys of the plan the last `slot()` drew, with its verb: the walk's ceiling. */
    let shown_plan: { verb: RepoPlanVerb; keys: Set<string> } | null = null;
    let progress: RepoProgress | null = null;
    let walking: RepoWalkVerb | null = null;
    let fetch_posting = false;
    let restoring: string | null = null;
    let notice: string | null = null;

    const live = (mine: Opening): boolean => opening === mine && !disposed;

    /** The fetch one opening's service and reads go through. Closed → refused, never sent. */
    function bound_fetch(get_mine: () => Opening | null): FetchImpl {
        return (input, init) => {
            const mine = get_mine();
            if (mine === null || !live(mine)) return Promise.reject(new Error('the REPO view is closed'));
            if (String(input).includes(BRANCHES_PATH)) mine.branches_sent++;
            return deps.fetch_impl(input, init);
        };
    }

    function say(line: string | null): void {
        notice = line;
        deps.on_change();
    }

    function view_of(mine: Opening): HarborView | null {
        const feed = mine.service.get_feed();
        if (!feed) return null;
        return build_harbor_view(feed.branches, feed.reachable, deps.sessions(), feed.agents, now(), HARBOR_FLAGS.max_islands);
    }

    function start(repo: string | null): void {
        let mine: Opening | null = null;
        const fetch_impl = bound_fetch(() => mine);
        const base_url = repo === null ? deps.base_url : repo_base_url(deps.base_url, repo);
        const service = create_harbor_service({
            base_url,
            fetch_impl,
            ...(deps.timers ? { set_interval: deps.timers.set_interval, clear_interval: deps.timers.clear_interval } : {}),
        });
        mine = { service, unsubscribe: () => {}, repo, branches_sent: 0 };
        opening = mine;
        const current = mine;
        current.unsubscribe = service.subscribe(() => {
            if (live(current)) deps.on_change();
        });
        if (repos === null) {
            void fetch_worktree_repos(deps.base_url, fetch_impl).then((found) => {
                if (!live(current) || found === null) return;
                repos = found;
                deps.on_change();
            });
        }
    }

    /** Drop the opening: its timers stop, its fetch refuses, and every press state goes with it. */
    function stop(): void {
        const mine = opening;
        if (mine === null) return;
        opening = null;
        mine.unsubscribe();
        mine.service.reset();
        plan_verb = null;
        shown_plan = null;
        progress = null;
        walking = null;
        fetch_posting = false;
        restoring = null;
        notice = null;
    }

    function open(repo: string | null): void {
        if (opening !== null) {
            if (repo !== null && repo !== opening.repo) switch_repo(repo);
            return;
        }
        start(repo);
        deps.on_change();
    }

    function close(): void {
        if (opening === null) return;
        stop();
        repos = null;
        deps.on_change();
    }

    function switch_repo(repo: string): void {
        if (opening === null || repo === opening.repo) return;
        // Only a repository the plugin named: a key from nowhere is refused here, not at the route.
        if (repos === null || !repos.some((entry) => entry.key === repo)) {
            say(`no repository ${repo} on this bridge`);
            return;
        }
        stop();
        start(repo);
        deps.on_change();
    }

    function busy_reason(): string | null {
        if (walking !== null) return `${VERB_LABEL[walking]} is running`;
        if (restoring !== null) return `restoring ${restoring}`;
        if (fetch_posting) return 'FETCH is starting';
        return null;
    }

    /**
     * Rule 2's re-read: a `/branches` answer asked for AFTER the press, then the view built from it
     * and the live sessions. `refresh()` joins a poll already in flight, which was asked before the
     * press, so when that is all it did it runs once more. Null with a reason when no fresh,
     * reachable, real document came back.
     */
    async function fresh_view(mine: Opening): Promise<{ view: HarborView } | { refused: string }> {
        const mark = mine.branches_sent;
        await mine.service.refresh();
        if (live(mine) && mine.branches_sent === mark) await mine.service.refresh();
        if (!live(mine)) return { refused: 'the REPO view closed' };
        if (mine.branches_sent === mark) return { refused: 'could not re-read the repository' };
        const feed = mine.service.get_feed();
        if (!feed || !feed.reachable) return { refused: 'the bridge did not answer the re-read' };
        if (feed.faked) return { refused: 'the harbor is showing a fake document' };
        const view = view_of(mine);
        return view === null ? { refused: 'could not re-read the repository' } : { view };
    }

    /** The belt over the planner: a step a verb never makes refuses the whole walk. */
    function foreign_step(verb: RepoWalkVerb, steps: readonly CleanupStep[]): string | null {
        for (const step of steps) {
            if (verb === 'prune' && step.kind !== 'prune') return `PRUNE planned ${step.label}`;
            if (verb === 'cleanup' && step.force === true) return `CLEANUP planned a forced ${step.label}`;
            if (verb === 'absorbed') {
                if (step.kind === 'delete_branch' && step.force !== true) return `DELETE ABSORBED planned an unpinned ${step.label}`;
                if (step.kind === 'remove_outside' || step.kind === 'prune') return `DELETE ABSORBED planned ${step.label}`;
            }
        }
        return null;
    }

    async function walk(mine: Opening, verb: RepoWalkVerb, ceiling: Set<string> | null): Promise<void> {
        // Set before the first await: a second press during the re-read is already refused (rule 3).
        walking = verb;
        notice = null;
        progress = null;
        deps.on_change();
        try {
            const fresh = await fresh_view(mine);
            if (!live(mine)) return;
            if ('refused' in fresh) {
                notice = `${VERB_LABEL[verb]} refused: ${fresh.refused}`;
                return;
            }
            const gate = repo_verb_availability(fresh.view, verb, null, now() / 1000);
            if (!gate.ok) {
                notice = `${VERB_LABEL[verb]} refused: ${gate.why ?? 'refused'}`;
                return;
            }
            const planned = plan_for_verb(fresh.view, verb).steps;
            const steps = ceiling === null ? planned : planned.filter((step) => ceiling.has(step_key(step)));
            const foreign = foreign_step(verb, steps);
            if (foreign !== null) {
                notice = `${VERB_LABEL[verb]} refused: ${foreign}`;
                return;
            }
            if (steps.length === 0) {
                notice = `${VERB_LABEL[verb]}: nothing on the confirmed plan is still there to do`;
                return;
            }
            const held = planned.length - steps.length;
            const records = plan_for_verb(fresh.view, verb).prune.length;
            const did: RepoWalkDid = { worktrees: 0, branches: 0, records: 0, archived: 0 };
            progress = { verb, done: 0, total: steps.length, failures: [] };
            deps.on_change();
            const result = await mine.service.run_cleanup(steps, (step, outcome, walked) => {
                if (outcome === 'ok') count_did(did, walked, records);
                if (!live(mine)) return;
                progress = { verb, ...step };
                deps.on_change();
            });
            if (!live(mine)) return;
            progress = { verb, ...result, did };
            plan_verb = null;
            shown_plan = null;
            if (held > 0) {
                notice = `${held} ${held === 1 ? 'step' : 'steps'} not on the confirmed plan left for the next press`;
            }
            void mine.service.refresh();
        } finally {
            if (live(mine)) {
                walking = null;
                deps.on_change();
            }
        }
    }

    async function fetch(mine: Opening): Promise<void> {
        fetch_posting = true;
        notice = null;
        deps.on_change();
        try {
            const outcome = await mine.service.start_fetch();
            if (!live(mine)) return;
            if (!outcome.ok) notice = `FETCH failed: ${outcome.error ?? 'refused'}`;
            void mine.service.refresh();
        } finally {
            if (live(mine)) {
                fetch_posting = false;
                deps.on_change();
            }
        }
    }

    async function restore(mine: Opening, branch: string): Promise<void> {
        restoring = branch;
        notice = null;
        deps.on_change();
        try {
            const outcome = await mine.service.restore_archived(branch);
            if (!live(mine)) return;
            if (!outcome.ok) notice = `RESTORE ${branch} failed: ${outcome.error ?? 'refused'}`;
            void mine.service.refresh();
        } finally {
            if (live(mine)) {
                restoring = null;
                deps.on_change();
            }
        }
    }

    function handle(request: RepoRequest): void {
        if (request.verb === 'open') return open(request.repo ?? null);
        if (request.verb === 'close') return close();
        const mine = opening;
        // Nothing before `open` (rule 1): the view is shut, so there is no press to answer.
        if (mine === null) return;

        if (request.verb === 'plan' && request.plan === null) {
            plan_verb = null;
            shown_plan = null;
            return say(null);
        }
        const busy = busy_reason();
        if (busy !== null) return say(`refused: ${busy}`);
        if (request.verb === 'repo') return switch_repo(request.repo);

        const view = view_of(mine);
        if (view === null) return say('the repository has not answered yet');
        const now_s = now() / 1000;

        switch (request.verb) {
            case 'fetch': {
                const gate = repo_verb_availability(view, 'fetch', null, now_s);
                if (!gate.ok) return say(`FETCH refused: ${gate.why ?? 'refused'}`);
                void fetch(mine);
                return;
            }
            case 'plan': {
                const target = request.plan;
                if (target === null) return; // CANCEL: answered above, before the busy gate.
                const gate = repo_verb_availability(view, target, null, now_s);
                if (!gate.ok) return say(`${VERB_LABEL[target]} refused: ${gate.why ?? 'refused'}`);
                plan_verb = target;
                shown_plan = null;
                progress = null;
                return say(null);
            }
            case 'cleanup':
            case 'absorbed': {
                const verb = request.verb;
                if (plan_verb !== verb) return say(`${VERB_LABEL[verb]} takes two presses: the plan first`);
                if (shown_plan === null || shown_plan.verb !== verb) return say(`${VERB_LABEL[verb]}: the plan was never drawn`);
                void walk(mine, verb, shown_plan.keys);
                return;
            }
            case 'prune':
                void walk(mine, 'prune', null);
                return;
            case 'restore': {
                const branch = request.branch;
                if (!view.archived.some((tip) => tip.branch === branch)) return say(`no archived tip for ${branch}`);
                void restore(mine, branch);
                return;
            }
        }
    }

    return {
        handle_action(action, value) {
            if (action !== 'repo') return false;
            if (disposed) return true;
            const request = parse_repo_request(value);
            if (request !== null) handle(request);
            return true;
        },

        slot() {
            const mine = opening;
            if (disposed || mine === null) return { open: false, view: null };
            const view = view_of(mine);
            if (view === null) return { open: true, view: null };
            // The ceiling is exactly what this payload draws (rule 2): the plan built from this view.
            shown_plan =
                plan_verb === null
                    ? null
                    : {
                          verb: plan_verb,
                          keys: new Set(plan_for_verb(view, plan_verb).steps.map(step_key)),
                      };
            const payload = build_repo_payload(view, {
                repo: mine.repo ?? repos?.find((entry) => entry.default)?.key ?? null,
                repos: repos ?? [],
                plan_verb,
                progress,
                walking,
                fetch_posting,
                notice,
                now_s: now() / 1000,
            });
            return { open: true, view: payload };
        },

        dispose() {
            if (disposed) return;
            stop();
            repos = null;
            disposed = true;
        },
    };
}
