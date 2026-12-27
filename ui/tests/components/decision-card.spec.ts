import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import LeadDecisionsCard from '../../src/agent-rack/LeadDecisionsCard.vue';
import { read_drafts } from '../../src/agent-rack/answer-drafts.ts';
import ExpandableText from '../../src/agent-rack/ExpandableText.vue';
import type { LeadRun, Decision } from '../../src/agent-rack/lead-client.ts';

const run: LeadRun = {
    id: 'R3',
    title: 'Preferences',
    state: 'open',
    lead_session: 'owner',
    lead_live: true,
    profile: null,
    plan_path: null,
    created_at: 50,
    steps: [],
    decisions: [],
};
const decision: Decision = {
    key: 'd1',
    source: 'lead',
    session: 'owner',
    run_id: run.id,
    title: 'Storage?',
    detail: 'Choose storage',
    options: null,
    opened_at: 50,
    defer_until: null,
    deferred: false,
    blocking: false,
    assumption: 'Local',
    state: 'open',
    steps: [],
};

test('switching decisions cancels the previous confirmation and sends only the selected option', async () => {
    const choice = { ...decision, key: 'd2', blocking: true, options: ['A', 'B'] };
    const view = mount(LeadDecisionsCard, { props: { run, decisions: [decision, choice], frozen: false } });
    const keep = view.get('.lead__acts button');
    await keep.trigger('click');
    expect(keep.text()).toBe('KEEP?');
    const [first, second] = view.findAll('.lead__btn--option');
    const confirm = view.get('.lead__confirm');
    expect(confirm.attributes('disabled')).toBeDefined();
    expect(first.attributes('aria-label')).toBe('1. A');
    await first.trigger('click');
    expect(keep.text()).toBe('KEEP');
    expect(first.attributes('aria-pressed')).toBe('true');
    await second.trigger('click');
    await second.trigger('click');
    expect(first.attributes('aria-pressed')).toBe('false');
    expect(second.attributes('aria-pressed')).toBe('true');
    expect(confirm.text()).toBe('Confirm #2');
    expect(view.emitted('decide')).toBeUndefined();
    await confirm.trigger('click');
    expect(confirm.attributes('disabled')).toBeDefined();
    expect(view.emitted('decide')).toEqual([[{ verb: 'answer', key: 'd2', kind: 'option', answer: 'B' }]]);
});

test('a non-blocking choice offers KEEP and sends the original option unchanged', async () => {
    const option = 'Enable search for 10% of active accounts';
    const choice = { ...decision, options: ['Internal only', option] };
    const view = mount(LeadDecisionsCard, { props: { run, decisions: [choice], frozen: false } });
    const rows = view.findAll('.lead__btn--option');
    const confirm = view.get('.lead__confirm');
    expect(view.get('.lead__legend').text()).toContain('3 answers');
    expect(view.get('.lead__option').text()).toContain('Keep the current assumption');
    await rows[0].trigger('click');
    await confirm.trigger('click');
    expect(view.emitted('decide')?.[0]).toEqual([{ verb: 'answer', key: decision.key, kind: 'keep' }]);
    await rows[2].trigger('click');
    await confirm.trigger('click');
    expect(view.emitted('decide')?.[1]).toEqual([{ verb: 'answer', key: decision.key, kind: 'option', answer: option }]);
});

