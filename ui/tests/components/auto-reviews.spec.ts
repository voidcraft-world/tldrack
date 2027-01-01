/**
 * Automatic reviews on FINDINGS over a scripted bridge: the strip, its switch, the days and the limit, the list, and a report or an
 * offer in the dialog. The words are `auto-reviews.test.ts`'s, one report and one offer `reviews.spec.ts`'s, and the addresses that
 * open them `findings-page.spec.ts`'s. Settings has the same parts: `settings-bridge.spec.ts`.
 */
import { readFileSync } from 'node:fs';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest';
import type { ReviewAuto } from '@tldrack/schemas/reviews.ts';
import { show_on_rack } from '../../src/agent-rack/rack-focus-ask.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import AutoReviewsStrip from '../../src/findings-page/AutoReviewsStrip.vue';
import type { ReviewsAsk } from '../../src/findings-page/page-tabs.ts';
import { AUTO_BUSY_POLL_MS, AUTO_POLL_MS } from '../../src/settings/use-auto-reviews.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', async (load) => ({ ...(await load<object>()), local_fetch: vi.fn() }));
vi.mock('../../src/agent-rack/rack-focus-ask.ts', async (load) => ({ ...(await load<object>()), show_on_rack: vi.fn() }));

const fixture = (name: string) => JSON.parse(readFileSync(`../schemas/tests/fixtures/${name}.json`, 'utf8'));
const { audits, capability, offers } = fixture('reviews');
const [unused, paused, , no_login, busy] = fixture('reviews-auto').views.map(({ reply }: { reply: ReviewAuto }) => reply) as ReviewAuto[];
const audit = audits.partly_saved;
const { lineage } = audit.review.target;

type Answer = (query: URLSearchParams, init?: RequestInit) => unknown;
let routes: Record<string, Answer>;
let asked: { path: string; method: string; body: unknown }[];
let strip: VueWrapper;
const refuse = (status: number, error = 'no') => Response.json({ error }, { status });

beforeAll(async () => {
    await import('../../src/findings-page/ReviewDesk.vue');
}, 60_000);
beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] });
    vi.mocked(show_on_rack).mockResolvedValue('shown');
    Element.prototype.scrollIntoView = vi.fn();
    // jsdom has no dialogs. A browser tells of a close however it came about.
    HTMLDialogElement.prototype.showModal = function () {
        this.open = true;
    };
    HTMLDialogElement.prototype.close = function () {
        if (!this.open) return;
        this.open = false;
        this.dispatchEvent(new Event('close'));
    };
    asked = [];
    routes = {
        '/reviews/auto': () => busy,
        '/decision-secret': () => ({ secret: 'c'.repeat(64) }),
        '/snapshot': () => ({ sessions: [{ session: 's1', auto_name: 'Rename board', state: 'idle', lineage: { id: lineage, created_at: 1 } }] }),
        '/reviews/capability': () => capability[0].reply,
        '/reviews': (query) => (query.has('id') ? audit : { reviews: [audit.review], next_before: null }),
        '/reviews/status': () => ({ review: audit.review }),
        '/reviews/offer': () => offers[0].reply,
    };
    vi.mocked(local_fetch).mockImplementation(async (input, init) => {
        const url = new URL(String(input));
        asked.push({ path: url.pathname, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : null });
        const answer = (await routes[url.pathname]?.(url.searchParams, init)) ?? refuse(404);
        return answer instanceof Response ? answer : Response.json(answer);
    });
});
afterEach(() => {
    vi.useRealTimers();
    vi.clearAllMocks();
});

const ask = (reviews: ReviewsAsk, concern: string | null = null, at = 1) => ({ reviews, concern, at });
async function open(more = {}): Promise<void> {
    strip = mount(AutoReviewsStrip, {
        props: { reviews_on: true, has_findings: true, ask: null, settings: '/settings.html#features', ...more },
        attachTo: document.body,
    });
    await settle();
}
async function settle(): Promise<void> {
    await flushPromises();
    await vi.dynamicImportSettled();
    await flushPromises();
}
async function wait(ms: number): Promise<void> {
    await vi.advanceTimersByTimeAsync(ms);
    await settle();
}
const lamp = () => strip.get<HTMLInputElement>('[data-setting=auto_reviews] input');
const chevron = () => strip.get('.strip__open');
const head = () => strip.get('.strip__head').text();
const button = (text: string) => strip.findAll('button').find((one) => one.text() === text);
const paths = () => [...new Set(asked.map(({ path }) => path))].sort();
const posts = () => asked.filter(({ method }) => method === 'POST');

