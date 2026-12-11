/**
 * The rack's MEMORY section (`shared-memory-client.ts`): the switch that grows it, the reads an open section makes,
 * and the replies it must drop. The client runs against a scripted fetch whose answers a test releases one at a
 * time, so a reply can land after the section closed; the transport the page really runs is then driven on a fake
 * clock against a fake bridge, to count every `/memory` request it sends.
 *
 * Wire shapes come from the schemas' own two-agent exchange (`schemas/tests/fixtures/shared-memory-exchange.json`).
 */
import { describe, mock, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    MEMORY_BROWSER_MAX_RECORDS,
    MEMORY_BROWSER_POLL_MS,
    MEMORY_PAGE_SIZE,
    type MemoryListReply,
    type MemoryRecord,
    type MemoryValue,
} from '@tldrack/schemas/shared-memory.ts';

import {
    MEMORY_PREVIEW_CHARS,
    MEMORY_SWITCH_POLL_MS,
    create_memory_browser,
    create_memory_switch,
    memory_key_label,
    memory_row,
    memory_switch_on,
    parse_memory_action,
    type MemoryView,
} from '../../src/agent-rack/shared-memory-client.ts';
import { parse_features } from '../../src/settings/features-client.ts';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';
import type { FetchImpl } from '../../src/agent-rack/worktree-client.ts';
import { build_rack_payload } from '../../src/engine/terminal/rack-view.ts';

/** Not loopback, so `local_fetch` hands every request straight to `fetch` with no access gate. */
const BRIDGE = 'http://rack.test:7682';
const NOW_MS = 1_797_000_600_000;

// ── wire fixtures ───────────────────────────────────────────────────────────

interface ExchangeStep {
    get?: string;
    status: number;
    reply: unknown;
}
const exchange = JSON.parse(
    readFileSync(new URL('../../../schemas/tests/fixtures/shared-memory-exchange.json', import.meta.url), 'utf8'),
) as { steps: ExchangeStep[] };

/** The exchange's list reply for `query`, exactly as the bridge sends it. */
function listed(query: string): MemoryListReply {
    const step = exchange.steps.find((candidate) => candidate.get === query);
    assert.ok(step, `the exchange lists ${query}`);
    return step.reply as MemoryListReply;
}
const FIRST_PAGE = listed('scope=rack&limit=1');
const SECOND_PAGE = listed('scope=rack&limit=1&before=4');
const OBSERVATIONS = listed('scope=rack&prefix=observations%2F');
const EMPTY: MemoryListReply = { records: [], next_before: null };

function record(key: string, rev: number, value: MemoryValue, name = 'rs-dev-a', updated_at = 1_797_000_000): MemoryRecord {
    return {
        scope: 'rack',
        key,
        value,
        rev,
        author: { lineage: name === 'rs-dev-a' ? 'a0a0a0a0-0000-4000-8000-00000000000a' : 'b0b0b0b0-0000-4000-8000-00000000000b', name },
        updated_at,
    };
}

/** A `/features` row in the bridge's words. */
function feature(key: string, on: boolean): Record<string, unknown> {
    return {
        key,
        group: 'bridge',
        title: key,
        does: 'does a thing',
        cost: 'costs little',
        without: 'goes without',
        on,
        applies: 'now',
        pending: false,
        lite: false,
        default: false,
    };
}
const FEATURES_ON = { features: [feature('update_check', false), feature('shared_memory', true)], error: null };
const FEATURES_OFF = { features: [feature('update_check', false), feature('shared_memory', false)], error: null };
/** A bridge from before the switch: it lists others, never `shared_memory`. */
const FEATURES_UNKNOWN = { features: [feature('update_check', true)], error: null };

// ── a scripted bridge ───────────────────────────────────────────────────────

