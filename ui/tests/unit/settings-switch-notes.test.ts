import test from 'node:test';
import assert from 'node:assert/strict';

import type { BridgeResult } from '../../src/settings/bridge-call.ts';
import { parse_features, type FeaturesView } from '../../src/settings/features-client.ts';
import { PREDATES_SWITCHES, read_problem, switch_notes } from '../../src/settings/switch-notes.ts';

function list(over: Record<string, unknown> = {}): FeaturesView {
    const view = parse_features({ features: [], error: null, ...over });
    assert.ok(view);
    return view;
}
const failed = (kind: 'unreachable' | 'missing' | 'refused' | 'invalid', status: number): BridgeResult<FeaturesView> => ({ ok: false, kind, status, error: 'why', body: null });

test('a failed read is a problem only when the page’s banner does not already say it', () => {
    assert.equal(read_problem({ ok: true, data: list() }), null);
    assert.equal(read_problem(failed('unreachable', 0)), null, 'the banner says the bridge is down');
    assert.deepEqual(read_problem(failed('missing', 404)), { text: PREDATES_SWITCHES, restart: true });
    assert.deepEqual(read_problem(failed('refused', 403)), { text: 'why', restart: false });
    assert.deepEqual(read_problem(failed('invalid', 200)), { text: 'why', restart: false });
});

test('a quiet read has no notes', () => {
    assert.deepEqual(switch_notes(list(), null, null), []);
    assert.deepEqual(switch_notes(null, null, null), []);
});

test('each thing wrong is one line, worst first, and the ones a tab cannot work past are urgent', () => {
    const view = list({ features: ['not a row', { also: 'not a row' }], error: 'features.json could not be read, so nothing is switched off: bad byte' });
    const notes = switch_notes(view, { text: 'why', restart: false }, 'Unknown feature: \'plugin:x\'');
    assert.deepEqual(
        notes.map((note) => [note.key, note.tone, note.label, note.urgent === true]),
        [
            ['write', 'bad', 'NOT SAVED', false],
            ['problem', 'bad', 'NOT RE-READ', true],
            ['file', 'warn', 'SWITCHES FILE', true],
            ['unreadable', 'warn', '2 NOT SHOWN', false],
        ],
    );
    assert.match(notes[3]?.text ?? '', /2 switches .* are not shown/);
    assert.match(switch_notes(list({ features: ['x'] }), null, null)[0]?.text ?? '', /1 switch .* is not shown/);
});

test('with no list on screen the problem is that there are no switches; a restart fix is amber, not red', () => {
    assert.deepEqual(switch_notes(null, { text: PREDATES_SWITCHES, restart: true }, null), [
        { key: 'problem', tone: 'warn', urgent: true, label: 'NO SWITCHES', text: PREDATES_SWITCHES },
    ]);
});
