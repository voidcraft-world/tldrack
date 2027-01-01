import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as goals from '../src/map-goals.ts';
import { MAP_OPS, MAP_REFUSALS, type MapRefusal } from '../src/project-map.ts';

/** tests/fixtures/map-goals.json: its `about` says how it is read. `bridge/tests/test_map_goals.py` replays it too. */
interface Step {
  note: string;
  request: goals.MapGoalRequest;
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
}
const { exchange, accepted, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-goals.json', import.meta.url), 'utf8')) as {
  exchange: Step[];
  accepted: Case[];
  refused: Array<Case & { refused_at: string }>;
};

const reply_schema = ({ request, status }: Step): z.ZodType => (status === 200 ? goals.map_goal_reply_schemas[request.op] : goals.map_goals_error_schema);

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
  const parsed = (of === 'request' ? goals.map_goal_request_schema : reply_schema(step)).safeParse(root.it);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

describe('the goals of a project', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      const defaults = step.request.op === 'goal_history' ? { limit: 25 } : {};
      assert.deepEqual(goals.map_goal_request_schema.parse(step.request), { ...defaults, ...step.request });
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, MAP_REFUSALS[step.reply.code as MapRefusal]);
    });
  }
  for (const one of accepted) it(`takes: ${one.why}`, () => assert.equal(checked(one), null));
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(checked(one), one.refused_at));

  it('has every op in the exchange, all of them the operator’s, and none of them is an op of the map already', () => {
    assert.deepEqual([...new Set(exchange.map(({ request }) => request.op))].sort(), Object.keys(goals.MAP_GOAL_OPS).sort());
    assert.deepEqual(new Set(Object.values(goals.MAP_GOAL_OPS)), new Set(['operator']));
    assert.deepEqual(Object.keys(goals.MAP_GOAL_OPS).filter((op) => op in MAP_OPS), []);
  });

  it('shows the goal that was meant when a decision was made, and not the one of today', () => {
    const replies = exchange.filter(({ request }) => request.op === 'goals').map(({ request, reply }) => ({ request, reply: goals.map_goals_reply_schema.parse(reply) }));
    const then = replies.find(({ request }) => 'decision' in request)!.reply;
    const now = replies.find(({ reply }) => reply.rev > then.rev)!.reply;
    const [before] = then.goals;
    const after = now.goals.find(({ id }) => id === before!.id)!;
    assert.ok(before!.at <= then.as_of! && after.at > then.as_of!);
    assert.notEqual(before!.owner, after.owner);
    assert.deepEqual(before!.cases, after.cases);
  });
});
