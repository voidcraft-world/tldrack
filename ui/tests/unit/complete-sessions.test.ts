import test, { describe } from 'node:test';
import assert from 'node:assert/strict';

import { COMPLETE_COHORT_LABEL, is_complete_session } from '../../src/engine/terminal/complete-sessions.ts';
import { build_rack_rows, type RackRow, type RackSession } from '../../src/engine/terminal/multi-terminal-layout.ts';
import { to_rack_session, with_island } from '../../src/engine/terminal/rack-view.ts';
import { parse_session_row } from '../../src/engine/terminal/terminal-status-logic.ts';
import { TERMINAL_STATUS_FLAGS } from '../../src/config/terminal-status-flags.ts';

/** A finished agent: idle, Laya judged its last turn done, in the main checkout. */
function done(overrides: Partial<RackSession> & { session: string }): RackSession {
    return { state: 'free', live: true, repo: 'my-app', work_done: { p: 0.1 }, ...overrides };
}

function working(overrides: Partial<RackSession> & { session: string }): RackSession {
    return { state: 'busy', live: true, repo: 'my-app', ...overrides };
}

const ISLAND = { path: '~/worktrees/my-app/feat-x', label: 'feat/x', title: 'Worktree: feat/x' };

function rows_of(sessions: RackSession[], max_sessions = 32): RackRow[] {
    return build_rack_rows({ sessions, focused: null, max_sessions });
}

function heads(rows: RackRow[]): string[] {
    return rows.filter((row) => row.kind === 'cohort').map((row) => row.text);
}

function names(rows: RackRow[], pick: (row: RackRow) => boolean = () => true): string[] {
    return rows.filter((row) => row.kind === 'session' && pick(row)).map((row) => row.session!);
}

describe('is_complete_session', () => {
    test('a finished agent in the main checkout is complete once its ✅ has been seen', () => {
        assert.equal(is_complete_session(done({ session: 'on-main' })), true);
    });

    test('an unread ✅ is never complete: Laya alone never hides a row', () => {
        assert.equal(is_complete_session(done({ session: 'on-main', state: 'done' })), false);
    });

    test('an unread answer is never complete, even on a row a host already marked seen', () => {
        assert.equal(is_complete_session(done({ session: 'on-main', work_done: { p: 0.1, answer: true } })), false);
    });

    test('finished but standing in a worktree is not complete', () => {
        assert.equal(is_complete_session(done({ session: 'wt-feat-x', island: ISLAND })), false);
    });

    test('a playbook step that is done is not held by the worktree its run shares', () => {
        const step = done({ session: 'step', island: ISLAND, step_done: true });
        assert.equal(is_complete_session(step), true);
        assert.equal(is_complete_session({ ...step, step_done: undefined }), false, 'at work, or back in a tree since');
        // A tree with work and no PR is still not this step's, once the bridge knows that there is none.
        for (const pr_state of ['none', 'closed', 'merged'] as const) {
            assert.equal(is_complete_session({ ...step, island: { ...ISLAND, pr_state } }), true, pr_state);
        }
        assert.equal(is_complete_session({ ...step, island: { ...ISLAND, pr_state: 'open' } }), false, 'its PR can still need it');
    });

    test('a done playbook step keeps every other rule', () => {
        const step = done({ session: 'step', island: ISLAND, step_done: true });
        const held: Partial<RackSession>[] = [
            { state: 'busy' }, // a follow-up at work
            { state: 'background' },
            { state: 'attention' }, // a question for the operator
            { state: 'done' }, // not looked at
            { work_done: { p: 0.1, answer: true } },
            { work_done: undefined },
            { open_work: { p: 0.9 } },
            { stop_failure: { kind: 'rate_limit', resets_at: null } as never },
            { live: false },
        ];
        for (const more of held) assert.equal(is_complete_session({ ...step, ...more }), false, JSON.stringify(more));
    });

    test('a playbook step its run still waits for is not complete, though its turn is over and nothing else holds it', () => {
        const step = done({ session: 'step', step_open: true });
        assert.equal(is_complete_session(step), false);
        assert.equal(is_complete_session({ ...step, step_open: undefined, step_done: true }), true, 'done');
        assert.equal(is_complete_session({ ...step, step_open: undefined }), true, 'skipped, or its run was stopped');
    });

    test('no Laya verdict, or one that left work open, is not complete', () => {
        assert.equal(is_complete_session(done({ session: 'a', work_done: undefined })), false);
        assert.equal(is_complete_session(done({ session: 'a', open_work: { p: 0.9 } })), false);
    });

    test('a row whose turn ended on a question for the operator is never complete, seen or unseen, whatever Laya says', () => {
        const asks: Partial<RackSession>[] = [{}, { work_done: { p: 0.01, answer: true } }, { work_done: { p: 0.01 }, open_work: undefined }];
        for (const more of asks) {
            const entry = done({ session: 'asks', ...more, state: 'attention' });
            assert.equal(is_complete_session(entry), false);
            const rows = rows_of([entry, done({ session: 'seen' })]);
            const band = rows.findIndex((row) => row.kind === 'cohort' && row.text.startsWith(COMPLETE_COHORT_LABEL));
            assert.ok(rows.findIndex((row) => row.session === 'asks') < band, 'above the band, in its project');
        }
    });

    test('a turn that is not over, was cut off, or whose session is gone is not complete', () => {
        for (const state of ['busy', 'attention', 'background', 'unknown'] as const) {
            assert.equal(is_complete_session(done({ session: 'a', state })), false, state);
        }
        assert.equal(is_complete_session(done({ session: 'a', stop_failure: { kind: 'rate_limit', resets_at: null } as never })), false);
        assert.equal(is_complete_session(done({ session: 'a', live: false })), false);
    });

    test('a service row is never complete', () => {
        assert.equal(is_complete_session(done({ session: 'laya-train' })), false);
    });

    test('turning the ✅ mark off empties the band with it', () => {
        const saved = TERMINAL_STATUS_FLAGS.work_done_mark;
        TERMINAL_STATUS_FLAGS.work_done_mark = false;
        try {
            assert.equal(is_complete_session(done({ session: 'a' })), false);
        } finally {
            TERMINAL_STATUS_FLAGS.work_done_mark = saved;
        }
    });
});

