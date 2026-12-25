import { mount } from '@vue/test-utils';
import { nextTick } from 'vue';
import { beforeEach, afterEach, expect, test, vi } from 'vitest';
import SectionBand from '../../src/agent-rack/SectionBand.vue';
import { band_folded, band_share, read_band, show_band } from '../../src/agent-rack/section-band.ts';

let resized: (() => void)[] = [];
const disconnect = vi.fn();
beforeEach(() => {
    localStorage.clear();
    read_band();
    resized = [];
    vi.stubGlobal('ResizeObserver', class {
        constructor(call: () => void) { resized.push(call); }
        observe() {}
        disconnect = disconnect;
    });
    HTMLElement.prototype.setPointerCapture = vi.fn();
});
afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
});

const SECTION = '<section class="one"><button aria-expanded="false">MEMORY</button><input></section>';
function band(names = ['MEMORY', 'DEVICES'], flag: { text: string; title: string; bad?: boolean } | null = null) {
    const view = mount(SectionBand, { props: { names, flag }, slots: { default: SECTION }, attachTo: document.body });
    Object.defineProperty(view.element.parentElement!, 'clientHeight', { value: 800 });
    return view;
}
const limit = (view: ReturnType<typeof band>) => (view.element as HTMLElement).style.maxHeight;

test('one press folds every section to a line and keeps what is open in them; the choice outlives the page', async () => {
    const view = band(undefined, { text: 'desk 97%', title: 'RAM', bad: true });
    const head = view.get('.section-band__head');
    expect(head.text()).toContain('SECTIONS · 2');
    expect(view.find('.section-band__flag').exists()).toBe(false);
    await view.get('input').setValue('kept');
    await head.trigger('click');
    expect(head.attributes('aria-expanded')).toBe('false');
    expect(head.attributes('title')).toBe('Show MEMORY, DEVICES');
    expect((view.get('.section-band__body').element as HTMLElement).style.display).toBe('none');
    expect(view.find('.section-band__grip').exists()).toBe(false);
    expect(view.get('.section-band__flag--bad').text()).toBe('desk 97%');
    band_folded.value = false;
    read_band();
    expect(band_folded.value).toBe(true);
    show_band();
    await nextTick();
    expect((view.get('.section-band__body').element as HTMLElement).style.display).toBe('');
    expect(view.get('input').element.value).toBe('kept');
    expect(localStorage.getItem('tldrack:rack-sections-folded')).toBe('0');
});

test('one section alone has no second head and is never hidden by an old fold', async () => {
    localStorage.setItem('tldrack:rack-sections-folded', '1');
    const view = band(['DEVICES']);
    await nextTick();
    expect(view.find('.section-band__head').exists()).toBe(false);
    expect(view.find('.section-band__grip').exists()).toBe(true);
    await view.setProps({ names: [] });
    expect((view.element as HTMLElement).style.display).toBe('none');
});

test('the grip drags from the height on screen, up for more, inside its range, and the share is kept', async () => {
    const view = band();
    expect(limit(view)).toBe('45%');
    view.element.getBoundingClientRect = () => ({ height: 160 }) as DOMRect;
    const grip = view.get('.section-band__grip');
    const pointer = async (type: string, clientY: number) => {
        grip.element.dispatchEvent(new MouseEvent(type, { button: 0, clientY }));
        await nextTick();
    };
    await pointer('pointerdown', 500);
    await pointer('pointermove', 420);
    expect(limit(view)).toBe('30%');
    expect(localStorage.getItem('tldrack:rack-sections-share')).toBeNull();
    await pointer('pointermove', -900);
    await pointer('pointerup', -900);
    expect(limit(view)).toBe('75%');
    expect(localStorage.getItem('tldrack:rack-sections-share')).toBe('75');
    await grip.trigger('keydown', { key: 'ArrowDown' });
    expect(grip.attributes('aria-valuenow')).toBe('70');
    await grip.trigger('keydown', { key: 'ArrowUp' });
    expect(band_share.value).toBe(75);
    await grip.trigger('dblclick');
    expect(limit(view)).toBe('45%');
});

test('a section opened under the fold is followed until its rows are drawn, and a scroll of the operator ends it', async () => {
    vi.useFakeTimers();
    const view = band();
    const body = view.get('.section-band__body');
    body.element.getBoundingClientRect = () => ({ top: 100, bottom: 300 }) as DOMRect;
    view.get('.one').element.getBoundingClientRect = () => ({ top: 260, bottom: 360 }) as DOMRect;
    await view.get('input').trigger('click');
    expect(resized).toHaveLength(0);
    await view.get('.one button').trigger('click');
    resized[0]!();
    expect(body.element.scrollTop).toBe(60);
    vi.advanceTimersByTime(2_000);
    expect(disconnect).toHaveBeenCalledTimes(1);
    await view.get('.one button').trigger('click');
    await body.trigger('wheel');
    expect(disconnect).toHaveBeenCalledTimes(2);
});
