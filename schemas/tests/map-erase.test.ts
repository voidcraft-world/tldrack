import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as erase from '../src/map-erase.ts';
import { MAP_OPS, MAP_REFUSALS, type MapRefusal } from '../src/project-map.ts';

/** tests/fixtures/map-erase.json: its `about` says how it is read. `bridge/tests/test_map_erase.py` replays it too. */
interface Step {
  note: string;
  request: erase.MapEraseRequest;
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
const { exchange, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-erase.json', import.meta.url), 'utf8')) as { exchange: Step[]; refused: Case[] };
const reply_schema = ({ request, status }: Step): z.ZodType => (status === 200 ? erase.map_erase_reply_schemas[request.op] : erase.map_erase_error_schema);

/** Where a case is refused, or null. */
function refused_at({ step: note, of, at, value }: Case): string | null {
  const step = exchange.find((one) => one.note === note)!;
  const changed = structuredClone(step[of]) as Record<string | number, unknown>;
  const inner = at.slice(0, -1).reduce((node, key) => node[key] as Record<string | number, unknown>, changed);
  inner[at.at(-1)!] = value;
  const parsed = (of === 'request' ? erase.map_erase_request_schema : reply_schema(step)).safeParse(changed);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

describe('a text that is erased for good', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      assert.deepEqual(erase.map_erase_request_schema.parse(step.request), step.request);
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, MAP_REFUSALS[step.reply.code as MapRefusal]);
    });
  }
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(refused_at(one), one.refused_at));

  it('has both ops in the exchange, and neither is an op of the map already', () => {
    assert.deepEqual([...new Set(exchange.map(({ request }) => request.op))].sort(), Object.keys(erase.MAP_ERASE_OPS).sort());
    assert.ok(Object.keys(erase.MAP_ERASE_OPS).every((op) => !(op in MAP_OPS)));
  });

  it('has the words in a preview and nowhere else', () => {
    const texts = exchange.flatMap(({ request, status, reply }) => (request.op === 'preview_erase' && status === 200 ? [reply.text as string] : []));
    const others = JSON.stringify(exchange.filter(({ request, status }) => request.op !== 'preview_erase' || status !== 200));
    assert.equal(new Set(texts).size, 2);
    assert.ok(texts.every((text) => !others.includes(text)));
  });
});
