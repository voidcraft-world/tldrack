import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as next from '../src/map-questions.ts';
import { MAP_OPS, MAP_REFUSALS, map_error_reply_schema, type MapRefusal } from '../src/project-map.ts';

/** tests/fixtures/map-questions.json: its `about` says how it is read. `bridge/tests/test_map_questions.py` replays it too. */
interface Step {
  note: string;
  request: next.MapQuestionsRequest;
  status: number;
  reply: Record<string, unknown>;
}
interface Case {
  why: string;
  step: string;
  of: 'request' | 'reply';
  at: Array<string | number>;
  value?: unknown;
  absent?: true;
  refused_at: string;
}
const { exchange, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-questions.json', import.meta.url), 'utf8')) as { exchange: Step[]; refused: Case[] };

const reply_schema = ({ status }: Step): z.ZodType => (status === 200 ? next.map_questions_reply_schema : map_error_reply_schema);
const replies = exchange.filter(({ status }) => status === 200).map(({ reply }) => next.map_questions_reply_schema.parse(reply));

/** Where a case is refused, or null. */
function checked({ step: note, of, at, value, absent }: Case): string | null {
  const step = exchange.find((one) => one.note === note);
  assert.ok(step, note);
  const root = { it: structuredClone(step[of]) } as Record<string | number, unknown>;
  const path = ['it', ...at];
  const last = path.pop()!;
  const parent = path.reduce((node, key) => node[key] as Record<string | number, unknown>, root);
  if (absent) delete parent[last];
  else parent[last] = value;
  const parsed = (of === 'request' ? next.map_questions_request_schema : reply_schema(step)).safeParse(root.it);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

describe('the next question of a project', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      assert.deepEqual(next.map_questions_request_schema.parse(step.request), step.request);
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, MAP_REFUSALS[step.reply.code as MapRefusal]);
    });
  }
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(checked(one), one.refused_at));

  it('has an op of its own, the operator’s', () => {
    assert.deepEqual(next.MAP_QUESTION_OPS, { next_questions: 'operator' });
    assert.equal('next_questions' in MAP_OPS, false);
  });

  it('tells no questions in a project that was read from no questions in one that was not', () => {
    const [unread] = replies;
    assert.ok(unread);
    assert.deepEqual([unread.questions, unread.unread], [[], 1]);
  });

  it('takes the newest first when nothing else tells two apart', () => {
    const busy = replies[1]!;
    const last = busy.questions.at(-1)!;
    const older = { ...last, id: busy.questions[1]!.also[0]!, evidence: [busy.questions[1]!.also[0]!], why_now: { ...last.why_now, since: last.why_now.since - 1 } };
    const reads = (...questions: next.MapQuestion[]) => next.map_questions_reply_schema.safeParse({ ...busy, questions }).success;
    const newest = { ...last, order: { ...last.order, ahead_by: 'newest' as const } };
    assert.ok(reads(newest, older));
    assert.equal(reads(last, older), false);
    assert.equal(reads({ ...older, order: newest.order }, last), false);
    assert.equal(reads({ ...last, order: { ...last.order, ahead_by: 'cost' } }, older), false);
  });

  it('leads with a question whose outcomes part, and links each to what it rests on', () => {
    const busy = replies[1]!;
    assert.equal(busy.questions.length, next.MAP_QUESTIONS_MAX);
    for (const { evidence, outcomes } of busy.questions) {
      assert.ok(evidence.length > 0);
      assert.notEqual(outcomes[0]!.leads_to, outcomes[1]!.leads_to);
    }
  });
});

it('compares only a goal at one time, with current support before extending a check', () => {
  const base = replies[0]!;
  const goal = 'goal-000000000001';
  const request = { op: 'next_questions', project: base.project.id, goal, known_at: 3 };
  assert.ok(next.map_questions_request_schema.safeParse(request).success);
  for (const extra of [{ since: 1 }, { goal: undefined }, { revisits: true }]) {
    assert.equal(next.map_questions_request_schema.safeParse({ ...request, ...extra }).success, false);
  }
  const reading = { rev: 2, at: 2, case: { title: 'Receipt', conditions: 'Quiet' }, conditions: null, reason: 'In time', verdict: 'supports', stale: [] };
  const basis = { case: 'case-000000000001', ref: 'result-000000000001', reading };
  const check = { case: 'case-000000000002', kind: 'deepen', basis, against: null, question: null };
  const comparison = { goal, goal_rev: 1, as_of: 3, stop: false, checks: [check] };
  const valid = (change: object) => next.map_questions_reply_schema.safeParse({ ...base, rev: 4, read_at: 4, comparison: { ...comparison, ...change } }).success;
  assert.ok(valid({}));
  for (const change of [{ stop: true }, { as_of: 5 }, { as_of: 1 }, { checks: [check, check] }, { checks: [{ ...check, question: 0 }] }]) assert.equal(valid(change), false);
  const stale = { ...basis, reading: { ...reading, stale: ['case'] } };
  assert.equal(valid({ checks: [{ ...check, basis: stale }] }), false);
  const recheck = { ...check, basis: stale, case: stale.case, kind: 'stale' };
  assert.ok(valid({ checks: [recheck] }));
  const against = { ...basis, reading: { ...reading, verdict: 'contradicts' } };
  assert.ok(valid({ checks: [{ ...recheck, kind: 'conflict', against }] }));
  assert.equal(valid({ checks: [{ ...recheck, kind: 'conflict', against: basis }] }), false);
  assert.equal(valid({ checks: [{ ...recheck, basis: against }] }), false);
});
