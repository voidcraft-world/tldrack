import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { MAP_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, open_page, start_rack, stop_rack } from './harness.ts';
import { ask_map, enroll_project, serve_map } from './map-desk.ts';

before(() => start_rack());
after(() => stop_rack());

test('a deep feature opens by keyboard, touch, link and search', async () => {
    await serve_map();
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await enroll_project(page);
    const project = (await ask_map(page, { op: 'projects' })).projects[0].id;
    const features = Array.from({ length: 100 }, (_, i) => ({
        id: 'new-' + (i + 1),
        name: 'Station ' + (i + 1),
        parent: i && i < 12 ? 'new-' + i : null,
        globs: [],
    }));
    await ask_map(page, { op: 'commit_features', project, features, overrides: [], if_version: 0, press: 'tree-test' });
    await page.getByLabel('Project', { exact: true }).selectOption(project);
    const tree = page.getByRole('tree', { name: 'Feature activity' });
    const rows = tree.getByRole('treeitem');
    const first = rows.first();
    await first.press('ArrowRight');
    await page.keyboard.press('ArrowRight');
    assert.equal(await tree.locator(':focus').getAttribute('aria-level'), '2');
    await page.keyboard.press('ArrowLeft');
    await page.keyboard.press('ArrowLeft');
    assert.equal(await first.getAttribute('aria-expanded'), 'false');
    await first.press('End');
    await page.keyboard.press('ArrowUp');
    assert.match(await tree.locator(':focus').innerText(), /Station 100/);
    await page.keyboard.press('Home');
    await first.locator('.arrow').tap();
    assert.equal(await first.getAttribute('aria-expanded'), 'true');
    const reads: string[] = [];
    page.on('request', request => {
        if (request.url().endsWith('/map')) reads.push(request.postDataJSON().op);
    });
    await page.reload();
    await first.waitFor();
    assert.equal(await first.getAttribute('aria-expanded'), 'true');
    assert.deepEqual(reads.filter(op => ['remember_focus', 'acknowledge_through', 'changes_since', 'next_questions'].includes(op)), []);
    await page.getByText('Search, tools & 3D').tap();
    await page.getByRole('button', { name: /SEARCH$/ }).tap();
    await page.getByRole('searchbox').fill('Station 12');
    await page.getByText('Feature · Station 12', { exact: true }).tap();
    const leaf = tree.locator('[aria-level="12"]');
    await leaf.waitFor();
    assert.equal(await leaf.getAttribute('aria-selected'), 'true');
    const link = await page.getByText('Feature link').getAttribute('href');
    await page.goBack();
    await tree.locator('[aria-selected=true]').waitFor({ state: 'detached' });
    await page.goForward();
    await tree.locator('[aria-level="12"][aria-selected=true]').waitFor();
    for (const width of [390, 768, 1440]) {
        await page.setViewportSize({ width, height: 844 });
        for (const colorScheme of ['dark', 'light'] as const) {
            await page.emulateMedia({ colorScheme });
            assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
            assert.ok(await tree.evaluate((el) => el.scrollWidth <= el.clientWidth));
        }
    }
    await leaf.press('Escape');
    await first.locator('.arrow').tap();
    await leaf.waitFor({ state: 'detached' });
    await page.goto(new URL(link!, page.url()).href);
    await leaf.waitFor();
    await leaf.press('Enter');
    await page.getByText('Feature link').waitFor({ state: 'detached' });
});
