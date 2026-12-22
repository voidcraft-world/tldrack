import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
    count_stages,
    island_stage,
    merge_note,
    parse_pr_merge,
    PR_STAGES,
    row_stage,
    stage_title,
    STAGE_LABELS,
    type PrStage,
} from '../../src/engine/terminal/pr-stage.ts';
import { worktree_button_view, with_island, type WorktreeIsland, type WorktreeRow } from '../../src/engine/terminal/rack-view.ts';
import type { RackSession, SessionIsland } from '../../src/engine/terminal/multi-terminal-layout.ts';
import { only_rack_rows } from '../../src/agent-rack/rack-search.ts';

const NO_PR = { state: 'none', number: null, url: null } as const;
const pr = (state: 'open' | 'merged' | 'closed', merge?: string) => ({
    state,
    number: 7,
    url: 'https://github.com/o/r/pull/7',
    ...(merge ? { merge: parse_pr_merge(merge)! } : {}),
});
const stage = (island: Partial<WorktreeIsland>, landed = false, worker = false): PrStage | null => island_stage(island, landed, worker);

test('work with no open pull request needs one', () => {
    assert.equal(stage({ pr: NO_PR, has_work: true }), 'create');
    assert.equal(stage({ pr: pr('closed'), has_work: true }), 'create', 'a closed one carries nothing');
    assert.equal(stage({ pr: pr('merged'), has_work: true }), 'create', 'commits after the merge');
});

test('a stage is only what is known', () => {
    assert.equal(stage({ pr: NO_PR, has_work: false }), null, 'nothing to make one from');
    assert.equal(stage({ pr: NO_PR, has_work: null }), null, 'the tree was not read yet');
    assert.equal(stage({ pr: NO_PR }), null, 'a plugin that never says');
    assert.equal(stage({ has_work: true }), null, 'a repository nobody lists, or a list never fetched');
});

test('an open one waits for the operator unless an agent has to act first', () => {
    for (const word of ['conflict', 'failing', 'changes', 'draft']) assert.equal(stage({ pr: pr('open', word) }), 'fix', word);
    for (const word of ['ready', 'running', 'review', 'behind', 'blocked']) assert.equal(stage({ pr: pr('open', word) }), 'merge', word);
    assert.equal(stage({ pr: pr('open') }), 'merge', 'unknown is still an open PR to look at');
    assert.equal(parse_pr_merge('exploded'), null);
    assert.equal(parse_pr_merge('toString'), null);
    assert.equal(parse_pr_merge(3), null);
});

test('on a landed branch only files not committed are new work', () => {
    assert.equal(stage({ pr: pr('merged'), has_work: true, dirty: false }, true), null, 'a squash leaves the commits ahead for good');
    assert.equal(stage({ pr: pr('merged'), has_work: true, dirty: true }, true), 'create');
    assert.equal(stage({ pr: pr('merged'), has_work: true, dirty: null }, true), null);
});

test("a LEAD's worker owes no pull request of its own, and its open one still shows", () => {
    assert.equal(stage({ pr: NO_PR, has_work: true }, false, true), null);
    assert.equal(stage({ pr: pr('open', 'conflict'), has_work: true }, false, true), 'fix');
});

test('CLEAN is the stage of a row whose button cleans, and new work in its tree comes first', () => {
    const island = { path: '~/w/a', label: null, title: 't' } satisfies SessionIsland;
    assert.equal(row_stage(island, 'cleanup'), 'clean');
    assert.equal(row_stage({ ...island, stage: 'create' }, 'cleanup'), 'create');
    assert.equal(row_stage(undefined, 'pr'), null);
    assert.equal(row_stage(undefined, undefined), null, 'a session on main');
});

test('a session row carries its stage, and says what its PR waits for', () => {
    const session = { session: 'vc-1', live: true, state: 'free', cwd: '/w/a/src' } as unknown as RackSession;
    const joined = (tree: Partial<WorktreeIsland>, more: object = {}) =>
        with_island({ ...session, ...more }, [{ path: '/w/a', branch: 'feat/a', ...tree }]).island!;
    const ready = joined({ pr: pr('open', 'ready'), has_work: true });
    assert.deepEqual([ready.stage, ready.ready], ['merge', true]);
    assert.match(ready.title, /PR #7 open · ready to merge/);
    const stuck = joined({ pr: pr('open', 'conflict'), has_work: true });
    assert.deepEqual([stuck.stage, stuck.ready], ['fix', undefined]);
    assert.match(stuck.title, /PR #7 open · conflicts with its base/);
    assert.equal(joined({ pr: NO_PR, has_work: true }).stage, 'create');
    assert.equal(joined({ pr: NO_PR, has_work: true }, { worker: { run: 'r', step: 's' } }).stage, undefined);
    assert.equal('stage' in joined({ pr: NO_PR, has_work: false }), false);
});

test('the PR button says whether the open one can merge, and still opens it on one press', () => {
    const row = { branch: 'feat/a', dirty: false, ahead: 1, pr_status: 'open', pr_url: 'https://github.com/o/r/pull/7', pr_error: null };
    const view = (merge?: string) => worktree_button_view({ ...row, pr_merge: parse_pr_merge(merge) } as WorktreeRow, null);
    assert.deepEqual([view().label, view('ready').label, view('running').label, view('failing').label], ['PR ↗', 'PR ✓', 'PR ↗', 'PR ✗']);
    for (const word of [undefined, 'ready', 'failing']) assert.equal(view(word).press, 'open');
    assert.deepEqual([view('ready').tone, view('conflict').tone], ['open', 'error']);
    assert.match(view('failing').title, /pull\/7 · a check failed$/);
    assert.equal(view().title.endsWith('pull/7'), true, 'unknown adds no word');
    assert.equal(merge_note(null), '');
});

test('the counts are the rows, by stage, with the mergeable ones told apart', () => {
    const at = (name: PrStage | null, ready = false) => ({ island: { stage: name, ...(ready ? { ready: true } : {}) } as unknown as SessionIsland });
    const rows: { island?: SessionIsland }[] = [at('create'), at('create'), at('merge', true), at('merge'), at('fix'), at(null), {}];
    const counts = count_stages(rows, (row) => row.island?.stage ?? null);
    assert.deepEqual(counts, { create: 2, fix: 1, merge: 2, clean: 0, ready: 1 });
});

test('a chip says what it shows, how many, and what a second press does', () => {
    assert.equal(stage_title('merge', 2, false, 1), 'Show only 2 sessions with an open pull request to merge (1 ready now)');
    assert.equal(
        stage_title('create', 1, true),
        'Showing only 1 session with work in a worktree with no open pull request. Press to show every session'
    );
    assert.deepEqual(
        PR_STAGES.map((name) => STAGE_LABELS[name]),
        ['NEEDS PR', 'FIX PR', 'MERGE', 'CLEAN']
    );
});

test('a narrowed list keeps the heading and the parent of what it shows', () => {
    const base = { dim: false, focused: false, actions: [] };
    const rows = [
        { ...base, kind: 'cohort' as const, text: 'repo', cohort: 'repo' },
        { ...base, kind: 'session' as const, text: 'lead', session: 'lead', node_id: 'n1' },
        { ...base, kind: 'session' as const, text: 'child', session: 'child', node_id: 'n2', ancestors: ['n1'] },
        { ...base, kind: 'session' as const, text: 'other', session: 'other' },
    ];
    assert.deepEqual(
        only_rack_rows(rows, (row) => row.session === 'child').map((row) => row.text),
        ['repo', 'lead', 'child']
    );
});
