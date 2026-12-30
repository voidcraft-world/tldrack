import assert from 'node:assert/strict';
import { test } from 'node:test';
import { playbook_run_schema, PLAYBOOK_NEEDS, PLAYBOOK_STEP_STATES, type PlaybookNeed, type PlaybookStepState } from '@tldrack/schemas/playbooks';
import { attention, chat_waits, controls, needs_operator, room_below, session_closed } from '../../src/playbooks/run-view.ts';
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

test('a planned file leaves skip available and reserves space for its card', () => {
    const work = run.body.steps[0]!;
    assert.equal(work.kind, 'agent');
    const output = { ...work, artifact: 'Report' };
    assert.deepEqual(controls(first, output), ['skip']);
    const below = { ...work, position: { ...work.position, y: work.position.y + 184 } };
    assert.equal(room_below(output, [below]), room_below(work, [below]) - 1);
    assert.equal(room_below({ ...work, again: { from: work.id, rounds: 4 } }, [below]), room_below(work, [below]) - 1);
});

test('a completed run keeps the exact file even when its session has closed', () => {
    const rack = playbooks_bridge();
    const body = structuredClone(UPDATE);
    const work = body.steps[0]!;
    assert.equal(work.kind, 'agent');
    work.artifact = 'Report';
    body.steps = [work];
    const report = rack.start(rack.write(body).id);
    rack.move(report, work.id, { state: 'running' });
    rack.move(report, work.id, { state: 'done' });
    assert.equal(playbook_run_schema.safeParse(report).success, false);
    const delivery = { key: '1-123', id: 'a'.repeat(24), revision: 'b'.repeat(64) };
    const step = report.steps[0]!;
    step.delivery = delivery;
    step.session!.name = null;
    assert.deepEqual(playbook_run_schema.parse(report).steps[0]?.delivery, delivery);
    step.delivery = { ...delivery, key: 'https://example.org' };
    assert.equal(playbook_run_schema.safeParse(report).success, false);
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

test('the strip over a chat says what waits, in the terminal and on the board', () => {
    assert.equal(chat_waits('idle', 0), 'Nothing waits for you.');
    assert.equal(chat_waits('writing', 0), 'It is working. Nothing waits for you.');
    assert.equal(chat_waits('writing', 2), 'It is working. 2 proposals wait on the board.');
    assert.equal(chat_waits('idle', 1), '1 proposal waits on the board.');
    assert.equal(chat_waits('asks', 0), 'Your turn: it waits for an answer in the terminal.');
    assert.equal(chat_waits('asks', 1), 'Your turn: it waits for an answer in the terminal. 1 proposal waits on the board.');
});

test('only a done step whose session is gone says that it was closed', () => {
    const at = (state: PlaybookStepState, name: string | null) => session_closed({ state, session: { lineage: 'x', name } } as never);
    assert.deepEqual([at('done', null), at('done', 'vc-1'), at('running', null)], [true, false, false]);
    assert.equal(session_closed({ state: 'done', session: null } as never), false, 'a step of the operator has none');
});
