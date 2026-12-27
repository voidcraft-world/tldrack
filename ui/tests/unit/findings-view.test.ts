/**
 * What the FINDINGS section says (`findings-view.ts`), and the transport the page runs carrying it: a folded section
 * asks for counts alone, a press reaches the owner, and closing the session a finding came from changes nothing in it.
 * The drawn section is `tests/components/findings.spec.ts`; when the client asks is `findings-client.test.ts`.
 */
import { describe, mock, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { FINDING_NOTE_MAX_BYTES, type FindingDetailReply, type FindingPageReply } from '@tldrack/schemas/findings.ts';

import type { FindingsCommand } from '../../src/agent-rack/findings-client.ts';
import {
    count_text,
    decisions_for,
    entry_text,
    link_href,
    make_decision,
    make_fix,
    outcome_text,
    progress_text,
    source_summary,
    state_count,
} from '../../src/agent-rack/findings-view.ts';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';
import { build_rack_payload } from '../../src/engine/terminal/rack-view.ts';

const { steps, problems } = JSON.parse(
    readFileSync(new URL('../../../schemas/tests/fixtures/findings-exchange.json', import.meta.url), 'utf8'),
) as { steps: { read?: string; reply: unknown }[]; problems: { steps: { reply: Partial<FindingDetailReply> }[] } };
const read = <T>(query: string): T => steps.find((step) => step.read === query)!.reply as T;
const PAGE = read<FindingPageReply>('limit=2');
const DETAIL = read<FindingDetailReply>('id=f-000000000001');
const ID = DETAIL.finding!.id;
const FOUR = { done: 4, total: 4, current: null, title: 'Rename' };
const COUNTS = { open: 2, deferred: 0, resolved: 1, dismissed: 0 };

describe('what the section says', () => {
    test('finished work and its open findings are two numbers, and neither is guessed', () => {
        assert.equal(source_summary(FOUR, { status: 'ready', counts: COUNTS }), '4 of 4 done · 2 findings open');
        assert.equal(source_summary(null, { status: 'ready', counts: { ...COUNTS, open: 1, deferred: 3 } }), 'steps unknown · 1 finding open · 3 deferred');
        assert.equal(source_summary(FOUR, undefined), '4 of 4 done · findings counting…');
        assert.equal(progress_text(undefined), 'steps unknown');
    });

    test('only a ready count holds a digit', () => {
        for (const count of [{ status: 'loading' }, { status: 'missing' }, { status: 'failed', error: '0' }] as const) {
            assert.doesNotMatch(count_text(count), /\d/);
            assert.equal(state_count(count, 'open'), '');
        }
        assert.equal(count_text({ status: 'ready', counts: { ...COUNTS, open: 0 } }), '0 open');
    });

    test('a decision applies to its states and needs words within the bound', () => {
        assert.deepEqual(decisions_for('open'), ['defer', 'resolve', 'dismiss']);
        assert.deepEqual(decisions_for('dismissed'), ['reopen']);
        assert.equal(make_decision(ID, 1, 'resolve', ' \n').ok, false);
        assert.equal(make_decision(ID, 1, 'resolve', 'x'.repeat(FINDING_NOTE_MAX_BYTES + 1)).ok, false);
        assert.deepEqual(make_decision(ID, 2, 'defer', ' Later. '), {
            ok: true,
            action: { action: 'defer', id: ID, if_rev: 2, reason: 'Later.' },
        });
    });

    test('a fix is an https link or a whole commit, and only the link is an address', () => {
        assert.equal(make_fix(ID, 1, 'b'.repeat(40)).ok, true);
        assert.equal(make_fix(ID, 1, ' https://example.com/pull/7 ').ok, true);
        for (const ref of ['', 'javascript:alert(1)', 'http://example.com', 'abc123']) assert.equal(make_fix(ID, 1, ref).ok, false);
        assert.equal(link_href('b'.repeat(40)), null);
        assert.equal(link_href('https://example.com/a'), 'https://example.com/a');
        assert.equal(link_href(undefined), null);
    });

    test('an outcome is said only on its own finding, and history names each step', () => {
        const head = { action: 'resolve', target: ID, rev: 1 } as const;
        assert.equal(outcome_text({ ...head, status: 'done', id: ID, state: 'resolved' }, { id: ID }), 'Recorded: Resolved.');
        assert.equal(outcome_text({ ...head, status: 'done', id: ID, state: 'resolved' }, { id: 'f-ffffffffffff' }), null);
        assert.match(outcome_text({ ...head, status: 'refused', error: 'the store is full' }, { id: ID })!, /Not recorded: the store is full/);
        assert.match(outcome_text({ ...head, status: 'unknown', error: 'no answer' }, { id: ID })!, /Not confirmed/);
        for (const entry of DETAIL.history) assert.ok(entry_text(entry));
        for (const { reply } of problems.steps) for (const entry of reply.history ?? []) assert.ok(entry_text(entry), entry.kind);
    });
});

test('the payload carries the section as given, and a host from before it carries none', () => {
    const base = { rows: [], focused: null, reachable: true, max_sessions: 10, attached: true };
    const findings = { count: { status: 'loading' }, list: null, outcome: null } as const;
    assert.deepEqual(build_rack_payload({ ...base, findings }).findings, findings);
    assert.equal('findings' in build_rack_payload(base), false);
});

// ── the transport the page runs ─────────────────────────────────────────────

const BRIDGE = 'http://findings-rack.test:7682';

async function settle(): Promise<void> {
    for (let i = 0; i < 20; i++) await new Promise((resolve) => setImmediate(resolve));
}

/** The page's transport over a bridge with the switch `on`, whose one session is live until `close()`. */
async function with_rack(
    on: boolean,
    body: (rack: {
        log: string[];
        act: (command: FindingsCommand) => Promise<void>;
        last: () => RackPayload;
        close: () => Promise<void>;
    }) => Promise<void>,
): Promise<void> {
    const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch };
    const target = { addEventListener: () => {}, removeEventListener: () => {} };
    Object.assign(globalThis, { document: { ...target, hidden: false, visibilityState: 'visible' }, window: { ...target } });
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: 1_797_000_600_000 });
    const log: string[] = [];
    let live = true;
    globalThis.fetch = (async (input: RequestInfo | URL) => {
        const url = new URL(String(input));
        log.push(url.pathname + url.search);
        const json = (reply: unknown) => new Response(JSON.stringify(reply), { status: 200 });
        const row = { session: 'vc-1', state: 'idle', plan: FOUR, lineage: { id: DETAIL.finding!.source.lineage } };
        if (url.pathname === '/snapshot') return json({ sessions: live ? [row] : [] });
        if (url.pathname === '/features') return json({ features: [{ key: 'shared_memory', on }], error: null });
        if (url.pathname === '/findings/counts') return json(COUNTS);
        if (url.pathname === '/findings') return json(url.searchParams.has('id') ? { ...DETAIL, progress: FOUR } : PAGE);
        return new Response('{}', { status: 404 });
    }) as typeof fetch;
    const transport = create_http_transport({ ttyd_origin: 'http://findings-rack.test:7681', bridge_origin: BRIDGE });
    let last: RackPayload | null = null;
    transport.subscribe((payload) => {
        last = payload;
    });
    const run_for = async (seconds: number): Promise<void> => {
        for (let i = 0; i < seconds; i++) {
            mock.timers.tick(1000);
            await settle();
        }
    };
    try {
        await settle();
        await run_for(20);
        await body({
            log,
            act: async (command) => {
                transport.send('findings', undefined, JSON.stringify(command));
                await settle();
            },
            last: () => {
                assert.ok(last);
                return last;
            },
            close: async () => {
                live = false;
                await run_for(20);
            },
        });
    } finally {
        transport.dispose();
        mock.timers.reset();
        Object.assign(globalThis, saved);
    }
}
const findings_reads = (log: string[]): string[] => log.filter((path) => path.startsWith('/findings'));

