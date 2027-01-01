/**
 * Journey: + NEW makes a session. On an empty sealed rack, the operator's three presses (the
 * directory, the SHELL chip, HERE) start one session: a row appears, `/snapshot` lists exactly one
 * live session, the terminal frame's address names it, and the pane shows a shell prompt.
 *
 * The planted break: the spawn request sent to a path that does not exist (`'/spawn'` in
 * `src/agent-rack/spawn-client.ts` `spawn_session`) fails this at "a row appears".
 *
 * Then the session is closed and + NEW pressed again, with the answer to `/spawn` held over a poll. The new session has the old
 * one's name, so the frame's address would be the same: a page that turned to it early stays on a failed attach. The planted
 * break: `listed.includes(session)` taken out of `src/agent-rack/rack-http-transport.ts` `on_snapshot`.
 *
 * `+ NEW` is the rack's create flow; on the sealed rack it starts at the directory button, since the
 * rack has one launch profile (`page-loads.e2e.ts` owns why the button reads that way).
 */
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, describe, test } from 'node:test';
import type { Frame, Page } from 'playwright';
import {
    UI_TIMEOUT_MS,
    arg_session,
    close_session,
    current_rack,
    eventually,
    open_rack,
    row_names,
    select_row,
    snapshot,
    spawn_shell,
    start_rack,
    stop_rack,
    terminal_arg,
    terminal_ready,
    terminal_shows,
    watch,
} from './harness.ts';
import { StandIns, letter_source, open_terminal, record_terminals, type Opened } from './speed-terminal.ts';

/** A line a shell prompt draws: it carries one of the prompt marks bash, zsh, fish and the common
 *  themes end or start a prompt with. The sealed rack runs the machine's own login shell, so the
 *  exact prompt is the machine's; that a prompt is drawn is the journey's. */
