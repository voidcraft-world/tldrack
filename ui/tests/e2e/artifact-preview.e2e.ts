/**
 * Journey: an artifact previews. A shell writes one small self-contained HTML file, with a heading
 * this run invents, in its start directory, and registers it. The shelf in the canvas pane lists
 * the file; opening it shows the viewer, and the viewer's frame holds the heading.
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
    eventually,
    open_rack,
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
const FILE = 'journey-preview.html';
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

    test('a file in the start directory, registered', async () => {
        const dir = await session_dir(SESSION);
        // Self-contained: the viewer's policy blocks every request, so the page carries all it shows.
        writeFileSync(join(dir, FILE), `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>journey</title></head><body><h1>${HEADING}</h1></body></html>\n`);
        const answer = await register_artifact(SESSION, join(dir, FILE));
        assert.equal(answer.artifact.name, FILE);
    });

    test('the shelf in the canvas pane lists the file', async () => {
        const shelf = page.getByRole('region', { name: 'Generated artifacts' });
        await shelf.getByRole('button', { name: `Preview ${FILE}`, exact: true }).waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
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

    test('watch saw no console error, no failed request and no dialog', async () => {
        assert.deepEqual(watch(page).problems(), []);
    });
});
