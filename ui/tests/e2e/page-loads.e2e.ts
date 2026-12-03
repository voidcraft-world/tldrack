/**
 * Journey: the page loads. On an empty sealed rack the page answers, the rack mounts, it offers a
 * new session, and it stays clean: no console error, no failed request, no dialog.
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
import { UI_TIMEOUT_MS, known_findings_seen, open_rack, snapshot, start_rack, stop_rack, watch, type Rack } from './harness.ts';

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

    test('watch saw no console error, no failed request and no dialog', async (t) => {
        await page.waitForTimeout(QUIET_MS);
        const record = watch(page);
        for (const line of known_findings_seen(record)) t.diagnostic(line);
        assert.deepEqual(record.problems(), []);
    });
});
