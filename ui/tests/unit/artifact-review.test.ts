import test from 'node:test';
import assert from 'node:assert/strict';
import { parse_viewer_message, place_label, send_notes, tell_seen } from '../../src/agent-rack/artifact-review.ts';

const revision = 'b'.repeat(64);

test('a viewer message is one of two known shapes, cut to known fields', () => {
    const state = { type: 'artifact-viewer', revision, view: 'now', can_point: true, pointing: false };
    assert.deepEqual(parse_viewer_message({ ...state, note: 'do this' }), state);
    const pick = { type: 'artifact-pick', place: { kind: 'element', quote: 'Hi', path: '#a' } };
    assert.deepEqual(parse_viewer_message({ ...pick, note: 'x', place: { ...pick.place, note: 'x' } }), pick);
    const hidden = { ...pick, place: { ...pick.place, quote: 'H\u200bi\u202e\u{e0072}\u{e0075}' } };
    assert.deepEqual(parse_viewer_message(hidden), pick, 'what nobody can see is dropped');
    for (const bad of [
        null, 'artifact-pick', { type: 'artifact-send' }, { ...state, revision: 'x' }, { type: 'artifact-pick' },
        { type: 'artifact-pick', place: { kind: 'script' } },
        { type: 'artifact-pick', place: { kind: 'text', quote: 'x'.repeat(1001) } },
        { type: 'artifact-pick', place: { kind: 'spot', x: 101, y: 0 } },
    ]) assert.equal(parse_viewer_message(bad), null);
});

test('a place reads as what was pointed at', () => {
    assert.equal(place_label({ kind: 'page' }), 'Whole file');
    assert.equal(place_label({ kind: 'text', line: 3, quote: 'a\n  b' }), 'Line 3: a b');
    assert.equal(place_label({ kind: 'text', line: 3 }), 'Line 3');
    assert.equal(place_label({ kind: 'spot', x: 12.4, y: 80 }), 'Spot 12% across, 80% down');
    assert.equal(place_label({ kind: 'element', tag: 'hr' }), '<hr>');
});

test('the shelf sees only the revision pair and comments say which were written on an earlier revision', async t => {
    const address = { origin: 'https://shelf.test', key: 'shop', id: 'summary' };
    const base = 'a'.repeat(64);
    const sent: unknown[] = [];
    const replies = [{}, { delivered: true }, {}, { ok: false, message: 'file changed' }];
    t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
        sent.push([new URL(url).pathname, JSON.parse(String(init.body))]);
        return Response.json(replies.shift());
    });
    await tell_seen(address, revision, base);
    const place = { kind: 'page' as const };
    const notes = [base, revision].map((rev, i) => ({ note: String(i), id: 'local-' + i, place, revision: rev }));
    assert.deepEqual(await send_notes(address, revision, notes), { ok: true, delivered: true, reason: '' });
    assert.deepEqual(sent, [
        ['/plugin/agent-canvas/artifacts/seen', { key: 'shop', id: 'summary', revision, base }],
        ['/plugin/agent-canvas/artifacts/comment', { key: 'shop', id: 'summary', revision, notes: [
            { note: '0', place, older: true }, { note: '1', place, older: false },
        ] }],
    ]);
    assert.deepEqual(await send_notes(address, revision, notes), { ok: false, message: 'the bridge gave no readable answer' });
    assert.deepEqual(await send_notes(address, revision, notes), { ok: false, message: 'file changed' });
});
