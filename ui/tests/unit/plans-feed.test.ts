/**
 * What the PLANS page reads (`src/plans/plans-feed.ts`), against a bridge whose every answer a test can hold back, on a page it can
 * hide, with a stream it can break. What the list and the bodies do among themselves: `plan-library.test.ts`.
 *
 * The planted breaks: `run_known` that says true once a list is here fails the first two tests, and a `told_of_changes` that is
 * always true fails the test of the bridges that count nothing.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { afterEach, beforeEach, describe, mock, test } from 'node:test';

import { create_plans_feed, type PageVisibility } from '../../src/plans/plans-feed.ts';
import { REST_MS } from '../../src/agent-rack/plugin-poller.ts';
import { plans_bridge, type Mirrored } from '../plans-bridge.ts';

const { base, answers } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8'));
const [A, B] = ['a'.repeat(16), 'b'.repeat(16)];
const [ONE, TWO] = ['0123456789abcdef', 'fedcba9876543210'];

class FakeStream {
    static all: FakeStream[] = [];
    onopen: (() => void) | null = null;
    onerror: (() => void) | null = null;
    readyState = 1;
    private readonly heard = new Map<string, (event: { data: string }) => void>();
    constructor() {
        FakeStream.all.push(this);
    }
    addEventListener(name: string, listener: (event: { data: string }) => void): void {
        this.heard.set(name, listener);
    }
    close(): void {
        this.readyState = 2;
    }
    frame(event: string, data: unknown): void {
        if (this.readyState !== 2) this.heard.get(event)?.({ data: JSON.stringify(data) });
    }
}
const streams = (): number => FakeStream.all.filter(({ readyState }) => readyState !== 2).length;

async function settle(): Promise<void> {
    for (let turn = 0; turn < 12; turn += 1) await new Promise((resolve) => setImmediate(resolve));
}

const mirrored = (key: string, title = key[0]!): Mirrored => ({ ...answers.detail.plan, key, path: `/work/${key[0]}.html`, synced_at: 100, followers: [], plan: { ...base, title } });
const run_on = (key: string) => ({ id: 'R7', title: 'Seven', state: 'open', lead_session: 'lead-1', lead_live: true, profile: null, plan_path: '/work/a.html', plan_key: key, created_at: 1, steps: [], decisions: [] });
const ROUTES = ['/plans', '/lead/state', '/snapshot', '/features'];

/** A page on a bridge. Nothing is read before `start`. */
function setup() {
    const bridge = {
        mirror: [mirrored(A)] as Mirrored[],
        runs: [] as unknown[],
        sessions: [] as unknown[],
        changes: { epoch: ONE, revs: { plans: 0 } } as unknown,
        /** The routes that do not answer, and those this bridge does not have. */
        down: new Set<string>(),
        absent: new Set<string>(),
    };
    const plans = plans_bridge(() => bridge.mirror);
    const page = Object.assign(new EventTarget(), { hidden: false });
    const sent: string[] = [];
    /** By route, the answers that wait. Each is made as things are when it was asked for. */
    const held = new Map<string, (() => void)[]>();
    const snapshot = () => ({ sessions: bridge.sessions, profiles: [], ...(bridge.changes ? { changes: bridge.changes } : {}) });
    const respond = async (input: Parameters<typeof fetch>[0]): Promise<Response> => {
        const path = new URL(String(input)).pathname;
        sent.push(path);
        const answer = async (): Promise<Response> => {
            if (bridge.absent.has(path)) return new Response(null, { status: 404 });
            if (bridge.down.has(path)) return new Response(null, { status: 503 });
            if (path === '/plans') return plans.respond(input);
            if (path === '/lead/state') return Response.json({ runs: bridge.runs });
            if (path === '/snapshot') return Response.json(snapshot());
            return Response.json({ features: [{ key: 'script_runner', on: true }] });
        };
        const made = await answer();
        const waiting = held.get(path);
        if (waiting) await new Promise<void>((resolve) => waiting.push(resolve));
        return made;
    };
    let painted = 0;
    const feed = create_plans_feed({
        base_url: (path) => `http://bridge${path}`,
        fetch_impl: respond,
        event_source: () => new FakeStream() as unknown as EventSource,
        page: page as unknown as PageVisibility,
        on_change: () => (painted += 1),
    });
    running = feed;
    return {
        bridge, feed, plans,
        start: async () => {
            feed.start();
            await settle();
            FakeStream.all.at(-1)?.onopen?.();
        },
        hold: (...paths: string[]) => paths.forEach((path) => held.set(path, [])),
        release: async (path: string, at?: number) => {
            const waiting = held.get(path)!;
            if (at === undefined) held.delete(path);
            for (const go of at === undefined ? waiting : [waiting[at]!]) go();
            await settle();
        },
        push: (key: string, title: string) => {
            bridge.mirror = [...bridge.mirror.filter((plan) => plan.key !== key), mirrored(key, title)];
        },
        titles: () => feed.view().plans?.rows.map(({ title }) => title) ?? null,
        frame: async (event: string, data: unknown) => {
            FakeStream.all.at(-1)!.frame(event, data);
            await settle();
        },
        snapshot,
        look: async (hidden: boolean) => {
            page.hidden = hidden;
            page.dispatchEvent(new Event('visibilitychange'));
            await settle();
        },
        /** How often each route was asked since the last look. */
        took: () => {
            const said = sent.splice(0);
            return Object.fromEntries(ROUTES.map((route) => [route, said.filter((path) => path === route).length]));
        },
        paints: () => {
            const said = painted;
            painted = 0;
            return said;
        },
    };
}
let running: { stop: () => void } | null = null;
async function pass(seconds: number): Promise<void> {
    for (let second = 0; second < seconds; second += 1) {
        mock.timers.tick(1000);
        await settle();
    }
}

