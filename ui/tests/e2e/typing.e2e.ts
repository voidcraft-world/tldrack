/**
 * Journey: typing reaches the pane. A shell's row selected, a press on the terminal inside the
 * frame, then `echo journey-<nonce>` and Enter as real key events: tmux's pane holds the nonce
 * twice, on the line typed and on the line the shell printed.
 *
 * The planted break: the rack started read-only (`"--read-only"` added to the bridge's argv in
 * `bridge/tldrack/ensure.py` `bridge_argv`, which `up` runs: ttyd without `-W` drops every key)
 * fails this at "the pane holds the nonce".
 */
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { after, before, describe, test } from 'node:test';
import type { Frame, Page } from 'playwright';
import {
    UI_TIMEOUT_MS,
    capture_pane,
    eventually,
    open_rack,
    row_names,
    select_row,
    session_row,
    spawn_shell,
    start_rack,
    stop_rack,
    occurrences,
    terminal_holds,
    terminal_ready,
    type_in_terminal,
    watch,
} from './harness.ts';

const SESSION = 'journey-typing';
/** Fresh per run, so a line from any earlier run can never pass for this one. */
const NONCE = `journey-${randomBytes(6).toString('hex')}`;

describe('typing reaches the pane', () => {
    let page: Page;
    let frame: Frame;

    before(async () => {
        await start_rack();
        await spawn_shell(SESSION);
        page = await open_rack();
        await page.locator('#app .rack-window').waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
    });
    after(async () => {
        await stop_rack();
    });

    test("select the shell's row", async () => {
        await eventually(`the row of ${SESSION}`, async () => (await row_names(page)).includes(SESSION));
        await select_row(page, SESSION);
        await session_row(page, SESSION).and(page.locator('.row--focused')).waitFor({ timeout: UI_TIMEOUT_MS });
        frame = await terminal_ready(page, SESSION);
    });

    test('hide shortcuts, reload the terminal and restore them from the gear', async () => {
        const gear = frame.getByRole('button', { name: 'Customize terminal buttons' });
        const image = frame.getByRole('button', { name: 'Attach image' });
        const jump = frame.getByRole('button', { name: 'Jump to the top of the conversation' });
        await gear.click();
        await frame.getByRole('switch', { name: 'Image' }).click();
        assert.equal(await image.isVisible(), false);
        assert.equal(await jump.isVisible(), true);
        await page.keyboard.press('Escape');
        assert.equal(await gear.getAttribute('aria-expanded'), 'false');
        await frame.evaluate(() => location.reload());
        frame = await terminal_ready(page, SESSION);
        await gear.click();
        assert.equal(await frame.getByRole('switch', { name: 'Image' }).isChecked(), false);
        await frame.getByRole('button', { name: 'Hide all' }).click();
        assert.equal(await jump.isVisible(), false);
        await gear.click();
        await gear.click();
        await frame.getByRole('button', { name: 'Show all' }).click();
        assert.equal(await image.isVisible(), true);
        assert.equal(await jump.isVisible(), true);
        await frame.getByRole('button', { name: 'Close button settings' }).click();
    });

    test('typed keys reach the terminal', async () => {
        assert.ok(frame, 'no terminal: the row step failed');
        await type_in_terminal(page, frame, `echo ${NONCE}`);
    });

    test('the pane holds the nonce: the line typed and the line printed', async () => {
        // Read through `unwrapped`: a long prompt wraps the typed line (`harness.ts` owns why).
        let rows: string[] = [];
        await eventually(
            'the nonce twice in the pane',
            async () => {
                rows = (await capture_pane(SESSION)).lines;
                return occurrences(rows, `echo ${NONCE}`) === 1 && occurrences(rows, NONCE) >= 2;
            },
            { last: () => JSON.stringify(rows.filter((row) => row.trim()).slice(-6)) },
        );
        // Twice and no more: the line typed holds it once, the line printed once.
        assert.equal(occurrences(rows, NONCE), 2, `the nonce other than twice: ${JSON.stringify(rows)}`);
    });

    test('the terminal in the frame shows the same two lines', async () => {
        assert.ok(frame, 'no terminal: the row step failed');
        const rows = await terminal_holds(frame, NONCE, 2);
        assert.equal(occurrences(rows, `echo ${NONCE}`), 1, `the typed line is not in the terminal: ${JSON.stringify(rows)}`);
    });

    test('watch saw no console error, no failed request and no dialog', async () => {
        assert.deepEqual(watch(page).problems(), []);
    });
});
