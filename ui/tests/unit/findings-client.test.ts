/**
 * The rack's FINDINGS client (`findings-client.ts`): what a folded section may ask, what an open one reads, the
 * answers it must drop, and how a decision is sent. The owner runs against a scripted fetch whose answers a test
 * releases one at a time, so a reply can land after a fold, a new filter, a hidden page or the switch going off.
 *
 * Wire shapes come from the schemas' own exchange (`schemas/tests/fixtures/findings-exchange.json`).
 */
import { afterEach, describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    FINDINGS_PAGE_DEFAULT,
    FINDINGS_PAGE_MAX,
    type FindingAction,
    type FindingDetailReply,
    type FindingPageReply,
    type FindingRecord,
} from '@tldrack/schemas/findings.ts';

import {
    FINDINGS_FOLDED_POLL_MS,
    FINDINGS_OPEN_POLL_MS,
    create_findings_owner,
    parse_findings_command,
    type FindingsCommand,
    type FindingsDetail,
    type FindingsList,
    type FindingsOwner,
    type FindingsView,
} from '../../src/agent-rack/findings-client.ts';
import { MEMORY_SWITCH_POLL_MS } from '../../src/agent-rack/shared-memory-client.ts';
import type { FetchImpl } from '../../src/agent-rack/worktree-client.ts';

// ── wire fixtures ───────────────────────────────────────────────────────────

interface ExchangeStep {
    note: string;
    act?: FindingAction;
    read?: string;
    count?: string;
    status: number;
    reply: unknown;
}
const { steps } = JSON.parse(
    readFileSync(new URL('../../../schemas/tests/fixtures/findings-exchange.json', import.meta.url), 'utf8'),
) as { steps: ExchangeStep[] };

function step(find: (one: ExchangeStep) => boolean): ExchangeStep {
    const found = steps.find(find);
    assert.ok(found, 'the exchange has this step');
    return found;
}
const LINEAGE_A = 'a0a0a0a0-0000-4000-8000-00000000000a';
const LINEAGE_B = 'b0b0b0b0-0000-4000-8000-00000000000b';
const EMPTY_COUNTS = { open: 0, deferred: 0, resolved: 0, dismissed: 0 };
const COUNTS = { open: 3, deferred: 0, resolved: 0, dismissed: 1 };
const COUNTS_A = step((one) => one.count === `lineage=${LINEAGE_A}`).reply;
const FIRST_PAGE = step((one) => one.read === 'limit=2').reply as FindingPageReply;
const SECOND_PAGE = step((one) => one.read === 'limit=2&before=3').reply as FindingPageReply;
const PAGE_B = step((one) => one.read === `lineage=${LINEAGE_B}`).reply as FindingPageReply;
const DETAIL = step((one) => one.read === 'id=f-000000000001').reply as FindingDetailReply;
const NO_DETAIL = step((one) => one.read === 'id=f-ffffffffffff').reply;
const RESOLVED = step((one) => one.act?.action === 'resolve' && one.status === 200);
const STALE = step((one) => one.act?.action === 'resolve' && one.status === 409);
const PROMOTED = step((one) => one.act?.action === 'promote' && one.status === 200);
const STALE_NOTE = step((one) => one.act?.action === 'promote' && one.status === 409);
const GONE_NOTE = step((one) => one.act?.action === 'promote' && one.status === 409 && (one.reply as { current: unknown }).current === null);
const OFF = { ok: false, code: 'off', error: 'shared memory is off' };

/** Invented findings `seq` down to `last`, newest first. */
function findings(seq: number, last: number, more: Partial<FindingRecord> = {}): FindingRecord[] {
    const [one] = PAGE_B.findings;
    return Array.from({ length: seq - last + 1 }, (_, i) => ({ ...one!, id: finding_id(seq - i), seq: seq - i, ...more }));
}
const finding_id = (seq: number): string => `f-${seq.toString(16).padStart(12, '0')}`;
const page = (items: FindingRecord[], next_before: number | null): FindingPageReply => ({ findings: items, next_before });

// ── a scripted bridge ───────────────────────────────────────────────────────

interface Request {
    path: string;
    query: Record<string, string>;
    init: RequestInit | undefined;
    release: (response: Response | Promise<Response>) => void;
}

async function settle(): Promise<void> {
    for (let i = 0; i < 8; i++) await new Promise((resolve) => setImmediate(resolve));
}

const cleanups: Array<() => void> = [];
afterEach(() => {
    for (const cleanup of cleanups.splice(0)) cleanup();
});

let bridges = 0;

