import test from 'node:test';
import assert from 'node:assert/strict';

import { auto_cleanup_preview, fetch_branches } from '../../src/agent-rack/worktree-client.ts';
import {
    auto_cleanup_of,
    auto_headline,
    auto_preview_of,
    kept_name,
    landed_word,
    type AutoCleanup,
} from '../../src/engine/terminal/auto-cleanup.ts';

const WIRE = {
    on: true,
    wait_hours: 24,
    no_work_wait_hours: 72,
    per_pass: 5,
    today: 12,
    next_pass_at: 2000,
    removed: [{ at: 1000, branch: 'feat/door', how: 'squash', pr: 7 }],
    last_pass: {
        at: 1500,
        removed: 5,
        waiting: 3,
        stopped: null,
        kept: [
            { branch: 'feat/lamp', path: '~/worktrees/app/feat-lamp', code: 'ignored', reason: 'would lose .env' },
            { branch: null, path: '~/worktrees/app/loose', code: 'detached', reason: 'no branch is checked out' },
        ],
    },
};
const auto = (over: Partial<AutoCleanup> = {}): AutoCleanup => ({ ...auto_cleanup_of(WIRE)!, ...over });

test('the block is read whole, and one from an older plugin is none', () => {
    assert.deepEqual(auto_cleanup_of(WIRE), WIRE);
    for (const wrong of [undefined, null, [], 'on', {}, { on: 'yes', wait_hours: 24 }, { on: true }]) assert.equal(auto_cleanup_of(wrong), null);
});

test('a row this page cannot read is dropped, never drawn with a hole in it', () => {
    const read = auto_cleanup_of({
        ...WIRE,
        removed: [{ branch: 'x' }, null, 4, ...WIRE.removed],
        last_pass: { ...WIRE.last_pass, kept: [{ branch: 'x' }, { reason: 'nameless' }, ...WIRE.last_pass.kept] },
    });
    assert.deepEqual(read?.removed, WIRE.removed);
    assert.deepEqual(read?.last_pass?.kept, WIRE.last_pass.kept);
});

test('the headline says what went today, what stayed and what is next', () => {
    assert.equal(auto_headline(auto()), 'AUTO-CLEANED 12 TODAY · KEPT 2 · 3 NEXT');
    assert.equal(auto_headline(auto({ today: 0, last_pass: null })), 'AUTO-CLEANED 0 TODAY · FIRST PASS SOON');
    assert.equal(
        auto_headline(auto({ last_pass: { at: 1, removed: 0, waiting: 0, stopped: 'feat/x: fatal', kept: [] } })),
        'AUTO-CLEANED 12 TODAY · KEPT 0 · STOPPED'
    );
});

test('off, it is shown only on a day it removed something', () => {
    assert.equal(auto_headline(auto({ on: false, today: 0 })), null);
    assert.equal(auto_headline(null), null);
    assert.match(auto_headline(auto({ on: false })) ?? '', / · OFF$/);
});

test('a kept tree is named by its branch, and a detached one by its path', () => {
    assert.deepEqual(auto().last_pass?.kept.map(kept_name), ['feat/lamp', '~/worktrees/app/loose']);
    assert.equal(landed_word({ how: 'squash', pr: 7 }), 'PR #7');
    assert.equal(landed_word({ how: 'squash', pr: null }), 'squash');
    assert.equal(landed_word({ how: null, pr: null }), 'landed');
});

test('a dry run is asked for once by POST and then only read', async () => {
    const calls: Array<[string, string, unknown]> = [];
    const answers = [
        { ok: true, started: true },
        { preview: { status: 'running', done: 3, total: 9 } },
        { preview: { status: 'ready', take: [{ branch: 'feat/door', how: 'pr', pr: 7, committed_at: 10 }], keep: WIRE.last_pass.kept } },
    ];
    const fetch_impl = (async (url: string, options: RequestInit) => {
        calls.push([options.method ?? 'GET', url, options.body ? JSON.parse(String(options.body)) : null]);
        return Response.json(answers.shift());
    }) as unknown as typeof fetch;
    const base = (path: string) => `http://rack${path}`;
    assert.equal((await auto_cleanup_preview(base, fetch_impl, true))?.status, 'running');
    assert.deepEqual(await auto_cleanup_preview(base, fetch_impl, false), { status: 'running', done: 3, total: 9 });
    const ready = await auto_cleanup_preview(base, fetch_impl, false);
    assert.deepEqual(ready, {
        status: 'ready',
        take: [{ branch: 'feat/door', how: 'pr', pr: 7, committed_at: 10 }],
        keep: WIRE.last_pass.kept,
    });
    const url = 'http://rack/plugin/worktree/auto-cleanup';
    assert.deepEqual(calls, [['POST', url, { action: 'preview' }], ['GET', url, null], ['GET', url, null]]);
});

test('a dry run that failed says why, and one that was never asked for is none', async () => {
    assert.deepEqual(auto_preview_of({ status: 'error', error: 'git listed no worktrees' }), { status: 'error', error: 'git listed no worktrees' });
    assert.equal(auto_preview_of(null), null);
    const refusing = (async () => Response.json({ error: 'not found' }, { status: 404 })) as unknown as typeof fetch;
    assert.deepEqual(await auto_cleanup_preview((path) => path, refusing, true), { status: 'error', error: 'not found' });
    assert.equal(await auto_cleanup_preview((path) => path, refusing, false), null);
});

test('GET /branches carries the block and tells its pins from forced ones', async () => {
    const tip = { oid: 'f'.repeat(40), sha: 'ffff', committed_at: 1, subject: 's' };
    const body = { branches: [], auto_cleanup: WIRE, archived: [{ ...tip, branch: 'a', auto: true }, { ...tip, branch: 'b' }] };
    const answering = (raw: unknown) => (async () => Response.json(raw)) as unknown as typeof fetch;
    const state = await fetch_branches((path) => path, answering(body));
    assert.deepEqual(state?.auto_cleanup, WIRE);
    assert.deepEqual(state?.archived.map((row) => [row.branch, row.auto]), [['a', true], ['b', undefined]]);
    assert.equal((await fetch_branches((path) => path, answering({ branches: [] })))?.auto_cleanup, null);
});
