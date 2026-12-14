import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
    activity_key, MAP_SAMPLE_LIMIT, restore_histories, sample_rack,
} from '../../src/agent-rack/activity-history.ts';
import type { RackSession } from '../../src/engine/terminal/multi-terminal-layout.ts';

const a: RackSession = { session: 'a', created_at: 1, state: 'busy', live: true };
const b: RackSession = { ...a, session: 'b', activity: { tool: 'Read', zone: 'codebase', detail: 'private.ts' } };

test('both sessions accumulate without focus, and only a changed row updates', () => {
    const histories = restore_histories(null);
    sample_rack(histories, [a, b], 10);
    const first = histories.get(activity_key(a));
    sample_rack(histories, [{ ...b, state: 'done' }, { ...a }], 20);
    assert.equal(histories.get(activity_key(a)), first);
    sample_rack(histories, [a, b], 30);
    assert.deepEqual(histories.get(activity_key(a))?.counts, { model: 1 });
    assert.deepEqual(histories.get(activity_key(b))?.trail, [
        { id: 'files', at: 10 }, { id: 'you', at: 20 }, { id: 'files', at: 30 },
    ]);
});

test('renames follow launch identity, reused names start fresh and departed agents leave no history', () => {
    const histories = restore_histories(null);
    const agent = { ...a, lineage: { id: '11111111-1111-4111-8111-111111111111' } };
    sample_rack(histories, [agent, b, { ...a, session: 'svc-vite' }], 10);
    assert.equal(histories.size, 2);
    const reused = { ...b, created_at: 2 };
    sample_rack(histories, [{ ...agent, session: 'renamed' }, reused], 20);
    assert.equal(histories.get(activity_key(agent))?.trail[0].at, 10);
    assert.equal(histories.has(activity_key(b)), false);
    assert.deepEqual(histories.get(activity_key(reused))?.trail, [{ id: 'files', at: 20 }]);
    sample_rack(histories, [{ ...reused, live: false }], 30);
    assert.equal(histories.size, 0);
});

test('a full history survives refresh without recounting the last snapshot or storing its text', () => {
    const histories = restore_histories(null);
    const snapshot = (i: number) => ({ ...b, auto_name: 'private name', message: 'private message',
        activity: { ...b.activity!, detail: 'private' + i } });
    for (let i = 0; i <= MAP_SAMPLE_LIMIT; i++) sample_rack(histories, [snapshot(i)], i);
    const raw = JSON.stringify(Object.fromEntries(histories));
    assert.doesNotMatch(raw, /private|Read|codebase/);
    const restored = restore_histories(raw);
    sample_rack(restored, [snapshot(MAP_SAMPLE_LIMIT)], 999);
    assert.deepEqual(restored, histories);
    const result = restored.get(activity_key(b))!;
    assert.equal(result.counts.files, MAP_SAMPLE_LIMIT + 1);
    assert.equal(result.trail.length, MAP_SAMPLE_LIMIT);
    assert.equal(result.trail[0].at, 1);
});

test('bad tab data cannot supply categories or invalid dates to the renderer', () => {
    for (const trail of [[{ id: 'constructor', at: 1 }], [{ id: 'you', at: 9e15 }], Array(MAP_SAMPLE_LIMIT + 1).fill({ id: 'files', at: 1 })]) {
        assert.equal(restore_histories(JSON.stringify({ a: { signature: 1, counts: {}, trail } })).size, 0);
    }
    assert.equal(restore_histories('{').size, 0);
});
