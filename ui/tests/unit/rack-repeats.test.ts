/**
 * Which snapshots the transport the page really runs (`rack-http-transport.ts`) hands on, against a fake bridge on a fake
 * clock: one that repeats the last payload is left out for a poll interval, and nothing else ever is.
 */
import { afterEach, beforeEach, describe, mock, test } from 'node:test';
import assert from 'node:assert/strict';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';
import { same_data } from '../../src/agent-rack/same-data.ts';
import { TERMINAL_STATUS_FLAGS } from '../../src/config/terminal-status-flags.ts';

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
let page: EventTarget & { hidden: boolean };
let transport: ReturnType<typeof create_http_transport>;
let seen: RackPayload[];

const snapshot = () => ({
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

test('a quiet rack is still handed on within two polls, so ages and the office window stay awake', async () => {
    let last = Date.now();
    let widest = 0;
    let count = 0;
    transport.subscribe(() => {
        widest = Math.max(widest, Date.now() - last);
        last = Date.now();
        count += 1;
    });
    for (let elapsed = 0; elapsed < 10 * POLL_MS; elapsed += 500) {
        mock.timers.tick(500);
        push();
        await flush();
    }
    assert.ok(count >= 5, `${count} in ten polls`);
    assert.ok(count <= 12, `${count} in ten polls`);
    assert.ok(widest <= 2 * POLL_MS, `${widest} ms without one`);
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
