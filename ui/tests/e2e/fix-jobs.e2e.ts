/**
 * Journey: the operator has agents fix what agents reported, from the findings page. Two presses start one agent, which reads
 * its brief in a worktree of its own. Its row works, then is ready with the pull request that it named. FIX ALL starts the
 * others, and no more of them than the limit are at work. A pull request is set aside, and FIX is back. The same rows on a phone
 * are one column, and every press is as large as a finger.
 *
 * The bridge, its engine, the worktrees and the panes are real. The agents are doubles: owned by `scripts/review_double.py`.
 *
 * The planted break: an `if_rev` of the rev before in `start_presses` (`src/findings-page/fix-rows.ts`) fails this at "two
 * presses start one agent".
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { FINDINGS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, bridge_json, briefed_sessions, eventually, open_page, origin_repository, post_from_pane, run_in_pane, set_feature, spawn_shell,
    start_rack, stop_rack, watch, worker_brief,
} from './harness.ts';

const SESSION = 'import';
const BUGS = ['Renaming a board drops its label', 'The export clock is late', 'A pasted table loses its last row', 'Undo skips a step'];
const PULL = 'https://github.com/example/shop/pull/12';
const timeout = UI_TIMEOUT_MS;
/** What starting a session in a new worktree may take on a busy runner. */
const START_MS = 60_000;

interface Job { id: string; state: string; session: { name: string } | null }
const jobs = async (): Promise<Job[]> => (await bridge_json<{ jobs: Job[] }>('/fixes')).jobs;

describe('agents fix what agents reported', () => {
    let page: Page;
    let first = '';
    const row = (text: string, on: Page = page) => on.locator('.problems__row', { hasText: text });
    const says = (text: string | RegExp) => page.locator('.problems').getByText(text).first().waitFor({ timeout });
    const view = (id: string) => page.locator(`[data-view="${id}"]`).click({ timeout });
    const stage = (text: string, word: string) => row(text).locator('.problems__standing', { hasText: word }).waitFor({ timeout: START_MS });

    before(async () => {
        await start_rack({ reviewer: 'double', lesson_draw: 0 });
        origin_repository();
        await set_feature('shared_memory', true);
        await spawn_shell(SESSION);
        await post_from_pane(SESSION, '/findings', BUGS.map((description, i) => ({
            submission_id: `journey-bug-${1000 + i}`, description, impact: 'It reads wrong until a reload', evidence: [{ text: 'Seen in the preview' }], next_check: 'Repeat it',
        })));
        page = await open_page(`${FINDINGS_PAGE}#findings`);
    });
    after(stop_rack);

    test('two presses start one agent, and its row works until its pull request is there', async () => {
        await row(BUGS[0]!).locator('[data-act="fix"]').click({ timeout });
        const start = page.locator('[data-act="start-fixes"]');
        await page.locator('.start [data-start] select').waitFor({ timeout });
        assert.deepEqual(await jobs(), []);
        await eventually('START can be pressed', async () => start.isEnabled());
        await start.click({ timeout });
        await says('1 fix job queued.');
        await row(BUGS[0]!).waitFor({ state: 'detached', timeout }); // what an agent has does not wait for the operator
        await view('fixing');
        await stage(BUGS[0]!, 'Working');
        first = await eventually('the job has a session', async () => (await jobs())[0]?.session?.name, { timeout_ms: START_MS });
        const brief = await worker_brief(first);
        assert.equal(brief.status, 0, brief.said);
        assert.ok(brief.said.includes(BUGS[0]!), 'its brief has the report');
        await says(/^1 working · 0 queued · 0 ready$/);
        const { status, stderr } = await run_in_pane(first, ['fix', 'ready', '--pr', PULL]);
        assert.equal(status, 0, stderr);
        await view('waiting');
        await stage(BUGS[0]!, 'Ready for you');
        await row(BUGS[0]!).getByRole('link', { name: 'Its fix: example/shop#12' }).waitFor({ timeout });
    });

    test('FIX ALL starts the others, and no more than the limit are at work', async () => {
        await page.locator('[data-act="fix-all"]', { hasText: 'FIX ALL · 3' }).click({ timeout });
        await page.locator('.start [data-act="fix-limit"]').selectOption('1');
        await says(/^At most 1 at once/);
        await page.locator('[data-act="start-fixes"]', { hasText: 'START 3' }).click({ timeout });
        await says('3 fix jobs queued.');
        await view('fixing');
        await says(/^1 working · 2 queued · 1 ready$/);
        await eventually('one more agent', async () => briefed_sessions().length === 2, { timeout_ms: START_MS });
        await page.locator('[data-act="more"]').click({ timeout });
        await page.locator('[data-act="stop-queued"]').click({ timeout });
        await page.locator('[data-act="stop-queued"]', { hasText: 'PRESS AGAIN' }).click({ timeout });
        await says(/^Stopped 2 queued jobs\./);
        assert.deepEqual((await jobs()).map(({ state }) => state).sort(), ['ready', 'stopped', 'stopped', 'working']);
        assert.equal(briefed_sessions().length, 2);
    });

    test('a pull request is set aside from the open problem, and FIX is back', async () => {
        await view('waiting');
        await row(BUGS[0]!).locator('.problems__open').click({ timeout });
        const aside = page.locator('.pane [data-act="stop-fix"]');
        await aside.click({ timeout });
        await page.locator('.pane [data-act="stop-fix"]', { hasText: 'SET ASIDE? PRESS AGAIN' }).click({ timeout });
        await says(/^Set aside\./);
        await page.locator('.pane [data-act="fix"]').waitFor({ timeout });
        await stage(BUGS[0]!, 'To do');
        assert.deepEqual(watch(page).problems(), []);
    });

    test('on a phone a row is one column, and every press is as large as a finger', async () => {
        const phone = await open_page(`${FINDINGS_PAGE}#findings`, 'phone');
        await phone.locator('[data-act="fix"]').first().waitFor({ timeout });
        await phone.locator('[data-act="more"]').click({ timeout });
        const menu = await phone.evaluate(() => {
            const { left, right } = document.querySelector('.more__items')!.getBoundingClientRect();
            const low = [...document.querySelectorAll('.more__items button')].filter((one) => one.getBoundingClientRect().height < 44).map((one) => one.textContent);
            return { inside: left >= 0 && right <= document.documentElement.clientWidth, low };
        });
        assert.deepEqual(menu, { inside: true, low: [] });
        await phone.keyboard.press('Escape');
        await phone.locator('[data-act="fix-all"]').click({ timeout });
        await phone.locator('.start [data-start] select').first().waitFor({ timeout });
        const { small, wide, lefts } = await phone.evaluate(() => {
            const pressed = [...document.querySelectorAll<HTMLElement>('.problems button, .problems select, .problems input:not([hidden]), .problems label:has(input)')];
            const target = (one: HTMLElement): DOMRect => (one.closest('label') ?? one).getBoundingClientRect();
            const parts = [...document.querySelector('.problems__open')!.children].filter((one) => one.getClientRects().length);
            return {
                small: pressed.filter((one) => target(one).height < 44 || target(one).width < 44).map((one) => one.outerHTML.slice(0, 120)),
                wide: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                lefts: new Set(parts.map((one) => Math.round(one.getBoundingClientRect().left))).size,
            };
        });
        assert.deepEqual({ small, wide, lefts }, { small: [], wide: 0, lefts: 1 });
        assert.deepEqual(watch(phone).problems(), []);
    });
});
