/** An idea outlives the session whose report raised it. Nothing here starts a fix or adds a finding. */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { FINDINGS_PAGE, MAP_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, close_session, come_back, ended_run, open_page, origin_repository,
    post_from_pane, read_findings, restart_bridge, set_feature, snapshot, start_rack, stop_rack,
} from './harness.ts';
import { open_map_tools } from './map-desk.ts';

describe('ideas beside findings', () => {
    before(() => start_rack({ reviewer: 'double' }));
    after(() => stop_rack());

    test('pin a report, restart, decide from IDEAS and trace the same result', async () => {
        origin_repository();
        await set_feature('project_map', true);
        await set_feature('shared_memory', true);
        const { run } = await ended_run('menu', 'Should the weekly menu change too?');
        const report_body = {
            submission_id: 'menu-first', description: 'Price missing on the weekly menu', impact: 'Items look free',
            evidence: [{ text: 'Seen at checkout' }], next_check: 'Check the weekly menu',
        };
        const [saved] = await post_from_pane<{ id: string }>('menu', '/findings', [report_body]);
        await post_from_pane('menu', '/findings', [{ ...report_body, submission_id: 'menu-again', repeats: saved!.id }]);
        const held = await read_findings({});
        const state = async (page: Page) => {
            await page.locator('.problems__count', { hasText: '2' }).waitFor({ timeout: UI_TIMEOUT_MS });
            await page.locator('[data-act="fix-all"]').waitFor({ timeout: UI_TIMEOUT_MS });
            assert.equal(await page.locator('.problems__row').count(), 1);
            return page.locator('[data-view="waiting"], [data-act="fix-all"], .problems__count').allTextContents();
        };
        const queue = await open_page(FINDINGS_PAGE + '#findings');
        const initial = await state(queue);
        await queue.close();

        const map = await open_page(MAP_PAGE);
        map.setDefaultTimeout(UI_TIMEOUT_MS);
        await map.getByText('Manage projects').click();
        await map.getByLabel('Repository').selectOption({ index: 1 });
        await map.getByText('Enroll repository').click();
        await map.getByText('Choose a project to see its indexed runs.').waitFor();
        await map.getByLabel('Project', { exact: true }).selectOption({ index: 1 });
        await open_map_tools(map);
        await map.getByRole('button', { name: /INDEXED RUNS/ }).press('Enter');
        await map.locator('.map-run', { hasText: run }).click();
        await map.setViewportSize({ width: 390, height: 844 });
        const card = map.locator('article');
        const opener = card.getByRole('button', { name: 'Open report', exact: true });
        await card.getByText('The result is in the saved report.').waitFor();
        assert.doesNotMatch(await card.innerText(), /Unknown ·|The weekly menu reads it/);
        assert.ok(await map.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        await opener.press('Enter');
        await map.getByRole('dialog').getByText('The weekly menu reads it.', { exact: false }).waitFor();
        await map.keyboard.press('Escape');
        await map.locator('article button:focus').waitFor();
        assert.ok(await opener.evaluate((button) => button === document.activeElement));
        await map.getByText('Trace result →').click();
        const address = map.url();
        const report = map.locator('button.event', { hasText: 'Saved report' }).first();
        await report.press('Enter');
        const drawer = map.getByRole('dialog');
        await drawer.getByText('Pin idea').click();
        const title = 'Could one index serve both menus?';
        await drawer.getByLabel('Question').fill(title);
        await drawer.getByLabel('How to check').fill('Compare the two lists.');
        await drawer.getByText('Save', { exact: true }).click();
        const link = await drawer.getByRole('link', { name: /Open in IDEAS/ }).getAttribute('href');
        assert.match(link!, /^findings\.html#ideas\/prj-[a-f0-9]{12}\/idea-[a-f0-9]{12}$/);
        await map.keyboard.press('Escape');
        await map.locator('button.event', { hasText: title }).waitFor();
        await map.close();
        await close_session('menu');
        await restart_bridge();

        const names = async () => (await snapshot()).sessions.map(({ session }) => session).sort();
        const sessions = await names();
        await set_feature('shared_memory', false);
        const review = await open_page(FINDINGS_PAGE + '#ideas', 'phone');
        review.setDefaultTimeout(UI_TIMEOUT_MS);
        await review.setViewportSize({ width: 390, height: 844 });
        await review.getByLabel('Project', { exact: true }).selectOption({ index: 1 });
        await review.getByRole('heading', { name: title }).waitFor();
        assert.equal(new URL(review.url()).hash, new URL(link!, address).hash);
        assert.equal(await review.getByRole('tab', { name: 'FINDINGS' }).count(), 0);
        for (const colorScheme of ['light', 'dark'] as const) {
            await review.emulateMedia({ colorScheme });
            assert.ok(await review.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        }
        await review.getByText('Park', { exact: true }).tap();
        await review.getByLabel('Reason').fill('Waiting on the menu team.');
        await review.getByLabel('Revisit when').fill('The next menu arrives.');
        await review.getByText('Save', { exact: true }).tap();
        await review.getByText('Reason · Waiting on the menu team.').waitFor();
        await review.getByText('Revisit when · The next menu arrives.').waitFor();
        await set_feature('shared_memory', true);
        await come_back(review);
        await review.getByRole('tab', { name: 'FINDINGS' }).waitFor();
        await review.getByText('History', { exact: true }).tap();
        await review.locator('details li').nth(1).waitFor();
        await review.getByRole('link', { name: /Open result/ }).tap();
        await review.getByText('Trace result →').tap();
        assert.equal(review.url(), address);
        const idea = review.locator('button.event', { hasText: title });
        await idea.press('ArrowRight');
        await review.getByText('Reopen', { exact: true }).tap();
        await review.getByText('Save', { exact: true }).tap();
        await review.getByText('Edit', { exact: true }).tap();
        await review.getByLabel('Question').fill('One shared index?');
        await come_back(review);
        await review.getByLabel('Question').waitFor();
        assert.equal(await review.getByLabel('Question').inputValue(), 'One shared index?');
        await review.getByText('Save', { exact: true }).tap();
        await review.locator('button.event', { hasText: 'One shared index?' }).waitFor();
        await review.getByRole('link', { name: 'Open in IDEAS →' }).tap();
        await review.getByRole('heading', { name: 'One shared index?' }).waitFor();
        await review.goBack();
        await review.locator('button.event', { hasText: 'One shared index?' }).waitFor();
        await review.goBack();
        await review.getByText('Trace result →').waitFor();

        assert.deepEqual(await read_findings({}), held);
        assert.deepEqual(await names(), sessions);
        const again = await open_page(FINDINGS_PAGE + '#findings');
        assert.deepEqual(await state(again), initial);
    });
});
