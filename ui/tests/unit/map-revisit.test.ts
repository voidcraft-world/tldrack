import assert from 'node:assert/strict';
import test from 'node:test';
import { DECISION_SECRET_HEADER } from '@tldrack/schemas/decision-secret.ts';
import { map_revisits_reply_schema } from '@tldrack/schemas/map-revisit.ts';
import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { MapFailure } from '../../src/project-map/client.ts';
import { CHECK_WORDS, CLOSED_WORDS, dismissal_sender, path_words, read_revisits, RELEVANCE_WORDS, repeats_words, TURN_WORDS } from '../../src/project-map/revisit-client.ts';

import fixture from '../../../schemas/tests/fixtures/map-revisit.json' with { type: 'json' };

const step = (note: string) => fixture.exchange.find((each) => each.note === note)!;
const list = step('One decision and one parked idea').reply;
const { notices, project } = map_revisits_reply_schema.parse(list);
const notice = notices[0]!;
const receipt = step('The first is dismissed').reply;
const signal = new AbortController().signal;
set_bridge_origin('https://revisit.test');

/** Answers each request to /map with the next of these, and keeps what was sent. */
function answer(t: test.TestContext, ...answers: Array<object | Error>) {
    const sent: RequestInit[] = [];
    t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
        if (new URL(url).pathname === '/decision-secret') return Response.json({ secret: 'a'.repeat(32) });
        sent.push(init);
        const next = answers.shift()!;
        if (next instanceof Error) throw next;
        return Response.json(next, { status: 'code' in next ? 422 : 200 });
    });
    return sent;
}
const bodies = (sent: RequestInit[]) => sent.map(({ body }) => JSON.parse(String(body)));
const code = (wanted: string) => (error: unknown) => error instanceof MapFailure && error.code === wanted;

test('the list is asked for as the operator, and one of another project is a fault', async (t) => {
    const sent = answer(t, list, list);
    assert.equal((await read_revisits(project.id, signal)).notices.length, 2);
    assert.deepEqual(bodies(sent), [{ op: 'revisits', project: project.id }]);
    assert.ok(new Headers(sent[0]!.headers).get(DECISION_SECRET_HEADER));
    await assert.rejects(read_revisits('prj-0c0c0c0c0c0c', signal), code('fault'));
});

test('a dismissal names the evidence that was seen, and a lost answer is the same press again', async (t) => {
    const back = { ...receipt, dismissed: false };
    const sent = answer(t, new TypeError('gone'), receipt, back, receipt);
    const send = dismissal_sender();
    await assert.rejects(send(project.id, notice, true, signal));
    assert.equal((await send(project.id, notice, true, signal)).dismissed, true);
    await send(project.id, notice, false, signal);
    await send(project.id, notice, true, signal);
    const [lost, again, undone, anew] = bodies(sent);
    assert.deepEqual(again, lost);
    assert.deepEqual([lost.branch, lost.key, lost.dismissed], [notice.branch.id, notice.key, true]);
    assert.equal(undone.dismissed, false);
    assert.equal(new Set([lost.press, undone.press, anew.press]).size, 3, 'a new wish is a new press');
});

test('a receipt of something else, and evidence that changed, are no dismissal', async (t) => {
    answer(t, { ...receipt, branch: 'idea-00000000000f' }, { ...receipt, dismissed: false }, step('Evidence that nobody saw').reply);
    await assert.rejects(dismissal_sender()(project.id, notice, true, signal), code('fault'));
    await assert.rejects(dismissal_sender()(project.id, notice, true, signal), code('fault'));
    await assert.rejects(dismissal_sender()(project.id, notice, true, signal), code('bad_transition'));
});

test('the words say what came and by which way, and never that the choice was wrong', () => {
    const [fact] = notice.facts;
    const said = fact!.paths.map(path_words);
    assert.ok(said.some((line) => line.startsWith('A link to this choice · ')));
    assert.ok(said.some((line) => line.startsWith('You read it as: contradicts “')));
    assert.equal(path_words({ by: 'evidence', goal: null, case: null, title: null, reason: null }), 'A link to what this choice rests on');
    assert.deepEqual([0, 1, 3].map((repeats) => repeats_words({ repeats })), [null, '1 other record is of the same test.', '3 other records are of the same test.']);
    const words = [CHECK_WORDS, CLOSED_WORDS, RELEVANCE_WORDS, TURN_WORDS].flatMap((each) => Object.values(each)).join(' ');
    assert.doesNotMatch(words, /wrong|must|should|failed|invalid/i);
});
