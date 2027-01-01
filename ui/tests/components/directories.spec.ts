import { flushPromises, mount } from '@vue/test-utils';
import { expect, test, vi } from 'vitest';
import LaunchDirectorySettings from '../../src/agent-rack/LaunchDirectorySettings.vue';

const first = { label: 'Adapter', path: '/work/adapter' };
const second = { label: 'Docs', path: '/work/docs' };
const state = { directories: [first, second], default_path: first.path, bridge_path: '/work' };
const view = { state, saving: false, error: null, saved: false };

function editor() {
    return mount(LaunchDirectorySettings, { props: { view, disabled: false } });
}

test('directory changes keep the previous default and await a successful save', async () => {
    const card = editor();
    await card.get('input[type=search]').setValue('  DOCS ');
    expect(card.findAll('.dir-row')).toHaveLength(1);
    await card.get('button.dir-add').trigger('click');
    const [label, path] = card.findAll<HTMLInputElement>('form input');
    await label.setValue('  Workspace  ');
    await path.setValue('relative');
    await card.get('form').trigger('submit');
    expect(card.get('[role=alert]').text()).toContain('absolute path');
    await path.setValue(first.path);
    await card.get('form').trigger('submit');
    expect(card.get('[role=alert]').text()).toContain('already has a shortcut');
    expect(card.emitted('save')).toBeUndefined();
    await path.setValue('  /work/new  ');
    await card.get('form').trigger('submit');
    const directories = [first, second, { label: 'Workspace', path: '/work/new' }];
    expect(card.emitted('save')).toEqual([[JSON.stringify({ directories, default_path: first.path })]]);
    await card.setProps({ view: { ...view, saving: true } });
    expect(card.get('button[type=submit]').attributes('disabled')).toBeDefined();
    await card.setProps({ view: { ...view, error: 'Bridge down' } });
    expect(card.get('[role=alert]').text()).toBe('Bridge down');
    expect(path.element.value.trim()).toBe('/work/new');
    await card.get('form').trigger('submit');
    await card.setProps({ view: { ...view, state: { ...state, directories }, saved: true } });
    expect(card.find('form').exists()).toBe(false);
    expect(card.get('[role=status]').text()).toBe('Saved');
    expect(card.findAll('.dir-row')).toHaveLength(3);
});

test('a directory that became the default elsewhere cannot be removed from an open editor', async () => {
    const card = editor();
    expect(card.get('[aria-label="Remove Adapter"]').attributes('disabled')).toBeDefined();
    await card.get('[aria-label="Remove Docs"]').trigger('click');
    await card.setProps({ view: { ...view, state: { ...state, default_path: second.path } } });
    await card.get('form').trigger('submit');
    expect(card.get('[role=alert]').text()).toContain('another default');
    expect(card.emitted('save')).toBeUndefined();
    await card.get('form').trigger('keydown.esc');
    expect(card.find('form').exists()).toBe(false);
    await card.get('[aria-label="Remove Adapter"]').trigger('click');
    await card.get('form').trigger('submit');
    expect(card.emitted('save')).toEqual([[JSON.stringify({ directories: [second], default_path: second.path })]]);
});

test('editing the default moves it, but cannot recreate a vanished shortcut', async () => {
    const card = editor();
    await card.get('[aria-label="Edit Adapter"]').trigger('click');
    await card.get('form input').setValue('   ');
    await card.get('form').trigger('submit');
    expect(card.get('[role=alert]').text()).toContain('display name');
    const moved = { label: 'Renamed', path: '/work/renamed' };
    await card.get('form input').setValue(moved.label);
    await card.get('form input[placeholder]').setValue(moved.path);
    await card.get('form').trigger('submit');
    expect(card.emitted('save')).toEqual([[JSON.stringify({ directories: [moved, second], default_path: moved.path })]]);
    await card.setProps({ view: { ...view, state: { ...state, directories: [second], default_path: second.path } } });
    await card.get('form').trigger('submit');
    expect(card.get('[role=alert]').text()).toContain('removed elsewhere');
    expect(card.emitted('save')).toHaveLength(1);
});

test('preview and layout choices stay local until a default is requested', async () => {
    const card = editor();
    const [list, grid] = card.findAll('.dir-line .dir-buttons button');
    await grid.trigger('click');
    expect(card.get('.dir-list').classes()).toContain('grid');
    await list.trigger('click');
    expect(card.get('.dir-list').classes()).not.toContain('grid');
    await card.findAll('.dir-preview button')[1].trigger('click');
    expect(card.get('.dir-preview code').text()).toBe(second.path);
    expect(card.emitted('save')).toBeUndefined();
    await card.get('[aria-label="Set default to Docs"]').trigger('click');
    expect(card.emitted('save')).toEqual([[JSON.stringify({ directories: state.directories, default_path: second.path })]]);
});

test('the image preview is a thumbnail, invalid replacements leave it intact and removal restores the label', async () => {
    const card = editor();
    await card.get('[aria-label="Edit Adapter"]').trigger('click');
    const input = card.get<HTMLInputElement>('input[type=file]');
    const pick = async (type: string) => {
        Object.defineProperty(input.element, 'files', { configurable: true, value: [new File(['sample'], 'image', { type })] });
        await input.trigger('change');
        await flushPromises();
    };
    const icon = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAFAAAABQAAAA';
    const image = { width: 100, height: 50, close: vi.fn() };
    const drawImage = vi.fn();
    vi.stubGlobal('createImageBitmap', vi.fn().mockResolvedValue(image));
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ drawImage } as unknown as CanvasRenderingContext2D);
    vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockReturnValue(icon);
    try {
        const open = vi.spyOn(input.element, 'click');
        await card.get('form .dir-buttons button').trigger('click');
        expect(open).toHaveBeenCalledOnce();
        await pick('image/jpeg');
        expect(drawImage).toHaveBeenCalledWith(image, 0, 20, 80, 40);
        expect(image.close).toHaveBeenCalledOnce();
        await pick('image/svg+xml');
        expect(card.get('[role=alert]').text()).toContain('PNG');
        expect(card.get('form img').attributes('src')).toBe(icon);
        await card.get('form').trigger('submit');
        expect(card.emitted('save')).toEqual([[JSON.stringify({ directories: [{ ...first, icon }, second], default_path: first.path })]]);
        await card.get('form .dir-buttons button + button').trigger('click');
        expect(card.find('form img').exists()).toBe(false);
        await card.get('form').trigger('submit');
        expect(card.emitted('save')?.at(-1)).toEqual([JSON.stringify({ directories: [first, second], default_path: first.path })]);
    } finally {
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
    }
});
