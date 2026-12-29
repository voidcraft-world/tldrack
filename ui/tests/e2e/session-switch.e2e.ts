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
    close_session,
    current_rack,
    occurrences,
    eventually,
    open_rack,
    open_page,
    row_names,
    select_row,
    session_row,
    spawn_shell,
    start_rack,
    stop_rack,
    terminal_arg,
    terminal_holds,
    terminal_ready,
    type_in_terminal,
    watch,
} from './harness.ts';
import { Missed, StandIns, letter_source, open_terminal, record_terminals, type Opened } from './speed-terminal.ts';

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

    // -- the timed switch: `speed-terminal.ts` measures one, and these say what it cannot be fooled by ----------------------

    describe('timed from the press to the first key', () => {
        const [HERE, THERE] = ['journey-keys-here', 'journey-keys-there'] as const;
        const letters = letter_source();
        /** What the next terminal is held back by, in ms: its document, or its socket. */
        const held = { frame: 0, socket: 0 };
        let timed: Page;
        let stand_ins: StandIns;
        let heard: Awaited<ReturnType<typeof record_terminals>>;

        const press = (row: string, session = row, limit_ms = 10_000): Promise<Opened> =>
            open_terminal({ page: timed, heard, stand_ins, path: 'switch_return', button: session_row(timed, row).locator('.mark [role="img"]').first(), session, letters, limit_ms });
        const wait = (ms: number): Promise<void> => new Promise((done) => setTimeout(done, ms));

        before(async () => {
            for (const session of [HERE, THERE]) await spawn_shell(session);
            stand_ins = new StandIns(current_rack().root, 'python3');
            await Promise.all([HERE, THERE].map((session) => stand_ins.take(session)));
            timed = await open_rack();
            heard = await record_terminals(timed);
            await timed.routeWebSocket((url) => url.pathname === '/ws', async (socket) => {
                await wait(held.socket);
                socket.connectToServer();
            });
            await timed.route((url) => url.searchParams.has('arg'), async (route) => {
                await wait(held.frame);
                await route.continue();
            });
            await timed.reload();
            await select_row(timed, HERE);
            await terminal_ready(timed, HERE);
        });
        after(async () => {
            await timed.close();
            for (const session of [HERE, THERE]) await close_session(session);
        });

        test('its two times hold for the harness that did not take them', async () => {
            const opened = await press(THERE);
            assert.deepEqual({ lost: opened.keys.lost, wrong_pane: opened.keys.wrong_pane }, { lost: 0, wrong_pane: 0 });
            assert.ok(opened.parts.key! > 0 && opened.parts.shown! > 0 && opened.parts.reply! >= opened.parts.shown!, JSON.stringify(opened.parts));
            const frame = await terminal_ready(timed, THERE);
            await terminal_holds(frame, `stand-in ${stand_ins.pane(THERE)} `);
            await stand_ins.clear(THERE);
            await type_in_terminal(timed, frame, 'ponmlk');
            await terminal_holds(frame, 'read ponmlk');
        });

        test('what holds ttyd back is in the part it belongs to, and in no other', async () => {
            const HELD = 1_200;
            const plain = await press(HERE);
            held.frame = HELD;
            const document_held = await press(THERE).finally(() => { held.frame = 0; });
            held.socket = HELD;
            const socket_held = await press(HERE).finally(() => { held.socket = 0; });
            const more = (opened: Opened): string[] => Object.keys(plain.parts).filter((part) => opened.parts[part]! - plain.parts[part]! > HELD / 2).toSorted();
            assert.deepEqual(more(document_held), ['frame', 'key', 'reply', 'shown'], JSON.stringify([plain.parts, document_held.parts]));
            assert.deepEqual(more(socket_held).filter((part) => part !== 'accept' && part !== 'focus'), ['content', 'key', 'reply', 'shown'], JSON.stringify([plain.parts, socket_held.parts]));
            for (const { keys } of [plain, document_held, socket_held]) assert.equal(keys.wrong_pane, 0, 'the terminal that was left read a key');
        });

        test('a loaded frame whose process never came is no answer', async () => {
            held.socket = 60_000;
            await assert.rejects(press(THERE, THERE, 1_500).finally(() => { held.socket = 0; }), /there was no .*shown, replied/);
        });

        test('a shell that echoes the letters is no answer', async () => {
            await assert.rejects(press(FIRST, FIRST, 3_000), /there was no shown, replied/);
            stand_ins.send(FIRST, 'C-u'); // the letters are on its line, and no Enter ever followed
        });

        test("another session's terminal is no answer, and its keys are counted", async () => {
            await assert.rejects(press(HERE, THERE, 3_000), (error) => error instanceof Missed && error.wrong_pane > 0 && /not only pointed at/.test(error.message));
        });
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
