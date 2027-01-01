import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as tried from '../src/map-tried.ts';
import { MAP_OPS, MAP_REFUSALS, MAP_SOURCE_KINDS, map_error_reply_schema, map_tree_reply_schema, type MapRefusal } from '../src/project-map.ts';

/** tests/fixtures/map-tried.json: its `about` says how it is read. `bridge/tests/test_map_visibility.py` replays it too. */
interface Step {
  note: string;
  request: tried.MapTriedRequest;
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
const { exchange, accepted, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-tried.json', import.meta.url), 'utf8')) as {
  exchange: Step[];
  accepted: Case[];
  refused: Array<Case & { refused_at: string }>;
};

const reply_schema = ({ status }: Step): z.ZodType => (status === 200 ? tried.map_tried_reply_schema : map_error_reply_schema);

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
  const parsed = (of === 'request' ? tried.map_tried_request_schema : reply_schema(step)).safeParse(root.it);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

describe('what a result was tried against', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      assert.deepEqual(tried.map_tried_request_schema.parse(step.request), step.request);
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, MAP_REFUSALS[step.reply.code as MapRefusal]);
    });
  }
  for (const one of accepted) it(`takes: ${one.why}`, () => assert.equal(checked(one), null));
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(checked(one), one.refused_at));

  it('is the operator’s, and is in nothing that the map tells anyone else', () => {
    assert.deepEqual([...new Set(Object.values(tried.MAP_TRIED_OPS))], ['operator']);
    assert.deepEqual(Object.keys(tried.MAP_TRIED_OPS).filter((op) => op in MAP_OPS), []);
    assert.deepEqual(tried.MAP_TRIED_KINDS.filter((kind) => (MAP_SOURCE_KINDS as readonly string[]).includes(kind)), []);
    assert.deepEqual(Object.keys(map_tree_reply_schema.shape), ['page', 'branches']);
  });
});
