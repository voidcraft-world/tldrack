import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PLAYBOOK_NEEDS, PLAYBOOK_STEP_STATES, type PlaybookNeed, type PlaybookStepState } from '@tldrack/schemas/playbooks';
import { attention, controls, needs_operator, room_below } from '../../src/playbooks/run-view.ts';
import { UPDATE, playbooks_bridge } from '../playbooks-bridge.ts';

const bridge = playbooks_bridge();
const run = bridge.start(bridge.write(UPDATE).id);
bridge.move(run, 'fern', { state: 'running' });
const first = run.steps[0];

test('every step state offers only its available presses, with no retry during active work', () => {
    const buttons: Record<PlaybookStepState, string[]> = {
        waiting: ['skip'], ready: ['done', 'skip'], starting: [], running: ['done', 'skip'], done: [], skipped: [],
    };
    for (const state of PLAYBOOK_STEP_STATES) {
        assert.deepEqual(controls({ ...first, state }), buttons[state]);
    }
    assert.equal(needs_operator(first), false);
});

test('a hold releases itself, and only a stopped session can be closed', () => {
    for (const needs of Object.keys(PLAYBOOK_NEEDS) as PlaybookNeed[]) {
        const step = { ...first, state: PLAYBOOK_NEEDS[needs], needs };
        assert.equal(needs_operator(step), needs !== 'held');
        assert.equal(controls(step).includes('retry'), needs === 'gone' || needs === 'stopped');
        assert.equal(controls(step).includes('close'), needs === 'stopped');
        assert.equal(controls({ ...step, session: null }).includes('close'), false);
    }
});

test('next follows the selection through a change, skips holds and wraps', () => {
    const steps = (['asks', 'held', 'you', 'gone'] as const).map((needs) => ({ ...first, step: needs, needs }));
    assert.deepEqual(attention(steps), { count: 3, next: 'asks' });
    assert.deepEqual(attention(steps, 'asks'), { count: 3, next: 'you' });
    assert.deepEqual(attention(steps, 'held'), { count: 3, next: 'you' });
    assert.deepEqual(attention(steps, 'gone'), { count: 3, next: 'asks' });
    assert.deepEqual(attention([first]), { count: 0, next: undefined });
});

test('only the next card in the same horizontal space limits the small nodes', () => {
    const [top, bottom] = UPDATE.steps;
    assert.equal(room_below(top, UPDATE.steps), 1);
    assert.equal(room_below(bottom, UPDATE.steps), 4);
    assert.equal(room_below(top, [{ ...bottom, position: { x: top.position.x + 220, y: top.position.y + 90 } }]), 0);
});
