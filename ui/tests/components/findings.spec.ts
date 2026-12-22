import { readFileSync } from 'node:fs';
import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import type { FindingDetailReply, FindingPageReply, FindingRecord } from '@tldrack/schemas/findings.ts';
import FindingsBar from '../../src/agent-rack/FindingsBar.vue';
import SharedMemoryBar from '../../src/agent-rack/SharedMemoryBar.vue';
import type { FindingsCount, FindingsDetail, FindingsList, FindingsOutcome, FindingsView } from '../../src/agent-rack/findings-client.ts';
import type { MemoryView } from '../../src/agent-rack/shared-memory-client.ts';

// The schemas' own exchange: two sessions, their findings, and one with a whole history.
const { steps } = JSON.parse(readFileSync('../schemas/tests/fixtures/findings-exchange.json', 'utf8')) as {
    steps: { read?: string; reply: unknown }[];
};
const read = <T>(query: string): T => steps.find((step) => step.read === query)!.reply as T;
const { findings } = read<FindingPageReply>('limit=2');
const { finding, history } = read<FindingDetailReply>('id=f-000000000001');
const one: FindingRecord = { ...finding!, state: 'open' };
const lineage = one.source.lineage;

const ready = (open: number, deferred = 0): FindingsCount => ({ status: 'ready', counts: { open, deferred, resolved: 0, dismissed: 0 } });
const folded: FindingsView = { count: ready(2, 1), list: null, outcome: null };
const base_list: FindingsList = { state: 'open', status: 'ready', findings, more: false, more_loading: false, detail: null };
const listed = (more: Partial<FindingsList> = {}): FindingsView => ({ ...folded, list: { ...base_list, ...more } });
const base_detail: FindingsDetail = { id: one.id, status: 'ready', finding: one, history, more: false, more_loading: false };
const reading = (more: Partial<FindingsDetail> = {}, outcome: FindingsOutcome | null = null): FindingsView => ({
    ...listed({ detail: { ...base_detail, ...more } }),
    outcome,
});
const bar = (view: FindingsView, sources = {}) =>
    mount(FindingsBar, { props: { findings: view, sources }, attachTo: document.body });
const press = (view: ReturnType<typeof bar>, text: string) =>
    view.findAll('button').find((button) => button.text().toLowerCase() === text.toLowerCase())!.trigger('click');
const settle = () => new Promise((resolve) => setTimeout(resolve));

test('folded, it draws the counts apart and no text; a count it does not have is never a number', async () => {
    const view = bar(folded);
    expect(view.get('.findings__head').text()).toContain('2 open · 1 deferred');
    expect(view.text()).not.toContain(findings[0]!.description);
    await view.get('.findings__head').trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'open', state: 'open' }]]);
    for (const count of [{ status: 'loading' }, { status: 'missing' }, { status: 'failed', error: 'Offline' }] as FindingsCount[]) {
        await view.setProps({ findings: { ...folded, count } });
        expect(view.get('.findings__head').text()).not.toMatch(/\d/);
    }
    await view.setProps({ findings: { ...folded, count: ready(0) } });
    expect(view.get('.findings__head').text()).toContain('0 open');
    await view.setProps({ disabled: true });
    expect(view.get('.findings__head').attributes('disabled')).toBeDefined();
});

test('finished work reads 4 of 4 with its two findings beside it, live or closed', async () => {
    const progress = { done: 4, total: 4, current: null, title: 'Rename' };
    const view = bar(listed({ lineage, state: undefined, progress, lineage_count: ready(2) }));
    expect(view.get('.findings__summary').text()).toBe('4 of 4 done · 2 findings open');
    await view.setProps({ findings: listed({ lineage, state: undefined, lineage_count: { status: 'failed', error: 'Offline' } }) });
    expect(view.get('.findings__summary').text()).toBe('checklist unknown · findings count unavailable');
    await press(view, 'every session');
    expect(view.emitted('act')).toEqual([[{ do: 'open', lineage: undefined, state: 'open' }]]);
});

test('each state has its own list; empty, missing and failed say which they are, and older pages are asked for', async () => {
    const view = bar(listed({ findings: [], more: true }));
    expect(view.text()).toContain('No open findings.');
    const tabs = view.findAll('.findings__tab');
    expect(tabs.map((tab) => tab.text())).toEqual(['open · 2', 'deferred · 1', 'resolved · 0', 'dismissed · 0', 'all']);
    await tabs[1]!.trigger('click');
    await press(view, 'more');
    expect(view.emitted('act')).toEqual([[{ do: 'open', lineage: undefined, state: 'deferred' }], [{ do: 'more' }]]);
    await view.setProps({ findings: listed({ status: 'missing', findings: [] }) });
    expect(view.text()).toContain('no findings route');
    expect(view.text()).not.toContain('No open findings');
    await view.setProps({ findings: listed({ status: 'failed', error: 'Offline' }) });
    expect(view.get('[role=status]').text()).toContain('Offline');
    expect(view.findAll('.findings__row')).toHaveLength(findings.length);
    await view.setProps({ findings: listed({ status: 'loading', findings: [] }) });
    expect(view.text()).toContain('reading…');
});

