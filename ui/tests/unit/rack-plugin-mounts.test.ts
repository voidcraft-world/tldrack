/**
 * The page asks a plugin only while `/snapshot`'s `plugins` lists it (`plugin-poller.ts`
 * `mounted_plugin_fetch`), held at the gate itself and at the transport the page really runs
 * (`rack-http-transport.ts`): every poller it starts runs on a fake clock against a fake bridge
 * whose snapshot lists exactly the plugins a test names, and the bridge answers 404 to any other
 * plugin route, as the real one does.
 */
import { describe, mock, test } from 'node:test';
import assert from 'node:assert/strict';
import { mounted_plugin_fetch, plugin_of_url } from '../../src/agent-rack/plugin-poller.ts';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import { CLOUD_REFUSAL_MS, DEVICES_HISTORY_POLL_MS, DEVICES_VITALS_POLL_MS, DEVICES_POLL_MS } from '../../src/agent-rack/devices-client.ts';
import type { RackTransport } from '../../src/agent-rack/rack-transport.ts';

const NOW_MS = 1_788_700_000_000;
/** Not loopback, so `local_fetch` hands every request straight to `fetch` with no access gate. */
const BRIDGE = 'http://rack.test:7682';
const DEVICES = '/plugin/devices/state';
const VITALS = '/plugin/devices/vitals';
const HISTORY = '/plugin/devices/history';

describe('plugin_of_url', () => {
    test('names the plugin a route belongs to, and none for a bridge route', () => {
        assert.equal(plugin_of_url(`${BRIDGE}/plugin/devices/state`), 'devices');
        assert.equal(plugin_of_url(`${BRIDGE}/plugin/worktree/state?repo=notes-5e6f`), 'worktree');
        assert.equal(plugin_of_url(`${BRIDGE}/plugin/agent-canvas`), 'agent-canvas');
        assert.equal(plugin_of_url(new URL('/plugin/coordinator/live', BRIDGE)), 'coordinator');
        assert.equal(plugin_of_url(new Request(`${BRIDGE}/plugin/laya/review/next`)), 'laya');
        assert.equal(plugin_of_url(`${BRIDGE}/snapshot`), null);
        assert.equal(plugin_of_url(`${BRIDGE}/plugins`), null, 'a bridge route that only starts with the word');
        assert.equal(plugin_of_url(`${BRIDGE}/lead/state`), null);
    });
});

describe('mounted_plugin_fetch', () => {
    function gate(mounted: readonly string[] | undefined) {
        const sent: string[] = [];
        const fetch_impl = mounted_plugin_fetch(async (input) => {
            sent.push(String(input));
            return new Response('{}', { status: 200 });
        }, () => mounted);
        return { sent, fetch_impl };
    }

    test('a plugin the snapshot does not list is never sent, and answers the 404 the bridge would', async () => {
        const { sent, fetch_impl } = gate(['worktree']);
        const response = await fetch_impl(`${BRIDGE}${DEVICES}`);
        assert.equal(response.status, 404);
        assert.equal(response.ok, false);
        assert.deepEqual(sent, []);
    });

    test('a listed plugin and every bridge route pass straight through', async () => {
        const { sent, fetch_impl } = gate(['devices']);
        assert.equal((await fetch_impl(`${BRIDGE}${DEVICES}`)).status, 200);
        assert.equal((await fetch_impl(`${BRIDGE}/snapshot`)).status, 200);
        assert.deepEqual(sent, [`${BRIDGE}${DEVICES}`, `${BRIDGE}/snapshot`]);
    });

    test('unknown is not listed: no snapshot yet, or a bridge that sent no `plugins` key', async () => {
        const { sent, fetch_impl } = gate(undefined);
        assert.equal((await fetch_impl(`${BRIDGE}/plugin/worktree/state`)).status, 404);
        assert.equal((await fetch_impl(`${BRIDGE}/snapshot`)).status, 200);
        assert.deepEqual(sent, [`${BRIDGE}/snapshot`]);
    });

    test('the name matches whole: `devices` does not admit `devices-extra`', async () => {
        const { sent, fetch_impl } = gate(['devices']);
        assert.equal((await fetch_impl(`${BRIDGE}/plugin/devices-extra/state`)).status, 404);
        assert.deepEqual(sent, []);
    });

    test('the list is read on every request, so a plugin mounted later is asked', async () => {
        let mounted: string[] = [];
        const sent: string[] = [];
        const fetch_impl = mounted_plugin_fetch(async (input) => {
            sent.push(String(input));
            return new Response('{}');
        }, () => mounted);
        await fetch_impl(`${BRIDGE}${DEVICES}`);
        mounted = ['devices'];
        await fetch_impl(`${BRIDGE}${DEVICES}`);
        assert.deepEqual(sent, [`${BRIDGE}${DEVICES}`]);
    });
});

