/**
 * Journey: + NEW makes a session. On an empty sealed rack, the operator's three presses (the
 * directory, the SHELL chip, HERE) start one session: a row appears, `/snapshot` lists exactly one
 * live session, the terminal frame's address names it, and the pane shows a shell prompt.
 *
 * The planted break: the spawn request sent to a path that does not exist (`'/spawn'` in
 * `src/agent-rack/spawn-client.ts` `spawn_session`) fails this at "a row appears".
 *
 * `+ NEW` is the rack's create flow; on the sealed rack it starts at the directory button, since the
 * rack has one launch profile (`page-loads.e2e.ts` owns why the button reads that way).
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Frame, Page } from 'playwright';
import {
    UI_TIMEOUT_MS,
    arg_session,
    eventually,
    open_rack,
    row_names,
    snapshot,
    start_rack,
    stop_rack,
    terminal_arg,
    terminal_ready,
    terminal_shows,
    watch,
} from './harness.ts';

/** A line a shell prompt draws: it carries one of the prompt marks bash, zsh, fish and the common
 *  themes end or start a prompt with. The sealed rack runs the machine's own login shell, so the
 *  exact prompt is the machine's; that a prompt is drawn is the journey's. */
const PROMPT_RE = /[$#%>➜❯»λ]/;

describe('+ NEW makes a session', () => {
    let page: Page;
    let session: string;
    let frame: Frame;

    before(async () => {
        await start_rack({ scene: true }); // the page as a new operator gets it, once a session is in it
        page = await open_rack();
        await page.locator('#app .rack-window').waitFor({ state: 'visible', timeout: UI_TIMEOUT_MS });
        assert.deepEqual((await snapshot()).sessions, [], 'the sealed rack did not start empty');
    });
    after(async () => {
        await stop_rack();
    });

    test('the three presses of + NEW', async () => {
        await page.getByRole('button', { name: /^New session in / }).click({ timeout: UI_TIMEOUT_MS });
        await page.locator('.rack__chip', { hasText: 'SHELL' }).click({ timeout: UI_TIMEOUT_MS });
        // The SHELL chip forks into WHERE (the sealed rack mounts the worktree plugin): HERE is the
        // launch directory itself, the one place a plain shell goes.
        await page.getByRole('button', { name: 'HERE', exact: true }).click({ timeout: UI_TIMEOUT_MS });
    });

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

    test('watch saw no console error, no failed request and no dialog', async () => {
        assert.deepEqual(watch(page).problems(), []);
    });
});
