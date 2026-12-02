import test from 'node:test';
import assert from 'node:assert/strict';
import {
    create_harbor_service,
    stable_branches_signature,
    type HarborFeed,
} from '../../src/engine/terminal/harbor-service.ts';
import type { BranchRow, HarborState } from '../../src/agent-rack/worktree-client.ts';
import type { CleanupStep } from '../../src/engine/terminal/harbor-types.ts';

// ── fixtures ────────────────────────────────────────────────────────────────

function branch(name: string, overrides: Partial<BranchRow> = {}): BranchRow {
    return {
        branch: name,
        sha: 'abc1234',
        session: `wt-${name}`,
        is_base: name === 'main',
        committed_at: 1_788_600_000,
        author: 'u',
        subject: `work on ${name}`,
        ahead: 0,
        behind: 0,
        merged: true,
        upstream: null,
        worktree: null,
        pr: null,
        pr_job: null,
        delete_verdict: 'ok',
        delete_reason: null,
        ...overrides,
    };
}

function doc(overrides: Partial<HarborState> = {}): HarborState {
    return {
        status: 'ready',
        generated_at: 1_788_700_000,
        age_seconds: 1,
        error: null,
        git_ok: true,
        git_error: null,
        base: 'main',
        pr_remote: 'origin',
        capabilities: { ahead_behind: true },
        repo: '~/code/my-app',
        stash_count: 0,
        fetch: { status: 'idle', step: null, error: null, at: null },
        pr_index: { fetched_at: null, count: 0, error: null, stale: false, refreshing: false, truncated: false },
        remote_branches: [],
        remote_error: null,
        brief: { status: 'idle', step: null, done: 0, total: 0, cost_usd: 0, note: null, error: null, at: null, count: 0, model: 'haiku' },
        branches: [branch('main'), branch('feat')],
        worktrees: [],
        archived: [],
        ...overrides,
    };
}

interface FakeBridge {
    /** What `/branches` answers next; null = 404. */
    branches: HarborState | null;
    live: { agents: unknown[] } | null;
    posts: { path: string; body: unknown }[];
    /** Per-path POST answers, consumed in order; default 200 `{}`. */
    post_answers: Record<string, { status: number; body: unknown }[]>;
    calls: Record<string, number>;
}

function make_bridge(): FakeBridge {
    return { branches: doc(), live: { agents: [] }, posts: [], post_answers: {}, calls: {} };
}

function fake_fetch(bridge: FakeBridge) {
    return async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
        const path = String(input);
        bridge.calls[path] = (bridge.calls[path] ?? 0) + 1;
        if (init?.method === 'POST') {
            const body = init.body ? JSON.parse(String(init.body)) : {};
            bridge.posts.push({ path, body });
            const queued = bridge.post_answers[path]?.shift();
            const status = queued?.status ?? 200;
            return new Response(JSON.stringify(queued?.body ?? {}), { status });
        }
        if (path === '/plugin/worktree/branches') {
            if (bridge.branches === null) return new Response('{"error":"nope"}', { status: 404 });
            return new Response(JSON.stringify(bridge.branches), { status: 200 });
        }
        if (path === '/plugin/coordinator/live') {
            if (bridge.live === null) return new Response('{}', { status: 404 });
            return new Response(JSON.stringify(bridge.live), { status: 200 });
        }
        return new Response('{}', { status: 404 });
    };
}

interface FakeTimers {
    armed: { id: number; ms: number; fn: () => void; alive: boolean }[];
    set_interval: (fn: () => void, ms: number) => unknown;
    clear_interval: (handle: unknown) => void;
    live: () => { id: number; ms: number }[];
}

function make_timers(): FakeTimers {
    const armed: FakeTimers['armed'] = [];
    let next_id = 1;
    return {
        armed,
        set_interval: (fn, ms) => {
            const id = next_id++;
            armed.push({ id, ms, fn, alive: true });
            return id;
        },
        clear_interval: (handle) => {
            const entry = armed.find((t) => t.id === handle);
            if (entry) entry.alive = false;
        },
        live: () => armed.filter((t) => t.alive).map((t) => ({ id: t.id, ms: t.ms })),
    };
}

