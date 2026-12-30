/**
 * What the PLANS page holds (`src/plans/plan-library.ts`): a light row for each of 40 plans, and whole only the ones it opened.
 *
 * The planted break: `opened` in `read_bodies(opened)` taken for every row of the list fails the first test here.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, test } from 'node:test';

import { create_plan_library } from '../../src/plans/plan-library.ts';
import { plans_bridge, type Mirrored } from '../plans-bridge.ts';

const { base, answers } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8'));
const key_of = (at: number): string => at.toString(16).padStart(16, '0');
const [A, B] = [key_of(0), key_of(1)] as [string, string];

/** Every request in flight answers: `setImmediate` runs after them. */
async function settle(): Promise<void> {
    for (let turn = 0; turn < 8; turn += 1) await new Promise((resolve) => setImmediate(resolve));
}

/** A page on a bridge that mirrors 40 plans. */
async function page({ old = false } = {}) {
    const mirror: Mirrored[] = Array.from({ length: 40 }, (_, at) => ({
        ...answers.detail.plan, key: key_of(at), path: `/work/app/docs/${at}.html`, synced_at: 100, plan: { ...base, title: `${at} v1` },
    }));
    const bridge = plans_bridge(() => mirror);
    bridge.now.old = old;
    let painted = 0;
    const library = create_plan_library({ base_url: (path) => `http://bridge${path}`, fetch_impl: bridge.respond, on_change: () => (painted += 1) });
    /** Read the list, and wait for the bodies it asked for too. Did the bridge answer? */
    const read = async () => {
        await library.refresh();
        await settle();
        return library.reachable();
    };
    await read();
    return {
        mirror, bridge, library, read,
        painted: () => painted,
        open: async (...keys: string[]) => {
            library.open(new Set(keys));
            await settle();
        },
        /** `tldrack plan sync` of plan `at`, with another title. */
        push: (at: number, title: string) => {
            mirror[at] = { ...mirror[at], synced_at: mirror[at]!.synced_at + 1, plan: { ...mirror[at]!.plan, title } };
        },
        /** The title of the steps the page has for `key`, and how sure it is of them. */
        body: (key: string) => {
            const held = library.state()!.bodies.get(key);
            return held ? [held.plan?.plan.title ?? null, held.state] : null;
        },
    };
}

