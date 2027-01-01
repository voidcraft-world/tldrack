/**
 * Journey: the page loads. On an empty sealed rack the page answers, the rack mounts, it offers a
 * new session, and it stays clean: no console error, no failed request, no dialog. The PLAYBOOKS page is off on a new
 * rack: it says so, and the rack draws no button for it until its switch is on. The findings page draws a tab for each
 * section that is on, its address opens one, and a tab asks the bridge only while it is shown.
 *
 * The planted break: `throw` at the top of `mount_rack_window` in `src/agent-rack/mount.ts` fails
 * this at "the rack mounts" and leaves a screenshot under `ui/output/e2e/`.
 *
 * Then how the browser speed case reads a late answer (`speed-browser.ts`): a LEAD's card whose state is held back, and a refresh
 * of PLANS that waits for the same route, beside one that is slow to read its own plans. The planted break: `requests` in
 * `speed-trace.ts` taken only from those that began after the press fails this at "the late answer is in the card's wait". These
 * are recorded with the journey's own rack page closed: owned by `trace_of` below — see the note there.
 *
 * Last, the 3D view, which waits for the terminal (`src/agent-rack/terminal-first.ts`). The planted break: `terminal_first.no_terminal()`
 * in `AgentRackWindow.vue` called for a payload with no session that is not `reachable` starts it before the terminal, and fails
 * "the 3D view comes after the terminal" at "cold".
 *
 * `+ NEW` here is the rack's create button. The sealed rack has one launch profile, so the button
 * reads `+ <start directory>` and opens a LAUNCH row of profile chips; the literal `+ NEW` chip is
 * what a bridge with no profiles shows (`AgentRackComponent.vue` `launch_chips`).
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { after, before, describe, test } from 'node:test';
import type { Browser, Page } from 'playwright';
import { CAP_MS } from '../../src/agent-rack/terminal-first.ts';
import { RACK_PREFS_KEY } from '../../src/config/rack-prefs.ts';
import { FINDINGS_PAGE, PLANS_PAGE, PLAYBOOKS_PAGE, SETTINGS_PAGE } from '../../src/config/pages.ts';
import { MESSAGE_TERMINAL_ATTACHED } from '../../src/events/messages.ts';
import {
    UI_TIMEOUT_MS, come_back, launched_lead, open_blank, open_page, open_rack, push_plan, select_row, session_row, set_feature, snapshot, spawn_shell, stall_reads, start_rack,
    stop_rack, terminal_ready, watch, type Rack,
} from './harness.ts';
import { check_scene, next_refreshes, open_context, press_to_paint, record_trace } from './speed-browser.ts';

/** How long the mounted page must stay clean: past one tick of the rack's slowest steady poll
 *  (3 s, the devices section), so a poll that errors is seen. */
const QUIET_MS = 5_000;