test('an unchanged poll retains the pick, but replacement, hiding, deferral and freezing clear it', async () => {
    const choice = { ...decision, blocking: true, options: ['A', 'B'] };
    const view = mount(LeadDecisionsCard, { props: { run, decisions: [choice], frozen: false } });
    const pick = () => view.get('.lead__btn--option').trigger('click');
    const disabled = () => view.get('.lead__confirm').attributes('disabled') !== undefined;
    await pick();
    await view.setProps({ decisions: [{ ...choice, options: [...choice.options] }] });
    expect(disabled()).toBe(false);
    await view.setProps({ decisions: [{ ...choice, options: ['B', 'A'] }] });
    expect(disabled()).toBe(true);
    await pick();
    await view.setProps({ decisions: [] });
    await view.setProps({ decisions: [choice] });
    expect(disabled()).toBe(true);
    await pick();
    await view.get('.lead__acts .lead__btn--quiet').trigger('click');
    expect(disabled()).toBe(true);
    await pick();
    expect(view.find('.lead__defer').exists()).toBe(false);
    await view.setProps({ frozen: true });
    expect(disabled()).toBe(true);
    await view.setProps({ frozen: false });
    expect(disabled()).toBe(true);
    expect(view.emitted('decide')).toBeUndefined();
});

test('empty and frozen answers are blocked, text is trimmed and defer is a separate action', async () => {
    const view = mount(LeadDecisionsCard, { props: { run, decisions: [decision], frozen: false } });
    await view.get('[title="Answer in your own words"]').trigger('click');
    const form = view.get('form');
    await form.trigger('submit');
    await form.get('input').setValue('  Use files  ');
    await view.setProps({ frozen: true });
    await form.trigger('submit');
    expect(view.emitted('decide')).toBeUndefined();
    await view.setProps({ frozen: false });
    await form.trigger('submit');
    expect(view.emitted('decide')).toEqual([[{ verb: 'answer', key: 'd1', kind: 'text', answer: 'Use files' }]]);
    await view.get('.lead__acts .lead__btn--quiet').trigger('click');
    await view.get('.lead__defer button').trigger('click');
    expect(view.emitted('decide')?.at(-1)?.[0]).toMatchObject({ verb: 'defer', key: 'd1' });
});

test('an unsent answer survives an unmount, another ANSWER and a refused send, and goes with its decision', async () => {
    const other = { ...decision, key: 'd2', title: 'Name?' };
    const both = { run: { ...run, decisions: [decision, other] }, decisions: [decision, other], frozen: false };
    const field = (view: ReturnType<typeof mount>) => view.get<HTMLInputElement>('.lead__answer input');
    const answers = (view: ReturnType<typeof mount>) => view.findAll('.lead__acts [aria-expanded]:not(.lead__btn--quiet)');

    const first = mount(LeadDecisionsCard, { props: both });
    await answers(first)[0].trigger('click');
    await field(first).setValue('Use files');
    await answers(first)[1].trigger('click');
    expect(field(first).element.value).toBe('');
    expect(answers(first).map((button) => button.text())).toEqual(['ANSWER · DRAFT', 'ANSWER']);
    await field(first).setValue('Call it ledger');
    first.unmount();

    const back = mount(LeadDecisionsCard, { props: both });
    expect(field(back).attributes('aria-label')).toBe('Your answer: Name?');
    expect(field(back).element.value).toBe('Call it ledger');
    await answers(back)[0].trigger('click');
    expect(field(back).element.value).toBe('Use files');
    await back.get('form').trigger('submit');
    expect(back.emitted('decide')).toHaveLength(1);
    await answers(back)[0].trigger('click');
    expect(field(back).element.value).toBe('Use files');

    await back.setProps({ run: { ...run, decisions: [other] }, decisions: [other] });
    expect(back.find('.lead__answer').exists()).toBe(false);
    expect(Object.keys(read_drafts())).toEqual(['d2']);
    await answers(back)[0].trigger('click');
    await field(back).setValue('  ');
    expect(read_drafts()).toEqual({});
});

test('long detail can be expanded and newly received text starts collapsed', async () => {
    const view = mount(ExpandableText, { attachTo: document.body, props: { lines: 2, text: 'First' } });
    const body = view.get<HTMLElement>('p').element;
    body.style.fontSize = '10px';
    Object.defineProperty(body, 'scrollHeight', { value: 90 });
    await view.setProps({ text: 'Updated' });
    expect(view.get('button').attributes('aria-expanded')).toBe('false');
    await view.get('button').trigger('click');
    expect(view.get('button').attributes('aria-expanded')).toBe('true');
    await view.setProps({ text: 'Another update' });
    expect(view.get('button').attributes('aria-expanded')).toBe('false');
    await view.setProps({ lines: 0 });
    expect(view.find('button').exists()).toBe(false);
});

