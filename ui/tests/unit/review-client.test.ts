/**
 * The rack's reviews owner (`review-client.ts`): what it may ask and when, which offer a START is sent for, the answers
 * it must drop, and what an action's answer means. The owner runs against a scripted fetch whose answers a test releases
 * one at a time, so a reply can land after another session was picked, a fold or a hidden page.
 *
 * Wire shapes come from the schemas' own fixture (`schemas/tests/fixtures/reviews.json`).
 */
import { afterEach, describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import type { ReviewAction, ReviewDetailReply, ReviewOffer, ReviewPullOffer, ReviewStatus, ReviewTarget } from '@tldrack/schemas/reviews.ts';

import {
    REVIEWS_OPEN_POLL_MS,
    REVIEWS_REST_POLL_MS,
    REVIEWS_RUNNING_POLL_MS,
    REVIEWS_WORK_TIMEOUT_MS,
    create_review_owner,
    parse_reviews_command,
    type ReviewsCommand,
    type ReviewsPanel,
    type ReviewsView,
} from '../../src/agent-rack/review-client.ts';
import {
    branch_text, first_pick, head_and_rest, pull_text, scope_text, subject_text, tone_of, unread_text, verdict_of,
    cannot_rerun,
    cannot_start,
    freshness_text,
    limits_text,
    outcome_text,
    save_text,
    status_text,
    unsaved_text,
    usage_text,
} from '../../src/agent-rack/review-view.ts';
import { reviewable_lineage, type RackPayload } from '../../src/engine/terminal/rack-view.ts';
import type { FetchImpl } from '../../src/agent-rack/worktree-client.ts';

// ── wire fixtures ───────────────────────────────────────────────────────────

const fixture = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/reviews.json', import.meta.url), 'utf8')) as {
    audits: Record<string, ReviewDetailReply & { review: ReviewStatus }>;
    capability: { reply: unknown }[];
    offers: { reply: ReviewOffer }[];
    actions: { note: string; request: ReviewAction; status: number; reply: { review?: ReviewStatus; offer?: ReviewOffer; error?: string } }[];
};
const [CAN, NO_LOGIN, OFF] = fixture.capability.map(({ reply }) => reply);
type Ready = ReviewOffer & { state: 'ready' };
const [READY, NARROW, BUSY, BRANCHED] = fixture.offers.map(({ reply }) => reply) as [Ready, ReviewOffer & { state: 'narrow' }, ReviewOffer, Ready];
const { clean, running, reserved, unsaved, stale, source_gone, missing_proof, cancelled, evidence_missing } = fixture.audits;
const A = READY.target.lineage;
const B = 'b0b0b0b0-0000-4000-8000-00000000000b';
/** The same offer with no review of it yet. */
const FRESH: ReviewOffer = { ...READY, latest: null };
const of = (lineage: string, target: ReviewTarget = READY.target): ReviewTarget => ({ ...target, lineage });
const page = (reviews: ReviewStatus[], next_before: number | null = null) => ({ reviews, next_before });
const START: ReviewAction = { action: 'start', target: READY.target, model: 'opus' };
const SECRET = { secret: 'a'.repeat(64) };

// ── a scripted bridge ───────────────────────────────────────────────────────

interface Request {
    path: string;
    query: Record<string, string>;
    init: RequestInit | undefined;
    release: (response: Response | Promise<Response>) => void;
}

async function settle(): Promise<void> {
    for (let i = 0; i < 8; i++) await new Promise((resolve) => setImmediate(resolve));
}

const cleanups: Array<() => void> = [];
afterEach(() => {
    for (const cleanup of cleanups.splice(0)) cleanup();
});
let bridges = 0;

