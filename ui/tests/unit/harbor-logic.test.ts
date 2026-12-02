import test from 'node:test';
import assert from 'node:assert/strict';
import {
    FETCH_STEPS,
    build_harbor_view,
    cleanup_item_count,
    disposition_of,
    fetch_step_view,
    harbor_signature,
    island_action_availability,
    island_for_cwd,
    island_kind,
    landed_of,
    archived_views,
    lines_for,
    marker_state,
    plan_absorbed,
    plan_cleanup,
    plan_scuttle,
    readout_for,
    remote_action_availability,
    remote_branch_views,
    short_age,
    stale_fetch_reason,
    triage_terms,
    verdict_line,
    withhold_islands,
} from '../../src/engine/terminal/harbor-logic.ts';
import type {
    BranchRow,
    HarborState,
    RemoteBranchRow,
    WorktreeInfo,
} from '../../src/agent-rack/worktree-client.ts';
import type { PortSnapshotRow } from '../../src/engine/terminal/terminal-status-logic.ts';
import type { LiveAgent } from '../../src/engine/terminal/live-agents-client.ts';
import type { HarborActionId, IslandAgent, IslandView } from '../../src/engine/terminal/harbor-types.ts';

// ── the fixture: one busy repository's shape, measured 2026-09-05 ──────────
//
// 41 local branches; 25 worktrees = main + 21 of another tool's agent
// `~/agent-workspaces/*` trees (unmanaged) + 3 plugin-managed
// `~/worktrees/my-app/*`; 36 non-main branches are ancestors of main
// (`ahead == 0`), 14 of them held by no checkout — the deletable set; and
// three branches whose PR is MERGED yet carry a commit main lacks, which must
// never read as deletable.

const NOW_MS = 1_788_700_000_000;
const NOW_S = NOW_MS / 1000;
const MAIN_PATH = '~/code/my-app';
const HOME = '/Users/u';

function branch(overrides: Partial<BranchRow> & { branch: string }): BranchRow {
    const name = overrides.branch;
    return {
        sha: 'abc1234',
        session: `wt-${name.replace(/[^A-Za-z0-9_-]/g, '-')}`,
        is_base: false,
        committed_at: NOW_S - 21 * 86_400,
        author: 'op',
        subject: `work on ${name}`,
        ahead: 0,
        behind: 40,
        merged: true,
        upstream: {
            ref: `origin/${name}`, remote: 'origin', branch: name, kind: 'own',
            ahead: 0, behind: 0, gone: false,
        },
        worktree: null,
        pr: null,
        pr_job: null,
        delete_verdict: 'ok',
        delete_reason: null,
        ...overrides,
    };
}

function unmanaged_tree(name: string): BranchRow['worktree'] {
    return {
        path: `~/agent-workspaces/${name}/my-app`, managed: false, is_main: false,
        dirty: false, prunable: false, locked: false,
    };
}

function managed_tree(name: string): BranchRow['worktree'] {
    return {
        path: `~/worktrees/my-app/${name}`, managed: true, is_main: false,
        dirty: false, prunable: false, locked: false,
    };
}

const held = (path: string, managed: boolean): Pick<BranchRow, 'delete_verdict' | 'delete_reason' | 'worktree_removable'> =>
    managed
        ? { delete_verdict: 'refused', delete_reason: `checked out at ${path} — remove the worktree first`, worktree_removable: true }
        : { delete_verdict: 'refused', delete_reason: `checked out at ${path} — that worktree is not ours to remove` };

function unmanaged_row(name: string, extra: Partial<BranchRow> = {}): BranchRow {
    const worktree = unmanaged_tree(name);
    return branch({ branch: name, worktree, ...held(worktree!.path, false), ...extra });
}

function managed_row(name: string, extra: Partial<BranchRow> = {}): BranchRow {
    const worktree = managed_tree(name);
    return branch({ branch: name, worktree, ...held(worktree!.path, true), ...extra });
}

const MAIN = branch({
    branch: 'main', is_base: true, ahead: 0, behind: 0, merged: true,
    upstream: { ref: 'origin/main', remote: 'origin', branch: 'main', kind: 'own', ahead: 0, behind: 3, gone: false },
    worktree: { path: MAIN_PATH, managed: false, is_main: true, dirty: true, prunable: false, locked: false },
    delete_verdict: 'refused', delete_reason: "'main' is the base branch and is never deleted from here",
});

// 19 merged, held by another tool's agent trees.
const WS_MERGED = Array.from({ length: 19 }, (_, i) => {
    const n = String(i + 1).padStart(2, '0');
    return unmanaged_row(`ws-${n}`);
});
// 3 merged, held by plugin-managed trees.
const MANAGED = ['fix-nav', 'fix-tint', 'fix-pdf'].map((name) => managed_row(name));
// 2 unmerged, held: one of the PR-merged-but-ahead three, and a real feature.
const UNMERGED_HELD = [
    unmanaged_row('add-search-index', {
        ahead: 1, behind: 86, merged: false,
        pr: { number: 16, state: 'merged', url: 'https://github.com/x/pull/16', draft: false, merged_at: '2026-06-01T00:00:00Z' },
    }),
    unmanaged_row('feat/cache-everything', {
        ahead: 12, behind: 5, merged: false, worktree: { ...unmanaged_tree('cache')!, dirty: true },
    }),
];
// 2 unmerged rocks — the other two PR-merged-but-ahead branches.
const ROCKS = [
    branch({
        branch: 'add-csv-import', ahead: 1, behind: 140, merged: false,
        pr: { number: 10, state: 'merged', url: 'https://github.com/x/pull/10', draft: false, merged_at: '2026-03-01T00:00:00Z' },
        delete_verdict: 'needs_force', delete_reason: '1 commit is not on main',
    }),
    branch({
        branch: 'upgrade-legacy-api', ahead: 2, behind: 200, merged: false,
        pr: { number: 6, state: 'merged', url: 'https://github.com/x/pull/6', draft: false, merged_at: '2026-02-01T00:00:00Z' },
        delete_verdict: 'needs_force', delete_reason: '2 commits are not on main',
    }),
];
// 14 merged atolls, nobody home — with every upstream shape a real repository has.
const ATOLLS = Array.from({ length: 14 }, (_, i) => {
    const n = String(i + 1).padStart(2, '0');
    const name = `old-${n}`;
    const row = branch({ branch: name });
    if (i === 0) row.upstream = { ...row.upstream!, gone: true };
    if (i === 1) row.upstream = { ref: `mirror/${name}`, remote: 'mirror', branch: name, kind: 'own', ahead: 0, behind: 0, gone: false };
    if (i >= 2 && i < 9) row.upstream = { ref: 'origin/main', remote: 'origin', branch: 'main', kind: 'base', ahead: 0, behind: 40, gone: false };
    if (i === 9) row.upstream = null;
    if (i === 10) row.pr = { number: 3, state: 'merged', url: 'https://github.com/x/pull/3', draft: false, merged_at: '2026-01-01T00:00:00Z' };
    return row;
});

const ROWS: BranchRow[] = [MAIN, ...WS_MERGED, ...MANAGED, ...UNMERGED_HELD, ...ROCKS, ...ATOLLS];

function info(row: BranchRow): WorktreeInfo {
    const tree = row.worktree!;
    return {
        path: tree.path, branch: row.branch, head: row.sha, detached: false,
        managed: tree.managed, is_main: tree.is_main, dirty: tree.dirty,
        prunable: tree.prunable, prunable_reason: null, locked: tree.locked,
    };
}

const WORKTREES: WorktreeInfo[] = ROWS.filter((row) => row.worktree).map(info);

/** The remote-only tier: branches with no local ref, so no island. Landed,
 *  unlanded, unmeasurable and one with a PR — the four shapes it can carry. */
const REMOTE_ROWS: RemoteBranchRow[] = [
    {
        ref: 'origin/retry-queue', remote: 'origin', branch: 'retry-queue',
        sha: 'aaaa1111', committed_at: NOW_S - 30 * 86_400, author: 'U', subject: 'feed',
        ahead: 0, behind: 240, merged: true, pr: null,
        scuttle_verdict: 'clear', scuttle_reason: null,
    },
    {
        ref: 'origin/feat/dark-mode', remote: 'origin', branch: 'feat/dark-mode',
        sha: 'bbbb2222', committed_at: NOW_S - 2 * 86_400, author: 'U', subject: 'dark mode',
        ahead: 0, behind: 2, merged: true,
        pr: { number: 32, state: 'merged', url: 'https://github.com/x/pull/32', draft: false, merged_at: null },
        scuttle_verdict: 'clear', scuttle_reason: null,
    },
    {
        ref: 'origin/unlanded-thing', remote: 'origin', branch: 'unlanded-thing',
        sha: 'cccc3333', committed_at: NOW_S - 10 * 86_400, author: 'U', subject: 'wip',
        ahead: 2, behind: 10, merged: false, pr: null,
        scuttle_verdict: 'refused', scuttle_reason: 'has work its remote\'s base does not — not a cleanup',
    },
    {
        ref: 'mirror/mirror-only', remote: 'mirror', branch: 'mirror-only',
        sha: 'dddd4444', committed_at: NOW_S - 90 * 86_400, author: 'U', subject: 'old',
        ahead: null, behind: null, merged: null, pr: null,
        scuttle_verdict: 'refused', scuttle_reason: 'could not measure this branch against its remote\'s base — fetch, then look again',
    },
];

const STATE: HarborState = {
    status: 'ready', generated_at: NOW_S - 2, age_seconds: 2, error: null,
    git_ok: true, git_error: null, base: 'main', pr_remote: 'origin',
    capabilities: { ahead_behind: true }, repo: MAIN_PATH, stash_count: 1,
    fetch: { status: 'idle', step: null, error: null, at: NOW_S - 4 * 3600 },
    pr_index: { fetched_at: NOW_S - 2 * 3600, count: 32, error: null, stale: false, refreshing: false, truncated: false },
    brief: { status: 'idle', step: null, done: 0, total: 0, cost_usd: 0, note: null, error: null, at: null, count: 0, model: 'haiku' },
    branches: ROWS, worktrees: WORKTREES,
    remote_branches: REMOTE_ROWS, remote_error: null, archived: [],
};

function session(overrides: Partial<PortSnapshotRow> & { session: string }): PortSnapshotRow {
    return {
        state: 'free', display: 'free', age_seconds: 30, message: null, title: null,
        attached: false, live: true, ...overrides,
    };
}

const SESSIONS: PortSnapshotRow[] = [
    // Name-join: the session is named for fix-nav but its pane sits elsewhere.
    session({ session: 'wt-fix-nav', display: 'busy', cwd: `${HOME}/tmp/scratch` }),
    // cwd-join, deep inside ws-03.
    session({ session: 'agent-1', display: 'attention', cwd: `${HOME}/agent-workspaces/ws-03/my-app/front-end` }),
    // Dead — its cwd is a memory.
    session({ session: 'dead-1', display: 'free', live: false, cwd: `${HOME}/agent-workspaces/ws-05/my-app` }),
    // The primary checkout is an island too.
    session({ session: 'main-shell', display: 'free', cwd: `${HOME}/code/my-app` }),
];

const LIVE: LiveAgent[] = [
    // Claude inside agent-1's pane — the same directory, the same agent.
    { pid: 1, session_id: 'a', cwd: '~/agent-workspaces/ws-03/my-app/front-end', status: 'busy', name: 'inside-agent-1', kind: 'interactive', updated_at: NOW_S - 60 },
    // A second Claude in the same tree but a different directory — a second agent.
    { pid: 2, session_id: 'b', cwd: '~/agent-workspaces/ws-03/my-app', status: 'idle', name: 'sibling', kind: 'interactive', updated_at: NOW_S - 600 },
    // Waiting on you, in a managed tree with no tmux session at all.
    { pid: 3, session_id: 'c', cwd: '~/worktrees/my-app/fix-tint', status: 'waiting', name: null, kind: 'interactive', updated_at: null },
    // No cwd, and a cwd in no checkout: nowhere to stand.
    { pid: 4, session_id: 'd', cwd: null, status: 'busy', name: 'lost', kind: null, updated_at: null },
    { pid: 5, session_id: 'e', cwd: '~/somewhere/else', status: 'busy', name: 'away', kind: null, updated_at: null },
];

const MAX = 64;

function view_of(state: HarborState | null = STATE, sessions = SESSIONS, live: LiveAgent[] | null = LIVE, max = MAX) {
    return build_harbor_view(state, state !== null, sessions, live, NOW_MS, max);
}

const by_name = <T extends { branch: string }>(islands: readonly T[]) =>
    new Map(islands.map((island) => [island.branch, island] as const));

// ── the shape of the machine ───────────────────────────────────────────────

test('the fixture matches the measured machine', () => {
    assert.equal(ROWS.length, 41);
    assert.equal(WORKTREES.length, 25);
    assert.equal(WORKTREES.filter((w) => !w.is_main && !w.managed).length, 21);
    assert.equal(WORKTREES.filter((w) => w.managed).length, 3);
    assert.equal(ROWS.filter((r) => r.merged).length, 37, '36 ancestors of main, plus main');
    assert.equal(ROWS.filter((r) => r.delete_verdict === 'ok').length, 14);
});

