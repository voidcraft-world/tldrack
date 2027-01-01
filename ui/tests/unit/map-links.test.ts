import assert from 'node:assert/strict';
import test from 'node:test';
import { DECISION_SECRET_HEADER } from '@tldrack/schemas/decision-secret.ts';
import { map_correction_schema, map_links_reply_schema } from '@tldrack/schemas/map-links.ts';
import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { MapFailure } from '../../src/project-map/client.ts';
import { correct_link, inspect_links } from '../../src/project-map/link-client.ts';

import fixture from '../../../schemas/tests/fixtures/map-links.json' with { type: 'json' };

const reply = map_links_reply_schema.parse(fixture.reply);
const { project, record } = reply;
const row = reply.links[0]!;
const signal = new AbortController().signal;
set_bridge_origin('https://link.test');

test('operator presses send only the inspected key and last event and never the words or standing', async (t) => {
    const sent: RequestInit[] = [];
    const bodies = [{ secret: 'a'.repeat(32) }, reply, { ok: true, event: 2 }, { ok: true, event: 3 }];
    t.mock.method(globalThis, 'fetch', async (_url: string, init: RequestInit) => {
        sent.push(init);
        return Response.json(bodies.shift());
    });
    assert.deepEqual(await inspect_links(project, record, false, signal), reply);
    assert.equal(await correct_link(project, record, row, 'reject', signal), 2);
    const rejected = { ...row, standing: 'rejected', event: 2 };
    assert.equal(await correct_link(project, record, rejected, 'undo', signal), 3);
    for (const call of sent.slice(1)) assert.equal(new Headers(call.headers).get(DECISION_SECRET_HEADER), 'a'.repeat(32));
    const [reject, undo] = sent.slice(2).map(({ body }) => map_correction_schema.parse(JSON.parse(String(body))));
    assert.equal(reject!.link, row.link);
    assert.equal(reject!.if_event, 0);
    assert.equal(undo!.if_event, 2);
    assert.notEqual(undo!.press, reject!.press);
});

test('refuse cross-selection responses, wrong lists, stale receipts and malformed writes', async (t) => {
    const answers = [
        { ...reply, project: 'prj-000000000002' },
        { ...reply, record: row.to_id },
        { ...reply, links: [row, row] },
        reply,
        { ok: true, event: 2 },
    ];
    t.mock.method(globalThis, 'fetch', async (url: string) =>
        Response.json(new URL(url).pathname === '/decision-secret' ? { secret: 'a'.repeat(32) } : answers.shift())
    );
    for (const dismissed of [false, false, false, true])
        await assert.rejects(inspect_links(project, record, dismissed, signal), MapFailure);
    await assert.rejects(correct_link(project, record, { ...row, event: 2 }, 'undo', signal), MapFailure);
    await assert.rejects(inspect_links(project, 'foreign', false, signal), MapFailure);
    await assert.rejects(correct_link(project, record, { ...row, link: 'foreign' }, 'confirm', signal), MapFailure);
    assert.equal(answers.length, 0);
});