const CADENCE = { poll_idle_ms: 5000, poll_busy_ms: 1000, live_poll_ms: 7000 };

function make_service(bridge: FakeBridge, timers: FakeTimers) {
    return create_harbor_service({
        base_url: (path) => path,
        fetch_impl: fake_fetch(bridge) as never,
        set_interval: timers.set_interval,
        clear_interval: timers.clear_interval,
        cadence: () => CADENCE,
    });
}

/** Let every queued microtask (the in-flight fetches) settle. */
async function settle(): Promise<void> {
    for (let i = 0; i < 8; i++) await new Promise((resolve) => setTimeout(resolve, 0));
}

// ── the stable signature ────────────────────────────────────────────────────

test('stable_branches_signature ignores the two fields that tick every poll', () => {
    const a = doc({ generated_at: 1, age_seconds: 0 });
    const b = doc({ generated_at: 2, age_seconds: 4 });
    assert.equal(stable_branches_signature(a), stable_branches_signature(b));
    const c = doc({ branches: [branch('main')] });
    assert.notEqual(stable_branches_signature(a), stable_branches_signature(c));
    assert.equal(stable_branches_signature(null), '');
});

// ── subscribe / replay / polling ───────────────────────────────────────────

test('the first subscriber starts polling, the feed lands once, and a late subscriber gets a replay', async () => {
    const bridge = make_bridge();
    const timers = make_timers();
    const service = make_service(bridge, timers);
    const feeds: HarborFeed[] = [];

    const off = service.subscribe((feed) => feeds.push(feed));
    await settle();
    assert.equal(feeds.length, 1, 'one emit for the first document');
    assert.equal(feeds[0].reachable, true);
    assert.equal(feeds[0].branches?.branches.length, 2);
    assert.deepEqual(feeds[0].agents, []);
    assert.equal(feeds[0].faked, false);

    const late: HarborFeed[] = [];
    const off_late = service.subscribe((feed) => late.push(feed));
    assert.equal(late.length, 1, 'replayed immediately');
    assert.equal(late[0], service.get_feed());

    off();
    off_late();
    assert.equal(timers.live().length, 0, 'the last unsubscribe stops every timer');
});

test('an unchanged poll emits nothing even though generated_at and age_seconds moved', async () => {
    const bridge = make_bridge();
    const timers = make_timers();
    const service = make_service(bridge, timers);
    let emits = 0;
    service.subscribe(() => { emits++; });
    await settle();
    assert.equal(emits, 1);

    bridge.branches = doc({ generated_at: 1_788_700_005, age_seconds: 6 });
    await service.refresh();
    assert.equal(emits, 1, 'ticking fields are not a change');
    assert.equal(service.get_feed()?.branches?.age_seconds, 6, 'but the feed holds the freshest document');

    bridge.branches = doc({ branches: [branch('main')] });
    await service.refresh();
    assert.equal(emits, 2, 'a row change is');
});

test('an outage keeps the last document and flips reachable once', async () => {
    const bridge = make_bridge();
    const timers = make_timers();
    const service = make_service(bridge, timers);
    const feeds: HarborFeed[] = [];
    service.subscribe((feed) => feeds.push(feed));
    await settle();

    bridge.branches = null;
    await service.refresh();
    assert.equal(feeds.length, 2);
    assert.equal(feeds[1].reachable, false);
    assert.equal(feeds[1].branches?.branches.length, 2, 'never blank a harbor the operator is reading');

    await service.refresh();
    assert.equal(feeds.length, 2, 'a second dead poll is not a change');

    bridge.branches = doc();
    await service.refresh();
    assert.equal(feeds.length, 3, 'recovery emits even with an identical document');
    assert.equal(feeds[2].reachable, true);
});