beforeEach(() => {
    FakeStream.all = [];
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: 1_788_700_000_000 });
});
afterEach(() => {
    running?.stop();
    running = null;
    mock.timers.reset();
});

describe('each read stands alone', () => {
    test('the list is here before the others, and none of them holds another back', async () => {
        for (const late of ROUTES) {
            const one = setup();
            one.bridge.runs = [run_on(A)];
            one.hold(late);
            await one.start();
            const { plans, run_known, lead, sessions, profiles, runner_on } = one.feed.view();
            assert.deepEqual(
                { '/plans': plans !== null, '/lead/state': run_known(A) || lead !== null, '/snapshot': !!sessions || !!profiles, '/features': runner_on !== undefined },
                // Which runs are on a plan is known of a plan, so with no list it is known of none.
                Object.fromEntries(ROUTES.map((route) => [route, route !== late])),
                late
            );
            await one.release(late);
            const whole = one.feed.view();
            assert.deepEqual([whole.plans?.rows.length, whole.run_known(A), whole.lead?.runs[0]?.id, whole.sessions, whole.runner_on], [1, true, 'R7', [], true], late);
            one.feed.stop();
        }
    });

    test('a plan that is new in the list has no known run until the runs were read after it', async () => {
        const { bridge, feed, start, hold, release, push, frame, took } = setup();
        await start();
        assert.equal(feed.view().run_known(A), true);
        took();
        hold('/lead/state');
        push(B, 'b');
        bridge.runs = [run_on(B)];
        await frame('changed', { domain: 'plans', epoch: ONE, rev: 1 });
        assert.deepEqual([feed.view().plans?.rows.length, feed.view().run_known(A), feed.view().run_known(B)], [2, true, false]);
        assert.equal(took()['/lead/state'], 1);
        await release('/lead/state');
        assert.deepEqual([feed.view().run_known(B), feed.view().lead?.runs[0]?.id], [true, 'R7']);
        push(B, 'b2');
        await frame('changed', { domain: 'plans', epoch: ONE, rev: 2 });
        assert.equal(took()['/lead/state'], 0, 'one that only moved needs no such read');
    });

    test('a plan that was forgotten and pushed again is new, whether or not the page saw it gone', async () => {
        for (const seen_gone of [true, false]) {
            const { bridge, feed, start, hold, release, push, frame } = setup();
            bridge.runs = [run_on(A)];
            await start();
            // While the bridge has no such plan, it says of the run that it is on none.
            bridge.runs = [{ ...run_on(A), plan_key: null }];
            if (seen_gone) {
                bridge.mirror = [];
                hold('/lead/state');
                await frame('changed', { domain: 'lead', epoch: ONE, rev: 1 });
                await frame('changed', { domain: 'plans', epoch: ONE, rev: 1 });
            } else await frame('changed', { domain: 'lead', epoch: ONE, rev: 1 });
            push(A, 'back');
            await frame('changed', { domain: 'plans', epoch: ONE, rev: 2 });
            if (seen_gone) await release('/lead/state');
            assert.deepEqual([feed.view().plans?.rows.length, feed.view().run_known(A)], [1, false], String(seen_gone));
            bridge.runs = [run_on(A)];
            await frame('changed', { domain: 'lead', epoch: ONE, rev: 2 });
            assert.deepEqual([feed.view().run_known(A), feed.view().lead?.runs[0]?.plan_key], [true, A], String(seen_gone));
            feed.stop();
        }
    });

    test('of two answers the older one never lands on the newer, and is not drawn', async () => {
        const { bridge, feed, start, hold, release, push, titles, frame, paints } = setup();
        await start();
        hold('/plans', '/lead/state');
        push(A, 'a2');
        await frame('changed', { domain: 'plans', epoch: ONE, rev: 1 });
        await frame('changed', { domain: 'lead', epoch: ONE, rev: 1 });
        push(A, 'a3');
        bridge.runs = [run_on(A)];
        paints();
        feed.refresh();
        await settle();
        // The runs were asked for last and are here first.
        await release('/lead/state');
        assert.deepEqual([feed.view().lead?.runs.length, titles()], [1, ['a']]);
        await release('/plans', 0);
        assert.deepEqual(titles(), ['a'], 'the answer from before the press is dropped');
        await release('/plans');
        assert.deepEqual([titles(), paints()], [['a3'], 2]);
    });

    test('a read that fails takes nothing away, and a first one that fails says nothing', async () => {
        const { bridge, feed, start, frame, snapshot } = setup();
        bridge.runs = [run_on(A)];
        bridge.sessions = [{ session: 'lead-1', state: 'busy', live: true }];
        bridge.down = new Set(ROUTES);
        await start();
        const none = feed.view();
        assert.deepEqual([none.plans, none.reachable, none.run_known(A), none.sessions, none.runner_on], [null, false, false, undefined, undefined]);
        bridge.down.clear();
        await pass(4);
        const here = () => {
            const { reachable, plans, lead, run_known, sessions, runner_on } = feed.view();
            return [reachable, plans?.rows.length, lead?.runs.length, run_known(A), sessions?.length, runner_on];
        };
        assert.deepEqual(here(), [true, 1, 1, true, 1, true]);
        bridge.down = new Set(ROUTES);
        await frame('changed', { domain: 'plans', epoch: ONE, rev: 1 });
        await pass(8);
        assert.deepEqual(here(), [false, 1, 1, true, 1, true], 'only the page says that the bridge is away');
        bridge.down.clear();
        await frame('snapshot', snapshot());
        await pass(4);
        assert.deepEqual(here(), [true, 1, 1, true, 1, true]);
    });

    test('a bridge without a route has answered: it has none', async () => {
        const { bridge, feed, start } = setup();
        bridge.absent = new Set(['/lead/state', '/features']);
        await start();
        assert.deepEqual([feed.view().run_known(A), feed.view().lead, feed.view().runner_on], [true, null, false]);
    });
});

