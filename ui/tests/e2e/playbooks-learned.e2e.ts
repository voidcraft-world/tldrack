/**
 * Journey: the operator takes a starter over two directories, adds a step of their own after both and drops a third directory on
 * a step. In the first run one agent lists sub-steps and leaves caveats, one asks, one is closed and started again, and the
 * operator's own step waits for DONE. They keep one caveat and switch the playbook to UPDATE ITSELF. The next run's brief has
 * the kept line and nothing else, and that run adds what came again by itself. UNDO takes it back, and CLOSE SESSIONS ends the
 * session of that run alone.
 *
 * The agents are the doubles of `playbooks.e2e.ts` — see the note there. It is a file of its own, so that CI runs it in another
 * share of the journeys (`scripts/ci_journeys.py`). One agent works at a time: each step follows the one before it, and the
 * second run skips all but the first.
 *
 * Planted breaks: when `_teach` in `store.py` adds what a run offers without `again`, this fails at the panel of the second run.
 * When UNDO in `LearnedPanel.vue` brings back `latest.rev`, it fails at the lines that are not offered again.
 */
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import { PLAYBOOKS_PAGE } from '../../src/config/pages.ts';
import {
    type BoardHands, UI_TIMEOUT_MS, board_hands, eventually, open_page, open_rack, save_directories, set_feature, start_rack, step_says, step_session_in,
    step_sessions, stop_rack, watch, worker_brief,
} from './harness.ts';

const FERN = 'Update fern';
const MOSS = 'Update moss';
const DIARY = 'Update diary';
const POTS = 'Look at the pots';
/** What the agent in fern writes down. The first run says the first three, the second all but `LEAKS`. */
const LEAKS = 'The can leaks';
const COLD = 'It was cold today';
const COUNT = 'Count the leaves';
const DARK = 'The lamp is off at night';
const TURN = 'Turn the pot';

