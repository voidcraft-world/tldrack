/**
 * Every route that an open rack page reads by itself stands in `schemas/tests/fixtures/rack-polled-routes.json`, and every
 * open page repeats the cost of each. The transport is the one the page runs, on a bridge that has every part.
 *
 * - `counts`: a status or a number. It is counted from the stored rows and never builds the list that it counts. Its bridge
 *   tests weigh each one: `bridge/tests/test_polled_routes.py`, and `plugins/laya/tests/test_vote_count.py` for Laya's.
 * - `lists`: the answer is what the rack draws, in the words beside it. A status is no list.
 */
import { readFileSync } from 'node:fs';
import { mock, test } from 'node:test';
import assert from 'node:assert/strict';

// The transport loads it on its own, off the first paint: here first, so its import settles within a test's turns.
import '../../src/agent-rack/rack-section-clients.ts';
import { write_devices_open } from '../../src/agent-rack/devices-client.ts';
import { REST_MS } from '../../src/agent-rack/plugin-poller.ts';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import { SECTION_SWITCHES } from '../../src/findings-page/page-tabs.ts';
import { settle } from '../section-rack.ts';

const read_json = (name: string) => JSON.parse(readFileSync(new URL(`../../../schemas/tests/fixtures/${name}`, import.meta.url), 'utf8'));
const POLLED: { counts: string[]; lists: Record<string, string> } = read_json('rack-polled-routes.json');

const NOW_MS = 1_797_000_000_000;
const PLUGINS = ['agent-canvas', 'dev-services', 'devices', 'laya', 'worktree'];
const ANSWERS: Record<string, unknown> = {
    '/snapshot': {
        // The readout of a service is polled only while one has a row, and a request only while one is open.
        sessions: [{ session: 'svc-web', state: 'idle' }],
        settings_requests: [{ id: 'request-1', session: 'dev-a', lines: 1, created_at: NOW_MS / 1000 }],
        plugins: Object.fromEntries(PLUGINS.map((name) => [name, { routes: [`/plugin/${name}/state`] }])),
    },
    '/features': { features: SECTION_SWITCHES.map(({ key }) => ({ key, on: true })), error: null },
    '/reviews/capability': read_json('reviews.json').capability[0].reply,
    '/plugin/laya/votes': read_json('votes.json').status_replies[0],
};

/** What a rack asks in two rests of its slowest timer, with its DEVICES section open or closed. */
async function asked_by_a_rack(devices_open: boolean, asked: Set<string>): Promise<void> {
    const globals = ['document', 'window', 'fetch', 'localStorage'] as const;
    const saved = globals.map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)] as const);
    const target = { addEventListener: () => {}, removeEventListener: () => {} };
    const held = new Map<string, string>();
    const page: Record<(typeof globals)[number], unknown> = {
        document: { ...target, hidden: false, visibilityState: 'visible' },
        window: target,
        localStorage: { getItem: (key: string) => held.get(key) ?? null, setItem: (key: string, value: string) => held.set(key, value) },
        fetch: async (input: RequestInfo | URL, init?: RequestInit) => {
            const { pathname } = new URL(String(input));
            if ((init?.method ?? 'GET') === 'GET') asked.add(pathname);
            return Response.json(ANSWERS[pathname] ?? {});
        },
    };
    for (const name of globals) Object.defineProperty(globalThis, name, { configurable: true, writable: true, value: page[name] });
    write_devices_open(devices_open);
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: NOW_MS });
    const transport = create_http_transport({ ttyd_origin: 'http://polled.test:7681', bridge_origin: 'http://polled.test:7682' });
    try {
        for (let elapsed = 0; elapsed <= 2 * REST_MS; elapsed += 1000) {
            await settle();
            mock.timers.tick(1000);
        }
        await settle();
    } finally {
        transport.dispose();
        mock.timers.reset();
        for (const [name, was] of saved) {
            if (was) Object.defineProperty(globalThis, name, was);
            else Reflect.deleteProperty(globalThis, name);
        }
    }
}

test('a route that every open rack reads is listed, as a count that is weighed or as the list that it draws', async () => {
    const asked = new Set<string>();
    await asked_by_a_rack(true, asked);
    await asked_by_a_rack(false, asked);
    const listed = [...POLLED.counts, ...Object.keys(POLLED.lists)];
    assert.equal(new Set(listed).size, listed.length, 'a route is a count or a list');
    assert.deepEqual(
        { not_listed: [...asked].filter((route) => !listed.includes(route)), no_longer_asked: listed.filter((route) => !asked.has(route)) },
        { not_listed: [], no_longer_asked: [] },
        'schemas/tests/fixtures/rack-polled-routes.json: a status or a number belongs in `counts`'
    );
    const weighed = (route: string): boolean => !route.startsWith('/plugin/') || route.startsWith('/plugin/laya/');
    assert.deepEqual(POLLED.counts.filter((route) => !weighed(route)), [], 'no test weighs the counts of this plugin yet: give it one');
});
