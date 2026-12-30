import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import { CHANGE_DOMAINS, type ChangeDomain } from '@tldrack/schemas/rack-events.ts';
import { create_change_tracker, parse_change_counts, watch_domain } from '../../src/engine/terminal/change-hints.ts';

/** Two lives of an invented bridge. */
const ONE = '0123456789abcdef';
const TWO = 'fedcba9876543210';

function tracker() {
    const dirty: ChangeDomain[] = [];
    const changes = create_change_tracker((domain) => dirty.push(domain));
    return {
        changes,
        hint: (domain: string, rev: number, epoch = ONE) => changes.hint({ domain, epoch, rev }),
        poll: (revs: Record<string, number>, epoch = ONE) => changes.counts({ epoch, revs }, false),
        frame: (revs: Record<string, number>, epoch = ONE) => changes.counts({ epoch, revs }, true),
        /** What is to be read since the last look. */
        took: () => dirty.splice(0),
    };
}

describe('a hint', () => {
    test('names one domain to read, and a repeated one names nothing', () => {
        const t = tracker();
        t.hint('plans', 1);
        assert.deepEqual(t.took(), ['plans']);
        t.hint('plans', 1);
        assert.deepEqual(t.took(), []);
        t.hint('lead', 1);
        assert.deepEqual(t.took(), ['lead'], 'each domain counts for itself');
    });

    test('that a later one overtook names nothing: the read of the later one saw its change too', () => {
        const t = tracker();
        t.hint('plans', 3);
        t.hint('plans', 2);
        assert.deepEqual(t.took(), ['plans']);
    });

    test('that skips some is one read, not one for each that was lost', () => {
        const t = tracker();
        t.hint('plans', 1);
        t.hint('plans', 9);
        assert.deepEqual(t.took(), ['plans', 'plans']);
    });

    test('of a domain, a shape or a rev this page does not know is ignored, and a key it does not know is not', () => {
        const t = tracker();
        for (const bad of [null, 'plans', [], {}, { domain: 'plans' }, { domain: 'plans', epoch: ONE, rev: 0 }, { domain: 'plans', epoch: 'x', rev: 1 }]) {
            t.changes.hint(bad);
        }
        t.hint('tides', 1);
        t.hint('constructor', 1);
        t.hint('plans', 1.5);
        assert.deepEqual(t.took(), []);
        t.changes.hint({ domain: 'plans', epoch: ONE, rev: 1, why: 'a newer bridge says more' });
        assert.deepEqual(t.took(), ['plans']);
    });
});

describe('a hint that was lost', () => {
    test('is found by the next poll, though it was the last one and nothing follows it', () => {
        const t = tracker();
        t.poll({ plans: 0 });
        t.hint('plans', 1);
        t.took();
        t.poll({ plans: 1 });
        assert.deepEqual(t.took(), [], 'it was heard');
        t.poll({ plans: 2 });
        assert.deepEqual(t.took(), ['plans'], 'rev 2 was not');
        t.poll({ plans: 2 });
        assert.deepEqual(t.took(), []);
    });

    test('and turns up late, after the poll found it, is no second read', () => {
        const t = tracker();
        t.poll({ plans: 4 });
        t.took();
        t.hint('plans', 4);
        assert.deepEqual(t.took(), []);
    });

    test('is not un-found by an older poll that arrives after it', () => {
        const t = tracker();
        t.hint('plans', 5);
        t.took();
        t.poll({ plans: 4 });
        t.poll({ plans: 5 });
        assert.deepEqual(t.took(), []);
    });
});

describe('the first counts a page hears', () => {
    test('are a read for what already changed, since its own first read may be older, and none for what never did', () => {
        const t = tracker();
        t.frame({ plans: 7, lead: 0 });
        assert.deepEqual(t.took(), ['plans']);
    });
});

describe('a stream that comes back', () => {
    test('reads what moved, and what no count vouches for', () => {
        const t = tracker();
        t.frame({ plans: 2, lead: 3 });
        t.took();
        t.changes.stream_lost();
        t.frame({ plans: 2, lead: 4 });
        assert.deepEqual(t.took(), ['lead', 'worktree', 'playbooks'], 'the count of plans stood still: nothing was missed');
        t.frame({ plans: 2, lead: 4 });
        assert.deepEqual(t.took(), [], 'once');
    });

    test('is not a poll: while the stream is down the polls do not use its catch-up up', () => {
        const t = tracker();
        t.poll({});
        t.changes.stream_lost();
        t.poll({});
        assert.deepEqual(t.took(), []);
        t.frame({});
        assert.deepEqual(t.took(), [...CHANGE_DOMAINS]);
    });
});

