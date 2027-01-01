import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import { map_changes_reply_schema, map_changes_request_schema, type MapChangesReply, type MapChangesRequest } from '../src/map-catch-up.ts';

const { request, reply, invalid } = JSON.parse(readFileSync(new URL('./fixtures/map-catch-up.json', import.meta.url), 'utf8')) as {
  request: MapChangesRequest;
  reply: MapChangesReply;
  invalid: [string, unknown][];
};

describe('changes_since', () => {
  it('accepts a first read and a pinned continuation, including a late event', () => {
    const { op, project } = request;
    assert.equal(map_changes_request_schema.parse({ op, project }).limit, 25);
    assert.deepEqual(map_changes_request_schema.parse(request), request);
    assert.deepEqual(map_changes_reply_schema.parse(reply), reply);
    for (const bad of [{ rev: 1 }, { since: 1 }, { since: 2, rev: 1 }, { after: 'lead-3' }, { limit: 0 }, { extra: true }]) {
      assert.equal(map_changes_request_schema.safeParse({ op, project, ...bad }).success, false);
    }
  });

  it('refuses a row outside the interval and invalid proof, cursor and scope', () => {
    for (const [path, value] of invalid) {
      const broken = structuredClone(reply);
      const steps = path.split('.');
      const field = steps.pop()!;
      let parent: unknown = broken;
      for (const key of steps) parent = (parent as Record<string, unknown>)[key];
      (parent as Record<string, unknown>)[field] = value;
      assert.equal(map_changes_reply_schema.safeParse(broken).success, false, path);
    }
    assert.equal(map_changes_reply_schema.safeParse({ ...reply, changes: [...reply.changes, ...reply.changes] }).success, false);
  });

  it('allows earlier work in the latest investigation, never the pending list', () => {
    const older = { ...reply.changes[0]!, rev: 2 };
    const batch = { ...reply, latest_investigation: older, latest_recorded: reply.changes[0], digest: reply.changes };
    assert.deepEqual(map_changes_reply_schema.parse(batch), batch);
    assert.equal(map_changes_reply_schema.safeParse({ ...batch, digest: [older] }).success, false);
  });
});
