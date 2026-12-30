import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { after, before, describe, test } from 'node:test';
import { PLANS_PAGE } from '../../src/config/pages.ts';
import { DECISION_SECRET_HEADER } from '@tldrack/schemas/lead.ts';
import { REVIEWS_REST_POLL_MS } from '../../src/agent-rack/review-client.ts';
import { SCRIPT_RUNNER_FEATURE } from '../../src/agent-rack/launch-fork.ts';
import type { Page } from 'playwright';
import {
    UI_TIMEOUT_MS, bridge_json, eventually, launched_lead, open_page, open_rack, push_plan, select_row, set_feature, start_rack, stop_rack, watch, type RunSession,
} from './harness.ts';

const PLAN = (JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8')) as { base: unknown }).base;

/** What `page` asks of `/plans` from now on: `list`, or the key of one plan. */
function plan_reads(page: Page): string[] {
    const asked: string[] = [];
    page.on('request', (request) => {
        const url = new URL(request.url());
        if (url.pathname === '/plans') asked.push(url.searchParams.get('key') ?? (url.searchParams.has('list') ? 'list' : 'every plan whole'));
    });
    return asked;
}

describe('the PLANS page from a sealed rack', () => {
    before(async () => { await start_rack(); });
    after(async () => { await stop_rack(); });

    test('a search stays active as matching plans arrive', async () => {
        await push_plan('/work/alpha/docs/first.html', PLAN);
        const page = await open_page(PLANS_PAGE);
        const search = page.getByRole('searchbox', { name: 'Search plans by title or path' });
        await search.fill('/BETA/');
        await page.getByText('No plans match your search.').waitFor();
        await push_plan('/work/beta/docs/second.html', PLAN);
        await page.getByText('second.html').waitFor();
        assert.equal(await page.locator('.plans__tile').count(), 1);
        assert.equal(await search.inputValue(), '/BETA/');
        await search.press('Escape');
        await page.getByText('first.html').waitFor();
        assert.equal(await page.locator('.plans__tile').count(), 2);
        // Neither path is in a checkout, so each plan belongs to its own folder, and the two `docs` are told apart.
        assert.deepEqual(await page.locator('.plans__dir b').allTextContents(), ['alpha/docs', 'beta/docs']);
    });

    test('MARK COMPLETE holds through a later push from the plan file, and REOPEN clears it', async () => {
        const path = '/work/app/docs/plans/half.html';
        await push_plan(path, PLAN);
        const page = await open_page(PLANS_PAGE);
        const tile = page.locator('.plans__tile', { hasText: 'half.html' });
        const running = page.getByRole('group', { name: 'Plans still running' }).locator('.plans__tile', { hasText: 'half.html' });
        await running.getByRole('button', { name: 'MARK COMPLETE' }).click();
        await page.getByRole('status').filter({ hasText: 'Marked half.html complete' }).waitFor();
        await running.waitFor({ state: 'detached' });
        await push_plan(path, PLAN);
        await page.reload();
        await page.getByText(/^DONE · /).click();
        await tile.getByText(/marked complete/).waitFor();
        assert.equal(await running.count(), 0);
        await tile.getByRole('button', { name: 'REOPEN' }).click();
        await running.waitFor();
        assert.deepEqual(watch(page).console_errors, []);
    });

    test('COORDINATOR+RUNNER is on a plan only while the script runner is on, and RUN AS launches into the trial on the picked model', async () => {
        const key = await push_plan('/work/app/docs/plans/load.html', PLAN);
        const page = await open_page(PLANS_PAGE);
        const tile = page.locator('.plans__tile', { hasText: 'load.html' });
        const lead = tile.getByRole('button', { name: 'START COORDINATOR', exact: true });
        const lead_runner = tile.getByRole('button', { name: 'COORDINATOR+RUNNER', exact: true });
        await lead.waitFor();
        // Off, as every install starts: nothing of the trial is drawn.
        assert.equal(await lead_runner.count(), 0);

        await set_feature(SCRIPT_RUNNER_FEATURE, true);
        await lead_runner.waitFor();
        await lead_runner.click();
        // The first press only opens RUN AS, and sends nothing.
        const run_as = tile.getByRole('group', { name: 'Run as' });
        await run_as.waitFor();
        assert.equal(await run_as.getByRole('button').count(), 3);
        assert.equal(await lead.count(), 1);
        const [launch] = await Promise.all([
            page.waitForRequest((request) => new URL(request.url()).pathname === '/lead/launch'),
            run_as.getByRole('button', { name: /^Opus/ }).click(),
        ]);
        assert.deepEqual(launch.postDataJSON(), { profile: 'auto', plan: key, runner_trial: true, model: 'opus', worker_model: 'opus' });
        // The sealed rack has no Claude or Codex account (its one profile is a shell), so the bridge starts nothing and the
        // page says so in the bridge's words: the launch reached `verb_launch` whole.
        await page.getByRole('alert').filter({ hasText: 'Coordinator not started: no Claude or Codex account is available right now' }).waitFor();
        assert.deepEqual(watch(page).console_errors.filter((line) => !line.includes('/lead/launch')), []);
        assert.deepEqual(watch(page).failed_requests, [`POST ${new URL('/lead/launch', page.url()).href}: 503`]);

        // Switched off again: the button goes at the next poll, and START COORDINATOR stays.
        await set_feature(SCRIPT_RUNNER_FEATURE, false);
        await lead_runner.waitFor({ state: 'detached' });
        await lead.waitFor();
    });

    test('reviews are offered only while they are on, none is chosen, and a launch with one is confirmed before it is sent', async () => {
        const key = await push_plan('/work/app/docs/plans/audit.html', PLAN);
        const page = await open_page(PLANS_PAGE);
        const tile = page.locator('.plans__tile', { hasText: 'audit.html' });
        const picker = tile.locator('.launch-reviews');
        await tile.getByRole('button', { name: 'START COORDINATOR', exact: true }).click();
        const run_as = tile.getByRole('group', { name: 'Run as' });
        await run_as.waitFor();
        assert.equal(await picker.count(), 0);

        await set_feature('adversarial_review', true);
        // Noticed at the REVIEW button's own pace.
        await picker.getByText('REVIEWS · none, manual only').click({ timeout: 2 * REVIEWS_REST_POLL_MS });
        assert.equal(await picker.getByRole('checkbox', { checked: true }).count(), 0);
        await picker.getByRole('checkbox', { name: 'One final review of the whole run' }).check();
        await tile.getByText('At most 1 review and $2.00 at list price').waitFor();
        await run_as.getByRole('button', { name: /^Opus/ }).click();
        const confirm = run_as.getByRole('button', { name: /WITH AT MOST 1 REVIEW\?$/ });
        await confirm.waitFor();
        // The plan is pushed again under the question: it is taken back, and asked anew.
        await push_plan('/work/app/docs/plans/audit.html', PLAN);
        await confirm.waitFor({ state: 'detached' });
        await run_as.getByRole('button', { name: /^Opus/ }).click();
        const [launch] = await Promise.all([
            page.waitForRequest((request) => new URL(request.url()).pathname === '/lead/launch'),
            confirm.click(),
        ]);
        const { reviews, ...rest } = launch.postDataJSON();
        assert.deepEqual(rest, { profile: 'auto', plan: key, model: 'opus', worker_model: 'opus' });
        assert.deepEqual([reviews.steps, reviews.final, reviews.model, reviews.calls_max], [[], true, 'opus', 1]);
        assert.ok(launch.headers()[DECISION_SECRET_HEADER.toLowerCase()]);
        // The sealed rack has no account, so nothing started: owned by the COORDINATOR+RUNNER journey above.
        await page.getByRole('alert').filter({ hasText: 'Coordinator not started' }).waitFor();
        await set_feature('adversarial_review', false);
    });
});

/** Longer than two of the pages' own polls (4 s), and shorter than the minute after which a resting one asks again. */
const IDLE_MS = 9_000;

describe('a plan that changes, on the PLANS page and on the rack beside it', () => {
    const PATH = '/work/app/docs/plans/shared.html';
    let lead: RunSession;
    let rack: Page;
    let plans: Page;

    before(async () => {
        await start_rack();
        await push_plan(PATH, PLAN);
        lead = await launched_lead('boss');
        await lead.lead('start', { title: 'Load', plan_path: PATH, plan_text: JSON.stringify(PLAN), whole_plan: true });
        [rack, plans] = [await open_rack(), await open_page(PLANS_PAGE)];
        await select_row(rack, 'boss');
        await card().waitFor({ timeout: UI_TIMEOUT_MS });
        await tile(plans).waitFor({ timeout: UI_TIMEOUT_MS });
    });
    after(async () => { await stop_rack(); });

    const card = () => rack.locator('.canvas .plan.rack-card');
    const tile = (page: Page) => page.locator('.plans__tile', { hasText: 'shared.html' });
    const titled = (title: string) => ({ ...(PLAN as object), title });
    const shows = (page: Page, title: string) => tile(page).locator('.plan__title', { hasText: title }).waitFor({ timeout: UI_TIMEOUT_MS });
    const post = (path: string, body: object) => bridge_json(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

    test('while nothing changes neither asks for the plans, and a push is on both with no poll', async () => {
        await tile(plans).getByRole('button', { name: /^COORDINATOR R/ }).waitFor();
        const [on_rack, on_plans] = [plan_reads(rack), plan_reads(plans)];
        await plans.waitForTimeout(IDLE_MS);
        assert.deepEqual([on_rack, on_plans], [[], []]);
        await push_plan(PATH, titled('Pushed once'));
        await Promise.all([shows(plans, 'Pushed once'), card().locator('.plan__title', { hasText: 'Pushed once' }).waitFor()]);
        // One list each, the body that the card draws, and none for the tile, whose steps are closed.
        assert.deepEqual([on_rack.filter((read) => read === 'list').length, on_rack.length, on_plans], [1, 2, ['list']]);
    });

    test('the mark, FORGET and a new push leave the tile, the card and the run agreeing, and no coordinator is ever offered twice', async () => {
        // Every launch button that could be pressed, whenever it was drawn.
        await plans.evaluate(() => {
            const offered: string[] = [];
            Object.assign(window, { offered });
            new MutationObserver(() => {
                for (const button of document.querySelectorAll<HTMLButtonElement>('.plans__acts button:enabled')) if (button.innerText.includes('COORDINATOR')) offered.push(button.innerText);
            }).observe(document.body, { subtree: true, childList: true, attributes: true, characterData: true });
        });
        await tile(plans).getByRole('button', { name: 'MARK COMPLETE' }).click();
        await card().getByText(/marked complete/).waitFor();
        await card().getByRole('button', { name: 'REOPEN' }).click();
        await plans.getByRole('group', { name: 'Plans still running' }).locator('.plans__tile', { hasText: 'shared.html' }).waitFor();
        const { plans: [mirrored] } = await bridge_json<{ plans: { key: string }[] }>('/plans?list=1');
        await post('/plan/forget', { key: mirrored!.key });
        await tile(plans).waitFor({ state: 'detached' });
        // The run is still there and its document is no plan of this rack's any more.
        await rack.getByRole('region', { name: /^Run R/ }).waitFor();
        await push_plan(PATH, titled('Back again'));
        await Promise.all([shows(plans, 'Back again'), card().locator('.plan__title', { hasText: 'Back again' }).waitFor()]);
        await tile(plans).getByRole('button', { name: /^COORDINATOR R/ }).waitFor();
        assert.deepEqual(await plans.evaluate(() => (window as unknown as { offered: string[] }).offered), []);
    });

    test('a page with no stream finds a push by the count, and one that was hidden has it when it is looked at', async () => {
        const deaf = await open_page(PLANS_PAGE);
        await deaf.route((url) => url.pathname === '/events', (route) => route.abort());
        await deaf.reload();
        await tile(deaf).waitFor();
        const set_hidden = (hidden: boolean) => plans.evaluate((now) => {
            Object.defineProperty(document, 'hidden', { configurable: true, get: () => now });
            document.dispatchEvent(new Event('visibilitychange'));
        }, hidden);
        await set_hidden(true);
        const asked = plan_reads(plans);
        await push_plan(PATH, titled('Pushed unseen'));
        await shows(deaf, 'Pushed unseen');
        assert.deepEqual([asked, await tile(plans).locator('.plan__title', { hasText: 'Back again' }).count()], [[], 1]);
        await set_hidden(false);
        await shows(plans, 'Pushed unseen');
        assert.deepEqual([...watch(rack).problems(), ...watch(plans).problems()], []);
    });
});

describe('40 plans on the PLANS page', () => {
    before(async () => { await start_rack(); });
    after(async () => { await stop_rack(); });

    const steps = (PLAN as { steps: { id: string; state: string }[] }).steps;
    const proof = { gate: null, claim: null, state: 'done', done: { at: '2026-12-01', note: 'PR #1' } };
    const titled = (title: string) => ({ ...(PLAN as object), title });
    /** Every step done, so the plan is under DONE with no press. */
    const done = (title: string) => ({ ...titled(title), steps: steps.map((step) => ({ ...step, ...proof })) });

    test('the list is one light read, a plan is read whole only when its steps are opened, and one that is gone costs the rest nothing', async () => {
        const keys: string[] = [];
        for (let at = 0; at < 40; at += 1) {
            const path = `/work/${at % 2 ? 'beta' : 'alpha'}/docs/plan-${at}.html`;
            keys.push(await push_plan(path, at < 30 ? titled(`Plan number ${at}`) : done(`Plan number ${at}`), at === 0 ? '<!doctype html><title>One</title><h1>The page of plan 0</h1>' : undefined));
        }
        const page = await open_page(PLANS_PAGE);
        const asked = plan_reads(page);
        await page.reload();
        const tile = (at: number) => page.locator('.plans__tile', { hasText: `plan-${at}.html` });
        await tile(0).waitFor();
        assert.equal(await page.locator('.plans__tile').count(), 40);
        assert.deepEqual(await page.locator('.plans__dir').allInnerTexts().then((names) => names.map((name) => /IN PROGRESS · \d+/.exec(name)?.[0])), ['IN PROGRESS · 15', 'IN PROGRESS · 15']);
        assert.deepEqual(await page.locator('.plans__done summary').allInnerTexts(), ['DONE · 5', 'DONE · 5']);
        assert.equal(await tile(0).locator('.plan__count').innerText(), '1 / 4');
        assert.equal(await page.locator('.plan__chip').count(), 0);

        // A search finds a completed plan by its title, and the plan's own page opens in its sandbox. Neither reads a plan.
        await page.getByRole('searchbox').fill('number 35');
        assert.equal(await page.locator('.plans__tile').count(), 1);
        assert.equal(await tile(35).locator('.plan__count').innerText(), '4 / 4');
        await page.getByRole('searchbox').fill('');
        await tile(0).locator('.plan__title').click();
        await page.frameLocator('iframe[title="The plan"]').getByText('The page of plan 0').waitFor();
        assert.equal(await page.locator('iframe[title="The plan"]').getAttribute('sandbox'), 'allow-scripts');
        await page.getByRole('button', { name: 'Close ✕' }).click();
        await push_plan('/work/beta/docs/plan-1.html', titled('Plan number 1'));
        await eventually('the page read the list again', async () => asked.length >= 2);
        assert.deepEqual([...new Set(asked)], ['list']);

        asked.length = 0;
        for (const at of [2, 3]) await tile(at).getByRole('button', { name: /^STEPS/ }).click();
        await tile(3).locator('.plan__chip').first().waitFor();
        assert.equal(await page.locator('.plan__chip').count(), 2 * steps.length);
        assert.deepEqual(asked.filter((read) => read !== 'list').sort(), [keys[2], keys[3]].sort());

        // A push of the opened plan reaches its steps, and its count, with no press. A push of a closed one reads the list alone.
        asked.length = 0;
        const [next] = steps.filter(({ state }) => state === 'doing');
        await push_plan('/work/alpha/docs/plan-2.html', { ...titled('Renamed'), steps: steps.map((step) => (step === next ? { ...step, ...proof } : step)) });
        await tile(2).locator(`.plan__chip--done[title^="${next!.id} "]`).waitFor();
        assert.equal(await tile(2).locator('.plan__count').innerText(), '2 / 4');
        assert.match(await tile(2).locator('.plan__title').innerText(), /Renamed/);
        await push_plan('/work/alpha/docs/plan-4.html', titled('Another title'));
        await tile(4).locator('.plan__title', { hasText: 'Another title' }).waitFor();
        assert.deepEqual(asked.filter((read) => read !== 'list'), [keys[2]]);

        // The bridge forgets an opened plan: its tile goes, and the other opened one keeps its steps.
        await bridge_json('/plan/forget', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key: keys[3] }) });
        await tile(3).waitFor({ state: 'detached' });
        assert.deepEqual([await page.locator('.plans__tile').count(), await page.locator('.plan__chip').count()], [39, steps.length]);
        await tile(2).getByRole('button', { name: /^STEPS/ }).click();
        assert.equal(await page.locator('.plan__chip').count(), 0);
        assert.deepEqual(watch(page).problems(), []);
    });
});
