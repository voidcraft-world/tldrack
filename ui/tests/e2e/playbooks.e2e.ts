/**
 * Journey: the operator builds a playbook on the board, two directories side by side and a third step after both, presses RUN
 * with a note, and watches the steps move without a reload. What other sessions report starts no read. One agent asks: its question is on the board, and a press opens its
 * session on the rack page that is open. There its row has the step's title and a mark, which leads back to the run, and its
 * terminal lists the playbook, which opens in the editor with the pane's directory marked. The bridge restarts while one
 * step is done, one is at work and one waits, and each step still starts once. The third gets both result lines. In a second run a session from before the restart holds its directory until it is closed. The switch goes off under
 * that run, which takes the board, the marks and the rack's button away, and once it is on again STOP ends the run in two
 * presses. At the end one directory gets a skill of its own: a step there is offered it, one somewhere else is not, and RUN says
 * when a step names it where it is not. By then the sessions of the first
 * run's later steps have closed by themselves. In between the playbook is archived and brought back, and last it is deleted.
 *
 * THE AGENTS ARE DOUBLES (`scripts/review_double.py`): the bridge's own engine starts a `claude` or a `codex` in each step's
 * directory, and what answers in the pane is the double's: its first turn reads the brief and ends there, and what it says
 * after that the journey types into its pane. Every route, the store, the engine and the `tldrack playbook` command are the
 * bridge's own. What the page does when an answer is refused, lost or late: `ui/tests/unit/playbooks-client.test.ts`. A bridge
 * that dies between a claim and its session: `bridge/tests/test_playbook_engine.py`.
 *
 * Planted breaks: without `pointer-events` in `PlaybookStep.vue` a press on a running step goes through to the board, and this
 * fails at that press. When the engine spawns the session of each running step again as it starts (`engine.py` `_loop`), it
 * fails after the restart. Without the note or the earlier results in `brief.py`, it fails at the brief that lacks them.
 */
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, describe, test } from 'node:test';
import type { Page, Request } from 'playwright';
import { PLAYBOOKS_PAGE } from '../../src/config/pages.ts';
import { POLL_MS } from '../../src/playbooks/playbooks-client.ts';
import {
    type BoardHands, NOBODY_THERE, UI_TIMEOUT_MS, arg_session, board_hands, bridge_json, briefed_sessions, build_playbook, close_session, come_back, eventually, open_page, open_rack,
    restart_bridge, review_double, run_in_pane, save_directories, select_row, session_lineage, set_feature, spawn_shell, stale_secret, start_rack,
    step_says, step_session_in, step_sessions, stop_rack, terminal_arg, terminal_ready, watch, worker_brief,
} from './harness.ts';

const FERN = 'Water the fern';
const MOSS = 'Mist the moss';
const DIARY = 'Write the diary';
const NOTE = 'The can is outside.';

/** What a page may meet once the journey takes the switch away: a read before the page has seen it. A restart's: `harness.ts`. */
const SWITCHED_OFF = /status of 503 .*\/playbooks(\?[^)]*)?\)$|GET \S*\/playbooks(\?\S*)?: 503$/;
const STALE_SECRET = stale_secret('/playbooks/action');

