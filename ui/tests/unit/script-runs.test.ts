/**
 * RECENT RUNS (`script-runs-client.ts`): the ring read down to a few rows, the bridge's refusal read as no section,
 * and the pace of asking, slow while the runner is off and every poll while it is on. The owner runs against a fake
 * bridge on a fake clock, so every `/script-runs` request it sends is counted.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
    SCRIPT_RUNS_OFF_POLL_MS,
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

function rig(initial: { status: number; body: unknown }) {
    const state = { ...initial, now: 1_000_000, visible: true, asked: 0, changes: 0, interval: null as (() => void) | null };
    const owner = create_script_runs_owner({
        base_url,
        on_change: () => void (state.changes += 1),
        visible: () => state.visible,
        now: () => state.now,
        fetch_impl: async () => {
            state.asked += 1;
            return json(state.status, state.body);
        },
        set_interval: (fn) => {
            state.interval = fn;
            return 1 as unknown as ReturnType<typeof setInterval>;
        },
        clear_interval: () => void (state.interval = null),
    });
    const poll = async (): Promise<void> => {
        state.interval?.();
        await new Promise((resolve) => setImmediate(resolve));
    };
    return { state, owner, poll };
}

test('while the runner is off the page asks rarely, grows nothing, and a switch turned on shows within that', async () => {
    const { state, owner, poll } = rig({ status: 403, body: { ok: false, code: 'runner_off', error: 'off' } });
    await poll(); // the start's own read
    assert.equal(state.asked, 1);
    assert.equal(owner.view(), undefined);
    for (let i = 0; i < 5; i++) await poll();
    assert.equal(state.asked, 1, 'off: no ask before the off interval');

    state.status = 200;
    state.body = { ok: true, runs: [ring_run('sr-000000000001', null)], max: 50 };
    state.now += SCRIPT_RUNS_OFF_POLL_MS;
    await poll();
    assert.equal(state.asked, 2);
    assert.equal(owner.view()?.running, 1);

    await poll();
    await poll();
    assert.equal(state.asked, 4, 'on: every poll');

    state.visible = false;
    await poll();
    assert.equal(state.asked, 4, 'hidden: nothing');
    owner.dispose();
    assert.equal(state.interval, null);
});

test('a failed read keeps the section; a repaint only when a row moved', async () => {
    const { state, owner, poll } = rig({ status: 200, body: { ok: true, runs: [ring_run('sr-000000000001', null)], max: 50 } });
    await poll();
    const changes = state.changes;
    await poll();
    assert.equal(state.changes, changes, 'the same rows: no repaint');
    state.status = 500;
    await poll();
    assert.equal(owner.view()?.runs[0]?.outcome, 'running', 'a failure keeps the last answer');
    state.status = 200;
    state.body = { ok: true, runs: [ring_run('sr-000000000001', 'ok')], max: 50 };
    await poll();
    assert.equal(owner.view()?.runs[0]?.outcome, 'ok');
    assert.equal(state.changes, changes + 1);
    owner.dispose();
});

test('the payload carries the readout only when the host has one', () => {
    const view = parse_script_runs({ runs: [ring_run('sr-000000000001', 'ok')] });
    assert.ok(view);
    const base = { rows: [], focused: null, reachable: true, max_sessions: 10, attached: true };
    assert.equal('script_runs' in build_rack_payload(base), false);
    assert.deepEqual(build_rack_payload({ ...base, script_runs: view }).script_runs, view);
});
