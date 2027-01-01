import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import fixture from '../../../schemas/tests/fixtures/map-handoff.json';
import kept_texts from '../../../schemas/tests/fixtures/map-proposals.json';
import { leave_brief, take_brief } from '../../src/plans/brief-door.ts';
import ApprovedTexts from '../../src/project-map/ApprovedTexts.vue';
import PlanHandoff from '../../src/project-map/PlanHandoff.vue';

const step_of = (note: string) => fixture.exchange.find((step) => step.note === note)! as { request: any; reply: any };
const note = step_of('A note for a step').reply;
const fresh = step_of('A text for a plan that is not there yet').reply;
const there = step_of('The step has the note').reply;
const gone = step_of('Its evidence is gone').reply;

let sent: any[];
let answers: Array<() => Response>;
let copied: string[];
const json = (value: unknown, status = 200) => () => Response.json(value, { status });

beforeEach(() => {
    sent = [];
    answers = [];
    copied = [];
    sessionStorage.clear();
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: async (text: string) => void copied.push(text) } });
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        sent.push(JSON.parse(String(init.body)));
        return answers.shift()!();
    });
});
afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

async function show(reply: any) {
    const view = mount(PlanHandoff, { props: { project: reply.project.id, proposal: reply.proposal.proposal }, attachTo: document.body });
    await flushPromises();
    return view;
}
type View = Awaited<ReturnType<typeof show>>;
const button = (view: Pick<View, 'findAll'>, name: string) => view.findAll('button').find((each) => each.text() === name)!;

test('the exact text, what is against it and the command are in sight, and only reading was asked for', async () => {
    answers = [json(note), json(note)];
    const view = await show(note);
    expect(view.get('pre').text()).toBe(note.proposal.says.text);
    const against = note.evidence.find((each: any) => each.side === 'against');
    expect(view.get('article').text()).toContain(against.title);
    expect(view.get('article').text()).toContain('You read it so · ' + against.reason);
    expect(view.text()).toContain('The text does not say this by itself.');
    expect(view.text()).toContain(note.step.title);
    const command = 'tldrack plan note --handoff ' + note.proposal.key;
    expect(view.get('code').text()).toBe(command);
    await button(view, 'Copy command').trigger('click');
    await flushPromises();
    expect(copied).toEqual([command]);
    expect(view.get('[role=status]').text()).toContain('Nothing was added yet');
    await button(view, 'Check again').trigger('click');
    await flushPromises();
    expect(document.activeElement).toBe(view.get('[role=status]').element);
    expect(sent.map(({ op }) => op)).toEqual(['show_note', 'show_note']);
    view.unmount();
});

test('with a note that is there, or an approval that broke, there is no command', async () => {
    answers = [json(there), json(gone), json({ ...gone, proposal: { ...gone.proposal, there: false } })];
    const landed = await show(there);
    expect(landed.text()).toContain('Step 1.1 has this note.');
    expect(landed.emitted('seen')).toEqual([[there.proposal]]);
    const also = await show(gone);
    expect(also.text()).toContain('has this note');
    const broken = await show(gone);
    expect(broken.text()).toContain('Not to be carried on.');
    for (const view of [landed, also, broken]) {
        expect(view.find('code').exists() || view.find('pre').exists()).toBe(false);
        view.unmount();
    }
});

test('a text with no step waits for NEW PLAN, and one that broke meanwhile does not go there', async () => {
    const broken = { ...fresh, proposal: { ...fresh.proposal, broken: ['goal'] } };
    answers = [json(fresh), json(broken)];
    const view = await show(fresh);
    expect(view.find('code').exists()).toBe(false);
    expect(view.get('pre').text()).toBe(fresh.proposal.says.text);
    expect(view.text()).toContain('Nothing is sent until you press there.');
    await button(view, 'Open in NEW PLAN').trigger('click');
    await flushPromises();
    expect(view.text()).toContain('the goal changed or is not active');
    expect(take_brief()).toBeNull();
    view.unmount();
});

test('a brief is taken once', () => {
    expect(leave_brief('One\nTwo')).toBe(true);
    expect([take_brief(), take_brief()]).toEqual(['One\nTwo', null]);
});

test('an answer that cannot be read offers nothing to run, and a map that is off takes the page', async () => {
    answers = [json({ ...note, evidence: [] }), json(note), json({ ok: false, code: 'off', error: 'No.' }, 503)];
    const view = await show(note);
    expect(view.find('code').exists()).toBe(false);
    await button(view, 'Try again').trigger('click');
    await flushPromises();
    expect(view.find('code').exists()).toBe(true);
    await button(view, 'Check again').trigger('click');
    await flushPromises();
    expect(view.emitted('failed')).toHaveLength(1);
    view.unmount();
});

test('the list says that the step has the note as soon as that was read', async () => {
    const list = kept_texts.exchange.find((step) => step.note === 'It holds')!.reply as any;
    const [held] = list.proposals;
    const landed = { ...note, project: list.project, proposal: { ...held, broken: ['target'], there: true } };
    answers = [json(list), json(landed)];
    const view = mount(ApprovedTexts, { props: { project: list.project.id, goals: new Map() }, attachTo: document.body });
    await flushPromises();
    expect(view.text()).toContain('Still holds.');
    await button(view, 'Add to the step…').trigger('click');
    await vi.waitFor(() => expect(view.text()).toContain('Its step has this note.'));
    expect(view.text()).not.toContain('No longer holds');
    view.unmount();
});