test('the triage on the measured machine, read by a plugin that predates it', () => {
    // 2026-09-05's plugin ships no `worktree_removable_outside`, so the 18
    // landed, clean Claude-Code trees with nobody in them are HELD: CLEANUP
    // cannot take them, and saying "clean" would promise a removal it cannot
    // do. ws-03, fix-nav and fix-tint have agents; fix-pdf is the one managed
    // tree CLEANUP can take, so it is sand with the 14 atolls.
    const view = view_of();
    const kinds = new Map<string, number>();
    for (const island of view.islands) kinds.set(island.kind, (kinds.get(island.kind) ?? 0) + 1);
    assert.deepEqual(Object.fromEntries(kinds), { main: 1, island: 25, atoll: 15 });
    assert.equal(view.main?.branch, 'main');
    assert.equal(view.counts.branches, 41);
    assert.equal(view.counts.worktrees, 25);
    assert.deepEqual([view.counts.needs_you, view.counts.in_use, view.counts.clean], [22, 3, 15]);
    assert.equal(view.counts.deletable, 14);
    assert.equal(view.counts.needs_force, 2);
    assert.equal(view.summary, '22 NEED YOU · 3 IN USE · 15 CLEAN');
    assert.equal(view.summary_title, '41 BRANCHES · 25 WORKTREES · 5 AGENTS · 4 REMOTE-ONLY',
        'the sizing totals ride the title — they decide nothing');
});

test('the same machine on today\'s plugin: the clean outside trees join CLEAN', () => {
    // The plugin clears a landed, clean, unlocked tree nobody stands in;
    // ws-03 keeps its agents, so it stays IN USE whatever the flag says.
    const rows = ROWS.map((row) => (row.branch.startsWith('ws-')
        ? { ...row, worktree_removable_outside: true as const, worktree: { ...row.worktree!, occupied_by: [] } }
        : row));
    const view = view_of({ ...STATE, branches: rows });
    assert.equal(view.summary, '4 NEED YOU · 3 IN USE · 33 CLEAN');
    assert.deepEqual(view.islands.filter((i) => i.disposition === 'needs_you').map((i) => i.branch),
        ['add-csv-import', 'add-search-index', 'feat/cache-everything', 'upgrade-legacy-api'],
        'what is left needing you is exactly the work main lacks');
    assert.deepEqual(triage_terms(view.counts).map((term) => term.id), ['needs_you', 'in_use', 'clean']);
});

test('the summary omits zero terms and never goes blank', () => {
    assert.deepEqual(triage_terms({ needs_you: 0, in_use: 2, clean: 0 }), [{ id: 'in_use', text: '2 IN USE' }]);
    const only_main = view_of({ ...STATE, branches: [MAIN], worktrees: [info(MAIN)] }, [], null);
    assert.equal(only_main.summary, '1 BRANCH', 'a harbor with no side branch still says what it has');
    assert.equal(build_harbor_view(null, false, [], null, NOW_MS, MAX).summary, '0 BRANCHES');
});

// ── the remote-only tier ───────────────────────────────────────────────────

test('remote branches are their own tier, newest first, with no island vocabulary', () => {
    const view = view_of();
    assert.equal(view.remote_branches.length, 4);
    assert.deepEqual(view.remote_branches.map((row) => row.ref),
        ['origin/feat/dark-mode', 'origin/unlanded-thing', 'origin/retry-queue',
            'mirror/mirror-only']);
    // Read-only by construction: nothing here carries a delete verb, so no
    // surface can grow a button that `git push --delete` would have to honour.
    for (const row of view.remote_branches) {
        assert.ok(!('delete_verdict' in row) && !('can_arm_delete' in row));
        assert.ok(!('worktree' in row) && !('agents' in row));
    }
});

test('remote readout prints what varies: unlanded, behind, PR — never `merged`', () => {
    const by_ref = new Map(view_of().remote_branches.map((row) => [row.ref, row] as const));
    // Landed and quiet: `merged` is the section's premise (31 of 31 here), so
    // printing it per row would be wallpaper.
    assert.equal(by_ref.get('origin/retry-queue')?.readout, '↓240 behind');
    assert.equal(by_ref.get('origin/feat/dark-mode')?.readout, '↓2 behind · PR #32 merged');
    assert.equal(by_ref.get('origin/unlanded-thing')?.readout, '↑2 UNLANDED · ↓10 behind');
    assert.equal(by_ref.get('mirror/mirror-only')?.readout, 'merge state unknown');
});

test('remote counts split total from landed — the cleanup set', () => {
    const view = view_of();
    assert.equal(view.counts.remote_only, 4);
    assert.equal(view.counts.remote_landed, 2);  // the unlanded and the unknown are not
});

// ── SCUTTLE: the remote tier's one verb ────────────────────────────────────

/** The fixture's fetch is 4h old, which the scuttle gate refuses. */
const FRESH = { ...STATE, fetch: { ...STATE.fetch, at: NOW_S - 30 } };

test('the landed count reads the plugin verdict, not the ancestor test', () => {
    // A squash-merge is `merged: false` and landed anyway. If this counted
    // `merged === true` it would say 1 and SCUTTLE ALL would under-promise.
    const squashed: RemoteBranchRow = {
        ...REMOTE_ROWS[2], ref: 'origin/squashed', branch: 'squashed',
        scuttle_verdict: 'clear', scuttle_reason: null,
    };
    const view = view_of({ ...STATE, remote_branches: [squashed] });
    assert.equal(view.counts.remote_landed, 1);
    assert.equal(view.remote_branches[0].merged, false);
});

test('plan_scuttle partitions clear from refused and names every refusal', () => {
    const plan = plan_scuttle(view_of());
    assert.deepEqual(plan.scuttle.map((s) => s.ref),
        ['origin/feat/dark-mode', 'origin/retry-queue']);
    // Refusals are LISTED, never filtered away — a plan that dropped rows
    // silently would make the button mean something it does not say.
    // Keyed `branch`, holding the full REF, so the confirm block's refusal
    // loop is the same one CLEANUP uses.
    assert.deepEqual(plan.refused.map((r) => r.branch),
        ['origin/unlanded-thing', 'mirror/mirror-only']);
    assert.ok(plan.refused.every((r) => r.reason.length > 0));
    assert.deepEqual(plan.steps.map((s) => s.label),
        ['delete origin/feat/dark-mode', 'delete origin/retry-queue']);
    assert.deepEqual(plan.steps.map((s) => s.remote), ['origin', 'origin']);
});

test('a plan carries the remote, so a two-remote repo scuttles each on its own', () => {
    const rows = [REMOTE_ROWS[0], { ...REMOTE_ROWS[3], scuttle_verdict: 'clear' as const, scuttle_reason: null }];
    const plan = plan_scuttle(view_of({ ...STATE, remote_branches: rows }));
    // Row order, which is newest-commit-first — `retry-queue` is 30d old
    // against `mirror-only`'s 90d.
    assert.deepEqual(plan.steps.map((s) => [s.remote, s.branch]),
        [['origin', 'retry-queue'], ['mirror', 'mirror-only']]);
});

test('SCUTTLE is offered on a clear row and refused on every other', () => {
    const view = view_of(FRESH);
    const by_ref = new Map(view.remote_branches.map((row) => [row.ref, row] as const));
    assert.deepEqual(remote_action_availability(view, by_ref.get('origin/retry-queue')!, NOW_S),
        { ok: true });
    // The refusal the row carries is the one shown — never a re-worded copy.
    const unlanded = remote_action_availability(view, by_ref.get('origin/unlanded-thing')!, NOW_S);
    assert.equal(unlanded.ok, false);
    assert.equal(unlanded.why, by_ref.get('origin/unlanded-thing')!.scuttle_reason);
});

test('a stale fetch blocks SCUTTLE even on a row the plugin cleared', () => {
    // The one hazard the verdict cannot see: every fact behind it is a LOCAL
    // tracking ref, and a branch pushed to since the last fetch still reads
    // at its old, landed tip.
    const view = view_of();  // fetch 4h old
    const row = view.remote_branches.find((r) => r.ref === 'origin/retry-queue')!;
    const outcome = remote_action_availability(view, row, NOW_S);
    assert.equal(outcome.ok, false);
    assert.match(outcome.why ?? '', /FETCH first/);
    assert.match(outcome.why ?? '', /4h old/);
});

test('refs that were never fetched are refused with a different sentence', () => {
    const view = view_of({ ...STATE, fetch: { ...STATE.fetch, at: null } });
    assert.equal(stale_fetch_reason(view, NOW_S),
        'FETCH first — these refs have never been refreshed');
});

test('a fetch inside the window clears the gate', () => {
    assert.equal(stale_fetch_reason(view_of(FRESH), NOW_S), null);
    // Exactly at the boundary is still fresh — the gate is <=, so a click the
    // instant the window closes is not a coin flip.
    const edge = { ...STATE, fetch: { ...STATE.fetch, at: NOW_S - 600 } };
    assert.equal(stale_fetch_reason(view_of(edge), NOW_S), null);
});

test('SCUTTLE ALL is gated on the same freshness as one row', () => {
    assert.equal(island_action_availability(view_of(), null, 'scuttle_all', NOW_S).ok, false);
    assert.equal(island_action_availability(view_of(FRESH), null, 'scuttle_all', NOW_S).ok, true);
});

test('SCUTTLE ALL with nothing clear says so rather than opening an empty plan', () => {
    const rows = [REMOTE_ROWS[2], REMOTE_ROWS[3]];  // both refused
    const view = view_of({ ...FRESH, remote_branches: rows });
    const outcome = island_action_availability(view, null, 'scuttle_all', NOW_S);
    assert.equal(outcome.ok, false);
    assert.equal(outcome.why, 'nothing to scuttle');
});

test('a fetch in flight holds SCUTTLE off — the refs are moving under it', () => {
    const view = view_of({ ...FRESH, fetch: { ...FRESH.fetch, status: 'running', step: 'fetch' } });
    const row = view.remote_branches.find((r) => r.ref === 'origin/retry-queue')!;
    assert.equal(remote_action_availability(view, row, NOW_S).ok, false);
});

test('the signature moves when a verdict does, so a bridge restart lands', () => {
    // Key, readout and subject are all identical across a restart; without
    // the verdict in the signature the verb would stay hidden.
    const before = view_of();
    const after = view_of({
        ...STATE,
        remote_branches: STATE.remote_branches.map((row) => (
            row.ref === 'origin/unlanded-thing'
                ? { ...row, scuttle_verdict: 'clear' as const, scuttle_reason: null } : row)),
    });
    assert.notEqual(before.signature, after.signature);
});

test('short_age floors to one unit and never goes negative', () => {
    assert.equal(short_age(0), '0s');
    assert.equal(short_age(-5), '0s');
    assert.equal(short_age(59), '59s');
    assert.equal(short_age(60), '1m');
    assert.equal(short_age(3599), '59m');
    assert.equal(short_age(3600), '1h');
    assert.equal(short_age(86_400), '1d');
});

test('an empty or absent remote tier grows no summary term', () => {
    const view = view_of({ ...STATE, remote_branches: [] });
    assert.equal(view.counts.remote_only, 0);
    assert.ok(!view.summary_title.includes('REMOTE-ONLY'));
    assert.deepEqual(view.remote_branches, []);
});

test('a remote sweep failure reaches the view without touching the islands', () => {
    const view = view_of({ ...STATE, remote_branches: [], remote_error: 'mirror: timed out' });
    assert.equal(view.remote_error, 'mirror: timed out');
    assert.equal(view.status, 'ready');
    assert.equal(view.counts.branches, 41);
});

test('remote_branch_views is order-independent: the sort is on the stamp, not the input', () => {
    const rows = STATE.remote_branches;
    const forward = remote_branch_views(rows, NOW_S).map((row) => row.key);
    const backward = remote_branch_views([...rows].reverse(), NOW_S).map((row) => row.key);
    assert.deepEqual(forward, backward);
});

test('the signature moves when a remote row changes and not when its age ticks', () => {
    const base = view_of();
    const later = view_of(STATE, SESSIONS, LIVE, MAX);
    assert.equal(base.signature, later.signature);
    const changed = view_of({
        ...STATE,
        remote_branches: [{ ...STATE.remote_branches[0], subject: 'edited' }, ...STATE.remote_branches.slice(1)],
    });
    assert.notEqual(base.signature, changed.signature);
});

// ── the triage: one disposition per branch ───────────────────────────────

/** A one-branch harbor (plus main) — the triage judged on `x` alone. */
function lone(overrides: Partial<BranchRow>, sessions: PortSnapshotRow[] = [], live: LiveAgent[] | null = null) {
    const view = view_of({ ...STATE, branches: [MAIN, branch({ branch: 'x', ...overrides })] }, sessions, live);
    return by_name(view.islands).get('x')!;
}

const OUTSIDE = (extra: Partial<NonNullable<BranchRow['worktree']>> = {}): BranchRow['worktree'] => ({
    path: '/private/tmp/scratch-7', managed: false, is_main: false,
    dirty: false, prunable: false, locked: false, occupied_by: [], ...extra,
});
const OPEN_PR = { number: 95, state: 'open' as const, url: 'u', draft: false, merged_at: null };