test('a bridge that never answers emits exactly one unreachable feed', async () => {
    const bridge = make_bridge();
    bridge.branches = null;
    bridge.live = null;
    const timers = make_timers();
    const service = make_service(bridge, timers);
    const feeds: HarborFeed[] = [];
    service.subscribe((feed) => feeds.push(feed));
    await settle();
    await service.refresh();
    await service.refresh();
    assert.equal(feeds.length, 1);
    assert.equal(feeds[0].reachable, false);
    assert.equal(feeds[0].branches, null);
    assert.equal(feeds[0].agents, null, 'no coordinator = tmux is the only agent source');
});

// ── cadence ────────────────────────────────────────────────────────────────

test('the branches timer runs idle, goes busy while a job is live, and is re-armed only on a change', async () => {
    const bridge = make_bridge();
    const timers = make_timers();
    const service = make_service(bridge, timers);
    service.subscribe(() => {});
    await settle();

    const idle = timers.live().filter((t) => t.ms === CADENCE.poll_idle_ms);
    assert.equal(idle.length, 1, 'one idle branches timer');
    assert.equal(timers.live().filter((t) => t.ms === CADENCE.live_poll_ms).length, 1, 'one live timer');
    const armed_before = timers.armed.length;

    bridge.branches = doc({ generated_at: 9, age_seconds: 9 });
    await service.refresh();
    assert.equal(timers.armed.length, armed_before, 'an unchanged cadence never re-arms');

    bridge.branches = doc({ fetch: { status: 'running', step: 'fetch', error: null, at: null } });
    await service.refresh();
    const busy = timers.live().filter((t) => t.ms === CADENCE.poll_busy_ms);
    assert.equal(busy.length, 1, 'a running fetch moves the branches timer to the busy cadence');
    assert.equal(timers.live().filter((t) => t.ms === CADENCE.poll_idle_ms).length, 0, 'and the idle one is gone');

    bridge.branches = doc();
    await service.refresh();
    assert.equal(timers.live().filter((t) => t.ms === CADENCE.poll_busy_ms).length, 0);
    assert.equal(timers.live().filter((t) => t.ms === CADENCE.poll_idle_ms).length, 1, 'back to idle');
});

test('a warming document that carries an error polls at the idle cadence', async () => {
    const bridge = make_bridge();
    bridge.branches = doc({ status: 'warming', error: 'not a repo', git_ok: null, branches: [] });
    const timers = make_timers();
    const service = make_service(bridge, timers);
    service.subscribe(() => {});
    await settle();
    assert.equal(timers.live().filter((t) => t.ms === CADENCE.poll_busy_ms).length, 0);
});

// ── inject_fake ────────────────────────────────────────────────────────────

test('inject_fake freezes polling and emits the fake; null resumes and re-emits the real document', async () => {
    const bridge = make_bridge();
    const timers = make_timers();
    const service = make_service(bridge, timers);
    const feeds: HarborFeed[] = [];
    service.subscribe((feed) => feeds.push(feed));
    await settle();
    const calls_before = bridge.calls['/plugin/worktree/branches'];

    service.inject_fake(doc({ branches: [branch('main'), branch('a'), branch('b')] }));
    assert.equal(feeds.at(-1)?.faked, true);
    assert.equal(feeds.at(-1)?.branches?.branches.length, 3);

    await service.refresh();
    assert.equal(bridge.calls['/plugin/worktree/branches'], calls_before, 'frozen: no request');
    assert.equal(feeds.at(-1)?.faked, true);

    const emits_before = feeds.length;
    service.inject_fake(null);
    await settle();
    assert.equal(feeds.length, emits_before + 1, 'resuming emits once');
    assert.equal(feeds.at(-1)?.faked, false);
    assert.equal(feeds.at(-1)?.branches?.branches.length, 2, 'the real document is back');
});

// ── reset ──────────────────────────────────────────────────────────────────

