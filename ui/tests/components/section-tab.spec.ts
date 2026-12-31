/**
 * The findings page's tabs over a scripted bridge: what each asks for and when it stops, and what the page does in place of
 * the rack beside it. What a section says in each state is in its own spec (`lessons.spec.ts`, `reviews.spec.ts`,
 * `collaboration.spec.ts`, `runs.spec.ts`), and when its client asks is in that client's.
 */
import { readFileSync } from 'node:fs';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest';
import type { LessonRunsReply } from '@tldrack/schemas/lessons.ts';
import { show_on_rack } from '../../src/agent-rack/rack-focus-ask.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import FindingsPage from '../../src/findings-page/FindingsPage.vue';
import { SECTION_SWITCHES, type PageTabId } from '../../src/findings-page/page-tabs.ts';
import { DRAFT, reply } from '../lessons-exchange.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn() }));
vi.mock('../../src/agent-rack/rack-focus-ask.ts', async (load) => ({ ...(await load<object>()), show_on_rack: vi.fn() }));

const fixture = (name: string) => JSON.parse(readFileSync(`../schemas/tests/fixtures/${name}.json`, 'utf8'));
const { audits, capability } = fixture('reviews');
const { list: RING, trace: TRACE } = fixture('script-run-trace');
const audit = audits.partly_saved;
const { lineage } = audit.review.target;
const RUN = TRACE.run;
const KEY = 'claims/rs-dev-b';
const NOTE = 'observations/k3f9q2';
const record = (key: string, value: string, rev: number) => ({
    scope: 'rack', key, value, rev, author: { lineage, name: 'rs-dev-b' }, updated_at: 1_797_000_005,
});

const ALL = SECTION_SWITCHES.map(({ key }) => key);
type Answer = (query: URLSearchParams, init?: RequestInit) => unknown;
/** What the bridge answers, by path. One that is not here is a 404: a bridge from before the route. */
let routes: Record<string, Answer>;
let on: string[];
let asked: { path: string; method: string; body: unknown }[];
let page: VueWrapper;
const status = (code: number, body: unknown = {}) => Response.json(body, { status: code });

const scrolled = vi.fn();
beforeEach(() => {
    Element.prototype.scrollIntoView = scrolled; // jsdom has none
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] });
    vi.mocked(show_on_rack).mockResolvedValue('shown');
    on = ALL;
    asked = [];
    routes = {
        '/features': () => ({ features: ALL.map((key) => ({ key, on: on.includes(key) })) }),
        '/decision-secret': () => ({ secret: 'c'.repeat(64) }),
        '/snapshot': () => ({
            sessions: [
                { session: RUN.session, auto_name: 'Poll the queue', state: 'idle' },
                { session: 's1', auto_name: 'Rename board', state: 'idle', lineage: { id: lineage, created_at: 1 } },
                { session: 'rs-dev-b', state: 'idle', live: false },
            ],
        }),
        '/lessons/counts': () => reply('One run waits'),
        '/lessons': (query) => (query.has('id') ? reply('The draft, what its run tried') : query.has('runs') ? reply('The runs that wait') : { lessons: [], next_before: null, unassigned: 0 }),
        '/reviews/capability': () => capability[0].reply,
        '/reviews': (query) => (query.has('id') ? audit : { reviews: [audit.review], next_before: null }),
        '/reviews/status': () => ({ review: audit.review }),
        '/memory': (query) => ({
            records: [record(NOTE, 'the harness needs a display', 2), ...(query.has('prefix') ? [] : [record(KEY, 'mine', 1)])],
            next_before: null,
        }),
        '/findings/counts': () => ({ open: 0, deferred: 0, resolved: 0, dismissed: 0 }),
        '/script-runs': () => RING,
        '/script-runs/trace': () => TRACE,
        '/ledger/trial-arms': () => status(503, { error: 'no ledger yet' }),
    };
    vi.mocked(local_fetch).mockImplementation(async (input, init) => {
        const url = new URL(String(input));
        const method = init?.method ?? 'GET';
        asked.push({ path: url.pathname, method, body: init?.body ? JSON.parse(String(init.body)) : null });
        const answer = routes[url.pathname]?.(url.searchParams, init) ?? status(404);
        return answer instanceof Response ? answer : Response.json(answer);
    });
});
afterEach(() => {
    page.unmount();
    vi.useRealTimers();
    vi.clearAllMocks();
});

/** Read before the first test: on a busy machine a section's first import alone can outlast the wait below. */
beforeAll(async () => {
    await import('../../src/findings-page/SectionTab.vue');
    await import('../../src/findings-page/LessonsTab.vue');
    await import('../../src/findings-page/IdeasTab.vue');
    await Promise.all(Object.values(import.meta.glob('../../src/agent-rack/{ReviewPanel,SharedMemoryBar,TrialArmsBar,ScriptRunsBar,ScriptRunTimeline}.vue')).map((load) => load()));
}, 60_000);

