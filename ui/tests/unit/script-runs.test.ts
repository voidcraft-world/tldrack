/**
 * RECENT RUNS (`script-runs-client.ts`): the ring read down to a few rows, the bridge's refusal read as no section,
 * and the gate: the `script_runner` switch first, so a rack with the runner off sends no `/script-runs` request at
 * all. The owner runs against a fake bridge, so every request it sends is counted by path.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
    SCRIPT_RUNNER_FEATURE,
    SCRIPT_RUNS_SHOWN,
    create_script_runs_owner,
    fetch_script_runs,
    parse_script_run,
    parse_script_runs,
} from '../../src/agent-rack/script-runs-client.ts';
import type { FetchImpl } from '../../src/agent-rack/worktree-client.ts';
import { build_rack_payload } from '../../src/engine/terminal/rack-view.ts';

const BRIDGE = 'http://rack.test:7682';
const base_url = (path: string): string => `${BRIDGE}${path}`;

/** A ring entry as `script_runs.py` `_view` writes it. */
function ring_run(id: string, outcome: string | null, extra: Record<string, unknown> = {}): Record<string, unknown> {
    return {
        id,
        session: 'rs-dev-a',
        source: 'stdin',
        script_bytes: 120,
        timeout_s: 100,
        started_at: 1_797_000_000,
        ended_at: outcome === null ? null : 1_797_000_002,
        outcome,
        seconds: outcome === null ? null : 1.5,
        exit_code: outcome === 'ok' ? 0 : null,
        signal: null,
        result_bytes: outcome === 'ok' ? 2048 : null,
        stdout_bytes: 0,
        stderr_bytes: 0,
        ...extra,
    };
}

function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

test('a ring entry is read down to what the readout draws; an unreadable one is left out', () => {
    assert.deepEqual(parse_script_run(ring_run('sr-000000000001', 'ok')), {
        id: 'sr-000000000001',
        session: 'rs-dev-a',
        outcome: 'ok',
        started_at: 1_797_000_000,
        seconds: 1.5,
        result_bytes: 2048,
        timeout_s: 100,
    });
    assert.equal(parse_script_run(ring_run('sr-000000000002', null))?.outcome, 'running');
    assert.equal(parse_script_run(ring_run('sr-000000000003', 'lost'))?.outcome, 'lost');
    assert.equal(parse_script_run(ring_run('sr-000000000004', 'exploded')), null);
    assert.equal(parse_script_run({ ...ring_run('sr-000000000005', 'ok'), session: 7 }), null);
    assert.equal(parse_script_run(null), null);

    const many = Array.from({ length: 9 }, (_, i) => ring_run(`sr-00000000001${i}`, i === 0 ? null : 'ok'));
    const view = parse_script_runs({ ok: true, runs: [ring_run('sr-bad', 'nope'), ...many], max: 50 });
    assert.equal(view?.runs.length, SCRIPT_RUNS_SHOWN);
    assert.equal(view?.running, 1);
    assert.equal(parse_script_runs({ ok: true }), null);
});

test('the bridge refusing (runner off) or predating the route is no section; a failure is no answer', async () => {
    const asked: string[] = [];
    const reply = (status: number, body: unknown): FetchImpl => async (input) => {
        asked.push(String(input));
        return json(status, body);
    };
    assert.deepEqual(await fetch_script_runs(base_url, reply(403, { ok: false, code: 'runner_off', error: 'off' })), { kind: 'off' });
    assert.deepEqual(await fetch_script_runs(base_url, reply(404, { error: 'unknown path /script-runs' })), { kind: 'off' });
    assert.equal(await fetch_script_runs(base_url, reply(500, { error: 'boom' })), null);
    assert.equal(await fetch_script_runs(base_url, () => Promise.reject(new Error('down'))), null);
    const on = await fetch_script_runs(base_url, reply(200, { ok: true, runs: [ring_run('sr-000000000001', 'ok')], max: 50 }));
    assert.equal(on?.kind, 'on');
    assert.ok(asked.every((url) => url === `${BRIDGE}/script-runs?limit=${SCRIPT_RUNS_SHOWN}`));
});

/** A `/features` body with the runner's row, as the bridge's `view()` writes it (only the fields read here). */
function features(on: boolean | undefined): unknown {
    const rows = [{ key: 'shared_memory', on: false }];
    if (on !== undefined) rows.push({ key: SCRIPT_RUNNER_FEATURE, on });
    return { features: rows, error: null, builtins: [] };
}

/** The owner against a fake bridge: `/features` answers `runner`, `/script-runs` answers `ring`. Every request is
 *  counted by path, and the owner's two pollers share one fake interval list. */
