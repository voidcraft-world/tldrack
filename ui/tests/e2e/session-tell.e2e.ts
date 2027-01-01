/**
 * Journey: one session tells another something (`tldrack tell`), and the operator reads what became of it on MESSAGES. One message
 * arrives, one waits for the end of a turn and then arrives, one is refused, and one is taken back by the switch.
 *
 * The bridge, the command, the panes and the typing are real. The agents are doubles: owned by `scripts/review_double.py`. Who may
 * send and receive, the limits and what is typed: `bridge/tests/test_session_tell.py`. Each state of the tab:
 * `ui/tests/components/messages-tab.spec.ts`.
 *
 * Planted break: `needs: [SCRIPT_RUNNER]` for MESSAGES in `src/findings-page/page-tabs.ts` fails this at "No messages yet."
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import { FINDINGS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, agent_session, come_back, current_rack, eventually, open_page, run_in_pane, set_feature, spawn_double, spawn_shell,
    start_rack, stop_rack, watch, type AgentSession,
} from './harness.ts';

const timeout = UI_TIMEOUT_MS;
const LONG = `The import writes its dates in UTC now.\n\n${'Each row moved by an hour, so compare the two snapshots again. '.repeat(8)}\nThat is all.`;

describe('messages between sessions', { timeout: 240_000 }, () => {
    let page: Page;
    let birch: AgentSession;
    const row = (text: string): Locator => page.locator('[data-tell]', { hasText: text });
    const became = (text: string, state: string): Promise<void> => row(text).and(page.locator(`[data-state="${state}"]`)).waitFor({ timeout });
    const tell = (to: string, text: string) => run_in_pane('atlas', ['tell', to, '-'], { stdin: text });

    before(async () => {
        await start_rack({ reviewer: 'double', lesson_draw: 0 });
        await set_feature('session_tell', true);
        for (const name of ['atlas', 'birch']) await spawn_double(name);
        await spawn_shell('shore');
        page = await open_page(`${FINDINGS_PAGE}#messages`);
        birch = agent_session('birch', current_rack().root);
    });
    after(stop_rack);

    /** The rack types into a session once it knows that it is free, and it knows from a turn that ended. */
    async function turn(ask: string, say: string): Promise<void> {
        await birch.ask(ask);
        await birch.say(say);
    }

    test('it starts empty, and a message that arrived is there with both names', async () => {
        await page.getByText('No messages yet.').waitFor({ timeout });
        await turn('Read the log.', 'Read.');
        const sent = await eventually('atlas can send', async () => {
            const said = await tell('birch', LONG);
            return said.status === 0 && said;
        }, { timeout_ms: 45_000 });
        assert.match(sent.stdout, /sent as atlas/);
        await became('The import writes', 'delivered');
        assert.deepEqual(await row('The import writes').locator('.message__ends b').allInnerTexts(), ['atlas', 'birch']);
    });

    test('a long one is folded, and opens from the keyboard', async () => {
        const [more, text] = [row('The import writes').getByRole('button'), row('The import writes').locator('.message__text')];
        const height = async (): Promise<number> => (await text.boundingBox())!.height;
        const folded = await height();
        await page.getByRole('tab', { name: 'MESSAGES' }).focus();
        for (const _ of ['the panel', 'the press']) await page.keyboard.press('Tab');
        assert.equal(await more.evaluate((button) => button === document.activeElement), true);
        await page.keyboard.press('Enter');
        assert.equal(await more.getAttribute('aria-expanded'), 'true');
        assert.ok((await height()) > folded * 1.5, 'the rest is on screen');
        await page.keyboard.press('Enter');
        assert.equal(await height(), folded);
    });

    test('one to a session in a turn says that it waits, and arrives when the turn ends', async () => {
        await birch.ask('Count the rows.');
        assert.equal((await tell('birch', 'The port is 5180 now.')).status, 0);
        await come_back(page);
        await became('The port is 5180', 'queued');
        await row('The port is 5180').getByText('the session is in a turn').waitFor({ timeout });
        await birch.say('Counted.');
        await became('The port is 5180', 'delivered');
    });

    test('one that cannot go says why', async () => {
        assert.equal((await tell('shore', 'Is the tide in?')).status, 1);
        await come_back(page);
        await became('Is the tide in?', 'refused');
        await row('Is the tide in?').getByText('shore does not take messages from other sessions').waitFor({ timeout });
    });

    test('the switch takes back what waits, and its tab with it', async () => {
        await birch.ask('Count them again.');
        assert.equal((await tell('birch', 'Never mind the port.')).status, 0);
        await set_feature('session_tell', false);
        await come_back(page);
        await page.getByText('MESSAGES is off.').waitFor({ timeout });
        assert.equal(await page.getByRole('tab').count(), 0);
        await set_feature('session_tell', true);
        await come_back(page);
        await became('Never mind the port.', 'dropped');
        assert.deepEqual(watch(page).problems(), []);
    });
});
