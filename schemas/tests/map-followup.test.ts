import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as followup from '../src/map-followup.ts';
import { MAP_OPS, MAP_REFUSALS, map_error_reply_schema, type MapRefusal } from '../src/project-map.ts';

/** tests/fixtures/map-followup.json: its `about` says how it is read. `bridge/tests/test_map_followup.py` replays it too. */
interface Step {
  note: string;
  request: followup.MapFollowupRequest;
  status: number;
  reply: Record<string, unknown>;
}
interface Case {
  why: string;
  step: string;
  of: 'request' | 'reply';
  at: string[];
  value: unknown;
  refused_at: string;
}
const { exchange, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-followup.json', import.meta.url), 'utf8')) as { exchange: Step[]; refused: Case[] };
const reply_schema = ({ status }: Step): z.ZodType => (status === 200 ? followup.map_followup_reply_schema : map_error_reply_schema);

/** Where a case is refused, or null. */
function refused_at({ step: note, of, at, value }: Case): string | null {
  const step = exchange.find((one) => one.note === note)!;
  const changed = structuredClone(step[of]) as Record<string, unknown>;
  const inner = at.slice(0, -1).reduce((node, key) => node[key] as Record<string, unknown>, changed);
  inner[at.at(-1)!] = value;
  const parsed = (of === 'request' ? followup.map_followup_request_schema : reply_schema(step)).safeParse(changed);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

/** Every trail of the exchange, with what it was answered for. */
const trails = exchange.flatMap(({ note, reply }) => (reply.trail ? [{ note, trail: reply.trail as unknown as followup.MapTrail }] : []));

describe('what came of an approved text', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      assert.deepEqual(followup.map_followup_request_schema.parse(step.request), step.request);
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, MAP_REFUSALS[step.reply.code as MapRefusal]);
    });
  }
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(refused_at(one), one.refused_at));

  it('is one op, which the map has not already', () => {
    assert.deepEqual([...new Set(exchange.map(({ request }) => request.op))], Object.keys(followup.MAP_FOLLOWUP_OPS));
    assert.ok(Object.keys(followup.MAP_FOLLOWUP_OPS).every((op) => !(op in MAP_OPS)));
  });

  it('keeps one question and the approved reasoning from the first look to the last', () => {
    assert.equal(new Set(trails.map(({ trail }) => trail.question)).size, 1);
    const [first, ...later] = trails.map(({ trail }) => trail.approval.says);
    assert.ok(first && later.length > 2);
    for (const says of later) assert.deepEqual(says, first);
  });

  it('never settles what was asked, whatever came of it', () => {
    assert.deepEqual(new Set(trails.map(({ trail }) => trail.record?.state)), new Set(['open']));
    assert.ok(['not_run', 'unread', 'answered', 'contested', 'lapsed'].every((state) => trails.some(({ trail }) => trail.answer.state === state)));
  });
});