test('a source selects the row of its lineage, never a namesake', async () => {
    const mine = findings[0]!.source;
    const view = bar(listed({ findings: [findings[0]!] }), { 'c0c0c0c0-0000-4000-8000-00000000000c': { session: 's9', label: mine.label } });
    expect(view.find('.findings__source').exists()).toBe(false);
    expect(view.get('.findings__row').text()).toContain(`${mine.label} (closed)`);
    await view.setProps({ sources: { [mine.lineage]: { session: 's2', label: 'Renamed since' } } });
    await view.get('.findings__source').trigger('click');
    expect(view.emitted('select')).toEqual([['s2']]);
});

test('markup in any text, a label included, stays text', () => {
    const hostile = '<img src=x onerror="alert(1)"><b>bold</b>';
    const bad: FindingRecord = {
        ...one,
        description: hostile,
        impact: hostile,
        next_check: hostile,
        evidence: [{ text: hostile }],
        source: { ...one.source, label: hostile },
        author: { ...one.author, name: hostile },
    };
    const view = bar(reading({ finding: bad, history: [{ kind: 'decided', rev: 2, at: 1, actor: { kind: 'operator' }, decision: 'defer', from: 'open', to: 'deferred', reason: hostile }] }));
    expect(view.find('img, b').exists()).toBe(false);
    expect(view.text().split(hostile).length - 1).toBe(7);
    const rows = bar(listed({ findings: [bad] }));
    expect(rows.find('img, b').exists()).toBe(false);
});

test('one finding is read whole with who did what and why, and focus follows in and back out', async () => {
    const view = bar(listed({ findings: [one] }));
    await view.get('.findings__open').trigger('click');
    expect(view.emitted('act')).toEqual([[{ do: 'read', id: one.id }]]);
    await view.setProps({ findings: reading({ more: true }) });
    await settle();
    expect(document.activeElement?.className).toContain('findings__title');
    expect(view.get('.findings__detail').text()).toContain(one.description);
    expect(view.findAll('.findings__history li')).toHaveLength(history.length);
    for (const entry of history) if (entry.kind === 'decided') expect(view.get('.findings__history').text()).toContain(entry.reason);
    expect(view.get('.findings__history').text()).toContain('operator');
    await press(view, 'older history');
    await press(view, 'its findings');
    await press(view, '← list');
    expect(view.emitted('act')!.slice(1)).toEqual([
        [{ do: 'more_history' }],
        [{ do: 'open', lineage, state: undefined }],
        [{ do: 'unread' }],
    ]);
    await view.setProps({ findings: listed({ findings: [one] }) });
    await settle();
    expect((document.activeElement as HTMLElement).dataset.finding).toBe(one.id);
    // A poll that brings another reading moves no focus.
    await view.setProps({ findings: reading() });
    await settle();
    expect(document.activeElement?.className ?? '').not.toContain('findings__title');
    await view.setProps({ findings: reading({ status: 'gone', finding: null, history: [] }) });
    expect(view.text()).toContain('not in the store');
    await view.setProps({ findings: reading({ status: 'failed', error: 'Offline', finding: null, history: [] }) });
    expect(view.text()).toContain('Offline');
});

test('a decision takes an explicit press and a reason, and is sent at the rev that was read', async () => {
    const view = bar(reading());
    const offered = () => view.findAll('[data-act]').map((button) => button.attributes('data-act'));
    expect(offered()).toEqual(['defer', 'resolve', 'dismiss', 'link']);
    await view.get('[data-act=resolve]').trigger('click');
    await settle();
    expect(document.activeElement?.tagName).toBe('TEXTAREA');
    await view.get('form').trigger('submit');
    expect(view.get('[role=alert]').text()).toContain('reason');
    expect(view.emitted('act')).toEqual([[{ do: 'clear' }]]);
    await view.get('textarea').setValue(' Fixed in the export. ');
    await view.get('form').trigger('submit');
    const action = { action: 'resolve', id: one.id, if_rev: one.rev, reason: 'Fixed in the export.' };
    expect(view.emitted('act')!.at(-1)).toEqual([{ do: 'send', action }]);

    const head = { action: 'resolve', target: one.id, rev: one.rev } as const;
    await view.setProps({ findings: reading({}, { ...head, status: 'sending' }) });
    await view.get('form').trigger('submit');
    expect(view.emitted('act')).toHaveLength(2);
    const resolved: FindingRecord = { ...one, state: 'resolved', rev: one.rev + 1 };
    await view.setProps({ findings: reading({ finding: resolved }, { ...head, status: 'done', id: one.id, state: 'resolved' }) });
    await settle();
    expect(view.find('form').exists()).toBe(false);
    expect(document.activeElement?.textContent).toContain('Recorded: Resolved');
    expect(offered()).toEqual(['reopen', 'link']);
    // The outcome stays in every payload after it: it must not close the next form.
    await view.get('[data-act=reopen]').trigger('click');
    await view.setProps({ findings: reading({ finding: resolved }, { ...head, status: 'done', id: one.id, state: 'resolved' }) });
    expect(view.find('form').exists()).toBe(true);
    await view.get('form').trigger('keydown', { key: 'Escape' });
    await settle();
    expect((document.activeElement as HTMLElement).dataset.act).toBe('reopen');
});

