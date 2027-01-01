import test, { afterEach, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

import { read_notes, save_notes } from '../../src/agent-rack/artifact-review.ts';
import { DRAFT_MAX_AGE_MS, DRAFTS_KEY, parse_drafts, read_drafts, save_draft, settle_drafts } from '../../src/agent-rack/answer-drafts.ts';

const real = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
let held = new Map<string, string>();
let full = false;

beforeEach(() => {
    held = new Map();
    full = false;
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
        getItem: (key: string) => held.get(key) ?? null,
        setItem: (key: string, value: string) => {
            if (full) throw new Error('quota');
            held.set(key, value);
        },
        removeItem: (key: string) => held.delete(key),
    } });
});
afterEach(() => {
    if (real) Object.defineProperty(globalThis, 'localStorage', real);
    else Reflect.deleteProperty(globalThis, 'localStorage');
});

test('the newest draft is first, an emptied one is gone, and a settled run keeps what it still lists', () => {
    const now = Date.now();
    save_draft('R1', 'D-a', 'files', now - 3);
    save_draft('R1', 'D-b', 'ledger', now - 2);
    save_draft('R2', 'D-c', 'later', now - 1);
    assert.deepEqual(Object.keys(read_drafts(now)), ['D-c', 'D-b', 'D-a']);
    save_draft('R1', 'D-a', 'files, not a database', now);
    assert.deepEqual(Object.keys(read_drafts(now)), ['D-a', 'D-c', 'D-b']);
    assert.deepEqual(Object.keys(settle_drafts('R1', ['D-b'])), ['D-c', 'D-b'], 'another run is not touched');
    save_draft('R2', 'D-c', ' ');
    save_draft('R1', 'D-b', '');
    assert.equal(held.has(DRAFTS_KEY), false);
});

test('stored text that is malformed or a week old is dropped alone', () => {
    const now = DRAFT_MAX_AGE_MS * 2;
    const good = { run: 'R1', text: 'files', at: now - 1 };
    const raw = JSON.stringify({ good, old: { ...good, at: now - DRAFT_MAX_AGE_MS }, empty: { ...good, text: '' }, odd: 3 });
    assert.deepEqual(parse_drafts(raw, now), { good });
    for (const bad of [null, '', '{', 'null', '7']) assert.deepEqual(parse_drafts(bad, now), {});
});

test('with storage full, a draft lasts as long as the page', () => {
    full = true;
    save_draft('R1', 'D-a', 'files');
    assert.equal(read_drafts()['D-a'].text, 'files');
    full = false;
    save_draft('R1', 'D-a', 'files again');
    assert.match(held.get(DRAFTS_KEY) ?? '', /files again/);
});

test('blocked reads start empty and a recovered browser keeps review notes separate by address', () => {
    const address = { origin: 'https://rack.test/', key: 'shop', id: 'summary' };
    const notes = [{ note: 'Check the title', id: 'one', revision: 'b'.repeat(64), place: { kind: 'page' as const } }];
    const storage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')!;
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() { throw new Error('blocked'); } });
    assert.deepEqual(read_notes(address), []);
    Object.defineProperty(globalThis, 'localStorage', storage);
    save_notes(address, notes);
    assert.deepEqual(read_notes({ ...address, origin: 'https://rack.test' }), notes);
    assert.deepEqual(read_notes({ ...address, key: 'other' }), []);
    save_notes(address, []);
    assert.deepEqual(read_notes(address), []);
});
