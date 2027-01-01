import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as digest from '../src/map-digest.ts';
import { MAP_OPS, MAP_REFUSALS, map_error_reply_schema, type MapRefusal } from '../src/project-map.ts';

/** tests/fixtures/map-digest.json: its `about` says how it is read. `bridge/tests/test_map_digest.py` replays it too. */
interface Step {
  note: string;
  request: digest.MapDigestRequest;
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
const { exchange, accepted, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-digest.json', import.meta.url), 'utf8')) as {
  exchange: Step[];
  accepted: Case[];
  refused: Array<Case & { refused_at: string }>;
};

const reply_schema = ({ request, status }: Step): z.ZodType => (status === 200 ? digest.map_digest_reply_schemas[request.op] : map_error_reply_schema);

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
  const parsed = (of === 'request' ? digest.map_digest_any_request_schema : reply_schema(step)).safeParse(root.it);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

describe('what is worth reading today', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      assert.deepEqual(digest.map_digest_any_request_schema.parse(step.request), step.request);
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, MAP_REFUSALS[step.reply.code as MapRefusal]);
    });
  }
  for (const one of accepted) it(`takes: ${one.why}`, () => assert.equal(checked(one), null));
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(checked(one), one.refused_at));

  it('has every op in the exchange, each the operator’s and none of them an op of the map already', () => {
    assert.deepEqual([...new Set(exchange.map(({ request }) => request.op))].sort(), Object.keys(digest.MAP_DIGEST_OPS).sort());
    assert.deepEqual([...new Set(Object.values(digest.MAP_DIGEST_OPS))], ['operator']);
    assert.deepEqual(Object.keys(digest.MAP_DIGEST_OPS).filter((op) => op in MAP_OPS), []);
  });
});