test('disposition: every rule, one branch at a time', () => {
    const cases: [string, Partial<BranchRow>, IslandView['disposition']][] = [
        ['in main, nothing checked out', {}, 'clean'],
        ['contained in a kept branch', { ahead: 1, merged: false, contained_in: 'feat/bitwarden-hardening' }, 'clean'],
        ['a commit main lacks', { ahead: 1, merged: false }, 'needs_you'],
        ['merge state unknown', { ahead: null, behind: null, merged: null }, 'needs_you'],
        ['not measured yet', { ahead: 2, merged: false, content: 'pending' }, 'needs_you'],
        ['in main but a PR is still open', { pr: OPEN_PR }, 'needs_you'],
        ['a clean managed tree the plugin cleared', { worktree: managed_tree('x'), ...held('~/worktrees/my-app/x', true) }, 'clean'],
        ['a dirty managed tree', { worktree: { ...managed_tree('x')!, dirty: true }, ...held('~/worktrees/my-app/x', true) }, 'needs_you'],
        ['an UNPROBED managed tree is not clean', { worktree: { ...managed_tree('x')!, dirty: null }, ...held('~/worktrees/my-app/x', true) }, 'needs_you'],
        ['an outside tree the plugin cleared', { worktree: OUTSIDE(), worktree_removable_outside: true }, 'clean'],
        ['an outside tree it did not', { worktree: OUTSIDE() }, 'needs_you'],
        ['a stale record holds nothing', { worktree: OUTSIDE({ prunable: true }) }, 'clean'],
        ['someone\'s shell is in it', { worktree: OUTSIDE({ occupied_by: ['zsh'] }), worktree_removable_outside: true }, 'in_use'],
        ['a create mid-ladder', { create_status: 'creating', create_step: 'bootstrap' }, 'in_use'],
        ['a failed create is not in use', { create_status: 'error', create_error: 'boom' }, 'clean'],
        ['a branch checked out in the main checkout', { worktree: { ...OUTSIDE()!, is_main: true }, worktree_removable_outside: true }, 'needs_you'],
    ];
    for (const [label, overrides, expected] of cases) {
        const island = lone(overrides);
        assert.equal(island.disposition, expected, label);
        assert.equal(disposition_of(island), expected, `${label} — the export agrees with the view`);
        assert.equal(island.work, expected === 'needs_you', `${label}: the beacon is exactly needs-you`);
    }
    // An agent outranks everything — even a branch with nothing in main.
    const agent = session({ session: 'wt-x', display: 'busy', cwd: `${HOME}/tmp` });
    assert.equal(lone({ ahead: 4, merged: false }, [agent]).disposition, 'in_use');
    assert.equal(by_name(view_of().islands).get('main')?.disposition, 'main');
    assert.equal(by_name(view_of().islands).get('main')?.work, false, 'MAIN is never needs-you — its checkout is where the rack lives');
});

test('merged_mark: landed or contained, and never the base', () => {
    const islands = by_name(view_of().islands);
    assert.equal(islands.get('main')?.merged_mark, false, 'never on MAIN');
    assert.equal(islands.get('old-05')?.merged_mark, true, 'an atoll');
    assert.equal(islands.get('fix-nav')?.merged_mark, true, 'a landed branch that is in use');
    assert.equal(islands.get('ws-01')?.merged_mark, true, 'a landed branch that is held');
    assert.equal(islands.get('add-csv-import')?.merged_mark, false);
    assert.equal(islands.get('add-search-index')?.merged_mark, false, 'PR merged but a commit main lacks');
    assert.equal(lone({ ahead: null, behind: null, merged: null }).merged_mark, false, 'merged unknown carries no mark');
    assert.equal(lone({ ahead: 1, merged: false, contained_in: 'other' }).merged_mark, true, 'contained: a delete loses nothing');
    // Independent of the beacon: a landed branch with a dirty tree is both.
    const y = lone({ worktree: { ...unmanaged_tree('x')!, dirty: true } });
    assert.equal(y.merged_mark, true);
    assert.equal(y.work, true);
});

test('the rank ladder: main, in use, needs you, clean', () => {
    const islands = by_name(view_of().islands);
    assert.equal(islands.get('main')?.sort_rank, 0);
    assert.equal(islands.get('fix-nav')?.sort_rank, 1, 'in use beats needs-you');
    assert.equal(islands.get('feat/cache-everything')?.sort_rank, 2);
    assert.equal(islands.get('add-csv-import')?.sort_rank, 2);
    assert.equal(islands.get('ws-01')?.sort_rank, 2, 'held by a tree CLEANUP cannot remove');
    assert.equal(islands.get('fix-pdf')?.sort_rank, 4, 'a clean managed tree is clean');
    assert.equal(islands.get('old-05')?.sort_rank, 4);
    const busy = session({ session: 'wt-feat-cache-everything', display: 'busy', cwd: `${HOME}/tmp` });
    assert.equal(by_name(view_of(STATE, [...SESSIONS, busy]).islands).get('feat/cache-everything')?.sort_rank, 1,
        'an agent on a needs-you island still ranks in use — the lamp is the louder claim');
});

test('the shape follows the triage: clean is sand, the rest is a hill', () => {
    const islands = by_name(view_of().islands);
    assert.equal(islands.get('add-search-index')?.kind, 'island');
    assert.equal(islands.get('add-csv-import')?.kind, 'island', 'commits main lacks and no worktree: still a hill — the rock form is gone');
    assert.equal(islands.get('fix-pdf')?.kind, 'atoll', 'a clean tree CLEANUP takes is sand like the rest');
    for (const name of ['add-search-index', 'add-csv-import', 'upgrade-legacy-api']) {
        assert.notEqual(islands.get(name)?.kind, 'atoll', name);
        assert.equal(islands.get(name)?.merged, false, name);
    }
    assert.equal(island_kind({ is_base: false, worktree: null, disposition: 'clean' }), 'atoll');
    assert.equal(island_kind({ is_base: false, worktree: null, disposition: 'needs_you' }), 'island');
    assert.equal(island_kind({ is_base: false, worktree: null, disposition: 'in_use' }), 'island');
    assert.equal(island_kind({ is_base: true, worktree: null, disposition: 'main' }), 'island',
        'the base off the primary checkout is never an atoll');
    assert.equal(by_name(view_of().islands).get('main')?.kind, 'main');
});

// ── the verdict: one sentence per branch ───────────────────────────────────

const ledger = (missing: [string, number | null][], found = 0): NonNullable<BranchRow['ledger']> => ({
    found,
    missing: missing.length,
    commits: [
        ...missing.map(([sha, pr]) => ({ sha, subject: `subject ${sha}`, found: false, hint: pr === null ? null : { pr, why: 'title' as const } })),
        ...Array.from({ length: found }, (_, i) => ({ sha: `f${i}`, subject: 'shipped', found: true, hint: null })),
    ],
});

test('verdict_line: in main, said by how it got there', () => {
    assert.equal(lone({}).verdict, 'IN MAIN');
    assert.equal(lone({ ahead: 5, merged: false, landed: true, landing: { how: 'pr', pr: 57 } }).verdict,
        'IN MAIN · squash-merged as #57');
    assert.equal(lone({ ahead: 5, merged: false, landed: true, landing: { how: 'squash', pr: null } }).verdict,
        'IN MAIN · squashed into main');
    assert.equal(lone({ ahead: 5, merged: false, landed: true, landing: { how: 'squash', pr: 61 } }).verdict,
        'IN MAIN · squashed into main as #61');
    assert.equal(lone({ ahead: 3, merged: false, landed: true, landing: { how: 'commits', pr: null } }).verdict,
        'IN MAIN · every commit is on main');
    // An older plugin's two proofs are filled in: `landed` without `merged` was the PR rule.
    assert.equal(lone({ ahead: 5, merged: false, landed: true, pr: { number: 57, state: 'merged', url: 'u', draft: false, merged_at: 'x' } }).verdict,
        'IN MAIN · squash-merged as #57');
    assert.equal(lone({ ahead: 1, merged: false, contained_in: 'feat/bitwarden-hardening' }).verdict,
        'SAFE · every commit is also on feat/bitwarden-hardening');
});

test('verdict_line: in use, by who', () => {
    const one_agent = session({ session: 'wt-x', display: 'busy', cwd: `${HOME}/tmp` });
    const two: LiveAgent = { pid: 8, session_id: 'q', cwd: '/private/tmp/scratch-7', status: 'busy', name: 'two', kind: null, updated_at: null };
    assert.equal(lone({}, [one_agent]).verdict, 'IN USE · agent working');
    assert.equal(lone({ worktree: OUTSIDE() }, [one_agent], [two]).verdict, 'IN USE · 2 agents working');
    assert.equal(lone({ worktree: OUTSIDE({ occupied_by: ['zsh', 'node'] }) }).verdict, 'IN USE · zsh open in it');
    assert.equal(lone({ create_status: 'creating', create_step: 'bootstrap' }).verdict, 'CREATING…');
});

test('verdict_line: needs you — the first rung that applies', () => {
    assert.equal(lone({ pr: OPEN_PR }).verdict, 'OPEN PR #95');
    assert.equal(lone({ pr: { ...OPEN_PR, draft: true } }).verdict, 'DRAFT PR #95', 'a draft says so — the PR term is dropped as said');
    assert.equal(lone({ ahead: 2, merged: false, pr: OPEN_PR, ledger: ledger([['a1', null], ['a2', null]], 1) }).verdict,
        'OPEN PR #95 · 2 COMMITS');
    assert.equal(lone({ ahead: 1, merged: false, ledger: ledger([['c9775c8', 71]]) }).verdict,
        '1 OF 1 COMMIT NOT IN MAIN · likely #71');
    assert.equal(lone({ ahead: 3, merged: false, ledger: ledger([['a', 87], ['b', 88]], 1) }).verdict,
        '2 OF 3 COMMITS NOT IN MAIN · likely #87, #88');
    assert.equal(lone({ ahead: 3, merged: false, ledger: ledger([['a', 87], ['b', 87]], 1) }).verdict,
        '2 OF 3 COMMITS NOT IN MAIN · likely #87', 'one PR named once');
    assert.equal(lone({ ahead: 3, merged: false, ledger: ledger([['a', 87], ['b', null]], 1) }).verdict,
        '2 OF 3 COMMITS NOT IN MAIN', 'one unhinted commit and the claim is not made');
    const past_the_cap = { ...ledger([['a', 1], ['b', 1], ['c', 1], ['d', 1], ['e', 1], ['f', 1]]), missing: 9 };
    assert.equal(lone({ ahead: 9, merged: false, ledger: past_the_cap }).verdict, '9 OF 9 COMMITS NOT IN MAIN',
        'three missing commits were never listed, so no hint can cover them');
    assert.equal(lone({ ahead: 12, merged: false }).verdict, '12 COMMITS NOT IN MAIN', 'an older plugin: the unlanded ahead');
    assert.equal(lone({ worktree: { ...unmanaged_tree('x')!, dirty: true } }).verdict, 'UNCOMMITTED CHANGES');
    assert.equal(lone({ ahead: 2, merged: false, content: 'pending' }).verdict, 'CHECKING…');
    assert.equal(lone({ worktree: { ...managed_tree('x')!, dirty: null }, ...held('~/worktrees/my-app/x', true) }).verdict,
        'CHECKING…', 'an unprobed tree is not held — the sweep has not reached it');
    assert.equal(lone({ ahead: null, behind: null, merged: null }).verdict, 'MERGE STATE UNKNOWN');
    assert.equal(lone({ worktree: OUTSIDE() }).verdict, 'HELD BY /private/tmp/scratch-7');
    // Commits beat a dirty tree: what a delete would lose reads first.
    assert.equal(lone({ ahead: 1, merged: false, worktree: { ...unmanaged_tree('x')!, dirty: true } }).verdict,
        '1 COMMIT NOT IN MAIN');
});

test('verdict_line is pure over an island, and names the base it measures against', () => {
    const island = lone({ ahead: 2, merged: false, ledger: ledger([['a', null], ['b', null]]) });
    assert.equal(verdict_line(island), island.verdict);
    assert.equal(verdict_line(island, 'develop'), '2 OF 2 COMMITS NOT IN DEVELOP');
    assert.equal(verdict_line({ ...island, disposition: 'in_use', agents: [], worktree: {
        path_label: '/private/tmp/scratch-7', managed: false, is_main: false, dirty: false, prunable: false, occupied_by: ['vim'],
    } }),
        'IN USE · vim open in it');
    assert.equal(by_name(view_of().islands).get('main')?.verdict, '↓3 behind origin/main · dirty · stash ×1',
        "MAIN's sentence is its readout");
});

// ── squash-landed: `ahead` commits that already shipped ────────────────────
//
// Measured 2026-10-03: 27 of 31 side branches read "N ahead" while every one
// of them had shipped as a squash-merged PR. The plugin now says `landed`;
// these pin that the view believes it everywhere `merged` used to answer.

