import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import {
  KEV_LIVE_STATES,
  kevDifferenceRowSchema,
  kevDifferencesSchema,
  kevPairRowSchema,
  kevScoreSchema,
  kevStatusResultSchema,
  kevSwitchRequestSchema,
  reviewRecentRowSchema,
} from '../src/laya-review.ts';

/** Kev beside Laya, over the cases plugins/laya/tests/test_kev_votes.py reads too. Every turn in them is invented. */
const FIXTURE = JSON.parse(readFileSync(new URL('./fixtures/kev-votes.json', import.meta.url), 'utf8'));

describe('a pair row', () => {
  it('takes every good row as it is', () => {
    for (const row of [...FIXTURE.rows.good, ...FIXTURE.score.pairs]) assert.deepEqual(kevPairRowSchema.parse(row), row);
  });
  for (const { why, row } of FIXTURE.rows.bad) {
    it(`refuses ${why}`, () => assert.equal(kevPairRowSchema.safeParse(row).success, false));
  }
});

describe('the status and the switch', () => {
  it('reads a reply in every state, and a refusal', () => {
    const seen = FIXTURE.status_replies.map((reply: unknown) => kevStatusResultSchema.parse(reply).status?.state);
    assert.deepEqual(FIXTURE.states, [...KEV_LIVE_STATES]);
    assert.deepEqual(new Set(seen), new Set([...KEV_LIVE_STATES, undefined]));
  });
  it('refuses a state it does not know and an oversized reason', () => {
    const [reply] = FIXTURE.status_replies;
    for (const change of [{ state: 'busy' }, { why: 'w'.repeat(201) }, { memory_bytes: -1 }]) {
      assert.equal(kevStatusResultSchema.safeParse({ ...reply, status: { ...reply.status, ...change } }).success, false);
    }
  });
  it('is turned on or off by exactly one yes or no', () => {
    for (const body of FIXTURE.switch.good) assert.deepEqual(kevSwitchRequestSchema.parse(body), body);
    for (const body of FIXTURE.switch.bad) assert.equal(kevSwitchRequestSchema.safeParse(body).success, false);
  });
});

describe('the list of differences', () => {
  it('reads the list and its score', () => {
    assert.deepEqual(kevDifferencesSchema.parse(FIXTURE.list_reply), FIXTURE.list_reply);
    assert.deepEqual(kevScoreSchema.parse(FIXTURE.score.score), FIXTURE.score.score);
  });
  it('has rows a RECENT list can draw, and refuses one without both answers', () => {
    const [row] = FIXTURE.list_reply.rows;
    assert.equal(reviewRecentRowSchema.safeParse(row).success, true);
    for (const gone of ['laya_checked', 'kev']) assert.equal(kevDifferenceRowSchema.safeParse({ ...row, [gone]: undefined }).success, false);
  });
});
