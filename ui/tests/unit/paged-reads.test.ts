/** How a page of rows folds into those already held (`paged-reads.ts`), whichever of a reread and MORE lands first. */
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { fold_head, fold_tail, type Pages } from '../../src/agent-rack/paged-reads.ts';

/** Rows `from` down to `to`, and the cursor under them. */
const page = (from: number, to: number, next_before: number | null = to): Pages<number> => ({
    items: Array.from({ length: from - to + 1 }, (_, i) => from - i),
    next_before,
});
const itself = (row: number): number => row;

test('a reread replaces what it covers and keeps the older rows', () => {
    assert.deepEqual(fold_head(page(300, 176), page(301, 202), itself), page(301, 176));
    assert.deepEqual(fold_head(page(50, 26), page(50, 1, null), itself), page(50, 1, null), 'the whole store');
});

test('a reread that stops above everything held starts again, so no gap is drawn as whole', () => {
    const now = fold_head(page(25, 1, null), page(60, 36), itself);
    assert.deepEqual(now, page(60, 36));
    assert.deepEqual(fold_tail(now, page(35, 11), itself), page(60, 11));
});

test('MORE and a reread cross in either order without a repeat or a gap', () => {
    const held = page(50, 26);
    const [reread, more] = [page(52, 28), page(25, 6)];
    assert.deepEqual(fold_tail(fold_head(held, reread, itself), more, itself), page(52, 6));
    assert.deepEqual(fold_head(fold_tail(held, more, itself), reread, itself), page(52, 6));
});

test('a reread that reached further down, since rows left the list, leaves MORE nothing to repeat', () => {
    assert.deepEqual(fold_tail(fold_head(page(50, 26), page(46, 22), itself), page(25, 6), itself), page(46, 6));
    assert.deepEqual(fold_tail(page(9, 1, null), page(3, 1, null), itself), page(9, 1, null), 'the end was reached');
});
