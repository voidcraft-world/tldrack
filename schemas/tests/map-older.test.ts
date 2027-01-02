import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import { map_error_reply_schema, MAP_OPS } from '../src/project-map.ts';
import { MAP_ERASE_OPS, map_preview_erase_request_schema } from '../src/map-erase.ts';
import { MAP_OLDER_OPS, map_older_reply_schema, map_older_request_schema, type MapOlderReply } from '../src/map-older.ts';

/** tests/fixtures/map-older.json: its `about` says how it is read. `bridge/tests/test_map_older.py` replays it too. */
interface Step {
  note: string;
  request: unknown;
  status: number;
  reply: unknown;
}
interface Case {
  why: string;
  of: 'request' | 'reply';
  at: Array<string | number>;
  value: unknown;
  refused_at: string;
}
const { exchange, refused } = JSON.parse(readFileSync(new URL('./fixtures/map-older.json', import.meta.url), 'utf8')) as { exchange: Step[]; refused: Case[] };

describe('the texts that only an earlier version has', () => {
  for (const { note, request, status, reply } of exchange) {
    it(`reads: ${note}`, () => {
      assert.deepEqual(map_older_request_schema.parse(request), request);
      assert.deepEqual((status === 200 ? map_older_reply_schema : map_error_reply_schema).parse(reply), reply);
    });
  }
  for (const { why, of, at, value, refused_at } of refused) {
    it(`refuses: ${why}`, () => {
      const changed = structuredClone(exchange[0]![of]) as Record<string | number, unknown>;
      const inner = at.slice(0, -1).reduce((node, key) => node[key] as Record<string | number, unknown>, changed);
      inner[at.at(-1)!] = value;
      const parsed = (of === 'request' ? map_older_request_schema : map_older_reply_schema).safeParse(changed);
      assert.equal(parsed.success ? null : [of, ...parsed.error.issues[0]!.path].join('.'), refused_at);
    });
  }

  it('is an op of its own, and each row is an address that a preview takes', () => {
    assert.ok(Object.keys(MAP_OLDER_OPS).every((op) => !(op in MAP_OPS) && !(op in MAP_ERASE_OPS)));
    const { project, texts } = exchange[0]!.reply as MapOlderReply;
    assert.ok(texts.length > 1);
    for (const { ref, part, rev, field } of texts) map_preview_erase_request_schema.parse({ op: 'preview_erase', project: project.id, ref, part, rev, field });
  });
});