/** How long an answer is held back: far past a poll of the sealed rack, and short of the page's own limit for one (2.5 s). */
const LATE_MS = 1_000;
const DECISION = 'Which store keeps the ledger';
const PLAN = (JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8')) as { base: unknown }).base;

describe('the page loads', () => {
    let rack: Rack;
    let page: Page;
    let browser: Browser;

    before(async () => {
        rack = await start_rack({ scene: true }); // the page as a new operator gets it
    });
    after(async () => {
        await stop_rack();
    });

    test(`the page answers on the status port`, async () => {
        const response = await fetch(rack.url);
        assert.equal(response.status, 200);
        assert.match(response.headers.get('content-type') ?? '', /^text\/html/);
        const html = await response.text();
        // The built page, not the bridge's "the page is not built" answer (bridge ui_static.py).
        assert.match(html, /<div id="app"><\/div>/);
        assert.match(html, /<script type="module"[^>]* src="\.\/assets\/[^"]+\.js"/);
        page = await open_rack();
    });

    test('the rack mounts', async () => {
        await page
            .locator('#app .rack-window')
            .waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS })
            .catch((error: Error) => {
                // A mount that throws leaves `#app` empty; say what the page threw, not only that it timed out.
                throw new Error(`the rack did not mount: ${[error.message.split('\n')[0], ...watch(page).console_errors].join('\n  ')}`);
            });
        await page.getByText('No tmux sessions').waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
    });

    test('an empty rack offers + NEW', async () => {
        assert.deepEqual((await snapshot()).sessions, []);
        const create = page.getByRole('button', { name: /^New session in / });
        await create.waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        assert.ok(await create.isEnabled(), 'the create button is disabled');
        // Opening the LAUNCH row starts nothing: a session starts only when a chip is pressed.
        await create.click();
        const shell = page.locator('.rack__chip', { hasText: 'SHELL' });
        await shell.waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        assert.ok(await shell.isEnabled(), 'the SHELL chip is not launchable');
        assert.deepEqual((await snapshot()).sessions, [], 'opening the LAUNCH row started a session');
    });

    test('PLAYBOOKS is off until its switch is on, then stands beside PLANS and opens an empty page', async () => {
        const controls = page.getByRole('group', { name: 'View controls' });
        await controls.getByRole('button', { name: 'PLANS' }).waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        const names = async (): Promise<string[]> => (await controls.getByRole('button').allInnerTexts()).map((name) => name.trim().toUpperCase());
        const off = await open_page(PLAYBOOKS_PAGE);
        await off.getByText('Playbooks are off.').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await off.getByRole('link', { name: 'Settings → Features' }).getAttribute('href'), `${rack.url}${SETTINGS_PAGE}#features`);
        assert.ok(!(await names()).includes('PLAYBOOKS'), 'the button is drawn with the switch off');

        await set_feature('playbooks', true);
        // Both pages read the switch again when the operator comes back to them.
        for (const open of [page, off]) await come_back(open);
        await off.getByText('No playbooks yet.').waitFor({ timeout: UI_TIMEOUT_MS });
        const button = controls.getByRole('button', { name: 'PLAYBOOKS' });
        await button.waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        const drawn = await names();
        assert.equal(drawn[drawn.indexOf('PLANS') + 1], 'PLAYBOOKS');
        const [opened] = await Promise.all([page.waitForEvent('popup'), button.click()]);
        await opened.getByText('No playbooks yet.').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(opened.url(), `${rack.url}${PLAYBOOKS_PAGE}`);
        assert.deepEqual(watch(off).problems(), []);
        await opened.close();
        await off.close();
    });

    test('the findings page has a tab for each section that is on, and a hash opens one', async () => {
        const findings = await open_page(`${FINDINGS_PAGE}#lessons`);
        const names = async (): Promise<string[]> => (await findings.getByRole('tab').allInnerTexts()).map((name) => name.trim());
        const section = (name: string) => findings.getByRole('tabpanel', { name, exact: true }).waitFor({ timeout: UI_TIMEOUT_MS });
        await findings.getByText('LESSONS is off.').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual(await names(), []);

        await set_feature('shared_memory', true);
        await come_back(findings);
        await findings.getByRole('tab', { name: 'MEMORY' }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual(await names(), ['FINDINGS', 'MEMORY']);

        for (const key of ['lead_lessons', 'adversarial_review', 'script_runner']) await set_feature(key, true);
        await come_back(findings);
        await section('LESSONS');
        assert.deepEqual(await names(), ['FINDINGS', 'LESSONS', 'REVIEWS', 'MEMORY', 'TRIAL', 'SCRIPT RUNS']);
        // Each is the rack's own section, open without a press. TRIAL is not here: a new rack has no ledger, and says so with a 503.
        const asked: string[] = [];
        findings.on('request', (request) => asked.push(new URL(request.url()).pathname));
        for (const [tab, words] of [
            ['LESSONS', 'No finished run to reflect on.'],
            ['REVIEWS', 'None yet. Start one with REVIEW on a finished session’s row in the rack.'],
            ['MEMORY', 'No observations yet. ALL shows every key.'],
        ] as const) {
            await findings.getByRole('tab', { name: tab }).click();
            await findings.getByText(words).waitFor({ timeout: UI_TIMEOUT_MS });
        }
        assert.deepEqual(asked.filter((path) => path.startsWith('/script-runs') || path.startsWith('/ledger')), [], 'a tab that is not shown asks nothing');
        await findings.getByRole('tab', { name: 'SCRIPT RUNS' }).click();
        await findings.getByText('No script has run since the bridge started.').waitFor({ timeout: UI_TIMEOUT_MS });
        await section('SCRIPT RUNS');
        assert.equal(new URL(findings.url()).hash, '#script-runs');
        assert.deepEqual(watch(findings).problems(), []);
        await findings.close();
        for (const key of ['shared_memory', 'lead_lessons', 'adversarial_review', 'script_runner']) await set_feature(key, false);
    });

    test('watch saw no console error, no failed request and no dialog', async () => {
        await page.waitForTimeout(QUIET_MS);
        assert.deepEqual(watch(page).problems(), []);
    });

    /** A trace is of the whole browser, and `speed-trace.ts` counts every page in it: this journey's own rack, which draws the 3D
     *  view, was close to a second of "busy" in a wait that was not its own. So it is put away first, and `trace_of` holds that. */
    test('the rack page is put away before anything is recorded', async () => {
        browser = page.context().browser()!;
        await page.close();
    });

    /** `record_trace`, of `recorded` alone. */
    const trace_of = (recorded: Page, work: () => Promise<void>): ReturnType<typeof record_trace> => {
        const open = browser.contexts().flatMap((context) => context.pages());
        assert.deepEqual(open.map((one) => one.url()), [recorded.url()], 'another page would be counted in the trace');
        return record_trace(browser, work);
    };

    test('a late LEAD answer is in the wait of the press on the LEAD\'s row, and in no earlier one', async () => {
        await spawn_shell('plain');
        const lead = await launched_lead('lead');
        await lead.lead('start', { title: 'The ledger run', plan_text: '# ledger' });
        await lead.lead('escalate', { title: DECISION, detail: 'Both are written today.', blocking: false, assume: 'the first', options: ['The first', 'The second'] });
        // The 3D view is off here, unlike in the rest of this journey: which press an answer belongs to is no matter of how fast a
        // runner draws the scene.
        const context = await open_context(browser, rack.url, 'flat', { rows: 2, plans: 1 });
        const recorded = await context.newPage();
        watch(recorded);
        const release = await stall_reads(recorded, '/lead/state');
        await recorded.goto(rack.url);
        await session_row(recorded, 'lead').waitFor({ timeout: UI_TIMEOUT_MS });
        await check_scene(recorded, 'flat');
        const { journeys, unpaired } = await trace_of(recorded, async () => {
            await press_to_paint(recorded, [['plain', 'row_focused', 'plain']], () => select_row(recorded, 'plain'));
            // The page asks on its own beat: the press comes while an answer is already on its way.
            await recorded.waitForRequest((asked) => new URL(asked.url()).pathname === '/lead/state');
            const card = press_to_paint(recorded, [['row', 'row_focused', 'lead'], ['card', 'lead_card', DECISION]], () => select_row(recorded, 'lead'));
            await recorded.waitForTimeout(LATE_MS);
            await release();
            await card;
        });
        assert.deepEqual(unpaired, []);
        const [plain, row, card] = ['plain', 'row', 'card'].map((id) => journeys.find((one) => one.id === id)!);
        // Asked before the press and answered at the release. One the page gave up on earlier ends long before that.
        const late = card!.requests.find(({ path, at_ms, ms }) => path === '/lead/state' && at_ms < 0 && at_ms + ms >= LATE_MS / 2);
        assert.ok(late, `the late answer is in the card's wait: ${JSON.stringify(card)}`);
        assert.ok(late.at_ms + late.ms <= card!.wall_ms, 'the card was painted after it came');
        assert.ok(card!.parts.network >= LATE_MS / 2 && card!.parts.script < card!.parts.network, JSON.stringify(card!.parts));
        // The row's own focus did not wait for it, and the press before it ended long before.
        for (const other of [plain!, row!]) assert.ok(other.wall_ms < late.at_ms + late.ms, `${other.id} took ${other.wall_ms} ms`);
        assert.deepEqual(watch(recorded).problems(), []);
        await context.close();
    });

    test('a refresh of PLANS that waits for the LEAD\'s state is told from one that is slow to read its plans', async () => {
        await push_plan('/work/app/docs/plans/ledger.html', PLAN);
        const context = await open_context(browser, rack.url, 'flat', { rows: 2, plans: 1 });
        const plans = await context.newPage();
        watch(plans);
        await plans.goto(`${rack.url}${PLANS_PAGE}`);
        await plans.locator('.plans__tile').waitFor({ timeout: UI_TIMEOUT_MS });
        const trace_one = async () => {
            const { journeys } = await trace_of(plans, async () => { await next_refreshes(plans, 'refresh', 1); });
            assert.deepEqual(journeys.map(({ id }) => id), ['refresh-1']);
            return journeys[0]!;
        };
        const asked = (journey: Awaited<ReturnType<typeof trace_one>>, path: string): number => Math.max(...journey.requests.filter((one) => one.path === path).map(({ ms }) => ms));

        const is_state = (url: URL): boolean => url.pathname === '/lead/state';
        await plans.route(is_state, async (route) => {
            await new Promise((later) => setTimeout(later, LATE_MS));
            await route.continue().catch(() => undefined);
        });
        const waited = await trace_one();
        await plans.unroute(is_state);
        assert.ok(asked(waited, '/lead/state') >= LATE_MS && asked(waited, '/plans') < LATE_MS, JSON.stringify(waited.requests));
        assert.ok(waited.parts.network >= LATE_MS && waited.parts.busy < LATE_MS / 2, JSON.stringify(waited.parts));

        // The same length of wait, spent in the page: every answer is there, and reading the plans holds the thread.
        await plans.evaluate((held) => {
            const json = Response.prototype.json;
            Response.prototype.json = async function slow_plans(this: Response) {
                const body: unknown = await json.call(this);
                if (new URL(this.url).pathname === '/plans') for (const until = performance.now() + held; performance.now() < until;);
                return body;
            };
        }, LATE_MS);
        const read = await trace_one();
        // The trace and the page clock can differ by a few milliseconds for the same task.
        const traced_delay = LATE_MS - 5;
        assert.ok(read.parts.busy >= traced_delay && read.parts.script >= traced_delay, JSON.stringify(read.parts));
        assert.ok(asked(read, '/plans') < LATE_MS && read.long_tasks.some(({ ms, mostly }) => ms >= traced_delay && mostly?.startsWith('slow_plans')), JSON.stringify(read));
        assert.deepEqual(watch(plans).problems(), []);
        await context.close();
    });

    const SCENE_SECTION = '.canvas-section[aria-label="3D office"]';
    const SCENE = `${SCENE_SECTION} .office__stage canvas`;
    const SCENE_CHUNK = /\/assets\/AgentOfficeView-[^/]+\.js$/;
    /** When this document's terminal first said that it is attached, and when it asked for the 3D view's code. */
    interface Order {
        attached: number | null;
        asked: number | null;
        sections: number;
    }
    /** A rack page with the 3D view on that writes down what a load does, for each document it opens. */
    async function noted_page(): Promise<Page> {
        const noted = await open_blank();
        // The scene at its lightest: a runner draws it on its CPU (docs/TESTING.md), and when it comes is all that is asked here.
        await noted.addInitScript(([message, key, prefs]) => {
            if (window.top !== window || location.protocol === 'about:') return; // a blank page has no storage
            localStorage.setItem(key!, prefs!);
            const heard = window as unknown as { __attached?: number };
            window.addEventListener('message', ({ data }) => {
                if (data?.type === message) heard.__attached ??= performance.now();
            });
        }, [MESSAGE_TERMINAL_ATTACHED, RACK_PREFS_KEY, JSON.stringify({ office: true, office_quality: 'light' })]);
        return noted;
    }
    const order_of = (noted: Page): Promise<Order> =>
        noted.evaluate(
            ([chunk, section]) => ({
                attached: (window as unknown as { __attached?: number }).__attached ?? null,
                asked: performance.getEntriesByType('resource').find(({ name }) => new RegExp(chunk!).test(new URL(name).pathname))?.startTime ?? null,
                sections: document.querySelectorAll(section!).length,
            }),
            [SCENE_CHUNK.source, SCENE_SECTION],
        );

    test('the 3D view comes after the terminal, once and in its own place: cold, reloaded and by a link', async () => {
        const noted = await noted_page();
        for (const [how, go] of [
            ['cold', () => noted.goto(rack.url)],
            ['reloaded', () => noted.reload()],
            ['a link to a session', async () => { await noted.goto('about:blank'); await noted.goto(`${rack.url}#session=plain`); }],
        ] as const) {
            // Held, so that the place is measured before the view is in it.
            let release = (): void => undefined;
            const held = new Promise<void>((go_on) => (release = go_on));
            await noted.route((url) => SCENE_CHUNK.test(url.pathname), async (route) => { await held; await route.continue(); });
            const asked = noted.waitForRequest((request) => SCENE_CHUNK.test(new URL(request.url()).pathname), { timeout: UI_TIMEOUT_MS });
            await go();
            await asked;
            const before = await noted.locator(SCENE_SECTION).boundingBox();
            release();
            await noted.locator(SCENE).waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
            const order = await order_of(noted);
            assert.ok(order.attached !== null && order.asked !== null && order.asked > order.attached, `${how}: ${JSON.stringify(order)}`);
            assert.deepEqual([order.sections, await noted.locator('.office__stage canvas').count()], [1, 1], how);
            assert.deepEqual(await noted.locator(SCENE_SECTION).boundingBox(), before, `${how}: the place moved`);
            await noted.unroute((url) => SCENE_CHUNK.test(url.pathname));
        }
        await terminal_ready(noted, 'plain');
        assert.deepEqual(watch(noted).problems(), []);
        await noted.close();
    });

    test('a press on Office or on 3D view does not wait for the terminal', async () => {
        for (const press of [
            async (noted: Page) => noted.getByRole('button', { name: 'Office', exact: true }).first().click(),
            async (noted: Page) => {
                const toggle = noted.getByRole('group', { name: 'View controls' }).getByRole('button', { name: '3D view' });
                await toggle.click();
                await toggle.click();
            },
        ]) {
            const noted = await noted_page();
            // The longest wait for a terminal is far longer here, so a slow machine does not end it before the press.
            await noted.addInitScript((cap) => {
                const set = window.setTimeout.bind(window) as (run: TimerHandler, ms?: number, ...args: unknown[]) => number;
                window.setTimeout = ((run: TimerHandler, ms?: number, ...args: unknown[]) => set(run, ms === cap ? 600_000 : ms, ...args)) as typeof window.setTimeout;
            }, CAP_MS);
            const release = await stall_reads(noted, '/token'); // ttyd's client asks for it before it opens its socket
            await noted.goto(rack.url);
            await session_row(noted, 'plain').waitFor({ timeout: UI_TIMEOUT_MS });
            assert.equal((await order_of(noted)).asked, null, 'it was asked for before the terminal');
            const asked = noted.waitForRequest((request) => SCENE_CHUNK.test(new URL(request.url()).pathname), { timeout: UI_TIMEOUT_MS });
            await press(noted);
            await asked;
            assert.equal((await order_of(noted)).attached, null);
            await release();
            await noted.close();
        }
    });

    test('a 3D view that does not load says so, leaves the rack in use, and loads on the next ask', async () => {
        const noted = await noted_page();
        const is_chunk = (url: URL): boolean => SCENE_CHUNK.test(url.pathname);
        const refused: number[] = [];
        await noted.route(is_chunk, async (route) => { refused.push(performance.now()); await route.abort(); });
        await noted.goto(rack.url);
        await noted.locator(SCENE_SECTION).getByText('3D VIEW DID NOT LOAD').waitFor({ timeout: UI_TIMEOUT_MS });
        // One try can be two requests, the build's preload and the import: a second try is a later one.
        assert.ok(refused.at(-1)! - refused[0]! > 900, `it was not tried again by itself: ${refused}`);
        for (const name of ['lead', 'plain']) await select_row(noted, name);
        await terminal_ready(noted, 'plain');
        await noted.unroute(is_chunk);
        const toggle = noted.getByRole('group', { name: 'View controls' }).getByRole('button', { name: '3D view' });
        await toggle.click();
        await noted.locator(SCENE_SECTION).waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await toggle.click();
        await noted.locator(SCENE).waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        await noted.close();
    });
});