// ── the transport the page runs ───────────────────────────────────────────────

/** The page around the transport: a document that is shown, no storage (DEVICES open, its default), no EventSource. */
function install_page(): () => void {
    const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch };
    const target = { addEventListener: () => {}, removeEventListener: () => {} };
    Object.assign(globalThis, {
        document: { ...target, hidden: false, visibilityState: 'visible' },
        window: { ...target },
    });
    return () => Object.assign(globalThis, saved);
}

/** A bridge mounting `mounted`: `/snapshot` lists them (the key omitted when none, as the bridge
 *  does), a mounted plugin's `/state` answers, and everything else is a 404. */
function install_bridge(mounted: string[]): { at: number; path: string }[] {
    const log: { at: number; path: string }[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL) => {
        const url = new URL(String(input));
        log.push({ at: Date.now(), path: url.pathname });
        const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
        if (url.pathname === '/snapshot') {
            const plugins = Object.fromEntries(mounted.map((name) => [name, { routes: [`/plugin/${name}/state`] }]));
            return json({ sessions: [], ...(mounted.length ? { plugins } : {}) });
        }
        if ((url.pathname === DEVICES || url.pathname === VITALS) && mounted.includes('devices')) return json({ devices: [] });
        if (url.pathname === HISTORY && mounted.includes('devices')) return json({ span_s: 86400, step_s: 600, devices: [] });
        if (url.pathname === '/plugin/worktree/state' && mounted.includes('worktree')) return json({ worktrees: [] });
        return new Response('{}', { status: 404 });
    }) as typeof fetch;
    return log;
}

/** Let every request in flight answer: `setImmediate` is not mocked. */
async function flush(): Promise<void> {
    for (let i = 0; i < 8; i++) await new Promise((resolve) => setImmediate(resolve));
}

async function run_for(ms: number): Promise<void> {
    for (let elapsed = 0; elapsed < ms; elapsed += 1000) {
        mock.timers.tick(1000);
        await flush();
    }
}

async function with_rack(
    mounted: string[],
    body: (log: { at: number; path: string }[], transport: RackTransport) => Promise<void>,
): Promise<void> {
    const restore_page = install_page();
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: NOW_MS });
    const log = install_bridge(mounted);
    const transport = create_http_transport({ ttyd_origin: 'http://rack.test:7681', bridge_origin: BRIDGE });
    try {
        await flush();
        await body(log, transport);
    } finally {
        transport.dispose();
        mock.timers.reset();
        restore_page();
    }
}

