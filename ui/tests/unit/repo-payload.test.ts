import test from 'node:test';
import assert from 'node:assert/strict';
import {
    build_harbor_view,
    cleanup_item_count,
    island_action_availability,
    plan_absorbed,
    plan_cleanup,
} from '../../src/engine/terminal/harbor-logic.ts';
import {
    REPO_LIMITS,
    build_repo_payload,
    parse_repo_payload,
    parse_repo_request,
    parse_repo_slot,
    type RepoPayloadExtra,
    type RepoProgress,
} from '../../src/engine/terminal/repo-payload.ts';
import { HARBOR_FLAGS } from '../../src/config/harbor-flags.ts';
import type { BranchRow, HarborState, WorktreeInfo } from '../../src/agent-rack/worktree-client.ts';
import { NOT_A_REPOSITORY, not_a_repository_document } from '../fixtures/not-a-repository.ts';

// ── fixture: 106 clean rows ─────────────────────────────────────────────────
//
// Every shape CLEANUP takes: 80 ref-only branches in main (`-d`), 20 clean
// managed trees (remove, then delete), 6 trees outside the managed root the
// plugin cleared (remove, then delete), and one stale worktree record (prune).

const NOW_MS = 1_788_700_000_000;
const NOW_S = NOW_MS / 1000;

