import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { PLAN_ASK_ABOUT_MAX } from '@tldrack/schemas/plan.ts';
import lead_reviews from '../../../schemas/tests/fixtures/lead-reviews.json';
import vectors from '../../../schemas/tests/fixtures/plan-vectors.json';
import PlanCard from '../../src/agent-rack/PlanCard.vue';
import { plan_card } from '../../src/agent-rack/plan-client.ts';
import { REVIEWS_REST_POLL_MS } from '../../src/agent-rack/review-client.ts';
import PlansPage from '../../src/plans/PlansPage.vue';
import { local_event_source, local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import { plans_bridge, type Mirrored } from '../plans-bridge.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn(), local_event_source: vi.fn(() => null) }));

afterEach(() => {
    vi.resetAllMocks();
    localStorage.clear();
});

const LEAD_STATE = { runs: [], models: { model: 'fable', worker_model: 'opus', families: ['haiku', 'sonnet', 'opus', 'fable'] } };

/** `old`: a bridge from before the light list, which sends every plan whole. */
async function plans(success = true, mirrored: Mirrored[] = [], old = false) {
    const requests: unknown[] = [];
    const served = plans_bridge(() => mirrored);
    served.now.old = old;
    vi.mocked(local_fetch).mockImplementation(async (input, init) => {
        const path = new URL(String(input), window.location.href).pathname;
        if (path === '/plans') return served.respond(input);
        if (path === '/plan/complete') {
            const request = JSON.parse(String(init?.body)) as { key: string; completed: boolean };
            requests.push(request);
            if (!success) return Response.json({ ok: false, error: 'no such plan on this bridge' }, { status: 404 });
            const at = mirrored.findIndex((plan) => plan.key === request.key);
            mirrored[at] = { ...mirrored[at], completed_at: request.completed ? 1_764_300_000 : null };
            return Response.json({ ok: true });
        }
        if (path === '/launch-directories')
            return Response.json({
                directories: [
                    { label: 'First', path: '/first' },
                    { label: 'Second', path: '/second' },
                ],
                default_path: '/first',
                bridge_path: '/first',
            });
        if (path === '/lead/state') return Response.json(LEAD_STATE);
        if (path === '/snapshot') return Response.json({ sessions: [], profiles: [] });
        if (path === '/decision-secret') return Response.json({ secret: 's'.repeat(32) });
        if (path === '/lead/launch') {
            requests.push(JSON.parse(String(init?.body)));
            return success
                ? Response.json({ ok: true, session: 'lead-1', profile: 'claude', run: null }, { status: 201 })
                : Response.json({ ok: false, error: 'No account' }, { status: 409 });
        }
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
    /** STEPS, on the tile of the plan in `file`. */
    const press_steps = async (file: string) => {
        await page.findAll('article').find((tile) => tile.get('.plans__meta b').text() === file)!.get('.plan__steps-btn').trigger('click');
        await flushPromises();
    };
    return { page, requests, served, press_steps };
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

/** One plan as the bridge mirrors it, nothing done yet. */
const NEW_PLAN = {
    key: 'bbbbbbbbbbbbbbbb',
    path: '/current/new.html',
    synced_at: 100,
    followers: [],
    has_page: true,
    plan: { ...vectors.base, title: 'New work' },
    view: { wave: {}, status: {}, progress: { done: 0, doing: 0, ready: 4, waiting: 0, dropped: 0, owed: 4 } },
};

test('START COORDINATOR sends nothing until RUN AS names a model, and says what started', async () => {
    const { page, requests } = await plans(true, [NEW_PLAN]);
    const start = page.get('button[title="Start a coordinator with this plan"]');
    await start.trigger('click');
    expect(start.attributes('aria-expanded')).toBe('true');
    expect(page.findAll('.plans__run-as button').map((button) => button.get('b').text())).toEqual(['Auto', 'Fable', 'Opus']);
    // The same button closes the row again, and so does Escape.
    await start.trigger('click');
    expect(page.find('.plans__run-as').exists()).toBe(false);
    await start.trigger('click');
    await start.trigger('keydown', { key: 'Escape' });
    expect(page.find('.plans__run-as').exists()).toBe(false);
    expect(requests).toEqual([]);
    await start.trigger('click');
    await page.findAll('.plans__run-as button')[2].trigger('click');
    await flushPromises();
    expect(requests).toEqual([{ profile: 'auto', plan: NEW_PLAN.key, model: 'opus', worker_model: 'opus' }]);
    expect(page.get('[role=status]').text()).toContain('Coordinator started as Opus: lead-1');
    expect(page.find('.plans__run-as').exists()).toBe(false);
});

test('a refused launch says why, and Auto sends no model', async () => {
    const { page, requests } = await plans(false, [NEW_PLAN]);
    await page.get('button[title="Start a coordinator with this plan"]').trigger('click');
    await page.get('.plans__run-as button').trigger('click');
    await flushPromises();
    expect(requests).toEqual([{ profile: 'auto', plan: NEW_PLAN.key }]);
    expect(page.get('[role=alert]').text()).toContain('Coordinator not started: No account');
});

test('plans sit under the directory they belong to, and each keeps its own DONE list', async () => {
    const at = (key: string, path: string, directory: string, done = false) => ({
        ...NEW_PLAN,
        key: key.repeat(16),
        path,
        directory,
        view: { ...NEW_PLAN.view, progress: { ...NEW_PLAN.view.progress, done: done ? 4 : 0 } },
    });
    const { page } = await plans(true, [
        at('a', '/work/web/docs/a.html', '/work/web'),
        at('b', '/work/api/docs/b.html', '/work/api'),
        at('c', '/work/web/docs/c.html', '/work/web', true),
        at('d', '/work/api/docs/d.html', '/work/api', true),
    ]);
    const groups = page.findAll('section.plans__group');
    expect(groups.map((group) => group.get('h2 b').text())).toEqual(['api', 'web']);
    expect(groups.map((group) => group.get('.plans__dir-path').text())).toEqual(['/work/api', '/work/web']);
    expect(groups[1].findAll('article').map((tile) => tile.get('.plans__meta b').text())).toEqual(['a.html', 'c.html']);
    const web_done = groups[1].get('details');
    (web_done.element as HTMLDetailsElement).open = true;
    await web_done.trigger('toggle');
    expect(page.findAll('details').map((done) => done.attributes('open') !== undefined)).toEqual([false, true]);
    (web_done.element as HTMLDetailsElement).open = false;
    await web_done.trigger('toggle');
    await page.get('input[type=search]').setValue('/work/api');
    expect(page.findAll('section.plans__group h2 b').map((name) => name.text())).toEqual(['api']);
    await page.get('input[type=search]').setValue('');
    expect(page.findAll('details').map((done) => done.attributes('open') !== undefined)).toEqual([false, false]);
});

test('search reveals completed plans, distinguishes no matches and closes an open RUN AS', async () => {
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
    expect(page.text()).toContain('RUN AS');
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
    expect(page.text()).not.toContain('RUN AS');
    await search.setValue('new work');
    expect(page.get('article').text()).toContain('new.html');
    await search.trigger('keydown', { key: 'Escape' });
    expect(page.findAll('article')).toHaveLength(2);
});

test('a tile has its count and what is moving, and its steps only once STEPS is pressed', async () => {
    const moving = { done: 1, doing: 1, ready: 2, waiting: 0, dropped: 0, owed: 4 };
    const other = { ...NEW_PLAN, key: 'c'.repeat(16), path: '/current/other.html' };
    for (const old of [false, true]) {
        const { page, served, press_steps } = await plans(true, [{ ...NEW_PLAN, view: { ...NEW_PLAN.view, progress: moving } }, { ...other }], old);
        const tile = () => page.findAll('article')[0]!;
        expect(tile().get('.plan__count').text()).toBe('1 / 4');
        expect(tile().get('[role=progressbar]').attributes('aria-valuenow')).toBe('1');
        expect(tile().get('.plans__meta').text()).toContain('1 doing · 2 ready');
        // The plan's own page needs no step, so it opens from a closed tile.
        expect(tile().get('.plan__out').attributes('href')).toContain(`/plan/page?plan=${NEW_PLAN.key}`);
        expect(page.find('.plan__chip').exists() || page.text().includes('Loading the steps')).toBe(false);
        expect(tile().get('.plan__steps-btn').attributes('aria-expanded')).toBe('false');
        await press_steps('new.html');
        expect(page.findAll('.plan__chip').map((chip) => chip.text().slice(1))).toEqual(vectors.base.steps.map(({ id }) => id));
        expect(tile().get('.plan__steps-btn').attributes('aria-expanded')).toBe('true');
        expect(served.asked()).toEqual(old ? ['list'] : ['list', NEW_PLAN.key]);
        await press_steps('new.html');
        expect(page.find('.plan__chip').exists()).toBe(false);
        page.unmount();
    }
});

test('steps that do not load are said on that tile alone, and the list and its buttons go on', async () => {
    const { page, served, press_steps } = await plans(true, [NEW_PLAN, { ...NEW_PLAN, key: 'c'.repeat(16), path: '/current/other.html' }]);
    served.now.forgot.add(NEW_PLAN.key);
    await press_steps('new.html');
    expect(page.findAll('.plan__foot').map((line) => line.text())).toEqual(['The steps did not load. Trying again.']);
    await press_steps('other.html');
    expect(page.findAll('.plan__chip')).toHaveLength(vectors.base.steps.length);
    await page.findAll('.plan__mark-btn').find((button) => button.text() === 'MARK COMPLETE')!.trigger('click');
    await flushPromises();
    expect(page.get('details').text()).toContain('DONE · 1');
    expect(page.findAll('article')).toHaveLength(2);
});

test('more plans than the 200 that were once the most are all drawn, and search finds the one pushed longest ago', async () => {
    const many = 230;
    const mirrored = Array.from({ length: many }, (_, at) => ({
        ...NEW_PLAN,
        key: at.toString(16).padStart(16, '0'),
        path: `/work/${at}/plan.html`,
        synced_at: 1000 - at,
    }));
    const { page, served } = await plans(true, mirrored);
    expect(page.findAll('article')).toHaveLength(many);
    expect(page.get('.plans__head .fui-tag').text()).toBe(String(many));
    expect(served.asked()).toEqual(['list']);
    await page.get('input[type=search]').setValue(`/work/${many - 1}/`);
    expect(page.findAll('article')).toHaveLength(1);
});

// ── what is offered before everything is read ───────────────────────────────

/** The page on a bridge that holds back what a test names, and has COORDINATOR run R7 on the plan when `run` says so. */
async function arriving(held: readonly string[], run = false) {
    const waiting = new Map(held.map((path) => [path, [] as (() => void)[]]));
    const stream = { listeners: new Map<string, (event: { data: string }) => void>(), closed: 0 };
    vi.mocked(local_event_source).mockImplementation(
        () =>
            ({
                addEventListener: (name: string, heard: (event: { data: string }) => void) => stream.listeners.set(name, heard),
                close: () => (stream.closed += 1),
            }) as unknown as EventSource
    );
    const mirror: Mirrored[] = [{ ...NEW_PLAN, followers: [LINEAGE] }];
    const served = plans_bridge(() => mirror);
    const lead = { ...LEAD_STATE, runs: run ? [{ ...RUN, plan_key: NEW_PLAN.key, plan_path: NEW_PLAN.path }] : [] };
    const row = { session: 'lead-1', state: 'busy', live: true, lineage: { id: LINEAGE } };
    vi.mocked(local_fetch).mockImplementation(async (input) => {
        const path = new URL(String(input), window.location.href).pathname;
        if (waiting.has(path)) await new Promise<void>((go) => waiting.get(path)!.push(go));
        if (path === '/plans') return served.respond(input);
        if (path === '/lead/state') return Response.json(lead);
        if (path === '/snapshot') return Response.json({ sessions: [row], profiles: [] });
        if (path === '/features') return Response.json({ features: [{ key: 'script_runner', on: true }] });
        return Response.json({}, { status: 404 });
    });
    const page = mount(PlansPage);
    await flushPromises();
    return {
        page,
        mirror,
        stream,
        arrive: async (path: string) => {
            const answers = waiting.get(path)!;
            waiting.delete(path);
            for (const go of answers) go();
            await flushPromises();
        },
        /** The tile's launch buttons, a disabled one in brackets, and who is said to be on it. */
        launch: () => {
            const buttons = page.findAll('.plans__acts button').filter((button) => button.text().includes('COORDINATOR'));
            const drawn = buttons.map((button) => (button.attributes('disabled') === undefined ? button.text() : `[${button.text()}]`));
            return [...drawn, ...(/on it: .*/.exec(page.get('.plans__meta').text()) ?? [])];
        },
    };
}
const LINEAGE = '11111111-1111-4111-8111-111111111111';
const LATE = ['/lead/state', '/snapshot', '/features'];

test('the list is drawn as soon as it is here, and no plan is offered a coordinator before all it stands on was read', async () => {
    for (const last of LATE) {
        for (const run of [false, true]) {
            const { page, arrive, launch } = await arriving(LATE, run);
            expect(page.findAll('article')).toHaveLength(1);
            expect(launch()).toEqual(['[START COORDINATOR]']);
            await page.get('.plans__acts button').trigger('click');
            expect(page.find('.plans__run-as').exists()).toBe(false);
            // MARK COMPLETE and FORGET stand on the plan alone.
            expect(page.get('.plan__mark-btn').attributes('disabled')).toBeUndefined();
            for (const path of LATE.filter((one) => one !== last)) await arrive(path);
            expect(launch()).toEqual([run && last !== '/lead/state' ? '[COORDINATOR R7]' : '[START COORDINATOR]']);
            await arrive(last);
            expect(launch()).toEqual([...(run ? ['[COORDINATOR R7]'] : ['START COORDINATOR', 'COORDINATOR+RUNNER']), 'on it: lead-1']);
            page.unmount();
        }
    }
});

test('before the first answer the page says that it reads, not that there is no plan', async () => {
    const { page, arrive, mirror } = await arriving(['/plans']);
    mirror.length = 0;
    expect(page.text()).toContain('Reading the plans');
    expect(page.text()).not.toContain('No plans yet');
    await arrive('/plans');
    expect(page.text()).toContain('No plans yet');
});

test('a hint moves the tile with no timer, and the page that is left holds no stream', async () => {
    const { page, mirror, stream } = await arriving([]);
    mirror[0] = { ...mirror[0], plan: { ...vectors.base, title: 'Pushed again' } };
    stream.listeners.get('changed')!({ data: JSON.stringify({ domain: 'plans', epoch: '0123456789abcdef', rev: 1 }) });
    await flushPromises();
    expect(page.get('.plan__title').text()).toContain('Pushed again');
    expect(stream.closed).toBe(0);
    page.unmount();
    expect(stream.closed).toBe(1);
});

// ── a run's reviews ─────────────────────────────────────────────────────────

const REVIEWED_PLAN = lead_reviews.plan;
/** What a poll or a press brought, the reviews' own chunks included. */
async function settle(): Promise<void> {
    await flushPromises();
    await vi.dynamicImportSettled();
    await flushPromises();
}
const RUN = {
    id: 'R7',
    title: 'Labels',
    state: 'open',
    lead_session: 'lead-1',
    lead_live: true,
    profile: null,
    plan_path: REVIEWED_PLAN.path,
    plan_key: REVIEWED_PLAN.key,
    created_at: 1,
    steps: [],
    decisions: [],
};

/** The page on a bridge whose switches, plan, runs and answer to a launch a test can move between two polls. */
async function reviewing(start: { on?: boolean; runs?: unknown[]; confirms?: boolean; old?: boolean } = {}) {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    const bridge = {
        on: start.on ?? true,
        runs: start.runs ?? [],
        confirms: start.confirms ?? true,
        plan: structuredClone(REVIEWED_PLAN) as Mirrored,
        models: LEAD_STATE.models,
        launches: [] as { body: Record<string, any>; secret: string | null }[],
    };
    const served = plans_bridge(() => [bridge.plan]);
    served.now.old = start.old ?? false;
    vi.mocked(local_fetch).mockImplementation(async (input, init) => {
        const path = new URL(String(input), window.location.href).pathname;
        if (path === '/plans') return served.respond(input);
        if (path === '/lead/state') return Response.json({ runs: bridge.runs, models: bridge.models });
        if (path === '/snapshot') return Response.json({ sessions: [], profiles: [] });
        if (path === '/features')
            return Response.json({
                features: [{ key: 'script_runner', on: true }],
            });
        // No login, so nothing can run: the choice is still the operator's to make, and each review would say why it did not.
        if (path === '/reviews/capability') return Response.json({ state: 'unavailable', reason: bridge.on ? 'no_login' : 'off' });
        if (path === '/reviews') return Response.json({ reviews: [], next_before: null });
        if (path === '/decision-secret') return Response.json({ secret: 's'.repeat(32) });
        if (path === '/lead/launch') {
            const body = JSON.parse(String(init?.body));
            bridge.launches.push({ body, secret: new Headers(init?.headers).get('X-VC-Decision-Secret') });
            const reviews = bridge.confirms ? { reviews: body.reviews } : {};
            return Response.json({ ok: true, session: 'lead-1', profile: 'claude', run: null, ...reviews }, { status: 201 });
        }
        return Response.json({}, { status: 404 });
    });
    const page = mount(PlansPage);
    await settle();
    const poll = async (ms = 4000) => {
        await vi.advanceTimersByTimeAsync(ms);
        await settle();
    };
    const open = (runner = false) => page.findAll('.plans__acts button').find((one) => one.text() === (runner ? 'COORDINATOR+RUNNER' : 'START COORDINATOR'))!;
    const press_open = async (runner = false) => {
        await open(runner).trigger('click');
        await settle();
    };
    const tick = (name: string, on = true) => page.get(`.launch-reviews input[${name === 'final' ? 'name' : 'value'}="${name}"]`).setValue(on);
    const as = (label: string) => page.findAll('.plans__btn--choice').find((one) => one.get('b').text() === label)!;
    const confirm = () => page.find('.plans__confirm');
    return { page, bridge, served, poll, press_open, tick, as, confirm };
}
afterEach(() => vi.useRealTimers());

test('with reviews off no choice is drawn, and a run already given some still says what they came to, with no link', async () => {
    const { page, press_open } = await reviewing({ on: false });
    await press_open();
    expect(page.find('.launch-reviews').exists()).toBe(false);
    expect(page.text()).not.toMatch(/review/i);
    const given = await reviewing({ on: false, runs: [{ ...RUN, reviews: lead_reviews.states[1]!.reviews }] });
    expect(given.page.get('.plan-reviews').text()).toContain('1 confirmed defect');
    expect(given.page.find('.plan-reviews a').exists()).toBe(false);
});

test('nothing is ticked at first, and a launch with nothing ticked starts at once as manual only', async () => {
    for (const runner of [false, true]) {
        const { page, bridge, press_open, as } = await reviewing();
        await press_open(runner);
        const boxes = page.findAll('.launch-reviews input');
        expect(boxes.map((box) => (box.element as HTMLInputElement).checked)).toEqual([false, false, false, false]);
        expect(page.get('.launch-reviews summary').text()).toContain('none, manual only');
        expect(page.find('.plans__scope').exists()).toBe(false);
        await as('Auto').trigger('click');
        await flushPromises();
        expect(bridge.launches).toEqual([
            { body: { profile: 'auto', plan: REVIEWED_PLAN.key, ...(runner ? { runner_trial: true } : {}) }, secret: 's'.repeat(32) },
        ]);
    }
});

test('a plan pushed while its reviews are chosen holds the launch until its steps are read again, then asks anew', async () => {
    const { page, bridge, served, poll, press_open, tick, as, confirm } = await reviewing();
    served.hold();
    await press_open();
    // Nothing can be ticked before the steps are here, and a launch with none does not wait for them.
    expect(page.get('.launch-reviews').text()).toContain('Loading the steps');
    expect(page.get('.launch-reviews input[name=final]').attributes('disabled')).toBeDefined();
    expect(as('Opus').attributes('disabled')).toBeUndefined();
    served.release();
    await settle();
    await tick('1.2');
    await as('Opus').trigger('click');
    expect(confirm().exists()).toBe(true);

    served.hold();
    bridge.plan.synced_at += 1;
    bridge.plan.plan.steps[1].title = 'Another aim';
    await poll();
    // The question is about a plan that is not there any more, and what the new one says is not here yet: no press starts anything.
    const held_back = (why: string) => {
        expect(confirm().exists()).toBe(false);
        expect(page.get('.plans__refusal').text()).toContain(why);
        expect(as('Opus').attributes('disabled')).toBeDefined();
        expect((page.get('.launch-reviews input[value="1.2"]').element as HTMLInputElement).checked).toBe(true);
    };
    held_back('being read again');
    served.now.bodies_down = true;
    bridge.plan.synced_at += 1;
    await poll();
    held_back('did not load');
    served.now.bodies_down = false;
    served.release();
    await poll();
    expect(page.get('.plans__scope').text()).toContain('Another aim');
    expect(page.get('.plans__scope').text()).toContain('pick RUN AS again');
    expect(confirm().exists()).toBe(false);
    await as('Opus').trigger('click');
    await confirm().trigger('click');
    await flushPromises();
    expect(bridge.launches.map(({ body }) => body.reviews.plan_version)).toEqual([bridge.plan.synced_at]);
});

test('on an older bridge the reviews are chosen and bound the same way, and nothing more is asked for', async () => {
    const { page, bridge, served, poll, press_open, tick, as, confirm } = await reviewing({ old: true });
    await press_open();
    await tick('1.2');
    await as('Opus').trigger('click');
    bridge.plan.synced_at += 1;
    await poll();
    expect(confirm().exists()).toBe(false);
    expect(page.get('.plans__scope').text()).toContain('pick RUN AS again');
    await as('Opus').trigger('click');
    await confirm().trigger('click');
    await flushPromises();
    expect(bridge.launches[0]!.body.reviews.plan_version).toBe(bridge.plan.synced_at);
    expect(new Set(served.asked())).toEqual(new Set(['list']));

    // The bridge is upgraded under a choice, and the plan does not load from the new one: no press starts a run without the reviews.
    await press_open();
    await tick('final');
    served.now.old = false;
    served.now.bodies_down = true;
    await poll();
    await as('Opus').trigger('click');
    await flushPromises();
    expect(page.get('.plans__refusal').text()).toContain('did not load');
    expect(bridge.launches).toHaveLength(1);
});

test('either launch says exactly what may run and the most it can use before it can be confirmed, then sends that', async () => {
    for (const runner of [false, true]) {
        const { page, bridge, press_open, tick, as, confirm } = await reviewing();
        await press_open(runner);
        await tick('1.3');
        await tick('1.2');
        await tick('final');
        await page.get('.launch-reviews select').setValue(1);
        const scope = page.get('.plans__scope').text();
        for (const part of ['At most 4 reviews and $8.00', 'Step 1.2', 'Step 1.3', 'up to 1 more', 'The whole run', 'model opus', '5 minutes', 'your own Claude login', 'billed if extra usage is on', 'refuses near the limit', 'switching extra usage off'])
            expect(scope).toContain(part);
        expect(confirm().exists()).toBe(false);
        await as('Opus').trigger('click');
        await flushPromises();
        expect(bridge.launches).toEqual([]);
        expect(confirm().text()).toBe('START ON Opus WITH AT MOST 4 REVIEWS?');
        await confirm().trigger('click');
        await flushPromises();
        expect(bridge.launches).toHaveLength(1);
        const [{ body, secret }] = bridge.launches as [(typeof bridge.launches)[0]];
        expect(secret).toBe('s'.repeat(32));
        expect(body.runner_trial).toBe(runner ? true : undefined);
        expect(body.reviews).toEqual({
            plan_version: REVIEWED_PLAN.synced_at,
            steps: ['1.2', '1.3'],
            final: true,
            model: 'opus',
            calls_max: 4,
            list_usd_max: 2,
            wait_seconds: 300,
        });
        expect(page.get('[role=status]').text()).toContain('At most 4 reviews and $8.00');
        // The next launch starts from nothing again.
        await press_open(runner);
        expect(page.get('.launch-reviews summary').text()).toContain('none, manual only');
    }
});

test('any change takes the confirmation back: a tick, the extra reviews, another model, the other button, a new push', async () => {
    const { page, bridge, poll, press_open, tick, as, confirm } = await reviewing();
    await press_open();
    await tick('1.2');
    const arm = async (label = 'Opus') => {
        await as(label).trigger('click');
        expect(confirm().text()).toContain(`START ON ${label}`);
    };
    await arm();
    await tick('final');
    expect(confirm().exists()).toBe(false);
    await arm();
    await page.get('.launch-reviews select').setValue(2);
    expect(confirm().exists()).toBe(false);
    await arm();
    // Another model asks again for that one; the same one again takes the question back.
    await arm('Fable');
    await as('Fable').trigger('click');
    expect(confirm().exists()).toBe(false);
    await arm();
    bridge.plan.synced_at += 1;
    await poll();
    expect(confirm().exists()).toBe(false);
    expect(page.get('.plans__scope').text()).toContain('pick RUN AS again');
    await arm();
    bridge.models = { ...bridge.models, worker_model: 'sonnet' };
    await poll();
    expect(confirm().exists()).toBe(false);
    await arm();
    await press_open(true);
    expect(confirm().exists()).toBe(false);
    expect(page.find('.plans__scope').exists()).toBe(false);
    expect(bridge.launches).toEqual([]);
});

test('a ticked step the plan finishes stays ticked, says why, and holds the launch until it is unticked', async () => {
    const { page, bridge, poll, press_open, tick, as, confirm } = await reviewing();
    await press_open();
    await tick('1.2');
    await tick('1.3');
    await as('Opus').trigger('click');
    bridge.plan.synced_at += 1;
    bridge.plan.plan.steps[1].state = 'done';
    bridge.plan.plan.steps[1].done = { at: '2026-12-21', note: 'PR 2' };
    await poll();
    expect(confirm().exists()).toBe(false);
    expect(page.get('.plans__refusal').text()).toContain('step 1.2 is done');
    expect(as('Opus').attributes('disabled')).toBeDefined();
    await tick('1.2', false);
    expect(page.find('.plans__refusal').exists()).toBe(false);
    expect(page.find('.launch-reviews input[value="1.2"]').exists()).toBe(false);
    await as('Opus').trigger('click');
    await confirm().trigger('click');
    await flushPromises();
    expect(bridge.launches[0]!.body.reviews).toMatchObject({ plan_version: bridge.plan.synced_at, steps: ['1.3'], final: false, calls_max: 1 });
});

test('switching reviews off forgets what was ticked, so switching them on again starts from none', async () => {
    const { page, bridge, poll, press_open, tick, as, confirm } = await reviewing();
    await press_open();
    await tick('final');
    await as('Opus').trigger('click');
    bridge.on = false;
    await poll(REVIEWS_REST_POLL_MS);
    expect(confirm().exists()).toBe(false);
    expect(page.find('.launch-reviews').exists()).toBe(false);
    bridge.on = true;
    await poll(REVIEWS_REST_POLL_MS);
    expect(page.get('.launch-reviews summary').text()).toContain('none, manual only');
});

test('a bridge that does not confirm the reviews is said, beside the coordinator it started', async () => {
    const { page, press_open, tick, as, confirm } = await reviewing({ confirms: false });
    await press_open();
    await tick('final');
    await as('Auto').trigger('click');
    await confirm().trigger('click');
    await flushPromises();
    const said = page.get('[role=alert]').text();
    expect(said).toContain('Coordinator started: lead-1');
    expect(said).toContain('did not confirm the reviews');
});

test('no more than the limit can be ticked', async () => {
    const { page, bridge, poll, press_open, tick } = await reviewing();
    const more = [6, 7, 8].map((n) => ({ ...bridge.plan.plan.steps[2], id: `1.${n}`, title: `Invented step 1.${n}` }));
    bridge.plan.plan.steps.push(...more);
    bridge.plan.synced_at += 1;
    await poll();
    await press_open();
    for (const id of ['1.2', '1.3', '1.5', '1.6', '1.7']) await tick(id);
    expect(page.get('.launch-reviews input[value="1.8"]').attributes('disabled')).toBeDefined();
    expect(page.get('.launch-reviews input[name=final]').attributes('disabled')).toBeDefined();
    expect(page.find('.launch-reviews select').exists()).toBe(false);
    await tick('1.7', false);
    expect(page.get('.launch-reviews input[name=final]').attributes('disabled')).toBeUndefined();
});

test('the plan shows each review of its run and links a stored one to the findings page; a run nobody told of is not called manual', async () => {
    const [, defect] = lead_reviews.states;
    const { page, bridge, poll } = await reviewing({ runs: [{ ...RUN, reviews: defect!.reviews }] });
    expect(page.get('[data-target="1.2"]').text()).toContain('1 confirmed defect');
    const link = page.get('[data-target="1.2"] a');
    expect(link.text()).toBe('REPORT');
    expect(new URL(link.attributes('href')!).hash).toBe('#review=audit-000000000001');
    expect(new URL(link.attributes('href')!).pathname).toMatch(/findings\.html$/);
    expect(link.attributes('target')).toBe('tldrack-findings');
    expect(page.get('[data-target="1.3"] a').text()).toBe('DETAILS');
    bridge.runs = [{ ...RUN, reviews: null }];
    await poll();
    expect(page.get('.plan-reviews').text()).toContain('Manual only');
    bridge.runs = [RUN];
    await poll();
    expect(page.get('.plan-reviews').text()).toContain('does not say');
    expect(page.get('.plan-reviews').text()).not.toMatch(/manual/i);
});

test('reviews that were chosen and not bound are said on the card, with reviews switched off too', async () => {
    const run = { ...RUN, reviews: null, reviews_unbound: 'they were chosen for another plan' } as never;
    const props = { card: plan_card({ run, own_step: null, plan: null })!, origin: 'http://localhost' };
    for (const reviews_on of [true, false]) {
        const view = mount(PlanCard, { props: { ...props, reviews_on } });
        await settle();
        expect(view.get('.plan-reviews__unbound').text()).toMatch(/do not apply to this run: they were chosen for another plan$/);
        expect(view.get('.plan-reviews__unbound').classes()).toContain('plan-reviews--warn');
        expect(view.get('.plan-reviews').text()).not.toMatch(/manual/i);
    }
});

test('a run whose document is no tldrack plan has its reviews on its card too', async () => {
    const { reviews } = lead_reviews.states.find(({ note }) => note.startsWith('use past the limit'))!;
    const card = plan_card({ run: { ...RUN, reviews } as never, own_step: null, plan: null })!;
    const view = mount(PlanCard, { props: { card, origin: 'http://localhost', reviews_on: true } });
    await settle();
    expect(view.get('.plan-reviews__head').classes()).toContain('plan-reviews--warn');
    expect(view.get('[data-target="final"] a').attributes('href')).toMatch(/\/findings\.html#review=audit-000000000008$/);
});

test('MARK COMPLETE moves an unfinished plan to DONE in one press, and REOPEN brings it back', async () => {
    const { page, requests } = await plans(true, [{ ...NEW_PLAN, completed_at: null }]);
    const mark = () => page.get('.plan__mark-btn');
    expect(mark().text()).toBe('MARK COMPLETE');
    await mark().trigger('click');
    await flushPromises();
    expect(requests).toEqual([{ key: NEW_PLAN.key, completed: true }]);
    expect(page.get('[role=status]').text()).toContain('Marked new.html complete');
    expect(page.find('[aria-label="Plans still running"]').exists()).toBe(false);
    expect(page.get('details').text()).toContain('DONE · 1');
    expect(page.get('details article').text()).toMatch(/marked complete .+ · 4 steps not done/);
    expect(mark().text()).toBe('REOPEN');
    await mark().trigger('click');
    await flushPromises();
    expect(requests.at(-1)).toEqual({ key: NEW_PLAN.key, completed: false });
    expect(page.get('[aria-label="Plans still running"]').text()).toContain('new.html');
    expect(page.get('.plans__dir').text()).toContain('IN PROGRESS · 1');
    expect(page.text()).not.toContain('marked complete');
});

test('a refused mark says why, and a bridge that keeps no mark draws no button', async () => {
    const { page } = await plans(false, [{ ...NEW_PLAN, completed_at: null }]);
    await page.get('.plan__mark-btn').trigger('click');
    await flushPromises();
    expect(page.get('[role=alert]').text()).toContain('Plan not marked complete: no such plan on this bridge');
    const older = await plans(true, [NEW_PLAN], true);
    expect(older.page.find('.plan__mark-btn').exists()).toBe(false);
});

test('a plan whose body is on its way has its head and its page, and the page stays open when the chart comes', async () => {
    HTMLDialogElement.prototype.showModal = vi.fn();
    const { plan, view, ...row } = { ...NEW_PLAN, has_page: true, completed_at: null };
    const listed = { ...row, revision: 'r-1', title: plan.title, progress: view.progress };
    const card = (failed: boolean) => plan_card({ run: null, own_step: null, plan: null, unread: { row: listed, failed } })!;
    const shown = mount(PlanCard, { props: { card: card(false), origin: 'http://localhost' }, attachTo: document.body });
    expect(shown.get('.plan__title').text()).toContain(plan.title);
    expect(shown.get('.plan__count').text()).toBe(`${view.progress.done} / ${view.progress.owed}`);
    expect(shown.get('[role=status]').text()).toBe('Loading the steps…');
    expect(shown.find('.plan__chart').exists()).toBe(false);
    expect(shown.text()).not.toContain('Not a tldrack plan');
    await shown.get('.plan__mark-btn').trigger('click');
    expect(shown.emitted('complete')).toEqual([[{ key: row.key, completed: true }]]);
    await shown.get('.plan__title').trigger('click');
    const page = shown.get('iframe').element;
    await shown.setProps({ card: card(true) });
    expect(shown.get('[role=status]').text()).toContain('Trying again');
    await shown.setProps({ card: plan_card({ run: null, own_step: null, plan: { ...row, plan, view } as never })! });
    expect(shown.find('[role=status]').exists()).toBe(false);
    expect(shown.find('.plan__chart').exists()).toBe(true);
    expect(shown.get('iframe').element).toBe(page);
    shown.unmount();
});
