import test from 'node:test';
import assert from 'node:assert/strict';

import { DECISION_SECRET_HEADER } from '@tldrack/schemas/lead.ts';

import { decision_secret_cache } from '../../src/agent-rack/decision-secret.ts';

import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import {
    changes_needed,
    default_changes,
    fetch_features,
    group_features,
    lite_changes,
    parse_features,
    set_features,
    waits_for_restart,
    type Feature,
} from '../../src/settings/features-client.ts';

/** One row as `GET /features` sends it (`bridge/tldrack/features.py` `view`). */
function row(over: Partial<Feature> = {}): Feature {
    return {
        key: 'code_watch',
        group: 'bridge',
        title: 'Code watch',
        does: 'Notices when the source changed.',
        cost: 'Hashes the source every 5 s.',
        without: 'The bridge no longer knows its code is stale.',
        on: true,
        applies: 'now',
        pending: false,
        lite: true,
        default: true,
        ...over,
    };
}
const laya = row({ key: 'plugin:laya', group: 'plugins', title: 'laya', applies: 'restart', lite: false });

test('a feature list is read row by row, with the bridge’s own error beside it', () => {
    const view = parse_features({ features: [row(), laya], error: null });
    assert.deepEqual(view, { features: [row(), laya], error: null, unreadable: 0, builtins: [] });
    assert.equal(parse_features({ features: [], error: 'features.json could not be read' })?.error, 'features.json could not be read');
    // `error` may be absent on a bridge that has nothing to say.
    assert.equal(parse_features({ features: [] })?.error, null);
});

test('one row this page cannot read costs that row, and is counted', () => {
    const view = parse_features({
        features: [row(), { ...row({ key: 'later' }), applies: 'someday' }, { key: 'bare' }, 'nonsense', row({ key: 'ledger_ingest' })],
        error: null,
    });
    assert.deepEqual(view?.features.map((feature) => feature.key), ['code_watch', 'ledger_ingest']);
    assert.equal(view?.unreadable, 3);
});

test('a repeated key keeps its first row: two switches must never share one answer', () => {
    const view = parse_features({ features: [row({ on: true }), row({ on: false })], error: null });
    assert.equal(view?.features.length, 1);
    assert.equal(view?.features[0]?.on, true);
    assert.equal(view?.unreadable, 1);
});

test('a body that is not a feature list is no view at all', () => {
    for (const body of [null, 'features', [], {}, { features: 'all' }, { features: [], error: 7 }]) {
        assert.equal(parse_features(body), null, JSON.stringify(body));
    }
});

test('rows are grouped in page order, and a group the bridge adds later is drawn after the known two', () => {
    const groups = group_features([laya, row({ key: 'x', group: 'experiments' }), row()]);
    assert.deepEqual(groups.map((group) => group.id), ['bridge', 'plugins', 'experiments']);
    assert.deepEqual(groups.map((group) => group.features.map((feature) => feature.key)), [['code_watch'], ['plugin:laya'], ['x']]);
    assert.equal(groups[2]?.title, 'experiments');
    // No rows, no card.
    assert.deepEqual(group_features([laya]).map((group) => group.id), ['plugins']);
});

test('only a restart switch whose answer is not live yet waits for a restart', () => {
    assert.equal(waits_for_restart(row({ applies: 'restart', pending: true })), true);
    assert.equal(waits_for_restart(row({ applies: 'restart', pending: false })), false);
    assert.equal(waits_for_restart(row({ applies: 'now', pending: true })), false);
});

test('LITE turns off exactly the switches the bridge marks lite; DEFAULTS puts every switch at its own default', () => {
    const features = [row(), row({ key: 'ledger_ingest', on: false }), laya];
    assert.deepEqual(lite_changes(features), { code_watch: false, ledger_ingest: false });
    assert.deepEqual(default_changes(features), { code_watch: true, ledger_ingest: true, 'plugin:laya': true });
    assert.equal(changes_needed(features, lite_changes(features)), 1);
    assert.equal(changes_needed(features, default_changes(features)), 1);
    assert.equal(changes_needed([row({ on: false })], lite_changes([row({ on: false })])), 0);
});