/** `codex/fix-login-3`: 5 ahead, PR #57 squashed, its tip the head GitHub squashed. */
const SQUASHED = branch({
    branch: 'codex/fix-login-3', ahead: 5, behind: 22, merged: false, landed: true,
    upstream: {
        ref: 'origin/codex/fix-login-3', remote: 'origin', branch: 'codex/fix-login-3',
        kind: 'own', ahead: 0, behind: 0, gone: true,
    },
    pr: { number: 57, state: 'merged', url: 'https://github.com/x/pull/57', draft: false, merged_at: '2026-10-01T15:14:46Z' },
});
/** `feat/report-export`: the same shape, still in a clean managed worktree. */
const SQUASHED_HELD = managed_row('feat/report-export', {
    ahead: 12, behind: 3, merged: false, landed: true,
    pr: { number: 63, state: 'merged', url: 'https://github.com/x/pull/63', draft: false, merged_at: '2026-10-02T00:00:00Z' },
});

function squash_view(main: BranchRow = MAIN) {
    const branches = [main, ...ROWS.filter((row) => !row.is_base), SQUASHED, SQUASHED_HELD];
    return view_of({ ...STATE, branches, worktrees: [...WORKTREES, info(SQUASHED_HELD)] }, [], null);
}

test('a squash-landed branch is an atoll: ✓, no ↑, no beacon, deletable', () => {
    const island = by_name(squash_view().islands).get('codex/fix-login-3')!;
    assert.equal(island.kind, 'atoll');
    assert.equal(island.disposition, 'clean');
    assert.equal(island.merged, false, "git's fact stays git's fact");
    assert.equal(island.landed, true);
    assert.equal(island.merged_mark, true);
    assert.equal(island.work, false);
    assert.equal(island.readout, '', 'a clean island prints nothing — the sand and the ✓ say it');
    assert.equal(island.sort_rank, 4);
    assert.equal(island.verdict, 'IN MAIN · squash-merged as #57');
    assert.deepEqual(island.lines.slice(0, 2), ['IN MAIN · squash-merged as #57', '↓22 behind main'],
        'no ↑5 (copies of what shipped) and no `PR #57 merged` (the verdict named it)');
    assert.equal(island.lines.at(-1), 'delete: -D · nothing lost');
});

test('squash-landed branches leave NEED YOU and join CLEANUP — tree and all', () => {
    const view = squash_view();
    assert.equal(view.counts.needs_you, view_of(STATE, [], null).counts.needs_you,
        'the fixture\'s own — the two squash-landed rows add none');
    const plan = plan_cleanup(view);
    assert.ok(plan.delete_branches.includes('codex/fix-login-3'));
    assert.ok(plan.remove_worktrees.includes('feat/report-export'), 'a landed, clean, managed tree comes down');
    assert.equal(by_name(view.islands).get('feat/report-export')?.kind, 'atoll', 'the shape follows the triage, not the checkout');
});

test('a squash-landed worktree offers no PR and no CATCH UP', () => {
    const synced = { ...MAIN, upstream: { ...MAIN.upstream!, behind: 0 } };
    const view = squash_view(synced);
    const island = by_name(view.islands).get('feat/report-export')!;
    assert.deepEqual(island_action_availability(view, island, 'pr'), { ok: false, why: 'nothing main lacks' });
    assert.deepEqual(island_action_availability(view, island, 'catch_up'),
        { ok: false, why: 'landed on main — nothing to catch up' });
});

test('an older plugin with no `landed` falls back to `merged` alone', () => {
    assert.equal(landed_of({ merged: true }), true);
    assert.equal(landed_of({ merged: false }), false);
    assert.equal(landed_of({ merged: null }), false);
    assert.equal(landed_of({ merged: false, landed: true }), true);
    // The three PR-merged-but-ahead rows carry no `landed`: still never atolls
    // (the test above), because a merged PR alone was never the proof.
    assert.equal(landed_of(ROCKS[0]), false);
});

test('a squash-landed remote row prints no UNLANDED and keeps its PR', () => {
    const squashed: RemoteBranchRow = {
        ...REMOTE_ROWS[2], ref: 'origin/squashed', branch: 'squashed', landed: true,
        pr: { number: 7, state: 'merged', url: 'u', draft: false, merged_at: null },
        scuttle_verdict: 'clear', scuttle_reason: null,
    };
    const [row] = remote_branch_views([squashed], NOW_S);
    assert.equal(row.landed, true);
    assert.equal(row.merged, false);
    assert.equal(row.readout, '↓10 behind · PR #7 merged');
    assert.equal(remote_branch_views([REMOTE_ROWS[2]], NOW_S)[0].readout, '↑2 UNLANDED · ↓10 behind');
});

// ── the join ───────────────────────────────────────────────────────────────

test('name-join beats cwd-join', () => {
    const islands = by_name(view_of().islands);
    const fix_nav = islands.get('fix-nav')!;
    assert.deepEqual(fix_nav.agents.map((a) => a.label), ['wt-fix-nav']);
    assert.equal(fix_nav.attach_session, 'wt-fix-nav');
    assert.equal(fix_nav.marker_state, 'busy');
});

test('a dead session never attaches', () => {
    const islands = by_name(view_of().islands);
    assert.equal(islands.get('ws-05')?.agents.length, 0);
    assert.equal(islands.get('ws-05')?.attach_session, null);
});

test('a cwd deep inside a tree lands on that island, and the main checkout is an island too', () => {
    const islands = by_name(view_of().islands);
    assert.ok(islands.get('ws-03')?.agents.some((a) => a.label === 'agent-1'));
    assert.equal(islands.get('ws-03')?.attach_session, 'agent-1');
    assert.deepEqual(islands.get('main')?.agents.map((a) => a.label), ['main-shell']);
});

test('a Claude process sharing a tmux session’s cwd counts once; a different cwd counts twice', () => {
    const ws_03 = by_name(view_of().islands).get('ws-03')!;
    assert.deepEqual(
        ws_03.agents.map((a) => [a.label, a.source, a.state]),
        [['agent-1', 'tmux', 'attention'], ['sibling', 'claude', 'free']],
        'pid 1 (inside-agent-1) folded into agent-1; pid 2 stands on its own',
    );
    assert.equal(ws_03.marker_state, 'attention');
    assert.equal(ws_03.agents[1].age_seconds, 600);
});

test('a non-tmux Claude stands on its island with no attach target', () => {
    const fix_tint = by_name(view_of().islands).get('fix-tint')!;
    assert.deepEqual(fix_tint.agents.map((a) => [a.label, a.source, a.state, a.session]),
        [['pid 3', 'claude', 'attention', null]]);
    assert.equal(fix_tint.attach_session, null, 'waiting → attention, but nothing to attach to');
});

test('a Claude idling with background work (`shell`) stands as background, not free', () => {
    const shell: LiveAgent = {
        pid: 9, session_id: 'z', cwd: '~/worktrees/my-app/fix-tint', status: 'shell', name: 'bg', kind: 'interactive', updated_at: null,
    };
    const fix_tint = by_name(view_of(STATE, SESSIONS, [shell]).islands).get('fix-tint')!;
    assert.deepEqual(fix_tint.agents.map((a) => [a.label, a.state]), [['bg', 'background']]);
    assert.equal(fix_tint.marker_state, 'background');
});

test('agents with nowhere to stand are dropped, and the coordinator being absent is tmux-only', () => {
    const with_live = view_of();
    assert.equal(with_live.counts.agents, 5);
    const without = view_of(STATE, SESSIONS, null);
    assert.equal(without.counts.agents, 3, 'wt-fix-nav, agent-1, main-shell');
});

test('a session in a directory no repository holds stands on no island and changes nothing', () => {
    // The operator's plain directory (not a git repository), and anywhere else outside every checkout.
    const outside = [
        session({ session: 'notes', display: 'attention', cwd: `${HOME}/notes` }),
        session({ session: 'loose', display: 'busy', cwd: '/srv/scratch' }),
        session({ session: 'no-cwd', display: 'busy' }),
    ];
    const without = view_of();
    const with_outside = view_of(STATE, [...SESSIONS, ...outside]);
    assert.deepEqual(with_outside.islands, without.islands);
    assert.deepEqual(with_outside.counts, without.counts);
    assert.equal(with_outside.signature, without.signature);
    const agents = with_outside.islands.flatMap((island) => island.agents.map((agent) => agent.label));
    for (const name of ['notes', 'loose', 'no-cwd']) assert.ok(!agents.includes(name), name);
});

test('island_for_cwd picks the longest root', () => {
    const rows = [
        branch({ branch: 'outer', worktree: { ...unmanaged_tree('a')!, path: '~/wt/a' } }),
        branch({ branch: 'inner', worktree: { ...unmanaged_tree('a')!, path: '~/wt/a/sub' } }),
        branch({ branch: 'none' }),
    ];
    assert.equal(island_for_cwd('/Users/u/wt/a/sub/x', rows)?.branch, 'inner');
    assert.equal(island_for_cwd('/Users/u/wt/a/y', rows)?.branch, 'outer');
    assert.equal(island_for_cwd('/Users/u/wt/b', rows), null);
    assert.equal(island_for_cwd(null, rows), null);
});

// ── the marker ─────────────────────────────────────────────────────────────

test('marker_state ranks like session_rank: attention → done → free → background → busy → unknown', () => {
    const agent = (state: IslandAgent['state']): IslandAgent =>
        ({ label: state, state, source: 'tmux', session: state, age_seconds: null });
    assert.equal(marker_state([]), null);
    assert.equal(marker_state([agent('busy'), agent('unknown')]), 'busy');
    assert.equal(marker_state([agent('busy'), agent('background')]), 'background');
    assert.equal(marker_state([agent('background'), agent('free')]), 'free');
    assert.equal(marker_state([agent('busy'), agent('free')]), 'free');
    assert.equal(marker_state([agent('free'), agent('done')]), 'done');
    assert.equal(marker_state([agent('done'), agent('attention'), agent('busy')]), 'attention');
});

// ── readout vs lines ───────────────────────────────────────────────────────

test('the map readout is the verdict where it matters, and never the behind count', () => {
    const islands = by_name(view_of().islands);
    assert.equal(islands.get('ws-01')?.readout, 'HELD BY ~/agent-workspaces/ws-01/my-app');
    assert.equal(islands.get('old-05')?.readout, '', 'a clean island prints nothing');
    assert.equal(islands.get('add-search-index')?.readout, '1 COMMIT NOT IN MAIN');
    assert.equal(islands.get('feat/cache-everything')?.readout, '12 COMMITS NOT IN MAIN', 'commits outrank the dirt');
    assert.equal(islands.get('fix-nav')?.readout, 'IN USE · agent working');
    assert.equal(islands.get('old-01')?.readout, '', 'a gone upstream on a clean atoll is not signal');
    assert.equal(islands.get('old-11')?.readout, '', 'a merged PR on a merged branch is the shape, said twice');
    for (const island of view_of().islands) {
        if (island.is_base) continue;
        assert.ok(!island.readout.includes('↓'), `${island.branch} leaks ↓ onto the map: ${island.readout}`);
    }
});

test('the base island prints its behind-remote count, the stash, and dirt', () => {
    assert.equal(readout_for(MAIN, STATE), '↓3 behind origin/main · dirty · stash ×1');
    const clean = { ...MAIN, worktree: { ...MAIN.worktree!, dirty: false } };
    assert.equal(readout_for(clean, { ...STATE, stash_count: 0 }), '↓3 behind origin/main');
});

test('an open PR is signal; a draft says so; a PR job and a create narrate', () => {
    const open = branch({ branch: 'x', pr: { number: 9, state: 'open', url: 'u', draft: false, merged_at: null } });
    assert.equal(readout_for(open, STATE), 'OPEN PR #9');
    const draft = branch({ branch: 'x', pr: { number: 9, state: 'open', url: 'u', draft: true, merged_at: null } });
    assert.equal(readout_for(draft, STATE), 'DRAFT PR #9');
    const opening = branch({ branch: 'x', pr_job: { status: 'opening', url: null, error: null } });
    assert.equal(readout_for(opening, STATE), 'PR opening');
    const creating = branch({ branch: 'x', create_status: 'creating', create_step: 'bootstrap' });
    assert.equal(readout_for(creating, STATE), 'CREATING 2/4');
    const failed = branch({ branch: 'x', create_status: 'error', create_error: 'boom' });
    assert.equal(readout_for(failed, STATE), 'CREATE ERROR');
});

test('lines_for: the verdict, then only the numbers it did not say', () => {
    const lines = lines_for(UNMERGED_HELD[0], STATE, []);
    assert.deepEqual(lines, [
        '1 COMMIT NOT IN MAIN',
        '↓86 behind main · PR #16 merged',
        'not ours · clean',
        'origin/add-search-index · in sync',
        'abc1234 · op · work on add-search-index',
        'delete: refused — checked out at ~/agent-workspaces/add-search-index/my-app — that worktree is not ours to remove',
    ]);
});

