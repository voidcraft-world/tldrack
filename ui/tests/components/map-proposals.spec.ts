import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import fixture from '../../../schemas/tests/fixtures/map-proposals.json';
import ApprovedTexts from '../../src/project-map/ApprovedTexts.vue';
import ProposalPreview from '../../src/project-map/ProposalPreview.vue';

const step_of = (note: string) => fixture.exchange.find((step) => step.note === note)! as { request: any; status: number; reply: any };
const draft = step_of('For a plan that is not there yet').reply;
const stepped = step_of('The operator\'s text, for a step of a plan').reply;
const stale = step_of('Another text than the one that was reviewed').reply;
const OURS = stepped.text.now;
const { project, goal, question } = step_of('For a plan that is not there yet').request;

let sent: any[];
let answers: Array<() => Response>;
const json = (value: unknown, status = 200) => () => Response.json(value, { status });
const refused = (code: string, status: number) => json({ ok: false, code, error: 'No.' }, status);
const looked = (text: string, more = {}) => json({ ...draft, text: { ...draft.text, now: text }, ...more });
const receipt = (act: 'approve' | 'decline') => {
    const { reply } = step_of(act === 'approve' ? 'It is approved' : 'A preview is declined, and never was approved');
    return json({ ...reply, proposal: { ...reply.proposal, target: null } });
};

beforeEach(() => {
    sent = [];
    answers = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        sent.push(JSON.parse(String(init.body)));
        return answers.shift()!();
    });
});
afterEach(() => vi.restoreAllMocks());

async function show() {
    const view = mount(ProposalPreview, { props: { project, goal, question }, attachTo: document.body });
    await flushPromises();
    return view;
}
const button = (view: Awaited<ReturnType<typeof show>>, name: string) => view.findAll('button').find((each) => each.text() === name)!;
const message = (view: Awaited<ReturnType<typeof show>>) => view.get('[role=status]').text();

test('what would travel, both sides, who else asks and the stop are in sight, and looking keeps nothing', async () => {
    answers = [json(draft)];
    const view = await show();
    expect(sent.map(({ op }) => op)).toEqual(['preview_followup']);
    expect(view.get('textarea').element.value).toBe(draft.text.draft);
    expect(view.get('[aria-label="Reviewed change"]').text()).toContain('+ Question: ' + draft.parts.question.text);
    const [against, supports, asks] = view.findAll('article');
    expect(against.text()).toContain('Against · Late on the phone');
    expect(against.text()).toContain('same session as the suggestion');
    expect(supports.text()).toContain('For · On time on another phone');
    expect(asks.text()).toContain('only on the map, not named');
    for (const words of ['1 other session did work', 'Asking again is no evidence.', 'boats-2', 'Stop when · Not specified', 'starts nothing'])
        expect(view.text()).toContain(words);
    await against.get('button').trigger('click');
    expect(view.emitted('evidence')).toEqual([[draft.case.id, 'contradicts', draft.evidence[0].ref]]);
    await button(view, 'Close').trigger('click');
    expect(view.emitted('close')).toHaveLength(1);
    expect(sent).toHaveLength(1);
    view.unmount();
});

test('only the text that was reviewed can be approved, and the same press is sent again after a lost answer', async () => {
    answers = [json(draft), looked(OURS), refused('fault', 500), receipt('approve'), looked(OURS)];
    const view = await show();
    await view.get('textarea').setValue(OURS);
    expect(button(view, 'Approve this text').attributes('disabled')).toBeDefined();
    expect(view.text()).toContain('Review the text before you approve it.');
    await button(view, 'Review text').trigger('click');
    await flushPromises();
    expect(sent[1].text).toBe(OURS);
    expect(view.get('details').text()).toContain('− Question: ' + draft.parts.question.text);
    expect(view.get('details').text()).toContain('+ ' + OURS);
    await button(view, 'Approve this text').trigger('click');
    await button(view, 'Approve this text').trigger('click');
    await flushPromises();
    expect(sent).toHaveLength(3);
    expect(message(view)).toContain('Unconfirmed');
    await button(view, 'Approve this text').trigger('click');
    await flushPromises();
    expect(sent[3]).toEqual(sent[2]);
    expect(sent[2]).toMatchObject({ op: 'approve_text', key: draft.key, text: OURS, target: null });
    expect(message(view)).toContain('Nothing was sent or started.');
    expect(document.activeElement).toBe(view.get('[role=status]').element);
    view.unmount();
});

