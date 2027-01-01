/**
 * Which snapshots the transport the page really runs (`rack-http-transport.ts`) hands on, against a fake bridge on a fake
 * clock: a push that repeats the last payload is left out for a poll interval, and nothing else ever is. Then the gate alone
 * (`repeat-gate.ts`), against each input that a payload is built from: a new one does not type-check until it is listed here.
 */
import { afterEach, beforeEach, describe, mock, test } from 'node:test';
import assert from 'node:assert/strict';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import { with_payload_overlay, type RackPayload } from '../../src/agent-rack/rack-transport.ts';
import { create_repeat_gate, same_data } from '../../src/agent-rack/repeat-gate.ts';
import { TERMINAL_STATUS_FLAGS } from '../../src/config/terminal-status-flags.ts';
import { TURN_END_CONFIRM_MS } from '../../src/engine/terminal/rack-ingestor.ts';
import { steady_usage_age, usage_age_label } from '../../src/engine/terminal/usage-age.ts';
import { build_rack_payload, type RackViewInput } from '../../src/engine/terminal/rack-view.ts';

const POLL_MS = TERMINAL_STATUS_FLAGS.poll_interval_ms;
const NOW_MS = 1_788_700_000_000;

class FakeStream {
    static last: FakeStream;
    onopen: (() => void) | null = null;
    onerror: (() => void) | null = null;
    readyState = 1;
    private readonly heard = new Map<string, (event: { data: string }) => void>();
    constructor() {
        FakeStream.last = this;
    }
    addEventListener(name: string, listener: (event: { data: string }) => void): void {
        this.heard.set(name, listener);
    }
    close(): void {}
    frame(event: string, data: unknown): void {
        this.heard.get(event)?.({ data: JSON.stringify(data) });
    }
}

const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch, EventSource: globalThis.EventSource };
/** The tool each session is at, as the bridge would answer now. */
let tools: Record<string, string>;
let missions: unknown[];
/** What `/snapshot` holds beside the sessions. */
let extras: Record<string, unknown>;
let page: EventTarget & { hidden: boolean };
let transport: ReturnType<typeof create_http_transport>;
let seen: RackPayload[];

const snapshot = () => ({
    ...extras,
    sessions: Object.entries(tools).map(([session, tool]) => ({ session, state: 'busy', live: true, activity: { tool, detail: null } })),
});
const push = (): void => FakeStream.last.frame('snapshot', snapshot());
const tool_of = (payload: RackPayload | undefined, session: string): unknown =>
    payload?.sessions.find((row) => row.session === session)?.activity?.tool;

async function flush(): Promise<void> {
    for (let i = 0; i < 8; i++) await new Promise((resolve) => setImmediate(resolve));
}

beforeEach(async () => {
    page = Object.assign(new EventTarget(), { hidden: false, visibilityState: 'visible' });
    tools = { 'vc-1': 'Read', 'vc-2': 'Read' };
    missions = [];
    extras = {};
    Object.assign(globalThis, {
        document: page,
        window: new EventTarget(),
        EventSource: FakeStream,
        fetch: async (input: RequestInfo | URL) => {
            const body = { '/snapshot': snapshot() as unknown, '/missions': { missions } }[new URL(String(input)).pathname];
            return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
        },
    });
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: NOW_MS });
    transport = create_http_transport({ ttyd_origin: 'http://rack.test:7681', bridge_origin: 'http://rack.test:7682' });
    await flush();
    FakeStream.last.onopen?.();
    seen = [];
    transport.subscribe((payload) => seen.push(payload));
    push();
    await flush();
    seen.length = 0;
});

afterEach(() => {
    transport.dispose();
    mock.timers.reset();
    Object.assign(globalThis, saved);
});

test('a burst of pushes that change nothing is not drawn, and the one that does is drawn at once', () => {
    for (let i = 0; i < 20; i++) push();
    assert.equal(seen.length, 0);
    tools['vc-2'] = 'Edit';
    push();
    assert.equal(seen.length, 1);
    assert.equal(tool_of(seen[0], 'vc-2'), 'Edit');
    for (let i = 0; i < 20; i++) push();
    assert.equal(seen.length, 1);
});

test('a change that is taken back is two draws, and the last one is what is so', () => {
    tools['vc-1'] = 'Bash';
    push();
    tools['vc-1'] = 'Read';
    push();
    assert.deepEqual(seen.map((payload) => tool_of(payload, 'vc-1')), ['Bash', 'Read']);
});