describe('what the PLANS page holds', () => {
    test('a list of 40 is one request a poll, and a plan is asked for only when it is opened', async () => {
        const { library, bridge, open, body, read } = await page();
        assert.equal(library.state()!.rows.length, 40);
        assert.ok(!library.state()!.rows.some((row) => 'plan' in row), 'a row has no step');
        await read();
        assert.deepEqual(bridge.asked(), ['list', 'list']);
        await open(A);
        assert.deepEqual([bridge.asked(), body(A), body(B)], [[A], ['0 v1', 'current'], null]);
        await read();
        assert.deepEqual(bridge.asked(), ['list'], 'nothing moved');
        await open(A, B);
        assert.deepEqual(bridge.asked(), [B], 'the one that was open is not asked for again');
        await open(B);
        assert.deepEqual([bridge.asked(), body(A), body(B)], [[], null, ['1 v1', 'current']]);
    });

    test('a push reads the opened plan again in the same read, and any other plan’s push reads none', async () => {
        const { library, bridge, open, push, body, read } = await page();
        await open(A);
        bridge.asked();
        push(1, 'other');
        await read();
        assert.deepEqual(bridge.asked(), ['list']);
        assert.equal(library.state()!.rows[1]!.title, 'other');
        push(0, '0 v2');
        await read();
        assert.deepEqual([bridge.asked(), body(A)], [['list', A], ['0 v2', 'current']]);
    });

    test('while a newer plan is on its way the older one is not current, and its late answer changes nothing', async () => {
        const { library, bridge, open, push, body, painted } = await page();
        await open(A);
        bridge.hold();
        push(0, '0 v2');
        const before = painted();
        const second = library.refresh();
        await settle();
        assert.deepEqual([library.state()!.rows[0]!.title, body(A)], ['0 v2', ['0 v1', 'reading']]);
        assert.equal(painted(), before + 1, 'the list does not wait to be drawn');
        push(0, '0 v3');
        const third = library.refresh();
        await settle();
        bridge.release(1);
        await settle();
        assert.deepEqual(body(A), ['0 v3', 'current']);
        bridge.release(0);
        await Promise.all([second, third]);
        assert.deepEqual(body(A), ['0 v3', 'current']);
    });

    test('a plan closed before its answer came is not kept', async () => {
        const { bridge, library, open, body } = await page();
        bridge.hold();
        await open(A);
        assert.deepEqual(body(A), [null, 'reading']);
        await open();
        bridge.release();
        await settle();
        library.open(new Set([A]));
        assert.deepEqual(body(A), [null, 'reading'], 'it is read again');
        await settle();
        assert.deepEqual(body(A), ['0 v1', 'current']);
    });

    test('a plan that is gone or does not load costs the list nothing, and is asked for again at the next read', async () => {
        for (const fail of ['gone', 'down'] as const) {
            const { library, bridge, open, push, body, painted, read } = await page();
            if (fail === 'gone') bridge.now.forgot.add(A);
            else bridge.now.bodies_down = true;
            await open(A, B);
            assert.deepEqual([library.state()!.rows.length, body(A), painted()], [40, [null, 'failed'], 2], fail);
            assert.deepEqual(body(B), fail === 'gone' ? ['1 v1', 'current'] : [null, 'failed']);
            push(2, 'moved');
            assert.equal(await read(), true);
            assert.deepEqual([library.state()!.rows[2]!.title, body(A)], ['moved', [null, 'failed']]);
            bridge.now.forgot.clear();
            bridge.now.bodies_down = false;
            await read();
            assert.deepEqual(body(A), ['0 v1', 'current']);
        }
    });

    test('a bridge that does not answer leaves what is there, and a plan it forgot leaves with its steps', async () => {
        const { library, bridge, open, mirror, body, read } = await page();
        await open(A);
        bridge.now.down = true;
        assert.equal(await read(), false);
        assert.deepEqual([library.state()!.rows.length, body(A)], [40, ['0 v1', 'current']]);
        bridge.now.down = false;
        mirror.shift();
        assert.equal(await read(), true);
        assert.deepEqual([library.state()!.rows.length, body(A)], [39, null]);
    });

    test('of two lists at once the one asked later wins, and a timer asks for none meanwhile', async () => {
        const waiting: ((response: Response) => void)[] = [];
        const list = (title: string) => Response.json({ ...answers.list, revision: `l-${title}`, plans: [{ ...answers.list.plans[0], title }] });
        const shown: string[] = [];
        const library = create_plan_library({ base_url: (path) => `http://bridge${path}`, on_change: () => shown.push(library.state()!.rows[0]!.title), fetch_impl: () => new Promise((resolve) => waiting.push(resolve)) });
        const both = [library.poll(), library.refresh(), library.poll()];
        assert.equal(waiting.length, 1);
        waiting[0]!(list('old'));
        await settle();
        waiting[1]!(list('new'));
        await Promise.all(both);
        assert.deepEqual([shown, waiting.length], [['new'], 2]);
    });

    test('told of every change, its timer rests: not while a list or an opened plan did not come', async () => {
        let told = true;
        const mirror: Mirrored[] = [{ ...answers.detail.plan, key: A, path: '/work/a.html', plan: { ...base, title: 'A' } }];
        const bridge = plans_bridge(() => mirror);
        const library = create_plan_library({ base_url: (path) => `http://bridge${path}`, fetch_impl: bridge.respond, on_change: () => undefined, told_of_changes: () => told });
        const polled = async () => {
            await library.poll();
            await settle();
            return bridge.asked();
        };
        assert.deepEqual([await polled(), await polled(), await polled()], [['list'], [], []]);
        await library.refresh();
        assert.deepEqual(bridge.asked(), ['list'], 'a hint never rests');
        bridge.now.bodies_down = true;
        library.open(new Set([A]));
        await settle();
        assert.deepEqual([bridge.asked(), await polled()], [[A], ['list', A]]);
        bridge.now.bodies_down = false;
        assert.deepEqual([await polled(), await polled()], [['list', A], []]);
        bridge.now.down = true;
        await library.refresh();
        bridge.asked();
        assert.deepEqual([await polled(), library.reachable()], [['list'], false]);
        bridge.now.down = false;
        assert.deepEqual([await polled(), await polled()], [['list'], []]);
        told = false;
        assert.deepEqual([await polled(), await polled()], [['list'], ['list']]);
    });

    test('an older bridge sends every plan whole: opening one asks for nothing, and it follows an upgrade', async () => {
        const { bridge, open, push, body, read } = await page({ old: true });
        await open(A);
        assert.deepEqual([bridge.asked(), body(A)], [['list'], ['0 v1', 'current']]);
        push(0, '0 v2');
        await read();
        assert.deepEqual([bridge.asked(), body(A)], [['list'], ['0 v2', 'current']]);
        bridge.now.old = false;
        bridge.hold();
        const upgraded = read();
        await settle();
        assert.deepEqual(body(A), ['0 v2', 'reading'], 'what was open is not lost on the way');
        bridge.release();
        await upgraded;
        assert.deepEqual([bridge.asked(), body(A)], [['list', A], ['0 v2', 'current']]);
    });
});
