/**
 * The page's half of a request to change settings, against a small bridge: when it reads, what one press sends, and that a press
 * never lands on a request that was replaced. What the real bridge does with each: `bridge/tests/test_settings_routes.py`.
 */
import assert from 'node:assert/strict';
import { afterEach, beforeEach, describe, mock, test } from 'node:test';

import {
    setting_browser_report_schema,
    setting_browser_results_schema,
    settings_decide_schema,
    type SettingsRequest,
    type SettingsRequestLine,
} from '@tldrack/schemas/settings.ts';

import {
    FIRST_REPORT_MS,
    LOOK_MS,
    OPEN_POLL_MS,
    REPORT_REST_LOOKS,
    create_settings_requests_owner,
    settings_press,
    type SettingsRequestsOwner,
} from '../../src/agent-rack/settings-requests-client.ts';
import type { AcceptedLine } from '../../src/settings/browser-settings.ts';
import { settle } from '../section-rack.ts';

const HERE = 'a'.repeat(32);
const line = (key: string, over: Partial<SettingsRequestLine> = {}): SettingsRequestLine => ({
    key, seen: false, asked: true, gone: false, now: false, title: key, does: null, cost: null, marks: [], applies: 'now',
    pending: false, scope: 'bridge', client: null, device: null, outcome: null, note: null, ...over,
});
const mine = (over: Partial<SettingsRequestLine> = {}) =>
    line('browser.density', { seen: 'dense', now: 'dense', asked: 'compact', scope: 'browser', client: HERE, device: 'Chrome', ...over });
const request = (id: string, lines: SettingsRequestLine[], over: Partial<SettingsRequest> = {}): SettingsRequest => ({
    id, session: 'vc-3', lineage: 'l', reason: 'why', state: 'open', created_at: 1, expires_at: 2, closed_at: null,
    lines, settled: false, restart_due: false, ...over,
});

/** What is said to it, and answers by path. An answer that throws is a bridge that did not answer. */
let said: { path: string; body: Record<string, unknown> | null }[] = [];
let held: SettingsRequest[] = [];
let answers: Record<string, (body: Record<string, unknown>) => Response | Promise<Response>> = {};
let applied: AcceptedLine[][] = [];
let changed = 0;
let on_change = (): void => {};
let owner: SettingsRequestsOwner;
let origin = 0;
let density = 'dense';
let client = HERE;
/** Whether the bridge can be reached, and what it says of one request when that is not in `held`. */
let reach = (): boolean => true;
let one: (() => SettingsRequest) | null = null;
/** No time passes in a wait, but the one that would let the list go before the report. */
const no_time = (ms: number): Promise<void> => (ms === FIRST_REPORT_MS ? new Promise(() => {}) : Promise.resolve());
let waited: (ms: number) => Promise<void> = no_time;

const json = (body: unknown, status = 200): Response => new Response(JSON.stringify(body), { status });
const refused = (code: string, state: string): Response => json({ ok: false, code, error: 'no', note: 'n', state }, 409);

async function bridge(input: Parameters<typeof fetch>[0], init?: RequestInit): Promise<Response> {
    const url = new URL(String(input));
    if (url.pathname === '/decision-secret') return json({ secret: 's'.repeat(43) });
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
    said.push({ path: url.pathname + url.search, body });
    if (url.pathname === '/settings/requests' && !reach()) throw new Error('down');
    const answer = answers[body?.op ? `${url.pathname} ${String(body.op)}` : url.pathname];
    if (answer) return answer(body ?? {});
    if (url.pathname === '/settings/browser') return json({ ok: true, settings: 1 });
    const id = url.searchParams.get('id');
    if (id && one) return json({ request: one() });
    if (id) return json({ request: held.find((each) => each.id === id) ?? null });
    return json({ requests: held.filter((each) => each.state === 'open') });
}

