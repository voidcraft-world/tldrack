import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import FuiDisclosure from '../../src/laya-review/FuiDisclosure.vue';
import LayaUndoButton from '../../src/laya-review/LayaUndoButton.vue';
import SettingChoice from '../../src/settings/SettingChoice.vue';
import SettingSwitch from '../../src/settings/SettingSwitch.vue';

test('the switch asks for the new value and waits for confirmation before displaying it', async () => {
    const view = mount(SettingSwitch, { props: { on: false, label: 'Show stats', describedby: 'hint' } });
    const input = view.get('input');
    expect(input.attributes()).toMatchObject({ role: 'switch', 'aria-label': 'Show stats', 'aria-describedby': 'hint' });
    await input.setValue(true);
    expect(view.emitted('set')).toEqual([[true]]);
    expect(input.element.checked).toBe(false);
    expect(view.text()).toBe('OFF');
    await view.setProps({ on: true });
    expect(input.element.checked).toBe(true);
    expect(view.text()).toBe('ON');
    await input.setValue(false);
    expect(view.emitted('set')).toEqual([[true], [false]]);
    expect(input.element.checked).toBe(true);
});

test('a refused radio choice preserves the previous selection across the entire group', async () => {
    const view = mount(SettingChoice, {
        props: {
            label: 'Density',
            name: 'density',
            value: 'compact',
            options: [
                { value: 'compact', label: 'Compact' },
                { value: 'comfortable', label: 'Comfortable' },
            ],
        },
    });
    const selection = () =>
        view
            .findAll('input')
            .filter((radio) => radio.element.checked)
            .map((radio) => radio.element.value);
    expect(view.get('legend').text()).toBe('Density');
    await view.get('input[value="comfortable"]').setValue();
    expect(view.emitted('set')).toEqual([['comfortable']]);
    expect(selection()).toEqual(['compact']);
    await view.setProps({ value: 'comfortable' });
    expect(selection()).toEqual(['comfortable']);
});

test('disclosure state is exposed both to assistive technology and the parent', async () => {
    const view = mount(FuiDisclosure, { slots: { default: 'Conversation' } });
    const button = view.get('button');
    expect(button.text()).toContain('Conversation');
    expect(button.attributes('aria-expanded')).toBe('false');
    await button.trigger('click');
    expect(button.attributes('aria-expanded')).toBe('true');
    await button.trigger('click');
    expect(view.emitted('update:modelValue')).toEqual([[true], [false]]);
});

test('undo only requests an action while enabled', async () => {
    const view = mount(LayaUndoButton, { props: { title: 'Undo grade', disabled: true } });
    const button = view.get('button');
    expect(button.attributes('title')).toBe('Undo grade');
    button.element.click();
    expect(view.emitted('undo')).toBeUndefined();
    await view.setProps({ disabled: false });
    button.element.click();
    expect(view.emitted('undo')).toEqual([[]]);
});
