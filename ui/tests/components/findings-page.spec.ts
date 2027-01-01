import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest';
import { FEATURE_SWITCH_POLL_MS } from '../../src/agent-rack/feature-switch.ts';
import { RACK_PAGE, SETTINGS_PAGE } from '../../src/config/pages.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import FindingsPage from '../../src/findings-page/FindingsPage.vue';
import { SECTION_SWITCHES } from '../../src/findings-page/page-tabs.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', async (load) => ({ ...(await load<object>()), local_fetch: vi.fn() }));

const ALL = SECTION_SWITCHES.map(({ key }) => key);
/** The switches the bridge says are on; null: it does not answer. */
let on: string[] | null;
let page: VueWrapper;
beforeAll(async () => {
    await import('../../src/findings-page/AutoReviewsStrip.vue');
}, 60_000);
beforeEach(() => {
    vi.useFakeTimers();
    window.history.replaceState(null, '', '/findings.html');
    vi.mocked(local_fetch).mockImplementation(async () => {
        if (on === null) throw new TypeError('Failed to fetch');
        return Response.json({ features: ALL.map((key) => ({ key, on: on!.includes(key) })) });
    });
});
afterEach(() => {
    page.unmount();
    vi.useRealTimers();
    vi.clearAllMocks();
});

async function open(hash = ''): Promise<void> {
    window.history.replaceState(null, '', `/findings.html${hash}`);
    page = mount(FindingsPage, { attachTo: document.body });
    await flushPromises();
}
async function next_read(): Promise<void> {
    await vi.advanceTimersByTimeAsync(FEATURE_SWITCH_POLL_MS);
    await flushPromises();
}
const names = () => page.findAll('[role=tab]').map((tab) => tab.text());
const selected = () => page.findAll('[role=tab][aria-selected=true]').map((tab) => tab.text());
const section = () => page.get('[role=tabpanel] h2').text();

test('the page claims nothing before an answer, says when none came, and keeps its last answer through a hiccup', async () => {
    on = null;
    page = mount(FindingsPage);
    expect(page.get('main').text()).toBe('');
    await flushPromises();
    expect(page.get('[role=alert]').text()).toContain('not answering');
    on = [];
    await next_read();
    expect(page.get('[role=status]').text()).toContain('Every section of this page is off');
    expect(page.get('main a').attributes('href')).toBe(new URL(`${SETTINGS_PAGE}#features`, location.href).href);
    expect(page.find('[role=tablist]').exists()).toBe(false);
    on = ALL;
    document.dispatchEvent(new Event('visibilitychange')); // back from Settings: read at once
    await flushPromises();
    expect(names()).toEqual(['FINDINGS', 'IDEAS', 'LESSONS', 'MEMORY', 'SCRIPT RUNS', 'MESSAGES']);
    expect(section()).toBe('FINDINGS');
    on = null;
    await next_read();
    expect(section()).toBe('FINDINGS');
    const reads = vi.mocked(local_fetch).mock.calls.length;
    page.unmount();
    document.dispatchEvent(new Event('visibilitychange'));
    await next_read();
    expect(local_fetch).toHaveBeenCalledTimes(reads);
});

test('one read of the switches answers for every tab, and the page asks nothing else', async () => {
    on = ALL;
    await open('#script-runs');
    expect(page.get('header a').attributes('href')).toBe(new URL(RACK_PAGE, location.href).href);
    expect(vi.mocked(local_fetch).mock.calls.map(([url]) => new URL(String(url)).pathname)).toEqual(['/features']);
});

test('a hash opens its tab, a press and a new hash move to another, and each tab names its section', async () => {
    on = ALL;
    await open('#lessons');
    expect([selected(), section()]).toEqual([['LESSONS'], 'LESSONS']);
    for (const tab of page.findAll('[role=tab]')) {
        await tab.trigger('click');
        expect([selected(), section()]).toEqual([[tab.text()], tab.text()]);
        expect(page.get('[role=tabpanel]').attributes('aria-labelledby')).toBe(tab.attributes('id'));
    }
    expect(location.hash).toBe('#messages');
    for (const [hash, label] of [['#memory', 'MEMORY'], ['#trial', 'FINDINGS'], ['#nope', 'FINDINGS']] as const) {
        window.history.replaceState(null, '', hash);
        window.dispatchEvent(new Event('hashchange'));
        await flushPromises();
        expect(section()).toBe(label);
    }
});

test('an off section has no tab, its address says which switch, and the switch coming on opens it', async () => {
    on = ['shared_memory'];
    await open('#lessons');
    expect(names()).toEqual(['FINDINGS', 'MEMORY']);
    expect(selected()).toEqual([]);
    expect(page.findAll('[role=tab][tabindex="0"]').map((tab) => tab.text())).toEqual(['FINDINGS']);
    expect(page.get('[role=status]').text()).toContain('LESSONS is off. Switch on LEAD lessons in');
    on = ['shared_memory', 'lead_lessons'];
    await next_read();
    expect([selected(), section()]).toEqual([['LESSONS'], 'LESSONS']);
});

test('FINDINGS is there for either of its switches, and an old REVIEWS address names both while neither is on', async () => {
    on = ['lead_lessons'];
    await open('#reviews');
    expect(names()).toEqual(['LESSONS']);
    expect(page.get('[role=status]').text().replace(/\s+/g, ' ')).toContain('FINDINGS is off. Switch on Shared memory or Adversarial review in');
    on = ['lead_lessons', 'adversarial_review'];
    await next_read();
    expect([names(), selected(), section()]).toEqual([['FINDINGS', 'LESSONS'], ['FINDINGS'], 'FINDINGS']);
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(page.get('.strip__open').attributes('aria-expanded')).toBe('true'); // what the address asked for was kept
});

test('a tab opened by default stays open when a switch before it comes on', async () => {
    on = ['lead_lessons'];
    await open();
    expect(section()).toBe('LESSONS');
    on = ALL;
    await next_read();
    expect(section()).toBe('LESSONS');
});

test('the arrow keys move through the tabs that are drawn, and take the focus along', async () => {
    on = ['shared_memory', 'script_runner'];
    await open('#findings');
    const press = async (key: string) => {
        await page.get('[role=tab][aria-selected=true]').trigger('keydown', { key });
        await flushPromises();
        return [section(), document.activeElement?.textContent?.trim()];
    };
    expect(await press('ArrowRight')).toEqual(['MEMORY', 'MEMORY']);
    expect(await press('End')).toEqual(['SCRIPT RUNS', 'SCRIPT RUNS']);
    expect(await press('ArrowRight')).toEqual(['FINDINGS', 'FINDINGS']);
    expect(await press('a')).toEqual(['FINDINGS', 'FINDINGS']);
});

test('an ideas link keeps its address when the map is switched off', async () => {
    on = ['shared_memory'];
    const hash = '#ideas/prj-000000000001/idea-000000000002';
    await open(hash);
    expect(location.hash).toBe(hash);
    expect(page.get('[role=status]').text()).toContain('IDEAS is off. Switch on Project map');
});