test('lines_for on the base, an atoll, a ref-only branch, and an island with agents', () => {
    assert.deepEqual(lines_for(MAIN, STATE, [])[0], '↓3 behind origin/main · stash ×1');
    // The path is NOT on this line any more — `worktree.path_label` owns it.
    assert.equal(lines_for(MAIN, STATE, [])[1], 'main checkout · dirty');
    const atoll = lines_for(ATOLLS[3], STATE, []);
    assert.equal(atoll[0], 'IN MAIN');
    assert.equal(atoll[1], '↓40 behind main');
    assert.equal(atoll[2], 'no worktree');
    assert.equal(atoll[3], 'origin/main · ↓40 to pull · tracks main');
    assert.equal(atoll[atoll.length - 1], 'delete: -d');
    const even = lines_for(branch({ branch: 'x', behind: 0 }), STATE, []);
    assert.deepEqual(even.slice(0, 2), ['IN MAIN', 'even with main']);
    const unlanded = lines_for(ROCKS[1], STATE, []);
    assert.equal(unlanded[0], '2 COMMITS NOT IN MAIN');
    assert.equal(unlanded[1], '↓200 behind main · PR #6 merged', 'the verdict counted the ↑, so the delta does not');
    assert.equal(unlanded[unlanded.length - 1], 'delete: -D · 2 not in main');
    const mirror = lines_for(ATOLLS[1], STATE, []);
    assert.equal(mirror[3], 'mirror/old-02 · in sync · not on origin');
    assert.equal(lines_for(ATOLLS[0], STATE, [])[3], 'origin/old-01 · gone');
    assert.equal(lines_for(ATOLLS[9], STATE, [])[3], 'no upstream');
    const agents: IslandAgent[] = [{ label: 'wt-x', state: 'busy', source: 'tmux', session: 'wt-x', age_seconds: 4 }];
    const with_agent = lines_for(ATOLLS[3], STATE, agents);
    assert.equal(with_agent[0], 'IN USE · agent working');
    assert.equal(with_agent[5], 'wt-x · busy');
    assert.equal(with_agent[6], 'delete: held — an agent is working here');
    const unknown = lines_for(branch({ branch: 'x', ahead: null, behind: null, merged: null, worktree: { ...unmanaged_tree('x')!, dirty: null } }), STATE, []);
    assert.equal(unknown[0], 'MERGE STATE UNKNOWN');
    assert.match(unknown[1], /dirty\?$/, 'an unknown verdict does not repeat as `ahead/behind unknown`; the tree reads unknown, never clean');
    const ahead_unknown = lines_for(branch({ branch: 'x', ahead: null, behind: null, merged: null, landed: true }), STATE, []);
    assert.equal(ahead_unknown[1], 'ahead/behind main unknown', 'a proven branch whose counts are unknown still says so');
    const contained = lines_for(branch({ branch: 'x', ahead: 1, merged: false, contained_in: 'other', delete_verdict: 'ok' }), STATE, []);
    assert.equal(contained.at(-1), 'delete: -D · nothing lost');
});

test('upstream_note and pr_note', () => {
    const islands = by_name(view_of().islands);
    assert.equal(islands.get('old-01')?.upstream_note, 'gone');
    assert.equal(islands.get('old-02')?.upstream_note, 'wrong_forge');
    assert.equal(islands.get('old-03')?.upstream_note, 'tracks_base');
    assert.equal(islands.get('old-10')?.upstream_note, null);
    assert.equal(islands.get('ws-01')?.upstream_note, null);
    assert.equal(islands.get('old-11')?.pr_note, null, 'has a PR');
    assert.equal(islands.get('ws-01')?.pr_note, 'none', 'indexed, none');
    const never = view_of({ ...STATE, pr_index: { fetched_at: null, count: 0, error: null } as HarborState['pr_index'] });
    assert.equal(by_name(never.islands).get('ws-01')?.pr_note, 'unknown');
    assert.equal(never.pr_index_age_label, null);
    assert.equal(view_of().pr_index_age_label, '2h');
});

test('a PR list cut at the plugin ceiling reaches the view and moves its signature', () => {
    // The panel's PR chip reads `truncated`; without it in the signature a
    // refresh that starts (or stops) cutting the list would never repaint.
    const whole = view_of();
    const cut = view_of({ ...STATE, pr_index: { ...STATE.pr_index, stale: true, truncated: true } });
    assert.equal(whole.pr_index.truncated, false);
    assert.equal(cut.pr_index.truncated, true);
    assert.notEqual(cut.signature, view_of({ ...STATE, pr_index: { ...STATE.pr_index, stale: true } }).signature);
});

// ── ordering, cap, signature ───────────────────────────────────────────────

test('islands sort by rank then name; shown is the first max_islands past main', () => {
    const view = view_of();
    const ranks = view.islands.map((i) => i.sort_rank);
    assert.deepEqual([...ranks], [...ranks].sort((a: number, b: number) => a - b), 'rank ascending');
    assert.equal(view.islands[0].branch, 'main');
    const rank1 = view.islands.filter((i) => i.sort_rank === 1).map((i) => i.branch);
    assert.deepEqual(rank1, ['fix-nav', 'fix-tint', 'ws-03'], 'agent-bearing next, by name');
    assert.equal(view.islands.at(-1)?.kind, 'atoll');
    assert.equal(view.shown.length, 40);
    assert.equal(view.overflow, 0);
    assert.ok(view.shown.every((i) => i.kind !== 'main'));
});

test('past max_islands the summary says +N NOT SHOWN — never a silent slice', () => {
    const view = view_of(STATE, SESSIONS, LIVE, 16);
    assert.equal(view.shown.length, 16);
    assert.equal(view.overflow, 24);
    assert.match(view.summary_title, /· \+24 NOT SHOWN$/);
    assert.equal(view.summary, '22 NEED YOU · 3 IN USE · 15 CLEAN', 'the triage counts every branch, drawn or not');
    const shown_max = Math.max(...view.shown.map((i) => i.sort_rank));
    const withheld = view.islands.filter((i) => i.kind !== 'main' && !view.shown.includes(i));
    assert.ok(withheld.every((i) => i.sort_rank >= shown_max), 'the withheld are the lowest ranks');
    assert.ok(view.shown.every((i) => i.disposition !== 'clean'), 'every in-use and needs-you island is drawn before a clean one');
    assert.equal(view_of(STATE, SESSIONS, LIVE, 0).overflow, 40);
});

test('a surface withholding a tail moves it from shown to overflow and the summary says +N NOT SHOWN', () => {
    const view = view_of();
    const tail = view.shown.slice(-5).map((i) => i.key);
    const held = withhold_islands(view, tail);
    assert.equal(held.shown.length, 35);
    assert.ok(held.shown.every((i) => !tail.includes(i.key)), 'the withheld keys left shown');
    assert.equal(held.overflow, 5);
    assert.equal(held.summary_title, `${view.summary_title} · +5 NOT SHOWN`, 'the same terms, the overflow last');
    assert.deepEqual(held.counts, view.counts, 'a withheld branch is still a branch');
    assert.equal(held.summary, view.summary, 'a withheld branch is still triaged');
    assert.equal(held.islands, view.islands, 'the full list is untouched');
    assert.equal(held.main, view.main);
    assert.equal(harbor_signature(held), held.signature, 'the invariant every view carries');
    assert.notEqual(held.signature, view.signature, 'a different map is a different view');
});

test('withholding stacks on the max_islands cap, ignores keys not on the map, and is a no-op with none', () => {
    const capped = view_of(STATE, SESSIONS, LIVE, 16);
    const tail = capped.shown.slice(-4).map((i) => i.key);
    const held = withhold_islands(capped, tail);
    assert.equal(held.shown.length, 12);
    assert.equal(held.overflow, 28, 'cap overflow 24 + surface overflow 4');
    assert.match(held.summary_title, /· \+28 NOT SHOWN$/);
    assert.ok(!/NOT SHOWN.*NOT SHOWN/.test(held.summary_title), 'one term, one number');

    const stale = withhold_islands(capped, ['branch:no-such-island', capped.main!.key]);
    assert.equal(stale.overflow, capped.overflow, 'a key the map never drew cannot inflate the count');
    assert.equal(stale.summary_title, capped.summary_title);

    const view = view_of();
    assert.equal(withhold_islands(view, []), view, 'nothing withheld → the same object');
});

test('the signature is stable across reordered input', () => {
    const shuffled: BranchRow[] = [...ROWS].reverse();
    const sessions_reversed = [...SESSIONS].reverse();
    const live_reversed = [...LIVE].reverse();
    const a = view_of();
    const b = build_harbor_view({ ...STATE, branches: shuffled }, true, sessions_reversed, live_reversed, NOW_MS, MAX);
    assert.equal(a.signature, b.signature);
    assert.equal(harbor_signature(a), a.signature);
});

test('the signature moves on a real change and not on a tick', () => {
    const a = view_of();
    const later = build_harbor_view(STATE, true, SESSIONS, LIVE, NOW_MS + 30_000, MAX);
    assert.equal(a.signature, later.signature, 'thirty seconds later, nothing changed');
    const dirtier = { ...STATE, branches: ROWS.map((row) => row.branch === 'ws-01'
        ? { ...row, worktree: { ...row.worktree!, dirty: true } } : row) };
    assert.notEqual(a.signature, view_of(dirtier).signature);
    assert.notEqual(a.signature, view_of(STATE, SESSIONS.slice(1)).signature, 'an agent left');
});

test('the signature moves when work moves', () => {
    const a = view_of();
    // An open PR on a quiet atoll: the island's work flips, and so must the signature.
    const opened = { ...STATE, branches: ROWS.map((row) => row.branch === 'old-07'
        ? { ...row, pr: { number: 70, state: 'open' as const, url: 'u', draft: false, merged_at: null } } : row) };
    const b = view_of(opened);
    assert.equal(by_name(a.islands).get('old-07')?.work, false);
    assert.equal(by_name(b.islands).get('old-07')?.work, true);
    assert.notEqual(a.signature, b.signature);
    assert.notEqual(a.summary, b.summary);
    // And when only the mark moves: a merged branch becoming unmerged.
    const unmerged = { ...STATE, branches: ROWS.map((row) => row.branch === 'old-08'
        ? { ...row, ahead: 1, merged: false, delete_verdict: 'needs_force' as const, delete_reason: '1 commit is not on main' } : row) };
    assert.notEqual(a.signature, view_of(unmerged).signature);
});

// ── status ─────────────────────────────────────────────────────────────────

test('no document is unreachable with zero islands', () => {
    const view = build_harbor_view(null, false, SESSIONS, LIVE, NOW_MS, MAX);
    assert.equal(view.status, 'unreachable');
    assert.equal(view.reachable, false);
    assert.deepEqual(view.islands, []);
    assert.equal(view.main, null);
    assert.equal(view.summary, '0 BRANCHES');
    assert.equal(view.fetch.running, false);
    assert.equal(view.base_behind_remote, null);
});

test('warming, error and ready', () => {
    const warming = view_of({ ...STATE, status: 'warming', git_ok: null, branches: [], worktrees: [] });
    assert.equal(warming.status, 'warming');
    const broken = view_of({ ...STATE, git_ok: false, git_error: 'base branch main not found', branches: [] });
    assert.equal(broken.status, 'error');
    assert.equal(broken.error, 'base branch main not found');
    assert.equal(view_of().status, 'ready');
    const stale = build_harbor_view(STATE, false, SESSIONS, LIVE, NOW_MS, MAX);
    assert.equal(stale.status, 'ready', 'a kept document stays drawable while the bridge is down');
    assert.equal(stale.reachable, false);
});

test('the base row’s upstream.behind is base_behind_remote; the fetch view mirrors the ladder', () => {
    const view = view_of();
    assert.equal(view.base_behind_remote, 3);
    assert.equal(view.stash_count, 1);
    assert.deepEqual(view.fetch, { running: false, step_index: 0, step_total: 2, label: null, error: null, at: NOW_S - 4 * 3600 });
    const running = view_of({ ...STATE, fetch: { status: 'running', step: 'prs', error: null, at: null } });
    assert.deepEqual(running.fetch, { running: true, step_index: 2, step_total: 2, label: 'PRS', error: null, at: null });
});

test('prunable worktrees are CLEANUP\'s prune step; detached ones are counted', () => {
    const prunable: WorktreeInfo = { ...info(WS_MERGED[0]), path: '~/worktrees/my-app/stale', branch: null, prunable: true, prunable_reason: 'gitdir file points to non-existent location' };
    const detached: WorktreeInfo = { ...info(WS_MERGED[0]), path: '~/tmp/detached', branch: null, detached: true };
    const view = view_of({ ...STATE, worktrees: [...WORKTREES, prunable, detached] });
    assert.deepEqual(view.prunable, ['~/worktrees/my-app/stale']);
    assert.equal(view.counts.prunable, 1);
    assert.equal(view.detached_count, 1);
});