test('reset is subscriber-aware: a no-op while anyone listens, a full drop after', async () => {
    const bridge = make_bridge();
    const timers = make_timers();
    const service = make_service(bridge, timers);
    const off = service.subscribe(() => {});
    await settle();

    service.reset();
    assert.notEqual(service.get_feed(), null, 'a live subscriber keeps the feed');

    off();
    service.reset();
    assert.equal(service.get_feed(), null);
    assert.equal(timers.live().length, 0);

    // Re-subscribing restarts from cold: one fresh emit, not a replay of nothing.
    const feeds: HarborFeed[] = [];
    service.subscribe((feed) => feeds.push(feed));
    await settle();
    assert.equal(feeds.length, 1);
});

test('reset fences the fetches in flight: an answer landing after the surface closed never repopulates the feed', async () => {
    const bridge = make_bridge();
    const timers = make_timers();
    // Hold every `/branches` answer until released — the bridge mid-request when the operator leaves.
    let release: (() => void) | null = null;
    const gate = new Promise<void>((resolve) => {
        release = resolve;
    });
    const inner = fake_fetch(bridge);
    const gated = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
        if (String(input) === '/plugin/worktree/branches') await gate;
        return inner(input, init);
    };
    const service = create_harbor_service({
        base_url: (path) => path,
        fetch_impl: gated as never,
        set_interval: timers.set_interval,
        clear_interval: timers.clear_interval,
        cadence: () => CADENCE,
    });
    const feeds: HarborFeed[] = [];
    const off = service.subscribe((feed) => feeds.push(feed));
    await settle();
    assert.equal(feeds.length, 0, 'the branches answer is still in flight');

    off();
    service.reset();
    release!();
    await settle();
    assert.equal(service.get_feed(), null, 'the late answer was dropped');
    assert.equal(feeds.length, 0);

    // The next subscriber starts from cold and gets ONE fresh landing, not a replay of the stale one.
    const later: HarborFeed[] = [];
    service.subscribe((feed) => later.push(feed));
    await settle();
    assert.equal(later.length, 1);
    assert.equal(later[0].reachable, true);
});

// ── actions ────────────────────────────────────────────────────────────────

test('delete_branch maps a 409 needs_force answer onto the outcome', async () => {
    const bridge = make_bridge();
    bridge.post_answers['/plugin/worktree/delete-branch'] = [
        { status: 409, body: { error: 'has 3 commits main lacks', needs_force: true, ahead: 3 } },
        { status: 200, body: { branch: 'feat', deleted: true, forced: true } },
    ];
    const service = make_service(bridge, make_timers());

    const refused = await service.delete_branch('feat', false);
    assert.deepEqual(refused, { ok: false, error: 'has 3 commits main lacks', status: 409, needs_force: true, ahead: 3 });

    const forced = await service.delete_branch('feat', true);
    assert.deepEqual(forced, { ok: true, status: 200 });
    assert.deepEqual(bridge.posts.map((p) => p.body), [
        { branch: 'feat', force: false },
        { branch: 'feat', force: true },
    ]);
});

test('create_existing posts existing:true and only carries a prompt when one was given', async () => {
    const bridge = make_bridge();
    bridge.post_answers['/plugin/worktree/create'] = [
        { status: 202, body: { session: 'wt-feat', existing: true } },
        { status: 202, body: { session: 'wt-feat', existing: true } },
    ];
    const service = make_service(bridge, make_timers());
    await service.create_existing('feat');
    await service.create_existing('feat', 'fix the nav');
    assert.deepEqual(bridge.posts.map((p) => p.body), [
        { branch: 'feat', existing: true },
        { branch: 'feat', prompt: 'fix the nav', existing: true },
    ]);
});

// ── run_cleanup ────────────────────────────────────────────────────────────

function remove_step(branch: string): CleanupStep {
    return { kind: 'remove_worktree', branch, label: `remove worktree ${branch}` };
}
function delete_step(branch: string): CleanupStep {
    return { kind: 'delete_branch', branch, label: `delete ${branch}` };
}
const PRUNE_STEP: CleanupStep = { kind: 'prune', branch: null, label: 'prune 2 records' };

