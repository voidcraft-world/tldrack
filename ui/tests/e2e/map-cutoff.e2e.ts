import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import type { Moment, TimelineRequest } from '@tldrack/schemas/map-timeline.ts';
import { MAP_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, ended_run, open_page, origin_repository, set_feature, start_rack, stop_rack } from './harness.ts';
import { open_map_tools } from './map-desk.ts';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

test('the timeline opens a report tree and returns to the filtered stop', async () => {
    origin_repository();
    await set_feature('project_map', true);
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByText('Manage projects').tap();
    await page.getByLabel('Repository').selectOption({ index: 1 });
    await page.getByText('Enroll repository').tap();
    await page.getByText('Choose a project to see its indexed runs.').waitFor();
    await ended_run('menu', 'Change the weekly menu?');
    await page.getByLabel('Project', { exact: true }).selectOption({ index: 1 });
    await open_map_tools(page);
    const open = page.getByRole('button', { name: 'Feature timeline' });
    await open.press('Enter');
    const dialog = page.getByRole('dialog', { name: 'Feature timeline' });
    const trace = dialog.getByRole('button', { name: /Open decision tree/ });
    await trace.waitFor();
    await dialog.getByLabel('Filter events').fill('column');
    for (const colorScheme of ['dark', 'light'] as const) {
        await page.emulateMedia({ colorScheme });
        assert.ok(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth));
    }
    await trace.focus();
    const top = await dialog.evaluate((el) => el.scrollTop);
    await trace.press('Enter');
    await dialog.locator('.trace .event', { hasText: 'Saved report' }).tap();
    await page.locator('dialog pre', { hasText: 'The weekly menu reads it.' }).waitFor();
    await page.keyboard.press('Escape');
    await page.locator('dialog pre').waitFor({ state: 'detached' });
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => document.activeElement?.textContent?.includes('Open decision tree'));
    assert.equal(await dialog.getByLabel('Filter events').inputValue(), 'column');
    assert.equal(await dialog.evaluate((el) => el.scrollTop), top);
    await dialog.getByRole('button', { name: /← Map/ }).tap();
    await dialog.waitFor({ state: 'detached' });
    assert.ok(await open.evaluate((el) => el === document.activeElement));

    // Two precise merge times that the report double does not produce.
    const file = { id: 'file-000000000001', path: 'tests/confirm.ts', symbol: 'confirm_first' };
    const events: Moment[] = [2, 1].map((n) => ({
        source: {
            ref: 'source-00000000000' + n,
            kind: 'merge',
            locator: { step: 'S' + n },
            title: n === 1 ? 'Redraw' : 'Confirm',
            state: 'merge',
            at: 100000 * n,
            standing: 'current',
            coverage: { state: 'covered', reason: null },
            proof: true,
            link: null,
        },
        observed_at: 300000,
        recorded: true,
        revision: 'a'.repeat(40),
        detail: null,
        record: 'result-00000000000' + n,
        files: n === 1 ? [] : [file],
        more: 0,
    }));
    await page.route('**/map', async (route) => {
        const selection: TimelineRequest = route.request().postDataJSON();
        if (selection.op !== 'timeline_at') return route.continue();
        const rows = events.filter((event) => event.source.at! <= (selection.cutoff ?? Infinity));
        await route.fulfill({
            json: { selection, events: rows, features: [], version: 0, read_at: 300000, gaps: [], tree: null, excerpt: null },
        });
    });
    await open.tap();
    const slider = dialog.getByRole('slider');
    await slider.press('Home');
    await dialog.getByText('Redraw', { exact: true }).waitFor();
    assert.equal(await dialog.getByText('Confirm', { exact: true }).count(), 0);
    await slider.press('End');
    await dialog.getByText(/Changed files/).tap();
    const test_file = dialog.getByRole('button', { name: /confirm_first/ });
    await test_file.tap();
    await page.getByText(/Historical file unavailable/).waitFor();
    await page.goBack();
    await page.waitForFunction(() => document.activeElement?.textContent?.includes('confirm_first'));
    assert.equal(await slider.inputValue(), '1');
    await slider.press('Home');
    await dialog.getByText('Redraw', { exact: true }).waitFor();
    assert.equal(await dialog.locator('.file').count(), 0);
});
