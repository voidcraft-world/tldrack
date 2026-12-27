/**
 * Journey: the page loads. On an empty sealed rack the page answers, the rack mounts, it offers a
 * new session, and it stays clean: no console error, no failed request, no dialog. The PLAYBOOKS page is off on a new
 * rack: it says so, and the rack draws no button for it until its switch is on. The findings page draws a tab for each
 * section that is on, its address opens one, and a tab asks the bridge only while it is shown.
 *
 * The planted break: `throw` at the top of `mount_rack_window` in `src/agent-rack/mount.ts` fails
 * this at "the rack mounts" and leaves a screenshot under `ui/output/e2e/`.
 *
 * `+ NEW` here is the rack's create button. The sealed rack has one launch profile, so the button
 * reads `+ <start directory>` and opens a LAUNCH row of profile chips; the literal `+ NEW` chip is
 * what a bridge with no profiles shows (`AgentRackComponent.vue` `launch_chips`).
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { FINDINGS_PAGE, PLAYBOOKS_PAGE, SETTINGS_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, open_page, open_rack, set_feature, snapshot, start_rack, stop_rack, watch, type Rack } from './harness.ts';

/** How long the mounted page must stay clean: past one tick of the rack's slowest steady poll
 *  (3 s, the devices section), so a poll that errors is seen. */
const QUIET_MS = 5_000;

describe('the page loads', () => {
    let rack: Rack;
    let page: Page;

    before(async () => {
        rack = await start_rack();
    });
    after(async () => {
        await stop_rack();
    });

    test(`the page answers on the status port`, async () => {
        const response = await fetch(rack.url);
        assert.equal(response.status, 200);
        assert.match(response.headers.get('content-type') ?? '', /^text\/html/);
        const html = await response.text();
        // The built page, not the bridge's "the page is not built" answer (bridge ui_static.py).
        assert.match(html, /<div id="app"><\/div>/);
        assert.match(html, /<script type="module"[^>]* src="\.\/assets\/[^"]+\.js"/);
        page = await open_rack();
    });

    test('the rack mounts', async () => {
        await page
            .locator('#app .rack-window')
            .waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS })
            .catch((error: Error) => {
                // A mount that throws leaves `#app` empty; say what the page threw, not only that it timed out.
                throw new Error(`the rack did not mount: ${[error.message.split('\n')[0], ...watch(page).console_errors].join('\n  ')}`);
            });
        await page.getByText('No tmux sessions').waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
    });

    test('an empty rack offers + NEW', async () => {
        assert.deepEqual((await snapshot()).sessions, []);
        const create = page.getByRole('button', { name: /^New session in / });
        await create.waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        assert.ok(await create.isEnabled(), 'the create button is disabled');
        // Opening the LAUNCH row starts nothing: a session starts only when a chip is pressed.
        await create.click();
        const shell = page.locator('.rack__chip', { hasText: 'SHELL' });
        await shell.waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        assert.ok(await shell.isEnabled(), 'the SHELL chip is not launchable');
        assert.deepEqual((await snapshot()).sessions, [], 'opening the LAUNCH row started a session');
    });

    test('PLAYBOOKS is off until its switch is on, then stands beside PLANS and opens an empty page', async () => {
        const controls = page.getByRole('group', { name: 'View controls' });
        await controls.getByRole('button', { name: 'PLANS' }).waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        const names = async (): Promise<string[]> => (await controls.getByRole('button').allInnerTexts()).map((name) => name.trim().toUpperCase());
        const off = await open_page(PLAYBOOKS_PAGE);
        await off.getByText('Playbooks are off.').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await off.getByRole('link', { name: 'Settings → Features' }).getAttribute('href'), `${rack.url}${SETTINGS_PAGE}#features`);
        assert.ok(!(await names()).includes('PLAYBOOKS'), 'the button is drawn with the switch off');

        await set_feature('playbooks', true);
        // Both pages read the switch again when the operator comes back to them.
        for (const open of [page, off]) await open.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
        await off.getByText('No playbooks yet.').waitFor({ timeout: UI_TIMEOUT_MS });
        const button = controls.getByRole('button', { name: 'PLAYBOOKS' });
        await button.waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        const drawn = await names();
        assert.equal(drawn[drawn.indexOf('PLANS') + 1], 'PLAYBOOKS');
        const [opened] = await Promise.all([page.waitForEvent('popup'), button.click()]);
        await opened.getByText('No playbooks yet.').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(opened.url(), `${rack.url}${PLAYBOOKS_PAGE}`);
        assert.deepEqual(watch(off).problems(), []);
        await opened.close();
        await off.close();
    });

    test('the findings page has a tab for each section that is on, and a hash opens one', async () => {
        const findings = await open_page(`${FINDINGS_PAGE}#lessons`);
        const names = async (): Promise<string[]> => (await findings.getByRole('tab').allInnerTexts()).map((name) => name.trim());
        const section = (name: string) => findings.getByRole('tabpanel', { name, exact: true }).waitFor({ timeout: UI_TIMEOUT_MS });
        const come_back = () => findings.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
        await findings.getByText('LESSONS is off.').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual(await names(), []);

        await set_feature('shared_memory', true);
        await come_back();
        await findings.getByRole('tab', { name: 'MEMORY' }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual(await names(), ['FINDINGS', 'MEMORY']);

        for (const key of ['lead_lessons', 'adversarial_review', 'script_runner']) await set_feature(key, true);
        await come_back();
        await section('LESSONS');
        assert.deepEqual(await names(), ['FINDINGS', 'LESSONS', 'REVIEWS', 'MEMORY', 'TRIAL', 'SCRIPT RUNS']);
        // Each is the rack's own section, open without a press. TRIAL is not here: a new rack has no ledger, and says so with a 503.
        const asked: string[] = [];
        findings.on('request', (request) => asked.push(new URL(request.url()).pathname));
        for (const [tab, words] of [
            ['LESSONS', 'No finished run waits to be read.'],
            ['REVIEWS', 'None yet. Start one with REVIEW on a finished session’s row in the rack.'],
            ['MEMORY', 'No observations yet. ALL shows every key.'],
        ] as const) {
            await findings.getByRole('tab', { name: tab }).click();
            await findings.getByText(words).waitFor({ timeout: UI_TIMEOUT_MS });
        }
        assert.deepEqual(asked.filter((path) => path.startsWith('/script-runs') || path.startsWith('/ledger')), [], 'a tab that is not shown asks nothing');
        await findings.getByRole('tab', { name: 'SCRIPT RUNS' }).click();
        await findings.getByText('No script has run since the bridge started.').waitFor({ timeout: UI_TIMEOUT_MS });
        await section('SCRIPT RUNS');
        assert.equal(new URL(findings.url()).hash, '#script-runs');
        assert.deepEqual(watch(findings).problems(), []);
        await findings.close();
        for (const key of ['shared_memory', 'lead_lessons', 'adversarial_review', 'script_runner']) await set_feature(key, false);
    });

    test('watch saw no console error, no failed request and no dialog', async () => {
        await page.waitForTimeout(QUIET_MS);
        assert.deepEqual(watch(page).problems(), []);
    });
});
