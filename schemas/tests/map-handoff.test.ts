import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as handoff from '../src/map-handoff.ts';
import { MAP_OPS, MAP_REFUSALS, map_error_reply_schema, type MapRefusal } from '../src/project-map.ts';

/** tests/fixtures/map-handoff.json: its `about` says how it is read. `bridge/tests/test_map_plan_handoff.py` replays it too. */
interface Step {
  note: string;
  request: handoff.MapHandoffRequest;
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
const { exchange, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-handoff.json', import.meta.url), 'utf8')) as { exchange: Step[]; refused: Case[] };
const reply_schema = ({ request, status }: Step): z.ZodType => (status === 200 ? handoff.map_handoff_reply_schemas[request.op] : map_error_reply_schema);

/** Where a case is refused, or null. */
function refused_at({ step: note, of, at, value }: Case): string | null {
  const step = exchange.find((one) => one.note === note)!;
  const changed = structuredClone(step[of]) as Record<string, unknown>;
  const inner = at.slice(0, -1).reduce((node, key) => node[key] as Record<string, unknown>, changed);
  inner[at.at(-1)!] = value;
  const parsed = (of === 'request' ? handoff.map_handoff_request_schema : reply_schema(step)).safeParse(changed);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

describe('one approved text on its way to a plan step', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      assert.deepEqual(handoff.map_handoff_request_schema.parse(step.request), step.request);
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, MAP_REFUSALS[step.reply.code as MapRefusal]);
    });
  }
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(refused_at(one), one.refused_at));

  it('has both ops in the exchange, and neither is an op of the map already', () => {
    assert.deepEqual([...new Set(exchange.map(({ request }) => request.op))].sort(), Object.keys(handoff.MAP_HANDOFF_OPS).sort());
    assert.ok(Object.keys(handoff.MAP_HANDOFF_OPS).every((op) => !(op in MAP_OPS)));
  });

  it('never tells a session why an approval does not hold', () => {
    const taken = exchange.filter(({ request, status }) => request.op === 'take_note' && status === 200);
    assert.ok(taken.some(({ reply }) => reply.text === null) && taken.some(({ reply }) => reply.text !== null));
    for (const { reply } of taken) assert.deepEqual(Object.keys(reply).sort(), ['line', 'path', 'plan', 'project', 'revision', 'step', 'text']);
  });
});