test('DEFAULTS never switches on a part that ships off: auto-update acts with no click', () => {
    const auto = (on: boolean): Feature => row({ key: 'auto_update', title: 'Auto-update', lite: false, default: false, on });
    // Off already: DEFAULTS has nothing to do, and must not send `true`.
    assert.deepEqual(default_changes([row(), auto(false)]), { code_watch: true, auto_update: false });
    assert.equal(changes_needed([row(), auto(false)], default_changes([row(), auto(false)])), 0);
    // Switched on by the operator: DEFAULTS puts it back off.
    assert.equal(changes_needed([row(), auto(true)], default_changes([row(), auto(true)])), 1);
});

test('a row from a bridge that predates `default` ran by default: it reads as on', () => {
    const { default: _dropped, ...older } = row();
    assert.equal(parse_features({ features: [older] })?.features[0]?.default, true);
    assert.equal(parse_features({ features: [{ ...older, default: false }] })?.features[0]?.default, false);
    // A `default` that is not a boolean is a row this page cannot read, like any other field.
    assert.equal(parse_features({ features: [{ ...older, default: 'off' }] })?.unreadable, 1);
});

// ── what became of a plugin (the PLUGINS tab's readouts) ─────────────────────

test('a plugin row carries its load state, and a word this page does not know reads as null', () => {
    const sent = (over: Record<string, unknown>) => parse_features({ features: [{ ...laya, ...over }] })?.features[0];
    assert.deepEqual(
        [sent({ state: 'loaded', error: null, mounted_as: 'laya' })?.state, sent({ state: 'loaded', mounted_as: 'laya' })?.mounted_as],
        ['loaded', 'laya'],
    );
    assert.deepEqual([sent({ state: 'failed', error: 'ImportError' })?.state, sent({ state: 'failed', error: 'ImportError' })?.error], ['failed', 'ImportError']);
    assert.equal(sent({ state: 'skipped', error: 'local-llm' })?.error, 'local-llm');
    assert.equal(sent({ state: 'off' })?.state, 'off');
    assert.equal(sent({ state: 'idle', mounted_as: 'laya' })?.state, 'idle');
    // A state from a newer bridge, a null, a wrong type: unknown, and the row and its switch are still drawn.
    for (const state of ['quarantined', null, 7, {}, '']) {
        const read = sent({ state, error: 7, mounted_as: ['laya'] });
        assert.deepEqual([read?.key, read?.state, read?.error, read?.mounted_as], ['plugin:laya', null, null, null], JSON.stringify(state));
    }
    assert.equal(parse_features({ features: [{ ...laya, state: 7 }] })?.unreadable, 0, 'a readout never costs a row');
    // A long word is cut, never refused.
    assert.equal(sent({ state: 'failed', error: 'E'.repeat(500) })?.error?.length, 120);
});

test('`needs_setting` is yes, no or not said: anything but a boolean is not said, and costs no row', () => {
    const sent = (over: Record<string, unknown>) => parse_features({ features: [{ ...laya, ...over }] })?.features[0];
    assert.equal(sent({ needs_setting: true })?.needs_setting, true);
    assert.equal(sent({ needs_setting: false })?.needs_setting, false);
    for (const value of [null, 'yes', 1, {}]) assert.equal(sent({ needs_setting: value })?.needs_setting, null, JSON.stringify(value));
    assert.equal(sent({})?.needs_setting, undefined, 'a bridge that predates it sends none');
    assert.equal(parse_features({ features: [{ ...laya, needs_setting: 'yes' }] })?.unreadable, 0);
});

test('`enable_key` is sent back as given: a short string whole, anything else is no key, and it costs no row', () => {
    const sent = (over: Record<string, unknown>) => parse_features({ features: [{ ...laya, ...over }] })?.features[0];
    assert.equal(sent({ enable_key: 'enabled:laya' })?.enable_key, 'enabled:laya');
    for (const value of [null, '', 7, true, {}, 'k'.repeat(121)]) assert.equal(sent({ enable_key: value })?.enable_key, null, JSON.stringify(value));
    assert.equal(sent({})?.enable_key, undefined, 'a bridge that predates it sends none');
    assert.equal(parse_features({ features: [{ ...laya, enable_key: 7 }] })?.unreadable, 0);
});

