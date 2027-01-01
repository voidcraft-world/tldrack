/** What a card or a row is read by (`first-sentence.ts`). Every text is invented. */
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { head_and_rest } from '../../src/agent-rack/first-sentence.ts';

const LATER = 'The second charge is never given back, and it shows up only in the report of the month, which nobody reads before it ends.';

test('a long text is read by its first sentence, and the rest goes on from there', () => {
    assert.deepEqual(head_and_rest(`A retried checkout charges the card twice. ${LATER}`), ['A retried checkout charges the card twice.', LATER]);
    assert.deepEqual(head_and_rest(`  Does it charge twice, every time?)  ${LATER} `), ['Does it charge twice, every time?)', LATER]);
});

test('a short text is all head, and so is one that has no end of a sentence in it', () => {
    assert.deepEqual(head_and_rest(' It is late. It is wrong. '), ['It is late. It is wrong.', '']);
    const endless = 'a word and '.repeat(20).trim();
    assert.deepEqual(head_and_rest(endless), [endless, '']);
});

test('a number, a file name and a few letters end no sentence', () => {
    assert.equal(head_and_rest(`1. The card is charged twice by checkout.ts at every retry. ${LATER}`)[0], '1. The card is charged twice by checkout.ts at every retry.');
});