test('what was typed stays when something changed, when the page draws this anew and until Close', async () => {
    answers = [json(draft), looked(OURS), json(stale, 409), looked(OURS), looked(OURS), json(draft)];
    const view = await show();
    await view.get('textarea').setValue(OURS);
    await button(view, 'Review text').trigger('click');
    await flushPromises();
    await button(view, 'Approve this text').trigger('click');
    await flushPromises();
    expect(message(view)).toContain('Something changed since you reviewed this');
    expect(view.get('textarea').element.value).toBe(OURS);
    await view.trigger('keydown', { key: 'Escape' });
    expect(view.emitted('close')).toBeUndefined();
    expect(message(view)).toContain('Close discards it');
    view.unmount();
    const again = await show();
    expect(again.get('textarea').element.value).toBe(OURS);
    expect(message(again)).toBe('Your unsent text is back.');
    await button(again, 'Close').trigger('click');
    again.unmount();
    const last = await show();
    expect(last.get('textarea').element.value).toBe(draft.text.draft);
    last.unmount();
});

test('a text that may not travel says why, and a lone suggestion says so', async () => {
    const alone = { independent: 0, key: null, evidence: draft.evidence.map((each: any) => (each.side === 'asks' ? each : { ...each, title: null })) };
    const blocked = { text: { ...draft.text, now: 'Read result-1b572b1c9f69', blocked: 'tracking' }, key: null };
    const away = { text: { ...draft.text, draft: null, now: null }, key: null, parts: { ...draft.parts, question: { ...draft.parts.question, blocked: 'access' } } };
    answers = [json({ ...draft, ...alone }), json({ ...draft, ...blocked }), json({ ...draft, ...away })];
    const lone = await show();
    expect(lone.text()).toContain('A suggestion is no evidence for itself.');
    expect(lone.text()).toContain('No other session measured this.');
    expect(button(lone, 'Approve this text').attributes('disabled')).toBeDefined();
    await lone.get('textarea').setValue('Read result-1b572b1c9f69');
    await button(lone, 'Review text').trigger('click');
    await flushPromises();
    expect(lone.get('[role=alert]').text()).toContain('means nothing outside this rack');
    await button(lone, 'Close').trigger('click');
    lone.unmount();
    const withheld = await show();
    expect(withheld.text()).toContain('there is no draft');
    expect(withheld.text()).toContain('Stays here: a worker may not see it now.');
    withheld.unmount();
});

test('a decline names the version that was seen, and a map that is off takes the page', async () => {
    answers = [json(draft), receipt('decline'), json(draft), refused('off', 503)];
    const view = await show();
    await button(view, 'Decline').trigger('click');
    await flushPromises();
    expect(sent[1]).toMatchObject({ op: 'decline_text', if_version: 0 });
    expect(message(view)).toContain('stay as they are');
    await view.get('textarea').setValue('Another');
    await button(view, 'Review text').trigger('click');
    await flushPromises();
    expect(view.emitted('failed')).toHaveLength(1);
    await button(view, 'Close').trigger('click');
    view.unmount();
});

test('the kept texts say whether they hold, and one is taken back at the version in sight', async () => {
    const holds = step_of('The step moved on, and a source is gone').reply;
    const taken = step_of('It is taken back').reply;
    answers = [json(holds), json(taken), json(step_of('Both are declined').reply)];
    const view = mount(ApprovedTexts, { props: { project, goals: new Map([[goal, 'Confirm quickly']]) }, attachTo: document.body });
    await flushPromises();
    expect(view.text()).toContain('Approved · version 1');
    expect(view.text()).toContain('No longer holds:');
    expect(view.text()).toContain('the plan step changed or is over');
    expect(view.get('pre').text()).toBe(OURS);
    await view.get('button').trigger('click');
    await flushPromises();
    expect(sent[1]).toMatchObject({ op: 'decline_text', if_version: 1, target: { plan: stepped.target.plan, step: '1.1' } });
    expect(view.findAll('button')).toHaveLength(0);
    expect(view.text()).toContain('Taken back.');
    view.unmount();
});
