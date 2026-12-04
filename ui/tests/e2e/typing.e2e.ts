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

    test('typed keys reach the terminal', async () => {
        assert.ok(frame, 'no terminal: the row step failed');
        await type_in_terminal(page, frame, `echo ${NONCE}`);
    });

    test('the pane holds the nonce: the line typed and the line printed', async () => {
        // `capture_pane` gives the pane's visible ROWS, cut at its width, and a long prompt wraps the
        // typed command across two of them (a Linux runner's `user@host:/tmp/…$ ` does). Wrapping adds
        // no character, so the rows are read joined: the typed `echo <nonce>` is there, and the nonce
        // is there exactly twice, which only the line typed and the line printed together make.
        let lines: string[] = [];
        const joined = (): string => lines.map((line) => line.trimEnd()).join('');
        const count = (): number => joined().split(NONCE).length - 1;
        await eventually(
            'the nonce twice in the pane',
            async () => {
                lines = (await capture_pane(SESSION)).lines;
                return joined().includes(`echo ${NONCE}`) && count() >= 2;
            },
            { last: () => JSON.stringify(lines.filter((line) => line.trim()).slice(-6)) },
        );
        assert.equal(count(), 2, `the nonce other than twice: ${JSON.stringify(lines)}`);
    });

    test('watch saw no console error, no failed request and no dialog', async () => {
        assert.deepEqual(watch(page).problems(), []);
    });
});