const PROMPT_RE = /[$#%>➜❯»λ]/;

describe('+ NEW makes a session', () => {
    let page: Page;
    let session: string;
    let frame: Frame;

    async function press_new(): Promise<void> {
        const chip = page.getByRole('button', { name: /^Launch SHELL$/i });
        // The chips stay out after a launch, and the directory button would put them away.
        if (!(await chip.isVisible())) await page.getByRole('button', { name: /^New session in / }).click({ timeout: UI_TIMEOUT_MS });
        await chip.click({ timeout: UI_TIMEOUT_MS });
        // The SHELL chip forks into WHERE (the sealed rack mounts the worktree plugin): HERE is the
        // launch directory itself, the one place a plain shell goes.
        await page.getByRole('button', { name: 'HERE', exact: true }).click({ timeout: UI_TIMEOUT_MS });
    }

    before(async () => {
        await start_rack({ scene: true }); // the page as a new operator gets it, once a session is in it
        page = await open_rack();
        await page.locator('#app .rack-window').waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        assert.deepEqual((await snapshot()).sessions, [], 'the sealed rack did not start empty');
    });
    after(async () => {
        await stop_rack();
    });

    test('the three presses of + NEW', () => press_new());

    test('a row appears', async () => {
        const names = await eventually('a session row in the rack', async () => {
            const shown = await row_names(page);
            return shown.length ? shown : null;
        });
        assert.equal(names.length, 1, `one press made ${names.length} rows: ${names.join(', ')}`);
        session = names[0]!;
        assert.equal(await page.getByRole('button', { name: /Label this session/ }).count(), 0, 'a shell has no agent turns to review');
    });

    test('/snapshot lists exactly one live session, the row', async () => {
        assert.ok(session, 'no row to check: "a row appears" failed');
        const rows = await eventually('the session in /snapshot', async () => {
            const listed = (await snapshot()).sessions;
            return listed.length ? listed : null;
        });
        assert.deepEqual(
            rows.map((row) => ({ session: row.session, live: row.live, profile: row.profile })),
            [{ session, live: true, profile: 'shell' }],
        );
    });

    test("the terminal frame's address carries the session as ?arg=", async () => {
        assert.ok(session, 'no row to check: "a row appears" failed');
        const arg = await eventually(`the frame on ${session}`, async () => {
            const current = await terminal_arg(page);
            return arg_session(current) === session ? current : null;
        });
        // A session `/spawn` made exists already, so the frame attaches and never creates: the bare
        // form would be the constructor (`session-name.ts` owns the hazard).
        assert.equal(arg, `attach:${session}`);
    });

    test('the pane shows a shell prompt', async () => {
        assert.ok(session, 'no row to check: "a row appears" failed');
        frame = await terminal_ready(page, session);
        const line = await terminal_shows(frame, 'a shell prompt', (shown) => PROMPT_RE.test(shown));
        assert.ok(line.trim().length > 0);
    });

    test('the next session is given the name of one that just ended, and the terminal is on the next one', async () => {
        await close_session(session);
        await eventually('the rack with no session', async () => (await row_names(page)).length === 0);
        // The bridge is asked for its sessions while the launch is on its way: the page must not take its own row for one of them.
        await page.route('**/spawn', async (route) => {
            await page.waitForResponse((answer) => new URL(answer.url()).pathname === '/snapshot');
            await page.waitForTimeout(1_000);
            await route.continue();
        });
        await press_new();
        frame = await terminal_ready(page, session);
        assert.deepEqual(await row_names(page), [session]);
        await terminal_shows(frame, 'a shell prompt', (shown) => PROMPT_RE.test(shown));
    });

    test('watch saw no console error, no failed request and no dialog', async () => {
        assert.deepEqual(watch(page).problems(), []);
    });
});

/** `speed-terminal.ts` measures a launch: what holds one of its stages back must be in that stage's part. On a rack of its own, because
 *  the launch above is on one with no agent account. */
describe('a launch timed from the press to the first key', () => {
    const HELD = 1_500;
    const HOME = 'journey-home';
    const letters = letter_source();
    let held_answer = 0;
    let page: Page;
    let stand_ins: StandIns;
    let heard: Awaited<ReturnType<typeof record_terminals>>;

    /** The parts of `opened` that took longer than those of `plain` by about what was held back. */
    const moved = (plain: Opened, opened: Opened): string[] =>
        Object.keys(plain.parts).filter((part) => opened.parts[part]! - plain.parts[part]! > HELD / 2).toSorted();

    async function launch(path: 'new' | 'tree' = 'new'): Promise<Opened> {
        await select_row(page, HOME); // the terminal has left the last launch, whose name the next one may be given
        await terminal_ready(page, HOME);
        const chip = page.getByTitle(/^Start a new INVENTED session/);
        if (!(await chip.isVisible())) await page.getByRole('button', { name: /^New session in / }).click({ timeout: UI_TIMEOUT_MS });
        await chip.click({ timeout: UI_TIMEOUT_MS });
        const known = (await snapshot()).sessions.map(({ session }) => session);
        const button = path === 'new' ? page.getByRole('button', { name: 'HERE', exact: true }) : page.locator('.rack__fork-island');
        const opened = await open_terminal({ page, heard, stand_ins, path, button, session: null, known, letters, limit_ms: 20_000 });
        const frame = await terminal_ready(page, opened.session);
        await terminal_shows(frame, 'its own stand-in', (row) => row.startsWith(`stand-in ${stand_ins.pane(opened.session)} `));
        await close_session(opened.session);
        return opened;
    }

    before(async () => {
        const rack = await start_rack({ reviewer: 'double', bootstrap: 'sleep "$(cat "$2/hold" || echo 0)"\n' }); // $2: the main checkout, here the rack's root
        stand_ins = new StandIns(rack.root, 'python3');
        stand_ins.replace_claude();
        page = await open_rack();
        heard = await record_terminals(page);
        await page.route('**/spawn', async (route) => {
            await new Promise((done) => setTimeout(done, held_answer));
            await route.continue(); // `fulfill` would leave no timing of the answer in the page
        });
        await spawn_shell(HOME);
        await page.reload();
    });
    after(() => stop_rack());

    test('a slow answer to /spawn and a slow start of the CLI are each in their own part', async () => {
        const plain = await launch();
        held_answer = HELD;
        const answer_held = await launch().finally(() => { held_answer = 0; });
        stand_ins.delay(HELD);
        const start_held = await launch().finally(() => stand_ins.delay(0));
        assert.deepEqual(moved(plain, answer_held), ['answer', 'key', 'reply', 'shown'], JSON.stringify([plain.parts, answer_held.parts]));
        assert.deepEqual(moved(plain, start_held), ['accept', 'content', 'key', 'reply', 'shown'], JSON.stringify([plain.parts, start_held.parts]));
        for (const { keys } of [plain, answer_held, start_held]) assert.deepEqual([keys.wrong_pane, keys.lost], [0, 0]);
    });

    test("a slow bootstrap of a new worktree is in the wait for the page to turn to it", async () => {
        const plain = await launch('tree');
        writeFileSync(join(current_rack().root, 'hold'), String((2 * HELD) / 1000)); // the page asks for a new tree once a second: more than two of those
        const held = await launch('tree');
        assert.deepEqual(moved(plain, held), ['aim', 'key', 'reply', 'shown'], JSON.stringify([plain.parts, held.parts]));
        for (const { keys } of [plain, held]) assert.deepEqual([keys.wrong_pane, keys.lost], [0, 0]);
    });

    test('a new worktree gets the pane by the word of the bridge, in a page whose one-second poll never comes', async () => {
        writeFileSync(join(current_rack().root, 'hold'), String(HELD / 1000)); // so the page is on that poll before the session is there
        await page.addInitScript(() => {
            const start = window.setInterval.bind(window);
            window.setInterval = ((run: () => void, ms: number) => start(ms === 1_000 ? () => {} : run, ms)) as typeof window.setInterval;
        });
        await page.reload();
        const { parts, keys } = await launch('tree');
        assert.ok(parts.aim! < HELD + 1_000, `${Math.round(parts.aim!)} ms until the page turned, of which the bootstrap is ${HELD}`);
        assert.deepEqual([keys.wrong_pane, keys.lost], [0, 0]);
    });
});
