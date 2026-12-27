import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { stats_schema } from '../src/stats.ts';

const fixture = JSON.parse(readFileSync(new URL('./fixtures/stats.json', import.meta.url), 'utf8'));

test("the bridge's stats reply is read whole", () => {
    assert.deepEqual(stats_schema.parse(fixture), fixture);
});

test('what nobody can say is null, and a part or feature this page does not know is refused', () => {
    const quiet = { ...fixture, since: null, namer: null, laya: null, load: { ...fixture.load, now: null, cores: null, memory_bytes: null } };
    assert.ok(stats_schema.safeParse(quiet).success);
    for (const patch of [
        { calls: [{ ...fixture.calls[0], feature: 'mystery' }] },
        { load: { ...fixture.load, points: [{ ...fixture.load.points[0], part: 'mystery' }] } },
        { calls: [{ ...fixture.calls[0], calls: -1 }] },
        { days: 0 },
    ]) {
        assert.ok(!stats_schema.safeParse({ ...fixture, ...patch }).success, JSON.stringify(patch));
    }
});
