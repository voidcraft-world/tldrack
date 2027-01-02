import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { it } from 'node:test';

import { map_recall_request_schema, map_recall_reply_schema, map_near_request_schema, map_near_reply_schema, map_review_request_schema, map_review_reply_schema, type MapNearReply, type MapNearRequest } from '../src/map-near.ts';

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

it('a review takes no scope or action and returns only bounded cited lines', () => {
  const sample = JSON.parse(readFileSync(new URL('./fixtures/map-review.json', import.meta.url), 'utf8'));
  assert.deepEqual(map_review_request_schema.parse(sample.request), sample.request);
  assert.equal(map_review_request_schema.safeParse({ ...sample.request, project: reply.project }).success, false);
  const review = map_review_reply_schema.parse(sample.reply);
  assert.deepEqual(review, sample.reply);
  const row = review.rows[0]!;
  for (const change of [{ open: -1 }, { goal: null }, { rows: [row, row, row] }, { rows: [{ ...row, text: '🔥'.repeat(59) }] }]) {
    assert.equal(map_review_reply_schema.safeParse({ ...review, ...change }).success, false);
  }
});

it('ranks only cited records from one pane with a bounded match count', () => {
  const sample = JSON.parse(readFileSync(new URL('./fixtures/map-recall.json', import.meta.url), 'utf8'));
  assert.deepEqual(map_recall_request_schema.parse(sample.request), sample.request);
  assert.equal(map_recall_request_schema.safeParse({ ...sample.request, project: reply.project }).success, false);
  assert.equal(map_recall_request_schema.safeParse({ ...sample.request, semantic: true }).success, true);
  assert.equal(map_recall_request_schema.safeParse({ ...sample.request, semantic: true, related: false }).success, false);
  assert.equal(map_recall_reply_schema.safeParse({ ...sample.reply, embedded: 128 }).success, true);
  assert.equal(map_recall_reply_schema.safeParse({ ...sample.reply, embedded: 129 }).success, false);
  const found = map_recall_reply_schema.parse(sample.reply);
  const row = found.rows[0]!;
  for (const change of [{ matches: 0 }, { matches: 2, rows: [row, row] }, { rows: [{ ...row, kind: 'idea' }] }]) {
    assert.equal(map_recall_reply_schema.safeParse({ ...found, ...change }).success, false);
  }
});
