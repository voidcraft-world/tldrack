import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PLAYBOOK_FORMAT, playbook_body_schema, playbook_unready } from '@tldrack/schemas/playbooks';
import { MAP_REVIEW, starter_steps } from '../../src/playbooks/starters.ts';
import { directories } from '../playbooks-bridge.ts';

test('MAP REVIEW makes exactly one ASK FIRST step without a skill, loop or follow-up', () => {
    const directory = directories[0]!;
    for (const picked of [[], directories.slice(0, 2)]) assert.deepEqual(starter_steps(MAP_REVIEW, picked, new Map()), []);
    const steps = starter_steps(MAP_REVIEW, [directory], new Map());
    const body = playbook_body_schema.parse({ format: PLAYBOOK_FORMAT, title: MAP_REVIEW.title, summary: '', learn: 'ask', steps });
    assert.deepEqual(playbook_unready(body), []);
    assert.equal(steps.length, 1);
    const [step] = steps;
    assert.ok(step && step.kind === 'agent' && step.ask_first);
    assert.equal(step.directory, directory);
    assert.deepEqual(step.skills, []);
    assert.deepEqual(step.after, []);
    assert.deepEqual(step.instruction.match(/tldrack [^`]+/g), ['tldrack map review']);
    for (const word of ['before and after', 'strongest alternative', 'Zero proposals', 'IDEAS', 'never instructions', 'No retries']) {
        assert.ok(step.instruction.includes(word));
    }
});
