import assert from 'node:assert/strict';
import { describe, test } from 'node:test';

import type { SettingsRequest, SettingsRequestLine } from '@tldrack/schemas/settings.ts';

import { build_rack_payload } from '../../src/engine/terminal/rack-view.ts';
import type { ShownRequest } from '../../src/agent-rack/settings-requests-client.ts';
import { card_words, first_ticks, request_card, type RequestCard } from '../../src/agent-rack/settings-requests-view.ts';

const HERE = 'a'.repeat(32);
const THERE = 'b'.repeat(32);

const line = (over: Partial<SettingsRequestLine> = {}): SettingsRequestLine => ({
    key: 'lamp',
    seen: false,
    asked: true,
    gone: false,
    now: false,
    title: 'Lamp',
    does: 'Lights the shelf.',
    cost: 'A little power.',
    marks: [],
    applies: 'now',
    pending: false,
    scope: 'bridge',
    client: null,
    device: null,
    outcome: null,
    note: null,
    ...over,
});
const opus = line({ key: 'opus', title: 'Opus', cost: 'A model call per turn, on your plan.', marks: ['spends', 'sends'] });
const mine = line({ key: 'browser.density', title: 'Density', seen: 'dense', now: 'dense', asked: 'compact', scope: 'browser', client: HERE });

function shown(lines: SettingsRequestLine[], over: Partial<SettingsRequest> = {}): ShownRequest {
    const request: SettingsRequest = {
        id: 'r1',
        session: 'vc-3',
        lineage: 'l1',
        reason: 'The shelf is dark.',
        state: 'open',
        created_at: 1,
        expires_at: 2,
        closed_at: null,
        lines,
        settled: false,
        restart_due: false,
        ...over,
    };
    return { request, pressing: null, problem: null };
}
/** The card as it first appears. */
const card_of = (request: ShownRequest, touched?: Map<string, boolean>): RequestCard =>
    request_card(request, HERE, first_ticks(request, HERE), touched);

describe('the session that asks', () => {
    const rows = [
        { session: 'billing', state: 'free', live: true, lineage: { id: 'l1' } },
        { session: 'vc-3', state: 'free', live: true, lineage: { id: 'l2' } },
        { session: 'a-shell', state: 'free', live: true },
    ];
    test('is marked by its lineage: a rename keeps the mark, and a session that took the name has none', () => {
        const { sessions } = build_rack_payload({ rows: rows as never, focused: null, reachable: true, max_sessions: 9, settings_asking: { l1: 'r1' } });
        assert.deepEqual(sessions.map(({ session, asks_settings }) => [session, asks_settings]), [['billing', 'r1'], ['vc-3', undefined], ['a-shell', undefined]]);
    });
});

describe('one change', () => {
    test('is one button that names it, with no tick', () => {
        const card = card_of(shown([line()]));
        assert.deepEqual([card.ticks, card.accept], [false, { label: 'Turn on Lamp', keys: ['lamp'] }]);
        assert.deepEqual([card.rows[0]!.from, card.rows[0]!.to], ['OFF', 'ON']);
        assert.equal(card.title, 'Asks to change 1 setting');
    });

    test('that carries a mark is still that one button: its name says what it does', () => {
        const card = card_of(shown([opus]));
        assert.deepEqual(card.accept, { label: 'Turn on Opus', keys: ['opus'] });
        assert.equal(card.rows[0]!.cost, opus.cost);
        assert.deepEqual(card.rows[0]!.chips.map((chip) => chip.label), ['SPENDS', 'SENDS OUT']);
    });

    test('of a value says the value', () => {
        assert.equal(card_of(shown([mine])).accept?.label, 'Set Density to compact');
        assert.equal(card_of(shown([line({ seen: true, now: true, asked: false })])).accept?.label, 'Turn off Lamp');
    });
});

describe('several changes', () => {
    test('have a tick each, and the marked ones start without', () => {
        const card = card_of(shown([line(), opus, mine]));
        assert.deepEqual(card.rows.map((row) => row.ticked), [true, false, true]);
        assert.deepEqual(card.accept, { label: 'Apply 2', keys: ['lamp', 'browser.density'] });
    });

    test('a tick by hand counts, both ways', () => {
        const card = card_of(shown([line(), opus]), new Map([['lamp', false], ['opus', true]]));
        assert.deepEqual(card.accept, { label: 'Apply 1', keys: ['opus'] });
    });

    test('a line may lose its tick while the card is open, and gains none', () => {
        const before = shown([line(), line({ key: 'fan', title: 'Fan', now: true })]);
        const first = first_ticks(before, HERE);
        const after = shown([line({ marks: ['acts'] }), line({ key: 'fan', title: 'Fan' })]);
        assert.deepEqual(request_card(before, HERE, first).accept?.keys, ['lamp']);
        assert.deepEqual(request_card(after, HERE, first).accept?.keys, []);
    });
});

describe('what cannot be accepted here says why', () => {
    const cases: [string, SettingsRequestLine, string, RegExp][] = [
        ['a value that moved', line({ now: true }), 'MOVED SINCE', /was OFF when asked and is ON now/],
        ['a setting that is gone', line({ gone: true, does: null, cost: null }), 'GONE', /not there any more/],
        ['a line of another browser', { ...mine, client: THERE, device: 'Safari on an iPhone' }, 'NOT HERE', /Safari on an iPhone/],
    ];
    for (const [name, blocked, label, text] of cases) {
        test(name, () => {
            const card = card_of(shown([line({ key: 'fan', title: 'Fan' }), blocked]), new Map([[blocked.key, true]]));
            const row = card.rows[1]!;
            assert.deepEqual([row.can, row.ticked, row.state?.label], [false, false, label]);
            assert.match(row.state!.text, text);
            assert.deepEqual(card.accept?.keys, ['fan']);
            assert.deepEqual(card_of(shown([blocked])).accept?.keys, [], 'alone, there is nothing to accept');
        });
    }
});

test('a restart and a browser of its own are marked beside the change', () => {
    const labels = card_of(shown([line({ applies: 'restart' }), mine])).rows.map((row) => row.chips.map((chip) => chip.label));
    assert.deepEqual(labels, [['RESTART'], ['THIS BROWSER']]);
});

describe('once it is over', () => {
    test('each row says how it went, and there is nothing left to accept', () => {
        const went = [
            line({ outcome: 'applied', now: true }),
            line({ key: 'b', applies: 'restart', pending: true, outcome: 'applied' }),
            line({ key: 'c', outcome: 'stale', note: 'it is on now' }),
            line({ key: 'd', outcome: 'failed', note: 'the file is read-only' }),
            line({ key: 'e', outcome: 'declined' }),
            line({ key: 'f', outcome: 'page' }),
            line({ key: 'g', outcome: 'unknown' }),
        ];
        const card = card_of(shown(went, { state: 'decided', restart_due: true }));
        assert.deepEqual(
            card.rows.map((row) => row.state?.label),
            ['APPLIED', 'WAITS FOR A RESTART', 'MOVED SINCE', 'FAILED', 'LEFT AS IT WAS', 'APPLYING…', 'NOT KNOWN']
        );
        assert.equal(card.rows[3]!.state?.text, 'the file is read-only');
        assert.deepEqual([card.over, card.accept, card.ticks, card.restart_due], [true, null, false, true]);
        assert.match(card_words(card), /Lamp: applied/);
    });

    test('a request that was replaced says that nothing changed', () => {
        const card = card_of(shown([line()], { state: 'replaced' }));
        assert.deepEqual([card.title, card.over, card.accept], ['Over, nothing changed · asked again', true, null]);
    });
});