test('closed it is one line: today against the limit, the days, bugs before cost, and it asks one route', async () => {
    await open();
    expect(strip.get('.st-switch__word').text()).toBe('RUNNING');
    expect(lamp().element.checked).toBe(true);
    const facts = strip.findAll('.auto-meter li').map((one) => one.text());
    expect(facts.map((text) => text.replace(/\s+/g, ' '))).toEqual([
        '4/40 today', '1 bug', 'Time: at least 1m 27s', 'at least 122k tokens in, 4.8k out', expect.stringContaining('at least $1.00 list price'),
    ]);
    expect(strip.findAll('.auto-meter li').at(-1)!.attributes('title')).toContain('Counts against your Claude plan. Billed only if extra usage is on and the plan is full.');
    expect(strip.get('[role=img]').attributes('aria-label')).toBe('Reviews a day. Tue 0, Wed 0, Thu 0, Fri 0, Sat 2, Sun 1, Today 4');
    expect(strip.find('.strip__dot--busy').exists()).toBe(true);
    expect(head()).toContain('#694 Keep the label on a rename');
    expect(chevron().attributes('aria-expanded')).toBe('false');
    await wait(AUTO_BUSY_POLL_MS * 3);
    expect(paths()).toEqual(['/reviews/auto']);
});

test('never used it says what it is and what RUN turns on; RUN sends all of it at once, and PAUSE only itself', async () => {
    routes['/reviews/auto'] = () => unused;
    await open({ reviews_on: false });
    expect(head()).toContain('Checks each new pull request for bugs. Uses your Claude plan.');
    expect(head()).toContain('RUN also turns on Adversarial review and Shared memory.');
    expect(strip.find('.auto-meter li').exists()).toBe(false);
    expect(strip.get('.st-switch__word').text()).toBe('PAUSED');
    routes['/features'] = () => {
        routes['/reviews/auto'] = () => busy;
        return { features: [] };
    };
    await lamp().setValue(true);
    await settle();
    expect(posts()).toEqual([{ path: '/features', method: 'POST', body: { set: { auto_reviews: true, adversarial_review: true, shared_memory: true } } }]);
    expect(strip.emitted('switched')).toHaveLength(1);
    expect(strip.get('.st-switch__word').text()).toBe('RUNNING');
    routes['/features'] = () => ({ features: [] });
    await lamp().setValue(false);
    await settle();
    expect(posts().at(-1)!.body).toEqual({ set: { auto_reviews: false } });
    expect(lamp().element.checked).toBe(true); // it shows what the bridge says, and that did not move
});

test('on and held it is amber, never RUNNING: the short reason in the line, and the way past it once it is opened', async () => {
    routes['/reviews/auto'] = () => no_login;
    await open();
    expect(strip.get('.st-switch__word').text()).toBe('WAITING');
    expect(strip.get('.strip__held').text()).toBe('Needs a login');
    expect(strip.find('.strip__dot--held').exists()).toBe(true);
    expect(strip.find('.st-switch--held').exists()).toBe(true);
    await chevron().trigger('click');
    await settle();
    expect(strip.findAll('.auto-held code').map((one) => one.text())).toEqual(['claude setup-token', 'tldrack review login']);
});

test('on with a switch that it needs off, one press turns that on', async () => {
    routes['/reviews/auto'] = () => ({ ...busy, needs: ['shared_memory'], waits: 'off', now: null });
    routes['/features'] = () => ({ features: [] });
    await open({ has_findings: false });
    expect(strip.get('.strip__held').text()).toBe('Needs Shared memory');
    await button('TURN ON')!.trigger('click');
    await settle();
    expect(posts().map(({ body }) => body)).toEqual([{ set: { auto_reviews: true, shared_memory: true } }]);
});

