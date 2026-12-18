import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { PLAN_ASK_ABOUT_MAX } from '@tldrack/schemas/plan.ts';
import vectors from '../../../schemas/tests/fixtures/plan-vectors.json';
import PlansPage from '../../src/plans/PlansPage.vue';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn() }));

afterEach(() => {
    vi.resetAllMocks();
    localStorage.clear();
});

async function plans(success = true, mirrored: unknown[] = []) {
    const requests: unknown[] = [];
    vi.mocked(local_fetch).mockImplementation(async (input, init) => {
        const path = new URL(String(input), window.location.href).pathname;
        if (path === '/plans') return Response.json({ plans: mirrored });
        if (path === '/launch-directories')
            return Response.json({
                directories: [
                    { label: 'First', path: '/first' },
                    { label: 'Second', path: '/second' },
                ],
                default_path: '/first',
                bridge_path: '/first',
            });
        if (path === '/plan/ask') {
            requests.push(JSON.parse(String(init?.body)));
            return success
                ? Response.json({ ok: true, session: 'planner', started: true, text: 'plan', cwd: '/second' })
                : Response.json({ ok: false, error: 'Busy', text: 'Draft to copy' }, { status: 409 });
        }
        return Response.json({}, { status: 404 });
    });
    const page = mount(PlansPage);
    await flushPromises();
    return { page, requests };
}

test('a long paste stays intact and cannot launch an agent until it fits and is confirmed', async () => {
    const { page, requests } = await plans();
    expect(page.text()).toContain('No plans yet');
    await page.get('button[title*="write a new plan"]').trigger('click');
    await flushPromises();
    const box = page.get('textarea');
    const long = 'x'.repeat(PLAN_ASK_ABOUT_MAX + 1);
    await box.setValue(long);
    expect(box.element.value).toBe(long);
    expect(page.get('[role=alert]').text()).toContain('1 too many');
    await box.trigger('keydown', { key: 'Enter', ctrlKey: true });
    expect(page.get('button[type=submit]').attributes('disabled')).toBeDefined();
    await box.setValue('   First line\nSecond line  ');
    await page.findAll('select')[1].setValue('/second');
    await box.trigger('keydown', { key: 'Enter' });
    await box.trigger('keydown', { key: 'Enter', ctrlKey: true });
    expect(requests).toEqual([]);
    expect(page.get('button[type=submit]').classes()).toContain('plans__send--armed');
    await page.get('form').trigger('submit');
    await flushPromises();
    expect(requests).toEqual([{ kind: 'new', about: 'First line\nSecond line', new_session: { cwd: '/second' } }]);
    expect(page.get('[role=status]').text()).toContain('Started planner');
    expect(localStorage.getItem('tldrack:plans-ask-directory')).toBe('/second');
});

test('changing the request disarms a pending launch and a rejected import leaves the draft available', async () => {
    const { page, requests } = await plans(false);
    await page.get('button[title*="write a new plan"]').trigger('click');
    await page.get('textarea').setValue('Design');
    await page.get('form').trigger('submit');
    await page.get('button[title*="convert a plan"]').trigger('click');
    await flushPromises();
    await page.get('input[type=text]').setValue(' guide.md ');
    await page.get('form').trigger('submit');
    expect(requests).toEqual([]);
    await page.get('form').trigger('submit');
    await flushPromises();
    expect(requests).toEqual([{ kind: 'import', path: 'guide.md', new_session: { cwd: '/first' } }]);
    expect(page.get('[role=alert]').text()).toContain('Busy');
    expect(page.get('.plans__line').text()).toBe('Draft to copy');
    await page.get('button.plans__copy').trigger('click');
    expect(page.get('[role=alert]').text()).toContain('by hand');
});

test('search reveals completed plans, distinguishes no matches and cancels an armed launch', async () => {
    const mirrored = [false, true].map((done) => ({
        key: done ? 'aaaaaaaaaaaaaaaa' : 'bbbbbbbbbbbbbbbb',
        path: done ? '/archive/old.html' : '/current/new.html',
        synced_at: 100,
        followers: [],
        has_page: true,
        plan: { ...vectors.base, title: done ? 'Archived work' : 'New work' },
        view: {
            wave: {},
            status: {},
            progress: { done: done ? 4 : 0, doing: 0, ready: done ? 0 : 4, waiting: 0, dropped: 0, owed: 4 },
        },
    }));
    const { page } = await plans(true, mirrored);
    const search = page.get('input[type=search]');
    expect(page.get('details').attributes('open')).toBeUndefined();
    await page.get('button[title="Start a coordinator with this plan"]').trigger('click');
    expect(page.text()).toContain('START NOW?');
    await search.setValue('/ARCHIVE');
    expect(page.get('details').attributes('open')).toBeDefined();
    expect(page.get('article').text()).toContain('Archived work');
    expect(page.text()).toContain('1 of 2');
    await search.setValue('no results');
    expect(page.get('[role=status]').text()).toContain('No plans match');
    expect(page.find('article').exists()).toBe(false);
    await page.get('button[aria-label="Clear search"]').trigger('click');
    expect(page.findAll('article')).toHaveLength(2);
    expect(page.get('details').attributes('open')).toBeUndefined();
    expect(page.text()).not.toContain('START NOW?');
    await search.setValue('new work');
    expect(page.get('article').text()).toContain('new.html');
    await search.trigger('keydown', { key: 'Escape' });
    expect(page.findAll('article')).toHaveLength(2);
});