test('PRUNE runs on a stale record alone, behind the reachability gate and never behind the base gate', () => {
    const prunable: WorktreeInfo = { ...info(WS_MERGED[0]), path: '~/worktrees/my-app/stale', branch: null, prunable: true, prunable_reason: 'gone' };
    const view = view_of({ ...STATE, worktrees: [...WORKTREES, prunable] });
    assert.ok(view.base_behind_remote! > 0, 'the fixture base is behind: CLEANUP is off, PRUNE is not');
    assert.equal(island_action_availability(view, null, 'cleanup').ok, false);
    assert.deepEqual(island_action_availability(view, null, 'prune'), { ok: true });
    assert.deepEqual(island_action_availability(view_of(), null, 'prune'), { ok: false, why: 'nothing to prune' });
    assert.equal(island_action_availability({ ...view, reachable: false }, null, 'prune').ok, false);
});

// ── the plans ──────────────────────────────────────────────────────────────

test('FETCH_STEPS is pinned to the plugin’s tuple', () => {
    // Mirrors plugins/worktree/tests' pin of harbor.py::FETCH_STEPS.
    assert.deepEqual([...FETCH_STEPS], ['fetch', 'prs']);
});

test('fetch_step_view walks the two steps 1-based and degrades an unknown step to 1', () => {
    assert.equal(fetch_step_view(null), null);
    assert.equal(fetch_step_view({ status: 'idle', step: null, error: null, at: null }), null);
    assert.equal(fetch_step_view({ status: 'error', step: 'prs', error: 'gh not found', at: null }), null);
    assert.deepEqual(fetch_step_view({ status: 'running', step: 'fetch', error: null, at: null }),
        { label: 'FETCH', step_index: 1, step_total: 2 });
    assert.deepEqual(fetch_step_view({ status: 'running', step: 'prs', error: null, at: null }),
        { label: 'PRS', step_index: 2, step_total: 2 });
    assert.deepEqual(fetch_step_view({ status: 'running', step: 'tags', error: null, at: null }),
        { label: 'TAGS', step_index: 1, step_total: 2 });
});

test('plan_cleanup on the fixture: CLEAN is the plan, everything else is NOT TOUCHED by its verdict', () => {
    const view = view_of();
    const plan = plan_cleanup(view);
    assert.equal(plan.delete_branches.length, 14);
    assert.ok(plan.delete_branches.every((name: string) => name.startsWith('old-')));
    // Of the three managed trees only fix-pdf is agent-free; fix-nav holds a
    // tmux session and fix-tint a Claude process.
    assert.deepEqual(plan.remove_worktrees, ['fix-pdf']);
    assert.deepEqual(plan.remove_outside, [], 'this plugin cleared no outside tree');
    assert.ok(!plan.delete_branches.includes('fix-pdf'), 'a freed branch is not repeated in delete_branches');
    assert.equal(plan.refused.length, 26, '18 held + 3 in use + 4 with commits main lacks + main');
    assert.equal(plan.refused.find((r) => r.branch === 'main')?.reason,
        "'main' is the base branch and is never deleted from here");
    assert.deepEqual(plan.refused.find((r) => r.branch === 'fix-nav'),
        { branch: 'fix-nav', reason: 'in use', detail: 'IN USE · agent working' },
        'the agent, not the checkout, is what CLEANUP cannot get past');
    assert.deepEqual(plan.refused.find((r) => r.branch === 'add-csv-import'),
        { branch: 'add-csv-import', reason: 'commits not in main', detail: '1 COMMIT NOT IN MAIN' },
        'a -D case is named with the others, never forced in bulk');
    assert.deepEqual(plan.refused.find((r) => r.branch === 'ws-01'),
        { branch: 'ws-01', reason: 'held by a worktree CLEANUP cannot remove', detail: 'HELD BY ~/agent-workspaces/ws-01/my-app' });
    assert.equal(plan.refused.find((r) => r.branch === 'fix-pdf'), undefined);
    assert.equal(plan.delete_branches.length + plan.remove_worktrees.length + plan.refused.length, 41);
    assert.deepEqual(new Set(plan.refused.map((r) => r.reason)), new Set([
        "'main' is the base branch and is never deleted from here",
        'in use', 'commits not in main', 'held by a worktree CLEANUP cannot remove',
    ]), 'four groups, not one per path — the repeat test');
    assert.deepEqual(plan.prune, []);
    assert.equal(view.counts.deletable, 14);
    assert.equal(view.counts.removable_worktrees, 1);
});

test('plan_cleanup removes the clean OUTSIDE trees, by path, before any delete', () => {
    const rows = ROWS.map((row) => (row.branch === 'ws-01' || row.branch === 'ws-02'
        ? { ...row, worktree_removable_outside: true as const, worktree: { ...row.worktree!, occupied_by: [] } }
        : row));
    const prunable: WorktreeInfo = { ...info(WS_MERGED[0]), path: '~/worktrees/my-app/stale', branch: null, prunable: true, prunable_reason: 'gone' };
    const view = view_of({ ...STATE, branches: rows, worktrees: [...WORKTREES, prunable] });
    const plan = plan_cleanup(view);
    assert.deepEqual(plan.remove_outside, [
        { branch: 'ws-01', path_label: '~/agent-workspaces/ws-01/my-app' },
        { branch: 'ws-02', path_label: '~/agent-workspaces/ws-02/my-app' },
    ]);
    assert.ok(!plan.delete_branches.includes('ws-01'), 'a freed branch is never repeated');
    const kinds = plan.steps.map((step) => step.kind);
    assert.deepEqual(kinds.slice(0, 3), ['remove_worktree', 'remove_outside', 'remove_outside'], 'managed, then outside');
    assert.deepEqual(plan.steps[1], { kind: 'remove_outside', branch: 'ws-01', label: 'remove ~/agent-workspaces/ws-01/my-app' });
    assert.deepEqual(plan.steps.slice(3, 6).map((step) => step.branch), ['fix-pdf', 'ws-01', 'ws-02'], 'the freed branches delete first');
    assert.ok(kinds.slice(3, -1).every((kind) => kind === 'delete_branch'));
    assert.equal(kinds.at(-1), 'prune', 'ONE prune, last');
    assert.equal(cleanup_item_count(plan), 1 + 2 + 14 + 1, 'an outside tree is ONE item, like a managed one');
    assert.equal(view.counts.removable_outside, 2);
    // A tree with someone in it is never taken, whatever the cached flag says.
    const occupied = rows.map((row) => (row.branch === 'ws-02'
        ? { ...row, worktree: { ...row.worktree!, occupied_by: ['zsh'] } } : row));
    const held_plan = plan_cleanup(view_of({ ...STATE, branches: occupied }));
    assert.deepEqual(held_plan.remove_outside.map((entry) => entry.branch), ['ws-01']);
    assert.deepEqual(held_plan.refused.find((r) => r.branch === 'ws-02'),
        { branch: 'ws-02', reason: 'in use', detail: 'IN USE · zsh open in it' });
});

test('plan_cleanup belts: the main checkout, a stale record and a contradictory verdict are refused, never deleted', () => {
    const base_rows = [MAIN];
    const plan_of = (row: BranchRow) => plan_cleanup(view_of({ ...STATE, branches: [...base_rows, row] }, [], null));
    // Clean by the triage only through `prunable` — the record still holds the branch this walk.
    const stale = plan_of(branch({ branch: 'x', worktree: OUTSIDE({ prunable: true }), ...held('/private/tmp/scratch-7', false) }));
    assert.deepEqual(stale.delete_branches, []);
    assert.match(stale.refused.find((r) => r.branch === 'x')!.reason, /stale worktree record/);
    // A safe ref-only branch the plugin still wants -D for: one at a time, never in bulk.
    const odd = plan_of(branch({ branch: 'x', ahead: 1, merged: false, contained_in: 'other', delete_verdict: 'needs_force', delete_reason: '1 commit is not on main' }));
    assert.deepEqual(odd.delete_branches, []);
    assert.match(odd.refused.find((r) => r.branch === 'x')!.reason, /-D/);
    // A plugin refusal on a clean branch (a name git takes and the route will not) keeps its own words.
    const named = plan_of(branch({ branch: 'x', delete_verdict: 'refused', delete_reason: 'bad name' }));
    assert.deepEqual(named.refused.find((r) => r.branch === 'x'), { branch: 'x', reason: 'bad name' });
});

test('plan_cleanup steps: removes, then deletes (the freed branch first), then ONE prune — never a force row', () => {
    const prunable: WorktreeInfo = { ...info(WS_MERGED[0]), path: '~/worktrees/my-app/stale', branch: null, prunable: true, prunable_reason: 'gitdir file points to non-existent location' };
    const prunable_2: WorktreeInfo = { ...prunable, path: '~/worktrees/my-app/stale-2' };
    const view = view_of({ ...STATE, worktrees: [...WORKTREES, prunable, prunable_2] });
    const plan = plan_cleanup(view);
    assert.deepEqual(plan.prune, ['~/worktrees/my-app/stale', '~/worktrees/my-app/stale-2']);
    const kinds = plan.steps.map((s) => s.kind);
    assert.equal(plan.steps.length, 1 + 15 + 1);
    assert.deepEqual(kinds.slice(0, 1), ['remove_worktree']);
    assert.ok(kinds.slice(1, 16).every((k) => k === 'delete_branch'));
    assert.deepEqual(kinds.slice(16), ['prune']);
    assert.deepEqual(plan.steps[0], { kind: 'remove_worktree', branch: 'fix-pdf', label: 'remove worktree fix-pdf' });
    assert.deepEqual(plan.steps[1], { kind: 'delete_branch', branch: 'fix-pdf', label: 'delete fix-pdf' });
    assert.deepEqual(plan.steps.at(-1), { kind: 'prune', branch: null, label: 'prune 2 records' });
    const deleted = plan.steps.filter((s) => s.kind === 'delete_branch').map((s) => s.branch);
    assert.equal(new Set(deleted).size, deleted.length, 'no branch is deleted twice');
    for (const name of ['add-csv-import', 'upgrade-legacy-api']) assert.ok(!deleted.includes(name), `${name} would need -D`);
    for (const { branch } of plan.refused) assert.ok(!deleted.includes(branch), `${branch} is refused`);
    assert.equal(plan.steps.filter((s) => s.kind === 'prune').length, 1);
    // One prunable record → singular label; none → no prune step at all.
    const one = plan_cleanup(view_of({ ...STATE, worktrees: [...WORKTREES, prunable] }));
    assert.equal(one.steps.at(-1)?.label, 'prune 1 record');
    assert.ok(plan_cleanup(view_of()).steps.every((s) => s.kind !== 'prune'));
});

test('a managed worktree qualifies for removal only when merged, probed clean and agent-free', () => {
    const variant = (extra: Partial<BranchRow>) => {
        const rows = ROWS.map((row) => row.branch === 'fix-pdf' ? { ...row, ...extra } : row);
        return plan_cleanup(view_of({ ...STATE, branches: rows }));
    };
    const reason = (plan: ReturnType<typeof plan_cleanup>) => plan.refused.find((r) => r.branch === 'fix-pdf')?.reason;
    const dirty = variant({ worktree: { ...managed_tree('fix-pdf')!, dirty: true } });
    assert.deepEqual(dirty.remove_worktrees, []);
    assert.equal(reason(dirty), 'uncommitted changes');
    const unprobed = variant({ worktree: { ...managed_tree('fix-pdf')!, dirty: null } });
    assert.deepEqual(unprobed.remove_worktrees, [], 'null is not clean');
    assert.equal(reason(unprobed), 'checking');
    const unmerged = variant({ ahead: 3, merged: false });
    assert.deepEqual(unmerged.remove_worktrees, []);
    assert.equal(reason(unmerged), 'commits not in main');
    const unknown = variant({ ahead: null, behind: null, merged: null });
    assert.equal(reason(unknown), 'merge state unknown');
    const creating = variant({ create_status: 'creating', create_step: 'bootstrap', delete_reason: 'a worktree is being created for it', worktree_removable: undefined });
    assert.deepEqual(creating.remove_worktrees, []);
    assert.equal(reason(creating), 'in use');
    // The plugin's flag is the gate: a name git accepts and the plugin refuses
    // (validate_branch fires before the checkout row) never ships the flag.
    const bad_name = variant({ delete_reason: "branch names may use letters, digits, '.', '_', '-' and '/'", worktree_removable: undefined });
    assert.deepEqual(bad_name.remove_worktrees, []);
    assert.equal(reason(bad_name), 'held by a worktree CLEANUP cannot remove');
    // An unmanaged tree the plugin did not clear is never removed, however clean and merged.
    const not_ours = plan_cleanup(view_of());
    assert.ok(!not_ours.remove_worktrees.includes('ws-01'));
    assert.ok(!not_ours.remove_outside.some((entry) => entry.branch === 'ws-01'));
    // Two agents → plural, in the detail the name's title carries.
    const second: LiveAgent = { pid: 9, session_id: 'z', cwd: '~/worktrees/my-app/fix-nav', status: 'busy', name: 'second', kind: null, updated_at: null };
    const two = plan_cleanup(view_of(STATE, SESSIONS, [...LIVE, second]));
    assert.equal(two.refused.find((r) => r.branch === 'fix-nav')?.detail, 'IN USE · 2 agents working');
});

