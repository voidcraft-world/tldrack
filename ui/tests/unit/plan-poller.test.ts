/**
 * The plans the rack holds (`plan-poller.ts`): a light row for each and the opened one whole, against a bridge whose answers a test
 * can hold back. The bridge's own answers: `plan-reads.test.ts`.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, test } from 'node:test';

import { in_part, create_plans_poller, type RackPlans } from '../../src/agent-rack/plan-poller.ts';
import { create_plugin_poller } from '../../src/agent-rack/plugin-poller.ts';
import type { SyncedPlan } from '@tldrack/schemas/plan.ts';

const { base, answers } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8'));
const [A, B] = ['aaaaaaaaaaaaaaaa', 'bbbbbbbbbbbbbbbb'];

/** Every request in flight answers: `setImmediate` runs after them. */
async function settle(): Promise<void> {
    for (let turn = 0; turn < 8; turn += 1) await new Promise((resolve) => setImmediate(resolve));
}

/** A bridge that mirrors A and B, and a rack on it that opens one of them. */
function rack() {
    const mirror = new Map([A, B].map((key) => [key, { title: `${key[0]}1`, followers: [] as string[], rev: 1 }]));
    const now = { opened: null as string | null, hidden: false, down: false, old: false, bodies_down: false, life: 1 };
    const asked: string[] = [];
    /** While this is a list, an answer for one plan waits in it, made as it was when it was asked for. */
    let waiting: (() => void)[] | null = null;
    const whole = (key: string): SyncedPlan => {
        const { title, followers } = mirror.get(key)!;
        return { ...answers.detail.plan, key, followers, plan: { ...base, title } };
    };
    const revision = (key: string): string => `r-${now.life}-${key[0]}-${mirror.get(key)!.rev}`;
    const answer = (query: URLSearchParams): unknown => {
        const keys = [...mirror.keys()];
        if (now.old) return { plans: keys.map(whole) };
        const [key, known] = [query.get('key'), query.get('known')];
        if (key) {
            if (!mirror.has(key)) return { ...answers.detail_missing, key };
            const told = { format: answers.detail.format, key, revision: revision(key) };
            return known === told.revision ? { ...told, unchanged: true } : { ...told, plan: whole(key) };
        }
        const told = { format: answers.list.format, revision: `${now.life};${keys.map(revision).join()}` };
        if (known === told.revision) return { ...told, unchanged: true };
        const row = answers.list.plans[0];
        return { ...told, plans: keys.map((each) => ({ ...row, key: each, revision: revision(each), ...mirror.get(each)! })) };
    };
    const fetch_impl = async (input: Parameters<typeof fetch>[0]): Promise<Response> => {
        const { searchParams } = new URL(String(input));
        const key = searchParams.get('key');
        asked.push(key ? `${key[0]}${searchParams.has('known') ? '?' : ''}` : 'list');
        if (now.down || (key && now.bodies_down)) return new Response(null, { status: 503 });
        const body = answer(searchParams);
        if (key && waiting) await new Promise<void>((resolve) => waiting!.push(resolve));
        return Response.json(body);
    };
    let painted = 0;
    const poller = create_plans_poller({
        base_url: (path) => `http://bridge${path}`,
        fetch_impl,
        on_change: () => (painted += 1),
        wanted: () => !now.hidden,
        opened: ({ plans }) => plans.find(({ key }) => key === now.opened)?.key ?? null,
    });
    const said = (plans: RackPlans | null): string | null => {
        if (!plans) return null;
        if (!in_part(plans)) return `whole ${plans.plans.length}`;
        return plans.opened?.plan.title ?? (plans.opened_failed ? 'failed' : 'unread');
    };
    return {
        now,
        mirror,
        poller,
        /** What was asked since the last time this was read. */
        asked: () => asked.splice(0),
        /** The title of the body the card has, or why it has none. */
        card: () => said(poller.state()),
        push: (key: string, change: { title?: string; followers?: string[] } = {}) => {
            const row = mirror.get(key)!;
            mirror.set(key, { ...row, ...change, rev: row.rev + 1 });
        },
        /** Another row is opened: what the rack does as it draws. */
        open: (key: string | null) => {
            now.opened = key;
            poller.look();
        },
        paints: async (act: () => unknown): Promise<number> => {
            const before = painted;
            await act();
            await settle();
            return painted - before;
        },
        hold: () => (waiting = []),
        /** Let the held answer number `at` go, or every one from now on. */
        release: async (at?: number) => {
            const held = waiting!;
            if (at === undefined) {
                waiting = null;
                for (const go of held) go();
            } else held[at]!();
            await settle();
        },
    };
}