function branch(name: string, overrides: Partial<BranchRow> = {}): BranchRow {
    return {
        branch: name,
        sha: 'abc1234',
        session: `wt-${name.replace(/[^A-Za-z0-9_-]/g, '-')}`,
        is_base: false,
        committed_at: NOW_S - 9 * 86_400,
        author: 'op',
        subject: `work on ${name}`,
        ahead: 0,
        behind: 4,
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

const MAIN = branch('main', {
    is_base: true,
    behind: 0,
    upstream: { ref: 'origin/main', remote: 'origin', branch: 'main', kind: 'own', ahead: 0, behind: 0, gone: false },
    worktree: { path: '~/code/app', managed: false, is_main: true, dirty: false, prunable: false, locked: false },
    delete_verdict: 'refused',
    delete_reason: 'the base branch',
});

const REF_ONLY = Array.from({ length: 80 }, (_, i) => branch(`done-${String(i).padStart(3, '0')}`));
const MANAGED = Array.from({ length: 20 }, (_, i) => {
    const name = `lane-${String(i).padStart(2, '0')}`;
    const path = `~/worktrees/app/${name}`;
    return branch(name, {
        worktree: { path, managed: true, is_main: false, dirty: false, prunable: false, locked: false },
        delete_verdict: 'refused',
        delete_reason: `checked out at ${path} — remove the worktree first`,
        worktree_removable: true,
    });
});
const OUTSIDE = Array.from({ length: 6 }, (_, i) => {
    const name = `scratch-${i}`;
    return branch(name, {
        worktree: { path: `/private/tmp/${name}`, managed: false, is_main: false, dirty: false, prunable: false, locked: false, occupied_by: [] },
        delete_verdict: 'refused',
        delete_reason: 'checked out elsewhere',
        worktree_removable_outside: true,
    });
});
const ROWS = [MAIN, ...REF_ONLY, ...MANAGED, ...OUTSIDE];

const tree_of = (row: BranchRow): WorktreeInfo => ({
    path: row.worktree!.path, branch: row.branch, head: row.sha, detached: false,
    managed: row.worktree!.managed, is_main: row.worktree!.is_main, dirty: row.worktree!.dirty,
    prunable: false, prunable_reason: null, locked: false,
});
const STALE: WorktreeInfo = {
    path: '~/worktrees/app/gone', branch: null, head: 'abc1234', detached: false, managed: true, is_main: false,
    dirty: null, prunable: true, prunable_reason: 'gitdir file points to non-existent location', locked: false,
};

const STATE: HarborState = {
    status: 'ready', generated_at: NOW_S - 2, age_seconds: 2, error: null,
    git_ok: true, git_error: null, base: 'main', pr_remote: 'origin',
    capabilities: { ahead_behind: true }, repo: '~/code/app', stash_count: 0,
    fetch: { status: 'idle', step: null, error: null, at: NOW_S - 60 },
    pr_index: { fetched_at: NOW_S - 60, count: 0, error: null, stale: false, refreshing: false, truncated: false },
    brief: { status: 'idle', step: null, done: 0, total: 0, cost_usd: 0, note: null, error: null, at: null, count: 0, model: 'haiku' },
    branches: ROWS,
    worktrees: [...ROWS.filter((row) => row.worktree).map(tree_of), STALE],
    remote_branches: [], remote_error: null,
    archived: [{ branch: 'agent/old-lane', oid: 'f'.repeat(40), sha: 'fffffff', subject: 'old lane', committed_at: NOW_S - 3 * 86_400 }],
};

function view_of(state: HarborState = STATE) {
    return build_harbor_view(state, true, [], null, NOW_MS, HARBOR_FLAGS.max_islands);
}

function extra(overrides: Partial<RepoPayloadExtra> = {}): RepoPayloadExtra {
    return {
        repo: 'app-1a2b', repos: [{ key: 'app-1a2b', label: 'app' }], plan_verb: null, progress: null,
        walking: null, fetch_posting: false, notice: null, now_s: NOW_S, ...overrides,
    };
}

// ── the projection ──────────────────────────────────────────────────────────

test('the fixture is 106 clean rows and one stale record', () => {
    const view = view_of();
    assert.equal(view.counts.clean, 106);
    assert.equal(view.counts.needs_you + view.counts.in_use + view.counts.absorbed, 0);
    assert.equal(view.counts.prunable, 1);
});

const AUTO = {
    on: true, wait_hours: 24, no_work_wait_hours: 72, per_pass: 5, today: 12, next_pass_at: NOW_S + 60,
    removed: Array.from({ length: 30 }, (_, i) => ({ at: NOW_S - i, branch: `gone-${i}`, how: 'squash', pr: i })),
    last_pass: {
        at: NOW_S - 60, removed: 5, waiting: 2, stopped: 'feat/x: fatal: no',
        kept: [
            { branch: 'feat/lamp', path: '~/w/feat-lamp', code: 'ignored', reason: 'would lose .env' },
            { branch: null, path: '~/w/loose', code: 'detached', reason: 'no branch is checked out' },
        ],
    },
};

test('the automatic cleanup is on the payload with every kept tree’s reason, and absent while it is off', () => {
    const payload = build_repo_payload(view_of({ ...STATE, auto_cleanup: AUTO }), extra());
    assert.deepEqual(parse_repo_payload(payload), payload);
    assert.equal(payload.auto_cleanup?.headline, 'AUTO-CLEANED 12 TODAY · KEPT 2 · 2 NEXT · STOPPED');
    assert.equal(payload.auto_cleanup?.stopped, 'feat/x: fatal: no');
    assert.deepEqual(payload.auto_cleanup?.kept, [
        { branch: 'feat/lamp', reason: 'would lose .env' },
        { branch: '~/w/loose', reason: 'no branch is checked out' },
    ]);
    assert.equal(payload.auto_cleanup?.removed.length, REPO_LIMITS.auto_removed);
    for (const auto_cleanup of [undefined, null, { ...AUTO, on: false, today: 0 }]) {
        assert.ok(!('auto_cleanup' in build_repo_payload(view_of({ ...STATE, auto_cleanup }), extra())));
    }
});

test('automatic pins never push a forced one past the cap', () => {
    const tip = STATE.archived[0];
    const pins = Array.from({ length: REPO_LIMITS.archived }, (_, i) => ({ ...tip, branch: `auto-${i}`, auto: true }));
    const payload = build_repo_payload(view_of({ ...STATE, archived: [...pins, tip] }), extra());
    assert.equal(payload.archived.length, REPO_LIMITS.archived);
    assert.deepEqual([payload.archived[0].branch, payload.archived[0].auto, payload.archived[1].auto], ['agent/old-lane', undefined, true]);
    assert.deepEqual(parse_repo_payload(payload), payload);
});

test('a pass that ran redraws the view; the clock alone does not', () => {
    const signature = (auto_cleanup: typeof AUTO) => view_of({ ...STATE, auto_cleanup }).signature;
    assert.equal(signature(AUTO), signature({ ...AUTO, next_pass_at: NOW_S + 900 }));
    assert.notEqual(signature(AUTO), signature({ ...AUTO, last_pass: { ...AUTO.last_pass, at: NOW_S } }));
});

test('every count and every gate is the planner’s, on 106 clean rows', () => {
    const view = view_of();
    const plan = plan_cleanup(view);
    const payload = build_repo_payload(view, extra({ plan_verb: 'cleanup' }));

    assert.deepEqual(payload.counts, {
        clean: view.counts.clean, absorbed: view.counts.absorbed, needs_you: view.counts.needs_you,
        in_use: view.counts.in_use, prunable: view.counts.prunable, archived: 1,
    });
    const verb = (id: string) => payload.verbs.find((entry) => entry.id === id)!;
    assert.deepEqual(payload.verbs.map((entry) => entry.id), ['fetch', 'cleanup', 'absorbed', 'prune']);
    assert.equal(verb('cleanup').count, cleanup_item_count(plan));
    assert.equal(verb('cleanup').count, 80 + 20 + 6 + 1, 'items, not steps: a removed tree is one');
    assert.equal(verb('absorbed').count, cleanup_item_count(plan_absorbed(view)));
    assert.equal(verb('prune').count, 1);
    for (const [id, planner_id] of [['fetch', 'fetch'], ['cleanup', 'cleanup'], ['absorbed', 'delete_absorbed'], ['prune', 'prune']] as const) {
        const answer = island_action_availability(view, null, planner_id, NOW_S);
        assert.equal(verb(id).ok, answer.ok, id);
        assert.equal(verb(id).why, answer.ok ? null : answer.why, id);
    }

    assert.ok(payload.plan);
    assert.equal(payload.plan.total, cleanup_item_count(plan));
    assert.deepEqual(payload.plan.delete_branches, plan.delete_branches);
    assert.deepEqual(payload.plan.remove_worktrees, plan.remove_worktrees);
    assert.deepEqual(payload.plan.remove_outside, plan.remove_outside);
    assert.deepEqual(payload.plan.prune, plan.prune);
    assert.equal(payload.plan.truncated, false);
    assert.deepEqual(payload.plan.refused, [{ reason: 'the base branch', count: 1, sample: ['main'] }]);
});

test('islands are main and the capped map, with the rest as overflow', () => {
    const view = view_of();
    const payload = build_repo_payload(view, extra());
    assert.equal(payload.islands.length, 1 + HARBOR_FLAGS.max_islands);
    assert.equal(payload.islands[0].band, 'main');
    assert.equal(payload.overflow, 106 - HARBOR_FLAGS.max_islands);
    const first = view.shown[0];
    assert.deepEqual(payload.islands[1], {
        key: first.key, branch: first.branch, band: 'clean', verdict: first.verdict,
        agents: 0, pr_number: null, pr_state: null, has_worktree: first.worktree !== null,
    });
    // The planner's cap is the one that bites: the map's own bound sits above it.
    assert.ok(REPO_LIMITS.islands > HARBOR_FLAGS.max_islands + 1);
});

test('what it builds parses back unchanged', () => {
    const payload = build_repo_payload(view_of(), extra({
        plan_verb: 'cleanup',
        progress: { verb: 'cleanup', done: 3, total: 9, failures: [{ label: 'delete x', error: 'refused' }] },
    }));
    assert.deepEqual(parse_repo_payload(JSON.parse(JSON.stringify(payload))), payload);
    assert.deepEqual(parse_repo_slot({ open: true, view: payload }), { open: true, view: payload });
    assert.deepEqual(parse_repo_slot({ open: false, view: null }), { open: false, view: null });
});

test('a walk turns every verb off, and its own verb reads as running', () => {
    const payload = build_repo_payload(view_of(), extra({ walking: 'cleanup' }));
    for (const verb of payload.verbs) {
        assert.equal(verb.ok, false, verb.id);
        assert.equal(verb.why, 'CLEANUP is running');
    }
    assert.deepEqual(payload.verbs.filter((verb) => verb.running).map((verb) => verb.id), ['cleanup']);
});

test('the payload reports upstream lag and keeps CLEANUP and PRUNE available', () => {
    const behind = {
        ...STATE,
        branches: [{ ...MAIN, upstream: { ...MAIN.upstream!, behind: 3 } }, ...ROWS.slice(1)],
    };
    const payload = build_repo_payload(view_of(behind), extra());
    const verb = (id: string) => payload.verbs.find((entry) => entry.id === id)!;
    assert.equal(payload.base_behind_remote, 3);
    assert.equal(verb('cleanup').ok, true);
    assert.equal(verb('prune').ok, true);
});

test('what does not fit is clipped and said, never dropped silently', () => {
    const long = 'x'.repeat(5000);
    const many = Array.from({ length: REPO_LIMITS.plan_items + 5 }, (_, i) => branch(`b-${i}`));
    const state = { ...STATE, branches: [MAIN, ...many], worktrees: [], error: long, git_ok: false, git_error: long };
    const payload = build_repo_payload(view_of(state), extra({ plan_verb: 'cleanup', notice: long }));
    assert.ok(payload.error!.length <= REPO_LIMITS.text);
    assert.ok(payload.notice!.length <= REPO_LIMITS.text);
    assert.equal(payload.plan!.delete_branches.length, REPO_LIMITS.plan_items);
    assert.equal(payload.plan!.truncated, true);
    assert.equal(payload.plan!.total, REPO_LIMITS.plan_items + 5);
    assert.ok(parse_repo_payload(payload), 'a clipped payload still parses');
});

test('a directory that is not a git repository: an error a person can read, nothing to count, every verb off', () => {
    const view = view_of(not_a_repository_document(NOW_S));
    const payload = build_repo_payload(view, extra({ repo: 'notes-1a2b', repos: [{ key: 'notes-1a2b', label: 'notes' }] }));

    assert.equal(payload.status, 'error');
    assert.equal(payload.error, NOT_A_REPOSITORY);
    assert.match(payload.error!, /not a git repository/);
    assert.doesNotMatch(payload.error!, /fatal|\.git\b|parent directories/, 'the fact, not git\'s line');
    assert.deepEqual(payload.islands, []);
    assert.equal(payload.overflow, 0);
    assert.deepEqual(payload.counts, { clean: 0, absorbed: 0, needs_you: 0, in_use: 0, prunable: 0, archived: 0 });
    assert.deepEqual(payload.archived, []);
    assert.deepEqual(payload.verbs.map((verb) => verb.id), ['fetch', 'cleanup', 'absorbed', 'prune']);
    for (const verb of payload.verbs) {
        assert.equal(verb.ok, false, verb.id);
        assert.equal(verb.count, 0, verb.id);
        assert.equal(verb.why, NOT_A_REPOSITORY, `${verb.id} says why it is off`);
    }
    assert.deepEqual(parse_repo_payload(JSON.parse(JSON.stringify(payload))), payload);
});

// ── the parse ───────────────────────────────────────────────────────────────

test('a finished walk\'s `did` is optional and bounded', () => {
    const done: RepoProgress = { verb: 'cleanup', done: 44, total: 44, failures: [] };
    const did = { worktrees: 21, branches: 23, records: 0, archived: 0 };
    const payload = build_repo_payload(view_of(), extra({ progress: { ...done, did } }));
    assert.deepEqual(payload.progress?.did, did);
    assert.deepEqual(parse_repo_payload(JSON.parse(JSON.stringify(payload))), payload, 'with it: parses back unchanged');

    const older = build_repo_payload(view_of(), extra({ progress: { verb: 'cleanup', done: 44, total: 44, failures: [] } }));
    assert.ok(!('did' in older.progress!), 'an older host sends none, and none is invented');
    assert.ok(parse_repo_payload(older), 'without it: still parses');

    const with_did = (value: unknown, over: Record<string, unknown> = {}) =>
        parse_repo_payload({ ...payload, progress: { ...done, ...over, did: value } });
    assert.equal(with_did({ ...did, surprise: 1 }), null, 'strict: no kind it does not name');
    assert.equal(with_did({ ...did, records: -1 }), null);
    assert.equal(with_did({ ...did, records: 1.5 }), null);
    assert.equal(with_did({ ...did, records: REPO_LIMITS.walk_count + 1 }), null, 'one kind past its bound');
    assert.equal(with_did({ worktrees: 0, branches: 1, records: 0, archived: 2 }), null, 'more archived than branches deleted');
    assert.equal(with_did(did, { done: 40 }), null, 'more worktrees and branches than steps walked');
    assert.ok(with_did({ worktrees: 0, branches: 0, records: REPO_LIMITS.walk_count, archived: 0 }, { done: 1, total: 1 }),
        'one prune step may drop many records');

    const clipped = build_repo_payload(view_of(), extra({
        progress: { ...done, did: { worktrees: 0, branches: 2, records: REPO_LIMITS.walk_count + 5, archived: 3 } },
    }));
    assert.deepEqual(clipped.progress?.did, { worktrees: 0, branches: 2, records: REPO_LIMITS.walk_count, archived: 2 },
        'what it builds is clipped to what parses');
    assert.ok(parse_repo_payload(clipped));
});

test('parse_repo_payload refuses an over-long array and a wrong band', () => {
    const payload = build_repo_payload(view_of(), extra());
    const too_many = Array.from({ length: REPO_LIMITS.islands + 1 }, () => payload.islands[1]);
    assert.equal(parse_repo_payload({ ...payload, islands: too_many }), null);
    const too_many_archived = Array.from({ length: REPO_LIMITS.archived + 1 }, () => payload.archived[0]);
    assert.equal(parse_repo_payload({ ...payload, archived: too_many_archived }), null);
    const wrong_band = payload.islands.map((island, i) => (i === 1 ? { ...island, band: 'atoll' } : island));
    assert.equal(parse_repo_payload({ ...payload, islands: wrong_band }), null);
    assert.equal(parse_repo_payload({ ...payload, error: 'e'.repeat(REPO_LIMITS.text + 1) }), null);
    assert.equal(parse_repo_payload({ ...payload, surprise: true }), null, 'strict: no key it does not name');
    assert.equal(parse_repo_slot({ open: true, view: { ...payload, islands: wrong_band } }), null);
    assert.equal(parse_repo_slot({ open: 'yes', view: null }), null);
});

test('parse_repo_request: one strict shape per verb', () => {
    assert.deepEqual(parse_repo_request('{"verb":"open"}'), { verb: 'open' });
    assert.deepEqual(parse_repo_request('{"verb":"open","repo":"app-1a2b"}'), { verb: 'open', repo: 'app-1a2b' });
    assert.deepEqual(parse_repo_request({ verb: 'plan', plan: 'absorbed' }), { verb: 'plan', plan: 'absorbed' });
    assert.deepEqual(parse_repo_request('{"verb":"plan","plan":null}'), { verb: 'plan', plan: null });
    assert.deepEqual(parse_repo_request('{"verb":"restore","branch":"agent/lane"}'), { verb: 'restore', branch: 'agent/lane' });
    assert.deepEqual(parse_repo_request('{"verb":"cleanup"}'), { verb: 'cleanup' });

    const refused: unknown[] = [
        null, undefined, '', 'not json', '[]', '{}', 42,
        '{"verb":"nuke"}',
        '{"verb":"cleanup","branch":"x"}',
        '{"verb":"absorbed","plan":"absorbed"}',
        '{"verb":"repo"}',
        '{"verb":"repo","repo":"../etc"}',
        '{"verb":"plan","plan":"prune"}',
        '{"verb":"plan"}',
        '{"verb":"restore"}',
        '{"verb":"restore","branch":""}',
        '{"verb":"restore","branch":"--force"}',
        JSON.stringify({ verb: 'restore', branch: 'b'.repeat(REPO_LIMITS.name + 1) }),
        JSON.stringify({ verb: 'open', pad: 'p'.repeat(REPO_LIMITS.request) }),
    ];
    for (const value of refused) assert.equal(parse_repo_request(value), null, String(value));
});
