/**
 * Journey: typing reaches the pane. A shell's row selected, a press on the terminal inside the
 * frame, then `echo journey-<nonce>` and Enter as real key events: tmux's pane holds the nonce
 * twice, on the line typed and on the line the shell printed.
 *
 * The planted break: the rack started read-only (`"--read-only"` added to the bridge's argv in
 * `bridge/tldrack/ensure.py` `bridge_argv`, which `up` runs: ttyd without `-W` drops every key)
 * fails this at "the pane holds the nonce".
 *
 * Then the same while another session's hooks come in a burst that changes nothing: the rack leaves most of those out (`repeat-gate.ts`
 * `is_repeat`), and the typed line, a press in the middle and the last state still land. The planted break: `is_repeat` that is never true
 * fails this at "the pushes that were drawn".
 *
 * Then a name typed into its row while the other row changes for real: a row is drawn by itself (`RackRowScope.vue`), so the box, its
 * caret and its text stay. The planted break: `:key="entry"` on the rows, which builds a row again for each change of it, fails this at
 * "the other row never changed".
 *
 * Then how the browser speed case times a key (`speed-browser.ts`): one key of six meets a task of a known length, and the trace
 * gives that task to that key's own wait. A key that arrives while the thread is held waits from its arrival. The planted break:
 * `performance.now()` for `event.timeStamp` where the case's `press` times a key fails this at "the wait before the handler".
 */
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { after, before, describe, test } from 'node:test';
import type { Frame, Page } from 'playwright';
import {
    UI_TIMEOUT_MS,
    bridge_json,
    capture_pane,
    eventually,
    arg_session,
    open_rack,
    row_names,
    select_row,
    session_row,
    spawn_shell,
    start_rack,
    stop_rack,
    occurrences,
    session_dir,
    terminal_arg,
    terminal_holds,
    terminal_ready,
    type_in_terminal,
    watch,
} from './harness.ts';
import { check_scene, open_context, record_trace, type_to_echo } from './speed-browser.ts';

const SESSION = 'journey-typing';
/** The session whose hooks come while the other one is typed in. */
const BUSY = 'journey-busy';
const HOOKS = 40;
/** Fresh per run, so a line from any earlier run can never pass for this one. */
const NONCE = `journey-${randomBytes(6).toString('hex')}`;

/** How long the known task holds the terminal's thread, and the pause between two keys: far past the task, so no other key meets it. */
const STALL_MS = 150;
const KEY_MS = 600;