/** The owner over a scripted bridge, its switch still unread. */
function rack() {
    const saved = { document: globalThis.document, window: globalThis.window };
    let shown: (() => void) | null = null;
    const page_state = {
        hidden: false,
        addEventListener: (_: string, listener: () => void) => {
            shown = listener;
        },
        removeEventListener: () => {
            shown = null;
        },
    };
    Object.assign(globalThis, { document: page_state, window: { addEventListener: () => {}, removeEventListener: () => {} } });

    // The decision secret is cached per bridge per document, so each test has a bridge of its own.
    const bridge = `http://rack-${++bridges}.test:7682`;
    const log: Request[] = [];
    const waiting: Request[] = [];
    const timers = new Map<number, { fn: () => void; ms: number }>();
    const state = { changes: 0, timer: 0 };
    const fetch_impl: FetchImpl = (input, init) =>
        new Promise((release) => {
            const url = new URL(String(input));
            const request = { path: url.pathname, query: Object.fromEntries(url.searchParams), init, release };
            log.push(request);
            waiting.push(request);
        });
    const owner: FindingsOwner = create_findings_owner({
        base_url: (path) => `${bridge}${path}`,
        fetch_impl,
        on_change: () => {
            state.changes += 1;
        },
        set_interval: (fn, ms) => {
            timers.set(++state.timer, { fn, ms });
            return state.timer as unknown as ReturnType<typeof setInterval>;
        },
        clear_interval: (handle) => {
            timers.delete(handle as unknown as number);
        },
    });
    cleanups.push(() => {
        owner.dispose();
        Object.assign(globalThis, saved);
    });

    function take(path: string, match: Record<string, string> = {}): Request {
        const at = waiting.findIndex((one) => one.path === path && Object.entries(match).every(([name, value]) => one.query[name] === value));
        assert.notEqual(at, -1, `${path} ${JSON.stringify(match)} is waiting among ${waiting.map((one) => one.path).join(' ')}`);
        return waiting.splice(at, 1)[0]!;
    }
    const json = (body: unknown, status: number) => new Response(JSON.stringify(body), { status });
    async function answer(path: string, body: unknown, status = 200, match?: Record<string, string>): Promise<Request> {
        const request = take(path, match);
        request.release(json(body, status));
        await settle();
        return request;
    }
    async function fail(path: string): Promise<void> {
        take(path).release(Promise.reject(new TypeError('Failed to fetch')));
        await settle();
    }
    const switch_reply = (on: boolean) => ({ features: [{ key: 'shared_memory', on }], error: null });
    return {
        owner,
        log,
        waiting,
        state,
        answer,
        fail,
        page: page_state,
        view: (): FindingsView => {
            const view = owner.view();
            assert.ok(view, 'the switch is on');
            return view;
        },
        list: (): FindingsList => {
            const list = owner.view()?.list;
            assert.ok(list, 'the section is open');
            return list;
        },
        detail: (): FindingsDetail => {
            const detail = owner.view()?.list?.detail;
            assert.ok(detail, 'a finding is being read');
            return detail;
        },
        act: async (command: FindingsCommand) => {
            owner.act(JSON.stringify(command));
            await settle();
        },
        /** One tick of the section's timer. */
        poll: async () => {
            for (const { fn, ms } of Array.from(timers.values())) if (ms !== MEMORY_SWITCH_POLL_MS) fn();
            await settle();
        },
        paces: () => [...timers.values()].map(({ ms }) => ms).filter((ms) => ms !== MEMORY_SWITCH_POLL_MS),
        turn: async (on: boolean) => {
            if (!waiting.some((one) => one.path === '/features')) for (const { fn, ms } of Array.from(timers.values())) if (ms === MEMORY_SWITCH_POLL_MS) fn();
            await answer('/features', switch_reply(on));
        },
        come_back: async () => {
            page_state.hidden = false;
            shown?.();
            await settle();
        },
        paths: (from = 0) => log.slice(from).map((one) => one.path),
    };
}
type Rack = ReturnType<typeof rack>;

/** On, folded and counted. */
async function folded(): Promise<Rack> {
    const r = rack();
    await r.turn(true);
    await r.answer('/findings/counts', COUNTS);
    return r;
}

/** Open on `first`, every read answered. */
async function opened(first: FindingPageReply = FIRST_PAGE, state?: 'open'): Promise<Rack> {
    const r = await folded();
    await r.act({ do: 'open', state });
    await r.answer('/findings/counts', COUNTS);
    await r.answer('/findings', first);
    return r;
}

const DECIDE = { do: 'send', action: RESOLVED.act! } as const;
const SECRET = { secret: 'a'.repeat(64) };

// ── folded ──────────────────────────────────────────────────────────────────

