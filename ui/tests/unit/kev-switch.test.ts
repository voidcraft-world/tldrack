/**
 * Kev's switch on the rack: when the bridge is asked (`kev-client.ts`), what the button says of each state (`kev-view.ts`),
 * and that nothing is drawn where Kev cannot run. The drawn button is `tests/components/kev.spec.ts`.
 */
import { readFileSync } from 'node:fs';
import { afterEach, beforeEach, describe, mock, test } from 'node:test';
import assert from 'node:assert/strict';

import { KEV_LIVE_STATES, type KevLiveState, type KevLiveStatus } from '@tldrack/schemas/laya-review.ts';

import {
    KEV_POLL_MS,
    KEV_ROUTE,
    KEV_STARTING_MS,
    KEV_STARTING_READS,
    create_kev_owner,
    type KevOwner,
} from '../../src/agent-rack/kev-client.ts';
import { kev_button } from '../../src/agent-rack/kev-view.ts';
// The transport loads it on its own, off the first paint: here first, so its import settles within a test's turns.
import '../../src/agent-rack/rack-section-clients.ts';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';
import { settle } from '../section-rack.ts';

const FIXTURE = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/kev-votes.json', import.meta.url), 'utf8'));
const status = (state: KevLiveState, more: Partial<KevLiveStatus> = {}): KevLiveStatus => ({ state, why: null, memory_bytes: null, ...more });
const said = (state: KevLiveState, ungraded: number | null = 0) => ({ v: 1, ok: true, message: 'ok', status: status(state), ungraded });

// ── what it says ─────────────────────────────────────────────────────────────

describe('the button', () => {
    const drawn = (state: KevLiveState, more: Partial<KevLiveStatus> = {}, ungraded: number | null = 0) =>
        kev_button({ status: status(state, more), ungraded, pressing: null });

    test('there is none where Kev cannot run, and one word for every other state', () => {
        assert.equal(drawn('unavailable', { why: 'The lab is not installed here' }), null);
        const words = KEV_LIVE_STATES.filter((state) => state !== 'unavailable').map((state) => [state, drawn(state)?.on, drawn(state)?.word, drawn(state)?.tone]);
        assert.deepEqual(words, [
            ['off', false, 'off', 'off'],
            ['starting', true, 'starting', 'moving'],
            ['on', true, 'on', 'on'],
            ['asleep', true, 'asleep', 'on'],
            ['paused', true, 'paused', 'held'],
            ['short_of_memory', true, 'paused', 'held'],
            ['failed', true, 'failed', 'bad'],
        ]);
    });

    test('the tooltip says what it does, why it waits, the memory it holds and what a press does', () => {
        const paused = drawn('paused', { why: 'A sweep has the GPU' })?.title ?? '';
        assert.match(paused, /silently votes beside Laya/);
        assert.match(paused, /paused while a lab job has the GPU\. A sweep has the GPU\. Press to turn it off/);
        assert.match(drawn('short_of_memory')?.title ?? '', /too little free memory/);
        assert.match(drawn('on', { memory_bytes: 2_147_483_648 })?.title ?? '', /It holds 2\.0 GB of memory\. Press to turn it off and free its memory\./);
        assert.doesNotMatch(drawn('on')?.title ?? '', /It holds/, 'an unknown size is not named');
        assert.match(drawn('off')?.title ?? '', /Press to turn it on\.$/);
    });

    test('a press on its way is starting or stopping, whatever the last state was', () => {
        const pressed = (pressing: boolean) => kev_button({ status: status(pressing ? 'off' : 'on'), ungraded: 2, pressing });
        assert.deepEqual([pressed(true)?.word, pressed(true)?.on], ['starting', true]);
        assert.deepEqual([pressed(false)?.word, pressed(false)?.on], ['stopping', false]);
        assert.equal(pressed(false)?.count?.text, '2');
    });

    test('the count is there only when a turn waits', () => {
        assert.equal(drawn('on', {}, 0)?.count, null);
        assert.equal(drawn('on', {}, null)?.count, null);
        assert.match(drawn('off', {}, 1)?.count?.title ?? '', /^1 turn where Kev and Laya differ waits/);
        assert.equal(drawn('on', {}, 240)?.count?.text, '99+');
        assert.match(drawn('on', {}, 240)?.count?.title ?? '', /^240 turns/);
    });
});

// ── when it asks ─────────────────────────────────────────────────────────────

