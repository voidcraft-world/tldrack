import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
    PLAYBOOK_FORMAT,
    PLAYBOOK_STEPS_MAX,
    PLAYBOOK_STEP_RE,
    PLAYBOOK_TITLE_MAX,
    playbook_body_schema,
    playbook_unready,
    playbook_waves,
    type PlaybookAgentStep,
} from '@tldrack/schemas/playbooks';
import { insert, open_book, undo } from '../../src/playbooks/board-model.ts';
import type { Skills } from '../../src/playbooks/playbooks-client.ts';
import { STARTERS, starter_steps, starter_title, type Starter } from '../../src/playbooks/starters.ts';
import { directories } from '../playbooks-bridge.ts';

const [UPDATE, SYNC] = STARTERS as [Starter, Starter];
const skill = (name: string, more: Partial<Skills[number]> = {}): Skills[number] => ({ name, about: null, from: 'directory', partial: false, ...more });
const agent_steps = (starter: Starter, paths: readonly string[], skills = new Map<string, Skills>()) =>
    starter_steps(starter, paths, skills) as PlaybookAgentStep[];

test('each starter over one, two and three directories is a valid playbook that can run, and Undo empties it', () => {
    const blank = open_book(playbook_body_schema.parse({ format: PLAYBOOK_FORMAT, title: 'New playbook 1', summary: '', learn: 'ask', steps: [] }));
    for (const starter of STARTERS) {
        for (const count of [1, 2, 3]) {
            const picked = directories.slice(0, count);
            const made = insert(blank, starter_steps(starter, picked, new Map()), starter.title);
            if (typeof made === 'string') assert.fail(made);
            const body = playbook_body_schema.parse(made.body);
            assert.deepEqual(body, made.body);
            assert.equal(body.title, starter.title);
            assert.deepEqual(playbook_unready(body), []);
            assert.deepEqual(body.steps.map((step) => step.kind === 'agent' && step.directory), picked);
            assert.deepEqual([...playbook_waves(body.steps)!.values()], picked.map(() => 1)); // side by side
            assert.equal(new Set(body.steps.map(({ position }) => `${position.x}/${position.y}`)).size, count);
            for (const { id } of body.steps) assert.match(id, PLAYBOOK_STEP_RE);
            assert.deepEqual(undo(made).body, blank.body);
        }
    }
});

test('a step starts with the skill of its own directory and a short instruction, and the others with the long one', () => {
    for (const starter of STARTERS) {
        const [fern, moss, cedar] = directories as [string, string, string];
        const skills = new Map([
            [fern, [skill('prune'), skill(starter.skill)]],
            [moss, [skill(`${starter.skill}-old`), skill(starter.skill, { from: 'account', partial: true })]],
        ]);
        const steps = agent_steps(starter, [fern, moss, cedar], skills);
        assert.deepEqual(steps.map((step) => step.skills), [[starter.skill], [], []]);
        assert.deepEqual(steps.map(({ instruction }) => instruction), [starter.with_skill, starter.instruction, starter.instruction]);
        assert.ok(starter.with_skill.length < starter.instruction.length);
        const account = new Map([[cedar, [skill(starter.skill, { from: 'account' })]]]);
        assert.deepEqual(agent_steps(starter, [cedar], account)[0]!.skills, [starter.skill]);
    }
});

test('the update waits for a yes, and both texts of the sync name each change on the remote and no deploy', () => {
    assert.deepEqual([UPDATE.ask_first, SYNC.ask_first], [true, false]);
    assert.deepEqual([UPDATE.skill, SYNC.skill], ['deps-update', 'merge-prs']);
    for (const text of [UPDATE.instruction, UPDATE.with_skill]) for (const part of [/behind/, /one plan/i, /wait for a yes/i, /apply/, /tests of what moved/]) assert.match(text, part);
    for (const text of [SYNC.instruction, SYNC.with_skill])
        for (const part of [/open/, /Merge .*ready/, /resolve .*conflict/i, /push (that|those) branch/, /fetch, pull main and push main/, /Never deploy/]) assert.match(text, part);
});

test('no text of a starter holds a path, an address or an account', () => {
    for (const text of STARTERS.flatMap(({ title, about, instruction, with_skill }) => [title, about, instruction, with_skill]))
        assert.doesNotMatch(text, /[/~\\@]|\w\.\w|\d{3}/);
});

test('a step is named after its directory, with the folder above it where two end the same', () => {
    const titles = (paths: string[]) => agent_steps(UPDATE, paths).map(({ title }) => title);
    assert.deepEqual(titles(['/garden/fern/', '/garden/moss']), ['Update fern', 'Update moss']);
    assert.deepEqual(titles(['/garden/api', '/pond/api', '/garden/moss']), ['Update garden/api', 'Update pond/api', 'Update moss']);
    const odd = ['/', '/garden/a\u2028b\ufeff', `/garden/${'🌿'.repeat(PLAYBOOK_TITLE_MAX)}`, `/garden/${'m'.repeat(PLAYBOOK_TITLE_MAX - 8)} tail`];
    assert.deepEqual(titles(odd).slice(0, 2), ['Update /', 'Update a b']);
    const many = [...odd, ...Array.from({ length: PLAYBOOK_STEPS_MAX - odd.length }, (_, at) => `/garden/plot-${at}`)];
    playbook_body_schema.parse({ format: PLAYBOOK_FORMAT, title: UPDATE.title, summary: '', learn: 'ask', steps: agent_steps(UPDATE, many) });
});

test('the playbook gets the starter’s title, numbered when it is taken, and keeps one that was typed', () => {
    assert.equal(starter_title(SYNC, 'New playbook 1', ['New playbook 1']), 'Sync pull requests');
    assert.equal(starter_title(SYNC, 'New playbook 12', ['Sync pull requests', 'Sync pull requests 2']), 'Sync pull requests 3');
    assert.equal(starter_title(SYNC, 'Monday round', []), 'Monday round');
});
