import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import AgentCanvasPane from '../../src/agent-rack/AgentCanvasPane.vue';
import { FEATURE_SWITCH_POLL_MS } from '../../src/agent-rack/feature-switch.ts';
import { PLAYBOOKS_PAGE, SETTINGS_PAGE } from '../../src/config/pages.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import PlaybooksPage from '../../src/playbooks/PlaybooksPage.vue';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn() }));

/** What the bridge says of the switch; null: it does not answer. */
let on: boolean | null;
beforeEach(() => {
    vi.useFakeTimers();
    vi.mocked(local_fetch).mockImplementation(async () => {
        if (on === null) throw new TypeError('Failed to fetch');
        return Response.json({ features: [{ key: 'playbooks', on }] });
    });
});
afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

async function next_read(): Promise<void> {
    await vi.advanceTimersByTimeAsync(FEATURE_SWITCH_POLL_MS);
    await flushPromises();
}

test('the page claims nothing before an answer, then says off, on, and keeps its last answer through a hiccup', async () => {
    on = null;
    const page = mount(PlaybooksPage);
    expect(page.get('main').text()).toBe('');
    await flushPromises();
    expect(page.get('[role=alert]').text()).toContain('not answering');
    on = false;
    await next_read();
    expect(page.text()).toContain('Playbooks are off');
    expect(page.get('main a').attributes('href')).toBe(new URL(`${SETTINGS_PAGE}#features`, location.href).href);
    on = true;
    document.dispatchEvent(new Event('visibilitychange')); // back from Settings: read at once
    await flushPromises();
    expect(page.get('main').text()).toBe('No playbooks yet.');
    on = null;
    await next_read();
    expect(page.get('main').text()).toBe('No playbooks yet.');
    const reads = vi.mocked(local_fetch).mock.calls.length;
    page.unmount();
    document.dispatchEvent(new Event('visibilitychange'));
    await next_read();
    expect(local_fetch).toHaveBeenCalledTimes(reads);
});

test('the canvas pane draws PLAYBOOKS beside PLANS only while the switch is on, and it opens a window of its own', async () => {
    on = false;
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
    const pane = mount(AgentCanvasPane, {
        props: { src: null, rack: null, session: null, layout: 'column', bridge_origin: 'http://127.0.0.1:7682' },
        global: { stubs: { AgentOfficeView: true } },
    });
    const names = () => pane.findAll('[aria-label="View controls"] button').map((button) => button.text());
    await flushPromises();
    expect(names()).toEqual(['MAP', '3D view', 'TRAINING', 'PLANS', 'REVIEW']);
    expect(local_fetch).toHaveBeenCalledWith('http://127.0.0.1:7682/features', expect.anything());
    on = true;
    await next_read();
    expect(names()).toEqual(['MAP', '3D view', 'TRAINING', 'PLANS', 'PLAYBOOKS', 'REVIEW']);
    await pane.findAll('button').find((button) => button.text() === 'PLAYBOOKS')!.trigger('click');
    expect(open).toHaveBeenCalledWith(new URL(PLAYBOOKS_PAGE, location.href).href, 'tldrack-playbooks');
    on = false;
    await next_read();
    expect(names()).not.toContain('PLAYBOOKS');
});
