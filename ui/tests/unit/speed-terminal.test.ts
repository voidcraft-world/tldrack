/**
 * How `tests/e2e/speed-terminal.ts` tells which keys a process read, and what a wait is made of, over invented ones. A real press on a real
 * rack, and a delay in each of its stages: `session-switch.e2e.ts` and `new-session.e2e.ts`.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { is_answer, letter_source, match_keys, parts_of, type Read, type Sent } from '../e2e/speed-terminal.ts';

/** A key each 20 ms. */
const typed = (letters: string): Sent[] => [...letters].map((letter, index) => ({ letter, at: 1000 + 20 * index }));
const read = (...came: [letters: string, at: number][]): Read[] => came.map(([letters, at]) => ({ letters, at }));

test('no four letters are typed twice', () => {
    const next = letter_source();
    const text = Array.from({ length: 5_000 }, next).join('');
    assert.match(text, /^[a-p]+$/);
    const windows = Array.from({ length: text.length - 3 }, (_, at) => text.slice(at, at + 4));
    assert.equal(new Set(windows).size, windows.length);
});

test('the first key that was read is named, with its time and how many came before it', () => {
    assert.deepEqual(match_keys(typed('abcabdef'), read(['a', 1065], ['bd', 1101], ['ef', 1150])), { first: 3, at: 1065, lost: 0 });
});

test('keys that a terminal held back until its process started are all of them', () => {
    assert.deepEqual(match_keys(typed('abcdefgh'), read(['bcdef', 1400], ['gh', 1401])), { first: 1, at: 1400, lost: 0 });
});

test('a key that is lost after the first is counted, in the middle and at the end', () => {
    assert.deepEqual(match_keys(typed('abcdefgh'), read(['cd', 1070], ['fg', 1130])), { first: 2, at: 1070, lost: 2 });
});

test('what was never typed, or not yet, or is too short to tell, is no match', () => {
    assert.equal(match_keys(typed('abcdefgh'), read(['cdxe', 1200])), null);
    assert.equal(match_keys(typed('abcdefgh'), read(['efgh', 1010])), null);
    assert.equal(match_keys(typed('abcdefgh'), read(['fgh', 1200])), null);
    assert.equal(match_keys(typed('abcdefgh'), read()), null);
});

test('an answer is the start of what was read, or the last of it once the line is full', () => {
    const read = 'abcdefghijklmnopabdcefhgikjl';
    for (const shown of ['a', 'abcde', read.slice(0, 24), read.slice(3, 27)]) assert.ok(is_answer(shown, read), shown);
    for (const shown of ['', 'bcd', 'abce', read.slice(0, 23) + 'a']) assert.ok(!is_answer(shown, read), shown);
});

test('the parts of a wait follow one another and add up to it', () => {
    const switched = parts_of({ pressed: 100, aimed: 110, loaded: 150, focused: 190, shown: 280, key: 250, replied: 281 });
    assert.deepEqual(switched, { shown: 180, key: 150, reply: 181, aim: 10, frame: 40, content: 130, focus: 40, accept: 60 });
    const tree = parts_of({ pressed: 0, answered: 30, checked_out: 90, aimed: 1100, loaded: 1200, focused: 1250, shown: 1400, key: 1300, replied: 1400 });
    assert.deepEqual(tree, { shown: 1400, key: 1300, reply: 1400, answer: 30, checkout: 60, aim: 1010, frame: 100, content: 200, focus: 50, accept: 50 });
    assert.equal(tree.answer! + tree.checkout! + tree.aim! + tree.frame! + tree.content!, tree.shown);
});

test('a stage that was over before the one ahead of it took no time, and none is counted twice', () => {
    const parts = parts_of({ pressed: 0, answered: 50, checked_out: 40, aimed: 60, loaded: 100, focused: 150, shown: 300, key: 140, replied: 300 });
    assert.deepEqual([parts.answer, parts.checkout, parts.aim, parts.accept], [50, 0, 10, 0]);
});