describe('the opened plan, and no other', () => {
    test('a closed plan is never asked for, and the opened one once', async () => {
        const { poller, open, card, asked, paints, push } = rack();
        assert.equal(await paints(() => poller.tick()), 1);
        assert.deepEqual(asked(), ['list']);
        assert.equal(await paints(() => open(A)), 1, 'the body that lands is drawn');
        assert.equal(card(), 'a1');
        assert.equal(await paints(async () => { await poller.tick(); open(A); await poller.tick(); }), 0);
        push(B, { title: 'b2' });
        assert.equal(await paints(() => poller.tick()), 0, 'a plan nobody opened moved: no repaint');
        assert.deepEqual(asked(), ['a', 'list', 'list', 'list']);
        await paints(() => open(B));
        assert.equal(card(), 'b2');
    });

    test('A, B, A while the bodies are slow: only the opened plan is ever shown, and A is asked for once', async () => {
        const { poller, open, card, asked, hold, release } = rack();
        await poller.tick();
        hold();
        open(A);
        assert.equal(card(), 'unread');
        open(B);
        open(A);
        await settle();
        assert.deepEqual(asked(), ['list', 'a', 'b']);
        await release(1);
        assert.equal(card(), 'unread', 'the body of B came to a rack that shows A');
        await release(0);
        assert.equal(card(), 'a1');
    });

    test('one body is kept: back on A it is read again, and until then the card has no steps of B', async () => {
        const { poller, open, card, asked } = rack();
        await poller.tick();
        for (const key of [A, B]) {
            open(key);
            await settle();
        }
        open(A);
        assert.equal(card(), 'unread');
        await settle();
        assert.equal(card(), 'a1');
        assert.deepEqual(asked(), ['list', 'a', 'b', 'a']);
        open(null);
        assert.equal(card(), 'unread');
        await settle();
        assert.deepEqual(asked(), []);
    });
});

describe('a plan that moves', () => {
    test('is one repaint, and the revision before it stays until the new one is here', async () => {
        const { poller, open, card, asked, paints, push, hold, release } = rack();
        await poller.tick();
        await paints(() => open(A));
        push(A, { title: 'a2' });
        hold();
        const polled = poller.tick();
        await settle();
        assert.equal(card(), 'a1');
        assert.equal(await paints(() => release()), 1);
        await polled;
        assert.equal(card(), 'a2');
        assert.deepEqual(asked(), ['list', 'a', 'list', 'a?']);
    });

    test('a slow answer about an older revision is thrown away', async () => {
        const { poller, open, card, push, hold, release } = rack();
        await poller.tick();
        hold();
        open(A); // answers a1
        push(A, { title: 'a2' });
        const polled = poller.tick(); // the list says A moved: answers a2
        await settle();
        await release(1);
        assert.equal(card(), 'a2');
        await release(0);
        await polled;
        assert.equal(card(), 'a2');
    });

    test('a push between the list and the body: the list catches up without a second read', async () => {
        const { poller, open, card, asked, push } = rack();
        await poller.tick();
        push(A, { title: 'a2' });
        open(A);
        await settle();
        assert.equal(card(), 'a2');
        await poller.tick();
        await poller.tick();
        assert.deepEqual(asked(), ['list', 'a', 'list', 'list']);
    });

    test('who follows a closed plan shows on the rows, so it is a repaint', async () => {
        const { poller, paints, push } = rack();
        await poller.tick();
        push(B, { followers: ['l-1', 'l-2'] });
        assert.equal(await paints(() => poller.tick()), 1);
        push(B, { followers: ['l-2', 'l-1'] });
        assert.equal(await paints(() => poller.tick()), 0);
    });

    test('forgotten: gone from the list, or since the list was read', async () => {
        const { poller, open, mirror, asked } = rack();
        const rows = (): number => poller.state()!.plans.length;
        await poller.tick();
        open(A);
        await settle();
        mirror.delete(A);
        await poller.tick();
        assert.deepEqual([rows(), (poller.state() as { opened: unknown }).opened], [1, null]);
        mirror.delete(B);
        open(B);
        await settle();
        assert.equal(rows(), 0);
        await poller.tick();
        assert.deepEqual(asked(), ['list', 'a', 'list', 'b', 'list']);
    });
});