describe('the COMPLETE band', () => {
    test('a complete session leaves its project for a trailing band with a count head', () => {
        const rows = rows_of([working({ session: 'agent-a' }), done({ session: 'on-main' })]);
        // One project left, so it keeps no header; the band always draws its own.
        assert.deepEqual(heads(rows), [`${COMPLETE_COHORT_LABEL} · 1`]);
        assert.deepEqual(names(rows), ['agent-a', 'on-main']);
        const band = rows.slice(rows.findIndex((row) => row.kind === 'cohort'));
        assert.ok(band.every((row) => row.complete === true));
        assert.equal(rows.find((row) => row.session === 'agent-a')!.complete, undefined);
    });

    test('finished in a worktree stays with its project', () => {
        const rows = rows_of([working({ session: 'agent-a' }), done({ session: 'wt-feat-x', island: ISLAND })]);
        assert.deepEqual(heads(rows), []);
        assert.deepEqual(names(rows, (row) => row.complete === true), []);
    });

    test('done playbook steps join the band and leave the one that still works in the shared tree', () => {
        const rows = rows_of([
            done({ session: 'pick', island: ISLAND, step_done: true }),
            done({ session: 'compare', island: ISLAND, step_done: true }),
            done({ session: 'iterate', island: ISLAND }),
        ]);
        assert.deepEqual(names(rows, (row) => row.complete === true), ['compare', 'pick']);
        assert.deepEqual(names(rows), ['iterate', 'compare', 'pick']);
    });

    test('a done step with a child at work stays out of the band, and out of CLOSE ALL', () => {
        const parent = { id: 'p', parent_id: null } as never;
        const child = { id: 'c', parent_id: 'p' } as never;
        const rows = rows_of([
            done({ session: 'step', island: ISLAND, step_done: true, lineage: parent }),
            working({ session: 'helper', lineage: child }),
        ]);
        assert.deepEqual(names(rows, (row) => row.complete === true), []);
    });

    test('the band sorts after every cohort, (no path) included', () => {
        const rows = rows_of([
            done({ session: 'b-read' }),
            done({ session: 'a-read' }),
            working({ session: 'docs', repo: 'my-docs' }),
            working({ session: 'vc-1', repo: null, cwd: null }),
            working({ session: 'agent-a' }),
        ]);
        assert.deepEqual(heads(rows), ['my-app — 1 working', 'my-docs — 1 working', '(no path) — 1 working', `${COMPLETE_COHORT_LABEL} · 2`]);
        assert.deepEqual(names(rows, (row) => row.complete === true), ['a-read', 'b-read']);
    });

    test('an unread ✅ stays with its project until opened, then joins the band', () => {
        const unread = rows_of([working({ session: 'agent-a' }), done({ session: 'on-main', state: 'done' })]);
        assert.deepEqual(heads(unread), []);
        assert.deepEqual(names(unread, (row) => row.complete === true), []);
        assert.ok(names(unread).includes('on-main'));
        const seen = rows_of([working({ session: 'agent-a' }), done({ session: 'on-main' })]);
        assert.deepEqual(names(seen, (row) => row.complete === true), ['on-main']);
    });

    test('a family is complete only when every member is', () => {
        const parent = { id: 'p', parent_id: null } as never;
        const child = { id: 'c', parent_id: 'p' } as never;
        const mixed = rows_of([done({ session: 'parent', lineage: parent }), working({ session: 'child', lineage: child })]);
        assert.deepEqual(heads(mixed), []);
        const all = rows_of([done({ session: 'parent', lineage: parent }), done({ session: 'child', lineage: child })]);
        assert.deepEqual(heads(all), [`${COMPLETE_COHORT_LABEL} · 2`]);
        assert.deepEqual(names(all, (row) => row.complete === true), ['parent', 'child']);
    });

    test('complete families are the first behind +N MORE, even before a dead session', () => {
        const rows = rows_of([
            done({ session: 'a-done' }),
            done({ session: 'b-done' }),
            working({ session: 'gone', live: false }),
            working({ session: 'z-busy' }),
        ], 2);
        assert.deepEqual(names(rows), ['z-busy', 'gone']);
        assert.equal(rows.at(-1)!.text, '+2 MORE');
    });

    test('a rack that is all complete is the band alone', () => {
        const rows = rows_of([done({ session: 'on-main' })]);
        assert.deepEqual(heads(rows), [`${COMPLETE_COHORT_LABEL} · 1`]);
    });
});

