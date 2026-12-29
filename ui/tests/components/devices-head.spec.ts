import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import DevicesHead from '../../src/agent-rack/DevicesHead.vue';
import type { DeviceIcon } from '../../src/engine/terminal/device-readout.ts';

const icon = (key: string, state: DeviceIcon['state'], kind: DeviceIcon['kind'] = 'laptop'): DeviceIcon => ({
    key,
    kind,
    state,
    title: `${key}, ${kind}: ${state}`,
});
const head = (props: object) => mount(DevicesHead, { props: { icons: [], flag: null, open: true, disabled: false, ...props } });

test('three laptops are three laptop icons, the one asleep is struck through, and the words are in the tooltip and the label', () => {
    const view = head({ icons: [icon('A', 'up'), icon('B', 'up'), icon('C', 'down')] });
    expect(view.findAll('.device-glyph--laptop')).toHaveLength(3);
    expect(view.findAll('.device-glyph__slash')).toHaveLength(1);
    expect(view.get('.device-glyph--down').attributes('title')).toBe('C, laptop: down');
    expect(view.text()).not.toContain('DEVICES');
    const button = view.get('button');
    for (const words of [button.attributes('title'), button.attributes('aria-label')]) {
        for (const part of ['DEVICES · 3', 'A, laptop: up', 'C, laptop: down', 'stops sampling']) expect(words).toContain(part);
    }
});

test('each kind has its own drawing, and only a device that needs a look wears the dot', () => {
    const kinds = ['laptop', 'desktop', 'cloud', 'unknown'] as const;
    const view = head({ icons: kinds.map((kind) => icon(kind, kind === 'cloud' ? 'attention' : 'up', kind)) });
    expect(new Set(view.findAll('.device-glyph svg').map((svg) => svg.html())).size).toBe(4);
    expect(view.findAll('.device-glyph__dot')).toHaveLength(1);
    expect(view.find('.device-glyph--cloud .device-glyph__dot').exists()).toBe(true);
});

test('with nothing read yet the word stands in, the alarm shows, and a press toggles', async () => {
    const view = head({ open: false, flag: { text: 'DISK 97% · A', title: 'A: disk', bad: true } });
    expect(view.text()).toContain('DEVICES');
    expect(view.get('.devices-head__flag--bad').text()).toBe('DISK 97% · A');
    expect(view.get('button').attributes('aria-expanded')).toBe('false');
    await view.get('button').trigger('click');
    expect(view.emitted('toggle')).toHaveLength(1);
    await view.setProps({ disabled: true });
    expect(view.get('button').attributes('disabled')).toBeDefined();
});
