/**
 * The votes' switches on the rack: when the bridge is asked (`votes-client.ts`), what the button and the panel say of each state
 * (`votes-view.ts`), and that nothing is drawn where no voter can run. Drawn: `tests/components/votes.spec.ts`.
 */
import { readFileSync } from 'node:fs';
import { afterEach, beforeEach, describe, mock, test } from 'node:test';
import assert from 'node:assert/strict';

import {
    KEV_SAYS,
    OPUS_SAYS,
    votesStatusResultSchema,
    type KevVoterStatus,
    type OpusVoterStatus,
    type Voter,
} from '@tldrack/schemas/laya-review.ts';

import {
    VOTES_POLL_MS,
    VOTES_READ,
    VOTES_ROUTE,
    create_votes_owner,
    votes_press,
    type VoterStatuses,
    type VotesOwner,
    type VotesView,
} from '../../src/agent-rack/votes-client.ts';
import { voter_rows, votes_button } from '../../src/agent-rack/votes-view.ts';
// The transport loads it on its own, off the first paint: here first, so its import settles within a test's turns.
import '../../src/agent-rack/rack-section-clients.ts';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';
import { say_votes_graded } from '../../src/agent-rack/votes-channel.ts';
import { settle } from '../section-rack.ts';

const FIXTURE = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/votes.json', import.meta.url), 'utf8'));
const SINCE = '2026-12-30T17:05:00.000000Z';
const QUIET = { why: null, since: null, waiting: null, dropped: null, last_vote_at: null };

type Kev = Partial<KevVoterStatus>;
type Opus = Partial<OpusVoterStatus>;
const voters_of = (kev: Kev = {}, opus: Opus = {}): VoterStatuses => ({
    kev: { state: 'off', ...QUIET, memory_bytes: null, ...kev },
    opus: { state: 'off', ...QUIET, calls_today: 0, votes_today: 0, ...opus },
});
const NOT_PRESSED = { kev: null, opus: null };
const view_of = (kev?: Kev, opus?: Opus, more: Partial<VotesView> = {}): VotesView => ({
    voters: voters_of(kev, opus),
    ungraded: 0,
    pressing: NOT_PRESSED,
    stale: false,
    ...more,
});
const said = (kev?: Kev, opus?: Opus, ungraded: number | null = 0) => ({ v: 1, ok: true, message: 'ok', voters: voters_of(kev, opus), ungraded });

// ── what it says ─────────────────────────────────────────────────────────────

describe('the button', () => {
    const label = (kev: Kev, opus: Opus) => votes_button(view_of(kev, opus))?.label;

    test('is off by default, and else names what is on', () => {
        const fresh = votesStatusResultSchema.parse(FIXTURE.status_replies[0]).voters!;
        assert.deepEqual([fresh.kev.state, fresh.opus.state], ['off', 'off'], 'what a fresh install answers');
        const drawn = votes_button(view_of(fresh.kev, fresh.opus));
        assert.deepEqual([drawn?.label, drawn?.tone, drawn?.count], ['Votes off', 'off', null]);
        for (const state of KEV_SAYS) assert.equal(label({ state }, {}), 'Kev');
        for (const state of OPUS_SAYS) assert.equal(label({}, { state }), 'Opus');
        assert.equal(label({ state: 'voting' }, { state: 'waiting_for_plan' }), 'Kev + Opus');
        assert.equal(label({ state: 'unavailable' }, { state: 'off' }), 'Votes off');
    });

    test('is not there where neither can run', () => {
        assert.equal(votes_button(view_of({ state: 'unavailable' }, { state: 'unavailable' })), null);
    });

    test('says that one has stopped, also without its colour', () => {
        const drawn = votes_button(view_of({ state: 'voting' }, { state: 'failed' }));
        assert.equal(drawn?.tone, 'bad');
        assert.match(drawn?.title ?? '', /Laya still sets every mark\. Opus stopped\. Press to see the switches\./);
    });

    test('has a count only when a turn waits', () => {
        const count = (ungraded: number | null) => votes_button(view_of({}, {}, { ungraded }))?.count;
        assert.equal(count(0), null);
        assert.equal(count(null), null);
        assert.match(count(1)?.title ?? '', /^1 turn where the models disagree waits/);
        assert.equal(count(240)?.text, '99+');
        assert.match(count(240)?.title ?? '', /^240 turns/);
    });
});