function start(told = true): void {
    origin += 1; // the secret is kept per bridge and document
    owner = create_settings_requests_owner({
        base_url: (path) => `http://bridge-${origin}.test${path}`,
        fetch_impl: bridge,
        told,
        visible: () => true,
        wait: (ms) => waited(ms),
        on_change: () => {
            changed += 1;
            on_change();
        },
        browser: {
            client: () => client,
            device: () => 'Chrome',
            report: () => [{ key: 'density', title: 'Density', tab: 'layout', kind: 'choice', value: density, default: 'dense', does: 'Room.' }],
            apply: (lines) => {
                applied.push([...lines]);
                return lines.map(({ key }) => ({ key, ok: true, note: null }));
            },
        },
    });
}
const paths = (): string[] => said.map(({ path, body }) => (body?.op ? `${path} ${String(body.op)}` : path));
const sent = (path: string) => said.filter((each) => each.path === path).map((each) => each.body);
const first = () => owner.view()!.requests[0]!;

beforeEach(() => {
    mock.timers.enable({ apis: ['setInterval'] });
    [said, held, answers, applied, changed, density] = [[], [], {}, [], 0, 'dense'];
    [reach, one] = [() => true, null];
    [client, waited, on_change] = [HERE, no_time, () => {}];
});
afterEach(() => {
    owner.dispose();
    mock.timers.reset();
});

/** The bridge holds these, and the page has read them. */
async function open(...requests: SettingsRequest[]): Promise<void> {
    held = requests;
    start();
    owner.observe(requests.map(({ id }) => id));
    await settle();
    said = [];
}

describe('when it reads', () => {
    test('a rack asks for no list until a snapshot names a request', async () => {
        start();
        await settle();
        mock.timers.tick(OPEN_POLL_MS * 3);
        await settle();
        assert.equal(paths().includes('/settings/requests'), false);
        assert.equal(owner.view(), undefined);
        held = [request('r1', [line('lamp')])];
        owner.observe(['r1']);
        await settle();
        assert.equal(first().request.id, 'r1');
        owner.observe([]);
        assert.equal(owner.view(), undefined);
    });

    test('it reads again while one is open, so a value that moves under it is drawn', async () => {
        await open(request('r1', [line('lamp')]));
        held = [request('r1', [line('lamp', { now: true })])];
        mock.timers.tick(OPEN_POLL_MS);
        await settle();
        assert.equal(first().request.lines[0]!.now, true);
        const before = changed;
        mock.timers.tick(OPEN_POLL_MS);
        await settle();
        assert.equal(changed, before, 'the same list is not drawn twice');
    });

    test('a page without snapshots asks by itself', async () => {
        held = [request('r1', [line('lamp')])];
        start(false);
        await settle();
        assert.equal(first().request.id, 'r1');
    });

    test('a bridge without the routes is asked once', async () => {
        answers['/settings/requests'] = () => json({ error: 'not found' }, 404);
        start(false);
        await settle();
        said = [];
        mock.timers.tick(OPEN_POLL_MS * 2);
        await settle();
        assert.deepEqual(paths(), []);
    });
});

