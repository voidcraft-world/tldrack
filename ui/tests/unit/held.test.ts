import test from 'node:test';
import assert from 'node:assert/strict';
import { computed, shallowRef } from 'vue';

import { held, hold_rows, says_the_same } from '../../src/agent-rack/held.ts';
import type { RackRow } from '../../src/engine/terminal/multi-terminal-layout.ts';

const row = (session: string, more: Partial<RackRow> = {}): RackRow => ({ kind: 'session', session, text: session, dim: false, focused: false, actions: [], ...more });

test('a held value is the last one while it says the same, and whoever reads it is not run again', () => {
    const source = shallowRef<{ names: string[] } | undefined>({ names: ['a'] });
    const names = held(() => source.value?.names);
    let runs = 0;
    const reader = computed(() => ((runs += 1), names.value?.length));
    const first = names.value;
    assert.equal(reader.value, 1);
    source.value = { names: ['a'] };
    assert.equal(names.value, first);
    assert.equal(reader.value, 1);
    assert.equal(runs, 1);
    source.value = { names: ['a', 'b'] };
    assert.deepEqual(names.value, ['a', 'b']);
    assert.equal(reader.value, 2);
    source.value = undefined;
    assert.equal(names.value, undefined);
    source.value = { names: ['a', 'b'] };
    assert.deepEqual(names.value, ['a', 'b']);
});

test('maps and sets are the same by their entries, in their order', () => {
    assert.ok(says_the_same(new Map([['a', { n: 1 }]]), new Map([['a', { n: 1 }]])));
    assert.ok(!says_the_same(new Map([['a', { n: 1 }]]), new Map([['a', { n: 2 }]])));
    assert.ok(!says_the_same(new Map([['a', 1], ['b', 2]]), new Map([['b', 2], ['a', 1]])));
    assert.ok(says_the_same(new Set(['a']), new Set(['a'])));
    assert.ok(!says_the_same(new Set(['a']), new Set(['b'])));
    assert.ok(!says_the_same(new Set(), new Map()));
    assert.ok(!says_the_same(new Set(['a']), []));
});

test('rows keep their object by who they are, in the new order; a changed one is the new object', () => {
    const before = [row('a'), row('b'), row('c')];
    const next = [row('c'), row('a', { starred: true }), row('d')];
    const now = hold_rows(before, next);
    assert.deepEqual(now, next);
    assert.equal(now[0], before[2]);
    assert.equal(now[1], next[1]);
    assert.equal(now[2], next[2]);
    // A field that goes is a change as well.
    assert.equal(hold_rows([row('a', { starred: true })], [row('a')])[0].starred, undefined);
    assert.notEqual(hold_rows(before, before), before, 'a new list each time: who watches the list is told');
});