function rack() {
    const saved = { document: globalThis.document, window: globalThis.window };
    let shown: (() => void) | null = null;
    const page_state = {
        hidden: false,
        addEventListener: (_: string, listener: () => void) => void (shown = listener),
        removeEventListener: () => void (shown = null),
    };
    Object.assign(globalThis, { document: page_state, window: { addEventListener: () => {}, removeEventListener: () => {} } });
    // The decision secret is cached per bridge per document, so each test has a bridge of its own.
    const bridge = `http://reviews-${++bridges}.test:7682`;
    const log: Request[] = [];
    const waiting: Request[] = [];
    const timers = new Map<number, { fn: () => void; ms: number }>();
    const state = { changes: 0, timer: 0 };
    const fetch_impl: FetchImpl = (input, init) =>
        new Promise((release) => {
            const url = new URL(String(input));
            const request = { path: url.pathname, query: Object.fromEntries(url.searchParams), init, release };
            log.push(request);
            waiting.push(request);
        });
    const owner = create_review_owner({
        base_url: (path) => `${bridge}${path}`,
        fetch_impl,
        on_change: () => void (state.changes += 1),
        set_interval: (fn, ms) => {
            timers.set(++state.timer, { fn, ms });
            return state.timer as unknown as ReturnType<typeof setInterval>;
        },
        clear_interval: (handle) => void timers.delete(handle as unknown as number),
    });
    cleanups.push(() => {
        owner.dispose();
        Object.assign(globalThis, saved);
    });
    function take(path: string, match: Record<string, string | undefined> = {}): Request {
        const at = waiting.findIndex((one) => one.path === path && Object.entries(match).every(([name, value]) => one.query[name] === value));
        assert.notEqual(at, -1, `${path} ${JSON.stringify(match)} is waiting among ${waiting.map((one) => one.path).join(' ')}`);
        return waiting.splice(at, 1)[0]!;
    }
    async function answer(path: string, body: unknown, status = 200, match?: Record<string, string | undefined>): Promise<Request> {
        const request = take(path, match);
        request.release(new Response(JSON.stringify(body), { status }));
        await settle();
        return request;
    }
    const view = (): ReviewsView => {
        const now = owner.view();
        assert.ok(now, 'the bridge has the routes');
        return now;
    };
    return {
        owner,
        log,
        waiting,
        state,
        answer,
        view,
        page: page_state,
        panel: (): ReviewsPanel => {
            const { panel } = view();
            assert.ok(panel, 'the section is open');
            return panel;
        },
        fail: async (path: string) => {
            take(path).release(Promise.reject(new TypeError('Failed to fetch')));
            await settle();
        },
        act: async (command: ReviewsCommand) => {
            owner.act(JSON.stringify(command));
            await settle();
        },
        poll: async () => {
            for (const { fn } of Array.from(timers.values())) fn();
            await settle();
        },
        paces: () => [...timers.values()].map(({ ms }) => ms),
        come_back: async () => {
            page_state.hidden = false;
            shown?.();
            await settle();
        },
        posts: () => log.filter((one) => one.init?.method === 'POST').map((one) => JSON.parse(String(one.init?.body)) as unknown),
    };
}
type Rack = ReturnType<typeof rack>;

/** Folded, with everything answered. */
async function folded(recent: ReviewStatus[] = [], can: unknown = CAN): Promise<Rack> {
    const r = rack();
    await r.answer('/reviews/capability', can);
    await r.answer('/reviews', page(recent));
    return r;
}

/** Everything a poll of an open section asks for, answered. */
async function answer_open(r: Rack, lineage: string, offer: ReviewOffer | null, own: ReviewStatus[] = [], can: unknown = CAN): Promise<void> {
    await r.answer('/reviews/capability', can);
    await r.answer('/reviews', page(own), 200, { lineage: undefined });
    await r.answer('/reviews', page(own), 200, { lineage });
    if (offer) await r.answer('/reviews/offer', offer, 200, { lineage });
}

/** REVIEW pressed on session A, its offer read. */
async function offered(offer: ReviewOffer = FRESH, own: ReviewStatus[] = [], can: unknown = CAN): Promise<Rack> {
    const r = await folded(own, can);
    await r.act({ do: 'open', lineage: A });
    await answer_open(r, A, offer, own, can);
    return r;
}

/** `action` pressed, the secret handed out and the POST answered. */
async function acted(r: Rack, action: ReviewAction, body: unknown, status = 200): Promise<void> {
    await r.act({ do: 'send', action });
    await r.answer('/decision-secret', SECRET);
    await r.answer('/reviews/action', body, status);
}
const done = (review: ReviewStatus, started = true) => ({ ok: true, started, review });

// ── folded ──────────────────────────────────────────────────────────────────

describe('folded', () => {
    test('it asks whether it can and which reviews there are, and never for a report or an offer', async () => {
        const r = await folded([unsaved.review]);
        assert.equal(r.view().panel, null);
        assert.deepEqual(r.view().recent, [unsaved.review]);
        assert.deepEqual(r.paces(), [REVIEWS_REST_POLL_MS]);
        await r.poll();
        await r.answer('/reviews', page([unsaved.review]));
        assert.deepEqual([...new Set(r.log.map((one) => one.path))], ['/reviews/capability', '/reviews']);
        assert.ok(r.log.every((one) => one.query.id === undefined && (one.init?.method ?? 'GET') === 'GET'));
    });

    test('an older bridge is asked for one route, grows nothing, and is asked again when the page is come back to', async () => {
        const r = rack();
        assert.equal(r.owner.view(), undefined, 'not known yet');
        await r.answer('/reviews/capability', { error: 'not found' }, 404);
        assert.equal(r.owner.view(), undefined);
        assert.deepEqual(r.paces(), []);
        assert.equal(r.log.length, 1);
        await r.come_back();
        await r.answer('/reviews/capability', CAN);
        await r.answer('/reviews', page([]));
        assert.equal(r.view().capability.status, 'ready');
    });

    test('a hidden page asks nothing, and an answer that lands while it is hidden is not used', async () => {
        const r = await folded();
        await r.poll();
        r.page.hidden = true;
        await r.answer('/reviews', page([clean.review]));
        assert.deepEqual(r.view().recent, []);
        const before = r.log.length;
        await r.poll();
        assert.equal(r.log.length, before);
        await r.come_back();
        await r.answer('/reviews/capability', CAN);
        await r.answer('/reviews', page([clean.review]));
        assert.equal(r.view().recent.length, 1);
    });

    test('a running review is polled faster, until it ends; only a change repaints', async () => {
        const r = await folded([running.review]);
        assert.deepEqual(r.paces(), [REVIEWS_RUNNING_POLL_MS]);
        const before = r.state.changes;
        await r.poll();
        const later = { ...running.review, freshness: { ...running.review.freshness, checked_at: running.review.freshness.checked_at + 9 } };
        await r.answer('/reviews', page([later]));
        assert.equal(r.state.changes, before, 'only the time it was checked at moved');
        await r.poll();
        await r.answer('/reviews', page([unsaved.review]));
        assert.equal(r.state.changes, before + 1);
        assert.deepEqual(r.paces(), [REVIEWS_REST_POLL_MS]);
    });

    test('offline keeps what was read and says so once the section is open', async () => {
        const r = await folded([clean.review]);
        await r.act({ do: 'open' });
        await r.fail('/reviews/capability');
        await r.fail('/reviews');
        assert.deepEqual(r.view().recent, [clean.review]);
        assert.equal(r.view().capability.status, 'failed');
        assert.deepEqual([r.panel().list.status, r.panel().list.error], ['failed', 'the bridge did not answer']);
    });
});

