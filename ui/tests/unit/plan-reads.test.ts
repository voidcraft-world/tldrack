/**
 * What a page reads of the plans, against the bridge's own answers (`answers` in the plan fixture, which
 * `bridge/tests/test_plans.py` holds the bridge to), and against an older bridge, which sends every plan whole.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, test } from 'node:test';

import { create_plans_poller } from '../../src/agent-rack/plan-client.ts';
import {
    create_plans_reader,
    fetch_plan_detail,
    fetch_plan_list,
    parse_plan_detail,
    parse_plan_list,
    parse_plans_state,
} from '../../src/agent-rack/plan-reads.ts';
import type { PlansState, SyncedPlan } from '@tldrack/schemas/plan.ts';

const { base, answers } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8'));
const PLAN: SyncedPlan = { ...answers.detail.plan, plan: base };
const DETAIL = { ...answers.detail, plan: PLAN };
const { key: KEY } = PLAN;
const GONE = answers.detail_missing.key as string;
const base_url = (path: string): string => `http://bridge${path}`;

/** A bridge that answers with `answer(path)`; what it was asked is in `asked`. */
function bridge(answer: (path: string) => unknown) {
    const asked: string[] = [];
    const fetch_impl = async (input: Parameters<typeof fetch>[0]): Promise<Response> => {
        const url = new URL(String(input));
        asked.push(url.pathname + url.search);
        const body = await answer(url.pathname + url.search);
        return body instanceof Response ? body : Response.json(body);
    };
    return { asked, fetch_impl };
}

describe('the light list', () => {
    test('is read whole, and unchanged when the bridge says so', async () => {
        const { asked, fetch_impl } = bridge((path) => (path.includes('known') ? answers.list_unchanged : answers.list));
        const read = await fetch_plan_list(base_url, null, fetch_impl);
        assert.deepEqual(read, { kind: 'list', revision: 'r-list', plans: answers.list.plans });
        assert.deepEqual(await fetch_plan_list(base_url, 'r-list', fetch_impl), { kind: 'unchanged' });
        assert.deepEqual(asked, ['/plans?list=1', '/plans?list=1&known=r-list']);
    });

    test('an older bridge sends every plan whole: the same rows, with the plans beside them', () => {
        const read = parse_plan_list({ plans: [PLAN] });
        assert.ok(read?.kind === 'full');
        assert.deepEqual(read.plans, [{ ...answers.list.plans[0], revision: null }]);
        assert.deepEqual(read.state, { plans: [PLAN] });
        const { directory: _directory, completed_at: _completed_at, ...older } = PLAN;
        const oldest = parse_plan_list({ plans: [older] });
        assert.ok(oldest?.kind === 'full');
        // Not said is not null: no MARK COMPLETE is drawn on a bridge that keeps no mark.
        assert.equal('completed_at' in oldest.plans[0]! || 'directory' in oldest.plans[0]!, false);
    });

    test('a row this page cannot read is dropped alone', () => {
        const row = answers.list.plans[0];
        const read = parse_plan_list({ ...answers.list, plans: [{ ...row, key: 'nope' }, 7, row, { ...row, title: '' }] });
        assert.ok(read?.kind === 'list');
        assert.deepEqual(read.plans, [row]);
    });

    test('what is not an answer to the question is no list', () => {
        for (const body of [
            null, 7, [], {}, { plans: 'x' },
            { ...answers.list, plans: undefined },
            { ...answers.list, revision: undefined },
            { ...answers.list, format: 'tldrack-plan-list/2' },
            DETAIL,
            answers.detail_unchanged,
        ]) assert.equal(parse_plan_list(body, 'r-row'), null, JSON.stringify(body)?.slice(0, 80));
        // Unchanged since another revision, or since none: the caller holds nothing that this is about.
        assert.equal(parse_plan_list(answers.list_unchanged, 'r-older'), null);
        assert.equal(parse_plan_list(answers.list_unchanged), null);
    });

    test('a list is never read as plans', () => {
        assert.equal(parse_plans_state(answers.list), null);
    });
});

