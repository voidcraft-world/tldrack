import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as direction from '../src/map-direction.ts';
import { MAP_OPS, MAP_REFUSALS, type MapRefusal, map_error_reply_schema } from '../src/project-map.ts';

/** tests/fixtures/map-direction.json: its `about` says how it is read. `bridge/tests/test_map_direction.py` replays it too. */
interface Step {
  note: string;
  request: direction.MapDirectionRequest;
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
const { exchange, accepted, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-direction.json', import.meta.url), 'utf8')) as {
  exchange: Step[];
  accepted: Case[];
  refused: Array<Case & { refused_at: string }>;
};

const step_of = (note: string): Step => {
  const step = exchange.find((one) => one.note === note);
  assert.ok(step, note);
  return step;
};
const reply_schema = ({ request, status }: Step): z.ZodType => (status === 200 ? direction.map_direction_reply_schemas[request.op] : map_error_reply_schema);

/** Where a case is refused, or null. */
function checked({ step: note, of, at, value, absent }: Case): string | null {
  const step = step_of(note);
  const root = { it: structuredClone(step[of]) } as Record<string | number, unknown>;
  const path = ['it', ...at];
  const last = path.pop()!;
  const parent = path.reduce((node, key) => node[key] as Record<string | number, unknown>, root);
  if (absent) delete parent[last];
  else parent[last] = value;
  const parsed = (of === 'request' ? direction.map_directions_request_schema : reply_schema(step)).safeParse(root.it);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

describe('how wide and how deep the work of a project went', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      const defaults = { days: direction.MAP_DIRECTION_DAYS_DEFAULT, ...(step.request.op === 'feature_history' ? { limit: 25 } : {}) };
      assert.deepEqual(direction.map_directions_request_schema.parse(step.request), { ...defaults, ...step.request });
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, MAP_REFUSALS[step.reply.code as MapRefusal]);
    });
  }
  for (const one of accepted) it(`takes: ${one.why}`, () => assert.equal(checked(one), null));
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(checked(one), one.refused_at));

  it('has both ops in the exchange, both the operator’s, and neither is an op of the map already', () => {
    assert.deepEqual([...new Set(exchange.map(({ request }) => request.op))].sort(), Object.keys(direction.MAP_DIRECTION_OPS).sort());
    assert.deepEqual([...new Set(Object.values(direction.MAP_DIRECTION_OPS))], ['operator']);
    assert.deepEqual(Object.keys(direction.MAP_DIRECTION_OPS).filter((op) => op in MAP_OPS), []);
  });

  it('counts an entry of two features once in the totals, and in the cell of each', () => {
    const { totals, features, entries } = direction.map_direction_reply_schema.parse(step_of('It went on and spread').reply);
    const within = entries.filter(({ window }) => window === 'prior');
    assert.deepEqual(direction.map_direction_counts(within), totals.prior);
    const cells = features.reduce((sum, { prior }) => sum + prior.changes, 0);
    assert.deepEqual([totals.prior.changes, cells], [1, 2]);
  });

  it('has two windows of one length that meet', () => {
    const { current, prior } = direction.map_direction_windows(8_640_000, 14);
    assert.equal(current.through - current.after, prior.through - prior.after);
    assert.deepEqual([prior.through, current.through], [current.after, 8_640_000]);
  });
});
