// Checks artifact-diff.js by itself; exits 1 on the first wrong answer.
// usage: node artifact-diff-harness.cjs <path to artifact-diff.js>
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const diff = vm.runInThisContext(`${fs.readFileSync(process.argv[2], 'utf8')}\nartifact_diff`);
const told = (before, after) => diff.changes(before, after).filter(item => item.kind !== 'same')
    .map(({ kind, a, b }) => [kind, before[a] ?? null, after[b] ?? null]);

assert.deepEqual(told([], []), []);
assert.deepEqual(told(['a', 'b'], ['a', 'b']), []);
assert.deepEqual(told([], ['a']), [['added', null, 'a']]);
assert.deepEqual(told(['a'], []), [['removed', 'a', null]]);
assert.deepEqual(told(['Cost', '10'], ['Cost', '12']), [['changed', '10', '12']]);
assert.deepEqual(
    told(['Title', 'Ship it on Monday', 'End'], ['Title', 'A new opening', 'Ship it on Friday', 'End']),
    [['added', null, 'A new opening'], ['changed', 'Ship it on Monday', 'Ship it on Friday']],
);
assert.deepEqual(
    told(['x', 'old words here', 'gone entirely', 'y'], ['x', 'old words there', 'y']),
    [['changed', 'old words here', 'old words there'], ['removed', 'gone entirely', null]],
);

// Every answer must rebuild both sides, whatever the input.
let seed = 7;
const random = limit => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) % limit;
for (let round = 0; round < 400; round += 1) {
    const list = () => Array.from({ length: random(14) }, () => 'abcde'[random(5)]);
    const [before, after] = [list(), list()];
    const items = diff.changes(before, after);
    assert.deepEqual(items.filter(item => item.a !== undefined).map(item => item.a), before.map((_, i) => i));
    assert.deepEqual(items.filter(item => item.b !== undefined).map(item => item.b), after.map((_, i) => i));
    for (const item of items) if (item.kind === 'same') assert.equal(before[item.a], after[item.b]);
    const [was, is] = [before.join(' '), after.join(' ')];
    const side = op => diff.words(was, is).filter(part => part.op === 'same' || part.op === op).map(part => part.text).join('');
    assert.equal(side('gone'), was);
    assert.equal(side('new'), is);
}

// Two long versions with nothing in common end in bounded time.
const far = name => Array.from({ length: 6000 }, (_, i) => `${name} ${i}`);
assert.equal(diff.changes(far('a'), far('b')).length, 6000);
