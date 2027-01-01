import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as cards from '../src/map-cards.ts';
import * as map from '../src/project-map.ts';

/** tests/fixtures/map-cards.json: its `about` says how it is read. `bridge/tests/test_turn_result.py` replays it too. */
type Of =
  | 'write' | 'write_done' | 'receipt' | 'error' | 'error_unplaced' | 'request' | 'reply'
  | 'session_request' | 'session_reply' | 'words_request' | 'words_reply' | 'cards_request' | 'cards_reply';
interface Case {
  why: string;
  of: Of;
  at: Array<string | number>;
  value?: unknown;
  absent?: true;
  repeat?: [string, number];
}
const fixture = JSON.parse(readFileSync(new URL('./fixtures/map-cards.json', import.meta.url), 'utf8')) as {
  values: Record<Of, unknown>;
  accepted: Case[];
  refused: Array<Case & { refused_at: string }>;
};
const schemas: Record<Of, z.ZodType> = {
  write: cards.map_card_write_schema,
  write_done: cards.map_card_write_schema,
  receipt: cards.map_card_receipt_schema,
  error: cards.map_card_error_schema,
  error_unplaced: cards.map_card_error_schema,
  request: cards.map_card_request_schema,
  reply: cards.map_card_reply_schema,
  session_request: cards.map_card_session_request_schema,
  session_reply: cards.map_card_session_reply_schema,
  words_request: cards.map_turn_words_request_schema,
  words_reply: cards.map_turn_words_reply_schema,
  cards_request: cards.map_cards_request_schema,
  cards_reply: cards.map_cards_reply_schema,
};

function changed({ of, at, value, absent, repeat }: Case): unknown {
  const root = { it: structuredClone(fixture.values[of]) } as Record<string | number, unknown>;
  const path = ['it', ...at];
  const last = path.pop()!;
  const parent = path.reduce((node, key) => node[key] as Record<string | number, unknown>, root);
  if (absent) delete parent[last];
  else parent[last] = repeat ? repeat[0].repeat(repeat[1]) : value;
  return root.it;
}

/** The place of the first thing that is wrong, or null. */
function refused_at(of: Of, value: unknown): string | null {
  const parsed = schemas[of].safeParse(value);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

describe('a card on the project map', () => {
  for (const [of, value] of Object.entries(fixture.values) as Array<[Of, unknown]>) {
    it(`reads: ${of}`, () => assert.deepEqual(schemas[of].parse(value), value));
  }
  for (const one of fixture.accepted) it(`accepts: ${one.why}`, () => assert.equal(refused_at(one.of, changed(one)), null));
  for (const one of fixture.refused) it(`refuses: ${one.why}`, () => assert.equal(refused_at(one.of, changed(one)), one.refused_at));

  it('leaves room for the turn, for the step or the run that it was for, and for what settles it', () => {
    assert.equal(cards.MAP_CARD_EVIDENCE_MAX, map.MAP_EVIDENCE_MAX - 3);
  });

  it('never closes a branch: that a turn says so is a claim', () => {
    const { card } = cards.map_card_reply_schema.parse(fixture.values.reply);
    assert.equal(map.map_can_settle({ ...card, reason: 'It says so' }), false);
  });

  it('has no op that the map has too, and leaves the words of a turn to the operator', () => {
    assert.deepEqual(Object.keys(cards.MAP_CARD_OPS).filter((op) => op in map.MAP_OPS), []);
    assert.deepEqual(Object.keys(cards.map_card_requests), Object.keys(cards.MAP_CARD_OPS));
    assert.deepEqual(Object.keys(cards.map_card_replies), Object.keys(cards.MAP_CARD_OPS));
    assert.deepEqual(Object.entries(cards.MAP_CARD_OPS).filter(([, who]) => who !== 'reader'), [['words', 'operator']]);
  });

  it('has no refusal that the map has too', () => {
    assert.deepEqual(Object.keys(cards.MAP_CARD_REFUSALS).filter((code) => code in map.MAP_REFUSALS), []);
  });
});
