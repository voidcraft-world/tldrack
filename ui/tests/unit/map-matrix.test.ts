import assert from 'node:assert/strict';
import test from 'node:test';
import { DECISION_SECRET_HEADER } from '@tldrack/schemas/decision-secret.ts';
import { MAP_CASE_GROUPS, map_case_evidence_reply_schema, map_cases_reply_schema, map_read_case_request_schema } from '@tldrack/schemas/map-cases.ts';
import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { LocalAccessBlocked } from '../../src/engine/terminal/local-network-gate.ts';
import { cell_label, coverage_words, grid_move, is_map_lost, owner_page, read_case_evidence, read_cases, reading_sender, tally_words } from '../../src/project-map/case-client.ts';
import { MapFailure } from '../../src/project-map/client.ts';

import fixture from '../../../schemas/tests/fixtures/map-cases.json' with { type: 'json' };

const reply_of = (note: string) => fixture.exchange.find((step) => step.note === note)!.reply;
const off = map_cases_reply_schema.parse(reply_of('Bugs are switched off'));
const near = map_cases_reply_schema.parse(reply_of('What was measured is near every case, and shows none'));
const both = map_case_evidence_reply_schema.parse(reply_of('One for it and one against it'));
const late = reply_of('A page that is late');
const project = off.project.id;
const place = { project, goal: both.goal, goal_rev: both.goal_rev, case: both.case.id };
const reading = { ref: both.evidence[0]!.ref, if_read: 0, verdict: 'elsewhere', reason: 'It is processor time.', conditions: null } as const;
const receipt = { ok: true, rev: 20, case: place.case, ref: reading.ref, replayed: false };
const signal = new AbortController().signal;
set_bridge_origin('https://cases.test');

/** Answers each request to /map with the next of these, and keeps what was sent. */
function answer(t: test.TestContext, ...answers: Array<Response | Error>) {
    const sent: RequestInit[] = [];
    t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
        if (new URL(url).pathname === '/decision-secret') return Response.json({ secret: 'a'.repeat(32) });
        sent.push(init);
        const next = answers.shift()!;
        if (next instanceof Error) throw next;
        return next;
    });
    return sent;
}
const bodies = (sent: RequestInit[]) => sent.map(({ body }) => JSON.parse(String(body)));
const code = (wanted: string) => (error: unknown) => error instanceof MapFailure && error.code === wanted;

test('a processor result that is near is no evidence, and a source that is off is no gap', () => {
    assert.equal(tally_words(near.goals[0]!), '5 cases to prove · 5 unmeasured · 1 excluded');
    assert.equal(tally_words(off.goals[0]!), '5 cases to prove · 1 supported · 1 contradicted · 2 unmeasured · 1 unavailable · 1 excluded');
    const row = off.cases[3]!;
    assert.equal(cell_label(row, 'supports'), 'Supports: 0 records. The end of a turn is confirmed within a second · busy, 3D on. Unmeasured.');
    assert.match(cell_label(row, 'elsewhere'), /^Does not cover: 1 record\./);
});

test('what a source covers is said with its reason in words, and alone when it has none', () => {
    assert.equal(coverage_words({ state: 'covered', reason: null }), 'covered');
    assert.equal(coverage_words({ state: 'partial', reason: 'older_unread' }), 'partial · older unread');
});

test('only a failure of the map itself takes the whole map away', () => {
    for (const lost of ['off', 'unknown_project', 'not_operator'] as const) assert.equal(is_map_lost(new MapFailure(lost)), true, lost);
    assert.equal(is_map_lost(new LocalAccessBlocked('denied')), true);
    for (const kept of ['stale_rev', 'invalid', 'fault'] as const) assert.equal(is_map_lost(new MapFailure(kept)), false, kept);
    assert.equal(is_map_lost(new TypeError('Failed to fetch')), false);
});

test('the keys stay inside the table and leave every other key alone', () => {
    const last = MAP_CASE_GROUPS.length - 1;
    assert.deepEqual(grid_move('ArrowUp', [0, 2], 6), [0, 2]);
    assert.deepEqual(grid_move('ArrowDown', [4, 2], 6), [5, 2]);
    assert.deepEqual(grid_move('ArrowDown', [5, 2], 6), [5, 2]);
    assert.deepEqual(grid_move('ArrowLeft', [1, 0], 6), [1, 0]);
    assert.deepEqual(grid_move('ArrowRight', [1, last], 6), [1, last]);
    assert.deepEqual(grid_move('Home', [3, 2], 6), [3, 0]);
    assert.deepEqual(grid_move('End', [3, 2], 6, true), [5, last]);
    for (const key of ['Tab', 'Enter', ' ', 'a']) assert.equal(grid_move(key, [0, 0], 6), null);
});

test('a finding and a review open on their own page, and a result has none', () => {
    assert.equal(owner_page({ owner: 'f-0123456789ab', kind: 'finding' }), 'findings.html#finding=f-0123456789ab');
    assert.equal(owner_page({ owner: 'audit-0123456789ab', kind: 'review' }), 'findings.html#review=audit-0123456789ab');
    assert.equal(owner_page(both.evidence[0]!), null);
});

test('each read names the project, the goal and its revision, and a reply of another is refused', async (t) => {
    const other = { ...off, project: { ...off.project, id: 'prj-000000000009' } };
    const sent = answer(t, Response.json(off), Response.json(other), Response.json(off), Response.json(both), Response.json(both));
    assert.deepEqual(await read_cases(project, null, null, signal), off);
    await assert.rejects(read_cases(project, null, null, signal), code('fault'));
    await assert.rejects(read_cases(project, off.goal, 5, signal), code('fault'), 'not the moment that was asked for');
    assert.deepEqual(await read_case_evidence(place, null, signal), both);
    await assert.rejects(read_case_evidence({ ...place, case: off.cases[0]!.id }, null, signal), code('fault'));
    for (const { headers } of sent) assert.equal(new Headers(headers).get(DECISION_SECRET_HEADER), 'a'.repeat(32));
    const [all, , then, one] = bodies(sent);
    assert.deepEqual(all, { op: 'cases_at', project });
    assert.deepEqual(then, { op: 'cases_at', project, goal: off.goal, known_at: 5 });
    assert.deepEqual(one, { op: 'case_evidence', ...place });
});

test('a lost answer repeats the same press, and other words are another one', async (t) => {
    const sent = answer(t, new Error('lost'), Response.json(receipt), Response.json(receipt), Response.json({ ...receipt, case: off.cases[0]!.id }));
    const send = reading_sender();
    await assert.rejects(send(place, reading, signal));
    assert.equal((await send(place, reading, signal)).rev, 20);
    await send(place, { ...reading, reason: 'Nobody scrolled.' }, signal);
    await assert.rejects(send(place, reading, signal), code('fault'), 'a receipt of another case');
    const [lost, again, other] = bodies(sent).map((body) => map_read_case_request_schema.parse(body));
    assert.deepEqual(again, lost);
    assert.notEqual(other!.press, lost!.press);
});

test('a reading that somebody else changed is told from a fault, and one with no reason is never sent', async (t) => {
    const sent = answer(t, Response.json(late, { status: 409 }));
    const send = reading_sender();
    await assert.rejects(send(place, reading, signal), code('stale_rev'));
    await assert.rejects(send(place, { ...reading, reason: '' }, signal), code('invalid'));
    assert.equal(sent.length, 1);
});
