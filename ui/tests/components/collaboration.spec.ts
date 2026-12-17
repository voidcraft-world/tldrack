import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import MissionBar from '../../src/agent-rack/MissionBar.vue';
import SharedMemoryBar from '../../src/agent-rack/SharedMemoryBar.vue';
import type { MemoryView } from '../../src/agent-rack/shared-memory-client.ts';

const sessions = [
    { session: 'one', label: 'First' },
    { session: 'two', label: 'Second' },
];
const member = { session: 'one', role: 'backend', touching: ['adapter'], hears: false };
const mission = {
    id: 'm1',
    title: 'Review',
    brief: '',
    created_by: 'one',
    created_at: 1,
    closed_at: null,
    members: [member],
    notes: [],
    note_count: 0,
};

test('mission actions only include the selected sessions and a close needs a second press', async () => {
    const view = mount(MissionBar, { props: { missions: [mission], sessions, focused: 'two' } });
    await view.get('.missions__new').trigger('click');
    await view.get('[name=title]').setValue('  New work ');
    await view.get('form').trigger('submit');
    expect(view.emitted('act')).toEqual([[{ op: 'create', title: 'New work', sessions: ['two'] }]]);
    expect(view.get('select').text()).toContain('Second');
    expect(view.get('select').text()).not.toContain('First');
    await view.get('select').setValue('two');
    expect(view.emitted('act')?.at(-1)).toEqual([{ op: 'assign', mission: 'm1', session: 'two' }]);
    expect(view.get('select').element.value).toBe('');
    await view.get('.missions__remove').trigger('click');
    expect(view.emitted('act')?.at(-1)).toEqual([{ op: 'assign', mission: null, session: 'one' }]);
    const close = view.get('.mission__close');
    await close.trigger('click');
    expect(close.text()).toBe('Close mission?');
    await close.trigger('blur');
    await close.trigger('click');
    expect(view.emitted('act')).toHaveLength(3);
    await close.trigger('click');
    expect(view.emitted('act')?.at(-1)).toEqual([{ op: 'close', mission: 'm1' }]);
});

test('incoming snapshots preserve in-progress role edits, empty notes are ignored', async () => {
    const view = mount(MissionBar, { props: { missions: [mission], sessions, focused: null } });
    const role = view.get<HTMLInputElement>('.mission__member input');
    await role.trigger('focus');
    role.element.value = '  UI  ';
    await role.trigger('input');
    await view.setProps({ missions: [{ ...mission, members: [{ ...member, role: 'docs' }] }] });
    expect(role.element.value).toBe('  UI  ');
    await role.trigger('change');
    await role.trigger('blur');
    expect(view.emitted('act')).toEqual([[{ op: 'role', session: 'one', role: 'UI' }]]);
    const note = view.get<HTMLInputElement>('[name=note]');
    await note.setValue('  ');
    await view.get('form').trigger('submit');
    expect(view.emitted('act')).toHaveLength(1);
    await note.setValue('  Ready ');
    await view.get('form').trigger('submit');
    expect(note.element.value).toBe('');
    expect(view.emitted('act')?.at(-1)).toEqual([{ op: 'note', mission: 'm1', text: 'Ready' }]);
});

test('memory keeps a key open through revisions, escapes the value and resets on listing change', async () => {
    const row = {
        key: 'observations/demo',
        label: 'demo',
        rev: 1,
        author: 'one',
        updated_at: 10,
        preview: 'preview',
        text: '<b>value</b>',
    };
    const memory: MemoryView = { open: true, listing: 'observations', status: 'ready', rows: [row], more: true, more_loading: false };
    const view = mount(SharedMemoryBar, { props: { memory } });
    expect(view.get('.memory__preview').text()).toBe('preview');
    await view.get('.memory__summary').trigger('click');
    expect(view.get('pre').text()).toBe(row.text);
    expect(view.find('b').exists()).toBe(false);
    await view.setProps({ memory: { ...memory, rows: [{ ...row, rev: 2, text: 'Changed' }] } });
    expect(view.get('pre').text()).toBe('Changed');
    await view.setProps({ memory: { ...memory, listing: 'all' } });
    expect(view.find('pre').exists()).toBe(false);
    await view.setProps({ memory: { ...memory, rows: [], status: 'failed', error: 'Offline' } });
    expect(view.get('[role=status]').text()).toContain('Offline');
});
