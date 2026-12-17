import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import LeadDecisionsCard from '../../src/agent-rack/LeadDecisionsCard.vue';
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
    await first.trigger('click');
    expect(keep.text()).toBe('KEEP');
    await second.trigger('click');
    expect(view.emitted('decide')).toBeUndefined();
    await second.trigger('click');
    expect(view.emitted('decide')).toEqual([[{ verb: 'answer', key: 'd2', kind: 'option', answer: 'B' }]]);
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