describe('the panel', () => {
    const row = (voter: Voter, view: VotesView) => voter_rows(view).find((each) => each.voter === voter);

    test('says what each one does and what leaves this Mac, whatever its switch says', () => {
        for (const view of [view_of(), view_of({ state: 'voting' }, { state: 'voting' })]) {
            assert.deepEqual(voter_rows(view).map(({ name, what }) => [name, what]), [
                ['Kev', 'Runs on this Mac. Uses up to about 4.6 GB for a short time when a batch runs, nothing otherwise.'],
                ['Opus 5.6', 'Sends the end of each finished turn, Codex included, to Anthropic. Uses your Claude plan.'],
            ]);
        }
    });

    test('has a plain sentence for every state', () => {
        const kev = (['off', ...KEV_SAYS] as const).map((state) => row('kev', view_of({ state })));
        assert.deepEqual(kev.map((each) => [each?.on, each?.tone, each?.state]), [
            [false, 'off', 'Off. Nothing runs.'],
            [true, 'on', 'Saving turns up for the next batch.'],
            [true, 'held', 'A batch is ready and waits until this Mac has room.'],
            [true, 'on', 'Answering a batch now.'],
            [true, 'bad', 'Stopped. Turn it off and on to try again.'],
        ]);
        const opus = (['off', ...OPUS_SAYS] as const).map((state) => row('opus', view_of({}, { state })));
        assert.deepEqual(opus.map((each) => [each?.on, each?.tone, each?.state]), [
            [false, 'off', 'Off. Nothing is sent.'],
            [true, 'on', 'Saving turns up for the next batch.'],
            [true, 'held', 'A batch is ready and waits until your Claude plan has room.'],
            [true, 'on', 'Answering a batch now.'],
            [true, 'bad', 'Stopped. Turn it off and on to try again.'],
        ]);
    });

    test('has no row for a voter that cannot run here', () => {
        const names = (kev: Kev, opus: Opus) => voter_rows(view_of(kev, opus)).map(({ voter }) => voter);
        assert.deepEqual(names({ state: 'unavailable' }, {}), ['opus']);
        assert.deepEqual(names({}, { state: 'unavailable' }), ['kev']);
        assert.deepEqual(names({ state: 'unavailable' }, { state: 'unavailable' }), []);
    });

    test('says how many turns wait and why, the memory held now, and the calls today', () => {
        const waiting = view_of(
            { state: 'waiting_for_mac', why: 'Kev needs 6 GB and 3 GB is free', waiting: 52, dropped: 1, memory_bytes: 0 },
            { state: 'waiting_for_plan', why: 'The Claude plan is at 72% of its 5 hours.', waiting: 1, dropped: 2, calls_today: 1, votes_today: 25 }
        );
        assert.match(row('kev', waiting)?.state ?? '', /has room\. Kev needs 6 GB and 3 GB is free\.$/);
        assert.deepEqual(row('kev', waiting)?.figures, ['52 turns wait', '1 skipped: its text aged out']);
        assert.match(row('opus', waiting)?.state ?? '', /5 hours\.$/);
        assert.deepEqual(row('opus', waiting)?.figures, ['1 turn waits', '2 skipped: their text aged out', 'Today: 1 call, 25 turns answered']);
        const voting = view_of({ state: 'voting', waiting: 0, dropped: 0, memory_bytes: 3_650_722_202 }, { calls_today: 3, votes_today: 71 });
        assert.deepEqual(row('kev', voting)?.figures, ['No turn waits', 'Holds 3.4 GB of memory']);
        assert.deepEqual(row('opus', voting)?.figures, ['Today: 3 calls, 71 turns answered'], 'also once it is off');
        assert.deepEqual(row('opus', view_of())?.figures, [], 'nothing was asked today');
    });

    test('never draws a figure from a read that failed', () => {
        const held = { waiting: 31, dropped: 1, since: SINCE };
        const stale = view_of({ state: 'voting', memory_bytes: 3_650_722_202, ...held }, { state: 'voting', calls_today: 4, ...held }, { stale: true });
        assert.deepEqual(voter_rows(stale).map(({ figures }) => figures), [[], []]);
    });

    test('says that only turns from now on count, and once it is on, since when', () => {
        assert.equal(row('opus', view_of())?.counts, 'Once on, only turns from then on count.');
        assert.match(row('opus', view_of({}, { state: 'voting', since: SINCE }))?.counts ?? '', /^Only turns since .+ count\.$/);
        assert.equal(row('opus', view_of({}, { state: 'voting' }))?.counts, null);
    });

    test('a press on its way is said, and the switch stays where the bridge last put it', () => {
        const on = row('opus', view_of({}, {}, { pressing: { kev: null, opus: true } }));
        assert.deepEqual([on?.on, on?.moving, on?.state], [false, true, 'Turning on.']);
        const off = row('kev', view_of({ state: 'voting' }, {}, { pressing: { kev: false, opus: null } }));
        assert.deepEqual([off?.on, off?.moving, off?.state], [true, true, 'Turning off. This waits until its memory is free.']);
    });
});

