import { flushPromises, mount } from '@vue/test-utils';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { Stats } from '@tldrack/schemas/stats.ts';
import StatsPage from '../../src/stats/StatsPage.vue';
import { bridge_read, type BridgeResult } from '../../src/settings/bridge-call.ts';

vi.mock('../../src/settings/bridge-call.ts', async (original) => ({
    ...(await original<typeof import('../../src/settings/bridge-call.ts')>()),
    bridge_read: vi.fn(),
}));

const fixture = JSON.parse(readFileSync(resolve(__dirname, '../../../schemas/tests/fixtures/stats.json'), 'utf8')) as Stats;
const point = fixture.load.points[0];
const stats: Stats = {
    ...fixture,
    calls: [fixture.calls[0], { ...fixture.calls[0], feature: 'briefs', model: 'claude-haiku-5-5', day: '2026-12-04' }],
    load: { ...fixture.load, points: [point, { ...point, at: point.at + 3600 }, { ...point, at: point.at + 90_000 }] },
};
const answers = (body: Stats): void => void vi.mocked(bridge_read).mockResolvedValue({ ok: true, data: body } as BridgeResult<unknown>);
const fails = (kind: 'missing' | 'unreachable' | 'refused'): void =>
    void vi.mocked(bridge_read).mockResolvedValue({ ok: false, kind, status: 0, error: 'the store is locked', body: null });

async function open(body: Stats = stats) {
    answers(body);
    const page = mount(StatsPage, { attachTo: document.body });
    await flushPromises();
    return page;
}

beforeEach(() => void vi.useFakeTimers());
afterEach(() => {
    vi.useRealTimers();
    vi.resetAllMocks();
    document.body.innerHTML = '';
});

test('the page names what the rack used, and what it is beside', async () => {
    const page = await open();
    const tiles = page.findAll('.st-tile').map((tile) => tile.text());
    expect(tiles[0]).toContain('4');
    expect(tiles[0]).toContain('2 failed');
    expect(tiles[1]).toContain('$0.03');
    expect(tiles[1]).toContain('your sessions: $1.25 over 1 day');
    expect(tiles[2]).toContain('70 ms on average');
    expect(tiles[3]).toContain('5%');
    expect(tiles[4]).toContain('200 MB');
    expect(page.text()).toContain('Session names: Opus');
    expect(page.findAll('.st-bar').length).toBe(3);
    // Two readings an hour apart are a line; the one a day later stands alone.
    expect(page.findAll('.st-line')[0].attributes('d')).toMatch(/^M[^M]+$/);
    expect(page.findAll('.st-plot .st-dot').length).toBe(2);
});

test('a range and a measure are pressed, and only the range asks the bridge again', async () => {
    const page = await open();
    const press = async (name: string) => {
        await page.findAll('button').find((button) => button.text() === name)!.trigger('click');
        await flushPromises();
    };
    await press('Tokens');
    expect(page.find('table').text()).toContain('1.7K');
    expect(bridge_read).toHaveBeenCalledTimes(1);
    await press('30 days');
    expect(vi.mocked(bridge_read).mock.calls.at(-1)?.[0]).toBe('/stats?days=30');
});

test('the readout follows the arrow keys and the pointer, and leaves with them', async () => {
    const page = await open();
    const plot = page.find('.st-plot');
    await plot.trigger('keydown', { key: 'ArrowLeft' });
    expect(page.find('.st-tip').text()).toContain('Dec 5');
    expect(page.find('.st-tip').text()).toContain('Session names');
    await plot.trigger('keydown', { key: 'Tab' });
    await plot.trigger('keydown', { key: 'Escape' });
    expect(page.find('.st-tip').exists()).toBe(false);
    await plot.trigger('pointermove', { clientX: 60 });
    expect(page.find('.st-tip').text()).toContain('Nothing recorded');
    await plot.trigger('pointerleave');
    expect(page.find('.st-tip').exists()).toBe(false);
    const memory = page.findAll('.st-plot').at(-1)!;
    await memory.trigger('keydown', { key: 'ArrowRight' });
    expect(page.find('.st-tip').text()).toContain('200 MB');
});

test('it reads again each minute, and not while hidden', async () => {
    const page = await open();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(bridge_read).toHaveBeenCalledTimes(2);
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(bridge_read).toHaveBeenCalledTimes(2);
    hidden.mockRestore();
    page.unmount();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(bridge_read).toHaveBeenCalledTimes(2);
});

test('an answer to a range that was left is dropped', async () => {
    const page = await open();
    let late: (value: BridgeResult<unknown>) => void = () => {};
    vi.mocked(bridge_read).mockReturnValueOnce(new Promise((done) => (late = done)));
    await page.findAll('button').find((button) => button.text() === '90 days')!.trigger('click');
    await page.findAll('button').find((button) => button.text() === '7 days')!.trigger('click');
    await flushPromises();
    late({ ok: true, data: { ...stats, namer: 'haiku' } });
    await flushPromises();
    expect(page.text()).toContain('Session names: Opus');
});

test('what cannot be said is said in words', async () => {
    const page = await open({
        ...stats, since: null, recording: false, namer: null, calls: [], sessions: [], laya: null, accounts: [],
        load: { ...stats.load, now: null, points: [] },
    });
    for (const text of ['Nothing new is being counted', 'Laya is not mounted', 'no session cost on record', 'No call in this range', 'Session names: off'])
        expect(page.text()).toContain(text);
    expect(page.findAll('svg').length).toBe(0);
    fails('unreachable');
    await vi.advanceTimersByTimeAsync(60_000);
    expect(page.find('[role=alert]').text()).toContain('What is below is the last answer');
});

test.each([
    ['missing', 'older than this page'],
    ['unreachable', 'not answering'],
    ['refused', 'the store is locked'],
] as const)('a first read that is %s says so', async (kind, text) => {
    fails(kind);
    const page = mount(StatsPage);
    await flushPromises();
    expect(page.find('[role=alert]').text()).toContain(text);
    expect(page.find('main').exists()).toBe(false);
});