// ── the offer ───────────────────────────────────────────────────────────────

describe('the offer', () => {
    test('two sessions picked quickly: the first one’s late offer is dropped', async () => {
        const r = await folded();
        await r.act({ do: 'open', lineage: A });
        await r.answer('/reviews/capability', CAN);
        await r.act({ do: 'open', lineage: B });
        await r.answer('/reviews/offer', FRESH, 200, { lineage: A });
        assert.equal(r.panel().source?.lineage, B);
        assert.equal(r.panel().source?.offer, null);
        await r.answer('/reviews', page([]), 200, { lineage: undefined });
        await r.answer('/reviews', page([]), 200, { lineage: A });
        await answer_open(r, B, { ...FRESH, target: of(B) } as ReviewOffer);
        assert.deepEqual(r.panel().source?.targets.map(({ target }) => target.lineage), [B]);
        // And the first one's START, had it been pressed late, is not sent.
        await r.act({ do: 'send', action: START });
        assert.deepEqual(r.posts(), []);
    });

    test('it is waited for alone: the polls go on beside it, and none asks for it again', async () => {
        const r = await folded([running.review]);
        await r.act({ do: 'open', lineage: A });
        await r.answer('/reviews/capability', CAN);
        await r.answer('/reviews', page([running.review]), 200, { lineage: undefined });
        await r.answer('/reviews', page([]), 200, { lineage: A });
        assert.equal(r.panel().source?.status, 'loading');
        assert.equal(r.panel().list.status, 'ready');
        await r.poll();
        await r.answer('/reviews', page([unsaved.review]), 200, { lineage: undefined });
        await r.answer('/reviews', page([]), 200, { lineage: A });
        assert.deepEqual(r.view().recent, [unsaved.review], 'a running review is followed meanwhile');
        await r.come_back();
        await r.answer('/reviews/capability', CAN);
        assert.equal(r.log.filter((one) => one.path === '/reviews/offer').length, 1);
        await r.answer('/reviews/offer', FRESH);
        assert.equal(r.panel().source?.status, 'ready');
        assert.equal(r.panel().source?.targets.length, 1);
    });

    test('an offer that fails is asked for again, and one that lands on a hidden page is not used', async () => {
        const r = await folded();
        await r.act({ do: 'open', lineage: A });
        await answer_open(r, A, null);
        await r.fail('/reviews/offer');
        assert.equal(r.panel().source?.status, 'failed');
        await r.poll();
        r.page.hidden = true;
        await r.answer('/reviews/offer', FRESH);
        assert.equal(r.panel().source?.offer, null);
        await r.come_back();
        await answer_open(r, A, FRESH);
        assert.equal(r.panel().source?.status, 'ready');
    });

    test('the bridge has longer for an offer and an action than for a read', async (t) => {
        const real = AbortSignal.timeout.bind(AbortSignal);
        t.mock.method(AbortSignal, 'timeout', (ms: number) => Object.assign(real(ms), { ms }));
        const r = await offered();
        await acted(r, START, done(reserved.review));
        const given = (path: string) => [...new Set(r.log.filter((one) => one.path === path).map((one) => (one.init!.signal as unknown as { ms: number }).ms))];
        assert.deepEqual(given('/reviews/offer'), [REVIEWS_WORK_TIMEOUT_MS]);
        assert.deepEqual(given('/reviews/action'), [REVIEWS_WORK_TIMEOUT_MS]);
        assert.deepEqual([given('/reviews'), given('/reviews/capability'), given('/decision-secret')], [[2500], [2500], [2500]]);
    });

    test('an offer about another session is not an offer', async () => {
        const r = await folded();
        await r.act({ do: 'open', lineage: B });
        await answer_open(r, B, FRESH);
        assert.equal(r.panel().source?.status, 'failed');
        assert.deepEqual(r.panel().source?.targets, []);
    });

    test('it is pinned: no poll and no return to the page asks again, only a press does', async () => {
        const r = await offered();
        const asked = () => r.log.filter((one) => one.path === '/reviews/offer').length;
        assert.deepEqual(r.paces(), [REVIEWS_OPEN_POLL_MS]);
        await r.poll();
        await r.answer('/reviews', page([]), 200, { lineage: undefined });
        await r.answer('/reviews', page([]), 200, { lineage: A });
        await r.come_back();
        await answer_open(r, A, null);
        assert.equal(asked(), 1);
        await r.act({ do: 'open', lineage: A });
        await r.act({ do: 'open', lineage: A });
        await answer_open(r, A, FRESH);
        assert.equal(asked(), 2, 'the second of two quick presses asks nothing more');
        assert.equal(r.panel().source?.asked, 2);
    });

    test('a turn that is not over is asked again by itself, and cannot be started', async () => {
        const r = await offered(BUSY);
        await r.act({ do: 'send', action: START });
        assert.deepEqual(r.posts(), []);
        await r.poll();
        await r.answer('/reviews', page([]), 200, { lineage: undefined });
        await r.answer('/reviews', page([]), 200, { lineage: A });
        await r.answer('/reviews/offer', FRESH);
        assert.equal(r.panel().source?.targets.length, 1);
    });

    test('narrower parts are offered with what each leaves out, and the whole turn is not', async () => {
        const r = await offered(NARROW);
        const { targets } = r.panel().source!;
        assert.deepEqual(targets.map(({ target, leaves_out }) => [target.scope, leaves_out]), NARROW.choices.map(({ target, leaves_out }) => [target.scope, leaves_out]));
        await r.act({ do: 'send', action: START });
        assert.deepEqual(r.posts(), []);
        const part = { ...START, target: NARROW.choices[1]!.target } as ReviewAction;
        await r.act({ do: 'send', action: part });
        await r.answer('/decision-secret', SECRET);
        assert.deepEqual(r.posts(), [part]);
    });

    test('a branch is offered first and its last turn after it, and START sends the one that was picked', async () => {
        const branch = BRANCHED.branch!;
        for (const target of [branch.target, BRANCHED.target]) {
            const r = await offered(BRANCHED);
            assert.deepEqual(r.panel().source?.targets.map((one) => [one.target, one.tasks]), [[branch.target, branch.tasks], [BRANCHED.target, BRANCHED.tasks]]);
            assert.deepEqual(r.posts(), [], 'an offer sends nothing');
            await r.act({ do: 'send', action: { ...START, target } });
            await r.answer('/decision-secret', SECRET);
            assert.deepEqual(r.posts(), [{ ...START, target }]);
        }
    });

    test('a branch that has a review is not started again, and its last turn can be', async () => {
        const r = await offered({ ...BRANCHED, branch: { ...BRANCHED.branch!, latest: running!.review.id } }, []);
        await r.act({ do: 'send', action: { ...START, target: BRANCHED.branch!.target } });
        assert.deepEqual(r.posts(), []);
        await r.act({ do: 'send', action: START });
        await r.answer('/decision-secret', SECRET);
        assert.deepEqual(r.posts(), [START]);
    });

    test('work that has a review shows it, wherever it was read from, and is not started again', async () => {
        const r = await offered(READY, []);
        assert.deepEqual(r.panel().source?.targets[0]?.latest, READY.latest);
        await r.act({ do: 'send', action: START });
        assert.deepEqual(r.posts(), []);
        // No page brought it, so it is asked for by its id: one status, no report.
        await r.answer('/reviews/status', { review: running.review }, 200, { id: READY.latest! });
        assert.deepEqual(r.panel().source?.targets[0]?.review, running.review);
    });

    test('a review the store no longer has does not block a start', async () => {
        const r = await offered(READY, []);
        await r.answer('/reviews/status', { review: null });
        assert.equal(r.panel().source?.targets[0]?.latest, null);
    });

    test('off, as on every new rack: nothing is drawn, and only the capability is asked', async () => {
        const r = rack();
        await r.answer('/reviews/capability', OFF);
        await r.poll();
        await r.fail('/reviews/capability');
        await r.act({ do: 'send', action: START });
        assert.equal(r.owner.view(), undefined, 'a bridge that hiccups does not bring the section');
        assert.deepEqual([...new Set(r.log.map((one) => one.path))], ['/reviews/capability']);
        assert.deepEqual(r.paces(), [REVIEWS_REST_POLL_MS]);
        await r.poll();
        await r.answer('/reviews/capability', CAN);
        await r.answer('/reviews', page([clean!.review]));
        assert.equal(r.view().recent.length, 1, 'switched on since');
    });

    test('a first read that fails says nothing about the switch: only the capability is asked, until it answers', async () => {
        for (const [can, more] of [[OFF, []], [CAN, ['/reviews']]] as const) {
            const r = rack();
            await r.fail('/reviews/capability');
            await r.poll();
            await r.answer('/reviews/capability', { error: 'busy' }, 500);
            assert.equal(r.owner.view(), undefined, 'not known yet');
            assert.deepEqual(r.paces(), [REVIEWS_REST_POLL_MS]);
            await r.poll();
            await r.answer('/reviews/capability', can);
            const asked = r.log.map((one) => one.path);
            assert.deepEqual(asked, [...Array<string>(3).fill('/reviews/capability'), ...more]);
        }
    });

    test('switched off meanwhile: the section and every review held are gone, whichever answer says so', async () => {
        const refused = { ok: false, code: 'unavailable', error: 'Adversarial review is off', reason: 'off' };
        const polled = await offered(FRESH, [clean!.review]);
        await polled.poll();
        await polled.answer('/reviews', refused, 503, { lineage: undefined });
        await polled.answer('/reviews', refused, 503, { lineage: A });
        assert.equal(polled.owner.view(), undefined);
        await polled.poll();
        await polled.answer('/reviews/capability', CAN);
        await polled.answer('/reviews', page([]));
        assert.deepEqual([polled.view().panel, polled.view().recent], [null, []]);

        const pressed = await offered();
        await pressed.act({ do: 'send', action: START });
        await pressed.answer('/decision-secret', SECRET);
        await pressed.answer('/reviews/action', refused, 503);
        assert.equal(pressed.owner.view(), undefined);
    });

    test('a bridge that cannot run one never gets a start', async () => {
        const r = await offered(FRESH, [], NO_LOGIN);
        await r.act({ do: 'send', action: START });
        assert.deepEqual(r.posts(), []);
        assert.match(cannot_start(r.view().capability)!, /no login has been added/);
    });
});