test('`setting_said` is one of the bridge’s four words: any other value is not said, and costs no row', () => {
    const sent = (over: Record<string, unknown>) => parse_features({ features: [{ ...laya, ...over }] })?.features[0];
    for (const word of ['yes', 'no', 'silent', 'unreadable']) assert.equal(sent({ setting_said: word })?.setting_said, word);
    for (const value of [null, '', true, false, 'maybe', 7, {}]) assert.equal(sent({ setting_said: value })?.setting_said, null, JSON.stringify(value));
    assert.equal(sent({})?.setting_said, undefined, 'a bridge that predates it sends none');
    assert.equal(parse_features({ features: [{ ...laya, setting_said: 'maybe' }] })?.unreadable, 0);
});

test('a bridge that predates the load state sends none of it, and the row says nothing about it', () => {
    const read = parse_features({ features: [laya], error: null });
    assert.deepEqual(read?.features[0], laya);
    assert.equal(read?.features[0]?.state, undefined);
    assert.deepEqual(read?.builtins, []);
});

test('the built-in plugins are a list of short names; anything else is no names', () => {
    assert.deepEqual(parse_features({ features: [], builtins: ['local-llm', 'local-llm', 'second'] })?.builtins, ['local-llm', 'second']);
    for (const builtins of [null, 'local-llm', { name: 'local-llm' }, 7]) assert.deepEqual(parse_features({ features: [], builtins })?.builtins, [], JSON.stringify(builtins));
    assert.deepEqual(parse_features({ features: [], builtins: ['ok', 7, '', null, 'x'.repeat(500)] })?.builtins, ['ok']);
});

// ── the wire ─────────────────────────────────────────────────────────────────
// A non-loopback origin, so the request skips the local-access gate and reaches the stubbed `fetch`.
const ORIGIN = 'https://machine.example';

async function with_fetch<T>(stub: (url: string, init?: RequestInit) => Promise<Response>, run: () => Promise<T>): Promise<T> {
    const real = globalThis.fetch;
    globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) => stub(String(input), init)) as typeof fetch;
    set_bridge_origin(ORIGIN);
    try {
        return await run();
    } finally {
        globalThis.fetch = real;
    }
}

const SECRET = 's'.repeat(32);

test('GET /features answers the view; POST /features sends {"set": …} with the decision secret and answers the view after it', async () => {
    const calls: Array<{ url: string; method: string; body: unknown; secret: string | null }> = [];
    const stub = async (url: string, init?: RequestInit): Promise<Response> => {
        if (url === `${ORIGIN}/decision-secret`) return Response.json({ secret: SECRET });
        const secret = new Headers(init?.headers).get(DECISION_SECRET_HEADER);
        calls.push({ url, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : null, secret });
        return Response.json({ features: [row({ on: init?.method !== 'POST' })], error: null });
    };
    const read = await with_fetch(stub, fetch_features);
    assert.ok(read.ok);
    assert.equal(read.data.features[0]?.on, true);
    const written = await with_fetch(stub, () => set_features({ code_watch: false }));
    assert.ok(written.ok);
    assert.equal(written.data.features[0]?.on, false);
    assert.deepEqual(calls, [
        { url: `${ORIGIN}/features`, method: 'GET', body: null, secret: null },
        { url: `${ORIGIN}/features`, method: 'POST', body: { set: { code_watch: false } }, secret: SECRET },
    ]);
});

