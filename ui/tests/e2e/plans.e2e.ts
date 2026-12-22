import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { after, before, describe, test } from 'node:test';
import { PLANS_PAGE } from '../../src/config/pages.ts';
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
});