describe('a change reaches the page', () => {
    test('with its hint, and with no timer', async () => {
        const { feed, start, push, titles, frame, bridge, took } = setup();
        await start();
        took();
        push(A, 'a2');
        await frame('changed', { domain: 'plans', epoch: ONE, rev: 1 });
        assert.deepEqual(titles(), ['a2']);
        bridge.mirror = [];
        await frame('changed', { domain: 'plans', epoch: ONE, rev: 2 });
        assert.deepEqual(titles(), []);
        bridge.runs = [run_on(A)];
        await frame('changed', { domain: 'lead', epoch: ONE, rev: 1 });
        assert.equal(feed.view().lead?.runs.length, 1);
        assert.deepEqual(took(), { '/plans': 2, '/lead/state': 1, '/snapshot': 0, '/features': 0 });
    });

    test('though its hint was the last thing said and was lost, by the next count; also with no stream at all', async () => {
        for (const stream of [true, false]) {
            const { start, push, titles, bridge } = setup();
            await start();
            if (!stream) FakeStream.all.at(-1)!.onerror?.();
            await pass(8);
            push(A, 'a2');
            bridge.changes = { epoch: ONE, revs: { plans: 1 } };
            await pass(4);
            assert.deepEqual(titles(), ['a2']);
            running!.stop();
        }
    });

    test('when the page is looked at again: hidden it reads nothing and holds no stream', async () => {
        const { start, push, titles, look, took, feed, bridge } = setup();
        await start();
        assert.equal(streams(), 1);
        await look(true);
        took();
        push(A, 'a2');
        bridge.changes = { epoch: ONE, revs: { plans: 1 } };
        await pass(20);
        assert.deepEqual([took(), streams(), titles()], [{ '/plans': 0, '/lead/state': 0, '/snapshot': 0, '/features': 0 }, 0, ['a']]);
        await look(false);
        assert.deepEqual([titles(), streams()], [['a2'], 1]);
        const { '/plans': lists, ...others } = took();
        assert.ok(lists! >= 1 && lists! <= 2);
        assert.deepEqual(others, { '/lead/state': 1, '/snapshot': 1, '/features': 1 });
        feed.stop();
        assert.equal(streams(), 0);
        await look(false);
        await pass(8);
        assert.deepEqual([took(), streams()], [{ '/plans': 0, '/lead/state': 0, '/snapshot': 0, '/features': 0 }, 0], 'a page that was left');
    });

    test('from a bridge that restarted under it, whose counts begin again', async () => {
        const { start, push, titles, frame, bridge, snapshot } = setup();
        await start();
        push(A, 'a2');
        bridge.changes = { epoch: TWO, revs: { plans: 0 } };
        FakeStream.all.at(-1)!.onerror?.();
        await frame('snapshot', snapshot());
        assert.deepEqual(titles(), ['a2']);
    });
});

