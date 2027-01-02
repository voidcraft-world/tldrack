import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import type { TimelineRequest } from '@tldrack/schemas/map-timeline.ts';
import pilot from '../../../schemas/tests/fixtures/map-trial.json' with { type: 'json' };
import { MAP_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, close_step, launched_lead, spawned_worker, open_page, origin_repository, restart_bridge, second_repository, set_feature, start_rack, stop_rack,
} from './harness.ts';
import { open_map_tools } from './map-desk.ts';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

test('a feature, an unassigned report and its live corrections share Back without acknowledging a review', async () => {
    origin_repository();
    second_repository('bakery');
    await set_feature('project_map', true);
    const lead = await launched_lead('menu');
    const { run } = await lead.lead<{ run: string }>('start', { title: 'Menu', plan_text: '# Menu' });
    await lead.lead('step', { steps: [{ id: 'S1', title: 'Who reads the column', brief: 'List readers.', kind: 'report' }] });
    const worker = await spawned_worker('menu-s1', lead, run, 'S1');
    await worker.lead('report', { text: 'The weekly menu reads it.' });
    await close_step(lead, worker, 'S1');
    await lead.lead('end');
    await restart_bridge();
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await page.setViewportSize({ width: 390, height: 844 });
    for (const index of [1, 2]) {
        await page.getByText('Manage projects').tap();
        await page.getByLabel('Repository').selectOption({ index });
        await page.getByText('Enroll repository').tap();
        await page.getByText('Manage projects').waitFor();
    }
    const picker = page.getByLabel('Project', { exact: true });
    const other = (await picker.locator('option', { hasText: 'bakery' }).getAttribute('value'))!;
    const project = (await picker.locator('option').filter({ hasNotText: /Choose|bakery/ }).getAttribute('value'))!;
    const cuts: TimelineRequest[] = [];
    const ops: string[] = [];
    let rejected = false;
    let revoked = false;
    await page.route('**/map', async (route) => {
        const body = route.request().postDataJSON();
        ops.push(body.op);
        if (body.op === 'trial') {
            const { reply } = pilot.exchange.find((item) => item.note === 'What is kept so far')!;
            return route.fulfill({ json: { ...reply, project: { id: project, label: 'Kitchen' } } });
        }
        if (body.op === 'projects') {
            return route.fulfill({ json: { projects: [project, other].map((id) => ({ id, label: 'Kitchen' })) } });
        }
        if (body.op === 'timeline_at') {
            cuts.push(body);
            if (revoked) return route.fulfill({ status: 422, json: { ok: false, code: 'unknown_ref', error: 'Gone' } });
        }
        // Supply the one suggestion the isolated report cannot have.
        if (body.op === 'links') {
            const row = {
                link: 'a'.repeat(64), from_id: body.record, to_id: 'idea-000000000001', title: 'Column width',
                standing: 'suggested', basis: 'shared_terms', terms: ['column'], why: 'A shared word',
                sources: ['src-0000000000000001'], event: 0,
            };
            return route.fulfill({ json: { project, record: body.record, rev: 1, links: rejected ? [] : [row], more: false } });
        }
        if (body.op === 'correct_link') {
            rejected = body.action === 'reject' && body.project === project;
            return route.fulfill({ json: { ok: true, event: 1 } });
        }
        return route.continue();
    });
    await picker.selectOption(project);
    const grid = page.getByRole('region', { name: 'Direction', exact: true });
    const editor = page.getByRole('dialog', { name: /Feature rules|Preview changes/ });
    const button = (name: string) => editor.getByRole('button', { name, exact: true });
    const edit = grid.getByRole('button', { name: /Start a feature tree|Edit feature rules/ });
    const parent = editor.getByRole('combobox');
    const starter = grid.getByRole('button', { name: 'Start a feature tree' });
    const check_empty = async () => {
        await grid.getByText('No features yet').waitFor();
        await starter.waitFor();
        assert.equal(await grid.getByRole('button').count(), 1);
        assert.equal(await grid.getByRole('tree').count(), 0);
        assert.equal(await page.getByRole('button', { name: /INDEXED RUNS/ }).count(), 0);
        await page.getByRole('button', { name: /Review ·/ }).waitFor();
    };
    await check_empty();
    await picker.selectOption(other);
    await check_empty();
    const before_back = ops.length;
    await page.goBack();
    await starter.waitFor();
    assert.equal(await picker.inputValue(), project);
    assert.ok(!ops.slice(before_back).some(op => ['changes_since', 'next_questions', 'remember_focus'].includes(op)));
    await page.getByText('Open project recap').tap();
    await edit.press('Enter');
    for (const name of ['Menus', 'Lunch', 'Soup']) {
        await button(name === 'Menus' ? 'Add feature' : 'Add child').press('Enter');
        await editor.locator('.feature-name:focus').waitFor();
        await page.keyboard.type(name);
    }
    await button('Preview rules').press('Enter');
    await editor.getByText('New · Soup', { exact: true }).waitFor();
    await page.keyboard.press('Escape');
    await editor.waitFor({ state: 'detached' });
    assert.ok(!ops.includes('commit_features'));
    await edit.tap();
    for (const name of ['Menus', 'Lunch', 'Soup', 'Specials']) {
        await button(['Menus', 'Specials'].includes(name) ? 'Add feature' : 'Add child').tap();
        await editor.locator('.feature-name').fill(name);
        if (name === 'Menus') await editor.getByLabel('Path patterns').fill('recipes/**');
    }
    await button('Menus').tap();
    assert.deepEqual(await parent.locator('option').allTextContents(), ['Top level', 'Specials']);
    await button('Lunch').tap();
    await parent.selectOption({ label: 'Specials' });
    await button('Soup').tap();
    assert.equal(await parent.locator('option:checked').textContent(), 'Lunch');
    for (const colorScheme of ['dark', 'light'] as const) {
        await page.emulateMedia({ colorScheme });
        assert.ok(await editor.evaluate((node) => node.scrollWidth <= node.clientWidth));
    }
    await button('Preview rules').tap();
    await button('Accept rules').tap();
    await grid.getByText('Feature rules accepted · v1').waitFor();
    await open_map_tools(page);
    await edit.tap();
    for (const target of ['Specials', 'Menus']) {
        await button('Lunch').tap();
        await button('Remove feature').tap();
        await editor.getByText(/Move Soup to/).waitFor();
        assert.equal(await parent.locator('option:checked').textContent(), 'Specials');
        if (target === 'Menus') await parent.selectOption({ label: target });
        await button('Confirm removal').tap();
        await button('Preview rules').tap();
        await editor.getByText('Soup · Lunch → ' + target, { exact: true }).waitFor();
        await button('Keep editing').tap();
        await button('Undo').tap();
    }
    await button('Cancel').tap();
    assert.equal(ops.filter(op => op === 'commit_features').length, 1);
    await grid.getByRole('treeitem', { name: /Specials/ }).press('Enter');
    await grid.getByText('Compare goals · Specials').tap();
    const scope = /Own work only.*Branch/;
    await page.locator('.roadmap').getByText(scope).waitFor();
    await page.getByText('← Back to feature').tap();
    await grid.getByText('Open timeline · Specials').tap();
    const timeline = page.getByRole('dialog', { name: 'Feature timeline' });
    await timeline.getByText(scope).waitFor();
    await page.keyboard.press('Escape');
    await timeline.waitFor({ state: 'detached' });
    cuts.length = 0;
    await grid.getByRole('treeitem', { name: /Menus/ }).press('Enter');
    const current = grid.locator('[data-column=current]');
    await current.press('Enter');
    const open = grid.getByText('Open timeline · Menus');
    await open.waitFor();
    assert.equal(cuts.length, 0);
    await open.press('Enter');
    const dialog = page.getByRole('dialog', { name: 'Feature timeline' });
    await dialog.getByText(/No matching evidence/).waitFor();
    assert.doesNotMatch(await dialog.innerText(), scope);
    const feature = dialog.getByRole('combobox');
    assert.match(cuts[0].feature!, /^feature-/);
    assert.equal(await feature.inputValue(), cuts[0].feature);
    await feature.selectOption('');
    const live = dialog.getByText(/Open current result/);
    await live.waitFor();
    await dialog.getByLabel('Previous event').tap();
    await dialog.getByText(/^Through .* · 1 stop · The slider follows verified merges/).waitFor();
    await live.waitFor();
    const cutoff = cuts.at(-1)!.cutoff;
    assert.ok(cutoff);
    await dialog.getByLabel('Filter events').fill('column');
    await dialog.getByText(/^1 of .* events/).waitFor();
    assert.equal(await dialog.locator('li[data-shown]').count(), 1);
    for (const colorScheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme });
        assert.ok(await dialog.evaluate((node) => node.scrollWidth <= node.clientWidth));
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    await dialog.getByRole('button', { name: /Open decision tree/ }).press('Enter');
    await dialog.locator('.trace .event', { hasText: 'Saved report' }).tap();
    await page.locator('dialog pre', { hasText: 'The weekly menu reads it.' }).waitFor();
    await page.keyboard.press('Escape');
    await page.locator('dialog pre').waitFor({ state: 'detached' });
    await page.keyboard.press('Escape');
    await live.waitFor();
    assert.equal(cuts.at(-1)!.cutoff, cutoff);
    await live.tap();
    const report = page.getByRole('button', { name: 'Open report', exact: true });
    await report.waitFor();
    const result = page.url();
    await page.getByText('Hide details').tap();
    assert.equal(await page.getByText('Inspect links').isVisible(), false);
    await page.getByText('Show details').tap();
    await page.getByText('Inspect links').tap();
    await page.getByText('Reject', { exact: true }).press('Enter');
    await page.getByText(/Rejected · event 1/).waitFor();
    assert.ok(rejected);
    await page.keyboard.press('Escape');
    await page.locator('.inspector').waitFor({ state: 'detached' });
    await report.tap();
    const drawer = page.getByRole('dialog');
    await drawer.getByText('Pin idea').tap();
    const question = 'Which column is missing?';
    await drawer.getByLabel('Question').fill(question);
    await drawer.getByText('Save', { exact: true }).tap();
    await drawer.getByText(/Open in IDEAS/).waitFor();
    await page.keyboard.press('Escape');
    await page.locator('.related', { hasText: question }).waitFor();
    assert.equal(page.url(), result);
    await page.goBack();
    await dialog.getByText(/^Through .* · 1 stop · The slider follows verified merges/).waitFor();
    assert.equal(await dialog.getByLabel('Filter events').inputValue(), 'column');
    assert.equal(cuts.at(-1)!.cutoff, cutoff);
    assert.equal(cuts.at(-1)!.feature, null);
    await page.keyboard.press('Escape');
    await open.waitFor();
    await page.locator('.direction-grid button:focus').waitFor();
    assert.equal(await current.getAttribute('aria-current'), 'true');
    const search = page.getByRole('region', { name: 'Project search' });
    await search.getByText(/SEARCH/).tap();
    await search.getByRole('searchbox').fill('column');
    await search.getByText('Search project').tap();
    await search.getByLabel('Show').selectOption('idea');
    await search.getByText(/1 of .* loaded matches/).waitFor();
    assert.equal(await search.locator('[data-shown]').count(), 1);
    await search.getByRole('button', { name: /Which column is missing/ }).press('Enter');
    await page.getByRole('region', { name: 'Selection', exact: true }).getByRole('heading', { name: question }).waitFor();
    await page.goBack();
    await open.waitFor();
    await search.locator('button[data-shown]:focus').waitFor();
    await picker.selectOption(other);
    await check_empty();
    await open_map_tools(page);
    await page.getByText('No runs indexed for this project.').waitFor();
    assert.equal(await search.getByRole('searchbox').count(), 0);
    assert.equal(await page.getByText(question).count(), 0);
    await page.goBack();
    await open.waitFor();
    assert.equal(await picker.inputValue(), project);
    assert.equal(await current.getAttribute('aria-current'), 'true');
    revoked = true;
    await open.tap();
    await dialog.getByText('This reference is no longer available.').waitFor();
    assert.equal(await dialog.locator('[data-shown]').count(), 0);
    const before_reading = ops.length;
    await page.goto(result + '&reading=1');
    await page.getByText('Show full map').waitFor();
    await report.waitFor();
    const extras = page.locator('.direction-grid, #timeline-title, [aria-label="Project search"]');
    assert.equal(await extras.count(), 0);
    assert.equal(await page.getByRole('button', { name: 'Feature timeline' }).count(), 0);

    const alone = new URL(result);
    alone.hash = 'project=' + project + '&pilot=1';
    await page.goto(alone.href);
    await page.getByText('Manual feedback', { exact: true }).tap();
    await page.getByLabel('Case and view').selectOption('3');
    await page.getByText('Open project recap').tap();
    await page.getByRole('region', { name: 'Project recap' }).getByText(/Changes since review/).waitFor();
    assert.equal(await extras.count(), 0);
    assert.equal(await page.getByRole('button', { name: 'Feature timeline' }).count(), 0);
    assert.deepEqual(ops.slice(before_reading).filter((op) => ['project_direction', 'timeline_at', 'search', 'runs'].includes(op)), []);
    assert.ok(!ops.includes('acknowledge_through'));
});