// ── actions ─────────────────────────────────────────────────────────────────

describe('an action', () => {
    test('START sends the offered target once, with the secret, however often it is pressed', async () => {
        const r = await offered();
        await r.act({ do: 'send', action: START });
        await r.act({ do: 'send', action: START });
        assert.equal(r.view().outcome?.status, 'sending');
        await r.answer('/decision-secret', SECRET);
        await r.act({ do: 'send', action: START });
        const post = await r.answer('/reviews/action', done(reserved.review));
        assert.ok(Object.values(post.init?.headers as Record<string, string>).includes(SECRET.secret));
        assert.deepEqual(r.posts(), [START]);
        assert.deepEqual(r.view().outcome, { action: 'start', target: A, status: 'done', id: reserved.review.id, started: true });
        // Shown at once, and pressed again it is still one.
        assert.equal(r.panel().source?.targets[0]?.review?.id, reserved.review.id);
        assert.equal(r.view().recent[0]?.id, reserved.review.id);
        await r.act({ do: 'send', action: START });
        assert.equal(r.posts().length, 1);
    });

    test('work that moved comes back as the offer it is now, and nothing is started for the operator', async () => {
        const r = await offered();
        const moved: ReviewOffer = { ...READY, target: { ...READY.target, turn: 'turn-a-5' }, latest: null };
        await acted(r, START, { ok: false, code: 'stale_target', error: 'the work moved', offer: moved }, 409);
        assert.equal(r.view().outcome?.status, 'conflict');
        assert.equal(r.panel().source?.targets[0]?.target.turn, 'turn-a-5');
        await answer_open(r, A, null);
        await r.act({ do: 'send', action: START });
        assert.equal(r.posts().length, 1, 'the old target is not on offer any more');
    });

    test('a 403 is sent again once with a fresh secret, and then it is refused', async () => {
        const r = await offered();
        await r.act({ do: 'send', action: START });
        await r.answer('/decision-secret', SECRET);
        await r.answer('/reviews/action', { ok: false, code: 'not_operator', error: 'no secret' }, 403);
        await r.answer('/decision-secret', { secret: 'b'.repeat(64) });
        await r.answer('/reviews/action', { ok: false, code: 'not_operator', error: 'no secret' }, 403);
        assert.equal(r.view().outcome?.status, 'refused');
        assert.equal(r.posts().length, 2);
    });

    test('a refusal with a reason closes the starts; no answer, a bad one or another review’s is not confirmed', async () => {
        const r = await offered();
        await acted(r, START, { ok: false, code: 'unavailable', reason: 'plan_window', error: 'stopped' }, 503);
        assert.deepEqual(r.view().capability, { status: 'ready', capability: { state: 'unavailable', reason: 'plan_window' } });
        assert.match(outcome_text(r.view().outcome)!, /^Not started: the plan is close to its usage limit/);
        for (const [body, status] of [[done({ ...reserved.review, target: of(B) }), 200], [{ ok: true }, 200], [{}, 500]] as const) {
            const next = await offered();
            await acted(next, START, body, status);
            assert.equal(next.view().outcome?.status, 'unknown', JSON.stringify(body).slice(0, 40));
        }
        const lost = await offered();
        await lost.act({ do: 'send', action: START });
        await lost.answer('/decision-secret', SECRET);
        await lost.fail('/reviews/action');
        assert.equal(lost.view().outcome?.status, 'unknown');
    });

    test('CANCEL goes to the running one only, from a folded section too', async () => {
        const r = await folded([running.review]);
        const cancel: ReviewAction = { action: 'cancel', id: running.review.id };
        const ended: ReviewStatus = { ...running.review, state: 'incomplete', reason: 'cancelled', ended_at: running.review.requested_at + 20 };
        await acted(r, cancel, done(ended, false));
        assert.equal(r.view().recent[0]?.reason, 'cancelled');
        await r.act({ do: 'send', action: cancel });
        assert.deepEqual(r.posts(), [cancel]);
    });

    test('SAVE AGAIN sends what is unsaved and never runs the reviewer; RUN AGAIN is followed to its new review', async () => {
        const r = await folded([unsaved.review]);
        await r.act({ do: 'read', id: unsaved.review.id });
        await acted(r, { action: 'retry_save', id: unsaved.review.id }, done(stale.review, false));
        await r.act({ do: 'send', action: { action: 'retry_save', id: unsaved.review.id } });
        assert.deepEqual(r.posts(), [{ action: 'retry_save', id: unsaved.review.id }], 'all are saved now');
        const again: ReviewStatus = { ...reserved.review, id: 'audit-000000000007', seq: 7, attempt: 4, rerun_of: unsaved.review.id };
        const other = await folded([unsaved.review]);
        await other.act({ do: 'read', id: unsaved.review.id });
        await acted(other, { action: 'rerun', id: unsaved.review.id, model: 'opus' }, done(again));
        assert.equal(other.panel().report?.id, again.id);
    });
});