test('a checkout with a verdict the plugin would never ship is still refused, never -d-ed', () => {
    const rows = ROWS.map((row) => row.branch === 'ws-02' ? { ...row, delete_verdict: 'ok' as const, delete_reason: null } : row);
    const plan = plan_cleanup(view_of({ ...STATE, branches: rows }));
    assert.ok(!plan.delete_branches.includes('ws-02'));
    assert.equal(plan.refused.find((r) => r.branch === 'ws-02')?.detail, 'HELD BY ~/agent-workspaces/ws-02/my-app');
});

test('availability: CLEANUP is ok while any step exists, and says so when none does', () => {
    const in_sync = (rows: BranchRow[], worktrees = WORKTREES) => view_of({
        ...STATE,
        worktrees,
        branches: rows.map((row) => row.branch === 'main' ? { ...row, upstream: { ...row.upstream!, behind: 0 } } : row),
    });
    const full = in_sync(ROWS);
    assert.equal(island_action_availability(full, null, 'cleanup').ok, true);
    // The button's N: one per -d, one per worktree removed (its delete is not a second item), one for the prune.
    const full_plan = plan_cleanup(full);
    assert.equal(cleanup_item_count(full_plan), full.counts.deletable + full.counts.removable_worktrees);
    assert.equal(cleanup_item_count(full_plan), 15);
    assert.equal(full_plan.steps.length, 16);
    // Only not-ours checkouts and force rows: nothing the plan may touch.
    const nothing = in_sync([MAIN, ...WS_MERGED, ...ROCKS], [info(MAIN), ...WS_MERGED.map(info)]);
    assert.deepEqual(island_action_availability(nothing, null, 'cleanup'), { ok: false, why: 'nothing to clean up' });
    assert.equal(plan_cleanup(nothing).steps.length, 0);
    assert.equal(cleanup_item_count(plan_cleanup(nothing)), 0);
    // A stale record alone is a step — and one item, so the button reads CLEANUP 1, never a hidden button over an ok verdict.
    const stale: WorktreeInfo = { ...info(WS_MERGED[0]), path: '~/worktrees/my-app/stale', branch: null, prunable: true, prunable_reason: 'gone' };
    const prune_only = in_sync([MAIN, ...WS_MERGED, ...ROCKS], [info(MAIN), ...WS_MERGED.map(info), stale]);
    assert.equal(island_action_availability(prune_only, null, 'cleanup').ok, true);
    assert.deepEqual(plan_cleanup(prune_only).steps.map((s) => s.kind), ['prune']);
    assert.equal(cleanup_item_count(plan_cleanup(prune_only)), 1);
    // Two stale records are still ONE item: the prune is one POST whatever it drops.
    const two_stale = in_sync([MAIN, ...WS_MERGED, ...ROCKS], [info(MAIN), ...WS_MERGED.map(info), stale, { ...stale, path: '~/worktrees/my-app/stale-2' }]);
    assert.equal(plan_cleanup(two_stale).prune.length, 2);
    assert.equal(cleanup_item_count(plan_cleanup(two_stale)), 1);
});

test('an agent on an otherwise deletable island refuses it — belt and braces over the verdict', () => {
    // A live `wt-old-14` whose worktree was removed by hand: git would say -d.
    const stray = session({ session: 'wt-old-14', display: 'busy', cwd: `${HOME}/tmp` });
    const view = view_of(STATE, [...SESSIONS, stray]);
    const plan = plan_cleanup(view);
    assert.equal(plan.delete_branches.length, 13);
    assert.deepEqual(plan.refused.find((r) => r.branch === 'old-14'),
        { branch: 'old-14', reason: 'in use', detail: 'IN USE · agent working' });
    const island = by_name(view.islands).get('old-14')!;
    assert.equal(island.delete_verdict, 'ok');
    assert.equal(island.can_arm_delete, false);
    assert.equal(view.counts.deletable, 13, 'the summary and the button agree');
});

test('can_arm_delete and worktree_removable', () => {
    const islands = by_name(view_of().islands);
    assert.equal(islands.get('old-05')?.can_arm_delete, true);
    assert.equal(islands.get('add-csv-import')?.can_arm_delete, true, 'needs_force still arms — red');
    assert.equal(islands.get('ws-01')?.can_arm_delete, false, 'refused');
    assert.equal(islands.get('main')?.can_arm_delete, false);
    assert.equal(islands.get('fix-nav')?.worktree_removable, true);
    assert.equal(islands.get('ws-01')?.worktree_removable, false);
    assert.equal(islands.get('main')?.worktree_removable, false);
});

// ── availability ───────────────────────────────────────────────────────────

test('the availability table', () => {
    const view = view_of();
    const islands = by_name(view.islands);
    const ok = (island: string | null, id: HarborActionId) =>
        island_action_availability(view, island ? islands.get(island)! : null, id);
    const table: [string | null, HarborActionId, boolean, RegExp | null][] = [
        // worktree: no checkout and not base
        ['old-05', 'worktree', true, null],
        ['add-csv-import', 'worktree', true, null],
        ['ws-01', 'worktree', false, /checked out at/],
        ['main', 'worktree', false, /base branch/],
        // attach: a live tmux session
        ['fix-nav', 'attach', true, null],
        ['ws-03', 'attach', true, null],
        ['fix-tint', 'attach', false, /no live session/],
        ['old-05', 'attach', false, /no live session/],
        // pr: managed worktree with something to push
        ['fix-nav', 'pr', false, /nothing main lacks/],
        ['ws-01', 'pr', false, /managed worktrees only/],
        ['add-search-index', 'pr', false, /managed worktrees only/],
        ['main', 'pr', false, /base branch/],
        // remove_worktree: managed, nobody home
        ['fix-pdf', 'remove_worktree', true, null],
        // fix-nav has a live tmux session: the chain says kill it first.
        ['fix-nav', 'remove_worktree', false, /kill its session first/],
        // kill_session: only a tmux session can be killed from here
        ['fix-nav', 'kill_session', true, null],
        ['fix-pdf', 'kill_session', false, /no session/],
        ['old-05', 'kill_session', false, /no session/],
        ['ws-01', 'remove_worktree', false, /not ours/],
        ['old-05', 'remove_worktree', false, /no worktree/],
        ['main', 'remove_worktree', false, /main checkout/],
        // delete
        ['old-05', 'delete', true, null],
        ['add-csv-import', 'delete', true, null],
        ['ws-01', 'delete', false, /not ours to remove/],
        ['main', 'delete', false, /base branch/],
        // The server's refusal precedes the agent gate — same order as the plan.
        ['ws-03', 'delete', false, /not ours to remove/],
        // global
        [null, 'fetch', true, null],
        [null, 'cleanup', false, /↓3 behind its upstream — pull first/],
        [null, 'worktree', false, /select an island/],
    ];
    for (const [island, id, expected, why] of table) {
        const got = ok(island, id);
        assert.equal(got.ok, expected, `${island ?? '-'} ${id}: ${got.why ?? 'ok'}`);
        if (why) assert.match(got.why ?? '', why, `${island ?? '-'} ${id}`);
    }
});

test('availability: agents hold an island, singular and plural', () => {
    // A stray `wt-old-14` (its worktree removed by hand) holds a deletable atoll…
    const stray = session({ session: 'wt-old-14', display: 'busy', cwd: `${HOME}/tmp` });
    // …and a Claude process in fix-nav's tree joins wt-fix-nav (whose pane sits
    // elsewhere, so no dedupe) for a second agent on that island.
    const second: LiveAgent = {
        pid: 9, session_id: 'z', cwd: '~/worktrees/my-app/fix-nav',
        status: 'busy', name: 'second', kind: null, updated_at: null,
    };
    const view = view_of(STATE, [...SESSIONS, stray], [...LIVE, second]);
    const islands = by_name(view.islands);
    assert.deepEqual(island_action_availability(view, islands.get('old-14')!, 'delete'),
        { ok: false, why: 'an agent is working here' });
    assert.equal(islands.get('fix-nav')?.agents.length, 2);
    // A tmux session on the island names the chain, whatever else is there…
    assert.deepEqual(island_action_availability(view, islands.get('fix-nav')!, 'remove_worktree'),
        { ok: false, why: 'kill its session first' });
    // …and an island held ONLY by a Claude process outside tmux has nothing to kill.
    const claude_only: LiveAgent = {
        pid: 10, session_id: 'q', cwd: '~/worktrees/my-app/fix-pdf',
        status: 'busy', name: 'solo', kind: null, updated_at: null,
    };
    const held_by_claude = by_name(view_of(STATE, SESSIONS, [...LIVE, claude_only]).islands).get('fix-pdf')!;
    assert.equal(held_by_claude.attach_session, null);
    assert.match(island_action_availability(view, held_by_claude, 'kill_session').why ?? '', /outside tmux/);
    assert.deepEqual(island_action_availability(view, held_by_claude, 'remove_worktree'),
        { ok: false, why: 'an agent is working here' });
});