describe('a playbook of two directories and a step after both', { timeout: 330_000 }, () => {
    let rack: Page;
    let board: Page;
    let { step, press, shows, is_done, run_is } = {} as BoardHands;
    /** Flip the feature, and come back to both open pages: each reads its switch again then. */
    const switch_to = async (on: boolean): Promise<void> => {
        await set_feature('playbooks', on);
        for (const page of [board, rack]) await come_back(page);
    };

    let fern: string;
    let moss: string;
    let diary: string;
    /** The first run's sessions: fern, moss, diary. */
    const first_run: string[] = [];
    /** The second run's in fern. */
    let again: string;
    before(async () => {
        await start_rack({ reviewer: 'double', lesson_draw: 0 });
        await spawn_shell('bystander'); // before the directories: a shell starts in the first of them
        [fern, moss, diary] = (await save_directories('fern', 'moss', 'diary')) as [string, string, string];
        await set_feature('playbooks', true);
        rack = await open_rack();
        await select_row(rack, 'bystander');
        board = await open_page(PLAYBOOKS_PAGE);
        ({ step, press, shows, is_done, run_is } = board_hands(board));
    });
    after(stop_rack);

    test('is built on the board, and saves itself', async () => {
        await build_playbook(board, 'Morning round', [
            { directory: fern, title: FERN, instruction: 'Give it a cup.' },
            { directory: moss, title: MOSS, instruction: 'Mist it twice.' },
            { directory: diary, title: DIARY, instruction: 'Say how both are.', after: [FERN, MOSS] },
        ]);
        await board.reload();
        await step(DIARY).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await board.locator('.step').count(), 3);
        for (const before of [FERN, MOSS]) await board.getByLabel(`${before} before ${DIARY}`).waitFor({ state: 'attached', timeout: UI_TIMEOUT_MS });
        assert.equal(await board.getByLabel('Playbook title').inputValue(), 'Morning round');
    });

    test('RUN starts both sessions, each in its own directory and with the note in its brief', async () => {
        await board.evaluate(() => Object.assign(window, { never_reloaded: true }));
        await press('RUN');
        const sheet = board.getByRole('form', { name: 'Start a run' });
        await sheet.getByLabel('Note for this run').fill(NOTE);
        for (const directory of [fern, moss, diary]) await sheet.getByText(directory).waitFor({ timeout: UI_TIMEOUT_MS });
        review_double.hold(true); // no agent says a word yet: else `running` is over before a slow page has read it
        await press('START THE RUN');

        await Promise.all([shows(FERN, 'running'), shows(MOSS, 'running'), shows(DIARY, 'waiting')]);
        first_run.push(await step_session_in(fern), await step_session_in(moss));
        review_double.hold(false);
        const [of_fern, of_moss] = await Promise.all(first_run.map(worker_brief));
        for (const [brief, own, other] of [[of_fern!, 'Give it a cup.', 'Mist it twice.'], [of_moss!, 'Mist it twice.', 'Give it a cup.']] as const) {
            assert.deepEqual([brief.command, brief.status], ['tldrack playbook brief', 0], brief.said);
            assert.ok(brief.said.includes(NOTE) && brief.said.includes(own) && !brief.said.includes(other), brief.said);
        }
        // The turn that read the brief is over, and that settles nothing.
        await Promise.all([shows(FERN, 'did not say that it is done'), shows(MOSS, 'did not say that it is done')]);
    });

    test('what other sessions report starts no read on the board', async () => {
        let reads = 0;
        const count = (request: Request): void => void (reads += Number(new URL(request.url()).pathname === '/playbooks' && request.method() === 'GET' && !request.url().includes('?')));
        board.on('request', count);
        const began = Date.now();
        for (let n = 0; Date.now() - began < 6_000; n++) {
            await bridge_json(`/hook?event=${n % 2 ? 'Stop' : 'UserPromptSubmit'}&session=bystander`, { method: 'POST', body: '{}' });
            await new Promise((go) => setTimeout(go, 200));
        }
        board.off('request', count);
        const polls = Math.ceil((Date.now() - began) / POLL_MS) + 1;
        assert.ok(reads <= polls, `${reads} reads of the list, where its own poll makes ${polls} at most`);
    });

    test('a question is on the board, and a press opens the session that asks', async () => {
        const [asking] = first_run as [string];
        await step_says(asking, 'ask', 'Rain water or tap water?');
        await shows(FERN, 'Rain water or tap water?');
        await board.locator('.book', { hasText: 'needs you' }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await step(MOSS).filter({ hasText: 'Rain water' }).count(), 0);
        await step(FERN).click();
        await eventually('the open rack page goes to its session', async () => arg_session(await terminal_arg(rack)) === asking);
        await board.getByText(`${asking} is open on the rack.`).waitFor({ timeout: UI_TIMEOUT_MS });
    });

    test('on the rack the sessions of the run have their steps’ titles, and the mark on one goes back to its board', async () => {
        await eventually('only the steps’ sessions are marked', async () => (await rack.getByRole('button', { name: /^Playbook step of/ }).count()) === 2);
        const head = rack.locator('.row--session', { has: rack.getByRole('button', { name: "Playbook 'Morning round', 0 of 3 steps done" }) });
        await head.waitFor({ timeout: UI_TIMEOUT_MS });
        const under = await rack.locator('.rack__list .row--child .row__name').allInnerTexts();
        assert.deepEqual(under.map((name) => name.trim()).sort(), [MOSS, FERN].sort());
        const row = rack.locator('.row--session', { has: rack.locator('.row__name', { hasText: MOSS }) });
        const pages = rack.context().pages().length;
        const inline = rack.locator('.rack-window__board');
        await head.locator('.row__name').click({ timeout: UI_TIMEOUT_MS });
        await inline.locator('.run', { hasText: 'RUNNING' }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await inline.locator('.bar strong').innerText(), 'Morning round');
        assert.equal(await rack.locator('.rack-window__term').isVisible(), false);
        assert.equal(await rack.locator('.canvas').count(), 0);
        await row.getByRole('button', { name: "Playbook step of 'Morning round'" }).click({ timeout: UI_TIMEOUT_MS });
        await inline.locator('.details h3', { hasText: MOSS }).waitFor({ timeout: UI_TIMEOUT_MS });
        await inline.locator('.step', { hasText: FERN }).click({ timeout: UI_TIMEOUT_MS });
        await inline.locator('.details h3', { hasText: FERN }).waitFor({ timeout: UI_TIMEOUT_MS });
        await inline.locator('.visit').click({ timeout: UI_TIMEOUT_MS });
        await inline.waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        assert.equal(arg_session(await terminal_arg(rack)), first_run[0]);
        assert.equal(rack.context().pages().length, pages);
    });

    test('the terminal lists the playbook as running, and opens it in the one PLAYBOOKS window with its directory marked', async () => {
        const terminal = await terminal_ready(rack, first_run[0]!);
        const pick = async (): Promise<void> => {
            await terminal.getByRole('button', { name: 'PLAYBOOKS', exact: true }).click({ timeout: UI_TIMEOUT_MS });
            await terminal.getByRole('button', { name: 'Morning round, running' }).click({ timeout: UI_TIMEOUT_MS });
        };
        const opened = rack.waitForEvent('popup', { timeout: UI_TIMEOUT_MS });
        await pick();
        const sent = await opened;
        await sent.locator('.run', { hasText: 'RUNNING' }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await sent.locator('.bar strong').innerText(), 'Morning round');
        await sent.locator('.step', { hasText: FERN }).getByText('Your pane').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await sent.locator('.step .your-pane').count(), 1);

        // Again from the terminal: the same window, which only hears a new hash.
        await sent.evaluate(() => Object.assign(window, { same_window: true }));
        const pages = rack.context().pages().length;
        await pick();
        await eventually('the address is taken', async () => new URL(sent.url()).hash === '');
        assert.equal(await sent.evaluate(() => 'same_window' in window), true);
        assert.equal(rack.context().pages().length, pages);
        assert.equal((await step_sessions()).length, 2); // it only showed what runs
        await sent.close();
    });

    test('a restart of the bridge starts nothing twice, and the third step gets both results', async () => {
        const [first, second] = first_run as [string, string];
        await step_says(first, 'done', 'One cup of rain water');
        await is_done(FERN);
        for (const page of [board, rack]) assert.deepEqual(watch(page).problems(), []);

        const lineages = await Promise.all(first_run.map(session_lineage));
        await restart_bridge();
        assert.deepEqual(await Promise.all(first_run.map(session_lineage)), lineages);
        review_double.hold(true);
        await step_says(second, 'done', 'Misted twice');
        await Promise.all([is_done(MOSS), shows(DIARY, 'running')]); // on the page that was open all along
        const third = await step_session_in(diary);
        review_double.hold(false);
        first_run.push(third);
        const { said } = await worker_brief(third);
        for (const line of [NOTE, `${FERN} (done): One cup of rain water`, `${MOSS} (done): Misted twice`]) assert.ok(said.includes(line), said);
        await step_says(third, 'done', 'Both are well');
        await is_done(DIARY);
        await run_is('done');
        assert.deepEqual((await step_sessions()).map(({ session }) => session).sort(), [...first_run].sort());
        assert.deepEqual(briefed_sessions(), [...first_run].sort());
        assert.equal(await board.evaluate(() => 'never_reloaded' in window), true);
    });

    test('a session that the restarted bridge has not heard from holds its directory until it is closed', async () => {
        const [quiet] = first_run as [string];
        await press('Back to editing');
        await press('RUN');
        await press('START THE RUN');
        await run_is('RUNNING');
        await shows(FERN, 'the rack cannot tell whether it still works');
        const lineage = await session_lineage(quiet);
        await close_session(quiet);
        await shows(FERN, 'did not say that it is done'); // it ran, and its first turn is over
        again = await step_session_in(fern);
        assert.notEqual(await session_lineage(again), lineage); // the name may well be the old one's
    });

    test('with the switch off the page says so, the rack has no button, and an agent is refused', async () => {
        const buttons = rack.getByRole('group', { name: 'View controls' }).getByRole('button', { name: 'PLAYBOOKS' });
        await buttons.waitFor({ timeout: UI_TIMEOUT_MS });
        await switch_to(false);
        await board.getByText('Playbooks are off.').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await board.locator('.step').count(), 0);
        await buttons.waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await eventually('no row leads to a board', async () => (await rack.locator('button.row__role-mark').count()) === 0);
        const refused = await run_in_pane(again, ['playbook', 'done', 'One more cup']);
        assert.equal(refused.status, 1);
        assert.match(refused.stderr, /playbooks are off/);
    });

    test('with it on again the run is still there, is stopped in two presses, and can be edited after that', async () => {
        await switch_to(true);
        await run_is('RUNNING');
        await shows(FERN, 'did not say that it is done'); // the refused `done` settled nothing
        await press('STOP');
        await press('STOP? PRESS AGAIN');
        await run_is('stopped');
        await press('Back to editing');
        await board.getByLabel('Playbook title').waitFor({ timeout: UI_TIMEOUT_MS });
    });

    test('it is archived in two presses, and BRING BACK returns it with its steps', async () => {
        await press('Archive');
        await press('ARCHIVE? PRESS AGAIN');
        await board.locator('.book').waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await board.reload();
        await press('Archived · 1');
        await press('BRING BACK');
        await step(DIARY).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await board.locator('.step').count(), 3);
        assert.equal(await board.getByLabel('Playbook title').inputValue(), 'Morning round');
        assert.equal(await board.locator('.archived').count(), 0);
    });

    test('a step is offered the skills of its own directory, and RUN says when one is not there', async () => {
        mkdirSync(join(moss, '.claude/skills/mist-well'), { recursive: true });
        writeFileSync(join(moss, '.claude/skills/mist-well/SKILL.md'), '---\ndescription: Mist it from below.\n---\n');
        const details = board.getByLabel('Step details');
        const directory = details.getByLabel('Directory');
        const offer = details.getByLabel('Add a skill');
        await step(MOSS).click({ timeout: UI_TIMEOUT_MS });
        await offer.locator('option', { hasText: 'mist-well · Mist it from below.' }).waitFor({ state: 'attached', timeout: UI_TIMEOUT_MS });
        const asked = board.waitForResponse((reply) => reply.url().includes('/playbooks/skills'), { timeout: UI_TIMEOUT_MS });
        await directory.selectOption(diary);
        assert.deepEqual(((await (await asked).json()) as { skills: unknown[] }).skills, []);
        await offer.waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await directory.selectOption(moss);
        await offer.selectOption('mist-well', { timeout: UI_TIMEOUT_MS });
        assert.equal(await details.getByLabel('Skills').inputValue(), 'mist-well');
        await directory.selectOption(diary);
        await press('RUN');
        await press('START THE RUN');
        await board.getByText(`/mist-well (${MOSS})`).waitFor({ timeout: UI_TIMEOUT_MS });
        await run_is('RUNNING');
        await press('STOP');
        await press('STOP? PRESS AGAIN');
        await run_is('stopped');
    });

    test('the sessions of the steps that are done are closed without a press, and no other', async () => {
        // Not the first run's first one: the journey closed it, for its step was done before this bridge began.
        const done = first_run.slice(1);
        await select_row(rack, 'bystander'); // one that is open in a terminal stays
        const there = async () => (await step_sessions()).map(({ session }) => session);
        const gone = async () => !(await there()).some((name) => done.includes(name));
        await eventually('they are closed a minute after their last turn', gone, { timeout_ms: 100_000, every_ms: 1000 });
        assert.ok((await there()).includes(again), 'the step that never said done keeps its session');
    });

    test('it is deleted in two presses with every run it had, and a reload does not bring it back', async () => {
        for (const { session } of await step_sessions()) await close_session(session); // one at work would keep it here
        await press('Back to editing');
        await press('Delete playbook');
        await press('DELETE? PRESS AGAIN');
        for (const look of ['at once', 'after a reload']) {
            if (look === 'after a reload') await board.reload();
            await board.getByText('No playbooks yet.').waitFor({ timeout: UI_TIMEOUT_MS });
            assert.equal(await board.locator('.book, .archived').count(), 0, look);
        }
    });

    test('parallel runs start two agents in one directory and STOP targets the selected run after reload', async () => {
        await build_playbook(board, 'Watering reports', [{ directory: fern, title: FERN, instruction: 'Report each watering.' }]);
        await press('Parallel');
        const sessions: string[] = [];
        for (const [button, note] of [['RUN', 'North'], ['Run another', 'South']] as const) {
            await press(button);
            await board.getByLabel('Note for this run').fill(note);
            await press('START THE RUN');
            sessions.push(await step_session_in(fern, sessions));
            assert.ok((await worker_brief(sessions.at(-1)!)).said.includes(note));
        }
        await board.reload();
        const active = board.getByRole('group', { name: 'Active runs' });
        await active.getByRole('button', { name: /North/ }).click({ timeout: UI_TIMEOUT_MS });
        await active.locator('[aria-pressed=true]', { hasText: 'North' }).waitFor({ timeout: UI_TIMEOUT_MS });
        await press('STOP');
        await press('STOP? PRESS AGAIN');
        await press('Back to live run');
        await active.locator('[aria-pressed=true]', { hasText: 'South' }).waitFor({ timeout: UI_TIMEOUT_MS });
        await run_is('RUNNING');
        assert.equal(await active.getByRole('button').count(), 1);
    });

    test('neither page met a problem that the journey did not make', () => {
        const refused = watch(board).problems().filter((line) => !NOBODY_THERE.test(line) && !SWITCHED_OFF.test(line));
        assert.equal(refused.length, 2, refused.join('\n')); // the RUN, as an answer and as a console line
        for (const line of refused) assert.match(line, STALE_SECRET);
        assert.deepEqual(watch(rack).problems().filter((line) => !NOBODY_THERE.test(line)), []);
    });
});