// ── the report ──────────────────────────────────────────────────────────────

describe('a report', () => {
    test('it is read whole once, its status goes on being read, and folding forgets it', async () => {
        const r = await folded([unsaved.review]);
        await r.act({ do: 'read', id: unsaved.review.id });
        await r.answer('/reviews/capability', CAN);
        await r.answer('/reviews', page([unsaved.review]), 200, { id: undefined });
        const { note: _, ...detail } = unsaved as unknown as Record<string, unknown>;
        await r.answer('/reviews', detail, 200, { id: unsaved.review.id });
        assert.deepEqual(r.panel().report?.report, unsaved.report);
        await r.poll();
        await r.answer('/reviews', page([unsaved.review]));
        await r.answer('/reviews/status', { review: stale.review });
        assert.equal(r.panel().report?.review?.freshness.state, 'stale');
        assert.deepEqual(r.panel().report?.report, unsaved.report);
        await r.act({ do: 'fold' });
        assert.ok(!JSON.stringify(r.view()).includes(unsaved.report!.concerns[0]!.description));
    });

    test('one that is still running gets its report when it ends', async () => {
        const r = await folded([running.review]);
        await r.act({ do: 'read', id: running.review.id });
        await r.answer('/reviews/capability', CAN);
        await r.answer('/reviews', page([running.review]), 200, { id: undefined });
        await r.answer('/reviews', { review: running.review, report: null }, 200, { id: running.review.id });
        await r.poll();
        await r.answer('/reviews', page([unsaved.review]));
        await r.answer('/reviews/status', { review: unsaved.review });
        await r.poll();
        await r.answer('/reviews', page([unsaved.review]), 200, { id: undefined });
        await r.answer('/reviews', { review: unsaved.review, report: unsaved.report }, 200, { id: unsaved.review.id });
        assert.deepEqual(r.panel().report?.report, unsaved.report);
    });

    test('one the store does not have, and one that cannot be read, are told apart', async () => {
        const r = await folded();
        await r.act({ do: 'read', id: clean.review.id });
        await r.answer('/reviews/capability', CAN);
        await r.answer('/reviews', page([]), 200, { id: undefined });
        await r.fail('/reviews');
        assert.equal(r.panel().report?.status, 'failed');
        await r.poll();
        await r.answer('/reviews', page([]), 200, { id: undefined });
        await r.answer('/reviews', { review: null, report: null }, 200, { id: clean.review.id });
        assert.equal(r.panel().report?.status, 'gone');
        await r.act({ do: 'unread' });
        assert.equal(r.panel().report, null);
    });

    test('MORE adds the next older page', async () => {
        const older: ReviewStatus = { ...clean.review, seq: 1 };
        const newer: ReviewStatus = { ...unsaved.review, seq: 6 };
        const r = await folded();
        await r.act({ do: 'open' });
        await r.answer('/reviews/capability', CAN);
        await r.answer('/reviews', page([newer], 6));
        assert.equal(r.panel().list.more, true);
        await r.poll();
        await r.fail('/reviews');
        assert.deepEqual([r.panel().list.status, r.panel().list.more], ['failed', true], 'what was read still has older ones');
        await r.poll();
        await r.answer('/reviews', page([newer], 6));
        await r.act({ do: 'more' });
        await r.act({ do: 'more' });
        await r.answer('/reviews', page([older]), 200, { before: '6' });
        assert.deepEqual(r.panel().list.reviews.map(({ seq }) => seq), [6, 1]);
        assert.equal(r.panel().list.more, false);
        assert.equal(r.waiting.length, 0);
    });

    test('MORE that is pressed while the list cannot be read says so, and its page comes after the next good read', async () => {
        const older: ReviewStatus = { ...clean.review, seq: 1 };
        const newer: ReviewStatus = { ...unsaved.review, seq: 6 };
        const r = await folded();
        await r.act({ do: 'open' });
        await r.answer('/reviews/capability', CAN);
        const list = () => [r.panel().list.status, r.panel().list.more_loading, r.panel().list.reviews.map(({ seq }) => seq)];
        // Before it was read at all.
        await r.act({ do: 'more' });
        assert.deepEqual(list(), ['loading', true, []]);
        await r.answer('/reviews', page([newer], 6));
        await r.answer('/reviews', page([newer], 6), 200, { before: '6' });
        assert.deepEqual(list(), ['ready', false, [6]]);
        await r.poll();
        await r.fail('/reviews');
        await r.act({ do: 'more' });
        assert.deepEqual(list(), ['failed', true, [6]]);
        assert.equal(r.waiting.length, 0, 'nothing is asked until the list is read again');
        await r.poll();
        await r.fail('/reviews');
        assert.deepEqual(list(), ['failed', true, [6]]);
        await r.poll();
        await r.answer('/reviews', page([newer], 6));
        await r.answer('/reviews', page([older]), 200, { before: '6' });
        assert.deepEqual(list(), ['ready', false, [6, 1]]);
        await r.act({ do: 'more' });
        assert.deepEqual([list()[1], r.waiting.length], [false, 0], 'there is none left to owe');
    });

    test('MORE that was pressed before the list was ever read is over when the list turns out to be whole', async () => {
        const r = await folded();
        await r.act({ do: 'open' });
        await r.answer('/reviews/capability', CAN);
        await r.act({ do: 'more' });
        assert.equal(r.panel().list.more_loading, true);
        await r.answer('/reviews', page([clean.review]));
        const { status, more, more_loading } = r.panel().list;
        assert.deepEqual({ status, more, more_loading }, { status: 'ready', more: false, more_loading: false });
        assert.equal(r.waiting.length, 0, 'no page is asked for that is not there');
    });

    test('an older page whose answer comes too late is asked for again', async () => {
        const older: ReviewStatus = { ...clean.review, seq: 1 };
        const newer: ReviewStatus = { ...unsaved.review, seq: 6 };
        const r = await folded();
        await r.act({ do: 'open' });
        await r.answer('/reviews/capability', CAN);
        await r.answer('/reviews', page([newer], 6));
        await r.act({ do: 'more' });
        await r.act({ do: 'read', id: newer.id });
        await r.answer('/reviews', page([older]), 200, { before: '6' });
        assert.deepEqual([r.panel().list.more_loading, r.panel().list.reviews.length], [true, 1]);
        await r.answer('/reviews/capability', CAN);
        await r.answer('/reviews', page([newer], 6), 200, { id: undefined });
        await r.answer('/reviews', { review: unsaved.review, report: unsaved.report }, 200, { id: newer.id });
        await r.answer('/reviews', page([older]), 200, { before: '6' });
        assert.deepEqual([r.panel().list.more_loading, r.panel().list.reviews.length], [false, 2]);
    });
});

