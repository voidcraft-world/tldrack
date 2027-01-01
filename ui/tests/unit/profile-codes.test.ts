import assert from 'node:assert/strict';
import { test } from 'node:test';
import { profile_codes } from '../../src/engine/terminal/profile-codes.ts';

test('codes stay distinct and two characters wide beyond nine agent profiles', () => {
    const profiles = Array.from({ length: 36 }, (_, i) => ({ id: String(i), kind: 'codex' }));
    const codes = profile_codes([{ id: 'shell', kind: 'shell' }, ...profiles]);
    assert.equal(codes.has('shell'), false);
    assert.deepEqual(['0', '8', '9', '10', '34', '35'].map(id => codes.get(id)), ['P1', 'P9', 'PA', 'PB', 'PZ', 'Q1']);
    assert.equal(new Set(codes.values()).size, profiles.length);
});

test('a paused account between active ones leaves P3 for the third visible account', () => {
    const profiles = [
        { id: 'one', kind: 'claude' },
        { id: 'two', kind: 'claude' },
        { id: 'hidden', kind: 'claude', paused: true },
        { id: 'three', kind: 'codex' },
        { id: 'other', kind: 'codex', paused: true },
    ];
    const codes = profile_codes(profiles);
    assert.deepEqual(profiles.map(p => codes.get(p.id)), ['P1', 'P2', 'P4', 'P3', 'P5']);
    assert.equal(profile_codes(profiles, []).get('three'), 'P4');
});