describe('one plan', () => {
    test('is read, is unchanged, and is gone', async () => {
        const { asked, fetch_impl } = bridge((path) =>
            path.includes(GONE) ? answers.detail_missing : path.includes('known') ? answers.detail_unchanged : DETAIL,
        );
        assert.deepEqual(await fetch_plan_detail(base_url, KEY, null, fetch_impl), { kind: 'plan', revision: 'r-row', plan: PLAN });
        assert.deepEqual(await fetch_plan_detail(base_url, KEY, 'r-row', fetch_impl), { kind: 'unchanged' });
        assert.deepEqual(await fetch_plan_detail(base_url, GONE, 'r-row', fetch_impl), { kind: 'gone' });
        assert.deepEqual(asked, [`/plans?key=${KEY}`, `/plans?key=${KEY}&known=r-row`, `/plans?key=${GONE}&known=r-row`]);
    });

    test('a push between the list and this read shows as another revision', () => {
        const read = parse_plan_detail({ ...DETAIL, revision: 'r-newer' }, KEY, 'r-row');
        assert.ok(read?.kind === 'plan');
        assert.equal(read.revision, 'r-newer');
    });

    test('an older bridge: the plan out of all of them, or gone', () => {
        assert.deepEqual(parse_plan_detail({ plans: [PLAN] }, KEY), { kind: 'plan', revision: null, plan: PLAN });
        assert.deepEqual(parse_plan_detail({ plans: [PLAN] }, GONE), { kind: 'gone' });
    });

    test('a plan that cannot be read, or another one, is no answer and never gone', () => {
        const broken = { ...PLAN, plan: { ...PLAN.plan, format: 'tldrack-plan/9' } };
        for (const body of [
            { ...DETAIL, plan: broken },
            { plans: [broken] },
            { ...DETAIL, key: GONE },
            { ...DETAIL, plan: { ...PLAN, key: GONE } },
            { ...DETAIL, revision: null },
            answers.list,
            {},
        ]) assert.equal(parse_plan_detail(body, KEY), null);
        assert.equal(parse_plan_detail(answers.detail_unchanged, KEY, 'r-older'), null);
    });

    test('a bridge that is down or refuses is null, never gone', async () => {
        const { fetch_impl } = bridge(() => new Response(null, { status: 404 }));
        assert.equal(await fetch_plan_detail(base_url, KEY, null, fetch_impl), null);
        assert.equal(await fetch_plan_list(base_url, null, fetch_impl), null);
        assert.equal(await fetch_plan_detail(base_url, KEY, null, () => Promise.reject(new Error('down'))), null);
    });
});

/** A bridge with one plan whose title a test sets: each title is a revision. */
function titled() {
    const now = { title: 'one', down: false, old: false };
    const served = bridge((path) => {
        if (now.down) return new Response(null, { status: 503 });
        const revision = `r-${now.title}`;
        if (!now.old && path === `/plans?known=${revision}`) return { revision, unchanged: true };
        return { plans: [{ ...PLAN, plan: { ...base, title: now.title } }], ...(now.old ? {} : { revision }) };
    });
    return { now, ...served };
}
const title_of = (state: PlansState | null): string | undefined => state?.plans[0]?.plan.title;

describe('every plan, whole', () => {
    test('while nothing moves the same object comes back, and a change is read on the next ask', async () => {
        const { now, asked, fetch_impl } = titled();
        const read = create_plans_reader(base_url);
        const first = await read(fetch_impl);
        assert.equal(await read(fetch_impl), first);
        now.title = 'two';
        assert.equal(title_of(await read(fetch_impl)), 'two');
        assert.deepEqual(asked, ['/plans', '/plans?known=r-one', '/plans?known=r-one']);
    });

    test('a bridge that was away gives the same plans back, and an older one is asked plainly each time', async () => {
        const { now, asked, fetch_impl } = titled();
        const read = create_plans_reader(base_url);
        const first = await read(fetch_impl);
        now.down = true;
        assert.equal(await read(fetch_impl), null);
        now.down = false;
        assert.equal(await read(fetch_impl), first);
        now.old = true;
        assert.equal(title_of(await read(fetch_impl)), 'one');
        assert.equal(title_of(await read(fetch_impl)), 'one');
        assert.deepEqual(asked.slice(-2), ['/plans?known=r-one', '/plans']);
    });

    test('an answer that is overtaken by a newer one does not bring the old plans back', async () => {
        const waiting: ((body: unknown) => void)[] = [];
        const { fetch_impl } = bridge(() => new Promise((resolve) => waiting.push(resolve)));
        const body = (title: string) => ({ revision: `r-${title}`, plans: [{ ...PLAN, plan: { ...base, title } }] });
        const settle = async (at: number, answer: unknown) => {
            while (waiting.length <= at) await new Promise((resolve) => setImmediate(resolve));
            waiting[at]!(answer);
        };
        const read = create_plans_reader(base_url);
        const first = read(fetch_impl);
        await settle(0, body('one'));
        await first;
        const slow = read(fetch_impl);
        const quick = read(fetch_impl);
        await settle(2, body('two'));
        assert.equal(title_of(await quick), 'two');
        await settle(1, { revision: 'r-one', unchanged: true });
        assert.equal(title_of(await slow), 'two');
    });

    test('the rack repaints for a change, for a bridge that went away and for one that came back, and for nothing else', async () => {
        const { now, fetch_impl } = titled();
        let painted = 0;
        const poller = create_plans_poller({ base_url, fetch_impl, on_change: () => (painted += 1), wanted: () => true });
        const paints = async (): Promise<number> => {
            const before = painted;
            await poller.tick();
            return painted - before;
        };
        assert.deepEqual([await paints(), await paints()], [1, 0]);
        now.title = 'two';
        assert.deepEqual([await paints(), title_of(poller.state())], [1, 'two']);
        now.down = true;
        assert.deepEqual([await paints(), await paints(), poller.state()], [1, 0, null]);
        now.down = false;
        assert.deepEqual([await paints(), title_of(poller.state())], [1, 'two']);
    });
});
