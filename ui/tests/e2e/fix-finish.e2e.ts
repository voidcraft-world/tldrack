/**
 * Journey: the operator has three problems fixed with one START that says THEN MERGE, and what each comes to. One is merged and
 * resolved with no press after START. The checks of another fail twice after a repair, and then it waits with the reason. The third
 * is never judged, so it waits, the operator merges it by hand and resolves it. SOLVED tells the two apart. Last, a job is
 * taken back and asked again from its row, with the keyboard, and the box and that row fit a phone.
 *
 * The bridge, its engine, its finisher, the worktrees and the panes are real. The agents, Laya and GitHub are doubles: owned by
 * `scripts/review_double.py`. What must hold for a merge, one by one: `bridge/tests/test_fixes_finish.py`.
 *
 * The planted break: `start_presses(rows.value, new_press)` in `StartFixes.vue`, without the switch, fails this at the row's "then
 * merges by itself", and "merged and resolved with no press after START" after it.
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import type { FindingPageReply } from '@tldrack/schemas/findings.ts';
import { FIXES_ROUTE, type FixJob, type FixPageReply } from '@tldrack/schemas/fixes.ts';
import { FINDINGS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, bridge_json, eventually, open_page, origin_repository, post_from_pane, read_findings, review_double, run_in_pane, set_feature,
    spawn_shell, start_rack, stop_rack, watch, worker_brief, type MergeablePull,
} from './harness.ts';

const SESSION = 'import';
const timeout = UI_TIMEOUT_MS;
/** What starting a session in a new worktree may take on a busy runner, and what a merge may. */
const START_MS = 60_000;
const [MERGES, FAILS, UNJUDGED] = ['The export clock is late', 'Undo skips a step', 'Renaming a board drops its label'] as const;
const BUGS = [MERGES, FAILS, UNJUDGED];
const pull = (bug: string): string => `https://github.com/example/shop/pull/${12 + BUGS.indexOf(bug as typeof MERGES)}`;