describe('from the /snapshot row to the band', () => {
    // Three steps of one run, all drawn on its worktree by a `cd`, while each stands in the main checkout.
    const path = '/fixture/worktrees/my-app/round';
    const islands = [{ path, branch: 'round', has_work: true, landing: { how: 'ancestor', pr: null } as never }];
    function shown(session: string, more: Record<string, unknown>): RackSession {
        const row = parse_session_row({
            session,
            state: 'free',
            live: true,
            cwd: '/fixture/code/my-app',
            repo: 'my-app',
            work_done: true,
            open_work: false,
            open_work_p: 0.27,
            work_tree: { path, branch: 'round', main: '/fixture/code/my-app', by: 'cd' },
            playbook: { run: 'RUN-0a1b2c3d', playbook: 'P-0a1b2c3d', step: session, title: 'Morning round', step_title: session },
            ...more,
        });
        assert.ok(row, 'the fixture is a row');
        assert.equal(row.work_tree?.path, 'work_tree' in more ? undefined : path);
        return with_island(to_rack_session({ ...row, display: 'free', open_work_seen: undefined } as never), islands);
    }

    test('a done step reaches the band with its island still drawn; one at work does not', () => {
        const rows = rows_of([shown('compare', { step_done: true }), shown('iterate', {}), shown('older', { step_done: 'yes' })]);
        assert.deepEqual(names(rows, (row) => row.complete === true), ['compare']);
        assert.equal(rows.find((row) => row.session === 'compare')?.island?.path, path);
    });

    test('with no tree at all, a step its run waits for stays out of the band, and a skipped one joins it', () => {
        const on_main = { work_tree: undefined };
        const rows = rows_of([
            shown('iterate', { ...on_main, step_open: true }),
            shown('compare', { ...on_main, step_done: true }),
            shown('skipped', on_main),
            shown('older', { ...on_main, step_open: 'yes' }),
        ]);
        assert.deepEqual(names(rows, (row) => row.complete === true), ['compare', 'older', 'skipped']);
        assert.ok(names(rows).includes('iterate'));
    });
});

describe('with_island', () => {
    test('joins the worktree a session stands in, so the band can see it', () => {
        const islands = [{ path: '~/worktrees/my-app/feat-x', branch: 'feat/x' }];
        const inside = with_island(done({ session: 'agent', cwd: '~/worktrees/my-app/feat-x/ui' }), islands);
        assert.equal(inside.island?.path, '~/worktrees/my-app/feat-x');
        assert.equal(is_complete_session(inside), false);
        const main = with_island(done({ session: 'on-main', cwd: '~/code/my-app' }), islands);
        assert.equal(main.island, undefined);
        assert.equal(is_complete_session(main), true);
    });
});
