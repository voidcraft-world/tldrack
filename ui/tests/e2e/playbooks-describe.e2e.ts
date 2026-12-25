/**
 * Journey: the operator describes a procedure in their own words, in several lines. Two presses start one session, whose first
 * prompt names the file that keeps those words. It proposes a playbook, which opens on the board as a draft; ACCEPT makes that
 * very text a playbook. Until the draft comes the page names the session and says that it waits for answers, also after a reload.
 * A second session proposes a change that takes ASK FIRST off. The board marks it, EDIT FIRST puts it back,
 * and the version that is kept is the operator's. Nothing but the two sessions was started.
 *
 * THE AGENT IS A DOUBLE (`scripts/review_double.py`): the bridge starts it with the request it wrote, and it runs the first command
 * that request names. What it proposes the journey types into its pane. The words of the request: `bridge/tests/test_playbook_ask.py`.
 * What the page does with a refusal or a lost answer: `ui/tests/unit/playbooks-client.test.ts`.
 *
 * Planted breaks: with `NEW_FROM_BRIEF` naming no guide (`playbooks/ask.py`) this fails at the first command, and with `accept`
 * storing anything but the draft's own body (`playbooks/store.py`) at the comparison after ACCEPT.
 */
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { PLAYBOOKS_PAGE } from '../../src/config/pages.ts';
import {
    type BoardHands, UI_TIMEOUT_MS, board_hands, bridge_json, briefed_sessions, current_rack, eventually, finish_turn, open_page, run_in_pane,
    save_directories, set_feature, snapshot, start_rack, step_sessions, stop_rack, watch, worker_brief,
} from './harness.ts';

const WORDS = 'Every Friday I do the pots.\n\n- first the fern gets water\n- then I look at it myself';
const FERN = 'Water the fern';
const LOOK = 'Look at the fern';

describe('a playbook that is described, proposed and accepted', { timeout: 150_000 }, () => {
    let board: Page;
    let { step, press } = {} as BoardHands;
    let fern: string;

    const body_now = async (query: string): Promise<{ steps: Record<string, unknown>[] } & Record<string, unknown>> => {
        const { playbook, draft } = await bridge_json<Record<string, { body: never } | undefined>>(`/playbooks?${query}`);
        return (playbook ?? draft)!.body;
    };
    const listed = () => bridge_json<{ playbooks: { id: string; rev: number }[]; drafts: { id: string }[] }>('/playbooks');
    /** Describe `about` in two presses: the session that was started. */
    const describe_it = async (about: string, change?: string): Promise<string> => {
        const form = board.getByRole('form', { name: 'Describe a playbook' });
        if (!(await form.isVisible())) await press('DESCRIBE IT');
        await form.getByLabel('What do you do').fill(about);
        if (change) await form.getByLabel('Write').selectOption({ label: `A change to ${change}` });
        await press('START A SESSION');
        await press('START IT? PRESS AGAIN');
        const said = await form.getByRole('status').filter({ hasText: 'has started' }).innerText({ timeout: UI_TIMEOUT_MS });
        await press('Close');
        return said.split(' ')[0]!;
    };
    /** What the agent of `session` proposes, and the draft opened on the board. */
    const proposes = async (session: string, written: object): Promise<string> => {
        const { status, stderr } = await run_in_pane(session, ['playbook', 'propose', '-'], { stdin: JSON.stringify(written) });
        assert.equal(status, 0, stderr);
        await board.locator('.book.draft', { hasText: `by ${session}` }).click({ timeout: UI_TIMEOUT_MS });
        await board.locator('.bar', { hasText: 'DRAFT' }).waitFor({ timeout: UI_TIMEOUT_MS });
        return (await listed()).drafts[0]!.id;
    };

    before(async () => {
        await start_rack({ reviewer: 'double' });
        [fern] = (await save_directories('fern')) as [string];
        await set_feature('playbooks', true);
        board = await open_page(PLAYBOOKS_PAGE);
        ({ step, press } = board_hands(board));
    });
    after(stop_rack);

    test('two presses start a session that is told to read the guide, and names the file with every word', async () => {
        const session = await describe_it(WORDS);
        // The form is closed, and the page still says who writes: also when it is opened again, and until the draft comes.
        const writer = board.locator('.writer', { hasText: session });
        await writer.getByRole('button', { name: `Open ${session}` }).waitFor({ timeout: UI_TIMEOUT_MS });
        // Once the double has said that its own turn is over.
        const { command, status } = await worker_brief(session);
        assert.deepEqual([command, status], ['tldrack playbook guide', 0]);
        await eventually('the double ended its turn', async () => (await snapshot()).sessions.some((row) => row.session === session && row.state === 'free'));
        await finish_turn(session, 'Two are yours:\n\n- [ ] Which pot comes first?\n- [ ] How much water does it get?');
        await writer.getByText('waits for your answers').waitFor({ timeout: UI_TIMEOUT_MS });
        await board.reload();
        await writer.getByText('waits for your answers').waitFor({ timeout: UI_TIMEOUT_MS });
        const kept = join(current_rack().root, 'state', 'plan-asks');
        assert.deepEqual(readdirSync(kept).map((name) => readFileSync(join(kept, name), 'utf8')), [`${WORDS}\n`]);

        const draft = await proposes(session, {
            format: 'tldrack-playbook/1',
            title: 'Friday pots',
            steps: [
                { id: 'fern', kind: 'agent', title: FERN, directory: fern, instruction: 'Give it a cup.\n\tNot more — it is small.', ask_first: true },
                { id: 'look', kind: 'you', title: LOOK, after: ['fern'] },
            ],
        });
        await writer.waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        const shown = JSON.stringify(await body_now(`draft=${draft}`));
        await step(LOOK).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await board.getByRole('button', { name: 'RUN', exact: true }).count(), 0);
        await press('ACCEPT');
        await board.getByText('It runs when you press RUN.').waitFor({ timeout: UI_TIMEOUT_MS });
        const { playbooks, drafts } = await listed();
        assert.deepEqual([playbooks.length, drafts], [1, []]);
        assert.equal(JSON.stringify(await body_now(`id=${playbooks[0]!.id}`)), shown);
    });

    test('a change is marked where it is, and EDIT FIRST keeps what the operator made of it', async () => {
        const session = await describe_it('Give it two cups.', 'Friday pots');
        await worker_brief(session);
        const { id } = (await listed()).playbooks[0]!;
        const body = await body_now(`id=${id}`);
        await proposes(session, { id, if_rev: 1, body: { ...body, steps: [{ ...body.steps[0], instruction: 'Give it two cups.', ask_first: false }, body.steps[1]] } });
        await step(FERN).locator('.change', { hasText: 'Changed' }).waitFor({ timeout: UI_TIMEOUT_MS });
        for (const line of ['ASK FIRST is taken off.', 'The instruction is changed.']) await board.locator('.touched', { hasText: line }).waitFor({ timeout: UI_TIMEOUT_MS });
        await press('EDIT FIRST');
        await step(FERN).click({ timeout: UI_TIMEOUT_MS });
        await board.getByRole('checkbox', { name: 'ASK FIRST' }).check({ timeout: UI_TIMEOUT_MS });
        await press('ACCEPT AS EDITED');
        await board.getByText('Accepted as version 2.').waitFor({ timeout: UI_TIMEOUT_MS });
        const [first] = (await body_now(`id=${id}`)).steps;
        assert.deepEqual([first!.instruction, first!.ask_first], ['Give it two cups.', true]);

        assert.equal(briefed_sessions().length, 2);
        assert.deepEqual(await step_sessions(), []);
        assert.deepEqual(watch(board).problems(), []);
    });
});
