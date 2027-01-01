import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as revisit from '../src/map-revisit.ts';
import { MAP_OPS, MAP_REFUSALS, map_error_reply_schema, type MapRefusal } from '../src/project-map.ts';

/** tests/fixtures/map-revisit.json: its `about` says how it is read. `bridge/tests/test_map_revisit.py` replays it too. */
interface Step {
  note: string;
  request: revisit.MapRevisitRequest;
  status: number;
  reply: Record<string, unknown>;
}
interface Case {
  why: string;
  step: string;
  of: 'request' | 'reply';
  at: Array<string | number>;
  value: unknown;
  refused_at: string;
}
const { exchange, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-revisit.json', import.meta.url), 'utf8')) as { exchange: Step[]; refused: Case[] };

const reply_schema = ({ request, status }: Step): z.ZodType => (status === 200 ? revisit.map_revisit_reply_schemas[request.op] : map_error_reply_schema);

/** Where a case is refused, or null. */
function checked({ step: note, of, at, value }: Case): string | null {
  const step = exchange.find((one) => one.note === note);
  assert.ok(step, note);
  const root = { it: structuredClone(step[of]) } as Record<string | number, unknown>;
  const path = ['it', ...at];
  const last = path.pop()!;
  path.reduce((node, key) => node[key] as Record<string | number, unknown>, root)[last] = value;
  const parsed = (of === 'request' ? revisit.map_revisit_request_schema : reply_schema(step)).safeParse(root.it);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

describe('the closed branches that are worth another look', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      assert.deepEqual(revisit.map_revisit_request_schema.parse(step.request), step.request);
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, MAP_REFUSALS[step.reply.code as MapRefusal]);
    });
  }
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(checked(one), one.refused_at));

  it('has every op in the exchange, all of them the operator’s, and none of them is an op of the map already', () => {
    assert.deepEqual([...new Set(exchange.map(({ request }) => request.op))].sort(), Object.keys(revisit.MAP_REVISIT_OPS).sort());
    assert.deepEqual(new Set(Object.values(revisit.MAP_REVISIT_OPS)), new Set(['operator']));
    assert.deepEqual(Object.keys(revisit.MAP_REVISIT_OPS).filter((op) => op in MAP_OPS), []);
  });
});
