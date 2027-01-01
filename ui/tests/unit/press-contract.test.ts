/**
 * Every client that sends a press of the operator, which the bridge applies, under one contract (`press-fate.ts`): an answer that
 * never came, a server error and a bridge that restarted under the press are never said to have changed nothing, and no press is
 * sent twice after it may have landed. A new client fails the first test until it stands in `PRESSES`.
 *
 * That a press names the revision it was drawn from: `schemas/tests/press-names.test.ts`. That none lands on what was replaced
 * under the finger: `tests/components/replaced-card.spec.ts`.
 */
import { readFileSync, readdirSync } from 'node:fs';
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { z } from 'zod';

import { press_cloud } from '../../src/agent-rack/devices-client.ts';
import { decision_notice, launch_failure_text, post_decision, post_lead_launch } from '../../src/agent-rack/lead-client.ts';
import { plan_press_failure, post_plan_ask, post_plan_complete, post_plan_forget } from '../../src/agent-rack/plan-client.ts';
import { press_fate } from '../../src/agent-rack/press-fate.ts';
import { create_review_owner } from '../../src/agent-rack/review-client.ts';
import { create_section_reads, read_failure } from '../../src/agent-rack/section-reads.ts';
import { create_votes_owner, votes_press } from '../../src/agent-rack/votes-client.ts';
import type { BaseUrl, FetchImpl } from '../../src/agent-rack/worktree-client.ts';
import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { send_map } from '../../src/project-map/client.ts';
import { operator_write } from '../../src/settings/bridge-call.ts';
import { settle } from '../section-rack.ts';

const UI = new URL('../../', import.meta.url);
const read_text = (path: string): string => readFileSync(new URL(path, UI), 'utf8');
const VOTES = JSON.parse(read_text('../schemas/tests/fixtures/votes.json')).status_replies[0];

/** One press over `fetch_impl`, and what the operator is told of it. */
type Press = (base_url: BaseUrl, fetch_impl: FetchImpl) => Promise<string | null | undefined>;
/** A client that cannot be driven here: the test of its own that shows the same. */
type Held = { test: string; of: string };

const quiet = { on_change: () => {}, visible: () => true, set_interval: () => 0 as never, clear_interval: () => {} };
const refusals = z.object({ code: z.string().optional(), error: z.string() });

/** `run` in a page of the bridge at `base`, for a client that takes neither. */
async function on_page<T>(base: BaseUrl, impl: FetchImpl, run: () => Promise<T>): Promise<T> {
    const saved = globalThis.fetch;
    globalThis.fetch = impl as typeof fetch;
    set_bridge_origin(new URL(base('/')).origin);
    try {
        return await run();
    } finally {
        globalThis.fetch = saved;
    }
}

const PRESSES: Record<string, Record<string, Press> | Held> = {
    'agent-rack/lead-client.ts': {
        answer: async (base, impl) => decision_notice(await post_decision(base, { verb: 'answer', key: 'D1', kind: 'keep' }, impl)),
        launch: async (base, impl) => {
            const result = await post_lead_launch(base, { profile: 'auto' }, impl);
            return result.ok ? null : launch_failure_text(result);
        },
    },
    'agent-rack/devices-client.ts': { start: (base, impl) => press_cloud(base, 'start', impl) },
    // The findings, lessons, fixes and playbooks clients send through it, and read a failure with `read_failure`.
    'agent-rack/section-reads.ts': {
        press: async (base_url, fetch_impl) => {
            const nothing = () => {};
            const reads = create_section_reads({
                ...quiet, base_url, fetch_impl, refusals, enabled: () => true, on_failure: nothing, pace: () => 1000, poll: nothing,
                signature: () => '', forget: nothing, forget_count: nothing,
            });
            const posted = await reads.post('/x/action', {});
            assert.ok(posted && 'status' in posted);
            return read_failure(refusals, posted.status, posted.body, 'Nobody knows whether it landed').error;
        },
    },
    'agent-rack/review-client.ts': {
        cancel: async (base_url, fetch_impl) => {
            const owner = create_review_owner({ ...quiet, base_url, fetch_impl });
            owner.act(JSON.stringify({ do: 'read', id: 'audit-000000000001' }));
            owner.act(JSON.stringify({ do: 'send', action: { action: 'cancel', id: 'audit-000000000001' } }));
            await settle();
            const outcome = owner.view()?.outcome;
            owner.dispose();
            return outcome && 'error' in outcome ? outcome.error : null;
        },
    },
    'agent-rack/votes-client.ts': {
        on: async (base_url, fetch_impl) => {
            let said: string | null = null;
            const owner = create_votes_owner({ ...quiet, base_url, fetch_impl, on_failure: (message) => (said = message) });
            await settle();
            owner.act(votes_press('kev', true));
            await settle();
            owner.dispose();
            return said;
        },
    },
    'project-map/client.ts': {
        operator: (base, impl) => on_page(base, impl, () => send_map({}, true, new AbortController().signal).then(() => null, String)),
    },
    'settings/bridge-call.ts': {
        write: (base, impl) =>
            on_page(base, impl, async () => {
                const result = await operator_write('/x', {}, z.unknown(), 'an answer');
                return result.ok ? null : result.error;
            }),
    },
    'agent-rack/settings-requests-client.ts': {
        test: 'tests/unit/settings-requests-client.test.ts',
        of: 'that landed in an outage keeps its card until the bridge says so',
    },
    'agent-rack/ForYouCard.vue': { test: 'tests/components/for-you.spec.ts', of: 'a failed write leaves the task visible' },
};