/** A fetch that holds every request until the test answers it, oldest first. */
function scripted() {
    const sent: URL[] = [];
    const waiting: Array<(response: Response) => void> = [];
    const fetch_impl: FetchImpl = (input) => {
        sent.push(new URL(String(input)));
        return new Promise((resolve) => waiting.push(resolve));
    };
    async function answer(body: unknown, status = 200): Promise<void> {
        const release = waiting.shift();
        assert.ok(release, 'a request is waiting');
        release(new Response(JSON.stringify(body), { status }));
        await settle();
    }
    async function fail(): Promise<void> {
        const release = waiting.shift();
        assert.ok(release, 'a request is waiting');
        release(Promise.reject(new TypeError('Failed to fetch')) as unknown as Response);
        await settle();
    }
    return { sent, fetch_impl, answer, fail, waiting };
}

async function settle(): Promise<void> {
    for (let i = 0; i < 6; i++) await new Promise((resolve) => setImmediate(resolve));
}

function browser() {
    const io = scripted();
    const state = { enabled: true, visible: true, changes: 0, failures: 0, interval: null as (() => void) | null };
    const memory = create_memory_browser({
        base_url: (path) => `${BRIDGE}${path}`,
        fetch_impl: io.fetch_impl,
        set_interval: (fn) => {
            state.interval = fn;
            return 1 as unknown as ReturnType<typeof setInterval>;
        },
        clear_interval: () => {
            state.interval = null;
        },
        on_change: () => {
            state.changes += 1;
        },
        enabled: () => state.enabled,
        visible: () => state.visible,
        on_failure: () => {
            state.failures += 1;
        },
    });
    /** One timer tick, as the interval would fire it. */
    async function poll(): Promise<void> {
        state.interval?.();
        await settle();
    }
    return { memory, io, state, poll };
}

function query_of(url: URL): Record<string, string> {
    return Object.fromEntries(url.searchParams);
}

// ── the switch ──────────────────────────────────────────────────────────────

describe('the shared_memory switch', () => {
    test('only a row that says on grows the section: off, an unknown key and no list do not', () => {
        assert.equal(memory_switch_on(FEATURES_ON), true);
        assert.equal(memory_switch_on(FEATURES_OFF), false);
        assert.equal(memory_switch_on(FEATURES_UNKNOWN), false);
        for (const body of [null, {}, { features: 'nope' }, 'on', { features: [null, 3, { key: 'shared_memory' }] }]) {
            assert.equal(memory_switch_on(body), false, JSON.stringify(body));
        }
        assert.equal(memory_switch_on({ features: [{ ...feature('shared_memory', true), on: 'yes' }] }), false, 'on is a boolean or nothing');
    });

    test('the rack reads the switch exactly as the Settings page draws it', () => {
        const settings_reads = (body: unknown): boolean =>
            parse_features(body)?.features.find((row) => row.key === 'shared_memory')?.on === true;
        const bodies = [
            FEATURES_ON,
            FEATURES_OFF,
            FEATURES_UNKNOWN,
            { features: [], error: null },
            { features: [feature('shared_memory', false), feature('shared_memory', true)], error: null },
            { features: [{ ...feature('shared_memory', true), on: 'yes' }], error: null },
        ];
        for (const body of bodies) assert.equal(memory_switch_on(body), settings_reads(body), JSON.stringify(body));
    });

    test('the switch is read from /features; a failed read keeps the last answer, a new answer moves it', async () => {
        const io = scripted();
        let changes = 0;
        const sw = create_memory_switch({
            base_url: (path) => `${BRIDGE}${path}`,
            fetch_impl: io.fetch_impl,
            on_change: () => {
                changes += 1;
            },
            wanted: () => true,
            set_interval: () => 1 as unknown as ReturnType<typeof setInterval>,
            clear_interval: () => {},
        });
        assert.equal(sw.state(), null, 'unknown before the first read');
        void sw.tick();
        assert.equal(io.sent[0]!.pathname, '/features');
        await io.answer(FEATURES_ON);
        assert.equal(sw.state(), true);
        assert.equal(changes, 1);

        void sw.tick();
        await io.fail();
        assert.equal(sw.state(), true, 'a bridge that did not answer does not fold the section');
        assert.equal(changes, 1);

        void sw.tick();
        await io.answer(FEATURES_OFF);
        assert.equal(sw.state(), false);
        assert.equal(changes, 2);
    });
});

// ── the section ─────────────────────────────────────────────────────────────