test('a write the bridge refuses the page is sent once more with a fresh secret, and then says why', async () => {
    const sent: (string | null)[] = [];
    let handed = 0;
    const restarted = (answers: number[]) => async (url: string, init?: RequestInit): Promise<Response> => {
        if (url.endsWith('/decision-secret')) return Response.json({ secret: String(++handed).repeat(32) });
        sent.push(new Headers(init?.headers).get(DECISION_SECRET_HEADER));
        return Response.json({ features: [row({})], error: 'wrong decision secret' }, { status: answers.shift() });
    };
    // The secret of the test above is still held: the bridge restarted since.
    assert.ok((await with_fetch(restarted([403, 200]), () => set_features({ code_watch: true }))).ok);
    assert.deepEqual(sent, [SECRET, '1'.repeat(32)]);
    const shut = await with_fetch(restarted([403, 403]), () => set_features({ code_watch: true }));
    assert.deepEqual([!shut.ok && shut.kind, !shut.ok && shut.status, sent.length], ['refused', 403, 4]);
});

test('with no secret nothing is written, and a dead bridge is told from one that will not hand it over', async () => {
    const asked: string[] = [];
    const no_secret = (answer: () => Response) => async (url: string): Promise<Response> => {
        asked.push(new URL(url).pathname);
        return answer();
    };
    set_bridge_origin(ORIGIN);
    decision_secret_cache((path) => `${ORIGIN}${path}`).invalidate();
    const refused = await with_fetch(no_secret(() => Response.json({}, { status: 403 })), () => set_features({ code_watch: true }));
    assert.deepEqual([!refused.ok && refused.kind, !refused.ok && refused.status], ['refused', 403]);
    const dead = await with_fetch(no_secret(() => { throw new TypeError('fetch failed'); }), () => set_features({ code_watch: true }));
    assert.deepEqual([!dead.ok && dead.kind, !dead.ok && dead.status], ['unreachable', 0]);
    assert.deepEqual(new Set(asked), new Set(['/decision-secret']));
});

test('a refusal carries the bridge’s sentence, an older bridge is "missing", silence is "unreachable"', async () => {
    const refused = await with_fetch(async (url) => url.endsWith('/decision-secret') ? Response.json({ secret: SECRET }) : Response.json({ error: 'unknown feature: nope' }, { status: 400 }), () => set_features({ nope: true }));
    assert.deepEqual([refused.ok, !refused.ok && refused.kind, !refused.ok && refused.error], [false, 'refused', 'unknown feature: nope']);

    const missing = await with_fetch(async () => Response.json({ error: 'not found' }, { status: 404 }), fetch_features);
    assert.equal(!missing.ok && missing.kind, 'missing');

    const silent = await with_fetch(async () => {
        throw new TypeError('fetch failed');
    }, fetch_features);
    assert.equal(!silent.ok && silent.kind, 'unreachable');
    assert.match(!silent.ok ? silent.error : '', /not reachable on machine\.example\/features/);
    assert.equal(!silent.ok && silent.status, 0);
});

test('a 200 that is not a feature list is "invalid", never data', async () => {
    const result = await with_fetch(async () => Response.json({ sections: [] }), fetch_features);
    assert.equal(!result.ok && result.kind, 'invalid');
    assert.match(!result.ok ? result.error : '', /a feature list this page cannot read/);
});

test('a press an older bridge’s preflight stops goes once more without the secret, and one a current bridge took is not made twice', async () => {
    const pressed: boolean[] = [];
    const across = (plain: () => Response) => async (url: string, init?: RequestInit): Promise<Response> => {
        if (url.endsWith('/decision-secret')) return Response.json({ secret: SECRET });
        pressed.push(new Headers(init?.headers).has(DECISION_SECRET_HEADER));
        if (pressed.at(-1)) throw new TypeError('fetch failed'); // the preflight, or an answer that was lost on the way
        return plain();
    };
    const older = await with_fetch(across(() => Response.json({ features: [row({ on: false })], error: null })), () => set_features({ code_watch: false }));
    assert.ok(older.ok && older.data.features[0]?.on === false);
    const lost = await with_fetch(across(() => Response.json({}, { status: 403 })), () => set_features({ code_watch: false }));
    assert.deepEqual([!lost.ok && lost.kind, !lost.ok && lost.status], ['unreachable', 0], 'the first press is the one reported');
    assert.deepEqual(pressed, [true, false, true, false]);
});