describe('this browser’s settings are reported', () => {
    test('under the id that the storage kept, when another page made one at the same moment', async () => {
        const kept = 'b'.repeat(32);
        waited = async () => void (client = kept);
        start();
        await settle();
        assert.deepEqual(sent('/settings/browser').map((body) => body!.client), [kept]);
        waited = async () => {};
        client = 'c'.repeat(32);
        mock.timers.tick(LOOK_MS);
        await settle();
        assert.equal(sent('/settings/browser').at(-1)!.client, client);
    });

    test('again after a while when it failed, and not at every look', async () => {
        let up = false;
        answers['/settings/browser report'] = () => {
            if (!up) throw new Error('stalled');
            return json({ ok: true, settings: 1 });
        };
        start();
        await settle();
        const look = async (times: number): Promise<number> => {
            for (let i = 0; i < times; i++) {
                mock.timers.tick(LOOK_MS);
                await settle();
            }
            return sent('/settings/browser').length;
        };
        assert.equal(await look(REPORT_REST_LOOKS), 1);
        assert.equal(await look(1), 2);
        up = true;
        assert.equal(await look(REPORT_REST_LOOKS + 1), 3);
        assert.equal(await look(REPORT_REST_LOOKS * 2), 3, 'it landed');
    });

    test('before the first list is read, on the rack and on the page alone, so its line is never drawn as gone', async () => {
        for (const told of [true, false]) {
            [said, held] = [[], []];
            let known = false;
            answers['/settings/browser report'] = () => {
                known = true;
                return json({ ok: true, settings: 1 });
            };
            answers['/settings/requests'] = () => json({ requests: [request('r1', [mine({ gone: !known })])] });
            const drawn: boolean[] = [];
            on_change = () => void drawn.push(first().request.lines[0]!.gone);
            start(told);
            if (told) owner.observe(['r1']);
            await settle();
            assert.deepEqual(paths(), ['/settings/browser report', '/settings/requests']);
            assert.deepEqual(drawn, [false]);
            owner.dispose();
        }
    });

    test('and one that fails or is slow does not hold the list: it is read, and again once the report is in', async () => {
        held = [request('r1', [line('lamp')])];
        answers['/settings/browser report'] = () => json({ error: 'busy' }, 500);
        start(false);
        await settle();
        assert.deepEqual(paths(), ['/settings/browser report', '/settings/requests'], 'failed');
        owner.dispose();

        let time_is_up = (): void => {};
        let arrive = (): void => {};
        waited = (ms) => (ms === FIRST_REPORT_MS ? new Promise((resolve) => (time_is_up = resolve)) : Promise.resolve());
        answers['/settings/browser report'] = () => new Promise((resolve) => (arrive = () => resolve(json({ ok: true, settings: 1 }))));
        said = [];
        start(false);
        await settle();
        assert.deepEqual(paths(), ['/settings/browser report'], 'it waits');
        time_is_up();
        await settle();
        assert.equal(sent('/settings/requests').length, 1);
        assert.equal(first().request.id, 'r1');
        arrive();
        await settle();
        assert.equal(sent('/settings/requests').length, 2);
    });

    test('one at a time: no look queues another behind one that stalls, and a press waits for that one alone', async () => {
        await open(request('r1', [mine()]));
        const stalled: (() => void)[] = [];
        answers['/settings/browser report'] = () => new Promise((_, reject) => stalled.push(() => reject(new Error('timed out'))));
        const look = async (times: number): Promise<number> => {
            for (let i = 0; i < times; i++) {
                mock.timers.tick(LOOK_MS);
                await settle();
            }
            return stalled.length;
        };
        density = 'compact';
        assert.equal(await look(4), 1);
        stalled[0]!();
        await settle();
        assert.equal(await look(REPORT_REST_LOOKS), 1, 'none was queued, and it rests');
        assert.equal(await look(3), 2);
        owner.act(settings_press({ id: 'r1', accept: ['browser.density'] }));
        stalled[1]!();
        await settle();
        assert.equal(stalled.length, 3, 'the report of the press');
        stalled[2]!();
        await settle();
        assert.equal(sent('/settings/decide').length, 1);
    });

    test('to a bridge that restarted between two reads, before the list is read from it', async () => {
        let process = 'one';
        let known = false;
        const gone = () => mine({ gone: !known });
        answers['/settings/browser report'] = () => {
            known = true;
            return json({ ok: true, settings: 1 });
        };
        answers['/settings/requests'] = () => json({ requests: [request('r1', [gone()])], process });
        start(false);
        await settle();
        [process, known, said] = ['two', false, []];
        const drawn: boolean[] = [];
        on_change = () => void drawn.push(first().request.lines[0]!.gone);
        mock.timers.tick(OPEN_POLL_MS);
        await settle();
        assert.deepEqual(paths().slice(0, 3), ['/settings/requests', '/settings/browser report', '/settings/requests']);
        assert.equal(first().request.lines[0]!.gone, false);
        assert.equal(drawn.includes(true), false, 'the line is never drawn as gone');
    });

    test('to a bridge that has the routes now, once the page says that it is a new one', async () => {
        const old = () => json({ error: 'not found' }, 404);
        Object.assign(answers, { '/settings/requests': old, '/settings/browser report': old });
        start(false);
        await settle();
        [answers, said, held] = [{}, [], [request('r1', [line('lamp')])]];
        owner.renewed();
        await settle();
        assert.deepEqual(paths(), ['/settings/browser report', '/settings/requests']);
        assert.equal(first().request.id, 'r1');
    });

    test('at the start, when one changed, and to a new bridge; not when nothing did', async () => {
        start();
        await settle();
        setting_browser_report_schema.parse(sent('/settings/browser')[0]);
        mock.timers.tick(LOOK_MS);
        await settle();
        assert.equal(said.length, 1);
        density = 'compact';
        mock.timers.tick(LOOK_MS);
        await settle();
        assert.equal(said.length, 2);
        owner.renewed();
        await settle();
        assert.equal(sent('/settings/browser').length, 3);
    });
});

