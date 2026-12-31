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
    LOOK_MS,
    OPEN_POLL_MS,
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
let answers: Record<string, (body: Record<string, unknown>) => Response> = {};
let applied: AcceptedLine[][] = [];
let changed = 0;
let owner: SettingsRequestsOwner;
let origin = 0;
let density = 'dense';
let client = HERE;
let waited = async (): Promise<void> => {};

const json = (body: unknown, status = 200): Response => new Response(JSON.stringify(body), { status });
const refused = (code: string, state: string): Response => json({ ok: false, code, error: 'no', note: 'n', state }, 409);

async function bridge(input: Parameters<typeof fetch>[0], init?: RequestInit): Promise<Response> {
    const url = new URL(String(input));
    if (url.pathname === '/decision-secret') return json({ secret: 's'.repeat(43) });
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
    said.push({ path: url.pathname + url.search, body });
    const answer = answers[body?.op ? `${url.pathname} ${String(body.op)}` : url.pathname];
    if (answer) return answer(body ?? {});
    if (url.pathname === '/settings/browser') return json({ ok: true, settings: 1 });
    const id = url.searchParams.get('id');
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
        wait: () => waited(),
        on_change: () => (changed += 1),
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
    [client, waited] = [HERE, async () => {}];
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

    test('that did not land says so, and the request is still there to press', async () => {
        await open(request('r1', [line('lamp')]));
        answers['/settings/decide'] = () => {
            throw new Error('down');
        };
        owner.act(settings_press({ id: 'r1', accept: ['lamp'] }));
        await settle();
        assert.match(first().problem ?? '', /did not answer/);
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