// ── the words, and where REVIEW is offered ──────────────────────────────────

test('what is not known is said, and never as zero or as clean', () => {
    assert.match(usage_text(cancelled.review), /^unknown/);
    assert.match(usage_text(evidence_missing.review), /^nothing/);
    const { usage } = clean.review;
    assert.match(usage_text({ ...clean.review, usage: { ...usage!, list_usd: null, plan: null } }), /list price unknown · plan use unknown$/);
    assert.match(usage_text(clean.review), /5,200 tokens in, 610 out · 2 turns · 0:41 · \$0\.09 at list price · plan at 31% of 5 hours, 12% of 7 days$/);
    assert.match(status_text(clean.review, 0), /^Clean/);
    assert.match(status_text(missing_proof.review, 0), /^No defect found · \d of \d claims? not proven$/);
    assert.equal(status_text(unsaved.review, 0), '2 confirmed defects');
    assert.equal(status_text(running.review, running.review.sent_at! + 65), 'Running · 1:05');
    assert.match(status_text(reserved.review, 0), /^Waiting/);
    assert.equal(unsaved_text(unsaved.review), '2 defects not saved to FINDINGS');
    assert.equal(unsaved_text(clean.review), null);
    assert.match(save_text(unsaved.review.saves[0]), /Shared memory is off/);
    assert.match(save_text(stale.review.saves[0]), /f-000000000001, beside an earlier report/);
    assert.match(limits_text(CAN as Parameters<typeof limits_text>[0]), /at most 5 turns, 3:00 minutes and \$2\.00/);
});