test('a press that the bridge refuses says so and moves nothing', async () => {
    routes['/reviews/auto'] = () => paused;
    routes['/features'] = () => refuse(500, 'the settings file is not writable');
    await open();
    await lamp().setValue(true);
    await settle();
    expect(strip.get('[role=alert]').text()).toBe('Not changed: the settings file is not writable');
    expect(lamp().element.checked).toBe(false);
    expect(strip.emitted('switched')).toBeUndefined();
});

test('open it has the days as text, and the limit, which takes only what the bridge can', async () => {
    await open();
    await chevron().trigger('click');
    await settle();
    const days = strip.findAll('.auto-days li');
    expect(days.map((one) => one.get('.auto-days__count').text())).toEqual(['0', '0', '0', '0', '2', '1', '4']);
    expect(days[6]!.get('.auto-days__sr').text()).toMatch(/^Today: 4 reviews, 1 bug/);
    expect(days[6]!.get('.auto-days__bugs').text()).toBe('1');
    const field = strip.get<HTMLInputElement>('[data-setting=auto_review_limit]');
    for (const wrong of ['0', '201', '2.5', '']) {
        await field.setValue(wrong);
        expect(field.element.value, wrong).toBe('40');
        expect(strip.get('.auto-limit [role=alert]').text()).toBe('Choose a whole number from 1 to 200.');
    }
    expect(posts()).toEqual([]);
    routes['/reviews/action'] = () => {
        routes['/reviews/auto'] = () => ({ ...busy, limit: 60 });
        return { ok: true, limit: 60 };
    };
    await field.setValue('60');
    await settle();
    expect(posts()).toEqual([{ path: '/reviews/action', method: 'POST', body: { action: 'auto_limit', limit: 60 } }]);
    expect(field.element.value).toBe('60');
    expect(head()).toContain('/60');
    routes['/reviews/action'] = () => refuse(403, 'only the operator sets it');
    await field.setValue('70');
    await settle();
    expect(field.element.value).toBe('60');
    expect(strip.get('.strip [role=alert], [role=alert]').text()).toContain('only the operator sets it');
});

test('its list has every review, and one that was skipped goes to its pull request', async () => {
    await open();
    await chevron().trigger('click');
    await settle();
    const rows = strip.findAll('.review-list li');
    expect(rows.map((one) => one.get('.review-list__word').text())).toEqual(expect.arrayContaining(['Waiting', 'Reviewing', '1 bug', 'No bug', 'Only docs', 'No report', '2 bugs, 1 not saved']));
    const skipped = rows.find((one) => one.text().includes('Only docs'))!;
    expect(skipped.get('a').attributes('href')).toBe('https://github.com/Sample-Org/Recipe-Box/pull/691');
    expect(skipped.find('button').exists()).toBe(false);
    const mine = strip.get(`[data-review="${audit.review.id}"]`);
    expect(mine.text()).toContain('Rename board'); // the operator's own, by its session's name now
    await chevron().trigger('click');
    await settle();
    expect(strip.find('.review-list').exists()).toBe(false);
    asked.length = 0;
    await wait(AUTO_POLL_MS * 2);
    expect(paths()).toEqual(['/reviews/auto']); // closed, the reviews' own client asks nothing
});

test('a row opens its report over the page; its session goes to the rack, and its bug to the problems', async () => {
    await open();
    await chevron().trigger('click');
    await settle();
    await strip.get(`[data-review="${audit.review.id}"]`).trigger('click');
    await settle();
    const dialog = strip.get<HTMLDialogElement>('dialog');
    expect(dialog.element.open).toBe(true);
    expect(dialog.get('.reviews__verdict').text()).toContain('2 defects found');
    expect(document.activeElement?.className).toContain('reviews__title');
    await strip.get('.reviews__source').trigger('click');
    await settle();
    expect(vi.mocked(show_on_rack).mock.calls.map(([session]) => session)).toEqual(['s1']);
    expect(dialog.get('.reviews__sheet > [role=status]').text()).toBe('Rename board is open on the rack.');
    await button('OPEN FINDING')!.trigger('click');
    await settle();
    expect(strip.emitted('show_finding')).toEqual([['f-000000000001']]);
    expect(strip.find('dialog').exists()).toBe(false);
    expect(strip.find('.review-list').exists()).toBe(true); // the strip stays as it was
});

