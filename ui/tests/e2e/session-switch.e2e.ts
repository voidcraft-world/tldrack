/**
 * Journey: a session switch. Two shells, each with its own marker printed. Select the second row:
 * the terminal frame's address names it and its terminal shows the second marker, not the first.
 * Select the first: the same, the other way round. Through both switches `watch` saw no dialog:
 * the browser never asked "Leave site?".
 *
 * TWO WAYS TO A SESSION (`multi-terminal-layout.ts` `terminal_src`). Here ttyd's page is switched where it stands; a page
 * that never said it can be, as an older bridge's never does, is loaded again. The timed half runs both.
 *
 * WHY THE MARKERS ARE TYPED. Chrome raises "Leave site?" only for a page the user has pressed or
 * typed into. Printed any other way, the markers would leave ttyd's page untouched, and the
 * no-dialog check would pass with the leave alert on. Typed, every load navigates away from a
 * page that has had the keyboard, which is the operator's case.
 *
 * The planted break is adding allow-modals to TTYD_FRAME_SANDBOX in
 * `src/engine/terminal/multi-terminal-layout.ts`. The reload raises beforeunload.
 */
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { after, before, describe, test } from 'node:test';
import type { Frame, Page } from 'playwright';
import { terminal_arg_of } from '../../src/engine/terminal/multi-terminal-layout.ts';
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
import { record_pages } from './speed-browser.ts';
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

    test('a switch and back keep the one page, its one socket and its size', async () => {
        const documents: string[] = [];
        const sockets: { isClosed(): boolean }[] = [];
        const on_request = (request: { isNavigationRequest(): boolean; url(): string }): void => { if (request.isNavigationRequest() && terminal_arg_of(request.url()) !== null) documents.push(request.url()); };
        const on_socket = (socket: { isClosed(): boolean }): void => void sockets.push(socket);
        await switch_to(SECOND);
        page.on('request', on_request).on('websocket', on_socket);
        const size = page.viewportSize()!;
        try {
            for (const session of [FIRST, SECOND, FIRST]) await switch_to(session);
            assert.deepEqual(documents, []);
            assert.equal(sockets.length, 3);
            await eventually('one socket is open', async () => sockets.filter((socket) => !socket.isClosed()).length === 1);
            // The window changes while there is no socket to say it on: the next one opens at the new size.
            await select_row(page, SECOND);
            await page.setViewportSize({ width: size.width - 200, height: size.height - 100 });
            const frame = await terminal_ready(page, SECOND);
            await type_in_terminal(page, frame, 'echo "is $(tput cols) wide"');
            const wide = await frame.evaluate(() => (window as unknown as { term: { cols: number } }).term.cols);
            await terminal_holds(frame, `is ${wide} wide`);
        } finally {
            page.off('request', on_request).off('websocket', on_socket);
            await page.setViewportSize(size);
        }
    });

    test('a speed run times each session on the page that stays, not the one before it', async () => {
        for (const session of [FIRST, SECOND]) await type_in_terminal(page, await select_and_wait(session), `echo pane-${session}`);
        const context = await page.context().browser()!.newContext();
        try {
            await record_pages(context, { rows: 2, plans: 0 });
            const timed = await context.newPage();
            await timed.goto(current_rack().url);
            let before = 0;
            for (const session of [FIRST, SECOND, FIRST]) {
                await select_row(timed, session);
                const frame = await terminal_ready(timed, session);
                const shown = async (of: string) => (await frame.evaluate((one) => window.__speed!.terminal(one), of)) ?? 0;
                await eventually(`${session} is timed`, async () => (await shown(session)) > before);
                before = await shown(session);
                assert.equal(await shown(session === FIRST ? SECOND : FIRST), 0);
            }
        } finally {
            await context.close();
        }
    });

    test('a scroll event right after the wipe leaves the terminal a row to draw from', async () => {
        await switch_to(SECOND);
        const frame = await terminal_ready(page, SECOND);
        // Heard after the page's own listener: xterm is reset, and the height of its rows is 0 until the next frame.
        await frame.evaluate(() => window.addEventListener('message', ({ data }) => {
            if (data?.type !== 'tldrack-terminal-switch') return;
            const viewport = document.querySelector('.xterm-viewport')!;
            for (let once = 0; once < 2; once += 1) viewport.dispatchEvent(new Event('scroll')); // xterm may skip one, never two
            const { term } = window as unknown as { term: { buffer: { active: { viewportY: number } } } };
            (window as unknown as { row: string }).row = String(term.buffer.active.viewportY);
        }, { once: true }));
        await switch_to(FIRST);
        assert.equal(await frame.evaluate(() => (window as unknown as { row: string }).row), '0');
    });

    test('a copy after a switch reaches the clipboard', async () => {
        await switch_to(FIRST);
        const frame = await terminal_ready(page, FIRST);
        const copied = await frame.evaluate(async () => {
            let text = '';
            Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (what: string) => { text = what; } } });
            const { term } = window as unknown as { term: { write(what: string, done: () => void): void } };
            await new Promise<void>((done) => term.write(`\x1b]52;c;${btoa('copied here')}\x07`, done));
            delete (navigator as unknown as { clipboard?: unknown }).clipboard;
            return text;
        });
        assert.equal(copied, 'copied here');
    });

    test('a rename asked for while the terminal loads keeps its box', async () => {
        await switch_to(FIRST);
        await session_row(page, SECOND).locator('.row__name').dblclick({ timeout: UI_TIMEOUT_MS });
        const box = page.locator('.rack__list input.row__rename'); // it stands in place of the name that `session_row` looks for
        await box.waitFor({ timeout: UI_TIMEOUT_MS });
        await page.keyboard.type('half-a-name');
        // Longer than the terminal takes to grab the keyboard, on a switch or a load.
        await new Promise((done) => setTimeout(done, 1_500));
        assert.equal(await box.inputValue(), 'half-a-name');
        assert.ok(await box.evaluate((input) => input === document.activeElement));
        await page.keyboard.press('Escape');
        await box.waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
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

        /** With `loads`, the page never hears that a terminal can be switched: each press loads ttyd's page again. */
        const turn = async (loads: boolean): Promise<void> => {
            await timed.evaluate((on) => sessionStorage.setItem('loads', on ? 'yes' : ''), loads);
            await timed.reload();
            await select_row(timed, HERE);
            await terminal_ready(timed, HERE);
        };

        const press = (row: string, session = row, limit_ms = 10_000): Promise<Opened> =>
            open_terminal({ page: timed, heard, stand_ins, path: 'switch_return', button: session_row(timed, row).locator('.mark [role="img"]').first(), session, letters, limit_ms });
        /** Does not keep the process: a test gives up on a socket that is held for a minute, and the journey must not sit that minute out. */
        const wait = (ms: number): Promise<void> => new Promise((done) => { setTimeout(done, ms).unref(); });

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
            await timed.addInitScript(() => {
                if (window !== window.top) return;
                window.addEventListener('message', (event) => {
                    if (event.data?.type === 'tldrack-terminal-attached' && sessionStorage.getItem('loads')) event.stopImmediatePropagation();
                }, true);
            });
            await turn(false);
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

        test('keys typed before the session answers are read by it, in order, and by no other', async () => {
            held.socket = 1_200;
            const opened = await press(HERE).finally(() => { held.socket = 0; });
            assert.deepEqual({ lost: opened.keys.lost, wrong_pane: opened.keys.wrong_pane }, { lost: 0, wrong_pane: 0 });
            // Only the ones before the press reached the terminal are gone, of about sixty.
            assert.ok(opened.keys.early < 15 && opened.keys.sent > 40, JSON.stringify(opened.keys));
        });

        test('presses faster than a terminal opens end at the last one, and no key of the first gets there', async () => {
            await Promise.all([HERE, THERE].map((session) => stand_ins.clear(session)));
            const read = (session: string): string => stand_ins.log(stand_ins.pane(session)).flatMap(({ kind, letters: came }) => (kind === 'cleared' ? ['|'] : kind === 'read' ? [came!] : [])).join('').split('|').at(-1)!;
            await terminal_ready(timed, HERE);
            held.socket = 600;
            try {
                await select_row(timed, THERE);
                await eventually('the terminal has the keyboard', () => timed.evaluate(() => document.activeElement?.matches('.rack-window__term') === true));
                await timed.keyboard.type('aaaa');
                await select_row(timed, HERE);
                await eventually('the terminal has the keyboard again', () => timed.evaluate(() => document.activeElement?.matches('.rack-window__term') === true));
                await timed.keyboard.type('bbbb');
            } finally {
                held.socket = 0;
            }
            const frame = await terminal_ready(timed, HERE);
            await terminal_holds(frame, `stand-in ${stand_ins.pane(HERE)} `);
            await eventually('the keys of the last press were read', async () => read(HERE).length >= 4);
            assert.deepEqual([read(HERE), read(THERE)], ['bbbb', '']);
        });

        test('nothing a session set in the terminal is there for the next one', async () => {
            await select_row(timed, THERE);
            const frame = await terminal_ready(timed, THERE);
            const state = () => frame.evaluate(() => {
                const { term } = window as unknown as { term: any };
                return {
                    cursor: [term.options.cursorStyle, term.options.cursorBlink, term._core._themeService.colors.cursor.css],
                    modes: [term.modes.mouseTrackingMode, term.modes.bracketedPasteMode, term.modes.applicationCursorKeysMode, term.modes.sendFocusMode],
                    buffer: [term.buffer.active.type, term.buffer.active.baseY], selected: term.getSelection(),
                };
            });
            const own = await state();
            await frame.evaluate(() => new Promise<void>((done) => {
                const { term } = window as unknown as { term: any };
                term.write(`\x1b[?1049l${'line\r\n'.repeat(200)}\x1b[5 q\x1b]12;#ff0000\x07\x1b[?1003h\x1b[?2004h\x1b[?1h\x1b[?1004h`, () => { term.selectAll(); done(); });
            }));
            const left = await state();
            assert.deepEqual([left.cursor[0], left.modes, left.selected.length > 0], ['bar', ['any', true, true, true], true]);
            assert.ok(left.cursor[2] !== own.cursor[2] && (left.buffer[1] as number) > 0);
            held.socket = 1_200; // so that what is read is the wipe, before the next session says anything
            try {
                await select_row(timed, HERE);
                await eventually('the terminal is wiped', async () => {
                    const now = await state();
                    return JSON.stringify(now) === JSON.stringify({ cursor: own.cursor, modes: ['none', false, false, false], buffer: ['normal', 0], selected: '' });
                });
            } finally {
                held.socket = 0;
            }
            await terminal_ready(timed, HERE);
        });

        test('what holds ttyd back is in the part it belongs to, and in no other', async () => {
            const HELD = 1_200;
            await turn(true);
            await press(THERE);
            const plain = await press(HERE);
            held.frame = HELD;
            const document_held = await press(THERE).finally(() => { held.frame = 0; });
            held.socket = HELD;
            const socket_held = await press(HERE).finally(() => { held.socket = 0; });
            const more = (opened: Opened): string[] => Object.keys(plain.parts).filter((part) => opened.parts[part]! - plain.parts[part]! > HELD / 2).toSorted();
            assert.deepEqual(more(document_held), ['frame', 'key', 'reply', 'shown'], JSON.stringify([plain.parts, document_held.parts]));
            assert.deepEqual(more(socket_held).filter((part) => part !== 'accept' && part !== 'focus'), ['content', 'key', 'reply', 'shown'], JSON.stringify([plain.parts, socket_held.parts]));
            for (const { keys } of [plain, document_held, socket_held]) assert.equal(keys.wrong_pane, 0, 'the terminal that was left read a key');
            await turn(false);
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
        // Nor did any address that named it, on the way there, start a new shell under its name.
        const { sessions } = (await (await page.context().request.get(`${current_rack().url}snapshot`)).json()) as { sessions: { session: string; live?: boolean }[] };
        assert.ok(!sessions.some(({ session, live }) => session === SECOND && live !== false));
    });

    test('no dialog: the browser never asked "Leave site?"', async () => {
        assert.deepEqual(watch(page).dialogs, []);
    });

    test('watch saw no console error and no failed request', async () => {
        assert.deepEqual(watch(page).problems(), []);
    });
});