test('a finish is drawn half a second after its push, not at the next poll', async () => {
    const finished = () => ({ ...snapshot(), sessions: snapshot().sessions.map((row) => ({ ...row, state: 'free' })) });
    globalThis.fetch = async (input) =>
        String(input).endsWith('/snapshot') ? Response.json(finished()) : new Response('{}', { status: 404 });
    const states = () => seen.at(-1)?.sessions.map(({ state }) => state);
    FakeStream.last.frame('snapshot', finished());
    mock.timers.tick(TURN_END_CONFIRM_MS - 1);
    await flush();
    assert.ok(seen.every((payload) => payload.sessions.every(({ state }) => state === 'busy')));
    mock.timers.tick(1);
    await flush();
    assert.deepEqual(states(), ['free', 'done'], 'the first one is on screen, so it is read already');
});

test('a session that ended leaves at once', () => {
    delete tools['vc-2'];
    push();
    assert.deepEqual(seen.at(-1)?.sessions.map(({ session }) => session), ['vc-1']);
});

test('a click between two repeats is drawn before it returns, on the row that was pressed, and a second one is too', () => {
    push();
    transport.send('select', 'vc-2');
    assert.deepEqual(seen.map(({ focused }) => focused), ['vc-2']);
    push();
    assert.equal(seen.length, 1);
    // The same payload again, but the operator asked: never left out.
    transport.send('select', 'vc-2');
    assert.deepEqual(seen.map(({ focused }) => focused), ['vc-2', 'vc-2']);
});

test('a feed that changed between two repeats is drawn, and a repeat after it is not', async () => {
    missions = [{ id: 'm-1', title: 'Paint the shed', brief: '', created_at: 1, closed_at: null, members: [], notes: [], note_count: 0 }];
    const drawn = (): boolean => JSON.stringify(seen.at(-1)?.missions ?? null).includes('Paint the shed');
    for (let waited = 0; waited < 60_000 && !drawn(); waited += 1000) {
        mock.timers.tick(1000);
        await flush();
    }
    assert.ok(drawn(), 'the mission was never drawn');
    const count = seen.length;
    push();
    assert.equal(seen.length, count);
});

test('a quiet rack is drawn at each poll as before, so its ages move at the pace they had', async () => {
    const at: number[] = [];
    transport.subscribe(() => at.push(Date.now()));
    at.length = 0;
    for (let elapsed = 0; elapsed < 10 * POLL_MS; elapsed += 500) {
        mock.timers.tick(500);
        await flush();
    }
    assert.equal(at.length, 10);
    assert.ok(at.every((when, index) => index === 0 || when - at[index - 1]! === POLL_MS), JSON.stringify(at));
});

test('a poll is drawn however short a time after a draw, for an action asks for one when it is done', async () => {
    tools['vc-1'] = 'Bash';
    push();
    assert.equal(seen.length, 1);
    mock.timers.tick(100);
    transport.refresh();
    await flush();
    assert.equal(seen.length, 2);
    push();
    assert.equal(seen.length, 2);
});

test('while every poll is overtaken by a push, a repeat is drawn once per poll interval', () => {
    for (let elapsed = 0; elapsed < 4; elapsed += 1) {
        mock.timers.setTime(Date.now() + POLL_MS / 2);
        push();
    }
    assert.equal(seen.length, 2);
});

test('whatever else a push carries is drawn at once when it alone changed', () => {
    const profile = { id: 'shell', label: 'SHELL', kind: 'shell', available: true };
    const bridge = { pid: 1, port: 7681, launched_by: { kind: 'cli', label: 'cli' } };
    for (const change of [
        { profiles: [profile] }, { profiles: [{ ...profile, cli_found: false }] }, { launch_pick: { id: 'shell', label: null, reason: '', spent: false } },
        { next_step: { mode: 'live' } }, { plugins: { devices: {} } }, { for_you_rev: '0123456789abcdef00000001' }, { session_inspector: true },
        { bridge }, { bridge: { ...bridge, port: 7781 } },
    ]) {
        const before = seen.length;
        extras = { ...extras, ...change };
        push();
        assert.equal(seen.length, before + 1, JSON.stringify(change));
        push();
        assert.equal(seen.length, before + 1, `${JSON.stringify(change)}, again`);
    }
});