describe('a folded section', () => {
    test('counts at once and every poll, and asks for nothing that holds a finding', async () => {
        const r = await folded();
        assert.deepEqual(r.view(), { count: { status: 'ready', counts: COUNTS }, list: null, outcome: null });
        assert.deepEqual(r.paces(), [FINDINGS_FOLDED_POLL_MS]);
        for (let i = 0; i < 3; i++) {
            await r.poll();
            await r.answer('/findings/counts', COUNTS);
        }
        assert.deepEqual(new Set(r.paths()), new Set(['/features', '/findings/counts']));
        assert.ok(r.log.every((one) => Object.keys(one.query).length === 0 && (one.init?.method ?? 'GET') === 'GET'));
        assert.equal(r.log.filter((one) => one.path === '/findings/counts').length, 4);
    });

    test('a poll repaints only for another number, and a slow one is not stacked', async () => {
        const r = await folded();
        const before = r.state.changes;
        await r.poll();
        await r.poll();
        assert.equal(r.waiting.length, 1);
        await r.answer('/findings/counts', COUNTS);
        assert.equal(r.state.changes, before);
        await r.poll();
        await r.answer('/findings/counts', { ...COUNTS, open: 4 });
        assert.equal(r.state.changes, before + 1);
    });

    test('zero is only what the bridge said: no answer, a bad one and a leaking one are each no count', async () => {
        const r = await folded();
        await r.poll();
        await r.answer('/findings/counts', EMPTY_COUNTS);
        assert.deepEqual(r.view().count, { status: 'ready', counts: EMPTY_COUNTS });

        await r.poll();
        await r.fail('/findings/counts');
        assert.deepEqual(r.view().count, { status: 'failed', error: 'the bridge did not answer' });

        const { open: _, ...three } = COUNTS;
        for (const body of [three, { ...COUNTS, newest: 'a private line' }, { ...COUNTS, open: null }, {}, null, 'no']) {
            await r.poll();
            await r.answer('/findings/counts', body);
            const { count } = r.view();
            assert.equal(count.status, 'failed', JSON.stringify(body));
            assert.ok(!JSON.stringify(count).includes('private'));
        }
        await r.poll();
        await r.answer('/findings/counts', { error: 'no database' }, 500);
        assert.deepEqual(r.view().count, { status: 'failed', error: 'no database' });
        await r.poll();
        await r.answer('/findings/counts', COUNTS);
        assert.deepEqual(r.view().count, { status: 'ready', counts: COUNTS });
    });

    test('before the first answer the count is loading, not zero', async () => {
        const r = rack();
        assert.equal(r.owner.view(), undefined, 'the switch is not read yet');
        await r.turn(true);
        assert.deepEqual(r.view().count, { status: 'loading' });
    });
});

// ── the gates ───────────────────────────────────────────────────────────────