/** Presses that need no secret. Nothing in the source marks one, so a card that grows one is added by hand. */
const PLAIN: Record<string, Record<string, Press>> = {
    'agent-rack/plan-client.ts': {
        complete: async (base, impl) => {
            const press = { key: 'a'.repeat(16), completed: true };
            return plan_press_failure(press, await post_plan_complete(base, press, impl));
        },
        ask: async (base, impl) => {
            const result = await post_plan_ask(base, { kind: 'new', about: 'a faster load', new_session: {} }, impl);
            return result.ok ? null : result.error;
        },
        forget: async (base, impl) => plan_press_failure('forget', await post_plan_forget(base, 'a'.repeat(16), impl)),
    },
};

type Sent = { secret: string | null };
/** A bridge that applies a press and then answers as `answer` says. Its secret is one that no other bridge of this file has. */
let bridges = 0;
function bridge_that(answer: (sent: readonly Sent[]) => Response) {
    const origin = `http://press-${++bridges}.test:7682`;
    const sent: Sent[] = [];
    const secrets = ['a', 'b'].map((letter) => `${letter}${bridges}`.padEnd(43, letter));
    const state = { secret: 0 };
    const fetch_impl: FetchImpl = async (input, init) => {
        const { pathname } = new URL(String(input));
        if (pathname === '/decision-secret') return Response.json({ secret: secrets[state.secret] });
        if (init?.method !== 'POST') return Response.json(pathname === '/plugin/laya/votes' ? VOTES : {});
        sent.push({ secret: new Headers(init.headers).get('x-vc-decision-secret') });
        return answer(sent);
    };
    return { base_url: (path: string) => origin + path, fetch_impl, sent, secrets, restart: () => (state.secret = 1) };
}
const lost = (): Response => {
    throw new TypeError('fetch failed');
};
const SAYS_NOTHING_CHANGED = /\bnot (recorded|started|saved|sent|applied|landed)\b|nothing (was )?(changed|stored)|\brefused\b|unchanged/i;
const SAYS_NOBODY_KNOWS = /\bmay (have|not have|be)\b|nobody knows/i;
/** What these hand on is a failure, and each page that sent the press words it. */
const WORDED_BY_THE_PAGE = new Set(['project-map/client.ts', 'settings/bridge-call.ts']);

test('every client that sends a press with the operator’s secret is held to the contract', () => {
    const sources = readdirSync(new URL('src', UI), { recursive: true, encoding: 'utf8' }).filter((path) => /\.(ts|vue)$/.test(path));
    const sends = /\b(with_decision_secret|post_with_secret|decision_secret_headers)\(/;
    const clients = sources.filter((path) => path !== 'agent-rack/decision-secret.ts' && sends.test(read_text(`src/${path}`)));
    assert.deepEqual(clients.sort(), Object.keys(PRESSES).sort());
    for (const [client, held] of Object.entries(PRESSES)) {
        if ('test' in held) assert.ok(read_text(String(held.test)).includes(String(held.of)), `${client}: ${held.of}`);
    }
});

test('no client sends through the shared reads and reads the failure by itself', () => {
    const sources = readdirSync(new URL('src', UI), { recursive: true, encoding: 'utf8' }).filter((path) => path.endsWith('.ts'));
    const senders = sources.filter((path) => read_text(`src/${path}`).includes('reads.post('));
    assert.ok(senders.length >= 5, senders.join());
    assert.deepEqual(senders.filter((path) => !read_text(`src/${path}`).includes('read_failure(')), []);
});

test('what an answer says: only the route’s own words turn a server error into a refusal', () => {
    assert.deepEqual([200, 201, 403, 409, 500, 503, 0].map((status) => press_fate(status, true)),
        ['landed', 'landed', 'refused', 'refused', 'refused', 'refused', 'unknown']);
    assert.deepEqual([200, 404, 409, 500, 502, 0].map((status) => press_fate(status, false)),
        ['landed', 'refused', 'refused', 'unknown', 'unknown', 'unknown']);
});

for (const [client, presses] of Object.entries({ ...PRESSES, ...PLAIN })) {
    if ('test' in presses) continue;
    const plain = client in PLAIN;
    describe(client, () => {
        for (const [name, press] of Object.entries(presses as Record<string, Press>)) {
            const check = async (bridge: ReturnType<typeof bridge_that>): Promise<Sent[]> => {
                const said = await press(bridge.base_url, bridge.fetch_impl);
                assert.ok(said, 'the operator is told something');
                assert.doesNotMatch(said, SAYS_NOTHING_CHANGED);
                if (!WORDED_BY_THE_PAGE.has(client)) assert.match(said, SAYS_NOBODY_KNOWS);
                // An older bridge may not know a settings route behind the secret, so that one is asked once more without it.
                return client === 'settings/bridge-call.ts' ? bridge.sent.filter(({ secret }) => secret !== null) : bridge.sent;
            };

            test(`${name}: applied, and the answer lost`, async () => {
                assert.equal((await check(bridge_that(lost))).length, 1, 'it is not sent again');
            });

            test(`${name}: a server error that the route did not word`, async () => {
                assert.equal((await check(bridge_that(() => new Response('<h1>oops</h1>', { status: 500 })))).length, 1);
            });

            if (plain) continue;
            test(`${name}: a bridge that restarted before it, and again under it`, async () => {
                const bridge = bridge_that((sent) => {
                    if (sent.length > 1) return lost();
                    bridge.restart();
                    return Response.json({ ok: false, error: 'not the operator' }, { status: 403 });
                });
                assert.deepEqual((await check(bridge)).map(({ secret }) => secret), bridge.secrets);
            });
        }
    });
}