test('availability: a managed tree with unlanded work may PR; in-sync main unlocks CLEANUP', () => {
    const rows = ROWS.map((row) => row.branch === 'fix-pdf' ? { ...row, ahead: 2, merged: false } : row)
        .map((row) => row.branch === 'main' ? { ...row, upstream: { ...row.upstream!, behind: 0 } } : row);
    const view = view_of({ ...STATE, branches: rows });
    const islands = by_name(view.islands);
    assert.equal(island_action_availability(view, islands.get('fix-pdf')!, 'pr').ok, true);
    assert.equal(island_action_availability(view, null, 'cleanup').ok, true);
    const already = { ...rows.find((r) => r.branch === 'fix-pdf')!, pr: { number: 40, state: 'open' as const, url: 'u', draft: false, merged_at: null } };
    const view2 = view_of({ ...STATE, branches: rows.map((r) => r.branch === 'fix-pdf' ? already : r) });
    assert.match(island_action_availability(view2, by_name(view2.islands).get('fix-pdf')!, 'pr').why ?? '', /PR #40 already open/);
});

test('availability: nothing runs against an unreachable, warming or broken harbor', () => {
    const down = build_harbor_view(STATE, false, SESSIONS, LIVE, NOW_MS, MAX);
    assert.deepEqual(island_action_availability(down, null, 'fetch'), { ok: false, why: 'bridge unreachable' });
    const warming = view_of({ ...STATE, status: 'warming' });
    assert.equal(island_action_availability(warming, null, 'fetch').why, 'warming');
    const broken = view_of({ ...STATE, git_ok: false, git_error: 'git < 2.41' });
    assert.equal(island_action_availability(broken, null, 'cleanup').why, 'git < 2.41');
    const running = view_of({ ...STATE, fetch: { status: 'running', step: 'fetch', error: null, at: null } });
    assert.equal(island_action_availability(running, null, 'fetch').why, 'fetch running');
});

// ── the arrow grammar: every number says what it is measured against ────────
import { base_delta_text, upstream_delta_text } from '../../src/engine/terminal/harbor-logic.ts';

test('base_delta_text words both numbers against the base and omits zeros', () => {
    assert.equal(base_delta_text(3, 12, 'main'), '↑3 ahead · ↓12 behind main');
    assert.equal(base_delta_text(3, 0, 'main'), '↑3 ahead of main');
    assert.equal(base_delta_text(0, 12, 'main'), '↓12 behind main');
    assert.equal(base_delta_text(0, 0, 'main'), 'even with main');
    assert.equal(base_delta_text(1, 2, 'develop'), '↑1 ahead · ↓2 behind develop');
});

test('upstream_delta_text uses the remote words, and is null when in sync', () => {
    assert.equal(upstream_delta_text(2, 4), '↑2 unpushed · ↓4 to pull');
    assert.equal(upstream_delta_text(2, 0), '↑2 unpushed');
    assert.equal(upstream_delta_text(0, 4), '↓4 to pull');
    assert.equal(upstream_delta_text(0, 0), null);
});

// ── briefs ──────────────────────────────────────────────────────────────────

const BRIEFED = { ...STATE, branches: ROWS.map((row) => row.branch === 'old-07'
    ? { ...row, brief: { what: 'Adds a countdown feed.', next: ['delete with -d'], model: 'claude-haiku-4-5-20251001', at: NOW_S - 300, stale: false } }
    : row) };

test('a brief is re-projected onto the island and counted out of the targets', () => {
    const plain = view_of();
    assert.equal(by_name(plain.islands).get('old-07')?.brief, null);
    assert.equal(plain.brief.targets, plain.islands.length - 1, 'every non-base island wants one');
    const view = view_of(BRIEFED);
    assert.deepEqual(by_name(view.islands).get('old-07')?.brief,
        { what: 'Adds a countdown feed.', next: ['delete with -d'], model: 'claude-haiku-4-5-20251001', at: NOW_S - 300, stale: false });
    assert.equal(view.brief.targets, plain.brief.targets - 1);
    assert.equal(view.brief.estimate_usd, Math.round(view.brief.targets * 0.005 * 100) / 100);
    assert.equal(view.brief.running, false);
    // A stale brief is shown AND wanted again.
    const stale = { ...STATE, branches: BRIEFED.branches.map((row) => row.branch === 'old-07'
        ? { ...row, brief: { ...row.brief!, stale: true } } : row) };
    assert.equal(view_of(stale).brief.targets, plain.brief.targets);
});

test('the signature moves when a brief lands or goes stale, never on its age', () => {
    const a = view_of();
    const b = view_of(BRIEFED);
    assert.notEqual(a.signature, b.signature);
    const older = { ...STATE, branches: BRIEFED.branches.map((row) => row.brief
        ? { ...row, brief: { ...row.brief, at: NOW_S - 90_000 } } : row) };
    assert.equal(b.signature, view_of(older).signature, 'the brief aged; nothing changed');
    const stale = { ...STATE, branches: BRIEFED.branches.map((row) => row.brief
        ? { ...row, brief: { ...row.brief, stale: true } } : row) };
    assert.notEqual(b.signature, view_of(stale).signature);
});

test('the brief job feeds the view and the signature', () => {
    const running = { ...STATE, brief: { ...STATE.brief, status: 'running' as const, step: 'feat/x', done: 2, total: 5, cost_usd: 0.0081 } };
    const view = view_of(running);
    assert.equal(view.brief.running, true);
    assert.equal(view.brief.label, 'FEAT/X');
    assert.equal(view.brief.done, 2);
    assert.notEqual(view.signature, view_of().signature);
    assert.deepEqual(island_action_availability(view, by_name(view.islands).get('old-07')!, 'brief'),
        { ok: false, why: 'brief running' });
});

test('BRIEF is offered on every island but the base', () => {
    const view = view_of();
    assert.deepEqual(island_action_availability(view, view.main!, 'brief'), { ok: false, why: 'main reads its own readout' });
    assert.deepEqual(island_action_availability(view, by_name(view.islands).get('old-07')!, 'brief'), { ok: true });
    assert.deepEqual(island_action_availability(view, by_name(view.islands).get('ws-01')!, 'brief'), { ok: true });
});

// ── ADOPT and CATCH UP ─────────────────────────────────────────────────────
//
// Both verbs are gated ENTIRELY by this table — ADOPT because it writes into
// the checkout the user is standing in, CATCH UP because it carries no arm at
// all and the refusals are therefore its only safety.

/** A view whose base is in sync, so the shared `↓3` does not mask everything. */
function caught_up_view(rows: BranchRow[], worktrees: WorktreeInfo[] = WORKTREES) {
    return view_of({
        ...STATE,
        worktrees,
        branches: rows.map((row) => (row.branch === 'main'
            ? { ...row, upstream: { ...row.upstream!, behind: 0 } }
            : row)),
    });
}

/** One managed branch, plus main, with the fields under test overridden. */
function one(extra: Partial<BranchRow>, tree: Partial<NonNullable<BranchRow['worktree']>> = {}) {
    const base = managed_row('subject', extra);
    const row: BranchRow = {
        ...base,
        worktree: base.worktree ? { ...base.worktree, ...tree } : null,
    };
    const trees = [info(MAIN), ...(row.worktree ? [info(row)] : [])];
    const view = caught_up_view([MAIN, row], trees);
    return { view, island: by_name(view.islands).get('subject')! };
}

test('adopt: offered on any worktree that is not KNOWN clean', () => {
    const dirty = one({}, { dirty: true });
    assert.deepEqual(island_action_availability(dirty.view, dirty.island, 'adopt'), { ok: true });

    const clean = one({}, { dirty: false });
    assert.match(island_action_availability(clean.view, clean.island, 'adopt').why ?? '',
        /nothing uncommitted/);

    // `null` is "the sweep did not reach this tree", NOT clean — and it is
    // exactly when a reader wants to ask directly. ADOPT stays offered, on the
    // same `dirty !== false` gate the CHANGES fold uses, so the fold can never
    // list files with no button to act on them. The plan tells the truth.
    const unknown = one({}, { dirty: null });
    assert.equal(island_action_availability(unknown.view, unknown.island, 'adopt').ok, true);
});

test('adopt: an UNMANAGED worktree may still be rescued', () => {
    // Reading a tree and copying out of it destroys nothing, so the write gate
    // that keeps `/remove` off Claude Code's trees does not apply here.
    const row = unmanaged_row('ws-x', {});
    const tree = { ...row.worktree!, dirty: true };
    const with_dirt: BranchRow = { ...row, worktree: tree };
    const view = caught_up_view([MAIN, with_dirt], [info(MAIN), info(with_dirt)]);
    const island = by_name(view.islands).get('ws-x')!;
    assert.equal(island_action_availability(view, island, 'adopt').ok, true);
});

test('adopt: never from the base, and never without a worktree', () => {
    const view = caught_up_view(ROWS);
    const islands = by_name(view.islands);
    assert.match(island_action_availability(view, islands.get('main')!, 'adopt').why ?? '',
        /base checkout/);
    assert.match(island_action_availability(view, islands.get('old-05')!, 'adopt').why ?? '',
        /no worktree/);
});

test('catch_up: a behind, non-ahead branch is the one case it fires on', () => {
    const behind = one({ ahead: 0, behind: 12 });
    assert.deepEqual(island_action_availability(behind.view, behind.island, 'catch_up'), { ok: true });
});

test('catch_up: commits of its own refuse, and SAY the number', () => {
    // The refusal that lets this verb carry no arm: a fast-forward cannot lose
    // or invent a commit, and a rebase is a decision for a terminal.
    const ahead = one({ ahead: 8, behind: 2, merged: false });
    const why = island_action_availability(ahead.view, ahead.island, 'catch_up').why ?? '';
    assert.match(why, /8 commits ahead — rebase by hand/);

    const single = one({ ahead: 1, behind: 2, merged: false });
    assert.match(island_action_availability(single.view, single.island, 'catch_up').why ?? '',
        /1 commit ahead/);
});

test('catch_up: nothing to do, and unknown, are different refusals', () => {
    const level = one({ ahead: 0, behind: 0 });
    assert.match(island_action_availability(level.view, level.island, 'catch_up').why ?? '',
        /already up to date/);

    const unknown = one({ ahead: null, behind: null, merged: null });
    assert.match(island_action_availability(unknown.view, unknown.island, 'catch_up').why ?? '',
        /is unknown/);
});

test('catch_up: a stale base is refused before the branch is even measured', () => {
    // Every behind reading is stale until the base has pulled — the same gate
    // CLEANUP takes, and the default fixture's base is ↓3.
    const view = view_of();
    const island = by_name(view.islands).get('fix-pdf')!;
    assert.match(island_action_availability(view, island, 'catch_up').why ?? '',
        /↓3 behind its upstream — FETCH first/);
});

test('catch_up: the base is what the others catch up TO', () => {
    const view = caught_up_view(ROWS);
    assert.match(island_action_availability(view, by_name(view.islands).get('main')!, 'catch_up').why ?? '',
        /catch up TO/);
});

test('catch_up: an agent working here holds it', () => {
    const view = caught_up_view(ROWS);
    const island = by_name(view.islands).get('fix-nav')!;
    // fix-nav carries a live session in the fixture.
    assert.ok(island.agents.length > 0, 'fixture: fix-nav has an agent');
    assert.equal(island_action_availability(view, island, 'catch_up').ok, false);
});


// ── ABSORBED: evidence, never a proof ───────────────────────────────────────

function measured(absorbed: boolean, present: number, missing: string[] = []): BranchRow['absorption'] {
    return { status: 'measured', lines: 100, present, missing_files: missing, missing_file_count: missing.length, absorbed };
}

/** A lane's shape on 2026-10-26: ref-only, 3 ahead, 97% in main, nothing missing. */
const LANE = branch({
    branch: 'agent/lane', ahead: 3, behind: 26, merged: false, landed: false, content: 'measured',
    ledger: { found: 0, missing: 3, commits: [] }, delete_verdict: 'needs_force', absorption: measured(true, 97),
});
/** The same, still in its clean managed worktree. */
const LANE_TREE = managed_row('agent/lane-tree', {
    ahead: 3, behind: 26, merged: false, landed: false, content: 'measured', absorption: measured(true, 96),
});
/** Real work: a file main never had. */
const REAL = branch({
    branch: 'feat/real-work', ahead: 1, merged: false, landed: false, content: 'measured',
    delete_verdict: 'needs_force', absorption: measured(false, 5, ['src/model/teams.ts']),
});
/** Absorbed by evidence, but its tree has uncommitted files. */
const LANE_DIRTY = managed_row('agent/lane-dirty', {
    ahead: 1, merged: false, landed: false, content: 'measured', absorption: measured(true, 99),
});
LANE_DIRTY.worktree = { ...LANE_DIRTY.worktree!, dirty: true };

function absorbed_view() {
    const extra = [LANE, LANE_TREE, REAL, LANE_DIRTY];
    const branches = [MAIN, ...ROWS.filter((row) => !row.is_base), ...extra];
    return view_of({ ...STATE, branches, worktrees: [...WORKTREES, info(LANE_TREE), info(LANE_DIRTY)] }, [], null);
}

test('evidence makes a branch ABSORBED, never CLEAN — CLEANUP stays proof-only', () => {
    const view = absorbed_view();
    const islands = by_name(view.islands);
    const lane = islands.get('agent/lane')!;
    assert.equal(lane.disposition, 'absorbed');
    assert.equal(lane.kind, 'island', 'not an atoll: the atoll is the set CLEANUP takes');
    assert.equal(lane.landed, false);
    assert.equal(lane.merged_mark, false, 'no ✓ — the mark means proven');
    assert.equal(lane.work, false, 'no amber beacon: its one decision is the band head');
    assert.equal(lane.sort_rank, 3);
    assert.equal(lane.verdict, 'IN MAIN BY CONTENT · 97% OF ITS LINES');
    assert.ok(lane.lines.includes('measured over 100 lines · every file it added is in main'));
    assert.equal(islands.get('agent/lane-tree')!.disposition, 'absorbed', 'a clean managed tree goes with it');
    assert.equal(view.counts.absorbed, 2);
    assert.ok(!plan_cleanup(view).delete_branches.includes('agent/lane'));
    assert.ok(!plan_cleanup(view).remove_worktrees.includes('agent/lane-tree'));
});

test('missing files, a dirty tree or an open PR keep a branch with you', () => {
    const islands = by_name(absorbed_view().islands);
    const real = islands.get('feat/real-work')!;
    assert.equal(real.disposition, 'needs_you');
    assert.ok(real.lines.includes('5% of 100 lines in main · 1 file main never had: src/model/teams.ts'),
        'the evidence still reads where it does not clear');
    assert.equal(islands.get('agent/lane-dirty')!.disposition, 'needs_you');
    const open = branch({ ...LANE, branch: 'agent/lane-pr', pr: {
        number: 9, state: 'open', url: 'https://github.com/x/pull/9', draft: false, merged_at: null } });
    const view = view_of({ ...STATE, branches: [MAIN, open] }, [], null);
    assert.equal(by_name(view.islands).get('agent/lane-pr')!.disposition, 'needs_you');
});

test('DELETE ABSORBED: the band only, worktrees first, every delete forced and pinned', () => {
    const view = absorbed_view();
    const plan = plan_absorbed(view);
    assert.deepEqual(plan.remove_worktrees, ['agent/lane-tree']);
    assert.deepEqual(plan.delete_branches, ['agent/lane']);
    assert.deepEqual(plan.refused, [], 'the rest of the harbor was never claimed');
    assert.deepEqual(plan.steps.map((step) => [step.kind, step.branch, step.force ?? false]), [
        ['remove_worktree', 'agent/lane-tree', false],
        ['delete_branch', 'agent/lane-tree', true],
        ['delete_branch', 'agent/lane', true],
    ]);
    assert.equal(cleanup_item_count(plan), 2);
    assert.equal(island_action_availability(view, null, 'delete_absorbed').ok, true);
    assert.ok(plan_cleanup(view).steps.every((step) => step.force !== true), 'CLEANUP never forces');
    assert.equal(island_action_availability(view_of(), null, 'delete_absorbed').ok, false, 'nothing absorbed');
});

test('an ABSORBED term joins the summary between NEED YOU and IN USE', () => {
    const terms = triage_terms({ needs_you: 2, absorbed: 25, in_use: 3, clean: 0 });
    assert.deepEqual(terms.map((term) => term.text), ['2 NEED YOU', '25 ABSORBED', '3 IN USE']);
    assert.match(absorbed_view().summary, /\d+ NEED YOU · 2 ABSORBED · /);
});

test('the archive reaches the view, newest first, and moves the signature', () => {
    const now = NOW_S;
    const tips = [
        { branch: 'feat/x', oid: 'a'.repeat(40), sha: 'aaaaaaaaa', committed_at: now - 2 * 86_400, subject: 'x' },
        { branch: 'old', oid: 'b'.repeat(40), sha: 'bbbbbbbbb', committed_at: null, subject: '' },
    ];
    assert.deepEqual(archived_views(tips, now).map((tip) => [tip.key, tip.age_days]),
        [['archived:feat/x', 2], ['archived:old', null]]);
    const with_archive = view_of({ ...STATE, archived: tips }, [], null);
    assert.equal(with_archive.archived.length, 2);
    assert.notEqual(with_archive.signature, view_of({ ...STATE, archived: [] }, [], null).signature);
});
