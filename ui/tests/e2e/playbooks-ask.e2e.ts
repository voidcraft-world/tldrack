/**
 * Journey: a playbook runs, and the operator wants one thing more this once. They ask for it under the board, in their own words.
 * Two presses start a session whose terminal opens right there, and what they type reaches it. It proposes a step between the two
 * of the run, thinks better of it and proposes again in the same place: one ghost, never two. ADD TO THIS RUN makes that ghost a
 * step of the run alone. Its session starts once the step before it is done, reads what the operator approved, and the last step
 * waits for it. The playbook is still at version 1. Then the run is over, and the same session proposes the step for good:
 * APPROVE on its ghost makes version 2.
 *
 * THE AGENTS ARE DOUBLES, as in `playbooks.e2e.ts`: what they propose and say the journey types into their panes. The rule of
 * what joins: `schemas/tests/playbooks.test.ts`. A refused or lost press: `ui/tests/unit/playbooks-client.test.ts`.
 *
 * Planted breaks: with `join` leaving out the steps that are to wait (`playbooks/wire.py` `joined`) this fails when the last step
 * starts too early, and with the bare session name in `chat-terminal.ts` at the frame's address.
 */
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { PLAYBOOKS_PAGE } from '../../src/config/pages.ts';
import {
    type BoardHands, UI_TIMEOUT_MS, board_hands, bridge_json, build_playbook, eventually, open_page, run_in_pane, save_directories,
    set_feature, start_rack, step_says, step_session_in, stop_rack, type_in_terminal, watch, worker_brief,
} from './harness.ts';

const FERN = 'Water the fern';
const MOSS = 'Mist the moss';
const WEED = 'Weed the bed';

type Body = { steps: ({ id: string; after: string[] } & Record<string, unknown>)[] } & Record<string, unknown>;

describe('a step that is asked for while the playbook runs', { timeout: 180_000 }, () => {
    let board: Page;
    let { step, press, shows, is_done, run_is } = {} as BoardHands;
    let [fern, moss, bed]: string[] = [];
    let asked: string;
    let watering: string;
    let playbook: string;
    const ghosts = () => board.locator('.ghost');
    const version = async () => (await bridge_json<{ playbook: { rev: number; body: Body } }>(`/playbooks?id=${playbook}`)).playbook;
    /** `asked` proposes the playbook with one more step between its two, and says what `propose` printed. */
    const proposes = async (instruction: string, ...how: string[]): Promise<string> => {
        const { rev, body } = await version();
        const [first, last] = body.steps as [Body['steps'][0], Body['steps'][0]];
        const weed = { id: 'weed', kind: 'agent', title: WEED, directory: bed, instruction, after: [first.id] };
        const written = { id: playbook, if_rev: rev, body: { ...body, steps: [first, { ...last, after: [first.id, 'weed'] }, weed] } };
        const { status, stdout, stderr } = await run_in_pane(asked, ['playbook', 'propose', '-', ...how], { stdin: JSON.stringify(written) });
        assert.equal(status, 0, stderr);
        return /DRAFT-[0-9a-f]{8}/.exec(stdout)![0];
    };

    before(async () => {
        await start_rack({ reviewer: 'double' });
        [fern, moss, bed] = await save_directories('fern', 'moss', 'bed');
        await set_feature('playbooks', true);
        board = await open_page(PLAYBOOKS_PAGE);
        ({ step, press, shows, is_done, run_is } = board_hands(board));
        await build_playbook(board, 'Morning round', [
            { directory: fern!, title: FERN, instruction: 'Give it a cup.' },
            { directory: moss!, title: MOSS, instruction: 'Mist it twice.', after: [FERN] },
        ]);
        playbook = (await bridge_json<{ playbooks: { id: string }[] }>('/playbooks')).playbooks[0]!.id;
        await press('RUN');
        await press('START THE RUN');
        watering = await step_session_in(fern!);
        await worker_brief(watering);
    });
    after(stop_rack);

    test('ASK starts a session, and its terminal is under the board and takes what is typed', async () => {
        await press('ASK FOR A CHANGE');
        const form = board.getByRole('form', { name: 'Ask about this playbook' });
        await form.getByLabel('What do you want to know or change').fill('Just this once, weed the bed before you mist.');
        await press('START A SESSION');
        await press('START IT? PRESS AGAIN');
        const frame = board.locator('.chat iframe');
        await frame.waitFor({ timeout: UI_TIMEOUT_MS });
        const arg = new URL((await frame.getAttribute('src'))!).searchParams.get('arg')!;
        assert.match(arg, /^attach:/);
        asked = arg.slice('attach:'.length);
        const { command, status } = await worker_brief(asked);
        assert.deepEqual([command, status], ['tldrack playbook guide', 0]);
        await type_in_terminal(board, (await (await frame.elementHandle())!.contentFrame())!, 'echo left half only > said');
        // The double runs what is typed there, in the directory that it was started in.
        await eventually('the session got what was typed under the board', async () => existsSync(join(fern!, 'said')));
    });

    test('its draft is a ghost on the run, and one made over takes the place of the first', async () => {
        const first = await proposes('Pull every weed.');
        await ghosts().filter({ hasText: 'Pull every weed.' }).waitFor({ timeout: UI_TIMEOUT_MS });
        await proposes('Pull the weeds of the left half.', '--replaces', first);
        await ghosts().filter({ hasText: 'left half' }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await ghosts().count(), 1);
        await board.locator('.proposal', { hasText: `${MOSS} will wait for it.` }).waitFor({ timeout: UI_TIMEOUT_MS });
    });

    test('approved for this run it is a step of it alone, starts in its turn, and the last one waits for it', async () => {
        await press('ADD TO THIS RUN');
        await shows(WEED, 'waiting');
        assert.equal(await ghosts().count(), 0);
        await step_says(watering, 'done', 'Watered.');
        await is_done(FERN);
        const weeding = await step_session_in(bed!);
        await shows(MOSS, 'waiting');
        const brief = await worker_brief(weeding);
        assert.ok(brief.said.includes('Pull the weeds of the left half.') && brief.said.includes('Watered.'), brief.said);
        await step_says(weeding, 'done', 'Weeded.');
        const misting = await step_session_in(moss!);
        await worker_brief(misting);
        await step_says(misting, 'done', 'Misted.');
        await run_is('done');
        const { rev, body } = await version();
        assert.deepEqual([rev, body.steps.length], [1, 2]);
    });

    test('the same session proposes it for good, and APPROVE on the ghost makes the next version', async () => {
        await press('Back to editing');
        await proposes('Weed the bed every time.');
        await ghosts().filter({ hasText: 'every time' }).waitFor({ timeout: UI_TIMEOUT_MS });
        await press('APPROVE ALL 2');
        await board.getByText('Accepted as version 2.').waitFor({ timeout: UI_TIMEOUT_MS });
        await step(WEED).waitFor({ timeout: UI_TIMEOUT_MS });
        const { rev, body } = await version();
        assert.deepEqual([rev, body.steps.map(({ title }) => title)], [2, [FERN, MOSS, WEED]]);
        assert.deepEqual(watch(board).problems(), []);
    });
});