describe('the MEMORY section', () => {
    test('collapsed, it asks nothing and holds nothing', async () => {
        const { memory, io, state, poll } = browser();
        await poll();
        await memory.tick();
        assert.deepEqual(io.sent, []);
        assert.equal(state.interval, null, 'no timer runs while folded');
        assert.deepEqual(memory.view(), { open: false, listing: 'observations', status: 'idle', rows: [], more: false, more_loading: false });
    });

    test('opening reads the observations at once, newest first, with author, age and revision', async () => {
        const { memory, io, state } = browser();
        memory.act('open');
        assert.equal(memory.view().status, 'loading');
        assert.equal(io.sent.length, 1);
        assert.equal(io.sent[0]!.pathname, '/memory');
        assert.deepEqual(query_of(io.sent[0]!), { scope: 'rack', prefix: 'observations/', limit: String(MEMORY_PAGE_SIZE) });
        await io.answer(OBSERVATIONS);
        const view = memory.view();
        assert.equal(view.status, 'ready');
        assert.equal(view.rows.length, 1);
        const [row] = view.rows;
        assert.equal(row!.key, 'observations/k3f9q2');
        assert.equal(row!.author, 'rs-dev-b');
        assert.equal(row!.rev, 2);
        assert.equal(row!.preview, 'the e2e harness needs xvfb on Linux');
        assert.equal(row!.label, 'k3f9q2', 'OBSERVATIONS lists keys without their shared prefix');
        assert.equal(row!.updated_at, 1_797_000_005);
        assert.ok(state.changes >= 2, 'the open and the answer each repaint');
    });

    test('an open section rereads its first page every poll, only while visible and switched on', async () => {
        const { memory, io, state, poll } = browser();
        memory.act('open');
        await io.answer(OBSERVATIONS);
        await poll();
        assert.equal(io.sent.length, 2);
        await io.answer(OBSERVATIONS);

        state.visible = false;
        await poll();
        await poll();
        assert.equal(io.sent.length, 2, 'a hidden page asks nothing');

        state.visible = true;
        state.enabled = false;
        await poll();
        assert.equal(io.sent.length, 2, 'a switched-off bridge is asked nothing');

        state.enabled = true;
        await poll();
        assert.equal(io.sent.length, 3);
    });

    test('a poll that changes nothing does not repaint the rack', async () => {
        const { memory, io, state, poll } = browser();
        memory.act('open');
        await io.answer(OBSERVATIONS);
        const before = state.changes;
        await poll();
        await io.answer(OBSERVATIONS);
        assert.equal(state.changes, before);
    });

    test('a newer revision of a key replaces its row in place', async () => {
        const { memory, io, poll } = browser();
        memory.act('open');
        await io.answer({ records: [record('observations/cache', 3, 'first look')], next_before: null });
        await poll();
        await io.answer({
            records: [record('observations/cache', 7, { seen: 'again', count: 2 }, 'rs-dev-b')],
            next_before: null,
        });
        const { rows } = memory.view();
        assert.equal(rows.length, 1);
        assert.equal(rows[0]!.rev, 7);
        assert.equal(rows[0]!.author, 'rs-dev-b');
        assert.equal(rows[0]!.text, JSON.stringify({ seen: 'again', count: 2 }, null, 2));
    });

    test('collapsing drops the answer still out and stops asking; reopening starts clean', async () => {
        const { memory, io, state, poll } = browser();
        memory.act('open');
        memory.act('close');
        const changes = state.changes;
        await io.answer(OBSERVATIONS);
        assert.equal(state.changes, changes, 'the late answer repaints nothing');
        assert.deepEqual(memory.view().rows, []);
        assert.equal(memory.view().status, 'idle');
        assert.equal(state.interval, null);
        await poll();
        await memory.tick();
        assert.equal(io.sent.length, 1, 'a collapsed section makes zero memory requests');

        memory.act('open');
        assert.equal(io.sent.length, 2);
        assert.equal(memory.view().status, 'loading');
        await io.answer(OBSERVATIONS);
        assert.equal(memory.view().rows.length, 1);
    });

    test('ALL KEYS lists every key, and an observations answer still out is dropped', async () => {
        const { memory, io } = browser();
        memory.act('open');
        memory.act('all');
        assert.equal(io.sent.length, 2);
        assert.deepEqual(query_of(io.sent[1]!), { scope: 'rack', limit: String(MEMORY_PAGE_SIZE) });
        await io.answer(OBSERVATIONS); // the first request's, late
        assert.equal(memory.view().status, 'loading');
        assert.deepEqual(memory.view().rows, []);
        await io.answer({ records: [...FIRST_PAGE.records, ...SECOND_PAGE.records], next_before: null });
        assert.deepEqual(memory.view().rows.map((row) => row.label), ['notes/build-cache', 'observations/k3f9q2'], 'ALL lists keys whole');
        assert.equal(memory_key_label('notes/observations/x', 'observations'), 'notes/observations/x');
    });

    test('MORE reads the next, older page from the cursor, until the end', async () => {
        const { memory, io } = browser();
        memory.act('all');
        memory.act('open');
        await io.answer(FIRST_PAGE);
        assert.equal(memory.view().more, true);
        memory.act('more');
        assert.equal(memory.view().more_loading, true);
        assert.equal(query_of(io.sent[1]!).before, '4');
        await io.answer(SECOND_PAGE);
        const view = memory.view();
        assert.deepEqual(view.rows.map((row) => row.rev), [4, 2]);
        assert.equal(view.more, false, 'the second page reached the end');
        assert.equal(view.more_loading, false);
        memory.act('more');
        assert.equal(io.sent.length, 2, 'nothing older to ask for');
    });

    test('MORE stops at the browser\'s cap, where the CLI reads further back', async () => {
        const { memory, io } = browser();
        memory.act('open');
        const records = Array.from({ length: MEMORY_BROWSER_MAX_RECORDS }, (_, i) => record(`observations/o${i}`, 1000 - i, i));
        await io.answer({ records, next_before: records.at(-1)!.rev });
        assert.equal(memory.view().rows.length, MEMORY_BROWSER_MAX_RECORDS);
        assert.equal(memory.view().more, false);
        memory.act('more');
        assert.equal(io.sent.length, 1);
    });

    test('an empty scope is an answer, not a wait', async () => {
        const { memory, io } = browser();
        memory.act('open');
        await io.answer(EMPTY);
        assert.equal(memory.view().status, 'ready');
        assert.deepEqual(memory.view().rows, []);
        assert.equal(memory.view().more, false);
    });

    test('a bridge without the route says so once and is not asked again until reopened', async () => {
        const { memory, io, poll } = browser();
        memory.act('open');
        await io.answer({ error: 'not found' }, 404);
        assert.equal(memory.view().status, 'missing');
        await poll();
        await memory.tick();
        assert.equal(io.sent.length, 1);
        memory.act('close');
        memory.act('open');
        assert.equal(io.sent.length, 2);
    });

    test('a failed read keeps what was read, says why, rereads the switch and tries again next poll', async () => {
        const { memory, io, state, poll } = browser();
        memory.act('open');
        await io.answer(OBSERVATIONS);
        await poll();
        await io.answer({ ok: false, error: 'shared memory is off' }, 403);
        let view = memory.view();
        assert.equal(view.status, 'failed');
        assert.equal(view.error, 'shared memory is off');
        assert.equal(view.rows.length, 1, 'the last answer stays on screen');
        assert.equal(state.failures, 1);

        await poll();
        await io.fail();
        assert.equal(memory.view().error, 'the bridge did not answer');
        await poll();
        await io.answer({ records: 'nope' });
        assert.equal(memory.view().error, 'the bridge sent a list this page cannot read');

        await poll();
        await io.answer(OBSERVATIONS);
        view = memory.view();
        assert.equal(view.status, 'ready');
        assert.equal(view.error, undefined);
    });

    test('a disposed page drops the answer still out and asks nothing more', async () => {
        const { memory, io, state } = browser();
        memory.act('open');
        memory.dispose();
        const changes = state.changes;
        await io.answer(OBSERVATIONS);
        assert.equal(state.changes, changes);
        assert.equal(state.interval, null);
        memory.act('open');
        await memory.tick();
        assert.equal(io.sent.length, 1);
    });

    test('reset folds an open section: the switch went off', async () => {
        const { memory, io, state } = browser();
        memory.act('open');
        memory.reset();
        await io.answer(OBSERVATIONS);
        assert.equal(memory.view().open, false);
        assert.deepEqual(memory.view().rows, []);
        assert.equal(state.interval, null);
    });
});