interface Asked {
    method: string;
    body: unknown;
    answer: (body: unknown, code?: number) => Promise<void>;
    drop: () => Promise<void>;
}

const saved = { document: globalThis.document, window: globalThis.window };
let owner: KevOwner | null = null;
beforeEach(() => mock.timers.enable({ apis: ['setTimeout'] }));
afterEach(() => {
    owner?.dispose();
    owner = null;
    mock.timers.reset();
    Object.assign(globalThis, saved);
});

function rack() {
    let come_back = (): void => {};
    const page = { hidden: false, addEventListener: (_: string, fn: () => void) => (come_back = fn), removeEventListener: () => {} };
    Object.assign(globalThis, { document: page, window: { addEventListener: () => {}, removeEventListener: () => {} } });
    const asked: Asked[] = [];
    const failures: string[] = [];
    let changes = 0;
    owner = create_kev_owner({
        base_url: (path) => `http://kev-rack.test:7682${path}`,
        on_change: () => (changes += 1),
        on_failure: (message) => failures.push(message),
        fetch_impl: (input, init) =>
            new Promise((resolve, reject) => {
                assert.equal(new URL(String(input)).pathname, KEV_ROUTE);
                asked.push({
                    method: init?.method ?? 'GET',
                    body: init?.body ? JSON.parse(String(init.body)) : null,
                    answer: async (body, code = 200) => {
                        resolve(Response.json(body, { status: code }));
                        await settle();
                    },
                    drop: async () => {
                        reject(new Error('gone'));
                        await settle();
                    },
                });
            }),
    });
    return { owner, page, asked, failures, changes: () => changes, come_back: () => come_back() };
}

describe('when the bridge is asked', () => {
    test('once at the start, then once a minute, and only a change is drawn', async () => {
        const r = rack();
        assert.equal(r.owner.view(), undefined, 'nothing before the first answer');
        await r.asked[0]!.answer(said('on', 3));
        assert.deepEqual(r.owner.view(), { status: status('on'), ungraded: 3, pressing: null });
        mock.timers.tick(KEV_POLL_MS - 1);
        assert.equal(r.asked.length, 1);
        mock.timers.tick(1);
        assert.equal(r.asked.length, 2);
        await r.asked[1]!.answer(said('on', 3));
        assert.equal(r.changes(), 1);
        assert.ok(KEV_POLL_MS >= 60_000, 'no fast poll');
    });

    test('where Kev cannot run there is no view and no timer', async () => {
        for (const [body, code] of [[said('unavailable'), 200], [{ error: 'unknown route' }, 404]] as const) {
            const r = rack();
            await r.asked[0]!.answer(body, code);
            mock.timers.tick(KEV_POLL_MS * 5);
            assert.equal(r.owner.view(), undefined);
            assert.equal(r.asked.length, 1);
            r.owner.act('on');
            assert.equal(r.asked.length, 1, 'and no press');
            r.owner.refresh();
            await r.asked[1]!.answer(said('off'));
            assert.equal(r.owner.view()?.status.state, 'off', 'a lab installed since is found when the page is come back to');
            r.owner.dispose();
        }
    });

    test('a load is followed closely, and not for ever', async () => {
        const r = rack();
        await r.asked[0]!.answer(said('starting'));
        for (let read = 1; read < KEV_STARTING_READS; read++) {
            mock.timers.tick(KEV_STARTING_MS);
            assert.equal(r.asked.length, read + 1);
            await r.asked[read]!.answer(said('starting'));
        }
        mock.timers.tick(KEV_STARTING_MS);
        assert.equal(r.asked.length, KEV_STARTING_READS);
        mock.timers.tick(KEV_POLL_MS);
        assert.equal(r.asked.length, KEV_STARTING_READS + 1);
    });

    test('a hidden page rests, and coming back reads at once', async () => {
        const r = rack();
        await r.asked[0]!.answer(said('on'));
        r.page.hidden = true;
        mock.timers.tick(KEV_POLL_MS * 3);
        assert.equal(r.asked.length, 1);
        r.page.hidden = false;
        r.come_back();
        assert.equal(r.asked.length, 2);
    });

    test('a failed read keeps the state and drops the number', async () => {
        const r = rack();
        await r.asked[0]!.answer(said('on', 3));
        mock.timers.tick(KEV_POLL_MS);
        await r.asked[1]!.answer({ status: 'nonsense' });
        assert.deepEqual(r.owner.view(), { status: status('on'), ungraded: null, pressing: null });
        assert.deepEqual(r.failures, [], 'a read nobody pressed for says nothing');
        mock.timers.tick(KEV_POLL_MS);
        assert.equal(r.asked.length, 3, 'and it is tried again');
    });
});