describe('a bridge that restarted', () => {
    for (const how of ['hint', 'poll', 'frame'] as const) {
        test(`is a read of everything, first heard by a ${how}: its counts begin again below the old ones`, () => {
            const t = tracker();
            t.poll({ plans: 40 });
            t.took();
            if (how === 'hint') t.hint('plans', 1, TWO);
            else t[how]({ plans: 1 }, TWO);
            assert.deepEqual(t.took(), [...CHANGE_DOMAINS]);
            t.hint('plans', 2, TWO);
            assert.deepEqual(t.took(), ['plans'], 'rev 2 of this life is news, whatever the last one counted to');
        });
    }

    test('loses nothing when an answer of the old one arrives after the new one spoke', () => {
        const t = tracker();
        t.poll({ plans: 40 });
        t.hint('plans', 1, TWO);
        t.poll({ plans: 40 });
        t.took();
        t.hint('plans', 2, TWO);
        assert.ok(t.took().includes('plans'));
    });
});

describe('a bridge of another version', () => {
    test('that sends no counts and no hints names nothing until its stream comes back', () => {
        const t = tracker();
        t.changes.counts(null, true);
        t.changes.counts(null, false);
        assert.deepEqual(t.took(), []);
        t.changes.stream_lost();
        t.changes.counts(null, true);
        assert.deepEqual(t.took(), [...CHANGE_DOMAINS]);
    });

    test('that replaced one with hints is a restart, and so is the way back up', () => {
        const t = tracker();
        t.frame({ plans: 3 });
        t.took();
        t.changes.stream_lost();
        t.changes.counts(null, true);
        assert.deepEqual(t.took(), [...CHANGE_DOMAINS]);
        t.changes.stream_lost();
        t.frame({ plans: 0 }, TWO);
        assert.deepEqual(t.took(), [...CHANGE_DOMAINS], 'a count of 0 says nothing of the life before it');
        t.changes.stream_lost();
        t.frame({ plans: 0 }, TWO);
        assert.deepEqual(t.took(), ['lead', 'worktree', 'playbooks'], 'the second time it vouches for plans');
    });

    test('that counts a domain this page does not know is still read for the ones it does', () => {
        const t = tracker();
        assert.deepEqual(parse_change_counts({ epoch: ONE, revs: { tides: 9, plans: 1 }, more: true }), { epoch: ONE, revs: { tides: 9, plans: 1 } });
        t.frame({ tides: 9, plans: 1 });
        assert.deepEqual(t.took(), ['plans']);
    });

    test('whose counts are not counts is one that sends none', () => {
        for (const bad of [undefined, null, [], {}, { epoch: ONE }, { epoch: ONE, revs: { plans: -1 } }, { epoch: 7, revs: {} }]) {
            assert.equal(parse_change_counts(bad), null, JSON.stringify(bad));
        }
    });
});

test('a domain is vouched for by the last counts alone', () => {
    const t = tracker();
    const vouched = () => CHANGE_DOMAINS.filter((domain) => t.changes.vouches(domain));
    t.hint('lead', 3);
    assert.deepEqual(vouched(), [], 'a hint promises nothing about the next one');
    t.poll({ plans: 0 });
    assert.deepEqual(vouched(), ['plans'], 'also before its first change');
    t.changes.stream_lost();
    assert.deepEqual(vouched(), ['plans'], 'the polls still count');
    t.hint('plans', 1, TWO);
    assert.deepEqual(vouched(), [], 'another life has not counted yet');
    t.frame({ plans: 1, lead: 0 }, TWO);
    assert.deepEqual(vouched(), ['plans', 'lead']);
    t.changes.counts(null, false);
    assert.deepEqual(vouched(), []);
});

describe('a page that watches one domain', () => {
    function stream() {
        const on = new Map<string, (event: { data: string }) => void>();
        const seen = { told: 0, closed: 0 };
        const fake = { addEventListener: (name: string, does: never) => void on.set(name, does), close: () => void (seen.closed += 1) };
        const close = watch_domain(fake as unknown as EventSource, 'playbooks', () => void (seen.told += 1));
        const frame = (name: string, data: unknown = {}) => on.get(name)?.({ data: typeof data === 'string' ? data : JSON.stringify(data) });
        const took = () => [seen.told, (seen.told = 0)][0];
        return { frame, took, close, seen };
    }

    test('is told of each change of it, and of no frame of the rack', () => {
        const s = stream();
        s.frame('changed', { domain: 'playbooks', epoch: ONE, rev: 1 });
        assert.equal(s.took(), 1);
        for (let i = 0; i < 50; i += 1) s.frame('snapshot', { sessions: [] });
        s.frame('changed', { domain: 'plans', epoch: ONE, rev: 1 });
        s.frame('changed', { domain: 'playbooks', epoch: ONE, rev: 1 });
        s.frame('changed', 'not json');
        assert.equal(s.took(), 0);
    });

    test('is told when the stream opens and comes back, and hears a bridge that restarted', () => {
        const s = stream();
        s.frame('open');
        assert.equal(s.took(), 1);
        s.frame('changed', { domain: 'playbooks', epoch: ONE, rev: 7 });
        s.took();
        s.frame('open');
        s.frame('changed', { domain: 'playbooks', epoch: TWO, rev: 1 });
        assert.ok(s.took()! >= 2, 'a lower count of another life is news');
        s.close();
        assert.equal(s.seen.closed, 1);
    });
});
