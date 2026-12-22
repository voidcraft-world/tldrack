import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { after, before, describe, test } from 'node:test';
import { PLANS_PAGE } from '../../src/config/pages.ts';
import { DECISION_SECRET_HEADER } from '@tldrack/schemas/lead.ts';
import { REVIEWS_REST_POLL_MS } from '../../src/agent-rack/review-client.ts';
import { SCRIPT_RUNNER_FEATURE } from '../../src/agent-rack/launch-fork.ts';
import { open_page, push_plan, set_feature, start_rack, stop_rack, watch } from './harness.ts';

const PLAN = (JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8')) as { base: unknown }).base;

describe('the PLANS page from a sealed rack', () => {
    before(async () => { await start_rack(); });
    after(async () => { await stop_rack(); });

    test('a search stays active as matching plans arrive on the next poll', async () => {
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