test('run_cleanup walks the steps in order — removes, deletes, one prune — never force, at the busy cadence', async () => {
    const bridge = make_bridge();
    const timers = make_timers();
    const service = make_service(bridge, timers);
    service.subscribe(() => {});
    await settle();
    bridge.post_answers['/plugin/worktree/remove'] = [{ status: 200, body: { removed: true } }];
    bridge.post_answers['/plugin/worktree/delete-branch'] = [
        { status: 200, body: { deleted: true } },
        { status: 200, body: { deleted: true } },
    ];
    bridge.post_answers['/plugin/worktree/prune-worktrees'] = [{ status: 200, body: { pruned: ['x', 'y'], count: 2 } }];

    const steps: { done: number; total: number; failures: number }[] = [];
    let busy_seen = false;
    const result = await service.run_cleanup(
        [remove_step('wt'), delete_step('wt'), delete_step('ref-only'), PRUNE_STEP],
        (progress) => {
            steps.push({ done: progress.done, total: progress.total, failures: progress.failures.length });
            if (timers.live().some((t) => t.ms === CADENCE.poll_busy_ms)) busy_seen = true;
        },
    );

    assert.deepEqual(steps, [
        { done: 1, total: 4, failures: 0 },
        { done: 2, total: 4, failures: 0 },
        { done: 3, total: 4, failures: 0 },
        { done: 4, total: 4, failures: 0 },
    ]);
    assert.deepEqual(result, { done: 4, total: 4, failures: [] });
    assert.deepEqual(bridge.posts.map((p) => [p.path, p.body]), [
        ['/plugin/worktree/remove', { branch: 'wt', force: false }],
        ['/plugin/worktree/delete-branch', { branch: 'wt', force: false }],
        ['/plugin/worktree/delete-branch', { branch: 'ref-only', force: false }],
        ['/plugin/worktree/prune-worktrees', {}],
    ]);
    assert.equal(busy_seen, true, 'the walk runs at the busy cadence');
    assert.equal(timers.live().some((t) => t.ms === CADENCE.poll_busy_ms), false, 'and hands it back after');
});

test('a failed remove skips that branch\'s delete: one failure, both steps counted done, the rest still walked', async () => {
    const bridge = make_bridge();
    const service = make_service(bridge, make_timers());
    bridge.post_answers['/plugin/worktree/remove'] = [
        { status: 409, body: { error: 'uncommitted changes' } },
        { status: 200, body: { removed: true } },
    ];
    bridge.post_answers['/plugin/worktree/delete-branch'] = [
        { status: 200, body: { deleted: true } },
        { status: 200, body: { deleted: true } },
    ];

    const seen: { done: number; failures: string[] }[] = [];
    const outcomes: string[] = [];
    const result = await service.run_cleanup(
        [remove_step('dirty'), remove_step('clean'), delete_step('dirty'), delete_step('clean'), delete_step('ref-only')],
        (progress, outcome, step) => {
            seen.push({ done: progress.done, failures: progress.failures.map((f) => f.label) });
            outcomes.push(`${step.label}: ${outcome}`);
        },
    );

    assert.deepEqual(outcomes, [
        'remove worktree dirty: failed',
        'remove worktree clean: ok',
        'delete dirty: skipped',
        'delete clean: ok',
        'delete ref-only: ok',
    ], 'each step says what it came to: a skip is neither ok nor failed');

    assert.deepEqual(result.failures, [{ label: 'remove worktree dirty', error: 'uncommitted changes' }]);
    assert.equal(result.done, 5, 'the skipped delete still counts as done');
    assert.deepEqual(seen.map((s) => s.done), [1, 2, 3, 4, 5]);
    assert.deepEqual(bridge.posts.map((p) => [p.path, p.body]), [
        ['/plugin/worktree/remove', { branch: 'dirty', force: false }],
        ['/plugin/worktree/remove', { branch: 'clean', force: false }],
        ['/plugin/worktree/delete-branch', { branch: 'clean', force: false }],
        ['/plugin/worktree/delete-branch', { branch: 'ref-only', force: false }],
    ], 'the delete for the branch whose remove failed was never posted');
});

