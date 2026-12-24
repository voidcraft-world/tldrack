/**
 * Journey: the operator builds a playbook of two directories, presses RUN, and watches both steps move without a reload.
 * The board saves it by itself and shows what a step's agent asks. A press on a running step goes to its session on the rack
 * page that is open, and STOP ends a second run in two presses.
 *
 * THE AGENTS ARE DOUBLES (`scripts/review_double.py`): the bridge's own engine starts a `claude` or a `codex` in each step's
 * directory, and what answers in the pane is the double's: its first turn reads the brief and ends there, so the journey says
 * `done` for it. Every route, the store, the engine and the `tldrack playbook` command are the bridge's own.
 * What the page does when an answer is refused, lost or late: `ui/tests/unit/playbooks-client.test.ts`.
 *
 * Planted break: without `pointer-events` in `PlaybookStep.vue` a press on a running step goes through to the board, and this
 * fails at that press. No component test sees that.
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import { PLAYBOOKS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, arg_session, eventually, open_page, open_rack, run_in_pane, save_directories, select_row, set_feature, snapshot, spawn_shell,
    start_rack, stop_rack, terminal_arg, watch,
} from './harness.ts';

const FERN = 'Water the fern';
const MOSS = 'Mist the moss';

describe('a playbook of two directories', { timeout: 240_000 }, () => {
    let rack: Page;
    let board: Page;
    const step = (title: string): Locator => board.locator('.step', { hasText: title });
    const press = (name: string): Promise<void> => board.getByRole('button', { name, exact: true }).click({ timeout: UI_TIMEOUT_MS });
    const shows = (title: string, text: string): Promise<void> =>
        step(title).filter({ hasText: text }).waitFor({ timeout: 45_000 });
    /** The session of the step in `directory`, once the engine started it. */
    const session_in = async (directory: string): Promise<string> => {
        let name = '';
        await eventually(`a session is in ${directory}`, async () => {
            const row = (await snapshot()).sessions.find(({ cwd, live, lineage }) => cwd === directory && live !== false && lineage);
            name = row?.session ?? '';
            return name !== '';
        }, { timeout_ms: 45_000 });
        return name;
    };

    let fern: string;
    let moss: string;
    before(async () => {
        await start_rack({ reviewer: 'double', lesson_draw: 0 });
        await spawn_shell('bystander'); // before the directories: a shell starts in the first of them
        [fern, moss] = await save_directories('fern', 'moss');
        await set_feature('playbooks', true);
        rack = await open_rack();
        await select_row(rack, 'bystander');
        board = await open_page(PLAYBOOKS_PAGE);
    });
    after(stop_rack);

    test('is built on the board, and saves itself', async () => {
        await press('+ New');
        await board.getByLabel('Playbook title').fill('Morning round');
        for (const [directory, title, instruction] of [[fern, FERN, 'Give it a cup.'], [moss, MOSS, 'Mist it twice.']] as const) {
            await press(directory);
            const details = board.getByLabel('Step details');
            await details.getByLabel('Title').fill(title);
            await details.locator('textarea').first().fill(instruction);
        }
        await board.getByLabel('Step details').getByRole('checkbox', { name: FERN }).check();
        await board.locator('.saved', { hasText: 'Saved' }).waitFor({ timeout: UI_TIMEOUT_MS });
        await board.reload();
        await step(MOSS).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await board.locator('.step').count(), 2);
        assert.equal(await board.getByLabel('Playbook title').inputValue(), 'Morning round');
    });

    test('runs from its sheet, and both steps move without a reload', async () => {
        await board.evaluate(() => Object.assign(window, { never_reloaded: true }));
        await press('RUN');
        const sheet = board.getByRole('form', { name: 'Start a run' });
        await sheet.getByLabel('Note for this run').fill('The can is outside.');
        for (const directory of [fern, moss]) await sheet.getByText(directory).waitFor({ timeout: UI_TIMEOUT_MS });
        await press('START THE RUN');

        await shows(FERN, 'running');
        await shows(MOSS, 'waiting');
        await shows(FERN, 'did not say that it is done'); // the turn that read the brief is over
        const first = await session_in(fern);
        const brief = await run_in_pane(first, ['playbook', 'brief']);
        assert.match(brief.stdout, /Give it a cup\.[\s\S]*The can is outside\./);
        assert.equal((await run_in_pane(first, ['playbook', 'ask', 'Rain water or tap water?'])).status, 0);
        await shows(FERN, 'Rain water or tap water?');
        await board.locator('.book', { hasText: 'needs you' }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal((await run_in_pane(first, ['playbook', 'done', 'One cup'])).status, 0);
        await shows(FERN, 'done');

        await shows(MOSS, 'running');
        const second = await session_in(moss);
        await step(MOSS).click();
        await eventually('the open rack page goes to its session', async () => arg_session(await terminal_arg(rack)) === second);
        await board.getByText(`${second} is open on the rack.`).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal((await run_in_pane(second, ['playbook', 'done', 'Misted'])).status, 0);
        await shows(MOSS, 'done');
        await board.locator('.run', { hasText: 'done' }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await board.evaluate(() => 'never_reloaded' in window), true);
    });

    test('is stopped in two presses, and can be edited after that', async () => {
        await press('Back to editing');
        await press('RUN');
        await press('START THE RUN');
        await board.locator('.run', { hasText: 'RUNNING' }).waitFor({ timeout: UI_TIMEOUT_MS });
        await press('STOP');
        await press('STOP? PRESS AGAIN');
        await board.locator('.run', { hasText: 'stopped' }).waitFor({ timeout: UI_TIMEOUT_MS });
        await press('Back to editing');
        await board.getByLabel('Playbook title').waitFor({ timeout: UI_TIMEOUT_MS });
        for (const page of [board, rack]) assert.deepEqual(watch(page).problems(), []);
    });
});