describe('a press', () => {
    test('is drawn at once, sent once as the state asked for, and settled by its answer', async () => {
        const r = rack();
        await r.asked[0]!.answer(said('on', 3));
        r.owner.act('toggle');
        assert.equal(r.asked.length, 1);
        r.owner.act('off');
        r.owner.act('on');
        assert.equal(r.owner.view()?.pressing, false);
        assert.deepEqual(r.asked.slice(1).map(({ method, body }) => [method, body]), [['POST', { on: false }]]);
        mock.timers.tick(KEV_POLL_MS);
        r.owner.refresh();
        assert.equal(r.asked.length, 2, 'no read while it is out');
        await r.asked[1]!.answer(said('off', 3));
        assert.deepEqual(r.owner.view(), { status: status('off'), ungraded: 3, pressing: null });
    });

    test('a read that left before it is dropped', async () => {
        const r = rack();
        await r.asked[0]!.answer(said('off'));
        r.owner.refresh();
        r.owner.act('on');
        await r.asked[1]!.answer(said('off'));
        assert.equal(r.owner.view()?.pressing, true);
        await r.asked[2]!.answer(said('starting'));
        assert.equal(r.owner.view()?.status.state, 'starting');
    });

    test('refused or not answered, it is said and the bridge is asked what is so', async () => {
        const r = rack();
        await r.asked[0]!.answer(said('off'));
        r.owner.act('on');
        const refusal = { v: 1, ok: false, message: 'lab-settings.json does not read', code: 'settings_unreadable', status: null, ungraded: null };
        await r.asked[1]!.answer(refusal, 409);
        assert.deepEqual(r.failures, ['Kev: lab-settings.json does not read']);
        assert.equal(r.owner.view()?.pressing, null);
        await r.asked[2]!.answer(said('off'));
        r.owner.act('on');
        await r.asked[3]!.drop();
        assert.match(r.failures[1] ?? '', /may not have landed/);
        await r.asked[4]!.answer(said('starting'));
        assert.equal(r.owner.view()?.status.state, 'starting');
    });
});

test('every reply the contract holds is read', async () => {
    for (const reply of FIXTURE.status_replies) {
        const r = rack();
        await r.asked[0]!.answer(reply);
        const state = reply.status?.state;
        assert.equal(r.owner.view()?.status.state, state && state !== 'unavailable' ? state : undefined);
        r.owner.dispose();
    }
});

test('the rack carries it on its payload, posts the press, and never asks a bridge that mounts no Laya', async () => {
    const page = { hidden: false, visibilityState: 'visible', addEventListener: () => {}, removeEventListener: () => {} };
    const kept = { ...saved, fetch: globalThis.fetch };
    for (const plugins of [['laya'], []]) {
        Object.assign(globalThis, { document: page, window: { addEventListener: () => {}, removeEventListener: () => {} } });
        const kev: string[] = [];
        globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
            const { pathname } = new URL(String(input));
            if (pathname === '/snapshot') return Response.json({ sessions: [], plugins: Object.fromEntries(plugins.map((name) => [name, {}])) });
            if (pathname !== KEV_ROUTE) return Response.json({}, { status: 404 });
            kev.push(`${init?.method ?? 'GET'} ${init?.body ?? ''}`.trim());
            return Response.json(said(init?.body ? 'off' : 'on', 2));
        }) as typeof fetch;
        const transport = create_http_transport({ ttyd_origin: 'http://kev-page.test:7681', bridge_origin: 'http://kev-page.test:7682' });
        let last: RackPayload | null = null;
        transport.subscribe((payload) => (last = payload));
        try {
            for (let turn = 0; turn < 40; turn++) await settle();
            const now = () => (last as RackPayload | null)?.kev;
            assert.equal(now()?.status.state, plugins.length ? 'on' : undefined);
            transport.send('kev', undefined, 'off');
            await settle();
            assert.equal(now()?.status.state, plugins.length ? 'off' : undefined);
            assert.deepEqual([...new Set(kev)], plugins.length ? ['GET', 'POST {"on":false}'] : []);
        } finally {
            transport.dispose();
            Object.assign(globalThis, kept);
        }
    }
});