describe('a bridge that is away, old, or new again', () => {
    test('away: no plans, and what was held is there again without a read', async () => {
        const { now, poller, open, card, asked, paints } = rack();
        await poller.tick();
        await paints(() => open(A));
        now.down = true;
        assert.deepEqual([await paints(() => poller.tick()), await paints(() => poller.tick()), card()], [1, 0, null]);
        poller.look();
        now.down = false;
        asked();
        assert.deepEqual([await paints(() => poller.tick()), card()], [1, 'a1']);
        assert.deepEqual(asked(), ['list']);
    });

    test('restarted: every revision is another one, and the opened body is read once', async () => {
        const { now, poller, open, card, asked, paints } = rack();
        await poller.tick();
        await paints(() => open(A));
        now.life = 2;
        await poller.tick();
        await poller.tick();
        assert.equal(card(), 'a1');
        assert.deepEqual(asked(), ['list', 'a', 'list', 'a?', 'list']);
    });

    test('a body that does not come is said, goes with its old revision, and is asked for by the next poll only', async () => {
        const { now, poller, open, card, asked, paints, push } = rack();
        await poller.tick();
        await paints(() => open(A));
        push(A, { title: 'a2' });
        now.bodies_down = true;
        assert.equal(await paints(() => poller.tick()), 1);
        assert.equal(card(), 'failed');
        poller.look();
        poller.look();
        await settle();
        assert.deepEqual(asked(), ['list', 'a', 'list', 'a?']);
        now.bodies_down = false;
        assert.equal(await paints(() => poller.tick()), 1);
        assert.equal(card(), 'a2');
    });

    test('an older bridge sends every plan whole: they are passed on, and none is asked for', async () => {
        const { now, poller, open, card, asked, paints, push } = rack();
        now.old = true;
        await poller.tick();
        open(A);
        assert.equal(await paints(() => poller.tick()), 0);
        assert.equal(card(), 'whole 2');
        push(B, { title: 'b2' });
        assert.equal(await paints(() => poller.tick()), 1);
        assert.deepEqual(asked(), ['list', 'list', 'list']);
        now.old = false;
        await poller.tick();
        assert.equal(card(), 'a1');
    });

    test('a hidden page asks for nothing, and the first look after it does', async () => {
        const { now, poller, open, card, asked } = rack();
        await poller.tick();
        now.hidden = true;
        open(A);
        await poller.tick();
        await poller.refresh();
        assert.deepEqual(asked(), ['list']);
        now.hidden = false;
        open(A);
        await settle();
        assert.equal(card(), 'a1');
    });
});

test('a refresh while a read is on its way asks once more behind it, however often it is called', async () => {
    const waiting: ((value: number) => void)[] = [];
    let paints = 0;
    const poller = create_plugin_poller<number>({
        fetch: () => new Promise((resolve) => waiting.push(resolve)),
        signature: String,
        on_change: () => (paints += 1),
        wanted: () => true,
        poll_interval_ms: 1000,
    });
    const first = poller.tick();
    const pressed = [poller.refresh(), poller.refresh(), poller.tick()];
    assert.equal(waiting.length, 1);
    waiting[0]!(1);
    await settle();
    assert.deepEqual([waiting.length, poller.state()], [2, 1]);
    waiting[1]!(2);
    await Promise.all([first, ...pressed]);
    assert.deepEqual([waiting.length, poller.state(), paints], [2, 2, 2]);
    const again = poller.refresh();
    waiting[2]!(2);
    await again;
    assert.deepEqual([waiting.length, paints], [3, 2]);
});
