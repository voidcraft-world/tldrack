/**
 * Journey: a session switch. Two shells, each with its own marker printed. Select the second row:
 * the terminal frame's address names it and its terminal shows the second marker, not the first.
 * Select the first: the same, the other way round. Through both switches `watch` saw no dialog:
 * the browser never asked "Leave site?".
 *
 * WHY THE MARKERS ARE TYPED. Chrome raises "Leave site?" only for a page the user has pressed or
 * typed into. Printed any other way, the markers would leave ttyd's page untouched, and the
 * no-dialog check would pass with the leave alert on. Typed, every switch navigates away from a
 * page that has had the keyboard, which is the operator's case.
 *
 * The planted break is adding allow-modals to TTYD_FRAME_SANDBOX in
 * `src/engine/terminal/multi-terminal-layout.ts`. The reload raises beforeunload.
 */
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { after, before, describe, test } from 'node:test';
import type { Frame, Page } from 'playwright';
import {
    UI_TIMEOUT_MS,
    arg_session,
    current_rack,
    occurrences,
    eventually,
    open_rack,
    open_page,
    row_names,
    select_row,
    spawn_shell,
    start_rack,
    stop_rack,
    terminal_arg,
    terminal_holds,
    terminal_ready,
    type_in_terminal,
    watch,
} from './harness.ts';

const FIRST = 'journey-first';
const SECOND = 'journey-second';
/** Fresh per run and per session, so neither terminal can show the other's, or an old run's. */
const MARKERS: Record<string, string> = {
    [FIRST]: `marker-first-${randomBytes(4).toString('hex')}`,
    [SECOND]: `marker-second-${randomBytes(4).toString('hex')}`,
};