test('the canvas and pop-out break inline lists into lines without changing ordinary prose', async () => {
    const question = {
        ...decision, title: 'Which? (1) Files (2) Database',
        detail: 'Options: (1) Files at v1.2 (2) Database (3) Other\nSee note (7) for costs.',
        assumption: 'Local • One copy • No sync',
    };
    const view = mount(LeadDecisionsCard, { props: { run, decisions: [question], frozen: false } });
    const items = (selector: string) => view.get(selector).findAll('[role=listitem]').map((item) => item.text());
    expect(items('.lead__title')).toEqual(['(1) Files', '(2) Database']);
    expect(items('.lead__stance')).toEqual(['• One copy', '• No sync']);
    const detail = ['(1) Files at v1.2', '(2) Database', '(3) Other\nSee note (7) for costs.'];
    expect(items('.xt__body')).toEqual(detail);
    expect(view.get('.xt__body').text()).toBe(question.detail);
    await view.setProps({ reader: true });
    expect(items('.xt__body')).toEqual(detail);
    await view.setProps({ decisions: [{ ...question, detail: '1) <b>Now</b> 2) Later' }] });
    expect(items('.xt__body')).toEqual(['1) <b>Now</b>', '2) Later']);
    expect(view.find('.xt__body b').exists()).toBe(false);
    await view.setProps({ decisions: [{ ...question, detail: 'See (1) above and section 2.4.' }] });
    expect(view.get('.xt__body').text()).toBe('See (1) above and section 2.4.');
    expect(items('.xt__body')).toEqual([]);
});

test('paths in both views preserve prose, list punctuation and the exact answer options', async () => {
    const question = {
        ...decision,
        title: 'Keep README.md?',
        detail: 'Check (1) `docs/Design notes.md` (2) /tmp/check.log:22:5, then (./src/app.ts).',
        assumption: 'See ~/Downloads/proof.png',
        options: ['Use src/data.json', 'Other'],
    };
    const view = mount(LeadDecisionsCard, { props: { run, decisions: [question], frozen: false } });
    const paths = ['README.md', '~/Downloads/proof.png', 'docs/Design notes.md', '/tmp/check.log', './src/app.ts', 'src/data.json'];
    for (const reader of [false, true]) {
        await view.setProps({ reader });
        expect(view.findAll('.decision-path').map((link) => link.text())).toEqual(paths);
        expect(view.get('.xt__body').text()).toBe(question.detail);
        expect(view.find('button button').exists()).toBe(false);
    }
    for (const link of view.findAll('.decision-path')) await link.trigger('click');
    expect(view.emitted('decide')).toEqual(paths.map((path) => [{ verb: 'reveal', key: 'd1', path }]));
    expect(view.get('.lead__confirm').attributes('disabled')).toBeDefined();
    await view.findAll('.lead__btn--option')[1].trigger('click');
    await view.get('.lead__confirm').trigger('click');
    expect(view.emitted('decide')?.at(-1)).toEqual([{ verb: 'answer', key: 'd1', kind: 'option', answer: question.options[0] }]);
    await view.setProps({ frozen: true });
    expect(view.get('.decision-path').attributes('disabled')).toBeDefined();
});

test('prose, URLs, traversal and markup stay inert', () => {
    const detail = 'See https://example.org/src/app.ts or file:///tmp/data.txt and/or feat/a, v1.2, ../x.txt, <b>hello</b>.';
    const view = mount(LeadDecisionsCard, { props: { run, decisions: [{ ...decision, detail }], frozen: false } });
    expect(view.find('.decision-path').exists()).toBe(false);
    expect(view.get('.xt__body').text()).toBe(detail);
});
