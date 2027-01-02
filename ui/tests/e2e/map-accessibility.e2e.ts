import assert from 'node:assert/strict';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import type { Page } from 'playwright';
import { map_direction_reply_schema, map_feature_history_reply_schema } from '@tldrack/schemas/map-direction.ts';
import fixture from '../../../schemas/tests/fixtures/map-direction.json' with { type: 'json' };
import { MAP_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, ended_run, open_page, open_rack, set_feature, start_rack, stop_rack } from './harness.ts';
import { ask_map, bell_question, enroll_project, serve_map, open_map_tools } from './map-desk.ts';

let run: string;
before(async () => {
    await start_rack({ reviewer: 'double' });
    await serve_map();
    await set_feature('shared_memory', true);
    await set_feature('adversarial_review', true);
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await enroll_project(page);
    const project = (await ask_map(page, { op: 'projects' })).projects[0].id;
    await bell_question(page, project);
    run = (await ended_run('menu', 'Change the weekly menu?')).run;
    await page.close();
});
after(() => stop_rack());

async function capture(page: Page, name: string) {
    if (process.env.SHOTS)
        await page.screenshot({
            path: join(process.env.SHOTS, name + '.png'),
            mask: [page.locator('iframe:visible')],
            maskColor: '#1c2024',
        });
}

async function fits(page: Page) {
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.deepEqual(
        await page
            .locator('button:visible, summary:visible')
            .evaluateAll((nodes) => nodes.filter((node) => node.scrollWidth > node.clientWidth + 1).map((node) => node.className)),
        []
    );
}

test('keyboard round trip from a result through its report and goal to a draft and back', async () => {
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    const project = (await ask_map(page, { op: 'projects' })).projects[0].id;
    await page.getByLabel('Project', { exact: true }).selectOption(project);
    await open_map_tools(page);
    await page.getByRole('button', { name: /INDEXED RUNS/ }).press('Enter');
    await page.locator('.map-run', { hasText: run }).press('Enter');
    const trace = page.getByRole('button', { name: /Trace result/ });
    await trace.press('Enter');
    const report = page.locator('.event', { hasText: 'Saved report' });
    await report.press('Enter');
    const dialog = page.getByRole('dialog', { name: 'Source' });
    await dialog.locator('pre').waitFor();
    assert.ok(await dialog.evaluate((el) => el.querySelector('pre')!.offsetTop < el.querySelector<HTMLElement>('.versions')!.offsetTop));
    await capture(page, 'source');
    await page.keyboard.press('Escape');
    await page.locator('.event:focus').waitFor();
    assert.ok(await report.evaluate((el) => el === document.activeElement));
    await page.keyboard.press('Escape');
    await trace.waitFor();
    assert.ok(await trace.evaluate((el) => el === document.activeElement));
    const goals = page.getByRole('button', { name: /GOAL CASES/ });
    await goals.press('Enter');
    const roadmap = page.getByLabel('Roadmap', { exact: true });
    await roadmap.getByText('Compare next checks').press('Enter');
    const prepare = roadmap.getByText('Prepare a handoff');
    await prepare.press('Enter');
    const preview = roadmap.getByLabel('Handoff preview');
    await preview.getByRole('heading', { name: 'What would travel' }).waitFor();
    await preview.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await capture(page, 'draft');
    await preview.getByLabel('Text', { exact: true }).fill('');
    await preview.getByText(/Enter text to review/).waitFor();
    assert.ok(await preview.getByText('Approve this text').isDisabled());
    await fits(page);
    await preview.getByText('Close', { exact: true }).press('Enter');
    assert.ok(await prepare.evaluate((el) => el === document.activeElement));
    await page.keyboard.press('Escape');
    await roadmap.waitFor({ state: 'detached' });
    assert.ok(await goals.evaluate((el) => el === document.activeElement));
    await page.keyboard.press('Escape');
    await page.locator('.map-run:focus').waitFor();
    await page.close();
});

