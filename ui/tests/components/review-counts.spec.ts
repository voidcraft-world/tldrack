/**
 * The rack's panel of counts: where each press goes. What it says of every number and of every missing one is
 * `tests/unit/review-counts.test.ts`.
 */
import { mount } from '@vue/test-utils';
import { beforeEach, expect, test, vi } from 'vitest';
import ReviewCounts from '../../src/agent-rack/ReviewCounts.vue';
import type { ReviewCountsView } from '../../src/agent-rack/review-counts.ts';
import { tab_in_hash } from '../../src/findings-page/page-tabs.ts';

const focus = vi.fn();
const page = { focus, location: { href: 'about:blank' } };
const open = vi.fn(() => page);
beforeEach(() => {
    vi.clearAllMocks();
    page.location.href = 'about:blank';
    vi.stubGlobal('open', open);
});

const COUNTS: ReviewCountsView = {
    findings: { status: 'ready', counts: { open: 9, deferred: 0, resolved: 0, dismissed: 0, problems: { open: 4, fix_waits: 1, came_back: 2 } } },
    lessons: { status: 'ready', counts: { waiting: 1, oldest_waiting_at: 1_797_000_005, drafts: 3, paused: 0, expired: 0 } },
};
const panel = (counts: ReviewCountsView) => mount(ReviewCounts, { props: { counts } });
/** The page and the tab that the last press opened, and the window it is in. */
function opened() {
    const [address, name] = open.mock.lastCall as unknown as [string, string];
    const { pathname, hash } = new URL(address);
    return [pathname.split('/').at(-1), hash && tab_in_hash(hash), name];
}

test('each count opens its tab in the one window of the findings page, and OPEN opens it, or brings it forward as it is', async () => {
    const view = panel(COUNTS);
    for (const [id, tab, text] of [
        ['came_back', 'findings', '2 problems came back'],
        ['fix_waits', 'findings', '1 fix to confirm'],
        ['open', 'findings', '4 problems to review'],
        ['runs', 'lessons', '1 run waits for a reflection'],
        ['drafts', 'lessons', '3 lesson drafts to keep or drop'],
    ] as const) {
        const line = view.get(`[data-count=${id}]`);
        expect(line.element.tagName).toBe('BUTTON');
        expect(line.text()).toBe(text);
        await line.trigger('click');
        expect(opened()).toEqual(['findings.html', tab, 'tldrack-findings']);
    }
    const press = () => view.get('.review-counts__open').trigger('click');
    await press();
    expect(open.mock.lastCall).toEqual(['', 'tldrack-findings']); // no address: a window that is open does not load again
    expect(page.location.href).toMatch(/\/findings\.html$/);
    const reading = (page.location.href += '#lessons');
    await press();
    expect(page.location.href).toBe(reading);
    expect(focus).toHaveBeenCalledTimes(7);
    expect(view.find('.review-counts__note').exists()).toBe(false);
});

test('with nothing to count there is one quiet line and the way to the page, and a failed count is no quiet line', async () => {
    const none = { open: 0, deferred: 0, resolved: 0, dismissed: 0, problems: { open: 0, fix_waits: 0, came_back: 0 } };
    const view = panel({ findings: { status: 'ready', counts: none }, lessons: { status: 'ready', counts: { waiting: 0, oldest_waiting_at: null, drafts: 0, paused: 0, expired: 0 } } });
    expect(view.findAll('[data-count]')).toHaveLength(0);
    expect(view.get('.review-counts__note').text()).toBe('Nothing waits for you.');
    expect(view.find('.review-counts__note--warn').exists()).toBe(false);
    expect(view.findAll('button')).toHaveLength(1);
    await view.setProps({ counts: { ...COUNTS, findings: { status: 'failed', error: 'no answer' } } });
    expect(view.get('.review-counts__note--warn').text()).toBe('Findings could not be counted.');
    expect(view.findAll('[data-count]').map((line) => line.attributes('data-count'))).toEqual(['runs', 'drafts']);
});
