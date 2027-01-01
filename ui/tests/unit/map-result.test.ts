import assert from 'node:assert/strict';
import test, { type TestContext } from 'node:test';
import { DECISION_SECRET_HEADER } from '@tldrack/schemas/decision-secret.ts';
import { MAP_CARD_DOUBTS, MAP_CARD_ENDS, MAP_CARD_WAITS, map_card_reply_schema } from '@tldrack/schemas/map-cards.ts';
import { MAP_LINE_MAX, MAP_TEXT_MAX, parse_map_request } from '@tldrack/schemas/project-map.ts';
import fixture from '../../../schemas/tests/fixtures/map-cards.json' with { type: 'json' };
import { LocalAccessBlocked } from '../../src/engine/terminal/local-network-gate.ts';
import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { card_call, digest_call, mark_seen, day_edge, DOUBTS, next_as_idea, SETTLED, WAITS } from '../../src/project-map/card-client.ts';
import { MapFailure } from '../../src/project-map/client.ts';

set_bridge_origin('https://bridge.test');
const { session_reply, words_reply, cards_reply, session_request, cards_request } = fixture.values;
const project = session_reply.project.id;
const { card } = map_card_reply_schema.parse(fixture.values.reply);
const signal = new AbortController().signal;
const without_op = ({ op: _op, ...asked }: { op: string }) => asked;

function serve(t: TestContext, ...replies: Response[]) {
    const calls: RequestInit[] = [];
    t.mock.method(globalThis, 'fetch', async (_url: string, init: RequestInit) => {
        calls.push(init ?? {});
        return replies.shift()!;
    });
    return calls;
}

test('how a card stands and the list of cards are read without the decision secret', async (t) => {
    const calls = serve(t, Response.json(session_reply), Response.json(cards_reply));
    assert.deepEqual(await card_call('session', { project, card: session_reply.card }, signal), session_reply);
    const asked = without_op(cards_request) as Parameters<typeof card_call<'cards'>>[1];
    assert.deepEqual(await card_call('cards', asked, signal), cards_reply);
    assert.deepEqual(calls.map(({ body }) => JSON.parse(String(body))), [session_request, cards_request]);
    for (const { headers } of calls) assert.equal(new Headers(headers).has(DECISION_SECRET_HEADER), false);
});

test('the messages of a turn are asked for as the operator', async (t) => {
    const calls = serve(t, Response.json({ secret: 'a'.repeat(32) }), Response.json(words_reply));
    assert.deepEqual(await card_call('words', { project, source: words_reply.source.id }, signal), words_reply);
    assert.equal(new Headers(calls.at(-1)!.headers).get(DECISION_SECRET_HEADER), 'a'.repeat(32));
});

test('a reply about another project, one of another shape and a refusal are all failures', async (t) => {
    const elsewhere = 'prj-0b0b0b0b0b0b';
    const other = { ...session_reply, project: { ...session_reply.project, id: elsewhere }, source: { ...session_reply.source, project: elsewhere } };
    serve(
        t,
        Response.json(other),
        Response.json({ ...session_reply, messages: [] }),
        Response.json({ ok: false, code: 'unknown_ref', error: 'no' }, { status: 404 })
    );
    const failed = (code: string) => (error: unknown) => error instanceof MapFailure && error.code === code;
    const ask = () => card_call('session', { project, card: session_reply.card }, signal);
    await assert.rejects(ask, failed('fault'));
    await assert.rejects(ask, failed('fault'));
    await assert.rejects(ask, (error) => error instanceof MapFailure);
    await assert.rejects(() => card_call('session', { project, card: 'idea-000000000001' }, signal), failed('invalid'));
});

test('every end, wait and doubt of a card has its own words', () => {
    for (const [words, codes] of [[SETTLED, MAP_CARD_ENDS], [WAITS, MAP_CARD_WAITS], [DOUBTS, MAP_CARD_DOUBTS]] as const) {
        assert.deepEqual(Object.keys(words).sort(), [...codes].sort());
        assert.equal(new Set(Object.values(words)).size, codes.length);
    }
});