describe('the rack transport and FINDINGS', () => {
    test('switched off: no section and no request, even when asked to open', async () => {
        await with_rack(false, async ({ log, act, last }) => {
            await act({ do: 'open', state: 'open' });
            assert.equal(last().findings, undefined);
            assert.deepEqual(findings_reads(log), []);
        });
    });

    test('folded it counts and holds no text; open it reads, and closing the session changes nothing it shows', async () => {
        await with_rack(true, async ({ log, act, last, close }) => {
            assert.deepEqual(last().findings, { count: { status: 'ready', counts: COUNTS }, list: null, outcome: null });
            assert.ok(findings_reads(log).every((path) => path === '/findings/counts'));
            assert.ok(!JSON.stringify(last()).includes(PAGE.findings[0]!.description));

            await act({ do: 'open' });
            await act({ do: 'read', id: ID });
            const before = last().findings;
            assert.equal(before?.list?.findings.length, PAGE.findings.length);
            assert.deepEqual(before?.list?.detail?.progress, FOUR);
            const row = last().sessions[0];
            assert.ok(row, 'the session has a row while it is live');

            await close();
            assert.equal(last().sessions.filter((session) => session.live).length, 0);
            assert.deepEqual(last().findings, before);
            await act({ do: 'fold' });
            assert.equal(last().findings?.list, null);
        });
    });
});
