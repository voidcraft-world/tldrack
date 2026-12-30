/**
 * Journey: the operator makes the last of three steps repeat from the one before it, picks another number of rounds, takes the
 * loop off and brings it back with Undo. It is there after a reload, its arrow lies under the cards, and RUN says how many
 * rounds it approves before the second press. A step inside the loop cannot be deleted, and the board says which rule that is.
 *
 * Then it runs. The second round begins once the last step asks for it, with new sessions that read what the first came to, and
 * the loop turns green. A second run asks for a round in each one it has, and ends not green. The arrow, the card and the
 * panel follow both without a reload. The agents are doubles: owned by `playbooks.e2e.ts` — see the note there.
 *
 * EVERY STATE OF A LOOP, also the ones those runs do not reach, is drawn from the contract's own runs (`looping` in
 * `playbooks-exchange.json`): the browser gets them in place of the bridge's answer to a read of one run.
 *
 * Planted breaks: when `loop_curve` in `board-model.ts` measures from the top of a card, this fails where the arrow has to be
 * under every card. When `_next_round` in `store.py` leaves the lineage of a step, it fails where the last step asks for round 2.
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import type { PlaybookListReply, PlaybookRun } from '@tldrack/schemas/playbooks.ts';
import { PLAYBOOKS_PAGE } from '../../src/config/pages.ts';
import { LOOP_RUNS } from '../playbooks-bridge.ts';
import {
    type BoardHands, UI_TIMEOUT_MS, board_hands, bridge_json, build_playbook, open_page, open_rack, save_directories, set_feature, start_rack, step_says, step_session_in, stop_rack, watch, worker_brief,
} from './harness.ts';

const MIX = 'Mix it';
const BAKE = 'Bake it';
const TASTE = 'Taste it';
const NOTE = 'Write down the recipe';

describe('a playbook that repeats two steps', { timeout: 330_000 }, () => {
    let board: Page;
    let kitchen: string;
    let { step, press, is_done, run_is } = {} as BoardHands;
    /** Every session of a step so far. */
    const sessions: string[] = [];
    /** The next session in the kitchen, which holds `title`, says that its step is done. Its brief. */
    const ends = async (title: string, ...said: string[]): Promise<string> => {
        const session = await step_session_in(kitchen, sessions);
        sessions.push(session);
        const brief = await worker_brief(session);
        assert.ok(brief.said.includes(`> ${title}\n`), `${session} is for “${title}”: ${brief.said}`);
        await step_says(session, 'done', ...said);
        return brief.said;
    };
    /** The arrow and the card of the loop's last step both say this of it. */
    const loop_is = async (text: string): Promise<void> => {
        await mark(text).waitFor({ timeout: UI_TIMEOUT_MS });
        await step(TASTE).locator('.loop-mark', { hasText: text }).waitFor({ timeout: UI_TIMEOUT_MS });
    };
    const saved = () => board.locator('.saved', { hasText: 'Saved' }).waitFor({ timeout: UI_TIMEOUT_MS });
    const mark = (text: string) => board.locator('.vue-flow__edge-labels .loop-mark', { hasText: text });

    before(async () => {
        await start_rack({ reviewer: 'double', lesson_draw: 0 });
        [kitchen] = (await save_directories('kitchen')) as [string];
        await set_feature('playbooks', true);
        await set_feature('playbook_close', false); // a name of a session that closed could be another one's
        await open_rack();
        board = await open_page(PLAYBOOKS_PAGE);
        ({ step, press, is_done, run_is } = board_hands(board));
        await build_playbook(board, 'Bake until it is right', [
            { directory: kitchen, title: MIX, instruction: 'Mix it.' },
            { directory: kitchen, title: BAKE, instruction: 'Fix what the last tasting named.', after: [MIX] },
            { directory: kitchen, title: TASTE, instruction: 'Taste it.', after: [BAKE] },
        ]);
    });
    after(stop_rack);

    test('is drawn in the panel, changed, taken off and undone, and is there after a reload', async () => {
        const loop = board.getByRole('group', { name: 'Loop' });
        await loop.getByLabel('Repeat from').selectOption({ label: BAKE });
        await mark('up to 4×').waitFor({ timeout: UI_TIMEOUT_MS });
        await loop.getByLabel('Rounds, at most').selectOption('3');
        await mark('up to 3×').waitFor({ timeout: UI_TIMEOUT_MS });
        await press('Take the loop off');
        await mark('up to').waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await press('Undo');
        await mark('up to 3×').waitFor({ timeout: UI_TIMEOUT_MS });
        await saved();
        await board.reload();
        await mark('up to 3×').waitFor({ timeout: UI_TIMEOUT_MS });
        await board.getByLabel(`${TASTE} back to ${BAKE}, up to 3×`).waitFor({ state: 'attached', timeout: UI_TIMEOUT_MS });
    });

    test('its arrow runs under the cards, and the keyboard selects it and takes it off', async () => {
        const lane = (await mark('up to 3×').boundingBox())!;
        for (const title of [BAKE, TASTE]) {
            const card = (await step(title).boundingBox())!;
            assert.ok(lane.y > card.y + card.height, `the arrow at ${lane.y} is under “${title}”, which ends at ${card.y + card.height}`);
        }
        await board.locator('[data-line^="again:"]').focus();
        await board.keyboard.press('Enter');
        await board.getByText(`“${BAKE}” to “${TASTE}” can repeat, up to 3 rounds.`).waitFor({ timeout: UI_TIMEOUT_MS });
        await board.keyboard.press('Delete');
        await mark('up to').waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await board.keyboard.press('ControlOrMeta+z');
        await mark('up to 3×').waitFor({ timeout: UI_TIMEOUT_MS });
    });

    test('a step that the loop needs stays, with the rule it would break', async () => {
        await step(BAKE).click();
        await press('Delete');
        await board.getByRole('alert').getByText(`Repeat from, in “${TASTE}”: names a step of this playbook`).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await board.locator('.step').count(), 3);
    });

    test('RUN says how many rounds it approves before anything starts', async () => {
        await press('RUN');
        const sheet = board.getByRole('form', { name: 'Start a run' });
        await sheet.getByText('Starting this run approves all 3.').waitFor({ timeout: UI_TIMEOUT_MS });
        await sheet.getByRole('button', { name: 'Cancel' }).click();
    });

    test('its last step asks for a second round, which starts new sessions and turns the loop green', async () => {
        await press('RUN');
        await press('START THE RUN');
        await ends(MIX, 'Mixed.');
        await ends(BAKE, 'Baked for an hour.');
        await loop_is('ROUND 1 / 3');
        assert.match(await ends(TASTE, 'The crust is burnt.', '--again'), /This step ends a loop, now in round 1 of 3\./);
        await loop_is('ROUND 2 / 3');
        const brief = await ends(BAKE, 'Baked for half an hour.');
        for (const said of ['This is round 2 of 3.', '(done): Baked for an hour.', '(done): The crust is burnt.']) assert.ok(brief.includes(said), `${said} is not in: ${brief}`);
        await ends(TASTE, 'It is right.');
        await loop_is('GREEN · ROUND 2 / 3');
        await run_is('done');
        await step(TASTE).click();
        const rounds = board.locator('.round');
        assert.deepEqual(await rounds.locator('strong').allTextContents(), ['Round 2', 'Round 1']);
        assert.deepEqual(await rounds.locator('.result').allTextContents(), ['It is right.', 'The crust is burnt.']);
        assert.equal(new Set(sessions).size, 5);
    });

    test('a loop that used all its rounds ends as not green, and the step after it is told', async () => {
        await press('Back to editing');
        await press(kitchen);
        const details = board.getByLabel('Step details');
        await details.getByLabel('Title').fill(NOTE);
        await details.getByLabel('Instruction').fill('Write it down.');
        await details.getByRole('checkbox', { name: TASTE }).check();
        await step(TASTE).click();
        await board.getByRole('group', { name: 'Loop' }).getByLabel('Rounds, at most').selectOption('2');
        await saved();
        await press('RUN');
        await press('START THE RUN');
        await ends(MIX, 'Mixed.');
        for (const round of [1, 2]) {
            await ends(BAKE, `Bake ${round}.`);
            await ends(TASTE, `Burnt ${round}.`, '--again');
        }
        await loop_is('2 rounds, not green');
        assert.match(await ends(NOTE, 'Written down.'), /NOT GREEN after all its 2 rounds/);
        await is_done(NOTE);
        await run_is('done');
    });

    test('each run of the contract shows its round on the board, and its past rounds in the panel', async () => {
        const playbook = (await bridge_json<PlaybookListReply>('/playbooks')).playbooks[0]!.id;
        let run: PlaybookRun;
        const page = await board.context().newPage();
        watch(page);
        await page.route((url) => url.pathname === '/playbooks' && url.searchParams.has('run'), (route) => route.fulfill({ json: { run } }));
        for (const [at, text] of ['up to 4×', 'ROUND 2 / 4', 'GREEN · ROUND 3 / 4', 'STOPPED · ROUND 2 / 4', '4 rounds, not green'].entries()) {
            run = { ...LOOP_RUNS[at]!, playbook };
            await page.goto('about:blank');
            await page.goto(new URL(`${PLAYBOOKS_PAGE}#run=${run.id}`, board.url()).href);
            const marks = [page.locator('.vue-flow__edge-labels'), page.locator('.step', { hasText: 'Taste it' })];
            const inks = await Promise.all(
                marks.map((at_it) => at_it.locator('.loop-mark', { hasText: text }).evaluate((mark) => getComputedStyle(mark).color, null, { timeout: UI_TIMEOUT_MS }))
            );
            assert.equal(inks[1], inks[0], `“${text}” has one color on the arrow and another on the card`);
            await page.locator('.step', { hasText: 'Fix what is wrong' }).click();
            assert.equal(await page.locator('.round').count(), run.loops![0]!.round);
        }
        const first = page.locator('.round').last();
        const inside = first.getByText('Heat the oven');
        assert.equal(await inside.isVisible(), false);
        await first.locator('summary').focus();
        await page.keyboard.press('Enter');
        await inside.waitFor({ timeout: UI_TIMEOUT_MS });
        await page.close();
    });
});