// ── when it asks ─────────────────────────────────────────────────────────────

interface Asked {
    method: string;
    body: unknown;
    /** The decision secret it carried. */
    secret: string | null;
    answer: (body: unknown, code?: number) => Promise<void>;
    drop: () => Promise<void>;
}

const saved = { document: globalThis.document, window: globalThis.window };
let owner: VotesOwner | null = null;
beforeEach(() => mock.timers.enable({ apis: ['setTimeout'] }));
afterEach(() => {
    owner?.dispose();
    owner = null;
    mock.timers.reset();
    Object.assign(globalThis, saved);
});

const secret_no = (nth: number): string => String(nth).repeat(64);
let racks = 0;
/** Each on a bridge of its own: the secret is kept per bridge. */
function rack({ secret = (nth: number) => Response.json({ secret: secret_no(nth) }) } = {}) {
    const bridge = `http://votes-rack-${++racks}.test:7682`;
    let secrets = 0;
    let come_back = (): void => {};
    const page = { hidden: false, addEventListener: (_: string, fn: () => void) => (come_back = fn), removeEventListener: () => {} };
    Object.assign(globalThis, { document: page, window: { addEventListener: () => {}, removeEventListener: () => {} } });
    const asked: Asked[] = [];
    const failures: string[] = [];
    let changes = 0;
    owner = create_votes_owner({
        base_url: (path) => `${bridge}${path}`,
        on_change: () => (changes += 1),
        on_failure: (message) => failures.push(message),
        fetch_impl: (input, init) =>
            new Promise((resolve, reject) => {
                const { pathname } = new URL(String(input));
                if (pathname === '/decision-secret') return resolve(secret(++secrets));
                assert.equal(pathname, VOTES_ROUTE);
                asked.push({
                    secret: new Headers(init?.headers).get('X-VC-Decision-Secret'),
                    method: init?.method ?? 'GET',
                    body: init?.body ? JSON.parse(String(init.body)) : null,
                    answer: async (body, code = 200) => {
                        resolve(Response.json(body, { status: code }));
                        await settle();
                    },
                    drop: async () => {
                        reject(new Error('gone'));
                        await settle();
                    },
                });
            }),
    });
    const states = () => [owner?.view()?.voters.kev.state, owner?.view()?.voters.opus.state];
    return { owner, page, asked, failures, states, secrets: () => secrets, changes: () => changes, come_back: () => come_back() };
}

