/**
 * The live rows' plans through the transport the page really runs (`rack-http-transport.ts`): what the page asks the bridge for,
 * what a press on a row finds, and that the payload it is drawn from never has another row's plan. The rules themselves: `plan-poller.test.ts`.
 */
import test, { mock } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { followed_plan, plan_card } from '../../src/agent-rack/plan-client.ts';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';

const { base, answers } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8'));
/** Not loopback, so `local_fetch` hands every request straight to `fetch` with no access gate. */
const BRIDGE = 'http://rack.test:7682';
const [RUN_PLAN, OWN_PLAN, CLOSED] = ['aaaaaaaaaaaaaaaa', 'bbbbbbbbbbbbbbbb', 'cccccccccccccccc'];
const LINEAGE = '11111111-1111-4111-8111-111111111111';

async function flush(): Promise<void> {
    for (let turn = 0; turn < 12; turn += 1) await new Promise((resolve) => setImmediate(resolve));
}

test('a live row opens with its plan, a worker and its lead share one, and a plan no live row follows is never read', async () => {
    const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch };
    const target = { addEventListener: () => {}, removeEventListener: () => {} };
    Object.assign(globalThis, { document: { ...target, hidden: false, visibilityState: 'visible' }, window: { ...target } });
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: 1_788_700_000_000 });
    const plans = new Map([RUN_PLAN, OWN_PLAN, CLOSED].map((key) => [key, { revision: `r-${key}`, completed_at: null as number | null }]));
    const names = { follower: 'solo' };
    const bodies: string[] = [];
    const ever = new Set<string>();
    let held: (() => void)[] | null = null;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
        const { pathname, searchParams } = new URL(String(input));
        const row = (session: string, more: object) => ({ session, state: 'free', live: true, ...more });
        if (pathname === '/snapshot') {
            return Response.json({
                sessions: [
                    row('lead', { lead: { run: 'R7', open_decisions: 0 } }),
                    row('worker', { worker: { run: 'R7', step: 'S1' } }),
                    row(names.follower, { lineage: { id: LINEAGE } }),
                    row('plain', {}),
                ],
            });
        }
        if (pathname === '/lead/state') {
            const step = { step_id: 'S1', title: 'one', kind: 'change', lane: 'claude', state: 'working', parked: false, worker_session: 'worker', worker_live: true, profile: null, branch: null, pr_url: null, ci: null, plan_step: base.steps[0].id };
            return Response.json({ runs: [{ id: 'R7', title: 'run', state: 'open', lead_session: 'lead', lead_live: true, profile: null, plan_path: '/w/plan.html', plan_key: RUN_PLAN, created_at: 0, steps: [step], decisions: [] }] });
        }
        if (pathname === '/rename-session') {
            names.follower = 'renamed';
            return Response.json({ ok: true });
        }
        if (pathname === '/plan/complete') {
            const { key } = JSON.parse(String(init?.body));
            plans.set(key, { revision: 'r-marked', completed_at: 5 });
            return Response.json({ ok: true });
        }
        if (pathname !== '/plans') return new Response('{}', { status: 404 });
        const key = searchParams.get('key');
        if (!key) {
            const revision = [...plans.values()].map((plan) => plan.revision).join().slice(-60);
            if (searchParams.get('known') === revision) return Response.json({ ...answers.list_unchanged, revision });
            const rows = [...plans].map(([each, plan]) => ({ ...answers.list.plans[0], key: each, ...plan, followers: each === OWN_PLAN ? [LINEAGE] : [] }));
            return Response.json({ ...answers.list, revision, plans: rows });
        }
        bodies.push(key);
        ever.add(key);
        const { revision, completed_at } = plans.get(key)!;
        const body = { ...answers.detail, key, revision, plan: { ...answers.detail.plan, key, completed_at, plan: base } };
        if (held) await new Promise<void>((resolve) => held!.push(resolve));
        return Response.json(body);
    }) as typeof fetch;

    const transport = create_http_transport({ ttyd_origin: 'http://rack.test:7681', bridge_origin: BRIDGE });
    const seen: RackPayload[] = [];
    transport.subscribe((payload) => seen.push(payload));
    const card = () => {
        const payload = seen.at(-1)!;
        const row = payload.sessions.find(({ session }) => session === payload.focused)!;
        const drawn = plan_card(followed_plan(payload.plans, payload.lead, row));
        return drawn && drawn.kind !== 'run' ? [drawn.kind, drawn.plan.key] : drawn;
    };
    const press = async (session: string) => {
        transport.send('select', session);
        const at_once = card();
        await flush();
        return [at_once, card()];
    };
    /** The page has a moment: without `requestIdleCallback` that is a timer, and only this moves the clock. */
    const rest = async () => {
        mock.timers.tick(1);
        await flush();
    };
    try {
        await flush();
        assert.deepEqual([bodies.splice(0), card()], [[RUN_PLAN], ['plan', RUN_PLAN]], 'the page opens on the lead');

        // Presses before the page had a moment to read ahead, and before one body came.
        plans.set(RUN_PLAN, { revision: 'r-moved', completed_at: null });
        await press('plain');
        held = [];
        for (const session of ['solo', 'plain', 'solo']) await press(session);
        assert.deepEqual([bodies.splice(0), card()], [[OWN_PLAN], ['unread', OWN_PLAN]]);
        await press('worker');
        assert.deepEqual(card(), ['plan', RUN_PLAN]);
        for (const go of held.splice(0)) go();
        held = null;
        await flush();
        assert.deepEqual(card(), ['plan', RUN_PLAN], 'the slow body is of another row');

        // From then on every live row opens with its plan, in the first frame, and nothing is asked for.
        for (let turn = 0; turn < 4; turn += 1) await rest();
        bodies.splice(0);
        for (const [session, key] of [['lead', RUN_PLAN], ['solo', OWN_PLAN], ['worker', RUN_PLAN], ['solo', OWN_PLAN]] as const) {
            assert.deepEqual(await press(session), [['plan', key], ['plan', key]]);
        }
        assert.deepEqual(await press('plain'), [null, null]);
        assert.deepEqual(bodies, []);

        // The session is renamed: its lineage is the same, and so is its plan.
        await press('solo');
        bodies.splice(0);
        transport.send('rename', 'solo', 'renamed');
        await flush();
        assert.equal(seen.at(-1)!.focused, 'renamed');
        assert.deepEqual([card(), bodies.filter((key) => key !== OWN_PLAN)], [['plan', OWN_PLAN], []]);
        bodies.splice(0);

        // MARK COMPLETE shows without a poll.
        transport.send('plan_complete', undefined, JSON.stringify({ key: OWN_PLAN, completed: true }));
        await flush();
        const { plans: drawn } = seen.at(-1)!;
        assert.equal(drawn && 'opened' in drawn && drawn.opened?.completed_at, 5);
        assert.deepEqual(bodies, [OWN_PLAN]);
        assert.deepEqual([...ever].sort(), [RUN_PLAN, OWN_PLAN], `${CLOSED} is in the list and nobody follows it`);
    } finally {
        transport.dispose();
        mock.timers.reset();
        Object.assign(globalThis, saved);
    }
});