test('an outside remove takes its own route, no force, and a refusal skips that branch\'s delete', async () => {
    const bridge = make_bridge();
    const service = make_service(bridge, make_timers());
    bridge.post_answers['/plugin/worktree/remove-landed-worktree'] = [
        { status: 200, body: { branch: 'spike-7', removed: true } },
        { status: 409, body: { error: 'zsh is open inside /private/tmp/spike-8' } },
    ];
    bridge.post_answers['/plugin/worktree/delete-branch'] = [{ status: 200, body: { deleted: true } }];
    const outside = (branch: string): CleanupStep => ({ kind: 'remove_outside', branch, label: `remove /private/tmp/${branch}` });

    const result = await service.run_cleanup(
        [outside('spike-7'), outside('spike-8'), delete_step('spike-7'), delete_step('spike-8')],
        () => {},
    );

    assert.deepEqual(result.failures, [{ label: 'remove /private/tmp/spike-8', error: 'zsh is open inside /private/tmp/spike-8' }]);
    assert.equal(result.done, 4);
    assert.deepEqual(bridge.posts.map((p) => [p.path, p.body]), [
        ['/plugin/worktree/remove-landed-worktree', { branch: 'spike-7' }],
        ['/plugin/worktree/remove-landed-worktree', { branch: 'spike-8' }],
        ['/plugin/worktree/delete-branch', { branch: 'spike-7', force: false }],
    ], 'the still-checked-out branch is never posted, and nothing asked for force');
});

test('a failed delete is one failure under the step label and never escalates to force', async () => {
    const bridge = make_bridge();
    const service = make_service(bridge, make_timers());
    bridge.post_answers['/plugin/worktree/delete-branch'] = [
        { status: 200, body: { deleted: true } },
        { status: 409, body: { error: 'has 3 commits main lacks', needs_force: true, ahead: 3 } },
        { status: 200, body: { deleted: true } },
    ];
    const result = await service.run_cleanup([delete_step('a'), delete_step('b'), delete_step('c')], () => {});
    assert.deepEqual(result.failures, [{ label: 'delete b', error: 'has 3 commits main lacks' }]);
    assert.deepEqual(bridge.posts.map((p) => p.body), [
        { branch: 'a', force: false },
        { branch: 'b', force: false },
        { branch: 'c', force: false },
    ]);
});

test('a branch step with no branch is a failure, not a silent skip, and an empty plan is a no-op', async () => {
    const bridge = make_bridge();
    const service = make_service(bridge, make_timers());
    const malformed: CleanupStep = { kind: 'delete_branch', branch: null, label: 'delete ?' };
    const result = await service.run_cleanup([malformed], () => {});
    assert.deepEqual(result, { done: 1, total: 1, failures: [{ label: 'delete ?', error: 'no branch on the step' }] });
    assert.equal(bridge.posts.length, 0);

    const empty = await service.run_cleanup([], () => { assert.fail('no step, no callback'); });
    assert.deepEqual(empty, { done: 0, total: 0, failures: [] });
});

test('start_brief posts to the brief route and reads the 202 as success', async () => {
    const bridge = make_bridge();
    bridge.post_answers['/plugin/worktree/brief'] = [
        { status: 202, body: { status: 'running', started: true, done: 0, total: 1 } },
        { status: 409, body: { error: 'the harbor is still warming' } },
    ];
    const timers = make_timers();
    const service = make_service(bridge, timers);
    assert.equal((await service.start_brief('feat')).ok, true);
    assert.deepEqual(await service.start_brief(null), { ok: false, status: 409, error: 'the harbor is still warming' });
    assert.deepEqual(bridge.posts.map((p) => p.body), [{ branch: 'feat' }, {}]);
});