describe('when the bridge is asked', () => {
    test('once at the start, then once a minute, and only a change is drawn', async () => {
        const r = rack();
        assert.equal(r.owner.view(), undefined, 'nothing before the first answer');
        await r.asked[0]!.answer(said({ state: 'voting' }, {}, 3));
        assert.deepEqual(r.owner.view(), view_of({ state: 'voting' }, {}, { ungraded: 3 }));
        mock.timers.tick(VOTES_POLL_MS - 1);
        assert.equal(r.asked.length, 1);
        mock.timers.tick(1);
        assert.equal(r.asked.length, 2);
        await r.asked[1]!.answer(said({ state: 'voting' }, {}, 3));
        assert.equal(r.changes(), 1);
        assert.ok(VOTES_POLL_MS >= 60_000, 'no fast poll');
        assert.ok(r.asked.every(({ method }) => method === 'GET'), 'and a read presses nothing');
    });

    test('once more when the panel is opened', async () => {
        const r = rack();
        await r.asked[0]!.answer(said());
        r.owner.act(VOTES_READ);
        assert.deepEqual(r.asked.map(({ method }) => method), ['GET', 'GET']);
    });

    test('where no voter can run there is no view and no timer', async () => {
        for (const [body, code] of [[said({ state: 'unavailable' }, { state: 'unavailable' }), 200], [{ error: 'unknown route' }, 404]] as const) {
            const r = rack();
            await r.asked[0]!.answer(body, code);
            mock.timers.tick(VOTES_POLL_MS * 5);
            assert.equal(r.owner.view(), undefined);
            assert.equal(r.asked.length, 1);
            r.owner.act(votes_press('opus', true));
            assert.equal(r.asked.length, 1, 'and no press');
            r.owner.refresh();
            await r.asked[1]!.answer(said());
            assert.deepEqual(r.states(), ['off', 'off'], 'a voter that can run since is found when the page is come back to');
            r.owner.dispose();
        }
    });

    test('once more when a grade landed on the review page, and not while hidden', async () => {
        const r = rack();
        await r.asked[0]!.answer(said({}, {}, 3));
        r.page.hidden = true;
        say_votes_graded();
        await new Promise((resolve) => setImmediate(resolve));
        await new Promise((resolve) => setImmediate(resolve));
        assert.equal(r.asked.length, 1);
        r.page.hidden = false;
        say_votes_graded();
        for (let turn = 0; turn < 50 && r.asked.length < 2; turn++) await new Promise((resolve) => setImmediate(resolve));
        await r.asked[1]!.answer(said({}, {}, 2));
        assert.equal(r.owner.view()?.ungraded, 2);
    });

    test('a hidden page rests, and coming back reads at once', async () => {
        const r = rack();
        await r.asked[0]!.answer(said());
        r.page.hidden = true;
        mock.timers.tick(VOTES_POLL_MS * 3);
        assert.equal(r.asked.length, 1);
        r.page.hidden = false;
        r.come_back();
        assert.equal(r.asked.length, 2);
    });

    test('a failed read keeps the states, drops the number and says that the figures are old', async () => {
        const r = rack();
        await r.asked[0]!.answer(said({ state: 'voting' }, {}, 3));
        mock.timers.tick(VOTES_POLL_MS);
        await r.asked[1]!.answer({ voters: 'nonsense' });
        assert.deepEqual(r.owner.view(), view_of({ state: 'voting' }, {}, { ungraded: null, stale: true }));
        assert.deepEqual(r.failures, [], 'a read nobody pressed for says nothing');
        mock.timers.tick(VOTES_POLL_MS);
        await r.asked[2]!.answer(said({ state: 'voting' }, {}, 4));
        assert.deepEqual(r.owner.view(), view_of({ state: 'voting' }, {}, { ungraded: 4 }));
    });
});

const NOT_OPERATOR = { v: 1, ok: false, message: 'Only the operator can switch this on', code: 'not_operator', voters: null, ungraded: null };