describe('the switch, the page and an older bridge', () => {
    test('off: no section, no request, and a press does nothing', async () => {
        const r = rack();
        await r.act({ do: 'open' });
        await r.turn(false);
        await r.act({ do: 'open' });
        await r.act(DECIDE);
        await r.poll();
        assert.equal(r.owner.view(), undefined);
        assert.deepEqual(r.paths(), ['/features']);
    });

    test('switched off while open: everything is forgotten, the late answer too, and it comes back folded', async () => {
        const r = await opened();
        await r.poll();
        await r.turn(false);
        assert.equal(r.owner.view(), undefined);
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', FIRST_PAGE);
        assert.deepEqual(r.paces(), []);
        const before = r.log.length;
        await r.poll();
        assert.equal(r.log.length, before);
        await r.turn(true);
        assert.deepEqual(r.view(), { count: { status: 'loading' }, list: null, outcome: null });
    });

    test('the bridge says off before the switch is reread: the findings go at once and the switch is asked', async () => {
        const r = await opened();
        await r.poll();
        await r.answer('/findings/counts', OFF, 503);
        await r.answer('/findings', OFF, 503);
        assert.deepEqual(r.list().findings, []);
        assert.equal(r.view().count.status, 'failed');
        await r.turn(false);
        assert.equal(r.owner.view(), undefined);
    });

    test('an older bridge: missing, never zero, and not asked again until opened or come back to', async () => {
        const r = rack();
        await r.turn(true);
        await r.answer('/findings/counts', { error: 'not found' }, 404);
        assert.deepEqual(r.view().count, { status: 'missing' });
        assert.deepEqual(r.paces(), []);

        await r.act({ do: 'open' });
        await r.answer('/findings/counts', {}, 404);
        await r.answer('/findings', {}, 404);
        assert.equal(r.list().status, 'missing');
        assert.deepEqual(r.paces(), []);

        await r.come_back();
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', FIRST_PAGE);
        assert.equal(r.list().status, 'ready');
        assert.deepEqual(r.view().count, { status: 'ready', counts: COUNTS });
    });

    test('hidden, it asks nothing and drops the answer still out; shown again, it reads at once', async () => {
        const r = await folded();
        await r.poll();
        r.page.hidden = true;
        await r.answer('/findings/counts', { ...COUNTS, open: 9 });
        assert.deepEqual(r.view().count, { status: 'ready', counts: COUNTS });
        const before = r.log.length;
        await r.poll();
        assert.equal(r.log.length, before);

        await r.come_back();
        await r.answer('/findings/counts', { ...COUNTS, open: 5 });
        assert.deepEqual(r.view().count, { status: 'ready', counts: { ...COUNTS, open: 5 } });
    });

    test('an answer asked before the page was hidden is dropped even when it lands after the return', async () => {
        const r = await folded();
        await r.poll();
        r.page.hidden = true;
        await r.come_back();
        await r.answer('/findings/counts', { ...COUNTS, open: 9 }); // asked first
        assert.deepEqual(r.view().count, { status: 'ready', counts: COUNTS });
        await r.answer('/findings/counts', { ...COUNTS, open: 5 });
        assert.deepEqual(r.view().count, { status: 'ready', counts: { ...COUNTS, open: 5 } });
    });

    test('disposed: no timer, no request, and a late answer repaints nothing', async () => {
        const r = await opened();
        await r.poll();
        r.owner.dispose();
        const { changes } = r.state;
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', SECOND_PAGE);
        const before = r.log.length;
        await r.act({ do: 'open' });
        await r.act(DECIDE);
        await r.poll();
        assert.equal(r.state.changes, changes);
        assert.equal(r.log.length, before);
        assert.deepEqual(r.paces(), []);
    });
});

// ── open ────────────────────────────────────────────────────────────────────

describe('an open section', () => {
    test('reads the counts and the newest page at once, then at the open pace', async () => {
        const r = await folded();
        await r.act({ do: 'open' });
        assert.equal(r.list().status, 'loading');
        assert.deepEqual(r.view().count, { status: 'ready', counts: COUNTS }, 'the count stays up while the page loads');
        await r.answer('/findings/counts', COUNTS);
        const asked = await r.answer('/findings', FIRST_PAGE);
        assert.deepEqual(asked.query, { limit: String(FINDINGS_PAGE_DEFAULT) });
        assert.deepEqual(r.list().findings, FIRST_PAGE.findings);
        assert.equal(r.list().status, 'ready');
        assert.equal(r.list().more, true);
        assert.deepEqual(r.paces(), [FINDINGS_OPEN_POLL_MS]);
        const before = r.log.length;
        await r.act({ do: 'open' });
        assert.equal(r.log.length, before, 'open on what is open is not a second read');
    });

    test('by lineage it also reads that session\'s own counts, beside the rack\'s', async () => {
        const r = await folded();
        await r.act({ do: 'open', lineage: LINEAGE_A });
        assert.deepEqual(r.list().lineage_count, { status: 'loading' });
        await r.answer('/findings/counts', COUNTS_A, 200, { lineage: LINEAGE_A });
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', page(FIRST_PAGE.findings.filter((one) => one.source.lineage === LINEAGE_A), null), 200, { lineage: LINEAGE_A });
        assert.deepEqual(r.view().count, { status: 'ready', counts: COUNTS });
        assert.deepEqual(r.list().lineage_count, { status: 'ready', counts: COUNTS_A });
        assert.ok(r.list().findings.length > 0);
    });

    test('another filter drops the answer still out', async () => {
        const r = await folded();
        await r.act({ do: 'open', lineage: LINEAGE_A });
        await r.act({ do: 'open', lineage: LINEAGE_B });
        await r.answer('/findings/counts', COUNTS_A, 200, { lineage: LINEAGE_A });
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', page([], null), 200, { lineage: LINEAGE_A });
        assert.equal(r.list().status, 'loading');
        assert.deepEqual(r.list().lineage_count, { status: 'loading' });
        await r.answer('/findings/counts', EMPTY_COUNTS, 200, { lineage: LINEAGE_B });
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', PAGE_B, 200, { lineage: LINEAGE_B });
        assert.deepEqual(r.list().findings, PAGE_B.findings);
    });

    test('a page with a finding the filter excludes is refused whole', async () => {
        const r = await folded();
        await r.act({ do: 'open', lineage: LINEAGE_A });
        await r.answer('/findings/counts', COUNTS_A);
        await r.answer('/findings/counts', COUNTS_A);
        await r.answer('/findings', PAGE_B);
        assert.equal(r.list().status, 'failed');
        assert.deepEqual(r.list().findings, []);
    });

    test('folding forgets every finding and drops the answer still out', async () => {
        const r = await opened();
        await r.act({ do: 'read', id: DETAIL.finding!.id });
        await r.act({ do: 'fold' });
        const cleared = { count: { status: 'ready', counts: COUNTS }, list: null, outcome: null };
        assert.deepEqual(r.view(), cleared);
        const from = r.log.length;
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', FIRST_PAGE, 200, { limit: String(FINDINGS_PAGE_DEFAULT) });
        await r.answer('/findings', DETAIL, 200, { id: DETAIL.finding!.id });
        await r.answer('/findings/counts', COUNTS);
        assert.deepEqual(r.view(), cleared);
        await r.poll();
        assert.deepEqual(r.paths(from), ['/findings/counts']);
        assert.deepEqual(r.paces(), [FINDINGS_FOLDED_POLL_MS]);
    });

    test('offline keeps the findings read, says why, drops the count, and recovers', async () => {
        const r = await opened();
        await r.poll();
        await r.fail('/findings/counts');
        await r.fail('/findings');
        assert.equal(r.view().count.status, 'failed');
        assert.equal(r.list().status, 'failed');
        assert.equal(r.list().error, 'the bridge did not answer');
        assert.deepEqual(r.list().findings, FIRST_PAGE.findings);
        assert.equal(r.waiting[0]?.path, '/features', 'a failure rereads the switch');
        await r.poll();
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', FIRST_PAGE);
        assert.equal(r.list().status, 'ready');
        assert.equal('error' in r.list(), false);
    });
});

