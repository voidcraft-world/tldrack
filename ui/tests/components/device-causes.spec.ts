import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import DeviceCauses from '../../src/agent-rack/DeviceCauses.vue';
import type { DeviceCause, DeviceCauses as Causes } from '../../src/engine/terminal/device-readout.ts';

// Every value is invented.
const cause = (key: DeviceCause['key'], text: string, sessions: string[] = []): DeviceCause => ({
    key,
    label: key.toUpperCase(),
    text,
    title: `${key}: ${text} cores`,
    sessions: sessions.map((label) => ({ key: label, label, text: '1.0' })),
});
const browsers = cause('browsers', '4.1', ['fix-login', 'no session']);
const busy: Causes = {
    segments: [
        { key: 'browsers', pct: 41 },
        { key: 'files', pct: 14 },
    ],
    top: [browsers, cause('files', '1.4', ['no session'])],
    folded: browsers,
    title: 'CPU by cause',
};

test('open: the bar, the largest causes, and the sessions of the one pressed', async () => {
    const view = mount(DeviceCauses, { props: { causes: busy, open: true } });
    expect(view.get('.causes').attributes('title')).toBe('CPU by cause');
    expect(view.findAll('.causes__bar i').map((part) => [part.classes()[0], part.attributes('style')])).toEqual([
        ['cause--browsers', 'width: 41%;'],
        ['cause--files', 'width: 14%;'],
    ]);
    const buttons = view.findAll('button');
    expect(buttons.map((button) => button.text())).toEqual(['BROWSERS 4.1', 'FILES 1.4']);
    expect(view.find('.causes__sessions').exists()).toBe(false);

    await buttons[0].trigger('click');
    expect(buttons[0].attributes('aria-expanded')).toBe('true');
    expect(view.findAll('.causes__session').map((name) => name.text())).toEqual(['fix-login', 'no session']);
    // It stays open while its place changes, and closes when it is no longer named.
    await view.setProps({ causes: { ...busy, top: [...busy.top].reverse() } });
    expect(view.findAll('.causes__session')).toHaveLength(2);
    await view.setProps({ causes: { ...busy, top: [busy.top[1]] } });
    expect(view.find('.causes__sessions').exists()).toBe(false);

    await view.setProps({ causes: busy });
    await view.findAll('button')[0].trigger('click');
    expect(view.find('.causes__sessions').exists()).toBe(false);
});

test('folded: one line while a cause has taken over, nothing otherwise', async () => {
    const view = mount(DeviceCauses, { props: { causes: busy, open: false } });
    expect(view.get('.causes--folded').text()).toBe('BROWSERS 4.1');
    expect(view.find('button').exists()).toBe(false);
    await view.setProps({ causes: { ...busy, folded: null } });
    expect(view.find('.causes').exists()).toBe(false);
});

test('an idle machine says so', () => {
    const view = mount(DeviceCauses, { props: { causes: { segments: [], top: [], folded: null, title: 'CPU by cause' }, open: true } });
    expect(view.text()).toBe('idle');
});