describe('a press', () => {
    test('on lines of the bridge sends their keys alone, and what came of each is drawn until it is closed', async () => {
        await open(request('r1', [line('lamp'), line('fan')]));
        answers['/settings/decide'] = () => {
            held = [request('r1', [line('lamp', { outcome: 'applied' }), line('fan', { outcome: 'failed', note: 'read-only' })], { state: 'decided' })];
            return json({ ok: true, request: held[0] });
        };
        owner.act(settings_press({ id: 'r1', accept: ['lamp', 'fan'] }));
        assert.equal(first().pressing, 'accept');
        owner.act(settings_press({ id: 'r1', accept: ['lamp'] }));
        await settle();
        assert.deepEqual(sent('/settings/decide'), [{ id: 'r1', accept: ['lamp', 'fan'] }], 'the second press is dropped');
        assert.equal(paths().includes('/settings/browser report'), false);
        owner.observe([]);
        await settle();
        assert.deepEqual(first().request.lines.map((each) => each.outcome), ['applied', 'failed'], 'it is over for the bridge, and stays here');
        owner.act(settings_press({ id: 'r1', close: true }));
        assert.equal(owner.view(), undefined);
    });

    test('on a line of this browser reports it first, applies it here, and tells how it went', async () => {
        await open(request('r1', [line('lamp'), mine()]));
        answers['/settings/decide'] = () => json({ ok: true, request: request('r1', [line('lamp', { outcome: 'applied' }), mine({ outcome: 'page' })], { state: 'decided' }) });
        answers['/settings/browser results'] = () => {
            assert.equal(first().request.lines[1]!.outcome, 'applied', 'drawn before the bridge has heard');
            return json({ ok: true, request: request('r1', [line('lamp', { outcome: 'applied' }), mine({ outcome: 'applied', now: 'compact' })], { state: 'decided', settled: true }) });
        };
        owner.act(settings_press({ id: 'r1', accept: ['lamp', 'browser.density'] }));
        await settle();
        assert.deepEqual(paths().slice(0, 3), ['/settings/browser report', '/settings/decide', '/settings/browser results']);
        settings_decide_schema.parse(sent('/settings/decide')[0]);
        assert.equal(sent('/settings/decide')[0]!.client, HERE);
        assert.deepEqual(applied, [[{ key: 'density', seen: 'dense', asked: 'compact' }]]);
        const results = setting_browser_results_schema.parse(sent('/settings/browser').find((body) => body?.op === 'results'));
        assert.deepEqual(results.results, [{ key: 'browser.density', ok: true, note: null }]);
        assert.equal(first().request.settled, true);
    });

    test('meant for a request that was replaced changes nothing, and says so', async () => {
        await open(request('r1', [mine()]));
        held = [request('r1', [mine()], { state: 'replaced' }), request('r2', [mine({ asked: 'comfortable' })], { created_at: 2 })];
        answers['/settings/decide'] = () => refused('not_open', 'replaced');
        owner.act(settings_press({ id: 'r1', accept: ['browser.density'] }));
        await settle();
        assert.deepEqual(sent('/settings/decide').map((body) => body?.id), ['r1']);
        assert.deepEqual(applied, []);
        const shown = owner.view()!.requests;
        assert.deepEqual(shown.map((each) => [each.request.id, each.request.state]), [['r1', 'replaced'], ['r2', 'open']]);
        assert.match(shown[0]!.problem ?? '', /changed nothing/);
    });

    test('on a request that this page does not have open is dropped, and so is what is no press', async () => {
        await open(request('r1', [line('lamp')]));
        for (const value of [settings_press({ id: 'r9', accept: ['lamp'] }), 'r1', '{"id":"r1"}', '{"id":"r1","accept":[]}', undefined]) owner.act(value);
        await settle();
        assert.deepEqual(sent('/settings/decide'), []);
    });

    test('that got no answer but landed is carried on from what the bridge says of it', async () => {
        await open(request('r1', [mine()]));
        answers['/settings/decide'] = () => {
            held = [request('r1', [mine({ outcome: 'page' })], { state: 'decided' })];
            throw new Error('cut off');
        };
        answers['/settings/browser results'] = () => json({ ok: true, request: request('r1', [mine({ outcome: 'applied' })], { state: 'decided' }) });
        owner.act(settings_press({ id: 'r1', accept: ['browser.density'] }));
        await settle();
        assert.equal(sent('/settings/decide').length, 1);
        assert.equal(applied.length, 1);
        assert.deepEqual([first().problem, first().request.lines[0]!.outcome], [null, 'applied']);
    });

    /** The bridge applies the press, and nothing gets through from then on. The page asks until `outage` waits have passed. */
    function cut_off(outage: number, landed: () => SettingsRequest): void {
        let left = outage;
        answers['/settings/decide'] = () => {
            held = [landed()];
            waited = async () => void (left -= 1);
            throw new Error('cut off');
        };
        reach = () => left <= 0;
    }

    test('that landed in an outage keeps its card until the bridge says so, and then this browser’s line is applied', async () => {
        await open(request('r1', [line('lamp'), mine()]));
        cut_off(3, () => request('r1', [line('lamp', { outcome: 'applied' }), mine({ outcome: 'page' })], { state: 'decided' }));
        const words: string[] = [];
        on_change = () => {
            const [card] = owner.view()?.requests ?? [];
            words.push(card ? `${card.request.state} ${card.pressing} ${card.problem ?? ''}` : 'no card');
            if (words.length === 2) owner.observe([]); // a snapshot gets through first: the request is not open any more
        };
        answers['/settings/browser results'] = () => {
            held = [request('r1', [line('lamp', { outcome: 'applied' }), mine({ outcome: 'applied' })], { state: 'decided', settled: true })];
            return json({ ok: true, request: held[0] });
        };
        owner.act(settings_press({ id: 'r1', accept: ['lamp', 'browser.density'] }));
        await settle();
        assert.equal(sent('/settings/decide').length, 1);
        assert.equal(applied.length, 1);
        assert.deepEqual(first().request.lines.map(({ outcome }) => outcome), ['applied', 'applied']);
        assert.deepEqual([first().problem, first().pressing], [null, null]);
        assert.equal(words.includes('no card'), false);
        assert.equal(words.some((each) => /nothing|nobody/i.test(each)), false, words.join('\n'));
        assert.match(words[1]!, /open accept .*Asking it what became/);
    });

    test('is not drawn as over while the bridge still applies its lines', async () => {
        await open(request('r1', [line('lamp'), mine()]));
        let reads = 0;
        answers['/settings/decide'] = () => {
            throw new Error('cut off');
        };
        const half = request('r1', [line('lamp', { outcome: 'unknown' }), mine({ outcome: 'unknown' })], { state: 'decided', applying: true });
        const whole = request('r1', [line('lamp', { outcome: 'applied' }), mine({ outcome: 'page' })], { state: 'decided' });
        one = () => (++reads < 3 ? half : whole);
        const seen = new Set<string>();
        on_change = () => {
            for (const { outcome } of first().request.lines) seen.add(String(outcome));
        };
        owner.act(settings_press({ id: 'r1', accept: ['lamp', 'browser.density'] }));
        await settle();
        assert.equal(applied.length, 1);
        assert.equal(seen.has('unknown'), false);
        assert.equal(first().request.lines[0]!.outcome, 'applied');
    });

    test('that lands after it was asked about, or is found out by the next press, is still this page’s', async () => {
        for (const found_by of ['the snapshot', 'a press']) {
            await open(request('r1', [mine()]));
            applied = [];
            answers['/settings/decide'] = () => {
                throw new Error('cut off');
            };
            owner.act(settings_press({ id: 'r1', accept: ['browser.density'] }));
            await settle();
            assert.match(first().problem ?? '', /press again/, found_by);
            held = [request('r1', [mine({ outcome: 'page' })], { state: 'decided' })];
            answers['/settings/browser results'] = () => json({ ok: true, request: request('r1', [mine({ outcome: 'applied' })], { state: 'decided', settled: true }) });
            answers['/settings/decide'] = () => refused('not_open', 'decided');
            if (found_by === 'a press') owner.act(settings_press({ id: 'r1', accept: ['browser.density'] }));
            else owner.observe([]);
            await settle();
            assert.equal(applied.length, 1, found_by);
            assert.deepEqual([first().problem, first().request.lines[0]!.outcome], [null, 'applied'], found_by);
            owner.dispose();
        }
    });

    test('whose request the bridge no longer has says that nobody knows, and can be closed', async () => {
        await open(request('r1', [line('lamp')]));
        answers['/settings/decide'] = () => {
            held = [];
            throw new Error('cut off');
        };
        owner.act(settings_press({ id: 'r1', accept: ['lamp'] }));
        await settle();
        assert.match(first().problem ?? '', /nobody can say/);
        assert.equal(first().request.lines[0]!.outcome, 'unknown');
        owner.act(settings_press({ id: 'r1', close: true }));
        assert.equal(owner.view(), undefined);
    });

    test('that another page decided first is followed until its lines are done', async () => {
        await open(request('r1', [mine()]));
        held = [request('r1', [mine({ outcome: 'page' })], { state: 'decided' })];
        answers['/settings/decide'] = () => refused('not_open', 'decided');
        owner.act(settings_press({ id: 'r1', accept: ['browser.density'] }));
        await settle();
        assert.deepEqual(applied, [], 'the page that pressed applies it');
        assert.match(first().problem ?? '', /changed nothing/);
        held = [request('r1', [mine({ outcome: 'applied' })], { state: 'decided', settled: true })];
        mock.timers.tick(OPEN_POLL_MS);
        await settle();
        assert.equal(first().request.lines[0]!.outcome, 'applied');
    });

    test('that did not land says so, and the request is still there to press', async () => {
        await open(request('r1', [line('lamp')]));
        answers['/settings/decide'] = () => {
            throw new Error('down');
        };
        owner.act(settings_press({ id: 'r1', accept: ['lamp'] }));
        await settle();
        assert.match(first().problem ?? '', /nothing changed: press again/);
        assert.deepEqual([first().pressing, first().request.state], [null, 'open']);
    });

    test('whose results the bridge never hears of still shows what was applied here', async () => {
        await open(request('r1', [mine()]));
        answers['/settings/decide'] = () => json({ ok: true, request: request('r1', [mine({ outcome: 'page' })], { state: 'decided' }) });
        answers['/settings/browser results'] = () => {
            throw new Error('down');
        };
        owner.act(settings_press({ id: 'r1', accept: ['browser.density'] }));
        await settle();
        assert.equal(sent('/settings/browser').filter((body) => body?.op === 'results').length, 5);
        assert.equal(applied.length, 1);
        assert.equal(first().request.lines[0]!.outcome, 'applied');
        assert.match(first().problem ?? '', /did not hear/);
    });

    test('whose results the bridge hears at the second telling, or heard at the first, says nothing of it any more', async () => {
        const done = request('r1', [mine({ outcome: 'applied' })], { state: 'decided', settled: true });
        for (const second of [() => json({ ok: true, request: done }), () => json({ ok: false, code: 'invalid', error: 'no such line waiting' }, 400)]) {
            await open(request('r1', [mine()]));
            answers['/settings/decide'] = () => json({ ok: true, request: request('r1', [mine({ outcome: 'page' })], { state: 'decided' }) });
            let told = 0;
            const problems: (string | null)[] = [];
            on_change = () => void problems.push(first().problem);
            answers['/settings/browser results'] = () => {
                held = [done];
                if (++told === 1) throw new Error('cut off');
                return second();
            };
            owner.act(settings_press({ id: 'r1', accept: ['browser.density'] }));
            await settle();
            assert.equal(told, 2);
            assert.match(problems.join(), /did not hear/);
            assert.deepEqual([first().problem, first().request.settled], [null, true]);
            owner.dispose();
        }
    });

    test('whose results met a bridge that broke off is told again, with the rows that still wait and no others', async () => {
        const FONT = 'browser.terminal_font_size';
        const both = (a: 'page' | 'applied', b: 'page' | 'applied') =>
            request('r1', [mine({ outcome: a }), mine({ key: FONT, outcome: b })], { state: 'decided', settled: a === b && a === 'applied' });
        for (const [status, half] of [[500, true], [502, false], [400, true]] as const) {
            await open(request('r1', [mine(), mine({ key: FONT })]));
            answers['/settings/decide'] = () => json({ ok: true, request: both('page', 'page') });
            let told = 0;
            answers['/settings/browser results'] = () => {
                if (++told === 1) {
                    held = [both(half ? 'applied' : 'page', 'page')];
                    return json({ error: 'broke off' }, status);
                }
                held = [both('applied', 'applied')];
                return json({ ok: true, request: held[0] });
            };
            owner.act(settings_press({ id: 'r1', accept: ['browser.density', FONT] }));
            await settle();
            await settle();
            const rows = sent('/settings/browser').filter((body) => body?.op === 'results').map((body) => (body!.results as { key: string }[]).map(({ key }) => key));
            assert.deepEqual(rows, [['browser.density', FONT], half ? [FONT] : ['browser.density', FONT]], String(status));
            assert.deepEqual([first().problem, first().request.settled], [null, true], String(status));
            owner.dispose();
        }
    });

    test('whose results are refused for rows that all still wait is told once', async () => {
        await open(request('r1', [mine()]));
        const over = request('r1', [mine({ outcome: 'page' })], { state: 'decided' });
        answers['/settings/decide'] = () => {
            held = [over];
            return json({ ok: true, request: over });
        };
        answers['/settings/browser results'] = () => json({ error: 'no' }, 400);
        owner.act(settings_press({ id: 'r1', accept: ['browser.density'] }));
        await settle();
        assert.equal(sent('/settings/browser').filter((body) => body?.op === 'results').length, 1);
        assert.match(first().problem ?? '', /did not hear/);
    });

    test('is over once it is drawn: CLOSE works while the bridge is still being told, and it is told', async () => {
        await open(request('r1', [mine()]));
        const over = request('r1', [mine({ outcome: 'page' })], { state: 'decided' });
        answers['/settings/decide'] = () => json({ ok: true, request: over });
        let told = 0;
        let go = (): void => {};
        answers['/settings/browser results'] = () => {
            if (++told === 1) throw new Error('down');
            return json({ ok: true, request: over });
        };
        waited = () => (told ? new Promise((resolve) => (go = resolve)) : Promise.resolve());
        owner.act(settings_press({ id: 'r1', accept: ['browser.density'] }));
        await settle();
        assert.deepEqual([first().pressing, first().request.lines[0]!.outcome], [null, 'applied']);
        owner.act(settings_press({ id: 'r1', close: true }));
        assert.equal(owner.view(), undefined);
        go();
        await settle();
        assert.equal(told, 2);
        assert.equal(owner.view(), undefined, 'the answer does not bring the card back');
    });

    test('of DISMISS puts the card away', async () => {
        await open(request('r1', [line('lamp')]));
        answers['/settings/decide'] = () => {
            held = [request('r1', [line('lamp')], { state: 'dismissed' })];
            return json({ ok: true, request: held[0] });
        };
        owner.act(settings_press({ id: 'r1', dismiss: true }));
        await settle();
        assert.deepEqual(sent('/settings/decide'), [{ id: 'r1', dismiss: true }]);
        assert.equal(owner.view(), undefined);
    });
});

