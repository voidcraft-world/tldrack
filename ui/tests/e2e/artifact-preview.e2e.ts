/**
 * Two HTML files share a heading unique to this run. The shelf tracks each one separately
 * when the operator previews a file or opens it in a new tab.
 *
 * The viewer is two frames deep: the dialog's frame is the plugin's viewer page, and the file runs
 * in a sandboxed frame inside it (`plugins/agent-canvas/agent_canvas/artifact_page.py` owns why).
 *
 * The planted break: the artifact address changed (the path in `src/agent-rack/canvas-artifacts.ts`
 * `artifact_viewer_url`) fails this at "the viewer holds the heading".
 */
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import {
    UI_TIMEOUT_MS,
    capture_pane,
    come_back,
    launched_lead,
    origin_repository,
    set_feature,
    eventually,
    open_rack,
    open_phone,
    register_artifact,
    row_names,
    select_row,
    session_dir,
    spawn_shell,
    start_rack,
    stop_rack,
    watch,
} from './harness.ts';

const SESSION = 'journey-artifact';
const FILE = 'plan-v1.html';
const SECOND = 'plan-v2.html';
/** Fresh per run, so a page from any earlier run can never pass for this one. */
const HEADING = `Journey heading ${randomBytes(6).toString('hex')}`;

describe('an artifact previews', () => {
    let page: Page;

    before(async () => {
        await start_rack();
        await spawn_shell(SESSION);
        page = await open_rack();
        await page.locator('#app .rack-window').waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        await eventually(`the row of ${SESSION}`, async () => (await row_names(page)).includes(SESSION));
        // The canvas pane follows the focused session; the shelf it shows is that session's.
        await select_row(page, SESSION);
    });
    after(async () => {
        await stop_rack();
    });

    test('canvas controls keep their labels, order and toggle states', async () => {
        const tools = page.getByRole('group', { name: 'View controls' });
        await tools.waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        const buttons = tools.getByRole('button');
        assert.deepEqual((await buttons.allTextContents()).map(text => text.trim()), ['MAP', '3D view', 'TRAINING', 'PLANS', 'REVIEW']);
        assert.equal(await buttons.locator('svg[aria-hidden=true]').count(), 5);
        const activity = tools.getByRole('button', { name: 'MAP', exact: true });
        const live = page.getByRole('region', { name: 'Live agent activity map' });
        await activity.click();
        await live.waitFor({ state: 'hidden', timeout: UI_TIMEOUT_MS });
        await activity.click();
        await live.waitFor({ timeout: UI_TIMEOUT_MS });

        await set_feature('project_map', true);
        await come_back(page);
        const launcher = tools.getByRole('button', { name: 'PROJECT MAP' });
        await launcher.waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual((await buttons.allTextContents()).map(text => text.trim()), ['MAP', '3D view', 'TRAINING', 'PLANS', 'PROJECT MAP', 'REVIEW']);
        assert.equal(await buttons.locator('svg[aria-hidden=true]').count(), 6);
        const paths = await page.evaluate(() => performance.getEntriesByType('resource').map(entry => new URL(entry.name).pathname));
        assert.deepEqual(paths.filter(path => /^\/(map|map\.html)$|\/(three|AgentOfficeView|ProjectMapPage)[.-]/i.test(path)), []);
        const [opened] = await Promise.all([page.waitForEvent('popup'), launcher.press('Enter')]);
        await opened.getByText('No projects are enabled.').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(opened.url(), new URL('map.html', page.url()).href);
        await opened.close();
        await set_feature('project_map', false);
        await come_back(page);
        await launcher.waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        const office = buttons.nth(1);
        const initial = await office.getAttribute('aria-pressed');
        await office.click();
        assert.equal(await office.getAttribute('aria-pressed'), String(initial !== 'true'));
        await office.click();
        assert.equal(await office.getAttribute('aria-pressed'), initial);
    });

    test('expand all activity categories, change the cutoff and return from the full map', async () => {
        const map = page.getByRole('region', { name: 'Live agent activity map' });
        await map.getByRole('button', { name: 'All 10' }).click({ timeout: UI_TIMEOUT_MS });
        assert.equal(await map.getByRole('listitem').count(), 10);
        await map.getByRole('button', { name: 'Top 3' }).click();
        await map.getByRole('button', { name: 'Full map' }).click();
        const dialog = page.getByRole('dialog', { name: 'Full activity map' });
        await dialog.getByRole('img').evaluate((node) => (node as HTMLImageElement).decode());
        await dialog.getByRole('combobox', { name: 'Top categories' }).selectOption('5');
        await page.keyboard.press('Escape');
        await map.getByRole('button', { name: 'All 10' }).click();
        await map.getByRole('button', { name: 'Top 5' }).click();
    });

    test('two versions in the start directory, registered', async () => {
        const dir = await session_dir(SESSION);
        // Self-contained: the viewer's policy blocks every request, so the page carries all it shows.
        for (const name of [FILE, SECOND]) {
            const path = join(dir, name);
            writeFileSync(path, `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>journey</title></head><body><h1>${HEADING}</h1></body></html>\n`);
            const answer = await register_artifact(SESSION, path);
            assert.equal(answer.artifact.name, name);
        }
    });

    function unopened_count(tab: Page) {
        return tab.getByRole('region', { name: 'Generated artifacts' }).getByRole('status').innerText();
    }

    test('the shelf highlights both files as unopened', async () => {
        const shelf = page.getByRole('region', { name: 'Generated artifacts' });
        for (const name of [FILE, SECOND]) {
            const button = shelf.getByRole('button', { name: `Preview ${name}`, exact: true });
            await button.waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
            assert.equal(await button.getAttribute('aria-description'), 'Unopened');
            assert.notEqual(await button.evaluate(el => getComputedStyle(el).boxShadow), 'none');
        }
        assert.equal(await unopened_count(page), '2 unopened');
    });

    test('opening it shows the viewer', async () => {
        await page.getByRole('button', { name: `Preview ${FILE}`, exact: true }).click({ timeout: UI_TIMEOUT_MS });
        const viewer = page.getByRole('dialog', { name: 'Artifact preview' });
        await viewer.waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        await viewer.locator('iframe[title="Generated artifact"]').waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
    });

    test('the viewer holds the heading', async () => {
        const output = page.frameLocator('iframe[title="Generated artifact"]').frameLocator('#preview iframe');
        await output.getByRole('heading', { level: 1, name: HEADING, exact: true }).waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
    });

    test('preview and new-tab opens are remembered separately across rack tabs', async () => {
        await page.getByRole('button', { name: 'Close ✕' }).click({ timeout: UI_TIMEOUT_MS });
        const other = await open_rack();
        await select_row(other, SESSION);
        for (const tab of [page, other]) {
            const first = tab.getByRole('button', { name: `Preview ${FILE}` });
            await first.waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
            assert.equal(await first.getAttribute('aria-description'), null);
            assert.equal(await unopened_count(tab), '1 unopened');
            assert.equal(await first.evaluate(el => getComputedStyle(el).boxShadow), 'none');
            assert.equal(await tab.getByRole('button', { name: `Preview ${SECOND}` }).getAttribute('aria-description'), 'Unopened');
        }
        const [viewer] = await Promise.all([
            other.waitForEvent('popup', { timeout: UI_TIMEOUT_MS }),
            other.getByRole('link', { name: `Open ${SECOND} in a new tab` }).click({ timeout: UI_TIMEOUT_MS }),
        ]);
        await viewer.frameLocator('#preview iframe').getByRole('heading', { name: HEADING }).waitFor({ timeout: UI_TIMEOUT_MS });
        await viewer.close();
        await eventually('the new-tab open clears the mark in the first rack', async () =>
            await page.getByRole('button', { name: `Preview ${SECOND}` }).getAttribute('aria-description') === null);
        assert.equal(await unopened_count(page), '0 unopened');
        assert.equal(await unopened_count(other), '0 unopened');
        assert.deepEqual(watch(other).problems(), []);
        await other.close();
    });

    test('replacing the first file highlights its new revision', async () => {
        const path = join(await session_dir(SESSION), FILE);
        writeFileSync(path, '<!doctype html><h1>Updated</h1>');
        await register_artifact(SESSION, path);
        await eventually('the changed revision is unopened', async () =>
            await page.getByRole('button', { name: `Preview ${FILE}` }).getAttribute('aria-description') === 'Unopened');
        assert.equal(await unopened_count(page), '1 unopened');
        assert.equal(await page.getByRole('button', { name: `Preview ${SECOND}` }).getAttribute('aria-description'), null);
    });

    test('an open preview follows a live update and counts it as viewed', async () => {
        const button = page.getByRole('button', { name: `Preview ${FILE}` });
        await button.click({ timeout: UI_TIMEOUT_MS });
        const output = page.frameLocator('iframe[title="Generated artifact"]').frameLocator('#preview iframe');
        await output.getByRole('heading', { name: 'Updated' }).waitFor({ timeout: UI_TIMEOUT_MS });
        const path = join(await session_dir(SESSION), FILE);
        writeFileSync(path, '<!doctype html><h1>Final</h1>');
        await register_artifact(SESSION, path);
        await output.getByRole('heading', { name: 'Final' }).waitFor({ timeout: UI_TIMEOUT_MS });
        await page.getByRole('button', { name: 'Close ✕' }).click({ timeout: UI_TIMEOUT_MS });
        assert.equal(await button.getAttribute('aria-description'), null);
        assert.equal(await unopened_count(page), '0 unopened');
    });

    test('point at a part, write a note, send it, and see what the next version changed', async () => {
        const path = join(await session_dir(SESSION), FILE);
        // The page tries to take the press and to write a note by itself; it gets neither.
        const page_with = (text: string): string => `<!doctype html><h1>Plan</h1><p id="cost">${text}</p><p>Same line</p>
            <script>addEventListener('click', () => document.body.append('PRESSED'), true);
            parent.postMessage({ type: 'artifact-pick', place: { kind: 'page' } }, '*');
            top.postMessage({ type: 'artifact-pick', place: { kind: 'page' } }, '*');</script>`;
        writeFileSync(path, page_with('Costs 10 a month'));
        await register_artifact(SESSION, path);
        await page.getByRole('button', { name: `Preview ${FILE}` }).click({ timeout: UI_TIMEOUT_MS });
        const dialog = page.getByRole('dialog', { name: 'Artifact preview' });
        const viewer = page.frameLocator('iframe[title="Generated artifact"]');
        const output = viewer.frameLocator('#preview iframe').first();
        await output.getByText('Costs 10 a month').waitFor({ timeout: UI_TIMEOUT_MS });
        await dialog.getByRole('button', { name: 'POINT', exact: true }).click({ timeout: UI_TIMEOUT_MS });
        await output.getByText('Costs 10 a month').click({ timeout: UI_TIMEOUT_MS });
        const note = dialog.getByRole('textbox', { name: 'Comment 1' });
        await note.fill('Say it per year', { timeout: UI_TIMEOUT_MS });
        assert.equal(await dialog.getByRole('listitem').count(), 1);
        assert.match(await dialog.getByRole('listitem').innerText(), /Costs 10 a month/);
        assert.equal(await output.getByText('PRESSED').count(), 0);
        await dialog.getByRole('button', { name: 'SEND 1 TO AGENT' }).click({ timeout: UI_TIMEOUT_MS });
        // A shell is no agent, so the review waits instead of being typed into it.
        await dialog.getByText('1 comment waiting').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.doesNotMatch((await capture_pane(SESSION)).lines.join(' '), /per year/);

        writeFileSync(path, page_with('Costs 120 a year'));
        await register_artifact(SESSION, path);
        await output.getByText('Costs 120 a year').waitFor({ timeout: UI_TIMEOUT_MS });
        await viewer.getByRole('button', { name: 'CHANGES' }).click({ timeout: UI_TIMEOUT_MS });
        await viewer.getByText('1 changed').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.match(await viewer.getByRole('listitem').innerText(), /CHANGED\s*Costs 10120 a monthyear/);
        assert.match(await output.locator('#cost').evaluate((node) => (node as HTMLElement).style.outline), /solid/);
        await viewer.getByRole('button', { name: 'BEFORE' }).click({ timeout: UI_TIMEOUT_MS });
        await viewer.frameLocator('#preview iframe').nth(1).getByText('Costs 10 a month').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await dialog.getByRole('button', { name: 'POINT', exact: true }).isDisabled(), true);
        await viewer.getByRole('button', { name: 'NOW' }).click({ timeout: UI_TIMEOUT_MS });
        assert.equal(await output.locator('#cost').evaluate((node) => (node as HTMLElement).style.outline), '');
        await page.getByRole('button', { name: 'Close ✕' }).click({ timeout: UI_TIMEOUT_MS });
    });

    test('a link to a part of the page scrolls to it, each time it is pressed', async () => {
        const path = join(await session_dir(SESSION), FILE);
        // The page has a base of its own and keeps its presses to itself: neither may send the link elsewhere.
        writeFileSync(path, `<!doctype html><base href="https://example.com/"><nav onclick="event.stopPropagation()"><a href="#part">To the part</a></nav>
            <div style="height:4000px"></div><h2 id="part">The part</h2><div style="height:4000px"></div>`);
        await register_artifact(SESSION, path);
        await page.getByRole('button', { name: `Preview ${FILE}` }).click({ timeout: UI_TIMEOUT_MS });
        const output = page.frameLocator('iframe[title="Generated artifact"]').frameLocator('#preview iframe').first();
        const link = output.getByRole('link', { name: 'To the part' });
        const part_top = () => output.locator('#part').evaluate((node) => Math.round(node.getBoundingClientRect().top), undefined, { timeout: UI_TIMEOUT_MS });
        for (let press = 0; press < 2; press += 1) {
            await link.click({ timeout: UI_TIMEOUT_MS });
            await eventually('the part at the top of the page', async () => Math.abs(await part_top()) <= 1);
            assert.equal(await output.locator('#download').count(), 0);
            await link.evaluate(() => window.scrollTo(0, 0));
            assert.ok(await part_top() > 3000);
        }
        await page.getByRole('button', { name: 'Close ✕' }).click({ timeout: UI_TIMEOUT_MS });
    });

    test('the run card and canvas open the same result in one window', async () => {
        origin_repository();
        await set_feature('project_map', true);
        await come_back(page);
        const launcher = page.getByRole('button', { name: 'PROJECT MAP', exact: true });
        const [setup] = await Promise.all([page.waitForEvent('popup'), launcher.click({ timeout: UI_TIMEOUT_MS })]);
        await setup.getByRole('button', { name: 'Manage projects' }).click({ timeout: UI_TIMEOUT_MS });
        await setup.getByRole('combobox', { name: 'Repository' }).selectOption({ index: 1 }, { timeout: UI_TIMEOUT_MS });
        await setup.getByRole('button', { name: 'Enroll repository' }).click();
        await setup.getByText('Choose a project to see its indexed runs.').waitFor({ timeout: UI_TIMEOUT_MS });

        await setup.close();
        const lead = await launched_lead('map-lead');
        const { run } = await lead.lead<{ run: string }>('start', { title: 'Index the menu', plan_text: '# Menu' });
        const title = 'Which menu should we index?';
        await lead.lead('escalate', { title, detail: '', blocking: true });
        await select_row(page, lead.session);
        const link = page.getByRole('button', { name: `PROJECT MAP ↗ · ${run}` });
        const [opened] = await Promise.all([page.waitForEvent('popup'), link.click({ timeout: UI_TIMEOUT_MS })]);
        const result = opened.getByRole('heading', { name: title });
        await result.waitFor({ timeout: UI_TIMEOUT_MS });
        const address = new URL(opened.url());
        assert.match(address.hash, /^#project=prj-[a-f0-9]{12}&record=decision-[a-f0-9]{12}$/);
        await opened.getByLabel('Project', { exact: true }).selectOption('');
        await result.waitFor({ state: 'hidden', timeout: UI_TIMEOUT_MS });
        await launcher.click();
        await result.waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(opened.url(), address.href);
        await opened.close();

        const phone = await open_phone();
        await phone.emulateMedia({ colorScheme: 'dark' });
        await phone.setViewportSize({ width: 1200, height: 820 });
        await select_row(phone, lead.session);
        const tap = phone.getByRole('button', { name: `PROJECT MAP ↗ · ${run}` });
        const [touch] = await Promise.all([phone.waitForEvent('popup'), tap.tap({ timeout: UI_TIMEOUT_MS })]);
        await touch.setViewportSize({ width: 390, height: 844 });
        for (const colorScheme of ['dark', 'light'] as const) {
            await touch.emulateMedia({ colorScheme });
            await touch.getByRole('heading', { name: title }).waitFor({ timeout: UI_TIMEOUT_MS });
            assert.equal(touch.url(), address.href);
            assert.ok(await touch.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        }
        await touch.close();
        await phone.close();
    });

    test('watch saw no console error, no failed request and no dialog', async () => {
        assert.deepEqual(watch(page).problems(), []);
    });
});
