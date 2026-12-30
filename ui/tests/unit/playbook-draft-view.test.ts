/** What the operator is shown of a draft before ACCEPT (`src/playbooks/draft-view.ts`): every changed field, and what is loud. */
import assert from 'node:assert/strict';
import { describe, test } from 'node:test';
import { PLAYBOOK_CHANGED_FIELDS, PLAYBOOK_CHANGED_STEP_FIELDS, type PlaybookAgentStep, type PlaybookBody } from '@tldrack/schemas/playbooks';
import { draft_view, removed_steps, type DraftView } from '../../src/playbooks/draft-view.ts';
import { CEDAR, SYNC, UPDATE } from '../playbooks-bridge.ts';

function edited(change: (body: PlaybookBody) => void, from = UPDATE): PlaybookBody {
    const body = structuredClone(from);
    change(body);
    return body;
}
const fern = (body: PlaybookBody) => body.steps[0] as PlaybookAgentStep;
const all_loud = (to: PlaybookBody, from = UPDATE) => {
    const view = draft_view(from, to);
    return [...view.loud, ...view.steps.flatMap(({ loud }) => loud)];
};

describe('what a draft changes', () => {
    test('each field of a step is marked alone, with what it was and what it is', () => {
        const others: { [field in (typeof PLAYBOOK_CHANGED_STEP_FIELDS)[number]]: (step: PlaybookAgentStep, body: PlaybookBody) => void } = {
            kind: (step, body) => (body.steps[0] = { id: step.id, kind: 'you', title: step.title, after: [], position: step.position }),
            title: (step) => (step.title = 'Another'),
            after: (step, body) => ((body.steps[1]!.after = []), (step.after = ['moss'])),
            position: (step) => (step.position = { x: 5, y: 7 }),
            directory: (step) => (step.directory = CEDAR),
            instruction: (step) => (step.instruction = 'Push it.'),
            skills: (step) => (step.skills = ['other']),
            ask_first: (step) => (step.ask_first = false),
            caveats: (step) => (step.caveats = ['Slow']),
            usual: (step) => (step.usual = ['List']),
            artifact: (step) => (step.artifact = 'Report'),
            again: (step) => (step.again = { from: step.id, rounds: 4 }),
        };
        for (const field of PLAYBOOK_CHANGED_STEP_FIELDS) {
            const view = draft_view(UPDATE, edited((body) => others[field](fern(body), body)));
            const step = view.steps[0]!;
            const marked = step.fields.filter(({ was }) => was !== null);
            assert.equal(step.change, 'changed', field);
            assert.ok(field === 'kind' ? marked.length > 1 : marked.length === 1, `${field}: ${marked.map(({ label }) => label).join()}`);
            for (const { was, now } of marked) assert.notEqual(was, now, field);
            assert.equal(view.steps[1]!.change, null);
            assert.equal(view.counts, '1 changed');
        }
    });

    test('each field of the playbook, and the order of its steps', () => {
        const others = { title: 'Another', summary: 'Weekly', learn: 'auto', parallel: true } as const;
        for (const field of PLAYBOOK_CHANGED_FIELDS) {
            const view = draft_view(UPDATE, { ...UPDATE, [field]: others[field] });
            assert.equal(view.fields.filter(({ was }) => was !== null).length, 1, field);
            assert.equal(view.counts, 'No step changed');
        }
        const turned = draft_view(UPDATE, edited((body) => body.steps.reverse()));
        assert.deepEqual(turned.fields.filter(({ was }) => was !== null).map(({ label }) => label), ['Order of the steps']);
        assert.equal(draft_view(UPDATE, structuredClone(UPDATE)).counts, 'It changes nothing');
    });

    test('what lets a run do more, or wait for less, is said in words', () => {
        const cases: [string, (body: PlaybookBody) => void][] = [
            ['ASK FIRST is taken off.', (body) => (fern(body).ask_first = false)],
            ['Parallel runs can work in the same directories.', (body) => (body.parallel = true)],
            ['UPDATE ITSELF is switched on.', (body) => (body.learn = 'auto')],
            ['The instruction is changed.', (body) => (fern(body).instruction = 'Update it. ')],
            ['It works in another directory.', (body) => (fern(body).directory = CEDAR)],
            ['The skills are changed.', (body) => (fern(body).skills = [])],
            ['No longer waits for Update the server.', (body) => (body.steps[2]!.after = ['fern'])],
            ['An agent does this now. It was your step.', (body) => (body.steps[2] = { ...fern(body), id: 'review', title: 'Review both changes', after: ['fern', 'moss'] })],
            ['Your own step is removed.', (body) => body.steps.pop()],
            ['It can repeat, up to 4 rounds.', (body) => (fern(body).again = { from: 'fern', rounds: 4 })],
        ];
        for (const [said, change] of cases) assert.deepEqual(all_loud(edited(change)), [said]);
        // The other way round none of these is news.
        const on = edited((body) => (body.learn = 'auto'));
        assert.deepEqual(all_loud(UPDATE, on), []);
        const looped = edited((body) => (fern(body).again = { from: 'fern', rounds: 4 }));
        assert.deepEqual(all_loud(UPDATE, looped), []);
        const repeats = ({ steps: [own] }: DraftView) => own!.fields.find(({ label }) => label === 'Repeats')?.now;
        assert.equal(repeats(draft_view(UPDATE, looped)), 'From this step, up to 4 rounds');
        assert.equal(repeats(draft_view(looped, UPDATE)), '—');
        assert.deepEqual(all_loud(edited((body) => (fern(body).again!.rounds = 2), looped), looped), []);
        assert.deepEqual(all_loud(edited((body) => (fern(body).again!.rounds = 6), looped), looped), ['It can repeat, up to 6 rounds.']);
        assert.deepEqual(all_loud(edited((body) => ((body.steps[1] as PlaybookAgentStep).ask_first = true))), []);
    });

    test('a new playbook has no marks, and says when it would update itself', () => {
        const view = draft_view(null, { ...SYNC, learn: 'auto' });
        assert.deepEqual(view.loud, ['UPDATE ITSELF is switched on.']);
        assert.ok(view.steps.every(({ change, fields }) => change === 'added' && fields.every(({ was }) => was === null)));
        assert.deepEqual(view.steps[1]!.fields.find(({ label }) => label === 'Runs after')!.now, 'Sync the client');
    });

    test('a removed step keeps its place, or goes below what took it', () => {
        const without = edited((body) => body.steps.pop());
        const review = UPDATE.steps[2]!;
        assert.deepEqual(removed_steps(draft_view(UPDATE, without)), [review]);
        without.steps[1]!.position = { x: review.position.x + 20, y: review.position.y };
        const [ghost] = removed_steps(draft_view(UPDATE, without));
        assert.ok(ghost!.position.y >= review.position.y + 140 && ghost!.position.x === review.position.x);
    });
});