describe('a playbook from a starter that learns from its runs', { timeout: 240_000 }, () => {
    let board: Page;
    let { step, press, shows, is_done, run_is } = {} as BoardHands;
    let details: Locator;
    let learned: Locator;
    let fern: string;
    let moss: string;
    let diary: string;
    /** The first run's sessions that are still there. */
    let first_run: string[];
    /** Look at the step that needs the operator. A press on its card would open the rack. */
    const go_to_waiting = (): Promise<void> => press('! 1 needs you · Next →');
    const start = async (): Promise<void> => {
        await press('RUN');
        await press('START THE RUN');
    };
    /** A field of the step on the board, as it was saved. */
    const field = (label: string): Promise<string> => details.getByLabel(label).inputValue({ timeout: UI_TIMEOUT_MS });

    before(async () => {
        await start_rack({ reviewer: 'double', lesson_draw: 0 });
        [fern, moss, diary] = (await save_directories('fern', 'moss', 'diary')) as [string, string, string];
        mkdirSync(join(moss, '.claude/skills/deps-update'), { recursive: true });
        writeFileSync(join(moss, '.claude/skills/deps-update/SKILL.md'), '---\ndescription: Update them.\n---\n');
        await set_feature('playbooks', true);
        board = await open_page(PLAYBOOKS_PAGE);
        ({ step, press, shows, is_done, run_is } = board_hands(board));
        details = board.getByLabel('Step details');
        learned = board.locator('.learned');
    });
    after(stop_rack);

    test('a starter makes a step for each directory, and a third directory dropped on one makes another like it', async () => {
        await board.getByRole('button', { name: 'Update dependencies' }).click({ timeout: UI_TIMEOUT_MS });
        for (const directory of [fern, moss]) await board.getByRole('checkbox', { name: directory }).check({ timeout: UI_TIMEOUT_MS });
        await press('Make the playbook');
        await step(MOSS).click({ timeout: UI_TIMEOUT_MS });
        assert.equal(await field('Skills'), 'deps-update'); // moss has it, fern does not
        await details.getByRole('checkbox', { name: FERN }).check();
        await press('You');
        await details.getByLabel('Title').fill(POTS);
        await details.getByRole('checkbox', { name: MOSS }).check();

        await board.getByRole('button', { name: diary, exact: true }).dragTo(step(MOSS), { timeout: UI_TIMEOUT_MS });
        await step(`${MOSS} (copy)`).waitFor({ timeout: UI_TIMEOUT_MS });
        await details.getByLabel('Title').fill(DIARY);
        assert.equal(await details.getByLabel('Directory').inputValue(), diary);
        // It follows what the first one follows, and what followed that one waits for both.
        for (const [one, next] of [[FERN, MOSS], [FERN, DIARY], [MOSS, POTS], [DIARY, POTS]] as const)
            await board.getByLabel(`${one} before ${next}`).waitFor({ state: 'attached', timeout: UI_TIMEOUT_MS });
        await details.getByRole('checkbox', { name: MOSS }).check(); // one agent at a time
        await board.locator('.saved', { hasText: 'Saved' }).waitFor({ timeout: UI_TIMEOUT_MS });
    });

    test('a run shows the sub-steps, the caveats and the question of its agents', async () => {
        await start();
        const in_fern = await step_session_in(fern);
        assert.ok(!(await worker_brief(in_fern)).said.includes('# Known caveats'));
        await step_says(in_fern, 'sub', COUNT);
        await step_says(in_fern, 'sub', '1', '--done');
        await step_says(in_fern, 'caveat', '--again', LEAKS);
        await step_says(in_fern, 'caveat', COLD);
        await shows(FERN, `1/1 done ${COUNT}`);
        await shows(FERN, '2 caveats');
        await step_says(in_fern, 'done', 'All new');
        await is_done(FERN);

        const in_moss = await step_session_in(moss);
        assert.ok((await worker_brief(in_moss)).said.includes('/deps-update'));
        await step_says(in_moss, 'ask', 'Apply the plan?');
        await shows(MOSS, 'Apply the plan?');
        await go_to_waiting();
        await details.getByText('Apply the plan?').waitFor({ timeout: UI_TIMEOUT_MS });
        await step_says(in_moss, 'done', 'Applied');
        await is_done(MOSS);
        first_run = [in_fern, in_moss];
    });

    test('a step that stopped is closed and started again, and the operator’s own waits for DONE', async () => {
        await worker_brief(await step_session_in(diary));
        await shows(DIARY, 'did not say that it is done');
        await go_to_waiting();
        await press('CLOSE SESSION');
        await press('CLOSE SESSION? PRESS AGAIN');
        await press('RETRY');
        // The new session may well have the old one's name, and its file is written anew then.
        const again = await eventually('the step was started again', async () => {
            const there = await step_session_in(diary);
            return (await worker_brief(there)).said.includes('This step was started before') && there;
        }, { timeout_ms: 45_000 });
        await step_says(again, 'done', 'Written');
        first_run.push(again);
        await shows(POTS, 'Needs you');
        await go_to_waiting(); // the board is still at the step before
        await press(`DONE · ${POTS}`);
        await run_is('done');
    });

    test('KEEP adds one line, and the playbook can update itself from then on', async () => {
        const offer = (text: string): Locator => learned.locator('.offer', { hasText: text });
        for (const text of [LEAKS, COLD, COUNT]) await offer(text).waitFor({ timeout: UI_TIMEOUT_MS });
        await offer(LEAKS).getByRole('button', { name: 'KEEP' }).click({ timeout: UI_TIMEOUT_MS });
        await learned.getByText(`${FERN} · Caveat — ${LEAKS}`).waitFor({ timeout: UI_TIMEOUT_MS });
        await offer(LEAKS).waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await press('Back to editing');
        await press('UPDATE ITSELF');
        await board.locator('.saved', { hasText: 'Saved' }).waitFor({ timeout: UI_TIMEOUT_MS });
        await step(FERN).click({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual([await field('Known caveats'), await field('Usual sub-steps')], [LEAKS, '']);
    });

    test('the next run is told the kept line, and adds what came again', async () => {
        await start();
        await run_is('RUNNING');
        for (const title of [MOSS, DIARY, POTS]) {
            await step(title).click({ timeout: UI_TIMEOUT_MS }); // it has no session, so this opens nothing
            await press('SKIP');
            await step(title).locator('.state.skipped').waitFor({ timeout: UI_TIMEOUT_MS });
        }
        const in_fern = await step_session_in(fern, first_run);
        const { said } = await worker_brief(in_fern);
        assert.ok(said.includes(`# Known caveats\n> - ${LEAKS}`), said);
        for (const text of [COLD, COUNT]) assert.ok(!said.includes(text), said);
        await step_says(in_fern, 'sub', COUNT);
        await step_says(in_fern, 'sub', TURN);
        await step_says(in_fern, 'caveat', '--again', DARK);
        await step_says(in_fern, 'done', 'Nothing was behind');
        await run_is('done');

        await learned.getByText('Added automatically').waitFor({ timeout: UI_TIMEOUT_MS });
        for (const line of [`Caveat — ${DARK}`, `Sub-step — ${COUNT}`]) await learned.getByText(line).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual(await learned.locator('.offer div').allInnerTexts(), [TURN]); // said once: it is the operator's to keep
    });

    test('UNDO takes back what the run added, and nothing else', async () => {
        await press('UNDO');
        for (const text of [DARK, COUNT]) await learned.locator('.offer', { hasText: text }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await learned.getByRole('button', { name: 'UNDO' }).count(), 0);
    });

    test('CLOSE SESSIONS ends the sessions of this run alone, and the playbook is as it was kept', async () => {
        assert.equal((await step_sessions()).length, first_run.length + 1);
        const rack = await open_rack();
        await rack.locator('.row--playbook .row__name').click({ timeout: UI_TIMEOUT_MS });
        const inline = rack.locator('.rack-window__board');
        await inline.locator('.step').first().waitFor({ timeout: UI_TIMEOUT_MS });
        const timing = inline.getByRole('group', { name: 'Run timing' });
        await timing.getByRole('button', { name: DIARY }).click({ timeout: UI_TIMEOUT_MS });
        await inline.getByLabel('Step details').getByText(DIARY, { exact: true }).waitFor({ timeout: UI_TIMEOUT_MS });
        await rack.setViewportSize({ width: 390, height: 810 });
        await timing.scrollIntoViewIfNeeded();
        assert.ok(await inline.evaluate((node) => node.scrollWidth <= node.clientWidth));
        assert.ok(await timing.evaluate((node) => node.scrollWidth <= node.clientWidth));
        await rack.setViewportSize({ width: 1440, height: 900 });
        await timing.getByRole('button', { name: FERN }).click({ timeout: UI_TIMEOUT_MS });
        await inline.getByLabel('Step details').getByText(FERN, { exact: true }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await timing.getByRole('button', { name: FERN, pressed: true }).count(), 1);
        await inline.getByRole('button', { name: 'Results', exact: true }).click({ timeout: UI_TIMEOUT_MS });
        await inline.getByText('Nothing was behind', { exact: true }).first().waitFor({ timeout: UI_TIMEOUT_MS });
        await inline.getByRole('button', { name: 'Close 1 session' }).click({ timeout: UI_TIMEOUT_MS });
        assert.equal((await step_sessions()).length, first_run.length + 1);
        await inline.getByRole('button', { name: 'CLOSE SESSIONS? PRESS AGAIN' }).click({ timeout: UI_TIMEOUT_MS });
        await inline.getByText('Sessions closed · 1', { exact: true }).waitFor({ timeout: UI_TIMEOUT_MS });
        await inline.locator('.cleanup').waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await inline.getByRole('button', { name: 'Back to rack' }).click({ timeout: UI_TIMEOUT_MS });
        const left = async (): Promise<string[]> => (await step_sessions()).map(({ session }) => session).sort();
        await eventually('only the first run’s sessions are left', async () => (await left()).length === first_run.length);
        assert.deepEqual(await left(), [...first_run].sort());
        await press('Back to editing');
        await step(FERN).click({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual([await field('Known caveats'), await field('Usual sub-steps')], [LEAKS, '']);
        assert.deepEqual(watch(board).problems(), []);
    });
});