// ── pages ───────────────────────────────────────────────────────────────────

describe('older findings', () => {
    const seqs = (r: Rack): number[] => r.list().findings.map((one) => one.seq);
    const down = (from: number, to: number): number[] => Array.from({ length: from - to + 1 }, (_, i) => from - i);

    test('MORE reads past the cursor once, to the end', async () => {
        const r = await opened();
        await r.act({ do: 'more' });
        await r.act({ do: 'more' });
        assert.equal(r.waiting.length, 1, 'a second press while one is out sends nothing');
        assert.equal(r.list().more_loading, true);
        const asked = await r.answer('/findings', SECOND_PAGE);
        assert.equal(asked.query.before, String(FIRST_PAGE.next_before));
        assert.deepEqual(r.list().findings, [...FIRST_PAGE.findings, ...SECOND_PAGE.findings]);
        assert.equal(r.list().more_loading, false);
        assert.equal(r.list().more, false);
        const before = r.log.length;
        await r.act({ do: 'more' });
        assert.equal(r.log.length, before);
    });

    test('a reread covers as many findings as are held, up to one page, and keeps the rest', async () => {
        const r = await opened(page(findings(300, 201), 201));
        await r.act({ do: 'more' });
        await r.answer('/findings', page(findings(200, 176), 176));
        await r.poll();
        await r.answer('/findings/counts', COUNTS);
        // One arrived since, so the page's reach ends one higher.
        const asked = await r.answer('/findings', page(findings(301, 202), 202));
        assert.equal(asked.query.limit, String(FINDINGS_PAGE_MAX));
        assert.deepEqual(seqs(r), down(301, 176));
        assert.equal(r.list().more, true);
    });

    test('a reread that stops above everything held starts again, so no gap is drawn as whole', async () => {
        const r = await opened(page(findings(25, 1), null));
        await r.poll();
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', page(findings(60, 36), 36));
        assert.deepEqual(seqs(r), down(60, 36));
        await r.act({ do: 'more' });
        const asked = await r.answer('/findings', page(findings(35, 11), 11));
        assert.equal(asked.query.before, '36');
        assert.deepEqual(seqs(r), down(60, 11));
    });

    test('MORE and a reread cross in either order without a repeat or a gap', async () => {
        for (const more_first of [true, false]) {
            const r = await opened(page(findings(50, 26), 26));
            await r.act({ do: 'more' });
            await r.poll();
            await r.answer('/findings/counts', COUNTS);
            const older = () => r.answer('/findings', page(findings(25, 6), 6), 200, { before: '26' });
            if (more_first) await older();
            const at = r.waiting.findIndex((one) => one.path === '/findings' && one.query.before === undefined);
            const [head] = r.waiting.splice(at, 1);
            head!.release(new Response(JSON.stringify(page(findings(52, 28), 28))));
            await settle();
            if (!more_first) await older();
            assert.deepEqual(seqs(r), down(52, 6), `more first: ${more_first}`);
            assert.equal(r.list().more, true);
        }
    });

    test('a reread that reached further down, since findings left the filter, leaves MORE nothing to repeat', async () => {
        const r = await opened(page(findings(50, 26), 26), 'open');
        await r.act({ do: 'more' });
        await r.poll();
        await r.answer('/findings/counts', COUNTS);
        // 50 to 47 were resolved elsewhere, so the same number of findings now ends at 22.
        const at = r.waiting.findIndex((one) => one.query.before === undefined);
        const [head] = r.waiting.splice(at, 1);
        head!.release(new Response(JSON.stringify(page(findings(46, 22), 22))));
        await settle();
        await r.answer('/findings', page(findings(25, 6), 6), 200, { before: '26' });
        assert.deepEqual(seqs(r), down(46, 6));
    });

    test('a page asked before a new filter is not added to it', async () => {
        const r = await opened();
        await r.act({ do: 'more' });
        await r.act({ do: 'open', state: 'deferred' });
        await r.answer('/findings', SECOND_PAGE, 200, { before: String(FIRST_PAGE.next_before) });
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', page([], null), 200, { state: 'deferred' });
        assert.deepEqual(r.list().findings, []);
        assert.equal(r.list().status, 'ready');
        assert.equal(r.list().more_loading, false);
    });
});