test('a definitive refusal leaves the request open and the explanation in view', async () => {
    await open(request('r1', [line('lamp')]));
    answers['/settings/decide'] = () => json({ error: 'invalid selection' }, 400);
    owner.act(settings_press({ id: 'r1', accept: ['lamp'] }));
    await settle();
    assert.equal(first().problem, 'invalid selection');
    assert.equal(first().request.state, 'open');
    assert.equal(first().pressing, null);
    assert.deepEqual(applied, []);
});

test('returning to the visible page reports first and rereads the open request', async t => {
    const page = Object.assign(new EventTarget(), { hidden: true });
    for (const [key, value] of Object.entries({ document: page, window: new EventTarget() })) {
        const previous = Object.getOwnPropertyDescriptor(globalThis, key);
        Object.defineProperty(globalThis, key, { value, configurable: true });
        t.after(() => {
            if (previous) Object.defineProperty(globalThis, key, previous);
            else Reflect.deleteProperty(globalThis, key);
        });
    }
    await open(request('r1', [line('lamp')]));
    page.dispatchEvent(new Event('visibilitychange'));
    await settle();
    assert.deepEqual(paths(), []);
    page.hidden = false;
    page.dispatchEvent(new Event('visibilitychange'));
    await settle();
    assert.deepEqual(paths().slice(0, 2), ['/settings/browser report', '/settings/requests']);
});