describe('a press', () => {
    test('is sent once, for one voter, as the state asked for, and settled by its answer', async () => {
        const r = rack();
        await r.asked[0]!.answer(said({ state: 'voting' }));
        for (const bad of ['toggle', 'on', '{"on":true}', '{"voter":"laya","on":true}', null, true]) r.owner.act(bad);
        assert.equal(r.asked.length, 1);
        r.owner.act(votes_press('kev', false));
        r.owner.act(votes_press('kev', true));
        await settle();
        assert.deepEqual(r.owner.view()?.pressing, { kev: false, opus: null });
        assert.deepEqual(r.asked.slice(1).map(({ method, body }) => [method, body]), [['POST', { voter: 'kev', on: false }]]);
        mock.timers.tick(VOTES_POLL_MS);
        r.owner.refresh();
        assert.equal(r.asked.length, 2, 'no read while it is out');
        await r.asked[1]!.answer(said({}, {}, 3));
        assert.deepEqual(r.owner.view(), view_of({}, {}, { ungraded: 3 }));
        assert.equal(r.asked.length, 2);
        mock.timers.tick(VOTES_POLL_MS);
        assert.equal(r.asked.length, 3, 'and the slow reads go on');
    });

    test('one voter that is slow to stop never holds the other’s switch', async () => {
        const r = rack();
        await r.asked[0]!.answer(said({ state: 'voting' }));
        r.owner.act(votes_press('kev', false));
        r.owner.act(votes_press('opus', true));
        await settle();
        assert.deepEqual(r.asked.slice(1).map(({ body }) => body), [{ voter: 'kev', on: false }, { voter: 'opus', on: true }]);
        await r.asked[2]!.answer(said({ state: 'voting' }, { state: 'waiting_for_batch' }));
        assert.deepEqual(r.owner.view()?.pressing, { kev: false, opus: null });
        assert.equal(r.asked.length, 3);
        await r.asked[1]!.answer(said());
        assert.equal(r.asked.length, 4, 'the answers may have crossed, so the bridge is asked');
        await r.asked[3]!.answer(said({}, { state: 'waiting_for_batch' }));
        assert.deepEqual(r.states(), ['off', 'waiting_for_batch']);
    });

    test('a voter that cannot run here takes none', async () => {
        const r = rack();
        await r.asked[0]!.answer(said({ state: 'unavailable' }));
        r.owner.act(votes_press('kev', true));
        await settle();
        assert.equal(r.asked.length, 1);
    });

    test('a read that left before it is dropped', async () => {
        const r = rack();
        await r.asked[0]!.answer(said());
        r.owner.refresh();
        r.owner.act(votes_press('opus', true));
        await settle();
        await r.asked[1]!.answer(said());
        assert.equal(r.owner.view()?.pressing.opus, true);
        await r.asked[2]!.answer(said({}, { state: 'waiting_for_batch' }));
        assert.deepEqual(r.states(), ['off', 'waiting_for_batch']);
    });

    test('refused or not answered, it is said and the bridge is asked what is so', async () => {
        const r = rack();
        await r.asked[0]!.answer(said());
        r.owner.act(votes_press('opus', true));
        await settle();
        const refusal = { v: 1, ok: false, message: 'lab-settings.json does not read', code: 'settings_unreadable', voters: null, ungraded: null };
        await r.asked[1]!.answer(refusal, 409);
        assert.deepEqual(r.failures, ['Opus: lab-settings.json does not read']);
        assert.deepEqual(r.owner.view()?.pressing, NOT_PRESSED);
        assert.deepEqual(r.states(), ['off', 'off']);
        await r.asked[2]!.answer(said());
        r.owner.act(votes_press('kev', true));
        await settle();
        await r.asked[3]!.drop();
        assert.match(r.failures[1] ?? '', /^Kev: .*may not have landed/);
        await r.asked[4]!.answer(said({ state: 'waiting_for_batch' }));
        assert.deepEqual(r.states(), ['waiting_for_batch', 'off']);
    });

    test('ON carries the decision secret, and OFF never waits for it', async () => {
        const r = rack();
        await r.asked[0]!.answer(said());
        for (const [voter, on, secret] of [['opus', true, secret_no(1)], ['kev', true, secret_no(1)], ['opus', false, null], ['kev', false, null]] as const) {
            r.owner.act(votes_press(voter, on));
            await settle();
            const press = r.asked.at(-1)!;
            assert.deepEqual([press.body, press.secret], [{ voter, on }, secret]);
            await press.answer(said());
        }
        assert.equal(r.secrets(), 1, 'one read of the secret serves every press');
    });

    test('a restarted bridge has a new secret: it is read again and the press sent once more', async () => {
        const r = rack();
        await r.asked[0]!.answer(said());
        r.owner.act(votes_press('opus', true));
        await settle();
        await r.asked[1]!.answer(NOT_OPERATOR, 403);
        assert.deepEqual(r.asked.slice(1).map(({ secret }) => secret), [secret_no(1), secret_no(2)]);
        await r.asked[2]!.answer(said({}, { state: 'waiting_for_batch' }));
        assert.deepEqual([r.states(), r.failures, r.asked.length], [['off', 'waiting_for_batch'], [], 3]);
    });

    test('a press the bridge will not take from here is said, and is not sent a third time', async () => {
        const r = rack();
        await r.asked[0]!.answer(said());
        r.owner.act(votes_press('opus', true));
        await settle();
        await r.asked[1]!.answer(NOT_OPERATOR, 403);
        await r.asked[2]!.answer(NOT_OPERATOR, 403);
        assert.deepEqual(r.failures, [`Opus: ${NOT_OPERATOR.message}`]);
        assert.deepEqual(r.asked.slice(1).map(({ method }) => method), ['POST', 'POST', 'GET']);
        assert.deepEqual([r.states(), r.owner.view()?.pressing], [['off', 'off'], NOT_PRESSED]);
    });

    test('without the secret ON is not sent and says so, and OFF still is', async () => {
        const r = rack({ secret: () => Response.json({}, { status: 403 }) });
        await r.asked[0]!.answer(said({}, { state: 'waiting_for_batch' }));
        r.owner.act(votes_press('kev', true));
        await settle();
        assert.match(r.failures[0] ?? '', /^Kev: the press was not sent: /);
        assert.equal(r.asked.at(-1)?.method, 'GET', 'only the read that follows a failed press');
        r.owner.act(votes_press('opus', false));
        assert.deepEqual(r.asked.at(-1)?.body, { voter: 'opus', on: false });
    });
});