test('linked features stay in view with a long history, touch cancellation, zoom and project navigation', async () => {
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    const picker = page.getByLabel('Project', { exact: true });
    const project = (await ask_map(page, { op: 'projects' })).projects[0];
    const data = map_direction_reply_schema.parse(fixture.exchange[1].reply);
    const older = map_feature_history_reply_schema.parse(fixture.exchange[5].reply);
    const first = older.entries.at(-1)!;
    const names = ['Keel', 'Ballast', 'Rigging', 'Deck', 'Rudder'];
    data.features.push(...names.map((name, index) => ({ ...data.features[2], name, slot: index + 5, id: 'feature-00000000001' + index })));
    const entries = Array.from({ length: 100 }, (_, i) => ({
        ...first,
        id: 'entry-' + String(i).padStart(12, '0'),
        title: 'Hull inspection ' + i,
        paths: ['drawing/' + 'bulkhead/'.repeat(35) + 'final.svg'],
    }));
    const questions = older.questions.filter((q) => first.questions.some(({ ref }) => q.ref === ref));
    const history = map_feature_history_reply_schema.parse({
        ...older,
        project,
        questions,
        entries,
        total: 100,
        counted: 100,
        next_after: null,
    });
    await page.route('**/map', async (route) => {
        const body = route.request().postDataJSON();
        if (body.op === 'project_direction') return route.fulfill({ json: { ...data, project } });
        if (body.op === 'feature_history') return route.fulfill({ json: history });
        return route.continue();
    });
    await picker.selectOption(project.id);
    const grid = page.locator('.direction-grid');
    const hull = grid.locator('[data-column=both]', { hasText: 'Hull' });
    await hull.waitFor();
    await open_map_tools(page);
    const link = page.url();
    const open = page.getByLabel('3D view', { exact: true });
    const pane = page.getByLabel('Linked 3D view');
    await page.setViewportSize({ width: 1440, height: 900 });
    await open.press('Enter');
    const grip = page.getByRole('separator');
    await grip.waitFor();
    const session = await page.context().newCDPSession(page);
    const x = (await grip.boundingBox())!.x + 6;
    await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y: 300 }] });
    await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: x - 100, y: 300 }] });
    await page.locator('[aria-valuenow="412"]').waitFor();
    await session.send('Input.dispatchTouchEvent', { type: 'touchCancel', touchPoints: [] });
    await page.locator('[aria-valuenow="312"]').waitFor();
    await pane.locator('.stage span').first().waitFor();
    assert.equal(await pane.locator('.stage span').count(), 9);
    await grip.press('Tab');
    await page.keyboard.press('Enter');
    await pane.locator('.feature > button:focus', { hasText: 'Hull' }).waitFor();
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Enter');
    await grid.locator('.chosen', { hasText: 'Sail' }).waitFor();
    await hull.press('Enter');
    await grid.getByRole('button', { name: 'Include earlier and excluded work' }).press('Enter');
    const last = grid.locator('.evidence-entry', { hasText: 'Hull inspection 99' });
    await last.locator('summary').press('Enter');
    await last.getByText(/bulkhead/).waitFor();
    await pane.locator('.feature > button', { hasText: 'Sail' }).press('Enter');
    const older_mark = pane.locator('.feature details button', { hasText: /Hull inspection 99/ });
    await pane.locator('.feature').first().locator('summary').press('Enter');
    await older_mark.press('Enter');
    await grid.locator('.evidence-entry[aria-current=true]', { hasText: 'Hull inspection 99' }).waitFor();
    await pane.getByText('Go to grid').press('Enter');
    assert.ok(await hull.evaluate((el) => el === document.activeElement));
    await grid.getByText('Back to cell').press('Enter');
    await open.press('Enter');
    for (const width of [390, 768, 1440, 1920]) {
        await page.setViewportSize({ width, height: 900 });
        if (width === 1920) {
            await open.press('Enter');
            await grip.press('End');
            await pane.locator('.stage span').first().waitFor();
        }
        for (const colorScheme of ['dark', 'light'] as const) {
            await page.emulateMedia({ colorScheme });
            await grid.evaluate((el) => {
                window.scrollBy(0, el.getBoundingClientRect().top - document.querySelector('header')!.offsetHeight);
            });
            await fits(page);
            await capture(page, 'map-' + width + '-' + colorScheme);
        }
    }
    await page.setViewportSize({ width: 390, height: 844 });
    await open.press('Enter');
    await open.press('Enter');
    await pane.getByText('Jump to features ↓').waitFor();
    assert.ok(
        await pane.evaluate(
            (el) => el.getBoundingClientRect().top > document.querySelector('.direction-grid')!.getBoundingClientRect().bottom
        )
    );
    await session.send('Emulation.setPageScaleFactor', { pageScaleFactor: 2 });
    await pane.getByText('Jump to features ↓').press('Enter');
    await page.keyboard.press('End');
    await page.keyboard.press('Enter');
    await pane.getByText('Go to grid').press('Enter');
    await grid.locator('button:focus', { hasText: 'Rudder' }).waitFor();
    await session.send('Emulation.setPageScaleFactor', { pageScaleFactor: 1 });
    await page.goBack();
    await page.goBack();
    await page.getByText('Manage projects').waitFor();
    await page.goForward();
    await pane.locator('.feature').first().waitFor();
    assert.equal(page.url(), link);
    await page.close();
    if (process.env.SHOTS) {
        const rack = await open_rack();
        await rack.locator('.review-counts').first().waitFor();
        for (const width of [390, 768, 1440, 1920]) {
            await rack.setViewportSize({ width, height: 900 });
            if (width === 390) await rack.locator('.mobilebar__pane', { hasText: 'LIST' }).click();
            for (const colorScheme of ['dark', 'light'] as const) {
                await rack.emulateMedia({ colorScheme });
                await capture(rack, 'rack-' + width + '-' + colorScheme);
            }
        }
    }
});

test('a late run index cannot replace the project now shown', async () => {
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await page.getByText('Manage projects').waitFor();
    const late = { id: 'prj-000000000001', label: 'Slow mill' };
    const current = { id: 'prj-000000000002', label: 'New mill' };
    let release!: () => void;
    const held = new Promise<void>((resolve) => {
        release = resolve;
    });
    const arrived = page.waitForRequest((request) => request.url().endsWith('/map') && request.postDataJSON()?.op === 'runs');
    await page.route('**/map', async (route) => {
        const body = route.request().postDataJSON();
        if (body.op === 'projects') return route.fulfill({ json: { projects: [late, current] } });
        if (body.op !== 'runs') return route.continue();
        const project = body.project === late.id ? late : current;
        if (project === late) {
            await held;
        }
        return route.fulfill({ json: { project, runs: [], next_before: null } });
    });
    const switch_to = (id: string) =>
        page.evaluate((id) => {
            location.hash = 'project=' + id;
        }, id);
    await switch_to(late.id);
    await arrived;
    await switch_to(current.id);
    await open_map_tools(page);
    await page.getByText('No runs indexed for this project.').waitFor();
    release();
    await page.unrouteAll({ behavior: 'wait' });
    const picker = page.getByLabel('Project', { exact: true });
    assert.equal(await picker.inputValue(), current.id);
    assert.equal(await page.locator('.map-scene').count(), 0);
    await page.close();
});
