import assert from 'node:assert/strict';
import test from 'node:test';
import fixture from './fixtures/map-links.json' with { type: 'json' };
import { map_correction_schema, map_correction_reply_schema, map_link_schema, map_links_request_schema, map_links_reply_schema } from '../src/map-links.ts';

const row = fixture.reply.links[0]!;

test('the same inspection and correction as the bridge', () => {
  assert.deepEqual(map_links_request_schema.parse(fixture.request), fixture.request);
  assert.deepEqual(map_links_reply_schema.parse(fixture.reply), fixture.reply);
  assert.deepEqual(map_correction_schema.parse(fixture.correction), fixture.correction);
  assert.deepEqual(map_correction_reply_schema.parse(fixture.receipt), fixture.receipt);
  assert.equal(map_links_reply_schema.safeParse({ ...fixture.reply, links: [row, row] }).success, false);
  assert.equal(map_correction_schema.safeParse({ ...fixture.correction, action: 'settle' }).success, false);
});

test('only a proven basis can be exact and each correction carries its event', () => {
  for (const patch of [
    { standing: 'exact' },
    { standing: 'confirmed' },
    { standing: 'hidden' },
    { standing: 'rejected' },
    { from_id: row.to_id },
    { sources: [...row.sources, ...row.sources] },
    { why: 'unsafe\nline' },
    { terms: [...row.terms, ...row.terms] },
  ])
    assert.equal(map_link_schema.safeParse({ ...row, ...patch }).success, false);
  for (const patch of [
    { standing: 'exact', basis: 'verified_merge' },
    { standing: 'confirmed', event: 1 },
    { standing: 'confirmed', basis: 'operator' },
    { standing: 'hidden', event: 2 },
    { standing: 'rejected', event: 3 },
    { standing: 'suggested', event: 4 },
  ])
    assert.ok(map_link_schema.safeParse({ ...row, ...patch }).success);
});