function rig(runner: boolean | undefined, ring: { status: number; body: unknown }) {
    const state = { runner, ring, visible: true, features: 0, runs: 0, changes: 0, intervals: [] as Array<() => void> };
    const owner = create_script_runs_owner({
        base_url,
        on_change: () => void (state.changes += 1),
        visible: () => state.visible,
        fetch_impl: async (input) => {
            const url = String(input);
            if (url.endsWith('/features')) {
                state.features += 1;
                return json(200, features(state.runner));
            }
            state.runs += 1;
            return json(state.ring.status, state.ring.body);
        },
        set_interval: (fn) => {
            state.intervals.push(fn);
            return state.intervals.length as unknown as ReturnType<typeof setInterval>;
        },
        clear_interval: () => void (state.intervals = []),
    });
    const settle = async (): Promise<void> => {
        for (let i = 0; i < 4; i++) await new Promise((resolve) => setImmediate(resolve));
    };
    const poll = async (): Promise<void> => {
        for (const fn of [...state.intervals]) fn();
        await settle();
    };
    return { state, owner, poll, settle };
}

const RING_ON = { status: 200, body: { ok: true, runs: [ring_run('sr-000000000001', null)], max: 50 } };

test('with the runner off the page sends ZERO /script-runs requests and grows no section', async () => {
    for (const runner of [false, undefined]) {
        const { state, owner, poll, settle } = rig(runner, RING_ON);
        await settle();
        for (let i = 0; i < 10; i++) await poll();
        assert.equal(state.runs, 0, `runner ${String(runner)}: not one /script-runs request`);
        assert.ok(state.features > 0, 'the switch itself is read');
        assert.equal(owner.view(), undefined);
        assert.equal(owner.on(), false);
        await owner.tick(); // a page return asks the switch again, and still nothing else
        assert.equal(state.runs, 0);
        owner.dispose();
        assert.deepEqual(state.intervals, []);
    }
});

test('the switch turned on reads the ring at once; on, every poll; hidden, nothing', async () => {
    const { state, owner, poll, settle } = rig(false, RING_ON);
    await settle();
    assert.equal(state.runs, 0);
    state.runner = true;
    await owner.tick(); // the page came back from Settings
    await settle();
    assert.equal(owner.on(), true);
    assert.ok(state.runs >= 1, 'switched on: the ring is read without waiting a poll');
    assert.equal(owner.view()?.running, 1);
    const before = state.runs;
    await poll();
    assert.equal(state.runs, before + 1, 'on: every poll');
    state.visible = false;
    await poll();
    assert.equal(state.runs, before + 1, 'hidden: nothing');
    owner.dispose();
});

test('the bridge refusing the ring rereads the switch at once, and a switch gone off drops the section', async () => {
    const { state, owner, settle, poll } = rig(true, RING_ON);
    await settle();
    await poll();
    assert.ok(owner.view());
    // Switched off in another tab: the ring answers 403 before the switch's own poll comes round.
    state.runner = false;
    state.ring = { status: 403, body: { ok: false, code: 'runner_off', error: 'the script runner is off for this rack' } };
    const features_before = state.features;
    await owner.tick();
    await settle();
    assert.ok(state.features > features_before, 'the refusal rereads the switch');
    assert.equal(owner.on(), false);
    assert.equal(owner.view(), undefined);
    const runs = state.runs;
    for (let i = 0; i < 5; i++) await poll();
    assert.equal(state.runs, runs, 'off again: no more ring reads');
    owner.dispose();
});

test('a failed read keeps the section; a repaint only when a row moved', async () => {
    const { state, owner, poll, settle } = rig(true, RING_ON);
    await settle();
    await poll();
    const changes = state.changes;
    await poll();
    assert.equal(state.changes, changes, 'the same rows: no repaint');
    state.ring = { status: 500, body: { error: 'boom' } };
    await poll();
    assert.equal(owner.view()?.runs[0]?.outcome, 'running', 'a failure keeps the last answer');
    state.ring = { status: 200, body: { ok: true, runs: [ring_run('sr-000000000001', 'ok')], max: 50 } };
    await poll();
    assert.equal(owner.view()?.runs[0]?.outcome, 'ok');
    assert.equal(state.changes, changes + 1);
    owner.dispose();
});

test('the payload carries the readout only when the host has one, and says the runner is on only when it is', () => {
    const view = parse_script_runs({ runs: [ring_run('sr-000000000001', 'ok')] });
    assert.ok(view);
    const base = { rows: [], focused: null, reachable: true, max_sessions: 10, attached: true };
    assert.equal('script_runs' in build_rack_payload(base), false);
    assert.deepEqual(build_rack_payload({ ...base, script_runs: view }).script_runs, view);
    assert.equal('script_runner' in build_rack_payload(base), false);
    assert.equal('script_runner' in build_rack_payload({ ...base, script_runner: false }), false);
    assert.equal(build_rack_payload({ ...base, script_runner: true }).script_runner, true);
});