// ── what a row draws ────────────────────────────────────────────────────────

const memory_row_of = (one: MemoryRecord) => memory_row(one, 'all');

describe('a memory row', () => {
    test('markup in a key\'s value is kept as the characters it is', () => {
        const unsafe = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
        const row = memory_row_of(record('observations/xss', 9, unsafe));
        assert.equal(row.preview, unsafe);
        assert.equal(row.text, unsafe);
        const nested = memory_row_of(record('observations/xss2', 10, { html: '<b>bold</b>' }));
        assert.ok(nested.text.includes('"<b>bold</b>"'));

        // And the component draws every field by interpolation, never as HTML.
        const bar = readFileSync(new URL('../../src/agent-rack/SharedMemoryBar.vue', import.meta.url), 'utf8');
        assert.doesNotMatch(bar, /v-html|innerHTML|insertAdjacentHTML/);
        for (const field of ['row.label', 'row.author', 'row.preview', 'row.text', 'memory.error']) {
            assert.ok(bar.includes(`{{ ${field} }}`), `${field} is interpolated`);
        }
    });

    test('the preview is one line, cut with an ellipsis; the whole text keeps its lines', () => {
        const long = `first line\n\n  second\tline ${'x'.repeat(400)}`;
        const row = memory_row_of(record('observations/long', 3, long));
        assert.ok(!/\s{2}|\n|\t/.test(row.preview));
        assert.equal(row.preview.length, MEMORY_PREVIEW_CHARS);
        assert.ok(row.preview.endsWith('…'));
        assert.equal(row.text, long);
        assert.equal(memory_row_of(record('notes/n', 4, 12)).preview, '12');
        assert.equal(memory_row_of(record('notes/n', 4, null)).text, 'null');
    });

    test('the action value is one of five words, never a toggle', () => {
        for (const word of ['open', 'close', 'observations', 'all', 'more']) assert.equal(parse_memory_action(word), word);
        for (const word of ['toggle', '', undefined, 'OPEN', 'more ']) assert.equal(parse_memory_action(word), null);
    });

    test('the payload carries the section as given, and absent stays absent', () => {
        const view: MemoryView = { open: false, listing: 'observations', status: 'idle', rows: [], more: false, more_loading: false };
        const base = { rows: [], focused: null, reachable: true, max_sessions: 10, attached: true };
        assert.deepEqual(build_rack_payload({ ...base, memory: view }).memory, view);
        assert.equal('memory' in build_rack_payload(base), false);
    });
});