test('a report that was asked for opens with the strip closed, on the bug that was asked for, and is folded when it is closed', async () => {
    await open({ ask: ask({ do: 'read', id: audit.review.id }, 'concern-2') });
    expect(strip.emitted('taken')).toHaveLength(1);
    expect(strip.find('.review-list').exists()).toBe(false);
    expect(document.activeElement?.closest('[data-concern]')?.getAttribute('data-concern')).toBe('concern-2');
    (document.activeElement as HTMLElement).blur();
    await wait(6_000);
    expect(document.activeElement).toBe(document.body); // a poll moves no focus
    await button('CLOSE')!.trigger('click');
    await settle();
    expect(strip.find('dialog').exists()).toBe(false);
    expect(document.activeElement).toBe(chevron().element); // an address has no press to go back to
    asked.length = 0;
    await wait(AUTO_POLL_MS);
    expect(paths()).toEqual(['/reviews/auto']);
    // The same one again is another ask.
    await strip.setProps({ ask: ask({ do: 'read', id: audit.review.id }, null, 2) });
    await settle();
    expect(strip.find('dialog').exists()).toBe(true);
});

test('an offer opens and starts nothing; two quick presses of START are one; BACK leads from its review to it', async () => {
    routes['/reviews'] = (query) => (query.has('id') ? audit : { reviews: [], next_before: null });
    routes['/reviews/offer'] = () => ({ ...offers[0].reply, latest: null });
    await open({ ask: ask({ do: 'open', lineage }) });
    expect(strip.get('.reviews__title').text()).toBe('Review Rename board');
    expect(posts()).toEqual([]);
    let answer: (reply: Response) => void;
    routes['/reviews/action'] = () => new Promise<Response>((resolve) => (answer = resolve));
    await button('START REVIEW')!.trigger('click');
    await flushPromises();
    await button('START REVIEW')!.trigger('click');
    await flushPromises();
    expect(strip.get('dialog [role=status]').text()).toBe('Sending…');
    expect(posts()).toHaveLength(1);
    answer!(refuse(422, 'the sandbox did not start'));
    await settle();
    expect(strip.get('dialog [role=status]').text()).toBe('Not started: the sandbox did not start.');
    routes['/reviews'] = (query) => (query.has('id') ? audit : { reviews: [{ ...audit.review, target: offers[0].reply.target }], next_before: null });
    await wait(5_000);
    expect(strip.text()).toContain('This work already has a review.');
    await button('REPORT')!.trigger('click');
    await settle();
    await button('← BACK')!.trigger('click');
    await settle();
    expect(strip.get('.reviews__title').text()).toBe('Review Rename board');
});

test('a press beside the dialog closes it, and one inside it does not', async () => {
    await open({ ask: ask({ do: 'read', id: audit.review.id }) });
    await strip.get('.reviews__sheet').trigger('pointerdown');
    await strip.get('.reviews__sheet').trigger('click');
    expect(strip.find('dialog').exists()).toBe(true);
    // A selection dragged past the edge: the browser sends the click to what holds both ends, which is the dialog.
    await strip.get('.reviews__sheet').trigger('pointerdown');
    await strip.get('dialog').trigger('click');
    await settle();
    expect(strip.find('dialog').exists()).toBe(true);
    await strip.get('dialog').trigger('pointerdown');
    await strip.get('dialog').trigger('click');
    await settle();
    expect(strip.find('dialog').exists()).toBe(false);
});