describe('a page where nothing happens', () => {
    test('asks for the list once a minute where the bridge tells of every change, and is not repainted by what it already drew', async () => {
        const { start, took, paints, frame, snapshot, bridge } = setup();
        bridge.sessions = [{ session: 'one', state: 'busy', live: true, age_seconds: 1 }];
        await start();
        took();
        await pass(REST_MS / 1000 - 4);
        assert.deepEqual(took(), { '/plans': 0, '/lead/state': 14, '/snapshot': 14, '/features': 14 });
        await pass(4);
        assert.equal(took()['/plans'], 1);
        paints();
        bridge.sessions = [{ session: 'one', state: 'busy', live: true, age_seconds: 2 }];
        for (let n = 0; n < 20; n += 1) await frame('snapshot', snapshot());
        assert.equal(paints(), 0);
    });

    test('reads nothing more when an agent finishes: it draws the state that was pushed', async () => {
        const { start, took, frame, snapshot, bridge, feed } = setup();
        bridge.sessions = [{ session: 'one', state: 'busy', live: true }];
        await start();
        took();
        bridge.sessions = [{ session: 'one', state: 'free', live: true }];
        await frame('snapshot', snapshot());
        assert.equal(feed.view().sessions?.[0]?.state, 'free');
        await pass(1);
        assert.equal(took()['/snapshot'], 0);
    });

    test('keeps its pace on a bridge that counts no plans, or does not answer with its counts', async () => {
        for (const how of ['older', 'not advertised', 'no snapshot'] as const) {
            const { start, took, bridge } = setup();
            if (how === 'older') bridge.changes = undefined;
            if (how === 'not advertised') bridge.changes = { epoch: ONE, revs: {} };
            if (how === 'no snapshot') bridge.down.add('/snapshot');
            await start();
            took();
            await pass(40);
            assert.equal(took()['/plans'], 10, how);
            running!.stop();
        }
    });

    test('rests again after its counts were away for a while', async () => {
        const { start, took, bridge } = setup();
        await start();
        await pass(8);
        bridge.down.add('/snapshot');
        await pass(4);
        took();
        await pass(12);
        assert.equal(took()['/plans'], 3);
        bridge.down.clear();
        await pass(8);
        took();
        await pass(20);
        assert.equal(took()['/plans'], 0);
    });
});
