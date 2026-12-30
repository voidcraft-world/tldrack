import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import {
  VOTERS,
  VOTER_STATES,
  VOTE_GROUPS,
  kevPairRowSchema,
  kevVoterStatusSchema,
  operatorAnswerRowSchema,
  opusVoteRowSchema,
  opusVoterStatusSchema,
  reviewAnswerRequestSchema,
  reviewRecentRowSchema,
  votesListSchema,
  votesRowSchema,
  votesScoreSchema,
  votesStatusResultSchema,
  votesSwitchRequestSchema,
} from '../src/laya-review.ts';

/** The votes beside Laya, over the cases plugins/laya/tests/test_votes.py reads too. Every turn in them is invented. */
const FIXTURE = JSON.parse(readFileSync(new URL('./fixtures/votes.json', import.meta.url), 'utf8'));

describe('an Opus vote row', () => {
  it('takes every good row as it is, and Kev keeps its own', () => {
    for (const row of [...FIXTURE.opus_rows.good, ...FIXTURE.set.opus]) assert.deepEqual(opusVoteRowSchema.parse(row), row);
    for (const row of FIXTURE.set.kev) assert.deepEqual(kevPairRowSchema.parse(row), row);
  });
  for (const { why, row } of FIXTURE.opus_rows.bad) {
    it(`refuses ${why}`, () => assert.equal(opusVoteRowSchema.safeParse(row).success, false));
  }
});

describe('the two statuses and the switch', () => {
  it('reads a reply for every state of both voters, and a refusal', () => {
    const seen = new Set<string>();
    for (const reply of FIXTURE.status_replies) {
      const read = votesStatusResultSchema.parse(reply);
      assert.deepEqual([read.voters, read.ungraded], [reply.voters, reply.ungraded]);
      for (const voter of VOTERS) if (reply.voters) seen.add(reply.voters[voter].state);
    }
    assert.deepEqual([FIXTURE.voters, FIXTURE.states, FIXTURE.groups], [[...VOTERS], [...VOTER_STATES], [...VOTE_GROUPS]]);
    assert.deepEqual(seen, new Set(VOTER_STATES));
  });
  for (const { why, voter, status } of FIXTURE.bad_statuses) {
    const schema = voter === 'kev' ? kevVoterStatusSchema : opusVoterStatusSchema;
    it(`refuses ${why}`, () => assert.equal(schema.safeParse(status).success, false));
  }
  it('is pressed for one named voter, on or off', () => {
    for (const body of FIXTURE.switch.good) assert.deepEqual(votesSwitchRequestSchema.parse(body), body);
    for (const body of FIXTURE.switch.bad) assert.equal(votesSwitchRequestSchema.safeParse(body).success, false, JSON.stringify(body));
  });
});

describe('the list of disagreements', () => {
  const [all_three, no_opus_yet] = FIXTURE.list_reply.rows;
  it('reads the list and both lines of its score', () => {
    assert.deepEqual(votesListSchema.parse(FIXTURE.list_reply), FIXTURE.list_reply);
    assert.deepEqual(votesScoreSchema.parse(FIXTURE.set.score), FIXTURE.set.score);
  });
  it('has rows a RECENT list can draw', () => {
    for (const row of FIXTURE.list_reply.rows) assert.ok(reviewRecentRowSchema.safeParse(row).success);
  });
  it('refuses a turn no voter answered, and a voter that both answered and waits', () => {
    for (const bad of [
      { ...no_opus_yet, kev: null },
      { ...all_three, waiting: ['opus'] },
      { ...no_opus_yet, waiting: ['laya'] },
      { ...no_opus_yet, group: 'waiting' },
      { ...no_opus_yet, opus: undefined },
    ])
      assert.equal(votesRowSchema.safeParse(bad).success, false);
  });
});

describe('a grade given in the list', () => {
  const { request, row, bad_vias } = FIXTURE.answer;
  it('says so in the request and in the log, and any other grade says nothing', () => {
    assert.deepEqual(reviewAnswerRequestSchema.parse(request), request);
    assert.deepEqual(operatorAnswerRowSchema.parse(row), row);
    const { via: _via, ...elsewhere } = row;
    assert.deepEqual(operatorAnswerRowSchema.parse(elsewhere), elsewhere);
  });
  it('refuses a list it does not know', () => {
    for (const via of bad_vias) {
      assert.equal(reviewAnswerRequestSchema.safeParse({ ...request, via }).success, false);
      assert.equal(operatorAnswerRowSchema.safeParse({ ...row, via }).success, false);
    }
  });
});