test('work that moved is out of date and not run again; a source that is gone is not known, never current', () => {
    assert.equal(freshness_text(clean.review), null);
    assert.equal(cannot_rerun(clean.review), null);
    assert.match(freshness_text(stale.review)!, /reviewed commit c0c0c0c0c0, and the work is now at commit d1d1d1d1d1/);
    assert.match(cannot_rerun(stale.review)!, /current work instead/);
    assert.match(freshness_text(source_gone.review)!, /not known/);
    assert.match(cannot_rerun(source_gone.review)!, /cannot be run again/);
    const moved = (part: 'turn' | 'evidence' | 'revision') => freshness_text({ ...clean.review, freshness: { state: 'stale', checked_at: 1, moved: part, now: null } });
    assert.match(moved('turn')!, /another turn/);
    assert.match(moved('evidence')!, /read from has changed/);
    assert.match(moved('revision')!, /that is gone/);
});

test('why nothing can start is said, and an outcome is said once', () => {
    const ready = { status: 'ready', capability: CAN } as ReviewsView['capability'];
    for (const status of ['loading', 'missing'] as const) assert.ok(cannot_start({ status }));
    assert.match(cannot_start({ status: 'failed', error: 'x' })!, /x/);
    assert.equal(cannot_start(ready), null);
    const head = { action: 'start', target: A } as const;
    assert.equal(outcome_text(null), null);
    assert.equal(outcome_text({ ...head, status: 'sending' }), 'Sending…');
    assert.equal(outcome_text({ ...head, status: 'done', id: clean.review.id, started: true }), null);
    assert.match(outcome_text({ ...head, status: 'done', id: clean.review.id, started: false })!, /nothing new/);
    assert.match(outcome_text({ ...head, status: 'conflict', code: 'stale_target', error: 'it moved' })!, /it moved/);
    assert.match(outcome_text({ ...head, status: 'unknown', error: 'lost' })!, /^Not confirmed/);
});