describe('a fix that finishes by itself', { timeout: 300_000 }, () => {
    let page: Page;
    const ids: Record<string, string> = {};
    const github: Record<string, MergeablePull> = {};
    const row = (bug: string, on: Page = page): Locator => on.locator('.problems__row', { hasText: bug });
    const act = (name: string, hasText?: string): Locator => page.locator(`[data-act="${name}"]`, { hasText });
    const says = (bug: string, text: string | RegExp): Promise<void> => row(bug).getByText(text).first().waitFor({ timeout: START_MS });
    const job_of = async (bug: string): Promise<FixJob> => (await bridge_json<FixPageReply>(FIXES_ROUTE)).jobs.find(({ subject }) => subject === ids[bug])!;
    const state_of = async (bug: string): Promise<string> => (await read_findings<FindingPageReply>({ limit: '100' })).findings.find(({ id }) => id === ids[bug])!.state;
    /** What GitHub has of this bug's pull request from now on. */
    async function opens(bug: string, more: Partial<MergeablePull> = {}): Promise<void> {
        github[pull(bug)] = { state: 'open', branch: (await job_of(bug)).id, head: String(1 + BUGS.indexOf(bug as typeof MERGES)).repeat(40), ...more };
        review_double.github(github);
    }
    async function agent_is_ready(bug: string): Promise<void> {
        const { status, stderr } = await run_in_pane((await job_of(bug)).session!.name, ['fix', 'ready', '--pr', pull(bug)]);
        assert.equal(status, 0, stderr);
    }

    before(async () => {
        await start_rack({ reviewer: 'double', lesson_draw: 0 });
        origin_repository('example/shop');
        await set_feature('shared_memory', true);
        await spawn_shell(SESSION);
        for (const [i, description] of BUGS.entries()) {
            const [saved] = await post_from_pane<{ id: string }>(SESSION, '/findings', [{
                submission_id: `journey-finish-${1000 + i}`, description, impact: 'It costs a rerun', evidence: [{ text: 'Seen in the import' }], next_check: 'Repeat it',
            }]);
            ids[description] = saved!.id;
        }
        // GitHub knows the repository, and that its pull requests get checks.
        github['https://github.com/example/shop/pull/1'] = { state: 'landed', branch: 'before', head: '9'.repeat(40) };
        review_double.github(github);
        page = await open_page(`${FINDINGS_PAGE}#findings`);
    });
    after(stop_rack);

    test('START says THEN MERGE once the switch is on, and what that means here', async () => {
        await act('fix-all', 'FIX ALL · 3').click({ timeout });
        await act('start-fixes', 'START 3').waitFor({ timeout });
        const then_merge = page.getByRole('checkbox', { name: 'Then merge and resolve' });
        assert.equal(await then_merge.isChecked(), false);
        await then_merge.focus();
        await page.keyboard.press('Space');
        await page.locator('#start-merge', { hasText: 'manual merge even without checks.' }).waitFor({ timeout });
        await page.locator('[data-act="start-fixes"]:enabled', { hasText: 'START 3 · THEN MERGE' }).click({ timeout });
        await page.getByText('3 fix jobs queued.').first().waitFor({ timeout });
        for (const bug of BUGS) await eventually(`an agent works on ${bug}`, async () => (await job_of(bug)).state === 'working', { timeout_ms: START_MS });
        for (const bug of BUGS) await worker_brief((await job_of(bug)).session!.name);
        await page.locator('[data-view="fixing"]').click({ timeout });
        await says(MERGES, 'auto-merge requested');
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth), 0, 'a row is as wide as the page');
    });

    test('one that nothing judged waits and says so', async () => {
        await opens(UNJUDGED);
        await agent_is_ready(UNJUDGED);
        await page.locator('[data-view="waiting"]').click({ timeout });
        await says(UNJUDGED, 'Waits for you: nothing has judged its last turn yet.');
        await says(UNJUDGED, 'Ready for you');
        assert.equal(await row(UNJUDGED).locator('a.problems__pull').getAttribute('href'), pull(UNJUDGED));
    });

    test('one is merged and resolved with no press after START', async () => {
        review_double.checkmark(true);
        await opens(MERGES);
        await agent_is_ready(MERGES);
        await page.locator('.desk__line', { hasText: '1 merged and resolved since you last looked' }).waitFor({ timeout: START_MS });
        github[pull(MERGES)]!.state = 'landed'; // as its merge left it
        assert.equal(await state_of(MERGES), 'resolved');
        await page.locator('[data-view="solved"]').click({ timeout });
        await says(MERGES, 'by itself');
        await says(MERGES, '#12');
        await page.locator('[data-view="waiting"]').click({ timeout });
    });

    test('one whose checks fail is repaired twice, and then waits', async () => {
        await opens(FAILS, { checks: 'red' });
        for (const repairs of [1, 2]) {
            await agent_is_ready(FAILS);
            // The double takes the line that asks for it as a turn, and says no `ready`. Typed before that is over, the next `ready` would land in that line.
            await eventually(`repair ${repairs} was asked for, and its turn is over`, async () => {
                const { finish } = await job_of(FAILS);
                return finish?.repairs === repairs && finish.waits === 'not_ready_again';
            }, { timeout_ms: START_MS });
        }
        await agent_is_ready(FAILS);
        await says(FAILS, 'Waits for you: it was repaired 2 times and still cannot merge.');
        assert.deepEqual([await state_of(FAILS), await row(FAILS).locator('[data-act="stop-fix"]').innerText()], ['open', 'SET ASIDE']);
    });

    test('the one that nothing judged is merged by hand and resolved, and SOLVED does not say by itself', async () => {
        github[pull(UNJUDGED)]!.state = 'landed';
        review_double.github(github);
        await row(UNJUDGED).locator('.problems__open').click({ timeout });
        await page.locator('.pane [data-act="resolve"]', { hasText: 'by example/shop#14' }).click({ timeout });
        await eventually('it is resolved', async () => (await state_of(UNJUDGED)) === 'resolved');
        await page.locator('[data-view="solved"]').click({ timeout });
        await says(UNJUDGED, '#14');
        assert.equal(await row(UNJUDGED).getByText('by itself').count(), 0);
        await page.locator('[data-view="waiting"]').click({ timeout });
    });

    test('a job is taken back and asked again from its row, by keyboard and on a phone', async () => {
        const phone = await open_page(`${FINDINGS_PAGE}#findings`, 'phone');
        const press = row(FAILS, phone).locator('[data-act="dont-merge"], [data-act="merge-when-green"]');
        await press.focus({ timeout });
        await phone.keyboard.press('Enter');
        await eventually('it was taken back', async () => (await job_of(FAILS)).finish === null);
        await row(FAILS, phone).getByRole('button', { name: 'MERGE WHEN GREEN' }).waitFor({ timeout });
        await phone.keyboard.press('Enter'); // the press kept the focus
        await row(FAILS, phone).getByRole('status').getByText('manual merge even without checks.').waitFor({ timeout });
        await phone.keyboard.press('Enter');
        await eventually('it was asked again', async () => (await job_of(FAILS)).finish !== null);
        const { small, wide } = await phone.evaluate(() => {
            const target = (one: Element): DOMRect => (one.closest('label') ?? one).getBoundingClientRect();
            const pressed = [...document.querySelectorAll('.problems button, .problems input:not([hidden])')];
            return {
                small: pressed.filter((one) => target(one).height < 44 || target(one).width < 44).map((one) => one.outerHTML.slice(0, 120)),
                wide: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            };
        });
        assert.deepEqual({ small, wide }, { small: [], wide: 0 });
        assert.deepEqual([watch(phone).problems(), watch(page).problems()], [[], []]);
    });
});