test('an age that ticks with every push is drawn when its text changes, and not before', () => {
    const push_aged = (age_seconds: number): void => {
        const usage = { age_seconds, five_hour: { used_percentage: 40, resets_at: null } };
        // Each of these moves in every real snapshot, and none of them is drawn by itself.
        extras = { profiles: [{ id: 'a', label: 'A', kind: 'claude', usage }], bridge: { pid: 1, port: 7681, uptime_seconds: age_seconds, launched_by: { kind: 'cli', label: 'cli' } } };
        push();
    };
    push_aged(200.1);
    seen.length = 0;
    for (const age of [200.4, 201.2, 209.9]) push_aged(age);
    assert.equal(seen.length, 0);
    push_aged(210); // 3m reads 4m
    assert.equal(seen.length, 1);
    assert.equal(usage_age_label(seen[0]!.profiles![0]!.usage!.age_seconds), ' · as of 4m ago');
});

test('the age that a payload carries reads as the bridge\'s own does', () => {
    for (let age = 0; age < 7170; age += 0.7) assert.equal(usage_age_label(steady_usage_age(age)), usage_age_label(age), String(age));
    assert.equal(usage_age_label(steady_usage_age(3 * 3600)), ' · as of 3h ago');
    assert.equal(usage_age_label(undefined), '');
});

test('what the operator just did is drawn before the call returns, whatever was drawn last', () => {
    for (const act of [
        () => transport.send('new', undefined, 'shell'), // the pending launch
        () => transport.send('devices'),
        () => transport.send('devices'),
        () => transport.send('connect'),
        () => transport.send('select', 'vc-1'),
        () => transport.send('kill', 'vc-1'), // the pane lets go of it first
    ]) {
        push();
        const before = seen.length;
        act();
        assert.ok(seen.length > before, String(act));
    }
});

test('an overlay of the page itself is drawn over a payload whose repeats were left out', () => {
    let loading: string | null = null;
    const drawn: RackPayload[] = [];
    const overlaid = with_payload_overlay(transport, () => (loading === null ? {} : { pane_loading: loading }));
    overlaid.subscribe((payload) => drawn.push(payload));
    push();
    push();
    loading = 'vc-1';
    overlaid.refresh_overlay();
    assert.equal(drawn.at(-1)?.pane_loading, 'vc-1');
    assert.equal(tool_of(drawn.at(-1), 'vc-1'), 'Read');
});

test('a clock that stepped back holds nothing up', () => {
    mock.timers.setTime(NOW_MS - 3_600_000);
    push();
    assert.equal(seen.length, 1);
});

test('a page that comes back shows what changed while it was hidden', async () => {
    page.hidden = true;
    page.dispatchEvent(new Event('visibilitychange'));
    push();
    tools['vc-1'] = 'Write'; // no push: the stream slept
    Object.assign(page, { hidden: false });
    page.dispatchEvent(new Event('visibilitychange'));
    await flush();
    assert.equal(tool_of(seen.at(-1), 'vc-1'), 'Write');
});

test('a listener that came late does not cost the others a change, and hears the next snapshot', () => {
    const late: RackPayload[] = [];
    transport.subscribe((payload) => late.push(payload));
    assert.equal(late.length, 1, 'what is so now, at once');
    push();
    assert.equal(late.length, 2);
    assert.equal(seen.length, 1);
});

test('nothing is handed on after the page is gone', async () => {
    transport.dispose();
    tools['vc-1'] = 'Bash';
    push();
    mock.timers.tick(2 * POLL_MS);
    await flush();
    assert.equal(seen.length, 0);
});