/** The section's own chunk is a dynamic import, so it is there a moment after the tab. */
const drawn = (selector: string) => vi.waitFor(() => page.get(`[role=tabpanel] ${selector}`), { timeout: 2_000, interval: 10 });
function mount_at(tab: PageTabId): void {
    window.history.replaceState(null, '', `/findings.html#${tab}`);
    page = mount(FindingsPage, { attachTo: document.body });
}
async function open(tab: PageTabId, selector: string): Promise<void> {
    mount_at(tab);
    await drawn(selector);
    await flushPromises();
}
async function wait(ms: number): Promise<void> {
    await vi.advanceTimersByTimeAsync(ms);
    await flushPromises();
}
const press = async (text: string) => {
    await page.findAll('[role=tabpanel] button').find((button) => button.text().toLowerCase() === text.toLowerCase())!.trigger('click');
    await flushPromises();
};
const tab = (label: string) => page.findAll('[role=tab]').find((one) => one.text() === label)!;
/** The routes asked since `from`, without the ones of the page itself. */
const paths = (from = 0) => [...new Set(asked.slice(from).map(({ path }) => path))].filter((path) => path !== '/features').sort();
const posts = () => asked.filter(({ method }) => method !== 'GET');

const SECTIONS: [PageTabId, string, string[]][] = [
    ['lessons', '.card', ['/fixes', '/fixes/counts', '/lessons', '/lessons/counts', '/snapshot']],
    ['reviews', '[data-review]', ['/reviews', '/reviews/capability', '/snapshot']],
    ['memory', '[data-key]', ['/findings/counts', '/memory']],
    ['trial', '.trial__note--bad', ['/ledger/trial-arms']],
    ['script-runs', '.run', ['/script-runs', '/snapshot']],
];
test.each(SECTIONS)('%s opens by itself, asks its own routes alone, and stops when another tab is shown', async (id, selector, own) => {
    await open(id, selector);
    await wait(20_000);
    expect(paths()).toEqual(own);
    expect(posts()).toEqual([]);
    expect(page.find(`[role=tabpanel] button[title^=Hide]`).exists()).toBe(false); // nothing folds it
    await tab(id === 'trial' ? 'LESSONS' : 'TRIAL').trigger('click');
    await flushPromises();
    const left = asked.length;
    await wait(60_000);
    expect(paths(left).filter((path) => own.includes(path))).toEqual([]);
});

test('a hidden page rests, and reads again when the operator comes back', async () => {
    await open('lessons', '.card');
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    const left = asked.length;
    await wait(60_000);
    expect(asked).toHaveLength(left);
    hidden.mockRestore();
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(paths(left)).toEqual(['/fixes', '/fixes/counts', '/lessons', '/lessons/counts', '/snapshot']);
});

test('REFLECT starts a call only on its press, at the rev that was read', async () => {
    routes['/lessons/action'] = () => reply('The operator presses REFLECT');
    await open('lessons', '[data-act="reflect"]');
    await wait(20_000);
    expect(posts()).toEqual([]);
    const { run, rev } = reply<LessonRunsReply>('The runs that wait').runs[0]!;
    await page.get('[data-act="reflect"]').trigger('click');
    await flushPromises();
    expect(posts()).toEqual([{ path: '/lessons/action', method: 'POST', body: { action: 'reflect', run, if_rev: rev } }]);
});

test('LESSONS opens on what waits for a decision, and KEEP is one press there', async () => {
    routes['/lessons/counts'] = () => reply('A draft to decide');
    routes['/lessons'] = (query) => {
        if (query.has('id')) return reply('The draft, what its run tried');
        if (query.has('runs')) return { runs: [], next_before_run: null };
        return query.has('preview') ? reply('Which past steps its own scope fits') : { lessons: [DRAFT], next_before: null, unassigned: 0 };
    };
    routes['/lessons/action'] = () => reply('KEEP with an edited lesson');
    await open('lessons', '.card');
    await flushPromises();
    expect(page.get('#lesson-card-title').text()).toBe(DRAFT.lesson);
    await page.get('[data-act="keep"]').trigger('click');
    await flushPromises();
    expect(posts().map(({ body }) => body)).toEqual([{ action: 'keep', id: DRAFT.id, if_rev: DRAFT.rev }]);
});

test('a review’s session is shown on the rack, and its finding opens in FINDINGS', async () => {
    await open('reviews', '[data-review]');
    expect(page.get('[data-review]').text()).toContain('Rename board');
    await page.get('[data-review]').trigger('click');
    await flushPromises();
    await page.get('.reviews__source').trigger('click');
    await flushPromises();
    expect(vi.mocked(show_on_rack).mock.calls.map(([session]) => session)).toEqual(['s1']);
    expect(page.get('.section-tab__line').text()).toBe('Rename board is open on the rack.');
    await press('open finding');
    expect(tab('FINDINGS').attributes('aria-selected')).toBe('true');
    expect(document.activeElement?.textContent?.trim()).toBe('FINDINGS');
});