// ── one finding ─────────────────────────────────────────────────────────────

describe('reading one finding', () => {
    const id = DETAIL.finding!.id;

    test('the checklist of its session is carried as said: a total that moves repaints, and unknown replaces it', async () => {
        const r = await opened();
        await r.act({ do: 'read', id });
        async function reread(progress: object): Promise<number> {
            const before = r.state.changes;
            await r.answer('/findings/counts', COUNTS);
            await r.answer('/findings', FIRST_PAGE, 200, { limit: String(FINDINGS_PAGE_DEFAULT) });
            await r.answer('/findings', { ...DETAIL, ...progress }, 200, { id });
            return r.state.changes - before;
        }
        const done = (n: number) => ({ progress: { done: n, total: 4, current: null, title: 'Rename' } });
        await reread(done(3));
        assert.equal(r.detail().progress?.done, 3);
        await r.poll();
        assert.equal(await reread(done(4)), 1);
        assert.equal(r.detail().progress?.done, 4);
        await r.poll();
        await reread({ progress: null });
        assert.equal(r.detail().progress, null);
        await r.poll();
        await reread({});
        assert.equal('progress' in r.detail(), false);
    });

    test('it is asked for only when read, with its history, and older history on demand', async () => {
        const r = await opened();
        assert.ok(r.log.every((one) => one.query.id === undefined));
        await r.act({ do: 'read', id });
        assert.equal(r.detail().status, 'loading');
        const [newest, ...older] = DETAIL.history;
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', FIRST_PAGE, 200, { limit: String(FINDINGS_PAGE_DEFAULT) });
        await r.answer('/findings', { ...DETAIL, history: [newest], next_before: newest!.rev }, 200, { id });
        assert.equal(r.detail().status, 'ready');
        assert.deepEqual(r.detail().finding, DETAIL.finding);
        assert.equal(r.detail().more, true);

        await r.act({ do: 'more_history' });
        await r.act({ do: 'more_history' });
        assert.equal(r.waiting.length, 1);
        const asked = await r.answer('/findings', { ...DETAIL, history: older, next_before: null }, 200, { id });
        assert.equal(asked.query.before, String(newest!.rev));
        assert.deepEqual(r.detail().history, DETAIL.history);
        assert.equal(r.detail().more, false);
    });

    test('a row already listed opens with what the list holds; another finding drops the first one\'s answer', async () => {
        const r = await opened();
        const [first, second] = FIRST_PAGE.findings;
        await r.act({ do: 'read', id: first!.id });
        assert.deepEqual(r.detail().finding, first);
        await r.act({ do: 'read', id: second!.id });
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', FIRST_PAGE, 200, { limit: String(FINDINGS_PAGE_DEFAULT) });
        await r.answer('/findings', { finding: first, history: [], next_before: null }, 200, { id: first!.id });
        assert.equal(r.detail().id, second!.id);
        assert.equal(r.detail().status, 'loading');
    });

    test('put away, a late answer does not bring it back; an unknown id is gone; another finding\'s answer is refused', async () => {
        const r = await opened();
        const read_as = async (asked: string, body: unknown) => {
            await r.act({ do: 'read', id: asked });
            await r.answer('/findings/counts', COUNTS);
            await r.answer('/findings', FIRST_PAGE, 200, { limit: String(FINDINGS_PAGE_DEFAULT) });
            await r.answer('/findings', body, 200, { id: asked });
        };
        await r.act({ do: 'read', id });
        await r.act({ do: 'unread' });
        await r.answer('/findings/counts', COUNTS);
        await r.answer('/findings', FIRST_PAGE, 200, { limit: String(FINDINGS_PAGE_DEFAULT) });
        await r.answer('/findings', DETAIL, 200, { id });
        assert.equal(r.list().detail, null);
        await read_as('f-ffffffffffff', NO_DETAIL);
        assert.equal(r.detail().status, 'gone');
        await read_as('f-00000000abcd', DETAIL);
        assert.equal(r.detail().status, 'failed');
        assert.equal(r.detail().finding, null);
    });
});