describe('a session switch', () => {
    let page: Page;

    /** Select `session`'s row and wait for its terminal to be ready. A "Leave site?" fails this at
     *  once and by name: dismissed (`watch` dismisses every dialog), it cancels the navigation, so
     *  the frame would otherwise only read as stuck on the other session. */
    async function select_and_wait(session: string): Promise<Frame> {
        const before = watch(page).dialogs.length;
        let stop = false;
        const dialog = (async (): Promise<never> => {
            while (!stop) {
                const raised = watch(page).dialogs.slice(before);
                if (raised.length) throw new Error(`no dialog: the browser asked on the switch to ${session}: ${raised.join('; ')}`);
                await new Promise((done) => setTimeout(done, 100));
            }
            return new Promise<never>(() => undefined);
        })();
        try {
            await select_row(page, session);
            return await Promise.race([terminal_ready(page, session), dialog]);
        } finally {
            stop = true;
        }
    }

    /** A switch: the frame's address names `session`, and its terminal shows its marker and never
     *  the other session's. */
    async function switch_to(session: string): Promise<void> {
        const other = session === FIRST ? SECOND : FIRST;
        const frame = await select_and_wait(session);
        assert.equal(arg_session(await terminal_arg(page)), session, "the frame's address names another session");
        // The line typed and the line printed, read through `unwrapped`: a wrap must not hide a marker
        // that is there, nor half of one that should not be (`harness.ts` owns why).
        const rows = await terminal_holds(frame, MARKERS[session]!, 2);
        assert.equal(occurrences(rows, MARKERS[other]!), 0, `${session}'s terminal shows ${other}'s marker: ${JSON.stringify(rows)}`);
    }

    before(async () => {
        await start_rack();
        await spawn_shell(FIRST);
        await spawn_shell(SECOND);
        page = await open_rack();
        await page.locator('#app .rack-window').waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        await eventually('both rows in the rack', async () => {
            const names = await row_names(page);
            return names.includes(FIRST) && names.includes(SECOND);
        });
    });
    after(async () => {
        await stop_rack();
    });

    test('each shell prints its own marker, typed', async () => {
        // The second first, so the frame is on the first when the switches begin.
        for (const session of [SECOND, FIRST]) {
            const frame = await select_and_wait(session);
            await type_in_terminal(page, frame, `echo ${MARKERS[session]}`);
            await terminal_holds(frame, MARKERS[session]!, 2);
        }
    });

    test('reload while ttyd is still waiting for its preferences', async () => {
        const other = await page.context().newPage();
        const seen = watch(other);
        try {
            // ttyd installs its leave handler when it sends the handshake. Hold back the reply
            // that turns it off, then give the frame user activation so Chrome can ask.
            let sent = false;
            await other.routeWebSocket(url => url.pathname === '/ws', socket => {
                if (sent) socket.connectToServer();
                else socket.onMessage(() => { sent = true; });
            });
            await other.goto(current_rack().url);
            await eventually('ttyd sent its handshake', async () => sent);
            await other.frameLocator('iframe.rack-window__term').locator('.xterm-screen').click({ timeout: UI_TIMEOUT_MS });
            await Promise.race([
                other.waitForEvent('dialog').then(dialog => assert.fail(dialog.type())),
                other.reload({ timeout: UI_TIMEOUT_MS }),
            ]);
            await terminal_ready(other, FIRST);
            assert.deepEqual(seen.problems(), []);
        } finally {
            await other.close();
        }
    });

    test('Terminal FX follows settings across tabs without navigating the terminal', async () => {
        const shell = await terminal_ready(page, FIRST);
        const settings = await open_page('settings.html#terminal-fx');
        let navigations = 0;
        const count = (frame: Frame) => {
            if (frame === shell) navigations++;
        };
        page.on('framenavigated', count);
        try {
            await settings.getByRole('button', { name: 'Precision', exact: true }).click();
            await page.bringToFront();
            await page.locator('.terminal-fx').waitFor();
            await shell.locator('.xterm-screen').hover();
            await page.locator('.fx-focus').waitFor();
            await type_in_terminal(page, shell, 'echo fx-verified');
            await terminal_holds(shell, 'fx-verified', 2);
            await page.locator('.fx-heat[style*="top"]').waitFor();
            await settings.getByRole('button', { name: 'Cyberdeck', exact: true }).click();
            await page.locator('.terminal-fx canvas').waitFor();
            await settings.getByRole('button', { name: 'Native', exact: true }).click();
            await page.locator('.terminal-fx').waitFor({ state: 'detached' });
            assert.equal(navigations, 0);
            assert.deepEqual(watch(settings).problems(), []);
        } finally {
            page.off('framenavigated', count);
            await settings.close();
        }
    });

    test('select the second row: its address, its marker', async () => {
        await switch_to(SECOND);
    });

    test('select the first row: its address, its marker', async () => {
        await switch_to(FIRST);
    });

    test('a fresh tab resumes the last session and a reload keeps its own selection', async () => {
        await switch_to(SECOND);
        const other = await open_rack();
        try {
            await terminal_ready(other, SECOND);
            assert.equal(await terminal_arg(other), `attach:${SECOND}`);
            await select_row(other, FIRST);
            await terminal_ready(other, FIRST);
            await page.bringToFront();
            await page.reload();
            await terminal_ready(page, SECOND);
            assert.equal(await terminal_arg(page), `attach:${SECOND}`);
            assert.deepEqual(watch(other).problems(), []);
        } finally {
            await other.close();
        }
    });

    test('an interrupted snapshot keeps the selection for reconnect', async () => {
        await switch_to(SECOND);
        // No body to read, so the ingestor reports the bridge as unreachable.
        await page.route('**/snapshot', route => route.fulfill({ status: 204 }));
        try {
            await eventually('no terminal while disconnected', async () => await terminal_arg(page) === null);
        } finally {
            await page.unroute('**/snapshot');
        }
        await terminal_ready(page, SECOND);
        assert.equal(await terminal_arg(page), `attach:${SECOND}`);
    });

    test('a missing session falls back to a live one on reopen', async () => {
        await switch_to(SECOND);
        assert.deepEqual(watch(page).problems(), []);
        const request = page.context().request;
        await page.close();
        const result = await request.post(`${current_rack().url}kill-session?session=${SECOND}`);
        assert.ok(result.ok(), await result.text());
        page = await open_rack();
        await terminal_ready(page, FIRST);
        assert.ok(!(await row_names(page)).includes(SECOND));
    });

    test('no dialog: the browser never asked "Leave site?"', async () => {
        assert.deepEqual(watch(page).dialogs, []);
    });

    test('watch saw no console error and no failed request', async () => {
        assert.deepEqual(watch(page).problems(), []);
    });
});
