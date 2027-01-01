import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as proposals from '../src/map-proposals.ts';
import { MAP_OPS, MAP_REFUSALS, type MapRefusal } from '../src/project-map.ts';

/** tests/fixtures/map-proposals.json: its `about` says how it is read. `bridge/tests/test_map_proposals.py` replays it too. */
interface Step {
  note: string;
  request: proposals.MapProposalRequest;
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
const { exchange, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-proposals.json', import.meta.url), 'utf8')) as { exchange: Step[]; refused: Case[] };

const reply_schema = ({ request, status }: Step): z.ZodType => (status === 200 ? proposals.map_proposal_reply_schemas[request.op] : proposals.map_proposals_error_schema);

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
  const parsed = (of === 'request' ? proposals.map_proposal_request_schema : reply_schema(step)).safeParse(root.it);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

describe('one follow-up of a goal as a text to hand on', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      assert.deepEqual(proposals.map_proposal_request_schema.parse(step.request), step.request);
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, MAP_REFUSALS[step.reply.code as MapRefusal]);
    });
  }
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(checked(one), one.refused_at));

  it('has every op in the exchange, all of them the operator’s, and none of them is an op of the map already', () => {
    assert.deepEqual([...new Set(exchange.map(({ request }) => request.op))].sort(), Object.keys(proposals.MAP_PROPOSAL_OPS).sort());
    assert.deepEqual(new Set(Object.values(proposals.MAP_PROPOSAL_OPS)), new Set(['operator']));
    assert.deepEqual(Object.keys(proposals.MAP_PROPOSAL_OPS).filter((op) => op in MAP_OPS), []);
  });

  it('puts no id of the map in a text that travels', () => {
    const texts = exchange.flatMap(({ reply }) => {
      const { text, proposals: kept = [] } = reply as Partial<proposals.MapPreviewFollowupReply & proposals.MapProposalsReply>;
      return [text?.draft, ...kept.map(({ says }) => says?.text)].filter((each) => typeof each === 'string');
    });
    assert.ok(texts.length > 2);
    for (const each of texts) assert.doesNotMatch(each, /\b(?:prj|src|result|decision|idea|edge|goal|case|proposal)-[0-9a-f]{12}/);
  });
});
