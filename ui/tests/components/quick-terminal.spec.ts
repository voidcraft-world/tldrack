import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import QuickTerminal from '../../src/agent-rack/QuickTerminal.vue';
import {
    DEFAULT_RENDER_OPTIONS, MAX_TERMINAL_FONT_SIZE, TERMINAL_FONT_STEP_PX, TERMINAL_THEME_IDS,
} from '../../src/engine/terminal/terminal-render-options.ts';

const options = { ...DEFAULT_RENDER_OPTIONS, font_size: 20 };

test('each control asks for the whole options with its own field changed, and changes nothing itself', async () => {
    const view = mount(QuickTerminal, { props: { options, embedded: true } });
    const theme = TERMINAL_THEME_IDS.find((id) => id !== options.theme)!;
    const [themes, renderers, fonts] = view.findAll('select');
    const font = fonts!.findAll('option').find((one) => one.element.value !== options.font_family)!.element.value;
    await view.get('[aria-label="Smaller font"]').trigger('click');
    await view.get('[aria-label="Larger font"]').trigger('click');
    await view.get('input').setValue('30');
    await themes!.setValue(theme);
    await renderers!.setValue('dom');
    await fonts!.setValue(font);
    expect(view.emitted('change')).toEqual([
        [{ ...options, font_size: 20 - TERMINAL_FONT_STEP_PX }],
        [{ ...options, font_size: 20 + TERMINAL_FONT_STEP_PX }],
        [{ ...options, font_size: 30 }],
        [{ ...options, theme }],
        [{ ...options, renderer: 'dom' }],
        [{ ...options, font_family: font }],
    ]);
    expect(view.get('output').text()).toBe('20px');
});

test('a font at its largest stays there, and a terminal that is not embedded has no renderer or typeface to choose', async () => {
    const view = mount(QuickTerminal, { props: { options: { ...options, font_size: MAX_TERMINAL_FONT_SIZE }, embedded: false } });
    await view.get('[aria-label="Larger font"]').trigger('click');
    expect(view.emitted('change')).toEqual([[{ ...options, font_size: MAX_TERMINAL_FONT_SIZE }]]);
    expect(view.findAll('select')).toHaveLength(1);
});
