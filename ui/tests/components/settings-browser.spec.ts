import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { nextTick } from 'vue';
import AppearanceTab from '../../src/settings/AppearanceTab.vue';
import CopyCommand from '../../src/settings/CopyCommand.vue';
import LayoutTab from '../../src/settings/LayoutTab.vue';
import {
    DEFAULT_RENDER_OPTIONS,
    MAX_TERMINAL_FONT_SIZE,
    MIN_TERMINAL_FONT_SIZE,
    RENDER_OPTIONS_STORAGE_KEY,
    TERMINAL_FONT_FAMILIES,
    TERMINAL_FONT_STEP_PX,
    TERMINAL_THEME_IDS,
    load_render_options,
} from '../../src/engine/terminal/terminal-render-options.ts';

afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    localStorage.clear();
});

test('font steps stop at the range boundaries and the preview follows preferences saved by another tab', async () => {
    const page = mount(AppearanceTab);
    const slider = page.get('#st-font-size');
    const larger = page.get('[aria-label="Larger font"]');
    const smaller = page.get('[aria-label="Smaller font"]');
    await slider.setValue(MIN_TERMINAL_FONT_SIZE);
    expect(smaller.attributes('disabled')).toBeDefined();
    await larger.trigger('click');
    expect(load_render_options().font_size).toBe(MIN_TERMINAL_FONT_SIZE + TERMINAL_FONT_STEP_PX);
    await slider.setValue(MAX_TERMINAL_FONT_SIZE);
    expect(larger.attributes('disabled')).toBeDefined();
    await smaller.trigger('click');
    expect(page.get('pre').element.style.fontSize).toBe(MAX_TERMINAL_FONT_SIZE - TERMINAL_FONT_STEP_PX + 'px');

    const family = TERMINAL_FONT_FAMILIES[1].stack;
    const theme = TERMINAL_THEME_IDS[1];
    await page.get('#st-renderer').setValue('canvas');
    await page.get('#st-family').setValue(family);
    await page.get('#st-theme').setValue(theme);
    expect(load_render_options()).toMatchObject({ renderer: 'canvas', font_family: family, theme });
    // jsdom drops the quotes a browser keeps.
    expect(page.get('pre').element.style.fontFamily).toBe(family.replaceAll('"', ''));

    localStorage.removeItem(RENDER_OPTIONS_STORAGE_KEY);
    window.dispatchEvent(new StorageEvent('storage', { key: RENDER_OPTIONS_STORAGE_KEY }));
    await nextTick();
    expect(page.get('output').text()).toBe(DEFAULT_RENDER_OPTIONS.font_size + 'px');
    expect(page.findAll('select').map((select) => select.element.value)).toEqual([
        DEFAULT_RENDER_OPTIONS.renderer,
        DEFAULT_RENDER_OPTIONS.font_family,
        DEFAULT_RENDER_OPTIONS.theme,
    ]);
});

test('workspace preview and the next visit agree on graph, density, canvas placement and session stats', async () => {
    const page = mount(LayoutTab);
    const [view, density, placement] = page.findAll('select');
    await view.setValue('graph');
    await density.setValue('compact');
    await placement.setValue('off');
    await page.get('input').setValue(true);
    expect(page.get('[aria-label="Workspace preview"]').text()).toContain('Graph · 12');
    expect(page.find('.st-canvas').exists()).toBe(false);
    page.unmount();

    const next = mount(LayoutTab);
    expect(next.findAll('select').map((select) => select.element.value)).toEqual(['graph', 'compact', 'off']);
    expect(next.get('input').element.checked).toBe(true);
    await next.findAll('select')[2].setValue('under');
    expect(next.get('.st-sketch').classes()).toContain('under');
    expect(next.get('.st-canvas').text()).toBe('Canvas');
});

test('blocked browser storage leaves layout changes usable but warns that they are temporary', async () => {
    vi.stubGlobal('localStorage', null);
    const page = mount(LayoutTab);
    expect(page.get('[role=alert]').text()).toContain('only last on this page');
    await page.get('select').setValue('graph');
    expect(page.get('.st-sketch').text()).toContain('Graph');
});

test('copy confirms only a successful clipboard write and offers a manual fallback when refused', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const write = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('denied'));
    vi.stubGlobal('navigator', { clipboard: { writeText: write } });
    const command = 'tldrack doctor';
    const page = mount(CopyCommand, { props: { command } });
    const button = page.get('button');
    await button.trigger('click');
    await flushPromises();
    expect(write).toHaveBeenCalledWith(command);
    expect(button.text()).toBe('COPIED ✓');
    await button.trigger('click');
    await flushPromises();
    expect(button.text()).toBe('NOT COPIED');
    expect(button.attributes('title')).toContain('copy it by hand');
    expect(page.get('code').text()).toBe(command);
    await vi.runOnlyPendingTimersAsync();
    expect(button.text()).toBe('COPY');
});