test('a finding that moved stops the form until the new rev is read; no answer keeps what was written', async () => {
    const view = bar(reading());
    await view.get('[data-act=dismiss]').trigger('click');
    await view.get('textarea').setValue('Not a bug.');
    const head = { action: 'dismiss', target: one.id, rev: one.rev } as const;
    await view.setProps({ findings: reading({}, { ...head, status: 'unknown', error: 'no answer: it may have been recorded' }) });
    expect(view.get('.findings__said').text()).toContain('Not confirmed');
    expect(view.get('textarea').element.value).toBe('Not a bug.');

    const current: FindingRecord = { ...one, state: 'deferred', rev: one.rev + 1 };
    await view.setProps({ findings: reading({ finding: current }, { ...head, status: 'finding_conflict', error: 'it moved', current }) });
    expect(view.get('form').text()).toContain(`now Deferred at rev ${current.rev}`);
    const before = view.emitted('act')!.length;
    await view.get('form').trigger('submit');
    expect(view.emitted('act')).toHaveLength(before);
    await press(view, `i read rev ${current.rev}`);
    await view.get('form').trigger('submit');
    expect(view.emitted('act')!.at(-1)).toEqual([
        { do: 'send', action: { action: 'dismiss', id: one.id, if_rev: current.rev, reason: 'Not a bug.' } },
    ]);
    // Resolved elsewhere: the decision being written no longer applies.
    await view.setProps({ findings: reading({ finding: { ...one, state: 'resolved', rev: current.rev } }) });
    expect(view.get('form').text()).toContain('does not apply');
    expect(view.get('form [type=submit]').attributes('disabled')).toBeDefined();
});

test('a proposed fix is linked without a decision, and only an https link is one to open', async () => {
    const view = bar(reading());
    await view.get('[data-act=link]').trigger('click');
    await view.get('input').setValue('javascript:alert(1)');
    await view.get('form').trigger('submit');
    expect(view.get('[role=alert]').text()).toContain('https://');
    const ref = 'https://example.com/pull/7';
    await view.get('input').setValue(ref);
    await view.get('form').trigger('submit');
    expect(view.emitted('act')!.at(-1)).toEqual([
        { do: 'send', action: { action: 'link', id: one.id, if_rev: one.rev, link: { kind: 'fix', ref } } },
    ]);
    const linked = (link: string) => ({ kind: 'linked', rev: 2, at: 1, actor: { kind: 'operator' }, link: { kind: 'fix', ref: link } }) as const;
    await view.setProps({ findings: reading({ history: [linked(ref)] }) });
    expect(view.get('.findings__history a').attributes()).toMatchObject({ href: ref, rel: 'noopener noreferrer' });
    await view.setProps({ findings: reading({ history: [linked('a'.repeat(40))] }) });
    expect(view.find('.findings__history a').exists()).toBe(false);
});

test('an opened observation is promoted at the rev on screen, and each outcome is said on its row', async () => {
    const key = 'observations/demo';
    const row = { key, label: 'demo', rev: 3, author: 'one', updated_at: 10, preview: 'p', text: 'text' };
    const memory: MemoryView = { open: true, listing: 'all', status: 'ready', rows: [row, { ...row, key: 'claims/x' }], more: false, more_loading: false };
    const view = mount(SharedMemoryBar, { props: { memory } });
    for (const summary of view.findAll('.memory__summary')) await summary.trigger('click');
    expect(view.find('.memory__promote').exists()).toBe(false);
    await view.setProps({ findings: { ...folded, count: { status: 'missing' } } });
    expect(view.find('.memory__promote').exists()).toBe(false);
    await view.setProps({ findings: folded });
    expect(view.findAll('.memory__promote')).toHaveLength(1);
    await view.get('.memory__promote button').trigger('click');
    expect(view.emitted('promote')).toEqual([[key, 3]]);
    const head = { action: 'promote', target: key, rev: 3 } as const;
    const current = { scope: 'rack', key, value: 'text', rev: 4, author: { lineage, name: 'one' }, updated_at: 11 } as const;
    const outcomes: [FindingsOutcome, string][] = [
        [{ ...head, status: 'sending' }, 'Sending'],
        [{ ...head, status: 'note_conflict', error: 'moved', current }, 'now r4'],
        [{ ...head, status: 'note_conflict', error: 'moved', current: null }, 'removed'],
        [{ ...head, status: 'unknown', error: 'no answer' }, 'Not confirmed'],
        [{ ...head, status: 'refused', error: 'the store is full' }, 'the store is full'],
        [{ ...head, status: 'done', id: one.id, state: 'open' }, 'kept as a finding'],
    ];
    for (const [outcome, text] of outcomes) {
        await view.setProps({ findings: { ...folded, outcome } });
        expect(view.get('.memory__promote [role=status]').text()).toContain(text);
    }
    await view.findAll('.memory__promote button')[1]!.trigger('click');
    expect(view.emitted('show_finding')).toEqual([[one.id]]);
});
