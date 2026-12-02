import test from 'node:test';
import assert from 'node:assert/strict';
import { create_repo_owner } from '../../src/agent-rack/repo-owner.ts';
import { parse_repo_payload } from '../../src/engine/terminal/repo-payload.ts';
import type { BranchRow, HarborState } from '../../src/agent-rack/worktree-client.ts';
import type { PortSnapshotRow } from '../../src/engine/terminal/terminal-status-logic.ts';
import { NOT_A_REPOSITORY, not_a_repository_document } from '../fixtures/not-a-repository.ts';

// ── fixtures ────────────────────────────────────────────────────────────────

const NOW_MS = 1_788_700_000_000;
const NOW_S = NOW_MS / 1000;

function branch(name: string, overrides: Partial<BranchRow> = {}): BranchRow {
    return {
        branch: name,
        sha: 'abc1234',
        session: `wt-${name.replace(/[^A-Za-z0-9_-]/g, '-')}`,
        is_base: name === 'main',
        committed_at: NOW_S - 9 * 86_400,
        author: 'op',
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

function main_row(behind = 0): BranchRow {
    return branch('main', {
        upstream: { ref: 'origin/main', remote: 'origin', branch: 'main', kind: 'own', ahead: 0, behind, gone: false },
        worktree: { path: '~/code/app', managed: false, is_main: true, dirty: false, prunable: false, locked: false },
        delete_verdict: 'refused',
        delete_reason: 'the base branch',
    });
}

/** Clean, ref-only: CLEANUP deletes it with `-d`. */
const DONE_A = branch('done-a');
const DONE_B = branch('done-b');
/** Clean, in a managed tree: CLEANUP removes the tree, then deletes it. */
const LANE = branch('lane', {
    worktree: { path: '~/worktrees/app/lane', managed: true, is_main: false, dirty: false, prunable: false, locked: false },
    delete_verdict: 'refused',
    delete_reason: 'checked out at ~/worktrees/app/lane — remove the worktree first',
    worktree_removable: true,
});
/** Absorbed by evidence, not proven: DELETE ABSORBED's, never CLEANUP's. */
const ABSORBED = branch('agent/lane', {
    ahead: 3, merged: false, landed: false, content: 'measured', delete_verdict: 'needs_force',
    ledger: { found: 0, missing: 3, commits: [] },
    absorption: { status: 'measured', lines: 100, present: 97, missing_files: [], missing_file_count: 0, absorbed: true },
});

function doc(overrides: Partial<HarborState> = {}): HarborState {
    return {
        status: 'ready', generated_at: NOW_S - 1, age_seconds: 1, error: null,
        git_ok: true, git_error: null, base: 'main', pr_remote: 'origin',
        capabilities: { ahead_behind: true }, repo: '~/code/app', stash_count: 0,
        fetch: { status: 'idle', step: null, error: null, at: NOW_S - 60 },
        pr_index: { fetched_at: NOW_S - 60, count: 0, error: null, stale: false, refreshing: false, truncated: false },
        brief: { status: 'idle', step: null, done: 0, total: 0, cost_usd: 0, note: null, error: null, at: null, count: 0, model: 'haiku' },
        branches: [main_row(), DONE_A, DONE_B, LANE, ABSORBED],
        worktrees: [],
        remote_branches: [], remote_error: null,
        archived: [{ branch: 'agent/old', oid: 'f'.repeat(40), sha: 'fffffff', subject: 'old lane', committed_at: NOW_S - 86_400 }],
        ...overrides,
    };
}

// ── the fake bridge ─────────────────────────────────────────────────────────

interface Request {
    method: 'GET' | 'POST';
    path: string;
    query: string;
    body: Record<string, unknown> | null;
}

interface FakeBridge {
    branches: HarborState;
    log: Request[];
    /** While set, every POST waits on it: a walk held mid-step. */
    hold: Promise<void> | null;
    /** `GET /repos`'s body. */
    repos: Record<string, unknown>;
    /** `path:branch` of POSTs the plugin refuses with a 409. */
    refuse: Set<string>;
}

const TWO_REPOS = {
    repos: [
        { key: 'app-1a2b', label: 'app', path: '~/code/app', default: true },
        { key: 'lib-3c4d', label: 'lib', path: '~/code/lib', default: false },
    ],
    default: 'app-1a2b',
    skipped: [],
};

function make_bridge(): FakeBridge {
    return { branches: doc(), log: [], hold: null, repos: TWO_REPOS, refuse: new Set() };
}

function fake_fetch(bridge: FakeBridge) {
    return async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
        const [path, query = ''] = String(input).split('?');
        const method = init?.method === 'POST' ? 'POST' : 'GET';
        const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : null;
        bridge.log.push({ method, path, query, body });
        if (method === 'POST') {
            if (bridge.hold) await bridge.hold;
            if (bridge.refuse.has(`${path}:${String(body?.branch ?? '')}`)) {
                return new Response(JSON.stringify({ error: 'refused by the plugin' }), { status: 409 });
            }
            return new Response('{}', { status: 200 });
        }
        if (path === '/plugin/worktree/branches') return new Response(JSON.stringify(bridge.branches), { status: 200 });
        if (path === '/plugin/coordinator/live') return new Response('{"agents":[]}', { status: 200 });
        if (path === '/plugin/worktree/repos') return new Response(JSON.stringify(bridge.repos), { status: 200 });
        return new Response('{}', { status: 404 });
    };
}

interface FakeTimers {
    set_interval: (fn: () => void, ms: number) => unknown;
    clear_interval: (handle: unknown) => void;
    live: () => number;
}

function make_timers(): FakeTimers {
    const alive = new Set<number>();
    let next = 1;
    return {
        set_interval: () => {
            const id = next++;
            alive.add(id);
            return id;
        },
        clear_interval: (handle) => {
            alive.delete(handle as number);
        },
        live: () => alive.size,
    };
}

function session(name: string, cwd: string): PortSnapshotRow {
    return {
        session: name, state: 'busy', display: 'busy', age_seconds: 5, message: null, title: null,
        attached: false, live: true, cwd,
    };
}

function make_owner(bridge = make_bridge()) {
    const timers = make_timers();
    const sessions: PortSnapshotRow[] = [];
    let changes = 0;
    const owner = create_repo_owner({
        base_url: (path) => path,
        fetch_impl: fake_fetch(bridge) as never,
        sessions: () => sessions,
        on_change: () => { changes++; },
        now: () => NOW_MS,
        timers,
    });
    const press = (value: Record<string, unknown> | string) =>
        owner.handle_action('repo', typeof value === 'string' ? value : JSON.stringify(value));
    return { owner, bridge, timers, sessions, press, changes: () => changes };
}

/** Let every queued microtask (the in-flight fetches) settle. */
async function settle(): Promise<void> {
    for (let i = 0; i < 12; i++) await new Promise((resolve) => setTimeout(resolve, 0));
}

const posts = (bridge: FakeBridge) => bridge.log.filter((request) => request.method === 'POST');

/** Open, let the first poll land, and draw once (the host builds its payload on every change). */
async function opened(bridge = make_bridge()) {
    const rig = make_owner(bridge);
    rig.press({ verb: 'open' });
    await settle();
    rig.owner.slot();
    return rig;
}

/** The first press of a two-press verb, then the draw that shows its plan. */
function plan(rig: Awaited<ReturnType<typeof opened>>, verb: 'cleanup' | 'absorbed') {
    rig.press({ verb: 'plan', plan: verb });
    return rig.owner.slot();
}

// ── rule 1: nothing while closed ────────────────────────────────────────────

test('rule 1: zero requests before open, zero timers after close', async () => {
    const rig = make_owner();
    for (const verb of ['fetch', 'cleanup', 'absorbed', 'prune']) rig.press({ verb });
    rig.press({ verb: 'plan', plan: 'cleanup' });
    rig.press({ verb: 'restore', branch: 'agent/old' });
    rig.press({ verb: 'repo', repo: 'lib-3c4d' });
    await settle();
    assert.deepEqual(rig.bridge.log, [], 'not one request before open');
    assert.equal(rig.timers.live(), 0, 'not one timer before open');
    assert.deepEqual(rig.owner.slot(), { open: false, view: null });

    rig.press({ verb: 'open' });
    await settle();
    const log: Request[] = rig.bridge.log;
    assert.ok(log.some((request) => request.path === '/plugin/worktree/branches'), 'open starts the poll');
    assert.ok(rig.timers.live() > 0);
    const view = rig.owner.slot().view;
    assert.ok(view);
    assert.equal(view.repo, 'app-1a2b', 'the default repository names itself');
    assert.deepEqual(view.repos.map((entry) => entry.key), ['app-1a2b', 'lib-3c4d']);

    rig.press({ verb: 'close' });
    assert.equal(rig.timers.live(), 0, 'close leaves no timer');
    const sent = rig.bridge.log.length;
    for (const verb of ['fetch', 'cleanup', 'absorbed', 'prune']) rig.press({ verb });
    await settle();
    assert.equal(rig.bridge.log.length, sent, 'not one request after close');
    assert.deepEqual(rig.owner.slot(), { open: false, view: null });
});

test('rule 1: a walk in flight at close stops writing at its next step', async () => {
    const rig = await opened();
    plan(rig, 'cleanup');
    let release!: () => void;
    rig.bridge.hold = new Promise((resolve) => { release = resolve; });
    rig.press({ verb: 'cleanup' });
    await settle();
    assert.equal(posts(rig.bridge).length, 1, 'the walk is held on its first POST');
    rig.press({ verb: 'close' });
    rig.bridge.hold = null;
    release();
    await settle();
    assert.equal(posts(rig.bridge).length, 1, 'nothing after the close reached the bridge');
    assert.equal(rig.timers.live(), 0);
});

test('dispose closes for good', async () => {
    const rig = await opened();
    rig.owner.dispose();
    assert.equal(rig.timers.live(), 0);
    assert.equal(rig.press({ verb: 'open' }), true, 'still ours, still ignored');
    await settle();
    assert.deepEqual(rig.owner.slot(), { open: false, view: null });
});

// ── rule 2: a fresh re-plan ─────────────────────────────────────────────────

test('rule 2: cleanup re-fetches /branches before its first POST', async () => {
    const rig = await opened();
    plan(rig, 'cleanup');
    const pressed_at = rig.bridge.log.length;
    rig.press({ verb: 'cleanup' });
    await settle();
    const after = rig.bridge.log.slice(pressed_at);
    const first_post = after.findIndex((request) => request.method === 'POST');
    assert.ok(first_post > 0, 'the walk posted');
    assert.ok(after.slice(0, first_post).some((request) => request.path === '/plugin/worktree/branches'),
        'a /branches read sits between the press and the first POST');
});

test('rule 2: cleanup is refused when the base fell behind its upstream after the plan was drawn', async () => {
    // The plan was drawn against a base in step with its upstream; the remote moved since. Only
    // the press's own re-read can know, because no poll ran between (the timers are fakes).
    const rig = await opened();
    const shown = plan(rig, 'cleanup');
    assert.equal(shown.view?.plan?.verb, 'cleanup');
    rig.bridge.branches = doc({ branches: [main_row(3), DONE_A, DONE_B, LANE, ABSORBED] });
    rig.press({ verb: 'cleanup' });
    await settle();
    assert.deepEqual(posts(rig.bridge), [], 'not one POST');
    const view = rig.owner.slot().view!;
    assert.match(view.notice!, /CLEANUP refused: main is ↓3 behind its upstream/);
    assert.equal(view.verbs.find((verb) => verb.id === 'cleanup')!.ok, false);
});

test('rule 2: a branch that gains a live session between plan and cleanup is not walked', async () => {
    const rig = await opened();
    const shown = plan(rig, 'cleanup');
    assert.ok(shown.view!.plan!.delete_branches.includes('done-a'));
    // Name-joined: a `wt-<branch>` session is an agent on that island wherever its pane sits.
    rig.sessions.push(session('wt-done-a', '/srv/elsewhere'));
    rig.press({ verb: 'cleanup' });
    await settle();
    const touched = posts(rig.bridge).map((request) => request.body?.branch);
    assert.ok(touched.length > 0, 'the rest still walked');
    assert.ok(!touched.includes('done-a'), 'the branch with a session on it was left alone');
    assert.ok(touched.includes('done-b'));
});

test('rule 2: a branch the sheet never showed is held for the next press', async () => {
    const rig = await opened();
    plan(rig, 'cleanup');
    rig.bridge.branches = doc({ branches: [main_row(), DONE_A, DONE_B, LANE, ABSORBED, branch('done-new')] });
    rig.press({ verb: 'cleanup' });
    await settle();
    const touched = posts(rig.bridge).map((request) => request.body?.branch);
    assert.ok(!touched.includes('done-new'), 'the fresh plan is the source; the drawn plan is the ceiling');
    assert.match(rig.owner.slot().view!.notice!, /1 step not on the confirmed plan/);
});

test('every absorbed delete carries force: true; no cleanup step does', async () => {
    const cleanup = await opened();
    plan(cleanup, 'cleanup');
    cleanup.press({ verb: 'cleanup' });
    await settle();
    const cleanup_posts = posts(cleanup.bridge);
    assert.deepEqual(cleanup_posts.map((request) => [request.path, request.body?.branch]), [
        ['/plugin/worktree/remove', 'lane'],
        ['/plugin/worktree/delete-branch', 'lane'],
        ['/plugin/worktree/delete-branch', 'done-a'],
        ['/plugin/worktree/delete-branch', 'done-b'],
    ]);
    assert.ok(cleanup_posts.every((request) => request.body?.force !== true), 'CLEANUP never forces');
    assert.ok(!cleanup_posts.some((request) => request.body?.branch === 'agent/lane'), 'absorbed is not CLEANUP’s');
    const done = cleanup.owner.slot().view!;
    assert.deepEqual(done.progress, {
        verb: 'cleanup', done: 4, total: 4, failures: [],
        did: { worktrees: 1, branches: 3, records: 0, archived: 0 },
    });
    assert.equal(done.plan, null, 'a walked plan is spent');

    const absorbed = await opened();
    plan(absorbed, 'absorbed');
    absorbed.press({ verb: 'absorbed' });
    await settle();
    const absorbed_posts = posts(absorbed.bridge);
    assert.deepEqual(absorbed_posts.map((request) => [request.path, request.body?.branch, request.body?.force]), [
        ['/plugin/worktree/delete-branch', 'agent/lane', true],
    ]);
});

// ── what a walk did ─────────────────────────────────────────────────────────

test('a finished walk counts what came back ok, by kind; a failed step and the delete it skipped are not counted', async () => {
    const rig = await opened();
    rig.bridge.refuse.add('/plugin/worktree/remove:lane');
    rig.bridge.refuse.add('/plugin/worktree/delete-branch:done-b');
    plan(rig, 'cleanup');
    const running = rig.owner.slot().view!;
    assert.equal(running.progress, null, 'nothing counted before the walk');
    rig.press({ verb: 'cleanup' });
    await settle();
    const slot = rig.owner.slot();
    const view = slot.view!;
    assert.equal(view.progress?.done, 4);
    assert.deepEqual(view.progress?.failures.map((failure) => failure.label), ['remove worktree lane', 'delete done-b']);
    // lane's remove failed, so its delete was skipped (never posted): only done-a went.
    assert.ok(!posts(rig.bridge).some((request) => request.path === '/plugin/worktree/delete-branch' && request.body?.branch === 'lane'));
    assert.deepEqual(view.progress?.did, { worktrees: 0, branches: 1, records: 0, archived: 0 });
    assert.ok(parse_repo_payload(view), 'the payload still parses');
});

test('an absorbed walk counts each forced delete as a branch and an archived tip', async () => {
    const rig = await opened();
    plan(rig, 'absorbed');
    rig.press({ verb: 'absorbed' });
    await settle();
    const view = rig.owner.slot().view!;
    assert.deepEqual(view.progress?.did, { worktrees: 0, branches: 1, records: 0, archived: 1 });
    assert.ok(parse_repo_payload(view));
});

// ── two presses ─────────────────────────────────────────────────────────────

test('cleanup and absorbed take two presses, each its own plan', async () => {
    const rig = await opened();
    rig.press({ verb: 'cleanup' });
    await settle();
    assert.deepEqual(posts(rig.bridge), []);
    assert.match(rig.owner.slot().view!.notice!, /CLEANUP takes two presses/);

    plan(rig, 'absorbed');
    rig.press({ verb: 'cleanup' });
    await settle();
    assert.deepEqual(posts(rig.bridge), [], 'an ABSORBED plan does not arm CLEANUP');

    rig.press({ verb: 'plan', plan: 'cleanup' });
    rig.press({ verb: 'cleanup' });
    await settle();
    assert.deepEqual(posts(rig.bridge), [], 'a plan nobody drew arms nothing');

    rig.press({ verb: 'plan', plan: null });
    assert.equal(rig.owner.slot().view!.plan, null, 'CANCEL takes the sheet down');
});

// ── rule 3: one walk at a time ──────────────────────────────────────────────

test('rule 3: a second verb during a walk is refused', async () => {
    const rig = await opened();
    plan(rig, 'cleanup');
    let release!: () => void;
    rig.bridge.hold = new Promise((resolve) => { release = resolve; });
    rig.press({ verb: 'cleanup' });
    await settle();
    assert.equal(posts(rig.bridge).length, 1);
    const during = rig.owner.slot().view!;
    assert.equal(during.verbs.find((verb) => verb.id === 'cleanup')!.running, true);
    assert.ok(during.verbs.every((verb) => !verb.ok), 'every verb draws off');

    for (const value of [
        { verb: 'cleanup' }, { verb: 'absorbed' }, { verb: 'prune' }, { verb: 'fetch' },
        { verb: 'plan', plan: 'absorbed' }, { verb: 'restore', branch: 'agent/old' }, { verb: 'repo', repo: 'lib-3c4d' },
    ]) {
        rig.press(value);
    }
    await settle();
    assert.equal(posts(rig.bridge).length, 1, 'nothing else was sent');
    assert.match(rig.owner.slot().view!.notice!, /refused: CLEANUP is running/);

    rig.bridge.hold = null;
    release();
    await settle();
    assert.equal(posts(rig.bridge).length, 4, 'the walk finished alone');
    assert.equal(rig.owner.slot().view!.verbs.find((verb) => verb.id === 'cleanup')!.running, false);
});

test('rule 3: a second press during the re-read is already refused', async () => {
    const rig = await opened();
    plan(rig, 'cleanup');
    rig.press({ verb: 'cleanup' });
    rig.press({ verb: 'cleanup' });
    await settle();
    const deletes = posts(rig.bridge).filter((request) => request.body?.branch === 'done-a');
    assert.equal(deletes.length, 1, 'one walk, one delete each');
});

// ── the other verbs ─────────────────────────────────────────────────────────

test('fetch posts once and re-reads; prune walks the prune step alone', async () => {
    const stale = {
        path: '~/worktrees/app/gone', branch: null, head: 'abc1234', detached: false, managed: true, is_main: false,
        dirty: null, prunable: true, prunable_reason: 'gone', locked: false,
    };
    const rig = await opened((() => {
        const bridge = make_bridge();
        bridge.branches = doc({ worktrees: [stale] });
        return bridge;
    })());
    rig.press({ verb: 'fetch' });
    await settle();
    assert.deepEqual(posts(rig.bridge).map((request) => request.path), ['/plugin/worktree/fetch']);

    rig.press({ verb: 'prune' });
    await settle();
    assert.deepEqual(posts(rig.bridge).map((request) => request.path), ['/plugin/worktree/fetch', '/plugin/worktree/prune-worktrees']);
    assert.deepEqual(rig.owner.slot().view!.progress?.did, { worktrees: 0, branches: 0, records: 1, archived: 0 }, 'a prune counts the records it dropped');
});

test('restore posts only a tip the archive holds', async () => {
    const rig = await opened();
    rig.press({ verb: 'restore', branch: 'agent/nope' });
    await settle();
    assert.deepEqual(posts(rig.bridge), []);
    assert.match(rig.owner.slot().view!.notice!, /no archived tip for agent\/nope/);
    rig.press({ verb: 'restore', branch: 'agent/old' });
    await settle();
    assert.deepEqual(posts(rig.bridge).map((request) => [request.path, request.body?.branch]),
        [['/plugin/worktree/restore-branch', 'agent/old']]);
});

test('repo switches the poll to a named repository, and refuses a key the plugin never named', async () => {
    const rig = await opened();
    rig.press({ verb: 'repo', repo: 'zzz-9999' });
    assert.match(rig.owner.slot().view!.notice!, /no repository zzz-9999/);
    const before = rig.bridge.log.length;
    rig.press({ verb: 'repo', repo: 'lib-3c4d' });
    await settle();
    const after = rig.bridge.log.slice(before);
    assert.ok(after.some((request) => request.path === '/plugin/worktree/branches' && request.query === 'repo=lib-3c4d'));
    assert.equal(rig.owner.slot().view!.repo, 'lib-3c4d');
    rig.press({ verb: 'close' });
    assert.equal(rig.timers.live(), 0, 'the old poll did not survive the switch');
});

// ── a directory that is not a git repository ────────────────────────────────

test('a mixed list: the switcher lists /repos `repos` only, and the skipped directory is never asked', async () => {
    const bridge = make_bridge();
    // `repos.py` lists a configured path that is not a git checkout under `skipped`, with no key.
    bridge.repos = { ...TWO_REPOS, skipped: [{ entry: '~/notes', reason: 'not a git checkout' }] };
    const rig = await opened(bridge);
    assert.deepEqual(rig.owner.slot().view!.repos, [{ key: 'app-1a2b', label: 'app' }, { key: 'lib-3c4d', label: 'lib' }]);

    const sent = rig.bridge.log.length;
    rig.press({ verb: 'repo', repo: 'notes' });
    assert.match(rig.owner.slot().view!.notice!, /no repository notes on this bridge/);
    // A path is no key at all: dropped at the gate like every malformed value (rule 4), the office
    // never sends one (its switcher draws keys).
    for (const repo of ['~/notes', '/srv/notes']) assert.equal(rig.press({ verb: 'repo', repo }), true);
    await settle();
    assert.deepEqual(rig.bridge.log.slice(sent), [], 'not one request for the skipped directory');
    assert.equal(rig.owner.slot().view!.repo, 'app-1a2b', 'still on the default repository');
});

test('no git repository at all: the view says so, and no verb sends a POST', async () => {
    const bridge = make_bridge();
    bridge.branches = not_a_repository_document(NOW_S);
    bridge.repos = {
        repos: [{ key: 'notes-5e6f', label: 'notes', path: '~/notes', default: true }],
        default: 'notes-5e6f',
        skipped: [{ entry: '~/notes', reason: 'not a git checkout' }],
    };
    const rig = await opened(bridge);
    const view = rig.owner.slot().view!;
    assert.equal(view.status, 'error');
    assert.equal(view.error, NOT_A_REPOSITORY);
    assert.deepEqual(view.islands, []);
    assert.ok(view.verbs.every((verb) => !verb.ok && verb.why === NOT_A_REPOSITORY));

    for (const press of [
        { verb: 'fetch' },
        { verb: 'plan', plan: 'cleanup' },
        { verb: 'plan', plan: 'absorbed' },
        { verb: 'cleanup' },
        { verb: 'absorbed' },
        { verb: 'prune' },
        { verb: 'restore', branch: 'agent/old' },
    ]) {
        rig.press(press);
        await settle();
        rig.owner.slot();
        assert.ok(rig.owner.slot().view!.notice, `${JSON.stringify(press)} says why it did nothing`);
    }
    assert.deepEqual(posts(rig.bridge), [], 'not one POST');
    assert.equal(rig.owner.slot().view!.plan, null, 'no plan was published');
});

// ── rule 4: one door ────────────────────────────────────────────────────────

test('a malformed value is handled and ignored; another action is not ours', async () => {
    const rig = await opened();
    const sent = rig.bridge.log.length;
    const changes = rig.changes();
    for (const value of ['', 'not json', '{"verb":"nuke"}', '{"verb":"cleanup","force":true}', '{"verb":"restore","branch":"--all"}']) {
        assert.equal(rig.owner.handle_action('repo', value), true, value);
    }
    assert.equal(rig.owner.handle_action('repo', null), true);
    assert.equal(rig.owner.handle_action('repo'), true);
    await settle();
    assert.equal(rig.bridge.log.length, sent, 'not one request');
    assert.equal(rig.changes(), changes, 'not one redraw');
    assert.equal(rig.owner.slot().view!.notice, null);
    assert.equal(rig.owner.handle_action('closed', '{"verb":"open"}'), false);
    assert.equal(rig.owner.handle_action('kill', 'wt-lane'), false);
});