describe('each input that a payload is built from', () => {
    const DISK = { free: 50, total: 100, age_s: 1 };
    const machine = { name: 'box-2', disk: null, power: null, thermal: null };
    const row = { session: 'vc-1', state: 'busy', live: true, display: 'busy', cwd: '/invented/tree', title: null };
    const base = { rows: [row], focused: null, reachable: true, max_sessions: 50 };
    type Change = { from?: unknown; to: unknown; beside?: Partial<Record<keyof RackViewInput, unknown>> };
    /** Every one, by its name: the type asks for the ones that are added later. `from` is absent unless it is given. */
    const changes: Record<keyof RackViewInput, Change> = {
        rows: { from: [row], to: [{ ...row, state: 'free', display: 'free' }] },
        focused: { from: null, to: 'vc-1' },
        asked: { to: { session: 'vc-2', state: 'ended' } },
        reachable: { from: true, to: false },
        max_sessions: { from: 50, to: 51 },
        ttyd_port: { from: 7681, to: 7781 },
        attached: { from: true, to: false },
        in_world: { from: true, to: false },
        worktrees: { from: [], to: [{ branch: 'fix' }] },
        task_groups: { to: {} },
        worktree_repos: { from: [], to: [{ key: 'notes' }] },
        missions: { from: [], to: [{ id: 'm-1' }] },
        attach_only: { from: [], to: ['vc-1'] },
        access: { to: { kind: 'blocked' } },
        profiles: { from: [], to: [{ id: 'shell' }] },
        launch_pick: { from: { id: 'a' }, to: { id: 'b' } },
        next_step_mode: { from: 'shadow', to: 'live' },
        launch_notice: { to: 'Could not start' },
        devices_open: { from: true, to: false, beside: { devices_mounted: true } },
        devices_history: { from: { devices: [] }, to: { devices: [], span_s: 1 }, beside: { devices_mounted: true } },
        closed: { from: { count: 0 }, to: { count: 1 } },
        chat_search: { from: { query: 'a' }, to: { query: 'b' } },
        lead: { from: { runs: [] }, to: { runs: [{ id: 'R1' }] } },
        plans: { from: { plans: [] }, to: { plans: [{ key: 'p' }] } },
        repo: { from: { open: false }, to: { open: true } },
        review_counts: { from: { lines: [] }, to: { lines: [{ id: 'runs' }] } },
        reviews: { from: { recent: [] }, to: { recent: [{ id: 'r' }] } },
        votes: { from: { ungraded: 1 }, to: { ungraded: 2 } },
        settings_requests: { to: { client: null, requests: [] } },
        settings_asking: { from: {}, to: { l1: 'r1' }, beside: { rows: [{ ...row, lineage: { id: 'l1' } }] } },
        for_you_rev: { from: 'a', to: 'b' },
        playbooks_heard: { from: 1, to: 2 },
        diagnostics: { to: { mode: 'live', ended: [] } },
        islands: { from: [], to: [{ path: '/invented/tree', branch: 'fix' }] },
        services: { from: [], to: [{ session: 'svc-web', name: 'web', state: 'up' }], beside: { rows: [{ ...row, session: 'svc-web' }] } },
        pending_profiled: { from: null, to: 'vc-2' },
        spawning: { from: null, to: 'vc-2' },
        devices: { to: { sample_s: 2, devices: [] } },
        devices_mounted: { from: false, to: true },
        devices_vitals: { from: { devices: [machine] }, to: { devices: [{ ...machine, disk: DISK }] }, beside: { devices_open: false } },
    };

    for (const [name, { from, to, beside }] of Object.entries(changes)) {
        test(`${name} alone makes it another payload`, () => {
            const built = (value: unknown): RackPayload =>
                build_rack_payload({ ...base, ...beside, ...(value === undefined ? {} : { [name]: value }) } as unknown as RackViewInput);
            const gate = create_repeat_gate(() => POLL_MS);
            assert.equal(gate.is_repeat(built(from)), false, 'the first one');
            gate.delivered(built(from));
            assert.equal(gate.is_repeat(built(from)), true, 'built again from the same');
            assert.equal(gate.is_repeat(built(to)), false);
        });
    }
});

describe('same_data', () => {
    test('reads into rows and tells every kind of difference', () => {
        const row = () => ({ name: 'a', tags: ['x', 'y'], at: null as number | null, deep: { on: true } });
        assert.equal(same_data([row(), row()], [row(), row()]), true);
        for (const other of [{ ...row(), name: 'b' }, { ...row(), tags: ['y', 'x'] }, { ...row(), tags: ['x'] }, { ...row(), at: 0 },
            { ...row(), deep: { on: false } }, { ...row(), more: 1 }, null, [], 'a']) {
            assert.equal(same_data(row(), other), false, JSON.stringify(other));
            assert.equal(same_data(other, row()), false, JSON.stringify(other));
        }
    });

    test('an absent key is not one that holds undefined, and an array is not an object', () => {
        assert.equal(same_data({ a: undefined }, { b: undefined }), false);
        assert.equal(same_data({ a: undefined }, {}), false);
        assert.equal(same_data([], {}), false);
        assert.equal(same_data({ a: NaN }, { a: NaN }), true);
    });

    test('what is no plain data is the same only as itself', () => {
        const held = new Map([['a', 1]]);
        assert.equal(same_data({ held }, { held }), true);
        assert.equal(same_data({ held }, { held: new Map([['a', 2]]) }), false);
        assert.equal(same_data(new Date(1), new Date(2)), false);
    });
});