// ── the transport the page runs ─────────────────────────────────────────────

type Features = typeof FEATURES_ON | typeof FEATURES_UNKNOWN;

/** The page around the transport: a document that is shown, no storage, no EventSource. */
function install_page(): { restore: () => void; page: { hidden: boolean } } {
    const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch };
    const target = { addEventListener: () => {}, removeEventListener: () => {} };
    const page = { ...target, hidden: false, visibilityState: 'visible' };
    Object.assign(globalThis, { document: page, window: { ...target } });
    return { restore: () => Object.assign(globalThis, saved), page };
}

/** A bridge whose `/features` says what `features()` says and whose rack scope holds the exchange's observation. */
function install_bridge(features: () => Features): string[] {
    const log: string[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL) => {
        const url = new URL(String(input));
        log.push(url.pathname);
        const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
        if (url.pathname === '/snapshot') return json({ sessions: [] });
        if (url.pathname === '/features') return json(features());
        if (url.pathname === '/memory') return json(OBSERVATIONS);
        return new Response('{}', { status: 404 });
    }) as typeof fetch;
    return log;
}

async function run_for(ms: number): Promise<void> {
    for (let elapsed = 0; elapsed < ms; elapsed += 1000) {
        mock.timers.tick(1000);
        await settle();
    }
}

