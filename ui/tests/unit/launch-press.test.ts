/**
 * What the page sends between a press on `+ NEW` and the bridge's answer, at the transport it really runs
 * (`rack-http-transport.ts`), against a fake bridge. The order of a launch itself: owned by `spawn-client.ts`, see the note there.
 */
import { afterEach, beforeEach, mock, test } from 'node:test';
import assert from 'node:assert/strict';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';

/** Not loopback, so `local_fetch` hands every request straight to `fetch` with no access gate. */
const BRIDGE = 'http://rack.test:7682';
const PROFILES = [{ id: 'claude-a', label: 'A', kind: 'claude', default: true, cli_found: true }];

const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch };
const live = new Set<string>();
/** The requests that a launch can make, in order. */
let sent: string[] = [];
/** Answers the `/spawn` that waits. */
let answer: (status: number) => void;
let payload: RackPayload;
let transport: ReturnType<typeof create_http_transport>;

async function flush(): Promise<void> {
    for (let i = 0; i < 8; i++) await new Promise((resolve) => setImmediate(resolve));
}

const rows = (): string[] => payload.sessions.map((row) => row.session);

beforeEach(async () => {
    live.clear();
    live.add('vc-0');
    Object.assign(globalThis, {
        document: Object.assign(new EventTarget(), { hidden: false, visibilityState: 'visible' }),
        window: new EventTarget(),
        fetch: async (input: RequestInfo | URL, init?: RequestInit) => {
            const path = new URL(String(input)).pathname;
            if (path === '/snapshot') {
                sent.push(path);
                const sessions = [...live].map((session) => ({ session, state: 'free', live: true, attached: false, title: null }));
                return new Response(JSON.stringify({ sessions, profiles: PROFILES }), { status: 200 });
            }
            if (path === '/spawn') {
                const { name } = JSON.parse(String(init?.body)) as { name: string };
                sent.push(`${path} ${name}`);
                const status = await new Promise<number>((resolve) => (answer = resolve));
                if (status === 201) live.add(name);
                return new Response('{}', { status });
            }
            return new Response('{}', { status: 404 });
        },
    });
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: 1_788_700_000_000 });
    transport = create_http_transport({ ttyd_origin: 'http://rack.test:7681', bridge_origin: BRIDGE });
    transport.subscribe((next) => (payload = next));
    await flush();
    sent = [];
});

afterEach(() => {
    transport.dispose();
    mock.timers.reset();
    Object.assign(globalThis, saved);
});

test('a press shows its row at once and asks the bridge for nothing but the launch', async () => {
    transport.send('new', undefined, 'claude-a');
    assert.deepEqual(rows(), ['vc-0', 'vc-1'], 'the row is there before any answer');
    assert.equal(payload.focused, 'vc-0', 'the terminal stays where it is');
    await flush();
    assert.deepEqual(sent, ['/spawn vc-1']);

    answer(201);
    await flush();
    assert.equal(payload.focused, 'vc-1');
    assert.deepEqual(sent, ['/spawn vc-1', '/snapshot'], 'the bridge is asked once the session is there');
    assert.deepEqual(rows(), ['vc-0', 'vc-1']);
});

test('a taken name moves the row to the next one', async () => {
    transport.send('new', undefined, 'claude-a');
    await flush();
    answer(409);
    await flush();
    assert.deepEqual(rows(), ['vc-0', 'vc-2']);
    answer(201);
    await flush();
    assert.deepEqual(sent, ['/spawn vc-1', '/spawn vc-2', '/snapshot']);
    assert.equal(payload.focused, 'vc-2');
});

test('a launch that failed takes its row back, and the bridge is asked what is there', async () => {
    transport.send('new', undefined, 'claude-a');
    await flush();
    answer(500);
    await flush();
    assert.deepEqual(rows(), ['vc-0']);
    assert.equal(payload.focused, 'vc-0');
    assert.deepEqual(sent, ['/spawn vc-1', '/snapshot']);
});

test('the terminal moves to a session that is starting only once it is there, though no other is left', async () => {
    const tick = async () => {
        transport.refresh();
        await flush();
    };
    live.clear();
    await tick();
    assert.equal(payload.focused, null);
    // The second launch is given the name of the first, which ended: the page still remembers that name as its last one.
    for (const turn of ['first', 'second']) {
        transport.send('new', undefined, 'claude-a');
        await flush();
        await tick();
        assert.deepEqual([rows(), payload.focused], [['vc-1'], null], `${turn}: only this page's own row is there`);
        answer(201);
        await flush();
        assert.equal(payload.focused, 'vc-1');
        live.clear();
        await tick();
        assert.deepEqual([rows(), payload.focused], [[], null]);
    }
});