test('the rack’s REVIEW opens what of that session can be reviewed and starts nothing; a report’s address opens the report', async () => {
    const { reply: offer } = fixture('reviews').offers[0];
    routes['/reviews/offer'] = () => offer;
    window.history.replaceState(null, '', `/findings.html#review-of=${offer.target.lineage}`);
    page = mount(FindingsPage, { attachTo: document.body });
    await drawn('.reviews__scope');
    await flushPromises();
    expect(paths()).toContain('/reviews/offer');
    expect(posts()).toEqual([]);
    expect(window.location.hash).toBe('#reviews'); // a reload asks for no more than the tab

    // The next presses on the rack bring the same window forward: another address, and then the same one again.
    const follow = async (hash: string) => {
        window.location.hash = hash;
        window.dispatchEvent(new Event('hashchange'));
        await flushPromises();
    };
    for (let press = 0; press < 2; press++) {
        await follow(`#review=${audit.review.id}`);
        await drawn('[data-task]');
        expect(page.find('.reviews__scope').exists()).toBe(false);
        expect(tab('REVIEWS').attributes('aria-selected')).toBe('true');
        await follow('#reviews');
    }
    expect(asked.filter(({ path }) => path === '/reviews/offer')).toHaveLength(1);
});

test('a run’s session is shown on the rack, and a key that it touched opens in MEMORY', async () => {
    await open('script-runs', '.run__open');
    await page.get('button.run__session').trigger('click');
    expect(vi.mocked(show_on_rack).mock.calls.map(([session]) => session)).toEqual([RUN.session]);
    await page.get('.run__open').trigger('click');
    await drawn('.touched__key button');
    await page.get('.touched__key button').trigger('click');
    const row = await drawn(`[data-key="${KEY}"] .memory__text`);
    expect(row.text()).toBe('mine');
    await flushPromises();
    expect(scrolled).toHaveBeenCalled();
    expect(tab('MEMORY').attributes('aria-selected')).toBe('true');
    // Asked for once: the tab opened by hand afterwards is on its own listing again.
    await tab('TRIAL').trigger('click');
    await tab('MEMORY').trigger('click');
    await drawn(`[data-key="${NOTE}"]`);
    await flushPromises();
    expect(page.find(`[data-key="${KEY}"]`).exists()).toBe(false);
});

test('a note is kept as a finding from MEMORY, at the rev on screen', async () => {
    routes['/findings/action'] = () => status(422, { error: 'not this one' });
    await open('memory', '[data-key]');
    await page.get('.memory__summary').trigger('click');
    await press('promote r2');
    expect(posts().map(({ body }) => body)).toEqual([{ action: 'promote', scope: 'rack', key: NOTE, rev: 2 }]);
    expect(page.get('.memory__promote [role=status]').text()).toContain('Not kept');
});

test('a section whose switch went off is said to be off, and is not asked in a loop meanwhile', async () => {
    routes['/ledger/trial-arms'] = () => {
        on = [];
        return status(403);
    };
    mount_at('trial');
    await vi.waitFor(() => expect(page.get('main [role=status]').text()).toContain('TRIAL is off. Switch on Script runner in'));
    await wait(60_000);
    expect(asked.filter(({ path }) => path === '/ledger/trial-arms')).toHaveLength(1);
});

test('a route that refuses while the switch is on leaves a button, not a loop', async () => {
    routes['/ledger/trial-arms'] = () => status(403);
    await open('trial', '.trial__head');
    await wait(60_000);
    const reads = () => asked.filter(({ path }) => path === '/ledger/trial-arms').length;
    expect(reads()).toBe(1);
    await page.get('button.trial__head').trigger('click');
    await flushPromises();
    expect(reads()).toBe(2);
});

test('a bridge without the route is said so after a moment, not at once', async () => {
    delete routes['/script-runs'];
    await open('script-runs', '.section-tab__line');
    expect(page.get('.section-tab__line').text()).toBe('reading…');
    await wait(3_000);
    expect(page.get('.section-tab__line').text()).toContain('An older bridge does not have it');
});

test('IDEAS reads only the map and clears its picker when the map is off', async () => {
    routes['/map'] = () => ({ projects: [{ id: 'prj-000000000001', label: 'Paper boats' }] });
    on = ['project_map'];
    await open('ideas', '#ideas-project');
    expect(page.text()).toContain('Paper boats');
    expect(paths()).toEqual(['/map']);
    expect(posts()).toEqual([{ path: '/map', method: 'POST', body: { op: 'projects' } }]);
    on = ['shared_memory'];
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(page.text()).toContain('IDEAS is off');
    expect(page.text()).not.toContain('Paper boats');
    expect(paths()).toEqual(['/map']);
});