/** What the busy session's agent reports. */
async function hooks_of_busy(): Promise<(event: string) => Promise<unknown>> {
    const cwd = await session_dir(BUSY);
    return (event) =>
        bridge_json(`/hook?${new URLSearchParams({ session: BUSY, event })}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: BUSY, cwd, tool_name: 'Read', tool_input: { file_path: `${cwd}/notes.txt` } }),
        });
}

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

    test('a burst of hooks that change nothing is mostly not drawn, and typing, a press and the last state land', async () => {
        await spawn_shell(BUSY);
        await eventually(`the row of ${BUSY}`, async () => (await row_names(page)).includes(BUSY));
        const hook = await hooks_of_busy();
        const mark = session_row(page, BUSY).locator('.mark [role="img"]').first();
        const idle = await mark.getAttribute('aria-label');
        await hook('PreToolUse');
        await eventually('the row reads as at work', async () => (await mark.getAttribute('aria-label')) !== idle);
        const busy = await mark.getAttribute('aria-label');

        // The page titles itself once for each payload it draws. The pushes are counted on a stream of the test's own.
        await page.evaluate(() => {
            const counted = window as unknown as { __burst: { drawn: number; pushed: number; stream: EventSource } };
            const title = Object.getOwnPropertyDescriptor(Document.prototype, 'title')!;
            counted.__burst = { drawn: 0, pushed: 0, stream: new EventSource('/events') };
            counted.__burst.stream.addEventListener('snapshot', () => (counted.__burst.pushed += 1));
            Object.defineProperty(document, 'title', {
                configurable: true,
                get: () => title.get!.call(document) as string,
                set: (text: string) => { counted.__burst.drawn += 1; title.set!.call(document, text); },
            });
        });
        const burst = async (): Promise<void> => {
            for (let sent = 0; sent < HOOKS; sent += 1) {
                await hook('PreToolUse');
                await new Promise((done) => setTimeout(done, 60));
            }
        };
        const nonce = `${NONCE}-burst`;
        await Promise.all([burst(), type_in_terminal(page, frame, `echo ${nonce}`)]);
        const { drawn, pushed } = await page.evaluate(() => {
            const { __burst } = window as unknown as { __burst: { drawn: number; pushed: number; stream: EventSource } };
            __burst.stream.close();
            return { drawn: __burst.drawn, pushed: __burst.pushed };
        });
        await terminal_holds(frame, nonce, 2);
        assert.ok(pushed >= 10, `only ${pushed} pushes: the burst was none`);
        assert.ok(drawn <= pushed / 2, `the pushes that were drawn: ${drawn} of ${pushed}`);
        assert.equal(await mark.getAttribute('aria-label'), busy);

        // A press in the middle of one lands on the row that was pressed.
        await Promise.all([burst(), select_row(page, BUSY)]);
        await session_row(page, BUSY).and(page.locator('.row--focused')).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(arg_session(await terminal_arg(page)), BUSY);
        await hook('Stop');
        await eventually('the row reads as finished', async () => (await mark.getAttribute('aria-label')) !== busy);
        await select_row(page, SESSION);
        frame = await terminal_ready(page, SESSION);
    });

    test('a name typed while another row changes keeps its box, its caret and every letter, and the other row is right', async () => {
        const hook = await hooks_of_busy();
        const mark = session_row(page, BUSY).locator('.mark [role="img"]').first();
        const box = page.locator('.rack__list input.row__rename'); // it stands in place of the name that `session_row` looks for
        const own_row = await session_row(page, SESSION).elementHandle();
        await session_row(page, SESSION).locator('.row__name').click();
        await box.waitFor({ timeout: UI_TIMEOUT_MS });
        const opened = await box.elementHandle();
        await mark.evaluate((node) => {
            const seen = window as unknown as { __marks: number };
            seen.__marks = 0;
            new MutationObserver(() => (seen.__marks += 1)).observe(node, { attributes: true, attributeFilter: ['aria-label'] });
        });
        const changes = async (): Promise<void> => {
            for (const event of ['PreToolUse', 'Stop', 'UserPromptSubmit', 'Stop', 'PreToolUse']) {
                await hook(event);
                await new Promise((done) => setTimeout(done, 250));
            }
        };
        await Promise.all([changes(), box.pressSequentially('half-typed-name', { delay: 80 })]);
        assert.equal(await box.inputValue(), 'half-typed-name');
        assert.ok(await opened!.evaluate((node) => node.isConnected && document.activeElement === node), 'the box is another one, or lost the focus');
        assert.ok(await own_row!.evaluate((node) => node.isConnected), 'the row was built again');
        assert.ok((await page.evaluate(() => (window as unknown as { __marks: number }).__marks)) > 0, 'the other row never changed');
        await page.keyboard.press('Escape');
        await box.waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await eventually('the other row reads as at work', async () => (await mark.getAttribute('aria-label'))?.startsWith('working') === true);
    });

    test('a long task under one key is in that key\'s wait, from its press to its painted character, and in no other', async () => {
        // A context of its own: the journeys' records a snapshot before each key, which waits for the held thread, and so would the key.
        const browser = page.context().browser()!;
        // The 3D view is off, as in the rest of this journey: a runner draws it on the thread that is timed.
        const context = await open_context(browser, page.url(), 'flat', { rows: 1, plans: 0 });
        const recorded = await context.newPage();
        watch(recorded);
        await recorded.goto(page.url());
        await eventually(`the row of ${SESSION}`, async () => (await row_names(recorded)).includes(SESSION));
        await select_row(recorded, SESSION);
        const terminal = await terminal_ready(recorded, SESSION);
        await check_scene(recorded, 'flat');
        // A short prompt, so that no typed line wraps.
        await type_in_terminal(recorded, terminal, "PS1='> '; clear; echo short");
        await terminal_holds(terminal, 'short');
        // At the document, after the case's own listener at the window: the press is timed, and then the thread is held.
        await terminal.evaluate(([key, held]) => {
            document.addEventListener('keydown', function known_stall(event) {
                if (event.key !== key) return;
                const until = performance.now() + Number(held);
                while (performance.now() < until);
            }, { capture: true });
        }, ['c', STALL_MS] as const);
        let typed: Awaited<ReturnType<typeof type_to_echo>> = [];
        const { journeys, unpaired } = await record_trace(browser, async () => {
            typed = await type_to_echo(recorded, terminal, 'key', 'abcdef', KEY_MS);
        });
        assert.ok(typed.every(Boolean), `a key was never drawn: ${JSON.stringify(typed)}`);
        assert.deepEqual(unpaired, []);
        assert.deepEqual(journeys.map(({ id }) => id), ['key-1', 'key-2', 'key-3', 'key-4', 'key-5', 'key-6']);
        const stalled = journeys.filter(({ long_tasks }) => long_tasks.some(({ mostly }) => mostly?.startsWith('known_stall')));
        assert.deepEqual(stalled.map(({ id }) => id), ['key-3'], JSON.stringify(journeys));
        const { wall_ms, long_tasks, parts } = stalled[0]!;
        const { at_ms, ms } = long_tasks.find(({ mostly }) => mostly?.startsWith('known_stall'))!;
        assert.ok(ms >= STALL_MS && parts.script >= STALL_MS - 5, `the task is ${ms} ms, its script ${parts.script} ms`);
        assert.ok(at_ms + ms > STALL_MS - 5 && at_ms + ms <= wall_ms + 1, `painted at ${wall_ms} ms, after a task from ${at_ms} for ${ms} ms`);
        // The page's own numbers and the trace's are one wait.
        for (const [index, { id, wall_ms: traced }] of journeys.entries()) {
            const { pressed, painted } = typed[index]!;
            assert.ok(Math.abs(painted - pressed - traced) < 2, `${id}: ${painted - pressed} ms in the page, ${traced} ms in the trace`);
        }

        // The thread is held from between the two keys until long after the second one arrived.
        await recorded.keyboard.press('Control+U');
        await terminal.evaluate((held) => void setTimeout(() => { for (const until = performance.now() + held; performance.now() < until;); }, 300), 2 * KEY_MS);
        const [, held] = await type_to_echo(recorded, terminal, 'held', 'xy', KEY_MS);
        assert.ok(held && held.painted - held.pressed > KEY_MS / 2, `the wait before the handler is in the number: ${JSON.stringify(held)}`);
        assert.deepEqual(watch(recorded).problems(), []);
        await context.close();
    });

    test('watch saw no console error, no failed request and no dialog', async () => {
        assert.deepEqual(watch(page).problems(), []);
    });
});