test('a next decision starts a draft that the map would take, however long it is, and a finished card starts none', () => {
    const pin = (fields: ReturnType<typeof next_as_idea>) =>
        parse_map_request(
            JSON.stringify({
                op: 'pin', project, press: 'press-0001', origin: card.evidence[0], evidence: [card.id],
                test: null, owner: null, revisit: null, scope: null, ...fields,
            })
        ).success;
    const fields = next_as_idea(card)!;
    assert.equal(fields.title, 'Which fold the shop sells');
    assert.equal(fields.detail, 'What would change: Whether the wide hull is worth its paper\n\nStop if: The narrow hull floats as long');
    assert.ok(pin(fields));
    const decision = 'Which fold,\nand ' + 'which paper '.repeat(150);
    const long = next_as_idea({ ...card, card: { ...card.card!, next: { decision, changes: 'x'.repeat(MAP_TEXT_MAX), unless: null } } })!;
    assert.ok(long.title!.length <= MAP_LINE_MAX && long.title!.endsWith('…') && !long.title!.includes('\n'));
    assert.ok(long.detail!.startsWith(decision) && long.detail!.length <= MAP_TEXT_MAX);
    assert.ok(pin(long));
    assert.equal(next_as_idea({ ...card, card: { ...card.card!, next: null } }), undefined);
    assert.equal(next_as_idea({ ...card, card: null }), undefined);
});

test('a day of the filter is whole, and one that is no date asks for nothing', () => {
    const since = day_edge('2026-03-02', false)!;
    const until = day_edge('2026-03-02', true)!;
    assert.equal(new Date(since * 1000).getHours(), 0);
    assert.equal(until + 1, day_edge('2026-03-03', false));
    assert.ok(until > since);
    assert.equal(day_edge('', false), null);
    assert.equal(day_edge('soon', true), null);
});

test('digest calls require the operator secret and check the project, receipt and saved limit', async (t) => {
    const elsewhere = 'prj-0b0b0b0b0b0b';
    const today = { project: session_reply.project, rev: 8, day: '2030-03-17', limit: 3, entries: [] };
    set_bridge_origin('https://digest.test');
    const calls = serve(t, Response.json({ secret: 'b'.repeat(32) }), Response.json(today), Response.json(today),
        Response.json({ ok: true, card: 'result-000000000099', seen_at: 123, replayed: false }),
        Response.json({ ok: true, limit: 2 }), Response.json({ ...today, extra: true }));
    assert.deepEqual(await digest_call({ op: 'allocate_slots', project }, signal), today);
    await assert.rejects(digest_call({ op: 'digest', project: elsewhere }, signal), MapFailure);
    await assert.rejects(digest_call({ op: 'mark_seen', project, card: card.id, rev: 8 }, signal), MapFailure);
    await assert.rejects(digest_call({ op: 'digest_limit', limit: 0 }, signal), MapFailure);
    await assert.rejects(digest_call({ op: 'digest', project }, signal), MapFailure);
    await assert.rejects(digest_call({ op: 'digest_limit', limit: 11 }, signal), MapFailure);
    assert.equal(calls.length, 6);
    for (const { headers } of calls.slice(1)) assert.equal(new Headers(headers).get(DECISION_SECRET_HEADER), 'b'.repeat(32));
});

test('only a confirmed receipt shows Seen and only loss of access clears the card', async (t) => {
    set_bridge_origin('https://seen.test');
    let reply: Error | Response = new TypeError('offline');
    t.mock.method(globalThis, 'fetch', async (_url: string, init: RequestInit) => {
        if (!init.body) return Response.json({ secret: 'c'.repeat(32) });
        if (reply instanceof Error) throw reply;
        return reply;
    });
    const mark = () => mark_seen(project, card.id, card.rev, signal);
    assert.equal(await mark(), false);
    reply = Response.json({ ok: false, code: 'ahead', error: 'Ahead' }, { status: 409 });
    assert.equal(await mark(), false);
    reply = Response.json({});
    assert.equal(await mark(), false);
    reply = Response.json({ ok: true, card: card.id, seen_at: 1100, replayed: false });
    assert.equal(await mark(), true);
    reply = new LocalAccessBlocked('denied');
    await assert.rejects(mark, LocalAccessBlocked);
    reply = Response.json({ ok: false, code: 'off', error: 'Off' }, { status: 503 });
    await assert.rejects(mark, MapFailure);
});
