/**
 * The plans the rack holds (`plan-poller.ts`): a light row for each and the opened one whole, against a bridge whose answers a test
 * can hold back. The bridge's own answers: `plan-reads.test.ts`.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, test } from 'node:test';

import { HELD_MAX, in_part, create_plans_poller, type RackPlans } from '../../src/agent-rack/plan-poller.ts';
import { create_plugin_poller } from '../../src/agent-rack/plugin-poller.ts';
import type { SyncedPlan } from '@tldrack/schemas/plan.ts';

const { base, answers } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8'));
const [A, B] = ['aaaaaaaaaaaaaaaa', 'bbbbbbbbbbbbbbbb'];

/** Every request in flight answers: `setImmediate` runs after them. */
async function settle(): Promise<void> {
    for (let turn = 0; turn < 60; turn += 1) await new Promise((resolve) => setImmediate(resolve));
}

/** A bridge that mirrors `keys`, and a rack on it that opens one of them. Its live rows follow `now.live`. */
function rack(keys: readonly string[] = [A, B]) {
    const mirror = new Map(keys.map((key) => [key, { title: `${key[0]}1`, followers: [] as string[], rev: 1 }]));
    const now = { opened: null as string | null, live: [] as string[] | null, idle: true, hidden: false, down: false, old: false, bodies_down: false, life: 1 };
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
        const told = { format: answers.list.format, revision: `${now.life};${[...mirror].map(([each, { rev }]) => each[0]! + rev).join('')}` };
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
    const idle: (() => void)[] = [];
    const poller = create_plans_poller({
        base_url: (path) => `http://bridge${path}`,
        fetch_impl,
        on_change: () => (painted += 1),
        wanted: () => !now.hidden,
        opened: ({ plans }) => plans.find(({ key }) => key === now.opened)?.key ?? null,
        followed: ({ plans }) => now.live?.filter((each) => plans.some(({ key }) => key === each)) ?? null,
        when_idle: (run) => (now.idle ? setImmediate(run) : idle.push(run)),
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
        /** The page has time for one thing. */
        rest: async () => {
            idle.shift()?.();
            await settle();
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

describe('plans that no live row follows', () => {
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

    test('none is kept once another is opened: back on A it is read again, and until then the card has no steps of B', async () => {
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

describe('read ahead for the live rows', () => {
    const MANY = Array.from({ length: HELD_MAX + 3 }, (_, at) => at.toString(16).repeat(16));
    const names = (keys: readonly string[]): string[] => keys.map((key) => key[0]!);

    test('the bodies are here before a row is opened, so it opens with its plan, and back again', async () => {
        const { now, poller, open, card, asked, paints } = rack();
        now.live = [B, A];
        assert.equal(await paints(() => poller.tick()), 1, 'a body that is not shown is no repaint');
        assert.deepEqual(asked(), ['list', 'b', 'a']);
        for (const key of [A, B, A]) {
            open(key);
            assert.equal(card(), `${key[0]}1`, 'in the first frame');
        }
        await poller.tick();
        assert.deepEqual(asked(), ['list']);
    });

    test('a plan that moves is one read, and one that no live row follows is none', async () => {
        const { now, poller, open, card, asked, paints, push } = rack(MANY);
        now.live = MANY.slice(0, 3);
        await poller.tick();
        await paints(() => open(MANY[0]!));
        asked();
        push(MANY[1]!, { title: 'moved' });
        push(MANY[7]!);
        assert.equal(await paints(() => poller.tick()), 0);
        assert.deepEqual(asked(), ['list', '1?']);
        push(MANY[0]!, { title: 'opened moved' });
        assert.equal(await paints(() => poller.tick()), 1);
        assert.equal(await paints(() => poller.tick()), 0);
        assert.deepEqual(asked(), ['list', '0?', 'list']);
        open(MANY[1]!);
        assert.equal(card(), 'moved');
    });

    test('one at a time and only while the page is idle; the opened one goes first', async () => {
        const { now, poller, open, card, asked, rest, hold, release } = rack(MANY);
        now.live = MANY.slice(0, 4);
        now.idle = false;
        await poller.tick();
        await settle();
        assert.deepEqual(asked(), ['list']);
        await rest();
        assert.deepEqual(asked(), ['0']);
        hold();
        await rest();
        await rest();
        assert.deepEqual(asked(), ['1'], 'the next waits for this one');
        open(MANY[3]!);
        await settle();
        assert.deepEqual(asked(), ['3']);
        await release();
        assert.equal(card(), '31');
        await rest();
        await rest();
        assert.deepEqual(asked(), ['2']);
    });

    test('eight at most: the opened one, then the most recently active', async () => {
        const { now, poller, open, card, asked } = rack(MANY);
        const [last, unfollowed] = [MANY[HELD_MAX]!, MANY[HELD_MAX + 2]!];
        now.live = MANY.slice(0, HELD_MAX + 1);
        await poller.tick();
        await settle();
        assert.deepEqual(asked(), ['list', ...names(MANY.slice(0, HELD_MAX))]);
        // Rows trade places between two polls: nothing is read for it.
        now.live = [last, ...MANY.slice(0, HELD_MAX)];
        poller.look();
        await settle();
        assert.deepEqual(asked(), []);
        await poller.tick();
        await settle();
        assert.deepEqual(asked(), ['list', last[0]]);
        open(MANY[HELD_MAX - 1]!);
        assert.equal(card(), 'unread', 'the least active gave its place');
        await settle();
        open(unfollowed);
        await settle();
        await poller.tick();
        await settle();
        const reads = asked();
        assert.deepEqual(reads.filter((each) => each === unfollowed[0]), [unfollowed[0]]);
        open(MANY[0]!);
        assert.equal(card(), '01');
    });

    test('a row that starts following is read for at once, and one that stops lets its body go', async () => {
        const { now, poller, open, card, asked } = rack();
        await poller.tick();
        now.live = [A];
        poller.look();
        await settle();
        assert.deepEqual(asked(), ['list', 'a']);
        now.live = null; // the rows are not known: nobody is known to have stopped
        poller.look();
        now.live = [];
        poller.look();
        now.live = [A];
        poller.look();
        await settle();
        assert.deepEqual(asked(), ['a']);
        open(A);
        now.live = [];
        await poller.tick();
        assert.equal(card(), 'a1', 'the opened one stays, whoever follows it');
    });

    test('forgotten: its body goes. Failed: it is not asked for again until it moves or is opened', async () => {
        const { now, mirror, poller, open, card, asked, push } = rack();
        now.live = [A, B];
        await poller.tick();
        await settle();
        mirror.delete(A);
        await poller.tick();
        open(A);
        assert.equal(card(), 'unread');
        now.bodies_down = true;
        push(B);
        for (let poll = 0; poll < 3; poll += 1) {
            await poller.tick();
            await settle();
        }
        assert.deepEqual(asked(), ['list', 'a', 'b', 'list', 'list', 'b?', 'list', 'list']);
        now.bodies_down = false;
        open(B);
        assert.equal(card(), 'unread');
        await settle();
        assert.equal(card(), 'b1');
    });

    test('a hidden page reads nothing, not even what it had queued, and an older bridge is asked for no body', async () => {
        const { now, poller, asked, rest } = rack();
        now.live = [A, B];
        now.idle = false;
        await poller.tick();
        now.hidden = true;
        await rest();
        poller.look();
        await rest();
        assert.deepEqual(asked(), ['list']);
        now.hidden = false;
        poller.look();
        await rest();
        assert.deepEqual(asked(), ['a']);
        now.old = true;
        now.idle = true;
        await poller.tick();
        await rest();
        await rest();
        poller.look();
        await settle();
        assert.deepEqual(asked(), ['list']);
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
