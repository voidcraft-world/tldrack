/**
 * Journey: a link to one session (`#session=<name>`), at a desk's width and at a phone's. There: its terminal. Ended, or never there:
 * the rack says so where the terminal would be, no terminal is on screen, and one press on a row goes on. Then the same in a tab that
 * is open already, over a restart of the bridge, and for a name that a later session has.
 *
 * What is held throughout is that the reader never gets the terminal of `OTHER`, which the rack would show by itself.
 *
 * The planted break is letting `adopt_focus` run while `asked` holds a session (`src/agent-rack/rack-http-transport.ts`): every link to
 * an ended session then opens `OTHER`.
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import {
    NOBODY_THERE,
    UI_TIMEOUT_MS,
    arg_session,
    close_session,
    current_rack,
    eventually,
    open_rack,
    restart_bridge,
    select_row,
    session_lineage,
    snapshot,
    spawn_shell,
    start_rack,
    stop_rack,
    terminal_arg,
    terminal_ready,
    watch,
} from './harness.ts';

const OTHER = 'a-worker';
const THERE = 'link-there';
const ENDED = 'link-ended';
const WIDTHS = [[1440, 900], [390, 844]] as const;

describe('a link to a session', () => {
    let page: Page;
    let first_lineage = '';

    const link = (session: string): string => `${current_rack().url}index.html#session=${session}`;
    /** A page of its own, as a link with `target="_blank"` opens one. */
    async function follow(address: string): Promise<void> {
        await page.goto('about:blank');
        await page.goto(address);
    }
    /** A link in the page that is open: the hash alone changes, and nothing is loaded. */
    const follow_here = (hash: string): Promise<void> => page.evaluate((next) => void (window.location.hash = next), hash);

    async function says(title: string): Promise<void> {
        await page.locator('.asked h2', { hasText: title }).waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        assert.equal(await page.locator('iframe.rack-window__term').getAttribute('src'), 'about:blank', 'a terminal is under the message');
        assert.equal(await page.locator('.row--focused').count(), 0);
        const fits = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
        assert.ok(fits, 'the message is wider than the page');
    }
    async function shows(session: string): Promise<void> {
        await terminal_ready(page, session);
        assert.equal(arg_session(await terminal_arg(page)), session);
        assert.equal(await page.locator('.asked').count(), 0);
        assert.equal(new URL(page.url()).hash, '', 'a reload would go back to it');
    }
    async function press(session: string): Promise<void> {
        const list = page.getByRole('button', { name: 'LIST', exact: true });
        if (await list.isVisible()) await list.click();
        await select_row(page, session);
        const term = page.getByRole('button', { name: 'TERM', exact: true });
        if (await term.isVisible()) await term.click();
    }

    before(async () => {
        await start_rack();
        for (const session of [OTHER, THERE, ENDED]) await spawn_shell(session);
        first_lineage = await session_lineage(ENDED);
        await close_session(ENDED);
        await eventually('the closed session is off the list', async () =>
            !(await snapshot()).sessions.some(({ session, live }) => session === ENDED && live !== false));
        page = await open_rack();
        await terminal_ready(page, OTHER); // what this browser would show by itself
    });
    after(stop_rack);

    for (const [width, height] of WIDTHS) {
        test(`${width} pixels: there, ended and never there, and a press goes on`, async () => {
            await page.setViewportSize({ width, height });
            await follow(link(THERE));
            await shows(THERE);
            await press(OTHER);
            await shows(OTHER);
            for (const session of [ENDED, 'link-never']) {
                await follow(link(session));
                await says(`${session} is not running`);
                await page.reload();
                await says(`${session} is not running`);
            }
            await press(OTHER);
            await shows(OTHER);
        });

        test(`${width} pixels: one link after another in the same tab`, async () => {
            await page.setViewportSize({ width, height });
            await follow_here(`#session=${ENDED}`);
            await says(`${ENDED} is not running`);
            await follow_here(`#session=${THERE}`);
            await shows(THERE);
            await follow_here(`#session=${ENDED}`);
            await says(`${ENDED} is not running`);
            await page.getByRole('button', { name: 'Recently closed sessions' }).click();
            await page.locator('.rack__closed').getByText(ENDED).first().waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
            await press(OTHER);
            await shows(OTHER);
        });
    }

    test('a restart of the bridge neither ends a session nor brings another to the front', async () => {
        await page.setViewportSize({ width: 1440, height: 900 });
        await follow_here(`#session=${ENDED}`);
        await says(`${ENDED} is not running`);
        await restart_bridge();
        await says(`${ENDED} is not running`);
        // While nothing answers, a session that runs is looked for, and not called ended.
        await page.route('**/snapshot', (route) => route.abort());
        await page.route('**/events*', (route) => route.abort());
        await page.goto('about:blank');
        await page.goto(link(THERE));
        await says(`Looking for ${THERE}`);
        await page.unroute('**/snapshot');
        await page.unroute('**/events*');
        await shows(THERE);
    });

    test('a later session of the same name is offered, and a link that says which one it means tells them apart', async () => {
        await follow_here(`#session=${ENDED}`);
        await says(`${ENDED} is not running`);
        await spawn_shell(ENDED);
        await says(`${ENDED} may be another session now`);
        await page.getByRole('button', { name: `Open ${ENDED}`, exact: true }).click();
        await shows(ENDED);
        await follow(`${link(ENDED)}&lineage=${first_lineage}`);
        await says(`${ENDED} may be another session now`);
        await follow(`${link(ENDED)}&lineage=${await session_lineage(ENDED)}`);
        await shows(ENDED);
        // What a page that is open meets while the bridge restarts, the reads this file refused, and nothing else.
        const refused = /\/(snapshot|events)\b.*ERR_FAILED|ERR_FAILED.*\/(snapshot|events)\b/;
        assert.deepEqual(watch(page).problems().filter((line) => !NOBODY_THERE.test(line) && !refused.test(line)), []);
    });
});