async function with_rack(
    features: () => Features,
    body: (rack: { log: string[]; send: (value: string) => Promise<void>; last: () => RackPayload | null; page: { hidden: boolean }; dispose: () => void }) => Promise<void>,
): Promise<void> {
    const { restore, page } = install_page();
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: NOW_MS });
    const log = install_bridge(features);
    const transport = create_http_transport({ ttyd_origin: 'http://rack.test:7681', bridge_origin: BRIDGE });
    let last: RackPayload | null = null;
    transport.subscribe((payload) => {
        last = payload;
    });
    try {
        await settle();
        await body({
            log,
            send: async (value) => {
                transport.send('memory', undefined, value);
                await settle();
            },
            last: () => last,
            page,
            dispose: () => transport.dispose(),
        });
    } finally {
        transport.dispose();
        mock.timers.reset();
        restore();
    }
}

const memory_reads = (log: string[]): number => log.filter((path) => path === '/memory').length;

describe('the rack transport and MEMORY', () => {
    for (const [name, features] of [['off', FEATURES_OFF], ['an unknown key', FEATURES_UNKNOWN]] as const) {
        test(`switch ${name}: no section and not one memory request, even when asked to open`, async () => {
            await with_rack(() => features, async ({ log, send, last }) => {
                await run_for(10_000);
                assert.ok(log.includes('/features'), 'the switch was read');
                assert.equal(last()?.memory, undefined);
                await send('open');
                await run_for(30_000);
                assert.equal(memory_reads(log), 0);
                assert.equal(last()?.memory, undefined);
            });
        });
    }

    test('switch on: a collapsed head, zero memory requests until opened, then one at once and one per poll', async () => {
        await with_rack(() => FEATURES_ON, async ({ log, send, last }) => {
            await run_for(60_000);
            assert.equal(last()?.memory?.open, false);
            assert.equal(memory_reads(log), 0, 'a collapsed section makes zero memory requests');

            await send('open');
            assert.equal(memory_reads(log), 1, 'opening reads now, not a poll later');
            assert.equal(last()?.memory?.rows[0]?.author, 'rs-dev-b');
            await run_for(30_000);
            const polls = memory_reads(log) - 1;
            assert.ok(polls >= 30_000 / MEMORY_BROWSER_POLL_MS - 1 && polls <= 30_000 / MEMORY_BROWSER_POLL_MS + 1, `${polls} polls in 30 s`);

            await send('close');
            const closed_at = memory_reads(log);
            await run_for(60_000);
            assert.equal(memory_reads(log), closed_at, 'collapsed again: not one more');
            assert.deepEqual(last()?.memory?.rows, []);
        });
    });

    test('a hidden page rests, and a disposed one asks nothing at all', async () => {
        await with_rack(() => FEATURES_ON, async ({ log, send, page, dispose }) => {
            await run_for(2000);
            await send('open');
            page.hidden = true;
            const hidden_at = memory_reads(log);
            await run_for(30_000);
            assert.equal(memory_reads(log), hidden_at);

            page.hidden = false;
            await run_for(MEMORY_BROWSER_POLL_MS);
            assert.ok(memory_reads(log) > hidden_at, 'shown again, it reads');

            dispose();
            const disposed_at = log.length;
            await run_for(60_000);
            assert.equal(log.length, disposed_at);
        });
    });

    test('a switch turned off while open folds the section and stops the reads', async () => {
        let features: Features = FEATURES_ON;
        await with_rack(() => features, async ({ log, send, last }) => {
            await run_for(2000);
            await send('open');
            assert.equal(last()?.memory?.open, true);
            features = FEATURES_OFF;
            await run_for(MEMORY_SWITCH_POLL_MS);
            assert.equal(last()?.memory, undefined);
            const off_at = memory_reads(log);
            await run_for(30_000);
            assert.equal(memory_reads(log), off_at);

            features = FEATURES_ON;
            await run_for(MEMORY_SWITCH_POLL_MS);
            assert.equal(last()?.memory?.open, false, 'back on, it comes back folded');
            assert.equal(memory_reads(log), off_at);
        });
    });
});
