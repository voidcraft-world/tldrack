import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { MAP_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, bridge_json, lead_double, open_page, restart_bridge, second_repository, start_rack, stop_rack } from './harness.ts';
import { ask_map, enroll_project, serve_map } from './map-desk.ts';

before(async () => {
    await start_rack();
    await serve_map();
    second_repository('kites');
    await restart_bridge();
});
after(() => stop_rack());

test('a deep feature opens by keyboard, touch, link and search', async () => {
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

test('a branch counts shared work once, leads to its source and back, and flattens without a change', async () => {
    const { repos } = await bridge_json<{ repos: { key: string }[] }>('/plugin/worktree/repos');
    lead_double('map-history', repos[1]!.key, 'Kites', '2');
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    const ids: string[] = [];
    for (const { key } of repos) {
        ids.push((await ask_map(page, { op: 'enroll', repository: key, label: 'Kites', anew: false })).project.id);
    }
    const [other, project] = ids;
    await ask_map(page, { op: 'changes_since', project, limit: 10 }); // reads the runs
    const { records } = await ask_map(page, { op: 'select', project, ref: null, known_at: null, limit: 10 });
    assert.equal(records.length, 4);
    const names = ['Kite', 'Tail', 'Frame'];
    // One record in both children, one in each and one in the parent: 4 entries, where the rows add up to 5.
    const places = [[1, 2], [1], [2], [0]];
    async function accept(of: string, nested: boolean) {
        const { latest, features: old } = await ask_map(page, { op: 'features', project: of });
        const at = (i: number): string => old.find((row: { name: string }) => row.name === names[i])?.id ?? 'new-' + (i + 1);
        await ask_map(page, {
            op: 'commit_features',
            project: of,
            press: 'kites-' + latest + '-' + of,
            if_version: latest,
            features: names.map((name, i) => ({ id: at(i), name, globs: [], parent: nested && i ? at(0) : null })),
            overrides: of === project ? records.map(({ id }: { id: string }, i: number) => ({ record: id, path: null, features: places[i]!.map(at) })) : [],
        });
    }
    await accept(project!, true);
    await accept(other!, true);
    await page.reload();
    const picker = page.getByLabel('Project', { exact: true });
    await picker.selectOption(project!);
    const grid = page.getByRole('region', { name: 'Direction', exact: true });
    const row = (name: string) => grid.getByRole('treeitem', { name: new RegExp(name) });
    const figure = (name: string) => row(name).locator('b').innerText();
    await row('Kite').locator('.arrow').tap();
    assert.deepEqual(await Promise.all(names.map(figure)), ['Branch · 4 ?', '2 ?', '2 ?']);
    await row('Kite').press('Enter');
    await grid.getByText('All entries · 1', { exact: true }).waitFor();
    await grid.getByText('Include descendants').tap();
    await grid.getByText('All entries · 4', { exact: true }).waitFor();
    const entries = grid.locator('.evidence-entry');
    assert.equal(await entries.count(), 4);
    await entries.first().locator('summary').tap();
    await entries.first().getByRole('button', { name: 'Inspect report' }).tap();
    await page.locator('dialog pre', { hasText: /Checked Kites/ }).waitFor();
    await page.keyboard.press('Escape');
    await page.locator('dialog pre').waitFor({ state: 'detached' });
    assert.equal(await entries.count(), 4);
    await picker.selectOption(other!);
    await row('Kite').waitFor();
    assert.equal(await row('Kite').getAttribute('aria-expanded'), 'false');
    assert.equal(await figure('Kite'), 'Branch · 0 ?');
    await accept(project!, false);
    await picker.selectOption(project!);
    await row('Tail').waitFor();
    assert.deepEqual(await Promise.all(names.map(figure)), ['1 ?', '2 ?', '2 ?']);
    await page.close();
});