test('asked for every review, the strip comes into view with the keyboard on it, however often it is asked', async () => {
    await open({ ask: ask({ do: 'list' }) });
    expect(document.activeElement).toBe(chevron().element);
    for (const at of [2, 3]) {
        (document.activeElement as HTMLElement).blur();
        vi.mocked(Element.prototype.scrollIntoView).mockClear();
        await strip.setProps({ ask: ask({ do: 'list' }, null, at) });
        await settle();
        expect(chevron().attributes('aria-expanded')).toBe('true');
        expect(document.activeElement).toBe(chevron().element);
        expect(vi.mocked(Element.prototype.scrollIntoView).mock.contexts).toEqual([strip.get('.strip__head').element]);
    }
});

/** Older reviews, `count` of them down from the one numbered `from`. */
const page = (from: number, count: number) =>
    Array.from({ length: count }, (_, i) => ({
        ...audits.clean.review, id: `audit-${String(from - i).padStart(12, '0')}`, seq: from - i, requested_at: 1_700_000_000 + from - i,
    }));

test('MORE stays where it was pressed while it reads, and while that fails', async () => {
    routes['/reviews/auto'] = () => paused;
    const newest = { reviews: page(100, 25), next_before: 76 };
    routes['/reviews'] = () => newest;
    await open({ ask: ask({ do: 'list' }) });
    let answer: (reply: Response) => void;
    routes['/reviews'] = () => new Promise<Response>((resolve) => (answer = resolve));
    await button('MORE')!.trigger('click');
    await settle();
    expect(button('READING…')).toBeDefined();
    answer!(refuse(500, 'disk'));
    await settle();
    expect(strip.text()).toContain('Could not read reviews: disk. Trying again.');
    expect(button('READING…')).toBeDefined(); // the press is still owed, and the next read pays it
    routes['/reviews'] = (query) => (query.has('before') ? { reviews: page(75, 3), next_before: null } : newest);
    await wait(5_000);
    expect(strip.find('[data-review="audit-000000000073"]').exists()).toBe(true);
    expect(button('READING…') ?? button('MORE')).toBeUndefined();
});

test('an offer has the session’s own reviews folded under it, also when there is nothing to review now', async () => {
    routes['/reviews/offer'] = () => offers[2].reply;
    await open({ ask: ask({ do: 'open', lineage }) });
    const its = strip.get<HTMLDetailsElement>('.reviews__its');
    expect(its.element.open).toBe(false);
    expect(its.get('summary').text()).toBe('Its reviews · 1');
    await its.get(`[data-review="${audit.review.id}"]`).trigger('click');
    await settle();
    expect(strip.get('.reviews__verdict').text()).toContain('2 defects found');
    await button('← BACK')!.trigger('click');
    await settle();
    expect(strip.get('.reviews__title').text()).toBe('Review Rename board');
});

test('the older ones of the session are read there too', async () => {
    routes['/reviews'] = (query) => (query.has('before') ? { reviews: page(75, 3), next_before: null } : { reviews: page(100, 25), next_before: 76 });
    await open({ ask: ask({ do: 'open', lineage }) });
    const its = strip.get('.reviews__its');
    expect(its.get('summary').text()).toBe('Its reviews · 25+');
    await its.findAll('button').find((one) => one.text() === 'MORE')!.trigger('click');
    await settle();
    expect(its.get('summary').text()).toBe('Its reviews · 28');
    expect(asked.at(-1)!.path).toBe('/reviews');
});

test('MORE that is pressed there while the list cannot be read says so, and brings the older ones later', async () => {
    const answers = (query: URLSearchParams) => (query.has('before') ? { reviews: page(75, 3), next_before: null } : { reviews: page(100, 25), next_before: 76 });
    routes['/reviews'] = answers;
    await open({ ask: ask({ do: 'open', lineage }) });
    routes['/reviews'] = () => refuse(500, 'disk');
    await wait(5_000);
    const its = strip.get('.reviews__its');
    expect(its.text()).toContain('Could not read its reviews: disk. Trying again.');
    const more = its.findAll('button').find((one) => one.text() === 'MORE')!;
    await more.trigger('click');
    await settle();
    expect(more.text()).toBe('READING…');
    routes['/reviews'] = answers;
    await wait(5_000);
    expect(its.get('summary').text()).toBe('Its reviews · 28');
    expect(its.text()).not.toContain('Could not read');
});