test('every reply the contract holds is read', async () => {
    for (const reply of FIXTURE.status_replies) {
        const r = rack();
        await r.asked[0]!.answer(reply);
        const can_run = reply.voters && Object.values(reply.voters as VoterStatuses).some(({ state }) => state !== 'unavailable');
        assert.deepEqual(r.owner.view()?.voters, can_run ? reply.voters : undefined);
        const view = r.owner.view();
        if (view) assert.ok(voter_rows(view).every(({ state }) => state.endsWith('.')));
        r.owner.dispose();
    }
});

test('the rack carries it on its payload, posts the press, and never asks a bridge that mounts no Laya', async () => {
    const page = { hidden: false, visibilityState: 'visible', addEventListener: () => {}, removeEventListener: () => {} };
    const kept = { ...saved, fetch: globalThis.fetch };
    for (const plugins of [['laya'], []]) {
        Object.assign(globalThis, { document: page, window: { addEventListener: () => {}, removeEventListener: () => {} } });
        const votes: string[] = [];
        globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
            const { pathname } = new URL(String(input));
            if (pathname === '/snapshot') return Response.json({ sessions: [], plugins: Object.fromEntries(plugins.map((name) => [name, {}])) });
            if (pathname === '/decision-secret') return Response.json({ secret: secret_no(1) });
            if (pathname !== VOTES_ROUTE) return Response.json({}, { status: 404 });
            votes.push(`${init?.method ?? 'GET'} ${init?.body ?? ''}`.trim());
            return Response.json(said({}, { state: init?.body ? 'waiting_for_batch' : 'off' }, 2));
        }) as typeof fetch;
        const transport = create_http_transport({ ttyd_origin: 'http://votes-page.test:7681', bridge_origin: 'http://votes-page.test:7682' });
        let last: RackPayload | null = null;
        transport.subscribe((payload) => (last = payload));
        try {
            for (let turn = 0; turn < 40; turn++) await settle();
            const now = () => (last as RackPayload | null)?.votes?.voters.opus.state;
            assert.equal(now(), plugins.length ? 'off' : undefined);
            transport.send('votes', undefined, votes_press('opus', true));
            await settle();
            assert.equal(now(), plugins.length ? 'waiting_for_batch' : undefined);
            assert.deepEqual([...new Set(votes)], plugins.length ? ['GET', 'POST {"voter":"opus","on":true}'] : []);
        } finally {
            transport.dispose();
            Object.assign(globalThis, kept);
        }
    }
});