test('REVIEW is offered by lineage, for a live agent’s row and nothing else', async () => {
    const r = await folded();
    const row = { session: 's1', live: true, state: 'free', lineage: { id: A } } as const;
    const payload = { reviews: r.view(), sessions: [row, { ...row, session: 's2', profile: 'sh' }, { ...row, session: 's3', live: false }, { ...row, session: 's4', exited: { code: 0 } }, { ...row, session: 'svc-web' }, { session: 's6', live: true, state: 'free' }], profiles: [{ id: 'sh', kind: 'shell' }] } as unknown as RackPayload;
    assert.equal(reviewable_lineage(payload, 's1'), A);
    for (const name of ['s2', 's3', 's4', 'svc-web', 's6', 'nobody', null]) assert.equal(reviewable_lineage(payload, name), null, String(name));
    assert.equal(reviewable_lineage({ ...payload, reviews: undefined }, 's1'), null, 'an older bridge');
});

test('a press is one of the commands, as JSON, and nothing else', () => {
    assert.deepEqual(parse_reviews_command(JSON.stringify({ do: 'open', lineage: A })), { do: 'open', lineage: A });
    for (const { request } of fixture.actions) assert.ok(parse_reviews_command(JSON.stringify({ do: 'send', action: request })), JSON.stringify(request));
    for (const bad of [undefined, 7, '', '{', '"open"', JSON.stringify({ do: 'open', lineage: 'rs-dev-a' }), JSON.stringify({ do: 'open', session: 's1' }), JSON.stringify({ do: 'send', action: { ...START, command: 'ls' } })]) {
        assert.equal(parse_reviews_command(bad), null, String(bad));
    }
});

test('the initial review follows the branch until its own open pull catches up', async () => {
    const source = BRANCHED.branch!;
    const branch = { ...source, target: { ...source.target, revision: 'a'.repeat(40) } };
    const target: ReviewTarget = { ...branch.target, turn: 'pr-17', scope: 'pull_request' };
    const pull: ReviewPullOffer = {
        target, number: 17, title: 'Add a shelf', state: 'open', made: true, base: 'main', commits: 2, files: 3,
        checks: { passed: 2, pending: 1, failed: 1 }, tasks: 1, leaves_out: [], latest: null,
    };
    const offer = { ...BRANCHED, branch, pulls: [pull] };
    const r = await offered(offer);
    const targets = r.panel().source!.targets;
    assert.deepEqual(first_pick(offer, targets)?.target, target);
    assert.deepEqual(first_pick({ ...offer, pulls: [{ ...pull, made: false }] }, targets)?.target, branch.target);
    assert.deepEqual(first_pick({ ...offer, pulls: [{ ...pull, state: 'closed' }] }, targets)?.target, branch.target);
    assert.deepEqual(first_pick({ ...BRANCHED, branch }, targets)?.target, branch.target);
    assert.equal(first_pick(READY, []), null);
    assert.equal(subject_text(target), 'Pull request #17');
    assert.match(scope_text(branch.target), /^The whole branch · /);
    assert.match(branch_text(branch), /changed files? since /);
    assert.equal(pull_text(pull), 'open, into main · 2 commits · 3 changed files · 1 check failed · 1 check not done · 2 checks passed');
    assert.match(pull_text({ ...pull, checks: null }), /no checks$/);
    assert.match(unread_text([{ number: 19, reason: 'too_large' }]), /#19 .*too large/);
});

test('a running review never claims a verdict and uncertainty survives the card summary', () => {
    assert.equal(tone_of(running!.review), 'none');
    assert.equal(verdict_of(running!.review), null);
    const ended = clean!.review;
    assert.ok(ended.counts);
    assert.equal(tone_of(ended), 'good');
    assert.equal(verdict_of(ended)?.head, 'No defect found');
    const unsure = { ...ended, counts: { ...ended.counts, unproven: 1 } };
    assert.equal(tone_of(unsure), 'unsure');
    assert.match(verdict_of(unsure)!.more, /not proven/);
    const bad = { ...ended, counts: { ...ended.counts, defects: 2 } };
    assert.equal(tone_of(bad), 'bad');
    assert.equal(verdict_of(bad)?.head, '2 defects found');
    const title = 'The old branch has already landed.';
    const body = 'Check the branch before starting another run. '.repeat(4).trim();
    assert.deepEqual(head_and_rest('  ' + title), [title, '']);
    assert.deepEqual(head_and_rest(title + ' ' + body), [title, body]);
});