describe('the rack transport asks only a plugin the bridge mounts', () => {
    test('a snapshot whose `plugins` lacks devices: not one devices request with DEVICES open', async () => {
        await with_rack(['worktree'], async (log) => {
            await run_for(30_000);
            assert.ok(log.filter((sent) => sent.path === '/snapshot').length > 1, 'the rack kept polling: the clock ran');
            assert.deepEqual(log.filter((sent) => sent.path === DEVICES), []);
            const plugins = new Set(log.filter((sent) => sent.path.startsWith('/plugin/')).map((sent) => sent.path.split('/')[2]));
            assert.deepEqual([...plugins], ['worktree'], 'no unlisted plugin was asked anything');
        });
    });

    test('a bridge that mounts no plugin omits the key: no plugin request at all', async () => {
        await with_rack([], async (log) => {
            await run_for(30_000);
            assert.deepEqual(log.filter((sent) => sent.path.startsWith('/plugin/')), []);
        });
    });

    test('with devices listed, the poll runs as before: every 3 s while DEVICES is open', async () => {
        await with_rack(['devices', 'worktree'], async (log) => {
            const start = Date.now();
            await run_for(30_000);
            const polls = log.filter((sent) => sent.path === DEVICES);
            assert.ok(polls.length >= 30_000 / DEVICES_POLL_MS, `${polls.length} devices polls in 30 s`);
            assert.ok(polls[0].at - start < DEVICES_POLL_MS, 'the first poll does not wait an interval for the snapshot');
            assert.deepEqual(log.filter((sent) => sent.path === VITALS), [], 'open, the rows carry each disk: the disks route is not read');
        });
    });

    test('a CLOSED section reads the disks alone, once a minute, and opening it swaps the two reads back', async () => {
        await with_rack(['devices'], async (log, transport) => {
            await run_for(5000);
            transport.send('devices');
            await flush();
            const closed_at = log.length;
            const closed_time = Date.now();
            await run_for(180_000);
            const while_closed = log.slice(closed_at);
            assert.deepEqual(while_closed.filter((sent) => sent.path === DEVICES), [], 'closed starts no sampler');
            const disks = log.filter((sent) => sent.path === VITALS);
            assert.equal(disks[0].at, closed_time, 'the first read is at the close, not a minute later');
            assert.equal(disks.length, 1 + 180_000 / DEVICES_VITALS_POLL_MS);

            transport.send('devices');
            await flush();
            const opened_at = log.length;
            await run_for(120_000);
            const while_open = log.slice(opened_at);
            assert.ok(while_open.filter((sent) => sent.path === DEVICES).length >= 120_000 / DEVICES_POLL_MS);
            assert.deepEqual(while_open.filter((sent) => sent.path === VITALS), []);
        });
    });

    test('a START the bridge refuses says why on the machine\'s row, for two minutes', async () => {
        await with_rack(['devices'], async (_log, transport) => {
            const bridge = globalThis.fetch;
            const machine = { name: 'cloud-0', provider: null, state: 'off', type: null, region: null, ssh: null, started_at: null, ends_at: null, reclaim_at: null, usd_per_h: null, usd_spent: null };
            const cloud = { machines: [machine], usd_limit: 5, usd_total: 1, can_start: true, why_not: null, age_s: 1, error: null, action: null };
            let presses = 0;
            globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
                const { pathname } = new URL(String(input));
                if (pathname === DEVICES) return Response.json({ devices: [], cloud });
                if (pathname === '/decision-secret') return Response.json({ secret: 'a'.repeat(64) });
                if (pathname !== '/plugin/devices/cloud/start') return bridge(input, init);
                presses += 1;
                return Response.json({ ok: false, error: 'stop is still running' }, { status: 409 });
            }) as typeof fetch;
            let note: unknown;
            transport.subscribe((payload) => { note = payload.devices?.[0]?.cloud?.note; });
            await run_for(DEVICES_POLL_MS + 1000);
            assert.equal(note, null);
            transport.send('cloud', undefined, 'start');
            await flush();
            assert.deepEqual([presses, note], [1, { text: 'START refused: stop is still running', warn: true }]);
            await run_for(CLOUD_REFUSAL_MS + 1000);
            assert.deepEqual([presses, note], [1, null]);
        });
    });

    test('the day\'s graphs are read once a minute, open or closed, and never without the plugin', async () => {
        await with_rack(['devices'], async (log, transport) => {
            await run_for(120_000);
            transport.send('devices');
            await flush();
            await run_for(120_000);
            const reads = log.filter((sent) => sent.path === HISTORY);
            assert.ok(reads.length >= 240_000 / DEVICES_HISTORY_POLL_MS && reads.length <= 240_000 / DEVICES_HISTORY_POLL_MS + 2, `${reads.length} history reads in 4 min`);
        });
        await with_rack(['worktree'], async (log) => {
            await run_for(120_000);
            assert.deepEqual(log.filter((sent) => sent.path === HISTORY), []);
        });
    });

    test('with devices unlisted, a closed section asks for no disk either', async () => {
        await with_rack(['worktree'], async (log, transport) => {
            transport.send('devices');
            await run_for(120_000);
            assert.deepEqual(log.filter((sent) => sent.path === VITALS), []);
        });
    });

    test('the first snapshot reads a listed plugin at once, not a poll interval later', async () => {
        await with_rack(['worktree'], async (log) => {
            const snapshot = log.findIndex((sent) => sent.path === '/snapshot');
            const state = log.findIndex((sent) => sent.path === '/plugin/worktree/state');
            assert.ok(snapshot >= 0 && state > snapshot, 'the worktree state was read right after the first snapshot');
        });
    });
});
