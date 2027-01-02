import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as features from '../src/map-features.ts';
import { MAP_OPS, MAP_REFUSALS, type MapRefusal } from '../src/project-map.ts';

/** tests/fixtures/map-features.json: its `about` says how it is read. `bridge/tests/test_map_features.py` replays it too. */
interface Step {
  note: string;
  request: features.MapFeatureRequest;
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
  chain?: { length: number; top?: string };
}
const { exchange, accepted, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-features.json', import.meta.url), 'utf8')) as {
  exchange: Step[];
  accepted: Case[];
  refused: Array<Case & { refused_at: string }>;
};

const reply_schema = ({ request, status }: Step): z.ZodType => (status === 200 ? features.map_feature_reply_schemas[request.op] : features.map_features_error_schema);

/** New features, each under the one before it. */
const chain_of = ({ length, top }: NonNullable<Case['chain']>) =>
  Array.from({ length }, (_, i) => {
    return { id: `new-${i + 1}`, name: `Fold ${i + 1}`, globs: [], parent: i > 0 ? `new-${i}` : (top ?? null) };
  });

/** Where a case is refused, or null. */
function checked({ step: note, of, at, value, absent, chain }: Case): string | null {
  const step = exchange.find((one) => one.note === note);
  assert.ok(step, note);
  const root = { it: structuredClone(step[of]) } as Record<string | number, unknown>;
  const path = ['it', ...at];
  const last = path.pop()!;
  const parent = path.reduce((node, key) => node[key] as Record<string | number, unknown>, root);
  if (absent) delete parent[last];
  else parent[last] = chain ? chain_of(chain) : value;
  const parsed = (of === 'request' ? features.map_feature_request_schema : reply_schema(step)).safeParse(root.it);
  return parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.');
}

describe('the features of a project', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      const defaults = step.request.op === 'commit_features' ? {} : { limit: 25 };
      assert.deepEqual(features.map_feature_request_schema.parse(step.request), { ...defaults, ...step.request });
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, MAP_REFUSALS[step.reply.code as MapRefusal]);
    });
  }
  for (const one of accepted) it(`takes: ${one.why}`, () => assert.equal(checked(one), null));
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(checked(one), one.refused_at));

  it('has every op in the exchange, only the operator’s accepts, and none of them is an op of the map already', () => {
    assert.deepEqual([...new Set(exchange.map(({ request }) => request.op))].sort(), Object.keys(features.MAP_FEATURE_OPS).sort());
    assert.deepEqual(Object.entries(features.MAP_FEATURE_OPS).filter(([, who]) => who === 'operator').map(([op]) => op), ['commit_features']);
    assert.deepEqual(Object.keys(features.MAP_FEATURE_OPS).filter((op) => op in MAP_OPS), []);
  });

  it('says in its own words why a parent cannot be', () => {
    const words = (parent: string, above: string | null = null) => {
      const list = [{ id: 'new-1', name: 'Hull', globs: [], parent }, { id: 'new-2', name: 'Sail', globs: [], ...(above !== 'unsaid' && { parent: above }) }];
      const asked = { op: 'preview_features', project: 'prj-0a0a0a0a0a0a', if_version: 0, features: list, overrides: [] };
      return features.map_feature_request_schema.safeParse(asked).error?.issues[0]?.message;
    };
    assert.equal(words('new-2'), undefined);
    assert.equal(new Set([words('new-1'), words('new-9'), words('new-2', 'new-1'), words('new-2', 'unsaid')].map((said) => said ?? assert.fail('it is refused'))).size, 4);
  });

  it('writes the braces of a glob out as the bridge does, and not at all when they are too many', () => {
    assert.deepEqual(features.map_glob_patterns('a{b,c{d,e}}'), ['ab', 'acd', 'ace']);
    assert.deepEqual(features.map_glob_patterns('a{b}{,c}'), ['a{b}', 'a{b}c']);
    assert.equal(features.map_glob_patterns('{a,b}'.repeat(6))?.length, features.MAP_GLOB_ALTERNATIVES_MAX);
    assert.equal(features.map_glob_patterns('{a,b}'.repeat(7)), null);
  });

  it('has the paths in the order of the bridge, which is by code point', () => {
    const { reply } = exchange.find(({ note }) => note === 'Before there is a feature')!;
    const paths = ['a', 'a/b', '\uffee', '\u{1f6f6}'];
    const held = { ...reply, paths, unassigned: { paths: 4, records: 0 } };
    assert.ok(features.map_features_reply_schema.safeParse(held).success);
    assert.equal(features.map_features_reply_schema.safeParse({ ...held, paths: paths.toReversed() }).success, false);
  });
});
