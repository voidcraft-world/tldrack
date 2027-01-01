import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { it } from 'node:test';

import { map_near_request_schema, map_near_reply_schema, type MapNearReply, type MapNearRequest } from '../src/map-near.ts';

const { request, reply } = JSON.parse(readFileSync(new URL('./fixtures/map-near.json', import.meta.url), 'utf8')) as { request: MapNearRequest; reply: MapNearReply };

it('only a repository-relative path crosses from the calling pane', () => {
  assert.deepEqual(map_near_request_schema.parse(request), request);
  for (const path of ['/x', '../x', 'a/../x', '.', 'a//b', 'x\\y', 'a\n', 'a\x1b']) {
    assert.equal(map_near_request_schema.safeParse({ ...request, path }).success, false);
  }
  assert.equal(map_near_request_schema.safeParse({ ...request, project: reply.project }).success, false);
});

it('requires bounded single-line evidence with a source and at most two checks', () => {
  assert.deepEqual(map_near_reply_schema.parse(reply), reply);
  const check = reply.rows[1]!;
  for (const rows of [[check, check, check], ...[{ source: check.ref }, { text: 'a\r' }, { text: '🔥'.repeat(59) }, { why: 'a\x1b' }, { focus: true }].map((change) => [{ ...check, ...change }])]) {
    assert.equal(map_near_reply_schema.safeParse({ ...reply, rows }).success, false);
  }
});
