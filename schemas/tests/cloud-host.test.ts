import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { CLOUD_STATES, CloudListSchema, CloudStatusSchema } from '../src/cloud-host.ts';

/** Every value is invented. */
const MACHINE = {
  name: 'rented-0', provider: 'example', state: 'live', type: 'large', region: 'north', ssh: 'rented-0',
  started_at: '2026-01-02T03:04:05Z', ends_at: '2026-01-02T05:04:05+00:00', reclaim_at: null, usd_per_h: 0.5, usd_spent: 0.25,
};
const LIST = { machines: [MACHINE], usd_limit: 10, usd_total: 1.5, can_start: false, why_not: 'one is running' };
const STATUS = { ...LIST, age_s: 3.2, error: null, action: { verb: 'start', state: 'done', age_s: 60, error: null } };
const machine = (part: object) => CloudListSchema.safeParse({ ...LIST, machines: [{ ...MACHINE, ...part }] });

describe('what a list command prints', () => {
  it('reads every state, and one it does not know as failed', () => {
    for (const state of CLOUD_STATES) assert.equal(machine({ state }).data?.machines[0]?.state, state);
    assert.equal(machine({ state: 'hibernating' }).data?.machines[0]?.state, 'failed');
  });

  it('takes a machine that is off and has no price', () => {
    assert.ok(machine({ state: 'off', ssh: null, started_at: null, ends_at: null, usd_per_h: null, usd_spent: null }).success);
  });

  it('refuses a name or an alias ssh could misread, a time without a zone and a negative cost', () => {
    for (const part of [{ name: '-oProxyCommand' }, { name: 'local' }, { ssh: 'a b' }, { ends_at: '2026-01-02T05:04:05' }, { usd_spent: -1 }]) {
      assert.equal(machine(part).success, false, JSON.stringify(part));
    }
  });
});

describe('what /state carries as cloud', () => {
  it('is the list with its age, its error and the newest press', () => {
    assert.deepEqual(CloudStatusSchema.parse({ ...STATUS, later: 1 }), STATUS);
    assert.ok(CloudStatusSchema.safeParse({ ...STATUS, machines: [], age_s: null, action: null }).success);
  });
});