test('a session whose reviews were never read says so, and not that it has none', async () => {
    routes['/reviews'] = () => refuse(500, 'disk');
    await open({ ask: ask({ do: 'open', lineage }) });
    const its = strip.get('.reviews__its');
    expect([its.get('summary').text(), its.get('p').text()]).toEqual(['Its reviews', 'Could not read its reviews: disk. Trying again.']);
});

test('a session that was never reviewed has no such list', async () => {
    routes['/reviews'] = () => ({ reviews: [], next_before: null });
    await open({ ask: ask({ do: 'open', lineage }) });
    expect(strip.get('.reviews__title').text()).toBe('Review Rename board');
    expect(strip.find('.reviews__its').exists()).toBe(false);
});

test('MORE reads older reviews, and a report closes back to all that was read', async () => {
    const at = audit.review.seq + 100;
    routes['/reviews/auto'] = () => paused;
    routes['/reviews'] = (query) => {
        if (query.has('id')) return audit;
        return query.has('before') ? { reviews: page(at - 25, 3), next_before: null } : { reviews: page(at, 25), next_before: at - 24 };
    };
    await open({ ask: ask({ do: 'list' }) });
    const count = () => strip.findAll('[data-review]').length;
    expect(chevron().attributes('aria-expanded')).toBe('true');
    const before = count();
    await button('MORE')!.trigger('click');
    await settle();
    await settle();
    expect(count()).toBe(before + 3);
    expect(button('MORE')).toBeUndefined();
    await strip.findAll('[data-review]')[1]!.trigger('click');
    await settle();
    await button('CLOSE')!.trigger('click');
    await settle();
    expect(count()).toBe(before + 3);
});

test('with Adversarial review off an ask names the switch and is kept, and rows are links', async () => {
    routes['/reviews/auto'] = () => ({ ...busy, on: false, needs: ['adversarial_review'], now: null });
    await open({ reviews_on: false, ask: ask({ do: 'read', id: audit.review.id }) });
    expect(strip.text()).toContain('Adversarial review is off, so its reports cannot be read.');
    expect(strip.get('.strip__line a').attributes('href')).toBe('/settings.html#features');
    await chevron().trigger('click');
    await settle();
    expect(strip.findAll('.review-list li').every((one) => one.find('a').exists())).toBe(true);
    expect(paths()).toEqual(['/reviews/auto']);
    await strip.setProps({ reviews_on: true });
    await settle();
    expect(strip.get('dialog .reviews__title').text()).toContain('Rename board');
});

test('a bridge from before them says so and still has its reviews; one that stops answering keeps the last numbers', async () => {
    delete routes['/reviews/auto'];
    await open({ ask: ask({ do: 'list' }) });
    expect(head()).toContain('This bridge is older than they are.');
    expect(strip.find('[data-setting=auto_reviews]').exists()).toBe(false);
    expect(strip.find(`[data-review="${audit.review.id}"]`).exists()).toBe(true);
    routes['/reviews/auto'] = () => busy;
    await wait(AUTO_POLL_MS);
    expect(head()).toContain('/40');
    routes['/reviews/auto'] = () => {
        throw new TypeError('Failed to fetch');
    };
    await wait(AUTO_POLL_MS);
    expect(head()).toContain('/40');
    expect(strip.text()).toContain('Could not read them again');
});

test('a hidden page rests, and reads at once when the operator comes back', async () => {
    await open();
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    asked.length = 0;
    await wait(AUTO_POLL_MS * 4);
    expect(asked).toEqual([]);
    hidden.mockRestore();
    document.dispatchEvent(new Event('visibilitychange'));
    await settle();
    expect(paths()).toEqual(['/reviews/auto']);
});

test('markup in a title stays text', async () => {
    const title = '<img src=x onerror="alert(1)">';
    routes['/reviews/auto'] = () => ({
        ...busy, now: { ...busy!.now!, title }, recent: busy!.recent.map((row) => ({ ...row, title })),
    });
    await open({ ask: ask({ do: 'list' }) });
    expect(strip.find('img').exists()).toBe(false);
    expect(strip.text()).toContain(title);
});
