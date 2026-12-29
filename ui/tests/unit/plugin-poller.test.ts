import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import { create_plugin_poller } from '../../src/agent-rack/plugin-poller.ts';

/** A poller over a bridge whose answers a test lets go one by one. Each read takes what is so when it BEGINS. */
function poller_over(first: string) {
    const world = { now: first, wanted: true, most: 0, reads: 0 };
    const waiting: { value: string | null; answer: (value: string | null) => void }[] = [];
    const shown: (string | null)[] = [];
    let timer = (): void => {};
    let open = 0;
    const poller = create_plugin_poller<string>({
        fetch: async () => {
            world.reads += 1;
            open += 1;
            world.most = Math.max(world.most, open);
            const value = world.now;
            try {
                return await new Promise<string | null>((answer) => waiting.push({ value, answer }));
            } finally {
                open -= 1;
            }
        },
        signature: (state) => state ?? '',
        on_change: () => shown.push(poller.state()),
        wanted: () => world.wanted,
        poll_interval_ms: 4000,
        set_interval: ((fn: () => void) => {
            timer = fn;
            return 1;
        }) as never,
        clear_interval: () => {},
    });
    const settle = (): Promise<void> => new Promise((resolve) => setImmediate(resolve));
    return {
        world,
        poller,
        shown,
        timed_tick: () => timer(),
        /** The oldest pending read is answered, by default with what was so when it began. */
        answer: async (value?: string | null) => {
            const read = waiting.shift();
            assert.ok(read, 'no read is pending');
            read.answer(value === undefined ? read.value : value);
            await settle();
        },
        pending: () => waiting.length,
    };
}

describe('refresh', () => {
    test('reads at once, without the timer', async () => {
        const p = poller_over('old');
        const done = p.poller.refresh();
        await p.answer();
        await done;
        assert.deepEqual(p.shown, ['old']);
        assert.equal(p.world.reads, 1);
    });

    test('during a read is one more after it, however many asked, and never two at a time', async () => {
        const p = poller_over('old');
        p.poller.start();
        p.world.now = 'new';
        const asked = Array.from({ length: 20 }, () => p.poller.refresh());
        p.timed_tick();
        assert.equal(p.pending(), 1, 'the second read waits for the first');
        await p.answer();
        assert.deepEqual(p.shown, [], 'the answer from before the change is not drawn');
        assert.equal(p.pending(), 1);
        await p.answer();
        await Promise.all(asked);
        assert.deepEqual(p.shown, ['new']);
        assert.deepEqual([p.world.reads, p.world.most, p.pending()], [2, 1, 0]);
    });

    test('a timer that ticks during a read asks for nothing more', async () => {
        const p = poller_over('old');
        p.poller.start();
        p.timed_tick();
        p.timed_tick();
        await p.answer();
        assert.deepEqual([p.world.reads, p.pending()], [1, 0]);
    });

    test('changes that never stop still show: no two answers in a row are dropped, and none is older than the last', async () => {
        const p = poller_over('0');
        p.poller.start();
        for (let n = 1; n <= 10; n += 1) {
            p.world.now = String(n);
            void p.poller.refresh();
            await p.answer();
        }
        await p.answer();
        const numbers = p.shown.map(Number);
        assert.deepEqual(numbers, [1, 3, 5, 7, 9, 10]);
        assert.equal(p.world.most, 1);
        assert.equal(p.pending(), 0);
    });

    test('of a page nobody looks at sends nothing, and its first tick after that reads it', async () => {
        const p = poller_over('old');
        p.world.wanted = false;
        await p.poller.refresh();
        assert.equal(p.world.reads, 0);
        p.world.wanted = true;
        void p.poller.tick();
        await p.answer();
        assert.deepEqual(p.shown, ['old']);
        assert.equal(p.pending(), 0, 'that read was the refresh too');
    });

    test('of a page that is hidden during the read keeps that answer, and the return reads again', async () => {
        const p = poller_over('old');
        p.poller.start();
        p.world.now = 'new';
        void p.poller.refresh();
        p.world.wanted = false;
        await p.answer();
        assert.deepEqual([p.shown, p.pending()], [['old'], 0]);
        p.world.wanted = true;
        void p.poller.refresh();
        await p.answer();
        assert.deepEqual(p.shown, ['old', 'new']);
    });

    test('a read that throws leaves the poller working', async () => {
        let calls = 0;
        const poller = create_plugin_poller<string>({
            fetch: () => {
                calls += 1;
                if (calls === 1) throw new Error('before any promise');
                return Promise.resolve('new');
            },
            signature: (state) => state ?? '',
            on_change: () => {},
            wanted: () => true,
            poll_interval_ms: 4000,
        });
        await assert.rejects(poller.refresh());
        await poller.refresh();
        assert.equal(poller.state(), 'new');
    });
});