// ── actions ─────────────────────────────────────────────────────────────────

describe('an action', () => {
    const posts = (r: Rack): Request[] => r.log.filter((one) => one.path === '/findings/action');
    const held = (state: FindingRecord['state'], rev: number): FindingRecord => ({ ...(RESOLVED.reply as { finding: FindingRecord }).finding, state, rev });
    const secret_of = (request: Request): string | null => new Headers(request.init?.headers).get('X-VC-Decision-Secret');

    test('goes out once with the decision secret, however often it is pressed, and rereads at once', async () => {
        const r = await opened(page([held('deferred', 4)], null));
        await r.act(DECIDE);
        await r.act(DECIDE);
        await r.act({ do: 'send', action: PROMOTED.act! });
        assert.equal(r.view().outcome?.status, 'sending');
        await r.answer('/decision-secret', SECRET);
        await r.act(DECIDE);
        assert.equal(posts(r).length, 1);
        const [post] = posts(r);
        assert.equal(post!.init?.method, 'POST');
        assert.equal(secret_of(post!), SECRET.secret);
        assert.deepEqual(JSON.parse(String(post!.init?.body)), RESOLVED.act);

        await r.answer('/findings/action', RESOLVED.reply);
        assert.deepEqual(r.view().outcome, { action: 'resolve', target: 'f-000000000001', rev: 4, status: 'done', id: 'f-000000000001', state: 'resolved' });
        assert.equal(r.list().findings[0]!.state, 'resolved', 'the row moves before the reread');
        assert.deepEqual(r.waiting.map((one) => one.path).sort(), ['/findings', '/findings/counts']);
        await r.act({ do: 'clear' });
        assert.equal(r.view().outcome, null);
    });

    test('a read asked before the decision cannot undo it on screen', async () => {
        const r = await opened(page([held('open', 4)], null), 'open');
        await r.poll();
        await r.act(DECIDE);
        await r.answer('/decision-secret', SECRET);
        await r.answer('/findings/action', RESOLVED.reply);
        assert.deepEqual(r.list().findings, [], 'resolved, it leaves the open list');
        await r.answer('/findings/counts', COUNTS); // asked before the decision, as is the page
        await r.answer('/findings', page([held('open', 4)], null));
        assert.deepEqual(r.list().findings, []);
    });

    test('a 403 fetches the secret again and sends once more, never a third time', async () => {
        const r = await opened();
        const refused = { ok: false, code: 'not_operator', error: 'the decision secret is wrong' };
        await r.act(DECIDE);
        await r.answer('/decision-secret', SECRET);
        await r.answer('/findings/action', refused, 403);
        await r.answer('/decision-secret', { secret: 'b'.repeat(64) });
        assert.deepEqual(posts(r).map(secret_of), [SECRET.secret, 'b'.repeat(64)]);
        await r.answer('/findings/action', refused, 403);
        assert.equal(posts(r).length, 2);
        assert.deepEqual(r.view().outcome, { action: 'resolve', target: 'f-000000000001', rev: 4, status: 'refused', code: 'not_operator', error: refused.error });
    });

    test('no secret, no action', async () => {
        const r = await opened();
        await r.act(DECIDE);
        await r.fail('/decision-secret');
        assert.equal(r.view().outcome?.status, 'refused');
        assert.equal(posts(r).length, 0);
    });

    test('a stale decision shows the finding as it stands and is not sent again', async () => {
        const { current } = STALE.reply as { current: FindingRecord };
        const r = await opened(page([held('deferred', 2)], null));
        await r.act({ do: 'send', action: STALE.act! });
        await r.answer('/decision-secret', SECRET);
        await r.answer('/findings/action', STALE.reply, 409);
        const { outcome } = r.view();
        assert.equal(outcome?.status, 'finding_conflict');
        assert.deepEqual(outcome?.status === 'finding_conflict' && outcome.current, current);
        assert.deepEqual(r.list().findings, [current]);
        await r.poll();
        assert.equal(posts(r).length, 1);

        const again = { ...STALE.act, if_rev: current.rev } as FindingAction;
        await r.act({ do: 'send', action: again });
        assert.equal(posts(r).length, 2, 'a new press at the new rev is a new decision');
    });

    test('a stale note comes back as it stands, or as gone, also while folded', async () => {
        for (const { act, reply } of [STALE_NOTE, GONE_NOTE]) {
            const r = await folded();
            await r.act({ do: 'send', action: act! });
            await r.answer('/decision-secret', SECRET);
            await r.answer('/findings/action', reply, 409);
            const { outcome } = r.view();
            assert.equal(outcome?.status, 'note_conflict');
            assert.deepEqual(outcome?.status === 'note_conflict' && outcome.current, (reply as { current: unknown }).current);
        }
    });

    test('a promotion while folded keeps the new finding\'s id and none of its text', async () => {
        const r = await folded();
        await r.act({ do: 'send', action: PROMOTED.act! });
        await r.answer('/decision-secret', SECRET);
        await r.answer('/findings/action', PROMOTED.reply);
        const { finding } = PROMOTED.reply as { finding: FindingRecord };
        assert.equal(r.view().list, null);
        assert.ok(JSON.stringify(r.view()).includes(finding.id));
        assert.ok(!JSON.stringify(r.view()).includes(finding.description));
        assert.equal(r.waiting[0]!.path, '/findings/counts');
        assert.equal(r.waiting.length, 1);
    });

    test('a full store is refused with its code; a transition that does not apply too', async () => {
        for (const [code, status] of [['full', 507], ['bad_transition', 422]] as const) {
            const r = await opened();
            await r.act(DECIDE);
            await r.answer('/decision-secret', SECRET);
            await r.answer('/findings/action', { ok: false, code, error: `refused: ${code}` }, status);
            const { outcome } = r.view();
            assert.deepEqual(outcome, { action: 'resolve', target: 'f-000000000001', rev: 4, status: 'refused', code, error: `refused: ${code}` });
        }
    });

    test('no answer, a broken one and another finding\'s are unknown: reread, never repeated', async () => {
        const other = { ok: true, finding: PAGE_B.findings[0] };
        for (const answer of [null, [{}, 200], [other, 200], [{ error: 'crashed' }, 500]] as const) {
            const r = await opened();
            await r.act(DECIDE);
            await r.answer('/decision-secret', SECRET);
            if (answer === null) await r.fail('/findings/action');
            else await r.answer('/findings/action', answer[0], answer[1]);
            assert.equal(r.view().outcome?.status, 'unknown', JSON.stringify(answer));
            assert.deepEqual(r.waiting.map((one) => one.path).sort(), ['/findings', '/findings/counts']);
            assert.equal(posts(r).length, 1);
        }
    });

    test('folded while out: still one at a time, and its outcome is not kept', async () => {
        const r = await opened();
        await r.act(DECIDE);
        await r.answer('/decision-secret', SECRET);
        await r.act({ do: 'fold' });
        await r.act({ do: 'open' });
        await r.act(DECIDE);
        assert.equal(posts(r).length, 1);
        await r.answer('/findings/action', STALE.reply, 409);
        assert.equal(r.view().outcome, null);
        assert.deepEqual(r.list().findings, []);
    });

    test('switched off before the secret came back: it is never sent', async () => {
        const r = await opened();
        await r.act(DECIDE);
        await r.turn(false);
        await r.answer('/decision-secret', SECRET);
        assert.equal(posts(r).length, 0);
        assert.equal(r.owner.view(), undefined);
    });
});

// ── the press ───────────────────────────────────────────────────────────────

test('a press is one of the commands, as JSON, and nothing else', () => {
    const commands: FindingsCommand[] = [{ do: 'open' }, { do: 'open', lineage: LINEAGE_A, state: 'deferred' }, { do: 'fold' }, { do: 'read', id: 'f-000000000001' }, DECIDE];
    for (const command of commands) assert.deepEqual(parse_findings_command(JSON.stringify(command)), command);
    const { reason: _, ...unreasoned } = RESOLVED.act as { reason: string };
    const refused = [
        undefined,
        'open',
        '{',
        { do: 'fold' },
        ...[{ do: 'toggle' }, { do: 'open', lineage: '' }, { do: 'open', scope: 'run' }, { do: 'read', id: '../memory' }, { do: 'send', action: unreasoned }].map((one) => JSON.stringify(one)),
    ];
    for (const value of refused) assert.equal(parse_findings_command(value), null, JSON.stringify(value));
});
